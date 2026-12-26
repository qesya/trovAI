// Memoria su file delle risposte di Gemini sui filtri, solo per la valutazione (--memoria <file>).
// Confrontando due modelli di vettori la stessa domanda deve avere gli stessi filtri: altrimenti si
// misura anche la variabilita' di Gemini. I vettori (embedContent) non passano mai da qui.
import { createHash } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";

/** `fetch` che riusa le risposte riuscite di generateContent salvate in `file`. */
export function rememberFilters(file, fetchFn) {
  const saved = existsSync(file) ? JSON.parse(readFileSync(file, "utf8")) : {};
  const stats = { riusate: 0, nuove: 0 };
  const remembering = async (input, init) => {
    const url = new URL(typeof input === "string" || input instanceof URL ? input : input.url);
    if (!url.pathname.endsWith(":generateContent") || typeof init?.body !== "string") return fetchFn(input, init);
    // Mai la chiave API: ne' nell'impronta ne' nel file.
    const key = createHash("sha256").update(`${url.pathname}\n${init.body}`).digest("hex");
    if (saved[key] !== undefined) {
      stats.riusate += 1;
      return new Response(saved[key], { status: 200, headers: { "Content-Type": "application/json" } });
    }
    const response = await fetchFn(input, init);
    if (response.ok) {
      saved[key] = await response.clone().text();
      writeFileSync(file, JSON.stringify(saved));
      stats.nuove += 1;
    }
    return response;
  };
  return { fetch: remembering, stats };
}
