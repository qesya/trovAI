# TrovAI: stato dei lavori e prossimi passi

Aggiornato al 26/12/2026. Il piano completo, con tutte le decisioni e i passi, è in [piano-tag-visivi.md](piano-tag-visivi.md).

## In breve

- La ricerca funziona ancora con Gemini, che resta solo per sviluppo e test: TrovAI è aperto anche ai minorenni, quindi
  in produzione non si usano servizi Google (decisione del 4/12/2026).
- Per i vettori il sostituto c'è: **SigLIP 2, confrontato solo con le foto**. Va ricontrollato su un catalogo più grande.
- Manca ancora un sostituto per la chiamata che trasforma la domanda in filtri. È il prossimo passo.

## Cosa è stato fatto

| Passo | Cosa | Stato |
| --- | --- | --- |
| Fase 0 | Client unico per l'IA, tempi massimi, ricerca a parole chiave quando l'IA non risponde | Fatto |
| 1.2-1.5 | Vocabolari, 202 soggetti delle grafiche, colori ad albero, 30 domande nuove per la valutazione | Fatto |
| 1.6 | Confronto dei modelli di vettori | Fatto il 26/12, risultati sotto |
| 2.2-2.3c | Scelta dei prodotti complessi, colori secondari, dettagli, schede delle grafiche, fantasie dei tessuti | Fatto e provato sul catalogo |
| 2.4 | Occasioni a tre livelli e calore da 1 a 5 (`occasion_levels.py`) | Codice scritto, **da provare sul catalogo** |

### Confronto dei vettori (1.6)

100 prodotti, 192 domande, stessi filtri per tutti. Precisione nei primi 5 risultati:

| Domande | Gemini | Clipstral | SigLIP 2 | SigLIP 2 solo foto | Senza vettori |
| --- | --- | --- | --- | --- | --- |
| Base (105) | 95% | 96% | 95% | 95% | 96% |
| Difficili (57) | 80% | 84% | 84% | 78% | 82% |
| Nuove (30) | 41% | 38% | 41% | 44% | 42% |

- Con i filtri attivi i modelli sono quasi alla pari: su 100 prodotti i vettori contano poco, quindi questi numeri non
  bastano per una scelta definitiva.
- Senza filtri, sulle foto, i modelli open-source fanno meglio (Clipstral 85%, SigLIP 2 82%, Gemini 77%). Sui testi dei
  prodotti fanno peggio (25%, 52%, 75%): per questo la domanda si confronta solo con le foto.
- SigLIP 2 calcola il catalogo di prova in circa 5 minuti su un PC, Clipstral in circa 19.

Codice aggiunto per il confronto:

- `IA_VETTORI_CONFRONTO=foto` nel sito: confronta la domanda solo con le foto. Spento se non si imposta.
- `npm run eval -- --memoria <file>`: riusa le stesse risposte sui filtri, così cambia solo il modello di vettori.
- `npm run eval -- --confronta <file>`: sceglie il risultato con cui confrontare.
- Corretti due errori: il calcolo dei vettori in `vector_compare.py` e il blocco della valutazione sulle domande senza
  prodotti attesi.

## Prossimi passi

1. **Sostituire Gemini nell'estrazione dei filtri.** Il codice non è ancora scritto.
   - Aggiungere al sito un fornitore per singolo punto (`IA_FORNITORE_FILTRI`), come già fa la pipeline.
   - Primo candidato: Claude Haiku 5.5. Il nostro schema ha circa 60 campi facoltativi e supera i limiti del suo JSON
     garantito (24 campi facoltativi, 16 che accettano null). Quindi si chiede il JSON nelle istruzioni e lo controlla il
     sito, che lo fa già e chiede una correzione se serve.
   - Lanciare le 192 domande e confrontare precisione, tempi e costo con Gemini. Serve una chiave API a pagamento in
     `web/.env.local`; la spesa stimata per il confronto è sotto 1 dollaro.
2. **Verificare le regole per i minorenni** del fornitore scelto. Anthropic chiede di dire agli utenti che parlano con
   un'IA e di rispettare le leggi sui minori e sulla privacy, e raccomanda altre protezioni
   ([linee guida](https://support.claude.com/en/articles/9307344-responsible-use-of-anthropic-s-models-guidelines-for-organizations-serving-minors)).
3. **Provare la 2.4 sul catalogo** di valutazione e controllare la pagina che produce:
   `python -m trovai_pipeline.occasion_levels --schema trovai_eval --leggi --pagina occasioni-calore.html`
4. **Completare la Fase 2** (passi 2.5-2.8): estetiche nuove, versione del prompt su ogni riga, impronta delle foto,
   fornitori ammessi per leggere le foto. Il set oro (2.1) è in sospeso.
5. **Ripetere il confronto dei vettori con più prodotti**, prima di ricalcolare tutto il catalogo nella Fase 3.
6. **Fasi 3-6**: analisi profonda delle grafiche, nuovi filtri nel sito, domande di recupero, armadio virtuale.

## Provare SigLIP 2 sul proprio PC

Dalla cartella principale, con il `.venv` attivo:

```
pip install -e ".\pipeline[vettori-locali]"
python -m trovai_pipeline.vector_compare copia --da trovai_eval --a trovai_eval_siglip2
python -m trovai_pipeline.vector_compare calcola --schema trovai_eval_siglip2 --modello siglip2
python -m trovai_pipeline.vector_compare servi --modello siglip2
```

Le impostazioni del sito sono spiegate in `web/.env.example` (voci `VETTORI`).

## Controlli (26/12/2026)

- Pipeline: 612 test passati, 215 saltati; `ruff` senza errori.
- Sito: 237 test passati, 78 saltati; tipi e lint senza errori.
- I test saltati richiedono un PostgreSQL di prova. **Non lanciarli mai sul database Supabase vero**: cancellano gli
  schemi `public` e `trovai_eval`.
