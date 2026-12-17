"""Occasioni d'uso: lista nel database, lettura con Gemini, controllo con i vettori."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import query
from test_visual_enrichment import FakeGemini, profile
from trovai_pipeline import awin_sync
from trovai_pipeline.catalog_occasions import (
    DEFAULT_OCCASIONS,
    MIN_GROUP_FOR_VECTOR_CHECK,
    enrich_occasions,
    occasion_prompt,
    suspicious_tags,
    verified_occasions,
)
from trovai_pipeline.catalog_features import DEFAULT_VOCABULARY
from trovai_pipeline.database import connect_database
from trovai_pipeline.image_embeddings import DIMENSIONS
from trovai_pipeline.visual_enrichment import enrich_catalog_images


def test_every_occasion_has_a_known_parent():
    styles = {row["key"] for row in DEFAULT_VOCABULARY if row["kind"] == "stile"}
    keys = [row["key"] for row in DEFAULT_OCCASIONS]
    assert len(keys) == len(set(keys)) and not set(keys) & {row["key"] for row in DEFAULT_VOCABULARY}
    for row in DEFAULT_OCCASIONS:
        assert row["parent"] is None or row["parent"] in styles | set(keys), row["key"]
        assert row["query_terms"] and row["guidance"], row["key"]
    # Le richieste piu' specifiche risalgono fino allo stile ampio.
    parents = {row["key"]: row["parent"] for row in DEFAULT_OCCASIONS}
    assert [parents["matrimonio"], parents["cerimonia"]] == ["cerimonia", "elegante"]
    assert [parents["cena di lavoro"], parents["ufficio"]] == ["ufficio", "elegante"]
    assert parents["uscita con amici"] is None  # informale: nessuno stile elegante


def test_web_fixture_matches_defaults():
    """Il sito usa la stessa lista nei suoi test: deve restare allineata."""
    fixture = Path(__file__).parents[2] / "web" / "tests" / "fixtures" / "occasion-vocabulary.json"
    assert json.loads(fixture.read_text(encoding="utf-8")) == [
        {"key": r["key"], "label": r["label"], "parent": r["parent"], "query_terms": r["query_terms"]}
        for r in DEFAULT_OCCASIONS]


def test_only_listed_occasions_are_kept():
    answer = [{"value": "palestra", "reason": "tappetino"}, {"value": "yoga"}, {"value": "palestra"},
              {"value": "festa in maschera"}, "corsa", 3]
    assert verified_occasions(answer, {"palestra", "yoga", "corsa"}) == ["palestra", "yoga", "corsa"]
    assert verified_occasions(None, {"palestra"}) == []


def test_prompt_lists_occasions_with_parents_and_rules():
    from trovai_pipeline.catalog_occasions import Occasion

    prompt = occasion_prompt([(7, {"titolo": "Tappetino yoga", "foto": {}})],
                             [Occasion("yoga", "da yoga", "sportivo", "tappetini"),
                              Occasion("palestra", "da palestra", "sportivo", "allenamento")])
    assert "- yoga (da yoga; piu specifica di: sportivo): tappetini" in prompt
    assert "anche piu' di una" in prompt and "ciabatta in Gore-Tex non e' da trekking" in prompt
    assert '"id": "7"' in prompt


def _vector(*head: float) -> list[float]:
    return list(head) + [0.0] * (8 - len(head))


def test_vectors_flag_only_the_product_far_from_the_others():
    boots = {i: _vector(1.0, 0.1 * (i % 3), 0.05 * i) for i in range(1, 7)}
    groups = {"trekking": {**boots, 99: _vector(0.0, 0.0, 0.0, 1.0)},
              # Troppo pochi prodotti per dire cosa e' "tipico": nessun controllo.
              "yoga": {1: _vector(1.0), 2: _vector(0.0, 1.0)}}
    assert [(pid, occasion) for pid, occasion, _ in suspicious_tags(groups)] == [(99, "trekking")]
    # Prodotti tutti simili tra loro: nessun sospetto, anche con piccole differenze.
    assert suspicious_tags({"trekking": boots}) == []
    assert MIN_GROUP_FOR_VECTOR_CHECK >= 5


# ---------------------------------------------------------------------------
# Con il database


@pytest.fixture
def catalog(database, feed, make_row):
    rows = [make_row(id=f"t-{i}", title=f"Scarponi da trekking Ridge {i}", brand="Salewa", product_type="scarpe",
                     description="Scarpone da escursione con suola Vibram", image_link=f"https://x.example/t{i}.jpg")
            for i in range(1, 7)]
    rows += [
        make_row(id="c-1", title="Ciabatte Arizona", brand="Birkenstock", product_type="scarpe",
                 description="Ciabatte in pelle con suola in sughero", image_link="https://x.example/c1.jpg"),
        make_row(id="y-1", title="Tappetino fitness", brand="Puma", product_type="accessori",
                 description="Tappetino per yoga e allenamento", image_link="https://x.example/y1.jpg"),
    ]
    feed(rows)
    awin_sync.bootstrap_clean_catalog(limit=20, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        enrich_catalog_images(conn, FakeGemini(profile(sottocategoria="scarpe", colori_secondari=[], stile=["outdoor"]))
                              .clients(), embeddings=False)
    return database


def _ids_in(prompt: str) -> list[str]:
    return [item["id"] for item in json.loads(prompt[prompt.rindex("\n[") + 1:])]


def _title(database, product_id) -> str:
    return query(database, f"SELECT source_title FROM catalog_products WHERE id = {int(product_id)}")[0][0]


def _set_vectors(database):
    """Scarponi vicini tra loro, la ciabatta lontana (come farebbero i vettori veri delle foto)."""
    with connect_database(database) as conn:
        for (asset_id, title) in conn.execute("""
            SELECT assets.id, products.source_title FROM catalog_image_ai_assets AS assets
            JOIN offer_visual_enrichments AS links ON links.asset_id = assets.id
            JOIN merchant_offers AS offers ON offers.id = links.offer_id
            JOIN product_variants AS variants ON variants.id = offers.variant_id
            JOIN catalog_products AS products ON products.id = variants.product_id
        """).fetchall():
            n = int(title[-1]) if title[-1].isdigit() else 0
            head = [0.0, 0.0, 1.0] if "Ciabatte" in title else [1.0, 0.05 * n, 0.02 * (n % 2)]
            vector = "[" + ",".join(str(v) for v in head + [0.0] * (DIMENSIONS - 3)) + "]"
            conn.execute("UPDATE catalog_image_ai_assets SET embedding = CAST(? AS vector), "
                         "embedding_model = 'gemini-embedding-2', embedding_dimensions = ? WHERE id = ?",
                         (vector, DIMENSIONS, asset_id))


def test_gemini_tags_occasions_and_vectors_remove_the_wrong_one(catalog):
    _set_vectors(catalog)
    calls = {"tags": 0, "review": 0}

    def generate(prompt: str) -> str:
        calls["tags"] += 1
        replies = []
        for product_id in _ids_in(prompt):
            title = _title(catalog, product_id)
            # Gemini sbaglia la ciabatta (suola "tecnica"); il tappetino ha due occasioni.
            occasions = [{"value": "palestra"}, {"value": "yoga"}] if "Tappetino" in title else [{"value": "trekking"}]
            replies.append({"id": product_id, "occasions": occasions})
        return json.dumps(replies)

    reviewed: list[str] = []

    def review(prompt: str) -> str:
        calls["review"] += 1
        items = json.loads(prompt[prompt.rindex("\n[") + 1:])
        reviewed.extend(item["titolo"] for item in items)
        return json.dumps([{"id": item["id"], "confirmed": "Ciabatte" not in item["titolo"], "reason": "x"}
                           for item in items])

    with connect_database(catalog) as conn:
        stats = enrich_occasions(conn, generate, review_generate=review)
        conn.commit()
    occasions = dict(query(catalog, "SELECT merchant_product_id, occasions FROM catalog_search"))
    assert occasions["y-1"] == ["palestra", "yoga"]
    assert all(occasions[f"t-{i}"] == ["trekking"] for i in range(1, 7))
    # La ciabatta era lontana da tutti gli scarponi: riletta e tolta.
    assert reviewed == ["Ciabatte Arizona"] and occasions["c-1"] == []
    assert stats["occasioni_tag_sospetti"] == 1 and stats["occasioni_tag_tolti"] == 1
    # Le occasioni sono separate dagli stili e dalle caratteristiche.
    styles, features = (dict(query(catalog, f"SELECT merchant_product_id, {c} FROM catalog_search"))
                        for c in ("styles", "features"))
    assert "trekking" not in styles["t-1"] and "trekking" not in features["t-1"]

    # Secondo passaggio: niente e' cambiato, nessuna chiamata; il tag tolto non torna.
    before = dict(calls)
    with connect_database(catalog) as conn:
        again = enrich_occasions(conn, generate, review_generate=review)
        conn.commit()
    assert calls == before and again["occasioni_prodotti_letti"] == 0
    assert dict(query(catalog, "SELECT merchant_product_id, occasions FROM catalog_search"))["c-1"] == []

    # Un'occasione nuova nella lista: Gemini rilegge (la lista fa parte dell'impronta).
    with connect_database(catalog) as conn:
        conn.execute("INSERT INTO feature_vocabulary (key, kind, label, parent, guidance) VALUES "
                     "('pilates', 'occasione', 'da pilates', 'sportivo', 'tappetini e capi per pilates')")
        enrich_occasions(conn, generate, review_generate=review)
        conn.commit()
    assert calls["tags"] > before["tags"]
    # Un'occasione spenta sparisce dai prodotti.
    with connect_database(catalog) as conn:
        conn.execute("UPDATE feature_vocabulary SET enabled = FALSE WHERE key = 'yoga'")
        enrich_occasions(conn, generate, review_generate=review)
        conn.commit()
    assert dict(query(catalog, "SELECT merchant_product_id, occasions FROM catalog_search"))["y-1"] == ["palestra"]


def test_vectors_of_another_model_are_not_compared(catalog):
    _set_vectors(catalog)
    with connect_database(catalog) as conn:
        conn.execute("UPDATE catalog_image_ai_assets SET embedding_model = 'altro-modello'")

    def generate(prompt: str) -> str:
        return json.dumps([{"id": pid, "occasions": [{"value": "trekking"}]} for pid in _ids_in(prompt)])

    def review(prompt: str) -> str:  # pragma: no cover - non deve essere chiamato
        raise AssertionError("nessun vettore confrontabile: nessuna rilettura")

    with connect_database(catalog) as conn:
        stats = enrich_occasions(conn, generate, review_generate=review)
    assert stats["occasioni_tag_sospetti"] == 0


def test_occasions_in_the_vocabulary_table(catalog):
    rows = dict(query(catalog, "SELECT key, parent FROM feature_vocabulary WHERE kind = 'occasione'"))
    assert rows["matrimonio"] == "cerimonia" and rows["trekking"] == "outdoor"
    # Le righe dell'utente non vengono sovrascritte.
    with connect_database(catalog) as conn:
        conn.execute("UPDATE feature_vocabulary SET label = 'mio', origin = 'utente' WHERE key = 'mare'")
    awin_sync.bootstrap_clean_catalog(limit=20, ai_limit=0, export_csv=None, replace_catalog=True)
    assert query(catalog, "SELECT label FROM feature_vocabulary WHERE key = 'mare'") == [("mio",)]
