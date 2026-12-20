"""La connessione a PostgreSQL si riprende da sola quando cade (rete, pooler di Supabase)."""

from __future__ import annotations

from trovai_pipeline.database import connect_database


def _kill(settings, pid: int) -> None:
    with connect_database(settings) as other:
        other.execute("SELECT pg_terminate_backend(?)", (pid,))


def test_lost_connection_reconnects_and_keeps_saved_work(database, capsys):
    conn = connect_database(database)
    try:
        conn.execute("CREATE TABLE prova_connessione (n INTEGER)")
        conn.execute("INSERT INTO prova_connessione VALUES (1)")
        conn.commit()
        conn.execute("INSERT INTO prova_connessione VALUES (2)")  # non salvato
        pid = conn.execute("SELECT pg_backend_pid()").fetchone()[0]
        _kill(database, pid)
        try:
            conn.execute("INSERT INTO prova_connessione VALUES (3)")
            raise AssertionError("la connessione doveva essere caduta")
        except Exception:
            conn.rollback()  # come fa il ciclo delle foto: nessun errore, nuova connessione
        assert "riconnesso" in capsys.readouterr().out
        conn.execute("INSERT INTO prova_connessione VALUES (4)")
        conn.commit()
        assert [r[0] for r in conn.execute("SELECT n FROM prova_connessione ORDER BY n").fetchall()] == [1, 4]
    finally:
        conn.close()


def test_connection_dropped_between_transactions_reopens(database):
    conn = connect_database(database)
    try:
        conn.execute("SELECT 1")
        conn.commit()
        pid = conn.execute("SELECT pg_backend_pid()").fetchone()[0]
        conn.commit()
        _kill(database, pid)
        # La caduta si scopre alla prima istruzione della transazione: nessun lavoro perso,
        # quindi ci si riconnette e la si ripete da sola (era il crash di eval_catalog).
        assert conn.execute("SELECT 1").fetchone()[0] == 1
    finally:
        conn.close()


def test_first_write_after_a_long_wait_survives_a_dead_connection(database, capsys):
    conn = connect_database(database)
    try:
        conn.execute("CREATE TABLE prova_attesa (n INTEGER)")
        conn.commit()
        pid = conn.execute("SELECT pg_backend_pid()").fetchone()[0]
        conn.commit()  # nessuna transazione aperta durante l'attesa di Gemini
        _kill(database, pid)
        conn.execute("DELETE FROM prova_attesa WHERE n = ?", (1,))
        conn.execute("INSERT INTO prova_attesa VALUES (2)")
        conn.commit()
        assert "riconnesso" in capsys.readouterr().out
        assert conn.execute("SELECT n FROM prova_attesa").fetchall() == [(2,)]
    finally:
        conn.close()


def test_writes_interrupted_halfway_are_done_again_once(database, capsys):
    from trovai_pipeline.database import write_with_reconnect

    conn = connect_database(database)
    calls = {"n": 0}
    try:
        conn.execute("CREATE TABLE prova_meta (n INTEGER)")
        conn.commit()

        def write() -> str:
            calls["n"] += 1
            conn.execute("INSERT INTO prova_meta VALUES (1)")
            if calls["n"] == 1:  # la connessione cade a meta' della transazione
                _kill(database, conn.execute("SELECT pg_backend_pid()").fetchone()[0])
            conn.execute("INSERT INTO prova_meta VALUES (2)")
            return "fatto"

        assert write_with_reconnect(conn, write) == "fatto"
        assert calls["n"] == 2
        assert "la rifaccio" in capsys.readouterr().out
        assert [r[0] for r in conn.execute("SELECT n FROM prova_meta ORDER BY n").fetchall()] == [1, 2]
    finally:
        conn.close()


def test_other_errors_are_not_repeated(database):
    import psycopg
    import pytest

    from trovai_pipeline.database import write_with_reconnect

    conn = connect_database(database)
    try:
        with pytest.raises(psycopg.errors.UndefinedTable):
            write_with_reconnect(conn, lambda: conn.execute("INSERT INTO tabella_che_non_esiste VALUES (1)"))
        conn.rollback()
        assert conn.execute("SELECT 1").fetchone()[0] == 1
    finally:
        conn.close()


def test_reconnect_waits_while_internet_is_down(database, monkeypatch, capsys):
    import psycopg

    from trovai_pipeline.database import PostgresConnection

    conn = connect_database(database)
    real_open = PostgresConnection._open
    failures = {"left": 2}
    waits: list[float] = []

    def flaky_open(self):
        if failures["left"]:
            failures["left"] -= 1
            raise psycopg.OperationalError("failed to resolve host: getaddrinfo failed")
        return real_open(self)

    try:
        monkeypatch.setattr(PostgresConnection, "_open", flaky_open)
        monkeypatch.setattr(PostgresConnection, "_sleep", staticmethod(waits.append))
        conn._connection.close()
        conn.rollback()
        assert waits == [10, 20]
        assert conn.execute("SELECT 1").fetchone()[0] == 1
        assert "internet assente" in capsys.readouterr().out
    finally:
        conn.close()


def test_reconnect_gives_up_with_a_clear_message(database, monkeypatch):
    import psycopg
    import pytest

    from trovai_pipeline.database import DatabaseConfigurationError, PostgresConnection

    conn = connect_database(database)

    def down(self):
        raise psycopg.OperationalError("getaddrinfo failed")

    monkeypatch.setattr(PostgresConnection, "_open", down)
    monkeypatch.setattr(PostgresConnection, "_sleep", staticmethod(lambda s: None))
    conn._connection.close()
    with pytest.raises(DatabaseConfigurationError, match="non e' raggiungibile"):
        conn.rollback()


def test_schema_preparation_survives_a_drop_halfway(database, capsys):
    """Su uno schema nuovo la preparazione e' lunga: se la connessione cade a meta' si rifa' da
    capo (era l'arresto della diagnosi su trovai_diag)."""
    from trovai_pipeline.database import prepare_schema

    conn = connect_database(database)
    calls = {"n": 0}
    try:
        def first(c) -> None:
            c.execute("CREATE TABLE IF NOT EXISTS prova_schema_a (n INTEGER)")

        def second(c) -> None:
            calls["n"] += 1
            if calls["n"] == 1:
                _kill(database, c.execute("SELECT pg_backend_pid()").fetchone()[0])
            c.execute("CREATE TABLE IF NOT EXISTS prova_schema_b (n INTEGER)")

        prepare_schema(conn, first, second)
        assert calls["n"] == 2
        assert "la rifaccio" in capsys.readouterr().out
        tables = {r[0] for r in conn.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_name LIKE 'prova_schema_%'").fetchall()}
        assert tables == {"prova_schema_a", "prova_schema_b"}
    finally:
        conn.close()


def test_a_database_drop_that_does_not_recover_shows_a_simple_message(capsys):
    import psycopg
    import pytest

    from trovai_pipeline.database import stop_cleanly

    def broken():
        raise psycopg.OperationalError("consuming input failed: server closed the connection unexpectedly")

    with pytest.raises(SystemExit) as stop:
        stop_cleanly(broken, "python -m trovai_pipeline.eval_catalog --apply")
    out = capsys.readouterr().out
    assert stop.value.code == 1
    assert "INTERROTTO: la connessione al database e' caduta" in out and "consuming input" not in out
    assert "rilancia: python -m trovai_pipeline.eval_catalog --apply" in out
