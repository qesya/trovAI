import "server-only";
import { type AIClient, AISettings, aiClient, EMBEDDING_POINT } from "./ai-client.ts";
import { getSetting } from "./config";
import { buildSimilarityQuery, EMBEDDING_DIMENSIONS, EMBEDDING_MODEL } from "./catalog-query.ts";
import { query } from "./db";
import { embedLocal, padVector } from "./local-vectors.ts";

// Ricerca per significato (fase 2). Il vettore della domanda si confronta SOLO con i
// prodotti che hanno gia' passato i filtri SQL, e SOLO con vettori dello stesso modello
// e delle stesse dimensioni (quelli calcolati dalla pipeline per le foto).

export { EMBEDDING_DIMENSIONS, EMBEDDING_MODEL } from "./catalog-query.ts";

let client: AIClient | null = null;

function embeddingKey(): string | undefined {
  return getSetting("GEMINI_EMBEDDING_API_KEY") ?? getSetting("GEMINI_API_KEY");
}

const settings = new AISettings();

/** Vettori attivi? "VECTOR_SEARCH=off" li spegne (la ricerca resta quella dei filtri). Con il
 *  fornitore "locale" non serve una chiave: basta il server dei vettori. */
export function vectorSearchEnabled(): boolean {
  return (getSetting("VECTOR_SEARCH") ?? "auto").toLowerCase() !== "off"
    && (settings.embeddingProvider === "locale" || Boolean(embeddingKey()));
}

/** Vettore della frase che descrive il prodotto cercato (stesso spazio delle foto). */
export async function embedQuery(text: string): Promise<number[]> {
  if (settings.embeddingProvider === "locale") {
    return embedLocal(text, {
      url: settings.embeddingUrl, model: EMBEDDING_MODEL, dimensions: EMBEDDING_DIMENSIONS,
      timeoutMs: settings.timeoutFor(EMBEDDING_POINT) * 1000,
    });
  }
  const key = embeddingKey();
  if (!key) throw new Error("Chiave Gemini per i vettori non configurata.");
  // Client unico: modello dei vettori dalla configurazione (IA_MODELLO_VETTORI, lo stesso di
  // EMBEDDING_MODEL usato nel filtro SQL), tempo massimo, nuovi tentativi sugli errori temporanei.
  // Chiave di riserva: stesso modello e stesse dimensioni, quindi i vettori restano confrontabili.
  if (!client) client = aiClient("vettori", key, { fallbackKey: getSetting("GEMINI_FALLBACK_API_KEY") });
  const result = await client.embedContent({
    contents: text,
    config: { outputDimensionality: EMBEDDING_DIMENSIONS },
  }) as { embeddings?: { values?: number[] }[] };
  const values = result.embeddings?.[0]?.values ?? [];
  if (values.length !== EMBEDDING_DIMENSIONS) {
    throw new Error(`Vettore di ${values.length} numeri, attesi ${EMBEDDING_DIMENSIONS}.`);
  }
  return padVector(values);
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
  const { sql, params } = buildSimilarityQuery(ids, vector, prints, printImages, settings.embeddingPhotosOnly);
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
