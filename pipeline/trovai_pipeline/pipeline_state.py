"""Stato della pipeline per prodotto e per passaggio (Fase 0, passo 0.3).

Ogni passaggio che chiama l'IA (foto, vettori del testo, caratteristiche, facce, occasioni) scrive
qui, per ogni prodotto o offerta, se e' ``fatto`` o ``fallito``, con tentativi, ultimo errore, tipo
di errore, modello e versione del prompt. Cosi':

- nessun prodotto si perde in silenzio: ogni prodotto e' "fatto" oppure ha il suo motivo;
- dopo ``PIPELINE_TENTATIVI_PRODOTTO`` tentativi falliti (predefinito 3) un prodotto passa in
  ``da_rivedere`` e le esecuzioni normali lo saltano, cosi' la pipeline prosegue;
- con ``--solo-falliti`` si rilanciano solo i prodotti falliti o da rivedere;
- a fine esecuzione ``summary`` dice fatti, falliti per tipo di errore e da rivedere.

La pulizia del feed ha gia' la sua tabella (``feed_ai_jobs``): il riepilogo la legge, non la copia.
"""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

DONE, FAILED, REVIEW = "fatto", "fallito", "da_rivedere"
DEFAULT_MAX_ATTEMPTS = 3
ERROR_LIMIT = 500

STEP_LABELS = {
    "foto": "foto (vettori e tag visivi)",
    "testi": "vettori del testo",
    "caratteristiche": "caratteristiche e grafiche",
    "facce": "facce e stili",
    "occasioni": "occasioni",
}

# Modo dell'esecuzione in corso (lo imposta la riga di comando una volta sola).
_only_failed = False


def set_only_failed(value: bool) -> None:
    """``--solo-falliti``: i passaggi trattano solo i prodotti falliti o da rivedere."""
    global _only_failed
    _only_failed = bool(value)


def only_failed() -> bool:
    return _only_failed


def max_attempts(secrets: Mapping[str, Any] | None = None) -> int:
    if secrets is None:
        from trovai_pipeline.config import load_secrets

        secrets = load_secrets()
    try:
        return max(1, int(str(secrets.get("PIPELINE_TENTATIVI_PRODOTTO", "") or DEFAULT_MAX_ATTEMPTS)))
    except ValueError:
        return DEFAULT_MAX_ATTEMPTS


def ensure_state_schema(conn) -> None:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS pipeline_step_state (
            step TEXT NOT NULL,
            item TEXT NOT NULL,
            status TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            error_kind TEXT,
            model TEXT,
            prompt_version TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (step, item)
        )
    """)


def error_kind(error: BaseException | str) -> str:
    """Tipo di errore: quello del client unico se c'e', altrimenti la classe dell'errore."""
    from trovai_pipeline.ai_client import AIError, classify

    if isinstance(error, AIError):
        return error.kind
    if isinstance(error, str):
        return error
    kind, _ = classify(error)
    return kind if not kind.startswith("errore ") else type(error).__name__


@dataclass
class StepState:
    """Registro di un passaggio: ``done``/``failed`` per prodotto, ``selects`` per sapere se trattarlo.

    Scrive nella transazione in corso: il chiamante salva (commit) come fa gia' per i dati."""

    conn: Any
    step: str
    model: str | None = None
    prompt_version: str | None = None
    attempts_limit: int = DEFAULT_MAX_ATTEMPTS
    _known: dict[str, tuple[str, int]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        ensure_state_schema(self.conn)
        rows = self.conn.execute("SELECT item, status, attempts FROM pipeline_step_state WHERE step = ?",
                                 (self.step,)).fetchall()
        self._known = {str(item): (status, int(attempts)) for item, status, attempts in rows}

    def selects(self, item: Any) -> bool:
        """Da trattare in questa esecuzione? Normale: tutti tranne i "da rivedere".
        Con --solo-falliti: solo i falliti e i da rivedere."""
        status = self._known.get(str(item), ("", 0))[0]
        if _only_failed:
            return status in (FAILED, REVIEW)
        return status != REVIEW

    def done(self, items: Iterable[Any]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        values = [str(item) for item in dict.fromkeys(items)]
        self.conn.executemany("""
            INSERT INTO pipeline_step_state (step, item, status, attempts, last_error, error_kind, model,
                                             prompt_version, updated_at)
            VALUES (?, ?, ?, 0, NULL, NULL, ?, ?, ?)
            ON CONFLICT (step, item) DO UPDATE SET status = excluded.status, attempts = 0, last_error = NULL,
                error_kind = NULL, model = excluded.model, prompt_version = excluded.prompt_version,
                updated_at = excluded.updated_at
        """, [(self.step, item, DONE, self.model, self.prompt_version, now) for item in values])
        for item in values:
            self._known[item] = (DONE, 0)

    def failed(self, items: Iterable[Any], error: BaseException | str) -> list[str]:
        """Segna i prodotti come falliti; restituisce quelli appena passati in "da rivedere"."""
        now = datetime.now(timezone.utc).isoformat()
        kind = error_kind(error)
        message = str(error)[:ERROR_LIMIT]
        to_review = []
        rows = []
        for item in (str(value) for value in dict.fromkeys(items)):
            attempts = self._known.get(item, ("", 0))[1] + 1
            status = REVIEW if attempts >= self.attempts_limit else FAILED
            if status == REVIEW and self._known.get(item, ("",))[0] != REVIEW:
                to_review.append(item)
            self._known[item] = (status, attempts)
            rows.append((self.step, item, status, attempts, message, kind, self.model, self.prompt_version, now))
        self.conn.executemany("""
            INSERT INTO pipeline_step_state (step, item, status, attempts, last_error, error_kind, model,
                                             prompt_version, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (step, item) DO UPDATE SET status = excluded.status, attempts = excluded.attempts,
                last_error = excluded.last_error, error_kind = excluded.error_kind, model = excluded.model,
                prompt_version = excluded.prompt_version, updated_at = excluded.updated_at
        """, rows)
        if to_review:
            print(f"DA RIVEDERE ({STEP_LABELS.get(self.step, self.step)}): {', '.join(to_review[:10])}"
                  f"{' ...' if len(to_review) > 10 else ''} dopo {self.attempts_limit} tentativi falliti "
                  f"({kind}). La pipeline prosegue; si rilanciano con --solo-falliti.")
        return to_review


def step_state(conn, step: str, *, model: str | None = None, prompt_version: str | None = None) -> StepState:
    return StepState(conn, step, model=model, prompt_version=prompt_version, attempts_limit=max_attempts())


def items_to_redo(conn) -> dict[str, int]:
    """Per passaggio, quanti prodotti sono falliti o da rivedere (cio' che --solo-falliti rifarebbe).

    Solo lettura: se la tabella non c'e' ancora, non c'e' niente da rifare."""
    try:
        exists = conn.execute("SELECT to_regclass(current_schema() || '.pipeline_step_state') IS NOT NULL").fetchone()[0]
    except Exception:  # SQLite dei test: niente to_regclass
        conn.rollback()
        exists = True
    if not exists:
        return {}
    try:
        rows = conn.execute("SELECT step, COUNT(*) FROM pipeline_step_state WHERE status IN (?, ?) GROUP BY step",
                            (FAILED, REVIEW)).fetchall()
    except Exception:  # tabella assente (SQLite)
        conn.rollback()
        return {}
    return {str(step): int(count) for step, count in rows}


def nothing_to_redo(settings) -> bool:
    """--solo-falliti senza prodotti falliti o da rivedere: si dice subito e non si rifa' niente."""
    from trovai_pipeline.database import connect_database

    with connect_database(settings) as conn:
        todo = items_to_redo(conn)
    if not todo:
        print("NIENTE DA RIFARE: nessun prodotto fallito o da rivedere.")
        return True
    print("Da rifare: " + ", ".join(f"{STEP_LABELS.get(step, step)} {n}" for step, n in sorted(todo.items())))
    return False


# ---------------------------------------------------------------------------- riepilogo


@dataclass
class RunClock:
    started: float = field(default_factory=time.monotonic)

    def minutes(self) -> float:
        return (time.monotonic() - self.started) / 60


def state_counts(conn) -> dict[str, dict[str, Any]]:
    """Per passaggio: fatti, falliti per tipo di errore, da rivedere (con i primi prodotti)."""
    ensure_state_schema(conn)
    result: dict[str, dict[str, Any]] = defaultdict(lambda: {"fatti": 0, "falliti": Counter(), "da_rivedere": []})
    for step, item, status, kind in conn.execute(
            "SELECT step, item, status, error_kind FROM pipeline_step_state ORDER BY step, item").fetchall():
        row = result[step]
        if status == DONE:
            row["fatti"] += 1
        else:
            row["falliti"][kind or "sconosciuto"] += 1
            if status == REVIEW:
                row["da_rivedere"].append(item)
    feed = []
    try:
        # Solo la tabella dello schema in uso (mai quella di public durante una valutazione).
        if conn.execute("SELECT to_regclass(current_schema() || '.feed_ai_jobs') IS NOT NULL").fetchone()[0]:
            feed = conn.execute("SELECT status, COUNT(*) FROM feed_ai_jobs GROUP BY status").fetchall()
    except Exception:  # database senza to_regclass (SQLite dei test) o tabella assente
        conn.rollback()
    if feed:
        counts = dict(feed)
        result["pulizia_feed"] = {"fatti": int(counts.get("done", 0)),
                                  "falliti": Counter({"in sospeso o fallito": int(counts.get("failed", 0))
                                                      + int(counts.get("pending", 0))}),
                                  "da_rivedere": []}
    return dict(result)


def _price(secrets: Mapping[str, Any], key: str) -> float:
    try:
        return float(str(secrets.get(key, "") or 0))
    except ValueError:
        return 0.0


def render_summary(counts: Mapping[str, Mapping[str, Any]], usage: Mapping[tuple[str, str], Mapping[str, int]],
                   minutes: float, secrets: Mapping[str, Any] | None = None) -> str:
    if secrets is None:
        from trovai_pipeline.config import load_secrets

        secrets = load_secrets()
    lines = ["", "RIEPILOGO DELL'ESECUZIONE", f"  durata: {minutes:.1f} minuti"]
    for step, row in sorted(counts.items()):
        failed = sum(row["falliti"].values())
        detail = ", ".join(f"{kind} {n}" for kind, n in row["falliti"].most_common()) if failed else ""
        review = row["da_rivedere"]
        lines.append(f"  {STEP_LABELS.get(step, step)}: fatti {row['fatti']}, falliti {failed}"
                     + (f" ({detail})" if detail else "")
                     + (f", da rivedere {len(review)}: {', '.join(review[:10])}{' ...' if len(review) > 10 else ''}"
                        if review else ""))
    calls = sum(u["chiamate"] for u in usage.values())
    errors = sum(u["errori"] for u in usage.values())
    tokens_in = sum(u["token_in"] for u in usage.values())
    tokens_out = sum(u["token_out"] for u in usage.values())
    lines.append(f"  chiamate all'IA: {calls} (errori {errors}), token in ingresso {tokens_in}, in uscita {tokens_out}")
    for (point, model), u in sorted(usage.items()):
        lines.append(f"    {point} ({model}): {u['chiamate']} chiamate, {u['errori']} errori, "
                     f"token {u['token_in']} + {u['token_out']}")
    price_in = _price(secrets, "GEMINI_INPUT_PRICE_PER_MTOK")
    price_out = _price(secrets, "GEMINI_OUTPUT_PRICE_PER_MTOK")
    if price_in or price_out:
        cost = tokens_in / 1e6 * price_in + tokens_out / 1e6 * price_out
        lines.append(f"  costo stimato della generazione: {cost:.4f} (prezzi GEMINI_INPUT/OUTPUT_PRICE_PER_MTOK)")
    else:
        lines.append("  costo stimato: 0 (piano gratuito; per una stima imposta GEMINI_INPUT_PRICE_PER_MTOK e "
                     "GEMINI_OUTPUT_PRICE_PER_MTOK in .env)")
    return "\n".join(lines)


def print_run_summary(settings, clock: RunClock) -> None:
    """Riepilogo finale: stato per passaggio dal database, chiamate e token dal client unico."""
    from trovai_pipeline.ai_client import usage_snapshot
    from trovai_pipeline.database import connect_database

    with connect_database(settings) as conn:
        counts = state_counts(conn)
    print(render_summary(counts, usage_snapshot(), clock.minutes()))
