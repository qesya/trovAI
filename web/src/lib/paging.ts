// Risultati di 18 in 18 (sei righe da tre prodotti), fino a 198 per ricerca.
// Tutti i prodotti arrivano gia' filtrati e ordinati dal server: "mostra altri" non
// rifa' la ricerca, mostra solo i successivi della stessa lista.

export const PAGE_SIZE = 18;
export const RESULT_LIMIT = 198;

/** Quanti prodotti mostrare dopo un clic su "mostra altri". */
export function nextVisible(visible: number, total: number): number {
  return Math.min(total, visible + PAGE_SIZE);
}

/** Testo del pulsante: "Mostra altri 18 prodotti", oppure quanti ne restano. */
export function moreLabel(visible: number, total: number): string | null {
  const left = total - visible;
  if (left <= 0) return null;
  const next = Math.min(left, PAGE_SIZE);
  return next === 1 ? "Mostra un altro prodotto" : `Mostra altri ${next} prodotti`;
}

/** "Mostra tutti (54)": solo se dopo il prossimo gruppo ne resterebbero ancora. */
export function allLabel(visible: number, total: number): string | null {
  return total - visible > PAGE_SIZE ? `Mostra tutti (${total})` : null;
}
