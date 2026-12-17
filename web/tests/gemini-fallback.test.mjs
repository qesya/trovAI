// Chiave di riserva di Gemini: si usa solo per limite (429) e Gemini occupato (500/503).
import assert from "node:assert/strict";
import { test } from "node:test";

import { clientsFor, usesFallback, withFallback } from "../src/lib/server/gemini-fallback.ts";

const fakeClients = (failures, options = { fallbackKey: "riserva" }) => {
  const log = [];
  const clients = clientsFor("principale", options.fallbackKey, (key) => ({ key }));
  const call = async (client) => {
    log.push(client.key);
    if (failures[client.key]) throw new Error(failures[client.key]);
    return `risposta ${client.key}`;
  };
  return { clients, call, log };
};

test("limite o Gemini occupato: si riprova subito con la chiave di riserva", async () => {
  for (const error of ["got status: 429 Too Many Requests", "503 UNAVAILABLE: model overloaded",
    "RESOURCE_EXHAUSTED quota PerDay", "500 INTERNAL"]) {
    const { clients, call, log } = fakeClients({ principale: error });
    assert.equal(await withFallback(clients, call), "risposta riserva", error);
    assert.deepEqual(log, ["principale", "riserva"]);
  }
});

test("altri errori, chiave principale che funziona, nessuna riserva: niente cambio", async () => {
  const bad = fakeClients({ principale: "400 INVALID_ARGUMENT" });
  await assert.rejects(withFallback(bad.clients, bad.call), /400/);
  assert.deepEqual(bad.log, ["principale"]);
  const ok = fakeClients({});
  assert.equal(await withFallback(ok.clients, ok.call), "risposta principale");
  for (const missing of [undefined, "", "  ", "principale"]) {
    const none = fakeClients({ principale: "503" }, { fallbackKey: missing });
    assert.equal(none.clients.fallback, null);
    await assert.rejects(withFallback(none.clients, none.call), /503/);
  }
  // Anche la riserva occupata: l'errore torna a chi chiama (che fa i suoi tentativi).
  const both = fakeClients({ principale: "503", riserva: "503 again" });
  await assert.rejects(withFallback(both.clients, both.call), /503 again/);
  assert.equal(usesFallback(new Error("timeout di rete")), false);
});

test("chiave di riserva non valida: si ignora e resta l'errore della principale", async () => {
  const { clients, call, log } = fakeClients({ principale: "503 UNAVAILABLE", riserva: "400 API key not valid" });
  await assert.rejects(withFallback(clients, call), /503 UNAVAILABLE/);
  assert.equal(clients.fallback, null);
  await assert.rejects(withFallback(clients, call), /503/);
  assert.deepEqual(log, ["principale", "riserva", "principale"]);
});
