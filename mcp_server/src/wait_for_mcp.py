"""Check the running service with an independent MCP client before running tests."""

import asyncio

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


EXPECTED_TOOLS = {"list_jobs", "get_job", "get_job_summary", "get_job_activity"}


async def discover():
    # Use the Compose address so the check exercises the HTTP listener.
    async with streamable_http_client("http://mcp:8001/mcp") as (reader, writer, _):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            return (await session.list_tools()).tools


async def wait_for_mcp():
    # The container can be running before its socket starts accepting calls.
    # Limit the whole handshake, including any stalled HTTP request.
    last_error = "No response from the MCP server."
    try:
        async with asyncio.timeout(30):
            while True:
                try:
                    tools = await discover()
                    break
                except Exception as error:
                    last_error = repr(error)
                    await asyncio.sleep(0.5)
    except TimeoutError:
        raise SystemExit(f"MCP initialization timed out. Last error: {last_error}") from None

    names = {tool.name for tool in tools}
    if names != EXPECTED_TOOLS or len(tools) != len(EXPECTED_TOOLS):
        raise SystemExit(f"Unexpected MCP tools: {sorted(names)}")
    if any(not tool.annotations or tool.annotations.readOnlyHint is not True for tool in tools):
        raise SystemExit("Expected every MCP tool to be marked read-only.")
    print("MCP initialized. Discovered " + ", ".join(sorted(names)))


if __name__ == "__main__":
    asyncio.run(wait_for_mcp())
