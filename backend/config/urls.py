"""Register the project's HTTP routes."""

from django.urls import path

from .health import health

urlpatterns = [
    path("health/", health, name="health"),
]
