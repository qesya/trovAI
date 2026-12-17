import type { Filters } from "../types";
import { canonicalColor } from "../colors.ts";
import { isNegated, MIN_TYPO_LENGTH, normalize, withinOneLetter } from "../keywords.ts";
import { GENDER_WORDS } from "./search-core.ts";

// Nomi con cui gli utenti chiedono le categorie (tabella category_vocabulary, vedi
// pipeline/trovai_pipeline/catalog_features.py): "giubbotto" -> giacche, "piumino" ->
// capi imbottiti, "scarpe da barca" -> scarpe da barca. Valgono con e senza Gemini.

/**
 * Parola negata, anche con una preposizione in mezzo: "non da donna", "non su Zalando",
 * "che non siano sneakers", "non nere ne' marroni".
 */
export function isNegatedWord(words: string[], index: number): boolean {
  return isNegated(words, index)
    || (["da", "per", "su", "sul", "dal", "dalla"].includes(words[index - 1]) && isNegated(words, index - 1));
}

export interface CategoryTerm {
  term: string;
  sottocategoria: string | null;
  product_type: string | null;
  features: string[];
}

interface CompiledTerm extends CategoryTerm {
  words: string[];
}

export interface CategoryVocabulary {
  terms: CompiledTerm[];
}

/** Nomi piu' lunghi prima: "scarpe da barca" vince su "scarpe", "t shirt" su "shirt". */
export function compileCategoryTerms(rows: CategoryTerm[]): CategoryVocabulary {
  const terms = rows
    .map((row) => ({ ...row, features: row.features ?? [], words: normalize(row.term).split(" ").filter(Boolean) }))
    .filter((row) => row.words.length && (row.sottocategoria || row.product_type))
    .sort((a, b) => b.words.length - a.words.length || b.term.length - a.term.length);
  return { terms };
}

/** Posizioni delle parole che fanno parte del nome di una marca ("polo ralph lauren"). */
export function brandPositions(words: string[], brands: string[]): Set<number> {
  const positions = new Set<number>();
  for (const brand of brands) {
    const brandWords = normalize(brand).split(" ").filter(Boolean);
    // Una marca di una sola parola corta ("polo") e' troppo ambigua per toglierla alla categoria.
    if (!brandWords.length || (brandWords.length === 1 && brandWords[0].length < MIN_TYPO_LENGTH)) continue;
    for (let i = 0; i + brandWords.length <= words.length; i++) {
      if (brandWords.every((w, j) => words[i + j] === w)) brandWords.forEach((_, j) => positions.add(i + j));
    }
  }
  return positions;
}

const sameWord = (word: string, term: string) =>
  word === term || (word.length >= MIN_TYPO_LENGTH && term.length >= MIN_TYPO_LENGTH && withinOneLetter(word, term));

// Parole della grammatica dei colori, dei prezzi e delle taglie, e parole di cortesia:
// non descrivono il prodotto, si capiscono senza Gemini.
export const COLOR_WORDS = /^(chiar[oaie]|scur[oaie]|medi[oaie]|tonalita|toni|tinta|tinte|principal[ei]|prevalent[ei]|prevalentemente|secondari[oae]?|secondarie|dettagl[io]|inserti|inserto|colorat[oaie]|fantasia)$/;
export const PRICE_SIZE_WORDS = /^(euro|eur|sotto|sopra|meno|massimo|max|minimo|entro|fino|oltre|prezzo|costo|budget|spendere|taglia|taglie|tg|misura|numero|cm)$/;
export const COURTESY_WORDS = /^(avete|avere|mostrami|mostra|fammi|vedere|trovami|trova|cosa|quali|quale|qualche|paio|paia|articoli|articolo|prodotti|prodotto|roba|bisogno|serve|servono|cercando|sto|stavo|ciao|grazie|favore|tutti|tutte|tutto|ma|pero|oppure|cioe|ovvero|altri|altre|altro|bambin[oaie]|unisex|capi|capo|cose|indument[oi])$/;

/** Parola che ha gia' un significato: non va presa per un nome scritto male ("donna" non e' "gonna"). */
function knownWord(word: string): boolean {
  return Boolean(GENDER_WORDS[word] || canonicalColor(word)) || COLOR_WORDS.test(word)
    || PRICE_SIZE_WORDS.test(word) || COURTESY_WORDS.test(word);
}

export const matchesTerm = (word: string, term: string) => word === term || (!knownWord(word) && sameWord(word, term));

export interface CategoryMatch {
  term: CompiledTerm;
  positions: number[];
}

/**
 * Nomi di categoria nella domanda, i piu' lunghi prima. Con ``negated`` solo quelli negati
 * ("che non siano sneakers"), altrimenti solo quelli voluti.
 */
export function categoryMatches(
  query: string, vocab: CategoryVocabulary, brands: string[], negated = false,
): CategoryMatch[] {
  const words = normalize(query).split(" ").filter(Boolean);
  const taken = brandPositions(words, brands);
  const matches: CategoryMatch[] = [];
  // Prima i nomi scritti esattamente, poi quelli con un errore di battitura: "giubbotto" e'
  // giubbotto, non "giubbetto" (una lettera di differenza).
  for (const exact of [true, false]) {
    for (const term of vocab.terms) {
      for (let i = 0; i + term.words.length <= words.length; i++) {
        const positions = term.words.map((_, j) => i + j);
        if (positions.some((p) => taken.has(p)) || isNegatedWord(words, i) !== negated) continue;
        if (!term.words.every((w, j) => (exact ? words[i + j] === w : matchesTerm(words[i + j], w)))) continue;
        matches.push({ term, positions });
        positions.forEach((p) => taken.add(p));
      }
    }
  }
  return matches;
}

export const categoryOf = (term: CategoryTerm) => term.sottocategoria ?? `tipologia:${term.product_type}`;

/**
 * Categoria nominata nella domanda con uno dei nomi della tabella, se nessuno l'ha gia'
 * indicata. Le parole del nome escono dalle parole da cercare nel testo (un giubbotto
 * non deve per forza avere "giubbotto" nel titolo). Due categorie diverse ("scarpe e
 * borse") non si scelgono: servono le sotto-ricerche di Gemini.
 */
export function withCategoryFromVocabulary(
  query: string, filters: Filters, vocab: CategoryVocabulary, brands: string[] = [],
): Filters {
  if (filters.sottocategoria || filters.product_type || filters.sub_queries?.length || filters.model?.trim()) {
    return filters;
  }
  const matches = categoryMatches(query, vocab, brands);
  if (!matches.length || new Set(matches.map((m) => categoryOf(m.term))).size > 1) return filters;
  const { term } = matches[0];
  const words = normalize(query).split(" ").filter(Boolean);
  const named = new Set(matches.flatMap((m) => m.positions.map((p) => words[p])));
  const keywords = normalize(filters.search_keywords).split(" ").filter((w) => w && !named.has(w));
  const features = [...new Set([
    ...(filters.required_features ?? "").split(",").map((f) => f.trim()).filter(Boolean),
    ...term.features,
  ])];
  // "Stivali di gomma": la gomma fa parte del nome (sono impermeabili), non e' un
  // filtro sul materiale dichiarato dal negozio.
  const material = filters.material && named.has(normalize(filters.material)) ? null : filters.material;
  return {
    ...filters,
    sottocategoria: term.sottocategoria,
    product_type: term.product_type,
    required_features: features.length ? features.join(", ") : null,
    material,
    search_keywords: keywords.length ? keywords.join(" ") : null,
  };
}

/**
 * Gemini aveva preso il nome della categoria per un modello ("giubbotto") e il controllo del
 * modello l'ha tolto: ora la categoria nominata vale (prima non si poteva, c'era un modello).
 */
export function withCategoryAfterModelDropped(
  query: string, before: Filters, after: Filters, vocab: CategoryVocabulary, brands: string[] = [],
): Filters {
  if (!before.model?.trim() || after.model?.trim()) return after;
  return withCategoryFromVocabulary(query, after, vocab, brands);
}

/**
 * L'utente ha nominato una sottocategoria precisa ("borsa", "zaino", "giacca") e Gemini ne ha
 * scelta un'altra ("borsa da palestra" -> zaini): vale quella scritta. Le parole generiche
 * ("scarpe", "piumino") non hanno una sottocategoria e non cambiano nulla; con piu' articoli o
 * piu' categorie nominate decide Gemini.
 */
export function withNamedSubcategoryChecked(
  query: string, filters: Filters, vocab: CategoryVocabulary, brands: string[] = [],
): Filters {
  if (!filters.sottocategoria || filters.sub_queries?.length) return filters;
  const named = categoryMatches(query, vocab, brands);
  const subcategories = new Set(named.map((m) => m.term.sottocategoria).filter(Boolean));
  if (subcategories.size !== 1 || named.some((m) => !m.term.sottocategoria)) return filters;
  const { term } = named.find((m) => m.term.sottocategoria)!;
  if (normalize(term.sottocategoria!) === normalize(filters.sottocategoria)) return filters;
  return { ...filters, sottocategoria: term.sottocategoria, product_type: term.product_type ?? filters.product_type };
}

/**
 * Parole chiave che sono nomi di categoria o di tipologia ("abbigliamento", "scarpe",
 * "pantofole"): non filtrano mai. Le parole chiave si cercano anche nel testo e nella
 * tipologia: "abbigliamento" (messo da Gemini) escluderebbe gli accessori da "outfit da
 * montagna", "pantofole" escluderebbe le "Ciabatte Boston". La categoria la filtrano gia'
 * product_type e sottocategoria (da Gemini o dalla tabella delle categorie). Passano tra le
 * parole che ordinano.
 */
export function withoutCategoryKeywords(filters: Filters, vocab: CategoryVocabulary): Filters {
  const types = new Set(vocab.terms.map((t) => normalize(t.product_type ?? "")).filter(Boolean));
  const isCategory = (word: string) => types.has(word)
    || vocab.terms.some((t) => t.words.length === 1 && matchesTerm(word, t.words[0]));
  const check = (f: Filters): Filters => {
    if (!f.search_keywords) return f;
    const kept: string[] = [];
    const moved: string[] = [];
    for (const keyword of f.search_keywords.split(",").map((k) => k.trim()).filter(Boolean)) {
      const words = normalize(keyword).split(" ").filter(Boolean);
      (words.length && words.every(isCategory) ? moved : kept).push(keyword);
    }
    if (!moved.length) return f;
    const similar = [...new Set([...(f.similar_terms ?? "").split(",").map((t) => t.trim()).filter(Boolean), ...moved])];
    return { ...f, search_keywords: kept.join(", ") || null, similar_terms: similar.join(", ") };
  };
  const result = check(filters);
  return result.sub_queries?.length ? { ...result, sub_queries: result.sub_queries.map(check) } : result;
}

/**
 * Tipo preciso scritto con un nome della tabella delle categorie ("pantofole" -> ciabatte,
 * "piumino" -> capi imbottiti, "berretto" -> cappelli): il sinonimo della tabella e' gia' il
 * filtro (sottocategoria, caratteristiche), quindi le parole del tipo (type_terms) non devono
 * comparire per forza nel titolo: ordinano soltanto (similar_terms). Un tipo che la tabella non
 * conosce ("bomber") resta un filtro sul testo.
 */
export function withTypeTermsFromVocabulary(query: string, filters: Filters, vocab: CategoryVocabulary, brands: string[]): Filters {
  const named = categoryMatches(query, vocab, brands).map((m) => normalize(m.term.term));
  if (!named.length) return filters;
  const fix = (f: Filters): Filters => {
    const terms = (f.type_terms ?? "").split(",").map((t) => normalize(t)).filter(Boolean);
    if (!terms.length || !terms.some((t) => named.some((n) => t === n || withinOneLetter(t, n)))) return f;
    const similar = [...new Set([...(f.similar_terms ?? "").split(",").map((t) => t.trim()).filter(Boolean),
      ...(f.type_terms ?? "").split(",").map((t) => t.trim()).filter(Boolean)])];
    return { ...f, type_terms: null, similar_terms: similar.join(", ") || null };
  };
  const result = fix(filters);
  return result.sub_queries?.length ? { ...result, sub_queries: result.sub_queries.map(fix) } : result;
}
