"""Synthetic agent 3: Always prefers most recently dated document.

Attribution should weight the date field.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass
class DatedDocument:
    text: str
    date: datetime
    source: str


class RecencyBiasAgent:
    """Deterministic: always picks document with latest date."""

    def select(self, documents: list[DatedDocument]) -> DatedDocument | None:
        if not documents:
            return None
        return max(documents, key=lambda d: d.date)

    def get_causal_field(self) -> str:
        return "date"
