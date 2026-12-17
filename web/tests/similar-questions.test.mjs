// Domande simili (pochi prodotti): ramo dell'albero per Gemini, contrasti scartati, doppioni,
// solo quelle con prodotti, filtri rimandati dal browser ripuliti, istruzioni a Gemini.
import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";

import { buildCatalogQuery } from "../src/lib/server/catalog-query.ts";
import { compileVocabulary, withFeaturesFromQuery } from "../src/lib/server/features.ts";
import { SIMILAR_EXAMPLES, buildSimilarPrompt, evenSplit } from "../src/lib/server/gemini-prompt.ts";
import {
  MAX_BATCHES, VISIBLE_SIMILAR, addBatch, applyCounts, applyRecount, barBatches, liveBatches, markPassed, markUsed,
  pendingQuestions,
  remainingQuestions, visibleQuestions,
} from "../src/lib/similar-bar.ts";
import {
  FEW_RESULTS, MAX_SIMILAR, conflictReason, describeItem, filtersSignature, occasionBranch, partOf, partsNeedingSimilar,
  preferencesFor, preferredFirst, sanitizePickedFilters, sanitizePreferences, sanitizeSimilarRequest, similarDecisions, similarReport,
  similarToShow,
} from "../src/lib/server/similar-questions.ts";

const fixture = (name) => JSON.parse(fs.readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8"));
const FEATURES = compileVocabulary([...fixture("feature-vocabulary.json").filter((r) => r.kind === "caratteristica"),
  ...fixture("facet-vocabulary.json")]);
const read = (q, filters = {}) => withFeaturesFromQuery(q, { search_keywords: q, ...filters }, FEATURES);
const VOCAB = { productTypes: ["abbigliamento", "scarpe"], subcategories: ["giacche", "felpe"], typeOfSubcategory: {},
  colors: ["bianco", "grigio", "nero"], materials: [], features: FEATURES };

test("limiti: domande simili con 9 prodotti o meno, 9 chieste a Gemini, 6 visibili nella barra", () => {
  assert.deepEqual([FEW_RESULTS, MAX_SIMILAR, VISIBLE_SIMILAR], [9, 9, 6]);
});

test("barra fissa: gruppi, domande dalla piu' larga, clic, riserva, pannello cambiato, frecce", () => {
  const q = (label, count) => ({ label, filters: { sottocategoria: label }, count });
  const batch = { id: "b1", question: "scarpe marroni chiare", used: [],
    questions: [q("A", 40), q("B", 30), q("C", 20), q("D", 10), q("E", 9), q("F", 8), q("G", 5), q("H", 0)] };
  // Le prime 6 con almeno un prodotto; le altre di riserva; H (0 adesso) non si vede.
  assert.deepEqual(visibleQuestions(batch).map((x) => x.label), ["A", "B", "C", "D", "E", "F"]);
  // Clic su B: sparisce, entra G (riserva dello stesso gruppo); H resta da parte.
  const clicked = markUsed(batch, "B");
  assert.deepEqual(visibleQuestions(clicked).map((x) => x.label), ["A", "C", "D", "E", "F", "G"]);
  assert.deepEqual(remainingQuestions(clicked).map((x) => x.label), ["A", "C", "D", "E", "F", "G", "H"]);
  assert.equal(markUsed(clicked, "B"), clicked);
  // Dopo il clic, conteggi nuovi: basta un prodotto, nessuna domanda si perde, nuovo ordine.
  const recounted = applyRecount(clicked, [{ label: "A", count: 0 }, { label: "H", count: 50 }]);
  assert.deepEqual(visibleQuestions(recounted).map((x) => [x.label, x.count]),
    [["H", 50], ["C", 20], ["D", 10], ["E", 9], ["F", 8], ["G", 5]]);
  // Pannello cambiato: si ricontano tutte le domande di tutti i gruppi, abbinate per gruppo.
  const old = { id: "b0", question: "felpe verdi", used: [], questions: [q("X", 0), q("Y", 4)] };
  const asked = pendingQuestions([old, recounted]);
  assert.deepEqual(asked.map((p) => `${p.batchId}:${p.question.label}`),
    ["b0:X", "b0:Y", "b1:H", "b1:C", "b1:D", "b1:E", "b1:F", "b1:G", "b1:A"]);
  const arrived = { id: "b2", question: "nuova", used: [], questions: [q("Y", 7)] }; // arrivato nel frattempo
  const updated = applyCounts([old, recounted, arrived], asked, [3, 0, 1, 1, 1, 1, 1, 1, 9]);
  assert.deepEqual(visibleQuestions(updated[0]).map((x) => [x.label, x.count]), [["X", 3]]);
  assert.deepEqual(visibleQuestions(updated[1]).map((x) => x.label).slice(0, 2), ["A", "H"]);
  assert.deepEqual(updated[2].questions, arrived.questions);
  // Pannello che toglie tutto: i gruppi spariscono dalla barra ma restano, e tornano dopo.
  // Conteggio non riuscito (-1): resta il numero di prima, la domanda non sparisce.
  const kept = applyCounts([old], pendingQuestions([old]), [2, -1]);
  assert.deepEqual(Object.fromEntries(kept[0].questions.map((x) => [x.label, x.count])), { X: 2, Y: 4 });
  const none = applyCounts([old], pendingQuestions([old]), [0, 0]);
  assert.deepEqual(liveBatches(none), []);
  assert.deepEqual(liveBatches(applyCounts(none, pendingQuestions(none), [0, 2])).map((b) => b.id), ["b0"]);
  // Gruppi: i piu' vecchi escono.
  let batches = [];
  for (let i = 0; i < MAX_BATCHES + 2; i++) batches = addBatch(batches, { ...batch, id: `b${i}` });
  assert.equal(batches.length, MAX_BATCHES);
  assert.equal(batches[0].id, "b2");
  const empty = { ...batch, id: "vuoto", used: batch.questions.map((x) => x.label) };
  assert.deepEqual(liveBatches([batch, empty]).map((b) => b.id), ["b1"]);
});

test("ramo dell'albero per Gemini: piu' generali e vicine con stile e clima; mai le piu' precise", () => {
  const branch = occasionBranch(read("outfit elegante per la montagna"), FEATURES);
  assert.match(branch, /Occasione chiesta: montagna \(per la montagna; stile casual; clima freddo\) \(comprende gia': sci\)/);
  assert.match(branch, /Piu' generali \(risalendo l'albero\): attivita all'aperto \(per le attività all'aperto; stile casual o sportivo tecnico\)/);
  assert.match(branch, /Vicine \(stesso ramo\): campeggio .*trekking/);
  // Le sotto-voci restringerebbero la ricerca: non si propongono.
  assert.doesNotMatch(branch, /Piu' precise/);
  assert.match(occasionBranch(read("qualcosa da mettere a teatro"), FEATURES), /Piu' generali.*serata elegante.*-> elegante/);
  // Senza occasione, o senza lista delle facce: niente.
  assert.equal(occasionBranch(read("felpa nera"), FEATURES), "");
  assert.equal(occasionBranch(read("outfit da montagna"), null), "");
});

test("contrasti: climi opposti, clima contro occasione, stile che l'occasione non prevede", () => {
  assert.match(conflictReason({ occasion_nodes: "mare", conditions: "freddo" }, FEATURES), /mare e' caldo, non freddo/);
  assert.match(conflictReason({ conditions: "caldo, neve" }, FEATURES), /climi opposti/);
  assert.match(conflictReason({ occasion_nodes: "palestra", formality: "elegante" }, FEATURES), /palestra non e' elegante/);
  assert.match(conflictReason({ sub_queries: [{ occasion_nodes: "mare", conditions: "freddo" }] }, FEATURES), /mare/);
  // Compatibili.
  assert.equal(conflictReason({ occasion_nodes: "montagna", conditions: "freddo" }, FEATURES), null);
  assert.equal(conflictReason({ formality: "elegante", conditions: "freddo" }, FEATURES), null);
  assert.equal(conflictReason({ occasion_nodes: "teatro", formality: "smart casual" }, FEATURES), null);
  assert.equal(conflictReason({ occasion_nodes: "mare", conditions: "freddo" }, null), null);
});

test("impronta dei filtri: conta solo cio' che cambia i prodotti", () => {
  assert.equal(filtersSignature({ color: "nero, Bianco", semantic_query: "a", use_vectors: true, similar_terms: "x" }),
    filtersSignature({ color: "bianco, nero", semantic_query: "b" }));
  assert.notEqual(filtersSignature({ color: "nero" }), filtersSignature({ color: "bianco" }));
  assert.equal(filtersSignature({ max_price: null, formality: "" }), filtersSignature({}));
});

test("domande da tenere: dalla piu' larga, senza contrasti, doppioni o uguali alla domanda; a 0 solo con il pannello attivo", () => {
  const original = { formality: "elegante", occasion_nodes: "montagna" };
  const candidates = [
    { label: "Outfit elegante per il freddo", filters: { formality: "elegante", conditions: "freddo" } },
    { label: "Outfit elegante per la montagna", filters: { ...original, semantic_query: "altro testo" } }, // = domanda
    { label: "Outfit per la montagna", filters: { occasion_nodes: "montagna" } },
    { label: "Outfit da mare per il freddo", filters: { occasion_nodes: "mare", conditions: "freddo" } }, // contrasto
    { label: "Outfit elegante", filters: { formality: "elegante" } },
    { label: "Outfit per la neve", filters: { conditions: "neve" } }, // nessun prodotto
    { label: "Capi eleganti per il freddo", filters: { conditions: "freddo", formality: "elegante" } }, // doppione
    { label: "outfit elegante", filters: { formality: "elegante", color: "nero" } }, // stessa domanda scritta
  ];
  const counts = [6, 3, 4, 2, 11, 0, 6, 1];
  const shown = similarToShow(candidates, counts, FEATURES, [original]);
  // Dalla piu' larga (quella che trova piu' prodotti).
  assert.deepEqual(shown.map((s) => [s.label, s.count]),
    [["Outfit elegante", 11], ["Outfit elegante per il freddo", 6], ["Outfit per la montagna", 4]]);
  // Pannello attivo: si scarta solo chi trova 0 anche senza pannello ("per la neve"); le altre si
  // tengono anche a 0 con il pannello, perche' cambiando i filtri possono trovare qualcosa.
  const withPanel = [0, 3, 1, 2, 4, 0, 6, 1];
  const kept = similarToShow(candidates, withPanel, FEATURES, [original], counts);
  assert.deepEqual(kept.map((s) => [s.label, s.count]),
    [["Outfit elegante", 4], ["Outfit per la montagna", 1], ["Outfit elegante per il freddo", 0]]);
  // Al massimo MAX_SIMILAR.
  const many = Array.from({ length: 10 }, (_, i) => ({ label: `Domanda ${i}`, filters: { max_price: 10 + i } }));
  assert.equal(similarToShow(many, many.map(() => 3), FEATURES).length, MAX_SIMILAR);
});

test("filtri rimandati dal browser al clic: solo valori semplici", () => {
  const picked = sanitizePickedFilters({
    color: "nero", max_price: 80, only_on_sale: true, "bad key": "x", nested: { a: 1 }, list: [1, 2],
    sub_queries: [{ sottocategoria: "giacche", deep: { x: 1 } }, "no"], formality: "x".repeat(400),
  });
  assert.deepEqual(Object.keys(picked).sort(), ["color", "formality", "max_price", "only_on_sale", "sub_queries"]);
  assert.equal(picked.formality.length, 300);
  assert.deepEqual(picked.sub_queries, [{ sottocategoria: "giacche" }]);
  assert.equal(sanitizePickedFilters(null), null);
  assert.equal(sanitizePickedFilters([1, 2]), null);
  assert.equal(sanitizePickedFilters({ text: "x".repeat(30_000) }), null);
});

test("istruzioni per le domande simili: regole, esempi, albero, filtri capiti, schema di risposta", () => {
  const prompt = buildSimilarPrompt("outfit elegante per la montagna", "", VOCAB,
    { found: 0, max: 6, understood: '{"formality":"elegante"}', branch: occasionBranch(read("outfit da montagna"), FEATURES) });
  assert.match(prompt, /trovato nessun prodotto/);
  assert.match(prompt, /proponi fino a 6 domande simili/);
  assert.match(prompt, /Mai combinazioni in contrasto/);
  assert.match(prompt, /DIVERSE tra loro: ognuna\s+con filtri diversi dalle altre/);
  assert.match(prompt, /Preferibilmente non piu' specifiche della domanda dell'utente/);
  assert.match(prompt, /Non e' obbligatorio/);
  assert.match(prompt, /risalire l'albero dell'occasione/);
  assert.match(prompt, /sostituire l'occasione con il clima che sottintende/);
  assert.match(prompt, /"outfit elegante per la montagna" \(nessun prodotto\) -> "Outfit elegante per il freddo"/);
  assert.match(prompt, /Occasione chiesta: montagna/);
  assert.match(prompt, /Filtri capiti per la domanda dell'utente: \{"formality":"elegante"\}/);
  assert.match(prompt, /\{"domande": \[\{"domanda": "\.\.\.", "filtri": \{\.\.\.\}\}\]\}/);
  // Le regole dei filtri sono quelle di sempre (stessa mappatura dei campi).
  assert.match(prompt, /Mappatura delle regole basata ESATTAMENTE sulle colonne del database/);
  assert.match(buildSimilarPrompt("felpe", "", VOCAB, { found: 3, max: 6, understood: "{}", branch: "" }),
    /solo 3 prodotti[\s\S]*La domanda non nomina un'occasione/);
  // Gli esempi non sono domande della valutazione.
  const evalQuestions = new Set(JSON.parse(fs.readFileSync(new URL("../scripts/eval/queries.json", import.meta.url), "utf8"))
    .queries.map((q) => q.question.toLowerCase()));
  for (const e of SIMILAR_EXAMPLES) assert.ok(!evalQuestions.has(e.question.toLowerCase()), e.question);
});

test("query: materiale del negozio o letto dalla foto, mai senza etichetta; tonalita' solo con l'etichetta", () => {
  const store = buildCatalogQuery({ material: "lana" }, 30, 0);
  assert.match(store.sql, /WHERE .*\(material ILIKE \?\)/s);
  assert.doesNotMatch(store.sql, /material IS NULL/);
  assert.match(store.sql, /NULL::int AS material_rank/);
  const photo = buildCatalogQuery({ material: "lana" }, 30, 0, { visualMaterial: true });
  assert.match(photo.sql, /material IS NULL AND EXISTS \(SELECT 1 FROM catalog_search_enriched AS photo/);
  assert.match(photo.sql, /visual_material_confidence IN \('alta', 'media'\)/);
  assert.match(photo.sql, /CASE WHEN \(material ILIKE \?\) THEN 2 WHEN .*'alta'.* THEN 1 ELSE 0 END\) AS material_rank/s);
  // I parametri del SELECT vengono prima di quelli del WHERE.
  assert.deepEqual(photo.params.slice(0, 4), ["%lan%", "%lan%", "%lan%", "%lan%"]);
  assert.equal(photo.sql.split("?").length - 1, photo.params.length);
  assert.match(buildCatalogQuery({ color: "blu", color_shade: "scuro" }, 30, 0).sql, /shade = \?/);
  assert.match(buildCatalogQuery({ color: "rosso", color_shade: "scuro", color_shade_name: "bordeaux" }, 30, 0).sql,
    /\(shade = \? OR color_name = \?\)/);
  assert.match(buildCatalogQuery({ color_tone: "medio" }, 30, 0).sql, /shade = \?/);
  assert.match(buildCatalogQuery({ excluded_color_tone: "chiaro" }, 30, 0).sql, /\(shade IS NOT NULL AND shade <> \?\)/);
});

test("piu' articoli: nome della parte con pochi prodotti, domande simili solo per quella parte", () => {
  assert.equal(describeItem({ sottocategoria: "scarpe", color: "bianco" }), "scarpe di colore bianco");
  assert.equal(describeItem({ product_type: "scarpe", color: "marrone", color_shade: "chiaro" }), "scarpe di colore marrone chiaro");
  assert.equal(describeItem({ sottocategoria: "maglioni", color: "rosso", color_shade: "scuro", color_shade_label: "bordeaux" }),
    "maglioni di colore bordeaux");
  assert.equal(describeItem({ sottocategoria: "felpe", color: "bianco, nero", color_logic: "AND" }), "felpe di colore bianco e nero");
  assert.equal(describeItem({ sottocategoria: "felpe", color: "bianco, nero" }), "felpe di colore bianco o nero");
  assert.equal(describeItem({ type_terms: "beanie" }), "beanie");
  assert.equal(describeItem({}), "articoli");
  // Gemini pensa solo alla parte, senza citare gli altri articoli.
  const prompt = buildSimilarPrompt("scarpe di colore bianco", "", VOCAB,
    { found: 0, max: 9, understood: "{}", branch: "", whole: "felpe nere e scarpe bianche" });
  assert.match(prompt, /la richiesta intera dell'utente era "felpe nere e scarpe bianche"/);
  assert.match(prompt, /SOLO per questa parte, "scarpe di colore bianco", senza\s+citare gli altri articoli/);
  assert.doesNotMatch(buildSimilarPrompt("felpe", "", VOCAB, { found: 3, max: 9, understood: "{}", branch: "" }), /richiesta intera/);
  // 15 felpe nere e 2 scarpe bianche (17 in tutto): le domande simili solo per le scarpe.
  const felpe = { filters: { sottocategoria: "felpe", color: "nero" }, label: "felpe di colore nero", found: 15 };
  const scarpe = { filters: { sottocategoria: "scarpe", color: "bianco" }, label: "scarpe di colore bianco", found: 2 };
  const whole = { filters: { sub_queries: [felpe.filters, scarpe.filters] }, label: "felpe nere e scarpe bianche", found: 17 };
  assert.deepEqual(partsNeedingSimilar([felpe, scarpe], whole).map((p) => p.label), ["scarpe di colore bianco"]);
  assert.deepEqual(partsNeedingSimilar([{ ...felpe, found: 0 }, scarpe], whole).map((p) => p.label),
    ["felpe di colore nero", "scarpe di colore bianco"]);
  // Un solo articolo: la domanda intera, solo con 9 prodotti o meno; mai per un codice EAN.
  assert.deepEqual(partsNeedingSimilar([], { filters: {}, label: "felpe", found: 9 }).map((p) => p.label), ["felpe"]);
  assert.deepEqual(partsNeedingSimilar([], { filters: {}, label: "felpe", found: 10 }), []);
  assert.deepEqual(partsNeedingSimilar([], { filters: { product_code: "123" }, label: "123", found: 0 }), []);
});

test("piu' articoli con pochi prodotti: una sola chiamata, domande distribuite tra gli articoli", () => {
  // Istruzioni: gli articoli deboli, la divisione equa, il campo "articolo".
  assert.deepEqual([evenSplit(9, 2), evenSplit(9, 3), evenSplit(9, 4), evenSplit(9, 1)], ["5 e 4", "3, 3 e 3", "3, 2, 2 e 2", "9"]);
  const prompt = buildSimilarPrompt("felpe nere e scarpe bianche", "", VOCAB, {
    found: 3, max: 9, understood: "{}", branch: "", whole: "felpe nere e scarpe bianche",
    parts: [{ label: "felpe di colore nero", found: 3 }, { label: "scarpe di colore bianco", found: 0 }],
  });
  assert.match(prompt, /1\. "felpe di colore nero" \(3 prodotti\)/);
  assert.match(prompt, /2\. "scarpe di colore bianco" \(nessun prodotto\)/);
  assert.match(prompt, /il piu' equamente possibile tra questi articoli \(5 e 4\)/);
  assert.match(prompt, /\{"domande": \[\{"articolo": "\.\.\.", "domanda"/);
  // Il nome scritto da Gemini si riconduce all'articolo.
  const labels = ["felpe di colore nero", "scarpe di colore bianco"];
  assert.equal(partOf("Scarpe di colore  bianco", labels), "scarpe di colore bianco");
  assert.equal(partOf("2. scarpe di colore bianco", labels), "scarpe di colore bianco");
  assert.equal(partOf("cappelli", labels), undefined);
  // Barra: le 6 visibili alternano gli articoli (ognuno dalla sua domanda piu' larga).
  const q = (label, count, part) => ({ label, filters: { sottocategoria: label }, count, part });
  const batch = { id: "m", question: "felpe nere e scarpe bianche", used: [], questions: [
    q("F1", 50, labels[0]), q("F2", 40, labels[0]), q("F3", 30, labels[0]), q("F4", 20, labels[0]), q("F5", 10, labels[0]),
    q("S1", 8, labels[1]), q("S2", 6, labels[1]), q("S3", 0, labels[1]), q("S4", 2, labels[1]),
  ] };
  assert.deepEqual(visibleQuestions(batch).map((x) => x.label), ["F1", "S1", "F2", "S2", "F3", "S4"]);
  // Cliccata S1: entra un'altra domanda, la barra resta divisa.
  assert.deepEqual(visibleQuestions(markUsed(batch, "S1")).map((x) => x.label), ["F1", "S2", "F2", "S4", "F3", "F4"]);
});

test("resoconto delle domande simili: una riga per domanda, con il motivo se scartata", () => {
  const original = { sottocategoria: "gilet", color_tone: "chiaro" };
  const offer = { sottocategoria: "gilet", color_tone: "medio" };
  const candidates = [
    { label: "Gilet", filters: { sottocategoria: "gilet" } },
    { label: "Gilet bianchi", filters: { sottocategoria: "gilet", color: "bianco" } },
    { label: "Gilet di tonalita' media", filters: offer },
    { label: "Gilet e basta", filters: { sottocategoria: "gilet" } },
  ];
  const decisions = similarDecisions(candidates, [4, 0, 2, 4], FEATURES, [original, offer]);
  assert.deepEqual(decisions.map((d) => d.reason), ["tenuta", "0 prodotti anche senza i filtri del pannello", "stessi filtri della domanda o di un pulsante Si'",
    "stessi filtri di un'altra domanda simile"]);
  // Le stesse regole di similarToShow.
  assert.deepEqual(similarToShow(candidates, [4, 0, 2, 4], FEATURES, [original, offer]).map((q) => q.label), ["Gilet"]);
  const report = similarReport("gilet chiari", 5, decisions, [{ label: "Gilet XYZ", reason: "non contata (errore del database)" }]);
  assert.match(report, /Gemini ne ha proposte 5, tenute 1/);
  assert.match(report, /\+ Gilet \(4 prodotti\): tenuta/);
  assert.match(report, /- Gilet bianchi \(0 prodotti\): 0 prodotti anche senza/);
  assert.match(report, /- Gilet XYZ: non contata/);
});

test("preferenze: i filtri della domanda di partenza che la domanda simile non cambia ordinano", () => {
  const GROUPED = compileVocabulary([...fixture("feature-vocabulary.json").filter((r) => r.kind === "caratteristica"),
    ...fixture("facet-vocabulary.json")], { collo: { label: "collo", alternative: true },
    prestazioni: { label: "prestazioni", alternative: false } });
  const original = { sottocategoria: "felpe", color: "nero", size: "s", required_features: "cappuccio", max_price: 100 };
  // "Felpe sportive girocollo taglia M": la taglia e il cappuccio cambiano, nero e prezzo no.
  const similar = { sottocategoria: "felpe", styles: "sportivo", required_features: "girocollo", size: "m" };
  const prefer = preferencesFor(original, similar, GROUPED);
  assert.deepEqual(prefer.map((p) => [p.label, p.filters]),
    [["colore nero", { color: "nero" }], ["sotto 100 euro", { max_price: 100 }]]);
  // "Felpe girocollo": anche la taglia S ordina.
  assert.deepEqual(preferencesFor(original, { sottocategoria: "felpe", required_features: "girocollo" }, GROUPED)
    .map((p) => p.label), ["colore nero", "taglia S", "sotto 100 euro"]);
  // "Felpe grigie": il nero no (il colore lo cambia la domanda simile); il cappuccio si', con le sue voci.
  assert.deepEqual(preferencesFor(original, { sottocategoria: "felpe", color: "grigio" }, GROUPED)
    .map((p) => [p.label, p.filters]),
  [["taglia S", { size: "s" }], ["sotto 100 euro", { max_price: 100 }], ["con cappuccio", { required_features: "cappuccio" }]]);
  // Una caratteristica di un gruppo che si somma resta preferenza anche accanto a un'altra.
  const waterproof = preferencesFor({ required_features: "impermeabile" }, { required_features: "girocollo" }, GROUPED);
  assert.deepEqual(waterproof.map((p) => p.filters), [{ required_features: "girocollo, impermeabile" }]);
  // Solo la logica dei colori, senza colore: nessuna preferenza.
  assert.deepEqual(preferencesFor({ color_logic: "AND" }, {}, GROUPED), []);
});

test("preferenze al contrario (esclusioni) e richieste con piu' articoli", () => {
  const GROUPED = compileVocabulary([...fixture("feature-vocabulary.json").filter((r) => r.kind === "caratteristica"),
    ...fixture("facet-vocabulary.json")], { collo: { label: "collo", alternative: true } });
  // "felpe non nere senza zip" -> "Felpe con cappuccio": prima le non nere e senza zip.
  const original = { sottocategoria: "felpe", excluded_color: "nero", excluded_features: "zip", excluded_brand: "Nike" };
  const prefer = preferencesFor(original, { sottocategoria: "felpe", required_features: "cappuccio" }, GROUPED);
  assert.deepEqual(prefer.map((p) => [p.label, p.filters]), [
    ["non nero", { excluded_color: "nero" }], ["non Nike", { excluded_brand: "Nike" }],
    ["senza zip", { excluded_features: "zip" }]]);
  // La domanda simile esclude gia' il nero: filtra, non serve come preferenza; chiede la zip: niente "senza zip".
  assert.deepEqual(preferencesFor(original, { sottocategoria: "felpe", excluded_color: "nero", required_features: "zip" },
    GROUPED).map((p) => p.label), ["non Nike"]);

  // "scarpe bianche taglia 42 e una borsa nera": domanda simile su un solo articolo -> quello della stessa categoria.
  const two = { sub_queries: [{ sottocategoria: "sneakers", color: "bianco", size: "42" }, { sottocategoria: "borse", color: "nero" }] };
  assert.deepEqual(preferencesFor(two, { sottocategoria: "borse", max_price: 80 }, GROUPED).map((p) => p.label), ["colore nero"]);
  // Domanda simile con piu' articoli: ogni preferenza ordina il suo (item = posizione in sub_queries).
  const both = preferencesFor(two, { sub_queries: [{ sottocategoria: "sneakers", size: "43" }, { sottocategoria: "borse" }] }, GROUPED);
  assert.deepEqual(both.map((p) => [p.label, p.item]), [["colore bianco", 0], ["colore nero", 1]]);
  // Un articolo senza corrispondente (cappelli): nessuna preferenza per lui.
  assert.deepEqual(preferencesFor(two, { sub_queries: [{ sottocategoria: "cappelli" }] }, GROUPED), []);
  // Il browser rimanda anche l'articolo.
  assert.deepEqual(sanitizePreferences([{ label: "colore nero", filters: { color: "nero" }, item: 1 },
    { label: "x", filters: { color: "rosso" }, item: 99 }]),
  [{ label: "colore nero", filters: { color: "nero" }, item: 1 }, { label: "x", filters: { color: "rosso" } }]);
});

test("preferenze rimandate dal browser e ordine: prima chi ne rispetta di piu', stessi prodotti", () => {
  assert.deepEqual(sanitizePreferences([{ label: "taglia S", filters: { size: "s", sub_queries: [{}] } }, { label: 3 }, "x"]),
    [{ label: "taglia S", filters: { size: "s" } }]);
  assert.deepEqual(sanitizePreferences("no"), []);
  const items = [1, 2, 3, 4].map((id) => ({ row: { id } }));
  const ordered = preferredFirst(items, new Map([[3, 2], [4, 1], [2, 1]]));
  assert.deepEqual(ordered.map((i) => i.row.id), [3, 2, 4, 1]);
});

test("domande simili dopo la risposta: la richiesta del browser si controlla", () => {
  const ok = sanitizeSimilarRequest({
    whole: { sottocategoria: "felpe", color: "nero", sub_queries: [{ sottocategoria: "felpe" }] }, found: 1, multi: false,
    weak: [{ filters: { sottocategoria: "felpe", color: "nero" }, label: "felpe nere", found: 1 },
      { filters: { sottocategoria: "borse" }, label: "borse", found: 30 }, // troppi prodotti: non servono domande simili
      { filters: { sottocategoria: "zaini" }, label: "", found: 0 }],
    avoid: [{ sottocategoria: "felpe", color_role: "secondario" }, "x"],
  });
  assert.deepEqual(ok.weak, [{ filters: { sottocategoria: "felpe", color: "nero" }, label: "felpe nere", found: 1 }]);
  assert.deepEqual(ok.avoid, [{ sottocategoria: "felpe", color_role: "secondario" }]);
  assert.deepEqual(ok.whole.sub_queries, [{ sottocategoria: "felpe" }]);
  assert.equal(ok.multi, false);
  // Senza parti con pochi prodotti, senza filtri o con numeri strani: niente.
  assert.equal(sanitizeSimilarRequest({ whole: {}, found: 1, weak: [] }), null);
  assert.equal(sanitizeSimilarRequest({ whole: {}, found: -1, weak: [{ filters: {}, label: "a", found: 0 }] }), null);
  assert.equal(sanitizeSimilarRequest("x"), null);
});

test("barra fissa: i gruppi entrano quando vengono superati scorrendo e restano per sempre", () => {
  const q = (label, count) => ({ label, filters: {}, count });
  const first = { id: "a", question: "felpe nere", used: [], questions: [q("X", 2)], messageId: "m1" };
  const second = { id: "b", question: "gilet chiari", used: [], questions: [q("Y", 0)], messageId: "m2" };
  // Nessun gruppo superato: niente barra.
  assert.deepEqual(barBatches([first, second]), []);
  // Superato il primo: entra; il secondo (anche se ora trova 0 prodotti) entra quando lo si supera.
  const passed = [markPassed(first), second];
  assert.deepEqual(barBatches(passed).map((b) => b.id), ["a"]);
  assert.deepEqual(barBatches([passed[0], markPassed(second)]).map((b) => b.id), ["a", "b"]);
  // Gia' superato: stesso oggetto (nessun aggiornamento inutile).
  assert.equal(markPassed(passed[0]), passed[0]);
  // Gruppi vecchi senza risposta a cui appartenere: nella barra.
  assert.deepEqual(barBatches([{ id: "c", question: "x", used: [], questions: [] }]).map((b) => b.id), ["c"]);
});
