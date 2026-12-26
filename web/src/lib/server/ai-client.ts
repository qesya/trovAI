// Client unico per le chiamate all'IA del sito (Fase 0, passo 0.2b). Stesse regole della
// pipeline (pipeline/trovai_pipeline/ai_client.py), con tempi stretti: c'e' una persona che aspetta.
//
// - fornitore e modello dalla configurazione (web/.env.local), mai dal codice;
// - tempo massimo per ogni chiamata;
// - nuovi tentativi SOLO per gli errori temporanei (429 al minuto, 5xx, timeout, rete), con attese
//   brevi, crescenti e casuali; se il fornitore chiede di aspettare piu' del massimo, non si aspetta:
//   chi chiama passa subito alla ricerca a parole chiave;
// - limite di chiamate al minuto e in parallelo (facoltativi);
// - risposta controllata: troncata, bloccata o vuota e' un errore; con uno schema JSON si valida
//   con zod (costruito dallo stesso schema mandato al modello) e si chiede al massimo UNA correzione;
// - ogni errore finisce nel registro del server come una riga JSON ("ia_errore").
//
// Modulo senza "server-only" per poterlo provare nei test; lo usano solo moduli del server.
//
// Configurazione (tutte facoltative):
//   IA_FORNITORE (gemini) · IA_MODELLO (oppure GEMINI_MODEL) · IA_MODELLO_<PUNTO> (FILTRI,
//   DOMANDE_SIMILI) · IA_MODELLO_VETTORI · IA_FORNITORE_VETTORI (gemini | locale) · IA_URL_VETTORI ·
//   IA_DIMENSIONI_VETTORI · IA_VETTORI_CONFRONTO (tutto | foto) · IA_TIMEOUT_S · IA_TIMEOUT_<PUNTO>_S ·
//   IA_TIMEOUT_VETTORI_S · IA_TENTATIVI · IA_ATTESA_BASE_S · IA_ATTESA_MAX_S ·
//   IA_CHIAMATE_AL_MINUTO (0 = nessun limite) · IA_CHIAMATE_IN_PARALLELO (0 = nessun limite) ·
//   IA_MAX_TOKEN_USCITA

import { GoogleGenAI } from "@google/genai";
import { z } from "zod";

import { clientsFor, type GeminiClients, withFallback } from "./gemini-fallback.ts";

export const AI_DEFAULTS: Record<string, string> = {
  IA_FORNITORE: "gemini",
  // Il sito usa oggi questo modello (era GEMINI_MODEL): cambiarlo cambia i risultati dell'eval.
  IA_MODELLO: "gemini-3.1-flash-lite",
  IA_MODELLO_VETTORI: "gemini-embedding-2",
  IA_TIMEOUT_S: "10",
  IA_TIMEOUT_VETTORI_S: "5",
  IA_TENTATIVI: "3",
  IA_ATTESA_BASE_S: "1",
  IA_ATTESA_MAX_S: "4",
  IA_CHIAMATE_AL_MINUTO: "0",
  IA_CHIAMATE_IN_PARALLELO: "0",
  IA_MAX_TOKEN_USCITA: "8192",
  // Filtri della domanda: l'utente aspetta. Oggi mediana 2 s, max 9,4 s (eval del 17/12): 8 s per
  // tentativo e 2 tentativi (al massimo ~17 s), poi parole chiave o "riprova".
  IA_TIMEOUT_FILTRI_S: "8",
  IA_TENTATIVI_FILTRI: "2",
};
export const EMBEDDING_POINT = "vettori";
const RAW_LIMIT = 800;
const MESSAGE_LIMIT = 600;

type Env = Record<string, string | undefined>;

// ---------------------------------------------------------------------------- configurazione

export class AISettings {
  private readonly env: Env;

  constructor(env: Env = process.env) {
    this.env = env;
  }

  private own(key: string): string | undefined {
    const value = this.env[key]?.trim();
    return value ? value : undefined;
  }

  get(key: string): string {
    return this.own(key) ?? AI_DEFAULTS[key];
  }

  number(key: string): number {
    const value = Number(this.get(key));
    return Number.isFinite(value) ? value : Number(AI_DEFAULTS[key]);
  }

  get provider(): string {
    return this.get("IA_FORNITORE").toLowerCase();
  }

  get defaultModel(): string {
    return this.own("IA_MODELLO") ?? this.own("GEMINI_MODEL") ?? AI_DEFAULTS.IA_MODELLO;
  }

  get embeddingModel(): string {
    return this.get("IA_MODELLO_VETTORI");
  }

  /** Fornitore dei vettori: IA_FORNITORE_VETTORI ("locale" = modello open-source sul nostro server),
   *  altrimenti quello generale. */
  get embeddingProvider(): string {
    return (this.own("IA_FORNITORE_VETTORI") ?? this.provider).toLowerCase();
  }

  /** Numeri del vettore del modello (es. 1024 per Clipstral): entra nel filtro SQL con il modello. */
  get embeddingDimensions(): number {
    const value = Number(this.own("IA_DIMENSIONI_VETTORI") ?? "1536");
    return Number.isInteger(value) && value > 0 ? value : 1536;
  }

  /** IA_VETTORI_CONFRONTO=foto: la domanda si confronta solo con le foto (e i ritagli delle grafiche), non
   *  con i testi. Per i modelli testo-immagine (SigLIP 2, Clipstral), deboli tra testo e testo (passo 1.6). */
  get embeddingPhotosOnly(): boolean {
    return this.own("IA_VETTORI_CONFRONTO")?.toLowerCase() === "foto";
  }

  /** Indirizzo del server dei vettori quando il fornitore e' "locale". */
  get embeddingUrl(): string {
    return this.own("IA_URL_VETTORI") ?? "http://127.0.0.1:8765";
  }

  modelFor(point: string): string {
    if (point === EMBEDDING_POINT) return this.embeddingModel;
    return this.own(`IA_MODELLO_${point.toUpperCase()}`) ?? this.defaultModel;
  }

  /** Valore per un punto: suo nel .env, poi generale nel .env, poi predefinito del punto, poi generale. */
  private forPoint(pointKey: string, generalKey: string): number {
    for (const value of [this.own(pointKey), this.own(generalKey), AI_DEFAULTS[pointKey]]) {
      const number = Number(value);
      if (value !== undefined && Number.isFinite(number) && number > 0) return number;
    }
    return this.number(generalKey);
  }

  timeoutFor(point: string): number {
    return this.forPoint(`IA_TIMEOUT_${point.toUpperCase()}_S`,
      point === EMBEDDING_POINT ? "IA_TIMEOUT_VETTORI_S" : "IA_TIMEOUT_S");
  }

  get attempts(): number {
    return Math.max(1, Math.floor(this.number("IA_TENTATIVI")));
  }

  attemptsFor(point: string): number {
    return Math.max(1, Math.floor(this.forPoint(`IA_TENTATIVI_${point.toUpperCase()}`, "IA_TENTATIVI")));
  }

  get baseWait(): number {
    return this.number("IA_ATTESA_BASE_S");
  }

  get maxWait(): number {
    return this.number("IA_ATTESA_MAX_S");
  }

  get perMinute(): number {
    return this.number("IA_CHIAMATE_AL_MINUTO");
  }

  get parallel(): number {
    return Math.floor(this.number("IA_CHIAMATE_IN_PARALLELO"));
  }

  get maxOutputTokens(): number {
    return Math.floor(this.number("IA_MAX_TOKEN_USCITA"));
  }
}

// ---------------------------------------------------------------------------- errori

export const TEMPORARY = "temporaneo";
export const NOT_RETRIED = "da non ritentare";

export class AIError extends Error {
  readonly kind: string;
  readonly point: string;
  readonly model: string;
  readonly attempts: number;

  constructor(kind: string, point: string, model: string, attempts: number, message: string) {
    super(`${message} [${kind}; ${point}; ${model}; tentativi ${attempts}]`);
    this.kind = kind;
    this.point = point;
    this.model = model;
    this.attempts = attempts;
  }
}

/** Risposta arrivata ma inutilizzabile: troncata, bloccata, vuota o non conforme allo schema. */
export class AIInvalidResponse extends AIError {}

/** Attesa suggerita dal fornitore ("retry in 12.5s", "retryDelay": "12s"), in secondi. */
export function retryHint(error: unknown): number | null {
  const text = String(error);
  const match = text.match(/retry in\s+([\d.]+)\s*s/i) ?? text.match(/retryDelay["']?\s*:\s*["']?([\d.]+)s/);
  return match ? Number(match[1]) : null;
}

/** [tipo, temporaneo / da non ritentare] dal messaggio d'errore. */
export function classify(error: unknown): [string, string] {
  const name = error instanceof Error ? error.name : "";
  const text = `${name} ${String(error)}`;
  const low = text.toLowerCase();
  if (text.includes("429") || low.includes("resource_exhausted")) {
    if (/per ?day|perday|daily/.test(low) || /limit:\s*0\b/.test(low)) {
      return ["429 quota del giorno finita o non inclusa nel piano", NOT_RETRIED];
    }
    if (retryHint(error) === null && !low.includes("quota exceeded for metric")) {
      return ["429 senza attesa indicata", TEMPORARY];
    }
    return ["429 troppe richieste al minuto", TEMPORARY];
  }
  if (/\b503\b/.test(text) || /unavailable|overloaded|high demand/.test(low)) return ["503 servizio sovraccarico", TEMPORARY];
  if (/\b50[0124]\b/.test(text) || /internal|deadline_exceeded/.test(low)) return ["5xx errore del fornitore", TEMPORARY];
  if (name === "TimeoutError" || name === "AbortError" || /timed out|timeout|aborted/.test(low)) return ["timeout", TEMPORARY];
  if (/fetch failed|econnreset|econnrefused|enotfound|eai_again|socket hang up|network/.test(low)) return ["rete", TEMPORARY];
  if (/\b40[13]\b/.test(text) || /permission_denied|api_key_invalid|api key not valid/.test(low)) {
    return ["401/403 chiave o permesso", NOT_RETRIED];
  }
  if (/\b404\b/.test(text) || low.includes("not_found")) return ["404 modello non trovato", NOT_RETRIED];
  if (/\b400\b/.test(text) || low.includes("invalid_argument")) return ["400 richiesta non valida", NOT_RETRIED];
  return [`errore ${name || "sconosciuto"}`, NOT_RETRIED];
}

// ---------------------------------------------------------------------------- ritmo

type Sleep = (ms: number) => Promise<void>;
const realSleep: Sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/** Chiamate distanziate in modo uniforme e al massimo N insieme. Attesa oltre il massimo: errore. */
export class Pace {
  private nextAt = 0;
  private active = 0;
  private readonly waiting: (() => void)[] = [];
  private readonly perMinute: number;
  private readonly parallel: number;
  private readonly now: () => number;
  private readonly sleep: Sleep;

  constructor(perMinute: number, parallel: number, now: () => number = Date.now, sleep: Sleep = realSleep) {
    this.perMinute = perMinute;
    this.parallel = parallel;
    this.now = now;
    this.sleep = sleep;
  }

  /** Riserva un turno; restituisce la funzione che lo libera. */
  async acquire(maxWaitMs: number): Promise<() => void> {
    if (this.perMinute > 0) {
      const interval = 60_000 / this.perMinute;
      const now = this.now();
      const start = Math.max(now, this.nextAt);
      if (start - now > maxWaitMs) {
        throw new Error("429 limite locale di chiamate al minuto (IA_CHIAMATE_AL_MINUTO): non aspetto");
      }
      this.nextAt = start + interval;
      if (start > now) await this.sleep(start - now);
    }
    if (this.parallel > 0) {
      if (this.active >= this.parallel) await new Promise<void>((resolve) => this.waiting.push(resolve));
      this.active += 1;
    }
    return () => {
      if (this.parallel <= 0) return;
      this.active -= 1;
      this.waiting.shift()?.();
    };
  }
}

let sharedPace: { key: string; pace: Pace } | null = null;
function paceFor(settings: AISettings): Pace {
  const key = `${settings.perMinute}/${settings.parallel}`;
  if (!sharedPace || sharedPace.key !== key) sharedPace = { key, pace: new Pace(settings.perMinute, settings.parallel) };
  return sharedPace.pace;
}

// ---------------------------------------------------------------------------- fornitori

export interface GenerateRequest {
  model: string;
  contents: unknown;
  config?: Record<string, unknown>;
  timeoutMs: number;
}

/** Un fornitore di modelli: per aggiungerne uno basta implementare questi due metodi. */
export interface Provider {
  generate(request: GenerateRequest): Promise<unknown>;
  embed(request: GenerateRequest): Promise<unknown>;
}

/** Gemini, con la chiave di riserva (GEMINI_FALLBACK_API_KEY) se configurata. */
export class GeminiProvider implements Provider {
  private readonly clients: GeminiClients<GoogleGenAI>;

  constructor(apiKey: string, fallbackKey?: string) {
    this.clients = clientsFor(apiKey, fallbackKey, (key) => new GoogleGenAI({ apiKey: key }));
  }

  private static withTimeout(config: Record<string, unknown> | undefined, timeoutMs: number) {
    return { ...(config ?? {}), abortSignal: AbortSignal.timeout(timeoutMs) };
  }

  generate({ model, contents, config, timeoutMs }: GenerateRequest): Promise<unknown> {
    return withFallback(this.clients, (client) => client.models.generateContent({
      model, contents: contents as never, config: GeminiProvider.withTimeout(config, timeoutMs),
    }));
  }

  embed({ model, contents, config, timeoutMs }: GenerateRequest): Promise<unknown> {
    return withFallback(this.clients, (client) => client.models.embedContent({
      model, contents: contents as never, config: GeminiProvider.withTimeout(config, timeoutMs),
    }));
  }
}

export const PROVIDERS: Record<string, (apiKey: string, fallbackKey?: string) => Provider> = {
  gemini: (apiKey, fallbackKey) => new GeminiProvider(apiKey, fallbackKey),
};

// ---------------------------------------------------------------------------- schema -> zod

type SchemaNode = {
  type?: string; properties?: Record<string, SchemaNode>; required?: string[]; items?: SchemaNode;
  enum?: string[]; nullable?: boolean; minimum?: number; maximum?: number;
};

/** Schema zod equivalente a uno schema in stile Gemini (OBJECT, ARRAY, STRING...). Tollerante
 *  come il modello: campi in piu' ammessi, campi non obbligatori anche null. */
export function zodFromSchema(node: SchemaNode | undefined): z.ZodType {
  const type = String(node?.type ?? "").toUpperCase();
  let schema: z.ZodType;
  if (type === "OBJECT") {
    const required = new Set(node?.required ?? []);
    const shape: Record<string, z.ZodType> = {};
    for (const [name, child] of Object.entries(node?.properties ?? {})) {
      const inner = zodFromSchema(child);
      shape[name] = required.has(name) && !child.nullable ? inner : inner.nullish();
    }
    schema = z.looseObject(shape);
  } else if (type === "ARRAY") {
    schema = z.array(zodFromSchema(node?.items));
  } else if (type === "STRING") {
    schema = node?.enum?.length ? z.enum(node.enum as [string, ...string[]]) : z.string();
  } else if (type === "INTEGER" || type === "NUMBER") {
    let number = type === "INTEGER" ? z.number().int() : z.number();
    if (node?.minimum != null) number = number.min(node.minimum);
    if (node?.maximum != null) number = number.max(node.maximum);
    schema = number;
  } else if (type === "BOOLEAN") {
    schema = z.boolean();
  } else {
    schema = z.unknown();
  }
  return node?.nullable ? schema.nullable() : schema;
}

/** JSON della risposta, tollerando testo attorno e virgole prima di una parentesi chiusa. */
export function lenientJson(text: string): unknown {
  const candidates = [text];
  // Prima la parentesi che apre per prima: '{"a": [1]}' e' un oggetto, non la lista che contiene.
  const pairs = [["[", "]"], ["{", "}"]].sort((a, b) => indexOrEnd(text, a[0]) - indexOrEnd(text, b[0]));
  for (const [open, close] of pairs) {
    const start = text.indexOf(open);
    const end = text.lastIndexOf(close);
    if (start !== -1 && end > start) candidates.push(text.slice(start, end + 1));
  }
  let first: unknown = null;
  for (const candidate of candidates) {
    for (const attempt of [candidate, candidate.replace(/,\s*([}\]])/g, "$1")]) {
      try {
        return JSON.parse(attempt);
      } catch (error) {
        first ??= error;
      }
    }
  }
  throw new Error(`JSON non valido: ${String(first)}`);
}

function indexOrEnd(text: string, char: string): number {
  const index = text.indexOf(char);
  return index === -1 ? text.length : index;
}

/** Controllo della risposta per uno schema JSON; null se la richiesta non chiede JSON. */
export function responseValidator(config: Record<string, unknown> | undefined): ((text: string) => void) | null {
  if (String(config?.responseMimeType ?? "").toLowerCase() !== "application/json") return null;
  const schema = config?.responseSchema ? zodFromSchema(config.responseSchema as SchemaNode) : null;
  return (text: string) => {
    const data = lenientJson(text);
    if (!schema) return;
    const result = schema.safeParse(data);
    if (!result.success) {
      const issues = result.error.issues.slice(0, 5).map((i) => `${i.path.join(".")}: ${i.message}`);
      throw new Error(`JSON fuori schema: ${issues.join("; ")}`);
    }
  };
}

// ---------------------------------------------------------------------------- client

type GenerateResponse = {
  text?: string;
  candidates?: { finishReason?: string }[];
  promptFeedback?: { blockReason?: string };
};

const BLOCK_REASONS = new Set(["SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY"]);

/** Perche' la risposta non si puo' usare (troncata, bloccata, vuota), altrimenti null. */
export function responseProblem(response: GenerateResponse): string | null {
  const block = response.promptFeedback?.blockReason;
  if (block) return `risposta bloccata (${block})`;
  if (Array.isArray(response.candidates) && !response.candidates.length) return "nessuna risposta (nessun candidato)";
  const finish = String(response.candidates?.[0]?.finishReason ?? "");
  if (finish === "MAX_TOKENS") return "risposta troncata (spazio di uscita finito)";
  if (BLOCK_REASONS.has(finish)) return `risposta bloccata (${finish})`;
  return null;
}

export type ErrorLog = (record: Record<string, unknown>) => void;
const consoleLog: ErrorLog = (record) => console.warn(JSON.stringify({ ia_errore: record }));

export interface AIClientOptions {
  sleep?: Sleep;
  now?: () => number;
  random?: () => number;
  log?: ErrorLog;
  pace?: Pace;
}

export class AIClient {
  private readonly sleep: Sleep;
  private readonly now: () => number;
  private readonly random: () => number;
  private readonly log: ErrorLog;
  private readonly pace: Pace;
  readonly point: string;
  readonly provider: Provider;
  readonly settings: AISettings;

  constructor(point: string, provider: Provider, settings: AISettings, options: AIClientOptions = {}) {
    this.point = point;
    this.provider = provider;
    this.settings = settings;
    this.sleep = options.sleep ?? realSleep;
    this.now = options.now ?? Date.now;
    this.random = options.random ?? Math.random;
    this.log = options.log ?? consoleLog;
    this.pace = options.pace ?? paceFor(settings);
  }

  get model(): string {
    return this.settings.modelFor(this.point);
  }

  private record(model: string, fields: Record<string, unknown>) {
    this.log({ quando: new Date().toISOString(), punto: this.point, modello: model, ...fields });
  }

  /** Attesa prima del nuovo tentativo (secondi), o null se il fornitore chiede piu' del massimo. */
  private waitFor(attempt: number, error: unknown): number | null {
    const hint = retryHint(error);
    const cap = this.settings.maxWait;
    if (hint !== null) return hint + 0.5 <= cap ? hint + 0.5 : null;
    return Math.min(cap, this.settings.baseWait * 2 ** (attempt - 1)) * (0.5 + this.random() / 2);
  }

  private async call(model: string, action: () => Promise<unknown>): Promise<{ result: unknown; attempts: number }> {
    for (let attempt = 1; ; attempt++) {
      const start = this.now();
      let release: (() => void) | null = null;
      try {
        release = await this.pace.acquire(this.settings.maxWait * 1000);
        return { result: await action(), attempts: attempt };
      } catch (error) {
        const [kind, nature] = classify(error);
        const attempts = this.settings.attemptsFor(this.point);
        const limit = kind === "429 senza attesa indicata" ? Math.min(2, attempts) : attempts;
        const wait = nature === TEMPORARY && attempt < limit ? this.waitFor(attempt, error) : null;
        this.record(model, {
          tipo: kind, tentativo: attempt, durata_s: (this.now() - start) / 1000, ritentato: wait !== null,
          messaggio: String(error).slice(0, MESSAGE_LIMIT),
        });
        if (wait === null) throw new AIError(kind, this.point, model, attempt, String(error));
        await this.sleep(wait * 1000);
      } finally {
        release?.();
      }
    }
  }

  /** Come client.models.generateContent di Gemini: restituisce la risposta controllata. */
  async generateContent(request: { contents: unknown; config?: Record<string, unknown> }): Promise<GenerateResponse> {
    const model = this.model;
    const timeoutMs = this.settings.timeoutFor(this.point) * 1000;
    const config = { maxOutputTokens: this.settings.maxOutputTokens, ...(request.config ?? {}) };
    const validate = responseValidator(config);
    let contents = request.contents;
    let total = 0;
    for (const round of [1, 2]) { // la seconda volta: una sola correzione
      const { result, attempts } = await this.call(model, () => this.provider.generate({ model, contents, config, timeoutMs }));
      total += attempts;
      const response = result as GenerateResponse;
      let problem = responseProblem(response);
      let text: string | undefined;
      if (!problem && validate) {
        text = response.text ?? "";
        try {
          validate(text);
        } catch (error) {
          problem = error instanceof Error ? error.message : String(error);
        }
      }
      if (!problem) return response;
      const fixable = !/^risposta (bloccata|troncata)/.test(problem);
      this.record(model, {
        tipo: problem.split(":")[0], tentativo: total, ritentato: fixable && round === 1,
        messaggio: problem.slice(0, MESSAGE_LIMIT), ...(text !== undefined ? { risposta_grezza: text.slice(0, RAW_LIMIT) } : {}),
      });
      if (!fixable || round === 2) throw new AIInvalidResponse(problem.split(":")[0], this.point, model, total, problem);
      contents = withCorrection(contents, problem);
    }
    throw new Error("non raggiungibile");
  }

  /** Come client.models.embedContent di Gemini, con il modello dei vettori della configurazione. */
  async embedContent(request: { contents: unknown; config?: Record<string, unknown> }): Promise<unknown> {
    const model = this.settings.embeddingModel;
    const timeoutMs = this.settings.timeoutFor(EMBEDDING_POINT) * 1000;
    const { result } = await this.call(model, () => this.provider.embed({ model, contents: request.contents, config: request.config, timeoutMs }));
    return result;
  }
}

function withCorrection(contents: unknown, problem: string): unknown {
  const note = `\n\nATTENZIONE: la tua risposta precedente non era valida (${problem}). Rispondi di nuovo alla stessa ` +
    "richiesta, solo con JSON valido che rispetti esattamente lo schema.";
  if (typeof contents === "string") return contents + note;
  if (Array.isArray(contents)) return [...contents, note];
  return [contents, note];
}

/** Client per un punto di chiamata ("filtri", "domande_simili", "vettori"). */
export function aiClient(
  point: string, apiKey: string,
  { settings = new AISettings(), provider, fallbackKey, ...options }:
    AIClientOptions & { settings?: AISettings; provider?: Provider; fallbackKey?: string } = {},
): AIClient {
  if (!provider) {
    const make = PROVIDERS[settings.provider];
    if (!make) {
      throw new AIError("fornitore sconosciuto", point, "-", 0,
        `IA_FORNITORE=${settings.provider} non e' tra quelli disponibili: ${Object.keys(PROVIDERS).join(", ")}`);
    }
    provider = make(apiKey, fallbackKey);
  }
  return new AIClient(point, provider, settings, options);
}
