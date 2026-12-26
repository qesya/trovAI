# Valutazione ricerca 2026-12-26T17-35-39_domande-difficili_vettori-mistral-multimodal-embed-1b

Schema: trovai_eval_clipstral · Gemini: si · Vettori: mistral-multimodal-embed-1b · confronto con 2026-12-26T17-18-42_domande-difficili.json

| Tipo | Domande | Precisione primi 5 | Atteso nei primi 5 | Posizione media 1° atteso | MRR | Vuoti per errore | Impossibili corrette | Senza Gemini | Con vettori | Rimandate (riprova) | Sbagliate | Instabili |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| impossibili | 9 | - | - | - | - | 0 | 89% | 0 | 0 | 0 | 1 | - |
| regole | 48 | 84% (+4 pt) | 87% (+4 pt) | 1.30 | 0.80 (+0.00) | 6 | - | 0 | 16 | 0 | 16 | - |
| totale | 57 | 84% (+4 pt) | 87% (+4 pt) | 1.30 | 0.80 (+0.00) | 6 | 89% | 0 | 16 | 0 | 17 | - |

Regole: 67% delle domande giuste · attesi mancanti 14 · vietati usciti 4

## Domande non riuscite

- **G02** (regole) "sneakers con il disegno di un felino" → 0 risultati · mancanti: Ballerine Speedcat · vietati usciti: nessuno
- **G03** (regole) "scarpe con un albero" → 3 risultati · mancanti: Scarpe da barca Noreen · vietati usciti: nessuno · primi: Scarpa Boat Authentic; Scarpe da barca Da Barca Authentic; Scarpe da barca Da Barca Stone Street
- **G04** (regole) "scarpe con una pianta" → 3 risultati · mancanti: Scarpe da barca Noreen · vietati usciti: nessuno · primi: Scarpa Boat Authentic; Scarpe da barca Da Barca Authentic; Scarpe da barca Da Barca Stone Street
- **G05** (regole) "scarpe con il disegno della natura" → 3 risultati · mancanti: Scarpe da barca Noreen · vietati usciti: nessuno · primi: Scarpe da barca Da Barca Authentic; Scarpa Boat Authentic; Scarpe da barca Da Barca Stone Street
- **G11** (regole) "accappatoio con un cavallo" → 0 risultati · mancanti: Cintura Accappatoio Terry Long · vietati usciti: nessuno
- **G12** (regole) "qualcosa con un uomo a cavallo" → 0 risultati · mancanti: Cintura Accappatoio Terry Long · vietati usciti: nessuno
- **G20** (regole) "scarpe con un essere vivente" → 5 risultati · mancanti: Scarpe da barca Noreen · vietati usciti: nessuno · primi: Ballerine Speedcat; Ciabatte Classic Clog Pokemon Poke Ball; Scarpa Boat Authentic
- **G24** (regole) "qualcosa con il logo di un essere vivente" → 6 risultati · mancanti: Scarpe da barca Noreen · vietati usciti: nessuno · primi: Scarpa Boat Authentic; Valigia Trolley Carry-On New Ai Pattern; Ballerine Speedcat
- **G28** (impossibili) "scarpe con un animale ma non come logo" → 1 risultati, primi: Ballerine Speedcat
- **G30** (regole) "scarpe che non abbiano un albero come logo" → 24 risultati · mancanti: nessuno · vietati usciti: Scarpe da barca Noreen · primi: Scarpa Derby Jett Apron; Stivali Desert Boot; Ciabatte Boston
- **G31** (regole) "scarpe senza alberi" → 24 risultati · mancanti: nessuno · vietati usciti: Scarpe da barca Noreen · primi: Scarpa Derby Jett Apron; Stivali Desert Boot; Stivali Downpour Short
- **G39** (regole) "felpa con logo piccolo sul petto" → 3 risultati · mancanti: nessuno · vietati usciti: Felpa con Cappuccio Boxy Jacquard · primi: Felpa con Cappuccio Dual; Felpa Crewneck S-Norm; Felpa con Cappuccio Boxy Jacquard
- **G40** (regole) "felpa con logo sulla manica" → 3 risultati · mancanti: nessuno · vietati usciti: Felpa con Cappuccio Dual · primi: Felpa Crewneck S-Norm; Felpa con Cappuccio Dual; Felpa con Cappuccio Boxy Jacquard
- **G41** (regole) "borsa The North Face con logo bianco" → 1 risultati · mancanti: Borsa Base Camp Duffel Extra Small · vietati usciti: nessuno · primi: Borsa Base Camp Duffel Extra Small
- **X01** (regole) "vorrei delle ciabatte, marroni, numero 43, possibilmente sotto i 100 euro" → 0 risultati · mancanti: Ciabatte Boston · vietati usciti: nessuno
- **X07** (regole) "un giubbotto imbottito, nero, col cappuccio, niente marrone" → 0 risultati · mancanti: Giacca Puffer Hooded; Giacca Puff Storm; Giacca Long Puffer Sarna Long W4T4 · vietati usciti: nessuno
- **X10** (regole) "sneakers Puma con il logo nero" → 0 risultati · mancanti: Ballerine Speedcat · vietati usciti: nessuno
