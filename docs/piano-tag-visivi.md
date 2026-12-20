# TrovAI — Prompt strutturati e tabella di marcia per tag visivi, stili, occasioni e ricerca

17 dicembre 2026 · Fonte: documento "TrovAI — Prompt strutturati e tabella di marcia" (https://claude.ai/artifact/XutdRqUZ5muU74yFJUepQs)

## Premessa: cosa teniamo della chat e cosa cambia

Le idee della chat sono buone e si tengono quasi tutte: estrazione a due livelli, schema annidato per i soggetti delle grafiche, tassonomia gerarchica, doppio vettore, traduttore della domanda, domande di recupero senza IA. Due punti però vanno corretti per rispettare le regole già decise per TrovAI.

**1. Google non si può usare nel servizio rivolto agli utenti.** Il 4/12/2026 abbiamo deciso che TrovAI sarà aperto anche ai minorenni. I termini di Gemini API e di Vertex AI vietano le app usate da under 18 (vedi `claude/confronto-fornitori-ia-produzione.md`). La chat costruisce tutto su Gemini (triage, query parser, embedding): in produzione quei ruoli vanno coperti da altri fornitori o da modelli nostri. Per questo i prompt qui sotto parlano di **ruoli**, non di marche:

| Ruolo | Cosa fa | Oggi (sviluppo e test) | In produzione (da `claude/schema-ia-produzione.md`) |
| --- | --- | --- | --- |
| Estrattore veloce | Triage, colori, stili, occasioni, posizione delle grafiche | Gemini Flash | Modello piccolo OpenAI o Anthropic in batch, o open-source su GPU noleggiata |
| Estrattore profondo | Soggetti delle grafiche, testi, stile artistico | Modello visivo di fascia alta (GPT o Claude) | Stesso, in batch, solo sul 20-30% dei prodotti |
| Traduttore della domanda | Domanda → filtri + frase per il vettore | Gemini Flash Lite (`extractFilters`) | Regole prima, poi modello piccolo con JSON vincolato |
| Modello dei vettori | Testo e immagini nello stesso spazio | gemini-embedding-2 (1536) | Open-source ospitato da noi (Mistral Multimodal Embed, SigLIP 2) |
| Generatore di immagini | Foto pulite fronte/retro dell’armadio | Da scegliere | Da scegliere, con moderazione |

**2. I filtri non si allentano mai da soli.** La chat propone un “fallback morbido” che toglie i filtri quando non ci sono risultati. È contro la regola del progetto: i filtri SQL decidono cosa può comparire, i vettori solo l’ordine. La tua idea è quella giusta: zero risultati veri, poi pulsanti con domande alternative già verificate, scritte da regole e senza IA. È la versione usata in tutto questo documento.

**Cosa c’è già nel codice e va riusato:** `feature_vocabulary` (caratteristiche e stili con sinonimi), `catalog_product_features`, la vista `catalog_search` con `features` e `styles`, due vettori per prodotto (foto e testo), ordine con Reciprocal Rank Fusion, `npm run eval` con 51 domande. Il lavoro nuovo si innesta lì, senza ricominciare.

## Decisioni prese il 17/12/2026 (valgono sopra il resto del documento)

Dove questa sezione e le sezioni successive non coincidono, vale questa. Si applicano **dopo la
Fase 0**: servono il client unico per le chiamate IA (fornitore e modello da config), senza il
quale il secondo modello andrebbe collegato due volte. Ogni punto indica la fase in cui entra.

### 1. Due letture: modello economico per tutti, modello forte solo sui casi complessi (Fasi 2-3)
- **Prima lettura (triage)**, modello leggero, nella stessa chiamata che oggi legge
  caratteristiche e grafiche: nessuna chiamata in più. Estrae i tag base del capo e descrive
  le grafiche con **fatti verificabili**, mai con un giudizio su se stessa ("è troppo difficile
  per me?" non si chiede: i modelli non sanno dove sbagliano). Fatti richiesti:
  - tipo di grafica: solo logo della marca / solo scritta / disegno con soggetti / fantasia su
    tutto il capo / nessuna;
  - numero di soggetti;
  - personaggio, opera, copertina o simbolo riconoscibile (sì/no);
  - per le scritte: carattere decorativo (gotico, graffiti, corsivo intrecciato), scritta curva o
    deformata, coperta da pieghe o tagliata dalla foto, lettere lette senza sicurezza.
- **Decide il codice** chi passa al modello forte (regola in config, non nel prompt):
  - ogni disegno con soggetti → modello forte;
  - scritte: solo quelle complesse (basta uno dei segnali sopra) → modello forte; le scritte
    semplici e leggibili restano alla prima lettura;
  - restano alla prima lettura anche il logo semplice della marca e le fantasie su tutto il capo;
  - si parte largo; poi, confrontando le due letture su `trovai_eval`, si restringe dove il
    modello economico dà gli stessi risultati (meno costo).
- **Modello forte**: candidato GPT-6.3 Astra (OpenAI, `gpt-6.3-astra`, uscito l'11/12/2026; circa
  8 $/M token in ingresso, 40 $/M in uscita). Scelto da config; la superiorità sui disegni va
  misurata su `trovai_eval`, non presa per buona. Nessun modello Google in produzione (minori):
  anche la prima lettura passa dal client unico e il suo fornitore si cambia da config.

### 2. Cosa riceve e cosa restituisce il modello forte (Fase 3)
- Riceve, nella stessa chiamata (aggiornato il 19/12/2026), **la foto intera del capo** (tutte
  le foto utili; può essere ridotta, serve per il contesto: dov'è la grafica sul capo) **e i
  ritagli ad alta risoluzione di ogni grafica**, presi dalla foto originale con i riquadri della
  prima lettura: lì legge soggetti, colori e testo.
- La **grandezza rispetto al capo** la misura il codice dai riquadri (area della grafica o del
  soggetto rispetto al riquadro del capo), come oggi per i loghi: un numero misurato, non una stima
  del modello. Sinistra e destra sono sempre quelle di chi indossa il capo (non della foto), e il
  modello dice se la foto mostra il davanti o il retro.
- Restituisce i **riquadri** (capo, grafica, ogni soggetto); **il ritaglio dei pixel lo fa il
  codice** (come oggi). Un modello specializzato per i riquadri solo se si misura che quelli del
  modello forte sono imprecisi.
- Per la **grafica**: posizione precisa sul capo, tecnica, stile artistico, testo trascritto,
  descrizione testuale (diventa vettore e serve solo a ordinare).
- Per **ogni soggetto principale**: nome (nodo dell'albero), colori del soggetto (non della
  grafica né del tessuto), grandezza **rispetto al capo** (non allo spazio nella grafica, come
  l'attuale `larghezza_relativa`), principale o di sfondo.

### 3. Albero dei soggetti che cresce da solo (Fase 3)
- Resta l'albero attuale (`print_subject_vocabulary`), con più genitori dove serve (pianta sotto
  essere vivente e natura). Sostituisce i "2 livelli chiusi + 2 liberi" di questo documento.
- Il modello forte propone il nodo nuovo e il suo genitore; il codice lo normalizza (singolare,
  sinonimi noti) e lo usa subito.
- Ogni nodo nuovo va in un elenco **"nodi aggiunti"** che l'utente controlla e può spostare,
  unire o correggere: l'albero cresce ma non si sporca in silenzio.

### 4. Stile della grafica (Fasi 3-4)
- **Campo a parte**, elenco chiuso (anime, pop art, vintage, acquerello, line art…).
- Chiesto esplicitamente ("gatto in stile anime") → **filtra**; a zero risultati, pulsante
  "Vuoi vederli anche in altri stili?". Non chiesto → entra solo nella descrizione e ordina.

### 5. Scritte (Fasi 3-4)
- Per ogni scritta si salvano: **testo intero** com'è scritto, **lingua**, **stile della scritta**
  (elenco chiuso: stampatello, corsivo, gotico/heavy metal, college, graffiti, retrò…),
  posizione, colori, grandezza rispetto al capo. Il nome della marca resta un logo, non una
  scritta.
- Ricerca:
  - "con scritto Forza Napoli" / "con la scritta …" → **filtro rigido**: le parole chieste, in
    quell'ordine; confronto senza maiuscole, accenti e punteggiatura, con tolleranza a un errore
    di lettura (FORZA NAPOL1). Mai con i vettori (per loro "Forza Napoli" e "Forza Roma" si
    somigliano);
  - zero risultati → pulsante senza IA "Vuoi vedere scritte simili?" (scritte con una parte
    delle parole, contate prima di proporle); mai mostrate da sole;
  - tema invece di testo ("scritta sul calcio", "frase motivazionale") → **ordina con i vettori**
    (il testo trascritto è nella descrizione);
  - lingua o stile chiesti esplicitamente ("scritta in giapponese", "in stile gotico") →
    **filtro**; non chiesti → ordinano.

### 5b. Quando Gemini non risponde (Fase 0.4, deciso il 18/12/2026)
- **Domanda semplice → ricerca a parole.** Semplice = solo i filtri del pannello che le parole
  leggono bene da sole, più la marca: tipo di capo (una sola categoria, anche con i sinonimi del
  database), un solo colore del capo (anche chiaro/scuro), taglia, prezzo, genere, marca del
  catalogo. Negozio e saldi si scelgono dal pannello, che funziona sempre.
- **Tutto il resto → subito il messaggio "riprova"** (il sito riprova da solo per circa 20 secondi),
  senza provare la ricerca a parole: negazioni ("non", "senza", "tranne"…), stampe, disegni, loghi,
  colore del logo, caratteristiche, materiali, stili, occasioni, due categorie o due colori, colori di
  una parte, "con", congiunzioni come "ma"/"oppure", modelli, qualunque parola sconosciuta.
- Motivo: risultati sbagliati fanno credere che il sito non funzioni; un "riprova" no.
- Gemini non configurato (sviluppo, test): la ricerca a parole resta quella di prima.
- Mai un errore tecnico all'utente (anche senza chiave o con un fornitore sbagliato).

### 5c. Occasioni a tre livelli (deciso il 19/12/2026; dati in Fase 1, pipeline Fase 2, sito Fase 4)
- Il legame prodotto-occasione ha tre livelli: **perfetto**, **va bene**, nessun legame (= non
  adatto). Niente punteggi 0-100: i modelli non li danno stabili e non si possono verificare.
  In più il calore del capo da 1 a 5.
- L'albero delle occasioni resta (matrimonio → cerimonia → elegante), nel database, modificabile
  senza codice. Chi cerca un'occasione generica vede anche le sotto-occasioni. Perfetto per
  un'occasione precisa vale come perfetto anche per quelle sopra.
- Ordine: prima i perfetti per l'occasione chiesta, poi quelli che vanno bene con l'avviso
  "adatti anche questi" (dentro ogni livello ordinano i vettori). "Non adatto" decide cosa non
  compare; perfetto/va bene decidono solo l'ordine.
- Se per l'occasione chiesta non c'è niente: si dice, e in fondo c'è il pulsante "Sì"
  automatico ("Vuoi vedere anche … per una cerimonia?"), risalendo l'albero un gradino alla volta.
  Non si mostrano da soli i prodotti del genitore.
- Da 0 a 9 prodotti: domande simili di Gemini (oggi basate solo sulla domanda dell'utente).
  In futuro saranno influenzate dai gusti dell'utente e dalle ricerche più frequenti, quando ci
  saranno l'algoritmo predittivo e il salvataggio dei gusti (attenzione: utenti minorenni, serve
  il consenso per salvare i gusti).

### 5d. Colori ad albero (deciso il 19/12/2026) — tutti i punti vanno eseguiti
- Albero: **colore base** (oggi 12 + multicolore: nero, bianco, grigio, blu, rosso, verde, giallo,
  rosa, viola, arancione, marrone, beige) → **sfumatura con nome e sinonimi** (rosso → bordeaux,
  borgogna, burgundy) → **tonalità** (chiaro, medio, scuro). Niente lista di 18 colori base.
- Ricerca (già attiva per il colore principale): "felpa bordeaux" prima i bordeaux; "felpa rossa"
  prima i rossi veri, poi i bordeaux.
- **Ogni colore letto dall'IA**, sfumatura o colore base, ha il campo **tonalità** e, se c'è, il
  nome della sfumatura: colore principale (c'è già), colori secondari, colori dei dettagli (logo,
  zip, lacci…), colori dei soggetti dei disegni.
- Da fare: Fase 1 l'albero va nel database (oggi è nel codice del sito) e lo legge la funzione
  unica; Fase 2 tonalità e sfumatura per colori secondari e dettagli; Fase 3 per i soggetti.
- **Colori chiesti dall'utente e Gemini (passo 1.4):** Gemini riceve dal database l'albero completo
  (colori base, sfumature con tonalità e sinonimi; niente esempi scritti a mano) e per un colore
  qualsiasi ("oliva", "vinaccia", "color cielo", "melanzana") restituisce:
  - sempre il **colore base** più vicino (è il filtro);
  - la **sfumatura** dell'albero, solo se ce n'è una che corrisponde bene (vinaccia → bordeaux);
    non è obbligatoria: può restituire solo colore base + tonalità (melanzana → viola, scuro). Solo
    sfumature del database, mai inventate;
  - la **tonalità**: quella della sfumatura se ne ha scelta una (bordeaux → scuro), altrimenti la
    sceglie lui; se l'utente la scrive ("bordeaux chiaro"), vale quella dell'utente.
  - **Fatto (20/12/2026):** istruzioni e schema del sito costruiti dall'albero (`shadeFamilies`,
    `shadeNamesFor`); stesso testo in Python (`prompt_tree_text`) per i prompt della pipeline. La
    sfumatura di Gemini vale solo se la domanda non ne indica già una, è dell'albero e appartiene
    all'unico colore base chiesto; un nome preciso del catalogo scritto dall'utente ("vinaccia")
    vince su quella di Gemini. Se l'utente nomina solo il colore dei dettagli ("magliette con
    dettagli neri"), il colore principale resta vuoto.
  - **Colore che il database non ha** (20/12/2026): lo traduce Gemini nel colore madre, nella
    sfumatura (dell'albero **o tra quelle presenti nei prodotti**, nomi del negozio o letti nelle
    foto) e nella tonalità più vicini. "pantaloni (color) salvia scuro" → verde + scuro (+ la
    sfumatura se ce n'è una vicina). Gemini indica le parole lette come colore (`color_word`): il
    codice le accetta solo se sono nella domanda, non negate e non solo un tono; "pantaloni scuri"
    resta una richiesta di tono. Una sfumatura proposta che non esiste da nessuna parte è scartata.
    **Mai colori o sfumature fuori dal database:** la sfumatura si sceglie solo da un elenco chiuso
    (albero + sfumature dei prodotti) e un colore madre che il database non ha non filtra mai.
  - **Analisi dei prodotti** (20/12/2026, colore principale): la pipeline dà a Gemini l'albero del
    database; per ogni prodotto dice il colore madre, la tonalità e la sfumatura: nome esatto
    dell'albero se corrisponde, nome nuovo (sotto il colore madre) se l'albero non l'ha, vuoto se è
    il colore madre senza sfumatura. Un nome che nell'albero sta sotto un altro colore madre è
    scartato. **I colori madre sono fissi**: nello schema della foto Gemini può sceglierli solo
    dalla palette (colore principale, secondari, dettagli, fantasia); la sfumatura nuova è libera
    ma va sempre sotto il colore madre scelto. **La tonalità è obbligatoria** (chiaro, medio,
    scuro; niente "non determinabile"), anche per i multicolore (quella d'insieme) e nella seconda
    lettura del colore: si salva sempre, con la sua confidenza. Vale per i prodotti analizzati da ora (nessuna rilettura forzata del catalogo);
    colori secondari e dettagli in Fase 2, soggetti in Fase 3.
  - Ordine: prima la sfumatura giusta, poi lo stesso colore base nella stessa tonalità, poi gli
    altri. Un colore chiesto spesso e assente si aggiunge come riga della tabella.

### 5e. Posizioni ad albero con il lato (deciso il 19/12/2026)
- Posizione generale → posizione con il lato: petto → petto sinistro, petto destro, petto
  centrale; lo stesso per manica, gamba, fianco… (oggi solo la posizione generale).
- "logo sul petto" → tutti e tre; "logo sul petto a sinistra" → solo quelli a sinistra; se non ce
  ne sono, pulsante "Sì" senza IA "Vuoi vedere anche quelli sul petto?".
- L'IA salva sempre la posizione più precisa che vede; se il lato non si vede, resta la generale.

### 5f. Tecniche delle grafiche ad albero (deciso il 19/12/2026)
- 5 tecniche base (come oggi): stampata, ricamata, applicata, tessuta (jacquard, intarsio),
  impressa (rilievo o inciso su pelle o gomma).
- Sotto "stampata" solo quelle che si vedono in foto o che il negozio scrive: floccata, in
  rilievo (puff), glitter/metallizzata, sublimata (su tutto il capo). Niente serigrafia/digitale:
  dalla foto non si distinguono.
- "con stampa" → tutte le stampe; "con stampa glitter" → solo quelle; zero risultati → pulsante
  "Sì" senza IA "Vuoi vedere anche le altre stampe?".

### 5g. Stili del capo: due campi e sinonimi (deciso il 19/12/2026)
- Restano due campi separati: **formalità** (elegante, smart casual, casual, sportivo tecnico) e
  **estetica** (fino a due per capo: streetwear, minimal, classico, vintage, boho, preppy,
  outdoor/gorpcore; proposte in più: y2k, rock/grunge, athleisure).
- Le parole di moda del momento sono **sinonimi** delle estetiche esistenti, mai stili nuovi:
  "old money" → classico e preppy, "clean girl" → minimal. Si aggiungono nel database senza
  codice e senza far rileggere il catalogo all'IA.
- **"athleisure"** (deciso il 19/12/2026): porta solo all'estetica athleisure (look sportivo da
  città), non più alla formalità "sportivo tecnico" (capi per fare sport davvero). Lo spostamento
  si fa nello stesso momento in cui l'estetica viene accesa (Fase 2), mai prima.

### 5h. Cosa estrae il modello forte per ogni grafica (deciso il 19/12/2026, Fase 3)
Versione corretta della proposta "4 livelli" (grafica, soggetti, testo, descrizione). Lo schema
JSON lo costruisce la funzione unica (passo 1.4) dagli elenchi del database: niente liste a mano.
- **Grafica**: posizione dall'albero con il lato (5e); grandezza **rispetto al capo** (mai in cm:
  dalla foto non si misurano); tecnica dall'albero (5f, con in più strass/borchie sotto applicata
  ed effetto vintage/screpolato come finitura); stile artistico (elenco chiuso, con in più
  astratto/geometrico e incisione retrò); tipo (disegno, scritta, fotografia…); riquadro.
  L'atmosfera ("dark", "ironico") non è un campo libero: va nella descrizione o nelle estetiche.
- **Soggetti** (uno per elemento, sfondo compreso: "cielo stellato" è un soggetto di sfondo): nome
  = nodo dell'albero (se nuovo, il modello propone il genitore; la catena fino ad "animale" la
  ricava il codice dal database, sempre uguale); ruolo principale/sfondo; colori del solo
  soggetto; grandezza rispetto al capo; riquadro. Azione, posa e attributi ("ruggente", "di
  profilo") → testo della descrizione: **ordinano con i vettori, non filtrano**; un attributo che
  è un oggetto ("con corona") diventa un soggetto a sé e filtra.
- **Testo**: trascrizione esatta, lingua, stile delle lettere (elenco chiuso), posizione, colori,
  grandezza. Scritta esatta chiesta → filtro rigido (5); tema ("frasi motivazionali", "sul
  calcio") → vettori.
- **Descrizione** in una frase italiana → vettore (modello di vettori di produzione, passo 1.6;
  non Gemini Embedding in produzione).
- **Colori: le stesse regole dei capi (5d) per ogni elemento colorato**: colore principale e
  secondari del capo, dettagli, loghi, grafiche, soggetti e sfondi. Colore base (filtro) +
  sfumatura dell'albero se c'è + tonalità. Esempio: "felpa con un gatto color oliva sul retro" →
  soggetto gatto, verde/oliva, grafica sulla schiena; "cielo stellato blu navy" → soggetto di
  sfondo, blu/navy/scuro. A zero risultati i pulsanti "Sì" senza IA allargano un passo alla volta
  (altri verdi, altre posizioni…), mai da soli.

### 6. Punti ancora da decidere
- ~~Occasioni~~ → deciso il 19/12/2026, vedi 5c.
- ~~Colori base 14 o 18~~ → deciso il 19/12/2026, vedi 5d.
- ~~Posizioni con lato~~ → deciso il 19/12/2026, vedi 5e.
- ~~Tecniche da 5 a 9~~ → deciso il 19/12/2026, vedi 5f.
- ~~Stili del capo da 4 a 12~~ → deciso il 19/12/2026, vedi 5g.
- `contenuto_sensibile`: **IN SOSPESO fino a nuovo ordine** (19/12/2026). Per ora la pipeline
  analizza qualunque immagine, anche sensibile per i minori, e il sito si comporta come oggi.
  Idea per quando se ne parlerà: per mostrare un prodotto sensibile il sito chiede una verifica
  dell'età. Sarà l'ultima cosa da affrontare.
- Domande di recupero: togliere il pulsante che allarga la taglia (Fase 5). Le domande simili
  restano fatte dall'IA (deciso il 19/12/2026, vedi 5c): niente sostituzione con quelle senza IA.
- Vincolo/preferenza per ogni richiesta ("possibilmente sotto 100 €" ordina, non filtra) (Fase 4).
- Base dell'eval: 105 domande di `queries.json` + 57 di `queries-difficili.json`, non 51.


## Architettura in breve

Il lavoro costoso (capire le foto) si fa una volta sola, in batch, quando un prodotto entra nel catalogo. Quando l’utente cerca, il sito legge dati già pronti: una sola chiamata IA leggera per tradurre la domanda, e spesso nemmeno quella.

Schema (versione testo del disegno nel documento originale):

```text
CATALOGO (batch notturno)                    DOMANDA (tempo reale)
Feed del negozio                             Domanda dell'utente (testo o foto)
  regole, foto uguali unite                    |
  |                                          Cache e regole (prezzo, taglia, marca)
1 · Triage veloce                              |
  colori, grafiche, riquadri                 4 · Traduttore (vincoli e preferenze)
  |-- solo se grafica complessa -->            |
  |   2 · Analisi profonda                   Filtri SQL: vincoli  <-- Database
  |       soggetti, colori, testi              decidono cosa compare
  |<----------------------------------         |
3 · Stili e occasioni                        Ordine con RRF        <-- Database
  punteggi, formalità, calore                  i vettori ordinano soltanto
  |                                            |
Testo fisso dai tag (nessuna IA)             Risultati e chip ("perché lo vedi")
  |                                            | se 0 risultati
Vettori (foto, testi, ritagli) --> Database  Domande di recupero (3 pulsanti verificati, no IA)

Database: Postgres + pgvector; tag in una riga per soggetto; vettori con stesso modello e stesse dimensioni.
```

A sinistra il catalogo: l’analisi profonda parte solo per le grafiche complesse, gli altri prodotti saltano dal triage agli stili. A destra la domanda: i vettori cambiano solo l’ordine dei prodotti che hanno superato i filtri, e se i filtri danno zero risultati arrivano le domande di recupero.

## Vocabolari chiusi e tassonomia gerarchica

Ogni campo che diventa un filtro deve avere una lista chiusa di valori. Le liste vivono nel database (`feature_vocabulary`, che oggi ha già caratteristiche e stili con sinonimi e contrari), non dentro i prompt: il codice le legge e le inserisce nel prompt e nello schema JSON a ogni chiamata. Così si aggiunge un valore senza toccare il codice.

### Stili (`stili_compatibili`, più valori per capo)

| Valore | Esempi tipici | Contrari (escludono) |
| --- | --- | --- |
| casual | t-shirt, jeans, felpa semplice | elegante\_formale |
| streetwear | felpa oversize con grafica, cargo, sneakers alte | elegante\_formale, preppy\_college |
| elegante\_formale | abito, smoking, camicia bianca da cerimonia | sportivo\_athleisure, streetwear |
| smart\_casual | blazer destrutturato, chino, polo in maglia | sportivo\_athleisure |
| sportivo\_athleisure | leggings, tuta tecnica, top sportivo | elegante\_formale |
| minimal | tinta unita, tagli puliti, niente loghi | rock\_grunge |
| vintage\_retro | stampe anni ‘70-‘90, lavaggi delavé | — |
| boho\_chic | frange, stampe etniche, gonne lunghe fluide | — |
| rock\_grunge | borchie, pelle, camicia di flanella, teschi | minimal, preppy\_college |
| preppy\_college | cardigan, polo, gonna a pieghe, varsity | streetwear, rock\_grunge |
| luxury | materiali pregiati, marchi di lusso | — |
| outdoor\_tecnico | guscio impermeabile, pile, scarponi | elegante\_formale |

### Occasioni (`occasioni_uso`, più valori per capo, ognuna con un punteggio 0-100)

| Valore | Note |
| --- | --- |
| tutti\_i\_giorni | valore di base per quasi tutto il casual |
| scuola\_universita | aggiunta per TrovAI: molti utenti saranno ragazzi |
| ufficio\_lavoro | business e smart casual |
| colloquio\_lavoro | aggiunta: più ristretta di ufficio\_lavoro |
| cerimonia\_matrimonio | include battesimi, comunioni, lauree eleganti |
| serata\_festa | discoteca, compleanno, capodanno |
| aperitivo\_uscita | uscita serale informale |
| appuntamento\_romantico |  |
| palestra\_sport |  |
| casa\_relax | pigiami, tute morbide |
| mare\_vacanza | costumi, lino, sandali |
| montagna\_trekking |  |
| viaggio | aggiunta: comodo, poco stropicciabile |

### Stagione (`stagione`, nuovo campo consigliato)

`primavera_estate`, `autunno_inverno`, `tutto_l_anno`. Molte domande sulle occasioni sono in realtà domande sulla stagione (“matrimonio a luglio”): tenerla separata evita di caricare l’occasione di significati che non ha.

### Posizione delle grafiche (`posizione_grafica`)

| Gruppo | Valori |
| --- | --- |
| Fronte | petto\_centro, petto\_sinistro, petto\_destro, ventre |
| Retro | schiena\_centro, schiena\_alta, schiena\_bassa |
| Maniche | manica\_sinistra, manica\_destra, polsino |
| Altro sopra | colletto\_cappuccio, tasca, orlo |
| Pantaloni e gonne | gamba\_sinistra, gamba\_destra, tasca\_posteriore, fianco |
| Ovunque | all\_over (stampa ripetuta su tutto il capo) |

Nel filtro le posizioni si raggruppano: “sulla schiena” = tutto il gruppo Retro. La chiave del gruppo (`fronte`, `retro`, `maniche`...) si salva insieme al valore preciso.

### Tecnica di applicazione (`tecnica`)

serigrafia, ricamo, toppa\_cucita, stampa\_digitale, transfer\_termoadesivo, sublimazione, jacquard\_nel\_tessuto, applicazioni\_strass\_borchie, non\_determinabile.

### Stile artistico della grafica (`stile_artistico`)

realistico, fotografico, cartoon, anime\_manga, fumetto, vettoriale\_flat, line\_art, acquerello, pop\_art, graffiti\_street, giapponese\_tradizionale, tribale\_etnico, psichedelico, minimal\_geometrico, gotico\_dark, tipografico, vintage\_distressed.

### Colori

- `colore_principale`: lista fissa di 18 nomi per i filtri (nero, bianco, grigio, beige, marrone, blu, azzurro, verde, verde\_oliva, giallo, arancione, rosso, bordeaux, rosa, viola, oro, argento, multicolore).
- `effetto_colore`: tinta\_unita, degrade, tie\_dye, delave\_vintage, melange, cangiante, fantasia\_multicolore.
- `palette`: 2-4 nomi descrittivi liberi (“rosa pesca”, “arancione tramonto”) usati solo per il testo del vettore, mai per i filtri.

### Tassonomia dei soggetti: 2 livelli chiusi + 2 liberi

| Livello | Tipo | Valori o esempi |
| --- | --- | --- |
| 1. macro\_categoria | chiuso | essere\_vivente, personaggio\_immaginario, oggetto, luogo\_paesaggio, simbolo, testo\_tipografia, motivo\_decorativo |
| 2. categoria | chiuso, dipende dal livello 1 | essere\_vivente: animale, pianta, persona · personaggio\_immaginario: cartone\_anime, fumetto\_supereroe, videogioco, creatura\_fantastica, mascotte · oggetto: veicolo, cibo\_bevanda, strumento\_musicale, arma, tecnologia, sport · luogo\_paesaggio: citta, mare, montagna, spazio\_cielo · simbolo: teschio\_anatomia, religioso\_spirituale, segno\_zodiacale, bandiera, logo\_marchio · testo\_tipografia: slogan, nome\_marchio, numero · motivo\_decorativo: floreale, geometrico, animalier, cachemire\_paisley, camouflage |
| 3. sottocategoria | libero, poi normalizzato | mammifero, uccello, felino, fiore, rettile |
| 4. nome\_soggetto | libero, poi normalizzato | tigre, gatto, rosa, drago, teschio |

I livelli 3 e 4 sono liberi nel prompt ma passano da una tabella di normalizzazione (`subject_vocabulary`: nome canonico, sinonimi, genitore). Se il modello scrive “micio” diventa “gatto”; se scrive un nome mai visto, il prodotto si salva lo stesso e il nome finisce in una coda di revisione. Dopo qualche settimana la tabella copre quasi tutto e i nomi nuovi diventano rari.

Ogni soggetto salva la catena completa in un array, per esempio `["essere_vivente", "animale", "felino", "tigre"]`. Filtrare per “animale” significa chiedere se l’array contiene “animale”: nessuna logica speciale.

## Prompt 1 — Triage visivo veloce

Gira su tutti i prodotti del catalogo, in batch, con l’estrattore veloce. Decide colori, effetti, fantasia, posizione delle grafiche e se serve l’analisi profonda. Riceve sempre foto + titolo + descrizione del negozio, mai solo la foto. Risposta sempre in JSON vincolato a schema (structured output), temperatura 0.

### Prompt di sistema

```text
Sei l'estrattore visivo di TrovAI, un comparatore di prezzi di abbigliamento.
Ricevi: 1-4 foto dello stesso prodotto, il titolo e la descrizione del negozio.
Restituisci SOLO il JSON richiesto dallo schema. Nessun testo fuori dal JSON.

REGOLE GENERALI
1. Descrivi solo quello che si VEDE nelle foto o che il testo del negozio dice in modo esplicito.
   Se un dettaglio non è visibile o è ambiguo, scrivi null. Non indovinare mai.
2. Ogni valore chiuso deve essere copiato ESATTAMENTE da una delle liste qui sotto.
   Se nessun valore va bene, usa null (non inventare valori nuovi).
3. Il colore del capo e i colori delle grafiche sono cose diverse: non mescolarli.
   colore_principale = il tessuto che copre la maggior parte del capo.
4. Ignora sfondo, modella, accessori e altri capi indossati: analizza solo il prodotto
   indicato dal titolo. Se la foto mostra un completo e il titolo dice "pantalone",
   analizza solo il pantalone.
5. Dai un confidence da 0 a 1 per ogni gruppo di campi. Sotto 0.6 il valore viene
   scartato dal sistema, quindi in caso di dubbio abbassa il confidence invece di forzare.
6. Se il testo del negozio contraddice la foto sul colore, vince la foto e lo segnali
   in conflitti_testo_foto.

GRAFICHE
7. Una "grafica" è qualunque elemento applicato o stampato: logo, scritta, disegno,
   ricamo, toppa, stampa all-over. Righe, quadri e pois NON sono grafiche: sono fantasie.
8. Per OGNI grafica separata restituisci un oggetto in grafiche[] con:
   - box_2d: [ymin, xmin, ymax, xmax] normalizzati 0-1000 sulla foto indicata da indice_foto
   - posizione_grafica: un valore della lista posizioni
   - descrizione_breve: massimo 8 parole
   Un logo piccolo sul petto e un disegno grande sulla schiena sono DUE grafiche.
9. richiede_analisi_profonda = true se almeno una di queste condizioni è vera:
   a. la grafica contiene figure riconoscibili (animali, persone, volti, personaggi,
      creature, piante dettagliate, paesaggi, veicoli)
   b. è un'illustrazione, un fumetto, un graffito o un collage con più elementi
   c. contiene testo lungo, slogan o caratteri stilizzati difficili da leggere
   d. il tuo confidence sulla grafica è sotto 0.85
   richiede_analisi_profonda = false se: tinta unita, fantasie geometriche ripetute,
   sfumature, tie-dye, oppure solo un piccolo logo testuale già leggibile.
   Spiega la scelta in motivo_analisi_profonda (una frase, max 15 parole).

LISTE CHIUSE
colore_principale: {{lista_colori}}
effetto_colore: {{lista_effetti}}
fantasia: {{lista_fantasie}}
posizione_grafica: {{lista_posizioni}}
stagione: {{lista_stagioni}}
```

### Schema JSON (riassunto)

```json
{
  "prodotto_visibile": true,
  "categoria_vista": "felpa_cappuccio",
  "colore": {
    "colore_principale": "nero",
    "effetto_colore": "tinta_unita",
    "palette": ["nero carbone"],
    "confidence": 0.95
  },
  "fantasia": { "valore": "nessuna", "confidence": 0.97 },
  "stagione": { "valore": "autunno_inverno", "confidence": 0.8 },
  "ha_grafiche": true,
  "grafiche": [
    {
      "id": "g1",
      "indice_foto": 1,
      "box_2d": [180, 220, 720, 780],
      "posizione_grafica": "schiena_centro",
      "descrizione_breve": "tigre arancione con onde blu",
      "confidence": 0.9
    }
  ],
  "richiede_analisi_profonda": true,
  "motivo_analisi_profonda": "illustrazione con animale e sfondo a più elementi",
  "conflitti_testo_foto": []
}
```

### Esempi di comportamento atteso

| Prodotto (titolo + foto) | Cosa deve uscire | Perché |
| --- | --- | --- |
| “T-shirt basic uomo”, maglia bianca senza scritte | ha\_grafiche false, richiede\_analisi\_profonda false | Tinta unita: basta il triage |
| “Felpa Nike Club”, piccola scritta Nike sul petto | 1 grafica petto\_sinistro, richiede\_analisi\_profonda false | Logo testuale già leggibile |
| “Camicia a quadri”, flanella rossa e nera | fantasia quadri, ha\_grafiche false | I quadri sono fantasia, non grafica |
| “Felpa oversize”, tigre sulla schiena e logo sul petto | 2 grafiche (petto\_sinistro, schiena\_centro), richiede\_analisi\_profonda true | Figura riconoscibile |
| “T-shirt tie-dye”, rosa, arancione e giallo | effetto tie\_dye, palette \[“rosa pesca”, “arancione”, “giallo chiaro”\], analisi false | Sfumatura: la gestisce il triage |
| “Maglia blu navy” ma la foto è chiaramente verde scuro | colore verde, conflitti\_testo\_foto \[“titolo dice blu navy”\] | Vince la foto |
| Foto con modella che indossa jeans + giacca, titolo “Jeans skinny” | analizza solo i jeans | Il titolo dice qual è il prodotto |
| Foto sfocata, retro non visibile | campi del retro null, confidence bassi | Mai indovinare |

## Prompt 2 — Analisi profonda delle grafiche

Parte solo quando il triage dice `richiede_analisi_profonda: true` (previsto 20-30% del catalogo). Riceve il **ritaglio** della grafica fatto dal codice con il `box_2d` (meno token, più attenzione sul disegno) più una miniatura dell'intero capo per il contesto. Gira in batch con l'estrattore profondo.

### Prompt di sistema

```text
Sei l'analista delle grafiche di TrovAI. Ricevi:
- IMMAGINE 1: il ritaglio di UNA grafica applicata su un capo
- IMMAGINE 2: una miniatura del capo intero, solo per capire dove si trova
- titolo e descrizione del negozio
- il risultato del triage: {{json_triage_grafica}}
Restituisci SOLO il JSON dello schema.

COSA DEVI FARE
1. Descrivi la grafica nel suo insieme: stile_artistico, tecnica, testo_presente.
2. Scomponi la grafica nei SINGOLI soggetti disegnati. Un soggetto per oggetto in
   soggetti[]. Massimo 8 soggetti: se ce ne sono di più, tieni i più grandi e raggruppa
   il resto come motivo_decorativo.
3. Per ogni soggetto compila:
   - nome_soggetto: il nome più specifico che sei SICURO di riconoscere
     (se non distingui un leopardo da un giaguaro, scrivi "felino maculato")
   - tassonomia: [macro_categoria, categoria, sottocategoria, nome_soggetto]
     macro_categoria e categoria SOLO dalle liste chiuse; gli altri due liberi
   - ruolo: "principale" oppure "secondario"
   - colori_soggetto: 1-4 colori del SOLO soggetto, ognuno come
     {"nome_lista": <valore lista colori>, "descrittivo": <nome libero>}
   - dettagli: posa, azione, espressione, stile (max 20 parole)
   - area_percentuale: quanta parte della grafica occupa, stima 0-100
4. testo_presente: trascrivi le scritte ESATTAMENTE come appaiono, maiuscole comprese.
   Se una parte è illeggibile scrivi [...] al suo posto. Indica la lingua.
5. riferimento_culturale: se la grafica riprende un'opera, un personaggio, un
   franchise o un'estetica nota, indicalo con il suo confidence. Se non sei sicuro, null.

REGOLE DI SICUREZZA
6. Non identificare MAI una persona reale dal suo volto. Puoi nominarla solo se il suo
   nome è scritto nella grafica o nel testo del negozio. Altrimenti: "persona",
   con dettagli come "ritratto fotografico in bianco e nero".
7. contenuto_sensibile: segnala se la grafica contiene violenza esplicita, armi in
   primo piano, nudità, riferimenti a droghe o alcol, simboli d'odio, linguaggio
   volgare. TrovAI è usato anche da minorenni: in caso di dubbio segnala.
8. Non indovinare. Un campo incerto vale null, non un tentativo.

LISTE CHIUSE
macro_categoria: {{lista_macro}}
categoria (per macro): {{mappa_categorie}}
stile_artistico: {{lista_stili_artistici}}
tecnica: {{lista_tecniche}}
colori: {{lista_colori}}
contenuto_sensibile: ["nessuno","violenza","armi","nudita","droghe_alcol","odio","volgarita"]
```

### Esempio di risultato

```json
{
  "grafica_id": "g1",
  "stile_artistico": "giapponese_tradizionale",
  "tecnica": "serigrafia",
  "testo_presente": null,
  "soggetti": [
    {
      "nome_soggetto": "tigre",
      "tassonomia": ["essere_vivente", "animale", "felino", "tigre"],
      "ruolo": "principale",
      "colori_soggetto": [
        {"nome_lista": "arancione", "descrittivo": "arancione bruciato"},
        {"nome_lista": "nero", "descrittivo": "nero"},
        {"nome_lista": "bianco", "descrittivo": "bianco avorio"}
      ],
      "dettagli": "in posizione d'attacco, fauci spalancate, artigli in vista",
      "area_percentuale": 60
    },
    {
      "nome_soggetto": "onde del mare",
      "tassonomia": ["luogo_paesaggio", "mare", "onda", "onde del mare"],
      "ruolo": "secondario",
      "colori_soggetto": [
        {"nome_lista": "blu", "descrittivo": "blu indaco"},
        {"nome_lista": "bianco", "descrittivo": "bianco schiuma"}
      ],
      "dettagli": "onde stilizzate alla maniera delle stampe ukiyo-e",
      "area_percentuale": 35
    }
  ],
  "riferimento_culturale": {"valore": "stampa ukiyo-e giapponese", "confidence": 0.8},
  "contenuto_sensibile": ["nessuno"],
  "confidence": 0.9
}
```

### Esempi di comportamento atteso

| Grafica | Risultato atteso |
| --- | --- |
| Gatto nero stilizzato con luna, stile line art | soggetti: gatto (principale, nero), luna (secondario, giallo); stile line\_art |
| Ricamo di rose rosse sulla manica | tecnica ricamo; soggetto rosa, tassonomia \[essere\_vivente, pianta, fiore, rosa\]; la posizione arriva dal triage (manica\_destra) |
| Scritta "STAY WILD" in caratteri graffiti | macro testo\_tipografia, categoria slogan; testo\_presente "STAY WILD", lingua inglese; stile graffiti\_street |
| Volto di cantante con nome della band scritto sotto | nome della band dal testo; persona descritta senza riconoscimento facciale |
| Personaggio di un anime famoso | categoria cartone\_anime; riferimento\_culturale con il nome solo se confidence alto |
| Teschio con rose e pugnale | soggetti teschio, rosa, pugnale; contenuto\_sensibile \["armi"\] |
| Leopardo o giaguaro non distinguibile | nome\_soggetto "felino maculato", tassonomia si ferma a felino |
| Collage di 15 piccoli oggetti | i 7 più grandi + "motivo decorativo misto" |

## Prompt 3 — Stili e occasioni

Per stili e occasioni basta l’estrattore veloce: è una classificazione su liste chiuse, e il modello profondo costerebbe di più senza dare risultati migliori. Si può unire allo stesso passaggio del triage (una sola chiamata) oppure tenerlo separato per poterlo rifare da solo quando cambiano le liste. Consiglio: separato, così aggiungere un’occasione non obbliga a rianalizzare i colori.

Due miglioramenti rispetto alla chat:

- **Punteggio invece di soglia fissa.** Il modello dà un punteggio 0-100 a ogni stile e occasione; il database li salva tutti sopra 40. La soglia per il filtro (es. 70) e il peso nell’ordinamento si regolano poi con `npm run eval`, senza rifare le chiamate.
- **Due scale numeriche: formalità (1-5) e calore (1-5).** Sono le due cose che decidono davvero un’occasione. “Matrimonio” vuole formalità ≥ 4; “montagna in inverno” vuole calore ≥ 4. Funzionano anche quando l’occasione chiesta non è in lista (“cena di lavoro” = formalità 3-4).

### Prompt di sistema

```text
Sei il classificatore di stile di TrovAI. Ricevi foto, titolo, descrizione, materiale
dal feed e i tag visivi già estratti: {{json_triage}} {{json_grafiche_se_presenti}}.
Restituisci SOLO il JSON dello schema.

1. stili: per OGNI stile della lista dai un punteggio 0-100 = quanto una persona
   esperta di moda definirebbe questo capo di quello stile. Restituisci solo quelli >= 40.
2. occasioni: per OGNI occasione della lista dai un punteggio 0-100 = quanto è
   appropriato indossare il capo in quell'occasione, da solo o in un abbinamento
   normale. Restituisci solo quelle >= 40.
3. non_adatto_a: occasioni in cui il capo sarebbe chiaramente fuori luogo
   (es. infradito -> cerimonia_matrimonio). Solo casi netti.
4. formalita: 1 = da casa/palestra, 2 = casual, 3 = smart casual, 4 = elegante,
   5 = cerimonia/abito da sera.
5. calore: 1 = estivo leggero, 3 = mezza stagione, 5 = invernale pesante.
   Usa il materiale del feed se c'è (lino -> 1, piumino -> 5).
6. Una grafica cambia l'occasione: una camicia elegante con stampa ironica o
   volgare NON è da cerimonia. Se taglio e grafica dicono cose opposte, metti
   ambiguita_contesto = true e spiega in una frase.
7. Non dare punteggi alti a uno stile solo per il colore (una t-shirt nera non
   è elegante).

LISTE: stili {{lista_stili}} · occasioni {{lista_occasioni}}
```

### Schema JSON (esempio: blazer blu scuro in lana)

```json
{
  "stili": [
    {"valore": "smart_casual", "punteggio": 90},
    {"valore": "elegante_formale", "punteggio": 70},
    {"valore": "minimal", "punteggio": 60},
    {"valore": "preppy_college", "punteggio": 45}
  ],
  "occasioni": [
    {"valore": "ufficio_lavoro", "punteggio": 95},
    {"valore": "colloquio_lavoro", "punteggio": 85},
    {"valore": "aperitivo_uscita", "punteggio": 80},
    {"valore": "cerimonia_matrimonio", "punteggio": 60},
    {"valore": "appuntamento_romantico", "punteggio": 65}
  ],
  "non_adatto_a": ["palestra_sport", "casa_relax", "mare_vacanza"],
  "formalita": 4,
  "calore": 3,
  "ambiguita_contesto": false,
  "nota_ambiguita": null
}
```

### Esempi di comportamento atteso

| Capo | Stili (≥ 70) | Occasioni (≥ 70) | Formalità / calore | Non adatto a |
| --- | --- | --- | --- | --- |
| T-shirt nera basic in cotone | casual, minimal | tutti\_i\_giorni, scuola\_universita, casa\_relax | 2 / 2 | cerimonia\_matrimonio, colloquio\_lavoro |
| Abito lungo verde in raso | elegante\_formale | cerimonia\_matrimonio, serata\_festa | 5 / 2 | palestra\_sport, montagna\_trekking |
| Leggings tecnici | sportivo\_athleisure | palestra\_sport | 1 / 2 | ufficio\_lavoro, cerimonia\_matrimonio |
| Felpa oversize con tigre | streetwear | tutti\_i\_giorni, scuola\_universita | 2 / 4 | cerimonia\_matrimonio |
| Camicia slim con stampa “Ho sonno” | casual | tutti\_i\_giorni, serata\_festa | 2 / 2 | cerimonia\_matrimonio (ambiguità: taglio elegante, scritta ironica) |
| Scarpone impermeabile | outdoor\_tecnico | montagna\_trekking | 2 / 4 | cerimonia\_matrimonio, mare\_vacanza |
| Polo in maglia color crema | smart\_casual, preppy\_college | aperitivo\_uscita, ufficio\_lavoro | 3 / 3 | palestra\_sport |

### Quando passare al modello profondo

Solo se `ambiguita_contesto: true` e il capo ha una grafica: il modello profondo rilegge grafica e taglio insieme e corregge le occasioni. È un caso raro (sotto il 5%). Il video dell’armadio virtuale è l’altro caso, descritto nel Prompt 5.

## Prompt 4 — Traduttore della domanda

Non è un componente nuovo: è l’estensione di `extractFilters` in `web/src/lib/server/gemini.ts`, che oggi legge già prezzo, taglia, genere, marca, modello, materiale, caratteristiche, stili, `use_vectors` e `semantic_query`. Si aggiungono occasioni, stagione, formalità, soggetti delle grafiche, colori dei soggetti, posizione, tecnica.

L’aggiunta più importante è la **forza** di ogni filtro:

- `vincolo` = l’utente l’ha detto in modo esplicito (“sulla schiena”, “gatto”, “sotto i 50 euro”). Diventa un filtro SQL rigido.
- `preferenza` = deduzione da parole vaghe (“dark”, “un po’ rock”, “carina”). Non toglie prodotti: alza nell’ordine quelli che la rispettano.

Così “felpa dark” non nasconde una bella felpa grigio antracite solo perché nel catalogo è “grigio”. È coerente con la regola già in uso: le caratteristiche fuori lista ordinano con avviso.

Ordine di lavoro (da `claude/schema-ia-produzione.md`): cache delle domande già viste → regole per i casi semplici → modello solo per le frasi complesse → validazione lato server (ogni valore fuori lista viene scartato) → se il modello non risponde, fallback a parole chiave esistente.

### Prompt di sistema

```text
Sei il traduttore delle domande di TrovAI. Trasformi la frase di un utente in filtri
per un catalogo di abbigliamento. Restituisci SOLO il JSON dello schema.

PRINCIPI
1. Ogni filtro ha una forza:
   - "vincolo": l'utente lo ha detto chiaramente con parole sue
   - "preferenza": lo deduci da parole vaghe, gergali o di gusto
   In dubbio, preferenza. Un vincolo sbagliato nasconde prodotti giusti.
2. Usa SOLO i valori delle liste. Traduci sinonimi e gergo nel valore di lista:
   "micio" -> gatto, "belva" -> animale con sottocategoria predatore, "cappa" ->
   felpa oversize (preferenza), "da sposa" -> cerimonia_matrimonio.
3. Soggetti delle grafiche: scegli il livello della tassonomia che l'utente intende.
   "gatto" -> nome_soggetto gatto. "un felino" -> sottocategoria felino.
   "un animale" -> categoria animale. "un essere vivente" -> macro essere_vivente.
   Non scendere mai più in basso di quanto ha detto l'utente.
4. Colore del capo e colore del disegno sono campi diversi. "Felpa nera con gatto
   arancione" = colore_capo nero + colori_soggetto arancione sul soggetto gatto.
5. Posizioni: "dietro", "sulla schiena" -> gruppo retro. "Davanti", "sul petto"
   -> gruppo fronte. "Sulla manica" -> gruppo maniche.
6. Occasioni: mappa sulla lista. Se l'occasione non è in lista, usa formalita_min
   e calore come preferenza ("cena di lavoro" -> formalita_min 3).
7. Esclusioni: solo se l'utente nega davvero ("non nero", "senza loghi").
8. Le parole che non diventano filtri restano nella semantic_query.
9. semantic_query: frase italiana ricca che descrive il prodotto ideale, con
   sinonimi e livelli della tassonomia ("gatto, felino, animale"). Serve per
   ordinare con i vettori. Sempre presente.
10. use_vectors: true per domande descrittive, d'uso, d'occasione o di stile.
11. Mai inventare marche, prezzi o taglie non detti.

LISTE: {{tutte_le_liste_dal_database}}
```

### Esempi (da mettere nel prompt come few-shot)

**Domanda:** “felpa con il disegno di un gatto arancione sulla schiena”

```json
{
  "categoria": {"valore": "felpa", "forza": "vincolo"},
  "soggetti": [{
    "livello": "nome_soggetto", "valore": "gatto", "forza": "vincolo",
    "colori_soggetto": [{"valore": "arancione", "forza": "vincolo"}]
  }],
  "posizione_gruppo": {"valore": "retro", "forza": "vincolo"},
  "use_vectors": true,
  "semantic_query": "felpa con stampa di un gatto arancione sulla schiena, felino, animale disegnato sul retro"
}
```

**Domanda:** “cerco una felpa dark con una belva feroce sul petto”

```json
{
  "categoria": {"valore": "felpa", "forza": "vincolo"},
  "colore_capo": {"valori": ["nero", "grigio"], "forza": "preferenza"},
  "stili": [{"valore": "rock_grunge", "forza": "preferenza"}],
  "soggetti": [{"livello": "categoria", "valore": "animale", "forza": "vincolo",
                 "suggerimenti_ordine": ["tigre", "leone", "lupo", "pantera"]}],
  "posizione_gruppo": {"valore": "fronte", "forza": "vincolo"},
  "use_vectors": true,
  "semantic_query": "felpa nera o scura stile dark con animale feroce predatore sul petto, tigre, leone, lupo, pantera"
}
```

**Domanda:** “vestito verde elegante per un matrimonio a luglio, massimo 150 euro”

```json
{
  "categoria": {"valore": "abito_donna", "forza": "vincolo"},
  "colore_capo": {"valori": ["verde", "verde_oliva"], "forza": "vincolo"},
  "occasioni": [{"valore": "cerimonia_matrimonio", "forza": "vincolo"}],
  "stili": [{"valore": "elegante_formale", "forza": "vincolo"}],
  "stagione": {"valore": "primavera_estate", "forza": "preferenza"},
  "calore_max": {"valore": 2, "forza": "preferenza"},
  "prezzo_max": 150,
  "use_vectors": true,
  "semantic_query": "abito verde elegante da cerimonia per matrimonio estivo, tessuto leggero"
}
```

**Altri casi da coprire con esempi nel prompt**

| Domanda | Punto chiave dell’uscita |
| --- | --- |
| “maglietta con un essere vivente disegnato” | soggetti livello macro\_categoria = essere\_vivente (vincolo): escono tigri, rose, persone |
| “qualcosa per un colloquio, non nero, taglia M” | occasione colloquio\_lavoro; esclusione colore nero; taglia M; categoria assente (tutte) |
| “t-shirt con una scritta in giapponese” | soggetto macro testo\_tipografia; lingua\_testo giapponese (vincolo) |
| “felpa con un micio gigante” | soggetto sottocategoria felino (vincolo), “gigante” → area\_percentuale alta come preferenza |
| “outfit da montagna” | sotto-ricerche per giacche, pantaloni, scarpe (come oggi) + occasione montagna\_trekking |
| “felpa carina per la scuola” | occasione scuola\_universita vincolo; “carina” solo nella semantic\_query |
| “jeans Levi’s 501” | marca levis + modello 501: nessuna IA serve, lo risolvono le regole |

## Regole senza IA: testo per i vettori e domande di recupero

Queste due parti sono codice puro: nessuna chiamata a modelli, costo zero, risultati sempre uguali e testabili.

### A. Dove salvare i dati delle grafiche (dettaglio decisivo)

Soggetti, colori e posizioni vanno in una tabella figlia, **una riga per soggetto di ogni grafica** (`catalog_graphic_subjects`: prodotto, grafica\_id, posizione, gruppo\_posizione, tecnica, nome\_soggetto, array tassonomia, colori, ruolo). Non in un unico JSON per prodotto.

Perché: una felpa con un gatto nero sul petto e una scritta arancione sulla schiena **non** deve uscire per “gatto arancione sulla schiena”. Con le righe separate la query chiede che soggetto, colore e posizione stiano sulla **stessa riga** (`EXISTS` sulla tabella figlia). Con un JSON unico per prodotto i tre valori si mescolano e il filtro sbaglia.

### B. Testo da trasformare in vettore

Il codice compone una frase fissa dai campi estratti, sempre nello stesso ordine. Esempio di modello:

```text
{categoria} {vestibilita} di colore {colore_principale} ({palette}), effetto {effetto_colore}.
Stile: {stili con punteggio >= 70}. Adatto a: {occasioni >= 70}. Stagione: {stagione}.
Per ogni grafica: sul {posizione} una grafica in {tecnica}, stile {stile_artistico}.
  Soggetto principale: {nome} ({tassonomia al contrario: felino, animale, essere vivente}),
  colori {colori_soggetto}, {dettagli}. Soggetti secondari: ...
  Scritta: "{testo_presente}".
Materiale: {materiale_dal_feed}.
```

Risultato per la felpa con la tigre:

> Felpa con cappuccio oversize di colore nero (nero carbone), tinta unita. Stile: streetwear. Adatto a: tutti i giorni, scuola. Stagione: autunno inverno. Sul centro della schiena una grafica in serigrafia, stile giapponese tradizionale. Soggetto principale: tigre (felino, animale, essere vivente), colori arancione bruciato, nero e bianco avorio, in posizione d’attacco con fauci spalancate. Soggetto secondario: onde del mare (mare, paesaggio), blu indaco e bianco schiuma, stile ukiyo-e. Materiale: cotone felpato.

Questo testo diventa un **terzo vettore** per prodotto (“descrizione visiva”), accanto ai due che esistono già (foto e testo del negozio). In più ogni ritaglio di grafica ha il suo **vettore del ritaglio**. Tutti con lo stesso modello e le stesse dimensioni.

All’ordinamento non servono i pesi 80/20 della chat: la Reciprocal Rank Fusion che usi già somma le classifiche. Si aggiungono due classifiche: somiglianza con la descrizione visiva e migliore somiglianza tra i ritagli del prodotto. Se la ricerca parte da una foto dell’utente, la classifica dei ritagli pesa di più.

### C. Domande di recupero quando i risultati sono zero

I filtri non si allentano mai da soli. Quando i risultati sono 0 (o meno di 3), sotto la lista compaiono al massimo 3 pulsanti con domande alternative. Ogni pulsante è già verificato: il suo conteggio è stato fatto prima di mostrarlo.

**Livelli di importanza dei filtri** (si cambia prima il livello più basso):

| Livello | Filtri | Come si può cambiare |
| --- | --- | --- |
| 0 — mai | categoria, taglia, genere, esclusioni dette dall’utente (“non nero”) | Mai proposti |
| 1 | soggetto principale | Solo salendo nella tassonomia (gatto → felino → animale) |
| 2 | colore del capo, marca | Escludendo il valore (“altri colori”) o colori vicini |
| 3 | stile, occasione, prezzo massimo | Escludendo il valore; il prezzo si alza al minimo che dà risultati |
| 4 | colori del soggetto, tecnica, stile artistico (stessa importanza) | Escludendo il valore |
| 5 | posizione della grafica | Escludendo la posizione (“altrove sul capo”) |

**Algoritmo**

1. Considera solo i filtri con forza `vincolo` (le preferenze non tolgono mai prodotti).
2. Genera le varianti: una per ogni filtro cambiabile, dal livello 5 al livello 1. Poi le coppie solo tra i livelli 4 e 5.
3. Per ogni variante prepara la query con la clausola già pronta (`posizione <> 'retro'`, oppure `'felino' = ANY(tassonomia)`) e lancia tutti i `COUNT(*)` in parallelo, con un limite di tempo (es. 150 ms in totale).
4. Tieni solo le varianti con conteggio ≥ 1. Ordina: livello cambiato più basso, poi meno filtri cambiati, poi conteggio più alto. Mostra le prime 3.
5. Il pulsante contiene l’intero insieme di filtri, non un testo da rileggere: al clic si rilancia la stessa query senza chiamare nessun modello.
6. Se al clic il conteggio è sceso a zero (il catalogo si è aggiornato nel frattempo), si ricalcolano i pulsanti invece di mostrare una pagina vuota.
7. Ogni ricerca a zero risultati si registra (come già avviene con `feature_requests`): è la lista di cosa cercano gli utenti e il catalogo non ha.

**Modelli di frase per i pulsanti**

| Variante | Frase |
| --- | --- |
| Posizione esclusa | “{Categoria} con {soggetto} {colore\_soggetto} in un’altra zona, non {posizione} ({n})” |
| Colore del soggetto escluso | “{Categoria} con {soggetto} {posizione\_frase}, ma non {colore\_soggetto} ({n})” |
| Tecnica esclusa | “Stessa grafica ma stampata invece che ricamata ({n})” |
| Risalita nella tassonomia | “Nessun {soggetto}: {categoria} con un altro {genitore} {posizione\_frase} ({n})” |
| Occasione esclusa | “{Categoria} {colore} per altre occasioni ({n})” |
| Prezzo | “Le stesse fino a {nuovo\_prezzo} € ({n})” |
| Due filtri | “{Categoria} con {soggetto} di qualunque colore e in qualunque zona ({n})” |

**Esempio completo**

Domanda: “felpa con il disegno di un gatto arancione sulla schiena”. Risultati: 0.

| Variante provata | Conteggio | Mostrata? |
| --- | --- | --- |
| Posizione ≠ retro | 4 | Sì: “Felpe con gatto arancione in un’altra zona, non sulla schiena (4)” |
| Colore soggetto ≠ arancione | 2 | Sì: “Felpe con gatto sulla schiena, ma non arancione (2)” |
| Tecnica | non applicabile (non chiesta) | — |
| Gatto → felino, sulla schiena, arancione | 3 | Sì: “Nessun gatto: felpe con un altro felino arancione sulla schiena (3)” |
| Colore + posizione | 9 | No: ci sono già 3 pulsanti di livello più basso |

Se nessuna variante dà risultati, il sito lo dice in modo semplice (“Non abbiamo ancora felpe con un gatto. Ti avvisiamo quando arrivano?”) invece di mostrare prodotti non richiesti.

## Prompt 5 — Armadio virtuale da video o foto

L’idea della chat (un video, il modello trova i capi e i secondi giusti) funziona, ma si può fare meglio e spendendo meno: **far guidare la registrazione all’app**. L’app chiede “mostra il fronte”, poi “ora il retro”, poi “prossimo capo”, e segna lei i secondi. Così non serve un modello video per trovare i timestamp: l’app sa già dove inizia e finisce ogni capo e quale lato sta mostrando.

### Flusso consigliato

1. **Registrazione guidata** (modalità “Importa armadio”): riquadro sullo schermo, 2 secondi fermi davanti e 2 dietro per ogni capo. L’app salva i segmenti `{capo_n, lato, inizio, fine}`.
2. **Scelta del fotogramma** sul telefono o sul server: tra i fotogrammi di ogni segmento si prende il più nitido (varianza del Laplaciano, già indicata nella chat). Nessuna IA.
3. **Moderazione** di ogni fotogramma prima di tutto (pubblico con minori) e sfocatura dei volti se presenti.
4. **Scontorno** del capo (rimozione dello sfondo con un modello di segmentazione): è veloce, economico e non cambia il disegno.
5. Da qui il capo entra nella **stessa pipeline del catalogo**: Prompt 1 (triage), Prompt 2 se serve, Prompt 3 (stili e occasioni), vettori. Un capo dell’armadio e un prodotto in vendita hanno gli stessi campi, quindi “trova simili” funziona subito.
6. **Foto in stile negozio generata dall’IA**: opzionale, etichettata “ricostruita dall’IA”. I modelli che rigenerano l’immagine possono cambiare dettagli della stampa: per la ricerca si usano sempre i fotogrammi veri, mai quelli generati.
7. **Retro mancante**: il capo si salva con il solo fronte. La vista del retro inventata dall’IA si offre solo se l’utente la chiede, sempre etichettata, e non si usa per cercare.

La modalità “Aggiungi un capo” (1 o 2 foto) salta i passi 1-2 e parte dal 3.

### Prompt per i video liberi (solo se l’utente non usa la registrazione guidata)

```text
Sei l'assistente dell'armadio di TrovAI. Ricevi un video in cui una persona mostra i
suoi vestiti. Restituisci SOLO il JSON dello schema.

1. Individua ogni capo distinto mostrato. Un capo mostrato due volte è lo stesso capo.
2. Per ogni capo dai: categoria_vista, descrizione_breve (max 8 parole), e per ogni
   lato visibile (fronte, retro) l'intervallo di secondi in cui il capo è ben
   visibile, fermo e intero: {lato, inizio_s, fine_s, qualita 0-1}.
3. Se un lato non viene mai mostrato, scrivi retro_visibile: false. Non inventarlo.
4. Segnala i problemi per capo: "mosso", "buio", "tagliato", "coperto dalle mani",
   "piegato", "più capi sovrapposti".
5. Non descrivere le persone nel video. Se compare un volto, segnala volto_presente
   con i secondi, così il sistema lo sfoca.
6. Non estrarre qui i tag dettagliati: lo fa un passaggio successivo sui fotogrammi.
```

### Esempio di risultato

```json
{
  "capi": [
    {"n": 1, "categoria_vista": "giacca_jeans", "descrizione_breve": "giacca di jeans blu chiaro",
     "lati": [{"lato": "fronte", "inizio_s": 3.0, "fine_s": 5.2, "qualita": 0.9},
              {"lato": "retro", "inizio_s": 6.1, "fine_s": 7.8, "qualita": 0.8}],
     "retro_visibile": true, "problemi": []},
    {"n": 2, "categoria_vista": "t_shirt", "descrizione_breve": "maglietta bianca con scritta",
     "lati": [{"lato": "fronte", "inizio_s": 10.4, "fine_s": 11.0, "qualita": 0.5}],
     "retro_visibile": false, "problemi": ["mosso"]}
  ],
  "volto_presente": [{"inizio_s": 0.0, "fine_s": 2.5}]
}
```

Con qualità sotto 0.6 l’app chiede all’utente di rifare solo quel capo (“La maglietta bianca è venuta mossa: vuoi rifarla?”), invece di salvare dati sbagliati.

### Cose da sistemare prima di aprirlo agli utenti

- Consenso per foto e video; sotto i 14 anni in Italia serve il consenso dei genitori.
- Le immagini dell’armadio non si usano per addestrare nulla e si cancellano quando l’utente toglie il capo.
- Nessun fornitore Google in questa parte (vale la stessa regola sui minori).

## Prompt da dare a Claude per costruire ogni fase

Un prompt per fase, da incollare così com’è in una sessione con il repository aperto. Tutti richiamano le regole fisse del progetto (leggere i file prima, dire cosa si cambia, test, lint e typecheck, fallback a parole chiave intatto). Le fasi corrispondono alla tabella di marcia più sotto.

### Fase 1 — Vocabolari e valutazione

```text
CONTESTO
TrovAI, monorepo: pipeline Python in pipeline/trovai_pipeline, sito Next.js in web/.
Esistono feature_vocabulary (caratteristiche e stili), catalog_product_features,
la vista catalog_search e npm run eval con 51 domande in web/scripts/eval/queries.json.

OBIETTIVO
Preparare i vocabolari chiusi per occasioni, stagione, posizione delle grafiche,
tecnica, stile artistico, colori, macro_categoria e categoria dei soggetti, e una
tabella subject_vocabulary (nome canonico, sinonimi, genitore, origine) per
normalizzare sottocategoria e nome_soggetto.

PRIMA DI SCRIVERE CODICE
Leggi le migrazioni Supabase che creano feature_vocabulary e catalog_search, il
modulo catalog_features della pipeline e gemini.ts. Dimmi in breve cosa cambierai.

COSA FARE
1. Estendi feature_vocabulary con i tipi "occasione", "stagione", "posizione",
   "tecnica", "stile_artistico" senza rompere le righe esistenti. Le righe con
   origin = 'utente' non si toccano.
2. Crea subject_vocabulary con la tassonomia a due livelli chiusi; precarica
   almeno 150 soggetti comuni nell'abbigliamento (animali, fiori, teschi, ecc.).
3. Una funzione unica (Python e TypeScript) che legge le liste dal database e le
   restituisce pronte per prompt e JSON Schema. Nessuna lista scritta a mano nei prompt.
4. Aggiungi a queries.json almeno 30 domande nuove: 10 su occasioni e stili,
   10 su grafiche (soggetto, colore del soggetto, posizione), 10 impossibili
   che devono dare zero risultati e pulsanti di recupero.

VINCOLI
- Valori in snake_case italiano. Messaggi all'utente in italiano semplice.
- Nessun cambiamento al comportamento attuale del sito in questa fase.

TEST E FINE
Test per la funzione delle liste e per la normalizzazione dei sinonimi
("micio" -> gatto). Lancia lint, typecheck, test esistenti e npm run eval:
i numeri attuali (97% precisione primi 5) non devono scendere.
```

### Fase 2 — Triage, stili e occasioni nella pipeline

```text
OBIETTIVO
Aggiungere alla pipeline due passaggi in batch: triage visivo (Prompt 1) e
stili/occasioni (Prompt 3), con output JSON vincolato a schema.

PRIMA DI SCRIVERE CODICE
Leggi come la pipeline salva oggi visual_tags_json in catalog_image_ai_assets e
come catalog_features evita di richiamare il modello su testi già controllati
(catalog_feature_checks). Dimmi cosa cambierai.

COSA FARE
1. Nuove tabelle: catalog_graphics (una riga per grafica: prodotto, foto, box_2d,
   posizione, gruppo_posizione, richiede_analisi_profonda) e
   catalog_product_style (stili e occasioni con punteggio, formalita, calore,
   stagione, non_adatto_a). Ogni riga salva modello, versione del prompt e data.
2. Il modello si chiama tramite un'interfaccia "estrattore_veloce" con
   implementazioni sostituibili (oggi Gemini per sviluppo, domani un fornitore
   ammesso per i minori). Nessun nome di modello scritto nel codice: va in config.
3. Validazione: ogni valore fuori lista viene scartato e contato in un log.
   Confidence sotto 0.6 = valore non salvato.
4. Rifare il passaggio solo se cambiano foto, versione del prompt o liste.
5. Comando: python -m trovai_pipeline.visual_triage --apply [--solo-eval].

ESEMPI DA USARE COME TEST (con risposte del modello finte)
- t-shirt bianca basic -> nessuna grafica, nessuna analisi profonda
- felpa con tigre sulla schiena e logo sul petto -> 2 righe in catalog_graphics
- camicia a quadri -> fantasia quadri, zero grafiche
- valore "blu_elettrico" fuori lista -> scartato e registrato

TEST E FINE
Test unitari con risposte finte, prova reale sul catalogo trovai_eval (100
prodotti), costo stimato per 1.000 prodotti nel riepilogo. Lint, typecheck, test.
```

### Fase 3 — Analisi profonda, ritagli e nuovi vettori

```text
OBIETTIVO
Per le grafiche con richiede_analisi_profonda = true: ritaglio dal box_2d,
analisi con l'estrattore profondo (Prompt 2), salvataggio dei soggetti e due
nuovi vettori: descrizione visiva del prodotto e vettore di ogni ritaglio.

COSA FARE
1. Ritaglio con un margine del 10% attorno al box, lato minimo 256 px; salva il
   ritaglio nello storage con un percorso stabile.
2. Tabella catalog_graphic_subjects: una riga per soggetto di ogni grafica, con
   tassonomia come array text[] (indice GIN), colori come text[], ruolo,
   area_percentuale, contenuto_sensibile. Normalizza i nomi con subject_vocabulary;
   i nomi sconosciuti vanno in una coda subject_review.
3. Serializzazione deterministica in testo (modello nella sezione "Regole senza IA")
   con test di snapshot. Il testo diventa un vettore in una nuova tabella,
   stesso embedding_model e stesse dimensioni del resto.
4. Vettore di ogni ritaglio in catalog_graphic_ai_assets con indice HNSW.
5. Prodotti con contenuto_sensibile diverso da "nessuno" vanno marcati per i
   filtri di sicurezza dei minori.

VINCOLI
Filtra sempre su embedding_model ed embedding_dimensions. Se il modello dei
vettori cambia, i vecchi vettori non si confrontano: si ricalcolano.

TEST E FINE
Test: due grafiche sullo stesso capo restano separate; il gatto nero sul petto
non risponde a "gatto arancione sulla schiena". Lint, typecheck, test, eval.
```

### Fase 4 — Traduttore della domanda e filtri

```text
OBIETTIVO
Estendere extractFilters (web/src/lib/server/gemini.ts) con il Prompt 4: forza
"vincolo"/"preferenza", occasioni, stagione, formalita, calore, soggetti per
livello di tassonomia, colori dei soggetti, posizione, tecnica.

PRIMA DI SCRIVERE CODICE
Leggi gemini.ts, catalog.ts, ranking.ts, search.ts e i loro test. Dimmi cosa
cambierai e come resta intatto il fallback senza Gemini.

COSA FARE
1. Regole prima del modello per i casi semplici (posizioni: "dietro", "sul petto";
   occasioni con parole fisse: "matrimonio", "palestra"). Cache delle domande.
2. In catalog.ts i vincoli sui soggetti diventano un EXISTS su
   catalog_graphic_subjects con soggetto, colore e posizione sulla STESSA riga.
3. Le preferenze non filtrano: in ranking.ts diventano classifiche aggiuntive
   nella Reciprocal Rank Fusion, insieme a descrizione visiva e migliore ritaglio.
4. Occasioni: filtro su punteggio >= soglia in config (partenza 70), regolata con eval.
5. Validazione lato server di ogni valore; fuori lista = ignorato con log.

ESEMPI DA TRASFORMARE IN TEST
Usa le domande della sezione Prompt 4 (gatto arancione sulla schiena, felpa dark
con belva sul petto, vestito verde per matrimonio sotto 150 euro, essere vivente,
colloquio non nero taglia M) con le uscite attese.

TEST E FINE
Lint, typecheck, test, npm run eval con e senza --no-gemini. Nessuna categoria di
domande esistente può peggiorare.
```

### Fase 5 — Domande di recupero a zero risultati

```text
OBIETTIVO
Quando una ricerca dà 0 risultati (o meno di 3), proporre al massimo 3 pulsanti
con varianti già verificate, senza chiamare nessun modello.

COSA FARE
1. Modulo web/src/lib/server/recovery.ts con la tabella dei livelli (0-5) e le
   operazioni per filtro: escludi valore, risali tassonomia, alza prezzo al
   minimo utile. Livello 0 mai toccato (categoria, taglia, genere, esclusioni).
2. Generazione varianti: singole dal livello 5 all'1, poi coppie tra 4 e 5.
   COUNT in parallelo con limite totale di 150 ms; varianti con conteggio >= 1.
3. Ordine: livello più basso, meno filtri cambiati, conteggio più alto.
4. Frasi da modelli fissi in italiano (sezione "Regole senza IA").
5. Il pulsante porta l'insieme di filtri completo; al clic stessa query.
   Conteggio sceso a zero al clic = ricalcolo dei pulsanti.
6. Registra ogni ricerca a zero risultati.

TEST
- "felpa gatto arancione schiena" con catalogo finto: escono le 3 varianti
  dell'esempio nel documento, nell'ordine giusto.
- Nessuna variante tocca mai taglia o "non nero".
- Catalogo senza gatti né felini: messaggio "non abbiamo ancora...", zero pulsanti.
Lint, typecheck, test, eval (le domande impossibili devono restare corrette).
```

### Fase 6 — Armadio virtuale

```text
OBIETTIVO
Modalità "Importa armadio" (video guidato) e "Aggiungi un capo" (1-2 foto) che
portano ogni capo nella stessa pipeline del catalogo (Prompt 5).

COSA FARE
1. Registrazione guidata con segmenti {capo, lato, inizio, fine} salvati dall'app.
2. Fotogramma più nitido per segmento (varianza del Laplaciano), moderazione,
   sfocatura dei volti, scontorno.
3. Riutilizzo dei passaggi delle fasi 2-3 sul capo; tabelle wardrobe_* separate
   dal catalogo, legate all'utente, cancellabili.
4. "Trova simili" da un capo dell'armadio usa vettore del ritaglio + filtri
   di categoria; i pulsanti di recupero valgono anche qui.
5. Foto generate dall'IA solo su richiesta, etichettate, mai usate per cercare.

TEST
Video di prova con 3 capi (uno senza retro, uno mosso): 3 capi salvati, uno con
retro mancante, uno con richiesta di rifare. Lint, typecheck, test.
```

## Esempi completi di come deve rispondere il sito

Ogni esempio mostra cosa filtra (vincoli), cosa ordina (preferenze e vettori) e cosa vede l’utente. Sono anche i casi da tenere nell’eval.

| # | Domanda dell’utente | Vincoli (decidono cosa compare) | Ordine (decide chi sta in alto) | Cosa vede l’utente |
| --- | --- | --- | --- | --- |
| 1 | “felpa nera con tigre arancione e onde blu” | felpa; colore capo nero; soggetto tigre con colore arancione sulla stessa riga; soggetto onde con blu | descrizione visiva, ritagli, testo, parole | La felpa con la tigre in stile giapponese al primo posto, poi altre felpe nere con tigri arancioni |
| 2 | “maglietta con un essere vivente disegnato” | t-shirt; un soggetto con essere\_vivente nella tassonomia | descrizione visiva, ritagli | Magliette con animali, fiori, persone, mescolate per somiglianza |
| 3 | “felpa con gatto arancione sulla schiena” (non esiste) | felpa; gatto arancione; gruppo retro | — | Messaggio “Nessuna felpa con un gatto arancione sulla schiena” + 3 pulsanti verificati (altra zona: 4 · altro colore: 2 · altro felino: 3) |
| 4 | “vestito verde elegante per un matrimonio a luglio, max 150 €” | abito; verde; occasione cerimonia ≥ 70; elegante; prezzo ≤ 150 | calore basso (preferenza), descrizione visiva | Abiti verdi da cerimonia sotto 150 €, i più leggeri in alto. Se zero: pulsanti “altre occasioni” e “fino a 190 €” |
| 5 | “felpa dark con una belva sul petto” | felpa; soggetto con categoria animale; gruppo fronte | colore scuro, stile rock (preferenze); tigre/leone/lupo prima | Felpe con animali sul petto; quelle nere e grigio scuro in alto, ma una blu con un lupo resta visibile |
| 6 | “qualcosa per un colloquio, non nero, taglia M” | occasione colloquio ≥ 70; esclusione nero; taglia M disponibile | formalità, descrizione visiva | Blazer, camicie, pantaloni eleganti in M, nessun capo nero |
| 7 | “t-shirt con una scritta in giapponese” | t-shirt; soggetto testo\_tipografia con lingua giapponese | ritagli, descrizione visiva | Magliette con caratteri giapponesi; la scritta trascritta compare nella scheda |
| 8 | Foto caricata dall’utente di una felpa vista per strada | categoria dedotta dalla foto (felpa) | ritagli (peso maggiore), foto, descrizione visiva | Felpe con la stessa grafica o molto simile; sotto, stessa grafica su altri capi solo con un pulsante “anche su t-shirt” |
| 9 | “Trova simili” su un capo dell’armadio | stessa categoria; taglia dell’utente se salvata | ritaglio della grafica, foto, descrizione visiva | Prodotti in vendita più simili al capo che l’utente possiede |
| 10 | “jeans Levi’s 501 sotto 80 euro” | marca levis; modello 501; prezzo ≤ 80 | parole e attributi (nessun vettore serve) | Tutti i 501 sotto 80 € dal negozio più economico; nessuna chiamata IA se le regole bastano |

### Cosa non deve succedere mai

- Un prodotto che non rispetta un vincolo compare perché “somiglia” (i vettori ordinano soltanto).
- Il sito toglie un filtro da solo senza dirlo.
- Un pulsante di recupero porta a una pagina vuota.
- La felpa con il gatto nero sul petto e una scritta arancione sulla schiena esce per “gatto arancione sulla schiena”.
- A un minorenne compaiono grafiche segnalate come contenuto sensibile, se il filtro di sicurezza è attivo.
- Senza IA disponibile la ricerca smette di funzionare: deve restare il fallback a parole chiave.

## Tabella di marcia

Sei fasi in sequenza, ognuna chiusa da un controllo misurabile su `npm run eval` o sul set oro: si passa alla fase dopo solo se il controllo è superato. Accanto corre il binario di produzione per i minori: il modello dei vettori va scelto prima della fase 3, così il catalogo si ricalcola una volta sola.

Schema (versione testo del disegno nel documento originale):

| Ordine | Fase di sviluppo | Controllo per passare alla successiva | Binario produzione (minori) in parallelo |
| --- | --- | --- | --- |
| 1 | Vocabolari e valutazione | Eval invariato: 97% nei primi 5 | Scegliere il modello dei vettori (Mistral Embed, SigLIP 2) |
| 2 | Triage, stili e occasioni | Set oro: tag corretti sopra soglia | Scegliere fornitori ammessi per gli estrattori (senza Google) |
| 3 | Analisi profonda e vettori | Domande sulle grafiche corrette | Ricalcolo unico dei vettori PRIMA dei ritagli in massa (blocca la fase 3) |
| 4 | Traduttore e filtri | Nessuna categoria dell'eval peggiora | — |
| 5 | Domande di recupero | Nessun pulsante porta al vuoto | — |
| 6 | Armadio virtuale | Lancio pubblico | Verifica legale: minori, GDPR, consenso (blocca il lancio) |

Le frecce tratteggiate a destra sono il lavoro per uscire da Google: il ricalcolo dei vettori blocca la fase 3, la verifica legale blocca il lancio. Le date dipendono dal tempo che hai a disposizione: le fasi sono in ordine, non in scala.

### Fase 1 — Vocabolari e valutazione

- [ ] Estendere `feature_vocabulary` con occasioni, stagione, posizioni, tecniche, stili artistici
- [ ] Creare `subject_vocabulary` con almeno 150 soggetti e i loro sinonimi
- [ ] Funzione unica che legge le liste per prompt e schemi JSON (Python e TypeScript)
- [ ] Aggiungere 30 domande all’eval (10 occasioni e stili, 10 grafiche, 10 impossibili)
- [ ] Binario produzione: confrontare con `npm run eval` i modelli di vettori open-source

* **Controllo:** eval invariato (97% nei primi 5, 100% impossibili corrette)

### Fase 2 — Triage, stili e occasioni

- [ ] Tabelle `catalog_graphics` e `catalog_product_style`, con modello e versione del prompt su ogni riga
- [ ] Interfaccia “estrattore veloce” con fornitore scelto da config
- [ ] Prompt 1 e Prompt 3 in batch, con validazione e scarto dei valori fuori lista
- [ ] Impronta delle foto per non analizzare due volte la stessa immagine
- [ ] Set oro: 300 prodotti etichettati a mano, misura per campo
- [ ] Misurare la quota di prodotti che chiede l’analisi profonda (atteso 20-30%)
- [ ] Binario produzione: scegliere i fornitori ammessi per gli estrattori

* **Controllo:** tag corretti sul set oro sopra la soglia decisa (proposta: 90% per colore e posizione, 85% per stili e occasioni)

### Fase 3 — Analisi profonda e vettori

- [ ] Binario produzione: ricalcolare tutti i vettori con il modello scelto, prima dei ritagli
- [ ] Ritaglio delle grafiche dal `box_2d`, salvato nello storage
- [ ] Prompt 2 in batch solo dove serve; `catalog_graphic_subjects` con una riga per soggetto
- [ ] Normalizzazione dei nomi e coda di revisione dei soggetti nuovi
- [ ] Testo fisso dai tag e terzo vettore “descrizione visiva”
- [ ] Vettore di ogni ritaglio con indice HNSW
- [ ] Marcatura dei contenuti sensibili per il filtro dei minori

* **Controllo:** le 10 domande sulle grafiche dell’eval danno l’atteso nei primi 5

### Fase 4 — Traduttore e filtri

- [ ] Estendere `extractFilters` con il Prompt 4 e la forza vincolo/preferenza
- [ ] Regole e cache prima del modello
- [ ] `EXISTS` su `catalog_graphic_subjects` per soggetto, colore e posizione sulla stessa riga
- [ ] Preferenze, descrizione visiva e ritagli come nuove classifiche nella RRF
- [ ] Soglia delle occasioni in config, regolata con l’eval
- [ ] Chip dei filtri capiti e “perché lo vedi” nell’interfaccia

* **Controllo:** nessuna categoria dell’eval peggiora, con e senza `--no-gemini`

### Fase 5 — Domande di recupero

- [ ] Modulo `recovery.ts` con livelli dei filtri e operazioni (escludi, risali, alza prezzo)
- [ ] Conteggi in parallelo con limite di 150 ms
- [ ] Frasi fisse in italiano e pulsanti con l’insieme di filtri completo
- [ ] Ricalcolo se al clic il conteggio è sceso a zero
- [ ] Registro delle ricerche a zero risultati e pagina “ti avvisiamo quando arriva”

* **Controllo:** nessun pulsante porta a una pagina vuota; impossibili ancora corrette al 100%

### Fase 6 — Armadio virtuale

- [ ] Modalità “Aggiungi un capo” (1-2 foto), poi “Importa armadio” (video guidato)
- [ ] Scelta del fotogramma più nitido, moderazione, sfocatura volti, scontorno
- [ ] Stessa pipeline del catalogo su tabelle `wardrobe_*` separate e cancellabili
- [ ] “Trova simili” dai capi dell’armadio
- [ ] Foto in stile negozio generate dall’IA solo su richiesta ed etichettate
- [ ] Binario produzione: verifica legale (minori, GDPR, consenso dei genitori sotto i 14 anni, informativa)

* **Controllo prima del lancio:** verifica legale chiusa e nessun fornitore Google nel servizio per gli utenti

## Consigli aggiuntivi per perfezionare il funzionamento

In ordine di impatto stimato, dal più alto.

1. **Analizzare ogni foto una volta sola.** In un comparatore lo stesso prodotto compare in molti negozi con la stessa foto. Un’impronta dell’immagine (hash percettivo) riconosce le foto uguali o quasi: si analizza la prima, le altre ereditano tag e vettori. Può tagliare buona parte del costo di estrazione.
2. **Colori misurati, non solo nominati.** Dopo lo scontorno, il codice calcola i colori dominanti dai pixel (spazio colore LAB). Il modello dà i nomi, i pixel danno i valori. Così “rosa antico” può trovare tonalità vicine anche se un negozio lo chiama “cipria”, e si evitano errori del modello sul colore.
3. **Un set “oro” etichettato a mano.** L’eval di oggi misura la ricerca. Serve anche una misura dell’estrazione: 300 prodotti con tag scritti a mano, e per ogni campo quante volte il modello ha ragione. Senza questo non si sa se un cambio di modello o di prompt peggiora i tag.
4. **Versione di prompt e modello su ogni riga.** Quando cambi un prompt rifai solo le righe vecchie, non tutto il catalogo. Serve anche per tornare indietro.
5. **Una piccola pagina di revisione.** Tre code: tag a bassa confidenza, nomi di soggetti nuovi, grafiche segnalate come sensibili. Dieci minuti al giorno bastano per tenere puliti i vocabolari nelle prime settimane.
6. **Rilevatore dedicato per i riquadri, se serve.** Il formato `box_2d` 0-1000 è una convenzione di Gemini; non tutti i modelli sono precisi sui riquadri. Se il fornitore scelto per la produzione sbaglia i ritagli, un rilevatore open-source a vocabolario aperto (es. OWLv2 o Grounding DINO) ospitato da noi fa solo quel lavoro, bene e a costo basso.
7. **Mostrare i filtri capiti come chip modificabili.** Dopo la ricerca: “felpa · gatto · arancione · schiena”. L’utente toglie un chip con un tocco. Completa i pulsanti di recupero e rende chiaro cosa il sito ha capito.
8. **“Perché lo vedi” su ogni prodotto.** `ranking.ts` produce già un punteggio spiegabile: mostrare 2-3 motivi (“tigre arancione sulla schiena · serigrafia · streetwear”) aumenta la fiducia e aiuta a trovare errori.
9. **Filtro di sicurezza per i minori.** Il campo `contenuto_sensibile` del Prompt 2 alimenta un filtro attivo per gli account sotto i 18 anni. È anche un argomento forte verso negozi e genitori.
10. **Usare le ricerche a zero risultati.** Il registro dice cosa cercano gli utenti e il catalogo non ha: è la lista dei negozi da aggiungere nei programmi di affiliazione e dei soggetti da aggiungere ai vocabolari.
11. **Regolare le soglie con i dati veri.** Soglie di occasione, confidence e pesi partono da valori ragionevoli (70, 0.6) e poi si regolano su eval, clic e acquisti tramite affiliazione, non a sensazione.
12. **Batch e cache per i costi.** Tutto il catalogo in batch notturno (le API batch costano circa la metà); prompt di sistema fisso all’inizio per sfruttare la cache dei prompt; cache delle domande più frequenti nel traduttore.
13. **Tempi di risposta.** Obiettivo indicativo: traduttore sotto 300 ms (con cache sotto 20 ms), ricerca completa sotto 1 secondo, pulsanti di recupero sotto 150 ms. Misurarli dalla prima versione.

## Punti della chat da verificare prima di decidere

Non li ho controllati sulle pagine ufficiali: vanno verificati prima di sceglierli o di metterli in un preventivo.

| Affermazione della chat | Problema | Cosa fare |
| --- | --- | --- |
| Gemini per triage, posizioni, stili e traduttore in produzione | Vietato per un’app usata da minori (decisione del 4/12/2026) | Usarlo solo per sviluppo ed eval; in produzione un fornitore ammesso o un modello nostro |
| Prezzi di “GPT-6.3 Astra” (8 $ / 40 $ per milione di token) e di “GPT Image 2.6” | Nomi e prezzi non verificati qui | Controllare il listino ufficiale del fornitore |
| Analisi video a circa 0,004 $ al minuto | Non torna con il prezzo per token citato: a 8 $ per milione, 0,004 $ pagano circa 500 token, mentre un minuto di video di solito ne richiede decine di migliaia | Ricalcolare sul listino; con la registrazione guidata il problema sparisce quasi del tutto |
| “Riduce del 90% il mosso”, “precisione del 100%” | Numeri senza fonte | Misurarli sul catalogo di prova |
| Il triage risolve il 70-80% del catalogo | Stima plausibile ma non misurata | Misurarla nella fase 2 su `trovai_eval` |
| “Fallback morbido” che toglie i filtri | Contro la regola del progetto | Sostituito dalle domande di recupero verificate |
| Pesi 80/20 e 70/30 tra vettori | Superati: si usa già la Reciprocal Rank Fusion | Aggiungere classifiche alla fusione, non pesi fissi |
| “Gemini 4 Neon (o 2.5/3 Pro)” | La chat stessa non è sicura del modello | Irrilevante se in produzione non si usa Google |
