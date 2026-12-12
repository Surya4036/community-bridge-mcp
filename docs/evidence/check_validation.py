"""Can a MCPServer subclass turn schema rejections into structured VALIDATION_ERROR,
while keeping the strict input schema advertised and leaving other errors alone?"""
import asyncio
from typing import Annotated, Any

from pydantic import BaseModel, Field, ValidationError

from mcp import Client, types
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError


class CBServer(MCPServer):
    async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
        try:
            return await super().call_tool(name, arguments, context)
        except ToolError as exc:
            if isinstance(exc.__cause__, ValidationError):
                fields = sorted({".".join(str(p) for p in e["loc"]) for e in exc.__cause__.errors()})
                body = {"code": "VALIDATION_ERROR", "message": "Invalid arguments", "fields": fields}
                return types.CallToolResult(
                    content=[types.TextContent(type="text", text=str(body))],
                    structured_content=body,
                    is_error=True,
                )
            raise


app = CBServer("validation-check")


class Out(BaseModel):
    amount_cents: int


@app.tool()
def create(amount_cents: Annotated[int, Field(strict=True, gt=0, le=100_000_000)], purpose: str) -> Out:
    return Out(amount_cents=amount_cents)


@app.tool()
def boom() -> Out:
    raise ToolError("not a validation problem")


async def main():
    async with Client(app) as c:
        tools = (await c.list_tools()).tools
        schema = next(t for t in tools if t.name == "create").input_schema
        print("advertised amount schema:", schema["properties"]["amount_cents"])
        for args in ({"amount_cents": 300, "purpose": "rent"}, {"amount_cents": "300", "purpose": "rent"},
                     {"amount_cents": True}, {"amount_cents": -5, "purpose": "rent"}):
            r = await c.call_tool("create", args)
            print(f"create({args}): is_error={r.is_error} structured={r.structured_content}")
        r = await c.call_tool("boom", {})
        print(f"boom(): is_error={r.is_error} structured={r.structured_content} text={r.content[0].text!r}")


asyncio.run(main())
