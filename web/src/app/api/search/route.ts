import { ConfigurationError } from "@/lib/server/config";
import { runSearch } from "@/lib/server/search";
import { sanitizePickedFilters, sanitizePreferences } from "@/lib/server/similar-questions";
import {
  InputValidationError,
  buildFilterHistory,
  checkRateLimit,
  parseManual,
  sanitizeQuery,
} from "@/lib/server/security";

function clientKey(request: Request): string {
  return (
    request.headers.get("x-forwarded-for")?.split(",")[0].trim() ||
    request.headers.get("x-real-ip") ||
    "local"
  );
}

function parsePicked(query: string, value: unknown) {
  if (!value || typeof value !== "object") return undefined;
  const v = value as Record<string, unknown>;
  const filters = sanitizePickedFilters(v.filters);
  // append: il "Si'" della domanda sulle altre tonalita' (prodotti da aggiungere sotto).
  // others: le altre domande simili gia' proposte, da ricontare (al massimo 6).
  const others = Array.isArray(v.others)
    ? v.others.slice(0, 6).flatMap((o) => {
      if (!o || typeof o !== "object") return [];
      const item = o as Record<string, unknown>;
      const picked = sanitizePickedFilters(item.filters);
      return picked && typeof item.label === "string" ? [{ label: item.label.slice(0, 200), filters: picked }] : [];
    })
    : [];
  // prefer: i filtri della domanda di partenza che la domanda simile non cambia (solo ordinano).
  const prefer = sanitizePreferences(v.prefer);
  return filters ? { label: query, filters, append: v.append === true, others, ...(prefer.length ? { prefer } : {}) } : undefined;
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
    if (error instanceof InputValidationError) {
      return Response.json({ error: error.message }, { status: 400 });
    }
    throw error;
  }

  if (!checkRateLimit(clientKey(request))) {
    return Response.json(
      { error: "Hai effettuato troppe ricerche in poco tempo. Attendi un minuto e riprova." },
      { status: 429 },
    );
  }

  try {
    const result = await runSearch(
      query,
      buildFilterHistory(body.history),
      parseManual(body.manualFilters),
      // Domanda simile cliccata o "Si'" alle altre tonalita': filtri gia' pronti, niente Gemini.
      parsePicked(query, body.similar),
      // Domande simili dopo i prodotti (/api/similar): l'utente non aspetta Gemini per vederli.
      { deferSimilar: true },
    );
    return Response.json(result);
  } catch (error) {
    console.error("Errore durante la ricerca", error);
    if (isCatalogMissing(error)) {
      return Response.json(
        { error: "Il catalogo non è ancora disponibile: è in corso il primo caricamento dei prodotti. Riprova tra qualche minuto." },
        { status: 503 },
      );
    }
    const message =
      error instanceof ConfigurationError
        ? error.message
        : "Si è verificato un errore durante la ricerca. Riprova più tardi.";
    return Response.json({ error: message }, { status: 500 });
  }
}

/** Tabella o vista non ancora creata dalla pipeline (PostgreSQL 42P01 = undefined_table). */
function isCatalogMissing(error: unknown): boolean {
  return typeof error === "object" && error !== null && (error as { code?: unknown }).code === "42P01";
}
