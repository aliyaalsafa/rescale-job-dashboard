"""Wait for an actual HTTP response after Compose starts the backend."""

import json
import time
from http.client import HTTPException
from urllib.request import urlopen


def wait_for_backend():
    # Run inside the container so both stacks use the same private port.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            with urlopen("http://127.0.0.1:8000/health/", timeout=3) as response:
                if json.load(response) == {"status": "ok", "database": "ok"}:
                    return
        except (OSError, HTTPException):
            # The port may still be closed while Django initializes.
            pass
        time.sleep(0.5)
    raise SystemExit("Django failed its database-backed HTTP readiness check.")


if __name__ == "__main__":
    wait_for_backend()
