"""FastAPI app factory. Gzip, timing middleware, /metrics, orjson responses."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from dexora import __version__
from dexora.server.checks import judge_ready
from dexora.server.core.auth import AuthContext, ensure_bootstrap_key, require_operator
from dexora.server.core.blob import BlobStore, R2Config
from dexora.server.core.config import settings
from dexora.server.core.db import OUTAGE_ERRORS, DatabasePool, is_outage
from dexora.server.core.errors import database_down, error_response
from dexora.server.core.logging import request_id_var, setup_logging
from dexora.server.core.ratelimit import RateLimiter
from dexora.server.core.redis import RedisClient
from dexora.server.core.selfmetrics import latency_summary, request_metrics
from dexora.server.core.tasks import TaskRunner

log = logging.getLogger(__name__)

MAX_METRIC_SAMPLES = 1000
RECONNECT_SECONDS = 10
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


async def _background(db: DatabasePool, redis: RedisClient, blob: BlobStore) -> None:
    """Connect whatever was down at boot, then run the workers."""
    from dexora.server.api.attributions import announce
    from dexora.server.api.traces import notify, ws_manager
    from dexora.server.checks import run_workers
    from dexora.server.demo import keep_recording
    from dexora.server.pipeline import dlq_purge_loop, subscribe_and_process
    from dexora.server.why_jobs import run_worker

    async def publish(channel: str, data: dict) -> None:
        await notify(redis, channel, data)

    async def with_redis() -> None:
        if not redis.enabled:
            return
        while not redis.available:
            await asyncio.sleep(RECONNECT_SECONDS)
            await redis.connect(retries=0)
        await ws_manager.start_subscriber(redis)
        async with asyncio.TaskGroup() as group:
            group.create_task(dlq_purge_loop(redis))
            group.create_task(subscribe_and_process(db, redis))

    if not db.available:
        while not db.available:
            await asyncio.sleep(RECONNECT_SECONDS)
            await db.connect(retries=0)
        await ensure_bootstrap_key(db, settings.dexora_admin_key)
    async with asyncio.TaskGroup() as group:
        group.create_task(run_workers(db, blob, publish))
        group.create_task(run_worker(db, blob, announce(redis)))
        group.create_task(keep_recording(db))
        group.create_task(with_redis())


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    db = DatabasePool(settings)
    redis = RedisClient(settings)
    task_runner = TaskRunner()
    blob = BlobStore(
        R2Config(
            account_id=settings.r2_account_id,
            access_key_id=settings.r2_access_key_id,
            secret_access_key=settings.r2_secret_access_key,
            bucket=settings.r2_bucket,
            region=settings.r2_region,
        )
    )
    db_ok = await db.connect(retries=3, backoff=1.0)
    redis_ok = await redis.connect(retries=0)  # optional; _background keeps trying
    if db_ok:
        await ensure_bootstrap_key(db, settings.dexora_admin_key)
    app.state.db = db
    app.state.redis = redis
    app.state.task_runner = task_runner
    app.state.blob = blob
    if blob.available:
        log.info("r2 blob store enabled bucket=%s", settings.r2_bucket)
    else:
        log.info("r2 blob store disabled (missing creds); payloads stay inline")
    log.info(
        "dexora started (db=%s redis=%s judge=%s)",
        "up" if db_ok else "DOWN",
        "up" if redis_ok else "DOWN" if redis.enabled else "off",
        "on" if judge_ready() else "off",
    )
    background = asyncio.create_task(_background(db, redis, blob))
    yield
    log.info("dexora shutting down")
    background.cancel()
    await asyncio.gather(background, return_exceptions=True)
    from dexora.server.api.traces import ws_manager

    await ws_manager.shutdown()
    await task_runner.shutdown()
    from dexora.server.engines.why import _llm as why_llm

    await why_llm.close()
    from dexora.server.engines.faithfulness import close_judge

    await close_judge()
    await blob.close()
    await redis.disconnect()
    await db.disconnect()
    log.info("dexora shutdown complete")


def create_app() -> FastAPI:
    json_logs = not settings.debug
    setup_logging(level=settings.log_level, json_logs=json_logs)

    app = FastAPI(
        title="Dexora",
        version=__version__,
        lifespan=lifespan,
    )

    app.add_middleware(GZipMiddleware, minimum_size=1000)
    _rate_limiter = RateLimiter(
        requests_per_minute=settings.rate_limit_per_minute,
        ingest_per_minute=settings.ingest_rate_limit_per_minute,
        trust_proxy=settings.trust_proxy_headers,
        ip_header=settings.client_ip_header,
        max_keys=settings.rate_limit_max_keys,
    )
    app.middleware("http")(_rate_limiter)
    cors_origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-API-Key", "X-Request-Id"],
    )

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next) -> Response:
        rid = request.headers.get("x-request-id", uuid.uuid4().hex[:12])
        request_id_var.set(rid)
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        response.headers.update(SECURITY_HEADERS)
        path = request.url.path
        if path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        elif path.startswith("/assets/") and response.status_code < 400:
            response.headers.setdefault("Cache-Control", "public, max-age=86400")
        else:
            # The scripts import each other without a version. A browser that kept one of them
            # after a deploy would mix old and new, and the page would not start.
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    max_body_bytes = 1_048_576
    warn_body_bytes = 102_400

    @app.middleware("http")
    async def payload_size_middleware(request: Request, call_next) -> Response:
        # Postgres text cannot hold NUL, so no path or query with one can match anything.
        if b"%00" in request.scope.get("raw_path", b"") + request.scope["query_string"]:
            return error_response(400, "INVALID_CHARACTER", "NUL is not allowed in a URL")
        cl = request.headers.get("content-length")
        cl_int = 0
        if cl is None and "transfer-encoding" in request.headers:
            # Without a length the size cap below could be bypassed.
            return error_response(411, "LENGTH_REQUIRED", "content-length is required")
        if cl:
            try:
                cl_int = int(cl)
            except (ValueError, TypeError):
                log.warning(
                    "rejected request: malformed content-length=%r path=%s", cl, request.url.path
                )
                return error_response(
                    400, "INVALID_CONTENT_LENGTH", "content-length must be integer"
                )
        if cl_int > max_body_bytes:
            log.warning(
                "rejected request: payload too large %d bytes path=%s", cl_int, request.url.path
            )
            return error_response(413, "PAYLOAD_TOO_LARGE", f"max {max_body_bytes} bytes")
        response = await call_next(request)
        if cl_int > warn_body_bytes:
            response.headers["X-Payload-Warning"] = f"payload {cl} bytes exceeds recommended 100KB"
        return response

    @app.middleware("http")
    async def timing_middleware(request: Request, call_next) -> Response:
        start = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - start) * 1000
        response.headers["X-Response-Time-Ms"] = f"{elapsed_ms:.1f}"
        # Key by route template (/traces/{trace_id}), never the raw path:
        # raw paths carry UUIDs and would grow this dict without bound.
        route = request.scope.get("route")
        path = getattr(route, "path", "") or "<static_or_unmatched>"
        samples = request_metrics[path]
        samples.append(elapsed_ms)
        if len(samples) > MAX_METRIC_SAMPLES:
            request_metrics[path] = samples[-MAX_METRIC_SAMPLES:]
        return response

    from dexora.server.api.account import router as account_router
    from dexora.server.api.admin import router as admin_router
    from dexora.server.api.attributions import router as attr_router
    from dexora.server.api.checks import router as checks_router
    from dexora.server.api.drift import router as drift_router
    from dexora.server.api.imports import router as imports_router
    from dexora.server.api.kaggle import router as kaggle_router
    from dexora.server.api.keys import router as keys_router
    from dexora.server.api.observability import router as observability_router
    from dexora.server.api.playground import router as playground_router
    from dexora.server.api.replay import router as replay_router
    from dexora.server.api.router import router as inference_router
    from dexora.server.api.tests import router as tests_router
    from dexora.server.api.traces import router as traces_router
    from dexora.server.api.workspace import router as workspace_router

    app.include_router(account_router, prefix="/api/v1", tags=["account"])
    app.include_router(workspace_router, prefix="/api/v1", tags=["workspace"])
    app.include_router(imports_router, prefix="/api/v1", tags=["import"])
    app.include_router(tests_router, prefix="/api/v1", tags=["tests"])
    app.include_router(playground_router, prefix="/api/v1", tags=["playground"])
    app.include_router(checks_router, prefix="/api/v1", tags=["checks"])
    app.include_router(keys_router, prefix="/api/v1", tags=["keys"])
    app.include_router(kaggle_router, prefix="/api/v1", tags=["kaggle"])
    app.include_router(traces_router, prefix="/api/v1", tags=["traces"])
    app.include_router(attr_router, prefix="/api/v1", tags=["attributions"])
    app.include_router(drift_router, prefix="/api/v1", tags=["drift"])
    app.include_router(inference_router, prefix="/api/v1", tags=["router"])
    app.include_router(admin_router, prefix="/api/v1", tags=["admin"])
    app.include_router(replay_router, prefix="/api/v1", tags=["replay"])
    app.include_router(observability_router, prefix="/api/v1", tags=["observability"])

    @app.get("/api/v1/live")
    async def live() -> dict:
        """The process answers. No query, so frequent probes let a serverless database sleep."""
        return {"status": "alive", "version": __version__}

    @app.get("/api/v1/health")
    async def health(request: Request) -> Response:
        db_ok = await request.app.state.db.health_check()
        redis = request.app.state.redis
        redis_ok = await redis.health_check()
        healthy = db_ok and (redis_ok or not redis.enabled)
        body = {
            "status": "healthy" if healthy else "degraded",
            "database": "up" if db_ok else "down",
            "redis": "up" if redis_ok else "down" if redis.enabled else "off",
            "active_tasks": request.app.state.task_runner.active_count,
        }
        return JSONResponse(content=body, status_code=200 if db_ok else 503)

    @app.get("/api/v1/metrics")
    async def metrics(_ctx: AuthContext = Depends(require_operator)) -> dict:
        return latency_summary()

    # Auth runs before the endpoint, so a dead database surfaces here first. Each type needs an
    # entry: Starlette's handler for plain Exception answers but then raises the error again.
    async def outage(request: Request, exc: Exception) -> JSONResponse:
        if is_outage(exc):
            log.warning("database unavailable: %s", exc)
            return database_down()
        raise exc

    for error_type in (*OUTAGE_ERRORS, asyncpg.InterfaceError):
        app.add_exception_handler(error_type, outage)

    @app.exception_handler(Exception)
    async def global_exc(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled: %s", exc)
        return error_response(500, "INTERNAL_ERROR", "internal server error")

    frontend_dir = Path(__file__).resolve().parent.parent.parent / "frontend"
    assets_dir = Path(__file__).resolve().parent.parent.parent / "assets"
    if frontend_dir.is_dir():
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")

    return app
