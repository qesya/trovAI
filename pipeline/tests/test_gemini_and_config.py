from __future__ import annotations

import pytest

from trovai_pipeline import config
from trovai_pipeline.gemini import RateLimiter, call_with_retry, retry_delay


class FakeClock:
    def __init__(self):
        self.now = 100.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


# --- Rate limit e ritentativi -------------------------------------------------------

def test_rate_limiter_spaces_requests():
    clock = FakeClock()
    limiter = RateLimiter(4.3, clock=clock, sleep=clock.sleep)
    limiter.wait()           # prima richiesta: nessuna attesa
    clock.now += 1.0
    limiter.wait()           # 1s dopo: attende i 3,3s mancanti
    assert clock.sleeps == [pytest.approx(3.3)]


def test_retry_delay_reads_google_hint():
    error = RuntimeError("429 RESOURCE_EXHAUSTED. Please retry in 12.5s.")
    assert retry_delay(error, minimum=4.3) == pytest.approx(13.5)


def test_retry_delay_default_and_non_quota_errors():
    assert retry_delay(RuntimeError("429 Too Many Requests"), minimum=4.3, default=30) == 30
    assert retry_delay(ValueError("JSON non valido"), minimum=4.3) is None


def test_call_with_retry_retries_only_quota_errors():
    calls = {"n": 0}
    sleeps: list[float] = []

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("429 resource_exhausted retry in 1s")
        return "ok"

    assert call_with_retry(flaky, minimum_wait=0, sleep=sleeps.append) == "ok"
    assert calls["n"] == 3
    assert sleeps == [2.0, 2.0]


def test_temporary_server_errors_are_retried_with_growing_pauses():
    busy = RuntimeError("503 UNAVAILABLE. {'error': {'code': 503, 'status': 'UNAVAILABLE'}}")
    internal = RuntimeError("500 INTERNAL. {'error': {'code': 500, 'status': 'INTERNAL'}}")
    assert retry_delay(busy, minimum=4.3, attempt=1) == 15
    assert retry_delay(internal, minimum=4.3, attempt=2) == 30
    calls, sleeps = [], []

    def flaky():
        calls.append(1)
        if len(calls) < 3:
            raise busy if len(calls) == 1 else internal
        return "ok"

    assert call_with_retry(flaky, minimum_wait=0, sleep=sleeps.append) == "ok"
    assert sleeps == [15, 30]


def test_call_with_retry_raises_other_errors_immediately():
    calls = {"n": 0}

    def broken():
        calls["n"] += 1
        raise ValueError("risposta non valida")

    with pytest.raises(ValueError):
        call_with_retry(broken, sleep=lambda _: None)
    assert calls["n"] == 1


def test_call_with_retry_gives_up_after_max_retries():
    def always_quota():
        raise RuntimeError("429")

    with pytest.raises(RuntimeError):
        call_with_retry(always_quota, max_retries=3, sleep=lambda _: None)


# --- Configurazione -------------------------------------------------------------------

def _without_test_ai_settings(values):
    """I test impostano IA_* (nessuna pausa del client IA): qui contano solo le altre chiavi."""
    return {key: value for key, value in values.items() if not key.startswith("IA_")}


def test_load_secrets_without_file_or_env_is_empty():
    assert _without_test_ai_settings(config.load_secrets()) == {}


def test_legacy_secrets_are_ignored(tmp_path):
    (tmp_path / ".streamlit").mkdir()
    (tmp_path / ".streamlit" / "secrets.toml").write_text('POSTGRES_HOST = "db.local"\nALTRO = "x"\n')
    assert _without_test_ai_settings(config.load_secrets()) == {}


def test_env_overrides_file(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("POSTGRES_HOST=db.local\n")
    monkeypatch.setenv("POSTGRES_HOST", "db.cloud")
    monkeypatch.setenv("GEMINI_FEED_API_KEY", "  chiave  ")
    monkeypatch.setenv("PATH_NON_PERTINENTE", "x")
    values = config.load_secrets()
    assert values["POSTGRES_HOST"] == "db.cloud"
    assert values["GEMINI_FEED_API_KEY"] == "chiave"
    assert "PATH_NON_PERTINENTE" not in values


def test_empty_env_value_does_not_override(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("POSTGRES_HOST=db.local\n")
    monkeypatch.setenv("POSTGRES_HOST", "")
    assert config.load_secrets()["POSTGRES_HOST"] == "db.local"


def test_custom_env_file(tmp_path, monkeypatch):
    custom = tmp_path / "altrove.env"
    custom.write_text("AWIN_FEED_DOWNLOAD_URL=https://feed\n")
    monkeypatch.setenv("TROVAI_ENV_FILE", str(custom))
    assert config.load_secrets()["AWIN_FEED_DOWNLOAD_URL"] == "https://feed"


def test_load_secrets_reads_env_file(tmp_path):
    (tmp_path / ".env").write_text(
        "# commento\n"
        "export DATABASE_URL='postgresql://u:p@db.example/catalog?sslmode=require'\n"
        'GEMINI_API_KEY="abc"\n'
        "POSTGRES_PORT=5432  # commento in linea\n"
        "VUOTA=\n"
    )
    values = config.load_secrets()
    assert values["DATABASE_URL"] == "postgresql://u:p@db.example/catalog?sslmode=require"
    assert values["GEMINI_API_KEY"] == "abc"
    assert values["POSTGRES_PORT"] == "5432"
    assert "VUOTA" not in values


def test_env_overrides_env_file(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("POSTGRES_HOST=dotenv\nPOSTGRES_USER=dotenv\n")
    monkeypatch.setenv("POSTGRES_USER", "ambiente")
    values = config.load_secrets()
    assert values["POSTGRES_HOST"] == "dotenv"
    assert values["POSTGRES_USER"] == "ambiente"


# --- DATABASE_URL ----------------------------------------------------------------------

def test_database_url_remote_requires_ssl(tmp_path):
    from trovai_pipeline.database import database_settings

    settings = database_settings(
        tmp_path, {"DATABASE_URL": "postgresql://test%40user:p%2Fss@db.example/catalog"}
    )
    assert settings.backend == "postgres"
    assert settings.host == "db.example"
    assert settings.port == 5432
    assert settings.database == "catalog"
    assert settings.user == "test@user"
    assert settings.password == "p/ss"
    assert settings.sslmode == "require"


def test_database_url_wins_over_postgres_vars_and_keeps_explicit_sslmode(tmp_path):
    from trovai_pipeline.database import database_settings

    settings = database_settings(
        tmp_path,
        {
            "DATABASE_URL": "postgres://u:p@localhost:6543/db?sslmode=disable",
            "POSTGRES_HOST": "altro",
        },
    )
    assert (settings.host, settings.port, settings.database, settings.sslmode) == ("localhost", 6543, "db", "disable")


def test_database_url_localhost_without_ssl(tmp_path):
    from trovai_pipeline.database import database_settings

    assert database_settings(tmp_path, {"DATABASE_URL": "postgresql://u@localhost/db"}).sslmode is None


@pytest.mark.parametrize(
    "url",
    ["mysql://u:p@h/db", "postgresql://u:p@h/", "postgresql://h/db", "postgresql://u:p@h:abc/db"],
)
def test_database_url_invalid(tmp_path, url):
    from trovai_pipeline.database import DatabaseConfigurationError, database_settings

    with pytest.raises(DatabaseConfigurationError):
        database_settings(tmp_path, {"DATABASE_URL": url})


def test_internet_down_is_waited_for_and_retried():
    from trovai_pipeline.gemini import is_network_error

    down = RuntimeError("ConnectError: [Errno 11001] getaddrinfo failed")
    assert is_network_error(down) and is_network_error(ConnectionResetError("reset"))
    assert not is_network_error(ValueError("JSON non valido"))
    assert retry_delay(down, minimum=0, attempt=1) == 10
    assert retry_delay(down, minimum=0, attempt=9) == 60  # mai piu' di un minuto
    calls, sleeps = [], []

    def flaky():
        calls.append(1)
        if len(calls) < 6:  # internet assente per 5 tentativi: con 4 tentativi si sarebbe fermato
            raise down
        return "ok"

    assert call_with_retry(flaky, minimum_wait=0, sleep=sleeps.append) == "ok"
    assert sleeps == [10, 20, 30, 40, 50]


def test_gemini_busy_gets_more_and_longer_waits():
    busy = RuntimeError("503 UNAVAILABLE")
    assert retry_delay(busy, minimum=0, attempt=20) == 120
    sleeps = []
    with pytest.raises(RuntimeError):
        call_with_retry(lambda: (_ for _ in ()).throw(busy), minimum_wait=0, sleep=sleeps.append)
    assert len(sleeps) == 7 and sum(sleeps) == 15 + 30 + 45 + 60 + 75 + 90 + 105  # circa 7 minuti
    # La quota resta a 4 tentativi.
    quota_sleeps = []
    with pytest.raises(RuntimeError):
        call_with_retry(lambda: (_ for _ in ()).throw(RuntimeError("429")), minimum_wait=0, default_wait=1,
                        sleep=quota_sleeps.append)
    assert len(quota_sleeps) == 3


def test_a_stop_shows_a_simple_message(capsys):
    from trovai_pipeline.database import stop_cleanly

    def broken():
        raise RuntimeError("Gemini o internet non rispondono da alcuni minuti")

    with pytest.raises(SystemExit) as stop:
        stop_cleanly(broken, "python -m trovai_pipeline.eval_catalog --apply")
    out = capsys.readouterr().out
    assert stop.value.code == 1
    assert "INTERROTTO: Gemini o internet non rispondono" in out and "Traceback" not in out
    assert "rilancia: python -m trovai_pipeline.eval_catalog --apply" in out
