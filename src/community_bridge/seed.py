"""Synthetic seed data and the `cb-reset` command (SPEC section 3, NFR-3).

Reset is separate from server startup: the server never creates, seeds or resets the database.
"""

import sys
from contextlib import closing
from importlib.resources import files
from pathlib import Path

from community_bridge import config
from community_bridge.db import connect, write_transaction

NONPROFITS = [("np-north", "Community Bridge North", "north", "N"), ("np-south", "Community Bridge South", "south", "S")]
# The public-ID code is the slug in uppercase (NORTH, SOUTH).

ROLE_SUFFIXES = [
    ("caseworker", "case_worker", "Case Worker"),
    ("manager", "program_manager", "Program Manager"),
    ("finance", "finance", "Finance"),
]

FUNDS = [("rent", "Rent Relief", 1_000_000), ("utilities", "Utilities & Transport", 200_000)]


def _remove_db_files(path: Path) -> None:
    for suffix in ("", "-wal", "-shm"):
        Path(f"{path}{suffix}").unlink(missing_ok=True)


def reset_database(path: Path) -> None:
    """Delete the database, recreate the schema and load seed data. Repeatable."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _remove_db_files(path)
    schema = files("community_bridge").joinpath("schema.sql").read_text()
    with closing(connect(path, create=True)) as conn:
        conn.executescript(schema)
        with write_transaction(conn):
            for np_id, np_name, slug, letter in NONPROFITS:
                conn.execute("INSERT INTO nonprofits (id, code, name) VALUES (?, ?, ?)", (np_id, slug.upper(), np_name))
                region = slug.capitalize()
                for suffix, role, label in ROLE_SUFFIXES:
                    conn.execute(
                        "INSERT INTO staff (id, nonprofit_id, role, display_name) VALUES (?, ?, ?, ?)",
                        (f"staff-{slug}-{suffix}", np_id, role, f"{region} {label}"),
                    )
                for n in range(1, 5):
                    conn.execute(
                        "INSERT INTO participants (id, nonprofit_id, display_name) VALUES (?, ?, ?)",
                        (f"part-{slug}-{n:03d}", np_id, f"Participant {letter}-{n:03d}"),
                    )
                for fund_slug, fund_name, cents in FUNDS:
                    conn.execute(
                        "INSERT INTO funds (id, nonprofit_id, name, allocated_cents) VALUES (?, ?, ?, ?)",
                        (f"fund-{slug}-{fund_slug}", np_id, fund_name, cents),
                    )


def main() -> None:
    path = config.db_path()
    reset_database(path)
    print(f"Database reset and seeded at {path}", file=sys.stderr)


if __name__ == "__main__":
    main()
