# TrovAI — Prompt per la ricerca vettoriale, i "prodotti simili" e Lens

Prompt da mandare all'IA che lavora sul codice, **uno alla volta e in quest'ordine**.
Ogni fase usa il lavoro della fase precedente: passa alla successiva solo quando
i criteri di accettazione della fase sono rispettati.

| # | Fase | Priorità | Dipende da |
|---|------|----------|------------|
| 0 | Verifica della pipeline visiva (già scritta) | Bloccante | — |
| 1 | Set di domande di prova e misura di partenza | Bloccante | 0 |
| 2 | Tipo di domanda nell'estrazione dei filtri | Alta | 1 |
| 3 | Ricerca ibrida: filtri SQL + ordinamento vettoriale | Alta (cuore) | 2 |
| 4 | Soglia "non c'è" e taratura dei pesi | Alta | 3 |
| 5 | "Prodotti simili" nella scheda prodotto | Media | 3 |
| 6 | "Come questo ma…": cosa tenere e cosa cambiare | Media | 3, 5 |
| 7 | Lens: ricerca con una foto | Media | 3, 4, 6 |
| 8 | Controllo finale e pulizia | Chiusura | tutte |

**Situazione del codice (controllata il 27/10/2026).** La pipeline ha già quasi tutto
il passo 1 del piano: `pipeline/trovai_pipeline/visual_enrichment.py` attiva pgvector,
salva un vettore `vector(1536)` per immagine (deduplica con SHA-256) in
`catalog_image_ai_assets` con indice HNSW, salva il modello accanto al vettore,
estrae tag visivi strutturati (fantasia, colori della fantasia, dettagli con tipo,
colore e posizione, forma, stile) e completa i campi vuoti. La vista
`catalog_search_enriched` unisce catalogo e dati visivi. **Il sito invece non usa
ancora i vettori:** `web/src/lib/server/catalog.ts` legge da `catalog_search` e
`ranking.ts` ordina solo per parole e attributi. Per questo il prompt 0 controlla
e non ricostruisce.

---

## Blocco di contesto da incollare all'inizio di ogni nuova chat

```
Contesto del progetto TrovAI (comparatore prezzi di abbigliamento con IA):
- Monorepo: pipeline Python in pipeline/trovai_pipeline, sito Next.js in web/ (API in web/src/lib/server).
- Database PostgreSQL su Supabase con pgvector. La pipeline salva un vettore per immagine
  (gemini-embedding-2, 1536 dimensioni, multimodale: testo e immagini nello stesso spazio) in
  catalog_image_ai_assets.embedding con indice HNSW (vector_cosine_ops), più i tag visivi
  strutturati in visual_tags_json. La vista catalog_search_enriched unisce catalogo e dati visivi.
- Il sito oggi: Gemini estrae i filtri dalla domanda (web/src/lib/server/gemini.ts, extractFilters),
  catalog.ts interroga catalog_search con filtri SQL, ranking.ts ordina con un punteggio
  spiegabile per parole e attributi, search.ts (runSearch/queryAndRank) gestisce i casi di riserva.
Regole fisse:
- I filtri SQL decidono COSA può comparire (prezzo, taglia, genere, marca, categoria,
  disponibilità, esclusioni come "non nero"). Non si allentano mai per colpa dei vettori.
- I vettori decidono solo IN CHE ORDINE compaiono i prodotti che hanno passato i filtri.
- Vettori di modelli o dimensioni diversi non si confrontano: filtra sempre su embedding_model
  e embedding_dimensions uguali a quelli della domanda.
- Non rompere il fallback a parole chiave quando Gemini non è configurato.
- Messaggi all'utente in italiano, semplici. Aggiungi test per ogni modifica e fai girare
  lint, typecheck e i test esistenti prima di dire che hai finito.
- Prima di scrivere codice, leggi i file che tocchi e dimmi in breve cosa cambierai.
```

---

## Prompt 0 — Verifica della pipeline visiva

> **Perché adesso:** tutte le fasi successive leggono i vettori e i tag visivi. Se mancano
> o sono incompleti, ogni misura dopo è falsata.

```
Obiettivo: verificare che l'arricchimento visivo della pipeline sia completo e corretto,
senza riscriverlo.

1. Leggi pipeline/trovai_pipeline/visual_enrichment.py, image_embeddings.py, pipeline.py
   e pipeline/README.md.
2. Controlla e riportami, con query SQL sul database:
   - quante offerte disponibili con immagine hanno un vettore (via offer_visual_enrichments)
     e quante no, divise per negozio;
   - che la colonna embedding sia vector(1536), che l'indice HNSW esista e venga usato
     (EXPLAIN su una query ORDER BY embedding <=> ... LIMIT 20);
   - che non restino vettori solo in embedding_json;
   - che embedding_model ed embedding_dimensions siano valorizzati su ogni riga;
   - quanti asset hanno visual_tags_json con fantasia, colori_fantasia, dettagli (tipo,
     colore, posizione) e forma compilati.
3. Verifica che una seconda esecuzione della pipeline non richiami Gemini per immagini già
   analizzate (deduplica per SHA-256 e versione dei tag).
4. Se trovi buchi, correggili nel modo più piccolo possibile e aggiungi un test. Se tutto
   è a posto, non cambiare codice.
5. Verifica che il vecchio test a 10 immagini (product_image_embeddings, product_visual_tags,
   visual_tags.py) non sia più usato dalla pipeline principale; se non serve più, proponimi
   come rimuoverlo, ma non cancellarlo senza il mio ok.

Criteri di accettazione: un breve rapporto con i numeri, nessuna offerta disponibile senza
vettore (salvo immagini non scaricabili, elencate a parte), indice HNSW usato.
```

---

## Prompt 1 — Set di domande di prova e misura di partenza

> **Perché adesso:** senza una misura di partenza non sai se la ricerca ibrida migliora
> davvero o se peggiora le ricerche che oggi funzionano.

```
Obiettivo: creare un set di domande di prova ripetibile e misurare la ricerca attuale
PRIMA di introdurre i vettori.

1. Crea web/scripts/eval/queries.json (o un percorso simile coerente con il progetto) con
   almeno 40 domande divise in quattro tipi, ciascuna con i prodotti attesi (id o sku) o la
   risposta attesa "nessun risultato":
   - esatte: nomi e codici precisi ("Kinvara 1", "Levi's 578", "Air Jordan 1 Low", un EAN);
   - attributi: "felpe nere taglia M sotto 100 €", "cosa avete di Timberland";
   - descrittive e sinonimi: "piumino", "pantofole", "dolcevita", "qualcosa di elegante per
     un matrimonio", "outfit da montagna", "giacca calda ma leggera", "giacca imbottita
     marrone con cappuccio";
   - impossibili: prodotti che nel catalogo non esistono (per esempio un costume da bagno,
     se non c'è), per cui la risposta giusta è "non ho trovato niente di simile".
   Usa i prodotti reali presenti nel database per scegliere gli attesi. Se esiste già un set
   di domande di prova nel progetto, parti da quello.
2. Scrivi uno script che esegue runSearch su ogni domanda e calcola: precisione nei primi 5,
   posizione del primo prodotto atteso, e per le impossibili se l'app dice "non c'è".
   Il risultato va salvato in un file con data, così si possono confrontare le versioni.
3. Esegui lo script sulla versione attuale e dammi la tabella dei risultati per tipo.

Criteri di accettazione: script ripetibile con un solo comando, risultati di partenza salvati.
```

---

## Prompt 2 — Tipo di domanda nell'estrazione dei filtri

> **Perché adesso:** il peso dei vettori dipende dal tipo di domanda. Serve prima che
> Gemini lo indichi.

```
Obiettivo: far restituire a extractFilters (web/src/lib/server/gemini.ts) anche il tipo
di domanda e una descrizione pulita del prodotto cercato.

1. Aggiungi allo schema della risposta:
   - query_type: uno tra "esatta", "attributi", "descrittiva", "visiva";
     * esatta: nome di modello o codice preciso (EAN, "Levi's 578");
     * attributi: solo vincoli come colore, taglia, prezzo, marca, negozio;
     * descrittiva: stile, occasione, tipo di capo o sinonimi ("piumino", "per un matrimonio");
     * visiva: c'è una foto o un riferimento a un prodotto ("come questo", "uguale ma...").
   - semantic_query: una frase breve in italiano che descrive il prodotto cercato SENZA
     prezzo, taglia, negozio e SENZA negazioni (per "piumino non nero sotto 150 €" →
     "piumino imbottito"). Servirà a calcolare il vettore della domanda.
   - Vale anche dentro sub_queries.
2. Aggiorna il prompt con esempi per ogni tipo e il tipo Filters in web/src/lib/types.ts.
3. Fallback senza Gemini: query_type "attributi" e semantic_query uguale alla domanda.
4. Test: almeno due esempi per tipo, compresi casi con negazione.

Non cambiare ancora il ranking: in questa fase i nuovi campi vengono solo prodotti e loggati.
Criteri di accettazione: il set di domande del prompt 1 viene classificato correttamente
in almeno il 90% dei casi (riportami gli errori).
```

---

## Prompt 3 — Ricerca ibrida: filtri SQL + ordinamento vettoriale

> **Perché adesso:** è il cuore del piano. Risolve sinonimi, domande di stile e alternative.

```
Obiettivo: ordinare i risultati anche per somiglianza vettoriale, lasciando ai filtri SQL
la decisione su cosa può comparire.

1. Vettore della domanda: lato server calcola l'embedding di semantic_query con
   gemini-embedding-2 a 1536 dimensioni (stesso modello e stesse dimensioni della pipeline;
   controlla nella documentazione se servono impostazioni diverse per testi di ricerca e se
   va normalizzato come quelli delle immagini). Metti una cache in memoria per domande
   ripetute e un timeout: se il vettore non arriva, la ricerca continua senza, come oggi.
2. Query: in catalog.ts interroga catalog_search_enriched invece di catalog_search, con gli
   stessi filtri WHERE di oggi. Calcola nel SQL la somiglianza (1 - (embedding <=> $vettore))
   filtrando su embedding_model ed embedding_dimensions uguali.
   IMPORTANTE: oggi il LIMIT viene applicato prima del ranking. Con i vettori l'ordinamento
   per somiglianza deve avvenire nel SQL prima del LIMIT, altrimenti si tagliano a caso i
   prodotti migliori. Prendi un numero di candidati più alto (per esempio 200) e poi applica
   il ranking finale.
   I prodotti senza vettore restano nei risultati con somiglianza 0, non vengono esclusi.
3. Punteggio finale in ranking.ts:
   punteggio = punteggio attuale (parole + attributi) + peso × somiglianza × scala
   con peso in base a query_type:
     esatta → quasi zero (0–0.1), attributi → basso (circa 0.2, rompe i pareggi),
     descrittiva → alto (circa 0.7), visiva → principale (circa 1.0).
   Metti i pesi in un unico oggetto di configurazione facile da cambiare. Con sort_by esplicito
   ("il più economico") comanda l'ordinamento richiesto.
   Aggiungi una ragione leggibile tra le reasons (per esempio "molto simile alla richiesta").
4. In search.ts: per le domande descrittive il vettore sostituisce il giro di riserva con
   similar_terms. Non cancellare subito il vecchio codice: mettilo dietro un'opzione e
   decideremo dopo la misura.
5. Esegui lo script del prompt 1 e confronta con la misura di partenza, per tipo di domanda.

Criteri di accettazione: le domande descrittive migliorano chiaramente; esatte e attributi
non peggiorano; tempo di risposta aggiuntivo misurato e riportato.
```

---

## Prompt 4 — Soglia "non c'è" e taratura dei pesi

> **Perché adesso:** i vettori trovano sempre qualcosa di "vicino". Senza soglia l'app
> propone prodotti che non c'entrano.

```
Obiettivo: decidere quando dire "non ho trovato niente di simile" e tarare i pesi.

1. Con il set di domande, registra la somiglianza del miglior risultato per le domande che
   hanno risposte giuste e per quelle impossibili. Mostrami le due distribuzioni.
2. Proponi una soglia minima di somiglianza che separi i due gruppi, applicata solo quando
   il vettore conta davvero (descrittiva e visiva). Sotto soglia:
   - se ci sono prodotti che rispettano i filtri ma sono poco simili, l'app lo dice
     ("Non ho trovato niente di molto simile, ecco i più vicini") come fa oggi con missingType;
   - se la domanda è chiaramente fuori catalogo, risponde che non ha trovato niente.
   La soglia va in configurazione, non scritta nel codice.
3. Prova 2–3 combinazioni di pesi per tipo di domanda e scegli quella con il risultato
   migliore sul set di prova. Riportami la tabella.
4. Aggiorna responseMessage con i nuovi casi, in italiano semplice.

Criteri di accettazione: le domande impossibili ricevono "non c'è" senza far perdere
risultati giusti alle altre; pesi e soglia documentati in un commento con la data della misura.
```

---

## Prompt 5 — "Prodotti simili" nella scheda prodotto

> **Perché adesso:** è facile e fa vedere subito, a occhio, se i vettori funzionano.

```
Obiettivo: mostrare "Altri come questo" per ogni prodotto.

1. Nuova API (per esempio web/src/app/api/similar/route.ts) che, dato l'id di un'offerta,
   prende il vettore della sua immagine e restituisce i prodotti più vicini con l'indice HNSW.
2. Regole:
   - escludi lo stesso prodotto e le altre offerte con la stessa immagine (stesso asset):
     sono lo stesso articolo in un altro negozio, non un'alternativa;
   - mostra solo prodotti disponibili;
   - mantieni per default lo stesso genere e la stessa sottocategoria (sono vincoli SQL);
   - nessun risultato sotto la soglia del prompt 4;
   - massimo 8–12 risultati, in cache.
3. Frontend: una sezione in ProductCard (o dove si apre il dettaglio) con caricamento lento,
   che non rallenta la lista dei risultati. Se non ci sono simili, la sezione non compare.
4. Dammi 5 esempi reali (prodotto di partenza → primi 5 simili) da controllare a occhio.

Criteri di accettazione: nessun duplicato dello stesso articolo, tempi di risposta bassi,
test sulla logica di esclusione.
```

---

## Prompt 6 — "Come questo ma…": cosa tenere e cosa cambiare

> **Perché adesso:** è il motore che servirà anche a Lens. Partire dal prodotto scelto
> dall'utente è più semplice che partire da una foto caricata.

```
Obiettivo: gestire richieste come "come questa ma con la zip", "questa ma non nera",
"uguale ma con le righe bianche", riferite a un prodotto già mostrato.

1. Riconoscimento: quando la domanda si riferisce a un prodotto scelto (query_type "visiva"),
   il frontend passa l'id del prodotto. Gemini riceve l'immagine del prodotto, i suoi tag
   visivi e la frase, e restituisce in JSON:
   - da_tenere: tipo di capo, forma, colore di base, fantasia...;
   - da_cambiare: lista di modifiche strutturate (attributo, valore vecchio, valore nuovo,
     oppure esclusione: per esempio {attributo: "colore_fantasia", da: "verde", a: "bianco"}
     o {dettaglio: "stella", colore_escluso: "nero"});
   - descrizione_cercata: per esempio "maglia blu girocollo a righe orizzontali bianche".
2. Candidati con tre segnali insieme:
   - filtri SQL per i vincoli rigidi (sottocategoria, taglia, prezzo, genere);
   - vettore della descrizione_cercata (spinge verso la modifica);
   - vettore dell'immagine di partenza (tiene stile, forma, spessore delle righe).
   Combina le due somiglianze con pesi in configurazione (partenza circa 50/50) e misura.
3. Controllo del dettaglio cambiato:
   - se i tag visivi del candidato sono compilati, è un filtro su visual_tags_json
     (fantasia, colori_fantasia, dettagli con colore): "stella non nera" esclude con
     certezza le stelle nere. I vettori non capiscono le negazioni: le negazioni si
     gestiscono SOLO qui;
   - se i tag mancano, Gemini guarda le foto dei primi 10–20 candidati e risponde a UNA
     domanda sola sì/no (per esempio "le righe sono bianche?"); chi non rispetta viene scartato.
     Limita le chiamate e mettile in cache per (immagine, domanda).
4. Se nessun prodotto rispetta la modifica, l'app lo dice e mostra i più vicini.
5. Aggiungi al set di prova almeno 10 casi "come questo ma..." e misura.

Criteri di accettazione: nei primi risultati non compaiono prodotti che violano la modifica
richiesta; costo e tempo del controllo con Gemini riportati.
```

---

## Prompt 7 — Lens: ricerca con una foto

> **Perché adesso:** usa lo stesso indice e lo stesso motore "tieni/cambia" del prompt 6.
> Cambia solo da dove arriva l'immagine.

```
Obiettivo: l'utente carica una foto (eventualmente con una frase) e trova i prodotti più simili.

1. Caricamento: pulsante foto nella chat (ShoppingChat.tsx), anche da fotocamera su mobile.
   Lato server accetta solo JPEG, PNG, WebP, con dimensione massima e ridimensionamento;
   non salvare la foto dell'utente: usala in memoria e scartala dopo la ricerca. Aggiorna la
   pagina privacy se cambia qualcosa nel trattamento dei dati. Limita le richieste per utente
   (security.ts).
2. In parallelo:
   - vettore della foto con gemini-embedding-2 (stesso modello e dimensioni dell'indice);
   - Gemini guarda la foto ed estrae tipo di capo, sottocategoria e colore, con la stessa
     palette e le stesse sottocategorie della pipeline.
3. Senza frase: filtri SQL minimi (sottocategoria se la confidenza è alta, disponibilità),
   ordinamento per somiglianza con la foto, soglia del prompt 4.
   Con frase ("uguale ma sotto i 100 €", "in taglia 42", "con le righe bianche"): i vincoli
   rigidi vanno all'SQL e le modifiche al motore del prompt 6, usando la foto dell'utente
   come immagine di partenza.
4. Se la foto mostra un oggetto che nel catalogo non c'è (o non è abbigliamento), l'app
   lo dice invece di proporre prodotti a caso.
5. Prova con almeno 15 foto reali (foto di prodotti del catalogo, foto scattate dal telefono,
   foto di oggetti assenti) e riportami i risultati.

Criteri di accettazione: con una foto di un prodotto del catalogo, quel prodotto o uno quasi
identico compare nei primi 3; foto fuori catalogo → messaggio "non c'è".
```

---

## Prompt 8 — Controllo finale e pulizia

```
Obiettivo: chiudere il lavoro in modo pulito.

1. Esegui tutto il set di prova e confronta con la misura di partenza del prompt 1:
   tabella per tipo di domanda, prima e dopo.
2. Togli il codice di riserva diventato inutile (per esempio il giro con similar_terms),
   solo se la misura conferma che i vettori fanno meglio.
3. Aggiorna pipeline/README.md, web/README.md e docs/ con: come funziona la ricerca ibrida,
   dove stanno pesi e soglia, come ricalcolare tutti i vettori se si cambia modello.
4. Controlla costi e tempi: chiamate Gemini per ricerca (embedding della domanda, controllo
   dei dettagli, Lens) e tempo medio di risposta.
5. Lint, typecheck, test della pipeline e del sito, build di produzione.

Criteri di accettazione: tutti i controlli verdi e un breve rapporto finale.
```

---

## Promemoria per te

- Con circa 100 prodotti la differenza si vede poco: il set di prova conta più dell'impressione
  a occhio. Diventa decisiva con migliaia di prodotti da più negozi.
- Se un giorno cambi modello di embedding, tutti i vettori vanno ricalcolati: la pipeline
  salva già il modello accanto al vettore, quindi basta rilanciarla con il nuovo modello.
- Dopo ogni prompt chiedi all'IA il diff e la tabella del set di prova prima di passare al
  successivo.
