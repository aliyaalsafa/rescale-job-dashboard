"""Helpers for MCP calls and fixtures in the isolated Compose project."""

import json
import os
import unittest
from contextlib import asynccontextmanager

import httpx
import psycopg
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


MCP_URL = "http://mcp:8001/mcp"


def read_job_history(job_id):
    """Read the isolated job's events oldest first, breaking ties by event ID."""
    with psycopg.connect(
        host="db", dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"], password=os.environ["POSTGRES_PASSWORD"],
        connect_timeout=3,
    ) as db:
        # PostgreSQL enforces read-only access for this transaction.
        db.read_only = True
        return db.execute(
            "SELECT id, status_type, timestamp FROM jobs_jobstatus "
            "WHERE job_id = %s ORDER BY timestamp, id",
            (job_id,),
        ).fetchall()


@asynccontextmanager
async def mcp_session():
    # Keep initialization, calls and shutdown in the same async task.
    async with streamable_http_client(MCP_URL) as (reader, writer, _):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            yield session


class MCPTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.api = await self.enterAsyncContext(
            httpx.AsyncClient(base_url="http://backend:8000/api/jobs/", trust_env=False)
        )

    async def create(self, name):
        response = await self.api.post("", json={"name": name})
        self.assertEqual(response.status_code, 201, response.text)
        job = response.json()
        # Register cleanup immediately, even if a later assertion fails.
        self.addAsyncCleanup(self.delete, job["id"])
        return job

    async def delete(self, job_id):
        response = await self.api.delete(f"{job_id}/")
        self.assertEqual(response.status_code, 204, response.text)

    async def change(self, job, status):
        response = await self.api.patch(f"{job['id']}/", json={"status": status})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def call(self, session, name, **arguments):
        result = await session.call_tool(name, arguments)
        self.assertFalse(result.isError, result.content)
        data = result.structuredContent
        self.assertIsInstance(data, dict)
        # Some hosts display the JSON text instead of structuredContent.
        self.assertEqual(len(result.content), 1)
        self.assertEqual(json.loads(result.content[0].text), data)
        return data
