# Container image for the Cracken API.
#
# Two stages keep the final image small: the "builder" stage installs the
# Python packages into a virtual environment, and the final stage copies only
# that environment and the app code, so no build tools or pip caches ship.

# ---- Stage 1: install dependencies ----
FROM python:3.15-slim AS builder

# Install packages into a self-contained venv we can copy to the next stage
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Copy only requirements first, so Docker can reuse this layer (and skip the
# slow pip install) whenever only the app code changes
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# ---- Stage 2: the image that runs ----
FROM python:3.15-slim

# Don't write .pyc files, and send logs straight to the console unbuffered
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH"

# libpq is the PostgreSQL client library that psycopg (our DB driver) calls
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 \
    && rm -rf /var/lib/apt/lists/*

# A non-root user to run the app, so a compromised process can't act as root
RUN groupadd --system app && useradd --system --gid app --no-create-home app

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
# Code and migrations are owned by root and read-only to the app user
COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app

USER app

EXPOSE 8000

# Uvicorn starts WEB_CONCURRENCY worker processes (default 2 here) and restarts
# any that crash.
ENV WEB_CONCURRENCY=2
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
