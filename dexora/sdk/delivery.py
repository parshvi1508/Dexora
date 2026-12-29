"""Background delivery: one daemon thread per client moves traces from buffer to emitter."""

from __future__ import annotations

import asyncio
import atexit
import inspect
import logging
import os
import threading
import time
import weakref
from collections.abc import Callable
from typing import Any

from dexora.sdk.buffer import RingBuffer
from dexora.sdk.emitter import Delivery, Emitter, HttpEmitter

log = logging.getLogger(__name__)

EXIT_TIMEOUT = 5.0  # total for all clients at interpreter exit
MAX_BACKOFF = 30.0
MAX_RETRY_AFTER = 300.0
MAX_ROW_FAILURES = 3  # consecutive failures that end a pass: the server is probably down
MAX_STRIKES = 5  # times one trace may fail while others succeed before it is dropped
ASYNC_TIMEOUT = 30.0  # for one call into a custom emitter


class BufferedTrace(dict):
    """A finished trace plus its delivery state, which is never sent."""

    __slots__ = ("ready", "tries", "strikes")

    def __init__(self, data: dict[str, Any]) -> None:
        super().__init__(data)
        self.ready = False
        self.tries = 0
        self.strikes = 0


class DeliveryWorker:
    def __init__(
        self,
        buffer: RingBuffer,
        emitter: Emitter,
        prepare: Callable[[BufferedTrace], None],
        interval: float,
        threshold: int,
    ) -> None:
        self.buffer = buffer
        self.emitter = emitter
        self.rejected = 0  # traces dropped because the server will never accept them
        self._prepare = prepare
        self._interval = max(0.05, interval)
        self._threshold = max(1, threshold)
        # HttpEmitter needs no event loop, unless a subclass replaced its async methods.
        kind = type(emitter)
        self._blocking = isinstance(emitter, HttpEmitter) and (
            getattr(kind, "emit", None) is HttpEmitter.emit
            and getattr(kind, "emit_batch", None) is HttpEmitter.emit_batch
        )
        self._reset()
        _workers.add(self)

    def _reset(self) -> None:
        self._cv = threading.Condition()
        self._thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._requested = self._done = 0  # flush tickets
        self._closing_until: float | None = None
        self._backoff_until = 0.0
        self._failed_passes = 0
        self._warned: set[Any] = set()
        self._overflow_seen = 0

    def after_fork(self) -> None:
        """In a forked child: the thread is gone and buffered traces belong to the parent."""
        self.buffer.__init__(self.buffer.capacity)  # type: ignore[misc]
        if isinstance(self.emitter, HttpEmitter):
            self.emitter._sync_client = self.emitter._client = None
        self._reset()

    # --- called from any thread ---

    def start(self) -> None:
        with self._cv:
            if self._thread is None or not self._thread.is_alive():
                self._closing_until = None
                thread = threading.Thread(target=self._run, name="dexora-delivery", daemon=True)
                thread.start()
                self._thread = thread

    def notify(self) -> None:
        """A trace was buffered."""
        try:
            self.start()
        except RuntimeError:  # the interpreter is exiting, shutdown() sends it inline
            return
        if self.buffer.size >= self._threshold:
            with self._cv:
                self._cv.notify_all()

    def flush(self, timeout: float) -> bool:
        """Try to send everything now. True when nothing is left in the buffer."""
        if threading.current_thread() is self._thread:
            return False
        if self.buffer.size:
            self.start()
            with self._cv:
                self._requested += 1
                ticket = self._requested
                self._cv.notify_all()
                self._cv.wait_for(lambda: self._done >= ticket, timeout)
        return self.buffer.size == 0

    def shutdown(self, timeout: float) -> bool:
        """Final flush, then close the emitter and stop the thread."""
        deadline = time.monotonic() + timeout
        return self.join(self.close_by(deadline), deadline)

    def close_by(self, deadline: float) -> threading.Thread | None:
        try:
            self.start()
        except RuntimeError:  # too late in interpreter exit for a new thread
            self._closing_until = deadline
            self._pass()
            return None
        with self._cv:
            self._closing_until = deadline
            self._backoff_until = 0.0
            self._failed_passes = 0
            self._cv.notify_all()
            return self._thread

    def join(self, thread: threading.Thread | None, deadline: float) -> bool:
        if thread is not None and thread is not threading.current_thread():
            thread.join(max(0.0, deadline - time.monotonic()))
        left = self.buffer.size
        if left:
            log.warning("dexora: %d trace(s) not delivered at shutdown", left)
        return left == 0

    # --- delivery thread ---

    def _run(self) -> None:
        next_tick = time.monotonic() + self._interval
        if self._blocking:
            try:
                self.emitter.connect()  # type: ignore[attr-defined]
            except Exception as exc:  # send() will report it
                log.debug("dexora: http client setup failed: %s", exc)
        while True:
            with self._cv:
                while not self._due(next_tick):
                    closing = self._closing_until is not None
                    wake = max(0.0 if closing else next_tick, self._backoff_until)
                    self._cv.wait(min(3600.0, max(0.01, wake - time.monotonic())))
                ticket = self._requested
            try:
                self._pass()
            except Exception:
                log.warning("dexora: delivery pass failed", exc_info=True)
            next_tick = time.monotonic() + self._interval
            with self._cv:
                self._done = ticket
                self._cv.notify_all()
                finished = self._finished()
            if finished:
                self._close()
                with self._cv:
                    if self._finished():  # nothing arrived while closing
                        self._thread = None
                        return

    def _due(self, next_tick: float) -> bool:
        now = time.monotonic()
        if self._requested > self._done:
            return True
        if self._closing_until is not None and (
            not self._failed_passes or now >= min(self._backoff_until, self._closing_until)
        ):
            return True
        full = self.buffer.size >= self._threshold
        return now >= self._backoff_until and (full or now >= next_tick)

    def _finished(self) -> bool:
        return self._closing_until is not None and (
            self.buffer.size == 0
            or self._failed_passes >= 3
            or max(time.monotonic(), self._backoff_until) >= self._closing_until
        )

    def _pass(self) -> None:
        """Send every buffered trace once. Only the ones that failed stay buffered."""
        items: list[tuple[int, Any]] = list(self.buffer.snapshot())
        items.sort(key=lambda kv: getattr(kv[1], "tries", 0))  # stable: untried first
        failed: list[tuple[int, Any]] = []
        sent = row = 0
        retry_after = 0.0
        for key, item in items:
            if self._closing_until is not None and time.monotonic() >= self._closing_until:
                break
            result = self._send(item)
            if result.ok or not result.retryable:
                self.buffer.remove(key)
                row = 0
                if result.ok:
                    sent += 1
                else:
                    self._reject(item, result)
                continue
            item.tries += 1
            failed.append((key, item))
            row += 1
            retry_after = max(retry_after, result.retry_after or 0.0)
            self._warn_once(
                "retry",
                "dexora: cannot deliver traces (%s %s), will keep retrying",
                result.status or "",
                result.reason,
            )
            if result.status == 429 or row >= MAX_ROW_FAILURES:
                break
        if sent:
            self._warned.clear()
            for key, item in failed:
                item.strikes += 1
                if item.strikes >= MAX_STRIKES:
                    self.buffer.remove(key)
                    self.rejected += 1
                    log.warning("dexora: giving up on trace %s, it keeps failing", item.get("id"))
        self._failed_passes = 0 if sent or not failed else self._failed_passes + 1
        delay = 0.0
        if failed:
            base = 0.25 if self._closing_until is not None else 1.0
            delay = min(MAX_BACKOFF, base * 2 ** min(self._failed_passes, 10))
            delay = max(delay, min(retry_after, MAX_RETRY_AFTER))
        self._backoff_until = time.monotonic() + delay
        if self.buffer.dropped > self._overflow_seen:
            self._overflow_seen = self.buffer.dropped
            log.warning("dexora: buffer full, %d trace(s) dropped so far", self._overflow_seen)

    def _send(self, item: Any) -> Delivery:
        if not item.ready:
            try:
                self._prepare(item)
            except Exception as exc:  # never send a trace that could not be scrubbed
                return Delivery(False, retryable=False, reason=f"cannot prepare trace: {exc!r}")
            item.ready = True
        if self._blocking:
            return self.emitter.send(item)  # type: ignore[attr-defined]
        try:
            # One at a time: a bare count would not say which trace of a batch failed.
            return Delivery(bool(self._await(self.emitter.emit_batch([item]))))
        except Exception as exc:
            return Delivery(False, reason=f"{type(exc).__name__}: {exc}")

    def _reject(self, item: Any, result: Delivery) -> None:
        self.rejected += 1
        hint = " Check the API key (DEXORA_API_KEY)." if result.status in (401, 403) else ""
        self._warn_once(
            result.status,
            "dexora: server refused trace %s, dropped: %s %s%s",
            item.get("id"),
            result.status or "",
            result.reason,
            hint,
        )

    def _warn_once(self, kind: Any, msg: str, *args: Any) -> None:
        """One warning per kind of problem until a delivery succeeds again."""
        log.log(logging.DEBUG if kind in self._warned else logging.WARNING, msg, *args)
        self._warned.add(kind)

    def _await(self, coro: Any, timeout: float = ASYNC_TIMEOUT) -> Any:
        if not inspect.isawaitable(coro):
            return coro
        if self._loop is None:
            self._loop = asyncio.new_event_loop()
        return self._loop.run_until_complete(asyncio.wait_for(coro, timeout))

    def _close(self) -> None:
        try:
            self._await(self.emitter.close(), 2.0)
        except Exception as exc:
            log.debug("dexora: emitter close failed: %s", exc)
        loop, self._loop = self._loop, None
        if loop:
            loop.close()


_workers: weakref.WeakSet[DeliveryWorker] = weakref.WeakSet()


def _at_exit() -> None:
    deadline = time.monotonic() + EXIT_TIMEOUT
    busy = [w for w in list(_workers) if w.buffer.size]
    # Signal all before joining any, so that they flush in parallel.
    threads = [(w, w.close_by(deadline)) for w in busy]
    for w, thread in threads:
        w.join(thread, deadline)


def _after_fork() -> None:
    for w in list(_workers):
        w.after_fork()


atexit.register(_at_exit)
if hasattr(os, "register_at_fork"):
    os.register_at_fork(after_in_child=_after_fork)
