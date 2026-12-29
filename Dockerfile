# Stage 1: Builder — install deps into venv
FROM python:3.11-slim AS builder

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY pyproject.toml README.md LICENSE ./
COPY dexora/ ./dexora/
RUN pip install --no-cache-dir ".[server]"

# Stage 2: Runtime — copy venv + app, non-root user
FROM python:3.11-slim AS runtime

RUN groupadd -r dexora && useradd -r -g dexora -u 1000 dexora

COPY --from=builder /opt/venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY dexora/ ./dexora/
COPY migrations/ ./migrations/
COPY frontend/ ./frontend/
COPY assets/ ./assets/

RUN chown -R dexora:dexora /app
USER dexora

# HF Spaces routes to 7860; other hosts can override PORT.
ENV PORT=7860
EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://localhost:{os.environ.get(\"PORT\", \"7860\")}/api/v1/live')" || exit 1

# Apply pending migrations, then hand PID 1 to uvicorn so it receives SIGTERM.
CMD ["sh", "-c", "python migrations/migrate.py && exec uvicorn dexora.server.main:create_app --factory --host 0.0.0.0 --port ${PORT}"]
