"""Vettori pgvector e tag visivi su PostgreSQL reale, con Gemini finto."""

from __future__ import annotations

import pytest

from conftest import query

from trovai_pipeline import awin_sync
from trovai_pipeline.database import connect_database
from trovai_pipeline.image_embeddings import DIMENSIONS
from trovai_pipeline.visual_enrichment import (
    PROMPT,
    ColorCheck,
    ColorReview,
    VisualClients,
    VisualProfile,
    decide_search_colors,
    enrich_catalog_images,
    shop_context,
    visual_values,
)

pytestmark = pytest.mark.postgres  # i test senza database non usano le fixture PostgreSQL


def profile(**overrides) -> VisualProfile:
    values = dict(
        tipo_articolo="borsa da viaggio", sottocategoria="borse", confidenza_sottocategoria=95,
        colore_principale="oro", colori_secondari=[{"colore": "nero", "quota": 30}], fantasia="tinta unita", colori_fantasia=[],
        materiale_visivo="denim", confidenza_materiale="alta", finiture=["opaco"],
        dettagli=[{"tipo": "logo", "colore": "nero", "posizione": "fianco"}], testo_visibile=["LOGO"],
        forma=["manici corti"], stile=["casual"], stagione=[], descrizione_visiva="Borsa gialla opaca.",
        confidenza_generale=92, sfumatura="medio",
    )
    values.update(overrides)
    return VisualProfile.model_validate(values)


class FakeGemini:
    def __init__(self, result: VisualProfile, review: dict | None = None, check: dict | None = None):
        self.result, self.embed_calls, self.analyze_calls = result, 0, 0
        self.review_result, self.review_calls = review, 0
        # Seconda lettura del colore: di norma conferma la prima.
        self.check_result, self.check_calls = check, 0

    def clients(self) -> VisualClients:
        def embed(data, mime):
            self.embed_calls += 1
            return [0.001 * (i % 7) for i in range(DIMENSIONS)]

        def analyze(data, mime, context=""):
            self.analyze_calls += 1
            self.last_context = context
            return self.result

        def review(data, mime, feed_color, tags):
            self.review_calls += 1
            return ColorReview.model_validate(self.review_result)

        def check_color(data, mime):
            self.check_calls += 1
            # La tonalita' e' obbligatoria: se il test non la indica, e' quella della prima lettura.
            return ColorCheck.model_validate({
                "colore_principale": self.result.colore_principale, "confidenza": 95,
                "sfumatura": self.result.sfumatura, "confidenza_sfumatura": self.result.confidenza_sfumatura,
                **(self.check_result or {})})

        # Ogni URL ha la sua "immagine": due offerte con lo stesso URL condividono la foto.
        return VisualClients(embed=embed, analyze=analyze, download=lambda url: (url.encode(), "image/jpeg"),
                             review=review if self.review_result else None, check_color=check_color)


@pytest.mark.parametrize("values, expected", [
    ({}, {"color": "giallo", "material": "denim", "sottocategoria": "borse"}),
    ({"confidenza_generale": 60}, {"material": "denim", "sottocategoria": "borse"}),  # foto poco chiara
    ({"confidenza_materiale": "media"}, {"color": "giallo", "sottocategoria": "borse"}),
    ({"sottocategoria": "astronavi"}, {"color": "giallo", "material": "denim"}),       # fuori elenco
    ({"colore_principale": "sconosciuto"}, {"material": "denim", "sottocategoria": "borse"}),
    # Cotone, lana, pelle o camoscio non si riconoscono con certezza da una foto.
    ({"materiale_visivo": "cotone"}, {"color": "giallo", "sottocategoria": "borse"}),
    ({"materiale_visivo": "pelle"}, {"color": "giallo", "sottocategoria": "borse"}),
])
def test_visual_values_follow_objective_thresholds(values, expected):
    tags = profile(**values).model_dump()
    tags["verifica_colore"] = {"colore_principale": tags["colore_principale"], "confidenza": 95}
    assert visual_values(tags) == expected


@pytest.mark.parametrize("main_confidence, check, filled", [
    (92, {"colore_principale": "oro", "confidenza": 95}, True),     # due letture concordi e sicure
    (92, {"colore_principale": "rosa", "confidenza": 95}, False),   # le due letture non coincidono
    (92, {"colore_principale": "oro", "confidenza": 70}, False),    # seconda lettura poco sicura
    (85, {"colore_principale": "oro", "confidenza": 95}, False),    # prima lettura sotto il 90%
    (92, None, False),                                              # seconda lettura mancante
])
def test_color_from_photo_needs_two_matching_confident_readings(main_confidence, check, filled):
    tags = profile(confidenza_generale=main_confidence).model_dump()
    if check:
        tags["verifica_colore"] = check
    assert ("color" in visual_values(tags)) is filled


def test_vectors_and_tags_fill_only_empty_fields(database, feed, make_row):
    feed([
        make_row(id="a-1", title="Borsa a spalla Nera", image_link="https://x.example/1.jpg"),
        make_row(id="a-2", title="Borsa a spalla Viaggio", image_link="https://x.example/2.jpg"),
        make_row(id="a-3", title="Borsa a spalla Viaggio XL", image_link="https://x.example/2.jpg"),  # stessa foto
    ])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile())
    with connect_database(database) as conn:
        stats = enrich_catalog_images(conn, gemini.clients())

    assert (stats.offers, stats.images_unique, gemini.embed_calls, gemini.analyze_calls) == (3, 2, 2, 2)
    assert query(database, "SELECT COUNT(*), MIN(vector_dims(embedding)) FROM catalog_image_ai_assets") == [(2, DIMENSIONS)]
    rows = {row[0]: row[1:] for row in query(database, """
        SELECT merchant_product_id, color, material, effective_color, color_conflict, filled_fields
        FROM catalog_search_enriched ORDER BY 1""")}
    # Il negozio dice nero, la foto e' soprattutto gialla con il nero secondario: colori
    # lontani, quindi conflitto da verificare. Senza una seconda opinione che confermi la
    # foto, il colore scritto dal negozio resta.
    assert rows["a-1"][:4] == ("nero", "denim", "nero", True)
    assert rows["a-1"][4] == {"material": "denim"}
    # Campi vuoti completati dalla foto, anche nella tabella storica prodotti.
    assert rows["a-2"][:3] == ("giallo", "denim", "giallo")
    assert rows["a-2"][4] == {"color": "giallo", "material": "denim"}
    assert query(database, "SELECT color FROM prodotti WHERE source_product_id = 'a-2'") == [("giallo",)]

    # Seconda esecuzione: nessuna nuova chiamata, provenienza conservata.
    with connect_database(database) as conn:
        again = enrich_catalog_images(conn, gemini.clients())
    assert (gemini.embed_calls, gemini.analyze_calls, again.reused) == (2, 2, 3)
    assert query(database, "SELECT filled_fields, color_resolution FROM offer_visual_enrichments o "
                           "JOIN merchant_offers m ON m.id = o.offer_id WHERE m.source_product_id = 'a-2'") == [
        ({"color": "giallo", "material": "denim"}, "visione_per_campo_feed_vuoto")]

    # Ricostruzione del catalogo: i valori del feed tornano, la foto li ricompleta dalla cache.
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    assert query(database, "SELECT color FROM catalog_search WHERE merchant_product_id = 'a-2'") == [(None,)]
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    assert gemini.analyze_calls == 2
    assert query(database, "SELECT color FROM catalog_search WHERE merchant_product_id = 'a-2'") == [("giallo",)]


def test_profile_values_are_kept_in_the_vocabulary():
    from trovai_pipeline.visual_enrichment import normalize_profile

    # Letture salvate prima che i colori madre fossero fissi nello schema: si ripuliscono lo stesso.
    raw = profile(fantasia="scozzese").model_dump()
    raw["colori_secondari"] = [{"colore": "Gold", "quota": 20}, {"colore": "multitarget", "quota": 20}]
    raw["dettagli"] = [{"tipo": "stampa", "colore": "multitarget", "posizione": "tasca"}]
    clean = normalize_profile(raw)
    assert clean["colori_secondari"] == [{"colore": "giallo", "quota": 20}]
    assert clean["dettagli"][0]["colore"] == "sconosciuto"
    assert clean["fantasia"] == "altro"


def test_fills_no_longer_allowed_are_removed(database, feed, make_row):
    feed([make_row(id="a-9", title="Felpa Basic", image_link="https://x.example/9.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="felpe", materiale_visivo="denim"))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    assert query(database, "SELECT material FROM catalog_search") == [("denim",)]
    # Le regole cambiano (nuova versione dei tag): il valore messo dalla foto va tolto.
    gemini.result = profile(sottocategoria="felpe", materiale_visivo="cotone")
    with connect_database(database) as conn:
        conn.execute("UPDATE catalog_image_ai_assets SET visual_tags_version = 'vecchia'")
        enrich_catalog_images(conn, gemini.clients())
    assert query(database, "SELECT material FROM catalog_search") == [(None,)]
    assert query(database, "SELECT material FROM prodotti") == [(None,)]
    assert query(database, "SELECT jsonb_exists(filled_fields, 'material') FROM offer_visual_enrichments") == [(False,)]


def test_second_run_calls_gemini_only_for_what_changed(database, feed, make_row):
    """Deduplica: SHA-256 per l'immagine, versione dei tag e modello del vettore."""
    feed([make_row(id="d-1", title="Felpa Basic Nera", image_link="https://x.example/d1.jpg"),
          make_row(id="d-2", title="Felpa Basic Blu", image_link="https://x.example/d2.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="felpe"))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
        assert (gemini.embed_calls, gemini.analyze_calls) == (2, 2)
        # Nulla cambiato: zero chiamate.
        enrich_catalog_images(conn, gemini.clients())
        assert (gemini.embed_calls, gemini.analyze_calls) == (2, 2)
        # Versione dei tag superata su una foto: si rifanno solo i suoi tag, non il vettore.
        conn.execute("UPDATE catalog_image_ai_assets SET visual_tags_version = 'vecchia' WHERE id = (SELECT MIN(id) FROM catalog_image_ai_assets)")
        enrich_catalog_images(conn, gemini.clients())
        assert (gemini.embed_calls, gemini.analyze_calls) == (2, 3)
        # Vettore di un altro modello: non e' confrontabile, si ricalcola (solo il vettore).
        conn.execute("UPDATE catalog_image_ai_assets SET embedding_model = 'altro-modello' WHERE id = (SELECT MIN(id) FROM catalog_image_ai_assets)")
        enrich_catalog_images(conn, gemini.clients())
        assert (gemini.embed_calls, gemini.analyze_calls) == (3, 3)
    assert query(database, "SELECT DISTINCT embedding_model FROM catalog_image_ai_assets") == [("gemini-embedding-2",)]


def test_images_only_command_does_not_touch_the_catalog(monkeypatch):
    import sys

    from trovai_pipeline import pipeline

    calls = []
    monkeypatch.setattr(pipeline, "enrich_images", lambda **kw: calls.append(kw) or {"offers": 0})
    monkeypatch.setattr(pipeline, "bootstrap_clean_catalog", lambda **kw: pytest.fail("il catalogo non va ricostruito"))
    # Dopo le foto si traducono i loro tag in caratteristiche (senza ricostruire il catalogo).
    monkeypatch.setattr(pipeline, "enrich_features", lambda **kw: calls.append(("caratteristiche", kw)) or {})
    monkeypatch.setattr(sys, "argv", ["trovai-pipeline", "--apply", "--solo-immagini"])
    pipeline.main()
    assert calls == [{"apply": True, "limit": 0}, ("caratteristiche", {"apply": True})]



# --- Contrasto netto tra colore del feed e foto ----------------------------------

def _review(decisione, colore="blu", confidenza=90):
    return {"decisione": decisione, "colore_foto": colore, "confidenza": confidenza, "motivazione_breve": "x"}


@pytest.mark.parametrize("feed, filled, tags, review, expected", [
    ("nero", None, {"colore_principale": "nero"}, None, (["nero"], "feed_conservato")),
    # Il nero c'e' come colore secondario: nessun contrasto.
    ("nero", None, {"colore_principale": "blu", "colori_secondari": [{"colore": "nero", "quota": 30}]}, None,
     (["nero"], "feed_conservato")),
    # Il nero c'e' solo in un dettaglio minuscolo, la foto e' blu (colore vicino) e la seconda
    # lettura conferma il blu con sicurezza: due letture di Gemini uguali valgono piu' del negozio.
    ("nero", None, {"colore_principale": "blu", "colori_secondari": [{"colore": "nero", "quota": 5}]},
     _review("usa_foto"), (["blu"], "foto_corregge_feed_vicino")),
    # Foto poco chiara: nessun contrasto, vale il feed.
    ("nero", None, {"colore_principale": "blu", "confidenza_generale": 70}, None, (["nero"], "feed_conservato")),
    ("nero", None, {"colore_principale": "blu"}, _review("usa_foto"), (["blu"], "foto_corregge_feed_vicino")),
    # Seconda lettura assente, poco sicura, di un altro colore o "entrambi": vince il negozio,
    # il colore della foto resta trovabile in fondo.
    ("nero", None, {"colore_principale": "blu"}, None, (["nero", "blu"], "feed_con_colore_vicino")),
    ("nero", None, {"colore_principale": "blu"}, _review("usa_foto", "blu", 80), (["nero", "blu"], "feed_con_colore_vicino")),
    ("nero", None, {"colore_principale": "blu"}, _review("usa_foto", "viola"), (["nero", "blu"], "feed_con_colore_vicino")),
    ("nero", None, {"colore_principale": "blu"}, _review("entrambi"), (["nero", "blu"], "feed_con_colore_vicino")),
    # Negozio grigio, foto marrone chiaro, la seconda lettura conferma: vince la foto.
    ("grigio", None, {"colore_principale": "marrone"}, _review("usa_foto", "marrone", 95),
     (["marrone"], "foto_corregge_feed_vicino")),
    ("nero", None, {"colore_principale": "blu"}, _review("non_conclusivo"), (["nero", "blu"], "feed_con_colore_vicino")),
    ("nero", None, {"colore_principale": "blu"}, _review("mantieni_feed"), (["nero", "blu"], "feed_con_colore_vicino")),
    # Multicolore: nessuna correzione, valgono tutti i colori visibili.
    ("multicolore", None, {"colore_principale": "blu", "colori_secondari": [{"colore": "rosso", "quota": 30},
                                                                          {"colore": "oro", "quota": 20}]}, None,
     (["multicolore", "blu", "rosso", "giallo"], "multicolore")),
    (None, "rosa", {"colore_principale": "rosa"}, None, (["rosa"], "visione_per_campo_feed_vuoto")),
])
def test_search_colors_decision(feed, filled, tags, review, expected):
    tags = {"colori_secondari": [], "confidenza_generale": 92, **tags}
    assert decide_search_colors(feed, filled, tags, review) == expected


def test_close_conflict_keeps_shop_color_when_second_opinion_is_unsure(database, feed, make_row):
    feed([make_row(id="c-1", title="Felpa Basic Nera", image_link="https://x.example/c1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="felpe", colore_principale="blu", colori_secondari=[]), _review("entrambi"))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    # Colori vicini (nero e blu), la seconda lettura dice "entrambi": vince il negozio. Il
    # blu della foto resta trovabile, ma contestato (in fondo ai risultati).
    assert gemini.review_calls == 1
    assert query(database, "SELECT color, search_colors, visual_colors, disputed_colors FROM catalog_search") == [
        ("nero", ["nero", "blu"], ["blu"], ["blu"])]
    assert query(database, "SELECT source_color, color_resolution FROM offer_visual_enrichments") == [
        ("nero", "feed_con_colore_vicino")]
    # Se il negozio cambia colore, la decisione presa sul colore vecchio non vale piu'.
    with connect_database(database) as conn:
        conn.execute("UPDATE merchant_offers SET offer_color = 'rosso'")
    assert query(database, "SELECT search_colors FROM catalog_search") == [(["rosso"],)]


def test_second_opinion_sees_shop_color_name_and_is_redone_when_instructions_change(database, feed, make_row):
    from trovai_pipeline.visual_enrichment import REVIEW_VERSION, shop_color_text

    assert shop_color_text("rosso", "bordeaux", "scuro") == "rosso (bordeaux, scuro)"
    assert shop_color_text("rosso") == "rosso"
    assert shop_color_text("rosso", "rosso", None) == "rosso"
    feed([make_row(id="c-1", title="Maglione Grigio", color="grigio", image_link="https://x.example/c1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="maglioni", colore_principale="marrone", colori_secondari=[]),
                        _review("entrambi", "marrone", 95))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
        enrich_catalog_images(conn, gemini.clients())
    # Seconda opinione salvata con la sua versione: la seconda volta si riusa.
    assert gemini.review_calls == 1
    assert query(database, "SELECT color_review_json->>'versione' FROM offer_visual_enrichments") == [(REVIEW_VERSION,)]
    # Istruzioni cambiate (versione diversa): si rifa'.
    with connect_database(database) as conn:
        conn.execute("UPDATE offer_visual_enrichments SET color_review_json = color_review_json - 'versione'")
        enrich_catalog_images(conn, gemini.clients())
    assert gemini.review_calls == 2


def test_close_conflict_photo_wins_when_second_opinion_agrees(database, feed, make_row):
    feed([make_row(id="c-1", title="Maglione Grigio", color="grigio", image_link="https://x.example/c1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="maglioni", colore_principale="marrone", colori_secondari=[]),
                        _review("usa_foto", "marrone", 95))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    # Negozio grigio, due letture di Gemini sicure: marrone. Il grigio non vale piu'.
    assert gemini.review_calls == 1
    assert query(database, "SELECT color, search_colors, disputed_colors FROM catalog_search") == [
        ("grigio", ["marrone"], [])]
    assert query(database, "SELECT color_resolution FROM offer_visual_enrichments") == [("foto_corregge_feed_vicino",)]


def test_ambiguous_conflict_keeps_both_colors(database, feed, make_row):
    feed([make_row(id="c-2", title="Pantaloni Chino Beige", image_link="https://x.example/c2.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="pantaloni", colore_principale="verde", colori_secondari=[]),
                        _review("entrambi", "verde"))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    assert query(database, "SELECT color, search_colors FROM catalog_search") == [("beige", ["beige", "verde"])]


def test_without_visual_data_search_colors_are_the_feed_color(database, feed, make_row):
    feed([make_row(id="c-3", title="Felpa Basic Nera")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    assert query(database, "SELECT search_colors, visual_colors FROM catalog_search") == [(["nero"], [])]


def test_catalog_from_an_older_version_gets_the_new_columns(database, feed, make_row):
    feed([make_row(id="v-1", title="Felpa Basic Nera", image_link="https://x.example/v1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        conn.execute("DROP VIEW catalog_search CASCADE")
        conn.execute("ALTER TABLE product_variants DROP COLUMN search_colors, DROP COLUMN search_colors_source, "
                     "DROP COLUMN visual_colors")
        enrich_catalog_images(conn, FakeGemini(profile(sottocategoria="felpe", colore_principale="nero")).clients())
    assert query(database, "SELECT search_colors FROM catalog_search") == [(["nero"],)]



def test_small_details_are_not_secondary_colors():
    from trovai_pipeline.visual_enrichment import normalize_profile, visible_colors

    # Sandalo marrone: suola nera estesa (conta), fibbia dorata minuscola (non conta).
    tags = normalize_profile(profile(colore_principale="marrone", colori_secondari=[
        {"colore": "nero", "quota": 25}, {"colore": "oro", "quota": 3}]).model_dump())
    assert visible_colors(tags) == ["marrone", "nero"]
    # Tag di una versione precedente, senza quota: i secondari non contano.
    assert visible_colors({"colore_principale": "marrone", "colori_secondari": ["nero"]}) == ["marrone"]



def test_second_color_reading_decides_and_is_done_once(database, feed, make_row):
    feed([make_row(id="k-1", title="Ciabatta Boston Softbed", image_link="https://x.example/k1.jpg"),
          make_row(id="k-2", title="Felpa Basic Nera", image_link="https://x.example/k2.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    # Feed senza colore per la ciabatta: la seconda lettura vede un altro colore -> campo vuoto.
    gemini = FakeGemini(profile(sottocategoria="ciabatte", colore_principale="rosa", colori_secondari=[]),
                        check={"colore_principale": "marrone", "confidenza": 95})
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
        enrich_catalog_images(conn, gemini.clients())
    # Una seconda lettura solo per la foto senza colore nel feed, e una volta sola.
    assert gemini.check_calls == 1
    assert query(database, "SELECT merchant_product_id, color FROM catalog_search ORDER BY 1") == [
        ("k-1", None), ("k-2", "nero")]



@pytest.mark.parametrize("url, expected", [
    ("https://images2.productserve.com/?w=200&h=200&bg=white&trim=5&t=letterbox"
     "&url=ssl%3Acdn.shopify.com%2Fs%2Ffiles%2F1%2Ffiles%2F1033089_side.jpg%3Fv%3D17&feedId=56315&k=abc",
     "https://cdn.shopify.com/s/files/1/files/1033089_side.jpg?v=17"),
    ("https://images2.productserve.com/?w=200&url=http%3A%2F%2Fshop.example%2Fa.jpg", "http://shop.example/a.jpg"),
    ("https://cdn.shop.example/a.jpg", "https://cdn.shop.example/a.jpg"),          # gia' originale
    ("https://images2.productserve.com/?w=200&h=200", "https://images2.productserve.com/?w=200&h=200"),
])
def test_analysis_uses_the_full_size_image(url, expected):
    from trovai_pipeline.image_embeddings import full_size_image_url

    assert full_size_image_url(url) == expected


def test_thumbnail_is_used_when_the_full_image_cannot_be_downloaded(database, feed, make_row):
    thumb = "https://images2.productserve.com/?w=200&url=ssl%3Acdn.example%2Fbig.jpg"
    feed([make_row(id="t-1", title="Felpa Basic Nera", image_link=thumb)])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    downloaded = []

    def download(url):
        downloaded.append(url)
        if url.startswith("https://cdn.example"):
            raise RuntimeError("404")
        return url.encode(), "image/jpeg"

    clients = FakeGemini(profile(sottocategoria="felpe", colore_principale="nero")).clients()
    clients.download = download
    with connect_database(database) as conn:
        stats = enrich_catalog_images(conn, clients)
    assert downloaded == ["https://cdn.example/big.jpg", thumb]
    assert stats.failed == 0



def test_images_no_longer_used_are_removed_after_a_complete_run(database, feed, make_row):
    feed([make_row(id="o-1", title="Felpa Basic Nera", image_link="https://x.example/o1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="felpe", colore_principale="nero"))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
        # Il negozio cambia la foto: la vecchia immagine resta senza offerta.
        conn.execute("UPDATE merchant_offers SET image_link = 'https://x.example/o1-new.jpg'")
        # Un giro parziale (limite) non cancella nulla.
        partial = enrich_catalog_images(conn, gemini.clients(), limit=1)
    assert partial.orphans_removed == 0
    assert query(database, "SELECT COUNT(*) FROM catalog_image_ai_assets") == [(2,)]
    with connect_database(database) as conn:
        complete = enrich_catalog_images(conn, gemini.clients())
    assert complete.orphans_removed == 1
    assert query(database, "SELECT image_link FROM catalog_image_ai_assets") == [("https://x.example/o1-new.jpg",)]
    # Le offerte esaurite tengono la loro immagine.
    with connect_database(database) as conn:
        conn.execute("UPDATE merchant_offers SET availability = FALSE")
        enrich_catalog_images(conn, gemini.clients())
    assert query(database, "SELECT COUNT(*) FROM catalog_image_ai_assets") == [(1,)]



@pytest.mark.parametrize("text, expected", [
    ("Pantaloni lunghi da uomo o donna di colore nero.", "Pantaloni lunghi di colore nero."),
    ("Felpa unisex nera, con cappuccio.", "Felpa nera, con cappuccio."),
    ("Scarpa per bambini rossa.", "Scarpa rossa."),
    ("Giacca nera con colletto.", "Giacca nera con colletto."),
])
def test_visual_description_never_states_a_gender(text, expected):
    from trovai_pipeline.visual_enrichment import without_gender_words

    assert without_gender_words(text) == expected


def test_gender_hint_from_photo_is_only_a_ranking_signal(database, feed, make_row):
    feed([make_row(id="g-1", title="Abito Lungo Rosso", image_link="https://x.example/g1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="abiti", colore_principale="rosso", destinazione_tipica="donna",
                                descrizione_visiva="Abito lungo rosso da donna."))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    # Il campo genere resta vuoto: la foto da' solo un indizio per l'ordinamento.
    assert query(database, "SELECT gender, visual_gender_hint FROM catalog_search") == [(None, "donna")]
    assert query(database, "SELECT gender FROM prodotti") == [(None,)]
    assert query(database, "SELECT visual_description FROM catalog_image_ai_assets") == [("Abito lungo rosso.",)]


def test_visual_shade_always_saved_with_its_confidence_but_only_for_the_search_color():
    from trovai_pipeline.visual_enrichment import uncertain_photo_shade, visual_shade

    sure = {"colore_principale": "rosso", "sfumatura": "scuro", "confidenza_sfumatura": 95, "confidenza_generale": 95}
    assert visual_shade(sure, ["rosso"]) == ("scuro", "alta")
    # Prodotto senza colore confermato: la tonalita' riguarda il colore probabile della foto.
    assert visual_shade(sure, []) == ("scuro", "alta")
    # Lettura meno sicura: si salva lo stesso, con la sua confidenza.
    assert visual_shade({**sure, "confidenza_sfumatura": 80}, ["rosso"]) == ("scuro", "buona")
    assert visual_shade({**sure, "confidenza_generale": 85}, ["rosso"]) == ("scuro", "buona")
    assert visual_shade({**sure, "confidenza_sfumatura": 50}, ["rosso"]) == ("scuro", "media")
    # Multicolore: la tonalita' d'insieme (Gemini la da' sempre).
    assert visual_shade({**sure, "colore_principale": "multicolore"}, []) == ("scuro", "alta")
    # Il colore di ricerca e' un altro (il negozio ha vinto su un colore lontano), tonalita' non
    # letta (letture vecchie): niente tonalita' dalla foto.
    assert visual_shade(sure, ["blu"]) == (None, None)
    assert visual_shade({**sure, "sfumatura": "non_determinabile"}, ["rosso"]) == (None, None)
    # Colore della foto non affidabile: sicura solo la tonalita' su cui le due letture concordano.
    agreed = {**sure, "verifica_colore": {"sfumatura": "scuro", "confidenza_sfumatura": 90}}
    assert uncertain_photo_shade(agreed) == ("scuro", "alta")
    assert uncertain_photo_shade({**sure, "verifica_colore": {"sfumatura": "medio", "confidenza_sfumatura": 90}}) == \
        ("scuro", "media")


def test_visual_shade_saved_on_the_variant(database, feed, make_row):
    feed([make_row(id="s-1", title="Felpa Bordeaux", colour="rosso", image_link="https://x.example/s1.jpg"),
          make_row(id="s-2", title="Felpa Azzurra", colour="verde", image_link="https://x.example/s2.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="felpe", colore_principale="rosso", colori_secondari=[],
                                sfumatura="scuro", confidenza_sfumatura=95))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    rows = dict(query(database, "SELECT color, visual_shade FROM catalog_search"))
    assert rows["rosso"] == "scuro"
    # Il colore della foto (rosso) non e' quello di ricerca (verde): la sfumatura non vale.
    assert rows["verde"] is None


def test_unknown_shade_is_normalized():
    from trovai_pipeline.visual_enrichment import normalize_profile

    assert normalize_profile({"sfumatura": "scurissimo"})["sfumatura"] == "non_determinabile"


def test_color_label_follows_photo_color_when_reading_changes(database, feed, make_row):
    feed([make_row(id="j-1", title="Jeans Relaxed Mud", image_link="https://x.example/j1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    grey = FakeGemini(profile(sottocategoria="jeans", colore_principale="grigio", colori_secondari=[]))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, grey.clients())
    assert query(database, "SELECT color, color_label FROM catalog_search JOIN product_color_variants "
                           "ON product_color_variants.id = catalog_search.color_variant_id") == [("grigio", "grigio")]
    # Una lettura successiva non conferma piu' il grigio: tolto anche dall'etichetta.
    unsure = FakeGemini(profile(sottocategoria="jeans", colore_principale="grigio", colori_secondari=[],
                                confidenza_generale=70))
    with connect_database(database) as conn:
        conn.execute("UPDATE catalog_image_ai_assets SET visual_tags_version = 'vecchia'")
        enrich_catalog_images(conn, unsure.clients())
    assert query(database, "SELECT color, color_label FROM catalog_search JOIN product_color_variants "
                           "ON product_color_variants.id = catalog_search.color_variant_id") == [(None, None)]


def test_photo_color_readings():
    from trovai_pipeline.visual_enrichment import photo_color_readings

    sure = {"colore_principale": "nero", "confidenza_generale": 95,
            "verifica_colore": {"colore_principale": "nero", "confidenza": 90}}
    assert photo_color_readings(sure) == ["nero"]
    assert photo_color_readings(sure, ["grigio"], None) == ["grigio", "nero"]
    # Letture poco sicure non contano.
    assert photo_color_readings({**sure, "verifica_colore": {"colore_principale": "viola", "confidenza": 85}}) == ["nero"]
    assert photo_color_readings({**sure, "confidenza_generale": 80}, "grigio") == ["grigio", "nero"]


def test_photo_readings_that_disagree_make_the_color_uncertain(database, feed, make_row):
    feed([make_row(id="j-3", title="Jeans Relaxed Mud", image_link="https://x.example/j3.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    row_sql = ("SELECT color, search_colors, uncertain_colors, visual_shade, color_label FROM catalog_search "
               "JOIN product_color_variants ON product_color_variants.id = catalog_search.color_variant_id")
    grey = FakeGemini(profile(sottocategoria="jeans", colore_principale="grigio", colori_secondari=[]))
    black = FakeGemini(profile(sottocategoria="jeans", colore_principale="nero", colori_secondari=[],
                               sfumatura="scuro", confidenza_sfumatura=95))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, grey.clients())
    # La tonalita' c'e' sempre (qui poco sicura): si salva con la sua confidenza.
    assert query(database, row_sql) == [("grigio", ["grigio"], [], "medio", "grigio")]
    # Nuova analisi della stessa foto: nero, anch'esso sicuro. Il colore non cambia: diventa incerto.
    with connect_database(database) as conn:
        conn.execute("UPDATE catalog_image_ai_assets SET visual_tags_version = 'vecchia'")
        enrich_catalog_images(conn, black.clients())
    assert query(database, row_sql) == [(None, [], ["grigio", "nero"], "scuro", None)]
    assert query(database, "SELECT color_resolution FROM offer_visual_enrichments") == [("colore_incerto",)]
    assert query(database, "SELECT color FROM prodotti") == [(None,)]
    # Un'altra analisi che dice di nuovo grigio non lo riempie: resta incerto.
    with connect_database(database) as conn:
        conn.execute("UPDATE catalog_image_ai_assets SET visual_tags_version = 'vecchia'")
        enrich_catalog_images(conn, grey.clients())
    assert query(database, "SELECT color, uncertain_colors FROM catalog_search") == [(None, ["grigio", "nero"])]


def test_feed_color_is_never_uncertain(database, feed, make_row):
    feed([make_row(id="j-4", title="Jeans Neri", colour="nero", image_link="https://x.example/j4.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        enrich_catalog_images(conn, FakeGemini(profile(sottocategoria="jeans", colore_principale="grigio",
                                                       colori_secondari=[])).clients())
    assert query(database, "SELECT color, uncertain_colors FROM catalog_search") == [("nero", [])]


def test_stale_color_label_from_an_earlier_reading_makes_the_color_uncertain(database, feed, make_row):
    feed([make_row(id="j-2", title="Jeans Relaxed Mud", image_link="https://x.example/j2.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    black = FakeGemini(profile(sottocategoria="jeans", colore_principale="nero", colori_secondari=[]))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, black.clients())
        # Situazione lasciata da una versione precedente: etichetta di una vecchia lettura
        # (grigio) diversa dal colore riempito poi (nero): le letture non concordano.
        conn.execute("UPDATE product_color_variants SET color_label = 'grigio'")
        enrich_catalog_images(conn, black.clients())
    assert query(database, "SELECT color, uncertain_colors, color_label FROM catalog_search JOIN product_color_variants "
                           "ON product_color_variants.id = catalog_search.color_variant_id") == [(None, ["nero", "grigio"], None)]


def test_gemini_sees_the_shop_color_as_a_hint():
    assert shop_context("Felpa Logo", "felpe", ["rosso"], "bordeaux", "scuro") == \
        "Felpa Logo (sottocategoria: felpe) [colore secondo il negozio: rosso (bordeaux, scuro)]"
    assert shop_context("Felpa", None, ["nero"]) == "Felpa [colore secondo il negozio: nero]"
    assert shop_context("Felpa", None, None, "bordeaux") == "Felpa"
    assert "indizio da verificare" in PROMPT and "vale la foto: non copiare il negozio" in PROMPT
    # Il colore principale resta una lettura indipendente della foto (scopre i colori sbagliati del negozio).
    assert "colore_principale e i colori secondari li decidi SOLO\n  guardando la foto" in PROMPT


def test_shop_color_reaches_gemini_with_the_photo(database, feed, make_row):
    feed([make_row(id="b-2", title="Felpa Logo", colour="Bordeaux", image_link="https://x.example/b2.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="felpe", colore_principale="rosso", colori_secondari=[]))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    assert "[colore secondo il negozio: rosso (bordeaux, scuro)]" in gemini.last_context


def test_color_filled_from_the_photo_is_not_sent_as_the_shop_color(database, feed, make_row):
    feed([make_row(id="n-1", title="Felpa Logo", colour="", image_link="https://x.example/n1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="felpe", colore_principale="nero", colori_secondari=[],
                                confidenza_generale=98))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
        assert query(database, "SELECT offer_color FROM merchant_offers") == [("nero",)]
        # Rilettura (nuova versione dei tag): il nero l'aveva dato la foto, non il negozio.
        conn.execute("UPDATE catalog_image_ai_assets SET visual_tags_version = 'vecchia'")
        enrich_catalog_images(conn, gemini.clients())
    assert gemini.analyze_calls == 2 and "colore secondo il negozio" not in gemini.last_context


def test_feed_shade_name_is_kept_and_the_photo_tonality_wins(database, feed, make_row):
    feed([make_row(id="b-1", title="Felpa Logo", colour="Bordeaux", image_link="https://x.example/b1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    # Senza lettura della foto: la tonalita' ricavata dal nome del negozio fa da riserva.
    assert query(database, "SELECT color, color_name, shade FROM catalog_search") == [("rosso", "bordeaux", "scuro")]
    # La foto (Gemini, sicuro) dice "medio": la tonalita' di Gemini ha sempre la precedenza.
    gemini = FakeGemini(profile(sottocategoria="felpe", colore_principale="rosso", colori_secondari=[],
                                sfumatura="medio", confidenza_sfumatura=95))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    assert query(database, "SELECT color, color_name, visual_shade, shade FROM catalog_search") == [
        ("rosso", "bordeaux", "medio", "medio")]



@pytest.mark.parametrize("photo_shade, confidence, expected", [
    ("medio", 95, ("medio", "alta")),   # Gemini sicuro: vale Gemini
    ("medio", 60, ("scuro", "buona")),  # Gemini non sicuro: vale il negozio ("bordeaux" -> scuro)
    ("scuro", 60, ("scuro", "alta")),   # d'accordo: sicura
])
def test_tonality_store_against_gemini_by_confidence(database, feed, make_row, photo_shade, confidence, expected):
    feed([make_row(id="b-3", title="Felpa Logo", colour="Bordeaux", image_link="https://x.example/b3.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="felpe", colore_principale="rosso", colori_secondari=[],
                                sfumatura=photo_shade, confidenza_sfumatura=confidence))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    assert query(database, "SELECT shade, shade_confidence FROM catalog_search") == [expected]


def test_tonality_always_filled(database, feed, make_row):
    feed([make_row(id="t-1", title="Felpa Logo", colour="verde", image_link="https://x.example/t1.jpg"),
          make_row(id="t-2", title="Jeans Basic", colour="nero", image_link="https://x.example/t2.jpg"),
          make_row(id="t-3", title="Camicia Lino", colour="bianco", image_link="https://x.example/t3.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    # Nessuna foto letta: nero e bianco hanno la loro tonalita' per natura.
    assert query(database, "SELECT merchant_product_id, shade, shade_confidence FROM catalog_search "
                           "ORDER BY merchant_product_id") == [
        ("t-1", None, None), ("t-2", "scuro", "alta"), ("t-3", "chiaro", "alta")]
    # Gemini poco sicuro sul verde: la tonalita' si salva lo stesso, solo probabile.
    gemini = FakeGemini(profile(sottocategoria="felpe", colore_principale="verde", colori_secondari=[],
                                sfumatura="chiaro", confidenza_sfumatura=55))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients(), limit=1)
    assert query(database, "SELECT shade, shade_confidence FROM catalog_search WHERE merchant_product_id = 't-1'") == [
        ("chiaro", "media")]
    assert "Scegli SEMPRE 'chiaro', 'medio' o 'scuro'" in PROMPT


def test_detail_photo_is_not_used_for_search(database, feed, make_row):
    feed([make_row(id="t-1", title="Trolley Sharks Marrone", colour="marrone", image_link="https://x.example/t1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    # La foto del feed e' solo una ruota nera.
    wheel = FakeGemini(profile(inquadratura="dettaglio", parte_visibile=10, sottocategoria="valigie", colore_principale="nero",
                               colori_secondari=[], descrizione_visiva="Ruota di valigia nera.", confidenza_generale=95,
                               sfumatura="scuro", confidenza_sfumatura=95),
                       review={"decisione": "usa_foto", "confidenza": 95, "colore_foto": "nero", "motivazione_breve": "nero"})
    with connect_database(database) as conn:
        stats = enrich_catalog_images(conn, wheel.clients())
    assert stats.unusable_photos == 1 and stats.embeddings_new == 0
    assert wheel.embed_calls == 0 and wheel.review_calls == 0
    assert "Trolley Sharks" in wheel.last_context
    # Valgono solo i dati del negozio.
    assert query(database, "SELECT color, search_colors, visual_colors, shade FROM catalog_search") == [
        ("marrone", ["marrone"], [], None)]
    assert query(database, "SELECT embedding IS NULL, visual_description, visual_primary_color FROM catalog_image_ai_assets") == [
        (True, None, None)]
    assert query(database, "SELECT color_resolution FROM offer_visual_enrichments") == [("feed_conservato",)]
    # La seconda volta il verdetto si riusa: nessuna nuova chiamata a Gemini.
    with connect_database(database) as conn:
        again = enrich_catalog_images(conn, wheel.clients())
    assert wheel.analyze_calls == 1 and again.unusable_photos == 1


def test_photo_that_becomes_unusable_loses_vector_and_fills(database, feed, make_row):
    feed([make_row(id="t-2", title="Felpa Logo", image_link="https://x.example/t2.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    whole = FakeGemini(profile(sottocategoria="felpe", colore_principale="verde", colori_secondari=[]))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, whole.clients())
    assert query(database, "SELECT color FROM catalog_search") == [("verde",)]
    other = FakeGemini(profile(inquadratura="non_pertinente", sottocategoria="felpe", colore_principale="verde"))
    with connect_database(database) as conn:
        conn.execute("UPDATE catalog_image_ai_assets SET visual_tags_version = 'vecchia'")
        enrich_catalog_images(conn, other.clients())
    assert query(database, "SELECT color, search_colors, visual_colors FROM catalog_search") == [(None, [], [])]
    assert query(database, "SELECT embedding IS NULL FROM catalog_image_ai_assets") == [(True,)]



def test_photo_usable_rules():
    from trovai_pipeline.visual_enrichment import photo_is_usable

    assert photo_is_usable({"inquadratura": "prodotto_intero", "parte_visibile": 100})
    # Ciabatta tagliata al tallone: Gemini la chiama dettaglio, ma se ne vede la maggior parte.
    assert photo_is_usable({"inquadratura": "dettaglio", "parte_visibile": 80})
    assert not photo_is_usable({"inquadratura": "dettaglio", "parte_visibile": 10})
    assert not photo_is_usable({"inquadratura": "prodotto_intero", "parte_visibile": 40})
    assert not photo_is_usable({"inquadratura": "confezione", "parte_visibile": 100})
    assert not photo_is_usable({"inquadratura": "non_pertinente"})
    # Profili salvati prima di questo campo: si considera tutto visibile.
    assert photo_is_usable({})


@pytest.mark.parametrize("shops, photos, final, expected", [
    # Colori vicini (rosso/rosa): vince quello che la foto conferma.
    ({1: "rosso", 2: "rosa"}, {1: "rosso", 2: "rosso"}, {}, ("vince", ["rosso"])),
    ({1: "rosso", 2: "rosa"}, {1: "rosso", 2: None}, {}, ("vince", ["rosso"])),
    # La foto non da' nessuno dei due, o le foto danno uno l'uno e una l'altro: incerti.
    ({1: "rosso", 2: "rosa"}, {1: "viola", 2: "viola"}, {}, ("incerti", ["rosso", "rosa"])),
    ({1: "rosso", 2: "rosa"}, {1: "rosso", 2: "rosa"}, {}, ("incerti", ["rosso", "rosa"])),
    ({1: "rosso", 2: "rosa"}, {1: None, 2: None}, {}, ("incerti", ["rosso", "rosa"])),
    # Colori lontani (nero/bianco): vince la foto solo se ha gia' corretto il negozio "sbagliato".
    ({1: "nero", 2: "bianco"}, {1: "bianco", 2: "bianco"}, {1: ["bianco"], 2: ["bianco"]}, ("vince", ["bianco"])),
    ({1: "nero", 2: "bianco"}, {1: "bianco", 2: "bianco"}, {1: ["nero"], 2: ["bianco"]},
     ("incerti", ["nero", "bianco"])),
    ({1: "nero", 2: "bianco"}, {1: "grigio", 2: "grigio"}, {1: ["nero"], 2: ["bianco"]},
     ("incerti", ["nero", "bianco"])),
    # D'accordo, un solo colore o multicolore: niente da decidere.
    ({1: "nero", 2: "nero"}, {1: "bianco", 2: "bianco"}, {}, None),
    ({1: "nero", 2: None}, {}, {}, None),
    ({1: "nero", 2: "multicolore"}, {}, {}, None),
])
def test_shops_in_disagreement(shops, photos, final, expected):
    from trovai_pipeline.visual_enrichment import resolve_shop_disagreement

    assert resolve_shop_disagreement(shops, photos, final) == expected


@pytest.mark.parametrize("first, second, expected", [
    ("nero", "grigio", True), ("nero", "blu", True), ("marrone", "beige", True), ("rosso", "rosa", True),
    ("nero", "bianco", False), ("rosso", "verde", False), ("giallo", "blu", False), ("nero", "nero", True),
    ("multicolore", "verde", True),
])
def test_colors_compatible(first, second, expected):
    from trovai_pipeline.visual_enrichment import colors_compatible

    assert colors_compatible(first, second) is expected
    assert colors_compatible(second, first) is expected


@pytest.mark.parametrize("first, first_shade, second, second_shade, expected", [
    ("rosa", "medio", "marrone", "chiaro", True),    # rosa antico e marrone chiaro: vicini
    ("rosa", "medio", "marrone", "scuro", False),    # rosa e marrone scuro: lontani
    ("rosa", "scuro", "marrone", None, False),       # fucsia: lontano da ogni marrone
    ("nero", None, "grigio", "scuro", True),         # nero e antracite
    ("nero", None, "grigio", "chiaro", False),       # nero e grigio chiaro
    ("nero", None, "blu", "scuro", True),            # nero e blu notte
    ("nero", None, "blu", "chiaro", False),          # nero e azzurro
    ("beige", "medio", "verde", "chiaro", True),     # kaki / salvia
    ("beige", "medio", "verde", "scuro", False),
    ("nero", "scuro", "bianco", "scuro", False),     # opposti con qualsiasi sfumatura
    ("multicolore", "chiaro", "nero", "scuro", True),
])
def test_colors_compatible_depends_on_shade(first, first_shade, second, second_shade, expected):
    from trovai_pipeline.visual_enrichment import colors_compatible

    assert colors_compatible(first, second, first_shade, second_shade) is expected
    assert colors_compatible(second, first, second_shade, first_shade) is expected


def test_shade_tolerance_only_for_medium():
    from trovai_pipeline.visual_enrichment import colors_compatible

    # Marrone letto medio, rosa senza sfumatura: lontani, ma vicini se il marrone puo' essere chiaro.
    assert not colors_compatible("marrone", "rosa", "medio", None)
    assert colors_compatible("marrone", "rosa", "medio", None, shade_tolerance=True)
    # Solo "medio" e' vago: grigio chiaro e fucsia (rosa scuro) restano come sono.
    assert not colors_compatible("nero", "grigio", None, "chiaro", shade_tolerance=True)
    assert not colors_compatible("rosa", "marrone", "scuro", None, shade_tolerance=True)
    # Colori lontani restano lontani con qualsiasi tolleranza.
    assert not colors_compatible("marrone", "viola", "medio", None, shade_tolerance=True)
    assert not colors_compatible("nero", "bianco", "scuro", "chiaro", shade_tolerance=True)


def test_photo_shade_only_when_sure():
    from trovai_pipeline.visual_enrichment import photo_shade

    assert photo_shade({"sfumatura": "scuro", "confidenza_sfumatura": 95}) == "scuro"
    assert photo_shade({"sfumatura": "scuro", "confidenza_sfumatura": 70}) is None
    assert photo_shade({"sfumatura": "non_determinabile", "confidenza_sfumatura": 99}) is None


def test_feed_shade_decides_if_photo_conflict_is_far():
    # Negozio "blu navy" (scuro), foto nera: vicini, vince il negozio (il nero in fondo).
    tags = profile(colore_principale="nero", colori_secondari=[]).model_dump()
    assert decide_search_colors("blu", None, tags, _review("entrambi", "nero"), "scuro") == (
        ["blu", "nero"], "feed_con_colore_vicino")
    # Negozio "azzurro" (blu chiaro), foto nera: lontani, vale il negozio.
    assert decide_search_colors("blu", None, tags, _review("entrambi", "nero"), "chiaro") == (
        ["blu"], "conflitto_colori_lontani")
    # Foto sicura di un grigio chiaro, negozio nero: lontani. La seconda opinione conferma
    # il grigio con confidenza alta: vince la foto.
    light = profile(colore_principale="grigio", colori_secondari=[], sfumatura="chiaro",
                    confidenza_sfumatura=95).model_dump()
    assert decide_search_colors("nero", None, light, _review("usa_foto", "grigio")) == (
        ["grigio"], "foto_corregge_feed_lontano")


@pytest.mark.parametrize("shades, expected", [
    ({1: "scuro"}, ("incerti", ["blu", "nero"])),                       # blu navy e nero: vicini, foto assente
    ({1: "chiaro"}, ("incerti", ["blu", "nero"])),                      # azzurro e nero: lontani
])
def test_shops_in_disagreement_use_shades(shades, expected):
    from trovai_pipeline.visual_enrichment import resolve_shop_disagreement

    shops = {1: "blu", 2: "nero"}
    assert resolve_shop_disagreement(shops, {}, {}, shades) == expected
    # Navy e nero sono vicini: basta che la foto confermi il nero. Azzurro e nero no:
    # serve anche la correzione gia' fatta sul negozio del blu.
    near = shades[1] == "scuro"
    assert resolve_shop_disagreement(shops, {1: "nero", 2: "nero"}, {1: ["blu"]}, shades) == (
        ("vince", ["nero"]) if near else ("incerti", ["blu", "nero"]))


@pytest.mark.parametrize("photo, review, review_color, confidence, expected", [
    # Lontani (negozio nero, foto bianca): la seconda opinione conferma il bianco con
    # confidenza almeno 85 -> vince la foto; altrimenti vale il negozio. Mai entrambi.
    ("bianco", "usa_foto", "bianco", 85, (["bianco"], "foto_corregge_feed_lontano")),
    ("bianco", "usa_foto", "bianco", 80, (["nero"], "conflitto_colori_lontani")),     # confidenza bassa
    ("bianco", "usa_foto", "beige", 95, (["nero"], "conflitto_colori_lontani")),      # un altro colore
    ("bianco", "entrambi", "bianco", 95, (["nero"], "conflitto_colori_lontani")),
    ("bianco", "mantieni_feed", "nero", 95, (["nero"], "conflitto_colori_lontani")),
    ("blu", "entrambi", "blu", 90, (["nero", "blu"], "feed_con_colore_vicino")),      # vicini: vince il negozio
])
def test_far_colors_never_both(photo, review, review_color, confidence, expected):
    tags = profile(colore_principale=photo, colori_secondari=[]).model_dump()
    assert decide_search_colors("nero", None, tags, _review(review, review_color, confidence)) == expected


def test_far_correction_keeps_shop_color_as_secondary_when_photo_shows_it(database, feed, make_row):
    # Negozio nero, foto 80% bianca con il 20% nero (es. la suola): le due letture
    # confermano il bianco -> bianco principale, il nero del negozio resta tra i secondari.
    feed([make_row(id="s-1", title="Sneakers Basic", colour="nero", image_link="https://x.example/s1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="sneakers", colore_principale="bianco",
                                colori_secondari=[{"colore": "nero", "quota": 20}], confidenza_generale=95),
                        _review("usa_foto", "bianco", 90))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    assert gemini.review_calls == 1
    assert query(database, "SELECT search_colors, disputed_colors, principal_colors, secondary_colors FROM catalog_search") == [
        (["bianco"], [], ["bianco"], ["nero"])]


def test_far_correction_needs_both_readings_and_the_largest_color():
    confirm = _review("usa_foto", "bianco", 95)
    # Prima lettura sotto 85: non e' nemmeno un conflitto, vale il negozio.
    unsure = profile(colore_principale="bianco", colori_secondari=[], confidenza_generale=80).model_dump()
    assert decide_search_colors("nero", None, unsure, confirm) == (["nero"], "feed_conservato")
    # Il bianco non e' il colore piu' presente (alla pari con il grigio): vale il negozio.
    tie = profile(colore_principale="bianco", colori_secondari=[{"colore": "grigio", "quota": 50}],
                  confidenza_generale=95).model_dump()
    assert decide_search_colors("nero", None, tie, confirm) == (["nero"], "conflitto_colori_lontani")
    # 45% bianco, 30% grigio, 25% blu: il bianco e' il piu' presente anche sotto il 50%.
    largest = profile(colore_principale="bianco", colori_secondari=[{"colore": "grigio", "quota": 30},
                                                                      {"colore": "blu", "quota": 25}],
                      confidenza_generale=95).model_dump()
    assert decide_search_colors("nero", None, largest, confirm) == (["bianco"], "foto_corregge_feed_lontano")


def test_far_photo_conflict_asks_second_opinion(database, feed, make_row):
    feed([make_row(id="f-1", title="Felpa Basic", colour="nero", image_link="https://x.example/f1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="felpe", colore_principale="bianco", colori_secondari=[]),
                        _review("usa_foto", "bianco", 95))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
        # Una seconda esecuzione riusa la stessa seconda opinione: nessuna nuova chiamata.
        enrich_catalog_images(conn, gemini.clients())
    assert gemini.review_calls == 1
    # Vince la foto (bianco) e il nero del negozio non vale piu' da nessuna parte.
    assert query(database, "SELECT search_colors, disputed_colors, principal_colors FROM catalog_search") == [
        (["bianco"], [], ["bianco"])]
    assert query(database, "SELECT color_resolution FROM offer_visual_enrichments") == [("foto_corregge_feed_lontano",)]


def test_far_photo_conflict_unconfirmed_keeps_shop(database, feed, make_row):
    feed([make_row(id="f-3", title="Felpa Basic", colour="nero", image_link="https://x.example/f3.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="felpe", colore_principale="bianco", colori_secondari=[]),
                        _review("non_conclusivo", "bianco", 60))
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    assert gemini.review_calls == 1
    assert query(database, "SELECT search_colors, disputed_colors FROM catalog_search") == [(["nero"], [])]


def test_far_photo_readings_give_no_color(database, feed, make_row):
    feed([make_row(id="f-2", title="Felpa Logo", image_link="https://x.example/f2.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    # Prima lettura nero, verifica bianco, entrambe sicure: nessun colore, nemmeno "probabile".
    gemini = FakeGemini(profile(sottocategoria="felpe", colore_principale="nero", colori_secondari=[], sfumatura="scuro"),
                        check={"colore_principale": "bianco", "confidenza": 95, "sfumatura": "chiaro"})
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    # La tonalita' resta quella della prima lettura, solo probabile: il prodotto ne ha sempre una.
    assert query(database, "SELECT color, search_colors, visual_colors, uncertain_colors, shade FROM catalog_search") == [
        (None, [], [], [], "scuro")]
    assert query(database, "SELECT color_resolution FROM offer_visual_enrichments") == [("letture_foto_lontane",)]


@pytest.mark.parametrize("pink_shade, expected", [
    ("medio", (["rosa", "marrone"], "colore_incerto")),     # rosa antico / marrone chiaro: vicini
    ("scuro", ([], "letture_foto_lontane")),                # fucsia / marrone: lontani
])
def test_photo_readings_closeness_depends_on_shade(database, feed, make_row, pink_shade, expected):
    feed([make_row(id="f-3", title="Zoccolo", image_link="https://x.example/f3.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="sandali", colore_principale="rosa", colori_secondari=[],
                                sfumatura=pink_shade, confidenza_sfumatura=95),
                        check={"colore_principale": "marrone", "confidenza": 95})
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    uncertain, resolution = expected
    assert query(database, "SELECT color, search_colors, uncertain_colors FROM catalog_search") == [
        (None, [], uncertain)]
    assert query(database, "SELECT color_resolution FROM offer_visual_enrichments") == [(resolution,)]


def test_photo_readings_brown_medium_and_pink_are_uncertain(database, feed, make_row):
    # Caso 1014: prima lettura marrone medio, verifica rosa. Foto ambigua: colore incerto.
    feed([make_row(id="f-6", title="Zoccolo", image_link="https://x.example/f6.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="sandali", colore_principale="marrone", colori_secondari=[],
                                sfumatura="medio", confidenza_sfumatura=90),
                        check={"colore_principale": "rosa", "confidenza": 90, "sfumatura": "medio",
                               "confidenza_sfumatura": 85})
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    assert query(database, "SELECT color, search_colors, uncertain_colors, shade FROM catalog_search") == [
        (None, [], ["marrone", "rosa"], "medio")]
    assert query(database, "SELECT color_resolution FROM offer_visual_enrichments") == [("colore_incerto",)]


def test_feed_conflict_stays_strict_on_shade():
    # Negozio marrone medio, foto rosa: la tolleranza non vale tra feed e foto.
    tags = profile(colore_principale="rosa", colori_secondari=[]).model_dump()
    assert decide_search_colors("marrone", None, tags, _review("entrambi", "rosa"), "medio") == (
        ["marrone"], "conflitto_colori_lontani")


def test_agreed_shade():
    from trovai_pipeline.visual_enrichment import agreed_shade

    sure = {"sfumatura": "medio", "confidenza_sfumatura": 95}
    assert agreed_shade({**sure, "verifica_colore": dict(sure)}) == "medio"
    assert agreed_shade({**sure, "verifica_colore": {"sfumatura": "chiaro", "confidenza_sfumatura": 95}}) is None
    assert agreed_shade({**sure, "verifica_colore": {"sfumatura": "medio", "confidenza_sfumatura": 85}}) == "medio"
    assert agreed_shade({"sfumatura": "medio", "confidenza_sfumatura": 85,
                         "verifica_colore": {"sfumatura": "medio", "confidenza_sfumatura": 85}}) == "medio"
    assert agreed_shade({**sure, "verifica_colore": {"sfumatura": "medio", "confidenza_sfumatura": 80}}) is None
    assert agreed_shade(sure) is None  # verifica senza sfumatura


@pytest.mark.parametrize("check_shade, expected_shade, expected_confidence",
                         [("medio", "medio", "alta"), ("chiaro", "medio", "media")])
def test_far_readings_keep_agreed_shade(database, feed, make_row, check_shade, expected_shade, expected_confidence):
    feed([make_row(id="f-4", title="Zoccolo", image_link="https://x.example/f4.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    # Marrone medio contro viola: colori lontani, nessun colore. La tonalita' e' sicura se le due
    # letture la confermano, altrimenti resta quella della prima lettura, solo probabile.
    gemini = FakeGemini(profile(sottocategoria="sandali", colore_principale="marrone", colori_secondari=[],
                                sfumatura="medio", confidenza_sfumatura=95),
                        check={"colore_principale": "viola", "confidenza": 95, "sfumatura": check_shade,
                               "confidenza_sfumatura": 95})
    with connect_database(database) as conn:
        enrich_catalog_images(conn, gemini.clients())
    assert query(database, "SELECT color, search_colors, uncertain_colors, shade FROM catalog_search") == [
        (None, [], [], expected_shade)]
    # Le letture non concordano sulla tonalita': resta quella della prima, solo probabile.
    assert query(database, "SELECT shade_confidence FROM catalog_search") == [(expected_confidence,)]
    assert query(database, "SELECT color_resolution FROM offer_visual_enrichments") == [("letture_foto_lontane",)]


def test_old_color_check_is_redone_once_for_the_shade(database, feed, make_row):
    feed([make_row(id="f-5", title="Zoccolo", image_link="https://x.example/f5.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    tags = profile(sottocategoria="sandali", colore_principale="marrone", colori_secondari=[],
                   sfumatura="medio", confidenza_sfumatura=95)
    with connect_database(database) as conn:
        enrich_catalog_images(conn, FakeGemini(tags, check={"colore_principale": "viola", "confidenza": 95}).clients())
        # Verifica salvata prima che si chiedesse la sfumatura.
        conn.execute("""UPDATE catalog_image_ai_assets SET visual_tags_json = jsonb_set(visual_tags_json,
                        '{verifica_colore}', '{"colore_principale": "viola", "confidenza": 95}')""")
    again = FakeGemini(tags, check={"colore_principale": "viola", "confidenza": 95, "sfumatura": "medio",
                                    "confidenza_sfumatura": 95})
    with connect_database(database) as conn:
        enrich_catalog_images(conn, again.clients())
        enrich_catalog_images(conn, again.clients())
    assert again.check_calls == 1
    assert query(database, "SELECT shade FROM catalog_search") == [("medio",)]


def _per_image(results: dict[str, VisualProfile]) -> VisualClients:
    fake = FakeGemini(next(iter(results.values())))
    clients = fake.clients()
    clients.analyze = lambda data, mime, context="": results[data.decode()]
    clients.check_color = lambda data, mime: ColorCheck.model_validate(
        {"colore_principale": results[data.decode()].colore_principale, "confidenza": 95,
         "sfumatura": results[data.decode()].sfumatura})
    return clients


def _shops_with_same_ean(feed, make_row, photo_a: str, photo_b: str, version: str):
    ean = "4006381333931"
    urls = [f"https://{shop}.example/{version}.jpg" for shop in "abc"]
    feed([
        make_row(advertiser_id="126191", advertiser_name="Negozio A", id="m-1", title="Felpa Logo", colour="nero",
                 ean=ean, image_link=urls[0]),
        make_row(advertiser_id="200", advertiser_name="Negozio B", id="m-2", title="Felpa Logo", colour="blu",
                 ean=ean, image_link=urls[1]),
        # Stesso titolo ma senza EAN: non si puo' essere certi che sia lo stesso articolo.
        make_row(advertiser_id="300", advertiser_name="Negozio C", id="m-3", title="Felpa Logo", colour="verde",
                 image_link=urls[2]),
    ])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    return {url: profile(sottocategoria="felpe", colore_principale=color, colori_secondari=[])
            for url, color in zip(urls, (photo_a, photo_b, "verde"))}


def test_same_product_in_more_shops_follows_the_photo(database, feed, make_row):
    photos = _shops_with_same_ean(feed, make_row, "nero", "nero", "v1")
    with connect_database(database) as conn:
        stats = enrich_catalog_images(conn, _per_image(photos))
    # Le foto confermano il nero: vince per tutti i negozi con lo stesso EAN.
    assert query(database, "SELECT merchant, search_colors, principal_colors, uncertain_colors "
                           "FROM catalog_search ORDER BY merchant") == [
        ("negozio a", ["nero"], ["nero"], []), ("negozio b", ["nero"], ["nero"], []),
        ("negozio c", ["verde"], ["verde"], [])]
    assert stats.disputed_offers == 2
    assert query(database, "SELECT DISTINCT color_resolution FROM offer_visual_enrichments AS e "
                           "JOIN merchant_offers AS o ON o.id = e.offer_id WHERE o.ean IS NOT NULL") == [
        ("negozi_in_disaccordo_vince_foto",)]


def test_same_product_in_more_shops_uncertain_when_photos_disagree(database, feed, make_row):
    photos = _shops_with_same_ean(feed, make_row, "nero", "blu", "v2")
    with connect_database(database) as conn:
        enrich_catalog_images(conn, _per_image(photos))
    # Ogni foto conferma il suo negozio: nessuno dei due e' sicuro, entrambi incerti (in fondo).
    assert query(database, "SELECT merchant, search_colors, principal_colors, uncertain_colors "
                           "FROM catalog_search ORDER BY merchant")[:2] == [
        ("negozio a", [], [], ["blu", "nero"]), ("negozio b", [], [], ["blu", "nero"])]


def test_shop_without_color_uses_the_color_of_the_same_ean(database, feed, make_row):
    ean = "4006381333931"
    feed([
        make_row(advertiser_id="126191", advertiser_name="Negozio A", id="n-1", title="Felpa Logo", colour="nero",
                 ean=ean, image_link="https://a.example/n1.jpg"),
        make_row(advertiser_id="200", advertiser_name="Negozio B", id="n-2", title="Felpa Logo",
                 ean=ean, image_link="https://b.example/n2.jpg"),
    ])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    photos = {url: profile(sottocategoria="felpe", colore_principale="nero", colori_secondari=[])
              for url in ("https://a.example/n1.jpg", "https://b.example/n2.jpg")}
    with connect_database(database) as conn:
        enrich_catalog_images(conn, _per_image(photos))
    assert query(database, "SELECT merchant, color, search_colors, disputed_colors FROM catalog_search ORDER BY merchant") == [
        ("negozio a", "nero", ["nero"], []), ("negozio b", "nero", ["nero"], [])]


def test_far_colors_between_shops_leave_the_filters(database, feed, make_row):
    ean = "4006381333931"
    feed([
        make_row(advertiser_id="126191", advertiser_name="Negozio A", id="w-1", title="Felpa Logo", colour="nero",
                 ean=ean, image_link="https://a.example/w1.jpg"),
        make_row(advertiser_id="200", advertiser_name="Negozio B", id="w-2", title="Felpa Logo", colour="bianco",
                 ean=ean, image_link="https://b.example/w2.jpg"),
    ])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    photos = {
        "https://a.example/w1.jpg": profile(sottocategoria="felpe", colore_principale="nero", colori_secondari=[]),
        "https://b.example/w2.jpg": profile(sottocategoria="felpe", colore_principale="bianco", colori_secondari=[]),
    }
    with connect_database(database) as conn:
        enrich_catalog_images(conn, _per_image(photos))
    # Nero contro bianco, 1 a 1: non si sa chi ha ragione, nessuno dei due vale nei filtri.
    # Il colore scritto dal negozio resta salvato.
    assert query(database, "SELECT merchant, color, search_colors, disputed_colors FROM catalog_search ORDER BY merchant") == [
        ("negozio a", "nero", [], []), ("negozio b", "bianco", [], [])]


def test_photos_are_saved_one_by_one_and_lost_connection_stops(database, feed, make_row):
    from dataclasses import replace

    feed([make_row(id=f"n-{i}", title=f"Felpa Rete {i}", image_link=f"https://x.example/n{i}.jpg") for i in range(10)])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    gemini = FakeGemini(profile(sottocategoria="felpe", colori_secondari=[]))
    clients = gemini.clients()
    working = {"https://x.example/n0.jpg", "https://x.example/n1.jpg", "https://x.example/n3.jpg"}

    def download(url):
        if url not in working:
            raise RuntimeError("Download immagine non riuscito: getaddrinfo failed")
        return url.encode(), "image/jpeg"

    # n2 non si scarica ma n3 si': una foto difettosa non ferma niente. Da n4 in poi la rete
    # e' caduta: dopo 5 foto di fila ci si ferma, e le foto gia' analizzate restano salvate.
    with pytest.raises(RuntimeError, match="manca la connessione"):
        with connect_database(database) as conn:
            enrich_catalog_images(conn, replace(clients, download=download))
    assert query(database, "SELECT COUNT(*) FROM offer_visual_enrichments") == [(3,)]
    # Al giro dopo le foto gia' fatte non costano una nuova analisi.
    calls = gemini.analyze_calls
    with connect_database(database) as conn:
        enrich_catalog_images(conn, clients)
    assert gemini.analyze_calls - calls == 7
    assert query(database, "SELECT COUNT(*) FROM offer_visual_enrichments") == [(10,)]


@pytest.mark.parametrize("first, first_shade, second, second_shade, expected", [
    ("bianco", None, "beige", "chiaro", True),      # bianco e beige chiaro: vicini
    ("bianco", None, "beige", "scuro", False),      # un chiaro e uno scuro: sempre lontani
    ("bianco", None, "beige", "medio", True),       # medio non e' ne' chiaro ne' scuro
    ("nero", None, "blu", "scuro", True),           # navy e nero: entrambi scuri
    ("nero", None, "grigio", "chiaro", False),
    ("marrone", "chiaro", "beige", "scuro", False), # tinte simili, toni opposti
    ("beige", None, "marrone", None, True),         # sfumature non note: decide la tinta
])
def test_light_and_dark_are_always_far(first, first_shade, second, second_shade, expected):
    from trovai_pipeline.visual_enrichment import colors_compatible

    assert colors_compatible(first, second, first_shade, second_shade) is expected


def test_white_shop_dark_beige_photo_follows_far_rules():
    # Negozio bianco, foto beige scuro: colori lontani, serve la seconda lettura di Gemini.
    tags = profile(colore_principale="beige", colori_secondari=[], sfumatura="scuro",
                   confidenza_sfumatura=95).model_dump()
    assert decide_search_colors("bianco", None, tags, None) == (["bianco"], "conflitto_colori_lontani")
    assert decide_search_colors("bianco", None, tags, _review("usa_foto", "beige")) == (
        ["beige"], "foto_corregge_feed_lontano")


def test_white_shop_light_beige_photo_keeps_white():
    # Colori vicini: vince il negozio (bianco); il beige della foto resta, contestato, in fondo.
    tags = profile(colore_principale="beige", colori_secondari=[], sfumatura="chiaro",
                   confidenza_sfumatura=95).model_dump()
    assert decide_search_colors("bianco", None, tags, None) == (["bianco", "beige"], "feed_con_colore_vicino")


def test_parent_colors_are_fixed_in_the_schema():
    # Gemini puo' scegliere solo un colore madre della palette: mai uno nuovo come "salvia".
    import pydantic
    import pytest

    from trovai_pipeline.visual_enrichment import PALETTE

    with pytest.raises(pydantic.ValidationError):
        profile(colore_principale="salvia")
    schema = profile().model_json_schema()
    assert schema["properties"]["colore_principale"]["enum"] == list(PALETTE)
    # La sfumatura invece e' libera: va sotto il colore madre scelto.
    assert profile(colore_principale="verde", nome_sfumatura="verde salvia").nome_sfumatura == "verde salvia"
