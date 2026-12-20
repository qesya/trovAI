// Il sito non si ferma se il database chiude da solo una connessione ferma (ECONNRESET dal pooler).
import assert from "node:assert/strict";
import { test } from "node:test";

import pg from "pg";

import { databasePoolConfig, keepPoolAlive } from "../src/lib/server/database-pool-config.ts";

test("connessione ferma chiusa dal server: si registra, il processo non si ferma", async () => {
  const bare = new pg.Pool(databasePoolConfig("postgresql://u:p@127.0.0.1:1/db"));
  // Senza ascoltatore Node fermerebbe tutto il processo (e' quello che e' successo nell'eval).
  assert.throws(() => bare.emit("error", new Error("read ECONNRESET")), /ECONNRESET/);
  const logs = [];
  const pool = keepPoolAlive(new pg.Pool(databasePoolConfig("postgresql://u:p@127.0.0.1:1/db")), (m) => logs.push(m));
  pool.emit("error", new Error("read ECONNRESET"));
  assert.equal(logs.length, 1);
  assert.match(logs[0], /verra' riaperta.*ECONNRESET/);
  await Promise.all([bare.end(), pool.end()]);
});
