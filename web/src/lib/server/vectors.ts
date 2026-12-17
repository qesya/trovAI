import "server-only";
import { GoogleGenAI } from "@google/genai";
import { clientsFor, type GeminiClients, withFallback } from "./gemini-fallback.ts";
import { getSetting } from "./config";
import { buildSimilarityQuery, EMBEDDING_DIMENSIONS, EMBEDDING_MODEL } from "./catalog-query.ts";
import { query } from "./db";

// Ricerca per significato (fase 2). Il vettore della domanda si confronta SOLO con i
// prodotti che hanno gia' passato i filtri SQL, e SOLO con vettori dello stesso modello
// e delle stesse dimensioni (quelli calcolati dalla pipeline per le foto).

export { EMBEDDING_DIMENSIONS, EMBEDDING_MODEL } from "./catalog-query.ts";

let clients: GeminiClients<GoogleGenAI> | null = null;

function embeddingKey(): string | undefined {
  return getSetting("GEMINI_EMBEDDING_API_KEY") ?? getSetting("GEMINI_API_KEY");
}

/** Vettori attivi? "VECTOR_SEARCH=off" li spegne (la ricerca resta quella dei filtri). */
export function vectorSearchEnabled(): boolean {
  return (getSetting("VECTOR_SEARCH") ?? "auto").toLowerCase() !== "off" && Boolean(embeddingKey());
}

/** Vettore della frase che descrive il prodotto cercato (stesso spazio delle foto). */
export async function embedQuery(text: string): Promise<number[]> {
  const key = embeddingKey();
  if (!key) throw new Error("Chiave Gemini per i vettori non configurata.");
  // Chiave di riserva: stesso modello e stesse dimensioni (li decide il codice), quindi i
  // vettori restano confrontabili con quelli delle foto.
  if (!clients) clients = clientsFor(key, getSetting("GEMINI_FALLBACK_API_KEY"), (apiKey) => new GoogleGenAI({ apiKey }));
  const result = await withFallback(clients, (client) => client.models.embedContent({
    model: EMBEDDING_MODEL,
    contents: text,
    config: { outputDimensionality: EMBEDDING_DIMENSIONS },
  }));
  const values = result.embeddings?.[0]?.values ?? [];
  if (values.length !== EMBEDDING_DIMENSIONS) {
    throw new Error(`Vettore di ${values.length} numeri, attesi ${EMBEDDING_DIMENSIONS}.`);
  }
  return values;
}

/**
 * Somiglianza (coseno, da -1 a 1) tra la domanda e i prodotti indicati, con la foto e
 * con il testo del prodotto. Un prodotto senza un vettore (o con un vettore di un altro
 * modello o di altre dimensioni) manca da quella mappa: resta tra i risultati, in
 * posizione neutra.
 */
export async function semanticSimilarity(
  ids: number[], vector: number[], prints = false, printImages = false,
): Promise<{ image: Map<number, number>; text: Map<number, number>; print: Map<number, number>; printImage: Map<number, number> }> {
  const image = new Map<number, number>();
  const text = new Map<number, number>();
  const print = new Map<number, number>();
  const printImage = new Map<number, number>();
  if (!ids.length) return { image, text, print, printImage };
  const { sql, params } = buildSimilarityQuery(ids, vector, prints, printImages);
  const rows = await query<{
    id: number; image_similarity: number | null; text_similarity: number | null; print_similarity: number | null;
    print_image_similarity: number | null;
  }>(sql, params);
  for (const row of rows) {
    if (row.image_similarity != null) image.set(Number(row.id), Number(row.image_similarity));
    if (row.text_similarity != null) text.set(Number(row.id), Number(row.text_similarity));
    // Con le stampe chieste: la descrizione della stampa piu' vicina alla domanda.
    if (row.print_similarity != null) print.set(Number(row.id), Number(row.print_similarity));
    // Con le stampe chieste: il ritaglio della grafica dalla foto piu' vicino alla domanda.
    if (row.print_image_similarity != null) printImage.set(Number(row.id), Number(row.print_image_similarity));
  }
  return { image, text, print, printImage };
}
