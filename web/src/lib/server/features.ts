import type { Filters, OccasionStep } from "../types";
import { isNegated, NEGATIONS, normalize } from "../keywords.ts";

// Caratteristiche (impermeabile, zip...) e stili (elegante, sportivo...) dei prodotti.
// La lista sta nel database (tabella feature_vocabulary, vedi
// pipeline/trovai_pipeline/catalog_features.py): si aggiungono voci senza toccare il codice.
// - caratteristica chiesta -> filtro: solo i prodotti che ce l'hanno (dal testo del
//   negozio o dalla foto); se nessuno ce l'ha, alternative con un avviso;
// - caratteristica negata ("non imbottita", "senza zip") -> via chi ce l'ha;
// - stile chiesto ("elegante") -> via chi ha solo stili contrari (sportivo), poi ordina;
//   stile negato ("non sportivo") -> via chi ce l'ha;
// - caratteristica che non e' nella lista -> ordina soltanto, con un avviso, e viene
//   registrata tra le richieste (feature_requests) per aggiungerla in futuro.
// - occasione chiesta ("da trekking", "per un matrimonio", "per una cena di lavoro") ->
//   filtro piu' stretto dello stile: solo i prodotti con quell'occasione o una piu'
//   specifica (cerimonia comprende matrimonio). Se non ce ne sono si risale: occasione
//   piu' generale, poi lo stile ampio (elegante), poi le alternative, sempre dicendolo.
//   Lo stile ampio che contiene l'occasione chiesta non filtra a parte (sarebbe piu' largo).

export type { OccasionStep };

export type Kind = "caratteristica" | "stile" | "occasione" | FacetKind;
/**
 * Facce dei prodotti (tabella facet_vocabulary): formalita', estetica, condizioni e i nodi
 * dell'albero delle occasioni. Quando il catalogo le ha, prendono il posto dei vecchi stili e
 * delle vecchie occasioni.
 */
export type FacetKind = "formalita" | "estetica" | "condizione" | "nodo";
export const FACET_KINDS: FacetKind[] = ["formalita", "estetica", "condizione", "nodo"];

export interface VocabularyEntry {
  key: string;
  kind: Kind;
  label: string;
  query_terms: string[];
  opposites: string[];
  /** Stili molto simili ("sportivo" -> outdoor, streetwear): escono anche loro, dopo. */
  simili?: string[];
  /** Occasioni: la voce piu' generale che la contiene (un'occasione o uno stile ampio). */
  parent?: string | null;
  // --- Facce ---
  /** Nodo tecnico: serve un prodotto fatto apposta (filtro rigido dentro il ramo). */
  technical?: boolean;
  implied_formality?: string[];
  implied_conditions?: string[];
  implied_features?: string[];
  /** Condizioni: da quali caratteristiche si ricavano (gruppi alternativi). */
  from_features?: string[][];
  /** Condizioni: categorie a cui non si applicano (freddo per uno zaino). */
  excluded_subcategories?: string[];
  /**
   * Condizioni: parole che valgono solo per alcune categorie ("leggera" per una giacca: mezza
   * stagione) e che cedono se la domanda nomina gia' una delle condizioni in yields_to.
   */
  category_terms?: { terms: string[]; subcategories: string[]; yields_to: string[] }[];
  /** Nodo: occasione "in casa" (i suoi prodotti non salgono per il clima fuori casa). */
  indoor?: boolean;
  /** Condizione: le sue opposte (caldo / freddo). */
  opposite_conditions?: string[];
  /** Sinonimi ambigui: solo per Gemini, che capisce il contesto. */
  gemini_terms?: string[];
  /** Spiegazione per Gemini. */
  guidance?: string | null;
  /** Caratteristiche: parte del capo (collo, maniche, chiusura...), tabella feature_groups. */
  gruppo?: string | null;
  /**
   * Caratteristiche: voci piu' precise che questa contiene ("con logo" -> logo piccolo, logo
   * grande). Nel catalogo chi ne ha una ha anche questa (vista catalog_search).
   */
  contiene?: string[];
}

/** Gruppo di caratteristiche: con alternative = true le voci si sostituiscono (girocollo / cappuccio). */
export interface FeatureGroup {
  label: string;
  alternative: boolean;
}

export interface FeatureVocabulary {
  /** Il catalogo ha le facce (formalita', estetica, condizioni, albero delle occasioni). */
  facetMode?: boolean;
  entries: VocabularyEntry[];
  byKey: Map<string, VocabularyEntry>;
  /** Gruppi delle caratteristiche (vuoto con la pipeline vecchia). */
  groups: Record<string, FeatureGroup>;
  patterns: { entry: VocabularyEntry; pattern: RegExp }[];
}

/** Stessa sintassi della pipeline: "resistent* all'acqua" -> resistent[a-z0-9]* all acqua. */
export function termRegex(term: string): string {
  return term.split(/\s+/).filter(Boolean).map((token) => {
    const wildcard = token.endsWith("*");
    const words = normalize(token.replace(/\*+$/, ""));
    return words ? words.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + (wildcard ? "[a-z0-9]*" : "") : "";
  }).filter(Boolean).join(" ");
}

export function compileVocabulary(rows: VocabularyEntry[], groups: Record<string, FeatureGroup> = {}): FeatureVocabulary {
  const entries = rows.map((row) => ({
    ...row, key: row.key.trim(), query_terms: row.query_terms ?? [], opposites: row.opposites ?? [], simili: row.simili ?? [],
    parent: row.parent ?? null, gruppo: row.gruppo ?? null, contiene: row.contiene ?? [],
  }));
  const facetMode = entries.some((e) => (FACET_KINDS as string[]).includes(e.kind));
  const patterns = entries.flatMap((entry) => {
    // Nodi dell'albero e condizioni si riconoscono solo dai sinonimi: il nome di una
    // macro-categoria ("elegante", "casual") e' anche una formalita' e non indica un'occasione;
    // "caldo" da solo e' un capo che scalda (per il freddo), non il tempo caldo.
    const byWordsOnly = entry.kind === "nodo" || entry.kind === "condizione";
    // Si prova a ogni parola (anche dentro una frase gia' trovata), prima la frase piu' lunga:
    // "con logo stampato" trova anche "logo stampato", cosi' "stampato" non vale per la stampa.
    const sources = [...(byWordsOnly ? [] : [entry.key]), ...entry.query_terms].map(termRegex).filter(Boolean)
      .sort((a, b) => b.split(" ").length - a.split(" ").length);
    return sources.length ? [{ entry, pattern: new RegExp(`(?<=^| )(?=(${sources.join("|")})(?= |$))`, "g") }] : [];
  });
  // Le chiavi delle facce possono ripetersi tra facce diverse ("elegante" e' una formalita' e un
  // nodo): byKey tiene la prima, per le facce si usa facetEntry(kind, key).
  const byKey = new Map<string, VocabularyEntry>();
  for (const e of entries) if (!byKey.has(e.key)) byKey.set(e.key, e);
  return { facetMode, entries, byKey, patterns, groups };
}

/**
 * Voci alternative a una caratteristica: le altre dello stesso gruppo "alternativo"
 * (girocollo -> scollo a V, colletto, collo alto, cappuccio). Vuoto per i gruppi che si
 * sommano (prestazioni, dettagli) o senza gruppi.
 */
export function groupAlternatives(vocab: FeatureVocabulary | null, key: string): string[] {
  const entry = vocab?.entries.find((e) => e.kind === "caratteristica" && e.key === key);
  if (!vocab || !entry?.gruppo || !vocab.groups[entry.gruppo]?.alternative) return [];
  return vocab.entries.filter((e) => e.kind === "caratteristica" && e.gruppo === entry.gruppo && e.key !== key)
    .map((e) => e.key);
}

export function facetEntry(vocab: FeatureVocabulary, kind: Kind, key: string): VocabularyEntry | undefined {
  return vocab.entries.find((e) => e.kind === kind && e.key === key);
}

const NEGATED_PREPOSITIONS = new Set(["da", "per", "su", "sul", "dal", "dalla"]);

interface Mention { entry: VocabularyEntry; firstWord: number; words: number; negated: boolean }

/** Voci della lista nominate nel testo, con la posizione (per le negazioni). */
export function mentions(text: string, vocab: FeatureVocabulary, resolveOverlaps = true): Mention[] {
  const words = normalize(text).split(" ").filter(Boolean);
  const joined = words.join(" ");
  const found: Mention[] = [];
  for (const { entry, pattern } of vocab.patterns) {
    for (const match of joined.matchAll(pattern)) {
      const firstWord = joined.slice(0, match.index).split(" ").filter(Boolean).length;
      // "non da cerimonia", "non per la palestra": la negazione vale anche oltre "da"/"per".
      const negated = isNegated(words, firstWord)
        || (NEGATED_PREPOSITIONS.has(words[firstWord - 1]) && isNegated(words, firstWord - 1));
      found.push({ entry, firstWord, words: match[1].split(" ").length, negated });
    }
  }
  if (!resolveOverlaps) return found;
  // Una parola che nomina piu' voci vale per la piu' precisa:
  // - un'occasione (o un nodo dell'albero) vince su stile, formalita' ed estetica: "non da
  //   cerimonia" non esclude tutto l'elegante, "sportive ma non da corsa" tiene lo sportivo,
  //   "cena elegante" e' la serata elegante;
  // - una caratteristica vince su una condizione: "per la pioggia" resta impermeabile;
  // - tra voci dello stesso tipo vince la frase piu' lunga: "tiene caldo" e' per il freddo,
  //   la parola "caldo" dentro la frase non vale anche per il caldo.
  const wordsOf = (m: Mention) => Array.from({ length: m.words }, (_, i) => m.firstWord + i);
  const inside = (m: Mention, o: Mention) => o.words > m.words
    && m.firstWord >= o.firstWord && m.firstWord + m.words <= o.firstWord + o.words;
  const longest = found.filter((m) => !found.some((o) => o.entry.kind === m.entry.kind && inside(m, o)));
  const taken = (kinds: Kind[]) => new Set(longest.filter((m) => kinds.includes(m.entry.kind)).flatMap(wordsOf));
  const occasionWords = taken(["occasione", "nodo"]);
  const featureWords = taken(["caratteristica"]);
  return longest.filter((m) => {
    if (["stile", "formalita", "estetica"].includes(m.entry.kind)) return !wordsOf(m).some((p) => occasionWords.has(p));
    if (m.entry.kind === "condizione") return !wordsOf(m).some((p) => featureWords.has(p));
    return true;
  });
}

export const splitTerms = (value: string | null | undefined) =>
  (value ?? "").split(/[,;]/).map((t) => t.trim()).filter(Boolean);

/** Solo voci della lista del tipo indicato, senza doppioni, nell'ordine della lista. */
export function cleanKeys(value: string | null | undefined, vocab: FeatureVocabulary, kind: Kind): string | null {
  const asked = new Set(splitTerms(value).map((v) => normalize(v)));
  const known = vocab.entries.filter((e) => e.kind === kind && asked.has(normalize(e.key))).map((e) => e.key);
  return known.length ? known.join(", ") : null;
}

/** "impermeabile e con zip": per i messaggi all'utente. */
export function featureLabel(value: string, vocab: FeatureVocabulary | null): string {
  const labels = splitTerms(value).map((key) => vocab?.byKey.get(key)?.label ?? key);
  return labels.length > 1 ? `${labels.slice(0, -1).join(", ")} e ${labels.at(-1)}` : labels[0] ?? "";
}

const join = (values: Iterable<string>) => {
  const list = [...new Set(values)];
  return list.length ? list.join(", ") : null;
};

/** Voci piu' generali di un'occasione, dalla piu' vicina: matrimonio -> cerimonia, elegante. */
export function ancestors(key: string, vocab: FeatureVocabulary): string[] {
  const chain: string[] = [];
  let parent = vocab.byKey.get(key)?.parent ?? null;
  while (parent && !chain.includes(parent) && parent !== key) {
    chain.push(parent);
    parent = vocab.byKey.get(parent)?.kind === "occasione" ? vocab.byKey.get(parent)?.parent ?? null : null;
  }
  return chain;
}

/** L'occasione e tutte quelle piu' specifiche (cerimonia -> cerimonia, matrimonio). */
export function withDescendants(keys: Iterable<string>, vocab: FeatureVocabulary): string[] {
  const result = [...new Set(keys)];
  for (let i = 0; i < result.length; i++) {
    for (const entry of vocab.entries) {
      if (entry.kind === "occasione" && entry.parent === result[i] && !result.includes(entry.key)) result.push(entry.key);
    }
  }
  return result;
}


/**
 * Caratteristiche e stili richiesti ed esclusi, per una ricerca (o una sotto-ricerca):
 * dai valori di Gemini e, se c'e' la domanda, dalle parole dell'utente (anche senza
 * Gemini). Le parole che li nominano non filtrano il testo dei prodotti: un "Gore-Tex"
 * non dice "impermeabile". Le caratteristiche richieste restano tra quelle simili, che
 * ordinano.
 */
function withVocabularyFilters(filters: Filters, query: string | null, vocab: FeatureVocabulary): Filters {
  const found = query ? mentions(query, vocab) : [];
  const unwanted = splitTerms(filters.unwanted_features);
  const unwantedEntries = unwanted.flatMap((u) => mentions(u, vocab).map((m) => m.entry));
  const others = splitTerms(filters.other_features);
  const otherEntries = others.flatMap((o) => mentions(o, vocab).filter((m) => !m.negated).map((m) => m.entry));
  const of = (kind: Kind, list: VocabularyEntry[]) => list.filter((e) => e.kind === kind).map((e) => e.key);

  const pick = (kind: Kind, fromGemini: string | null | undefined) => {
    const excluded = new Set([
      ...of(kind, found.filter((m) => m.negated).map((m) => m.entry)),
      ...of(kind, unwantedEntries),
      ...splitTerms(cleanKeys(kind === "stile" ? filters.excluded_styles
        : kind === "occasione" ? filters.excluded_occasions : filters.excluded_features, vocab, kind)),
    ]);
    const wanted = [
      ...splitTerms(cleanKeys(fromGemini, vocab, kind)),
      ...of(kind, found.filter((m) => !m.negated).map((m) => m.entry)),
      ...of(kind, otherEntries),
    ].filter((key) => !excluded.has(key));
    return { wanted: new Set(wanted), excluded };
  };
  const features = pick("caratteristica", filters.required_features);
  // "con logo grande": basta la voce piu' precisa (logo grande comprende gia' con logo).
  for (const key of [...features.wanted]) {
    if ((vocab.byKey.get(key)?.contiene ?? []).some((inner) => features.wanted.has(inner))) features.wanted.delete(key);
  }
  const styles = pick("stile", filters.styles);
  const occasions = pick("occasione", filters.occasions);
  // Occasioni: si tiene la piu' specifica (matrimonio, non anche cerimonia); un'occasione
  // esclusa toglie anche quelle piu' specifiche; lo stile ampio che contiene un'occasione
  // chiesta non filtra a parte (resta come passo di riserva).
  // Uno stile escluso ("non elegante") toglie anche le sue occasioni (matrimonio, ufficio...),
  // tranne quelle chieste esplicitamente ("non elegante per l'ufficio": ufficio, senza elegante).
  // Restano anche quelle piu' specifiche o piu' generali di un'occasione chiesta.
  const asked = [...occasions.wanted];
  const kept = new Set([...withDescendants(asked, vocab), ...asked.flatMap((key) => ancestors(key, vocab))]);
  const underExcludedStyles = vocab.entries.filter((e) => e.kind === "occasione" && !kept.has(e.key)
    && ancestors(e.key, vocab).some((a) => styles.excluded.has(a))).map((e) => e.key);
  const excludedOccasions = new Set([...withDescendants(occasions.excluded, vocab), ...underExcludedStyles]);
  const wantedOccasions = [...occasions.wanted].filter((key) => !excludedOccasions.has(key)
    && ![...occasions.wanted].some((other) => other !== key && ancestors(other, vocab).includes(key)));
  const occasionAncestors = new Set(wantedOccasions.flatMap((key) => ancestors(key, vocab)));
  for (const key of [...styles.wanted]) if (occasionAncestors.has(key)) styles.wanted.delete(key);
  const scope = withDescendants(wantedOccasions, vocab).filter((key) => !excludedOccasions.has(key));
  // Lo stile chiesto e' un filtro: escono i prodotti con quello stile e quelli di uno stile
  // molto simile (dalla lista), mai uno stile escluso.
  const similarStyles = new Set([...styles.wanted].flatMap((key) => vocab.byKey.get(key)?.simili ?? [])
    .filter((key) => !styles.wanted.has(key) && !styles.excluded.has(key)));
  const unknown = others.filter((o) => !mentions(o, vocab).length);

  const words = query ? normalize(query).split(" ").filter(Boolean) : [];
  const vocabularyWords = new Set(found.flatMap((m) => words.slice(m.firstWord, m.firstWord + m.words)));
  for (const m of found.filter((x) => x.negated)) {
    for (let i = m.firstWord - 1; i >= Math.max(0, m.firstWord - 3); i--) if (NEGATIONS.has(words[i])) vocabularyWords.add(words[i]);
  }
  const isVocabularyText = (text: string) => mentions(text, vocab).length > 0;
  const keywords = (filters.search_keywords ?? "").split(/\s+/)
    .filter((w) => w && !vocabularyWords.has(normalize(w)) && !isVocabularyText(w));
  const terms = splitTerms(filters.type_terms);
  const wantedText = (t: string) => mentions(t, vocab).some((m) => features.wanted.has(m.entry.key));
  const similar = join([
    ...splitTerms(filters.similar_terms).filter((t) => !mentions(t, vocab).some((m) => features.excluded.has(m.entry.key))),
    ...terms.filter(wantedText),
    ...unknown,
  ]);
  return {
    ...filters,
    required_features: join(features.wanted),
    excluded_features: join(features.excluded),
    styles: join(styles.wanted),
    excluded_styles: join(styles.excluded),
    similar_styles: join(similarStyles),
    opposite_styles: null,
    occasions: join(wantedOccasions),
    excluded_occasions: join(excludedOccasions),
    occasion_scope: join(scope),
    occasion_steps: null,
    other_features: join(unknown),
    unwanted_features: join(unwanted.filter((u) => !isVocabularyText(u))),
    search_keywords: keywords.length ? keywords.join(" ") : null,
    type_terms: join(terms.filter((t) => !isVocabularyText(t))),
    similar_terms: similar,
  };
}

/** Posizioni delle parole della domanda che nominano una voce della lista (anche negata). */
export function vocabularyPositions(query: string, vocab: FeatureVocabulary): Set<number> {
  const positions = new Set<number>();
  for (const m of mentions(query, vocab)) {
    for (let i = m.firstWord; i < m.firstWord + m.words; i++) positions.add(i);
  }
  return positions;
}

/**
 * Caratteristiche dette dall'utente: con le parole della lista ("per la pioggia" ->
 * impermeabile, "gore-tex" -> impermeabile) o con il nome di un capo che le comprende
 * ("piumino" -> imbottito, dalla tabella delle categorie). Solo queste filtrano; quelle
 * dedotte da Gemini ordinano soltanto. Una parola che manca si aggiunge alla lista.
 */
export function featuresSaid(query: string, vocab: FeatureVocabulary, categoryFeatures: string[] = []): Set<string> {
  return new Set([
    ...mentions(query, vocab, false).filter((m) => !m.negated && m.entry.kind === "caratteristica").map((m) => m.entry.key),
    ...categoryFeatures,
  ]);
}

/** Caratteristiche e stili scritti nella domanda (con e senza Gemini). */
export function withFeaturesFromQuery(query: string, filters: Filters, vocab: FeatureVocabulary): Filters {
  const base = withVocabularyFilters(filters, query, vocab);
  return vocab.facetMode ? withFacetFilters(base, query, vocab, featuresSaid(query, vocab)) : base;
}

const VOCABULARY_FIELDS = [
  "required_features", "excluded_features", "styles", "similar_styles", "excluded_styles", "opposite_styles",
  "occasions", "excluded_occasions", "occasion_scope", "occasion_steps",
  "formality", "excluded_formality", "aesthetics", "excluded_aesthetics", "conditions", "excluded_conditions",
  "preferred_features", "occasion_nodes", "excluded_occasion_nodes", "occasion_confidence", "occasion_order",
  "facet_mode",
] as const;

/**
 * Filtri pronti per la query. Senza la lista o senza le colonne nel catalogo (pipeline
 * non ancora aggiornata) non si filtra su caratteristiche e stili: le negazioni restano
 * caratteristiche indesiderate sul testo, come prima, e il resto ordina soltanto.
 */
export function withFeaturesChecked(
  query: string, filters: Filters, vocab: FeatureVocabulary | null, categoryFeatures: string[] = [],
): Filters {
  if (!vocab) {
    const off = (item: Filters): Filters => ({
      ...item,
      ...Object.fromEntries(VOCABULARY_FIELDS.map((f) => [f, null])),
      similar_terms: join([...splitTerms(item.similar_terms), ...splitTerms(item.other_features)]),
    });
    return { ...off(filters), sub_queries: filters.sub_queries?.length ? filters.sub_queries.map(off) : filters.sub_queries };
  }
  const said = featuresSaid(query, vocab, categoryFeatures);
  if (filters.sub_queries?.length) {
    // Con piu' articoli non si sa a quale si riferisce una caratteristica: valgono i
    // valori di Gemini per ciascuna voce. Lo stile e l'occasione ("outfit elegante",
    // "outfit da montagna") valgono per tutte.
    const shared = (kind: Kind, fromGemini: string | null | undefined) => {
      const found = mentions(query, vocab).filter((m) => m.entry.kind === kind);
      return {
        wanted: [...splitTerms(cleanKeys(fromGemini, vocab, kind)), ...found.filter((m) => !m.negated).map((m) => m.entry.key)],
        excluded: found.filter((m) => m.negated).map((m) => m.entry.key),
      };
    };
    const styles = shared("stile", filters.styles);
    const occasions = shared("occasione", filters.occasions);
    if (vocab.facetMode) {
      // Facce: formalita', estetica, condizioni e occasione della domanda valgono per ogni voce.
      const facets = Object.fromEntries(FACET_FIELDS.map(([kind, wantedField, excludedField]) => {
        const found = shared(kind, filters[wantedField] as string | null);
        return [kind, { wanted: found.wanted, excluded: [...found.excluded, ...splitTerms(filters[excludedField] as string | null)] }];
      })) as Record<FacetKind, { wanted: string[]; excluded: string[] }>;
      const merged = (sub: Filters): Filters => ({
        ...sub,
        occasion_confidence: sub.occasion_confidence ?? filters.occasion_confidence ?? null,
        ...Object.fromEntries(FACET_FIELDS.flatMap(([kind, wantedField, excludedField]) => [
          [wantedField, join([...splitTerms(sub[wantedField] as string | null), ...facets[kind].wanted])],
          [excludedField, join([...splitTerms(sub[excludedField] as string | null), ...facets[kind].excluded])],
        ])),
      });
      return {
        ...withFacetFilters(withVocabularyFilters(filters, null, vocab), null, vocab, said),
        sub_queries: filters.sub_queries.map((sub) =>
          withFacetFilters(withVocabularyFilters(merged(sub), null, vocab), null, vocab, said)),
      };
    }
    return {
      ...withVocabularyFilters(filters, null, vocab),
      sub_queries: filters.sub_queries.map((sub) => withVocabularyFilters({
        ...sub,
        styles: join([...splitTerms(sub.styles), ...styles.wanted]),
        excluded_styles: join([...splitTerms(sub.excluded_styles), ...styles.excluded]),
        occasions: join([...splitTerms(sub.occasions), ...occasions.wanted]),
        excluded_occasions: join([...splitTerms(sub.excluded_occasions), ...occasions.excluded]),
      }, null, vocab)),
    };
  }
  if (vocab.facetMode) return withFacetFilters(withVocabularyFilters(filters, query, vocab), query, vocab, said);
  return withVocabularyFilters(filters, query, vocab);
}

// ---------------------------------------------------------------------------
// Facce: formalita', estetica, condizioni, albero delle occasioni

/** Faccia, campo dei valori chiesti, campo dei valori esclusi. */
export const FACET_FIELDS: [FacetKind, keyof Filters, keyof Filters][] = [
  ["formalita", "formality", "excluded_formality"],
  ["estetica", "aesthetics", "excluded_aesthetics"],
  ["condizione", "conditions", "excluded_conditions"],
  ["nodo", "occasion_nodes", "excluded_occasion_nodes"],
];

export const nodesOf = (vocab: FeatureVocabulary) => vocab.entries.filter((e) => e.kind === "nodo");

/** Nodi sopra un nodo dell'albero, dal piu' vicino alla macro-categoria. */
export function nodeAncestors(key: string, vocab: FeatureVocabulary): string[] {
  const chain: string[] = [];
  let parent = facetEntry(vocab, "nodo", key)?.parent ?? null;
  while (parent && !chain.includes(parent) && parent !== key) {
    chain.push(parent);
    parent = facetEntry(vocab, "nodo", parent)?.parent ?? null;
  }
  return chain;
}

/** Il nodo e tutto il suo ramo (cerimonia -> cerimonia, matrimonio, invitato...). */
export function nodeDescendants(keys: Iterable<string>, vocab: FeatureVocabulary): string[] {
  const result = [...new Set(keys)];
  for (let i = 0; i < result.length; i++) {
    for (const entry of nodesOf(vocab)) if (entry.parent === result[i] && !result.includes(entry.key)) result.push(entry.key);
  }
  return result;
}

/** Caratteristiche di una condizione che valgono per ogni categoria (pioggia, vento: impermeabile...). */
function universalFeatures(vocab: FeatureVocabulary): Set<string> {
  return new Set(vocab.entries.filter((e) => e.kind === "condizione" && !e.excluded_subcategories?.length)
    .flatMap((e) => (e.from_features ?? []).flat()));
}

/**
 * Facce chieste ed escluse (dai valori di Gemini e dalle parole della domanda), e cosa ne
 * fa la ricerca. Tutte filtrano su ogni grado di confidenza (alta, buona, media): l'ordine
 * mette prima i prodotti piu' sicuri e un avviso dice quando ce ne sono di solo probabili.
 * - formalita' chiesta: filtro; con un'occasione solo se l'utente la scrive;
 * - estetica chiesta: filtro; estetica negata: via chi ce l'ha;
 * - condizione chiesta: filtro; se non vale per la categoria chiesta (neve per uno zaino) non
 *   filtra e ordina per le sue caratteristiche che valgono per tutto (impermeabile);
 * - occasione (nodo dell'albero): con confidenza "bassa" non si usa; altrimenti filtra il nodo e
 *   tutto il ramo sotto. Clima e caratteristiche che sottintende ordinano soltanto;
 * - un nodo escluso toglie tutto il suo ramo.
 */
export function withFacetFilters(
  filters: Filters, query: string | null, vocab: FeatureVocabulary, said: Set<string> | null = null,
): Filters {
  const found = query ? mentions(query, vocab) : [];
  const unwanted = splitTerms(filters.unwanted_features).flatMap((u) => mentions(u, vocab).map((m) => m.entry));
  const pick = (kind: FacetKind, wantedField: keyof Filters, excludedField: keyof Filters) => {
    const keys = (value: unknown) => splitTerms(value as string | null)
      .filter((k) => vocab.entries.some((e) => e.kind === kind && normalize(e.key) === normalize(k)))
      .map((k) => vocab.entries.find((e) => e.kind === kind && normalize(e.key) === normalize(k))!.key);
    const excluded = new Set([
      ...keys(filters[excludedField]),
      ...found.filter((m) => m.negated && m.entry.kind === kind).map((m) => m.entry.key),
      ...unwanted.filter((e) => e.kind === kind).map((e) => e.key),
    ]);
    const fromWords = found.filter((m) => !m.negated && m.entry.kind === kind).map((m) => m.entry.key);
    const wanted = [...new Set([...keys(filters[wantedField]), ...fromWords])].filter((k) => !excluded.has(k));
    return { wanted, excluded, fromWords };
  };
  const formality = pick("formalita", "formality", "excluded_formality");
  const aesthetics = pick("estetica", "aesthetics", "excluded_aesthetics");
  const conditions = pick("condizione", "conditions", "excluded_conditions");
  const nodes = pick("nodo", "occasion_nodes", "excluded_occasion_nodes");

  // Occasione: un nodo escluso toglie il ramo; si tiene il nodo piu' preciso; senza Gemini le
  // parole sicure valgono come confidenza alta.
  const excludedNodes = new Set(nodeDescendants(nodes.excluded, vocab));
  const confidence = normalize(filters.occasion_confidence ?? "") || (nodes.fromWords.length ? "alta" : "media");
  let wantedNodes = confidence === "bassa" ? [] : nodes.wanted.filter((k) => !excludedNodes.has(k));
  wantedNodes = wantedNodes.filter((k) => !wantedNodes.some((o) => o !== k && nodeAncestors(o, vocab).includes(k)));
  const nodeEntries = wantedNodes.map((k) => facetEntry(vocab, "nodo", k)!).filter(Boolean);

  const subcategory = normalize(filters.sottocategoria ?? "");
  const universal = universalFeatures(vocab);
  const preferred = new Set<string>(splitTerms(filters.preferred_features));
  const excludedHere = (key: string) => Boolean(subcategory
    && facetEntry(vocab, "condizione", key)?.excluded_subcategories?.some((c) => normalize(c) === subcategory));
  // Parole del clima che nominano sia una caratteristica sia una condizione ("per la neve" ->
  // invernale e neve): se la condizione non vale per la categoria chiesta (uno zaino), anche
  // la caratteristica ordina soltanto. Una caratteristica chiesta con parole sue ("zaino
  // imbottito") resta un filtro.
  let requiredFeatures = splitTerms(filters.required_features);
  if (query && subcategory) {
    const raw = mentions(query, vocab, false).filter((m) => !m.negated);
    const wordsOf = (m: Mention) => Array.from({ length: m.words }, (_, i) => m.firstWord + i);
    const climate = raw.filter((m) => m.entry.kind === "condizione" && excludedHere(m.entry.key));
    const climateWords = new Set(climate.flatMap(wordsOf));
    const ownWords = (key: string) => raw.some((m) => m.entry.kind === "caratteristica" && m.entry.key === key
      && !wordsOf(m).some((p) => climateWords.has(p)));
    const moved = raw.filter((m) => m.entry.kind === "caratteristica" && wordsOf(m).some((p) => climateWords.has(p))
      && !ownWords(m.entry.key)).map((m) => m.entry.key);
    if (moved.length) {
      requiredFeatures = requiredFeatures.filter((f) => !moved.includes(f));
      for (const c of climate) (c.entry.from_features ?? []).flat().filter((f) => universal.has(f)).forEach((f) => preferred.add(f));
    }
  }
  // Filtrano solo le caratteristiche dette dall'utente (featuresSaid); quelle dedotte da
  // Gemini ("scarpe per il trekking" -> traspirante, antiscivolo) ordinano soltanto.
  if (said) {
    for (const f of requiredFeatures.filter((key) => !said.has(key))) preferred.add(f);
    requiredFeatures = requiredFeatures.filter((key) => said.has(key));
  }
  // Parole che dipendono dalla categoria ("leggera": mezza stagione per una giacca, per il caldo
  // per una maglietta, niente per una scarpa). Se la domanda nomina gia' una condizione a cui la
  // parola cede ("giacca calda ma leggera"), la parola ordina soltanto.
  if (query && subcategory) {
    const words = normalize(query).split(" ").filter(Boolean);
    for (const entry of vocab.entries.filter((e) => e.kind === "condizione" && e.category_terms?.length)) {
      for (const rule of entry.category_terms ?? []) {
        if (!rule.subcategories.some((c) => normalize(c) === subcategory)) continue;
        const pattern = new RegExp(`(?<=^| )(?:${rule.terms.map(termRegex).filter(Boolean).join("|")})(?= |$)`, "g");
        for (const match of words.join(" ").matchAll(pattern)) {
          const at = words.join(" ").slice(0, match.index).split(" ").filter(Boolean).length;
          if (isNegated(words, at)) {
            conditions.excluded.add(entry.key);
          } else if (rule.yields_to.some((other) => conditions.wanted.includes(other))) {
            (entry.from_features ?? []).flat().forEach((f) => preferred.add(f));
          } else if (!conditions.excluded.has(entry.key) && !conditions.wanted.includes(entry.key)) {
            conditions.wanted.push(entry.key);
          }
        }
      }
    }
  }
  // Condizione che non vale per la categoria chiesta: ordina per le sue caratteristiche universali.
  const keptConditions = conditions.wanted.filter((key) => {
    if (!excludedHere(key)) return true;
    (facetEntry(vocab, "condizione", key)?.from_features ?? []).flat().filter((f) => universal.has(f)).forEach((f) => preferred.add(f));
    return false;
  });

  // Con un'occasione la formalita' filtra solo se l'utente la scrive ("outfit elegante per
  // la montagna"): quella aggiunta da Gemini ("qualcosa da mettere a teatro" -> elegante)
  // toglierebbe prodotti adatti all'occasione. Lo stile adatto lo dice gia' l'occasione.
  const formalityWanted = query && wantedNodes.length && !formality.fromWords.length ? [] : formality.wanted;
  // Occasione: filtra il nodo chiesto e tutto il ramo sotto (montagna -> montagna, sci). Il sito
  // non risale l'albero: se i prodotti sono pochi, le domande simili le prepara Gemini.
  const scope = wantedNodes.length ? nodeDescendants(wantedNodes, vocab).filter((k) => !excludedNodes.has(k)) : [];
  if (wantedNodes.length) {
    // Clima e caratteristiche che l'occasione sottintende (montagna -> per il freddo; sci ->
    // impermeabile, termico): ordinano soltanto. Se l'utente chiede il clima opposto ("mare
    // per il freddo") quelle dell'occasione non contano.
    const required = new Set(requiredFeatures);
    const userClimate = new Set([...conditions.wanted, ...vocab.entries
      .filter((e) => e.kind === "condizione" && (e.from_features ?? []).some((g) => g.length && g.every((f) => required.has(f))))
      .map((e) => e.key)]);
    const opposed = (c: string) => [...userClimate].some((u) =>
      facetEntry(vocab, "condizione", u)?.opposite_conditions?.includes(c)
      || facetEntry(vocab, "condizione", c)?.opposite_conditions?.includes(u));
    const impliedClimate = [...new Set(nodeEntries.flatMap((e) => e.implied_conditions ?? []))];
    const opposedFeatures = new Set(impliedClimate.filter(opposed)
      .flatMap((c) => (facetEntry(vocab, "condizione", c)?.from_features ?? []).flat()));
    nodeEntries.flatMap((e) => [
      ...(e.implied_features ?? []),
      ...(e.implied_conditions ?? []).flatMap((c) => facetEntry(vocab, "condizione", c)?.from_features?.[0] ?? []),
    ]).filter((f) => !opposedFeatures.has(f)).forEach((f) => preferred.add(f));
  }
  for (const f of requiredFeatures) preferred.delete(f);
  for (const f of splitTerms(filters.excluded_features)) preferred.delete(f);

  return {
    ...filters,
    facet_mode: true,
    required_features: join(requiredFeatures),
    formality: join(formalityWanted),
    formality_from_occasion: null,
    excluded_formality: join(formality.excluded),
    aesthetics: join(aesthetics.wanted),
    excluded_aesthetics: join(aesthetics.excluded),
    conditions: join(keptConditions),
    excluded_conditions: join(conditions.excluded),
    preferred_features: join(preferred),
    occasion_nodes: join(wantedNodes),
    excluded_occasion_nodes: join(excludedNodes),
    occasion_confidence: wantedNodes.length ? confidence : null,
    occasion_scope: join(scope),
    occasion_steps: null,
    occasion_order: null,
    // I vecchi stili e le vecchie occasioni non si usano con le facce.
    styles: null, similar_styles: null, excluded_styles: null, opposite_styles: null,
    occasions: null, excluded_occasions: null,
  };
}


/**
 * Quanto e' sicuro che il prodotto abbia le caratteristiche chieste: 2 dal feed del negozio,
 * 1 viste con sicurezza solo in foto (confidenza "buona"), 0 solo probabili ("media"). Vale la
 * caratteristica meno sicura; senza dati (catalogo vecchio) 2.
 */
export function featureSureLevel(confidence: Record<string, string> | null | undefined, wanted: string[]): number {
  return Math.min(2, ...wanted.map((key) => {
    const level = confidence?.[key];
    return level === "buona" ? 1 : level === "media" ? 0 : 2;
  }));
}

const LOGO_SIZE_KEYS = ["logo piccolo", "logo standard", "logo grande"];

/** Grafiche (stampa, ricamo, toppe, logo) che il negozio scrive ma che nella foto non si vedono. */
const NOT_IN_PHOTO = "non in foto";
const GRAPHIC_LABEL: Record<string, string> = {
  "con stampa": "la stampa", ricamato: "il ricamo", "con applicazioni": "le applicazioni", "con logo": "il logo",
};

const BOTH = "testo e foto";

/**
 * Grafica chiesta (con logo, con stampa...): 2 se la dicono negozio e foto, 1 se solo la foto,
 * 0 se la scrive solo il negozio ("non in foto"). Senza la confidenza (catalogo non aggiornato): 2.
 */
export function graphicSureLevel(confidence: Record<string, string> | null | undefined, wanted: string[]): number {
  return Math.min(2, ...wanted.filter((key) => key in GRAPHIC_LABEL).map((key) => {
    const level = confidence?.[key];
    return level === NOT_IN_PHOTO ? 0 : !level || level === BOTH ? 2 : 1;
  }));
}

/** Grafiche chieste che per questo prodotto scrive solo il negozio. */
function onlyWritten(confidence: Record<string, string> | null | undefined, wanted: string[]): string[] {
  return wanted.filter((key) => key in GRAPHIC_LABEL && confidence?.[key] === NOT_IN_PHOTO);
}

function writtenPhrase(keys: string[]): { what: string; one: boolean } {
  return { what: keys.map((key) => GRAPHIC_LABEL[key]).join(" e "),
    one: keys.length === 1 && !GRAPHIC_LABEL[keys[0]].startsWith("le ") };
}

/** Avviso sulla scheda del prodotto: "Logo non visibile nella foto: lo scrive il negozio". */
export function graphicCardWarning(confidence: Record<string, string> | null | undefined, wanted: string[]): string | undefined {
  const keys = onlyWritten(confidence, wanted);
  if (!keys.length) return undefined;
  const { what, one } = writtenPhrase(keys);
  const name = what.replace(/^(il|la|le) /, "").replace(/ e (il|la|le) /g, " e ");
  return `${name[0].toUpperCase()}${name.slice(1)} non ${one ? "visibile" : "visibili"} nella foto: ` +
    `${one ? "lo" : "li"} scrive il negozio`;
}

/**
 * Avvisi per chi chiede una grafica: se tutti i prodotti la hanno solo dal negozio, una nota sopra i
 * risultati ("note"); altrimenti il titolo di una sezione prima del primo di questi ("section").
 */
export function graphicNote(confidences: (Record<string, string> | null | undefined)[], wanted: string[]):
  { note?: string; section?: string; first?: number } {
  const keys = wanted.filter((key) => confidences.some((c) => onlyWritten(c, [key]).length));
  if (!keys.length) return {};
  const { what, one } = writtenPhrase(keys);
  const text = `il negozio scrive che ${one ? "c'è" : "ci sono"} ${what}, ma nella foto non si ` +
    `${one ? "vede" : "vedono"}: controlla la scheda prima di acquistare.`;
  const first = confidences.findIndex((c) => onlyWritten(c, keys).length);
  if (first === 0 && confidences.every((c) => onlyWritten(c, keys).length)) return { note: `Per questi articoli ${text}` };
  return { section: `Da qui ${text}`, first };
}

/**
 * Grandezza del logo chiesta: 2 se il prodotto ce l'ha davvero, 1 se per quel tipo di articolo la
 * grandezza non conta ("neutra": scarpe, occhiali...). Senza la confidenza (catalogo non aggiornato): 2.
 */
export function logoSizeLevel(confidence: Record<string, string> | null | undefined, wanted: string[]): number {
  const sizes = wanted.filter((key) => LOGO_SIZE_KEYS.includes(key));
  if (!sizes.length || !confidence || !Object.keys(confidence).length) return 2;
  return Math.min(...sizes.map((key) => (confidence[key] && confidence[key] !== "neutra" ? 2 : 1)));
}

/** Avviso per chi chiede una grandezza del logo e vede anche articoli dove la grandezza non conta. */
export function logoSizeNote(levels: number[], wanted: string[]): string | undefined {
  const size = wanted.find((key) => LOGO_SIZE_KEYS.includes(key));
  const neutral = levels.filter((level) => level < 2).length;
  if (!size || !neutral) return undefined;
  const which = size.replace("logo ", "");
  return neutral === levels.length
    ? "Per questi articoli (scarpe, occhiali e simili) la grandezza del logo non conta: li mostriamo con qualsiasi logo in vista."
    : `Dopo gli articoli con il logo ${which} trovi quelli dove la grandezza del logo non conta (scarpe, occhiali e simili).`;
}

/**
 * Avviso quando alcune caratteristiche chieste (impermeabile...) sono riconosciute solo dalla
 * foto: nomina solo quelle, e dice se vale per tutti gli articoli o per alcuni.
 */
export function photoFeatureNote(confidences: (Record<string, string> | null | undefined)[], wanted: string[],
  vocab: FeatureVocabulary | null): string | undefined {
  const levels = confidences.map((c) => featureSureLevel(c, wanted));
  const fromPhoto = levels.filter((level) => level < 2).length;
  if (!fromPhoto || !wanted.length) return undefined;
  const keys = wanted.filter((key) => confidences.some((c) => featureSureLevel(c, [key]) < 2));
  const names = keys.map((key) => `"${vocab?.byKey.get(key)?.label || key}"`).join(" e ");
  const all = fromPhoto === levels.length;
  return `${all ? "Per questi articoli" : "Per alcuni articoli"} ${names} lo riconosciamo solo dalla foto: ` +
    `il negozio non lo dichiara. ${all ? "Controlla" : "Li trovi dopo quelli dichiarati dal negozio, controlla"} ` +
    "la scheda prima di acquistare.";
}
