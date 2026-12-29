"""Shared fakes for SDK tests."""

from __future__ import annotations

import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from dexora.sdk.core import DexoraClient
from dexora.sdk.emitter import Emitter


class FakeEmitter(Emitter):
    """Records what arrives. Trace ids in `fail` are refused."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []
        self.fail: set[str] = set()
        self.closed = 0

    async def emit(self, payload: dict[str, Any]) -> bool:
        if payload["id"] in self.fail:
            return False
        self.sent.append(copy.deepcopy(dict(payload)))
        return True

    async def emit_batch(self, payloads: list[dict[str, Any]]) -> int:
        return sum([await self.emit(p) for p in payloads])

    async def close(self) -> None:
        self.closed += 1


def fake_client(**kwargs: Any) -> tuple[DexoraClient, FakeEmitter]:
    """A client that sends only on an explicit flush."""
    emitter = FakeEmitter()
    options = {"flush_interval": 60, "flush_threshold": 1000, "agent_name": "test"}
    return DexoraClient(emitter=emitter, **{**options, **kwargs}), emitter


def by_type(trace: dict[str, Any], span_type: str) -> list[dict[str, Any]]:
    return [s for s in trace["spans"] if s["span_type"] == span_type]


def roots(trace: dict[str, Any]) -> list[dict[str, Any]]:
    return [s for s in trace["spans"] if s["parent_span_id"] is None]


class IngestServer:
    """Local ingest endpoint. `respond(trace)` gives (status, headers, body)."""

    def __init__(self, respond: Any = None) -> None:
        self.received: list[dict[str, Any]] = []
        self.keys: list[str | None] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                outer.received.append(body)
                outer.keys.append(self.headers.get("x-api-key"))
                status, headers, reply = respond(body) if respond else (201, {}, {})
                data = json.dumps(reply).encode()
                self.send_response(status)
                for k, v in {**headers, "content-length": str(len(data))}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args: Any) -> None:
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._server.handle_error = lambda *args: None  # clients may vanish, that is the test
        self.url = f"http://127.0.0.1:{self._server.server_port}"
        threading.Thread(target=self._server.serve_forever, args=(0.02,), daemon=True).start()

    def __enter__(self) -> IngestServer:
        return self

    def __exit__(self, *exc: Any) -> None:
        self._server.shutdown()
        self._server.server_close()
