"""Vettori del testo dei prodotti (titolo, marca, categoria, descrizione).

Completano i vettori delle foto: la foto mostra l'aspetto, il testo dice quello che non
si vede (Gore-Tex, imbottitura, merino, impermeabile). Stesso modello e stesse
dimensioni delle foto (gemini-embedding-2, 1536), quindi stesso spazio della frase della
domanda. Un vettore per testo diverso: prodotti con lo stesso testo lo condividono e un
testo invariato non si ricalcola.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass
from typing import Callable

from trovai_pipeline.database import prepare_schema
from trovai_pipeline.image_embeddings import DIMENSIONS, MODEL_NAME

MAX_TEXT_CHARS = 2000
MAX_FAILURES_IN_A_ROW = 5


def ensure_text_schema(conn) -> None:
    conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS catalog_text_ai_assets (
            id BIGSERIAL PRIMARY KEY,
            text_sha256 TEXT NOT NULL,
            embedding_model TEXT NOT NULL,
            embedding_dimensions INTEGER NOT NULL,
            embedding vector({DIMENSIONS}) NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (text_sha256, embedding_model, embedding_dimensions)
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS offer_text_embeddings (
            offer_id BIGINT PRIMARY KEY REFERENCES merchant_offers(id) ON DELETE CASCADE,
            asset_id BIGINT NOT NULL REFERENCES catalog_text_ai_assets(id) ON DELETE CASCADE,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)


def product_text(title: str | None, brand: str | None, subcategory: str | None, description: str | None) -> str:
    """Testo del prodotto da trasformare in vettore (spazi ripuliti, lunghezza limitata)."""
    parts = [title or ""]
    if brand:
        parts.append(f"Marca: {brand}")
    if subcategory:
        parts.append(f"Categoria: {subcategory}")
    if description:
        parts.append(description)
    text = re.sub(r"\s+", " ", ". ".join(p.strip() for p in parts if p and p.strip())).strip()
    return text[:MAX_TEXT_CHARS]


def text_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class TextStats:
    offers: int = 0
    text_embeddings_new: int = 0
    text_reused: int = 0
    text_failed: int = 0

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


def enrich_catalog_texts(conn, embed_text: Callable[[str], list[float]], *, limit: int = 0) -> TextStats:
    """Vettore del testo per ogni offerta disponibile; salvato offerta per offerta."""
    from trovai_pipeline.normalized_catalog import ensure_normalized_schema
    from trovai_pipeline.visual_enrichment import ensure_visual_schema

    # crea anche le tabelle del testo e la vista con i vettori
    prepare_schema(conn, ensure_normalized_schema, ensure_visual_schema)
    rows = conn.execute(
        "SELECT id, title, brand, sottocategoria, description FROM catalog_search WHERE availability = 1 ORDER BY id"
        + (" LIMIT ?" if limit else ""), (limit,) if limit else None,
    ).fetchall()
    from trovai_pipeline.pipeline_state import step_state

    state = step_state(conn, "testi", model=MODEL_NAME)  # fatto / fallito / da rivedere per offerta
    conn.commit()
    stats = TextStats()
    failures = 0
    for offer_id, title, brand, subcategory, description in rows:
        if not state.selects(offer_id):
            continue
        stats.offers += 1
        text = product_text(title, brand, subcategory, description)
        if not text:
            continue
        sha = text_sha(text)
        try:
            current = conn.execute("""
                SELECT assets.text_sha256 FROM offer_text_embeddings AS links
                JOIN catalog_text_ai_assets AS assets ON assets.id = links.asset_id
                WHERE links.offer_id = ? AND assets.embedding_model = ? AND assets.embedding_dimensions = ?
            """, (offer_id, MODEL_NAME, DIMENSIONS)).fetchone()
            if current and current[0] == sha:
                stats.text_reused += 1
                state.done([offer_id])
                conn.commit()
                continue
            asset = conn.execute("""
                SELECT id FROM catalog_text_ai_assets
                WHERE text_sha256 = ? AND embedding_model = ? AND embedding_dimensions = ?
            """, (sha, MODEL_NAME, DIMENSIONS)).fetchone()
            if asset:
                stats.text_reused += 1
                asset_id = asset[0]
            else:
                vector = embed_text(text)
                if len(vector) != DIMENSIONS:
                    raise RuntimeError(f"Vettore di {len(vector)} numeri, attesi {DIMENSIONS}.")
                asset_id = conn.execute(f"""
                    INSERT INTO catalog_text_ai_assets (text_sha256, embedding_model, embedding_dimensions, embedding)
                    VALUES (?, ?, ?, CAST(? AS vector({DIMENSIONS}))) RETURNING id
                """, (sha, MODEL_NAME, DIMENSIONS, "[" + ",".join(str(v) for v in vector) + "]")).fetchone()[0]
                stats.text_embeddings_new += 1
            conn.execute("""
                INSERT INTO offer_text_embeddings (offer_id, asset_id) VALUES (?, ?)
                ON CONFLICT (offer_id) DO UPDATE SET asset_id = excluded.asset_id, updated_at = CURRENT_TIMESTAMP
            """, (offer_id, asset_id))
            state.done([offer_id])
            conn.commit()
            failures = 0
        except Exception as exc:  # un testo difettoso non ferma gli altri
            conn.rollback()
            state.failed([offer_id], exc)
            conn.commit()
            stats.text_failed += 1
            failures += 1
            print(f"ERRORE testo offerta {offer_id}: {str(exc)[:200]}")
            if failures >= MAX_FAILURES_IN_A_ROW:
                raise RuntimeError(
                    f"{MAX_FAILURES_IN_A_ROW} testi di fila non riusciti: controlla la connessione o la chiave Gemini. "
                    "I vettori gia' calcolati sono salvati: rilancia lo stesso comando.") from exc
    # Testi non piu' usati da nessuna offerta.
    conn.execute("""
        DELETE FROM catalog_text_ai_assets AS assets
        WHERE NOT EXISTS (SELECT 1 FROM offer_text_embeddings AS links WHERE links.asset_id = assets.id)
    """)
    conn.commit()
    return stats
