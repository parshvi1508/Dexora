"""Read runs from Langfuse and turn them into Dexora traces (SPEC 26).

Uses GET /api/public/v2/observations, which Langfuse Cloud and self-hosted Langfuse v4 serve.
Its rate limit on the free plan is 30 requests a minute, so an import reads at most 20 runs.
"""

from __future__ import annotations

import logging
import math
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

import httpx
import orjson

from dexora.sdk.payload import (
    PARAM_KEYS,
    clean_agent_name,
    extract_text,
    finalize,
    to_documents,
    tool_calls,
)
from dexora.sdk.scrubber import PIIScrubber
from dexora.server.core.config import settings
from dexora.server.engines.why import NotReplayable, read_messages

log = logging.getLogger(__name__)

PATH = "/api/public/v2/observations"
FIELDS = "core,basic,io,model,usage,trace_context"
MAX_RUNS = 20
MAX_PAGES = 10  # empty pages are allowed, so an end is needed
MAX_STEPS = 500
MAX_BYTES = 6_000_000  # Langfuse Cloud answers with 5 MB at most
LOOK_BACK = timedelta(days=30)
TYPES = {"GENERATION": "llm_call", "TOOL": "tool_call", "RETRIEVER": "retrieval"}

_scrubber = PIIScrubber()


class LangfuseError(Exception):
    """The import stopped. The message is shown to the user."""


def allowed_urls() -> list[str]:
    return [u.strip().rstrip("/") for u in settings.langfuse_urls.split(",") if u.strip()]


class LangfuseReader:
    def __init__(
        self,
        url: str,
        public_key: str,
        secret_key: str,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=url, auth=(public_key, secret_key), timeout=30, transport=transport
        )

    async def close(self) -> None:
        await self._client.aclose()

    async def _page(self, params: dict[str, Any]) -> dict:
        try:
            resp = await self._client.get(PATH, params=params)
        except httpx.HTTPError as exc:
            raise LangfuseError(f"Langfuse did not answer ({type(exc).__name__}).") from exc
        if resp.status_code in (401, 403):
            raise LangfuseError("Langfuse did not accept these keys. Is the region right?")
        if resp.status_code == 404:
            raise LangfuseError("This Langfuse server is too old. The import needs version 4.")
        if resp.status_code == 429:
            wait = resp.headers.get("retry-after", "60")
            raise LangfuseError(f"Langfuse limits requests. Try again in {wait[:6]} seconds.")
        if resp.status_code != 200 or len(resp.content) > MAX_BYTES:
            raise LangfuseError(f"Langfuse answered with HTTP {resp.status_code}.")
        try:
            data = orjson.loads(resp.content)
        except orjson.JSONDecodeError:
            data = None
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise LangfuseError("Langfuse sent an answer Dexora cannot read.")
        return data

    async def _read(self, params: dict[str, Any], limit: int) -> list[dict]:
        found: list[dict] = []
        for _ in range(MAX_PAGES):
            page = await self._page(params)
            found += [o for o in page["data"] if isinstance(o, dict)]
            cursor = (page.get("meta") or {}).get("cursor")
            if not cursor or len(found) >= limit:
                break
            params = {**params, "cursor": cursor}
        return found[:limit]

    async def latest_runs(self, limit: int) -> list[str]:
        """Ids of the latest runs, newest first."""
        since = (datetime.now(UTC) - LOOK_BACK).isoformat().replace("+00:00", "Z")
        roots = await self._read(
            {
                "fields": "core",
                "isRootObservation": "true",
                "limit": limit,
                "fromStartTime": since,
            },
            limit,
        )
        roots.sort(key=lambda o: str(o.get("startTime")), reverse=True)
        return list(dict.fromkeys(str(o["traceId"]) for o in roots if o.get("traceId")))

    async def steps(self, run_id: str) -> list[dict]:
        return await self._read({"fields": FIELDS, "traceId": run_id, "limit": 100}, MAX_STEPS)


# --- mapping ------------------------------------------------------------------


def _json(value: Any) -> Any:
    """Langfuse returns inputs and outputs as raw strings, which often hold JSON."""
    if isinstance(value, str) and value.lstrip()[:1] in ("{", "[", '"'):
        try:
            return orjson.loads(value)
        except orjson.JSONDecodeError:
            pass
    return value


def _number(value: Any) -> Any:
    if isinstance(value, str):
        try:
            number = float(value)
            return int(number) if number.is_integer() else number
        except (ValueError, OverflowError):
            return value
    return value


def _params(raw: Any) -> dict:
    raw = _json(raw)
    found = {k: raw[k] for k in PARAM_KEYS if k in raw} if isinstance(raw, dict) else {}
    out = {}
    for key, value in found.items():
        value = _json(_number(value))
        numeric = key in ("temperature", "top_p", "max_tokens", "max_completion_tokens", "seed")
        usable = isinstance(value, (int, float)) and math.isfinite(value)
        if value in (None, "", "None") or numeric and not usable:
            continue  # Langfuse writes "inf" when no limit was set
        out[key] = value
    return out


def _request(raw: Any, params: Any) -> dict:
    """The input of a generation in the form that Why? repeats."""
    raw = _json(raw)
    given = raw if isinstance(raw, dict) else {}
    messages = raw if isinstance(raw, list) else given.get("messages")
    tools = given.get("tools") or given.get("functions") or []
    if isinstance(messages, list):
        # LangChain's Langfuse handler appends the tool definitions as messages of role "tool".
        is_tool = [
            isinstance(m, dict)
            and m.get("role") == "tool"
            and isinstance(m.get("content"), dict)
            and ("function" in m["content"] or "input_schema" in m["content"])
            for m in messages
        ]
        tools = [*tools, *(m["content"] for m, t in zip(messages, is_tool) if t)]
        data: dict[str, Any] = {"messages": [m for m, t in zip(messages, is_tool) if not t]}
    elif isinstance(raw, str):
        data = {"messages": [{"role": "user", "content": raw}]}
    else:
        data = {"input": raw}
    if isinstance(tools, list) and tools:
        data["tools"] = tools
    if settings_ := _params(params):
        data["params"] = settings_
    return data


def _answer(raw: Any) -> dict:
    raw = _json(raw)
    if isinstance(raw, list) and raw:
        raw = raw[0]
    calls = tool_calls(raw)
    if not calls and isinstance(raw, dict) and isinstance(raw.get("additional_kwargs"), dict):
        calls = tool_calls(raw["additional_kwargs"])
    text = extract_text(raw)
    if text is None and not calls:
        text = raw if isinstance(raw, str) else orjson.dumps(raw).decode() if raw else ""
    return {"response": text or "", "tool_calls": calls}


def _dict(raw: Any, name: str) -> dict | None:
    raw = _json(raw)
    return raw if isinstance(raw, dict) else None if raw is None else {name: raw}


def _count(step: dict) -> int | None:
    raw = step.get("usageDetails")
    usage: dict[str, Any] = raw if isinstance(raw, dict) else {}
    total = usage.get("total")
    if not isinstance(total, int):
        counts = [usage.get(k) for k in ("input", "output")]
        total = sum(v for v in counts if isinstance(v, int))
    return max(0, total) or None


def run_uuid(tenant_id: str, url: str, run_id: str) -> UUID:
    """The same run gets the same id in one workspace, and another id in every other one."""
    return uuid5(NAMESPACE_URL, f"dexora:{tenant_id}:{url}:{run_id}")


def to_trace(steps: list[dict], trace_id: UUID, run_id: str) -> dict:
    """A trace for the ingest model. Scrubbed and cut like one that the SDK sends."""
    steps = sorted(steps, key=lambda s: str(s.get("startTime")))
    ids = {str(s.get("id")) for s in steps}
    roots = [s for s in steps if str(s.get("parentObservationId")) not in ids]
    root = next((s for s in roots if s.get("isRootObservation")), roots[0] if roots else steps[0])
    spans: list[dict[str, Any]] = []
    given: Any
    output: Any
    for s in steps:
        kind = TYPES.get(str(s.get("type")), "chain")
        raw_in, raw_out = s.get("input"), s.get("output")
        if kind == "llm_call":
            given, output = _request(raw_in, s.get("modelParameters")), _answer(raw_out)
        elif kind == "retrieval":
            query = _json(raw_in)
            if isinstance(query, dict):
                query = query.get("query") or query.get("question") or query.get("input")
            given, output = {"query": query}, {"documents": to_documents(_json(raw_out))}
        else:
            given, output = _dict(raw_in, "input"), _dict(raw_out, "result")
        meta: dict[str, Any] = {"langfuse_id": s.get("id")}
        if s.get("level") == "ERROR":
            meta["error"] = str(s.get("statusMessage") or "error")[:1000]
        parent = str(s.get("parentObservationId"))
        spans.append(
            {
                "id": str(uuid5(trace_id, str(s.get("id")))),
                "parent_span_id": str(uuid5(trace_id, parent)) if parent in ids else None,
                "name": str(s.get("name") or kind)[:256] or kind,
                "span_type": kind,
                "started_at": s.get("startTime"),
                "ended_at": s.get("endTime"),
                "input_data": given,
                "output_data": output,
                "tokens_used": _count(s) if kind == "llm_call" else None,
                "model": str(s["model"])[:128] if s.get("model") else None,
                "metadata": meta,
            }
        )
    cost = sum(s["totalCost"] for s in steps if isinstance(s.get("totalCost"), (int, float)))
    name = next((s.get("traceName") for s in steps if s.get("traceName")), root.get("name"))
    trace = {
        "id": str(trace_id),
        "agent_name": clean_agent_name(name or "langfuse"),
        "status": "failed" if root.get("level") == "ERROR" else "completed",
        "started_at": steps[0].get("startTime"),
        "ended_at": max((str(s["endTime"]) for s in steps if s.get("endTime")), default=None),
        "metadata": {"source": "langfuse", "langfuse_trace_id": run_id},
        "total_tokens": sum(s["tokens_used"] or 0 for s in spans),
        "total_cost_usd": min(max(cost, 0.0), 9999.0),
        "model_used": next((s["model"] for s in spans if s["model"]), None),
        "spans": spans,
    }
    finalize(trace, _scrubber)
    return trace


def explainable(trace: dict) -> bool:
    """Whether Why? can repeat a model call of this run."""
    for s in trace["spans"]:
        if s["span_type"] != "llm_call" or not s["model"]:
            continue
        output = s["output_data"] or {}
        try:
            read_messages(s["input_data"])
        except NotReplayable:
            continue
        if output.get("tool_calls") or str(output.get("response") or "").strip():
            return True
    return False
