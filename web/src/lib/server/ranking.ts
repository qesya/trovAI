import type { Filters } from "../types";
import { COLOR_TONES, colorMatch, type ColorTone } from "../colors.ts";
import { normalize, searchWords } from "../keywords.ts";

// Ranking deterministico e spiegabile (porting di src/ranking.py).

type Row = Record<string, unknown>;

export interface RankedProduct {
  position: number;
  score: number;
  reasons: string[];
}

export { normalize };

function splitValues(value: unknown): string[] {
  if (value == null) return [];
  return String(value)
    .split(/,|\s+(?:e|o)\s+/i)
    .map(normalize)
    .filter(Boolean);
}

function contains(haystack: unknown, needle: unknown): boolean {
  const n = normalize(needle);
  return Boolean(n) && normalize(haystack).includes(n);
}

function multiMatch(productValue: unknown, requested: unknown, logic: unknown): boolean {
  const values = splitValues(requested);
  if (!values.length) return false;
  const matches = values.map((v) => contains(productValue, v));
  return String(logic ?? "OR").toUpperCase() === "AND"
    ? matches.every(Boolean)
    : matches.some(Boolean);
}

// Prima il colore principale confermato, poi il colore probabile (prodotto senza colore
// confermato, principale della foto), poi i colori simili, poi il colore solo secondario
// (in minor quantita': esce solo insieme a un principale, con la "e" o con la "o").
// Colore incerto (letture della foto discordanti, nessun colore dal negozio): ultimo.
// Colore contestato (negozio contraddetto dalla foto o da altri negozi): poco sopra.
const COLOR_POINTS = { exact: 15, probable: 7, visible: 4, disputed: 3, uncertain: 2 } as const;

/**
 * Colori nell'ordinamento: prima i prodotti del colore esatto, poi quelli in cui il
 * colore si vede nella foto, infine i colori molto simili (beige per "marrone").
 * Con piu' colori in "E" conta il livello piu' basso tra i colori richiesti.
 */
function rankColors(product: Row, filters: Filters): { points: number; reason?: string } {
  const requested = splitValues(filters.color);
  // Principali: anche il secondo colore di una coppia alla pari. Visibili: il principale
  // della foto (per i prodotti senza colore confermato) e i secondari.
  const searchColors = (product.principal_colors as string[] | null) ?? (product.search_colors as string[] | null)
    ?? (product.color ? [String(product.color)] : []);
  const photoColors = (product.visual_colors as string[] | null) ?? [];
  const visibleColors = [...photoColors.slice(0, 1), ...((product.secondary_colors as string[] | null) ?? photoColors.slice(1))];
  const uncertainColors = (product.uncertain_colors as string[] | null) ?? [];
  const disputedColors = (product.disputed_colors as string[] | null) ?? [];
  const matches = requested.map((c) => colorMatch(c, searchColors, visibleColors, uncertainColors, disputedColors));
  const known = matches.filter((m) => m !== null);
  if (!known.length) {
    // Colore fuori elenco: confronto testuale come prima.
    return multiMatch(product.color, filters.color, filters.color_logic)
      ? { points: COLOR_POINTS.exact, reason: `colore ${product.color}` }
      : { points: 0 };
  }
  const allTogether = requested.length > 1 && String(filters.color_logic ?? "AND").toUpperCase() === "AND";
  const order = ["exact", "probable", "visible", "disputed", "uncertain"] as const;
  const levels = known.map((m) => order.indexOf(m));
  const level = order[allTogether ? Math.max(...levels) : Math.min(...levels)];
  if (allTogether && known.length < requested.length) return { points: 0 };
  const label = searchColors.join(", ");
  const reasons = {
    exact: `colore ${label}`,
    visible: "colore secondario (in minor quantita')",
    probable: "colore probabile (dalla foto)",
    disputed: `colore ${disputedColors.join(", ")} non confermato (fonti in disaccordo)`,
    uncertain: `colore incerto (${uncertainColors.join(" o ")}, dalla foto)`,
  };
  const reason = reasons[level];
  // Colore richiesto senza sfumatura ("rossi"): prima i rossi senza sfumature evidenti; un
  // prodotto con un nome di sfumatura (del negozio o di Gemini: "bordeaux") o una tonalita'
  // chiara o scura (letta da Gemini) e' rosso, ma viene dopo.
  const colorName = product.color_name ? String(product.color_name) : null;
  const names = [...new Set([...(colorName ? [colorName] : []), ...((product.color_names as string[] | null) ?? [])])];
  if (level === "exact" && !filters.color_shade && !filters.color_shade_name) {
    // Nero e bianco sono sempre scuri o chiari: per loro la tonalita' non e' una sfumatura.
    const plainByNature = requested.every((c) => c === "nero" || c === "bianco");
    const evidentShade = !plainByNature && (product.shade === "chiaro" || product.shade === "scuro")
      ? String(product.shade) : null;
    if (names.length || evidentShade) {
      return { points: 11, reason: `colore ${label} (${names[0] ?? `tonalita' ${evidentShade}`})` };
    }
  }
  // Lo stesso se l'utente chiede un'altra sfumatura dello stesso colore ("azzurro" per un
  // prodotto che il negozio chiama "navy").
  if (level === "exact" && filters.color_shade_name && colorName && colorName !== filters.color_shade_name) {
    return { points: 11, reason: `colore ${label} (${colorName})` };
  }
  return { points: COLOR_POINTS[level], reason };
}

/** Tono richiesto: prima i colori sempre chiari (o scuri), poi quelli che possono esserlo. */
function rankTone(product: Row, tone: ColorTone): { points: number; reason?: string } {
  const group = COLOR_TONES[tone];
  if (!group) return { points: 0 };
  const searchColors = (product.search_colors as string[] | null) ?? [];
  const colors = searchColors.length ? searchColors : ((product.visual_colors as string[] | null) ?? []).slice(0, 1);
  const label = tone === "medio" ? "di tonalita' media" : tone;
  // Sfumatura letta con sicurezza dalla foto: vale piu' della regola sui colori.
  if (product.shade === tone) {
    // Senza un colore confermato (dal negozio o dalla foto) la lettura e' meno affidabile: dopo.
    return searchColors.length
      ? { points: 15, reason: `colore ${label} (dalla foto)` }
      : { points: 7, reason: `colore ${label} (dalla foto, colore non confermato)` };
  }
  if (product.shade === "medio") {
    // Tonalita' media: un rosa medio resta tra i chiari, ma dopo i chiari veri.
    const sureMedium = colors.find((c) => group.sure.includes(c));
    if (sureMedium) return { points: 10, reason: `colore ${label} (${sureMedium})` };
    const any = colors.find((c) => group.possible.includes(c));
    return any ? { points: 5, reason: `colore forse ${label} (${any})` } : { points: 0 };
  }
  const sure = colors.find((c) => group.sure.includes(c));
  if (sure) return { points: 15, reason: `colore ${label} (${sure})` };
  const possible = colors.find((c) => group.possible.includes(c));
  if (possible) return { points: 5, reason: `colore forse ${label} (${possible})` };
  return { points: 0 };
}

export function rankProducts(products: Row[], filters: Filters): RankedProduct[] {
  const ranked = products.map((product, position) => {
    let score = 0;
    const reasons: string[] = [];

    if (filters.brand && contains(product.brand, filters.brand)) {
      score += 30;
      reasons.push(`marca ${product.brand}`);
    }

    const searchableCategory = ["product_type", "sottocategoria", "title"]
      .map((f) => String(product[f] ?? ""))
      .join(" ");
    // Come nei filtri SQL: i jeans sono anche pantaloni.
    const jeansAsTrousers = /^pantalon/i.test(String(filters.sottocategoria ?? "").trim()) &&
      normalize(product.sottocategoria) === "jeans";
    if (filters.sottocategoria && (contains(searchableCategory, filters.sottocategoria) || jeansAsTrousers)) {
      score += 35;
      reasons.push(`categoria ${product.sottocategoria}`);
    } else if (filters.product_type && contains(searchableCategory, filters.product_type)) {
      score += 20;
      reasons.push(`tipologia ${product.product_type}`);
    }

    const typeText = ["title", "description"].map((f) => normalize(product[f])).join(" ");
    const typeTerm = splitValues(filters.type_terms).find((term) => {
      const root = term.length > 4 ? term.replace(/[aeiou]+$/, "") : term;
      return Boolean(root) && typeText.includes(root);
    });
    if (typeTerm) {
      score += 25;
      reasons.push(`tipo ${typeTerm}`);
    }

    // Alternative: chi ha piu' caratteristiche del tipo richiesto viene prima
    // (pantofole -> ciabatte con pelliccia o fodera morbida).
    const similar = splitValues(filters.similar_terms).filter((term) => {
      const root = term.length > 4 ? term.replace(/[aeiou]+$/, "") : term;
      return Boolean(root) && typeText.includes(root);
    });
    if (similar.length) {
      score += Math.min(similar.length * 6, 24);
      reasons.push(`simile: ${similar.slice(0, 2).join(", ")}`);
    }

    if (filters.color) {
      const color = rankColors(product, filters);
      score += color.points;
      if (color.reason) reasons.push(color.reason);
      // Sfumatura richiesta ("bordeaux" -> rosso scuro): tra i prodotti del colore
      // giusto vengono prima quelli con la stessa sfumatura. Mai un filtro.
      if (color.points && filters.color_shade_name && product.color_name === filters.color_shade_name) {
        // Stesso nome di sfumatura scritto dal negozio ("bordeaux"): prima di tutti.
        score += 12;
        reasons.push(`${product.color_name} (dal negozio)`);
      } else if (color.points && filters.color_shade && product.shade === filters.color_shade) {
        score += 6;
        reasons.push(`tonalita' ${filters.color_shade}`);
      }
    } else if (filters.color_tone) {
      const tone = rankTone(product, filters.color_tone);
      score += tone.points;
      if (tone.reason) reasons.push(tone.reason);
    }

    if (
      filters.material &&
      multiMatch(product.material, filters.material, filters.material_logic)
    ) {
      score += 10;
      reasons.push(`materiale ${product.material}`);
    }

    const weighted: [keyof Filters, number, string][] = [
      ["gender", 8, "genere"],
      ["size", 8, "taglia"],
      ["merchant", 8, "negozio"],
      ["condizione", 5, "condizione"],
    ];
    for (const [field, points, label] of weighted) {
      if (filters[field] && contains(product[field], filters[field])) {
        score += points;
        reasons.push(`${label} ${product[field]}`);
      }
    }
    // Genere non indicato dal negozio: un capo tipicamente da donna (abito, gonna)
    // sale un po' nelle ricerche "da donna". Solo ordinamento, mai filtro.
    if (filters.gender && !product.gender && contains(product.visual_gender_hint, filters.gender)) {
      score += 3;
      reasons.push(`capo tipicamente da ${product.visual_gender_hint}`);
    }

    const keywords = searchWords(filters.search_keywords);
    const searchableText = ["title", "description", "product_type", "sottocategoria", "brand"]
      .map((f) => normalize(product[f]))
      .join(" ");
    // Stessa radice della ricerca: "imbottito" premia anche "imbottitura".
    const root = (w: string) => (w.length > 4 ? w.replace(/[aeiou]+$/, "") : w);
    const keywordMatches = keywords.filter((w) => searchableText.includes(root(w))).length;
    if (keywordMatches) {
      score += Math.min(keywordMatches * 4, 20);
      reasons.push(`${keywordMatches} parole chiave pertinenti`);
    }

    return {
      position,
      score,
      reasons: reasons.length ? reasons.slice(0, 3) : ["corrisponde ai filtri applicati"],
    };
  });

  return ranked.sort((a, b) => b.score - a.score || a.position - b.position);
}
