"""Check (1) how extra tool arguments are handled and (2) tool annotations support."""
import asyncio
import inspect

from pydantic import BaseModel

from mcp import Client, types
from mcp.server.mcpserver import MCPServer

app = MCPServer("extras-check")
print("tool() params:", list(inspect.signature(app.tool).parameters))


class Out(BaseModel):
    seen: str


@app.tool(annotations=types.ToolAnnotations(readOnlyHint=True, idempotentHint=True))
def echo(text: str) -> Out:
    return Out(seen=text)


async def main():
    async with Client(app) as c:
        t = (await c.list_tools()).tools[0]
        print("annotations:", t.annotations)
        print("additionalProperties in schema:", t.input_schema.get("additionalProperties"))
        r = await c.call_tool("echo", {"text": "hi", "staff_id": "staff-north-manager", "role": "program_manager"})
        print(f"extra args: is_error={r.is_error} structured={r.structured_content} "
              f"text={[x.text for x in r.content][:1]}")


asyncio.run(main())
