// Filtri del pannello: cosa scrivere sul pulsante chiuso e se ci sono modifiche da salvare.
import type { ManualFilters } from "./types";

/** Oltre questo prezzo lo slider vale "nessun limite" (come MAX_PRICE_SLIDER del server). */
export const PRICE_SLIDER_MAX = 250;

/** I filtri attivi in parole brevi, per il pulsante "Filtri" chiuso. */
export function activeFilterLabels(f: ManualFilters): string[] {
  const out: string[] = [];
  if (f.merchant && f.merchant !== "Tutti") out.push(f.merchant);
  if (f.gender && f.gender !== "Tutti") out.push(f.gender);
  if (f.size && f.size !== "Tutte") out.push(`Taglia ${f.size}`);
  if (f.maxPrice < PRICE_SLIDER_MAX) out.push(`Fino a €${f.maxPrice}`);
  if (f.onSale) out.push("In saldo");
  return out;
}

/** La bozza e' diversa dai filtri salvati: serve "Salva i filtri". */
export function filtersChanged(draft: ManualFilters, saved: ManualFilters): boolean {
  return (["merchant", "gender", "size", "maxPrice", "onSale"] as const).some((key) => draft[key] !== saved[key]);
}
