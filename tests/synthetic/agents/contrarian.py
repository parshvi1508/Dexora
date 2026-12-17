"""Synthetic agent 4: Always picks answer contradicting the majority.

Attribution should highlight the minority chunk.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass


@dataclass
class Chunk:
    text: str
    answer: str


class ContrarianAgent:
    """Deterministic: returns answer that contradicts majority."""

    def decide(self, chunks: list[Chunk]) -> str | None:
        if not chunks:
            return None
        counts = Counter(c.answer for c in chunks)
        if len(counts) < 2:
            return chunks[0].answer
        majority = counts.most_common(1)[0][0]
        for c in chunks:
            if c.answer != majority:
                return c.answer
        return chunks[0].answer

    def get_causal_inputs(self, chunks: list[Chunk]) -> list[int]:
        if not chunks:
            return []
        counts = Counter(c.answer for c in chunks)
        if len(counts) < 2:
            return [0]
        majority = counts.most_common(1)[0][0]
        return [i for i, c in enumerate(chunks) if c.answer != majority]
