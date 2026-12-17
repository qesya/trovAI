"""Ritmo delle richieste e ritentativi per le chiamate Gemini.

Unica implementazione condivisa da import feed, titoli, immagini e test
isolato: prima ogni script aveva una propria variante leggermente diversa.
"""

from __future__ import annotations

import re
import time
from typing import Any, Callable, TypeVar

T = TypeVar("T")

# Free Tier Flash-Lite: 15 richieste/minuto -> una ogni 4,3 secondi.
FREE_TIER_INTERVAL_SECONDS = 4.3
MAX_RETRIES = 4
DEFAULT_RATE_LIMIT_WAIT_SECONDS = 30.0


class RateLimiter:
    """Garantisce un intervallo minimo tra due richieste consecutive."""

    def __init__(self, interval_seconds: float = FREE_TIER_INTERVAL_SECONDS,
                 *, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.interval_seconds = interval_seconds
        self._clock = clock
        self._sleep = sleep
        self._last_request_at: float | None = None

    def wait(self) -> None:
        if self._last_request_at is not None:
            elapsed = self._clock() - self._last_request_at
            if elapsed < self.interval_seconds:
                self._sleep(self.interval_seconds - elapsed)
        self._last_request_at = self._clock()


def is_rate_limit_error(error: Exception) -> bool:
    message = str(error)
    return "429" in message or "resource_exhausted" in message.lower()


# Errori temporanei di Google (modello sovraccarico, errore interno): si riprova
# dopo una pausa crescente. Sono frequenti nei momenti di picco e passano da soli.
SERVER_BUSY_WAIT_SECONDS = 15.0


def is_temporary_server_error(error: Exception) -> bool:
    message = str(error)
    return bool(re.search(r"\b(500|502|503|504)\b", message)) or any(
        word in message for word in ("UNAVAILABLE", "INTERNAL", "DEADLINE_EXCEEDED"))


# Internet caduto o connessione interrotta: si aspetta e si riprova, come per il database.
NETWORK_WAIT_SECONDS = 10.0
# Errori temporanei (Gemini occupato, internet assente): piu' tentativi, attese fino a qualche minuto.
TEMPORARY_MAX_RETRIES = 8
MAX_WAIT_SECONDS = 120.0
_NETWORK_WORDS = ("getaddrinfo", "connecterror", "connecttimeout", "readtimeout", "connection reset",
                  "connection aborted", "connection refused", "network is unreachable", "timed out",
                  "remoteprotocolerror", "server disconnected", "temporary failure in name resolution")


def is_network_error(error: Exception) -> bool:
    text = f"{type(error).__name__} {error}".lower()
    return isinstance(error, (ConnectionError, TimeoutError)) or any(word in text for word in _NETWORK_WORDS)


def is_temporary_error(error: Exception) -> bool:
    return is_network_error(error) or (is_temporary_server_error(error) and not is_rate_limit_error(error))


def retry_delay(error: Exception, *, minimum: float,
                default: float = DEFAULT_RATE_LIMIT_WAIT_SECONDS, attempt: int = 1) -> float | None:
    """Secondi da attendere prima di riprovare; None se l'errore non va ritentato."""
    if is_network_error(error):
        return max(min(NETWORK_WAIT_SECONDS * attempt, MAX_WAIT_SECONDS / 2), minimum)
    if is_temporary_server_error(error) and not is_rate_limit_error(error):
        return max(min(SERVER_BUSY_WAIT_SECONDS * attempt, MAX_WAIT_SECONDS), minimum)
    if not is_rate_limit_error(error):
        return None
    match = re.search(r"retry in\s+([0-9.]+)\s*s", str(error), flags=re.IGNORECASE)
    return max(float(match.group(1)) + 1.0, minimum) if match else max(default, minimum)


def call_with_retry(action: Callable[[], T], *, limiter: RateLimiter | None = None,
                    minimum_wait: float = FREE_TIER_INTERVAL_SECONDS,
                    default_wait: float = DEFAULT_RATE_LIMIT_WAIT_SECONDS,
                    max_retries: int | None = None,
                    sleep: Callable[[float], None] | None = None) -> T:
    """Esegue ``action`` rispettando il ritmo e ritentando solo errori temporanei:
    limiti di quota (429), modello sovraccarico o errore interno di Google (500/503) e internet
    assente. Senza ``max_retries``: 4 tentativi per la quota, 8 per gli altri (qualche minuto).

    Gli altri errori vengono rilanciati subito: devono essere visibili, non
    trasformati in un risultato vuoto.
    """
    attempt = 0
    while True:
        attempt += 1
        if limiter is not None:
            limiter.wait()
        try:
            return action()
        except Exception as exc:
            delay = retry_delay(exc, minimum=minimum_wait, default=default_wait, attempt=attempt)
            limit = max_retries or (TEMPORARY_MAX_RETRIES if is_temporary_error(exc) else MAX_RETRIES)
            if delay is None or attempt >= limit:
                raise
            reason = ("CONNESSIONE ASSENTE (internet?)" if is_network_error(exc)
                      else "QUOTA" if is_rate_limit_error(exc) else "GEMINI OCCUPATO")
            print(f"PAUSA {reason}: attendo {delay:.0f}s e ritento ({attempt}/{limit}).")
            (sleep or time.sleep)(delay)



# ---------------------------------------------------------------------------
# Chiave di riserva (GEMINI_FALLBACK_API_KEY): se la chiave principale e' al limite (429) o
# Gemini e' occupato o in errore (500/503), la stessa richiesta si ripete subito con la chiave
# di riserva. Utile soprattutto se la riserva e' di un altro progetto Google o a pagamento
# (le richieste pagate hanno la precedenza quando Gemini e' occupato).

FALLBACK_KEY_NAME = "GEMINI_FALLBACK_API_KEY"


def should_use_fallback(error: Exception) -> bool:
    return is_rate_limit_error(error) or is_temporary_server_error(error)


def _short_reason(error: Exception) -> str:
    message = str(error)
    if "API_KEY_INVALID" in message or "API key not valid" in message:
        return "chiave non valida"
    if "PERMISSION_DENIED" in message or "403" in message:
        return "chiave senza permesso per Gemini"
    return message[:80]


class _FallbackModels:
    def __init__(self, primary: Any, fallback: Any):
        self._primary = primary
        self._fallback = fallback

    def _call(self, name: str, *args: Any, **kwargs: Any) -> Any:
        try:
            return getattr(self._primary.models, name)(*args, **kwargs)
        except Exception as exc:
            if not should_use_fallback(exc) or self._fallback is None:
                raise
            reason = "al limite" if is_rate_limit_error(exc) else "occupata"
            print(f"CHIAVE GEMINI PRINCIPALE {reason.upper()}: uso la chiave di riserva.")
            try:
                return getattr(self._fallback.models, name)(*args, **kwargs)
            except Exception as fallback_exc:
                if should_use_fallback(fallback_exc):
                    # Occupata anche la riserva: l'errore arriva a call_with_retry (pause e tentativi).
                    raise
                # Riserva rifiutata (chiave non valida, non abilitata...): non si usa piu' e
                # continua il lavoro normale con la principale (pause e tentativi).
                print("CHIAVE DI RISERVA RIFIUTATA da Google (" + _short_reason(fallback_exc) + "): "
                      "la ignoro fino alla fine. Controlla GEMINI_FALLBACK_API_KEY nel file .env.")
                self._fallback = None
                raise exc from None

    def generate_content(self, *args: Any, **kwargs: Any) -> Any:
        return self._call("generate_content", *args, **kwargs)

    def embed_content(self, *args: Any, **kwargs: Any) -> Any:
        return self._call("embed_content", *args, **kwargs)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._primary.models, name)


class FallbackClient:
    """Client Gemini con chiave di riserva: stesso uso di ``genai.Client``."""

    def __init__(self, primary: Any, fallback: Any):
        self._primary = primary
        self.models = _FallbackModels(primary, fallback)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._primary, name)


def fallback_api_key() -> str | None:
    from trovai_pipeline.config import load_secrets

    value = load_secrets().get(FALLBACK_KEY_NAME)
    return str(value).strip() if value and str(value).strip() else None


def gemini_client(api_key: str, *, factory: Callable[[str], Any] | None = None,
                  fallback_key: str | None = None) -> Any:
    """``genai.Client`` per ``api_key``; con GEMINI_FALLBACK_API_KEY (diversa) anche la riserva."""
    if factory is None:
        from google import genai

        def factory(key: str) -> Any:
            return genai.Client(api_key=key)
    fallback = fallback_key if fallback_key is not None else fallback_api_key()
    primary = factory(api_key)
    if not fallback or fallback == api_key:
        return primary
    return FallbackClient(primary, factory(fallback))
