"""T6: MCP layer through an in-memory client (NFR-6, SEC-4, AC-18, AC-24, Appendix B error shapes)."""

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from helpers import CW, FIN, NORTH_PARTICIPANT, NORTH_RENT, NORTH_UTILITIES, PM, S_PM, snapshot
from mcp import Client

from community_bridge.db import connect
from community_bridge.identity import resolve_caller
from community_bridge.seed import reset_database
from community_bridge.server import build_server

EXPECTED_TOOLS = {
    "whoami", "list_participants", "list_funds", "get_request", "list_requests", "get_funding_summary",
    "create_request", "approve_request", "reject_request", "record_payment",
}
READ_ONLY_TOOLS = {"whoami", "list_participants", "list_funds", "get_request", "list_requests", "get_funding_summary"}

CREATE = {
    "participant_id": NORTH_PARTICIPANT, "fund_id": NORTH_RENT, "category": "rent",
    "description": "March rent", "amount_cents": 30_000,
}


class Session:
    """Calls tools as one fixed identity, like one stdio server process would."""

    def __init__(self, db_path: Path, staff_id: str) -> None:
        with closing(connect(db_path)) as conn:
            self.server = build_server(resolve_caller(conn, staff_id), db_path)

    def call(self, tool: str, args: dict[str, Any] | None = None):
        async def go():
            async with Client(self.server) as client:
                return await client.call_tool(tool, args or {})

        return asyncio.run(go())

    def ok(self, tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        result = self.call(tool, args)
        assert result.is_error is False, result.structured_content
        return result.structured_content

    def err(self, tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        result = self.call(tool, args)
        assert result.is_error is True
        assert result.structured_content is not None, "errors must be structured"
        return result.structured_content


@pytest.fixture
def as_session(db_path: Path):
    return lambda staff_id: Session(db_path, staff_id)


def test_ten_tools_with_schemas_and_annotations(as_session) -> None:
    async def go():
        async with Client(as_session(CW).server) as client:
            return (await client.list_tools()).tools

    tools = {t.name: t for t in asyncio.run(go())}
    assert set(tools) == EXPECTED_TOOLS
    for name, tool in tools.items():
        assert tool.description, name
        assert tool.input_schema["type"] == "object", name
        assert tool.output_schema is not None, name
        assert tool.annotations is not None, name
        assert tool.annotations.read_only_hint is (name in READ_ONLY_TOOLS), name
    for name in ("approve_request", "reject_request", "record_payment"):
        assert tools[name].annotations.idempotent_hint is True
    amount = tools["create_request"].input_schema["properties"]["amount_cents"]
    assert (amount["type"], amount["exclusiveMinimum"], amount["maximum"]) == ("integer", 0, 100_000_000)
    for name, tool in tools.items():
        assert not {"staff_id", "role", "nonprofit_id"} & set(tool.input_schema.get("properties", {})), name


def test_full_flow_structured_results(as_session) -> None:
    req = as_session(CW).ok("create_request", CREATE)["request"]
    assert req["status"] == "pending"
    approved = as_session(PM).ok("approve_request", {"request_id": req["request_id"]})
    assert approved["fund"]["available_cents"] == 970_000
    paid = as_session(FIN).ok("record_payment", {"request_id": req["request_id"]})
    assert paid["payment"]["reference"].startswith("SIM-")
    rent = next(f for f in as_session(FIN).ok("get_funding_summary")["funds"] if f["fund_id"] == NORTH_RENT)
    assert (rent["committed_display"], rent["paid_display"], rent["available_display"]) == (
        "$0.00", "$300.00", "$9,700.00",
    )


@pytest.mark.parametrize("amount", ["300", 300.0, 300.5, True, 0, -5, 100_000_001, None])
def test_ac18_bad_amounts_rejected_with_structured_error(as_session, conn: sqlite3.Connection, amount: Any) -> None:
    before = snapshot(conn)
    body = as_session(CW).err("create_request", CREATE | {"amount_cents": amount})
    assert body["code"] == "VALIDATION_ERROR"
    assert body["fields"] == ["amount_cents"]
    assert str(amount) not in body["message"]
    assert snapshot(conn) == before


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"category": "food"}, "category"),
        ({"description": "   "}, "description"),
        ({"description": "x" * 501}, "description"),
        ({"idempotency_key": "bad key"}, "idempotency_key"),
    ],
)
def test_ac20_bad_fields_rejected_through_mcp(as_session, conn: sqlite3.Connection, override: dict, field: str) -> None:
    before = snapshot(conn)
    body = as_session(CW).err("create_request", CREATE | override)
    assert (body["code"], body["fields"]) == ("VALIDATION_ERROR", [field])
    assert snapshot(conn) == before


@pytest.mark.parametrize("description", ["\x00Rent", "Rent\x00assistance"])
def test_ac40_null_characters_in_description_rejected_through_mcp(as_session, conn, description: str) -> None:
    before = snapshot(conn)
    body = as_session(CW).err("create_request", CREATE | {"description": description})
    assert (body["code"], body["fields"]) == ("VALIDATION_ERROR", ["description"])
    assert snapshot(conn) == before


@pytest.mark.parametrize("tool", ["list_participants", "list_requests"])
def test_ac40_pagination_offset_boundary_through_mcp(as_session, tool: str) -> None:
    session = as_session(CW)
    body = session.err(tool, {"offset": 2**63})
    assert (body["code"], body["fields"]) == ("VALIDATION_ERROR", ["offset"])
    page = session.ok(tool, {"offset": 2**63 - 1})
    assert page["offset"] == 2**63 - 1
    assert page["items"] == []


@pytest.mark.parametrize("replace_with_directory", [False, True], ids=["missing", "unusable"])
def test_ac41_unavailable_database_returns_structured_error(tmp_path: Path, replace_with_directory: bool) -> None:
    path = tmp_path / "storage # 10%.db"
    reset_database(path)
    session = Session(path, CW)
    backup = path.rename(tmp_path / "backup.db")
    if replace_with_directory:
        path.mkdir()

    assert session.err("list_funds") == {
        "code": "INTERNAL_ERROR",
        "message": "Unexpected server error. No changes were made; retrying is safe.",
    }
    if replace_with_directory:
        assert path.is_dir()
        path.rmdir()
    else:
        assert not path.exists()

    backup.rename(path)
    assert len(session.ok("list_funds")["funds"]) == 2


def test_missing_required_argument_is_validation_error(as_session) -> None:
    body = as_session(PM).err("approve_request", {})
    assert (body["code"], body["fields"]) == ("VALIDATION_ERROR", ["request_id"])


def test_ac24_extra_identity_arguments_are_ignored(as_session, conn: sqlite3.Connection) -> None:
    sneaky = {"staff_id": PM, "role": "program_manager", "nonprofit_id": "np-south"}
    req = as_session(CW).ok("create_request", CREATE | sneaky)["request"]
    assert req["created_by"] == CW
    row = conn.execute("SELECT nonprofit_id FROM requests WHERE id = ?", (req["request_id"],)).fetchone()
    assert row["nonprofit_id"] == "np-north"
    body = as_session(CW).err("approve_request", {"request_id": req["request_id"]} | sneaky)
    assert body["code"] == "FORBIDDEN"


def test_every_business_error_code_has_documented_shape(as_session) -> None:
    cw, pm, fin, south = as_session(CW), as_session(PM), as_session(FIN), as_session(S_PM)

    assert cw.err("approve_request", {"request_id": "REQ-NORTH-000001"}) == {
        "code": "FORBIDDEN", "message": "Role 'case_worker' may not approve requests",
    }
    assert set(pm.err("get_request", {"request_id": "REQ-999999"})) == {"code", "message"}

    big = cw.ok("create_request", CREATE | {"fund_id": NORTH_UTILITIES, "category": "utilities",
                                           "amount_cents": 150_000})["request"]["request_id"]
    small = cw.ok("create_request", CREATE | {"fund_id": NORTH_UTILITIES, "category": "utilities",
                                             "amount_cents": 60_000})["request"]["request_id"]
    pm.ok("approve_request", {"request_id": big})
    insufficient = pm.err("approve_request", {"request_id": small})
    assert (insufficient["code"], insufficient["available_cents"], insufficient["requested_cents"]) == (
        "INSUFFICIENT_FUNDS", 50_000, 60_000,
    )

    invalid = fin.err("record_payment", {"request_id": small})
    assert (invalid["code"], invalid["current_status"]) == ("INVALID_STATE", "pending")

    not_found = south.err("approve_request", {"request_id": big})
    assert set(not_found) == {"code", "message"} and not_found["code"] == "NOT_FOUND"

    cw.ok("create_request", CREATE | {"idempotency_key": "k1"})
    conflict = cw.err("create_request", CREATE | {"idempotency_key": "k1", "amount_cents": 1})
    assert conflict["code"] == "IDEMPOTENCY_CONFLICT"


def test_already_applied_is_not_an_error(as_session) -> None:
    req = as_session(CW).ok("create_request", CREATE)["request"]
    as_session(PM).ok("approve_request", {"request_id": req["request_id"]})
    again = as_session(PM).call("approve_request", {"request_id": req["request_id"]})
    assert again.is_error is False
    assert again.structured_content["already_applied"] is True


def test_read_tools_return_structured_content(as_session) -> None:
    s = as_session(FIN)
    assert s.ok("whoami")["role"] == "finance"
    assert s.ok("list_participants", {"name_contains": "N-002"})["total"] == 1
    assert len(s.ok("list_funds")["funds"]) == 2
    assert s.ok("list_requests", {"status": "pending"})["items"] == []
    assert s.err("list_requests", {"status": "done"})["fields"] == ["status"]
    assert s.err("list_requests", {"limit": 0})["fields"] == ["limit"]
