"""Chiave di riserva di Gemini (GEMINI_FALLBACK_API_KEY)."""

from __future__ import annotations

from trovai_pipeline import gemini as gemini_module


class _Models:
    def __init__(self, name, log, fail=None):
        self.name, self.log, self.fail = name, log, fail

    def generate_content(self, **kwargs):
        self.log.append(self.name)
        if self.fail:
            raise RuntimeError(self.fail)
        return f"risposta {self.name}"

    embed_content = generate_content


class _Client:
    def __init__(self, key, log, failures):
        self.models = _Models(key, log, failures.get(key))


def _client(failures, fallback="riserva"):
    log: list[str] = []
    client = gemini_module.gemini_client("principale", fallback_key=fallback,
                                         factory=lambda key: _Client(key, log, failures))
    return client, log


def test_fallback_key_on_busy_or_quota(capsys):
    client, log = _client({"principale": "503 UNAVAILABLE"})
    assert client.models.generate_content(model="m") == "risposta riserva"
    assert log == ["principale", "riserva"] and "chiave di riserva" in capsys.readouterr().out
    client, log = _client({"principale": "429 RESOURCE_EXHAUSTED"})
    assert client.models.embed_content(model="m") == "risposta riserva"


def test_fallback_not_used_for_other_errors_or_when_primary_works():
    client, log = _client({"principale": "400 INVALID_ARGUMENT"})
    try:
        client.models.generate_content(model="m")
        raise AssertionError("l'errore doveva arrivare")
    except RuntimeError as exc:
        assert "400" in str(exc)
    assert log == ["principale"]
    client, log = _client({})
    assert client.models.generate_content(model="m") == "risposta principale" and log == ["principale"]


def test_both_keys_busy_goes_back_to_the_usual_retries():
    client, log = _client({"principale": "503", "riserva": "503 UNAVAILABLE"})
    calls = {"n": 0}

    def action():
        calls["n"] += 1
        return client.models.generate_content(model="m")

    try:
        gemini_module.call_with_retry(action, max_retries=2, sleep=lambda s: None)
    except RuntimeError:
        pass
    assert calls["n"] == 2 and log == ["principale", "riserva", "principale", "riserva"]


def test_no_fallback_key_or_same_key_means_plain_client():
    made = []
    plain = gemini_module.gemini_client("k", fallback_key="", factory=lambda key: made.append(key) or key)
    assert plain == "k"
    same = gemini_module.gemini_client("k", fallback_key="k", factory=lambda key: key)
    assert same == "k"


def test_fallback_key_read_from_env(monkeypatch):
    monkeypatch.setenv("GEMINI_FALLBACK_API_KEY", "riserva-env")
    assert gemini_module.fallback_api_key() == "riserva-env"


def test_invalid_fallback_key_is_dropped_and_primary_error_goes_on(capsys):
    client, log = _client({"principale": "503 UNAVAILABLE", "riserva": "400 API_KEY_INVALID API key not valid"})
    try:
        client.models.generate_content(model="m")
        raise AssertionError("l'errore doveva arrivare")
    except RuntimeError as exc:
        assert "503" in str(exc)  # l'errore della principale: call_with_retry fa pause e tentativi
    out = capsys.readouterr().out
    assert "CHIAVE DI RISERVA RIFIUTATA" in out and "chiave non valida" in out
    # Dalla seconda volta la riserva non si prova piu'.
    try:
        client.models.generate_content(model="m")
    except RuntimeError:
        pass
    assert log == ["principale", "riserva", "principale"]
