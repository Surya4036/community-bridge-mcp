"""T7: end-to-end over real stdio, one server process per identity (AC-30, AC-28, AC-17, AC-29, D27)."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from helpers import CW, FIN, NORTH_PARTICIPANT, NORTH_RENT, PM, S_PM
from mcp import Client, StdioServerParameters

TAP = str(Path(__file__).with_name("stdio_tap.py"))
SERVER = [sys.executable, "-m", "community_bridge.server"]


def server_env(db: Path, staff_id: str | None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CB_")}
    env["CB_DB_PATH"] = str(db)
    if staff_id is not None:
        env["CB_STAFF_ID"] = staff_id
    return env


def params(db: Path, staff_id: str | None, tap: tuple[Path, Path] | None = None) -> StdioServerParameters:
    command = SERVER if tap is None else [sys.executable, TAP, str(tap[0]), str(tap[1]), "--", *SERVER]
    return StdioServerParameters(command=command[0], args=command[1:], env=server_env(db, staff_id))


def session(db: Path, staff_id: str, calls: list[tuple[str, dict[str, Any]]], tap=None) -> list[Any]:
    """Launch one stdio server as `staff_id`, run the calls in order, return the results."""

    async def go():
        async with Client(params(db, staff_id, tap), read_timeout_seconds=30) as client:
            out = []
            for tool, args in calls:
                out.append((await client.list_tools()).tools if tool == "__list_tools__" else
                           await client.call_tool(tool, args))
            return out

    return asyncio.run(go())


def ok(result) -> dict[str, Any]:
    assert result.is_error is False, result.structured_content
    return result.structured_content


def err(result) -> dict[str, Any]:
    assert result.is_error is True
    return result.structured_content


def test_ac30_create_approve_pay_summary_over_stdio(db_path: Path) -> None:
    tools, participants, funds, created, forbidden = session(db_path, CW, [
        ("__list_tools__", {}),
        ("list_participants", {}),
        ("list_funds", {}),
        ("create_request", {"participant_id": NORTH_PARTICIPANT, "fund_id": NORTH_RENT, "category": "rent",
                            "description": "March rent", "amount_cents": 30_000}),
        ("approve_request", {"request_id": "REQ-NORTH-000001"}),
    ])
    assert len(tools) == 10
    assert NORTH_PARTICIPANT in {p["participant_id"] for p in ok(participants)["items"]}
    assert NORTH_RENT in {f["fund_id"] for f in ok(funds)["funds"]}
    request_id = ok(created)["request"]["request_id"]
    assert request_id == "REQ-NORTH-000001"
    assert err(forbidden)["code"] == "FORBIDDEN"

    (cross,) = session(db_path, S_PM, [("approve_request", {"request_id": request_id})])
    assert err(cross)["code"] == "NOT_FOUND"

    (approved,) = session(db_path, PM, [("approve_request", {"request_id": request_id})])
    assert ok(approved)["request"]["status"] == "approved"

    paid, repeat, summary = session(db_path, FIN, [
        ("record_payment", {"request_id": request_id}),
        ("record_payment", {"request_id": request_id}),
        ("get_funding_summary", {}),
    ])
    assert ok(paid)["already_applied"] is False
    assert ok(repeat)["already_applied"] is True
    assert ok(repeat)["payment"] == ok(paid)["payment"]
    rent = next(f for f in ok(summary)["funds"] if f["fund_id"] == NORTH_RENT)
    assert (rent["allocated_display"], rent["committed_display"], rent["paid_display"], rent["available_display"]) == (
        "$10,000.00", "$0.00", "$300.00", "$9,700.00",
    )


def test_ac28_stdout_carries_only_protocol_messages(db_path: Path, tmp_path: Path) -> None:
    out_copy, err_copy = tmp_path / "stdout.bin", tmp_path / "stderr.log"
    session(db_path, CW, [
        ("whoami", {}),
        ("create_request", {"participant_id": NORTH_PARTICIPANT, "fund_id": NORTH_RENT, "category": "rent",
                            "description": "secret free text", "amount_cents": 100}),
        ("approve_request", {"request_id": "REQ-NORTH-000001"}),
    ], tap=(out_copy, err_copy))

    lines = out_copy.read_text().splitlines()
    assert len(lines) >= 4
    for line in lines:
        assert json.loads(line)["jsonrpc"] == "2.0", line
    logs = err_copy.read_text()
    assert "tool=create_request caller=staff-north-caseworker result=ok" in logs
    assert "tool=approve_request caller=staff-north-caseworker result=FORBIDDEN" in logs
    assert "secret free text" not in logs


@pytest.mark.parametrize("staff_id", [None, "", "staff-nobody"])
def test_ac17_server_refuses_to_start_without_known_identity(db_path: Path, staff_id: str | None) -> None:
    proc = subprocess.run(SERVER, env=server_env(db_path, staff_id), input="", capture_output=True, text=True, timeout=30)
    assert proc.returncode == 2
    assert "Refusing to start" in proc.stderr
    assert proc.stdout == ""
    with pytest.raises(Exception):
        session(db_path, staff_id, [("whoami", {})])  # type: ignore[arg-type]


def test_ac29_server_does_not_create_or_seed_a_missing_database(tmp_path: Path) -> None:
    missing = tmp_path / "missing.db"
    proc = subprocess.run(SERVER, env=server_env(missing, CW), input="", capture_output=True, text=True, timeout=30)
    assert proc.returncode == 2
    assert "cb-reset" in proc.stderr
    assert not missing.exists()
