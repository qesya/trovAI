// Misure della valutazione (scripts/eval/metrics.mjs).
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

import { rememberFilters } from "../scripts/eval/filter-memory.mjs";
import { baselineFile, isWrong, scoreQuery, summarize, summaryTable, validateQueries, vectorTag } from "../scripts/eval/metrics.mjs";

test("precisione nei primi 5 e posizione del primo atteso", () => {
  const one = { type: "esatte", expected: ["a"] };
  assert.deepEqual(scoreQuery(one, ["x", "a", "y"]), { results: 3, saysNone: false, precision: 1, firstRank: 2 });
  assert.equal(scoreQuery(one, ["x", "y", "z", "w", "v", "a"]).precision, 0); // fuori dai primi 5
  assert.equal(scoreQuery(one, ["x", "y", "z", "w", "v", "a"]).firstRank, 6);
  const many = { type: "attributi", expected: ["a", "b", "c", "d", "e", "f", "g"] };
  assert.equal(scoreQuery(many, ["a", "x", "b", "c", "y"]).precision, 3 / 5);
  assert.deepEqual(scoreQuery(one, []), { results: 0, saysNone: true, precision: 0, firstRank: null });
});

test("impossibili: giusto solo se l'app non mostra niente", () => {
  const none = { type: "impossibili", expected: [] };
  assert.equal(scoreQuery(none, []).saysNone, true);
  assert.equal(scoreQuery(none, ["a"]).saysNone, false);
});

test("riepilogo per tipo e confronto con la versione precedente", () => {
  const rows = [
    { type: "esatte", precision: 1, firstRank: 1, saysNone: false, gemini: true, vectors: true },
    { type: "esatte", precision: 0, firstRank: null, saysNone: true, gemini: false },
    { type: "impossibili", precision: null, firstRank: null, saysNone: true, gemini: true },
  ];
  const summary = summarize(rows);
  assert.equal(summary.esatte.precisione_primi_5, 0.5);
  assert.equal(summary.esatte.mrr, 0.5);
  assert.equal(summary.esatte.nessun_risultato_per_errore, 1);
  assert.equal(summary.esatte.senza_gemini, 1);
  assert.equal(summary.esatte.con_vettori, 1);
  assert.equal(summary.impossibili.impossibili_corrette, 1);
  assert.equal(summary.totale.domande, 3);
  const table = summaryTable(summary, { esatte: { ...summary.esatte, precisione_primi_5: 0.25 } });
  assert.ok(table.includes("| esatte | 2 | 50% (+25 pt)"));
});

test("controllo del file delle domande", () => {
  const known = new Set(["a"]);
  assert.deepEqual(validateQueries([{ id: "E1", type: "esatte", question: "x", expected: ["a"] }], known), []);
  const errors = validateQueries([
    { id: "E1", type: "esatte", question: "x", expected: ["b"] },
    { id: "E1", type: "boh", question: "", expected: [] },
    { id: "I1", type: "impossibili", question: "y", expected: ["a"] },
  ], known);
  assert.equal(errors.length, 6); // sku sconosciuto, id ripetuto, tipo, domanda vuota, attesi mancanti, impossibile con attesi
});

test("domande sui colori: tutti gli attesi, nessun intruso, i secondari in fondo", () => {
  const entry = { id: "C01", type: "colori", question: "felpa bianca o nera", expected: ["a", "b", "c"], last: ["c"] };
  assert.equal(scoreQuery(entry, ["a", "b", "c"]).exact, true);
  const wrong = scoreQuery(entry, ["c", "a", "x"]);
  assert.deepEqual(wrong.missing, ["b"]);
  assert.deepEqual(wrong.intruders, ["x"]);
  assert.equal(wrong.orderOk, false);
  assert.equal(wrong.exact, false);
  const summary = summarize([{ type: "colori", gemini: true, ...scoreQuery(entry, ["a", "b", "c"]) },
    { type: "colori", gemini: true, ...wrong }]);
  assert.equal(summary.colori.colori_esatte, 0.5);
  assert.equal(summary.colori.colori_intrusi, 1);
  assert.match(summaryTable(summary), /Colori: 50% delle domande esatte/);
  assert.deepEqual(validateQueries([{ ...entry, last: ["z"] }]), ["C01: z in fondo ma non tra gli attesi"]);
});

test("senza Gemini: le domande rimandate non sono risposte sbagliate", () => {
  const rows = [
    { type: "attributi", gemini: false, retry: true, ...scoreQuery({ type: "attributi", expected: ["a"] }, []) },
    { type: "attributi", gemini: false, ...scoreQuery({ type: "attributi", expected: ["a"] }, ["b"]) },
    { type: "impossibili", gemini: false, ...scoreQuery({ type: "impossibili", expected: [] }, ["b"]) },
  ];
  assert.deepEqual(rows.map(isWrong), [false, true, true]);
  const summary = summarize(rows);
  assert.equal(summary.totale.rimandate, 1);
  assert.equal(summary.totale.sbagliate, 2);
  assert.match(summaryTable(summary), /Rimandate \(riprova\) \| Sbagliate/);
});

test("domande sulle regole: attesi tutti, nessun vietato, 'last' in fondo; titoli al posto degli SKU", async () => {
  const { resolveTitles } = await import("../scripts/eval/metrics.mjs");
  const entry = { id: "G1", type: "regole", question: "squalo", expected: ["a", "b"], last: ["b"], vietati: ["x"] };
  assert.equal(scoreQuery(entry, ["a", "z", "b"]).exact, true);
  assert.equal(scoreQuery(entry, ["b", "a"]).exact, false);            // ordine sbagliato
  assert.deepEqual(scoreQuery(entry, ["a", "b", "x"]).intruders, ["x"]); // vietato uscito
  assert.equal(isWrong({ type: "regole", ...scoreQuery(entry, ["a"]) }), true);
  const onlyForbidden = { id: "G2", type: "regole", question: "felpe senza logo", expected: [], vietati: ["x"] };
  assert.deepEqual(validateQueries([onlyForbidden], new Set(["x"])), []);
  assert.equal(scoreQuery(onlyForbidden, ["y"]).exact, true);
  assert.deepEqual(validateQueries([{ ...entry, vietati: ["a"] }], new Set(["a", "b"])), ["G1: a e' sia atteso sia vietato"]);
  const summary = summarize([{ type: "regole", gemini: true, expected: ["a"], ...scoreQuery(entry, ["a", "b"]) },
    { type: "regole", gemini: true, expected: [], ...scoreQuery(onlyForbidden, ["x"]) }]);
  assert.equal(summary.regole.regole_esatte, 0.5);
  assert.match(summaryTable(summary), /Regole: 50% delle domande giuste · attesi mancanti 0 · vietati usciti 1/);
  const catalog = [{ sku: "s1", title: "Puma Sneakers Speedcat" }, { sku: "s2", title: "Timberland Scarpa A" },
    { sku: "s3", title: "Timberland Scarpa B" }];
  const { queries, errors } = resolveTitles([{ id: "Q", type: "regole", question: "x", expected: ["titolo:puma sneakers speedcat"],
    vietati: ["titolo:Scarpa A", "ean:1"] }], catalog);
  assert.deepEqual(errors, []);
  assert.deepEqual([queries[0].expected, queries[0].vietati], [["s1"], ["s2", "ean:1"]]);
  assert.deepEqual(resolveTitles([{ id: "Q", expected: ["titolo:Timberland Scarpa"] }, { id: "R", expected: ["titolo:Nike"] }], catalog).errors,
    ["Q: piu' prodotti con titolo che contiene \"timberland scarpa\"", "R: nessun prodotto con titolo \"nike\""]);
});

test("il file delle domande difficili e' valido", async () => {
  const { readFileSync } = await import("node:fs");
  const file = JSON.parse(readFileSync(new URL("../scripts/eval/queries-difficili.json", import.meta.url), "utf8"));
  assert.equal(file.schema, "trovai_eval");
  assert.ok(file.queries.length >= 50);
  assert.deepEqual(validateQueries(file.queries), []);
});

test("domande nuove della Fase 1.5: 10 occasioni e stili, 10 grafiche, 10 impossibili, tutte valide", async () => {
  const { readFileSync } = await import("node:fs");
  const file = JSON.parse(readFileSync(new URL("../scripts/eval/queries-nuove.json", import.meta.url), "utf8"));
  assert.equal(file.schema, "trovai_eval");
  assert.deepEqual(validateQueries(file.queries), []);
  const count = (prefix) => file.queries.filter((q) => q.id.startsWith(prefix)).length;
  assert.deepEqual([count("S"), count("K"), count("Z")], [10, 10, 10]);
  assert.ok(file.queries.filter((q) => q.id.startsWith("Z")).every((q) => q.type === "impossibili"));
  // Nessuna domanda ripete una di quelle che ci sono gia'.
  const old = ["queries.json", "queries-difficili.json"].flatMap((name) =>
    JSON.parse(readFileSync(new URL(`../scripts/eval/${name}`, import.meta.url), "utf8")).queries.map((q) => q.question.toLowerCase()));
  assert.deepEqual(file.queries.filter((q) => old.includes(q.question.toLowerCase())), []);
});

test("titoli: vale anche il titolo originale del negozio, un prodotto conta una volta", async () => {
  const { resolveTitles } = await import("../scripts/eval/metrics.mjs");
  const catalog = [{ sku: "s1", title: "Sneakers Speedcat", source_title: "Puma Sneakers Speedcat Ballet White/Black" },
    { sku: "s2", title: "Felpa Blu", source_title: "Felpa Blu" }];
  const { queries, errors } = resolveTitles([{ id: "Q", expected: ["titolo:Puma Sneakers Speedcat Ballet White/Black", "titolo:speedcat",
    "titolo:Felpa Blu"] }], catalog);
  assert.deepEqual(errors, []);
  assert.deepEqual(queries[0].expected, ["s1", "s1", "s2"]);
});

test("risultato di base: stesse domande e stesso modello di vettori, oppure quello chiesto", () => {
  assert.equal(vectorTag("gemini-embedding-2"), "");
  assert.equal(vectorTag("siglip2", true), "_vettori-siglip2-solo-foto");
  const vectorsTag = vectorTag("mistral-multimodal-embed-1b");
  assert.equal(vectorsTag, "_vettori-mistral-multimodal-embed-1b");
  const files = [
    ".gitkeep", "2026-12-20.json", "2026-12-20.md", "2026-12-21_domande-nuove.json",
    "2026-12-22_vettori-mistral-multimodal-embed-1b.json", "2026-12-23_vettori-siglip2-base-patch16-256.json",
    "2026-12-24_domande-nuove_vettori-siglip2-base-patch16-256.json",
  ];
  assert.equal(baselineFile(files), "2026-12-20.json"); // Gemini non si confronta da solo con un altro modello
  assert.equal(baselineFile(files, { vectorsTag }), "2026-12-22_vettori-mistral-multimodal-embed-1b.json");
  assert.equal(baselineFile(files, { setTag: "_domande-nuove" }), "2026-12-21_domande-nuove.json");
  assert.equal(baselineFile(files, { setTag: "_domande-difficili" }), undefined);
  // Quello chiesto vince sul modello, ma deve esistere e avere le stesse domande.
  assert.equal(baselineFile(files, { vectorsTag, wanted: "scripts/eval/results/2026-12-20.md" }), "2026-12-20.json");
  assert.throws(() => baselineFile(files, { wanted: "2026-01-01" }), /non trovato/);
  assert.throws(() => baselineFile(files, { wanted: "2026-12-21_domande-nuove" }), /altro insieme/);
});

test("memoria dei filtri: riusa le risposte riuscite, mai i vettori, gli errori o la chiave", async () => {
  const dir = mkdtempSync(join(tmpdir(), "trovai-memoria-"));
  try {
    const file = join(dir, "filtri.json");
    const base = "https://generativelanguage.googleapis.com/v1beta/models/m";
    let calls = 0;
    let status = 503;
    const real = async () => new Response(`{"n":${++calls}}`, { status });
    const ask = (fetchFn, action, body = "{}") => fetchFn(`${base}:${action}?key=SEGRETA`, { method: "POST", body });
    const first = rememberFilters(file, real);
    assert.equal((await ask(first.fetch, "generateContent")).status, 503); // un errore non si salva
    status = 200;
    assert.equal(await (await ask(first.fetch, "generateContent")).text(), '{"n":2}');
    const second = rememberFilters(file, real); // un altro giro legge lo stesso file
    assert.equal(await (await ask(second.fetch, "generateContent")).text(), '{"n":2}');
    assert.deepEqual(second.stats, { riusate: 1, nuove: 0 });
    assert.equal(await (await ask(second.fetch, "generateContent", '{"altra":1}')).text(), '{"n":3}');
    await ask(second.fetch, "embedContent");
    await ask(second.fetch, "embedContent");
    assert.equal(calls, 5);
    assert.ok(!readFileSync(file, "utf8").includes("SEGRETA"));
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
});
