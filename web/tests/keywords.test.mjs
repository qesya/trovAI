import assert from "node:assert/strict";
import { test } from "node:test";

import { searchWords } from "../src/lib/keywords.ts";

test("le parole vuote non diventano filtri", () => {
  assert.deepEqual(searchWords("felpa con cappuccio"), ["felpa", "cappuccio"]);
  assert.deepEqual(searchWords("cerco delle ciabatte per la casa"), ["ciabatte", "casa"]);
  assert.deepEqual(searchWords("zaino con gli squali"), ["zaino", "squali"]);
});

test("quello che l'utente esclude non conta come parola da cercare", () => {
  assert.deepEqual(searchWords("vorrei una felpa senza cappuccio"), ["felpa"]);
  assert.deepEqual(searchWords("ciabatte non marroni"), ["ciabatte"]);
});

test("accenti, maiuscole e doppioni", () => {
  assert.deepEqual(searchWords("Più Felpa, felpa"), ["felpa"]);
  assert.deepEqual(searchWords(null), []);
});
