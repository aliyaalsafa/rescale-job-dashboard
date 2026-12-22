"""Readiness check for the API and its PostgreSQL connection."""

from django.db import DatabaseError, connection
from rest_framework.decorators import api_view
from rest_framework.response import Response


@api_view(["GET"])
def health(request):
    # Use the same connection settings as the application. The database can
    # accept connections before Django has permission to run a query.
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
    except DatabaseError:
        # Connection errors can contain hostnames and credentials.
        return Response({"status": "error", "database": "unavailable"}, status=503)

    return Response({"status": "ok", "database": "ok"})
