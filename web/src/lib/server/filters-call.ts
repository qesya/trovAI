// Fase 0.4: la chiamata che estrae i filtri dalla domanda, senza dipendenze dal server (si testa).
// Qualunque problema (chiave mancante, tempo scaduto, 429, JSON non valido, fornitore sbagliato)
// -> null: la ricerca passa alle parole chiave per le domande semplici, a "riprova" per le altre.
// Mai un errore tecnico all'utente.
import type { AIClient } from "./ai-client.ts";
import { lenientJson } from "./ai-client.ts";
import { cacheKey } from "./gemini-cache.ts";
import { withCatalogProductType } from "./search-core.ts";
import type { Filters } from "../types";

export interface FiltersRequest {
  prompt: string;
  /** Istruzioni con la domanda normalizzata: chiave della memoria. */
  cachePrompt: string;
  schema: unknown;
  typeOfSubcategory: Record<string, string>;
}

export interface FiltersMemory {
  get(key: string): Filters | undefined;
  set(key: string, value: Filters): void;
}

export async function filtersFromAI(
  makeClient: () => AIClient, request: FiltersRequest, memory: FiltersMemory | null,
): Promise<Filters | null> {
  try {
    const client = makeClient();
    const key = cacheKey(client.model, request.cachePrompt);
    const remembered = memory?.get(key);
    if (remembered) return remembered;
    // Tempo massimo, nuovi tentativi solo sugli errori temporanei e controllo dello schema: nel
    // client unico.
    const response = await client.generateContent({
      contents: request.prompt,
      // Temperatura 0: la stessa domanda da' sempre gli stessi filtri.
      config: { responseMimeType: "application/json", responseSchema: request.schema, temperature: 0 },
    });
    const parsed = lenientJson(response.text ?? "{}");
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return null;
    // Rete di sicurezza: la tipologia deve essere quella della sottocategoria nel catalogo.
    const filters = withCatalogProductType(parsed as Filters, request.typeOfSubcategory);
    memory?.set(key, filters);
    return filters;
  } catch (error) {
    console.error("Estrazione dei filtri con l'IA non riuscita:", String(error).slice(0, 300));
    return null;
  }
}
