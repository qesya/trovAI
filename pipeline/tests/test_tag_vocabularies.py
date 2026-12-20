"""Fase 1.2: elenchi chiusi per grafiche e stili nel database, pronti ma non ancora usati."""

from __future__ import annotations

from trovai_pipeline.catalog_prints import POSITIONS, TECHNIQUES
from trovai_pipeline.database import connect_database
from trovai_pipeline.normalized_catalog import ensure_normalized_schema
from trovai_pipeline.tag_vocabularies import (
    DEFAULT_STYLE_SYNONYMS,
    default_graphic_rows,
    ensure_tag_vocabularies,
)


def _rows(kind):
    return [row for row in default_graphic_rows() if row["kind"] == kind]


def test_positions_and_techniques_extend_what_the_pipeline_uses_today():
    positions = {row["key"]: row for row in _rows("posizione")}
    # Le posizioni generali sono le stesse di oggi: la Fase 3 le userà senza rinominare niente.
    assert {key for key, row in positions.items() if not row["parent"]} == set(POSITIONS)
    assert [key for key, row in positions.items() if row["parent"] == "petto"] == [
        "petto sinistro", "petto destro", "petto centrale"]
    assert positions["manica sinistra"]["parent"] == "manica" and "manica a sinistra" in positions["manica sinistra"]["synonyms"]
    techniques = {row["key"]: row for row in _rows("tecnica")}
    assert {key for key, row in techniques.items() if not row["parent"]} == set(TECHNIQUES)
    assert {key for key, row in techniques.items() if row["parent"] == "stampata"} == {
        "floccata", "in rilievo", "glitter", "sublimata"}
    # Ogni voce figlia ha il genitore nello stesso elenco.
    for row in default_graphic_rows():
        if row["parent"]:
            assert any(r["kind"] == row["kind"] and r["key"] == row["parent"] for r in default_graphic_rows()), row


def test_style_synonyms_point_to_existing_aesthetics():
    from trovai_pipeline.catalog_facets import DEFAULT_FACETS

    aesthetics = {row["key"] for row in DEFAULT_FACETS if row["facet"] == "estetica" and row.get("enabled", True)}
    for row in DEFAULT_STYLE_SYNONYMS:
        assert set(row["keys"]) <= aesthetics, row
    assert next(r for r in DEFAULT_STYLE_SYNONYMS if r["term"] == "old money")["keys"] == ["classico", "preppy"]


def test_tables_created_user_rows_kept_new_aesthetics_off(database):
    with connect_database(database) as conn:
        ensure_normalized_schema(conn)  # crea anche le tabelle della Fase 1.2
        conn.execute("""
            INSERT INTO graphic_vocabulary (kind, key, parent, label, synonyms, origin)
            VALUES ('stile_artistico', 'kawaii', NULL, 'kawaii', ARRAY['carino giapponese'], 'utente')
        """)
        conn.execute("UPDATE graphic_vocabulary SET label = 'sul cuore', origin = 'utente' "
                     "WHERE kind = 'posizione' AND key = 'petto sinistro'")
        conn.execute("UPDATE style_synonyms SET keys = ARRAY['classico'], origin = 'utente' WHERE term = 'old money'")
        ensure_tag_vocabularies(conn)  # ripreparare non tocca le righe dell'utente
        counts = dict(conn.execute("SELECT kind, COUNT(*) FROM graphic_vocabulary GROUP BY kind").fetchall())
        label = conn.execute("SELECT label FROM graphic_vocabulary WHERE key = 'petto sinistro'").fetchone()[0]
        keys = conn.execute("SELECT keys FROM style_synonyms WHERE term = 'old money'").fetchone()[0]
        aesthetics = dict(conn.execute(
            "SELECT key, enabled FROM facet_vocabulary WHERE facet = 'estetica'").fetchall())
        # Occasioni a tre livelli e calore: le colonne ci sono, vuote; i valori sbagliati non entrano.
        columns = {row[0] for row in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'catalog_product_facets'").fetchall()}
        warmth = conn.execute("SELECT COUNT(*) FROM catalog_product_warmth").fetchone()[0]
        rls = dict(conn.execute("SELECT relname, relrowsecurity FROM pg_class WHERE relname IN "
                                "('graphic_vocabulary', 'style_synonyms', 'catalog_product_warmth', "
                                "'color_vocabulary', 'color_similarity')").fetchall())
    assert counts["stile_artistico"] == len(_rows("stile_artistico")) + 1
    assert counts["posizione"] == len(_rows("posizione")) and counts["stile_scritta"] == len(_rows("stile_scritta"))
    assert label == "sul cuore" and keys == ["classico"]
    # Le estetiche nuove ci sono ma spente: Gemini e il sito leggono solo le voci accese.
    assert aesthetics["y2k"] is False and aesthetics["rock"] is False and aesthetics["athleisure"] is False
    assert aesthetics["streetwear"] is True
    assert "livello" in columns and warmth == 0
    # Come le altre tabelle del catalogo: niente accesso dalle API pubbliche di Supabase.
    assert all(rls.values()) and len(rls) == 5


def test_level_and_warmth_reject_wrong_values(database):
    import psycopg
    import pytest

    with connect_database(database) as conn:
        ensure_normalized_schema(conn)
        conn.commit()
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("INSERT INTO catalog_product_facets (product_id, facet, value, source, confidence, livello) "
                         "VALUES (1, 'occasione', 'matrimonio', 'gemini', 'alta', 'benissimo')")
        conn.rollback()


def test_fase_1_3_detail_columns_texts_and_nodes_to_review(database):
    """Colonne vuote per la Fase 3 e l'elenco dei soggetti aggiunti da Gemini da controllare."""
    import psycopg
    import pytest

    with connect_database(database) as conn:
        ensure_normalized_schema(conn)
        columns = {(t, c) for t, c in conn.execute(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_name IN ('catalog_product_prints', 'catalog_print_subjects', 'catalog_product_logos', "
            "'catalog_print_texts')").fetchall()}
        conn.execute("INSERT INTO print_subject_vocabulary (key, parent, origin) VALUES ('axolotl', 'animale', 'gemini')")
        conn.execute("INSERT INTO print_subject_vocabulary (key, parent, origin) VALUES ('mio nodo', 'animale', 'utente')")
        added = [row[0] for row in conn.execute("SELECT key FROM print_subject_nodes_added").fetchall()]
        conn.execute("UPDATE print_subject_vocabulary SET reviewed_at = now() WHERE key = 'axolotl'")
        after = conn.execute("SELECT COUNT(*) FROM print_subject_nodes_added").fetchone()[0]
        vocab = dict(conn.execute("SELECT key, parent FROM graphic_vocabulary WHERE key IN "
                                  "('strass e borchie', 'effetto vintage', 'astratto geometrico')").fetchall())
        conn.commit()
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute("UPDATE catalog_print_subjects SET ruolo = 'protagonista'")
            conn.execute("INSERT INTO catalog_print_subjects (print_id, subject, direct, ruolo) "
                         "VALUES (1, 'gatto', TRUE, 'protagonista')")
        conn.rollback()
    for table, column in [("catalog_product_prints", "colori_dettaglio"), ("catalog_product_prints", "stile_artistico"),
                          ("catalog_product_prints", "finitura"), ("catalog_product_prints", "lato_foto"),
                          ("catalog_product_logos", "colori_dettaglio"), ("catalog_print_subjects", "ruolo"),
                          ("catalog_print_subjects", "colori"), ("catalog_print_subjects", "riquadro"),
                          ("catalog_print_texts", "testo_confronto"), ("catalog_print_texts", "stile_scritta")]:
        assert (table, column) in columns, (table, column)
    assert added == ["axolotl"] and after == 0  # solo i nodi di Gemini, finche' non sono controllati
    assert vocab == {"strass e borchie": "applicata", "effetto vintage": None, "astratto geometrico": None}


def test_more_default_subjects_with_their_place_in_the_tree():
    from trovai_pipeline.catalog_prints import DEFAULT_SUBJECTS, ancestors, subject_index, subject_stem

    tree = {key: (parent, list(synonyms)) for key, (parent, synonyms) in DEFAULT_SUBJECTS.items()}
    assert len(tree) >= 150
    assert all(parent is None or parent in tree for parent, _ in tree.values())
    assert ancestors("gatto", tree)[:3] == ["gatto", "felino", "animale"]
    index = subject_index(tree)
    for word, node in [("micio", None), ("gattino", "gatto"), ("civetta", "gufo"), ("geco", "lucertola"),
                       ("cielo stellato", "cielo stellato"), ("man", "uomo"), ("crowd", "folla")]:
        assert index.get(subject_stem(word)) == node, word
    # Parole che nella domanda vogliono dire altro non sono soggetti.
    for word in ("cielo", "mela", "casa", "sci", "golf", "ancora", "rosa", "tartaruga", "occhiali"):
        assert subject_stem(word) not in index, word


def test_applica_prepares_lists_and_subjects(database, monkeypatch, capsys):
    """python -m trovai_pipeline.tag_vocabularies --applica: elenchi e soggetti di partenza, niente altro."""
    import sys

    from trovai_pipeline import tag_vocabularies
    from trovai_pipeline.catalog_prints import DEFAULT_SUBJECTS

    with connect_database(database) as conn:
        ensure_normalized_schema(conn)
        conn.execute("DELETE FROM print_subject_vocabulary WHERE key = 'gufo'")
    monkeypatch.setattr(sys, "argv", ["tag_vocabularies", "--applica"])
    tag_vocabularies.main()
    out = capsys.readouterr().out
    assert "finitura 1" in out and f"soggetti delle grafiche {len(DEFAULT_SUBJECTS)}" in out
