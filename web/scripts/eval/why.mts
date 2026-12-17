// Perche' una domanda da' questi filtri: cosa ha capito Gemini, quali nomi di categoria ha
// trovato il sito nella domanda e i filtri finali (solo quelli impostati). Non scrive niente.
// Uso (dalla cartella web): npm run perche -- "giubbotto imbottito nero con cappuccio"
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const question = process.argv.slice(2).filter((a) => !a.startsWith("--")).join(" ").trim();
if (!question) {
  console.error('Scrivi la domanda: npm run perche -- "giubbotto imbottito nero con cappuccio"');
  process.exit(1);
}
const here = dirname(fileURLToPath(import.meta.url));
const file = JSON.parse(readFileSync(join(here, "queries.json"), "utf8")) as { schema: string };
const schemaArg = process.argv.find((a) => a.startsWith("--schema="));
process.env.DATABASE_SCHEMA = schemaArg ? schemaArg.split("=")[1] : file.schema;
process.env.GEMINI_CACHE = "off";

const { catalogVocabulary, extractFilters } = await import("../../src/lib/server/gemini.ts");
const { prepareFilters } = await import("../../src/lib/server/search.ts");
const { categoryMatches } = await import("../../src/lib/server/categories.ts");

const set = (filters: object | null) => Object.fromEntries(Object.entries(filters ?? {})
  .filter(([, v]) => v !== null && v !== undefined && v !== "" && v !== false && !(Array.isArray(v) && !v.length)));

console.log(`Schema: ${process.env.DATABASE_SCHEMA}`);
console.log(`Domanda: ${question}\n`);
const vocab = await catalogVocabulary();
console.log(`Nomi di categoria nella tabella: ${vocab.categories ? vocab.categories.terms.length : "nessuna tabella"}`);
const matches = vocab.categories ? categoryMatches(question, vocab.categories, vocab.brands ?? []) : [];
console.log(`Trovati nella domanda: ${matches.map((m) => `${m.term.term} -> ${m.term.sottocategoria ?? m.term.product_type}`).join(", ") || "nessuno"}\n`);
const raw = await extractFilters(question, "");
console.log("Filtri di Gemini:", JSON.stringify(set(raw), null, 2));
const prepared = await prepareFilters(question, raw ?? { search_keywords: question });
console.log("\nFiltri finali:", JSON.stringify(set(prepared.filters), null, 2));
if (prepared.early) console.log("\nRisposta anticipata:", prepared.early.message);
process.exit(0);
