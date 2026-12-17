"use client";

import { useDialogFocus } from "@/lib/use-dialog-focus";
import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import {
  AFFILIATE_DISCLOSURE,
  AFFILIATE_DISCLOSURE_TITLE,
  AI_DISCLOSURE,
  MERCHANT_DISCLOSURE,
  RANKING_DISCLOSURE,
} from "@/lib/disclosures";
import type { SearchResponse, SimilarQuestion, Suggestion } from "@/lib/types";
import { FiltersPanel, FiltersToggle, SessionActions } from "./FiltersPanel";
import { CloseIcon, InfoIcon, SendIcon, SlidersIcon, SparkIcon } from "./icons";
import { ProductCard } from "./ProductCard";
import { allLabel, moreLabel, nextVisible, PAGE_SIZE } from "@/lib/paging";
import { BUSY_FINAL, BUSY_STATUS, withBusyRetry } from "@/lib/busy-retry";
import { DEFAULT_FILTERS, useStore, type ChatMessage } from "./store";
import { appendNewProducts, appendedNote } from "@/lib/append-products";
import {
  applyCounts, applyRecount, barBatches, liveBatches, markPassed, markUsed, pendingQuestions, remainingQuestions,
  visibleQuestions,
  type SimilarBatch,
} from "@/lib/similar-bar";

const SUGGESTIONS = [
  "Una felpa Nike che non sia nera",
  "Sneakers bianche sotto i 100€",
  "Qualcosa di sportivo in saldo",
  "Una giacca e delle scarpe nere",
];

const MAX_QUERY = 500;

const uid = () => Math.random().toString(36).slice(2, 10);

function ProductGrid({ message }: { message: ChatMessage }) {
  const [visible, setVisible] = useState(PAGE_SIZE);
  const products = message.products ?? [];
  if (!products.length) return null;
  const shown = products.slice(0, visible);
  const more = moreLabel(shown.length, products.length);
  const all = allLabel(shown.length, products.length);
  const buttonClass =
    "rounded-full border border-line bg-white px-6 py-2.5 text-sm font-medium text-wine transition hover:bg-blush";

  return (
    <div className="mt-4">
      <p className="mb-3 text-sm text-muted">
        Mostrati <strong className="text-ink">{shown.length}</strong> di {products.length} prodotti,
        ordinati per pertinenza
      </p>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {shown.map((p, i) => (
          <Fragment key={p.id}>
            {p.section && (
              <p className="col-span-full mt-2 rounded-2xl border border-line bg-blush px-4 py-3 text-sm text-ink">
                {p.section}
              </p>
            )}
            <ProductCard product={p} index={i} />
          </Fragment>
        ))}
      </div>
      {more && (
        <div className="mt-5 flex flex-wrap justify-center gap-3">
          <button type="button" onClick={() => setVisible((v) => nextVisible(v, products.length))} className={buttonClass}>
            {more}
          </button>
          {all && (
            <button type="button" onClick={() => setVisible(products.length)} className={buttonClass}>
              {all}
            </button>
          )}
        </div>
      )}
    </div>
  );
}


/**
 * Domande simili di Gemini subito dopo la domanda dell'utente, prima dei prodotti. Quando l'utente
 * scorre oltre, le stesse domande passano nella barra fissa in alto.
 */
function InlineSimilar({ batches, onPick, disabled }: {
  batches: SimilarBatch[]; onPick: (batch: SimilarBatch, question: SimilarQuestion) => void; disabled: boolean;
}) {
  const shown = batches.filter((b) => visibleQuestions(b).length);
  if (!shown.length) return null;
  return (
    <div className="mb-4 ml-11 space-y-3">
      {shown.map((batch) => (
        <div key={batch.id}>
          <p className="text-sm font-medium text-wine-dark">Domande simili a «{batch.question}»</p>
          <div className="mt-2 flex flex-wrap gap-2">
            {visibleQuestions(batch).map((question, i) => (
              // La prima domanda (prima fila): superata scorrendo, il gruppo entra nella barra in alto.
              <SimilarButton key={question.label} question={question} disabled={disabled}
                anchorFor={i === 0 ? batch.id : undefined} onClick={() => onPick(batch, question)} />
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

/** Domande simili in preparazione (arrivano dopo i prodotti). */
function SimilarLoading() {
  return (
    <div className="mb-4 ml-11 flex items-center gap-2 text-sm text-muted" role="status">
      <SparkIcon width={14} height={14} className="animate-spin [animation-duration:2.5s] text-wine-dark" />
      Preparo altre domande simili…
    </div>
  );
}

function SimilarButton({ question, disabled, onClick, anchorFor }: {
  question: SimilarQuestion; disabled: boolean; onClick: () => void;
  /** Prima domanda di un gruppo sotto la risposta: la pagina guarda quando viene superata. */
  anchorFor?: string;
}) {
  return (
    <button
      data-similar-anchor={anchorFor}
      type="button"
      disabled={disabled}
      onClick={onClick}
      className="shrink-0 rounded-full border border-line bg-white px-4 py-2 text-sm text-ink transition hover:border-wine hover:text-wine disabled:opacity-60"
    >
      {question.label}
      <span className="ml-1.5 text-xs text-muted">
        {question.count >= 198 ? "198+" : question.count} {question.count === 1 ? "articolo" : "articoli"}
      </span>
    </button>
  );
}

function Message({ message, onRetry, onSuggestion, onMore, showOffers, similar }: {
  message: ChatMessage; onRetry: (query: string) => void; onSuggestion: (query: string, suggestion: Suggestion) => void;
  onMore: (message: ChatMessage, index: number) => void;
  /** I "Vuoi vedere anche ...?" compaiono solo sotto l'ultima risposta. */
  showOffers: boolean;
  /** Domande simili di questa risposta, in cima. */
  similar?: React.ReactNode;
}) {
  if (message.role === "user") {
    return (
      <div className="animate-rise flex justify-end">
        <p className="max-w-[85%] rounded-3xl rounded-br-md bg-wine px-4 py-2.5 text-cream">
          {message.content}
        </p>
      </div>
    );
  }
  return (
    <div className="animate-rise">
      {similar}
      <div className="flex items-start gap-3">
        <span className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-full bg-peach text-wine-dark">
          <SparkIcon width={16} height={16} />
        </span>
        <p
          className={`rounded-3xl rounded-tl-md px-4 py-2.5 ${
            message.error ? "bg-red-50 text-red-900" : "bg-white text-ink ring-1 ring-line/70"
          }`}
        >
          {message.content}
        </p>
      </div>
      {message.retryQuery && (
        <button
          type="button"
          onClick={() => onRetry(message.retryQuery as string)}
          className="ml-11 mt-3 rounded-full border border-line bg-white px-5 py-2 text-sm font-medium text-wine transition hover:bg-blush"
        >
          Riprova
        </button>
      )}
      {message.suggestions?.length && message.suggestionQuery ? (
        <div className="ml-11 mt-3 flex flex-wrap gap-2">
          {message.suggestions.map((suggestion) => (
            <button
              key={suggestion.label}
              type="button"
              onClick={() => onSuggestion(message.suggestionQuery as string, suggestion)}
              className="rounded-full border border-line bg-white px-5 py-2 text-sm font-medium text-wine transition hover:bg-blush"
            >
              {suggestion.label}
            </button>
          ))}
        </div>
      ) : null}
      {message.debugFilters && (
        <details className="ml-11 mt-2 text-xs text-muted">
          <summary className="cursor-pointer">Parametri IA (debug)</summary>
          <pre className="mt-1 overflow-x-auto rounded-lg bg-white p-3 ring-1 ring-line/70">
            {JSON.stringify(message.debugFilters, null, 2)}
          </pre>
        </details>
      )}
      <ProductGrid message={message} />
      {showOffers && message.moreOffers?.length ? (
        <div className="ml-11 mt-5 space-y-3">
          {message.moreOffers.map((offer, index) => (
            <div key={offer.question} className="flex flex-wrap items-center gap-3">
              <p className="text-sm font-medium text-wine-dark">
                {offer.question}
                <span className="ml-1.5 text-xs font-normal text-muted">
                  (+{offer.count >= 198 ? "198" : offer.count} {offer.count === 1 ? "articolo" : "articoli"})
                </span>
              </p>
              <button
                type="button"
                onClick={() => onMore(message, index)}
                className="rounded-full border border-line bg-white px-5 py-2 text-sm font-medium text-wine transition hover:bg-blush"
              >
                Sì
              </button>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

/**
 * Barra fissa in cima alla chat: le domande simili di Gemini dell'ultimo gruppo (dalla piu' larga),
 * sempre visibili. Una domanda cliccata sparisce e ne entra una di riserva dello stesso gruppo; con
 * le frecce si passa ai gruppi delle domande precedenti che avevano trovato pochi prodotti.
 */
function SimilarBar({ batches, onPick, disabled }: {
  /** Gruppi superati scorrendo (barBatches): la barra, una volta comparsa, resta per sempre. */
  batches: SimilarBatch[]; onPick: (batch: SimilarBatch, question: SimilarQuestion) => void; disabled: boolean;
}) {
  const ids = batches.map((b) => b.id).join("|");
  const [index, setIndex] = useState(batches.length - 1);
  const [seen, setSeen] = useState(ids);
  // Un gruppo appena entrato (scorrendo in giu' o in su): si mostra subito quello.
  if (ids !== seen) {
    const before = new Set(seen.split("|"));
    const added = batches.findIndex((b) => !before.has(b.id));
    setSeen(ids);
    if (added >= 0) setIndex(added);
  }
  if (!batches.length) return null;
  const current = Math.min(Math.max(index, 0), batches.length - 1);
  const batch = batches[current];
  const questions = visibleQuestions(batch);
  const arrow = "grid size-8 shrink-0 place-items-center rounded-full border border-line bg-white text-wine transition hover:bg-blush disabled:opacity-30";
  return (
    <div className="sticky top-16 z-20 -mx-1 border-b border-line/70 bg-cream/95 px-1 py-3 backdrop-blur-md">
      <div className="flex items-center gap-2">
        <button type="button" className={arrow} aria-label="Domande simili precedenti"
          disabled={current === 0} onClick={() => setIndex(current - 1)}>‹</button>
        <p className="min-w-0 flex-1 truncate text-sm font-medium text-wine-dark">
          Domande simili a «{batch.question}»
          {batches.length > 1 && <span className="ml-2 text-xs font-normal text-muted">{current + 1} di {batches.length}</span>}
        </p>
        <button type="button" className={arrow} aria-label="Domande simili successive"
          disabled={current === batches.length - 1} onClick={() => setIndex(current + 1)}>›</button>
      </div>
      <div className="mt-2 flex gap-2 overflow-x-auto pb-1">
        {questions.length ? questions.map((question) => (
          <SimilarButton key={question.label} question={question} disabled={disabled}
            onClick={() => onPick(batch, question)} />
        )) : (
          <p className="py-2 text-sm text-muted">Con i filtri di adesso nessuna di queste domande trova prodotti.</p>
        )}
      </div>
    </div>
  );
}

function Disclosure() {
  return (
    <div className="rounded-2xl border border-peach/60 bg-peach-soft/70 p-4 text-sm leading-relaxed text-wine-dark">
      <p>
        <strong>{AFFILIATE_DISCLOSURE_TITLE}:</strong> {AFFILIATE_DISCLOSURE} {RANKING_DISCLOSURE}
      </p>
      <details className="mt-2 group">
        <summary className="inline-flex cursor-pointer items-center gap-1 font-medium text-wine hover:underline">
          <InfoIcon width={15} height={15} /> Come vengono ordinati i risultati
        </summary>
        <div className="mt-2 space-y-1.5 text-wine-dark/90">
          <p>
            Il punteggio considera marca, categoria, colore, materiale, taglia, genere, negozio e parole
            chiave. Prezzo e disponibilità sono filtri, non informazioni generate dal modello.
          </p>
          <p>{AI_DISCLOSURE}</p>
          <p>{MERCHANT_DISCLOSURE}</p>
        </div>
      </details>
    </div>
  );
}

export function ShoppingChat({
  merchants,
  sizes,
  offerCount,
}: {
  merchants: string[];
  sizes: string[];
  offerCount: number;
}) {
  const {
    messages, history, manualFilters, setManualFilters, addMessages, updateMessage, pushHistory, hydrated,
    similarBatches, addSimilarBatch, updateSimilarBatch, updateSimilarBatches,
  } = useStore();
  const batches = liveBatches(similarBatches ?? []);

  // Filtri del pannello cambiati: si ricontano tutte le domande simili di tutti i gruppi (nessuna
  // chiamata a Gemini). Mezzo secondo dopo l'ultimo cambio, per non contare a ogni scatto.
  const panelKey = JSON.stringify(manualFilters);
  const countedKey = useRef<string | null>(null);
  // Il pannello dell'ultima richiesta partita: una risposta arrivata tardi, di un pannello gia'
  // cambiato, si ignora (altrimenti la barra mostrerebbe i numeri di filtri vecchi).
  const latestAsked = useRef<string | null>(null);
  // Conteggio non riuscito (rete, database lento, troppe richieste): si riprova da soli.
  const [countRetry, setCountRetry] = useState(0);
  useEffect(() => {
    if (!hydrated) return;
    if (countedKey.current === null) {
      countedKey.current = panelKey;
      return;
    }
    if (countedKey.current === panelKey) return;
    const questions = pendingQuestions(similarBatches ?? []);
    if (!questions.length) {
      countedKey.current = panelKey;
      return;
    }
    let retry: ReturnType<typeof setTimeout> | undefined;
    const timer = setTimeout(async () => {
      latestAsked.current = panelKey;
      const again = () => {
        retry = setTimeout(() => setCountRetry((n) => n + 1), 2000);
      };
      try {
        const res = await fetch("/api/similar-counts", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            manualFilters: JSON.parse(panelKey),
            questions: questions.map(({ question }) => ({ label: question.label, filters: question.filters })),
          }),
        });
        const data = (await res.json().catch(() => ({}))) as { counts?: number[] };
        if (latestAsked.current !== panelKey) return; // pannello cambiato nel frattempo
        if (!res.ok || !Array.isArray(data.counts)) {
          again();
          return;
        }
        countedKey.current = panelKey;
        const counts = data.counts;
        updateSimilarBatches((all) => applyCounts(all, questions, counts));
      } catch {
        // rete assente: la barra resta com'era, e si riprova
        if (latestAsked.current === panelKey) again();
      }
    }, 500);
    return () => {
      clearTimeout(timer);
      if (retry) clearTimeout(retry);
    };
  }, [panelKey, hydrated, similarBatches, updateSimilarBatches, countRetry]);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  // Risposte di cui si stanno preparando le domande simili (arrivano dopo i prodotti).
  const [pendingSimilar, setPendingSimilar] = useState<string[]>([]);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const filtersPanel = useRef<HTMLDivElement>(null);
  const closeFilters = useCallback(() => setFiltersOpen(false), [setFiltersOpen]);
  useDialogFocus(filtersPanel, filtersOpen, closeFilters);
  const endRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const lastUserMsg = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (loading) endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
    else if (messages.length) lastUserMsg.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [messages.length, loading]);

  // "Togli i miei filtri": la stessa domanda senza i filtri del pannello, che si azzerano anche
  // nel pannello.
  function searchWith(query: string, suggestion: Suggestion) {
    if (loading) return;
    if (suggestion.clearManual) setManualFilters(DEFAULT_FILTERS);
    void search(query, false, {
      label: suggestion.label,
      manual: suggestion.clearManual ? DEFAULT_FILTERS : manualFilters,
    });
  }

  // "Si'" alle altre tonalita': i filtri sono gia' pronti (nessuna chiamata a Gemini); i prodotti
  // nuovi vanno sotto quelli della stessa risposta, senza doppioni.
  async function showMore(message: ChatMessage, index: number) {
    const offer = message.moreOffers?.[index];
    if (!offer || loading) return;
    setLoading(true);
    try {
      const res = await fetch("/api/search", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          query: offer.question, history, manualFilters, similar: { filters: offer.filters, append: true },
        }),
      });
      const data = (await res.json().catch(() => ({}))) as Partial<SearchResponse>;
      if (!res.ok || !data.products) throw new Error(String(res.status));
      const merged = appendNewProducts(message.products ?? [], data.products);
      // I "Si'" si contano una volta sola, con il pannello di quel momento: se poi l'utente ha cambiato
      // il pannello e la proposta non aggiunge piu' niente, glielo si dice.
      const panelChanged = Boolean(message.offersPanel) && message.offersPanel !== JSON.stringify(manualFilters);
      const note = appendedNote(merged.added, { panelChanged, before: offer.count });
      updateMessage(message.id, {
        products: merged.products, content: `${message.content} ${note}`,
        // Il "Si'" usato sparisce, l'altro resta.
        moreOffers: message.moreOffers?.filter((_, i) => i !== index),
      });
    } catch {
      addMessages({ id: uid(), role: "assistant", content: "Non sono riuscito ad aggiungere gli altri articoli. Riprova tra poco.", error: true });
    } finally {
      setLoading(false);
    }
  }

  // Domanda simile dalla barra: i filtri li ha gia' preparati Gemini, il sito non lo richiama. La
  // domanda sparisce dalla barra (entra una di riserva) e il server riconta le altre del gruppo.
  function searchSimilar(batch: SimilarBatch, question: SimilarQuestion) {
    if (loading) return;
    updateSimilarBatch(batch.id, (b) => markUsed(b, question.label));
    const others = remainingQuestions(batch).filter((q) => q.label !== question.label);
    void search(question.label, false, { similar: question, others, batchId: batch.id });
  }

  async function loadSimilar(
    messageId: string, query: string, request: NonNullable<SearchResponse["similarPending"]>,
    manual: typeof manualFilters, answer: { message: string; suggestions: Suggestion[] },
  ) {
    setPendingSimilar((ids) => [...ids, messageId]);
    try {
      const res = await fetch("/api/similar", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query, history, manualFilters: manual, request }),
      });
      if (!res.ok) return;
      const body = (await res.json().catch(() => ({}))) as {
        similarGroups?: NonNullable<SearchResponse["similarGroups"]>; note?: string; suggestions?: Suggestion[];
      };
      for (const group of body.similarGroups ?? []) {
        addSimilarBatch({ id: uid(), question: group.question, questions: group.questions, used: [], messageId });
      }
      // Il messaggio della risposta: la frase sulle domande simili e, se serve, "Togli i miei filtri".
      const extra = (body.suggestions ?? []).filter((s) => !answer.suggestions.some((a) => a.label === s.label));
      if (body.note || extra.length) {
        updateMessage(messageId, {
          ...(body.note ? { content: `${answer.message} ${body.note}` } : {}),
          ...(extra.length ? { suggestions: [...answer.suggestions, ...extra], suggestionQuery: query } : {}),
        });
      }
    } catch {
      // Domande simili non arrivate: i prodotti l'utente li ha gia', nessun errore da mostrare.
    } finally {
      setPendingSimilar((ids) => ids.filter((id) => id !== messageId));
    }
  }

  async function search(raw: string, repeat = false,
    options: {
      label?: string; manual?: typeof manualFilters; similar?: SimilarQuestion; others?: SimilarQuestion[]; batchId?: string;
    } = {}) {
    const query = raw.trim();
    if (!query || loading) return;
    setInput("");
    if (!repeat) addMessages({ id: uid(), role: "user", content: options.label ?? query });
    setLoading(true);
    try {
      type Reply = Partial<SearchResponse> & { error?: string; status: number; ok: boolean };
      const request = async (): Promise<Reply> => {
        const res = await fetch("/api/search", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            query, history, manualFilters: options.manual ?? manualFilters,
            ...(options.similar ? {
              similar: {
                filters: options.similar.filters,
                // Filtri della domanda di partenza che questa non cambia: il server li usa per ordinare.
                ...(options.similar.prefer?.length ? { prefer: options.similar.prefer } : {}),
                // Le altre domande: il server le riconta e ripropone solo quelle con prodotti.
                others: (options.others ?? []).map((o) => ({ label: o.label, filters: o.filters })),
              },
            } : {}),
          }),
        });
        const body = (await res.json().catch(() => ({}))) as Partial<SearchResponse> & { error?: string };
        return { ...body, status: res.status, ok: res.ok };
      };
      // Gemini sovraccarico: si riprova da soli, avvisando l'utente.
      const data = await withBusyRetry(request, undefined, () => setBusy(true));
      if (data.retry) {
        addMessages({ id: uid(), role: "assistant", content: BUSY_FINAL, retryQuery: query });
        return;
      }
      if (!data.ok || !data.message || !data.filters) {
        addMessages({
          id: uid(),
          role: "assistant",
          content: data.error ?? `Il servizio non risponde correttamente (errore ${data.status}). Riprova tra poco.`,
          error: true,
        });
        return;
      }
      const answerId = uid();
      addMessages({
        id: answerId,
        role: "assistant",
        content: data.message,
        products: data.products,
        filters: data.filters,
        debugFilters: data.debugFilters,
        suggestions: data.suggestions,
        suggestionQuery: data.suggestions?.length ? query : undefined,
        moreOffers: data.moreOffers,
        offersPanel: data.moreOffers?.length ? JSON.stringify(options.manual ?? manualFilters) : undefined,
      });
      pushHistory(data.filters);
      // Pochi prodotti: le domande simili arrivano dopo, con una seconda richiesta. I prodotti si
      // vedono subito; sotto la domanda "Preparo altre domande simili..." finche' non arrivano.
      if (data.similarPending) {
        void loadSimilar(answerId, query, data.similarPending, options.manual ?? manualFilters, {
          message: data.message, suggestions: data.suggestions ?? [],
        });
      }
      // Pochi prodotti (per la domanda o per una sua parte): un gruppo nuovo di domande simili nella
      // barra in alto per ognuna. Un gruppo con tutte le domande a 0 (pannello) resta nascosto
      // finche' il pannello non cambia.
      for (const group of data.similarGroups ?? []) {
        addSimilarBatch({ id: uid(), question: group.question, questions: group.questions, used: [], messageId: answerId });
      }
      // Domanda simile cliccata: conteggi nuovi per le altre del suo gruppo.
      const recount = data.recount;
      if (options.batchId && recount?.length) updateSimilarBatch(options.batchId, (b) => applyRecount(b, recount));
    } catch {
      addMessages({
        id: uid(),
        role: "assistant",
        content: "Connessione non riuscita. Controlla la rete e riprova.",
        error: true,
      });
    } finally {
      setLoading(false);
      setBusy(false);
      inputRef.current?.focus();
    }
  }

  const lastUserIndex = messages.findLastIndex((m) => m.role === "user");
  // Ogni gruppo di domande simili sta sotto la sua risposta. Appena l'utente ne supera scorrendo la
  // prima fila (in giu' o in su), il gruppo entra nella barra fissa in alto e ci resta per sempre.
  const seenAnchors = useRef(new Set<string>());
  const anchorsKey = (similarBatches ?? []).filter((b) => !b.passed).map((b) => b.id).join("|");
  useEffect(() => {
    if (!anchorsKey) return;
    const observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        const id = (entry.target as HTMLElement).dataset.similarAnchor;
        if (!id) continue;
        if (entry.isIntersecting) {
          seenAnchors.current.add(id);
          continue;
        }
        // Fuori vista: superata se l'aveva gia' vista (in giu' o in su) o se sta sopra lo schermo.
        const above = entry.boundingClientRect.top < (entry.rootBounds?.top ?? 0) + 1;
        if (seenAnchors.current.has(id) || above) updateSimilarBatch(id, markPassed);
      }
    }, { rootMargin: "-64px 0px 0px 0px" });
    const pending = new Set(anchorsKey.split("|"));
    document.querySelectorAll<HTMLElement>("[data-similar-anchor]").forEach((node) => {
      if (pending.has(node.dataset.similarAnchor ?? "")) observer.observe(node);
    });
    return () => observer.disconnect();
  }, [anchorsKey, messages.length, batches.length, updateSimilarBatch]);
  const pinned = barBatches(similarBatches ?? []);
  const empty = hydrated && messages.length === 0;

  return (
    <div className="mx-auto flex max-w-7xl gap-8 px-4 sm:px-6">
      <aside className="sticky top-24 hidden h-fit w-72 shrink-0 space-y-6 py-8 lg:block">
        {/* Un solo pulsante "Filtri": si apre, si sceglie, "Salva i filtri" e si richiude. */}
        <FiltersToggle merchants={merchants} sizes={sizes} />
        <SessionActions />
      </aside>

      <div className="flex min-h-[calc(100dvh-4rem)] min-w-0 flex-1 flex-col">
        {empty ? (
          <section className="flex flex-col items-center py-12 text-center sm:py-20">
            <span className="rounded-full bg-peach-soft px-3 py-1 text-xs font-medium text-wine">
              {Number(offerCount).toLocaleString("it-IT")} offerte nel catalogo
            </span>
            <h1 className="mt-5 max-w-2xl font-display text-4xl font-semibold leading-tight tracking-tight text-wine sm:text-5xl">
              Descrivi cosa cerchi, <span className="italic text-wine-dark/80">come lo diresti a un amico.</span>
            </h1>
            <p className="mt-4 max-w-xl text-muted">
              Trova prodotti usando il linguaggio naturale e confronta le opzioni prima di acquistare sul
              sito del negozio.
            </p>
            <div className="mt-8 flex max-w-2xl flex-wrap justify-center gap-2">
              {SUGGESTIONS.map((s) => (
                <button
                  key={s}
                  type="button"
                  onClick={() => search(s)}
                  className="rounded-full border border-line bg-white px-4 py-2 text-sm text-ink transition hover:border-wine hover:text-wine"
                >
                  {s}
                </button>
              ))}
            </div>
            <div className="mt-10 w-full max-w-2xl text-left">
              <Disclosure />
            </div>
          </section>
        ) : (
          <div className="flex-1 space-y-6 pb-8">
            <SimilarBar batches={pinned} onPick={searchSimilar} disabled={loading} />
            <div className={batches.length ? "pt-2" : "pt-8"}><Disclosure /></div>
            {messages.map((m, i) => (
              <div key={m.id} ref={i === lastUserIndex ? lastUserMsg : undefined} className={batches.length ? "scroll-mt-48" : "scroll-mt-24"}>
                <Message message={m} onRetry={(q) => search(q, true)} onSuggestion={searchWith} onMore={showMore}
                  showOffers={m.role === "assistant" && !m.error}
                  similar={m.role === "assistant" ? (
                    <>
                      {pendingSimilar.includes(m.id) && <SimilarLoading />}
                      <InlineSimilar batches={batches.filter((b) => b.messageId === m.id)} onPick={searchSimilar}
                        disabled={loading} />
                    </>
                  ) : null} />
              </div>
            ))}
            {loading && (
              <div className="flex items-center gap-3 text-sm text-muted" role="status">
                <span className="grid size-8 place-items-center rounded-full bg-peach text-wine-dark">
                  <SparkIcon width={16} height={16} className="animate-spin [animation-duration:2.5s]" />
                </span>
                {busy ? BUSY_STATUS : "Analisi della richiesta e ricerca nel catalogo…"}
              </div>
            )}
            <div ref={endRef} />
          </div>
        )}

        <form
          onSubmit={(e) => {
            e.preventDefault();
            search(input);
          }}
          className="sticky bottom-0 bg-gradient-to-t from-cream via-cream to-cream/0 pb-4 pt-6"
        >
          <div className="search-composer flex items-end gap-2 rounded-3xl border border-line bg-white p-2 shadow-lg shadow-wine/5 focus-within:border-wine">
            <button
              type="button"
              onClick={() => setFiltersOpen(true)}
              aria-label="Filtri rapidi"
              className="grid size-10 shrink-0 place-items-center rounded-full text-wine hover:bg-blush lg:hidden"
            >
              <SlidersIcon />
            </button>
            <textarea
              ref={inputRef}
              rows={1}
              value={input}
              maxLength={MAX_QUERY}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  search(input);
                }
              }}
              placeholder="Cosa stai cercando? Es. “una felpa Nike che non sia nera”"
              aria-label="Cosa stai cercando?"
              className="max-h-40 min-h-10 flex-1 resize-none bg-transparent px-2 py-2 text-ink outline-none placeholder:text-muted/70 [field-sizing:content]"
            />
            <button
              type="submit"
              disabled={!input.trim() || loading}
              aria-label="Cerca"
              className="grid size-10 shrink-0 place-items-center rounded-full bg-wine text-cream transition hover:bg-wine-dark disabled:bg-line disabled:text-white"
            >
              <SendIcon />
            </button>
          </div>
          <p className="mt-2 text-center text-[11px] text-muted">
            Non inserire dati personali o di pagamento. {input.length > 400 && `${input.length}/${MAX_QUERY}`}
          </p>
        </form>
      </div>

      {filtersOpen && (
        <div className="fixed inset-0 z-50 lg:hidden" role="dialog" aria-modal="true" aria-label="Filtri rapidi">
          <button
            type="button"
            aria-label="Chiudi"
            tabIndex={-1}
            className="absolute inset-0 bg-wine-dark/30"
            onClick={() => setFiltersOpen(false)}
          />
          <div ref={filtersPanel} tabIndex={-1} className="animate-rise absolute inset-x-0 bottom-0 max-h-[85dvh] overflow-y-auto rounded-t-3xl bg-cream p-5">
            <div className="mb-2 flex justify-end">
              <button
                type="button"
                onClick={() => setFiltersOpen(false)}
                aria-label="Chiudi filtri"
                className="grid size-9 place-items-center rounded-full hover:bg-blush"
              >
                <CloseIcon />
              </button>
            </div>
            <FiltersPanel merchants={merchants} sizes={sizes} onDone={() => setFiltersOpen(false)} />
            <div className="mt-6 border-t border-line/70 pt-5"><SessionActions /></div>
          </div>
        </div>
      )}
    </div>
  );
}
