"""Why did the agent decide this? Remove one part of the prompt, repeat the call, compare.

The call is repeated on the model the agent used. It runs unchanged first: when that does not
give the recorded decision, nothing is blamed. See SPEC 25.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field, replace
from itertools import combinations
from typing import Any
from urllib.parse import urlsplit

import orjson

from dexora.server import accounts
from dexora.server.core.blob import BlobStore
from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool
from dexora.server.core.jsonsafe import clean_json, loads
from dexora.server.engines.llm_client import ChatError, GroqClient
from dexora.server.engines.xai import AttributionOutput, Segment, compute_memory_influence

log = logging.getLogger(__name__)

METHOD = "counterfactual"
RUNS = 3  # unchanged runs, and runs of a part that seems to matter
MAX_PARTS = 12
MIN_DOCUMENT_CHARS = 8
SAME_ANSWER = 0.6  # word overlap, as a share of the overlap between unchanged runs
NOISE_MARGIN = 0.05
REMOVED = "(removed)"

_ROLES = {"human": "user", "ai": "assistant", "function": "tool", "developer": "system"}
_WORDS = re.compile(r"\d+(?:[.,]\d+)*|\w+")
_llm = GroqClient()
_slots = asyncio.Semaphore(settings.xai_max_concurrent)


class NotReplayable(Exception):
    """The step cannot be explained. The message is shown to the user."""


@dataclass(frozen=True, slots=True)
class Decision:
    text: str = ""
    tools: tuple[str, ...] = ()
    calls: list[dict] = field(default_factory=list)

    def summary(self) -> dict[str, Any]:
        return {"text": self.text[:2000], "tools": list(self.tools), "calls": self.calls[:10]}


@dataclass(frozen=True, slots=True)
class Part:
    kind: str  # prompt, question, retrieved, tool_result, history
    label: str
    message: int
    start: int
    end: int
    text: str


@dataclass(frozen=True, slots=True)
class Call:
    model: str
    messages: list[dict]
    recorded: Decision
    tools: list[dict] = field(default_factory=list)
    params: dict = field(default_factory=dict)
    documents: list[dict] = field(default_factory=list)
    question: str | None = None
    tenant_id: str = ""
    truncated: bool = False
    is_demo: bool = False
    # Set by paid(). Without it, the server's own endpoint is used.
    client: Any = None
    slots: asyncio.Semaphore | None = None


# --- the recorded call --------------------------------------------------------


def _tool_call(call: dict) -> dict:
    if isinstance(call.get("function"), dict):
        return {"id": call.get("id"), "type": "function", "function": call["function"]}
    args = call.get("args")
    return {
        "id": call.get("id"),
        "type": "function",
        "function": {
            "name": call.get("name"),
            "arguments": args if isinstance(args, str) else orjson.dumps(args or {}).decode(),
        },
    }


def _message(raw: Any) -> dict:
    if isinstance(raw, str):
        return {"role": "user", "content": raw}
    if not isinstance(raw, dict):
        raise NotReplayable("The messages of this step were not recorded in a readable form.")
    role = str(raw.get("role") or raw.get("type") or "user")
    content = raw.get("content")
    if isinstance(content, list) and all(
        isinstance(b, str) or isinstance(b, dict) and b.get("type") == "text" for b in content
    ):
        content = "\n".join(b if isinstance(b, str) else str(b.get("text", "")) for b in content)
    message = {"role": _ROLES.get(role, role), "content": content if content is not None else ""}
    if raw.get("tool_calls"):
        message["tool_calls"] = [_tool_call(c) for c in raw["tool_calls"]]
    if raw.get("tool_call_id"):
        message["tool_call_id"] = raw["tool_call_id"]
    return message


def _tool(raw: dict) -> dict:
    if "function" in raw or "input_schema" not in raw:
        return raw
    spec = {"name": raw.get("name"), "description": raw.get("description", "")}
    return {"type": "function", "function": {**spec, "parameters": raw["input_schema"]}}


def read_messages(data: Any) -> list[dict]:
    data = data if isinstance(data, dict) else {}
    if isinstance(data.get("messages"), list) and data["messages"]:
        return [_message(m) for m in data["messages"]]
    kwargs = data.get("kwargs") if isinstance(data.get("kwargs"), dict) else {}
    prompts = data.get("prompts") if isinstance(data.get("prompts"), list) else []
    args = data.get("args") if isinstance(data.get("args"), list) else []
    found = [data.get("prompt"), kwargs.get("prompt"), *prompts[:1], *args[:1]]
    prompt = next((p for p in found if isinstance(p, str) and p), None)
    if prompt is None:
        raise NotReplayable("The prompt of this step was not recorded.")
    return [{"role": "user", "content": prompt}]


def read_decision(data: Any) -> Decision:
    data = data if isinstance(data, dict) else {}
    raw = data.get("tool_calls")
    calls = [
        {"name": c["name"], "args": c.get("args")}
        for c in (raw if isinstance(raw, list) else [])
        if isinstance(c, dict) and isinstance(c.get("name"), str)
    ]
    text = data.get("response")
    if not isinstance(text, str):
        text = data["result"] if isinstance(data.get("result"), str) else ""
    return Decision(text, tuple(sorted(c["name"] for c in calls)), calls)


async def _payload(blob: BlobStore | None, row: Any) -> tuple[Any, Any]:
    if row["payload_url"] and not row["payload_inline"]:
        if blob is None or not blob.available:
            raise NotReplayable("The recorded prompt is in blob storage, which is not configured.")
        data = await blob.get_payload(row["payload_url"])
        return data.get("input"), data.get("output")
    return loads(row["input_data"]), loads(row["output_data"])


async def load_call(db: DatabasePool, blob: BlobStore | None, span_id: uuid.UUID) -> Call | None:
    """The recorded call of a span, or None when there is no such span."""
    row = await db.fetchrow(
        """SELECT s.trace_id, s.tenant_id, s.span_type, s.started_at, s.model, s.metadata,
                  s.input_data, s.output_data, s.payload_url, s.payload_inline,
                  t.metadata AS trace_metadata, t.is_demo
           FROM spans s JOIN traces t ON t.id=s.trace_id WHERE s.id=$1""",
        span_id,
    )
    if not row:
        return None
    if row["span_type"] != "llm_call":
        raise NotReplayable("Only steps that call a model can be explained.")
    metadata = loads(row["metadata"]) or {}
    if metadata.get("prompt_recorded") is False:
        raise NotReplayable(
            "The prompt of this step was not recorded. Pass messages= to log_rag, "
            "or use the LangChain handler."
        )
    if not row["model"]:
        raise NotReplayable("The model of this step was not recorded, so it cannot be repeated.")
    raw, output = await _payload(blob, row)
    given = raw if isinstance(raw, dict) else {}
    recorded = read_decision(output)
    if not recorded.text.strip() and not recorded.tools:
        raise NotReplayable("This step has no recorded answer or tool call to explain.")

    documents: list[dict] = []
    for r in await db.fetch(
        """SELECT input_data, output_data, payload_url, payload_inline FROM spans
           WHERE trace_id=$1 AND span_type='retrieval' AND started_at <= $2
           ORDER BY started_at, id""",
        row["trace_id"],
        row["started_at"],
    ):
        _, found = await _payload(blob, r)
        docs = found.get("documents") if isinstance(found, dict) else None
        documents += [d for d in docs or [] if isinstance(d, dict)]

    question = (loads(row["trace_metadata"]) or {}).get("question")
    return Call(
        model=row["model"],
        messages=read_messages(given),
        recorded=recorded,
        tools=[_tool(t) for t in given.get("tools") or [] if isinstance(t, dict)],
        params=given["params"] if isinstance(given.get("params"), dict) else {},
        documents=documents,
        question=question if isinstance(question, str) else None,
        tenant_id=row["tenant_id"],
        truncated=bool(metadata.get("truncated")),
        is_demo=row["is_demo"],
    )


@asynccontextmanager
async def paid(db: DatabasePool, call: Call) -> AsyncIterator[Call]:
    """The call with the client that its tenant pays for (SPEC 26). Raises NotReplayable."""
    who = await accounts.payer(db, call.tenant_id, call.is_demo)
    if who.kind == "nobody":
        raise NotReplayable(who.reason)
    if who.kind == "own":
        # Its own slots: a rate limit of one team must not hold up the others.
        client = accounts.own_client(who)
        try:
            yield replace(
                call, client=client, slots=asyncio.Semaphore(settings.xai_max_concurrent)
            )
        finally:
            await client.close()
    elif who.kind == "demo":
        yield replace(call, client=accounts.DemoClient(_llm, db, call.tenant_id))
    else:
        yield call


# --- parts of the prompt ------------------------------------------------------


def _document_ranges(text: str, documents: list[dict]) -> list[tuple[int, int, str]]:
    ranges: list[tuple[int, int, str]] = []
    for n, doc in enumerate(documents, 1):
        content = str(doc.get("content") or "").strip()
        start = text.find(content) if len(content) >= MIN_DOCUMENT_CHARS else -1
        end = start + len(content)
        if start < 0 or any(start < e and s < end for s, e, _ in ranges):
            continue
        raw = doc.get("metadata")
        meta = raw if isinstance(raw, dict) else {}
        name = doc.get("id") or meta.get("source") or meta.get("title")
        ranges.append((start, end, f"Retrieved {n}" + (f": {str(name)[:80]}" if name else "")))
    return sorted(ranges)


def _lines(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Ranges of the lines between start and end that contain a word."""
    return [
        (start + m.start(), start + m.end())
        for m in re.finditer(r"[^\n]+", text[start:end])
        if _WORDS.search(m.group())
    ]


def _tool_names(messages: list[dict]) -> dict[str, str]:
    return {
        c["id"]: str(c["function"].get("name"))
        for m in messages
        for c in m.get("tool_calls", [])
        if c.get("id")
    }


def split_parts(call: Call) -> list[Part]:
    """What can be removed: documents, tool results, and the lines of every message."""
    names = _tool_names(call.messages)
    last_user = max((i for i, m in enumerate(call.messages) if m["role"] == "user"), default=-1)
    parts: list[Part] = []
    for i, message in enumerate(call.messages):
        text, role = message["content"], message["role"]
        if not isinstance(text, str) or not text.strip():
            continue

        def add(kind: str, label: str, start: int, end: int, i: int = i, text: str = text) -> None:
            parts.append(Part(kind, label, i, start, end, text[start:end]))

        found = _document_ranges(text, call.documents)
        if role == "tool" and not found:
            add("tool_result", f"Result of {names.get(message.get('tool_call_id', ''), 'a tool')}",
                0, len(text))  # fmt: skip
            continue
        if role == "assistant":
            add("history", "Earlier reply", 0, len(text))
            continue

        position = 0
        gaps: list[tuple[int, int]] = []
        for start, end, label in found:
            gaps += _lines(text, position, start)
            add("retrieved", label, start, end)
            position = end
        gaps += _lines(text, position, len(text))
        asked = (call.question or "").strip()
        holds_question = i == last_user and [asked and asked in text[s:e] for s, e in gaps]
        for n, (start, end) in enumerate(gaps):
            if i == last_user:
                # Without a known question, the last line of the last user message is it.
                known = holds_question and any(holds_question)
                is_question = holds_question[n] if known else n == len(gaps) - 1  # type: ignore[index]
                add(*(("question", "Question") if is_question else ("prompt", "Prompt")),
                    start, end)  # fmt: skip
            elif role == "user":
                add("history", "Earlier message", start, end)
            else:
                add("prompt", "Instructions" if role == "system" else "Prompt", start, end)
    parts.sort(key=lambda p: (p.message, p.start))
    return _merge(parts, call.messages)


def _merge(parts: list[Part], messages: list[dict]) -> list[Part]:
    """Join the shortest neighbours of one kind until there are at most MAX_PARTS."""
    while len(parts) > MAX_PARTS:
        pairs = [
            (len(a.text) + len(b.text), n)
            for n, (a, b) in enumerate(zip(parts, parts[1:]))
            if a.message == b.message and a.kind == b.kind
        ]
        if not pairs:
            break
        n = min(pairs)[1]
        a, b = parts[n], parts[n + 1]
        text = messages[a.message]["content"][a.start : b.end]
        parts[n : n + 2] = [replace(a, end=b.end, text=text)]
    return parts


def tested_parts(parts: list[Part]) -> list[int]:
    """Indexes to test. With too many parts, the oldest history is left out first."""
    order = sorted(range(len(parts)), key=lambda n: (parts[n].kind == "history", -n))
    return sorted(order[:MAX_PARTS])


def without(messages: list[dict], removed: list[Part]) -> list[dict]:
    """The messages with these parts cut out. Tool calls keep their (emptied) results."""
    out = [dict(m) for m in messages]
    for part in sorted(removed, key=lambda p: (p.message, -p.start)):
        text = out[part.message]["content"]
        out[part.message]["content"] = text[: part.start] + text[part.end :]
    for i in {p.message for p in removed}:
        if not _WORDS.search(out[i]["content"]):
            out[i]["content"] = REMOVED
    return out


# --- comparing decisions ------------------------------------------------------


def overlap(a: str, b: str) -> float:
    """Share of words two texts have in common, from 0 to 1."""
    wa, wb = Counter(_WORDS.findall(a.lower())), Counter(_WORDS.findall(b.lower()))
    total = sum(wa.values()) + sum(wb.values())
    return 2 * sum((wa & wb).values()) / total if total else 1.0


@dataclass(frozen=True, slots=True)
class Reference:
    """The unchanged runs, and how far they differ among themselves."""

    runs: list[Decision]
    tools: tuple[str, ...]
    agreement: float
    lowest: float

    @classmethod
    def of(cls, runs: list[Decision]) -> Reference:
        tools, _ = Counter(r.tools for r in runs).most_common(1)[0]
        if tools:
            share = sum(r.tools == tools for r in runs) / len(runs)
            return cls(runs, tools, share, share)
        same = [r for r in runs if not r.tools]
        sims = [overlap(a.text, b.text) for a, b in combinations(same, 2)] or [1.0]
        return cls(same, (), sum(sims) / len(sims), min(sims))

    def effect(self, run: Decision) -> tuple[float, bool]:
        """How far a run is from the unchanged ones (0 to 1), and whether that is a change."""
        if self.tools or run.tools:
            changed = run.tools != self.tools
            return float(changed), changed
        near = sum(overlap(run.text, r.text) for r in self.runs) / len(self.runs)
        loss = max(0.0, self.agreement - near) / (self.agreement or 1.0)
        return loss, near < self.lowest - NOISE_MARGIN

    def matches(self, recorded: Decision) -> bool:
        if self.tools or recorded.tools:
            return recorded.tools == self.tools
        near = sum(overlap(recorded.text, r.text) for r in self.runs) / len(self.runs)
        return near >= SAME_ANSWER * self.agreement


# --- running ------------------------------------------------------------------


async def _run(call: Call, messages: list[dict], model: str | None = None) -> Decision | None:
    """One repetition, or None when the model gave no usable answer."""
    async with call.slots or _slots:
        try:
            message = await (call.client or _llm).chat(
                model or call.model, messages, call.tools, call.params
            )
        except ChatError as exc:
            if exc.fatal:
                raise NotReplayable(str(exc)) from exc
            log.warning("replay failed: %s", exc)
            return None
    calls: list[dict[str, Any]] = []
    for c in message.get("tool_calls") or []:
        function = c.get("function") or {}
        args = function.get("arguments")
        try:
            args = orjson.loads(args) if isinstance(args, str) else args
        except orjson.JSONDecodeError:
            pass
        calls.append({"name": str(function.get("name")), "args": args})
    decision = Decision(
        str(message.get("content") or ""), tuple(sorted(str(c["name"]) for c in calls)), calls
    )
    return decision if decision.text.strip() or decision.tools else None


async def _repeat(
    call: Call, messages: list[dict], times: int, model: str | None = None
) -> list[Decision]:
    runs = await asyncio.gather(*(_run(call, messages, model) for _ in range(times)))
    return [r for r in runs if r is not None]


async def _test(call: Call, reference: Reference, parts: list[Part]) -> dict[str, Any]:
    """Remove parts. One run, and more only when the decision seems to change."""
    messages = without(call.messages, parts)
    runs = await _repeat(call, messages, 1)
    if any(reference.effect(r)[1] for r in runs):
        runs += await _repeat(call, messages, RUNS - 1)
    results = [reference.effect(r) for r in runs]
    changed = sum(c for _, c in results)
    example = next((r for r, (_, c) in zip(runs, results) if c), runs[0] if runs else None)
    return {
        "effect": round(sum(e for e, _ in results) / len(results), 4) if results else None,
        "changed": bool(results) and changed * 2 > len(results),
        "changed_runs": changed,
        "runs": len(results),
        "example": example.summary() if example else None,
    }


async def explain(call: Call) -> dict[str, Any]:
    """Which parts of the prompt changed the decision. Raises NotReplayable."""
    if not (call.client or _llm).configured:
        raise NotReplayable("No model endpoint is configured. Set XAI_LLM_API_KEY on the server.")
    parts = split_parts(call)
    controls = await _repeat(call, call.messages, RUNS)
    if len(controls) < 2:
        raise NotReplayable("The model did not answer when the step was repeated. Try later.")
    reference = Reference.of(controls)
    flags = ["prompt_was_cut"] if call.truncated else []
    result: dict[str, Any] = {
        "status": "ok",
        "model": call.model,
        "decision": call.recorded.summary(),
        "controls": [c.summary() for c in controls],
        "agreement": round(reference.agreement, 4),
        "flags": flags,
        "parts": [
            {"text": p.text, "label": p.label, "kind": p.kind, "effect": None, "changed": False}
            for p in parts
        ],
        "together": None,
        "influence": None,
    }
    if not reference.matches(call.recorded):
        result["status"] = "not_reproduced"
        return result

    tested = tested_parts(parts)
    if len(tested) < len(parts):
        flags.append("some_history_not_tested")
    outcomes = await asyncio.gather(*(_test(call, reference, [parts[n]]) for n in tested))
    for n, outcome in zip(tested, outcomes):
        result["parts"][n].update(outcome)
    if any(o["effect"] is None for o in outcomes):
        flags.append("some_runs_failed")

    retrieved = [n for n in tested if parts[n].kind == "retrieved"]
    if len(retrieved) > 1 and not any(result["parts"][n]["changed"] for n in retrieved):
        result["together"] = await _test(call, reference, [parts[n] for n in retrieved])
    result["influence"] = _influence(result, retrieved)
    return result


def _influence(result: dict[str, Any], retrieved: list[int]) -> dict[str, Any] | None:
    """Memory influence (ADR-022). None when nothing was retrieved. Only real changes count."""
    if not retrieved:
        return None
    together = result["together"]
    scored = [(p["kind"], p["effect"]) for p in result["parts"] if p["changed"]]
    if together and together["changed"]:
        scored.append(("retrieved", together["effect"]))
    found = compute_memory_influence(
        AttributionOutput([Segment("", 0, 0, k) for k, _ in scored], [e for _, e in scored],
                          None, METHOD),
        retrieved_labels={"retrieved"},
        query_label="question",
    )  # fmt: skip
    data = asdict(found)
    if data["score"] == float("inf"):
        data["score"] = None  # retrieved text decided alone; there is no ratio
    return data


# --- what it will cost ---------------------------------------------------------

# USD per million tokens, input and output. Source: console.groq.com/docs/models, 30 Dec 2026.
LIST_PRICES = {
    ("api.groq.com", "openai/gpt-oss-20b"): (0.17, 0.36),
    ("api.groq.com", "openai/gpt-oss-120b"): (0.33, 0.71),
}
CHARS_PER_TOKEN = 4


def estimate(call: Call, url: str) -> dict[str, Any]:
    """Model calls and tokens that explain() needs. The most, when every part seems to matter."""
    parts = split_parts(call)
    tested = tested_parts(parts)
    several = sum(parts[n].kind == "retrieved" for n in tested) > 1
    fewest = RUNS + len(tested)
    most = RUNS + RUNS * len(tested) + (RUNS if several else 0)
    given = len(orjson.dumps([call.messages, call.tools])) // CHARS_PER_TOKEN + 1
    answer = len(orjson.dumps([call.recorded.text, call.recorded.calls])) // CHARS_PER_TOKEN + 1
    price = LIST_PRICES.get((urlsplit(url).hostname or "", call.model))
    usd = most * (given * price[0] + answer * price[1]) / 1_000_000 if price else None
    return {
        "model": call.model,
        "decision": call.recorded.summary(),
        "question": call.question,
        "parts": len(parts),
        "calls_min": fewest,
        "calls_max": most,
        "tokens_max": most * (given + answer),
        "usd_max": usd,
    }


async def preview(db: DatabasePool, span_id: uuid.UUID, blob: BlobStore | None = None) -> dict:
    """What Why? on this step would cost and who pays. Makes no model call."""
    try:
        call = await load_call(db, blob, span_id)
    except NotReplayable as exc:
        return {"possible": False, "reason": str(exc)}
    if call is None:
        return {"possible": False, "reason": "This step does not exist."}
    who = await accounts.payer(db, call.tenant_id, call.is_demo)
    cost = estimate(call, who.url)
    result = {**cost, "paid_by": who.kind, "possible": True, "reason": None}
    if who.kind == "nobody" or who.kind == "server" and not _llm.configured:
        result |= {"possible": False, "reason": who.reason or "No model endpoint is configured."}
    if who.kind == "demo":
        left = await accounts.demo_calls_left(db, call.tenant_id)
        result["demo_calls_left"] = left
        if left < cost["calls_min"]:
            result |= {"possible": False, "reason": accounts.DEMO_USED_UP}
    return result


# --- used by the API ----------------------------------------------------------


async def compute_attribution(
    db: DatabasePool, span_id: uuid.UUID, blob: BlobStore | None = None
) -> dict | None:
    """Explain a span and store the result, also when there is none and why.

    None means the span does not exist."""
    try:
        call = await load_call(db, blob, span_id)
        if call is None:
            return None
        async with paid(db, call) as ready:
            result = await explain(ready)
    except NotReplayable as exc:
        result = {"status": "error", "error": str(exc), "parts": []}

    parts = result.pop("parts")
    attribution_id = uuid.uuid4()
    await db.execute(
        """INSERT INTO attributions (id, span_id, method, input_segments, scores, details)
           VALUES ($1,$2,$3,$4,$5,$6)""",
        attribution_id,
        span_id,
        METHOD,
        orjson.dumps(clean_json(parts)).decode(),
        orjson.dumps([p["effect"] or 0.0 if p["changed"] else 0.0 for p in parts]).decode(),
        orjson.dumps(clean_json(result)).decode(),
    )
    log.info("why span=%s status=%s parts=%d", span_id, result["status"], len(parts))
    return {"id": str(attribution_id), "span_id": str(span_id), "status": result["status"]}


async def what_if(
    db: DatabasePool, span_id: uuid.UUID, remove: list[int], blob: BlobStore | None = None
) -> dict | None:
    """Repeat a step without some parts, numbered as in its explanation."""
    call = await load_call(db, blob, span_id)
    if call is None:
        return None
    parts = split_parts(call)
    if any(n >= len(parts) for n in remove):
        raise NotReplayable(f"This step has only {len(parts)} parts.")
    removed = [parts[n] for n in sorted(set(remove))]
    async with paid(db, call) as ready:
        result = await _compare(ready, without(call.messages, removed), call.model)
    return {"span_id": str(span_id), "removed": [asdict(p) for p in removed], **result}


async def try_model(
    db: DatabasePool, span_id: uuid.UUID, model: str, blob: BlobStore | None = None
) -> dict | None:
    """Repeat a step unchanged on another model."""
    call = await load_call(db, blob, span_id)
    if call is None:
        return None
    async with paid(db, call) as ready:
        result = await _compare(ready, call.messages, model)
    return {"span_id": str(span_id), "recorded_model": call.model, **result}


async def _compare(call: Call, messages: list[dict], model: str) -> dict[str, Any]:
    if not (call.client or _llm).configured:
        raise NotReplayable("No model endpoint is configured. Set XAI_LLM_API_KEY on the server.")
    runs = await _repeat(call, messages, RUNS, model)
    if not runs:
        raise NotReplayable("The model did not answer. Try again later.")
    result: dict[str, Any] = {
        "model": model,
        "recorded": call.recorded.summary(),
        "runs": [r.summary() for r in runs],
        "same_tools": sum(r.tools == call.recorded.tools for r in runs),
    }
    if not call.recorded.tools:
        shared = [overlap(call.recorded.text, r.text) for r in runs]
        result["word_overlap"] = round(sum(shared) / len(shared), 4)
    return result
