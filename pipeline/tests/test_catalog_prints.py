"""Stampe: soggetti normalizzati nell'albero (filtrano), descrizione e vettore (ordinano)."""

from __future__ import annotations

import json

import pytest

from conftest import query
from trovai_pipeline import awin_sync
from trovai_pipeline.catalog_features import apply_feature_rules, enrich_features_with_gemini, feature_prompt, default_entries
from trovai_pipeline.catalog_prints import (
    DEFAULT_SUBJECTS,
    ancestors,
    embed_prints,
    prints_prompt,
    subject_index,
    subject_stem,
    tree_for_prompt,
)
from trovai_pipeline.database import connect_database
from trovai_pipeline.image_embeddings import DIMENSIONS, MODEL_NAME

TREE = {key: (parent, list(synonyms)) for key, (parent, synonyms) in DEFAULT_SUBJECTS.items()}


def test_subject_forms_match_singular_plural_and_english():
    index = subject_index(TREE)
    for word, node in [("cavalli", "cavallo"), ("Horse", "cavallo"), ("montagne", "montagna"),
                       ("bambini", "bambino"), ("bambina", "bambino"), ("pallone", "calcio"), ("città", "citta"),
                       ("barca a vela", "barca"), ("fiori", "fiore"), ("teschi", "teschio"), ("teschio", "teschio")]:
        assert index.get(subject_stem(word)) == node, word
    assert ancestors("aquila", TREE) == ["aquila", "uccello", "animale", "essere vivente"]
    assert ancestors("onda", TREE) == ["onda", "mare", "paesaggio"]


def test_the_tree_has_no_colours_or_moments():
    # Colori e momenti ordinano soltanto: non sono soggetti.
    index = subject_index(TREE)
    for word in ("rosa", "nero", "tramonto", "notte", "vintage"):
        assert subject_stem(word) not in index, word
    for key, (parent, _) in TREE.items():
        assert parent is None or parent in TREE, key


def test_prompt_asks_prints_only_with_con_stampa():
    entries = {e.key: e for e in default_entries()}
    with_print = feature_prompt([(1, "felpa con stampa")], [entries["con stampa"], entries["cappuccio"]],
                                with_photo=[1], print_tree=TREE)
    assert "GRAFICHE:" in with_print and '"stampe"' in with_print and "- essere vivente: animale (" in with_print
    without = feature_prompt([(1, "felpa")], [entries["cappuccio"]], print_tree=TREE)
    assert "GRAFICHE:" not in without and '"stampe"' not in without
    # Anche ricamo, toppe e logo chiedono le grafiche.
    for key in ("ricamato", "con applicazioni", "con logo"):
        assert "GRAFICHE:" in feature_prompt([(1, "felpa")], [entries[key]], print_tree=TREE), key
    text = prints_prompt(TREE)
    assert "tecnica: stampata, ricamata, applicata" in text and "del_marchio" in text and "tramonto" in text
    assert "cavallo" in tree_for_prompt(TREE) and "aquila" in tree_for_prompt(TREE)


@pytest.fixture
def sweatshirts(database, feed, make_row):
    feed([
        make_row(id="h-1", title="Felpa Ranch", brand="Wild", description="Felpa con stampa di cavalli al galoppo",
                 product_type="felpe", image_link="https://x.example/h1.jpg"),
        make_row(id="k-1", title="Felpa Goal", brand="Kids", description="Felpa con stampa bambino che gioca a pallone",
                 product_type="felpe", image_link="https://x.example/k1.jpg"),
        make_row(id="p-1", title="Felpa Plain", brand="Basic", description="Felpa girocollo in cotone",
                 product_type="felpe", image_link="https://x.example/p1.jpg"),
    ])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    return database


PRINTS = {
    "Felpa Ranch": [{"posizione": "Petto", "grandezza": "grande", "tipo": "disegno", "stile": "realistico",
                     "scena": "al galoppo sulla spiaggia", "descrizione": "due cavalli che galoppano sulla spiaggia",
                     "soggetti": [{"nome": "cavalli", "sinonimi": ["horses"], "sopra": "animale"},
                                  {"nome": "spiaggia", "sinonimi": [], "sopra": "paesaggio"}]}],
    "Felpa Goal": [{"posizione": "petto", "grandezza": "grande", "tipo": "disegno", "stile": "cartone",
                    "scena": "gioca a calcio", "descrizione": "un bambino che calcia un pallone",
                    "soggetti": [{"nome": "bambino", "sinonimi": ["kid"], "sopra": "persona"},
                                 {"nome": "pallone", "sinonimi": ["ball"], "sopra": "sport"},
                                 {"nome": "porta da calcio", "sinonimi": ["goal"], "sopra": "calcio"}]},
                   {"posizione": "schiena", "tipo": "scritta", "testo": "GOAL!", "descrizione": "scritta GOAL",
                    "soggetti": []}],
}


def _gemini(database, prompts):
    def generate(prompt: str, images=()) -> str:
        prompts.append(prompt)
        replies = []
        for item in json.loads(prompt[prompt.rindex("\n[") + 1:]):
            title = query(database, f"SELECT source_title FROM catalog_products WHERE id = {item['id']}")[0][0]
            prints = PRINTS.get(title, [])
            features = [{"value": "con stampa", "fonte": "testo", "evidence": "con stampa", "certainty": "alta"}] \
                if prints and "- con stampa (" in prompt else []
            # Gemini prova a mettere stampe anche dove la stampa non c'e': non si salvano.
            replies.append({"id": item["id"], "features": features,
                            "stampe": prints or [{"descrizione": "logo", "soggetti": [{"nome": "logo"}]}]})
        return json.dumps(replies)
    return generate


def _subjects(database, title):
    return {row[0] for row in query(database, f"""
        SELECT s.subject FROM catalog_print_subjects AS s
        JOIN catalog_product_prints AS p ON p.id = s.print_id
        JOIN catalog_products AS c ON c.id = p.product_id WHERE c.source_title = '{title}'""")}


def test_prints_are_saved_with_normalized_subjects_and_their_ancestors(sweatshirts):
    prompts: list[str] = []
    with connect_database(sweatshirts) as conn:
        apply_feature_rules(conn)
        stats = enrich_features_with_gemini(conn, _gemini(sweatshirts, prompts))
    assert stats.stampe_salvate == 3
    assert "GRAFICHE:" in prompts[0]
    # "cavalli" -> cavallo (nodo dell'albero) con i nodi sopra; spiaggia sotto paesaggio.
    assert _subjects(sweatshirts, "Felpa Ranch") == {"cavallo", "animale", "essere vivente", "spiaggia", "paesaggio"}
    # "pallone" e' un sinonimo di calcio; "porta da calcio" e' un nodo nuovo sotto calcio.
    assert {"bambino", "persona", "calcio", "sport", "porta da calcio"} <= _subjects(sweatshirts, "Felpa Goal")
    assert query(sweatshirts, "SELECT parent, origin FROM print_subject_vocabulary WHERE key = 'porta da calcio'") \
        == [("calcio", "gemini")]
    # Nessuna stampa sul prodotto senza "con stampa", anche se Gemini ne scrive una.
    assert _subjects(sweatshirts, "Felpa Plain") == set()
    assert query(sweatshirts, "SELECT count(*) FROM print_subject_vocabulary WHERE key = 'logo'") == [(0,)]
    rows = query(sweatshirts, """SELECT posizione, grandezza, tipo, testo FROM catalog_product_prints AS p
        JOIN catalog_products AS c ON c.id = p.product_id WHERE c.source_title = 'Felpa Goal' ORDER BY p.id""")
    assert rows == [("petto", "grande", "disegno", None), ("schiena", None, "scritta", "GOAL!")]
    # Una nuova lettura sostituisce le stampe, non le raddoppia.
    with connect_database(sweatshirts) as conn:
        conn.execute("UPDATE catalog_feature_checks SET guidance_sha256 = 'vecchia' WHERE feature = 'con stampa'")
        conn.commit()
        enrich_features_with_gemini(conn, _gemini(sweatshirts, prompts))
    assert query(sweatshirts, "SELECT count(*) FROM catalog_product_prints") == [(3,)]


def test_moving_a_node_updates_every_print(sweatshirts):
    with connect_database(sweatshirts) as conn:
        apply_feature_rules(conn)
        enrich_features_with_gemini(conn, _gemini(sweatshirts, []))
        conn.execute("UPDATE print_subject_vocabulary SET parent = 'natura', origin = 'utente' WHERE key = 'spiaggia'")
        from trovai_pipeline.catalog_prints import refresh_print_ancestors
        refresh_print_ancestors(conn)
        conn.commit()
    assert _subjects(sweatshirts, "Felpa Ranch") == {"cavallo", "animale", "essere vivente", "spiaggia", "natura"}


def test_print_vectors_are_computed_once_with_the_same_model(sweatshirts):
    with connect_database(sweatshirts) as conn:
        apply_feature_rules(conn)
        enrich_features_with_gemini(conn, _gemini(sweatshirts, []))
        texts: list[str] = []

        def embed(text: str) -> list[float]:
            texts.append(text)
            return [0.1] * DIMENSIONS

        assert embed_prints(conn, embed) == 3
        assert embed_prints(conn, embed) == 0
    assert any("Soggetti: cavallo, spiaggia" in t and "Scena: al galoppo" in t for t in texts)
    assert query(sweatshirts, "SELECT DISTINCT embedding_model, embedding_dimensions FROM catalog_product_prints") \
        == [(MODEL_NAME, DIMENSIONS)]


def test_site_fixture_matches_the_default_tree():
    # web/tests/fixtures/print-subjects.json: lo stesso albero che la pipeline scrive nel database.
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "web" / "tests" / "fixtures" / "print-subjects.json"
    rows = json.loads(path.read_text(encoding="utf-8"))
    assert rows == [{"key": k, "parent": p, "synonyms": list(s)} for k, (p, s) in DEFAULT_SUBJECTS.items()]


def test_the_brand_logo_inside_a_print_is_one_of_its_subjects():
    index = subject_index(TREE)
    for word in ("logo", "logo del marchio", "logo del brand", "marchio"):
        assert index.get(subject_stem(word)) == "logo del marchio", word
    assert ancestors("logo del marchio", TREE) == ["logo del marchio"]
    text = prints_prompt(TREE)
    assert '"logo del marchio"' in text and "DENTRO la grafica" in text


def test_logo_explanations_say_what_is_left_without_the_logo():
    entry = {e["key"]: e for e in __import__("trovai_pipeline.catalog_features", fromlist=["x"]).DEFAULT_VOCABULARY}
    assert "togli il logo del marchio e guarda cosa resta" in entry["con stampa"]["guidance"]
    assert "non un ricamo" in entry["con stampa"]["guidance"]
    assert "Si misura il logo" in entry["logo piccolo"]["guidance"]
    assert "Si misura il logo" in entry["logo grande"]["guidance"]


def test_prints_report_shows_every_print_logo_and_doubt(sweatshirts):
    from trovai_pipeline.eval_checks import prints_report

    with connect_database(sweatshirts) as conn:
        apply_feature_rules(conn)
        enrich_features_with_gemini(conn, _gemini(sweatshirts, []))
        # Un logo senza grandezza e una stampa vista solo dai tag della foto.
        plain = query(sweatshirts, "SELECT id FROM catalog_products WHERE source_title = 'Felpa Plain'")[0][0]
        conn.execute("INSERT INTO catalog_product_features (product_id, feature, source) VALUES (?, 'con logo', 'foto'),"
                     " (?, 'con stampa', 'foto')", (plain, plain))
        conn.commit()
        lines: list[str] = []
        prints_report(conn, lines.append)
    text = "\n".join(lines)
    assert "== Stampe e loghi" in text
    assert "grafica (petto, grande, disegno): due cavalli che galoppano sulla spiaggia" in text
    assert "soggetti: cavallo, spiaggia; scena: al galoppo sulla spiaggia" in text
    assert "soggetti nuovi aggiunti da Gemini: porta da calcio (sotto calcio)" in text
    # Prima i dubbi: la felpa senza stampa descritta, con il logo senza grandezza.
    first = lines.index("  Felpa Plain")
    assert first < lines.index("  Felpa Goal")
    assert "DUBBIO: \"con stampa\" solo dai tag della foto: Gemini, guardando la foto, non la vede" in text
    assert "DUBBIO: logo senza grandezza: non si vede in nessuna foto" in text
    assert "con grafiche descritte: 2" in text
    # Il link della foto e' quello a grandezza piena che riceve Gemini.
    assert "foto: https://x.example/h1.jpg" in text


def test_plants_are_living_beings_and_also_nature():
    from trovai_pipeline.catalog_prints import DEFAULT_SUBJECTS, tree_for_prompt

    assert ancestors("palma", DEFAULT_SUBJECTS) == ["palma", "albero", "pianta", "essere vivente", "natura"]
    assert ancestors("cavallo", DEFAULT_SUBJECTS) == ["cavallo", "animale", "essere vivente"]
    assert ancestors("sole", DEFAULT_SUBJECTS) == ["sole", "natura"]
    lines = tree_for_prompt(DEFAULT_SUBJECTS).splitlines()
    # L'albero cresce (Fase 1.3): conta che le piante stiano sia sotto essere vivente sia sotto natura.
    natura = next(line for line in lines if line.startswith("- natura: "))
    assert {"luna", "sole", "stella"} <= set(natura.split(": ", 1)[1].split("; ")[0].replace(",", " ").split())
    assert natura.endswith("; anche: pianta")
    assert any(line.startswith("- essere vivente: ") and "pianta (albero (palma)," in line for line in lines)
