// Barra delle domande simili: quando l'utente cambia i filtri del pannello, il browser manda le
// domande ancora da mostrare (di tutti i gruppi) e riceve quanti prodotti trova adesso ognuna.
// Nessuna chiamata a Gemini: i filtri di ogni domanda sono gia' pronti.
import { countSimilar } from "@/lib/server/search";
import { sanitizePickedFilters } from "@/lib/server/similar-questions";
import { checkRateLimit, parseManual } from "@/lib/server/security";

/** Domande ricontate al massimo per richiesta (10 gruppi da 9). */
const MAX_QUESTIONS = 90;

function clientKey(request: Request): string {
  const ip = request.headers.get("x-forwarded-for")?.split(",")[0].trim() || request.headers.get("x-real-ip") || "local";
  // Limite a parte da quello delle ricerche: muovere i filtri non deve bloccare le domande.
  return `conteggi:${ip}`;
}

export async function POST(request: Request) {
  let body: Record<string, unknown>;
  try {
    body = await request.json();
  } catch {
    return Response.json({ error: "Richiesta non valida." }, { status: 400 });
  }
  if (!checkRateLimit(clientKey(request), Date.now(), 30)) {
    return Response.json({ error: "Troppi aggiornamenti in poco tempo." }, { status: 429 });
  }
  // Una voce non valida conta 0: la risposta resta nello stesso ordine delle domande mandate.
  const filters = (Array.isArray(body.questions) ? body.questions : []).slice(0, MAX_QUESTIONS).map((q) =>
    q && typeof q === "object" ? sanitizePickedFilters((q as Record<string, unknown>).filters) : null);
  try {
    const valid = filters.flatMap((f, i) => (f ? [{ index: i, filters: f }] : []));
    const found = await countSimilar(valid, parseManual(body.manualFilters));
    const counts = filters.map(() => 0);
    valid.forEach((v, i) => { counts[v.index] = found[i]; });
    return Response.json({ counts });
  } catch (error) {
    console.error("Conteggio delle domande simili non riuscito", error);
    return Response.json({ error: "Conteggio non riuscito." }, { status: 500 });
  }
}
