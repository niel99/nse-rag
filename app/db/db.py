"""DuckDB access. The CLI writes; the API server only ever opens the file read-only."""

import threading
from pathlib import Path

import duckdb

from app.core.config import settings

SCHEMA = Path(__file__).with_name("schema.sql")

_lock = threading.Lock()
_connection: duckdb.DuckDBPyConnection | None = None


def connect(path: Path | None = None) -> duckdb.DuckDBPyConnection:
    path = path or settings.db_path
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        con = duckdb.connect(str(path))
    except duckdb.IOException as exc:
        if "lock" in str(exc).lower():
            raise RuntimeError(
                f"{path} is in use. Stop `nse serve`, or wait for the other `nse` command."
            ) from exc
        raise
    con.execute(SCHEMA.read_text())
    return con


def connect_read_only(path: Path | None = None) -> duckdb.DuckDBPyConnection:
    """For serving: no writes, no file or network access from SQL, settings locked."""
    path = path or settings.db_path
    if not path.exists():
        raise RuntimeError(f"{path} does not exist yet. Run `nse update` first.")
    con = duckdb.connect(str(path), read_only=True)
    con.execute("INSTALL fts; LOAD fts")
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")
    return con


def cursor() -> duckdb.DuckDBPyConnection:
    """A cursor on the process-wide read-only connection."""
    global _connection
    with _lock:
        if _connection is None:
            _connection = connect_read_only()
        return _connection.cursor()


def use_connection(con: duckdb.DuckDBPyConnection | None) -> None:
    """Point the app at another database (tests)."""
    global _connection
    with _lock:
        _connection = con


def rows(sql: str, params: list | dict | None = None) -> list[dict]:
    result = cursor().execute(sql, params or [])
    names = [d[0] for d in result.description]
    return [dict(zip(names, r)) for r in result.fetchall()]
