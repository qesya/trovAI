// Chiave di riserva di Gemini (GEMINI_FALLBACK_API_KEY): se la chiave principale e' al limite
// (429, anche la quota del giorno) o Gemini e' occupato o in errore (500/503), la stessa
// richiesta si ripete subito con la riserva. Meglio se di un altro progetto Google (la quota e'
// per progetto) o a pagamento (precedenza quando Gemini e' occupato).

/** Errori per cui ha senso provare l'altra chiave. */
export function usesFallback(error: unknown): boolean {
  const message = String(error);
  return /\b(429|500|502|503|504)\b/.test(message) || /RESOURCE_EXHAUSTED|UNAVAILABLE|INTERNAL/.test(message);
}

export interface GeminiClients<C> {
  primary: C;
  fallback: C | null;
}

/** Chiama con la chiave principale; se e' al limite o Gemini e' occupato, con la riserva. */
export async function withFallback<C, T>(clients: GeminiClients<C>, call: (client: C) => Promise<T>): Promise<T> {
  try {
    return await call(clients.primary);
  } catch (error) {
    if (!clients.fallback || !usesFallback(error)) throw error;
    console.warn("Chiave Gemini principale al limite o occupata: uso la chiave di riserva.");
    try {
      return await call(clients.fallback);
    } catch (fallbackError) {
      // Occupata anche la riserva: chi chiama fa i suoi tentativi.
      if (usesFallback(fallbackError)) throw fallbackError;
      // Riserva rifiutata (chiave non valida...): non si usa piu', resta l'errore della principale.
      console.error("Chiave Gemini di riserva rifiutata: la ignoro. Controlla GEMINI_FALLBACK_API_KEY.",
        String(fallbackError).slice(0, 120));
      clients.fallback = null;
      throw error;
    }
  }
}

/** Le due chiavi: la riserva solo se c'e' ed e' diversa dalla principale. */
export function clientsFor<C>(primaryKey: string, fallbackKey: string | undefined, make: (key: string) => C): GeminiClients<C> {
  const fallback = fallbackKey?.trim();
  return { primary: make(primaryKey), fallback: fallback && fallback !== primaryKey ? make(fallback) : null };
}
