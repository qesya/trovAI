// Poche query al database alla volta per ogni ricerca: il pool ha 5 connessioni (condivise da
// tutti gli utenti) e una ricerca conta molte domande simili e pulsanti "Si'". Tutte insieme
// fanno aspettare le altre fino all'errore "timeout exceeded when trying to connect".

/** Query parallele al massimo per ogni gruppo di conteggi di una ricerca. */
export const DB_PARALLEL = 2;

/** Come Promise.all(items.map(fn)), ma con al massimo ``limit`` chiamate in corso; stesso ordine. */
export async function mapLimited<T, R>(items: readonly T[], limit: number, fn: (item: T, index: number) => Promise<R>): Promise<R[]> {
  const results = new Array<R>(items.length);
  let next = 0;
  const worker = async () => {
    while (next < items.length) {
      const index = next++;
      results[index] = await fn(items[index], index);
    }
  };
  await Promise.all(Array.from({ length: Math.max(1, Math.min(limit, items.length)) }, worker));
  return results;
}
