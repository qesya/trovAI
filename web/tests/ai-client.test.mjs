// Client unico per l'IA del sito: configurazione, tentativi, ritmo, controllo delle risposte.
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  AI_DEFAULTS, AIClient, AIError, AIInvalidResponse, AISettings, aiClient, classify, lenientJson, NOT_RETRIED, Pace,
  PROVIDERS, responseProblem, TEMPORARY, zodFromSchema,
} from "../src/lib/server/ai-client.ts";

const ok = (text = "{}", finishReason = "STOP") => ({ text, candidates: [{ finishReason }] });

function fakeProvider(answers) {
  const calls = [];
  const next = async (request) => {
    calls.push(request);
    const answer = answers.shift();
    if (answer instanceof Error) throw answer;
    return answer;
  };
  return { calls, generate: next, embed: next };
}

function makeClient(answers, env = {}, point = "domande_simili") {
  const provider = fakeProvider(answers);
  const sleeps = [];
  const logs = [];
  const client = new AIClient(point, provider, new AISettings(env), {
    sleep: async (ms) => { sleeps.push(ms); }, random: () => 1, log: (r) => logs.push(r), pace: new Pace(0, 0),
  });
  return { client, provider, sleeps, logs };
}

const SCHEMA = {
  type: "OBJECT", required: ["domande"], properties: {
    domande: { type: "ARRAY", items: { type: "OBJECT", required: ["domanda"], properties: {
      domanda: { type: "STRING" }, logica: { type: "STRING", enum: ["AND", "OR"], nullable: true },
      quanti: { type: "INTEGER", minimum: 0, maximum: 10 } } } },
  },
};
const JSON_CONFIG = { responseMimeType: "application/json", responseSchema: SCHEMA };

test("modello e tempi dalla configurazione, GEMINI_MODEL ancora valido", () => {
  const settings = new AISettings({ GEMINI_MODEL: "vecchio", IA_MODELLO_DOMANDE_SIMILI: "simili", IA_TIMEOUT_FILTRI_S: "6" });
  assert.equal(settings.modelFor("filtri"), "vecchio");
  assert.equal(settings.modelFor("domande_simili"), "simili");
  assert.equal(new AISettings({ GEMINI_MODEL: "vecchio", IA_MODELLO: "nuovo" }).modelFor("filtri"), "nuovo");
  assert.equal(new AISettings({}).modelFor("filtri"), AI_DEFAULTS.IA_MODELLO);
  assert.equal(new AISettings({ IA_MODELLO_VETTORI: "emb" }).modelFor("vettori"), "emb");
  assert.deepEqual([settings.timeoutFor("filtri"), settings.timeoutFor("domande_simili"), settings.timeoutFor("vettori")], [6, 10, 5]);
});

test("filtri della domanda: tempo e tentativi brevi, ma il .env vince (anche quello generale)", () => {
  const plain = new AISettings({});
  assert.deepEqual([plain.timeoutFor("filtri"), plain.attemptsFor("filtri")], [8, 2]);
  assert.deepEqual([plain.timeoutFor("domande_simili"), plain.attemptsFor("domande_simili")], [10, 3]);
  // La valutazione mette IA_TENTATIVI=4 per aspettare i 429: vale anche per i filtri.
  assert.deepEqual([new AISettings({ IA_TENTATIVI: "4", IA_TIMEOUT_S: "20" }).attemptsFor("filtri"),
    new AISettings({ IA_TENTATIVI: "4", IA_TIMEOUT_S: "20" }).timeoutFor("filtri")], [4, 20]);
  assert.equal(new AISettings({ IA_TENTATIVI: "4", IA_TENTATIVI_FILTRI: "1" }).attemptsFor("filtri"), 1);
});

test("fornitore sconosciuto: errore che dice quali ci sono; il fornitore si cambia da configurazione", async () => {
  assert.throws(() => aiClient("filtri", "k", { settings: new AISettings({ IA_FORNITORE: "altro" }) }), /IA_FORNITORE=altro/);
  const made = [];
  PROVIDERS.finto = (key) => { made.push(key); return fakeProvider([ok('{"a":1}')]); };
  try {
    const client = aiClient("filtri", "chiave", { settings: new AISettings({ IA_FORNITORE: "finto" }), pace: new Pace(0, 0) });
    assert.equal((await client.generateContent({ contents: "x" })).text, '{"a":1}');
    assert.deepEqual(made, ["chiave"]);
  } finally {
    delete PROVIDERS.finto;
  }
});

test("classificazione degli errori", () => {
  const cases = [
    ["429 RESOURCE_EXHAUSTED Quota exceeded for metric: x, limit: 15. Please retry in 2s.", "429 troppe richieste al minuto", TEMPORARY],
    ["429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel-FreeTier", "429 quota del giorno finita o non inclusa nel piano", NOT_RETRIED],
    ["429 RESOURCE_EXHAUSTED You exceeded your current quota", "429 senza attesa indicata", TEMPORARY],
    ["got status: 503 UNAVAILABLE. high demand", "503 servizio sovraccarico", TEMPORARY],
    ["500 INTERNAL", "5xx errore del fornitore", TEMPORARY],
    ["TypeError: fetch failed", "rete", TEMPORARY],
    ["400 INVALID_ARGUMENT", "400 richiesta non valida", NOT_RETRIED],
    ["400 API_KEY_INVALID API key not valid", "401/403 chiave o permesso", NOT_RETRIED],
    ["404 NOT_FOUND", "404 modello non trovato", NOT_RETRIED],
  ];
  for (const [message, kind, nature] of cases) assert.deepEqual(classify(new Error(message)), [kind, nature], message);
  const timeout = new Error("The operation was aborted due to timeout");
  timeout.name = "TimeoutError";
  assert.deepEqual(classify(timeout), ["timeout", TEMPORARY]);
});

test("errori temporanei: nuovi tentativi con attese brevi e crescenti, poi la risposta", async () => {
  const busy = new Error("503 UNAVAILABLE");
  const { client, sleeps, logs } = makeClient([busy, busy, ok('{"domande":[]}')]);
  assert.equal((await client.generateContent({ contents: "x" })).text, '{"domande":[]}');
  assert.deepEqual(sleeps, [1000, 2000]);
  assert.deepEqual(logs.map((r) => [r.tipo, r.tentativo, r.ritentato]), [["503 servizio sovraccarico", 1, true], ["503 servizio sovraccarico", 2, true]]);
});

test("tentativi finiti o errore da non ritentare: AIError, nessuna attesa inutile", async () => {
  const busy = makeClient([new Error("503"), new Error("503"), new Error("503")]);
  await assert.rejects(busy.client.generateContent({ contents: "x" }), (e) => e instanceof AIError && e.attempts === 3);
  assert.equal(busy.sleeps.length, 2);
  const bad = makeClient([new Error("400 INVALID_ARGUMENT")]);
  await assert.rejects(bad.client.generateContent({ contents: "x" }), (e) => e.kind === "400 richiesta non valida" && e.attempts === 1);
  assert.deepEqual(bad.sleeps, []);
});

test("il fornitore chiede di aspettare piu' del massimo: non si aspetta (si passa alle parole chiave)", async () => {
  const { client, sleeps } = makeClient([new Error("429 RESOURCE_EXHAUSTED Quota exceeded for metric x. Please retry in 30s.")]);
  await assert.rejects(client.generateContent({ contents: "x" }), /retry in 30s/);
  assert.deepEqual(sleeps, []);
  const short = makeClient([new Error("429 Quota exceeded for metric x. retry in 2s"), ok()]);
  await short.client.generateContent({ contents: "x" });
  assert.deepEqual(short.sleeps, [2500]);
});

test("schema non rispettato: una correzione, poi va; la richiesta ha tempo massimo e limite di token", async () => {
  const { client, provider, logs } = makeClient([ok('{"domande":[{"logica":"AND"}]}'), ok('{"domande":[{"domanda":"felpe nere"}]}')],
    { IA_MAX_TOKEN_USCITA: "500" });
  const response = await client.generateContent({ contents: "domanda", config: JSON_CONFIG });
  assert.equal(response.text, '{"domande":[{"domanda":"felpe nere"}]}');
  assert.match(provider.calls[1].contents, /^domanda\n\nATTENZIONE: la tua risposta precedente non era valida \(JSON fuori schema: domande\.0\.domanda/);
  assert.equal(provider.calls[0].config.maxOutputTokens, 500);
  assert.equal(provider.calls[0].timeoutMs, 10_000);
  assert.equal(logs[0].tipo, "JSON fuori schema");
  assert.equal(logs[0].risposta_grezza, '{"domande":[{"logica":"AND"}]}');
});

test("schema non rispettato due volte, risposta troncata o bloccata: AIInvalidResponse", async () => {
  const twice = makeClient([ok('{"domande":[{"domanda":"x","quanti":99}]}'), ok("non json")]);
  await assert.rejects(twice.client.generateContent({ contents: "d", config: JSON_CONFIG }),
    (e) => e instanceof AIInvalidResponse && e.kind === "JSON non valido");
  const cut = makeClient([ok('{"domande":[', "MAX_TOKENS")]);
  await assert.rejects(cut.client.generateContent({ contents: "d", config: JSON_CONFIG }), /troncata/);
  assert.equal(cut.provider.calls.length, 1);
  assert.equal(responseProblem({ promptFeedback: { blockReason: "SAFETY" } }), "risposta bloccata (SAFETY)");
  assert.equal(responseProblem({ candidates: [] }), "nessuna risposta (nessun candidato)");
});

test("JSON con errori innocui accettato; zod dallo schema di Gemini", () => {
  assert.deepEqual(lenientJson('Ecco: {"a": [1, 2,],}'), { a: [1, 2] });
  assert.throws(() => lenientJson("niente"), /JSON non valido/);
  const schema = zodFromSchema(SCHEMA);
  assert.equal(schema.safeParse({ domande: [{ domanda: "x", logica: null, extra: 1 }] }).success, true);
  assert.equal(schema.safeParse({ domande: [{ domanda: "x", logica: "XOR" }] }).success, false);
  assert.equal(schema.safeParse({ domande: [{ quanti: 1 }] }).success, false);
});

test("vettori: modello e tempo massimo dei vettori", async () => {
  const { client, provider } = makeClient([{ embeddings: [{ values: [1] }] }], { IA_MODELLO_VETTORI: "emb-x" }, "vettori");
  await client.embedContent({ contents: "testo" });
  assert.equal(provider.calls[0].model, "emb-x");
  assert.equal(provider.calls[0].timeoutMs, 5000);
});

test("ritmo: chiamate distanziate, al massimo N insieme, mai un'attesa oltre il massimo", async () => {
  let now = 0;
  const sleeps = [];
  const pace = new Pace(30, 0, () => now, async (ms) => { sleeps.push(ms); });
  (await pace.acquire(10_000))();
  (await pace.acquire(10_000))();
  assert.deepEqual(sleeps, [2000]);
  await assert.rejects(pace.acquire(1000), /limite locale/);

  const two = new Pace(0, 1);
  const releaseFirst = await two.acquire(0);
  let second = false;
  const waiting = two.acquire(0).then((release) => { second = true; release(); });
  await new Promise((r) => setTimeout(r, 5));
  assert.equal(second, false);
  releaseFirst();
  await waiting;
  assert.equal(second, true);
});
