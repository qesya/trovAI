## Occasioni d'uso

Gli stili ampi (elegante, sportivo, outdoor, streetwear) servono per le domande generiche ("qualcosa di elegante"). Per le richieste precise ci sono le **occasioni**: per cosa è fatto un prodotto (trekking, palestra, matrimonio, cena di lavoro, uscita con amici...).

**La lista** sta nel database (tabella feature_vocabulary, tipo "occasione"): si aggiungono occasioni senza toccare il codice. Ognuna ha una voce più generale:
- matrimonio → cerimonia → elegante
- cena di lavoro, colloquio → ufficio → elegante
- sci → montagna → outdoor; trekking, campeggio → outdoor
- palestra, corsa, calcio, tennis, yoga, ciclismo, nuoto → sportivo
- uscita con amici, mare, viaggio, casa, tempo libero: nessuno stile ampio

**Chi assegna le occasioni (pipeline):**
1. Gemini legge titolo, descrizione e tag della foto e sceglie dalla lista tutte le occasioni per cui il prodotto è davvero fatto, anche più di una (un tappetino è da palestra e da yoga). Regole severe: una ciabatta non è mai da trekking; la voce generale (cerimonia) solo se il prodotto va bene per tutte le sue sotto-voci. Rilegge solo se cambiano testo, foto o lista.
2. Controllo con i vettori: per ogni occasione con almeno 5 prodotti, la foto di ogni prodotto si confronta con quelle degli altri. Un prodotto molto lontano da tutti viene riletto da Gemini con una sola domanda ("è davvero da trekking?"); se no, il tag viene tolto. Solo vettori dello stesso modello e dimensioni. I vettori non filtrano mai sul sito.

**Sul sito:**
- Formale e informale sono separati: "cena di lavoro" è formale, "aperitivo con amici" è informale. "Serata" da sola non vuol dire elegante.
- L'occasione è un filtro e comprende le sue sotto-voci (chi cerca "cerimonia" vede anche i capi da matrimonio). Lo stile ampio che la contiene non filtra a parte.
- I risultati escono in tre gruppi, sempre in quest'ordine:
  1. i prodotti dell'occasione chiesta;
  2. sotto, sempre, quelli di un'occasione più generale (un capo da cerimonia va bene per un matrimonio);
  3. in fondo, solo se in tutto sono meno di 5, quelli dello stile ampio (elegante, outdoor, sportivo), mai uno stile escluso.
- Avvisi:
  - nessun prodotto esatto: "Non ho trovato articoli per un matrimonio: ti mostro quelli per una cerimonia e, sotto, altri capi in stile elegante."
  - pochi prodotti: "Per una cerimonia ho trovato solo 1 articolo adatto: sotto trovi altri capi in stile elegante."
- Prezzo, taglia, colore ed esclusioni valgono per tutti i gruppi.
- Senza Gemini le parole delle occasioni ("trekking", "palestra", "matrimonio") si capiscono lo stesso.

## Negazioni di occasioni e stili

- Un'occasione negata esclude solo quell'occasione e le sue sotto-voci: "giacca non da cerimonia" toglie cerimonia e matrimonio, non tutto l'elegante. Quando una parola nomina sia un'occasione sia uno stile ("cerimonia", "trekking", "corsa"), vale l'occasione: "scarpe sportive ma non da corsa" tiene lo sportivo.
- Uno stile negato toglie anche le sue occasioni: "felpa non sportiva" toglie palestra, corsa, calcio, yoga...
- Tranne l'occasione chiesta: "giacca non elegante per l'ufficio" cerca capi da ufficio non eleganti, e non risale mai all'elegante.
- Negazioni riconosciute anche se lontane: "tranne quelle da calcio", "evita le cose da mare", "senza stile sportivo", "che non sia da sci".
- I prodotti senza tag occasione non vengono tolti da un'esclusione.

## Risultati della valutazione (13 novembre 2026)

Dopo le occasioni: precisione nei primi 5 al 98% (descrittive 91%, +5 punti), 0 risposte sbagliate, 0 vuoti per errore; esatte, attributi, impossibili e colori al 100%. "Outfit da montagna" ora mostra solo capi da montagna (piumini, berretti, guanti, Nuptse, Birch Hiker).
