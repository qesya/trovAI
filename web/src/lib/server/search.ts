import "server-only";
import type { Filters, ManualFilters, ProductResult, SearchResponse, Suggestion } from "../types";
import { directProductLink, resolveProductLink } from "./awin";
import { PAGE_SIZE, RESULT_LIMIT } from "../paging.ts";
import {
  catalogFacets, catalogIds, catalogPrintSubjects, catalogPrintTexts, catalogStyles, catalogWordsFound, countCatalog, queryCatalog,
  queryOptions, recordFeatureRequests,
} from "./catalog";
import { facetRankings, styleMatches } from "./catalog-query.ts";
import { flag, getSetting } from "./config";
import { catalogVocabulary, extractFilters, geminiConfigured, similarQuestions, type Vocabulary } from "./gemini";
import type { SimilarInfo } from "./gemini-prompt.ts";
import { BUSY_MESSAGE, coverage, simpleQuestion, withCategoryFromVocabulary } from "./fallback.ts";
import {
  categoryMatches, withCategoryAfterModelDropped, withNamedSubcategoryChecked, withoutCategoryKeywords,
  withTypeTermsFromVocabulary,
} from "./categories.ts";
import { manualActive, manualConflicts, withManualFilters } from "./relax.ts";
import {
  FEW_RESULTS, MAX_SIMILAR, type Preference, describeItem, occasionBranch, partOf, partsNeedingSimilar, preferencesFor,
  preferredFirst, similarDecisions, similarReport, similarToShow, type SearchPart,
} from "./similar-questions.ts";
import {
  asksTonality, shadeSureLevel, similarColorsText, tonalityNote, withColorNameFromCatalog,
  withColorNameTerms,
} from "./color-tree.ts";
import { withExclusionsFromQuery } from "./exclusions.ts";
import { diversifyByCategory, exactStyleFirst, namedCategories, withGenericRequest } from "./generic-request.ts";
import { embedQuery, semanticSimilarity, vectorSearchEnabled } from "./vectors";
import {
  asksPrint, designSizes, largestDesignFirst, printDesignRanking, printWordMatches, withBrandWordsAsDesigns,
  withPrintFilters,
} from "./prints.ts";
import { withLogoColors, withLogoTechnique, withoutLogoColors } from "./logo-colors.ts";
import { colorsInQuery } from "../colors.ts";
import {
  facetEntry, featureSureLevel, type FeatureVocabulary, graphicCardWarning, graphicNote, graphicSureLevel, logoSizeLevel, logoSizeNote, photoFeatureNote, withFeaturesChecked,
} from "./features.ts";
import { pickWidenOffers, widenDecisions, widenOffers, widenReport } from "./widen-offers.ts";
import { DB_PARALLEL, mapLimited } from "./limited.ts";
import { createTimer } from "./timing.ts";
import { normalize } from "../keywords.ts";
import {
  fuseWithSimilarity,
  queryAndRank,
  semanticText,
  withColorsFromQuery,
  withShadeFromAI,
  withGenderFromQuery,
  withMaterialFromQuery,
  withModelChecked,
  withModelFromQuery,
  withModelFromTypeTerms,
  withPriceAndSizeFromQuery,
  withProductCodeFromQuery,
  withSubcategoryFromQuery,
  withGenericCategory,
  withColorRolesFromQuery,
  withNotInCatalogChecked,
  withSharedFiltersInSubQueries,
  withUnwantedFeaturesChecked,
  queryFilters,
  surestFirst,
  type Scored,
} from "./search-core.ts";

// Orchestrazione della ricerca: Gemini -> SQL -> ranking locale -> link (come in awin_app5.py).

export const MAX_PRICE_SLIDER = 250;

const applyManualFilters = (filters: Filters, manual?: ManualFilters) => withManualFilters(filters, manual, MAX_PRICE_SLIDER);

function clean(filters: Filters): Filters {
  return Object.fromEntries(
    Object.entries(filters).filter(([k, v]) => k !== "sub_queries" && v != null),
  ) as Filters;
}

function responseMessage(
  count: number,
  colorNotes: string[] = [],
  otherFeatures: string[] = [],
  partColors: string[] = [],
): string {
  const notes: string[] = [...colorNotes];
  if (count && partColors.length) {
    notes.push(
      `Il colore di una parte (${partColors.join(", ")}) non e' indicato nelle schede: ` +
        "ti mostro prima i prodotti che dalle foto sembrano averlo.",
    );
  }
  if (count && otherFeatures.length) {
    notes.push(
      `Non posso verificare "${otherFeatures.join('", "')}" per questi articoli: in cima trovi quelli che lo citano.`,
    );
  }
  if (notes.length) return notes.join(" ");
  if (count === 0) return "Non ho trovato articoli che rispettino tutta la richiesta.";
  if (count === 1) return "Ho trovato 1 articolo compatibile con i filtri applicati.";
  return count >= RESULT_LIMIT
    ? `Ti mostro i ${count} articoli piu' pertinenti tra quelli compatibili, ordinati per pertinenza.`
    : `Ho trovato ${count} articoli compatibili, ordinati per pertinenza.`;
}

/** Le facce chieste, a parole ("elegante, per la montagna"), per l'avviso sui prodotti solo probabili. */
function askedFacets(filters: Filters, vocab: FeatureVocabulary | null): string {
  const label = (kind: "formalita" | "estetica" | "condizione" | "nodo", value?: string | null) =>
    (value ?? "").split(",").map((v) => v.trim()).filter(Boolean)
      .map((key) => (vocab && facetEntry(vocab, kind, key)?.label) || key);
  const parts = [...label("formalita", filters.formality), ...label("estetica", filters.aesthetics),
    ...label("condizione", filters.conditions), ...label("nodo", filters.occasion_nodes)];
  return parts.length > 1 ? `${parts.slice(0, -1).join(", ")} e ${parts.at(-1)}` : parts[0] ?? "";
}

/**
 * Ricerca senza Gemini: le parole capite (colore, categoria, taglia...) sono gia' filtri
 * e non si cercano anche nel testo (una ciabatta marrone non ha per forza "marroni" nel
 * titolo); restano da cercare solo quelle che compaiono nei titoli o nelle marche del
 * catalogo (modelli, marche). Se resta una parola che non si capisce, la domanda non e'
 * capita.
 */
async function keywordSearchChecked(
  query: string, filters: Filters, vocab: Vocabulary | null,
): Promise<{ filters: Filters; understood: boolean }> {
  if (!vocab) return { filters, understood: false };
  try {
    const cover = coverage(query, filters, {
      categories: vocab.categories ?? null, brands: vocab.brands ?? [], merchants: vocab.merchants ?? [],
      subcategories: vocab.subcategories,
      productTypes: vocab.productTypes, materials: vocab.materials, features: vocab.features,
      prints: vocab.prints ?? null,
    });
    if (cover.risky) return { filters, understood: false };
    const found = await catalogWordsFound(cover.catalogWords);
    return {
      filters: { ...filters, search_keywords: found.length ? found.join(" ") : null },
      understood: found.length === cover.catalogWords.length,
    };
  } catch (error) {
    console.error("Controllo della domanda non riuscito:", String(error).slice(0, 200));
    return { filters, understood: false };
  }
}

export interface PreparedFilters {
  filters: Filters;
  vocab: Vocabulary | null;
  /** Risposta gia' pronta (capo che non esiste, Gemini non disponibile e domanda non capita). */
  early?: SearchResponse;
}

/**
 * Dai filtri di Gemini (o delle parole chiave) a quelli della ricerca: tutte le regole del sito
 * che non dipendono da Gemini (colori, prezzo, taglia, categorie scritte, caratteristiche dette).
 * Vale per la domanda dell'utente e per ogni domanda simile proposta da Gemini.
 */
export async function prepareFilters(query: string, rawFilters: Filters, keywordsOnly = false): Promise<PreparedFilters> {
  let filtersData = rawFilters;
  let vocab: Vocabulary | null = null;
  // Un codice EAN nella domanda cerca quel prodotto preciso.
  const byCode = withProductCodeFromQuery(query, filtersData);
  if (byCode.product_code) return { filters: byCode, vocab };
  // Il livello generale vale per tutte le sotto-ricerche; un modello o una marca li
  // verifica il database, non Gemini.
  filtersData = withNotInCatalogChecked(withSharedFiltersInSubQueries(filtersData));
  // Il capo richiesto non esiste nel catalogo: lo si dice, senza mostrare altro.
  if (filtersData.not_in_catalog && !filtersData.sub_queries?.length) {
    const asked = (filtersData.type_terms ?? "").split(",")[0].trim() || query.trim();
    return {
      filters: filtersData, vocab,
      early: {
        message: `Non ho trovato niente di simile a "${asked}" nel catalogo.`,
        products: [],
        filters: filtersData,
        ...(flag("APP_DEBUG") ? { debugFilters: filtersData } : {}),
      },
    };
  }
  // Rete di sicurezza: un colore scritto nella domanda vale sempre come filtro.
  // I colori del logo ("con logo bianco") non sono colori del capo: si leggono a parte.
  const garmentQuery = withoutLogoColors(query);
  filtersData = withColorsFromQuery(garmentQuery, filtersData);
  // Colore principale o secondario ("con dettagli neri", "prevalentemente blu").
  filtersData = withColorRolesFromQuery(garmentQuery, filtersData);
  // Colore del logo: filtro a parte (logo-colors.ts).
  if (!filtersData.sub_queries?.length) {
    filtersData = withLogoColors(query, filtersData, colorsInQuery(garmentQuery).colors);
  }
  // Nome di una sfumatura ("bordeaux", anche "borgogna"): filtro sul nome.
  filtersData = withColorNameTerms(filtersData);
  // Prezzo e taglia scritti nella domanda sono sempre filtri.
  filtersData = withPriceAndSizeFromQuery(query, filtersData);
  // Caratteristiche indesiderate: solo quelle negate davvero dall'utente.
  filtersData = withUnwantedFeaturesChecked(query, filtersData);
  // Genere scritto nella domanda; un "tipo di capo" con un numero e' un modello.
  filtersData = withModelFromTypeTerms(withGenderFromQuery(query, filtersData));
  try {
    vocab = await catalogVocabulary();
    const { subcategories, materials, productTypes, features } = vocab;
    // Materiale scritto nella domanda, se e' tra quelli del catalogo.
    filtersData = withMaterialFromQuery(query, filtersData, materials);
    // Nome di sfumatura del catalogo ("vinaccia", "testa di moro") che il sito non conosce gia'.
    filtersData = withColorNameFromCatalog(query, filtersData, vocab.colorNames ?? {});
    // Sfumatura scelta da Gemini tra quelle dei prodotti ("verde salvia"): vale solo se esiste.
    filtersData = withShadeFromAI(filtersData, vocab.colorNames ?? {});
    // Esclusioni: tutto cio' che si puo' chiedere si puo' escludere ("non di pelle",
    // "non Diesel", "che non siano sneakers", "non da donna"); valgono per ogni voce.
    filtersData = withSharedFiltersInSubQueries(withExclusionsFromQuery(query, filtersData, {
      categories: vocab.categories ?? null, brands: vocab.brands ?? [], subcategories, materials,
      merchants: vocab.merchants ?? [],
    }));
    // Categoria nominata con uno dei suoi nomi ("giubbotto", "scarpe da barca", "piumino").
    if (vocab.categories) {
      filtersData = withCategoryFromVocabulary(query, filtersData, vocab.categories, vocab.brands ?? []);
      // Sottocategoria scritta dall'utente ("borsa") diversa da quella di Gemini (zaini): vale la scritta.
      filtersData = withNamedSubcategoryChecked(query, filtersData, vocab.categories, vocab.brands ?? []);
      // Nomi di categoria nelle parole chiave ("abbigliamento", "pantofole"): non filtrano
      // (la categoria la filtrano tipologia e sottocategoria), ordinano.
      filtersData = withoutCategoryKeywords(filtersData, vocab.categories);
      // Tipo preciso detto con un sinonimo della tabella ("pantofole"): il sinonimo e' gia' il
      // filtro, le parole del tipo ordinano soltanto.
      filtersData = withTypeTermsFromVocabulary(query, filtersData, vocab.categories, vocab.brands ?? []);
    }
    // Una categoria del catalogo scritta nella domanda (anche con un errore di
    // battitura) vale come sottocategoria, se nessuno l'ha indicata.
    filtersData = withSubcategoryFromQuery(query, filtersData, subcategories);
    // Caratteristiche tecniche richieste ("per la pioggia" -> impermeabile): filtri.
    // Filtrano solo le caratteristiche dette dall'utente, anche con il nome del capo
    // ("piumino" -> imbottito, dalla tabella delle categorie); le altre ordinano.
    const categoryFeatures = vocab.categories
      ? categoryMatches(query, vocab.categories, vocab.brands ?? []).flatMap((m) => m.term.features) : [];
    filtersData = withFeaturesChecked(query, filtersData, features, categoryFeatures);
    // Tecnica del logo ("logo ricamato", "logo jacquard"): filtro sul logo, non sul capo.
    if (!filtersData.sub_queries?.length) filtersData = withLogoTechnique(query, filtersData);
    // Marca che nella domanda e' un disegno ("felpa con un puma"): diventa il disegno, non filtra la marca.
    filtersData = withBrandWordsAsDesigns(query, filtersData, vocab.prints ?? null, vocab.brands ?? []);
    // Stampa sul capo: i soggetti dell'albero filtrano, scena e stile ordinano (prints.ts).
    filtersData = withPrintFilters(query, filtersData, vocab.prints ?? null);
    // Parola generica ("scarpe per la pioggia"): tutta la tipologia, non una
    // sottocategoria indovinata; l'ordine lo decidono parole e vettori.
    filtersData = withGenericCategory(query, filtersData, productTypes);
    // Richiesta generica ("outfit da montagna"): niente categorie scelte da Gemini, una
    // ricerca in tutto il catalogo; gli articoli nominati dall'utente restano separati.
    filtersData = withGenericRequest(query, filtersData,
      namedCategories(query, vocab.categories ?? null, vocab.brands ?? [], subcategories));
    // Modello scritto nella domanda ("Kinvara 1") anche se Gemini non l'ha indicato.
    filtersData = withModelFromQuery(query, filtersData, subcategories);
    // Modello nominato senza categoria: filtra il modello, non la categoria indovinata.
    const withModel = filtersData;
    // Le parole della domanda che nominano una categoria (come le ha scritte l'utente).
    const queryWords = normalize(query).split(" ").filter(Boolean);
    filtersData = withModelChecked(query, filtersData, subcategories, vocab.categories
      ? categoryMatches(query, vocab.categories, vocab.brands ?? []).flatMap((m) => m.positions.map((p) => queryWords[p]))
      : []);
    // Il "modello" era il nome di una categoria ("giubbotto"): ora vale la categoria.
    if (vocab.categories) {
      filtersData = withCategoryAfterModelDropped(query, withModel, filtersData, vocab.categories, vocab.brands ?? []);
    }
  } catch (error) {
    console.error("Categorie del catalogo non disponibili:", String(error).slice(0, 200));
    filtersData = withFeaturesChecked(query, filtersData, null);
    if (!filtersData.sub_queries?.length) filtersData = withLogoTechnique(query, filtersData);
    filtersData = withPrintFilters(query, filtersData, null);
    // Sfumature dei prodotti non lette: resta solo una sfumatura dell'albero.
    filtersData = withShadeFromAI(filtersData, {});
  }
  if (keywordsOnly) {
    // Gemini configurato ma non risponde: risultati solo per le domande semplici (tipo di capo,
    // un colore, taglia, prezzo, genere, marca). Il resto aspetta Gemini: mai risultati sbagliati.
    if (geminiConfigured()) {
      const simple = vocab ? simpleQuestion(query, filtersData, {
        categories: vocab.categories ?? null, brands: vocab.brands ?? [], merchants: vocab.merchants ?? [],
        subcategories: vocab.subcategories, productTypes: vocab.productTypes, materials: vocab.materials,
        features: vocab.features, prints: vocab.prints ?? null,
      }) : { simple: false, reason: "catalogo non disponibile" };
      if (!simple.simple) {
        console.warn(JSON.stringify({ ricerca_a_parole: "non usata", motivo: simple.reason }));
        return { filters: filtersData, vocab, early: { message: BUSY_MESSAGE, products: [], filters: filtersData, retry: true } };
      }
    }
    const checked = await keywordSearchChecked(query, filtersData, vocab);
    // Gemini non risponde e la domanda ha parole che senza Gemini non si capiscono:
    // meglio chiedere di attendere che mostrare risultati sbagliati.
    if (!checked.understood && geminiConfigured()) {
      return { filters: checked.filters, vocab, early: { message: BUSY_MESSAGE, products: [], filters: checked.filters, retry: true } };
    }
    filtersData = checked.filters;
  }
  return { filters: filtersData, vocab };
}

/**
 * Quanti prodotti trova una ricerca (con i filtri del pannello se indicati), contando come la
 * ricerca vera: piu' articoli insieme = somma delle voci.
 */
/**
 * Quanti prodotti mostrerebbe la ricerca con questi filtri (e i filtri del pannello): stessa query,
 * stesse trasformazioni e stesso ripiego sulle parole chiave di runSearch/queryAndRank, cosi' un
 * pulsante con un numero maggiore di zero trova sempre almeno un prodotto. Con piu' articoli si
 * contano i prodotti diversi (un prodotto trovato da due voci conta una volta).
 */
async function countFound(filters: Filters, manual?: ManualFilters): Promise<number> {
  const prepared = (f: Filters) => queryFilters(clean(applyManualFilters(f, manual)));
  if (!filters.sub_queries?.length) return countCatalog(prepared(filters), RESULT_LIMIT);
  // Come nella ricerca: le voci vuote si saltano.
  const items = filters.sub_queries.filter((sub) => Object.keys(clean(applyManualFilters(sub, manual))).length);
  const ids = await Promise.all(items.map((f) => catalogIds(prepared(f), RESULT_LIMIT)));
  return Math.min(new Set(ids.flat()).size, RESULT_LIMIT);
}

/** I prodotti che la ricerca troverebbe (fino a RESULT_LIMIT), con i filtri del pannello. */
async function foundIds(filters: Filters, manual?: ManualFilters): Promise<number[]> {
  const prepared = (f: Filters) => queryFilters(clean(applyManualFilters(f, manual)));
  const items = filters.sub_queries?.length
    ? filters.sub_queries.filter((sub) => Object.keys(clean(applyManualFilters(sub, manual))).length)
    : [filters];
  const ids = await Promise.all(items.map((f) => catalogIds(prepared(f), RESULT_LIMIT)));
  return [...new Set(ids.flat())];
}

/**
 * Barra delle domande simili: quanti prodotti trova adesso ogni domanda, con i filtri del pannello
 * di adesso (cambiano i filtri manuali -> la barra si aggiorna). Nessuna chiamata a Gemini.
 */
export async function countSimilar(questions: { filters: Filters }[], manual?: ManualFilters): Promise<number[]> {
  // Domande con gli stessi filtri (anche di gruppi diversi): si contano una volta sola.
  const keys = questions.map((q) => JSON.stringify(q.filters));
  const unique = [...new Set(keys)];
  let failed = 0;
  const counts = await mapLimited(unique, DB_PARALLEL, (key) => countFound(JSON.parse(key) as Filters, manual)
    .catch(() => {
      failed += 1;
      return -1;
    }));
  // -1 = conteggio non riuscito (database lento): il browser tiene il numero di prima, la domanda
  // non sparisce dalla barra per un errore.
  if (failed) console.warn(`Domande simili non ricontate: ${failed} su ${unique.length} (si tiene il numero di prima).`);
  const byKey = new Map(unique.map((key, i) => [key, counts[i]]));
  return keys.map((key) => byKey.get(key) ?? -1);
}

/** Domanda simile cliccata: i filtri gia' preparati da Gemini, senza una nuova chiamata. */
/**
 * Filtri gia' pronti, senza Gemini: una domanda simile cliccata, oppure (append) il "Si'" della
 * domanda sulle altre tonalita', che aggiunge prodotti sotto quelli gia' mostrati.
 */
export interface SimilarPick {
  label: string; filters: Filters; append?: boolean;
  /** Filtri della domanda di partenza che la domanda simile non cambia: ordinano, non filtrano. */
  prefer?: Preference[];
  /** Le altre domande simili gia' proposte: se anche questa trova pochi prodotti si ricontano. */
  others?: { label: string; filters: Filters }[];
}

export async function runSearch(
  query: string,
  history: string,
  manual?: ManualFilters,
  picked?: SimilarPick,
  /** deferSimilar: domande simili dopo, con runSimilar (sito); senza, nella stessa risposta. */
  options: { deferSimilar?: boolean } = {},
): Promise<SearchResponse> {
  // Prove (DEBUG_SIMILAR): quanto dura ogni fase, scritto nel terminale alla fine.
  const timer = createTimer();
  let rawFilters = picked ? picked.filters : await extractFilters(query, history);
  timer.mark(picked ? "filtri gia' pronti" : "Gemini filtri");
  // Senza Gemini (non configurato o momentaneamente non disponibile): parole chiave.
  const keywordsOnly = !picked && (!rawFilters || !Object.keys(rawFilters).length);
  if (!rawFilters || keywordsOnly) {
    console.warn("Estrazione AI non disponibile: applicato fallback per parole chiave");
    rawFilters = { search_keywords: query, in_stock_only: true };
  }
  // Domanda simile o pulsante dei colori cliccato: i filtri sono gia' stati preparati dal sito.
  const prepared: PreparedFilters = picked
    ? { filters: rawFilters, vocab: await catalogVocabulary().catch(() => null) }
    : await prepareFilters(query, rawFilters, keywordsOnly);
  if (prepared.early) return prepared.early;
  timer.mark("preparazione");
  const filtersData = prepared.filters;
  const vocab = prepared.vocab;
  const vocabularyFeatures = vocab?.features ?? null;

  // Filtri manuali in contrasto con la domanda: valgono i filtri, lo si dice (e si propone
  // di toglierli), perche' l'utente potrebbe averli lasciati per sbaglio.
  const conflicts = manualConflicts(filtersData, manual, MAX_PRICE_SLIDER);
  const suggestions: Suggestion[] = [];

  // Caratteristiche chieste che non sono nella lista: ordinano, con un avviso, e si
  // registrano per poterle aggiungere (senza attendere: non rallenta la ricerca).
  const otherFeatures = [...new Set([filtersData, ...(filtersData.sub_queries ?? [])]
    .flatMap((f) => (f.other_features ?? "").split(",").map((t) => t.trim()).filter(Boolean)))];
  if (otherFeatures.length && vocabularyFeatures) void recordFeatureRequests(otherFeatures);
  const partColors = [...new Set([filtersData, ...(filtersData.sub_queries ?? [])]
    .flatMap((f) => (f.part_colors ?? "").split(",").map((t) => t.trim()).filter(Boolean)))];

  const results: Scored[] = [];
  const colorNotes: string[] = [];
  const missingModels: string[] = [];
  // Ricerca ibrida solo se Gemini l'ha chiesta e i vettori sono disponibili: i filtri
  // restano gli stessi, si prende solo un gruppo di candidati piu' ampio da riordinare.
  const semanticQuery = semanticText(filtersData, query);
  const hybrid = Boolean(semanticQuery) && !filtersData.product_code && vectorSearchEnabled();
  let appliedFilters: Filters;
  const subQueries = filtersData.sub_queries;

  // Con piu' articoli ogni parte conta da sola: quanti prodotti trova, per i messaggi e per le
  // domande simili (una parte con pochi prodotti ha le sue, anche se il totale e' alto).
  const parts: SearchPart[] = [];
  // Solo i prodotti che rispettano tutti i filtri, fino a 198: il sito li mostra di 18 in 18.
  if (Array.isArray(subQueries) && subQueries.length) {
    for (const sub of subQueries) {
      const subFilters = clean(applyManualFilters(sub, manual));
      if (!Object.keys(subFilters).length) continue;
      const label = describeItem(sub);
      const ranked = await queryAndRank(subFilters, RESULT_LIMIT, queryCatalog, label);
      results.push(...ranked.items);
      parts.push({ filters: sub, label, found: ranked.items.length });
      if (ranked.colorNote) colorNotes.push(ranked.colorNote);
      if (ranked.missingModel) missingModels.push(ranked.missingModel);
      // Una parte senza prodotti e senza un messaggio sul colore: lo si dice comunque.
      if (!ranked.items.length && !ranked.colorNote && !ranked.missingModel) colorNotes.push(`Non ho trovato ${label}.`);
    }
    appliedFilters = filtersData;
  } else {
    appliedFilters = applyManualFilters(filtersData, manual);
    const ranked = await queryAndRank(clean(appliedFilters), RESULT_LIMIT, queryCatalog);
    results.push(...ranked.items);
    if (ranked.colorNote) colorNotes.push(ranked.colorNote);
    if (ranked.missingModel) missingModels.push(ranked.missingModel);
  }

  timer.mark("ricerca");
  // Unione: ordinamento stabile per punteggio e rimozione dei duplicati.
  const seen = new Set<number>();
  let merged = results
    .map((item, index) => ({ item, index }))
    .sort((a, b) => b.item.score - a.item.score || a.index - b.index)
    .map(({ item }) => item)
    .filter(({ row }) => (seen.has(row.id) ? false : (seen.add(row.id), true)));

  // Vettori e stile: stesso insieme di prodotti, nuovo ordine. Classifiche alla pari:
  // parole e attributi, somiglianza con la foto, con il testo, stile chiesto.
  // Se qualcosa non va, resta l'ordine per parole e attributi.
  let usedVectors = false;
  const rankings: Map<number, number>[] = [];
  // Stampa chiesta: la scena e lo stile ("che gioca", "al tramonto") ordinano le stampe trovate.
  const wantsPrint = [filtersData, ...(subQueries ?? [])].some(asksPrint);
  if (hybrid && merged.length > 1) {
    try {
      const vector = await embedQuery(semanticQuery);
      const printImages = wantsPrint ? Boolean((await queryOptions()).printImages) : false;
      const { image, text, print, printImage } = await semanticSimilarity(merged.map(({ row }) => row.id), vector,
        wantsPrint, printImages);
      // Prima il ritaglio della grafica dalla foto (colori e stile veri), poi la sua descrizione.
      if (printImage.size) rankings.push(printImage);
      if (print.size) rankings.push(print);
      if (image.size || text.size) {
        rankings.push(image, text);
        usedVectors = true;
      }
    } catch (error) {
      console.warn("Ricerca per significato non disponibile:", String(error).slice(0, 200));
    }
  }
  const designSize = new Map<number, number>();
  if (wantsPrint && merged.length > 1) {
    // Anche senza vettori: le parole della domanda nella descrizione della stampa.
    try {
      const ids = merged.map(({ row }) => row.id);
      // Piu' disegni: con la "e" prima chi li ha sulla stessa stampa, con la "o" chi ne ha di piu'.
      const asked = [filtersData, ...(subQueries ?? [])].filter((f) => (f.print_designs ?? "").trim());
      if (asked.length) {
        const prints = await catalogPrintSubjects(ids);
        for (const f of asked.filter((f) => (f.print_designs ?? "").includes(";"))) {
          const byDesign = printDesignRanking(prints, f);
          if (byDesign.size) rankings.push(byDesign);
        }
        // Grandezza del disegno chiesto: prima i piu' grandi (anche un logo che lo raffigura).
        for (const f of asked) {
          for (const [id, size] of designSizes(prints, f)) designSize.set(id, Math.max(size, designSize.get(id) ?? 0));
        }
        if (designSize.size) rankings.push(new Map([...designSize].filter(([, size]) => size > 0)));
      }
      const byWords = printWordMatches(await catalogPrintTexts(ids), query);
      if (byWords.size) rankings.push(byWords);
    } catch (error) {
      console.warn("Ordine delle stampe non disponibile:", String(error).slice(0, 200));
    }
  }
  const wantedStyles = [...new Set([filtersData, ...(subQueries ?? [])]
    .flatMap((f) => (f.styles ?? "").split(",").map((s) => s.trim()).filter(Boolean)))];
  let byStyle = new Map<number, number>();
  if (wantedStyles.length && merged.length > 1) {
    try {
      byStyle = styleMatches(await catalogStyles(merged.map(({ row }) => row.id)), wantedStyles);
      if (byStyle.size) rankings.push(byStyle);
    } catch (error) {
      console.warn("Ordine per stile non disponibile:", String(error).slice(0, 200));
    }
  }
  // Facce: le caratteristiche utili ordinano; formalita', estetica, condizioni e occasione
  // (filtri) dicono quanto e' sicuro ogni prodotto (alta, buona, media).
  const allFilters = [filtersData, ...(subQueries ?? [])];
  let facetSure = new Map<number, number>();
  if (allFilters.some((f) => f.facet_mode) && merged.length
      && allFilters.some((f) => f.preferred_features || f.formality || f.conditions || f.aesthetics || f.occasion_scope)) {
    try {
      const facets = facetRankings(await catalogFacets(merged.map(({ row }) => row.id)), allFilters);
      if (facets.features.size && merged.length > 1) rankings.push(facets.features);
      facetSure = facets.sure;
    } catch (error) {
      console.warn("Ordine per facce non disponibile:", String(error).slice(0, 200));
    }
  }
  if (rankings.length) merged = fuseWithSimilarity(merged, ...rankings);
  // Prima i prodotti piu' sicuri (alta, poi buona, poi media): la faccia meno sicura, il
  // materiale (dal negozio, letto con sicurezza dalla foto, probabile) e la tonalita' chiesta.
  const tonality = asksTonality(filtersData);
  // Caratteristiche chieste (impermeabile...): prima quelle dichiarate dal negozio, poi quelle
  // riconosciute solo dalla foto.
  const wantedFeatures = (filtersData.required_features ?? "").split(",").map((f) => f.trim().toLowerCase()).filter(Boolean);
  const sureLevel = (item: Scored) => Math.min(
    facetSure.get(Number(item.row.id)) ?? 2,
    item.row.material_rank == null ? 2 : Number(item.row.material_rank),
    tonality ? shadeSureLevel(item.row.shade_confidence) : 2,
    featureSureLevel(item.row.feature_confidence, wantedFeatures),
    // "Logo grande": prima chi ce l'ha davvero, poi i loghi di grandezza incerta o che non conta.
    logoSizeLevel(item.row.feature_confidence, wantedFeatures),
    // "Con logo", "con stampa": prima negozio e foto, poi solo la foto, poi solo la scheda del negozio.
    graphicSureLevel(item.row.feature_confidence, wantedFeatures),
  );
  const levels = new Map(merged.map((item) => [Number(item.row.id), sureLevel(item)]));
  merged = surestFirst(merged, levels);
  // Disegno chiesto ("felpa con un coccodrillo"): dentro ogni livello, prima i disegni grandi, poi i piccoli.
  merged = largestDesignFirst(merged, levels, designSize);
  // Prima lo stile chiesto, poi gli stili molto simili (l'ordine dentro ciascun gruppo resta).
  if (byStyle.size) merged = exactStyleFirst(merged, byStyle);
  // Domanda simile cliccata: prima i prodotti che rispettano i filtri della domanda di partenza
  // che questa non cambia (taglia S, nero, sotto 100 euro...). Stessi prodotti, solo un ordine.
  // Ogni preferenza si controlla con le stesse regole dei filtri (una query, poche alla volta).
  if (picked?.prefer?.length && !picked.append && merged.length > 1) {
    // Con piu' articoli ogni preferenza vale per il suo articolo (p.item): si controlla con i suoi filtri.
    const base = (p: Preference) => (subQueries?.length ? (p.item !== undefined ? subQueries[p.item] : undefined) : filtersData);
    const ids = await mapLimited(picked.prefer, DB_PARALLEL, (p) => {
      const own = base(p);
      return own
        ? catalogIds(queryFilters(clean(applyManualFilters({ ...own, ...p.filters }, manual))), RESULT_LIMIT)
          .then((found) => new Set(found)).catch(() => new Set<number>())
        : Promise.resolve(new Set<number>());
    });
    const matches = new Map<number, number>();
    const matched: string[] = [];
    const marked = merged.map((item) => {
      const id = Number(item.row.id);
      const labels = (picked.prefer ?? []).filter((_, i) => ids[i].has(id)).map((p) => p.label);
      if (!labels.length) return item;
      matches.set(id, labels.length);
      for (const label of labels) if (!matched.includes(label)) matched.push(label);
      return { ...item, reasons: [`come nella tua domanda: ${labels.join(", ")}`, ...item.reasons].slice(0, 3) };
    });
    if (matches.size && matches.size < merged.length) {
      merged = preferredFirst(marked, matches);
      colorNotes.push(`Prima trovi quelli piu' vicini alla tua domanda di partenza (${matched.join(", ")}).`);
    }
  }
  // Richiesta generica: categorie variate (mai piu' di due di fila della stessa), senza
  // perdere l'ordine per sicurezza e pertinenza.
  if (filtersData.generic_request || subQueries?.some((sub) => sub.generic_request)) {
    merged = [2, 1, 0, -1].flatMap((level) => diversifyByCategory(
      merged.filter((item) => (levels.get(Number(item.row.id)) ?? 2) === level),
      (item) => (byStyle.get(Number(item.row.id)) ?? 0) > 0));
  }
  merged = merged.slice(0, RESULT_LIMIT);

  // Prodotti solo probabili (confidenza media): lo si dice. Materiale non dichiarato da nessun
  // negozio: lo si riconosce dalla foto, e lo si dice.
  const probable = merged.filter((item) => (facetSure.get(Number(item.row.id)) ?? 2) <= 0).length;
  const asked = askedFacets(filtersData, vocabularyFeatures);
  if (probable && asked) {
    colorNotes.push(`${probable === merged.length ? "Questi articoli sono" : "Alcuni articoli sono"} ${asked} solo ` +
      "probabilmente, secondo la nostra analisi di scheda e foto: " +
      `${probable === merged.length ? "controlla" : "li trovi dopo quelli sicuri, controlla"} la scheda prima di acquistare.`);
  }
  const featureWarning = photoFeatureNote(merged.map((item) => item.row.feature_confidence), wantedFeatures,
    vocabularyFeatures);
  if (featureWarning) colorNotes.push(featureWarning);
  const logoWarning = logoSizeNote(merged.map((item) => logoSizeLevel(item.row.feature_confidence, wantedFeatures)),
    wantedFeatures);
  if (logoWarning) colorNotes.push(logoWarning);
  // Grafica scritta solo dal negozio: nota sopra se vale per tutti, altrimenti titolo di sezione nella lista.
  const graphic = graphicNote(merged.map((item) => item.row.feature_confidence), wantedFeatures);
  if (graphic.note) colorNotes.push(graphic.note);
  const tonalityWarning = tonalityNote(filtersData, merged.map((item) => item.row.shade_confidence));
  if (tonalityWarning) colorNotes.push(tonalityWarning);
  const material = filtersData.material;
  if (material && merged.length && merged.every((item) => item.row.material_rank != null && Number(item.row.material_rank) < 2)) {
    colorNotes.push(`Nessun negozio dichiara il materiale "${material}" per questi articoli: lo riconosciamo dalla foto` +
      `${merged.some((item) => Number(item.row.material_rank) === 0) ? " (per alcuni solo probabilmente)" : ""}, ` +
      "controlla la scheda prima di acquistare.");
  } else if (material && merged.some((item) => item.row.material_rank != null && Number(item.row.material_rank) < 2)) {
    colorNotes.push(`Dopo gli articoli dichiarati "${material}" dal negozio trovi quelli che lo sembrano dalla foto.`);
  }

  // Filtri del pannello: in contrasto con la domanda, oppure (pochi prodotti) la limitano.
  const few = merged.length <= FEW_RESULTS && !filtersData.product_code;
  if (conflicts.length) {
    colorNotes.push(`Attenzione: ${conflicts.join("; ")}. Valgono i filtri del pannello: se li hai lasciati per sbaglio, cambiali.`);
    // Il pulsante solo se senza i filtri del pannello la ricerca trova almeno un prodotto.
    try {
      if (await countFound(filtersData) > 0) suggestions.push({ label: "Togli i miei filtri", clearManual: true });
    } catch (error) {
      console.warn("Conteggio senza i filtri del pannello non riuscito:", String(error).slice(0, 200));
    }
  } else if (few && manualActive(manual, MAX_PRICE_SLIDER)) {
    try {
      const without = await countFound(filtersData);
      if (without > merged.length) {
        colorNotes.push(`I filtri del pannello limitano la ricerca: senza ne troveresti ${without >= RESULT_LIMIT ? "molti di piu'" : without}.`);
        suggestions.push({ label: "Togli i miei filtri", clearManual: true });
      }
    } catch (error) {
      console.warn("Conteggio senza i filtri del pannello non riuscito:", String(error).slice(0, 200));
    }
  }

  // Pochi prodotti (0-9): Gemini prepara domande simili, gia' con i loro filtri; si mostrano
  // solo quelle che trovano almeno un prodotto. Non per le domande simili cliccate (il sito
  // ripropone quelle gia' preparate), ne' senza Gemini.
  // Pulsanti "Si'" senza Gemini ("Vuoi vedere anche ... in taglia M?"): sempre, qualunque sia il
  // numero dei risultati. Ogni proposta allarga un solo parametro della domanda (o di una sua parte)
  // e tiene uguali gli altri; si contano i prodotti NUOVI con il pannello di adesso e si tengono le
  // 2 che ne aggiungono di piu'. Preparate prima, cosi' le domande simili non le ripetono. Non dopo
  // un "Si'" (i prodotti si aggiungono alla stessa risposta) ne' con un codice prodotto.
  timer.mark("ordine e avvisi");
  let moreOffers: SearchResponse["moreOffers"];
  if (!picked?.append && !filtersData.product_code) {
    try {
      const bases = parts.length ? parts.map((p) => p.filters) : [filtersData];
      const offers = bases.flatMap((base) => widenOffers(base, vocabularyFeatures, vocab?.prints ?? null)
        .map((offer) => ({ base, offer })));
      const known = new Map<Filters, Promise<Set<number>>>();
      const idsOf = (f: Filters) => {
        if (!known.has(f)) known.set(f, foundIds(f, manual).then((ids) => new Set(ids)));
        return known.get(f) as Promise<Set<number>>;
      };
      // Poche query alla volta (limited.ts); una proposta che non si riesce a contare non si mostra.
      const added = await mapLimited(offers, DB_PARALLEL, async ({ base, offer }) => {
        try {
          const before = await idsOf(base);
          const after = await foundIds(offer.filters, manual);
          return after.filter((id) => !before.has(id)).length;
        } catch (error) {
          console.warn("Proposta \"Vuoi vedere anche\" non contata:", String(error).slice(0, 120));
          return -1;
        }
      });
      const picks = pickWidenOffers(offers.map((o) => o.offer), added);
      // Prove: il terminale dice quali pulsanti "Si'" ha provato il sito e perche' non li mostra.
      if (flag("DEBUG_SIMILAR")) console.info(widenReport(query, widenDecisions(offers.map((o) => o.offer), added)));
      if (picks.length) moreOffers = picks.map(({ question, filters, count }) => ({ question, filters, count }));
    } catch (error) {
      console.warn("Proposte \"Vuoi vedere anche\" non disponibili:", String(error).slice(0, 200));
    }
  }
  timer.mark("pulsanti Si'");
  // Domande simili (seconda chiamata a Gemini) per la domanda o le parti con pochi prodotti. Sul
  // sito (deferSimilar) si preparano dopo, con una seconda richiesta (runSimilar): i prodotti si
  // vedono subito. Senza (valutazione, prove) si preparano qui, nella stessa risposta.
  const similarGroups: NonNullable<SearchResponse["similarGroups"]> = [];
  let similarPending: SimilarRequest | undefined;
  const weak = partsNeedingSimilar(parts, { filters: filtersData, label: query, found: merged.length });
  if (weak.length && !picked && !keywordsOnly && getSetting("SIMILAR_QUESTIONS") !== "off" && geminiConfigured() && vocab) {
    const request: SimilarRequest = {
      whole: filtersData, found: merged.length, multi: parts.length > 0,
      weak: weak.map((p) => ({ filters: p.filters, label: p.label, found: p.found })),
      avoid: (moreOffers ?? []).map((o) => o.filters),
    };
    if (options.deferSimilar) {
      similarPending = request;
    } else {
      const done = await similarFor(query, history, manual, request, vocab, timer);
      similarGroups.push(...done.similarGroups);
      colorNotes.push(...done.notes);
      for (const s of done.suggestions) if (!suggestions.some((x) => x.label === s.label)) suggestions.push(s);
    }
  }
  timer.mark("domande simili");
  // Domanda simile cliccata: le altre dello stesso gruppo (nella barra in alto) si ricontano adesso,
  // con i filtri del pannello di adesso; il browser toglie quelle che non allargano piu' la ricerca.
  let recount: SearchResponse["recount"];
  if (picked && !picked.append && picked.others?.length) {
    try {
      const counts = await mapLimited(picked.others, DB_PARALLEL, (o) => countFound(o.filters, manual));
      recount = picked.others.map((o, i) => ({ label: o.label, count: counts[i] }));
    } catch (error) {
      console.warn("Altre domande simili non ricontate:", String(error).slice(0, 200));
    }
  }

  const products: ProductResult[] = await Promise.all(
    merged.map(async ({ row, score, reasons }, idx) => ({
      id: row.id,
      title: row.title,
      // La pagina non mostra la descrizione: breve, cosi' 198 prodotti restano leggeri.
      description: row.description ? row.description.slice(0, 300) : row.description,
      brand: row.brand,
      product_type: row.product_type,
      sottocategoria: row.sottocategoria,
      gender: row.gender,
      // Colore mostrato: quello valido per la ricerca (la foto puo' aver corretto il feed).
      color: row.search_colors?.length
        ? row.search_colors
            .map((c) => ((row.disputed_colors ?? []).includes(c) ? `${c} (non confermato)` : c))
            .join(", ") + (row.color_name ? ` (${row.color_name})` : "")
        : (row.uncertain_colors?.length ?? 0) > 1
          ? `${row.uncertain_colors!.join(" o ")} (incerto)`
          : row.color,
      size: row.size,
      material: row.material,
      price: Number(row.price),
      sale_price: row.sale_price == null ? null : Number(row.sale_price),
      currency: row.currency || "EUR",
      merchant: row.merchant,
      image_link: row.image_link,
      source: row.source,
      source_updated_at: row.source_updated_at,
      // Link di tracciamento con la posizione solo per i primi 18 (quelli visti subito):
      // per gli altri il link Awin del feed, senza una chiamata ad Awin per ognuno.
      link: idx < PAGE_SIZE ? await resolveProductLink(row, idx + 1) : directProductLink(row),
      score,
      reasons,
      warning: graphicCardWarning(row.feature_confidence, wantedFeatures),
      section: graphic.section && idx === graphic.first ? graphic.section : undefined,
    })),
  );

  const notFound = products.length === 0 && missingModels.length
    ? `Non ho trovato il modello "${missingModels.join('", "')}" nel catalogo.`
    : products.length === 0 && filtersData.product_code
      ? `Non ho trovato nessun prodotto con il codice ${filtersData.product_code}.`
      : null;
  const message = notFound
    ? [notFound, ...colorNotes.filter((note) => !note.startsWith("Non ho trovato"))].join(" ")
    : products.length === 0 && colorNotes.length
      ? (colorNotes[0].startsWith("Non ho trovato") ? colorNotes
        : ["Non ho trovato articoli che rispettino tutta la richiesta.", ...colorNotes]).join(" ")
      : responseMessage(products.length, colorNotes, otherFeatures, partColors);
  timer.mark("schede e messaggio");
  if (flag("DEBUG_SIMILAR")) console.info(`${timer.summary()} ("${query}")`);
  return {
    message,
    products,
    filters: appliedFilters,
    vectors: usedVectors,
    ...(suggestions.length ? { suggestions } : {}),
    ...(similarGroups.length ? { similarGroups } : {}),
    ...(similarPending ? { similarPending } : {}),
    ...(recount ? { recount } : {}),
    ...(moreOffers ? { moreOffers } : {}),
    ...(flag("APP_DEBUG") ? { debugFilters: appliedFilters } : {}),
  };
}

/**
 * Cosa serve per preparare le domande simili dopo la risposta (sito: seconda richiesta). Filtri
 * gia' preparati dal sito: la seconda richiesta non chiama di nuovo Gemini per capire la domanda.
 */
export type SimilarRequest = NonNullable<SearchResponse["similarPending"]>;

/**
 * Domande simili (seconda chiamata a Gemini), un gruppo per ogni domanda o parte con pochi
 * prodotti: la domanda intera se ha 9 prodotti o meno; con piu' articoli ogni parte che ne ha 9 o
 * meno, anche se il totale e' piu' alto (Gemini pensa solo a quella parte). Si tengono quelle che
 * trovano almeno un prodotto senza il pannello; i conteggi mostrati sono con il pannello di adesso.
 */
async function similarFor(
  query: string, history: string, manual: ManualFilters | undefined, request: SimilarRequest, vocab: Vocabulary,
  timer = createTimer(),
): Promise<{ similarGroups: NonNullable<SearchResponse["similarGroups"]>; notes: string[]; suggestions: Suggestion[] }> {
  // Domande simili (seconda chiamata a Gemini), un gruppo per ogni domanda o parte con pochi
  // prodotti: la domanda intera se ha 9 prodotti o meno; con piu' articoli ogni parte che ne ha 9
  // o meno, anche se il totale e' piu' alto (Gemini pensa solo a quella parte). Conteggi con i
  // filtri del pannello di adesso; con il pannello attivo si tengono anche quelle a 0.
  const panelActive = manualActive(manual, MAX_PRICE_SLIDER);
  const vocabularyFeatures = vocab.features ?? null;
  const similarGroups: NonNullable<SearchResponse["similarGroups"]> = [];
  const notes: string[] = [];
  const suggestions: Suggestion[] = [];
  const { weak, whole: filtersData } = request;
  {
    const understood = (f: Filters) => Object.fromEntries(Object.entries(clean(f))
      .filter(([key, value]) => value !== "" && !["semantic_query", "use_vectors", "facet_mode", "in_stock_only"].includes(key)));
    // Una chiamata: le domande, i loro conteggi (pannello di adesso) e i controlli.
    const ask = async (title: string, text: string, info: SimilarInfo, excludedFilters: Filters[], partLabels: string[] = []) => {
      try {
        const asked = performance.now();
        const candidates = await similarQuestions(text, history, vocab, info);
        timer.detail("domande simili", "Gemini", performance.now() - asked);
        if (!candidates?.length) return null;
        const counting = performance.now();
        // Poche query alla volta (limited.ts). Una domanda che non si riesce a preparare o contare
        // (database lento) si salta: le altre restano.
        const notCounted: { label: string; reason: string }[] = [];
        const prepared = await mapLimited(candidates, DB_PARALLEL, async (c) => {
          try {
            const ready = await prepareFilters(c.label, c.filters);
            if (ready.early || ready.filters.product_code) {
              notCounted.push({ label: c.label, reason: ready.early ? "il sito risponderebbe senza cercare" : "codice prodotto" });
              return null;
            }
            const part = partOf(c.part, partLabels);
            // Senza pannello decide se tenerla; con il pannello di adesso, se mostrarla.
            const base = await countFound(ready.filters);
            const count = panelActive ? await countFound(ready.filters, manual) : base;
            // I filtri della domanda di partenza che questa non cambia: al clic ordinano.
            const original = part ? excludedFilters[1 + partLabels.indexOf(part)] : excludedFilters[0];
            const prefer = original ? preferencesFor(original, ready.filters, vocabularyFeatures) : [];
            return { label: c.label, filters: ready.filters, count, base, ...(part ? { part } : {}),
              ...(prefer.length ? { prefer } : {}) };
          } catch (error) {
            console.warn(`Domanda simile "${c.label}" non contata:`, String(error).slice(0, 120));
            notCounted.push({ label: c.label, reason: "non contata (errore del database)" });
            return null;
          }
        });
        timer.detail("domande simili", "conteggi", performance.now() - counting);
        const ok = prepared.filter((c): c is NonNullable<typeof c> => Boolean(c));
        const checked = ok.map((c) => ({ label: c.label, filters: c.filters, ...(c.part ? { part: c.part } : {}),
          ...(c.prefer ? { prefer: c.prefer } : {}) }));
        const counts = ok.map((c) => c.count);
        const baseCounts = ok.map((c) => c.base);
        const avoid = [...excludedFilters, ...request.avoid];
        const questions = similarToShow(checked, counts, vocabularyFeatures, avoid, baseCounts);
        // Prove: il terminale dice quante domande ha proposto Gemini e perche' ognuna e' stata scartata.
        if (flag("DEBUG_SIMILAR")) {
          console.info(similarReport(title, candidates.length,
            similarDecisions(checked, counts, vocabularyFeatures, avoid, baseCounts), notCounted));
        }
        return questions.length ? { question: title, questions } : null;
      } catch (error) {
        console.warn("Domande simili non disponibili:", String(error).slice(0, 200));
        return null;
      }
    };
    // Due o piu' articoli con pochi prodotti: UNA sola chiamata, domande distribuite tra loro il piu'
    // equamente possibile (ognuna dice a quale articolo si riferisce). Un solo articolo debole, o
    // una domanda semplice: la chiamata per quella sola parte.
    const groups = weak.length > 1
      ? [await ask(query, query, {
        found: weak.reduce((n, p) => n + p.found, 0), max: MAX_SIMILAR, whole: query,
        parts: weak.map((p) => ({ label: p.label, found: p.found })),
        branch: weak.map((p) => occasionBranch(p.filters, vocabularyFeatures)).filter(Boolean).join("\n"),
        colors: weak.map((p) => similarColorsText(p.filters, vocab.colorSimilar ?? {}, vocab.colorNames ?? {})).filter(Boolean).join("\n    "),
        understood: JSON.stringify(Object.fromEntries(weak.map((p) => [p.label, understood(p.filters)]))),
      }, [filtersData, ...weak.map((p) => p.filters)], weak.map((p) => p.label))]
      : await Promise.all(weak.map((part) => ask(part.label, part.label, {
        found: part.found, max: MAX_SIMILAR, branch: occasionBranch(part.filters, vocabularyFeatures),
        colors: similarColorsText(part.filters, vocab.colorSimilar ?? {}, vocab.colorNames ?? {}),
        understood: JSON.stringify(understood(part.filters)),
        ...(request.multi ? { whole: query } : {}),
      }, [part.filters])));
    similarGroups.push(...groups.filter((g): g is NonNullable<typeof g> => Boolean(g)));
  }
  // Pannello attivo che non lascia uscire nessuna domanda simile di un gruppo: lo si dice (le
  // domande restano da parte e compaiono nella barra appena il pannello cambia).
  const blocked = panelActive ? similarGroups.filter((g) => !g.questions.some((q) => q.count > 0)) : [];
  if (blocked.length) {
    notes.push(`I filtri del pannello non lasciano uscire nessuna domanda simile per ${blocked.map((g) => `"${g.question}"`).join(" e ")}: ` +
      "se li cambi, nella barra in alto compaiono quelle che trovano qualcosa.");
    try {
      if (await countFound(filtersData) > 0) {
        suggestions.push({ label: "Togli i miei filtri", clearManual: true });
      }
    } catch (error) {
      console.warn("Conteggio senza i filtri del pannello non riuscito:", String(error).slice(0, 200));
    }
  }
  if (similarGroups.some((g) => g.questions.some((q) => q.count > 0))) {
    notes.push(request.found
      ? "Per vedere piu' articoli trovi delle domande simili nella barra in alto."
      : "Prova una delle domande simili nella barra in alto.");
  }
  return { similarGroups, notes, suggestions };
}

/**
 * Seconda richiesta del sito: le domande simili di una risposta gia' mostrata. Nessuna chiamata
 * a Gemini per i filtri (sono gia' pronti); una sola per le domande simili.
 */
export async function runSimilar(
  query: string, history: string, manual: ManualFilters | undefined, request: SimilarRequest,
): Promise<{ similarGroups: NonNullable<SearchResponse["similarGroups"]>; note?: string; suggestions?: Suggestion[] }> {
  if (getSetting("SIMILAR_QUESTIONS") === "off" || !geminiConfigured() || !request.weak.length) return { similarGroups: [] };
  const vocab = await catalogVocabulary();
  const timer = createTimer();
  const done = await similarFor(query, history, manual, request, vocab, timer);
  timer.mark("domande simili");
  if (flag("DEBUG_SIMILAR")) console.info(`${timer.summary()} ("${query}", domande simili dopo la risposta)`);
  return {
    similarGroups: done.similarGroups,
    ...(done.notes.length ? { note: done.notes.join(" ") } : {}),
    ...(done.suggestions.length ? { suggestions: done.suggestions } : {}),
  };
}
