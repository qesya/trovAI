"""Colori secondari e dettagli del capo (Fase 2.3), e loghi visti ma non salvati."""

from __future__ import annotations

import json

import pytest

from conftest import query
from test_graphics import _logo_photo
from test_visual_enrichment import FakeGemini, profile
from trovai_pipeline import awin_sync
from trovai_pipeline.catalog_features import apply_feature_rules
from trovai_pipeline.database import connect_database
from trovai_pipeline.garment_details import (
    DEFAULT_GROUPS,
    catalog_photos,
    clean_colors,
    clean_details,
    color_rows,
    ensure_garment_schema,
    is_multicolor,
    load_vocabulary,
    look_again,
    other_details,
    read_garments,
    reading_lines,
    readings,
    recover_graphics,
    shade_name,
)
from trovai_pipeline.visual_enrichment import enrich_catalog_images


def said(color, share, tone="scuro", confidence=95, shade=""):
    return {"colore": color, "quota": share, "tonalita": tone, "confidenza": confidence, "sfumatura": shade}


def rows(colors, details=None, shop=(), usable=True):
    return color_rows(clean_colors(colors), details or {}, shop, 85, usable)


def photo(url):
    return url.encode() + b"foto", "image/jpeg"


def items_of(prompt):
    return json.loads(prompt[prompt.rindex("\n[{") + 1:])


@pytest.fixture
def shop(database, feed, make_row):
    feed([
        make_row(id="f-1", title="Felpa Uno", brand="Basic", description="Felpa in cotone", color="nero",
                 image_link="https://x.example/f1.jpg", alternate_image="https://x.example/f1-retro.jpg"),
        make_row(id="c-1", title="Camicia Due", brand="Diesel", description="Camicia in cotone", color="nero",
                 image_link="https://x.example/c1.jpg"),
    ])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        enrich_catalog_images(conn, FakeGemini(profile(sottocategoria="sconosciuto", colori_secondari=[])).clients(),
                              embeddings=False)
        apply_feature_rules(conn)
        ensure_garment_schema(conn)
        conn.commit()
    return database


def full_answer(prompt, change=None):
    """Ogni dettaglio chiesto ha una risposta: la zip si vede, il cappuccio non c'e', il resto in parte non si vede."""
    out = []
    for item in items_of(prompt):
        details = []
        for name in item["dettagli"]:
            if name == "zip":
                details.append({"dettaglio": name, "stato": "visto", "colori": [{"colore": "giallo", "tonalita": "medio"}],
                                "confidenza": 60, "quota": 1, "materiale": "metallo dorato"})
            elif name == "cappuccio":
                details.append({"dettaglio": name, "stato": "non_c_e", "colori": [{"colore": "nero", "tonalita": "scuro"}],
                                "confidenza": 90, "materiale": "tessuto"})
            else:
                # Uno si' e due no: una foto normale non nasconde meta' dei dettagli (quella varrebbe come parziale).
                hidden = len(details) % 4 == 0
                details.append({"dettaglio": name, "stato": "non_si_vede" if hidden else "non_c_e"})
        answer = {"id": item["id"], "colori": [said("nero", 70), said("bianco", 30, "chiaro", 70)], "dettagli": details,
                  "altri_dettagli": ["Toppa sul gomito", "etichetta interna", "cerniera"], "fantasia": {"stato": "non_c_e"}}
        out.append(change(item, answer) if change else answer)
    return json.dumps([a for a in out if a])


def test_every_known_product_type_has_its_details():
    from trovai_pipeline.feed_cleaner import _ALLOWED_SUBCATEGORIES

    covered = [s for subs, _ in DEFAULT_GROUPS.values() for s in subs]
    assert sorted(covered) == sorted(_ALLOWED_SUBCATEGORIES)  # ognuno una volta sola
    assert all(details for _, details in DEFAULT_GROUPS.values())
    assert set(DEFAULT_GROUPS["tute"][1]) == {
        "bottoni" if d == "bottone" else d for g in ("felpe e giacche", "pantaloni") for d in DEFAULT_GROUPS[g][1]}
    assert not {d for _, details in DEFAULT_GROUPS.values() for d in details} & {"soletta", "etichetta", "fodera"}


def test_principal_and_secondary_colors():
    found = rows([said("bianco", 20, "chiaro"), said("nero", 60), said("rosso", 10)])
    assert [(c["colore"], c["ruolo"]) for c in found] == [("nero", "principale"), ("bianco", "secondario")]  # 10%: no
    assert [c["ruolo"] for c in rows([said("nero", 48), said("bianco", 45, "chiaro")])] == ["principale"] * 2  # alla pari
    # Stesso colore e tonalita': una voce; due tonalita' diverse: due voci.
    assert [(c["colore"], c["quota"]) for c in rows([said("blu", 40), said("blu", 20), said("blu", 40, "chiaro")])] \
        == [("blu", 60), ("blu", 40)]
    # Il primo colore resta anche con una quota piccola o mancante.
    assert rows([said("nero", 5)])[0]["ruolo"] == "principale"


def test_a_color_is_sure_from_85_with_its_tone_and_a_good_photo():
    assert rows([said("nero", 100, confidence=85)])[0]["stato"] == "sicuro"
    assert rows([said("nero", 100, confidence=84)])[0]["stato"] == "incerto"
    assert rows([said("nero", 100, tone="boh")])[0]["stato"] == "incerto"
    assert rows([said("nero", 100)], usable=False)[0]["stato"] == "incerto"  # foto della confezione
    # Nessun colore dalla foto: quello del negozio, sempre incerto. Mai "multicolore" come colore.
    fallback = rows([{"colore": "multicolore", "quota": 100}], shop=("beige", "multicolore"))
    assert [(c["colore"], c["fonte"], c["stato"]) for c in fallback] == [("beige", "negozio", "incerto")]


def test_multicolor_is_computed_from_real_colors():
    def mixed(*colors):
        return is_multicolor(clean_colors([said(*c) for c in colors]))

    assert mixed(("rosso", 35), ("blu", 35), ("giallo", 30))
    assert mixed(("nero", 60), ("blu", 20), ("giallo", 20))  # il nero prevale: resta multicolore
    assert mixed(*[(c, 12) for c in ("rosso", "blu", "giallo", "verde", "viola", "rosa", "nero", "bianco")])  # patchwork
    assert not mixed(("nero", 90), ("rosso", 5), ("bianco", 5))  # nero con due dettagli
    assert not mixed(("nero", 50), ("bianco", 30), ("grigio", 20))  # solo neutri
    assert not mixed(("nero", 50), ("rosso", 50))
    # I colori piccoli di un multicolore si salvano ("multicolore con del giallo"), negli altri capi no.
    found = rows([said("blu", 50), said("verde", 30), said("giallo", 10), said("rosso", 10), said("rosa", 3)])
    assert [(c["colore"], c["ruolo"]) for c in found] == [
        ("blu", "principale"), ("verde", "secondario"), ("giallo", "minore"), ("rosso", "minore")]


def test_warmth_and_overall_tone_come_from_the_colors(database):
    from trovai_pipeline.garment_details import load_temperatures, overall_tone, temperature_of
    from trovai_pipeline.normalized_catalog import ensure_normalized_schema

    with connect_database(database) as conn:
        ensure_normalized_schema(conn)
        ensure_garment_schema(conn)
        table = load_temperatures(conn)

    def look(*colors):
        found = rows([said(*c) for c in colors])
        return temperature_of(found, table), overall_tone(found)

    assert look(("rosso", 50, "scuro"), ("arancione", 30, "medio"), ("nero", 20, "scuro")) == ("calda", "scuro")
    assert look(("blu", 40, "chiaro"), ("verde", 30, "chiaro"), ("bianco", 30, "chiaro")) == ("fredda", "chiaro")
    assert look(("rosso", 50, "medio"), ("blu", 50, "medio")) == ("mista", "medio")
    assert look(("nero", 100, "scuro")) == ("neutra", "scuro")
    assert look(("grigio", 70, "chiaro"), ("marrone", 20, "scuro")) == ("neutra", "chiaro")  # caldi meno di un terzo
    assert look(("nero", 60, "scuro"), ("rosso", 20, "medio"), ("giallo", 20, "medio"))[0] == "calda"
    assert look(("verde", 100, "medio", 95, "oliva"))[0] == "calda"  # la sfumatura vince sul colore


def test_details_are_null_when_not_seen_and_big_ones_are_secondary_colors():
    wanted = {"zip": ("cerniera",), "maniche": (), "cappuccio": ()}
    details = clean_details([
        {"dettaglio": "Cerniera", "stato": "visto", "colori": [{"colore": "oro", "tonalita": "medio"}], "confidenza": 50,
         "quota": 1, "materiale": "inventato"},
        {"dettaglio": "maniche", "stato": "visto", "colori": [{"colore": "bianco", "tonalita": "chiaro"}],
         "confidenza": 95, "quota": 30, "materiale": "tessuto"},
        {"dettaglio": "cappuccio", "stato": "non_c_e", "colori": [{"colore": "nero"}], "confidenza": 99},
        {"dettaglio": "bottoni", "stato": "visto"}, {"dettaglio": "zip", "stato": "forse"},
    ], wanted, ("tessuto",), 85, True)
    assert details["cappuccio"] == {"stato": "non_c_e", "colori": None, "colore_stato": None, "confidenza": None,
                                    "materiale": None, "quota": None}
    assert details["zip"]["colori"][0]["colore"] == "giallo" and details["zip"]["materiale"] is None
    assert details["zip"]["colore_stato"] == "incerto" and "bottoni" not in details  # fuori elenco
    # La zip dorata non rende gialla la felpa; le maniche bianche (30%) sono un colore secondario.
    found = rows([said("nero", 70)], details)
    assert [(c["colore"], c["ruolo"], c["fonte"]) for c in found] == [
        ("nero", "principale", "foto"), ("bianco", "secondario", "dettaglio")]


def test_shade_names_follow_the_tree():
    assert shade_name("rosso", "Bordeaux") == "bordeaux"
    assert shade_name("verde", "bordeaux") is None  # sta sotto un altro colore
    assert shade_name("verde", "verde") is None and shade_name("verde", "scuro") is None
    assert shade_name("verde", "verde palude") == "verde palude"  # nuova: resta


def test_new_details_never_include_labels_insides_or_logos():
    assert other_details(["etichetta", "fodera a righe", "logo sul petto", "cerniera", "Spacco  laterale"],
                         {"zip": ("cerniera",)}) == ["spacco laterale"]


def test_reading_saves_everything_once_and_never_touches_the_site(shop):
    site = "SELECT id, color, shade, principal_colors, secondary_colors, features FROM catalog_search ORDER BY id"
    before = query(shop, site)
    asked = []

    def generate(prompt, images):
        asked.append((prompt, images))
        return full_answer(prompt)

    with connect_database(shop) as conn:
        stats = read_garments(conn, generate, photo, model="prova")
        assert stats == {"foto_da_leggere": 2, "foto_lette": 2, "chiamate_dettagli": 1, "errori_dettagli": 0, "foto_non_lette": 0}
        assert len(asked[0][1]) == 3  # anche la foto del retro
        found = {r.photo.title: r for r in readings(conn)}
        felpa = next(r for title, r in found.items() if "Uno" in title)
        assert felpa.photo.group == "felpe e giacche"
        assert {d[0] for d in felpa.details} == set(DEFAULT_GROUPS["felpe e giacche"][1])
        text = "\n".join(reading_lines(felpa))
        assert "zip: giallo medio, metallo dorato [60, incerto]" in text
        absent = next(line for line in reading_lines(felpa) if "non c'e'" in line)
        assert "cappuccio" in absent and "colletto" not in absent
        assert "secondario: bianco chiaro, 30%, confidenza 70, incerto" in text
        assert conn.execute("SELECT nome FROM garment_details_to_review WHERE gruppo = 'felpe e giacche'").fetchall() \
            == [("toppa sul gomito",)]
        # Niente da rileggere; un elenco cambiato fa rileggere solo quel tipo di prodotto.
        assert read_garments(conn, lambda *a: 1 / 0, photo)["chiamate_dettagli"] == 0
        conn.execute("INSERT INTO garment_detail_vocabulary (tipo, gruppo, voce) VALUES ('dettaglio', 'camicie e polo', 'spalline')")
        assert read_garments(conn, generate, photo)["foto_da_leggere"] == 1
        conn.commit()
    assert query(shop, site) == before


def test_incomplete_answers_are_asked_again_and_not_saved(shop):
    def without_zip(item, answer):
        answer["dettagli"] = [d for d in answer["dettagli"] if d["dettaglio"] not in ("zip", "bottoni")]
        return answer

    with connect_database(shop) as conn:
        calls = []

        def generate(prompt, images):
            calls.append(prompt)
            return full_answer(prompt, without_zip if len(calls) == 1 else None)

        assert read_garments(conn, generate, photo)["foto_lette"] == 2 and len(calls) == 2
        conn.execute("DELETE FROM catalog_photo_readings")
        stats = read_garments(conn, lambda p, i: full_answer(p, without_zip), photo)
        # Subito altri due giri, alla fine una foto per volta (1 + 1 + 2 chiamate); mai dati a meta'.
        assert stats["foto_non_lette"] == 2 and stats["chiamate_dettagli"] == 4 and not readings(conn)


def test_second_look_on_unsure_colors_only_once(shop):
    with connect_database(shop) as conn:
        read_garments(conn, lambda p, i: full_answer(p), photo)
        ids = [p.asset_id for p in catalog_photos(conn, load_vocabulary(conn))]

        def look(prompt, images):
            assert "Felpa" not in prompt and "70" not in prompt[prompt.rindex("\n[{"):]  # non sa cosa aveva detto
            # Solo la prima foto conferma il bianco chiaro.
            return json.dumps([{"id": ids[0], "colori": [said("nero", 70), said("bianco", 30, "chiaro", 90)]},
                               {"id": ids[1], "colori": [said("nero", 70), said("grigio", 30, "chiaro", 90)]}])

        assert look_again(conn, look, photo) == {
            "dettagli_foto_riguardate": 2, "dettagli_colori_ora_sicuri": 1, "dettagli_chiamate_secondo_sguardo": 1,
            "dettagli_errori_secondo_sguardo": 0}
        states = conn.execute("SELECT asset_id, colore, stato FROM catalog_photo_colors WHERE ordine = 2 ORDER BY asset_id").fetchall()
        assert states == [(ids[0], "bianco", "sicuro"), (ids[1], "bianco", "incerto")]
        assert look_again(conn, lambda *a: 1 / 0, photo)["dettagli_chiamate_secondo_sguardo"] == 0


def test_a_logo_seen_but_not_saved_is_asked_again(shop):
    with connect_database(shop) as conn:
        conn.execute("""UPDATE catalog_image_ai_assets SET visual_pattern = 'logo grande', visual_description = 'camicia'
                        WHERE image_link LIKE '%c1.jpg'""")
        conn.execute("UPDATE catalog_image_ai_assets SET visual_pattern = 'tinta unita' WHERE image_link LIKE '%f1.jpg'")
        conn.execute("DELETE FROM catalog_product_features")
        conn.commit()
        asked = []

        def generate(prompt, images):
            asked.append(items_of(prompt))
            return json.dumps([{"id": i["id"], "capo": [{"foto": 1, "riquadro": [0, 0, 1000, 1000]}], "stampe": [
                {"tecnica": "ricamata", "del_marchio": True, "etichetta": False, "posizione": "petto", "grandezza": "grande",
                 "descrizione": "logo Diesel", "testo": "DIESEL", "colori": ["nero"], "foto": 1,
                 "riquadro": [300, 300, 400, 700], "soggetti": []}]} for i in asked[-1]])

        stats = recover_graphics(conn, generate, photo)
        assert [(i["prodotto"], i["vista_prima"]) for i in asked[0]] == [(asked[0][0]["prodotto"], ["logo grande"])]
        assert len(asked[0]) == 1 and stats["grafiche_recuperate"] == 1
        assert conn.execute("SELECT colori, posizione FROM catalog_product_logos").fetchall() == [(["nero"], "petto")]
        assert conn.execute("SELECT feature FROM catalog_product_features WHERE source = 'gemini' ORDER BY 1").fetchall() \
            == [("con logo",), ("ricamato",)]  # si trova anche cercando "camicia con logo"
        conn.execute("DELETE FROM catalog_product_logos")  # Gemini conferma che non c'e': non si richiede piu'
        assert recover_graphics(conn, lambda *a: 1 / 0, photo)["chiamate_grafiche"] == 0


def test_the_new_reading_gives_the_missing_garment_color(shop):
    from trovai_pipeline.deep_analysis import unsure_garment_colors

    with connect_database(shop) as conn:
        conn.execute("UPDATE catalog_image_ai_assets SET visual_primary_color = NULL")
        assert set(unsure_garment_colors(conn).values()) == {"Gemini non ha letto il colore dalla foto"}

        def one_unsure(item, answer):
            if "Uno" in item["prodotto"]:
                answer["colori"] = [said("nero", 90, confidence=60)]
            return answer

        read_garments(conn, lambda p, i: full_answer(p, one_unsure), photo)
        assert list(unsure_garment_colors(conn).values()) == ["dalla foto: nero scuro, confidenza 60 su 100"]


def test_tables_are_private_and_the_schemas_are_valid(shop):
    from trovai_pipeline.garment_details import _schemas

    names = ("color_temperatures", "garment_detail_groups", "garment_detail_vocabulary", "catalog_photo_readings", "catalog_photo_colors",
             "catalog_photo_details", "catalog_graphic_rechecks")
    for name in names:
        assert query(shop, "SELECT relrowsecurity FROM pg_class WHERE oid = to_regclass(?)", (name,)) == [(True,)]
    full, look = _schemas()
    assert "altri_dettagli" in full.items.properties and "dettagli" not in look.items.properties


def fake_gemini(monkeypatch, calls):
    """Gemini finto per ogni domanda: ognuna annota il suo nome."""
    from trovai_pipeline import awin_sync as sync
    from trovai_pipeline import (catalog_features, color_second_look, deep_analysis, fabric_patterns, garment_details, graphic_cards,
                                 image_embeddings)

    def said_by(name, answer):
        def generate(prompt, *rest):
            calls.append(name)
            return answer(prompt)
        return generate

    def graphics(prompt):
        if "vista_prima" not in prompt:
            return "[]"
        return json.dumps([{"id": i["id"], "capo": [{"foto": 1, "riquadro": [0, 0, 1000, 1000]}], "stampe": [
            {"tecnica": "stampata", "del_marchio": True, "etichetta": False, "posizione": "petto", "grandezza": "piccola",
             "descrizione": "logo Diesel", "testo": "DIESEL", "colori": ["bianco"], "foto": 1, "soggetti": [],
             "riquadro": [400, 400, 600, 600], "resa": "piatta", "piu_elementi": False, "logo_modificato": False,
             "personaggio": False, "confidenza_colori": 60}]} for i in items_of(prompt)])

    monkeypatch.setattr(sync, "feed_enrichment_settings", lambda secrets: ("chiave", "modello"))
    monkeypatch.setattr(image_embeddings, "download_image", lambda url: (_logo_photo(), "image/png"))
    monkeypatch.setattr(garment_details, "gemini_generators", lambda key, model: (
        said_by("dettagli", full_answer), said_by("sguardo capo", lambda p: json.dumps(
            [{"id": i["id"], "colori": [said("nero", 70), said("bianco", 30, "chiaro", 95)]} for i in items_of(p)]))))
    monkeypatch.setattr(catalog_features, "gemini_generate", lambda key, model: said_by("grafiche", graphics))
    for name in ("gemini_generate_boxes", "gemini_logo_color_reread"):
        monkeypatch.setattr(catalog_features, name, lambda key, model, name=name: said_by(name, lambda p: "[]"))
    monkeypatch.setattr(graphic_cards, "gemini_generate_cards", lambda key, model, words: said_by("schede", card_answer))
    # Le foto nuove hanno gia' la fantasia dalla lettura completa: questa domanda non deve partire.
    monkeypatch.setattr(fabric_patterns, "gemini_generate_patterns", lambda key, model: said_by("fantasie", lambda p: "[]"))
    monkeypatch.setattr(deep_analysis, "gemini_generate_facts", lambda key, model: said_by("fatti", lambda p: "[]"))
    monkeypatch.setattr(color_second_look, "gemini_second_look", lambda key, model: said_by("sguardo loghi", lambda p: json.dumps(
        [{"id": i["id"], "colori": ["bianco" if i["guarda"] == "grafica" else "nero"], "tonalita": "scuro", "confidenza": 95} for i in items_of(p)])))


def card_answer(prompt, **change):
    """Scheda di ogni grafica chiesta: al centro del davanti, colori come quelli salvati."""
    return json.dumps([{"id": p["id"], "grafiche": [{
        "id": g["id"], "si_vede": True, "lato_foto": "davanti", "parte_foto": "centro", "tecnica": g["tecniche"][-1],
        "finitura": "nessuno", "stile_artistico": "nessuno",
        "colori": [{"colore": c, "sfumatura": "", "tonalita": "chiaro"} for c in g["colori"]],
        "soggetti": [{"nome": s, "ruolo": "principale", "confidenza": 90,
                      "colori": [{"colore": "rosso", "sfumatura": "bordeaux", "tonalita": "scuro"}]} for s in g.get("soggetti", [])],
        "testi": [{"testo": g["testo"], "lingua": "inglese", "stile_scritta": "corsivo",
                   "colori": [{"colore": "bianco", "tonalita": "chiaro"}]}] if g.get("testo") else [],
        **change} for g in p["grafiche"]]} for p in items_of(prompt)])


def claim_a_logo(shop):
    with connect_database(shop) as conn:
        conn.execute("UPDATE catalog_image_ai_assets SET visual_pattern = CASE WHEN image_link LIKE '%c1.jpg' "
                     "THEN 'logo grande' ELSE 'tinta unita' END")
        conn.execute("DELETE FROM catalog_product_features")
        conn.commit()


def test_one_command_does_every_second_reading(shop, monkeypatch, tmp_path, capsys):
    """Logo non salvato, colore del logo incerto e colore del capo incerto: tutto nello stesso comando."""
    from trovai_pipeline import garment_details

    claim_a_logo(shop)
    page, calls = tmp_path / "colori-dettagli.html", []
    fake_gemini(monkeypatch, calls)
    monkeypatch.setattr("sys.argv", ["garment_details", "--leggi", "--pagina", str(page)])
    garment_details.main()
    out = capsys.readouterr().out
    assert calls == ["grafiche", "schede", "dettagli", "sguardo capo", "sguardo loghi"]
    assert query(shop, "SELECT stato FROM catalog_color_second_looks WHERE chiave LIKE 'l%'") == [("sicuro",)]
    assert query(shop, "SELECT DISTINCT stato FROM catalog_photo_colors") == [("sicuro",)]
    text = page.read_text(encoding="utf-8")
    assert "schede_compilate: 1" in out and "logo della marca - petto centrale, sublimata, foto davanti, bianco chiaro" in text
    assert "logo della marca" not in out  # l'elenco lungo sta nella pagina, il terminale lo taglierebbe
    assert "grafiche_recuperate: 1" in out and "Foto lette: 2." in out and "neutra, scuro" in text
    assert "metallo dorato" in text
    # Dati completi: rilanciare non costa niente. E un solo prodotto si puo' scegliere.
    calls.clear()
    product = query(shop, "SELECT id FROM catalog_products WHERE source_title LIKE '%Uno%'")[0][0]
    monkeypatch.setattr("sys.argv", ["garment_details", "--leggi", "--prodotti", str(product)])
    garment_details.main()
    assert calls == [] and "Foto lette: 1." in capsys.readouterr().out


def test_the_pipeline_does_it_by_itself(shop, monkeypatch):
    """Nel passaggio normale della pipeline: nessun comando in piu' da ricordare."""
    from trovai_pipeline import brand_symbols, catalog_facets, catalog_features, logo_sizes, occasion_levels

    claim_a_logo(shop)
    calls = []
    fake_gemini(monkeypatch, calls)
    monkeypatch.setattr(catalog_features, "gemini_generate_feature_check", lambda key, model: lambda p, images=(): "[]")
    monkeypatch.setattr(catalog_features, "enrich_features_with_gemini", lambda *a, **k: catalog_features.GeminiFeatureStats())
    monkeypatch.setattr(brand_symbols, "find_brand_symbols", lambda *a, **k: {})
    monkeypatch.setattr(logo_sizes, "classify_new_types", lambda *a, **k: {})
    monkeypatch.setattr(catalog_facets, "enrich_facets", lambda *a, **k: {})
    monkeypatch.setattr(occasion_levels, "read_levels", lambda *a, **k: {"occasioni_da_leggere": 2})
    monkeypatch.setattr(occasion_levels, "gemini_generators", lambda key, model: (None, None))
    result = catalog_features.enrich_features(apply=True)
    assert result["occasioni_da_leggere"] == 2  # anche occasioni e calore, da soli
    assert result["grafiche_recuperate"] == 2 and result["foto_lette"] == 2  # tutte e due le foto parlano di un logo
    assert calls == ["grafiche", "schede", "dettagli", "sguardo capo", "sguardo loghi"]


def test_tables_made_by_the_first_version_are_updated(shop):
    with connect_database(shop) as conn:
        conn.execute("ALTER TABLE catalog_photo_readings DROP COLUMN temperatura, DROP COLUMN tono")
        conn.execute("ALTER TABLE catalog_photo_colors DROP CONSTRAINT catalog_photo_colors_ruolo_check")
        conn.execute("ALTER TABLE catalog_photo_colors ADD CONSTRAINT catalog_photo_colors_ruolo_check "
                     "CHECK (ruolo IN ('principale', 'secondario'))")

        def mixed(item, answer):
            answer["colori"] = [said("blu", 50), said("verde", 30), said("giallo", 10), said("rosso", 10)]
            return answer

        assert read_garments(conn, lambda p, i: full_answer(p, mixed), photo)["foto_lette"] == 2
        assert "multicolore, prevale blu: tonalita' fredda, scuro" in reading_lines(readings(conn)[0])


def test_the_photo_is_judged_in_this_reading_not_by_the_old_one(shop):
    """North Face gialla: la vecchia lettura diceva "foto non utile", questa la legge bene: colore sicuro."""
    with connect_database(shop) as conn:
        conn.execute("""UPDATE catalog_image_ai_assets
                        SET visual_tags_json = jsonb_set(visual_tags_json, '{foto_utilizzabile}', 'false')""")

        def judged(item, answer):
            answer["colori"] = [said("giallo", 100, "medio")]
            answer["foto_utile"] = "Uno" in item["prodotto"]
            return answer

        read_garments(conn, lambda p, i: full_answer(p, judged), photo)
        states = {r.photo.title: r.colors[0][6] for r in readings(conn)}
        assert {("Uno" in title): state for title, state in states.items()} == {True: "sicuro", False: "incerto"}


def test_a_detail_seen_in_another_photo_of_the_model_is_not_missing(shop):
    with connect_database(shop) as conn:
        # Le due foto diventano due varianti dello stesso prodotto.
        first = conn.execute("SELECT min(id) FROM catalog_products").fetchone()[0]
        conn.execute("UPDATE product_variants SET product_id = ?", (first,))
        seen_once = []

        def one_side(item, answer):
            for detail in answer["dettagli"]:
                if detail["dettaglio"] == "zip" and seen_once:
                    detail.clear()
                    detail.update(dettaglio="zip", stato="non_c_e")
            seen_once.append(item["id"])
            return answer

        read_garments(conn, lambda p, i: full_answer(p, one_side), photo)
        found = conn.execute("SELECT dettaglio, stato FROM catalog_photo_details WHERE dettaglio IN ('zip', 'cappuccio')").fetchall()
        assert sorted(found) == [("cappuccio", "non_c_e")] * 2 + [("zip", "non_si_vede"), ("zip", "visto")]


def test_soles_laces_and_buckles_do_not_make_a_multicolor():
    """Birkenstock Boston: marrone, pelo bianco, suola nera, fibbia argento. Crocs Poke Ball: lo dice il negozio."""
    colors = clean_colors([said("marrone", 65, "medio"), said("bianco", 20, "chiaro"), said("nero", 10), said("grigio", 5, "chiaro")])

    def part(color, tone):
        return {"stato": "visto", "colori": [{"colore": color, "sfumatura": None, "tonalita": tone}]}

    parts = {"suola": part("nero", "scuro"), "fibbie": part("grigio", "chiaro")}
    assert is_multicolor(colors) and not is_multicolor(colors, parts)
    # Il colore che prevale conta sempre, anche se e' uguale alla suola; un cappuccio non e' un accessorio.
    mixed = clean_colors([said("blu", 40, "medio"), said("rosso", 30, "medio"), said("giallo", 30, "medio")])
    assert is_multicolor(mixed, {"suola": part("blu", "medio"), "cappuccio": part("rosso", "medio")})
    crocs = clean_colors([said("rosso", 50, "medio"), said("bianco", 40, "chiaro"), said("nero", 10)])
    assert not is_multicolor(crocs, {"suola": part("bianco", "chiaro")})
    assert is_multicolor(crocs, {"suola": part("bianco", "chiaro")}, ["multicolore"])


def test_contradictions_between_details_are_fixed():
    from trovai_pipeline.garment_details import fix_details, shows_only_a_part

    def seen(color, material, shade=None):
        return {"stato": "visto", "colori": [{"colore": color, "sfumatura": shade, "tonalita": "chiaro"}],
                "colore_stato": "sicuro", "confidenza": 90, "materiale": material, "quota": 1}

    absent = {"stato": "non_c_e", "colori": None, "colore_stato": None, "confidenza": None, "materiale": None, "quota": None}
    fixed = fix_details({"maniche": absent, "polsini": seen("nero", "tessuto"), "zip": seen("beige", "metallo dorato"),
                         "bottoni": seen("grigio", "metallo colorato", "argento")})
    assert fixed["polsini"] == absent and fixed["zip"]["colori"][0]["colore"] == "giallo"
    assert fixed["bottoni"]["materiale"] == "metallo argentato"
    hidden = absent | {"stato": "non_si_vede"}
    assert shows_only_a_part({str(i): hidden if i < 3 else absent for i in range(6)})
    assert not shows_only_a_part({str(i): hidden if i < 2 else absent for i in range(6)})


def test_a_color_different_from_the_shop_is_looked_at_again(shop):
    """Converse: il negozio dice marrone, la foto verde con confidenza 90. Una volta sola, senza rileggere i dettagli."""
    from trovai_pipeline.garment_details import tidy_readings

    with connect_database(shop) as conn:
        def green(item, answer):
            answer["colori"] = [said("verde", 100, "medio", 90)]
            return answer

        read_garments(conn, lambda p, i: full_answer(p, green), photo)
        assert {r.colors[0][6] for r in readings(conn)} == {"sicuro"}
        assert tidy_readings(conn)["colori_diversi_dal_negozio"] == 2
        ids = [p.asset_id for p in catalog_photos(conn, load_vocabulary(conn))]
        look_again(conn, lambda p, i: json.dumps([{"id": ids[0], "colori": [said("verde", 100, "medio", 95)]},
                                                  {"id": ids[1], "colori": [said("nero", 100)]}]), photo)
        states = dict(conn.execute("SELECT asset_id, stato FROM catalog_photo_colors").fetchall())
        assert states == {ids[0]: "sicuro", ids[1]: "incerto"}
        assert tidy_readings(conn)["colori_diversi_dal_negozio"] == 0  # gia' riguardate
        assert look_again(conn, lambda *a: 1 / 0, photo)["dettagli_chiamate_secondo_sguardo"] == 0


def test_a_brand_name_repeated_all_over_is_one_logo(shop):
    """Diesel S-Kinny: "DIESEL" nero su nero su tutta la camicia. Chi aveva risposto "non c'e'" si richiede una volta."""
    from trovai_pipeline.catalog_facets import product_photos

    with connect_database(shop) as conn:
        pid = conn.execute("SELECT id FROM catalog_products WHERE source_title LIKE '%Due%'").fetchone()[0]
        conn.execute("INSERT INTO catalog_product_features (product_id, feature, source, confidence) "
                     "VALUES (?, 'con logo', 'gemini', 'alta') ON CONFLICT DO NOTHING", (pid,))
        conn.execute("INSERT INTO catalog_graphic_rechecks (product_id, firma, trovate) VALUES (?, ?, 0)",
                     (pid, product_photos(conn)[pid][1]))  # domanda vecchia
        asked = []

        def generate(prompt, images):
            asked.append(prompt)
            return json.dumps([{"id": str(i["id"]), "capo": [{"foto": 1, "riquadro": [100, 100, 900, 900]}], "stampe": [
                {"del_marchio": True, "testo": "DIESEL", "tecnica": "tessuta", "posizione": "fronte intero",
                 "grandezza": "grande", "colori": ["nero"], "foto": 1, "riquadro": [150, 120, 880, 880],
                 "descrizione": "DIESEL ripetuto in diagonale", "resa": "piatta", "piu_elementi": False,
                 "logo_modificato": False, "confidenza_colori": 95}]}
                for i in json.loads(prompt[prompt.rindex("\n[") + 1:])])

        assert recover_graphics(conn, generate, photo, products=[pid])["grafiche_recuperate"] == 1
        assert "ripetuto su tutto il capo" in asked[0]
        assert conn.execute("SELECT posizione, grandezza_misurata, colori FROM catalog_product_logos WHERE product_id = ?",
                            (pid,)).fetchall() == [("fronte intero", "logo grande", ["nero"])]
        assert conn.execute("SELECT serve FROM catalog_deep_analysis WHERE product_id = ?", (pid,)).fetchone()[0] is False
        assert recover_graphics(conn, lambda *a: 1 / 0, photo, products=[pid])["chiamate_grafiche"] == 0
