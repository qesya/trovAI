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
        enrich_catalog_images(conn, FakeGemini(profile(sottocategoria="t-shirt", colori_secondari=[], sfumatura="medio",
                                                       confidenza_sfumatura=95)).clients(), embeddings=False)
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


# --- Triage dell'analisi profonda (passo 2.2) ----------------------------------------------

@pytest.fixture
def manga_heart(monkeypatch):
    """Il cuore sulla schiena di Arte e' un'illustrazione, non una sagoma: va ad Astra."""
    reply = json.loads(json.dumps(REPLIES["T-shirt Arte"]))
    heart = next(g for g in reply["stampe"] if g["posizione"] == "schiena")
    heart.update(resa="illustrata", piu_elementi=False, confidenza_colori=95, personaggio=False, logo_modificato=False)
    monkeypatch.setitem(REPLIES, "T-shirt Arte", reply)


def test_triage_decides_from_facts_which_products_go_to_deep_analysis(tees, manga_heart, monkeypatch):
    from trovai_pipeline.deep_analysis import deep_analysis_report, decide_deep_analysis, DeepRule

    replies = json.loads(json.dumps(REPLIES))
    # Piumino: una scritta (non del marchio) con lettere poco leggibili; un personaggio sul fianco.
    replies["Piumino Nuptse"]["stampe"].append({
        "tecnica": "stampata", "del_marchio": False, "posizione": "manica", "grandezza": "piccola", "tipo": "scritta",
        "testo": "NEVER STOP", "descrizione": "scritta in gotico", "soggetti": [], "colori": ["bianco"],
        "scritta_difficile": ["carattere decorativo", "inventato"], "personaggio": False, "riquadro": [500, 100, 560, 300]})
    monkeypatch.setitem(REPLIES, "Piumino Nuptse", replies["Piumino Nuptse"])
    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        conn.commit()
    decided = dict((title, (serve, motivi, stato)) for title, serve, motivi, stato in query(tees, """
        SELECT c.source_title, d.serve, d.motivi, d.stato FROM catalog_deep_analysis d
        JOIN catalog_products c ON c.id = d.product_id"""))
    # Arte: il cuore ricamato sulla schiena e' un disegno con soggetti (non il logo) -> modello forte.
    assert decided["T-shirt Arte"] == (True, ["illustrazione, non una sagoma semplice"], "da_fare")
    # Boxt: il nome del marchio, grande e in tre colori: quanti sono i colori non conta. Plain: niente grafiche.
    assert decided["T-shirt Boxt"] == (False, [], "non_serve")
    assert decided["T-shirt Plain"] == (False, [], "non_serve")
    # Piumino: scritta difficile; il segnale fuori lista ("inventato") si scarta.
    assert decided["Piumino Nuptse"][:2] == (True, ["scritta difficile"])
    assert query(tees, "SELECT segnali_scritta FROM catalog_product_prints WHERE testo = 'NEVER STOP'") == [
        (["carattere decorativo"],)]
    report = query(tees, "SELECT 1")  # connessione ancora valida
    with connect_database(tees) as conn:
        text = deep_analysis_report(conn)
        assert "2 prodotti su 4 (50%)" in text and "illustrazione, non una sagoma semplice: 1" in text
        # Gia' analizzato: resta "fatta" finche' serve. Spegnendo i disegni dal .env, Arte non serve piu'.
        conn.execute("UPDATE catalog_deep_analysis SET stato = 'fatta'")
        decide_deep_analysis(conn, DeepRule(drawings=False))
        conn.commit()
    after = dict(query(tees, """SELECT c.source_title, d.stato || ' ' || d.regola FROM catalog_deep_analysis d
        JOIN catalog_products c ON c.id = d.product_id"""))
    assert after["T-shirt Arte"] == "non_serve v7 disegni=no personaggi=si scritte=si loghi=si colori=no confidenza=85"
    assert after["Piumino Nuptse"].startswith("fatta ")
    assert report == [(1,)]


def test_triage_rule_reasons():
    from trovai_pipeline.deep_analysis import DeepRule, deep_rule, reasons_for

    rule = DeepRule()
    flat = {"resa": "piatta", "piu_elementi": False, "confidenza_colori": 85, "colore_controllo": "confermato",
            "personaggio": False, "logo_modificato": False}
    illustrated, elements = "illustrazione, non una sagoma semplice", "piu' elementi diversi o una scena"
    unsure = "colore della grafica non sicuro"

    # Le tre stelle uguali della camicia Laneus: sagoma semplice. Grandezza e numero di colori non contano.
    star = {**flat, "soggetti": ["stella"], "colori": ["blu"], "larghezza_relativa": 0.049}
    for same in ({}, {"larghezza_relativa": 0.9}, {"colori": ["blu", "rosso", "verde", "giallo", "nero"]},
                 {"soggetti": ["cavallo"]}):  # anche un cavallo, se e' solo una sagoma piatta
        assert reasons_for({**star, **same}, rule) == [], same
    # Un soggetto solo puo' essere complesso per com'e' disegnato: cavallo manga tutto nero, anche piccolo.
    assert reasons_for({**star, "soggetti": ["cavallo"], "colori": ["nero"], "resa": "illustrata"}, rule) == [illustrated]
    # Piccolo cavallo manga che beve da un fiume con i dinosauri.
    scene = {**star, "soggetti": ["cavallo", "dinosauro", "fiume"], "resa": "illustrata", "piu_elementi": True}
    assert reasons_for(scene, rule) == [illustrated, elements]
    assert reasons_for({**star, "soggetti": ["cuore", "stella"]}, rule) == [elements]
    assert reasons_for({**star, "personaggio": True}, rule) == ["personaggio o opera riconoscibile"]
    # Non si sa ancora com'e' disegnato: nel dubbio Astra.
    assert reasons_for({**star, "resa": None}, rule) == ["disegno di cui non si sa ancora se e' semplice"]

    # Scritta semplice con tanti colori: Gemini. Difficile da leggere o piena di disegni: Astra.
    text = {**flat, "soggetti": [], "testo": "HELLO", "colori": ["rosso", "blu", "verde"], "segnali_scritta": []}
    assert reasons_for(text, rule) == []
    assert reasons_for({**text, "segnali_scritta": ["lettere incerte"]}, rule) == ["scritta difficile"]
    assert reasons_for({**text, "resa": "illustrata"}, rule) == [illustrated]

    # Il logo originale resta a Gemini, anche se e' famoso o disegnato (albero Timberland, felino Puma).
    small = {**flat, "del_marchio": True, "soggetti": ["albero"], "personaggio": True, "colori": ["marrone"],
             "larghezza_relativa": 0.07, "resa": "illustrata", "loghi_grandi": 4}
    assert reasons_for(small, rule) == []
    assert reasons_for({**small, "testo": "ARTE", "segnali_scritta": ["curva o deformata"]}, rule) == []
    # Il coccodrillo Lacoste in stile giapponese: diverso dall'originale, va anche se piccolo.
    assert reasons_for({**small, "logo_modificato": True}, rule) == ["logo diverso dall'originale"]
    assert reasons_for({**small, "logo_modificato": True}, DeepRule(logos=False)) == []
    # Grande: la scritta Emporio Armani resta a Gemini, uno zaino Sprayground no.
    armani = {**flat, "del_marchio": True, "soggetti": [], "testo": "EMPORIO ARMANI", "larghezza_relativa": 0.6,
              "colori": ["bianco", "nero", "rosso"], "loghi_grandi": 1}
    assert reasons_for(armani, rule) == []
    assert reasons_for({**armani, "resa": "illustrata"}, rule) == [illustrated]
    assert reasons_for({**armani, "loghi_grandi": 4}, rule) == ["piu' loghi grandi sullo stesso capo"]
    assert reasons_for({**armani, "logo_modificato": True}, rule) == [
        "logo grande diverso dall'originale, o Gemini non e' sicuro"]

    # Sagoma piatta: "piu' elementi" non basta (Gemini lo dice anche di tre stelle uguali), contano i soggetti salvati.
    assert reasons_for({**star, "piu_elementi": True}, rule) == []
    assert reasons_for({**armani, "piu_elementi": True}, rule) == []

    # Colore non sicuro: da solo non manda ad Astra (decisione del 25/12), salvo IA_PROFONDA_COLORI=si.
    with_colors = DeepRule(colors=True)
    for graphic in (star, text, small, armani):
        for doubt in ({"colore_controllo": "incerto"}, {"colori_dubbi": ["blu: detto da Gemini, non visto nei pixel"]},
                      {"confidenza_colori": 84}, {"colori": []}):
            assert reasons_for({**graphic, **doubt}, with_colors) == [unsure], (graphic, doubt)
            assert reasons_for({**graphic, **doubt}, rule) == []
            assert reasons_for({**graphic, **doubt, "secondo_sguardo": "sicuro"}, with_colors) == []
    assert reasons_for({**star, "confidenza_colori": 90}, DeepRule(colors=True, min_confidence=95)) == [unsure]
    # Non ancora controllato non vuol dire incerto.
    assert reasons_for({**small, "colore_controllo": None, "confidenza_colori": None}, with_colors) == []
    assert deep_rule({"IA_PROFONDA_DISEGNI": "no", "IA_PROFONDA_SCRITTE": "si"}) == DeepRule(drawings=False)
    assert deep_rule({}) == DeepRule() and deep_rule({"IA_PROFONDA_COLORI": "si"}) == DeepRule(colors=True)
    assert deep_rule({"IA_PROFONDA_CONFIDENZA": "90"}).min_confidence == 90
    assert deep_rule({"IA_PROFONDA_CONFIDENZA": "tanta"}).min_confidence == deep_rule({}).min_confidence == 85


def test_triage_works_on_graphics_read_before_the_facts_existed(tees, manga_heart):
    """Catalogo letto prima del passo 2.2: la regola dei disegni vale gia', i fatti nuovi sono vuoti."""
    from trovai_pipeline.deep_analysis import decide_deep_analysis

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        conn.execute("ALTER TABLE catalog_product_prints DROP COLUMN personaggio, DROP COLUMN segnali_scritta, "
                     "DROP COLUMN logo_modificato, "
                     "DROP COLUMN resa, DROP COLUMN piu_elementi, DROP COLUMN confidenza_colori, DROP COLUMN colori_dubbi")
        conn.execute("ALTER TABLE catalog_product_logos DROP COLUMN logo_modificato, DROP COLUMN resa, "
                     "DROP COLUMN piu_elementi, DROP COLUMN confidenza_colori, DROP COLUMN colori_dubbi")
        conn.execute("DROP TABLE catalog_deep_analysis")
        conn.commit()
        assert decide_deep_analysis(conn) == {"prodotti": 4, "servono": 1}  # Arte: disegno, nel dubbio
        conn.commit()


def test_deep_analysis_list_says_which_products_and_why(tees, manga_heart):
    """Elenco dei prodotti per Astra: chi, perche', e quelli su cui la regola non puo' decidere."""
    from trovai_pipeline.deep_analysis import (
        ASTRA, DOUBT, LOGO, DeepRule, decide_deep_analysis, html_page, product_rows, terminal_list,
    )

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        conn.execute("UPDATE catalog_products SET source_title = 'T-shirt <b>Arte</b>' WHERE source_title = 'T-shirt Arte'")
        # Ha il tag "con logo" ma nessuna grafica salvata: la regola non lo vedrebbe mai.
        conn.execute("DELETE FROM catalog_product_logos WHERE product_id = "
                     "(SELECT id FROM catalog_products WHERE source_title = 'Piumino Nuptse')")
        # Boxt: la grande scritta e' semplice, resta a Gemini con i suoi tre colori.
        conn.execute("UPDATE catalog_product_logos SET logo_modificato = FALSE, resa = 'piatta', piu_elementi = FALSE, "
                     "confidenza_colori = 92, colori_dubbi = '{}' WHERE product_id = "
                     "(SELECT id FROM catalog_products WHERE source_title = 'T-shirt Boxt')")
        decide_deep_analysis(conn, DeepRule())
        conn.commit()
        rows = {r.title: r for r in product_rows(conn, DeepRule())}
        saved = {r[0] for r in conn.execute("SELECT product_id FROM catalog_deep_analysis WHERE serve").fetchall()}
    arte = rows["T-shirt <b>Arte</b>"]
    assert arte.group == ASTRA and rows["T-shirt Boxt"].group == LOGO
    assert rows["T-shirt Boxt"].logos[0]["perche_no"] == "e' il logo originale del marchio, colori sicuri"
    # Lo stesso giudizio salvato nella tabella.
    assert {r.product_id for r in rows.values() if r.group == ASTRA} == saved
    reasons = {g["posizione"]: (g["motivi"], g["perche_no"]) for g in arte.graphics}
    assert reasons["schiena"] == (["illustrazione, non una sagoma semplice"], "")
    assert reasons["petto"][0] == [] and "logo del marchio" in reasons["petto"][1]
    # Foto non utile: non si puo' sapere se c'e' una grafica, si segnala invece di perderlo.
    assert rows["T-shirt Plain"].group == DOUBT and "non utile" in rows["T-shirt Plain"].notes[0]
    assert rows["Piumino Nuptse"].group == DOUBT and "con logo" in rows["Piumino Nuptse"].notes[-1]
    text = terminal_list(list(rows.values()), DeepRule())
    assert "VANNO AD ASTRA: 1 prodotti su 4 (25%)" in text and "--leggi-fatti" in text
    assert "[colori: rosso; illustrazione; un elemento; confidenza colori 95]" in text  # le risposte accanto al prodotto
    page = html_page(list(rows.values()), DeepRule())
    assert "i pixel confermano i colori" in page
    assert "1 prodotti su 4 vanno ad Astra" in page and "https://x.example/a1.jpg" in page
    assert "<b>Arte" not in page and "&lt;b&gt;Arte" in page  # testi del negozio mai come HTML


def test_unsure_garment_color_goes_to_deep_analysis(tees):
    """Il colore del capo letto male vale per ogni prodotto, anche senza grafiche."""
    from trovai_pipeline.deep_analysis import ASTRA, DeepRule, decide_deep_analysis, product_rows

    def groups(rule):
        decide_deep_analysis(conn, rule)
        saved = dict(conn.execute("SELECT product_id, motivi FROM catalog_deep_analysis").fetchall())
        row = next(r for r in product_rows(conn, rule) if r.product_id == boxt)
        assert (row.group == ASTRA) == bool(saved[boxt])
        return saved[boxt], row.garment_color

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        boxt = conn.execute("SELECT id FROM catalog_products WHERE source_title = 'T-shirt Boxt'").fetchone()[0]
        assert groups(DeepRule(colors=True)) == ([], "")  # colore e tonalita' letti con sicurezza
        # Una vista finta al posto di quella vera: qui conta solo la regola sulle letture del colore.
        conn.execute("ALTER VIEW catalog_search_enriched RENAME TO vista_vera")
        for color, confidence, resolution, tone, level, why in (
                ("nero", 85, "feed_conservato", 85, "buona", ""), ("nero", 84, "feed_conservato", 95, "buona", "colore: confidenza 84 su 100"),
                ("nero", 95, "feed_conservato", 84, "buona", "tonalita': confidenza 84 su 100"),
                ("nero", 95, "feed_conservato", None, "alta", ""),  # letta prima che ci fosse il numero
                ("nero", 95, "feed_conservato", 0, "media", "tonalita' non letta con sicurezza"),
                ("nero", 95, "feed_conservato", None, "buona", "tonalita' non letta con sicurezza"),
                (None, None, "feed_conservato", None, None, "Gemini non ha letto il colore dalla foto"),
                ("nero", 95, "conflitto_colori_lontani", 95, None, "negozio e foto dicono colori lontani")):
            conn.execute("DROP TABLE IF EXISTS catalog_search_enriched")
            conn.execute("CREATE TABLE catalog_search_enriched AS SELECT 1 AS id, ?::bigint AS product_id, 'x' AS title, "
                         "'' AS image_link, NULL::text AS visual_pattern, 'x' AS visual_description, 'm' AS vision_model, "
                         "?::text AS visual_primary_color, ?::int AS visual_confidence, ?::text AS color_resolution, "
                         "jsonb_build_object('confidenza_sfumatura', ?::int) AS visual_tags_json, ?::text AS shade_confidence, "
                         "'{nero}'::text[] AS principal_colors, 'nero' AS color, 'scuro' AS shade",
                         (boxt, color, confidence, resolution, tone, level))
            assert groups(DeepRule(colors=True)) == (["colore o tonalita' del capo non sicuri"] if why else [], why)
        assert groups(DeepRule())[0] == [] and groups(DeepRule())[1]  # di solito: segnato incerto, niente Astra
        conn.rollback()


def test_second_look_confirms_or_leaves_the_color_unsure(tees):
    """Gemini riguarda solo i colori incerti dei prodotti semplici, senza sapere cosa aveva detto prima."""
    from trovai_pipeline.color_second_look import second_look
    from trovai_pipeline.deep_analysis import ASTRA, DeepRule, decide_deep_analysis, product_rows, terminal_list

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        ids = dict(conn.execute("SELECT source_title, id FROM catalog_products").fetchall())
        simple = ("resa = 'piatta', piu_elementi = FALSE, logo_modificato = FALSE, confidenza_colori = 80, "
                  "riquadro = '{400,400,600,600}'")
        conn.execute(f"UPDATE catalog_product_prints SET {simple}, personaggio = FALSE")
        conn.execute(f"UPDATE catalog_product_logos SET {simple}, colori = '{{bianco}}'")
        conn.execute("UPDATE catalog_product_logos SET logo_modificato = TRUE WHERE product_id = ?", (ids["T-shirt Boxt"],))
        # Il capo di Plain ha una tonalita' poco sicura.
        conn.execute("""UPDATE catalog_image_ai_assets SET visual_tags_json = jsonb_set(visual_tags_json, '{confidenza_sfumatura}', '70')
            WHERE id IN (SELECT e.asset_id FROM offer_visual_enrichments e JOIN catalog_search s ON s.id = e.offer_id
                         WHERE s.product_id = ?)""", (ids["T-shirt Plain"],))
        conn.commit()
        colors = "SELECT id, colori, colore_controllo FROM catalog_product_logos ORDER BY id"
        before = conn.execute(colors).fetchall()
        garment, shade = conn.execute("SELECT principal_colors, shade FROM catalog_search_enriched WHERE product_id = ?",
                                      (ids["T-shirt Plain"],)).fetchone()
        asked = []

        def generate(prompt, images):
            asked.append(prompt)
            items = json.loads(prompt[prompt.rindex("\n[") + 1:])
            assert len(items) == len(images) and "80" not in json.dumps(items) and "bianco" not in json.dumps(items)
            out = [{"id": 99, "colori": ["nero"], "tonalita": "scuro", "confidenza": 100}]  # id inventato
            for item in items:
                if item["guarda"] == "capo":
                    out.append({"id": item["id"], "colori": garment[:1], "tonalita": shade, "confidenza": 90})
                else:  # due letture diverse per Arte (rosso), uguali per il Piumino (bianco)
                    out.append({"id": item["id"], "colori": ["bianco"], "tonalita": "chiaro", "confidenza": 95})
            return json.dumps(out)

        photo = lambda url: (_logo_photo(), "image/png")  # noqa: E731
        rule = DeepRule()
        stats = second_look(conn, generate, photo, rule)
        # Arte 2 grafiche, Piumino 1 logo, Plain il capo. Boxt va gia' ad Astra: non si riguarda.
        assert stats == {"colori_riguardati": 4, "colori_ora_sicuri": 2, "chiamate_secondo_sguardo": 1,
                         "errori_secondo_sguardo": 0}
        assert second_look(conn, lambda *a: 1 / 0, photo, rule)["chiamate_secondo_sguardo"] == 0  # una volta sola
        assert conn.execute(colors).fetchall() == before  # i colori del sito non cambiano
        decide_deep_analysis(conn, rule)
        rows = {r.title: r for r in product_rows(conn, rule)}
        assert [t for t, row in rows.items() if row.group == ASTRA] == ["T-shirt Boxt"]
        assert rows["T-shirt Plain"].garment_color == ""  # tonalita' confermata
        text = terminal_list(list(rows.values()), rule)
        assert "COLORI ANCORA INCERTI, restano a Gemini (1)" in text and "secondo sguardo: ancora incerto" in text
        # La prima lettura cambia: il secondo sguardo vecchio non vale piu'.
        conn.execute("UPDATE catalog_product_logos SET colori = '{verde}' WHERE product_id = ?", (ids["Piumino Nuptse"],))
        assert second_look(conn, lambda *a: "[]", photo, rule)["chiamate_secondo_sguardo"] == 3  # senza risposta: si richiede subito


def test_every_graphic_color_is_compared_with_the_pixels():
    from trovai_pipeline.catalog_prints import doubtful_colors

    three = {"bianco": 0.5, "rosso": 0.3, "verde": 0.2}
    assert doubtful_colors(["bianco", "rosso", "verde"], three, "nero") == []
    # Il principale e' giusto ma il blu in realta' e' verde: si vede nei due sensi.
    assert doubtful_colors(["bianco", "rosso", "blu"], three, "nero") == [
        "blu: detto da Gemini, non visto nei pixel", "verde: visto nei pixel, non detto da Gemini"]
    # Un colore poco presente detto da Gemini va bene; uno sotto il 15% che non ha detto non conta.
    assert doubtful_colors(["bianco", "rosso"], {"bianco": 0.95, "rosso": 0.05}, "nero") == []
    assert doubtful_colors(["bianco"], {"bianco": 0.9, "rosso": 0.1}, "nero") == []
    # Colori simili (bianco in ombra) e colore del tessuto attorno: nessun dubbio.
    assert doubtful_colors(["bianco", "nero"], {"grigio": 1.0}, "nero") == []


def test_graphic_color_check_never_changes_what_the_site_reads(tees):
    from trovai_pipeline.catalog_prints import check_graphic_colors

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        for table in ("catalog_product_prints", "catalog_product_logos"):
            conn.execute(f"UPDATE {table} SET riquadro = '{{400,400,600,600}}', colori = '{{rosso,blu}}'")
        site = "SELECT id, colori, colore_controllo, colori_pixel FROM catalog_product_logos ORDER BY id"
        before = conn.execute(site).fetchall()
        photo = lambda url: (_logo_photo((200, 20, 30)), "image/png")  # noqa: E731
        stats = check_graphic_colors(conn, photo)
        assert stats["grafiche_controllate"] == stats["colori_grafiche_dubbi"] == 4  # 2 grafiche e 2 loghi da soli
        assert conn.execute(site).fetchall() == before
        for table in ("catalog_product_prints", "catalog_product_logos"):
            assert conn.execute(f"SELECT DISTINCT colori_dubbi FROM {table} WHERE colori_dubbi IS NOT NULL").fetchall() == [
                (["blu: detto da Gemini, non visto nei pixel"],)]
        assert check_graphic_colors(conn, lambda url: 1 / 0)["grafiche_controllate"] == 0  # gia' controllate


def test_shop_only_tags_are_not_doubts_and_unread_graphics_go_to_deep_analysis(tees):
    from trovai_pipeline.deep_analysis import ASTRA, NOTHING, DeepRule, decide_deep_analysis, product_rows

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        ids = dict(conn.execute("SELECT source_title, id FROM catalog_products").fetchall())
        jacket, plain, boxt = ids["Piumino Nuptse"], ids["T-shirt Plain"], ids["T-shirt Boxt"]
        # Piumino: il logo lo scrive solo il negozio, nella foto non c'e' -> non e' un dubbio.
        conn.execute("DELETE FROM catalog_product_logos WHERE product_id = ?", (jacket,))
        conn.execute("DELETE FROM catalog_product_features WHERE product_id IN (?, ?) AND feature <> 'cappuccio'", (jacket, plain))
        conn.execute("INSERT INTO catalog_product_features (product_id, feature, source, confidence) VALUES "
                     "(?, 'con logo', 'gemini', 'dal testo'), (?, 'con logo', 'testo', 'alta'), "
                     "(?, 'con applicazioni', 'gemini', 'alta')", (jacket, jacket, plain))
        # Boxt: il nome della marca ridisegnato, senza soggetti: sta solo tra i loghi.
        conn.execute("UPDATE catalog_product_logos SET logo_modificato = TRUE, colori = '{nero}' WHERE product_id = ?", (boxt,))
        decide_deep_analysis(conn, DeepRule())
        rows = {r.product_id: r for r in product_rows(conn, DeepRule())}
        saved = dict(conn.execute("SELECT product_id, motivi FROM catalog_deep_analysis WHERE serve").fetchall())
        conn.rollback()
    assert rows[jacket].group == NOTHING and rows[jacket].notes == []
    # Plain: Gemini vede un'applicazione ma giudica la foto non utile.
    assert rows[plain].group == ASTRA and saved[plain] == ["Gemini vede una grafica ma non riesce a leggerla"]
    assert rows[boxt].group == ASTRA and saved[boxt] == [
        "logo grande diverso dall'originale, o Gemini non e' sicuro"]
    assert {pid for pid, r in rows.items() if r.group == ASTRA} == set(saved)


def test_missing_facts_are_read_without_touching_the_other_tags(tees):
    from trovai_pipeline.deep_analysis import decide_deep_analysis, read_missing_facts

    with connect_database(tees) as conn:
        enrich_features_with_gemini(conn, _reply(tees), download=lambda url: (b"foto", "image/jpeg"))
        conn.commit()
        columns = "id, posizione, tecnica, del_marchio, testo, descrizione, colori"
        before = conn.execute(f"SELECT {columns} FROM catalog_product_prints ORDER BY id").fetchall()
        features = conn.execute("SELECT product_id, feature FROM catalog_product_features ORDER BY 1, 2").fetchall()
        asked = []

        def generate(prompt, images):
            asked.append((prompt, len(images)))
            data = json.loads(prompt[prompt.rindex("\n[") + 1:])
            out = []
            for item in data:
                assert item["marca"]
                answers = []
                for graphic in item["grafiche"]:
                    if graphic.get("posizione") == "schiena":
                        answers.append({"id": graphic["id"]})          # senza risposta: resta da chiedere
                    else:
                        answers.append({"id": graphic["id"], "personaggio": True, "logo_modificato": True,
                                        "resa": "piatta", "piu_elementi": False, "confidenza_colori": 95,
                                        "scritta_difficile": ["curva o deformata", "inventato"]})
                answers.append({"id": "g999999", "personaggio": True, "logo_modificato": True})  # id inventato
                out.append({"id": item["id"], "grafiche": answers})
            return json.dumps(out)

        stats = read_missing_facts(conn, generate, lambda url: (b"foto", "image/jpeg"))
        assert stats == {"grafiche_senza_fatti": 4, "grafiche_lette": 3, "chiamate": 1, "errori": 0}
        assert all(f"- {fact}:" in asked[0][0] for fact in ("logo_modificato", "resa", "piu_elementi", "confidenza_colori"))
        assert '"colori": ["rosso"]' in asked[0][0]  # confidenza_colori giudica i colori gia' scritti
        # I due loghi senza disegno (Boxt e Piumino) hanno il fatto nella loro tabella.
        assert conn.execute("SELECT count(*) FROM catalog_product_logos WHERE print_id IS NULL AND logo_modificato").fetchone()[0] == 2
        assert conn.execute("SELECT personaggio, segnali_scritta FROM catalog_product_prints ORDER BY id").fetchall() == [
            (True, ["curva o deformata"]), (None, [])]
        assert conn.execute(f"SELECT {columns} FROM catalog_product_prints ORDER BY id").fetchall() == before
        assert conn.execute("SELECT product_id, feature FROM catalog_product_features ORDER BY 1, 2").fetchall() == features
        decide_deep_analysis(conn)
        assert sorted(r[0] for r in conn.execute("SELECT motivi FROM catalog_deep_analysis WHERE serve").fetchall()) == [
            ["disegno di cui non si sa ancora se e' semplice", "logo diverso dall'originale"],
            ["logo diverso dall'originale"],
            ["logo grande diverso dall'originale, o Gemini non e' sicuro"]]

        def broken(prompt, images):
            raise RuntimeError("503 UNAVAILABLE")

        # Gemini non risponde: niente si perde, la grafica mancante si richiede la prossima volta.
        assert read_missing_facts(conn, broken, lambda url: (b"foto", "image/jpeg"))["errori"] == 1
        assert conn.execute("SELECT count(*) FROM catalog_product_prints WHERE personaggio IS NULL").fetchone()[0] == 1
