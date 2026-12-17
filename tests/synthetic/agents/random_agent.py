"""Synthetic agent 5: Picks randomly. No causal signal.

Attribution should show diffuse, low-confidence scores.
Target: <30% peak attribution score.
"""

from __future__ import annotations

import random
from dataclasses import dataclass


@dataclass
class Option:
    text: str
    value: str


class RandomAgent:
    """Non-deterministic: random selection, no causal pattern."""

    def __init__(self, seed: int | None = None) -> None:
        self._rng = random.Random(seed)

    def select(self, options: list[Option]) -> Option | None:
        if not options:
            return None
        return self._rng.choice(options)

    def has_causal_signal(self) -> bool:
        return False
