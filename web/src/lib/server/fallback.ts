import { withoutLogoColors } from "./logo-colors.ts";
import type { Filters } from "../types";
import { canonicalColor, colorRolesInQuery, colorsInQuery, shadeInQuery } from "../colors.ts";
import { isFillerWord, normalize } from "../keywords.ts";
import {
  brandPositions, categoryMatches, categoryOf, type CategoryVocabulary, COLOR_WORDS, COURTESY_WORDS, isNegatedWord,
  matchesTerm, PRICE_SIZE_WORDS,
} from "./categories.ts";
import { exclusionsInQuery } from "./exclusions.ts";
import { type FeatureVocabulary, vocabularyPositions } from "./features.ts";
import { brandSubjectsInQuery, printPositions, type PrintTree } from "./prints.ts";
import { GENDER_WORDS, sameStem, TYPE_SYNONYMS } from "./search-core.ts";

export { compileCategoryTerms, type CategoryTerm, type CategoryVocabulary, withCategoryFromVocabulary } from "./categories.ts";

// Ricerca senza Gemini (non configurato o momentaneamente non disponibile).
// - I nomi delle categorie vengono dal database (categories.ts).
// - Ogni parola della domanda deve essere capita: colore, categoria, taglia, prezzo,
//   genere, materiale, caratteristica, stile, oppure una parola che compare nei titoli o
//   nelle marche del catalogo (un modello come "578"). Se ne resta una che non si capisce
//   ("abito da sposa", "scarpe da calcio"), mostrare risultati vorrebbe dire tirare a
//   indovinare: meglio dire all'utente di attendere qualche secondo e riprovare.

export interface Coverage {
  /** Parole da verificare nei titoli e nelle marche del catalogo (modelli, marche). */
  catalogWords: string[];
  /**
   * Parole negate che nessun filtro esclude ("non di pelle", "non Diesel", "che non
   * siano sneakers", il secondo colore di "non nere ne' marroni"): cercarle o ignorarle
   * darebbe proprio i prodotti che l'utente non vuole.
   */
  negated: string[];
  /** Domanda che senza Gemini si capirebbe male anche con parole note. */
  risky: boolean;
}

export interface CoverageContext {
  categories: CategoryVocabulary | null;
  brands: string[];
  merchants?: string[];
  subcategories: string[];
  productTypes: string[];
  materials: string[];
  features: FeatureVocabulary | null;
  /** Albero dei soggetti delle stampe ("felpa con la stampa di un cavallo"). */
  prints?: PrintTree | null;
}

/**
 * Quali parole della domanda non sono state capite dai filtri. Quelle che restano vanno
 * cercate nel catalogo (titoli, marche): se non ci sono, la domanda ha bisogno di Gemini.
 */
export function coverage(query: string, filters: Filters, ctx: CoverageContext): Coverage {
  const words = normalize(query).split(" ").filter(Boolean);
  const understood = new Set<number>();
  if (ctx.categories) {
    for (const m of categoryMatches(query, ctx.categories, ctx.brands)) m.positions.forEach((p) => understood.add(p));
  }
  if (ctx.features) vocabularyPositions(query, ctx.features).forEach((p) => understood.add(p));
  printPositions(query, ctx.prints ?? null).forEach((p) => understood.add(p));
  const names = [
    ...ctx.subcategories, ...ctx.productTypes, ...ctx.productTypes.flatMap((t) => TYPE_SYNONYMS[normalize(t)] ?? []),
  ].map((n) => normalize(n)).filter((n) => n && !n.includes(" "));
  const materials = ctx.materials.map((m) => normalize(m)).filter((m) => m.length >= 4 && !m.includes(" "));
  const numbers = [filters.min_price, filters.max_price, ...String(filters.size ?? "").split(/[\s,]+/)]
    .filter((v) => v != null && v !== "").map((v) => normalize(String(v)));

  const catalogWords: string[] = [];
  const negated: string[] = [];
  // Parole negate che un filtro di esclusione toglie: colore, materiale, marca, categoria,
  // genere, negozio (exclusions.ts); caratteristiche e stili (features.ts).
  const excluded = exclusionsInQuery(query, {
    categories: ctx.categories, brands: ctx.brands, subcategories: ctx.subcategories,
    materials: ctx.materials, merchants: ctx.merchants ?? [],
  }).positions;
  // Le marche si cercano nel catalogo come scritte ("polo" di Polo Ralph Lauren non e' una polo),
  // ma non quando sono un disegno ("felpa con un puma"): quello lo filtra la stampa.
  const brand = brandPositions(words, ctx.brands);
  for (const found of brandSubjectsInQuery(query, ctx.brands, ctx.prints ?? null)) {
    found.positions.forEach((p) => {
      brand.delete(p);
      understood.add(p);
    });
  }
  words.forEach((word, index) => {
    // Una parola negata e' capita solo se un filtro la esclude davvero: se nessun filtro
    // puo' escluderla ("senza logo", "non lungo"), cercarla o ignorarla darebbe proprio i
    // prodotti che l'utente non vuole.
    if (!isFillerWord(word) && isNegatedWord(words, index)) {
      if (understood.has(index) || excluded.has(index)) return;
      if (!negated.includes(word)) negated.push(word);
      return;
    }
    if (brand.has(index) && !isFillerWord(word)) {
      if (!catalogWords.includes(word)) catalogWords.push(word);
      return;
    }
    if (understood.has(index) || isFillerWord(word)) return;
    if (canonicalColor(word) || shadeInQuery(word) || COLOR_WORDS.test(word)) return;
    if (PRICE_SIZE_WORDS.test(word) || COURTESY_WORDS.test(word) || GENDER_WORDS[word]) return;
    if (/^\d+$/.test(word) && numbers.some((n) => n === word || n.startsWith(`${word} `))) return;
    if (names.some((name) => sameStem(word, name) || matchesTerm(word, name))) return;
    if (materials.some((m) => sameStem(word, m))) return;
    if (!catalogWords.includes(word)) catalogWords.push(word);
  });

  // Costruzioni che le parole chiave leggono male: un colore che puo' essere del
  // prodotto o di una sua parte, piu' colori secondari con la "o", piu' categorie.
  // I colori del logo ("con logo bianco") sono un filtro a parte, non un colore del capo o di una sua parte.
  const garmentQuery = withoutLogoColors(query);
  const roles = colorRolesInQuery(garmentQuery);
  const categories = ctx.categories ? categoryMatches(query, ctx.categories, ctx.brands) : [];
  const risky = negated.length > 0
    || roles.ambiguous.length > 0
    || (roles.secondary.length > 1 && colorsInQuery(garmentQuery).logic === "OR")
    || new Set(categories.map((m) => categoryOf(m.term))).size > 1;
  return { catalogWords, negated, risky };
}

/** Messaggio della risposta: lo stesso che il sito mostra mentre riprova. */
export { BUSY_STATUS as BUSY_MESSAGE } from "../busy-retry.ts";
