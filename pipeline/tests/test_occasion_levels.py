"""Occasioni a tre livelli e calore del capo (Fase 2.4)."""

from __future__ import annotations

import json

import pytest

from conftest import query
from test_catalog_facets import catalog  # noqa: F401  (fixture: Wallabee, felpa Obey, mocassino Sebago)
from trovai_pipeline.catalog_facets import FacetValue
from trovai_pipeline.database import connect_database
from trovai_pipeline.occasion_levels import (
    Known,
    clean_levels,
    clean_warmth,
    ensure_level_schema,
    html_page,
    level_lines,
    product_levels,
    read_levels,
    summary,
)
from trovai_pipeline.occasion_tree import OCCASION_TREE

NODES = {n["key"]: FacetValue("occasione", n["key"], n["label"], n["guidance"], parent=n["parent"], technical=n["technical"],
                              implied_formality=tuple(n["implied_formality"]), implied_conditions=tuple(n["implied_conditions"]))
         for n in OCCASION_TREE}


def photo(url):
    return url.encode() + b"foto", "image/jpeg"


def items_of(prompt):
    return json.loads(prompt[prompt.rindex("\n[{") + 1:])


def occasion(name, level="perfetto", confidence=95):
    return {"nome": name, "livello": level, "confidenza": confidence}


def levels(*said, formality=("elegante",), conditions=(), warmth=3, **more):
    found = clean_levels({"occasioni": list(said), **more}, NODES, Known("", frozenset(formality), frozenset(conditions)), warmth, 85)
    return None if found is None else {k: v[0] for k, v in found.items()}


def test_perfect_for_a_precise_occasion_is_perfect_above_too():
    assert levels(occasion("matrimonio invitato")) == dict.fromkeys(
        ("matrimonio invitato", "matrimonio", "cerimonia", "elegante"), "perfetto")
    mixed = levels(occasion("gala", "va_bene"), occasion("teatro"))
    assert mixed == {"gala": "va_bene", "teatro": "perfetto", "serata elegante": "perfetto", "elegante": "perfetto"}


def test_when_in_doubt_it_is_only_suitable():
    assert levels(occasion("teatro", confidence=70))["teatro"] == "va_bene"
    assert levels(occasion("teatro", "va_bene", 50), occasion("gala")).get("teatro") is None
    assert levels(occasion("discoteca spaziale"), nessuna=False) == {}  # nome fuori elenco: non si salva
    # Lista vuota: vale solo se lo dice apposta, altrimenti si richiede.
    assert levels() is None and levels(nessuna=True) == {}


def test_the_style_of_the_garment_decides():
    # Una felpa casual: mai a un gala; in palestra va bene ma non e' il capo giusto.
    assert levels(occasion("gala"), occasion("palestra"), occasion("tempo libero"), formality=("casual",)) \
        == {"palestra": "va_bene", "sportivo": "va_bene", "tempo libero": "perfetto", "casual": "perfetto"}
    # Una maglia smart casual perfetta per l'ufficio non e' perfetta per tutto l'elegante.
    office = levels(occasion("ufficio"), formality=("smart casual",))
    assert office == {"ufficio": "perfetto", "lavoro formale": "perfetto", "elegante": "va_bene"}
    # Stile non ancora letto: decide solo Gemini.
    assert levels(occasion("gala"), formality=())["gala"] == "perfetto"


def test_the_climate_of_the_garment_decides():
    casual = {"formality": ("casual",)}
    assert levels(occasion("mare"), occasion("montagna"), warmth=5, **casual).keys() == {"montagna", "attivita all'aperto"}
    assert "mare" not in levels(occasion("mare"), occasion("casa"), conditions=("freddo",), **casual)
    assert levels(occasion("montagna"), warmth=1, **casual)["montagna"] == "va_bene"
    assert levels(occasion("sci"), occasion("palestra"), warmth=1, formality=("sportivo tecnico",)).keys() == {"palestra", "sportivo"}


def test_warmth_has_a_value_or_a_reason():
    def warmth(value, confidence=95, category="maglioni", conditions=()):
        return clean_warmth({"calore": value, "confidenza_calore": confidence}, Known(category, conditions=frozenset(conditions)), 85)

    assert warmth(4) == (4, 95, "sicuro") and warmth(4, 70) == (4, 70, "incerto")
    assert warmth(1, conditions=("freddo",))[2] == "incerto" and warmth(5, conditions=("caldo",))[2] == "incerto"
    assert warmth(5, category="borse") == warmth(0) == (None, None, "non_vale")
    assert warmth(None) is None and warmth(6) is None and warmth(True) is None  # si richiede


def reply(prompt, change=None):
    """Felpa casual, mocassino elegante, Wallabee: una risposta per prodotto, dal titolo."""
    out = []
    for item in items_of(prompt):
        answer = {"id": item["id"], "occasioni": [occasion("tempo libero"), occasion("ufficio moderno", "va_bene", 80)],
                  "nessuna": False, "calore": 3, "confidenza_calore": 95}
        out.append(change(item, answer) if change else answer)
    return json.dumps([a for a in out if a])


def test_reading_saves_once_and_the_site_does_not_change(catalog):  # noqa: F811
    site = "SELECT id, facets, formality, conditions FROM catalog_search ORDER BY id"
    facets = "SELECT product_id, facet, value, source, confidence, livello FROM catalog_product_facets ORDER BY 1, 2, 3, 4"
    with connect_database(catalog) as conn:
        ensure_level_schema(conn)
        conn.commit()
    before = query(catalog, site), query(catalog, facets)
    calls = []

    def generate(prompt, images):
        calls.append(len(images))
        return reply(prompt)

    with connect_database(catalog) as conn:
        stats = read_levels(conn, generate, lambda *a: 1 / 0, photo, model="prova")
        assert calls == [3] and (stats["occasioni_da_leggere"], stats["chiamate_occasioni"], stats["occasioni_non_lette"]) == (3, 1, 0)
        items = product_levels(conn)
        assert "calore: 3 su 5 [95, sicuro]" in level_lines(items[0]) and "perfetto: tempo libero" in level_lines(items[0])
        assert "Prodotti letti: 3." in summary(items) and "3 = 3" in summary(items) and "Occasioni e calore" in html_page(items)
        # Rilanciare a dati completi non costa niente.
        assert read_levels(conn, lambda *a: 1 / 0, lambda *a: 1 / 0, photo)["chiamate_occasioni"] == 0
        # Descrizione cambiata: si rilegge solo quel prodotto.
        conn.execute("UPDATE catalog_products SET description = 'Felpa pesante' WHERE source_title LIKE 'Felpa%'")
        assert read_levels(conn, generate, lambda *a: 1 / 0, photo)["occasioni_da_leggere"] == 1
    assert (query(catalog, site), query(catalog, facets)) == before


def test_doubtful_warmth_is_looked_at_once(catalog):  # noqa: F811
    with connect_database(catalog) as conn:
        looks = []

        def look(prompt, images):
            looks.append(items_of(prompt))
            return json.dumps([{"id": i["id"], "calore": 3 if "Felpa" in i["titolo"] else 5, "confidenza_calore": 95} for i in looks[-1]])

        stats = read_levels(conn, lambda p, i: reply(p, lambda item, a: a | {"confidenza_calore": 60}), look, photo)
        states = {i.title.split()[0]: (i.warmth, i.state) for i in product_levels(conn)}
        assert states == {"Felpa": (3, "sicuro"), "Clarks": (3, "incerto"), "Mocassino": (3, "incerto")}  # il valore non cambia
        assert stats["calori_riguardati"] == 3 and "calore\": 3, \"id" not in json.dumps(looks)
        assert read_levels(conn, lambda *a: 1 / 0, lambda *a: 1 / 0, photo)["chiamate_occasioni"] == 0


def test_an_incomplete_answer_or_a_lost_photo_is_never_saved(catalog):  # noqa: F811
    with connect_database(catalog) as conn:
        def without(item, answer):
            return answer | {"calore": 9} if "Felpa" in item["titolo"] else answer

        stats = read_levels(conn, lambda p, i: reply(p, without), lambda *a: "[]", photo)
        assert (stats["occasioni_non_lette"], stats["chiamate_occasioni"], len(product_levels(conn))) == (1, 3, 2)

        def broken(url):
            raise OSError("giu'")

        assert read_levels(conn, lambda p, i: reply(p), lambda *a: "[]", broken)["occasioni_non_lette"] == 1
        assert len(product_levels(conn)) == 2


@pytest.mark.parametrize("table", ["catalog_occasion_levels", "catalog_product_warmth"])
def test_the_tables_are_private(catalog, table):  # noqa: F811
    with connect_database(catalog) as conn:
        ensure_level_schema(conn)
        conn.commit()
    assert query(catalog, f"SELECT relrowsecurity FROM pg_class WHERE oid = '{table}'::regclass") == [(True,)]
