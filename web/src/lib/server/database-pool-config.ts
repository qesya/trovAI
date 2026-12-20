import type { PoolConfig } from "pg";

/** Keep certificate and hostname verification enabled for provider-specific CAs. */
export function databasePoolConfig(connectionString: string, ca?: string): PoolConfig {
  const common = { max: 5, connectionTimeoutMillis: 10_000 };
  if (!ca) return { ...common, connectionString };

  // pg URL SSL options override the explicit ssl object, including its CA.
  const url = new URL(connectionString);
  for (const key of ["sslmode", "sslrootcert", "sslcert", "sslkey", "ssl", "uselibpqcompat"]) {
    url.searchParams.delete(key);
  }
  return {
    ...common,
    connectionString: url.toString(),
    ssl: { ca: ca.replace(/\\n/g, "\n"), rejectUnauthorized: true },
  };
}

/**
 * Una connessione ferma che il database (o il pooler di Supabase) chiude da solo: senza questo
 * ascoltatore Node ferma tutto il processo ("Unhandled 'error' event"). Si registra e basta: la
 * connessione rotta esce dal gruppo e la prossima ricerca ne apre una nuova.
 */
export function keepPoolAlive<P extends { on(event: "error", listener: (error: Error) => void): unknown }>(
  pool: P, log: (message: string) => void = console.warn,
): P {
  pool.on("error", (error) => {
    log(`Connessione al database chiusa dal server (verra' riaperta): ${String(error).slice(0, 200)}`);
  });
  return pool;
}
