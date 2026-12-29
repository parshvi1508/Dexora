"""Tests for XAI attribution engine: core + edge cases per SPEC 06."""

import uuid
from unittest.mock import AsyncMock

import orjson
import pytest

from dexora.server.engines import xai
from dexora.server.engines.xai import (
    AttributionOutput,
    PerturbationEngine,
    Segment,
    compute_attribution,
    compute_memory_influence,
)


class TestPerturbationEngine:
    @pytest.mark.asyncio
    async def test_empty_input(self) -> None:
        engine = PerturbationEngine()
        result = await engine.compute("", "output")
        assert result.segments == []
        assert result.scores == []
        assert result.confidence is None

    @pytest.mark.asyncio
    async def test_single_word(self) -> None:
        engine = PerturbationEngine()
        result = await engine.compute("hello", "world")
        assert len(result.segments) == 1
        assert result.segments[0].text == "hello"

    @pytest.mark.asyncio
    async def test_multiple_segments(self) -> None:
        engine = PerturbationEngine()
        result = await engine.compute("the quick brown fox", "jumped")
        assert len(result.segments) == 4
        assert len(result.scores) == 4

    @pytest.mark.asyncio
    async def test_scores_normalized(self) -> None:
        engine = PerturbationEngine()
        result = await engine.compute("the quick brown fox jumps", "over the lazy dog")
        total = sum(result.scores)
        assert abs(total - 1.0) < 0.01 or total == 0.0

    @pytest.mark.asyncio
    async def test_max_segments_limit(self) -> None:
        engine = PerturbationEngine()
        long_text = " ".join(f"word{i}" for i in range(200))
        result = await engine.compute(long_text, "output", max_segments=10)
        assert len(result.segments) <= 10

    @pytest.mark.asyncio
    async def test_method_field(self) -> None:
        engine = PerturbationEngine()
        result = await engine.compute("test input", "test output")
        assert result.method == "perturbation"

    @pytest.mark.asyncio
    async def test_confidence_is_not_claimed(self) -> None:
        engine = PerturbationEngine()
        result = await engine.compute("hello world foo bar", "output text")
        assert result.confidence is None


class TestEdgeCases:
    @pytest.mark.asyncio
    async def test_empty_output_no_signal(self) -> None:
        engine = PerturbationEngine()
        result = await engine.compute("some input text", "")
        assert all(s == 0.0 for s in result.scores)
        assert "no_signal" in result.flags

    @pytest.mark.asyncio
    async def test_zero_segments(self) -> None:
        engine = PerturbationEngine()
        result = await engine.compute("", "output")
        assert result.segments == []
        assert result.scores == []
        assert result.confidence is None

    @pytest.mark.asyncio
    async def test_identical_segments_deduplication(self) -> None:
        engine = PerturbationEngine()
        result = await engine.compute("word word word different", "test output", max_segments=10)
        assert len(result.scores) > 0

    @pytest.mark.asyncio
    async def test_very_long_prompt_chunking(self) -> None:
        engine = PerturbationEngine()
        long_text = " ".join(f"segment{i}" for i in range(500))
        result = await engine.compute(long_text, "output", max_segments=20)
        assert len(result.segments) <= 20
        assert len(result.scores) == len(result.segments)

    @pytest.mark.asyncio
    async def test_skip_short_segments(self) -> None:
        engine = PerturbationEngine()
        short = "hi"
        long = " ".join(f"word{i}" for i in range(15))
        text = f"{short} {long}"
        result = await engine.compute(text, "output here", max_segments=50, skip_short=True)
        assert len(result.scores) > 0

    @pytest.mark.asyncio
    async def test_early_exit_flag(self) -> None:
        engine = PerturbationEngine()
        result = await engine.compute(
            "completely_unique_dominant_text other",
            "completely_unique_dominant_text",
            max_segments=50,
            early_exit=True,
        )
        assert result.method == "perturbation"

    @pytest.mark.asyncio
    async def test_all_scores_equal_diffuse(self) -> None:
        engine = PerturbationEngine()
        result = await engine.compute(
            "aaa bbb ccc ddd eee fff ggg hhh iii jjj",
            "zzz",
            max_segments=50,
            skip_short=False,
            early_exit=False,
        )
        if max(result.scores, default=1.0) < 0.3:
            assert "diffuse_attribution" in result.flags

    @pytest.mark.asyncio
    async def test_flags_field_exists(self) -> None:
        engine = PerturbationEngine()
        result = await engine.compute("test", "out")
        assert isinstance(result.flags, list)


class TestSegmentedCompute:
    @pytest.mark.asyncio
    async def test_segmented_basic(self) -> None:
        engine = PerturbationEngine()
        segments = [
            {"text": "You are a helpful assistant", "label": "system_prompt"},
            {"text": "What is the capital of France?", "label": "user_query"},
            {"text": "France is in Europe with capital Paris", "label": "retrieved"},
        ]
        result = await engine.compute_segmented(segments, "Paris")
        assert len(result.segments) == 3
        assert len(result.scores) == 3
        assert abs(sum(result.scores) - 1.0) < 0.01 or sum(result.scores) == 0.0

    @pytest.mark.asyncio
    async def test_segmented_empty(self) -> None:
        engine = PerturbationEngine()
        result = await engine.compute_segmented([], "output")
        assert result.segments == []

    @pytest.mark.asyncio
    async def test_segmented_no_output(self) -> None:
        engine = PerturbationEngine()
        segments = [{"text": "hello", "label": "query"}]
        result = await engine.compute_segmented(segments, "")
        assert "no_signal" in result.flags

    @pytest.mark.asyncio
    async def test_segmented_labels_preserved(self) -> None:
        engine = PerturbationEngine()
        segments = [
            {"text": "system prompt here", "label": "system"},
            {"text": "user query here", "label": "user_query"},
        ]
        result = await engine.compute_segmented(segments, "response")
        assert result.segments[0].label == "system"
        assert result.segments[1].label == "user_query"


class TestAveragedCompute:
    @pytest.mark.asyncio
    async def test_averaged_basic(self) -> None:
        engine = PerturbationEngine()
        result = await engine.compute_averaged("hello world test", "output", runs=3)
        assert "averaged" in result.flags
        assert "runs=3" in result.flags
        assert len(result.scores) > 0

    @pytest.mark.asyncio
    async def test_averaged_empty(self) -> None:
        engine = PerturbationEngine()
        result = await engine.compute_averaged("", "output", runs=2)
        assert result.segments == []


class TestMemoryInfluence:
    def test_normal_influence(self) -> None:
        segs = [
            Segment("query text", 0, 10, "user_query"),
            Segment("retrieved doc 1", 11, 25, "retrieved"),
            Segment("other context", 26, 40, "system"),
        ]
        attr = AttributionOutput(segs, [0.4, 0.3, 0.3], 0.8, "perturbation")
        mi = compute_memory_influence(attr)
        assert mi.risk_level == "normal"
        assert 0.3 <= mi.score <= 1.0

    def test_high_memory_override(self) -> None:
        segs = [
            Segment("query", 0, 5, "user_query"),
            Segment("retrieved chunk A", 6, 20, "retrieved"),
            Segment("retrieved chunk B", 21, 35, "retrieved"),
        ]
        attr = AttributionOutput(segs, [0.1, 0.5, 0.4], 0.9, "perturbation")
        mi = compute_memory_influence(attr)
        assert mi.score > 1.0
        assert mi.risk_level == "high"

    def test_low_memory_influence(self) -> None:
        segs = [
            Segment("user query important", 0, 20, "user_query"),
            Segment("some context", 21, 33, "context"),
        ]
        attr = AttributionOutput(segs, [0.9, 0.1], 0.95, "perturbation")
        mi = compute_memory_influence(attr)
        assert mi.score < 0.3
        assert mi.risk_level == "low"

    def test_no_query_signal(self) -> None:
        segs = [
            Segment("chunk A", 0, 7, "retrieved"),
            Segment("chunk B", 8, 15, "retrieved"),
        ]
        attr = AttributionOutput(segs, [0.5, 0.5], 0.5, "perturbation")
        mi = compute_memory_influence(attr)
        assert mi.risk_level == "memory_override"

    def test_empty_attribution(self) -> None:
        attr = AttributionOutput([], [], 0.0, "perturbation")
        mi = compute_memory_influence(attr)
        assert mi.risk_level == "no_data"
        assert mi.score == 0.0

    def test_custom_labels(self) -> None:
        segs = [
            Segment("question", 0, 8, "user_query"),
            Segment("rag doc", 9, 16, "rag_document"),
        ]
        attr = AttributionOutput(segs, [0.4, 0.6], 0.7, "perturbation")
        mi = compute_memory_influence(attr, retrieved_labels={"rag_document"})
        assert mi.score > 1.0


class FakeLLM:
    """Answers with the output unchanged unless told to fail."""

    available = True

    def __init__(self, fail_calls=()) -> None:
        self.calls, self.fail_calls = [], fail_calls

    async def generate(self, prompt: str) -> str:
        self.calls.append(prompt)
        if len(self.calls) in self.fail_calls:
            raise RuntimeError("boom")
        return "different" if "[MASKED] tail" in prompt else "same output"


class TestLLMQuality:
    TEXT = " ".join(f"w{i}" for i in range(80)) + " tail"

    async def test_call_cap_and_coverage(self, monkeypatch) -> None:
        llm = FakeLLM()
        monkeypatch.setattr(xai, "_llm", llm)
        result = await PerturbationEngine().compute(self.TEXT, "same output")
        assert len(llm.calls) == len(result.segments) == xai.MAX_SEGMENTS
        assert " ".join(s.text for s in result.segments) == self.TEXT
        assert all(self.TEXT[s.start : s.end] == s.text for s in result.segments)
        assert "llm_failed" not in result.flags

    async def test_averaged_shares_the_cap(self, monkeypatch) -> None:
        llm = FakeLLM()
        monkeypatch.setattr(xai, "_llm", llm)
        await PerturbationEngine().compute_averaged(self.TEXT, "same output", runs=3)
        assert len(llm.calls) == xai.MAX_SEGMENTS

    async def test_all_calls_failed(self, monkeypatch) -> None:
        monkeypatch.setattr(xai, "_llm", FakeLLM(fail_calls=range(100)))
        result = await PerturbationEngine().compute(self.TEXT, "same output")
        assert "llm_failed" in result.flags
        assert result.confidence is None

    async def test_partial_failure(self, monkeypatch) -> None:
        monkeypatch.setattr(xai, "_llm", FakeLLM(fail_calls=(1, 3)))
        result = await PerturbationEngine().compute(self.TEXT, "same output")
        assert "llm_partial_failure" in result.flags
        assert "llm_failed" not in result.flags
        assert result.scores[0] == 0.0  # not filled in with a text-diff score

    async def test_no_key_is_flagged(self) -> None:
        result = await PerturbationEngine().compute_segmented([{"text": "a b"}], "out")
        assert ("fallback_no_llm_key" in result.flags) is not xai._llm.available


class TestComputeAttribution:
    async def test_errors_reach_the_caller(self) -> None:
        db = AsyncMock()
        db.fetchrow.side_effect = RuntimeError("db down")
        with pytest.raises(RuntimeError, match="db down"):
            await compute_attribution(db, uuid.uuid4())

    async def test_missing_span(self) -> None:
        db = AsyncMock()
        db.fetchrow.return_value = None
        assert await compute_attribution(db, uuid.uuid4()) is None

    async def test_quality_is_stored(self, monkeypatch) -> None:
        monkeypatch.setattr(xai, "_llm", FakeLLM(fail_calls=range(100)))
        db = AsyncMock()
        db.fetchrow.return_value = {"input_data": '{"q": "a b c"}', "output_data": '"out"'}
        result = await compute_attribution(db, uuid.uuid4())
        assert "llm_failed" in result["flags"]
        args = db.execute.call_args.args
        assert "llm_failed" in orjson.loads(args[4])[0]["flags"]
        assert args[6] is None
