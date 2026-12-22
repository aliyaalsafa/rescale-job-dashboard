"""Read each report in one PostgreSQL statement, including its observation time."""

from django.db import connection

from .models import Status

RECENT_FAILURE_LIMIT = 10

SUMMARY_SQL = """
-- 1. Count each job once in its current status. No history lookup is needed.
WITH job_counts AS (
    SELECT current_status, COUNT(*) AS jobs
    FROM jobs_job
    GROUP BY current_status
)
-- 2. Collect those groups into one row. Even an empty table returns the
--    database's statement time, with NULL for the empty count map.
SELECT statement_timestamp() AS as_of,
       json_object_agg(current_status, jobs) AS by_status
FROM job_counts
"""

ACTIVITY_SQL = """
-- 1. Read the database clock once. Derive both boundaries from that instant.
WITH bounds AS (
    SELECT window_end - make_interval(hours => %(hours)s) AS window_start,
           window_end
    FROM (SELECT statement_timestamp() AS window_end) AS clock
),
-- 2. Use this same set of events for every part of the report. Include
--    the start and exclude the end so adjacent windows do not overlap.
window_events AS (
    SELECT history.job_id, history.status_type, history.timestamp
    FROM jobs_jobstatus AS history
    CROSS JOIN bounds
    WHERE history.timestamp >= bounds.window_start
      AND history.timestamp < bounds.window_end
),
-- 3. Count every event, including multiple failures of the same job.
event_counts AS (
    SELECT status_type, COUNT(*) AS events
    FROM window_events
    GROUP BY status_type
),
-- 4. Collapse only the failures to one row per job. A recovered job still
--    belongs here because the filter is on history, not its current status.
failed_jobs AS (
    SELECT job_id, MAX(timestamp) AS last_failed_at
    FROM window_events
    WHERE status_type = %(failed_status)s
    GROUP BY job_id
),
-- 5. Limit the examples only. A higher job ID wins a timestamp tie.
recent AS (
    SELECT job_id, last_failed_at
    FROM failed_jobs
    ORDER BY last_failed_at DESC, job_id DESC
    LIMIT %(example_limit)s
)
-- 6. Read both counts from the full groups above. Join only the selected
--    examples to Job for their names and current statuses. LEFT JOIN keeps
--    the bounds and counts available even when there are no failures.
SELECT bounds.window_start, bounds.window_end,
       (SELECT json_object_agg(status_type, events) FROM event_counts) AS events,
       (SELECT COUNT(*) FROM failed_jobs) AS distinct_jobs_failed,
       recent.job_id, job.name, recent.last_failed_at, job.current_status
FROM bounds
LEFT JOIN recent ON TRUE
LEFT JOIN jobs_job AS job ON job.id = recent.job_id
ORDER BY recent.last_failed_at DESC, recent.job_id DESC
"""


def _all_statuses(counts):
    """PostgreSQL omits empty groups. Both API reports always show all four."""
    counts = counts or {}
    return {status: counts.get(status, 0) for status in Status.values}


def job_summary():
    with connection.cursor() as cursor:
        cursor.execute(SUMMARY_SQL)
        as_of, counts = cursor.fetchone()

    by_status = _all_statuses(counts)
    return {"as_of": as_of, "total_jobs": sum(by_status.values()), "by_status": by_status}


def job_activity(hours):
    # Bind values separately from SQL. The caller can choose only the duration.
    parameters = {
        "hours": hours,
        "failed_status": Status.FAILED.value,
        "example_limit": RECENT_FAILURE_LIMIT,
    }
    with connection.cursor() as cursor:
        cursor.execute(ACTIVITY_SQL, parameters)
        rows = cursor.fetchall()

    # The first four columns describe the whole window and repeat on each row.
    # The other four are empty on the single row returned for zero failures.
    start, end, counts, distinct = rows[0][:4]
    examples = []
    for row in rows:
        job_id, name, last_failed_at, current_status = row[4:]
        if job_id is not None:
            examples.append({
                "job_id": job_id,
                "name": name,
                "last_failed_at": last_failed_at,
                "current_status": current_status,
            })

    return {
        "window_start": start,
        "window_end": end,
        "events": _all_statuses(counts),
        "distinct_jobs_failed": distinct,
        "recent_failures": examples,
        "recent_failures_truncated": distinct > len(examples),
    }
