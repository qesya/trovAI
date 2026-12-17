// Richieste generiche ("outfit da montagna"): una sola ricerca in tutto il catalogo,
// gli articoli nominati dall'utente restano separati. Moduli puri.
import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";

import { compileCategoryTerms, withNamedSubcategoryChecked, withoutCategoryKeywords } from "../src/lib/server/categories.ts";
import {
  diversifyByCategory, exactStyleFirst, isGenericRequest, namedCategories, withGenericRequest,
} from "../src/lib/server/generic-request.ts";

const CATEGORIES = compileCategoryTerms(JSON.parse(fs.readFileSync(new URL("./fixtures/category-vocabulary.json", import.meta.url), "utf8")));
const SUBCATEGORIES = ["giacche", "stivali", "felpe", "cappelli", "gilet", "abiti", "camicie", "mocassini", "borse"];
const named = (q) => namedCategories(q, CATEGORIES, [], SUBCATEGORIES);
const outdoor = { styles: "outdoor", similar_styles: "sportivo", use_vectors: true };
// Come le divide Gemini.
const MOUNTAIN = {
  semantic_query: "outfit da montagna",
  sub_queries: ["giacche", "stivali", "felpe", "cappelli"].map((sottocategoria) => ({ sottocategoria, ...outdoor })),
};

test("richiesta generica: una sola ricerca in tutto il catalogo con lo stile chiesto", () => {
  const filters = withGenericRequest("outfit da montagna", MOUNTAIN, named("outfit da montagna"));
  assert.equal(filters.sub_queries, null);
  assert.deepEqual([filters.sottocategoria, filters.styles, filters.similar_styles, filters.generic_request],
    [null, "outdoor", "sportivo", true]);
  assert.equal(filters.semantic_query, "outfit da montagna");
});

test("articoli nominati dall'utente: restano ricerche separate", () => {
  const q = "una giacca e un cappello outdoor";
  const subs = { sub_queries: [{ sottocategoria: "giacche", ...outdoor }, { sottocategoria: "cappelli", ...outdoor }] };
  assert.equal(isGenericRequest(q), false);
  assert.deepEqual(withGenericRequest(q, subs, named(q)), subs);
  // Un outfit con un articolo nominato: quello resta, gli altri scelti da Gemini diventano generici.
  const mixed = withGenericRequest("outfit da montagna con gli stivali", MOUNTAIN, named("outfit da montagna con gli stivali"));
  assert.deepEqual(mixed.sub_queries.map((s) => [s.sottocategoria ?? null, s.generic_request ?? null]),
    [["stivali", null], [null, true]]);
});

test("richiesta generica senza stile ne' caratteristiche: le categorie di Gemini restano", () => {
  const subs = { sub_queries: [{ sottocategoria: "giacche" }, { sottocategoria: "felpe" }] };
  assert.deepEqual(withGenericRequest("qualcosa da mettere", subs, named("qualcosa da mettere")), subs);
});

test("una sola ricerca: via la sottocategoria scelta da Gemini, non quella nominata", () => {
  const elegant = withGenericRequest("qualcosa di elegante per un matrimonio",
    { sottocategoria: "abiti", product_type: "abbigliamento", styles: "elegante" }, named("qualcosa di elegante"));
  assert.deepEqual([elegant.sottocategoria, elegant.product_type, elegant.generic_request], [null, "abbigliamento", true]);
  const jacket = { sottocategoria: "giacche", styles: "elegante" };
  assert.deepEqual(withGenericRequest("qualcosa tipo una giacca elegante", jacket, named("qualcosa tipo una giacca elegante")), jacket);
  // Senza parole generiche Gemini puo' aver capito un capo che non conosciamo: resta.
  const kway = { sottocategoria: "giacche", required_features: "impermeabile" };
  assert.deepEqual(withGenericRequest("kway impermeabile", kway, named("kway impermeabile")), kway);
});

test("categorie variate senza perdere la pertinenza: mai tre di fila della stessa", () => {
  const item = (id, sottocategoria) => ({ row: { id, sottocategoria }, score: 1, reasons: [] });
  const items = [item(1, "giacche"), item(2, "giacche"), item(3, "giacche"), item(4, "stivali"), item(5, "gilet"),
    item(6, "sandali")];
  // I sandali, poco pertinenti, restano in fondo: si sposta solo la terza giacca.
  assert.deepEqual(diversifyByCategory(items).map((i) => i.row.id), [1, 2, 4, 3, 5, 6]);
});

test("prima lo stile esatto, poi quello simile, anche quando si variano le categorie", () => {
  const item = (id, sottocategoria) => ({ row: { id, sottocategoria }, score: 1, reasons: [] });
  const items = [item(1, "sandali"), item(2, "giacche"), item(3, "giacche"), item(4, "giacche"), item(5, "gilet")];
  const byStyle = new Map([[2, 1], [3, 1], [4, 1], [5, 1], [1, 0]]);            // i sandali sono solo di stile simile
  const ordered = exactStyleFirst(items, byStyle);
  assert.deepEqual(ordered.map((i) => i.row.id), [2, 3, 4, 5, 1]);
  assert.deepEqual(diversifyByCategory(ordered, (i) => byStyle.get(i.row.id) > 0).map((i) => i.row.id), [2, 3, 5, 4, 1]);
});

test("sottocategoria scritta dall'utente: vince su quella scelta da Gemini", () => {
  const check = (q, filters) => {
    const f = withNamedSubcategoryChecked(q, filters, CATEGORIES);
    return [f.product_type, f.sottocategoria];
  };
  // Filtri veri di Gemini (valutazione D10): "borsa" ma Gemini sceglie gli zaini.
  assert.deepEqual(check("borsa da palestra", { product_type: "accessori", sottocategoria: "zaini" }), ["accessori", "borse"]);
  assert.deepEqual(check("giacca calda", { product_type: "abbigliamento", sottocategoria: "cappotti" }), ["abbigliamento", "giacche"]);
  // Parole generiche: decide Gemini ("scarpe eleganti" -> mocassini; "piumino" -> giacche).
  assert.deepEqual(check("scarpe eleganti", { product_type: "scarpe", sottocategoria: "mocassini" }), ["scarpe", "mocassini"]);
  assert.deepEqual(check("piumino", { product_type: "abbigliamento", sottocategoria: "giacche" }), ["abbigliamento", "giacche"]);
  // Stessa sottocategoria, nessuna categoria nominata, due categorie, piu' articoli: niente cambia.
  assert.deepEqual(check("zaino per la scuola", { product_type: "accessori", sottocategoria: "zaini" }), ["accessori", "zaini"]);
  assert.deepEqual(check("qualcosa per la palestra", { product_type: "accessori", sottocategoria: "borse" }), ["accessori", "borse"]);
  assert.deepEqual(check("borsa e zaino", { product_type: "accessori", sottocategoria: "zaini" }), ["accessori", "zaini"]);
  assert.deepEqual(check("borsa", { sottocategoria: "zaini", sub_queries: [{ sottocategoria: "borse" }] }), [undefined, "zaini"]);
  // Categoria negata: non conta come nominata.
  assert.deepEqual(check("zaino che non sia una borsa", { product_type: "accessori", sottocategoria: "zaini" }), ["accessori", "zaini"]);
});

test("parole chiave di categoria: non filtrano mai, ordinano", () => {
  const check = (filters) => {
    const f = withoutCategoryKeywords(filters, CATEGORIES);
    return [f.search_keywords ?? null, f.similar_terms ?? null];
  };
  // Filtri veri di Gemini: "abbigliamento" escludeva il cappello da "outfit da montagna".
  assert.deepEqual(check({ search_keywords: "abbigliamento" }), [null, "abbigliamento"]);
  assert.deepEqual(check({ search_keywords: "abbigliamento, tecnico", similar_terms: "pile" }), ["tecnico", "pile, abbigliamento"]);
  // Anche scritte dall'utente: la categoria la filtra gia' la sottocategoria.
  assert.deepEqual(check({ search_keywords: "pantofole, ciabatte", sottocategoria: "ciabatte" }), [null, "pantofole, ciabatte"]);
  assert.deepEqual(check({ search_keywords: "scarpe" }), [null, "scarpe"]);
  // Non di categoria (modelli, marche, stile): restano.
  assert.deepEqual(check({ search_keywords: "578" }), ["578", null]);
  assert.deepEqual(check({ search_keywords: "tecnico, traspirante" }), ["tecnico, traspirante", null]);
  // Anche negli articoli di un outfit.
  assert.equal(withoutCategoryKeywords({ sub_queries: [{ search_keywords: "accessori" }] }, CATEGORIES).sub_queries[0].search_keywords, null);
});
