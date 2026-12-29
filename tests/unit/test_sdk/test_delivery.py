"""Delivery: background thread, exit flush, retry and permanent failures."""

from __future__ import annotations

import asyncio
import logging
import subprocess
import sys
import threading
import time

import pytest

from dexora.sdk import delivery
from dexora.sdk.core import DexoraClient
from tests.unit.test_sdk.helpers import IngestServer, fake_client


def _wait(condition, timeout: float = 5.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


def _run(code: str, url: str) -> tuple[subprocess.CompletedProcess, float]:
    started = time.monotonic()
    proc = subprocess.run(
        [sys.executable, "-c", code, url], capture_output=True, text=True, timeout=30
    )
    return proc, time.monotonic() - started


SCRIPT_HEAD = """
import asyncio, sys, time
import dexora.sdk as d
d.init(endpoint=sys.argv[1], agent_name="script")
"""


class TestProcesses:
    def test_asyncio_run_script_delivers_everything(self) -> None:
        code = SCRIPT_HEAD + (
            "@d.trace()\nasync def f(i): return i\n"
            "async def main():\n    for i in range(25): await f(i)\n"
            "asyncio.run(main())\n"
        )
        with IngestServer() as server:
            proc, _ = _run(code, server.url)
            assert proc.returncode == 0, proc.stderr
            assert len({t["id"] for t in server.received}) == len(server.received) == 25

    def test_long_lived_sync_process_delivers_before_exit(self) -> None:
        code = SCRIPT_HEAD + (
            "@d.trace()\ndef f(): return 1\nf()\n"
            "deadline = time.time() + 8\n"
            "while d.get_client().buffer.size and time.time() < deadline: time.sleep(0.02)\n"
            "print('left', d.get_client().buffer.size, flush=True)\n"
            "import os; os._exit(0)\n"  # no atexit: only the thread can have sent it
        )
        with IngestServer() as server:
            proc, _ = _run(code, server.url)
            assert "left 0" in proc.stdout, proc.stderr
            assert len(server.received) == 1

    def test_unreachable_server_does_not_hang_exit(self) -> None:
        code = SCRIPT_HEAD + "@d.trace()\ndef f(): return 1\nfor _ in range(50): f()\n"
        proc, seconds = _run(code, "http://10.255.255.1:9")  # not routable: connects time out
        assert proc.returncode == 0
        assert seconds < delivery.EXIT_TIMEOUT + 5
        assert "50 trace(s) not delivered" in proc.stderr


class TestThread:
    def test_interval_flush_from_sync_code(self) -> None:
        client, emitter = fake_client(flush_interval=0.05)
        client.end_trace(client.start_trace())
        assert _wait(lambda: len(emitter.sent) == 1)
        client.shutdown()

    def test_threshold_flush_does_not_wait_for_interval(self) -> None:
        client, emitter = fake_client(flush_threshold=3)
        for _ in range(3):
            client.end_trace(client.start_trace())
        assert _wait(lambda: len(emitter.sent) == 3)
        client.shutdown()

    def test_slow_emitter_does_not_block_host(self) -> None:
        client, emitter = fake_client(flush_threshold=1)
        original = emitter.emit

        async def slow(payload):
            await asyncio.sleep(0.3)
            return await original(payload)

        emitter.emit = slow
        started = time.monotonic()
        for _ in range(5):
            client.end_trace(client.start_trace())
        assert time.monotonic() - started < 0.2
        assert client.shutdown(5)
        assert len(emitter.sent) == 5

    async def test_public_async_methods(self) -> None:
        client, emitter = fake_client()
        client.end_trace(client.start_trace())
        await client.flush()
        assert len(emitter.sent) == 1
        client.end_trace(client.start_trace())
        await client.close()
        assert len(emitter.sent) == 2
        assert emitter.closed == 1

    def test_usable_after_shutdown(self) -> None:
        client, emitter = fake_client()
        client.shutdown()
        client.end_trace(client.start_trace())
        assert client.flush_sync()
        assert len(emitter.sent) == 1
        client.shutdown()

    def test_state_after_fork(self) -> None:
        client, emitter = fake_client()
        client.shutdown()
        parent_thread = client._worker._thread = threading.Thread()  # dead in the child
        client.buffer.append({"id": "parent"})
        client._worker.after_fork()
        assert client.buffer.size == 0  # the parent sends its own traces
        client.end_trace(client.start_trace())
        assert client._worker._thread not in (None, parent_thread)
        assert client.flush_sync()
        assert len(emitter.sent) == 1
        client.shutdown()


class TestRetry:
    def test_only_the_failed_trace_is_retried(self) -> None:
        client, emitter = fake_client()
        a, b, c = (client.start_trace() for _ in range(3))
        for tid in (a, b, c):
            client.end_trace(tid)
        emitter.fail = {a}
        assert client.flush_sync() is False
        assert [t["id"] for t in emitter.sent] == [b, c]
        emitter.fail = set()
        assert client.flush_sync() is True
        assert [t["id"] for t in emitter.sent] == [b, c, a]
        client.shutdown()

    @pytest.mark.parametrize("status", [408, 429, 500, 503])
    def test_retryable_status(self, status: int) -> None:
        replies = [(status, {}, {}), (201, {}, {})]
        with IngestServer(lambda t: replies.pop(0)) as server:
            client = DexoraClient(server.url, flush_interval=60)
            client.end_trace(client.start_trace())
            assert client.flush_sync() is False
            assert client.flush_sync() is True
            assert len(server.received) == 2
            client.shutdown()

    def test_retry_after_is_honoured(self) -> None:
        with IngestServer(lambda t: (429, {"retry-after": "7"}, {})) as server:
            client = DexoraClient(server.url, flush_interval=60)
            client.end_trace(client.start_trace())
            client.flush_sync()
            assert 5 < client._worker._backoff_until - time.monotonic() <= 7
            started = time.monotonic()
            client.shutdown(1)  # must not sit out the seven seconds
            assert time.monotonic() - started < 2

    def test_rejected_key_drops_with_one_clear_warning(self, caplog) -> None:
        reply = {"error": {"code": "UNAUTHORIZED", "message": "Invalid API key"}}
        with IngestServer(lambda t: (401, {}, reply)) as server:
            client = DexoraClient(server.url, api_key="k", flush_interval=60)
            for _ in range(5):
                client.end_trace(client.start_trace())
            with caplog.at_level(logging.WARNING, "dexora"):
                assert client.flush_sync() is True
            assert len(server.received) == 5
            assert server.keys[0] == "k"
            client.shutdown()
        assert len(caplog.records) == 1
        for part in ("401", "Invalid API key", "Check the API key"):
            assert part in caplog.text
        assert client.dropped == 5

    def test_poison_trace_is_given_up_and_blocks_nothing(self) -> None:
        client, emitter = fake_client()
        poison = [client.start_trace() for _ in range(delivery.MAX_ROW_FAILURES)]
        emitter.fail = set(poison)
        for tid in poison:
            client.end_trace(tid)
        client.flush_sync()
        for _ in range(delivery.MAX_STRIKES):
            client.end_trace(client.start_trace())
            client.flush_sync()
        assert len(emitter.sent) == delivery.MAX_STRIKES
        assert client.buffer.size == 0
        client.shutdown()

    def test_outage_keeps_traces_within_capacity(self) -> None:
        client, emitter = fake_client(buffer_size=4)
        tids = [client.start_trace() for _ in range(6)]
        emitter.fail = set(tids)
        for tid in tids:
            client.end_trace(tid)
            client.flush_sync()
        assert client.buffer.size == 4
        assert client.dropped == 2
        emitter.fail = set()
        assert client.flush_sync()
        assert {t["id"] for t in emitter.sent} == set(tids[2:])
        client.shutdown()
