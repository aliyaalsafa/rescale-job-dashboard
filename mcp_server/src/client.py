"""One HTTP connection pool for all tools. Django owns the database."""

import logging

import httpx


def log_request(method, path):
    # A route is sufficient for review. Never log names, bodies or cursors.
    logging.getLogger("uvicorn.error").info("Django request %s %s", method, path)


def jobs_client(*, record=log_request, transport=None):
    # HTTPX runs this hook on the actual outgoing request, even if it fails.
    # Tests can pass their own recorder without storing a growing list here.
    async def record_request(request):
        record(request.method, request.url.path)

    return httpx.AsyncClient(
        base_url="http://backend:8000",
        timeout=httpx.Timeout(5, connect=2),
        follow_redirects=False,
        trust_env=False,
        event_hooks={"request": [record_request]},
        transport=transport,
    )


async def get(client, path, **params):
    """Use fixed routes and let HTTPX encode query values such as cursors."""
    try:
        response = await client.get(path, params=params)
    except httpx.TimeoutException:
        raise ValueError("The job API timed out.") from None
    except httpx.RequestError:
        raise ValueError("The job API is unavailable.") from None

    # The SDK turns exceptions into tool errors. Keep raw HTTP bodies and
    # internal URLs out of the text returned to the agent.
    if response.status_code == 404:
        raise ValueError("Job not found (HTTP 404).")
    if response.status_code == 400:
        raise ValueError("Invalid job query (HTTP 400). Check the filter and cursor.")
    if response.status_code != 200:
        raise ValueError(f"Job API request failed (HTTP {response.status_code}).")
    try:
        return response.json()
    except ValueError:
        raise ValueError("The job API returned invalid JSON.") from None
