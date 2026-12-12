"""Empirical checks for review points 4 and 5 against the installed mcp SDK."""
import asyncio
from typing import Annotated

from pydantic import BaseModel, Field

from mcp import Client
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp import types

app = MCPServer("check")


class Out(BaseModel):
    amount_cents: int


@app.tool()
def lax(amount_cents: Annotated[int, Field(gt=0)]) -> Out:
    return Out(amount_cents=amount_cents)


@app.tool()
def strict(amount_cents: Annotated[int, Field(strict=True, gt=0)]) -> Out:
    return Out(amount_cents=amount_cents)


@app.tool()
def raises() -> Out:
    raise ToolError("boom")


@app.tool()
def returns_error_result() -> Out:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text='{"code":"INSUFFICIENT_FUNDS"}')],
        structured_content={"code": "INSUFFICIENT_FUNDS", "message": "short"},
        is_error=True,
    )


def show(label, r):
    print(f"{label:28} is_error={r.is_error} structured={r.structured_content} "
          f"text={[c.text for c in r.content if hasattr(c, 'text')]}")


async def main():
    async with Client(app) as c:
        for tool in ("lax", "strict"):
            for v in (300, "300", 300.0, True):
                try:
                    show(f"{tool}({v!r})", await c.call_tool(tool, {"amount_cents": v}))
                except Exception as e:
                    print(f"{tool}({v!r}) EXC {type(e).__name__}: {e}")
        for tool in ("raises", "returns_error_result"):
            try:
                show(tool, await c.call_tool(tool, {}))
            except Exception as e:
                print(f"{tool} EXC {type(e).__name__}: {e}")


asyncio.run(main())
