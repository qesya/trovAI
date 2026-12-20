"""Albero dei colori (tabella color_vocabulary): colore base -> sfumatura -> tonalita'.

Una sola fonte per pipeline e sito (prima c'erano due elenchi diversi: feed_cleaner e
web/src/lib/colors.ts):
- colore base (nero, rosso...): parole con cui si scrive (forme italiane, inglese, sinonimi),
  e i toni che ha sempre (nero: scuro) o che puo' avere (grigio: chiaro, medio o scuro);
- sfumatura (bordeaux, navy...): colore base sopra, tonalita' (chiaro, medio, scuro) e
  sinonimi (bordeaux: borgogna, burgundy, maroon).

``ambiguous_terms``: parole che da sole possono non indicare un colore ("giacca militare" e'
uno stile, "crema" un prodotto). Nella domanda dell'utente valgono solo se anche Gemini le ha
capite come colore; nei testi del negozio valgono come le altre.

Le righe con origin 'utente' (aggiunte o cambiate a mano) non vengono mai sovrascritte: per
aggiungere una sfumatura basta una riga nella tabella, senza toccare il codice. Pipeline e sito
leggono la tabella; senza database usano questo stesso elenco (per il sito
web/src/lib/color-vocabulary.data.ts, generato da qui: ``--esporta``; un test controlla che
siano uguali).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Iterable

SHADES = ("chiaro", "medio", "scuro")

# Colori base, nell'ordine della palette. terms: le parole del colore stesso (le sfumature hanno
# le loro righe). tones_sure / tones_possible: per "chiari", "scuri", "di tonalita' media".
DEFAULT_BASE_COLORS: list[dict[str, Any]] = [
    {"key": "nero", "terms": ["nero", "nera", "neri", "nere", "black", "blacked out", "all black", "triple black",
                              "total black"], "tones_sure": ["scuro"], "tones_possible": []},
    {"key": "bianco", "terms": ["bianco", "bianca", "bianchi", "bianche", "white", "all white", "triple white",
                                "total white"], "tones_sure": ["chiaro"], "tones_possible": []},
    {"key": "grigio", "terms": ["grigio", "grigia", "grigi", "grigie", "grey", "gray", "greige"],
     "ambiguous": ["greige"], "tones_sure": [], "tones_possible": ["chiaro", "medio", "scuro"]},
    {"key": "blu", "terms": ["blu", "blue"], "tones_sure": ["scuro"], "tones_possible": ["chiaro", "medio"]},
    {"key": "rosso", "terms": ["rosso", "rossa", "rossi", "rosse", "red"], "tones_sure": [],
     "tones_possible": ["medio", "scuro"]},
    {"key": "verde", "terms": ["verde", "verdi", "green"], "tones_sure": [],
     "tones_possible": ["chiaro", "medio", "scuro"]},
    {"key": "giallo", "terms": ["giallo", "gialla", "gialli", "gialle", "yellow", "oro", "dorato", "dorata", "gold"],
     "ambiguous": ["oro", "dorato", "dorata", "gold"], "tones_sure": ["chiaro"], "tones_possible": ["medio"]},
    {"key": "rosa", "terms": ["rosa", "pink"], "tones_sure": ["chiaro"], "tones_possible": ["medio"]},
    {"key": "viola", "terms": ["viola", "purple"], "tones_sure": [], "tones_possible": ["chiaro", "medio", "scuro"]},
    {"key": "arancione", "terms": ["arancione", "orange"], "tones_sure": [], "tones_possible": ["medio"]},
    {"key": "marrone", "terms": ["marrone", "brown", "havana", "tortoise", "tartaruga", "tartarugato", "tartarugata",
                                 "cuoio"],
     "ambiguous": ["havana", "tortoise", "tartaruga", "tartarugato", "tartarugata", "cuoio"],
     "tones_sure": ["scuro"], "tones_possible": ["medio"]},
    {"key": "beige", "terms": ["beige"], "tones_sure": ["chiaro"], "tones_possible": ["medio"]},
    {"key": "multicolore", "terms": ["multicolore", "multicolor", "multi colour"], "ambiguous": ["multicolor"],
     "tones_sure": [], "tones_possible": []},
]

# Sfumature: nome della famiglia, colore base, tonalita' implicita, sinonimi. Tutte quelle dei
# due vecchi elenchi (pipeline e sito). Non ambigue solo quelle che il sito riconosceva gia' da
# sole nella domanda (bordeaux, navy, azzurro, antracite, fucsia, lilla).
DEFAULT_SHADES: list[dict[str, Any]] = [
    {"key": "bordeaux", "parent": "rosso", "shade": "scuro", "terms": ["bordeaux", "borgogna", "burgundy", "maroon"],
     "ambiguous": ["burgundy", "maroon"]},
    {"key": "navy", "parent": "blu", "shade": "scuro", "terms": ["navy", "blu navy", "blu notte"]},
    {"key": "petrolio", "parent": "blu", "shade": "scuro", "terms": ["petrolio"], "ambiguous": ["petrolio"]},
    {"key": "azzurro", "parent": "blu", "shade": "chiaro",
     "terms": ["azzurro", "azzurra", "azzurri", "azzurre", "celeste", "celesti", "light blue", "sky blue"]},
    {"key": "indaco", "parent": "blu", "shade": "scuro", "terms": ["indaco", "indigo"], "ambiguous": ["indaco", "indigo"]},
    {"key": "cobalto", "parent": "blu", "shade": "medio", "terms": ["cobalto"], "ambiguous": ["cobalto"]},
    {"key": "antracite", "parent": "grigio", "shade": "scuro", "terms": ["antracite", "anthracite", "charcoal"],
     "ambiguous": ["anthracite", "charcoal"]},
    {"key": "perla", "parent": "grigio", "shade": "chiaro", "terms": ["perla"], "ambiguous": ["perla"]},
    {"key": "argento", "parent": "grigio", "shade": "chiaro", "terms": ["argento", "argentato", "argentata", "silver"],
     "ambiguous": ["argento", "argentato", "argentata", "silver"]},
    {"key": "militare", "parent": "verde", "shade": "scuro", "terms": ["militare", "army"],
     "ambiguous": ["militare", "army"]},
    {"key": "oliva", "parent": "verde", "shade": "medio", "terms": ["oliva", "olive"], "ambiguous": ["oliva", "olive"]},
    {"key": "menta", "parent": "verde", "shade": "chiaro", "terms": ["menta"], "ambiguous": ["menta"]},
    {"key": "lilla", "parent": "viola", "shade": "chiaro", "terms": ["lilla", "lilac", "lavanda", "lavender"],
     "ambiguous": ["lilac", "lavanda", "lavender"]},
    {"key": "panna", "parent": "beige", "shade": "chiaro", "terms": ["panna", "crema", "avorio", "ecru", "cream", "ivory"],
     "ambiguous": ["panna", "crema", "avorio", "ecru", "cream", "ivory"]},
    {"key": "sabbia", "parent": "beige", "shade": "chiaro", "terms": ["sabbia", "sand"], "ambiguous": ["sabbia", "sand"]},
    {"key": "cammello", "parent": "beige", "shade": "medio", "terms": ["cammello", "camel"],
     "ambiguous": ["cammello", "camel"]},
    {"key": "taupe", "parent": "beige", "shade": "medio", "terms": ["taupe"], "ambiguous": ["taupe"]},
    {"key": "fucsia", "parent": "rosa", "shade": "medio", "terms": ["fucsia", "fuchsia"], "ambiguous": ["fuchsia"]},
]

DATA_TS = Path(__file__).resolve().parents[2] / "web" / "src" / "lib" / "color-vocabulary.data.ts"


def default_color_tree() -> list[dict[str, Any]]:
    """L'albero predefinito come righe della tabella (colori base, poi sfumature)."""
    rows = []
    for position, base in enumerate(DEFAULT_BASE_COLORS):
        rows.append({"key": base["key"], "parent": None, "shade": None, "terms": list(base["terms"]),
                     "ambiguous_terms": list(base.get("ambiguous", [])), "tones_sure": list(base["tones_sure"]),
                     "tones_possible": list(base["tones_possible"]), "position": position})
    for position, shade in enumerate(DEFAULT_SHADES, start=len(rows)):
        rows.append({"key": shade["key"], "parent": shade["parent"], "shade": shade["shade"],
                     "terms": list(shade["terms"]), "ambiguous_terms": list(shade.get("ambiguous", [])),
                     "tones_sure": [], "tones_possible": [], "position": position})
    return rows


def ensure_color_vocabulary(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS color_vocabulary (
            key TEXT PRIMARY KEY,
            parent TEXT,
            shade TEXT CHECK (shade IN ('chiaro', 'medio', 'scuro')),
            terms TEXT[] NOT NULL DEFAULT '{}',
            ambiguous_terms TEXT[] NOT NULL DEFAULT '{}',
            tones_sure TEXT[] NOT NULL DEFAULT '{}',
            tones_possible TEXT[] NOT NULL DEFAULT '{}',
            position INTEGER NOT NULL DEFAULT 1000,
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            origin TEXT NOT NULL DEFAULT 'utente' CHECK (origin IN ('predefinita', 'utente')),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    from trovai_pipeline.database import private_tables

    private_tables(conn, "color_vocabulary")
    for row in default_color_tree():
        conn.execute("""
            INSERT INTO color_vocabulary (key, parent, shade, terms, ambiguous_terms, tones_sure, tones_possible,
                                          position, origin)
            VALUES (?, ?, ?, CAST(? AS TEXT[]), CAST(? AS TEXT[]), CAST(? AS TEXT[]), CAST(? AS TEXT[]), ?, 'predefinita')
            ON CONFLICT (key) DO UPDATE SET parent = excluded.parent, shade = excluded.shade, terms = excluded.terms,
                ambiguous_terms = excluded.ambiguous_terms, tones_sure = excluded.tones_sure,
                tones_possible = excluded.tones_possible, position = excluded.position, updated_at = CURRENT_TIMESTAMP
            WHERE color_vocabulary.origin = 'predefinita'
        """, (row["key"], row["parent"], row["shade"], row["terms"], row["ambiguous_terms"], row["tones_sure"],
              row["tones_possible"], row["position"]))


def load_color_tree(conn) -> list[dict[str, Any]]:
    """Le righe attive della tabella; senza tabella, l'albero predefinito."""
    try:
        rows = conn.execute("""
            SELECT key, parent, shade, terms, ambiguous_terms, tones_sure, tones_possible, position
            FROM color_vocabulary WHERE enabled ORDER BY position, key
        """).fetchall()
    except Exception:  # tabella non ancora creata
        conn.rollback()
        return default_color_tree()
    tree = [{"key": r[0], "parent": r[1], "shade": r[2], "terms": list(r[3] or []), "ambiguous_terms": list(r[4] or []),
             "tones_sure": list(r[5] or []), "tones_possible": list(r[6] or []), "position": r[7]} for r in rows]
    return valid_tree(tree) or default_color_tree()


def valid_tree(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Scarta le righe rotte (sfumatura con colore base inesistente, tonalita' sconosciuta)."""
    rows = list(rows)
    bases = {r["key"] for r in rows if not r["parent"]}
    return [r for r in rows if (not r["parent"] or (r["parent"] in bases and r["shade"] in SHADES)) and r["terms"]]


def color_rules(tree: Iterable[dict[str, Any]]) -> tuple[tuple[str, ...], ...]:
    """(colore base, parole...) con anche le parole delle sue sfumature: per leggere i colori nei testi."""
    tree = list(tree)
    rules = []
    for base in (r for r in tree if not r["parent"]):
        terms = [*base["terms"], *(t for r in tree if r["parent"] == base["key"] for t in r["terms"])]
        rules.append((base["key"], *dict.fromkeys(terms)))
    return tuple(rules)


def shade_rules(tree: Iterable[dict[str, Any]]) -> tuple[tuple[str, ...], ...]:
    """(sfumatura, colore base, tonalita', parole...)."""
    return tuple((r["key"], r["parent"], r["shade"], *r["terms"]) for r in tree if r["parent"])


def prompt_tree_text(tree: Iterable[dict[str, Any]], colors: Iterable[str] | None = None) -> str:
    """L'albero dei colori per le istruzioni a un modello, uguale a quello del sito (gemini-prompt.ts):
    una riga per colore base con le sue sfumature, la tonalita' e i sinonimi di una parola."""
    rows = list(tree)
    wanted = list(colors or [])
    order = wanted or [r["key"] for r in rows if not r["parent"]]
    lines = []
    for color in order:
        own = [
            f"{r['key']} ({', '.join([r['shade'], *[t for t in r['terms'] if ' ' not in t and t != r['key']]])})"
            for r in rows if r["parent"] == color
        ]
        if own:
            lines.append(f"- {color}: {'; '.join(own)}")
    return "\n".join(lines) or "- (nessuna sfumatura)"


def apply_color_tree(conn) -> None:
    """Crea e aggiorna la tabella e fa usare il suo albero alla pulizia del feed."""
    from trovai_pipeline import feed_cleaner

    ensure_color_vocabulary(conn)
    feed_cleaner.use_color_tree(load_color_tree(conn))


def typescript_data(tree: list[dict[str, Any]] | None = None) -> str:
    rows = tree or default_color_tree()
    body = json.dumps(rows, ensure_ascii=False, indent=2)
    return ("// GENERATO da pipeline/trovai_pipeline/color_vocabulary.py (--esporta): non modificare a mano.\n"
            "// Albero dei colori di riserva, usato dal sito se la tabella color_vocabulary non si legge.\n"
            "import type { ColorTreeRow } from \"./colors.ts\";\n\n"
            f"export const DEFAULT_COLOR_TREE: ColorTreeRow[] = {body};\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Albero dei colori nel database (tabella color_vocabulary).")
    parser.add_argument("--esporta", action="store_true", help=f"scrive l'elenco di riserva del sito ({DATA_TS.name})")
    parser.add_argument("--applica", action="store_true",
                        help="crea o aggiorna la tabella (le righe dell'utente non si toccano); niente altro")
    parser.add_argument("--schema", help="schema separato (es. trovai_eval); senza: il catalogo normale")
    args = parser.parse_args()
    if args.esporta:
        DATA_TS.write_text(typescript_data(), encoding="utf-8")
        print(f"Scritto {DATA_TS}")
    if args.applica:
        import os

        from trovai_pipeline.config import load_secrets, project_root
        from trovai_pipeline.database import SCHEMA_ENV, connect_database, database_settings

        if args.schema:
            os.environ[SCHEMA_ENV] = args.schema
        settings = database_settings(project_root(), load_secrets())
        with connect_database(settings) as conn:
            ensure_color_vocabulary(conn)
            tree = load_color_tree(conn)
        bases = sum(1 for row in tree if not row["parent"])
        print(f"Albero dei colori pronto{' nello schema ' + args.schema if args.schema else ''}: "
              f"{bases} colori base, {len(tree) - bases} sfumature.")
    if not (args.esporta or args.applica):
        parser.print_help()


if __name__ == "__main__":
    main()
