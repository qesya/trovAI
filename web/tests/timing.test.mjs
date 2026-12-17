// Tempi delle fasi di una ricerca (solo per le prove, DEBUG_SIMILAR).
import assert from "node:assert/strict";
import { test } from "node:test";

import { createTimer } from "../src/lib/server/timing.ts";

test("ogni fase dall'ultima, con i dettagli e il totale", () => {
  let t = 0;
  const timer = createTimer(() => t);
  t = 4100; timer.mark("Gemini filtri");
  t = 4900; timer.mark("ricerca");
  timer.detail("domande simili", "Gemini", 6500);
  timer.detail("domande simili", "conteggi", 2000);
  timer.detail("domande simili", "conteggi", 1300);
  t = 14800; timer.mark("domande simili");
  assert.equal(timer.summary(),
    "Tempi: Gemini filtri 4,1s · ricerca 0,8s · domande simili 9,9s (Gemini 6,5s, conteggi 3,3s) · totale 14,8s");
});
