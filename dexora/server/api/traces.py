"""Trace ingestion + query. Batch inserts, cursor pagination, orjson."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
import unicodedata
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx
import orjson
from fastapi import (
    APIRouter,
    Depends,
    Header,
    Query,
    Request,
    Response,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.responses import JSONResponse

from dexora.sdk.scrubber import PIIScrubber
from dexora.server.accounts import INGEST_FULL, ingest_fits, judge_key
from dexora.server.api.checks import decode_cursor, encode_cursor
from dexora.server.checks import (
    DROP_STALE_SQL,
    ENQUEUE_SQL,
    PayloadUnavailable,
    delete_trace,
    judge_ready,
    wake_workers,
)
from dexora.server.core.auth import (
    DEFAULT_TENANT,
    SESSION_COOKIE,
    AuthContext,
    authenticate,
    is_signup,
    require_admin,
    require_ingest,
    same_site,
)
from dexora.server.core.blob import BlobStore, should_offload
from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool
from dexora.server.core.errors import error_response, soft_endpoint
from dexora.server.core.jsonsafe import loads
from dexora.server.core.redis import RedisClient, attribution_key
from dexora.server.core.selfmetrics import record_ingest
from dexora.server.engines.drift import check_drift
from dexora.server.models.trace import (
    SpanCreate,
    SpanResponse,
    SpanType,
    TraceDetail,
    TraceIngest,
    TraceListResponse,
    TraceResponse,
    TraceStatus,
)
from dexora.server.pipeline import dispatch_trace

_scrubber = PIIScrubber()
SCRUB_INLINE_BYTES = 20_000
DRIFT_EVERY_SECONDS = 60

log = logging.getLogger(__name__)
router = APIRouter()


def _deps(r: Request) -> tuple[DatabasePool, RedisClient]:
    return r.app.state.db, r.app.state.redis


def _blob(r: Request) -> BlobStore:
    return r.app.state.blob


def _scrub(payload: TraceIngest) -> None:
    for s in payload.spans:
        if s.input_data:
            s.input_data = _scrubber.scrub_dict(s.input_data)
        if s.output_data:
            s.output_data = _scrubber.scrub_dict(s.output_data)
        if s.metadata:
            s.metadata = _scrubber.scrub_dict(s.metadata)
    if payload.metadata:
        payload.metadata = _scrubber.scrub_dict(payload.metadata)


async def _maybe_offload_span(
    blob: BlobStore, span
) -> tuple[dict | None, dict | None, str | None, bool, int]:
    """Decide and perform payload offload for one span.
    Returns (input_data_for_pg, output_data_for_pg, payload_url, inline, bytes).
    """
    offload, size = should_offload(span.input_data, span.output_data)
    if not offload or not blob.available:
        return span.input_data, span.output_data, None, True, size
    key = BlobStore.key_for_span(str(span.id), span.started_at)
    try:
        await blob.put_payload(key, {"input": span.input_data, "output": span.output_data})
    except Exception as exc:
        log.warning(
            "blob offload failed span=%s size=%d err=%s; keeping inline", span.id, size, exc
        )
        return span.input_data, span.output_data, None, True, size
    return None, None, key, False, size


async def _hydrate_span_payload(
    blob: BlobStore,
    redis: RedisClient,
    span_id,
    payload_url: str | None,
    payload_inline: bool,
    raw_input,
    raw_output,
) -> tuple[dict | None, dict | None]:
    """Return (input, output) honoring tiered storage with Redis cache."""
    if payload_inline or not payload_url:
        return loads(raw_input), loads(raw_output)
    cache_key = f"blob:{span_id}"
    try:
        cached = await redis.get(cache_key)
    except Exception:
        cached = None
    if cached:
        return cached.get("input"), cached.get("output")
    try:
        data = await blob.get_payload(payload_url)
    except Exception as exc:
        log.error("blob fetch failed span=%s key=%s err=%s", span_id, payload_url, exc)
        return None, None
    try:
        await redis.set(cache_key, data, settings.blob_cache_ttl_seconds)
    except Exception:
        pass
    return data.get("input"), data.get("output")


async def load_spans(
    db: DatabasePool, redis: RedisClient, blob: BlobStore, trace_id: UUID
) -> list[SpanResponse]:
    """Spans with their payloads. The caller has checked that the tenant owns the trace."""
    rows = await db.fetch(
        """SELECT id,trace_id,parent_span_id,name,span_type,started_at,ended_at,
           input_data,output_data,tokens_used,model,metadata,
           payload_url,payload_inline
           FROM spans WHERE trace_id=$1 ORDER BY started_at""",
        trace_id,
    )

    hydrated = await asyncio.gather(
        *(
            _hydrate_span_payload(
                blob,
                redis,
                s["id"],
                s["payload_url"],
                s["payload_inline"],
                s["input_data"],
                s["output_data"],
            )
            for s in rows
        )
    )
    return [
        SpanResponse(
            id=s["id"],
            trace_id=s["trace_id"],
            parent_span_id=s["parent_span_id"],
            name=s["name"],
            span_type=s["span_type"],
            started_at=s["started_at"],
            ended_at=s["ended_at"],
            input_data=in_d,
            output_data=out_d,
            tokens_used=s["tokens_used"],
            model=s["model"],
            metadata=loads(s["metadata"]) or {},
        )
        for s, (in_d, out_d) in zip(rows, hydrated)
    ]


class TraceConflict(Exception):
    """The trace or one of its spans belongs to another key or trace."""


def order_spans(spans: list[SpanCreate], known_parents: set[UUID]) -> list[SpanCreate]:
    """Put parents before children. Unknown or cyclic parents are dropped, never the span."""
    by_id = {s.id: s for s in spans}
    ordered: list[SpanCreate] = []
    state: dict[UUID, int] = {}  # 1 = on the current path, 2 = placed
    for start in by_id.values():
        path = []
        span = start
        while span.id not in state:
            state[span.id] = 1
            path.append(span)
            parent = span.parent_span_id
            if parent is None or parent in known_parents and parent not in by_id:
                break
            if parent not in by_id or state.get(parent) == 1:
                span.metadata = {**span.metadata, "missing_parent_id": str(parent)}
                span.parent_span_id = None
                break
            span = by_id[parent]
        for item in reversed(path):
            state[item.id] = 2
            ordered.append(item)
    return ordered


def judge_input_hash(payload: TraceIngest) -> str | None:
    """Hash of what a check reads from this request, or None when it holds nothing of it."""
    spans = sorted(
        (
            [str(s.id), s.span_type, s.input_data, s.output_data]
            for s in payload.spans
            if s.span_type in (SpanType.RETRIEVAL, SpanType.LLM_CALL)
        ),
        key=lambda s: str(s[0]),
    )
    given = [payload.metadata.get("question"), payload.metadata.get("answer")]
    if not spans and not any(given):
        return None
    return hashlib.sha256(orjson.dumps([given, spans], option=orjson.OPT_SORT_KEYS)).hexdigest()


async def _store_trace(
    db: DatabasePool,
    blob: BlobStore,
    payload: TraceIngest,
    ctx: AuthContext,
    *,
    is_demo: bool = False,
    check: bool = True,
) -> None:
    """Store trace, spans and check job together, or nothing at all."""
    # Nobody may change a demo run: its prompt is repeated with the server's model key.
    owner = None if is_demo else ctx.key_id
    check = check and judge_ready() and await judge_key(db, ctx.tenant_id) is not None
    span_ids = [s.id for s in payload.spans]
    input_hash = judge_input_hash(payload)
    # Reject foreign traces before any payload is uploaded to blob storage.
    if await db.fetchval(
        "SELECT 1 FROM traces WHERE id=$1 AND owner_key_id IS DISTINCT FROM $2",
        payload.id,
        owner,
    ):
        raise TraceConflict("trace id belongs to another API key")
    if span_ids and await db.fetchval(
        "SELECT 1 FROM spans WHERE id=ANY($1::uuid[]) AND trace_id<>$2 LIMIT 1",
        span_ids,
        payload.id,
    ):
        raise TraceConflict("span id belongs to another trace")

    offloaded = await asyncio.gather(*(_maybe_offload_span(blob, s) for s in payload.spans))
    stored = {s.id: o for s, o in zip(payload.spans, offloaded)}

    async with db.pool.acquire() as conn, conn.transaction():
        saved = await conn.fetchval(
            """INSERT INTO traces (id, agent_name, status, started_at, ended_at,
               metadata, total_tokens, total_cost_usd, model_used, owner_key_id, tenant_id,
               is_demo)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)
               ON CONFLICT (id) DO UPDATE SET
                 status=EXCLUDED.status, ended_at=EXCLUDED.ended_at,
                 metadata=EXCLUDED.metadata, total_tokens=EXCLUDED.total_tokens,
                 total_cost_usd=EXCLUDED.total_cost_usd, model_used=EXCLUDED.model_used
               WHERE traces.owner_key_id = EXCLUDED.owner_key_id AND NOT traces.is_demo
               RETURNING id""",
            payload.id,
            payload.agent_name,
            payload.status,
            payload.started_at,
            payload.ended_at,
            orjson.dumps(payload.metadata).decode(),
            payload.total_tokens,
            payload.total_cost_usd,
            payload.model_used,
            owner,
            ctx.tenant_id,
            is_demo,
        )
        if saved is None:
            raise TraceConflict("trace id belongs to another API key")

        parents = {s.parent_span_id for s in payload.spans if s.parent_span_id} - set(span_ids)
        known = (
            {
                r["id"]
                for r in await conn.fetch(
                    "SELECT id FROM spans WHERE id=ANY($1::uuid[]) AND trace_id=$2",
                    list(parents),
                    payload.id,
                )
            }
            if parents
            else set()
        )
        args = []
        for s in order_spans(payload.spans, known):
            in_data, out_data, url, inline, size = stored[s.id]
            args.append(
                (
                    s.id,
                    payload.id,
                    s.parent_span_id,
                    s.name,
                    s.span_type,
                    s.started_at,
                    s.ended_at,
                    orjson.dumps(in_data).decode() if in_data else None,
                    orjson.dumps(out_data).decode() if out_data else None,
                    s.tokens_used,
                    s.model,
                    orjson.dumps(s.metadata).decode(),
                    url,
                    inline,
                    size or None,
                    ctx.tenant_id,
                )
            )
        if args:
            await conn.executemany(
                """INSERT INTO spans (id,trace_id,parent_span_id,name,span_type,
                   started_at,ended_at,input_data,output_data,tokens_used,model,metadata,
                   payload_url,payload_inline,payload_bytes,tenant_id)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16)
                   ON CONFLICT (id) DO UPDATE SET
                     ended_at=EXCLUDED.ended_at, input_data=EXCLUDED.input_data,
                     output_data=EXCLUDED.output_data, tokens_used=EXCLUDED.tokens_used,
                     model=EXCLUDED.model, metadata=EXCLUDED.metadata,
                     payload_url=EXCLUDED.payload_url,
                     payload_inline=EXCLUDED.payload_inline,
                     payload_bytes=EXCLUDED.payload_bytes
                   WHERE spans.trace_id=EXCLUDED.trace_id""",
                args,
            )
        if payload.status == TraceStatus.COMPLETED and check:
            await conn.execute(ENQUEUE_SQL, payload.id, input_hash)
        else:
            await conn.execute(DROP_STALE_SQL, payload.id, input_hash)
    wake_workers()  # after the commit, or they would not see the job


@router.post("/traces/ingest", status_code=201, response_model=None)
@soft_endpoint
async def ingest_trace(
    payload: TraceIngest, request: Request, ctx: AuthContext = Depends(require_ingest)
) -> dict | JSONResponse:
    db, _ = _deps(request)
    size = int(request.headers.get("content-length") or 0)
    if ctx.is_guest:
        return error_response(403, "GUEST", "Sign in with GitHub to record your own agent.")
    if not await ingest_fits(db, ctx.tenant_id, size):
        return error_response(429, "WORKSPACE_FULL", INGEST_FULL)

    payload.agent_name = unicodedata.normalize("NFC", payload.agent_name)
    if size > SCRUB_INLINE_BYTES:
        await asyncio.to_thread(_scrub, payload)  # large texts would hold up every other request
    else:
        _scrub(payload)

    try:
        await record_trace(request, payload, ctx)
    except TraceConflict as exc:
        return error_response(409, "TRACE_CONFLICT", str(exc))
    return {"trace_id": str(payload.id), "spans_ingested": len(payload.spans)}


async def record_trace(
    request: Request,
    payload: TraceIngest,
    ctx: AuthContext,
    *,
    is_demo: bool = False,
    check: bool = True,
) -> None:
    """Store a scrubbed trace and start what follows from it. Raises TraceConflict."""
    db, redis = _deps(request)
    await _store_trace(db, _blob(request), payload, ctx, is_demo=is_demo, check=check)

    event = {
        "trace_id": str(payload.id),
        "tenant_id": ctx.tenant_id,
        "agent_name": payload.agent_name,
        "status": payload.status,
        "span_count": len(payload.spans),
    }
    await notify(redis, "trace:new", event)
    if settings.auto_attribution_enabled and not is_signup(ctx.tenant_id):
        await dispatch_trace(db, redis, _blob(request), request.app.state.task_runner, event)
    record_ingest(len(payload.spans))
    if payload.status != TraceStatus.RUNNING:
        _watch_drift(request, payload.agent_name, ctx.tenant_id)

    log.info(
        "trace ingested: id=%s agent=%s spans=%d",
        payload.id,
        payload.agent_name,
        len(payload.spans),
    )


_drift_next: dict[tuple[str, str], float] = {}


def _watch_drift(request: Request, agent: str, tenant_id: str) -> None:
    """Compare the agent with its baseline in the background, at most once a minute.

    A run inside that minute books a check for its end, so the last runs of an agent count too.
    """
    now, key = time.monotonic(), (tenant_id, agent)
    due = _drift_next.get(key, now)
    if due > now + DRIFT_EVERY_SECONDS:
        return  # the check at the end of this minute is booked
    if len(_drift_next) > 10_000:
        _drift_next.clear()
    wait = max(due - now, 0.0)
    _drift_next[key] = now + wait + DRIFT_EVERY_SECONDS
    db, redis = _deps(request)
    runner = request.app.state.task_runner

    async def send(channel: str, data: dict) -> None:
        await notify(redis, channel, data)

    def start() -> None:
        runner.submit(
            f"drift:{agent}",
            check_drift(db, agent, settings.drift_kl_threshold, tenant_id, notify=send),
        )

    if wait:
        asyncio.get_running_loop().call_later(wait, start)
    else:
        start()


def _trace_fields(row: Any) -> dict[str, Any]:
    return {
        **dict(row),
        "metadata": loads(row["metadata"]) or {},
        "total_cost_usd": float(row["total_cost_usd"]),
    }


@router.get("/traces", response_model=None)
@soft_endpoint
async def list_traces(
    request: Request,
    cursor: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    agent_name: str | None = None,
    status: TraceStatus | None = None,
    ctx: AuthContext = Depends(require_admin),
) -> TraceListResponse | JSONResponse:
    db, _ = _deps(request)

    conds = ["tenant_id=$1"]
    params: list[object] = [ctx.tenant_id]
    for column, value in (("agent_name", agent_name), ("status", status)):
        if value:
            params.append(value)
            conds.append(f"{column}=${len(params)}")
    where = f"WHERE {' AND '.join(conds)}"
    total = await db.fetchval(f"SELECT COUNT(*) FROM traces {where}", *params)

    if cursor:
        pos = decode_cursor(cursor)
        if pos is None:
            return error_response(400, "INVALID_CURSOR", "cursor is not valid")
        params.extend(pos)
        conds.append(f"(started_at, id) < (${len(params) - 1}, ${len(params)})")
        where = f"WHERE {' AND '.join(conds)}"

    rows = await db.fetch(
        f"""SELECT id,agent_name,status,started_at,ended_at,
            metadata,total_tokens,total_cost_usd,model_used,created_at
            FROM traces {where}
            ORDER BY started_at DESC, id DESC
            LIMIT ${len(params) + 1}""",
        *params,
        limit + 1,
    )
    more = len(rows) > limit
    rows = rows[:limit]

    traces = [TraceResponse(**_trace_fields(r)) for r in rows]

    next_cursor = encode_cursor(rows[-1]["started_at"], rows[-1]["id"]) if more else None
    return TraceListResponse(traces=traces, total=total, next_cursor=next_cursor)


@router.delete("/traces/{trace_id}", status_code=204, response_model=None)
@soft_endpoint
async def remove_trace(
    trace_id: UUID, request: Request, ctx: AuthContext = Depends(require_admin)
) -> Response:
    db, redis = _deps(request)
    span_ids = [
        r["id"]
        for r in await db.fetch(
            "SELECT id FROM spans WHERE trace_id=$1 AND tenant_id=$2", trace_id, ctx.tenant_id
        )
    ]
    try:
        deleted = await delete_trace(db, _blob(request), trace_id, ctx.tenant_id)
    except (PayloadUnavailable, httpx.HTTPError) as exc:
        log.warning("delete trace=%s failed: %s", trace_id, exc)
        return error_response(
            502,
            "DELETE_FAILED",
            "stored payloads could not be deleted; nothing was removed from the database",
        )
    if not deleted:
        return error_response(404, "TRACE_NOT_FOUND", "trace not found")
    for sid in span_ids:
        await redis.delete(f"blob:{sid}")
        await redis.delete(attribution_key(ctx.tenant_id, sid))
    return Response(status_code=204)


async def load_trace(request: Request, trace_id: UUID, ctx: AuthContext) -> TraceDetail | None:
    """A trace with its spans, or None when the caller's tenant has no such trace."""
    db, redis = _deps(request)
    row = await db.fetchrow(
        """SELECT id,agent_name,status,started_at,ended_at,
           metadata,total_tokens,total_cost_usd,model_used,created_at
           FROM traces WHERE id=$1 AND tenant_id=$2""",
        trace_id,
        ctx.tenant_id,
    )
    if not row:
        return None
    return TraceDetail(
        **_trace_fields(row), spans=await load_spans(db, redis, _blob(request), trace_id)
    )


@router.get("/traces/{trace_id}", response_model=None)
@soft_endpoint
async def get_trace(
    trace_id: UUID,
    request: Request,
    if_none_match: str | None = Header(None),
    ctx: AuthContext = Depends(require_admin),
) -> Response:
    result = await load_trace(request, trace_id, ctx)
    if result is None:
        return error_response(404, "TRACE_NOT_FOUND", "trace not found")

    body = orjson.dumps(result.model_dump(mode="json"))
    etag = '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
    if if_none_match and if_none_match == etag:
        log.debug("get_trace: 304 etag match trace=%s", trace_id)
        return Response(status_code=304, headers={"ETag": etag})
    return Response(content=body, media_type="application/json", headers={"ETag": etag})


@router.get("/traces/{trace_id}/spans", response_model=None)
@soft_endpoint
async def list_spans(
    trace_id: UUID, request: Request, ctx: AuthContext = Depends(require_admin)
) -> list[SpanResponse] | JSONResponse:
    db, redis = _deps(request)
    if not await db.fetchval(
        "SELECT 1 FROM traces WHERE id=$1 AND tenant_id=$2", trace_id, ctx.tenant_id
    ):
        return error_response(404, "TRACE_NOT_FOUND", "trace not found")

    return await load_spans(db, redis, _blob(request), trace_id)


class ConnectionManager:
    __slots__ = ("_conns", "_subscriber_task", "_ip_counts", "_ips", "_tenants")

    def __init__(self) -> None:
        self._conns: list[WebSocket] = []
        self._subscriber_task: asyncio.Task | None = None
        self._ip_counts: dict[str, int] = {}
        self._ips: dict[WebSocket, str] = {}
        self._tenants: dict[WebSocket, str] = {}

    @property
    def total(self) -> int:
        return len(self._conns)

    def ip_count(self, ip: str) -> int:
        return self._ip_counts.get(ip, 0)

    async def connect(
        self, ws: WebSocket, client_ip: str, tenant_id: str = DEFAULT_TENANT
    ) -> None:
        await ws.accept()
        self._tenants[ws] = tenant_id
        self._conns.append(ws)
        self._ips[ws] = client_ip
        self._ip_counts[client_ip] = self._ip_counts.get(client_ip, 0) + 1
        log.info("ws client connected, ip=%s total=%d", client_ip, len(self._conns))

    def disconnect(self, ws: WebSocket, client_ip: str) -> None:
        if ws in self._conns:
            self._conns.remove(ws)
            self._ips.pop(ws, None)
            self._tenants.pop(ws, None)
            cnt = self._ip_counts.get(client_ip, 1) - 1
            if cnt <= 0:
                self._ip_counts.pop(client_ip, None)
            else:
                self._ip_counts[client_ip] = cnt
            log.info("ws client disconnected, ip=%s total=%d", client_ip, len(self._conns))

    async def broadcast(self, data: dict) -> None:
        """Send an event to its tenant. One that names no tenant goes to nobody."""
        body = data.get("data")
        tenant_id = body.get("tenant_id") if isinstance(body, dict) else None
        dead = []
        for ws in list(self._conns):
            if tenant_id is None or self._tenants.get(ws) != tenant_id:
                continue
            try:
                await ws.send_json(data)
            except Exception:
                dead.append(ws)
        if dead:
            log.debug("ws broadcast: pruning %d dead connections", len(dead))
        for ws in dead:
            self.disconnect(ws, self._ips.get(ws, "unknown"))

    async def start_subscriber(self, redis: RedisClient) -> None:
        if self._subscriber_task and not self._subscriber_task.done():
            return
        if not redis.available:
            log.warning("ws subscriber skipped: redis unavailable")
            return
        log.info("ws subscriber starting")
        self._subscriber_task = asyncio.create_task(self._subscribe_loop(redis))

    async def _subscribe_loop(self, redis: RedisClient) -> None:
        channels = ["trace:new", "check:ready", "attribution:ready", "drift:alert"]
        while True:
            try:
                pubsub = redis.subscriber()
                if pubsub is None:
                    log.warning("ws subscriber: redis lost, retry in 5s")
                    await asyncio.sleep(5)
                    continue
                await pubsub.subscribe(*channels)
                async for msg in pubsub.listen():
                    if msg["type"] != "message":
                        continue
                    try:
                        data = orjson.loads(msg["data"])
                    except Exception:
                        data = {"raw": msg["data"]}
                    await self.broadcast(_event(msg["channel"], data))
            except asyncio.CancelledError:
                break
            except Exception:
                log.warning("ws subscriber reconnecting in 1s")
                await asyncio.sleep(1)

    async def shutdown(self) -> None:
        if self._subscriber_task and not self._subscriber_task.done():
            log.info("ws subscriber shutting down")
            self._subscriber_task.cancel()


ws_manager = ConnectionManager()


def _event(name: str, data: dict) -> dict:
    return {"event": name, "data": data, "timestamp": datetime.now(UTC).isoformat()}


async def notify(redis: RedisClient, channel: str, data: dict) -> None:
    """Tell open UIs about a change. Best effort: Redis only matters with several replicas."""
    try:
        if redis.available:
            await redis.publish(channel, data)
            return
    except Exception as exc:
        log.warning("notify %s: redis failed, sending locally: %s", channel, exc)
    await ws_manager.broadcast(_event(channel, data))


@router.websocket("/ws/traces")
async def ws_trace_stream(ws: WebSocket) -> None:
    token = ws.query_params.get("token")
    if not token and same_site(ws.headers):
        token = ws.cookies.get(SESSION_COOKIE)
    if not token:
        await ws.accept()
        await ws.close(code=4001, reason="missing token query param")
        return

    db: DatabasePool = ws.app.state.db
    ctx = await authenticate(db, token)
    if ctx is None or ctx.scope != "admin":
        await ws.accept()
        await ws.close(code=4001, reason="invalid or non-admin token")
        return

    if ws_manager.total >= settings.ws_max_connections:
        await ws.accept()
        await ws.close(code=4002, reason="too many connections")
        return

    client_ip = ws.client.host if ws.client else "unknown"
    if ws_manager.ip_count(client_ip) >= settings.ws_max_per_ip:
        await ws.accept()
        await ws.close(code=4003, reason="too many connections from this IP")
        return

    redis = ws.app.state.redis
    if redis.enabled:
        await ws_manager.start_subscriber(redis)
    await ws_manager.connect(ws, client_ip, ctx.tenant_id)
    try:
        while True:
            msg = await asyncio.wait_for(ws.receive_text(), timeout=settings.ws_ping_interval * 2)
            if msg == "ping":
                # A key can be revoked while its connection is open.
                if await authenticate(db, token) != ctx:
                    await ws.close(code=4001, reason="key was revoked")
                    return
                await ws.send_text("pong")
    except (TimeoutError, WebSocketDisconnect):
        pass
    finally:
        ws_manager.disconnect(ws, client_ip)
