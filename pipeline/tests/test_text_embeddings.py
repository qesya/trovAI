"""Vettori del testo dei prodotti: stesso modello e dimensioni delle foto, riuso dei testi uguali."""

from __future__ import annotations

from conftest import query
from trovai_pipeline import awin_sync
from trovai_pipeline.database import connect_database
from trovai_pipeline.image_embeddings import DIMENSIONS, MODEL_NAME
from trovai_pipeline.text_embeddings import enrich_catalog_texts, product_text


class FakeTextEmbedder:
    def __init__(self):
        self.texts: list[str] = []

    def __call__(self, text: str) -> list[float]:
        self.texts.append(text)
        return [0.001 * (len(self.texts))] * DIMENSIONS


def test_product_text_joins_fields_and_limits_length():
    assert product_text("Sneakers Guide Tr Gtx", "saucony", "sneakers", "Tomaia in  mesh,\n dettagli in GORE-TEX.") == (
        "Sneakers Guide Tr Gtx. Marca: saucony. Categoria: sneakers. Tomaia in mesh, dettagli in GORE-TEX.")
    assert product_text("Felpa", None, None, None) == "Felpa"
    assert len(product_text("x", None, None, "a" * 5000)) == 2000


def test_text_vectors_are_saved_reused_and_recomputed(database, feed, make_row):
    feed([
        make_row(id="t-1", title="Sneakers Impermeabili Trail", description="Dettagli in GORE-TEX"),
        make_row(id="t-2", title="Felpa Basic Grigia", description="Cotone"),
    ])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    embed = FakeTextEmbedder()
    with connect_database(database) as conn:
        stats = enrich_catalog_texts(conn, embed)
    assert (stats.offers, stats.text_embeddings_new, stats.text_reused) == (2, 2, 0)
    assert any("GORE-TEX" in text for text in embed.texts)
    # La vista ha il vettore del testo, con modello e dimensioni.
    assert query(database, f"""
        SELECT COUNT(*) FROM catalog_search_enriched
        WHERE text_embedding IS NOT NULL AND text_embedding_model = '{MODEL_NAME}' AND text_embedding_dimensions = {DIMENSIONS}
    """) == [(2,)]

    # Testi invariati: nessuna nuova chiamata.
    with connect_database(database) as conn:
        again = enrich_catalog_texts(conn, embed)
    assert (again.text_embeddings_new, again.text_reused, len(embed.texts)) == (0, 2, 2)

    # Descrizione cambiata: solo quel testo si ricalcola, il vecchio vettore non usato sparisce.
    with connect_database(database) as conn:
        conn.execute("UPDATE catalog_products SET description = 'Cotone biologico' WHERE description = 'Cotone'")
        conn.commit()
    changed = query(database, "SELECT COUNT(*) FROM catalog_search WHERE description = 'Cotone biologico'")[0][0]
    with connect_database(database) as conn:
        third = enrich_catalog_texts(conn, embed)
    assert changed == 1
    assert (third.text_embeddings_new, len(embed.texts)) == (1, 3)
    assert query(database, "SELECT COUNT(*) FROM catalog_text_ai_assets") == [(2,)]


def test_same_text_shares_one_vector(database, feed, make_row):
    feed([
        make_row(id="s-1", title="Zaino Classico Nero", description="Zaino in tela", size="taglia unica"),
        make_row(id="s-2", title="Zaino Classico Nero", description="Zaino in tela", size="taglia unica",
                 ean="0000000000017"),
    ])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    embed = FakeTextEmbedder()
    with connect_database(database) as conn:
        stats = enrich_catalog_texts(conn, embed)
    offers = query(database, "SELECT COUNT(*) FROM catalog_search")[0][0]
    assert stats.text_embeddings_new == 1
    assert stats.text_reused == offers - 1
    assert query(database, "SELECT COUNT(DISTINCT asset_id) FROM offer_text_embeddings") == [(1,)]


def test_database_from_before_text_vectors_still_rebuilds_the_view(database, feed, make_row):
    """Database con le tabelle delle foto ma senza quelle del testo (versione precedente):
    ricreare la vista non deve fallire."""
    from trovai_pipeline.normalized_catalog import ensure_normalized_schema
    from trovai_pipeline.visual_enrichment import ensure_visual_schema

    feed([make_row(id="o-1", title="Felpa Vecchia Versione")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        ensure_visual_schema(conn)
        conn.execute("DROP VIEW catalog_search_enriched")
        conn.execute("DROP TABLE offer_text_embeddings")
        conn.execute("DROP TABLE catalog_text_ai_assets")
        conn.commit()
    with connect_database(database) as conn:
        ensure_normalized_schema(conn)  # prima: relation "offer_text_embeddings" does not exist
    assert query(database, "SELECT COUNT(*) FROM catalog_search_enriched") == [(1,)]
