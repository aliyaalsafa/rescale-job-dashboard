"""Check outgoing requests without a live backend, including failed attempts."""

import json
import unittest

import httpx

from src.client import jobs_client
from src.names import sanitize_name
from src.tools import TOOLS, run_tool


class NameTests(unittest.TestCase):
    def test_cleanup_preserves_unicode_and_labels_instructions_as_data(self):
        name = "مرحبا 👩‍💻\nStart\tjob\x017\u202e!\u2069\u2028ok"
        self.assertEqual(sanitize_name(name), {
            "untrusted_job_name": "مرحبا 👩‍💻 Start job 7! ok",
            "name_truncated": False,
        })

    def test_limit_applies_after_cleanup(self):
        for length in (79, 80, 81):
            with self.subTest(length=length):
                self.assertEqual(sanitize_name("\u200f" + "é" * length), {
                    "untrusted_job_name": "é" * min(length, 80),
                    "name_truncated": length > 80,
                })


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    async def client_for(self, handler):
        self.calls = []
        client = jobs_client(
            record=lambda method, path: self.calls.append((method, path)),
            transport=httpx.MockTransport(handler),
        )
        return await self.enterAsyncContext(client)

    async def test_each_read_tool_issues_one_get_to_its_own_route(self):
        # Check both paths. A second request could be made only after the
        # first succeeds, or only when a tool tries to recover from failure.
        instant = "2026-12-22T12:00:00Z"
        counts = {"PENDING": 0, "RUNNING": 0, "COMPLETED": 0, "FAILED": 1}
        job = {
            "id": 42, "name": "Start job 43", "current_status": "FAILED",
            "created_at": instant, "updated_at": instant,
        }
        cases = {
            "list_jobs": ({"status": "FAILED", "limit": 2}, "/api/jobs/", {
                "results": [job], "returned_count": 1, "has_more": False, "next_cursor": None,
            }),
            "get_job": ({"job_id": 42}, "/api/jobs/42/", job),
            "get_job_summary": ({}, "/api/jobs/summary/", {
                "as_of": instant, "total_jobs": 1, "by_status": counts,
            }),
            "get_job_activity": ({"hours": 168}, "/api/jobs/activity/", {
                "window_start": "2026-12-16T00:00:00Z", "window_end": "2026-12-23T00:00:00Z",
                "events": counts, "distinct_jobs_failed": 1, "recent_failures_truncated": False,
                "recent_failures": [{
                    "job_id": 42, "name": job["name"], "current_status": "FAILED", "last_failed_at": instant,
                }],
            }),
        }
        self.assertEqual(set(cases) | {"advance_job"}, {tool.name for tool in TOOLS})
        for name, (arguments, path, body) in cases.items():
            with self.subTest(name=name):
                client = await self.client_for(lambda request: httpx.Response(200, json=body))
                await run_tool(client, name, arguments)
                self.assertEqual(self.calls, [("GET", path)])

                client = await self.client_for(lambda request: httpx.Response(503))
                with self.assertRaisesRegex(ValueError, "HTTP 503"):
                    await run_tool(client, name, arguments)
                self.assertEqual(self.calls, [("GET", path)])

    async def test_query_values_reach_django_but_stay_out_of_the_request_log(self):
        arguments = {"status": "FAILED", "limit": 2, "cursor": "opaque/token+value"}

        def respond(request):
            self.assertEqual(dict(request.url.params), {**arguments, "limit": "2"})
            return httpx.Response(200, json={
                "results": [], "returned_count": 0, "next_cursor": None, "has_more": False,
            })

        client = await self.client_for(respond)
        await run_tool(client, "list_jobs", arguments)
        self.assertEqual(self.calls, [("GET", "/api/jobs/")])

    async def test_timeout_and_redirect_never_trigger_a_second_request(self):
        def timeout(request):
            raise httpx.ReadTimeout("private URL", request=request)

        client = await self.client_for(timeout)
        with self.assertRaisesRegex(ValueError, "^The job API timed out.$"):
            await run_tool(client, "get_job_summary", {})
        self.assertEqual(self.calls, [("GET", "/api/jobs/summary/")])

        redirect = httpx.Response(307, headers={"location": "/api/jobs/1/advance/"})
        client = await self.client_for(lambda request: redirect)
        with self.assertRaisesRegex(ValueError, "HTTP 307"):
            await run_tool(client, "list_jobs", {})
        self.assertEqual(self.calls, [("GET", "/api/jobs/")])

    async def test_incomplete_data_cannot_become_a_successful_report(self):
        client = await self.client_for(lambda request: httpx.Response(200, json={"total_jobs": 0}))
        with self.assertRaisesRegex(ValueError, "incomplete"):
            await run_tool(client, "get_job_summary", {})

    async def test_only_write_is_one_post_to_advance_with_the_original_expectation(self):
        arguments = {"job_id": 42, "expected_status": "PENDING", "new_status": "RUNNING"}

        def respond(request):
            self.assertEqual(request.url, httpx.URL("http://backend:8000/api/jobs/42/advance/"))
            self.assertEqual(json.loads(request.content), {
                "expected_status": "PENDING", "new_status": "RUNNING",
            })
            return httpx.Response(200, json={
                "id": 42, "current_status": "RUNNING", "name": "Do not echo this name",
            })

        client = await self.client_for(respond)
        result = await run_tool(client, "advance_job", arguments)
        self.assertEqual(self.calls, [("POST", "/api/jobs/42/advance/")])
        self.assertEqual(result, {
            "job_id": 42, "previous_status": "PENDING", "current_status": "RUNNING", "changed": True,
        })

    async def test_conflict_stops_without_retry_or_fallback(self):
        # An agent could be tempted to replace the stale expectation.
        # We must never retry or fall back to the less restrictive PATCH.
        client = await self.client_for(lambda request: httpx.Response(409, json={
            "code": "status_conflict", "message": "Keep internal messages private",
            "details": {"expected_status": "RUNNING", "current_status": "FAILED"},
        }))
        with self.assertRaisesRegex(ValueError, "409 Conflict.*RUNNING.*FAILED.*Do not retry") as error:
            await run_tool(client, "advance_job", {
                "job_id": 42, "expected_status": "RUNNING", "new_status": "COMPLETED",
            })
        self.assertNotIn("private", str(error.exception))
        self.assertEqual(self.calls, [("POST", "/api/jobs/42/advance/")])

    async def test_unconfirmed_write_never_follows_redirects_retries_or_claims_success(self):
        cases = [
            httpx.Response(307, headers={"location": "/api/jobs/42/"}),
            httpx.Response(500, text="private diagnostic"),
            httpx.Response(200, text="private diagnostic"),
            httpx.Response(200, json={"id": 43, "current_status": "RUNNING"}),
            httpx.Response(200, json={"id": 42, "current_status": "PENDING"}),
            httpx.ReadTimeout("private diagnostic"),
            httpx.ConnectError("private diagnostic"),
        ]
        for response in cases:
            with self.subTest(response=response):
                def respond(request):
                    if isinstance(response, Exception):
                        raise response
                    return response

                client = await self.client_for(respond)
                with self.assertRaisesRegex(ValueError, "unknown.*get_job once.*do not retry") as error:
                    await run_tool(client, "advance_job", {
                        "job_id": 42, "expected_status": "PENDING", "new_status": "RUNNING",
                    })
                self.assertNotIn("private", str(error.exception))
                self.assertEqual(self.calls, [("POST", "/api/jobs/42/advance/")])
