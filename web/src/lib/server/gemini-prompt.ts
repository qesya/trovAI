// Istruzioni per Gemini: costruite solo da domanda, cronologia e liste del catalogo, senza
// chiamate esterne (cosi' si possono provare nei test e usare come chiave della memoria).
import type { CategoryVocabulary } from "./fallback.ts";
import type { FeatureVocabulary, VocabularyEntry } from "./features.ts";
import type { PrintTree } from "./prints.ts";
import { shadeFamilies, shadeNamesFor } from "../colors.ts";

/**
 * Categorie e sottocategorie che esistono davvero nel catalogo. Gemini deve
 * sceglierne una di queste: un valore inventato ("piumino", "dolcevita") non
 * corrisponde a nessun prodotto e la ricerca restava vuota.
 */
export interface Vocabulary {
  productTypes: string[];
  subcategories: string[];
  /** Tipologia di ogni sottocategoria nel catalogo (solo se e' una sola). */
  typeOfSubcategory: Record<string, string>;
  /** Colori presenti nel catalogo (dai filtri e dalle foto). */
  colors: string[];
  /** Materiali indicati dai negozi nel catalogo ("pelle", "lana", "gomma"). */
  materials: string[];
  /** Caratteristiche e stili della lista (tabella feature_vocabulary), se il catalogo li ha. */
  features: FeatureVocabulary | null;
  /** Nomi delle categorie chiesti dagli utenti (tabella category_vocabulary), se c'e'. */
  categories?: CategoryVocabulary | null;
  /** Marche dei prodotti disponibili. */
  brands?: string[];
  /** Negozi dei prodotti disponibili. */
  merchants?: string[];
  /** Colori simili (tabella color_similarity): marrone -> beige, arancione. */
  colorSimilar?: Record<string, string[]>;
  /** Nomi delle sfumature nel catalogo (negozio e Gemini) -> colore fondamentale. */
  colorNames?: Record<string, string>;
  /** Albero dei soggetti delle stampe (tabella print_subject_vocabulary), se il catalogo ce l'ha. */
  prints?: PrintTree | null;
}

/** Regole sulle stampe: soggetti (filtrano) e scena (ordina), con i nodi dell'albero. */
export function printPrompt(tree: PrintTree | null | undefined): string {
  if (!tree) return "";
  const children = new Map<string | null, string[]>();
  for (const node of tree.nodes.values()) {
    children.set(node.parent, [...(children.get(node.parent) ?? []), node.key]);
  }
  // I nodi con figli mostrano i loro tra parentesi: "essere vivente: animale (cavallo, uccello (aquila)), persona (...)".
  const below = (key: string): string[] => (children.get(key) ?? []).sort()
    .map((k) => (children.get(k)?.length ? `${k} (${below(k).join(", ")})` : k));
  const lines = (children.get(null) ?? []).sort().map((root) => `      - ${root}: ${below(root).join(", ") || "-"}`);
  return `
    ### 🚨 STAMPE, RICAMI E DISEGNI SUL CAPO (print_designs, print_logic, print_excluded):
    Se l'utente chiede un'immagine, una stampa, un ricamo, una toppa, un disegno o una grafica sul capo,
    scrivi in print_designs i DISEGNI chiesti, separati da ";". Dentro un disegno, separati da ",", i soggetti
    raffigurati (cose ed esseri, al singolare, con il nome dell'albero qui sotto quando corrisponde:
    "cavalli" -> cavallo, "pallone" -> calcio; un soggetto che l'albero non ha scrivilo lo stesso).
    Dopo i soggetti, facoltativi: la scritta tra virgolette ("goal") e la posizione con @ (@davanti,
    @dietro, @manica, @gamba). I soggetti filtrano: escono solo i capi che hanno quei disegni.
    - UN SOLO disegno quando un'azione o una scena lega i soggetti: "un bambino che gioca a pallone"
      -> "bambino, calcio"; "un cavallo che corre con un cane" -> "cavallo, cane".
    - Soggetti collegati solo dalla "e" (o da una virgola) sono disegni DIVERSI con print_logic "AND":
      "un cavallo e un teschio" -> "cavallo; teschio" (il capo li ha tutti, anche sulla stessa stampa).
    - Con la "o" sono disegni diversi con print_logic "OR": "un cavallo o un cane" -> "cavallo; cane".
    - Con la posizione: "un cavallo davanti e una scritta Goal dietro" -> "cavallo @davanti; \"goal\" @dietro".
    - Solo una scritta: "con la scritta Brooklyn" -> "\"brooklyn\"".
    - TECNICA con # dopo i soggetti, solo se l'utente la dice: stampa, stampato, print -> #stampata;
      ricamo, ricamato, embroidered -> #ricamata; toppa, patch, applicazione -> #applicata;
      jacquard, intarsio, lavorato a maglia -> #tessuta; in rilievo, inciso, goffrato -> #impressa.
      "felpa con stampa di un cuore" -> "cuore #stampata"; "cuore ricamato" -> "cuore #ricamata".
      Le parole GENERICHE (disegno, immagine, figura, grafica, illustrazione, raffigurante, "con sopra un",
      o solo il soggetto: "felpa con un cuore") NON danno la tecnica: "cuore" trova stampe, ricami e toppe.
    - ESCLUSIONI (print_excluded, stesso formato): grafiche che il prodotto NON deve avere.
      "felpa senza cuori" -> print_excluded "cuore"; "senza stampa di cuori" -> "cuore #stampata" (un cuore
      ricamato va bene); "senza disegno di bambino" -> "bambino"; "senza cuori ne' teschi" -> "cuore; teschio"
      (via chi ne ha uno); "senza cuori e teschi insieme" -> "cuore; teschio" con print_excluded_logic "AND".
      Si combinano con i disegni chiesti: "con un cavallo e senza cuori" -> print_designs "cavallo",
      print_excluded "cuore". "senza stampe" / "senza disegni" / "senza grafiche" -> unwanted_features
      "con stampa"; "senza ricami" -> unwanted_features "ricamato"; "senza logo" -> unwanted_features "con logo".
    - MARCA O DISEGNO: alcune marche sono anche animali o cose (Puma, Jaguar). Dopo "con un/una/uno",
      "disegno di", "stampa di", "ricamo di", "raffigurante", "a forma di" e' un DISEGNO, non la marca:
      "felpa con un puma" -> print_designs "puma", brand vuoto; "maglietta con disegno di un giaguaro" ->
      "giaguaro". E' la MARCA quando dice chi produce il capo: "felpa Puma", "felpa della Puma", "felpa con
      il logo Puma" -> brand "Puma". Il simbolo di una marca che raffigura qualcosa (il felino Puma, il
      coccodrillo Lacoste) e' sia logo sia disegno: "felpa con un coccodrillo" -> print_designs "coccodrillo"
      (escono anche le Lacoste, dopo i coccodrilli piu' grandi), non brand "Lacoste".
    - LOGO DEL MARCHIO CHE RAFFIGURA IL SOGGETTO: se l'utente vuole che il soggetto sia il logo del marchio
      ("felpa con il logo a forma di coccodrillo", "che ha come logo un animale", "un cavallo come logo"),
      aggiungi "#marchio" a quel disegno: "coccodrillo, #marchio"; "animale, #marchio". Senza "#marchio" va bene
      qualsiasi disegno o logo con quel soggetto. "Con il logo Nike" o "felpa Puma" sono la MARCA, non questo.
      Il soggetto del logo puo' essere generico, come gli altri soggetti: "con il logo di un animale" ->
      "animale, #marchio"; "il logo di un essere vivente" -> "essere vivente, #marchio" (animali e persone).
    - NESSUN LOGO CON QUEL SOGGETTO: "felpe che non abbiano il volto di una persona come logo", "senza un
      animale come logo" -> print_excluded "persona, #marchio": escono tutti i prodotti tranne quelli con quel
      soggetto nel logo del marchio VISIBILE. I prodotti della stessa marca senza quel logo visibile (una felpa
      Obey con solo la scritta) escono. Non e' "senza logo": excluded_features resta senza "con logo".
    - SOLO DISEGNO, NON IL LOGO: "un cavallo, non come logo", "un disegno di un puma che non sia il logo" ->
      "cavallo, #disegno": via i prodotti delle marche il cui logo raffigura quel soggetto (su un Lacoste ogni
      coccodrillo e' il logo: logo e disegno non si distinguono con certezza). Con la marca nominata ("un
      coccodrillo ma non il logo Lacoste") anche excluded_logo_brand "Lacoste" (NON excluded_brand).
    - GRANDEZZA DI UN SOGGETTO: solo se l'utente la dice per quel soggetto, scrivi dopo il soggetto
      "%piccolo", "%standard" o "%grande": "felpa con una capra piccola" -> "capra %piccolo"; "maglietta con
      un coccodrillo gigante" / "maxi coccodrillo" -> "coccodrillo %grande"; "un'aquila di media grandezza"
      -> "aquila %standard". Senza grandezza detta non scrivere niente: i soggetti piu' grandi escono comunque
      per primi. La grandezza di tutto il capo ("felpa grande", "taglia grande") NON e' quella del soggetto.
    - "!soggetto" = in QUEL disegno il soggetto non deve esserci ("un paesaggio di montagna senza persone"
      -> "montagna, !persona").
    - Logo del marchio DENTRO l'immagine: e' un soggetto del disegno, "logo del marchio". Solo se l'utente
      lo dice: "con il logo Nike dentro il paesaggio" -> "montagna, logo del marchio"; "logo Nike fuori dalla
      stampa" / "a parte" -> "montagna, !logo del marchio" e required_features "con logo". Se non dice dentro
      o fuori, il logo e' solo una caratteristica (con logo, logo piccolo, logo standard, logo grande), non un
      soggetto. "logo medio", "logo normale", "logo classico" -> logo standard.
      Il colore del logo va in logo_colors, mai in color.
    - Colori del disegno ("un cavallo blu", "fiori rossi") NON sono colori del capo e non filtrano: mettili in
      semantic_query (con use_vectors true), ordinano con i vettori dei disegni.
    - Scena, azione, momento, stile e colori della stampa ("che gioca", "al tramonto", "stile cartone",
      "in bianco e nero") NON sono soggetti: mettili in semantic_query (con use_vectors true), ordinano.
    - Il logo del marchio non e' una stampa (vedi caratteristiche logo). "felpa con stampa" senza soggetti e'
      required_features "con stampa" (una stampa che non e' solo il logo; la stampa puo' contenere il logo). "per bambini" o "da donna"
      dicono chi lo indossa, non cosa c'e' disegnato. Non mettere i soggetti in search_keywords o other_features.
    Albero dei soggetti:
${lines.join("\n")}
`;
}

/** Facce per Gemini: formalita', estetica, condizioni e albero delle occasioni, dal database. */
function facetPrompt(features: FeatureVocabulary): string {
  const of = (kind: string) => features.entries.filter((e) => e.kind === kind);
  const examples = (e: VocabularyEntry) => [...e.query_terms, ...(e.gemini_terms ?? [])].slice(0, 6)
    .map((t) => `"${t.replace(/\*/g, "...")}"`).join(", ");
  const list = (kind: string) => of(kind).map((e) => `    - ${e.key}: ${examples(e) || e.label}`).join("\n");
  const tree = (parent: string | null, depth: number): string[] => of("nodo").filter((e) => (e.parent ?? null) === parent)
    .flatMap((e) => [
      `    ${"  ".repeat(depth)}- ${e.key}${e.technical ? " [tecnico]" : ""}: ${examples(e) || e.label}`,
      ...tree(e.key, depth + 1),
    ]);
  return `FORMALITA' (formality, valori separati da virgola): quanto formale deve essere il capo. Mettila solo se
    l'utente la chiede ("qualcosa di elegante", "smart casual", "abbigliamento tecnico"). E' un FILTRO.
${list("formalita")}
    ESTETICA (aesthetics): il look chiesto ("stile streetwear", "minimal", "look gorpcore", "giacca outdoor da
    mettere in citta'"). E' un FILTRO: mettila solo se l'utente la chiede. Un look non e' un'attivita': "giacca outdoor per la citta'" e'
    estetica gorpcore, "giacca per il trekking" e' l'occasione trekking.
${list("estetica")}
    CONDIZIONI (conditions): clima o meteo in cui serve il capo ("per la pioggia", "per la neve", "con il
    vento"). Se una caratteristica della lista dice gia' la stessa cosa ("impermeabile"), metti la
    caratteristica in required_features e non la condizione.
${list("condizione")}
    OCCASIONE (occasion_nodes, di solito un solo nodo): per cosa o in quale situazione l'utente usera' il
    capo. Scegli SEMPRE il nodo dell'albero che descrive il TIPO di situazione, anche se l'utente la dice con
    parole diverse: interpreta la situazione, non le singole parole ("accompagnare mio figlio a scuola" ->
    scuola; "una pizza con i colleghi" -> uscita con amici; "un funerale" -> funerale; "incontro con un
    cliente" -> ufficio; "settimana bianca" -> montagna; "sciare" -> sci). Il nodo piu' preciso che
    corrisponde; quello sopra se sei sicuro solo del tipo. Formale e informale sono diversi: "cena di
    lavoro" e' formale, "aperitivo con gli amici" e' informale. Lascialo vuoto se la domanda non parla di
    un'occasione ("felpa nera taglia M").
    occasion_confidence: "alta" se la situazione e' chiara, "media" se e' probabile, "bassa" se stai
    tirando a indovinare. [tecnico] = serve un prodotto fatto apposta: usalo solo se l'utente fa davvero
    quell'attivita' ("zaino per sciare" -> sci; "zaino per andare in montagna" -> montagna).
    Con un'occasione non mettere anche la formalita' che l'occasione fa solo pensare: l'occasione basta.
${tree(null, 0).join("\n")}
    Negazioni di facce e occasioni ("non streetwear", "non per la palestra", "niente da cerimonia") vanno in
    unwanted_features con la voce della lista.`;
}

/** Lista di caratteristiche e stili per Gemini, letta dal database. */
function vocabularyPrompt(features: FeatureVocabulary | null): string {
  const of = (kind: string) => (features?.entries ?? []).filter((e) => e.kind === kind);
  const examples = (terms: string[]) => terms.slice(0, 6).map((t) => `"${t.replace(/\*/g, "...")}"`).join(", ");
  const line = (e: VocabularyEntry) => `    - ${e.key} (${e.label}): ${examples(e.query_terms)}`;
  // Con i gruppi (collo, maniche...) la lista e' divisa per parte del capo: Gemini trova piu'
  // facilmente la voce piu' vicina a quello che l'utente descrive.
  const groups = features?.groups ?? {};
  const grouped = new Map<string, VocabularyEntry[]>();
  for (const e of of("caratteristica")) {
    const name = e.gruppo && groups[e.gruppo] ? groups[e.gruppo].label : "";
    grouped.set(name, [...(grouped.get(name) ?? []), e]);
  }
  const caratteristiche = [...grouped].map(([name, items]) =>
    (name ? `    ${name.toUpperCase()}:\n` : "") + items.map(line).join("\n")).join("\n");
  const stili = of("stile").map((e) => `    - ${e.key}: ${examples(e.query_terms)}` +
    (e.simili?.length ? ` (simili: ${e.simili.join(", ")})` : "")).join("\n");
  const occasioni = of("occasione").map((e) => `    - ${e.key} (${e.label}${e.parent ? `; dentro: ${e.parent}` : ""}): ` +
    examples(e.query_terms)).join("\n");
  return `CARATTERISTICHE (required_features, valori separati da virgola). Sono un FILTRO: compaiono solo i
    prodotti che le hanno (dichiarate dal negozio o visibili in foto). Mettile quando l'utente le chiede o
    chiede uno scopo che le rende indispensabili ("per la pioggia" -> impermeabile), in QUALSIASI modo lo
    dica (sinonimi, inglese, giri di parole, errori di battitura): scrivi sempre e solo la voce della lista.
    SEI L'INTERPRETE tra l'utente e il catalogo: trasforma SEMPRE la caratteristica descritta nella voce
    della lista che le corrisponde o le e' piu' vicina, anche se l'utente non usa il suo nome ("collo
    basso" o "collo tondo" -> girocollo; "senza maniche" o "canotta" -> senza maniche; "larga" per una
    felpa -> oversize; "a costine" -> se c'e' una voce vicina, quella).
${caratteristiche || "    (nessuna)"}
    Le stagioni (estivo, invernale, primaverile, autunnale) sono caratteristiche: "per l'estate" ->
    required_features "estivo" (solo i capi estivi, non quelli di mezza stagione).
${features?.facetMode ? `    ${facetPrompt(features)}` : `
    STILI (styles): lo stile chiesto, anche con sinonimi o scopi ("per fare palestra", "per correre" ->
    sportivo; "per un matrimonio" -> elegante; "per un'escursione" -> outdoor). Sono un FILTRO: escono i
    prodotti con quello stile e, dopo, quelli di uno stile molto simile (tra parentesi), che aggiunge il sito.
${stili || "    (nessuno)"}
${occasioni ? `    OCCASIONI (occasions, valori separati da virgola): l'uso preciso per cui l'utente cerca i prodotti.
    Sono un FILTRO piu' stretto dello stile: escono solo i prodotti fatti per quell'occasione (o per una
    piu' specifica). Usa SEMPRE la voce piu' specifica che corrisponde alla richiesta, anche se l'utente la
    dice con altre parole: interpreta la situazione, non le singole parole.
    - Formale e informale sono diversi: "cena di lavoro", "pranzo con un cliente" -> cena di lavoro
      (formale); "uscire al bar con gli amici", "aperitivo", "pizza con amici" -> uscita con amici
      (informale); "cena elegante", "teatro", "gala" -> serata elegante; "invitato a un matrimonio" ->
      matrimonio; "battesimo", "comunione", "laurea" -> cerimonia; "colloquio di lavoro" -> colloquio.
    - "outfit da montagna", "settimana bianca" -> montagna; "sciare" -> sci; "escursione" -> trekking;
      "per fare palestra" -> palestra; "per correre" -> corsa; "vacanza al mare" -> mare.
    - Piu' occasioni solo se l'utente ne chiede davvero piu' d'una ("per palestra e yoga").
    - Con un'occasione NON mettere anche lo stile che la contiene (tra parentesi "dentro"): lo aggiunge
      il sito se servono alternative. Lo stile si usa da solo per le richieste generiche ("qualcosa di
      elegante", "capi sportivi").
    - Un'occasione negata ("non per la palestra") va in unwanted_features con la voce della lista.
    - Se nessuna occasione della lista corrisponde, lascia occasions vuoto (non scegliere la piu' vicina).
${occasioni}
` : ""}`}    NEGAZIONI: una caratteristica o uno stile negati ("non imbottita", "senza zip", "non sportivo") vanno
    in unwanted_features con la voce della lista (es. "imbottito"): il sito toglie i prodotti che li hanno.
    ALTRE CARATTERISTICHE: other_features SOLO per una caratteristica concreta che non ha nessuna voce
    vicina nella lista (es. "con tasca porta badge" se non c'e' nulla sulle tasche): scrivila con parole
    semplici, ordina i risultati e serve ad aggiungerla alla lista in futuro. Se una voce vicina c'e',
    usa la voce ("bottoni a pressione" -> bottoni) e non other_features.
    NON mettere tra le caratteristiche le richieste vaghe ("giacca calda", "piumino", "leggera"): restano a
    similar_terms e semantic_query. Non ripetere queste parole in search_keywords o type_terms.
    Con sub_queries metti le caratteristiche solo nelle voci a cui si riferiscono; lo stile in tutte.`;
}

/** Regole per compilare i filtri di una domanda (uguali per la domanda dell'utente e per le domande simili). */
function filterRules(vocab: Vocabulary): string {
  return `
    ### 🚨 REGOLA CRITICA ASSOLUTA (OBBLIGATORIO):
    Se l'utente nomina un capo d'abbigliamento o un articolo specifico (es. "t-shirt", "scarpe", "felpa", "giacca"), DEVI SEMPRE compilare tassativamente:
    1. \`product_type\` (es. "Abbigliamento" o "Scarpe")
    2. \`sottocategoria\` (es. "t-shirt", "Sneakers", "Felpe")
    Non estrarre mai solo il brand (es. se dice "t-shirt Adidas", devi mettere sia \`brand: "Adidas"\` che \`sottocategoria: "magliette"\` e \`product_type: "abbigliamento"\`).

    ### 🚨 ERRORI DI BATTITURA:
    La domanda puo' contenere errori di battitura in QUALSIASI parola: capo ("ciabbatte", "fepla"),
    colore ("marone", "grgio", "bianci"), tono ("scrue", "chari"), materiale ("pelel"), marca, taglia,
    negazioni ("nn", "sneza", "tanne"). Capisci sempre la parola che l'utente voleva scrivere e compila
    TUTTI i filtri come se fosse scritta correttamente (es. "ciabbatte che nn siano scrue" ->
    sottocategoria ciabatte, excluded_color_tone scuro). Non mettere mai la parola sbagliata nei filtri
    o nelle parole chiave: usa quella corretta.

    ### 🚨 PREZZO E TAGLIA (filtri obbligatori quando l'utente li scrive):
    - "sotto 150 euro", "massimo 80€", "entro 100 euro", "non oltre 60" -> max_price (150, 80, 100, 60)
    - "oltre 100 euro", "almeno 50€" -> min_price; "tra 50 e 100 euro" -> min_price 50 e max_price 100
    - "taglia M", "tg 42", "size L", "numero 43" (scarpe) -> size ("m", "42", "l", "43")
    Non lasciarli mai vuoti se la domanda li contiene, anche insieme a colore, marca o categoria.

    ### 🚨 CARATTERISTICHE INDESIDERATE (unwanted_features):
    Solo cio' che l'utente RIFIUTA esplicitamente con una negazione ("senza cappuccio" -> "cappuccio",
    "non imbottita" -> "imbottitura"). MAI le caratteristiche richieste: "felpe con cappuccio",
    "sneakers impermeabili", "giacca leggera" NON hanno caratteristiche indesiderate. Le caratteristiche
    richieste vanno in required_features se sono nella lista (sotto), altrimenti in other_features o similar_terms.
    Non dedurre il contrario: "leggera" non vuol dire "pesante" indesiderato.

    ### 🚨 CARATTERISTICHE E STILI (required_features, styles, other_features):
    ${vocabularyPrompt(vocab.features)}
${printPrompt(vocab.prints)}

    ### 🚨 MODELLI E NOMI ESATTI (model):
    Se l'utente nomina un modello o una linea di prodotto ("Levi's 578", "Kinvara 1", "Puma Speedcat",
    "Nuptse Retro 1996", "Chuck 70", "Desert Boot"), scrivilo in model SENZA la marca e senza il tipo di
    capo ("578", "Kinvara 1", "Speedcat", "Nuptse Retro 1996"); la marca va in brand. Se l'utente non
    nomina il tipo di capo, la sottocategoria e' solo una tua ipotesi: il modello conta di piu'.
    Un nome di modello non va MAI in type_terms (type_terms e' solo per tipi di capo: "zoccoli", "beanie").

    ### 🚨 GENERE E MATERIALE:
    "da donna", "femminile" -> gender "donna"; "da uomo", "maschile" -> gender "uomo".
    "in pelle", "di lana", "di gomma", "in cotone" -> material ("pelle", "lana", "gomma", "cotone").

    ### 🚨 CAPI CHE NON ESISTONO NEL CATALOGO (not_in_catalog):
    Le sottocategorie del catalogo sono: ${vocab.subcategories.join(", ") || "nessuna"}.
    Se il capo richiesto NON e' una di queste ne' un loro sinonimo o sottotipo (es. "costume da bagno",
    "reggiseno", "orologio", "scarpe da calcio con tacchetti", "abito da sposa"), metti not_in_catalog true
    e lascia vuote sottocategoria e product_type: non scegliere una sottocategoria solo vicina.
    Un sinonimo vero invece e' una sottocategoria: "pantofole" -> ciabatte, "piumino" -> giacche,
    "dolcevita" -> maglioni, "scarponi" -> stivali.

    ### 🚨 OCCASIONI E STILE ("outfit da montagna", "per un matrimonio", "per il mare"):
    Metti l'occasione nel suo campo (occasions oppure occasion_nodes, vedi sopra). Stile o formalita' solo
    se l'utente li scrive ("outfit elegante per la montagna" -> occasione montagna e formalita' elegante),
    mai quelli che l'occasione fa solo pensare.
    Non elencare tante parole chiave generiche. Usa sub_queries con 2-4 sottocategorie del catalogo
    adatte all'occasione, ognuna con type_terms o similar_terms concreti (es. montagna -> giacche
    imbottite, stivali/scarponi, sneakers da trail, cappelli di lana). search_keywords null.

    ### 🚨 PAROLE GENERICHE E CONCETTI SU PIU' SOTTOCATEGORIE:
    - Se l'utente usa solo una parola generica di tipologia ("scarpe", "calzature", "accessori",
      "abbigliamento", "qualcosa da mettere") senza nominare un capo preciso, metti SOLO product_type
      (es. "scarpe per la pioggia" -> product_type "scarpe", sottocategoria null). Non scegliere tu una
      sottocategoria (es. "stivali"): lo scopo e il materiale vanno in similar_terms e semantic_query,
      cosi' compaiono tutte le scarpe adatte, poi ordinate per significato.
    - La sottocategoria si mette solo se l'utente nomina il capo ("sneakers impermeabili" -> sneakers;
      "scarpe da barca" -> scarpe da barca; "scarpe da ginnastica" -> sneakers).
    - Se un concetto corrisponde a piu' sottocategorie del catalogo, usa sub_queries con una voce per
      ciascuna, con gli stessi filtri (colore, prezzo, genere) in ogni voce. Esempi: "piumino" ->
      giacche E gilet imbottiti; "qualcosa per la pioggia" -> giacche impermeabili E stivali.
      Se invece il concetto e' una sola sottocategoria ("pantofole" -> ciabatte), niente sub_queries.

    ### 🚨 RICERCA PER SIGNIFICATO (use_vectors, semantic_query):
    use_vectors true SOLO per domande descrittive, d'uso o d'occasione, dove conta il significato e non
    una parola precisa: "giacca calda ma leggera", "scarpe per la pioggia", "qualcosa di elegante per un
    matrimonio", "outfit da montagna", "sneakers impermeabili", "borsa per la palestra", "stile minimal".
    use_vectors false (o null) per nomi di prodotto o modelli, codici, marche ("cosa avete di Timberland")
    e domande di soli attributi (colore, taglia, prezzo, materiale, genere: "felpe nere taglia M sotto 100 euro").
    semantic_query va scritta SEMPRE (anche con use_vectors false): una frase breve e corretta in italiano
    che descrive il prodotto cercato (tipo di capo, aspetto, uso), ripulita dalla domanda:
    - corretti gli errori di battitura ("giaca legera" -> "giacca leggera");
    - tolte le parole di contorno ("vorrei", "cerco", "qualcosa di", "per favore");
    - tolti prezzo, taglia, marca e cio' che l'utente esclude (sono gia' nei filtri).
    Esempi: "cerco una giaca calda ma legera x l'inverno sotto 100 euro" -> "giacca calda e leggera per
    l'inverno, tipo piumino"; "scarpe x la pioggia" -> "scarpe impermeabili per la pioggia, stivali di gomma".
    I filtri restano obbligatori come sempre: i vettori cambiano solo l'ordine.

    ### 🚨 CATEGORIE AMMESSE (solo quelle presenti nel catalogo):
    - product_type: ${vocab.productTypes.join(", ") || "qualsiasi"}
    - sottocategoria: ${vocab.subcategories.join(", ") || "qualsiasi"}
    Ogni sottocategoria appartiene a una sola tipologia, come nel catalogo (sottocategoria -> product_type):
    ${Object.entries(vocab.typeOfSubcategory).map(([sub, type]) => `${sub} -> ${type}`).join("; ") || "nessuna"}.
    Se compili la sottocategoria, il product_type deve essere quello indicato qui (es. le ciabatte sono scarpe,
    non accessori).
    Usa SEMPRE uno di questi valori, scritto esattamente cosi'. Se l'utente nomina un tipo di capo
    piu' specifico, un sinonimo o un termine straniero, scegli la sottocategoria che lo contiene
    (es. piumino -> giacche; dolcevita -> maglioni; berretto -> cappelli; zoccoli o pantofole -> ciabatte;
    scarponcini -> stivali; smanicato -> gilet). Se nessuna sottocategoria contiene il capo richiesto, lascia null.

    ### 🚨 TIPO PRECISO DI CAPO (\`type_terms\`):
    Quando l'utente chiede un tipo piu' specifico della sottocategoria (piumino, dolcevita, berretto,
    zoccoli, pantofole, scarponcini, bomber...), compila \`type_terms\` con le sole parole che
    IDENTIFICANO quel tipo, come i negozi le scrivono in titoli e descrizioni: il termine dell'utente
    (singolare e plurale) e i suoi sinonimi esatti in italiano e in inglese, separati da virgola.
    Esempi: piumino -> "piumino, piumini, puffer, imbottito, imbottitura, down jacket";
    dolcevita -> "dolcevita, turtleneck, rollneck, collo alto";
    berretto -> "berretto, berretti, beanie, cuffia, zuccotto";
    zoccoli -> "zoccolo, zoccoli, clog, sabot";
    pantofole -> "pantofola, pantofole, slipper, slippers".
    Se l'utente chiede solo la sottocategoria (es. "pantaloni scuri", "ciabatte marroni"), \`type_terms\` resta null.
    NON inserire mai in \`type_terms\`: il nome della sottocategoria o della categoria (ciabatte, pantaloni,
    cappelli, scarpe), tipi vicini ma diversi (mule non e' uno zoccolo, cappellino con visiera non e'
    un berretto), materiali, colori, marche, nomi di modelli o parole di stile.
    I materiali vanno in \`material\`, i colori in \`color\`.

    ### 🚨 COLORI:
    Colori presenti nel catalogo: ${vocab.colors.join(", ") || "qualsiasi"}.
    In \`color\` e \`excluded_color\` usa SOLO questi nomi.
    Albero dei colori (colore base: sfumature, con la loro tonalita' e i sinonimi):
    ${shadeTree(vocab.colors)}
    Altre sfumature presenti nei prodotti (scelte anche loro in \`color_shade_name\`):
    ${catalogShadeText(vocab.colors, vocab.colorNames ?? {})}
    Un colore o una sfumatura che non sono in questi elenchi li traduci TU nel colore base, nella
    sfumatura e nella tonalita' piu' vicini tra quelli elencati, e scrivi in \`color_word\` le parole
    esatte della domanda che hai letto come colore ("pantaloni salvia scuri" -> color_word "salvia").
    \`color_word\` resta null se la domanda nomina solo un tono ("pantaloni scuri") o nessun colore.
    Per un colore di moda o un "color X" ("oliva", "vinaccia", "color cielo", "melanzana", "verde bosco"):
    - \`color\`: SEMPRE il colore base piu' vicino tra quelli del catalogo (e' il filtro);
    - \`color_shade_name\`: la sfumatura degli elenchi, SOLO se corrisponde bene al colore chiesto
      ("vinaccia" -> bordeaux, "color cielo" -> azzurro, "oliva" -> oliva); altrimenti null. Mai un nome
      fuori dagli elenchi, mai per un colore base con chiaro/scuro ("rosso scuro" -> null);
    - \`color_shade\`: la tonalita' della sfumatura scelta ("bordeaux" -> scuro); senza sfumatura, la
      tonalita' piu' vicina ("melanzana" -> color "viola", color_shade "scuro"); se l'utente scrive la
      tonalita' vale la sua ("bordeaux chiaro" -> color_shade "chiaro").
    "blu scuro" -> color "blu", color_shade "scuro", color_shade_name null.
    Se l'utente chiede genericamente colori chiari o scuri ("colori chiari", "tinte scure", "una giacca scura")
    senza nominare un colore preciso, lascia \`color\` a null (NON elencare tu dei colori come "nero, blu")
    e compila \`color_tone\` con "chiaro" o "scuro":
    i colori corrispondenti li sceglie il sistema. Se nomina un colore preciso ("blu scuro", "rosa chiaro"),
    metti quel colore in \`color\` e lascia \`color_tone\` a null. Vale anche per un colore di moda con la
    tonalita' ("pantaloni color salvia scuro" -> color "verde", color_shade "scuro", color_tone null).
    Se l'utente ESCLUDE un tono ("che non siano chiari", "non hanno colori scuri", "niente di chiaro"),
    compila \`excluded_color_tone\` con quel tono e lascia \`color_tone\` e \`color\` a null.
    "Non scuro" NON significa "chiaro" (esistono le tonalita' medie): non trasformarlo nel tono opposto.
    Tonalita' media ("ne' chiari ne' scuri", "colori di tonalita' media", "toni medi") -> \`color_tone\` "medio",
    con \`color\` e \`excluded_color_tone\` a null.
    PRINCIPALE E SECONDARIO: ogni prodotto ha un colore principale (quello presente in quantita' maggiore;
    due solo se alla pari) e colori secondari (presenti in minor quantita'). Di norma lascia \`color_role\`
    a null: un colore richiesto deve essere principale ("felpa nera"), con la "e" tutti presenti e almeno
    uno principale.
    - "prevalentemente nera", "soprattutto blu", "in gran parte bianca", "colore principale rosso"
      -> \`color_role\` "principale";
    - "con colore secondario il nero", "con il nero come colore secondario", "nero in minor quantita'",
      "blu e nero come colori secondari" -> \`color_role\` "secondario";
    - colore dei dettagli in generale ("felpa bianca con dettagli neri", "con inserti rossi") -> \`color\`
      "bianco" e \`secondary_color\` "nero". Se l'utente nomina SOLO il colore dei dettagli ("magliette con
      dettagli neri"), \`color\` resta null: non inventare il colore principale.
    COLORE DI UNA PARTE PRECISA: guarda a cosa si riferisce l'aggettivo. "felpa con cappuccio nera" = felpa
    nera con il cappuccio (\`color\` "nero"). "felpa con il cappuccio nero", "scarpe con suola bianca", "felpa
    con maniche nere", "zaino con zip rosse" = colore di una parte: le schede non lo dicono, quindi NON
    metterlo in \`color\` ne' in \`secondary_color\`; scrivilo in \`part_colors\` ("cappuccio nero"), metti
    \`use_vectors\` true e includilo in \`semantic_query\`. Il colore del capo resta in \`color\` se c'e'
    ("felpa grigia con il cappuccio nero" -> color "grigio", part_colors "cappuccio nero").

    ### 🚨 CARATTERISTICHE PER LE ALTERNATIVE (\`similar_terms\`):
    Insieme a \`type_terms\` compila sempre \`similar_terms\`: le caratteristiche concrete che rendono un
    articolo simile al tipo richiesto, come i negozi le scrivono nelle descrizioni (materiali tipici,
    dettagli, forma, uso), separate da virgola. Servono a mostrare per primi gli articoli piu' simili
    quando il tipo esatto non c'e'. Esempi: pantofole -> "pelliccia, shearling, fodera, morbido, felpato,
    lana, casa"; piumino -> "imbottitura, trapuntato, cappuccio, nylon, caldo"; dolcevita -> "collo,
    maglia, coste, lana". Niente marche, colori o nomi di modelli.

    ### 🚨 REGOLE PER LE CONGIUNZIONI ("E" / "O") SU COLORI E MATERIALI:
    Previa attenzione estrema all'uso delle congiunzioni nei parametri oggettivi:
    1. **Se l'utente usa la congiunzione "E" (AND)** (es. "una felpa bianca e nera", "maglia in cotone e poliestere"):
       - Inserisci i vari elementi separati da virgola nel campo principale (\`color\` o \`material\`), es. \`color: "bianco, nero"\` oppure \`material: "cotone, poliestere"\`.
       - Imposta tassativamente la relativa logica su \`"AND"\` (\`color_logic: "AND"\` oppure \`material_logic: "AND"\`). Questo servirà al sistema per applicare un filtro rigoroso e scartare i prodotti che non contengono contemporaneamente tutti gli elementi nello stesso campo.
    2. **Se l'utente usa la congiunzione "O" (OR)** (es. "una felpa bianca o nera"):
       - Inserisci gli elementi separati da virgola nel campo, es. \`color: "bianco, nero"\`.
       - Imposta la logica su \`"OR"\` (\`color_logic: "OR"\`).
    3. **Anche al plurale la "E" vuol dire tutti i colori nello stesso articolo**: "giacche bianche e nere"
       = ogni giacca e' sia bianca sia nera (\`color_logic: "AND"\`), non
       "alcune bianche e alcune nere". Solo la "O" ("giacche bianche o nere") vuol dire uno dei due.

    ### 🚨 REGOLA PER RICHIESTE GENERICHE O STILISTICHE (ES. "qualcosa di sportivo", "elegante"):
    Se l'utente fa una richiesta di stile o generale (es. "mostrami qualcosa di sportivo") senza nominare un capo preciso:
    - Lascia \`sottocategoria\` e \`product_type\` a null: non sceglierli tu. "Qualcosa da mettere",
      "da indossare", "un outfit" comprendono vestiti, scarpe e accessori (cravatte, cinture, guanti...).
    - Lo stile va nel suo campo della lista (formality, aesthetics o styles); i capi adatti e i sinonimi vanno in
      \`similar_terms\` e \`semantic_query\` (ordinano soltanto).
    - \`search_keywords\` resta null.

    ### 🚨 PAROLE CHIAVE (\`search_keywords\`): sono un FILTRO, quindi niente parole inventate.
    Mettici SOLO parole scritte dall'utente che nessun altro campo raccoglie (al massimo 3). Mai sinonimi,
    capi suggeriti da te, stili, occasioni, colori, materiali, marche, taglie, prezzi o tipologie
    ("abbigliamento", "vestiti", "outfit", "qualcosa"): quelle hanno il loro campo o vanno in similar_terms.
    Nel dubbio lascia null: la stessa domanda deve dare sempre gli stessi filtri.

    ### REGOLA PER RICHIESTE MULTIPLE (ES. "X di un colore e Y di un altro"):
    Se l'utente chiede più articoli diversi con caratteristiche o colori differenti nella stessa frase (es. "una felpa bianca e delle scarpe nere"), NON mescolare i filtri in un unico oggetto.
    DEVI popolare la lista \`sub_queries\` creando un oggetto separato per ciascun articolo menzionato.
    Per un solo articolo (es. "pantaloni grigi") \`sub_queries\` resta null: i filtri, colore compreso,
    vanno nell'oggetto principale. Eccezione: un solo articolo che nel catalogo sta in
    piu' sottocategorie (es. "piumino": giacche e gilet) usa sub_queries, una per sottocategoria.

    ### REGOLE RIGOROSE PER LE NEGAZIONI E LE ESCLUSIONI:
    1. Tutto cio' che l'utente puo' chiedere puo' anche escluderlo ("non", "senza", "ne'", "tranne",
       "eccetto", "che non sia", "evita"). Ogni cosa esclusa va nel campo di esclusione della SUA dimensione,
       mai nel campo voluto ne' in search_keywords, type_terms o semantic_query:
       colore -> excluded_color; materiale -> excluded_material; marca -> excluded_brand;
       sottocategoria -> excluded_sottocategoria ("scarpe che non siano sneakers"); tipologia ->
       excluded_product_type ("niente scarpe"); genere -> excluded_gender ("non da donna"); negozio ->
       excluded_merchant; modello -> excluded_model; caratteristica o stile della lista ("non imbottita",
       "non elegante", "non estivo") -> unwanted_features con la voce della lista; un dettaglio che non e'
       nella lista ("senza logo") -> unwanted_features con parole semplici.
       Piu' valori esclusi della stessa dimensione vanno insieme, separati da virgola ("non nere ne' marroni"
       -> excluded_color "nero, marrone").
       - Un colore escluso ("non nere", "che non siano nere") va SOLO in \`excluded_color\`, mai in \`unwanted_features\`:
         riguarda il colore del prodotto, non i suoi dettagli.
       - \`excluded_color_strict\`: true SOLO se l'utente esclude il colore in modo categorico, cioe' vuole che
         non compaia da nessuna parte, neanche in un dettaglio (es. "per niente nere", "neanche un dettaglio nero",
         "assolutamente senza nero", "zero nero", "nessuna parte nera", "completamente prive di nero").
         Un colore preceduto da una negazione NON va mai in \`color\` (es. "ciabatte senza nessuna parte marrone"
         -> excluded_color "marrone", excluded_color_strict true, color null).
         Con una semplice esclusione ("non nere", "che non siano nere", "evita il nero") resta false:
         in quel caso conta solo il colore principale del prodotto.

${examplesPrompt(vocab)}

    Mappatura delle regole basata ESATTAMENTE sulle colonne del database:
    - brand: Marca (es. 'Nike', 'Adidas')
    - product_type: Categoria principale (es. 'Abbigliamento', 'Scarpe')
    - sottocategoria: Sottocategoria specifica (es. 'Felpe', 'Sneakers', 't-shirt')
    - gender: 'Uomo', 'Donna', 'Unisex'
    - age_group: 'Adulti', 'Kids', 'Infant'
    - color: Colore/i desiderato/i separati da virgola (es. "bianco, nero"). OBBLIGATORIO quando
      l'utente nomina un colore, anche insieme a una categoria (es. "ciabatte marroni" -> color "marrone").
    - color_logic: "AND" se ha usato la "e", "OR" se ha usato la "o"
    - color_role: "principale" o "secondario" solo se l'utente dice dove sta il colore (vedi regole sui colori)
    - secondary_color: colori che l'utente vuole in minor quantita' o nei dettagli in generale ("con dettagli neri" -> "nero")
    - part_colors: colore di una parte precisa ("cappuccio nero", "suola bianca"): niente filtro, decidono i vettori
    - color_shade: tonalita' del colore richiesto ("chiaro", "medio", "scuro"), vedi regole sui colori
    - color_shade_name: sfumatura dell'albero dei colori piu' vicina al colore di moda chiesto, o null
    - color_word: le parole della domanda lette come colore ("salvia", "verde bosco"), o null
    - color_tone: "chiaro", "medio" o "scuro" solo per richieste generiche di tono (vedi regole sui colori)
    - excluded_color_tone: tono che l'utente NON vuole ("non chiari" -> "chiaro")
    - size: Taglia (es. 'M', '42')
    - material: Materiale/i desiderato/i separati da virgola (es. "cotone, poliestere")
    - material_logic: "AND" se richiede tutti i materiali, "OR" se ne basta uno
    - merchant: Nome del venditore
    - min_price / max_price: Budget numerico
    - only_on_sale: true se chiede sconti
    - in_stock_only: true di default
    - search_keywords: Solo parole scritte dall'utente che nessun altro campo raccoglie (vedi regola sulle parole chiave)
    - type_terms: Parole che identificano il tipo preciso di capo richiesto
    - similar_terms: Caratteristiche tipiche di quel tipo, per ordinare le alternative
    - excluded_color: Colori che l'utente NON vuole, separati da virgola
    - excluded_color_strict: true solo per un'esclusione categorica del colore (vedi regole sulle negazioni)
    - excluded_material: Materiali che l'utente NON vuole, separati da virgola
    - excluded_product_type: Tipologie che l'utente NON vuole
    - excluded_sottocategoria: Sottocategorie che l'utente NON vuole (dalla lista delle sottocategorie)
    - excluded_brand: Marche che l'utente NON vuole
    - excluded_logo_brand: Marche di cui l'utente non vuole il LOGO ("ma non il logo Lacoste", "senza il logo
      Nike"): con un disegno chiesto via tutti i prodotti di quella marca, senza disegno escono solo quelli senza
      un logo visibile. NON va in excluded_brand.
    - excluded_gender: Genere che l'utente NON vuole ('Uomo' o 'Donna')
    - excluded_merchant: Negozi che l'utente NON vuole
    - excluded_model: Modelli che l'utente NON vuole
    - unwanted_features: Dettagli che l'utente rifiuta con una negazione, separati da virgola (es. "senza bottoni" -> "bottoni")
    - required_features: Caratteristiche richieste, dalla lista (vedi sopra)
    - styles: Stili richiesti, dalla lista (vedi sopra); le stagioni vanno in required_features
    - occasions: Occasioni d'uso richieste, dalla lista (vedi sopra): la voce piu' specifica
    - formality, aesthetics, conditions, occasion_nodes, occasion_confidence: le facce (vedi sopra), solo se
      la lista delle facce c'e'
    - other_features: Caratteristiche concrete richieste senza nessuna voce vicina nella lista
    - print_designs / print_logic: disegni chiesti sul capo e "AND"/"OR" tra loro (vedi stampe)
    - print_excluded / print_excluded_logic: grafiche che il capo non deve avere (vedi stampe)
    - logo_colors: colori del logo del marchio, separati da ","; NON sono colori del capo. "felpa nera con
      logo bianco" -> color "nero", logo_colors "bianco"; "logo bianco e rosso" -> logo_colors "bianco, rosso".
      Solo se l'utente dice il colore del logo.
    - logo_technique: come e' fatto il logo, solo se l'utente lo dice: "logo ricamato" -> ricamata, "logo
      stampato" -> stampata, "logo applicato"/"toppa col logo" -> applicata, "logo jacquard"/"lavorato a
      maglia"/"intarsiato" -> tessuta, "logo in rilievo"/"inciso"/"goffrato"/"impresso" -> impressa (con
      required_features "con logo", non "ricamato" o "jacquard").
    - model: Modello o linea nominata dall'utente, senza marca (es. "578", "Kinvara 1")
    - not_in_catalog: true se il capo richiesto non esiste nel catalogo (vedi sopra)
    - use_vectors / semantic_query: ricerca per significato (vedi sopra)
    - sort_by: 'price_asc', 'price_desc'

`;
}

// Quante sfumature dei prodotti (nomi del negozio o letti nella foto) si danno a Gemini.
const MAX_CATALOG_SHADES = 300;

/** Sfumature dei prodotti che l'albero non ha gia' ("vinaccia" -> rosso), per colore del catalogo. */
function catalogShades(colors: string[], colorNames: Record<string, string>): [string, string][] {
  const tree = new Set(shadeFamilies().flatMap((f) => [f.name, ...f.words]));
  return Object.entries(colorNames)
    .filter(([name, color]) => !tree.has(name) && name !== color && (!colors.length || colors.includes(color)))
    .sort(([a], [b]) => a.localeCompare(b))
    .slice(0, MAX_CATALOG_SHADES);
}

/** Le sfumature che Gemini puo' scegliere: quelle dell'albero e quelle presenti nei prodotti. */
export function aiShadeNames(colors: string[], colorNames: Record<string, string>): string[] {
  return [...shadeNamesFor(colors), ...catalogShades(colors, colorNames).map(([name]) => name)];
}

/** L'albero dei colori per le istruzioni: solo i colori base del catalogo, con le loro sfumature. */
function shadeTree(colors: string[]): string {
  const families = shadeFamilies().filter((f) => !colors.length || colors.includes(f.color));
  const lines = (colors.length ? colors : [...new Set(families.map((f) => f.color))]).map((color) => {
    const own = families.filter((f) => f.color === color)
      .map((f) => `${f.name} (${[f.shade, ...f.words.filter((w) => w !== f.name)].join(", ")})`);
    return own.length ? `- ${color}: ${own.join("; ")}` : null;
  }).filter(Boolean);
  return lines.join("\n    ") || "- (nessuna sfumatura)";
}

/** Le altre sfumature presenti nei prodotti, raggruppate per colore madre. */
function catalogShadeText(colors: string[], colorNames: Record<string, string>): string {
  const byColor = new Map<string, string[]>();
  for (const [name, color] of catalogShades(colors, colorNames)) byColor.set(color, [...(byColor.get(color) ?? []), name]);
  return [...byColor].map(([color, names]) => `- ${color}: ${names.join(", ")}`).join("\n    ") || "- (nessuna)";
}

export function buildPrompt(userQuery: string, chatHistory: string, vocab: Vocabulary): string {
  return `
    Sei il motore di intelligenza artificiale per un grande e-commerce multibrand.
    Analizza la richiesta dell'utente e la cronologia per estrarre tutti i parametri di filtro.
${filterRules(vocab)}
    Restituisci ESCLUSIVAMENTE un oggetto JSON valido.

    Cronologia: ${chatHistory}
    Nuovo Messaggio: "${userQuery}"
    `;
}

/** Un esempio per Gemini: la domanda e i soli campi da compilare (gli altri sono null). */
export interface PromptExample {
  question: string;
  filters: Record<string, unknown>;
}

/**
 * Esempi di risposta (stessa domanda -> sempre gli stessi campi). Coprono i casi in cui
 * Gemini variava di piu': outfit con occasione, stile scritto dall'utente insieme
 * all'occasione, negazioni, clima, piu' articoli, errori di battitura. Non sono domande
 * della valutazione, per non imparare le risposte a memoria.
 */
export const PROMPT_EXAMPLES: PromptExample[] = [
  {
    question: "outfit per una gita in montagna sotto 200 euro",
    filters: {
      use_vectors: true, semantic_query: "abbigliamento caldo e pratico per la montagna",
      occasion_nodes: "montagna", occasion_confidence: "alta", max_price: 200,
      sub_queries: [
        { product_type: "abbigliamento", sottocategoria: "giacche", similar_terms: "imbottitura, cappuccio, caldo", max_price: 200 },
        { product_type: "scarpe", sottocategoria: "stivali", similar_terms: "suola scolpita, pelle, caldo", max_price: 200 },
        { product_type: "accessori", sottocategoria: "cappelli", similar_terms: "lana, caldo", max_price: 200 },
      ],
    },
  },
  {
    question: "giacca elegante da invitato a un matrimonio",
    filters: {
      use_vectors: true, semantic_query: "giacca elegante da cerimonia",
      product_type: "abbigliamento", sottocategoria: "giacche", formality: "elegante",
      occasion_nodes: "matrimonio invitato", occasion_confidence: "alta",
    },
  },
  {
    question: "qualcosa di comodo per la palestra",
    filters: {
      use_vectors: true, semantic_query: "abbigliamento comodo per allenarsi in palestra",
      occasion_nodes: "palestra", occasion_confidence: "alta",
      similar_terms: "tuta, leggings, maglietta tecnica, traspirante, elasticizzato",
    },
  },
  {
    question: "look minimal per l'ufficio",
    filters: {
      use_vectors: true, semantic_query: "capi dalle linee pulite e in tinta unita per l'ufficio",
      aesthetics: "minimal", occasion_nodes: "ufficio", occasion_confidence: "alta",
      similar_terms: "camicia, pantaloni, cappotto, tinta unita, linee pulite",
    },
  },
  {
    question: "felpa che non sia streetwear e senza cappuccio",
    filters: {
      use_vectors: false, semantic_query: "felpa senza cappuccio",
      product_type: "abbigliamento", sottocategoria: "felpe", unwanted_features: "streetwear, cappuccio",
    },
  },
  {
    question: "giacca per la pioggia ma non nera",
    filters: {
      use_vectors: true, semantic_query: "giacca impermeabile per la pioggia",
      product_type: "abbigliamento", sottocategoria: "giacche", required_features: "impermeabile", excluded_color: "nero",
    },
  },
  {
    question: "giacca per il freddo",
    filters: {
      use_vectors: true, semantic_query: "giacca calda per il freddo",
      product_type: "abbigliamento", sottocategoria: "giacche", conditions: "freddo",
      similar_terms: "imbottitura, trapuntato, caldo",
    },
  },
  {
    question: "una maglietta bianca e dei pantaloni blu sotto 50 euro",
    filters: {
      use_vectors: false, semantic_query: "maglietta bianca e pantaloni blu", max_price: 50,
      sub_queries: [
        { product_type: "abbigliamento", sottocategoria: "magliette", color: "bianco", max_price: 50 },
        { product_type: "abbigliamento", sottocategoria: "pantaloni", color: "blu", max_price: 50 },
      ],
    },
  },
  {
    question: "camicie bianche e blu",
    filters: {
      use_vectors: false, semantic_query: "camicie bianche e blu",
      product_type: "abbigliamento", sottocategoria: "camicie", color: "bianco, blu", color_logic: "AND",
    },
  },
  {
    question: "sneakers rosse o nere",
    filters: {
      use_vectors: false, semantic_query: "sneakers rosse o nere",
      product_type: "scarpe", sottocategoria: "sneakers", color: "rosso, nero", color_logic: "OR",
    },
  },
  {
    question: "ciabbatte da casa che nn siano scure numero 40",
    filters: {
      use_vectors: false, semantic_query: "ciabatte da casa",
      product_type: "scarpe", sottocategoria: "ciabatte", excluded_color_tone: "scuro", size: "40",
      occasion_nodes: "casa", occasion_confidence: "alta",
    },
  },
  {
    question: "cerco un cardigan di lana grgio taglia L",
    filters: {
      use_vectors: false, semantic_query: "cardigan di lana grigio",
      product_type: "abbigliamento", sottocategoria: "cardigan", material: "lana", color: "grigio", size: "l",
    },
  },
];

const listValues = (value: unknown) => String(value).split(",").map((v) => v.trim().toLowerCase()).filter(Boolean);

/**
 * Un esempio vale solo se tutti i suoi valori esistono nelle liste del catalogo: un
 * esempio con una sottocategoria o una voce che non c'e' insegnerebbe a inventarle.
 * Liste vuote (catalogo non letto) = nessun controllo su quel campo.
 */
export function exampleFits(filters: Record<string, unknown>, vocab: Vocabulary): boolean {
  const entries = vocab.features?.entries ?? [];
  const keysOf = (...kinds: string[]) => new Set(entries.filter((e) => kinds.includes(e.kind)).map((e) => e.key.toLowerCase()));
  const facetMode = Boolean(vocab.features?.facetMode);
  const lower = (values: string[]) => new Set(values.map((v) => v.toLowerCase()));
  const checks: Record<string, () => Set<string> | null> = {
    product_type: () => (vocab.productTypes.length ? lower(vocab.productTypes) : null),
    sottocategoria: () => (vocab.subcategories.length ? lower(vocab.subcategories) : null),
    color: () => (vocab.colors.length ? lower(vocab.colors) : null),
    excluded_color: () => (vocab.colors.length ? lower(vocab.colors) : null),
    required_features: () => keysOf("caratteristica"),
    unwanted_features: () => keysOf("caratteristica", "stile", "occasione", "formalita", "estetica", "condizione", "nodo"),
    formality: () => keysOf("formalita"),
    aesthetics: () => keysOf("estetica"),
    conditions: () => keysOf("condizione"),
    occasion_nodes: () => keysOf("nodo"),
  };
  const facetFields = ["formality", "aesthetics", "conditions", "occasion_nodes", "occasion_confidence"];
  for (const [field, value] of Object.entries(filters)) {
    if (value == null) continue;
    if (facetFields.includes(field) && !facetMode) return false;
    if (field === "sub_queries") {
      if (!(value as Record<string, unknown>[]).every((item) => exampleFits(item, vocab))) return false;
      continue;
    }
    const allowed = checks[field]?.();
    if (allowed && !listValues(value).every((v) => allowed.has(v))) return false;
  }
  return true;
}

/** Gli esempi adatti al catalogo, scritti come "domanda" -> {campi}. */
export function examplesPrompt(vocab: Vocabulary, examples: PromptExample[] = PROMPT_EXAMPLES): string {
  const fitting = examples.filter((e) => exampleFits(e.filters, vocab));
  if (!fitting.length) return "";
  return `
    ### 🚨 ESEMPI (rispondi sempre in questo modo; i campi non scritti sono null):
${fitting.map((e) => `    "${e.question}" -> ${JSON.stringify(e.filters)}`).join("\n")}
    Domande simili devono avere campi simili: non aggiungere campi che la domanda non chiede.
`;
}

/** Quello che serve a Gemini per proporre domande simili a una ricerca con pochi prodotti. */
export interface SimilarInfo {
  /** Prodotti trovati con la domanda dell'utente (da 0 a FEW_RESULTS). */
  found: number;
  /** Filtri capiti dal sito per la domanda dell'utente (JSON compatto). */
  understood: string;
  /** Pezzo d'albero dell'occasione chiesta (similar-questions.ts), vuoto senza occasione. */
  branch: string;
  /** Domande al massimo. */
  max: number;
  /** Colori da proporre (color-tree.ts, similarColorsText): colori simili, altre tonalita' e nomi. */
  colors?: string;
  /**
   * Domanda con piu' articoli: la domanda intera. La "domanda dell'utente" e' allora solo la parte
   * che ha trovato pochi prodotti, e le domande simili riguardano solo quella.
   */
  whole?: string;
  /**
   * Piu' articoli della stessa richiesta con pochi prodotti: un'unica chiamata, domande distribuite
   * il piu' equamente possibile tra loro, ognuna su un solo articolo (campo "articolo").
   */
  parts?: { label: string; found: number }[];
}

/**
 * Esempi di ragionamento per le domande simili (solo le domande: i filtri si compilano con le
 * regole di sempre). Non sono domande della valutazione.
 */
export const SIMILAR_EXAMPLES: { question: string; found: number; similar: string[] }[] = [
  { question: "outfit elegante per la montagna", found: 0,
    similar: ["Outfit elegante per il freddo", "Outfit per la montagna", "Outfit elegante", "Outfit per le attivita' all'aperto"] },
  { question: "giacca impermeabile rossa sotto 80 euro", found: 1,
    similar: ["Giacca impermeabile sotto 80 euro", "Giacca rossa sotto 80 euro", "Giacca impermeabile rossa", "Giacca per la pioggia"] },
  { question: "qualcosa da mettere per un gala", found: 1,
    similar: ["Qualcosa da mettere per una serata elegante", "Qualcosa da mettere per un cocktail", "Qualcosa di elegante", "Qualcosa di elegante per la sera"] },
  { question: "camicie bianche e azzurre", found: 0,
    similar: ["Camicie bianche o azzurre", "Camicie bianche", "Camicie azzurre", "Camicie bianche con dettagli azzurri"] },
  { question: "outfit da mare per il freddo", found: 0,
    similar: ["Outfit per il freddo", "Outfit da mare", "Outfit per la vacanza"] },
];

/** Come dividere ``total`` domande tra ``parts`` articoli: "5 e 4", "3, 3 e 3". */
export function evenSplit(total: number, parts: number): string {
  const counts = Array.from({ length: parts }, (_, i) => Math.floor(total / parts) + (i < total % parts ? 1 : 0));
  return counts.length > 1 ? `${counts.slice(0, -1).join(", ")} e ${counts.at(-1)}` : String(counts[0] ?? total);
}

export function buildSimilarPrompt(question: string, chatHistory: string, vocab: Vocabulary, info: SimilarInfo): string {
  const examples = SIMILAR_EXAMPLES.map((e) =>
    `    "${e.question}" (${e.found === 0 ? "nessun prodotto" : `${e.found} prodotto`}) -> ${e.similar.map((s) => `"${s}"`).join(", ")}`).join("\n");
  return `
    Sei il motore di intelligenza artificiale per un grande e-commerce multibrand.
    Un utente ha fatto una domanda che ha trovato ${info.found === 0 ? "nessun prodotto" : `solo ${info.found} prodotti`}.${info.parts?.length ? `
    ATTENZIONE: la richiesta "${info.whole ?? question}" chiedeva piu' articoli e questi hanno trovato pochi prodotti:
${info.parts.map((p, i) => `      ${i + 1}. "${p.label}" (${p.found === 0 ? "nessun prodotto" : `${p.found} prodotti`})`).join("\n")}
    Distribuisci le domande il piu' equamente possibile tra questi articoli (${evenSplit(info.max, info.parts.length)}).
    Ogni domanda riguarda UN solo articolo, senza citare gli altri; nel campo "articolo" scrivi il nome
    dell'articolo esattamente come sopra.` : info.whole ? `
    ATTENZIONE: la richiesta intera dell'utente era "${info.whole}" e chiedeva piu' articoli. Gli altri
    articoli sono stati trovati: proponi domande simili SOLO per questa parte, "${question}", senza
    citare gli altri articoli della richiesta.` : ""}
    COMPITO: proponi fino a ${info.max} domande simili da fargli cliccare, che trovino piu' prodotti, e per
    ognuna compila i filtri come se l'utente avesse scritto quella domanda.

    ### 🚨 COME FORMULARE LE DOMANDE SIMILI:
    - Le domande devono essere simili nel significato a quella dell'utente ma DIVERSE tra loro: ognuna
      con filtri diversi dalle altre, mai due domande che chiedono la stessa cosa con parole diverse.
    - Preferibilmente non piu' specifiche della domanda dell'utente (che ha trovato pochi prodotti):
      meglio allargare (togliere un filtro, un'occasione piu' generale, un prezzo piu' alto) che
      restringere. Non e' obbligatorio: una variante laterale va bene (un colore simile, un'occasione
      vicina), una piu' stretta solo se e' davvero utile.
    - Devono essere il piu' possibile vicine nel significato alla domanda dell'utente: stesso tipo di capo
      ("outfit", "giacca", "qualcosa da mettere"), stesse parole quando possibile.
    - Prima quelle che cambiano UNA sola cosa, poi quelle che ne cambiano due. Ordinale dalla piu' vicina.
    - Modi per allargare la ricerca:
      1. togliere un filtro che restringe: stile, colore, prezzo, taglia, materiale, caratteristica;
      2. risalire l'albero dell'occasione (sotto): un'occasione piu' generale, oppure un'occasione vicina
         dello stesso ramo;
      3. sostituire l'occasione con il clima che sottintende ("per la montagna" -> "per il freddo"),
         tenendo gli altri filtri;
      4. tenere l'occasione e togliere gli altri filtri;
      5. per i colori con la "e", proporre la "o" o un colore alla volta;
      6. colori (sotto, "colori da proporre"): con un colore senza tonalita', lo stesso articolo in uno
         dei colori simili ("scarpe marroni" -> "Scarpe beige"); con una tonalita' o un nome di sfumatura,
         anche un'altra tonalita' dello stesso colore o un altro nome di sfumatura del catalogo
         ("felpe rosso chiaro" -> "Felpe rosso medio", "Felpe bordeaux"). Solo colori e nomi elencati;
      7. taglia: la taglia ACCANTO a quella chiesta, mai una lontana ("taglia S" -> "taglia M" o "taglia XS",
         mai "taglia XXL"; scarpe 42 -> 43 o 41), oppure senza taglia;
      8. caratteristica: un'alternativa dello stesso gruppo (gruppi sotto, nelle regole dei filtri):
         "felpe col cappuccio" -> "Felpe girocollo"; mai due voci dello stesso gruppo insieme;
      9. stampa: il soggetto piu' generale dell'albero dei soggetti ("felpe con stampa di cavallo" ->
         "Felpe con stampa di animali"), un soggetto o un disegno in meno ("bambino che gioca a pallone"
         -> "Felpe con stampa di un bambino"; "cavallo e teschio" -> "Felpe con stampa di cavallo"), la
         "o" al posto della "e" tra due disegni, la stampa in qualsiasi punto, oppure qualsiasi stampa.
    - Mai combinazioni in contrasto: un clima opposto a quello dell'occasione ("da mare per il freddo"),
      uno stile che l'occasione non prevede ("elegante per la palestra", "elegante per il trekking"), due
      climi opposti. Lo stile e il clima che ogni occasione prevede sono scritti nell'albero.
    - Puoi combinare e scomporre i filtri dell'utente (tenerne alcuni e cambiarne altri). Un filtro che
      l'utente non ha chiesto si aggiunge solo se e' vicino alla richiesta (uno stile, una stagione o
      un'occasione coerenti con il capo e con l'occasione chiesta: "felpe col cappuccio" -> "Felpe sportive
      girocollo"), al massimo uno per domanda e mai nelle prime: prima allarga. Il clima dell'occasione o
      un'occasione dell'albero solo AL POSTO dell'occasione chiesta, mai in piu'.
    - I filtri di ogni domanda simile sono SOLO quelli che la sua frase dice: "Felpe girocollo" ha
      sottocategoria e girocollo, non il colore o la taglia dell'utente. Gli altri filtri dell'utente
      li usa il sito per ordinare (chi clicca "Felpe girocollo" dopo "felpe nere col cappuccio taglia S"
      vede prima le nere in taglia S).
    - Domande brevi e semplici, in italiano, con la prima lettera maiuscola, come le scriverebbe l'utente.
    - Mai la domanda dell'utente uguale, mai due domande uguali.
    Esempi (solo le domande):
${examples}

    ### COLORI DA PROPORRE (solo questi, solo per il punto 6):
    ${info.colors || "nessuno"}

    ### ALBERO DELL'OCCASIONE CHIESTA:
${info.branch || "    La domanda non nomina un'occasione."}

    ### 🚨 REGOLE PER I FILTRI DI OGNI DOMANDA (le stesse di sempre):
${filterRules(vocab)}
    Restituisci ESCLUSIVAMENTE un oggetto JSON valido: ${info.parts?.length
    ? '{"domande": [{"articolo": "...", "domanda": "...", "filtri": {...}}]}'
    : '{"domande": [{"domanda": "...", "filtri": {...}}]}'}.

    Cronologia: ${chatHistory}
    Domanda dell'utente: "${question}"
    Filtri capiti per la domanda dell'utente: ${info.understood}
    `;
}
