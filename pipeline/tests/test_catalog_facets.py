"""Facce dei prodotti: formalita', estetica, condizioni con la confidenza."""

from __future__ import annotations

import json

import pytest

from conftest import query
from test_visual_enrichment import FakeGemini, profile
from trovai_pipeline import awin_sync
from trovai_pipeline.catalog_facets import (
    DEFAULT_FACETS,
    FACETS,
    FacetValue,
    conditions_from_features,
    enrich_facets,
    FACET_PROMPT_VERSION,
    coherent_occasions,
    facet_prompt,
    facets_signature,
    verified_values,
)
from trovai_pipeline import catalog_facets
from trovai_pipeline.catalog_features import DEFAULT_VOCABULARY, apply_feature_rules
from trovai_pipeline.occasion_tree import OCCASION_TREE
from trovai_pipeline.database import connect_database
from trovai_pipeline.visual_enrichment import enrich_catalog_images


def test_default_facets_are_consistent():
    keys = [(row["facet"], row["key"]) for row in DEFAULT_FACETS]
    assert len(keys) == len(set(keys)) and {facet for facet, _ in keys} | {"occasione"} == set(FACETS)
    features = {row["key"] for row in DEFAULT_VOCABULARY if row["kind"] == "caratteristica"}
    styles = {row["key"] for row in DEFAULT_VOCABULARY if row["kind"] == "stile"}
    for row in DEFAULT_FACETS:
        assert row["query_terms"] and row["guidance"], row["key"]
        # Le condizioni si ricavano da caratteristiche che esistono; le altre facce no.
        groups = row.get("from_features") or []
        assert bool(groups) == (row["facet"] == "condizione"), row["key"]
        assert all(set(group) <= features for group in groups), row["key"]
        assert set(row.get("from_styles") or []) <= styles, row["key"]
        # Le esclusioni di categoria valgono solo per il clima, mai per pioggia e vento.
        excluded = row.get("excluded_subcategories") or []
        assert not excluded or row["facet"] == "condizione", row["key"]
        assert not (excluded and row["key"] in ("pioggia", "vento")), row["key"]
    # Ogni vecchio stile ha una nuova casa, cosi' il sito non perde niente.
    assert styles == {s for row in DEFAULT_FACETS for s in row.get("from_styles") or []}
    # Il look outdoor e' un'estetica; trekking e montagna restano occasioni.
    gorpcore = next(row for row in DEFAULT_FACETS if row["key"] == "gorpcore")
    assert gorpcore["facet"] == "estetica" and "trekking" not in gorpcore["query_terms"]


def test_category_terms_name_real_conditions_and_categories():
    """Parole per categoria ("leggera"): condizioni e sottocategorie esistenti, nessuna categoria in due."""
    from trovai_pipeline.catalog_facets import default_rows
    from trovai_pipeline.feed_cleaner import _SUBCATEGORY_RULES

    conditions = {r["key"] for r in default_rows() if r["facet"] == "condizione"}
    known = {rule[0] for rule in _SUBCATEGORY_RULES}
    seen: dict[str, str] = {}
    for row in default_rows():
        for rule in row.get("category_terms") or []:
            assert rule["terms"] and set(rule["yields_to"]) <= conditions - {row["key"]}
            for sub in rule["subcategories"]:
                assert sub in known, sub
                for term in rule["terms"]:
                    assert (term, sub) not in seen, (term, sub, row["key"], seen.get((term, sub)))
                    seen[(term, sub)] = row["key"]


def test_opposite_conditions_are_symmetric():
    """Caldo e freddo si escludono nei due sensi, e solo con condizioni che esistono."""
    from trovai_pipeline.catalog_facets import default_rows

    opposites = {r["key"]: set(r.get("opposite_conditions") or []) for r in default_rows() if r["facet"] == "condizione"}
    assert opposites["caldo"] == {"freddo", "neve"} and opposites["pioggia"] == set()
    for key, others in opposites.items():
        for other in others:
            assert other in opposites and key in opposites[other], (key, other)


def test_occasion_tree_is_consistent():
    nodes = {row["key"]: row for row in OCCASION_TREE}
    assert len(nodes) == len(OCCASION_TREE) == 62
    values = {facet: {row["key"] for row in DEFAULT_FACETS if row["facet"] == facet} for facet in FACETS}
    features = {row["key"] for row in DEFAULT_VOCABULARY if row["kind"] == "caratteristica"}
    roots = [key for key, row in nodes.items() if row["parent"] is None]
    assert roots == ["elegante", "casual", "sportivo", "attivita all'aperto", "vacanza"]

    def depth(key: str) -> int:
        return 1 + (depth(nodes[key]["parent"]) if nodes[key]["parent"] else 0)

    for key, row in nodes.items():
        assert row["parent"] is None or row["parent"] in nodes, key
        assert depth(key) <= 4, key
        assert row["guidance"] and set(row["implied_formality"]) <= values["formalita"], key
        assert set(row["implied_conditions"]) <= values["condizione"], key
        assert set(row["implied_features"]) <= features, key
        assert row["parent"] is None or row["query_terms"], key
    # Un sinonimo sicuro porta a un solo nodo (niente doppioni: "settimana bianca" e' solo montagna).
    terms = [t for row in OCCASION_TREE for t in row["query_terms"]]
    assert len(terms) == len(set(terms))
    assert "settimana bianca" in nodes["montagna"]["query_terms"]
    # "piscina" e' ambigua (nuoto o relax): la decide solo Gemini.
    assert "piscina" not in terms and "piscina" in nodes["nuoto"]["gemini_terms"]
    # Tecnico: tutto lo sport, il trekking, lo sci, l'abito da sposa; montagna, ufficio, mare no.
    under_sport = [k for k in nodes if k != "sportivo" and depth(k) > 1 and _root(nodes, k) == "sportivo"]
    assert all(nodes[k]["technical"] for k in under_sport)
    assert [nodes[k]["technical"] for k in ("trekking", "sci", "sposa sposo", "montagna", "ufficio", "mare")] == \
        [True, True, True, False, False, False]
    # Pioggia, neve, caldo non sono occasioni: sono condizioni.
    assert not {"pioggia", "neve", "caldo"} & set(nodes)
    assert nodes["sci"]["implied_conditions"] == ["neve", "freddo"]


def _root(nodes, key):
    while nodes[key]["parent"]:
        key = nodes[key]["parent"]
    return key


CONDITIONS = [FacetValue("condizione", row["key"], row["label"], row["guidance"],
                         tuple(tuple(g) for g in row["from_features"]), (),
                         tuple(row.get("excluded_subcategories") or ()))
              for row in DEFAULT_FACETS if row["facet"] == "condizione"]


def test_conditions_come_from_features_with_confidence():
    # Gore-Tex dichiarato nel testo: pioggia sicura; invernale solo dalla foto: neve probabile.
    found = dict(conditions_from_features({"impermeabile": {"testo", "gemini"}, "invernale": {"foto"}}, CONDITIONS))
    assert found == {"pioggia": "alta", "neve": "media", "freddo": "media"}
    # Basta un gruppo sicuro: imbottito dal testo rende la neve sicura anche se invernale e' solo foto.
    found = dict(conditions_from_features(
        {"impermeabile": {"dati"}, "invernale": {"foto"}, "imbottito": {"testo"}}, CONDITIONS))
    assert found["neve"] == "alta" and found["freddo"] == "alta"
    # Un gruppo vale solo con tutte le sue caratteristiche: impermeabile da solo non e' neve.
    assert "neve" not in dict(conditions_from_features({"impermeabile": {"testo"}}, CONDITIONS))
    assert conditions_from_features({}, CONDITIONS) == []
    # Un accessorio da trasporto non scalda: "spallacci imbottiti" non fa uno zaino per il freddo,
    # ma uno zaino impermeabile serve davvero sotto la pioggia.
    bag = {"imbottito": {"testo"}, "invernale": {"foto"}, "estivo": {"foto"}, "impermeabile": {"testo"}}
    assert dict(conditions_from_features(bag, CONDITIONS, "zaini")) == {"pioggia": "alta"}
    assert dict(conditions_from_features({"invernale": {"foto"}}, CONDITIONS, "cappelli")) == {"freddo": "media"}


def test_only_listed_values_with_enough_confidence_are_kept():
    answer = [{"value": "casual", "confidenza": "alta"}, {"value": "smart casual", "confidenza": "media"},
              {"value": "elegante", "confidenza": "bassa"}, {"value": "da gala", "confidenza": "alta"},
              {"value": "casual", "confidenza": "media"}, "casual", None]
    assert verified_values(answer, {"casual", "smart casual", "elegante"}) == [("casual", "alta"),
                                                                                ("smart casual", "media")]
    assert verified_values(None, {"casual"}) == []


def test_prompt_lists_the_facets_and_the_rules():
    values = [FacetValue("formalita", "casual", "casual", "jeans e felpe"),
              FacetValue("estetica", "gorpcore", "outdoor/gorpcore", "look tecnico in citta'"),
              FacetValue("condizione", "pioggia", "per la pioggia", "impermeabile")]
    prompt = facet_prompt([(7, {"titolo": "Felpa", "foto": {"stile": ["casual"]}})], values)
    assert "- casual: jeans e felpe" in prompt and "- gorpcore: look tecnico in citta'" in prompt
    # Le condizioni si chiedono anche a Gemini, con gli indizi concreti da cercare.
    assert "- pioggia: impermeabile" in prompt and "imbottitura" in prompt and '"condizioni"' in prompt
    assert '"confidenza"' in prompt and "Il nome\n  della marca da solo non basta" in prompt
    assert '"id": "7"' in prompt


def test_prompt_shows_the_occasion_tree_indented():
    values = [FacetValue("occasione", "elegante", "elegante", "occasioni formali"),
              FacetValue("occasione", "cerimonia", "cerimonia", "capi da cerimonia", parent="elegante"),
              FacetValue("occasione", "matrimonio", "matrimonio", "capi per un matrimonio", parent="cerimonia")]
    prompt = facet_prompt([(1, {"titolo": "Completo"})], values)
    assert "- elegante: occasioni formali\n  - cerimonia: capi da cerimonia\n    - matrimonio:" in prompt
    assert "TUTTE quelle in cui una persona indosserebbe" in prompt and '"occasioni"' in prompt


def test_prompt_asks_all_coherent_occasions_with_style_and_climate_of_each_node():
    values = [FacetValue("occasione", "vacanza", "vacanza", "in vacanza", implied_formality=("casual",)),
              FacetValue("occasione", "mare", "al mare", "capi da spiaggia", parent="vacanza",
                         implied_formality=("casual",), implied_conditions=("caldo",)),
              FacetValue("occasione", "sci", "sci", "capi da sci", parent="vacanza", technical=True,
                         implied_formality=("sportivo tecnico",), implied_conditions=("neve", "freddo"))]
    prompt = facet_prompt([(1, {"titolo": "Completo"})], values)
    assert "- vacanza: in vacanza [stile casual]" in prompt
    assert "  - mare: capi da spiaggia [stile casual; clima caldo]" in prompt
    assert "  - sci: capi da sci [stile sportivo tecnico; clima neve e freddo; serve un prodotto fatto apposta]" in prompt
    # Tutte le occasioni adatte, ma coerenti con il prodotto: mai a caso.
    assert "un prodotto ha di solito diverse occasioni" in prompt
    assert "un piumino non e' da mare" in prompt and "mai a caso" in prompt


def test_occasions_with_an_opposite_climate_are_dropped():
    values = [FacetValue("condizione", "freddo", "freddo", "", opposite_conditions=("caldo",)),
              FacetValue("condizione", "caldo", "caldo", "", opposite_conditions=("freddo", "neve")),
              FacetValue("occasione", "mare", "mare", "", implied_conditions=("caldo",)),
              FacetValue("occasione", "sci", "sci", "", implied_conditions=("neve", "freddo")),
              FacetValue("occasione", "viaggio", "viaggio", "")]
    occasions = [("mare", "alta"), ("sci", "media"), ("viaggio", "alta")]
    assert coherent_occasions(occasions, ["freddo"], values) == [("sci", "media"), ("viaggio", "alta")]
    assert coherent_occasions(occasions, ["caldo"], values) == [("mare", "alta"), ("viaggio", "alta")]
    assert coherent_occasions(occasions, [], values) == occasions


def test_new_instructions_reread_every_product():
    values = [FacetValue("occasione", "mare", "mare", "")]
    assert facets_signature(values).startswith(FACET_PROMPT_VERSION)
    changed = [FacetValue("occasione", "mare", "mare", "", implied_conditions=("caldo",))]
    assert facets_signature(values) != facets_signature(changed)


# ---------------------------------------------------------------------------
# Con il database


@pytest.fixture
def catalog(database, feed, make_row):
    feed([
        make_row(id="w-1", title="Clarks Scarpa Wallabee GTX Leather", brand="Clarks", product_type="scarpe",
                 description="Scarpa in pelle con membrana Gore-Tex", image_link="https://x.example/w1.jpg"),
        make_row(id="f-1", title="Felpa con cappuccio logo grande", brand="Obey", product_type="abbigliamento",
                 description="Felpa oversize con grafica sul petto", image_link="https://x.example/f1.jpg"),
        make_row(id="m-1", title="Mocassino Classic Dan", brand="Sebago", product_type="scarpe",
                 description="Mocassino in pelle cucito a mano", image_link="https://x.example/m1.jpg"),
    ])
    awin_sync.bootstrap_clean_catalog(limit=20, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        # Tutte le foto dicono: stile outdoor, inverno.
        enrich_catalog_images(conn, FakeGemini(profile(sottocategoria="scarpe", colori_secondari=[], stile=["outdoor"],
                                                       stagione=["inverno"])).clients(), embeddings=False)
        apply_feature_rules(conn)
        conn.commit()
    return database


def _ids_in(prompt: str) -> list[str]:
    return [item["id"] for item in json.loads(prompt[prompt.rindex("\n[") + 1:])]


def _view(database, column: str) -> dict[str, object]:
    return dict(query(database, f"SELECT merchant_product_id, {column} FROM catalog_search"))


def _title(database, product_id) -> str:
    return query(database, f"SELECT source_title FROM catalog_products WHERE id = {int(product_id)}")[0][0]


ANSWERS = {
    "Wallabee": {"formalita": [{"value": "casual", "confidenza": "alta"},
                               {"value": "smart casual", "confidenza": "media"}],
                 "estetica": [{"value": "classico", "confidenza": "alta"}],
                 "occasioni": [{"value": "tempo libero", "confidenza": "alta"}, {"value": "ufficio", "confidenza": "bassa"},
                               {"value": "festival di sanremo", "confidenza": "alta"}]},
    "Felpa": {"formalita": [{"value": "casual", "confidenza": "alta"}],
              "estetica": [{"value": "streetwear", "confidenza": "alta"}, {"value": "boho", "confidenza": "bassa"}],
              # Felpata e pesante secondo Gemini: per il freddo, giudizio sicuro -> "buona".
              "condizioni": [{"value": "freddo", "confidenza": "alta"}, {"value": "caldo", "confidenza": "bassa"}]},
    # Il mocassino non riceve risposta: resta con la conversione dei vecchi stili.
}


def test_gemini_reads_formality_and_aesthetics_and_conditions_come_free(catalog):
    calls = []

    def generate(prompt: str) -> str:
        calls.append(prompt)
        replies = []
        for pid in _ids_in(prompt):
            title = _title(catalog, pid)
            answer = next((a for key, a in ANSWERS.items() if key in title), None)
            if answer:
                replies.append({"id": pid, **answer})
        return json.dumps(replies)

    with connect_database(catalog) as conn:
        stats = enrich_facets(conn, generate)
    assert len(calls) == 1 and stats["facce_prodotti_letti"] == 2
    formality, aesthetics, conditions, facets = (_view(catalog, c) for c in
                                                 ("formality", "aesthetics", "conditions", "facets"))
    assert formality["w-1"] == ["casual", "smart casual"] and aesthetics["w-1"] == ["classico"]
    # Le letture incerte non si salvano (boho "bassa").
    assert formality["f-1"] == ["casual"] and aesthetics["f-1"] == ["streetwear"]
    assert facets["w-1"]["formalita"] == {"casual": "alta", "smart casual": "media"}
    # Occasioni: solo nodi dell'albero con confidenza sufficiente.
    assert _view(catalog, "occasion_nodes")["w-1"] == ["tempo libero"] and _view(catalog, "occasion_nodes")["f-1"] == []
    assert stats["facce_occasioni_assegnate"] == 1
    # Gore-Tex nel testo: pioggia sicura. Inverno solo dalla foto: freddo e neve probabili.
    assert conditions["w-1"] == ["freddo", "neve", "pioggia"]
    assert facets["w-1"]["condizione"] == {"pioggia": "alta", "neve": "media", "freddo": "media"}
    # Felpa: freddo dalla foto (media) e giudicato da Gemini (buona): vale il migliore, mai "alta".
    assert conditions["f-1"] == ["freddo"] and facets["f-1"]["condizione"] == {"freddo": "buona"}
    assert stats["facce_condizioni_assegnate"] == 1
    # Prodotto non letto da Gemini: i vecchi stili convertiti (outdoor -> gorpcore), confidenza media.
    assert aesthetics["m-1"] == ["gorpcore"] and facets["m-1"]["estetica"] == {"gorpcore": "media"}
    # I prodotti letti non tengono la conversione: niente gorpcore sulla felpa.
    assert "gorpcore" not in aesthetics["f-1"]
    # Le vecchie colonne restano per il sito.
    assert "outdoor" in _view(catalog, "styles")["f-1"]

    # Secondo passaggio: nessun dato cambiato, Gemini rilegge solo il mocassino senza risposta.
    with connect_database(catalog) as conn:
        again = enrich_facets(conn, generate)
    assert again["facce_gia_letti"] == 2 and _ids_in(calls[-1]) == [
        str(query(catalog, "SELECT id FROM catalog_products WHERE source_title LIKE 'Mocassino%'")[0][0])]

    # Lista cambiata (un'estetica nuova): Gemini rilegge tutti.
    with connect_database(catalog) as conn:
        conn.execute("INSERT INTO facet_vocabulary (facet, key, label, guidance) "
                     "VALUES ('estetica', 'kawaii', 'kawaii', 'look tenero giapponese')")
        enrich_facets(conn, generate)
    assert len(_ids_in(calls[-1])) == 3
    # Un valore spento sparisce dalla vista.
    with connect_database(catalog) as conn:
        conn.execute("UPDATE facet_vocabulary SET enabled = FALSE WHERE facet = 'estetica' AND key = 'classico'")
    assert _view(catalog, "aesthetics")["w-1"] == []


def test_without_gemini_old_styles_and_conditions(catalog):
    with connect_database(catalog) as conn:
        result = enrich_facets(conn, None)
    assert result["facce_dai_vecchi_stili"] == 3 and "facce_prodotti_letti" not in result
    assert all(v == ["gorpcore"] for v in _view(catalog, "aesthetics").values())
    assert _view(catalog, "formality")["w-1"] == []
    assert _view(catalog, "conditions")["w-1"] == ["freddo", "neve", "pioggia"]


def test_user_rows_are_never_overwritten(catalog):
    with connect_database(catalog) as conn:
        conn.execute("UPDATE facet_vocabulary SET label = 'mio', origin = 'utente' WHERE key = 'minimal'")
    awin_sync.bootstrap_clean_catalog(limit=20, ai_limit=0, export_csv=None, replace_catalog=True)
    assert query(catalog, "SELECT label FROM facet_vocabulary WHERE key = 'minimal'") == [("mio",)]


def test_vectors_send_suspicious_occasion_tags_to_a_strict_review(catalog, monkeypatch):
    def generate(prompt: str) -> str:
        return json.dumps([{"id": pid, "formalita": [{"value": "casual", "confidenza": "alta"}], "estetica": [],
                            "occasioni": [{"value": "trekking", "confidenza": "alta"}]} for pid in _ids_in(prompt)])

    ids = {r[1]: int(r[0]) for r in query(catalog, "SELECT id, source_title FROM catalog_products")}
    wallabee = next(pid for title, pid in ids.items() if "Wallabee" in title)
    # Il mocassino e' lontano da tutti gli altri prodotti "trekking" (vettori finti, 5 vicini).
    groups = {"trekking": {**{100 + i: [1.0, 0.05 * i, 0.0] for i in range(5)},
                           wallabee: [0.99, 0.1, 0.0],
                           next(pid for t, pid in ids.items() if "Mocassino" in t): [0.0, 0.0, 1.0]}}
    monkeypatch.setattr(catalog_facets, "occasion_vectors", lambda conn: groups)
    reviewed: list[str] = []

    def review(prompt: str) -> str:
        items = json.loads(prompt[prompt.rindex("\n[") + 1:])
        reviewed.extend(item["titolo"] for item in items)
        return json.dumps([{"id": item["id"], "confirmed": False, "reason": "mocassino da citta'"} for item in items])

    with connect_database(catalog) as conn:
        stats = enrich_facets(conn, generate, review_generate=review)
    nodes = _view(catalog, "occasion_nodes")
    assert reviewed == ["Mocassino Classic Dan"] and nodes["m-1"] == [] and nodes["w-1"] == ["trekking"]
    assert stats["facce_tag_sospetti"] == 1 and stats["facce_tag_tolti"] == 1
    # Gia' riletto con gli stessi dati: non si richiede di nuovo.
    with connect_database(catalog) as conn:
        again = enrich_facets(conn, generate, review_generate=review)
    assert again["facce_tag_sospetti"] == 0 and reviewed == ["Mocassino Classic Dan"]


def test_web_fixture_matches_defaults():
    """Il sito usa la stessa lista nei suoi test (tests/fixtures/facet-vocabulary.json)."""
    from pathlib import Path

    from trovai_pipeline.catalog_facets import default_rows

    order = {"condizione": 1, "estetica": 2, "formalita": 3, "occasione": 4}
    expected = [{
        "key": r["key"], "kind": "nodo" if r["facet"] == "occasione" else r["facet"], "label": r["label"],
        "query_terms": r.get("query_terms") or [], "parent": r.get("parent"), "technical": bool(r.get("technical")),
        "implied_formality": r.get("implied_formality") or [], "implied_conditions": r.get("implied_conditions") or [],
        "implied_features": r.get("implied_features") or [], "from_features": r.get("from_features") or [],
        "excluded_subcategories": r.get("excluded_subcategories") or [], "gemini_terms": r.get("gemini_terms") or [],
        "category_terms": r.get("category_terms") or [], "indoor": bool(r.get("indoor")),
        "opposite_conditions": r.get("opposite_conditions") or [],
    } for r in sorted(default_rows(), key=lambda r: (order[r["facet"]], r["key"])) if r.get("enabled", True)]
    # Le voci spente (estetiche nuove della Fase 1.2) non arrivano al sito.
    fixture = Path(__file__).parents[2] / "web" / "tests" / "fixtures" / "facet-vocabulary.json"
    assert json.loads(fixture.read_text(encoding="utf-8")) == expected


def test_gemini_conditions_skip_categories_they_do_not_apply_to(catalog):
    """Uno zaino non scalda: il "freddo" di Gemini non si salva, la pioggia si'."""
    with connect_database(catalog) as conn:
        conn.execute("UPDATE catalog_products SET sottocategoria = 'zaini' WHERE source_title LIKE 'Felpa%'")

    def generate(prompt: str) -> str:
        return json.dumps([{"id": pid, "formalita": [{"value": "casual", "confidenza": "alta"}], "estetica": [],
                            "condizioni": [{"value": "freddo", "confidenza": "alta"},
                                           {"value": "pioggia", "confidenza": "alta"}], "occasioni": []}
                           for pid in _ids_in(prompt)])

    with connect_database(catalog) as conn:
        enrich_facets(conn, generate)
    facets = _view(catalog, "facets")
    assert facets["f-1"]["condizione"] == {"pioggia": "buona"}
    # Le scarpe tengono il freddo di Gemini; la pioggia dal Gore-Tex nel testo resta "alta".
    assert facets["w-1"]["condizione"]["pioggia"] == "alta" and facets["w-1"]["condizione"]["freddo"] == "buona"


def test_gemini_gives_many_occasions_but_never_an_opposite_climate(catalog):
    """Un capo per il freddo ha tante occasioni; "mare" (caldo) non si salva."""
    def generate(prompt: str) -> str:
        occasions = ["montagna", "campeggio", "tempo libero", "commissioni", "viaggio", "mare"]
        return json.dumps([{"id": pid, "formalita": [{"value": "casual", "confidenza": "alta"}], "estetica": [],
                            "condizioni": [{"value": "freddo", "confidenza": "alta"}],
                            "occasioni": [{"value": o, "confidenza": "alta"} for o in occasions]}
                           for pid in _ids_in(prompt)])

    with connect_database(catalog) as conn:
        enrich_facets(conn, generate)
    occasions = _view(catalog, "facets")["w-1"]["occasione"]
    assert set(occasions) == {"montagna", "campeggio", "tempo libero", "commissioni", "viaggio"}


def test_gemini_sees_the_real_photo_and_rereads_when_it_was_missing(catalog, monkeypatch):
    """Con ``download`` Gemini riceve la foto vera di ogni prodotto, con il suo id; un prodotto
    la cui foto non si scarica tiene i valori ma viene riletto al passaggio dopo."""
    calls: list[tuple[str, list]] = []
    broken = {"https://x.example/m1.jpg"}

    def download(url: str) -> tuple[bytes, str]:
        if url in broken:
            raise OSError("non raggiungibile")
        return b"jpeg-" + url.encode(), "image/jpeg"

    def generate(prompt: str, images=()) -> str:
        calls.append((prompt, list(images)))
        return json.dumps([{"id": pid, "formalita": [{"value": "casual", "confidenza": "alta"}], "estetica": [],
                            "condizioni": [], "occasioni": []} for pid in _ids_in(prompt)])

    with connect_database(catalog) as conn:
        stats = enrich_facets(conn, generate, download=download)
    prompt, images = calls[0]
    ids = {str(pid) for pid, _, _ in images}
    assert len(images) == 2 and all(data.startswith(b"jpeg-") and mime == "image/jpeg" for _, data, mime in images)
    assert "FOTO:" in prompt and all(pid in prompt for pid in ids) and "vale la foto" in prompt
    assert stats["facce_foto_inviate"] == 2 and stats["facce_foto_non_scaricate"] == 1
    # Il mocassino (foto non scaricata) ha i suoi valori ma si rilegge; gli altri no.
    assert _view(catalog, "formality")["m-1"] == ["casual"]
    broken.clear()
    with connect_database(catalog) as conn:
        again = enrich_facets(conn, generate, download=download)
    assert again["facce_gia_letti"] == 2 and len(calls[-1][1]) == 1

    # Foto troppo pesanti per una sola chiamata: si dividono i gruppi.
    from trovai_pipeline import catalog_facets
    monkeypatch.setattr(catalog_facets, "MAX_PHOTO_BYTES_PER_CALL", 30)
    with connect_database(catalog) as conn:
        conn.execute("DELETE FROM catalog_facet_checks")
        enrich_facets(conn, generate, download=download)
    assert [len(images) for _, images in calls[-3:]] == [1, 1, 1]


def test_similar_styles_only_known_keys():
    keys = ["streetwear", "minimal", "classico"]
    answer = [{"key": "streetwear", "simili": ["streetwear", "inventato", "minimal", "minimal", "classico"]},
              {"key": "boho", "simili": ["minimal"]}, "rotto"]
    assert catalog_facets.verified_similar(answer, keys) == {"streetwear": ["minimal", "classico"]}
    prompt = catalog_facets.similar_styles_prompt("estetica", [("minimal", "minimal", "linee pulite")])
    assert "- minimal (minimal): linee pulite" in prompt and "mai la voce stessa" in prompt


def test_similar_styles_once_per_list_and_manual_fixes_stay(catalog):
    calls: list[str] = []

    def generate(prompt: str) -> str:
        calls.append(prompt)
        keys = [line[2:].split(" (")[0] for line in prompt.splitlines() if line.startswith("- ")]
        return json.dumps([{"key": k, "simili": [o for o in keys if o != k][:2]} for k in keys])

    with connect_database(catalog) as conn:
        first = catalog_facets.enrich_similar_styles(conn, generate)
        assert first["stili_vicini_chiamate"] == 2  # estetica e formalita'
        near = dict(query(catalog, "SELECT key, simili FROM facet_vocabulary WHERE facet = 'estetica' AND enabled"))
        assert all(len(v) == 2 and k not in v for k, v in near.items())
        # Stessa lista: nessuna chiamata.
        assert catalog_facets.enrich_similar_styles(conn, generate)["stili_vicini_chiamate"] == 0
        # Correzione a mano, poi la lista cambia: Gemini riscrive le altre, non quella corretta.
        conn.execute("UPDATE facet_vocabulary SET simili = ARRAY['vintage'] WHERE facet = 'estetica' AND key = 'boho'")
        conn.execute("UPDATE facet_vocabulary SET guidance = 'linee pulitissime' "
                     "WHERE facet = 'estetica' AND key = 'minimal'")
        conn.commit()
        again = catalog_facets.enrich_similar_styles(conn, generate)
    assert again["stili_vicini_chiamate"] == 1 and len(calls) == 3
    assert query(catalog, "SELECT simili FROM facet_vocabulary WHERE facet = 'estetica' AND key = 'boho'") == [(["vintage"],)]
