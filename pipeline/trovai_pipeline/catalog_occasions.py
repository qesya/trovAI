"""Occasioni d'uso dei prodotti: per cosa sono fatti (trekking, palestra, matrimonio...).

Due livelli di stile:
- gli stili ampi (elegante, sportivo, streetwear, outdoor; catalog_features.py) servono
  per le domande generiche ("qualcosa di sportivo");
- le occasioni, molto piu' strette, per quelle precise ("scarpe da trekking", "qualcosa
  per una cena di lavoro"). Ogni occasione ha un genitore: uno stile ampio o un'occasione
  piu' generale (matrimonio -> cerimonia -> elegante). Il sito filtra sull'occasione
  chiesta (e le sue sotto-occasioni); se non trova nulla risale al genitore, dicendolo.

La lista sta nella tabella feature_vocabulary (kind 'occasione', colonna parent): si
aggiungono occasioni senza toccare il codice. Le righe con origin 'utente' non vengono
mai sovrascritte.

Chi assegna le occasioni:
1. Gemini legge titolo, descrizione e i tag della foto di ogni prodotto e sceglie dalla
   lista tutte le occasioni per cui il prodotto e' davvero fatto (anche piu' di una: un
   tappetino e' da palestra e da yoga), con istruzioni severe (una ciabatta non e' mai da
   trekking). Si rilegge solo se cambiano il testo, la foto o la lista.
2. Controllo con i vettori: per ogni occasione si confronta il vettore della foto di ogni
   prodotto con quelli degli altri prodotti della stessa occasione. Un prodotto molto
   lontano da tutti gli altri (una ciabatta tra gli scarponi da trekking) viene fatto
   rileggere da Gemini con la sola domanda "e' davvero da trekking?"; se no, il tag
   viene tolto. I vettori non decidono mai da soli: la decisione resta un tag spiegabile.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from typing import Any, Callable, Iterable, Mapping

from trovai_pipeline.catalog_features import comparable

SOURCE = "occasioni"
OCCASION_BATCH_SIZE = 10
MAX_FAILED_BATCHES_IN_A_ROW = 3
# Controllo con i vettori: almeno questi prodotti per occasione, e un prodotto e' sospetto
# se la sua somiglianza con gli altri e' molto sotto quella tipica dell'occasione.
MIN_GROUP_FOR_VECTOR_CHECK = 5
OUTLIER_Z = 2.0
MIN_OUTLIER_GAP = 0.05

# key, label, parent, query_terms (come lo chiede l'utente, li usa anche il sito senza
# Gemini), guidance (per Gemini: a quali prodotti darla e a quali mai).
DEFAULT_OCCASIONS: list[dict[str, Any]] = [
    # --- outdoor ---
    {"key": "trekking", "label": "da trekking", "parent": "outdoor",
     "query_terms": ["trekking", "escursion*", "hiking", "sentier*", "camminat* in montagna"],
     "guidance": "fatto per camminare su sentieri: scarponi e scarpe da trekking, giacche tecniche, pile, "
                 "pantaloni da escursione, zaini da escursione. Mai ciabatte, sandali da citta', mocassini, "
                 "borse, capi da citta'."},
    {"key": "montagna", "label": "per la montagna e la neve", "parent": "outdoor",
     "query_terms": ["montagna", "neve", "settimana bianca", "alta quota", "baita"],
     "guidance": "fatto per il freddo e la neve in montagna: piumini e giacche imbottite, giacche tecniche, "
                 "scarponi e doposci, berretti e guanti caldi, maglioni pesanti. Mai capi leggeri o da citta'."},
    {"key": "sci", "label": "da sci", "parent": "montagna",
     "query_terms": ["sci", "sciare", "snowboard*", "pista da sci"],
     "guidance": "abbigliamento tecnico da sci o snowboard (giacche e pantaloni da sci, sottotuta tecnici)."},
    {"key": "campeggio", "label": "da campeggio", "parent": "outdoor",
     "query_terms": ["campeggio", "camping", "tenda"],
     "guidance": "fatto per stare all'aperto in campeggio: capi tecnici resistenti, zaini, sandali da trekking."},
    # --- sportivo ---
    {"key": "palestra", "label": "da palestra", "parent": "sportivo",
     "query_terms": ["palestra", "allenament*", "fitness", "pesi", "crossfit"],
     "guidance": "fatto per allenarsi in palestra: abbigliamento tecnico sportivo, scarpe da training, borse da palestra."},
    {"key": "corsa", "label": "da corsa", "parent": "sportivo",
     "query_terms": ["corsa", "running", "correre", "jogging", "maratona"],
     "guidance": "fatto per correre: scarpe da running, abbigliamento tecnico da corsa. Non le sneakers da citta'."},
    {"key": "calcio", "label": "da calcio", "parent": "sportivo",
     "query_terms": ["calcio", "calcetto"],
     "guidance": "scarpe da calcio o calcetto, divise e abbigliamento da calcio."},
    {"key": "tennis", "label": "da tennis o padel", "parent": "sportivo",
     "query_terms": ["tennis", "padel"],
     "guidance": "scarpe e abbigliamento fatti per tennis o padel."},
    {"key": "yoga", "label": "da yoga o pilates", "parent": "sportivo",
     "query_terms": ["yoga", "pilates"],
     "guidance": "abbigliamento elastico e accessori (tappetini) per yoga o pilates."},
    {"key": "ciclismo", "label": "da ciclismo", "parent": "sportivo",
     "query_terms": ["ciclismo", "bici*", "mountain bike", "mtb"],
     "guidance": "abbigliamento e accessori tecnici da bici."},
    {"key": "nuoto", "label": "da piscina e nuoto", "parent": "sportivo",
     "query_terms": ["nuoto", "nuotare", "piscina"],
     "guidance": "costumi da nuoto, cuffie, ciabatte da piscina."},
    # --- elegante ---
    {"key": "cerimonia", "label": "per una cerimonia", "parent": "elegante",
     "query_terms": ["cerimoni*", "battesim*", "comunion*", "cresim*", "laurea"],
     "guidance": "capi formali da cerimonia: abiti e completi, camicie eleganti, scarpe eleganti, cravatte."},
    {"key": "matrimonio", "label": "per un matrimonio", "parent": "cerimonia",
     "query_terms": ["matrimoni*", "nozze", "sposalizio", "invitat* a un matrimonio"],
     "guidance": "capi da invitato a un matrimonio: abiti e completi eleganti, scarpe eleganti. Mai capi casual."},
    {"key": "ufficio", "label": "per l'ufficio", "parent": "elegante",
     "query_terms": ["ufficio", "lavoro in ufficio", "business", "smart casual"],
     "guidance": "capi ordinati per il lavoro in ufficio: camicie, pantaloni eleganti, blazer, mocassini, maglie fini."},
    {"key": "cena di lavoro", "label": "per una cena di lavoro", "parent": "ufficio",
     "query_terms": ["cena di lavoro", "cena aziendale", "cena con clienti", "pranzo di lavoro"],
     "guidance": "occasione formale di lavoro: capi eleganti e curati, mai sportivi o troppo casual."},
    {"key": "colloquio", "label": "per un colloquio di lavoro", "parent": "ufficio",
     "query_terms": ["colloqui*"],
     "guidance": "capi sobri e formali per un colloquio: completo, camicia, scarpe eleganti."},
    {"key": "serata elegante", "label": "per una serata elegante", "parent": "elegante",
     "query_terms": ["serata elegante", "cena elegante", "teatro", "gala", "cocktail", "opera"],
     "guidance": "capi eleganti per la sera: abiti, camicie eleganti, scarpe eleganti, accessori raffinati."},
    # --- senza stile ampio ---
    {"key": "uscita con amici", "label": "per uscire con gli amici", "parent": None,
     "query_terms": ["amici", "bar", "aperitiv*", "pub", "uscire", "uscita", "serata informale"],
     "guidance": "occasione informale: capi casual e comodi (jeans, t-shirt, felpe, sneakers). Mai capi da cerimonia."},
    {"key": "mare", "label": "per il mare", "parent": None,
     "query_terms": ["mare", "spiaggia", "vacanza al mare"],
     "guidance": "capi e accessori da spiaggia: costumi, ciabatte e sandali, occhiali da sole, capi leggeri estivi."},
    {"key": "viaggio", "label": "da viaggio", "parent": None,
     "query_terms": ["viaggi*", "vacanz*", "aereo", "in valigia"],
     "guidance": "fatto per viaggiare: valigie e trolley, zaini e borse da viaggio, capi comodi che non si stropicciano."},
    {"key": "casa", "label": "per stare in casa", "parent": None,
     "query_terms": ["casa", "relax", "divano", "stare in casa"],
     "guidance": "capi e scarpe per stare comodi in casa: pantofole, pigiami, tute morbide."},
    {"key": "tempo libero", "label": "per il tempo libero", "parent": None,
     "query_terms": ["tempo libero", "weekend", "tutti i giorni", "quotidian*"],
     "guidance": "capi casual per tutti i giorni."},
]
DEFAULT_OCCASION_KEYS = tuple(row["key"] for row in DEFAULT_OCCASIONS)


def ensure_occasion_schema(conn) -> None:
    """Occasioni nella tabella della lista (kind 'occasione', colonna parent) e tabelle dei controlli."""
    conn.execute("ALTER TABLE feature_vocabulary ADD COLUMN IF NOT EXISTS parent TEXT")
    conn.execute("ALTER TABLE feature_vocabulary DROP CONSTRAINT IF EXISTS feature_vocabulary_kind_check")
    conn.execute("ALTER TABLE feature_vocabulary ADD CONSTRAINT feature_vocabulary_kind_check "
                 "CHECK (kind IN ('caratteristica', 'stile', 'occasione'))")
    for row in DEFAULT_OCCASIONS:
        conn.execute("""
            INSERT INTO feature_vocabulary (key, kind, label, sources, query_terms, parent, guidance, origin)
            VALUES (?, 'occasione', ?, '{}'::text[], CAST(? AS TEXT[]), ?, ?, 'predefinita')
            ON CONFLICT (key) DO UPDATE SET
                kind = excluded.kind, label = excluded.label, query_terms = excluded.query_terms,
                parent = excluded.parent, guidance = excluded.guidance, updated_at = CURRENT_TIMESTAMP
            WHERE feature_vocabulary.origin = 'predefinita'
        """, (row["key"], row["label"], list(row["query_terms"]), row["parent"], row["guidance"]))
    # Fonte delle occasioni lette da Gemini (separata dalle caratteristiche).
    conn.execute("ALTER TABLE catalog_product_features DROP CONSTRAINT IF EXISTS catalog_product_features_source_check")
    conn.execute("ALTER TABLE catalog_product_features ADD CONSTRAINT catalog_product_features_source_check "
                 "CHECK (source IN ('testo', 'gemini', 'foto', 'dati', 'occasioni'))")
    # Impronta di cio' che Gemini ha letto (testo, tag della foto, lista): cambia -> si rilegge.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_occasion_checks (
            product_id BIGINT PRIMARY KEY REFERENCES catalog_products(id) ON DELETE CASCADE,
            input_sha256 TEXT NOT NULL,
            checked_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    # Riletture chieste dal controllo con i vettori: una sola volta per tag e lettura.
    conn.execute("""
        CREATE TABLE IF NOT EXISTS catalog_occasion_reviews (
            product_id BIGINT NOT NULL REFERENCES catalog_products(id) ON DELETE CASCADE,
            occasion TEXT NOT NULL,
            input_sha256 TEXT NOT NULL,
            confirmed BOOLEAN NOT NULL,
            reason TEXT,
            reviewed_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (product_id, occasion, input_sha256)
        )
    """)
    api_roles = [row[0] for row in conn.execute(
        "SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')").fetchall()]
    for table in ("catalog_occasion_checks", "catalog_occasion_reviews"):
        conn.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        for role in ["PUBLIC", *api_roles]:
            conn.execute(f"REVOKE ALL ON TABLE {table} FROM {role}")


@dataclass(frozen=True)
class Occasion:
    key: str
    label: str
    parent: str | None
    guidance: str


def load_occasions(conn) -> list[Occasion]:
    rows = conn.execute("""
        SELECT key, label, parent, COALESCE(guidance, label) FROM feature_vocabulary
        WHERE enabled AND kind = 'occasione' ORDER BY key
    """).fetchall()
    return [Occasion(*row) for row in rows]


def occasions_signature(occasions: Iterable[Occasion]) -> str:
    return json.dumps([asdict(o) for o in sorted(occasions, key=lambda o: o.key)], ensure_ascii=False)


# ---------------------------------------------------------------------------
# Lettura con Gemini


def _photo_summary(tags: Any) -> dict[str, Any]:
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except ValueError:
            return {}
    if not isinstance(tags, Mapping):
        return {}
    keep = ("tipo_articolo", "sottocategoria", "stile", "stagione", "materiale_visivo", "descrizione")
    return {key: tags.get(key) for key in keep if tags.get(key)}


def product_inputs(conn) -> dict[int, dict[str, Any]]:
    """Per ogni prodotto: titolo, categoria, descrizione e i tag della sua foto (la prima)."""
    rows = conn.execute("""
        SELECT products.id,
               concat_ws(' . ', products.source_title,
                         NULLIF(products.canonical_title, products.source_title)),
               products.sottocategoria, products.description,
               (SELECT assets.visual_tags_json
                FROM product_variants AS variants
                JOIN merchant_offers AS offers ON offers.variant_id = variants.id
                JOIN offer_visual_enrichments AS links ON links.offer_id = offers.id
                JOIN catalog_image_ai_assets AS assets ON assets.id = links.asset_id
                WHERE variants.product_id = products.id AND assets.visual_tags_json IS NOT NULL
                ORDER BY offers.id LIMIT 1)
        FROM catalog_products AS products
    """).fetchall()
    return {int(pid): {"titolo": title or "", "categoria": sub or "", "descrizione": (desc or "")[:800],
                       "foto": _photo_summary(tags)}
            for pid, title, sub, desc, tags in rows}


def input_sha(item: Mapping[str, Any], signature: str) -> str:
    return hashlib.sha256((json.dumps(item, ensure_ascii=False, sort_keys=True) + signature).encode()).hexdigest()


def occasion_prompt(products: list[tuple[int, Mapping[str, Any]]], occasions: list[Occasion]) -> str:
    guide = "\n".join(
        f"- {o.key} ({o.label}{f'; piu specifica di: {o.parent}' if o.parent else ''}): {o.guidance}"
        for o in occasions)
    payload = [{"id": str(pid), **item} for pid, item in products]
    return f"""Sei un esperto di moda che cataloga prodotti. Per ogni prodotto indica le OCCASIONI per cui e'
DAVVERO fatto, scegliendo SOLO da questa lista (usa esattamente le chiavi):
{guide}

REGOLE:
- Metti tutte le occasioni che hanno una stretta vicinanza logica con il prodotto, anche piu' di una
  (un tappetino e' da palestra e da yoga; un piumino tecnico e' da montagna e da trekking).
- Sii severo: un'occasione solo se una persona esperta direbbe senza dubbi che il prodotto e' fatto per
  quello. Un dettaglio tecnico non basta (una ciabatta in Gore-Tex non e' da trekking), un colore nemmeno
  (un maglione nero non e' da cerimonia), la marca nemmeno (una borsa di un marchio outdoor non e' da
  trekking). Se nessuna occasione va bene, lista vuota.
- Usa la voce piu' specifica che va bene (matrimonio invece di cerimonia); la voce generale solo se il
  prodotto va bene per tutte le sue sotto-voci.
- Formale e informale non si mescolano: un capo per una cena di lavoro non e' per uscire con gli amici
  al bar, e viceversa, salvo capi davvero adatti a entrambe.
- In "reason" scrivi in poche parole perche' il prodotto e' fatto per quell'occasione.

Restituisci SOLO JSON: [{{"id": "...", "occasions": [{{"value": "...", "reason": "..."}}]}}]

{json.dumps(payload, ensure_ascii=False)}"""


def verified_occasions(answer: Any, allowed: set[str]) -> list[str]:
    if not isinstance(answer, list):
        return []
    found = []
    for item in answer:
        value = item.get("value") if isinstance(item, Mapping) else item
        if isinstance(value, str) and value in allowed and value not in found:
            found.append(value)
    return found


@dataclass
class OccasionStats:
    prodotti_letti: int = 0
    occasioni_assegnate: int = 0
    gia_letti: int = 0
    blocchi_falliti: int = 0
    tag_sospetti: int = 0
    tag_confermati: int = 0
    tag_tolti: int = 0

    def as_dict(self) -> dict[str, int]:
        return {f"occasioni_{key}": value for key, value in asdict(self).items()}


def enrich_occasions_with_gemini(conn, generate: Callable[[str], str], *, limit: int = 0,
                                 batch_size: int = OCCASION_BATCH_SIZE,
                                 stats: OccasionStats | None = None) -> OccasionStats:
    """Gemini assegna le occasioni ai prodotti nuovi o cambiati (testo, foto o lista)."""
    stats = stats or OccasionStats()
    occasions = load_occasions(conn)
    if not occasions:
        return stats
    allowed = {o.key for o in occasions}
    signature = occasions_signature(occasions)
    done = dict(conn.execute("SELECT product_id, input_sha256 FROM catalog_occasion_checks").fetchall())
    from trovai_pipeline.pipeline_state import step_state

    state = step_state(conn, "occasioni")  # fatto / fallito / da rivedere per prodotto
    todo = []
    for product_id, item in sorted(product_inputs(conn).items()):
        if not state.selects(product_id):
            continue
        sha = input_sha(item, signature)
        if done.get(product_id) == sha:
            stats.gia_letti += 1
            state.done([product_id])
            continue
        if not comparable(item["titolo"]) and not item["foto"]:
            continue
        todo.append((product_id, item, sha))
    if limit > 0:
        todo = todo[:limit]
    failed_in_a_row = 0
    for start in range(0, len(todo), batch_size):
        batch = todo[start:start + batch_size]
        try:
            reply = json.loads(generate(occasion_prompt([(pid, item) for pid, item, _ in batch], occasions)))
        except Exception as exc:  # registrato: i prodotti verranno ripresi al prossimo passaggio
            stats.blocchi_falliti += 1
            failed_in_a_row += 1
            print(f"ERRORE Gemini occasioni {start + 1}-{start + len(batch)}: {type(exc).__name__}: {str(exc)[:200]}")
            state.failed([pid for pid, _, _ in batch], exc)
            conn.commit()
            if failed_in_a_row >= MAX_FAILED_BATCHES_IN_A_ROW:
                raise RuntimeError("Gemini non risponde: occasioni interrotte, il lavoro fatto e' salvato.") from exc
            continue
        failed_in_a_row = 0
        answers = {str(item.get("id")): item.get("occasions") for item in reply if isinstance(item, Mapping)} \
            if isinstance(reply, list) else {}
        for product_id, _, sha in batch:
            if str(product_id) not in answers:
                state.failed([product_id], "nessuna risposta per questo prodotto")
                continue  # senza risposta: verra' ripreso
            state.done([product_id])
            found = verified_occasions(answers[str(product_id)], allowed)
            conn.execute("DELETE FROM catalog_product_features WHERE product_id = ? AND source = ?", (product_id, SOURCE))
            conn.executemany("INSERT INTO catalog_product_features (product_id, feature, source) VALUES (?, ?, ?)"
                             " ON CONFLICT DO NOTHING", [(product_id, key, SOURCE) for key in found])
            conn.execute("""
                INSERT INTO catalog_occasion_checks (product_id, input_sha256) VALUES (?, ?)
                ON CONFLICT (product_id) DO UPDATE SET input_sha256 = excluded.input_sha256, checked_at = CURRENT_TIMESTAMP
            """, (product_id, sha))
            stats.prodotti_letti += 1
            stats.occasioni_assegnate += len(found)
        conn.commit()
    return stats


# ---------------------------------------------------------------------------
# Controllo con i vettori


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def suspicious_tags(groups: Mapping[str, Mapping[int, list[float]]]) -> list[tuple[int, str, float]]:
    """Prodotti molto lontani da tutti gli altri della stessa occasione.

    Per ogni prodotto: somiglianza tra il suo vettore e la media degli altri prodotti
    dell'occasione. E' sospetto se sta molto sotto quella tipica dell'occasione (piu' di
    OUTLIER_Z deviazioni sotto la media, e almeno MIN_OUTLIER_GAP). Solo occasioni con
    almeno MIN_GROUP_FOR_VECTOR_CHECK prodotti: con meno non c'e' un "tipico" affidabile.
    """
    flagged = []
    for occasion, vectors in groups.items():
        if len(vectors) < MIN_GROUP_FOR_VECTOR_CHECK:
            continue
        ids = list(vectors)
        sims = {}
        for pid in ids:
            others = [vectors[other] for other in ids if other != pid]
            centroid = [sum(values) / len(others) for values in zip(*others)]
            sims[pid] = _cosine(vectors[pid], centroid)
        mean = sum(sims.values()) / len(sims)
        std = math.sqrt(sum((s - mean) ** 2 for s in sims.values()) / len(sims))
        for pid, sim in sims.items():
            if sim < mean - max(OUTLIER_Z * std, MIN_OUTLIER_GAP):
                flagged.append((pid, occasion, round(sim, 4)))
    return sorted(flagged)


def _parse_vector(value: Any) -> list[float] | None:
    if value is None:
        return None
    if isinstance(value, str):
        return [float(x) for x in value.strip("[]").split(",") if x.strip()]
    return [float(x) for x in value]


def occasion_vectors(conn) -> dict[str, dict[int, list[float]]]:
    """Vettore della foto di ogni prodotto con un'occasione (stesso modello e dimensioni)."""
    from trovai_pipeline.image_embeddings import DIMENSIONS, MODEL_NAME

    rows = conn.execute("""
        SELECT found.feature, found.product_id,
               (SELECT assets.embedding::text
                FROM product_variants AS variants
                JOIN merchant_offers AS offers ON offers.variant_id = variants.id
                JOIN offer_visual_enrichments AS links ON links.offer_id = offers.id
                JOIN catalog_image_ai_assets AS assets ON assets.id = links.asset_id
                WHERE variants.product_id = found.product_id AND assets.embedding IS NOT NULL
                  AND assets.embedding_model = ? AND assets.embedding_dimensions = ?
                ORDER BY offers.id LIMIT 1)
        FROM catalog_product_features AS found
        WHERE found.source = ?
    """, (MODEL_NAME, DIMENSIONS, SOURCE)).fetchall()
    groups: dict[str, dict[int, list[float]]] = {}
    for occasion, product_id, vector in rows:
        parsed = _parse_vector(vector)
        if parsed:
            groups.setdefault(occasion, {})[int(product_id)] = parsed
    return groups


def review_prompt(items: list[tuple[int, str, Mapping[str, Any]]], occasions: Mapping[str, Occasion]) -> str:
    payload = [{"id": f"{pid}|{occasion}", "occasione": occasion,
                "significato": occasions[occasion].guidance if occasion in occasions else occasion, **item}
               for pid, occasion, item in items]
    return f"""Sei un esperto di moda molto severo. Ogni prodotto qui sotto ha ricevuto un'occasione d'uso, ma
sembra diverso dagli altri prodotti con la stessa occasione. Rispondi per ognuno: il prodotto e' DAVVERO
fatto per quell'occasione? "confirmed": true solo se una persona esperta lo direbbe senza dubbi; un
dettaglio tecnico, il colore o la marca non bastano. In "reason" il motivo in poche parole.

Restituisci SOLO JSON: [{{"id": "...", "confirmed": true/false, "reason": "..."}}]

{json.dumps(payload, ensure_ascii=False)}"""


def verify_occasions_with_vectors(conn, generate: Callable[[str], str], *,
                                  stats: OccasionStats | None = None) -> OccasionStats:
    """Fa rileggere a Gemini i tag sospetti secondo i vettori; toglie quelli non confermati."""
    stats = stats or OccasionStats()
    occasions = {o.key: o for o in load_occasions(conn)}
    flagged = suspicious_tags(occasion_vectors(conn))
    if not flagged:
        return stats
    inputs = product_inputs(conn)
    signature = occasions_signature(occasions.values())
    reviewed = {(pid, occ, sha) for pid, occ, sha in conn.execute(
        "SELECT product_id, occasion, input_sha256 FROM catalog_occasion_reviews").fetchall()}
    todo = []
    for pid, occasion, _ in flagged:
        item = inputs.get(pid)
        if item is None:
            continue
        sha = input_sha(item, signature)
        if (pid, occasion, sha) in reviewed:
            continue  # gia' riletto e confermato con questi stessi dati
        todo.append((pid, occasion, item, sha))
    stats.tag_sospetti += len(todo)
    for start in range(0, len(todo), OCCASION_BATCH_SIZE):
        batch = todo[start:start + OCCASION_BATCH_SIZE]
        try:
            reply = json.loads(generate(review_prompt([(pid, occ, item) for pid, occ, item, _ in batch], occasions)))
        except Exception as exc:
            stats.blocchi_falliti += 1
            print(f"ERRORE Gemini rilettura occasioni: {type(exc).__name__}: {str(exc)[:200]}")
            continue
        answers = {str(item.get("id")): item for item in reply if isinstance(item, Mapping)} \
            if isinstance(reply, list) else {}
        for pid, occasion, _, sha in batch:
            answer = answers.get(f"{pid}|{occasion}")
            if answer is None:
                continue
            confirmed = answer.get("confirmed") is True
            if not confirmed:
                conn.execute("DELETE FROM catalog_product_features WHERE product_id = ? AND feature = ? AND source = ?",
                             (pid, occasion, SOURCE))
                stats.tag_tolti += 1
            else:
                stats.tag_confermati += 1
            conn.execute("""
                INSERT INTO catalog_occasion_reviews (product_id, occasion, input_sha256, confirmed, reason)
                VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING
            """, (pid, occasion, sha, confirmed, str(answer.get("reason") or "")[:300]))
        conn.commit()
    return stats


def gemini_generate_occasions(api_key: str, model: str, *, review: bool = False) -> Callable[[str], str]:
    """Chiamata a Gemini con risposta JSON a schema fisso e nuovi tentativi sugli errori temporanei.

    ``review=False``: occasioni dei prodotti; ``review=True``: rilettura si'/no dei tag sospetti.
    """
    from google.genai import types

    from trovai_pipeline.ai_client import ai_client

    client = ai_client("occasioni", api_key)
    text = types.Schema(type=types.Type.STRING)
    if review:
        item = types.Schema(type=types.Type.OBJECT, required=["id", "confirmed"], properties={
            "id": text, "confirmed": types.Schema(type=types.Type.BOOLEAN), "reason": text})
    else:
        item = types.Schema(type=types.Type.OBJECT, required=["id", "occasions"], properties={
            "id": text,
            "occasions": types.Schema(type=types.Type.ARRAY, items=types.Schema(
                type=types.Type.OBJECT, required=["value"], properties={"value": text, "reason": text})),
        })
    config = types.GenerateContentConfig(response_mime_type="application/json",
                                         response_schema=types.Schema(type=types.Type.ARRAY, items=item), temperature=0)

    def generate(prompt: str) -> str:
        response = client.models.generate_content(model=model, contents=prompt, config=config)
        return response.text or "[]"

    return generate


def remove_disabled_occasions(conn) -> int:
    """Occasioni tolte dalla lista (o spente): i loro tag spariscono dai prodotti."""
    cursor = conn.execute("""
        DELETE FROM catalog_product_features WHERE source = ? AND feature NOT IN
            (SELECT key FROM feature_vocabulary WHERE enabled AND kind = 'occasione')
    """, (SOURCE,))
    return max(getattr(cursor, "rowcount", 0) or 0, 0)


def enrich_occasions(conn, generate: Callable[[str], str], *, review_generate: Callable[[str], str] | None = None,
                     limit: int = 0) -> dict[str, int]:
    """Passaggio completo: lettura delle occasioni, poi controllo con i vettori."""
    remove_disabled_occasions(conn)
    conn.commit()
    stats = enrich_occasions_with_gemini(conn, generate, limit=limit)
    verify_occasions_with_vectors(conn, review_generate or generate, stats=stats)
    return stats.as_dict()
