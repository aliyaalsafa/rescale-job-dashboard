"""Load the demo in one transaction. Only a confirmed reseed can remove data."""

import json
from itertools import batched

from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection, transaction

from jobs.models import Job, JobStatus, Status
from jobs.queries import job_activity, job_summary
from jobs.sample_data import sample_jobs


# Independent expectations from EVALS.md. A bug in the generator must not
# silently change the numbers we use to check its output.
EXPECTED = {
    "Current jobs": {"PENDING": 300, "RUNNING": 600, "COMPLETED": 117_890, "FAILED": 1_210},
    "24h events": {"PENDING": 3_000, "RUNNING": 2_703, "COMPLETED": 2_090, "FAILED": 13},
    "History entries": 358_806,
    "Distinct jobs failed (24h)": 12,
    "Recent failure IDs": list(range(71, 81)),
    "Recent failures truncated": True,
    "Jobs missing history": 0,
    "Status mismatches": 0,
    "Updated timestamp mismatches": 0,
}


def insert_jobs(reference):
    # bulk_create materializes its input. Limit the Python lists to one
    # batch, inserting the parent jobs before their foreign-key references.
    event_id = 0
    for batch in batched(sample_jobs(reference), 2_000):
        jobs = []
        history = []
        for job_id, name, events in batch:
            current_status, updated_at = events[-1]
            jobs.append(Job(
                id=job_id, name=name, created_at=events[0][1],
                current_status=current_status, updated_at=updated_at,
            ))
            # Assign IDs in chronological order so ties have a stable winner.
            for status, timestamp in events:
                event_id += 1
                history.append(JobStatus(
                    id=event_id, job_id=job_id, status_type=status, timestamp=timestamp,
                ))
        Job.objects.bulk_create(jobs)
        JobStatus.objects.bulk_create(history)


def check_history():
    """Check every job, including jobs without any events, in one query."""
    with connection.cursor() as cursor:
        cursor.execute("""
            -- 1. Take the newest event per job. The higher ID wins a tie.
            WITH latest AS (
                SELECT DISTINCT ON (job_id) job_id, status_type, timestamp
                FROM jobs_jobstatus
                ORDER BY job_id, timestamp DESC, id DESC
            )
            -- 2. A missing event has NULL fields, so count it separately
            --    from discrepancies in the recorded status or change time.
            SELECT COUNT(*) FILTER (WHERE latest.job_id IS NULL),
                   COUNT(*) FILTER (WHERE job.current_status <> latest.status_type),
                   COUNT(*) FILTER (WHERE job.updated_at <> latest.timestamp)
            FROM jobs_job AS job
            LEFT JOIN latest ON latest.job_id = job.id
        """)
        return cursor.fetchone()


def verify_seed():
    # Run the same queries as the REST endpoints while the load can still
    # roll back. No other writer can change these tables between checks.
    missing, statuses, timestamps = check_history()
    summary = job_summary()
    activity = job_activity(hours=24)
    observed = {
        "Current jobs": summary["by_status"],
        "24h events": activity["events"],
        "History entries": JobStatus.objects.count(),
        "Distinct jobs failed (24h)": activity["distinct_jobs_failed"],
        "Recent failure IDs": [row["job_id"] for row in activity["recent_failures"]],
        "Recent failures truncated": activity["recent_failures_truncated"],
        "Jobs missing history": missing,
        "Status mismatches": statuses,
        "Updated timestamp mismatches": timestamps,
    }
    differences = [
        f"{key}: expected {value}, observed {observed[key]}"
        for key, value in EXPECTED.items() if observed[key] != value
    ]
    if differences:
        raise CommandError("Seed verification failed. Rolling back.\n" + "\n".join(differences))
    return observed


def restart_sequences(cursor):
    # Explicit IDs bypass PostgreSQL's counters. RESTART rolls back with
    # this transaction if anything fails. setval() would survive a rollback.
    cursor.execute("""
        SELECT (SELECT MAX(id) + 1 FROM jobs_job),
               (SELECT MAX(id) + 1 FROM jobs_jobstatus)
    """)
    next_job, next_event = cursor.fetchone()
    cursor.execute("ALTER SEQUENCE jobs_job_id_seq RESTART WITH %s", [next_job])
    cursor.execute("ALTER SEQUENCE jobs_jobstatus_id_seq RESTART WITH %s", [next_event])


class Command(BaseCommand):
    help = "Load 120,000 sample jobs into empty job tables or preview a reseed."

    def add_arguments(self, parser):
        parser.add_argument("--reseed", action="store_true", help="Preview replacement.")
        parser.add_argument("--confirm", help="Only --reseed --confirm=1 replaces data.")

    def handle(self, *args, **options):
        reseed = options["reseed"]
        confirmed = options["confirm"] == "1"
        if not reseed:
            self.stdout.write(f"Database: {connection.settings_dict['NAME']}")

        # Common case for a repeated seed. Avoid blocking writers or doing
        # any maintenance on a populated database.
        if not reseed and self.already_populated():
            return

        with transaction.atomic(), connection.cursor() as cursor:
            if reseed:
                self.replace_if_confirmed(cursor, confirmed)
            else:
                # A second loader or API writer may have won the race since
                # the first check. Serialize writers and check again.
                cursor.execute("LOCK TABLE jobs_job, jobs_jobstatus IN EXCLUSIVE MODE")
                if self.already_populated():
                    return

            cursor.execute("SELECT statement_timestamp()")
            reference = cursor.fetchone()[0]
            self.stdout.write("Loading sample jobs and checking their histories...")
            insert_jobs(reference)
            observed = verify_seed()
            restart_sequences(cursor)

        self.stdout.write(f"Seed committed. UTC reference: {reference.isoformat()}")
        self.print_results(observed)

        # VACUUM cannot run inside a PostgreSQL transaction. A maintenance
        # failure here must not suggest that the committed data was lost.
        try:
            with connection.cursor() as cursor:
                cursor.execute("VACUUM ANALYZE jobs_job, jobs_jobstatus")
        except DatabaseError as error:
            raise CommandError(f"Seed committed, but VACUUM ANALYZE failed: {error}") from error
        self.stdout.write("VACUUM ANALYZE finished for jobs and history.")

    def already_populated(self):
        if Job.objects.exists() or JobStatus.objects.exists():
            self.stdout.write("Jobs or history already exist. No data changed.")
            return True
        return False

    def replace_if_confirmed(self, cursor, confirmed):
        # An unconfirmed preview only reads. For a real replacement take
        # TRUNCATE's lock first so the printed counts cannot go stale.
        if confirmed:
            cursor.execute("LOCK TABLE jobs_job, jobs_jobstatus IN ACCESS EXCLUSIVE MODE")
        cursor.execute("""
            SELECT (SELECT COUNT(*) FROM jobs_job),
                   (SELECT COUNT(*) FROM jobs_jobstatus)
        """)
        jobs, history = cursor.fetchone()
        preview = (
            f"Database: {connection.settings_dict['NAME']}\n"
            "WARNING: Reseeding deletes all jobs and history, including manual entries.\n"
            f"Jobs to delete: {jobs:,}\nHistory entries to delete: {history:,}"
        )
        if not confirmed:
            # Use the same stream as CommandError so Docker keeps the lines in order.
            self.stderr.write(preview)
            raise CommandError("No data deleted. To replace all jobs, run make reseed CONFIRM=1")
        self.stdout.write(preview)
        cursor.execute("TRUNCATE jobs_jobstatus, jobs_job")

    def print_results(self, observed):
        # Use the same column order as the README's reference table.
        headings = [*Status.values, "Total"]
        self.stdout.write(" " * 24 + "".join(f"{heading:>11}" for heading in headings))
        tables = ("Current jobs", "24h events")
        for label in tables:
            for source, results in (("Expected", EXPECTED), ("Observed", observed)):
                counts = results[label]
                row = "".join(f"{counts[s]:>11,}" for s in Status.values)
                self.stdout.write(f"{label:<14}{source:<10}{row}{sum(counts.values()):>11,}")

        for key, expected in EXPECTED.items():
            if key in tables:
                continue
            if isinstance(expected, list):
                self.stdout.write(f"{key} expected: {expected}\n{key} observed: {observed[key]}")
            elif isinstance(expected, bool):
                # Match the lowercase true/false in the API's JSON response.
                self.stdout.write(
                    f"{key}: expected {json.dumps(expected)}, observed {json.dumps(observed[key])}"
                )
            else:
                self.stdout.write(f"{key}: expected {expected:,}, observed {observed[key]:,}")
        self.stdout.write("Compare the untouched 24h report within 16 hours of the reference time.")
