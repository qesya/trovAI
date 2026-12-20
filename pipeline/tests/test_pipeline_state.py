"""Stato della pipeline per prodotto: fatto, fallito, da rivedere, --solo-falliti, riepilogo."""

from __future__ import annotations

from collections import Counter

import pytest

from conftest import query
from trovai_pipeline import awin_sync, pipeline_state
from trovai_pipeline.ai_client import AIError
from trovai_pipeline.database import connect_database
from trovai_pipeline.image_embeddings import DIMENSIONS
from trovai_pipeline.pipeline_state import DONE, FAILED, REVIEW, StepState, render_summary, state_counts
from trovai_pipeline.text_embeddings import enrich_catalog_texts


@pytest.fixture(autouse=True)
def normal_mode():
    pipeline_state.set_only_failed(False)
    yield
    pipeline_state.set_only_failed(False)


def _states(database):
    return {item: (status, attempts, kind) for item, status, attempts, kind in query(
        database, "SELECT item, status, attempts, error_kind FROM pipeline_step_state ORDER BY item")}


def test_fallito_poi_da_rivedere_poi_rilanciato_con_solo_falliti(database, capsys):
    with connect_database(database) as conn:
        state = StepState(conn, "prova", model="m", prompt_version="v1", attempts_limit=2)
        state.done(["1"])
        state.failed(["2"], AIError("503 servizio sovraccarico", "foto", "m", 8, "503 UNAVAILABLE"))
        conn.commit()
        assert _states(database) == {"1": (DONE, 0, None), "2": (FAILED, 1, "503 servizio sovraccarico")}
        assert state.selects("1") and state.selects("2") and state.selects("nuovo")

        assert state.failed(["2"], "nessuna risposta per questo prodotto") == ["2"]
        conn.commit()
        assert _states(database)["2"] == (REVIEW, 2, "nessuna risposta per questo prodotto")
        assert "DA RIVEDERE (prova): 2 dopo 2 tentativi falliti" in capsys.readouterr().out
        assert not state.selects("2")  # esecuzione normale: la pipeline prosegue senza

        pipeline_state.set_only_failed(True)
        again = StepState(conn, "prova", attempts_limit=2)  # stato riletto dal database
        assert again.selects("2") and not again.selects("1") and not again.selects("nuovo")
        again.done(["2"])
        conn.commit()
    assert _states(database)["2"] == (DONE, 0, None)


def test_riepilogo_per_passaggio_con_chiamate_token_e_costo():
    counts = {"foto": {"fatti": 97, "falliti": Counter({"503 servizio sovraccarico": 2, "ValueError": 1}),
                       "da_rivedere": ["29"]}}
    usage = {("foto", "flash"): {"chiamate": 100, "errori": 3, "token_in": 2_000_000, "token_out": 500_000}}
    text = render_summary(counts, usage, 12.34, {})
    assert "durata: 12.3 minuti" in text
    assert "foto (vettori e tag visivi): fatti 97, falliti 3 (503 servizio sovraccarico 2, ValueError 1), " \
           "da rivedere 1: 29" in text
    assert "chiamate all'IA: 100 (errori 3), token in ingresso 2000000, in uscita 500000" in text
    assert "costo stimato: 0 (piano gratuito" in text
    priced = render_summary(counts, usage, 1, {"GEMINI_INPUT_PRICE_PER_MTOK": "0.1", "GEMINI_OUTPUT_PRICE_PER_MTOK": "0.4"})
    assert "costo stimato della generazione: 0.4000" in priced


def test_testi_falliti_registrati_saltati_e_ripresi(database, feed, make_row, monkeypatch):
    """Integrazione: un testo che fallisce ha il suo motivo, dopo N tentativi si salta, con
    --solo-falliti si riprende solo lui."""
    monkeypatch.setenv("PIPELINE_TENTATIVI_PRODOTTO", "2")
    feed([make_row(id="t-1", title="Felpa Basic Grigia"), make_row(id="t-2", title="Felpa Rotta Rossa")])
    awin_sync.bootstrap_clean_catalog(limit=10, ai_limit=0, export_csv=None, replace_catalog=True)
    calls: list[str] = []

    def embed(text: str) -> list[float]:
        calls.append(text)
        if "Rotta" in text:
            raise RuntimeError("400 INVALID_ARGUMENT testo non accettato")
        return [0.01] * DIMENSIONS

    for _ in range(2):
        with connect_database(database) as conn:
            enrich_catalog_texts(conn, embed)
    states = _states(database)
    assert sorted(s[0] for s in states.values()) == sorted([DONE, REVIEW])
    assert [s for s in states.values() if s[0] == REVIEW][0][2] == "400 richiesta non valida"

    calls.clear()
    with connect_database(database) as conn:
        stats = enrich_catalog_texts(conn, embed)  # normale: il "da rivedere" si salta, l'altro e' riusato
    assert not any("Rotta" in text for text in calls) and stats.text_failed == 0

    pipeline_state.set_only_failed(True)
    with connect_database(database) as conn:
        stats = enrich_catalog_texts(conn, lambda text: [0.02] * DIMENSIONS)
        counts = state_counts(conn)
    assert stats.offers == 1 and stats.text_embeddings_new == 1
    assert counts["testi"]["fatti"] == 2 and not counts["testi"]["falliti"]


def test_riepilogo_legge_la_pulizia_del_feed(database):
    with connect_database(database) as conn:
        conn.execute("CREATE TABLE feed_ai_jobs (content_hash TEXT PRIMARY KEY, status TEXT, attempts INT, "
                     "updated_at TEXT)")
        conn.executemany("INSERT INTO feed_ai_jobs VALUES (?, ?, 1, 'x')", [("a", "done"), ("b", "failed")])
        counts = state_counts(conn)
    assert counts["pulizia_feed"]["fatti"] == 1 and sum(counts["pulizia_feed"]["falliti"].values()) == 1


def test_solo_falliti_senza_niente_da_rifare_si_ferma_subito(database, capsys):
    """--solo-falliti: se nessun prodotto e' fallito o da rivedere, si dice e non si rifa' niente."""
    from trovai_pipeline.pipeline_state import items_to_redo, nothing_to_redo

    # Database nuovo: la tabella dello stato non c'e' ancora (e non viene creata).
    assert nothing_to_redo(database)
    assert "NIENTE DA RIFARE" in capsys.readouterr().out
    with connect_database(database) as conn:
        assert items_to_redo(conn) == {}
        state = StepState(conn, "foto")
        state.done(["1", "2"])
        conn.commit()
    assert nothing_to_redo(database)  # tutti fatti: niente da rifare

    with connect_database(database) as conn:
        state = StepState(conn, "caratteristiche", attempts_limit=1)
        state.failed(["3"], "nessuna risposta per questo prodotto")  # da rivedere
        StepState(conn, "foto").failed(["2"], "timeout")
        conn.commit()
        assert items_to_redo(conn) == {"caratteristiche": 1, "foto": 1}
    capsys.readouterr()
    assert not nothing_to_redo(database)
    assert "Da rifare: caratteristiche e grafiche 1, foto (vettori e tag visivi) 1" in capsys.readouterr().out
