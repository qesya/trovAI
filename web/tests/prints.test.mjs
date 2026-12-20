// Stampe sul capo: i soggetti (albero della pipeline) filtrano sulla stessa stampa; scena, stile
// e colori della stampa ordinano soltanto. SQL contro un vero PostgreSQL (TROVAI_TEST_DATABASE_URL).
import assert from "node:assert/strict";
import fs from "node:fs";
import { after, before, test } from "node:test";

import pg from "pg";

import { buildCatalogQuery, buildSimilarityQuery } from "../src/lib/server/catalog-query.ts";
import { coverage } from "../src/lib/server/fallback.ts";
import { compileVocabulary } from "../src/lib/server/features.ts";
import { printPrompt } from "../src/lib/server/gemini-prompt.ts";
import {
  compilePrintTree, excludedLabel, formatDesigns, parseDesigns, printDesignRanking, printDesignsFromQuery, printLabel,
  printPositions, printTextFromQuery, printWordMatches, subjectNode, subjectStem, techniqueOf, withPrintFilters,
} from "../src/lib/server/prints.ts";
import { preferencesFor } from "../src/lib/server/similar-questions.ts";
import { pickWidenOffers, widenDecisions, widenOffers, widenReport } from "../src/lib/server/widen-offers.ts";

const fixture = (name) => JSON.parse(fs.readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8"));
const TREE = compilePrintTree(fixture("print-subjects.json"));
// Catalogo con la tecnica delle grafiche (pipeline aggiornata).
const TREE_T = compilePrintTree(fixture("print-subjects.json"), true);
const FEATURES = compileVocabulary(fixture("feature-vocabulary.json"));

test("soggetti: singolare, plurale, sinonimi e inglese portano allo stesso nodo", () => {
  assert.equal(subjectStem("Cavalli"), "cavall");
  for (const [word, node] of [["cavalli", "cavallo"], ["horse", "cavallo"], ["montagne", "montagna"], ["bambina", "bambino"],
    ["pallone", "calcio"], ["città", "citta"], ["barca a vela", "barca"], ["fiori", "fiore"], ["teschi", "teschio"]]) {
    assert.equal(subjectNode(word, TREE), node, word);
  }
  assert.equal(subjectNode("tramonto", TREE), undefined, "un momento non e' un soggetto");
});

test("disegni: formato con ';' tra i disegni, ',' nello stesso disegno, scritta e posizione", () => {
  assert.deepEqual(parseDesigns('cavallo @davanti; "Goal!" @sulla schiena; bambino, ~delfino'), [
    { subjects: ["cavallo"], words: [], text: null, place: "davanti", without: [], technique: null },
    { subjects: [], words: [], text: "Goal!", place: "dietro", without: [], technique: null },
    { subjects: ["bambino"], words: ["delfino"], text: null, place: null, without: [], technique: null },
  ]);
  const back = formatDesigns(parseDesigns('cavallo @davanti; "goal" @dietro'));
  assert.equal(back, 'cavallo, @davanti; "goal", @dietro');
  assert.deepEqual(parseDesigns(back), parseDesigns('cavallo @davanti; "goal" @dietro'));
  assert.deepEqual(parseDesigns("@dietro; ;"), []);
});

test("senza Gemini: disegni con la 'e' e con la 'o', posizione, solo se si parla di una stampa", () => {
  const one = printDesignsFromQuery("felpa con la stampa di un cavallo", TREE);
  assert.deepEqual(one.designs.map((d) => d.subjects), [["cavallo"]]);
  const and = printDesignsFromQuery("felpa con stampa di un cavallo e un teschio", TREE);
  assert.deepEqual([and.designs.map((d) => d.subjects), and.logic], [[["cavallo"], ["teschio"]], "AND"]);
  const or = printDesignsFromQuery("felpa con il disegno di un cavallo o di un cane", TREE);
  assert.deepEqual([or.designs.map((d) => d.subjects), or.logic], [[["cavallo"], ["cane"]], "OR"]);
  const placed = printDesignsFromQuery("felpa con stampa di un cavallo sul petto e un teschio dietro", TREE);
  assert.deepEqual(placed.designs.map((d) => [d.subjects[0], d.place]), [["cavallo", "davanti"], ["teschio", "dietro"]]);
  // "per bambini" dice chi la indossa; senza stampa o disegno non si cerca nessun soggetto.
  assert.deepEqual(printDesignsFromQuery("felpa con stampa per bambini", TREE).designs, []);
  assert.deepEqual(printDesignsFromQuery("scarpe da calcio", TREE).designs, []);
  assert.equal(printTextFromQuery("felpa con la scritta Brooklyn"), "brooklyn");
});

test("filtri pronti: nodi dell'albero, parole fuori dall'albero, 'e' e 'o'", () => {
  const f = withPrintFilters("felpa", { sottocategoria: "felpe", print_designs: "cavalli; Topolino", print_logic: "OR" }, TREE);
  assert.equal(f.print_designs, "cavallo; ~topolino");
  assert.equal(f.print_logic, "OR");
  // Una scena resta un disegno solo; un disegno solo non ha "e" ne' "o".
  const scene = withPrintFilters("felpa", { print_designs: "bambino, pallone", print_logic: "AND" }, TREE);
  assert.equal(scene.print_designs, "bambino, calcio");
  assert.equal(scene.print_logic, null);
  // I soggetti non si cercano anche nel testo del prodotto.
  const g = withPrintFilters("felpa stampa cavallo", { search_keywords: "cavallo ranch", print_designs: "cavallo" }, TREE);
  assert.equal(g.search_keywords, "ranch");
  // Senza Gemini, dalla domanda.
  const h = withPrintFilters("felpa con la stampa di un cavallo o di un cane", { sottocategoria: "felpe" }, TREE);
  assert.deepEqual([h.print_designs, h.print_logic], ["cavallo; cane", "OR"]);
  assert.equal(withPrintFilters("felpa con la scritta Brooklyn", {}, TREE).print_designs, '"brooklyn"');
  assert.equal(withPrintFilters("felpa nera", { sottocategoria: "felpe" }, TREE).print_designs, undefined);
  // Con piu' articoli vale per ognuno il suo.
  const multi = withPrintFilters("felpa e maglietta", { sub_queries: [{ sottocategoria: "felpe", print_designs: "cane" }, { sottocategoria: "magliette" }] }, TREE);
  assert.equal(multi.sub_queries[0].print_designs, "cane");
  assert.equal(multi.sub_queries[1].print_designs, undefined);
});

test("catalogo senza stampe: i soggetti ordinano soltanto (come una caratteristica che non si puo' verificare)", () => {
  const f = withPrintFilters("felpa", { print_designs: 'cavallo; "Ranch"', print_logic: "AND" }, null);
  assert.equal(f.print_designs, null);
  assert.equal(f.print_logic, null);
  assert.equal(f.other_features, "cavallo, Ranch");
});

test("senza Gemini le parole della stampa sono capite e non si cercano nei titoli", () => {
  const query = "felpa con la stampa di un cavallo o di un cane dietro";
  const ctx = { categories: null, brands: [], subcategories: ["felpe"], productTypes: [], materials: [], features: FEATURES };
  assert.ok(coverage(query, {}, ctx).catalogWords.includes("cavallo"));
  assert.deepEqual(coverage(query, {}, { ...ctx, prints: TREE }).catalogWords, []);
});

test("Gemini riceve l'albero e le regole: scena = un disegno, 'e' e 'o' tra disegni", () => {
  const text = printPrompt(TREE);
  assert.match(text, /"bambino, calcio"/);
  assert.match(text, /"cavallo; teschio"/);
  assert.match(text, /print_logic "OR"/);
  assert.match(text, /@dietro/);
  assert.match(text, /- essere vivente: animale \(.*cavallo/);
  assert.equal(printPrompt(null), "");
});

test("pulsanti Si': nodo sopra, un disegno in meno, la 'o' al posto della 'e', qualsiasi punto, qualsiasi stampa", () => {
  const ask = (filters) => widenOffers({ sottocategoria: "felpe", ...filters }, FEATURES, TREE)
    .filter((o) => o.kind === "stampa").map((o) => [o.question, o.filters.print_designs ?? null, o.filters.print_logic ?? null]);
  assert.deepEqual(ask({ print_designs: "cavallo" }), [
    ["Vuoi vedere anche felpe con disegno di animale?", "animale", null],
    ["Vuoi vedere anche felpe con disegno di essere vivente?", "essere vivente", null],
    ["Vuoi vedere anche felpe con altre stampe?", null, null],
  ]);
  const both = ask({ print_designs: "cavallo; teschio", print_logic: "AND" });
  assert.ok(both.some(([q, d]) => q === "Vuoi vedere anche felpe con disegno di cavallo?" && d === "cavallo"));
  assert.ok(both.some(([q, , l]) => q === "Vuoi vedere anche felpe con disegno di cavallo o di teschio?" && l === "OR"));
  // L'ultimo gradino c'e' sempre: qualsiasi stampa.
  assert.ok(both.some(([q, d]) => q === "Vuoi vedere anche felpe con altre stampe?" && d === null));
  const scene = ask({ print_designs: "bambino, calcio" });
  assert.ok(scene.some(([q, d]) => q === "Vuoi vedere anche felpe con disegno di calcio (anche senza bambino)?" && d === "calcio"));
  const placed = ask({ print_designs: "cavallo, @davanti" });
  assert.ok(placed.some(([q, d]) => q === "Vuoi vedere anche felpe con disegno di cavallo (in qualsiasi punto)?" && d === "cavallo"));
  assert.deepEqual(ask({}), []);
});

test("domanda simile che non cambia la stampa: la stampa chiesta ordina", () => {
  const prefs = preferencesFor({ sottocategoria: "felpe", print_designs: "cavallo; cane", print_logic: "OR", size: "s" },
    { sottocategoria: "felpe", size: "m" }, FEATURES);
  assert.ok(prefs.some((p) => p.label === "con disegno di cavallo o di cane" && p.filters.print_logic === "OR"));
  assert.equal(printLabel({ print_designs: 'cavallo, @davanti; "goal", @dietro' }),
    'con disegno di cavallo davanti e con la scritta "goal" dietro');
  assert.equal(printLabel({ print_designs: '"goal"' }), 'con la scritta "goal"');
});

test("ordine: con la 'e' prima i disegni sulla stessa stampa, con la 'o' chi ne ha di piu'", () => {
  const prints = [{ id: 1, subjects: ["cavallo", "teschio"] }, { id: 2, subjects: ["cavallo"] }, { id: 2, subjects: ["teschio"] }];
  assert.deepEqual([...printDesignRanking(prints, { print_designs: "cavallo; teschio", print_logic: "AND" })], [[1, 1]]);
  const or = printDesignRanking([...prints, { id: 3, subjects: ["cane"] }], { print_designs: "cavallo; cane", print_logic: "OR" });
  assert.deepEqual([or.get(1), or.get(2), or.get(3)], [1, 1, 1]);
  const both = printDesignRanking([{ id: 4, subjects: ["cavallo"] }, { id: 4, subjects: ["cane"] }, { id: 5, subjects: ["cane"] }],
    { print_designs: "cavallo; cane", print_logic: "OR" });
  assert.ok(both.get(4) > both.get(5));
  const texts = new Map([[1, "bambino che calcia un pallone su un prato cartone"], [2, "bambino che tiene un pallone"]]);
  const order = printWordMatches(texts, "felpa con un bambino che calcia il pallone");
  assert.ok(order.get(1) > order.get(2));
});

test("vettori: la descrizione della stampa con lo stesso modello e le stesse dimensioni", () => {
  const { sql } = buildSimilarityQuery([1], Array(1536).fill(0), true);
  assert.match(sql, /print\.embedding_model = \?/);
  assert.match(sql, /print_similarity/);
  assert.doesNotMatch(buildSimilarityQuery([1], Array(1536).fill(0)).sql, /catalog_product_prints/);
});

// --- SQL vero ------------------------------------------------------------------------------

const url = process.env.TROVAI_TEST_DATABASE_URL;
const client = url ? new pg.Client({ connectionString: url }) : null;
const options = { skip: !url && "TROVAI_TEST_DATABASE_URL non impostata" };

before(async () => {
  if (!client) return;
  await client.connect();
  await client.query(`CREATE TEMP TABLE catalog_search (
    id int, sku text, title text, description text, brand text, product_type text, sottocategoria text,
    gender text, age_group text, color text, size text, material text, price numeric, sale_price numeric,
    availability int, condizione text, merchant text, image_link text, merchant_deep_link text,
    advertiser_id int, merchant_product_id text, aw_deep_link text, currency text, source text,
    source_updated_at timestamptz, search_colors text[], visual_colors text[], visual_gender_hint text, shade text,
    color_name text, uncertain_colors text[], disputed_colors text[])`);
  await client.query(`CREATE TEMP TABLE catalog_product_prints (id int, product_id int, descrizione text, scena text, testo text, posizione text, tecnica text)`);
  await client.query(`CREATE TEMP TABLE catalog_print_subjects (print_id int, subject text, direct boolean)`);
  for (const id of [1, 2, 3, 4, 5, 6]) {
    await client.query(`INSERT INTO catalog_search (id, title, price, availability, search_colors, visual_colors)
      VALUES ($1, 'Felpa', 50, 1, '{}', '{}')`, [id]);
  }
  // 1: cavallo sulla spiaggia. 2: bambino davanti, pallone dietro (due stampe). 3: bambino che gioca a calcio.
  // 4: scritta GOAL con un delfino che l'albero non ha. 5: cavallo davanti e teschio dietro.
  // 6: cavallo e teschio sulla stessa stampa, posizione sconosciuta.
  const prints = [
    [10, 1, "due cavalli al galoppo sulla spiaggia", null, null, "petto", ["cavallo", "animale", "spiaggia", "paesaggio"]],
    [20, 2, "un bambino che sorride", null, null, "petto", ["bambino", "persona"]],
    [21, 2, "un pallone da calcio", null, null, "schiena", ["calcio", "sport"]],
    [30, 3, "bambino che calcia un pallone", "gioca a calcio", null, "petto", ["bambino", "persona", "calcio", "sport"]],
    [40, 4, "un delfino che salta sulle onde", null, "GOAL!", "schiena", []],
    [50, 5, "un cavallo", null, null, "petto", ["cavallo", "animale"]],
    [51, 5, "un teschio", null, null, "schiena", ["teschio", "simbolo"]],
    [60, 6, "un cavallo e un teschio", null, null, null, ["cavallo", "animale", "teschio", "simbolo"]],
  ];
  for (const [id, product, description, scene, written, place, subjects] of prints) {
    await client.query("INSERT INTO catalog_product_prints VALUES ($1, $2, $3, $4, $5, $6)", [id, product, description, scene, written, place]);
    for (const subject of subjects) await client.query("INSERT INTO catalog_print_subjects VALUES ($1, $2, true)", [id, subject]);
  }
});

after(async () => { if (client) await client.end(); });

async function ids(filters) {
  const { sql, params } = buildCatalogQuery(filters, 50, 0);
  let index = 0;
  const result = await client.query(sql.replace(/\?/g, () => `$${++index}`), params);
  return result.rows.map((r) => r.id).sort((a, b) => a - b);
}

test("SQL: il soggetto filtra, anche con il nodo sopra", options, async () => {
  assert.deepEqual(await ids({ print_designs: "cavallo" }), [1, 5, 6]);
  assert.deepEqual(await ids({ print_designs: "paesaggio" }), [1]);
  assert.deepEqual(await ids({}), [1, 2, 3, 4, 5, 6]);
});

test("SQL: i soggetti di un disegno stanno sulla stessa stampa", options, async () => {
  // Il prodotto 2 ha il bambino davanti e il pallone dietro: non e' "un bambino che gioca a pallone".
  assert.deepEqual(await ids({ print_designs: "bambino, calcio" }), [3]);
});

test("SQL: disegni con la 'e' (stessa stampa o stampe diverse) e con la 'o'", options, async () => {
  assert.deepEqual(await ids({ print_designs: "cavallo; teschio", print_logic: "AND" }), [5, 6]);
  assert.deepEqual(await ids({ print_designs: "bambino; calcio", print_logic: "AND" }), [2, 3]);
  assert.deepEqual(await ids({ print_designs: "teschio; ~delfini", print_logic: "OR" }), [4, 5, 6]);
});

test("SQL: posizione del disegno (sconosciuta: resta) e scritta", options, async () => {
  assert.deepEqual(await ids({ print_designs: "cavallo, @davanti; teschio, @dietro", print_logic: "AND" }), [5, 6]);
  assert.deepEqual(await ids({ print_designs: "teschio, @davanti" }), [6]);
  assert.deepEqual(await ids({ print_designs: '"goal"' }), [4]);
  assert.deepEqual(await ids({ print_designs: '"goal", @davanti' }), []);
});

test("logo del marchio dentro o fuori dalla stampa (solo se l'utente lo dice)", () => {
  const inside = withPrintFilters("felpa", { print_designs: "montagna, logo" }, TREE);
  assert.equal(inside.print_designs, "montagna, logo del marchio");
  const outside = withPrintFilters("felpa", { print_designs: "montagne, !logo", required_features: "con logo" }, TREE);
  assert.equal(outside.print_designs, "montagna, !logo del marchio");
  assert.equal(printLabel(inside), "con disegno di montagna e il logo dentro");
  assert.equal(printLabel(outside), "con disegno di montagna senza il logo dentro");
  // "senza" per qualsiasi soggetto, anche fuori dall'albero.
  // (Il fenicottero ora e' nell'albero: l'esempio fuori dall'albero e' l'ornitorinco.)
  assert.equal(withPrintFilters("felpa", { print_designs: "montagna, !persone, !ornitorinchi" }, TREE).print_designs,
    "montagna, !persona, !~ornitorinchi");
  assert.equal(withPrintFilters("felpa", { print_designs: "montagna, !fenicotteri" }, TREE).print_designs,
    "montagna, !fenicottero");
  // Un disegno fatto solo di "senza" non vale; senza Gemini il logo non e' mai un soggetto.
  assert.deepEqual(parseDesigns("!logo"), []);
  assert.deepEqual(printDesignsFromQuery("felpa con stampa di montagna e logo nike", TREE).designs.map((d) => d.subjects),
    [["montagna"]]);
  const offers = widenOffers({ sottocategoria: "felpe", print_designs: "montagna, !logo del marchio" }, FEATURES, TREE)
    .filter((o) => o.kind === "stampa").map((o) => [o.question, o.filters.print_designs]);
  assert.ok(offers.some(([q, d]) => q.endsWith("(anche con il logo dentro la stampa)?") && d === "montagna"));
});

test("SQL: logo dentro la stampa o fuori", options, async () => {
  await client.query("INSERT INTO catalog_search (id, title, price, availability, search_colors, visual_colors) VALUES (7, 'Felpa', 50, 1, '{}', '{}'), (8, 'Felpa', 50, 1, '{}', '{}')");
  await client.query("INSERT INTO catalog_product_prints VALUES (70, 7, 'montagne con il logo al centro', null, null, 'petto'), (80, 8, 'montagne innevate', null, null, 'petto')");
  for (const [id, subject] of [[70, "montagna"], [70, "paesaggio"], [70, "logo del marchio"], [80, "montagna"], [80, "paesaggio"]]) {
    await client.query("INSERT INTO catalog_print_subjects VALUES ($1, $2, true)", [id, subject]);
  }
  assert.deepEqual(await ids({ print_designs: "montagna, logo del marchio" }), [7]);
  assert.deepEqual(await ids({ print_designs: "montagna, !logo del marchio" }), [8]);
  assert.deepEqual(await ids({ print_designs: "montagna" }), [7, 8]);
  assert.deepEqual(await ids({ print_designs: "montagna, !~innevat" }), [7]);
});

test("pulsanti Si': si risale l'albero un gradino alla volta e si mostra il piu' vicino che trova prodotti", () => {
  const offers = widenOffers({ sottocategoria: "felpe", print_designs: "aquila" }, FEATURES, TREE).filter((o) => o.kind === "stampa");
  assert.deepEqual(offers.map((o) => [o.filters.print_designs, o.step]),
    [["uccello", 1], ["animale", 2], ["essere vivente", 3], [null, 99]]);
  // Nessun uccello in catalogo: si mostra animale; nemmeno esseri viventi: qualsiasi stampa.
  assert.deepEqual(pickWidenOffers(offers, [0, 4, 6, 9]).map((o) => o.filters.print_designs), ["animale"]);
  assert.deepEqual(pickWidenOffers(offers, [0, 0, 0, 9]).map((o) => o.filters.print_designs), [null]);
  assert.deepEqual(pickWidenOffers(offers, [2, 4, 6, 9]).map((o) => o.filters.print_designs), ["uccello"]);
  assert.match(widenReport("felpe con aquila", widenDecisions(offers, [2, 4, 6, 9])), /piu' vicina alla domanda/);
  // Il logo dentro la stampa tolto dal disegno: la frase dice che il logo puo' stare fuori.
  const logo = widenOffers({ sottocategoria: "felpe", print_designs: "montagna, logo del marchio" }, FEATURES, TREE)
    .filter((o) => o.kind === "stampa").map((o) => o.question);
  assert.ok(logo.includes("Vuoi vedere anche felpe con disegno di montagna (anche con il logo fuori dalla stampa)?"));
  assert.ok(!logo.some((q) => q.includes("senza logo del marchio")));
  // Gli altri tipi di proposta non cambiano: vince chi aggiunge piu' prodotti, massimo 2.
  const mixed = [{ kind: "prezzo", question: "p", filters: {} }, ...offers];
  assert.deepEqual(pickWidenOffers(mixed, [20, 0, 4, 6, 9]).map((o) => o.question),
    ["p", "Vuoi vedere anche felpe con disegno di animale?"]);
});

test("tecnica nel disegno: #stampata, #ricamata, #applicata; senza: qualsiasi", () => {
  assert.equal(parseDesigns("cuore #ricamata")[0].technique, "ricamata");
  assert.equal(parseDesigns("cuore, @dietro, #toppa")[0].technique, "applicata");
  assert.equal(parseDesigns("cuore")[0].technique, null);
  assert.equal(formatDesigns(parseDesigns("cuore #stampata @davanti")), "cuore, @davanti, #stampata");
  for (const [word, technique] of [["stampa", "stampata"], ["ricamato", "ricamata"], ["patch", "applicata"], ["disegno", null]]) {
    assert.equal(techniqueOf(word), technique, word);
  }
  // La tecnica filtra solo se il catalogo la conosce (pipeline aggiornata).
  assert.equal(withPrintFilters("felpa", { print_designs: "cuori #ricamata" }, TREE_T).print_designs, "cuore, #ricamata");
  assert.equal(withPrintFilters("felpa", { print_designs: "cuori #ricamata" }, TREE).print_designs, "cuore");
});

test("senza Gemini: parole di tecnica e parole generiche", () => {
  const technique = (query) => printDesignsFromQuery(query, TREE_T).designs.map((d) => [d.subjects[0], d.technique]);
  assert.deepEqual(technique("felpa con stampa di un cuore"), [["cuore", "stampata"]]);
  assert.deepEqual(technique("felpa con un cuore ricamato"), [["cuore", "ricamata"]]);
  assert.deepEqual(technique("felpa con una toppa di un teschio"), [["teschio", "applicata"]]);
  // Le parole generiche non dicono la tecnica: stampe, ricami e toppe.
  assert.deepEqual(technique("felpa con il disegno di un cuore"), [["cuore", null]]);
  assert.deepEqual(technique("felpa con l'immagine di un cuore"), [["cuore", null]]);
});

test("esclusioni: ogni grafica puo' essere esclusa dal prodotto, con la 'e' e con la 'o'", () => {
  const read = (query) => {
    const r = printDesignsFromQuery(query, TREE_T);
    return [r.designs.map((d) => d.subjects[0]), r.excluded.map((d) => [d.subjects[0], d.technique])];
  };
  assert.deepEqual(read("felpa senza cuori"), [[], [["cuore", null]]]);
  assert.deepEqual(read("felpa senza stampa di cuori"), [[], [["cuore", "stampata"]]]);
  assert.deepEqual(read("felpa senza cuori ne teschi"), [[], [["cuore", null], ["teschio", null]]]);
  assert.deepEqual(read("felpa con stampa di un cavallo e senza cuori"), [["cavallo"], [["cuore", null]]]);
  // "non nera" non esclude il soggetto che viene dopo "con".
  assert.deepEqual(read("felpa non nera con stampa di un cavallo"), [["cavallo"], []]);
  // Senza "stampa" o "senza" un soggetto non e' una grafica.
  assert.deepEqual(read("felpa con cuore"), [[], []]);
  // Le parole dell'esclusione le capisce la stampa (non si cercano nei titoli).
  const words = "felpa senza cuori".split(" ");
  assert.deepEqual([...printPositions("felpa senza cuori", TREE_T)].map((i) => words[i]).sort(), ["cuori", "senza"]);
  // Filtri pronti: nodi dell'albero; la "e" tra le escluse solo se Gemini la dice.
  const f = withPrintFilters("felpa", { print_excluded: "cuori; teschi", print_excluded_logic: "AND" }, TREE_T);
  assert.equal(f.print_excluded, "cuore; teschio");
  assert.equal(f.print_excluded_logic, "AND");
  const fromQuery = withPrintFilters("felpa con stampa di cavallo senza cuori", { search_keywords: "felpa cuori" }, TREE_T);
  assert.equal(fromQuery.print_designs, "cavallo, #stampata");
  assert.equal(fromQuery.print_excluded, "cuore");
  assert.equal(fromQuery.search_keywords, "felpa");
});

test("messaggi: la grafica si chiama per tecnica, le esclusioni con 'senza'", () => {
  assert.equal(printLabel({ print_designs: "cuore, #stampata" }), "con stampa di cuore");
  assert.equal(printLabel({ print_designs: "cuore, #ricamata; cavallo, #ricamata" }), "con ricamo di cuore e di cavallo");
  assert.equal(printLabel({ print_designs: "cuore, #ricamata; cavallo, #stampata" }), "con ricamo di cuore e con stampa di cavallo");
  assert.equal(printLabel({ print_designs: "cuore" }), "con disegno di cuore");
  assert.equal(excludedLabel({ print_excluded: "cuore; teschio" }), "senza cuore ne' teschio");
  assert.equal(excludedLabel({ print_excluded: "cuore; teschio", print_excluded_logic: "AND" }), "senza cuore e teschio insieme");
  assert.equal(excludedLabel({ print_excluded: "cuore, #stampata" }), "senza stampa di cuore");
  assert.equal(printLabel({ print_designs: "cavallo", print_excluded: "cuore" }), "con disegno di cavallo e senza cuore");
  assert.equal(printLabel({ print_excluded: "bambino" }), "senza bambino");
});

test("pulsanti Si': prima 'anche ricamato, applicato...', poi si risale l'albero; ultimo gradino della stessa tecnica", () => {
  const offers = widenOffers({ sottocategoria: "felpe", print_designs: "cuore, #stampata" }, FEATURES, TREE_T)
    .filter((o) => o.kind === "stampa");
  assert.deepEqual([offers[0].question, offers[0].filters.print_designs, offers[0].step],
    ["Vuoi vedere anche felpe con disegno di cuore (anche ricamato, applicato, lavorato a maglia o in rilievo)?", "cuore", 1]);
  assert.ok(offers.some((o) => o.filters.print_designs === "simbolo, #stampata"));
  const embroidered = widenOffers({ sottocategoria: "felpe", print_designs: "cuore, #ricamata" }, FEATURES, TREE_T)
    .filter((o) => o.kind === "stampa");
  assert.equal(embroidered[0].question,
    "Vuoi vedere anche felpe con disegno di cuore (anche stampato, applicato, lavorato a maglia o in rilievo)?");
  assert.equal(embroidered.at(-1).question, "Vuoi vedere anche felpe con altri ricami?");
  // Le esclusioni restano in ogni gradino.
  const kept = widenOffers({ sottocategoria: "felpe", print_designs: "cavallo", print_excluded: "cuore" }, FEATURES, TREE_T)
    .filter((o) => o.kind === "stampa");
  assert.ok(kept.every((o) => o.filters.print_excluded === "cuore"));
});

test("Gemini: parole generiche e di tecnica, esclusioni", () => {
  const text = printPrompt(TREE_T);
  assert.match(text, /"cuore #stampata"/);
  assert.match(text, /print_excluded "cuore"/);
  assert.match(text, /print_excluded_logic "AND"/);
  assert.match(text, /NON danno la tecnica/);
});

test("SQL: tecnica della grafica (letta prima della tecnica: stampa) ed esclusioni", options, async () => {
  await client.query("INSERT INTO catalog_search (id, title, price, availability, search_colors, visual_colors) VALUES (9, 'Felpa', 50, 1, '{}', '{}'), (10, 'Felpa', 50, 1, '{}', '{}')");
  await client.query("INSERT INTO catalog_product_prints VALUES (90, 9, 'un cuore', null, null, 'petto', 'ricamata'), (100, 10, 'un cuore', null, null, 'petto', 'stampata')");
  for (const id of [90, 100]) {
    await client.query("INSERT INTO catalog_print_subjects VALUES ($1, 'cuore', true), ($1, 'simbolo', true)", [id]);
  }
  assert.deepEqual(await ids({ print_designs: "cuore" }), [9, 10]);
  assert.deepEqual(await ids({ print_designs: "cuore, #ricamata" }), [9]);
  assert.deepEqual(await ids({ print_designs: "cuore, #stampata" }), [10]);
  // Senza tecnica salvata (lettura vecchia) la grafica era una stampa.
  assert.deepEqual(await ids({ print_designs: "teschio, #stampata" }), [5, 6]);
  // Esclusioni: con la "o" via chi ne ha una, con la "e" solo chi le ha tutte.
  const all = await ids({});
  const without = async (filters) => all.filter((id) => !new Set(filters).has(id));
  assert.deepEqual(await ids({ print_excluded: "cuore, #stampata" }), await without([10]));
  assert.deepEqual(await ids({ print_excluded: "cavallo; teschio" }), await without([1, 5, 6]));
  assert.deepEqual(await ids({ print_excluded: "cavallo; teschio", print_excluded_logic: "AND" }), await without([5, 6]));
  assert.deepEqual(await ids({ print_designs: "cavallo", print_excluded: "teschio" }), [1]);
});

test("marca o disegno: 'felpa con un puma' e' un disegno, 'felpa Puma' o 'con il logo Puma' la marca", async () => {
  const { brandSubjectsInQuery, withBrandWordsAsDesigns } = await import("../src/lib/server/prints.ts");
  const brands = ["Puma", "Diesel", "Jaguar"];
  const asDesign = (q) => brandSubjectsInQuery(q, brands, TREE).map((f) => f.key);
  assert.deepEqual(asDesign("felpa con un puma"), ["puma"]);
  assert.deepEqual(asDesign("felpa con disegno di un puma"), ["puma"]);
  assert.deepEqual(asDesign("maglietta con stampa di un jaguar"), ["giaguaro"]);
  assert.deepEqual(asDesign("felpa raffigurante un puma"), ["puma"]);
  for (const q of ["felpa puma", "felpa della puma", "felpa con il logo puma", "felpa puma con un cappuccio",
    "felpa con un diesel"]) {
    assert.deepEqual(asDesign(q), [], q);
  }
  // Gemini ha scritto la marca: diventa il disegno, la marca sparisce.
  const f = withBrandWordsAsDesigns("felpa con un disegno di un puma", { brand: "Puma", sottocategoria: "felpe" },
    TREE, brands);
  assert.equal(f.brand, null);
  assert.equal(f.print_designs, "puma");
  // La marca vera resta.
  assert.equal(withBrandWordsAsDesigns("felpa della Puma", { brand: "Puma" }, TREE, brands).brand, "Puma");
  // Senza Gemini la parola non si cerca nei titoli come marca.
  const cover = coverage("felpa con un puma", {}, {
    categories: null, brands, subcategories: ["felpe"], productTypes: ["abbigliamento"], materials: [],
    features: FEATURES, merchants: [], prints: TREE,
  });
  assert.ok(!cover.catalogWords.includes("puma"), cover.catalogWords.join(","));
  // Gemini riceve la regola.
  const { buildPrompt } = await import("../src/lib/server/gemini-prompt.ts");
  assert.ok(printPrompt(TREE).includes("MARCA O DISEGNO"));
  assert.equal(typeof buildPrompt, "function");
});

test("loghi che raffigurano qualcosa: anche disegni, prima i piu' grandi", async () => {
  const { designSizes, largestDesignFirst, sizeBand } = await import("../src/lib/server/prints.ts");
  assert.deepEqual([0.5, 1 / 3, 0.2, 0.15, 0.1, 0, null].map(sizeBand), [3, 3, 2, 2, 1, 0, 0]);
  // 1: coccodrillo grande stampato; 2: piccolo coccodrillo Lacoste (logo e disegno); 3: due coccodrilli,
  // il piu' grande conta; 4: coccodrillo senza misura; 5: nessun coccodrillo.
  const prints = [
    { id: 1, subjects: ["coccodrillo", "animale"], size: 0.45 },
    { id: 2, subjects: ["coccodrillo", "animale"], size: 0.05 },
    { id: 3, subjects: ["coccodrillo", "animale"], size: 0.1 },
    { id: 3, subjects: ["coccodrillo", "animale"], size: 0.2 },
    { id: 4, subjects: ["coccodrillo", "animale"], size: null },
    { id: 5, subjects: ["cavallo", "animale"], size: 0.6 },
  ];
  const sizes = designSizes(prints, { print_designs: "coccodrillo" });
  assert.deepEqual([...sizes].sort((a, b) => a[0] - b[0]), [[1, 0.45], [2, 0.05], [3, 0.2], [4, 0]]);
  // Ordine di partenza (vettori, parole): 4, 2, 3, 1. Stesso livello di sicurezza: grande, standard, piccolo, senza misura.
  const items = [4, 2, 3, 1].map((id) => ({ row: { id } }));
  assert.deepEqual(largestDesignFirst(items, new Map(), sizes).map((i) => i.row.id), [1, 3, 2, 4]);
  // Un prodotto meno sicuro (scritto solo dal negozio) resta dopo, anche se il suo disegno e' grande.
  assert.deepEqual(largestDesignFirst(items, new Map([[1, 0]]), sizes).map((i) => i.row.id), [3, 2, 4, 1]);
});

test("SQL: grandezza di ogni grafica, misurata o detta da Gemini", options, async () => {
  const { buildPrintSubjectsQuery } = await import("../src/lib/server/catalog-query.ts");
  await client.query("ALTER TABLE catalog_product_prints ADD COLUMN IF NOT EXISTS grandezza text, " +
    "ADD COLUMN IF NOT EXISTS larghezza_relativa real");
  await client.query("UPDATE catalog_product_prints SET larghezza_relativa = 0.4 WHERE id = 10");
  await client.query("UPDATE catalog_product_prints SET grandezza = 'piccola' WHERE id = 50");
  const { sql, params } = buildPrintSubjectsQuery([1, 5], true);
  let index = 0;
  const rows = (await client.query(sql.replace(/\?/g, () => `$${++index}`), params)).rows;
  const size = (id, subject) => rows.find((r) => Number(r.id) === id && r.subjects.includes(subject)).size;
  assert.equal(Number(size(1, "cavallo")).toFixed(2), "0.40");
  assert.equal(Number(size(5, "cavallo")), 0.1);
  assert.equal(size(5, "teschio"), null);
});

test("grandezza di un soggetto: 'cavallo %piccolo' si legge e si riscrive, anche senza Gemini", async () => {
  const { subjectSizeOf } = await import("../src/lib/server/prints.ts");
  assert.deepEqual(["piccola", "gigante", "maxi", "media", "rossa"].map(subjectSizeOf), ["piccolo", "grande", "grande", "standard", null]);
  const [design] = parseDesigns("cavallo %piccolo, teschio");
  assert.deepEqual(design.subjects, ["cavallo", "teschio"]);
  assert.deepEqual(design.sizes, { cavallo: "piccolo" });
  assert.equal(formatDesigns([design]), "cavallo %piccolo, teschio");
  // Senza Gemini: la parola accanto al soggetto, dopo o prima.
  const after = printDesignsFromQuery("felpa con stampa di un cavallo piccolo", TREE).designs;
  assert.deepEqual(after[0].sizes, { cavallo: "piccolo" });
  const beforeWord = printDesignsFromQuery("felpa con stampa di un gigante cavallo", TREE).designs;
  assert.deepEqual(beforeWord[0].sizes, { cavallo: "grande" });
  assert.equal(printDesignsFromQuery("felpa con stampa di un cavallo", TREE).designs[0].sizes, undefined);
  // La parola della grandezza la capisce la stampa: non si cerca nei titoli.
  const words = normalizeWords("felpa con stampa di un cavallo piccolo");
  assert.ok(printPositions("felpa con stampa di un cavallo piccolo", TREE).has(words.indexOf("piccolo")));
  // Il messaggio la dice.
  assert.ok(printLabel({ print_designs: "cavallo %grande" }).includes("cavallo di dimensioni grandi"), printLabel({ print_designs: "cavallo %grande" }));
  // Gemini riceve la regola.
  assert.ok(printPrompt(TREE).includes("GRANDEZZA DI UN SOGGETTO"));
});

function normalizeWords(text) {
  return text.toLowerCase().split(" ").filter(Boolean);
}

test("pulsanti Si': grandezza detta -> anche le altre grandezze (passa al nodo sopra)", () => {
  const ask = (filters) => widenOffers({ sottocategoria: "felpe", ...filters }, FEATURES, TREE)
    .filter((o) => o.kind === "stampa").map((o) => [o.question, o.filters.print_designs ?? null, o.step]);
  const small = ask({ print_designs: "cavallo %piccolo" });
  assert.deepEqual(small[0], ["Vuoi vedere anche felpe con disegno di cavallo (anche di grandezza maggiore)?", "cavallo", 1]);
  assert.ok(small.some(([, d]) => d === "animale %piccolo"), JSON.stringify(small));
  const big = ask({ print_designs: "cavallo %grande" });
  assert.equal(big[0][0], "Vuoi vedere anche felpe con disegno di cavallo (anche di grandezza minore)?");
  assert.equal(ask({ print_designs: "cavallo %standard" })[0][0], "Vuoi vedere anche felpe con disegno di cavallo (anche di altre grandezze)?");
});

test("ordine: conta la grandezza del soggetto chiesto (la capra gigante dentro il paesaggio)", async () => {
  const { designSizes } = await import("../src/lib/server/prints.ts");
  const prints = [
    // 1: paesaggio grande (0.9) con una capra piccola (0.08). 2: capra media da sola. 3: capra senza misura.
    { id: 1, subjects: ["animale", "capra", "montagna"], subject_sizes: [0.08, 0.08, 0.9], size: 0.9 },
    { id: 2, subjects: ["animale", "capra"], subject_sizes: [0.25, 0.25], size: 0.25 },
    { id: 3, subjects: ["animale", "capra", "montagna"], subject_sizes: [null, null, 0.8], size: 0.8 },
  ];
  const sizes = designSizes(prints, { print_designs: "capra" });
  assert.deepEqual([...sizes].sort((a, b) => a[0] - b[0]), [[1, 0.08], [2, 0.25], [3, 0.8]]);
});

test("SQL: grandezza di un soggetto ('capra piccola', 'capra grande')", options, async () => {
  const { buildPrintSubjectsQuery } = await import("../src/lib/server/catalog-query.ts");
  await client.query("ALTER TABLE catalog_print_subjects ADD COLUMN IF NOT EXISTS larghezza_relativa real");
  await client.query("ALTER TABLE catalog_product_prints ADD COLUMN IF NOT EXISTS grandezza text, " +
    "ADD COLUMN IF NOT EXISTS larghezza_relativa real");
  // 107: capra grande (0.4) in un paesaggio. 108: capra da sola, senza misura sua, grafica piccola (0.05).
  // 109: capra senza misura in un paesaggio di 0.5: non si sa se e' grande o piccola.
  const rows = [
    [107, 1070, 0.9, [["capra", 0.4], ["montagna", 0.9]]],
    [108, 1080, 0.05, [["capra", null]]],
    [109, 1090, 0.5, [["capra", null], ["montagna", 0.5]]],
  ];
  for (const [product, print, width, subjects] of rows) {
    await client.query(`INSERT INTO catalog_search (id, title, price, availability, search_colors, visual_colors)
      VALUES ($1, 'Felpa', 50, 1, '{}', '{}')`, [product]);
    await client.query("INSERT INTO catalog_product_prints (id, product_id, descrizione, larghezza_relativa) VALUES ($1, $2, 'capra', $3)",
      [print, product, width]);
    for (const [subject, size] of subjects) {
      await client.query("INSERT INTO catalog_print_subjects VALUES ($1, $2, true, $3)", [print, subject, size]);
    }
  }
  const sized = async (filters, opts) => {
    const { sql, params } = buildCatalogQuery(filters, 50, 0, opts);
    let index = 0;
    const result = await client.query(sql.replace(/\?/g, () => `$${++index}`), params);
    return result.rows.map((r) => r.id).filter((id) => id >= 107).sort((a, b) => a - b);
  };
  const full = { printWidth: true, subjectWidth: true };
  assert.deepEqual(await sized({ print_designs: "capra" }, full), [107, 108, 109]);
  assert.deepEqual(await sized({ print_designs: "capra %grande" }, full), [107]);
  assert.deepEqual(await sized({ print_designs: "capra %piccolo" }, full), [108]);
  assert.deepEqual(await sized({ print_designs: "capra %standard" }, full), []);
  // Catalogo senza la misura dei soggetti: vale quella della grafica.
  assert.deepEqual(await sized({ print_designs: "capra %grande" }, { printWidth: true }), [107, 109]);
  // Escluso con la grandezza: "senza capre grandi".
  assert.deepEqual(await sized({ print_excluded: "capra %grande" }, full), [108, 109]);
  // Le grandezze di ogni soggetto, nello stesso ordine dei soggetti.
  const query = buildPrintSubjectsQuery([107], true, true);
  let index = 0;
  const [row] = (await client.query(query.sql.replace(/\?/g, () => `$${++index}`), query.params)).rows;
  assert.deepEqual(row.subjects, ["capra", "montagna"]);
  assert.deepEqual(row.subject_sizes.map((v) => Number(v).toFixed(1)), ["0.4", "0.9"]);
});

test("logo del marchio che raffigura il soggetto: '#marchio'", () => {
  const [design] = parseDesigns("cavallo, #marchio");
  assert.equal(design.mark, "logo");
  assert.equal(formatDesigns([design]), "cavallo, #marchio");
  assert.ok(printLabel({ print_designs: "cavallo, #marchio" }).includes("cavallo nel logo del marchio"),
    printLabel({ print_designs: "cavallo, #marchio" }));
  // Senza Gemini: "logo a forma di", "che ha come logo un", "un cavallo come logo".
  for (const q of ["felpa con il logo a forma di cavallo", "felpa che ha come logo un animale", "felpa con un cavallo come logo"]) {
    const { designs } = printDesignsFromQuery(q, TREE);
    assert.equal(designs.length, 1, q);
    assert.equal(designs[0].mark, "logo", q);
    assert.ok(!designs[0].subjects.includes("logo del marchio"), q);
  }
  // Un disegno qualsiasi, o il logo DENTRO un disegno, non e' questo.
  assert.equal(printDesignsFromQuery("felpa con stampa di un cavallo", TREE).designs[0].mark, undefined);
  const inside = printDesignsFromQuery("felpa con stampa di un cavallo e il logo dentro", TREE).designs;
  assert.ok(inside.every((d) => !d.mark), JSON.stringify(inside));
  // Pulsante Si': anche i disegni qualsiasi.
  const offers = widenOffers({ sottocategoria: "felpe", print_designs: "cavallo, #marchio" }, FEATURES, TREE)
    .filter((o) => o.kind === "stampa");
  assert.equal(offers[0].question, "Vuoi vedere anche felpe con disegno di cavallo (anche come disegno, non solo nel logo)?");
  assert.equal(offers[0].filters.print_designs, "cavallo");
  assert.ok(printPrompt(TREE).includes("#marchio"));
});

test("SQL: '#marchio' vuole il logo del marchio (catalogo senza la colonna: nessuno)", options, async () => {
  await client.query("ALTER TABLE catalog_product_prints ADD COLUMN IF NOT EXISTS del_marchio boolean");
  await client.query("UPDATE catalog_product_prints SET del_marchio = (id = 50)");
  const run = async (filters, opts) => {
    const { sql, params } = buildCatalogQuery(filters, 50, 0, opts);
    let index = 0;
    const result = await client.query(sql.replace(/\?/g, () => `$${++index}`), params);
    return result.rows.map((r) => r.id).filter((id) => id < 100 || id === 207).sort((a, b) => a - b);
  };
  assert.deepEqual(await run({ print_designs: "cavallo" }, { printBrand: true }), [1, 5, 6]);
  assert.deepEqual(await run({ print_designs: "cavallo, #marchio" }, { printBrand: true }), [5]);
  assert.deepEqual(await run({ print_designs: "cavallo, #marchio" }, {}), []);
  // "Senza un cavallo come logo": via solo il prodotto con il cavallo nel logo (5); gli altri restano.
  const all = await run({}, { printBrand: true });
  assert.deepEqual(await run({ print_excluded: "cavallo, #marchio" }, { printBrand: true }), all.filter((id) => id !== 5));
  // Solo disegno, non il logo.
  assert.deepEqual(await run({ print_designs: "cavallo, #disegno" }, { printBrand: true }), [1, 6]);
  assert.deepEqual(await run({ print_designs: "cavallo, #disegno" }, {}), [1, 5, 6]);
  // 207: un cavallo come logo del marchio E un cavallo stampato: con "#disegno" non esce (troppo incerto).
  await client.query(`INSERT INTO catalog_search (id, title, price, availability, search_colors, visual_colors)
    VALUES (207, 'Felpa', 50, 1, '{}', '{}')`);
  await client.query("INSERT INTO catalog_product_prints (id, product_id, descrizione, del_marchio) VALUES (2070, 207, 'logo', true), (2071, 207, 'cavallo grande', false)");
  await client.query("INSERT INTO catalog_print_subjects (print_id, subject, direct) VALUES (2070, 'cavallo', true), (2071, 'cavallo', true)");
  assert.deepEqual(await run({ print_designs: "cavallo" }, { printBrand: true }), [1, 5, 6, 207]);
  assert.deepEqual(await run({ print_designs: "cavallo, #disegno" }, { printBrand: true }), [1, 6]);
  // Regola generale: la marca di 207 ha un cavallo nel logo, quindi ogni cavallo su un suo prodotto e' il logo.
  // 6 (stessa marca, solo un cavallo stampato) non esce; 1 (altra marca) si'.
  await client.query("UPDATE catalog_search SET brand = 'Cavallino' WHERE id IN (207, 6)");
  assert.deepEqual(await run({ print_designs: "cavallo, #disegno" }, { printBrand: true }), [1]);
  assert.deepEqual(await run({ print_designs: "cavallo" }, { printBrand: true }), [1, 5, 6, 207]);
  // Con la tabella dei simboli dal web vale la tabella, non i loghi letti in foto: "Cavallino" per il web non
  // ha figure -> 6 resta (207 no: il suo logo con il cavallo e' sul prodotto). "Altra" ha un cavallo nel
  // logo (sul web) -> 1 non esce, anche se in foto nessun suo logo e' stato letto.
  await client.query(`CREATE TEMP TABLE IF NOT EXISTS brand_logo_symbols (brand_key text PRIMARY KEY, brand text,
    stato text, soggetti text[])`);
  await client.query(`INSERT INTO brand_logo_symbols VALUES ('cavallino', 'Cavallino', 'nessuna figura', '{}'),
    ('altra', 'Altra', 'figura', '{cavallo,animale,essere vivente}')`);
  await client.query("UPDATE catalog_search SET brand = 'Altra' WHERE id = 1");
  assert.deepEqual(await run({ print_designs: "cavallo, #disegno" }, { printBrand: true, brandSymbols: true }), [6]);
  // Anche con il nodo sopra: "animale, non come logo" toglie le marche con un animale nel logo.
  await client.query("INSERT INTO catalog_print_subjects (print_id, subject, direct) SELECT print_id, 'animale', false FROM catalog_print_subjects WHERE subject = 'cavallo' ON CONFLICT DO NOTHING");
  assert.ok(!(await run({ print_designs: "animale, #disegno" }, { printBrand: true, brandSymbols: true })).includes(1));
  await client.query("DELETE FROM catalog_print_subjects WHERE subject = 'animale' AND NOT direct");
  await client.query("DROP TABLE brand_logo_symbols");
  await client.query("UPDATE catalog_search SET brand = NULL WHERE id IN (207, 6, 1)");
  await client.query("DELETE FROM catalog_print_subjects WHERE print_id IN (2070, 2071)");
  await client.query("DELETE FROM catalog_product_prints WHERE product_id = 207");
  await client.query("DELETE FROM catalog_search WHERE id = 207");
});

test("SQL: 'ma non il logo Lacoste' toglie i Lacoste con un logo visibile, non la marca", options, async () => {
  await client.query("CREATE TEMP TABLE IF NOT EXISTS catalog_product_logos (id int, product_id int, colori text[], tecnica text)");
  await client.query("UPDATE catalog_search SET brand = 'Lacoste' WHERE id IN (1, 6)");
  await client.query("INSERT INTO catalog_product_logos (id, product_id) VALUES (900, 1)");
  const ids = async (filters) => {
    const { sql, params } = buildCatalogQuery(filters, 50, 0, { logos: true });
    let index = 0;
    return (await client.query(sql.replace(/\?/g, () => `$${++index}`), params)).rows.map((r) => r.id).filter((id) => id < 100)
      .sort((a, b) => a - b);
  };
  // Con un disegno chiesto: via tutti i Lacoste (ogni cavallo su un Lacoste sarebbe il logo); 5, altra marca, resta.
  assert.deepEqual(await ids({ print_designs: "cavallo", excluded_logo_brand: "Lacoste" }), [5]);
  // Senza disegno ("felpa senza il logo Lacoste"): via solo 1 (logo visibile); 6, senza logo visibile, resta.
  assert.ok(!(await ids({ excluded_logo_brand: "Lacoste" })).includes(1));
  assert.ok((await ids({ excluded_logo_brand: "Lacoste" })).includes(6));
  await client.query("DELETE FROM catalog_product_logos WHERE id = 900");
  await client.query("UPDATE catalog_search SET brand = NULL WHERE id IN (1, 6)");
});

test("senza Gemini: 'ma non il logo Lacoste' e' il logo, non la marca", async () => {
  const { withExclusionsFromQuery } = await import("../src/lib/server/exclusions.ts");
  const ctx = { categories: null, brands: ["Lacoste", "Nike"], subcategories: [], materials: [], merchants: [] };
  const logo = withExclusionsFromQuery("felpa con un coccodrillo ma non il logo lacoste", {}, ctx);
  assert.equal(logo.excluded_logo_brand, "Lacoste");
  assert.equal(logo.excluded_brand ?? null, null);
  // Se Gemini mette la marca tra le escluse, il logo escluso la toglie.
  assert.equal(withExclusionsFromQuery("felpa con un coccodrillo ma non il logo lacoste", { excluded_brand: "Lacoste" }, ctx)
    .excluded_brand ?? null, null);
  // "Non Nike" resta la marca.
  assert.equal(withExclusionsFromQuery("felpa non nike", {}, ctx).excluded_brand, "Nike");
  assert.ok(printPrompt(TREE).includes("excluded_logo_brand"));
  // La parola "logo" di queste frasi non e' "senza logo" ne' "con logo".
  const fixed = withPrintFilters("felpa con un cavallo ma non il logo lacoste",
    { excluded_logo_brand: "Lacoste", excluded_features: "con logo, cappuccio", print_designs: "cavallo" }, TREE);
  assert.equal(fixed.excluded_features, "cappuccio");
  assert.equal(withPrintFilters("felpa con un cavallo non come logo", { required_features: "con logo", print_designs: "cavallo, #disegno" }, TREE)
    .required_features ?? null, null);
  // "Felpa senza logo" resta senza logo.
  assert.equal(withPrintFilters("felpa senza logo", { excluded_features: "con logo" }, TREE).excluded_features, "con logo");
});

test("solo disegno, non il logo ('#disegno'); il soggetto del logo puo' essere generico", () => {
  const [design] = parseDesigns("cavallo, #disegno");
  assert.equal(design.mark, "disegno");
  assert.equal(formatDesigns([design]), "cavallo, #disegno");
  assert.ok(printLabel({ print_designs: "cavallo, #disegno" }).includes("cavallo (non nel logo del marchio)"));
  for (const q of ["felpa con un cavallo ma non il logo", "felpa con un cavallo, non come logo", "felpa con stampa di un cavallo che non sia il logo"]) {
    const { designs } = printDesignsFromQuery(q, TREE);
    assert.equal(designs[0]?.mark, "disegno", q);
  }
  const offers = widenOffers({ sottocategoria: "felpe", print_designs: "cavallo, #disegno" }, FEATURES, TREE)
    .filter((o) => o.kind === "stampa");
  assert.equal(offers[0].question, "Vuoi vedere anche felpe con disegno di cavallo (anche nel logo del marchio)?");
  // "Il logo di un animale" / "di un essere vivente": i nodi sopra (essere vivente comprende animali e persone).
  assert.equal(printDesignsFromQuery("felpa con il logo di un animale", TREE).designs[0].mark, "logo");
  const living = printDesignsFromQuery("felpa che ha come logo un essere vivente", TREE).designs[0];
  assert.deepEqual([living.subjects, living.mark], [["essere vivente"], "logo"]);
  assert.ok(printPrompt(TREE).includes("#disegno"));
  // "ma non il logo Lacoste": capito dalla stampa; "lacoste" non diventa un filtro sulla marca.
  const q = "felpa con un cavallo ma non il logo lacoste";
  const said = printPositions(q, TREE);
  for (const w of ["non", "il", "logo", "lacoste"]) assert.ok(said.has(q.split(" ").indexOf(w)), w);
});


test("'che non abbiano una persona come logo': esclusione del solo logo con quel soggetto", () => {
  for (const q of ["felpe che non abbiano l'immagine di una persona come logo", "felpa senza un cavallo come logo"]) {
    const { excluded } = printDesignsFromQuery(q, TREE);
    assert.equal(excluded[0]?.mark, "logo", q);
  }
  assert.equal(printDesignsFromQuery("felpa senza cavalli", TREE).excluded[0].mark, undefined);
  // Non e' "senza logo".
  const fixed = withPrintFilters("felpa senza un cavallo come logo", { print_excluded: "cavallo, #marchio", excluded_features: "con logo" }, TREE);
  assert.equal(fixed.excluded_features ?? null, null);
  assert.ok(printPrompt(TREE).includes("NESSUN LOGO CON QUEL SOGGETTO"));
});
