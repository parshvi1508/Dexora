"""Tests for ring buffer failure isolation."""

from dexora.sdk.buffer import RingBuffer


class TestRingBuffer:
    def test_append_and_drain(self) -> None:
        buf = RingBuffer(capacity=4)
        buf.append({"id": 1})
        buf.append({"id": 2})
        assert buf.size == 2
        items = buf.drain()
        assert len(items) == 2
        assert items[0]["id"] == 1
        assert buf.size == 0

    def test_circular_overwrite(self) -> None:
        buf = RingBuffer(capacity=3)
        buf.append({"id": 1})
        buf.append({"id": 2})
        buf.append({"id": 3})
        buf.append({"id": 4})
        assert buf.size == 3
        items = buf.drain()
        assert len(items) == 3
        ids = [i["id"] for i in items]
        assert ids == [2, 3, 4]

    def test_drain_empty(self) -> None:
        buf = RingBuffer(capacity=4)
        assert buf.drain() == []

    def test_capacity_property(self) -> None:
        buf = RingBuffer(capacity=100)
        assert buf.capacity == 100

    def test_overwrite_returns_false(self) -> None:
        buf = RingBuffer(capacity=2)
        assert buf.append({"id": 1}) is True
        assert buf.append({"id": 2}) is True
        assert buf.append({"id": 3}) is False
        assert buf.dropped == 1

    def test_items_stay_until_removed(self) -> None:
        buf = RingBuffer(capacity=3)
        for i in range(3):
            buf.append({"id": i})
        items = buf.snapshot()
        assert buf.size == 3
        buf.remove(items[1][0])
        buf.remove(items[1][0])
        assert [i["id"] for i in buf.drain()] == [0, 2]

    def test_drain_resets_buffer(self) -> None:
        buf = RingBuffer(capacity=2)
        buf.append({"id": 1})
        buf.drain()
        buf.append({"id": 2})
        items = buf.drain()
        assert len(items) == 1
        assert items[0]["id"] == 2
