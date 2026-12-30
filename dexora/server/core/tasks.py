"""Async task runner with retry. Replaces Celery."""

from __future__ import annotations

import asyncio
import functools
import logging
import uuid
from collections.abc import Callable, Coroutine
from typing import Any

from dexora.server.core.config import settings

log = logging.getLogger(__name__)

MAX_TASK_RECORDS = 1000


class TaskRunner:
    __slots__ = ("_tasks", "slots")

    def __init__(self) -> None:
        self._tasks: dict[str, dict] = {}
        self.slots = asyncio.Semaphore(settings.pipeline_max_concurrent)

    @property
    def active_count(self) -> int:
        return sum(1 for t in self._tasks.values() if t["status"] == "running")

    def running(self, prefix: str) -> int:
        """How many running tasks have a name that starts like this."""
        return sum(
            t["status"] == "running" and t["name"].startswith(prefix) for t in self._tasks.values()
        )

    def submit(self, name: str, coro: Coroutine) -> str:
        tid = uuid.uuid4().hex[:12]
        rec: dict[str, Any] = {
            "id": tid,
            "name": name,
            "status": "running",
            "error": None,
            "handle": None,
        }

        async def _run() -> None:
            try:
                await coro
                rec["status"] = "completed"
            except Exception as exc:
                rec["status"] = "failed"
                rec["error"] = str(exc)
                log.error("task %s failed: %s", tid, exc)

        rec["handle"] = asyncio.create_task(_run())
        self._tasks[tid] = rec
        if len(self._tasks) > MAX_TASK_RECORDS:  # forget the oldest finished ones
            done = [t for t, r in self._tasks.items() if r["status"] != "running"]
            for old in done[: MAX_TASK_RECORDS // 2]:
                del self._tasks[old]
        log.debug("task submitted: id=%s name=%s", tid, name)
        return tid

    def get(self, tid: str) -> dict | None:
        return self._tasks.get(tid)

    async def cancel(self, tid: str) -> bool:
        rec = self._tasks.get(tid)
        if rec and rec["handle"] and not rec["handle"].done():
            rec["handle"].cancel()
            rec["status"] = "failed"
            rec["error"] = "cancelled"
            log.info("task cancelled: id=%s name=%s", tid, rec["name"])
            return True
        return False

    async def shutdown(self, timeout: float = 10.0) -> None:
        running = [
            t["handle"] for t in self._tasks.values() if t["handle"] and not t["handle"].done()
        ]
        if not running:
            log.debug("task runner shutdown: no running tasks")
            return
        log.info(
            "task runner shutdown: waiting for %d tasks (timeout=%.1fs)", len(running), timeout
        )
        _, pending = await asyncio.wait(running, timeout=timeout)
        if pending:
            log.warning("task runner shutdown: force-cancelling %d timed-out tasks", len(pending))
        for t in pending:
            t.cancel()
        # A cancelled explanation hands its job back, for which it still needs the database.
        await asyncio.gather(*pending, return_exceptions=True)


def retry(max_retries: int = 3, backoff: float = 1.0, on: tuple = (Exception,)) -> Callable:
    def dec(fn: Callable[..., Coroutine]) -> Callable:
        @functools.wraps(fn)
        async def wrap(*a: Any, **kw: Any) -> Any:
            last: Exception | None = None
            for attempt in range(max_retries + 1):
                try:
                    return await fn(*a, **kw)
                except on as exc:
                    last = exc
                    if attempt < max_retries:
                        wait = backoff * 2**attempt
                        log.warning(
                            "retry %d/%d in %.1fs: %s", attempt + 1, max_retries, wait, exc
                        )
                        await asyncio.sleep(wait)
            raise last  # type: ignore[misc]

        return wrap

    return dec
