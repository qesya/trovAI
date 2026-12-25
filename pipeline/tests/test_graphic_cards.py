"""Scheda completa delle grafiche anche per i capi semplici (Fase 2.3b)."""

from __future__ import annotations

import json

import pytest

from test_garment_details import card_answer, items_of, shop  # noqa: F401  (fixture)
from test_graphics import _logo_photo
from trovai_pipeline.database import connect_database
from trovai_pipeline.graphic_cards import (
    card_lines,
    comparable_text,
    graphics_to_read,
    part_from_box,
    precise_position,
    read_cards,
    vocabulary,
)

POSITIONS = {f"{p} {s}": p for p, sides in (("petto", ("sinistro", "destro", "centrale")), ("manica", ("sinistra", "destra")),
                                            ("gamba", ("sinistra", "destra"))) for s in sides}
SITE = """SELECT p.id, p.posizione, p.tecnica, p.colori, p.testo, p.descrizione, p.grandezza, p.stile,
                 (SELECT array_agg(s.subject ORDER BY s.subject) FROM catalog_print_subjects s WHERE s.print_id = p.id)
          FROM catalog_product_prints p ORDER BY p.id"""


def photo(url):
    return _logo_photo(), "image/png"


@pytest.fixture
def heart(shop):  # noqa: F811
    """Felpa con un cuore e una scritta, a destra nell'immagine; camicia con il solo logo."""
    with connect_database(shop) as conn:
        ids = dict(conn.execute("SELECT source_title, id FROM catalog_products").fetchall())
        felpa = next(v for k, v in ids.items() if "Uno" in k)
        camicia = next(v for k, v in ids.items() if "Due" in k)
        conn.execute("DELETE FROM catalog_product_prints")
        conn.execute("DELETE FROM catalog_product_logos")
        print_id = conn.execute("""
            INSERT INTO catalog_product_prints (product_id, posizione, tecnica, descrizione, testo, colori, riquadro)
            VALUES (?, 'petto', 'stampata', 'cuore con scritta', 'Forza Napoli!', '{rosso,bianco}', '{300,600,400,750}') RETURNING id
        """, (felpa,)).fetchone()[0]
        conn.execute("INSERT INTO catalog_print_subjects (print_id, subject, direct) VALUES (?, 'cuore', TRUE)", (print_id,))
        conn.execute("""INSERT INTO catalog_product_logos (product_id, posizione, tecnica, colori, riquadro)
                        VALUES (?, 'manica', 'ricamata', '{nero}', '{300,100,360,160}')""", (camicia,))
        conn.commit()
    return shop


def test_left_and_right_are_of_the_wearer():
    def place(position, facing, part, group="magliette e maglioni", measured=None):
        return precise_position(position, group, facing, part, measured, POSITIONS)

    assert place("petto", "davanti", "destra") == "petto sinistro"  # a destra nell'immagine = sinistra di chi indossa
    assert place("petto", "davanti", "sinistra") == "petto destro"
    assert place("petto", "davanti", "centro") == "petto centrale"
    assert place("manica", "davanti", "sinistra") == "manica destra"
    assert place("manica", "retro", "sinistra") == "manica sinistra"  # di spalle i lati coincidono
    # Non certo: resta la posizione generale.
    assert place("petto", "davanti", "non_si_capisce") == "petto" and place("petto", "non_si_capisce", "destra") == "petto"
    assert place("petto", "davanti", "destra", measured="sinistra") == "petto"  # il riquadro dice un'altra cosa
    assert place("petto", "retro", "destra") == "petto"
    assert place("manica", "davanti", "centro") == "manica"  # niente "manica centrale"
    assert place("schiena", "retro", "destra") == "schiena" and place(None, "davanti", "destra") is None
    assert place("fianco", "davanti", "destra", group="sneakers e scarpe") == "fianco"  # una scarpa non ha il lato


def test_the_side_is_measured_from_the_boxes():
    garment = [0, 200, 1000, 800]
    assert part_from_box([0, 450, 100, 550], garment) == "centro"
    assert part_from_box([0, 250, 100, 350], garment) == "sinistra" and part_from_box([0, 600, 100, 700], garment) == "destra"
    assert part_from_box(None, garment) is None and part_from_box([0, 1, 2, 3], None) is None


def test_comparable_text_keeps_every_alphabet():
    assert comparable_text("  Forza NAPOLI! ") == "forza napoli" and comparable_text("Perché-no") == "perche no"
    assert comparable_text("東京 2020") == "東京 2020"


def test_the_card_is_filled_without_touching_what_the_site_reads(heart):
    with connect_database(heart) as conn:
        before = conn.execute(SITE).fetchall()
        asked = []

        def generate(prompt, images):
            asked.append((prompt, images))
            return card_answer(prompt, parte_foto="non_si_capisce", stile_artistico="line art", finitura="effetto vintage")

        assert read_cards(conn, generate, photo, model="prova") == {
            "schede_da_compilare": 2, "schede_compilate": 2, "chiamate_schede": 1, "errori_schede": 0, "schede_mancanti": 0}
        sent = [g for p in items_of(asked[0][0]) for g in p["grafiche"]]
        assert len(asked[0][1]) == 4 and all((g["foto"], g["ritaglio"]) == (1, 2) for g in sent)  # foto intera e ritaglio
        assert conn.execute(SITE).fetchall() == before
        assert conn.execute("SELECT posizione_lato, finitura, stile_artistico, lato_foto, scheda_modello, colori_dettaglio "
                            "FROM catalog_product_prints").fetchone()[:5] == ("petto", "effetto vintage", "line art", "davanti", "prova")
        role, colors, sure, box = conn.execute(
            "SELECT ruolo, colori, confidenza_colori, riquadro FROM catalog_print_subjects WHERE subject = 'cuore'").fetchone()
        colors = json.loads(colors) if isinstance(colors, str) else colors
        assert (role, colors[0]["sfumatura"], sure, box) == ("principale", "bordeaux", 90, [300, 600, 400, 750])
        assert conn.execute("SELECT testo, testo_confronto, lingua, stile_scritta FROM catalog_print_texts").fetchall() == [
            ("Forza Napoli!", "forza napoli", "inglese", "corsivo")]
        lines = "\n".join(line for lines in card_lines(conn).values() for line in lines)
        assert "soggetto cuore (principale): rosso (bordeaux) scuro [90]" in lines and 'scritta "Forza Napoli!"' in lines
        # Una volta sola; se cambiano i colori della grafica la scheda si rifa'.
        assert read_cards(conn, lambda *a: 1 / 0, photo)["chiamate_schede"] == 0
        conn.execute("UPDATE catalog_product_logos SET colori = '{blu}'")
        assert [i["id"][0] for items in graphics_to_read(conn, vocabulary(conn)).values() for i in items] == ["l"]


def test_incomplete_or_invented_answers_are_asked_again_then_left_empty(heart):
    with connect_database(heart) as conn:
        calls = []

        def generate(prompt, images):
            calls.append(prompt)
            if len(calls) == 1:  # manca un colore; la scritta e' inventata
                return card_answer(prompt, colori=[], testi=[{"testo": "Forza Roma", "lingua": "italiano"}])
            return card_answer(prompt)

        assert read_cards(conn, generate, photo)["schede_compilate"] == 2 and len(calls) == 2
        conn.execute("UPDATE catalog_product_prints SET scheda_firma = NULL")
        stats = read_cards(conn, lambda p, i: card_answer(p, testi=[{"testo": "Forza Roma"}]), photo)
        # Al terzo tentativo si salva quello che c'e': il resto e' NULL, la scritta inventata non entra.
        assert (stats["schede_mancanti"], stats["chiamate_schede"]) == (0, 3)
        assert conn.execute("SELECT lato_foto, (SELECT count(*) FROM catalog_print_texts) FROM catalog_product_prints").fetchone() \
            == ("davanti", 0)
        conn.execute("UPDATE catalog_product_logos SET scheda_firma = NULL")
        read_cards(conn, lambda p, i: card_answer(p, colori=[]), photo)
        value = conn.execute("SELECT colori_dettaglio FROM catalog_product_logos").fetchone()[0]
        assert (json.loads(value) if isinstance(value, str) else value) == [{"colore": "nero", "sfumatura": None, "tonalita": None}]
        conn.execute("UPDATE catalog_product_prints SET scheda_firma = NULL")
        # Nessuna risposta: si riprova al prossimo passaggio.
        assert read_cards(conn, lambda *a: "[]", photo)["schede_mancanti"] == 1
        # Una grafica che non si vede: scheda chiusa, senza dati inventati.
        read_cards(conn, lambda p, i: card_answer(p, si_vede=False), photo)
        assert conn.execute("SELECT posizione_lato, stile_artistico, lato_foto FROM catalog_product_prints").fetchone() \
            == ("petto", None, None)


def test_the_brand_name_is_a_logo_not_a_text(heart):
    with connect_database(heart) as conn:
        conn.execute("UPDATE catalog_product_prints SET testo = 'BASIC'")
        items = [i for items in graphics_to_read(conn, vocabulary(conn)).values() for i in items if i["id"][0] == "g"]
        assert items[0]["testo"] is None


def test_the_schema_follows_the_database_lists(heart):
    from trovai_pipeline.ai_client import _schema_dict
    from trovai_pipeline.graphic_cards import _schema

    with connect_database(heart) as conn:
        conn.execute("INSERT INTO graphic_vocabulary (kind, key, label) VALUES ('stile_artistico', 'kawaii', 'kawaii')")
        schema = json.dumps(_schema_dict(_schema(vocabulary(conn))), default=str)
    assert "kawaii" in schema and "gotico" in schema
