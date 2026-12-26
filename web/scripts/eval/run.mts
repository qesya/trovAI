// Valutazione ripetibile della ricerca: esegue runSearch (lo stesso codice del sito) su
// ogni domanda di queries.json, sul catalogo di valutazione (schema separato), e salva
// i risultati con data in scripts/eval/results/.
//
//   npm run eval                      tutte le domande, con Gemini se configurato
//   npm run eval -- --no-gemini       come se Gemini non rispondesse (sovraccarico): parole
//                                     chiave, oppure "riprova" se la domanda non si capisce
//   npm run eval -- --only E01,A03    solo alcune domande
//   npm run eval -- --vettori off     senza ricerca per significato (per confrontare)
//   npm run eval -- --stabilita       ogni domanda due volte (con Gemini, senza la memoria
//                                     delle risposte): la colonna "Instabili" conta le
//                                     risposte diverse. Usa il doppio delle chiamate: solo
//                                     quando cambiano le istruzioni di Gemini.
//   npm run eval -- --domande difficili  le domande di queries-difficili.json (grafiche, loghi, negazioni,
//                                     frasi complesse): risultati e confronto separati dalle altre
//   npm run eval -- --domande nuove   le 30 domande della Fase 1.5 (queries-nuove.json: occasioni e
//                                     stili, grafiche, impossibili), anche loro con risultati separati
//   npm run eval -- --domande-simili  con le domande simili (seconda chiamata a Gemini quando
//                                     i prodotti sono 9 o meno): le elenca nei risultati
//   npm run eval -- --confronta <file>  confronta con quel risultato di scripts/eval/results/ invece che
//                                     con l'ultimo delle stesse domande e dello stesso modello di vettori
//   npm run eval -- --memoria <file>  salva in quel file le risposte di Gemini sui filtri e le riusa: per
//                                     confrontare due modelli di vettori con gli stessi identici filtri
//
// Non usa i link Awin (nessuna chiamata esterna oltre a Gemini) e non scrive in "public".
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

import { AISettings } from "../../src/lib/server/ai-client.ts";
import { rememberFilters } from "./filter-memory.mjs";
import { answerDifferences, baselineFile, isWrong, resolveTitles, scoreQuery, summarize, summaryTable, validateQueries, vectorTag } from "./metrics.mjs";

const here = dirname(fileURLToPath(import.meta.url));
const args = process.argv.slice(2);
const option = (name: string) => {
  const index = args.indexOf(name);
  return index >= 0 ? args[index + 1] : undefined;
};
const noGemini = args.includes("--no-gemini");
const vectorsOff = option("--vettori") === "off";
const only = option("--only")?.split(",").map((id) => id.trim());
const delayMs = Number(option("--delay") ?? (noGemini ? 0 : 1500));
// Mostra il motivo quando Gemini non risponde (di solito nascosto per tenere pulito l'elenco).
const showErrors = args.includes("--errori");
// Stabilita' (solo con --stabilita): con Gemini ogni domanda si fa due volte, senza la
// memoria delle risposte (altrimenti la seconda sarebbe sempre uguale alla prima).
const stability = !noGemini && args.includes("--stabilita");
// Domande simili: di norma spente (una chiamata in piu' per ogni domanda con pochi prodotti).
const similar = args.includes("--domande-simili");

interface Score {
  results: number; saysNone: boolean; precision: number | null; firstRank: number | null;
  // Solo per le domande sui colori.
  missing?: string[]; intruders?: string[]; orderOk?: boolean; exact?: boolean;
}
interface Query { id: string; type: string; question: string; expected: string[]; last?: string[]; vietati?: string[]; note?: string }
// Insieme di domande: queries.json (predefinito) o queries-<nome>.json con --domande <nome>.
const set = option("--domande");
const file = JSON.parse(readFileSync(join(here, set ? `queries-${set}.json` : "queries.json"), "utf8")) as { schema: string; queries: Query[] };
const schema = option("--schema") ?? file.schema;

// Impostazioni solo per questo processo: schema di valutazione, niente link Awin.
process.env.DATABASE_SCHEMA = schema;
process.env.AWIN_LINK_BUILDER_ENABLED = "0";
// La valutazione misura le risposte dell'IA, non la fortuna con la quota: se Google chiede di
// aspettare (429 al minuto del piano gratuito, anche per i token) si aspetta fino a 60 s, invece
// del massimo di 4 s del sito, dove una persona aspetta e si passa subito alle parole chiave.
// Valori in .env.local o nell'ambiente hanno la precedenza.
process.env.IA_ATTESA_MAX_S ??= "60";
process.env.IA_TENTATIVI ??= "4";
delete process.env.APP_DEBUG;
// Gemini configurato ma che non risponde: cosi' si misura cosa vede l'utente in quei momenti.
if (noGemini) {
  process.env.GEMINI_OUTAGE = "1";
  process.env.VECTOR_SEARCH = "off";
}
if (vectorsOff) process.env.VECTOR_SEARCH = "off";
if (stability) process.env.GEMINI_CACHE = "off";
if (!similar) process.env.SIMILAR_QUESTIONS = "off";

// Risultato di base scelto prima di fare le domande: un nome sbagliato si scopre subito.
const resultsDir = join(here, "results");
mkdirSync(resultsDir, { recursive: true });
const setTag = set ? `_domande-${set}` : "";
const { embeddingModel: vectorModel, embeddingPhotosOnly: photosOnly } = new AISettings();
const vectorsTag = vectorsOff || noGemini ? "" : vectorTag(vectorModel, photosOnly);
let previousFile: string | undefined;
try {
  if (args.includes("--confronta") && !option("--confronta")) throw new Error("--confronta vuole il nome di un file.");
  previousFile = baselineFile(readdirSync(resultsDir), { setTag, vectorsTag, wanted: option("--confronta") });
} catch (problem) {
  console.error((problem as Error).message);
  process.exit(1);
}

const memoryFile = option("--memoria");
if (args.includes("--memoria") && (!memoryFile || stability)) {
  console.error("--memoria vuole il nome di un file e non va con --stabilita (la seconda risposta sarebbe la prima).");
  process.exit(1);
}
const memory = memoryFile ? rememberFilters(memoryFile, globalThis.fetch) : null;
if (memory) globalThis.fetch = memory.fetch;

const { query } = await import("../../src/lib/server/db.ts");
const { runSearch } = await import("../../src/lib/server/search.ts");

// Lo schema deve contenere davvero il catalogo: mai leggere "public" per sbaglio.
const [located] = await query<{ schema: string }>(
  "SELECT n.nspname AS schema FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.oid = to_regclass('catalog_search')",
);
if (located?.schema !== schema) {
  console.error(`Il catalogo di valutazione non e' nello schema ${schema}: esegui prima la pipeline (eval_catalog).`);
  process.exit(1);
}
const catalog = await query<{ id: number; sku: string; title: string }>("SELECT id, sku, title FROM catalog_search");
const skuOf = new Map(catalog.map((row) => [row.id, row.sku]));
const titleOf = new Map(catalog.map((row) => [row.sku, row.title]));
// I report della pipeline stampano il titolo originale del negozio: serve anche quello per trovare i prodotti.
const sourceTitles = new Map(
  (await query<{ sku: string; source_title: string | null }>("SELECT s.sku, p.source_title FROM catalog_search AS s JOIN catalog_products AS p ON p.id = s.product_id"))
    .map((row) => [row.sku, row.source_title]),
);
const resolved = resolveTitles(file.queries, catalog.map((row) => ({ ...row, source_title: sourceTitles.get(row.sku) ?? null })));
file.queries = resolved.queries;
const errors = [...resolved.errors, ...validateQueries(file.queries, new Set(skuOf.values()))];
if (errors.length) {
  console.error("Domande non valide:\n- " + errors.join("\n- "));
  process.exit(1);
}

// Le domande con soli vietati non hanno attesi: elenco vuoto.
const queries = file.queries.filter((q) => !only || only.includes(q.id)).map((q) => ({ ...q, expected: q.expected ?? [] }));
const rows = [];
for (const [index, q] of queries.entries()) {
  // Il sito avvisa quando Gemini non risponde e usa le parole chiave: lo si registra.
  let gemini = !noGemini;
  const warn = console.warn;
  const error = console.error;
  // Gli altri avvisi (es. "Ricerca per significato non disponibile") si vedono.
  console.warn = (...parts: unknown[]) => {
    if (String(parts[0]).includes("fallback")) gemini = false;
    if (showErrors || !String(parts[0]).includes("fallback")) warn(...parts);
  };
  console.error = (...parts: unknown[]) => {
    if (showErrors || !String(parts[0]).includes("Estrazione Gemini")) error(...parts);
  };
  const started = Date.now();
  let response;
  let again;
  let geminiFirst = gemini;
  let geminiSecond = false;
  try {
    response = await runSearch(q.question, "");
    geminiFirst = gemini;
    if (stability) {
      if (delayMs) await new Promise((r) => setTimeout(r, delayMs));
      gemini = true;
      again = await runSearch(q.question, "");
      geminiSecond = gemini;
    }
  } finally {
    console.warn = warn;
    console.error = error;
  }
  const ms = Date.now() - started;
  const skus = response.products.map((p) => skuOf.get(p.id) ?? `id:${p.id}`);
  // Confronto solo se Gemini ha risposto tutte e due le volte (un errore non e' instabilita').
  const unstable = again && geminiFirst && geminiSecond
    ? answerDifferences({ filters: response.filters, skus },
      { filters: again.filters, skus: again.products.map((p) => skuOf.get(p.id) ?? `id:${p.id}`) })
    : null;
  gemini = geminiFirst;
  const score: Score = scoreQuery(q, skus, false);
  rows.push({
    id: q.id, type: q.type, question: q.question, expected: q.expected, gemini, vectors: Boolean(response.vectors),
    similar: (response.similarGroups ?? []).flatMap((g) => g.questions.map((s) => `${g.question === q.question ? "" : `[${g.question}] `}${s.label} (${s.count})`)),
    retry: Boolean(response.retry),
    ms, unstable, filters_again: unstable?.length ? again?.filters : undefined,
    ...score, message: response.message, filters: response.filters,
    top: skus.slice(0, 10).map((sku) => ({ sku, title: titleOf.get(sku) ?? null, expected: q.expected.includes(sku) })),
  });
  const mark = response.retry ? "..."
    : q.type === "impossibili" ? (score.saysNone ? "OK" : "NO")
    : q.type === "colori" || q.type === "regole" ? (score.exact ? "OK" : "NO") : score.firstRank ? `#${score.firstRank}` : "--";
  const tags = `${gemini ? "" : "[senza Gemini] "}${response.vectors ? "[vettori] " : ""}${response.similarGroups?.length ? `[${response.similarGroups.reduce((n, g) => n + g.questions.length, 0)} domande simili] ` : ""}${response.retry ? "[riprova: domanda non capita senza Gemini] " : ""}${unstable?.length ? `[instabile: ${unstable.join(", ")}] ` : ""}`;
  console.log(`${String(index + 1).padStart(2)}/${queries.length} ${q.id} ${mark.padEnd(3)} ${tags}${q.question}`);
  if (delayMs && index < queries.length - 1) await new Promise((r) => setTimeout(r, delayMs));
}

const summary = summarize(rows);
const previous = previousFile ? JSON.parse(readFileSync(join(resultsDir, previousFile), "utf8")) : null;
const stamp = new Date().toISOString().replace(/[:]/g, "-").replace(/\..+/, "");
const label = `${stamp}${setTag}${vectorsTag}${noGemini ? "_senza-gemini" : ""}${vectorsOff ? "_senza-vettori" : ""}`;
const table = summaryTable(summary, previous?.summary);
writeFileSync(join(resultsDir, `${label}.json`), JSON.stringify({
  date: new Date().toISOString(), schema, gemini: !noGemini, vectors: !vectorsOff, vector_model: vectorsOff || noGemini ? null : vectorModel, photos_only: photosOnly, model: new AISettings().modelFor("filtri"),
  compared_with: previousFile ?? null, summary, rows,
}, null, 2));
// Sbagliate: risultati mostrati che non vanno bene. Le rimandate sono elencate a parte.
const failures = rows.filter(isWrong);
const retried = rows.filter((r) => r.retry);
writeFileSync(join(resultsDir, `${label}.md`), [
  `# Valutazione ricerca ${label}`, "", `Schema: ${schema} · Gemini: ${noGemini ? "no" : "si"} · Vettori: ${vectorsOff || noGemini ? "no" : vectorModel}${photosOnly ? " (solo foto)" : ""}` +
    (previousFile ? ` · confronto con ${previousFile}` : ""), "", table, "",
  "## Domande non riuscite", "",
  ...failures.map((r) => `- **${r.id}** (${r.type}) "${r.question}" → ${r.results} risultati` +
    (r.type === "colori" || r.type === "regole"
      ? ` · mancanti: ${(r.missing ?? []).map((s) => titleOf.get(s) ?? s).join("; ") || "nessuno"}` +
        ` · ${r.type === "regole" ? "vietati usciti" : "intrusi"}: ${(r.intruders ?? []).map((s) => titleOf.get(s) ?? s).join("; ") || "nessuno"}${r.orderOk ? "" : " · ordine sbagliato"}` +
        (r.type === "regole" && r.top.length ? ` · primi: ${r.top.slice(0, 3).map((t) => t.title).join("; ")}` : "")
      : r.top.length ? `, primi: ${r.top.slice(0, 3).map((t) => t.title).join("; ")}` : "") + (r.gemini ? "" : " [senza Gemini]")),
  ...(rows.some((r) => r.unstable?.length) ? ["", "## Instabili (stessa domanda, risposta diversa la seconda volta)", "",
    ...rows.filter((r) => r.unstable?.length).map((r) => `- **${r.id}** "${r.question}" → cambiano: ${(r.unstable ?? []).join(", ")}`)] : []),
  ...(rows.some((r) => r.similar.length) ? ["", "## Domande simili proposte", "",
    ...rows.filter((r) => r.similar.length).map((r) => `- **${r.id}** "${r.question}" (${r.results}) → ${r.similar.join(" · ")}`)] : []),
  ...(retried.length ? ["", "## Rimandate (senza Gemini la domanda non si capisce: il sito chiede di attendere)", "",
    ...retried.map((r) => `- **${r.id}** (${r.type}) "${r.question}"`)] : []),
].join("\n") + "\n");
console.log("\n" + table);
if (memory) console.log(`\nFiltri: ${memory.stats.riusate} risposte riusate, ${memory.stats.nuove} nuove.`);
console.log(`\nRisultati salvati in scripts/eval/results/${label}.json (e .md)`);
process.exit(0);
