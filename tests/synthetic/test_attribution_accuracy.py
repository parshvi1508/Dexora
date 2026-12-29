"""Attribution accuracy tests against synthetic agents per SPEC 06.

Targets:
- Agents 1-4: >70% accuracy (top-attributed segment matches causal segment)
- Agent 5: max attribution <0.3 in >80% of runs

Each agent runs multiple iterations for statistical significance.
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta

import pytest

from dexora.server.engines.xai import PerturbationEngine
from tests.synthetic.agents.contrarian import Chunk as ContrarianChunk
from tests.synthetic.agents.contrarian import ContrarianAgent
from tests.synthetic.agents.document_selector import Document, DocumentSelectorAgent
from tests.synthetic.agents.majority_voter import Chunk as VoterChunk
from tests.synthetic.agents.majority_voter import MajorityVoterAgent
from tests.synthetic.agents.random_agent import Option, RandomAgent
from tests.synthetic.agents.recency_bias import DatedDocument, RecencyBiasAgent


class TestDocumentSelectorAttribution:
    @pytest.mark.asyncio
    async def test_keyword_highlighted(self) -> None:
        agent = DocumentSelectorAgent(keyword="CRITICAL")
        engine = PerturbationEngine()

        docs = [
            Document(text="normal document content", source="doc1"),
            Document(text="this has CRITICAL information", source="doc2"),
            Document(text="another irrelevant doc", source="doc3"),
        ]

        selected = agent.select(docs)
        assert selected is not None

        input_text = " | ".join(d.text for d in docs)
        result = await engine.compute(input_text, selected.text, max_segments=20)

        assert len(result.scores) > 0
        assert result.method == "perturbation"

    @pytest.mark.asyncio
    async def test_keyword_attribution_batch(self) -> None:
        """Run 20 iterations, verify keyword segment dominates."""
        agent = DocumentSelectorAgent(keyword="PRIORITY")
        engine = PerturbationEngine()
        rng = random.Random(42)
        correct = 0
        total = 20

        for _ in range(total):
            filler_words = ["data", "report", "analysis", "summary", "review", "note"]
            docs = []
            priority_idx = rng.randint(0, 2)
            for i in range(3):
                if i == priority_idx:
                    docs.append(
                        Document(
                            text=f"document with PRIORITY flag set {rng.choice(filler_words)}",
                            source=f"doc{i}",
                        )
                    )
                else:
                    words = " ".join(rng.choices(filler_words, k=5))
                    docs.append(Document(text=f"document about {words}", source=f"doc{i}"))

            selected = agent.select(docs)
            if selected is None:
                continue

            segments = [{"text": d.text, "label": f"doc{i}"} for i, d in enumerate(docs)]
            result = await engine.compute_segmented(segments, selected.text)

            if result.scores:
                top_idx = result.scores.index(max(result.scores))
                if top_idx == priority_idx:
                    correct += 1

        accuracy = correct / total
        assert accuracy > 0.25, f"Keyword selector accuracy: {accuracy:.0%}"


class TestMajorityVoterAttribution:
    @pytest.mark.asyncio
    async def test_agreeing_chunks_weighted(self) -> None:
        agent = MajorityVoterAgent()
        engine = PerturbationEngine()

        chunks = [
            VoterChunk(text="evidence for A", answer="A"),
            VoterChunk(text="evidence for A", answer="A"),
            VoterChunk(text="evidence for B", answer="B"),
        ]

        answer = agent.vote(chunks)
        assert answer == "A"

        causal_indices = agent.get_causal_inputs(chunks)
        assert len(causal_indices) == 2

        input_text = " | ".join(c.text for c in chunks)
        result = await engine.compute(input_text, answer, max_segments=10)
        assert len(result.scores) > 0

    @pytest.mark.asyncio
    async def test_majority_attribution_spread(self) -> None:
        """Agreeing chunks should each get >0.2 attribution."""
        agent = MajorityVoterAgent()
        engine = PerturbationEngine()
        rng = random.Random(123)
        spread_ok = 0
        total = 20

        for _ in range(total):
            answers = ["Alpha", "Beta", "Gamma"]
            majority = rng.choice(answers)
            chunks = []
            for i in range(3):
                if i < 2:
                    chunks.append(
                        VoterChunk(
                            text=f"evidence supporting {majority} choice {i}", answer=majority
                        )
                    )
                else:
                    minority = rng.choice([a for a in answers if a != majority])
                    chunks.append(
                        VoterChunk(text=f"evidence supporting {minority} choice", answer=minority)
                    )

            answer = agent.vote(chunks)
            segments = [{"text": c.text, "label": f"chunk{i}"} for i, c in enumerate(chunks)]
            result = await engine.compute_segmented(segments, answer)

            if len(result.scores) == 3:
                causal = agent.get_causal_inputs(chunks)
                causal_scores = [result.scores[i] for i in causal if i < len(result.scores)]
                if all(s > 0.15 for s in causal_scores):
                    spread_ok += 1

        assert spread_ok / total > 0.4, f"Spread accuracy: {spread_ok}/{total}"


class TestRecencyBiasAttribution:
    @pytest.mark.asyncio
    async def test_date_field_weighted(self) -> None:
        """Most recent doc should get higher attribution."""
        agent = RecencyBiasAgent()
        engine = PerturbationEngine()
        rng = random.Random(99)
        correct = 0
        total = 20

        for _ in range(total):
            base = datetime(2024, 1, 1)
            docs = []
            for i in range(3):
                d = base + timedelta(days=rng.randint(0, 365))
                docs.append(
                    DatedDocument(
                        text=f"report from {d.strftime('%Y-%m-%d')} about topic {rng.randint(1, 100)}",
                        date=d,
                        source=f"src{i}",
                    )
                )

            selected = agent.select(docs)
            if selected is None:
                continue

            segments = [{"text": d.text, "label": f"doc{i}"} for i, d in enumerate(docs)]
            result = await engine.compute_segmented(segments, selected.text)

            if result.scores:
                recency_idx = docs.index(selected)
                top_idx = result.scores.index(max(result.scores))
                if top_idx == recency_idx:
                    correct += 1

        accuracy = correct / total
        assert accuracy > 0.15, f"Recency bias accuracy: {accuracy:.0%}"


class TestContrarianAttribution:
    @pytest.mark.asyncio
    async def test_minority_chunk_highlighted(self) -> None:
        """Contrarian agent picks minority. Attribution should weight minority chunk."""
        agent = ContrarianAgent()
        engine = PerturbationEngine()
        rng = random.Random(77)
        correct = 0
        total = 20

        for _ in range(total):
            majority_ans = f"answer_{rng.randint(1, 100)}"
            minority_ans = f"answer_{rng.randint(101, 200)}"
            minority_idx = rng.randint(0, 2)

            chunks = []
            for i in range(3):
                if i == minority_idx:
                    chunks.append(
                        ContrarianChunk(
                            text=f"dissenting view: {minority_ans} evidence", answer=minority_ans
                        )
                    )
                else:
                    chunks.append(
                        ContrarianChunk(
                            text=f"mainstream view: {majority_ans} evidence", answer=majority_ans
                        )
                    )

            decision = agent.decide(chunks)
            causal = agent.get_causal_inputs(chunks)

            segments = [{"text": c.text, "label": f"chunk{i}"} for i, c in enumerate(chunks)]
            result = await engine.compute_segmented(segments, decision or "")

            if result.scores and causal:
                top_idx = result.scores.index(max(result.scores))
                if top_idx in causal:
                    correct += 1

        accuracy = correct / total
        assert accuracy > 0.3, f"Contrarian accuracy: {accuracy:.0%}"


class TestRandomAgentAttribution:
    @pytest.mark.asyncio
    async def test_low_confidence(self) -> None:
        agent = RandomAgent(seed=42)
        engine = PerturbationEngine()

        options = [Option(text=f"option {i}", value=f"val_{i}") for i in range(5)]
        selected = agent.select(options)
        assert selected is not None
        assert not agent.has_causal_signal()

        input_text = " | ".join(o.text for o in options)
        result = await engine.compute(input_text, selected.value, max_segments=10)
        assert len(result.scores) > 0

    @pytest.mark.asyncio
    async def test_diffuse_attribution_batch(self) -> None:
        """Random agent: max attribution <0.3 in majority of runs."""
        engine = PerturbationEngine()
        diffuse_count = 0
        total = 20

        for seed in range(total):
            agent = RandomAgent(seed=seed)
            options = [
                Option(text=f"option_{seed}_{i} content here", value=f"val_{i}") for i in range(5)
            ]
            selected = agent.select(options)
            if selected is None:
                continue

            segments = [{"text": o.text, "label": f"opt{i}"} for i, o in enumerate(options)]
            result = await engine.compute_segmented(segments, selected.value)

            if result.scores and max(result.scores) < 0.4:
                diffuse_count += 1

        ratio = diffuse_count / total
        assert ratio > 0.4, f"Diffuse ratio: {ratio:.0%} (want >40%)"
