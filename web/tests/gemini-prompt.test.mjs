// Costanza di Gemini: istruzioni senza contraddizioni, esempi coerenti con il catalogo,
// memoria delle risposte, misura della stabilita' nella valutazione.
import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";

import { shadeFamilies, shadeNamesFor } from "../src/lib/colors.ts";
import { compileVocabulary } from "../src/lib/server/features.ts";
import { cacheKey, createResponseCache, normalizeQuestion } from "../src/lib/server/gemini-cache.ts";
import { PROMPT_EXAMPLES, aiShadeNames, buildPrompt, exampleFits, examplesPrompt } from "../src/lib/server/gemini-prompt.ts";
import { answerDifferences, summarize, summaryTable } from "../scripts/eval/metrics.mjs";

const fixture = (name) => JSON.parse(fs.readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8"));
const FEATURES = compileVocabulary([...fixture("feature-vocabulary.json").filter((r) => r.kind === "caratteristica"),
  ...fixture("facet-vocabulary.json")]);
// Liste come nel catalogo di valutazione.
const VOCAB = {
  productTypes: ["abbigliamento", "accessori", "scarpe"],
  subcategories: ["abiti", "ballerine", "borse", "camicie", "cappelli", "cappotti", "cardigan", "ciabatte", "cinture",
    "felpe", "giacche", "gilet", "intimo", "jeans", "magliette", "maglioni", "mocassini", "occhiali", "pantaloncini",
    "pantaloni", "polo", "portafogli", "sandali", "scarpe", "scarpe da barca", "sneakers", "stivali", "valigie", "zaini"],
  typeOfSubcategory: { giacche: "abbigliamento", stivali: "scarpe", cappelli: "accessori" },
  colors: ["arancione", "beige", "bianco", "blu", "giallo", "grigio", "marrone", "multicolore", "nero", "rosa", "rosso", "verde"],
  materials: ["lana", "pelle"],
  features: FEATURES,
};

test("istruzioni: niente parole chiave inventate, niente regole in contrasto", () => {
  const prompt = buildPrompt("qualcosa di sportivo", "", VOCAB);
  assert.doesNotMatch(prompt, /popolare riccamente/);
  assert.doesNotMatch(prompt, /search_keywords al massimo 3 parole/);
  assert.doesNotMatch(prompt, /formalita' solo se non c'e' un'occasione/);
  assert.match(prompt, /PAROLE CHIAVE \(`search_keywords`\): sono un FILTRO, quindi niente parole inventate/);
  assert.match(prompt, /`search_keywords` resta null/);
  // "Qualcosa da mettere" non e' solo abbigliamento: anche scarpe e accessori.
  assert.match(prompt, /"Qualcosa da mettere",\s+"da indossare", "un outfit" comprendono vestiti, scarpe e accessori/);
  // Lo stile scritto dall'utente resta insieme all'occasione.
  assert.match(prompt, /"outfit elegante per la montagna" -> occasione montagna e formalita' elegante/);
  // La stessa domanda da' sempre le stesse istruzioni.
  assert.equal(prompt, buildPrompt("qualcosa di sportivo", "", VOCAB));
});

test("esempi: tutti validi sul catalogo e scritti nelle istruzioni", () => {
  for (const example of PROMPT_EXAMPLES) assert.ok(exampleFits(example.filters, VOCAB), example.question);
  const prompt = buildPrompt("felpa nera", "", VOCAB);
  assert.match(prompt, /ESEMPI/);
  for (const example of PROMPT_EXAMPLES) assert.ok(prompt.includes(`"${example.question}" -> {`), example.question);
  // Ogni campo usato negli esempi e' un campo descritto nelle istruzioni.
  const fields = new Set(PROMPT_EXAMPLES.flatMap((e) => [...Object.keys(e.filters),
    ...(e.filters.sub_queries ?? []).flatMap((s) => Object.keys(s))]));
  for (const field of fields) assert.ok(prompt.includes(field), field);
  // Gli esempi non sono domande della valutazione (non si imparano le risposte).
  const evalQuestions = new Set(JSON.parse(fs.readFileSync(new URL("../scripts/eval/queries.json", import.meta.url), "utf8"))
    .queries.map((q) => q.question.toLowerCase()));
  for (const example of PROMPT_EXAMPLES) assert.ok(!evalQuestions.has(example.question.toLowerCase()), example.question);
});

test("esempi: tolti quelli con valori che il catalogo non ha", () => {
  const example = (filters) => ({ question: "x", filters });
  assert.equal(exampleFits({ sottocategoria: "costumi" }, VOCAB), false);
  assert.equal(exampleFits({ color: "bordeaux" }, VOCAB), false);
  assert.equal(exampleFits({ occasion_nodes: "luna" }, VOCAB), false);
  assert.equal(exampleFits({ required_features: "impermeabile, volante" }, VOCAB), false);
  assert.equal(exampleFits({ sub_queries: [{ sottocategoria: "giacche" }, { sottocategoria: "costumi" }] }, VOCAB), false);
  assert.equal(exampleFits({ unwanted_features: "streetwear, cappuccio", excluded_color: "nero" }, VOCAB), true);
  // Senza facce (catalogo vecchio): niente esempi con formalita', occasioni o condizioni.
  const old = { ...VOCAB, features: compileVocabulary(fixture("feature-vocabulary.json").filter((r) => r.kind === "caratteristica")) };
  assert.equal(exampleFits({ occasion_nodes: "montagna" }, old), false);
  assert.equal(exampleFits({ sottocategoria: "felpe", unwanted_features: "cappuccio" }, old), true);
  // Liste vuote (catalogo non letto): nessun controllo su quei campi.
  assert.equal(exampleFits({ sottocategoria: "costumi" }, { ...VOCAB, subcategories: [] }), true);
  assert.equal(examplesPrompt(VOCAB, [example({ sottocategoria: "costumi" })]), "");
  assert.match(examplesPrompt(VOCAB, [example({ sottocategoria: "felpe" })]), /"x" -> \{"sottocategoria":"felpe"\}/);
});

test("memoria: stessa domanda e stesse liste -> stessa chiave; una lista cambiata -> chiave nuova", () => {
  const key = (q, vocab = VOCAB, history = "") => cacheKey("modello", buildPrompt(normalizeQuestion(q), history.trim(), vocab));
  assert.equal(key("Felpe  nere "), key("felpe nere"));
  assert.notEqual(key("felpe nere"), key("felpe blu"));
  assert.notEqual(key("felpe nere"), key("felpe nere", VOCAB, "Utente: giacche"));
  assert.notEqual(key("felpe nere"), key("felpe nere", { ...VOCAB, subcategories: [...VOCAB.subcategories, "costumi"] }));
  assert.notEqual(key("felpe nere"), key("felpe nere", { ...VOCAB, colors: [...VOCAB.colors, "viola"] }));
  assert.notEqual(cacheKey("a", "p"), cacheKey("b", "p"));
});

test("memoria: copie, voci massime, scadenza", () => {
  let now = 0;
  const cache = createResponseCache({ maxEntries: 2, ttlMs: 100, now: () => now });
  cache.set("a", { color: "nero" });
  const got = cache.get("a");
  got.color = "blu";
  assert.deepEqual(cache.get("a"), { color: "nero" });
  cache.set("b", { color: "blu" });
  cache.get("a"); // "a" usata: esce "b"
  cache.set("c", { color: "rosso" });
  assert.equal(cache.size(), 2);
  assert.equal(cache.get("b"), undefined);
  assert.deepEqual(cache.get("a"), { color: "nero" });
  now = 500;
  assert.equal(cache.get("a"), undefined);
});

test("stabilita': conta i filtri e i primi 5, non il testo libero o l'ordine delle liste", () => {
  const same = answerDifferences(
    { filters: { color: "bianco, nero", semantic_query: "felpa", type_terms: null, sub_queries: [] }, skus: ["a", "b"] },
    { filters: { color: "Nero,bianco", semantic_query: "una felpa" }, skus: ["a", "b"] });
  assert.deepEqual(same, []);
  assert.deepEqual(answerDifferences(
    { filters: { color: "nero", search_keywords: "abbigliamento" }, skus: ["a", "b", "c"] },
    { filters: { color: "nero" }, skus: ["b", "a", "c"] }), ["search_keywords", "primi 5"]);
  // Solo l'ordine dopo il quinto: stabile.
  assert.deepEqual(answerDifferences({ filters: {}, skus: ["a", "b", "c", "d", "e", "f"] },
    { filters: {}, skus: ["a", "b", "c", "d", "e", "g"] }), []);
  const rows = [
    { type: "esatte", precision: 1, firstRank: 1, gemini: true, unstable: [] },
    { type: "esatte", precision: 1, firstRank: 1, gemini: true, unstable: ["color"] },
  ];
  assert.equal(summarize(rows).totale.instabili, 1);
  assert.match(summaryTable(summarize(rows)), /\| Sbagliate \| Instabili \|/);
  // Non misurata (senza Gemini o senza --stabilita): "-".
  assert.equal(summarize([{ ...rows[0], unstable: null }]).totale.instabili, null);
});

test("errori di Gemini: quale limite e' finito e se riprovare", async () => {
  const { describeGeminiError } = await import("../src/lib/server/gemini-errors.ts");
  const quota = (id, value, extra = "") => `ApiError: {"error":{"code":429,"message":"You exceeded your current quota.\\n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: ${value}","details":[{"violations":[{"quotaId":"${id}","quotaValue":"${value}"}]}${extra}]}}`;
  const daily = describeGeminiError(quota("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "250"));
  assert.equal(daily.retryable, false);
  assert.match(daily.text, /GenerateRequestsPerDayPerProjectPerModel-FreeTier \(limite 250\) - limite giornaliero/);
  const minute = describeGeminiError(quota("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "15", ',{"retryDelay":"33s"}'));
  assert.equal(minute.retryable, true);
  assert.match(minute.text, /PerMinute.*\(limite 15\) - riprova tra 33s/);
  assert.deepEqual(describeGeminiError(new Error("got status: 503 UNAVAILABLE")), { retryable: true, text: "Gemini sovraccarico (503)" });
  assert.equal(describeGeminiError(new Error("chiave non valida")).retryable, false);
});

test("caratteristiche divise per gruppo: Gemini traduce le parole dell'utente nella voce vicina", async () => {
  const { groupAlternatives } = await import("../src/lib/server/features.ts");
  const groups = { collo: { label: "collo", alternative: true }, prestazioni: { label: "prestazioni", alternative: false } };
  const features = compileVocabulary(fixture("feature-vocabulary.json").filter((r) => r.kind === "caratteristica"), groups);
  const prompt = buildPrompt("felpa a collo basso", "", { ...VOCAB, features });
  assert.match(prompt, /COLLO:\n( {4}- .*\n)* {4}- girocollo/);
  assert.match(prompt, /SEI L'INTERPRETE/);
  assert.match(prompt, /"collo\s+basso" o "collo tondo" -> girocollo/);
  // Alternative solo nei gruppi in cui le voci si sostituiscono.
  assert.deepEqual(new Set(groupAlternatives(features, "girocollo")), new Set(["scollo a v", "colletto", "cappuccio", "collo alto"]));
  assert.deepEqual(groupAlternatives(features, "impermeabile"), []);
  assert.deepEqual(groupAlternatives(compileVocabulary(fixture("feature-vocabulary.json")), "girocollo"), []);
});

test("colori nelle istruzioni: costruiti dall'albero del DB, solo per i colori del catalogo", () => {
  const prompt = buildPrompt("felpa vinaccia", "", VOCAB);
  // Ogni sfumatura dei colori del catalogo compare con la sua tonalita'.
  for (const family of shadeFamilies().filter((f) => VOCAB.colors.includes(f.color))) {
    assert.match(prompt, new RegExp(`${family.name} \\(${family.shade}`));
  }
  // "lilla" e' del viola, che nel catalogo di prova non c'e'.
  assert.doesNotMatch(prompt, /lilla \(/);
  assert.match(prompt, /- rosso: bordeaux \(scuro, borgogna/);
  // Niente piu' esempi scritti a mano per i colori di moda.
  assert.doesNotMatch(prompt, /bordeaux -> rosso, navy -> blu/);
  // Solo il colore dei dettagli: il colore principale non si inventa.
  assert.match(prompt, /nomina SOLO il colore dei dettagli/);
  // Le sfumature che Gemini puo' scegliere seguono lo stesso albero.
  assert.deepEqual(shadeNamesFor(["verde"]), ["militare", "oliva", "menta"]);
  // Le sfumature dei prodotti che l'albero non ha: nelle istruzioni e tra le scelte di Gemini.
  const names = { vinaccia: "rosso", "verde salvia": "verde", bordeaux: "rosso", lilla: "viola", rosso: "rosso" };
  const withNames = buildPrompt("pantaloni salvia", "", { ...VOCAB, colorNames: names });
  assert.match(withNames, /prodotti \(scelte anche loro in `color_shade_name`\):\n\s+- verde: verde salvia\n\s+- rosso: vinaccia\n/);
  assert.match(withNames, /color_word "salvia"/);
  assert.deepEqual(aiShadeNames(["verde", "rosso"], names), ["bordeaux", "militare", "oliva", "menta", "verde salvia", "vinaccia"]);
  assert.equal(shadeNamesFor([]).length, shadeFamilies().length);
});
