# Stage 1: Builder — install deps into venv
FROM python:3.15-slim AS builder

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY pyproject.toml README.md ./
COPY dexora/ ./dexora/
RUN pip install --no-cache-dir .

# Stage 2: Runtime — copy venv + app, non-root user
FROM python:3.15-slim AS runtime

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

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/v1/health')" || exit 1

CMD ["uvicorn", "dexora.server.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
