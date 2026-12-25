"""Client unico per le chiamate all'IA (Fase 0, passo 0.2).

Ogni chiamata della pipeline a un modello (testo, foto, vettori) passa da qui. Il client:
- sceglie fornitore e modello dalla configurazione (``.env``), mai dal codice;
- mette un tempo massimo a ogni chiamata;
- ritenta SOLO gli errori temporanei (429 al minuto, 5xx, timeout, rete) con attese crescenti e
  casuali; non ritenta mai i 400, le chiavi sbagliate e i 429 che non possono passare (quota del
  giorno finita, funzione non inclusa nel piano);
- rispetta un limite di chiamate al minuto e in parallelo, condiviso da tutti i punti;
- controlla la risposta: troncata, bloccata o vuota e' un errore; con uno schema JSON la valida
  (pydantic, dallo stesso schema mandato al modello) e, se non e' valida, chiede UNA correzione;
- registra ogni errore in un file JSONL (punto, modello, tipo, tentativi, durata, risposta grezza
  troncata quando il JSON non e' valido).

Uso: ``client = ai_client("caratteristiche", api_key)`` restituisce un oggetto con la stessa forma
del client Gemini (``client.models.generate_content(model=..., contents=..., config=...)`` e
``client.models.embed_content(...)``): prompt e lettura della risposta dei vari punti non cambiano.

Configurazione (tutte facoltative, valori predefiniti in ``AI_DEFAULTS``):
  IA_FORNITORE                fornitore (gemini, openai)
  IA_FORNITORE_<PUNTO>        fornitore di un punto (es. IA_FORNITORE_PROFONDA=openai, con OPENAI_API_KEY)
  IA_MODELLO                  modello di generazione predefinito
  IA_MODELLO_<PUNTO>          modello per un punto (es. IA_MODELLO_FOTO, IA_MODELLO_CARATTERISTICHE)
  IA_MODELLO_VETTORI          modello dei vettori (cambiarlo vuol dire ricalcolare il catalogo)
  IA_TIMEOUT_S / IA_TIMEOUT_VETTORI_S / IA_TIMEOUT_<PUNTO>_S
  IA_TENTATIVI                tentativi massimi per gli errori temporanei
  IA_ATTESA_BASE_S / IA_ATTESA_MAX_S
  IA_CHIAMATE_AL_MINUTO / IA_VETTORI_AL_MINUTO / IA_CHIAMATE_IN_PARALLELO
  IA_MAX_TOKEN_USCITA
  IA_REGISTRO_ERRORI          file JSONL degli errori
"""

from __future__ import annotations

import json
import random
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol

AI_DEFAULTS: dict[str, str] = {
    "IA_FORNITORE": "gemini",
    "IA_MODELLO": "gemini-3.5-flash-lite",
    "IA_MODELLO_VETTORI": "gemini-embedding-2",
    "IA_TIMEOUT_S": "90",
    "IA_TIMEOUT_VETTORI_S": "30",
    "IA_TENTATIVI": "8",
    "IA_ATTESA_BASE_S": "4",
    "IA_ATTESA_MAX_S": "120",
    "IA_CHIAMATE_AL_MINUTO": "15",
    "IA_VETTORI_AL_MINUTO": "85",
    "IA_CHIAMATE_IN_PARALLELO": "2",
    "IA_MAX_TOKEN_USCITA": "32768",
    "IA_REGISTRO_ERRORI": "ia-errori.jsonl",
}
# Nomi usati prima del client unico: valgono ancora se impostati.
LEGACY_MODEL_KEYS = {"pulizia_feed": "FEED_ENRICHMENT_MODEL", "titoli": "TITLE_REVIEW_MODEL"}
EMBEDDING_POINT = "vettori"
RAW_LIMIT = 800
MESSAGE_LIMIT = 900


# ---------------------------------------------------------------------------- configurazione


@dataclass(frozen=True)
class AISettings:
    values: Mapping[str, str]

    def get(self, key: str) -> str:
        value = str(self.values.get(key, "") or "").strip()
        return value or AI_DEFAULTS[key]

    def _number(self, key: str) -> float:
        try:
            return float(self.get(key))
        except ValueError:
            return float(AI_DEFAULTS[key])

    @property
    def provider(self) -> str:
        return self.get("IA_FORNITORE").lower()

    def provider_for(self, point: str) -> str:
        """Fornitore di un punto: IA_FORNITORE_<PUNTO> (es. IA_FORNITORE_PROFONDA=openai), poi quello generale."""
        own = str(self.values.get(f"IA_FORNITORE_{point.upper()}", "") or "").strip()
        return (own or self.provider).lower()

    @property
    def default_model(self) -> str:
        return self.get("IA_MODELLO")

    @property
    def embedding_model(self) -> str:
        return self.get("IA_MODELLO_VETTORI")

    def model_for(self, point: str, requested: str | None = None) -> str:
        """Modello del punto: IA_MODELLO_<PUNTO>, poi il vecchio nome (es. FEED_ENRICHMENT_MODEL),
        poi quello chiesto dal chiamante (che lo legge anch'esso dalla configurazione), poi IA_MODELLO."""
        if point == EMBEDDING_POINT:
            return self.embedding_model
        for key in (f"IA_MODELLO_{point.upper()}", LEGACY_MODEL_KEYS.get(point, "")):
            value = str(self.values.get(key, "") or "").strip() if key else ""
            if value:
                return value
        return (requested or "").strip() or self.default_model

    def timeout_for(self, point: str) -> float:
        own = str(self.values.get(f"IA_TIMEOUT_{point.upper()}_S", "") or "").strip()
        try:
            if own:
                return float(own)
        except ValueError:
            pass
        return self._number("IA_TIMEOUT_VETTORI_S" if point == EMBEDDING_POINT else "IA_TIMEOUT_S")

    @property
    def attempts(self) -> int:
        return max(1, int(self._number("IA_TENTATIVI")))

    @property
    def base_wait(self) -> float:
        return self._number("IA_ATTESA_BASE_S")

    @property
    def max_wait(self) -> float:
        return self._number("IA_ATTESA_MAX_S")

    def per_minute(self, point: str) -> float:
        return self._number("IA_VETTORI_AL_MINUTO" if point == EMBEDDING_POINT else "IA_CHIAMATE_AL_MINUTO")

    @property
    def parallel(self) -> int:
        return max(1, int(self._number("IA_CHIAMATE_IN_PARALLELO")))

    @property
    def max_output_tokens(self) -> int:
        return int(self._number("IA_MAX_TOKEN_USCITA"))

    @property
    def error_log(self) -> Path:
        from trovai_pipeline.config import project_root

        path = Path(self.get("IA_REGISTRO_ERRORI")).expanduser()
        return path if path.is_absolute() else project_root() / path


def ai_settings(secrets: Mapping[str, Any] | None = None) -> AISettings:
    if secrets is None:
        from trovai_pipeline.config import load_secrets

        secrets = load_secrets()
    return AISettings({key: str(value) for key, value in secrets.items() if value is not None})


# ---------------------------------------------------------------------------- errori


class AIError(RuntimeError):
    """Chiamata all'IA non riuscita. Il messaggio contiene quello originale del fornitore."""

    def __init__(self, kind: str, point: str, model: str, attempts: int, message: str):
        self.kind, self.point, self.model, self.attempts = kind, point, model, attempts
        super().__init__(f"{message} [{kind}; {point}; {model}; tentativi {attempts}]")


class AIInvalidResponse(AIError, ValueError):
    """Risposta arrivata ma inutilizzabile: troncata, bloccata, vuota o non conforme allo schema."""


TEMPORARY = "temporaneo"
NOT_RETRIED = "da non ritentare"


def classify(error: BaseException) -> tuple[str, str]:
    """(tipo, temporaneo / da non ritentare) dal messaggio di errore."""
    text = f"{type(error).__name__} {error}"
    low = text.lower()
    if "429" in text or "resource_exhausted" in low:
        if re.search(r"per ?day|perday|daily", low) or re.search(r"limit:\s*0\b", low) \
                or "insufficient_quota" in low:  # OpenAI: credito finito, riprovare non serve
            return "429 quota del giorno finita o non inclusa nel piano", NOT_RETRIED
        if retry_hint(error) is None and "quota exceeded for metric" not in low:
            # Nessuna attesa indicata (es. ricerca Google non inclusa nel piano gratuito): un solo
            # nuovo tentativo, non otto.
            return "429 senza attesa indicata", TEMPORARY
        return "429 troppe richieste al minuto", TEMPORARY
    if re.search(r"\b503\b", text) or "unavailable" in low or "overloaded" in low or "high demand" in low:
        return "503 servizio sovraccarico", TEMPORARY
    if re.search(r"\b50[0124]\b", text) or "internal" in low or "deadline_exceeded" in low:
        return "5xx errore del fornitore", TEMPORARY
    if isinstance(error, TimeoutError) or any(w in low for w in ("timed out", "timeout")):
        return "timeout", TEMPORARY
    if isinstance(error, ConnectionError) or any(w in low for w in (
            "getaddrinfo", "connecterror", "connection reset", "connection aborted", "connection refused",
            "network is unreachable", "remoteprotocolerror", "server disconnected", "name resolution")):
        return "rete", TEMPORARY
    if re.search(r"\b40[13]\b", text) or "permission_denied" in low or "api_key_invalid" in low \
            or "api key not valid" in low:
        return "401/403 chiave o permesso", NOT_RETRIED
    if re.search(r"\b404\b", text) or "not_found" in low:
        return "404 modello non trovato", NOT_RETRIED
    if re.search(r"\b400\b", text) or "invalid_argument" in low:
        return "400 richiesta non valida", NOT_RETRIED
    return f"errore {type(error).__name__}", NOT_RETRIED


def retry_hint(error: BaseException) -> float | None:
    """Attesa suggerita dal fornitore ("retry in 12.5s", "retryDelay": "12s"), se c'e'."""
    text = str(error)
    match = re.search(r"retry in\s+([0-9.]+)\s*s", text, flags=re.IGNORECASE) or re.search(
        r"""retryDelay['"]?:\s*['"]?([0-9.]+)s""", text)
    return float(match.group(1)) if match else None


# ---------------------------------------------------------------------------- ritmo


class _Pace:
    """Chiamate distanziate in modo uniforme (limite al minuto) e al massimo N in parallelo."""

    def __init__(self, per_minute: float, parallel: int, *, clock: Callable[[], float], sleep: Callable[[float], None]):
        self.interval = 60.0 / per_minute if per_minute > 0 else 0.0
        self.slots = threading.BoundedSemaphore(parallel)
        self._lock = threading.Lock()
        self._next_at = 0.0
        self._clock, self._sleep = clock, sleep

    def reserve(self) -> None:
        with self._lock:
            now = self._clock()
            start = max(now, self._next_at)
            self._next_at = start + self.interval
        if start > now:
            self._sleep(start - now)


# ---------------------------------------------------------------------------- uso (per il riepilogo)

_usage: dict[tuple[str, str], dict[str, int]] = {}
_usage_lock = threading.Lock()


def _count(point: str, model: str, **amounts: int) -> None:
    with _usage_lock:
        row = _usage.setdefault((point, model), {"chiamate": 0, "errori": 0, "token_in": 0, "token_out": 0})
        for key, value in amounts.items():
            row[key] += int(value or 0)


def usage_snapshot() -> dict[tuple[str, str], dict[str, int]]:
    """Chiamate, errori e token per (punto, modello) da quando il processo e' partito."""
    with _usage_lock:
        return {key: dict(value) for key, value in _usage.items()}


def reset_usage() -> None:
    with _usage_lock:
        _usage.clear()


_paces: dict[tuple[str, float, int], _Pace] = {}
_paces_lock = threading.Lock()


def _pace_for(kind: str, per_minute: float, parallel: int, clock, sleep) -> _Pace:
    with _paces_lock:
        key = (kind, per_minute, parallel)
        if key not in _paces:
            _paces[key] = _Pace(per_minute, parallel, clock=clock, sleep=sleep)
        return _paces[key]


# ---------------------------------------------------------------------------- fornitori


class Provider(Protocol):
    """Un fornitore di modelli. Per aggiungerne uno basta implementare questi due metodi."""

    def generate(self, *, model: str, contents: Any, config: Any, timeout: float) -> Any: ...

    def embed(self, *, model: str, contents: Any, config: Any, timeout: float) -> Any: ...


class GeminiProvider:
    """Gemini con la chiave di riserva (GEMINI_FALLBACK_API_KEY) se configurata."""

    def __init__(self, api_key: str):
        from trovai_pipeline.gemini import gemini_client

        self._client = gemini_client(api_key)

    @staticmethod
    def _with_timeout(config: Any, timeout: float, kind: str) -> Any:
        from google.genai import types

        options = types.HttpOptions(timeout=int(timeout * 1000))
        if config is None:
            config = types.GenerateContentConfig() if kind == "generate" else types.EmbedContentConfig()
        if isinstance(config, dict):
            return {**config, "http_options": options}
        return config.model_copy(update={"http_options": options})

    def generate(self, *, model: str, contents: Any, config: Any, timeout: float) -> Any:
        return self._client.models.generate_content(model=model, contents=contents,
                                                    config=self._with_timeout(config, timeout, "generate"))

    def embed(self, *, model: str, contents: Any, config: Any, timeout: float) -> Any:
        return self._client.models.embed_content(model=model, contents=contents,
                                                 config=self._with_timeout(config, timeout, "embed"))


def _json_schema(node: Any) -> Any:
    """Schema in stile Gemini/OpenAPI (OBJECT, ARRAY, STRING... e nullable) -> JSON Schema."""
    if isinstance(node, list):
        return [_json_schema(n) for n in node]
    if not isinstance(node, Mapping):
        return node
    out: dict[str, Any] = {}
    for key, value in node.items():
        if key == "type":
            kind = str(getattr(value, "value", value)).upper().replace("TYPE.", "").lower()
            out["type"] = [kind, "null"] if node.get("nullable") else kind
        elif key == "nullable":
            continue
        elif key == "properties":
            out["properties"] = {k: _json_schema(v) for k, v in value.items()}
        elif key in ("items", "any_of", "anyOf"):
            out["anyOf" if key != "items" else "items"] = _json_schema(value)
        else:
            out[key] = value
    return out


def _openai_input(contents: Any) -> list[dict[str, Any]]:
    """Contenuto in stile Gemini (testo, parti con le foto, Content) -> input della Responses API."""
    import base64

    parts: list[dict[str, Any]] = []

    def add(item: Any) -> None:
        if item is None:
            return
        if isinstance(item, str):
            parts.append({"type": "input_text", "text": item})
            return
        if isinstance(item, (list, tuple)):
            for sub in item:
                add(sub)
            return
        nested = getattr(item, "parts", None)
        if nested is not None:  # types.Content
            add(list(nested))
            return
        text = getattr(item, "text", None)
        inline = getattr(item, "inline_data", None)
        if inline is not None and getattr(inline, "data", None):
            data = inline.data if isinstance(inline.data, bytes) else bytes(inline.data)
            mime = getattr(inline, "mime_type", None) or "image/jpeg"
            parts.append({"type": "input_image", "image_url": f"data:{mime};base64,{base64.b64encode(data).decode()}"})
        elif text:
            parts.append({"type": "input_text", "text": text})

    add(contents)
    return [{"role": "user", "content": parts}]


class _OpenAIReply:
    """Risposta della Responses API con la stessa forma di quella di Gemini (text, candidates,
    usage_metadata): il client unico la controlla allo stesso modo."""

    def __init__(self, response: Any):
        self.text = getattr(response, "output_text", "") or ""
        details = getattr(response, "incomplete_details", None)
        reason = str(getattr(details, "reason", "") or "")
        finish = "MAX_TOKENS" if reason == "max_output_tokens" else "SAFETY" if reason == "content_filter" else "STOP"
        self.candidates = [type("Candidate", (), {"finish_reason": finish})()]
        self.prompt_feedback = None
        usage = getattr(response, "usage", None)
        self.usage_metadata = type("Usage", (), {
            "prompt_token_count": getattr(usage, "input_tokens", 0) or 0,
            "candidates_token_count": getattr(usage, "output_tokens", 0) or 0,
        })()


class OpenAIProvider:
    """OpenAI (Responses API): per il modello forte dell'analisi profonda (es. gpt-6.3-astra), con
    foto, risposta JSON a schema e tempo massimo. Niente vettori: quelli hanno il loro fornitore."""

    def __init__(self, api_key: str, client: Any = None):
        if client is None:
            from openai import OpenAI

            client = OpenAI(api_key=api_key)
        self._client = client

    def generate(self, *, model: str, contents: Any, config: Any, timeout: float) -> Any:
        options = _schema_dict(config) if config is not None and not isinstance(config, dict) else dict(config or {})
        request: dict[str, Any] = {"model": model, "input": _openai_input(contents), "timeout": timeout}
        if options.get("system_instruction"):
            request["instructions"] = str(options["system_instruction"])
        if options.get("max_output_tokens"):
            request["max_output_tokens"] = int(options["max_output_tokens"])
        if options.get("temperature") is not None:
            request["temperature"] = float(options["temperature"])
        schema = _schema_dict(options.get("response_schema")) if options.get("response_schema") is not None else None
        if schema:
            request["text"] = {"format": {"type": "json_schema", "name": "risposta", "schema": _json_schema(schema),
                                          "strict": False}}
        elif options.get("response_mime_type") == "application/json":
            request["text"] = {"format": {"type": "json_object"}}
        return _OpenAIReply(self._client.responses.create(**request))

    def embed(self, *, model: str, contents: Any, config: Any, timeout: float) -> Any:
        raise AIError("fornitore senza vettori", EMBEDDING_POINT, model, 0,
                      "OpenAI qui serve solo per l'analisi profonda: i vettori hanno il loro fornitore.")


PROVIDERS: dict[str, Callable[[str], Provider]] = {"gemini": GeminiProvider, "openai": OpenAIProvider}
# Chiave di ogni fornitore nel .env (Gemini la passa chi chiama, come oggi).
PROVIDER_KEYS = {"openai": "OPENAI_API_KEY"}


# ---------------------------------------------------------------------------- schema -> pydantic


def _schema_dict(schema: Any) -> dict[str, Any] | None:
    if schema is None or isinstance(schema, type):
        return None
    if hasattr(schema, "model_dump"):
        return schema.model_dump(exclude_none=True)
    return schema if isinstance(schema, dict) else None


def _type_name(node: Mapping[str, Any]) -> str:
    value = node.get("type", "")
    return str(getattr(value, "value", value)).upper().replace("TYPE.", "")


def pydantic_type(node: Mapping[str, Any], name: str = "Risposta") -> Any:
    """Tipo pydantic equivalente a uno schema in stile Gemini/OpenAPI (OBJECT, ARRAY, STRING...).
    Tollerante come il modello: campi in piu' ammessi, campi non obbligatori anche null."""
    from typing import List, Literal, Optional

    from pydantic import ConfigDict, conint, create_model

    kind = _type_name(node)
    if kind == "OBJECT":
        required = set(node.get("required") or [])
        fields: dict[str, Any] = {}
        for prop, sub in (node.get("properties") or {}).items():
            inner = pydantic_type(sub, f"{name}_{prop}")
            if prop in required and not sub.get("nullable"):
                fields[prop] = (inner, ...)
            else:
                fields[prop] = (Optional[inner], None)
        safe = re.sub(r"\W", "_", name)
        return create_model(safe, __config__=ConfigDict(extra="allow"), **fields)
    if kind == "ARRAY":
        return List[pydantic_type(node.get("items") or {}, f"{name}_voce")]  # type: ignore[misc]
    if kind == "STRING":
        enum = node.get("enum")
        return Literal[tuple(enum)] if enum else str  # type: ignore[return-value]
    if kind == "INTEGER":
        low, high = node.get("minimum"), node.get("maximum")
        return conint(ge=low, le=high) if low is not None or high is not None else int
    if kind == "NUMBER":
        return float
    if kind == "BOOLEAN":
        return bool
    return Any


def lenient_json(text: str) -> Any:
    """JSON della risposta, tollerando gli errori innocui che i punti di chiamata gia' riparano
    (testo attorno, virgola prima di una parentesi chiusa). Solleva ValueError se non si legge."""
    text = text or ""
    candidates = [text]
    # Prima la parentesi che apre per prima: '{"a": [1]}' e' un oggetto, non la lista che contiene.
    pairs = sorted((("[", "]"), ("{", "}")), key=lambda pair: text.find(pair[0]) % (len(text) + 1))
    for open_, close in pairs:
        start, end = text.find(open_), text.rfind(close)
        if start != -1 and end > start:
            candidates.append(text[start:end + 1])
    first_error = None
    for candidate in candidates:
        for attempt in (candidate, re.sub(r",\s*([}\]])", r"\1", candidate)):
            try:
                return json.loads(attempt)
            except ValueError as exc:
                first_error = first_error or exc
    raise ValueError(f"JSON non valido: {first_error}")


def response_validator(config: Any) -> Callable[[str], None] | None:
    """Funzione che solleva ValueError se il testo non rispetta lo schema della richiesta."""
    if config is None:
        return None
    mime = str(getattr(config, "response_mime_type", None) or (config.get("response_mime_type")
                                                               if isinstance(config, dict) else "") or "")
    if mime.lower() != "application/json":
        return None
    schema = getattr(config, "response_schema", None) if not isinstance(config, dict) else config.get("response_schema")
    from pydantic import TypeAdapter

    adapter = None
    if isinstance(schema, type):
        adapter = TypeAdapter(schema)
    else:
        as_dict = _schema_dict(schema)
        if as_dict:
            adapter = TypeAdapter(pydantic_type(as_dict))

    def validate(text: str) -> None:
        data = lenient_json(text)
        if adapter is not None:
            from pydantic import ValidationError

            try:
                adapter.validate_python(data)
            except ValidationError as exc:
                raise ValueError("JSON fuori schema: " + "; ".join(
                    f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:5])) from None

    return validate


# ---------------------------------------------------------------------------- client


def _response_problem(response: Any) -> str | None:
    """Motivo per cui la risposta non si puo' usare (troncata, bloccata, vuota), altrimenti None."""
    feedback = getattr(response, "prompt_feedback", None)
    block = getattr(feedback, "block_reason", None) if feedback is not None else None
    if block:
        return f"risposta bloccata ({getattr(block, 'name', block)})"
    candidates = getattr(response, "candidates", None)
    if candidates is not None and not candidates:
        return "nessuna risposta (nessun candidato)"
    if candidates:
        finish = getattr(candidates[0], "finish_reason", None)
        name = str(getattr(finish, "name", finish) or "")
        if name == "MAX_TOKENS":
            return "risposta troncata (spazio di uscita finito)"
        if name in ("SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY"):
            return f"risposta bloccata ({name})"
    return None


def _response_text(response: Any) -> str:
    try:
        return response.text or ""
    except Exception:  # risposta senza parti di testo
        return ""


def _with_correction(contents: Any, problem: str) -> Any:
    note = (f"\n\nATTENZIONE: la tua risposta precedente non era valida ({problem}). Rispondi di nuovo alla "
            "stessa richiesta, solo con JSON valido che rispetti esattamente lo schema.")
    if isinstance(contents, str):
        return contents + note
    if isinstance(contents, (list, tuple)):
        return [*contents, note]
    return [contents, note]


@dataclass
class AIClient:
    point: str
    provider: Provider
    settings: AISettings
    sleep: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    rng: random.Random = field(default_factory=random.Random)

    @property
    def models(self) -> AIClient:
        """Stessa forma del client Gemini: ``client.models.generate_content(...)``."""
        return self

    def model(self, requested: str | None = None) -> str:
        return self.settings.model_for(self.point, requested)

    # -- registro

    def _log(self, record: dict[str, Any]) -> None:
        path = self.settings.error_log
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({"quando": time.strftime("%Y-%m-%dT%H:%M:%S"), "punto": self.point,
                                         **record}, ensure_ascii=False) + "\n")
        except OSError:
            pass  # il registro non deve mai fermare il lavoro

    # -- ritmo e tentativi

    def _wait(self, attempt: int, error: BaseException) -> float:
        hint = retry_hint(error)
        cap = self.settings.max_wait
        exponential = min(cap, self.settings.base_wait * 2 ** (attempt - 1))
        wait = exponential * (0.5 + self.rng.random() / 2)  # parte casuale: 50-100%
        return min(cap, max(wait, hint + 1.0)) if hint is not None else wait

    def _call(self, kind: str, model: str, action: Callable[[], Any]) -> tuple[Any, int]:
        pace = _pace_for("vettori" if kind == "embed" else "generazione", self.settings.per_minute(self.point),
                         self.settings.parallel, self.clock, self.sleep)
        attempt = 0
        while True:
            attempt += 1
            pace.reserve()
            start = self.clock()
            try:
                with pace.slots:
                    result = action()
                _count(self.point, model, chiamate=1)
                usage = getattr(result, "usage_metadata", None)
                if usage is not None:
                    _count(self.point, model, token_in=getattr(usage, "prompt_token_count", 0) or 0,
                           token_out=getattr(usage, "candidates_token_count", 0) or 0)
                return result, attempt
            except Exception as exc:
                _count(self.point, model, chiamate=1, errori=1)
                duration = round(self.clock() - start, 2)
                error_kind, nature = classify(exc)
                limit = 2 if error_kind == "429 senza attesa indicata" else self.settings.attempts
                last = nature == NOT_RETRIED or attempt >= limit
                self._log({"modello": model, "tipo": error_kind, "tentativo": attempt, "durata_s": duration,
                           "ritentato": not last, "messaggio": str(exc)[:MESSAGE_LIMIT]})
                if last:
                    raise AIError(error_kind, self.point, model, attempt, str(exc)) from exc
                wait = self._wait(attempt, exc)
                reason = ("CONNESSIONE ASSENTE (internet?)" if error_kind == "rete"
                          else "QUOTA" if error_kind.startswith("429")
                          else "TEMPO SCADUTO" if error_kind == "timeout" else "IA OCCUPATA")
                print(f"PAUSA {reason} ({self.point}): attendo {wait:.0f}s e ritento ({attempt}/{limit}).")
                self.sleep(wait)

    # -- metodi con la forma del client Gemini

    def generate_content(self, *, model: str | None = None, contents: Any, config: Any = None) -> Any:
        chosen = self.model(model)
        config = self._limit_output(config)
        validate = response_validator(config)
        timeout = self.settings.timeout_for(self.point)
        total_attempts = 0
        for round_ in (1, 2):  # seconda volta: una sola correzione
            response, attempts = self._call("generate", chosen, lambda c=contents: self.provider.generate(
                model=chosen, contents=c, config=config, timeout=timeout))
            total_attempts += attempts
            problem = _response_problem(response)
            text = None
            if problem is None and validate is not None:
                text = _response_text(response)
                try:
                    validate(text)
                except ValueError as exc:
                    problem = str(exc)
            if problem is None:
                return response
            fixable = not problem.startswith(("risposta bloccata", "risposta troncata"))
            _count(self.point, chosen, errori=1)
            self._log({"modello": chosen, "tipo": problem.split(":")[0], "tentativo": total_attempts,
                       "ritentato": fixable and round_ == 1, "messaggio": problem[:MESSAGE_LIMIT],
                       **({"risposta_grezza": text[:RAW_LIMIT]} if text is not None else {})})
            if not fixable or round_ == 2:
                raise AIInvalidResponse(problem.split(":")[0], self.point, chosen, total_attempts, problem)
            print(f"RISPOSTA NON VALIDA ({self.point}): chiedo una correzione.")
            contents = _with_correction(contents, problem)
        raise AssertionError("non raggiungibile")

    def embed_content(self, *, model: str | None = None, contents: Any, config: Any = None) -> Any:
        chosen = self.settings.embedding_model
        timeout = self.settings.timeout_for(EMBEDDING_POINT)
        response, _ = self._call("embed", chosen, lambda: self.provider.embed(
            model=chosen, contents=contents, config=config, timeout=timeout))
        return response

    def _limit_output(self, config: Any) -> Any:
        limit = self.settings.max_output_tokens
        if limit <= 0:
            return config
        if config is None:
            from google.genai import types

            return types.GenerateContentConfig(max_output_tokens=limit)
        if isinstance(config, dict):
            return {"max_output_tokens": limit, **config}
        if getattr(config, "max_output_tokens", None):
            return config
        return config.model_copy(update={"max_output_tokens": limit})


def ai_client(point: str, api_key: str, *, settings: AISettings | None = None,
              provider: Provider | None = None, **options: Any) -> AIClient:
    """Client per un punto di chiamata (es. "foto", "caratteristiche", "vettori")."""
    settings = settings or ai_settings()
    if provider is None:
        chosen = settings.provider_for(point)
        factory = PROVIDERS.get(chosen)
        if factory is None:
            raise AIError("fornitore sconosciuto", point, "-", 0,
                          f"IA_FORNITORE={chosen} non e' tra quelli disponibili: {', '.join(PROVIDERS)}")
        if chosen in PROVIDER_KEYS:
            api_key = str(settings.values.get(PROVIDER_KEYS[chosen], "") or "").strip()
            if not api_key:
                raise AIError("chiave mancante", point, settings.model_for(point), 0,
                              f"Manca {PROVIDER_KEYS[chosen]} nel .env per il fornitore {chosen}.")
        provider = factory(api_key)
    return AIClient(point, provider, settings, **options)
