"""Simbolo del logo di ogni marca, cercato sul web una volta sola per marca.

Su un prodotto di una marca il cui logo raffigura una cosa (il coccodrillo Lacoste, il puma Puma,
l'albero Timberland) quella cosa e' quasi sempre il logo: logo e disegno dello stesso soggetto non si
distinguono con certezza. Per sapere quali marche hanno quale simbolo non ci si fida delle foto del
catalogo (un solo logo letto male toglierebbe tutta la marca): Gemini lo cerca sul web (ricerca
Google), una chiamata per gruppo di marche nuove, e il risultato resta nella tabella
``brand_logo_symbols``. Le marche gia' nella tabella non costano piu' nulla.

Serve a:
- il sito: "un cavallo, non come logo" toglie i prodotti delle marche con un cavallo nel logo;
- la lettura delle foto: sapendo che il logo Lacoste e' un coccodrillo, Gemini segna "del marchio" il
  coccodrillo di una felpa Lacoste con piu' sicurezza (e su un'altra marca e' piu' probabilmente un disegno);
- il report: loghi letti in foto con un soggetto diverso da quello del web, da controllare a mano.
"""

from __future__ import annotations

import json
import re
import unicodedata
from typing import Any, Callable, Iterable, Mapping

BRANDS_PER_CALL = 10
STATES = ("figura", "nessuna figura", "sconosciuto")


def brand_key(brand: Any) -> str:
    """La marca come la confronta il sito: minuscole, senza accenti, solo lettere e cifre."""
    text = unicodedata.normalize("NFKD", str(brand or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", text)


def ensure_brand_symbol_schema(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS brand_logo_symbols (
            brand_key TEXT PRIMARY KEY,
            brand TEXT NOT NULL,
            stato TEXT NOT NULL CHECK (stato IN ('figura', 'nessuna figura', 'sconosciuto')),
            simboli JSONB NOT NULL DEFAULT '[]'::jsonb,
            soggetti TEXT[] NOT NULL DEFAULT '{}',
            fonti TEXT[] NOT NULL DEFAULT '{}',
            origin TEXT NOT NULL DEFAULT 'gemini',
            checked_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
    """)


def unknown_brands(conn) -> dict[str, str]:
    """Marche del catalogo non ancora cercate: chiave -> nome come lo scrive il negozio."""
    ensure_brand_symbol_schema(conn)
    out: dict[str, str] = {}
    for (brand,) in conn.execute("""
        SELECT brand FROM catalog_products WHERE COALESCE(btrim(brand), '') <> ''
        GROUP BY brand ORDER BY count(*) DESC, brand
    """).fetchall():
        key = brand_key(brand)
        if key and key not in out:
            out[key] = str(brand).strip()
    known = {r[0] for r in conn.execute("SELECT brand_key FROM brand_logo_symbols").fetchall()}
    return {k: v for k, v in out.items() if k not in known}


OFFLINE = "gemini senza ricerca"  # risposta di Gemini senza il web: si rifa' con la ricerca quando c'e'


def symbols_prompt(brands: Iterable[str], tree_text: str, *, web: bool = True) -> str:
    listing = json.dumps(list(brands), ensure_ascii=False)
    how = ("cerca sul web il suo LOGO ufficiale" if web else
           "SENZA cercare sul web, con quello che sai gia' con certezza sul suo LOGO ufficiale,")
    source = ('- "fonte": l\'indirizzo della pagina da cui lo sai (sito ufficiale o enciclopedia).\n' if web else
              '- Rispondi "figura" o "nessuna figura" SOLO per marche che conosci bene e di cui sei sicuro del logo;\n'
              '  per tutte le altre (marche piccole, nomi generici, dubbi) "sconosciuto".\n')
    return f"""Per ogni marca di abbigliamento e accessori della lista {how} e dimmi
se raffigura una cosa del mondo reale (un animale, una pianta, un oggetto, una persona) oppure no.
- "stato": "figura" se il logo (o uno dei loghi principali della marca) raffigura una o piu' cose;
  "nessuna figura" se e' solo il nome, una sigla, una forma astratta o geometrica (lo swoosh Nike, le tre
  strisce); "sconosciuto" se non trovi la marca o non sei sicuro di quale sia (nomi uguali di aziende diverse).
- "simboli": per ogni simbolo con una figura, "descrizione" breve in italiano (es. "coccodrillo verde")
  e "soggetti": le cose raffigurate, in italiano, al singolare, con il nome piu' preciso; per ogni soggetto
  "nome" e "sopra" (il nodo dell'albero sotto cui sta, se e' nuovo). Usa i nomi dell'albero quando ci sono.
  Esempi: Lacoste -> coccodrillo; Puma -> puma; Timberland -> albero; Ralph Lauren -> giocatore di polo a
  cavallo: soggetti "cavallo" e "persona". Un logo che e' solo una scritta: simboli vuoti.
{source}Non inventare: se non lo sai, "sconosciuto".
ALBERO DEI SOGGETTI:
{tree_text}
Rispondi SOLO con JSON, senza altro testo:
[{{"marca": "...", "stato": "figura", "simboli": [{{"descrizione": "...", "soggetti": [{{"nome": "...", "sopra": "..."}}]}}], "fonte": "..."}}]
MARCHE: {listing}"""


def _json_from_text(text: str) -> Any:
    """La risposta con la ricerca Google e' testo: si prende il JSON dentro (anche tra ``` ```)."""
    cleaned = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.MULTILINE).strip()
    start, end = cleaned.find("["), cleaned.rfind("]")
    if start < 0 or end <= start:
        raise ValueError("nessun JSON nella risposta")
    return json.loads(cleaned[start:end + 1])


def _save_answers(conn, batch: Mapping[str, str], reply: Any, sources: list[str], origin: str,
                  tree: dict, index: dict, stats: dict[str, int]) -> None:
    from trovai_pipeline.catalog_prints import ancestors, resolve_subject

    answers = {brand_key(a.get("marca")): a for a in reply if isinstance(a, Mapping)} if isinstance(reply, list) else {}
    for key, brand in batch.items():
        answer = answers.get(key)
        state = answer.get("stato") if answer else None
        if state not in STATES:
            continue  # senza risposta valida: si riprova al prossimo passaggio
        symbols: list[dict[str, Any]] = []
        nodes: list[str] = []
        for symbol in answer.get("simboli") or [] if state == "figura" else []:
            if not isinstance(symbol, Mapping):
                continue
            direct = []
            for subject in symbol.get("soggetti") or []:
                item = subject if isinstance(subject, Mapping) else {"nome": subject}
                resolved = resolve_subject(conn, item, tree, index)
                if resolved and resolved not in direct:
                    direct.append(resolved)
            if direct:
                symbols.append({"descrizione": str(symbol.get("descrizione") or "").strip()[:120], "soggetti": direct})
                nodes += [n for k in direct for n in ancestors(k, tree) if n not in nodes]
        if state == "figura" and not symbols:
            state = "sconosciuto"  # "figura" senza soggetti riconoscibili: non si usa
        found = ([str(answer.get("fonte") or "").strip()] + list(sources)) if origin == "gemini" else []
        conn.execute("""
            INSERT INTO brand_logo_symbols (brand_key, brand, stato, simboli, soggetti, fonti, origin)
            VALUES (?, ?, ?, ?::jsonb, ?, ?, ?)
            ON CONFLICT (brand_key) DO UPDATE SET brand = excluded.brand, stato = excluded.stato,
                simboli = excluded.simboli, soggetti = excluded.soggetti, fonti = excluded.fonti,
                origin = excluded.origin, checked_at = now()
            WHERE brand_logo_symbols.origin <> 'manuale'
        """, (key, brand, state, json.dumps(symbols, ensure_ascii=False), nodes,
              [f for f in dict.fromkeys(found) if f][:5], origin))
        stats[{"figura": "marche_con_figura", "nessuna figura": "marche_senza_figura",
               "sconosciuto": "marche_sconosciute"}[state]] += 1
        if origin == OFFLINE:
            stats["marche_senza_ricerca"] += 1


def find_brand_symbols(conn, generate: Callable[[str], tuple[str, list[str]]] | None, *, limit: int = 0,
                       reread: bool = False, offline: Callable[[str], str] | None = None) -> dict[str, int]:
    """Marche nuove: il simbolo del loro logo, dal web (``generate`` restituisce testo e fonti trovate).

    Si cercano con la ricerca Google anche le marche lette prima senza ricerca. Se la ricerca Google non e'
    disponibile (quota zero o finita), le marche nuove le legge ``offline`` (Gemini senza web, solo le
    risposte sicure), salvate con origine "gemini senza ricerca": al primo lancio con la ricerca attiva si
    rifanno. ``reread``: si cercano di nuovo tutte. Senza Gemini non si fa niente: il sito usa allora le
    marche con quel soggetto nei loghi letti in foto."""
    from trovai_pipeline.catalog_prints import load_tree, subject_index, tree_for_prompt

    ensure_brand_symbol_schema(conn)
    if reread:
        conn.execute("DELETE FROM brand_logo_symbols WHERE origin IN ('gemini', ?)", (OFFLINE,))
    todo = unknown_brands(conn)
    stats = {"marche_nuove": len(todo), "marche_con_figura": 0, "marche_senza_figura": 0,
             "marche_sconosciute": 0, "marche_senza_ricerca": 0, "chiamate_marche": 0}
    keys = list(todo)[:limit] if limit > 0 else list(todo)
    # Lette senza ricerca: da rifare con la ricerca (dopo le nuove).
    redo = {k: b for k, b in conn.execute("SELECT brand_key, brand FROM brand_logo_symbols WHERE origin = ?",
                                          (OFFLINE,)).fetchall()} if generate is not None else {}
    names = {**redo, **todo}
    web_keys = keys + [k for k in redo if k not in keys]
    if not web_keys or (generate is None and offline is None):
        conn.commit()
        return stats
    tree = load_tree(conn)
    index = subject_index(tree)
    left = list(keys) if generate is None else []
    for start in range(0, len(web_keys) if generate is not None else 0, BRANDS_PER_CALL):
        batch = {k: names[k] for k in web_keys[start:start + BRANDS_PER_CALL]}
        conn.commit()  # nessuna transazione aperta durante l'attesa di Gemini
        try:
            text, sources = generate(symbols_prompt(batch.values(), tree_for_prompt(tree)))
            reply = _json_from_text(text)
            stats["chiamate_marche"] += 1
        except Exception as exc:  # si riprova al prossimo passaggio
            if quota_exhausted(exc):
                # Ricerca Google non disponibile (quota zero nel piano gratuito o finita): le marche nuove
                # rimaste le legge Gemini senza ricerca, se c'e'; le altre al prossimo lancio.
                left = [k for k in web_keys[start:] if k in todo]
                stats["marche_rimandate"] = len(web_keys) - start
                print("Ricerca Google per i simboli dei loghi NON disponibile ora per la chiave Gemini "
                      f"({quota_detail(exc)}). "
                      + (f"Le {len(left)} marche nuove le leggo senza ricerca (solo le risposte sicure); "
                         "si rifanno con la ricerca quando sara' attiva." if offline is not None and left else
                         "Le marche restano da cercare al prossimo lancio; intanto il sito usa le marche con quel "
                         "soggetto nei loghi letti in foto."))
                break
            print(f"Simboli dei loghi non cercati (marche {start + 1}-{start + len(batch)}): {str(exc)[:300]}")
            continue
        _save_answers(conn, batch, reply, sources, "gemini", tree, index, stats)
        conn.commit()
    if offline is not None and left:
        for start in range(0, len(left), BRANDS_PER_CALL):
            batch = {k: names[k] for k in left[start:start + BRANDS_PER_CALL]}
            conn.commit()
            try:
                reply = _json_from_text(offline(symbols_prompt(batch.values(), tree_for_prompt(tree), web=False)))
                stats["chiamate_marche"] += 1
            except Exception as exc:  # si riprova al prossimo passaggio
                print(f"Simboli dei loghi non letti senza ricerca (marche {start + 1}-{start + len(batch)}): "
                      f"{str(exc)[:300]}")
                continue
            _save_answers(conn, batch, reply, [], OFFLINE, tree, index, stats)
            conn.commit()
        stats["marche_rimandate"] = max(0, stats.get("marche_rimandate", 0) - stats["marche_senza_ricerca"])
    return stats


MANUAL = "manuale"  # scritto a mano: Gemini non lo sovrascrive mai, nemmeno con --rileggi-marche


def set_manual(conn, brand: str, spec: str) -> str:
    """Simbolo del logo scritto a mano: "volto" o "cavallo, persona" (soggetti), "nessuna" (logo senza
    figure), "sconosciuto" (non usarla). Restituisce cosa e' stato salvato."""
    from trovai_pipeline.catalog_prints import ancestors, load_tree, resolve_subject, subject_index

    ensure_brand_symbol_schema(conn)
    key = brand_key(brand)
    if not key:
        raise ValueError("marca vuota")
    wanted = spec.strip().lower()
    symbols: list[dict[str, Any]] = []
    nodes: list[str] = []
    if wanted in ("nessuna", "nessuna figura", "solo scritta"):
        state = "nessuna figura"
    elif wanted in ("sconosciuto", "sconosciuta"):
        state = "sconosciuto"
    else:
        tree = load_tree(conn)
        index = subject_index(tree)
        direct = []
        for name in (n.strip() for n in spec.split(",")):
            resolved = resolve_subject(conn, {"nome": name}, tree, index) if name else None
            if resolved and resolved not in direct:
                direct.append(resolved)
        if not direct:
            raise ValueError(f"nessun soggetto riconosciuto in {spec!r}")
        state = "figura"
        symbols = [{"descrizione": ", ".join(direct), "soggetti": direct}]
        nodes = [n for k in direct for n in ancestors(k, tree) if n not in nodes]
    conn.execute("""
        INSERT INTO brand_logo_symbols (brand_key, brand, stato, simboli, soggetti, fonti, origin)
        VALUES (?, ?, ?, ?::jsonb, ?, '{}', ?)
        ON CONFLICT (brand_key) DO UPDATE SET brand = excluded.brand, stato = excluded.stato, simboli = excluded.simboli,
            soggetti = excluded.soggetti, fonti = excluded.fonti, origin = excluded.origin, checked_at = now()
    """, (key, brand.strip(), state, json.dumps(symbols, ensure_ascii=False), nodes, MANUAL))
    conn.commit()
    return f"{brand.strip()}: {state}" + (f" -> {symbols[0]['descrizione']}" if symbols else "") + " [a mano]"


def drop_manual(conn, brand: str) -> bool:
    """Toglie la riga scritta a mano: la marca torna da cercare con Gemini."""
    ensure_brand_symbol_schema(conn)
    gone = conn.execute("DELETE FROM brand_logo_symbols WHERE brand_key = ? AND origin = ? RETURNING brand_key",
                        (brand_key(brand), MANUAL)).fetchall()
    conn.commit()
    return bool(gone)


def quota_exhausted(exc: BaseException) -> bool:
    """La quota di Gemini e' finita (429 RESOURCE_EXHAUSTED) anche dopo le pause."""
    text = str(exc)
    return "RESOURCE_EXHAUSTED" in text or " 429" in f" {text}"


def quota_detail(exc: BaseException) -> str:
    """Quale quota e' finita, dal messaggio di Google (es. il limite al giorno della ricerca Google)."""
    text = str(exc)
    found = re.findall(r"""['"]quota(?:Metric|Id)['"]:\s*['"]([^'"]+)['"]""", text)
    limit = re.findall(r"""['"]quotaValue['"]:\s*['"]?(\d+)""", text)
    parts = list(dict.fromkeys(found))[:2] + ([f"limite {limit[0]}"] if limit else [])
    if parts:
        return "quota: " + ", ".join(parts)
    # Formato non riconosciuto: il messaggio di Google per intero (senza a capo), per capire quale limite e'.
    return "messaggio di Google: " + " ".join(text.split())[:900]


def brand_symbol_notes(conn) -> dict[str, str]:
    """Per la lettura delle foto: chiave della marca -> cosa raffigura il suo logo (dal web)."""
    if not conn.execute("SELECT to_regclass(current_schema() || '.brand_logo_symbols') IS NOT NULL").fetchone()[0]:
        return {}
    notes: dict[str, str] = {}
    for key, state, symbols in conn.execute("SELECT brand_key, stato, simboli FROM brand_logo_symbols").fetchall():
        if state == "nessuna figura":
            notes[key] = "il logo della marca non raffigura figure (solo nome, sigla o forma astratta)"
        elif state == "figura":
            parts = [s.get("descrizione") or ", ".join(s.get("soggetti") or []) for s in symbols or []]
            notes[key] = "il logo della marca raffigura: " + "; ".join(p for p in parts if p)
    return notes


def gemini_generate_brand_symbols(api_key: str, model: str) -> Callable[[str], tuple[str, list[str]]]:
    """Domanda con la ricerca Google attiva: restituisce il testo e gli indirizzi delle pagine usate."""
    from google.genai import types

    from trovai_pipeline.gemini import RateLimiter, call_with_retry, gemini_client

    client = gemini_client(api_key)
    limiter = RateLimiter()
    config = types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())], temperature=0)

    def generate(prompt: str) -> tuple[str, list[str]]:
        response = call_with_retry(lambda: client.models.generate_content(model=model, contents=[prompt], config=config),
                                   limiter=limiter, max_retries=1)
        sources: list[str] = []
        for candidate in getattr(response, "candidates", None) or []:
            metadata = getattr(candidate, "grounding_metadata", None)
            for chunk in getattr(metadata, "grounding_chunks", None) or []:
                uri = getattr(getattr(chunk, "web", None), "uri", None)
                if uri:
                    sources.append(str(uri))
        return response.text or "[]", sources

    return generate


def gemini_generate_brand_symbols_offline(api_key: str, model: str) -> Callable[[str], str]:
    """Stessa domanda senza ricerca Google (gratis): risposta JSON con lo schema."""
    from google.genai import types

    from trovai_pipeline.catalog_features import _json_generator
    from trovai_pipeline.gemini import RateLimiter, gemini_client

    subject = types.Schema(type=types.Type.OBJECT, required=["nome"], properties={
        "nome": types.Schema(type=types.Type.STRING), "sopra": types.Schema(type=types.Type.STRING)})
    schema = types.Schema(type=types.Type.ARRAY, items=types.Schema(
        type=types.Type.OBJECT, required=["marca", "stato"], properties={
            "marca": types.Schema(type=types.Type.STRING),
            "stato": types.Schema(type=types.Type.STRING, enum=list(STATES)),
            "simboli": types.Schema(type=types.Type.ARRAY, items=types.Schema(
                type=types.Type.OBJECT, required=["descrizione", "soggetti"], properties={
                    "descrizione": types.Schema(type=types.Type.STRING),
                    "soggetti": types.Schema(type=types.Type.ARRAY, items=subject)})),
        }))
    generate = _json_generator(gemini_client(api_key), model, schema, RateLimiter())
    return lambda prompt: generate(prompt)


def main() -> None:
    """Solo la ricerca dei simboli dei loghi, senza rileggere il catalogo: per provarla o completarla."""
    import argparse
    import os

    from trovai_pipeline.awin_sync import feed_enrichment_settings
    from trovai_pipeline.config import load_secrets, project_root
    from trovai_pipeline.database import SCHEMA_ENV, connect_database, database_settings, schema_override

    parser = argparse.ArgumentParser(description="Cerca sul web cosa raffigura il logo delle marche nuove del catalogo.")
    parser.add_argument("--schema", default="trovai_eval", help="Schema del catalogo (predefinito: trovai_eval).")
    parser.add_argument("--rileggi", action="store_true", help="Cerca di nuovo tutte le marche.")
    parser.add_argument("--imposta", action="append", default=[], metavar='"MARCA=SOGGETTI"',
                        help='Scrive a mano il simbolo del logo: "Obey=volto", "Polo Ralph Lauren=cavallo, persona", '
                             '"Levi\'s=nessuna", "Marca=sconosciuto". Gemini non lo sovrascrive mai.')
    parser.add_argument("--togli", action="append", default=[], metavar="MARCA",
                        help="Toglie il simbolo scritto a mano: la marca torna da cercare con Gemini.")
    args = parser.parse_args()
    os.environ[SCHEMA_ENV] = args.schema
    schema_override()  # valida il nome (mai "public")
    secrets = load_secrets()
    if args.imposta or args.togli:
        with connect_database(database_settings(project_root(), secrets)) as conn:
            for item in args.imposta:
                brand, _, spec = item.partition("=")
                if not spec.strip():
                    raise SystemExit(f'Scrivi "MARCA=SOGGETTI", per esempio "Obey=volto" (ricevuto: {item!r}).')
                try:
                    print("  " + set_manual(conn, brand, spec))
                except ValueError as exc:
                    raise SystemExit(f"{item}: {exc}") from exc
            for brand in args.togli:
                print(f"  {brand}: " + ("tolto, si cerca di nuovo con Gemini" if drop_manual(conn, brand)
                                        else "nessun simbolo scritto a mano"))
        return
    api_key, model = feed_enrichment_settings(secrets)
    if not api_key:
        raise SystemExit("Serve GEMINI_API_KEY.")
    print(f"Modello Gemini: {model} (con la ricerca Google)")
    with connect_database(database_settings(project_root(), secrets)) as conn:
        for key, value in find_brand_symbols(conn, gemini_generate_brand_symbols(api_key, model), reread=args.rileggi,
                                             offline=gemini_generate_brand_symbols_offline(api_key, model)).items():
            print(f"  {key}: {value}")


if __name__ == "__main__":
    from trovai_pipeline.database import stop_cleanly

    stop_cleanly(main, "python -m trovai_pipeline.brand_symbols", "")
