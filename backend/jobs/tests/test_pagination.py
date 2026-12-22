"""Check cursor boundaries and SQL counts around the rendered HTTP response."""

from datetime import timedelta

from django.test import TestCase
from django.utils import timezone

from jobs.models import Job, JobStatus
from jobs.services import change_status, create_job, delete_job


class JobPageTests(TestCase):
    def tied_jobs(self, count):
        # Build one large timestamp tie cheaply, including its initial history.
        now = timezone.now()
        jobs = Job.objects.bulk_create([
            Job(name=f"Simulation {n}", created_at=now, updated_at=now) for n in range(count)
        ])
        JobStatus.objects.bulk_create([
            JobStatus(job=job, status_type=job.current_status, timestamp=now) for job in jobs
        ])
        return [job.pk for job in reversed(jobs)]

    def page(self, **params):
        with self.assertNumQueries(1):
            response = self.client.get("/api/jobs/", params)
            self.assertEqual(response.status_code, 200, response.content)
            page = response.json()
        self.assertEqual(page["returned_count"], len(page["results"]))
        self.assertEqual(page["has_more"], page["next_cursor"] is not None)
        return page

    def test_empty_list_has_no_cursors(self):
        self.assertEqual(self.page(), {
            "results": [], "returned_count": 0, "has_more": False,
            "next_cursor": None, "previous_cursor": None,
        })

    def test_one_query_for_one_job_and_a_full_page_with_and_without_filter(self):
        for size in (1, 25):
            self.tied_jobs(size - Job.objects.count())
            for params in ({}, {"status": "PENDING"}):
                with self.subTest(size=size, params=params):
                    page = self.page(**params)
                    self.assertEqual(page["returned_count"], size)
                    self.assertFalse(page["has_more"])

    def test_1100_tied_jobs_page_forward_and_backward_without_repeats(self):
        # DRF's default position/offset cursor repeated page 41 in this case.
        ids = self.tied_jobs(1100)
        pages = [ids[start:start + 25] for start in range(0, len(ids), 25)]
        page = self.page()
        self.assertIsNone(page["previous_cursor"])
        for index, expected in enumerate(pages):
            if index:
                page = self.page(cursor=page["next_cursor"])
            self.assertEqual([job["id"] for job in page["results"]], expected)
        self.assertIsNone(page["next_cursor"])
        for expected in reversed(pages[:-1]):
            page = self.page(cursor=page["previous_cursor"])
            self.assertEqual([job["id"] for job in page["results"]], expected)
        self.assertIsNone(page["previous_cursor"])

    def test_filter_uses_current_status_and_keeps_the_newest_job_first(self):
        ids = self.tied_jobs(5)
        for job_id in ids[:4]:
            change_status(job_id, "RUNNING")
        change_status(ids[2], "FAILED")
        # The oldest ID among RUNNING jobs has the newest creation time.
        later = timezone.now() + timedelta(seconds=1)
        Job.objects.filter(pk=ids[3]).update(created_at=later)
        first = self.page(status="RUNNING", limit=2)
        self.assertEqual([job["id"] for job in first["results"]], [ids[3], ids[0]])
        second = self.page(status="RUNNING", limit=2, cursor=first["next_cursor"])
        self.assertEqual([job["id"] for job in second["results"]], [ids[1]])
        self.assertIsNone(second["next_cursor"])
        previous = self.page(status="RUNNING", limit=2, cursor=second["previous_cursor"])
        self.assertEqual(previous["results"], first["results"])

    def test_deleted_boundary_and_newer_insert_do_not_shift_the_next_page(self):
        ids = self.tied_jobs(5)
        first = self.page(limit=2)
        delete_job(ids[1])
        create_job("Newer")
        second = self.page(limit=2, cursor=first["next_cursor"])
        self.assertEqual([job["id"] for job in second["results"]], ids[2:4])

    def test_reject_bad_filters_limits_and_mismatched_or_altered_cursors(self):
        self.tied_jobs(2)
        cursor = self.page(limit=1, status="PENDING")["next_cursor"]
        for params in (
            {"status": "UNKNOWN"}, {"status": ["RUNNING", "PENDING"]},
            {"limit": 0}, {"limit": 101}, {"limit": "abc"}, {"limit": "1.5"},
            {"cursor": ""}, {"cursor": "broken"}, {"cursor": cursor},
            {"cursor": cursor, "status": "RUNNING"},
            {"cursor": cursor + "x", "status": "PENDING"}, {"offset": 5},
        ):
            with self.subTest(params=params):
                response = self.client.get("/api/jobs/", params)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.json()["code"], "validation_error")
                self.assertTrue(response.json()["details"])
