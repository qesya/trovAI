// Conteggi con poche query alla volta: stesso risultato di Promise.all, mai piu' di ``limit`` insieme.
import assert from "node:assert/strict";
import { test } from "node:test";

import { mapLimited } from "../src/lib/server/limited.ts";

test("al massimo limit chiamate insieme, risultati nello stesso ordine", async () => {
  let running = 0;
  let peak = 0;
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const out = await mapLimited([30, 5, 20, 1, 10, 2], 2, async (ms, i) => {
    running += 1;
    peak = Math.max(peak, running);
    await wait(ms);
    running -= 1;
    return i * 10;
  });
  assert.deepEqual(out, [0, 10, 20, 30, 40, 50]);
  assert.equal(peak, 2);
  assert.deepEqual(await mapLimited([], 3, async () => 1), []);
});

test("un errore arriva a chi chiama, come con Promise.all", async () => {
  await assert.rejects(mapLimited([1, 2, 3], 2, async (n) => {
    if (n === 2) throw new Error("timeout exceeded when trying to connect");
    return n;
  }), /timeout exceeded/);
});
