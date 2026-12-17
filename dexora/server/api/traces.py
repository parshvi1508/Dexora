"""Trace ingestion + query. Batch inserts, cursor pagination, orjson."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import unicodedata
from datetime import datetime, timezone
from uuid import UUID

import orjson
from fastapi import APIRouter, Depends, Header, Query, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from dexora.server.core.auth import require_admin, require_ingest, verify_api_key
from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool
from dexora.server.core.errors import error_response, soft_endpoint
from dexora.server.core.redis import RedisClient
from dexora.server.models.trace import (
    SpanResponse, TraceDetail, TraceIngest, TraceListResponse, TraceResponse,
)
from dexora.sdk.scrubber import PIIScrubber

_scrubber = PIIScrubber()

log = logging.getLogger(__name__)
router = APIRouter()


def _jsonb(val: object) -> dict | None:
    if val is None:
        return None
    return orjson.loads(val) if isinstance(val, (str, bytes)) else val


def _deps(r: Request) -> tuple[DatabasePool, RedisClient]:
    return r.app.state.db, r.app.state.redis


@router.post("/traces/ingest", status_code=201)
@soft_endpoint
async def ingest_trace(payload: TraceIngest, request: Request, _scope: str = Depends(require_ingest)) -> dict:
    db, redis = _deps(request)

    payload.agent_name = unicodedata.normalize("NFC", payload.agent_name)

    for s in payload.spans:
        if s.ended_at and s.started_at and s.ended_at < s.started_at:
            log.warning("span %s: started_at > ended_at (clock skew?)", s.id)
        if s.input_data:
            s.input_data = _scrubber.scrub_dict(s.input_data)
        if s.output_data:
            s.output_data = _scrubber.scrub_dict(s.output_data)

    if payload.metadata:
        payload.metadata = _scrubber.scrub_dict(payload.metadata)

    await db.execute(
        """INSERT INTO traces (id, agent_name, status, started_at, ended_at,
           metadata, total_tokens, total_cost_usd, model_used)
           VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)
           ON CONFLICT (id) DO UPDATE SET
             status=EXCLUDED.status, ended_at=EXCLUDED.ended_at,
             metadata=EXCLUDED.metadata, total_tokens=EXCLUDED.total_tokens,
             total_cost_usd=EXCLUDED.total_cost_usd""",
        payload.id, payload.agent_name, payload.status,
        payload.started_at, payload.ended_at,
        orjson.dumps(payload.metadata).decode(), payload.total_tokens,
        payload.total_cost_usd, payload.model_used,
    )

    if payload.spans:
        span_ids = {s.id for s in payload.spans}
        sorted_spans = sorted(payload.spans, key=lambda s: 0 if s.parent_span_id is None or s.parent_span_id not in span_ids else 1)
        args = [
            (s.id, payload.id, s.parent_span_id, s.name, s.span_type,
             s.started_at, s.ended_at,
             orjson.dumps(s.input_data).decode() if s.input_data else None,
             orjson.dumps(s.output_data).decode() if s.output_data else None,
             s.tokens_used, s.model, orjson.dumps(s.metadata).decode())
            for s in sorted_spans
        ]
        await db.executemany(
            """INSERT INTO spans (id,trace_id,parent_span_id,name,span_type,
               started_at,ended_at,input_data,output_data,tokens_used,model,metadata)
               VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)
               ON CONFLICT (id) DO UPDATE SET
                 ended_at=EXCLUDED.ended_at, output_data=EXCLUDED.output_data,
                 tokens_used=EXCLUDED.tokens_used""",
            args,
        )

    try:
        await redis.publish("trace:new", {
            "trace_id": str(payload.id),
            "agent_name": payload.agent_name,
            "status": payload.status,
            "span_count": len(payload.spans),
        })
    except Exception:
        log.warning("redis publish failed for trace %s", payload.id)

    log.info("trace ingested: id=%s agent=%s spans=%d", payload.id, payload.agent_name, len(payload.spans))
    return {"trace_id": str(payload.id), "spans_ingested": len(payload.spans)}


@router.get("/traces", response_model=TraceListResponse)
@soft_endpoint
async def list_traces(
    request: Request,
    cursor: str | None = None,
    limit: int = Query(50, le=200),
    agent_name: str | None = None,
    status: str | None = None,
    _scope: str = Depends(require_admin),
) -> TraceListResponse:
    if limit < 1:
        log.debug("list_traces: negative limit %d clamped to 1", limit)
    limit = max(1, limit)
    db, redis = _deps(request)

    cache_key = f"traces:{cursor}:{limit}:{agent_name}:{status}"
    cached = await redis.get(cache_key)
    if cached:
        log.debug("list_traces: cache hit key=%s", cache_key)
        return TraceListResponse(**cached)

    conds, params, idx = [], [], 1
    if agent_name:
        conds.append(f"agent_name=${idx}"); params.append(agent_name); idx += 1
    if status:
        conds.append(f"status=${idx}"); params.append(status); idx += 1
    if cursor:
        conds.append(f"(started_at, id) < ((SELECT started_at FROM traces WHERE id=${idx}::uuid), ${idx}::uuid)")
        params.append(cursor); idx += 1

    where = f"WHERE {' AND '.join(conds)}" if conds else ""
    total = await db.fetchval(f"SELECT COUNT(*) FROM traces {where}", *params[:idx-1 if cursor else idx-1])

    rows = await db.fetch(
        f"""SELECT id,agent_name,status,started_at,ended_at,
            metadata,total_tokens,total_cost_usd,model_used,created_at
            FROM traces {where}
            ORDER BY started_at DESC, id DESC
            LIMIT ${idx}""",
        *params, limit,
    )

    traces = [
        TraceResponse(
            id=r["id"], agent_name=r["agent_name"], status=r["status"],
            started_at=r["started_at"], ended_at=r["ended_at"],
            metadata=_jsonb(r["metadata"]) or {},
            total_tokens=r["total_tokens"], total_cost_usd=float(r["total_cost_usd"]),
            model_used=r["model_used"], created_at=r["created_at"],
        ) for r in rows
    ]

    next_cursor = str(rows[-1]["id"]) if len(rows) == limit else None
    result = TraceListResponse(traces=traces, total=total, next_cursor=next_cursor)

    try:
        await redis.set(cache_key, result.model_dump(mode="json"), 30)
    except Exception:
        pass
    return result


@router.get("/traces/{trace_id}", response_model=None)
@soft_endpoint
async def get_trace(
    trace_id: UUID,
    request: Request,
    if_none_match: str | None = Header(None),
    _scope: str = Depends(require_admin),
) -> TraceDetail | Response | JSONResponse:
    db, _ = _deps(request)
    row = await db.fetchrow(
        """SELECT id,agent_name,status,started_at,ended_at,
           metadata,total_tokens,total_cost_usd,model_used,created_at
           FROM traces WHERE id=$1""", trace_id)
    if not row:
        return error_response(404, "TRACE_NOT_FOUND", "trace not found")

    span_rows = await db.fetch(
        """SELECT id,trace_id,parent_span_id,name,span_type,started_at,ended_at,
           input_data,output_data,tokens_used,model,metadata
           FROM spans WHERE trace_id=$1 ORDER BY started_at""", trace_id)

    spans = [
        SpanResponse(
            id=s["id"], trace_id=s["trace_id"], parent_span_id=s["parent_span_id"],
            name=s["name"], span_type=s["span_type"],
            started_at=s["started_at"], ended_at=s["ended_at"],
            input_data=_jsonb(s["input_data"]), output_data=_jsonb(s["output_data"]),
            tokens_used=s["tokens_used"], model=s["model"],
            metadata=_jsonb(s["metadata"]) or {},
        ) for s in span_rows
    ]

    result = TraceDetail(
        id=row["id"], agent_name=row["agent_name"], status=row["status"],
        started_at=row["started_at"], ended_at=row["ended_at"],
        metadata=_jsonb(row["metadata"]) or {},
        total_tokens=row["total_tokens"], total_cost_usd=float(row["total_cost_usd"]),
        model_used=row["model_used"], created_at=row["created_at"], spans=spans,
    )

    body = orjson.dumps(result.model_dump(mode="json"))
    etag = '"' + hashlib.sha256(body).hexdigest()[:32] + '"'
    if if_none_match and if_none_match == etag:
        log.debug("get_trace: 304 etag match trace=%s", trace_id)
        return Response(status_code=304, headers={"ETag": etag})
    return Response(content=body, media_type="application/json", headers={"ETag": etag})


@router.get("/traces/{trace_id}/spans", response_model=None)
@soft_endpoint
async def list_spans(trace_id: UUID, request: Request, _scope: str = Depends(require_admin)) -> list[SpanResponse] | JSONResponse:
    db, _ = _deps(request)
    if not await db.fetchval("SELECT 1 FROM traces WHERE id=$1", trace_id):
        return error_response(404, "TRACE_NOT_FOUND", "trace not found")

    rows = await db.fetch(
        """SELECT id,trace_id,parent_span_id,name,span_type,started_at,ended_at,
           input_data,output_data,tokens_used,model,metadata
           FROM spans WHERE trace_id=$1 ORDER BY started_at""", trace_id)

    return [
        SpanResponse(
            id=s["id"], trace_id=s["trace_id"], parent_span_id=s["parent_span_id"],
            name=s["name"], span_type=s["span_type"],
            started_at=s["started_at"], ended_at=s["ended_at"],
            input_data=_jsonb(s["input_data"]), output_data=_jsonb(s["output_data"]),
            tokens_used=s["tokens_used"], model=s["model"],
            metadata=_jsonb(s["metadata"]) or {},
        ) for s in rows
    ]


class ConnectionManager:
    __slots__ = ("_conns", "_subscriber_task", "_ip_counts")

    def __init__(self) -> None:
        self._conns: list[WebSocket] = []
        self._subscriber_task: asyncio.Task | None = None
        self._ip_counts: dict[str, int] = {}

    @property
    def total(self) -> int:
        return len(self._conns)

    def ip_count(self, ip: str) -> int:
        return self._ip_counts.get(ip, 0)

    async def connect(self, ws: WebSocket, client_ip: str) -> None:
        await ws.accept()
        self._conns.append(ws)
        self._ip_counts[client_ip] = self._ip_counts.get(client_ip, 0) + 1
        log.info("ws client connected, ip=%s total=%d", client_ip, len(self._conns))

    def disconnect(self, ws: WebSocket, client_ip: str) -> None:
        if ws in self._conns:
            self._conns.remove(ws)
            cnt = self._ip_counts.get(client_ip, 1) - 1
            if cnt <= 0:
                self._ip_counts.pop(client_ip, None)
            else:
                self._ip_counts[client_ip] = cnt
            log.info("ws client disconnected, ip=%s total=%d", client_ip, len(self._conns))

    async def broadcast(self, data: dict) -> None:
        dead = []
        for ws in self._conns:
            try:
                await ws.send_json(data)
            except Exception:
                dead.append(ws)
        if dead:
            log.debug("ws broadcast: pruning %d dead connections", len(dead))
        for ws in dead:
            if ws in self._conns:
                self._conns.remove(ws)

    async def start_subscriber(self, redis: RedisClient) -> None:
        if self._subscriber_task and not self._subscriber_task.done():
            return
        if not redis.available:
            log.warning("ws subscriber skipped: redis unavailable")
            return
        log.info("ws subscriber starting on channels: trace:new, attribution:ready, drift:alert")
        self._subscriber_task = asyncio.create_task(self._subscribe_loop(redis))

    async def _subscribe_loop(self, redis: RedisClient) -> None:
        channels = ["trace:new", "attribution:ready", "drift:alert"]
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
                    await self.broadcast({
                        "event": msg["channel"],
                        "data": data,
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    })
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


@router.websocket("/ws/traces")
async def ws_trace_stream(ws: WebSocket) -> None:
    from dexora.server.core.auth import hash_api_key

    token = ws.query_params.get("token")
    if not token:
        await ws.accept()
        await ws.close(code=4001, reason="missing token query param")
        return

    db: DatabasePool = ws.app.state.db
    key_hash = hash_api_key(token)
    row = await db.fetchrow(
        "SELECT id FROM api_keys WHERE key_hash=$1 AND revoked_at IS NULL", key_hash,
    )
    if not row:
        await ws.accept()
        await ws.close(code=4001, reason="invalid token")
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
    await ws_manager.start_subscriber(redis)
    await ws_manager.connect(ws, client_ip)
    try:
        while True:
            msg = await asyncio.wait_for(ws.receive_text(), timeout=settings.ws_ping_interval * 2)
            if msg == "ping":
                await ws.send_text("pong")
            elif msg.startswith("{"):
                try:
                    cmd = orjson.loads(msg)
                    if "subscribe" in cmd:
                        log.debug("ws subscribe filter from %s: %s", client_ip, cmd["subscribe"])
                except Exception:
                    pass
    except (WebSocketDisconnect, asyncio.TimeoutError):
        ws_manager.disconnect(ws, client_ip)
