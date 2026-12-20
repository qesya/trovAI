// GENERATO da pipeline/trovai_pipeline/color_vocabulary.py (--esporta): non modificare a mano.
// Albero dei colori di riserva, usato dal sito se la tabella color_vocabulary non si legge.
import type { ColorTreeRow } from "./colors.ts";

export const DEFAULT_COLOR_TREE: ColorTreeRow[] = [
  {
    "key": "nero",
    "parent": null,
    "shade": null,
    "terms": [
      "nero",
      "nera",
      "neri",
      "nere",
      "black",
      "blacked out",
      "all black",
      "triple black",
      "total black"
    ],
    "ambiguous_terms": [],
    "tones_sure": [
      "scuro"
    ],
    "tones_possible": [],
    "position": 0
  },
  {
    "key": "bianco",
    "parent": null,
    "shade": null,
    "terms": [
      "bianco",
      "bianca",
      "bianchi",
      "bianche",
      "white",
      "all white",
      "triple white",
      "total white"
    ],
    "ambiguous_terms": [],
    "tones_sure": [
      "chiaro"
    ],
    "tones_possible": [],
    "position": 1
  },
  {
    "key": "grigio",
    "parent": null,
    "shade": null,
    "terms": [
      "grigio",
      "grigia",
      "grigi",
      "grigie",
      "grey",
      "gray",
      "greige"
    ],
    "ambiguous_terms": [
      "greige"
    ],
    "tones_sure": [],
    "tones_possible": [
      "chiaro",
      "medio",
      "scuro"
    ],
    "position": 2
  },
  {
    "key": "blu",
    "parent": null,
    "shade": null,
    "terms": [
      "blu",
      "blue"
    ],
    "ambiguous_terms": [],
    "tones_sure": [
      "scuro"
    ],
    "tones_possible": [
      "chiaro",
      "medio"
    ],
    "position": 3
  },
  {
    "key": "rosso",
    "parent": null,
    "shade": null,
    "terms": [
      "rosso",
      "rossa",
      "rossi",
      "rosse",
      "red"
    ],
    "ambiguous_terms": [],
    "tones_sure": [],
    "tones_possible": [
      "medio",
      "scuro"
    ],
    "position": 4
  },
  {
    "key": "verde",
    "parent": null,
    "shade": null,
    "terms": [
      "verde",
      "verdi",
      "green"
    ],
    "ambiguous_terms": [],
    "tones_sure": [],
    "tones_possible": [
      "chiaro",
      "medio",
      "scuro"
    ],
    "position": 5
  },
  {
    "key": "giallo",
    "parent": null,
    "shade": null,
    "terms": [
      "giallo",
      "gialla",
      "gialli",
      "gialle",
      "yellow",
      "oro",
      "dorato",
      "dorata",
      "gold"
    ],
    "ambiguous_terms": [
      "oro",
      "dorato",
      "dorata",
      "gold"
    ],
    "tones_sure": [
      "chiaro"
    ],
    "tones_possible": [
      "medio"
    ],
    "position": 6
  },
  {
    "key": "rosa",
    "parent": null,
    "shade": null,
    "terms": [
      "rosa",
      "pink"
    ],
    "ambiguous_terms": [],
    "tones_sure": [
      "chiaro"
    ],
    "tones_possible": [
      "medio"
    ],
    "position": 7
  },
  {
    "key": "viola",
    "parent": null,
    "shade": null,
    "terms": [
      "viola",
      "purple"
    ],
    "ambiguous_terms": [],
    "tones_sure": [],
    "tones_possible": [
      "chiaro",
      "medio",
      "scuro"
    ],
    "position": 8
  },
  {
    "key": "arancione",
    "parent": null,
    "shade": null,
    "terms": [
      "arancione",
      "orange"
    ],
    "ambiguous_terms": [],
    "tones_sure": [],
    "tones_possible": [
      "medio"
    ],
    "position": 9
  },
  {
    "key": "marrone",
    "parent": null,
    "shade": null,
    "terms": [
      "marrone",
      "brown",
      "havana",
      "tortoise",
      "tartaruga",
      "tartarugato",
      "tartarugata",
      "cuoio"
    ],
    "ambiguous_terms": [
      "havana",
      "tortoise",
      "tartaruga",
      "tartarugato",
      "tartarugata",
      "cuoio"
    ],
    "tones_sure": [
      "scuro"
    ],
    "tones_possible": [
      "medio"
    ],
    "position": 10
  },
  {
    "key": "beige",
    "parent": null,
    "shade": null,
    "terms": [
      "beige"
    ],
    "ambiguous_terms": [],
    "tones_sure": [
      "chiaro"
    ],
    "tones_possible": [
      "medio"
    ],
    "position": 11
  },
  {
    "key": "multicolore",
    "parent": null,
    "shade": null,
    "terms": [
      "multicolore",
      "multicolor",
      "multi colour"
    ],
    "ambiguous_terms": [
      "multicolor"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 12
  },
  {
    "key": "bordeaux",
    "parent": "rosso",
    "shade": "scuro",
    "terms": [
      "bordeaux",
      "borgogna",
      "burgundy",
      "maroon"
    ],
    "ambiguous_terms": [
      "burgundy",
      "maroon"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 13
  },
  {
    "key": "navy",
    "parent": "blu",
    "shade": "scuro",
    "terms": [
      "navy",
      "blu navy",
      "blu notte"
    ],
    "ambiguous_terms": [],
    "tones_sure": [],
    "tones_possible": [],
    "position": 14
  },
  {
    "key": "petrolio",
    "parent": "blu",
    "shade": "scuro",
    "terms": [
      "petrolio"
    ],
    "ambiguous_terms": [
      "petrolio"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 15
  },
  {
    "key": "azzurro",
    "parent": "blu",
    "shade": "chiaro",
    "terms": [
      "azzurro",
      "azzurra",
      "azzurri",
      "azzurre",
      "celeste",
      "celesti",
      "light blue",
      "sky blue"
    ],
    "ambiguous_terms": [],
    "tones_sure": [],
    "tones_possible": [],
    "position": 16
  },
  {
    "key": "indaco",
    "parent": "blu",
    "shade": "scuro",
    "terms": [
      "indaco",
      "indigo"
    ],
    "ambiguous_terms": [
      "indaco",
      "indigo"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 17
  },
  {
    "key": "cobalto",
    "parent": "blu",
    "shade": "medio",
    "terms": [
      "cobalto"
    ],
    "ambiguous_terms": [
      "cobalto"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 18
  },
  {
    "key": "antracite",
    "parent": "grigio",
    "shade": "scuro",
    "terms": [
      "antracite",
      "anthracite",
      "charcoal"
    ],
    "ambiguous_terms": [
      "anthracite",
      "charcoal"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 19
  },
  {
    "key": "perla",
    "parent": "grigio",
    "shade": "chiaro",
    "terms": [
      "perla"
    ],
    "ambiguous_terms": [
      "perla"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 20
  },
  {
    "key": "argento",
    "parent": "grigio",
    "shade": "chiaro",
    "terms": [
      "argento",
      "argentato",
      "argentata",
      "silver"
    ],
    "ambiguous_terms": [
      "argento",
      "argentato",
      "argentata",
      "silver"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 21
  },
  {
    "key": "militare",
    "parent": "verde",
    "shade": "scuro",
    "terms": [
      "militare",
      "army"
    ],
    "ambiguous_terms": [
      "militare",
      "army"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 22
  },
  {
    "key": "oliva",
    "parent": "verde",
    "shade": "medio",
    "terms": [
      "oliva",
      "olive"
    ],
    "ambiguous_terms": [
      "oliva",
      "olive"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 23
  },
  {
    "key": "menta",
    "parent": "verde",
    "shade": "chiaro",
    "terms": [
      "menta"
    ],
    "ambiguous_terms": [
      "menta"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 24
  },
  {
    "key": "lilla",
    "parent": "viola",
    "shade": "chiaro",
    "terms": [
      "lilla",
      "lilac",
      "lavanda",
      "lavender"
    ],
    "ambiguous_terms": [
      "lilac",
      "lavanda",
      "lavender"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 25
  },
  {
    "key": "panna",
    "parent": "beige",
    "shade": "chiaro",
    "terms": [
      "panna",
      "crema",
      "avorio",
      "ecru",
      "cream",
      "ivory"
    ],
    "ambiguous_terms": [
      "panna",
      "crema",
      "avorio",
      "ecru",
      "cream",
      "ivory"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 26
  },
  {
    "key": "sabbia",
    "parent": "beige",
    "shade": "chiaro",
    "terms": [
      "sabbia",
      "sand"
    ],
    "ambiguous_terms": [
      "sabbia",
      "sand"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 27
  },
  {
    "key": "cammello",
    "parent": "beige",
    "shade": "medio",
    "terms": [
      "cammello",
      "camel"
    ],
    "ambiguous_terms": [
      "cammello",
      "camel"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 28
  },
  {
    "key": "taupe",
    "parent": "beige",
    "shade": "medio",
    "terms": [
      "taupe"
    ],
    "ambiguous_terms": [
      "taupe"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 29
  },
  {
    "key": "fucsia",
    "parent": "rosa",
    "shade": "medio",
    "terms": [
      "fucsia",
      "fuchsia"
    ],
    "ambiguous_terms": [
      "fuchsia"
    ],
    "tones_sure": [],
    "tones_possible": [],
    "position": 30
  }
];
