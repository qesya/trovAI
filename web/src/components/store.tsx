"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import type { Filters, ManualFilters, ProductResult, SavedItem, SearchResponse, Suggestion } from "@/lib/types";
import { addBatch, type SimilarBatch } from "@/lib/similar-bar";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  products?: ProductResult[];
  filters?: Filters;
  debugFilters?: Filters;
  error?: boolean;
  /** Ricerca non riuscita per Gemini sovraccarico: il pulsante "Riprova" la rifa'. */
  retryQuery?: string;
  /** Pulsante "Togli i miei filtri" e la domanda a cui si riferisce. */
  suggestions?: Suggestion[];
  suggestionQuery?: string;
  /** "Vuoi vedere anche ...?" con il "Si'" (al massimo 2): solo sotto l'ultima risposta. */
  moreOffers?: SearchResponse["moreOffers"];
  /** Filtri del pannello con cui si sono contati i "Si'" (JSON): per capire se sono cambiati dopo. */
  offersPanel?: string;
}

export const DEFAULT_FILTERS: ManualFilters = {
  merchant: "Tutti",
  gender: "Tutti",
  size: "Tutte",
  maxPrice: 250,
  onSale: false,
};

interface State {
  messages: ChatMessage[];
  history: Filters[];
  wishlist: SavedItem[];
  cart: SavedItem[];
  manualFilters: ManualFilters;
  /** Gruppi di domande simili della barra fissa in alto. */
  similarBatches: SimilarBatch[];
}

const EMPTY: State = {
  messages: [],
  history: [],
  similarBatches: [],
  wishlist: [],
  cart: [],
  manualFilters: DEFAULT_FILTERS,
};

const STORAGE_KEY = "trovai-session-v1";
const MAX_MESSAGES = 10;

interface Store extends State {
  hydrated: boolean;
  drawer: "wishlist" | "cart" | null;
  setDrawer: (d: "wishlist" | "cart" | null) => void;
  addMessages: (...msgs: ChatMessage[]) => void;
  /** Cambia un messaggio gia' mostrato (prodotti aggiunti dal "Si'"). */
  updateMessage: (id: string, patch: Partial<ChatMessage>) => void;
  /** Barra delle domande simili: nuovo gruppo, oppure un gruppo cambiato (clic, conteggi nuovi). */
  addSimilarBatch: (batch: SimilarBatch) => void;
  updateSimilarBatch: (id: string, change: (batch: SimilarBatch) => SimilarBatch) => void;
  /** Tutti i gruppi insieme (conteggi nuovi quando cambiano i filtri del pannello). */
  updateSimilarBatches: (change: (batches: SimilarBatch[]) => SimilarBatch[]) => void;
  pushHistory: (f: Filters) => void;
  toggleWishlist: (item: SavedItem) => void;
  toggleCart: (item: SavedItem) => void;
  setManualFilters: (f: ManualFilters) => void;
  resetChat: () => void;
  clearSession: () => void;
}

const StoreContext = createContext<Store | null>(null);

function toggle(list: SavedItem[], item: SavedItem) {
  return list.some((i) => i.id === item.id)
    ? list.filter((i) => i.id !== item.id)
    : [...list, item];
}

export function StoreProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>(EMPTY);
  const [hydrated, setHydrated] = useState(false);
  const [drawer, setDrawer] = useState<"wishlist" | "cart" | null>(null);
  const skipSave = useRef(true);

  // I dati restano solo per la sessione del browser, come descritto nell'informativa.
  useEffect(() => {
    try {
      const raw = sessionStorage.getItem(STORAGE_KEY);
      if (raw) {
        const saved = JSON.parse(raw) as Partial<State>;
        // eslint-disable-next-line react-hooks/set-state-in-effect -- lettura una tantum da sessionStorage
        setState({ ...EMPTY, ...saved, manualFilters: { ...DEFAULT_FILTERS, ...saved.manualFilters } });
      }
    } catch {
      // sessionStorage non disponibile: si riparte vuoti
    }
    setHydrated(true);
  }, []);

  useEffect(() => {
    if (skipSave.current) {
      skipSave.current = false;
      return;
    }
    // Con fino a 198 prodotti per risposta lo spazio della sessione puo' finire: si
    // tengono allora meno conversazioni, mai a scapito di preferiti e carrello.
    for (const keep of [MAX_MESSAGES, 4, 0]) {
      try {
        sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ ...state, messages: keep ? state.messages.slice(-keep) : [] }));
        break;
      } catch {
        // spazio esaurito o storage non disponibile: si riprova con meno messaggi
      }
    }
  }, [state]);

  const addMessages = useCallback((...msgs: ChatMessage[]) => {
    setState((s) => ({ ...s, messages: [...s.messages, ...msgs].slice(-MAX_MESSAGES) }));
  }, []);

  const updateMessage = useCallback((id: string, patch: Partial<ChatMessage>) => {
    setState((s) => ({ ...s, messages: s.messages.map((m) => (m.id === id ? { ...m, ...patch } : m)) }));
  }, []);

  const addSimilarBatch = useCallback((batch: SimilarBatch) => {
    setState((s) => ({ ...s, similarBatches: addBatch(s.similarBatches ?? [], batch) }));
  }, []);

  const updateSimilarBatch = useCallback((id: string, change: (batch: SimilarBatch) => SimilarBatch) => {
    setState((s) => ({ ...s, similarBatches: (s.similarBatches ?? []).map((b) => (b.id === id ? change(b) : b)) }));
  }, []);

  const updateSimilarBatches = useCallback((change: (batches: SimilarBatch[]) => SimilarBatch[]) => {
    setState((s) => ({ ...s, similarBatches: change(s.similarBatches ?? []) }));
  }, []);

  const pushHistory = useCallback((f: Filters) => {
    setState((s) => ({ ...s, history: [...s.history, f].slice(-5) }));
  }, []);

  const store = useMemo<Store>(
    () => ({
      ...state,
      hydrated,
      drawer,
      setDrawer,
      addMessages,
      updateMessage,
      addSimilarBatch,
      updateSimilarBatch,
      updateSimilarBatches,
      pushHistory,
      toggleWishlist: (item) => setState((s) => ({ ...s, wishlist: toggle(s.wishlist, item) })),
      toggleCart: (item) => setState((s) => ({ ...s, cart: toggle(s.cart, item) })),
      setManualFilters: (manualFilters) => setState((s) => ({ ...s, manualFilters })),
      resetChat: () => setState((s) => ({ ...s, messages: [], history: [], similarBatches: [] })),
      clearSession: () => {
        try {
          sessionStorage.removeItem(STORAGE_KEY);
        } catch {
          // ignorato
        }
        setState(EMPTY);
      },
    }),
    [state, hydrated, drawer, addMessages, updateMessage, addSimilarBatch, updateSimilarBatch, updateSimilarBatches, pushHistory],
  );

  return <StoreContext.Provider value={store}>{children}</StoreContext.Provider>;
}

export function useStore(): Store {
  const ctx = useContext(StoreContext);
  if (!ctx) throw new Error("useStore deve essere usato dentro StoreProvider");
  return ctx;
}
