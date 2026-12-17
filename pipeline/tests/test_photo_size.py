"""Foto per Gemini: originale a grandezza piena, rimpicciolita se troppo pesante, miniatura solo
se l'originale non si scarica."""

from __future__ import annotations

import dataclasses
import io
import os

from PIL import Image

from conftest import query
from trovai_pipeline import awin_sync
from trovai_pipeline.database import connect_database
from trovai_pipeline.image_embeddings import download_for_gemini, shrink_photo
from trovai_pipeline.visual_enrichment import enrich_catalog_images

THUMB = "https://productserve.com/w/200/h/200/image.jpg?url=ssl:shop.example/foto/felpa.jpg"
FULL = "https://shop.example/foto/felpa.jpg"


def _photo(width: int, height: int, *, noise: bool = False) -> bytes:
    image = Image.frombytes("RGB", (width, height), os.urandom(width * height * 3)) if noise \
        else Image.new("RGB", (width, height), (120, 30, 40))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def test_heavy_original_is_shrunk_not_replaced_by_the_thumbnail():
    big = _photo(2400, 1800, noise=True)
    assert len(big) > 4_000_000
    data, mime, source, original = download_for_gemini(THUMB, lambda url: (big, "image/png") if url == FULL
                                                        else (b"mini", "image/jpeg"))
    assert source == "ridotta" and mime == "image/jpeg" and original == big
    assert len(data) <= 4_000_000
    with Image.open(io.BytesIO(data)) as image:
        assert max(image.size) <= 1600


def test_light_original_is_sent_as_it_is_and_thumbnail_only_when_original_fails():
    light = _photo(800, 600)
    assert download_for_gemini(THUMB, lambda url: (light, "image/png"))[2] == "originale"

    def no_original(url):
        if url == FULL:
            raise OSError("403")
        return b"mini", "image/jpeg"

    data, _, source, _ = download_for_gemini(THUMB, no_original)
    assert (data, source) == (b"mini", "miniatura")
    # Link del negozio (non productserve): e' gia' l'originale.
    assert download_for_gemini(FULL, lambda url: (light, "image/png"))[2] == "originale"


def test_shrink_keeps_going_until_it_fits():
    data, _ = shrink_photo(_photo(3000, 3000, noise=True), max_bytes=300_000)
    assert len(data) <= 300_000


def test_visual_step_records_where_the_photo_comes_from(database, feed, make_row, capsys):
    from test_visual_enrichment import FakeGemini, profile

    feed([make_row(id="p-1", title="Felpa Basic Nera", image_link=THUMB)])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="felpe"))
    clients = gemini.clients()

    def no_original(url):
        if url == FULL:
            raise OSError("403")
        return b"mini", "image/jpeg"

    with connect_database(database) as conn:
        stats = enrich_catalog_images(conn, dataclasses.replace(clients, download=no_original), embeddings=False)
    assert stats.photos_thumbnail == 1 and stats.as_dict()["foto_in_miniatura"] == 1
    assert query(database, "SELECT photo_source FROM catalog_image_ai_assets") == [("miniatura",)]
    assert "letta la miniatura" in capsys.readouterr().out
