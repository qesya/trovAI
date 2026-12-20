"""Catalogo di valutazione in uno schema separato: scelta dei prodotti e isolamento da public."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import query
from test_visual_enrichment import FakeGemini, profile
from trovai_pipeline import awin_sync
from trovai_pipeline.catalog_features import enrich_features
from trovai_pipeline.database import (
    CATALOG_RELATIONS,
    FEATURE_RELATIONS,
    SCHEMA_ENV,
    VISUAL_RELATIONS,
    DatabaseConfigurationError,
    connect_database,
    database_settings,
    foreign_relations,
    schema_override,
)
from trovai_pipeline.eval_catalog import select_eval_products
from trovai_pipeline.feed_cleaner import clean_row
from trovai_pipeline.text_embeddings import enrich_catalog_texts
from trovai_pipeline.visual_enrichment import enrich_catalog_images

SCHEMA = "trovai_eval_test"


def product(make_row, **values):
    row = make_row(**values)
    cleaned = clean_row(row)
    assert cleaned is not None
    return cleaned


def test_one_product_per_model_with_photo_and_all_subcategories(make_row):
    products = [
        product(make_row, id="1", title="Felpa Basic Nera taglia M", brand="Alfa"),
        product(make_row, id="2", title="Felpa Basic Nera taglia L", brand="Alfa"),       # stessa felpa
        product(make_row, id="3", title="Felpa Logo Rossa", brand="Alfa"),
        product(make_row, id="4", title="Felpa Cappuccio Grigia", brand="Beta"),
        product(make_row, id="5", title="Zaino Classic Nero", brand="Beta"),
        product(make_row, id="6", title="Piumino Leggero Blu", brand="Gamma"),
        product(make_row, id="7", title="Zaino Senza Foto", brand="Beta", image_link=""),
    ]
    chosen = select_eval_products(products, 10)
    ids = [p.source_product_id for p in chosen]
    assert "2" not in ids and "7" not in ids
    assert sorted(ids) == ["1", "3", "4", "5", "6"]
    # Primo giro: un prodotto per sottocategoria; tra le felpe prima quella col cappuccio
    # (utile alle domande descrittive), poi si alternano le marche.
    first_round = {p.sottocategoria for p in chosen[:3]}
    assert len(first_round) == 3
    felpe = [p.source_product_id for p in chosen if p.sottocategoria == "felpe"]
    assert felpe[0] == "4"
    assert select_eval_products(products, 2) == chosen[:2]


def test_schema_name_is_validated(monkeypatch):
    for bad in ("public", "Eval", "eval;drop", "1eval"):
        monkeypatch.setenv(SCHEMA_ENV, bad)
        with pytest.raises(DatabaseConfigurationError):
            schema_override()
    monkeypatch.setenv(SCHEMA_ENV, "trovai_eval")
    assert schema_override() == "trovai_eval"


@pytest.fixture
def eval_schema(database):
    """Schema di valutazione vuoto, tolto alla fine (le sue colonne usano pgvector di public)."""
    def drop():
        with connect_database(database) as conn:
            conn.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
    drop()
    yield SCHEMA
    drop()


def test_eval_catalog_never_touches_public(database, eval_schema, feed, make_row, monkeypatch):
    # Catalogo "vero" in public, come su Supabase: prodotti e foto gia' analizzate.
    feed([make_row(id="p-1", title="Felpa Pubblica Nera", image_link="https://x.example/p1.jpg"),
          make_row(id="p-2", title="Zaino Pubblico Rosso", image_link="https://x.example/p2.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        enrich_catalog_images(conn, FakeGemini(profile(sottocategoria="felpe", colori_secondari=[])).clients())
    snapshot = (
        "SELECT (SELECT json_agg(t ORDER BY id) FROM (SELECT id, title, search_colors FROM public.catalog_search) t), "
        "(SELECT json_agg(t ORDER BY id) FROM (SELECT id, image_sha256, updated_at FROM public.catalog_image_ai_assets) t), "
        "(SELECT json_agg(t ORDER BY offer_id) FROM (SELECT offer_id, asset_id, updated_at FROM public.offer_visual_enrichments) t), "
        "(SELECT COUNT(*) FROM public.catalog_search_enriched), (SELECT COUNT(*) FROM public.prodotti), "
        "(SELECT COUNT(*) FROM public.offer_text_embeddings), (SELECT COUNT(*) FROM public.catalog_text_ai_assets), "
        "(SELECT json_agg(t ORDER BY product_id, feature) FROM public.catalog_product_features t)"
    )
    public_before = query(database, snapshot)
    assert public_before[0][3] == 2

    # Catalogo di valutazione: feed diverso, schema separato, tutte le fasi.
    monkeypatch.setenv(SCHEMA_ENV, SCHEMA)
    feed([make_row(id="e-1", title="Piumino Valutazione Blu", image_link="https://x.example/e1.jpg"),
          make_row(id="e-2", title="Pantofole Valutazione Grigie", image_link="https://x.example/e2.jpg"),
          make_row(id="e-3", title="Camicia Valutazione Bianca", image_link="https://x.example/e3.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True,
                                      selector=select_eval_products)
    eval_settings = database_settings(Path("."), {
        "DATABASE_URL": f"postgresql://{database.user}:{database.password}@{database.host}:{database.port}/{database.database}"})
    assert eval_settings.schema == SCHEMA
    with connect_database(eval_settings) as conn:
        # Dopo la prima fase le tabelle delle foto esistono solo in public: il controllo
        # della prima fase non le richiede, quello finale si'.
        assert foreign_relations(conn, SCHEMA) == []
        assert foreign_relations(conn, SCHEMA, CATALOG_RELATIONS + VISUAL_RELATIONS) == [
            "catalog_image_ai_assets -> public", "offer_visual_enrichments -> public",
            "catalog_text_ai_assets -> public", "offer_text_embeddings -> public", "catalog_search_enriched -> public"]
    # Prima solo i tag visivi (niente crediti per i vettori), poi i vettori senza rifare l'analisi.
    gemini = FakeGemini(profile(sottocategoria="giacche", colori_secondari=[]))
    with connect_database(eval_settings) as conn:
        enrich_catalog_images(conn, gemini.clients(), embeddings=False)
    assert (gemini.analyze_calls, gemini.embed_calls) == (3, 0)
    with connect_database(eval_settings) as conn:
        assert conn.execute("SELECT COUNT(*) FROM catalog_search_enriched WHERE embedding IS NULL").fetchone()[0] == 3
        enrich_catalog_images(conn, gemini.clients())
    assert (gemini.analyze_calls, gemini.embed_calls) == (3, 3)
    with connect_database(eval_settings) as conn:
        texts = enrich_catalog_texts(conn, lambda text: [0.01] * 1536)
    assert texts.text_embeddings_new == 3
    with connect_database(eval_settings) as conn:
        assert foreign_relations(conn, SCHEMA, CATALOG_RELATIONS + VISUAL_RELATIONS) == []
        assert conn.execute("SELECT COUNT(*) FROM catalog_search_enriched WHERE text_embedding IS NOT NULL").fetchone()[0] == 3
        assert len(conn.execute("SELECT id FROM catalog_search").fetchall()) == 3
        assert len(conn.execute("SELECT id FROM catalog_search_enriched WHERE embedding IS NOT NULL").fetchall()) == 3

    # Schema di valutazione creato prima delle caratteristiche: il passaggio le crea li',
    # senza toccare public (nessuna chiamata Gemini con --senza-gemini).
    with connect_database(eval_settings) as conn:
        for table in FEATURE_RELATIONS:
            conn.execute(f"DROP TABLE IF EXISTS {SCHEMA}.{table} CASCADE")
        assert foreign_relations(conn, SCHEMA, FEATURE_RELATIONS)
    enrich_features(apply=True, use_gemini=False)
    with connect_database(eval_settings) as conn:
        assert foreign_relations(conn, SCHEMA, CATALOG_RELATIONS + VISUAL_RELATIONS + FEATURE_RELATIONS) == []
        assert conn.execute("SELECT COUNT(*) FROM catalog_search WHERE 'imbottito' = ANY(features)").fetchone()[0] >= 1

    # public e' identico: prodotti, foto, collegamenti e viste.
    monkeypatch.delenv(SCHEMA_ENV)
    assert query(database, snapshot) == public_before
    assert query(database, f"SELECT COUNT(*) FROM {SCHEMA}.prodotti") == [(3,)]


def test_solo_falliti_with_nothing_to_redo_stops_at_once(database, eval_schema, monkeypatch, capsys):
    """Nessun prodotto fallito nello schema di valutazione: niente foto, testi o caratteristiche.
    I falliti di public non contano (si guarda solo lo schema in uso)."""
    import sys

    from trovai_pipeline import catalog_features, eval_catalog, pipeline, pipeline_state
    from trovai_pipeline.pipeline_state import StepState

    with connect_database(database) as conn:  # public: un fallito che la valutazione non deve vedere
        StepState(conn, "foto").failed(["1"], "timeout")
        conn.execute(f"CREATE SCHEMA {SCHEMA}")

    def must_not_run(*args, **kwargs):
        raise AssertionError("con niente da rifare non si deve rifare niente")

    monkeypatch.setattr(pipeline, "enrich_images", must_not_run)
    monkeypatch.setattr(pipeline, "enrich_texts", must_not_run)
    monkeypatch.setattr(catalog_features, "enrich_features", must_not_run)
    monkeypatch.setattr(sys, "argv", ["eval_catalog", "--apply", "--schema", SCHEMA, "--solo-falliti", "--con-vettori"])
    monkeypatch.setenv(SCHEMA_ENV, SCHEMA)  # main() lo imposta: cosi' torna com'era dopo il test
    try:
        eval_catalog.main()
    finally:
        pipeline_state.set_only_failed(False)  # modo dell'esecuzione: non deve restare per gli altri test
    out = capsys.readouterr().out
    assert "NIENTE DA RIFARE" in out and "RIEPILOGO DELL'ESECUZIONE" in out
