"""Give the dashboard and MCP one predictable JSON error format."""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import JsonResponse
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler

from jobs.models import Job
from jobs.services import StatusConflict


def error_body(code, message, details=None):
    return {"code": code, "message": message, "details": details or {}}


def api_exception_handler(exc, context):
    """Translate service exceptions once, after the write transaction has ended."""
    if isinstance(exc, StatusConflict):
        return Response(
            error_body(
                "status_conflict",
                "The job status changed. Refresh the job before deciding what to do.",
                {
                    "expected_status": exc.expected_status,
                    "current_status": exc.current_status,
                },
            ),
            status=409,
        )
    if isinstance(exc, Job.DoesNotExist):
        exc = NotFound("Job not found.")
    if isinstance(exc, DjangoValidationError):
        # Django can attach errors to fields or to the entire request.
        fields = getattr(exc, "message_dict", None)
        exc = ValidationError(fields or {"non_field_errors": exc.messages})

    # Preserve DRF's HTTP status and headers, including Allow on a 405.
    response = exception_handler(exc, context)
    if response is None:
        # Let Django log unexpected failures and use the safe 500 handler below.
        return None
    if isinstance(exc, ValidationError):
        fields = response.data
        if not isinstance(fields, dict):
            fields = {"non_field_errors": fields}
        response.data = error_body("validation_error", "Invalid request.", fields)
    else:
        # DRF has already normalized Django's Http404 and PermissionDenied.
        detail = response.data["detail"]
        response.data = error_body(detail.code, str(detail))
    return response


def bad_request(request, exception):
    return JsonResponse(error_body("bad_request", "Invalid request."), status=400)


def forbidden(request, exception):
    return JsonResponse(error_body("permission_denied", "Access denied."), status=403)


def not_found(request, exception):
    return JsonResponse(error_body("not_found", "Route not found."), status=404)


def server_error(request):
    return JsonResponse(error_body("server_error", "Internal server error."), status=500)
