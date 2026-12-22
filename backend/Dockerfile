FROM python:3.13.18-slim-bookworm

# Source mounts live under /app. Keep installed packages outside those mounts.
ENV VIRTUAL_ENV=/opt/venv \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY requirements.txt ./
RUN python -m venv "$VIRTUAL_ENV" \
    && python -m pip install --no-cache-dir --only-binary=:all: -r requirements.txt \
    && python -m pip check

# Reuse the dependency layer when only the Python source changes.
COPY manage.py ./
COPY config/ config/
COPY jobs/ jobs/
USER nobody

# Local development only. Compose publishes this port on loopback.
CMD ["python", "manage.py", "runserver", "0.0.0.0:8000"]
