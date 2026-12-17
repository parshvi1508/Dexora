"""Thread-safe ring buffer. Fixed-size, circular overwrite when full."""

from __future__ import annotations

import threading
from typing import Any


class RingBuffer:
    __slots__ = ("_cap", "_buf", "_wi", "_count", "_lock")

    def __init__(self, capacity: int = 1024) -> None:
        self._cap = capacity
        self._buf: list[dict[str, Any] | None] = [None] * capacity
        self._wi = 0
        self._count = 0
        self._lock = threading.Lock()

    @property
    def size(self) -> int:
        with self._lock:
            return self._count

    @property
    def capacity(self) -> int:
        return self._cap

    def append(self, item: dict[str, Any]) -> bool:
        with self._lock:
            overwritten = self._count == self._cap and self._buf[self._wi] is not None
            self._buf[self._wi] = item
            self._wi = (self._wi + 1) % self._cap
            if self._count < self._cap:
                self._count += 1
            return not overwritten

    def drain(self) -> list[dict[str, Any]]:
        with self._lock:
            if self._count == 0:
                return []
            if self._count < self._cap:
                items = [x for x in self._buf[:self._wi] if x is not None]
            else:
                items = []
                for i in range(self._cap):
                    v = self._buf[(self._wi + i) % self._cap]
                    if v is not None:
                        items.append(v)
            self._buf = [None] * self._cap
            self._wi = 0
            self._count = 0
            return items
