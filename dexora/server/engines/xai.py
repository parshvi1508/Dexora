"""XAI Attribution Engine. Strategy pattern: perturbation + attention paths.
Semaphore-bounded concurrent computation per SPEC 02/06.

Perturbation: mask-each-segment, re-run LLM, compare outputs via SequenceMatcher.
Optimizations: concurrent via asyncio.gather, skip <10-token segments, early exit.
Memory influence: RAG-specific metric (retrieved_chunks / user_query attribution ratio).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from difflib import SequenceMatcher

import orjson

from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool
from dexora.server.engines.llm_client import BaseLLMClient, create_client

log = logging.getLogger(__name__)
_sem = asyncio.Semaphore(settings.xai_max_concurrent)

MIN_SEGMENT_TOKENS = 10
EARLY_EXIT_THRESHOLD = 0.9
NON_DETERMINISTIC_RUNS = 3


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
    confidence: float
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
            return AttributionOutput([], [], 0.0, "perturbation")

        if not output_text:
            segs = self._segment(input_text, max_segments)
            return AttributionOutput(
                segs, [0.0] * len(segs), 0.0, "perturbation", ["no_signal"]
            )

        segs = self._segment(input_text, max_segments)
        if not segs:
            return AttributionOutput([], [], 0.0, "perturbation")

        if skip_short:
            active = [(i, s) for i, s in enumerate(segs) if len(s.text.split()) >= MIN_SEGMENT_TOKENS]
            skipped = [(i, s) for i, s in enumerate(segs) if len(s.text.split()) < MIN_SEGMENT_TOKENS]
        else:
            active = list(enumerate(segs))
            skipped = []

        if not active:
            active = list(enumerate(segs))
            skipped = []

        scores = [0.0] * len(segs)
        flags: list[str] = []

        if not _llm.available:
            flags.append("fallback_no_llm_key")

        if early_exit and len(active) > 1:
            first_idx, first_seg = active[0]
            first_score = await self._compute_single_delta(
                input_text, output_text, first_seg
            )
            scores[first_idx] = first_score
            if first_score > EARLY_EXIT_THRESHOLD:
                total = first_score
                if total > 0:
                    scores = [s / total for s in scores]
                flags.append("early_exit")
                return AttributionOutput(
                    segs, scores, self._confidence(scores), "perturbation", flags
                )
            remaining = active[1:]
        else:
            remaining = active

        results = await asyncio.gather(
            *(
                self._compute_single_delta(input_text, output_text, seg)
                for _, seg in remaining
            )
        )
        for (idx, _), score in zip(remaining, results):
            scores[idx] = score

        for idx, _ in skipped:
            scores[idx] = 0.0

        self._deduplicate_scores(segs, scores)

        total = sum(scores)
        if total > 0:
            scores = [s / total for s in scores]

        if self._is_diffuse(scores):
            flags.append("diffuse_attribution")

        return AttributionOutput(
            segs, scores, self._confidence(scores), "perturbation", flags
        )

    async def compute_segmented(
        self,
        segments: list[dict],
        output_text: str,
    ) -> AttributionOutput:
        """Compute attribution on pre-segmented input (system prompt, query, docs, etc.)."""
        if not segments or not output_text:
            return AttributionOutput([], [], 0.0, "perturbation", ["no_signal"] if not output_text else [])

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

        results = await asyncio.gather(
            *(self._compute_single_delta(full_input, output_text, seg) for seg in segs)
        )
        scores = list(results)

        total = sum(scores)
        if total > 0:
            scores = [s / total for s in scores]

        flags: list[str] = []
        if self._is_diffuse(scores):
            flags.append("diffuse_attribution")

        return AttributionOutput(
            segs, scores, self._confidence(scores), "perturbation", flags
        )

    async def compute_averaged(
        self,
        input_text: str,
        output_text: str,
        runs: int = NON_DETERMINISTIC_RUNS,
        max_segments: int = 100,
    ) -> AttributionOutput:
        """Run perturbation N times and average scores (non-deterministic models)."""
        all_results = await asyncio.gather(
            *(self.compute(input_text, output_text, max_segments, skip_short=False, early_exit=False) for _ in range(runs))
        )

        if not all_results or not all_results[0].segments:
            return AttributionOutput([], [], 0.0, "perturbation", ["averaged"])

        n = len(all_results[0].scores)
        avg_scores = [
            sum(r.scores[i] if i < len(r.scores) else 0.0 for r in all_results) / runs
            for i in range(n)
        ]

        total = sum(avg_scores)
        if total > 0:
            avg_scores = [s / total for s in avg_scores]

        flags = ["averaged", f"runs={runs}"]
        if self._is_diffuse(avg_scores):
            flags.append("diffuse_attribution")

        return AttributionOutput(
            all_results[0].segments, avg_scores,
            self._confidence(avg_scores), "perturbation", flags,
        )

    async def _compute_single_delta(
        self, full_input: str, output_text: str, seg: Segment
    ) -> float:
        masked = full_input[: seg.start] + "[MASKED]" + full_input[seg.end :]
        if _llm.available:
            try:
                masked_output = await _llm.generate(masked)
                return 1.0 - _text_similarity(output_text, masked_output)
            except Exception:
                log.warning("LLM call failed for perturbation, using text fallback")
        return _text_delta_fallback(output_text, masked)

    def _segment(self, text: str, mx: int) -> list[Segment]:
        words = text.split()
        if not words:
            return []
        if len(words) <= mx:
            segs, pos = [], 0
            for w in words:
                try:
                    start = text.index(w, pos)
                except ValueError:
                    start = pos
                segs.append(Segment(w, start, min(start + len(w), len(text))))
                pos = start + len(w)
            return segs

        chunk = max(1, len(words) // mx)
        segs, pos = [], 0
        for i in range(0, len(words), chunk):
            cw = words[i : i + chunk]
            ct = " ".join(cw)
            try:
                start = text.index(cw[0], pos)
            except ValueError:
                start = pos
            segs.append(Segment(ct, start, min(start + len(ct), len(text))))
            pos = start + len(ct)
            if len(segs) >= mx:
                break
        return segs

    def _confidence(self, scores: list[float]) -> float:
        if not scores:
            return 0.0
        mx = max(scores)
        avg = sum(scores) / len(scores)
        return min(1.0, mx / max(avg, 0.001)) if avg else 0.0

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
) -> dict | None:
    """Counterfactual replay: remove a specific segment, re-run LLM, return delta."""
    if not _llm.available:
        return {"error": "XAI_LLM_API_KEY not configured"}
    try:
        row = await db.fetchrow(
            "SELECT input_data,output_data FROM spans WHERE id=$1", span_id
        )
        if not row:
            return None

        input_text = _load_field(row["input_data"])
        original_output = _load_field(row["output_data"])

        engine = PerturbationEngine()
        segs = engine._segment(input_text, settings.xai_max_segments)
        if remove_segment_index < 0 or remove_segment_index >= len(segs):
            return {"error": f"segment index {remove_segment_index} out of range (0-{len(segs) - 1})"}

        seg = segs[remove_segment_index]
        counterfactual_input = input_text[: seg.start] + input_text[seg.end :]
        counterfactual_output = await _llm.generate(counterfactual_input)

        similarity = _text_similarity(original_output, counterfactual_output)
        return {
            "span_id": str(span_id),
            "removed_segment": {"text": seg.text, "index": remove_segment_index, "label": seg.label},
            "original_output": original_output[:500],
            "counterfactual_output": counterfactual_output[:500],
            "similarity": round(similarity, 4),
            "impact": round(1.0 - similarity, 4),
        }
    except Exception as exc:
        log.error("counterfactual failed span=%s: %s", span_id, exc)
        return {"error": str(exc)}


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
) -> dict | None:
    try:
        async with _sem:
            row = await db.fetchrow(
                "SELECT input_data,output_data FROM spans WHERE id=$1", span_id
            )
            if not row:
                return None

            engine = get_engine(method, db)
            result = await engine.compute(
                _load_field(row["input_data"]), _load_field(row["output_data"]), max_segments
            )

            attr_id = uuid.uuid4()
            await db.execute(
                "INSERT INTO attributions (id,span_id,method,input_segments,scores,confidence) VALUES ($1,$2,$3,$4,$5,$6)",
                attr_id,
                span_id,
                result.method,
                orjson.dumps(
                    [{"text": s.text, "start": s.start, "end": s.end, "label": s.label} for s in result.segments]
                ).decode(),
                orjson.dumps(result.scores).decode(),
                result.confidence,
            )
            log.info("attribution span=%s segs=%d conf=%.2f flags=%s", span_id, len(result.segments), result.confidence, result.flags)
            return {
                "id": str(attr_id),
                "span_id": str(span_id),
                "method": result.method,
                "flags": result.flags,
            }
    except Exception as exc:
        log.error("attribution computation failed for span=%s: %s", span_id, exc)
        return None
