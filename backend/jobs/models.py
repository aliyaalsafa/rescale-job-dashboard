"""The job list reads current_status. Reports about past events read JobStatus."""

from django.db import models
from django.utils import timezone


class Status(models.TextChoices):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class Job(models.Model):
    # Names can repeat. The generated 64-bit primary key identifies a job.
    name = models.CharField(max_length=255)
    current_status = models.CharField(
        max_length=16, choices=Status.choices, default=Status.PENDING
    )
    # Explicit timestamps let a job and its history share one instant and
    # allow the sample loader to supply events that happened in the past.
    created_at = models.DateTimeField(default=timezone.now)
    updated_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            models.Index(fields=["-created_at", "-id"], name="job_newest_idx"),
            models.Index(
                fields=["current_status", "-created_at", "-id"],
                name="job_status_newest_idx",
            ),
        ]
        # choices validates Django input. These checks also protect bulk inserts.
        constraints = [
            models.CheckConstraint(
                condition=models.Q(name__regex=r"\S"), name="job_name_nonblank"
            ),
            models.CheckConstraint(
                condition=models.Q(current_status__in=Status.values),
                name="job_current_status_valid",
            ),
        ]


class JobStatus(models.Model):
    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="history")
    status_type = models.CharField(max_length=16, choices=Status.choices)
    timestamp = models.DateTimeField(default=timezone.now)

    class Meta:
        # job.history.first() returns the last inserted event when times tie.
        ordering = ["-timestamp", "-id"]
        indexes = [
            models.Index(
                fields=["job", "-timestamp", "-id"], name="history_job_newest_idx"
            ),
            models.Index(fields=["timestamp"], name="history_timestamp_idx"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(status_type__in=Status.values),
                name="history_status_valid",
            ),
        ]
