"""Check storage rules independently of the application write functions."""

from django.db import IntegrityError, transaction
from django.test import TestCase

from jobs.models import Job, JobStatus, Status
from jobs.services import create_job


class JobModelTests(TestCase):
    def test_database_rejects_blank_names_and_invalid_statuses(self):
        # bulk_create skips model validation. Each failed insert gets its own
        # savepoint so PostgreSQL can continue with the next check.
        for name in ("", "   ", "\t\n"):
            with self.subTest(name=name):
                with self.assertRaises(IntegrityError), transaction.atomic():
                    Job.objects.bulk_create([Job(name=name)])

        with self.assertRaises(IntegrityError), transaction.atomic():
            Job.objects.create(name="Bad status", current_status="UNKNOWN")
        job = create_job("Valid")
        with self.assertRaises(IntegrityError), transaction.atomic():
            JobStatus.objects.create(job=job, status_type="UNKNOWN")
        self.assertEqual(job.history.count(), 1)

    def test_creation_time_ties_use_descending_id(self):
        first = create_job("First")
        second = create_job("Second")
        Job.objects.filter(pk=second.pk).update(created_at=first.created_at)
        self.assertEqual(list(Job.objects.all()), [second, first])

    def test_list_reads_current_status_without_per_job_history_queries(self):
        for size in (1, 25):
            for number in range(Job.objects.count(), size):
                create_job(f"Simulation {number}")
            for filters in ({}, {"current_status": Status.PENDING}):
                with self.subTest(size=size, filters=filters):
                    page = Job.objects.filter(**filters)[:25]
                    with self.assertNumQueries(1):
                        statuses = [job.current_status for job in page]
                    self.assertEqual(statuses, [Status.PENDING] * size)
