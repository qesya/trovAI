// Reti di sicurezza sui filtri (prezzo, taglia, caratteristiche indesiderate, modello,
// codice EAN): regole generali che valgono con e senza Gemini. Moduli puri.
import assert from "node:assert/strict";
import { test } from "node:test";

import { categoryMatches, compileCategoryTerms, withCategoryAfterModelDropped } from "../src/lib/server/categories.ts";
import { buildSimilarityQuery, compactKey, EMBEDDING_DIMENSIONS, EMBEDDING_MODEL } from "../src/lib/server/catalog-query.ts";
import {
  fuseWithSimilarity, sameStem, semanticText, withGenderFromQuery, withMaterialFromQuery, withModelChecked, withModelFromQuery, withModelFromTypeTerms,
  withPriceAndSizeFromQuery, withProductCodeFromQuery, withUnwantedFeaturesChecked, withGenericCategory,
  withNotInCatalogChecked, withSharedFiltersInSubQueries, withColorRolesFromQuery,
} from "../src/lib/server/search-core.ts";

const pick = (filters, ...keys) => Object.fromEntries(keys.map((k) => [k, filters[k] ?? null]));

test("prezzo e taglia dalla domanda", () => {
  const read = (q) => pick(withPriceAndSizeFromQuery(q, {}), "min_price", "max_price", "size");
  assert.deepEqual(read("felpe grigie taglia S sotto 150 euro"), { min_price: null, max_price: 150, size: "s" });
  assert.deepEqual(read("giacche nere taglia M"), { min_price: null, max_price: null, size: "m" });
  assert.deepEqual(read("zaini neri sotto 200 €"), { min_price: null, max_price: 200, size: null });
  assert.deepEqual(read("cappotti blu massimo 300€"), { min_price: null, max_price: 300, size: null });
  assert.deepEqual(read("sneakers tra 50 e 100 euro numero 42"), { min_price: 50, max_price: 100, size: "42" });
  assert.deepEqual(read("scarpe oltre 100 euro n. 37,5"), { min_price: 100, max_price: null, size: "37.5" });
  assert.deepEqual(read("jeans tg 32 entro 80 euro"), { min_price: null, max_price: 80, size: "32" });
  assert.deepEqual(read("ciabatte marroni numero 43"), { min_price: null, max_price: null, size: "43" });
  // Niente prezzo o taglia inventati.
  assert.deepEqual(read("borsa taglia unica"), { min_price: null, max_price: null, size: null });
  assert.deepEqual(read("pantaloni fino a 42"), { min_price: null, max_price: null, size: null });
  assert.deepEqual(read("felpe con cappuccio blu"), { min_price: null, max_price: null, size: null });
});

test("prezzo e taglia: i valori di Gemini restano, anche nelle sotto-ricerche", () => {
  const filled = withPriceAndSizeFromQuery("felpe taglia S sotto 150 euro", { max_price: 120, size: "m" });
  assert.deepEqual(pick(filled, "max_price", "size"), { max_price: 120, size: "m" });
  const subs = withPriceAndSizeFromQuery("felpa e jeans sotto 100 euro", { sub_queries: [{ sottocategoria: "felpe" }, { sottocategoria: "jeans", max_price: 60 }] });
  assert.deepEqual(subs.sub_queries.map((s) => s.max_price), [100, 60]);
});

test("caratteristiche indesiderate: solo quelle negate davvero", () => {
  const check = (q, unwanted) => pick(withUnwantedFeaturesChecked(q, { unwanted_features: unwanted }), "unwanted_features", "similar_terms");
  // Richiesta, non rifiutata: diventa una caratteristica voluta.
  assert.deepEqual(check("felpe con cappuccio blu taglia XL", "cappuccio, senza cappuccio"),
    { unwanted_features: null, similar_terms: "cappuccio" });
  assert.deepEqual(check("sneakers impermeabili", "impermeabili, waterproof, gore-tex"),
    { unwanted_features: null, similar_terms: "impermeabili, waterproof, gore tex" });
  // Rifiutata davvero: resta.
  assert.deepEqual(check("felpa nera senza cappuccio", "cappuccio"), { unwanted_features: "cappuccio", similar_terms: null });
  assert.deepEqual(check("giacca non imbottita", "imbottitura"), { unwanted_features: "imbottitura", similar_terms: null });
  // Mai nominata dall'utente ("leggera" non vuol dire "pesante" indesiderato): tolta.
  assert.deepEqual(check("giacca calda ma leggera", "pesante, ingombrante, imbottito"), { unwanted_features: null, similar_terms: null });
  assert.deepEqual(check("costume da bagno", "null"), { unwanted_features: null, similar_terms: null });
  // Le caratteristiche volute gia' indicate restano.
  const kept = withUnwantedFeaturesChecked("felpe con cappuccio", { unwanted_features: "cappuccio", similar_terms: "hoodie" });
  assert.equal(kept.similar_terms, "hoodie, cappuccio");
});

test("un nome di categoria non e' un modello, le parole del modello non sono uno stile", () => {
  const subs = ["sneakers", "giacche", "gilet"];
  // "giubbotto" (dalla tabella delle categorie) non e' un modello: niente "modello non trovato".
  const jacket = withModelChecked("giubbotto imbottito nero con cappuccio",
    { model: "giubbotto", color: "nero", required_features: "cappuccio, imbottito" }, subs, ["giubbotto"]);
  assert.equal(jacket.model, null);
  assert.equal(jacket.required_features, "cappuccio, imbottito");
  // Tolto il "modello", vale la categoria nominata (giubbotto -> giacche), con le caratteristiche.
  const categories = compileCategoryTerms([{ term: "giubbotto", sottocategoria: "giacche", product_type: null, features: [] }]);
  const fromGemini = { model: "giubbotto", color: "nero", required_features: "cappuccio, imbottito" };
  const named = withCategoryAfterModelDropped("giubbotto imbottito nero con cappuccio", fromGemini, jacket, categories);
  assert.deepEqual(pick(named, "model", "sottocategoria", "required_features"),
    { model: null, sottocategoria: "giacche", required_features: "cappuccio, imbottito" });
  // Nome scritto esattamente prima di quello con un errore di battitura: "giubbotto" non e' "giubbetto".
  const both = compileCategoryTerms([{ term: "giubbetto", sottocategoria: "giacche", product_type: null, features: [] },
    { term: "giubbotto", sottocategoria: "giacche", product_type: null, features: [] }]);
  assert.deepEqual(categoryMatches("giubbotto imbottito nero", both, []).map((m) => m.term.term), ["giubbotto"]);
  assert.deepEqual(categoryMatches("giubbotoo nero", both, []).map((m) => m.positions), [[0]]);
  // Un modello vero resta e la categoria non si tocca.
  const kept = withCategoryAfterModelDropped("giubbotto Nuptse", { model: "nuptse" }, { model: "nuptse" }, categories);
  assert.equal(kept.sottocategoria, undefined);
  // Solo il nome del modello: "Retro" nel nome non chiede lo stile vintage.
  const nuptse = withModelChecked("Nuptse Retro 1996", { model: "nuptse retro 1996", aesthetics: "vintage" }, subs);
  assert.deepEqual(pick(nuptse, "model", "aesthetics"), { model: "nuptse retro 1996", aesthetics: null });
  // Con una parola in piu' lo stile e' una richiesta e resta.
  const asked = withModelChecked("Nuptse Retro 1996 stile vintage", { model: "nuptse retro 1996", aesthetics: "vintage" }, subs);
  assert.equal(asked.aesthetics, "vintage");
  // Il modello che non e' una categoria resta (Speedcat anche se Gemini lo mette tra i tipi).
  const speedcat = withModelChecked("Puma Speedcat", { brand: "Puma", model: "Speedcat", type_terms: "speedcat" }, subs);
  assert.equal(speedcat.model, "speedcat");
});

test("modello senza categoria: la categoria indovinata non filtra", () => {
  const subs = ["sneakers", "ballerine", "jeans", "giacche", "gilet", "ciabatte"];
  const speedcat = withModelChecked("Puma Speedcat", {
    brand: "Puma", model: "Speedcat", product_type: "scarpe", sottocategoria: "sneakers", type_terms: "speedcat",
  }, subs);
  assert.deepEqual(pick(speedcat, "model", "sottocategoria", "product_type", "type_terms"),
    { model: "speedcat", sottocategoria: null, product_type: null, type_terms: null });
  // Categoria scritta dall'utente: resta un filtro; dal modello si tolgono marca e categoria.
  const jeans = withModelChecked("Levi's jeans 578", { brand: "Levi's", model: "Levi's jeans 578", sottocategoria: "jeans" }, subs);
  assert.deepEqual(pick(jeans, "model", "sottocategoria"), { model: "578", sottocategoria: "jeans" });
  const levis = withModelChecked("Levi's 578", { brand: "Levi's", model: "578", sottocategoria: "jeans" }, subs);
  assert.deepEqual(pick(levis, "model", "sottocategoria"), { model: "578", sottocategoria: null });
  // "scarpe" nominate: la tipologia resta, la sottocategoria indovinata no.
  const shoes = withModelChecked("scarpe Puma Speedcat", { brand: "Puma", model: "Speedcat", product_type: "scarpe", sottocategoria: "sneakers" }, subs);
  assert.deepEqual(pick(shoes, "sottocategoria", "product_type"), { sottocategoria: null, product_type: "scarpe" });
  // Senza modello non cambia niente.
  const plain = { sottocategoria: "jeans" };
  assert.equal(withModelChecked("jeans neri", plain, subs), plain);
});

test("codice EAN nella domanda e nomi confrontati senza punteggiatura", () => {
  assert.deepEqual(withProductCodeFromQuery("5401157991824", { brand: "x" }), { product_code: "5401157991824", in_stock_only: true });
  assert.equal(withProductCodeFromQuery("ean 0889589132292", {}).product_code, "0889589132292");
  assert.deepEqual(withProductCodeFromQuery("jeans taglia 32", { sottocategoria: "jeans" }), { sottocategoria: "jeans" });
  assert.equal(compactKey("Levi's"), "levis");
  assert.equal(compactKey("levi s"), "levis");
  assert.equal(compactKey("Kinvara 1"), "kinvara1");
  assert.ok(sameStem("giacca", "giacche") && sameStem("cappuccio", "cappucci") && !sameStem("blu", "blue"));
});

test("tipo di capo con un numero: e' un modello", () => {
  const kinvara = withModelFromTypeTerms({ brand: "Saucony", type_terms: "Kinvara, Kinvara 1, running, corsa" });
  assert.deepEqual(pick(kinvara, "model", "type_terms"), { model: "Kinvara 1", type_terms: "running, corsa" });
  assert.deepEqual(pick(withModelFromTypeTerms({ type_terms: "578" }), "model", "type_terms"), { model: "578", type_terms: null });
  // Senza numeri, o con un modello gia' indicato, o con misure come "7/8": niente.
  const plain = { type_terms: "zoccoli, clog" };
  assert.equal(withModelFromTypeTerms(plain), plain);
  const given = { model: "Tasman", type_terms: "Tasman 2" };
  assert.equal(withModelFromTypeTerms(given), given);
  const cropped = { type_terms: "pantaloni 7/8" };
  assert.equal(withModelFromTypeTerms(cropped), cropped);
});

test("genere scritto nella domanda", () => {
  assert.equal(withGenderFromQuery("scarpe da barca da donna", {}).gender, "donna");
  assert.equal(withGenderFromQuery("giacca maschile nera", {}).gender, "uomo");
  assert.equal(withGenderFromQuery("felpa non da donna", {}).gender, undefined);
  assert.equal(withGenderFromQuery("regalo per uomo e donna", {}).gender, undefined);
  assert.equal(withGenderFromQuery("scarpe da donna", { gender: "unisex" }).gender, "unisex"); // vale Gemini
});

test("materiale scritto nella domanda, solo se e' nel catalogo", () => {
  const materials = ["pelle", "lana", "camoscio", "gomma", "cotone", "tela"];
  assert.equal(withMaterialFromQuery("cintura nera in pelle", {}, materials).material, "pelle");
  assert.equal(withMaterialFromQuery("stivali di gomma", {}, materials).material, "gomma");
  assert.equal(withMaterialFromQuery("maglioni neri in lana", {}, materials).material, "lana");
  assert.equal(withMaterialFromQuery("borsa senza pelle", {}, materials).material, undefined);
  assert.equal(withMaterialFromQuery("felpa in seta", {}, materials).material, undefined); // non nel catalogo
  assert.equal(withMaterialFromQuery("felpa lana e cotone", {}, materials).material, undefined); // due: decide Gemini
  assert.equal(withMaterialFromQuery("cintura in pelle", { material: "camoscio" }, materials).material, "camoscio");
});

test("modello dalla domanda quando Gemini non lo indica", () => {
  const subs = ["sneakers", "jeans", "felpe", "giacche", "maglioni", "zaini"];
  const model = (q, filters = {}) => withModelFromQuery(q, filters, subs).model ?? null;
  assert.equal(model("Saucony Kinvara 1", { brand: "Saucony" }), "kinvara 1");
  assert.equal(model("Levi's 578", { brand: "Levi's" }), "578");
  assert.equal(model("jeans 578 baggy"), "578");
  assert.equal(model("Converse Chuck 70"), "chuck 70");
  // Prezzi, taglie, quantita': non sono modelli.
  for (const q of ["felpe taglia 42", "zaini sotto 200 €", "giacca 150 euro", "giacca 150€", "2 felpe nere",
    "voglio 2 felpe", "maglione nero 3 pezzi", "sneakers numero 43"]) {
    assert.equal(model(q), null, q);
  }
  // Modello gia' indicato da Gemini: resta il suo.
  assert.equal(model("Saucony Kinvara 1", { model: "Kinvara" }), "Kinvara");
});

const item = (id, score) => ({ row: { id }, score, reasons: [] });

test("ricerca ibrida: i vettori cambiano solo l'ordine", () => {
  const lexical = [item(1, 50), item(2, 45), item(3, 40), item(4, 35), item(5, 30), item(6, 25)];
  // Il sesto per parole e' il primo per significato: sale, ma nessuno entra o esce.
  const similarity = new Map([[6, 0.9], [1, 0.5], [2, 0.4], [3, 0.3], [4, 0.2], [5, 0.1]]);
  const fused = fuseWithSimilarity(lexical, similarity);
  assert.deepEqual(fused.map((i) => i.row.id).sort(), [1, 2, 3, 4, 5, 6]);
  assert.ok(fused.findIndex((i) => i.row.id === 6) < 5);
  assert.equal(fused[0].row.id, 1); // primo in entrambe le classifiche
  assert.ok(fused.find((i) => i.row.id === 6).reasons.includes("simile per significato"));
  // Stesso ordine nelle due classifiche: ordine invariato.
  const same = new Map([[1, 0.9], [2, 0.8], [3, 0.7], [4, 0.6], [5, 0.5], [6, 0.4]]);
  assert.deepEqual(fuseWithSimilarity(lexical, same).map((i) => i.row.id), [1, 2, 3, 4, 5, 6]);
  // Nessun vettore: tutto come prima.
  assert.equal(fuseWithSimilarity(lexical, new Map()), lexical);
});

test("ricerca ibrida: un prodotto senza vettore resta, in posizione neutra", () => {
  const lexical = [item(1, 50), item(2, 45), item(3, 40)];
  const fused = fuseWithSimilarity(lexical, new Map([[2, 0.9], [3, 0.1]]));
  assert.deepEqual(fused.map((i) => i.row.id).sort(), [1, 2, 3]);
  assert.ok(!fused.find((i) => i.row.id === 1).reasons.includes("simile per significato"));
});

test("somiglianza solo con vettori dello stesso modello e delle stesse dimensioni, per foto e testo", () => {
  const vector = Array(EMBEDDING_DIMENSIONS).fill(0.01);
  const { sql, params } = buildSimilarityQuery([3, 1], vector);
  assert.match(sql, /embedding_model = \? AND embedding_dimensions = \?/);
  assert.match(sql, /text_embedding_model = \? AND text_embedding_dimensions = \?/);
  assert.match(sql, /id = ANY/);
  assert.equal((sql.match(/\?/g) ?? []).length, params.length);
  assert.ok(params.some((p) => Array.isArray(p) && p.join() === "3,1"));
  assert.equal(params.filter((p) => p === EMBEDDING_MODEL).length, 4); // foto e testo, in SELECT e WHERE
  assert.equal(params.filter((p) => p === EMBEDDING_DIMENSIONS).length, 4);
  assert.equal(EMBEDDING_MODEL, "gemini-embedding-2");
  assert.throws(() => buildSimilarityQuery([1], [0.1, 0.2]), /attesi 1536/);
});

test("tre classifiche alla pari: chi e' messo bene su foto e testo vince", () => {
  const lexical = [item(1, 50), item(2, 45), item(3, 40), item(4, 35)];
  // Il 4 e' primo sia per foto sia per testo: supera chi e' primo solo per parole.
  const image = new Map([[4, 0.9], [1, 0.2], [2, 0.3], [3, 0.1]]);
  const text = new Map([[4, 0.8], [1, 0.1], [2, 0.2], [3, 0.3]]);
  const fused = fuseWithSimilarity(lexical, image, text);
  assert.equal(fused[0].row.id, 4);
  assert.deepEqual(fused.map((i) => i.row.id).sort(), [1, 2, 3, 4]);
  // Pari per parole e per foto, primo per testo (es. "GORE-TEX" nella descrizione):
  // vince il testo. A pari merito si resta a pari merito, non conta l'ordine d'arrivo.
  const two = [item(1, 40), item(2, 40)];
  const onlyText = fuseWithSimilarity(two, new Map([[1, 0.5], [2, 0.5]]), new Map([[2, 0.9], [1, 0.1]]));
  assert.equal(onlyText[0].row.id, 2);
  // Senza nessun vettore: tutto come prima.
  assert.equal(fuseWithSimilarity(lexical, new Map(), new Map()), lexical);
});

test("testo per i vettori: frase di Gemini, oppure la domanda", () => {
  assert.equal(semanticText({ use_vectors: true, semantic_query: "piumino leggero" }, "giacca calda"), "piumino leggero");
  // Senza la frase di Gemini: la domanda senza parole di contorno e senza parti negate.
  assert.equal(semanticText({ use_vectors: true, semantic_query: null }, " outfit da montagna "), "outfit montagna");
  assert.equal(semanticText({ use_vectors: true }, "vorrei qualcosa di elegante senza cravatta"), "elegante");
  assert.equal(semanticText({ use_vectors: false, semantic_query: "x" }, "jeans neri"), "");
  assert.equal(semanticText({}, "jeans neri"), "");
});

test("parola generica: tutta la tipologia, non la sottocategoria scelta da Gemini", () => {
  const types = ["abbigliamento", "accessori", "scarpe"];
  const generic = (q, filters) => pick(withGenericCategory(q, filters, types),
    "product_type", "sottocategoria", "type_terms", "similar_terms");

  // "scarpe per la pioggia": Gemini sceglie gli stivali, ma l'utente ha detto solo "scarpe".
  assert.deepEqual(generic("scarpe per la pioggia", {
    product_type: "scarpe", sottocategoria: "stivali", type_terms: "stivali, stivali da pioggia, galosce",
    similar_terms: "impermeabile",
  }), {
    product_type: "scarpe", sottocategoria: null, type_terms: null,
    similar_terms: "impermeabile, stivali, stivali da pioggia, galosce",
  });
  // Anche con un errore di battitura, un sinonimo o un aggettivo accanto alla parola generica.
  assert.equal(generic("scarep impermeabili", { sottocategoria: "sneakers", type_terms: "scarpe impermeabili" }).sottocategoria, null);
  assert.equal(generic("calzature eleganti", { sottocategoria: "mocassini" }).product_type, "scarpe");
  assert.equal(generic("accessori per la palestra", { sottocategoria: "borse" }).product_type, "accessori");
  // Sottocategoria uguale al nome della tipologia ("scarpe"): resta generica.
  assert.equal(generic("scarpe nere", { product_type: "scarpe", sottocategoria: "scarpe" }).sottocategoria, null);

  // La sottocategoria resta se la domanda la nomina davvero.
  const keep = (q, filters) => assert.deepEqual(withGenericCategory(q, filters, types), filters);
  keep("sneakers impermeabili", { product_type: "scarpe", sottocategoria: "sneakers" });
  keep("scarpe da barca da donna", { product_type: "scarpe", sottocategoria: "scarpe da barca" });
  keep("scarpe da ginnastica bianche", { sottocategoria: "sneakers", type_terms: "scarpe da ginnastica, sneakers" });
  keep("giacca calda ma leggera", { product_type: "abbigliamento", sottocategoria: "giacche" });
  keep("piumino", { product_type: "abbigliamento", sottocategoria: "giacche", type_terms: "piumino" });
  // Nessuna parola generica, piu' capi, un modello o una tipologia negata: niente cambia.
  keep("stivali di gomma", { sottocategoria: "stivali" });
  keep("scarpe Kinvara 14", { sottocategoria: "sneakers", model: "Kinvara 14" });
  keep("scarpe e felpa", { sottocategoria: "felpe", sub_queries: [{ sottocategoria: "felpe" }] });
  keep("stivali non scarpe basse", { sottocategoria: "stivali" });
});

test("parola generica con sotto-ricerche della stessa tipologia: una sola ricerca", () => {
  const types = ["abbigliamento", "accessori", "scarpe"];
  // "scarpe per la pioggia": Gemini divide in stivali + scarpe, ma l'utente ha detto solo "scarpe".
  const collapsed = withGenericCategory("scarpe per la pioggia nere", {
    required_features: "impermeabile",
    sub_queries: [
      { product_type: "scarpe", sottocategoria: "stivali", type_terms: "stivali, rain boots", color: "nero" },
      { product_type: "scarpe", sottocategoria: "scarpe", color: "nero" },
    ],
  }, types);
  assert.deepEqual(pick(collapsed, "product_type", "sottocategoria", "color", "required_features", "similar_terms", "sub_queries"), {
    product_type: "scarpe", sottocategoria: null, color: "nero", required_features: "impermeabile",
    similar_terms: "stivali, rain boots", sub_queries: null,
  });
  // Tipologie diverse o un capo nominato: restano separate.
  const different = { sub_queries: [{ product_type: "scarpe", sottocategoria: "sneakers" }, { product_type: "accessori", sottocategoria: "borse" }] };
  assert.deepEqual(withGenericCategory("scarpe e borse nere", different, types), different);
  const namedItem = { sub_queries: [{ product_type: "scarpe", sottocategoria: "stivali" }, { product_type: "scarpe", sottocategoria: "sneakers" }] };
  assert.deepEqual(withGenericCategory("scarpe: stivali o sneakers", namedItem, types), namedItem);
});

test("il livello generale vale per tutte le sotto-ricerche", () => {
  const shared = withSharedFiltersInSubQueries({
    model: "nuptse retro 1996", required_features: "impermeabile", styles: "elegante",
    sub_queries: [{ sottocategoria: "giacche" }, { sottocategoria: "gilet", required_features: "imbottito", model: "altro" }],
  });
  assert.deepEqual(shared.sub_queries.map((s) => pick(s, "model", "required_features", "styles")), [
    { model: "nuptse retro 1996", required_features: "impermeabile", styles: "elegante" },
    { model: "altro", required_features: "imbottito, impermeabile", styles: "elegante" },
  ]);
  // Voci proprie restano solo nella loro sotto-ricerca.
  const own = withSharedFiltersInSubQueries({ sub_queries: [{ sottocategoria: "felpe" }, { sottocategoria: "scarpe", required_features: "impermeabile" }] });
  assert.deepEqual(own.sub_queries.map((s) => s.required_features), [null, "impermeabile"]);
});

test("modello, marca o codice: decide il database, non 'non esiste nel catalogo'", () => {
  assert.equal(withNotInCatalogChecked({ model: "Downpour", not_in_catalog: true }).not_in_catalog, false);
  assert.equal(withNotInCatalogChecked({ brand: "hunter", not_in_catalog: true }).not_in_catalog, false);
  assert.equal(withNotInCatalogChecked({ type_terms: "costume da bagno", not_in_catalog: true }).not_in_catalog, true);
});

test("dove stanno i colori, anche senza Gemini", () => {
  const roles = (q, filters) => pick(withColorRolesFromQuery(q, filters), "color", "color_logic", "color_role", "secondary_color");
  assert.deepEqual(roles("felpa bianca con dettagli neri", { color: "bianco, nero", color_logic: "AND" }),
    { color: "bianco", color_logic: null, color_role: null, secondary_color: "nero" });
  assert.deepEqual(roles("felpa prevalentemente nera", { color: "nero" }),
    { color: "nero", color_logic: null, color_role: "principale", secondary_color: null });
  assert.deepEqual(roles("felpa con il blu e il nero come colori secondari", { color: "blu, nero", color_logic: "AND" }),
    { color: null, color_logic: null, color_role: null, secondary_color: "nero, blu" });
  // Gemini dice "secondario": i colori passano tra i secondari.
  assert.deepEqual(roles("felpa nera", { color: "nero", color_role: "secondario" }),
    { color: null, color_logic: null, color_role: null, secondary_color: "nero" });
  assert.deepEqual(roles("felpa con colore secondario il nero", { color: "nero" }),
    { color: null, color_logic: null, color_role: null, secondary_color: "nero" });
  // "Con cappuccio nera" e' una felpa nera: il cappuccio non e' un dettaglio di colore.
  assert.deepEqual(roles("felpa con cappuccio nera", { color: "nero" }), { color: "nero", color_logic: null, color_role: null, secondary_color: null });
  // Niente da cambiare.
  const plain = { color: "blu, nero", color_logic: "AND" };
  assert.deepEqual(withColorRolesFromQuery("felpa blu e nera", plain), plain);
});

test("colore di una parte precisa: niente filtro sul colore, ordinano i vettori", () => {
  const parts = (q, filters) => pick(withColorRolesFromQuery(q, filters), "color", "part_colors", "use_vectors", "secondary_color");
  // L'aggettivo concorda con la parte (cappuccio, maschile), non con la felpa.
  assert.deepEqual(parts("felpa con il cappuccio nero", { color: "nero" }),
    { color: null, part_colors: "cappuccio nero", use_vectors: true, secondary_color: null });
  assert.deepEqual(parts("felpa con cappuccio di colore nero", { color: "nero" }),
    { color: null, part_colors: "cappuccio nero", use_vectors: true, secondary_color: null });
  // Il colore del capo resta un filtro, quello della parte no.
  assert.deepEqual(parts("felpa grigia con il cappuccio nero", { color: "grigio, nero" }),
    { color: "grigio", part_colors: "cappuccio nero", use_vectors: true, secondary_color: null });
  assert.deepEqual(parts("scarpe con suola bianca", { color: "bianco" }),
    { color: null, part_colors: "suola bianca", use_vectors: true, secondary_color: null });
  assert.deepEqual(parts("felpa bianca con maniche nere", { color: "bianco, nero" }),
    { color: "bianco", part_colors: "maniche nere", use_vectors: true, secondary_color: null });
  // "Nera" concorda con la felpa: e' il colore del capo.
  assert.deepEqual(parts("felpa con cappuccio nera", { color: "nero" }),
    { color: "nero", part_colors: null, use_vectors: null, secondary_color: null });
  // Ambiguo ("giacca con zip nera": nera vale per la giacca e per la zip): decide Gemini.
  assert.equal(parts("giacca con zip nera", { color: "nero" }).color, "nero");
  assert.deepEqual(parts("giacca con zip nera", { color: "nero", part_colors: "zip nero" }),
    { color: null, part_colors: "zip nero", use_vectors: true, secondary_color: null });
  // La frase per i vettori contiene il colore della parte.
  const withSemantic = withColorRolesFromQuery("felpa con il cappuccio nero", { color: "nero", semantic_query: "felpa con cappuccio" });
  assert.equal(withSemantic.semantic_query, "felpa con cappuccio, cappuccio nero");
});
