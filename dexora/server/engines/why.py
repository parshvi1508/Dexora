"""Why did the agent decide this? Remove one part of the prompt, repeat the call, compare.

The call is repeated on the model the agent used. It runs unchanged first: when that does not
give the recorded decision, nothing is blamed. A model that decides differently by itself is asked
more often, and a part is blamed only when chance is an unlikely reason. See ADR-071.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from math import comb
from typing import Any
from urllib.parse import urlsplit

import orjson

from dexora.sdk.scrubber import DEFAULT_REPLACEMENT
from dexora.server import accounts
from dexora.server.core.blob import BlobStore
from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool
from dexora.server.core.jsonsafe import clean_json, loads
from dexora.server.engines.decisions import WORDS, Decision, Reference, overlap
from dexora.server.engines.llm_client import ChatError, GroqClient

log = logging.getLogger(__name__)

METHOD = "counterfactual"
RUNS = 3  # unchanged runs, and runs of a part that seems to matter
MANY_RUNS = 10  # the same, for a model that does not always decide alike
MAX_SUSPECTS = 3  # parts that such a model is asked about MANY_RUNS times
BLAME_CHANCE = 0.02  # a part is blamed when chance explains its result less often than this
DOUBT_CHANCE = 0.2  # up to here a part may matter, and the answer is "not sure"
MAX_PARTS = 12
MIN_FREE_CALLS = 10  # with fewer left on a free model, the demo moves to the next one
MIN_DOCUMENT_CHARS = 8
GROUP_PROBES = 12  # single runs that narrow a combination of parts down, or a long part
MAX_FOCUS = 3  # long parts that are narrowed down to a sentence
REMOVED = "(removed)"

_ROLES = {"human": "user", "ai": "assistant", "function": "tool", "developer": "system"}
_llm = GroqClient()
_slots = asyncio.Semaphore(settings.xai_max_concurrent)


class NotReplayable(Exception):
    """The step cannot be explained. The message is shown to the user."""


class RateLimited(NotReplayable):
    """The provider refuses this model for longer than a run can wait."""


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
        (c["name"], c.get("args"))
        for c in (raw if isinstance(raw, list) else [])
        if isinstance(c, dict) and isinstance(c.get("name"), str)
    ]
    text = data.get("response")
    if not isinstance(text, str):
        text = data["result"] if isinstance(data.get("result"), str) else ""
    return Decision.of(text, calls)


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
    """The call with the client that its tenant pays for. Raises NotReplayable."""
    who = await accounts.payer(db, call.tenant_id, call.is_demo)
    if who.kind == "nobody":
        raise NotReplayable(who.reason)
    if who.kind == "own":
        # Its own slots: a rate limit of one team must not hold up the others.
        client = accounts.own_client(who)
        try:
            yield replace(
                call,
                client=accounts.capped(client, db, call.tenant_id),
                slots=asyncio.Semaphore(settings.xai_max_concurrent),
            )
        finally:
            await client.close()
    elif who.kind == "demo":
        yield replace(call, client=accounts.DemoClient(_llm, db, call.tenant_id))
    else:
        yield replace(call, client=accounts.capped(_llm, db, call.tenant_id))


async def on_free_model(db: DatabasePool, call: Call) -> Call:
    """The call, for the demo on a model that still has free calls."""
    if not call.is_demo:
        return call
    left = await accounts.demo_budget(db, call.tenant_id)
    best = await accounts.demo_model(db, call.tenant_id)
    if left.get(call.model, 0) >= MIN_FREE_CALLS or left[best] <= left.get(call.model, 0):
        return call
    return replace(call, model=best)


async def run_paid(
    db: DatabasePool, call: Call, work: Callable[[Call], Awaitable[dict[str, Any]]]
) -> dict[str, Any]:
    """Do the work with the client that the tenant pays for. Raises NotReplayable.

    When a free model of the demo reaches its limit, the work starts again on the next one.
    `recorded_model` in the result then names the model that the step was recorded on."""
    current = await on_free_model(db, call)
    while True:
        try:
            async with paid(db, current) as ready:
                result = await work(ready)
            break
        except RateLimited:
            other = await on_free_model(db, current)
            if other.model == current.model:
                raise
            current = other
    return result if current.model == call.model else {**result, "recorded_model": call.model}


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
        if WORDS.search(m.group())
    ]


_SENTENCE_END = re.compile(r"[.!?]['\")\]]*\s+|[。！？।]\s*")
_NOT_AN_END = {"mr", "mrs", "ms", "dr", "prof", "st", "vs", "approx", "e.g", "i.e", "etc", "cf"}


def _sentences(text: str, start: int, end: int) -> list[tuple[int, int]]:
    """Ranges of the sentences on one line. Better too few than half a sentence."""
    ranges, begin = [], start
    for m in _SENTENCE_END.finditer(text, start, end):
        if m.end() >= end or text[m.end()].islower():
            continue
        word = text[begin : m.start()].rsplit(None, 1)[-1:]
        last = word[0].lstrip("([\"'").lower() if word else ""
        # "Dr. Smith", "J. Smith" and "1. First" go on after the point.
        if last in _NOT_AN_END or (
            m.group()[0] == "." and (len(last) < 2 or last.isdigit() and len(last) < 3)
        ):
            continue
        stop = m.start() + len(m.group().rstrip())
        if WORDS.search(text, begin, stop) and WORDS.search(text, m.end(), end):
            ranges.append((begin, stop))
            begin = m.end()
    return [*ranges, (begin, end)]


def _question_range(text: str, gaps: list[tuple[int, int]], asked: str) -> tuple[int, int] | None:
    """Where the last user message asks something: the known question, or a guess."""
    for start, end in reversed(gaps):
        at = text.rfind(asked, start, end) if asked else -1
        if at >= 0:
            return at, at + len(asked)
    if not gaps:
        return None
    # Without a known question: the last one asked on the last line, or else its last sentence.
    found = _sentences(text, *gaps[-1])
    return next((r for r in reversed(found) if "?" in text[r[0] : r[1]]), found[-1])


def _tool_names(messages: list[dict]) -> dict[str, str]:
    return {
        c["id"]: str(c["function"].get("name"))
        for m in messages
        for c in m.get("tool_calls", [])
        if c.get("id")
    }


def split_parts(call: Call) -> list[Part]:
    """What can be removed: documents, tool results, and lines or sentences of messages."""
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
        if i == last_user and (q := _question_range(text, gaps, (call.question or "").strip())):
            add("question", "Question", *q)
            around = [r for s, e in gaps for r in ((s, min(e, q[0])), (max(s, q[1]), e))]
            gaps = [
                (s + len(text[s:e]) - len(text[s:e].lstrip()), s + len(text[s:e].rstrip()))
                for s, e in dict.fromkeys(around)
                if s < e and WORDS.search(text, s, e)
            ]
        for start, end in gaps:
            if role == "user" and i != last_user:
                add("history", "Earlier message", start, end)
            else:
                add("prompt", "Instructions" if role == "system" else "Prompt", start, end)
    parts.sort(key=lambda p: (p.message, p.start))
    return _split_long(_merge(parts, call.messages), call.messages)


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


def _split_long(parts: list[Part], messages: list[dict]) -> list[Part]:
    """Split the longest lines at a sentence, as long as there are fewer than MAX_PARTS."""
    whole: set[tuple[int, int]] = set()
    while len(parts) < MAX_PARTS:
        lines = [
            (len(p.text), -n)
            for n, p in enumerate(parts)
            if p.kind == "prompt" and (p.message, p.start) not in whole
        ]
        if not lines:
            break
        n = -max(lines)[1]
        part = parts[n]
        text = messages[part.message]["content"]
        found = _sentences(text, part.start, part.end)
        if len(found) < 2:
            whole.add((part.message, part.start))
            continue
        middle = (part.start + part.end) / 2
        cut = min(range(1, len(found)), key=lambda k: abs(found[k][0] - middle))
        parts[n : n + 1] = [
            replace(part, start=s, end=e, text=text[s:e])
            for s, e in ((part.start, found[cut - 1][1]), (found[cut][0], part.end))
        ]
    return parts


def _pieces(part: Part, messages: list[dict]) -> list[Part]:
    """The sentences of a part, to say which of them matters."""
    if part.kind not in ("prompt", "retrieved", "history"):
        return []
    text = messages[part.message]["content"]
    return [
        replace(part, start=s, end=e, text=text[s:e])
        for line in _lines(text, part.start, part.end)
        for s, e in _sentences(text, *line)
    ]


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
        if not WORDS.search(out[i]["content"]):
            out[i]["content"] = REMOVED
    return out


# --- running ------------------------------------------------------------------


async def _run(call: Call, messages: list[dict], model: str | None = None) -> Decision | None:
    """One repetition, or None when the model gave no usable answer."""
    async with call.slots or _slots:
        try:
            message = await (call.client or _llm).chat(
                model or call.model, messages, call.tools, call.params
            )
        except ChatError as exc:
            if exc.wait:
                raise RateLimited(str(exc)) from exc
            if exc.fatal:
                raise NotReplayable(str(exc)) from exc
            log.warning("replay failed: %s", exc)
            return None
    functions = [c.get("function") or {} for c in message.get("tool_calls") or []]
    decision = Decision.of(
        str(message.get("content") or ""),
        [(str(f.get("name")), f.get("arguments")) for f in functions],
    )
    return decision if decision.text.strip() or decision.tools else None


async def _repeat(
    call: Call, messages: list[dict], times: int, model: str | None = None
) -> list[Decision]:
    runs = await asyncio.gather(*(_run(call, messages, model) for _ in range(times)))
    return [r for r in runs if r is not None]


def chance_of(changed: int, runs: int, control_changed: int, controls: int) -> float:
    """How often chance alone gives a part this many changed runs or more (Fisher's exact test)."""
    total = changed + control_changed
    ways = sum(
        comb(runs, k) * comb(controls, total - k)
        for k in range(changed, min(runs, total) + 1)
        if total - k <= controls
    )
    return ways / comb(runs + controls, total)


class _Trial:
    """The unchanged runs of a call, and runs without some of its parts compared to them."""

    def __init__(self, call: Call) -> None:
        self.call = call
        self.controls: list[Decision] = []
        self.unsteady = False  # the model decides differently by itself
        self.probes = GROUP_PROBES

    async def control(self, total: int) -> None:
        """Have at least this many unchanged runs, and compare with all of them."""
        missing = max(0, total - len(self.controls))
        self.controls += await _repeat(self.call, self.call.messages, missing)
        if len(self.controls) < 2:
            raise NotReplayable("The model did not answer when the step was repeated. Try later.")
        self.reference = Reference.of(self.controls, self.call.recorded)
        self.unsteady = self.unsteady or self.reference.changed > 0

    def repeats(self) -> bool:
        """Whether the unchanged call mostly gives the recorded decision."""
        reference = self.reference
        return (
            reference.matches(self.call.recorded)
            and reference.changed * 2 < len(self.controls)
        )  # fmt: skip

    def changed(self, runs: list[Decision]) -> int:
        return sum(self.reference.effect(r)[1] for r in runs)

    async def run(self, parts: list[Part], times: int) -> list[Decision]:
        return await _repeat(self.call, without(self.call.messages, parts), times)

    async def screen(self, parts: list[Part]) -> list[Decision]:
        """One run without these parts, and more only when the decision seems to change."""
        runs = await self.run(parts, 1)
        return runs + await self.run(parts, RUNS - 1) if self.changed(runs) else runs

    async def look_closer(self, all_runs: list[list[Decision]]) -> None:
        """More unchanged runs when something changed, and most when the model is unsteady."""
        if any(self.changed(runs) for runs in all_runs):
            await self.control(2 * RUNS)
        if any(0 < self.changed(runs) < len(runs) for runs in all_runs):
            self.unsteady = True
        if self.unsteady:
            await self.control(MANY_RUNS)

    async def test(self, parts: list[Part]) -> dict[str, Any]:
        """The full test of one removal."""
        runs = await self.screen(parts)
        await self.look_closer([runs])
        if self.unsteady and self.changed(runs):
            runs = await self.run(parts, MANY_RUNS)
        return self.outcome(runs)

    def outcome(self, runs: list[Decision], enough: bool = True) -> dict[str, Any]:
        """What removing something did. `enough` is False when it ran too seldom to be blamed."""
        results = [self.reference.effect(r) for r in runs]
        changed = sum(c for _, c in results)
        chance = chance_of(changed, len(runs), self.reference.changed, len(self.controls))
        blamed = enough and bool(changed) and chance <= BLAME_CHANCE
        example = next((r for r, (_, c) in zip(runs, results) if c), runs[0] if runs else None)
        return {
            "effect": round(sum(e for e, _ in results) / len(results), 4) if results else None,
            "changed": blamed,
            "unsure": not blamed and bool(changed) and chance <= DOUBT_CHANCE,
            "changed_runs": changed,
            "runs": len(results),
            "example": example.summary() if example else None,
            "changes": self.reference.changes(example) if example else [],
            "wording_only": bool(changed)
            and all(self.reference.only_wording(r) for r, (_, c) in zip(runs, results) if c),
        }

    async def smallest(self, parts: list[Part], group: list[int], least: int) -> list[int]:
        """The fewest parts of a group that change the decision when they are removed together.

        Removing the whole group is known to change it, and fewer than `least` parts are not."""
        needed: list[int] = []
        rest = list(group)
        while rest:
            # Without `needed` and the first `high` of the rest, the decision changes.
            low, high = max(0, least - len(needed)), len(rest)
            while low < high and self.probes:
                middle, self.probes = (low + high) // 2, self.probes - 1
                if self.changed(await self.run([parts[n] for n in needed + rest[:middle]], 1)):
                    high = middle
                else:
                    low = middle + 1
            if low < high:  # no probes left: this set is not the smallest, but it is a cause
                return sorted(needed + rest[:high])
            if not high:
                break
            needed.append(rest[high - 1])
            rest = rest[: high - 1]
        return sorted(needed)

    async def combination(self, parts: list[Part], group: list[int]) -> dict[str, Any] | None:
        """Parts that hide each other, such as two memories that say the same. None without any."""
        if len(group) < 2:
            return None
        whole = await self.test([parts[n] for n in group])
        if not whole["changed"]:
            return None
        if not self.unsteady:  # single runs say little about an unsteady model
            fewest = await self.smallest(parts, group, 2)
            if len(fewest) < len(group):
                found = await self.test([parts[n] for n in fewest])
                if found["changed"]:
                    return {"parts": fewest, **found}
        return {"parts": group, **whole}

    async def focus(self, part: Part) -> list[str] | None:
        """The sentences of a cause that matter, or None when it is all of them or not clear."""
        pieces = _pieces(part, self.call.messages)
        if len(pieces) < 2:
            return None
        fewest = await self.smallest(pieces, list(range(len(pieces))), 1)
        if not 0 < len(fewest) < len(pieces):
            return None
        chosen = [pieces[n] for n in fewest]
        runs = await self.run(chosen, RUNS)
        return [p.text for p in chosen] if runs and self.changed(runs) == len(runs) else None


async def explain(call: Call) -> dict[str, Any]:
    """Which parts of the prompt changed the decision. Raises NotReplayable."""
    if not (call.client or _llm).configured:
        raise NotReplayable("No model endpoint is configured. Set XAI_LLM_API_KEY on the server.")
    parts = split_parts(call)
    trial = _Trial(call)
    await trial.control(RUNS)
    tested = tested_parts(parts)
    outcomes: list[dict[str, Any]] = []
    if trial.repeats():
        runs = list(await asyncio.gather(*(trial.screen([parts[n]]) for n in tested)))
        await trial.look_closer(runs)
        if trial.repeats():
            outcomes = await _judge(trial, [[parts[n]] for n in tested], runs)

    reference = trial.reference
    flags = _doubts(call, reference)
    result: dict[str, Any] = {
        "status": "ok",
        "model": call.model,
        "decision": call.recorded.summary(),
        "controls": [c.summary() for c in trial.controls],
        "controls_changed": reference.changed,
        "agreement": round(reference.agreement, 4),
        "flags": flags,
        "not_repeated": reference.not_repeated,
        "parts": [
            {"text": p.text, "label": p.label, "kind": p.kind, "effect": None, "changed": False}
            for p in parts
        ],
        "together": None,
        "influence": None,
    }
    if not outcomes:
        result["status"] = "not_reproduced"
        return result

    if len(tested) < len(parts):
        flags.append("some_history_not_tested")
    for n, outcome in zip(tested, outcomes):
        result["parts"][n].update(outcome)
    _set_wording_aside([result["parts"][n] for n in tested])
    if any(o["effect"] is None for o in outcomes):
        flags.append("some_runs_failed")

    def open_question(group: list[int]) -> bool:
        """Whether nothing in the group is blamed or suspected, so it may hide a combination."""
        return not any(
            result["parts"][n].get(k) for n in group for k in ("changed", "unsure", "wording")
        )

    retrieved = [n for n in tested if parts[n].kind == "retrieved"]
    context = [n for n in tested if parts[n].kind != "question"]
    if open_question(retrieved):
        result["together"] = await trial.combination(parts, retrieved)
    if not result["together"] and open_question(context) and context != retrieved:
        result["together"] = await trial.combination(parts, context)

    single = [n for n in tested if result["parts"][n]["changed"]]
    if not trial.unsteady:
        strongest = sorted(single, key=lambda n: -result["parts"][n]["effect"])
        for n in strongest[:MAX_FOCUS]:
            result["parts"][n]["focus"] = await trial.focus(parts[n])
    if trial.unsteady:
        flags.append("model_is_unsteady")
        if not single and not result["together"]:
            result["status"] = "not_sure"
    # A combination can need more unchanged runs than the parts did.
    result["controls"] = [c.summary() for c in trial.controls]
    result["controls_changed"] = trial.reference.changed
    causes = single + (result["together"] or {}).get("parts", [])
    if any(parts[n].kind in ("history", "tool_result") for n in causes):
        flags.append("cause_is_an_earlier_step")
    result["influence"] = _influence(result, retrieved)
    return result


def _set_wording_aside(parts: list[dict[str, Any]]) -> None:
    """When a part decided what was done, one that only changed how a message reads is no cause.

    Alone it stays one: where a tool sends the answer, its text is the decision."""
    decided = any(
        p["changed"] and not p["wording_only"] and p["kind"] != "question" for p in parts
    )
    for part in parts:
        only = part.pop("wording_only")
        part["wording"] = decided and only and part["changed"]
        part["changed"] = part["changed"] and not part["wording"]


async def _judge(
    trial: _Trial, removals: list[list[Part]], runs: list[list[Decision]]
) -> list[dict[str, Any]]:
    """The outcome of every removal. An unsteady model is asked again about the likeliest ones."""
    if not trial.unsteady:
        return [trial.outcome(r) for r in runs]

    async def topped(parts: list[Part], have: list[Decision]) -> list[Decision]:
        return have + await trial.run(parts, max(0, RUNS - len(have)))

    runs = list(await asyncio.gather(*(topped(p, r) for p, r in zip(removals, runs))))
    order = sorted(range(len(runs)), key=lambda n: -trial.changed(runs[n]))
    suspects = [n for n in order if trial.changed(runs[n])][:MAX_SUSPECTS]
    # New runs only: the first ones made a part a suspect, so they would count against it twice.
    fresh = await asyncio.gather(*(trial.run(removals[n], MANY_RUNS) for n in suspects))
    for n, found in zip(suspects, fresh):
        runs[n] = found
    return [trial.outcome(r, enough=n in suspects) for n, r in enumerate(runs)]


def _doubts(call: Call, reference: Reference) -> list[str]:
    """Ways in which the repeated call may differ from the recorded one."""
    prompt = "\n".join(str(m["content"]) for m in call.messages)
    found = {
        "prompt_was_cut": call.truncated,
        "prompt_was_redacted": DEFAULT_REPLACEMENT in prompt,
        "temperature_not_recorded": "temperature" not in call.params,
        "arguments_not_repeated": bool(reference.not_repeated),
        "some_arguments_vary": reference.varying,
    }
    return [flag for flag, applies in found.items() if applies]


def _influence(result: dict[str, Any], retrieved: list[int]) -> dict[str, Any] | None:
    """Memory influence (ADR-022): the effect of retrieved text divided by that of the question.

    None when nothing was retrieved. Only real changes count."""
    if not retrieved:
        return None
    together = result["together"]
    scored = [(p["kind"], p["effect"]) for p in result["parts"] if p["changed"]]
    if together:
        kinds = {result["parts"][n]["kind"] for n in together["parts"]}
        scored += [(kind, together["effect"]) for kind in kinds]
    found = sum(e for kind, e in scored if kind == "retrieved")
    asked = sum(e for kind, e in scored if kind == "question")
    score: float | None = None  # retrieved text decided alone; there is no ratio
    if asked:
        score = found / asked
        risk = "high" if score > 1.0 else "low" if score < 0.3 else "normal"
    elif found:
        risk = "memory_override"
    else:
        score, risk = 0.0, "no_query_signal" if scored else "no_data"
    return {
        "score": score,
        "retrieved_attribution": found,
        "query_attribution": asked,
        "risk_level": risk,
    }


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
    count = len(tested)
    retrieved = sum(parts[n].kind == "retrieved" for n in tested)
    context = sum(parts[n].kind != "question" for n in tested)
    groups = (retrieved > 1) + (context > max(1, retrieved))
    fewest = RUNS + count
    one_test = RUNS + MANY_RUNS
    narrowing = min(GROUP_PROBES, 3 * context.bit_length()) + one_test if groups else 0
    most = max(
        # An unsteady model, with nothing to blame until the end.
        MANY_RUNS + RUNS * count + MANY_RUNS * min(MAX_SUSPECTS, count) + one_test * groups,
        # A steady one, with parts that hide each other.
        MANY_RUNS + count + (RUNS - 1) * (count - context) + one_test * groups + narrowing,
        # A steady one, where every part matters.
        2 * RUNS + RUNS * count + GROUP_PROBES + RUNS * min(MAX_FOCUS, count),
    )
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
    call = await on_free_model(db, call)
    cost = estimate(call, who.url)
    result = {**cost, "paid_by": who.kind, "possible": True, "reason": None}
    if who.kind == "nobody" or who.kind == "server" and not _llm.configured:
        result |= {"possible": False, "reason": who.reason or "No model endpoint is configured."}
    if who.kind == "demo":
        left = await accounts.demo_calls_left(db, call.tenant_id, call.model)
        result["demo_calls_left"] = left
        if left < cost["calls_min"]:
            result |= {"possible": False, "reason": accounts.DEMO_USED_UP}
    elif result["possible"]:
        allowed = await accounts.calls_left(db, call.tenant_id)
        if allowed is not None and allowed < cost["calls_min"]:
            result |= {"possible": False, "reason": accounts.CALLS_USED_UP}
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
        result = await run_paid(db, call, explain)
    except NotReplayable as exc:
        result = failure(str(exc))
    return await store(db, span_id, result)


def failure(reason: str) -> dict[str, Any]:
    return {"status": "error", "error": reason, "parts": []}


async def store(
    db: DatabasePool, span_id: uuid.UUID, result: dict[str, Any], at: datetime | None = None
) -> dict[str, str]:
    """Keep a result of explain(), or the reason why there is none."""
    result = dict(result)
    parts = result.pop("parts")
    attribution_id = uuid.uuid4()
    await db.execute(
        """INSERT INTO attributions
             (id, span_id, method, input_segments, scores, details, computed_at)
           VALUES ($1,$2,$3,$4,$5,$6,COALESCE($7, now()))""",
        attribution_id,
        span_id,
        METHOD,
        orjson.dumps(clean_json(parts)).decode(),
        orjson.dumps([p["effect"] or 0.0 if p["changed"] else 0.0 for p in parts]).decode(),
        orjson.dumps(clean_json(result)).decode(),
        at,
    )
    log.info("why span=%s status=%s parts=%d", span_id, result["status"], len(parts))
    return {"id": str(attribution_id), "span_id": str(span_id), "status": result["status"]}


async def numbered_parts(
    db: DatabasePool, call: Call, span_id: uuid.UUID, numbers: list[int]
) -> list[Part]:
    """The parts with these numbers in the explanation of a step. Raises NotReplayable."""
    parts = split_parts(call)
    if any(n >= len(parts) for n in numbers):
        raise NotReplayable(f"This step has only {len(parts)} parts.")
    stored = loads(
        await db.fetchval(
            """SELECT input_segments FROM attributions
               WHERE span_id=$1 AND method=$2 AND details->>'status' <> 'error'
               ORDER BY computed_at DESC LIMIT 1""",
            span_id,
            METHOD,
        )
    )
    # An older version of Dexora may have numbered the parts in another way.
    if stored and [p.get("text") for p in stored] != [clean_json(p.text) for p in parts]:
        raise NotReplayable(
            "This explanation was made by an older version of Dexora, which split the prompt "
            "differently. Run Why? again first."
        )
    return [parts[n] for n in sorted(set(numbers))]


async def what_if(
    db: DatabasePool, span_id: uuid.UUID, remove: list[int], blob: BlobStore | None = None
) -> dict | None:
    """Repeat a step without some parts, numbered as in its explanation."""
    call = await load_call(db, blob, span_id)
    if call is None:
        return None
    removed = await numbered_parts(db, call, span_id, remove)
    messages = without(call.messages, removed)
    result = await run_paid(db, call, lambda ready: compare(ready, messages, ready.model))
    return {"span_id": str(span_id), "removed": [asdict(p) for p in removed], **result}


async def try_model(
    db: DatabasePool, span_id: uuid.UUID, model: str, blob: BlobStore | None = None
) -> dict | None:
    """Repeat a step unchanged on another model."""
    call = await load_call(db, blob, span_id)
    if call is None:
        return None
    async with paid(db, call) as ready:
        result = await compare(ready, call.messages, model)
    return {"span_id": str(span_id), "recorded_model": call.model, **result}


async def compare(call: Call, messages: list[dict], model: str) -> dict[str, Any]:
    if not (call.client or _llm).configured:
        raise NotReplayable("No model endpoint is configured. Set XAI_LLM_API_KEY on the server.")
    runs = await _repeat(call, messages, RUNS, model)
    if not runs:
        raise NotReplayable("The model did not answer. Try again later.")
    recorded = Reference.of([call.recorded])
    result: dict[str, Any] = {
        "model": model,
        "recorded": call.recorded.summary(),
        "runs": [r.summary() for r in runs],
        "same_tools": sum(r.tools == call.recorded.tools for r in runs),
        "same_arguments": sum(not recorded.changes(r) for r in runs if r.tools == recorded.tools),
    }
    if not call.recorded.tools:
        shared = [overlap(call.recorded.text, r.text) for r in runs]
        result["word_overlap"] = round(sum(shared) / len(shared), 4)
    return result
