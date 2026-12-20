// Albero dei colori dal database (tabella color_vocabulary): lo stesso comportamento di prima
// con l'albero di riserva, e una sfumatura nuova aggiunta nel database vale subito nel sito.
import assert from "node:assert/strict";
import { test } from "node:test";

import { DEFAULT_COLOR_TREE } from "../src/lib/color-vocabulary.data.ts";
import {
  applyColorTree, canonicalColor, CATALOG_COLORS, COLOR_TONES, colorsInQuery, shadeFamilyWords, shadeInQuery, typoColor,
} from "../src/lib/colors.ts";

// Gli elenchi scritti nel codice del sito fino al 19/12/2026: con l'albero non si perde niente.
const OLD_QUERY_WORDS = {
  black: "nero", white: "bianco", grey: "grigio", gray: "grigio", blue: "blu", red: "rosso", green: "verde",
  yellow: "giallo", pink: "rosa", purple: "viola", orange: "arancione", brown: "marrone", bordeaux: "rosso",
  borgogna: "rosso", navy: "blu", azzurro: "blu", azzurra: "blu", azzurri: "blu", azzurre: "blu", celeste: "blu",
  celesti: "blu", antracite: "grigio", fucsia: "rosa", lilla: "viola",
};
const OLD_SYNONYMS = {
  black: "nero", white: "bianco", grey: "grigio", gray: "grigio", antracite: "grigio", argento: "grigio",
  silver: "grigio", blue: "blu", navy: "blu", azzurro: "blu", celeste: "blu", red: "rosso", bordeaux: "rosso",
  green: "verde", militare: "verde", oliva: "verde", yellow: "giallo", oro: "giallo", gold: "giallo", pink: "rosa",
  fucsia: "rosa", purple: "viola", lilla: "viola", orange: "arancione", brown: "marrone", cuoio: "marrone",
  cammello: "beige", camel: "beige", panna: "beige", crema: "beige", avorio: "beige", sabbia: "beige",
  multicolor: "multicolore", borgogna: "rosso", menta: "verde", petrolio: "blu", perla: "grigio",
};
const OLD_FAMILIES = [
  ["bordeaux", "rosso", "scuro"], ["navy", "blu", "scuro"], ["petrolio", "blu", "scuro"], ["azzurro", "blu", "chiaro"],
  ["indaco", "blu", "scuro"], ["antracite", "grigio", "scuro"], ["perla", "grigio", "chiaro"],
  ["argento", "grigio", "chiaro"], ["militare", "verde", "scuro"], ["oliva", "verde", "medio"],
  ["menta", "verde", "chiaro"], ["lilla", "viola", "chiaro"], ["panna", "beige", "chiaro"], ["sabbia", "beige", "chiaro"],
  ["cammello", "beige", "medio"], ["fucsia", "rosa", "medio"],
];
const OLD_TONES = {
  chiaro: { sure: ["bianco", "beige", "giallo", "rosa"], possible: ["grigio", "verde", "viola", "blu"] },
  scuro: { sure: ["nero", "blu", "marrone"], possible: ["grigio", "verde", "viola", "rosso"] },
  medio: { sure: [], possible: ["grigio", "verde", "blu", "rosso", "marrone", "viola", "rosa", "arancione", "giallo", "beige"] },
};

test("albero di riserva: tutto quello che il sito sapeva prima", () => {
  applyColorTree(DEFAULT_COLOR_TREE);
  assert.deepEqual(CATALOG_COLORS, ["nero", "bianco", "grigio", "blu", "rosso", "verde", "giallo", "rosa", "viola",
    "arancione", "marrone", "beige", "multicolore"]);
  for (const [word, color] of Object.entries(OLD_SYNONYMS)) assert.equal(canonicalColor(word), color, word);
  for (const [word, color] of Object.entries(OLD_QUERY_WORDS)) {
    assert.deepEqual(colorsInQuery(`felpa ${word}`).colors, [color], word);
  }
  // Le parole che da sole possono non essere un colore restano prudenti come prima.
  for (const word of ["militare", "crema", "oliva", "panna", "sabbia", "menta", "cobalto", "taupe"]) {
    assert.equal(shadeInQuery(`giacca ${word}`).ambiguous, true, word);
    assert.deepEqual(colorsInQuery(`giacca ${word}`).colors, [], word);
  }
  for (const [name, color, shade] of OLD_FAMILIES) {
    const request = shadeInQuery(`felpa ${name}`);
    assert.deepEqual([request.name, request.color, request.shade], [name, color, shade], name);
  }
  assert.deepEqual(shadeFamilyWords("bordeaux"), ["bordeaux", "borgogna", "burgundy", "maroon"]);
  for (const tone of ["chiaro", "medio", "scuro"]) {
    for (const kind of ["sure", "possible"]) {
      assert.deepEqual([...COLOR_TONES[tone][kind]].sort(), [...OLD_TONES[tone][kind]].sort(), `${tone} ${kind}`);
    }
  }
  assert.equal(typoColor("multicolre"), null);  // come prima: multicolore non si corregge
  assert.equal(typoColor("marronr"), "marrone");
});

test("sfumatura aggiunta nel database: vale subito, senza toccare il codice", () => {
  applyColorTree([...DEFAULT_COLOR_TREE, {
    key: "salvia", parent: "verde", shade: "chiaro", terms: ["salvia", "sage"], ambiguous_terms: ["sage"],
    tones_sure: [], tones_possible: [],
  }]);
  try {
    assert.equal(canonicalColor("salvia"), "verde");
    assert.deepEqual(colorsInQuery("felpa salvia").colors, ["verde"]);
    const request = shadeInQuery("felpa salvia");
    assert.deepEqual([request.name, request.color, request.shade, request.ambiguous], ["salvia", "verde", "chiaro", false]);
    assert.equal(shadeInQuery("felpa sage").ambiguous, true);
  } finally {
    applyColorTree(DEFAULT_COLOR_TREE);
  }
});

test("albero rotto o vuoto: resta quello in uso", () => {
  applyColorTree([]);
  applyColorTree([{ key: "fantasma", parent: "nessuno", shade: "chiaro", terms: ["fantasma"], ambiguous_terms: [],
    tones_sure: [], tones_possible: [] }]);
  assert.equal(canonicalColor("navy"), "blu");
  assert.equal(CATALOG_COLORS.length, 13);
  applyColorTree([...DEFAULT_COLOR_TREE, { key: "fantasma", parent: "nessuno", shade: "chiaro", terms: ["fantasma"],
    ambiguous_terms: [], tones_sure: [], tones_possible: [] }]);
  assert.equal(canonicalColor("fantasma"), null);  // sfumatura senza un colore base vero: scartata
  applyColorTree(DEFAULT_COLOR_TREE);
});
