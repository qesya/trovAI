// Pulsanti "Si'" senza Gemini: "Vuoi vedere anche ...?" in fondo all'ultima risposta.
// Ogni proposta allarga UN solo parametro della domanda e tiene uguali tutti gli altri: mai piu'
// specifica della domanda dell'utente. Il sito conta i prodotti NUOVI che aggiungerebbe (con il
// pannello di adesso) e mostra le 2 che ne aggiungono di piu' (search.ts).
import type { Filters } from "../types.ts";
import { canonicalColor } from "../colors.ts";
import { shadeOffer } from "./color-tree.ts";
import {
  type FeatureVocabulary, facetEntry, groupAlternatives, nodeDescendants, splitTerms, withDescendants,
} from "./features.ts";
import { splitColors } from "./logo-colors.ts";
import { formatDesigns, parseDesigns, type PrintDesign, printLabel, printLogic, PRINT_LOGO, type PrintTree } from "./prints.ts";

export type WidenKind = "tonalita" | "prezzo" | "colori" | "ruolo" | "saldi" | "taglia" | "occasione" | "stile" | "caratteristica"
  | "stampa" | "logo_colore" | "logo_tecnica";

export interface WidenOffer {
  kind: WidenKind;
  question: string;
  filters: Filters;
  /**
   * Gradino della scala (alberi: 1 = il nodo appena sopra, 2 = quello sopra ancora...): tra le
   * proposte dello stesso tipo che trovano prodotti si mostra quella del gradino piu' basso, cioe'
   * la piu' vicina alla domanda. Senza gradino vince chi aggiunge piu' prodotti.
   */
  step?: number;
  /** Pulsante in fondo che si mostra sempre quando trova prodotti, oltre al massimo (colore del logo non visto). */
  always?: boolean;
}

/** Ultimo gradino delle stampe: qualsiasi stampa. */
const LAST_STEP = 99;

export const MAX_WIDEN_OFFERS = 2;
/** Caratteristica -> quante alternative dello stesso gruppo si provano al massimo. */
const MAX_ALTERNATIVES = 4;

const LETTER_SIZES = ["xxs", "xs", "s", "m", "l", "xl", "xxl", "3xl", "4xl"];
/** Formalita' dalla meno alla piu' formale: se la pipeline non ha scritto i simili, la piu' vicina e' quella accanto. */
const FORMALITY_SCALE = ["casual", "smart casual", "elegante"];

const join = (values: string[]) => (values.length ? values.join(", ") : null);

/** "felpe", "scarpe", "articoli": come si chiamano i prodotti nella domanda. */
function itemsOf(filters: Filters): string {
  return (filters.sottocategoria || filters.product_type || "articoli").trim();
}

/** Taglia successiva: S -> M, 42 -> 43 per le scarpe, 42 -> 44 per i vestiti. */
export function nextSize(size: string, filters: Filters): string | null {
  const value = size.trim().toLowerCase().replace(/^x{3}l$/, "3xl");
  const letter = LETTER_SIZES.indexOf(value);
  if (letter >= 0) return LETTER_SIZES[letter + 1] ?? null;
  const number = Number(value.replace(",", "."));
  if (!Number.isFinite(number) || number <= 0) return null;
  const shoes = /scarp|sneaker|stival|sandal|mocassin|ciabatt|ballerin/i
    .test(`${filters.product_type ?? ""} ${filters.sottocategoria ?? ""}`);
  const step = shoes ? 1 : number >= 34 && Number.isInteger(number) && number % 2 === 0 ? 2 : 1;
  return String(number + step);
}

const sizeLabel = (size: string) => (/^\d/.test(size) ? size : size.toUpperCase());

/**
 * Stampa (disegni chiesti): un soggetto -> il nodo sopra nell'albero (cavallo -> animale); piu'
 * disegni con la "e" -> uno in meno; piu' soggetti nello stesso disegno -> uno in meno; posizione
 * -> in qualsiasi punto; un solo disegno con un solo soggetto (o la "o") -> qualsiasi stampa.
 */
const TECHNIQUE_WORDS_FOR_OFFER: [string, string][] = [
  ["stampata", "stampato"], ["ricamata", "ricamato"], ["applicata", "applicato"], ["tessuta", "lavorato a maglia"],
  ["impressa", "in rilievo"],
];

/** "a, b o c". */
function orList(words: string[]): string {
  return words.length > 1 ? `${words.slice(0, -1).join(", ")} o ${words.at(-1)}` : words.join("");
}

function printOffers(filters: Filters, items: string, vocab: FeatureVocabulary | null, prints: PrintTree | null): WidenOffer[] {
  const designs = parseDesigns(filters.print_designs);
  if (!designs.length) return [];
  const logic = printLogic(filters);
  const offers: WidenOffer[] = [];
  const offer = (changed: PrintDesign[], step: number, note = "") => {
    const next: Filters = { ...filters, print_designs: formatDesigns(changed), print_logic: changed.length > 1 ? logic : null };
    offers.push({ kind: "stampa", question: `Vuoi vedere anche ${items} ${printLabel(next)}${note}?`, filters: next, step });
  };
  // Gradino 1, per primo: la tecnica detta -> qualsiasi tecnica ("anche ricamato o applicato?").
  designs.forEach((design, i) => {
    if (!design.technique) return;
    const others = orList(TECHNIQUE_WORDS_FOR_OFFER.filter(([t]) => t !== design.technique).map(([, word]) => word));
    offer(designs.map((d, j) => (j === i ? { ...d, technique: null } : d)), 1, ` (anche ${others})`);
  });
  // Gradino 1: solo il logo del marchio (o solo un disegno) con quel soggetto -> qualsiasi.
  designs.forEach((design, i) => {
    if (!design.mark) return;
    const any: PrintDesign = { ...design };
    delete any.mark;
    offer(designs.map((d, j) => (j === i ? any : d)), 1,
      design.mark === "logo" ? " (anche come disegno, non solo nel logo)" : " (anche nel logo del marchio)");
  });
  // Gradino 1: la grandezza detta di un soggetto ("capra piccola") -> anche le altre grandezze.
  designs.forEach((design, i) => {
    for (const [key, size] of Object.entries(design.sizes ?? {})) {
      if (!design.subjects.includes(key)) continue;
      const sizes = Object.fromEntries(Object.entries(design.sizes ?? {}).filter(([k]) => k !== key));
      const note = size === "piccolo" ? " (anche di grandezza maggiore)"
        : size === "grande" ? " (anche di grandezza minore)" : " (anche di altre grandezze)";
      offer(designs.map((d, j) => (j === i ? { ...d, sizes } : d)), 1, note);
    }
  });
  // Gradino 1: le richieste piu' vicine (posizione, "senza", un soggetto o un disegno in meno, la "o").
  designs.forEach((design, i) => {
    if (design.place) offer(designs.map((d, j) => (j === i ? { ...d, place: null } : d)), 1, " (in qualsiasi punto)");
    for (const term of design.without ?? []) {
      // "Senza" nella stampa -> anche con: il logo fuori dalla stampa -> anche con il logo dentro.
      const name = term === PRINT_LOGO ? "il logo dentro la stampa" : term.replace(/^~/, "");
      offer(designs.map((d, j) => (j === i ? { ...d, without: d.without.filter((w) => w !== term) } : d)), 1, ` (anche con ${name})`);
    }
    const names = [...design.subjects, ...design.words];
    if (names.length < 2) return;
    for (const drop of names) {
      const changed = { ...design, subjects: design.subjects.filter((s) => s !== drop), words: design.words.filter((w) => w !== drop) };
      // Il logo dentro la stampa tolto dal disegno: il logo puo' stare anche fuori.
      const note = drop === PRINT_LOGO ? " (anche con il logo fuori dalla stampa)" : ` (anche senza ${drop})`;
      offer(designs.map((d, j) => (j === i ? changed : d)), 1, note);
    }
  });
  if (designs.length >= 2 && logic === "AND") {
    designs.forEach((_, i) => offer(designs.filter((__, j) => j !== i), 1));
    // Con la "e" -> con la "o": basta uno dei disegni.
    const anyOf: Filters = { ...filters, print_logic: "OR" };
    offers.push({ kind: "stampa", question: `Vuoi vedere anche ${items} ${printLabel(anyOf)}?`, filters: anyOf, step: 1 });
  }
  // Gradini 1, 2, 3...: si risale l'albero dei soggetti (aquila -> uccello -> animale).
  designs.forEach((design, i) => {
    for (const key of design.subjects) {
      let node = prints?.nodes.get(key)?.parent ?? null;
      const seen = new Set([key]);
      for (let level = 1; node && !seen.has(node); level += 1) {
        seen.add(node);
        const above = node;
        const subjects = [...new Set(design.subjects.map((s) => (s === key ? above : s)))];
        // La grandezza detta passa al nodo sopra ("aquila grande" -> "uccello grande").
        const sizes = { ...(design.sizes ?? {}) };
        if (sizes[key]) {
          sizes[above] = sizes[key];
          delete sizes[key];
        }
        offer(designs.map((d, j) => (j === i ? { ...d, subjects, sizes } : d)), level);
        node = prints?.nodes.get(node)?.parent ?? null;
      }
    }
  });
  // Ultimo gradino, sempre: qualsiasi stampa (la voce "con stampa" filtra, se c'e'); con un'altra
  // tecnica chiesta per tutti i disegni, qualsiasi ricamo o toppa.
  const required = splitTerms(filters.required_features);
  const techniques = new Set(designs.map((d) => d.technique ?? null));
  const only = techniques.size === 1 ? [...techniques][0] : null;
  const [feature, other] = only === "ricamata" ? ["ricamato", "con altri ricami"]
    : only === "applicata" ? ["con applicazioni", "con altre toppe o applicazioni"] : ["con stampa", "con altre stampe"];
  const withPrint = vocab?.byKey.has(feature) && !required.includes(feature) ? [...required, feature] : required;
  offers.push({
    kind: "stampa", question: `Vuoi vedere anche ${items} ${other}?`, step: LAST_STEP,
    filters: { ...filters, print_designs: null, print_logic: null, required_features: join(withPrint) },
  });
  return offers;
}

/**
 * Proposte possibili per una domanda (una parte, se la domanda ha piu' articoli). Non si
 * controlla qui se trovano prodotti: lo fa search.ts.
 */
export function widenOffers(filters: Filters, vocab: FeatureVocabulary | null = null, prints: PrintTree | null = null): WidenOffer[] {
  if (filters.sub_queries?.length || filters.product_code || filters.model) return [];
  const items = itemsOf(filters);
  const offers: WidenOffer[] = [];
  const colors = (filters.color ?? "").split(",").map((c) => canonicalColor(c.trim())).filter(Boolean) as string[];

  // Tonalita': marrone scuro -> marrone medio; medio -> le altre tonalita'; un nome -> le altre sfumature.
  const shade = shadeOffer(filters);
  if (shade) offers.push({ kind: "tonalita", question: shade.question, filters: shade.filters });
  // Tono senza colore ("gilet chiari", "felpe scure") -> anche quelli di tonalita' media.
  if (!shade && !filters.color?.trim() && (filters.color_tone === "chiaro" || filters.color_tone === "scuro")
    && filters.excluded_color_tone !== "medio") {
    offers.push({ kind: "tonalita", question: `Vuoi vedere anche ${itemsOf(filters)} di tonalita' media?`,
      filters: { ...filters, color_tone: "medio" } });
  }

  // Colore del logo: i prodotti che rispettano tutto il resto ma di cui non vediamo il colore del logo
  // (la foto non lo mostra) li mostra un pulsante in fondo, con l'avviso di controllare.
  const logoColors = splitColors(filters.logo_colors);
  if (logoColors.length) {
    offers.push({
      kind: "logo_colore", always: true,
      question: "Potrebbero esserci altri articoli che rispettano la tua ricerca, ma non vediamo il colore del logo: "
        + "vuoi vederli? Controlla tu il colore del logo nella foto.",
      filters: { ...filters, logo_colors: null, logo_color_unknown: true },
    });
  }

  // Tecnica del logo: anche con il logo fatto in un altro modo.
  if (filters.logo_technique) {
    offers.push({
      kind: "logo_tecnica", question: `Vuoi vedere anche ${items} con il logo fatto in un altro modo?`,
      filters: { ...filters, logo_technique: null },
    });
  }

  // Prezzo: +20% sul massimo.
  if (filters.max_price && filters.max_price > 0) {
    const raised = Math.ceil((filters.max_price * 1.2) / 5) * 5;
    offers.push({
      kind: "prezzo", question: `Vuoi vedere anche ${items} fino a ${raised} euro?`,
      filters: { ...filters, max_price: raised },
    });
  }

  // Colori con la "e" -> con la "o": basta uno dei colori.
  if (colors.length >= 2 && filters.color_logic === "AND") {
    offers.push({
      kind: "colori", question: `Vuoi vedere anche ${items} ${colors.join(" o ")}?`,
      filters: { ...filters, color_logic: "OR" },
    });
  }

  // Colore principale -> anche come colore secondario.
  if (colors.length === 1 && filters.color_role !== "secondario" && !filters.secondary_color && !filters.color_tone) {
    offers.push({
      kind: "ruolo", question: `Vuoi vedere anche ${items} con il ${colors[0]} come colore secondario?`,
      filters: { ...filters, color_role: "secondario", color_shade: null, color_shades: null,
        color_shade_name: null, color_shade_label: null, color_name_terms: null },
    });
  }

  // Solo in saldo -> anche a prezzo pieno.
  if (filters.only_on_sale) {
    offers.push({ kind: "saldi", question: `Vuoi vedere anche ${items} a prezzo pieno?`,
      filters: { ...filters, only_on_sale: null } });
  }

  // Taglia -> la successiva.
  const next = filters.size ? nextSize(filters.size, filters) : null;
  if (next) {
    offers.push({ kind: "taglia", question: `Vuoi vedere anche ${items} in taglia ${sizeLabel(next)}?`,
      filters: { ...filters, size: next } });
  }

  offers.push(...printOffers(filters, items, vocab, prints));

  if (vocab) {
    // Occasione -> il nodo sopra nell'albero (comprende anche quella chiesta).
    const nodes = splitTerms(filters.occasion_nodes);
    if (vocab.facetMode && nodes.length === 1) {
      // Si risale l'albero un gradino alla volta: si mostra il nodo piu' vicino che trova prodotti.
      const excluded = new Set(splitTerms(filters.excluded_occasion_nodes));
      const seen = new Set([nodes[0]]);
      let parent = facetEntry(vocab, "nodo", nodes[0])?.parent ?? null;
      for (let level = 1; parent && !seen.has(parent); level += 1) {
        seen.add(parent);
        const parentEntry = facetEntry(vocab, "nodo", parent);
        if (!parentEntry) break;
        offers.push({
          kind: "occasione", question: `Vuoi vedere anche ${items} per ${parentEntry.label || parent}?`, step: level,
          filters: {
            ...filters, occasion_nodes: parent, occasion_steps: null, occasion_order: null,
            occasion_scope: join(nodeDescendants([parent], vocab).filter((k) => !excluded.has(k))),
          },
        });
        parent = parentEntry.parent ?? null;
      }
    }
    const occasions = splitTerms(filters.occasions);
    if (!vocab.facetMode && occasions.length === 1) {
      const parent = vocab.byKey.get(occasions[0])?.parent;
      const parentEntry = parent ? vocab.byKey.get(parent) : undefined;
      if (parentEntry?.kind === "occasione") {
        const excluded = new Set(splitTerms(filters.excluded_occasions));
        offers.push({
          kind: "occasione", question: `Vuoi vedere anche ${items} per ${parentEntry.label || parent}?`,
          filters: { ...filters, occasions: parent, occasion_steps: null, occasion_order: null,
            occasion_scope: join(withDescendants([parent as string], vocab).filter((k) => !excluded.has(k))) },
        });
      } else if (parentEntry?.kind === "stile") {
        // L'occasione sta dentro uno stile ampio ("trekking" dentro "outdoor"): tutto lo stile.
        offers.push({
          kind: "occasione", question: `Vuoi vedere anche ${items} in stile ${parentEntry.label || parent}?`,
          filters: { ...filters, occasions: null, occasion_scope: null, occasion_steps: null, occasion_order: null,
            styles: join([...new Set([...splitTerms(filters.styles), parent as string])]) },
        });
      }
    }

    // Stile -> lo stile piu' vicino (stili simili della lista; con le facce, la formalita' accanto).
    const styles = splitTerms(filters.styles);
    if (!vocab.facetMode && styles.length === 1) {
      const near = (vocab.byKey.get(styles[0])?.simili ?? [])
        .find((s) => !splitTerms(filters.excluded_styles).includes(s));
      if (near) {
        offers.push({ kind: "stile", question: `Vuoi vedere anche ${items} in stile ${near}?`,
          filters: { ...filters, styles: near, similar_styles: null } });
      }
    }
    // Con le facce: gli stili vicini scritti da Gemini nella pipeline (colonna simili), dal piu'
    // vicino. Per la formalita', senza simili, la voce accanto sulla scala.
    const aesthetics = splitTerms(filters.aesthetics);
    if (vocab.facetMode && aesthetics.length === 1) {
      const excluded = splitTerms(filters.excluded_aesthetics);
      const near = (facetEntry(vocab, "estetica", aesthetics[0])?.simili ?? [])
        .find((s) => !excluded.includes(s) && facetEntry(vocab, "estetica", s));
      if (near) {
        const label = facetEntry(vocab, "estetica", near)?.label || near;
        offers.push({ kind: "stile", question: `Vuoi vedere anche ${items} in stile ${label}?`,
          filters: { ...filters, aesthetics: near } });
      }
    }
    const formality = splitTerms(filters.formality);
    if (vocab.facetMode && formality.length === 1 && !filters.formality_from_occasion) {
      const at = FORMALITY_SCALE.indexOf(formality[0]);
      const excluded = splitTerms(filters.excluded_formality);
      const fromGemini = facetEntry(vocab, "formalita", formality[0])?.simili ?? [];
      const candidates = fromGemini.length ? fromGemini
        : at < 0 ? [] : [FORMALITY_SCALE[at - 1], FORMALITY_SCALE[at + 1]];
      const near = candidates.find((f) => f && !excluded.includes(f) && facetEntry(vocab, "formalita", f));
      if (near) {
        offers.push({ kind: "stile", question: `Vuoi vedere anche ${items} ${near}?`,
          filters: { ...filters, formality: near } });
      }
    }

    // Caratteristica -> un'alternativa dello stesso gruppo (girocollo -> cappuccio). Una proposta
    // per alternativa: search.ts tiene quella che aggiunge piu' prodotti.
    const required = splitTerms(filters.required_features);
    const unwanted = new Set(splitTerms(filters.excluded_features));
    for (const feature of required) {
      for (const other of groupAlternatives(vocab, feature).filter((o) => !unwanted.has(o) && !required.includes(o))
        .slice(0, MAX_ALTERNATIVES)) {
        const label = vocab.byKey.get(other)?.label || other;
        offers.push({
          kind: "caratteristica", question: `Vuoi vedere anche ${items} ${label}?`,
          filters: { ...filters, required_features: join(required.map((f) => (f === feature ? other : f))) },
        });
      }
    }
  }
  return offers;
}

/**
 * Le proposte da mostrare: quelle che aggiungono almeno un prodotto, dalla piu' utile, al
 * massimo una per tipo e MAX_WIDEN_OFFERS in tutto. ``added[i]`` = prodotti nuovi di offers[i].
 */
export function pickWidenOffers(offers: WidenOffer[], added: number[]): (WidenOffer & { count: number })[] {
  return widenDecisions(offers, added).filter((d) => d.shown).map((d) => ({ ...d.offer, count: d.count }));
}

export interface WidenDecision { offer: WidenOffer; count: number; shown: boolean; reason: string }

/**
 * Per ogni proposta: mostrata o no, e perche' (dalla piu' utile). Le stesse regole di
 * pickWidenOffers (che la usa), cosi' il resoconto nel terminale (DEBUG_SIMILAR) dice il vero.
 * ``added[i]`` < 0: conteggio non riuscito.
 */
export function widenDecisions(offers: WidenOffer[], added: number[]): WidenDecision[] {
  const counted = offers.map((offer, i) => ({ offer, count: added[i] ?? 0 }));
  // Per ogni tipo la proposta migliore tra quelle che trovano prodotti: con i gradini (alberi)
  // quella del gradino piu' basso, cioe' la piu' vicina alla domanda; senza, quella che ne
  // aggiunge di piu'. Poi i tipi si mostrano da chi aggiunge di piu', fino al massimo.
  const best = new Map<string, { offer: WidenOffer; count: number }>();
  for (const item of counted) {
    if (item.count <= 0) continue;
    const current = best.get(item.offer.kind);
    const better = !current
      || (item.offer.step ?? 0) < (current.offer.step ?? 0)
      || ((item.offer.step ?? 0) === (current.offer.step ?? 0) && item.count > current.count);
    if (better) best.set(item.offer.kind, item);
  }
  const shownKinds = [
    ...[...best.values()].filter((item) => !item.offer.always).sort((a, b) => b.count - a.count).slice(0, MAX_WIDEN_OFFERS),
    ...[...best.values()].filter((item) => item.offer.always),
  ].map((item) => item.offer);
  return counted
    .sort((a, b) => Number(shownKinds.includes(b.offer)) - Number(shownKinds.includes(a.offer)) || b.count - a.count)
    .map(({ offer, count }) => {
      const reason = count < 0 ? "non contata (errore del database)"
        : count === 0 ? "nessun prodotto nuovo"
          : shownKinds.includes(offer) ? ""
            : best.get(offer.kind)?.offer !== offer
              ? (offer.step != null ? "c'e' una proposta piu' vicina alla domanda che trova prodotti"
                : "c'e' gia' una proposta dello stesso tipo che aggiunge di piu'")
              : `oltre il massimo di ${MAX_WIDEN_OFFERS}`;
      return { offer, count: Math.max(count, 0), shown: !reason, reason: reason || "mostrata" };
    });
}

/** Resoconto per il terminale: una riga per proposta provata. */
export function widenReport(question: string, decisions: WidenDecision[]): string {
  if (!decisions.length) return `Pulsanti Si' per "${question}": nessun filtro da allargare`;
  const lines = [`Pulsanti Si' per "${question}": provati ${decisions.length}, mostrati ${decisions.filter((d) => d.shown).length}`];
  for (const d of decisions) {
    lines.push(`  ${d.shown ? "+" : "-"} ${d.offer.question} (+${d.count} prodotti)${d.shown ? "" : `: ${d.reason}`}`);
  }
  return lines.join("\n");
}
