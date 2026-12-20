// Colori ad albero: colore fondamentale (marrone), tonalita' (chiaro, medio, scuro), nome della
// sfumatura (testa di moro, cammello). Chi chiede un colore con una tonalita' o un nome e trova
// pochi prodotti (0-9) riceve in fondo la domanda "Vuoi vedere anche...?" con un pulsante "Si'":
// lo stesso colore fondamentale nella tonalita' piu' vicina (mai l'opposta), senza chiamare
// Gemini. I colori simili (marrone -> beige, tabella color_similarity) li propone Gemini tra le
// domande simili.
import type { Filters } from "../types";
import { canonicalColor, shadeFamilyWords, shadeInQuery } from "../colors.ts";
import { isNegated, normalize } from "../keywords.ts";

export type Shade = "chiaro" | "medio" | "scuro";
const SHADE_LIST: Shade[] = ["chiaro", "medio", "scuro"];

/** Tonalita' vicine: dallo scuro e dal chiaro il medio; dal medio sia il chiaro sia lo scuro. */
export function adjacentShades(shade: Shade): Shade[] {
  return shade === "medio" ? ["chiaro", "scuro"] : ["medio"];
}

/**
 * Nome della sfumatura chiesto: per una famiglia del sito ("bordeaux": anche borgogna, burgundy)
 * valgono tutte le sue parole. Il filtro e' sul nome (dal negozio o letto da Gemini).
 */
export function withColorNameTerms(filters: Filters): Filters {
  if (!filters.color_shade_name || filters.color_name_terms) return filters;
  return { ...filters, color_name_terms: shadeFamilyWords(filters.color_shade_name).join(", ") };
}

/**
 * Un nome di sfumatura del catalogo scritto nella domanda ("vinaccia", "testa di moro"), che il
 * sito non conosce gia': diventa il filtro sul nome, con il suo colore fondamentale.
 * ``names``: nome -> colore fondamentale dei prodotti che lo hanno.
 */
export function withColorNameFromCatalog(query: string, filters: Filters, names: Record<string, string>): Filters {
  // Una sfumatura scritta dall'utente vince; quella scelta da Gemini cede al nome preciso del catalogo.
  if ((filters.color_shade_name && shadeInQuery(query)?.name) || filters.sub_queries?.length || !Object.keys(names).length) {
    return filters;
  }
  const words = normalize(query).split(" ").filter(Boolean);
  let found: { name: string; at: number } | null = null;
  for (const name of Object.keys(names).sort((a, b) => b.length - a.length)) {
    const parts = normalize(name).split(" ").filter(Boolean);
    for (let i = 0; i + parts.length <= words.length && !found; i++) {
      if (parts.every((p, j) => words[i + j] === p) && !isNegated(words, i)) found = { name, at: i };
    }
    if (found) break;
  }
  if (!found) return filters;
  const base = names[found.name];
  const colors = (filters.color ?? "").split(",").map((c) => canonicalColor(c.trim())).filter(Boolean);
  // Un nome di un altro colore rispetto a quello capito: non si tocca niente.
  if (colors.length && !colors.includes(base)) return filters;
  return {
    ...filters, color: colors.length ? filters.color : base, color_tone: null,
    color_shade_name: found.name, color_shade_label: found.name, color_name_terms: found.name,
  };
}

/** La domanda "Vuoi vedere anche...?" con il pulsante "Si'": testo e filtri gia' pronti. */
export interface ShadeOffer { question: string; filters: Filters; includesShown: boolean }

/**
 * Pochi prodotti per un colore chiesto con una tonalita' o un nome (un solo colore, un solo
 * articolo): lo stesso colore fondamentale nella tonalita' piu' vicina alla richiesta.
 * - chiaro o scuro -> medio ("scarpe marroni chiare": mai le scure, l'utente non le vuole);
 * - medio ("ne' chiare ne' scure") -> le altre tonalita' insieme, nessuna e' piu' vicina;
 * - un nome ("bordeaux") -> le altre sfumature dello stesso colore e tonalita'. Qui i prodotti gia'
 *   mostrati rientrano nei filtri (includesShown): si contano e si aggiungono solo quelli nuovi.
 * Senza tonalita' ne' nome (tutti i marroni sono gia' mostrati): nessuna proposta.
 */
export function shadeOffer(filters: Filters): ShadeOffer | null {
  if (filters.sub_queries?.length) return null;
  const colors = (filters.color ?? "").split(",").map((c) => canonicalColor(c.trim())).filter(Boolean) as string[];
  if (colors.length !== 1) return null;
  const [color] = colors;
  const shade = SHADE_LIST.includes(filters.color_shade as Shade) ? (filters.color_shade as Shade) : null;
  const named = Boolean(filters.color_name_terms || filters.color_shade_name);
  if (!shade && !named) return null;
  const base: Filters = {
    ...filters, color, color_logic: null, color_tone: null, color_shade: null, color_shades: null,
    color_shade_name: null, color_shade_label: null, color_name_terms: null,
  };
  const items = (filters.sottocategoria || filters.product_type || "articoli").trim();
  if (named) {
    return {
      question: `Vuoi vedere anche ${items} in altre sfumature di ${color}${shade ? ` ${shade}` : ""}?`,
      filters: shade ? { ...base, color_shade: shade } : base, includesShown: true,
    };
  }
  if (shade === "medio") {
    return {
      question: `Vuoi vedere anche ${items} in altre tonalita' di ${color}?`,
      filters: { ...base, color_shades: "chiaro, scuro" }, includesShown: false,
    };
  }
  return {
    question: `Vuoi vedere anche ${items} in ${color} medio?`,
    filters: { ...base, color_shade: "medio" }, includesShown: false,
  };
}

/**
 * Colori da proporre nelle domande simili (solo quando i prodotti sono pochi), per ogni colore:
 * - chiesto senza tonalita' ne' nome: i colori simili della tabella;
 * - chiesto con una tonalita' o un nome ("rosso chiaro", "bordeaux"): anche le altre tonalita'
 *   dello stesso colore, compresa l'opposta, e i nomi di sfumatura che il catalogo ha davvero per
 *   quel colore ("bordeaux" per chi chiede rosso chiaro: nei risultati mai, come domanda si').
 * ``names``: nome della sfumatura -> colore fondamentale dei prodotti che lo hanno.
 */
export function similarColorsText(filters: Filters, similar: Record<string, string[]>,
  names: Record<string, string> = {}): string {
  const colors = (filters.color ?? "").split(",").map((c) => canonicalColor(c.trim())).filter(Boolean) as string[];
  const shade = SHADE_LIST.includes(filters.color_shade as Shade) ? (filters.color_shade as Shade) : null;
  const asked = (filters.color_shade_name ?? "").toLowerCase();
  const named = Boolean(filters.color_name_terms || filters.color_shade_name);
  return colors.map((color) => {
    const parts: string[] = [];
    if (shade || named) {
      const shades = SHADE_LIST.filter((s) => s !== shade).map((s) => `${color} ${s}`);
      parts.push(`altre tonalita' dello stesso colore: ${shades.join(", ")}`);
      const sameColor = Object.entries(names).filter(([name, base]) => base === color && name.toLowerCase() !== asked)
        .map(([name]) => name).sort().slice(0, 12);
      if (sameColor.length) parts.push(`nomi di sfumatura del catalogo: ${sameColor.join(", ")}`);
    }
    if (similar[color]?.length) parts.push(`colori simili: ${similar[color].join(", ")}`);
    if (!parts.length) return "";
    const asWritten = [color, shade, filters.color_shade_name && filters.color_shade_name !== color ? `(${filters.color_shade_name})` : null]
      .filter(Boolean).join(" ");
    return `${asWritten} -> ${parts.join("; ")}`;
  }).filter(Boolean).join("\n    ");
}

/**
 * La ricerca filtra sulla tonalita' (marrone scuro, colori chiari, che non siano chiari)? Con un
 * nome di sfumatura ("bordeaux") no: decide il nome.
 */
export function asksTonality(filters: Filters): boolean {
  if (filters.color_name_terms) return false;
  return Boolean(filters.color_shade || filters.color_shades || filters.color_tone || filters.excluded_color_tone);
}

/** Quanto e' sicura la tonalita' di un prodotto: 2 alta, 1 buona, 0 media (catalogo vecchio: 2). */
export function shadeSureLevel(confidence: unknown): number {
  return confidence === "buona" ? 1 : confidence === "media" ? 0 : 2;
}

/** Avviso per le tonalita' solo probabili (confidenza media), come per occasioni e stili. */
export function tonalityNote(filters: Filters, confidences: unknown[]): string | undefined {
  if (!asksTonality(filters) || !confidences.length) return undefined;
  const probable = confidences.filter((c) => shadeSureLevel(c) === 0).length;
  if (!probable) return undefined;
  const all = probable === confidences.length;
  return `${all ? "La tonalita' di questi articoli e'" : "Per alcuni articoli la tonalita' e'"} solo probabile, secondo ` +
    `la nostra analisi della foto: ${all ? "controlla" : "li trovi dopo quelli sicuri, controlla"} la scheda prima di acquistare.`;
}
