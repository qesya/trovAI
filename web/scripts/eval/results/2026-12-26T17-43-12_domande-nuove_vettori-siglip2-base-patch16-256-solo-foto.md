# Valutazione ricerca 2026-12-26T17-43-12_domande-nuove_vettori-siglip2-base-patch16-256-solo-foto

Schema: trovai_eval_siglip2 · Gemini: si · Vettori: siglip2-base-patch16-256 (solo foto) · confronto con 2026-12-26T17-11-05_domande-nuove.json

| Tipo | Domande | Precisione primi 5 | Atteso nei primi 5 | Posizione media 1° atteso | MRR | Vuoti per errore | Impossibili corrette | Senza Gemini | Con vettori | Rimandate (riprova) | Sbagliate | Instabili |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| descrittive | 8 | 48% (+7 pt) | 75% (+13 pt) | 1.17 | 0.69 (+0.23) | 2 | - | 0 | 6 | 0 | 2 (-1.00) | - |
| impossibili | 10 | - | - | - | - | 0 | 60% | 0 | 3 | 0 | 4 | - |
| regole | 12 | 41% | 50% | 1.17 | 0.46 | 6 | - | 0 | 3 | 0 | 8 | - |
| totale | 30 | 44% (+3 pt) | 60% (+5 pt) | 1.17 | 0.55 (+0.09) | 8 | 60% | 0 | 12 | 0 | 14 (-1.00) | - |

Regole: 33% delle domande giuste · attesi mancanti 8 · vietati usciti 0

## Domande non riuscite

- **S02** (descrittive) "vestiti per la palestra" → 0 risultati
- **S07** (descrittive) "una giacca per la neve" → 0 risultati
- **S10** (regole) "maglioni da mettere in ufficio" → 2 risultati · mancanti: Maglione Knit Sarick Turtleneck · vietati usciti: nessuno · primi: Maglione Crewneck; Maglione Crewneck
- **K01** (regole) "camicia con un ricamo sul petto" → 0 risultati · mancanti: Camicia Overshirt Boxy Fit · vietati usciti: nessuno
- **K02** (regole) "maglietta con un cuore bianco" → 0 risultati · mancanti: T-shirt Cor · vietati usciti: nessuno
- **K04** (regole) "jeans con un dettaglio a righe rosse sulla tasca" → 0 risultati · mancanti: Jeans James · vietati usciti: nessuno
- **K05** (regole) "scarpe da barca con il logo impresso sul lato" → 2 risultati · mancanti: Scarpe da barca Noreen · vietati usciti: nessuno · primi: Scarpe da barca Da Barca Authentic; Scarpe da barca Da Barca Stone Street
- **K07** (regole) "accappatoio con il logo ricamato marrone" → 0 risultati · mancanti: Cintura Accappatoio Terry Long · vietati usciti: nessuno
- **K08** (regole) "ciabatte con un personaggio dei cartoni" → 0 risultati · mancanti: Ciabatte Classic Clog Pokemon Poke Ball · vietati usciti: nessuno
- **K09** (regole) "zaino con tante scritte bianche sul davanti" → 0 risultati · mancanti: Zaino Boujee Bag 2 · vietati usciti: nessuno
- **Z06** (impossibili) "scarpe da barca con il logo sulla punta" → 3 risultati, primi: Scarpe da barca Da Barca Authentic; Scarpe da barca Noreen; Scarpe da barca Da Barca Stone Street
- **Z07** (impossibili) "felpa con un logo sulla schiena" → 3 risultati, primi: Felpa Crewneck S-Norm; Felpa con Cappuccio Dual; Felpa con Cappuccio Boxy Jacquard
- **Z09** (impossibili) "smoking per un matrimonio" → 1 risultati, primi: Abito Monopetto Relax Fit
- **Z10** (impossibili) "vestito lungo da sera" → 18 risultati, primi: Maglione Crewneck; Pantaloni Brooks; Polo con Bottoni
