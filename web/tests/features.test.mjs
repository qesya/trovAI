// Caratteristiche e stili dalla lista del database (qui la lista predefinita della
// pipeline, tests/fixtures/feature-vocabulary.json). Moduli puri.
import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";

import { buildCatalogQuery, buildStyleQuery, styleMatches } from "../src/lib/server/catalog-query.ts";
import {
  cleanKeys, compileVocabulary, featureLabel, termRegex, withFeaturesChecked, withFeaturesFromQuery,
} from "../src/lib/server/features.ts";
import { fuseWithSimilarity, queryAndRank } from "../src/lib/server/search-core.ts";
import { scoreQuery } from "../scripts/eval/metrics.mjs";

const VOCAB = compileVocabulary(JSON.parse(fs.readFileSync(new URL("./fixtures/feature-vocabulary.json", import.meta.url), "utf8")));
const pick = (filters, ...keys) => Object.fromEntries(keys.map((k) => [k, filters[k] ?? null]));
const read = (q, filters = {}) => withFeaturesFromQuery(q, filters, VOCAB);

test("sintassi dei termini uguale alla pipeline", () => {
  assert.equal(termRegex("resistent* all'acqua"), "resistent[a-z0-9]* all acqua");
  assert.equal(termRegex("GORE-TEX"), "gore tex");
});

test("ogni caratteristica, detta in modi diversi, anche senza Gemini", () => {
  const cases = {
    impermeabile: ["scarpe per la pioggia", "giacca impermeabilizzata", "scarpe waterproof", "scarpe Gore-Tex",
      "stivali resistenti all'acqua", "giubbotto idrorepellente", "sneakers a prova d'acqua", "per quando piove"],
    antivento: ["giacca windproof", "giubbotto resistente al vento", "per le giornate ventose"],
    imbottito: ["giacca imbottita", "gilet ovattato", "bomber padded"],
    trapuntato: ["gilet trapuntato", "borsa quilted", "giacca matelasse"],
    termico: ["maglia termica", "guanti isolanti"],
    traspirante: ["scarpe traspiranti", "scarpe che lasciano respirare il piede"],
    zip: ["felpa con zip", "felpa con la cerniera", "giacca con chiusura lampo"],
    cappuccio: ["felpa col cappuccio", "hoodie nera"],
    lacci: ["scarpe con i lacci", "scarpe stringate"],
    "collo alto": ["maglione a collo alto"],
    "a righe": ["maglia a righe", "camicia rigata"],
  };
  for (const [feature, questions] of Object.entries(cases)) {
    for (const q of questions) assert.equal(read(q).required_features, feature, q);
  }
  // Richieste vaghe: nessun filtro (decidono l'ordine parole e vettori).
  assert.equal(read("giacca calda ma leggera").required_features, null);
  // Valori di Gemini: solo quelli della lista.
  assert.equal(read("scarpe", { required_features: "impermeabile, magica" }).required_features, "impermeabile");
});

test("negazioni: esclusioni, per caratteristiche e stili", () => {
  for (const [q, feature] of [["giacca non imbottita", "imbottito"], ["giubbotto senza imbottitura", "imbottito"],
    ["felpa senza zip", "zip"], ["scarpe senza lacci", "lacci"], ["scarpe non impermeabili", "impermeabile"]]) {
    assert.deepEqual(pick(read(q), "required_features", "excluded_features"), { required_features: null, excluded_features: feature }, q);
  }
  assert.equal(read("scarpe non sportive").excluded_styles, "sportivo");
  // Richiesta ed esclusione insieme.
  assert.deepEqual(pick(read("giacca impermeabile ma non imbottita"), "required_features", "excluded_features"),
    { required_features: "impermeabile", excluded_features: "imbottito" });
  // Gemini mette la caratteristica negata tra le indesiderate: diventa un filtro sulla colonna.
  const fromGemini = read("giacca nera non imbottita senza frange", {
    unwanted_features: "imbottitura, frange", search_keywords: "giacca non imbottita",
  });
  assert.deepEqual(pick(fromGemini, "excluded_features", "unwanted_features", "search_keywords"),
    { excluded_features: "imbottito", unwanted_features: "frange", search_keywords: "giacca" });
  // "ricami" ora e' nella lista (decorazioni): anche la sua negazione diventa un filtro.
  assert.equal(read("giacca senza ricami").excluded_features, "ricamato");
  // "bottoni" ora e' nella lista: anche la sua negazione diventa un filtro.
  assert.equal(read("giacca senza bottoni").excluded_features, "bottoni");
});

test("stili: richiesti, simili e stagioni", () => {
  assert.deepEqual(pick(read("qualcosa di elegante per un matrimonio"), "styles", "similar_styles"),
    { styles: "elegante", similar_styles: null });
  assert.deepEqual(pick(read("outfit da montagna"), "styles", "similar_styles"), { styles: "outdoor", similar_styles: "sportivo" });
  // Uno scopo ("per fare palestra") e' lo stile sportivo; escono anche gli stili molto simili.
  assert.deepEqual(pick(read("qualcosa per fare palestra"), "styles", "similar_styles"),
    { styles: "sportivo", similar_styles: "outdoor, streetwear" });
  // Uno stile simile escluso non rientra.
  assert.deepEqual(pick(read("qualcosa di sportivo ma non streetwear"), "styles", "similar_styles", "excluded_styles"),
    { styles: "sportivo", similar_styles: "outdoor", excluded_styles: "streetwear" });
  // Le stagioni sono caratteristiche: solo i capi estivi, non anche quelli di mezza stagione.
  assert.deepEqual(pick(read("vestiti per l'estate"), "required_features", "styles", "similar_styles"),
    { required_features: "estivo", styles: null, similar_styles: null });
  assert.deepEqual(pick(read("giacca non invernale"), "excluded_features"), { excluded_features: "invernale" });
  assert.deepEqual(pick(read("qualcosa per la primavera"), "required_features"), { required_features: "primaverile" });
  // Con piu' articoli lo stile della frase vale per tutti; le caratteristiche restano dove le mette Gemini.
  const multi = withFeaturesChecked("outfit elegante con scarpe con lacci", {
    sub_queries: [{ sottocategoria: "camicie" }, { sottocategoria: "mocassini", required_features: "lacci" }],
  }, VOCAB);
  assert.deepEqual(multi.sub_queries.map((s) => pick(s, "styles", "required_features")), [
    { styles: "elegante", required_features: null },
    { styles: "elegante", required_features: "lacci" },
  ]);
});

test("caratteristiche fuori lista: ordinano e restano da registrare", () => {
  const filters = read("giacca con porta badge e zip", { other_features: "porta badge, zip" });
  assert.deepEqual(pick(filters, "required_features", "other_features"), { required_features: "zip", other_features: "porta badge" });
  assert.match(filters.similar_terms, /porta badge/);
});

test("le parole della caratteristica non filtrano il testo", () => {
  const filters = read("scarpe impermeabili per la pioggia", {
    search_keywords: "scarpe impermeabili pioggia",
    type_terms: "stivali da pioggia, galosce",
    similar_terms: "gomma",
  });
  assert.deepEqual(pick(filters, "required_features", "search_keywords", "type_terms", "similar_terms"), {
    required_features: "impermeabile", search_keywords: "scarpe", type_terms: "galosce", similar_terms: "gomma, stivali da pioggia",
  });
});

test("catalogo senza lista o senza colonne: nessun filtro, nessun errore", () => {
  const off = withFeaturesChecked("giacca non imbottita", {
    required_features: "impermeabile", unwanted_features: "imbottitura", other_features: "bottoni",
    sub_queries: [{ styles: "elegante" }],
  }, null);
  assert.deepEqual(pick(off, "required_features", "excluded_features", "unwanted_features", "similar_terms"),
    { required_features: null, excluded_features: null, unwanted_features: "imbottitura", similar_terms: "bottoni" });
  assert.equal(off.sub_queries[0].styles, null);
});

test("filtri SQL su caratteristiche e stili", () => {
  const { sql, params } = buildCatalogQuery({
    required_features: "impermeabile", excluded_features: "imbottito",
    styles: "sportivo", similar_styles: "outdoor", excluded_styles: "streetwear",
  }, 30, 0);
  assert.match(sql, /features @> ARRAY\[\?\]::text\[\]/);
  assert.match(sql, /NOT \(features && ARRAY\[\?\]::text\[\]\)/);
  assert.match(sql, /styles && ARRAY\[\?, \?\]::text\[\]/);
  assert.match(sql, /NOT \(styles && ARRAY\[\?\]::text\[\]\)/);
  for (const value of ["impermeabile", "imbottito", "sportivo", "outdoor", "streetwear"]) assert.ok(params.includes(value));
  assert.doesNotMatch(buildCatalogQuery({ product_type: "scarpe" }, 30, 0).sql, /features|styles/);
  assert.match(buildStyleQuery([1, 2]).sql, /SELECT id, styles FROM catalog_search/);
});

test("etichette e valori puliti", () => {
  assert.equal(cleanKeys("Zip, impermeabile, elegante", VOCAB, "caratteristica"), "impermeabile, zip");
  assert.equal(featureLabel("impermeabile, zip", VOCAB), "impermeabile e con zip");
});

// Catalogo finto: ogni query filtra per tipologia, colore, caratteristiche e stili.
const ROWS = [
  { id: 1, title: "Sneakers Guide TR GTX", search_colors: ["blu"], features: ["impermeabile", "lacci"], styles: ["sportivo"] },
  { id: 2, title: "Stivale Downpour", search_colors: ["nero"], features: ["impermeabile"], styles: [] },
  { id: 3, title: "Mocassini Aven", search_colors: ["rosso"], features: [], styles: ["elegante"] },
  { id: 4, title: "Ballerine Bumi", search_colors: ["rosso"], features: [], styles: ["elegante", "sportivo"] },
  { id: 5, title: "Sneakers Speedcat", search_colors: ["rosso"], features: ["lacci"], styles: ["sportivo"] },
  { id: 6, title: "Scarpe Trail", search_colors: ["verde"], features: ["lacci"], styles: ["outdoor"] },
].map((row) => ({ sku: `s${row.id}`, description: "", product_type: "scarpe", sottocategoria: null, price: 50,
  sale_price: null, visual_colors: [], uncertain_colors: [], disputed_colors: [], ...row }));

const list = (value) => (value ?? "").split(",").map((f) => f.trim()).filter(Boolean);
async function fakeQuery(filters) {
  return ROWS.filter((row) =>
    (!filters.color || row.search_colors.includes(filters.color)) &&
    list(filters.required_features).every((f) => row.features.includes(f)) &&
    !list(filters.excluded_features).some((f) => row.features.includes(f)) &&
    (!filters.styles || [...list(filters.styles), ...list(filters.similar_styles)].some((s) => row.styles.includes(s))) &&
    !list(filters.excluded_styles).some((s) => row.styles.includes(s)));
}
const ids = (ranked) => ranked.items.map((i) => i.row.id).sort();

test("caratteristiche: filtro ed esclusione, mai alternative senza la caratteristica", async () => {
  assert.deepEqual(ids(await queryAndRank({ required_features: "impermeabile" }, 30, fakeQuery)), [1, 2]);
  assert.deepEqual(ids(await queryAndRank({ excluded_features: "lacci" }, 30, fakeQuery)), [2, 3, 4]);
  // Nessuna rossa impermeabile: nessun risultato (le domande simili le propone Gemini).
  assert.deepEqual(ids(await queryAndRank({ color: "rosso", required_features: "impermeabile" }, 30, fakeQuery)), []);
});

test("stile: solo chi ha quello stile o uno molto simile, prima lo stile esatto", async () => {
  const elegant = await queryAndRank(read("scarpe eleganti", {}), 30, fakeQuery);
  // Senza stile (2) o solo sportive (1, 5, 6): fuori.
  assert.deepEqual(ids(elegant), [3, 4]);
  const sporty = await queryAndRank(read("scarpe per la palestra", {}), 30, fakeQuery);
  assert.deepEqual(ids(sporty), [1, 4, 5, 6]);                     // la trail (outdoor) e' uno stile simile
  const ordered = fuseWithSimilarity(sporty.items, styleMatches(ROWS, ["sportivo"]));
  assert.equal(ordered.at(-1).row.id, 6);                           // lo stile simile dopo quello esatto
  // Nessun prodotto con lo stile chiesto: nessun risultato.
  assert.deepEqual(ids(await queryAndRank({ ...read("scarpe eleganti", {}), color: "verde" }, 30, fakeQuery)), []);
});

test("valutazione: le alternative dichiarate contano come 'non c'e''", () => {
  const impossible = { id: "I", type: "impossibili", expected: [] };
  assert.equal(scoreQuery(impossible, ["a", "b"], true).saysNone, true);
  assert.equal(scoreQuery(impossible, ["a", "b"]).saysNone, false);
});


test("caratteristiche viste solo in foto: dopo quelle del negozio, con un avviso", async () => {
  const { featureSureLevel, photoFeatureNote } = await import("../src/lib/server/features.ts");
  assert.equal(featureSureLevel({ impermeabile: "alta" }, ["impermeabile"]), 2);
  assert.equal(featureSureLevel({ impermeabile: "buona" }, ["impermeabile"]), 1);
  assert.equal(featureSureLevel({ impermeabile: "media", zip: "alta" }, ["impermeabile", "zip"]), 0);
  assert.equal(featureSureLevel(null, ["impermeabile"]), 2, "catalogo vecchio: nessun dato, nessuna penalita'");
  assert.equal(featureSureLevel({ impermeabile: "media" }, []), 2);
  const vocab = VOCAB;
  assert.equal(photoFeatureNote([{ impermeabile: "alta" }, { impermeabile: "buona" }], ["impermeabile", "zip"], vocab),
    "Per alcuni articoli \"impermeabile\" lo riconosciamo solo dalla foto: il negozio non lo dichiara. " +
    "Li trovi dopo quelli dichiarati dal negozio, controlla la scheda prima di acquistare.");
  assert.match(photoFeatureNote([{ impermeabile: "media" }], ["impermeabile"], vocab), /^Per questi articoli/);
  assert.equal(photoFeatureNote([{ impermeabile: "alta" }], ["impermeabile"], vocab), undefined);
  // La colonna si legge solo se c'e'.
  assert.match(buildCatalogQuery({}, 5, 0, { featureConfidence: true }).sql, / feature_confidence\b/);
  assert.match(buildCatalogQuery({}, 5, 0, {}).sql, /'\{\}'::jsonb AS feature_confidence/);
});

test("logo del marchio: piccolo, grande, qualsiasi o nessuno, e mai una stampa", () => {
  assert.equal(read("felpe Diesel con logo").required_features, "con logo");
  assert.equal(read("felpa logata").required_features, "con logo");
  // La voce piu' precisa basta: logo grande comprende gia' "con logo".
  assert.equal(read("felpe con logo grande").required_features, "logo grande");
  assert.equal(read("maglietta con il maxi logo").required_features, "logo grande");
  assert.equal(read("felpa con piccolo logo").required_features, "logo piccolo");
  assert.equal(read("t-shirt con logo piccolo").required_features, "logo piccolo");
  // "senza logo" toglie tutti i loghi (nel catalogo chi ha un logo piccolo o grande ha anche con logo).
  assert.deepEqual(pick(read("felpa nera senza logo"), "required_features", "excluded_features"),
    { required_features: null, excluded_features: "con logo" });
  // "senza logo grande" toglie solo quelli grandi.
  assert.deepEqual(pick(read("felpa senza logo grande"), "required_features", "excluded_features"),
    { required_features: null, excluded_features: "logo grande" });
  // Il logo non e' una stampa.
  assert.equal(read("felpa con logo stampato").required_features, "con logo");
  assert.equal(read("felpa con piccolo logo stampato").required_features, "logo piccolo");
  assert.equal(read("felpa con stampa").required_features, "con stampa");
  assert.equal(VOCAB.byKey.get("con logo").contiene.join(", "), "logo piccolo, logo standard, logo grande");
  assert.equal(read("felpa con logo medio").required_features, "logo standard");
  assert.equal(read("felpa con il logo normale").required_features, "logo standard");
});
