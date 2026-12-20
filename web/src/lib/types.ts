export type Logic = "AND" | "OR";

/** Filtri strutturati estratti da Gemini o impostati manualmente. */
/**
 * Gruppo di prodotti che segue quelli dell'occasione chiesta (search-core.ts):
 * "generale" = occasione piu' generale (sempre, dopo); "stile" = stile ampio (solo se pochi).
 */
export interface OccasionStep {
  /**
   * "generale": occasione piu' generale (sempre, dopo); "stile": stile ampio (solo se pochi).
   * Albero delle occasioni, nodo tecnico (sempre solo se pochi, dentro il ramo):
   * "ramo" = nodo sopra; "caratteristiche" = caratteristiche implicite; "formalita" =
   * formalita' implicita (sportivo tecnico), mai uno stile ampio.
   */
  kind: "generale" | "stile" | "ramo" | "caratteristiche" | "formalita";
  /** Caratteristiche richieste in questo passo (kind "caratteristiche"). */
  required_features?: string | null;
  /** Formalita' richiesta in questo passo (kind "formalita"). */
  formality?: string | null;
  /** Occasioni del gruppo (null: nessun filtro sull'occasione). */
  occasion_scope: string | null;
  /** Stili del gruppo (lo stile ampio che contiene l'occasione). */
  styles: string | null;
  similar_styles: string | null;
  /** Etichette per i messaggi: l'occasione chiesta e quella mostrata. */
  asked: string;
  shown: string;
}

export interface Filters {
  brand?: string | null;
  product_type?: string | null;
  sottocategoria?: string | null;
  gender?: string | null;
  age_group?: string | null;
  color?: string | null;
  color_logic?: Logic | null;
  /** "colori chiari" / "colori scuri": diventa un gruppo di colori del catalogo. */
  color_tone?: "chiaro" | "medio" | "scuro" | null;
  /** "Che non siano chiari": esclude i colori di quel tono (non vuol dire "scuri"). */
  excluded_color_tone?: "chiaro" | "medio" | "scuro" | null;
  /** Tonalita' del colore richiesto ("marrone scuro"): filtro sull'etichetta della tonalita'. */
  color_shade?: "chiaro" | "medio" | "scuro" | null;
  /** Nome della sfumatura scritto dall'utente ("bordeaux"), per i messaggi. Lo imposta il codice. */
  color_shade_label?: string | null;
  /** Famiglia della sfumatura richiesta ("bordeaux"), per trovare i prodotti con quel nome. */
  color_shade_name?: string | null;
  /** Le parole della domanda che Gemini ha letto come colore ("salvia"): per verificarlo. */
  color_word?: string | null;
  /**
   * Nomi della sfumatura che valgono come filtro (dalla famiglia del sito o dai nomi del
   * catalogo): il prodotto deve averne uno, dal negozio o letto da Gemini (color_names).
   */
  color_name_terms?: string | null;
  /** Piu' tonalita' accettate insieme ("scuro, medio"), per i pulsanti dei colori simili. */
  color_shades?: string | null;
  size?: string | null;
  material?: string | null;
  material_logic?: Logic | null;
  merchant?: string | null;
  condizione?: string | null;
  min_price?: number | null;
  max_price?: number | null;
  only_on_sale?: boolean | null;
  in_stock_only?: boolean | null;
  search_keywords?: string | null;
  /**
   * Disegni chiesti sul capo (prints.ts): separati da ";", dentro un disegno i soggetti che stanno
   * sulla STESSA stampa separati da ","; "@dietro" la posizione, "\"goal\"" la scritta, "#ricamata"
   * la tecnica (senza: qualsiasi, stampa, ricamo o toppa).
   * Es. "bambino, calcio" (una scena), "cavallo; teschio" (due disegni). Filtrano.
   */
  print_designs?: string | null;
  /** Tra piu' disegni: "AND" (tutti, anche sulla stessa stampa) o "OR" (ne basta uno). */
  print_logic?: Logic | null;
  /**
   * Grafiche escluse dal prodotto ("senza cuori", "senza stampa di teschio"), stesso formato di
   * print_designs: un prodotto con una grafica cosi' non compare.
   */
  print_excluded?: string | null;
  /** Tra piu' grafiche escluse: "OR" (default: via chi ne ha una) o "AND" (via solo chi le ha tutte). */
  print_excluded_logic?: Logic | null;
  /**
   * Colori del logo del marchio ("con logo bianco"), nomi del catalogo separati da ",": un logo con
   * tutti quei colori. Non sono colori del capo.
   */
  logo_colors?: string | null;
  /** Solo per il pulsante in fondo: prodotti con un logo di cui non si vede il colore. */
  logo_color_unknown?: boolean | null;
  /** Come e' fatto il logo: stampata, ricamata, applicata, tessuta (jacquard, intarsio). */
  logo_technique?: string | null;
  /** Parole che identificano il tipo preciso di capo richiesto ("beanie", "clog"). */
  type_terms?: string | null;
  /** Caratteristiche tipiche del tipo richiesto: ordinano le alternative piu' simili. */
  similar_terms?: string | null;
  /** Ammette anche i prodotti di cui il negozio non indica il materiale. */
  include_unknown_material?: boolean | null;
  /** Colori esclusi, separati da virgola ("non nere ne' marroni" -> "nero, marrone"). */
  excluded_color?: string | null;
  /**
   * Esclusione categorica ("per niente nero"): il colore non deve comparire neanche
   * come colore secondario o in un dettaglio. Senza, conta solo il colore del prodotto.
   */
  excluded_color_strict?: boolean | null;
  /**
   * Dove deve stare il colore richiesto: "principale" (il colore presente in quantita'
   * maggiore: mai solo nei secondari) o "secondario" (in minor quantita', almeno il 15%).
   * Senza: un colore solo deve essere principale; con la "e" tutti presenti e almeno uno
   * principale; con la "o" basta uno, ma deve essere principale.
   */
  color_role?: "principale" | "secondario" | null;
  /** Colori che devono essere secondari ("felpa bianca con dettagli neri" -> nero). */
  secondary_color?: string | null;
  /**
   * Colori di una parte precisa ("cappuccio nero", "suola bianca"): non sono nelle schede,
   * quindi nessun filtro sul colore; li cercano i vettori e ordinano.
   */
  part_colors?: string | null;
  /**
   * Esclusioni: ogni filtro ha il suo contrario (vedi server/exclusions.ts). Valori
   * separati da virgola; un prodotto con uno di quei valori non compare.
   */
  excluded_material?: string | null;
  excluded_product_type?: string | null;
  excluded_sottocategoria?: string | null;
  excluded_brand?: string | null;
  /**
   * Marche di cui l'utente non vuole il logo ("ma non il logo Lacoste"). Con un disegno chiesto ("un coccodrillo ma
   * non il logo Lacoste") via tutti i prodotti di quella marca (ogni coccodrillo su un Lacoste e' il logo); senza
   * disegno ("felpa senza il logo Lacoste") via solo quelli con un logo visibile in foto.
   */
  excluded_logo_brand?: string | null;
  excluded_gender?: string | null;
  excluded_merchant?: string | null;
  excluded_model?: string | null;
  unwanted_features?: string | null;
  /**
   * Caratteristiche tecniche richieste ("impermeabile", "antivento"...), dalla lista
   * chiusa di features.ts: solo i prodotti che il negozio dichiara con quelle
   * caratteristiche. Se non ce n'e' nessuno si mostrano alternative, avvisando.
   */
  required_features?: string | null;
  /** La formalita' l'ha messa l'occasione (cena di lavoro -> elegante), non l'utente. */
  formality_from_occasion?: boolean | null;
  /**
   * Caratteristiche tecniche escluse ("non imbottita"): via i prodotti che il negozio
   * dichiara con quelle caratteristiche. Lo imposta il codice (negazioni nella domanda
   * o caratteristiche indesiderate di Gemini che sono nella lista chiusa).
   */
  excluded_features?: string | null;
  /** Stili chiesti ("elegante"): tolgono i prodotti con soli stili contrari e ordinano. */
  styles?: string | null;
  /** Stili negati ("non sportivo"): via i prodotti con quello stile. */
  excluded_styles?: string | null;
  /**
   * Occasioni d'uso chieste ("trekking", "matrimonio", "cena di lavoro"): filtro piu'
   * stretto dello stile. Valori della lista (feature_vocabulary, kind "occasione").
   */
  occasions?: string | null;
  /** Occasioni negate ("non da palestra"): via i prodotti con quell'occasione o una piu' specifica. */
  excluded_occasions?: string | null;
  /** Occasioni ammesse nella query: quelle chieste e le piu' specifiche. Lo imposta il codice. */
  occasion_scope?: string | null;
  /** Gruppi che seguono i prodotti dell'occasione chiesta. Lo imposta il codice. */
  occasion_steps?: OccasionStep[] | null;
  // --- Facce dei prodotti (pipeline/trovai_pipeline/catalog_facets.py e occasion_tree.py) ---
  /** Formalita' chiesta o implicita in un'occasione formale: filtro (tag con confidenza alta). */
  formality?: string | null;
  excluded_formality?: string | null;
  /** Estetica chiesta (streetwear, minimal...): ordina soltanto. Quella negata toglie. */
  aesthetics?: string | null;
  excluded_aesthetics?: string | null;
  /** Condizioni (pioggia, neve...): filtro con confidenza alta; se nessuno, ripiego con avviso. */
  conditions?: string | null;
  excluded_conditions?: string | null;
  /** Caratteristiche che ordinano soltanto (condizione che non vale per la categoria chiesta). */
  preferred_features?: string | null;
  /** Nodi dell'albero delle occasioni chiesti ed esclusi. */
  occasion_nodes?: string | null;
  excluded_occasion_nodes?: string | null;
  /** Quanto e' sicuro Gemini dell'occasione: "bassa" non si usa, un nodo tecnico filtra solo con "alta". */
  occasion_confidence?: string | null;
  /** Ordine per vicinanza nell'albero (lo imposta il codice): nodi esatti, sopra, vicini. */
  /** Occasione sociale: nodi esatti, piu' generali, vicini e il clima dell'occasione (montagna -> freddo). */
  occasion_order?: {
    exact: string[]; general: string[]; related: string[]; conditions?: string[];
    /** Per salire con il clima: formalita' adatte all'occasione e nodi esclusi (capi da casa). */
    climate_formality?: string[]; climate_excluded_nodes?: string[];
    /** Etichette per l'avviso quando l'occasione esatta ha pochi prodotti ("per il mare"). */
    labels?: { exact?: string; climate?: string; general?: string; related?: string };
  } | null;
  /** Il catalogo ha le colonne delle facce (lo imposta il codice). */
  facet_mode?: boolean | null;
  /** Ripiego: formalita' e condizioni anche con confidenza media (lo imposta il codice). */
  facet_any_confidence?: boolean | null;
  /** Ripiego dentro il ramo: occasione anche con confidenza media (lo imposta il codice). */
  occasion_any_confidence?: boolean | null;
  /**
   * Richiesta generica ("outfit da montagna"): una sola ricerca in tutto il catalogo al
   * posto delle categorie scelte da Gemini; i risultati alternano le categorie. Lo
   * imposta il codice.
   */
  generic_request?: boolean | null;
  /** Stili molto simili a quelli chiesti (dalla lista): escono anche loro, dopo. Lo imposta il codice. */
  similar_styles?: string | null;
  /** Non piu' usato: lo stile chiesto e' un filtro (vedi styles e similar_styles). */
  opposite_styles?: string | null;
  /** Caratteristiche chieste che non sono nella lista: ordinano soltanto, con un avviso. */
  other_features?: string | null;
  /**
   * Modello o linea di prodotto nominata dall'utente, senza marca ("578", "Kinvara 1",
   * "Speedcat"): deve comparire nel titolo. Se non c'e', il modello non e' nel catalogo.
   */
  model?: string | null;
  /** Il capo richiesto non esiste nel catalogo (ne' come sottocategoria ne' come sinonimo). */
  not_in_catalog?: boolean | null;
  /**
   * Ricerca per significato (fase 2): Gemini la attiva per le domande descrittive,
   * d'uso o d'occasione. I vettori cambiano solo l'ordine dei prodotti filtrati.
   */
  use_vectors?: boolean | null;
  /** Frase che descrive il prodotto ideale, da trasformare in vettore. */
  semantic_query?: string | null;
  /** Codice EAN/GTIN scritto nella domanda: cerca quel prodotto preciso. Lo imposta il codice. */
  product_code?: string | null;
  sort_by?: string | null;
  product_types_list?: string[] | null;
  sub_queries?: Filters[] | null;
}

/** Filtri rapidi della barra laterale. */
export interface ManualFilters {
  merchant: string;
  gender: string;
  size: string;
  maxPrice: number;
  onSale: boolean;
}

/** Prodotto restituito al client, con link gia risolto e motivazioni del ranking. */
export interface ProductResult {
  id: number;
  title: string;
  description: string | null;
  brand: string | null;
  product_type: string | null;
  sottocategoria: string | null;
  gender: string | null;
  color: string | null;
  size: string | null;
  material: string | null;
  price: number;
  sale_price: number | null;
  currency: string;
  merchant: string;
  image_link: string | null;
  source: string;
  source_updated_at: string | null;
  link: string;
  score: number;
  reasons: string[];
  /** Avviso sulla scheda del prodotto ("Logo non visibile nella foto: lo scrive il negozio"). */
  warning?: string;
  /** Titolo di una nuova sezione della lista, mostrato prima di questo prodotto. */
  section?: string;
}

/** Pulsante sotto la risposta: azzera i filtri manuali del pannello e rifa' la ricerca. */
export interface Suggestion {
  label: string;
  clearManual?: boolean;
}

/**
 * Domanda simile proposta quando i prodotti sono pochi: preparata da Gemini con i suoi filtri
 * gia' estratti, cosi' il clic non richiama Gemini. ``count``: prodotti che trova.
 */
export interface SimilarQuestion {
  label: string;
  filters: Filters;
  count: number;
  /** Domande preparate per piu' articoli insieme: l'articolo a cui si riferisce ("scarpe di colore bianco"). */
  part?: string;
  /** Filtri della domanda di partenza che questa non cambia: al clic ordinano i risultati (non filtrano). */
  prefer?: { label: string; filters: Filters; item?: number }[];
}

export interface SearchResponse {
  message: string;
  /** Pulsante per togliere i filtri del pannello. */
  suggestions?: Suggestion[];
  /**
   * Domande simili, un gruppo per la domanda (se ha 9 prodotti o meno) o per ogni parte di una
   * domanda con piu' articoli che ne ha 9 o meno. ``question``: la domanda o la parte ("scarpe di
   * colore bianco"); ``questions``: dalla piu' larga. Vanno nella barra fissa in alto.
   */
  similarGroups?: { question: string; questions: SimilarQuestion[] }[];
  /** Dopo il clic su una domanda simile: quanti prodotti trovano adesso le altre dello stesso gruppo. */
  recount?: { label: string; count: number }[];
  /**
   * Pochi prodotti con una tonalita' chiesta: "Vuoi vedere anche ... in marrone medio?" con il
   * pulsante "Si'", che aggiunge sotto i prodotti della tonalita' vicina. ``count``: quelli nuovi.
   */
  /** Pulsanti "Si'" senza Gemini (al massimo 2): allargano un parametro, aggiungono prodotti sotto. */
  moreOffers?: { question: string; filters: Filters; count: number }[];
  products: ProductResult[];
  filters: Filters;
  debugFilters?: Filters;
  /** true se l'ordine e' stato calcolato anche con i vettori (ricerca ibrida). */
  vectors?: boolean;
  /**
   * true se Gemini non risponde e la domanda senza Gemini non si capisce tutta: nessun
   * risultato, il sito riprova da solo tra qualche secondo.
   */
  retry?: boolean;
  /**
   * Domande simili da preparare dopo la risposta (il sito le chiede a /api/similar): i prodotti
   * si vedono subito. Filtri gia' preparati dal sito.
   */
  similarPending?: {
    whole: Filters; found: number; multi: boolean;
    weak: { filters: Filters; label: string; found: number }[];
    avoid: Filters[];
  };
}

export interface SavedItem {
  /** Opzionali per conservare le sessioni salvate prima dei link nella lista. */
  link?: string;
  merchant?: string;
  id: number;
  title: string;
  brand: string | null;
  size: string | null;
  price: number;
  sale_price: number | null;
  currency: string;
}
