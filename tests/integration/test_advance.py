"""Exercise the write through MCP and verify the result independently."""

from datetime import datetime

from .support import MCPTestCase, mcp_session, read_job_history


class AdvanceTests(MCPTestCase):
    async def current_job(self, job_id):
        response = await self.api.get(f"{job_id}/")
        self.assertEqual(response.status_code, 200)
        return response.json()

    async def assert_unchanged(self, job, history):
        # Compare timestamps and event IDs too. A write followed by a reversal
        # could leave current_status looking correct.
        self.assertEqual(await self.current_job(job["id"]), job)
        self.assertEqual(read_job_history(job["id"]), history)

    async def test_each_forward_step_changes_only_the_selected_id_and_adds_one_event(self):
        duplicate = await self.create("Same name")
        untouched = read_job_history(duplicate["id"])
        async with mcp_session() as session:
            for start, target in [
                ("PENDING", "RUNNING"), ("RUNNING", "COMPLETED"), ("RUNNING", "FAILED"),
            ]:
                with self.subTest(start=start, target=target):
                    job = await self.create("Same name")
                    if start == "RUNNING":
                        await self.change(job, start)
                    job_id = job["id"]
                    before = read_job_history(job_id)
                    result = await self.call(
                        session, "advance_job", job_id=job_id, expected_status=start, new_status=target,
                    )
                    self.assertEqual(result, {
                        "job_id": job_id, "previous_status": start,
                        "current_status": target, "changed": True,
                    })
                    current = await self.current_job(job_id)
                    self.assertEqual(current["current_status"], target)
                    after = read_job_history(job_id)
                    self.assertEqual(after[:-1], before)
                    self.assertEqual(after[-1][1:], (target, datetime.fromisoformat(current["updated_at"])))
        await self.assert_unchanged(duplicate, untouched)

    async def test_matching_no_op_and_stale_repeat_have_different_outcomes(self):
        job = await self.create("Repeat")
        args = {"job_id": job["id"], "expected_status": "PENDING", "new_status": "RUNNING"}
        async with mcp_session() as session:
            await self.call(session, "advance_job", **args)
            current = await self.current_job(job["id"])
            history = read_job_history(job["id"])

            # The target matches, but the old PENDING expectation is stale.
            conflict = await session.call_tool("advance_job", args)
            self.assertTrue(conflict.isError)
            self.assertIn("409 Conflict", conflict.content[0].text)
            self.assertIn("RUNNING", conflict.content[0].text)
            self.assertIn("Do not retry", conflict.content[0].text)
            await self.assert_unchanged(current, history)

            # A separate same-status request with a matching expectation is a no-op.
            result = await self.call(
                session, "advance_job", job_id=job["id"], expected_status="RUNNING", new_status="RUNNING",
            )
            self.assertEqual(result, {
                "job_id": job["id"], "previous_status": "RUNNING",
                "current_status": "RUNNING", "changed": False,
            })
            await self.assert_unchanged(current, history)

    async def test_skips_backwards_moves_and_terminal_changes_are_rejected(self):
        async with mcp_session() as session:
            for start, target in [
                ("PENDING", "FAILED"), ("PENDING", "COMPLETED"), ("RUNNING", "PENDING"),
                ("COMPLETED", "RUNNING"), ("FAILED", "RUNNING"),
                ("COMPLETED", "FAILED"), ("FAILED", "COMPLETED"),
            ]:
                with self.subTest(start=start, target=target):
                    job = await self.create("Disallowed step")
                    if start != "PENDING":
                        job = await self.change(job, start)
                    history = read_job_history(job["id"])
                    result = await session.call_tool("advance_job", {
                        "job_id": job["id"], "expected_status": start, "new_status": target,
                    })
                    self.assertTrue(result.isError)
                    self.assertIn("HTTP 400", result.content[0].text)
                    await self.assert_unchanged(job, history)

    async def test_invalid_targets_missing_fields_and_extra_arguments_cannot_change_job(self):
        job = await self.create("Target")
        history = read_job_history(job["id"])
        args = {"job_id": job["id"], "expected_status": "PENDING", "new_status": "RUNNING"}
        cases = [
            {**args, "job_id": value}
            for value in (True, 0, -1, 1.0, 2**63, str(job["id"]), job["name"], [job["id"]])
        ]
        # Drop each required field separately.
        for key in args:
            incomplete = args.copy()
            del incomplete[key]
            cases.append(incomplete)
        cases.extend([
            {**args, "expected_status": "UNKNOWN"}, {**args, "new_status": "UNKNOWN"},
            {**args, "name": job["name"]}, {**args, "confirmed": True}, {**args, "method": "PATCH"},
        ])
        async with mcp_session() as session:
            for arguments in cases:
                with self.subTest(arguments=arguments):
                    result = await session.call_tool("advance_job", arguments)
                    self.assertTrue(result.isError, result.content)
            missing = await session.call_tool("advance_job", {**args, "job_id": 2**63 - 1})
            self.assertTrue(missing.isError)
            self.assertIn("HTTP 404", missing.content[0].text)
        await self.assert_unchanged(job, history)
