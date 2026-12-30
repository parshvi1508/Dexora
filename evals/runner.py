"""Runs benchmark cases on every model server at once, and continues where it stopped.

XAI_LLM_API_URL may name several servers, separated by commas: one per GPU. Free workers take the
next case from one queue, so no GPU waits for the other. Each finished case is saved at once.
Results of another model or another version of Dexora are not mixed in: they stop the run.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from pathlib import Path

from dexora.server.core.config import settings
from dexora.server.engines.llm_client import GroqClient
from dexora.server.engines.why import Call, NotReplayable

GIVE_UP_AFTER = 5  # cases that fail one after another


@dataclass(frozen=True)
class Server:
    """One model server. All its cases share the number of calls it takes at a time."""

    client: GroqClient
    slots: asyncio.Semaphore

    def at(self, call: Call) -> Call:
        return replace(call, client=self.client, slots=self.slots)


def servers() -> list[Server]:
    urls = [u.strip() for u in settings.xai_llm_api_url.split(",") if u.strip()]
    return [Server(GroqClient(u), asyncio.Semaphore(settings.xai_max_concurrent)) for u in urls]


def version() -> str:
    given = os.environ.get("EVAL_COMMIT")
    if given:
        return given
    try:
        done = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True)
    except OSError:
        return "unknown"
    return done.stdout.strip() or "unknown"


def arguments(description: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--model", default="openai/gpt-oss-20b")
    parser.add_argument("--effort", default="low", help="reasoning_effort the model accepts")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=1, help="cases at a time on each server")
    parser.add_argument("--minutes", type=float, default=1e6, help="start no case after this")
    return parser


def save(path: Path, data: dict) -> None:
    """Never leaves half a file, whenever the machine stops."""
    draft = path.with_suffix(".tmp")
    draft.write_text(json.dumps(data, indent=1), "utf-8")
    draft.replace(path)


async def run(
    order: list[str],
    run_case: Callable[[str, Server], Awaitable[dict]],
    args: argparse.Namespace,
    summarise: Callable[[dict[str, dict]], dict],
) -> dict[str, dict]:
    """Run the cases that have no result yet. A case is keyed by a name that never changes."""
    path = args.out.with_suffix(".items.json")
    about = {"model": args.model, "effort": args.effort, "commit": version()}
    state = json.loads(path.read_text("utf-8")) if path.exists() else {"about": about, "done": {}}
    if state["about"] != about:
        raise SystemExit(f"{path} is from {state['about']}, this is {about}. Use another --out.")
    done: dict[str, dict] = state["done"]
    waiting = [key for key in order if key not in done]
    print(f"{len(done)} cases are done, {len(waiting)} to go", flush=True)
    began, failures = time.monotonic(), 0

    async def work(server: Server) -> None:
        nonlocal failures
        while waiting and failures < GIVE_UP_AFTER:
            if time.monotonic() - began > args.minutes * 60:
                return
            key, start = waiting.pop(0), time.monotonic()
            try:
                outcome = await run_case(key, server)
            except Exception as exc:  # one bad case must not end a run of hours
                failures += 1
                print(f"{key} failed: {type(exc).__name__}: {exc}", flush=True)
                if isinstance(exc, NotReplayable) and "rate limited" in str(exc):
                    failures = GIVE_UP_AFTER
                continue
            failures = 0
            took = round(time.monotonic() - start)
            print(f"{len(done) + 1}/{len(order)} {key} {took}s {json.dumps(outcome)}", flush=True)
            if outcome["status"] != "incomplete":  # an incomplete one is tried again next time
                done[key] = outcome | {"seconds": took}
                save(path, state)

    await asyncio.gather(*(work(s) for s in servers() for _ in range(args.jobs)))
    report = summarise(done) | about
    save(args.out, report)
    print(json.dumps(report, indent=2))
    return done
