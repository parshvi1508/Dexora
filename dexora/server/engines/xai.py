"""XAI Attribution Engine. Strategy pattern: perturbation + attention paths.
Semaphore-bounded concurrent computation per SPEC 02/06.

Perturbation: mask-each-segment, re-run LLM, compare outputs via SequenceMatcher.
Optimizations: concurrent via asyncio.gather, skip <10-token segments, early exit,
at most MAX_SEGMENTS LLM calls per span.
Confidence is None: one perturbation pass gives no measure of its own reliability.
Memory influence: RAG-specific metric (retrieved_chunks / user_query attribution ratio).
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import orjson

from dexora.server.core.blob import BlobStore
from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool
from dexora.server.engines.llm_client import BaseLLMClient, create_client

log = logging.getLogger(__name__)
_sem = asyncio.Semaphore(settings.xai_max_concurrent)

MIN_SEGMENT_TOKENS = 10
EARLY_EXIT_THRESHOLD = 0.9
NON_DETERMINISTIC_RUNS = 3
MAX_SEGMENTS = 12  # one LLM call per segment


@dataclass(slots=True)
class Segment:
    text: str
    start: int
    end: int
    label: str = ""


@dataclass(slots=True)
class AttributionOutput:
    segments: list[Segment]
    scores: list[float]
    confidence: float | None
    method: str
    flags: list[str] = field(default_factory=list)


@dataclass(slots=True)
class MemoryInfluence:
    score: float
    retrieved_attribution: float
    query_attribution: float
    risk_level: str


_llm: BaseLLMClient = create_client()


class AttributionEngine(ABC):
    @abstractmethod
    async def compute(
        self, input_text: str, output_text: str, max_segments: int = 100
    ) -> AttributionOutput: ...


class PerturbationEngine(AttributionEngine):
    async def compute(
        self,
        input_text: str,
        output_text: str,
        max_segments: int = 100,
        skip_short: bool = True,
        early_exit: bool = True,
    ) -> AttributionOutput:
        if not input_text:
            return AttributionOutput([], [], None, "perturbation")

        if not output_text:
            segs = self._segment(input_text, max_segments)
            return AttributionOutput(segs, [0.0] * len(segs), None, "perturbation", ["no_signal"])

        segs = self._segment(input_text, max_segments)
        if not segs:
            return AttributionOutput([], [], None, "perturbation")

        active = [
            (i, s)
            for i, s in enumerate(segs)
            if not skip_short or len(s.text.split()) >= MIN_SEGMENT_TOKENS
        ]
        if not active:
            active = list(enumerate(segs))

        scores = [0.0] * len(segs)
        first: list[float | None] = []

        if early_exit and _llm.available and len(active) > 1:
            first = [await self._llm_delta(input_text, output_text, active[0][1])]
            if first[0] is not None and first[0] > EARLY_EXIT_THRESHOLD:
                scores[active[0][0]] = 1.0
                return AttributionOutput(segs, scores, None, "perturbation", ["early_exit"])

        deltas, flags = await self._deltas(input_text, output_text, [s for _, s in active], first)
        for (idx, _), score in zip(active, deltas):
            scores[idx] = score

        self._deduplicate_scores(segs, scores)

        total = sum(scores)
        if total > 0:
            scores = [s / total for s in scores]

        if self._is_diffuse(scores):
            flags.append("diffuse_attribution")

        return AttributionOutput(segs, scores, None, "perturbation", flags)

    async def compute_segmented(
        self,
        segments: list[dict],
        output_text: str,
    ) -> AttributionOutput:
        """Compute attribution on pre-segmented input (system prompt, query, docs, etc.)."""
        if not segments or not output_text:
            return AttributionOutput(
                [], [], None, "perturbation", ["no_signal"] if not output_text else []
            )

        full_input = " ".join(s.get("text", "") for s in segments)
        segs = []
        pos = 0
        for s in segments:
            text = s.get("text", "")
            label = s.get("label", "")
            start = full_input.find(text, pos)
            if start == -1:
                start = pos
            segs.append(Segment(text, start, start + len(text), label))
            pos = start + len(text)

        scores, flags = await self._deltas(full_input, output_text, segs)

        total = sum(scores)
        if total > 0:
            scores = [s / total for s in scores]

        if self._is_diffuse(scores):
            flags.append("diffuse_attribution")

        return AttributionOutput(segs, scores, None, "perturbation", flags)

    async def compute_averaged(
        self,
        input_text: str,
        output_text: str,
        runs: int = NON_DETERMINISTIC_RUNS,
        max_segments: int = 100,
    ) -> AttributionOutput:
        """Run perturbation N times and average scores (non-deterministic models)."""
        max_segments = min(max_segments, max(1, MAX_SEGMENTS // runs))
        all_results = await asyncio.gather(
            *(
                self.compute(
                    input_text, output_text, max_segments, skip_short=False, early_exit=False
                )
                for _ in range(runs)
            )
        )

        if not all_results or not all_results[0].segments:
            return AttributionOutput([], [], None, "perturbation", ["averaged"])

        n = len(all_results[0].scores)
        avg_scores = [
            sum(r.scores[i] if i < len(r.scores) else 0.0 for r in all_results) / runs
            for i in range(n)
        ]

        total = sum(avg_scores)
        if total > 0:
            avg_scores = [s / total for s in avg_scores]

        flags = ["averaged", f"runs={runs}"]
        flags += sorted({f for r in all_results for f in r.flags if f != "diffuse_attribution"})
        if self._is_diffuse(avg_scores):
            flags.append("diffuse_attribution")

        return AttributionOutput(
            all_results[0].segments,
            avg_scores,
            None,
            "perturbation",
            flags,
        )

    async def _deltas(
        self,
        full_input: str,
        output_text: str,
        segs: list[Segment],
        done: list[float | None] | None = None,
    ) -> tuple[list[float], list[str]]:
        """Score every segment, with flags saying how the scores were obtained.

        `done` holds results already computed for the leading segments. Text-diff scores are
        never mixed with LLM scores: the two scales are not comparable.
        """
        flag = "fallback_no_llm_key"
        if _llm.available:
            done = done or []
            deltas = done + await asyncio.gather(
                *(self._llm_delta(full_input, output_text, seg) for seg in segs[len(done) :])
            )
            failed = deltas.count(None)
            if failed < len(deltas):
                flags = ["llm_partial_failure"] if failed else []
                return [d or 0.0 for d in deltas], flags
            flag = "llm_failed"
        return [_text_delta_fallback(output_text, _mask(full_input, s)) for s in segs], [flag]

    async def _llm_delta(self, full_input: str, output_text: str, seg: Segment) -> float | None:
        """Output change when `seg` is masked, or None when the LLM gave no answer."""
        try:
            masked_output = await _llm.generate(_mask(full_input, seg))
        except Exception as exc:
            log.warning("LLM call failed for perturbation: %s", type(exc).__name__)
            return None
        if not masked_output:
            return None
        return max(0.0, 1.0 - _text_similarity(output_text, masked_output))

    def _segment(self, text: str, mx: int) -> list[Segment]:
        """Split into at most min(mx, MAX_SEGMENTS) word chunks that cover the whole text."""
        words = list(re.finditer(r"\S+", text))
        n = min(len(words), mx, MAX_SEGMENTS)
        segs = []
        for i in range(n):
            chunk = words[i * len(words) // n : (i + 1) * len(words) // n]
            start, end = chunk[0].start(), chunk[-1].end()
            segs.append(Segment(text[start:end], start, end))
        return segs

    def _is_diffuse(self, scores: list[float]) -> bool:
        return bool(scores) and max(scores) < 0.3

    def _deduplicate_scores(self, segs: list[Segment], scores: list[float]) -> None:
        seen: dict[str, int] = {}
        for i, seg in enumerate(segs):
            if seg.text in seen:
                prev = seen[seg.text]
                avg = (scores[prev] + scores[i]) / 2
                scores[prev] = avg
                scores[i] = avg
            else:
                seen[seg.text] = i


def _mask(text: str, seg: Segment) -> str:
    return text[: seg.start] + "[MASKED]" + text[seg.end :]


def _text_similarity(a: str, b: str) -> float:
    """Semantic similarity. Uses embedder (if enabled) or SequenceMatcher fallback."""
    from dexora.server.engines.embedder import text_similarity

    return text_similarity(a, b)


def _text_delta_fallback(orig: str, masked: str) -> float:
    """Fallback when no LLM API key — character-level overlap (less accurate)."""
    if not orig:
        return 0.0
    return 1.0 - SequenceMatcher(None, orig, masked).ratio()


class AttentionEngine(AttributionEngine):
    def __init__(self, db: DatabasePool) -> None:
        self._fallback = PerturbationEngine()

    async def compute(
        self, input_text: str, output_text: str, max_segments: int = 100
    ) -> AttributionOutput:
        result = await self._fallback.compute(input_text, output_text, max_segments)
        result.method = "attention_fallback"
        return result


async def compute_counterfactual(
    db: DatabasePool,
    span_id: uuid.UUID,
    remove_segment_index: int,
    blob: BlobStore | None = None,
) -> dict | None:
    """Counterfactual replay: remove a specific segment, re-run LLM, return delta."""
    if not _llm.available:
        return {"error": "XAI_LLM_API_KEY not configured"}
    try:
        texts = await _span_texts(db, blob, span_id)
        if texts is None:
            return None
        input_text, original_output = texts

        engine = PerturbationEngine()
        segs = engine._segment(input_text, settings.xai_max_segments)
        if remove_segment_index < 0 or remove_segment_index >= len(segs):
            return {
                "error": f"segment index {remove_segment_index} out of range (0-{len(segs) - 1})"
            }

        seg = segs[remove_segment_index]
        counterfactual_input = input_text[: seg.start] + input_text[seg.end :]
        counterfactual_output = await _llm.generate(counterfactual_input)

        similarity = _text_similarity(original_output, counterfactual_output)
        return {
            "span_id": str(span_id),
            "removed_segment": {
                "text": seg.text,
                "index": remove_segment_index,
                "label": seg.label,
            },
            "original_output": original_output[:500],
            "counterfactual_output": counterfactual_output[:500],
            "similarity": round(similarity, 4),
            "impact": round(1.0 - similarity, 4),
        }
    except Exception as exc:
        log.error("counterfactual failed span=%s: %s", span_id, exc)
        return {"error": str(exc)}


async def _span_texts(
    db: DatabasePool, blob: BlobStore | None, span_id: uuid.UUID
) -> tuple[str, str] | None:
    """Input and output of a span, also when they were moved to blob storage."""
    row = await db.fetchrow(
        "SELECT input_data,output_data,payload_url,payload_inline FROM spans WHERE id=$1", span_id
    )
    if not row:
        return None
    data = {"input": row["input_data"], "output": row["output_data"]}
    if row.get("payload_url") and not row.get("payload_inline"):
        if blob is None or not blob.available:
            raise RuntimeError("the span payload is in blob storage, which is not configured")
        data = await blob.get_payload(row["payload_url"])
    return _load_field(data.get("input")), _load_field(data.get("output"))


def _load_field(val: object) -> str:
    if isinstance(val, (str, bytes)):
        try:
            val = orjson.loads(val)
        except Exception:
            return str(val)[:5000]
    return orjson.dumps(val).decode() if val else ""


def compute_memory_influence(
    attribution: AttributionOutput,
    retrieved_labels: set[str] | None = None,
    query_label: str = "user_query",
) -> MemoryInfluence:
    if not attribution.segments or not attribution.scores:
        return MemoryInfluence(0.0, 0.0, 0.0, "no_data")

    if retrieved_labels is None:
        retrieved_labels = {"retrieved", "context", "document", "chunk", "memory"}

    retrieved_total = 0.0
    query_total = 0.0

    for seg, score in zip(attribution.segments, attribution.scores):
        label = seg.label.lower()
        if label == query_label:
            query_total += score
        elif any(rl in label for rl in retrieved_labels):
            retrieved_total += score

    if query_total < 0.001:
        if retrieved_total > 0:
            return MemoryInfluence(float("inf"), retrieved_total, 0.0, "memory_override")
        return MemoryInfluence(0.0, 0.0, 0.0, "no_query_signal")

    influence = retrieved_total / query_total
    risk = "high" if influence > 1.0 else ("low" if influence < 0.3 else "normal")
    return MemoryInfluence(influence, retrieved_total, query_total, risk)


def get_engine(method: str, db: DatabasePool | None = None) -> AttributionEngine:
    if method == "attention" and db:
        return AttentionEngine(db)
    return PerturbationEngine()


async def compute_attribution(
    db: DatabasePool,
    span_id: uuid.UUID,
    method: str = "perturbation",
    max_segments: int = 100,
    blob: BlobStore | None = None,
) -> dict | None:
    """Compute and store one attribution. None means the span does not exist; errors raise."""
    async with _sem:
        texts = await _span_texts(db, blob, span_id)
        if texts is None:
            return None

        engine = get_engine(method, db)
        result = await engine.compute(*texts, max_segments)

        attr_id = uuid.uuid4()
        await db.execute(
            """INSERT INTO attributions (id,span_id,method,input_segments,scores,confidence)
               VALUES ($1,$2,$3,$4,$5,$6)""",
            attr_id,
            span_id,
            result.method,
            orjson.dumps(
                [
                    {
                        "text": s.text,
                        "start": s.start,
                        "end": s.end,
                        "label": s.label,
                        "flags": result.flags,  # no flags column; the UI needs these
                    }
                    for s in result.segments
                ]
            ).decode(),
            orjson.dumps(result.scores).decode(),
            result.confidence,
        )
        log.info(
            "attribution span=%s segs=%d flags=%s", span_id, len(result.segments), result.flags
        )
        return {
            "id": str(attr_id),
            "span_id": str(span_id),
            "method": result.method,
            "confidence": result.confidence,
            "flags": result.flags,
        }
