"""Grafiche: stampate, ricamate o applicate; il logo da solo e' logo, non stampa; foto non utile;
grandezza del logo solo se Gemini e' sicuro; loghi interni e tag vecchi delle foto."""

from __future__ import annotations

import json

import pytest

from conftest import query
from test_visual_enrichment import FakeGemini, profile
from trovai_pipeline import awin_sync
from trovai_pipeline.catalog_features import (
    apply_feature_rules,
    enrich_features_with_gemini,
    graphic_voices,
    photo_tag_strings,
    sure_logo_sizes,
)
from trovai_pipeline.catalog_prints import is_brand_text
from trovai_pipeline.database import connect_database
from trovai_pipeline.logo_sizes import DEFAULT_LOGO_SIZE_TYPES, ensure_logo_size_schema
from trovai_pipeline.visual_enrichment import enrich_catalog_images

ALL = {"con stampa", "ricamato", "con applicazioni", "con logo", "logo piccolo", "logo grande"}


def graphics(tecniche=(), tecniche_logo=(), loghi=(), salvate=0):
    return {"salvate": salvate, "tecniche": set(tecniche), "tecniche_logo": set(tecniche_logo), "loghi": list(loghi)}


def test_a_graphic_that_is_only_the_logo_is_a_logo_not_a_print():
    # T-Boxt: la scritta grande del marchio. Niente stampa, logo grande.
    found = graphic_voices(["con stampa"], graphics(tecniche_logo={"stampata"}, loghi=["logo grande"]), ALL,
                           neutral=False, size_confidence=95)
    assert set(found) == {"con logo", "logo grande"}


def test_the_logo_size_needs_a_sure_reading_and_a_type_that_has_sizes():
    only_logo = graphics(tecniche_logo={"stampata"}, loghi=["logo grande"])
    assert set(graphic_voices([], only_logo, ALL, neutral=False, size_confidence=70)) == {"con logo"}
    assert set(graphic_voices([], only_logo, ALL, neutral=True, size_confidence=99)) == {"con logo"}
    assert set(graphic_voices([], only_logo, ALL, neutral=False, size_confidence=None)) == {"con logo"}


def test_a_print_with_the_logo_inside_is_still_a_print():
    found = graphic_voices([], graphics(tecniche={"stampata"}, loghi=[None], salvate=1), ALL, neutral=False)
    assert {"con stampa", "con logo"} <= set(found)


def test_size_does_not_decide_the_technique():
    # Un grande cuore ricamato e' "ricamato", non "con stampa".
    found = graphic_voices(["con stampa"], graphics(tecniche={"ricamata"}, salvate=1), ALL, neutral=False)
    assert "con stampa" not in found and "ricamato" in found
    # Una toppa: "con applicazioni".
    assert "con applicazioni" in graphic_voices([], graphics(tecniche={"applicata"}, salvate=1), ALL, neutral=False)
    # Il logo ricamato rende il capo ricamato.
    assert "ricamato" in graphic_voices([], graphics(tecniche_logo={"ricamata"}, loghi=[None]), ALL, neutral=False)


def test_without_graphics_or_technique_gemini_decides():
    assert graphic_voices(["con stampa"], graphics(), ALL, neutral=False) == ["con stampa"]
    assert graphic_voices(["con stampa"], graphics(tecniche={"?"}, salvate=1), ALL, neutral=False) == ["con stampa"]
    # Ricamo e applicazioni non si tolgono: borchie e paillettes non sono grafiche.
    assert "con applicazioni" in graphic_voices(["con applicazioni"], graphics(tecniche={"stampata"}, salvate=1),
                                                ALL, neutral=False)
    # Voci non chieste adesso non si toccano.
    assert graphic_voices(["con stampa"], graphics(tecniche={"ricamata"}, salvate=1), {"ricamato"},
                          neutral=False) == ["con stampa", "ricamato"]


@pytest.mark.parametrize("confidence,expected", [
    (85, {"logo grande"}), (90, {"logo grande"}), (84, {"con logo"}), (None, {"con logo"}), ("alta", {"con logo"}),
])
def test_unsure_logo_size_keeps_only_con_logo(confidence, expected):
    assert set(sure_logo_sizes(["logo grande"], confidence)) == expected
    assert sure_logo_sizes(["girocollo"], None) == ["girocollo"]


@pytest.mark.parametrize("text,brand,expected", [
    ("THE NORTH FACE", "The North Face", True), ("ARTE", "Arte Antwerp", True), ("T-BOXT", "T-Boxt", True),
    ("GOAL!", "Kids", False), ("Arte e cuore", "Arte Antwerp", False), ("", "Arte", False), ("ARTE", None, False),
])
def test_brand_text(text, brand, expected):
    assert is_brand_text(text, brand) is expected


def test_logos_that_cannot_be_seen_when_worn_are_not_photo_tags():
    strings = photo_tag_strings({"dettagli": [{"tipo": "logo", "posizione": "soletta"},
                                              {"tipo": "logo", "posizione": "etichetta interna"},
                                              {"tipo": "logo", "posizione": "colletto interno"},
                                              {"tipo": "zip", "posizione": "petto"}]})
    assert "zip" in strings and "logo" not in strings


def test_underwear_has_no_logo_size(database):
    assert DEFAULT_LOGO_SIZE_TYPES["intimo"] is False
    with connect_database(database) as conn:
        ensure_logo_size_schema(conn)
        # Una riga scritta dalla regola dell'abbigliamento lascia il posto a quella predefinita.
        conn.execute("UPDATE logo_size_types SET has_size = TRUE, origin = 'regola' WHERE sottocategoria = 'intimo'")
        conn.execute("UPDATE logo_size_types SET has_size = TRUE, origin = 'utente' WHERE sottocategoria = 'calze'")
        ensure_logo_size_schema(conn)
        conn.commit()
    rows = dict(query(database, "SELECT sottocategoria, has_size FROM logo_size_types "
                                "WHERE sottocategoria IN ('intimo', 'calze')"))
    assert rows == {"intimo": False, "calze": True}  # la scelta a mano resta


@pytest.fixture
def tees(database, feed, make_row):
    feed([
        make_row(id="b-1", title="T-shirt Boxt", brand="T-Boxt", description="T-shirt in cotone con logo",
                 product_type="abbigliamento", image_link="https://x.example/b1.jpg"),
        make_row(id="a-1", title="T-shirt Arte", brand="Arte Antwerp", description="T-shirt in cotone",
                 product_type="abbigliamento", image_link="https://x.example/a1.jpg"),
        make_row(id="n-1", title="Piumino Nuptse", brand="The North Face", description="Piumino con logo",
                 product_type="abbigliamento", image_link="https://x.example/n1.jpg",
                 alternate_image="https://x.example/n1-lato.jpg", large_image="https://x.example/n1.jpg"),
        make_row(id="s-1", title="T-shirt Plain", brand="Basic", description="T-shirt in cotone",
                 product_type="abbigliamento", image_link="https://x.example/s1.jpg"),
    ])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        # Ogni foto ha un tag "logo" sul fianco: i tag vecchi.
        enrich_catalog_images(conn, FakeGemini(profile(sottocategoria="t-shirt", colori_secondari=[])).clients(),
                              embeddings=False)
        apply_feature_rules(conn)
        conn.commit()
    return database


def _feature(value, fonte="testo"):
    return {"value": value, "fonte": fonte, "evidence": value, "certainty": "alta"}


REPLIES = {
    "T-shirt Boxt": {"features": [_feature("con stampa", "foto"), _feature("con logo", "foto"),
                                  _feature("logo grande", "foto")], "logo_confidenza": 95, "foto_utile": True,
                     "stampe": [{"tecnica": "stampata", "del_marchio": True, "posizione": "petto", "grandezza": "grande",
                                 "tipo": "scritta", "testo": "T-BOXT", "descrizione": "scritta T-BOXT", "soggetti": [],
                                 "colori": ["White", "oro", "fucsia elettrico"]}]},
    "T-shirt Arte": {"features": [_feature("con stampa", "foto"), _feature("con logo", "foto"),
                                  _feature("logo piccolo", "foto")], "logo_confidenza": 90, "foto_utile": True,
                     "stampe": [{"tecnica": "ricamata", "del_marchio": True, "posizione": "petto", "grandezza": "piccola",
                                 "tipo": "logo", "testo": "ARTE", "descrizione": "scritta ARTE con un cuore",
                                 "soggetti": [{"nome": "cuore", "sinonimi": ["heart"], "sopra": "simbolo"}],
                                 "colori": ["rosso"], "riquadro": [300, 400, 420, 600]},
                                # Un disegno vero, non del marchio: questo si cerca per soggetto.
                                {"tecnica": "ricamata", "del_marchio": False, "posizione": "schiena",
                                 "grandezza": "piccola", "tipo": "disegno", "descrizione": "cuore ricamato sulla schiena",
                                 "soggetti": [{"nome": "cuore", "sinonimi": ["heart"], "sopra": "simbolo"}],
                                 "colori": ["rosso"], "riquadro": [600, 400, 700, 600]},
                                # L'etichetta cucita fuori con il marchio: mai un logo.
                                {"tecnica": "applicata", "del_marchio": True, "etichetta": True, "posizione": "fianco",
                                 "grandezza": "piccola", "testo": "ARTE", "descrizione": "etichetta del marchio",
                                 "soggetti": [], "colori": ["nero"], "riquadro": [800, 100, 850, 200]}]},
    # Gemini a occhio dice "logo grande" (70 su 100); il riquadro nella foto 2 lo misura: 25% del capo.
    "Piumino Nuptse": {"features": [_feature("con logo"), _feature("logo grande", "foto")], "logo_confidenza": 70,
                       "foto_utile": True, "capo": [{"foto": 2, "riquadro": [0, 100, 1000, 900]}],
                       "stampe": [{"tecnica": "ricamata", "del_marchio": True, "posizione": "petto",
                                   "grandezza": "grande", "testo": "THE NORTH FACE", "descrizione": "logo",
                                   "soggetti": [], "colori": ["bianco"], "foto": 2, "riquadro": [100, 300, 200, 500]}]},
    # La foto mostra solo una ruota: niente dalla foto.
    "T-shirt Plain": {"features": [_feature("cappuccio", "foto"), _feature("con logo", "foto")], "foto_utile": False},
}


def _reply(database):
    def generate(prompt: str, images=()) -> str:
        assert "GRAFICHE:" in prompt and '"foto_utile"' in prompt and '"logo_confidenza"' in prompt
        out = []
        for item in json.loads(prompt[prompt.rindex("\n[") + 1:]):
            title = query(database, f"SELECT source_title FROM catalog_products WHERE id = {item['id']}")[0][0]
            out.append({"id": item["id"], **REPLIES[title]})
        return json.dumps(out)
    return generate


def _voices(database, title):
    return {row[0] for row in query(database, f"""
        SELECT f.feature FROM catalog_product_features AS f JOIN catalog_products AS c ON c.id = f.product_id
        WHERE c.source_title = '{title}'""")}


def test_gemini_graphics_decide_print_embroidery_and_logo(tees):
    with connect_database(tees) as conn:
        stats = enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        conn.commit()
    assert stats.foto_non_utili == 1
    # T-Boxt: la grafica e' solo il nome del marchio -> logo grande, nessuna stampa salvata.
    boxt = _voices(tees, "T-shirt Boxt")
    assert {"con logo", "logo grande"} <= boxt and "con stampa" not in boxt
    # Arte: il logo ARTE con il cuore raffigura qualcosa: logo E disegno (del marchio); il cuore ricamato sulla
    # schiena e' un disegno; l'etichetta non e' ne' logo ne' applicazione. Nessuno dei due fa "con stampa".
    arte = _voices(tees, "T-shirt Arte")
    assert {"ricamato", "con logo", "logo piccolo"} <= arte and not arte & {"con stampa", "con applicazioni"}
    rows = query(tees, """SELECT p.tecnica, p.del_marchio, p.posizione FROM catalog_product_prints AS p
        JOIN catalog_products AS c ON c.id = p.product_id ORDER BY c.source_title, p.posizione""")
    assert rows == [("ricamata", True, "petto"), ("ricamata", False, "schiena")]
    assert {"cuore", "simbolo"} <= {r[0] for r in query(tees, "SELECT subject FROM catalog_print_subjects")}
    # Nuptse: grandezza detta con 70 su 100 -> solo "con logo".
    nuptse = _voices(tees, "Piumino Nuptse")
    assert "logo standard" in nuptse and not nuptse & {"logo piccolo", "logo grande"}
    # Loghi con i colori nei nomi del catalogo (oro -> giallo): il logo da solo non e' una grafica, ma
    # il suo colore resta; il logo che e' anche una grafica la indica.
    logos = query(tees, """SELECT c.source_title, l.colori, l.grandezza, l.print_id IS NOT NULL
        FROM catalog_product_logos AS l JOIN catalog_products AS c ON c.id = l.product_id ORDER BY c.source_title""")
    assert logos == [("Piumino Nuptse", ["bianco"], "grande", False), ("T-shirt Arte", ["rosso"], "piccola", True),
                     ("T-shirt Boxt", ["bianco", "giallo", "rosa"], "grande", False)]
    assert query(tees, "SELECT foto, larghezza_relativa, grandezza_misurata FROM catalog_product_logos "
                       "WHERE grandezza_misurata IS NOT NULL") == [(2, 0.25, "logo standard")]
    assert query(tees, "SELECT colori, riquadro FROM catalog_product_prints ORDER BY posizione") == \
        [(["rosso"], [300, 400, 420, 600]), (["rosso"], [600, 400, 700, 600])]
    # Foto non utile: niente dalla foto, nemmeno i vecchi tag; e le regole gratuite non li rimettono.
    plain = _voices(tees, "T-shirt Plain")
    assert "cappuccio" not in plain and "con logo" not in plain
    assert query(tees, "SELECT utile FROM catalog_photo_reviews ORDER BY utile") == [(False,), (True,), (True,), (True,)]
    with connect_database(tees) as conn:
        apply_feature_rules(conn)
        conn.commit()
    assert "con logo" not in _voices(tees, "T-shirt Plain")
    assert "logo grande" not in _voices(tees, "Piumino Nuptse")  # il tag vecchio della foto perde contro Gemini


def test_old_photo_tags_lose_when_gemini_denies_the_voice(tees):
    def no_logo(prompt: str, images=()) -> str:
        ids = [item["id"] for item in json.loads(prompt[prompt.rindex("\n[") + 1:])]
        return json.dumps([{"id": i, "features": [], "foto_utile": True} for i in ids])

    before = _voices(tees, "T-shirt Plain")
    assert "con logo" in before  # dal tag "logo" della foto
    with connect_database(tees) as conn:
        stats = enrich_features_with_gemini(conn, no_logo, download=lambda url: (b"foto", "image/jpeg"))
        apply_feature_rules(conn)
        conn.commit()
    assert stats.tag_foto_smentiti > 0
    assert "con logo" not in _voices(tees, "T-shirt Plain")


def test_report_shows_technique_brand_and_unusable_photo(tees):
    from trovai_pipeline.eval_checks import prints_report

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        # La t-shirt con la foto inutile ha un logo detto dal negozio.
        plain = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'T-shirt Plain'")[0][0]
        conn.execute("INSERT INTO catalog_product_features (product_id, feature, source) VALUES (?, 'con logo', 'testo')",
                     (plain,))
        conn.commit()
        lines: list[str] = []
        prints_report(conn, lines.append)
    text = "\n".join(lines)
    assert "ricamo (schiena, piccola, disegno): cuore ricamato sulla schiena" in text
    assert "etichetta del marchio" not in text
    assert "NON utile per Gemini" in text and "foto non utili: 1" in text
    capo = ("manca il riquadro del capo nella foto 1: Gemini non l'ha dato e il codice non l'ha trovato nei pixel "
            "(sfondo non uniforme: foto indossata o ambientata)")
    assert f"logo (petto, ricamata): grandezza non misurata, {capo} (Gemini: piccola); colore rosso" in text
    # In fondo, tutte le grandezze decise da Gemini con il motivo.
    assert "GRANDEZZA DECISA DA GEMINI (il codice non ha potuto misurarla): 3" in text
    assert "- T-shirt Boxt: logo petto, stampata, Gemini dice grande; motivo: Gemini non ha dato il riquadro della grafica" in text
    assert f"- T-shirt Arte: logo petto, ricamata, Gemini dice piccola; motivo: {capo}" in text
    assert f"- T-shirt Arte: ricamo schiena, Gemini dice piccola; motivo: {capo}" in text
    assert f"[grandezza decisa da Gemini: piccola; {capo}]" in text
    assert "loghi salvati: 3; con riquadro: 2; grandezza misurata: 1; colore controllato: 0" in text
    assert "colori: rosso; ritaglio dalla foto: senza vettore" in text
    assert "DUBBIO: logo senza colore" in text  # la t-shirt con il logo detto solo dal negozio
    assert "logo (petto, ricamata, foto 2): logo standard (largo 25% del capo); colore bianco" in text


def test_graphic_box_and_colors_are_checked():
    from trovai_pipeline.catalog_prints import graphic_box, graphic_colors

    assert graphic_box([100, 200, 300, 400]) == [100, 200, 300, 400]
    for wrong in ([300, 200, 100, 400], [0, 0, 3, 3], [0, 0, 1200, 10], "riquadro", [1, 2, 3]):
        assert graphic_box(wrong) is None, wrong
    assert graphic_colors(["Navy", "blu", "silver", "sconosciuto", 3]) == ["blu", "grigio"]


def _photo(width=200, height=100) -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    image = Image.new("RGB", (width, height), "white")
    image.paste((0, 0, 255), (100, 0, 200, 50))  # quadrato blu in alto a destra
    image.save(out, format="PNG")
    return out.getvalue()


def test_the_crop_takes_only_the_graphic():
    import io

    from PIL import Image

    from trovai_pipeline.catalog_prints import crop_box

    data, mime = crop_box(_photo(), [0, 500, 500, 1000], margin=0)
    with Image.open(io.BytesIO(data)) as crop:
        assert mime == "image/jpeg" and crop.size == (100, 50)
        red, green, blue = crop.convert("RGB").getpixel((50, 25))
        assert blue > 200 and red < 50


def test_graphics_get_an_image_vector_from_the_crop_and_colors_in_the_text(tees):
    from trovai_pipeline.catalog_prints import embed_print_images, print_embedding_text
    from trovai_pipeline.image_embeddings import DIMENSIONS

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        conn.commit()
        print_id = query(tees, "SELECT id FROM catalog_product_prints ORDER BY posizione")[0][0]
        assert "Colori: rosso" in print_embedding_text(conn, print_id)
        crops: list[bytes] = []

        def embed_image(data: bytes, mime: str) -> list[float]:
            crops.append(data)
            return [0.1] * DIMENSIONS

        # Due grafiche con il riquadro: il logo ARTE con il cuore (logo e disegno) e il cuore sulla schiena.
        assert embed_print_images(conn, embed_image, lambda url: (_photo(1000, 1000), "image/png")) == 2
        # Gia' fatto: non si rifa'.
        assert embed_print_images(conn, embed_image, lambda url: (_photo(1000, 1000), "image/png")) == 0
    assert len(crops) == 2
    assert query(tees, "SELECT DISTINCT image_embedding_model IS NOT NULL, image_embedding_dimensions "
                       "FROM catalog_product_prints") == [(True, DIMENSIONS)]


def test_feed_extra_photos_are_kept_and_numbered():
    from trovai_pipeline.catalog_facets import photo_parts
    from trovai_pipeline.feed_cleaner import extra_image_links

    row = {"image_link": "https://s/1.jpg", "large_image": "https://s/1.jpg", "alternate_image": "https://s/2.jpg",
           "alternate_image_two": "https://s/2.jpg", "alternate_image_three": "nessuna",
           "alternate_image_four": "https://s/3.jpg"}
    assert extra_image_links(row) == ["https://s/2.jpg", "https://s/3.jpg"]

    class FakeTypes:
        class Part:
            @staticmethod
            def from_bytes(data, mime_type):
                return data

    parts = photo_parts([(7, b"a", "image/jpeg"), (7, b"b", "image/jpeg"), (9, b"c", "image/jpeg")], FakeTypes)
    assert parts == ["Foto 1 del prodotto id 7:", b"a", "Foto 2 del prodotto id 7:", b"b", "Foto 1 del prodotto id 9:", b"c"]


def test_extra_photos_reach_gemini_and_a_new_photo_means_a_new_reading(tees):
    from trovai_pipeline.catalog_facets import product_photos

    photos = product_photos(connect_database(tees))
    nuptse = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'Piumino Nuptse'")[0][0]
    boxt = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'T-shirt Boxt'")[0][0]
    assert photos[nuptse][2] == ("https://x.example/n1-lato.jpg",) and "|" in photos[nuptse][1]
    assert photos[boxt][2] == () and "|" not in photos[boxt][1]
    seen: dict[int, int] = {}
    reply = _reply(tees)

    def generate(prompt, images=()):
        for pid, _, _ in images:
            seen[pid] = seen.get(pid, 0) + 1
        return reply(prompt, images)

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, generate, download=lambda url: (b"foto", "image/jpeg"))
        conn.commit()
    assert seen[nuptse] == 2 and seen[boxt] == 1


def test_measured_logo_size_thresholds():
    from trovai_pipeline.catalog_prints import garment_boxes, measured_logo_size

    assert [measured_logo_size(r) for r in (0.05, 0.13, 0.15, 0.3, 0.34, None)] == \
        ["logo piccolo", "logo piccolo", "logo standard", "logo standard", "logo grande", None]
    assert garment_boxes([{"foto": 2, "riquadro": [0, 100, 900, 800]}, {"riquadro": [5, 5, 6, 6]}, "x"]) == \
        {2: [0, 100, 900, 800]}


def _logo_photo(logo=(255, 255, 255), cloth=(0, 0, 0)) -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    image = Image.new("RGB", (1000, 1000), cloth)
    image.paste(logo, (420, 420, 580, 580))  # logo al centro del riquadro [400, 400, 600, 600]
    image.save(out, format="PNG")
    return out.getvalue()


def test_pixel_colors_of_the_logo_without_the_cloth():
    from trovai_pipeline.catalog_prints import logo_pixel_colors, pixel_color

    assert [pixel_color(*rgb) for rgb in ((250, 250, 250), (10, 10, 10), (128, 128, 128), (220, 20, 20),
                                          (20, 60, 200), (30, 160, 60), (240, 200, 30), (110, 70, 30))] == \
        ["bianco", "nero", "grigio", "rosso", "blu", "verde", "giallo", "marrone"]
    assert logo_pixel_colors(_logo_photo(), [400, 400, 600, 600]) == ["bianco"]
    assert logo_pixel_colors(_logo_photo((220, 20, 20), (250, 250, 250)), [400, 400, 600, 600]) == ["rosso"]
    # Tono su tono: resta il colore del capo.
    assert logo_pixel_colors(_logo_photo((0, 0, 0)), [400, 400, 600, 600]) == ["nero"]


def test_logo_color_checked_on_the_crop(tees):
    from trovai_pipeline.catalog_prints import check_logo_colors

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        conn.commit()
        logo = query(tees, "SELECT id FROM catalog_product_logos WHERE grandezza_misurata IS NOT NULL")[0][0]
        conn.execute("UPDATE catalog_product_logos SET riquadro = NULL WHERE id <> ?", (logo,))
        conn.execute("UPDATE catalog_product_logos SET riquadro = ARRAY[400, 400, 600, 600] WHERE id = ?", (logo,))
        conn.commit()
        # Gemini dice bianco, i pixel dicono bianco: confermato, nessuna chiamata.
        calls: list[str] = []
        stats = check_logo_colors(conn, lambda url: (_logo_photo(), "image/png"),
                                  lambda prompt, data, mime: calls.append(prompt) or "{}")
        assert stats["colori_confermati"] == 1 and not calls
        assert query(tees, f"SELECT colore_controllo, colori_pixel FROM catalog_product_logos WHERE id = {logo}") == \
            [("confermato", ["bianco"])]
        # Gemini diceva bianco ma il logo e' rosso: seconda lettura del ritaglio.
        conn.execute("UPDATE catalog_product_logos SET colore_controllo = NULL WHERE id = ?", (logo,))
        conn.commit()
        grey = lambda url: (_logo_photo((220, 20, 20)), "image/png")  # noqa: E731
        stats = check_logo_colors(conn, grey, lambda prompt, data, mime: json.dumps({"colori": ["rosso"]}))
        assert stats["riletture_colore"] == 1 and stats["colori_confermati"] == 1
        assert query(tees, f"SELECT colori, colore_controllo FROM catalog_product_logos WHERE id = {logo}") == \
            [(["rosso"], "confermato")]
        # Seconda lettura che resta in disaccordo (o assente): colore incerto.
        conn.execute("UPDATE catalog_product_logos SET colori = '{bianco}', colore_controllo = NULL WHERE id = ?", (logo,))
        conn.commit()
        stats = check_logo_colors(conn, grey, None)
        assert stats["colori_incerti"] == 1
    assert query(tees, f"SELECT colore_controllo FROM catalog_product_logos WHERE id = {logo}") == [("incerto",)]


def test_all_photos_of_a_product_fit_in_one_call():
    import io

    from PIL import Image

    from trovai_pipeline import catalog_facets
    from trovai_pipeline.catalog_facets import fit_photos

    def noisy(size: int) -> bytes:
        out = io.BytesIO()
        Image.effect_noise((size, size), 100).convert("RGB").save(out, format="PNG")
        return out.getvalue()

    photos = [(1, noisy(1200), "image/png") for _ in range(5)]
    light = fit_photos(photos[:1])
    assert light == photos[:1]  # sotto il limite: la foto resta l'originale
    limit = catalog_facets.MAX_PHOTO_BYTES_PER_CALL
    try:
        catalog_facets.MAX_PHOTO_BYTES_PER_CALL = sum(len(p[1]) for p in photos) // 2
        fitted = fit_photos(photos)
        # Nessuna foto scartata: tutte e cinque, ricompresse, dentro il limite della chiamata.
        assert len(fitted) == 5 and sum(len(p[1]) for p in fitted) <= catalog_facets.MAX_PHOTO_BYTES_PER_CALL
        assert all(p[2] == "image/jpeg" for p in fitted)
    finally:
        catalog_facets.MAX_PHOTO_BYTES_PER_CALL = limit


def test_inside_logos_are_not_logos():
    # Solo un logo sulla soletta: niente "con logo" letto da Gemini.
    assert graphic_voices(["con logo", "logo piccolo"], {**graphics(), "interni": 1}, ALL, neutral=True) == []
    # Un logo interno e uno in vista: il logo resta.
    assert "con logo" in graphic_voices(["con logo"], {**graphics(loghi=[None]), "interni": 1}, ALL, neutral=False)


def test_inside_graphics_are_not_saved(tees):
    from trovai_pipeline.catalog_prints import load_tree, prints_prompt, save_prints, subject_index

    with connect_database(tees) as conn:
        tree = load_tree(conn)
        product = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'T-shirt Plain'")[0][0]
        result = save_prints(conn, product, [{"tecnica": "stampata", "del_marchio": True, "posizione": "interno",
                                              "testo": "BASIC", "descrizione": "logo sulla soletta", "soggetti": []}],
                             tree, subject_index(tree), "Basic")
        conn.commit()
        assert result["interni"] == 1 and not result["loghi"]
        assert "interno" in prints_prompt(tree) and "vanno SEMPRE scritti" in prints_prompt(tree)
    assert query(tees, f"SELECT count(*) FROM catalog_product_logos WHERE product_id = {product}") == [(0,)]


def test_the_same_graphic_written_twice_is_one():
    from trovai_pipeline.catalog_prints import box_overlap, same_graphic

    assert box_overlap([0, 0, 100, 100], [0, 0, 100, 100]) == 1.0
    assert box_overlap([0, 0, 100, 100], [200, 200, 300, 300]) == 0.0
    assert same_graphic((1, [100, 100, 200, 200], "altro", "logo"), (1, [105, 102, 205, 198], "altro", "logo"))
    assert not same_graphic((1, [100, 100, 200, 200], "petto", "logo"), (2, [100, 100, 200, 200], "petto", "logo"))
    # Senza riquadro non si unisce: lo stesso marchio puo' stare in due punti del capo.
    assert not same_graphic((1, None, "manica", "laneus"), (1, None, "manica", "laneus"))
    assert not same_graphic((1, [100, 100, 200, 200], "fianco", "tnf"), (1, [300, 100, 700, 600], "fianco", "tnf"))


def test_measured_size_replaces_the_size_gemini_guessed(tees):
    from trovai_pipeline.catalog_features import apply_measured_logo_sizes

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        nuptse = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'Piumino Nuptse'")[0][0]
        # Una lettura vecchia aveva lasciato "logo grande" di Gemini.
        conn.execute("INSERT INTO catalog_product_features (product_id, feature, source) VALUES (?, 'logo grande', 'gemini') "
                     "ON CONFLICT DO NOTHING", (nuptse,))
        conn.commit()
        assert apply_measured_logo_sizes(conn) == 1
        assert apply_measured_logo_sizes(conn) == 0  # gia' a posto
        conn.commit()
    sizes = {r[0] for r in query(tees, f"SELECT feature FROM catalog_product_features WHERE product_id = {nuptse} "
                                       "AND feature LIKE 'logo %'")}
    assert sizes == {"logo standard"}


def test_logo_color_two_readings_agree_and_the_cloth_is_not_the_logo(tees):
    from trovai_pipeline.catalog_prints import check_logo_colors

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        logo = query(tees, "SELECT id FROM catalog_product_logos WHERE grandezza_misurata IS NOT NULL")[0][0]
        conn.execute("UPDATE catalog_product_logos SET riquadro = NULL WHERE id <> ?", (logo,))
        # Gemini scrive anche il nero del tessuto attorno al logo bianco.
        conn.execute("UPDATE catalog_product_logos SET riquadro = ARRAY[400, 400, 600, 600], colori = '{bianco,nero}' "
                     "WHERE id = ?", (logo,))
        conn.commit()
        check_logo_colors(conn, lambda url: (_logo_photo(), "image/png"))
        assert query(tees, f"SELECT colori, colore_controllo FROM catalog_product_logos WHERE id = {logo}") == \
            [(["bianco"], "confermato")]
        # I pixel non vedono il rosso (foto con logo grigio) ma la seconda lettura conferma la prima: confermato.
        conn.execute("UPDATE catalog_product_logos SET colori = '{rosso}', colore_controllo = NULL WHERE id = ?", (logo,))
        conn.commit()
        stats = check_logo_colors(conn, lambda url: (_logo_photo((128, 128, 128)), "image/png"),
                                  lambda prompt, data, mime: json.dumps({"colori": ["rosso"]}))
        assert stats["colori_confermati"] == 1
        # Un controllo gia' fatto con questa versione non si rifa'.
        assert check_logo_colors(conn, lambda url: (_logo_photo(), "image/png"))["loghi_controllati"] == 0


def test_pixel_colors_that_look_alike_agree():
    from trovai_pipeline.catalog_prints import pixels_agree

    assert pixels_agree("beige", ["bianco"])  # logo avorio tono su tono
    assert pixels_agree("bianco", ["grigio"])  # logo bianco in ombra
    assert not pixels_agree("rosso", ["bianco"])
    assert not pixels_agree("bianco", ["nero"])


def test_new_thresholds_recompute_stored_sizes(tees):
    from trovai_pipeline.catalog_features import apply_measured_logo_sizes

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        logo = query(tees, "SELECT id FROM catalog_product_logos WHERE grandezza_misurata IS NOT NULL")[0][0]
        conn.execute("UPDATE catalog_product_logos SET larghezza_relativa = 0.13 WHERE id = ?", (logo,))
        conn.commit()
        apply_measured_logo_sizes(conn)
        conn.commit()
    assert query(tees, f"SELECT grandezza_misurata FROM catalog_product_logos WHERE id = {logo}") == [("logo piccolo",)]


def test_knitted_logo_is_a_logo_not_embroidery():
    # La scritta LANEUS lavorata nella maglia: logo, non ricamo.
    found = graphic_voices(["con logo", "ricamato"], graphics(tecniche_logo={"tessuta"}, loghi=[None]), ALL, neutral=False)
    assert "con logo" in found and "ricamato" not in found
    # Con anche un ricamo vero il capo resta ricamato.
    assert "ricamato" in graphic_voices(["ricamato"], graphics(tecniche_logo={"tessuta", "ricamata"}, loghi=[None]),
                                        ALL, neutral=False)


def test_positions_said_with_other_words():
    from trovai_pipeline.catalog_prints import position_of

    cases = {"soletta": "interno", "sottopiede": "interno", "etichetta interna": "interno", "lato esterno": "fianco",
             "laterale": "fianco", "retro": "schiena", "tallone": "tallone", "petto sinistro": "petto",
             "sul davanti": "fronte intero", "manica sinistra": "manica", "boh": "altro", "": None, "fianco": "fianco"}
    assert {word: position_of(word) for word in cases} == cases


def test_the_same_logo_on_both_shoes_of_a_pair_is_one():
    from trovai_pipeline.catalog_prints import same_on_pair

    left, right = (1, [500, 100, 560, 250], "interno", "superga"), (1, [500, 600, 560, 760], "interno", "superga")
    assert same_on_pair(left, right)
    assert not same_on_pair(left, (1, [500, 600, 560, 760], "tallone", "superga"))  # punto diverso
    assert not same_on_pair(left, (1, [500, 600, 560, 960], "interno", "superga"))  # larghezza troppo diversa


def test_pair_logos_saved_once_but_sleeves_twice(tees):
    from trovai_pipeline.catalog_prints import load_tree, save_prints, subject_index

    logo = {"tecnica": "stampata", "del_marchio": True, "posizione": "fianco", "testo": "BASIC", "descrizione": "logo",
            "soggetti": [], "colori": ["nero"]}
    with connect_database(tees) as conn:
        tree = load_tree(conn)
        product = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'T-shirt Plain'")[0][0]
        two = [{**logo, "riquadro": [500, 100, 560, 250]}, {**logo, "riquadro": [500, 600, 560, 760]}]
        assert len(save_prints(conn, product, two, tree, subject_index(tree), "Basic", pair=True)["loghi"]) == 1
        assert len(save_prints(conn, product, two, tree, subject_index(tree), "Basic")["loghi"]) == 2
        conn.rollback()


def test_embossed_logo_is_a_logo_not_embroidery():
    found = graphic_voices(["con logo", "ricamato"], graphics(tecniche_logo={"impressa"}, loghi=[None]), ALL, neutral=False)
    assert "con logo" in found and "ricamato" not in found


def test_shop_graphic_voices_denied_by_gemini_are_rechecked(tees):
    from trovai_pipeline.catalog_features import graphic_voices_denied

    product = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'T-shirt Boxt'")[0][0]
    with connect_database(tees) as conn:
        conn.execute("INSERT INTO catalog_product_features (product_id, feature, source) VALUES (?, 'con stampa', 'testo') "
                     "ON CONFLICT DO NOTHING", (product,))
        conn.execute("INSERT INTO catalog_feature_checks (product_id, feature, text_sha256) VALUES (?, 'con stampa', 'x') "
                     "ON CONFLICT DO NOTHING", (product,))
        assert graphic_voices_denied(conn).get(product) == {"con stampa"}
        # Se Gemini la da' anche lui, nessun dubbio.
        conn.execute("INSERT INTO catalog_product_features (product_id, feature, source) VALUES (?, 'con stampa', 'gemini') "
                     "ON CONFLICT DO NOTHING", (product,))
        assert product not in graphic_voices_denied(conn)
        conn.rollback()


def test_a_brand_graphic_without_subjects_or_text_is_only_a_logo(tees):
    # T-Boxt: il nome DIESEL deformato, descritto come "grafica astratta" del marchio senza soggetti.
    from trovai_pipeline.catalog_prints import load_tree, save_prints, subject_index

    with connect_database(tees) as conn:
        tree = load_tree(conn)
        product = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'T-shirt Plain'")[0][0]
        result = save_prints(conn, product, [{"tecnica": "stampata", "del_marchio": True, "posizione": "petto",
                                              "tipo": "grafica astratta", "grandezza": "grande",
                                              "descrizione": "grande stampa nera astratta", "soggetti": []}],
                             tree, subject_index(tree), "Diesel")
        conn.commit()
        assert result["salvate"] == 0 and result["loghi"] == ["logo grande"]
        assert result["tecniche_logo"] == {"stampata"}
    assert query(tees, f"SELECT count(*) FROM catalog_product_prints WHERE product_id = {product}") == [(0,)]
    assert query(tees, f"SELECT count(*) FROM catalog_product_logos WHERE product_id = {product}") == [(1,)]


def test_a_logo_said_from_the_photo_needs_a_logo_in_view():
    # Mood: Gemini dice "con logo" guardando la foto ma non descrive nessun logo: non si da'.
    assert graphic_voices(["con logo", "ricamato"], graphics(), ALL, neutral=False, photo=True) == ["ricamato"]
    # Se lo scrive il negozio resta.
    assert graphic_voices(["con logo"], graphics(), ALL, neutral=False, photo=True,
                          said_in_text={"con logo"}) == ["con logo"]
    assert graphic_voices(["con logo"], graphics(), ALL, neutral=False, photo=True,
                          said_in_text={"logo piccolo"}) == ["con logo"]
    # Senza foto vera (solo testo) non si tocca.
    assert graphic_voices(["con logo"], graphics(), ALL, neutral=False) == ["con logo"]


def test_two_different_sizes_from_gemini_keep_only_con_logo():
    # Oakley: "logo standard" per il prodotto, "piccola" sulla grafica del logo: non e' sicuro.
    sizes = ALL | {"logo standard"}
    found = graphic_voices(["con logo", "logo standard"], graphics(loghi=["logo piccolo"]), sizes, neutral=False,
                           size_confidence=90, photo=True)
    assert found == ["con logo"]
    # Le due coincidono: resta la grandezza.
    assert set(graphic_voices(["con logo", "logo piccolo"], graphics(loghi=["logo piccolo"]), sizes, neutral=False,
                              size_confidence=90, photo=True)) == {"con logo", "logo piccolo"}


def test_measured_size_beats_the_shop_and_orphan_sizes_go(tees):
    from trovai_pipeline.catalog_features import apply_measured_logo_sizes

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        nuptse = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'Piumino Nuptse'")[0][0]
        plain = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'T-shirt Plain'")[0][0]
        # Il negozio scrive "logo piccolo" ma il logo misurato e' standard (Diesel S-Kinny).
        conn.execute("INSERT INTO catalog_product_features (product_id, feature, source) VALUES (?, 'logo piccolo', 'testo') "
                     "ON CONFLICT DO NOTHING", (nuptse,))
        # Una grandezza di Gemini rimasta senza "con logo" (logo tolto perche' non si vede: Taion).
        conn.execute("DELETE FROM catalog_product_features WHERE product_id = ? AND feature IN "
                     "('con logo', 'logo piccolo', 'logo standard', 'logo grande')", (plain,))
        conn.execute("INSERT INTO catalog_product_features (product_id, feature, source) VALUES (?, 'logo piccolo', 'gemini') "
                     "ON CONFLICT DO NOTHING", (plain,))
        conn.execute("INSERT INTO catalog_feature_checks (product_id, feature, text_sha256) VALUES (?, 'con logo', 'x') "
                     "ON CONFLICT DO NOTHING", (plain,))
        conn.commit()
        assert apply_measured_logo_sizes(conn) == 2
        assert apply_measured_logo_sizes(conn) == 0
        conn.commit()
    assert {r[0] for r in query(tees, f"SELECT feature FROM catalog_product_features WHERE product_id = {nuptse} "
                                      "AND feature LIKE 'logo %'")} == {"logo standard"}
    assert query(tees, f"SELECT count(*) FROM catalog_product_features WHERE product_id = {plain} "
                       "AND feature LIKE '%logo%'") == [(0,)]


def test_brand_symbols_are_logos_and_designs_and_labels_are_never_logos(tees):
    # Il felino Puma: logo del marchio E disegno di un puma (chi cerca "con un puma" lo trova, dopo i piu' grandi).
    # La scritta THE NORTH FACE: solo logo. L'etichetta TNF accanto alla grande scritta: non conta.
    from trovai_pipeline.catalog_prints import is_label, load_tree, save_prints, subject_index

    assert is_label({"descrizione": "piccola etichetta con logo del marchio"})
    assert is_label({"etichetta": True, "descrizione": "logo"})
    assert not is_label({"descrizione": "logo del marchio ricamato"})
    with connect_database(tees) as conn:
        tree = load_tree(conn)
        product = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'T-shirt Plain'")[0][0]
        result = save_prints(conn, product, [
            {"tecnica": "stampata", "del_marchio": True, "posizione": "petto", "grandezza": "piccola",
             "tipo": "disegno", "descrizione": "logo Puma raffigurante un felino in salto",
             "soggetti": [{"nome": "puma", "sinonimi": ["cougar"], "sopra": "animale"}],
             "riquadro": [100, 400, 200, 500], "foto": 1},
            {"tecnica": "applicata", "del_marchio": True, "etichetta": True, "posizione": "fianco",
             "testo": "THE NORTH FACE", "descrizione": "logo cucito", "soggetti": []},
            {"tecnica": "stampata", "del_marchio": True, "posizione": "fianco", "grandezza": "grande",
             "testo": "THE NORTH FACE", "descrizione": "grande scritta del marchio", "soggetti": []},
        ], tree, subject_index(tree), "The North Face", garments={1: [0, 100, 1000, 900]})
        conn.commit()
        assert result["salvate"] == 1 and result["etichette"] == 1
        assert result["loghi"] == ["logo piccolo", "logo grande"]
        assert "applicata" not in result["tecniche_logo"] and not result["tecniche"]  # un logo non fa "con stampa"
    prints = query(tees, f"""SELECT p.del_marchio, p.larghezza_relativa, array_agg(s.subject ORDER BY s.subject)
        FROM catalog_product_prints AS p JOIN catalog_print_subjects AS s ON s.print_id = p.id
        WHERE p.product_id = {product} GROUP BY p.id""")
    assert prints == [(True, 0.125, ["animale", "essere vivente", "felino", "puma"])]  # largo 100 su 800: misurato come i loghi
    assert query(tees, f"SELECT count(*) FROM catalog_product_logos WHERE product_id = {product}") == [(2,)]
    assert query(tees, f"SELECT count(*) FROM catalog_product_logos WHERE product_id = {product} "
                       "AND print_id IS NOT NULL") == [(1,)]
    # Solo un'etichetta: nessun logo in vista.
    assert graphic_voices(["con logo", "logo piccolo"], {**graphics(), "etichette": 1}, ALL, neutral=False) == []


def test_a_print_said_from_the_photo_needs_a_print_described():
    # Trolley Sprayground: "con stampa" guardando la foto ma nessuna grafica descritta: non si da'.
    assert graphic_voices(["con stampa"], graphics(), ALL, neutral=False, photo=True) == []
    assert graphic_voices(["con stampa"], graphics(), ALL, neutral=False, photo=True,
                          said_in_text={"con stampa"}) == ["con stampa"]


def test_graphic_voices_are_reread_together(tees):
    # Cambia solo la spiegazione di "con logo": si rileggono anche ricamo e grandezze, cosi' una voce
    # vecchia ("ricamato" sulla T-Boxt, che ha solo un logo stampato) non resta.
    prompts: list[str] = []
    generate = _reply(tees)

    def spy(prompt, images=()):
        prompts.append(prompt)
        return generate(prompt, images)

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, generate, download=lambda url: (b"foto", "image/jpeg"))
        boxt = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'T-shirt Boxt'")[0][0]
        conn.execute("INSERT INTO catalog_product_features (product_id, feature, source) VALUES (?, 'ricamato', 'gemini') "
                     "ON CONFLICT DO NOTHING", (boxt,))
        conn.execute("UPDATE catalog_feature_checks SET guidance_sha256 = 'vecchia' WHERE product_id = ? "
                     "AND feature = 'con logo'", (boxt,))
        conn.commit()
        enrich_features_with_gemini(conn, spy, download=lambda url: (b"foto", "image/jpeg"))
        conn.commit()
    asked = [line.split(" (")[0][2:] for line in prompts[0].splitlines() if line.startswith("- ") and " (si vede" in line]
    assert len(prompts) == 1 and {"con logo", "ricamato", "logo grande"} <= set(asked)
    boxt_voices = _voices(tees, "T-shirt Boxt")
    assert "ricamato" not in boxt_voices and {"con logo", "logo grande"} <= boxt_voices


def _product_photo(background=(255, 255, 255), noisy=False) -> bytes:
    import io
    import random

    from PIL import Image

    image = Image.new("RGB", (500, 400), background)
    if noisy:
        rnd = random.Random(1)
        for x in range(0, 500, 5):
            for y in range(0, 400, 5):
                image.paste((rnd.randint(0, 255), rnd.randint(0, 255), rnd.randint(0, 255)), (x, y, x + 5, y + 5))
    image.paste((20, 20, 20), (100, 80, 400, 360))  # il capo: x 100-400, y 80-360
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def test_garment_box_from_pixels_only_on_a_plain_background():
    from trovai_pipeline.catalog_prints import pixel_garment_box

    box = pixel_garment_box(_product_photo())
    assert box is not None
    assert abs(box[0] - 200) <= 10 and abs(box[1] - 200) <= 10 and abs(box[2] - 900) <= 10 and abs(box[3] - 800) <= 10
    assert pixel_garment_box(_product_photo(noisy=True)) is None  # foto in un ambiente: decide Gemini
    assert pixel_garment_box(b"non e' una foto") is None


def test_the_same_logo_twice_in_a_single_spot_is_one(tees):
    from trovai_pipeline.catalog_prints import load_tree, save_prints, subject_index

    logo = {"tecnica": "ricamata", "del_marchio": True, "posizione": "petto", "grandezza": "piccola",
            "testo": "ARTE", "descrizione": "logo ricamato", "soggetti": []}
    sleeve = {**logo, "posizione": "manica"}
    with connect_database(tees) as conn:
        tree = load_tree(conn)
        product = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'T-shirt Plain'")[0][0]
        result = save_prints(conn, product, [logo, dict(logo, descrizione="cuore ricamato"), sleeve, sleeve],
                             tree, subject_index(tree), "Arte Antwerp")
        conn.commit()
    # Petto: un posto solo -> uno; maniche: destra e sinistra -> due.
    assert len(result["loghi"]) == 3
    assert sorted(r[0] for r in query(tees, f"SELECT posizione FROM catalog_product_logos WHERE product_id = {product}")) \
        == ["manica", "manica", "petto"]


def test_the_most_precise_subject_named_in_the_description():
    from trovai_pipeline.catalog_prints import DEFAULT_SUBJECTS, refine_subject, subject_index

    tree = {key: (parent, list(synonyms)) for key, (parent, synonyms) in DEFAULT_SUBJECTS.items()}
    index = subject_index(tree)
    assert refine_subject("pesce", "sagoma stilizzata di uno squalo con linee rosse", tree, index) == "squalo"
    assert refine_subject("pesce", "un pesce rosso", tree, index) == "pesce"
    assert refine_subject("squalo", "un animale", tree, index) == "squalo"  # mai verso l'alto


def test_shop_size_beats_an_unmeasured_gemini_size(tees):
    from trovai_pipeline.catalog_features import apply_measured_logo_sizes

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        arte = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'T-shirt Arte'")[0][0]
        # Diesel S-Kinny: il negozio scrive "logo grande", Gemini a occhio "logo piccolo", nessuna misura.
        conn.execute("INSERT INTO catalog_product_features (product_id, feature, source) VALUES (?, 'logo grande', 'testo') "
                     "ON CONFLICT DO NOTHING", (arte,))
        conn.commit()
        apply_measured_logo_sizes(conn)
        conn.commit()
    assert {r[0] for r in query(tees, f"SELECT feature FROM catalog_product_features WHERE product_id = {arte} "
                                      "AND feature LIKE 'logo %'")} == {"logo grande"}


def test_graphics_can_be_reread_on_request(tees):
    from trovai_pipeline.catalog_features import forget_graphic_readings

    prompts: list[str] = []
    generate = _reply(tees)

    def spy(prompt, images=()):
        prompts.append(prompt)
        return generate(prompt, images)

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, generate, download=lambda url: (b"foto", "image/jpeg"))
        conn.commit()
        enrich_features_with_gemini(conn, spy, download=lambda url: (b"foto", "image/jpeg"))
        assert not any("T-shirt Boxt" in p for p in prompts)  # gia' letta: non si rilegge
        assert forget_graphic_readings(conn) > 0
        conn.commit()
        prompts.clear()
        enrich_features_with_gemini(conn, spy, download=lambda url: (b"foto", "image/jpeg"))
        conn.commit()
    assert any("T-shirt Boxt" in p and "GRAFICHE:" in p for p in prompts)
    assert {"con logo", "logo grande"} <= _voices(tees, "T-shirt Boxt")


def test_a_graphic_kept_only_for_the_shop_text_is_marked_and_beats_the_photo_tag(tees):
    from trovai_pipeline.catalog_features import FROM_TEXT, drop_denied_photo_voices, unseen_graphic_voices

    assert unseen_graphic_voices(["con logo", "ricamato"], graphics()) == {"con logo", "ricamato"}
    assert unseen_graphic_voices(["con logo", "ricamato"], graphics(loghi=["logo piccolo"], tecniche_logo={"ricamata"})) \
        == set()
    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        nuptse = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'Piumino Nuptse'")[0][0]
        # Gemini tiene "con logo" solo per il testo; un vecchio tag della foto dice che si vede.
        conn.execute("UPDATE catalog_product_features SET confidence = ? WHERE product_id = ? AND feature = 'con logo' "
                     "AND source = 'gemini'", (FROM_TEXT, nuptse))
        conn.execute("INSERT INTO catalog_product_features (product_id, feature, source) VALUES (?, 'con logo', 'foto') "
                     "ON CONFLICT DO NOTHING", (nuptse,))
        conn.commit()
        assert drop_denied_photo_voices(conn) >= 1
        conn.commit()
    assert query(tees, f"SELECT source, confidence FROM catalog_product_features WHERE product_id = {nuptse} "
                       "AND feature = 'con logo'") == [("gemini", "dal testo")]


def test_a_design_without_subjects_takes_them_from_its_description(tees):
    from trovai_pipeline.catalog_prints import DEFAULT_SUBJECTS, subject_index, subjects_in_description

    tree = {key: (parent, list(synonyms)) for key, (parent, synonyms) in DEFAULT_SUBJECTS.items()}
    index = subject_index(tree)
    assert subjects_in_description("sagoma di bocca di squalo stilizzata", tree, index) == ["squalo"]
    assert subjects_in_description("un pesce e uno squalo", tree, index) == ["squalo"]  # solo il piu' preciso
    assert subjects_in_description("righe colorate", tree, index) == []


def test_every_subject_of_a_design_has_its_own_size(tees):
    # Felpa con un paesaggio di montagna e una capra gigante dentro: la capra ha la sua grandezza; "animale" vale
    # quanto la capra; un disegno con un solo soggetto vale quanto il disegno intero.
    from trovai_pipeline.catalog_prints import load_tree, refresh_print_ancestors, save_prints, subject_index

    with connect_database(tees) as conn:
        tree = load_tree(conn)
        product = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'T-shirt Plain'")[0][0]
        save_prints(conn, product, [
            {"tecnica": "stampata", "del_marchio": False, "posizione": "petto", "grandezza": "grande",
             "descrizione": "paesaggio di montagna con una grande capra", "foto": 1, "riquadro": [100, 100, 700, 900],
             "soggetti": [{"nome": "montagna", "riquadro": [100, 100, 500, 900]},
                          {"nome": "capra", "sopra": "animale", "riquadro": [300, 300, 700, 700]}]},
            {"tecnica": "ricamata", "del_marchio": False, "posizione": "schiena", "grandezza": "piccola",
             "descrizione": "piccolo cavallo", "foto": 1, "riquadro": [100, 450, 200, 530],
             "soggetti": [{"nome": "cavallo"}]},
        ], tree, subject_index(tree), "Basic", garments={1: [0, 100, 1000, 900]})
        conn.commit()
        rows = query(tees, f"""SELECT p.posizione, s.subject, s.larghezza_relativa FROM catalog_print_subjects AS s
            JOIN catalog_product_prints AS p ON p.id = s.print_id WHERE p.product_id = {product}""")
        sizes = {(where, subject): size for where, subject, size in rows}
        assert sizes[("petto", "montagna")] == 1.0 and sizes[("petto", "capra")] == 0.5  # 400 su 800
        assert sizes[("petto", "animale")] == 0.5  # il nodo sopra prende la grandezza della capra
        assert sizes[("schiena", "cavallo")] == 0.1  # soggetto solo: quanto il disegno (80 su 800)
        assert sizes[("schiena", "animale")] == 0.1
        # Rifare i nodi sopra (albero cambiato) tiene le grandezze.
        refresh_print_ancestors(conn)
        conn.commit()
    assert query(tees, f"""SELECT p.posizione, s.larghezza_relativa FROM catalog_print_subjects AS s
        JOIN catalog_product_prints AS p ON p.id = s.print_id
        WHERE p.product_id = {product} AND s.subject = 'animale' ORDER BY p.posizione""") == [("petto", 0.5), ("schiena", 0.1)]


def test_the_reason_a_size_is_not_measured():
    from trovai_pipeline.catalog_prints import graphic_box, why_unmeasured

    capo = {1: [0, 0, 1000, 1000]}
    item = {"riquadro": [100, 100, 300, 300], "foto": 1}
    assert why_unmeasured(item, graphic_box(item["riquadro"]), capo) is None
    assert why_unmeasured(item, None, capo, photo=False) == "la foto non mostra il prodotto: conta solo il testo"
    assert why_unmeasured({"foto": 1}, None, capo) == "Gemini non ha dato il riquadro della grafica"
    assert why_unmeasured({"riquadro": [500, 0, 100, 10]}, None, capo) == \
        "riquadro della grafica dato da Gemini scartato: riquadro con i lati invertiti"
    assert why_unmeasured({"riquadro": [0, 0, 2000, 10]}, None, capo).endswith("riquadro fuori dalla foto")
    assert why_unmeasured({"riquadro": [10, 10, 12, 50]}, None, capo).endswith("piu' piccolo di 4 millesimi della foto")
    assert why_unmeasured({**item, "foto": 3}, [100, 100, 300, 300], capo, photos=2) == "Gemini indica la foto 3, che non c'e'"
    assert why_unmeasured({**item, "foto": 2}, [100, 100, 300, 300], capo, photos=2).startswith(
        "manca il riquadro del capo nella foto 2")


def test_missing_boxes_are_asked_once_only_for_graphics_without_measure(tees):
    from trovai_pipeline.catalog_prints import graphics_without_box, locate_missing_boxes

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        conn.commit()
        todo = graphics_without_box(conn)
        names = {query(tees, f"SELECT source_title FROM catalog_products WHERE id = {pid}")[0][0]: items
                 for pid, items in todo.items()}
        # Boxt: logo senza riquadro. Arte: il logo con il cuore e' una grafica (si misura con lei) e il cuore sulla
        # schiena; manca il capo. Nuptse e' gia' misurato; la foto della Plain non mostra il prodotto.
        assert sorted(names) == ["T-shirt Arte", "T-shirt Boxt"]
        assert [i["id"][0] for i in names["T-shirt Arte"]] == ["s", "s"]
        assert [i["descrizione"] for i in names["T-shirt Boxt"]] == ["logo del marchio (bianco, giallo, rosa)"]
        asked: list[str] = []

        def boxes(prompt: str, images=()) -> str:
            asked.append(prompt)
            listing = json.loads(prompt[prompt.rindex("GRAFICHE:\n") + len("GRAFICHE:\n"):])
            out = []
            for product in listing:
                graphics = product["grafiche"]
                if graphics[0]["id"].startswith("l"):  # Boxt: logo largo 400 su 1000
                    out.append({"id": product["id"], "capo": [{"foto": 1, "riquadro": [0, 0, 1000, 1000]}],
                                "grafiche": [{"id": graphics[0]["id"], "foto": 1, "riquadro": [100, 300, 200, 700]}]})
                else:  # Arte: solo il logo sul petto si vede (200 su 800); il cuore dietro no
                    petto = next(g for g in graphics if g["posizione"] == "petto")
                    out.append({"id": product["id"], "capo": [{"foto": 1, "riquadro": [0, 100, 1000, 900]}],
                                "grafiche": [{"id": petto["id"], "foto": 1, "riquadro": [300, 400, 420, 600]}]})
            return json.dumps(out)

        stats = locate_missing_boxes(conn, boxes, lambda url: (b"foto", "image/jpeg"))
        conn.commit()
        assert stats == {"grafiche_senza_riquadro": 3, "riquadri_trovati": 2, "soggetti_misurati": 0,
                         "chiamate_riquadri": 1}
        assert "cuore ricamato sulla schiena" in asked[0] and "logo del marchio" in asked[0]
        logos = query(tees, """SELECT c.source_title, l.grandezza_misurata, l.larghezza_relativa, l.misura_mancante
            FROM catalog_product_logos AS l JOIN catalog_products AS c ON c.id = l.product_id
            WHERE c.source_title IN ('T-shirt Boxt', 'T-shirt Arte') ORDER BY 1""")
        assert logos == [("T-shirt Arte", "logo standard", 0.25, None), ("T-shirt Boxt", "logo grande", 0.4, None)]
        schiena = query(tees, "SELECT larghezza_relativa, misura_mancante FROM catalog_product_prints "
                              "WHERE posizione = 'schiena'")[0]
        assert schiena[0] is None and schiena[1].endswith("(anche alla seconda domanda)")
        # Gia' chiesto: al prossimo passaggio non si richiede (finche' la grafica non si rilegge).
        assert graphics_without_box(conn) == {}
        assert locate_missing_boxes(conn, boxes, lambda url: (b"foto", "image/jpeg"))["chiamate_riquadri"] == 0


def test_only_main_subjects_and_groups_count(tees):
    # Paesaggio con montagna e capra grandi, un uccellino minuscolo (dettaglio: non e' un soggetto) e uno stormo
    # di gabbiani che vale anche "gabbiano"; la folla vale anche "persona".
    from trovai_pipeline.catalog_prints import load_tree, main_subjects, save_prints, subject_index

    assert main_subjects({"montagna": [100, 100, 900, 900], "uccello": [100, 100, 130, 140]}, [100, 100, 900, 900]) == \
        ["montagna"]
    assert main_subjects({"uccello": [100, 100, 130, 140]}, [100, 100, 900, 900]) == ["uccello"]  # resta il piu' grande
    assert main_subjects({"logo del marchio": [0, 0, 10, 10], "montagna": None}, [0, 0, 900, 900]) == \
        ["logo del marchio", "montagna"]
    with connect_database(tees) as conn:
        tree = load_tree(conn)
        product = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'T-shirt Plain'")[0][0]
        save_prints(conn, product, [
            {"tecnica": "stampata", "del_marchio": False, "posizione": "petto", "descrizione": "paesaggio di montagna",
             "foto": 1, "riquadro": [100, 100, 900, 900],
             "soggetti": [{"nome": "montagna", "riquadro": [100, 100, 900, 900]},
                          {"nome": "capra", "sopra": "animale", "riquadro": [500, 300, 900, 600]},
                          {"nome": "uccello", "riquadro": [120, 700, 150, 740]},
                          {"nome": "stormo", "di": "gabbiano", "riquadro": [100, 100, 400, 500]}]},
            {"tecnica": "stampata", "del_marchio": False, "posizione": "schiena", "descrizione": "una folla a un concerto",
             "foto": 2, "riquadro": [100, 100, 900, 900],
             "soggetti": [{"nome": "folla", "di": "persona", "riquadro": [400, 100, 900, 900]}]},
        ], tree, subject_index(tree), "Basic", garments={1: [0, 100, 1000, 900], 2: [0, 100, 1000, 900]})
        conn.commit()
    rows = query(tees, f"""SELECT p.posizione, s.subject FROM catalog_print_subjects AS s
        JOIN catalog_product_prints AS p ON p.id = s.print_id WHERE p.product_id = {product} AND s.direct""")
    petto = sorted(subject for where, subject in rows if where == "petto")
    assert petto == ["capra", "gabbiano", "montagna", "stormo"]  # l'uccellino e' un dettaglio
    assert sorted(subject for where, subject in rows if where == "schiena") == ["folla", "persona"]
    # Il tipo nuovo va sotto il nodo del gruppo (gabbiano sotto uccello, come lo stormo).
    assert query(tees, "SELECT parent FROM print_subject_vocabulary WHERE key = 'gabbiano'") == [("uccello",)]


def test_the_second_question_also_measures_main_subjects(tees):
    from trovai_pipeline.catalog_prints import graphics_without_box, load_tree, locate_missing_boxes, save_prints, \
        subject_index

    with connect_database(tees) as conn:
        tree = load_tree(conn)
        product = query(tees, "SELECT id FROM catalog_products WHERE source_title = 'T-shirt Plain'")[0][0]
        # La grafica e' misurata, la capra no (Gemini non ha dato il suo riquadro).
        save_prints(conn, product, [
            {"tecnica": "stampata", "del_marchio": False, "posizione": "petto", "descrizione": "montagna con una capra",
             "foto": 1, "riquadro": [100, 100, 900, 900],
             "soggetti": [{"nome": "montagna", "riquadro": [100, 100, 900, 900]}, {"nome": "capra", "sopra": "animale"}]},
        ], tree, subject_index(tree), "Basic", garments={1: [0, 100, 1000, 900]})
        conn.commit()
        todo = graphics_without_box(conn)
        assert todo[product][0]["soggetti_senza_riquadro"] == ["capra"] and todo[product][0]["misurata"]
        conn.execute("INSERT INTO catalog_product_features (product_id, feature, source) VALUES (?, 'con stampa', 'testo')",
                     (product,))
        from trovai_pipeline.eval_checks import prints_report

        lines: list[str] = []
        prints_report(conn, lines.append)
        text = "\n".join(lines)
        assert "capra (non misurato: Gemini non ha dato il riquadro di questo soggetto)" in text
        assert "- T-shirt Plain: soggetto capra (stampa petto), Gemini dice niente; motivo: Gemini non ha dato " \
               "il riquadro di questo soggetto" in text

        def boxes(prompt: str, images=()) -> str:
            assert '"soggetti_senza_riquadro": ["capra"]' in prompt and '"misurata"' not in prompt
            return json.dumps([{"id": str(product), "capo": [{"foto": 1, "riquadro": [0, 100, 1000, 900]}],
                                "grafiche": [{"id": todo[product][0]["id"], "foto": 1, "riquadro": [100, 100, 900, 900],
                                              "soggetti": [{"nome": "capra", "riquadro": [500, 300, 900, 700]}]}]}])

        stats = locate_missing_boxes(conn, boxes, lambda url: (b"foto", "image/jpeg"))
        conn.commit()
        assert stats["soggetti_misurati"] == 1 and stats["chiamate_riquadri"] == 1
        sizes = dict(query(tees, f"""SELECT s.subject, s.larghezza_relativa FROM catalog_print_subjects AS s
            JOIN catalog_product_prints AS p ON p.id = s.print_id WHERE p.product_id = {product}"""))
        assert sizes["capra"] == 0.5 and sizes["animale"] == 0.5 and sizes["montagna"] == 1.0
        assert graphics_without_box(conn) == {}  # gia' misurata: niente seconda domanda


def test_brand_logo_symbols_are_searched_once_per_brand(tees):
    from trovai_pipeline.brand_symbols import brand_key, brand_symbol_notes, find_brand_symbols, symbols_prompt

    assert brand_key("Arte Antwerp") == "arteantwerp" and brand_key("Él-Ñandú") == "elnandu"
    asked: list[str] = []

    def web(prompt: str) -> tuple[str, list[str]]:
        asked.append(prompt)
        brands = json.loads(prompt[prompt.rindex("MARCHE: ") + len("MARCHE: "):])
        out = []
        for brand in brands:
            if brand_key(brand) == "arteantwerp":
                out.append({"marca": brand, "stato": "figura", "fonte": "https://arte.example",
                            "simboli": [{"descrizione": "cuore rosso", "soggetti": [{"nome": "cuore", "sopra": "simbolo"}]}]})
            elif brand_key(brand) == "thenorthface":
                out.append({"marca": brand, "stato": "nessuna figura", "simboli": []})
            elif brand_key(brand) == "tboxt":
                out.append({"marca": brand, "stato": "figura",
                            "simboli": [{"descrizione": "giocatore di polo a cavallo",
                                         "soggetti": [{"nome": "horse"}, {"nome": "persona"}]}]})
            # "Basic": nessuna risposta -> si riprova al prossimo passaggio
        return "```json\n" + json.dumps(out) + "\n```", ["https://fonte.example/pagina"]

    with connect_database(tees) as conn:
        stats = find_brand_symbols(conn, web)
        assert stats["marche_nuove"] == 4 and stats["chiamate_marche"] == 1
        assert (stats["marche_con_figura"], stats["marche_senza_figura"]) == (2, 1)
        assert "swoosh" in symbols_prompt(["X"], "- animale: cavallo")
        rows = {r[0]: r[1:] for r in conn.execute(
            "SELECT brand_key, stato, soggetti, fonti FROM brand_logo_symbols ORDER BY brand_key").fetchall()}
        assert rows["tboxt"][0] == "figura"
        assert {"cavallo", "animale", "essere vivente", "persona"} <= set(rows["tboxt"][1])  # con i nodi sopra
        assert rows["thenorthface"][0] == "nessuna figura" and rows["thenorthface"][1] == []
        assert rows["arteantwerp"][2] == ["https://arte.example", "https://fonte.example/pagina"]
        assert "basic" not in rows
        notes = brand_symbol_notes(conn)
        assert notes["arteantwerp"] == "il logo della marca raffigura: cuore rosso"
        assert notes["thenorthface"].startswith("il logo della marca non raffigura figure")
        # Gia' cercate: al prossimo passaggio solo "Basic"; senza Gemini non si fa niente.
        assert find_brand_symbols(conn, web)["marche_nuove"] == 1
        assert find_brand_symbols(conn, None)["chiamate_marche"] == 0
        # --rileggi-marche: tutte di nuovo.
        assert find_brand_symbols(conn, web, reread=True)["marche_nuove"] == 4


def test_the_brand_logo_goes_to_gemini_and_the_report_flags_disagreements(tees):
    from trovai_pipeline.eval_checks import brand_symbols_report

    with connect_database(tees) as conn:
        from trovai_pipeline.brand_symbols import ensure_brand_symbol_schema

        ensure_brand_symbol_schema(conn)
        conn.execute("INSERT INTO brand_logo_symbols (brand_key, brand, stato, simboli, soggetti) VALUES "
                     "('arteantwerp', 'Arte Antwerp', 'figura', '[{\"descrizione\": \"stella\", \"soggetti\": [\"stella\"]}]', "
                     "'{stella,natura}')")
        conn.commit()
        prompts: list[str] = []
        reply = _reply(tees)

        def generate(prompt: str, images=()) -> str:
            prompts.append(prompt)
            return reply(prompt, images)

        enrich_features_with_gemini(conn, generate, download=lambda url: (b"foto", "image/jpeg"))
        conn.commit()
        assert any('"logo_della_marca": "il logo della marca raffigura: stella"' in p and "LOGO DELLA MARCA" in p
                   for p in prompts)
        lines: list[str] = []
        brand_symbols_report(conn, lines.append)
    text = "\n".join(lines)
    assert "Arte Antwerp: figura -> stella (stella)" in text
    # Il logo dell'Arte letto in foto e' un cuore: sul web e' una stella -> da controllare.
    assert "DA CONTROLLARE: T-shirt Arte: logo letto con cuore, ma sul web il logo di Arte Antwerp raffigura natura, stella" in text


def test_brand_search_stops_at_once_when_the_quota_is_over(tees, capsys):
    from trovai_pipeline.brand_symbols import find_brand_symbols, quota_detail

    calls: list[str] = []

    def over(prompt: str):
        calls.append(prompt)
        raise RuntimeError("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'details': [{'violations': [{"
                           "'quotaMetric': 'generativelanguage.googleapis.com/search_grounding_request_count', "
                           "'quotaId': 'SearchGroundingRequestsPerDay', 'quotaValue': '0'}]}]}}")

    with connect_database(tees) as conn:
        import trovai_pipeline.brand_symbols as module

        module_size = module.BRANDS_PER_CALL
        module.BRANDS_PER_CALL = 1  # 4 marche, 4 gruppi: dopo il primo 429 non si prova piu'
        try:
            stats = find_brand_symbols(conn, over)
        finally:
            module.BRANDS_PER_CALL = module_size
    assert len(calls) == 1 and stats["marche_rimandate"] == 4 and stats["chiamate_marche"] == 0
    out = capsys.readouterr().out
    assert "NON disponibile ora" in out and "SearchGroundingRequestsPerDay" in out and "limite 0" in out
    assert quota_detail(RuntimeError("429 boom\n  dettagli")) == "messaggio di Google: 429 boom dettagli"


def test_without_google_search_the_brands_are_read_without_web_and_redone_later(tees):
    from trovai_pipeline.brand_symbols import OFFLINE, find_brand_symbols
    from trovai_pipeline.eval_checks import brand_symbols_report

    def no_search(prompt: str) -> tuple[str, list[str]]:
        raise RuntimeError("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota'}}")

    offline_prompts: list[str] = []

    def offline(prompt: str) -> str:
        offline_prompts.append(prompt)
        brands = json.loads(prompt[prompt.rindex("MARCHE: ") + len("MARCHE: "):])
        return json.dumps([{"marca": b, "stato": "nessuna figura" if "north" in b.lower() else "sconosciuto"} for b in brands])

    with connect_database(tees) as conn:
        stats = find_brand_symbols(conn, no_search, offline=offline)
        assert stats["marche_senza_ricerca"] == 4 and stats["marche_rimandate"] == 0
        assert "SENZA cercare sul web" in offline_prompts[0] and "SOLO per marche che conosci bene" in offline_prompts[0]
        assert {r[0] for r in conn.execute("SELECT origin FROM brand_logo_symbols").fetchall()} == {OFFLINE}
        lines: list[str] = []
        brand_symbols_report(conn, lines.append)
        assert "4 lette senza ricerca" in "\n".join(lines) and "[senza ricerca]" in "\n".join(lines)
        # Senza ricerca di nuovo: le marche gia' lette non si richiedono senza web.
        offline_prompts.clear()
        assert find_brand_symbols(conn, no_search, offline=offline)["marche_senza_ricerca"] == 0 and not offline_prompts

        # Ricerca attiva: si rifanno con il web.
        def web(prompt: str) -> tuple[str, list[str]]:
            brands = json.loads(prompt[prompt.rindex("MARCHE: ") + len("MARCHE: "):])
            return json.dumps([{"marca": b, "stato": "nessuna figura"} for b in brands]), ["https://x.example"]

        find_brand_symbols(conn, web, offline=offline)
        assert {r[0] for r in conn.execute("SELECT origin FROM brand_logo_symbols").fetchall()} == {"gemini"}


def test_micro_logos_have_a_box_and_small_overflows_are_brought_inside():
    from trovai_pipeline.catalog_prints import graphic_box, relative_width

    # Un micro logo largo 8 millesimi della foto e' vero: si misura (logo piccolo).
    assert graphic_box([500, 500, 508, 508]) == [500, 500, 508, 508]
    assert relative_width({"foto": 1}, graphic_box([500, 500, 508, 508]), {1: [0, 100, 1000, 900]}) == 0.01
    # Sfora il bordo di poco: si riporta dentro; di molto: scartato.
    assert graphic_box([-3, 10, 1004, 200]) == [0, 10, 1000, 200]
    assert graphic_box([-30, 10, 500, 200]) is None
    assert graphic_box([10, 10, 12, 200]) is None


def test_brand_symbols_written_by_hand_are_never_overwritten(tees):
    from trovai_pipeline.brand_symbols import drop_manual, find_brand_symbols, set_manual
    from trovai_pipeline.eval_checks import brand_symbols_report

    with connect_database(tees) as conn:
        assert set_manual(conn, "Arte Antwerp", "volto") == "Arte Antwerp: figura -> volto [a mano]"
        assert set_manual(conn, "The North Face", "nessuna") == "The North Face: nessuna figura [a mano]"
        with pytest.raises(ValueError):
            set_manual(conn, "T-Boxt", " , ")
        row = conn.execute("SELECT stato, soggetti, origin FROM brand_logo_symbols WHERE brand_key = 'arteantwerp'").fetchone()
        assert row[0] == "figura" and {"volto", "persona", "essere vivente"} <= set(row[1]) and row[2] == "manuale"

        def web(prompt: str) -> tuple[str, list[str]]:
            brands = json.loads(prompt[prompt.rindex("MARCHE: ") + len("MARCHE: "):])
            return json.dumps([{"marca": b, "stato": "sconosciuto"} for b in brands]), []

        # Le marche a mano non si cercano e --rileggi-marche non le tocca.
        assert find_brand_symbols(conn, web)["marche_nuove"] == 2
        find_brand_symbols(conn, web, reread=True)
        assert conn.execute("SELECT stato, origin FROM brand_logo_symbols WHERE brand_key = 'arteantwerp'").fetchone() == \
            ("figura", "manuale")
        lines: list[str] = []
        brand_symbols_report(conn, lines.append)
        assert "Arte Antwerp: figura -> volto (volto) [a mano]" in "\n".join(lines)
        # Tolta: torna da cercare.
        assert drop_manual(conn, "arte antwerp") and not drop_manual(conn, "arte antwerp")
        assert find_brand_symbols(conn, web)["marche_nuove"] == 1
