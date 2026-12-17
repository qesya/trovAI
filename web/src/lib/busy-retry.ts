// Gemini sovraccarico: il sito riprova da solo la stessa ricerca qualche volta, con
// attese crescenti (circa 20 secondi in tutto), prima di chiedere all'utente di
// riprovare tra un minuto. Modulo puro: si testa senza browser.

export const RETRY_DELAYS_MS = [3000, 6000, 10000];

export const BUSY_STATUS =
  "In questo momento tantissime persone stanno usando la ricerca intelligente. Sto riprovando…";
export const BUSY_FINAL =
  "La ricerca intelligente è molto richiesta in questo momento. Riprova tra un minuto: la tua domanda è pronta qui sotto.";

/**
 * Chiama ``request`` finche' la risposta non chiede di riprovare (``retry``) o finiscono
 * i tentativi. ``onBusy`` avvisa la prima volta che si deve attendere.
 */
export async function withBusyRetry<T extends { retry?: boolean }>(
  request: () => Promise<T>,
  sleep: (ms: number) => Promise<void> = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
  onBusy: () => void = () => {},
  delays: number[] = RETRY_DELAYS_MS,
): Promise<T> {
  let response = await request();
  for (const delay of delays) {
    if (!response.retry) return response;
    onBusy();
    await sleep(delay);
    response = await request();
  }
  return response;
}
