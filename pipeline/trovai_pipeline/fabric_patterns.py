"""Fantasia del tessuto (Fase 2.3c): tipo e TUTTI i suoi colori, ognuno con tonalita', quota e confidenza.

Ogni foto ha sempre una risposta: vista, "non c'e'" (tinta unita) o "non si vede"; se non c'e' il resto e' NULL.
L'elenco delle fantasie sta nel database (fabric_pattern_vocabulary): una fuori elenco si salva come "altra" con il
suo nome, da approvare; quando il nome entra nell'elenco il codice la sistema da solo, senza chiamate.

Non sono fantasie: grafiche, stampe e loghi (anche il marchio ripetuto su tutto il capo: e' un logo) e la lavorazione
(coste, trapuntato). Prodotti nuovi: la domanda e' dentro la lettura dei colori (garment_details), senza chiamate in
piu'. Quelli gia' letti hanno una domanda breve, fino a 8 foto per chiamata.

Secondo sguardo automatico, una volta sola: tipo o colore sotto la soglia (85), oppure fantasia nominata dal negozio o
dalla prima lettura e non vista qui, oppure colori diversi da quelli letti sul capo. Se non conferma resta "incerto". Mai ad Astra per questo. Il sito non legge ancora
questi dati.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Callable, Iterable, Mapping

from trovai_pipeline.garment_details import (
    ABSENT,
    HIDDEN,
    MAX_COLORS,
    ROUNDS,
    SEEN,
    SURE,
    UNSURE,
    Photo,
    _answers,
    _base_colors,
    _batches,
    _color_text,
    catalog_photos,
    clean_colors,
    color_state,
    load_vocabulary,
)

PATTERN_VERSION = "2026-12-25a"
OTHER = "altra"
# Voce -> (come riconoscerla, sinonimi).
DEFAULT_PATTERNS: dict[str, tuple[str, tuple[str, ...]]] = {
    "a righe": ("righe di qualunque verso", ("righe", "rigata", "rigato", "striped")),
    "gessata": ("righe verticali sottilissime su fondo scuro", ("gessato", "pinstripe")),
    "a quadri": ("quadri, scozzese, tartan, check, anche sottili o poco visibili",
                 ("quadri", "scozzese", "tartan", "check", "plaid", "quadretti", "principe di galles", "vichy")),
    "spina di pesce": ("piccole V ripetute", ("spigata", "spigato", "herringbone", "chevron")),
    "pied de poule": ("quadretti dentellati", ("houndstooth",)),
    "a pois": ("pallini", ("pois", "pallini", "polka dot")),
    "a fiori": ("fiori o foglie", ("floreale", "fiori", "foglie", "tropicale", "floral")),
    "animalier": ("leopardato, zebrato, pitonato, maculato", ("leopardata", "zebrata", "pitonata", "maculata")),
    "tartarugata": ("macchie marroni e ambra, tipica degli occhiali", ("havana", "tartaruga", "tortoise")),
    "mimetica": ("camouflage", ("mimetico", "camouflage", "camo")),
    "geometrica": ("rombi, zigzag, forme geometriche o etniche ripetute", ("fantasia geometrica", "rombi", "argyle", "etnica")),
    "paisley": ("gocce decorate, bandana", ("cashmere", "bandana")),
    "tie-dye": ("tintura a macchie o spirali", ("tie dye", "marmorizzata")),
    "sfumata": ("un colore che passa gradualmente a un altro", ("degrade", "degradè", "ombre")),
    "a blocchi di colore": ("il corpo del prodotto diviso in grandi zone di colori diversi", ("colour block", "color block")),
    "patchwork": ("pezze di tessuti diversi cucite insieme", ()),
    "astratta": ("macchie, schizzi o disegni ripetuti senza una forma precisa", ("schizzi", "macchie")),
}
# Come le chiamano la prima lettura della foto e le caratteristiche: servono solo a decidere chi riguardare.
CLAIMED_PATTERNS = ("righe", "quadri", "pois", "floreale", "mimetica", "animalier", "colour block", "fantasia geometrica")
CLAIMED_FEATURES = ("a righe", "a quadri", "a fiori", "a pois", "animalier", "mimetico")


def ensure_pattern_schema(conn) -> None:
    from trovai_pipeline.database import private_tables

    conn.execute("""
        CREATE TABLE IF NOT EXISTS fabric_pattern_vocabulary (
            voce TEXT PRIMARY KEY,
            spiegazione TEXT NOT NULL DEFAULT '',
            sinonimi TEXT[] NOT NULL DEFAULT '{}',
            position INTEGER NOT NULL DEFAULT 1000,
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            origin TEXT NOT NULL DEFAULT 'utente' CHECK (origin IN ('predefinita', 'utente'))
        )
    """)
    conn.executemany("""
        INSERT INTO fabric_pattern_vocabulary (voce, spiegazione, sinonimi, position, origin)
        VALUES (?, ?, CAST(? AS TEXT[]), ?, 'predefinita')
        ON CONFLICT (voce) DO UPDATE SET spiegazione = excluded.spiegazione, sinonimi = excluded.sinonimi,
            position = excluded.position WHERE fabric_pattern_vocabulary.origin = 'predefinita'
    """, [(name, hint, list(synonyms), i) for i, (name, (hint, synonyms)) in enumerate(DEFAULT_PATTERNS.items())])
    # Una riga per foto: due varianti di colore hanno foto diverse.
    conn.execute(f"""
        CREATE TABLE IF NOT EXISTS catalog_photo_patterns (
            asset_id BIGINT PRIMARY KEY REFERENCES catalog_image_ai_assets(id) ON DELETE CASCADE,
            stato TEXT NOT NULL CHECK (stato IN ('{SEEN}', '{ABSENT}', '{HIDDEN}')),
            tipo TEXT,
            nome_proposto TEXT,
            tipo_stato TEXT CHECK (tipo_stato IS NULL OR tipo_stato IN ('{SURE}', '{UNSURE}')),
            confidenza INTEGER,
            colori JSONB,
            riguardata BOOLEAN NOT NULL DEFAULT FALSE,
            firma TEXT NOT NULL,
            modello TEXT NOT NULL,
            versione TEXT NOT NULL,
            letta_il TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CHECK (CASE WHEN stato = '{SEEN}' THEN tipo IS NOT NULL AND tipo_stato IS NOT NULL AND colori IS NOT NULL
                        ELSE tipo IS NULL AND nome_proposto IS NULL AND tipo_stato IS NULL AND confidenza IS NULL
                             AND colori IS NULL END)
        )
    """)
    private_tables(conn, "fabric_pattern_vocabulary", "catalog_photo_patterns")


def load_patterns(conn) -> dict[str, tuple[str, tuple[str, ...]]]:
    return {str(v): (str(h or ""), tuple(s or ())) for v, h, s in conn.execute(
        "SELECT voce, spiegazione, sinonimi FROM fabric_pattern_vocabulary WHERE enabled ORDER BY position, voce").fetchall()}


# ---------------------------------------------------------------------------- domanda e risposta

def pattern_rules(patterns: Mapping[str, tuple[str, tuple[str, ...]]]) -> str:
    listed = "; ".join(f"{name} ({hint})" if hint else name for name, (hint, _) in patterns.items())
    return f"""FANTASIA ("fantasia"): il disegno del tessuto o del materiale, ripetuto o esteso su una parte grande del prodotto (almeno un
quarto). Guarda da vicino: quadri e righe sottili o tono su tono contano.
- stato: "{SEEN}" se c'e'; "{ABSENT}" se il prodotto e' a tinta unita; "{HIDDEN}" se la foto non lo fa capire;
- NON sono fantasie: grafiche, stampe singole, scritte e loghi, nemmeno il nome del marchio ripetuto su tutto il capo;
  coste, trapuntato, maglia, pieghe, lucido; il melange; le parti di un altro colore (suola, lacci, zip, bordi, lenti);
- solo se "{SEEN}": tipo, uno di: {listed}; se nessuno va bene "{OTHER}" e il nome in "nome";
- confidenza: 0-100, del tipo;
- colori: TUTTI i colori della fantasia, fondo compreso, dal piu' presente (al massimo {MAX_COLORS}), anche quelli delle righe
  sottili, ognuno con colore, sfumatura, tonalita', quota (percentuale della fantasia) e confidenza. Fondo e disegno dello
  stesso colore ma piu' chiaro e piu' scuro sono due voci. Mai vuoto."""


def patterns_prompt(photos: Iterable[Photo], patterns: Mapping[str, tuple[str, tuple[str, ...]]]) -> str:
    from trovai_pipeline.color_vocabulary import prompt_tree_text
    from trovai_pipeline.visual_enrichment import current_color_tree

    data = [{"id": p.asset_id, "tipo": p.group} for p in photos]
    return f"""Guarda le foto di questi prodotti di moda e dimmi solo se il tessuto ha una fantasia.

{pattern_rules(patterns)}
Colore: uno di {", ".join(_base_colors())}. Dorato = giallo, argentato = grigio. Mai "multicolore". Tonalita': chiaro, medio o
scuro, sempre. Sfumatura: il nome preciso, quello esatto dell'albero se corrisponde; "" se e' il colore base.
Albero dei colori:
{prompt_tree_text(current_color_tree())}

Rispondi con un elenco, un elemento per ogni prodotto, nessuno escluso: [{{"id": ..., "fantasia": {{"stato": ..., ...}}}}]
{json.dumps(data, ensure_ascii=False)}"""


def pattern_schema() -> Any:
    """Schema di "fantasia", usato anche dalla lettura completa dei colori."""
    from google.genai import types

    from trovai_pipeline.visual_enrichment import SHADES

    text, number = types.Schema(type=types.Type.STRING), types.Schema(type=types.Type.INTEGER)
    color = types.Schema(type=types.Type.OBJECT, required=["colore", "tonalita", "quota", "confidenza"], properties={
        "colore": types.Schema(type=types.Type.STRING, enum=list(_base_colors())), "sfumatura": text,
        "tonalita": types.Schema(type=types.Type.STRING, enum=list(SHADES)), "quota": number, "confidenza": number})
    return types.Schema(type=types.Type.OBJECT, required=["stato"], properties={
        "stato": types.Schema(type=types.Type.STRING, enum=[SEEN, ABSENT, HIDDEN]), "tipo": text, "nome": text,
        "confidenza": number, "colori": types.Schema(type=types.Type.ARRAY, items=color)})


def gemini_generate_patterns(api_key: str, model: str) -> Callable[..., str]:
    """Fornitore e modello da IA_*_DETTAGLI, come la lettura dei colori."""
    from google.genai import types

    from trovai_pipeline.ai_client import ai_client
    from trovai_pipeline.catalog_features import _json_generator

    return _json_generator(ai_client("dettagli", api_key), model, types.Schema(type=types.Type.ARRAY, items=types.Schema(
        type=types.Type.OBJECT, required=["id", "fantasia"],
        properties={"id": types.Schema(type=types.Type.INTEGER), "fantasia": pattern_schema()})))


def known_pattern(value: Any, patterns: Mapping[str, tuple[str, tuple[str, ...]]]) -> str | None:
    from trovai_pipeline.catalog_prints import comparable

    said = comparable(value)
    return next((name for name, (_, synonyms) in patterns.items()
                 if said and said in {comparable(n) for n in (name, *synonyms)}), None)


def clean_pattern(value: Any, patterns: Mapping[str, tuple[str, tuple[str, ...]]], minimum: int,
                  usable: bool = True) -> dict[str, Any] | None:
    """Risposta pronta da salvare, o None se manca qualcosa (tipo, un colore, una tonalita'): allora si richiede."""
    from trovai_pipeline.catalog_prints import percent

    if not isinstance(value, Mapping) or value.get("stato") not in (SEEN, ABSENT, HIDDEN):
        return None
    if value["stato"] != SEEN:
        return {"stato": value["stato"], "tipo": None, "nome_proposto": None, "tipo_stato": None, "confidenza": None, "colori": None}
    name = " ".join(str(value.get("nome") or "").strip().lower().split())[:40]
    said = " ".join(str(value.get("tipo") or "").strip().lower().split())[:40]
    kind = known_pattern(said, patterns) or known_pattern(name, patterns)
    proposed = None if kind else name or (said if said != OTHER else "")
    colors = clean_colors(value.get("colori"))[:MAX_COLORS]
    if not (kind or proposed) or not colors or not all(c["tonalita"] for c in colors):
        return None
    confidence = percent(value.get("confidenza"))
    return {"stato": SEEN, "tipo": kind or OTHER, "nome_proposto": proposed, "confidenza": confidence,
            "tipo_stato": color_state(confidence, ["-"], minimum, usable),
            "colori": [c | {"stato": color_state(c["confidenza"], [c["tonalita"]], minimum, usable)} for c in colors]}


# ---------------------------------------------------------------------------- lettura

def pattern_signature(photo: Photo, sha: Any) -> str:
    """Cambia solo con la foto o con la domanda: un elenco piu' lungo non fa rileggere il catalogo."""
    return hashlib.sha256("|".join([PATTERN_VERSION, str(sha), *photo.links[1:]]).encode()).hexdigest()[:20]


def save_pattern(conn, asset_id: int, pattern: Mapping[str, Any], signature: str, model: str, *, reviewed: bool = False) -> None:
    conn.execute("""
        INSERT INTO catalog_photo_patterns (asset_id, stato, tipo, nome_proposto, tipo_stato, confidenza, colori, riguardata,
                                            firma, modello, versione)
        VALUES (?, ?, ?, ?, ?, ?, CAST(? AS JSONB), ?, ?, ?, ?)
        ON CONFLICT (asset_id) DO UPDATE SET stato = excluded.stato, tipo = excluded.tipo, nome_proposto = excluded.nome_proposto,
            tipo_stato = excluded.tipo_stato, confidenza = excluded.confidenza, colori = excluded.colori,
            riguardata = excluded.riguardata, firma = excluded.firma, modello = excluded.modello, versione = excluded.versione,
            letta_il = CURRENT_TIMESTAMP
    """, (asset_id, pattern["stato"], pattern["tipo"], pattern["nome_proposto"], pattern["tipo_stato"], pattern["confidenza"],
          json.dumps(pattern["colori"], ensure_ascii=False) if pattern["colori"] else None, reviewed, signature, model,
          PATTERN_VERSION))


def rescale(colors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Quote che insieme superano il 100% (un colore aggiunto dal secondo sguardo) riportate a 100, in proporzione."""
    total = sum(c["quota"] or 0 for c in colors)
    if total <= 105:  # gli arrotondamenti non contano
        return colors
    return [c | {"quota": round((c["quota"] or 0) * 100 / total)} for c in colors]


def confirmed(first: Mapping[str, Any], second: Mapping[str, Any], garment: Iterable[str] = ()) -> dict[str, Any]:
    """Prima lettura con lo stato aggiornato dal secondo sguardo. I valori letti non cambiano; solo una fantasia non
    vista la prima volta (ma nominata altrove) e vista ora si prende dalla seconda. Un colore che mancava si aggiunge
    se lo vedono sia il secondo sguardo sia la lettura del capo (``garment``)."""
    if first["stato"] != SEEN:
        return dict(second if second["stato"] == SEEN else first)
    sure = {(c["colore"], c["tonalita"]) for c in second["colori"] or [] if c["stato"] == SURE}
    same = second["tipo"] == first["tipo"] and second["tipo_stato"] == SURE
    colors = [c | {"stato": SURE if (c["colore"], c["tonalita"]) in sure else c["stato"]} for c in first["colori"]]
    known = {c["colore"] for c in colors}
    colors += [c for c in second["colori"] or [] if c["colore"] in set(garment) - known]
    return {**first, "tipo_stato": SURE if same else first["tipo_stato"] if second["tipo"] == first["tipo"] else UNSURE,
            "colori": rescale(colors[:MAX_COLORS])}


def garment_colors(conn) -> dict[int, list[str]]:
    """Colori principali e secondari del capo letti dalla foto, dal piu' presente."""
    out: dict[int, list[str]] = {}
    for asset, color in conn.execute("""SELECT asset_id, colore FROM catalog_photo_colors
                                        WHERE fonte = 'foto' AND ruolo <> 'minore' ORDER BY asset_id, ordine""").fetchall():
        out.setdefault(int(asset), []).append(str(color))
    return out


def tidy_patterns(conn, garments: Mapping[int, list[str]]) -> set[int]:
    """Regole del codice sulle fantasie salvate, senza chiamate. Foto che mostra solo un pezzo: "tinta unita" non si puo'
    dire. Se il colore che prevale nella fantasia non e' quello del capo torna "incerto". Restituisce le foto da
    riguardare perche' i colori delle due letture non coincidono."""
    conn.execute(f"""UPDATE catalog_photo_patterns p SET stato = '{HIDDEN}' FROM catalog_photo_readings r
                     WHERE r.asset_id = p.asset_id AND NOT r.foto_utile AND p.stato = '{ABSENT}'""")
    different: set[int] = set()
    for asset, pattern in saved_patterns(conn).items():
        garment = garments.get(asset)
        if pattern["stato"] == SEEN and rescale(pattern["colori"]) != pattern["colori"]:
            pattern["colori"] = rescale(pattern["colori"])
            conn.execute("UPDATE catalog_photo_patterns SET colori = CAST(? AS JSONB) WHERE asset_id = ?",
                         (json.dumps(pattern["colori"], ensure_ascii=False), asset))
        if pattern["stato"] != SEEN or pattern["riguardata"] or not garment:
            continue
        colors = pattern["colori"]
        if set(garment) - {c["colore"] for c in colors}:
            different.add(asset)
        if colors[0]["colore"] != garment[0]:
            different.add(asset)
            colors[0]["stato"] = UNSURE
            conn.execute("UPDATE catalog_photo_patterns SET colori = CAST(? AS JSONB) WHERE asset_id = ?",
                         (json.dumps(colors, ensure_ascii=False), asset))
    conn.commit()
    return different


def saved_patterns(conn) -> dict[int, dict[str, Any]]:
    if not conn.execute("SELECT to_regclass('catalog_photo_patterns')").fetchone()[0]:
        return {}
    return {int(a): {"stato": s, "tipo": t, "nome_proposto": n, "tipo_stato": ts, "confidenza": c, "riguardata": bool(r), "firma": f,
                     "colori": json.loads(v) if isinstance(v, str) else v}
            for a, s, t, n, ts, c, v, r, f in conn.execute("""
                SELECT asset_id, stato, tipo, nome_proposto, tipo_stato, confidenza, colori, riguardata, firma
                FROM catalog_photo_patterns""").fetchall()}


def claimed_products(conn) -> set[int]:
    """Prodotti di cui il negozio o la prima lettura nominano una fantasia."""
    def marks(values: tuple[str, ...]) -> str:
        return ", ".join("?" for _ in values)

    return {int(r[0]) for r in conn.execute(f"""
        SELECT product_id FROM catalog_product_features WHERE feature IN ({marks(CLAIMED_FEATURES)})
        UNION
        SELECT variants.product_id FROM catalog_image_ai_assets assets
        JOIN offer_visual_enrichments links ON links.asset_id = assets.id
        JOIN merchant_offers offers ON offers.id = links.offer_id
        JOIN product_variants variants ON variants.id = offers.variant_id
        WHERE assets.visual_pattern IN ({marks(CLAIMED_PATTERNS)})
    """, (*CLAIMED_FEATURES, *CLAIMED_PATTERNS)).fetchall()}


def _ask(conn, todo: list[Photo], generate: Callable[..., str], download: Callable[[str], tuple[bytes, str]],
         use: Callable[[Photo, Any], bool], patterns: Mapping[str, Any], stats: dict[str, int]) -> list[Photo]:
    """Chiede in gruppi sempre piu' piccoli; ``use`` dice se la risposta e' completa. Restituisce chi resta senza."""
    for most in ROUNDS:
        again: list[Photo] = []
        for batch, images in _batches(todo, download, most):
            conn.commit()  # nessuna transazione aperta durante l'attesa
            if not images:
                again += batch
                continue
            stats["chiamate_fantasie"] += 1
            try:
                answers = _answers(generate(patterns_prompt(batch, patterns), images))
            except Exception as exc:
                stats["errori_fantasie"] += 1
                print(f"Fantasie non lette ({len(batch)} foto): {str(exc)[:160]}")
                again += batch
                continue
            again += [p for p in batch if not use(p, answers.get(p.asset_id, {}).get("fantasia"))]
        todo = again
        if not todo:
            break
    conn.commit()
    return todo


def read_patterns(conn, generate: Callable[..., str], download: Callable[[str], tuple[bytes, str]], *, model: str = "",
                  minimum: int = 85, products: Iterable[int] = (), limit: int = 0) -> dict[str, int]:
    """Fantasia delle foto che non ce l'hanno ancora, poi il secondo sguardo a quelle dubbie: tutto in un passaggio."""
    from trovai_pipeline.catalog_features import ensure_feature_schema

    ensure_feature_schema(conn)
    ensure_pattern_schema(conn)
    patterns, chosen = load_patterns(conn), set(products)
    # Una fantasia proposta che ora sta nell'elenco prende il suo nome, senza richiederla.
    for asset, name in conn.execute("SELECT asset_id, nome_proposto FROM catalog_photo_patterns WHERE tipo = ?", (OTHER,)).fetchall():
        if kind := known_pattern(name, patterns):
            conn.execute("UPDATE catalog_photo_patterns SET tipo = ?, nome_proposto = NULL WHERE asset_id = ?", (kind, asset))
    photos = [p for p in catalog_photos(conn, load_vocabulary(conn)) if not chosen or p.product_id in chosen]
    hashes = dict(conn.execute("SELECT id, image_sha256 FROM catalog_image_ai_assets").fetchall())
    signatures = {p.asset_id: pattern_signature(p, hashes.get(p.asset_id)) for p in photos}
    useful = dict(conn.execute("SELECT asset_id, foto_utile FROM catalog_photo_readings").fetchall())
    for photo in photos:
        photo.usable = useful.get(photo.asset_id) is not False
    saved = saved_patterns(conn)
    todo = [p for p in photos if saved.get(p.asset_id, {}).get("firma") != signatures[p.asset_id]]
    todo = todo[:limit] if limit > 0 else todo
    stats = {"fantasie_da_leggere": len(todo), "fantasie_riguardate": 0, "chiamate_fantasie": 0, "errori_fantasie": 0}

    def first(photo: Photo, answer: Any) -> bool:
        pattern = clean_pattern(answer, patterns, minimum, photo.usable)
        if pattern:
            save_pattern(conn, photo.asset_id, pattern, signatures[photo.asset_id], model)
        return pattern is not None

    left = _ask(conn, todo, generate, download, first, patterns, stats)
    for photo in left:
        print(f"Fantasia della foto {photo.asset_id} non letta: si riprova da sola al prossimo passaggio.")
    stats["fantasie_non_lette"] = len(left)

    garments = garment_colors(conn)
    different = tidy_patterns(conn, garments)
    saved, claimed = saved_patterns(conn), claimed_products(conn)

    def doubtful(photo: Photo) -> bool:
        pattern = saved.get(photo.asset_id)
        if not pattern or pattern["riguardata"] or not photo.usable or pattern["firma"] != signatures[photo.asset_id]:
            return False
        if pattern["stato"] != SEEN:
            return photo.product_id in claimed
        return photo.asset_id in different or pattern["tipo_stato"] == UNSURE or any(c["stato"] == UNSURE for c in pattern["colori"])

    def second(photo: Photo, answer: Any) -> bool:
        pattern = clean_pattern(answer, patterns, minimum)
        if pattern:
            save_pattern(conn, photo.asset_id, confirmed(saved[photo.asset_id], pattern, garments.get(photo.asset_id, ())), signatures[photo.asset_id], model, reviewed=True)
            stats["fantasie_riguardate"] += 1
        return pattern is not None

    _ask(conn, [p for p in photos if doubtful(p)], generate, download, second, patterns, stats)
    return stats


def pattern_line(pattern: Mapping[str, Any] | None) -> str:
    if pattern is None:
        return "fantasia: non ancora letta"
    if pattern["stato"] != SEEN:
        return "fantasia: " + ("nessuna, tinta unita" if pattern["stato"] == ABSENT else "non si vede")
    name = pattern["tipo"] + (f" \"{pattern['nome_proposto']}\", da approvare" if pattern["nome_proposto"] else "")
    return f"fantasia: {name} [{pattern['confidenza']}, {pattern['tipo_stato']}] - " + "; ".join(
        _color_text(c["colore"], c["sfumatura"], c["tonalita"]) + (f" {c['quota']}%" if c["quota"] is not None else "")
        + f" [{c['confidenza']}, {c['stato']}]" for c in pattern["colori"])
