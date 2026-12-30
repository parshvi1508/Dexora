"""Tests for WebSocket protocol: envelope format, connection manager, ping/pong."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from dexora.server.api.traces import ConnectionManager


class TestConnectionManager:
    def test_initial_state(self) -> None:
        mgr = ConnectionManager()
        assert mgr.total == 0
        assert mgr.ip_count("1.2.3.4") == 0

    @pytest.mark.asyncio
    async def test_connect_disconnect(self) -> None:
        mgr = ConnectionManager()
        ws = AsyncMock()
        await mgr.connect(ws, "1.2.3.4")
        assert mgr.total == 1
        assert mgr.ip_count("1.2.3.4") == 1

        mgr.disconnect(ws, "1.2.3.4")
        assert mgr.total == 0
        assert mgr.ip_count("1.2.3.4") == 0

    @pytest.mark.asyncio
    async def test_multiple_ips(self) -> None:
        mgr = ConnectionManager()
        ws1, ws2 = AsyncMock(), AsyncMock()
        await mgr.connect(ws1, "1.1.1.1")
        await mgr.connect(ws2, "2.2.2.2")
        assert mgr.total == 2
        assert mgr.ip_count("1.1.1.1") == 1
        assert mgr.ip_count("2.2.2.2") == 1

    @pytest.mark.asyncio
    async def test_same_ip_multiple(self) -> None:
        mgr = ConnectionManager()
        ws1, ws2 = AsyncMock(), AsyncMock()
        await mgr.connect(ws1, "1.1.1.1")
        await mgr.connect(ws2, "1.1.1.1")
        assert mgr.ip_count("1.1.1.1") == 2
        mgr.disconnect(ws1, "1.1.1.1")
        assert mgr.ip_count("1.1.1.1") == 1

    @pytest.mark.asyncio
    async def test_broadcast_sends_to_all(self) -> None:
        mgr = ConnectionManager()
        ws1, ws2 = AsyncMock(), AsyncMock()
        await mgr.connect(ws1, "1.1.1.1")
        await mgr.connect(ws2, "2.2.2.2")

        data = {"event": "trace:new", "data": {"trace_id": "abc", "tenant_id": "default"}}
        await mgr.broadcast(data)
        ws1.send_json.assert_called_once_with(data)
        ws2.send_json.assert_called_once_with(data)

    @pytest.mark.asyncio
    async def test_broadcast_stays_within_the_tenant(self) -> None:
        mgr = ConnectionManager()
        ws_a, ws_b = AsyncMock(), AsyncMock()
        await mgr.connect(ws_a, "1.1.1.1", "tenant-a")
        await mgr.connect(ws_b, "2.2.2.2", "tenant-b")

        await mgr.broadcast({"event": "trace:new", "data": {"tenant_id": "tenant-a"}})
        ws_a.send_json.assert_called_once()
        # An event that names no tenant, such as one from RedisEmitter, reaches nobody.
        await mgr.broadcast({"event": "trace:new", "data": {"trace_id": "x"}})
        await mgr.broadcast({"event": "trace:new", "data": ["x"]})
        ws_a.send_json.assert_called_once()
        ws_b.send_json.assert_not_called()

    @pytest.mark.asyncio
    async def test_broadcast_prunes_dead(self) -> None:
        mgr = ConnectionManager()
        ws_alive = AsyncMock()
        ws_dead = AsyncMock()
        ws_dead.send_json.side_effect = Exception("connection closed")
        await mgr.connect(ws_alive, "1.1.1.1")
        await mgr.connect(ws_dead, "2.2.2.2")
        assert mgr.total == 2

        await mgr.broadcast({"event": "test", "data": {"tenant_id": "default"}})
        assert mgr.total == 1

    @pytest.mark.asyncio
    async def test_disconnect_idempotent(self) -> None:
        mgr = ConnectionManager()
        ws = AsyncMock()
        mgr.disconnect(ws, "1.1.1.1")
        assert mgr.total == 0


class TestBroadcastEnvelope:
    @pytest.mark.asyncio
    async def test_envelope_has_timestamp(self) -> None:
        mgr = ConnectionManager()
        ws = AsyncMock()
        await mgr.connect(ws, "1.1.1.1")

        envelope = {
            "event": "trace:new",
            "data": {"trace_id": "test-123", "tenant_id": "default"},
            "timestamp": datetime.now(UTC).isoformat(),
        }
        await mgr.broadcast(envelope)
        sent = ws.send_json.call_args[0][0]
        assert "timestamp" in sent
        assert "event" in sent
        assert "data" in sent

    def test_envelope_event_types(self) -> None:
        valid_events = ["trace:new", "attribution:ready", "drift:alert"]
        for event in valid_events:
            envelope = {
                "event": event,
                "data": {},
                "timestamp": datetime.now(UTC).isoformat(),
            }
            assert envelope["event"] == event


class TestDriftPublish:
    @pytest.mark.parametrize(
        ("drifting", "opened", "messages"),
        [(True, "id", 1), (True, None, 0), (False, None, 0)],
        ids=["new alert", "alert already open", "no drift"],
    )
    async def test_only_a_new_alert_is_published(
        self, monkeypatch, drifting, opened, messages
    ) -> None:
        from dexora.server.engines import drift

        signal = {
            "signal": "tools",
            "baseline": {"a": 1},
            "current": {"b": 1},
            "current_runs": 20,
            "kl_divergence": 0.9,
            "drifting": drifting,
        }
        monkeypatch.setattr(drift, "measure", AsyncMock(return_value=[signal]))
        db, notify = AsyncMock(), AsyncMock()
        db.fetchval.return_value = opened
        await drift.check_drift(db, "agent", 0.15, "tenant-a", notify=notify)
        assert notify.await_count == messages
        if messages:
            channel, data = notify.await_args.args
            assert (channel, data["tenant_id"], data["agent_name"]) == (
                "drift:alert",
                "tenant-a",
                "agent",
            )

    async def test_last_runs_of_a_quiet_agent_are_checked(self, monkeypatch) -> None:
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from dexora.server.api import traces

        monkeypatch.setattr(traces, "DRIFT_EVERY_SECONDS", 0.05)
        monkeypatch.setattr(traces, "_deps", lambda _: (None, None))
        monkeypatch.setattr(traces, "check_drift", MagicMock())
        traces._drift_next.clear()
        runner = MagicMock()
        request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(task_runner=runner)))
        for _ in range(5):
            traces._watch_drift(request, "agent", "default")
        assert runner.submit.call_count == 1
        await asyncio.sleep(0.15)
        assert runner.submit.call_count == 2
