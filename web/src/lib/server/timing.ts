// Tempi di ogni fase di una ricerca, per le prove (DEBUG_SIMILAR): dove va il tempo.

export interface PhaseTimer {
  /** Chiude la fase in corso (dall'ultima chiamata) con questo nome. */
  mark: (label: string) => void;
  /** Aggiunge un dettaglio misurato a parte (es. "Gemini" dentro "domande simili"). */
  detail: (phase: string, label: string, ms: number) => void;
  summary: () => string;
}

const seconds = (ms: number) => `${(ms / 1000).toFixed(1).replace(".", ",")}s`;

export function createTimer(now: () => number = () => performance.now()): PhaseTimer {
  const start = now();
  let last = start;
  const phases: { label: string; ms: number }[] = [];
  const details = new Map<string, Map<string, number>>();
  return {
    mark(label) {
      const t = now();
      phases.push({ label, ms: t - last });
      last = t;
    },
    detail(phase, label, ms) {
      const inner = details.get(phase) ?? new Map<string, number>();
      inner.set(label, (inner.get(label) ?? 0) + ms);
      details.set(phase, inner);
    },
    summary() {
      const parts = phases.map(({ label, ms }) => {
        const inner = details.get(label);
        const extra = inner?.size ? ` (${[...inner].map(([l, v]) => `${l} ${seconds(v)}`).join(", ")})` : "";
        return `${label} ${seconds(ms)}${extra}`;
      });
      return `Tempi: ${parts.join(" · ")} · totale ${seconds(now() - start)}`;
    },
  };
}
