// Errori di Gemini spiegati: quale limite e' finito (al minuto o al giorno) e se ha senso
// riprovare subito. Modulo puro, testato in tests/gemini-prompt.test.mjs.

export interface GeminiErrorInfo {
  /** Riprovare tra pochi secondi puo' funzionare (sovraccarico, limite al minuto). */
  retryable: boolean;
  /** Spiegazione breve per il registro. */
  text: string;
}

const all = (message: string, pattern: RegExp) => [...message.matchAll(pattern)].map((m) => m[1]);

export function describeGeminiError(error: unknown): GeminiErrorInfo {
  const message = String(error);
  if (message.includes("429")) {
    const ids = [...new Set(all(message, /"quotaId"\s*:\s*"([^"]+)"/g))];
    const values = all(message, /"quotaValue"\s*:\s*"([^"]+)"/g);
    const metric = all(message, /Quota exceeded for metric:\s*([^,\\"]+)/g)[0];
    const delay = all(message, /"retryDelay"\s*:\s*"([^"]+)"/g)[0] ?? all(message, /retry in ([\d.]+s)/g)[0];
    const daily = ids.some((id) => /PerDay/i.test(id));
    const which = ids.length ? ids.map((id, i) => `${id}${values[i] ? ` (limite ${values[i]})` : ""}`).join(", ")
      : metric ?? "limite non indicato";
    const text = `quota Gemini esaurita: ${which}` +
      (daily ? " - limite giornaliero, si azzera a mezzanotte ora del Pacifico (le 9 in Italia)" : "") +
      (delay && !daily ? ` - riprova tra ${delay}` : "");
    return { retryable: !daily, text };
  }
  if (message.includes("503")) return { retryable: true, text: "Gemini sovraccarico (503)" };
  return { retryable: false, text: message.slice(0, 300) };
}
