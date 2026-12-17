import "server-only";
import type { Filters } from "../types";
import {
  buildCatalogQuery, buildCatalogWordsQuery, buildFacetQuery, buildPrintSubjectsQuery, buildPrintTextsQuery, buildStyleQuery, type CatalogQueryOptions, type CatalogRow, type FacetRow,
} from "./catalog-query.ts";
import { query } from "./db";
import { keywordFallback } from "./search-core.ts";

export { normalizeAgeGroup, type CatalogRow } from "./catalog-query.ts";

// Il catalogo ha le colonne dei colori principali e secondari (pipeline aggiornata)?
// Controllato ogni 10 minuti; senza, la query usa i colori di ricerca e quelli della foto.
// Anche il materiale letto da Gemini nella foto (catalog_search_enriched.visual_material).
let catalogOptions: { value: CatalogQueryOptions; at: number } | null = null;
export async function queryOptions(): Promise<CatalogQueryOptions> {
  if (catalogOptions && Date.now() - catalogOptions.at < 600_000) return catalogOptions.value;
  const rows = await query<{ table_name: string; column_name: string }>(
    "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = current_schema() AND ((table_name = 'catalog_search' AND column_name IN ('principal_colors', 'secondary_colors', 'color_names', 'shade_confidence', 'feature_confidence')) OR (table_name = 'catalog_search_enriched' AND column_name IN ('visual_material', 'visual_material_confidence')) OR (table_name = 'catalog_product_logos' AND column_name = 'colore_controllo') OR (table_name = 'catalog_product_prints' AND column_name IN ('image_embedding', 'larghezza_relativa', 'del_marchio')) OR (table_name = 'catalog_print_subjects' AND column_name = 'larghezza_relativa') OR (table_name = 'brand_logo_symbols' AND column_name = 'soggetti'))",
  );
  const has = (table: string, column: string) => rows.some((r) => r.table_name === table && r.column_name === column);
  catalogOptions = {
    value: {
      colorRoles: has("catalog_search", "principal_colors") && has("catalog_search", "secondary_colors"),
      visualMaterial: has("catalog_search_enriched", "visual_material") && has("catalog_search_enriched", "visual_material_confidence"),
      colorNames: has("catalog_search", "color_names"),
      shadeConfidence: has("catalog_search", "shade_confidence"),
      featureConfidence: has("catalog_search", "feature_confidence"),
      logos: has("catalog_product_logos", "colore_controllo"),
      printImages: has("catalog_product_prints", "image_embedding"),
      printWidth: has("catalog_product_prints", "larghezza_relativa"),
      subjectWidth: has("catalog_print_subjects", "larghezza_relativa"),
      printBrand: has("catalog_product_prints", "del_marchio"),
      brandSymbols: has("brand_logo_symbols", "soggetti"),
    },
    at: Date.now(),
  };
  return catalogOptions.value;
}

export async function queryCatalog(filters: Filters, limit = 20, offset = 0): Promise<CatalogRow[]> {
  const { sql, params } = buildCatalogQuery(filters, limit, offset, await queryOptions());
  return query<CatalogRow>(sql, params);
}

/**
 * Quanti prodotti trova una ricerca (al massimo ``limit``), senza leggerli: per le domande
 * simili e per l'avviso sui filtri del pannello. Le parole chiave non svuotano la categoria,
 * come nella ricerca vera (queryAndRank).
 */
/**
 * Gli id dei prodotti che una ricerca trova (al massimo ``limit``), con la stessa query e lo stesso
 * ripiego sulle parole chiave della ricerca vera: per contare senza doppioni le richieste con piu'
 * articoli.
 */
export async function catalogIds(filters: Filters, limit: number): Promise<number[]> {
  const ids = async (f: Filters) => {
    const { sql, params } = buildCatalogQuery(f, limit, 0, await queryOptions());
    const rows = await query<{ id: number }>(`SELECT found.id FROM (${sql}) AS found`, params);
    return rows.map((row) => Number(row.id));
  };
  let found = await ids(filters);
  const retry = keywordFallback(filters);
  if (!found.length && retry) found = await ids(retry);
  return found;
}

export async function countCatalog(filters: Filters, limit: number): Promise<number> {
  const count = async (f: Filters) => {
    const { sql, params } = buildCatalogQuery(f, limit, 0, await queryOptions());
    const rows = await query<{ n: number }>(`SELECT count(*)::int AS n FROM (${sql}) AS found`, params);
    return Number(rows[0]?.n ?? 0);
  };
  let n = await count(filters);
  const retry = keywordFallback(filters);
  if (!n && retry) n = await count(retry);
  return n;
}

/** Facce dei prodotti indicati, per ordinarli (estetica, caratteristiche utili, albero). */
export async function catalogFacets(ids: number[]): Promise<FacetRow[]> {
  if (!ids.length) return [];
  const { sql, params } = buildFacetQuery(ids);
  return query<FacetRow>(sql, params);
}

/** Stili dei prodotti indicati, per ordinarli secondo lo stile chiesto. */
/** I nodi di ogni stampa dei prodotti indicati (una riga per stampa). */
type PrintSubjectsRow = { id: number; subjects: string[]; size: number | null; subject_sizes?: (number | null)[] | null };
export async function catalogPrintSubjects(ids: number[]): Promise<PrintSubjectsRow[]> {
  if (!ids.length) return [];
  const options = await queryOptions();
  const { sql, params } = buildPrintSubjectsQuery(ids, Boolean(options.printWidth), Boolean(options.subjectWidth));
  return query<PrintSubjectsRow>(sql, params);
}

/** Descrizione, scena e stile delle stampe dei prodotti indicati (id -> testo). */
export async function catalogPrintTexts(ids: number[]): Promise<Map<number, string>> {
  if (!ids.length) return new Map();
  const { sql, params } = buildPrintTextsQuery(ids);
  const rows = await query<{ id: number; text: string | null }>(sql, params);
  return new Map(rows.map((row) => [Number(row.id), row.text ?? ""]));
}

export async function catalogStyles(ids: number[]): Promise<{ id: number; styles: string[] | null }[]> {
  if (!ids.length) return [];
  const { sql, params } = buildStyleQuery(ids);
  return query<{ id: number; styles: string[] | null }>(sql, params);
}

/**
 * Caratteristiche chieste che non sono nella lista: si contano, cosi' le piu' richieste
 * si possono aggiungere. Un errore (tabella mancante, database in sola lettura) non
 * blocca mai la ricerca.
 */
export async function recordFeatureRequests(terms: string[]): Promise<void> {
  for (const term of terms.map((t) => t.trim().toLowerCase()).filter(Boolean).slice(0, 5)) {
    try {
      await query(
        `INSERT INTO feature_requests (term, times) VALUES (?, 1)
         ON CONFLICT (term) DO UPDATE SET times = feature_requests.times + 1, last_seen = CURRENT_TIMESTAMP`,
        [term.slice(0, 80)],
      );
    } catch (error) {
      console.warn("Richiesta di caratteristica non registrata:", String(error).slice(0, 120));
      return;
    }
  }
}

/** Parole della domanda che sono modelli o marche del catalogo (vedi buildCatalogWordsQuery). */
export async function catalogWordsFound(words: string[]): Promise<string[]> {
  const { sql, params } = buildCatalogWordsQuery(words);
  if (!(params[0] as string[]).length) return [];
  const rows = await query<{ word: string }>(sql, params);
  return rows.map((r) => r.word);
}
