"""Pipeline scalabile per i feed Awin di TrovAI.

E' lo strumento da usare manualmente
quando si vuole costruire o ricostruire un catalogo: scarica il feed indicato
in ``AWIN_FEED_DOWNLOAD_URL``, normalizza i prodotti, usa Gemini per campi e
titoli, poi arricchisce immagini uniche con embedding e tag visivi.

Esempio di test piccolo (50 prodotti, 10 immagini):
  python future_feed_pipeline.py --apply --catalog-limit 50 --feed-ai-limit 50 --title-ai-limit 50 --image-limit 10

Per lavorare su tutti i prodotti disponibili si usa ``--catalog-limit 0`` e,
consapevolmente, limiti IA adeguati. Il programma non invia mai chiavi o feed
nel terminale e non sovrascrive materiale/prezzo/link dichiarati dal merchant.
"""

from __future__ import annotations

import argparse


from trovai_pipeline.catalog_features import enrich_features
from trovai_pipeline.config import load_secrets, project_root
from trovai_pipeline.visual_enrichment import enrich_catalog_images, ensure_visual_schema, gemini_clients
from trovai_pipeline.title_review import run_review
from trovai_pipeline.database import connect_database, database_settings
from trovai_pipeline.awin_sync import (
    bootstrap_clean_catalog,
    refresh_display_titles,
)




def ensure_future_visual_schema(conn) -> None:
    """Schema delle immagini: vedi visual_enrichment.ensure_visual_schema."""
    ensure_visual_schema(conn)


def visual_api_keys(secrets) -> tuple[str, str]:
    """Chiavi per vettori e visione: quelle dedicate, altrimenti GEMINI_API_KEY."""
    def key(*names: str) -> str:
        return next((str(secrets.get(n, "")).strip() for n in names if str(secrets.get(n, "")).strip()), "")
    return (key("GEMINI_EMBEDDING_API_KEY", "GEMINI_API_KEY"),
            key("GEMINI_VISION_API_KEY", "GEMINI_API_KEY", "GEMINI_FEED_API_KEY"))


def enrich_images(*, apply: bool, limit: int, embeddings: bool = True) -> dict[str, int]:
    """Vettori (pgvector) e tag visivi per le offerte; completa i campi vuoti."""
    secrets = load_secrets()
    settings = database_settings(project_root(), secrets)
    if settings.backend != "postgres":
        raise RuntimeError("Configura PostgreSQL prima dell'arricchimento immagini.")
    if not apply:
        return {"offers": 0}
    embedding_key, vision_key = visual_api_keys(secrets)
    if not embedding_key or not vision_key:
        raise RuntimeError("Serve una chiave Gemini (GEMINI_API_KEY oppure GEMINI_EMBEDDING_API_KEY e GEMINI_VISION_API_KEY).")
    with connect_database(settings) as conn:
        stats = enrich_catalog_images(conn, gemini_clients(embedding_key, vision_key), limit=limit, embeddings=embeddings)
    return stats.as_dict()


def enrich_texts(*, apply: bool, limit: int) -> dict[str, int]:
    """Vettori del testo dei prodotti (titolo, marca, categoria, descrizione)."""

    from trovai_pipeline.ai_client import ai_client
    from trovai_pipeline.image_embeddings import create_text_embedding
    from trovai_pipeline.text_embeddings import enrich_catalog_texts

    secrets = load_secrets()
    settings = database_settings(project_root(), secrets)
    if settings.backend != "postgres":
        raise RuntimeError("Configura PostgreSQL prima dei vettori del testo.")
    if not apply:
        return {"offers": 0}
    embedding_key, _ = visual_api_keys(secrets)
    if not embedding_key:
        raise RuntimeError("Serve una chiave Gemini (GEMINI_API_KEY oppure GEMINI_EMBEDDING_API_KEY).")
    client = ai_client("vettori", embedding_key)
    with connect_database(settings) as conn:
        stats = enrich_catalog_texts(conn, lambda text: create_text_embedding(client, text), limit=limit)
    return stats.as_dict()


def print_stats(title: str, stats: dict[str, int]) -> None:
    print(f"\n{title}")
    for key, value in stats.items():
        print(f"{key}: {value}")


def _main() -> None:
    parser = argparse.ArgumentParser(description="Pipeline futura TrovAI: Awin, pulizia, Gemini, embedding e tag visivi.")
    parser.add_argument("--apply", action="store_true", help="Esegue scritture, download e chiamate IA. Senza questo flag non modifica nulla.")
    parser.add_argument("--replace-catalog", action="store_true", help="Conferma la sostituzione del catalogo Awin corrente con il nuovo campione selezionato.")
    parser.add_argument("--catalog-limit", type=int, default=1000, help="Prodotti Awin da importare; 0 significa tutti (predefinito: 1000).")
    parser.add_argument("--feed-ai-limit", type=int, default=1000, help="Prodotti da revisionare nel feed da Gemini (predefinito: 1000).")
    parser.add_argument("--title-ai-limit", type=int, default=1000, help="Titoli utente da formulare con Gemini (predefinito: 1000).")
    parser.add_argument("--image-limit", type=int, default=None,
                        help="Offerte con immagine da arricchire; 0 significa tutte (predefinito: 10, con --solo-immagini tutte).")
    parser.add_argument("--skip-visual", action="store_true", help="Salta embedding, tag visivi e revisione colore.")
    parser.add_argument("--solo-falliti", action="store_true",
                        help="Rilancia solo i prodotti falliti o da rivedere (foto, caratteristiche, facce, "
                             "occasioni); non tocca il catalogo e non richiede --replace-catalog.")
    parser.add_argument("--solo-immagini", action="store_true",
                        help="Solo vettori e tag visivi delle offerte gia' nel catalogo (es. dopo trovai-sync); "
                             "non tocca il catalogo e non richiede --replace-catalog.")
    args = parser.parse_args()
    if args.image_limit is None:
        args.image_limit = 0 if args.solo_immagini or args.solo_falliti else 10
    if min(args.catalog_limit, args.feed_ai_limit, args.title_ai_limit, args.image_limit) < 0:
        raise SystemExit("I limiti non possono essere negativi.")
    if not args.apply:
        print("ANTEPRIMA: nessun feed verra scaricato e nessun dato verra modificato. Usa --apply per eseguire la pipeline.")
        print("Per un test reale controllato usa ad esempio: --apply --catalog-limit 50 --feed-ai-limit 50 --title-ai-limit 50 --image-limit 10")
        return
    from trovai_pipeline.pipeline_state import RunClock, nothing_to_redo, print_run_summary, set_only_failed

    clock = RunClock()
    settings = database_settings(project_root(), load_secrets())
    set_only_failed(args.solo_falliti)
    if args.solo_falliti and nothing_to_redo(settings):
        print_run_summary(settings, clock)
        return
    if args.solo_immagini or args.solo_falliti:
        print_stats("EMBEDDING GEMINI E TAG VISIVI", enrich_images(apply=True, limit=args.image_limit))
        print_stats("CARATTERISTICHE E STILI", enrich_features(apply=True))
        print_run_summary(settings, clock)
        return
    if not args.replace_catalog:
        raise SystemExit("Operazione protetta: aggiungi --replace-catalog solo se vuoi sostituire il catalogo Awin corrente.")

    catalog_limit = args.catalog_limit or 10_000_000
    print("PIPELINE FUTURA TROVAI")
    catalog_stats = bootstrap_clean_catalog(
        limit=catalog_limit,
        ai_limit=args.feed_ai_limit,
        export_csv=project_root() / "catalogo_curato.csv",
        replace_catalog=True,
    )
    print_stats("1/4 FEED AWIN, PULIZIA E ALBERO POSTGRESQL", dict(catalog_stats))
    print(f"\n2/4 PRE-PULIZIA TITOLI\nupdated: {refresh_display_titles()}")
    title_stats = run_review(apply=True, limit=args.title_ai_limit or catalog_limit)
    print_stats("3/4 TITOLI UTENTE FORMULATI DA GEMINI", title_stats)
    if not args.skip_visual:
        visual_stats = enrich_images(apply=True, limit=args.image_limit)
        print_stats("4/4 EMBEDDING GEMINI E TAG VISIVI", visual_stats)
    # Caratteristiche e stili: regole su testo e foto, Gemini solo per le voci nuove.
    print_stats("CARATTERISTICHE E STILI", enrich_features(apply=True))
    print("\nPIPELINE COMPLETATA")
    print_run_summary(settings, clock)


def main() -> None:
    """Comando con un messaggio semplice (niente righe di errore tecnico) se internet, Gemini o il
    database non rispondono."""
    import sys

    from trovai_pipeline.database import stop_cleanly

    stop_cleanly(_main, "python -m trovai_pipeline.pipeline " + " ".join(sys.argv[1:]))


if __name__ == "__main__":
    main()
