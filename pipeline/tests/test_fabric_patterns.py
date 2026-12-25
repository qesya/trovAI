"""Fantasia del tessuto con tutti i suoi colori (Fase 2.3c)."""

from __future__ import annotations

import json

import pytest

from conftest import query
from test_garment_details import full_answer, items_of, photo, said, shop  # noqa: F401  (shop e' una fixture)
from trovai_pipeline.database import connect_database
from trovai_pipeline.fabric_patterns import DEFAULT_PATTERNS, clean_pattern, confirmed, pattern_line, read_patterns, saved_patterns
from trovai_pipeline.garment_details import clean_details, read_garments, reading_lines, readings, summary


def checked(confidence=95, light=95, kind="a quadri", **more):
    return {"stato": "visto", "tipo": kind, "confidenza": confidence,
            "colori": [said("grigio", 80, "scuro", 95, "antracite"), said("grigio", 20, "chiaro", light)], **more}


def answers(**by_title):
    """Risposta per tipo di prodotto: le felpe e le camicie della fixture."""
    return lambda prompt, images: json.dumps(
        [{"id": i["id"], "fantasia": by_title["felpa" if "felpe" in i["tipo"] else "camicia"]} for i in items_of(prompt)])


def test_a_pattern_needs_its_kind_and_every_tone():
    good = clean_pattern(checked(), DEFAULT_PATTERNS, 85)
    assert good["tipo"] == "a quadri" and [(c["colore"], c["tonalita"], c["stato"]) for c in good["colori"]] \
        == [("grigio", "scuro", "sicuro"), ("grigio", "chiaro", "sicuro")]
    assert clean_pattern(checked(kind="Tartan"), DEFAULT_PATTERNS, 85)["tipo"] == "a quadri"
    # Senza tipo, senza colori o senza una tonalita' si richiede.
    assert clean_pattern(checked(kind="altra"), DEFAULT_PATTERNS, 85) is None
    assert clean_pattern(checked() | {"colori": []}, DEFAULT_PATTERNS, 85) is None
    assert clean_pattern(checked() | {"colori": [{"colore": "blu", "quota": 90}]}, DEFAULT_PATTERNS, 85) is None
    assert clean_pattern({"stato": "forse"}, DEFAULT_PATTERNS, 85) is None
    # Non c'e': tutto NULL, anche se Gemini scrive un colore.
    empty = clean_pattern(checked() | {"stato": "non_c_e"}, DEFAULT_PATTERNS, 85)
    assert {v for k, v in empty.items() if k != "stato"} == {None}
    # Foto non utile: mai sicuro.
    assert clean_pattern(checked(), DEFAULT_PATTERNS, 85, usable=False)["tipo_stato"] == "incerto"
    new = clean_pattern(checked(kind="altra", nome="Fulmini"), DEFAULT_PATTERNS, 85)
    assert (new["tipo"], new["nome_proposto"]) == ("altra", "fulmini") and "da approvare" in pattern_line(new)


def test_the_second_look_never_changes_what_was_read():
    first = clean_pattern(checked(confidence=70, light=60), DEFAULT_PATTERNS, 85)
    same = confirmed(first, clean_pattern(checked(), DEFAULT_PATTERNS, 85))
    assert same["tipo_stato"] == "sicuro" and {c["stato"] for c in same["colori"]} == {"sicuro"}
    other = confirmed(first, clean_pattern(checked(kind="a righe") | {"colori": [said("blu", 100)]}, DEFAULT_PATTERNS, 85))
    assert (other["tipo"], other["tipo_stato"]) == ("a quadri", "incerto")
    assert [c["stato"] for c in other["colori"]] == ["sicuro", "incerto"]  # quello sicuro resta sicuro


def test_a_visible_detail_always_has_a_color_and_a_tone():
    wanted = {"zip": (), "bottoni": (), "orlo": ()}
    seen = {"stato": "visto", "confidenza": 95}
    details = clean_details([
        {"dettaglio": "zip", **seen, "colori": []}, {"dettaglio": "bottoni", **seen, "colori": [{"colore": "nero"}]},
        {"dettaglio": "orlo", **seen, "colori": [{"colore": "nero", "tonalita": "scuro"}]}], wanted, (), 85, True)
    assert set(details) == {"orlo"}  # gli altri due si richiedono


def test_photos_already_read_get_only_the_short_question(shop):  # noqa: F811
    site = "SELECT id, color, shade, principal_colors, secondary_colors, features FROM catalog_search ORDER BY id"
    before = query(shop, site)
    with connect_database(shop) as conn:
        read_garments(conn, lambda p, i: full_answer(p, lambda item, a: {
            k: v for k, v in (a | {"colori": [said("grigio", 100)]}).items() if k != "fantasia"}), photo)
        assert not saved_patterns(conn)
        stats = read_patterns(conn, answers(felpa={"stato": "non_c_e"}, camicia=checked()), photo, model="prova")
        assert (stats["fantasie_da_leggere"], stats["chiamate_fantasie"], stats["fantasie_non_lette"]) == (2, 1, 0)
        lines = "\n".join(line for r in readings(conn) for line in reading_lines(r))
        assert "fantasia: nessuna, tinta unita" in lines
        assert "fantasia: a quadri [95, sicuro] - grigio (antracite) scuro 80% [95, sicuro]; grigio chiaro 20% [95, sicuro]" in lines
        assert "Fantasie: 1 su 2 foto controllate (0 con un dubbio)." in summary(readings(conn))
        # Niente da rifare, nemmeno se l'elenco delle fantasie cresce.
        conn.execute("INSERT INTO fabric_pattern_vocabulary (voce) VALUES ('a fulmini')")
        assert read_patterns(conn, lambda *a: 1 / 0, photo)["chiamate_fantasie"] == 0
    assert query(shop, site) == before


def test_new_photos_get_the_pattern_in_the_same_call(shop):  # noqa: F811
    with connect_database(shop) as conn:
        read_garments(conn, lambda p, i: full_answer(p), photo)
        assert {p["stato"] for p in saved_patterns(conn).values()} == {"non_c_e"}
        assert read_patterns(conn, lambda *a: 1 / 0, photo)["chiamate_fantasie"] == 0


def test_doubts_and_missed_patterns_are_looked_at_once(shop):  # noqa: F811
    """Amish: la felpa e' "a quadri" per il negozio ma la lettura non lo vede; la camicia ha un colore incerto."""
    with connect_database(shop) as conn:
        conn.execute("INSERT INTO catalog_product_features (product_id, feature, source, confidence) "
                     "SELECT id, 'a quadri', 'testo', 'alta' FROM catalog_products WHERE source_title LIKE '%Uno%'")
        calls = []

        def generate(prompt, images):
            calls.append(prompt)
            return answers(felpa={"stato": "non_c_e"} if len(calls) == 1 else checked(),
                           camicia=checked(light=60) if len(calls) == 1 else checked())(prompt, images)

        stats = read_patterns(conn, generate, photo)
        assert (stats["fantasie_riguardate"], len(calls)) == (2, 2)
        assert all(p["tipo"] == "a quadri" and p["riguardata"] and {c["stato"] for c in p["colori"]} == {"sicuro"}
                   for p in saved_patterns(conn).values())
        assert read_patterns(conn, lambda *a: 1 / 0, photo)["chiamate_fantasie"] == 0


def test_pattern_colors_are_compared_with_the_garment(shop):  # noqa: F811
    """Coor: sul capo si legge anche il verde, nella fantasia no. Il secondo sguardo lo vede e si aggiunge; il rosa, che
    vede solo lui, no. Dunst: nella fantasia prevale il nero, sul capo il grigio, e nessuno lo conferma."""
    def garment(item, answer):
        answer["colori"] = [said("marrone", 70, "medio"), said("verde", 20, "medio")] if "Due" in item["prodotto"] \
            else [said("grigio", 100)]
        return {k: v for k, v in answer.items() if k != "fantasia"}

    def pattern(*colors):
        return {"stato": "visto", "tipo": "a quadri", "confidenza": 95, "colori": list(colors)}

    brown, black = said("marrone", 90, "medio"), said("nero", 80)
    with connect_database(shop) as conn:
        read_garments(conn, lambda p, i: full_answer(p, garment), photo)
        replies = [answers(felpa=pattern(black, said("grigio", 20)), camicia=pattern(brown)),
                   answers(felpa=pattern(said("grigio", 100)),
                           camicia=pattern(brown, said("verde", 20, "medio"), said("rosa", 5, "chiaro")))]
        read_patterns(conn, lambda p, i: replies.pop(0)(p, i), photo)
        found = {tuple((c["colore"], c["stato"]) for c in p["colori"]) for p in saved_patterns(conn).values()}
        assert found == {(("marrone", "sicuro"), ("verde", "sicuro")), (("nero", "incerto"), ("grigio", "sicuro"))}
        assert read_patterns(conn, lambda *a: 1 / 0, photo)["chiamate_fantasie"] == 0


def test_shares_never_go_over_one_hundred():
    """Occhiali Coquina: 70% e 30%, piu' un beige al 50% visto dal secondo sguardo."""
    from trovai_pipeline.fabric_patterns import rescale

    assert [c["quota"] for c in rescale([{"quota": 70}, {"quota": 30}, {"quota": 50}])] == [47, 20, 33]
    assert [c["quota"] for c in rescale([{"quota": 60}, {"quota": 40}, {"quota": None}])] == [60, 40, None]


def test_a_photo_of_a_small_part_cannot_say_plain(shop):  # noqa: F811
    """Trolley di cui si vedono solo le ruote: la fantasia "non si vede", non e' "tinta unita"."""
    with connect_database(shop) as conn:
        read_garments(conn, lambda p, i: full_answer(p, lambda item, a: a | {"foto_utile": False}), photo)
        read_patterns(conn, lambda *a: 1 / 0, photo)
        assert {p["stato"] for p in saved_patterns(conn).values()} == {"non_si_vede"}


def test_an_incomplete_answer_is_asked_again_and_never_saved(shop):  # noqa: F811
    with connect_database(shop) as conn:
        stats = read_patterns(conn, answers(felpa=checked() | {"colori": []}, camicia={"stato": "non_c_e"}), photo)
        # Tutte e due, poi solo la felpa altre due volte.
        assert (stats["chiamate_fantasie"], stats["fantasie_non_lette"], len(saved_patterns(conn))) == (3, 1, 1)


def test_an_approved_name_is_used_without_calls(shop):  # noqa: F811
    with connect_database(shop) as conn:
        read_patterns(conn, answers(felpa=checked(kind="altra", nome="fulmini"), camicia={"stato": "non_c_e"}), photo)
        conn.execute("INSERT INTO fabric_pattern_vocabulary (voce, sinonimi) VALUES ('a fulmini', '{fulmini}')")
        read_patterns(conn, lambda *a: 1 / 0, photo)
        assert [(p["tipo"], p["nome_proposto"]) for p in saved_patterns(conn).values() if p["stato"] == "visto"] == [("a fulmini", None)]


@pytest.mark.parametrize("table", ["fabric_pattern_vocabulary", "catalog_photo_patterns"])
def test_the_tables_are_private(shop, table):  # noqa: F811
    with connect_database(shop) as conn:
        read_patterns(conn, answers(felpa={"stato": "non_c_e"}, camicia={"stato": "non_c_e"}), photo)
    assert query(shop, f"SELECT relrowsecurity FROM pg_class WHERE oid = '{table}'::regclass") == [(True,)]
