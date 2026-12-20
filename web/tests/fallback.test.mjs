// Ricerca senza Gemini: nomi delle categorie dal database (qui quelli predefiniti della
// pipeline, tests/fixtures/category-vocabulary.json) e controllo "domanda capita tutta?".
import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";

import { RETRY_DELAYS_MS, withBusyRetry } from "../src/lib/busy-retry.ts";
import { compileCategoryTerms, coverage, withCategoryFromVocabulary } from "../src/lib/server/fallback.ts";
import { withExclusionsFromQuery } from "../src/lib/server/exclusions.ts";
import { compileVocabulary, withFeaturesChecked } from "../src/lib/server/features.ts";
import {
  withColorRolesFromQuery, withColorsFromQuery, withGenderFromQuery, withGenericCategory, withMaterialFromQuery,
  withModelChecked, withModelFromQuery, withModelFromTypeTerms, withPriceAndSizeFromQuery, withSubcategoryFromQuery,
  withUnwantedFeaturesChecked,
} from "../src/lib/server/search-core.ts";

const fixture = (name) => JSON.parse(fs.readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8"));
const CATEGORIES = compileCategoryTerms(fixture("category-vocabulary.json"));
const FEATURES = compileVocabulary(fixture("feature-vocabulary.json"));
// Come il catalogo di prova.
const SUBCATEGORIES = ["abiti", "ballerine", "borse", "camicie", "cappelli", "cappotti", "cardigan", "ciabatte", "cinture",
  "felpe", "giacche", "gilet", "intimo", "jeans", "magliette", "maglioni", "mocassini", "occhiali", "pantaloncini",
  "pantaloni", "polo", "portafogli", "sandali", "scarpe", "scarpe da barca", "sneakers", "stivali", "valigie", "zaini"];
const PRODUCT_TYPES = ["abbigliamento", "accessori", "scarpe"];
const MATERIALS = ["cotone", "gomma", "lana", "pelle"];
const MERCHANTS = ["zalando", "end clothing"];
const BRANDS = ["levi's", "polo ralph lauren", "timberland", "puma", "diesel"];
// Parole che compaiono nei titoli o nelle marche (le cerca il database).
const TITLE_WORDS = new Set(["diesel", "logo", "levi", "578", "timberland", "speedcat", "puma", "ralph", "lauren", "polo"]);

/** Stessa sequenza di runSearch quando Gemini non risponde. */
function fallbackSearch(query) {
  let f = { search_keywords: query, in_stock_only: true };
  f = withColorsFromQuery(query, f);
  f = withColorRolesFromQuery(query, f);
  f = withPriceAndSizeFromQuery(query, f);
  f = withUnwantedFeaturesChecked(query, f);
  f = withModelFromTypeTerms(withGenderFromQuery(query, f));
  f = withMaterialFromQuery(query, f, MATERIALS);
  f = withExclusionsFromQuery(query, f, {
    categories: CATEGORIES, brands: BRANDS, subcategories: SUBCATEGORIES, materials: MATERIALS, merchants: MERCHANTS,
  });
  f = withCategoryFromVocabulary(query, f, CATEGORIES, BRANDS);
  f = withSubcategoryFromQuery(query, f, SUBCATEGORIES);
  f = withFeaturesChecked(query, f, FEATURES);
  f = withGenericCategory(query, f, PRODUCT_TYPES);
  f = withModelFromQuery(query, f, SUBCATEGORIES);
  f = withModelChecked(query, f, SUBCATEGORIES);
  const cover = coverage(query, f, {
    categories: CATEGORIES, brands: BRANDS, subcategories: SUBCATEGORIES, productTypes: PRODUCT_TYPES,
    materials: MATERIALS, features: FEATURES, merchants: MERCHANTS,
  });
  const found = cover.catalogWords.filter((w) => TITLE_WORDS.has(w));
  return {
    filters: { ...f, search_keywords: found.length ? found.join(" ") : null },
    understood: !cover.risky && found.length === cover.catalogWords.length,
    unknown: cover.catalogWords.filter((w) => !TITLE_WORDS.has(w)),
  };
}

const pick = (filters, ...keys) => Object.fromEntries(keys.map((k) => [k, filters[k] ?? null]));

test("categorie con i loro nomi: corte, composte, sinonimi", () => {
  assert.deepEqual(pick(fallbackSearch("polo blu").filters, "sottocategoria", "color", "search_keywords"),
    { sottocategoria: "polo", color: "blu", search_keywords: null });
  assert.equal(fallbackSearch("scarpe da barca rosse").filters.sottocategoria, "scarpe da barca");
  assert.equal(fallbackSearch("giubbotto imbottito nero con cappuccio").filters.sottocategoria, "giacche");
  assert.equal(fallbackSearch("berretto di lana").filters.sottocategoria, "cappelli");
  assert.equal(fallbackSearch("pantofole").filters.sottocategoria, "ciabatte");
});

test("un nome puo' indicare una tipologia con una caratteristica", () => {
  assert.deepEqual(pick(fallbackSearch("piumino").filters, "sottocategoria", "product_type", "required_features"),
    { sottocategoria: null, product_type: "abbigliamento", required_features: "imbottito" });
  assert.deepEqual(pick(fallbackSearch("dolcevita").filters, "sottocategoria", "required_features"),
    { sottocategoria: "maglioni", required_features: "collo alto" });
  // La gomma fa parte del nome: impermeabili, non un filtro sul materiale.
  assert.deepEqual(pick(fallbackSearch("stivali di gomma").filters, "sottocategoria", "required_features", "material"),
    { sottocategoria: "stivali", required_features: "impermeabile", material: null });
});

test("le parole capite non si cercano anche nel titolo", () => {
  // Le Birkenstock Boston sono marroni ma non hanno "marroni" nel titolo.
  assert.deepEqual(pick(fallbackSearch("ciabatte marroni").filters, "sottocategoria", "color", "search_keywords"),
    { sottocategoria: "ciabatte", color: "marrone", search_keywords: null });
  assert.equal(fallbackSearch("felpa con cappuccio nera").filters.search_keywords, null);
  // Modelli e marche restano parole da cercare.
  assert.equal(fallbackSearch("Levi's 578").filters.search_keywords, "levi 578");
  assert.equal(fallbackSearch("cosa avete di Timberland").filters.search_keywords, "timberland");
});

test("una marca non e' una categoria", () => {
  const { filters } = fallbackSearch("cosa avete di Polo Ralph Lauren");
  assert.equal(filters.sottocategoria ?? null, null);
  assert.equal(filters.search_keywords, "polo ralph lauren");
});

test("domande capite tutte: risultati anche senza Gemini", () => {
  for (const q of ["felpe grigie taglia S sotto 150 euro", "mocassini marroni taglia 41", "cintura nera in pelle",
    "magliette con dettagli neri", "felpa con bianco e grigio come colori secondari", "gilet di tonalita' media",
    "magliette per niente nere", "scarpe per la pioggia", "qualcosa di elegante per un matrimonio",
    "scarpe da barca da donna", "occhiali da sole marroni con dettagli rosa", "Puma Speedcat",
    "ciabatte con colore secondario bianco"]) {
    assert.ok(fallbackSearch(q).understood, `${q}: ${fallbackSearch(q).unknown}`);
  }
});

test("domande con parole che senza Gemini non si capiscono: riprova", () => {
  for (const [q, unknown] of [["abito da sposa", ["sposa"]], ["scarpe da calcio con tacchetti", ["calcio", "tacchetti"]],
    ["outfit da montagna", ["outfit"]], ["giacca calda ma leggera", ["calda", "leggera"]]]) {
    const result = fallbackSearch(q);
    assert.equal(result.understood, false, q);
    assert.deepEqual(result.unknown, unknown, q);
  }
});

test("costruzioni che le parole chiave leggono male: riprova", () => {
  assert.equal(fallbackSearch("felpa con colore secondario bianco o nero").understood, false);
  assert.equal(fallbackSearch("scarpe e borse nere").understood, false);
  assert.equal(fallbackSearch("felpa nera").understood, true);
});

test("Gemini sovraccarico: il sito riprova da solo, poi si arrende", async () => {
  const waits = [];
  const sleep = async (ms) => { waits.push(ms); };
  let calls = 0;
  const later = await withBusyRetry(async () => ({ retry: ++calls < 3, n: calls }), sleep);
  assert.deepEqual([later.retry, later.n, waits], [false, 3, RETRY_DELAYS_MS.slice(0, 2)]);
  let busy = 0;
  const never = await withBusyRetry(async () => ({ retry: true }), sleep, () => busy++);
  assert.equal(never.retry, true);
  assert.equal(busy, RETRY_DELAYS_MS.length);
  assert.ok(RETRY_DELAYS_MS.reduce((a, b) => a + b, 0) <= 20000);
});

test("ogni cosa che si chiede si puo' escludere", () => {
  const cases = [
    ["scarpe non di pelle", { excluded_material: "pelle", product_type: "scarpe" }],
    ["maglione non di lana", { excluded_material: "lana", sottocategoria: "maglioni" }],
    ["felpe non Diesel", { excluded_brand: "diesel", sottocategoria: "felpe", search_keywords: null }],
    ["scarpe che non siano sneakers", { excluded_sottocategoria: "sneakers", product_type: "scarpe" }],
    ["ciabatte non nere ne marroni", { excluded_color: "nero, marrone", sottocategoria: "ciabatte" }],
    ["felpa non da donna", { excluded_gender: "donna", gender: null }],
    ["giacca nera ma non di pelle", { color: "nero", excluded_material: "pelle", sottocategoria: "giacche" }],
    ["felpe non su Zalando", { excluded_merchant: "zalando" }],
    ["borsa non nera e senza zip", { excluded_color: "nero", excluded_features: "zip" }],
    ["capi non estivi", { excluded_features: "estivo" }],
    ["giacca non elegante", { excluded_styles: "elegante" }],
    ["giacca non imbottita", { excluded_features: "imbottito" }],
  ];
  for (const [q, expected] of cases) {
    const result = fallbackSearch(q);
    assert.deepEqual(pick(result.filters, ...Object.keys(expected)), expected, q);
    assert.ok(result.understood, `${q}: ${result.unknown}`);
  }
  // Una marca esclusa non diventa la categoria con lo stesso nome.
  assert.deepEqual(pick(fallbackSearch("magliette ma non Polo Ralph Lauren").filters, "excluded_brand", "sottocategoria"),
    { excluded_brand: "polo ralph lauren", sottocategoria: "magliette" });
});

test("negazioni che nessun filtro puo' escludere: riprova", () => {
  // Cercarle o ignorarle mostrerebbe proprio quello che l'utente non vuole.
  for (const q of ["felpa senza scritte", "cappotto non lungo"]) assert.equal(fallbackSearch(q).understood, false, q);
  assert.equal(fallbackSearch("felpa senza scritte").filters.search_keywords ?? null, null);
  // "senza logo" ora ha il suo filtro (caratteristica "con logo" esclusa).
  assert.equal(fallbackSearch("felpa senza logo").understood, true);
});

test("con Gemini: un valore escluso non resta tra quelli voluti e vale per ogni voce", async () => {
  const { withSharedFiltersInSubQueries } = await import("../src/lib/server/search-core.ts");
  const ctx = { categories: CATEGORIES, brands: BRANDS, subcategories: SUBCATEGORIES, materials: MATERIALS, merchants: MERCHANTS };
  // Gemini ha capito male: marca e parola da cercare "diesel" per "felpe non Diesel".
  const fixed = withExclusionsFromQuery("felpe non Diesel", { brand: "Diesel", search_keywords: "diesel" }, ctx);
  assert.deepEqual(pick(fixed, "brand", "excluded_brand", "search_keywords"),
    { brand: null, excluded_brand: "diesel", search_keywords: null });
  // "Una giacca e delle scarpe, niente di nero": il nero escluso vale per entrambe.
  const shared = withSharedFiltersInSubQueries(withExclusionsFromQuery("una giacca e delle scarpe non nere",
    { sub_queries: [{ sottocategoria: "giacche" }, { product_type: "scarpe" }] }, ctx));
  assert.deepEqual(shared.sub_queries.map((sub) => sub.excluded_color), ["nero", "nero"]);
});

// Gemini configurato ma non risponde: risultati solo per le domande semplici.
import { simpleQuestion } from "../src/lib/server/fallback.ts";
import { compilePrintTree } from "../src/lib/server/prints.ts";

const PRINTS = compilePrintTree(fixture("print-subjects.json"));
function simple(query) {
  const { filters } = fallbackSearch(query);
  return simpleQuestion(query, filters, {
    categories: CATEGORIES, brands: [...BRANDS, "nike"], subcategories: SUBCATEGORIES, productTypes: PRODUCT_TYPES,
    materials: MATERIALS, features: FEATURES, merchants: MERCHANTS, prints: PRINTS,
  });
}

test("domande semplici senza Gemini: tipo di capo, un colore, taglia, prezzo, genere, marca", () => {
  for (const q of ["felpa nera", "felpe grigie taglia S sotto 150 euro", "mocassini marroni taglia 41",
    "scarpe da barca da donna", "sneakers Nike", "cerco una felpa blu scuro da uomo", "pantofole",
    "jeans Levi's taglia 32", "Timberland", "felpa bordeaux", "magliette bianche fino a 30 euro"]) {
    assert.ok(simple(q).simple, `${q}: ${simple(q).reason}`);
  }
});

test("domande non semplici senza Gemini: subito il messaggio, mai risultati a rischio", () => {
  for (const [q, reason] of [
    ["felpa non nera", "negazione"], ["felpa senza cappuccio", "negazione"], ["magliette tranne quelle bianche", "negazione"],
    ["felpa con logo bianco", "logo"], ["maglietta con un cavallo", "stampa"], ["felpa con cappuccio", "caratteristica"],
    ["cintura nera in pelle", "materiale"], ["scarpe e borse nere", "categorie"], ["felpa nera o blu", "colori"],
    ["felpa nera con dettagli bianchi", "colori"], ["giacca calda ma leggera", "parola"], ["abito da sposa", "parola"],
    ["qualcosa di elegante per un matrimonio", "caratteristica"], ["Levi's 578", "parola"], ["felpa in saldo", "parola"],
  ]) {
    const result = simple(q);
    assert.equal(result.simple, false, q);
    // "con" introduce sempre un dettaglio (cappuccio, disegno, logo): basta lui per fermarsi.
    assert.ok(result.reason.includes(reason) || result.reason === 'parola "con"', `${q}: ${result.reason}`);
  }
});
