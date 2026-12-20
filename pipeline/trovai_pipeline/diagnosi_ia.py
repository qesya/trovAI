"""Diagnosi delle chiamate all'IA (Fase 0, passo 0.1): nessuna modifica al resto del codice.

Registra OGNI chiamata a Gemini fatta da un comando della pipeline (riuscita o fallita, anche i
nuovi tentativi) e poi ne fa il riepilogo per punto di chiamata e per tipo di errore.

Uso:
  python -m trovai_pipeline.diagnosi_ia registra --registro diagnosi.jsonl -- \
      trovai_pipeline.eval_catalog --apply --schema trovai_diag --con-vettori
  python -m trovai_pipeline.diagnosi_ia riepilogo diagnosi.jsonl [--log uscita.txt]

Come funziona: sostituisce per la durata del comando ``generate_content`` ed ``embed_content`` del
client Gemini con una versione che misura e annota, poi chiama l'originale e ne restituisce la
risposta o rilancia lo stesso errore: il comportamento della pipeline non cambia.
Per ogni chiamata annota punto (file:funzione della pipeline), modello, durata, esito, tipo di
errore, motivo di fine della risposta (troncata, bloccata), JSON valido o no, token, immagini.
La risposta grezza si salva (troncata) solo quando il JSON non e' valido.
"""

from __future__ import annotations

import argparse
import json
import re
import runpy
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterable

RAW_LIMIT = 600
MESSAGE_LIMIT = 300

# ---------------------------------------------------------------------------- tipi di errore


def error_kind(error: BaseException) -> str:
    """Tipo di errore, dalle parole del messaggio di Google o dell'eccezione."""
    text = f"{type(error).__name__} {error}"
    low = text.lower()
    if "429" in text or "resource_exhausted" in low:
        if re.search(r"per ?day|perday|daily", low):
            return "429 quota giornaliera"
        return "429 limite al minuto"
    if re.search(r"\b503\b", text) or "unavailable" in low or "overloaded" in low:
        return "503 servizio sovraccarico"
    if re.search(r"\b50[024]\b", text) or "internal" in low or "deadline_exceeded" in low:
        return "5xx errore di Google"
    if any(w in low for w in ("timed out", "timeout", "readtimeout", "connecttimeout")):
        return "timeout"
    if any(w in low for w in ("getaddrinfo", "connecterror", "connection reset", "connection aborted",
                              "connection refused", "network is unreachable", "remoteprotocolerror",
                              "server disconnected", "name resolution")):
        return "rete"
    if re.search(r"\b400\b", text) or "invalid_argument" in low:
        return "400 richiesta non valida"
    if re.search(r"\b40[13]\b", text) or "permission_denied" in low or "api key" in low:
        return "401/403 chiave o permesso"
    if re.search(r"\b404\b", text) or "not_found" in low:
        return "404 modello non trovato"
    return f"altro ({type(error).__name__})"


# ---------------------------------------------------------------------------- lettura della risposta


def _get(obj: Any, *names: str) -> Any:
    for name in names:
        if obj is None:
            return None
        obj = obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
    return obj


def _name(value: Any) -> str | None:
    if value is None:
        return None
    return str(getattr(value, "name", value))


def wants_json(config: Any) -> bool:
    return str(_get(config, "response_mime_type") or "").lower() == "application/json"


def count_images(contents: Any) -> int:
    """Immagini nella richiesta (parti con dati binari o PIL), a qualsiasi livello di lista."""
    if contents is None or isinstance(contents, (str, bytes)):
        return 0
    if isinstance(contents, (list, tuple)):
        return sum(count_images(item) for item in contents)
    if type(contents).__name__ in ("Image", "JpegImageFile", "PngImageFile", "WebPImageFile"):
        return 1
    inline = _get(contents, "inline_data")
    if inline is not None:
        return 1
    parts = _get(contents, "parts")
    return count_images(parts) if parts else 0


def response_facts(response: Any, json_expected: bool) -> dict[str, Any]:
    """Cosa dice la risposta: motivo di fine, blocchi, JSON valido, token."""
    facts: dict[str, Any] = {}
    candidates = _get(response, "candidates") or []
    facts["candidati"] = len(candidates)
    if candidates:
        facts["fine"] = _name(_get(candidates[0], "finish_reason"))
    block = _get(response, "prompt_feedback", "block_reason")
    if block is not None:
        facts["bloccata"] = _name(block)
    usage = _get(response, "usage_metadata")
    if usage is not None:
        facts["token_in"] = _get(usage, "prompt_token_count")
        facts["token_out"] = _get(usage, "candidates_token_count")
    if json_expected:
        try:
            text = response.text
        except Exception:  # risposta senza testo (bloccata o vuota)
            text = None
        facts["caratteri"] = len(text or "")
        try:
            json.loads(text or "")
            facts["json_valido"] = True
        except (TypeError, ValueError):
            facts["json_valido"] = False
            facts["risposta_grezza"] = (text or "")[:RAW_LIMIT]
    return facts


def outcome_of(record: dict[str, Any]) -> str:
    """Esito in una parola: ok, oppure il problema principale della chiamata."""
    if record.get("errore"):
        return record["errore"]
    if record.get("bloccata"):
        return f"bloccata ({record['bloccata']})"
    if record.get("metodo") == "generate_content" and not record.get("candidati"):
        return "nessun candidato"
    fine = record.get("fine")
    if fine and fine not in ("STOP", "FINISH_REASON_UNSPECIFIED", "None"):
        return "troncata (spazio di uscita finito)" if fine == "MAX_TOKENS" else f"fine anomala ({fine})"
    if record.get("json_valido") is False:
        return "JSON non valido"
    return "ok"


# ---------------------------------------------------------------------------- registrazione


def call_point(frames: Iterable[Any]) -> str:
    """Primo punto della pipeline che ha fatto la chiamata, saltando gli aiutanti comuni."""
    helpers = ("gemini.py", "diagnosi_ia.py", "ai_client.py")
    for frame in frames:
        path = frame.filename.replace("\\", "/")
        if "/trovai_pipeline/" in path and not path.endswith(helpers):
            return f"{path.rsplit('/', 1)[-1]}:{frame.name}"
    return "sconosciuto"


class Recorder:
    def __init__(self, path: Path, *, clock: Callable[[], float] = time.monotonic):
        self.path = path
        self._clock = clock
        self._lock = threading.Lock()
        self.calls = 0

    def write(self, record: dict[str, Any]) -> None:
        with self._lock:
            self.calls += 1
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def wrap(self, method: str, original: Callable[..., Any]) -> Callable[..., Any]:
        import traceback

        def recorded(client_self: Any, *args: Any, **kwargs: Any) -> Any:
            record: dict[str, Any] = {
                "quando": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "punto": call_point(reversed(traceback.extract_stack()[:-1])),
                "metodo": method,
                "modello": kwargs.get("model"),
                "immagini": count_images(kwargs.get("contents")),
            }
            start = self._clock()
            try:
                response = original(client_self, *args, **kwargs)
            except BaseException as exc:
                record["durata_s"] = round(self._clock() - start, 2)
                record["errore"] = error_kind(exc)
                record["messaggio"] = str(exc)[:MESSAGE_LIMIT]
                record["esito"] = outcome_of(record)
                self.write(record)
                raise
            record["durata_s"] = round(self._clock() - start, 2)
            if method == "generate_content":
                record.update(response_facts(response, wants_json(kwargs.get("config"))))
            record["esito"] = outcome_of(record)
            self.write(record)
            return response

        return recorded


def install(recorder: Recorder) -> Callable[[], None]:
    """Sostituisce i metodi del client Gemini; restituisce la funzione che li rimette a posto."""
    from google.genai import models

    saved = {name: getattr(models.Models, name) for name in ("generate_content", "embed_content")}
    for name, original in saved.items():
        setattr(models.Models, name, recorder.wrap(name, original))

    def restore() -> None:
        for name, original in saved.items():
            setattr(models.Models, name, original)

    return restore


def run_recorded(log_path: Path, module: str, module_args: list[str]) -> int:
    recorder = Recorder(log_path)
    restore = install(recorder)
    print(f"DIAGNOSI: registro le chiamate all'IA in {log_path}")
    old_argv = sys.argv
    sys.argv = [module, *module_args]
    started = time.monotonic()
    code = 0
    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    finally:
        sys.argv = old_argv
        restore()
        minutes = (time.monotonic() - started) / 60
        print(f"\nDIAGNOSI: {recorder.calls} chiamate registrate in {minutes:.1f} minuti ({log_path}).")
    return code


# ---------------------------------------------------------------------------- riepilogo

LOG_WORDS = ("errore", "error", "fallit", "saltat", "interrotto", "illeggibil", "irraggiungibil",
             "non scaricat", "traceback", "exception", "pausa")


def read_records(path: Path) -> list[dict[str, Any]]:
    records = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            records.append(json.loads(line))
    return records


def summary(records: list[dict[str, Any]]) -> dict[str, Any]:
    by_point: dict[str, dict[str, Any]] = {}
    problems: dict[tuple[str, str], dict[str, Any]] = {}
    for record in records:
        point = record.get("punto", "sconosciuto")
        row = by_point.setdefault(point, {"chiamate": 0, "problemi": 0, "durate": [], "modelli": set(),
                                          "esiti": Counter()})
        row["chiamate"] += 1
        row["durate"].append(record.get("durata_s") or 0)
        row["modelli"].add(record.get("modello") or "?")
        outcome = record.get("esito") or outcome_of(record)
        row["esiti"][outcome] += 1
        if outcome != "ok":
            row["problemi"] += 1
            key = (outcome, point)
            entry = problems.setdefault(key, {"volte": 0, "esempio": ""})
            entry["volte"] += 1
            if not entry["esempio"]:
                entry["esempio"] = (record.get("messaggio") or record.get("risposta_grezza") or "")[:160]
    points = []
    for point, row in sorted(by_point.items(), key=lambda item: -item[1]["problemi"]):
        durations = sorted(row["durate"])
        points.append({
            "punto": point, "modelli": ", ".join(sorted(row["modelli"])), "chiamate": row["chiamate"],
            "problemi": row["problemi"], "tasso": row["problemi"] / row["chiamate"],
            "durata_media": sum(durations) / len(durations), "durata_max": durations[-1],
            "esiti": dict(row["esiti"]),
        })
    table = [{"tipo": kind, "punto": point, **entry}
             for (kind, point), entry in sorted(problems.items(), key=lambda item: -item[1]["volte"])]
    total = len(records)
    bad = sum(1 for r in records if (r.get("esito") or outcome_of(r)) != "ok")
    return {"chiamate": total, "problemi": bad, "tasso": bad / total if total else 0.0,
            "punti": points, "tipi": table}


def log_lines(path: Path) -> Counter:
    """Righe del terminale che parlano di errori, raggruppate (numeri tolti) per contarle."""
    counter: Counter = Counter()
    data = path.read_bytes()
    # Tee-Object di Windows PowerShell 5 salva in UTF-16; PowerShell 7 in UTF-8.
    encoding = "utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8"
    for line in data.decode(encoding, errors="replace").splitlines():
        low = line.lower()
        if any(word in low for word in LOG_WORDS):
            counter[re.sub(r"\d+", "N", line.strip())[:140]] += 1
    return counter


def render(result: dict[str, Any], log: Counter | None = None) -> str:
    out = [f"CHIAMATE ALL'IA: {result['chiamate']}, con problemi: {result['problemi']} "
           f"({result['tasso']:.0%})", "", "PER PUNTO DI CHIAMATA",
           "| Punto | Modello | Chiamate | Con problemi | Tasso | Durata media s | Durata max s | Esiti |",
           "|---|---|---|---|---|---|---|---|"]
    for p in result["punti"]:
        esiti = "; ".join(f"{k} {v}" for k, v in sorted(p["esiti"].items(), key=lambda i: -i[1]))
        out.append(f"| {p['punto']} | {p['modelli']} | {p['chiamate']} | {p['problemi']} | {p['tasso']:.0%} | "
                   f"{p['durata_media']:.1f} | {p['durata_max']:.1f} | {esiti} |")
    out += ["", "PER TIPO DI PROBLEMA", "| Tipo | Volte | Punto | Esempio di messaggio |", "|---|---|---|---|"]
    for t in result["tipi"]:
        example = t["esempio"].replace("|", "/").replace("\n", " ")
        out.append(f"| {t['tipo']} | {t['volte']} | {t['punto']} | {example} |")
    if log is not None:
        out += ["", "RIGHE DEL TERMINALE CHE PARLANO DI ERRORI (numeri sostituiti da N)"]
        out += [f"{count:>5}  {line}" for line, count in log.most_common(40)] or ["  nessuna"]
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="comando", required=True)
    rec = sub.add_parser("registra", help="Esegue un comando della pipeline registrando le chiamate all'IA.")
    rec.add_argument("--registro", required=True, type=Path)
    rec.add_argument("modulo", help="Modulo da eseguire, es. trovai_pipeline.eval_catalog")
    rec.add_argument("argomenti", nargs=argparse.REMAINDER)
    rep = sub.add_parser("riepilogo", help="Tabelle dal registro.")
    rep.add_argument("registro", type=Path)
    rep.add_argument("--log", type=Path, help="Uscita del terminale salvata (Tee-Object).")
    args = parser.parse_args(argv)
    if args.comando == "registra":
        module_args = [a for a in args.argomenti if a != "--"]
        return run_recorded(args.registro, args.modulo, module_args)
    print(render(summary(read_records(args.registro)), log_lines(args.log) if args.log else None))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
