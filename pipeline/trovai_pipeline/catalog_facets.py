"""Facce dei prodotti: formalita', estetica, condizioni (clima e meteo), occasioni d'uso.

Ogni faccia risponde a una domanda diversa e ogni prodotto puo' avere piu' valori per
ciascuna:
- formalita': quanto e' formale (elegante, smart casual, casual, sportivo tecnico);
- estetica: che look ha (streetwear, minimal, classico, vintage, boho, preppy,
  outdoor/gorpcore). Descrive l'aspetto, non l'uso: una giacca gorpcore in citta';
- condizioni: in che clima o meteo serve (caldo, freddo, pioggia, neve, vento, mezza
  stagione). Una giacca impermeabile serve sotto la pioggia in citta' come in trekking;
- occasione: per cosa si usa, un albero (occasion_tree.py) dalle macro-categorie (Elegante,
  Casual, Sportivo, Attivita' all'aperto, Vacanza) ai nodi precisi (matrimonio invitato, sci).
  Gemini tagga il nodo piu' preciso che corrisponde al prodotto, oppure quello sopra se il
  prodotto va bene per tutto il ramo; il controllo con i vettori fa rileggere i tag sospetti.

La lista sta nella tabella ``facet_vocabulary`` (una riga per valore, si aggiungono senza
toccare il codice; le righe con origin 'utente' non vengono mai sovrascritte):
- ``query_terms``: come lo chiede l'utente (per il sito);
- ``guidance``: a quali prodotti darlo (per Gemini);
- ``from_features``: solo condizioni, da quali caratteristiche gia' salvate si ricava,
  gruppi alternativi di caratteristiche tutte presenti: [["impermeabile"]] per la pioggia,
  [["invernale", "impermeabile"], ["imbottito", "impermeabile"]] per la neve. Serve anche
  al sito: chi chiede "per la pioggia" vuole la prima caratteristica del primo gruppo;
- ``excluded_subcategories``: solo condizioni, le categorie a cui non si applica: un
  accessorio da trasporto (borsa, zaino, valigia, portafoglio, cintura) non scalda e non
  rinfresca, quindi niente freddo o caldo anche se il testo dice "spallacci imbottiti" o la
  foto indica una stagione. Pioggia e vento valgono per tutto (uno zaino impermeabile serve
  sotto la pioggia);
- ``from_styles``: i vecchi stili delle foto che corrispondono a questo valore (elegante ->
  formalita' elegante), usati solo finche' Gemini non ha letto il prodotto.

I valori dei prodotti finiscono in ``catalog_product_facets`` con fonte e confidenza
("alta", "buona" o "media"; le letture incerte non si salvano):
- "gemini": formalita', estetica, condizioni e occasioni lette da Gemini su titolo,
  descrizione, cio' che la foto ha gia' detto (tipo di articolo, materiale, finiture, forma,
  stile, descrizione) e la foto vera, guardata insieme ai testi: decide lei sui dettagli
  (imbottitura, interno felpato, fodera, spessore). I colori non si toccano: vengono dalla
  prima analisi della foto. Si rilegge solo se cambiano i dati del prodotto, la foto o la
  lista, o se la foto non si era scaricata;
- "caratteristiche": condizioni ricavate dalle caratteristiche (gratis, a ogni passaggio).
  Confidenza alta se ogni caratteristica del gruppo viene dal testo, dai dati o da Gemini;
  media se qualcuna viene solo dalla foto;
- "gemini" anche per le condizioni: Gemini giudica il capo da scheda e foto (imbottitura,
  tessuto felpato o pesante, lana spessa...). Un suo giudizio sicuro vale "buona", mai "alta":
  piu' della sola foto, meno di quello che dice il negozio;
- "stile": conversione dei vecchi stili, solo per i prodotti che Gemini non ha ancora letto.
Sul sito una condizione filtra con confidenza alta o buona (prima le alte); quelle che vengono
solo dalle stagioni lette nelle foto (confidenza media) escono solo come ripiego, con un avviso.
La vista catalog_search espone ``formality``, ``aesthetics``, ``conditions`` e ``facets``
(JSON con la confidenza migliore di ogni valore).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any, Callable, Iterable, Mapping

FACETS = ("formalita", "estetica", "condizione", "occasione")
# Facce lette da Gemini (le condizioni anche dalle caratteristiche, gratis).
READ_FACETS = ("formalita", "estetica", "condizione", "occasione")
SOURCES = ("gemini", "caratteristiche", "stile")
# Confidenze di Gemini che si salvano ("bassa" no). Per le condizioni "alta" diventa "buona".
CONFIDENCES = ("alta", "media")
FACET_BATCH_SIZE = 10
# Versione delle istruzioni a Gemini: cambiandola, tutti i prodotti vengono riletti.
# 2026-12-01: tutte le occasioni adatte (non una o due), con stile e clima di ogni nodo.
FACET_PROMPT_VERSION = "2026-12-01"
# Foto inviate a Gemini con i testi: al massimo questi byte per chiamata (il limite di Gemini
# per una richiesta e' 20 MB); una foto grande oltre il limite per foto usa la miniatura.
MAX_PHOTO_BYTES_PER_CALL = 14_000_000
MAX_BYTES_PER_PHOTO = 4_000_000
MAX_FAILED_BATCHES_IN_A_ROW = 3

# "Leggero" dipende dal capo: una giacca leggera e' di mezza stagione, una maglietta leggera e'
# per il caldo, una scarpa leggera parla del peso (nessuna condizione). Se la domanda nomina
# gia' un'altra condizione di temperatura ("giacca calda ma leggera"), "leggera" ordina soltanto.
LIGHT_WORDS = ["leggero", "leggera", "leggeri", "leggere"]
LIGHT_MIDSEASON_SUBCATEGORIES = ["giacche", "cappotti", "gilet", "felpe", "maglioni", "cardigan"]
LIGHT_SUMMER_SUBCATEGORIES = ["magliette", "camicie", "polo", "abiti", "pantaloni", "pantaloncini", "jeans", "top"]

# Accessori da trasporto: non scaldano e non rinfrescano (berretti, guanti, occhiali si').
CARRIED_ACCESSORIES = ["borse", "zaini", "valigie", "portafogli", "cinture"]

DEFAULT_FACETS: list[dict[str, Any]] = [
    # --- Formalita': un capo ha uno o due livelli vicini (mocassini: smart casual ed elegante) ---
    {"facet": "formalita", "key": "elegante", "label": "elegante",
     "query_terms": ["elegant*", "formale", "formali", "raffinat*", "di classe", "sartorial*"],
     "guidance": "capi formali: abiti e completi, camicie da cerimonia, scarpe eleganti (derby, oxford lucide), "
                 "cappotti sartoriali, cravatte. Adatti a cerimonie e cene formali.",
     "from_styles": ["elegante"]},
    {"facet": "formalita", "key": "smart casual", "label": "smart casual",
     "query_terms": ["smart casual", "business casual", "curat*", "ordinat*"],
     "guidance": "curati ma non formali: blazer destrutturati, polo e maglie in maglia fine, pantaloni chino o di "
                 "lana, camicie senza cravatta, mocassini, cappotti in lana, cinture in pelle sobrie. Ufficio "
                 "moderno, cena, appuntamento."},
    {"facet": "formalita", "key": "casual", "label": "casual",
     "query_terms": ["casual", "informal*", "comod*", "tutti i giorni"],
     "guidance": "capi di tutti i giorni: jeans, t-shirt, felpe, sneakers, cardigan comodi, berretti, zaini, "
                 "ciabatte, pantofole."},
    {"facet": "formalita", "key": "sportivo tecnico", "label": "sportivo tecnico",
     "query_terms": ["sportiv*", "tecnic*", "da sport", "per lo sport", "athleisure"],
     "guidance": "fatti per fare sport o attivita' fisica all'aperto: abbigliamento tecnico, scarpe da running o "
                 "trail, borse da palestra, giacche e gilet tecnici, capi in tessuti tecnici.",
     "from_styles": ["sportivo"]},
    # --- Estetica: zero, uno o due look. Descrive l'aspetto, non l'uso ---
    {"facet": "estetica", "key": "streetwear", "label": "streetwear",
     "query_terms": ["streetwear", "street style", "urban*"],
     "guidance": "look urbano: vestibilita' oversize, grafiche e loghi grandi, felpe e t-shirt con stampa, "
                 "sneakers di tendenza, zaini e accessori con grafiche.",
     "from_styles": ["streetwear"]},
    {"facet": "estetica", "key": "minimal", "label": "minimal",
     "query_terms": ["minimal*", "essenzial*", "pulit*", "basic"],
     "guidance": "linee pulite, tinta unita, niente loghi o decorazioni evidenti, colori neutri."},
    {"facet": "estetica", "key": "classico", "label": "classico",
     "query_terms": ["classic*", "senza tempo", "tradizional*"],
     "guidance": "capi senza tempo e tradizionali: trench, cappotti, camicie oxford, mocassini, desert boot, "
                 "maglioni a girocollo, cinture in pelle."},
    {"facet": "estetica", "key": "vintage", "label": "vintage",
     "query_terms": ["vintage", "retro*", "anni 70", "anni 80", "anni 90", "old school"],
     "guidance": "ispirazione di decenni passati: modelli retro', effetto vissuto, loghi e grafiche d'epoca, "
                 "riedizioni di modelli storici."},
    {"facet": "estetica", "key": "boho", "label": "boho",
     "query_terms": ["boho", "bohemien", "hippie", "etnic*"],
     "guidance": "look libero ed etnico: tessuti fluidi, frange, stampe floreali o etniche, sandali e borse "
                 "intrecciate."},
    {"facet": "estetica", "key": "preppy", "label": "preppy",
     "query_terms": ["preppy", "college", "country club"],
     "guidance": "look college e country club: polo, cardigan, maglioni a trecce, camicie a righe o quadri, "
                 "chino, scarpe da barca, mocassini."},
    {"facet": "estetica", "key": "gorpcore", "label": "outdoor/gorpcore",
     "query_terms": ["gorpcore", "techwear", "stile outdoor", "look outdoor", "outdoor"],
     "guidance": "look tecnico da esterno portato anche in citta': pile, giacche tecniche e piumini sportivi, "
                 "gilet imbottiti tecnici, scarpe da trail o da escursione, colori terra e dettagli funzionali.",
     "from_styles": ["outdoor"]},
    # Estetiche nuove decise il 19/12/2026 (piano, 5g): spente (enabled FALSE) finche' la Fase 2 non
    # le fa leggere a Gemini; accenderle prima cambierebbe i risultati.
    {"facet": "estetica", "key": "y2k", "label": "y2k", "enabled": False,
     "query_terms": ["y2k", "anni 2000", "duemila"],
     "guidance": "look anni 2000: vita bassa, top corti, colori pastello o metallizzati, strass, loghi in "
                 "evidenza, occhiali e accessori vistosi."},
    {"facet": "estetica", "key": "rock", "label": "rock/grunge", "enabled": False,
     "query_terms": ["rock", "grunge", "punk", "metal"],
     "guidance": "look rock e grunge: nero, borchie, pelle, flanella a quadri, jeans strappati, anfibi, "
                 "magliette di band."},
    {"facet": "estetica", "key": "athleisure", "label": "athleisure", "enabled": False,
     "query_terms": ["athleisure", "sporty chic", "sportivo da citta'"],
     "guidance": "capi sportivi pensati per la citta': leggings, felpe e tute curate, sneakers pulite, "
                 "tessuti tecnici dal taglio elegante."},
    # --- Condizioni: si ricavano dalle caratteristiche gia' salvate ---
    {"facet": "condizione", "key": "pioggia", "label": "per la pioggia",
     "query_terms": ["pioggia", "piov*", "piovos*", "temporal*", "acquazzon*"],
     "guidance": "serve sotto la pioggia: impermeabile.",
     "from_features": [["impermeabile"]]},
    {"facet": "condizione", "key": "neve", "label": "per la neve",
     "query_terms": ["neve", "nevica*", "innevat*"],
     "guidance": "serve sulla neve: invernale o imbottito e impermeabile.",
     "from_features": [["invernale", "impermeabile"], ["imbottito", "impermeabile"]],
     "excluded_subcategories": CARRIED_ACCESSORIES,
     "opposite_conditions": ["caldo"]},
    {"facet": "condizione", "key": "freddo", "label": "per il freddo",
     "query_terms": ["freddo", "fredd*", "gelo", "gelid*", "sotto zero",
                     "caldo", "calda", "calde", "caldi", "tiene caldo", "tengono caldo"],
     "guidance": "tiene caldo: invernale, imbottito o termico.",
     "from_features": [["invernale"], ["imbottito"], ["termico"]],
     "excluded_subcategories": CARRIED_ACCESSORIES,
     "opposite_conditions": ["caldo"]},
    {"facet": "condizione", "key": "caldo", "label": "per il caldo",
     # "caldo" da solo e' un capo che scalda ("qualcosa di caldo", "maglione caldo"): e' per il
     # freddo. Per il caldo valgono le frasi sul tempo ("quando fa caldo", "con il caldo").
     "query_terms": ["fa caldo", "fara caldo", "faccia caldo", "con il caldo", "col caldo", "al caldo",
                     "giornate calde", "giorni caldi", "clima caldo", "paesi caldi", "afa", "afos*", "torrid*",
                     # "fresco" da solo e' un capo che rinfresca; "serate fresche" e' mezza stagione.
                     "fresco", "fresca", "freschi", "fresche", "che rinfresca"],
     "guidance": "fresco per il caldo: estivo.",
     "from_features": [["estivo"]],
     "excluded_subcategories": CARRIED_ACCESSORIES,
     "opposite_conditions": ["freddo", "neve"],
     "category_terms": [{"terms": LIGHT_WORDS, "subcategories": LIGHT_SUMMER_SUBCATEGORIES,
                         "yields_to": ["freddo", "mezza stagione"]}]},
    {"facet": "condizione", "key": "vento", "label": "per il vento",
     "query_terms": ["vento", "ventos*", "raffich*"],
     "guidance": "protegge dal vento: antivento.",
     "from_features": [["antivento"]]},
    {"facet": "condizione", "key": "mezza stagione", "label": "di mezza stagione",
     "query_terms": ["mezza stagione", "mezze stagioni", "fa fresco", "fara fresco", "quando fa fresco",
                     "serata fresca", "serate fresche", "sera fresca", "sere fresche", "giornata fresca",
                     "giornate fresche", "aria fresca", "clima fresco", "mattine fresche", "mattina fresca"],
     "guidance": "primavera e autunno.",
     "from_features": [["primaverile"], ["autunnale"]],
     "excluded_subcategories": CARRIED_ACCESSORIES,
     "category_terms": [{"terms": LIGHT_WORDS, "subcategories": LIGHT_MIDSEASON_SUBCATEGORIES,
                         "yields_to": ["freddo", "caldo"]}]},
]


def default_rows() -> list[dict[str, Any]]:
    from trovai_pipeline.occasion_tree import OCCASION_TREE

    return [*DEFAULT_FACETS, *OCCASION_TREE]


def ensure_facet_schema(conn) -> None:
    """Tabella della lista, valori dei prodotti e impronte di cio' che Gemini ha letto."""
    conn.execute("""
        CREATE TABLE IF NOT EXISTS facet_vocabulary (
            facet TEXT NOT NULL,
            key TEXT NOT NULL,
            label TEXT NOT NULL,
            query_terms TEXT[] NOT NULL DEFAULT '{}',
            guidance TEXT,
            from_features JSONB NOT NULL DEFAULT '[]',
            from_styles TEXT[] NOT NULL DEFAULT '{}',
            excluded_subcategories TEXT[] NOT NULL DEFAULT '{}',
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            origin TEXT NOT NULL DEFAULT 'utente' CHECK (origin IN ('predefinita', 'utente')),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (facet, key)
        )
    """)
    for column, kind in (("excluded_subcategories", "TEXT[] NOT NULL DEFAULT '{}'"),
                         # Occasioni (occasion_tree.py): albero, tecnico, valori impliciti, sinonimi per Gemini.
                         ("parent", "TEXT"), ("technical", "BOOLEAN NOT NULL DEFAULT FALSE"),
                         ("implied_formality", "TEXT[] NOT NULL DEFAULT '{}'"),
                         ("implied_conditions", "TEXT[] NOT NULL DEFAULT '{}'"),
                         ("implied_features", "TEXT[] NOT NULL DEFAULT '{}'"),
                         ("gemini_terms", "TEXT[] NOT NULL DEFAULT '{}'"),
                         # Parole che valgono solo per alcune categorie ("leggera": mezza stagione per
                         # una giacca, per il caldo per una maglietta) e cedono ad altre condizioni.
                         ("category_terms", "JSONB NOT NULL DEFAULT '[]'::jsonb"),
                         # Occasione "in casa": i suoi prodotti non salgono per il clima in
                         # un'occasione fuori casa (pantofole calde per "outfit da montagna").
                         ("indoor", "BOOLEAN NOT NULL DEFAULT FALSE"),
                         # Condizioni opposte (caldo / freddo): se l'utente ne chiede una, il clima
                         # opposto di un'occasione non conta nemmeno per l'ordine.
                         ("opposite_conditions", "TEXT[] NOT NULL DEFAULT '{}'"),
                         # Stili vicini (estetica e formalita'), dal piu' vicino: li usa il "Si'"
                         # "Vuoi vedere anche ... in stile ...?". simili_gemini = cio' che Gemini ha
                         # scritto l'ultima volta: se simili e' diverso, l'ha corretto una persona e
                         # la pipeline non lo tocca piu'.
                         ("simili", "TEXT[] NOT NULL DEFAULT '{}'"),
                         ("simili_gemini", "TEXT[]")):
        conn.execute(f"ALTER TABLE facet_vocabulary ADD COLUMN IF NOT EXISTS {column} {kind}")
    conn.execute("ALTER TABLE facet_vocabulary DROP CONSTRAINT IF EXISTS facet_vocabulary_facet_check")
    conn.execute("ALTER TABLE facet_vocabulary ADD CONSTRAINT facet_vocabulary_facet_check "
                 "CHECK (facet IN ('formalita', 'estetica', 'condizione', 'occasione'))")
    for row in default_rows():
        conn.execute("""
            INSERT INTO facet_vocabulary (facet, key, label, query_terms, guidance, from_features, from_styles,
                                          excluded_subcategories, parent, technical, implied_formality,
                                          implied_conditions, implied_features, gemini_terms, category_terms, indoor,
                                          opposite_conditions, enabled, origin)
            VALUES (?, ?, ?, CAST(? AS TEXT[]), ?, CAST(? AS JSONB), CAST(? AS TEXT[]), CAST(? AS TEXT[]), ?, ?,
                    CAST(? AS TEXT[]), CAST(? AS TEXT[]), CAST(? AS TEXT[]), CAST(? AS TEXT[]), CAST(? AS JSONB), ?,
                    CAST(? AS TEXT[]), ?, 'predefinita')
            ON CONFLICT (facet, key) DO UPDATE SET
                label = excluded.label, query_terms = excluded.query_terms, guidance = excluded.guidance,
                from_features = excluded.from_features, from_styles = excluded.from_styles,
                excluded_subcategories = excluded.excluded_subcategories, parent = excluded.parent,
                technical = excluded.technical, implied_formality = excluded.implied_formality,
                implied_conditions = excluded.implied_conditions, implied_features = excluded.implied_features,
                gemini_terms = excluded.gemini_terms, category_terms = excluded.category_terms,
                indoor = excluded.indoor, opposite_conditions = excluded.opposite_conditions, updated_at = CURRENT_TIMESTAMP
            WHERE facet_vocabulary.origin = 'predefinita'
        """, (row["facet"], row["key"], row["label"], list(row.get("query_terms") or []), row.get("guidance"),
              json.dumps(row.get("from_features") or []), list(row.get("from_styles") or []),
              list(row.get("excluded_subcategories") or []), row.get("parent"), bool(row.get("technical")),
              list(row.get("implied_formality") or []), list(row.get("implied_conditions") or []),
              list(row.get("implied_features") or []), list(row.get("gemini_terms") or []),
              json.dumps(row.get("category_terms") or []), bool(row.get("indoor")),
              list(row.get("opposite_conditions") or []), row.get("enabled", True)))
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_product_facets (
            product_id BIGINT NOT NULL REFERENCES catalog_products(id) ON DELETE CASCADE,
            facet TEXT NOT NULL,
            value TEXT NOT NULL,
            source TEXT NOT NULL CHECK (source IN ('gemini', 'caratteristiche', 'stile')),
            confidence TEXT NOT NULL CHECK (confidence IN ('alta', 'buona', 'media')),
            PRIMARY KEY (product_id, facet, value, source)
        )
    """)
    # Tabelle create prima del livello "buona".
    conn.execute("ALTER TABLE catalog_product_facets DROP CONSTRAINT IF EXISTS catalog_product_facets_confidence_check")
    conn.execute("ALTER TABLE catalog_product_facets ADD CONSTRAINT catalog_product_facets_confidence_check "
                 "CHECK (confidence IN ('alta', 'buona', 'media'))")
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_facet_checks (
            product_id BIGINT PRIMARY KEY REFERENCES catalog_products(id) ON DELETE CASCADE,
            input_sha256 TEXT NOT NULL,
            checked_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    api_roles = [row[0] for row in conn.execute(
        "SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')").fetchall()]
    # Riletture chieste dal controllo con i vettori: una sola volta per tag e lettura.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_facet_reviews (
            product_id BIGINT NOT NULL REFERENCES catalog_products(id) ON DELETE CASCADE,
            facet TEXT NOT NULL,
            value TEXT NOT NULL,
            input_sha256 TEXT NOT NULL,
            confirmed BOOLEAN NOT NULL,
            reason TEXT,
            reviewed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (product_id, facet, value, input_sha256)
        )
    """)
    # Impronta della lista degli stili quando Gemini ha scritto i vicini: si rifa' solo se cambia.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS facet_similar_checks (
            facet TEXT PRIMARY KEY,
            signature TEXT NOT NULL,
            checked_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    for table in ("facet_vocabulary", "catalog_product_facets", "catalog_facet_checks", "catalog_facet_reviews",
                  "facet_similar_checks"):
        conn.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        for role in ["PUBLIC", *api_roles]:
            conn.execute(f"REVOKE ALL ON TABLE {table} FROM {role}")


@dataclass(frozen=True)
class FacetValue:
    facet: str
    key: str
    label: str
    guidance: str
    from_features: tuple[tuple[str, ...], ...] = ()
    from_styles: tuple[str, ...] = ()
    excluded_subcategories: tuple[str, ...] = ()
    parent: str | None = None
    technical: bool = False
    # Occasioni: stile e clima che sottintendono (occasion_tree.py). Condizioni: climi opposti.
    implied_formality: tuple[str, ...] = ()
    implied_conditions: tuple[str, ...] = ()
    opposite_conditions: tuple[str, ...] = ()


def load_facets(conn) -> list[FacetValue]:
    rows = conn.execute("""
        SELECT facet, key, label, COALESCE(guidance, label), from_features, from_styles, excluded_subcategories,
               parent, technical, implied_formality, implied_conditions, opposite_conditions
        FROM facet_vocabulary WHERE enabled ORDER BY facet, key
    """).fetchall()
    result = []
    for (facet, key, label, guidance, from_features, from_styles, excluded_subcategories, parent, technical,
         implied_formality, implied_conditions, opposite_conditions) in rows:
        groups = json.loads(from_features) if isinstance(from_features, str) else from_features or []
        result.append(FacetValue(facet, key, label, guidance,
                                 tuple(tuple(str(f) for f in g) for g in groups if isinstance(g, list) and g),
                                 tuple(from_styles or ()), tuple(excluded_subcategories or ()), parent, bool(technical),
                                 tuple(implied_formality or ()), tuple(implied_conditions or ()),
                                 tuple(opposite_conditions or ())))
    return result


def _replace(conn, source: str, rows: Iterable[tuple[int, str, str, str]], *, products: Iterable[int] | None = None) -> int:
    """Sostituisce i valori di una fonte (di tutti i prodotti o solo di quelli indicati)."""
    if products is None:
        conn.execute("DELETE FROM catalog_product_facets WHERE source = ?", (source,))
    else:
        ids = list(products)
        if ids:
            conn.execute("DELETE FROM catalog_product_facets WHERE source = ? AND product_id = ANY(?)", (source, ids))
    rows = list(rows)
    if rows:
        conn.executemany("INSERT INTO catalog_product_facets (product_id, facet, value, source, confidence) "
                         "VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
                         [(pid, facet, value, source, conf) for pid, facet, value, conf in rows])
    return len(rows)


# ---------------------------------------------------------------------------
# Regole gratuite: condizioni dalle caratteristiche, vecchi stili


RELIABLE_FEATURE_SOURCES = frozenset({"testo", "dati", "gemini"})


def conditions_from_features(features: Mapping[str, set[str]], values: Iterable[FacetValue],
                             subcategory: str | None = None) -> list[tuple[str, str]]:
    """Condizioni di un prodotto dalle sue caratteristiche ({caratteristica: fonti}).

    Una condizione non vale per le categorie che esclude (freddo per uno zaino).

    Un gruppo vale se ci sono tutte le sue caratteristiche; confidenza alta se ognuna viene
    da una fonte affidabile (testo, dati, Gemini), media se qualcuna viene solo dalla foto.
    """
    found: dict[str, str] = {}
    for value in values:
        if value.facet != "condizione" or (subcategory and subcategory in value.excluded_subcategories):
            continue
        for group in value.from_features:
            if not all(f in features for f in group):
                continue
            confidence = "alta" if all(features[f] & RELIABLE_FEATURE_SOURCES for f in group) else "media"
            if found.get(value.key) != "alta":
                found[value.key] = confidence
    return sorted(found.items())


def apply_facet_rules(conn) -> dict[str, int]:
    """Condizioni dalle caratteristiche e vecchi stili convertiti: nessun costo."""
    values = load_facets(conn)
    features: dict[int, dict[str, set[str]]] = {}
    for product_id, feature, source in conn.execute("""
        SELECT found.product_id, found.feature, found.source
        FROM catalog_product_features AS found
        JOIN feature_vocabulary AS vocabulary ON vocabulary.key = found.feature AND vocabulary.enabled
        WHERE vocabulary.kind IN ('caratteristica', 'stile')
    """).fetchall():
        features.setdefault(int(product_id), {}).setdefault(feature, set()).add(source)
    subcategories = dict(conn.execute("SELECT id, sottocategoria FROM catalog_products").fetchall())
    conditions = [(pid, "condizione", key, conf) for pid, found in features.items()
                  for key, conf in conditions_from_features(found, values, subcategories.get(pid))]
    # Vecchi stili (elegante, sportivo, streetwear, outdoor) solo per chi Gemini non ha letto.
    read = {int(r[0]) for r in conn.execute("SELECT product_id FROM catalog_facet_checks").fetchall()}
    by_style: dict[str, list[FacetValue]] = {}
    for value in values:
        for style in value.from_styles:
            by_style.setdefault(style, []).append(value)
    converted = [(pid, value.facet, value.key, "media")
                 for pid, found in features.items() if pid not in read
                 for style in found for value in by_style.get(style, [])]
    return {
        "facce_condizioni": _replace(conn, "caratteristiche", conditions),
        "facce_dai_vecchi_stili": _replace(conn, "stile", converted),
    }


# ---------------------------------------------------------------------------
# Gemini: formalita' ed estetica


def _photo_summary(tags: Any) -> dict[str, Any]:
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except ValueError:
            return {}
    if not isinstance(tags, Mapping):
        return {}
    keep = ("tipo_articolo", "materiale_visivo", "finiture", "forma", "stile", "fantasia", "descrizione_visiva")
    return {key: tags.get(key) for key in keep if tags.get(key)}


def product_inputs(conn) -> dict[int, dict[str, Any]]:
    """Per ogni prodotto: titolo, marca, categoria, descrizione e cio' che la sua foto ha detto."""
    rows = conn.execute("""
        SELECT products.id,
               concat_ws(' . ', products.source_title, NULLIF(products.canonical_title, products.source_title)),
               products.brand, products.sottocategoria, products.description,
               (SELECT assets.visual_tags_json
                FROM product_variants AS variants
                JOIN merchant_offers AS offers ON offers.variant_id = variants.id
                JOIN offer_visual_enrichments AS links ON links.offer_id = offers.id
                JOIN catalog_image_ai_assets AS assets ON assets.id = links.asset_id
                WHERE variants.product_id = products.id AND assets.visual_tags_json IS NOT NULL
                ORDER BY offers.id LIMIT 1)
        FROM catalog_products AS products
    """).fetchall()
    return {int(pid): {"titolo": title or "", "marca": brand or "", "categoria": sub or "",
                       "descrizione": (desc or "")[:800], "foto": _photo_summary(tags)}
            for pid, title, brand, sub, desc, tags in rows}


MAX_PHOTOS_PER_PRODUCT = 5


def product_photos(conn) -> dict[int, tuple[str, str, tuple[str, ...]]]:
    """Per ogni prodotto la foto gia' analizzata (la stessa della scheda visiva), la sua impronta e le
    altre foto del feed (foto grande, retro, dettagli). L'impronta cambia anche quando arriva una foto
    in piu': il prodotto si rilegge."""
    if not conn.execute("SELECT to_regclass(current_schema() || '.offer_visual_enrichments') IS NOT NULL").fetchone()[0]:
        return {}  # nessuna foto ancora analizzata
    rows = conn.execute("""
        SELECT products.id, photo.image_link, photo.image_sha256, photo.extra_image_links
        FROM catalog_products AS products
        JOIN LATERAL (
            SELECT assets.image_link, assets.image_sha256, COALESCE(offers.extra_image_links, '{}') AS extra_image_links
            FROM product_variants AS variants
            JOIN merchant_offers AS offers ON offers.variant_id = variants.id
            JOIN offer_visual_enrichments AS links ON links.offer_id = offers.id
            JOIN catalog_image_ai_assets AS assets ON assets.id = links.asset_id
            WHERE variants.product_id = products.id AND assets.visual_tags_json IS NOT NULL
            ORDER BY offers.id LIMIT 1
        ) AS photo ON TRUE
    """).fetchall()
    out: dict[int, tuple[str, str, tuple[str, ...]]] = {}
    for pid, link, sha, extras in rows:
        if not link:
            continue
        others = tuple(u for u in dict.fromkeys(extras or []) if u and u != link)[:MAX_PHOTOS_PER_PRODUCT - 1]
        out[int(pid)] = (str(link), str(sha) + ("|" + "|".join(others) if others else ""), others)
    return out


def photo_links(photo: tuple[str, ...]) -> list[str]:
    """Le foto del prodotto in ordine: 1 = la principale, poi le altre del feed."""
    return [photo[0], *(photo[2] if len(photo) > 2 else ())]


def photo_parts(images: Iterable[tuple[int, bytes, str]], types: Any) -> list[Any]:
    """Foto dopo il testo, ognuna preceduta da prodotto e numero ("Foto 2 del prodotto id 7")."""
    parts: list[Any] = []
    count: dict[int, int] = {}
    for product_id, data, mime in images:
        count[product_id] = count.get(product_id, 0) + 1
        parts += [f"Foto {count[product_id]} del prodotto id {product_id}:", types.Part.from_bytes(data=data, mime_type=mime)]
    return parts


def download_photo(link: str, download: Callable[[str], tuple[bytes, str]]) -> tuple[bytes, str, str]:
    """La foto grande (si vedono imbottitura, felpatura, fodera), rimpicciolita se troppo
    pesante; solo se non si scarica, la miniatura del negozio. Restituisce anche la provenienza
    ("originale", "ridotta", "miniatura")."""
    from trovai_pipeline.image_embeddings import download_for_gemini

    data, mime, source, _ = download_for_gemini(link, download, max_bytes=MAX_BYTES_PER_PHOTO)
    return data, mime, source


def facets_signature(values: Iterable[FacetValue]) -> str:
    asked = [v for v in values if v.facet in READ_FACETS]
    return FACET_PROMPT_VERSION + json.dumps(
        [[v.facet, v.key, v.label, v.guidance, v.parent, list(v.implied_formality), list(v.implied_conditions),
          v.technical] for v in sorted(asked, key=lambda v: (v.facet, v.key))], ensure_ascii=False)


def coherent_occasions(occasions: list[tuple[str, str]], conditions: Iterable[str],
                       values: Iterable[FacetValue]) -> list[tuple[str, str]]:
    """Rete di sicurezza: via le occasioni con un clima opposto a quello del prodotto (un piumino per il
    freddo non e' da mare). Gemini e' istruito a non darle; se capita, non si salvano."""
    values = list(values)
    opposite = {v.key: set(v.opposite_conditions) for v in values if v.facet == "condizione"}
    climate = {v.key: set(v.implied_conditions) for v in values if v.facet == "occasione"}
    product = set(conditions)
    clash = {o for c in product for o in opposite.get(c, ())}
    clash |= {o for o, opp in opposite.items() if opp & product}
    return [(key, conf) for key, conf in occasions if not (climate.get(key, set()) & clash)]


def input_sha(item: Mapping[str, Any], signature: str) -> str:
    return hashlib.sha256((json.dumps(item, ensure_ascii=False, sort_keys=True) + signature).encode()).hexdigest()


def facet_prompt(products: list[tuple[int, Mapping[str, Any]]], values: list[FacetValue],
                 with_photo: Iterable[int] = ()) -> str:
    def guide(facet: str) -> str:
        return "\n".join(f"- {v.key}: {v.guidance}" for v in values if v.facet == facet)

    def tree(parent: str | None = None, depth: int = 0) -> list[str]:
        lines = []
        for v in values:
            if v.facet == "occasione" and v.parent == parent:
                implied = "; ".join(part for part in (
                    f"stile {' o '.join(v.implied_formality)}" if v.implied_formality else "",
                    f"clima {' e '.join(v.implied_conditions)}" if v.implied_conditions else "",
                    "serve un prodotto fatto apposta" if v.technical else "") if part)
                lines.append(f"{'  ' * depth}- {v.key}: {v.guidance}" + (f" [{implied}]" if implied else ""))
                lines += tree(v.key, depth + 1)
        return lines

    photo_ids = {str(pid) for pid in with_photo}
    payload = [{"id": str(pid), **item} for pid, item in products]
    photos = ("" if not photo_ids else f"""
FOTO: dopo questo testo ricevi le foto dei prodotti con id {", ".join(sorted(photo_ids, key=int))}, ognuna
preceduta dal suo id e dal numero (Foto 1 e' la principale, le altre mostrano retro e dettagli). Guardala con attenzione: e' la fonte piu' affidabile per i dettagli che decidono le
condizioni e la formalita' (imbottitura, interno felpato, fodera, spessore e peso del tessuto, membrana,
cuciture, finiture). Se la foto e la descrizione scritta della foto non coincidono, vale la foto.
""")
    return f"""Sei un esperto di moda che cataloga prodotti. Per ogni prodotto indica quattro cose, scegliendo SOLO
dalle liste (usa esattamente le chiavi):

FORMALITA' (quanto e' formale), uno o due livelli vicini, sempre almeno uno:
{guide("formalita")}

ESTETICA (che look ha, non a cosa serve), da zero a due; lista vuota se il capo non ha un look preciso:
{guide("estetica")}

CONDIZIONI (con che tempo si usa), da zero a piu'; lista vuota se il capo non e' fatto per un tempo preciso:
{guide("condizione")}

OCCASIONI (dove si puo' indossare o usare), TUTTI i nodi adatti di questo albero (rientro = nodo piu'
specifico; tra parentesi quadre lo stile e il clima che l'occasione sottintende):
{chr(10).join(tree())}

REGOLE:
- Giudica il prodotto com'e' davvero, usando titolo, descrizione e cio' che la foto ha mostrato. Il nome
  della marca da solo non basta (un capo di una marca sportiva puo' essere casual).
- Per ogni valore indica "confidenza": "alta" se un esperto lo direbbe senza dubbi, "media" se e' probabile,
  "bassa" se e' solo possibile.
- Formalita': due livelli solo se il capo sta davvero bene in entrambi (mocassini: smart casual ed elegante;
  una felpa: solo casual). Lo sportivo tecnico e' per capi fatti per fare sport, non per un look sportivo.
- Estetica: descrive l'aspetto. Una giacca tecnica portata in citta' e' gorpcore anche se non si usa in montagna.
- Condizioni: giudica il capo da indizi concreti nella scheda o nella foto, anche se il negozio non nomina
  la stagione: imbottitura, piumino, tessuto felpato o pesante, lana spessa, fodera calda -> freddo; tessuti
  leggeri, lino, traforati -> caldo; membrana o trattamento impermeabile -> pioggia. Senza indizi concreti
  non indicare nulla. Borse, zaini, valigie, portafogli e cinture non scaldano e non rinfrescano: per loro
  solo pioggia e vento.
- Occasioni: TUTTE quelle in cui una persona indosserebbe o userebbe davvero questo prodotto, non solo
  quella principale: un prodotto ha di solito diverse occasioni, anche in rami diversi dell'albero. Esempi:
  un completo scuro -> matrimonio invitato, testimone, battesimo comunione, funerale, laurea, colloquio, cena di
  lavoro, teatro, gala; un piumino caldo -> montagna, campeggio, tempo libero, commissioni, viaggio; sneakers
  bianche in pelle -> tempo libero, universita, uscita con amici, aperitivo, citta d'arte, viaggio. Metti i nodi
  specifici adatti e anche quelli sopra quando il prodotto va bene per tutto il loro ramo.
- Ogni occasione deve rispettare le caratteristiche del prodotto, mai a caso: lo stile del prodotto deve
  essere compatibile con quello dell'occasione (una felpa non e' da gala); il clima dell'occasione non puo'
  essere opposto a quello del prodotto (un piumino non e' da mare); i nodi "serve un prodotto fatto apposta"
  solo per prodotti fatti per quello (una ciabatta in Gore-Tex non e' da trekking, sneakers da citta' non
  sono da corsa). Il colore e la marca da soli non bastano. Se un'occasione e' plausibile ma non certa:
  confidenza "media"; se non e' adatta, non metterla. Lista vuota se nessuna occasione e' adatta.

{photos}
Restituisci SOLO JSON: [{{"id": "...", "formalita": [{{"value": "...", "confidenza": "alta"}}],
"estetica": [{{"value": "...", "confidenza": "media"}}], "condizioni": [{{"value": "...", "confidenza": "alta"}}],
"occasioni": [{{"value": "...", "confidenza": "alta"}}]}}]

{json.dumps(payload, ensure_ascii=False)}"""


def verified_values(answer: Any, allowed: set[str]) -> list[tuple[str, str]]:
    """Valori della lista con confidenza alta o media (le letture incerte non si salvano)."""
    if not isinstance(answer, list):
        return []
    found: dict[str, str] = {}
    for item in answer:
        if not isinstance(item, Mapping):
            continue
        value, confidence = item.get("value"), str(item.get("confidenza") or "").lower()
        if isinstance(value, str) and value in allowed and confidence in CONFIDENCES and found.get(value) != "alta":
            found[value] = confidence
    return list(found.items())


@dataclass
class FacetStats:
    prodotti_letti: int = 0
    formalita_assegnate: int = 0
    estetiche_assegnate: int = 0
    occasioni_assegnate: int = 0
    condizioni_assegnate: int = 0
    foto_inviate: int = 0
    foto_non_scaricate: int = 0
    foto_ridotte: int = 0
    foto_in_miniatura: int = 0
    gia_letti: int = 0
    blocchi_falliti: int = 0
    tag_sospetti: int = 0
    tag_confermati: int = 0
    tag_tolti: int = 0

    def as_dict(self) -> dict[str, int]:
        return {f"facce_{key}": value for key, value in asdict(self).items()}


def fit_photos(own: list[tuple[int, bytes, str]]) -> list[tuple[int, bytes, str]]:
    """Tutte le foto del prodotto, nessuna scartata: se insieme superano il peso di una chiamata, le
    piu' pesanti si ricomprimono in JPEG (lato lungo fino a 1600 px, piu' di quanto Gemini usi per
    guardarle) finche' ci stanno. Un prodotto con tante foto va in una chiamata da solo."""
    from trovai_pipeline.image_embeddings import shrink_photo

    if sum(len(i[1]) for i in own) <= MAX_PHOTO_BYTES_PER_CALL:
        return own
    share = MAX_PHOTO_BYTES_PER_CALL // max(1, len(own))
    fitted: list[tuple[int, bytes, str]] = []
    for product_id, data, mime in own:
        if len(data) > share:
            try:
                data, mime = shrink_photo(data, max_bytes=share)
            except Exception as exc:  # Pillow mancante o foto illeggibile: resta com'e'
                print(f"Foto del prodotto {product_id} non ricompressa: {str(exc)[:80]}")
        fitted.append((product_id, data, mime))
    return fitted


def _batches(todo: list[tuple[int, Mapping[str, Any], str]], batch_size: int, photos: Mapping[int, tuple[str, ...]],
             download: Callable[[str], tuple[bytes, str]] | None, stats: FacetStats):
    """Gruppi di prodotti per una chiamata, con le loro foto (la principale e le altre del feed, nello
    stesso ordine): al massimo ``batch_size`` prodotti e MAX_PHOTO_BYTES_PER_CALL byte di foto.
    Restituisce (inizio, prodotti, foto, id senza foto). Senza la principale il prodotto si rilegge
    al passaggio dopo; una foto in piu' che non si scarica si salta."""
    batch: list[tuple[int, Mapping[str, Any], str]] = []
    images: list[tuple[int, bytes, str]] = []
    missing: set[int] = set()
    size = start = 0
    for index, entry in enumerate(todo):
        product_id = entry[0]
        own: list[tuple[int, bytes, str]] = []
        lost = False
        if download is not None and product_id in photos:
            for number, link in enumerate(photo_links(photos[product_id]), start=1):
                try:
                    data, mime, source = download_photo(link, download)
                except Exception as exc:
                    if number == 1:
                        lost = True
                        stats.foto_non_scaricate += 1
                        print(f"Foto non scaricata per il prodotto {product_id}: {str(exc)[:120]}")
                        break
                    print(f"Foto {number} non scaricata per il prodotto {product_id}: {str(exc)[:120]}")
                    break  # le foto restano numerate senza buchi
                if source == "ridotta":
                    stats.foto_ridotte += 1
                elif source == "miniatura":
                    stats.foto_in_miniatura += 1
                    print(f"Foto grande non scaricata per il prodotto {product_id}: letta la miniatura.")
                own.append((product_id, data, mime))
        own = fit_photos(own)
        weight = sum(len(i[1]) for i in own)
        too_heavy = bool(own) and size + weight > MAX_PHOTO_BYTES_PER_CALL
        if batch and (len(batch) >= batch_size or too_heavy):
            yield start, batch, images, missing
            batch, images, missing, size, start = [], [], set(), 0, index
        batch.append(entry)
        if lost:
            missing.add(product_id)
        if own:
            images.extend(own)
            size += weight
            stats.foto_inviate += len(own)
    if batch:
        yield start, batch, images, missing


def enrich_facets_with_gemini(conn, generate: Callable[..., str], *, limit: int = 0,
                              batch_size: int = FACET_BATCH_SIZE, stats: FacetStats | None = None,
                              download: Callable[[str], tuple[bytes, str]] | None = None) -> FacetStats:
    """Gemini legge formalita', estetica, condizioni e occasioni dei prodotti nuovi o cambiati (dati,
    foto o lista). Con ``download`` riceve anche la foto vera di ogni prodotto, non solo la sua
    descrizione scritta; un prodotto la cui foto non si scarica viene riletto al passaggio dopo."""
    stats = stats or FacetStats()
    values = [v for v in load_facets(conn) if v.facet in READ_FACETS]
    if not values:
        return stats
    allowed = {facet: {v.key for v in values if v.facet == facet} for facet in READ_FACETS}
    excluded_by_condition = {v.key: {c.strip().lower() for c in v.excluded_subcategories}
                             for v in values if v.facet == "condizione"}
    # Con le foto vere la lettura cambia (e si rifa' quando cambia la foto).
    photos = product_photos(conn) if download is not None else {}
    signature = facets_signature(values) + (" con foto" if download is not None else "")
    done = dict(conn.execute("SELECT product_id, input_sha256 FROM catalog_facet_checks").fetchall())
    from trovai_pipeline.pipeline_state import step_state

    state = step_state(conn, "facce")  # fatto / fallito / da rivedere per prodotto
    todo = []
    for product_id, item in sorted(product_inputs(conn).items()):
        if not state.selects(product_id):
            continue
        photo_sha = photos.get(product_id, ("", ""))[1]
        sha = input_sha({**item, "foto_vera": photo_sha} if download is not None else item, signature)
        if done.get(product_id) == sha:
            stats.gia_letti += 1
            state.done([product_id])
            continue
        if not item["titolo"].strip() and not item["foto"]:
            continue
        todo.append((product_id, item, sha))
    if limit > 0:
        todo = todo[:limit]
    failed_in_a_row = 0
    for start, batch, images, missing in _batches(todo, batch_size, photos, download, stats):
        try:
            prompt = facet_prompt([(pid, item) for pid, item, _ in batch], values, [pid for pid, _, _ in images])
            conn.commit()  # nessuna transazione aperta durante l'attesa di Gemini
            reply = json.loads(generate(prompt, images) if images else generate(prompt))
        except Exception as exc:  # registrato: i prodotti verranno ripresi al prossimo passaggio
            stats.blocchi_falliti += 1
            failed_in_a_row += 1
            print(f"ERRORE Gemini facce {start + 1}-{start + len(batch)}: {type(exc).__name__}: {str(exc)[:200]}")
            state.failed([pid for pid, _, _ in batch], exc)
            conn.commit()
            if failed_in_a_row >= MAX_FAILED_BATCHES_IN_A_ROW:
                raise RuntimeError("Gemini non risponde: facce interrotte, il lavoro fatto e' salvato.") from exc
            continue
        failed_in_a_row = 0
        answers = {str(item.get("id")): item for item in reply if isinstance(item, Mapping)} \
            if isinstance(reply, list) else {}
        rows: list[tuple[int, str, str, str]] = []
        read: list[tuple[int, str]] = []
        for product_id, item, sha in batch:
            answer = answers.get(str(product_id))
            if answer is None:
                state.failed([product_id], "nessuna risposta per questo prodotto")
                continue  # senza risposta: verra' ripreso
            formality = verified_values(answer.get("formalita"), allowed["formalita"])
            aesthetics = verified_values(answer.get("estetica"), allowed["estetica"])
            rows += [(product_id, "formalita", key, conf) for key, conf in formality]
            rows += [(product_id, "estetica", key, conf) for key, conf in aesthetics]
            # Condizioni giudicate da Gemini: sicure -> "buona" (mai "alta"), probabili -> "media";
            # mai quelle che non valgono per la categoria (freddo per uno zaino).
            subcategory = (item.get("categoria") or "").strip().lower()
            conditions = [(key, "buona" if conf == "alta" else "media")
                          for key, conf in verified_values(answer.get("condizioni"), allowed["condizione"])
                          if subcategory not in excluded_by_condition.get(key, ())]
            rows += [(product_id, "condizione", key, conf) for key, conf in conditions]
            stats.condizioni_assegnate += len(conditions)
            # Tutte le occasioni adatte, ma mai con un clima opposto a quello del prodotto.
            occasions = coherent_occasions(verified_values(answer.get("occasioni"), allowed["occasione"]),
                                           [key for key, _ in conditions], values)
            rows += [(product_id, "occasione", key, conf) for key, conf in occasions]
            stats.occasioni_assegnate += len(occasions)
            if product_id in missing:
                continue  # letto senza la foto: si tengono i valori, ma si rilegge al passaggio dopo
            read.append((product_id, sha))
            state.done([product_id])
            stats.prodotti_letti += 1
            stats.formalita_assegnate += len(formality)
            stats.estetiche_assegnate += len(aesthetics)
        ids = [pid for pid, _ in read]
        _replace(conn, "gemini", rows, products=ids)
        # Letto da Gemini: la conversione dei vecchi stili non serve piu'.
        _replace(conn, "stile", [], products=ids)
        conn.executemany("""
            INSERT INTO catalog_facet_checks (product_id, input_sha256) VALUES (?, ?)
            ON CONFLICT (product_id) DO UPDATE SET input_sha256 = excluded.input_sha256, checked_at = CURRENT_TIMESTAMP
        """, read)
        conn.commit()
    return stats


def gemini_generate_facets(api_key: str, model: str) -> Callable[[str], str]:
    """Chiamata a Gemini con risposta JSON a schema fisso e nuovi tentativi sugli errori temporanei."""
    from google.genai import types

    from trovai_pipeline.ai_client import ai_client

    client = ai_client("facce", api_key)
    text = types.Schema(type=types.Type.STRING)
    value = types.Schema(type=types.Type.OBJECT, required=["value", "confidenza"], properties={
        "value": text, "confidenza": types.Schema(type=types.Type.STRING, enum=["alta", "media", "bassa"])})
    item = types.Schema(type=types.Type.OBJECT, required=["id", "formalita", "estetica", "condizioni", "occasioni"],
                        properties={
        "id": text,
        "formalita": types.Schema(type=types.Type.ARRAY, items=value),
        "estetica": types.Schema(type=types.Type.ARRAY, items=value),
        "condizioni": types.Schema(type=types.Type.ARRAY, items=value),
        "occasioni": types.Schema(type=types.Type.ARRAY, items=value),
    })
    config = types.GenerateContentConfig(response_mime_type="application/json",
                                         response_schema=types.Schema(type=types.Type.ARRAY, items=item), temperature=0)

    def generate(prompt: str, images: Iterable[tuple[int, bytes, str]] = ()) -> str:
        contents: list[Any] = [prompt]
        contents += photo_parts(images, types)
        response = client.models.generate_content(model=model, contents=contents, config=config)
        return response.text or "[]"

    return generate


# ---------------------------------------------------------------------------
# Stili vicini: una chiamata a Gemini per tutta la lista, rifatta solo quando la lista cambia.

SIMILAR_FACETS = ("estetica", "formalita")
MAX_SIMILAR_STYLES = 3


def similar_signature(values: Iterable[tuple[str, str, str]]) -> str:
    """Impronta della lista (chiave, nome, descrizione) di una faccia."""
    payload = json.dumps(sorted(values), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def similar_styles_prompt(facet: str, values: list[tuple[str, str, str]]) -> str:
    what = "stili (look) di abbigliamento" if facet == "estetica" else "livelli di formalita' dell'abbigliamento"
    lines = "\n".join(f"- {key} ({label}): {guidance}" for key, label, guidance in values)
    return f"""Ecco una lista di {what}, con la loro descrizione:
{lines}

Per OGNUNO indica da 1 a {MAX_SIMILAR_STYLES} voci della stessa lista che gli somigliano di piu', dalla piu'
vicina: quelle che una persona che cerca il primo accetterebbe piu' volentieri come alternativa.
Usa solo le chiavi scritte sopra, mai la voce stessa, mai voci opposte.

Restituisci SOLO JSON: [{{"key": "...", "simili": ["...", "..."]}}]"""


def verified_similar(answer: Any, keys: Iterable[str]) -> dict[str, list[str]]:
    """Solo chiavi della lista, mai la voce stessa, al massimo MAX_SIMILAR_STYLES, senza doppioni."""
    allowed = set(keys)
    result: dict[str, list[str]] = {}
    for item in answer if isinstance(answer, list) else []:
        if not isinstance(item, Mapping) or item.get("key") not in allowed:
            continue
        key = item["key"]
        near: list[str] = []
        for value in item.get("simili") or []:
            if value in allowed and value != key and value not in near:
                near.append(value)
        if near:
            result[key] = near[:MAX_SIMILAR_STYLES]
    return result


def enrich_similar_styles(conn, generate: Callable[[str], str], *, facets: Iterable[str] = SIMILAR_FACETS) -> dict[str, int]:
    """Gemini scrive gli stili vicini di ogni voce. Una chiamata per faccia, solo se la lista e'
    cambiata dall'ultima volta. Le correzioni a mano (simili diverso da simili_gemini) restano."""
    stats = {"stili_vicini_chiamate": 0, "stili_vicini_scritti": 0}
    for facet in facets:
        rows = conn.execute("""
            SELECT key, label, COALESCE(guidance, label) FROM facet_vocabulary
            WHERE facet = ? AND enabled ORDER BY key
        """, (facet,)).fetchall()
        values = [(r[0], r[1], r[2]) for r in rows]
        if len(values) < 2:
            continue
        signature = similar_signature(values)
        done = conn.execute("SELECT signature FROM facet_similar_checks WHERE facet = ?", (facet,)).fetchone()
        if done and done[0] == signature:
            continue
        conn.commit()  # nessuna transazione aperta durante l'attesa di Gemini
        found = verified_similar(json.loads(generate(similar_styles_prompt(facet, values))), [v[0] for v in values])
        stats["stili_vicini_chiamate"] += 1
        for key, near in found.items():
            updated = conn.execute("""
                UPDATE facet_vocabulary SET simili = CAST(? AS TEXT[]), simili_gemini = CAST(? AS TEXT[]),
                       updated_at = CURRENT_TIMESTAMP
                WHERE facet = ? AND key = ?
                  AND (simili = '{}' OR simili = simili_gemini)
            """, (near, near, facet, key))
            stats["stili_vicini_scritti"] += max(updated.rowcount or 0, 0)
        conn.execute("""
            INSERT INTO facet_similar_checks (facet, signature) VALUES (?, ?)
            ON CONFLICT (facet) DO UPDATE SET signature = excluded.signature, checked_at = CURRENT_TIMESTAMP
        """, (facet, signature))
        conn.commit()
    return stats


def gemini_generate_similar_styles(api_key: str, model: str) -> Callable[[str], str]:
    from google.genai import types

    from trovai_pipeline.ai_client import ai_client

    client = ai_client("stili_vicini", api_key)
    text = types.Schema(type=types.Type.STRING)
    item = types.Schema(type=types.Type.OBJECT, required=["key", "simili"], properties={
        "key": text, "simili": types.Schema(type=types.Type.ARRAY, items=text)})
    config = types.GenerateContentConfig(response_mime_type="application/json",
                                         response_schema=types.Schema(type=types.Type.ARRAY, items=item), temperature=0)

    def generate(prompt: str) -> str:
        response = client.models.generate_content(model=model, contents=prompt, config=config)
        return response.text or "[]"

    return generate


# ---------------------------------------------------------------------------
# Controllo con i vettori sulle occasioni


def occasion_vectors(conn) -> dict[str, dict[int, list[float]]]:
    """Vettore della foto di ogni prodotto per nodo dell'albero (stesso modello e dimensioni)."""
    from trovai_pipeline.catalog_occasions import _parse_vector
    from trovai_pipeline.image_embeddings import DIMENSIONS, MODEL_NAME

    rows = conn.execute("""
        SELECT found.value, found.product_id,
               (SELECT assets.embedding::text
                FROM product_variants AS variants
                JOIN merchant_offers AS offers ON offers.variant_id = variants.id
                JOIN offer_visual_enrichments AS links ON links.offer_id = offers.id
                JOIN catalog_image_ai_assets AS assets ON assets.id = links.asset_id
                WHERE variants.product_id = found.product_id AND assets.embedding IS NOT NULL
                  AND assets.embedding_model = ? AND assets.embedding_dimensions = ?
                ORDER BY offers.id LIMIT 1)
        FROM catalog_product_facets AS found
        WHERE found.facet = 'occasione' AND found.source = 'gemini'
    """, (MODEL_NAME, DIMENSIONS)).fetchall()
    groups: dict[str, dict[int, list[float]]] = {}
    for node, product_id, vector in rows:
        parsed = _parse_vector(vector)
        if parsed:
            groups.setdefault(node, {})[int(product_id)] = parsed
    return groups


def review_prompt(items: list[tuple[int, str, Mapping[str, Any]]], nodes: Mapping[str, FacetValue]) -> str:
    payload = [{"id": f"{pid}|{node}", "occasione": node,
                "significato": nodes[node].guidance if node in nodes else node, **item}
               for pid, node, item in items]
    return f"""Sei un esperto di moda molto severo. Ogni prodotto qui sotto ha ricevuto un'occasione d'uso, ma
sembra diverso dagli altri prodotti con la stessa occasione. Rispondi per ognuno: il prodotto e' DAVVERO
fatto per quell'occasione? "confirmed": true solo se una persona esperta lo direbbe senza dubbi; un
dettaglio tecnico, il colore o la marca non bastano. In "reason" il motivo in poche parole.

Restituisci SOLO JSON: [{{"id": "...", "confirmed": true/false, "reason": "..."}}]

{json.dumps(payload, ensure_ascii=False)}"""


def verify_occasions_with_vectors(conn, generate: Callable[[str], str], *,
                                  stats: FacetStats | None = None) -> FacetStats:
    """Fa rileggere a Gemini i tag di occasione sospetti secondo i vettori; toglie quelli non confermati.

    Per ogni nodo con abbastanza prodotti, un prodotto molto lontano da tutti gli altri (una ciabatta tra
    gli scarponi da trekking) viene riletto con la sola domanda "e' davvero da trekking?". I vettori non
    decidono mai da soli e non filtrano mai sul sito.
    """
    from trovai_pipeline.catalog_occasions import suspicious_tags

    stats = stats or FacetStats()
    values = load_facets(conn)
    nodes = {v.key: v for v in values if v.facet == "occasione"}
    flagged = suspicious_tags(occasion_vectors(conn))
    if not flagged:
        return stats
    inputs = product_inputs(conn)
    signature = facets_signature(values)
    reviewed = {(pid, value, sha) for pid, value, sha in conn.execute(
        "SELECT product_id, value, input_sha256 FROM catalog_facet_reviews WHERE facet = 'occasione'").fetchall()}
    todo = []
    for pid, node, _ in flagged:
        item = inputs.get(pid)
        if item is None:
            continue
        sha = input_sha(item, signature)
        if (pid, node, sha) not in reviewed:  # gia' riletto con questi stessi dati: non si ripete
            todo.append((pid, node, item, sha))
    stats.tag_sospetti += len(todo)
    for start in range(0, len(todo), FACET_BATCH_SIZE):
        batch = todo[start:start + FACET_BATCH_SIZE]
        try:
            conn.commit()  # nessuna transazione aperta durante l'attesa di Gemini
            reply = json.loads(generate(review_prompt([(pid, node, item) for pid, node, item, _ in batch], nodes)))
        except Exception as exc:
            stats.blocchi_falliti += 1
            print(f"ERRORE Gemini rilettura occasioni: {type(exc).__name__}: {str(exc)[:200]}")
            continue
        answers = {str(item.get("id")): item for item in reply if isinstance(item, Mapping)} \
            if isinstance(reply, list) else {}
        for pid, node, _, sha in batch:
            answer = answers.get(f"{pid}|{node}")
            if answer is None:
                continue
            confirmed = answer.get("confirmed") is True
            if confirmed:
                stats.tag_confermati += 1
            else:
                conn.execute("DELETE FROM catalog_product_facets WHERE product_id = ? AND facet = 'occasione' "
                             "AND value = ? AND source = 'gemini'", (pid, node))
                stats.tag_tolti += 1
            conn.execute("""
                INSERT INTO catalog_facet_reviews (product_id, facet, value, input_sha256, confirmed, reason)
                VALUES (?, 'occasione', ?, ?, ?, ?) ON CONFLICT DO NOTHING
            """, (pid, node, sha, confirmed, str(answer.get("reason") or "")[:300]))
        conn.commit()
    return stats


def enrich_facets(conn, generate: Callable[..., str] | None, *, limit: int = 0,
                  review_generate: Callable[[str], str] | None = None,
                  download: Callable[[str], tuple[bytes, str]] | None = None,
                  similar_generate: Callable[[str], str] | None = None) -> dict[str, int]:
    """Passaggio completo: Gemini (se c'e', con le foto vere se c'e' ``download``), controllo con i
    vettori, stili vicini (se c'e' ``similar_generate``), poi le regole gratuite."""
    result: dict[str, int] = {}
    if similar_generate is not None:
        result.update(enrich_similar_styles(conn, similar_generate))
    if generate is not None:
        stats = enrich_facets_with_gemini(conn, generate, limit=limit, download=download)
        if review_generate is not None:
            verify_occasions_with_vectors(conn, review_generate, stats=stats)
        result.update(stats.as_dict())
    result.update(apply_facet_rules(conn))
    conn.commit()
    return result
