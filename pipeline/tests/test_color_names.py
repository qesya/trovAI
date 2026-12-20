"""Colore ad albero: colore fondamentale, tonalita', nome della sfumatura e sinonimi letti da
Gemini (coerenti con il colore reale); tabella dei colori simili."""

from __future__ import annotations

from conftest import query
from test_visual_enrichment import FakeGemini, profile
from trovai_pipeline import awin_sync
from trovai_pipeline.color_similarity import DEFAULT_SIMILAR_COLORS
from trovai_pipeline.database import connect_database
from trovai_pipeline.visual_enrichment import PALETTE, VISUAL_TAGS_VERSION, visual_color_names, enrich_catalog_images


def names(**overrides):
    values = dict(colore_principale="rosso", nome_sfumatura="Bordeaux", sinonimi_colore=["vinaccia", "Borgogna"],
                  confidenza_nome_sfumatura=95, confidenza_generale=95)
    values.update(overrides)
    return profile(**values).model_dump()


def test_names_only_when_sure_and_about_the_search_color():
    assert visual_color_names(names(), ["rosso"]) == ["bordeaux", "vinaccia", "borgogna"]
    assert visual_color_names(names(), []) == ["bordeaux", "vinaccia", "borgogna"]
    # Poco sicuro, foto poco sicura, colore di ricerca diverso, multicolore: niente nomi.
    assert visual_color_names(names(confidenza_nome_sfumatura=70), ["rosso"]) == []
    assert visual_color_names(names(confidenza_generale=70), ["rosso"]) == []
    assert visual_color_names(names(), ["nero"]) == []
    assert visual_color_names(names(colore_principale="multicolore"), []) == []


def test_names_are_clean():
    # Niente doppioni, niente il solo colore base o la sola tonalita', al massimo 6.
    messy = names(nome_sfumatura=" Rosso  Fuoco ", sinonimi_colore=["rosso", "scuro", "rosso fuoco", "ciliegia",
                                                                       "a", "b", "c", "d", "e"])
    assert visual_color_names(messy, ["rosso"]) == ["rosso fuoco", "ciliegia", "a", "b", "c", "d"]
    assert visual_color_names(names(nome_sfumatura="", sinonimi_colore=[]), ["rosso"]) == []


def test_profile_and_prompt_describe_the_color_tree():
    from trovai_pipeline.visual_enrichment import PROMPT

    assert "un rosso acceso non e' mai 'bordeaux'" in PROMPT
    assert "colore_principale e' il colore fondamentale" in PROMPT
    # Nuova versione dei tag: le foto gia' lette vengono rilette con i nomi della sfumatura.
    assert VISUAL_TAGS_VERSION >= "2026-11-30"


def test_similar_colors_use_the_palette_and_go_both_ways():
    for color, similar in DEFAULT_SIMILAR_COLORS.items():
        assert color in PALETTE and all(s in PALETTE for s in similar), color
        assert color not in similar
        for other in similar:
            assert color in DEFAULT_SIMILAR_COLORS.get(other, []), f"{color} -> {other}"
    assert DEFAULT_SIMILAR_COLORS["marrone"][0] == "beige"
    assert "arancione" in DEFAULT_SIMILAR_COLORS["rosso"]


def test_view_has_color_names_and_table_keeps_user_rows(database, feed, make_row):
    feed([make_row(id="r-1", title="Felpa Logo", color="rosso", image_link="https://x.example/r1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        enrich_catalog_images(conn, FakeGemini(profile(
            sottocategoria="felpe", colore_principale="rosso", colori_secondari=[], nome_sfumatura="bordeaux",
            sinonimi_colore=["vinaccia"], confidenza_nome_sfumatura=95, confidenza_generale=95)).clients())
        conn.execute("UPDATE color_similarity SET similar_colors = '{arancione}', origin = 'utente' WHERE color = 'marrone'")
    rows = query(database, "SELECT color_names FROM catalog_search WHERE merchant_product_id = 'r-1'")
    assert sorted(rows[0][0]) == ["bordeaux", "vinaccia"]
    # Un nuovo giro della pipeline aggiorna i colori simili predefiniti, non quelli cambiati a mano.
    from trovai_pipeline.normalized_catalog import ensure_normalized_schema

    with connect_database(database) as conn:
        ensure_normalized_schema(conn)
    similar = dict(query(database, "SELECT color, similar_colors FROM color_similarity"))
    assert similar["marrone"] == ["arancione"]
    assert similar["rosso"] == DEFAULT_SIMILAR_COLORS["rosso"]


def test_photos_only_on_an_older_catalog_adds_the_names_column(database, feed, make_row):
    # Catalogo creato prima della colonna: rileggere solo le foto (--solo-immagini) non deve fallire.
    feed([make_row(id="o-1", title="Felpa Logo", color="rosso", image_link="https://x.example/o1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        conn.execute("DROP VIEW IF EXISTS catalog_search_enriched CASCADE")
        conn.execute("DROP VIEW IF EXISTS catalog_search CASCADE")
        conn.execute("ALTER TABLE merchant_offers DROP COLUMN visual_color_names")
        enrich_catalog_images(conn, FakeGemini(profile(
            sottocategoria="felpe", colore_principale="rosso", colori_secondari=[], nome_sfumatura="bordeaux",
            sinonimi_colore=[], confidenza_nome_sfumatura=95, confidenza_generale=95)).clients())
    rows = query(database, "SELECT visual_color_names FROM merchant_offers")
    assert rows == [(["bordeaux"],)]


def test_names_of_another_parent_color_are_dropped():
    # "navy" e "oliva" nell'albero sono sotto blu e verde: per un rosso non valgono.
    wrong = names(nome_sfumatura="navy", sinonimi_colore=["oliva", "vinaccia"])
    assert visual_color_names(wrong, ["rosso"]) == ["vinaccia"]
    # Una sfumatura nuova (non nell'albero) va sotto il colore madre letto.
    assert visual_color_names(names(nome_sfumatura="rosso ciliegia", sinonimi_colore=[]), ["rosso"]) == ["rosso ciliegia"]


def test_photo_prompt_carries_the_database_tree():
    from trovai_pipeline import feed_cleaner
    from trovai_pipeline.color_vocabulary import default_color_tree
    from trovai_pipeline.visual_enrichment import photo_prompt

    prompt = photo_prompt("felpa rossa")
    assert "- rosso: bordeaux (scuro, borgogna" in prompt
    assert "Mai una sfumatura che\n  nell'albero appartiene a un altro colore madre" in prompt
    assert prompt.endswith("Prodotto secondo il negozio: felpa rossa")
    # L'albero letto dal database sostituisce quello predefinito.
    tree = default_color_tree() + [dict(key="salvia", parent="verde", shade="chiaro", terms=["salvia", "sage"],
                                        ambiguous_terms=[], tones_sure=[], tones_possible=[])]
    try:
        feed_cleaner.use_color_tree(tree)
        assert "salvia (chiaro, sage)" in photo_prompt()
    finally:
        feed_cleaner.use_color_tree(default_color_tree())
