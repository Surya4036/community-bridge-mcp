"""SQLite access. Connections use autocommit=True so Python never opens an implicit deferred
transaction; every write runs inside an explicit BEGIN IMMEDIATE (SPEC section 2, R4)."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

BUSY_TIMEOUT_MS = 5000


def connect(path: Path | str, *, create: bool = False) -> sqlite3.Connection:
    mode = "rwc" if create else "rw"
    database_uri = f"{Path(path).absolute().as_uri()}?mode={mode}"
    conn = sqlite3.connect(database_uri, uri=True, autocommit=True, timeout=BUSY_TIMEOUT_MS // 1000)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
        conn.execute("PRAGMA journal_mode = WAL")
    except BaseException:
        conn.close()
        raise
    return conn


@contextmanager
def read_snapshot(conn: sqlite3.Connection) -> Iterator[None]:
    """Keep related reads in one snapshot, including within an existing transaction."""
    conn.execute("SAVEPOINT read_snapshot")
    try:
        yield
    finally:
        conn.execute("RELEASE read_snapshot")


@contextmanager
def write_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Hold SQLite's single write lock for the whole check-then-write sequence."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")
