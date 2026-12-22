"""Page through jobs using the exact (created_at, id) index position."""

from datetime import datetime

from django.core import signing
from django.db.models import BooleanField
from django.db.models.expressions import RawSQL
from django.utils.timezone import is_aware
from rest_framework.exceptions import ValidationError

from .models import Job
from .serializers import JobOutput

CURSOR_SALT = "jobs.list.v1"


def _encode(job, direction, status):
    # Store the values themselves so the boundary job can be deleted safely.
    position = [job.created_at.isoformat(), job.pk, direction, status]
    return signing.dumps(position, salt=CURSOR_SALT)


def _decode(token, status):
    try:
        timestamp, job_id, direction, saved_status = signing.loads(token, salt=CURSOR_SALT)
        created_at = datetime.fromisoformat(timestamp)
        if not is_aware(created_at) or type(job_id) is not int or job_id <= 0:
            raise ValueError
        if direction not in ("next", "previous") or saved_status != status:
            raise ValueError
    except (signing.BadSignature, ValueError, TypeError):
        raise ValidationError({"cursor": ["Invalid cursor for this filter."]}) from None
    return created_at, job_id, direction


def job_page(*, limit, status=None, cursor=None):
    jobs = Job.objects.all()
    if status is not None:
        jobs = jobs.filter(current_status=status)

    backwards = False
    if cursor:
        created_at, job_id, direction = _decode(cursor, status)
        backwards = direction == "previous"
        # PostgreSQL compares timestamps first, then IDs on a tie. Both values
        # are bound parameters. Only the direction selects a fixed SQL clause.
        boundary = (
            "(created_at, id) > (%s, %s)" if backwards else "(created_at, id) < (%s, %s)"
        )
        jobs = jobs.filter(
            RawSQL(boundary, (created_at, job_id), output_field=BooleanField())
        )

    # For Previous, seek toward newer rows, nearest first. Reverse only the
    # page we display so the client always receives newest jobs first.
    if backwards:
        jobs = jobs.order_by("created_at", "id")
    rows = list(jobs[: limit + 1])
    has_extra = len(rows) > limit
    page = rows[:limit]
    if backwards:
        page.reverse()

    # The extra row proves another page exists in the direction we queried.
    # The incoming cursor tells us which side we came from, with no COUNT(*).
    has_older = bool(cursor) if backwards else has_extra
    has_newer = has_extra if backwards else bool(cursor)
    return {
        "results": JobOutput(page, many=True).data,
        "returned_count": len(page),
        "has_more": bool(page) and has_older,
        "next_cursor": _encode(page[-1], "next", status) if page and has_older else None,
        "previous_cursor": _encode(page[0], "previous", status) if page and has_newer else None,
    }
