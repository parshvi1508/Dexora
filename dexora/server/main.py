"""FastAPI app factory. Gzip, timing middleware, /metrics, orjson responses."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from dexora import __version__
from dexora.server.checks import judge_ready
from dexora.server.core.auth import ensure_bootstrap_key, require_admin
from dexora.server.core.blob import BlobStore, R2Config
from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool, DatabaseUnavailable
from dexora.server.core.errors import error_response
from dexora.server.core.logging import request_id_var, setup_logging
from dexora.server.core.ratelimit import RateLimiter
from dexora.server.core.redis import RedisClient
from dexora.server.core.tasks import TaskRunner

log = logging.getLogger(__name__)

request_metrics: dict[str, list[float]] = defaultdict(list)
MAX_METRIC_SAMPLES = 1000
RECONNECT_SECONDS = 10


async def _background(db: DatabasePool, redis: RedisClient, blob: BlobStore) -> None:
    """Connect whatever was down at boot, then run the workers."""
    from dexora.server.api.traces import notify, ws_manager
    from dexora.server.checks import run_workers
    from dexora.server.pipeline import dlq_purge_loop, subscribe_and_process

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
            if settings.auto_attribution_enabled:
                group.create_task(subscribe_and_process(db, redis))

    if not db.available:
        while not db.available:
            await asyncio.sleep(RECONNECT_SECONDS)
            await db.connect(retries=0)
        await ensure_bootstrap_key(db, settings.dexora_admin_key)
    async with asyncio.TaskGroup() as group:
        group.create_task(run_workers(db, blob, publish))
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
    from dexora.server.engines.xai import _llm as xai_llm

    await xai_llm.close()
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
        max_keys=settings.rate_limit_max_keys,
    )
    app.middleware("http")(_rate_limiter)
    cors_origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-API-Key", "X-Request-Id"],
    )

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next) -> Response:
        rid = request.headers.get("x-request-id", uuid.uuid4().hex[:12])
        request_id_var.set(rid)
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        return response

    max_body_bytes = 1_048_576
    warn_body_bytes = 102_400

    @app.middleware("http")
    async def payload_size_middleware(request: Request, call_next) -> Response:
        cl = request.headers.get("content-length")
        cl_int = 0
        if cl is None and "transfer-encoding" in request.headers:
            # Without a length the size cap below could be bypassed.
            return JSONResponse(
                status_code=411,
                content={
                    "error": {
                        "code": "LENGTH_REQUIRED",
                        "message": "content-length is required",
                        "detail": {},
                    }
                },
            )
        if cl:
            try:
                cl_int = int(cl)
            except (ValueError, TypeError):
                log.warning(
                    "rejected request: malformed content-length=%r path=%s", cl, request.url.path
                )
                return JSONResponse(
                    status_code=400,
                    content={
                        "error": {
                            "code": "INVALID_CONTENT_LENGTH",
                            "message": "content-length must be integer",
                            "detail": {},
                        }
                    },
                )
        if cl_int > max_body_bytes:
            log.warning(
                "rejected request: payload too large %d bytes path=%s", cl_int, request.url.path
            )
            return JSONResponse(
                status_code=413,
                content={
                    "error": {
                        "code": "PAYLOAD_TOO_LARGE",
                        "message": f"max {max_body_bytes} bytes",
                        "detail": {},
                    }
                },
            )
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

    from dexora.server.api.admin import router as admin_router
    from dexora.server.api.attributions import router as attr_router
    from dexora.server.api.checks import router as checks_router
    from dexora.server.api.drift import router as drift_router
    from dexora.server.api.kaggle import router as kaggle_router
    from dexora.server.api.router import router as inference_router
    from dexora.server.api.traces import router as traces_router

    app.include_router(checks_router, prefix="/api/v1", tags=["checks"])
    app.include_router(kaggle_router, prefix="/api/v1", tags=["kaggle"])
    app.include_router(traces_router, prefix="/api/v1", tags=["traces"])
    app.include_router(attr_router, prefix="/api/v1", tags=["attributions"])
    app.include_router(drift_router, prefix="/api/v1", tags=["drift"])
    app.include_router(inference_router, prefix="/api/v1", tags=["router"])
    app.include_router(admin_router, prefix="/api/v1", tags=["admin"])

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
    async def metrics(_scope: str = Depends(require_admin)) -> dict:
        result = {}
        for path, samples in request_metrics.items():
            if not samples:
                continue
            s = sorted(samples)
            result[path] = {
                "count": len(s),
                "p50_ms": round(s[len(s) // 2], 1),
                "p99_ms": round(s[int(len(s) * 0.99)], 1),
                "avg_ms": round(sum(s) / len(s), 1),
            }
        return result

    # Auth runs before the endpoint, so a dead database surfaces here first.
    @app.exception_handler(DatabaseUnavailable)
    async def database_down(request: Request, exc: DatabaseUnavailable) -> JSONResponse:
        return error_response(503, "SERVICE_DEGRADED", "database unavailable, try again later")

    @app.exception_handler(Exception)
    async def global_exc(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled: %s", exc)
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "internal server error",
                    "detail": {},
                }
            },
        )

    frontend_dir = Path(__file__).resolve().parent.parent.parent / "frontend"
    assets_dir = Path(__file__).resolve().parent.parent.parent / "assets"
    if frontend_dir.is_dir():
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")

    return app
