import "server-only";
import { Pool, types, type QueryResultRow } from "pg";
import { getSetting } from "./config";
import { databasePoolConfig, keepPoolAlive } from "./database-pool-config";

// PostgreSQL restituisce NUMERIC e BIGINT come stringhe: prezzi e ID servono come numeri.
types.setTypeParser(types.builtins.NUMERIC, (value) => Number.parseFloat(value));
types.setTypeParser(types.builtins.INT8, (value) => Number.parseInt(value, 10));

let pool: Pool | null = null;

/**
 * Connessione condivisa allo stesso PostgreSQL in cui scrive la pipeline (pipeline/).
 * Accetta DATABASE_URL oppure le stesse variabili POSTGRES_* della pipeline.
 */
export function getPool(): Pool {
  if (!pool) {
    const connectionString = getSetting("DATABASE_URL");
    pool = connectionString
      ? new Pool(databasePoolConfig(connectionString, getSetting("DATABASE_SSL_CA")))
      : new Pool({
          host: getSetting("POSTGRES_HOST", "localhost"),
          port: Number(getSetting("POSTGRES_PORT", "5432")),
          database: getSetting("POSTGRES_DATABASE", "TrovAI"),
          user: getSetting("POSTGRES_USER"),
          password: getSetting("POSTGRES_PASSWORD"),
          max: 5,
        });
    keepPoolAlive(pool);
  }
  return pool;
}

/** Converte i segnaposto `?` in `$1, $2, ...`: le query restano leggibili come prima. */
export function toPositional(sql: string): string {
  let index = 0;
  return sql.replace(/\?/g, () => `$${++index}`);
}

/**
 * Schema separato (es. "trovai_eval", il catalogo di valutazione), solo se indicato in
 * DATABASE_SCHEMA. Lo usa lo script di valutazione; il sito normale legge "public".
 */
export function databaseSchema(value = getSetting("DATABASE_SCHEMA")): string | null {
  if (!value) return null;
  if (!/^[a-z_][a-z0-9_]{0,40}$/.test(value) || value === "public") {
    throw new Error("DATABASE_SCHEMA non valido: usa minuscole, cifre e _ (non 'public').");
  }
  return value;
}

export async function query<T extends QueryResultRow>(
  sql: string,
  params: readonly unknown[] = [],
): Promise<T[]> {
  const schema = databaseSchema();
  if (!schema) {
    const result = await getPool().query<T>(toPositional(sql), params as unknown[]);
    return result.rows;
  }
  // SET LOCAL vale solo dentro la transazione: funziona anche con i pooler di Supabase.
  // "public" resta nel percorso solo per i tipi di pgvector.
  const client = await getPool().connect();
  try {
    // Un solo giro verso il database per aprire la transazione e scegliere lo schema.
    await client.query(`BEGIN; SET LOCAL search_path TO "${schema}", public`);
    const result = await client.query<T>(toPositional(sql), params as unknown[]);
    await client.query("COMMIT");
    client.release();
    return result.rows;
  } catch (error) {
    // Connessione caduta: il ROLLBACK fallisce e la connessione non torna nel gruppo.
    const broken = await client.query("ROLLBACK").then(() => false, () => true);
    client.release(broken);
    throw error;
  }
}
