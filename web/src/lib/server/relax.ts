// Filtri manuali del pannello: valgono sempre su quello che dice la domanda; se sono in
// contrasto, lo si dice (l'utente potrebbe averli lasciati per sbaglio).
import type { Filters, ManualFilters } from "@/lib/types";

/**
 * Filtri manuali del pannello: valgono sempre. Negozio, genere e taglia sostituiscono quelli
 * della domanda; per il prezzo la domanda puo' solo restringere l'intervallo del pannello
 * ("sotto 80 €" con il pannello a 100 € -> fino a 80 €), mai allargarlo ("sotto 150 €" -> fino
 * a 100 €) o portarlo fuori ("tra 130 e 170 €" -> fino a 100 €). I contrasti li dice manualConflicts.
 */
export function withManualFilters(filters: Filters, manual?: ManualFilters, maxPriceSlider = 250): Filters {
  const result = { ...filters };
  if (!manual) return result;
  if (manual.merchant && manual.merchant !== "Tutti") result.merchant = manual.merchant;
  if (manual.gender && manual.gender !== "Tutti") result.gender = manual.gender;
  if (manual.size && manual.size !== "Tutte") result.size = manual.size;
  if (manual.maxPrice < maxPriceSlider) {
    const limit = Number(manual.maxPrice);
    result.max_price = filters.max_price != null ? Math.min(filters.max_price, limit) : limit;
    if (result.min_price != null && result.min_price > limit) result.min_price = null;
  }
  if (manual.onSale) result.only_on_sale = true;
  return result;
}

/** Il prezzo chiesto nella domanda, a parole ("tra 130 e 170 €", "da 130 €", "fino a 150 €"). */
function askedPrice(asked: Filters): string {
  if (asked.min_price != null && asked.max_price != null) return `tra ${asked.min_price} e ${asked.max_price} €`;
  return asked.min_price != null ? `da ${asked.min_price} €` : `fino a ${asked.max_price} €`;
}

/**
 * Filtri manuali in contrasto con la domanda: valgono i filtri, lo si dice perche' l'utente
 * possa cambiarli se li ha lasciati per sbaglio. Un prezzo piu' stretto del pannello non e'
 * un contrasto: restringe.
 */
export function manualConflicts(asked: Filters, manual?: ManualFilters, maxPriceSlider = 250): string[] {
  if (!manual) return [];
  const notes: string[] = [];
  const differs = (a?: string | null, b?: string) => Boolean(a && b && a.trim().toLowerCase() !== b.trim().toLowerCase());
  if (manual.gender !== "Tutti" && differs(asked.gender, manual.gender)) {
    notes.push(`nella domanda hai chiesto "${asked.gender}", ma nei filtri il genere e' "${manual.gender}"`);
  }
  if (manual.size !== "Tutte" && differs(asked.size, manual.size)) {
    notes.push(`nella domanda hai chiesto la taglia ${asked.size}, ma nei filtri e' la ${manual.size}`);
  }
  if (manual.merchant !== "Tutti" && differs(asked.merchant, manual.merchant)) {
    notes.push(`nella domanda hai chiesto il negozio ${asked.merchant}, ma nei filtri e' ${manual.merchant}`);
  }
  const priceOver = (asked.max_price != null && asked.max_price > manual.maxPrice)
    || (asked.min_price != null && asked.min_price > manual.maxPrice);
  if (manual.maxPrice < maxPriceSlider && priceOver) {
    notes.push(`nella domanda hai chiesto un prezzo ${askedPrice(asked)}, ma nei filtri il prezzo massimo e' ${manual.maxPrice} €`);
  }
  return notes;
}

/** Filtri manuali attivi (qualcosa di diverso da "Tutti"). */
export function manualActive(manual?: ManualFilters, maxPriceSlider = 250): boolean {
  return Boolean(manual && (manual.gender !== "Tutti" || manual.size !== "Tutte" || manual.merchant !== "Tutti"
    || manual.maxPrice < maxPriceSlider || manual.onSale));
}
