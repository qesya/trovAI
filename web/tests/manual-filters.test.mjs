// Pannello dei filtri: pulsante chiuso con i filtri attivi, "Salva i filtri" solo se cambia qualcosa.
import assert from "node:assert/strict";
import { test } from "node:test";

import { activeFilterLabels, filtersChanged } from "../src/lib/manual-filters.ts";

const NONE = { merchant: "Tutti", gender: "Tutti", size: "Tutte", maxPrice: 250, onSale: false };

test("filtri attivi in parole brevi", () => {
  assert.deepEqual(activeFilterLabels(NONE), []);
  assert.deepEqual(activeFilterLabels({ merchant: "Zalando", gender: "Donna", size: "M", maxPrice: 100, onSale: true }),
    ["Zalando", "Donna", "Taglia M", "Fino a €100", "In saldo"]);
});

test("salvare serve solo se la bozza e' diversa dai filtri salvati", () => {
  assert.equal(filtersChanged({ ...NONE }, NONE), false);
  assert.equal(filtersChanged({ ...NONE, size: "S" }, NONE), true);
  assert.equal(filtersChanged({ ...NONE, maxPrice: 240 }, NONE), true);
});
