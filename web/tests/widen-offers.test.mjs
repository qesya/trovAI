// Pulsanti "Si'" senza Gemini: ogni proposta allarga un solo parametro e tiene gli altri.
import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";

import { compileVocabulary } from "../src/lib/server/features.ts";
import { nextSize, pickWidenOffers, widenDecisions, widenOffers, widenReport } from "../src/lib/server/widen-offers.ts";

const fixture = (name) => JSON.parse(fs.readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8"));
const GROUPS = {
  collo: { label: "collo", alternative: true }, maniche: { label: "maniche", alternative: true },
  prestazioni: { label: "prestazioni", alternative: false },
};
const FACETS = compileVocabulary([...fixture("feature-vocabulary.json").filter((r) => r.kind === "caratteristica"),
  ...fixture("facet-vocabulary.json")], GROUPS);
const OLD = compileVocabulary([...fixture("feature-vocabulary.json"),
  ...fixture("occasion-vocabulary.json").map((row) => ({ ...row, kind: "occasione", opposites: [], simili: [] }))], GROUPS);

const byKind = (offers, kind) => offers.filter((o) => o.kind === kind);

test("ogni proposta cambia un solo parametro e tiene tutti gli altri", () => {
  const filters = {
    sottocategoria: "felpe", color: "nero", brand: "Nike", gender: "uomo", size: "s", max_price: 100,
    only_on_sale: true, required_features: "girocollo, impermeabile",
  };
  const offers = widenOffers(filters, FACETS);
  for (const offer of offers) {
    const changed = Object.keys({ ...filters, ...offer.filters })
      .filter((k) => JSON.stringify(filters[k] ?? null) !== JSON.stringify(offer.filters[k] ?? null));
    assert.ok(changed.length >= 1, offer.question);
    for (const key of ["sottocategoria", "brand", "gender"]) assert.equal(offer.filters[key], filters[key], offer.question);
  }
  assert.deepEqual(byKind(offers, "prezzo").map((o) => [o.question, o.filters.max_price, o.filters.size]),
    [["Vuoi vedere anche felpe fino a 120 euro?", 120, "s"]]);
  assert.deepEqual(byKind(offers, "taglia").map((o) => [o.question, o.filters.size, o.filters.max_price]),
    [["Vuoi vedere anche felpe in taglia M?", "m", 100]]);
  assert.deepEqual(byKind(offers, "saldi").map((o) => o.filters.only_on_sale), [null]);
  assert.deepEqual(byKind(offers, "ruolo").map((o) => [o.question, o.filters.color_role]),
    [["Vuoi vedere anche felpe con il nero come colore secondario?", "secondario"]]);
  // Caratteristica: le alternative dello stesso gruppo, l'altra caratteristica resta.
  const features = byKind(offers, "caratteristica").map((o) => o.filters.required_features);
  assert.ok(features.includes("cappuccio, impermeabile"));
  assert.ok(features.every((f) => f.endsWith(", impermeabile")));
  // "impermeabile" e' in un gruppo che si somma: nessuna alternativa.
  assert.ok(!features.some((f) => f.startsWith("girocollo")));
});

test("colori con la 'e' -> con la 'o', tonalita' e nessuna proposta piu' specifica", () => {
  const and = widenOffers({ sottocategoria: "sneakers", color: "bianco, nero", color_logic: "AND" });
  assert.deepEqual(byKind(and, "colori").map((o) => [o.question, o.filters.color_logic, o.filters.color]),
    [["Vuoi vedere anche sneakers bianco o nero?", "OR", "bianco, nero"]]);
  const shade = widenOffers({ sottocategoria: "felpe", color: "marrone", color_shade: "scuro" });
  assert.deepEqual(byKind(shade, "tonalita").map((o) => o.filters.color_shade), ["medio"]);
  // Tono senza colore: chiari/scuri -> anche di tonalita' media; "medio" non si allarga.
  const light = widenOffers({ sottocategoria: "gilet", color_tone: "chiaro" });
  assert.deepEqual(byKind(light, "tonalita").map((o) => [o.question, o.filters.color_tone]),
    [["Vuoi vedere anche gilet di tonalita' media?", "medio"]]);
  assert.deepEqual(byKind(widenOffers({ sottocategoria: "gilet", color_tone: "medio" }), "tonalita"), []);
  assert.deepEqual(byKind(widenOffers({ sottocategoria: "gilet", color_tone: "scuro", excluded_color_tone: "medio" }),
    "tonalita"), []);
  // Senza parametri da allargare: nessuna proposta (mai aggiungere filtri).
  assert.deepEqual(widenOffers({ sottocategoria: "felpe" }, FACETS), []);
  for (const offer of widenOffers({ sottocategoria: "felpe", color: "rosso", max_price: 50, size: "m" }, FACETS)) {
    const added = Object.keys(offer.filters).filter((k) => offer.filters[k] != null
      && !["sottocategoria", "color", "max_price", "size", "color_role"].includes(k));
    assert.deepEqual(added, [], offer.question);
  }
});

test("occasione -> il nodo sopra, stile -> il piu' vicino", () => {
  const node = widenOffers({ sottocategoria: "camicie", occasion_nodes: "aperitivo", occasion_scope: "aperitivo" }, FACETS);
  const [up] = byKind(node, "occasione");
  assert.equal(up.filters.occasion_nodes, "uscita con amici");
  assert.ok(up.filters.occasion_scope.split(", ").includes("aperitivo"), "il nodo sopra comprende quello chiesto");
  const old = widenOffers({ sottocategoria: "giacche", occasions: "sci" }, OLD);
  assert.equal(byKind(old, "occasione")[0].filters.occasions, "montagna");
  const style = widenOffers({ sottocategoria: "felpe", styles: "sportivo" }, OLD);
  assert.equal(byKind(style, "stile")[0].filters.styles, "outdoor");
  const formal = widenOffers({ sottocategoria: "camicie", formality: "elegante" }, FACETS);
  assert.equal(byKind(formal, "stile")[0].filters.formality, "smart casual");
  // Formalita' messa dall'occasione: non e' una richiesta dell'utente da allargare.
  assert.deepEqual(byKind(widenOffers({ formality: "elegante", formality_from_occasion: true }, FACETS), "stile"), []);
});

test("taglia successiva", () => {
  assert.equal(nextSize("s", {}), "m");
  assert.equal(nextSize("XL", {}), "xxl");
  assert.equal(nextSize("42", { product_type: "scarpe" }), "43");
  assert.equal(nextSize("42", { sottocategoria: "pantaloni" }), "44");
  assert.equal(nextSize("31", { sottocategoria: "jeans" }), "32");
  assert.equal(nextSize("taglia unica", {}), null);
});

test("si mostrano al massimo 2 proposte, quelle che aggiungono piu' prodotti, una per tipo", () => {
  const offers = [
    { kind: "prezzo", question: "a", filters: {} }, { kind: "caratteristica", question: "b", filters: {} },
    { kind: "caratteristica", question: "c", filters: {} }, { kind: "taglia", question: "d", filters: {} },
    { kind: "saldi", question: "e", filters: {} },
  ];
  assert.deepEqual(pickWidenOffers(offers, [3, 9, 8, 0, 1]).map((o) => [o.question, o.count]), [["b", 9], ["a", 3]]);
  assert.deepEqual(pickWidenOffers(offers, [0, 0, 0, 0, 0]), []);
});

test("stile vicino scritto da Gemini nella pipeline (estetica e formalita')", () => {
  const rows = fixture("facet-vocabulary.json").map((r) =>
    r.kind === "estetica" && r.key === "streetwear" ? { ...r, simili: ["boho", "minimal"] }
      : r.kind === "formalita" && r.key === "elegante" ? { ...r, simili: ["casual"] } : r);
  const vocab = compileVocabulary([...fixture("feature-vocabulary.json").filter((r) => r.kind === "caratteristica"), ...rows], GROUPS);
  const look = byKind(widenOffers({ sottocategoria: "felpe", aesthetics: "streetwear" }, vocab), "stile");
  assert.deepEqual(look.map((o) => [o.question, o.filters.aesthetics]), [["Vuoi vedere anche felpe in stile boho?", "boho"]]);
  // Il vicino escluso dall'utente si salta.
  const skip = byKind(widenOffers({ sottocategoria: "felpe", aesthetics: "streetwear", excluded_aesthetics: "boho" }, vocab), "stile");
  assert.deepEqual(skip.map((o) => o.filters.aesthetics), ["minimal"]);
  // Senza simili nella pipeline: nessuna proposta sullo stile (mai inventata).
  assert.deepEqual(byKind(widenOffers({ sottocategoria: "felpe", aesthetics: "minimal" }, vocab), "stile"), []);
  // Formalita': prima i simili di Gemini, poi la scala.
  assert.equal(byKind(widenOffers({ formality: "elegante" }, vocab), "stile")[0].filters.formality, "casual");
});

test("resoconto dei pulsanti Si': una riga per proposta, con il motivo se non mostrata", () => {
  const offers = [
    { kind: "prezzo", question: "Vuoi vedere anche felpe nere fino a 120 euro?", filters: {} },
    { kind: "ruolo", question: "Vuoi vedere anche felpe con il nero come colore secondario?", filters: {} },
    { kind: "taglia", question: "Vuoi vedere anche felpe nere in taglia M?", filters: {} },
  ];
  const decisions = widenDecisions(offers, [0, 1, -1]);
  // Le stesse regole di pickWidenOffers.
  assert.deepEqual(pickWidenOffers(offers, [0, 1, -1]).map((o) => o.kind), ["ruolo"]);
  const report = widenReport("felpe nere", decisions);
  assert.match(report, /provati 3, mostrati 1/);
  assert.match(report, /\+ Vuoi vedere anche felpe con il nero come colore secondario\? \(\+1 prodotti\)/);
  assert.match(report, /fino a 120 euro\? \(\+0 prodotti\): nessun prodotto nuovo/);
  assert.match(report, /taglia M\? \(\+0 prodotti\): non contata/);
  assert.equal(widenReport("felpe", []), "Pulsanti Si' per \"felpe\": nessun filtro da allargare");
});

test("logo piccolo -> anche standard o grande (e viceversa), mai una stampa", () => {
  const vocab = compileVocabulary(fixture("feature-vocabulary.json").filter((r) => r.kind === "caratteristica"),
    { ...GROUPS, logo: { label: "grandezza del logo", alternative: true }, decorazioni: { label: "decorazioni", alternative: false } });
  const small = byKind(widenOffers({ sottocategoria: "felpe", required_features: "logo piccolo" }, vocab), "caratteristica");
  assert.deepEqual(small.map((o) => o.filters.required_features).sort(), ["logo grande", "logo standard"]);
  const big = byKind(widenOffers({ sottocategoria: "felpe", required_features: "logo grande" }, vocab), "caratteristica");
  assert.deepEqual(big.map((o) => o.filters.required_features).sort(), ["logo piccolo", "logo standard"]);
  // "con logo" e le stampe si sommano: nessuna alternativa.
  assert.deepEqual(byKind(widenOffers({ sottocategoria: "felpe", required_features: "con logo" }, vocab), "caratteristica"), []);
});
