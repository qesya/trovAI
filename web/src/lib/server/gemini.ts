import "server-only";
import { GoogleGenAI, Type, type Schema } from "@google/genai";
import type { Filters } from "../types";
import { getSetting, requireSetting } from "./config";
import { query } from "./db";
import { type CategoryTerm, compileCategoryTerms } from "./fallback.ts";
import { compileVocabulary, type FeatureGroup, type VocabularyEntry } from "./features.ts";
import { cacheKey, createResponseCache, normalizeQuestion } from "./gemini-cache.ts";
import { describeGeminiError } from "./gemini-errors.ts";
import { clientsFor, type GeminiClients, withFallback } from "./gemini-fallback.ts";
import { buildPrompt, buildSimilarPrompt, type SimilarInfo, type Vocabulary } from "./gemini-prompt.ts";
import { compilePrintTree, type PrintSubjectRow } from "./prints.ts";
import { withCatalogProductType } from "./search-core";

export type { Vocabulary } from "./gemini-prompt.ts";

// Estrazione dei filtri strutturati con Gemini (porting di extract_all_feed_parameters).

const MODEL = getSetting("GEMINI_MODEL", "gemini-3.1-flash-lite")!;

let clients: GeminiClients<GoogleGenAI> | null = null;
function getClients(): GeminiClients<GoogleGenAI> {
  if (!clients) {
    clients = clientsFor(requireSetting("GEMINI_API_KEY"), getSetting("GEMINI_FALLBACK_API_KEY"),
      (apiKey) => new GoogleGenAI({ apiKey }));
  }
  return clients;
}

const str: Schema = { type: Type.STRING, nullable: true };
const logic: Schema = { type: Type.STRING, enum: ["AND", "OR"], nullable: true };


let vocabulary: { value: Vocabulary; loadedAt: number } | null = null;
const VOCABULARY_TTL_MS = 10 * 60 * 1000;

export async function catalogVocabulary(): Promise<Vocabulary> {
  if (vocabulary && Date.now() - vocabulary.loadedAt < VOCABULARY_TTL_MS) return vocabulary.value;
  const rows = await query<{ product_type: string | null; sottocategoria: string | null }>(
    "SELECT DISTINCT product_type, sottocategoria FROM catalog_search WHERE availability = 1",
  );
  const colorRows = await query<{ color: string }>(
    "SELECT DISTINCT unnest(search_colors || visual_colors) AS color FROM catalog_search WHERE availability = 1",
  );
  const materialRows = await query<{ material: string }>(
    "SELECT DISTINCT btrim(unnest(string_to_array(material, ','))) AS material FROM catalog_search WHERE availability = 1 AND material IS NOT NULL",
  );
  // Caratteristiche e stili: servono la lista e le colonne nella vista (pipeline aggiornata).
  const featureColumns = await query<{ column_name: string }>(
    "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'catalog_search' AND column_name IN ('features', 'styles')",
  );
  // Stili simili: colonna aggiunta dopo (pipeline aggiornata).
  const similiColumn = featureColumns.length === 2 && (await query<{ column_name: string }>(
    "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'feature_vocabulary' AND column_name = 'simili'",
  )).length > 0;
  // Occasioni d'uso: servono la colonna occasions nella vista e parent nella lista.
  const occasionColumn = featureColumns.length === 2 && (await query<{ column_name: string }>(
    "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND ((table_name = 'catalog_search' AND column_name = 'occasions') OR (table_name = 'feature_vocabulary' AND column_name = 'parent'))",
  )).length === 2;
  // Facce (formalita', estetica, condizioni, albero delle occasioni): servono la tabella e le
  // colonne nella vista. Con le facce i vecchi stili e le vecchie occasioni non si usano.
  const facetMode = featureColumns.length === 2 && (await query<{ column_name: string }>(
    "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND ((table_name = 'catalog_search' AND column_name IN ('facets', 'occasion_nodes', 'formality', 'aesthetics', 'conditions')) OR (table_name = 'facet_vocabulary' AND column_name = 'technical'))",
  )).length === 6;
  // Gruppi delle caratteristiche (collo, maniche...): ci sono solo con la pipeline aggiornata.
  const groupMode = featureColumns.length === 2 && (await query<{ column_name: string }>(
    "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND ((table_name = 'feature_vocabulary' AND column_name = 'gruppo') OR (table_name = 'feature_groups' AND column_name = 'alternative'))",
  )).length === 2;
  const groups: Record<string, FeatureGroup> = Object.fromEntries((groupMode
    ? await query<{ gruppo: string; label: string; alternative: boolean }>("SELECT gruppo, label, alternative FROM feature_groups")
    : []).map((g) => [g.gruppo, { label: g.label, alternative: g.alternative }]));
  // Voci contenute (con logo -> logo piccolo, logo grande): colonna aggiunta dopo.
  const containsColumn = featureColumns.length === 2 && (await query<{ column_name: string }>(
    "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'feature_vocabulary' AND column_name = 'contiene'",
  )).length > 0;
  const kinds = facetMode ? "'caratteristica'"
    : occasionColumn ? "'caratteristica', 'stile', 'occasione'" : "'caratteristica', 'stile'";
  const featureRows = featureColumns.length === 2
    ? await query<VocabularyEntry>(
      `SELECT key, kind, label, query_terms, opposites, ${similiColumn ? "simili" : "'{}'::text[] AS simili"},
              ${occasionColumn ? "parent" : "NULL::text AS parent"},
              ${groupMode ? "gruppo" : "NULL::text AS gruppo"},
              ${containsColumn ? "contiene" : "'{}'::text[] AS contiene"}
       FROM feature_vocabulary
       WHERE enabled AND kind IN (${kinds})
       ORDER BY kind, key`,
    )
    : [];
  if (facetMode) {
    // Colonne aggiunte dopo ("leggera" per categoria, occasioni in casa): ci sono solo se la
    // pipeline e' aggiornata.
    const later = new Set((await query<{ column_name: string }>(
      "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'facet_vocabulary' AND column_name IN ('category_terms', 'indoor', 'opposite_conditions', 'simili')",
    )).map((row) => row.column_name));
    const categoryTerms = later.has("category_terms");
    // Ordine: condizioni, estetica, formalita', nodi (la formalita' "elegante" prima del nodo omonimo).
    featureRows.push(...await query<VocabularyEntry>(
      `SELECT key, CASE facet WHEN 'occasione' THEN 'nodo' ELSE facet END AS kind, label, query_terms,
              '{}'::text[] AS opposites,
              -- Stili vicini (estetica, formalita') scritti da Gemini nella pipeline: per il "Si'".
              ${later.has("simili") ? "simili" : "'{}'::text[] AS simili"}, parent, technical, implied_formality,
              implied_conditions, implied_features, from_features, excluded_subcategories, gemini_terms, guidance,
              ${categoryTerms ? "category_terms" : "'[]'::jsonb AS category_terms"},
              ${later.has("indoor") ? "indoor" : "FALSE AS indoor"},
              ${later.has("opposite_conditions") ? "opposite_conditions" : "'{}'::text[] AS opposite_conditions"}
       FROM facet_vocabulary WHERE enabled
       ORDER BY CASE facet WHEN 'condizione' THEN 1 WHEN 'estetica' THEN 2 WHEN 'formalita' THEN 3 ELSE 4 END, key`,
    ));
  }
  const categoryTable = await query<{ table_name: string }>(
    "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = 'category_vocabulary'",
  );
  const categoryRows = categoryTable.length
    ? await query<CategoryTerm>(
      "SELECT term, sottocategoria, product_type, features FROM category_vocabulary WHERE enabled",
    )
    : [];
  const brandRows = await query<{ brand: string }>(
    "SELECT DISTINCT brand FROM catalog_search WHERE availability = 1 AND brand IS NOT NULL",
  );
  const merchantRows = await query<{ merchant: string }>(
    "SELECT DISTINCT merchant FROM catalog_search WHERE availability = 1 AND merchant IS NOT NULL",
  );
  // Colori simili e nomi delle sfumature: ci sono solo con la pipeline aggiornata.
  const colorTables = new Set((await query<{ table_name: string }>(
    "SELECT table_name FROM information_schema.columns WHERE table_schema = current_schema() AND ((table_name = 'color_similarity' AND column_name = 'similar_colors') OR (table_name = 'catalog_search' AND column_name = 'color_names'))",
  )).map((row) => row.table_name));
  const similarRows = colorTables.has("color_similarity")
    ? await query<{ color: string; similar_colors: string[] }>("SELECT color, similar_colors FROM color_similarity WHERE enabled")
    : [];
  // Nome -> colore fondamentale piu' frequente tra i prodotti che lo hanno.
  const nameRows = colorTables.has("catalog_search")
    ? await query<{ name: string; color: string }>(
      `SELECT DISTINCT ON (name) name, color FROM (
         SELECT lower(name) AS name, COALESCE(principal_colors[1], search_colors[1]) AS color, count(*) AS n
         FROM catalog_search, unnest(color_names) AS name
         WHERE availability = 1 AND COALESCE(principal_colors[1], search_colors[1]) IS NOT NULL
         GROUP BY 1, 2) AS found
       ORDER BY name, n DESC`,
    )
    : [];
  // Stampe: albero dei soggetti e tabelle delle stampe (pipeline aggiornata).
  const printTables = await query<{ table_name: string }>(
    "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema() AND table_name IN ('print_subject_vocabulary', 'catalog_product_prints', 'catalog_print_subjects')",
  );
  const printRows = printTables.length === 3
    ? await query<PrintSubjectRow>("SELECT key, parent, synonyms FROM print_subject_vocabulary WHERE enabled ORDER BY key")
    : [];
  // Grafiche con la tecnica (stampata, ricamata, applicata): pipeline aggiornata.
  const printTechniques = printRows.length > 0 && (await query<{ n: number }>(
    "SELECT 1 AS n FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'catalog_product_prints' AND column_name = 'tecnica'",
  )).length > 0;
  const unique = (values: (string | null)[]) =>
    [...new Set(values.filter((v): v is string => Boolean(v)))].sort();
  const typesBySubcategory = new Map<string, Set<string>>();
  for (const row of rows) {
    if (!row.sottocategoria || !row.product_type) continue;
    const key = row.sottocategoria.toLowerCase();
    typesBySubcategory.set(key, (typesBySubcategory.get(key) ?? new Set()).add(row.product_type.toLowerCase()));
  }
  const typeOfSubcategory = Object.fromEntries(
    [...typesBySubcategory].filter(([, types]) => types.size === 1).map(([sub, types]) => [sub, [...types][0]]),
  );
  const value = {
    productTypes: unique(rows.map((r) => r.product_type)),
    subcategories: unique(rows.map((r) => r.sottocategoria)),
    typeOfSubcategory,
    materials: unique(materialRows.map((r) => r.material)),
    colors: unique(colorRows.map((r) => r.color)),
    features: featureRows.length ? compileVocabulary(featureRows, groups) : null,
    categories: categoryRows.length ? compileCategoryTerms(categoryRows) : null,
    brands: unique(brandRows.map((r) => r.brand)),
    merchants: unique(merchantRows.map((r) => r.merchant)),
    colorSimilar: Object.fromEntries(similarRows.map((r) => [r.color, r.similar_colors ?? []])),
    colorNames: Object.fromEntries(nameRows.map((r) => [r.name, r.color])),
    prints: printRows.length ? compilePrintTree(printRows, printTechniques) : null,
  };
  vocabulary = { value, loadedAt: Date.now() };
  return value;
}

const choice = (values: string[]): Schema =>
  values.length ? { type: Type.STRING, enum: values, nullable: true } : str;

function filterProperties(vocab: Vocabulary): Record<string, Schema> {
  return {
    ...FILTER_PROPERTIES,
    product_type: choice(vocab.productTypes),
    sottocategoria: choice(vocab.subcategories),
  };
}

function responseSchema(vocab: Vocabulary): Schema {
  const properties = filterProperties(vocab);
  // use_vectors e semantic_query per primi e obbligatori: Gemini li scrive sempre, prima
  // degli altri campi (i campi facoltativi in fondo a volte li salta).
  const top: Record<string, Schema> = {
    use_vectors: { type: Type.BOOLEAN },
    semantic_query: {
      type: Type.STRING,
      description: "Frase breve e corretta che descrive il prodotto cercato, senza errori e parole di contorno.",
    },
    ...properties,
    sub_queries: { type: Type.ARRAY, items: { type: Type.OBJECT, properties }, nullable: true },
  };
  return {
    type: Type.OBJECT,
    properties: top,
    required: ["use_vectors", "semantic_query"],
    propertyOrdering: Object.keys(top),
  };
}

const FILTER_PROPERTIES: Record<string, Schema> = {
  brand: str,
  product_type: str,
  sottocategoria: str,
  gender: str,
  age_group: str,
  color: str,
  color_logic: logic,
  color_role: { type: Type.STRING, enum: ["principale", "secondario"], nullable: true },
  secondary_color: str,
  part_colors: str,
  color_tone: { type: Type.STRING, enum: ["chiaro", "medio", "scuro"], nullable: true },
  excluded_color_tone: { type: Type.STRING, enum: ["chiaro", "medio", "scuro"], nullable: true },
  color_shade: { type: Type.STRING, enum: ["chiaro", "medio", "scuro"], nullable: true },
  size: str,
  material: str,
  material_logic: logic,
  merchant: str,
  condizione: str,
  min_price: { type: Type.NUMBER, nullable: true },
  max_price: { type: Type.NUMBER, nullable: true },
  only_on_sale: { type: Type.BOOLEAN, nullable: true },
  in_stock_only: { type: Type.BOOLEAN, nullable: true },
  search_keywords: str,
  type_terms: str,
  similar_terms: str,
  excluded_color: str,
  excluded_color_strict: { type: Type.BOOLEAN, nullable: true },
  excluded_material: str,
  excluded_product_type: str,
  excluded_sottocategoria: str,
  excluded_brand: str,
  excluded_logo_brand: str,
  excluded_gender: str,
  excluded_merchant: str,
  excluded_model: str,
  unwanted_features: str,
  required_features: str,
  styles: str,
  occasions: str,
  formality: str,
  aesthetics: str,
  conditions: str,
  occasion_nodes: str,
  occasion_confidence: { type: Type.STRING, nullable: true, enum: ["alta", "media", "bassa"] },
  other_features: str,
  print_designs: str,
  print_logic: { type: Type.STRING, enum: ["AND", "OR"], nullable: true },
  print_excluded: str,
  print_excluded_logic: { type: Type.STRING, enum: ["AND", "OR"], nullable: true },
  logo_colors: str,
  logo_technique: { type: Type.STRING, enum: ["stampata", "ricamata", "applicata", "tessuta", "impressa"], nullable: true },
  model: str,
  not_in_catalog: { type: Type.BOOLEAN, nullable: true },
  use_vectors: { type: Type.BOOLEAN, nullable: true },
  semantic_query: str,
  sort_by: str,
};

const responses = createResponseCache<Filters>();

/** C'e' una chiave Gemini? Senza, la ricerca a parole chiave e' quella normale (sviluppo). */
export function geminiConfigured(): boolean {
  return Boolean(getSetting("GEMINI_API_KEY")?.trim());
}

/** Restituisce i filtri estratti, oppure null se il modello non e' disponibile. */
export async function extractFilters(
  userQuery: string,
  chatHistory: string,
): Promise<Filters | null> {
  let vocab: Vocabulary = { productTypes: [], subcategories: [], typeOfSubcategory: {}, colors: [], materials: [], features: null };
  try {
    vocab = await catalogVocabulary();
  } catch (error) {
    console.error("Categorie del catalogo non disponibili:", String(error).slice(0, 200));
  }
  // Solo per i test: simula Gemini che non risponde (sovraccarico).
  if (getSetting("GEMINI_OUTAGE") === "1") return null;
  const prompt = buildPrompt(userQuery, chatHistory, vocab);
  // Memoria: stessa domanda (senza differenze di maiuscole e spazi), stessa cronologia e
  // stesse liste del catalogo -> stessi filtri. GEMINI_CACHE=off la spegne (valutazione).
  const useCache = getSetting("GEMINI_CACHE") !== "off";
  const key = cacheKey(MODEL, buildPrompt(normalizeQuestion(userQuery), chatHistory.trim(), vocab));
  const remembered = useCache ? responses.get(key) : undefined;
  if (remembered) return remembered;
  const maxRetries = 3;
  for (let attempt = 0; attempt < maxRetries; attempt++) {
    try {
      const response = await withFallback(getClients(), (client) => client.models.generateContent({
        model: MODEL,
        contents: prompt,
        // Temperatura 0: la stessa domanda da' sempre gli stessi filtri.
        config: { responseMimeType: "application/json", responseSchema: responseSchema(vocab), temperature: 0 },
      }));
      const parsed = JSON.parse(response.text ?? "{}");
      // Rete di sicurezza: la tipologia deve essere quella della sottocategoria nel catalogo.
      if (!parsed || typeof parsed !== "object") return null;
      const filters = withCatalogProductType(parsed as Filters, vocab.typeOfSubcategory);
      if (useCache) responses.set(key, filters);
      return filters;
    } catch (error) {
      // Sovraccarico o limite al minuto: si riprova. Limite giornaliero: inutile riprovare.
      const info = describeGeminiError(error);
      if (info.retryable && attempt < maxRetries - 1) {
        await new Promise((r) => setTimeout(r, 2000 * (attempt + 1)));
        continue;
      }
      console.error("Estrazione Gemini non riuscita:", info.text);
      return null;
    }
  }
  return null;
}

const similarAnswers = createResponseCache<{ label: string; filters: Filters; part?: string }[]>();

/**
 * Seconda chiamata, solo quando la ricerca trova pochi prodotti: domande simili a quella
 * dell'utente, ognuna con i suoi filtri gia' estratti (il clic non richiama Gemini). null se
 * Gemini non risponde: la ricerca resta valida, solo senza domande simili.
 */
export async function similarQuestions(
  question: string, chatHistory: string, vocab: Vocabulary, info: SimilarInfo,
): Promise<{ label: string; filters: Filters; part?: string }[] | null> {
  if (getSetting("GEMINI_OUTAGE") === "1" || !geminiConfigured()) return null;
  const prompt = buildSimilarPrompt(question, chatHistory, vocab, info);
  const useCache = getSetting("GEMINI_CACHE") !== "off";
  const key = cacheKey(MODEL, buildSimilarPrompt(normalizeQuestion(question), chatHistory.trim(), vocab, info));
  const remembered = useCache ? similarAnswers.get(key) : undefined;
  if (remembered) return remembered;
  const schema: Schema = {
    type: Type.OBJECT,
    properties: {
      domande: {
        type: Type.ARRAY,
        items: {
          type: Type.OBJECT,
          // Con piu' articoli (info.parts) ogni domanda dice a quale articolo si riferisce.
          properties: info.parts?.length
            ? { articolo: { type: Type.STRING }, domanda: { type: Type.STRING }, filtri: responseSchema(vocab) }
            : { domanda: { type: Type.STRING }, filtri: responseSchema(vocab) },
          required: info.parts?.length ? ["articolo", "domanda", "filtri"] : ["domanda", "filtri"],
          propertyOrdering: info.parts?.length ? ["articolo", "domanda", "filtri"] : ["domanda", "filtri"],
        },
      },
    },
    required: ["domande"],
  };
  for (let attempt = 0; attempt < 2; attempt++) {
    try {
      const response = await withFallback(getClients(), (client) => client.models.generateContent({
        model: MODEL,
        contents: prompt,
        config: { responseMimeType: "application/json", responseSchema: schema, temperature: 0 },
      }));
      const parsed = JSON.parse(response.text ?? "{}") as { domande?: { articolo?: unknown; domanda?: unknown; filtri?: unknown }[] };
      const list = (parsed.domande ?? [])
        .filter((d) => typeof d.domanda === "string" && d.domanda.trim() && d.filtri && typeof d.filtri === "object")
        .slice(0, info.max * 2)
        .map((d) => ({
          label: String(d.domanda).trim(),
          filters: withCatalogProductType(d.filtri as Filters, vocab.typeOfSubcategory),
          ...(typeof d.articolo === "string" && d.articolo.trim() ? { part: d.articolo.trim() } : {}),
        }));
      if (useCache) similarAnswers.set(key, list);
      return list;
    } catch (error) {
      const info2 = describeGeminiError(error);
      if (info2.retryable && attempt === 0) {
        await new Promise((r) => setTimeout(r, 2000));
        continue;
      }
      console.error("Domande simili Gemini non riuscite:", info2.text);
      return null;
    }
  }
  return null;
}
