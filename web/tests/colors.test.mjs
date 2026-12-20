// Colori: parole dell'utente -> colori del catalogo, simili e livelli di corrispondenza.
import assert from "node:assert/strict";
import { test } from "node:test";

import { canonicalColor, colorConjunction, colorMatch, colorsInQuery, colorPlural, colorWordForms, excludedToneInQuery, namesAColor, shadeInQuery, toneColors, toneInQuery, typoColor } from "../src/lib/colors.ts";
import { rankProducts } from "../src/lib/server/ranking.ts";
import { withColorsFromQuery, withSingleSubQueryMerged } from "../src/lib/server/search-core.ts";

test("le parole dei colori diventano colori del catalogo", () => {
  for (const [word, expected] of [
    ["nera", "nero"], ["Neri", "nero"], ["bianche", "bianco"], ["grigia", "grigio"], ["blu", "blu"],
    ["rossa", "rosso"], ["rosa", "rosa"], ["verdi", "verde"], ["marroni", "marrone"], ["black", "nero"],
    ["cuoio", "marrone"], ["senape", null],
  ]) {
    assert.equal(canonicalColor(word), expected, word);
  }
});

test("livelli: esatto, visibile nella foto; i colori simili non contano", () => {
  assert.equal(colorMatch("marrone", ["marrone"], []), "exact");
  assert.equal(colorMatch("marrone", ["beige"], []), null);
  assert.equal(colorMatch("bianco", ["beige"], []), null);
  assert.equal(colorMatch("nero", ["bianco"], ["bianco", "nero"]), "visible");
  assert.equal(colorMatch("verde", ["nero"], []), null);
  assert.equal(colorMatch("marrone", [], ["marrone"]), "probable");
  assert.equal(colorMatch("nero", [], ["marrone", "nero"]), "visible");
});

const product = (id, searchColors, visualColors = []) => ({
  id, title: "Felpa", sottocategoria: "felpe", color: searchColors[0] ?? null,
  search_colors: searchColors, visual_colors: visualColors,
});

test("ordinamento: colore confermato, poi probabile dalla foto; il beige non conta per il marrone", () => {
  const rows = [product(1, ["beige"]), { ...product(3, []), visual_colors: ["marrone"] }, product(2, ["marrone"])];
  const ranked = rankProducts(rows, { color: "marrone" });
  assert.deepEqual(ranked.slice(0, 2).map((r) => rows[r.position].id), [2, 3]);
  assert.ok(ranked.find((r) => rows[r.position].id === 1).score < ranked.find((r) => rows[r.position].id === 3).score);
});

test("piu' colori: conta anche la foto, il feed completo viene prima", () => {
  const rows = [product(1, ["bianco"], ["bianco", "nero"]), product(2, ["bianco", "nero"])];
  const ranked = rankProducts(rows, { color: "bianco, nero", color_logic: "AND" });
  assert.deepEqual(ranked.map((r) => rows[r.position].id), [2, 1]);
  assert.ok(ranked.every((r) => r.score > 0));
});

test("colori scritti nella domanda (rete di sicurezza)", () => {
  assert.deepEqual(colorsInQuery("ciabatte marroni"), { colors: ["marrone"], excluded: [], logic: "AND" });
  assert.deepEqual(colorsInQuery("felpa bianca e nera"), { colors: ["bianco", "nero"], excluded: [], logic: "AND" });
  assert.deepEqual(colorsInQuery("felpa bianca o nera").logic, "OR");
  assert.deepEqual(colorsInQuery("una felpa Nike che non sia nera"), { colors: [], excluded: ["nero"], logic: "AND" });
  assert.deepEqual(colorsInQuery("sneakers senza dettagli rossi").excluded, ["rosso"]);
  assert.deepEqual(colorsInQuery("zaino per la scuola").colors, []);
});

test("genere: prima il genere confermato, poi l'indizio della foto, mai come filtro", () => {
  const rows = [
    { id: 1, title: "Abito", sottocategoria: "abiti", gender: null, visual_gender_hint: null },
    { id: 2, title: "Abito", sottocategoria: "abiti", gender: null, visual_gender_hint: "donna" },
    { id: 3, title: "Abito", sottocategoria: "abiti", gender: "donna", visual_gender_hint: null },
  ];
  const ranked = rankProducts(rows, { gender: "Donna" });
  assert.deepEqual(ranked.map((r) => rows[r.position].id), [3, 2, 1]);
  assert.equal(ranked.length, 3);
});

test("forme scritte di un colore per l'esclusione categorica", () => {
  assert.deepEqual(colorWordForms("nere").slice(0, 4), ["nero", "nera", "neri", "nere"]);
  assert.ok(colorWordForms("bianco").includes("bianche"));
  assert.ok(colorWordForms("marrone").includes("marroni"));
  assert.ok(colorWordForms("blu").includes("navy") && colorWordForms("blu").includes("azzurre"));
  assert.deepEqual(colorWordForms("multicolore"), []);
});

test("colori chiari e scuri: tono dalla domanda e colori del catalogo", () => {
  assert.equal(toneInQuery("felpe dai colori chiari"), "chiaro");
  assert.equal(toneInQuery("una giacca scura"), "scuro");
  assert.equal(toneInQuery("ciabatte marroni"), null);
  // Prima i colori sempre chiari (l'ordine tra loro non conta: segue l'albero dei colori).
  assert.deepEqual(new Set(toneColors("chiaro").slice(0, 4)), new Set(["bianco", "beige", "giallo", "rosa"]));
  assert.ok(toneColors("scuro").includes("nero") && !toneColors("scuro").includes("bianco"));
  assert.deepEqual(toneColors(null), []);
});

test("negazioni lontane dal colore, solo con parole di collegamento", () => {
  assert.deepEqual(colorsInQuery("ciabatte senza nessuna parte marrone").excluded, ["marrone"]);
  assert.deepEqual(colorsInQuery("felpa non di colore nero").excluded, ["nero"]);
  assert.deepEqual(colorsInQuery("ciabatte che non siano per niente nere").excluded, ["nero"]);
  assert.deepEqual(colorsInQuery("ciabatte con nessun dettaglio nero").excluded, ["nero"]);
  // Qui il nero e' voluto: "senza cappuccio" riguarda il cappuccio.
  const wanted = colorsInQuery("felpa senza cappuccio nera");
  assert.deepEqual([wanted.colors, wanted.excluded], [["nero"], []]);
});

test("la domanda nomina un colore preciso?", () => {
  assert.equal(namesAColor("pantaloni scuri"), false);
  assert.equal(namesAColor("pantaloni bordeaux scuri"), true);
  assert.equal(namesAColor("giacca navy"), true);
  assert.equal(namesAColor("felpa nera"), true);
});

test("sfumature: nomi di moda e colore con chiaro/scuro", () => {
  assert.deepEqual(shadeInQuery("felpa bordeaux"), { label: "bordeaux", name: "bordeaux", color: "rosso", shade: "scuro", ambiguous: false });
  assert.deepEqual(shadeInQuery("giacca navy"), { label: "navy", name: "navy", color: "blu", shade: "scuro", ambiguous: false });
  assert.deepEqual(shadeInQuery("maglia rosa chiaro"), { label: "rosa chiaro", name: null, color: "rosa", shade: "chiaro", ambiguous: false });
  assert.equal(shadeInQuery("giacca militare").ambiguous, true);
  assert.equal(shadeInQuery("pantaloni scuri"), null);
  assert.equal(shadeInQuery("felpa non bordeaux"), null);
  assert.deepEqual(["rosso", "bianco", "grigio", "blu", "verde", "rosa"].map(colorPlural),
    ["rossi", "bianchi", "grigi", "blu", "verdi", "rosa"]);
});

test("colore incerto: livello piu' basso, solo per i colori letti", () => {
  assert.equal(colorMatch("nero", [], ["nero"], ["grigio", "nero"]), "uncertain");
  assert.equal(colorMatch("grigio", [], ["nero"], ["grigio", "nero"]), "uncertain");
  assert.equal(colorMatch("blu", [], ["nero"], ["grigio", "nero"]), null);
  // Un colore confermato vale sempre per primo.
  assert.equal(colorMatch("nero", ["nero"], ["nero"], ["grigio", "nero"]), "exact");
});

test("sotto-ricerche: una sola diventa la ricerca principale, piu' di una restano", () => {
  const one = withSingleSubQueryMerged({ sottocategoria: "pantaloni", sub_queries: [{ sottocategoria: "jeans", color: "nero" }] });
  assert.deepEqual(one, { sottocategoria: "jeans", color: "nero", sub_queries: null });
  const two = { sub_queries: [{ sottocategoria: "felpe" }, { sottocategoria: "sneakers" }] };
  assert.equal(withSingleSubQueryMerged(two), two);
});

test("tono negato: non conta come tono voluto", () => {
  assert.equal(toneInQuery("pantaloni che non hanno colori chiari"), null);
  assert.equal(excludedToneInQuery("pantaloni che non hanno colori chiari"), "chiaro");
  assert.equal(excludedToneInQuery("felpa che non sia scura"), "scuro");
  assert.equal(excludedToneInQuery("pantaloni scuri"), null);
  assert.equal(toneInQuery("pantaloni scuri"), "scuro");
});

test("tono medio e doppia negazione", () => {
  assert.equal(toneInQuery("felpe ne' chiare ne' scure"), "medio");
  assert.equal(excludedToneInQuery("felpe ne chiare ne scure"), null);
  assert.equal(toneInQuery("pantaloni di tonalita' media"), "medio");
  assert.equal(toneInQuery("colori medi"), "medio");
  // "media" senza parole di colore non e' un tono (es. una taglia).
  assert.equal(toneInQuery("felpa taglia media"), null);
});

test("colore contestato: livello sotto i colori simili", () => {
  assert.equal(colorMatch("rosa", ["nero", "rosa"], ["nero"], [], ["rosa"]), "disputed");
  assert.equal(colorMatch("nero", ["nero", "rosa"], ["nero"], [], ["rosa"]), "exact");
});

test("colori scritti con una lettera sbagliata", () => {
  for (const [word, expected] of [["marone", "marrone"], ["bianci", "bianco"], ["verdee", "verde"], ["arancone", "arancione"],
    ["beiege", "beige"], ["rossso", "rosso"]]) {
    assert.equal(typoColor(word), expected, word);
  }
  // Parole vere vicine a un colore, sinonimi ambigui e parole corte: niente.
  for (const word of ["banco", "gallo", "rosee", "panna", "sabbia", "perla", "grgio", "felpa", "maglia"]) {
    assert.equal(typoColor(word), null, word);
  }
  assert.deepEqual(colorsInQuery("ciabatte marone"), { colors: ["marrone"], excluded: [], logic: "AND" });
  assert.deepEqual(colorsInQuery("ciabatte nn marone").excluded, ["marrone"]);
  assert.ok(namesAColor("pantaloni bianci scuri") && namesAColor("zaino marone"));
});

test("colori vicini: negozio bianco, foto beige chiaro", () => {
  // Il negozio vince (bianco); il beige della foto resta trovabile, ma contestato.
  const rows = [
    { ...product(1, ["bianco", "beige"], ["beige"]), principal_colors: ["bianco", "beige"], disputed_colors: ["beige"] },
    { ...product(2, ["beige"], ["beige"]), principal_colors: ["beige"] },
    { ...product(3, ["bianco"], ["bianco"]), principal_colors: ["bianco"] },
  ];
  const order = (filters) => rankProducts(rows, filters).filter((r) => r.score > 0).map((r) => rows[r.position].id);
  // Beige: prima il beige del negozio, poi quello che il negozio dice bianco.
  assert.deepEqual(order({ color: "beige" }).slice(0, 2), [2, 1]);
  // Bianco: il colore del negozio conta come esatto, alla pari degli altri bianchi.
  const white = rankProducts(rows, { color: "bianco" });
  const score = (id) => white.find((r) => rows[r.position].id === id).score;
  assert.equal(score(1), score(3));
  assert.ok(score(1) > score(2));
});

test("congiunzione tra colori: \"e\" = tutti nello stesso articolo, \"o\" = uno dei due", () => {
  assert.deepEqual(colorConjunction("felpe bianche e grigie"), { colors: ["bianco", "grigio"], logic: "AND" });
  assert.deepEqual(colorConjunction("felpe bianche o grigie"), { colors: ["bianco", "grigio"], logic: "OR" });
  assert.deepEqual(colorConjunction("felpa bianca, grigia e nera"), { colors: ["bianco", "grigio", "nero"], logic: "AND" });
  assert.deepEqual(colorConjunction("felpe bianche e nere con dettagli rossi"), { colors: ["bianco", "nero"], logic: "AND" });
  // Colori di articoli diversi, un solo colore, colori negati: niente.
  assert.equal(colorConjunction("una maglietta bianca e dei pantaloni blu"), null);
  assert.equal(colorConjunction("felpe nere"), null);
  assert.equal(colorConjunction("felpe bianche e non nere"), null);
});

test("la congiunzione scritta vale anche se Gemini legge il plurale come due gruppi", () => {
  const filters = (color_logic) => ({ sottocategoria: "felpe", color: "bianco, grigio", color_logic });
  assert.equal(withColorsFromQuery("felpe bianche e grigie", filters("OR")).color_logic, "AND");
  assert.equal(withColorsFromQuery("felpe bianche o grigie", filters("AND")).color_logic, "OR");
  assert.equal(withColorsFromQuery("felpe bianche e grigie", filters("AND")).color_logic, "AND");
  // Colori diversi da quelli uniti nella domanda: decide Gemini.
  assert.equal(withColorsFromQuery("felpe bianche e grigie", { color: "bianco, grigio, nero", color_logic: "OR" }).color_logic, "OR");
  // Piu' articoli (sub_queries): ogni voce ha i suoi colori, niente cambia.
  const multi = { sub_queries: [{ sottocategoria: "magliette", color: "bianco" }, { sottocategoria: "pantaloni", color: "blu" }] };
  assert.deepEqual(withColorsFromQuery("una maglietta bianca e dei pantaloni blu", multi), multi);
});
