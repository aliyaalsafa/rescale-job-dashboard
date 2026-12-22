FROM python:3.13.18-slim-bookworm AS dependencies

# Keep packages outside the read-only source mount used during development.
ENV VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY mcp_server/requirements.txt ./
RUN python -m venv "$VIRTUAL_ENV" \
    && python -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt \
    && python -m pip check

# Only the disposable client needs PostgreSQL to check history after a call.
FROM dependencies AS tests
RUN python -m pip install --no-cache-dir --only-binary=:all: "psycopg[binary]==3.3.10" \
    && python -m pip check
COPY mcp_server/src/ src/
COPY mcp_server/tests/ unit/
COPY tests/integration/ integration/
USER nobody
CMD ["python", "-m", "unittest", "-v", "unit.test_tools", "integration.test_reads", "integration.test_advance"]

FROM dependencies AS server
COPY mcp_server/src/ src/
USER nobody
CMD ["uvicorn", "src.server:app", "--host", "0.0.0.0", "--port", "8001"]
