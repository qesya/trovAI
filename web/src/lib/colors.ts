// Colori del catalogo e loro parole, dall'albero dei colori (tabella color_vocabulary della
// pipeline, color_vocabulary.py): colore base -> sfumatura (nome, tonalita', sinonimi). Modulo
// puro: niente database. Il sito passa l'albero letto dal database a applyColorTree; senza
// database vale quello di riserva (color-vocabulary.data.ts, generato dalla pipeline).

import { DEFAULT_COLOR_TREE } from "./color-vocabulary.data.ts";
import { isNegated, MIN_TYPO_LENGTH, withinOneLetter } from "./keywords.ts";

export type ColorShade = "chiaro" | "medio" | "scuro";
export type ColorTone = ColorShade;

/** Riga dell'albero dei colori (tabella color_vocabulary). */
export interface ColorTreeRow {
  key: string;
  /** Colore base sopra la sfumatura; null per un colore base. */
  parent: string | null;
  /** Tonalita' implicita della sfumatura (navy: scuro). */
  shade: string | null;
  terms: string[];
  /** Parole che da sole possono non essere un colore ("militare", "crema"): nella domanda
   * valgono solo se anche Gemini le ha capite come colore. */
  ambiguous_terms: string[];
  /** Solo colori base: toni che ha sempre (nero: scuro) o che puo' avere (grigio: tutti e tre). */
  tones_sure: string[];
  tones_possible: string[];
  position?: number;
}

// Tabelle ricavate dall'albero. applyColorTree le rifa' sugli stessi oggetti: chi li usa vede
// sempre l'albero in uso.
export const CATALOG_COLORS: string[] = [];
// Parole che Gemini o l'utente possono usare per un colore del catalogo.
const SYNONYMS: Record<string, string> = {};
// Parole riconosciute da sole nella domanda: quelle non ambigue (i nomi di moda come
// "militare" o "crema" restano a Gemini).
const QUERY_WORDS: Record<string, string> = {};
// Sfumature: navy e' un blu scuro, azzurro un blu chiaro. Il colore base fa da filtro, la
// sfumatura ordina soltanto; "bordeaux" del negozio e "borgogna" dell'utente sono la stessa.
const SHADE_FAMILIES: [name: string, color: string, shade: ColorShade, words: string[]][] = [];
const SHADE_NAMES: Record<string, { name: string; color: string; shade: ColorShade }> = {};
/**
 * Colori del catalogo per "chiari" e "scuri": quelli sempre chiari o sempre scuri sono
 * "sicuri", quelli che possono essere entrambi (grigio chiaro o antracite...) "possibili" e
 * vengono mostrati dopo. Tonalita' media: nessun colore lo e' sempre; decide soprattutto la
 * sfumatura della foto.
 */
export const COLOR_TONES: Record<ColorTone, { sure: string[]; possible: string[] }> = {
  chiaro: { sure: [], possible: [] }, medio: { sure: [], possible: [] }, scuro: { sure: [], possible: [] },
};

const isShade = (value: string | null): value is ColorShade => value === "chiaro" || value === "medio" || value === "scuro";

/** Usa l'albero dei colori (letto dal database). Un albero senza colori base non cambia niente. */
export function applyColorTree(tree: readonly ColorTreeRow[]): void {
  const bases = tree.filter((row) => !row.parent && row.terms.length);
  if (!bases.length) return;
  const baseKeys = new Set(bases.map((row) => row.key));
  const shades = tree.filter((row) => row.parent && baseKeys.has(row.parent) && isShade(row.shade) && row.terms.length);
  const clear = (record: Record<string, unknown>) => { for (const key of Object.keys(record)) delete record[key]; };
  CATALOG_COLORS.splice(0, CATALOG_COLORS.length, ...bases.map((row) => row.key));
  clear(SYNONYMS);
  clear(QUERY_WORDS);
  clear(SHADE_NAMES);
  SHADE_FAMILIES.splice(0, SHADE_FAMILIES.length);
  for (const group of Object.values(COLOR_TONES)) { group.sure.splice(0); group.possible.splice(0); }
  for (const row of [...bases, ...shades]) {
    const color = row.parent ?? row.key;
    const ambiguous = new Set(row.ambiguous_terms);
    for (const term of row.terms) {
      if (term.includes(" ")) continue;
      if (term !== color) SYNONYMS[term] ??= color;
      // Le forme del nome base ("nera", "multicolor") le riconosce gia' il confronto per radice.
      if (!ambiguous.has(term) && !(row.parent === null && stemOf(term) === stemOf(color))) QUERY_WORDS[term] ??= color;
    }
  }
  for (const row of shades) {
    const words = row.terms.filter((term) => !term.includes(" "));
    const shade = row.shade as ColorShade;
    SHADE_FAMILIES.push([row.key, row.parent!, shade, words]);
    for (const word of words) SHADE_NAMES[word] ??= { name: row.key, color: row.parent!, shade };
  }
  for (const row of bases) {
    for (const tone of row.tones_sure) if (isShade(tone)) COLOR_TONES[tone].sure.push(row.key);
    for (const tone of row.tones_possible) if (isShade(tone)) COLOR_TONES[tone].possible.push(row.key);
  }
}

applyColorTree(DEFAULT_COLOR_TREE);

function stemOf(value: string): string {
  // "bianche" -> "bianc" come "bianco": nei plurali in -che/-ghe la h non conta.
  return value.length > 3 ? value.replace(/[aeiou]+$/, "").replace(/([cg])h$/, "$1") : value;
}

/** Riporta "nera", "neri", "black"... al colore del catalogo; null se sconosciuto. */
export function canonicalColor(value: string | null | undefined): string | null {
  const word = (value ?? "").trim().toLowerCase();
  if (!word) return null;
  if (SYNONYMS[word]) return SYNONYMS[word];
  const stem = stemOf(word);
  return CATALOG_COLORS.find((color) => color === word || stemOf(color) === stem) ?? null;
}

/** Le sfumature dell'albero in uso (per le istruzioni e lo schema di Gemini): copia di sola lettura. */
export function shadeFamilies(): { name: string; color: string; shade: ColorShade; words: string[] }[] {
  return SHADE_FAMILIES.map(([name, color, shade, words]) => ({ name, color, shade, words: [...words] }));
}

/** Le sfumature che Gemini puo' scegliere: solo quelle dei colori base presenti nel catalogo. */
export function shadeNamesFor(catalogColors: string[]): string[] {
  return SHADE_FAMILIES.filter(([, color]) => !catalogColors.length || catalogColors.includes(color)).map(([name]) => name);
}

/** Tutte le parole di una famiglia di sfumature ("bordeaux" -> bordeaux, borgogna, burgundy, maroon). */
export function shadeFamilyWords(name: string): string[] {
  const family = SHADE_FAMILIES.find(([n]) => n === name);
  return family ? [...new Set([family[0], ...family[3]])] : [name];
}

const SHADE_WORDS: Record<string, ColorShade> = {
  chiaro: "chiaro", chiara: "chiaro", chiari: "chiaro", chiare: "chiaro",
  scuro: "scuro", scura: "scuro", scuri: "scuro", scure: "scuro",
  medio: "medio", media: "medio", medi: "medio", medie: "medio",
};

export interface ShadeRequest {
  /** Come l'ha scritto l'utente: "bordeaux", "blu scuro". */
  label: string;
  /** Famiglia della sfumatura ("bordeaux" anche per "borgogna"); null per "blu scuro". */
  name: string | null;
  color: string;
  shade: ColorShade;
  /**
   * Nome che da solo puo' non indicare un colore ("giacca militare" e' uno stile,
   * "crema" un prodotto): vale solo se anche Gemini ha capito quel colore.
   */
  ambiguous: boolean;
}

/**
 * Sfumatura richiesta: un nome di moda ("navy", "bordeaux scuro") o un colore con
 * chiaro/medio/scuro accanto ("rosa chiaro"). Null se la domanda non ne indica una.
 */
export function shadeInQuery(query: string): ShadeRequest | null {
  const words = query.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "").split(/[^a-z]+/).filter(Boolean);
  for (let i = 0; i < words.length; i++) {
    if (isNegated(words, i)) continue;
    const next = SHADE_WORDS[words[i + 1]];
    const named = SHADE_NAMES[words[i]];
    if (named) {
      return {
        label: next ? `${words[i]} ${words[i + 1]}` : words[i], name: named.name, color: named.color,
        shade: next ?? named.shade,
        ambiguous: !QUERY_WORDS[words[i]],
      };
    }
    const color = QUERY_WORDS[words[i]] ?? canonicalColor(words[i]);
    if (color && next && color !== "multicolore") {
      return { label: `${words[i]} ${words[i + 1]}`, name: null, color, shade: next, ambiguous: false };
    }
  }
  return null;
}

/** "rosso" -> "rossi", "bianco" -> "bianchi", "blu" -> "blu": per i messaggi all'utente. */
export function colorPlural(color: string): string {
  if (["beige", "blu", "rosa", "viola"].includes(color)) return color;
  if (/[cg]o$/.test(color)) return color.slice(0, -1) + "hi";
  if (/io$/.test(color)) return color.slice(0, -1);
  if (/[oe]$/.test(color)) return color.slice(0, -1) + "i";
  return color;
}



/**
 * Colori scritti esplicitamente nella domanda, come rete di sicurezza quando
 * l'estrazione dei filtri li dimentica: "ciabatte marroni" -> colore marrone;
 * "felpa non nera" -> colore escluso nero; "bianca e nera" -> entrambi (E).
 */
// Per i colori serve una parola piu' lunga: con 5 lettere "banco", "gallo" e "rosee"
// sembrerebbero bianco, giallo e rosso. Gli errori sulle parole corte li capisce Gemini.
const MIN_COLOR_TYPO_LENGTH = MIN_TYPO_LENGTH + 1;

/** Forme dei soli nomi base (nero, nera, neri...), senza i sinonimi di moda ambigui. */
function baseColorForms(color: string): string[] {
  const forms = new Set([color]);
  if (/[^aeiou]o$/.test(color)) for (const end of ["a", "i", "e"]) forms.add(color.slice(0, -1) + end);
  if (/[^aeiou]e$/.test(color)) forms.add(color.slice(0, -1) + "i");
  return [...forms];
}

/**
 * Colore scritto con una lettera sbagliata ("marone", "bianci", "verdee"). Solo parole
 * lunghe abbastanza e solo se la correzione porta a un unico colore. I sinonimi di moda
 * ("panna", "sabbia") non valgono: da soli sono ambigui e restano a Gemini.
 */
export function typoColor(word: string): string | null {
  if (word.length < MIN_COLOR_TYPO_LENGTH) return null;
  const found = new Set<string>();
  for (const color of CATALOG_COLORS) {
    if (color !== "multicolore" && baseColorForms(color).some((form) => withinOneLetter(word, form))) found.add(color);
  }
  for (const [name, color] of Object.entries(QUERY_WORDS)) {
    if (name.length >= MIN_COLOR_TYPO_LENGTH && withinOneLetter(word, name)) found.add(color);
  }
  return found.size === 1 ? [...found][0] : null;
}

function queryColor(word: string): string | null {
  return QUERY_WORDS[word] ?? CATALOG_COLORS.find((c) => c === word || stemOf(c) === stemOf(word)) ?? typoColor(word);
}

export function colorsInQuery(query: string): { colors: string[]; excluded: string[]; logic: "AND" | "OR" } {
  const words = query.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "").split(/[^a-z]+/).filter(Boolean);
  const colors: string[] = [];
  const excluded: string[] = [];
  let logic: "AND" | "OR" = "AND";
  words.forEach((word, index) => {
    const color = queryColor(word);
    if (!color) return;
    const negated = isNegated(words, index);
    const target = negated ? excluded : colors;
    if (!target.includes(color)) target.push(color);
    if (!negated && colors.length > 1 && words[index - 1] === "o") logic = "OR";
  });
  return { colors, excluded, logic };
}

const AND_WORDS = new Set(["e", "ed"]);
const OR_WORDS = new Set(["o", "oppure", "od"]);

/**
 * Colori uniti da una congiunzione, uno accanto all'altro ("bianche e nere", "bianca, grigia
 * e nera", "rosse o nere"): "e" = tutti nello stesso articolo (AND), "o" = basta uno (OR).
 * Solo se nella domanda c'e' un unico gruppo cosi': colori lontani ("maglietta bianca e
 * pantaloni blu") sono di articoli diversi e non contano.
 */
export function colorConjunction(query: string): { colors: string[]; logic: "AND" | "OR" } | null {
  const words = query.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "").split(/[^a-z]+/).filter(Boolean);
  const groups: { colors: string[]; logic: "AND" | "OR" | null }[] = [];
  let current: { colors: string[]; logic: "AND" | "OR" | null } | null = null;
  let lastColor = -10;
  words.forEach((word, index) => {
    const color = queryColor(word);
    if (!color || isNegated(words, index)) return;
    const between = words.slice(lastColor + 1, index);
    const joined = current && between.length <= 1 && between.every((w) => AND_WORDS.has(w) || OR_WORDS.has(w));
    if (joined && current) {
      if (between.length) current.logic = AND_WORDS.has(between[0]) ? "AND" : "OR";
      if (!current.colors.includes(color)) current.colors.push(color);
    } else {
      current = { colors: [color], logic: null };
      groups.push(current);
    }
    lastColor = index;
  });
  const joinedGroups = groups.filter((g) => g.colors.length > 1 && g.logic);
  return joinedGroups.length === 1 ? { colors: joinedGroups[0].colors, logic: joinedGroups[0].logic! } : null;
}

/**
 * Forme scritte di un colore del catalogo, con plurali e femminili ("nero, nera, neri,
 * nere") e i sinonimi ("navy" per blu). Servono a trovarlo citato in un titolo o in
 * una descrizione ("passante in tessuto nero").
 */
export function colorWordForms(color: string): string[] {
  const canonical = canonicalColor(color);
  if (!canonical || canonical === "multicolore") return [];
  const words = [canonical, ...Object.keys(SYNONYMS).filter((word) => SYNONYMS[word] === canonical)];
  const forms = new Set<string>();
  for (const word of words) {
    forms.add(word);
    if (/[^aeiou]o$/.test(word)) for (const end of ["a", "i", "e"]) forms.add(word.slice(0, -1) + end);
    if (/[^aeiou]e$/.test(word)) forms.add(word.slice(0, -1) + "i");
    if (/(c|g)o$/.test(word)) for (const end of ["hi", "he"]) forms.add(word.slice(0, -1) + end);
  }
  return [...forms];
}

/** Tutti i colori (sicuri e possibili) di un tono. */
export function toneColors(tone: string | null | undefined): string[] {
  const group = COLOR_TONES[tone as ColorTone];
  return group ? [...group.sure, ...group.possible] : [];
}

/** La domanda nomina un colore preciso, anche con un nome di moda ("bordeaux", "navy")? */
export function namesAColor(query: string): boolean {
  const words = query.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "").split(/[^a-z]+/).filter(Boolean);
  return words.some((word) => QUERY_WORDS[word] || canonicalColor(word) || typoColor(word));
}

// Parole che dopo "colore" non sono il nome di un colore ("colore che non sia scuro").
const NOT_COLOR_NAMES = new Set(["che", "non", "di", "del", "della", "dei", "delle", "a", "al", "in", "e", "o", "ne",
  "pieno", "unico", "unita", "acceso", "accesa", "spento", "spenta", "neutro", "neutri", "vivace", "vivaci", "pastello"]);

/** Parola che da sola non nomina un colore: un tono ("scuri") o "colore", "tinta"... */
export function isToneWord(word: string): boolean {
  return Boolean(SHADE_WORDS[word]) || TONE_NOUNS.has(word) || NOT_COLOR_NAMES.has(word) || word === "color";
}

/**
 * L'utente dice che una parola e' un colore anche se il sito non la conosce: "color salvia",
 * "colore tortora", "tinta ottanio". Il colore base lo sceglie Gemini dall'albero.
 */
export function namesUnknownColor(query: string): boolean {
  const words = query.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "").split(/[^a-z]+/).filter(Boolean);
  return words.some((word, i) => {
    const next = words[i + 1];
    return ["color", "colore", "tinta"].includes(word) && Boolean(next) && next.length >= 3 && !isNegated(words, i)
      && !SHADE_WORDS[next] && !TONE_NOUNS.has(next) && !NOT_COLOR_NAMES.has(next);
  });
}

// Parole accanto alle quali "medio/media" indica un tono e non, per esempio, una taglia.
const TONE_NOUNS = new Set(["tonalita", "tono", "toni", "colore", "colori", "tinta", "tinte", "sfumatura", "sfumature",
  "colorazione", "colorazioni"]);

/** Toni nominati nella domanda, con l'indicazione se sono negati ("non chiari"). */
function toneMentions(query: string): { tone: ColorTone; negated: boolean }[] {
  const words = query.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "").split(/[^a-z]+/).filter(Boolean);
  const mentions: { tone: ColorTone; negated: boolean }[] = [];
  words.forEach((word, i) => {
    let tone: ColorTone | null = /^chiar[oaie]$/.test(word) ? "chiaro" : /^scur[oaie]$/.test(word) ? "scuro" : null;
    if (!tone && /^med(?:io|ia|i|ie)$/.test(word) && [words[i - 2], words[i - 1], words[i + 1]].some((w) => TONE_NOUNS.has(w))) {
      tone = "medio";
    }
    if (tone) mentions.push({ tone, negated: isNegated(words, i) });
  });
  return mentions;
}

/**
 * Tono richiesto: "colori chiari", "una felpa scura", "tonalita' media". "Ne' chiari ne'
 * scuri" (entrambi esclusi) vuol dire tonalita' media.
 */
export function toneInQuery(query: string): ColorTone | null {
  const mentions = toneMentions(query);
  const wanted = mentions.find((m) => !m.negated);
  if (wanted) return wanted.tone;
  const excluded = new Set(mentions.filter((m) => m.negated).map((m) => m.tone));
  return excluded.has("chiaro") && excluded.has("scuro") ? "medio" : null;
}

/** "Pantaloni che non hanno colori chiari" -> tono escluso "chiaro" (uno solo). */
export function excludedToneInQuery(query: string): ColorTone | null {
  const excluded = [...new Set(toneMentions(query).filter((m) => m.negated).map((m) => m.tone))];
  return excluded.length === 1 ? excluded[0] : null;
}

export type ColorMatch = "exact" | "visible" | "probable" | "disputed" | "uncertain" | null;

/**
 * Quanto un prodotto corrisponde a un colore richiesto:
 * - "exact": e' tra i colori di ricerca (feed, oppure foto quando corregge il feed);
 * - "visible": compare tra i colori visibili nella foto (utile con piu' colori);
 * - "probable": il prodotto non ha un colore confermato e il colore principale
 *   della foto e' quello richiesto (es. una sola lettura sicura della foto);
 * - "disputed": colore indicato dal negozio ma contraddetto (dalla sua foto o da altri
 *   negozi per lo stesso articolo): esce, ma in fondo;
 * - "uncertain": il prodotto non ha un colore e le letture sicure della foto non
 *   concordano ("grigio o nero"): esce, ma in fondo.
 */
export function colorMatch(
  requested: string,
  searchColors: readonly string[] | null | undefined,
  visibleColors: readonly string[] | null | undefined,
  uncertainColors: readonly string[] | null | undefined = [],
  disputedColors: readonly string[] | null | undefined = [],
): ColorMatch {
  const color = canonicalColor(requested);
  if (!color) return null;
  const main = searchColors ?? [];
  if (main.includes(color)) return (disputedColors ?? []).includes(color) ? "disputed" : "exact";
  const uncertain = uncertainColors ?? [];
  if (!main.length && uncertain.length > 1) return uncertain.includes(color) ? "uncertain" : null;
  const visible = visibleColors ?? [];
  if (!main.length && visible[0] === color) return "probable";
  if (visible.includes(color)) return "visible";
  return null;
}

// Parole che dicono dove sta un colore.
// - "Secondario", detto in generale: "con colore secondario il nero", "nero come colore
//   secondario", "con dettagli neri", "con inserti rossi" -> filtro sui colori secondari.
// - Colore di una PARTE precisa: "felpa con il cappuccio nero", "scarpe con suola bianca",
//   "felpa con maniche nere". Le schede non dicono di che colore e' il cappuccio: niente
//   filtro sul colore, ordinano i vettori. L'aggettivo concorda con la parte: "felpa con
//   cappuccio nera" e' invece una felpa nera con il cappuccio.
// - "Principale": "prevalentemente nera", "soprattutto blu", "in gran parte bianca".
const GENERIC_DETAILS = /^(dettagl\w*|inser\w*|finitur\w*|rifinitur\w*|profil\w*|particolar\w*)$/;
const SECONDARY_WORDS = /^secondari\w*$/;
const PRINCIPAL_WORDS = /^(prevalent\w*|principal\w*|predominant\w*|dominant\w*|soprattutto)$/;

type Gender = "m" | "f" | null;
type Number_ = "s" | "p" | null;
interface Agreement { g: Gender; n: Number_ }

// Parti di un capo, con genere e numero (per capire a chi si riferisce il colore).
const PARTS: Record<string, Agreement> = Object.fromEntries(
  ["cappuccio m s", "cappucci m p", "colletto m s", "colletti m p", "collo m s", "logo m s", "loghi m p",
    "bordo m s", "bordi m p", "laccio m s", "lacci m p", "polsino m s", "polsini m p", "bottone m s",
    "bottoni m p", "tacco m s", "tacchi m p", "cinturino m s", "interno m s", "manica f s", "maniche f p",
    "suola f s", "suole f p", "tasca f s", "tasche f p", "zip f s", "cerniera f s", "cerniere f p",
    "scritta f s", "scritte f p", "stampa f s", "stampe f p", "fodera f s", "fibbia f s", "fibbie f p",
    "punta f s", "cucitura f s", "cuciture f p", "stringhe f p", "spalline f p", "tomaia f s",
    "linguetta f s", "imbottitura f s", "righe f p", "riga f s"].map((entry) => {
    const [word, g, n] = entry.split(" ");
    return [word, { g: g as Gender, n: n as Number_ }];
  }),
);
const INVARIABLE = /^(blu|rosa|viola|beige|fucsia|lilla|navy|bordeaux|oro|argento|panna|crema|avorio|cammello|sabbia|cuoio|antracite|petrolio|menta|perla|senape)$/;
const TWO_FORMS = /^(verd|marron|arancion|celest)[ei]$/;
const ARTICLES = /^(un|una|uno|dei|degli|delle|il|lo|la|i|gli|le|l|cerco|voglio|vorrei|mi|serve|servono|trovami|mostrami|dammi|cercami|qualche|delle|del|della|nuov[aoie])$/;

function adjective(word: string): Agreement {
  if (INVARIABLE.test(word)) return { g: null, n: null };
  if (TWO_FORMS.test(word)) return { g: null, n: word.endsWith("i") ? "p" : "s" };
  const last = word.at(-1);
  if (last === "o") return { g: "m", n: "s" };
  if (last === "a") return { g: "f", n: "s" };
  if (last === "i") return { g: "m", n: "p" };
  if (last === "e") return { g: "f", n: "p" };
  return { g: null, n: null };
}

function noun(word: string | undefined): Agreement | null {
  if (!word || word.length < 3) return null;
  const last = word.at(-1);
  if (last === "a") return { g: "f", n: "s" };
  if (last === "o") return { g: "m", n: "s" };
  if (last === "e") return { g: "f", n: "p" };
  if (last === "i") return { g: "m", n: "p" };
  return null;
}

const agree = (a: Agreement, b: Agreement) =>
  (!a.g || !b.g || a.g === b.g) && (!a.n || !b.n || a.n === b.n);

export interface ColorRoles {
  /** Colori da cercare tra i secondari. */
  secondary: string[];
  /** L'utente vuole il colore prevalente. */
  principal: boolean;
  /** Colori di una parte precisa ("cappuccio nero"): ordinano i vettori, nessun filtro. */
  parts: string[];
  /** Colori citati SOLO per una parte: escono dal filtro sul colore del prodotto. */
  partOnly: string[];
  /** Colori dopo una parte ma riferibili anche al capo ("giacca con zip nera"): decide Gemini. */
  ambiguous: string[];
}

/**
 * Dove l'utente vuole i colori. Le negazioni non contano qui (le gestisce colorsInQuery).
 */
export function colorRolesInQuery(query: string): ColorRoles {
  const words = query.toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "").split(/[^a-z]+/).filter(Boolean);
  const secondary: string[] = [];
  const parts: string[] = [];
  const partColors = new Set<string>();
  const productColors = new Set<string>();
  const ambiguous = new Set<string>();
  const text = words.join(" ");
  const principal = words.some((w) => PRINCIPAL_WORDS.test(w)) || /\b(in gran parte|per lo piu|quasi tutt[aoie])\b/.test(text);
  const item = noun(words.find((w) => !ARTICLES.test(w)));
  words.forEach((word, index) => {
    const color = queryColor(word);
    if (!color || isNegated(words, index)) return;
    const before = words.slice(Math.max(0, index - 3), index);
    const after = words.slice(index + 1, index + 5);
    // Secondario detto in generale.
    if (before.some((w) => GENERIC_DETAILS.test(w) || SECONDARY_WORDS.test(w))
        || after.some((w) => SECONDARY_WORDS.test(w) || /^(minor|minore|poco|poca)$/.test(w))) {
      if (!secondary.includes(color)) secondary.push(color);
      return;
    }
    // Colore di una parte: "cappuccio nero", "cappuccio di colore nero", "cappuccio color nero".
    const linked = /^(colore|color|tinta)$/.test(words[index - 1] ?? "");
    const partWord = linked
      ? (PARTS[words[index - 2]] ? words[index - 2] : words[index - 2] === "di" && PARTS[words[index - 3]] ? words[index - 3] : null)
      : PARTS[words[index - 1]] ? words[index - 1] : null;
    if (partWord) {
      const form = adjective(word);
      const forPart = linked || agree(form, PARTS[partWord]);
      const forItem = !linked && item !== null && agree(form, item);
      if (forPart && !forItem) {
        parts.push(`${partWord} ${word}`); // come l'ha scritto l'utente: "suola bianca"
        partColors.add(color);
        return;
      }
      if (forPart && forItem) {
        ambiguous.add(color);
        return;
      }
    }
    productColors.add(color);
  });
  // "Il blu e il nero come colori secondari": il plurale vale per tutti i colori uniti
  // con "e"/"o" subito prima.
  const LINKS = /^(e|ed|o|il|lo|la|i|gli|le|l|come|colori|colore|sia)$/;
  words.forEach((word, index) => {
    if (!/^secondar[ie]$/.test(word)) return;
    for (let i = index - 1; i >= 0; i--) {
      const color = queryColor(words[i]);
      if (color) {
        if (!isNegated(words, i) && !secondary.includes(color)) secondary.push(color);
      } else if (!LINKS.test(words[i])) break;
    }
  });
  const partOnly = [...partColors].filter((c) => !productColors.has(c) && !secondary.includes(c));
  return { secondary, principal, parts: [...new Set(parts)], partOnly,
    ambiguous: [...ambiguous].filter((c) => !productColors.has(c)) };
}
