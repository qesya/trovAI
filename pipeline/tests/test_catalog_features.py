"""Caratteristiche e stili: tabella delle voci, testo, foto, Gemini solo per le voci nuove."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import query
from test_visual_enrichment import FakeGemini, profile
from trovai_pipeline import awin_sync
from trovai_pipeline.catalog_features import (
    check_shop_against_photo,
    text_photo_doubts,
    DEFAULT_FEATURE_GROUPS,
    DEFAULT_VOCABULARY,
    apply_feature_rules,
    data_features,
    default_category_terms,
    default_entries,
    enrich_features_with_gemini,
    merge_proposals,
    conflict_verdict,
    photo_conflicts,
    photo_only_performances,
    photo_description,
    photo_features,
    proposed_features,
    term_regex,
    feature_prompt,
    text_features,
    verified_features,
    verified_with_source,
)
from trovai_pipeline.database import connect_database
from trovai_pipeline.visual_enrichment import enrich_catalog_images

ENTRIES = default_entries()


def test_term_syntax():
    assert term_regex("resistent* all'acqua") == "resistent[a-z0-9]* all acqua"
    assert term_regex("GORE-TEX") == "gore tex"


@pytest.mark.parametrize("text, expected", [
    ("Sneakers Guide TR GTX con membrana GORE-TEX", ["impermeabile"]),          # anche implicito
    ("Giacca con imbottitura Thinsulate e cappuccio staccabile", ["termico", "imbottito", "cappuccio"]),
    ("Felpa full zip in cotone stretch", ["elasticizzato", "zip"]),
    ("Mocassino in pelle con suola in gomma", []),                                 # la suola non basta
    ("Giacca idrorepellente", []),
    ("Scarpa non impermeabile, senza lacci", []),                                  # negazioni
])
def test_text_features_only_declared(text, expected):
    assert sorted(text_features(text, ENTRIES)) == sorted(expected)


def test_photo_tags_become_features_and_styles():
    tags = {
        "tipo_articolo": "felpa con cappuccio", "fantasia": "righe", "finiture": ["a coste"],
        "dettagli": [{"tipo": "zip frontale"}, {"tipo": "tasca a marsupio"}], "forma": ["collo alto"],
        "stile": ["sportivo", "casual"], "stagione": ["inverno"],
    }
    assert sorted(photo_features(tags, ENTRIES)) == sorted(
        ["cappuccio", "a righe", "zip", "tasche", "collo alto", "sportivo", "invernale", "tessuto a coste"])
    assert photo_features(json.dumps({"stile": ["elegante"]}), ENTRIES) == ["elegante"]
    assert photo_features(None, ENTRIES) == []


def test_catalogue_data_proofs():
    # Uno stivale di gomma e' impermeabile anche se il negozio non lo scrive; una ciabatta di gomma no.
    assert data_features({"material": ["gomma"], "sottocategoria": "stivali"}, ENTRIES) == ["impermeabile"]
    assert data_features({"material": ["pelle, gomma"], "sottocategoria": "stivali"}, ENTRIES) == ["impermeabile"]
    assert data_features({"material": ["gomma"], "sottocategoria": "ciabatte"}, ENTRIES) == []
    assert data_features({"material": [None], "sottocategoria": "stivali"}, ENTRIES) == []


def test_photo_padding_needs_a_clear_sign():
    # "imbottito" tra le finiture compare anche per una fodera in pelliccia: non basta.
    assert photo_features({"finiture": ["scamosciato", "imbottito"]}, ENTRIES) == []
    assert photo_features({"finiture": ["puffer"]}, ENTRIES) == ["imbottito"]
    # Trapuntato e' una voce a parte (una borsa trapuntata non e' imbottita).
    assert photo_features({"finiture": ["trapuntato"]}, ENTRIES) == ["trapuntato"]


def test_gemini_answer_needs_evidence():
    text = "Stivale da pioggia interamente in gomma. Fodera traspirante."
    answer = [
        {"value": "impermeabile", "evidence": "Stivale da pioggia interamente in gomma", "certainty": "alta"},
        {"value": "termico", "evidence": "isolamento termico", "certainty": "alta"},    # frase non nel testo
        {"value": "antivento", "evidence": "Stivale da pioggia", "certainty": "media"},  # certezza non alta
        {"value": "magico", "evidence": "Stivale", "certainty": "alta"},                # fuori lista
    ]
    allowed = {"impermeabile", "termico", "antivento"}
    assert verified_features(answer, text, allowed) == ["impermeabile"]


def test_every_feature_has_a_group():
    groups = {g["gruppo"] for g in DEFAULT_FEATURE_GROUPS}
    features = [r for r in DEFAULT_VOCABULARY if r["kind"] == "caratteristica"]
    assert all(r["gruppo"] in groups for r in features)
    by_group = {r["key"]: r["gruppo"] for r in features}
    assert by_group["girocollo"] == by_group["cappuccio"] == "collo"
    assert by_group["maniche corte"] == "maniche" and by_group["impermeabile"] == "prestazioni"


@pytest.mark.parametrize("text, expected", [
    ("Felpa girocollo in cotone", ["girocollo"]),
    ("T-shirt crew neck a maniche corte", ["girocollo", "maniche corte"]),
    ("Gilet smanicato oversize", ["senza maniche", "oversize"]),
    ("Abito midi a pois", ["midi", "a pois"]),
    ("Maglia senza maniche", ["senza maniche"]),       # "senza" qui non e' una negazione da saltare
    ("Jeans slim fit a vita bassa", ["slim", "vita bassa"]),
])
def test_new_entries_from_the_text(text, expected):
    assert set(expected) <= set(text_features(text, ENTRIES))


def test_photo_proof_only_for_features_you_can_see():
    text = "Felpa basic in cotone\nFOTO: felpa; girocollo; maniche lunghe"
    answer = [
        {"value": "girocollo", "evidence": "girocollo", "certainty": "alta"},
        {"value": "impermeabile", "evidence": "maniche lunghe", "certainty": "alta"},  # dalla foto non si vede
    ]
    assert verified_features(answer, text, {"girocollo", "impermeabile"}, {"girocollo"}) == ["girocollo"]
    # Senza il permesso della foto, la prova nella riga FOTO non basta.
    assert verified_features(answer, text, {"girocollo"}) == []


def test_photo_description_without_repeats():
    tags = [{"tipo_articolo": "felpa", "forma": ["girocollo", "maniche lunghe"]},
            {"tipo_articolo": "Felpa", "forma": ["girocollo"], "dettagli": [{"tipo": "coulisse"}]}]
    assert photo_description(tags) == "felpa; girocollo; maniche lunghe; coulisse"


def test_proposals_need_proof_and_a_short_name():
    text = "Gonna con spacco laterale e polsini a costine\nFOTO: gonna"
    answer = [
        {"nome": "Spacco laterale", "sinonimi": ["side slit", "spacco"], "gruppo": "dettagli",
         "evidence": "spacco laterale"},
        {"nome": "polsini a costine", "sinonimi": [], "gruppo": "inventato", "evidence": "polsini a costine"},
        {"nome": "tasca segreta", "sinonimi": [], "gruppo": "dettagli", "evidence": "tasca segreta"},  # non nel testo
        {"nome": "colore rosso", "sinonimi": [], "gruppo": "fantasia", "evidence": "gonna"},             # un colore
    ]
    found = proposed_features(answer, text, ["dettagli", "collo"])
    assert found == [
        {"name": "spacco laterale", "synonyms": ["side slit", "spacco"], "gruppo": "dettagli"},
        {"name": "polsini a costine", "synonyms": [], "gruppo": "dettagli"},  # gruppo sconosciuto -> dettagli
    ]


def test_proposals_with_shared_synonyms_are_one_feature():
    merged = merge_proposals([
        (1, "spacco laterale", ["side slit"], "dettagli"),
        (2, "side slit", [], "dettagli"),
        (3, "spacco laterale", [], "dettagli"),
        (4, "polsini a costine", [], "maniche"),
    ])
    assert merged[0] == {"name": "spacco laterale", "synonyms": ["side slit"], "gruppo": "dettagli",
                         "products": [1, 2, 3]}
    assert merged[1]["name"] == "polsini a costine" and merged[1]["products"] == [4]


def test_web_fixture_matches_defaults():
    """Il sito usa la stessa lista nei suoi test: deve restare allineata."""
    fixture = Path(__file__).parents[2] / "web" / "tests" / "fixtures" / "feature-vocabulary.json"
    rows = json.loads(fixture.read_text(encoding="utf-8"))
    assert rows == [{"key": r["key"], "kind": r["kind"], "label": r["label"], "query_terms": r.get("query_terms", []),
                     "opposites": r.get("opposites", []), "simili": r.get("simili", []), "gruppo": r.get("gruppo"),
                     **({"contiene": r["contiene"]} if r.get("contiene") else {})}
                    for r in DEFAULT_VOCABULARY]


@pytest.fixture
def catalog(database, feed, make_row):
    feed([
        # Stesso modello in due colori: solo una riga cita il Gore-Tex.
        make_row(id="g-1", title="Sneakers Guide TR Nero", brand="Saucony", color="nero",
                 description="Membrana GORE-TEX", product_type="scarpe", image_link="https://x.example/g1.jpg"),
        make_row(id="g-2", title="Sneakers Guide TR Blu", brand="Saucony", color="blu",
                 description="", product_type="scarpe", image_link="https://x.example/g2.jpg"),
        make_row(id="m-1", title="Mocassini Aven", brand="Clarks", description="Pelle, suola in gomma",
                 product_type="scarpe", image_link="https://x.example/m1.jpg"),
        make_row(id="r-1", title="Stivale Rainy", brand="Hunter", description="x", material="gomma",
                 product_type="scarpe", image_link="https://x.example/r1.jpg"),
        make_row(id="s-1", title="Stivale Downpour", brand="Hunter",
                 description="Stivale realizzato interamente in gomma naturale", product_type="scarpe",
                 image_link="https://x.example/s1.jpg"),
    ])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    return database


def run(database, sql):
    with connect_database(database) as conn:
        conn.execute(sql)


def by_offer(database, column):
    return dict(query(database, f"SELECT merchant_product_id, {column} FROM catalog_search"))


def test_rules_text_and_photo_in_the_view(catalog):
    with connect_database(catalog) as conn:
        enrich_catalog_images(conn, FakeGemini(profile(
            sottocategoria="sneakers", colori_secondari=[], stile=["sportivo"],
            dettagli=[{"tipo": "lacci", "colore": "nero", "posizione": "tomaia"}])).clients(), embeddings=False)
        stats = apply_feature_rules(conn)
    assert stats["caratteristiche_dalle_foto"] > 0
    features, styles = by_offer(catalog, "features"), by_offer(catalog, "styles")
    # Il Gore-Tex dichiarato su un colore vale per tutto il modello.
    assert "impermeabile" in features["g-1"] and "impermeabile" in features["g-2"]
    assert "impermeabile" not in features["m-1"]
    assert "lacci" in features["m-1"] and styles["m-1"] == ["sportivo"]
    # Stivale di gomma senza descrizione: impermeabile dai dati del catalogo.
    assert "impermeabile" in features["r-1"] and stats["caratteristiche_dai_dati"] >= 1
    # Una voce disattivata sparisce dalla vista, senza ricalcolare nulla.
    run(catalog, "UPDATE feature_vocabulary SET enabled = FALSE WHERE key = 'lacci'")
    assert "lacci" not in by_offer(catalog, "features")["m-1"]


def test_vocabulary_defaults_update_but_user_rows_stay(catalog):
    run(catalog, "UPDATE feature_vocabulary SET label = 'vecchio' WHERE key = 'zip'")
    run(catalog, "INSERT INTO feature_vocabulary (key, kind, label, sources, text_terms) "
                   "VALUES ('spacco', 'caratteristica', 'con spacco', ARRAY['testo'], ARRAY['spacco'])")
    run(catalog, "UPDATE feature_vocabulary SET label = 'mio', origin = 'utente' WHERE key = 'lacci'")
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    labels = dict(query(catalog, "SELECT key, label FROM feature_vocabulary WHERE key IN ('zip', 'lacci', 'spacco')"))
    assert labels == {"zip": "con zip", "lacci": "mio", "spacco": "con spacco"}


def test_gemini_reads_only_new_entries(catalog):
    prompts: list[str] = []

    def generate(prompt: str) -> str:
        prompts.append(prompt)
        ids = [item["id"] for item in json.loads(prompt[prompt.rindex("\n[") + 1:])]
        replies = []
        for product_id in ids:
            text = query(catalog, f"SELECT description FROM catalog_products WHERE id = {product_id}")[0][0] or ""
            features = [{"value": "impermeabile", "evidence": "realizzato interamente in gomma", "certainty": "alta"}] \
                if "interamente in gomma" in text else []
            replies.append({"id": product_id, "features": features})
        return json.dumps(replies)

    with connect_database(catalog) as conn:
        apply_feature_rules(conn)
        first = enrich_features_with_gemini(conn, generate)
    assert first.prodotti_controllati == 4 and first.caratteristiche_trovate == 1
    assert "impermeabile" in by_offer(catalog, "features")["s-1"]
    # Nessuna voce nuova: nessuna chiamata.
    with connect_database(catalog) as conn:
        again = enrich_features_with_gemini(conn, generate)
    assert len(prompts) == 1 and again.prodotti_controllati == 0
    # Una voce nuova: Gemini legge di nuovo, ma chiede solo quella.
    run(catalog, "INSERT INTO feature_vocabulary (key, kind, label, sources, text_terms, guidance) VALUES "
                   "('vegano', 'caratteristica', 'vegano', ARRAY['testo'], ARRAY['vegan*'], 'senza materiali animali')")
    with connect_database(catalog) as conn:
        enrich_features_with_gemini(conn, generate)
    assert len(prompts) == 2 and "- vegano (" in prompts[1] and "- impermeabile (" not in prompts[1]
    # Le regole rifatte non cancellano cio' che ha trovato Gemini.
    with connect_database(catalog) as conn:
        apply_feature_rules(conn)
    assert "impermeabile" in by_offer(catalog, "features")["s-1"]


def test_gemini_proposals_enter_the_list_after_three_products(catalog):
    def generate(prompt: str) -> str:
        assert "CARATTERISTICHE NUOVE" in prompt and "collo" in prompt
        ids = [item["id"] for item in json.loads(prompt[prompt.rindex("\n[") + 1:])]
        replies = []
        for product_id in ids:
            title = query(catalog, f"SELECT source_title FROM catalog_products WHERE id = {product_id}")[0][0]
            nuove = [{"nome": "punta rinforzata", "sinonimi": ["reinforced toe"], "gruppo": "dettagli",
                      "evidence": title}]
            if "Rainy" in title:  # gia' nella lista con un sinonimo: mai un doppione
                nuove.append({"nome": "lacci elastici", "sinonimi": ["lacci"], "gruppo": "chiusura", "evidence": title})
            replies.append({"id": product_id, "features": [], "nuove": nuove})
        return json.dumps(replies)

    with connect_database(catalog) as conn:
        apply_feature_rules(conn)
        stats = enrich_features_with_gemini(conn, generate)
    assert stats.voci_aggiunte == 1 and stats.proposte_nuove >= 4
    row = query(catalog, "SELECT origin, gruppo, query_terms FROM feature_vocabulary WHERE key = 'punta rinforzata'")
    assert row == [("gemini", "dettagli", ["punta rinforzata", "reinforced toe"])]
    assert not query(catalog, "SELECT 1 FROM feature_vocabulary WHERE key = 'lacci elastici'")
    assert "punta rinforzata" in by_offer(catalog, "features")["s-1"]
    # La voce promossa non fa rileggere i prodotti gia' letti: nessuna chiamata in piu'.
    assert stats.voci_di_gemini_senza_rilettura == stats.prodotti_controllati

    def no_call(prompt: str) -> str:
        raise AssertionError("Gemini non deve rileggere per una voce promossa")

    with connect_database(catalog) as conn:
        again = enrich_features_with_gemini(conn, no_call)
    assert again.prodotti_controllati == 0
    # Un prodotto cambiato si rilegge come sempre, voce promossa compresa.
    prompts: list[str] = []

    def reread(prompt: str) -> str:
        prompts.append(prompt)
        return generate(prompt)

    run(catalog, "UPDATE catalog_products SET description = 'Stivale in gomma, punta rinforzata' "
                 "WHERE source_title = 'Stivale Downpour'")
    with connect_database(catalog) as conn:
        changed = enrich_features_with_gemini(conn, reread)
    assert changed.prodotti_controllati == 1 and "- punta rinforzata (" in prompts[0]
    # Le proposte non salvano la frase di prova.
    columns = [r[0] for r in query(catalog, "SELECT column_name FROM information_schema.columns "
                                            "WHERE table_name = 'feature_proposals' AND table_schema = current_schema()")]
    assert "evidence" not in columns
    groups = dict(query(catalog, "SELECT gruppo, alternative FROM feature_groups"))
    assert groups["collo"] is True and groups["dettagli"] is False


def test_proposals_wait_across_runs_and_earlier_products_keep_the_voice(catalog):
    # Prima esecuzione: la proposta arriva su 2 prodotti soli (sotto la soglia di 3).
    proposing = {"Stivale Rainy", "Stivale Downpour"}

    def generate(prompt: str) -> str:
        ids = [item["id"] for item in json.loads(prompt[prompt.rindex("\n[") + 1:])]
        replies = []
        for product_id in ids:
            title = query(catalog, f"SELECT source_title FROM catalog_products WHERE id = {product_id}")[0][0]
            nuove = [{"nome": "punta rinforzata", "sinonimi": [], "gruppo": "dettagli", "evidence": title}] \
                if title in proposing else []
            replies.append({"id": product_id, "features": [], "nuove": nuove})
        return json.dumps(replies)

    with connect_database(catalog) as conn:
        apply_feature_rules(conn)
        first = enrich_features_with_gemini(conn, generate)
    assert first.voci_aggiunte == 0
    # In attesa: le proposte restano salvate, non si perdono.
    waiting = query(catalog, "SELECT COUNT(DISTINCT product_id) FROM feature_proposals WHERE term = 'punta rinforzata'")
    assert waiting == [(2,)]
    # Piu' avanti un terzo prodotto (testo cambiato, quindi riletto) mostra la stessa voce.
    proposing.add("Mocassini Aven")
    run(catalog, "UPDATE catalog_products SET description = 'Pelle, punta rinforzata' WHERE source_title = 'Mocassini Aven'")
    with connect_database(catalog) as conn:
        second = enrich_features_with_gemini(conn, generate)
    assert second.voci_aggiunte == 1 and second.prodotti_controllati == 1
    # La voce entra e vale per tutti e tre, compresi i due della prima esecuzione.
    with_voice = {r[0] for r in query(catalog, "SELECT products.source_title FROM catalog_product_features AS f "
                                               "JOIN catalog_products AS products ON products.id = f.product_id "
                                               "WHERE f.feature = 'punta rinforzata'")}
    assert with_voice == {"Stivale Rainy", "Stivale Downpour", "Mocassini Aven"}


def test_gemini_sees_the_photo_description(catalog):
    prompts: list[str] = []

    def generate(prompt: str) -> str:
        prompts.append(prompt)
        ids = [item["id"] for item in json.loads(prompt[prompt.rindex("\n[") + 1:])]
        return json.dumps([{"id": i, "features": [{"value": "girocollo", "evidence": "girocollo",
                                                    "certainty": "alta"}]} for i in ids])

    with connect_database(catalog) as conn:
        enrich_catalog_images(conn, FakeGemini(profile(
            sottocategoria="sneakers", colori_secondari=[], forma=["girocollo"])).clients(), embeddings=False)
        apply_feature_rules(conn)
        enrich_features_with_gemini(conn, generate)
    assert "FOTO: " in prompts[0]
    # La prova sta solo nella riga FOTO: vale per i prodotti con la foto letta.
    with_photo = {r[0] for r in query(catalog, "SELECT product_id FROM catalog_product_features "
                                               "WHERE feature = 'girocollo' AND source = 'gemini'")}
    assert with_photo


def test_category_terms_from_the_pipeline_rules():
    terms = {row["term"]: row for row in default_category_terms()}
    # Nomi usati dalla pipeline per classificare i prodotti.
    assert terms["polo"]["sottocategoria"] == "polo"
    assert terms["scarpe da barca"]["sottocategoria"] == "scarpe da barca"
    assert terms["t shirt"]["sottocategoria"] == "magliette"
    # Parole che indicano categoria piu' caratteristica, o una tipologia intera.
    assert terms["piumino"] == {"term": "piumino", "sottocategoria": None, "product_type": "abbigliamento",
                                "features": ["imbottito"]}
    assert terms["dolcevita"]["features"] == ["collo alto"]
    assert terms["stivali di gomma"] == {"term": "stivali di gomma", "sottocategoria": "stivali",
                                         "product_type": "scarpe", "features": ["impermeabile"]}
    assert terms["scarpe"]["sottocategoria"] is None and terms["scarpe"]["product_type"] == "scarpe"
    # Le caratteristiche citate esistono nella lista.
    keys = {row["key"] for row in DEFAULT_VOCABULARY}
    assert {f for row in terms.values() for f in row["features"]} <= keys


def test_web_category_fixture_matches_defaults():
    """Il sito usa gli stessi nomi nei suoi test: devono restare allineati."""
    fixture = Path(__file__).parents[2] / "web" / "tests" / "fixtures" / "category-vocabulary.json"
    assert json.loads(fixture.read_text(encoding="utf-8")) == default_category_terms()


def test_category_vocabulary_keeps_user_rows(catalog):
    run(catalog, "UPDATE category_vocabulary SET sottocategoria = 'vecchio' WHERE term = 'polo'")
    run(catalog, "INSERT INTO category_vocabulary (term, sottocategoria) VALUES ('kway', 'giacche')")
    run(catalog, "UPDATE category_vocabulary SET sottocategoria = 'gilet', origin = 'utente' WHERE term = 'giubbino'")
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    rows = dict(query(catalog, "SELECT term, sottocategoria FROM category_vocabulary "
                               "WHERE term IN ('polo', 'kway', 'giubbino')"))
    assert rows == {"polo": "polo", "kway": "giacche", "giubbino": "gilet"}


def test_full_pass_with_gemini_reads_facets_with_photos_not_the_old_occasions(catalog, monkeypatch):
    """Il sito usa l'albero delle facce: le vecchie occasioni non si chiedono piu' a Gemini."""
    from trovai_pipeline import catalog_facets, catalog_features, catalog_occasions, image_embeddings
    from trovai_pipeline.catalog_features import enrich_features

    def old_occasions(*args, **kwargs):
        raise AssertionError("le vecchie occasioni non devono essere lette")

    seen: dict[str, object] = {}

    def facets(conn, generate, **kwargs):
        seen.update(kwargs)
        return {"facce_prodotti_letti": 0}

    monkeypatch.setattr(awin_sync, "feed_enrichment_settings", lambda secrets: ("chiave", "modello"))
    monkeypatch.setattr(catalog_features, "gemini_generate", lambda key, model: lambda prompt, images=(): "[]")
    monkeypatch.setattr(catalog_features, "gemini_generate_feature_check", lambda key, model: lambda p, images=(): "[]")
    monkeypatch.setattr(catalog_occasions, "enrich_occasions", old_occasions)
    monkeypatch.setattr(catalog_occasions, "gemini_generate_occasions", lambda key, model, review=False: lambda p: "[]")
    monkeypatch.setattr(catalog_facets, "gemini_generate_facets", lambda key, model: lambda prompt, images=(): "[]")
    monkeypatch.setattr(catalog_facets, "enrich_facets", facets)
    result = enrich_features(apply=True)
    assert result["facce_prodotti_letti"] == 0
    # Le facce si leggono con la foto vera e con il controllo dei vettori.
    assert seen["download"] is image_embeddings.download_image and seen["review_generate"] is not None



def test_solo_falliti_skips_whole_catalog_passes(catalog, monkeypatch):
    """--solo-falliti: si rifanno solo i prodotti falliti; niente marche, tipi di articolo,
    ricontrolli sulle foto, stili vicini ne' etichette sospette su tutto il catalogo."""
    from trovai_pipeline import (brand_symbols, catalog_facets, catalog_features, catalog_occasions, catalog_prints,
                                 logo_sizes, pipeline_state)
    from trovai_pipeline.catalog_features import enrich_features

    def must_not_run(name):
        def run(*args, **kwargs):
            raise AssertionError(f"{name} non deve girare con --solo-falliti")
        return run

    seen: dict[str, object] = {}

    def facets(conn, generate, **kwargs):
        seen.update(kwargs)
        return {"facce_prodotti_letti": 0}

    monkeypatch.setattr(awin_sync, "feed_enrichment_settings", lambda secrets: ("chiave", "modello"))
    monkeypatch.setattr(catalog_features, "gemini_generate", lambda key, model: lambda prompt, images=(): "[]")
    monkeypatch.setattr(catalog_features, "gemini_generate_feature_check", lambda key, model: lambda p, images=(): "[]")
    monkeypatch.setattr(catalog_occasions, "gemini_generate_occasions", lambda key, model, review=False: lambda p: "[]")
    monkeypatch.setattr(catalog_facets, "gemini_generate_facets", lambda key, model: lambda prompt, images=(): "[]")
    monkeypatch.setattr(catalog_facets, "enrich_facets", facets)
    monkeypatch.setattr(brand_symbols, "find_brand_symbols", must_not_run("la ricerca delle marche"))
    rules_only = logo_sizes.classify_new_types

    def classify(conn, generate):  # le regole senza Gemini si', la chiamata a Gemini no
        if generate is not None:
            raise AssertionError("la classificazione dei tipi con Gemini non deve girare con --solo-falliti")
        return rules_only(conn, None)

    monkeypatch.setattr(logo_sizes, "classify_new_types", classify)
    monkeypatch.setattr(catalog_features, "check_shop_against_photo", must_not_run("il ricontrollo sulle foto"))
    monkeypatch.setattr(catalog_prints, "check_logo_colors", must_not_run("il colore dei loghi"))
    pipeline_state.set_only_failed(True)
    try:
        enrich_features(apply=True)
    finally:
        pipeline_state.set_only_failed(False)
    assert seen["review_generate"] is None and seen["similar_generate"] is None


# --- Foto vera e contrasti con il negozio -------------------------------------------------


def test_photo_source_only_with_the_real_photo_and_visible_features():
    answer = [{"value": "cappuccio", "fonte": "foto", "evidence": "cappuccio con coulisse", "certainty": "alta"},
              {"value": "impermeabile", "fonte": "foto", "evidence": "sembra impermeabile", "certainty": "alta"},
              {"value": "girocollo", "fonte": "foto", "evidence": "collo tondo", "certainty": "media"}]
    allowed = {"cappuccio", "impermeabile", "girocollo"}
    visible = {"cappuccio", "girocollo"}
    assert verified_with_source(answer, "Felpa basic", allowed, visible, photo_seen=True) == [("cappuccio", "foto")]
    # Senza la foto vera la stessa risposta non vale (nessuna parola da ritrovare nel testo).
    assert verified_with_source(answer, "Felpa basic", allowed, visible) == []
    # Parole ritrovate nel testo: fonte testo, anche se Gemini scrive "foto".
    text = [{"value": "girocollo", "fonte": "foto", "evidence": "girocollo", "certainty": "alta"}]
    assert verified_with_source(text, "Felpa girocollo", allowed, visible, photo_seen=True) == [("girocollo", "testo")]


def test_conflicts_only_inside_alternative_groups():
    group_of = {"cappuccio": "collo", "girocollo": "collo", "zip": "chiusura", "tasche": "dettagli",
                "coulisse": "dettagli"}
    alternative = ["collo", "chiusura"]
    assert photo_conflicts(["cappuccio"], ["girocollo", "zip"], group_of, alternative) == [("cappuccio", "girocollo")]
    assert photo_conflicts(["cappuccio"], ["cappuccio"], group_of, alternative) == []
    assert photo_conflicts(["coulisse"], ["tasche"], group_of, alternative) == []  # i dettagli si sommano


@pytest.mark.parametrize("answer, verdict", [
    ([{"value": "cappuccio", "presente": True, "certainty": "alta"},
      {"value": "girocollo", "presente": False, "certainty": "alta"}], "gemini"),
    ([{"value": "cappuccio", "presente": True, "certainty": "alta"},
      {"value": "girocollo", "presente": True, "certainty": "alta"}], "entrambe"),
    ([{"value": "cappuccio", "presente": True, "certainty": "media"},
      {"value": "girocollo", "presente": False, "certainty": "alta"}], "negozio"),
    ([{"value": "cappuccio", "presente": False, "certainty": "alta"}], "negozio"),
    ([{"value": "cappuccio", "presente": True, "certainty": "alta"},
      {"value": "girocollo", "presente": False, "certainty": "bassa"}], "negozio"),
    ("rotto", "negozio"),
    # Confidenza in numeri: da 85 in su vince la foto, sotto resta il negozio.
    ([{"value": "cappuccio", "presente": True, "confidenza": 90},
      {"value": "girocollo", "presente": False, "confidenza": 85}], "gemini"),
    ([{"value": "cappuccio", "presente": True, "confidenza": 90},
      {"value": "girocollo", "presente": False, "confidenza": 84}], "negozio"),
    ([{"value": "cappuccio", "presente": True, "confidenza": 80},
      {"value": "girocollo", "presente": False, "confidenza": 95}], "negozio"),
])
def test_second_reading_verdict(answer, verdict):
    assert conflict_verdict(answer, "cappuccio", "girocollo") == verdict


@pytest.fixture
def sweaters(database, feed, make_row):
    feed([
        make_row(id="f-1", title="Felpa girocollo Basic", brand="Obey", description="Felpa in cotone",
                 product_type="abbigliamento", image_link="https://x.example/f1.jpg"),
        make_row(id="f-2", title="Felpa Logo", brand="Obey", description="Felpa in cotone",
                 product_type="abbigliamento", image_link="https://x.example/f2.jpg"),
    ])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        enrich_catalog_images(conn, FakeGemini(profile(sottocategoria="felpe", colori_secondari=[])).clients(),
                              embeddings=False)
        apply_feature_rules(conn)
        conn.commit()
    return database


def _hood_everywhere(prompt, images=()):
    ids = [item["id"] for item in json.loads(prompt[prompt.rindex("\n[") + 1:])]
    assert images and "FOTO VERA" in prompt
    return json.dumps([{"id": i, "features": [{"value": "cappuccio", "fonte": "foto", "evidence": "cappuccio",
                                                "certainty": "alta"}]} for i in ids])


def _features(database, merchant_id):
    return set(by_offer(database, "features")[merchant_id] or [])


def test_two_equal_readings_beat_the_shop(sweaters):
    checks: list[str] = []

    def second(prompt, images=()):
        checks.append(prompt)
        assert len(images) == 1 and "non hai il testo del negozio" in prompt
        return json.dumps([{"value": "cappuccio", "presente": True, "certainty": "alta"},
                           {"value": "girocollo", "presente": False, "certainty": "alta"}])

    with connect_database(sweaters) as conn:
        stats = enrich_features_with_gemini(conn, _hood_everywhere, download=lambda url: (b"foto", "image/jpeg"),
                                            check_generate=second)
        assert stats.foto_inviate == 2 and stats.contrasti_col_negozio == 1 and stats.vince_gemini == 1
        assert len(checks) == 1  # solo il prodotto in contrasto
        # Le regole gratuite non rimettono la voce del negozio smentita.
        apply_feature_rules(conn)
        conn.commit()
    assert "cappuccio" in _features(sweaters, "f-1") and "girocollo" not in _features(sweaters, "f-1")
    assert "cappuccio" in _features(sweaters, "f-2")
    # Il negozio cambia il testo: la decisione non vale piu'.
    run(sweaters, "UPDATE catalog_products SET source_title = 'Felpa girocollo Basic 2' "
                  "WHERE source_title = 'Felpa girocollo Basic'")
    with connect_database(sweaters) as conn:
        apply_feature_rules(conn)
        conn.commit()
    assert "girocollo" in _features(sweaters, "f-1")


def test_shop_wins_when_the_second_reading_is_unsure(sweaters):
    def unsure(prompt, images=()):
        return json.dumps([{"value": "cappuccio", "presente": True, "certainty": "media"},
                           {"value": "girocollo", "presente": False, "certainty": "alta"}])

    with connect_database(sweaters) as conn:
        stats = enrich_features_with_gemini(conn, _hood_everywhere, download=lambda url: (b"foto", "image/jpeg"),
                                            check_generate=unsure)
        conn.commit()
    assert stats.vince_negozio == 1
    assert "girocollo" in _features(sweaters, "f-1") and "cappuccio" not in _features(sweaters, "f-1")
    assert not query(sweaters, "SELECT 1 FROM catalog_feature_overrides")


def test_photo_not_downloaded_means_read_again_later(sweaters):
    def fail(url):
        raise OSError("offline")

    def text_only(prompt, images=()):
        assert not images
        ids = [item["id"] for item in json.loads(prompt[prompt.rindex("\n[") + 1:])]
        return json.dumps([{"id": i, "features": []} for i in ids])

    with connect_database(sweaters) as conn:
        stats = enrich_features_with_gemini(conn, text_only, download=fail)
        conn.commit()
    assert stats.foto_non_scaricate == 2 and stats.prodotti_controllati == 0
    assert not query(sweaters, "SELECT 1 FROM catalog_feature_checks")



def test_logo_phrases_are_not_a_print():
    entries = default_entries()
    # "piccolo logo stampato" e' un logo, non una stampa o una grafica sul capo.
    assert "con stampa" not in text_features("Felpa nera, piccolo logo stampato sul petto", entries)
    assert "con stampa" not in text_features("Maglietta con stampa del logo", entries)
    # Una stampa vera resta, anche se c'e' anche un logo.
    assert "con stampa" in text_features("Felpa con stampa grafica sulla schiena e logo stampato", entries)
    assert "con stampa" in text_features("T-shirt stampata", entries)


def test_text_photo_doubts_only_when_the_photo_contradicts_the_text():
    group_of = {"cappuccio": "collo", "girocollo": "collo", "tasche": "dettagli", "impermeabile": "prestazioni"}
    alternative = ["collo"]
    visible = ["cappuccio", "girocollo", "tasche", "impermeabile"]
    # Testo: cappuccio, girocollo (dal titolo), tasche, impermeabile. Foto: girocollo.
    pairs, doubts = text_photo_doubts(["cappuccio", "girocollo", "tasche", "impermeabile"], ["girocollo"],
                                      group_of, alternative, visible)
    assert pairs == [("girocollo", "cappuccio")]
    # Le tasche si ricontrollano nella stessa chiamata; una prestazione no (la foto non la vede).
    assert doubts == ["tasche"]
    # Nessun contrasto: niente da ricontrollare, nemmeno le tasche.
    assert text_photo_doubts(["girocollo", "tasche"], ["girocollo"], group_of, alternative, visible) == ([], [])


@pytest.fixture
def wrong_description(database, feed, make_row):
    # Il negozio ha copiato la descrizione di una felpa con cappuccio su una girocollo.
    feed([make_row(id="n-1", title="Diesel Crewneck S-Norm Nera", brand="Diesel",
                   description="Felpa nera con cappuccio, tasca frontale a marsupio, piccolo logo stampato sul petto",
                   product_type="abbigliamento", image_link="https://x.example/n1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        enrich_catalog_images(conn, FakeGemini(profile(
            sottocategoria="felpe", colori_secondari=[], forma=["girocollo", "maniche lunghe"],
            dettagli=[{"tipo": "logo", "colore": "bianco", "posizione": "petto"}])).clients(), embeddings=False)
        apply_feature_rules(conn)
        conn.commit()
    return database


def test_shop_text_checked_against_the_photo_for_every_product(wrong_description):
    assert {"cappuccio", "tasche", "girocollo"} <= _features(wrong_description, "n-1")
    assert "con stampa" not in _features(wrong_description, "n-1")  # "logo stampato"
    calls: list[str] = []

    def photo_only(prompt, images=()):
        calls.append(prompt)
        assert len(images) == 1 and "non hai il testo del negozio" in prompt
        return json.dumps([{"value": "girocollo", "presente": True, "certainty": "alta"},
                           {"value": "cappuccio", "presente": False, "certainty": "alta"},
                           {"value": "tasche", "presente": False, "certainty": "alta"}])

    with connect_database(wrong_description) as conn:
        stats = check_shop_against_photo(conn, photo_only, lambda url: (b"foto", "image/jpeg"))
        apply_feature_rules(conn)  # le regole gratuite non rimettono le voci smentite
        conn.commit()
    assert stats == {"contrasti_testo_foto": 1, "voci_del_negozio_tolte": 2, "controlli_sulla_foto": 1}
    features = _features(wrong_description, "n-1")
    assert "girocollo" in features and "cappuccio" not in features and "tasche" not in features
    # Decisione ricordata: nessuna seconda chiamata finche' il testo non cambia.
    with connect_database(wrong_description) as conn:
        again = check_shop_against_photo(conn, photo_only, lambda url: (b"foto", "image/jpeg"))
        conn.commit()
    assert again["controlli_sulla_foto"] == 0 and len(calls) == 1
    # Cambia la spiegazione di una voce: quella decisione si rifa' (le regole possono essere cambiate).
    with connect_database(wrong_description) as conn:
        conn.execute("UPDATE feature_vocabulary SET guidance = coalesce(guidance, '') || ' Spiegazione nuova.' "
                     "WHERE key = 'cappuccio'")
        third = check_shop_against_photo(conn, photo_only, lambda url: (b"foto", "image/jpeg"))
        conn.commit()
    assert third["controlli_sulla_foto"] == 1 and len(calls) == 2


def test_shop_stays_when_the_photo_reading_is_unsure(wrong_description):
    def unsure(prompt, images=()):
        return json.dumps([{"value": "girocollo", "presente": True, "certainty": "alta"},
                           {"value": "cappuccio", "presente": False, "certainty": "media"},
                           {"value": "tasche", "presente": False, "certainty": "bassa"}])

    with connect_database(wrong_description) as conn:
        stats = check_shop_against_photo(conn, unsure, lambda url: (b"foto", "image/jpeg"))
        conn.commit()
    assert stats["voci_del_negozio_tolte"] == 0
    assert {"cappuccio", "tasche"} <= _features(wrong_description, "n-1")


# --- Prestazioni implicite: materiali e foto ------------------------------------------------


def test_performance_from_photo_only_is_probable():
    answer = [{"value": "impermeabile", "fonte": "foto", "evidence": "giacca cerata lucida", "certainty": "alta"},
              {"value": "termico", "fonte": "foto", "evidence": "imbottitura spessa", "certainty": "media"},
              {"value": "antivento", "fonte": "foto", "evidence": "forse", "certainty": "bassa"},
              {"value": "cappuccio", "fonte": "foto", "evidence": "cappuccio", "certainty": "alta"}]
    allowed = {"impermeabile", "termico", "antivento", "cappuccio"}
    assert photo_only_performances(answer, allowed, {"cappuccio"}, []) == [("impermeabile", "buona"), ("termico", "media")]
    # Gia' provata dal feed: resta "alta", niente doppione incerto.
    assert photo_only_performances(answer, allowed, {"cappuccio"}, ["impermeabile"]) == [("termico", "media")]


@pytest.fixture
def jackets(database, feed, make_row):
    feed([
        make_row(id="j-1", title="Giacca Rain", brand="K-Way", description="Giacca leggera", material="gomma",
                 product_type="abbigliamento", image_link="https://x.example/j1.jpg"),
        make_row(id="j-2", title="Giacca Field", brand="Barbour", description="Giacca da campagna",
                 product_type="abbigliamento", image_link="https://x.example/j2.jpg"),
    ])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        enrich_catalog_images(conn, FakeGemini(profile(sottocategoria="giacche", colori_secondari=[])).clients(),
                              embeddings=False)
        apply_feature_rules(conn)
        conn.commit()
    return database


def test_waterproof_from_materials_or_only_from_the_photo(jackets):
    prompts: list[str] = []
    titles = dict(query(jackets, "SELECT id::text, source_title FROM catalog_products"))

    def generate(prompt, images=()):
        prompts.append(prompt)
        ids = [item["id"] for item in json.loads(prompt[prompt.rindex("\n[") + 1:])]
        answer = []
        for i in ids:
            if "Rain" in titles[i]:  # il materiale lo dice: prova nel feed
                answer.append({"id": i, "features": [{"value": "impermeabile", "fonte": "testo", "evidence": "gomma",
                                                      "certainty": "alta"}]})
            else:  # nel feed niente: solo la foto
                answer.append({"id": i, "features": [{"value": "impermeabile", "fonte": "foto",
                                                      "evidence": "cotone cerato lucido", "certainty": "alta"}]})
        return json.dumps(answer)

    with connect_database(jackets) as conn:
        stats = enrich_features_with_gemini(conn, generate, download=lambda url: (b"foto", "image/jpeg"))
        conn.commit()
    assert "MATERIALI: gomma" in prompts[0]
    # Il materiale riempito dalla foto (denim della foto finta) non e' una prova del negozio.
    assert "MATERIALI: denim" not in prompts[0]
    assert stats.prestazioni_solo_dalla_foto == 1
    confidence = by_offer(jackets, "feature_confidence")
    assert confidence["j-1"]["impermeabile"] == "alta"
    assert confidence["j-2"]["impermeabile"] == "buona"
    # Il filtro le trova entrambe: l'ordine (prima le sicure) lo decide il sito.
    assert "impermeabile" in by_offer(jackets, "features")["j-2"]


def test_eval_checks_report_reads_everything(jackets):
    from trovai_pipeline.eval_checks import report

    def generate(prompt, images=()):
        ids = [item["id"] for item in json.loads(prompt[prompt.rindex("\n[") + 1:])]
        return json.dumps([{"id": i, "features": [{"value": "impermeabile", "fonte": "foto", "evidence": "cerata",
                                                    "certainty": "media"}],
                            "nuove": [{"nome": "spacco laterale", "sinonimi": [], "gruppo": "dettagli",
                                       "evidence": "Giacca"}]} for i in ids])

    lines: list[str] = []
    with connect_database(jackets) as conn:
        enrich_features_with_gemini(conn, generate, download=lambda url: (b"foto", "image/jpeg"))
        conn.commit()
        report(conn, lines.append)
    text = "\n".join(lines)
    assert "== Caratteristiche per gruppo" in text
    assert "== Foto lette da Gemini: originali, ridotte, miniature" in text
    assert "Giacca Field: impermeabile (media)" in text
    assert "spacco laterale [dettagli]: 2 prodotti" in text
    assert "Prodotti non ancora letti da Gemini per le caratteristiche\n  0" in text


def test_eval_checks_exports_the_catalog_without_vectors(jackets):
    from trovai_pipeline.eval_checks import export_catalog

    with connect_database(jackets) as conn:
        conn.execute("INSERT INTO catalog_product_features (product_id, feature, source, confidence) "
                     "SELECT id, 'impermeabile', 'foto', 'alta' FROM catalog_products WHERE source_title = 'Giacca Rain'")
        data = export_catalog(conn)
        conn.rollback()
    offers = {o["title"]: o for o in data["offerte"]}
    assert set(offers) == {"Giacca Rain", "Giacca Field"}
    rain = offers["Giacca Rain"]
    assert rain["brand"].lower() == "k-way"
    features = {f["feature"]: f for f in rain["prodotto"]["catalog_product_features"]}
    assert {"source": "foto", "confidence": "alta"}.items() <= features["impermeabile"].items()
    assert not any("embedding" in key for offer in data["offerte"] for key in offer)
    import json as _json
    _json.dumps(data, default=str)  # si salva in JSON


def test_heavy_photos_are_shrunk_and_counted(jackets):
    import io
    import os

    from PIL import Image

    out = io.BytesIO()
    Image.frombytes("RGB", (2400, 1800), os.urandom(2400 * 1800 * 3)).save(out, format="PNG")
    big = out.getvalue()
    sizes: list[int] = []

    def generate(prompt, images=()):
        sizes.extend(len(data) for _, data, _ in images)
        ids = [item["id"] for item in json.loads(prompt[prompt.rindex("\n[") + 1:])]
        return json.dumps([{"id": i, "features": []} for i in ids])

    with connect_database(jackets) as conn:
        stats = enrich_features_with_gemini(conn, generate, download=lambda url: (big, "image/png"))
        conn.commit()
    assert stats.foto_ridotte == 2 and stats.foto_in_miniatura == 0
    assert sizes and max(sizes) <= 4_000_000


# --- Regole generali: voci che si escludono, nomi generici, sinonimi della stessa parte ----

from trovai_pipeline import catalog_features as cf  # noqa: E402

GROUP_OF = {"oversize": "vestibilita", "regular": "vestibilita", "cappuccio": "collo", "collo alto": "collo",
            "tinta unita": "fantasia", "con stampa": "fantasia", "a righe": "fantasia", "a quadri": "fantasia",
            "zip": "chiusura", "bottoni": "chiusura"}
EXCLUSIVE = ["collo", "vestibilita"]
IN_GROUP = {"cappuccio": "si_somma", "tinta unita": "esclusiva", "con stampa": "si_somma"}


@pytest.mark.parametrize("found, losers", [
    # Il negozio dice boxy (oversize), i tag della foto regular: vince il negozio.
    ({"oversize": [("testo", "alta")], "regular": [("foto", "alta")]}, {"regular"}),
    # Stessa forza: non si sa quale sia giusta, restano tutte e due.
    ({"oversize": [("foto", "alta")], "regular": [("foto", "alta")]}, set()),
    # A parita' di prova piu' forte, vince chi ha piu' fonti.
    ({"oversize": [("gemini", "alta"), ("foto", "alta")], "regular": [("gemini", "alta")]}, {"regular"}),
    # Il cappuccio si somma al collo alto se anche il collo alto ha una prova forte...
    ({"cappuccio": [("testo", "alta")], "collo alto": [("gemini", "alta")]}, set()),
    # ...ma non se il collo alto e' solo un tag della foto (la felpa con cappuccio).
    ({"cappuccio": [("testo", "alta"), ("gemini", "alta")], "collo alto": [("foto", "alta")]}, {"collo alto"}),
    # Tinta unita esclude le fantasie del tessuto...
    ({"tinta unita": [("foto", "alta"), ("gemini", "alta")], "a righe": [("foto", "alta")]}, {"a righe"}),
    # ...ma non una stampa sopra: felpa nera con il cavallo stampato (anche se la stampa e' solo in foto).
    ({"tinta unita": [("foto", "alta"), ("gemini", "alta")], "con stampa": [("foto", "alta")]}, set()),
    ({"a righe": [("testo", "alta")], "con stampa": [("foto", "alta")]}, set()),
    # Le fantasie del tessuto tra loro si sommano.
    ({"a righe": [("testo", "alta")], "a quadri": [("foto", "alta")]}, set()),
    # Chiusura non esclusiva: zip e bottoni insieme.
    ({"zip": [("testo", "alta")], "bottoni": [("foto", "alta")]}, set()),
    # Una prestazione vista solo in foto (confidenza buona) conta come un tag della foto.
    ({"oversize": [("gemini", "buona")], "regular": [("gemini", "alta")]}, {"oversize"}),
])
def test_exclusive_features_keep_the_strongest_proof(found, losers):
    assert cf.losing_features(found, GROUP_OF, EXCLUSIVE, IN_GROUP) == losers


def test_exclusive_rule_in_the_database(database, feed, make_row):
    feed([make_row(id="b-1", title="Felpa Con Cappuccio Boxy", brand="Laneus", description="Felpa boxy fit",
                   product_type="abbigliamento", image_link="https://x.example/b1.jpg")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    with connect_database(database) as conn:
        enrich_catalog_images(conn, FakeGemini(profile(sottocategoria="felpe", colori_secondari=[],
                                                       forma=["regular", "collo alto"])).clients(), embeddings=False)
        stats = apply_feature_rules(conn)
        conn.commit()
    features = set(by_offer(database, "features")["b-1"] or [])
    assert {"oversize", "cappuccio"} <= features
    assert not {"regular", "collo alto"} & features
    assert stats["voci_in_contrasto_tolte"] == 2


@pytest.mark.parametrize("name, synonym, same", [
    ("tessuto a coste", "polsini a costine", False),
    ("tessuto a coste", "a coste", True),
    ("platform", "suola platform", True),
    ("risvolto", "orlo risvoltato", True),
    ("tasche laterali", "side pockets", True),
    ("colletto", "maniche a sbuffo", False),
])
def test_synonyms_must_name_the_same_part(name, synonym, same):
    assert cf.same_part(name, synonym) is same


def test_wrong_part_synonyms_are_not_merged_nor_kept():
    merged = merge_proposals([(1, "tessuto a coste", ["polsini a costine", "ribbed"], "fantasia"),
                              (2, "polsini a costine", [], "dettagli")])
    by_name = {m["name"]: m for m in merged}
    assert by_name["tessuto a coste"]["synonyms"] == ["ribbed"] and by_name["tessuto a coste"]["products"] == [1]
    assert by_name["polsini a costine"]["products"] == [2]


def test_saved_gemini_synonyms_are_cleaned_and_old_keys_renamed(catalog):
    run(catalog, """INSERT INTO feature_vocabulary (key, kind, label, sources, query_terms, text_terms, photo_terms, origin)
                    VALUES ('tessuto a nido d ape', 'caratteristica', 'tessuto a nido d ape', ARRAY['testo'],
                            ARRAY['tessuto a nido d ape', 'polsini a nido d ape'], ARRAY['polsini a nido d ape'], ARRAY[]::text[],
                            'gemini'),
                           ('mio collo', 'caratteristica', 'mio', ARRAY['testo'], ARRAY['polsini'], ARRAY[]::text[],
                            ARRAY[]::text[], 'utente'),
                           ('collo polo', 'caratteristica', 'con colletto polo', ARRAY['testo'], ARRAY['collo polo'],
                            ARRAY[]::text[], ARRAY[]::text[], 'predefinita')
                    ON CONFLICT (key) DO NOTHING""")
    product = query(catalog, "SELECT MIN(id) FROM catalog_products")[0][0]
    run(catalog, f"INSERT INTO catalog_product_features (product_id, feature, source) VALUES ({product}, 'collo polo', 'testo')")
    with connect_database(catalog) as conn:
        cf.ensure_feature_schema(conn)
        conn.commit()
    assert query(catalog, "SELECT query_terms, text_terms FROM feature_vocabulary WHERE key = 'tessuto a nido d ape'") == \
        [(["tessuto a nido d ape"], [])]
    assert query(catalog, "SELECT query_terms FROM feature_vocabulary WHERE key = 'mio collo'") == [(["polsini"],)]
    assert not query(catalog, "SELECT 1 FROM feature_vocabulary WHERE key = 'collo polo'")
    assert query(catalog, f"SELECT feature FROM catalog_product_features WHERE product_id = {product} "
                          "AND feature IN ('collo polo', 'colletto')") == [("colletto",)]


def test_a_gemini_voice_that_becomes_default_takes_the_new_rules(catalog):
    run(catalog, "UPDATE feature_vocabulary SET origin = 'gemini', gruppo = 'fantasia' WHERE key = 'tessuto a coste'")
    with connect_database(catalog) as conn:
        cf.ensure_feature_schema(conn)
        conn.commit()
    assert query(catalog, "SELECT origin, gruppo FROM feature_vocabulary WHERE key = 'tessuto a coste'") == \
        [("predefinita", "lavorazione")]


def test_texture_stays_with_solid_colour():
    """Maglione nero a coste, giacca trapuntata a tinta unita: la lavorazione del tessuto non e'
    una fantasia, quindi non entra in contrasto con la tinta unita."""
    group_of = {e["key"]: e["gruppo"] for e in DEFAULT_VOCABULARY}
    in_group = {e["key"]: e.get("in_gruppo") for e in DEFAULT_VOCABULARY}
    exclusive = [g["gruppo"] for g in cf.DEFAULT_FEATURE_GROUPS if g["exclusive"]]
    for texture in ("tessuto a coste", "trapuntato"):
        found = {"tinta unita": [("testo", "alta")], texture: [("foto", "alta")]}
        assert cf.losing_features(found, group_of, exclusive, in_group) == set()
    assert {"jacquard"} <= set(text_features("Felpa Boxy Jacquard Blu", ENTRIES))
    assert {"trapuntato"} == set(text_features("Borsa trapuntata in pelle", ENTRIES)) & {"trapuntato", "imbottito"}


GARMENT_NAMES = ("polo", "camicia", "felpa", "giacca", "cappotto", "scarpa", "maglia", "jeans", "gonna", "abito")


def test_feature_names_are_generic_for_every_garment():
    for entry in DEFAULT_VOCABULARY:
        if entry["kind"] == "caratteristica":
            words = set(cf.comparable(entry["label"]).split()) | set(cf.comparable(entry["key"]).split())
            assert not words & set(GARMENT_NAMES), entry["key"]



def test_decorations_on_top_never_clash_with_the_fabric_pattern():
    """Regola generale (felpa nera con un cavallo stampato, polo con logo ricamato, jeans con toppe):
    cio' che sta SOPRA il tessuto e' un gruppo a parte, quindi convive con tinta unita e fantasie."""
    group_of = {e["key"]: e["gruppo"] for e in DEFAULT_VOCABULARY}
    in_group = {e["key"]: e.get("in_gruppo") for e in DEFAULT_VOCABULARY}
    exclusive = [g["gruppo"] for g in cf.DEFAULT_FEATURE_GROUPS if g["exclusive"]]
    decorations = [k for k, g in group_of.items() if g == "decorazioni"]
    assert {"con stampa", "ricamato", "con logo", "con applicazioni"} <= set(decorations)
    for decoration in decorations:
        for fabric in ("tinta unita", "a righe"):
            found = {fabric: [("foto", "alta"), ("gemini", "alta")], decoration: [("foto", "alta")]}
            assert cf.losing_features(found, group_of, exclusive, in_group) == set(), (fabric, decoration)
    # Tinta unita contro una fantasia del tessuto: resta la prova piu' forte.
    found = {"tinta unita": [("testo", "alta")], "a righe": [("foto", "alta")]}
    assert cf.losing_features(found, group_of, exclusive, in_group) == {"a righe"}


@pytest.mark.parametrize("text, expected", [
    ("Felpa nera con logo ricamato", {"ricamato"}),
    ("Jeans con toppe e borchie", {"con applicazioni"}),
    ("T-shirt con maxi logo frontale", {"con logo"}),
    ("Felpa con stampa cavallo", {"con stampa"}),
])
def test_decorations_from_the_text(text, expected):
    assert expected <= set(text_features(text, ENTRIES))


def test_new_feature_prompt_explains_fabric_vs_decorations():
    prompt = feature_prompt([(1, "Felpa")], ENTRIES, {"fantasia": "fantasia del tessuto",
                                                      "decorazioni": "decorazioni sopra il tessuto"})
    assert "decorazioni" in prompt and "SOPRA il tessuto" in prompt


@pytest.mark.parametrize("name, synonyms, repeats", [
    ("con cappuccio", [], "cappuccio"),          # stessa voce con la preposizione davanti
    ("con tasche", ["pockets"], "tasche"),
    ("polsini a costine", ["costine"], None),     # "costine" e' di "tessuto a coste", ma parte diversa
    ("spacco laterale", ["side slit"], None),
])
def test_proposals_that_repeat_a_voice(name, synonyms, repeats):
    index: dict[str, set[str]] = {}
    for entry in DEFAULT_VOCABULARY:
        for term in [entry["key"], entry["label"], *entry.get("query_terms", []), *entry.get("text_terms", [])]:
            index.setdefault(cf.bare(term), set()).add(entry["key"])
    index.setdefault("costine", set()).add("tessuto a coste")
    index.setdefault("tessuto a coste", set()).add("tessuto a coste")
    assert cf.known_voice(name, synonyms, index) == repeats



def test_eval_checks_color_report(jackets):
    from trovai_pipeline.eval_checks import color_report, corrected_colors_report

    lines: list[str] = []
    with connect_database(jackets) as conn:
        color_report(conn, "Rain", lines.append)
        color_report(conn, "inesistente", lines.append)
        corrected_colors_report(conn, lines.append)
    text = "\n".join(lines)
    assert "Giacca Rain" in text and "search_colors:" in text and "image_link:" in text
    assert "nessun prodotto" in text
    assert "Colori del negozio corretti dalla foto" in text


def test_eval_checks_features_report_shows_where_each_voice_comes_from(jackets):
    from trovai_pipeline.eval_checks import features_report

    lines: list[str] = []
    with connect_database(jackets) as conn:
        apply_feature_rules(conn)
        conn.commit()
        features_report(conn, "Rain", lines.append)
        features_report(conn, "inesistente", lines.append)
    text = "\n".join(lines)
    assert "Giacca Rain" in text and "tag della foto:" in text
    assert "nessun prodotto" in text
    # Ogni voce con la sua fonte tra parentesi quadre (e la prova, se viene dal testo o dalla foto).
    assert "[testo]" in text or "[foto]" in text or "nessuna caratteristica" in text


def test_eval_checks_photo_reading_lines():
    from trovai_pipeline.eval_checks import photo_reading_lines

    profile = {"colore_principale": "beige", "sfumatura": "chiaro", "confidenza_sfumatura": 90,
               "colori_secondari": [{"colore": "nero", "quota": 10}], "fantasia": "logo grande",
               "colori_fantasia": ["nero"], "dettagli": [{"tipo": "logo", "colore": "nero", "posizione": "petto"}]}
    text = "\n".join(photo_reading_lines(profile, "feed_confermato"))
    assert "nero 10%" in text and "logo grande" in text and "logo nero (petto)" in text and "feed_confermato" in text
    assert photo_reading_lines(None, None)[0] == "foto: non letta"
    assert "nero 10%" in "\n".join(photo_reading_lines(json.dumps(profile), None))


@pytest.mark.parametrize("text, has, has_not", [
    ("Felpa nera, piccolo logo stampato sul petto", {"logo piccolo"}, {"con stampa", "logo grande"}),
    ("T-shirt con maxi logo frontale", {"logo grande", "con logo"}, {"logo piccolo"}),
    ("Felpa con logo print sul retro", set(), {"con stampa"}),
    ("Maglietta con stampa del marchio sul petto", set(), {"con stampa"}),
    ("Felpa con etichetta con logo interno", set(), {"con logo"}),
    ("Felpa senza logo", set(), {"con logo"}),
    ("Felpa logata", {"con logo"}, set()),
])
def test_brand_logo_by_size_and_never_a_print(text, has, has_not):
    found = set(text_features(text, ENTRIES))
    assert has <= found and not (has_not & found), found


def test_logo_from_the_photo_is_not_a_print():
    found = set(photo_features({"dettagli": [{"tipo": "logo stampato", "colore": "bianco", "posizione": "petto"}]},
                               ENTRIES))
    assert "con logo" in found and "con stampa" not in found
    # Una grafica vera nella foto resta una stampa.
    assert "con stampa" in photo_features({"fantasia": "stampa grafica"}, ENTRIES)


def test_logo_sizes_are_alternatives_that_can_stay_together():
    entry = {e["key"]: e for e in cf.DEFAULT_VOCABULARY}
    assert entry["logo piccolo"]["gruppo"] == entry["logo grande"]["gruppo"] == "logo"
    assert entry["con logo"]["contiene"] == ["logo piccolo", "logo standard", "logo grande"]
    assert entry["logo standard"]["gruppo"] == "logo"
    group = {g["gruppo"]: g for g in cf.DEFAULT_FEATURE_GROUPS}["logo"]
    assert group["alternative"] and not group["exclusive"]  # piccolo sul petto e grande sulla schiena


def test_the_view_gives_con_logo_to_every_logo_size(wrong_description):
    # Solo "logo piccolo" (dal testo): la vista aggiunge "con logo". Scritto solo dal negozio, nella foto
    # non si vede: "non in foto" (esce dopo i loghi che si vedono).
    run(wrong_description, "DELETE FROM catalog_product_features WHERE feature = 'con logo'")
    assert {"logo piccolo", "con logo"} <= _features(wrong_description, "n-1")
    confidence = by_offer(wrong_description, "feature_confidence")["n-1"]
    assert confidence["con logo"] == "non in foto" and confidence["logo piccolo"] == "alta"
    # Gemini lo vede anche nella foto: detto dal negozio e visto, "testo e foto" (il piu' sicuro).
    run(wrong_description, """INSERT INTO catalog_product_features (product_id, feature, source)
        SELECT product_id, 'con logo', 'gemini' FROM catalog_product_features WHERE feature = 'logo piccolo'
        ON CONFLICT DO NOTHING""")
    assert by_offer(wrong_description, "feature_confidence")["n-1"]["con logo"] == "testo e foto"
    # Solo nella foto (nessuna voce dal negozio): "alta".
    run(wrong_description, "UPDATE catalog_product_features SET source = 'foto' WHERE feature = 'logo piccolo'")
    assert by_offer(wrong_description, "feature_confidence")["n-1"]["con logo"] == "alta"
    run(wrong_description, "UPDATE catalog_product_features SET source = 'testo' WHERE feature = 'logo piccolo'")
    run(wrong_description, "DELETE FROM catalog_product_features WHERE feature = 'con logo'")
    # "senza logo" sul sito toglie anche i loghi piccoli: la colonna dice "con logo".
    rows = query(wrong_description, "SELECT merchant_product_id FROM catalog_search WHERE NOT (features && ARRAY['con logo'])")
    assert ("n-1",) not in rows
    # Voce contenuta disattivata: la voce che la contiene sparisce anche lei.
    run(wrong_description, "UPDATE feature_vocabulary SET enabled = FALSE WHERE key = 'logo piccolo'")
    assert not {"logo piccolo", "con logo"} & _features(wrong_description, "n-1")


def _reader(catalog, prompts: list[str], says: dict[str, str]):
    """Gemini finto: indica la voce se il testo del prodotto contiene la parola data."""
    def generate(prompt: str) -> str:
        prompts.append(prompt)
        ids = [item["id"] for item in json.loads(prompt[prompt.rindex("\n[") + 1:])]
        replies = []
        for product_id in ids:
            text = query(catalog, f"SELECT description FROM catalog_products WHERE id = {product_id}")[0][0] or ""
            replies.append({"id": product_id, "features": [
                {"value": value, "evidence": word, "certainty": "alta"}
                for value, word in says.items() if word in text and f"- {value} (" in prompt]})
        return json.dumps(replies)
    return generate


def test_a_voice_is_read_again_when_its_explanation_changes(catalog):
    prompts: list[str] = []
    says = {"impermeabile": "interamente in gomma"}
    with connect_database(catalog) as conn:
        apply_feature_rules(conn)
        enrich_features_with_gemini(conn, _reader(catalog, prompts, says))
    assert "impermeabile" in by_offer(catalog, "features")["s-1"] and len(prompts) == 1
    # Stessa spiegazione: nessuna chiamata.
    with connect_database(catalog) as conn:
        enrich_features_with_gemini(conn, _reader(catalog, prompts, says))
    assert len(prompts) == 1
    # Spiegazione nuova di una voce: Gemini rilegge solo quella voce, su tutti i prodotti.
    run(catalog, "UPDATE feature_vocabulary SET guidance = 'solo con membrana dichiarata', origin = 'utente' "
                 "WHERE key = 'impermeabile'")
    with connect_database(catalog) as conn:
        stats = enrich_features_with_gemini(conn, _reader(catalog, prompts, {}))
    assert len(prompts) == 2 and stats.prodotti_controllati == 4
    assert "- impermeabile (" in prompts[1] and "- zip (" not in prompts[1]
    assert "solo con membrana dichiarata" in prompts[1]
    # Con la spiegazione nuova Gemini non la trova piu': la lettura vecchia sparisce.
    rows = query(catalog, "SELECT count(*) FROM catalog_product_features WHERE feature = 'impermeabile' AND source = 'gemini'")
    assert rows == [(0,)]
    with connect_database(catalog) as conn:
        enrich_features_with_gemini(conn, _reader(catalog, prompts, {}))
    assert len(prompts) == 2


def test_old_readings_take_the_explanation_they_were_read_with(catalog):
    # Database di prima: letture senza la colonna della spiegazione.
    prompts: list[str] = []
    with connect_database(catalog) as conn:
        apply_feature_rules(conn)
        enrich_features_with_gemini(conn, _reader(catalog, prompts, {}))
    run(catalog, "ALTER TABLE catalog_feature_checks DROP COLUMN guidance_sha256")
    # La lista salvata aveva una spiegazione vecchia per "con stampa": l'aggiornamento la cambia.
    run(catalog, "UPDATE feature_vocabulary SET guidance = 'spiegazione vecchia' WHERE key = 'con stampa'")
    with connect_database(catalog) as conn:
        cf.ensure_feature_schema(conn)
        conn.commit()
        enrich_features_with_gemini(conn, _reader(catalog, prompts, {}))
    # Si rilegge solo la voce cambiata (con le altre voci delle grafiche, che si decidono insieme),
    # non tutto il catalogo.
    from trovai_pipeline.catalog_prints import GRAPHIC_FEATURES, LOGO_FEATURES

    asked = [line.split(" (")[0][2:] for line in prompts[-1].splitlines()
             if line.startswith("- ") and (" (si vede" in line or " (prestazione" in line)]
    assert len(prompts) == 2 and "con stampa" in asked and set(asked) <= set(GRAPHIC_FEATURES + LOGO_FEATURES)


def test_skipped_blocks_are_taken_again_at_once(capsys):
    runs = iter([{"prodotti_controllati": 8, "blocchi_falliti": 2}, {"prodotti_controllati": 2, "blocchi_falliti": 0}])
    calls = []

    def run():
        calls.append(1)
        return next(runs)

    assert cf.with_second_pass(run) == {"prodotti_controllati": 10, "blocchi_falliti": 0}
    assert len(calls) == 2 and "seconda passata" in capsys.readouterr().out
    # Nessun blocco saltato: una passata sola.
    assert cf.with_second_pass(lambda: {"prodotti_controllati": 5, "blocchi_falliti": 0})["prodotti_controllati"] == 5


def test_gemini_busy_skips_a_block_quietly_and_it_is_read_later(catalog, capsys):
    calls = {"n": 0}

    def busy_once(prompt: str) -> str:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("503 UNAVAILABLE. This model is currently experiencing high demand.")
        ids = [item["id"] for item in json.loads(prompt[prompt.rindex("\n[") + 1:])]
        return json.dumps([{"id": product_id, "features": []} for product_id in ids])

    with connect_database(catalog) as conn:
        apply_feature_rules(conn)
        stats = cf.with_second_pass(lambda: enrich_features_with_gemini(conn, busy_once).as_dict())
    out = capsys.readouterr().out
    assert "SALTO per ora i prodotti" in out and "ERRORE" not in out and "seconda passata" in out
    assert stats["blocchi_falliti"] == 0 and stats["prodotti_controllati"] == 4
