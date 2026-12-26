"""Confronto dei modelli di vettori (passo 1.6): copia dello schema, vettori del modello locale,
servizio per il sito. Lo schema di partenza non si tocca mai."""

from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

import pytest

from test_visual_enrichment import FakeGemini, profile
from trovai_pipeline import awin_sync
from trovai_pipeline.database import SCHEMA_ENV, connect_database, database_settings
from trovai_pipeline.text_embeddings import enrich_catalog_texts
from trovai_pipeline.vector_compare import (
    CANDIDATES, STORED_DIMENSIONS, compute_vectors, copy_schema, make_handler, padded, site_settings,
)
from trovai_pipeline.visual_enrichment import enrich_catalog_images

PNG = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


class FakeEmbedder:
    name = "modello-prova"
    dimensions = 4

    def __init__(self):
        self.texts: list[str] = []
        self.images = 0

    def embed_text(self, text):
        self.texts.append(text)
        return [1.0, 0.0, 0.0, 0.0]

    def embed_image(self, data):
        self.images += 1
        return [0.0, 1.0, 0.0, 0.0]


def settings_for(schema, monkeypatch, url):
    monkeypatch.setenv(SCHEMA_ENV, schema)
    return database_settings(Path("."), {"DATABASE_URL": url})


@pytest.fixture
def eval_catalog(database, feed, make_row, monkeypatch, postgres_settings):
    """Un piccolo catalogo di valutazione nello schema trovai_eval, con vettori "Gemini"."""
    url = f"postgresql://{postgres_settings.user}:{postgres_settings.password}@{postgres_settings.host}:" \
          f"{postgres_settings.port}/{postgres_settings.database}"
    with connect_database(database) as conn:
        conn.execute("DROP SCHEMA IF EXISTS trovai_eval CASCADE")
        conn.execute("DROP SCHEMA IF EXISTS trovai_eval_prova CASCADE")
        conn.execute("CREATE SCHEMA trovai_eval")
    source = settings_for("trovai_eval", monkeypatch, url)
    feed([make_row(id="v-1", title="Felpa Rossa", brand="Diesel", image_link="https://x.example/v1.png"),
          make_row(id="v-2", title="Giacca Nera", brand="Rains", image_link="https://x.example/v2.png")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(source) as conn:
        enrich_catalog_images(conn, FakeGemini(profile(colori_secondari=[])).clients(), embeddings=False)
        conn.execute("UPDATE catalog_image_ai_assets SET embedding = CAST(? AS vector(1536)), "
                     "embedding_model = 'gemini-embedding-2', embedding_dimensions = 1536",
                     ("[" + ",".join(["0.5"] * 1536) + "]",))
        conn.commit()
        enrich_catalog_texts(conn, lambda text: [0.25] * 1536)
        conn.commit()
    yield url
    # Via gli schemi di prova (con l'estensione dei vettori, se e' finita li'): i test dopo
    # ripartono da un database pulito.
    with connect_database(database) as conn:
        conn.execute("DROP SCHEMA IF EXISTS trovai_eval_prova CASCADE")
        conn.execute("DROP SCHEMA IF EXISTS trovai_eval CASCADE")


def test_padded_vectors_keep_true_dimensions():
    assert padded([1.0, 2.0], 2).count(",") == STORED_DIMENSIONS - 1
    with pytest.raises(ValueError):
        padded([1.0, 2.0, 3.0], 2)
    assert CANDIDATES["clipstral"].dimensions == 1024 and CANDIDATES["siglip2"].dimensions == 768
    assert "IA_FORNITORE_VETTORI=locale" in site_settings("clipstral")
    assert "IA_DIMENSIONI_VETTORI=1024" in site_settings("clipstral")


def test_copy_and_compute_never_touch_the_source(eval_catalog, monkeypatch):
    source = settings_for("trovai_eval", monkeypatch, eval_catalog)
    with connect_database(source) as conn:
        before = conn.execute("SELECT embedding_model, embedding_dimensions FROM catalog_image_ai_assets").fetchall()
        texts_before = conn.execute("SELECT count(*), max(id) FROM catalog_text_ai_assets").fetchone()
        sequence_before = conn.execute("SELECT last_value FROM catalog_text_ai_assets_id_seq").fetchone()[0]
    target = settings_for("trovai_eval_prova", monkeypatch, eval_catalog)
    with connect_database(target) as conn:
        result = copy_schema(conn, "trovai_eval", "trovai_eval_prova")
        assert result["tabelle"] > 5 and result["viste"] >= 2
        # Le viste della copia leggono le tabelle della copia, non quelle di partenza.
        definition = conn.execute("SELECT pg_get_viewdef('trovai_eval_prova.catalog_search_enriched'::regclass, true)"
                                  ).fetchone()[0]
        assert "trovai_eval." not in definition
        # Chiuse alle API pubbliche come le altre tabelle del catalogo.
        assert conn.execute("SELECT relrowsecurity FROM pg_class WHERE oid = 'trovai_eval_prova.catalog_products'::regclass"
                            ).fetchone()[0] is True
        embedder = FakeEmbedder()
        stats = compute_vectors(conn, embedder, lambda link: (PNG, "image/png"))
        assert stats["foto"] == 2 and stats["testi"] == 2 and stats["errori"] == 0
        rows = conn.execute("SELECT text_embedding_model, text_embedding_dimensions, embedding_model, "
                            "embedding_dimensions FROM catalog_search_enriched").fetchall()
        assert set(rows) == {("modello-prova", 4, "modello-prova", 4)}
        # Zeri in fondo fino a 1536 (la somiglianza coseno non cambia).
        stored = json.loads(conn.execute("SELECT embedding::text FROM catalog_image_ai_assets LIMIT 1").fetchone()[0])
        assert len(stored) == STORED_DIMENSIONS and stored[:4] == [0.0, 1.0, 0.0, 0.0] and not any(stored[4:])
        assert len(embedder.texts) == 2 and any("diesel" in t.lower() for t in embedder.texts), embedder.texts
    with connect_database(source) as conn:
        assert conn.execute("SELECT embedding_model, embedding_dimensions FROM catalog_image_ai_assets").fetchall() == before
        assert conn.execute("SELECT count(*), max(id) FROM catalog_text_ai_assets").fetchone() == texts_before
        assert conn.execute("SELECT last_value FROM catalog_text_ai_assets_id_seq").fetchone()[0] == sequence_before


def test_copy_refuses_unsafe_names_and_existing_copies(eval_catalog, monkeypatch):
    target = settings_for("trovai_eval_prova", monkeypatch, eval_catalog)
    with connect_database(target) as conn:
        for source, name in (("trovai_eval", "public"), ("trovai_eval", "altro"), ("public", "public_copia")):
            with pytest.raises(SystemExit):
                copy_schema(conn, source, name)
        copy_schema(conn, "trovai_eval", "trovai_eval_prova")
        with pytest.raises(SystemExit, match="esiste gia'"):
            copy_schema(conn, "trovai_eval", "trovai_eval_prova")
        assert copy_schema(conn, "trovai_eval", "trovai_eval_prova", replace=True)["tabelle"] > 5
    # Mai calcolare i vettori in uno schema che non e' una copia (ad esempio quello di partenza).
    with connect_database(settings_for("trovai_eval", monkeypatch, eval_catalog)) as conn:
        with pytest.raises(SystemExit, match="non e' una copia"):
            compute_vectors(conn, FakeEmbedder(), lambda link: (PNG, "image/png"))


def test_server_answers_with_model_and_true_dimensions():
    from http.server import ThreadingHTTPServer

    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(FakeEmbedder()))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/vettore"

    def post(body):
        request = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    try:
        assert post({"testo": "felpa rossa", "modello": "modello-prova"}) == (
            200, {"vettore": [1.0, 0.0, 0.0, 0.0], "modello": "modello-prova", "dimensioni": 4})
        status, body = post({"testo": "felpa", "modello": "un-altro"})
        assert status == 409 and body["modello"] == "modello-prova"
        assert post({"testo": ""})[0] == 400
    finally:
        server.shutdown()
        server.server_close()


class FakeConnection:
    """Risponde alle letture di compute_vectors (una grafica con ritaglio) e registra le scritture."""

    def __init__(self):
        self.updates: list[tuple[str, tuple]] = []

    def execute(self, sql, params=()):
        rows: list[tuple] = []
        if "current_schema()" in sql:
            rows = [("trovai_eval_prova",)]
        elif "obj_description" in sql:
            rows = [("copia per il confronto dei vettori (passo 1.6) da trovai_eval",)]
        elif "FROM pg_type" in sql:
            rows = [("extensions",)]
        elif "to_regclass" in sql:
            rows = [("catalog_product_prints",)]
        elif sql.startswith("UPDATE"):
            self.updates.append((sql, params))
        elif "SELECT id FROM catalog_product_prints" in sql:
            rows = [(7,)]
        elif "SELECT id, product_id, riquadro, foto" in sql:
            rows = [(7, 1, [0, 0, 1000, 1000], 1)]

        class Result:
            def fetchall(self):
                return rows

            def fetchone(self):
                return rows[0] if rows else None

        return Result()

    def commit(self):
        pass

    def rollback(self):
        pass


def test_print_vectors_keep_the_column_type(monkeypatch):
    # Il vettore appena calcolato non deve prendere il posto del tipo SQL della colonna.
    from trovai_pipeline import catalog_prints

    class Photos:
        def __init__(self, conn, download):
            pass

        def get(self, product_id, number):
            return PNG, "image/png"

    monkeypatch.setattr(catalog_prints, "_PhotoCache", Photos)
    monkeypatch.setattr(catalog_prints, "print_embedding_text", lambda conn, print_id: "Stampa: un gatto")
    monkeypatch.setattr(catalog_prints, "crop_box", lambda data, box: (data, "image/jpeg"))
    conn = FakeConnection()
    stats = compute_vectors(conn, FakeEmbedder(), lambda link: (PNG, "image/png"))
    assert stats["grafiche"] == 1 and stats["ritagli"] == 1 and stats["errori"] == 0
    assert len(conn.updates) == 2
    assert all('CAST(? AS "extensions".vector(1536))' in sql for sql, _ in conn.updates)
