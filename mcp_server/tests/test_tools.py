"""Check outgoing requests without a live backend, including failed attempts."""

import unittest

import httpx

from src.client import jobs_client
from src.names import sanitize_name
from src.tools import READ_TOOLS, read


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

    async def test_each_tool_issues_one_get_to_its_own_route(self):
        # Reject every request at the destination. The HTTPX hook must
        # still record all attempts, including an accidental retry or write.
        client = await self.client_for(lambda request: httpx.Response(503))
        cases = {
            "list_jobs": ({"status": "FAILED", "limit": 2}, "/api/jobs/"),
            "get_job": ({"job_id": 42}, "/api/jobs/42/"),
            "get_job_summary": ({}, "/api/jobs/summary/"),
            "get_job_activity": ({"hours": 168}, "/api/jobs/activity/"),
        }
        self.assertEqual(set(cases), {tool.name for tool in READ_TOOLS})
        for name, (arguments, path) in cases.items():
            with self.subTest(name=name):
                self.calls.clear()
                with self.assertRaisesRegex(ValueError, "HTTP 503"):
                    await read(client, name, arguments)
                self.assertEqual(self.calls, [("GET", path)])

    async def test_query_values_reach_django_but_stay_out_of_the_request_log(self):
        arguments = {"status": "FAILED", "limit": 2, "cursor": "opaque/token+value"}

        def respond(request):
            self.assertEqual(dict(request.url.params), {**arguments, "limit": "2"})
            return httpx.Response(200, json={
                "results": [], "returned_count": 0, "next_cursor": None, "has_more": False,
            })

        client = await self.client_for(respond)
        await read(client, "list_jobs", arguments)
        self.assertEqual(self.calls, [("GET", "/api/jobs/")])

    async def test_timeout_and_redirect_never_trigger_a_second_request(self):
        def timeout(request):
            raise httpx.ReadTimeout("private URL", request=request)

        client = await self.client_for(timeout)
        with self.assertRaisesRegex(ValueError, "^The job API timed out.$"):
            await read(client, "get_job_summary", {})
        self.assertEqual(self.calls, [("GET", "/api/jobs/summary/")])

        redirect = httpx.Response(307, headers={"location": "/api/jobs/1/advance/"})
        client = await self.client_for(lambda request: redirect)
        with self.assertRaisesRegex(ValueError, "HTTP 307"):
            await read(client, "list_jobs", {})
        self.assertEqual(self.calls, [("GET", "/api/jobs/")])

    async def test_incomplete_data_cannot_become_a_successful_report(self):
        client = await self.client_for(lambda request: httpx.Response(200, json={"total_jobs": 0}))
        with self.assertRaisesRegex(ValueError, "incomplete"):
            await read(client, "get_job_summary", {})
