"""Gate G2 fault check (PLAN.md). Breaks one safeguard at a time, runs the suite, restores the file.

Run from the repo root: `uv run python tests/fault_check.py`. Each fault must make at least one test fail.
"""

import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
SERVICE = ROOT / "src/community_bridge/service.py"
DB = ROOT / "src/community_bridge/db.py"

FAULTS = [
    (
        "funds check removed",
        SERVICE,
        "        if amount > fund.available_cents:\n",
        "        if False:\n",
    ),
    (
        "no transaction at all",
        DB,
        '    conn.execute("BEGIN IMMEDIATE")\n',
        "",
    ),
    (
        "deferred BEGIN instead of BEGIN IMMEDIATE",
        DB,
        '    conn.execute("BEGIN IMMEDIATE")\n',
        '    conn.execute("BEGIN")\n',
    ),
    (
        "nonprofit filter removed from request lookup",
        SERVICE,
        '_REQUEST_SELECT + " WHERE r.id = ? AND r.nonprofit_id = ?", (request_id, caller.nonprofit_id)',
        '_REQUEST_SELECT + " WHERE r.id = ?", (request_id,)',
    ),
    (
        "request numbering made global instead of per nonprofit",
        SERVICE,
        '"SELECT COALESCE(MAX(number), 0) + 1 FROM requests WHERE nonprofit_id = ?", (caller.nonprofit_id,)',
        '"SELECT COALESCE(MAX(number), 0) + 1 FROM requests WHERE ? IS NOT NULL", (caller.nonprofit_id,)',
    ),
    (
        "unexpected failures no longer converted to INTERNAL_ERROR",
        ROOT / "src/community_bridge/server.py",
        "        except Exception as exc:  # noqa: BLE001",
        "        except ZeroDivisionError as exc:  # noqa: BLE001",
    ),
]

def main() -> int:
    failures = 0
    for name, path, old, new in FAULTS:
        original = path.read_text()
        assert original.count(old) == 1, f"fault anchor not found for {name!r}"
        broken = original.replace(old, new)
        if name == "no transaction at all":
            # Without BEGIN, COMMIT and ROLLBACK would error outright; neutralize them so the fault is
            # purely "checks and writes are not under one lock".
            broken = broken.replace('conn.execute("ROLLBACK")', "pass").replace('conn.execute("COMMIT")', "pass")
        try:
            path.write_text(broken)
            proc = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"],
                cwd=ROOT, capture_output=True, text=True,
            )
        finally:
            path.write_text(original)
        tail = proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else "(no output)"
        failed_test = next((line for line in proc.stdout.splitlines() if line.startswith("FAILED")), "")
        caught = proc.returncode != 0
        failures += not caught
        print(f"[{'CAUGHT' if caught else 'MISSED'}] {name}: {tail}")
        if failed_test:
            print(f"    first failure: {failed_test[:160]}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
