"""Shared fixtures. Every test gets a freshly seeded temporary database."""

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest

from community_bridge.db import connect
from community_bridge.identity import Caller, resolve_caller
from community_bridge.seed import reset_database
from helpers import fund_invariant_violations


@pytest.fixture
def db_path(tmp_path: Path) -> Iterator[Path]:
    """Seeded database. After the test, checks the AC-27 fund invariants."""
    path = tmp_path / "test.db"
    reset_database(path)
    yield path
    if path.exists():
        with closing(connect(path)) as c:
            assert fund_invariant_violations(c) == []


@pytest.fixture
def conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    c = connect(db_path)
    yield c
    c.close()


@pytest.fixture
def as_staff(conn: sqlite3.Connection) -> Callable[[str], Caller]:
    return lambda staff_id: resolve_caller(conn, staff_id)
