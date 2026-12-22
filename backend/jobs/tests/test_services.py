"""Exercise both status policies through the same transactional write path."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase, TransactionTestCase

from jobs.models import Job, JobStatus, Status
from jobs.services import (
    StatusConflict,
    advance_job,
    change_status,
    create_job,
    delete_job,
)


class JobWriteTests(TestCase):
    def assert_state(self, job, expected, event_count):
        """Read back both tables so a change only in Python cannot pass."""
        job.refresh_from_db()
        self.assertEqual(job.current_status, expected)
        self.assertEqual(job.history.count(), event_count)
        latest = job.history.first()
        self.assertEqual(latest.status_type, expected)
        self.assertEqual(latest.timestamp, job.updated_at)

    def test_create_trims_name_allows_duplicates_and_starts_pending(self):
        name = "x" * 255
        first = create_job(f"  {name}\n")
        second = create_job(name)
        self.assertNotEqual(first.pk, second.pk)
        for job in (first, second):
            self.assertEqual(job.name, name)
            self.assert_state(job, Status.PENDING, 1)
            self.assertEqual(job.created_at, job.updated_at)

    def test_invalid_names_leave_no_rows(self):
        for name in ("", " \t\n", "x" * 256, None, "a\x00b"):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                create_job(name)
        self.assertFalse(Job.objects.exists())
        self.assertFalse(JobStatus.objects.exists())

    def test_dashboard_accepts_all_status_changes(self):
        for start in Status.values:
            for target in Status.values:
                with self.subTest(start=start, target=target):
                    job = create_job("Dashboard")
                    change_status(job.pk, start)
                    before = job.history.count()
                    change_status(job.pk, target, expected_status=start)
                    self.assert_state(job, target, before + int(start != target))

    def test_advance_allows_only_one_forward_step(self):
        allowed = {
            ("PENDING", "RUNNING"),
            ("RUNNING", "COMPLETED"),
            ("RUNNING", "FAILED"),
        }
        for start in Status.values:
            for target in Status.values:
                with self.subTest(start=start, target=target):
                    job = create_job("Agent")
                    change_status(job.pk, start)
                    before = job.history.count()
                    if (start, target) in allowed:
                        advance_job(job.pk, target, expected_status=start)
                        self.assert_state(job, target, before + 1)
                    elif start == target:
                        advance_job(job.pk, target, expected_status=start)
                        self.assert_state(job, start, before)
                    else:
                        with self.assertRaises(ValidationError):
                            advance_job(job.pk, target, expected_status=start)
                        self.assert_state(job, start, before)

    def test_plain_and_conditional_repeats_preserve_updated_at(self):
        job = create_job("Repeat")
        timestamp = job.updated_at
        change_status(job.pk, "PENDING")
        change_status(job.pk, "PENDING", expected_status="PENDING")
        self.assert_state(job, Status.PENDING, 1)
        self.assertEqual(job.updated_at, timestamp)

    def test_stale_expectation_wins_even_when_target_matches(self):
        job = create_job("Stale")
        change_status(job.pk, "RUNNING")
        for write in (change_status, advance_job):
            with self.subTest(write=write.__name__):
                with self.assertRaises(StatusConflict) as error:
                    write(job.pk, "RUNNING", expected_status="PENDING")
                self.assertEqual(error.exception.current_status, "RUNNING")
                self.assert_state(job, Status.RUNNING, 2)

    def test_advance_requires_one_positive_integer_id(self):
        job = create_job("Simulation")
        for invalid in (job.name, [job.pk], True, str(job.pk), 0, -1):
            with self.subTest(target=invalid), self.assertRaises(ValidationError):
                advance_job(invalid, "RUNNING", expected_status="PENDING")
        self.assert_state(job, Status.PENDING, 1)

    def test_invalid_status_or_missing_advance_expectation_cannot_write(self):
        job = create_job("Invalid")
        for write in (change_status, advance_job):
            with self.assertRaises(ValidationError):
                write(job.pk, "UNKNOWN", expected_status="PENDING")
            with self.assertRaises(ValidationError):
                write(job.pk, "RUNNING", expected_status="UNKNOWN")
        with self.assertRaises(ValidationError):
            advance_job(job.pk, "RUNNING", expected_status=None)
        self.assert_state(job, Status.PENDING, 1)

    def test_higher_history_id_wins_when_timestamps_tie(self):
        job = create_job("Tied events")
        with patch("jobs.services.timezone.now", return_value=job.created_at):
            change_status(job.pk, "RUNNING")
            change_status(job.pk, "FAILED")
        self.assert_state(job, Status.FAILED, 3)
        self.assertEqual(job.history.filter(timestamp=job.created_at).count(), 3)

    def test_a_backward_clock_step_cannot_put_the_new_event_before_the_old_one(self):
        job = create_job("Clock adjustment")
        earlier = job.created_at - timedelta(seconds=1)
        with patch("jobs.services.timezone.now", return_value=earlier):
            change_status(job.pk, "RUNNING")
        self.assert_state(job, Status.RUNNING, 2)
        self.assertEqual(job.updated_at, job.created_at)

    def test_failed_initial_event_rolls_back_the_job(self):
        with patch.object(JobStatus, "save", side_effect=RuntimeError("event failed")):
            with self.assertRaisesRegex(RuntimeError, "event failed"):
                create_job("Rollback")
        self.assertFalse(Job.objects.exists())
        self.assertFalse(JobStatus.objects.exists())

    def test_failed_job_update_rolls_back_the_event(self):
        job = create_job("Rollback")
        with patch.object(Job, "save", side_effect=RuntimeError("update failed")):
            with self.assertRaisesRegex(RuntimeError, "update failed"):
                change_status(job.pk, "RUNNING")
        self.assert_state(job, Status.PENDING, 1)

    def test_delete_removes_only_the_selected_job_and_its_history(self):
        job = create_job("Duplicate")
        other = create_job("Duplicate")
        change_status(job.pk, "RUNNING")
        delete_job(job.pk)
        self.assertFalse(Job.objects.filter(pk=job.pk).exists())
        self.assertFalse(JobStatus.objects.filter(job_id=job.pk).exists())
        self.assert_state(other, Status.PENDING, 1)


class ConcurrentWriteTests(TransactionTestCase):
    def test_competing_terminal_updates_produce_one_event_and_one_conflict(self):
        # TransactionTestCase commits setup so two independent connections can
        # see the job. A normal TestCase wraps setup in an uncommitted transaction.
        job = create_job("Concurrent")
        change_status(job.pk, "RUNNING")
        ready = Barrier(2)

        def finish(target):
            try:
                # Establish both database connections before either writer starts.
                connection.ensure_connection()
                ready.wait(timeout=5)
                advance_job(job.pk, target, expected_status="RUNNING")
                return target
            except StatusConflict:
                return "conflict"
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(finish, ["COMPLETED", "FAILED"]))

        job.refresh_from_db()
        self.assertIn(job.current_status, ["COMPLETED", "FAILED"])
        self.assertCountEqual(results, [job.current_status, "conflict"])
        self.assertEqual(job.history.count(), 3)
        self.assertEqual(job.history.first().status_type, job.current_status)
