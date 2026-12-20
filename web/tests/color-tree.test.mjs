// Colori ad albero: colore fondamentale, tonalita', nome della sfumatura. Con pochi prodotti la
// domanda "Vuoi vedere anche...?" con il "Si'" (tonalita' piu' vicina, mai l'opposta) senza Gemini.
import assert from "node:assert/strict";
import { test } from "node:test";

import { colorPlural, namesUnknownColor, shadeFamilies } from "../src/lib/colors.ts";
import { buildCatalogQuery } from "../src/lib/server/catalog-query.ts";
import {
  adjacentShades, asksTonality, shadeOffer, shadeSureLevel, similarColorsText, tonalityNote,
  withColorNameFromCatalog, withColorNameTerms,
} from "../src/lib/server/color-tree.ts";
import { appendNewProducts, appendedNote } from "../src/lib/append-products.ts";
import { buildSimilarPrompt } from "../src/lib/server/gemini-prompt.ts";
import { colorWordInQuery, withColorsFromQuery, withKnownColors, withShadeFromAI } from "../src/lib/server/search-core.ts";

const SIMILAR = { marrone: ["beige", "arancione"], rosso: ["arancione", "rosa"] };

test("tonalita' vicine: mai l'opposta", () => {
  assert.deepEqual(adjacentShades("scuro"), ["medio"]);
  assert.deepEqual(adjacentShades("chiaro"), ["medio"]);
  assert.deepEqual(adjacentShades("medio"), ["chiaro", "scuro"]);
});

test("pochi prodotti con una tonalita': \"Vuoi vedere anche...?\" con la tonalita' piu' vicina", () => {
  // Chiaro o scuro -> medio (mai l'opposta: chi chiede marroni chiari non vuole i scuri).
  const light = shadeOffer({ sottocategoria: "scarpe", color: "marrone", color_shade: "chiaro" });
  assert.equal(light.question, "Vuoi vedere anche scarpe in marrone medio?");
  assert.deepEqual([light.filters.color, light.filters.color_shade, light.filters.color_shades, light.filters.sottocategoria],
    ["marrone", "medio", null, "scarpe"]);
  assert.equal(light.includesShown, false);
  assert.equal(shadeOffer({ sottocategoria: "felpe", color: "rosso", color_shade: "scuro" }).question,
    "Vuoi vedere anche felpe in rosso medio?");
  // Medio ("ne' chiare ne' scure"): nessuna tonalita' e' piu' vicina, le altre insieme.
  const middle = shadeOffer({ product_type: "scarpe", color: "marrone", color_shade: "medio" });
  assert.equal(middle.question, "Vuoi vedere anche scarpe in altre tonalita' di marrone?");
  assert.deepEqual([middle.filters.color_shade, middle.filters.color_shades], [null, "chiaro, scuro"]);
  // Nome ("bordeaux"): le altre sfumature dello stesso colore e tonalita'; i gia' mostrati rientrano.
  const named = shadeOffer(withColorNameTerms({ sottocategoria: "maglioni", color: "rosso", color_shade: "scuro", color_shade_name: "bordeaux" }));
  assert.equal(named.question, "Vuoi vedere anche maglioni in altre sfumature di rosso scuro?");
  assert.deepEqual([named.filters.color_name_terms, named.filters.color_shade, named.includesShown], [null, "scuro", true]);
  assert.equal(shadeOffer({ color: "rosso", color_shade: "chiaro" }).question, "Vuoi vedere anche articoli in rosso medio?");
  // Colore senza tonalita' (tutti i marroni gia' mostrati), piu' colori, piu' articoli: niente.
  assert.equal(shadeOffer({ color: "marrone" }), null);
  assert.equal(shadeOffer({ color: "marrone, nero", color_shade: "scuro" }), null);
  assert.equal(shadeOffer({ color: "marrone", color_shade: "scuro", sub_queries: [{}] }), null);
  assert.equal(colorPlural("beige"), "beige");
});

test("\"Si'\": i prodotti nuovi sotto quelli mostrati, senza doppioni", () => {
  const p = (id) => ({ id, title: `p${id}` });
  const merged = appendNewProducts([p(1), p(2)], [p(2), p(3), p(4), p(3)]);
  assert.deepEqual(merged.products.map((x) => x.id), [1, 2, 3, 4]);
  assert.equal(merged.added, 2);
  assert.equal(appendedNote(2), "Ho aggiunto 2 articoli qui sotto, dopo gli altri.");
  assert.equal(appendedNote(1), "Ho aggiunto 1 articolo qui sotto, dopo gli altri.");
  assert.equal(appendedNote(0), "Non ho trovato altri articoli da aggiungere.");
  // Pannello cambiato dopo il conteggio del "Si'": si spiega perche' non arriva niente.
  assert.equal(appendedNote(0, { panelChanged: true, before: 3 }),
    "Hai cambiato da poco i filtri del pannello: con quelli di adesso non ci sono articoli da aggiungere (prima ne trovava 3 in più). Puoi modificarli dal pannello dei filtri.");
  assert.equal(appendedNote(0, { panelChanged: false, before: 3 }), "Non ho trovato altri articoli da aggiungere.");
  assert.equal(appendedNote(2, { panelChanged: true, before: 3 }), "Ho aggiunto 2 articoli qui sotto, dopo gli altri.");
});

test("nomi della sfumatura: famiglia del sito e nomi del catalogo", () => {
  // "borgogna" e' della famiglia bordeaux: valgono tutte le sue parole.
  const burgundy = withColorNameTerms(withColorsFromQuery("felpa borgogna", { sottocategoria: "felpe" }));
  assert.deepEqual([burgundy.color, burgundy.color_shade_name], ["rosso", "bordeaux"]);
  assert.deepEqual(burgundy.color_name_terms.split(", ").sort(), ["bordeaux", "borgogna", "burgundy", "maroon"]);
  // Un nome che solo il catalogo conosce, anche di piu' parole.
  const names = { vinaccia: "rosso", "testa di moro": "marrone" };
  assert.deepEqual(withColorNameFromCatalog("scarpe testa di moro", {}, names),
    { color: "marrone", color_tone: null, color_shade_name: "testa di moro", color_shade_label: "testa di moro", color_name_terms: "testa di moro" });
  assert.equal(withColorNameFromCatalog("felpa vinaccia", { color: "rosso" }, names).color_name_terms, "vinaccia");
  // Negato, di un altro colore, o gia' capito: niente.
  assert.equal(withColorNameFromCatalog("felpa non vinaccia", {}, names).color_name_terms, undefined);
  assert.equal(withColorNameFromCatalog("felpa vinaccia", { color: "blu" }, names).color_name_terms, undefined);
  assert.equal(withColorNameFromCatalog("felpa bordeaux vinaccia", { color_shade_name: "bordeaux" }, names).color_name_terms, undefined);
  // La sfumatura scelta da Gemini cede al nome preciso scritto dall'utente e presente nel catalogo.
  const fromAI = withColorNameFromCatalog("felpa vinaccia", { color: "rosso", color_shade_name: "bordeaux" }, names);
  assert.deepEqual([fromAI.color_shade_name, fromAI.color_name_terms], ["vinaccia", "vinaccia"]);
});

test("sfumatura di Gemini: solo dall'albero, del colore chiesto, se la domanda non ne indica una", () => {
  // "vinaccia" non e' un nome del sito: Gemini sceglie la sfumatura dell'albero piu' vicina.
  const kept = withColorsFromQuery("felpa color vinaccia", { sottocategoria: "felpe", color: "rosso", color_shade_name: "bordeaux" });
  assert.deepEqual([kept.color, kept.color_shade_name, kept.color_shade, kept.color_shade_label], ["rosso", "bordeaux", "scuro", "bordeaux"]);
  // "color salvia scuro": l'utente dice che e' un colore, quindi resta il verde di Gemini con la
  // tonalita' scritta (non diventa una richiesta generica di capi scuri).
  const sage = withColorsFromQuery("pantaloni color salvia scuro", { color: "verde", color_tone: "scuro" });
  assert.deepEqual([sage.color, sage.color_shade, sage.color_tone], ["verde", "scuro", null]);
  const sageNot = withColorsFromQuery("pantaloni colore salvia che non sia scuro", { color: "verde" });
  assert.deepEqual([sageNot.color, sageNot.excluded_color_tone], ["verde", "scuro"]);
  // Senza un colore nominato i colori scelti da Gemini non valgono, anche con una sfumatura.
  const dark = withColorsFromQuery("pantaloni scuri", { color: "blu", color_shade_name: "navy" });
  assert.deepEqual([dark.color, dark.color_tone, dark.color_shade_name], [null, "scuro", null]);
  assert.equal(withColorsFromQuery("pantaloni di colore scuro", { color: "nero, blu" }).color, null);
  assert.equal(withColorsFromQuery("pantaloni color salvia scuro", { color: "verde, nero" }).color, null);
  // Senza "color": vale la parola che Gemini dice di aver letto come colore, se c'e' nella domanda.
  const sageWord = withColorsFromQuery("pantaloni salvia scuri", { color: "verde", color_word: "salvia", color_shade: "scuro" });
  assert.deepEqual([sageWord.color, sageWord.color_shade, sageWord.color_tone], ["verde", "scuro", null]);
  // Una parola che non c'e', negata, o solo un tono: non vale.
  assert.equal(withColorsFromQuery("pantaloni scuri", { color: "verde", color_word: "salvia" }).color, null);
  assert.equal(withColorsFromQuery("pantaloni scuri", { color: "nero", color_word: "scuri" }).color, null);
  assert.equal(colorWordInQuery("pantaloni non salvia scuri", "salvia"), false);
  assert.equal(colorWordInQuery("giacca verde bosco scura", "verde bosco"), true);
  assert.equal(colorWordInQuery("giacca di colore scuro", "colore scuro"), false);
  assert.equal(namesUnknownColor("felpa colore che non sia chiaro"), false);
  assert.equal(namesUnknownColor("felpa color tortora"), true);
  // La tonalita' data da Gemini resta ("salvia" e' piu' chiaro dell'oliva).
  const olive = withColorsFromQuery("pantaloni color salvia", { color: "verde", color_shade_name: "oliva", color_shade: "chiaro" });
  assert.deepEqual([olive.color, olive.color_shade_name, olive.color_shade], ["verde", "oliva", "chiaro"]);
  // La tonalita' della sfumatura quando l'utente non ne scrive una.
  const plain = withShadeFromAI({ color: "verde", color_shade_name: "oliva" });
  assert.equal(plain.color_shade, shadeFamilies().find((f) => f.name === "oliva").shade);
  // Nome inventato, di un altro colore, con piu' colori: scartato, il colore base resta.
  assert.equal(withShadeFromAI({ color: "rosso", color_shade_name: "rosso fuoco" }, {}).color_shade_name, null);
  assert.equal(withShadeFromAI({ color: "blu", color_shade_name: "oliva" }).color_shade_name, null);
  assert.equal(withShadeFromAI({ color: "verde, nero", color_shade_name: "oliva" }).color_shade_name, null);
  assert.equal(withShadeFromAI({ color: "blu", color_shade_name: "oliva" }).color, "blu");
  // Sfumature presenti nei prodotti ("verde salvia" letto nelle foto): valgono come quelle
  // dell'albero e si cercano con il loro nome; un nome che non esiste da nessuna parte no.
  const catalog = { "verde salvia": "verde", vinaccia: "rosso" };
  const fromProducts = withShadeFromAI({ color: "verde", color_shade_name: "verde salvia", color_shade: "chiaro" }, catalog);
  assert.deepEqual([fromProducts.color_shade_name, fromProducts.color_name_terms, fromProducts.color_shade],
    ["verde salvia", "verde salvia", "chiaro"]);
  assert.equal(withShadeFromAI({ color: "blu", color_shade_name: "verde salvia" }, catalog).color_shade_name, null);
  assert.equal(withShadeFromAI({ color: "verde", color_shade_name: "verde prato" }, catalog).color_shade_name, null);
  // Prima che le sfumature dei prodotti siano lette, il nome resta da controllare.
  assert.equal(withShadeFromAI({ color: "verde", color_shade_name: "verde salvia" }).color_shade_name, "verde salvia");
  assert.equal(withShadeFromAI({ color: "verde", color_shade_name: "verde salvia" }, {}).color_shade_name, null);
  // La domanda indica gia' una sfumatura o una tonalita': vale quella, non quella di Gemini.
  const written = withColorsFromQuery("felpa rossa scura", { color: "rosso", color_shade_name: "bordeaux" });
  assert.deepEqual([written.color_shade_name, written.color_shade], [null, "scuro"]);
  const navy = withColorsFromQuery("giacca navy", { color: "blu", color_shade_name: "blu elettrico" });
  assert.equal(navy.color_shade_name, "navy");
});

test("query: il nome filtra (negozio o Gemini), piu' tonalita' insieme", () => {
  const named = buildCatalogQuery({ color: "rosso", color_shade: "scuro", color_name_terms: "bordeaux, borgogna" }, 30, 0, { colorNames: true });
  assert.match(named.sql, /\(color_name = ANY\(\?::text\[\]\) OR color_names && \?::text\[\]\)/);
  assert.doesNotMatch(named.sql, /shade = \?/);
  assert.ok(named.params.some((p) => Array.isArray(p) && p.join() === "bordeaux,borgogna"));
  // Catalogo senza la colonna dei nomi: solo il nome del negozio.
  assert.match(buildCatalogQuery({ color: "rosso", color_name_terms: "bordeaux" }, 30, 0).sql, /color_name = ANY\(\?::text\[\]\)/);
  assert.match(buildCatalogQuery({ color: "beige", color_shades: "scuro, medio" }, 30, 0).sql, /shade = ANY\(\?::text\[\]\)/);
});

test("domande simili: colori simili; con la tonalita' anche le altre tonalita' e i nomi del catalogo", () => {
  const NAMES = { bordeaux: "rosso", vinaccia: "rosso", corallo: "rosso", cammello: "marrone" };
  assert.equal(similarColorsText({ color: "marrone" }, SIMILAR, NAMES), "marrone -> colori simili: beige, arancione");
  assert.equal(similarColorsText({ color: "verde" }, SIMILAR, NAMES), "");
  // "Rosso chiaro" con pochi prodotti: Gemini puo' proporre anche il bordeaux (mai nei risultati).
  assert.equal(similarColorsText({ color: "rosso", color_shade: "chiaro" }, SIMILAR, NAMES),
    "rosso chiaro -> altre tonalita' dello stesso colore: rosso medio, rosso scuro; " +
    "nomi di sfumatura del catalogo: bordeaux, corallo, vinaccia; colori simili: arancione, rosa");
  // Chiesto "bordeaux": non si ripropone lo stesso nome.
  assert.match(similarColorsText({ color: "rosso", color_shade: "scuro", color_shade_name: "bordeaux" }, SIMILAR, NAMES),
    /^rosso scuro \(bordeaux\) -> altre tonalita' dello stesso colore: rosso chiaro, rosso medio; nomi di sfumatura del catalogo: corallo, vinaccia;/);
  const vocab = { productTypes: [], subcategories: [], typeOfSubcategory: {}, colors: [], materials: [], features: null };
  const prompt = buildSimilarPrompt("scarpe marroni", "", vocab, { found: 2, max: 6, understood: "{}", branch: "", colors: "marrone -> beige" });
  assert.match(prompt, /COLORI DA PROPORRE \(solo questi, solo per il punto 6\):\s+marrone -> beige/);
  assert.match(prompt, /"scarpe marroni" -> "Scarpe beige"/);
  assert.match(prompt, /"felpe rosso chiaro" -> "Felpe rosso medio", "Felpe bordeaux"/);
  // Taglie vicine, alternative dello stesso gruppo e filtri solo quelli della frase.
  assert.match(prompt, /la taglia ACCANTO a quella chiesta, mai una lontana/);
  assert.match(prompt, /"felpe col cappuccio" -> "Felpe girocollo"/);
  assert.match(prompt, /I filtri di ogni domanda simile sono SOLO quelli che la sua frase dice/);
});

test("tonalita' con la sua confidenza: prima le sicure, avviso per le probabili", () => {
  // Solo le ricerche che filtrano sulla tonalita' (con il nome "bordeaux" decide il nome).
  assert.equal(asksTonality({ color: "marrone", color_shade: "scuro" }), true);
  assert.equal(asksTonality({ color_tone: "chiaro" }), true);
  assert.equal(asksTonality({ excluded_color_tone: "chiaro" }), true);
  assert.equal(asksTonality({ color: "rosso", color_shades: "scuro, medio" }), true);
  assert.equal(asksTonality({ color: "rosso" }), false);
  assert.equal(asksTonality({ color: "rosso", color_shade: "scuro", color_name_terms: "bordeaux" }), false);
  // alta 2, buona 1, media 0; catalogo non ancora aggiornato (nessuna confidenza): come alta.
  assert.deepEqual(["alta", "buona", "media", null].map(shadeSureLevel), [2, 1, 0, 2]);
  const dark = { color: "marrone", color_shade: "scuro" };
  assert.equal(tonalityNote(dark, ["alta", "buona"]), undefined);
  assert.match(tonalityNote(dark, ["alta", "media"]), /^Per alcuni articoli la tonalita' e' solo probabile.*li trovi dopo quelli sicuri/);
  assert.match(tonalityNote(dark, ["media"]), /^La tonalita' di questi articoli e' solo probabile/);
  assert.equal(tonalityNote({ color: "marrone" }, ["media"]), undefined);
  // La query legge la confidenza solo se il catalogo ha la colonna.
  assert.match(buildCatalogQuery(dark, 30, 0, { shadeConfidence: true }).sql, /shade, shade_confidence, color_name/);
  assert.match(buildCatalogQuery(dark, 30, 0).sql, /NULL::text AS shade_confidence/);
});

test("colori madre: solo quelli del database, mai un colore nuovo nei filtri", () => {
  // Gemini non ha tradotto "salvia": non filtra (darebbe zero prodotti), il resto resta.
  assert.equal(withKnownColors({ color: "salvia" }).color, null);
  assert.equal(withKnownColors({ color: "verde, salvia", color_logic: "AND" }).color, "verde");
  // Scritto in un altro modo ma del database: diventa il colore madre.
  assert.equal(withKnownColors({ color: "Blu navy" }).color, "blu");
  // Un sinonimo del database ("bordeaux") resta: lo riconduce al rosso il resto del codice.
  assert.equal(withKnownColors({ secondary_color: "bordeaux" }).secondary_color, "bordeaux");
  assert.equal(withKnownColors({ excluded_color: "salvia" }).excluded_color, null);
  // Colori gia' giusti: niente cambia.
  const ok = { color: "nero, bianco", color_logic: "AND" };
  assert.equal(withKnownColors(ok), ok);
  assert.equal(withKnownColors({ sub_queries: [{ color: "salvia" }, { color: "rosso" }] }).sub_queries[0].color, null);
  assert.equal(withColorsFromQuery("pantaloni salvia", { color: "salvia", sottocategoria: "pantaloni" }).color, null);
});
