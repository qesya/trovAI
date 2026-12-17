// Domande simili: quando una ricerca trova pochi prodotti (da 0 a FEW_RESULTS), Gemini propone
// fino a MAX_SIMILAR domande vicine a quella dell'utente, ognuna gia' con i suoi filtri. Il sito
// le controlla (contrasti, doppioni), conta i prodotti di ciascuna e mostra solo quelle che ne
// trovano almeno uno. Il clic usa i filtri gia' pronti: nessuna nuova chiamata a Gemini.
import type { Filters } from "../types";
import { canonicalColor } from "../colors.ts";
import { facetEntry, type FeatureVocabulary, groupAlternatives, nodeAncestors, nodesOf } from "./features.ts";
import { excludedLabel, printLabel } from "./prints.ts";
import { logoColorLabel, logoTechniqueLabel } from "./logo-colors.ts";

/** Fino a questo numero di prodotti la ricerca propone domande simili. */
export const FEW_RESULTS = 9;
/** Domande simili chieste a Gemini (le migliori vanno nella barra in alto, le altre di riserva). */
export const MAX_SIMILAR = 9;

const split = (value?: string | null) => (value ?? "").split(",").map((v) => v.trim()).filter(Boolean);

/**
 * Il pezzo d'albero dell'occasione chiesta, per Gemini: il percorso verso l'alto (occasioni
 * piu' generali) e le occasioni sorelle, con lo stile e il clima che ognuna sottintende. Le
 * sotto-voci si nominano soltanto (l'occasione chiesta le comprende). Senza occasione: vuoto.
 */
export function occasionBranch(filters: Filters, vocab: FeatureVocabulary | null): string {
  if (!vocab) return "";
  const describe = (key: string) => {
    const entry = facetEntry(vocab, "nodo", key);
    if (!entry) return key;
    const extra = [
      entry.implied_formality?.length ? `stile ${entry.implied_formality.join(" o ")}` : "",
      entry.implied_conditions?.length ? `clima ${entry.implied_conditions.join(" e ")}` : "",
      entry.technical ? "serve un prodotto fatto apposta" : "",
    ].filter(Boolean).join("; ");
    return `${key} (${entry.label}${extra ? `; ${extra}` : ""})`;
  };
  const nodes = [...new Set([filters, ...(filters.sub_queries ?? [])].flatMap((f) => split(f.occasion_nodes)))];
  return nodes.map((key) => {
    const entry = facetEntry(vocab, "nodo", key);
    const up = nodeAncestors(key, vocab);
    const siblings = nodesOf(vocab).filter((e) => e.parent === (entry?.parent ?? null) && e.key !== key && entry?.parent);
    const children = nodesOf(vocab).filter((e) => e.parent === key);
    // Le occasioni piu' precise (sotto-voci) non si danno a Gemini: restringerebbero la ricerca, e
    // l'occasione chiesta le comprende gia'.
    return [
      `    - Occasione chiesta: ${describe(key)}${children.length ? ` (comprende gia': ${children.map((e) => e.key).join(", ")})` : ""}`,
      `      Piu' generali (risalendo l'albero): ${up.map(describe).join(" -> ") || "nessuna, e' un ramo principale"}`,
      `      Vicine (stesso ramo): ${siblings.map((e) => describe(e.key)).join(", ") || "nessuna"}`,
    ].join("\n");
  }).join("\n");
}

/**
 * Una domanda simile in contrasto con se stessa: due climi opposti, un clima opposto a quello
 * dell'occasione (mare per il freddo), uno stile che l'occasione non prevede (elegante per la
 * palestra). Rete di sicurezza: Gemini e' istruito a non proporle, se capita si scartano.
 */
export function conflictReason(filters: Filters, vocab: FeatureVocabulary | null): string | null {
  if (!vocab) return null;
  for (const item of [filters, ...(filters.sub_queries ?? [])]) {
    const conditions = split(item.conditions);
    const opposite = (a: string, b: string) => Boolean(facetEntry(vocab, "condizione", a)?.opposite_conditions?.includes(b)
      || facetEntry(vocab, "condizione", b)?.opposite_conditions?.includes(a));
    for (const a of conditions) for (const b of conditions) if (opposite(a, b)) return `climi opposti: ${a} e ${b}`;
    for (const key of split(item.occasion_nodes)) {
      const node = facetEntry(vocab, "nodo", key);
      if (!node) continue;
      const climate = node.implied_conditions ?? [];
      for (const c of conditions) for (const n of climate) if (opposite(c, n)) return `${key} e' ${n}, non ${c}`;
      const formality = split(item.formality);
      const implied = node.implied_formality ?? [];
      if (formality.length && implied.length && !formality.some((f) => implied.includes(f))) {
        return `${key} non e' ${formality.join(" o ")}`;
      }
    }
  }
  return null;
}

// Campi che non cambiano quali prodotti escono (testo libero, ordine, dati interni).
const NOT_FILTERS = new Set(["semantic_query", "use_vectors", "similar_terms", "preferred_features", "other_features",
  "facet_mode", "occasion_confidence", "occasion_order", "occasion_steps", "formality_from_occasion", "in_stock_only",
  "generic_request", "sort_by", "part_colors"]);

function comparable(value: unknown): unknown {
  if (value == null || value === "" || value === false || (Array.isArray(value) && !value.length)) return undefined;
  if (Array.isArray(value)) return value.map(comparable);
  if (typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const key of Object.keys(value).sort()) {
      if (NOT_FILTERS.has(key)) continue;
      const v = comparable((value as Record<string, unknown>)[key]);
      if (v !== undefined) out[key] = v;
    }
    return Object.keys(out).length ? out : undefined;
  }
  if (typeof value === "string") return split(value.toLowerCase()).sort().join(", ") || undefined;
  return value;
}

/** Impronta dei filtri: due domande con la stessa impronta trovano gli stessi prodotti. */
export function filtersSignature(filters: Filters): string {
  return JSON.stringify(comparable(filters) ?? {});
}

export interface SimilarCandidate { label: string; filters: Filters }

/**
 * Le domande da tenere: senza contrasti, senza doppioni (stesso testo o stessi filtri), diverse dalla
 * domanda dell'utente e dalle domande gia' provate. I conteggi sono fatti con i filtri del pannello
 * di quel momento (``counts``); si scarta solo chi trova 0 prodotti anche con il pannello spento
 * (``baseCounts``, uguali a ``counts`` se non dati): le altre si tengono, perche' cambiando i
 * filtri del pannello possono trovare qualcosa (la barra mostra solo quelle con almeno un prodotto). Dalla piu' larga (quella che
 * trova piu' prodotti); a parita', nell'ordine di Gemini. Al massimo MAX_SIMILAR.
 */
export function similarToShow(
  candidates: SimilarCandidate[], counts: number[], vocab: FeatureVocabulary | null, excluded: Filters[] = [],
  baseCounts?: number[],
): (SimilarCandidate & { count: number })[] {
  const shown = similarDecisions(candidates, counts, vocab, excluded, baseCounts)
    .filter((d) => d.shown).map(({ candidate, count }) => ({ ...candidate, label: candidate.label.trim(), count }));
  // sort e' stabile: a parita' di prodotti resta l'ordine di Gemini (la piu' vicina prima).
  return shown.sort((a, b) => b.count - a.count);
}

export interface SimilarDecision { candidate: SimilarCandidate; count: number; shown: boolean; reason: string }

/**
 * Per ogni domanda proposta da Gemini: mostrata o no, e perche'. Le stesse regole di
 * similarToShow (che la usa), cosi' il resoconto nel terminale (DEBUG_SIMILAR) dice il vero.
 */
export function similarDecisions(
  candidates: SimilarCandidate[], counts: number[], vocab: FeatureVocabulary | null, excluded: Filters[] = [],
  baseCounts?: number[],
): SimilarDecision[] {
  const avoided = new Set(excluded.map(filtersSignature));
  const seen = new Set<string>();
  const labels = new Set<string>();
  let shown = 0;
  return candidates.map((candidate, i) => {
    const signature = filtersSignature(candidate.filters);
    const label = candidate.label.trim().toLowerCase();
    const count = counts[i] ?? 0;
    // Si scarta solo chi non trova niente nemmeno con il pannello spento (baseCounts): con il
    // pannello cambiato si riconta, e puo' tornare utile.
    const base = baseCounts ? baseCounts[i] ?? 0 : count;
    const conflict = conflictReason(candidate.filters, vocab);
    const reason = !label ? "senza testo"
      : base < 1 ? "0 prodotti anche senza i filtri del pannello"
        : avoided.has(signature) ? "stessi filtri della domanda o di un pulsante Si'"
          : seen.has(signature) ? "stessi filtri di un'altra domanda simile"
            : labels.has(label) ? "stesso testo di un'altra domanda simile"
              : conflict ? `combinazione in contrasto (${conflict})`
                : shown >= MAX_SIMILAR ? `oltre il massimo di ${MAX_SIMILAR}`
                  : "";
    if (!reason) {
      seen.add(signature);
      labels.add(label);
      shown += 1;
    }
    return { candidate, count, shown: !reason, reason: reason || "tenuta" };
  });
}

/** Resoconto per il terminale: una riga per domanda proposta da Gemini. */
export function similarReport(question: string, proposed: number, decisions: SimilarDecision[],
  notCounted: { label: string; reason: string }[] = []): string {
  const lines = [`Domande simili per "${question}": Gemini ne ha proposte ${proposed}, tenute ${decisions.filter((d) => d.shown).length}`
    + " (la barra mostra le 6 che trovano piu' prodotti con il pannello di adesso; le altre restano di riserva)"];
  for (const d of decisions) lines.push(`  ${d.shown ? "+" : "-"} ${d.candidate.label} (${d.count} prodotti): ${d.reason}`);
  for (const n of notCounted) lines.push(`  - ${n.label}: ${n.reason}`);
  return lines.join("\n");
}

/**
 * Preferenze: i filtri della domanda di partenza che la domanda simile non cambia e con cui non
 * va in contrasto. Non filtrano: al clic ordinano, prima i prodotti che le rispettano ("felpe nere
 * taglia S col cappuccio sotto 100 euro" -> "Felpe sportive girocollo taglia M": prima le nere e
 * quelle sotto 100 euro; la taglia S e il cappuccio no, perche' la domanda simile li cambia).
 */
export interface Preference {
  label: string;
  filters: Filters;
  /** Domanda simile con piu' articoli: la posizione dell'articolo (in sub_queries) che ordina. */
  item?: number;
}

interface PreferenceUnit {
  /** Filtri copiati dalla domanda di partenza. */
  keys: (keyof Filters)[];
  /** Basta uno di questi nella domanda di partenza (senza: uno qualunque di ``keys``). */
  when?: (keyof Filters)[];
  /** La domanda simile cambia questo aspetto (o lo esclude): niente preferenza. */
  changedBy: (keyof Filters)[];
  label: (f: Filters) => string;
}

const COLOR_KEYS: (keyof Filters)[] = ["color", "color_logic", "color_role", "color_shade", "color_shades",
  "color_shade_name", "color_shade_label", "color_name_terms", "secondary_color", "color_tone"];
const OCCASION_KEYS: (keyof Filters)[] = ["occasions", "occasion_nodes", "occasion_scope", "occasion_steps", "occasion_order"];

const PREFERENCE_UNITS: PreferenceUnit[] = [
  { keys: COLOR_KEYS, when: ["color", "secondary_color", "color_tone"], changedBy: [...COLOR_KEYS, "excluded_color", "excluded_color_tone"],
    label: (f) => f.color_shade_label || (f.color ? `colore ${f.color}` : f.secondary_color ? `con dettagli ${f.secondary_color}`
      : `tonalita' ${f.color_tone}`) },
  { keys: ["size"], changedBy: ["size"], label: (f) => `taglia ${/^\d/.test(String(f.size)) ? f.size : String(f.size).toUpperCase()}` },
  { keys: ["gender"], changedBy: ["gender", "excluded_gender"], label: (f) => `da ${f.gender}` },
  { keys: ["brand"], changedBy: ["brand", "excluded_brand"], label: (f) => `marca ${f.brand}` },
  { keys: ["merchant"], changedBy: ["merchant", "excluded_merchant"], label: (f) => `negozio ${f.merchant}` },
  { keys: ["material", "material_logic"], when: ["material"], changedBy: ["material", "excluded_material"], label: (f) => `in ${f.material}` },
  { keys: ["min_price", "max_price"], changedBy: ["min_price", "max_price"],
    label: (f) => (f.min_price != null && f.max_price != null ? `tra ${f.min_price} e ${f.max_price} euro`
      : f.max_price != null ? `sotto ${f.max_price} euro` : `da ${f.min_price} euro`) },
  { keys: ["only_on_sale"], changedBy: ["only_on_sale"], label: () => "in saldo" },
  { keys: ["aesthetics"], changedBy: ["aesthetics", "excluded_aesthetics"], label: (f) => `stile ${f.aesthetics}` },
  { keys: ["formality"], changedBy: ["formality", "excluded_formality"], label: (f) => String(f.formality) },
  { keys: ["styles", "similar_styles"], when: ["styles"], changedBy: ["styles", "excluded_styles"], label: (f) => `stile ${f.styles}` },
  { keys: OCCASION_KEYS, when: ["occasions", "occasion_nodes"], changedBy: [...OCCASION_KEYS, "excluded_occasions", "excluded_occasion_nodes"],
    label: (f) => `per ${f.occasion_nodes || f.occasions}` },
  { keys: ["conditions"], changedBy: ["conditions", "excluded_conditions"], label: (f) => `per ${f.conditions}` },
  // Stampa chiesta ("con stampa di cavallo"): se la domanda simile non la cambia, prima le stampe uguali.
  { keys: ["print_designs", "print_logic"], when: ["print_designs"], changedBy: ["print_designs", "print_logic"],
    label: (f) => printLabel({ ...f, print_excluded: null }) },
  // Tecnica del logo ("con logo ricamato"): prima chi ce l'ha.
  { keys: ["logo_technique"], when: ["logo_technique"], changedBy: ["logo_technique"],
    label: (f) => logoTechniqueLabel(f) },
  // Colore del logo ("con logo bianco"): prima chi ce l'ha.
  { keys: ["logo_colors", "logo_color_unknown"], when: ["logo_colors"], changedBy: ["logo_colors"],
    label: (f) => logoColorLabel(f) },
  // Grafiche escluse ("senza cuori"): prima chi non le ha.
  { keys: ["print_excluded", "print_excluded_logic"], when: ["print_excluded"], changedBy: ["print_excluded", "print_excluded_logic"],
    label: (f) => excludedLabel(f) },
  // Esclusioni ("non nere", "non Nike"): preferenze al contrario, prima chi le rispetta. Se la
  // domanda simile ha gia' la stessa esclusione, quella filtra e qui non serve.
  { keys: ["excluded_color", "excluded_color_strict"], when: ["excluded_color"], changedBy: ["excluded_color"],
    label: (f) => `non ${f.excluded_color}` },
  { keys: ["excluded_color_tone"], changedBy: ["excluded_color_tone"], label: (f) => `non di tonalita' ${f.excluded_color_tone}` },
  { keys: ["excluded_brand"], changedBy: ["excluded_brand"], label: (f) => `non ${f.excluded_brand}` },
  { keys: ["excluded_logo_brand"], changedBy: ["excluded_logo_brand"], label: (f) => `senza il logo ${f.excluded_logo_brand} in vista` },
  { keys: ["excluded_merchant"], changedBy: ["excluded_merchant"], label: (f) => `non dal negozio ${f.excluded_merchant}` },
  { keys: ["excluded_material"], changedBy: ["excluded_material"], label: (f) => `non in ${f.excluded_material}` },
  { keys: ["excluded_gender"], changedBy: ["excluded_gender"], label: (f) => `non da ${f.excluded_gender}` },
  { keys: ["excluded_aesthetics"], changedBy: ["excluded_aesthetics"], label: (f) => `non in stile ${f.excluded_aesthetics}` },
  { keys: ["excluded_formality"], changedBy: ["excluded_formality"], label: (f) => `non ${f.excluded_formality}` },
  { keys: ["excluded_styles"], changedBy: ["excluded_styles"], label: (f) => `non in stile ${f.excluded_styles}` },
  { keys: ["excluded_occasions", "excluded_occasion_nodes"], changedBy: ["excluded_occasions", "excluded_occasion_nodes"],
    label: (f) => `non per ${f.excluded_occasion_nodes || f.excluded_occasions}` },
  { keys: ["excluded_conditions"], changedBy: ["excluded_conditions"], label: (f) => `non per ${f.excluded_conditions}` },
];

const isSet = (value: unknown) => value !== null && value !== undefined && value !== "" && value !== false;

export function preferencesFor(original: Filters, similar: Filters, vocab: FeatureVocabulary | null): Preference[] {
  if (original.product_code) return [];
  // Domanda simile con piu' articoli: ogni articolo con quello della domanda di partenza della
  // stessa categoria (scarpe con scarpe, borsa con borsa); le sue preferenze ordinano solo lui.
  if (similar.sub_queries?.length) {
    const originals = original.sub_queries?.length ? original.sub_queries : [original];
    return similar.sub_queries.flatMap((sub, item) => {
      const same = originals.find((o) => sameItem(o, sub));
      return same ? itemPreferences(same, sub, vocab).map((p) => ({ ...p, item })) : [];
    });
  }
  // Domanda di partenza con piu' articoli e domanda simile su uno solo: quello della stessa categoria.
  if (original.sub_queries?.length) {
    const same = original.sub_queries.find((o) => sameItem(o, similar));
    return same ? itemPreferences(same, similar, vocab) : [];
  }
  return itemPreferences(original, similar, vocab);
}

/** Stesso articolo: stessa sottocategoria, oppure (senza) stessa tipologia. */
function sameItem(a: Filters, b: Filters): boolean {
  const norm = (v?: string | null) => (v ?? "").trim().toLowerCase();
  if (norm(a.sottocategoria) || norm(b.sottocategoria)) return norm(a.sottocategoria) === norm(b.sottocategoria);
  return Boolean(norm(a.product_type)) && norm(a.product_type) === norm(b.product_type);
}

function itemPreferences(original: Filters, similar: Filters, vocab: FeatureVocabulary | null): Preference[] {
  const out: Preference[] = [];
  for (const unit of PREFERENCE_UNITS) {
    if (!(unit.when ?? unit.keys).some((key) => isSet(original[key]))) continue;
    if (unit.changedBy.some((key) => isSet(similar[key]))) continue;
    const patch = Object.fromEntries(unit.keys.filter((key) => isSet(original[key])).map((key) => [key, original[key]])) as Filters;
    if (Object.keys(patch).length) out.push({ label: unit.label(original), filters: patch });
  }
  // Caratteristiche una per una: si salta quella che la domanda simile chiede gia', esclude o
  // sostituisce con un'alternativa dello stesso gruppo (cappuccio -> girocollo).
  const asked = split(similar.required_features);
  const excluded = split(similar.excluded_features);
  for (const feature of split(original.required_features)) {
    if (asked.includes(feature) || excluded.includes(feature)) continue;
    if (groupAlternatives(vocab, feature).some((other) => asked.includes(other))) continue;
    const label = vocab?.byKey.get(feature)?.label || feature;
    out.push({ label, filters: { required_features: [...asked, feature].join(", ") } });
  }
  // Caratteristiche escluse ("senza cappuccio"): prima chi non le ha, se la domanda simile non le
  // chiede e non le esclude gia'.
  for (const feature of split(original.excluded_features)) {
    if (asked.includes(feature) || excluded.includes(feature)) continue;
    const label = (vocab?.byKey.get(feature)?.label || feature).replace(/^con /, "");
    out.push({ label: `senza ${label}`, filters: { excluded_features: [...excluded, feature].join(", ") } });
  }
  return out;
}

/** Preferenze rimandate dal browser al clic: al massimo 12, testo breve, filtri semplici. */
export function sanitizePreferences(value: unknown): Preference[] {
  if (!Array.isArray(value)) return [];
  return value.slice(0, 12).flatMap((entry) => {
    if (!entry || typeof entry !== "object") return [];
    const v = entry as Record<string, unknown>;
    const filters = sanitizePickedFilters(v.filters, 1);
    const item = typeof v.item === "number" && Number.isInteger(v.item) && v.item >= 0 && v.item < 6 ? v.item : undefined;
    return filters && typeof v.label === "string" && Object.keys(filters).length
      ? [{ label: v.label.slice(0, 80), filters, ...(item !== undefined ? { item } : {}) }] : [];
  });
}

/**
 * Prima i prodotti che rispettano piu' preferenze (``matches``: id -> quante), l'ordine di prima
 * dentro ogni gruppo. Mai prodotti in meno: e' solo un ordine.
 */
export function preferredFirst<T extends { row: { id: number | string } }>(items: T[], matches: Map<number, number>): T[] {
  return items.map((item, index) => ({ item, index, n: matches.get(Number(item.row.id)) ?? 0 }))
    .sort((a, b) => b.n - a.n || a.index - b.index).map(({ item }) => item);
}

/**
 * Filtri di una domanda simile rimandati dal browser al clic: si accettano solo valori semplici
 * (testo breve, numeri, vero/falso) e al massimo 6 voci in sub_queries. Tutto il resto si scarta:
 * il sito li ricontrolla poi con le sue regole (prepareFilters), come i filtri di Gemini.
 */
export function sanitizePickedFilters(value: unknown, depth = 0): Filters | null {
  if (!value || typeof value !== "object" || Array.isArray(value) || JSON.stringify(value).length > 20_000) return null;
  const out: Record<string, unknown> = {};
  for (const [key, v] of Object.entries(value as Record<string, unknown>)) {
    if (!/^[a-z_]{1,40}$/.test(key)) continue;
    if (typeof v === "string") out[key] = v.slice(0, 300);
    else if (typeof v === "number" && Number.isFinite(v)) out[key] = v;
    else if (typeof v === "boolean") out[key] = v;
    else if (key === "sub_queries" && depth === 0 && Array.isArray(v)) {
      out[key] = v.slice(0, 6).map((item) => sanitizePickedFilters(item, 1)).filter(Boolean);
    }
  }
  return out as Filters;
}

/**
 * Nome di una parte di una domanda con piu' articoli, per i messaggi e per la barra delle domande
 * simili: il capo e il colore chiesti ("scarpe di colore bianco", "maglioni di colore bordeaux",
 * "felpe"). Senza accordi di genere, cosi' vale per ogni capo.
 */
export function describeItem(filters: Filters): string {
  const first = (value?: string | null) => (value ?? "").split(",").map((v) => v.trim()).find(Boolean);
  const noun = first(filters.sottocategoria) ?? first(filters.type_terms) ?? first(filters.product_type) ?? "articoli";
  const colors = (filters.color ?? "").split(",").map((c) => canonicalColor(c.trim()) ?? c.trim()).filter(Boolean);
  if (!colors.length) return noun;
  const name = filters.color_shade_label && colors.length === 1 && filters.color_shade_label !== colors[0]
    ? filters.color_shade_label : null;
  const shade = !name && colors.length === 1 && filters.color_shade ? ` ${filters.color_shade}` : "";
  const joined = name ?? colors.join(filters.color_logic === "AND" ? " e " : " o ");
  return `${noun} di colore ${joined}${shade}`;
}

export interface SearchPart { filters: Filters; label: string; found: number }

/**
 * Per quali domande chiedere a Gemini le domande simili: con piu' articoli, ogni parte che ha
 * trovato FEW_RESULTS prodotti o meno (anche se il totale e' piu' alto); con un solo articolo, la
 * domanda intera se ne ha trovati FEW_RESULTS o meno. Mai per un codice EAN.
 */
export function partsNeedingSimilar(parts: SearchPart[], whole: SearchPart): SearchPart[] {
  if (whole.filters.product_code) return [];
  if (parts.length) return parts.filter((p) => p.found <= FEW_RESULTS);
  return whole.found <= FEW_RESULTS ? [whole] : [];
}

/**
 * A quale articolo si riferisce una domanda simile preparata per piu' articoli insieme: il nome
 * scritto da Gemini, confrontato senza maiuscole e spazi in piu' (anche se ne contiene uno solo).
 */
export function partOf(written: string | undefined, labels: string[]): string | undefined {
  if (!written || !labels.length) return undefined;
  const norm = (t: string) => t.toLowerCase().replace(/\s+/g, " ").trim();
  const w = norm(written);
  return labels.find((l) => norm(l) === w) ?? labels.find((l) => w.includes(norm(l)) || norm(l).includes(w));
}

/** Richiesta delle domande simili dopo la risposta (/api/similar), come la manda il browser. */
export interface SimilarRequestInput {
  whole: Filters; found: number; multi: boolean;
  weak: { filters: Filters; label: string; found: number }[];
  avoid: Filters[];
}

/**
 * Controllo della richiesta rimandata dal browser: filtri semplici (come per i clic), al massimo 6
 * parti con pochi prodotti (da 0 a FEW_RESULTS) e 4 pulsanti "Si'". Altrimenti null.
 */
export function sanitizeSimilarRequest(value: unknown): SimilarRequestInput | null {
  if (!value || typeof value !== "object") return null;
  const v = value as Record<string, unknown>;
  const whole = sanitizePickedFilters(v.whole);
  const count = (n: unknown) => (typeof n === "number" && Number.isInteger(n) && n >= 0 ? Math.min(n, 10_000) : null);
  const found = count(v.found);
  if (!whole || found === null || !Array.isArray(v.weak)) return null;
  const weak = v.weak.slice(0, 6).flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const p = item as Record<string, unknown>;
    const filters = sanitizePickedFilters(p.filters, 1);
    const partFound = count(p.found);
    return filters && typeof p.label === "string" && p.label.trim() && partFound !== null && partFound <= FEW_RESULTS
      ? [{ filters, label: p.label.slice(0, 200), found: partFound }] : [];
  });
  if (!weak.length) return null;
  const avoid = (Array.isArray(v.avoid) ? v.avoid : []).slice(0, 4)
    .map((f) => sanitizePickedFilters(f)).filter((f): f is Filters => Boolean(f));
  return { whole, found, multi: v.multi === true, weak, avoid };
}
