"""Controllo in sola lettura: quale immagine ha visto Gemini per ogni prodotto.

Per ogni offerta disponibile scarica l'immagine grande (ricavata dal link
productserve) e la miniatura 200x200, ne calcola l'impronta (SHA-256) e la
confronta con quella salvata in catalog_image_ai_assets: cosi' si sa se l'analisi
e' stata fatta sulla foto grande o sulla miniatura. Stampa anche le dimensioni.
Non scrive nel database e non stampa link o chiavi.

  python -m trovai_pipeline.image_check
"""

from __future__ import annotations

import hashlib
import struct

from trovai_pipeline.config import load_secrets, project_root
from trovai_pipeline.database import connect_database, database_settings
from trovai_pipeline.image_embeddings import download_image, full_size_image_url


def image_size(data: bytes) -> tuple[int, int] | None:
    """Larghezza e altezza di un'immagine JPEG, PNG o WebP (senza librerie esterne)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP" and len(data) >= 30:
        chunk = data[12:16]
        if chunk == b"VP8X":
            width = int.from_bytes(data[24:27], "little") + 1
            height = int.from_bytes(data[27:30], "little") + 1
            return width, height
        if chunk == b"VP8 ":
            width, height = struct.unpack("<HH", data[26:30])
            return width & 0x3FFF, height & 0x3FFF
        if chunk == b"VP8L":
            bits = int.from_bytes(data[21:25], "little")
            return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
        return None
    if data.startswith(b"\xff\xd8"):
        index = 2
        while index + 9 < len(data):
            if data[index] != 0xFF:
                index += 1
                continue
            marker = data[index + 1]
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                index += 2
                continue
            length = struct.unpack(">H", data[index + 2:index + 4])[0]
            if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
                height, width = struct.unpack(">HH", data[index + 5:index + 9])
                return width, height
            index += 2 + length
    return None


def describe(data: bytes | None) -> str:
    if data is None:
        return "non scaricata"
    size = image_size(data)
    return f"{size[0]}x{size[1]}" if size else f"{len(data) // 1024} KB"


def which_was_analyzed(saved_hash: str | None, full: bytes | None, thumb: bytes | None) -> str:
    sha = lambda data: hashlib.sha256(data).hexdigest() if data else None  # noqa: E731
    if not saved_hash:
        return "non analizzata"
    if saved_hash == sha(full):
        return "foto grande"
    if saved_hash == sha(thumb):
        return "MINIATURA"
    return "diversa (foto cambiata dal negozio?)"


def main() -> None:
    secrets = load_secrets()
    settings = database_settings(project_root(), secrets)
    with connect_database(settings) as conn:
        rows = conn.execute("""
            SELECT offers.id, offers.image_link, assets.image_sha256
            FROM merchant_offers AS offers
            LEFT JOIN offer_visual_enrichments AS enrichments ON enrichments.offer_id = offers.id
            LEFT JOIN catalog_image_ai_assets AS assets ON assets.id = enrichments.asset_id
            WHERE offers.availability AND offers.image_link IS NOT NULL
            ORDER BY offers.id
        """).fetchall()
    print(f"{'offerta':>8}  {'foto grande':>12}  {'miniatura':>10}  analizzata")
    counts: dict[str, int] = {}
    for offer_id, link, saved_hash in rows:
        def fetch(url: str) -> bytes | None:
            try:
                return download_image(url)[0]
            except Exception:
                return None
        full_url = full_size_image_url(str(link))
        full = fetch(full_url) if full_url != str(link) else None
        thumb = fetch(str(link))
        result = which_was_analyzed(saved_hash, full, thumb)
        counts[result] = counts.get(result, 0) + 1
        print(f"{offer_id:>8}  {describe(full):>12}  {describe(thumb):>10}  {result}")
    print("\nRiepilogo: " + ", ".join(f"{name}: {count}" for name, count in counts.items()))


if __name__ == "__main__":
    main()
