// Stampe dei prodotti: i DISEGNI chiesti filtrano, scena, stile e colori della stampa ORDINANO
// soltanto. L'albero dei soggetti lo scrive la pipeline (pipeline/trovai_pipeline/catalog_prints.py,
// tabella print_subject_vocabulary); ogni grafica di un prodotto e' una riga di catalog_product_prints.
//
// Un disegno chiesto e' un insieme di soggetti che stanno sulla STESSA stampa (una scena: "un
// bambino che gioca a pallone"), con una scritta e una posizione facoltative. Piu' disegni si
// collegano con la "e" (il prodotto li ha tutti, sulla stessa stampa o su stampe diverse) o con
// la "o" (ne basta uno), come i colori.
//
// Nei filtri i disegni sono una stringa (print_designs): disegni separati da ";", dentro un
// disegno le voci separate da ","; "@dietro" e' la posizione, "\"goal\"" la scritta, "~parola"
// un soggetto che l'albero non ha (si cerca nella descrizione della stampa), "!soggetto" un
// soggetto che in QUELLA stampa non deve esserci ("montagna, !logo del marchio": il logo fuori),
// "#ricamata" la tecnica (stampata, ricamata, applicata; senza: qualsiasi tecnica, "un cuore" trova
// stampe, ricami e toppe). Le grafiche escluse dal prodotto ("senza cuori") hanno lo stesso
// formato in print_excluded. Modulo puro: niente database.
import type { Filters } from "../types.ts";
import { normalize } from "../keywords.ts";

export interface PrintSubjectRow {
  key: string;
  parent: string | null;
  synonyms: string[];
}

export interface PrintTree {
  nodes: Map<string, PrintSubjectRow>;
  /** Forma confrontabile di nomi e sinonimi -> nodo. */
  index: Map<string, string>;
  /** Numero massimo di parole di un nome o sinonimo (per le frasi come "barca a vela"). */
  longest: number;
  /** Le grafiche del catalogo hanno la tecnica (pipeline aggiornata): "#ricamata" puo' filtrare. */
  techniques: boolean;
}

/** Come e' fatta la grafica (colonna tecnica di catalog_product_prints). */
// "tessuta": lavorata nella maglia o nel tessuto (jacquard, intarsio); "impressa": in rilievo o incisa
// (goffrata, a caldo sulla pelle). Nessuna delle due e' un ricamo.
export type Technique = "stampata" | "ricamata" | "applicata" | "tessuta" | "impressa";
export const TECHNIQUES: Technique[] = ["stampata", "ricamata", "applicata", "tessuta", "impressa"];
const TECHNIQUE_WORDS: Record<string, Technique> = {
  stampa: "stampata", stampe: "stampata", stampata: "stampata", stampato: "stampata", stampati: "stampata",
  stampate: "stampata", print: "stampata", printed: "stampata",
  ricamo: "ricamata", ricami: "ricamata", ricamata: "ricamata", ricamato: "ricamata", ricamati: "ricamata",
  ricamate: "ricamata", embroidered: "ricamata", embroidery: "ricamata",
  toppa: "applicata", toppe: "applicata", patch: "applicata", applicazione: "applicata", applicazioni: "applicata",
  applicata: "applicata", applicato: "applicata",
  tessuta: "tessuta", jacquard: "tessuta", intarsio: "tessuta", intarsi: "tessuta",
  intarsiato: "tessuta", intarsiata: "tessuta", intarsiati: "tessuta", intarsiate: "tessuta", knitted: "tessuta",
  impressa: "impressa", impresso: "impressa", rilievo: "impressa", inciso: "impressa", incisa: "impressa",
  incisi: "impressa", goffrato: "impressa", goffrata: "impressa", embossed: "impressa", embossato: "impressa",
  debossed: "impressa", impressione: "impressa",
};

/** "ricamo", "stampato", "patch" -> la tecnica; null se la parola non la dice. */
export function techniqueOf(value: string | null | undefined): Technique | null {
  return TECHNIQUE_WORDS[normalize(value).replace(/^#/, "")] ?? null;
}

/** Dove sta il disegno sul capo -> posizioni salvate dalla pipeline (colonna posizione). */
export const PRINT_PLACES: Record<string, string[]> = {
  davanti: ["petto", "fronte intero"],
  dietro: ["schiena"],
  manica: ["manica"],
  gamba: ["gamba"],
};
const PLACE_WORDS: Record<string, string> = {
  davanti: "davanti", fronte: "davanti", frontale: "davanti", anteriore: "davanti", petto: "davanti", front: "davanti",
  chest: "davanti", "fronte intero": "davanti",
  dietro: "dietro", retro: "dietro", schiena: "dietro", posteriore: "dietro", back: "dietro",
  manica: "manica", maniche: "manica", braccio: "manica", sleeve: "manica",
  gamba: "gamba", gambe: "gamba", leg: "gamba",
};

export interface PrintDesign {
  /** Nodi dell'albero (o, prima di risolverli, le parole di Gemini o dell'utente). */
  subjects: string[];
  /** Soggetti che l'albero non ha: si cercano nella descrizione della stampa. */
  words: string[];
  text: string | null;
  place: string | null;
  /** Soggetti che in questa stampa NON devono esserci (nodi, o "~parola" per la descrizione). */
  without: string[];
  /** Tecnica chiesta ("con un cuore ricamato"); null: qualsiasi (stampa, ricamo, toppa). */
  technique?: Technique | null;
  /** Grandezza chiesta per un soggetto ("una capra piccola"): soggetto -> piccolo, standard o grande. */
  sizes?: Record<string, SubjectSize>;
  /**
   * "logo": solo il logo del marchio che raffigura il soggetto ("felpa con il logo a forma di coccodrillo",
   * "#marchio"). "disegno": solo un disegno, non il logo ("un coccodrillo ma non il logo Lacoste", "#disegno").
   * Senza: qualsiasi.
   */
  mark?: "logo" | "disegno";
}

const MARK_OF: Record<string, "logo" | "disegno"> = {
  marchio: "logo", logo: "logo", disegno: "disegno", "non marchio": "disegno", "non logo": "disegno",
};

/** Grandezza di un soggetto rispetto al capo, come per i loghi: piccolo sotto il 15%, grande da un terzo. */
export type SubjectSize = "piccolo" | "standard" | "grande";
const SIZE_WORDS: Record<string, SubjectSize> = {
  piccolo: "piccolo", piccola: "piccolo", piccoli: "piccolo", piccole: "piccolo", piccolino: "piccolo",
  piccolina: "piccolo", mini: "piccolo", minuscolo: "piccolo", minuscola: "piccolo", minuscoli: "piccolo",
  minuscole: "piccolo", small: "piccolo", tiny: "piccolo",
  medio: "standard", media: "standard", medi: "standard", medie: "standard", standard: "standard",
  grande: "grande", grandi: "grande", gigante: "grande", giganti: "grande", enorme: "grande", enormi: "grande",
  maxi: "grande", grosso: "grande", grossa: "grande", grossi: "grande", grosse: "grande", big: "grande",
  large: "grande", huge: "grande",
};

/** "piccola", "gigante", "maxi" -> la grandezza del soggetto; null se la parola non la dice. */
export function subjectSizeOf(value: string | null | undefined): SubjectSize | null {
  return SIZE_WORDS[normalize(value).replace(/^%/, "")] ?? null;
}

/** Condizione SQL sulla grandezza di un soggetto (colonna larghezza_relativa): NULL (non misurato) non passa. */
export function sizeCondition(column: string, size: SubjectSize): string {
  return size === "piccolo" ? `${column} < 0.15`
    : size === "grande" ? `${column} >= 1.0 / 3` : `(${column} >= 0.15 AND ${column} < 1.0 / 3)`;
}

/** Il logo del marchio dentro una stampa e' un soggetto di quella stampa (nodo dell'albero). */
export const PRINT_LOGO = "logo del marchio";

export type PrintLogic = "AND" | "OR";

const splitList = (value: string | null | undefined) =>
  (value ?? "").split(/[,;]/).map((t) => t.trim()).filter(Boolean);
const joinList = (values: string[]) => (values.length ? [...new Set(values)].join(", ") : null);

/**
 * "cavalli" e "cavallo" -> "cavall", "montagne" -> "montagn", "teschi" e "teschio" -> "tesch". Stessa regola della pipeline
 * (subject_stem in catalog_prints.py).
 */
export function subjectStem(value: unknown): string {
  // Le parole in -io fanno il plurale in -i ("teschio" / "teschi"): stessa forma.
  const word = (w: string) => (w.length > 4 && w.endsWith("io") ? w.slice(0, -2) : w.length > 3 ? w.slice(0, -1) : w);
  return normalize(value).split(" ").filter(Boolean).map(word).join(" ");
}

export function compilePrintTree(rows: PrintSubjectRow[], techniques = false): PrintTree {
  const nodes = new Map(rows.map((row) => [row.key, { ...row, synonyms: row.synonyms ?? [] }]));
  const index = new Map<string, string>();
  let longest = 1;
  const remember = (term: string, key: string) => {
    const stem = subjectStem(term);
    if (!stem) return;
    if (!index.has(stem)) index.set(stem, key);
    longest = Math.max(longest, stem.split(" ").length);
  };
  for (const row of rows) remember(row.key, row.key);
  for (const row of rows) for (const synonym of row.synonyms ?? []) remember(synonym, row.key);
  return { nodes, index, longest, techniques };
}

/** Il nodo di una parola o frase ("cavalli" -> cavallo, "horse" -> cavallo), se c'e'. */
export function subjectNode(term: string, tree: PrintTree): string | undefined {
  return tree.index.get(subjectStem(term));
}

/** "dietro", "sulla schiena", "back" -> "dietro"; null se non e' una posizione. */
export function placeOf(value: string | null | undefined): string | null {
  const clean = normalize(value).replace(/^(sul|sulla|sui|sulle|nel|nella|in|sul retro|al|alla)\s+/, "").trim();
  return PLACE_WORDS[clean] ?? null;
}

const cleanText = (value: string) => value.replace(/["“”;,@~#]/g, " ").replace(/\s+/g, " ").trim().slice(0, 60);

/** Disegni da una stringa di print_designs (scritta da Gemini o dal sito). */
export function parseDesigns(value: string | null | undefined): PrintDesign[] {
  const designs: PrintDesign[] = [];
  for (const raw of (value ?? "").slice(0, 600).split(";")) {
    let rest = raw;
    let text: string | null = null;
    rest = rest.replace(/["“]([^"”]{1,60})["”]/, (_, written: string) => {
      text = cleanText(written) || null;
      return " ";
    });
    let place: string | null = null;
    rest = rest.replace(/@\s*([^,@#]+)/g, (_, where: string) => {
      place = place ?? placeOf(where);
      return " ";
    });
    let technique: Technique | null = null;
    let mark: "logo" | "disegno" | null = null;
    rest = rest.replace(/#\s*([^,@#]+)/g, (_, how: string) => {
      const asked = MARK_OF[normalize(how)];
      if (asked) mark = mark ?? asked;
      else technique = technique ?? techniqueOf(how);
      return " ";
    });
    const subjects: string[] = [];
    const words: string[] = [];
    const without: string[] = [];
    const sizes: Record<string, SubjectSize> = {};
    for (const part of rest.split(",").map((t) => t.trim()).filter(Boolean)) {
      // "capra %piccolo": la grandezza chiesta per quel soggetto.
      let size: SubjectSize | null = null;
      const item = part.replace(/%\s*([^\s,%]+)/g, (_, word: string) => {
        size = size ?? subjectSizeOf(word);
        return " ";
      }).trim();
      if (!item) continue;
      if (item.startsWith("!")) {
        const term = item.slice(1).trim();
        if (term.startsWith("~") && normalize(term.slice(1))) without.push(`~${normalize(term.slice(1))}`);
        else if (normalize(term)) without.push(term.toLowerCase());
      } else if (item.startsWith("~")) {
        const word = normalize(item.slice(1));
        if (word) words.push(word);
      } else if (normalize(item)) {
        subjects.push(item.toLowerCase().trim());
        if (size) sizes[item.toLowerCase().trim()] = size;
      }
    }
    // Un disegno fatto solo di "senza" non dice cosa cercare: non vale.
    if (subjects.length || words.length || text) {
      designs.push({ subjects: [...new Set(subjects)], words: [...new Set(words)], text, place,
        without: [...new Set(without)], technique, ...(Object.keys(sizes).length ? { sizes } : {}),
        ...(mark ? { mark } : {}) });
    }
  }
  return designs.slice(0, 4);
}

export function formatDesigns(designs: PrintDesign[]): string | null {
  const parts = designs.map((d) => [...d.subjects.map((s) => (d.sizes?.[s] ? `${s} %${d.sizes[s]}` : s)),
    ...d.words.map((w) => `~${w}`),
    ...(d.text ? [`"${d.text}"`] : []), ...(d.place ? [`@${d.place}`] : []), ...(d.technique ? [`#${d.technique}`] : []),
    ...(d.mark ? [d.mark === "logo" ? "#marchio" : "#disegno"] : []),
    ...(d.without ?? []).map((w) => `!${w}`)]
    .join(", ")).filter(Boolean);
  return parts.length ? parts.join("; ") : null;
}

export function printLogic(filters: Filters): PrintLogic {
  return filters.print_logic === "OR" ? "OR" : "AND";
}

/** Tra le grafiche escluse: "OR" (default: via il prodotto che ne ha una) o "AND" (solo chi le ha tutte). */
export function excludedLogic(filters: Filters): PrintLogic {
  return filters.print_excluded_logic === "AND" ? "AND" : "OR";
}

export function asksPrint(filters: Filters): boolean {
  return parseDesigns(filters.print_designs).length > 0 || parseDesigns(filters.print_excluded).length > 0;
}

const PLACE_LABEL: Record<string, string> = { davanti: "davanti", dietro: "dietro", manica: "sulla manica", gamba: "sulla gamba" };

/** Come si chiama la grafica nei messaggi: per tecnica, o "disegno" se va bene qualsiasi. */
const TECHNIQUE_LABEL: Record<string, string> = {
  stampata: "stampa", ricamata: "ricamo", applicata: "toppa", tessuta: "jacquard", impressa: "rilievo", "": "disegno",
};

const SIZE_LABEL: Record<SubjectSize, string> = { piccolo: "piccole", standard: "medie", grande: "grandi" };

function designLabel(design: PrintDesign): string {
  const names = [...design.subjects.map((n) => (design.sizes?.[n] ? `${n} di dimensioni ${SIZE_LABEL[design.sizes[n]]}` : n)),
    ...design.words].map((n) => (n === PRINT_LOGO ? "il logo dentro" : n));
  const what = names.length
    ? `di ${names.join(" e ")}${design.text ? ` con la scritta "${design.text}"` : ""}`
    : `con la scritta "${design.text}"`;
  const without = (design.without ?? []).map((w) => (w === PRINT_LOGO ? "il logo dentro" : w.replace(/^~/, "")));
  const withoutLabel = without.length ? ` senza ${without.join(" e ")}` : "";
  const mark = design.mark === "logo" ? " nel logo del marchio" : design.mark === "disegno" ? " (non nel logo del marchio)" : "";
  return `${what}${mark}${design.place ? ` ${PLACE_LABEL[design.place] ?? design.place}` : ""}${withoutLabel}`;
}

/**
 * "con stampa di cavallo e di teschio", "con stampa di cavallo o di cane", "con stampa di cavallo
 * davanti e con la scritta "goal" dietro": per i messaggi.
 */
export function printLabel(filters: Filters): string {
  const designs = parseDesigns(filters.print_designs);
  const excluded = excludedLabel(filters);
  if (!designs.length) return excluded || "con stampa";
  const sorted = [...designs.filter((d) => d.subjects.length || d.words.length), ...designs.filter((d) => !d.subjects.length && !d.words.length)];
  // "con stampa di cavallo e di teschio": la tecnica si ripete solo quando cambia.
  let last: string | null = null;
  const parts = sorted.map((design) => {
    const what = designLabel(design);
    if (!what.startsWith("di ")) {
      last = null;
      return what;
    }
    const name = TECHNIQUE_LABEL[design.technique ?? ""];
    const out = name === last ? what : `con ${name} ${what}`;
    last = name;
    return out;
  });
  const joined = parts.join(printLogic(filters) === "OR" ? " o " : " e ");
  return excluded ? `${joined} e ${excluded}` : joined;
}

/** "senza cuore ne' teschio", "senza stampa di cuore", "senza cuore e teschio insieme". */
export function excludedLabel(filters: Filters): string {
  const designs = parseDesigns(filters.print_excluded);
  if (!designs.length) return "";
  const parts = designs.map((design) => {
    const names = [...design.subjects, ...design.words].map((n) => (n === PRINT_LOGO ? "il logo" : n));
    const what = names.length ? names.join(" e ") : `la scritta "${design.text}"`;
    const how = design.technique ? `${TECHNIQUE_LABEL[design.technique]} di ` : "";
    return `${how}${what}${design.place ? ` ${PLACE_LABEL[design.place] ?? design.place}` : ""}`;
  });
  if (excludedLogic(filters) === "AND" && parts.length > 1) return `senza ${parts.join(" e ")} insieme`;
  return `senza ${parts.join(" ne' ")}`;
}

// Parole che dicono che si parla del disegno sul capo.
const PRINT_WORDS = /\b(stamp[aei]|stampat[aeio]|disegn[oi]|disegnat[aeio]|immagin[ei]|grafic[aoh]e?|illustrazion[ei]|raffigurant[ei]|raffigurat[aeio]|print|printed|graphic)\b/;
// "per bambini", "da donna": chi indossa il capo, non cosa c'e' disegnato.
const WEARER = new Set(["per", "da"]);
const OR_WORDS = new Set(["o", "oppure", "or"]);
const AND_WORDS = new Set(["e", "ed", "and", "con"]);
// "senza cuori", "niente teschi", "ne' teschi": il soggetto che segue e' escluso dal prodotto.
const NEGATION_WORDS = new Set(["senza", "niente", "ne", "no", "non", "without", "nessun", "nessuna", "nessuno"]);
const TEXT_PHRASE = /\b(?:scritta|scritte|scritto|con scritto|con la scritta|frase)\s+["“']?([^"”',.;]{2,40})["”']?/;

// Con queste parole si parla di una grafica anche senza dire "stampa": "senza cuori" esclude.
const EXCLUDE_WORDS = /\b(senza|niente|without)\b/;

function printMatches(query: string, tree: PrintTree): { key: string; positions: number[] }[] {
  const words = normalize(query).split(" ").filter(Boolean);
  const joined = words.join(" ");
  const techniqueWord = words.some((w) => techniqueOf(w));
  const logoWord = words.some((w) => LOGO_WORDS.has(w));
  if (!PRINT_WORDS.test(joined) && !techniqueWord && !EXCLUDE_WORDS.test(joined) && !logoWord) return [];
  const found: { key: string; positions: number[] }[] = [];
  for (let start = 0; start < words.length;) {
    let matched = 0;
    for (let size = Math.min(tree.longest, words.length - start); size >= 1 && !matched; size -= 1) {
      const key = tree.index.get(subjectStem(words.slice(start, start + size).join(" ")));
      // Il logo dentro o fuori dalla stampa lo distingue solo Gemini: a parole vale come "con logo".
      if (key && key !== PRINT_LOGO && !WEARER.has(words[start - 1] ?? "")) {
        found.push({ key, positions: Array.from({ length: size }, (_, i) => start + i) });
        matched = size;
      }
    }
    start += matched || 1;
  }
  return found;
}

/**
 * Senza Gemini: i disegni scritti nella domanda, solo se si parla di una stampa o di un disegno.
 * Ogni soggetto dell'albero e' un disegno; tra due soggetti la "o" li collega con la "o",
 * altrimenti valgono con la "e" (anche sulla stessa stampa, che esce per prima). La posizione
 * detta dopo un soggetto ("davanti", "sulla schiena") vale per lui.
 */
const LOGO_WORDS = new Set(["logo", "loghi", "simbolo", "emblema"]);
const LOGO_LINKS = new Set(["con", "un", "una", "uno", "a", "forma", "di", "del", "della", "dello", "che", "raffigura",
  "raffigurante", "rappresenta", "rappresentante", "e", "il", "lo", "la", "l", "come", "brand", "marca", "marchio",
  "ha", "nel", "per", "sul"]);

/**
 * Il logo del marchio che raffigura il soggetto: "logo a forma di coccodrillo", "che ha come logo un animale",
 * "un coccodrillo come logo". Restituisce la posizione della parola "logo" che lo dice (-1 se non c'e').
 */
const LOGO_SHAPE = new Set(["un", "una", "uno", "forma", "raffigura", "raffigurante", "rappresenta", "rappresentante", "come"]);
function brandLogoWord(words: string[], start: number, end: number): number {
  for (let j = start - 1; j >= Math.max(0, start - 6); j -= 1) {
    // "logo con un cavallo", "logo a forma di cavallo": serve un articolo o "forma", "raffigura", "come"
    // ("felpa con logo con cappuccio" non e' un logo a forma di cappuccio).
    if (LOGO_WORDS.has(words[j])) return words.slice(j + 1, start).some((w) => LOGO_SHAPE.has(w)) ? j : -1;
    if (!LOGO_LINKS.has(words[j])) break;
  }
  for (let j = end + 1; j <= Math.min(words.length - 1, end + 3); j += 1) {
    if (LOGO_WORDS.has(words[j])) return j;
    if (!["come", "nel", "del", "il", "per"].includes(words[j])) break;
  }
  return -1;
}

/**
 * "un coccodrillo ma non il logo Lacoste", "un cavallo, non come logo", "che non sia il logo": dopo il soggetto
 * (prima del soggetto seguente) una negazione seguita da vicino dalla parola "logo".
 */
function notTheLogoSpan(words: string[], end: number, next: number): [number, number] | null {
  for (let j = end + 1; j < Math.min(next, end + 6); j += 1) {
    if (!NEGATION_WORDS.has(words[j])) continue;
    for (let k = j + 1; k <= Math.min(next - 1, j + 3); k += 1) if (LOGO_WORDS.has(words[k])) return [j, k];
  }
  return null;
}

function notTheLogo(words: string[], end: number, next: number): boolean {
  return notTheLogoSpan(words, end, next) !== null;
}

export function printDesignsFromQuery(query: string, tree: PrintTree): {
  designs: PrintDesign[]; logic: PrintLogic; excluded: PrintDesign[];
} {
  const words = normalize(query).split(" ").filter(Boolean);
  const all = printMatches(query, tree);
  // La parola "logo" che dice "il logo e' questo soggetto" non e' il logo DENTRO un disegno.
  const logoMarks = new Set(all.map((m) => (m.key === PRINT_LOGO ? -1 : brandLogoWord(words, m.positions[0],
    m.positions.at(-1) as number))).filter((j) => j >= 0));
  const matches = all.filter((m) => !(m.key === PRINT_LOGO && m.positions.some((p) => logoMarks.has(p))));
  const designs: PrintDesign[] = [];
  const excluded: PrintDesign[] = [];
  let or = false;
  let and = false;
  let negated = false;
  let technique: Technique | null = null;
  const notLogo = matches.some((m, i) => notTheLogo(words, m.positions.at(-1) as number, matches[i + 1]?.positions[0] ?? words.length));
  const anyPrintWord = PRINT_WORDS.test(words.join(" ")) || words.some((w) => techniqueOf(w)) || logoMarks.size > 0 || notLogo;
  matches.forEach((match, i) => {
    const start = match.positions[0];
    const end = match.positions.at(-1) as number;
    const previousEnd = matches[i - 1]?.positions.at(-1) ?? -1;
    const before = words.slice(previousEnd + 1, start);
    // "senza (stampe di) cuori": esclusione; "ne' teschi" o "e teschi" dopo un'esclusione resta
    // esclusione; un "con" dopo la negazione la chiude ("non nera con stampa di cavallo").
    const lastNegation = before.findLastIndex((w) => NEGATION_WORDS.has(w));
    const lastWith = before.lastIndexOf("con");
    if (lastNegation > lastWith) negated = true;
    else if (lastWith >= 0) negated = false;
    // La tecnica detta prima del soggetto ("stampa di un cuore") o subito dopo ("cuore ricamato");
    // un "senza" o un "con" ricominciano da capo ("con stampa di cavallo e senza cuori": cuori di
    // qualsiasi tecnica). Dopo una "e" vale quella di prima ("stampa di un cavallo e un teschio").
    const restart = Math.max(lastNegation, lastWith);
    const said = [...before.slice(restart + 1)].reverse().map(techniqueOf).find(Boolean) ?? techniqueOf(words[end + 1]);
    if (said) technique = said;
    else if (restart >= 0 || before.some((w) => PRINT_WORDS.test(w))) technique = null;
    const next = matches[i + 1]?.positions[0] ?? words.length;
    const between = words.slice(end + 1, next);
    if (negated) {
      if (!excluded.some((d) => d.subjects.includes(match.key))) {
        // "che non abbiano una persona come logo": via solo i prodotti con quel soggetto nel logo visibile.
        const asLogo = brandLogoWord(words, start, end) >= 0;
        excluded.push({ subjects: [match.key], words: [], text: null, place: null, without: [], technique,
          ...(asLogo ? { mark: "logo" as const } : {}) });
      }
      return;
    }
    // Senza "stampa", "disegno"... un soggetto chiesto non e' una grafica ("felpa con cappuccio").
    if (!anyPrintWord) return;
    let place: string | null = null;
    for (let j = 0; j < between.length && !place; j += 1) {
      place = placeOf(between[j]) ?? placeOf(between.slice(j, j + 2).join(" "));
    }
    if (matches[i + 1]) {
      if (between.some((w) => OR_WORDS.has(w))) or = true;
      else if (between.some((w) => AND_WORDS.has(w))) and = true;
    }
    // "una capra piccola", "una piccola capra", "capra gigante": la grandezza di quel soggetto.
    const size = subjectSizeOf(words[end + 1]) ?? subjectSizeOf(words[start - 1]);
    const mark = brandLogoWord(words, start, end) >= 0 ? "logo" : notTheLogo(words, end, next) ? "disegno" : null;
    if (!designs.some((d) => d.subjects.includes(match.key))) {
      designs.push({ subjects: [match.key], words: [], text: null, place, without: [], technique,
        ...(size ? { sizes: { [match.key]: size } } : {}), ...(mark ? { mark } : {}) });
    }
  });
  const text = printTextFromQuery(query);
  if (text) designs.push({ subjects: [], words: [], text, place: null, without: [] });
  return { designs: designs.slice(0, 4), logic: or && !and ? "OR" : "AND", excluded: excluded.slice(0, 4) };
}

/**
 * Senza Gemini: le parole della domanda che la stampa capisce (soggetti dell'albero, "stampa",
 * "disegno", la scritta chiesta, la posizione, la "e" e la "o"). Non vanno cercate nei titoli.
 */
export function printPositions(query: string, tree: PrintTree | null): Set<number> {
  const out = new Set<number>();
  if (!tree) return out;
  const words = normalize(query).split(" ").filter(Boolean);
  const matches = printMatches(query, tree);
  const text = printTextFromQuery(query);
  if (!matches.length && !text) return out;
  matches.forEach((m, i) => {
    m.positions.forEach((p) => out.add(p));
    // "ma non il logo Lacoste": la stampa lo capisce (solo disegno); la marca dopo "logo" non e' un filtro.
    const span = notTheLogoSpan(words, m.positions.at(-1) as number, matches[i + 1]?.positions[0] ?? words.length);
    if (span) {
      for (let p = span[0]; p <= span[1]; p += 1) out.add(p);
      if (words[span[1] + 1] && !OR_WORDS.has(words[span[1] + 1]) && !AND_WORDS.has(words[span[1] + 1])
        && !["con", "ma", "e", "per"].includes(words[span[1] + 1])) out.add(span[1] + 1);
    }
    // La grandezza detta accanto al soggetto ("capra piccola") la capisce la stampa.
    for (const p of [m.positions[0] - 1, (m.positions.at(-1) as number) + 1]) if (subjectSizeOf(words[p])) out.add(p);
  });
  const written = new Set(normalize(text ?? "").split(" ").filter(Boolean));
  words.forEach((word, index) => {
    if (PRINT_WORDS.test(word) || techniqueOf(word) || /^(scritt[aeio]|frase)$/.test(word) || written.has(word)
      || PLACE_WORDS[word]) {
      out.add(index);
    }
  });
  // "senza" e "ne'" subito prima di un soggetto (o di "stampe di" e simili) li capisce la stampa.
  matches.forEach((m) => {
    for (let i = m.positions[0] - 1; i >= 0 && i >= m.positions[0] - 4; i -= 1) {
      if (NEGATION_WORDS.has(words[i])) {
        out.add(i);
        break;
      }
      if (!PRINT_WORDS.test(words[i]) && !techniqueOf(words[i]) && !["di", "dei", "delle", "degli", "un", "una", "uno"].includes(words[i])) break;
    }
  });
  return out;
}

/** "con la scritta Brooklyn" -> "brooklyn" (senza Gemini). */
export function printTextFromQuery(query: string): string | null {
  const match = query.toLowerCase().match(TEXT_PHRASE);
  return match ? cleanText(match[1]) || null : null;
}

/** Soggetti -> nodi dell'albero; quelli che l'albero non ha restano parole (descrizione). */
function resolveDesigns(raw: PrintDesign[], tree: PrintTree): PrintDesign[] {
  return raw.map((design) => {
    const subjects: string[] = [];
    const words = [...design.words];
    const sizes: Record<string, SubjectSize> = {};
    for (const term of design.subjects) {
      const key = subjectNode(term, tree);
      if (key) {
        subjects.push(key);
        // La grandezza vale per il nodo (la misura c'e' solo per i soggetti dell'albero).
        if (design.sizes?.[term]) sizes[key] = design.sizes[term];
      } else if (normalize(term)) words.push(normalize(term));
    }
    const without = (design.without ?? []).map((term) => (term.startsWith("~") ? term
      : subjectNode(term, tree) ?? `~${normalize(term)}`));
    // Catalogo senza la tecnica delle grafiche (pipeline vecchia): qualsiasi tecnica.
    const technique = tree.techniques ? design.technique ?? null : null;
    const rest: PrintDesign = { ...design };
    delete rest.sizes;
    return { ...rest, subjects: [...new Set(subjects)], words: [...new Set(words)], without: [...new Set(without)], technique,
      ...(Object.keys(sizes).length ? { sizes } : {}) };
  }).filter((d) => d.subjects.length || d.words.length || d.text);
}

function withPrintsOne(query: string | null, filters: Filters, tree: PrintTree | null): Filters {
  const asked = parseDesigns(filters.print_designs);
  const askedExcluded = parseDesigns(filters.print_excluded);
  const fromQuery = tree && query && !asked.length && !askedExcluded.length ? printDesignsFromQuery(query, tree) : null;
  const raw = asked.length ? asked : fromQuery?.designs ?? [];
  const rawExcluded = askedExcluded.length ? askedExcluded : fromQuery?.excluded ?? [];
  const logic: PrintLogic = asked.length ? printLogic(filters) : fromQuery?.logic ?? "AND";
  const cleared = { ...filters, print_designs: null, print_logic: null, print_excluded: null, print_excluded_logic: null };
  const hadAny = filters.print_designs || filters.print_logic || filters.print_excluded || filters.print_excluded_logic;
  if (!raw.length && !rawExcluded.length) return hadAny ? cleared : filters;
  if (!tree) {
    // Il catalogo non ha ancora le stampe: i soggetti ordinano soltanto (come una
    // caratteristica che non si puo' verificare) e il messaggio lo dice. Le esclusioni non si
    // possono controllare.
    const terms = raw.flatMap((d) => [...d.subjects, ...d.words, ...(d.text ? [d.text] : [])]);
    return terms.length ? { ...cleared, other_features: joinList([...splitList(filters.other_features), ...terms]) } : cleared;
  }
  const designs = resolveDesigns(raw, tree);
  const excluded = resolveDesigns(rawExcluded, tree);
  if (!designs.length && !excluded.length) return cleared;
  // I soggetti e la scritta sono filtri sulla stampa: non si cercano anche nel testo del prodotto.
  const said = new Set([...raw, ...designs, ...rawExcluded, ...excluded].flatMap((d) => [...d.subjects, ...d.words, d.text ?? "",
    ...(d.without ?? []).map((w) => w.replace(/^~/, "")),
    ...d.subjects.flatMap((k) => tree.nodes.get(k)?.synonyms ?? [])])
    .flatMap((t) => normalize(t).split(" ")).filter(Boolean).map(subjectStem));
  const all = normalize(filters.search_keywords ?? "").split(" ").filter(Boolean);
  const keywords = all.filter((w) => !said.has(subjectStem(w)));
  const excludedLogicValue = askedExcluded.length ? excludedLogic(filters) : "OR";
  return {
    ...filters,
    print_designs: formatDesigns(designs),
    print_logic: designs.length > 1 ? logic : null,
    print_excluded: formatDesigns(excluded),
    print_excluded_logic: excluded.length > 1 && excludedLogicValue === "AND" ? "AND" : null,
    search_keywords: keywords.length === all.length ? filters.search_keywords : keywords.join(" ") || null,
  };
}

// Parole che, subito prima di un nome, dicono che e' un disegno: "con un puma", "disegno di un puma".
const DESIGN_CUE_WORDS = new Set(["con", "disegno", "disegni", "stampa", "stampe", "ricamo", "ricami", "immagine",
  "forma", "raffigurante", "raffiguranti", "grafica", "illustrazione", "toppa"]);
const ARTICLES = new Set(["un", "una", "uno", "dei", "delle", "degli", "di", "del", "della"]);
// Parole che, subito prima di un nome, dicono che e' chi lo produce: "logo Puma", "marca Puma", "della Puma".
const MAKER_WORDS = new Set(["logo", "loghi", "marca", "marchio", "brand", "della", "dalla", "firmato", "firmata"]);

/**
 * Marche che nella domanda sono un disegno ("felpa con un puma", "maglietta con disegno di un
 * giaguaro"): il nome viene dopo "con un", "disegno di", "stampa di", "raffigurante"... ed e' un
 * soggetto dell'albero. Restano marca "felpa Puma", "felpa della Puma", "felpa con il logo Puma".
 */
export function brandSubjectsInQuery(query: string, brands: string[], tree: PrintTree | null):
  { brand: string; key: string; positions: number[] }[] {
  if (!tree) return [];
  const words = normalize(query).split(" ").filter(Boolean);
  const out: { brand: string; key: string; positions: number[] }[] = [];
  for (const brand of brands) {
    const brandWords = normalize(brand).split(" ").filter(Boolean);
    const key = brandWords.length ? subjectNode(brandWords.join(" "), tree) : undefined;
    if (!key || key === PRINT_LOGO) continue;
    for (let i = 1; i + brandWords.length <= words.length; i += 1) {
      if (!brandWords.every((w, j) => words[i + j] === w)) continue;
      const before = words.slice(Math.max(0, i - 3), i);
      const last = before.at(-1) ?? "";
      if (MAKER_WORDS.has(last) || MAKER_WORDS.has(before.at(-2) ?? "")) continue;
      // "con un puma", "disegno di un puma", "raffigurante un puma", "a forma di puma".
      const cue = (ARTICLES.has(last) && before.some((w) => DESIGN_CUE_WORDS.has(w))) || last.startsWith("raffigurant");
      if (cue) {
        out.push({ brand, key, positions: brandWords.map((_, j) => i + j) });
      }
    }
  }
  return out;
}

/** "Felpa con un puma": la marca Puma letta per errore diventa il disegno di un puma. */
export function withBrandWordsAsDesigns(query: string, filters: Filters, tree: PrintTree | null, brands: string[]): Filters {
  if (filters.sub_queries?.length) return filters;
  const found = brandSubjectsInQuery(query, brands, tree);
  if (!found.length) return filters;
  const asDesign = new Set(found.map((f) => normalize(f.brand)));
  const kept = splitList(filters.brand).filter((b) => !asDesign.has(normalize(b)));
  const designs = parseDesigns(filters.print_designs);
  for (const { key } of found) {
    if (!designs.some((d) => d.subjects.includes(key))) {
      designs.push({ subjects: [key], words: [], text: null, place: null, without: [] });
    }
  }
  return {
    ...filters,
    brand: joinList(kept),
    print_designs: formatDesigns(designs),
    print_logic: designs.length > 1 ? filters.print_logic ?? "AND" : filters.print_logic,
  };
}

/**
 * Disegni pronti per la query: i soggetti dell'albero (anche detti con un sinonimo o al plurale)
 * filtrano su catalog_print_subjects; un soggetto che l'albero non ha filtra sulla descrizione
 * della stampa. Con piu' articoli vale per ciascuno il suo.
 */
export function withPrintFilters(query: string, filters: Filters, tree: PrintTree | null): Filters {
  if (filters.sub_queries?.length) {
    return withLogoWordsFixed({ ...withPrintsOne(null, filters, tree),
      sub_queries: filters.sub_queries.map((sub) => withLogoWordsFixed(withPrintsOne(null, sub, tree))) });
  }
  return withLogoWordsFixed(withPrintsOne(query, filters, tree));
}

/**
 * "Ma non il logo Lacoste", "un cavallo, non come logo": la parola "logo" qui dice quale logo non si vuole,
 * non "senza nessun logo" ne' "con logo". Via "con logo" dalle caratteristiche volute e indesiderate (le
 * grandezze del logo, se dette, restano).
 */
function withLogoWordsFixed(filters: Filters): Filters {
  const notLogo = Boolean(filters.excluded_logo_brand) || parseDesigns(filters.print_designs).some((d) => d.mark === "disegno")
    || parseDesigns(filters.print_excluded).some((d) => d.mark === "logo");
  if (!notLogo) return filters;
  const drop = (value: string | null | undefined) => {
    const kept = (value ?? "").split(",").map((v) => v.trim()).filter((v) => v && normalize(v) !== "con logo");
    return kept.length ? kept.join(", ") : null;
  };
  return { ...filters, required_features: drop(filters.required_features), excluded_features: drop(filters.excluded_features) };
}

/**
 * Ordine tra i prodotti che hanno gia' passato i filtri, dalle stampe di ognuno (nodi di ogni
 * stampa). Con la "e": prima chi ha tutti i disegni sulla STESSA stampa. Con la "o": prima chi
 * ne ha di piu'.
 */
export function printDesignRanking(
  prints: { id: number; subjects: string[] }[], filters: Filters,
): Map<number, number> {
  const designs = parseDesigns(filters.print_designs);
  const out = new Map<number, number>();
  if (designs.length < 2) return out;
  const byProduct = new Map<number, Set<string>[]>();
  for (const row of prints) {
    byProduct.set(Number(row.id), [...(byProduct.get(Number(row.id)) ?? []), new Set(row.subjects ?? [])]);
  }
  const has = (set: Set<string>, design: PrintDesign) => design.subjects.length > 0 && design.subjects.every((s) => set.has(s));
  for (const [id, sets] of byProduct) {
    if (printLogic(filters) === "OR") {
      const count = designs.filter((d) => sets.some((set) => has(set, d))).length;
      if (count) out.set(id, count);
    } else if (sets.some((set) => designs.every((d) => d.subjects.length === 0 || has(set, d)))) {
      out.set(id, 1);
    }
  }
  return out;
}

/** Fasce di grandezza di un disegno, come per i loghi: grande da un terzo del capo, standard dal 15%. */
export function sizeBand(size: number | null | undefined): number {
  if (size == null || !Number.isFinite(Number(size)) || Number(size) <= 0) return 0;
  return Number(size) >= 1 / 3 ? 3 : Number(size) >= 0.15 ? 2 : 1;
}

/**
 * Grandezza del disegno chiesto in ogni prodotto: la piu' grande tra le sue grafiche che hanno tutti i
 * soggetti di un disegno chiesto (anche un logo che raffigura il soggetto, come il coccodrillo Lacoste).
 * Chi cerca "felpa con un coccodrillo" vede prima i coccodrilli grandi, poi quelli piccoli.
 */
export function designSizes(
  prints: { id: number; subjects: string[]; size?: number | null; subject_sizes?: (number | null)[] | null }[],
  filters: Filters,
): Map<number, number> {
  const designs = parseDesigns(filters.print_designs).filter((d) => d.subjects.length);
  const out = new Map<number, number>();
  if (!designs.length) return out;
  for (const row of prints) {
    const subjects = new Set(row.subjects ?? []);
    const matching = designs.filter((d) => d.subjects.every((s) => subjects.has(s)));
    if (!matching.length) continue;
    // La grandezza del soggetto chiesto (la capra, non tutto il paesaggio); senza misura quella della grafica.
    const subjectSize = (key: string) => {
      const value = row.subject_sizes?.[(row.subjects ?? []).indexOf(key)];
      return value == null ? null : Number(value);
    };
    const measured = matching.flatMap((d) => d.subjects.map(subjectSize)).filter((v): v is number => v != null);
    const size = measured.length ? Math.max(...measured) : row.size == null ? 0 : Number(row.size);
    const id = Number(row.id);
    if (!out.has(id) || size > (out.get(id) ?? 0)) out.set(id, size);
  }
  return out;
}

/**
 * Dentro ogni livello di sicurezza (gia' in ordine), prima i disegni grandi, poi standard, poi piccoli, poi
 * quelli senza misura. L'ordine dentro ogni fascia resta (colori, stile, vettori).
 */
export function largestDesignFirst<T extends { row: { id: number | string } }>(
  items: T[], levels: Map<number, number>, sizes: Map<number, number>,
): T[] {
  if (!sizes.size) return items;
  const level = (item: T) => levels.get(Number(item.row.id)) ?? 2;
  const band = (item: T) => sizeBand(sizes.get(Number(item.row.id)));
  return items.map((item, index) => ({ item, index }))
    .sort((a, b) => level(b.item) - level(a.item) || band(b.item) - band(a.item) || a.index - b.index)
    .map(({ item }) => item);
}

/**
 * Quanto la descrizione di ogni stampa somiglia alla domanda (parole in comune): ordina le
 * stampe che hanno gia' passato i filtri ("al tramonto", "cartone", "che calcia").
 */
export function printWordMatches(texts: Map<number, string>, query: string): Map<number, number> {
  const IGNORE = new Set(["stampa", "stampe", "disegno", "immagine", "grafica", "felpa", "felpe", "maglietta",
    "magliette", "con", "una", "uno", "che", "del", "della", "di", "il", "la", "le", "un", "per", "sulla", "sul"]);
  const wanted = [...new Set(normalize(query).split(" ").filter((w) => w.length > 2 && !IGNORE.has(w)).map(subjectStem))];
  const out = new Map<number, number>();
  if (!wanted.length) return out;
  for (const [id, text] of texts) {
    const have = new Set(normalize(text).split(" ").map(subjectStem));
    const hits = wanted.filter((w) => have.has(w)).length;
    if (hits) out.set(id, hits);
  }
  return out;
}
