"""Thread-safe bounded buffer. When full, the oldest item is dropped and counted."""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any


class RingBuffer:
    __slots__ = ("_cap", "_items", "_seq", "_dropped", "_lock")

    def __init__(self, capacity: int = 1024) -> None:
        self._cap = max(1, capacity)
        self._items: OrderedDict[int, dict[str, Any]] = OrderedDict()
        self._seq = 0
        self._dropped = 0
        self._lock = threading.Lock()

    @property
    def size(self) -> int:
        with self._lock:
            return len(self._items)

    @property
    def capacity(self) -> int:
        return self._cap

    @property
    def dropped(self) -> int:
        """Items lost because the buffer was full."""
        return self._dropped

    def append(self, item: dict[str, Any]) -> bool:
        """Add an item. Returns False when the oldest one had to be dropped for it."""
        with self._lock:
            full = len(self._items) >= self._cap
            if full:
                self._items.popitem(last=False)
                self._dropped += 1
            self._items[self._seq] = item
            self._seq += 1
            return not full

    def snapshot(self) -> list[tuple[int, dict[str, Any]]]:
        """(key, item) pairs, oldest first. Items stay buffered until `remove(key)`."""
        with self._lock:
            return list(self._items.items())

    def remove(self, key: int) -> None:
        with self._lock:
            self._items.pop(key, None)

    def drain(self) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._items.values())
            self._items.clear()
            return items
