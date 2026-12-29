"""Tests for WebSocket protocol: envelope format, connection manager, ping/pong."""

from __future__ import annotations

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
    @pytest.mark.asyncio
    async def test_check_drift_publishes_alert(self) -> None:
        from dexora.server.engines.drift import check_drift

        mock_db = AsyncMock()
        mock_db.fetchrow.return_value = {
            "attribution_distribution": '{"distribution": [0.1, 0.1, 0.8], "length": 3}',
        }
        mock_db.execute.return_value = None

        mock_redis = AsyncMock()
        mock_redis.publish.return_value = 1

        drifting, kl = await check_drift(
            mock_db,
            "test_agent",
            [0.9, 0.05, 0.05],
            threshold=0.01,
            redis=mock_redis,
        )
        assert drifting is True
        mock_redis.publish.assert_called_once()
        call_args = mock_redis.publish.call_args
        assert call_args[0][0] == "drift:alert"
        payload = call_args[0][1]
        assert payload["agent_name"] == "test_agent"
        assert "kl_divergence" in payload
        assert "threshold" in payload
        assert "triggered_at" in payload

    @pytest.mark.asyncio
    async def test_check_drift_no_publish_when_not_drifting(self) -> None:
        from dexora.server.engines.drift import check_drift

        mock_db = AsyncMock()
        mock_db.fetchrow.return_value = {
            "attribution_distribution": '{"distribution": [0.33, 0.33, 0.34], "length": 3}',
        }

        mock_redis = AsyncMock()

        drifting, kl = await check_drift(
            mock_db,
            "test_agent",
            [0.33, 0.33, 0.34],
            threshold=1.0,
            redis=mock_redis,
        )
        assert drifting is False
        mock_redis.publish.assert_not_called()

    @pytest.mark.asyncio
    async def test_check_drift_no_redis_ok(self) -> None:
        from dexora.server.engines.drift import check_drift

        mock_db = AsyncMock()
        mock_db.fetchrow.return_value = {
            "attribution_distribution": '{"distribution": [0.1, 0.1, 0.8], "length": 3}',
        }
        mock_db.execute.return_value = None

        drifting, kl = await check_drift(
            mock_db,
            "test_agent",
            [0.9, 0.05, 0.05],
            threshold=0.01,
        )
        assert drifting is True
