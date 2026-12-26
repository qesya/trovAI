import assert from "node:assert/strict";
import test from "node:test";

import { AISettings } from "../src/lib/server/ai-client.ts";
import { buildSimilarityQuery } from "../src/lib/server/catalog-query.ts";
import { embedLocal, padVector, STORED_DIMENSIONS } from "../src/lib/server/local-vectors.ts";

const reply = (body, status = 200) => async () => new Response(JSON.stringify(body), { status });
const options = (fetchFn) => ({ url: "http://127.0.0.1:8765/", model: "clipstral", dimensions: 4, timeoutMs: 1000, fetchFn });

test("vettori locali: zeri in fondo fino alle colonne, coseno invariato", () => {
  const padded = padVector([1, 2, 3]);
  assert.equal(padded.length, STORED_DIMENSIONS);
  assert.deepEqual(padded.slice(0, 4), [1, 2, 3, 0]);
  const cos = (a, b) => a.reduce((s, x, i) => s + x * b[i], 0) / Math.hypot(...a) / Math.hypot(...b);
  assert.equal(cos(padVector([1, 2, 3]), padVector([3, 2, 1])), cos([1, 2, 3], [3, 2, 1]));
  assert.throws(() => padVector(new Array(STORED_DIMENSIONS + 1).fill(0)));
});

test("vettori locali: chiede al server il vettore del testo con il modello giusto", async () => {
  let sent;
  const fetchFn = async (url, init) => {
    sent = { url, body: JSON.parse(init.body) };
    return new Response(JSON.stringify({ vettore: [0.1, 0.2, 0.3, 0.4], modello: "clipstral", dimensioni: 4 }));
  };
  const vector = await embedLocal("felpa rossa", options(fetchFn));
  assert.equal(sent.url, "http://127.0.0.1:8765/vettore");
  assert.deepEqual(sent.body, { testo: "felpa rossa", modello: "clipstral" });
  assert.equal(vector.length, STORED_DIMENSIONS);
  assert.deepEqual(vector.slice(0, 5), [0.1, 0.2, 0.3, 0.4, 0]);
});

test("vettori locali: un altro modello, dimensioni sbagliate o un errore del server non passano", async () => {
  await assert.rejects(embedLocal("x", options(reply({ vettore: [1, 2, 3, 4], modello: "siglip2" }))), /usa siglip2/);
  await assert.rejects(embedLocal("x", options(reply({ vettore: [1, 2, 3], modello: "clipstral" }))), /attesi 4/);
  await assert.rejects(embedLocal("x", options(reply({ errore: "no" }, 500))), /risposta 500/);
});

test("impostazioni dei vettori: fornitore, dimensioni e indirizzo dal .env", () => {
  const base = new AISettings({});
  assert.deepEqual([base.embeddingProvider, base.embeddingDimensions, base.embeddingUrl],
    ["gemini", 1536, "http://127.0.0.1:8765"]);
  const local = new AISettings({ IA_FORNITORE_VETTORI: "Locale", IA_DIMENSIONI_VETTORI: "1024",
    IA_URL_VETTORI: "http://10.0.0.2:9000", IA_MODELLO_VETTORI: "mistral-multimodal-embed-1b" });
  assert.deepEqual([local.embeddingProvider, local.embeddingDimensions, local.embeddingUrl, local.embeddingModel],
    ["locale", 1024, "http://10.0.0.2:9000", "mistral-multimodal-embed-1b"]);
  assert.equal(new AISettings({ IA_DIMENSIONI_VETTORI: "abc" }).embeddingDimensions, 1536);
});

test("solo foto: la domanda non si confronta con i testi, i ritagli delle grafiche restano", () => {
  assert.equal(new AISettings({}).embeddingPhotosOnly, false);
  assert.equal(new AISettings({ IA_VETTORI_CONFRONTO: "Foto" }).embeddingPhotosOnly, true);
  const vector = new Array(STORED_DIMENSIONS).fill(0);
  const { sql, params } = buildSimilarityQuery([1], vector, true, true, true);
  assert.doesNotMatch(sql, /text_embedding|print\.embedding/);
  assert.match(sql, /NULL::float AS text_similarity/);
  assert.match(sql, /NULL::float AS print_similarity/);
  assert.match(sql, /print\.image_embedding <=>/);
  assert.equal(sql.split("?").length - 1, params.length);
  assert.match(buildSimilarityQuery([1], vector, true, true).sql, /text_embedding <=>/);
});
