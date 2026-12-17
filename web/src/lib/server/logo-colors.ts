// Colore del logo ("felpa nera con logo bianco"): un filtro a parte dal colore del capo. I loghi e
// i loro colori li legge la pipeline (catalog_product_logos); un logo di cui non si vede il colore
// (foto che non lo mostra) non esce tra i risultati ma con un pulsante in fondo.
// Modulo puro: niente database.

import { canonicalColor } from "../colors.ts";
import { normalize } from "../keywords.ts";
import type { Filters } from "../types.ts";
import { type Technique, techniqueOf } from "./prints.ts";

// Tra "logo" e il colore possono stare la grandezza e "di colore" ("logo grande di colore bianco").
const BETWEEN = new Set(["piccolo", "piccola", "grande", "grandi", "di", "colore", "color", "in", "del", "tono"]);
const JOIN = new Set(["e", "ed", "o", "oppure"]);

/** Dove stanno nella domanda i colori del logo: posizioni delle parole e colori del catalogo. */
export function logoColorPositions(query: string): { colors: string[]; positions: Set<number> } {
  const words = normalize(query).split(" ").filter(Boolean);
  const colors: string[] = [];
  const positions = new Set<number>();
  words.forEach((word, index) => {
    if (!/^(logo|loghi|logos)$/.test(word)) return;
    let i = index + 1;
    while (i < words.length && BETWEEN.has(words[i]) && !canonicalColor(words[i])) i += 1;
    let found = false;
    while (i < words.length) {
      const color = canonicalColor(words[i]);
      if (color) {
        if (!colors.includes(color)) colors.push(color);
        positions.add(i);
        found = true;
        i += 1;
      } else if (found && JOIN.has(words[i]) && canonicalColor(words[i + 1] ?? "")) {
        positions.add(i);
        i += 1;
      } else {
        break;
      }
    }
  });
  return { colors, positions };
}

export function logoColorsInQuery(query: string): string[] {
  return logoColorPositions(query).colors;
}

/** La domanda senza i colori del logo: per leggere i colori del capo ("felpa nera con logo bianco" -> nera). */
export function withoutLogoColors(query: string): string {
  const { positions } = logoColorPositions(query);
  if (!positions.size) return query;
  return normalize(query).split(" ").filter(Boolean).filter((_, i) => !positions.has(i)).join(" ");
}

export function splitColors(value: string | null | undefined): string[] {
  return [...new Set((value ?? "").split(",").map((c) => canonicalColor(c.trim())).filter((c): c is string => !!c))];
}

/**
 * Colori del logo detti nella domanda (anche senza Gemini) o da Gemini, nei nomi del catalogo.
 * Un colore detto solo per il logo non e' un colore del capo; le parole dei colori del logo non
 * si cercano nei titoli.
 */
export function withLogoColors(query: string, filters: Filters, productColors: string[]): Filters {
  const said = logoColorsInQuery(query);
  const colors = said.length ? said : splitColors(filters.logo_colors);
  if (!colors.length) {
    return filters.logo_colors || filters.logo_color_unknown ? { ...filters, logo_colors: null, logo_color_unknown: null } : filters;
  }
  const own = new Set(productColors);
  const garment = splitColors(filters.color).filter((c) => !colors.includes(c) || own.has(c));
  const keywords = normalize(filters.search_keywords ?? "").split(" ").filter(Boolean)
    .filter((w) => !colors.includes(canonicalColor(w) ?? ""));
  return {
    ...filters,
    logo_colors: colors.join(", "),
    logo_color_unknown: null,
    color: splitColors(filters.color).length ? garment.join(", ") || null : filters.color,
    ...(garment.length < 2 ? { color_logic: null } : {}),
    search_keywords: keywords.length === normalize(filters.search_keywords ?? "").split(" ").filter(Boolean).length
      ? filters.search_keywords ?? null : keywords.join(" ") || null,
  };
}

/** "con logo bianco", "con logo bianco e rosso". */
export function logoColorLabel(filters: Filters): string {
  const colors = splitColors(filters.logo_colors);
  return colors.length ? `con logo ${colors.join(" e ")}` : "";
}

// --- Tecnica del logo ("logo ricamato", "logo jacquard", "logo stampato") ----------------------

/** Voce del capo che una tecnica del logo rende superflua tra le caratteristiche chieste. */
const TECHNIQUE_VOICE: Record<Technique, string | null> = {
  ricamata: "ricamato", applicata: "con applicazioni", stampata: null, tessuta: null, impressa: null,
};
/** Caratteristiche che la stessa parola accende ma che qui dicono come e' fatto il logo. */
const TECHNIQUE_WORD_FEATURES: Record<Technique, string[]> = {
  ricamata: ["ricamato"], applicata: ["con applicazioni"], stampata: ["con stampa"], tessuta: ["jacquard"], impressa: [],
};
const LOGO_WORD = /^(logo|loghi|logos)$/;
const SKIP = new Set(["del", "marchio", "piccolo", "grande", "standard", "medio", "e", "in", "a"]);

/** "logo ricamato", "ricamo del logo", "logo lavorato a maglia": la tecnica detta per il logo. */
export function logoTechniqueInQuery(query: string): Technique | null {
  const words = normalize(query).split(" ").filter(Boolean);
  for (let i = 0; i < words.length; i += 1) {
    if (!LOGO_WORD.test(words[i])) continue;
    for (const step of [1, -1]) {
      for (let j = i + step, seen = 0; j >= 0 && j < words.length && seen < 3; j += step, seen += 1) {
        const technique = techniqueOf(words[j]) ?? (words[j] === "maglia" && words[j - 1] === "a" ? "tessuta" : null);
        if (technique) return technique;
        if (!SKIP.has(words[j]) && !/^(lavorat[oaie]|ricamat|stampat)/.test(words[j])) break;
      }
    }
  }
  return null;
}

/**
 * Tecnica del logo detta nella domanda (anche senza Gemini) o da Gemini. Filtra i loghi con quella
 * tecnica; la voce del capo accesa dalla stessa parola ("ricamato", "jacquard") non serve piu'.
 */
export function withLogoTechnique(query: string, filters: Filters): Filters {
  const technique = logoTechniqueInQuery(query) ?? techniqueOf(filters.logo_technique);
  if (!technique) return filters.logo_technique ? { ...filters, logo_technique: null } : filters;
  const drop = new Set(TECHNIQUE_WORD_FEATURES[technique]);
  const required = (filters.required_features ?? "").split(",").map((f) => f.trim()).filter((f) => f && !drop.has(f));
  return {
    ...filters,
    logo_technique: technique,
    required_features: [...new Set([...required, "con logo"])].join(", "),
  };
}

export function logoTechniqueVoice(technique: string | null | undefined): string | null {
  const known = techniqueOf(technique);
  return known ? TECHNIQUE_VOICE[known] : null;
}

const TECHNIQUE_WORDS: Record<Technique, string> = {
  stampata: "stampato", ricamata: "ricamato", applicata: "applicato", tessuta: "lavorato a maglia",
  impressa: "in rilievo o inciso",
};

/** "con logo ricamato", "con logo lavorato a maglia". */
export function logoTechniqueLabel(filters: Filters): string {
  const technique = techniqueOf(filters.logo_technique);
  return technique ? `con logo ${TECHNIQUE_WORDS[technique]}` : "";
}
