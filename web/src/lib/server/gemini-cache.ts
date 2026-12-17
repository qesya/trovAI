// Memoria delle risposte di Gemini: la stessa domanda, con la stessa cronologia e le stesse
// liste del catalogo, riceve sempre gli stessi filtri (e non si paga una seconda chiamata).
// La chiave e' l'impronta del modello e delle istruzioni complete: le istruzioni contengono
// domanda, cronologia, sottocategorie, colori, caratteristiche, facce ed esempi, quindi
// quando una lista cambia cambia la chiave e la vecchia risposta non si usa piu'.
// Si salvano solo le risposte riuscite: un errore di Gemini non resta in memoria.
import { createHash } from "node:crypto";

/** La domanda per la memoria: senza differenze di maiuscole e di spazi. */
export function normalizeQuestion(question: string): string {
  return question.trim().replace(/\s+/g, " ").toLowerCase();
}

export function cacheKey(model: string, prompt: string): string {
  return createHash("sha256").update(`${model}\n${prompt}`).digest("hex");
}

export interface ResponseCache<T> {
  get(key: string): T | undefined;
  set(key: string, value: T): void;
  size(): number;
  clear(): void;
}

/**
 * Memoria con un numero massimo di voci (si toglie la meno usata) e una durata. Restituisce
 * sempre una copia: chi modifica i filtri non cambia quelli in memoria.
 */
export function createResponseCache<T>(
  { maxEntries = 1000, ttlMs = 24 * 60 * 60 * 1000, now = () => Date.now() } = {},
): ResponseCache<T> {
  const entries = new Map<string, { value: T; savedAt: number }>();
  return {
    get(key) {
      const entry = entries.get(key);
      if (!entry) return undefined;
      if (now() - entry.savedAt > ttlMs) {
        entries.delete(key);
        return undefined;
      }
      // Usata adesso: va in fondo, cosi' esce per ultima.
      entries.delete(key);
      entries.set(key, entry);
      return structuredClone(entry.value);
    },
    set(key, value) {
      entries.delete(key);
      entries.set(key, { value: structuredClone(value), savedAt: now() });
      while (entries.size > maxEntries) entries.delete(entries.keys().next().value as string);
    },
    size: () => entries.size,
    clear: () => entries.clear(),
  };
}
