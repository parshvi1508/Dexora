"""FastAPI app factory. Gzip, timing middleware, /metrics, orjson responses."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import defaultdict
from contextlib import asynccontextmanager
from typing import AsyncIterator

from pathlib import Path

from fastapi import Depends, FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, ORJSONResponse
from fastapi.staticfiles import StaticFiles

from dexora.server.core.auth import require_admin
from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool
from dexora.server.core.logging import request_id_var, setup_logging
from dexora.server.core.ratelimit import RateLimiter
from dexora.server.core.redis import RedisClient
from dexora.server.core.tasks import TaskRunner

log = logging.getLogger(__name__)

request_metrics: dict[str, list[float]] = defaultdict(list)
MAX_METRIC_SAMPLES = 1000


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    db = DatabasePool(settings)
    redis = RedisClient(settings)
    task_runner = TaskRunner()
    db_ok = await db.connect(retries=3, backoff=1.0)
    redis_ok = await redis.connect(retries=3, backoff=1.0)
    app.state.db = db
    app.state.redis = redis
    app.state.task_runner = task_runner
    pipeline_task = None
    purge_task = None
    if db_ok and redis_ok:
        from dexora.server.pipeline import subscribe_and_process, dlq_purge_loop
        pipeline_task = asyncio.create_task(subscribe_and_process(db, redis))
        purge_task = asyncio.create_task(dlq_purge_loop(redis))
        log.info("dexora started (all services up, pipeline active)")
    else:
        log.warning("dexora started DEGRADED (db=%s redis=%s)", "up" if db_ok else "DOWN", "up" if redis_ok else "DOWN")
    yield
    log.info("dexora shutting down")
    if pipeline_task and not pipeline_task.done():
        pipeline_task.cancel()
    if purge_task and not purge_task.done():
        purge_task.cancel()
    from dexora.server.api.traces import ws_manager
    await ws_manager.shutdown()
    await task_runner.shutdown()
    from dexora.server.engines.xai import _llm as xai_llm
    await xai_llm.close()
    await redis.disconnect()
    await db.disconnect()
    log.info("dexora shutdown complete")


def create_app() -> FastAPI:
    json_logs = not settings.debug
    setup_logging(level=settings.log_level, json_logs=json_logs)

    app = FastAPI(
        title="Dexora",
        version="0.1.0",
        lifespan=lifespan,
        default_response_class=ORJSONResponse,
    )

    app.add_middleware(GZipMiddleware, minimum_size=1000)
    _rate_limiter = RateLimiter(
        requests_per_minute=120,
        max_keys=settings.rate_limit_max_keys,
    )
    app.middleware("http")(_rate_limiter)
    cors_origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-API-Key", "X-Request-Id"],
    )

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next) -> Response:
        rid = request.headers.get("x-request-id", uuid.uuid4().hex[:12])
        request_id_var.set(rid)
        response = await call_next(request)
        response.headers["X-Request-Id"] = rid
        return response

    MAX_BODY_BYTES = 1_048_576
    WARN_BODY_BYTES = 102_400

    @app.middleware("http")
    async def payload_size_middleware(request: Request, call_next) -> Response:
        cl = request.headers.get("content-length")
        cl_int = 0
        if cl:
            try:
                cl_int = int(cl)
            except (ValueError, TypeError):
                log.warning("rejected request: malformed content-length=%r path=%s", cl, request.url.path)
                return JSONResponse(
                    status_code=400,
                    content={"error": {"code": "INVALID_CONTENT_LENGTH", "message": "content-length must be integer", "detail": {}}},
                )
        if cl_int > MAX_BODY_BYTES:
            log.warning("rejected request: payload too large %d bytes path=%s", cl_int, request.url.path)
            return JSONResponse(
                status_code=413,
                content={"error": {"code": "PAYLOAD_TOO_LARGE", "message": f"max {MAX_BODY_BYTES} bytes", "detail": {}}},
            )
        response = await call_next(request)
        if cl_int > WARN_BODY_BYTES:
            response.headers["X-Payload-Warning"] = f"payload {cl} bytes exceeds recommended 100KB"
        return response

    @app.middleware("http")
    async def timing_middleware(request: Request, call_next) -> Response:
        start = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - start) * 1000
        response.headers["X-Response-Time-Ms"] = f"{elapsed_ms:.1f}"
        path = request.url.path
        samples = request_metrics[path]
        samples.append(elapsed_ms)
        if len(samples) > MAX_METRIC_SAMPLES:
            request_metrics[path] = samples[-MAX_METRIC_SAMPLES:]
        return response

    from dexora.server.api.traces import router as traces_router
    from dexora.server.api.attributions import router as attr_router
    from dexora.server.api.drift import router as drift_router
    from dexora.server.api.router import router as inference_router
    from dexora.server.api.admin import router as admin_router
    from dexora.server.api.kaggle import router as kaggle_router

    app.include_router(kaggle_router, prefix="/api/v1", tags=["kaggle"])
    app.include_router(traces_router, prefix="/api/v1", tags=["traces"])
    app.include_router(attr_router, prefix="/api/v1", tags=["attributions"])
    app.include_router(drift_router, prefix="/api/v1", tags=["drift"])
    app.include_router(inference_router, prefix="/api/v1", tags=["router"])
    app.include_router(admin_router, prefix="/api/v1", tags=["admin"])

    @app.get("/api/v1/health")
    async def health(request: Request) -> Response:
        db_ok = await request.app.state.db.health_check()
        redis_ok = await request.app.state.redis.health_check()
        healthy = db_ok and redis_ok
        body = {
            "status": "healthy" if healthy else "degraded",
            "database": "up" if db_ok else "down",
            "redis": "up" if redis_ok else "down",
            "active_tasks": request.app.state.task_runner.active_count,
        }
        return JSONResponse(content=body, status_code=200 if healthy else 503)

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

    @app.exception_handler(Exception)
    async def global_exc(request: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled: %s", exc)
        return JSONResponse(
            status_code=500,
            content={"error": {"code": "INTERNAL_ERROR", "message": "internal server error", "detail": {}}},
        )

    frontend_dir = Path(__file__).resolve().parent.parent.parent / "frontend"
    assets_dir = Path(__file__).resolve().parent.parent.parent / "assets"
    if frontend_dir.is_dir():
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")
        app.mount("/", StaticFiles(directory=str(frontend_dir), html=True), name="frontend")

    return app
