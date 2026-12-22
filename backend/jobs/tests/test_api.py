"""Send real JSON requests through Django's URL routing and DRF views."""

from unittest.mock import patch

from rest_framework.test import APITestCase

from jobs.models import Job, JobStatus, Status
from jobs.services import change_status, create_job


class JobApiTests(APITestCase):
    def setUp(self):
        self.job = create_job("Simulation")
        self.detail = f"/api/jobs/{self.job.pk}/"
        self.advance = self.detail + "advance/"

    def assert_error(self, response, status, code):
        self.assertEqual(response.status_code, status)
        body = response.json()
        self.assertEqual(set(body), {"code", "message", "details"})
        self.assertEqual(body["code"], code)
        self.assertIsInstance(body["message"], str)
        self.assertTrue(body["message"])
        self.assertIsInstance(body["details"], dict)
        return body["details"]

    def assert_state(self, expected, count):
        self.job.refresh_from_db()
        self.assertEqual(self.job.current_status, expected)
        self.assertEqual(self.job.history.count(), count)
        self.assertEqual(self.job.history.first().status_type, expected)
        self.assertEqual(self.job.history.first().timestamp, self.job.updated_at)

    def test_create_and_retrieve_return_the_same_public_fields(self):
        response = self.client.post("/api/jobs/", {"name": "  Simulation  "}, format="json")
        self.assertEqual(response.status_code, 201)
        job = response.json()
        self.assertEqual(set(job), {"id", "name", "current_status", "created_at", "updated_at"})
        self.assertNotEqual(job["id"], self.job.pk)
        self.assertEqual(job["name"], "Simulation")
        self.assertEqual(job["current_status"], "PENDING")
        self.assertEqual(job["created_at"], job["updated_at"])
        self.assertEqual(JobStatus.objects.get(job_id=job["id"]).status_type, "PENDING")
        detail = self.client.get(f"/api/jobs/{job['id']}/")
        self.assertEqual(detail.status_code, 200)
        self.assertEqual(detail.json(), job)

    def test_bad_creates_cannot_supply_status_or_leave_rows(self):
        for data in (
            {}, {"name": "  "}, {"name": "x" * 256}, {"name": 123},
            {"name": "Bad", "current_status": "FAILED"}, {"name": "Bad", "id": 2},
        ):
            with self.subTest(data=data):
                response = self.client.post("/api/jobs/", data, format="json")
                self.assert_error(response, 400, "validation_error")
        self.assertEqual(Job.objects.count(), 1)
        self.assertEqual(JobStatus.objects.count(), 1)

    def test_plain_patch_needs_only_status(self):
        response = self.client.patch(self.detail, {"status": "RUNNING"}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["current_status"], "RUNNING")
        self.assert_state("RUNNING", 2)

    def test_patch_can_reopen_but_advance_cannot(self):
        change_status(self.job.pk, "FAILED")
        response = self.client.post(
            self.advance, {"expected_status": "FAILED", "new_status": "RUNNING"}, format="json"
        )
        self.assert_error(response, 400, "validation_error")
        self.assert_state("FAILED", 2)
        response = self.client.patch(
            self.detail, {"expected_status": "FAILED", "status": "RUNNING"}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.assert_state("RUNNING", 3)

    def test_repeated_patch_does_not_change_timestamp_or_history(self):
        before = self.job.updated_at
        for body in ({"status": "PENDING"}, {"status": "PENDING", "expected_status": "PENDING"}):
            response = self.client.patch(self.detail, body, format="json")
            self.assertEqual(response.status_code, 200)
            self.assert_state("PENDING", 1)
            self.assertEqual(self.job.updated_at, before)

    def test_invalid_patch_cannot_silently_drop_an_expectation(self):
        for body in (
            {}, {"status": "UNKNOWN"}, {"status": "RUNNING", "expected_status": None},
            {"status": "RUNNING", "expected_staus": "FAILED"}, {"current_status": "RUNNING"},
        ):
            with self.subTest(body=body):
                response = self.client.patch(self.detail, body, format="json")
                self.assert_error(response, 400, "validation_error")
        response = self.client.patch(
            self.detail + "?expected_status=FAILED", {"status": "RUNNING"}, format="json"
        )
        self.assert_error(response, 400, "validation_error")
        self.assert_state("PENDING", 1)

    def test_advance_requires_an_expectation_and_a_single_allowed_step(self):
        for body in (
            {"new_status": "RUNNING"},
            {"new_status": "RUNNING", "expected_status": None},
            {"new_status": "RUNNING", "expected_status": "PENDING", "forward_only": False},
            {"new_status": "FAILED", "expected_status": "PENDING"},
            {"new_status": "COMPLETED", "expected_status": "PENDING"},
        ):
            with self.subTest(body=body):
                response = self.client.post(self.advance, body, format="json")
                self.assert_error(response, 400, "validation_error")
                self.assert_state("PENDING", 1)
        response = self.client.post(
            self.advance, {"new_status": "RUNNING", "expected_status": "PENDING"}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["current_status"], "RUNNING")
        self.assert_state("RUNNING", 2)

    def test_stale_expectation_beats_a_matching_target_on_both_routes(self):
        change_status(self.job.pk, "RUNNING")
        for method, url, field in (
            (self.client.patch, self.detail, "status"),
            (self.client.post, self.advance, "new_status"),
        ):
            response = method(url, {field: "RUNNING", "expected_status": "PENDING"}, format="json")
            details = self.assert_error(response, 409, "status_conflict")
            self.assertEqual(details, {"expected_status": "PENDING", "current_status": "RUNNING"})
            self.assert_state("RUNNING", 2)

    def test_stale_advance_cannot_change_a_terminal_result(self):
        change_status(self.job.pk, "RUNNING")
        finished = self.client.post(
            self.advance, {"expected_status": "RUNNING", "new_status": "FAILED"}, format="json"
        )
        self.assertEqual(finished.status_code, 200)
        stale = self.client.post(
            self.advance, {"expected_status": "RUNNING", "new_status": "COMPLETED"}, format="json"
        )
        details = self.assert_error(stale, 409, "status_conflict")
        self.assertEqual(details, {"expected_status": "RUNNING", "current_status": "FAILED"})
        self.assert_state("FAILED", 3)

    def test_delete_rejects_unsupported_conditions_before_removing_anything(self):
        response = self.client.delete(self.detail + "?expected_status=RUNNING")
        self.assert_error(response, 400, "validation_error")
        response = self.client.delete(self.detail, {"expected_status": "RUNNING"}, format="json")
        self.assert_error(response, 400, "validation_error")
        self.assert_state("PENDING", 1)

    def test_delete_removes_job_and_history_then_returns_not_found(self):
        change_status(self.job.pk, "RUNNING")
        response = self.client.delete(self.detail)
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b"")
        self.assertFalse(Job.objects.exists())
        self.assertFalse(JobStatus.objects.exists())
        self.assert_error(self.client.get(self.detail), 404, "not_found")
        self.assert_error(self.client.delete(self.detail), 404, "not_found")
        response = self.client.patch(self.detail, {"status": "PENDING"}, format="json")
        self.assert_error(response, 404, "not_found")

    def test_framework_errors_use_the_same_format(self):
        self.assert_error(self.client.get("/api/unknown/"), 404, "not_found")
        self.assert_error(self.client.put(self.detail, {}, format="json"), 405, "method_not_allowed")
        invalid = self.client.patch(self.detail, "{", content_type="application/json")
        self.assert_error(invalid, 400, "parse_error")
        plain = self.client.patch(self.detail, "RUNNING", content_type="text/plain")
        self.assert_error(plain, 415, "unsupported_media_type")
        self.assert_state(Status.PENDING, 1)

    def test_unexpected_failures_do_not_expose_internal_details(self):
        # Let Django render its actual error response instead of re-raising in the test.
        self.client.raise_request_exception = False
        with patch("jobs.views.job_page", side_effect=RuntimeError("private data")):
            response = self.client.get("/api/jobs/")
        self.assert_error(response, 500, "server_error")
        self.assertNotIn(b"private data", response.content)
