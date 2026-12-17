import type { Filters } from "../types";
import { canonicalColor } from "../colors.ts";
import { normalize } from "../keywords.ts";
import { brandPositions, type CategoryVocabulary, isNegatedWord, matchesTerm } from "./categories.ts";
import { GENDER_WORDS, sameStem } from "./search-core.ts";

// Esclusioni: tutto cio' che l'utente puo' chiedere puo' anche escluderlo. Ogni filtro
// ha il suo contrario:
//   colore -> excluded_color            materiale -> excluded_material
//   marca -> excluded_brand             categoria -> excluded_sottocategoria / excluded_product_type
//   genere -> excluded_gender           negozio -> excluded_merchant
//   caratteristica -> excluded_features stile -> excluded_styles (features.ts)
// Una parola negata ("non di pelle", "non Diesel", "che non siano sneakers", "non da
// donna", "non nere ne' marroni") diventa il filtro di esclusione della sua dimensione e
// non viene mai usata come richiesta (ne' filtro ne' parola da cercare). Vale con Gemini
// (rete di sicurezza) e senza.

export interface ExclusionContext {
  categories: CategoryVocabulary | null;
  brands: string[];
  subcategories: string[];
  materials: string[];
  merchants: string[];
}

export interface Exclusions {
  colors: string[];
  materials: string[];
  brands: string[];
  subcategories: string[];
  productTypes: string[];
  genders: string[];
  merchants: string[];
  /** Marche di cui non si vuole il logo ("ma non il logo Lacoste"): la marca resta, il suo logo visibile no. */
  logoBrands: string[];
  /** Posizioni delle parole della domanda gia' tradotte in un'esclusione. */
  positions: Set<number>;
}

/** Nomi di piu' parole ("polo ralph lauren", "the north face") con la prima parola negata. */
function negatedPhrases(words: string[], names: string[], taken: Set<number>): { name: string; positions: number[] }[] {
  const found: { name: string; positions: number[] }[] = [];
  const sorted = [...new Set(names)].map((name) => ({ name, parts: normalize(name).split(" ").filter(Boolean) }))
    .filter(({ parts }) => parts.length)
    .sort((a, b) => b.parts.length - a.parts.length);
  for (const { name, parts } of sorted) {
    for (let i = 0; i + parts.length <= words.length; i++) {
      const positions = parts.map((_, j) => i + j);
      if (positions.some((p) => taken.has(p)) || !isNegatedWord(words, i)) continue;
      if (!parts.every((part, j) => words[i + j] === part)) continue;
      found.push({ name, positions });
      positions.forEach((p) => taken.add(p));
    }
  }
  return found;
}

/** Cose negate nella domanda, per dimensione. */
export function exclusionsInQuery(query: string, ctx: ExclusionContext): Exclusions {
  const words = normalize(query).split(" ").filter(Boolean);
  const result: Exclusions = {
    colors: [], materials: [], brands: [], subcategories: [], productTypes: [], genders: [], merchants: [],
    logoBrands: [], positions: new Set<number>(),
  };
  const add = (list: string[], value: string, positions: number[]) => {
    if (!list.includes(value)) list.push(value);
    positions.forEach((p) => result.positions.add(p));
  };
  const taken = new Set<number>();
  // Marche e negozi prima: "non Polo Ralph Lauren" e' una marca, non la categoria polo.
  // "non il logo Lacoste", "senza il logo della Nike": e' il logo che non si vuole, non la marca.
  const skip = (j: number) => {
    while (j >= 0 && ["del", "della", "dello", "di", "il", "lo", "la", "l", "dalla", "un", "alcun"].includes(words[j])) j -= 1;
    return j;
  };
  for (const brand of ctx.brands) {
    const parts = normalize(brand).split(" ").filter(Boolean);
    if (!parts.length) continue;
    for (let i = 0; i + parts.length <= words.length; i++) {
      if (!parts.every((part, k) => words[i + k] === part)) continue;
      const logo = skip(i - 1);
      if (!["logo", "loghi", "simbolo", "marchio"].includes(words[logo])) continue;
      const before = skip(logo - 1);
      if (!["non", "senza", "niente", "nessun", "ne", "no"].includes(words[before])) continue;
      const positions = [before, ...Array.from({ length: i + parts.length - logo }, (_, k) => logo + k)];
      add(result.logoBrands, brand, positions);
      positions.forEach((p) => taken.add(p));
    }
  }
  for (const { name, positions } of negatedPhrases(words, ctx.brands, taken)) add(result.brands, name, positions);
  for (const { name, positions } of negatedPhrases(words, ctx.merchants, taken)) add(result.merchants, name, positions);
  const brandWords = brandPositions(words, ctx.brands);
  // Categorie (nomi della tabella, poi le sottocategorie del catalogo).
  if (ctx.categories) {
    for (const term of ctx.categories.terms) {
      for (let i = 0; i + term.words.length <= words.length; i++) {
        const positions = term.words.map((_, j) => i + j);
        if (positions.some((p) => taken.has(p) || brandWords.has(p)) || !isNegatedWord(words, i)) continue;
        if (!term.words.every((w, j) => matchesTerm(words[i + j], w))) continue;
        if (term.sottocategoria) add(result.subcategories, term.sottocategoria, positions);
        else if (term.product_type) add(result.productTypes, term.product_type, positions);
        positions.forEach((p) => taken.add(p));
      }
    }
  }
  const subcategories = ctx.subcategories.map((s) => ({ original: s, name: normalize(s) })).filter(({ name }) => name && !name.includes(" "));
  const materials = ctx.materials.map((m) => normalize(m)).filter((m) => m.length >= 4 && !m.includes(" "));
  words.forEach((word, index) => {
    if (taken.has(index) || brandWords.has(index) || !isNegatedWord(words, index)) return;
    const color = canonicalColor(word);
    if (color) return add(result.colors, color, [index]);
    if (GENDER_WORDS[word]) return add(result.genders, GENDER_WORDS[word], [index]);
    const material = materials.find((m) => sameStem(word, m));
    if (material) return add(result.materials, material, [index]);
    const subcategory = subcategories.find(({ name }) => sameStem(word, name) || matchesTerm(word, name));
    if (subcategory) return add(result.subcategories, subcategory.original, [index]);
  });
  return result;
}

const splitList = (value: string | null | undefined) => (value ?? "").split(",").map((v) => v.trim()).filter(Boolean);
const joinList = (values: string[]) => (values.length ? [...new Set(values)].join(", ") : null);
const compact = (value: unknown) => normalize(value).replace(/ /g, "");

/**
 * Applica le esclusioni scritte nella domanda: si aggiungono a quelle gia' indicate (da
 * Gemini), tolgono lo stesso valore dai filtri voluti e dalle parole da cercare.
 */
export function withExclusionsFromQuery(query: string, filters: Filters, ctx: ExclusionContext): Filters {
  const found = exclusionsInQuery(query, ctx);
  const merged: Filters = { ...filters };
  const extend = (key: keyof Filters, values: string[]) => {
    (merged as Record<string, unknown>)[key] = joinList([...splitList(filters[key] as string | null), ...values]);
  };
  extend("excluded_color", found.colors);
  extend("excluded_material", found.materials);
  extend("excluded_brand", found.brands);
  extend("excluded_logo_brand", found.logoBrands);
  // Il logo escluso non esclude la marca (anche se Gemini l'ha messa tra le marche escluse).
  const logoBrands = splitList(merged.excluded_logo_brand).map(compact);
  if (logoBrands.length) merged.excluded_brand = joinList(splitList(merged.excluded_brand).filter((b) => !logoBrands.includes(compact(b))));
  extend("excluded_sottocategoria", found.subcategories);
  extend("excluded_product_type", found.productTypes);
  extend("excluded_merchant", found.merchants);
  // Due generi esclusi insieme ("ne' da uomo ne' da donna") non lasciano niente: non si applicano.
  const genders = [...new Set([...splitList(filters.excluded_gender), ...found.genders])];
  merged.excluded_gender = genders.length === 1 ? genders[0] : filters.excluded_gender ?? null;

  // Un valore escluso non puo' essere anche voluto.
  const excludedColors = splitList(merged.excluded_color).map((c) => canonicalColor(c) ?? c);
  const keptColors = splitList(merged.color).filter((c) => !excludedColors.includes(canonicalColor(c) ?? c));
  if (keptColors.length !== splitList(merged.color).length) {
    merged.color = joinList(keptColors);
    if (keptColors.length < 2) merged.color_logic = null;
  }
  const keptMaterials = splitList(merged.material)
    .filter((m) => !splitList(merged.excluded_material).some((x) => sameStem(normalize(m), normalize(x))));
  if (keptMaterials.length !== splitList(merged.material).length) merged.material = joinList(keptMaterials);
  if (merged.brand && splitList(merged.excluded_brand).some((b) => compact(b) === compact(merged.brand))) merged.brand = null;
  if (merged.sottocategoria
      && splitList(merged.excluded_sottocategoria).some((s) => normalize(s) === normalize(merged.sottocategoria))) {
    merged.sottocategoria = null;
  }
  if (merged.product_type
      && splitList(merged.excluded_product_type).some((t) => normalize(t) === normalize(merged.product_type))) {
    merged.product_type = null;
  }
  if (merged.gender && merged.excluded_gender && normalize(merged.gender) === normalize(merged.excluded_gender)) {
    merged.gender = null;
  }
  if (merged.merchant && splitList(merged.excluded_merchant).some((m) => compact(m) === compact(merged.merchant))) {
    merged.merchant = null;
  }

  // Le parole escluse non si cercano nel testo.
  if (found.positions.size && merged.search_keywords) {
    const words = normalize(query).split(" ").filter(Boolean);
    const excludedWords = new Set([...found.positions].map((p) => words[p]));
    const kept = normalize(merged.search_keywords).split(" ").filter((w) => w && !excludedWords.has(w));
    merged.search_keywords = kept.length ? kept.join(" ") : null;
  }
  return merged;
}
