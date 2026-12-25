"""Elenchi chiusi per le grafiche e gli stili, nel database (Fase 1.2; decisioni 5c-5g del piano).

Sono dati pronti, non ancora usati: pipeline e sito non cambiano finche' le Fasi 2-4 non li
leggono. Tutti si modificano nel database senza toccare il codice; le righe con origin
'utente' non vengono mai sovrascritte.

- ``graphic_vocabulary``: un albero per tipo (parent = voce sopra):
  - posizione: generale -> con il lato (petto -> petto sinistro, petto destro, petto centrale);
  - tecnica: 5 base (come catalog_prints.TECHNIQUES) -> sotto "stampata" solo quelle che si
    vedono in foto o che scrive il negozio (floccata, in rilievo, glitter, sublimata);
  - stile_artistico: stile del disegno (anime, pop art, acquerello...);
  - stile_scritta: stile delle lettere (stampatello, corsivo, gotico, college...).
- ``style_synonyms``: parole di moda del momento -> estetiche esistenti ("old money" -> classico e
  preppy). Mai stili nuovi: si aggiunge una riga, senza far rileggere il catalogo.
- Estetiche nuove (y2k, rock/grunge, athleisure): righe di facet_vocabulary spente (enabled
  FALSE), si accendono nella Fase 2 (catalog_facets.DEFAULT_FACETS).
- Occasioni a tre livelli: colonna ``livello`` ('perfetto', 'va_bene') in catalog_product_facets
  (vuota = come oggi) e tabella ``catalog_product_warmth`` (calore del capo da 1 a 5).

Fase 1.3 (piano, 2 e 5h): colonne vuote per la lettura profonda delle grafiche (colori con
sfumatura e tonalita' di grafiche, loghi e soggetti; ruolo e riquadro dei soggetti; stile
artistico, finitura e lato della foto delle grafiche; tabella delle scritte) e la vista
``print_subject_nodes_added`` con i soggetti aggiunti da Gemini da controllare.
"""

from __future__ import annotations

import argparse
from typing import Any

from trovai_pipeline.database import private_tables

KINDS = ("posizione", "tecnica", "finitura", "stile_artistico", "stile_scritta")
OCCASION_LEVELS = ("perfetto", "va_bene")


def _sides(parent: str, label: str, sides: tuple[str, ...]) -> list[dict[str, Any]]:
    """Posizioni con il lato sotto la posizione generale: "petto sinistro", "manica destra"."""
    feminine = parent.endswith("a")
    names = {"sinistro": "sinistra" if feminine else "sinistro", "destro": "destra" if feminine else "destro",
             "centrale": "centrale"}
    rows = []
    for side in sides:
        name = names[side]
        central = side == "centrale"
        rows.append({"kind": "posizione", "key": f"{parent} {name}", "parent": parent,
                     "label": f"al centro del {parent}" if central else f"{label} {name}",
                     "synonyms": [f"centro del {parent}", f"{parent} al centro"] if central
                     else [f"{parent} a {side[:-1]}a"]})
    return rows


# Posizioni: le generali sono quelle di oggi (catalog_prints.POSITIONS), con le parole che Gemini o
# l'utente usano al loro posto (catalog_prints.POSITION_WORDS); sotto, la posizione con il lato.
DEFAULT_POSITIONS: list[dict[str, Any]] = [
    {"kind": "posizione", "key": "petto", "label": "sul petto", "synonyms": ["cuore", "chest", "taschino"]},
    *_sides("petto", "sul petto", ("sinistro", "destro", "centrale")),
    {"kind": "posizione", "key": "schiena", "label": "sulla schiena", "synonyms": ["retro", "dietro", "back"]},
    {"kind": "posizione", "key": "manica", "label": "sulla manica",
     "synonyms": ["maniche", "braccio", "polsino", "sleeve"]},
    *_sides("manica", "sulla manica", ("sinistro", "destro")),
    {"kind": "posizione", "key": "fronte intero", "label": "su tutto il davanti",
     "synonyms": ["fronte", "davanti", "frontale", "centro", "front", "tomaia", "patta"]},
    {"kind": "posizione", "key": "gamba", "label": "sulla gamba", "synonyms": ["coscia", "ginocchio"]},
    *_sides("gamba", "sulla gamba", ("sinistro", "destro")),
    {"kind": "posizione", "key": "fianco", "label": "sul fianco", "synonyms": ["lato", "laterale", "side"]},
    *_sides("fianco", "sul fianco", ("sinistro", "destro")),
    {"kind": "posizione", "key": "tallone", "label": "sul tallone",
     "synonyms": ["tacco", "heel", "retro della scarpa"]},
    {"kind": "posizione", "key": "linguetta", "label": "sulla linguetta", "synonyms": ["lingua", "tongue"]},
    {"kind": "posizione", "key": "interno", "label": "all'interno (non si vede indossando)",
     "synonyms": ["soletta", "sottopiede", "plantare", "fodera", "etichetta", "colletto interno", "dentro"]},
    {"kind": "posizione", "key": "altro", "label": "altrove", "synonyms": []},
]

DEFAULT_TECHNIQUES: list[dict[str, Any]] = [
    {"kind": "tecnica", "key": "stampata", "label": "stampata", "synonyms": ["stampa", "stampato", "printed", "print"],
     "guidance": "colore steso sopra il tessuto."},
    {"kind": "tecnica", "key": "floccata", "parent": "stampata", "label": "stampa floccata",
     "synonyms": ["floccato", "flock", "vellutata"], "guidance": "stampa in rilievo morbida, effetto velluto."},
    {"kind": "tecnica", "key": "in rilievo", "parent": "stampata", "label": "stampa in rilievo",
     "synonyms": ["puff", "puff print", "stampa gonfia", "3d"], "guidance": "stampa gonfia che sporge dal tessuto."},
    {"kind": "tecnica", "key": "glitter", "parent": "stampata", "label": "stampa glitter o metallizzata",
     "synonyms": ["glitterata", "brillantini", "metallizzata", "laminata", "foil", "oro lucido"],
     "guidance": "stampa lucida o brillante che riflette la luce."},
    {"kind": "tecnica", "key": "sublimata", "parent": "stampata", "label": "stampa su tutto il capo (sublimata)",
     "synonyms": ["sublimazione", "all over", "stampa totale"],
     "guidance": "disegno stampato su tutta la superficie, tipico delle maglie sportive."},
    {"kind": "tecnica", "key": "ricamata", "label": "ricamata", "synonyms": ["ricamo", "ricamato", "embroidered"],
     "guidance": "cucita con il filo sopra il tessuto."},
    {"kind": "tecnica", "key": "applicata", "label": "applicata",
     "synonyms": ["toppa", "patch", "applicazione", "applicazioni"], "guidance": "toppa cucita o incollata."},
    {"kind": "tecnica", "key": "strass e borchie", "parent": "applicata", "label": "con strass o borchie",
     "synonyms": ["strass", "borchie", "borchiato", "brillantini applicati", "studs", "rhinestones"],
     "guidance": "pietre, cristalli o borchie fissati sul tessuto."},
    {"kind": "tecnica", "key": "tessuta", "label": "tessuta nella maglia",
     "synonyms": ["jacquard", "intarsio", "intarsiata"], "guidance": "lavorata dentro la maglia o il tessuto."},
    {"kind": "tecnica", "key": "impressa", "label": "impressa",
     "synonyms": ["goffrata", "incisa", "in rilievo sulla pelle", "embossed", "debossed"],
     "guidance": "in rilievo o incisa su pelle o gomma."},
]

DEFAULT_ART_STYLES: list[dict[str, Any]] = [
    {"kind": "stile_artistico", "key": "anime", "label": "anime e manga", "synonyms": ["manga", "stile giapponese"]},
    {"kind": "stile_artistico", "key": "cartone animato", "label": "cartone animato",
     "synonyms": ["cartoon", "fumetto", "comic"]},
    {"kind": "stile_artistico", "key": "pop art", "label": "pop art", "synonyms": ["warhol", "pop"]},
    {"kind": "stile_artistico", "key": "vintage", "label": "vintage e retrò",
     "synonyms": ["retro", "retrò", "anni 70", "anni 80", "anni 90", "old school"]},
    {"kind": "stile_artistico", "key": "acquerello", "label": "acquerello", "synonyms": ["watercolor", "acquarello"]},
    {"kind": "stile_artistico", "key": "line art", "label": "disegno a linee",
     "synonyms": ["linee", "minimal", "contorni", "line art"]},
    {"kind": "stile_artistico", "key": "realistico", "label": "realistico o fotografico",
     "synonyms": ["fotografico", "foto", "realistica"]},
    {"kind": "stile_artistico", "key": "street art", "label": "graffiti e street art", "synonyms": ["graffiti", "murales"]},
    {"kind": "stile_artistico", "key": "tribale", "label": "tribale", "synonyms": ["etnico", "maori"]},
    {"kind": "stile_artistico", "key": "giapponese tradizionale", "label": "giapponese tradizionale",
     "synonyms": ["ukiyo-e", "onda giapponese", "tatuaggio giapponese"]},
    {"kind": "stile_artistico", "key": "psichedelico", "label": "psichedelico", "synonyms": ["trippy", "tie dye"]},
    {"kind": "stile_artistico", "key": "astratto geometrico", "label": "astratto o geometrico",
     "synonyms": ["astratto", "geometrico", "forme geometriche", "abstract"]},
    {"kind": "stile_artistico", "key": "incisione retro", "label": "incisione retrò",
     "synonyms": ["incisione", "xilografia", "stampa antica", "engraving", "woodcut"]},
    {"kind": "stile_artistico", "key": "pixel art", "label": "pixel art", "synonyms": ["8 bit", "videogioco retro"]},
]

# Finiture della grafica: come appare la stampa, a parte la tecnica (una stampata puo' essere screpolata).
DEFAULT_FINISHES: list[dict[str, Any]] = [
    {"kind": "finitura", "key": "effetto vintage", "label": "effetto vintage o screpolato",
     "synonyms": ["screpolato", "screpolata", "consumato", "vissuto", "distressed", "cracked"],
     "guidance": "grafica volutamente rovinata, sbiadita o crepata."},
]

DEFAULT_LETTERING_STYLES: list[dict[str, Any]] = [
    {"kind": "stile_scritta", "key": "stampatello", "label": "stampatello", "synonyms": ["maiuscolo", "block letters"]},
    {"kind": "stile_scritta", "key": "corsivo", "label": "corsivo", "synonyms": ["script", "calligrafico"]},
    {"kind": "stile_scritta", "key": "gotico", "label": "gotico o heavy metal",
     "synonyms": ["gotica", "heavy metal", "old english", "blackletter"]},
    {"kind": "stile_scritta", "key": "college", "label": "college", "synonyms": ["varsity", "universitario"]},
    {"kind": "stile_scritta", "key": "graffiti", "label": "graffiti", "synonyms": ["tag", "street"]},
    {"kind": "stile_scritta", "key": "retro", "label": "retrò", "synonyms": ["vintage", "anni 70", "anni 80"]},
    {"kind": "stile_scritta", "key": "macchina da scrivere", "label": "macchina da scrivere",
     "synonyms": ["typewriter"]},
    {"kind": "stile_scritta", "key": "bubble", "label": "lettere a bolla", "synonyms": ["a bolla", "gonfie"]},
]

# Parole di moda -> estetiche di facet_vocabulary (sempre voci che esistono gia').
DEFAULT_STYLE_SYNONYMS: list[dict[str, Any]] = [
    {"term": "old money", "facet": "estetica", "keys": ["classico", "preppy"]},
    {"term": "quiet luxury", "facet": "estetica", "keys": ["minimal", "classico"]},
    {"term": "clean girl", "facet": "estetica", "keys": ["minimal"]},
    {"term": "skater", "facet": "estetica", "keys": ["streetwear"]},
    {"term": "normcore", "facet": "estetica", "keys": ["minimal"]},
]


def default_graphic_rows() -> list[dict[str, Any]]:
    rows = [*DEFAULT_POSITIONS, *DEFAULT_TECHNIQUES, *DEFAULT_FINISHES, *DEFAULT_ART_STYLES, *DEFAULT_LETTERING_STYLES]
    return [{"parent": None, "guidance": None, **row, "position": index} for index, row in enumerate(rows)]


def ensure_tag_vocabularies(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS graphic_vocabulary (
            kind TEXT NOT NULL,
            key TEXT NOT NULL,
            parent TEXT,
            label TEXT NOT NULL,
            synonyms TEXT[] NOT NULL DEFAULT '{}',
            guidance TEXT,
            position INTEGER NOT NULL DEFAULT 1000,
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            origin TEXT NOT NULL DEFAULT 'utente' CHECK (origin IN ('predefinita', 'utente')),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (kind, key)
        )
    """)
    # Tipi ammessi (tabelle create prima della finitura: si aggiorna il controllo).
    conn.execute("ALTER TABLE graphic_vocabulary DROP CONSTRAINT IF EXISTS graphic_vocabulary_kind_check")
    conn.execute("ALTER TABLE graphic_vocabulary ADD CONSTRAINT graphic_vocabulary_kind_check CHECK (kind IN ("
                 + ", ".join(f"'{kind}'" for kind in KINDS) + "))")
    for row in default_graphic_rows():
        conn.execute("""
            INSERT INTO graphic_vocabulary (kind, key, parent, label, synonyms, guidance, position, origin)
            VALUES (?, ?, ?, ?, CAST(? AS TEXT[]), ?, ?, 'predefinita')
            ON CONFLICT (kind, key) DO UPDATE SET parent = excluded.parent, label = excluded.label,
                synonyms = excluded.synonyms, guidance = excluded.guidance, position = excluded.position,
                updated_at = CURRENT_TIMESTAMP
            WHERE graphic_vocabulary.origin = 'predefinita'
        """, (row["kind"], row["key"], row["parent"], row["label"], list(row["synonyms"]), row["guidance"],
              row["position"]))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS style_synonyms (
            term TEXT PRIMARY KEY,
            facet TEXT NOT NULL DEFAULT 'estetica',
            keys TEXT[] NOT NULL,
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            origin TEXT NOT NULL DEFAULT 'utente' CHECK (origin IN ('predefinita', 'utente')),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    for row in DEFAULT_STYLE_SYNONYMS:
        conn.execute("""
            INSERT INTO style_synonyms (term, facet, keys, origin) VALUES (?, ?, CAST(? AS TEXT[]), 'predefinita')
            ON CONFLICT (term) DO UPDATE SET facet = excluded.facet, keys = excluded.keys, updated_at = CURRENT_TIMESTAMP
            WHERE style_synonyms.origin = 'predefinita'
        """, (row["term"], row["facet"], list(row["keys"])))
    # Occasioni a tre livelli: vuoto = come oggi (sì/no). Lo riempie la Fase 2.
    conn.execute("ALTER TABLE catalog_product_facets ADD COLUMN IF NOT EXISTS livello TEXT")
    conn.execute("ALTER TABLE catalog_product_facets DROP CONSTRAINT IF EXISTS catalog_product_facets_livello_check")
    conn.execute("ALTER TABLE catalog_product_facets ADD CONSTRAINT catalog_product_facets_livello_check "
                 "CHECK (livello IS NULL OR livello IN ('perfetto', 'va_bene'))")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_product_warmth (
            product_id BIGINT PRIMARY KEY REFERENCES catalog_products(id) ON DELETE CASCADE,
            calore SMALLINT NOT NULL CHECK (calore BETWEEN 1 AND 5),
            source TEXT NOT NULL DEFAULT 'gemini',
            input_sha256 TEXT,
            checked_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    ensure_graphic_detail_columns(conn)
    private_tables(conn, "graphic_vocabulary", "style_synonyms", "catalog_product_warmth", "catalog_print_texts")


# Colori di un elemento con le regole dei capi (piano, 5d): [{"colore": "verde", "sfumatura": "oliva",
# "tonalita": "medio"}]; sfumatura e tonalita' possono mancare.
COLOR_DETAIL = "JSONB NOT NULL DEFAULT '[]'"


# Quanto e' complessa una grafica o un logo (decisione del 25/12): fatti che si vedono, NULL = non ancora letti.
COMPLEXITY_FACTS = ("resa TEXT",               # 'piatta' (sagoma, contorno, lettere) o 'illustrata'
                    "piu_elementi BOOLEAN",    # soggetti diversi, una scena o uno sfondo
                    "confidenza_colori INTEGER",  # 0-100: colori e tonalita' della grafica
                    # Colori su cui Gemini e i pixel non sono d'accordo ('{}' = tutti confermati, NULL = da controllare).
                    "colori_dubbi TEXT[]")
# Scheda completa (graphic_cards.py): posizione con il lato di chi indossa, tecnica precisa, e per quali dati vale.
CARD_COLUMNS = ("posizione_lato TEXT", "tecnica_precisa TEXT", "scheda_firma TEXT", "scheda_modello TEXT",
                "scheda_versione TEXT")


def ensure_graphic_detail_columns(conn) -> None:
    """Colonne della scheda completa delle grafiche (piano 5h): le compila Gemini (graphic_cards.py), poi Astra per i
    capi complessi (Fase 3). Il sito non le legge ancora."""
    for column in (f"colori_dettaglio {COLOR_DETAIL}",  # colori della grafica con sfumatura e tonalita'
                   "stile_artistico TEXT",  # graphic_vocabulary, tipo stile_artistico
                   "finitura TEXT",  # graphic_vocabulary, tipo finitura
                   "lato_foto TEXT",  # 'davanti' o 'retro': sinistra e destra sono di chi indossa
                   # Fatti del triage (passo 2.2): personaggio riconoscibile, segnali di scritta difficile.
                   "personaggio BOOLEAN",
                   "segnali_scritta TEXT[] NOT NULL DEFAULT '{}'",
                   # Il logo e' diverso da quello originale della marca (NULL: non ancora letto).
                   "logo_modificato BOOLEAN",
                   *COMPLEXITY_FACTS, *CARD_COLUMNS):
        conn.execute(f"ALTER TABLE catalog_product_prints ADD COLUMN IF NOT EXISTS {column}")
    conn.execute("ALTER TABLE catalog_product_prints DROP CONSTRAINT IF EXISTS catalog_product_prints_lato_foto_check")
    conn.execute("ALTER TABLE catalog_product_prints ADD CONSTRAINT catalog_product_prints_lato_foto_check "
                 "CHECK (lato_foto IS NULL OR lato_foto IN ('davanti', 'retro'))")
    conn.execute(f"ALTER TABLE catalog_product_logos ADD COLUMN IF NOT EXISTS colori_dettaglio {COLOR_DETAIL}")
    for column in ("logo_modificato BOOLEAN", "finitura TEXT", "lato_foto TEXT", *COMPLEXITY_FACTS, *CARD_COLUMNS):
        conn.execute(f"ALTER TABLE catalog_product_logos ADD COLUMN IF NOT EXISTS {column}")
    # Ogni soggetto: ruolo, colori del solo soggetto, riquadro (la grandezza rispetto al capo c'e' gia':
    # larghezza_relativa).
    for column in ("ruolo TEXT", f"colori {COLOR_DETAIL}", "riquadro INTEGER[]",
                   "confidenza_colori INTEGER"):
        conn.execute(f"ALTER TABLE catalog_print_subjects ADD COLUMN IF NOT EXISTS {column}")
    conn.execute("ALTER TABLE catalog_print_subjects DROP CONSTRAINT IF EXISTS catalog_print_subjects_ruolo_check")
    conn.execute("ALTER TABLE catalog_print_subjects ADD CONSTRAINT catalog_print_subjects_ruolo_check "
                 "CHECK (ruolo IS NULL OR ruolo IN ('principale', 'sfondo'))")
    # Scritte: una riga per scritta (una grafica puo' averne piu' d'una). testo_confronto: senza
    # maiuscole, accenti e punteggiatura, per il filtro rigido "con scritto ...".
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_print_texts (
            id BIGSERIAL PRIMARY KEY,
            print_id BIGINT NOT NULL REFERENCES catalog_product_prints(id) ON DELETE CASCADE,
            testo TEXT NOT NULL,
            testo_confronto TEXT NOT NULL,
            lingua TEXT,
            stile_scritta TEXT,
            posizione TEXT,
            colori JSONB NOT NULL DEFAULT '[]',
            larghezza_relativa REAL,
            riquadro INTEGER[],
            created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS catalog_print_texts_print ON catalog_print_texts (print_id)")
    # Nodi aggiunti da Gemini all'albero dei soggetti, da controllare: spostali, uniscili o correggili e
    # segna reviewed_at (la riga resta, l'elenco si svuota).
    conn.execute("ALTER TABLE print_subject_vocabulary ADD COLUMN IF NOT EXISTS reviewed_at TIMESTAMPTZ")
    conn.execute("""
        CREATE OR REPLACE VIEW print_subject_nodes_added AS
        SELECT v.key, v.parent, v.synonyms, v.created_at,
               (SELECT COUNT(DISTINCT s.print_id) FROM catalog_print_subjects s
                WHERE s.subject = v.key AND s.direct) AS grafiche
        FROM print_subject_vocabulary v
        WHERE v.origin = 'gemini' AND v.reviewed_at IS NULL
    """)
    for role in [row[0] for row in conn.execute(
            "SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')").fetchall()] + ["PUBLIC"]:
        conn.execute(f"REVOKE ALL ON print_subject_nodes_added FROM {role}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Elenchi delle grafiche e degli stili nel database (Fase 1.2).")
    parser.add_argument("--applica", action="store_true", help="crea o aggiorna le tabelle e basta")
    parser.add_argument("--schema", help="schema separato (es. trovai_eval); senza: il catalogo normale")
    args = parser.parse_args()
    if not args.applica:
        parser.print_help()
        return
    import os

    from trovai_pipeline.config import load_secrets, project_root
    from trovai_pipeline.database import SCHEMA_ENV, connect_database, database_settings
    if args.schema:
        os.environ[SCHEMA_ENV] = args.schema
    settings = database_settings(project_root(), load_secrets())
    with connect_database(settings) as conn:
        from trovai_pipeline.catalog_prints import ensure_print_schema

        ensure_print_schema(conn)  # anche i soggetti di partenza delle grafiche (Fase 1.3)
        ensure_tag_vocabularies(conn)  # servono gia' le tabelle del catalogo (catalog_products e facce)
        subjects = conn.execute("SELECT COUNT(*) FROM print_subject_vocabulary").fetchone()[0]
        counts = dict(conn.execute("SELECT kind, COUNT(*) FROM graphic_vocabulary GROUP BY kind").fetchall())
        synonyms = conn.execute("SELECT COUNT(*) FROM style_synonyms").fetchone()[0]
    print(f"Elenchi pronti{' nello schema ' + args.schema if args.schema else ''}: "
          + ", ".join(f"{kind} {counts.get(kind, 0)}" for kind in KINDS)
          + f", sinonimi di stile {synonyms}, soggetti delle grafiche {subjects}.")


if __name__ == "__main__":
    main()
