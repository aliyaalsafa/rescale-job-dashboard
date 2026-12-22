"""Exercise the Phase 1 endpoint through Django's HTTP test client."""

from unittest.mock import patch

from django.db import OperationalError, connection
from django.test import TestCase


class HealthTests(TestCase):
    def test_health_queries_postgresql(self):
        self.assertEqual(connection.vendor, "postgresql")
        with self.assertNumQueries(1):
            response = self.client.get("/health/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "database": "ok"})

    def test_connection_error_is_reported_without_details(self):
        # Simulate a dropped connection without stopping the suite's database.
        failure = OperationalError("private connection details")
        with patch("config.health.connection.cursor", side_effect=failure):
            response = self.client.get("/health/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json(),
            {"code": "database_unavailable", "message": "Database unavailable.", "details": {}},
        )

    def test_post_is_not_allowed(self):
        self.assertEqual(self.client.post("/health/").status_code, 405)
