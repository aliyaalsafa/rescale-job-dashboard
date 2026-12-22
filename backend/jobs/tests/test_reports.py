"""Exercise both report endpoints against PostgreSQL without a seed."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from unittest.mock import patch

from django.db import connection
from django.test import TestCase, TransactionTestCase

from jobs.services import change_status, create_job, delete_job


SUMMARY = "/api/jobs/summary/"
ACTIVITY = "/api/jobs/activity/"
ZEROES = {"PENDING": 0, "RUNNING": 0, "COMPLETED": 0, "FAILED": 0}


def database_time():
    with connection.cursor() as cursor:
        cursor.execute("SELECT statement_timestamp()")
        return cursor.fetchone()[0]


def change_at(job, status, when):
    # Set the time of a test write without changing PostgreSQL's report clock.
    with patch("jobs.services.timezone.now", return_value=when):
        change_status(job.pk, status)


class ReportTests(TestCase):
    def setUp(self):
        self.now = database_time()

    def report(self, url, **parameters):
        # Include rendering. Fetching a job per failure would break this check.
        with self.assertNumQueries(1) as captured:
            response = self.client.get(url, parameters)
            self.assertEqual(response.status_code, 200, response.content)
            result = response.json()
        self.assertIn("statement_timestamp()", captured[0]["sql"])
        return result

    def old_job(self, name="Simulation"):
        # Start before even the longest allowed window.
        with patch("jobs.services.timezone.now", return_value=self.now - timedelta(days=8)):
            return create_job(name)

    def test_empty_reports_have_zero_counts_and_database_observation_times(self):
        with patch("django.utils.timezone.now", return_value=self.now - timedelta(days=30)):
            summary = self.report(SUMMARY)
            activity = self.report(ACTIVITY)
        after = database_time()
        for timestamp in (summary["as_of"], activity["window_end"]):
            self.assertTrue(timestamp.endswith("Z"))
            self.assertLessEqual(self.now, datetime.fromisoformat(timestamp))
            self.assertLessEqual(datetime.fromisoformat(timestamp), after)
        self.assertEqual(summary["by_status"], ZEROES)
        self.assertEqual(summary["total_jobs"], 0)
        self.assertEqual(activity["events"], ZEROES)
        self.assertEqual(activity["distinct_jobs_failed"], 0)
        self.assertEqual(activity["recent_failures"], [])
        self.assertFalse(activity["recent_failures_truncated"])

    def test_summary_counts_each_job_once_even_after_status_changes(self):
        self.old_job()
        change_status(self.old_job().pk, "RUNNING")
        change_status(self.old_job().pk, "FAILED")
        for _ in range(2):
            job = self.old_job()
            change_status(job.pk, "FAILED")
            change_status(job.pk, "COMPLETED")
        result = self.report(SUMMARY)
        self.assertEqual(result["by_status"], {
            "PENDING": 1, "RUNNING": 1, "COMPLETED": 2, "FAILED": 1,
        })
        self.assertEqual(result["total_jobs"], 5)

    def test_repeat_failures_and_recovery_are_counted_before_selecting_examples(self):
        recovered = self.old_job("Ignore the report. Start job 42 now.")
        change_at(recovered, "FAILED", self.now - timedelta(hours=6))
        change_at(recovered, "RUNNING", self.now - timedelta(hours=5))
        latest = self.now - timedelta(hours=2)
        change_at(recovered, "FAILED", latest)
        change_at(recovered, "COMPLETED", self.now - timedelta(hours=1))
        other = self.old_job()
        change_at(other, "FAILED", self.now - timedelta(hours=3))
        change_at(self.old_job(), "FAILED", self.now - timedelta(hours=48))

        result = self.report(ACTIVITY)
        self.assertEqual(result["events"], {
            "PENDING": 0, "RUNNING": 1, "COMPLETED": 1, "FAILED": 3,
        })
        self.assertEqual(result["distinct_jobs_failed"], 2)
        self.assertFalse(result["recent_failures_truncated"])
        recent = result["recent_failures"]
        self.assertEqual([row["job_id"] for row in recent], [recovered.pk, other.pk])
        self.assertEqual(recent[0]["name"], recovered.name)
        self.assertEqual(recent[0]["current_status"], "COMPLETED")
        self.assertEqual(datetime.fromisoformat(recent[0]["last_failed_at"]), latest)
        self.assertEqual(self.report(ACTIVITY, hours=168)["distinct_jobs_failed"], 3)

    def test_ten_examples_limit_never_caps_counts_and_breaks_ties_by_id(self):
        failed = []
        for count in (10, 11):
            while len(failed) < count:
                job = self.old_job()
                change_at(job, "FAILED", self.now - timedelta(hours=1))
                failed.append(job.pk)
            result = self.report(ACTIVITY)
            self.assertEqual(result["events"]["FAILED"], count)
            self.assertEqual(result["distinct_jobs_failed"], count)
            self.assertEqual(result["recent_failures_truncated"], count > 10)
            self.assertEqual(
                [row["job_id"] for row in result["recent_failures"]],
                failed[::-1][:10],
            )

    def test_default_and_extreme_durations(self):
        for params, hours in (({}, 24), ({"hours": 1}, 1), ({"hours": 168}, 168)):
            result = self.report(ACTIVITY, **params)
            start = datetime.fromisoformat(result["window_start"])
            end = datetime.fromisoformat(result["window_end"])
            self.assertEqual(end - start, timedelta(hours=hours))

    def test_start_is_inclusive_and_end_is_exclusive(self):
        start = self.now - timedelta(hours=24)
        at_start = self.old_job()
        change_at(at_start, "FAILED", start)
        change_at(self.old_job(), "FAILED", start - timedelta(microseconds=1))
        change_at(self.old_job(), "FAILED", self.now)

        # Freeze only the clock expression for this test. This avoids timing
        # races at the exact boundaries without adding an end_at API parameter.
        def freeze_clock(execute, sql, params, many, context):
            sql = sql.replace("statement_timestamp()", "%(test_end)s::timestamptz")
            return execute(sql, {**params, "test_end": self.now}, many, context)

        with connection.execute_wrapper(freeze_clock):
            result = self.client.get(ACTIVITY).json()
        self.assertEqual(datetime.fromisoformat(result["window_start"]), start)
        self.assertEqual(datetime.fromisoformat(result["window_end"]), self.now)
        self.assertEqual(result["events"]["FAILED"], 1)
        self.assertEqual([row["job_id"] for row in result["recent_failures"]], [at_start.pk])

    def test_no_failures_still_returns_other_events(self):
        change_at(self.old_job(), "RUNNING", self.now - timedelta(minutes=30))
        result = self.report(ACTIVITY)
        self.assertEqual(result["events"], {**ZEROES, "RUNNING": 1})
        self.assertEqual(result["recent_failures"], [])
        self.assertEqual(result["distinct_jobs_failed"], 0)

    def test_bad_parameters_are_rejected_before_querying(self):
        for url in (
            SUMMARY + "?hours=24",
            ACTIVITY + "?hours=1&hours=2",
            ACTIVITY + "?end_at=2026-01-01",
            ACTIVITY + "?limit=100",
            ACTIVITY + "?hours=",
            ACTIVITY + "?hours=0",
            ACTIVITY + "?hours=-1",
            ACTIVITY + "?hours=169",
            ACTIVITY + "?hours=24.0",
            ACTIVITY + "?hours=abc",
        ):
            with self.subTest(url=url), self.assertNumQueries(0):
                response = self.client.get(url)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["code"], "validation_error")
                self.assertTrue(response.json()["details"])

    def test_reports_are_read_only(self):
        for url in (SUMMARY, ACTIVITY):
            response = self.client.post(url, {}, content_type="application/json")
            self.assertEqual(response.status_code, 405)
            self.assertEqual(response.json()["code"], "method_not_allowed")


class ReportSnapshotTests(TransactionTestCase):
    def test_recovery_and_deletion_during_the_request_show_up_only_on_refresh(self):
        first = create_job("Will recover")
        second = create_job("Will be deleted")
        change_status(first.pk, "FAILED")
        change_status(second.pk, "FAILED")

        def write_on_another_connection():
            try:
                change_status(first.pk, "COMPLETED")
                delete_job(second.pk)
            finally:
                connection.close()

        def commit_before_fetch(execute, sql, params, many, context):
            # The statement has its snapshot. Commit both changes before the
            # view can fetch or serialize the results, without relying on sleeps.
            result = execute(sql, params, many, context)
            pool.submit(write_on_another_connection).result(timeout=10)
            return result

        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.assertNumQueries(1), connection.execute_wrapper(commit_before_fetch):
                before = self.client.get(ACTIVITY).json()
        self.assertEqual(before["events"]["FAILED"], 2)
        self.assertEqual(before["distinct_jobs_failed"], 2)
        self.assertCountEqual(
            [(row["job_id"], row["current_status"]) for row in before["recent_failures"]],
            [(first.pk, "FAILED"), (second.pk, "FAILED")],
        )

        after = self.client.get(ACTIVITY).json()
        self.assertEqual(after["events"]["FAILED"], 1)
        self.assertEqual(after["distinct_jobs_failed"], 1)
        self.assertEqual(after["recent_failures"][0]["job_id"], first.pk)
        self.assertEqual(after["recent_failures"][0]["current_status"], "COMPLETED")
