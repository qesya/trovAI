// Parole utili di una ricerca libera, uguali per i filtri SQL e per l'ordinamento.
// Modulo puro: niente database.

/** Testo minuscolo, senza accenti e senza punteggiatura. */
export function normalize(value: unknown): string {
  if (value == null) return "";
  return String(value)
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

// Parole che non descrivono il prodotto. Quelle corte vanno tolte anche perche'
// nel SQL si cercano come pezzi di parola: "con" sta in "contrasto", "che" in
// "tasche", "gli" in "dettagli", "per" in "superiore".
const STOPWORDS = new Set([
  "a", "ad", "al", "all", "alla", "alle", "allo", "agli", "ai", "con", "col", "da", "dal", "dalla", "dalle",
  "dei", "del", "della", "delle", "dello", "degli", "di", "e", "ed", "gli", "i", "il", "in", "la", "le", "lo",
  "nel", "nella", "nelle", "o", "per", "su", "sul", "sulla", "tra", "fra", "un", "una", "uno", "che", "mi",
  "mio", "mia", "miei", "mie", "cerco", "cerca", "vorrei", "voglio", "qualcosa", "tipo", "sono", "come",
  "piu", "molto", "anche",
]);
// "ne" e' "ne'" senza accento: "ne' chiari ne' scuri". "nn" e' l'abbreviazione di "non".
export const NEGATIONS = new Set([
  "non", "nn", "senza", "tranne", "eccetto", "niente", "nessun", "nessuna", "nessuno", "ne", "evita", "evitare",
  "evitando", "escludi", "escludendo", "esclusi", "escluse",
]);
// Parole che possono stare tra la negazione e il colore senza cambiarne il senso:
// "senza nessuna parte marrone", "non di colore nero", "che non siano per niente nere".
// Una parola diversa interrompe la negazione: in "senza cappuccio nera" il nero e' voluto.
const NEGATION_BRIDGE = new Set([
  "un", "uno", "una", "il", "lo", "la", "i", "gli", "le", "di", "del", "della", "dei", "delle", "in", "alcun",
  "alcuna", "parte", "parti", "dettaglio", "dettagli", "elemento", "elementi", "inserto", "inserti", "traccia",
  "colore", "colori", "color", "tinta", "tono", "sia", "siano", "abbia", "abbiano", "proprio", "assolutamente",
  "affatto", "neanche", "nemmeno", "per", "nulla", "minimo", "po", "ha", "hanno", "abbiamo", "avere", "sono",
  "essere", "troppo", "tinte",
  // "tranne quelle da calcio", "evita le cose da mare", "senza stile sportivo".
  "da", "quelle", "quelli", "quella", "quello", "cose", "cosa", "roba", "capi", "articoli", "stile", "tipo",
]);
const MAX_BRIDGE = 4;

/** Parola che non descrive il prodotto: vuota, una negazione o un legame tra negazione e parola. */
export function isFillerWord(word: string): boolean {
  return word.length <= 2 || STOPWORDS.has(word) || NEGATIONS.has(word) || NEGATION_BRIDGE.has(word);
}

/** La parola in posizione index e' negata ("senza nessuna parte marrone")? */
export function isNegated(words: string[], index: number): boolean {
  for (let i = index - 1; i >= Math.max(0, index - 1 - MAX_BRIDGE); i--) {
    if (NEGATIONS.has(words[i])) return true;
    if (!NEGATION_BRIDGE.has(words[i])) return false;
  }
  return false;
}

/**
 * Parole da cercare: senza parole vuote e senza quello che l'utente esclude
 * ("felpa senza cappuccio" -> solo "felpa": il cappuccio non deve far salire i capi).
 */
export function searchWords(text: unknown): string[] {
  const words = normalize(text).split(" ").filter(Boolean);
  const result: string[] = [];
  for (let i = 0; i < words.length; i++) {
    const word = words[i];
    // Le negazioni e le parole negate non si cercano ("senza nessuna parte marrone").
    if (NEGATIONS.has(word) || NEGATION_BRIDGE.has(word) || isNegated(words, i)) continue;
    if (word.length > 2 && !STOPWORDS.has(word) && !result.includes(word)) result.push(word);
  }
  return result;
}

/** Due parole uguali salvo una lettera aggiunta, tolta o cambiata ("ciabbatte", "ciabatta"). */
export function withinOneLetter(a: string, b: string): boolean {
  if (a === b) return true;
  if (Math.abs(a.length - b.length) > 1) return false;
  let i = 0;
  while (i < a.length && i < b.length && a[i] === b[i]) i++;
  let j = 0;
  while (j < a.length - i && j < b.length - i && a[a.length - 1 - j] === b[b.length - 1 - j]) j++;
  return a.length - i - j <= 1 && b.length - i - j <= 1;
}

// Sotto questa lunghezza una lettera sbagliata cambia parola troppo spesso.
export const MIN_TYPO_LENGTH = 5;
