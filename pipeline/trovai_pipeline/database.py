"""Connessioni locali al catalogo: SQLite storico o PostgreSQL."""

from __future__ import annotations

import os
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional
from urllib.parse import parse_qs, unquote, urlsplit


def _prefer_official_postgres_library_on_windows() -> None:
    """Evita la DLL bundled bloccata da Smart App Control su alcuni PC Windows.

    Quando PostgreSQL e installato localmente, psycopg puo usare la sua libpq
    ufficiale tramite l'implementazione Python. La verifica di sicurezza di
    Windows resta attiva: non vengono accettate DLL non attendibili.
    """
    if os.name != "nt" or os.getenv("PSYCOPG_IMPL"):
        return
    program_files = Path(os.environ.get("ProgramFiles", r"C:\\Program Files"))
    postgresql_root = program_files / "PostgreSQL"
    if not postgresql_root.is_dir():
        return
    candidates = sorted(
        (path / "bin" for path in postgresql_root.iterdir() if path.is_dir()),
        key=lambda path: path.name,
        reverse=True,
    )
    for bin_dir in candidates:
        if (bin_dir / "libpq.dll").is_file():
            os.environ["PSYCOPG_IMPL"] = "python"
            os.environ["PATH"] = str(bin_dir) + os.pathsep + os.environ.get("PATH", "")
            return


_prefer_official_postgres_library_on_windows()

try:
    import psycopg
except ImportError:  # Il messaggio utile viene mostrato solo se PostgreSQL è richiesto.
    psycopg = None


class DatabaseConfigurationError(RuntimeError):
    """Configurazione del database mancante o incoerente."""


DATABASE_ERRORS = (sqlite3.Error,) + ((psycopg.Error,) if psycopg else ())


@dataclass(frozen=True)
class DatabaseSettings:
    backend: str
    sqlite_path: Optional[Path] = None
    host: Optional[str] = None
    port: int = 5432
    database: Optional[str] = None
    user: Optional[str] = None
    password: Optional[str] = None
    sslmode: Optional[str] = None
    # Schema PostgreSQL separato (es. il catalogo di valutazione): tutte le tabelle e le
    # viste della pipeline vengono create e lette li', mai in "public".
    schema: Optional[str] = None

    @property
    def cache_key(self) -> str:
        if self.backend == "postgres":
            return f"postgres:{self.host}:{self.port}:{self.database}:{self.user}:{self.schema or 'public'}"
        return f"sqlite:{self.sqlite_path}"


def _setting(name: str, values: Optional[Mapping[str, Any]]) -> Optional[str]:
    if values is None:
        return None
    try:
        value = values.get(name)
    except Exception:
        value = None
    return str(value).strip() if value is not None and str(value).strip() else None


SCHEMA_ENV = "TROVAI_DB_SCHEMA"
_SCHEMA_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,40}$")


def schema_override() -> Optional[str]:
    """Schema separato scelto per questo processo (variabile TROVAI_DB_SCHEMA), validato."""
    value = (os.environ.get(SCHEMA_ENV) or "").strip()
    if not value:
        return None
    if not _SCHEMA_NAME.match(value) or value in {"public", "pg_catalog", "information_schema"}:
        raise DatabaseConfigurationError(f"{SCHEMA_ENV} non valido: usa minuscole, cifre e _ (non 'public').")
    return value


def database_settings(
    base_dir: Path,
    values: Optional[Mapping[str, Any]] = None,
    sqlite_path: Optional[str] = None,
) -> DatabaseSettings:
    """Preferisce PostgreSQL: ``DATABASE_URL`` oppure le cinque impostazioni POSTGRES_*."""
    settings = _database_settings(base_dir, values, sqlite_path)
    schema = schema_override()
    if schema and settings.backend == "postgres":
        from dataclasses import replace

        return replace(settings, schema=schema)
    return settings


def _database_settings(
    base_dir: Path,
    values: Optional[Mapping[str, Any]] = None,
    sqlite_path: Optional[str] = None,
) -> DatabaseSettings:
    url = _setting("DATABASE_URL", values)
    if url:
        return _settings_from_url(url)
    postgres = {
        "host": _setting("POSTGRES_HOST", values),
        "port": _setting("POSTGRES_PORT", values),
        "database": _setting("POSTGRES_DATABASE", values),
        "user": _setting("POSTGRES_USER", values),
        "password": _setting("POSTGRES_PASSWORD", values),
    }
    configured = [value for value in postgres.values() if value]
    if configured:
        missing = [name for name, value in postgres.items() if not value]
        if missing:
            raise DatabaseConfigurationError(
                "Configurazione PostgreSQL incompleta: mancano " + ", ".join(missing)
            )
        try:
            port = int(postgres["port"] or 5432)
        except ValueError as exc:
            raise DatabaseConfigurationError("POSTGRES_PORT deve essere numerico") from exc
        return DatabaseSettings(
            backend="postgres",
            host=postgres["host"],
            port=port,
            database=postgres["database"],
            user=postgres["user"],
            password=postgres["password"],
        )

    candidate = Path(sqlite_path or "shop_database.db").expanduser()
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    return DatabaseSettings(backend="sqlite", sqlite_path=candidate)


def _settings_from_url(url: str) -> DatabaseSettings:
    """Converte ``postgresql://utente:password@host:porta/db?sslmode=...``.

    Gli host remoti (Supabase o altri provider) usano ``sslmode=require`` se l'URL non
    indica diversamente; ``localhost`` resta senza SSL obbligatorio.
    """
    parts = urlsplit(url)
    if parts.scheme not in {"postgres", "postgresql"}:
        raise DatabaseConfigurationError("DATABASE_URL deve iniziare con postgresql://")
    database = unquote(parts.path.lstrip("/"))
    missing = [
        name
        for name, value in (("host", parts.hostname), ("database", database), ("user", parts.username))
        if not value
    ]
    if missing:
        raise DatabaseConfigurationError("DATABASE_URL incompleto: mancano " + ", ".join(missing))
    try:
        port = parts.port or 5432
    except ValueError as exc:
        raise DatabaseConfigurationError("DATABASE_URL: porta non valida") from exc
    query = parse_qs(parts.query)
    sslmode = (query.get("sslmode") or [None])[0]
    if not sslmode and parts.hostname not in {"localhost", "127.0.0.1", "::1"}:
        sslmode = "require"
    return DatabaseSettings(
        backend="postgres",
        host=parts.hostname,
        port=port,
        database=database,
        user=unquote(parts.username or ""),
        password=unquote(parts.password) if parts.password is not None else None,
        sslmode=sslmode,
    )


def _qmark_to_percent(sql: str) -> str:
    """Converte i parametri SQLite usati dal progetto in parametri PostgreSQL."""
    return sql.replace("?", "%s")


class _PostgresCursor:
    def __init__(self, cursor: Any):
        self._cursor = cursor

    def execute(self, sql: str, params: Any = None):
        self._cursor.execute(_qmark_to_percent(sql), params)
        return self

    def executemany(self, sql: str, params_seq: Any):
        self._cursor.executemany(_qmark_to_percent(sql), params_seq)
        return self

    def __getattr__(self, name: str):
        return getattr(self._cursor, name)


class PostgresConnection:
    """Piccolo adattatore DB-API per riusare le query esistenti con PostgreSQL.

    Con uno schema separato (``settings.schema``) ogni transazione inizia con
    ``SET LOCAL search_path``: vale solo per quella transazione, quindi funziona anche
    con i pooler di Supabase. "public" resta nel percorso solo per i tipi di pgvector;
    le tabelle vengono sempre create nello schema separato (il primo del percorso).
    """

    backend = "postgres"

    def __init__(self, settings: DatabaseSettings):
        if psycopg is None:
            raise DatabaseConfigurationError(
                "Manca psycopg. Attiva .venv-local e installa le dipendenze."
            )
        self._settings = settings
        self._connection = self._open()
        self.schema = settings.schema
        self._schema_ready = False
        # Una transazione ha gia' fatto qualcosa (dopo commit, rollback o riconnessione: no).
        self._dirty = False
        if self.schema:
            with self._connection.cursor() as cursor:
                cursor.execute(f'CREATE SCHEMA IF NOT EXISTS "{self.schema}"')
            self._connection.commit()

    def _open(self) -> Any:
        settings = self._settings
        options: dict[str, Any] = {}
        if settings.sslmode:
            options["sslmode"] = settings.sslmode
        # Keepalive TCP: durante le lunghe attese di Gemini la connessione resta viva e, se
        # cade lo stesso, ce ne si accorge subito invece che alla prossima query.
        return psycopg.connect(
            host=settings.host,
            port=settings.port,
            dbname=settings.database,
            user=settings.user,
            password=settings.password,
            keepalives=1,
            keepalives_idle=30,
            keepalives_interval=10,
            keepalives_count=5,
            **options,
        )

    def _connection_lost(self) -> bool:
        return bool(self._connection.closed or getattr(self._connection, "broken", False))

    # Attese (secondi) tra i tentativi di riconnessione: circa 4 minuti in tutto, per superare
    # un'interruzione breve di internet o del pooler di Supabase.
    RECONNECT_WAITS = (10, 20, 40, 60, 60, 60)
    _sleep = staticmethod(time.sleep)

    def _reconnect(self) -> None:
        """Nuova connessione dopo una caduta (rete, pooler di Supabase): il lavoro non ancora
        salvato e' perso (la transazione era a meta'), quello gia' salvato resta. Se internet
        manca si riprova piu' volte prima di arrendersi."""
        try:
            self._connection.close()
        except Exception:  # gia' chiusa
            pass
        print("CONNESSIONE AL DATABASE CADUTA: provo a riconnettermi.")
        last_error: Exception | None = None
        for attempt, wait in enumerate((0, *self.RECONNECT_WAITS)):
            if wait:
                print(f"  database non raggiungibile (internet assente?): attendo {wait}s "
                      f"e riprovo ({attempt}/{len(self.RECONNECT_WAITS)}).")
                self._sleep(wait)
            try:
                self._connection = self._open()
                break
            except psycopg.OperationalError as exc:
                last_error = exc
        else:
            raise DatabaseConfigurationError(
                "Il database non e' raggiungibile da alcuni minuti: controlla la connessione a internet e "
                "rilancia lo stesso comando. Il lavoro gia' salvato non si perde.") from last_error
        self._schema_ready = False
        self._dirty = False
        print("  riconnesso: si riprende dal prossimo elemento.")

    def _start(self) -> None:
        """Prima istruzione di ogni transazione: lo schema separato, se richiesto."""
        # Connessione caduta tra una transazione e l'altra: se ne apre una nuova.
        if self._connection_lost() and not self._schema_ready:
            self._reconnect()
        if self.schema and not self._schema_ready:
            with self._connection.cursor() as cursor:
                cursor.execute(f'SET LOCAL search_path TO "{self.schema}", public')
            self._schema_ready = True

    def _run(self, action) -> _PostgresCursor:
        """Esegue un'istruzione. Se e' la prima della transazione e la connessione si rivela
        morta proprio adesso (rete o pooler caduti durante un'attesa), non c'e' lavoro perso:
        ci si riconnette e la si ripete. A transazione gia' iniziata l'errore sale al chiamante
        (vedi ``write_with_reconnect``)."""
        fresh = not self._dirty
        try:
            self._start()
            result = action(_PostgresCursor(self._connection.cursor()))
        except psycopg.OperationalError:
            if not (fresh and self._connection_lost()):
                raise
            self._reconnect()
            self._start()
            result = action(_PostgresCursor(self._connection.cursor()))
        self._dirty = True
        return result

    def connection_lost(self) -> bool:
        return self._connection_lost()

    def execute(self, sql: str, params: Any = None) -> _PostgresCursor:
        return self._run(lambda cursor: cursor.execute(sql, params))

    def executemany(self, sql: str, params_seq: Any) -> _PostgresCursor:
        return self._run(lambda cursor: cursor.executemany(sql, params_seq))

    def cursor(self) -> _PostgresCursor:
        self._start()
        return _PostgresCursor(self._connection.cursor())

    def commit(self) -> None:
        if not self._dirty and self._connection_lost():
            # Niente da salvare e connessione gia' caduta: la prossima istruzione ne apre una nuova.
            self._schema_ready = False
            return
        self._connection.commit()
        self._schema_ready = False
        self._dirty = False

    def rollback(self) -> None:
        try:
            self._connection.rollback()
        except psycopg.OperationalError:
            # La connessione e' caduta: non c'e' niente da annullare, se ne apre una nuova.
            self._reconnect()
        self._schema_ready = False
        self._dirty = False

    def close(self) -> None:
        self._connection.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> bool:
        if exc_type is None:
            self.commit()
        else:
            self.rollback()
        self.close()
        return False


def write_with_reconnect(conn, write, *, attempts: int = 3):
    """Esegue ``write()`` e salva. Se la connessione cade a meta' (rete, pooler di Supabase),
    le scritture fatte non sono state salvate: ci si riconnette e si rifa' ``write()`` da capo.
    ``write`` deve quindi solo scrivere nel database (niente chiamate a Gemini, niente conteggi
    da sommare due volte): quello che restituisce e' il risultato."""
    for attempt in range(1, attempts + 1):
        try:
            result = write()
            conn.commit()
            return result
        except Exception as exc:
            lost = getattr(conn, "connection_lost", None)
            if psycopg is None or not isinstance(exc, psycopg.OperationalError) or lost is None or not lost() \
                    or attempt == attempts:
                raise
            print("Scrittura interrotta dalla caduta del database: la rifaccio.")
            conn.rollback()  # apre una nuova connessione
    return None


def prepare_schema(conn, *steps) -> None:
    """Prepara tabelle e viste (``ensure_*``) in una transazione propria e la salva.

    Su uno schema nuovo sono centinaia di istruzioni di fila: se la connessione cade a meta'
    (rete, pooler di Supabase) nulla e' stato salvato, quindi si riconnette e si rifanno da capo.
    Le funzioni ``ensure_*`` si possono ripetere senza danni (IF NOT EXISTS). Va chiamata prima
    di qualunque altra scrittura della transazione."""
    write_with_reconnect(conn, lambda: [step(conn) for step in steps])


def connect_database(settings: DatabaseSettings):
    if settings.backend == "postgres":
        return PostgresConnection(settings)
    if settings.sqlite_path is None:
        raise DatabaseConfigurationError("Percorso SQLite mancante")
    return sqlite3.connect(settings.sqlite_path)


def is_postgres_connection(connection: Any) -> bool:
    return getattr(connection, "backend", "") == "postgres"


def own_object(conn: Any, name: str) -> str:
    """Nome qualificato con lo schema in cui la pipeline lavora.

    Serve per DROP ... IF EXISTS: con uno schema separato non ancora completo, un nome
    semplice potrebbe trovare l'oggetto omonimo in "public" e cancellarlo.
    """
    if not is_postgres_connection(conn):
        return name
    schema = conn.execute("SELECT current_schema()").fetchone()[0]
    return f'"{schema}".{name}'


# Tabelle e viste che la pipeline crea, per fase. tracking_links e product_feedback
# sono del sito (link Awin e segnalazioni) e la valutazione non li usa.
CATALOG_RELATIONS = (
    "prodotti", "feed_enrichment_cache", "feed_import_runs", "feed_ai_jobs",
    "catalog_products", "product_color_variants", "product_variants", "merchant_offers", "catalog_search",
)
# Caratteristiche e stili (catalog_features.py): esistono dopo il passaggio delle caratteristiche.
FEATURE_RELATIONS = ("feature_vocabulary", "catalog_product_features", "catalog_feature_checks", "feature_requests",
                     "category_vocabulary", "catalog_occasion_checks", "catalog_occasion_reviews",
                     "facet_vocabulary", "catalog_product_facets", "catalog_facet_checks",
                     "catalog_facet_reviews", "print_subject_vocabulary", "catalog_product_prints",
                     "catalog_print_subjects", "logo_size_types", "catalog_photo_reviews",
                     "catalog_product_logos")
VISUAL_RELATIONS = (
    "catalog_image_ai_assets", "offer_visual_enrichments", "catalog_text_ai_assets", "offer_text_embeddings",
    "catalog_search_enriched",
)


def foreign_relations(conn: Any, schema: str, required: tuple[str, ...] = CATALOG_RELATIONS) -> list[str]:
    """Problemi di isolamento dello schema separato (lista vuota = tutto a posto):
    - una tabella o vista richiesta che non e' nello schema separato (le query la
      cercherebbero in "public", cioe' nel catalogo vero);
    - una vista dello schema separato che legge tabelle di altri schemi."""
    problems = []
    for name in required:
        row = conn.execute("""
            SELECT n.nspname FROM pg_class AS c JOIN pg_namespace AS n ON n.oid = c.relnamespace
            WHERE c.oid = to_regclass(?)
        """, (name,)).fetchone()
        if row is None or row[0] != schema:
            problems.append(f"{name} -> {row[0] if row else 'mancante'}")
    for view, table, other in conn.execute("""
        SELECT DISTINCT v.relname, t.relname, tn.nspname
        FROM pg_rewrite AS r
        JOIN pg_class AS v ON v.oid = r.ev_class
        JOIN pg_namespace AS vn ON vn.oid = v.relnamespace
        JOIN pg_depend AS d ON d.objid = r.oid
        JOIN pg_class AS t ON t.oid = d.refobjid
        JOIN pg_namespace AS tn ON tn.oid = t.relnamespace
        WHERE vn.nspname = ? AND t.oid <> v.oid AND tn.nspname <> ?
    """, (schema, schema)).fetchall():
        problems.append(f"vista {view} legge {other}.{table}")
    return problems


def stop_cleanly(action, command: str, hint: str = "") -> None:
    """Esegue un comando della pipeline; se internet, Gemini o il database non rispondono (anche dopo
    le attese) mostra un messaggio semplice al posto delle righe di errore tecnico. Il lavoro fatto
    resta salvato: rilanciando, si riprende da dove ci si era fermati."""
    lost_database = (psycopg.OperationalError,) if psycopg is not None else ()
    try:
        action()
    except lost_database:
        # Database caduto a meta' di una transazione anche dopo i nuovi tentativi.
        print("\nINTERROTTO: la connessione al database e' caduta piu' volte di seguito.")
        print(f"Controlla la connessione a internet e rilancia: {command}{hint}")
        raise SystemExit(1) from None
    except RuntimeError as exc:  # anche DatabaseConfigurationError
        print(f"\nINTERROTTO: {exc}")
        print(f"Controlla la connessione a internet e rilancia: {command}{hint}")
        raise SystemExit(1) from None


def private_tables(conn, *tables: str) -> None:
    """Tabelle leggibili solo dal server (SQL diretto come proprietario): niente accesso dalle API
    pubbliche di Supabase (ruoli anon e authenticated), come le altre tabelle del catalogo."""
    api_roles = ["PUBLIC", *(row[0] for row in conn.execute(
        "SELECT rolname FROM pg_roles WHERE rolname IN ('anon', 'authenticated')").fetchall())]
    for table in tables:
        conn.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        for role in api_roles:
            conn.execute(f"REVOKE ALL ON TABLE {table} FROM {role}")
