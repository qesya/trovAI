"""Diagnosi delle chiamate all'IA: tipi di errore, esiti, registro e riepilogo."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from trovai_pipeline import diagnosi_ia as d


@pytest.mark.parametrize("message, kind", [
    ("429 RESOURCE_EXHAUSTED. Quota exceeded for metric generate_content_free_tier_requests, limit: 15", "429 limite al minuto"),
    ("429 RESOURCE_EXHAUSTED GenerateRequestsPerDayPerProjectPerModel-FreeTier", "429 quota giornaliera"),
    ("503 UNAVAILABLE. The model is overloaded.", "503 servizio sovraccarico"),
    ("500 INTERNAL. An internal error has occurred.", "5xx errore di Google"),
    ("ReadTimeout: The read operation timed out", "timeout"),
    ("ConnectError: [Errno 11001] getaddrinfo failed", "rete"),
    ("400 INVALID_ARGUMENT. Unable to process input image.", "400 richiesta non valida"),
    ("403 PERMISSION_DENIED", "401/403 chiave o permesso"),
    ("404 NOT_FOUND. models/gemini-9 is not found", "404 modello non trovato"),
    ("qualcosa di strano", "altro (RuntimeError)"),
])
def test_tipi_di_errore(message, kind):
    assert d.error_kind(RuntimeError(message)) == kind


def _response(text, finish="STOP", block=None, candidates=1):
    cands = [SimpleNamespace(finish_reason=SimpleNamespace(name=finish))] * candidates
    feedback = SimpleNamespace(block_reason=SimpleNamespace(name=block)) if block else None
    return SimpleNamespace(text=text, candidates=cands, prompt_feedback=feedback,
                           usage_metadata=SimpleNamespace(prompt_token_count=10, candidates_token_count=5))


def test_esiti_della_risposta():
    ok = {"metodo": "generate_content", **d.response_facts(_response('[{"a": 1}]'), True)}
    assert d.outcome_of(ok) == "ok" and ok["token_out"] == 5
    cut = {"metodo": "generate_content", **d.response_facts(_response('[{"a": ', "MAX_TOKENS"), True)}
    assert d.outcome_of(cut) == "troncata (spazio di uscita finito)" and cut["risposta_grezza"] == '[{"a": '
    bad = {"metodo": "generate_content", **d.response_facts(_response("non json"), True)}
    assert d.outcome_of(bad) == "JSON non valido"
    blocked = {"metodo": "generate_content", **d.response_facts(_response(None, block="SAFETY", candidates=0), True)}
    assert d.outcome_of(blocked) == "bloccata (SAFETY)"
    empty = {"metodo": "generate_content", **d.response_facts(_response("", candidates=0), False)}
    assert d.outcome_of(empty) == "nessun candidato"
    assert d.outcome_of({"metodo": "embed_content"}) == "ok"


def test_punto_di_chiamata_salta_gli_aiutanti():
    frames = [SimpleNamespace(filename="C:\\x\\trovai_pipeline\\gemini.py", name="call_with_retry"),
              SimpleNamespace(filename="/x/trovai_pipeline/catalog_features.py", name="generate"),
              SimpleNamespace(filename="/x/trovai_pipeline/eval_catalog.py", name="main")]
    assert d.call_point(frames) == "catalog_features.py:generate"
    assert d.call_point([SimpleNamespace(filename="/lib/x.py", name="f")]) == "sconosciuto"


def test_immagini_contate():
    part = SimpleNamespace(inline_data=b"x", parts=None)
    assert d.count_images(["testo", part, [part]]) == 2
    assert d.count_images("solo testo") == 0


def test_registra_e_rilancia_lo_stesso_errore(tmp_path, monkeypatch):
    from google.genai import models

    calls = iter([_response('{"ok": true}'), RuntimeError("503 UNAVAILABLE")])

    def fake(self, *, model, contents, config=None):
        item = next(calls)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(models.Models, "generate_content", fake)
    log = tmp_path / "r.jsonl"
    restore = d.install(d.Recorder(log))
    try:
        config = SimpleNamespace(response_mime_type="application/json")
        assert models.Models.generate_content(None, model="m", contents="x", config=config).text == '{"ok": true}'
        with pytest.raises(RuntimeError, match="503"):
            models.Models.generate_content(None, model="m", contents="x", config=config)
    finally:
        restore()
    assert models.Models.generate_content is fake
    records = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert [r["esito"] for r in records] == ["ok", "503 servizio sovraccarico"]
    assert all(r["punto"] == "test_diagnosi_ia.py:test_registra_e_rilancia_lo_stesso_errore" or r["punto"] == "sconosciuto"
               for r in records)


def test_riepilogo_per_punto_e_per_tipo(tmp_path):
    records = [
        {"punto": "a.py:f", "modello": "m", "durata_s": 1.0, "esito": "ok"},
        {"punto": "a.py:f", "modello": "m", "durata_s": 3.0, "esito": "JSON non valido", "risposta_grezza": "[{"},
        {"punto": "b.py:g", "modello": "e", "durata_s": 0.5, "esito": "429 limite al minuto", "messaggio": "429 x"},
        {"punto": "b.py:g", "modello": "e", "durata_s": 0.5, "esito": "429 limite al minuto", "messaggio": "429 y"},
    ]
    result = d.summary(records)
    assert result["chiamate"] == 4 and result["problemi"] == 3
    first = result["punti"][0]
    assert first["punto"] == "b.py:g" and first["tasso"] == 1.0
    assert result["tipi"][0] == {"tipo": "429 limite al minuto", "punto": "b.py:g", "volte": 2, "esempio": "429 x"}
    log = tmp_path / "out.txt"
    log.write_text("PAUSA QUOTA: attendo 30s e ritento (1/4).\nok\nPAUSA QUOTA: attendo 45s e ritento (2/4).\n",
                   encoding="utf-8")
    text = d.render(result, d.log_lines(log))
    assert "| a.py:f | m | 2 | 1 | 50% |" in text
    assert "2  PAUSA QUOTA: attendo Ns e ritento (N/N)." in text


def test_riga_di_comando(tmp_path, capsys):
    log = tmp_path / "r.jsonl"
    log.write_text(json.dumps({"punto": "a.py:f", "modello": "m", "durata_s": 1, "esito": "ok"}) + "\n", encoding="utf-8")
    assert d.main(["riepilogo", str(log)]) == 0
    assert "CHIAMATE ALL'IA: 1, con problemi: 0 (0%)" in capsys.readouterr().out


def test_registra_passa_gli_argomenti_al_comando(tmp_path, monkeypatch, capsys):
    (tmp_path / "comando_finto.py").write_text(
        "import sys\nprint('ARGOMENTI', sys.argv[1:])\nraise SystemExit(3)\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    code = d.main(["registra", "--registro", str(tmp_path / "r.jsonl"), "comando_finto",
                   "--apply", "--schema", "trovai_diag"])
    out = capsys.readouterr().out
    assert code == 3
    assert "ARGOMENTI ['--apply', '--schema', 'trovai_diag']" in out
    assert "0 chiamate registrate" in out


def test_uscita_salvata_da_powershell_in_utf16(tmp_path):
    log = tmp_path / "out.txt"
    log.write_bytes("PAUSA GEMINI OCCUPATO: attendo 15s\n".encode("utf-16"))
    assert d.log_lines(log) == {"PAUSA GEMINI OCCUPATO: attendo Ns": 1}
