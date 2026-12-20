// Fase 0.4: il sito risponde sempre. Filtri dall'IA con risposta valida, tempo scaduto, 429,
// JSON non valido e chiave mancante: mai un errore tecnico; senza filtri -> null, e la ricerca
// usa le parole chiave per le domande semplici e "riprova" per le altre.
import assert from "node:assert/strict";
import { test } from "node:test";

import { AIClient, AISettings, Pace } from "../src/lib/server/ai-client.ts";
import { filtersFromAI } from "../src/lib/server/filters-call.ts";

const ok = (text) => ({ text, candidates: [{ finishReason: "STOP" }] });
const timeout = () => Object.assign(new Error("The operation was aborted due to timeout"), { name: "TimeoutError" });
const REQUEST = { prompt: "felpa nera", cachePrompt: "felpa nera", schema: { type: "OBJECT" }, typeOfSubcategory: { felpe: "abbigliamento" } };

function setup(...answers) {
  const calls = [];
  const provider = {
    generate: async (request) => {
      calls.push(request);
      const answer = answers.shift();
      if (answer instanceof Error) throw answer;
      return answer;
    },
    embed: async () => { throw new Error("non usato"); },
  };
  // Impostazioni del sito, senza attese vere tra un tentativo e l'altro.
  const settings = new AISettings({ IA_ATTESA_BASE_S: "0", IA_ATTESA_MAX_S: "0" });
  const make = () => new AIClient("filtri", provider, settings, { pace: new Pace(0, 0), sleep: async () => {}, log: () => {} });
  return { calls, make };
}

test("risposta valida: i filtri, con il tempo massimo breve dei filtri", async () => {
  const { calls, make } = setup(ok('{"sottocategoria":"felpe","color":"nero"}'));
  const filters = await filtersFromAI(make, REQUEST, null);
  assert.deepEqual([filters.sottocategoria, filters.color, filters.product_type], ["felpe", "nero", "abbigliamento"]);
  assert.equal(calls[0].timeoutMs, 8000);
});

test("tempo scaduto: al massimo 2 tentativi, poi null (nessun errore all'utente)", async () => {
  const { calls, make } = setup(timeout(), timeout(), ok("{}"));
  assert.equal(await filtersFromAI(make, REQUEST, null), null);
  assert.equal(calls.length, 2);
});

test("429: quota del giorno -> null subito; troppe al minuto con attesa lunga -> null senza aspettare", async () => {
  const day = setup(new Error("429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel-FreeTier"));
  assert.equal(await filtersFromAI(day.make, REQUEST, null), null);
  assert.equal(day.calls.length, 1);
  const minute = setup(new Error("429 RESOURCE_EXHAUSTED Quota exceeded for metric: x. Please retry in 30s."), ok("{}"));
  assert.equal(await filtersFromAI(minute.make, REQUEST, null), null);
  assert.equal(minute.calls.length, 1);
});

test("JSON non valido anche dopo la correzione, o una lista al posto dei filtri: null", async () => {
  assert.equal(await filtersFromAI(setup(ok("non e' json"), ok("nemmeno questo")).make, REQUEST, null), null);
  assert.equal(await filtersFromAI(setup(ok("[]"), ok("[]")).make, REQUEST, null), null);
});

test("chiave mancante o fornitore sbagliato: null, nessuna chiamata", async () => {
  const make = () => { throw new Error("Configurazione obbligatoria mancante: GEMINI_API_KEY."); };
  assert.equal(await filtersFromAI(make, REQUEST, null), null);
});

test("memoria: la stessa domanda non richiama l'IA", async () => {
  const { calls, make } = setup(ok('{"sottocategoria":"felpe"}'));
  const memory = new Map();
  await filtersFromAI(make, REQUEST, memory);
  assert.equal((await filtersFromAI(make, REQUEST, memory)).sottocategoria, "felpe");
  assert.equal(calls.length, 1);
});
