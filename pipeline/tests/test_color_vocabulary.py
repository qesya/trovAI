"""Albero dei colori nel database (tabella color_vocabulary): una fonte per pipeline e sito."""

from __future__ import annotations

import pytest

from trovai_pipeline import feed_cleaner
from trovai_pipeline.color_vocabulary import (
    DATA_TS,
    apply_color_tree,
    color_rules,
    default_color_tree,
    load_color_tree,
    shade_rules,
    typescript_data,
)
from trovai_pipeline.database import connect_database


@pytest.fixture(autouse=True)
def default_tree_after():
    yield
    feed_cleaner.use_color_tree(default_color_tree())


def test_site_fallback_is_generated_from_the_same_tree():
    """L'elenco di riserva del sito e' identico all'albero predefinito (--esporta per rigenerarlo)."""
    assert DATA_TS.read_text(encoding="utf-8") == typescript_data()


def test_tree_contains_both_old_lists():
    rules = {value: set(terms) for value, *terms in color_rules(default_color_tree())}
    # Dalla vecchia pipeline e dal vecchio sito: le sfumature stanno sotto il loro colore base.
    assert {"bordeaux", "borgogna", "burgundy", "maroon"} <= rules["rosso"]
    assert {"navy", "azzurro", "cobalto", "petrolio", "indaco"} <= rules["blu"]
    assert {"cuoio", "havana", "tartaruga"} <= rules["marrone"]
    shades = {name: (base, shade) for name, base, shade, *_ in shade_rules(default_color_tree())}
    assert shades["bordeaux"] == ("rosso", "scuro") and shades["azzurro"] == ("blu", "chiaro")
    assert shades["menta"] == ("verde", "chiaro") and shades["taupe"] == ("beige", "medio")
    bases = [row for row in default_color_tree() if not row["parent"]]
    assert [row["key"] for row in bases][:2] == ["nero", "bianco"]
    assert next(row for row in bases if row["key"] == "grigio")["tones_possible"] == ["chiaro", "medio", "scuro"]


def test_table_seeded_and_user_rows_kept(database):
    with connect_database(database) as conn:
        apply_color_tree(conn)
        # Una sfumatura nuova aggiunta a mano e una predefinita cambiata a mano.
        conn.execute("""
            INSERT INTO color_vocabulary (key, parent, shade, terms, origin)
            VALUES ('salvia', 'verde', 'chiaro', ARRAY['salvia', 'sage'], 'utente')
        """)
        conn.execute("UPDATE color_vocabulary SET terms = ARRAY['navy', 'blu marina'], origin = 'utente' WHERE key = 'navy'")
        apply_color_tree(conn)  # ripreparare la tabella non tocca le righe dell'utente
        tree = {row["key"]: row for row in load_color_tree(conn)}
    assert tree["salvia"]["parent"] == "verde"
    assert tree["navy"]["terms"] == ["navy", "blu marina"]
    assert tree["bordeaux"]["terms"] == ["bordeaux", "borgogna", "burgundy", "maroon"]
    # La pulizia del feed usa subito l'albero del database: niente codice da cambiare.
    assert feed_cleaner.feed_color_shade("Felpa Salvia", "verde") == ("salvia", "chiaro")
    assert feed_cleaner.feed_color_shade("Felpa blu marina", "blu") == ("navy", "scuro")
    assert feed_cleaner.explicit_feed_colors("Sage/Black") == ["verde", "nero"]


def test_broken_rows_and_empty_tree_are_ignored(database):
    with connect_database(database) as conn:
        apply_color_tree(conn)
        conn.execute("""
            INSERT INTO color_vocabulary (key, parent, shade, terms, origin)
            VALUES ('fantasma', 'colore_che_non_esiste', 'chiaro', ARRAY['fantasma'], 'utente')
        """)
        assert "fantasma" not in {row["key"] for row in load_color_tree(conn)}
        conn.execute("UPDATE color_vocabulary SET enabled = FALSE")
        assert load_color_tree(conn) == default_color_tree()  # tutto spento: resta l'albero predefinito
    feed_cleaner.use_color_tree([])
    assert feed_cleaner.explicit_feed_colors("Black/White") == ["nero", "bianco"]


def test_applica_creates_the_table(database, monkeypatch, capsys):
    """python -m trovai_pipeline.color_vocabulary --applica: crea la tabella e basta."""
    import sys

    from trovai_pipeline import color_vocabulary

    monkeypatch.setattr(sys, "argv", ["color_vocabulary", "--applica"])
    color_vocabulary.main()
    assert "13 colori base, 18 sfumature" in capsys.readouterr().out
    with connect_database(database) as conn:
        assert conn.execute("SELECT count(*) FROM color_vocabulary").fetchone()[0] == 31


def test_prompt_tree_text_matches_site_format():
    from trovai_pipeline.color_vocabulary import default_color_tree, prompt_tree_text

    tree = default_color_tree()
    text = prompt_tree_text(tree, ["rosso", "verde", "nero"])
    lines = text.splitlines()
    # Solo i colori chiesti che hanno sfumature, nell'ordine dato.
    assert [line.split(":")[0] for line in lines] == ["- rosso", "- verde"]
    assert lines[0].startswith("- rosso: bordeaux (scuro, borgogna")
    assert "oliva (medio" in lines[1]
    # Senza elenco: tutti i colori base con sfumature.
    assert "- viola: lilla (chiaro" in prompt_tree_text(tree)
    assert prompt_tree_text([], ["rosso"]) == "- (nessuna sfumatura)"
