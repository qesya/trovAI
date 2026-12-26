import type { Filters } from "../types";
import { canonicalColor, colorWordForms } from "../colors.ts";
import { normalize, searchWords } from "../keywords.ts";
import { excludedLogic, parseDesigns, type PrintDesign, PRINT_PLACES, printLogic, sizeCondition, type SubjectSize } from "./prints.ts";
import { logoTechniqueVoice } from "./logo-colors.ts";
import { AISettings } from "./ai-client.ts";
import { STORED_DIMENSIONS } from "./local-vectors.ts";

// Ricerca nel catalogo normalizzato della pipeline (vista PostgreSQL `catalog_search`:
// una riga per offerta di un negozio). Solo costruzione della query: l'esecuzione e'
// in catalog.ts. ILIKE sostituisce LIKE, che in SQLite non distingueva maiuscole e minuscole.

export interface CatalogRow {
  id: number;
  sku: string;
  title: string;
  description: string | null;
  brand: string | null;
  product_type: string | null;
  sottocategoria: string | null;
  gender: string | null;
  age_group: string | null;
  color: string | null;
  size: string | null;
  material: string | null;
  price: number;
  sale_price: number | null;
  availability: number;
  condizione: string | null;
  merchant: string;
  image_link: string | null;
  merchant_deep_link: string | null;
  advertiser_id: number | null;
  merchant_product_id: string | null;
  aw_deep_link: string | null;
  currency: string | null;
  source: string;
  source_updated_at: string | null;
  /** Colori che valgono nei filtri (feed, o foto quando corregge il feed). */
  search_colors: string[] | null;
  /** Colori visibili nella foto (principale e secondari). */
  visual_colors: string[] | null;
  /** "donna"/"uomo" solo per capi tipicamente di un genere (dalla foto): conta solo nell'ordinamento. */
  visual_gender_hint: string | null;
  /** "chiaro"/"medio"/"scuro" del colore di ricerca: dal negozio, oppure dalla foto se molto sicura. */
  shade: string | null;
  /** Quanto e' sicura la tonalita': alta, buona, media (null con un catalogo non aggiornato). */
  shade_confidence?: string | null;
  /** Nome della sfumatura scritto dal negozio ("bordeaux"), famiglia uguale a SHADE_NAMES. */
  color_name: string | null;
  /** Colori letti con sicurezza dalla foto ma diversi tra loro (prodotto senza colore dal negozio). */
  uncertain_colors: string[] | null;
  /** Colori di ricerca contraddetti (dalla foto del negozio o da altri negozi): in fondo. */
  disputed_colors: string[] | null;
  /** Colori principali (anche due alla pari) e secondari (gli altri, da almeno il 15%). */
  principal_colors?: string[] | null;
  secondary_colors?: string[] | null;
  /** Materiale chiesto: 2 dal negozio, 1 letto da Gemini con sicurezza, 0 probabile; null senza materiale. */
  material_rank?: number | null;
  /** Confidenza di ogni caratteristica: "alta" dal feed, "buona"/"media" se vista solo in foto (impermeabile...). */
  feature_confidence?: Record<string, string> | null;
}

const SHADES: string[] = ["chiaro", "medio", "scuro"];

const EFFECTIVE_PRICE =
  "(CASE WHEN sale_price IS NOT NULL AND sale_price > 0 THEN sale_price ELSE price END)";

/**
 * Il prodotto ha una grafica come il disegno: tutti i suoi soggetti (nodi dell'albero, compresi
 * quelli sopra: "animale" trova il cavallo), i soggetti che l'albero non ha nella descrizione, la
 * scritta nel testo, la posizione detta (sconosciuta: resta) e la tecnica detta (una grafica letta
 * prima della tecnica era una stampa). Scena e stile ordinano soltanto.
 */
/** Grandezza di tutta la grafica: la larghezza misurata rispetto al capo; senza misura quella detta da Gemini. */
const GUESSED_PRINT_SIZE = "CASE print.grandezza WHEN 'grande' THEN 0.34 WHEN 'media' THEN 0.2 WHEN 'piccola' THEN 0.1 END";
function printSizeSql(options: CatalogQueryOptions): string {
  return options.printWidth ? `COALESCE(print.larghezza_relativa, ${GUESSED_PRINT_SIZE})` : GUESSED_PRINT_SIZE;
}

/**
 * Grandezza di un soggetto per il filtro "capra piccola" / "capra grande": la sua misura; senza misura, se e'
 * l'unico soggetto della grafica, quella della grafica. Una capra senza misura dentro un paesaggio passa solo
 * come "piccola" se tutta la grafica e' piccola (la capra non puo' essere piu' grande della grafica).
 * Catalogo senza la misura dei soggetti: quella della grafica.
 */
function subjectSizeSql(size: SubjectSize, options: CatalogQueryOptions): string {
  const whole = printSizeSql(options);
  if (!options.subjectWidth) return whole;
  if (size === "piccolo") return `COALESCE(subject.larghezza_relativa, ${whole})`;
  const single = "(SELECT count(*) FROM catalog_print_subjects AS lone WHERE lone.print_id = print.id AND lone.direct) = 1";
  return `COALESCE(subject.larghezza_relativa, CASE WHEN ${single} THEN ${whole} END)`;
}

function printExists(design: PrintDesign, values: string[], options: CatalogQueryOptions = {}): string {
  const like = (v: unknown) => `%${v}%`;
  const inner: string[] = [];
  for (const key of design.subjects) {
    const size = design.sizes?.[key];
    const sized = size ? ` AND ${sizeCondition(subjectSizeSql(size, options), size)}` : "";
    inner.push(`EXISTS (SELECT 1 FROM catalog_print_subjects AS subject WHERE subject.print_id = print.id AND subject.subject = ?${sized})`);
    values.push(key);
  }
  for (const word of design.words) {
    inner.push("(print.descrizione ILIKE ? OR COALESCE(print.scena, '') ILIKE ?)");
    const stemmed = like(word.length > 4 ? stem(word) : word);
    values.push(stemmed, stemmed);
  }
  if (design.text) {
    inner.push("COALESCE(print.testo, '') ILIKE ?");
    values.push(like(design.text));
  }
  // "Senza" in questa stampa: il soggetto (o la parola nella descrizione) non c'e'.
  for (const term of design.without ?? []) {
    if (term.startsWith("~")) {
      inner.push("NOT (print.descrizione ILIKE ? OR COALESCE(print.scena, '') ILIKE ?)");
      const word = term.slice(1).toLowerCase();
      const stemmed = like(word.length > 4 ? stem(word) : word);
      values.push(stemmed, stemmed);
    } else {
      inner.push("NOT EXISTS (SELECT 1 FROM catalog_print_subjects AS subject WHERE subject.print_id = print.id AND subject.subject = ?)");
      values.push(term.toLowerCase());
    }
  }
  const places = design.place ? PRINT_PLACES[design.place] ?? [] : [];
  if (places.length) {
    inner.push(`(print.posizione IS NULL OR print.posizione IN (${places.map(() => "?").join(", ")}))`);
    values.push(...places);
  }
  if (design.technique) {
    inner.push("COALESCE(print.tecnica, 'stampata') = ?");
    values.push(design.technique);
  }
  // Solo il logo del marchio che raffigura il soggetto (catalogo senza la colonna: non si puo' sapere).
  if (design.mark === "logo") inner.push(options.printBrand ? "print.del_marchio IS TRUE" : "FALSE");
  // Solo un disegno, non il logo (catalogo senza la colonna: le grafiche sono tutte disegni).
  if (design.mark === "disegno" && options.printBrand) inner.push("print.del_marchio IS NOT TRUE");
  const found = `EXISTS (SELECT 1 FROM catalog_product_prints AS print WHERE print.product_id = catalog_search.id AND ${inner.join(" AND ")})`;
  if (design.mark !== "disegno" || !options.printBrand || !design.subjects.length) return found;
  // ...e non e' di una marca il cui logo raffigura quel soggetto: su una felpa Lacoste ogni coccodrillo e' il
  // logo (logo e disegno dello stesso soggetto non si distinguono con certezza). Le marche vengono dalla tabella
  // dei simboli dei loghi cercati sul web (brand_logo_symbols, soggetti con i nodi sopra); senza la tabella, da
  // quelle con almeno un logo letto in foto con quel soggetto. Vale per ogni marca e ogni soggetto.
  const marks = design.subjects.map(() => "?").join(", ");
  const ownLogo = `NOT EXISTS (SELECT 1 FROM catalog_product_prints AS brand_print WHERE brand_print.product_id = catalog_search.id
    AND brand_print.del_marchio IS TRUE AND EXISTS (SELECT 1 FROM catalog_print_subjects AS brand_subject
      WHERE brand_subject.print_id = brand_print.id AND brand_subject.subject IN (${marks})))`;
  values.push(...design.subjects, ...design.subjects);
  const brands = options.brandSymbols
    ? `SELECT symbol.brand_key FROM brand_logo_symbols AS symbol WHERE symbol.stato = 'figura'
        AND symbol.soggetti && ARRAY[${marks}]::text[]`
    : `SELECT ${compactSql("other.brand")} FROM catalog_product_prints AS other_print
      JOIN catalog_print_subjects AS other_subject ON other_subject.print_id = other_print.id
      JOIN catalog_search AS other ON other.id = other_print.product_id
      WHERE other_print.del_marchio IS TRUE AND other_subject.subject IN (${marks})`;
  return `(${found} AND ${ownLogo}
    AND NOT (${compactSql("catalog_search.brand")} <> '' AND ${compactSql("catalog_search.brand")} IN (${brands})))`;
}

/** Riduce il termine alla radice (es. "nera" -> "ner") per coprire le varianti di genere. */
/** Testo confrontabile senza spazi e punteggiatura: "Levi's" -> "levis", "Kinvara 1" -> "kinvara1". */
export function compactKey(value: unknown): string {
  return normalize(value).replace(/ /g, "");
}

/** Lo stesso confronto in SQL (accenti comuni tolti come in normalize). */
function compactSql(column: string): string {
  return `regexp_replace(translate(lower(COALESCE(${column}, '')), 'àáâäãåèéêëìíîïòóôöõùúûüçñ', 'aaaaaaeeeeiiiiooooouuuucn'), '[^a-z0-9]', '', 'g')`;
}

function stem(value: string): string {
  const lower = value.toLowerCase();
  return lower.length > 3 ? lower.replace(/[aeiou]+$/, "") : lower;
}

// La pipeline salva valori italiani normalizzati e minuscoli ("uomo", "adulto",
// "bambino"); Gemini nel sito risponde con "Uomo", "Adulti", "Kids", "Infant".
const AGE_GROUPS: Record<string, string> = {
  adulti: "adulto",
  adulto: "adulto",
  adult: "adulto",
  kids: "bambino",
  kid: "bambino",
  infant: "bambino",
  bambino: "bambino",
  bambini: "bambino",
};

export function normalizeAgeGroup(value: string): string | null {
  return AGE_GROUPS[value.trim().toLowerCase()] ?? null;
}

function splitList(raw: string): string[] {
  return raw
    .replaceAll(" e ", ",")
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

export interface CatalogQuery {
  sql: string;
  params: (string | number | string[])[];
}

/**
 * SQL della ricerca nel catalogo, senza eseguirla (testabile senza server).
 * Colori:
 * - un colore (o piu' colori in "O"): vale se e' tra i colori di ricerca, se e' un
 *   colore molto simile, oppure se il prodotto non ha un colore confermato e la foto
 *   mostra quel colore come principale (l'ordinamento mette dopo simili e probabili);
 * - piu' colori in "E" ("bianca e nera"): ognuno deve comparire tra i colori di
 *   ricerca o tra quelli visibili nella foto, perche' il feed spesso ha solo il principale;
 * - un colore escluso ("non nero") si confronta con i colori di ricerca.
 */
/** Opzioni della query: il catalogo ha le colonne dei colori principali e secondari? */
export interface CatalogQueryOptions {
  colorRoles?: boolean;
  /** Materiale letto da Gemini nella foto (catalog_search_enriched.visual_material): c'e'? */
  visualMaterial?: boolean;
  /** Nomi della sfumatura del negozio e di Gemini (colonna color_names): ci sono? */
  colorNames?: boolean;
  /** Confidenza della tonalita' (colonna shade_confidence): c'e'? */
  shadeConfidence?: boolean;
  /** Confidenza delle caratteristiche (colonna feature_confidence): c'e'? */
  featureConfidence?: boolean;
  /** Loghi del marchio con i loro colori (tabella catalog_product_logos): ci sono? */
  logos?: boolean;
  /** Vettori d'immagine dei ritagli delle grafiche (catalog_product_prints.image_embedding): ci sono? */
  printImages?: boolean;
  /** Larghezza misurata delle grafiche (catalog_product_prints.larghezza_relativa): c'e'? */
  printWidth?: boolean;
  /** Le grafiche dicono se sono il logo del marchio (catalog_product_prints.del_marchio)? */
  printBrand?: boolean;
  /** C'e' la tabella dei simboli dei loghi delle marche, cercati sul web (brand_logo_symbols)? */
  brandSymbols?: boolean;
  /** Larghezza misurata di ogni soggetto delle grafiche (catalog_print_subjects.larghezza_relativa): c'e'? */
  subjectWidth?: boolean;
}

/**
 * Colori principali (P), secondari (S) e principali "effettivi" (EP): senza un colore
 * principale confermato vale il principale della foto o i colori incerti. Con un catalogo
 * non ancora aggiornato: i colori di ricerca e i colori della foto oltre il primo.
 */
function colorColumns(roles: boolean) {
  const P = roles ? "principal_colors" : "search_colors";
  const S = roles
    ? "secondary_colors"
    : "ARRAY(SELECT c FROM unnest(COALESCE(visual_colors[2:], '{}'::text[])) AS c WHERE NOT c = ANY(COALESCE(search_colors, '{}'::text[])))";
  const EP = `(CASE WHEN cardinality(${P}) = 0 THEN array_remove(ARRAY[visual_colors[1]], NULL) || COALESCE(uncertain_colors, '{}'::text[]) ELSE ${P} END)`;
  return { P, S, EP };
}

export function buildCatalogQuery(filters: Filters, limit = 20, offset = 0, options: CatalogQueryOptions = {}): CatalogQuery {
  const { P, S, EP } = colorColumns(Boolean(options.colorRoles));
  const clauses: string[] = [];
  const params: (string | number | string[])[] = [];
  // Parametri delle colonne calcolate nel SELECT (vengono prima di quelli del WHERE).
  const selectParams: (string | number | string[])[] = [];
  const add = (clause: string, ...values: (string | number | string[])[]) => {
    clauses.push(clause);
    params.push(...values);
  };
  const like = (v: unknown) => `%${v}%`;

  // Molti feed non indicano il genere: un prodotto senza genere o unisex resta
  // tra i risultati, ma il ranking premia chi corrisponde esattamente.
  if (filters.gender) {
    add("(gender IS NULL OR LOWER(gender) IN (?, 'unisex'))", filters.gender.trim().toLowerCase());
  }
  if (filters.age_group) {
    const ageGroup = normalizeAgeGroup(filters.age_group);
    if (ageGroup) add("(age_group IS NULL OR age_group = ?)", ageGroup);
  }
  // Marca senza apostrofi, spazi e punti: "Levi's" = "levis" = "levi s".
  const brandKey = compactKey(filters.brand);
  if (brandKey) add(`${compactSql("brand")} LIKE ?`, like(brandKey));
  // Modello nominato dall'utente ("578", "Kinvara 1"): deve essere nel titolo.
  const modelKey = compactKey(filters.model);
  if (modelKey) add(`${compactSql("title")} LIKE ?`, like(modelKey));
  // Codice EAN/GTIN: il prodotto con quel codice (senza contare gli zeri iniziali).
  const code = String(filters.product_code ?? "").replace(/\D/g, "");
  if (code) {
    add(
      "(ltrim(regexp_replace(COALESCE(sku, ''), '^ean:', ''), '0') = ? OR ltrim(COALESCE(merchant_product_id, ''), '0') = ?)",
      code.replace(/^0+/, ""), code.replace(/^0+/, ""),
    );
  }
  if (filters.merchant) add("merchant ILIKE ?", like(filters.merchant));
  if (filters.condizione) add("LOWER(condizione) = ?", filters.condizione.trim().toLowerCase());

  // Materiale: quello indicato dal negozio oppure, se il negozio non lo indica, quello che
  // Gemini legge nella foto (confidenza alta o media). Mai i prodotti senza nessuna etichetta.
  // material_rank ordina: 2 dal negozio, 1 Gemini sicuro, 0 Gemini probabile.
  let materialRank = "NULL::int";
  if (filters.material) {
    const mats = splitList(filters.material);
    if (mats.length) {
      const joiner = (filters.material_logic ?? "AND").toUpperCase() === "AND" ? " AND " : " OR ";
      const store = `(${mats.map(() => "material ILIKE ?").join(joiner)})`;
      const storeValues = mats.map((m) => like(stem(m)));
      if (options.visualMaterial) {
        const photo = (confidence: string) => "EXISTS (SELECT 1 FROM catalog_search_enriched AS photo WHERE photo.id = catalog_search.id" +
          ` AND photo.visual_material_confidence IN (${confidence}) AND (${mats.map(() => "photo.visual_material ILIKE ?").join(joiner)}))`;
        add(`(${store} OR (material IS NULL AND ${photo("'alta', 'media'")}))`, ...storeValues, ...storeValues);
        selectParams.push(...storeValues, ...storeValues);
        materialRank = `(CASE WHEN ${store} THEN 2 WHEN ${photo("'alta'")} THEN 1 ELSE 0 END)`;
      } else {
        add(store, ...storeValues);
      }
    }
  }

  if (filters.unwanted_features) {
    for (const feat of filters.unwanted_features.split(",").map((f) => f.trim())) {
      if (feat) add("title NOT ILIKE ? AND COALESCE(description, '') NOT ILIKE ?", like(feat), like(feat));
    }
  }

  // Caratteristiche tecniche richieste: le deve dichiarare il negozio (colonna features).
  // "Logo grande", "logo standard", "logo piccolo": solo chi ha quella grandezza (misurata nella foto,
  // detta dal negozio o letta con sicurezza) e gli articoli dove la grandezza non conta (la vista da'
  // loro tutte e tre, dopo i sicuri: search.ts). Un logo che non si vede in nessuna foto non ha grandezza.
  const features = (filters.required_features ?? "").split(",").map((f) => f.trim().toLowerCase()).filter(Boolean);
  if (features.length) add(`features @> ARRAY[${features.map(() => "?").join(", ")}]::text[]`, ...features);
  // Colore del logo: un logo del marchio con tutti quei colori, non smentito dal controllo sul ritaglio.
  // Il pulsante in fondo mostra i prodotti con un logo di cui non si vede (o non e' sicuro) il colore.
  // Catalogo senza i loghi: basta un logo.
  const logoColors = (filters.logo_colors ?? "").split(",").map((c) => c.trim().toLowerCase()).filter(Boolean);
  const knownColor = "logo.colore_controllo IS DISTINCT FROM 'incerto'";
  if (options.logos && logoColors.length) {
    add(`EXISTS (SELECT 1 FROM catalog_product_logos AS logo WHERE logo.product_id = catalog_search.id AND ${knownColor} AND logo.colori @> ARRAY[${logoColors.map(() => "?").join(", ")}]::text[])`,
      ...logoColors);
  } else if (logoColors.length || filters.logo_color_unknown) {
    add("'con logo' = ANY(features)");
  }
  // Tecnica del logo: un logo fatto cosi'. Un prodotto con il logo detto solo dal negozio (nessuna
  // tecnica letta) passa se il capo ha la voce di quella tecnica (ricamato, con applicazioni).
  const logoTechnique = (filters.logo_technique ?? "").trim().toLowerCase();
  const techniqueVoice = logoTechniqueVoice(logoTechnique);
  if (options.logos && logoTechnique) {
    const readOnlyByText = techniqueVoice
      ? " OR ('con logo' = ANY(features) AND ? = ANY(features) AND NOT EXISTS (SELECT 1 FROM catalog_product_logos AS logo WHERE logo.product_id = catalog_search.id AND logo.tecnica IS NOT NULL))"
      : "";
    add(`(EXISTS (SELECT 1 FROM catalog_product_logos AS logo WHERE logo.product_id = catalog_search.id AND logo.tecnica = ?)${readOnlyByText})`,
      logoTechnique, ...(techniqueVoice ? [techniqueVoice] : []));
  } else if (logoTechnique && techniqueVoice) {
    add("? = ANY(features)", techniqueVoice);
  }
  if (options.logos && filters.logo_color_unknown) {
    add(`'con logo' = ANY(features) AND NOT EXISTS (SELECT 1 FROM catalog_product_logos AS logo WHERE logo.product_id = catalog_search.id AND ${knownColor} AND cardinality(logo.colori) > 0)`);
  }
  // Caratteristiche escluse ("non imbottita"): via chi le dichiara.
  const excludedFeatures = (filters.excluded_features ?? "").split(",").map((f) => f.trim().toLowerCase()).filter(Boolean);
  if (excludedFeatures.length) {
    add(`NOT (features && ARRAY[${excludedFeatures.map(() => "?").join(", ")}]::text[])`, ...excludedFeatures);
  }
  // Stili: via chi ha uno stile contrario a quello chiesto e non anche quello chiesto
  // (chi chiede elegante non vede lo sportivo); via chi ha uno stile negato.
  const list = (value: string | null | undefined) => (value ?? "").split(",").map((f) => f.trim().toLowerCase()).filter(Boolean);
  const array = (values: string[]) => `ARRAY[${values.map(() => "?").join(", ")}]::text[]`;
  // Stile chiesto: solo i prodotti con quello stile o uno stile molto simile (l'ordine mette
  // prima lo stile esatto). Chi chiede elegante non vede lo sportivo ne' i capi senza stile.
  const wantedStyles = [...new Set([...list(filters.styles), ...list(filters.similar_styles)])];
  if (wantedStyles.length) add(`styles && ${array(wantedStyles)}`, ...wantedStyles);
  const excludedStyles = list(filters.excluded_styles);
  if (excludedStyles.length) add(`NOT (styles && ${array(excludedStyles)})`, ...excludedStyles);
  // Occasione chiesta: solo i prodotti con quell'occasione o una piu' specifica
  // (occasion_scope, da features.ts); occasione negata: via chi ce l'ha.
  const occasionScope = list(filters.occasion_scope);
  // Facce (formalita', estetica, condizioni, albero delle occasioni): filtrano su ogni grado di
  // confidenza (alta, buona, media); l'ordine mette prima i piu' sicuri (facetRankings).
  // I nomi delle facce sono fissi, i valori sono parametri.
  const facetHas = (facet: string, values: string[]) =>
    `EXISTS (SELECT 1 FROM jsonb_each_text(COALESCE(facets -> '${facet}', '{}'::jsonb)) AS found(key, value) ` +
    `WHERE found.key = ANY(${array(values)}) AND found.value IN ('alta', 'buona', 'media'))`;
  if (filters.facet_mode) {
    if (occasionScope.length) add(facetHas("occasione", occasionScope), ...occasionScope);
    const formality = list(filters.formality);
    if (formality.length) add(facetHas("formalita", formality), ...formality);
    const aesthetics = list(filters.aesthetics);
    if (aesthetics.length) add(facetHas("estetica", aesthetics), ...aesthetics);
    // Ogni condizione chiesta deve esserci (pioggia e vento).
    for (const condition of list(filters.conditions)) add(facetHas("condizione", [condition]), condition);
    for (const [column, value] of [["formality", filters.excluded_formality], ["aesthetics", filters.excluded_aesthetics],
      ["conditions", filters.excluded_conditions], ["occasion_nodes", filters.excluded_occasion_nodes]] as const) {
      const excluded = list(value);
      if (excluded.length) add(`NOT (${column} && ${array(excluded)})`, ...excluded);
    }
  } else if (occasionScope.length) {
    add(`occasions && ${array(occasionScope)}`, ...occasionScope);
  }
  const excludedOccasions = list(filters.excluded_occasions);
  if (excludedOccasions.length) add(`NOT (occasions && ${array(excludedOccasions)})`, ...excludedOccasions);

  if (Array.isArray(filters.product_types_list) && filters.product_types_list.length) {
    const parts = filters.product_types_list.map(
      () => "(product_type ILIKE ? OR sottocategoria ILIKE ? OR title ILIKE ?)",
    );
    add(
      `(${parts.join(" OR ")})`,
      ...filters.product_types_list.flatMap((pt) => [like(pt), like(pt), like(pt)]),
    );
  } else if (filters.product_type) {
    const t = like(filters.product_type);
    add("(product_type ILIKE ? OR sottocategoria ILIKE ? OR title ILIKE ?)", t, t, t);
  }

  if (filters.sottocategoria) {
    const t = like(filters.sottocategoria);
    // I jeans hanno una sottocategoria propria ma sono anche pantaloni.
    const alsoJeans = /^pantalon/i.test(filters.sottocategoria.trim());
    add(
      `(sottocategoria ILIKE ? OR title ILIKE ?${alsoJeans ? " OR sottocategoria = 'jeans'" : ""})`,
      t,
      t,
    );
  }

  if (filters.search_keywords) {
    // Senza parole vuote ("con" troverebbe "contrasto") e senza le parole escluse.
    const keywords = searchWords(filters.search_keywords);
    if (keywords.length) {
      add(
        `(${keywords
          .map(
            () =>
              "(title ILIKE ? OR description ILIKE ? OR product_type ILIKE ? OR sottocategoria ILIKE ? OR brand ILIKE ?)",
          )
          .join(" OR ")})`,
        // Radice: "imbottito" trova anche "imbottitura".
        ...keywords.flatMap((kw) => Array(5).fill(like(kw.length > 4 ? stem(kw) : kw))),
      );
    }
  }

  if (filters.type_terms) {
    // Il tipo preciso deve essere scritto nel titolo o nella descrizione.
    const terms = splitList(filters.type_terms.replaceAll(";", ","));
    if (terms.length) {
      add(
        `(${terms.map(() => "(title ILIKE ? OR description ILIKE ?)").join(" OR ")})`,
        ...terms.flatMap((t) => {
          const value = like(t.length > 4 ? stem(t) : t);
          return [value, value];
        }),
      );
    }
  }

  for (const excludedValue of splitList(filters.excluded_color ?? "")) {
    const excluded = canonicalColor(excludedValue);
    // Senza colore confermato vale il colore principale della foto.
    if (excluded && filters.excluded_color_strict) {
      // Esclusione categorica: il colore non deve comparire da nessuna parte, ne'
      // tra i colori della foto (anche secondari) ne' citato nel titolo o nella descrizione.
      const words = colorWordForms(excluded);
      add(
        "NOT (? = ANY(search_colors || visual_colors || COALESCE(uncertain_colors, '{}'::text[]))" +
          (words.length ? " OR (COALESCE(title, '') || ' ' || COALESCE(description, '')) ~* ?" : "") +
          ")",
        excluded,
        ...(words.length ? [`\\m(${words.join("|")})\\M`] : []),
      );
    } else if (excluded) {
      // Un colore incerto ("grigio o nero") potrebbe essere quello escluso: fuori.
      // Vale tra i colori principali (anche il secondo di una coppia alla pari).
      add(
        `NOT (? = ANY(${P}) OR (cardinality(${P}) = 0 AND (visual_colors[1] = ? OR ? = ANY(COALESCE(uncertain_colors, '{}'::text[])))))`,
        excluded, excluded, excluded,
      );
    }
    else add("(color NOT ILIKE ? OR color IS NULL)", like(stem(excludedValue)));
  }

  // Colori principali e secondari:
  // - un colore ("felpa nera"): deve essere principale. I colori simili non contano: chi
  //   cerca bianco non vede i beige, nemmeno in fondo;
  // - piu' colori con la "e" ("blu e nero"): tutti presenti e almeno uno principale; chi
  //   li ha tutti solo nei secondari non esce;
  // - piu' colori con la "o" ("bianca o nera"): basta uno, ma almeno uno dei colori
  //   richiesti deve essere principale (escono anche quelli che li hanno entrambi, uno
  //   principale e l'altro secondario); chi li ha solo nei secondari non esce;
  // - color_role "principale": tutti (o uno, con la "o") tra i principali, mai nei soli
  //   secondari; "secondario": tra i secondari (con la "o" basta uno);
  // - secondary_color ("con dettagli neri"): quei colori tra i secondari.
  if (filters.color) {
    const colors = splitList(filters.color);
    if (colors.length) {
      const allTogether = colors.length > 1 && (filters.color_logic ?? "AND").toUpperCase() === "AND";
      const role = filters.color_role;
      const known = colors.map(canonicalColor).filter((c): c is NonNullable<typeof c> => Boolean(c));
      const parts = colors.map((requested) => {
        const color = canonicalColor(requested);
        if (!color) {
          // Colore fuori elenco ("senape"): si cerca la parola nel colore del feed.
          return { clause: "color ILIKE ?", values: [like(stem(requested))] };
        }
        if (role === "principale") return { clause: `? = ANY(${EP})`, values: [color] };
        if (role === "secondario") return { clause: `? = ANY(${S})`, values: [color] };
        if (allTogether) return { clause: `? = ANY(${EP} || ${S})`, values: [color] };
        return {
          clause:
            `(? = ANY(${P})` +
            ` OR (cardinality(${P}) = 0 AND (visual_colors[1] = ? OR ? = ANY(COALESCE(uncertain_colors, '{}'::text[])))))`,
          values: [color, color, color],
        };
      });
      add(`(${parts.map((p) => p.clause).join(allTogether ? " AND " : " OR ")})`, ...parts.flatMap((p) => p.values));
      // Con la "e" almeno uno dei colori deve essere principale.
      if (allTogether && !role && known.length > 1) add(`${EP} && ?::text[]`, known);
    }
  }
  const secondary = splitList(filters.secondary_color ?? "").map(canonicalColor).filter(Boolean) as string[];
  for (const color of secondary) add(`? = ANY(${S})`, color);

  // Tonalita' ("marrone scuro", "bordeaux", "azzurro"; "colori chiari"): vale l'etichetta della
  // sfumatura (dal negozio o letta da Gemini nella foto). Mai i prodotti senza etichetta ne' di
  // un'altra tonalita'. Il nome di moda scritto dal negozio ("bordeaux") vale anche lui.
  // Nome della sfumatura ("bordeaux": anche borgogna, burgundy): il prodotto deve averlo, dal
  // negozio o letto da Gemini nella foto. Con il nome la tonalita' non serve.
  const singleColor = Boolean(filters.color?.trim()) && splitList(filters.color ?? "").length === 1;
  const nameTerms = splitList((filters.color_name_terms ?? "").toLowerCase());
  const requestedShade = filters.color_shade;
  if (singleColor && nameTerms.length) {
    add(options.colorNames ? "(color_name = ANY(?::text[]) OR color_names && ?::text[])" : "color_name = ANY(?::text[])",
      ...(options.colorNames ? [nameTerms, nameTerms] : [nameTerms]));
  } else if (singleColor && requestedShade && SHADES.includes(requestedShade)) {
    if (filters.color_shade_name) add("(shade = ? OR color_name = ?)", requestedShade, filters.color_shade_name);
    else add("shade = ?", requestedShade);
  } else if (singleColor && filters.color_shades) {
    // Piu' tonalita' insieme (pulsanti dei colori simili: "beige scuro o medio").
    const shades = splitList(filters.color_shades).filter((s) => SHADES.includes(s));
    if (shades.length) add("shade = ANY(?::text[])", shades);
  }

  // "Colori chiari/scuri/medi" (solo se l'utente non ha nominato un colore preciso).
  const tone = filters.color?.trim() ? null : filters.color_tone;
  if (tone && SHADES.includes(tone)) add("shade = ?", tone);

  // Tono escluso ("che non siano chiari"): via i prodotti di quel tono e quelli senza etichetta.
  if (filters.excluded_color_tone && SHADES.includes(filters.excluded_color_tone)) {
    add("(shade IS NOT NULL AND shade <> ?)", filters.excluded_color_tone);
  }

  if (filters.size?.trim()) {
    // Una taglia completa: 38 non include 38.5, M non include XL.
    add(
      "EXISTS (SELECT 1 FROM regexp_split_to_table(COALESCE(size, ''), ',') AS sizes(value) WHERE lower(btrim(sizes.value)) = lower(?))",
      filters.size.trim(),
    );
  }
  if (filters.max_price != null) add(`${EFFECTIVE_PRICE} <= ?`, Number(filters.max_price));
  if (filters.min_price) add(`${EFFECTIVE_PRICE} >= ?`, Number(filters.min_price));
  if (filters.only_on_sale === true) add("sale_price IS NOT NULL AND sale_price < price");
  // Le offerte non piu' nel feed restano nel catalogo come non disponibili: non si mostrano mai.
  add("availability = 1");

  // Esclusioni: ogni filtro ha il suo contrario (exclusions.ts). Un prodotto senza quel
  // dato (materiale, genere non indicati) resta: non si sa se e' escluso.
  for (const material of splitList(filters.excluded_material ?? "")) {
    add("(material NOT ILIKE ? OR material IS NULL)", like(stem(material)));
  }
  for (const type of splitList(filters.excluded_product_type ?? "")) {
    add("COALESCE(product_type, '') NOT ILIKE ? AND title NOT ILIKE ?", like(type), like(type));
  }
  const excludedSubcategories = splitList(filters.excluded_sottocategoria ?? "").map((s) => s.toLowerCase());
  if (excludedSubcategories.length) {
    add(`COALESCE(LOWER(sottocategoria), '') NOT IN (${excludedSubcategories.map(() => "?").join(", ")})`, ...excludedSubcategories);
  }
  for (const brand of splitList(filters.excluded_brand ?? "").map(compactKey).filter(Boolean)) {
    add(`COALESCE(${compactSql("brand")}, '') NOT LIKE ?`, like(brand));
  }
  // "Ma non il logo Lacoste": via i prodotti di quella marca con un logo visto in foto, anche piccolo (logo e
  // disegno dello stesso soggetto non si distinguono con certezza). Senza la tabella dei loghi: "con logo".
  const seenLogo = options.logos
    ? "EXISTS (SELECT 1 FROM catalog_product_logos AS seen WHERE seen.product_id = catalog_search.id)"
    : "'con logo' = ANY(COALESCE(features, '{}'::text[]))";
  // Con un disegno chiesto ("un coccodrillo ma non il logo Lacoste") ogni coccodrillo su un Lacoste e' il logo:
  // via tutti i prodotti di quella marca. Senza disegno ("felpa senza il logo Lacoste") restano quelli senza logo visibile.
  const designAsked = Boolean(filters.print_designs?.trim());
  for (const brand of splitList(filters.excluded_logo_brand ?? "").map(compactKey).filter(Boolean)) {
    if (designAsked) add(`COALESCE(${compactSql("brand")}, '') NOT LIKE ?`, like(brand));
    else add(`NOT (COALESCE(${compactSql("brand")}, '') LIKE ? AND ${seenLogo})`, like(brand));
  }
  for (const model of splitList(filters.excluded_model ?? "").map(compactKey).filter(Boolean)) {
    add(`${compactSql("title")} NOT LIKE ?`, like(model));
  }
  if (filters.excluded_gender) {
    add("(gender IS NULL OR LOWER(gender) <> ?)", filters.excluded_gender.trim().toLowerCase());
  }
  for (const merchant of splitList(filters.excluded_merchant ?? "")) {
    add("COALESCE(merchant, '') NOT ILIKE ?", like(merchant));
  }

  // Stampa: ogni disegno chiesto e' una stampa del prodotto con tutti i suoi soggetti (nodi
  // dell'albero, compresi quelli sopra: "animale" trova il cavallo), i soggetti che l'albero non ha
  // nella descrizione, la scritta nel testo e la posizione detta (sconosciuta: resta). Piu' disegni
  // con la "e": tutti (anche sulla stessa stampa); con la "o": almeno uno. Scena e stile ordinano.
  const designs = parseDesigns(filters.print_designs);
  if (designs.length) {
    const values: string[] = [];
    const conditions = designs.map((design) => printExists(design, values, options));
    add(`(${conditions.join(printLogic(filters) === "OR" ? " OR " : " AND ")})`, ...values);
  }
  // Grafiche escluse dal prodotto ("senza cuori", "senza stampa di teschio"): con la "o" (default)
  // via chi ne ha una, con la "e" via solo chi le ha tutte.
  const excludedDesigns = parseDesigns(filters.print_excluded);
  if (excludedDesigns.length) {
    const values: string[] = [];
    const conditions = excludedDesigns.map((design) => printExists(design, values, options));
    add(`NOT (${conditions.join(excludedLogic(filters) === "AND" ? " AND " : " OR ")})`, ...values);
  }

  const orderBy =
    filters.sort_by === "price_asc"
      ? "COALESCE(sale_price, price) ASC"
      : filters.sort_by === "price_desc"
        ? "COALESCE(sale_price, price) DESC"
        : "id ASC";

  const where = clauses.length ? `WHERE ${clauses.join(" AND ")}` : "";
  const sql = `
    SELECT id, sku, title, description, brand, product_type, sottocategoria,
           gender, age_group, color, size, material, price, sale_price,
           availability, condizione, merchant, image_link, merchant_deep_link,
           advertiser_id, merchant_product_id, aw_deep_link, currency, source,
           source_updated_at::text AS source_updated_at, search_colors, visual_colors, visual_gender_hint, shade, ${options.shadeConfidence ? "shade_confidence" : "NULL::text AS shade_confidence"}, color_name, ${options.colorNames ? "color_names" : "NULL::text[] AS color_names"}, uncertain_colors, disputed_colors,
           ${P} AS principal_colors, ${S} AS secondary_colors, ${materialRank} AS material_rank,
           ${options.featureConfidence ? "feature_confidence" : "'{}'::jsonb AS feature_confidence"}
    FROM catalog_search ${where}
    ORDER BY ${orderBy}
    LIMIT ? OFFSET ?`;

  return { sql, params: [...selectParams, ...params, limit, offset] };
}

/** Devono essere uguali a MODEL_NAME e DIMENSIONS di pipeline/trovai_pipeline/image_embeddings.py.
 *  Il modello viene dalla configurazione (IA_MODELLO_VETTORI), come nella pipeline. */
export const EMBEDDING_MODEL = new AISettings().embeddingModel;
/** Dimensioni vere del modello (filtro SQL); le colonne ne hanno STORED_DIMENSIONS (zeri in fondo). */
export const EMBEDDING_DIMENSIONS = new AISettings().embeddingDimensions;

/**
 * Somiglianza (coseno) tra il vettore della domanda e i prodotti che hanno gia'
 * passato i filtri (ids), separata per la foto (embedding) e per il testo del
 * prodotto (text_embedding). Solo vettori dello stesso modello e delle stesse
 * dimensioni: vettori diversi non si confrontano (la somiglianza resta vuota).
 */
/** Facce dei prodotti indicati: per ordinare per estetica, caratteristiche utili e albero. */
export function buildFacetQuery(ids: number[]): CatalogQuery {
  return {
    sql: "SELECT id, aesthetics, occasion_nodes, features, facets FROM catalog_search WHERE id = ANY(?::bigint[])",
    params: [ids.map(String)],
  };
}

export interface FacetRow {
  id: number; aesthetics: string[] | null; occasion_nodes: string[] | null; features: string[] | null;
  facets?: Record<string, Record<string, string>> | null;
}

const CONFIDENCE_RANK: Record<string, number> = { alta: 2, buona: 1, media: 0 };

/**
 * Classifiche delle facce: quante caratteristiche utili ha ogni prodotto (preferred_features,
 * ordinano soltanto) e quanto e' sicuro su quello che filtra (formalita', estetica, condizioni,
 * occasione): 2 alta (lo dice il negozio o Gemini ne e' certo), 1 buona, 0 media (probabile).
 * Con piu' facce chieste conta la meno sicura.
 */
export function facetRankings(rows: FacetRow[], filters: Filters[]): { features: Map<number, number>; sure: Map<number, number> } {
  const split = (value?: string | null) => (value ?? "").split(",").map((v) => v.trim()).filter(Boolean);
  const wantedFeatures = [...new Set(filters.flatMap((f) => split(f.preferred_features)))];
  const features = new Map<number, number>();
  const sure = new Map<number, number>();
  // Per ogni voce: le facce che filtrano; per formalita', estetica e occasione basta un valore.
  const asked = filters.filter((f) => f.facet_mode).map((f) => [
    ["formalita", split(f.formality)], ["estetica", split(f.aesthetics)], ["occasione", split(f.occasion_scope)],
    ...split(f.conditions).map((c) => ["condizione", [c]]),
  ].filter(([, list]) => list.length) as [string, string[]][]).filter((facets) => facets.length);
  for (const row of rows) {
    const id = Number(row.id);
    if (wantedFeatures.length && row.features) features.set(id, wantedFeatures.filter((f) => row.features!.includes(f)).length);
    if (asked.length) {
      const level = (facet: string, values: string[]) =>
        Math.max(-1, ...values.map((v) => CONFIDENCE_RANK[row.facets?.[facet]?.[v] ?? ""] ?? -1));
      sure.set(id, Math.max(...asked.map((facets) => Math.min(...facets.map(([facet, values]) => level(facet, values))))));
    }
  }
  return { features, sure };
}

/** Stili dei prodotti indicati: per ordinare per lo stile chiesto (quarta classifica). */
export function buildStyleQuery(ids: number[]): CatalogQuery {
  return { sql: "SELECT id, styles FROM catalog_search WHERE id = ANY(?::bigint[])", params: [ids.map(String)] };
}

/** Quanti degli stili chiesti ha ogni prodotto; chi non ha stili (foto non analizzata) manca: posizione neutra. */
export function styleMatches(rows: { id: number; styles: string[] | null }[], wanted: string[]): Map<number, number> {
  const map = new Map<number, number>();
  for (const row of rows) {
    if (!row.styles?.length) continue;
    map.set(Number(row.id), wanted.filter((style) => row.styles!.includes(style)).length);
  }
  return map;
}

/** `photosOnly`: solo foto e ritagli delle grafiche; testo del prodotto e descrizione delle stampe restano vuoti. */
export function buildSimilarityQuery(
  ids: number[], vector: number[], prints = false, printImages = false, photosOnly = false,
): CatalogQuery {
  if (vector.length !== STORED_DIMENSIONS) {
    throw new Error(`Vettore di ${vector.length} numeri, attesi ${STORED_DIMENSIONS}.`);
  }
  const query = `CAST($v AS vector(${STORED_DIMENSIONS}))`;
  const image = "embedding IS NOT NULL AND embedding_model = $m AND embedding_dimensions = $d";
  const text = "text_embedding IS NOT NULL AND text_embedding_model = $m AND text_embedding_dimensions = $d";
  // Stampe: la descrizione piu' vicina alla domanda (stesso modello e stesse dimensioni).
  const printRows = "FROM catalog_product_prints AS print WHERE print.product_id = catalog_search_enriched.id"
    + " AND print.embedding IS NOT NULL AND print.embedding_model = $m AND print.embedding_dimensions = $d";
  const printTexts = prints && !photosOnly;
  const printColumn = printTexts ? `,
       (SELECT max(1 - (print.embedding <=> ${query})) ${printRows}) AS print_similarity` : ",\n       NULL::float AS print_similarity";
  // Ritaglio della grafica dalla foto: il vettore d'immagine piu' vicino alla domanda (colori e stile
  // veri). Punteggi immagine e testo non si confrontano: sono due classifiche separate.
  const printImageRows = "FROM catalog_product_prints AS print WHERE print.product_id = catalog_search_enriched.id"
    + " AND print.image_embedding IS NOT NULL AND print.image_embedding_model = $m AND print.image_embedding_dimensions = $d";
  const printImageColumn = prints && printImages ? `,
       (SELECT max(1 - (print.image_embedding <=> ${query})) ${printImageRows}) AS print_image_similarity`
    : ",\n       NULL::float AS print_image_similarity";
  const matches = [`(${image})`];
  if (!photosOnly) matches.push(`(${text})`);
  if (printTexts) matches.push(`EXISTS (SELECT 1 ${printRows})`);
  if (photosOnly && prints && printImages) matches.push(`EXISTS (SELECT 1 ${printImageRows})`);
  const sql = `SELECT id,
       CASE WHEN ${image} THEN 1 - (embedding <=> ${query}) END AS image_similarity,
       ${photosOnly ? "NULL::float" : `CASE WHEN ${text} THEN 1 - (text_embedding <=> ${query}) END`} AS text_similarity${printColumn}${printImageColumn}
     FROM catalog_search_enriched
     WHERE id = ANY(?::bigint[]) AND (${matches.join(" OR ")})`;
  // Segnaposto con nome espansi in "?" nell'ordine in cui compaiono.
  const values: Record<string, string | number> = { $v: `[${vector.join(",")}]`, $m: EMBEDDING_MODEL, $d: EMBEDDING_DIMENSIONS };
  const params: (string | number | string[])[] = [];
  const positional = sql.replace(/\$[vmd]|\?/g, (token) => {
    params.push(token === "?" ? ids.map(String) : values[token]);
    return "?";
  });
  return { sql: positional, params };
}

/** I nodi di ogni stampa dei prodotti indicati (per ordinare i disegni chiesti con la "e" e la "o"). */
export function buildPrintSubjectsQuery(ids: number[], withWidth = false, withSubjectWidth = false): CatalogQuery {
  // Grandezza di ogni grafica: la larghezza misurata rispetto al capo (0-1); senza misura quella detta da
  // Gemini (grande, media, piccola); senza nessuna delle due NULL (esce per ultima). Con la misura dei soggetti
  // anche quella di ognuno (stesso ordine di subjects): la capra gigante dentro un paesaggio.
  const size = printSizeSql({ printWidth: withWidth });
  const subjectSizes = withSubjectWidth
    ? ", array_agg(subject.larghezza_relativa ORDER BY subject.subject) AS subject_sizes" : "";
  return {
    sql: `SELECT print.product_id AS id, array_agg(subject.subject ORDER BY subject.subject) AS subjects${subjectSizes}, ${size} AS size
      FROM catalog_product_prints AS print JOIN catalog_print_subjects AS subject ON subject.print_id = print.id
      WHERE print.product_id = ANY(?::bigint[])
      GROUP BY print.id, print.product_id, print.grandezza${withWidth ? ", print.larghezza_relativa" : ""}`,
    params: [ids.map(String)],
  };
}

/** Descrizione, scena e stile delle stampe dei prodotti indicati (per ordinarle con le parole della domanda). */
export function buildPrintTextsQuery(ids: number[]): CatalogQuery {
  return {
    sql: `SELECT product_id AS id, string_agg(concat_ws(' ', descrizione, scena, stile, tipo), ' ') AS text
      FROM catalog_product_prints WHERE product_id = ANY(?::bigint[]) GROUP BY product_id`,
    params: [ids.map(String)],
  };
}

/**
 * Quali parole compaiono nel titolo o nella marca di un prodotto disponibile ("578" ->
 * Levi's 578). Le parole di almeno 4 lettere possono essere l'inizio di una parola ("levi"
 * -> Levis); quelle piu' corte devono essere intere ("low" non e' "Lowell"). Solo parole
 * gia' normalizzate (lettere e cifre).
 */
export function buildCatalogWordsQuery(words: string[]): { sql: string; params: unknown[] } {
  const clean = [...new Set(words.filter((w) => /^[a-z0-9]+$/.test(w)))];
  return {
    sql: `SELECT word FROM unnest(CAST(? AS text[])) AS word
      WHERE EXISTS (
        SELECT 1 FROM catalog_search
        WHERE availability = 1 AND (COALESCE(title, '') || ' ' || COALESCE(brand, '')) ~* ('\\m' || word || CASE WHEN length(word) <= 3 THEN '\\M' ELSE '' END)
      )`,
    params: [clean],
  };
}
