"""Catalogo di valutazione: circa 100 prodotti vari, in uno schema separato.

Serve per misurare la ricerca (domande di prova in web/scripts/eval) prima di
introdurre i vettori. Tutto finisce nello schema PostgreSQL ``trovai_eval``
(o quello indicato con --schema): il catalogo in "public" (i 20 prodotti di prova
o quello dell'app) non viene mai letto ne' modificato.

Esegue in ordine:
1. download del feed e scelta dei prodotti (vedi select_eval_products);
2. normalizzazione con le regole e con Gemini, nello schema separato;
3. vettori e tag visivi delle foto, nello schema separato;
4. caratteristiche e stili (testo, Gemini solo per le voci nuove, foto);
5. controllo che nessuna tabella o vista dello schema punti a "public";
6. riepilogo.

Uso:  python -m trovai_pipeline.eval_catalog --apply
      python -m trovai_pipeline.eval_catalog --apply --solo-immagini
      python -m trovai_pipeline.eval_catalog --apply --solo-caratteristiche
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from collections import defaultdict

from trovai_pipeline.feed_cleaner import CleanProduct, normalized_text

DEFAULT_SCHEMA = "trovai_eval"
DEFAULT_LIMIT = 100

# Parole che rendono un prodotto utile per le domande descrittive e per sinonimi
# (piumino, pantofole, dolcevita, elegante, montagna...) e per i nomi esatti: a parita'
# di sottocategoria questi prodotti vengono scelti prima.
PRIORITY_TERMS = (
    "piumino", "puffer", "down", "nuptse", "imbottit", "padded", "cappuccio", "hood",
    "dolcevita", "collo alto", "turtleneck", "rollneck", "pantofol", "shearling", "montone",
    "lana", "wool", "cashmere", "gore-tex", "gtx", "waterproof", "impermeabil", "trekking",
    "hiker", "montagna", "sartorial", "monopetto", "abito", "blazer", "camicia", "cappotto",
    "caban", "mocassin", "elegant", "kinvara", "578", "tasman", "boston", "chuck 70", "desert boot",
    "bomber", "duffel", "beanie",
)


def _priority(product: CleanProduct) -> int:
    text = " " + normalized_text(" ".join(filter(None, (product.source_title, product.description)))) + " "
    return sum(1 for term in PRIORITY_TERMS if re.search(rf"(?<![a-z0-9]){re.escape(term)}", text))


def select_eval_products(products: list[CleanProduct], limit: int) -> list[CleanProduct]:
    """Prodotti vari per la valutazione, sempre con lo stesso risultato a parita' di feed.

    - un solo prodotto per modello (stesso marchio e titolo senza taglia), con foto;
    - giro tra le sottocategorie, cosi' sono rappresentate tutte;
    - dentro una sottocategoria, giro tra le marche, prima i prodotti utili alle
      domande descrittive (PRIORITY_TERMS).
    """
    families: dict[tuple[str, str], CleanProduct] = {}
    for product in products:
        if not product.image_link:
            continue
        key = ((product.brand or str(product.advertiser_id)).casefold(),
               (product.clean_title or product.title or product.source_title).casefold())
        families.setdefault(key, product)

    by_subcategory: dict[str, dict[str, list[CleanProduct]]] = defaultdict(lambda: defaultdict(list))
    for (brand, _), product in families.items():
        by_subcategory[product.sottocategoria or "~"][brand].append(product)

    queues: dict[str, list[CleanProduct]] = {}
    for subcategory, brands in by_subcategory.items():
        for items in brands.values():
            items.sort(key=lambda p: (-_priority(p), p.clean_title or "", p.source_product_id))
        order = sorted(brands, key=lambda b: (-_priority(brands[b][0]), b))
        queue: list[CleanProduct] = []
        depth = 0
        while any(depth < len(brands[b]) for b in order):
            queue.extend(brands[b][depth] for b in order if depth < len(brands[b]))
            depth += 1
        queues[subcategory] = queue

    selected: list[CleanProduct] = []
    depth = 0
    while len(selected) < limit and any(depth < len(q) for q in queues.values()):
        for subcategory in sorted(queues):
            if depth < len(queues[subcategory]) and len(selected) < limit:
                selected.append(queues[subcategory][depth])
        depth += 1
    return selected


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="Esegue davvero download, Gemini e scritture.")
    parser.add_argument("--schema", default=DEFAULT_SCHEMA, help=f"Schema separato (predefinito: {DEFAULT_SCHEMA}).")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="Numero di prodotti (predefinito: 100).")
    parser.add_argument("--con-vettori", action="store_true",
                        help="Calcola anche i vettori delle foto (fase 2). Senza: solo i tag visivi, "
                             "che la ricerca attuale usa; i vettori si aggiungono dopo senza rifare l'analisi.")
    parser.add_argument("--solo-immagini", action="store_true",
                        help="Non riscarica il feed: ripete solo vettori e tag visivi dello schema separato.")
    parser.add_argument("--solo-caratteristiche", action="store_true",
                        help="Solo caratteristiche e stili: regole su testo e foto, Gemini per le voci nuove.")
    parser.add_argument("--rileggi-grafiche", action="store_true",
                        help="Gemini rilegge stampe, ricami, toppe e loghi di tutti i prodotti (dopo una regola nuova).")
    parser.add_argument("--rileggi-marche", action="store_true",
                        help="Cerca di nuovo sul web il simbolo del logo di tutte le marche (tabella brand_logo_symbols).")
    parser.add_argument("--solo-falliti", action="store_true",
                        help="Non riscarica il feed: rilancia solo i prodotti falliti o da rivedere (foto, testi, "
                             "caratteristiche, facce, occasioni).")
    parser.add_argument("--senza-gemini", action="store_true",
                        help="Caratteristiche solo con le regole (nessuna lettura delle descrizioni con Gemini).")
    args = parser.parse_args()

    from trovai_pipeline.database import SCHEMA_ENV, schema_override

    os.environ[SCHEMA_ENV] = args.schema
    schema = schema_override()  # valida il nome (mai "public")
    if not args.apply:
        print(f"ANTEPRIMA: nessuna modifica. Usa --apply per creare il catalogo nello schema {schema}.")
        return
    if args.limit < 1:
        raise SystemExit("--limit deve essere almeno 1.")

    from trovai_pipeline.awin_sync import bootstrap_clean_catalog
    from trovai_pipeline.config import load_secrets, project_root
    from trovai_pipeline.database import (
        CATALOG_RELATIONS,
        FEATURE_RELATIONS,
        VISUAL_RELATIONS,
        connect_database,
        database_settings,
        foreign_relations,
    )
    from trovai_pipeline.catalog_features import enrich_features
    from trovai_pipeline.pipeline import enrich_images, enrich_texts
    from trovai_pipeline.pipeline_state import RunClock, nothing_to_redo, print_run_summary, set_only_failed

    clock = RunClock()
    set_only_failed(args.solo_falliti)

    settings = database_settings(project_root(), load_secrets())
    if settings.backend != "postgres" or settings.schema != schema:
        raise SystemExit("Serve PostgreSQL (DATABASE_URL) per il catalogo di valutazione.")

    def check_isolation(required: tuple[str, ...] = CATALOG_RELATIONS) -> None:
        with connect_database(settings) as conn:
            problems = foreign_relations(conn, schema, required)
        if problems:
            raise SystemExit("STOP: lo schema di valutazione punta ad altri schemi: " + "; ".join(problems))

    print(f"Schema di valutazione: {schema} (il catalogo in public non viene toccato)")
    if args.solo_falliti and nothing_to_redo(settings):
        print_run_summary(settings, clock)
        return

    def features_step() -> None:
        print("\nCARATTERISTICHE E STILI (testo, foto" + ("" if args.senza_gemini else ", Gemini per le voci nuove") + ")")
        for key, value in enrich_features(apply=True, use_gemini=not args.senza_gemini,
                                          reread_graphics=args.rileggi_grafiche,
                                          reread_brands=args.rileggi_marche).items():
            print(f"  {key}: {value}")

    if args.solo_caratteristiche:
        check_isolation()
        features_step()
        check_isolation(CATALOG_RELATIONS + VISUAL_RELATIONS + FEATURE_RELATIONS)
        print(f"\nCARATTERISTICHE PRONTE (schema {schema})")
        print_run_summary(settings, clock)
        return
    if args.solo_immagini or args.solo_falliti:
        print("1/3 FEED E NORMALIZZAZIONE: saltati (" + ("--solo-falliti: solo i prodotti falliti o da rivedere"
                                                        if args.solo_falliti else "--solo-immagini") + ")")
        check_isolation()
    else:
        print(f"1/3 FEED E NORMALIZZAZIONE ({args.limit} prodotti)")
        catalog = bootstrap_clean_catalog(limit=args.limit, ai_limit=args.limit, export_csv=None,
                                          replace_catalog=True, selector=select_eval_products)
        for key, value in catalog.items():
            print(f"  {key}: {value}")
        check_isolation()

    print("\n2/3 " + ("VETTORI E TAG VISIVI DELLE IMMAGINI" if args.con_vettori
                      else "TAG VISIVI DELLE IMMAGINI (vettori non calcolati: aggiungi --con-vettori in fase 2)"))
    for key, value in enrich_images(apply=True, limit=0, embeddings=args.con_vettori).items():
        print(f"  {key}: {value}")
    if args.con_vettori:
        print("\n   VETTORI DEL TESTO DEI PRODOTTI (titolo, marca, categoria, descrizione)")
        for key, value in enrich_texts(apply=True, limit=0).items():
            print(f"  {key}: {value}")
    features_step()
    check_isolation(CATALOG_RELATIONS + VISUAL_RELATIONS + FEATURE_RELATIONS)

    print("\n3/3 RIEPILOGO PER SOTTOCATEGORIA")
    with connect_database(settings) as conn:
        rows = conn.execute("""
            SELECT COALESCE(sottocategoria, '-'), COUNT(*), COUNT(DISTINCT brand)
            FROM catalog_search GROUP BY 1 ORDER BY 1
        """).fetchall()
    for subcategory, count, brands in rows:
        print(f"  {subcategory}: {count} prodotti, {brands} marche")
    print(f"  TOTALE: {sum(r[1] for r in rows)} prodotti")
    print(f"\nCATALOGO DI VALUTAZIONE PRONTO (schema {schema})")
    print_run_summary(settings, clock)


def run() -> None:
    """main() con un messaggio semplice al posto delle righe di errore tecnico quando internet,
    Gemini o il database non rispondono: il lavoro fatto resta salvato."""
    from trovai_pipeline.database import stop_cleanly

    again = " ".join(a for a in sys.argv[1:] if a not in ("--rileggi-grafiche", "--rileggi-marche"))
    stop_cleanly(main, f"python -m trovai_pipeline.eval_catalog {again}",
                 "  (senza --rileggi-grafiche: riprende dai prodotti non ancora letti)"
                 if "--rileggi-grafiche" in sys.argv else "")


if __name__ == "__main__":
    run()
