// Barra fissa in cima alla chat con le domande simili di Gemini. Ogni ricerca con pochi prodotti
// crea un gruppo. Si mostrano le domande che con i filtri del pannello di adesso trovano almeno un
// prodotto, dalla piu' larga (quella che ne trova di piu'): le prime VISIBLE_SIMILAR, le altre di
// riserva. Una domanda cliccata sparisce e ne entra un'altra dello stesso gruppo. Quando cambiano
// i filtri del pannello si ricontano tutte, anche quelle dei gruppi precedenti (frecce).
import type { SimilarQuestion } from "./types";

/** Domande visibili per gruppo; le altre restano di riserva. */
export const VISIBLE_SIMILAR = 6;
/** Gruppi tenuti (i piu' vecchi escono). */
export const MAX_BATCHES = 10;

export interface SimilarBatch {
  id: string;
  /** La domanda dell'utente che ha trovato pochi prodotti. */
  question: string;
  /** Con il conteggio fatto con i filtri del pannello di adesso, dalla piu' larga. */
  questions: SimilarQuestion[];
  /** Domande gia' cliccate: non si mostrano piu'. */
  used: string[];
  /** La risposta sotto cui il gruppo compare subito (prima dei prodotti). */
  messageId?: string;
  /**
   * L'utente ha superato scorrendo (in giu' o in su) la prima fila di queste domande sotto la
   * risposta: da quel momento il gruppo sta per sempre nella barra fissa in alto.
   */
  passed?: boolean;
}

const widestFirst = (questions: SimilarQuestion[]) => [...questions].sort((a, b) => b.count - a.count);

export function addBatch(batches: SimilarBatch[], batch: SimilarBatch): SimilarBatch[] {
  return [...batches, { ...batch, questions: widestFirst(batch.questions) }].slice(-MAX_BATCHES);
}

/** Domande non ancora cliccate (anche quelle che adesso trovano 0 prodotti), dalla piu' larga. */
export function remainingQuestions(batch: SimilarBatch): SimilarQuestion[] {
  return batch.questions.filter((q) => !batch.used.includes(q.label));
}

/**
 * Quelle da mostrare: non cliccate, con almeno un prodotto adesso, le prime VISIBLE_SIMILAR. Con
 * domande di piu' articoli (richiesta multipla) si alternano gli articoli, ognuno dalla sua domanda
 * piu' larga, cosi' la barra resta divisa equamente tra loro.
 */
export function visibleQuestions(batch: SimilarBatch): SimilarQuestion[] {
  const available = remainingQuestions(batch).filter((q) => q.count > 0);
  if (!available.some((q) => q.part)) return available.slice(0, VISIBLE_SIMILAR);
  const byPart = new Map<string, SimilarQuestion[]>();
  for (const q of available) {
    const key = q.part ?? "";
    byPart.set(key, [...(byPart.get(key) ?? []), q]);
  }
  const lanes = [...byPart.values()];
  const shown: SimilarQuestion[] = [];
  for (let i = 0; shown.length < VISIBLE_SIMILAR && lanes.some((lane) => lane[i]); i++) {
    for (const lane of lanes) if (lane[i] && shown.length < VISIBLE_SIMILAR) shown.push(lane[i]);
  }
  return shown;
}

/** Clic: la domanda non si mostra piu' e un'altra dello stesso gruppo prende il suo posto. */
export function markUsed(batch: SimilarBatch, label: string): SimilarBatch {
  return batch.used.includes(label) ? batch : { ...batch, used: [...batch.used, label] };
}

/** Conteggi nuovi per alcune domande di un gruppo (dopo un clic): si riordina, nessuna si perde. */
export function applyRecount(batch: SimilarBatch, recount: { label: string; count: number }[]): SimilarBatch {
  const counts = new Map(recount.map((r) => [r.label, r.count]));
  return { ...batch, questions: widestFirst(batch.questions.map((q) => (counts.has(q.label) ? { ...q, count: counts.get(q.label)! } : q))) };
}

/** Una domanda da ricontare, con il suo gruppo. */
export interface PendingQuestion { batchId: string; question: SimilarQuestion }

/** Le domande da ricontare quando cambia il pannello: tutti i gruppi, in ordine. */
export function pendingQuestions(batches: SimilarBatch[]): PendingQuestion[] {
  return batches.flatMap((batch) => remainingQuestions(batch).map((question) => ({ batchId: batch.id, question })));
}

/**
 * Conteggi nuovi (stesso ordine di ``asked``): ogni gruppo si riordina. Si abbinano per gruppo e
 * domanda, cosi' un gruppo arrivato nel frattempo non riceve numeri sbagliati.
 */
export function applyCounts(batches: SimilarBatch[], asked: PendingQuestion[], counts: number[]): SimilarBatch[] {
  const fresh = new Map(asked.map((p, i) => [`${p.batchId}\u0000${p.question.label}`, counts[i]]));
  return batches.map((batch) => ({
    ...batch,
    questions: widestFirst(batch.questions.map((q) => {
      const count = fresh.get(`${batch.id}\u0000${q.label}`);
      // Numero negativo: conteggio non riuscito, resta quello di prima (mai sparire per un errore).
      return typeof count === "number" && count >= 0 ? { ...q, count } : q;
    })),
  }));
}

/** Gruppi con almeno una domanda da mostrare adesso. */
export function liveBatches(batches: SimilarBatch[]): SimilarBatch[] {
  return batches.filter((b) => visibleQuestions(b).length > 0);
}

/**
 * Gruppi della barra fissa in alto: quelli superati scorrendo (e i vecchi senza risposta a cui
 * appartenere). Restano per sempre, anche se con i filtri di adesso nessuna domanda trova prodotti.
 */
export function barBatches(batches: SimilarBatch[]): SimilarBatch[] {
  return batches.filter((b) => b.passed || !b.messageId);
}

/** Gruppo superato scorrendo: entra nella barra (stesso oggetto se c'era gia'). */
export function markPassed(batch: SimilarBatch): SimilarBatch {
  return batch.passed ? batch : { ...batch, passed: true };
}
