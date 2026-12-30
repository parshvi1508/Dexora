"""Turn arbitrary Python values into bounded, JSON-safe trace payloads."""

from __future__ import annotations

import dataclasses
import logging
import math
import re
import uuid
from collections import deque
from datetime import date, datetime, time
from decimal import Decimal
from enum import Enum
from itertools import islice
from pathlib import PurePath
from typing import Any

import orjson

from dexora.sdk.scrubber import PIIScrubber

log = logging.getLogger(__name__)

MAX_STRING = 32_000
MAX_ITEMS = 200  # per dict or list
MAX_DEPTH = 10
MAX_NODES = 5_000  # per captured value
MAX_CHARS = 1_000_000  # per captured value and per trace, kept by cutting the longest strings
HARD_CHARS = 8 * MAX_CHARS  # stop reading a value here
MAX_SPANS = 500  # server limit
MAX_PAYLOAD_BYTES = 900_000  # the server rejects bodies over 1 MiB
SPAN_TYPES = frozenset({"llm_call", "tool_call", "retrieval", "chain"})

# Strings keep a little more than MAX_STRING until they are scrubbed, so that a secret
# lying across the cut is still recognised as a whole.
_SLACK = 256


def clean_str(s: str) -> str:
    """Drop what Postgres JSON cannot store: NUL characters and lone surrogates."""
    s = str.replace(s, "\x00", "")
    if s.isascii():
        return s
    return s.encode("utf-8", "replace").decode("utf-8")


def error_text(exc: BaseException) -> str:
    try:
        text = str(exc)
    except Exception:
        text = ""
    return clean_str((text or type(exc).__name__)[: MAX_STRING + _SLACK])


def safe_attr(obj: Any, name: str) -> Any:
    try:
        return getattr(obj, name, None)
    except Exception:
        return None


# --- capture -----------------------------------------------------------------


class _Capture:
    def __init__(self) -> None:
        self.nodes = MAX_NODES
        self.chars = HARD_CHARS
        self.truncated = False
        self._path: set[int] = set()

    def convert(self, obj: Any, depth: int = 0) -> Any:
        if obj is None or obj is True or obj is False:
            return obj
        self.nodes -= 1
        if self.nodes < 0:
            self.truncated = True
            return None
        kind = type(obj)  # fast path for the common types
        if kind is str:
            return self._string(obj)
        if (kind is int and -(2**63) <= obj < 2**63) or (kind is float and math.isfinite(obj)):
            return obj
        try:
            return self._convert(obj, depth)
        except Exception:  # includes RecursionError and containers changed by another thread
            return f"<uncapturable {type(obj).__name__}>"

    def _convert(self, obj: Any, depth: int) -> Any:
        if isinstance(obj, Enum):
            return self.convert(obj.value, depth)
        if isinstance(obj, str):
            return self._string(obj)
        if isinstance(obj, int):
            return int(obj) if -(2**63) <= obj < 2**63 else self._string(hex(obj))
        if isinstance(obj, float):
            return float(obj) if math.isfinite(obj) else str(float(obj))
        if isinstance(obj, (bytes, bytearray, memoryview)):
            return f"<{type(obj).__name__} {len(obj)}>"
        if isinstance(obj, (datetime, date, time)):
            return obj.isoformat()
        if isinstance(obj, (uuid.UUID, Decimal, PurePath)):
            return self._string(str(obj))
        if isinstance(obj, (dict, list, tuple, set, frozenset, deque)):
            return self._container(obj, obj, depth)
        fields = _record_fields(obj)
        if fields is not None:
            return self._container(obj, fields, depth)
        if safe_attr(obj, "shape") == () and callable(safe_attr(obj, "item")):
            return self.convert(obj.item(), depth + 1)  # numpy scalar
        return self._string(repr(obj))

    def _string(self, s: str) -> str:
        limit = max(0, min(MAX_STRING + _SLACK, self.chars))
        if len(s) > limit:
            self.truncated = True
        s = clean_str(s[:limit])
        self.chars -= len(s)
        return s

    def _container(self, obj: Any, view: Any, depth: int) -> Any:
        if id(obj) in self._path:
            return "<cycle>"
        if depth >= MAX_DEPTH:
            self.truncated = True
            return f"<{type(obj).__name__}>"
        if len(view) > MAX_ITEMS:
            self.truncated = True
        self._path.add(id(obj))
        try:
            if isinstance(view, dict):
                return {
                    _key(k): self.convert(v, depth + 1) for k, v in islice(view.items(), MAX_ITEMS)
                }
            return [self.convert(v, depth + 1) for v in islice(view, MAX_ITEMS)]
        finally:
            self._path.discard(id(obj))


def _key(k: Any) -> str:
    if isinstance(k, Enum):
        k = k.value
    return clean_str((k if isinstance(k, str) else repr(k))[:256])


def _record_fields(obj: Any) -> dict[str, Any] | None:
    """Fields of a dataclass or pydantic model. repr=False marks a field as private."""
    if isinstance(obj, type):
        return None
    if dataclasses.is_dataclass(obj):
        return {f.name: safe_attr(obj, f.name) for f in dataclasses.fields(obj) if f.repr}
    model_fields = safe_attr(type(obj), "model_fields")
    if isinstance(model_fields, dict):
        return {n: safe_attr(obj, n) for n, f in model_fields.items() if getattr(f, "repr", True)}
    return None


class Captured(dict):
    """A dict that went through capture() already."""


def capture(obj: Any) -> tuple[Any, bool]:
    """Bounded JSON-safe snapshot of any value, and whether something was cut."""
    if type(obj) is Captured:
        return obj, False
    c = _Capture()
    data = c.convert(obj)
    if HARD_CHARS - c.chars > MAX_CHARS:
        hit: list[bool] = []
        data = _cut(data, _fair_limit([data]) + _SLACK, hit)
        c.truncated = c.truncated or bool(hit)
    return Captured(data) if isinstance(data, dict) else data, c.truncated


# --- RAG shapes --------------------------------------------------------------

_CONTENT_KEYS = ("content", "page_content", "text", "document", "body", "chunk")
_LIST_KEYS = ("documents", "docs", "source_documents", "results", "matches", "context")
_ANSWER_KEYS = ("response", "answer", "output_text", "content", "text")


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) or (
        safe_attr(v, "shape") == () and callable(safe_attr(v, "item"))
    )


def _is_scored(v: Any) -> bool:
    return isinstance(v, tuple) and len(v) == 2 and _is_number(v[1]) and not _is_number(v[0])


def to_documents(value: Any) -> list[dict[str, Any]]:
    """Normalise retriever output to [{"id", "content", "metadata"}]."""
    if isinstance(value, dict) and not any(isinstance(value.get(k), str) for k in _CONTENT_KEYS):
        lists = (value[k] for k in _LIST_KEYS if isinstance(value.get(k), (list, tuple)))
        value = next(lists, [value])
    if value is None:
        return []
    if _is_scored(value) or not isinstance(value, (list, tuple, set, frozenset, deque)):
        value = [value]
    # One more than the limit, so that capture() notices and records the cut.
    return [_document(d) for d in islice(value, MAX_ITEMS + 1)]


def _document(doc: Any) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    if _is_scored(doc):
        doc, score = doc
        extra["score"] = score
    if isinstance(doc, str):
        return {"id": None, "content": doc, "metadata": extra}
    if isinstance(doc, dict):
        doc_id = next((doc[k] for k in ("id", "_id", "doc_id") if doc.get(k) is not None), None)
        raw_meta = doc.get("metadata")
        meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
        source = doc if any(isinstance(doc.get(k), str) for k in _CONTENT_KEYS) else meta
        used = next((k for k in _CONTENT_KEYS if isinstance(source.get(k), str)), None)
        if used:
            content = source[used]
            if source is meta:
                del meta[used]
        else:
            content = _as_text(doc)
        skip = {used, "id", "_id", "doc_id", "metadata"}
        rest = {k: v for k, v in doc.items() if k not in skip} if used else {}
        return {"id": _doc_id(doc_id), "content": content, "metadata": {**rest, **meta, **extra}}
    node = safe_attr(doc, "node")  # LlamaIndex NodeWithScore
    if node is not None and _is_number(safe_attr(doc, "score")):
        extra["score"] = doc.score
        doc = node
    text = next((t for k in _CONTENT_KEYS if isinstance(t := safe_attr(doc, k), str)), None)
    meta = safe_attr(doc, "metadata")
    return {
        "id": _doc_id(safe_attr(doc, "id")),
        "content": _as_text(doc) if text is None else text,
        "metadata": {**(meta if isinstance(meta, dict) else {}), **extra},
    }


def _doc_id(value: Any) -> str | None:
    return str(value)[:256] if isinstance(value, (str, int, uuid.UUID)) else None


def _as_text(value: Any) -> str:
    data, _ = capture(value)
    return data if isinstance(data, str) else orjson.dumps(data).decode()


def extract_text(obj: Any) -> str | None:
    """Text answer of a model response: str, OpenAI, Anthropic, LangChain and similar."""
    if isinstance(obj, str):
        return obj
    if obj is None:
        return None

    def get(o: Any, key: str) -> Any:
        return o.get(key) if isinstance(o, dict) else safe_attr(o, key)

    choices = get(obj, "choices")
    if isinstance(choices, (list, tuple)) and choices:
        for part in (get(choices[0], "message"), get(choices[0], "delta"), choices[0]):
            text = _content_text(get(part, "content")) if part is not None else None
            if text is not None:
                return text
        text = get(choices[0], "text")
        return text if isinstance(text, str) else None
    for key in _ANSWER_KEYS:
        text = _content_text(get(obj, key))
        if text is not None:
            return text
    message = get(obj, "message")  # LangChain ChatGeneration, Ollama
    return _content_text(get(message, "content")) if message is not None else None


def _content_text(content: Any) -> str | None:
    """A string, or the joined text blocks of a content list."""
    if isinstance(content, str):
        return str(content)
    if not isinstance(content, (list, tuple)):
        return None
    found = [
        b if isinstance(b, str) else b.get("text") if isinstance(b, dict) else safe_attr(b, "text")
        for b in content
    ]
    texts = [t for t in found if isinstance(t, str)]
    return "".join(texts) if texts else None


# --- replayable model calls --------------------------------------------------

# Settings that change what a model answers. "Why?" needs them to repeat the call.
PARAM_KEYS = (
    "temperature",
    "top_p",
    "max_tokens",
    "max_completion_tokens",
    "seed",
    "stop",
    "tool_choice",
    "parallel_tool_calls",
    "response_format",
    "reasoning_effort",
)


def chat_request(messages: Any, options: dict[str, Any]) -> dict[str, Any]:
    """The recorded form of a chat call: messages, and tools and settings when given."""
    data: dict[str, Any] = {"messages": messages}
    if options.get("tools"):
        data["tools"] = options["tools"]
    params = {k: options[k] for k in PARAM_KEYS if options.get(k) is not None}
    if params:
        data["params"] = params
    return data


def tool_calls(response: Any) -> list[dict[str, Any]]:
    """Tools a model response asks for, as [{"name", "args"}]. OpenAI and Anthropic shapes."""

    def get(o: Any, key: str) -> Any:
        return o.get(key) if isinstance(o, dict) else safe_attr(o, key)

    choices = get(response, "choices")
    first = choices[0] if isinstance(choices, (list, tuple)) and choices else None
    message = get(first, "message") if first is not None else get(response, "message") or response
    calls = get(message, "tool_calls")
    if not isinstance(calls, (list, tuple)):
        blocks = get(message, "content")
        calls = blocks if isinstance(blocks, (list, tuple)) else []
        calls = [b for b in calls if get(b, "type") == "tool_use"]
    found = []
    for call in calls:
        function = get(call, "function") or call
        name = get(function, "name")
        if not isinstance(name, str):
            continue
        args: Any = next(
            (a for k in ("arguments", "args", "input") if (a := get(function, k)) is not None), {}
        )
        if isinstance(args, str):
            try:
                args = orjson.loads(args)
            except orjson.JSONDecodeError:
                pass
        found.append({"name": name, "args": args})
    return found


def response_info(response: Any) -> tuple[str | None, int | None]:
    """Model name and total tokens that a provider response reports."""

    def get(o: Any, key: str) -> Any:
        return o.get(key) if isinstance(o, dict) else safe_attr(o, key)

    model, usage = get(response, "model"), get(response, "usage")
    total = get(usage, "total_tokens")
    if total is None:
        parts = [get(usage, k) for k in ("input_tokens", "output_tokens")]
        total = sum(parts) if all(type(p) is int for p in parts) else None
    return model if isinstance(model, str) else None, total if type(total) is int else None


def find_query(args: tuple[Any, ...], kwargs: dict[str, Any]) -> str | None:
    named = (kwargs.get(k) for k in ("query", "question", "q"))
    return next((v for v in (*named, *args) if isinstance(v, str)), None)


def derive_qa(inputs: Any, outputs: Any) -> dict[str, str]:
    """Trace question/answer of a root run, only when they are obvious."""

    def pick(value: Any, keys: tuple[str, ...]) -> str | None:
        if isinstance(value, dict):
            value = next((value[k] for k in keys if isinstance(value.get(k), str)), None)
        return value if isinstance(value, str) and value.strip() else None

    found = {
        "question": pick(inputs, ("question", "query", "input")),
        "answer": pick(outputs, ("answer", "result", "output")),
    }
    return {k: v for k, v in found.items() if v}


# --- final trace payload -----------------------------------------------------


def clean_agent_name(name: Any) -> str:
    """Fit the server's agent_name rule instead of having every trace rejected."""
    raw = name if isinstance(name, str) else str(name)
    fixed = re.sub(r"[^a-zA-Z0-9_\-. ]", "_", raw)[:128]
    if not fixed.strip():
        fixed = "default"
    if fixed != raw:
        log.warning("dexora: agent_name %r is not allowed, using %r", raw[:200], fixed)
    return fixed


def to_uuid(value: Any) -> str:
    """The value as a UUID string. Other ids map to a stable UUID."""
    try:
        return str(uuid.UUID(str(value)))
    except ValueError:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, str(value)))


def _strings(val: Any, out: list[int]) -> None:
    if isinstance(val, str):
        out.append(len(val))
    elif isinstance(val, dict):
        for v in val.values():
            _strings(v, out)
    elif isinstance(val, list):
        for v in val:
            _strings(v, out)


def _fair_limit(values: list[Any]) -> int:
    """String length limit that brings all values together under MAX_CHARS."""
    lengths: list[int] = []
    for v in values:
        _strings(v, lengths)
    limit = MAX_STRING
    while limit > 64 and sum(min(n, limit) for n in lengths) > MAX_CHARS:
        limit = int(limit * 0.8)
    return limit


def _cut(val: Any, limit: int, hit: list[bool]) -> Any:
    if isinstance(val, str):
        if len(val) > limit:
            hit.append(True)
            return val[:limit]
        return val
    if isinstance(val, dict):
        return {k: _cut(v, limit, hit) for k, v in val.items()}
    if isinstance(val, list):
        return [_cut(v, limit, hit) for v in val]
    return val


def finalize(trace: dict[str, Any], scrubber: PIIScrubber | None) -> None:
    """Scrub a finished trace and make it acceptable to the server, in place.

    Runs on the delivery thread: scrubbing large texts is too slow for the host's thread.
    """
    spans: list[dict[str, Any]] = trace["spans"]
    if len(spans) > MAX_SPANS:
        spans = sorted(spans, key=lambda s: s["parent_span_id"] is not None)[:MAX_SPANS]
        trace["spans"] = spans
    ids = {s["id"] for s in spans}
    root = next((s["id"] for s in spans if s["parent_span_id"] is None), None)
    for s in spans:
        # A parent that was never recorded would break the server's foreign key.
        if s["parent_span_id"] is not None and s["parent_span_id"] not in ids:
            s["parent_span_id"] = None if s["id"] == root else root

    parts = [(trace, "metadata")]
    parts += [(s, key) for s in spans for key in ("input_data", "output_data", "metadata")]

    def apply(fn: Any) -> None:
        for holder, key in parts:
            if holder[key]:
                holder[key] = fn(holder[key])

    def cut(limit: int) -> None:
        for holder, key in parts:
            hit: list[bool] = []
            holder[key] = _cut(holder[key], limit, hit)
            if hit:
                holder["metadata"]["truncated"] = True

    limit = _fair_limit([holder[key] for holder, key in parts])
    if scrubber:
        cut(limit + _SLACK)
        apply(scrubber.scrub_dict)
        for s in spans:
            s["name"] = scrubber.scrub_text(s["name"])[:256]
    cut(limit)

    while (size := len(orjson.dumps(trace, default=str))) > MAX_PAYLOAD_BYTES:
        lengths: list[int] = []
        for holder, key in parts:
            _strings(holder[key], lengths)
        if limit <= 64 or sum(lengths) < size // 4:
            break  # it is not the strings that make it large
        limit = int(limit * 0.8)
        cut(limit)
    if size > MAX_PAYLOAD_BYTES:  # very many small values
        _drop_largest(parts, size - MAX_PAYLOAD_BYTES)


def _drop_largest(parts: list[tuple[dict[str, Any], str]], excess: int) -> None:
    sized = [(len(orjson.dumps(h[k], default=str)), i) for i, (h, k) in enumerate(parts)]
    for size, i in sorted(sized, reverse=True):
        if excess <= 0:
            return
        holder, key = parts[i]
        holder[key] = {"truncated": True}
        holder["metadata"]["truncated"] = True
        excess -= size - 40
