import type { Filters } from "../types";
import {
  canonicalColor, colorConjunction, colorPlural, colorRolesInQuery, colorsInQuery, excludedToneInQuery, isToneWord,
  namesAColor, namesUnknownColor, shadeFamilies, shadeInQuery, toneInQuery,
} from "../colors.ts";
import { isNegated, MIN_TYPO_LENGTH, NEGATIONS, normalize, searchWords, withinOneLetter } from "../keywords.ts";
import type { CatalogRow } from "./catalog-query.ts";
import { rankProducts } from "./ranking.ts";

// Parte della ricerca che non dipende da Gemini ne' dal server: filtri SQL, ripieghi
// e ordinamento. Riceve la funzione che esegue la query, cosi' si testa con un
// PostgreSQL di prova. Oggi l'ordine dipende solo da parole e attributi (vettori a 0).

export type RunQuery = (filters: Filters, limit: number, offset: number) => Promise<CatalogRow[]>;

export interface Scored {
  row: CatalogRow;
  score: number;
  reasons: string[];
}

export interface Ranked {
  items: Scored[];
  /** Avviso sul colore: sfumatura non trovata, o nessun articolo del colore richiesto. */
  colorNote?: string;
  /** Modello richiesto che non e' nel catalogo ("Kinvara 1"). */
  missingModel?: string;
}

// Espressioni con cui l'utente esclude un colore in modo categorico ("per niente nere").
const CATEGORICAL = /\b(per niente|per nulla|assolutamente|neanche|nemmeno|neppure|zero|nessun[aoe]?|completamente|totalmente|del tutto|in nessun)\b/i;

/** La domanda esclude qualcosa in modo categorico? Serve anche senza Gemini. */
export function isCategoricalExclusion(query: string): boolean {
  return CATEGORICAL.test(query.normalize("NFKD").replace(/\p{M}/gu, ""));
}

/**
 * Rete di sicurezza: un colore scritto nella domanda vale sempre come filtro,
 * anche se l'estrazione con Gemini lo ha dimenticato.
 */
/**
 * Le sotto-ricerche servono solo per piu' articoli diversi ("una felpa bianca e delle
 * scarpe nere"). Se Gemini ne restituisce una sola, e' una ricerca normale: i suoi
 * filtri valgono come filtri principali, cosi' si applicano anche le reti di sicurezza.
 */
export function withSingleSubQueryMerged(filters: Filters): Filters {
  const subQueries = filters.sub_queries;
  if (!Array.isArray(subQueries) || subQueries.length > 1) return filters;
  const merged: Filters = { ...filters, sub_queries: null };
  for (const [key, value] of Object.entries(subQueries[0] ?? {})) {
    if (value != null) (merged as Record<string, unknown>)[key] = value;
  }
  return merged;
}

export function withColorsFromQuery(query: string, rawFilters: Filters): Filters {
  const filters = withKnownColors(withSingleSubQueryMerged(rawFilters));
  if (filters.sub_queries?.length) return filters;
  let result = filters;
  // Tono escluso ("pantaloni che non hanno colori chiari"): se Gemini l'ha preso per un
  // tono voluto, o ha elencato colori da solo, vale l'esclusione scritta nella domanda.
  // "Non scuro" non vuol dire "chiaro": anche il tono opposto dedotto da Gemini non vale
  // (le tonalita' medie devono restare).
  // Un colore che il sito non conosce ma l'utente nomina ("color salvia scuro"): il colore base
  // scelto da Gemini resta, la tonalita' scritta lo accompagna.
  const named = namesAColor(query) || colorNamedForAI(query, result);
  const excludedTone = excludedToneInQuery(query);
  if (excludedTone && !toneInQuery(query)) {
    result = {
      ...result,
      excluded_color_tone: excludedTone,
      color_tone: null,
      ...(result.color && !named ? { color: null, color_logic: null } : {}),
    };
  }
  // "Pantaloni scuri": Gemini a volte elenca da solo dei colori ("nero, blu, verde")
  // invece del tono. Se la domanda non nomina nessun colore preciso, quei colori sono
  // inventati: vale il tono, tradotto sempre allo stesso modo nei colori del catalogo.
  const tone = toneInQuery(query);
  if (tone && result.color && !named) {
    result = { ...result, color: null, color_logic: null, color_tone: tone };
  } else if (tone && result.color && !namesAColor(query)) {
    result = { ...result, color_shade: tone, color_tone: null };
  }
  // "Ne' chiari ne' scuri": e' una richiesta di tonalita' media, anche se Gemini ha
  // capito un solo tono escluso o un tono opposto.
  if (tone === "medio" && !namesAColor(query)) {
    result = { ...result, color: null, color_logic: null, color_tone: "medio", excluded_color_tone: null };
  }
  // Sfumatura ("bordeaux scuro", "navy", "rosa chiaro"): il colore base filtra, la
  // sfumatura ordina soltanto. Se Gemini non ha dato il colore lo da' la domanda
  // (solo per nomi che indicano davvero un colore).
  const shade = shadeInQuery(query);
  // Sfumatura scelta da Gemini ("vinaccia" -> bordeaux): vale solo se la domanda non ne indica
  // gia' una, e' una sfumatura dell'albero e appartiene all'unico colore base chiesto.
  if (!shade && result.color_shade_name) {
    result = withShadeFromAI(result);
  } else if (shade && result.color_shade_name && result.color_shade_name !== shade.name) {
    result = { ...result, color_shade_name: null, color_shade_label: null };
  }
  if (shade) {
    const current = (result.color ?? "").split(",").map((c) => canonicalColor(c.trim())).filter(Boolean);
    if (!current.length && !shade.ambiguous) {
      result = { ...result, color: shade.color, color_tone: null };
    }
    const colors = (result.color ?? "").split(",").map((c) => canonicalColor(c.trim()));
    if (colors.includes(shade.color)) {
      result = {
        ...result,
        color_shade: result.color_shade ?? shade.shade,
        color_shade_label: shade.label,
        color_shade_name: shade.name,
        color_tone: null,
      };
    }
  }
  const found = colorsInQuery(query);
  // Gemini a volte prende un colore negato per un colore voluto ("senza nessuna parte
  // marrone" -> color "marrone"): se nella domanda quel colore compare solo negato,
  // diventa il colore escluso.
  const wanted = (filters.color ?? "").split(",").map((c) => c.trim()).filter(Boolean);
  const negatedOnly = wanted.filter((c) => {
    const color = canonicalColor(c);
    return color && found.excluded.includes(color) && !found.colors.includes(color);
  });
  if (negatedOnly.length) {
    const kept = wanted.filter((c) => !negatedOnly.includes(c));
    result = {
      ...result,
      color: kept.length ? kept.join(", ") : null,
      excluded_color: result.excluded_color || canonicalColor(negatedOnly[0]),
    };
  }
  if (!result.color && !filters.excluded_color) {
    if (found.colors.length) result = { ...result, color: found.colors.join(", "), color_logic: found.logic };
    // Un colore che Gemini ha gia' messo in una caratteristica indesiderata
    // ("senza passante nero") riguarda quel dettaglio, non il colore del prodotto.
    const unwanted = (filters.unwanted_features ?? "").split(",").map((f) => f.trim()).filter((f) => /\s/.test(f));
    const excluded = found.excluded.filter(
      (color) => !unwanted.some((feature) => feature.split(/\s+/).some((word) => canonicalColor(word) === color)),
    );
    if (excluded.length) result = { ...result, excluded_color: excluded[0] };
    // "Colori chiari/scuri" senza un colore preciso.
    if (!found.colors.length && !result.color_tone) {
      const tone = toneInQuery(query);
      if (tone) result = { ...result, color_tone: tone };
    }
  }
  // "Bianche e nere" = tutti e due i colori nello stesso articolo; "bianche o nere" = uno dei
  // due. Gemini a volte legge il plurale ("felpe bianche e grigie") come due gruppi di
  // articoli: se i colori chiesti sono proprio quelli uniti nella domanda, vale la
  // congiunzione scritta.
  const joined = colorConjunction(query);
  const chosen = (result.color ?? "").split(",").map((c) => canonicalColor(c.trim())).filter(Boolean);
  if (joined && chosen.length > 1 && chosen.length === joined.colors.length
    && chosen.every((c) => joined.colors.includes(c!)) && result.color_logic !== joined.logic) {
    result = { ...result, color_logic: joined.logic };
  }
  // Esclusione categorica ("per niente nere"): se Gemini non l'ha indicata, la
  // riconosce la domanda stessa (vale anche senza Gemini).
  const bareColorUnwanted = (result.unwanted_features ?? "")
    .split(",")
    .some((f) => f.trim() && !/\s/.test(f.trim()) && canonicalColor(f.trim()));
  if (result.excluded_color_strict == null && (result.excluded_color || bareColorUnwanted) && isCategoricalExclusion(query)) {
    result = { ...result, excluded_color_strict: true };
  }
  return result;
}

/**
 * Un colore da solo tra le caratteristiche indesiderate ("ciabatte non nere" ->
 * unwanted_features "nero") escluderebbe ogni prodotto che lo nomina nella
 * descrizione, anche per un dettaglio (un passante nero su una ciabatta marrone).
 * Il colore escluso vale per il colore del prodotto: va in excluded_color.
 * Una caratteristica con piu' parole ("dettagli neri") resta com'e'.
 */
export function withColorExclusionsFixed(filters: Filters): Filters {
  if (!filters.unwanted_features) return filters;
  const features = filters.unwanted_features.split(",").map((f) => f.trim()).filter(Boolean);
  const colors = features.filter((f) => !/\s/.test(f) && canonicalColor(f));
  if (!colors.length) return filters;
  const rest = features.filter((f) => !colors.includes(f));
  return {
    ...filters,
    unwanted_features: rest.length ? rest.join(", ") : null,
    excluded_color: filters.excluded_color || canonicalColor(colors[0]),
  };
}

const stemOf = (word: string) => {
  const w = word.trim().toLowerCase();
  return w.length > 4 ? w.replace(/[aeiou]+$/, "") : w;
};

/**
 * `type_terms` serve per un tipo PIU' preciso della sottocategoria (zoccoli tra le
 * ciabatte). Se Gemini ci mette il nome della sottocategoria stessa ("pantaloni,
 * trousers, pants" per "pantaloni scuri"), il filtro scarterebbe i capi che non
 * ripetono quella parola nel testo (i jeans tra i pantaloni): in quel caso non vale.
 */
export function withoutCategoryTypeTerms(filters: Filters): Filters {
  if (!filters.type_terms) return filters;
  const category = [filters.sottocategoria, filters.product_type].filter(Boolean).map((c) => stemOf(String(c)));
  const terms = filters.type_terms.split(/[,;]/).map((t) => t.trim()).filter(Boolean);
  if (!terms.some((term) => category.includes(stemOf(term)))) return filters;
  return { ...filters, type_terms: null, similar_terms: null };
}

/**
 * La tipologia resta un filtro, ma deve essere quella che la sottocategoria ha nel
 * catalogo: se Gemini mette le ciabatte tra gli "accessori" mentre nel catalogo
 * sono "scarpe", vale il catalogo (anche nelle sotto-ricerche). ``typeOfSubcategory``
 * contiene solo le sottocategorie con una sola tipologia nel catalogo.
 */
export function withCatalogProductType(filters: Filters, typeOfSubcategory: Record<string, string>): Filters {
  const fix = (item: Filters): Filters => {
    const expected = item.sottocategoria ? typeOfSubcategory[String(item.sottocategoria).toLowerCase()] : undefined;
    return expected && String(item.product_type ?? "").toLowerCase() !== expected ? { ...item, product_type: expected } : item;
  };
  const fixed = fix(filters);
  return Array.isArray(filters.sub_queries) ? { ...fixed, sub_queries: filters.sub_queries.map(fix) } : fixed;
}

export { withinOneLetter };

/**
 * Rete di sicurezza per la categoria: se ne' Gemini ne' altro hanno indicato una
 * sottocategoria o una tipologia, una parola della domanda che e' il nome di una
 * sottocategoria del catalogo, anche al singolare o con un errore di battitura
 * ("ciabbatte", "zaino"), diventa la sottocategoria. Le parole negate ("senza
 * zaino") e quelle corte (troppi falsi simili) non contano. La parola esce dalle
 * parole chiave, che altrimenti la cercherebbero scritta sbagliata nel testo.
 */
export function withSubcategoryFromQuery(query: string, filters: Filters, subcategories: string[]): Filters {
  if (filters.sottocategoria || filters.product_type || filters.sub_queries?.length) return filters;
  const words = normalize(query).split(" ").filter(Boolean);
  const names = subcategories
    .map((original) => ({ original, name: normalize(original) }))
    .filter(({ name }) => name.length >= MIN_TYPO_LENGTH && !name.includes(" "));
  for (let index = 0; index < words.length; index++) {
    const word = words[index];
    if (word.length < MIN_TYPO_LENGTH || isNegated(words, index)) continue;
    const match = names.find(({ name }) => withinOneLetter(word, name));
    if (!match) continue;
    const rest = filters.search_keywords
      ? searchWords(filters.search_keywords).filter((w) => !withinOneLetter(w, match.name))
      : [];
    return { ...filters, sottocategoria: match.original, search_keywords: rest.length ? rest.join(" ") : null };
  }
  return filters;
}

// Altri nomi delle tipologie del catalogo (le tipologie stesse vengono dal database).
export const TYPE_SYNONYMS: Record<string, string[]> = {
  scarpe: ["scarpa", "calzature", "calzatura"],
  accessori: ["accessorio"],
  abbigliamento: ["vestiti", "vestiario"],
};

/**
 * Parola generica: se l'utente nomina solo una tipologia ("scarpe per la pioggia",
 * "accessori eleganti") e non una sottocategoria, si filtra per tipologia (tutte le
 * scarpe) e non per la sottocategoria scelta da Gemini (es. solo gli stivali). Le parole
 * di tipo di Gemini restano, ma solo per l'ordine; poi i vettori riordinano.
 *
 * La sottocategoria resta se la domanda la nomina davvero: il suo nome ("sneakers
 * impermeabili") o un nome composto con "da" ("scarpe da barca", "scarpe da ginnastica").
 * Un aggettivo accanto alla parola generica ("scarpe impermeabili") non basta.
 */
export function withGenericCategory(query: string, filters: Filters, productTypes: string[]): Filters {
  if (filters.model?.trim() || filters.product_code) return filters;
  const words = normalize(query).split(" ").filter(Boolean);
  const matches = (word: string, name: string) =>
    sameStem(word, name) || (word.length >= MIN_TYPO_LENGTH && withinOneLetter(word, name));
  const inQuery = (name: string) => words.some((word, index) => !isNegated(words, index) && matches(word, name));
  const typeNames = (type: string) => [normalize(type), ...(TYPE_SYNONYMS[normalize(type)] ?? [])];
  const generic = productTypes.find((type) => typeNames(type).some(inQuery));
  if (!generic) return filters;
  const genericNames = typeNames(generic);
  const isTypeWord = (word: string) => genericNames.some((name) => sameStem(word, name));
  const named = (phrase: string) => {
    const phraseWords = normalize(phrase).split(" ").filter(Boolean);
    const content = phraseWords.filter((w) => w.length > 2);
    if (!content.length || content.every(isTypeWord) || !content.every(inQuery)) return false;
    return !content.some(isTypeWord) || phraseWords.includes("da");
  };
  const namesItem = (item: Filters) =>
    Boolean(item.sottocategoria && named(item.sottocategoria)) || splitTerms(item.type_terms ?? "").some(named);
  const generalized = (item: Filters, extraSimilar: string[] = []): Filters => {
    const similar = [...new Set([
      ...splitTerms(item.similar_terms ?? ""), ...splitTerms(item.type_terms ?? ""), ...extraSimilar,
    ])];
    return { ...item, product_type: generic, sottocategoria: null, type_terms: null,
      similar_terms: similar.length ? similar.join(", ") : null };
  };

  // Sotto-ricerche che sono solo sottocategorie della stessa tipologia generica, scelte da
  // Gemini ("scarpe per la pioggia" -> stivali + scarpe): una sola ricerca su tutta la
  // tipologia, cosi' non restano fuori le sneakers Gore-Tex. Con articoli di tipologie
  // diverse ("scarpe e borse") o un capo nominato ("scarpe e stivali") restano separate.
  const subs = filters.sub_queries;
  if (subs?.length) {
    const sameType = subs.every((sub) => sub.product_type && normalize(sub.product_type) === normalize(generic)
      && !sub.model?.trim());
    if (!sameType || subs.some(namesItem)) return filters;
    const merged: Filters = { ...filters, sub_queries: null };
    // Filtri uguali in tutte le voci (colore, prezzo, caratteristiche...) valgono per la ricerca unica.
    const keys = new Set(subs.flatMap((sub) => Object.keys(sub)));
    for (const key of keys) {
      if (["sottocategoria", "type_terms", "similar_terms", "product_type", "sub_queries"].includes(key)) continue;
      const values = subs.map((sub) => JSON.stringify((sub as Record<string, unknown>)[key] ?? null));
      const first = (subs[0] as Record<string, unknown>)[key];
      if (first != null && values.every((v) => v === values[0]) && (merged as Record<string, unknown>)[key] == null) {
        (merged as Record<string, unknown>)[key] = first;
      }
    }
    return generalized(merged, subs.flatMap((sub) => [
      ...splitTerms(sub.type_terms ?? ""), ...splitTerms(sub.similar_terms ?? ""),
    ]));
  }
  if (!filters.sottocategoria || namesItem(filters)) return filters;
  return generalized(filters);
}

// Filtri che Gemini mette al livello della richiesta: valgono per ogni sotto-ricerca.
const SHARED_KEYS = ["model", "brand", "gender", "size", "min_price", "max_price", "only_on_sale"] as const;
// Le esclusioni dette una volta ("niente di nero", "non Diesel") valgono per ogni voce.
const SHARED_LISTS = [
  "required_features", "excluded_features", "styles", "similar_styles", "excluded_styles", "excluded_color",
  "excluded_material",
  "excluded_brand", "excluded_logo_brand", "excluded_merchant", "excluded_model",
] as const;

/**
 * Quello che Gemini scrive al livello generale vale per tutte le sotto-ricerche ("Nuptse
 * Retro 1996" divisa in giacche e gilet resta il modello Nuptse in entrambe; "scarpe per la
 * pioggia" resta impermeabile in ogni voce). Quello che scrive dentro una voce vale solo
 * per quella ("felpa bianca e scarpe impermeabili").
 */
export function withSharedFiltersInSubQueries(filters: Filters): Filters {
  if (!filters.sub_queries?.length) return filters;
  const top = filters as Record<string, unknown>;
  return {
    ...filters,
    sub_queries: filters.sub_queries.map((sub) => {
      const item = { ...sub } as Record<string, unknown>;
      for (const key of SHARED_KEYS) if (item[key] == null && top[key] != null) item[key] = top[key];
      for (const key of SHARED_LISTS) {
        const values = [...new Set([...splitTerms(String(item[key] ?? "")), ...splitTerms(String(top[key] ?? ""))])];
        item[key] = values.length ? values.join(", ") : null;
      }
      return item as Filters;
    }),
  };
}

/**
 * Dove stanno i colori, anche senza Gemini: "felpa bianca con dettagli neri" -> bianco
 * principale e nero secondario; "prevalentemente nera" -> nero principale (mai solo nei
 * secondari); "blu e nero come colori secondari" -> entrambi tra i secondari. I colori
 * dichiarati secondari escono da `color` e vanno in `secondary_color`.
 */
export function withColorRolesFromQuery(query: string, filters: Filters): Filters {
  if (filters.sub_queries?.length) return filters;
  const roles = colorRolesInQuery(query);
  const canonical = (value: string | null | undefined) =>
    splitTerms(value ?? "").map((c) => canonicalColor(c) ?? c.toLowerCase());
  const listed = canonical(filters.color);
  // Colori di una parte precisa ("cappuccio nero"): dalla domanda e da Gemini. Se Gemini
  // lo dice di un colore ambiguo ("giacca con zip nera"), decide Gemini.
  const geminiParts = splitTerms(filters.part_colors ?? "");
  const geminiPartColors = geminiParts.flatMap((p) => canonical(p.split(/\s+/).at(-1) ?? ""));
  const partOnly = [...new Set([
    ...roles.partOnly, ...geminiPartColors.filter((c) => roles.ambiguous.includes(c) || roles.partOnly.includes(c)),
  ])];
  const parts = [...new Set([...geminiParts, ...roles.parts])];
  // Gemini dice che i colori richiesti sono secondari: valgono come colori secondari.
  const allSecondary = filters.color_role === "secondario" ? listed : [];
  const moved = [...new Set([...canonical(filters.secondary_color), ...allSecondary, ...roles.secondary])];
  if (!moved.length && !roles.principal && !parts.length) return filters;
  const remaining = listed.filter((c) => !moved.includes(c) && !partOnly.includes(c));
  const role = filters.color_role === "principale" || roles.principal ? "principale" : null;
  const similar = [...new Set([...splitTerms(filters.similar_terms ?? ""), ...parts])];
  const semantic = filters.semantic_query?.trim();
  return {
    ...filters,
    color: remaining.length ? remaining.join(", ") : null,
    color_logic: remaining.length > 1 ? filters.color_logic ?? "AND" : null,
    color_role: remaining.length ? role : null,
    secondary_color: moved.length ? moved.join(", ") : null,
    ...(parts.length ? {
      // Il colore di una parte non e' nelle schede: lo cercano i vettori (foto e testo).
      part_colors: parts.join(", "),
      similar_terms: similar.join(", "),
      use_vectors: true,
      semantic_query: semantic && parts.every((p) => normalize(semantic).includes(normalize(p)))
        ? semantic : [semantic || query.trim(), ...parts].join(", "),
    } : {}),
  };
}

/**
 * "Non c'e' nel catalogo" vale solo per i tipi di capo ("costume da bagno"). Gemini non
 * conosce i prodotti: se l'utente nomina un modello, una marca o un codice, decide il
 * database (e se manca lo dice: "Non ho trovato il modello...").
 */
export function withNotInCatalogChecked(filters: Filters): Filters {
  const named = [filters, ...(filters.sub_queries ?? [])].some((f) => f.model?.trim() || f.brand?.trim() || f.product_code);
  return named && filters.not_in_catalog ? { ...filters, not_in_catalog: false } : filters;
}

// ---------------------------------------------------------------------------
// Reti di sicurezza sui filtri: valgono con e senza Gemini e non toccano i colori.

/** Stessa parola a meno della desinenza ("cappuccio"/"cappucci", "giacca"/"giacche"). */
export function sameStem(a: string, b: string): boolean {
  if (a === b) return true;
  const shorter = Math.min(a.length, b.length);
  if (shorter < 4) return false;
  let common = 0;
  while (common < shorter && a[common] === b[common]) common++;
  return common >= Math.max(4, shorter - 2);
}

const CURRENCY = "(?:euro|eur|€)";
const AMOUNT = "(\\d+(?:[.,]\\d{1,2})?)";
const SIZE_VALUE = "(xxs|xs|s|m|l|xl|xxl|xxxl|[2-5]xl|\\d{2}(?:[.,]5)?(?:x\\d{2})?)";

function priceText(query: string): string {
  return query.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "").replace(/€/g, " euro ").replace(/\s+/g, " ");
}

const amount = (value: string) => Number(value.replace(",", "."));

/**
 * Prezzo e taglia scritti nella domanda, se Gemini non li ha messi nei filtri:
 * "sotto 150 euro", "massimo 80€", "tra 50 e 100 euro", "oltre 100 euro",
 * "taglia M", "tg 42", "numero 43". Sono filtri SQL: decidono cosa puo' comparire.
 */
export function withPriceAndSizeFromQuery(query: string, filters: Filters): Filters {
  const text = priceText(query);
  const found: Filters = {};
  const between = text.match(new RegExp(`\\btra (?:i )?${AMOUNT} ?(?:${CURRENCY} )?e (?:i )?${AMOUNT} ?${CURRENCY}`));
  if (between) {
    found.min_price = amount(between[1]);
    found.max_price = amount(between[2]);
  } else {
    const max = text.match(new RegExp(
      `\\b(?:sotto(?: i| ai)?|meno di|massimo|max|al massimo|entro(?: i)?|fino a|non oltre|inferiore a|budget(?: di)?)` +
      ` ${AMOUNT}(?: ?${CURRENCY})?`,
    ));
    // "fino a"/"entro" senza valuta possono essere altro: serve la valuta.
    if (max && (!/^(?:entro|fino a)/.test(max[0]) || new RegExp(CURRENCY).test(max[0]))) found.max_price = amount(max[1]);
    const min = text.match(new RegExp(`\\b(?:sopra(?: i)?|oltre(?: i)?|piu di|almeno|minimo|a partire da) ${AMOUNT} ?${CURRENCY}`));
    if (min) found.min_price = amount(min[1]);
  }
  const size = text.match(new RegExp(`\\b(?:taglia|tg\\.?|tgl|size|misura|numero|num\\.?|n\\.) ?${SIZE_VALUE}\\b`));
  if (size) found.size = size[1].replace(",", ".");

  const fill = (item: Filters): Filters => ({
    ...item,
    ...(item.max_price == null && found.max_price != null ? { max_price: found.max_price } : {}),
    ...(item.min_price == null && found.min_price != null ? { min_price: found.min_price } : {}),
    ...(!item.size && found.size ? { size: found.size } : {}),
  });
  const result = fill(filters);
  return Array.isArray(filters.sub_queries) ? { ...result, sub_queries: filters.sub_queries.map(fill) } : result;
}

/**
 * Le caratteristiche indesiderate escludono prodotti: valgono solo se l'utente le ha
 * davvero negate ("senza cappuccio", "non imbottita"). Gemini a volte ci mette quelle
 * richieste ("felpe con cappuccio" -> cappuccio indesiderato): diventano caratteristiche
 * volute, che aiutano solo l'ordinamento. Quelle che l'utente non ha nominato vengono tolte.
 */
export function withUnwantedFeaturesChecked(query: string, filters: Filters): Filters {
  const check = (item: Filters): Filters => {
    if (!item.unwanted_features) return item;
    const words = normalize(query).split(" ").filter(Boolean);
    const negated: string[] = [];
    const wanted: string[] = [];
    const unknown: string[] = [];
    for (const feature of item.unwanted_features.split(",").map((f) => f.trim()).filter(Boolean)) {
      const featureWords = normalize(feature).split(" ").filter((w) => w.length > 2 && !NEGATIONS.has(w));
      const positions = words.flatMap((word, index) => (featureWords.some((fw) => sameStem(fw, word)) ? [index] : []));
      if (!featureWords.length || feature.toLowerCase() === "null") continue;
      const clean = featureWords.join(" ");
      if (positions.some((index) => isNegated(words, index))) negated.push(clean);
      else if (positions.length) wanted.push(clean);
      else unknown.push(clean);
    }
    // Sinonimi che Gemini ha aggiunto a una caratteristica voluta ("impermeabili" ->
    // "gore-tex, waterproof") restano come caratteristiche volute.
    if (wanted.length && !negated.length) wanted.push(...unknown);
    const similar = [...new Set([...(item.similar_terms ? splitTerms(item.similar_terms) : []), ...wanted])];
    return {
      ...item,
      unwanted_features: negated.length ? [...new Set(negated)].join(", ") : null,
      similar_terms: similar.length ? similar.join(", ") : (item.similar_terms ?? null),
    };
  };
  const result = check(filters);
  return Array.isArray(filters.sub_queries) ? { ...result, sub_queries: filters.sub_queries.map(check) } : result;
}

function splitTerms(value: string): string[] {
  return value.split(/[,;]/).map((t) => t.trim()).filter(Boolean);
}

/**
 * Modello nominato senza categoria ("Puma Speedcat", "Nuptse Retro 1996"): la
 * categoria l'ha indovinata Gemini e puo' essere sbagliata (le Speedcat sono
 * ballerine, la Nuptse anche un gilet). Filtra solo il modello, nel titolo. Se
 * l'utente ha scritto la categoria ("jeans 578") la categoria resta un filtro.
 * Dal modello si tolgono marca e categoria, che non sono nel titolo.
 */
export function withModelChecked(query: string, filters: Filters, subcategories: string[],
  categoryWords: string[] = []): Filters {
  if (!filters.model?.trim()) return filters;
  const words = normalize(query).split(" ").filter(Boolean);
  const names = (value: unknown) => normalize(value).split(" ").filter((w) => w.length >= 4);
  const named = (value: unknown) => names(value).some((n) => words.some((w) => sameStem(n, w)));
  const brandWords = new Set(normalize(filters.brand).split(" ").filter(Boolean));
  // Parole che dicono il tipo di capo: le sottocategorie del catalogo e i nomi di categoria della
  // tabella delle categorie trovati nella domanda ("giubbotto", "piumino"). Non sono un modello.
  const typeWords = [...subcategories, ...categoryWords].flatMap(names);
  const modelWords = normalize(filters.model).split(" ").filter(
    (w) => w && !brandWords.has(w) && !typeWords.some((c) => sameStem(c, w)) && !(filters.brand && sameStem(normalize(filters.brand).replace(/ /g, ""), w)),
  );
  const model = modelWords.join(" ") || null;
  const keepSub = Boolean(filters.sottocategoria) && named(filters.sottocategoria);
  const keepType = keepSub || (Boolean(filters.product_type) && named(filters.product_type));
  // La domanda e' solo il nome del modello (con marca e categoria): le parole del nome non sono
  // richieste di stile o di occasione ("Nuptse Retro 1996" non chiede lo stile vintage).
  const inName = new Set([...normalize(filters.model).split(" "), ...brandWords, ...normalize(filters.brand).split(" ")]);
  const onlyName = Boolean(model) && words.every((w) => w.length < 3 || inName.has(w)
    || typeWords.some((c) => sameStem(c, w)));
  const nameOnly: Partial<Filters> = onlyName ? {
    aesthetics: null, styles: null, similar_styles: null, formality: null, occasions: null, occasion_nodes: null,
    occasion_scope: null, occasion_steps: null, conditions: null,
  } : {};
  return {
    ...filters,
    ...nameOnly,
    model,
    sottocategoria: keepSub ? filters.sottocategoria : null,
    product_type: keepType ? filters.product_type : null,
    type_terms: keepSub ? filters.type_terms : null,
  };
}

/**
 * Un "tipo di capo" con un numero non e' un tipo di capo ma un modello ("Kinvara 1",
 * "578", "Air Max 90"): diventa il modello, che deve essere nel titolo. Cosi' un
 * modello che non c'e' non mostra di nascosto un altro prodotto della stessa marca.
 */
export function withModelFromTypeTerms(filters: Filters): Filters {
  if (filters.model?.trim() || !filters.type_terms) return filters;
  const terms = splitTerms(filters.type_terms);
  const numbered = terms.filter((t) => /\d/.test(t) && !/[/%]/.test(t)).sort((a, b) => b.length - a.length);
  if (!numbered.length) return filters;
  const model = numbered[0];
  const modelWords = normalize(model).split(" ").filter((w) => /[a-z]/.test(w));
  const rest = terms.filter((t) => !/\d/.test(t) && !normalize(t).split(" ").some((w) => modelWords.includes(w)));
  return { ...filters, model, type_terms: rest.length ? rest.join(", ") : null };
}

const NOT_MODEL_BEFORE = new Set([
  "taglia", "tg", "tgl", "size", "misura", "numero", "num", "n", "sotto", "meno", "massimo", "max", "entro",
  "oltre", "almeno", "minimo", "tra", "budget", "spendere", "costo", "prezzo",
]);
const NOT_MODEL_AFTER = new Set(["euro", "eur", "anni", "pezzi", "paia", "cm", "mm", "x"]);

/**
 * Modello scritto nella domanda e non indicato da Gemini: un numero che non e'
 * prezzo, taglia, quantita' o EAN, con la parola che lo precede ("Kinvara 1",
 * "Chuck 70"); dopo la marca o la categoria vale il solo numero ("Levi's 578").
 */
export function withModelFromQuery(query: string, filters: Filters, subcategories: string[]): Filters {
  if (filters.model?.trim() || filters.product_code || filters.sub_queries?.length) return filters;
  const words = normalize(query.toLowerCase().replace(/€/g, " euro ")).split(" ").filter(Boolean);
  const brandWords = new Set(normalize(filters.brand).split(" ").filter(Boolean));
  const categoryWords = subcategories.flatMap((s) => normalize(s).split(" ").filter((w) => w.length >= 4));
  const isCategory = (w: string) => categoryWords.some((c) => sameStem(c, w));
  for (let i = 1; i < words.length; i++) {
    const word = words[i];
    if (!/^\d{1,4}$/.test(word)) continue;
    const before = words[i - 1];
    const after = words[i + 1];
    if (NOT_MODEL_BEFORE.has(before) || (after && (NOT_MODEL_AFTER.has(after) || isCategory(after)))) continue;
    // Prima del numero una parola che non dice niente ("voglio 2", "di 3"): non e' un modello.
    const plainBefore = brandWords.has(before) || isCategory(before) || canonicalColor(before) != null;
    if (!plainBefore && !searchWords(before).length) continue;
    const model = plainBefore ? word : `${before} ${word}`;
    return { ...filters, model };
  }
  return filters;
}

export const GENDER_WORDS: Record<string, string> = {
  donna: "donna", donne: "donna", femminile: "donna", femminili: "donna", lei: "donna", ragazza: "donna", signora: "donna",
  uomo: "uomo", uomini: "uomo", maschile: "uomo", maschili: "uomo", lui: "uomo", ragazzo: "uomo",
};

/**
 * Genere scritto nella domanda ("da donna", "maschile"), se Gemini non l'ha messo.
 * Un genere negato ("non da donna") non vale; due generi diversi ("uomo e donna") nemmeno.
 */
export function withGenderFromQuery(query: string, filters: Filters): Filters {
  if (filters.gender) return filters;
  const words = normalize(query).split(" ").filter(Boolean);
  // "non da donna", "non per uomo": la preposizione sta tra la negazione e il genere.
  const negated = (i: number) => isNegated(words, i) || (["da", "per"].includes(words[i - 1]) && isNegated(words, i - 1));
  const found = new Set(words.flatMap((w, i) => (GENDER_WORDS[w] && !negated(i) ? [GENDER_WORDS[w]] : [])));
  return found.size === 1 ? { ...filters, gender: [...found][0] } : filters;
}

/**
 * Materiale scritto nella domanda ("cintura in pelle", "stivali di gomma"), se Gemini
 * non l'ha messo: solo i materiali che i negozi indicano nel catalogo, mai se negati.
 */
export function withMaterialFromQuery(query: string, filters: Filters, materials: string[]): Filters {
  if (filters.material || filters.sub_queries?.length) return filters;
  const words = normalize(query).split(" ").filter(Boolean);
  const names = [...new Set(materials.map((m) => normalize(m)).filter((m) => m.length >= 4 && !m.includes(" ")))];
  const found = names.filter((name) => words.some((w, i) => sameStem(w, name) && !isNegated(words, i)));
  return found.length === 1 ? { ...filters, material: found[0] } : filters;
}

/**
 * Codice EAN/GTIN (8-14 cifre) nella domanda: si cerca quel prodotto preciso,
 * senza gli altri filtri indovinati.
 */
export function withProductCodeFromQuery(query: string, filters: Filters): Filters {
  const code = query.replace(/[\s-]/g, " ").match(/(?<!\d)(\d{8,14})(?!\d)/);
  return code ? { product_code: code[1], in_stock_only: true } : filters;
}

/** Prima i prodotti piu' sicuri (2 alta, 1 buona, 0 media); l'ordine dentro ogni gruppo resta. */
export function surestFirst(items: Scored[], sure: Map<number, number>): Scored[] {
  const level = (item: Scored) => sure.get(Number(item.row.id)) ?? 2;
  return [2, 1, 0, -1].flatMap((value) => items.filter((item) => level(item) === value));
}

/**
 * Ricerca e ordinamento per parole e attributi. Si mostrano solo i prodotti che rispettano
 * tutti i filtri: niente ripieghi su occasioni vicine, caratteristiche mancanti o tipi
 * simili. Se i prodotti sono pochi, le domande simili le prepara Gemini (search.ts).
 */
/**
 * I filtri cosi' come arrivano alla query SQL. Li usano sia la ricerca (queryAndRank) sia i
 * conteggi dei pulsanti (countFound): un pulsante che conta almeno un prodotto lo trova davvero.
 */
export function queryFilters(filters: Filters): Filters {
  return withoutCategoryTypeTerms(withColorExclusionsFixed(filters));
}

/**
 * Le parole chiave servono a ordinare dentro una categoria, non a svuotarla: se con le parole
 * non si trova niente si riprova senza. Stessa regola per la ricerca e per i conteggi.
 */
export function keywordFallback(filters: Filters): Filters | null {
  return filters.search_keywords && (filters.sottocategoria || filters.product_type)
    ? { ...filters, search_keywords: null } : null;
}

/**
 * ``itemLabel``: con piu' articoli nella stessa domanda, il nome della parte ("scarpe di colore
 * bianco"), cosi' il messaggio dice quale articolo manca.
 */
export async function queryAndRank(filters: Filters, limit: number, runQuery: RunQuery, itemLabel?: string): Promise<Ranked> {
  filters = queryFilters(filters);
  let rows = await runQuery(filters, limit, 0);
  const retry = keywordFallback(filters);
  if (!rows.length && retry) rows = await runQuery(retry, limit, 0);
  const items = rankProducts(rows as unknown as Record<string, unknown>[], filters).map((r) => ({
    row: rows[r.position],
    score: r.score,
    reasons: r.reasons,
  }));
  const colorNote = await colorMessage(filters, rows, runQuery, limit, itemLabel);
  const missingModel = !rows.length && filters.model ? filters.model : undefined;
  return { items, colorNote, missingModel };
}


/**
 * Messaggi onesti sul colore (un solo colore richiesto), solo quando non c'e' nessun risultato:
 * - ci sono articoli di quel colore ma solo di altre tonalita': lo dice (quali);
 * - manca proprio quel colore (con gli altri filtri ci sarebbero articoli): lo dice, senza
 *   mostrare altro di nascosto.
 * Con dei risultati non serve nessun messaggio: ogni prodotto mostrato rispetta gia' tutti i
 * filtri, compresi la tonalita' e il nome della sfumatura (anche quello letto da Gemini).
 */
async function colorMessage(
  filters: Filters, rows: CatalogRow[], runQuery: RunQuery, limit: number, itemLabel?: string,
): Promise<string | undefined> {
  const colors = (filters.color ?? "").split(",").map((c) => canonicalColor(c.trim())).filter(Boolean) as string[];
  if (colors.length !== 1) return undefined;
  const [color] = colors;
  const label = filters.color_shade_label;
  if (rows.length) return undefined;
  // Ci sono articoli di quel colore, ma solo di altre tonalita': lo si dice (quali).
  if (filters.color_shade) {
    const otherShades = await runQuery({ ...filters, color_shade: null, color_shade_name: null }, Math.min(limit, 30), 0);
    if (otherShades.length) {
      const name = itemLabel ?? label ?? `${color} ${filters.color_shade}`;
      const words: Record<string, string> = { chiaro: "chiari", medio: "di tonalita' media", scuro: "scuri" };
      const found = [...new Set(otherShades.map((row) => (row.shade ? words[row.shade] ?? row.shade : "di tonalita' non indicata")))];
      return `Non ho trovato ${itemLabel ? "" : "articoli "}${name}: ci sono solo ${colorPlural(color)} ${found.join(" o ")}.`;
    }
  }
  const noColor = { ...filters, color: null, color_logic: null, color_shade: null, color_tone: null, color_role: null };
  const withoutColor = await runQuery(noColor, Math.min(limit, 1), 0);
  if (!withoutColor.length) return undefined;
  // Il colore c'e', ma solo in minor quantita' (colore secondario): lo si dice.
  if (filters.color_role !== "secondario") {
    const asSecondary = await runQuery(
      { ...noColor, secondary_color: [filters.secondary_color, color].filter(Boolean).join(", ") }, Math.min(limit, 1), 0,
    );
    if (asSecondary.length) {
      return `Non ho trovato ${itemLabel ?? `articoli ${colorPlural(color)}`} che rispettino gli altri filtri: ` +
        `ce ne sono con il ${color} solo come colore secondario (in minor quantita').`;
    }
  }
  if (itemLabel) return `Non ho trovato ${itemLabel} che rispettino gli altri filtri.`;
  return label && label !== color
    ? `Non ho trovato articoli ${label} ne' altri articoli ${colorPlural(color)} che rispettino gli altri filtri.`
    : `Non ho trovato articoli ${colorPlural(color)} che rispettino gli altri filtri.`;
}

// ---------------------------------------------------------------------------
// Ricerca ibrida (fase 2): i vettori cambiano solo l'ordine, mai cosa compare.

/**
 * Testo da trasformare in vettore: la frase ripulita scritta da Gemini. Se manca
 * (non dovrebbe: e' un campo obbligatorio), la domanda senza parole di contorno e senza
 * le parti negate. Vuoto se Gemini non ha chiesto la ricerca per significato.
 */
export function semanticText(filters: Filters, query: string): string {
  if (!filters.use_vectors) return "";
  return filters.semantic_query?.trim() || searchWords(query).join(" ") || query.trim();
}

/** Costante della Reciprocal Rank Fusion: piu' alta, piu' le due classifiche contano allo stesso modo. */
export const FUSION_K = 10;
/** Quanti dei primi per significato ricevono il motivo "simile per significato". */
const SEMANTIC_REASON_TOP = 3;

/**
 * Unisce alla pari la classifica per parole e attributi con le classifiche per
 * significato (somiglianza con la foto, somiglianza con il testo): per ogni
 * classifica si somma 1/(K+posizione) (Reciprocal Rank Fusion). Sommare le posizioni,
 * e non i valori di somiglianza, mette foto e testo sulla stessa scala. Vince chi e'
 * messo bene su piu' fronti. Gli stessi prodotti, in un altro ordine: nessuno viene
 * aggiunto o tolto. Un prodotto senza un vettore riceve in quella classifica una
 * posizione neutra (a meta'): non e' ne' premiato ne' punito.
 */
export function fuseWithSimilarity(items: Scored[], ...similarities: Map<number, number>[]): Scored[] {
  // Posizione "a pari merito": valori uguali, stessa posizione (1 + quanti sono davanti).
  const tiedRank = (values: number[], value: number) => 1 + values.filter((v) => v > value).length;
  const rankings = similarities
    .map((similarity) => {
      const values = items.filter((item) => similarity.has(item.row.id)).map((item) => similarity.get(item.row.id)!);
      const rank = new Map(
        items.filter((item) => similarity.has(item.row.id))
          .map((item) => [item.row.id, tiedRank(values, similarity.get(item.row.id)!)]),
      );
      return { rank, neutral: (values.length + 1) / 2 };
    })
    .filter(({ rank }) => rank.size);
  if (!rankings.length) return items;
  const scores = items.map((item) => item.score);
  return items
    .map((item, index) => {
      let fused = 1 / (FUSION_K + tiedRank(scores, item.score));
      let semanticTop = false;
      for (const { rank, neutral } of rankings) {
        const position = rank.get(item.row.id);
        fused += 1 / (FUSION_K + (position ?? neutral));
        if (position != null && position <= SEMANTIC_REASON_TOP) semanticTop = true;
      }
      const reasons = semanticTop ? [...item.reasons, "simile per significato"] : item.reasons;
      return { item: { ...item, reasons }, fused, index };
    })
    .sort((a, b) => b.fused - a.fused || a.index - b.index)
    .map(({ item }) => item);
}

/**
 * La sfumatura proposta da Gemini, tenuta solo se e' coerente con il colore chiesto e se esiste:
 * nell'albero o tra le sfumature dei prodotti (catalogNames: nome -> colore madre). Senza
 * catalogNames (non ancora letti) un nome che l'albero non ha resta da controllare dopo.
 */
export function withShadeFromAI(filters: Filters, catalogNames?: Record<string, string>): Filters {
  const name = (filters.color_shade_name ?? "").toLowerCase();
  if (!name) return filters;
  const family = shadeFamilies().find((f) => f.name === name);
  if (!family && !catalogNames) return filters;
  const base = family?.color ?? catalogNames?.[name];
  const colors = (filters.color ?? "").split(",").map((c) => canonicalColor(c.trim())).filter(Boolean);
  if (!base || colors.length !== 1 || colors[0] !== base || filters.sub_queries?.length) {
    return { ...filters, color_shade_name: null, color_shade_label: null };
  }
  const named = {
    ...filters, color_shade_name: name, color_shade_label: filters.color_shade_label ?? name, color_tone: null,
  };
  if (family) return { ...named, color_shade: filters.color_shade ?? family.shade };
  // Sfumatura dei prodotti: si cerca con il suo nome, come se l'utente l'avesse scritta.
  return { ...named, color_name_terms: filters.color_name_terms ?? name };
}

/**
 * Il colore di Gemini per un nome che il sito non conosce vale solo se e' uno e l'utente ha detto
 * che quella parola e' un colore ("color salvia", "colore tortora"). "Pantaloni scuri" con dei
 * colori scelti da Gemini (anche con una sfumatura): non vale, resta il tono.
 */
export function colorNamedForAI(query: string, filters: Filters): boolean {
  const colors = (filters.color ?? "").split(",").map((c) => canonicalColor(c.trim())).filter(Boolean);
  return colors.length === 1 && (namesUnknownColor(query) || colorWordInQuery(query, filters.color_word));
}

/**
 * Le parole che Gemini dice di aver letto come colore ("salvia") ci sono davvero nella domanda, non
 * negate, e non sono solo un tono ("scuri") o una parola come "colore": allora il colore e' nominato.
 */
export function colorWordInQuery(query: string, colorWord: string | null | undefined): boolean {
  const asked = normalize(colorWord ?? "").split(" ").filter(Boolean);
  if (!asked.length || asked.every((w) => isToneWord(w))) return false;
  const words = normalize(query).split(" ").filter(Boolean);
  for (let i = 0; i + asked.length <= words.length; i++) {
    if (asked.every((w, j) => words[i + j] === w) && !isNegated(words, i)) return true;
  }
  return false;
}

/** Un colore scritto da Gemini come colore del database ("Blu navy" -> "blu"), o null se non c'e'. */
function knownColor(value: string): string | null {
  return canonicalColor(value) ?? value.trim().split(/\s+/).map((w) => canonicalColor(w)).find(Boolean) ?? null;
}

/**
 * Solo colori madre del database nei filtri dei colori: un colore che non c'e' ("salvia") non
 * filtra mai (darebbe zero prodotti). Se Gemini non l'ha tradotto, quel colore si toglie.
 */
export function withKnownColors(filters: Filters): Filters {
  const fields = ["color", "secondary_color", "excluded_color"] as const;
  let result = filters;
  for (const field of fields) {
    const raw = filters[field];
    if (!raw) continue;
    const parts = raw.split(",").map((c) => c.trim()).filter(Boolean);
    if (parts.every((c) => canonicalColor(c))) continue;
    const known = [...new Set(parts.map(knownColor).filter((c): c is string => Boolean(c)))];
    result = { ...result, [field]: known.length ? known.join(", ") : null };
  }
  if (result.color !== filters.color && !result.color) result = { ...result, color_logic: null };
  if (filters.sub_queries?.length) {
    result = { ...result, sub_queries: filters.sub_queries.map((part) => withKnownColors(part)) };
  }
  return result;
}
