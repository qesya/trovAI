# TrovAI – pipeline feed Awin

Importa i feed affiliati Awin, normalizza i prodotti moda, usa Gemini per
attributi e titoli, crea embedding e tag visivi delle immagini e salva tutto in
PostgreSQL (prodotto → colore → taglia → offerta del negozio).

## Struttura

```
trovai_pipeline/
├── config.py            # chiavi da variabili d'ambiente o .env
├── gemini.py            # ritmo richieste e ritentativi (unico per tutto il progetto)
├── database.py          # connessione PostgreSQL / SQLite
├── feed_cleaner.py      # regole di pulizia + revisione Gemini dei campi
├── normalized_catalog.py# albero prodotto/colore/variante/offerta
├── awin_sync.py         # download feed, import iniziale e sincronizzazione
├── title_review.py      # titoli utente formulati da Gemini
├── image_embeddings.py  # download immagini e vettore Gemini Embedding 2
├── visual_enrichment.py # vettori pgvector, tag visivi, campi vuoti completati dalla foto
├── schema.py            # tabella prodotti (creata dalla pipeline su un database vuoto)
├── pipeline.py          # pipeline completa in 4 fasi (o --solo-immagini)
└── test_environment.py  # ambiente di prova (20 prodotti) con vettori e tag visivi
tests/                   # pytest (unit + integrazione PostgreSQL)
```

## Installazione

Dalla radice del repository (macOS / Linux):

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e "pipeline[dev]"
pre-commit install          # blocca i commit che contengono chiavi o password
```

Su Windows: `python -m venv .venv` e `.\.venv\Scripts\Activate.ps1`.

## Configurazione

Due modi, anche combinati (le variabili d'ambiente vincono):

1. **In locale:** copia `.env.example` (radice del repository) in `.env` e compilalo.
2. **In CI o su un server:** imposta le stesse variabili nell'ambiente
   (su GitHub: *Settings → Secrets and variables → Actions*).

Per il database basta `DATABASE_URL`: su Supabase usa il **Session pooler**
(porta 5432), necessario per mantenere il lock di sessione tra i commit. Non usare
il Transaction pooler nella pipeline. Per gli host remoti si attiva
`sslmode=require` se l'URL non dice altro. In alternativa valgono le cinque
variabili `POSTGRES_*`. `.env` e' escluso da Git.

La configurazione TOML storica non viene piu' letta: trasferisci i valori nel
file `.env` o nelle variabili d'ambiente prima di aggiornare l'installazione.

## Comandi

Lanciali dalla radice del repository, dove si trova `.env` (oppure imposta `TROVAI_HOME`).

```bash
# Anteprima: non scarica e non scrive nulla
trovai-pipeline

# Test controllato: 50 prodotti, 10 immagini
trovai-pipeline --apply --replace-catalog --catalog-limit 50 --feed-ai-limit 50 --title-ai-limit 50 --image-limit 10

# Aggiornamento incrementale: l'IA vede solo prodotti nuovi o con contenuti cambiati
trovai-sync --apply --ai-limit 500
# Poi vettori e tag visivi delle offerte nuove (le foto gia' analizzate non costano nulla)
trovai-pipeline --apply --solo-immagini
# Rimette in coda le elaborazioni IA fallite piu' volte
trovai-sync --apply --retry-ai-failures
```

### Ambiente di prova con vettori e tag visivi

Solo su un database di prova: nel catalogo restano i soli prodotti scelti.

```bash
python -m trovai_pipeline.test_environment --apply --replace-catalog --limit 20
```

1. normalizza 20 prodotti bilanciati tra i negozi (regole + Gemini);
2. per ogni immagine crea il vettore con Gemini Embedding 2 (colonna `embedding`,
   tipo pgvector `vector(1536)` con indice HNSW, tabella `catalog_image_ai_assets`)
   e i tag visivi strutturati (colori, fantasia, materiale apparente, finiture,
   dettagli con colore e posizione, forma, scritte, stile, descrizione);
3. completa con la foto solo i campi vuoti: colore (confidenza >= 80), materiale
   (confidenza "alta"), sottocategoria (confidenza >= 85). Genere, eta', taglia,
   marca e prezzo non si deducono mai da una foto. La provenienza e' in
   `offer_visual_enrichments.filled_fields`;
4. stampa un riepilogo prodotto per prodotto.

Ogni foto si analizza una volta sola (impronta SHA-256): rilanciare non costa
nuove chiamate. La vista `catalog_search_enriched` unisce catalogo e dati visivi.
Chiavi: `GEMINI_API_KEY`, oppure `GEMINI_EMBEDDING_API_KEY` e `GEMINI_VISION_API_KEY`.
Facoltativa: `GEMINI_FALLBACK_API_KEY`, chiave di riserva usata subito quando la principale
e' al limite (429) o Gemini e' occupato (500/503). Meglio se di un altro progetto Google
(la quota e' per progetto) o a pagamento (precedenza quando Gemini e' occupato).

Come funziona l'aggiornamento incrementale (identita', classificazione, feed
parziali, stato IA, metriche): [`docs/catalogo-incrementale.md`](../docs/catalogo-incrementale.md).

Equivalenti senza installazione: `python -m trovai_pipeline.pipeline ...`,
`python -m trovai_pipeline.awin_sync ...`.

## Test

```bash
cd pipeline && pytest -q
```

I test di integrazione girano solo se indichi un database **usa-e-getta**
(lo schema `public` viene cancellato e ricreato):

```bash
TROVAI_TEST_DATABASE_URL="postgresql://postgres:password@localhost:5432/trovai_test" pytest -q
```

Su GitHub la CI (`.github/workflows/ci.yml`) li esegue a ogni push con un
PostgreSQL dedicato, insieme a `ruff` e alla ricerca di chiavi con gitleaks.

## Modifiche della fase 0 (2026-10-04)

- Codice riorganizzato nel pacchetto `trovai_pipeline`, installabile con comandi `trovai-*`.
- La pipeline crea da sola la tabella `prodotti` (prima la creava l'app
  storica): un database vuoto viene inizializzato completamente. Su un
  database esistente aggiunge solo le colonne mancanti.
- Schema `prodotti` allineato a quello originale dell'app (`awin_db.py`):
  stesse colonne e, su un database nuovo, stessi vincoli.
- Il sito e' in `web/` (Next.js) e legge la vista `catalog_search`. La pipeline
  usa `.env` e variabili d'ambiente; il vecchio formato TOML e' stato rimosso.
- Chiavi lette anche da variabili d'ambiente (necessario per CI e server).
- Gestione quota Gemini unificata in `gemini.py`; l'import iniziale ora rispetta
  il ritmo del Free Tier e ritenta i 429.
- Gli errori Gemini nella revisione del feed non vengono piu' nascosti: sono
  ritentati (quota) o contati in `ai_failed`.
- Bug corretti nelle regole: "taglia unica" → "taglia taglia unicaca"; taglie
  "S, M, L" lette come una sola; "38,5" → "38 5"; "taglia unica" e frammenti
  "in e" lasciati nel titolo; blazer non classificato; colori femminili/plurali
  ("nera", "bianche") non riconosciuti; una categoria non valida di Gemini
  cancellava quella corretta.
- `NORMALIZATION_VERSION` portata a `2026-10-04`: al prossimo import i prodotti
  vengono rianalizzati con le nuove regole (consuma quota Gemini).
