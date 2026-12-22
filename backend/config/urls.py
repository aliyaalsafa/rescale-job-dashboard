"""Register the project's HTTP routes."""

from django.urls import include, path

from . import errors
from .health import health

urlpatterns = [
    path("health/", health, name="health"),
    path("api/jobs/", include("jobs.urls")),
]

# These errors can happen outside a DRF view, e.g. an unknown URL.
handler400 = errors.bad_request
handler403 = errors.forbidden
handler404 = errors.not_found
handler500 = errors.server_error
