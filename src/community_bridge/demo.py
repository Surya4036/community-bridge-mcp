"""Scripted MCP client demonstration (`cb-demo`, D27). No language model involved.

Resets a separate demo database, then launches the stdio server three times with different fixture
identities: the case worker creates a request, the program manager approves it, and finance pays it
and fetches the funding summary. Exits non-zero if any result differs from what the spec requires.
"""

import asyncio
import json
import os
import sys
from typing import Any

from mcp import Client, StdioServerParameters

from community_bridge import config
from community_bridge.seed import reset_database

CASE_WORKER, MANAGER, FINANCE = "staff-north-caseworker", "staff-north-manager", "staff-north-finance"
RENT_FUND = "fund-north-rent"


class DemoFailure(Exception):
    pass


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise DemoFailure(message)


def server_params(staff_id: str) -> StdioServerParameters:
    env = {k: v for k, v in os.environ.items() if not k.startswith("CB_")}
    env |= {"CB_STAFF_ID": staff_id, "CB_DB_PATH": str(config.DEMO_DB_PATH)}
    return StdioServerParameters(command=sys.executable, args=["-m", "community_bridge.server"], env=env)


async def call(client: Client, tool: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    args = args or {}
    print(f"\n→ {tool} {json.dumps(args)}")
    result = await client.call_tool(tool, args)
    print(json.dumps(result.structured_content, indent=2))
    expect(not result.is_error, f"{tool} returned an error")
    return result.structured_content


def banner(staff_id: str) -> None:
    print(f"\n{'=' * 72}\nLaunching stdio server as CB_STAFF_ID={staff_id}\n{'=' * 72}")


async def run_demo() -> None:
    banner(CASE_WORKER)
    async with Client(server_params(CASE_WORKER)) as client:
        tools = (await client.list_tools()).tools
        print("\nDiscovered tools:")
        for tool in tools:
            print(f"  - {tool.name}: {(tool.description or '').splitlines()[0]}")
        expect(len(tools) == 10, "expected 10 tools")
        me = await call(client, "whoami")
        expect(me["role"] == "case_worker", "wrong role")
        participant = (await call(client, "list_participants", {"name_contains": "N-001"}))["items"][0]
        funds = (await call(client, "list_funds"))["funds"]
        rent = next(f for f in funds if f["fund_id"] == RENT_FUND)
        expect(rent["available_cents"] == 1_000_000, "Rent Relief should start at $10,000.00 available")
        created = await call(client, "create_request", {
            "participant_id": participant["participant_id"],
            "fund_id": RENT_FUND,
            "category": "rent",
            "description": "One month of rent assistance",
            "amount_cents": 30_000,
            "idempotency_key": "demo-request-1",
        })
        request_id = created["request"]["request_id"]
        expect(created["request"]["status"] == "pending", "new request should be pending")

    banner(MANAGER)
    async with Client(server_params(MANAGER)) as client:
        approved = await call(client, "approve_request", {"request_id": request_id})
        expect(approved["request"]["status"] == "approved", "request should be approved")
        expect(approved["fund"]["available_cents"] == 970_000, "approval should leave $9,700.00 available")

    banner(FINANCE)
    async with Client(server_params(FINANCE)) as client:
        paid = await call(client, "record_payment", {"request_id": request_id})
        expect(paid["request"]["status"] == "paid", "request should be paid")
        summary = await call(client, "get_funding_summary")
        rent = next(f for f in summary["funds"] if f["fund_id"] == RENT_FUND)
        final = (rent["allocated_display"], rent["committed_display"], rent["paid_display"], rent["available_display"])
        expect(final == ("$10,000.00", "$0.00", "$300.00", "$9,700.00"), f"unexpected final Rent Relief totals {final}")

    print(
        f"\nResult: Rent Relief allocated {final[0]}, committed {final[1]}, paid {final[2]}, available {final[3]}"
        "\nDemo passed."
    )


def main() -> None:
    reset_database(config.DEMO_DB_PATH)
    print(f"Demo database reset at {config.DEMO_DB_PATH}")
    try:
        asyncio.run(run_demo())
    except DemoFailure as exc:
        print(f"\nDemo FAILED: {exc}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
