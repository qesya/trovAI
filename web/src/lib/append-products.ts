// "Si'" alla domanda sulle altre tonalita': i prodotti nuovi vanno sotto quelli gia' mostrati,
// nello stesso ordine in cui arrivano, senza ripetere quelli gia' presenti.
import type { ProductResult } from "./types";

export function appendNewProducts(shown: ProductResult[], added: ProductResult[]): {
  products: ProductResult[]; added: number;
} {
  const seen = new Set(shown.map((p) => p.id));
  const fresh = added.filter((p) => !seen.has(p.id) && seen.add(p.id));
  return { products: [...shown, ...fresh], added: fresh.length };
}

/**
 * Riga aggiunta al messaggio dopo il "Si'". ``panelChanged``: i filtri del pannello sono cambiati
 * dopo il conteggio del pulsante; ``before``: quanti articoli nuovi aggiungeva allora.
 */
export function appendedNote(count: number, context: { panelChanged?: boolean; before?: number } = {}): string {
  if (!count && context.panelChanged && context.before) {
    return `Hai cambiato da poco i filtri del pannello: con quelli di adesso non ci sono articoli da aggiungere (prima ne trovava ${context.before} in più). Puoi modificarli dal pannello dei filtri.`;
  }
  if (!count) return "Non ho trovato altri articoli da aggiungere.";
  return count === 1 ? "Ho aggiunto 1 articolo qui sotto, dopo gli altri." : `Ho aggiunto ${count} articoli qui sotto, dopo gli altri.`;
}
