// Fase 1 (vettori a 0): domande tipiche, tradotte nei filtri che Gemini deve produrre,
// contro i 20 prodotti reali dell'ambiente di prova. Controlla cosa compare e in che
// ordine con i soli filtri SQL, i ripieghi e l'ordinamento per parole e attributi.
import assert from "node:assert/strict";
import fs from "node:fs";
import { after, before, test } from "node:test";

import pg from "pg";

import { buildCatalogQuery, buildSimilarityQuery, EMBEDDING_DIMENSIONS } from "../src/lib/server/catalog-query.ts";
import { compileCategoryTerms, withTypeTermsFromVocabulary } from "../src/lib/server/categories.ts";
import {
  keywordFallback, queryAndRank, queryFilters, withCatalogProductType, withColorsFromQuery, withinOneLetter, withModelChecked, withPriceAndSizeFromQuery,
  withSubcategoryFromQuery, withUnwantedFeaturesChecked, withModelFromTypeTerms, withModelFromQuery,
  withColorRolesFromQuery,
} from "../src/lib/server/search-core.ts";

const url = process.env.TROVAI_TEST_DATABASE_URL;
const client = url ? new pg.Client({ connectionString: url }) : null;
const products = JSON.parse(fs.readFileSync(new URL("./fixtures/catalog-20.json", import.meta.url), "utf8"));

before(async () => {
  if (!client) return;
  await client.connect();
  await client.query(`CREATE TEMP TABLE catalog_search (
    id int, sku text, title text, description text, brand text, product_type text, sottocategoria text,
    gender text, age_group text, color text, size text, material text, price numeric, sale_price numeric,
    availability int, condizione text, merchant text, image_link text, merchant_deep_link text,
    advertiser_id int, merchant_product_id text, aw_deep_link text, currency text, source text,
    source_updated_at timestamptz, search_colors text[], visual_colors text[], visual_gender_hint text, shade text, color_name text, uncertain_colors text[], disputed_colors text[], color_names text[])`);
  await client.query("INSERT INTO catalog_search SELECT * FROM json_populate_recordset(null::catalog_search, $1)",
    [JSON.stringify(products)]);
});

after(async () => { if (client) await client.end(); });

async function runQuery(filters, limit, offset) {
  const { sql, params } = buildCatalogQuery(filters, limit, offset, { colorNames: true });
  let index = 0;
  return (await client.query(sql.replace(/\?/g, () => `$${++index}`), params)).rows;
}

/** Id dei prodotti nell'ordine mostrato all'utente. */
async function search(question, filters) {
  const ranked = await queryAndRank(withColorsFromQuery(question, filters), 30, runQuery);
  return { ids: ranked.items.map((item) => item.row.id), ...ranked };
}

/** Modifiche ai prodotti (es. colore del negozio), solo per la durata di un test. */
async function withUpdates(updates, fn) {
  await client.query("BEGIN");
  try {
    for (const [id, values] of Object.entries(updates)) {
      for (const [column, value] of Object.entries(values)) {
        await client.query(`UPDATE catalog_search SET ${column} = $1 WHERE id = $2`, [value, Number(id)]);
      }
    }
    await fn();
  } finally {
    await client.query("ROLLBACK");
  }
}

/** Sfumature lette dalla foto, solo per la durata di un test. */
async function withShades(shades, fn) {
  await client.query("BEGIN");
  try {
    for (const [id, shade] of Object.entries(shades)) {
      await client.query("UPDATE catalog_search SET shade = $1 WHERE id = $2", [shade, Number(id)]);
    }
    await fn();
  } finally {
    await client.query("ROLLBACK");
  }
}

const options = { skip: !url && "TROVAI_TEST_DATABASE_URL non impostata" };
const sorted = (ids) => [...ids].sort((a, b) => a - b);

test("colore: ciabatte marroni, anche se Gemini dimentica il colore", options, async () => {
  const withColor = await search("ciabatte marroni", { product_type: "scarpe", sottocategoria: "ciabatte", color: "marrone" });
  assert.deepEqual(sorted(withColor.ids), [1007, 1013, 1015]);
  const forgotten = await search("ciabatte marroni", { product_type: "scarpe", sottocategoria: "ciabatte" });
  assert.deepEqual(forgotten.ids, withColor.ids);
});

test("colore solo dalla foto: la Boston rosa esce per 'rosa', non per 'marrone'", options, async () => {
  assert.deepEqual((await search("ciabatte rosa", { sottocategoria: "ciabatte", color: "rosa" })).ids, [1014]);
});

test("colore escluso: ciabatte non nere", options, async () => {
  const { ids } = await search("ciabatte non nere", { sottocategoria: "ciabatte", excluded_color: "nero" });
  assert.deepEqual(sorted(ids), [1007, 1013, 1014, 1015]);
});

test("colore escluso messo da Gemini tra le caratteristiche: non scarta la Mule con il passante nero", options, async () => {
  for (const unwanted of ["nero", "nere", "nero, nere"]) {
    const { ids } = await search("ciabatte che non siano nere", { sottocategoria: "ciabatte", excluded_color: "nero", unwanted_features: unwanted });
    assert.deepEqual(sorted(ids), [1007, 1013, 1014, 1015]);
  }
  const onlyFeature = await search("ciabatte non nere", { sottocategoria: "ciabatte", unwanted_features: "nere" });
  assert.deepEqual(sorted(onlyFeature.ids), [1007, 1013, 1014, 1015]);
});

test("esclusione categorica: per niente nere -> fuori anche la Mule con il passante nero", options, async () => {
  const strict = await search("ciabatte per niente nere", { sottocategoria: "ciabatte", excluded_color: "nero", excluded_color_strict: true });
  assert.deepEqual(sorted(strict.ids), [1013, 1014, 1015]);
  // Gemini dimentica l'enfasi: la riconosce la domanda.
  const forgotten = await search("ciabatte che non abbiano neanche un dettaglio nero", { sottocategoria: "ciabatte", excluded_color: "nero" });
  assert.deepEqual(sorted(forgotten.ids), [1013, 1014, 1015]);
  // Senza Gemini.
  const fallback = await search("ciabatte assolutamente non nere", { search_keywords: "ciabatte assolutamente non nere", in_stock_only: true });
  assert.deepEqual(sorted(fallback.ids), [1013, 1014, 1015]);
  // Semplice esclusione: conta solo il colore del prodotto.
  const simple = await search("ciabatte non nere", { sottocategoria: "ciabatte", excluded_color: "nero", excluded_color_strict: false });
  assert.deepEqual(sorted(simple.ids), [1007, 1013, 1014, 1015]);
});

test("esclusione categorica: conta anche il colore secondario visto nella foto", options, async () => {
  const simple = await search("ciabatte non marroni", { sottocategoria: "ciabatte", excluded_color: "marrone" });
  assert.deepEqual(sorted(simple.ids), [1010, 1014]);
  const strict = await search("ciabatte senza nessuna parte marrone", { sottocategoria: "ciabatte", excluded_color: "marrone", excluded_color_strict: true });
  assert.deepEqual(strict.ids, []);
  const bags = await search("zaini per niente gialli", { sottocategoria: "zaini", excluded_color: "giallo", excluded_color_strict: true });
  assert.deepEqual(sorted(bags.ids), [1017, 1020]);
});

test("Gemini scambia un colore negato per un colore voluto: la domanda lo corregge", options, async () => {
  const question = "ciabatte senza nessuna parte marrone";
  const wrong = await search(question, { sottocategoria: "ciabatte", color: "marrone" });
  assert.deepEqual(wrong.ids, []);
  const fallback = await search(question, { search_keywords: question, in_stock_only: true });
  assert.deepEqual(fallback.ids, []);
  const blackOk = await search("ciabatte senza nessuna parte nera", { sottocategoria: "ciabatte", color: "nero" });
  assert.deepEqual(sorted(blackOk.ids), [1013, 1014, 1015]);
});

test("caratteristica di piu' parole con un colore resta una caratteristica", options, async () => {
  const { ids } = await search("ciabatte senza passante nero", { sottocategoria: "ciabatte", unwanted_features: "passante in tessuto nero" });
  assert.ok(!ids.includes(1007));
  assert.ok(ids.includes(1010));
});

test("colore ambiguo: i chino escono sia per beige sia per verde", options, async () => {
  assert.deepEqual((await search("pantaloni beige", { sottocategoria: "pantaloni", color: "beige" })).ids, [1004]);
  assert.deepEqual((await search("pantaloni verdi", { sottocategoria: "pantaloni", color: "verde" })).ids, [1004]);
});

test("colori scuri: prima i colori sempre scuri, poi quelli che possono esserlo", options, async () => {
  const { ids, items } = await search("pantaloni scuri", { sottocategoria: "pantaloni", color_tone: "scuro" });
  assert.deepEqual(sorted(ids), [1002, 1003, 1004]);
  // Neri e verde scuro (sfumatura dalla foto) prima; i jeans grigi senza sfumatura dopo.
  assert.deepEqual(sorted(ids.slice(0, 2)), [1003, 1004]);
  assert.equal(ids[2], 1002);
  assert.ok(items[1].score > items[2].score);
});

test("Gemini elenca da solo i colori scuri: vale il tono, con i grigi", options, async () => {
  for (const color of ["nero, verde", "nero, blu, marrone, verde"]) {
    const { ids } = await search("pantaloni scuri", { sottocategoria: "pantaloni", color, color_logic: "OR" });
    assert.deepEqual(sorted(ids), [1002, 1003, 1004]);
    assert.equal(ids[0], 1003);
  }
  // Un colore di moda nominato insieme al tono resta un colore preciso.
  const named = await search("pantaloni navy scuri", { sottocategoria: "pantaloni", color: "blu" });
  assert.deepEqual(named.ids, []);
});

test("Gemini mette la sottocategoria tra i tipi precisi: i jeans restano tra i pantaloni", options, async () => {
  const { ids } = await search("pantaloni scuri", {
    product_type: "abbigliamento", sottocategoria: "pantaloni", type_terms: "pantalone, pantaloni, trousers, pants", color_tone: "scuro",
  });
  assert.deepEqual(sorted(ids), [1002, 1003, 1004]);
  assert.equal(ids[0], 1003);
  // Un tipo davvero piu' preciso resta un filtro: nessuna ciabatta si chiama zoccolo.
  const clogs = await search("zoccoli", { sottocategoria: "ciabatte", type_terms: "zoccolo, zoccoli, clog", similar_terms: "sughero" });
  assert.deepEqual(clogs.ids, []);
});

test("colori chiari: conta l'etichetta della tonalita' (marrone chiaro si', medio e scuro no)", options, async () => {
  // Vale solo l'etichetta della tonalita': chiaro. Niente tonalita' medie ne' "forse chiari".
  const { ids } = await search("ciabatte chiare", { sottocategoria: "ciabatte", color_tone: "chiaro" });
  assert.deepEqual(ids, [1013]);
  const anything = await search("qualcosa dai colori chiari", { color_tone: "chiaro" });
  assert.deepEqual(sorted(anything.ids), [1013, 1016]);
});

test("colori chiari o scuri senza Gemini, e colore preciso che vince sul tono", options, async () => {
  const fallback = await search("zaini scuri", { search_keywords: "zaini scuri", in_stock_only: true });
  assert.deepEqual(sorted(fallback.ids), [1017, 1019, 1020]);
  const precise = await search("pantaloni verde scuro", { sottocategoria: "pantaloni", color: "verde", color_tone: "scuro" });
  assert.deepEqual(precise.ids, [1004]);
});

test("piu' colori insieme: conta anche il colore secondario visto nella foto", options, async () => {
  const { ids } = await search("zaino nero e giallo", { sottocategoria: "zaini", color: "nero, giallo", color_logic: "AND" });
  assert.deepEqual(ids, [1019]);
});

test("taglia esatta e taglia unica", options, async () => {
  assert.deepEqual((await search("sneakers taglia 45", { sottocategoria: "sneakers", size: "45" })).ids, [1008]);
  assert.deepEqual((await search("sneakers taglia 44", { sottocategoria: "sneakers", size: "44" })).ids, []);
  const bags = await search("zaino taglia unica", { sottocategoria: "zaini", size: "taglia unica" });
  assert.deepEqual(sorted(bags.ids), [1017, 1019, 1020]);
});

test("prezzo massimo", options, async () => {
  assert.deepEqual(sorted((await search("zaini sotto i 200 euro", { sottocategoria: "zaini", max_price: 200 })).ids), [1017, 1020]);
  assert.deepEqual((await search("regalo sotto 100 euro", { max_price: 100 })).ids, [1007]);
});

test("i jeans sono anche pantaloni, con lo stesso punteggio di categoria", options, async () => {
  const { items } = await search("pantaloni", { sottocategoria: "pantaloni" });
  assert.deepEqual(sorted(items.map((i) => i.row.id)), [1002, 1003, 1004]);
  assert.equal(new Set(items.map((i) => i.score)).size, 1);
});

test("materiale dichiarato e materiale non indicato dal negozio", options, async () => {
  assert.deepEqual((await search("ciabatte in pelle", { sottocategoria: "ciabatte", material: "pelle" })).ids, [1015]);
  // Materiale non indicato dal negozio (e senza lettura della foto): non esce, mai senza etichetta.
  assert.deepEqual((await search("felpa in cotone", { sottocategoria: "felpe", material: "cotone" })).ids, []);
  assert.deepEqual((await search("giacca non in pelle", { sottocategoria: "giacche", excluded_material: "pelle" })).ids, []);
});

test("tipo preciso assente: nessun risultato, mai la sottocategoria intera", options, async () => {
  const clogs = await search("zoccoli", {
    product_type: "scarpe", sottocategoria: "ciabatte", type_terms: "zoccolo, zoccoli, clog", similar_terms: "sughero, chiuso, fibbia",
  });
  assert.deepEqual(clogs.ids, []);
  const down = await search("piumino", {
    product_type: "abbigliamento", sottocategoria: "giacche", type_terms: "piumino", similar_terms: "imbottito, trapuntato",
  });
  assert.deepEqual(down.ids, []);
});

test("marca e marca con colore", options, async () => {
  assert.deepEqual(sorted((await search("birkenstock", { brand: "birkenstock" })).ids), [1013, 1014, 1015]);
  const ugg = await search("scarpe ugg nere", { brand: "ugg", product_type: "scarpe", color: "nero" });
  assert.deepEqual(sorted(ugg.ids), [1010, 1012]);
});

test("parole di stile: ordinano dentro la categoria", options, async () => {
  const { ids } = await search("zaino con stampa squalo", { sottocategoria: "zaini", search_keywords: "squalo stampa" });
  assert.equal(ids[0], 1020);
});

test("caratteristica non voluta: scarpe senza lacci", options, async () => {
  const { ids } = await search("scarpe senza lacci", { product_type: "scarpe", unwanted_features: "lacci" });
  assert.ok(!ids.includes(1011) && !ids.includes(1012));
  assert.ok(ids.includes(1013));
});

test("genere richiesto: i prodotti senza genere restano visibili", options, async () => {
  const { ids } = await search("ciabatte da donna", { sottocategoria: "ciabatte", gender: "donna" });
  assert.deepEqual(sorted(ids), [1007, 1010, 1013, 1014, 1015]);
});

test("senza Gemini (solo parole chiave): le parole vuote non allargano la ricerca", options, async () => {
  const fallback = (q) => search(q, { search_keywords: q, in_stock_only: true });
  assert.deepEqual((await fallback("felpa con cappuccio")).ids, [1001]);
  assert.deepEqual((await fallback("vorrei una felpa senza cappuccio")).ids, [1001]);
  assert.deepEqual(sorted((await fallback("cerco delle ciabatte per la casa")).ids), [1007, 1010, 1013, 1014, 1015]);
  assert.equal((await fallback("zaino con gli squali")).ids[0], 1020);
});

test("senza Gemini: il colore scritto nella domanda filtra comunque", options, async () => {
  const { ids } = await search("ciabatte birkenstock non marroni", {
    search_keywords: "ciabatte birkenstock non marroni", in_stock_only: true,
  });
  assert.ok(!ids.includes(1013) && !ids.includes(1015));
  assert.equal(ids[0], 1014);
});

test("sfumatura senza prodotti di quella sfumatura: si dice e si mostrano i colori base", options, async () => {
  // La 1002 (grigio o nero) e' scura: per "grigio chiaro" non esce, e si dice perche'.
  const result = await search("pantaloni grigio chiaro", { sottocategoria: "pantaloni", color: "grigio", color_shade: "chiaro" });
  assert.deepEqual(result.ids, []);
  assert.equal(result.colorNote, "Non ho trovato articoli grigio chiaro: ci sono solo grigi scuri.");
  // Tonalita' media: non e' chiara, non esce; l'avviso dice quale c'e'.
  await withShades({ 1002: "medio" }, async () => {
    const medium = await search("pantaloni grigio chiaro", { sottocategoria: "pantaloni", color: "grigio", color_shade: "chiaro" });
    assert.deepEqual(medium.ids, []);
    assert.equal(medium.colorNote, "Non ho trovato articoli grigio chiaro: ci sono solo grigi di tonalita' media.");
  });
});

test("sfumatura: marrone scuro solo i marroni scuri, mai tonalita' medie o senza etichetta", options, async () => {
  await withShades({ 1013: "scuro", 1007: "chiaro", 1015: "medio" }, async () => {
    const result = await search("ciabatte marrone scuro", { sottocategoria: "ciabatte", color: "marrone", color_shade: "scuro" });
    assert.deepEqual(result.ids, [1013]);
    assert.equal(result.colorNote, undefined);
  });
  await withShades({ 1013: "scuro", 1007: null, 1015: "scuro" }, async () => {
    const unknown = await search("ciabatte marrone scuro", { sottocategoria: "ciabatte", color: "marrone", color_shade: "scuro" });
    assert.deepEqual(sorted(unknown.ids), [1013, 1015]); // tonalita' non nota: fuori
  });
});

test("domanda reale: 'ciabbatte marroni scuro' senza Gemini, la Boston marrone chiaro non esce", options, async () => {
  // Nel catalogo di prova la 1013 (Boston) e' marrone chiaro, 1007 e 1015 scure.
  const question = "ciabbatte marroni scuro";
  const received = withSubcategoryFromQuery(question, { search_keywords: question, in_stock_only: true }, SUBCATEGORIES);
  const result = await search(question, received);
  assert.deepEqual(sorted(result.ids), [1007, 1015]);
});

test("solo la tonalita' opposta: si dice, senza mostrarla", options, async () => {
  const result = await search("ciabatte marrone chiaro", { sottocategoria: "ciabatte", color: "marrone", color_shade: "chiaro" });
  assert.deepEqual(sorted(result.ids), [1013]);
  await withShades({ 1013: "scuro" }, async () => {
    const none = await search("ciabatte marrone chiaro", { sottocategoria: "ciabatte", color: "marrone", color_shade: "chiaro" });
    assert.deepEqual(none.ids, []);
    assert.equal(none.colorNote, "Non ho trovato articoli marrone chiaro: ci sono solo marroni scuri.");
  });
});

test("nome di moda senza colore da Gemini: il colore base lo da' la domanda", options, async () => {
  const navy = await search("zaino navy", { sottocategoria: "zaini" });
  assert.deepEqual(navy.ids, []);
  assert.equal(navy.colorNote, "Non ho trovato articoli navy ne' altri articoli blu che rispettino gli altri filtri.");
  // "Militare" puo' essere uno stile: senza conferma di Gemini non diventa un colore.
  assert.deepEqual((await search("giacca militare", { sottocategoria: "giacche" })).ids, [1005]);
});

test("colore assente: messaggio onesto, nessun altro colore mostrato", options, async () => {
  const result = await search("ciabatte blu", { sottocategoria: "ciabatte", color: "blu" });
  assert.deepEqual(result.ids, []);
  assert.equal(result.colorNote, "Non ho trovato articoli blu che rispettino gli altri filtri.");
  // Nessun articolo nemmeno senza il colore: niente messaggio sul colore.
  const none = await search("ciabatte blu taglia 20", { sottocategoria: "ciabatte", color: "blu", size: "20" });
  assert.equal(none.colorNote, undefined);
  // Parte di una domanda con piu' articoli: il messaggio nomina l'articolo che manca.
  const part = await queryAndRank({ sottocategoria: "ciabatte", color: "blu" }, 30, runQuery, "ciabatte di colore blu");
  assert.equal(part.colorNote, "Non ho trovato ciabatte di colore blu che rispettino gli altri filtri.");
});

test("chiari e scuri: la sfumatura letta dalla foto vale piu' della regola sui colori", options, async () => {
  await withShades({ 1002: "chiaro", 1004: "scuro" }, async () => {
    const dark = await search("pantaloni scuri", { sottocategoria: "pantaloni", color_tone: "scuro" });
    assert.deepEqual(sorted(dark.ids), [1003, 1004]); // i jeans grigio chiaro escono
    assert.equal(dark.items.find((i) => i.row.id === 1004).score, dark.items.find((i) => i.row.id === 1003).score);
    const light = await search("pantaloni chiari", { sottocategoria: "pantaloni", color_tone: "chiaro" });
    assert.ok(light.ids.includes(1002) && !light.ids.includes(1004));
  });
});

test("colore incerto (grigio o nero dalla foto): esce per entrambi, ma in fondo", options, async () => {
  const black = await search("pantaloni neri", { sottocategoria: "pantaloni", color: "nero" });
  assert.deepEqual(black.ids, [1003, 1002]);
  assert.ok(black.items[1].reasons.includes("colore incerto (nero o grigio, dalla foto)"));
  assert.ok(black.items[0].score - black.items[1].score >= 12);
  const grey = await search("jeans grigi", { sottocategoria: "jeans", color: "grigio" });
  assert.deepEqual(grey.ids, [1002]);
  // Un colore che la foto non ha mai letto non lo fa uscire.
  const blue = await search("pantaloni blu", { sottocategoria: "pantaloni", color: "blu" });
  assert.deepEqual(blue.ids, []);
});

test("colore incerto: con i colori scuri esce dopo quelli confermati; escluso se potrebbe essere il colore non voluto", options, async () => {
  const dark = await search("pantaloni scuri", { sottocategoria: "pantaloni", color_tone: "scuro" });
  assert.equal(dark.ids[2], 1002);
  assert.ok(dark.items[2].reasons.includes("colore scuro (dalla foto, colore non confermato)"));
  const notBlack = await search("pantaloni non neri", { sottocategoria: "pantaloni", excluded_color: "nero" });
  assert.deepEqual(notBlack.ids, [1004]);
});

test("una sola sotto-ricerca senza colore (filtri reali di Gemini): vale come ricerca normale", options, async () => {
  const filters = {
    product_type: "abbigliamento", sottocategoria: "pantaloni", type_terms: null, unwanted_features: null,
    sub_queries: [{ product_type: "abbigliamento", sottocategoria: "pantaloni", type_terms: null, unwanted_features: null }],
  };
  const { ids, items } = await search("pantaloni grigi", filters);
  assert.deepEqual(ids, [1002]);
  assert.ok(items[0].reasons.includes("colore incerto (nero o grigio, dalla foto)"));
});

test("tono escluso: pantaloni che non hanno colori chiari (anche se Gemini capisce il contrario)", options, async () => {
  const question = "voglio dei pantaloni che non hanno colori chiari";
  for (const filters of [
    { sottocategoria: "pantaloni", excluded_color_tone: "chiaro" },
    { sottocategoria: "pantaloni", color_tone: "chiaro" }, // Gemini sbaglia il senso
    { sottocategoria: "pantaloni" }, // Gemini dimentica il tono
  ]) {
    const { ids } = await search(question, filters);
    assert.deepEqual(sorted(ids), [1002, 1003, 1004]);
  }
  // Ciabatte non chiare: fuori la Boston marrone chiaro; la rosa (tonalita' media) resta.
  const slippers = await search("ciabatte che non siano chiare", { sottocategoria: "ciabatte", excluded_color_tone: "chiaro" });
  assert.deepEqual(sorted(slippers.ids), [1007, 1010, 1014, 1015]);
  // Niente di scuro: restano i capi chiari e di tonalita' media, anche se Gemini
  // traduce "non scuro" in "chiaro" (le sneakers marroni di tonalita' media restano).
  for (const filters of [{ excluded_color_tone: "scuro" }, { color_tone: "chiaro" }, { color_tone: "chiaro", excluded_color_tone: "scuro" }]) {
    const notDark = await search("qualcosa che non sia scuro", filters);
    assert.deepEqual(sorted(notDark.ids), [1006, 1009, 1013, 1014, 1016]);
  }
});

test("tonalita' media: ne' chiari ne' scuri, anche se Gemini capisce un solo tono escluso", options, async () => {
  for (const [question, filters] of [
    ["qualcosa di tonalita' media", { color_tone: "medio" }],
    ["articoli ne' chiari ne' scuri", { color_tone: "medio" }],
    ["articoli ne chiari ne scuri", { excluded_color_tone: "chiaro" }], // Gemini sbaglia
    ["articoli ne chiari ne scuri", {}], // Gemini dimentica
  ]) {
    const { ids, items } = await search(question, filters);
    assert.deepEqual(sorted(ids), [1006, 1009, 1014], question);
    assert.ok(items[0].reasons.some((r) => r.includes("tonalita' media")), question);
  }
});

test("sfumatura del negozio: 'bordeaux' prima i bordeaux, 'rossi' prima i rossi veri (il bordeaux resta, dopo)", options, async () => {
  const red = { color: "rosso", search_colors: ["rosso"], visual_colors: ["rosso"], uncertain_colors: [] };
  await withUpdates({
    1003: { ...red, color_name: "bordeaux", shade: "scuro" }, // il negozio dice "Bordeaux"
    1004: { ...red, color_name: null, shade: "medio" }, // rosso pieno
    1002: { ...red, color_name: null, shade: "scuro" }, // rosso scuro senza nome
  }, async () => {
    const bordeaux = await search("pantaloni bordeaux", { sottocategoria: "pantaloni", color: "rosso", color_shade: "scuro" });
    assert.equal(bordeaux.ids[0], 1003);
    assert.ok(bordeaux.items[0].reasons.includes("bordeaux (dal negozio)"));
    assert.equal(bordeaux.ids[1], 1002); // rosso scuro, poi il rosso pieno
    assert.equal(bordeaux.colorNote, undefined);
    // "borgogna" e' la stessa famiglia.
    assert.equal((await search("pantaloni borgogna", { sottocategoria: "pantaloni", color: "rosso" })).ids[0], 1003);

    // "Rossi": prima il rosso senza sfumature evidenti; il bordeaux e il rosso scuro escono, ma dopo.
    const reds = await search("pantaloni rossi", { sottocategoria: "pantaloni", color: "rosso" });
    assert.equal(reds.ids[0], 1004);
    assert.deepEqual(sorted(reds.ids.slice(1, 3)), [1002, 1003]);
    assert.ok(reds.items.find((i) => i.row.id === 1003).reasons.includes("colore rosso (bordeaux)"));
    assert.ok(reds.items.find((i) => i.row.id === 1002).reasons.includes("colore rosso (tonalita' scuro)"));
    // "Rosso chiaro": il bordeaux (scuro) non esce mai.
    const light = await search("pantaloni rosso chiaro", { sottocategoria: "pantaloni", color: "rosso", color_shade: "chiaro" });
    assert.ok(!light.ids.includes(1003) && !light.ids.includes(1002));
  });
});

test("bordeaux trovato solo dal nome di Gemini, tonalita' media: esce, senza messaggi sbagliati", options, async () => {
  const red = { color: "rosso", search_colors: ["rosso"], visual_colors: ["rosso"], uncertain_colors: [], color_name: null };
  await withUpdates({ 1003: { ...red, shade: "medio", color_names: ["bordeaux"] } }, async () => {
    const result = await search("pantaloni bordeaux", { sottocategoria: "pantaloni", color: "rosso", color_shade: "scuro",
      color_shade_name: "bordeaux", color_name_terms: "bordeaux, borgogna, burgundy" });
    assert.deepEqual(result.ids, [1003]);
    assert.equal(result.colorNote, undefined);
  });
});

test("rossi senza sfumature evidenti prima: conta anche il nome dato da Gemini alla foto", options, async () => {
  const red = { color: "rosso", search_colors: ["rosso"], visual_colors: ["rosso"], uncertain_colors: [], color_name: null };
  await withUpdates({
    1003: { ...red, shade: "medio", color_names: ["vinaccia"] }, // nome dato da Gemini
    1004: { ...red, shade: "medio" }, // rosso pieno
    1002: { ...red, shade: null }, // tonalita' non indicata: rosso e basta
  }, async () => {
    const reds = await search("pantaloni rossi", { sottocategoria: "pantaloni", color: "rosso" });
    assert.deepEqual(sorted(reds.ids.slice(0, 2)), [1002, 1004]);
    assert.equal(reds.ids[2], 1003);
    assert.ok(reds.items[2].reasons.includes("colore rosso (vinaccia)"));
  });
  // Nero e bianco sono sempre scuri o chiari: la tonalita' non li manda in fondo.
  await withUpdates({ 1003: { color: "nero", search_colors: ["nero"], shade: "scuro", color_name: null } }, async () => {
    const black = await search("pantaloni neri", { sottocategoria: "pantaloni", color: "nero" });
    assert.ok(!black.items.find((i) => i.row.id === 1003).reasons.some((r) => r.includes("tonalita'")));
  });
});

test("colore contestato: il colore del negozio contraddetto resta trovabile, ma in fondo", options, async () => {
  // Trolley: il negozio dice rosa, la foto (o un altro negozio) dice nero.
  await withUpdates({ 1016: { search_colors: ["nero", "rosa"], disputed_colors: ["rosa"] } }, async () => {
    const pink = await search("articoli rosa", { color: "rosa" });
    assert.ok(pink.ids.includes(1016));
    assert.equal(pink.ids[pink.ids.length - 1], 1016); // dopo la Boston rosa (probabile dalla foto)
    const item = pink.items.find((i) => i.row.id === 1016);
    assert.ok(item.reasons.includes("colore rosa non confermato (fonti in disaccordo)"));
    const black = await search("valigie nere", { sottocategoria: "valigie", color: "nero" });
    assert.deepEqual(black.ids, [1016]);
    assert.ok(black.items[0].reasons.includes("colore nero, rosa"));
  });
});

test("colore della foto non affidabile ma tonalita' sicura: esce solo per le ricerche di tonalita'", options, async () => {
  // Le due letture della foto non concordano sul colore, ma entrambe dicono "medio".
  const noColor = { color: null, search_colors: [], visual_colors: [], uncertain_colors: [], disputed_colors: [] };
  await withUpdates({ 1002: { ...noColor, shade: "medio" } }, async () => {
    const medium = await search("pantaloni di tonalita' media", { sottocategoria: "pantaloni", color_tone: "medio" });
    assert.ok(medium.ids.includes(1002));
    const notDark = await search("pantaloni non scuri", { sottocategoria: "pantaloni", excluded_color_tone: "scuro" });
    assert.ok(notDark.ids.includes(1002));
    const light = await search("pantaloni chiari", { sottocategoria: "pantaloni", color_tone: "chiaro" });
    assert.ok(!light.ids.includes(1002));
    const grey = await search("pantaloni grigi", { sottocategoria: "pantaloni", color: "grigio" });
    assert.ok(!grey.ids.includes(1002)); // senza colore non esce per nessun colore
  });
});

test("tipologia sbagliata da Gemini: si corregge con quella del catalogo e continua a filtrare", options, async () => {
  const typeOfSubcategory = { ciabatte: "scarpe", zaini: "accessori" };
  const fromGemini = {
    product_type: "accessori", sottocategoria: "ciabatte", color: "marrone", color_logic: "AND",
    type_terms: "ciabatte, ciabatta, pantofole, pantofola, slipper, slippers, zoccoli, zoccolo",
  };
  const fixed = withCatalogProductType(fromGemini, typeOfSubcategory);
  assert.equal(fixed.product_type, "scarpe");
  const result = await search("ciabatte marroni", fixed);
  const right = await search("ciabatte marroni", { product_type: "scarpe", sottocategoria: "ciabatte", color: "marrone" });
  assert.ok(right.ids.length > 0);
  assert.deepEqual(sorted(result.ids), sorted(right.ids));
  // La tipologia filtra ancora: le ciabatte non sono accessori.
  assert.deepEqual((await search("ciabatte marroni", fromGemini)).ids, []);
});

test("correzione della tipologia: sotto-ricerche e sottocategorie non nel catalogo", () => {
  const map = { ciabatte: "scarpe", zaini: "accessori" };
  const fixed = withCatalogProductType(
    { sub_queries: [{ sottocategoria: "zaini", product_type: "scarpe" }, { sottocategoria: "Ciabatte", product_type: "Scarpe" }] },
    map,
  );
  assert.equal(fixed.sub_queries[0].product_type, "accessori");
  assert.equal(fixed.sub_queries[1].product_type, "Scarpe"); // gia' giusta, maiuscole a parte
  // Sottocategoria sconosciuta o senza sottocategoria: niente da correggere.
  assert.equal(withCatalogProductType({ sottocategoria: "felpe", product_type: "abbigliamento" }, map).product_type, "abbigliamento");
  assert.equal(withCatalogProductType({ product_type: "scarpe" }, map).product_type, "scarpe");
});

const SUBCATEGORIES = ["borse", "cardigan", "ciabatte", "felpe", "giacche", "jeans", "pantaloni", "sneakers", "stivali",
  "valigie", "zaini"];

test("errore di battitura senza categoria da Gemini: 'ciabbatte che non siano scure'", options, async () => {
  // Filtri reali arrivati al sito: nessuna sottocategoria, la parola sbagliata nelle parole chiave.
  const question = "ciabbatte che non siano scure";
  const received = { search_keywords: question, in_stock_only: true, excluded_color_tone: "scuro", color_tone: null };
  assert.deepEqual((await search(question, received)).ids, []); // prima della correzione
  const fixed = withSubcategoryFromQuery(question, received, SUBCATEGORIES);
  assert.equal(fixed.sottocategoria, "ciabatte");
  assert.equal(fixed.search_keywords, null);
  assert.deepEqual(sorted((await search(question, fixed)).ids), [1013, 1014]); // chiara e media, non le scure
});

test("categoria dalla domanda: singolare, errori, negazioni e categorie gia' indicate", () => {
  assert.ok(withinOneLetter("ciabbatte", "ciabatte") && withinOneLetter("ciabatta", "ciabatte"));
  assert.ok(withinOneLetter("zaino", "zaini") && !withinOneLetter("zainetto", "zaini"));
  const pick = (q, filters = { search_keywords: q }) => withSubcategoryFromQuery(q, filters, SUBCATEGORIES);
  assert.equal(pick("zaino con gli squali").sottocategoria, "zaini");
  assert.equal(pick("zaino con gli squali").search_keywords, "squali");
  assert.equal(pick("sneakers bianche").sottocategoria, "sneakers");
  // Parola negata: non e' la categoria cercata.
  assert.equal(pick("borsa senza zaino").sottocategoria, "borse");
  assert.equal(pick("qualcosa ma non uno zaino").sottocategoria, undefined);
  // Parole corte o lontane: niente.
  assert.equal(pick("felpa con cappuccio").sottocategoria, "felpe");
  assert.equal(pick("cerco un regalo").sottocategoria, undefined);
  // Categoria gia' indicata (da Gemini): non si tocca.
  assert.equal(pick("zaino", { sottocategoria: "borse" }).sottocategoria, "borse");
  assert.equal(pick("zaino", { product_type: "accessori" }).sottocategoria, undefined);
});

test("Gemini non disponibile e domanda scritta male: si cerca lo stesso", options, async () => {
  // Ricerca di riserva: tutta la domanda nelle parole chiave, poi le reti di sicurezza.
  const fallback = async (question) => {
    const received = withSubcategoryFromQuery(question, { search_keywords: question, in_stock_only: true }, SUBCATEGORIES);
    return search(question, received);
  };
  assert.deepEqual(sorted((await fallback("ciabatte marone")).ids), [1007, 1013, 1015]);
  assert.deepEqual(sorted((await fallback("ciabbatte nn marone")).ids), [1010, 1014]);
});

test("prezzo e taglia scritti nella domanda filtrano davvero", options, async () => {
  const question = "ciabatte sotto 160 euro numero 43";
  const result = await search(question, withPriceAndSizeFromQuery(question, { sottocategoria: "ciabatte" }));
  assert.deepEqual(result.ids, [1007]);
});

test("caratteristica richiesta messa da Gemini tra le indesiderate: non svuota i risultati", options, async () => {
  const question = "felpa con cappuccio";
  const received = { sottocategoria: "felpe", unwanted_features: "cappuccio, senza cappuccio" };
  assert.deepEqual((await search(question, received)).ids, []); // prima della correzione
  assert.deepEqual((await search(question, withUnwantedFeaturesChecked(question, received))).ids, [1001]);
  // Rifiutata davvero: il cappuccio esclude.
  const without = "felpa senza cappuccio";
  assert.deepEqual((await search(without, withUnwantedFeaturesChecked(without, { sottocategoria: "felpe", unwanted_features: "cappuccio" }))).ids, []);
});

test("marca senza punteggiatura, modello nel titolo, codice EAN", options, async () => {
  assert.deepEqual(sorted((await search("spray-ground zaini", { brand: "Spray Ground", sottocategoria: "zaini" })).ids), [1017, 1019, 1020]);
  // "UGG Tasman": Gemini indovina le sneakers, ma le Tasman sono ciabatte.
  const guessed = { brand: "UGG", model: "Tasman", product_type: "scarpe", sottocategoria: "sneakers" };
  assert.deepEqual((await search("UGG Tasman", guessed)).ids, []);
  assert.deepEqual((await search("UGG Tasman", withModelChecked("UGG Tasman", guessed, SUBCATEGORIES))).ids, [1010]);
  // Modello che non c'e': nessun risultato, e si sa quale modello manca.
  const missing = await search("Superga Kinvara 1", { brand: "Superga", model: "Kinvara 1" });
  assert.deepEqual(missing.ids, []);
  assert.equal(missing.missingModel, "Kinvara 1");
  // Codice EAN, anche con zeri iniziali in piu'.
  assert.deepEqual((await search("4067708252205", { product_code: "4067708252205" })).ids, [1013]);
  assert.deepEqual((await search("04067708252205", { product_code: "04067708252205" })).ids, [1013]);
});

test("modello messo da Gemini tra i tipi di capo: non si mostra un altro prodotto della marca", options, async () => {
  const received = { brand: "Superga", sottocategoria: "sneakers", type_terms: "2432 Works, running" };
  assert.ok((await search("Superga 2432 Works", received)).ids.length); // esiste: si trova
  const missing = { brand: "Superga", sottocategoria: "sneakers", type_terms: "Kinvara, Kinvara 1, running" };
  assert.deepEqual((await search("Superga Kinvara 1", missing)).ids, []); // nessun'altra Superga al suo posto
  const fixed = withModelChecked("Superga Kinvara 1", withModelFromTypeTerms(missing), SUBCATEGORIES);
  const result = await search("Superga Kinvara 1", fixed);
  assert.deepEqual(result.ids, []);
  assert.equal(result.missingModel, "kinvara 1");
  const found = withModelChecked("Superga 2432 Works", withModelFromTypeTerms(received), SUBCATEGORIES);
  assert.deepEqual((await search("Superga 2432 Works", found)).ids, [1008]);
});

test("modello omesso da Gemini: si legge dalla domanda", options, async () => {
  const omitted = { brand: "Superga", sottocategoria: "sneakers", type_terms: "sneakers, running" };
  assert.ok((await search("Superga Kinvara 1", omitted)).ids.length); // prima: altre Superga
  const read = (q, f) => withModelChecked(q, withModelFromQuery(q, f, SUBCATEGORIES), SUBCATEGORIES);
  const missing = await search("Superga Kinvara 1", read("Superga Kinvara 1", omitted));
  assert.deepEqual(missing.ids, []);
  assert.equal(missing.missingModel, "kinvara 1");
  assert.deepEqual((await search("Superga 2750", read("Superga 2750", { brand: "Superga", sottocategoria: "sneakers" }))).ids, [1009]);
});

test("somiglianza su PostgreSQL: foto e testo, ignorati i vettori di altri modelli o dimensioni", options, async () => {
  await client.query("CREATE EXTENSION IF NOT EXISTS vector");
  await client.query(`CREATE TEMP TABLE catalog_search_enriched (
    id bigint, embedding vector, embedding_model text, embedding_dimensions int,
    text_embedding vector, text_embedding_model text, text_embedding_dimensions int)`);
  const vec = (values) => `[${Array.from({ length: EMBEDDING_DIMENSIONS }, (_, i) => values[i] ?? 0).join(",")}]`;
  const model = "gemini-embedding-2";
  await client.query(`INSERT INTO catalog_search_enriched VALUES
    (1, $1, '${model}', 1536, $2, '${model}', 1536),
    (2, $2, '${model}', 1536, NULL, NULL, NULL),
    (3, $1, 'altro-modello', 1536, $1, '${model}', 1024),
    (4, NULL, NULL, NULL, $1, '${model}', 1536),
    (5, NULL, NULL, NULL, NULL, NULL, NULL)`, [vec([1]), vec([0.7, 0.7])]);
  const { sql, params } = buildSimilarityQuery([1, 2, 3, 4, 5], Array.from({ length: EMBEDDING_DIMENSIONS }, (_, i) => (i === 0 ? 1 : 0)));
  let index = 0;
  const rows = (await client.query(sql.replace(/\?/g, () => `$${++index}`), params)).rows;
  const byId = Object.fromEntries(rows.map((r) => [Number(r.id), r]));
  assert.deepEqual(Object.keys(byId).map(Number).sort(), [1, 2, 4]); // 3: altro modello e altre dimensioni; 5: niente
  assert.ok(Number(byId[1].image_similarity) > 0.99 && Number(byId[1].text_similarity) < 0.8);
  assert.equal(byId[2].text_similarity, null);
  assert.equal(byId[4].image_similarity, null);
  assert.ok(Number(byId[4].text_similarity) > 0.99);
  await client.query("DROP TABLE catalog_search_enriched");
});

test("pantofole: con il sinonimo della tabella il tipo non filtra (tutte le ciabatte), senza resta un filtro", options, async () => {
  const filters = { sottocategoria: "ciabatte", type_terms: "pantofola, pantofole, slipper", similar_terms: "sughero" };
  const vocab = compileCategoryTerms([{ term: "pantofole", sottocategoria: "ciabatte", product_type: "scarpe", features: [] }]);
  const named = withTypeTermsFromVocabulary("pantofole", filters, vocab, []);
  assert.deepEqual([named.type_terms, named.similar_terms], [null, "sughero, pantofola, pantofole, slipper"]);
  assert.deepEqual(sorted((await search("pantofole", named)).ids), [1007, 1010, 1013, 1014, 1015]);
  // Un tipo che la tabella non conosce resta un filtro sul testo.
  assert.equal(withTypeTermsFromVocabulary("bomber", { type_terms: "bomber" }, vocab, []).type_terms, "bomber");
  assert.deepEqual((await search("pantofole", filters)).ids, []);
});

test("fino a 198 prodotti per ricerca, tutti nei filtri", { skip: !client }, async () => {
  const { RESULT_LIMIT } = await import("../src/lib/paging.ts");
  await client.query("BEGIN");
  try {
    // 230 felpe nere e 50 rosse in piu': la ricerca ne restituisce 198, tutte nere.
    await client.query(`INSERT INTO catalog_search (id, sku, title, product_type, sottocategoria, color, price,
        availability, search_colors, visual_colors, source)
      SELECT 1000 + n, 'x' || n, 'Felpa prova ' || n, 'abbigliamento', 'felpe',
        CASE WHEN n <= 230 THEN 'nero' ELSE 'rosso' END, 40, 1,
        ARRAY[CASE WHEN n <= 230 THEN 'nero' ELSE 'rosso' END], '{}', 'test'
      FROM generate_series(1, 280) AS n`);
    const ranked = await queryAndRank({ sottocategoria: "felpe", color: "nero" }, RESULT_LIMIT, runQuery);
    assert.equal(ranked.items.length, RESULT_LIMIT);
    assert.ok(ranked.items.every((item) => item.row.search_colors.includes("nero")));
  } finally {
    await client.query("ROLLBACK");
  }
});

// Colori principali e secondari. Senza le colonne nuove (come in questa tabella di prova)
// i principali sono i colori di ricerca e i secondari i colori della foto dopo il primo.
const ROLE_ROWS = [
  { id: 2001, title: "Felpa Bianca maniche nere", search_colors: ["bianco"], visual_colors: ["bianco", "nero"] },
  { id: 2002, title: "Felpa Nera dettagli bianchi", search_colors: ["nero"], visual_colors: ["nero", "bianco"] },
  { id: 2003, title: "Felpa Nera", search_colors: ["nero"], visual_colors: ["nero"] },
  { id: 2004, title: "Felpa Blu righe bianche e nere", search_colors: ["blu"], visual_colors: ["blu", "nero", "bianco"] },
  { id: 2005, title: "Felpa Bianco e Nero", search_colors: ["bianco", "nero"], visual_colors: ["bianco", "nero"] },
];

async function withRoleRows(fn) {
  await client.query("BEGIN");
  try {
    for (const row of ROLE_ROWS) {
      await client.query(`INSERT INTO catalog_search (id, sku, title, product_type, sottocategoria, color, price,
          availability, search_colors, visual_colors, source)
        VALUES ($1, $2, $3, 'abbigliamento', 'felpe-prova', $4, 50, 1, $5, $6, 'test')`,
        [row.id, `r${row.id}`, row.title, row.search_colors.join(", "), row.search_colors, row.visual_colors]);
    }
    await fn();
  } finally {
    await client.query("ROLLBACK");
  }
}

async function roleSearch(question, filters = {}) {
  const prepared = withColorRolesFromQuery(question, withColorsFromQuery(question, { sottocategoria: "felpe-prova", ...filters }));
  const ranked = await queryAndRank(prepared, 30, runQuery);
  return ranked.items.map((item) => item.row.id);
}

test("colore principale e secondario: un colore, 'e', 'o', principale, secondario", { skip: !client }, async () => {
  await withRoleRows(async () => {
    // Un colore: solo se e' principale (non la felpa bianca con maniche nere).
    assert.deepEqual((await roleSearch("felpa nera")).sort(), [2002, 2003, 2005]);
    // "e": tutti presenti e almeno uno principale; prima chi li ha entrambi principali.
    const both = await roleSearch("felpa bianca e nera");
    assert.equal(both[0], 2005);
    assert.deepEqual(both.slice(1).sort(), [2001, 2002]); // la blu con righe bianche e nere no
    // "o": basta uno, ma deve essere principale; escono anche quelle con entrambi (uno
    // principale e l'altro secondario). La blu con righe bianche e nere no.
    assert.deepEqual((await roleSearch("felpa bianca o nera")).sort(), [2001, 2002, 2003, 2005]);
    // Con "secondario" detto dall'utente (Gemini: color_role) basta uno dei due tra i secondari.
    const secondaryEither = await queryAndRank({ sottocategoria: "felpe-prova", color: "bianco, nero", color_logic: "OR",
      color_role: "secondario" }, 30, runQuery);
    assert.deepEqual(secondaryEither.items.map((item) => item.row.id).sort(), [2001, 2002, 2004]);
    // Colore principale esplicito: lo stesso di un colore solo, senza colori simili.
    assert.deepEqual((await roleSearch("felpa prevalentemente nera")).sort(), [2002, 2003, 2005]);
    // Colore secondario esplicito o in un dettaglio.
    assert.deepEqual((await roleSearch("felpa con dettagli neri")).sort(), [2001, 2004]);
    // Colore di una parte (maniche): nessun filtro sul nero, solo il bianco del capo.
    assert.deepEqual((await roleSearch("felpa bianca con maniche nere")).sort(), [2001, 2005]);
    assert.deepEqual((await roleSearch("felpa con bianco e nero come colori secondari")), [2004]);
  });
});

// Pulsanti e domande simili si mostrano solo se trovano almeno un prodotto: il loro conteggio
// (countFound -> countCatalog) usa le stesse trasformazioni e lo stesso ripiego della ricerca
// vera, quindi il numero sul pulsante e' quello che l'utente vedra' cliccando.
test("conteggio dei pulsanti = prodotti che la ricerca mostra davvero", options, async () => {
  const countLikeButtons = async (filters) => {
    const count = async (f) => {
      const { sql, params } = buildCatalogQuery(f, 198, 0, { colorNames: true });
      let index = 0;
      const rows = (await client.query(`SELECT count(*)::int AS n FROM (${sql.replace(/\?/g, () => `$${++index}`)}) AS found`, params)).rows;
      return rows[0].n;
    };
    const ready = queryFilters(filters);
    let n = await count(ready);
    const retry = keywordFallback(ready);
    if (!n && retry) n = await count(retry);
    return n;
  };
  const cases = [
    { color: "nero" },
    { sottocategoria: "pantaloni", color: "rosso", color_shade: "scuro" },
    { sottocategoria: "felpe", search_keywords: "parola che non esiste" }, // ripiego sulle parole chiave
    { excluded_color: "nero", excluded_color_strict: true },
    { sottocategoria: "ciabatte", type_terms: "pantofole" },
    { color: "viola" }, // nessun prodotto: nessun pulsante
    { max_price: 1 },
  ];
  for (const filters of cases) {
    const shown = (await queryAndRank(filters, 198, runQuery)).items.length;
    assert.equal(await countLikeButtons(filters), shown, JSON.stringify(filters));
  }
  assert.equal(keywordFallback({ search_keywords: "x" }), null);
  assert.deepEqual(keywordFallback({ sottocategoria: "felpe", search_keywords: "x" }), { sottocategoria: "felpe", search_keywords: null });
});

test("\"Vuoi vedere anche ...?\": la proposta aggiunge prodotti nuovi e tiene gli altri filtri", options, async () => {
  const { widenOffers } = await import("../src/lib/server/widen-offers.ts");
  const asked = { sottocategoria: "sneakers", color: "marrone", max_price: 150 };
  const ids = async (f) => (await runQuery(queryFilters(f), 198, 0)).map((row) => row.id);
  const before = await ids(asked);
  const [price] = widenOffers(asked).filter((o) => o.kind === "prezzo");
  assert.equal(price.filters.max_price, 180);
  const added = (await ids(price.filters)).filter((id) => !before.includes(id));
  assert.deepEqual(sorted(added), [1008, 1009]);
  // Taglia successiva delle scarpe: 45 -> 46, ma restano sneakers marroni (nessuna ciabatta 46).
  const [size] = widenOffers({ sottocategoria: "sneakers", color: "marrone", size: "45" }).filter((o) => o.kind === "taglia");
  assert.equal(size.filters.size, "46");
  assert.deepEqual(await ids(size.filters), []);
});
