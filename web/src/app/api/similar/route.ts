// Domande simili di una risposta gia' mostrata: il browser le chiede subito dopo i prodotti, cosi'
// l'utente non aspetta Gemini per vederli. I filtri sono gia' pronti (preparati dal sito nella
// ricerca): qui una sola chiamata a Gemini, per le domande simili.
import { runSimilar } from "@/lib/server/search";
import { sanitizeSimilarRequest } from "@/lib/server/similar-questions";
import {
  InputValidationError, buildFilterHistory, checkRateLimit, parseManual, sanitizeQuery,
} from "@/lib/server/security";

function clientKey(request: Request): string {
  const ip = request.headers.get("x-forwarded-for")?.split(",")[0].trim() || request.headers.get("x-real-ip") || "local";
  // Limite a parte: una richiesta di domande simili per ogni ricerca con pochi prodotti.
  return `simili:${ip}`;
}

export async function POST(request: Request) {
  let body: Record<string, unknown>;
  try {
    body = await request.json();
  } catch {
    return Response.json({ error: "Richiesta non valida." }, { status: 400 });
  }
  let query: string;
  try {
    query = sanitizeQuery(body.query);
  } catch (error) {
    if (error instanceof InputValidationError) return Response.json({ error: error.message }, { status: 400 });
    throw error;
  }
  const similar = sanitizeSimilarRequest(body.request);
  if (!similar) return Response.json({ error: "Richiesta non valida." }, { status: 400 });
  if (!checkRateLimit(clientKey(request))) {
    return Response.json({ error: "Troppe richieste in poco tempo." }, { status: 429 });
  }
  try {
    const result = await runSimilar(query, buildFilterHistory(body.history), parseManual(body.manualFilters), similar);
    return Response.json(result);
  } catch (error) {
    // Senza domande simili la risposta resta valida: i prodotti l'utente li ha gia'.
    console.error("Domande simili dopo la risposta non riuscite", error);
    return Response.json({ similarGroups: [] });
  }
}
