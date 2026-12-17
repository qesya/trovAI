// Facce dei prodotti: formalita', estetica, condizioni e albero delle occasioni filtrano tutte,
// su ogni grado di confidenza (alta, buona, media), con prima i prodotti piu' sicuri. Niente
// ripieghi: se i prodotti sono pochi, le domande simili le prepara Gemini. Lista: quella
// predefinita della pipeline (tests/fixtures/facet-vocabulary.json).
import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";

import { buildCatalogQuery, facetRankings } from "../src/lib/server/catalog-query.ts";
import { compileVocabulary, withFeaturesChecked, withFeaturesFromQuery } from "../src/lib/server/features.ts";
import { coverage } from "../src/lib/server/fallback.ts";
import { queryAndRank, surestFirst } from "../src/lib/server/search-core.ts";

const fixture = (name) => JSON.parse(fs.readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8"));
const FEATURES = fixture("feature-vocabulary.json").filter((row) => row.kind === "caratteristica");
const VOCAB = compileVocabulary([...FEATURES, ...fixture("facet-vocabulary.json")]);
const pick = (filters, ...keys) => Object.fromEntries(keys.map((k) => [k, filters[k] ?? null]));
const splitList = (value) => (value ?? "").split(",").map((v) => v.trim()).filter(Boolean).sort();
const read = (q, filters = {}) => withFeaturesFromQuery(q, { search_keywords: q, ...filters }, VOCAB);

test("formalita' ed estetica filtrano, negazioni su ogni faccia", () => {
  assert.deepEqual(pick(read("qualcosa di elegante"), "formality", "occasion_nodes", "facet_mode"),
    { formality: "elegante", occasion_nodes: null, facet_mode: true });
  assert.deepEqual(pick(read("felpa streetwear"), "aesthetics", "formality"), { aesthetics: "streetwear", formality: null });
  assert.deepEqual(pick(read("felpa niente streetwear"), "aesthetics", "excluded_aesthetics"),
    { aesthetics: null, excluded_aesthetics: "streetwear" });
  assert.equal(read("giacca outdoor da mettere in citta'").aesthetics, "gorpcore");
  assert.equal(read("scarpe non eleganti").excluded_formality, "elegante");
  // I vecchi stili non si usano piu'.
  assert.equal(read("qualcosa di elegante").styles, null);
});

test("occasione: filtra il nodo e il ramo sotto, senza ripieghi", () => {
  const ski = read("zaino per sciare");
  assert.deepEqual(pick(ski, "occasion_nodes", "occasion_scope", "occasion_confidence", "occasion_order", "occasion_steps"),
    { occasion_nodes: "sci", occasion_scope: "sci", occasion_confidence: "alta", occasion_order: null, occasion_steps: null });
  // Caratteristiche e clima dello sci ordinano soltanto.
  assert.deepEqual(splitList(ski.preferred_features), ["impermeabile", "invernale", "termico"]);
  // Anche un nodo non tecnico filtra, con tutto il suo ramo (montagna -> sci).
  const mountain = read("outfit da montagna");
  assert.deepEqual(pick(mountain, "formality", "occasion_scope", "preferred_features"),
    { formality: null, occasion_scope: "montagna, sci", preferred_features: "invernale" });
  // Gemini non sicuro (media): filtra lo stesso; confidenza bassa: l'occasione non si usa.
  assert.equal(read("borsa", { occasion_nodes: "palestra", occasion_confidence: "media" }).occasion_scope, "palestra, boxe, danza, yoga");
  assert.equal(read("qualcosa per una festa", { occasion_nodes: "compleanno", occasion_confidence: "bassa" }).occasion_nodes, null);
  // L'occasione non aggiunge una formalita': la dice gia' l'etichetta dell'occasione.
  const work = read("cosa mettere per una cena di lavoro");
  assert.deepEqual(pick(work, "formality", "occasion_scope", "formality_from_occasion"),
    { formality: null, occasion_scope: "cena di lavoro", formality_from_occasion: null });
  // Una formalita' scritta resta.
  assert.equal(read("qualcosa di elegante per un matrimonio").formality, "elegante");
  // "cena elegante" e' la serata elegante (il nodo vince sulla parola "elegante").
  assert.equal(read("cena elegante").occasion_nodes, "serata elegante");
  // Un nodo escluso toglie tutto il ramo.
  assert.equal(read("felpa non per la palestra").excluded_occasion_nodes, "palestra, boxe, danza, yoga");
});

test("condizioni: filtro, ma una condizione che non vale per la categoria ordina soltanto", () => {
  // La caratteristica vince sulla condizione: "per la pioggia" resta impermeabile.
  assert.deepEqual(pick(read("scarpe per la pioggia"), "required_features", "conditions"),
    { required_features: "impermeabile", conditions: null });
  // Neve per uno zaino: niente filtro, prima gli zaini impermeabili.
  const bag = read("zaino per la neve", { sottocategoria: "zaini", conditions: "neve" });
  assert.deepEqual(pick(bag, "conditions", "required_features", "preferred_features"),
    { conditions: null, required_features: null, preferred_features: "impermeabile" });
  // Una caratteristica chiesta con parole sue resta un filtro anche per uno zaino.
  assert.equal(read("zaino imbottito per la neve", { sottocategoria: "zaini" }).required_features, "imbottito");
  // Per una giacca la neve filtra.
  assert.equal(read("giacca", { sottocategoria: "giacche", conditions: "neve" }).conditions, "neve");
});

test("filtrano solo le caratteristiche dette dall'utente, le altre ordinano", () => {
  // Filtri veri di Gemini (valutazione O02 e D10): le caratteristiche aggiunte da Gemini ordinano.
  const trek = read("scarpe per fare trekking", { product_type: "scarpe", required_features: "impermeabile, traspirante, antiscivolo",
    occasion_nodes: "trekking", occasion_confidence: "alta" });
  assert.deepEqual(pick(trek, "required_features", "occasion_scope"), { required_features: null, occasion_scope: "trekking" });
  assert.deepEqual(splitList(trek.preferred_features), ["antiscivolo", "impermeabile", "traspirante"]);
  const gym = read("borsa da palestra", { sottocategoria: "borse", required_features: "traspirante, tasche",
    occasion_nodes: "palestra", occasion_confidence: "alta" });
  assert.equal(gym.required_features, null);
  assert.equal(gym.occasion_scope, "palestra, boxe, danza, yoga");
  // Scritte dall'utente: restano filtri.
  assert.equal(read("scarpe impermeabili per fare trekking", { required_features: "impermeabile, traspirante",
    occasion_nodes: "trekking", occasion_confidence: "alta" }).required_features, "impermeabile");
  // Anche senza occasione: Gemini aggiunge impermeabile a "zaino imbottito per la neve".
  const bag = read("zaino imbottito per la neve", { sottocategoria: "zaini", conditions: "neve", required_features: "imbottito, impermeabile" });
  assert.deepEqual(pick(bag, "required_features", "conditions", "preferred_features"),
    { required_features: "imbottito", conditions: null, preferred_features: "impermeabile" });
  assert.deepEqual(pick(read("berretto di lana", { required_features: "invernale" }), "required_features", "preferred_features"),
    { required_features: null, preferred_features: "invernale" });
  // Detta con una parola della lista: filtra.
  assert.equal(read("sneakers gore-tex", { required_features: "impermeabile" }).required_features, "impermeabile");
  assert.equal(read("scarpe per la pioggia", { required_features: "impermeabile" }).required_features, "impermeabile");
  // Detta con il nome del capo (tabella delle categorie): filtra.
  assert.equal(withFeaturesChecked("piumino", { sottocategoria: "giacche", required_features: "imbottito" }, VOCAB, ["imbottito"])
    .required_features, "imbottito");
  // Piu' articoli: vale quello che l'utente ha detto nella domanda.
  const outfit = withFeaturesChecked("giacca e scarpe impermeabili", { sub_queries: [
    { sottocategoria: "giacche", required_features: "impermeabile, termico" }, { sottocategoria: "scarpe", required_features: "impermeabile" }] }, VOCAB);
  assert.deepEqual(outfit.sub_queries.map((s) => [s.required_features, s.preferred_features]),
    [["impermeabile", "termico"], ["impermeabile", null]]);
});

test("sinonimi del collo alto: dolcevita, lupetto, turtleneck, roll neck", () => {
  for (const q of ["maglione dolcevita", "maglione a collo alto", "lupetto nero", "maglione turtleneck", "maglione roll neck"]) {
    assert.equal(read(q, { required_features: "collo alto" }).required_features, "collo alto", q);
  }
});

test("leggero dipende dal capo e cede alle altre condizioni di temperatura", () => {
  const cond = (q, sottocategoria) => pick(read(q, { sottocategoria }), "conditions", "excluded_conditions", "preferred_features");
  // Giacca o cappotto leggero: mezza stagione. Maglietta o vestito leggero: per il caldo.
  assert.deepEqual(cond("giacca leggera", "giacche"), { conditions: "mezza stagione", excluded_conditions: null, preferred_features: null });
  assert.equal(cond("cappotto leggero", "cappotti").conditions, "mezza stagione");
  assert.equal(cond("maglietta leggera", "magliette").conditions, "caldo");
  assert.equal(cond("vestito leggero", "abiti").conditions, "caldo");
  // Scarpe e zaini: "leggero" e' il peso, nessuna condizione.
  assert.equal(cond("scarpe leggere", "scarpe").conditions, null);
  assert.equal(cond("zaino leggero", "zaini").conditions, null);
  // Con un'altra temperatura vince quella; "leggera" ordina (prima i capi di mezza stagione).
  assert.deepEqual(cond("giacca calda ma leggera", "giacche"),
    { conditions: "freddo", excluded_conditions: null, preferred_features: "primaverile, autunnale" });
  // Negata: esclusa. Senza categoria nota: niente.
  assert.equal(cond("giacca non leggera", "giacche").excluded_conditions, "mezza stagione");
  assert.equal(cond("giacca leggera", null).conditions, null);
  // Le altre condizioni restano: pioggia (impermeabile) e mezza stagione insieme.
  assert.deepEqual(pick(read("giacca leggera per la pioggia", { sottocategoria: "giacche" }), "conditions", "required_features"),
    { conditions: "mezza stagione", required_features: "impermeabile" });
});

test("calda e tiene caldo: per il freddo, non per il caldo", () => {
  // "Calda" e' la condizione per il freddo (invernale, imbottito o termico), non solo invernale:
  // un piumino senza l'etichetta invernale resta tra i risultati.
  const jacket = read("giacca calda ma leggera", { sottocategoria: "giacche", required_features: "imbottito" });
  assert.deepEqual(pick(jacket, "conditions", "required_features", "preferred_features"),
    { conditions: "freddo", required_features: null, preferred_features: "imbottito, primaverile, autunnale" });
  // Tra voci dello stesso tipo vince la frase piu' lunga.
  assert.equal(read("maglione che tiene caldo").conditions, "freddo");
  assert.equal(read("vestito per quando fa caldo").conditions, "caldo");
  assert.deepEqual(pick(read("maglietta per il caldo"), "required_features", "conditions"), { required_features: "estivo", conditions: null });
  // "Caldo" da solo e' un capo che scalda; il tempo caldo si dice con una frase.
  assert.equal(read("qualcosa di caldo").conditions, "freddo");
  assert.equal(read("un maglione caldo").conditions, "freddo");
  assert.equal(read("qualcosa per quando fa caldo").conditions, "caldo");
  assert.equal(read("vestiti per giornate calde").conditions, "caldo");
  // "Fresco" da solo rinfresca (per il caldo); le serate fresche sono mezza stagione, quelle fredde per il freddo.
  assert.equal(read("qualcosa di fresco da indossare").conditions, "caldo");
  assert.equal(read("una maglietta fresca").conditions, "caldo");
  assert.equal(read("giacca per una serata fresca").conditions, "mezza stagione");
  assert.equal(read("giacca per quando fa fresco").conditions, "mezza stagione");
  assert.equal(read("giacca per una serata fredda").conditions, "freddo");
  assert.equal(read("giacca non per le serate fresche").excluded_conditions, "mezza stagione");
  // Uno zaino non e' "caldo": nessun filtro.
  assert.deepEqual(pick(read("zaino caldo", { sottocategoria: "zaini" }), "conditions", "required_features"),
    { conditions: null, required_features: null });
});

test("piu' articoli: le facce della domanda valgono per tutti", () => {
  const f = withFeaturesChecked("outfit elegante per un matrimonio", {
    sub_queries: [{ sottocategoria: "giacche" }, { sottocategoria: "scarpe", aesthetics: "classico" }],
  }, VOCAB);
  assert.deepEqual(f.sub_queries.map((s) => [s.formality, s.occasion_nodes, s.aesthetics]),
    [["elegante", "matrimonio", null], ["elegante", "matrimonio", "classico"]]);
});

test("query: ogni faccia filtra su alta, buona e media", () => {
  const sql = buildCatalogQuery({ facet_mode: true, formality: "elegante", aesthetics: "minimal", conditions: "pioggia",
    occasion_scope: "sci", excluded_aesthetics: "streetwear" }, 30, 0).sql;
  for (const facet of ["formalita", "estetica", "condizione", "occasione"]) assert.match(sql, new RegExp(`facets -> '${facet}'`));
  assert.equal((sql.match(/found\.value IN \('alta', 'buona', 'media'\)/g) ?? []).length, 4);
  assert.match(sql, /NOT \(aesthetics && ARRAY\[\?\]::text\[\]\)/);
  // Senza facce: la vecchia colonna delle occasioni.
  assert.match(buildCatalogQuery({ occasion_scope: "trekking" }, 30, 0).sql, /occasions && ARRAY/);
});

test("ordine: caratteristiche utili", () => {
  const rows = [
    { id: 1, features: [] }, { id: 2, features: ["impermeabile"] }, { id: 3, features: null },
  ];
  assert.deepEqual([...facetRankings(rows, [{ preferred_features: "impermeabile" }]).features], [[1, 0], [2, 1]]);
});

test("clima opposto: quello chiesto dall'utente vince anche sull'ordine dell'occasione", () => {
  const order = (q, filters = {}) => {
    const f = read(q, filters);
    return { conditions: f.conditions, required: f.required_features, preferred: f.preferred_features };
  };
  // "Per il freddo" e' la condizione (invernale, imbottito o termico), come "calda".
  assert.deepEqual(pick(read("giacca per il freddo"), "conditions", "required_features"), { conditions: "freddo", required_features: null });
  // Mare (caldo, estivo) contro freddo: il clima del mare non ordina piu'.
  assert.deepEqual(order("outfit da mare per il freddo", { occasion_nodes: "mare", occasion_confidence: "alta" }),
    { conditions: "freddo", required: null, preferred: null });
  // Anche con una caratteristica che da' il clima ("invernale").
  assert.deepEqual(order("outfit da mare invernale", { occasion_nodes: "mare", occasion_confidence: "alta" }),
    { conditions: null, required: "invernale", preferred: null });
  // Montagna (freddo) d'estate: il freddo non ordina.
  assert.deepEqual(order("giacca per la montagna per quando fa caldo", { sottocategoria: "giacche", occasion_nodes: "montagna", occasion_confidence: "alta" }),
    { conditions: "caldo", required: null, preferred: null });
  // Condizioni compatibili: il clima dell'occasione ordina (invernale prima).
  assert.deepEqual(order("giacca impermeabile per la montagna", { sottocategoria: "giacche", occasion_nodes: "montagna", occasion_confidence: "alta" }),
    { conditions: null, required: "impermeabile", preferred: "invernale" });
  assert.deepEqual(order("giacca leggera per la montagna", { sottocategoria: "giacche", occasion_nodes: "montagna", occasion_confidence: "alta" }),
    { conditions: "mezza stagione", required: null, preferred: "invernale" });
});

test("sicurezza: prima alta, poi buona, poi media; conta la faccia meno sicura", () => {
  const rows = [
    { id: 1, facets: { condizione: { freddo: "buona" }, formalita: { casual: "alta" } } },
    { id: 2, facets: { condizione: { freddo: "alta" }, formalita: { casual: "alta" } } },
    { id: 3, facets: { condizione: { freddo: "media" }, formalita: { casual: "alta" } } },
    { id: 4, facets: { condizione: { freddo: "alta" }, formalita: { casual: "buona" } } },
  ].map((row) => ({ aesthetics: [], occasion_nodes: [], features: [], ...row }));
  const ranks = facetRankings(rows, [{ facet_mode: true, conditions: "freddo", formality: "casual" }]);
  assert.deepEqual([...ranks.sure], [[1, 1], [2, 2], [3, 0], [4, 1]]);
  const items = [1, 2, 3, 4].map((id) => ({ row: { id }, score: 0, reasons: [] }));
  assert.deepEqual(surestFirst(items, ranks.sure).map((i) => i.row.id), [2, 1, 4, 3]);
  // Estetica e occasione contano anche loro (per l'occasione, il nodo o il ramo sotto).
  const looks = [
    { id: 1, facets: { estetica: { minimal: "media" }, occasione: { sci: "alta" } } },
    { id: 2, facets: { estetica: { minimal: "alta" }, occasione: { montagna: "buona" } } },
  ];
  assert.deepEqual([...facetRankings(looks, [{ facet_mode: true, aesthetics: "minimal", occasion_scope: "montagna, sci" }]).sure],
    [[1, 0], [2, 1]]);
  // Niente che filtra: nessun gruppo.
  assert.equal(facetRankings(rows, [{ facet_mode: true, preferred_features: "invernale" }]).sure.size, 0);
});

test("senza Gemini le parole delle facce sono capite", () => {
  const ctx = { categories: null, brands: [], subcategories: ["zaini", "giacche"], productTypes: [], materials: [], features: VOCAB };
  for (const q of ["zaini per sciare", "giacche per una cena di lavoro", "giacche streetwear", "zaini non per la palestra"]) {
    const filters = read(q);
    const cover = coverage(q, filters, ctx);
    assert.deepEqual(cover.catalogWords, [], `${q}: ${cover.catalogWords}`);
  }
});

// Catalogo finto: facce con la confidenza, come la vista vera.
const ROWS = [
  { id: 1, title: "Giacca da sci", facets: { occasione: { sci: "alta" }, formalita: { "sportivo tecnico": "alta" } }, features: [] },
  { id: 2, title: "Piumino", facets: { occasione: { montagna: "media" }, formalita: { casual: "alta" } }, features: ["invernale"] },
  { id: 3, title: "Giacca tecnica", facets: { formalita: { "sportivo tecnico": "alta" } }, features: [] },
  { id: 4, title: "Felpa", facets: { formalita: { casual: "alta" } }, features: [] },
  { id: 5, title: "Abito", facets: { formalita: { elegante: "media" } }, features: [] },
].map((row) => ({ sku: `s${row.id}`, description: "", product_type: "abbigliamento", sottocategoria: "giacche", price: 50,
  sale_price: null, search_colors: [], visual_colors: [], uncertain_colors: [], disputed_colors: [], styles: [], ...row }));
const list = (value) => (value ?? "").split(",").map((v) => v.trim()).filter(Boolean);
const has = (row, facet, values) => values.some((v) => ["alta", "buona", "media"].includes(row.facets[facet]?.[v]));
function catalog(rows) {
  return async (f) => rows.filter((row) =>
    (!list(f.occasion_scope).length || has(row, "occasione", list(f.occasion_scope))) &&
    (!list(f.formality).length || has(row, "formalita", list(f.formality))) &&
    list(f.conditions).every((c) => has(row, "condizione", [c])) &&
    list(f.required_features).every((x) => row.features.includes(x)));
}
const ids = (ranked) => ranked.items.map((i) => i.row.id);

test("risultati: solo i prodotti dell'occasione e del suo ramo, mai altri", async () => {
  // Giacca per sciare: solo lo sci. Niente montagna, niente giacche tecniche qualsiasi.
  assert.deepEqual(ids(await queryAndRank(read("giacca per sciare"), 30, catalog(ROWS))), [1]);
  assert.deepEqual(ids(await queryAndRank(read("giacca per sciare"), 30, catalog(ROWS.filter((r) => r.id !== 1)))), []);
  // Montagna: il nodo e il ramo sotto (sci), anche con confidenza media.
  assert.deepEqual(ids(await queryAndRank(read("outfit da montagna"), 30, catalog(ROWS))).sort(), [1, 2]);
});

test("risultati: confidenza media inclusa (in fondo, con avviso nel sito)", async () => {
  const sweaters = ROWS.map((row) => ({ ...row, facets: { ...row.facets, condizione: {} } }));
  sweaters[3].facets.condizione = { freddo: "buona" };
  sweaters[4].facets.condizione = { freddo: "media" };
  assert.deepEqual(ids(await queryAndRank(read("felpa calda"), 30, catalog(sweaters))).sort(), [4, 5]);
  assert.deepEqual(ids(await queryAndRank(read("qualcosa di elegante"), 30, catalog(ROWS))), [5]);
});

test("con un'occasione la formalita' filtra solo se l'utente la scrive", () => {
  // Gemini aggiunge "elegante" a teatro: non filtra, basta l'occasione.
  const theatre = read("qualcosa da mettere a teatro", { formality: "elegante", occasion_nodes: "teatro", occasion_confidence: "alta" });
  assert.deepEqual(pick(theatre, "formality", "occasion_scope"), { formality: null, occasion_scope: "teatro" });
  // Scritta dall'utente: resta e vince su quella dell'occasione.
  const mountain = read("outfit elegante per la montagna", { formality: "elegante", occasion_nodes: "montagna", occasion_confidence: "alta" });
  assert.equal(mountain.formality, "elegante");
  assert.equal(mountain.occasion_scope, "montagna, sci");
  // Senza occasione la formalita' capita da Gemini resta ("qualcosa di chic").
  assert.equal(read("qualcosa di chic", { formality: "elegante" }).formality, "elegante");
});
