"""Application writes go through these functions to keep both tables in sync."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import Job, JobStatus, Status


class StatusConflict(Exception):
    """The caller observed a different status. The API will report HTTP 409."""

    def __init__(self, expected_status, current_status):
        self.expected_status = expected_status
        self.current_status = current_status
        super().__init__(f"Expected {expected_status}, found {current_status}.")


FORWARD_STEPS = {
    (Status.PENDING, Status.RUNNING),
    (Status.RUNNING, Status.COMPLETED),
    (Status.RUNNING, Status.FAILED),
}


@transaction.atomic
def create_job(name: str) -> Job:
    """Create a job and its initial event together, or roll back both."""
    if not isinstance(name, str) or "\x00" in name:
        raise ValidationError({"name": "Enter a text name without null characters."})

    now = timezone.now()
    job = Job(name=name.strip(), created_at=now, updated_at=now)
    # Validate blank names, length and choices here. PostgreSQL checks the
    # constraints on insert, so we can skip a separate query for each one.
    job.full_clean(validate_constraints=False)
    job.save()
    JobStatus.objects.create(job=job, status_type=job.current_status, timestamp=now)
    return job


def change_status(
    job_id: int, new_status: str, *, expected_status: str | None = None
) -> Job:
    """Dashboard PATCH allows any recognized status, including reopening."""
    return _change_status(job_id, new_status, expected_status, forward_only=False)


def advance_job(job_id: int, new_status: str, *, expected_status: str) -> Job:
    """The advance route always requires the status observed by the caller."""
    if expected_status is None:
        raise ValidationError({"expected_status": "This status is required to advance."})
    return _change_status(job_id, new_status, expected_status, forward_only=True)


def _lock_job(job_id: int) -> Job:
    # An exact integer check also rejects True, which Python treats as 1.
    if type(job_id) is not int or job_id <= 0:
        raise ValidationError({"job_id": "Supply one positive integer job ID."})
    return Job.objects.select_for_update().get(pk=job_id)


@transaction.atomic
def _change_status(
    job_id: int, new_status: str, expected_status: str | None, *, forward_only: bool
) -> Job:
    # Only the two entry points above select a policy. Never take it from input.
    if new_status not in Status.values:
        raise ValidationError({"new_status": "Unknown job status."})
    if expected_status is not None and expected_status not in Status.values:
        raise ValidationError({"expected_status": "Supply a valid expected status."})

    # A competing writer waits here, then sees the committed state of this job.
    job = _lock_job(job_id)
    current = job.current_status
    if expected_status is not None and expected_status != current:
        raise StatusConflict(expected_status, current)
    if new_status == current:
        return job
    if forward_only and (current, new_status) not in FORWARD_STEPS:
        raise ValidationError(
            {"new_status": f"Cannot advance from {current} to {new_status}."}
        )

    # If the clock moves backward, keep history ordered. The higher event ID
    # breaks ties, and updated_at always matches the latest event's timestamp.
    changed_at = max(timezone.now(), job.updated_at)
    JobStatus.objects.create(job=job, status_type=new_status, timestamp=changed_at)
    job.current_status = new_status
    job.updated_at = changed_at
    job.save(update_fields=["current_status", "updated_at"])
    return job


@transaction.atomic
def delete_job(job_id: int) -> None:
    """Serialize deletion with status changes before Django cascades to history."""
    job = _lock_job(job_id)
    job.delete()
