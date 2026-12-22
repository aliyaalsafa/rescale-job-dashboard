"""Treat accidentally missing tests as a failed run."""

from django.core.management.base import CommandError
from django.test.runner import DiscoverRunner


class RequiredTestsRunner(DiscoverRunner):
    def build_suite(self, *args, **kwargs):
        suite = super().build_suite(*args, **kwargs)
        if suite.countTestCases() == 0:
            raise CommandError("Django discovered no tests.")
        return suite
