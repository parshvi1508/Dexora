"""Synthetic agent 2: Picks answer appearing in 2+ retrieved chunks.

Attribution should spread across agreeing chunks.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass


@dataclass
class Chunk:
    text: str
    answer: str


class MajorityVoterAgent:
    """Deterministic: returns answer that appears most across chunks."""

    def vote(self, chunks: list[Chunk]) -> str | None:
        if not chunks:
            return None
        counts = Counter(c.answer for c in chunks)
        winner, count = counts.most_common(1)[0]
        if count >= 2:
            return winner
        return chunks[0].answer

    def get_causal_inputs(self, chunks: list[Chunk]) -> list[int]:
        if not chunks:
            return []
        counts = Counter(c.answer for c in chunks)
        winner = counts.most_common(1)[0][0]
        return [i for i, c in enumerate(chunks) if c.answer == winner]
