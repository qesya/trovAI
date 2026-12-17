// Filtri manuali del pannello (valgono sempre): contrasti con la domanda e prezzo.
import assert from "node:assert/strict";
import { test } from "node:test";

import { manualActive, manualConflicts, withManualFilters } from "../src/lib/server/relax.ts";

const MANUAL = { merchant: "Tutti", gender: "Tutti", size: "Tutte", maxPrice: 250, onSale: false };

test("filtri manuali: contrasti con la domanda e filtri attivi", () => {
  assert.deepEqual(manualConflicts({ gender: "uomo", size: "M", max_price: 300 },
    { ...MANUAL, gender: "donna", size: "S", maxPrice: 100 }), [
    'nella domanda hai chiesto "uomo", ma nei filtri il genere e\' "donna"',
    "nella domanda hai chiesto la taglia M, ma nei filtri e' la S",
    "nella domanda hai chiesto un prezzo fino a 300 €, ma nei filtri il prezzo massimo e' 100 €",
  ]);
  // Uguali, piu' stretti o non indicati nella domanda: nessun contrasto.
  assert.deepEqual(manualConflicts({ gender: "Donna", max_price: 80 }, { ...MANUAL, gender: "donna", maxPrice: 100 }), []);
  assert.deepEqual(manualConflicts({}, { ...MANUAL, gender: "donna", size: "S", onSale: true }), []);
  assert.deepEqual(manualConflicts({ gender: "uomo" }, undefined), []);
  assert.equal(manualActive(MANUAL), false);
  assert.equal(manualActive({ ...MANUAL, onSale: true }), true);
});

test("prezzo: la domanda puo' solo restringere l'intervallo del pannello, mai allargarlo", () => {
  const panel = { ...MANUAL, maxPrice: 100 };
  const price = (asked) => {
    const f = withManualFilters(asked, panel);
    return [f.min_price ?? null, f.max_price ?? null, manualConflicts(asked, panel)];
  };
  // "Sotto 80 €" con il pannello a 100 €: piu' preciso, vale la domanda, nessun avviso.
  assert.deepEqual(price({ max_price: 80 }), [null, 80, []]);
  assert.deepEqual(price({ min_price: 30, max_price: 80 }), [30, 80, []]);
  // "Sotto 150 €": vale il pannello, con avviso.
  assert.deepEqual(price({ max_price: 150 }), [null, 100,
    ["nella domanda hai chiesto un prezzo fino a 150 €, ma nei filtri il prezzo massimo e' 100 €"]]);
  // "Tra 130 e 170 €": tutto fuori dal pannello, vale il pannello (fino a 100 €), con avviso.
  assert.deepEqual(price({ min_price: 130, max_price: 170 }), [null, 100,
    ["nella domanda hai chiesto un prezzo tra 130 e 170 €, ma nei filtri il prezzo massimo e' 100 €"]]);
  // "Tra 50 e 120 €": in parte dentro, si tiene la parte dentro (50-100 €), con avviso.
  assert.deepEqual(price({ min_price: 50, max_price: 120 }).slice(0, 2), [50, 100]);
  // Pannello senza limite: vale la domanda.
  assert.deepEqual(withManualFilters({ max_price: 150 }, MANUAL).max_price, 150);
  // Negozio, genere e taglia: vale il pannello.
  assert.deepEqual(withManualFilters({ gender: "uomo", size: "M" }, { ...MANUAL, gender: "donna", size: "S" }),
    { gender: "donna", size: "S" });
});
