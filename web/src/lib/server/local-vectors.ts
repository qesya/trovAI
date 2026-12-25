// Vettori da un modello open-source ospitato da noi (passo 1.6): il server della pipeline
// (python -m trovai_pipeline.vector_compare servi) risponde con il vettore di un testo.
// Modulo senza "server-only" per poterlo provare nei test; lo usa solo vectors.ts.

/** Grandezza delle colonne dei vettori nel database (vector(1536)). */
export const STORED_DIMENSIONS = 1536;

/**
 * Un vettore piu' corto delle colonne si salva con zeri in fondo: la somiglianza coseno tra due
 * vettori allungati allo stesso modo resta identica. Il filtro SQL su modello e dimensioni vere
 * impedisce comunque di confrontare vettori di modelli diversi.
 */
export function padVector(values: number[], stored = STORED_DIMENSIONS): number[] {
  if (values.length > stored) throw new Error(`Vettore di ${values.length} numeri: le colonne ne hanno ${stored}.`);
  return values.length === stored ? values : [...values, ...new Array(stored - values.length).fill(0)];
}

export interface LocalVectorOptions {
  url: string;
  model: string;
  dimensions: number;
  timeoutMs: number;
  fetchFn?: typeof fetch;
}

/** Vettore di un testo dal server locale, gia' allungato alla grandezza delle colonne. */
export async function embedLocal(text: string, options: LocalVectorOptions): Promise<number[]> {
  const fetchFn = options.fetchFn ?? fetch;
  const response = await fetchFn(`${options.url.replace(/\/+$/, "")}/vettore`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ testo: text, modello: options.model }),
    signal: AbortSignal.timeout(options.timeoutMs),
  });
  if (!response.ok) throw new Error(`Server dei vettori: risposta ${response.status}.`);
  const data = await response.json() as { vettore?: unknown; modello?: unknown; dimensioni?: unknown };
  // Un server con un altro modello darebbe vettori non confrontabili con quelli del catalogo.
  if (data.modello !== options.model) {
    throw new Error(`Il server dei vettori usa ${String(data.modello)}, non ${options.model}.`);
  }
  const values = Array.isArray(data.vettore) ? data.vettore.map(Number) : [];
  if (values.length !== options.dimensions || values.some((v) => !Number.isFinite(v))) {
    throw new Error(`Vettore di ${values.length} numeri, attesi ${options.dimensions}.`);
  }
  return padVector(values);
}
