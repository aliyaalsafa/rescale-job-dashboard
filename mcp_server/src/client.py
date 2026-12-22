"""One HTTP connection pool for all tools. Django owns the database."""

import logging
from typing import Literal, get_args

import httpx


# Use the same four API values for tool inputs and validated results.
Status = Literal["PENDING", "RUNNING", "COMPLETED", "FAILED"]
STATUSES = get_args(Status)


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


async def post_advance(client, *, job_id, expected_status, new_status):
    """Send one conditional write. Only Django decides which steps are legal."""
    # A lost response can mean the transaction already committed. The agent
    # can check the job separately, but this client must never resend the POST.
    uncertain = (
        f"Write outcome unknown for job {job_id}. Check get_job once if possible. "
        "Report the uncertainty and do not retry."
    )
    try:
        response = await client.post(
            f"/api/jobs/{job_id}/advance/",
            json={"expected_status": expected_status, "new_status": new_status},
        )
    except httpx.TimeoutException:
        raise ValueError(f"Request timed out. {uncertain}") from None
    except httpx.RequestError:
        raise ValueError(uncertain) from None

    if response.status_code == 400:
        raise ValueError(
            f"HTTP 400. Cannot advance job {job_id} from {expected_status} to {new_status}."
        )
    if response.status_code == 404:
        raise ValueError(f"Job {job_id} not found (HTTP 404).")

    # Never quote an unexpected response body to the agent. Even a success
    # response must identify the requested job and confirm its target status.
    try:
        body = response.json()
    except ValueError:
        body = None
    if response.status_code == 409:
        details = body.get("details") if isinstance(body, dict) else None
        current = details.get("current_status") if isinstance(details, dict) else None
        observed = f" Django found {current}." if current in STATUSES else ""
        raise ValueError(
            f"HTTP 409 Conflict. Job {job_id} was no longer {expected_status}.{observed} "
            "Stop. Do not retry with a new expected_status."
        )
    if (
        response.status_code != 200
        or not isinstance(body, dict)
        or type(body.get("id")) is not int
        or body["id"] != job_id
        or body.get("current_status") != new_status
    ):
        raise ValueError(uncertain)
    return body["current_status"]
