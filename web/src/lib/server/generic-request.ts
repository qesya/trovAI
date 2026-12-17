import type { Filters } from "../types";
import { normalize } from "../keywords.ts";
import { categoryMatches, type CategoryVocabulary } from "./categories.ts";
import type { Scored } from "./search-core.ts";

// Richieste generiche ("outfit da montagna", "qualcosa per un matrimonio", "look
// invernale"): l'utente non nomina gli articoli, li sceglie Gemini. Se Gemini sceglie
// categorie che nel catalogo non hanno lo stile chiesto, quelle voci restano vuote e i
// prodotti giusti di altre categorie (un gilet, uno zaino) non escono. Quindi:
// - gli articoli nominati dall'utente ("una giacca e un cappello outdoor") restano
//   ricerche separate, una per articolo;
// - le voci scelte da Gemini diventano una sola ricerca in tutto il catalogo, con lo
//   stile e le caratteristiche chiesti, e i risultati alternano le categorie.

// Parole di una richiesta generica: senza una di queste le categorie scelte da Gemini
// restano (potrebbe aver capito un capo che non conosciamo, es. "kway" -> giacche).
const GENERIC_WORDS = /\b(outfit|look|qualcosa|abbigliamento|capi|vestiti|vestirmi|vestire|cose|roba|completo|tenuta|indossare|mettere|guardaroba)\b/;

export function isGenericRequest(query: string): boolean {
  return GENERIC_WORDS.test(normalize(query));
}

export interface NamedCategories {
  subcategories: Set<string>;
  productTypes: Set<string>;
}

/** Categorie che l'utente ha nominato davvero (nomi della tabella e sottocategorie del catalogo). */
export function namedCategories(
  query: string, vocab: CategoryVocabulary | null, brands: string[], subcategories: string[],
): NamedCategories {
  const named: NamedCategories = { subcategories: new Set(), productTypes: new Set() };
  if (vocab) {
    for (const { term } of categoryMatches(query, vocab, brands)) {
      if (term.sottocategoria) named.subcategories.add(normalize(term.sottocategoria));
      else if (term.product_type) named.productTypes.add(normalize(term.product_type));
    }
  }
  const words = ` ${normalize(query)} `;
  for (const sub of subcategories) {
    if (words.includes(` ${normalize(sub)} `)) named.subcategories.add(normalize(sub));
  }
  return named;
}

const CATEGORY_KEYS = ["sottocategoria", "product_type", "type_terms", "similar_terms", "sub_queries"];
// Una ricerca generica in tutto il catalogo ha senso solo con un filtro che la restringe.
const NARROWING_KEYS = [
  "styles", "occasion_scope", "required_features", "color", "color_tone",
  // Facce: formalita', condizioni filtrano; l'occasione (albero) ordina per vicinanza.
  "formality", "conditions", "occasion_order",
] as const;

function isNamed(item: Filters, named: NamedCategories): boolean {
  if (item.sottocategoria) return named.subcategories.has(normalize(item.sottocategoria));
  if (item.product_type) return named.productTypes.has(normalize(item.product_type));
  return true;
}

/** Filtri uguali in tutte le voci (stile, caratteristiche, colore, prezzo...), senza la categoria. */
function sharedFilters(items: Filters[], top: Filters): Filters {
  const merged: Filters = { ...top, sub_queries: null };
  const keys = new Set(items.flatMap((item) => Object.keys(item)));
  for (const key of keys) {
    if (CATEGORY_KEYS.includes(key)) continue;
    const values = items.map((item) => JSON.stringify((item as Record<string, unknown>)[key] ?? null));
    const first = (items[0] as Record<string, unknown>)[key];
    if (first != null && values.every((v) => v === values[0])) (merged as Record<string, unknown>)[key] = first;
  }
  const types = new Set(items.map((item) => normalize(item.product_type)));
  merged.product_type = types.size === 1 ? items[0].product_type ?? null : null;
  merged.sottocategoria = null;
  merged.type_terms = null;
  return merged;
}

/**
 * Richiesta generica: le voci con una categoria che l'utente non ha nominato diventano
 * una sola ricerca senza categoria (generic_request), se hanno uno stile, una
 * caratteristica o un colore in comune. Le voci nominate restano com'erano.
 */
export function withGenericRequest(query: string, filters: Filters, named: NamedCategories): Filters {
  if (!isGenericRequest(query)) return filters;
  const subs = filters.sub_queries;
  if (Array.isArray(subs) && subs.length > 1) {
    const chosen = subs.filter((sub) => !isNamed(sub, named));
    if (!chosen.length) return filters;
    const generic = { ...sharedFilters(chosen, {}), generic_request: true };
    if (!NARROWING_KEYS.some((key) => generic[key])) return filters;
    const kept = subs.filter((sub) => isNamed(sub, named));
    return kept.length
      ? { ...filters, sub_queries: [...kept, generic] }
      : { ...sharedFilters(chosen, filters), ...generic, sub_queries: null };
  }
  // Una sola ricerca: via la sottocategoria scelta da Gemini (la tipologia resta).
  if (filters.sottocategoria && !isNamed(filters, named) && NARROWING_KEYS.some((key) => filters[key])) {
    return { ...filters, sottocategoria: null, type_terms: null, generic_request: true };
  }
  return filters;
}

/** Prima i prodotti con lo stile chiesto, poi quelli di uno stile molto simile. */
export function exactStyleFirst(items: Scored[], byStyle: Map<number, number>): Scored[] {
  const exact = (item: Scored) => (byStyle.get(Number(item.row.id)) ?? 0) > 0;
  return [...items.filter(exact), ...items.filter((item) => !exact(item))];
}

const MAX_SAME_IN_A_ROW = 2;

/**
 * Richiesta generica: categorie variate senza perdere la pertinenza. A ogni posto va il
 * prodotto piu' pertinente rimasto la cui categoria non occupa gia' gli ultimi due posti
 * (mai tre giacche di fila); un prodotto dello stile esatto (``exact``) viene sempre
 * prima di uno di stile solo simile, anche se cosi' la categoria si ripete.
 */
export function diversifyByCategory(items: Scored[], exact: (item: Scored) => boolean = () => true): Scored[] {
  const category = (item: Scored) => normalize(item.row.sottocategoria ?? item.row.product_type ?? "");
  const rest = [...items];
  const result: Scored[] = [];
  while (rest.length) {
    const recent = result.slice(-MAX_SAME_IN_A_ROW).map(category);
    const blocked = (item: Scored) => recent.length === MAX_SAME_IN_A_ROW && recent.every((c) => c === category(item));
    const tier = exact(rest[0]);
    const index = rest.findIndex((item) => exact(item) === tier && !blocked(item));
    result.push(...rest.splice(index >= 0 ? index : 0, 1));
  }
  return result;
}
