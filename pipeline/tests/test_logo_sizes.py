"""Grandezza del logo per tipo di articolo: neutri (scarpe, occhiali...) e tipi nuovi decisi da Gemini."""

from __future__ import annotations

import json

import pytest

from conftest import query
from trovai_pipeline import awin_sync
from trovai_pipeline.catalog_features import apply_feature_rules, enrich_features_with_gemini
from trovai_pipeline.database import connect_database
from trovai_pipeline.logo_sizes import (
    DEFAULT_LOGO_SIZE_TYPES,
    classify_new_types,
    drop_sizes_on_neutral,
    logo_size_prompt,
    neutral_products,
)


def test_defaults_shoes_and_small_accessories_are_neutral():
    for neutral in ("sneakers", "mocassini", "occhiali", "cinture", "portafogli", "calze"):
        assert DEFAULT_LOGO_SIZE_TYPES[neutral] is False, neutral
    for sized in ("borse", "zaini", "cappelli"):
        assert DEFAULT_LOGO_SIZE_TYPES[sized] is True, sized
    text = logo_size_prompt({"portachiavi": {"tipo": "accessori", "esempi": ["Portachiavi Nike in pelle"]}})
    assert '"sottocategoria": "portachiavi"' in text and "Portachiavi Nike in pelle" in text


@pytest.fixture
def shop(database, feed, make_row):
    feed([
        make_row(id="s-1", title="Sneakers Runner", brand="Nike", description="Sneakers con maxi logo laterale",
                 product_type="scarpe", image_link="https://x.example/s1.jpg"),
        make_row(id="f-1", title="Felpa Logo", brand="Nike", description="Felpa con piccolo logo sul petto",
                 product_type="felpe", image_link="https://x.example/f1.jpg"),
        make_row(id="k-1", title="Portachiavi Swoosh", brand="Nike", description="Portachiavi in pelle con piccolo logo inciso",
                 product_type="accessori", image_link="https://x.example/k1.jpg"),
    ])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        # Un tipo che la lista predefinita non conosce.
        conn.execute("UPDATE catalog_products SET sottocategoria = 'portachiavi', product_type = 'accessori' "
                     "WHERE source_title ILIKE 'Portachiavi%'")
        conn.execute("UPDATE catalog_products SET sottocategoria = 'sneakers', product_type = 'scarpe' "
                     "WHERE source_title ILIKE 'Sneakers%'")
        conn.execute("UPDATE catalog_products SET sottocategoria = 'felpe', product_type = 'abbigliamento' "
                     "WHERE source_title ILIKE 'Felpa%'")
        conn.commit()
    return database


def _features(database, offer):
    return {r[0] for r in query(database, f"SELECT unnest(features) FROM catalog_search WHERE merchant_product_id = '{offer}'")}


def test_new_types_clothing_by_rule_others_by_gemini_once(shop):
    prompts: list[str] = []

    def generate(prompt: str) -> str:
        prompts.append(prompt)
        return json.dumps([{"sottocategoria": "portachiavi", "grandezza_logo": False}])

    with connect_database(shop) as conn:
        stats = classify_new_types(conn, generate)
        assert classify_new_types(conn, generate)["tipi_logo_nuovi"] == 0  # gia' classificato
    assert stats == {"tipi_logo_nuovi": 1, "tipi_logo_classificati": 1}
    assert len(prompts) == 1 and "Portachiavi Swoosh" in prompts[0] and "felpe" not in prompts[0]
    rows = dict((r[0], (r[1], r[2])) for r in query(shop, "SELECT sottocategoria, has_size, origin FROM logo_size_types"))
    assert rows["portachiavi"] == (False, "gemini")
    assert rows["felpe"] == (True, "regola")


def test_without_gemini_a_new_type_waits_and_keeps_sizes(shop):
    with connect_database(shop) as conn:
        stats = classify_new_types(conn, None)
        assert stats["tipi_logo_nuovi"] == 1
        assert not any(t == "portachiavi" for (t,) in conn.execute("SELECT sottocategoria FROM logo_size_types").fetchall())


def test_neutral_items_keep_only_the_logo_and_match_any_size(shop):
    with connect_database(shop) as conn:
        classify_new_types(conn, lambda prompt: json.dumps([{"sottocategoria": "portachiavi", "grandezza_logo": False}]))
        stats = apply_feature_rules(conn)
        conn.commit()
        # "maxi logo" sulle sneakers: la grandezza diventa "con logo" (stessa fonte).
        sneakers = query(shop, """SELECT feature, source FROM catalog_product_features AS f
            JOIN catalog_products AS p ON p.id = f.product_id WHERE p.source_title = 'Sneakers Runner'""")
        assert ("con logo", "testo") in sneakers
        assert not any(feature in ("logo piccolo", "logo grande") for feature, _ in sneakers)
        assert stats["grandezze_logo_tolte"] >= 1
        assert drop_sizes_on_neutral(conn) == 0
        assert len(neutral_products(conn)) == 2
    # Nella vista l'articolo neutro con un logo vale per tutte e due le grandezze.
    assert {"con logo", "logo piccolo", "logo grande"} <= _features(shop, "s-1")
    assert {"con logo", "logo piccolo", "logo grande"} <= _features(shop, "k-1")
    felpa = _features(shop, "f-1")
    assert {"con logo", "logo piccolo"} <= felpa and "logo grande" not in felpa
    # La grandezza data solo perche' non conta e' "neutra": il sito mette prima chi ce l'ha davvero.
    neutral = query(shop, "SELECT feature_confidence FROM catalog_search WHERE merchant_product_id = 's-1'")[0][0]
    assert neutral["logo grande"] == "neutra" and neutral["logo piccolo"] == "neutra" and neutral["con logo"] != "neutra"
    sure = query(shop, "SELECT feature_confidence FROM catalog_search WHERE merchant_product_id = 'f-1'")[0][0]
    assert sure["logo piccolo"] != "neutra"


def test_gemini_is_not_asked_the_logo_size_on_neutral_items(shop):
    prompts: list[str] = []

    def generate(prompt: str, images=()) -> str:
        prompts.append(prompt)
        ids = [item["id"] for item in json.loads(prompt[prompt.rindex("\n[") + 1:])]
        return json.dumps([{"id": i, "features": []} for i in ids])

    with connect_database(shop) as conn:
        classify_new_types(conn, lambda prompt: json.dumps([{"sottocategoria": "portachiavi", "grandezza_logo": False}]))
        apply_feature_rules(conn)
        conn.execute("DELETE FROM catalog_products WHERE source_title ILIKE 'Felpa%'")
        conn.commit()
        enrich_features_with_gemini(conn, generate)
    assert prompts and all("- logo piccolo (" not in p and "- logo grande (" not in p for p in prompts)
    assert any("- con logo (" in p for p in prompts)


def test_a_logo_gemini_does_not_see_has_no_size_even_on_neutral_items(shop):
    # Sneakers: il negozio scrive il logo, Gemini guarda la foto e non lo vede ("dal testo").
    with connect_database(shop) as conn:
        apply_feature_rules(conn)
        conn.execute("""INSERT INTO catalog_product_features (product_id, feature, source, confidence)
            SELECT id, 'con logo', 'gemini', 'dal testo' FROM catalog_products WHERE source_title = 'Sneakers Runner'
            ON CONFLICT DO NOTHING""")
        conn.commit()
    features = _features(shop, "s-1")
    assert "con logo" in features and not features & {"logo piccolo", "logo standard", "logo grande"}
    confidence = query(shop, "SELECT feature_confidence FROM catalog_search WHERE merchant_product_id = 's-1'")[0][0]
    assert confidence["con logo"] == "non in foto"
