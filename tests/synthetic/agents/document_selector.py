"""Synthetic agent 1: Always picks document containing specific keyword.

Attribution should highlight that keyword.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Document:
    text: str
    source: str


class DocumentSelectorAgent:
    """Deterministic: always selects document containing the target keyword."""

    def __init__(self, keyword: str = "CRITICAL") -> None:
        self.keyword = keyword

    def select(self, documents: list[Document]) -> Document | None:
        for doc in documents:
            if self.keyword in doc.text:
                return doc
        return documents[0] if documents else None

    def get_causal_input(self) -> str:
        return self.keyword
