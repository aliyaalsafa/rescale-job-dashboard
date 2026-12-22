"""Serve four read tools and one conditional write on a single Streamable HTTP endpoint."""

import os
from contextlib import asynccontextmanager

from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from starlette.applications import Starlette
from starlette.routing import Route

from .client import jobs_client
from .tools import TOOLS, run_tool


server = Server("rescale_jobs")
client = jobs_client()


@server.list_tools()
async def list_tools():
    return TOOLS


@server.call_tool()
async def call_tool(name, arguments):
    # The SDK publishes this dictionary as structuredContent and JSON text.
    return await run_tool(client, name, arguments)


# The server listens inside Docker. Only the loopback port is published,
# and the integration client reaches the private service name directly.
port = os.environ.get("MCP_PORT", "8001")
security = TransportSecuritySettings(
    enable_dns_rebinding_protection=True,
    allowed_hosts=["127.0.0.1:*", "localhost:*", "mcp:8001"],
    allowed_origins=[f"http://127.0.0.1:{port}", f"http://localhost:{port}"],
)
sessions = StreamableHTTPSessionManager(
    app=server, stateless=True, json_response=True, security_settings=security,
)


@asynccontextmanager
async def lifespan(app):
    # Share the connection pool across calls and close it on shutdown.
    async with client, sessions.run():
        yield


app = Starlette(routes=[Route("/mcp", sessions.asgi_app)], lifespan=lifespan)
