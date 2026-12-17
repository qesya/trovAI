"""Ambiente di prova: catalogo piccolo (20 prodotti) con vettori e tag visivi.

Esegue in ordine, sul database indicato in .env:
1. download del feed Awin e scelta di N prodotti bilanciati tra i negozi;
2. normalizzazione completa con le regole e con Gemini (ricostruzione che
   conserva gli ID, vedi awin_sync.bootstrap_clean_catalog);
3. per ogni immagine: vettore Gemini Embedding 2 nella colonna pgvector e tag
   visivi strutturati; i campi rimasti vuoti vengono completati dalla foto;
4. un riepilogo leggibile prodotto per prodotto.

ATTENZIONE: tiene nel catalogo solo i prodotti scelti. Usarlo esclusivamente
su un database di prova, mai su quello dell'app pubblicata.

Uso:  python -m trovai_pipeline.test_environment --apply --replace-catalog
"""

from __future__ import annotations

import argparse

from trovai_pipeline.awin_sync import bootstrap_clean_catalog
from trovai_pipeline.config import load_secrets, project_root
from trovai_pipeline.database import connect_database, database_settings
from trovai_pipeline.pipeline import enrich_images


def summary(limit: int) -> list[tuple]:
    settings = database_settings(project_root(), load_secrets())
    with connect_database(settings) as conn:
        return list(conn.execute("""
            SELECT search.id, search.brand, search.title, search.sottocategoria, search.color,
                   search.material, enriched.visual_pattern,
                   enriched.embedding IS NOT NULL AS has_vector,
                   COALESCE(enriched.filled_fields, '{}'::jsonb)
            FROM catalog_search AS search
            LEFT JOIN catalog_search_enriched AS enriched ON enriched.id = search.id
            ORDER BY search.id
            LIMIT ?
        """, (limit,)).fetchall())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="Esegue davvero download, Gemini e scritture.")
    parser.add_argument("--replace-catalog", action="store_true",
                        help="Conferma: nel database restano solo i prodotti di prova.")
    parser.add_argument("--limit", type=int, default=20, help="Numero di prodotti di prova (predefinito: 20).")
    parser.add_argument("--solo-immagini", action="store_true",
                        help="Non riscarica il feed: ripete solo vettori e tag visivi sui prodotti gia' presenti "
                             "(le foto gia' analizzate non costano nuove chiamate).")
    args = parser.parse_args()
    if not args.apply:
        print("ANTEPRIMA: nessuna modifica. Usa --apply --replace-catalog su un database di prova.")
        return
    if not args.replace_catalog and not args.solo_immagini:
        raise SystemExit("Operazione protetta: aggiungi --replace-catalog (solo su un database di prova).")
    if args.limit < 1:
        raise SystemExit("--limit deve essere almeno 1.")

    if args.solo_immagini:
        print("1/3 FEED E NORMALIZZAZIONE: saltati (--solo-immagini)")
    else:
        print(f"1/3 FEED E NORMALIZZAZIONE ({args.limit} prodotti)")
        catalog = bootstrap_clean_catalog(limit=args.limit, ai_limit=args.limit, export_csv=None, replace_catalog=True)
        for key, value in catalog.items():
            print(f"  {key}: {value}")

    print("\n2/3 VETTORI E TAG VISIVI DELLE IMMAGINI")
    for key, value in enrich_images(apply=True, limit=0).items():
        print(f"  {key}: {value}")

    print("\n3/3 RIEPILOGO (campi presi dalla foto tra parentesi quadre)")
    for offer_id, brand, title, subcategory, color, material, pattern, has_vector, filled in summary(args.limit):
        def mark(name: str, value) -> str:
            text = value or "-"
            return f"[{text}]" if name in (filled or {}) else text
        print(f"  #{offer_id} {brand or '-'} | {title} | {mark('sottocategoria', subcategory)} | "
              f"colore {mark('color', color)} | materiale {mark('material', material)} | "
              f"fantasia {pattern or '-'} | vettore {'si' if has_vector else 'NO'}")
    print("\nAMBIENTE DI PROVA PRONTO")


if __name__ == "__main__":
    main()
