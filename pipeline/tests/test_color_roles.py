"""Colori principali (anche due alla pari) e secondari (15-49%) di ogni offerta."""

from __future__ import annotations

from conftest import query
from test_visual_enrichment import FakeGemini, profile
from trovai_pipeline import awin_sync
from trovai_pipeline.database import connect_database
from trovai_pipeline.feed_cleaner import clean_row, explicit_feed_colors
from trovai_pipeline.visual_enrichment import color_roles, enrich_catalog_images


def tags(main, *secondary):
    return {"colore_principale": main, "colori_secondari": [{"colore": c, "quota": q} for c, q in secondary]}


def test_explicit_feed_colors():
    assert explicit_feed_colors("Black/White") == ["nero", "bianco"]
    assert explicit_feed_colors("bianco e nero") == ["bianco", "nero"]
    assert explicit_feed_colors("Black - Red") == ["nero", "rosso"]
    assert explicit_feed_colors(None, "Felpa Logo Bianco/Nero") == ["bianco", "nero"]
    # Un colore solo, una sfumatura, multicolore o un codice di modello: nessuna coppia.
    for column, title in [("Nero", None), ("blu navy", None), ("Multicolor", None),
                          (None, "Giacca CWU-45/P Nera"), (None, "Felpa 1/2 Zip Blu")]:
        assert explicit_feed_colors(column, title) == []


def test_principal_and_secondary_from_the_photo():
    # 70% bianco, 30% nero: bianco principale, nero secondario.
    assert color_roles(["bianco"], None, tags("bianco", ("nero", 30))) == (["bianco"], ["nero"])
    # Alla pari (50/50, o entro 5 punti): entrambi principali.
    assert color_roles(["bianco"], None, tags("bianco", ("nero", 50))) == (["bianco", "nero"], [])
    assert color_roles(["blu"], None, tags("blu", ("nero", 45), ("bianco", 7))) == (["blu", "nero"], [])
    # Sotto il 15% non e' un colore secondario (zip, logo, cuciture).
    assert color_roles(["blu"], None, tags("blu", ("bianco", 10))) == (["blu"], [])
    # Tre colori: 50% rosso, 30% blu, 20% bianco.
    assert color_roles(["rosso"], None, tags("rosso", ("blu", 30), ("bianco", 20))) == (["rosso"], ["blu", "bianco"])


def test_feed_declares_two_principal_colors():
    assert color_roles(["nero"], ["nero", "bianco"], tags("nero", ("bianco", 30))) == (["nero", "bianco"], [])
    # Senza foto vale comunque quello che dichiara il negozio.
    assert color_roles(["nero"], ["nero", "bianco"], None) == (["nero", "bianco"], [])


def test_photo_that_does_not_confirm_adds_nothing():
    # Il negozio dice nero, la foto un bianco dominante: la foto non aggiunge colori.
    assert color_roles(["nero"], None, tags("bianco", ("nero", 40))) == (["nero"], [])
    # Foto non affidabile (letture lontane): niente secondari.
    assert color_roles([], None, tags("nero", ("bianco", 30)), photo_reliable=False) == ([], [])
    # Multicolore: valgono i colori di ricerca gia' decisi, nessun secondario in piu'.
    assert color_roles(["multicolore", "rosso", "blu"], None, tags("multicolore", ("rosso", 30))) == (
        ["multicolore", "rosso", "blu"], [])


def test_print_colors_are_secondary_even_below_15_percent():
    from trovai_pipeline.visual_enrichment import visible_colors

    # Maglietta panna con un grande logo nero: il nero copre ~10% ma si vede, e' secondario.
    shirt = {**tags("beige", ("nero", 10)), "fantasia": "logo grande", "colori_fantasia": ["nero"]}
    assert color_roles(["beige"], None, shirt) == (["beige"], ["nero"])
    assert visible_colors(shirt) == ["beige", "nero"]
    # Righe bianche e rosse senza quota: entrambe secondarie, mai principali alla pari.
    stripes = {**tags("blu"), "fantasia": "righe", "colori_fantasia": ["bianco", "rosso", "blu"]}
    assert color_roles(["blu"], None, stripes) == (["blu"], ["bianco", "rosso"])
    # Tinta unita: i colori della "fantasia" non contano; i dettagli piccoli nemmeno.
    plain = {**tags("nero"), "fantasia": "tinta unita", "colori_fantasia": ["bianco"],
             "dettagli": [{"tipo": "logo", "colore": "bianco", "posizione": "petto"}]}
    assert color_roles(["nero"], None, plain) == (["nero"], [])
    # La foto non conferma il colore del negozio: niente aggiunte, nemmeno dalla stampa.
    assert color_roles(["rosso"], None, shirt) == (["rosso"], [])


def test_view_exposes_principal_and_secondary(database, feed, make_row):
    feed([
        make_row(id="w-1", title="Felpa Logo Bianca", color="bianco", image_link="https://x.example/w1.jpg"),
        make_row(id="bw-1", title="Felpa Logo", color="Black/White", image_link="https://x.example/bw1.jpg"),
        make_row(id="n-1", title="Felpa Senza Foto", color="nero", image_link=""),
    ])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        enrich_catalog_images(conn, FakeGemini(profile(sottocategoria="felpe", colore_principale="bianco",
                                                       colori_secondari=[{"colore": "nero", "quota": 30}])).clients())
    rows = {r[0]: (r[1], r[2]) for r in query(
        database, "SELECT merchant_product_id, principal_colors, secondary_colors FROM catalog_search")}
    assert rows["w-1"] == (["bianco"], ["nero"])
    assert sorted(rows["bw-1"][0]) == ["bianco", "nero"] and rows["bw-1"][1] == []
    # Offerta senza foto: il colore del negozio, nessun secondario.
    assert rows["n-1"] == (["nero"], [])


def test_clean_row_keeps_explicit_colors(make_row):
    product = clean_row(make_row(title="Felpa Logo", color="Black/White"))
    assert product.feed_colors == ["nero", "bianco"]
