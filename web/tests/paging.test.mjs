// Risultati di 18 in 18, fino a 198 per ricerca.
import assert from "node:assert/strict";
import { test } from "node:test";

import { allLabel, moreLabel, nextVisible, PAGE_SIZE, RESULT_LIMIT } from "../src/lib/paging.ts";

test("18 per volta (sei righe da tre), al massimo 198 = 11 pagine", () => {
  assert.equal(PAGE_SIZE, 18);
  assert.equal(RESULT_LIMIT, 198);
  assert.equal(RESULT_LIMIT % PAGE_SIZE, 0);
});

test("pulsanti: altri 18, quelli che restano, tutti", () => {
  // 54 prodotti: si vedono 18, poi 36, poi 54.
  assert.equal(moreLabel(18, 54), "Mostra altri 18 prodotti");
  assert.equal(allLabel(18, 54), "Mostra tutti (54)");
  assert.equal(nextVisible(18, 54), 36);
  // All'ultimo gruppo il pulsante "tutti" non serve: farebbe la stessa cosa.
  assert.equal(moreLabel(36, 54), "Mostra altri 18 prodotti");
  assert.equal(allLabel(36, 54), null);
  assert.equal(nextVisible(36, 54), 54);
  assert.equal(moreLabel(54, 54), null);
  // Ne restano meno di 18.
  assert.equal(moreLabel(18, 25), "Mostra altri 7 prodotti");
  assert.equal(moreLabel(18, 19), "Mostra un altro prodotto");
  assert.equal(nextVisible(18, 25), 25);
  // 18 o meno: nessun pulsante.
  assert.equal(moreLabel(12, 12), null);
  assert.equal(allLabel(12, 12), null);
});
