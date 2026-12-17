// Occasioni d'uso (trekking, matrimonio, cena di lavoro...): filtro piu' stretto dello stile,
// con le occasioni piu' specifiche comprese e la risalita alla voce piu' generale.
// Lista: quella predefinita della pipeline (tests/fixtures/occasion-vocabulary.json).
import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";

import { buildCatalogQuery } from "../src/lib/server/catalog-query.ts";
import { compileVocabulary, withFeaturesChecked, withFeaturesFromQuery } from "../src/lib/server/features.ts";
import { withGenericRequest } from "../src/lib/server/generic-request.ts";
import { queryAndRank } from "../src/lib/server/search-core.ts";

const fixture = (name) => JSON.parse(fs.readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8"));
const OCCASIONS = fixture("occasion-vocabulary.json")
  .map((row) => ({ ...row, kind: "occasione", opposites: [], simili: [] }));
const VOCAB = compileVocabulary([...fixture("feature-vocabulary.json"), ...OCCASIONS]);
const OLD_VOCAB = compileVocabulary(fixture("feature-vocabulary.json"));
const pick = (filters, ...keys) => Object.fromEntries(keys.map((k) => [k, filters[k] ?? null]));
const read = (q, filters = {}, vocab = VOCAB) => withFeaturesFromQuery(q, filters, vocab);

test("l'occasione detta dall'utente, anche senza Gemini", () => {
  const cases = {
    trekking: ["scarpe da trekking", "scarponi per un'escursione", "giacca per hiking"],
    montagna: ["outfit da montagna", "cosa mettere per la settimana bianca"],
    sci: ["giacca da sci", "pantaloni per sciare"],
    palestra: ["scarpe per la palestra", "borsa per l'allenamento"],
    corsa: ["scarpe da running", "maglia per correre"],
    matrimonio: ["qualcosa di elegante per un matrimonio", "abito per le nozze"],
    "cena di lavoro": ["cosa mettere per una cena di lavoro", "camicia per una cena con clienti"],
    "uscita con amici": ["outfit per uscire al bar con gli amici", "qualcosa per un aperitivo"],
    mare: ["sandali per il mare", "borsa da spiaggia"],
  };
  for (const [occasion, queries] of Object.entries(cases)) {
    for (const q of queries) assert.equal(read(q).occasions, occasion, q);
  }
});

test("l'occasione comprende quelle piu' specifiche e toglie lo stile ampio che la contiene", () => {
  const ceremony = read("vestito per una cerimonia");
  assert.deepEqual(pick(ceremony, "occasions", "occasion_scope", "styles"),
    { occasions: "cerimonia", occasion_scope: "cerimonia, matrimonio", styles: null });
  // "elegante ... matrimonio": vale l'occasione, lo stile elegante resta solo come riserva.
  const wedding = read("qualcosa di elegante per un matrimonio");
  assert.deepEqual(pick(wedding, "occasions", "occasion_scope", "styles", "similar_styles"),
    { occasions: "matrimonio", occasion_scope: "matrimonio", styles: null, similar_styles: null });
  // Gemini mette anche la voce piu' generale: si tiene la piu' specifica.
  assert.equal(read("", { occasions: "cerimonia, matrimonio", styles: "elegante" }).occasions, "matrimonio");
  assert.equal(read("", { occasions: "cerimonia, matrimonio", styles: "elegante" }).styles, null);
  // Uno stile che non contiene l'occasione resta un filtro.
  assert.equal(read("", { occasions: "uscita con amici", styles: "streetwear" }).styles, "streetwear");
});

test("piu' occasioni insieme: basta una", () => {
  const mat = read("tappetino per palestra e yoga");
  assert.deepEqual(pick(mat, "occasions", "occasion_scope"),
    { occasions: "palestra, yoga", occasion_scope: "palestra, yoga" });
  assert.match(buildCatalogQuery(mat, 30, 0).sql, /occasions && ARRAY\[\?, \?\]::text\[\]/);
});

test("formale e informale restano separati", () => {
  const work = read("cosa mettere per una cena di lavoro");
  const friends = read("cosa mettere per uscire al bar con gli amici");
  assert.equal(work.occasion_scope, "cena di lavoro");
  assert.equal(friends.occasion_scope, "uscita con amici");
  // "serata" da sola non vuol dire elegante: una serata con gli amici e' informale.
  assert.deepEqual(pick(read("outfit per una serata con gli amici"), "occasions", "styles"),
    { occasions: "uscita con amici", styles: null });
});

test("occasione negata: via chi ce l'ha, anche nelle piu' specifiche", () => {
  const f = read("giacca non da cerimonia");
  assert.deepEqual(pick(f, "occasions", "excluded_occasions"),
    { occasions: null, excluded_occasions: "cerimonia, matrimonio" });
  assert.match(buildCatalogQuery(f, 30, 0).sql, /NOT \(occasions && ARRAY\[\?, \?\]::text\[\]\)/);
  assert.equal(read("", { unwanted_features: "palestra" }).excluded_occasions, "palestra");
});

test("negazioni di occasioni e stili, dette in tanti modi", () => {
  const cases = [
    // Occasione negata: solo quell'occasione (e le piu' specifiche), non tutto lo stile ampio.
    ["giacca non da cerimonia", { excluded_occasions: "cerimonia, matrimonio", excluded_styles: null }],
    ["scarpe non da trekking", { excluded_occasions: "trekking", excluded_styles: null }],
    ["niente da palestra", { excluded_occasions: "palestra", excluded_styles: null }],
    ["outfit non per la palestra", { excluded_occasions: "palestra", excluded_styles: null }],
    ["giacca che non sia da sci", { excluded_occasions: "sci" }],
    ["scarpe tranne quelle da calcio", { excluded_occasions: "calcio", occasions: null }],
    ["evita le cose da mare", { excluded_occasions: "mare", occasions: null }],
    ["non per stare in casa", { excluded_occasions: "casa" }],
    // Stile voluto e occasione esclusa insieme: lo stile resta.
    ["scarpe sportive ma non da corsa", { styles: "sportivo", excluded_occasions: "corsa", excluded_styles: null }],
    ["abito elegante ma non per un matrimonio", { styles: "elegante", excluded_occasions: "matrimonio" }],
    ["scarpe da montagna ma non da sci", { occasion_scope: "montagna", excluded_occasions: "sci" }],
    // Stile negato: via anche le sue occasioni.
    ["felpa non sportiva", { excluded_styles: "sportivo",
      excluded_occasions: "palestra, corsa, calcio, tennis, yoga, ciclismo, nuoto" }],
    ["scarpe senza stile sportivo", { styles: null, excluded_styles: "sportivo" }],
    ["qualcosa di non elegante", { excluded_styles: "elegante",
      excluded_occasions: "cerimonia, matrimonio, ufficio, cena di lavoro, colloquio, serata elegante" }],
    // ...tranne l'occasione chiesta esplicitamente.
    ["giacca non elegante per l'ufficio", { excluded_styles: "elegante", occasion_scope: "ufficio, cena di lavoro, colloquio",
      excluded_occasions: "cerimonia, matrimonio, serata elegante", occasion_steps: null }],
  ];
  for (const [q, expected] of cases) assert.deepEqual(pick(read(q), ...Object.keys(expected)), expected, q);
  // Gemini mette l'occasione negata tra le indesiderate: non esclude lo stile ampio.
  assert.deepEqual(pick(read("", { unwanted_features: "palestra" }), "excluded_occasions", "excluded_styles"),
    { excluded_occasions: "palestra", excluded_styles: null });
});

test("catalogo senza occasioni (pipeline non aggiornata): resta lo stile, nessun filtro sulle occasioni", () => {
  const f = read("scarpe per la palestra", {}, OLD_VOCAB);
  assert.deepEqual(pick(f, "styles", "occasions", "occasion_scope"), { styles: "sportivo", occasions: null, occasion_scope: null });
  assert.doesNotMatch(buildCatalogQuery(f, 30, 0).sql, /occasions/);
  const off = withFeaturesChecked("scarpe da trekking", { occasions: "trekking", occasion_scope: "trekking" }, null);
  assert.equal(off.occasion_scope, null);
});

test("piu' articoli: l'occasione vale per tutti", () => {
  const f = withFeaturesChecked("outfit da montagna", {
    sub_queries: [{ sottocategoria: "giacche" }, { sottocategoria: "cappelli", occasions: "sci" }],
  }, VOCAB);
  assert.deepEqual(f.sub_queries.map((s) => s.occasion_scope), ["montagna, sci", "sci"]);
  // Le categorie scelte da Gemini diventano una ricerca in tutto il catalogo, con l'occasione.
  const generic = withGenericRequest("outfit da montagna", withFeaturesChecked("outfit da montagna", {
    sub_queries: [{ sottocategoria: "giacche" }, { sottocategoria: "stivali" }],
  }, VOCAB), { subcategories: new Set(), productTypes: new Set() });
  assert.deepEqual(pick(generic, "generic_request", "occasion_scope", "sottocategoria"),
    { generic_request: true, occasion_scope: "montagna, sci", sottocategoria: null });
});

// Catalogo finto: filtra per colore, stili e occasioni come la query vera.
const ROWS = [
  { id: 1, title: "Completo blu", search_colors: ["blu"], styles: ["elegante"], occasions: ["cerimonia"] },
  { id: 2, title: "Mocassini", search_colors: ["nero"], styles: ["elegante"], occasions: ["ufficio"] },
  { id: 3, title: "Camicia bianca", search_colors: ["bianco"], styles: ["elegante"], occasions: [] },
  { id: 4, title: "Scarponi", search_colors: ["marrone"], styles: ["outdoor"], occasions: ["trekking"] },
  { id: 5, title: "Felpa", search_colors: ["grigio"], styles: ["sportivo"], occasions: ["uscita con amici"] },
].map((row) => ({ sku: `s${row.id}`, description: "", product_type: "abbigliamento", sottocategoria: null, price: 50,
  sale_price: null, visual_colors: [], uncertain_colors: [], disputed_colors: [], features: [], ...row }));
const list = (value) => (value ?? "").split(",").map((f) => f.trim()).filter(Boolean);
async function fakeQuery(filters) {
  return ROWS.filter((row) =>
    (!filters.color || row.search_colors.includes(filters.color)) &&
    (!filters.styles || [...list(filters.styles), ...list(filters.similar_styles)].some((s) => row.styles.includes(s))) &&
    (!filters.occasion_scope || list(filters.occasion_scope).some((o) => row.occasions.includes(o))) &&
    !list(filters.excluded_occasions).some((o) => row.occasions.includes(o)) &&
    !list(filters.excluded_styles).some((s) => row.styles.includes(s)));
}
const ids = (ranked) => ranked.items.map((i) => i.row.id).sort();

const order = (ranked) => ranked.items.map((i) => i.row.id);

test("risultati: solo l'occasione chiesta (o le piu' specifiche), nessun gruppo di riserva", async () => {
  // Matrimonio: nessun prodotto, niente cerimonia o eleganti al loro posto (ci pensano le domande simili).
  assert.deepEqual(order(await queryAndRank(read("per un matrimonio"), 30, fakeQuery)), []);
  // Cerimonia: il completo da cerimonia, nient'altro.
  assert.deepEqual(order(await queryAndRank(read("cerimonia"), 30, fakeQuery)), [1]);
  // Stile escluso: mai.
  const notElegant = await queryAndRank(read("giacca non elegante per l'ufficio"), 30, fakeQuery);
  assert.ok(notElegant.items.every((i) => !i.row.styles.includes("elegante")));
  // Informale senza prodotti con quel colore: nessuna alternativa.
  assert.deepEqual(ids(await queryAndRank({ ...read("aperitivo con amici"), color: "blu" }, 30, fakeQuery)), []);
});
