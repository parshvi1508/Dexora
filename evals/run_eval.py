"""Measure the hallucination detector on labelled data. See evals/README.md.

    python -m evals.run_eval --data evals/smoke.jsonl --out results.json

Every finished item is appended to <out>.items.jsonl, so an interrupted run continues where it
stopped. An item the judge failed on is reported as failed and never gets a score.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import random
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from dexora.server.core.config import settings
from dexora.server.engines import faithfulness
from dexora.server.engines.faithfulness import JudgeError, check_faithfulness, close_judge
from evals.metrics import auroc, bootstrap_ci, classification, risk_score
from evals.ragtruth import read_jsonl

MAX_ATTEMPTS = 6
MAX_WAIT_SECONDS = 300.0  # a longer wait is a daily quota: stop and resume later
FATAL_STATUS = {401, 403, 404}  # wrong key, URL or model: every item would fail the same way


class StopRunError(Exception):
    """The run cannot usefully continue now."""


def load_records(path: Path, limit: int | None, seed: int) -> list[dict]:
    records = list(read_jsonl(path))
    ids = set()
    for n, r in enumerate(records, 1):
        missing = {"id", "documents", "answer", "label"} - r.keys()
        if missing or r["label"] not in (0, 1) or r["id"] in ids:
            raise SystemExit(f"{path} record {n}: missing field, bad label or duplicate id")
        ids.add(r["id"])
    # The files are ordered by source, so a plain prefix would be a biased sample.
    random.Random(seed).shuffle(records)
    return records[:limit]


def fingerprint(record: dict) -> str:
    """Changes when the item, the judge or the detector changes, which makes old output stale."""
    detector = Path(faithfulness.__file__).read_bytes()
    parts = [settings.judge_api_url, settings.judge_model, settings.judge_json_mode]
    item = [record.get("question"), record["documents"], record["answer"]]
    return hashlib.sha256(detector + json.dumps([parts, item]).encode()).hexdigest()[:16]


def outcome(record: dict, item: dict) -> str:
    """One log line that says whether Dexora was right, not just whether the call worked."""
    if "error" in item:
        return f"NOT SCORED: {item['error']}"
    flagged = risk_score(item["result"]) > 0
    human = bool(record["label"])
    if flagged == human:
        judged = "right"
    else:
        judged = "WRONG: false alarm" if flagged else "WRONG: missed hallucination"
    return f"{judged} (Dexora: {item['result']['verdict']}, human: {'bad' if human else 'good'})"


def load_done(path: Path) -> dict[str, dict]:
    """Latest output line per item. A line cut off by a crash is ignored."""
    done = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                item = json.loads(line)
                done[item["id"]] = item
            except (json.JSONDecodeError, KeyError, TypeError):
                continue
    return done


class Runner:
    def __init__(self, client=None, sleep=asyncio.sleep) -> None:
        self._client, self._sleep = client, sleep
        self._paused_until = 0.0  # shared: a rate limit applies to all workers

    async def check(self, record: dict) -> dict:
        """Output line for one record: a result or an error."""
        out = {"id": record["id"], "fingerprint": fingerprint(record)}
        for attempt in range(1, MAX_ATTEMPTS + 1):
            while (wait := self._paused_until - time.monotonic()) > 0:
                await self._sleep(wait)
            try:
                result = await check_faithfulness(
                    record.get("question") or "",
                    record["answer"],
                    record["documents"],
                    self._client,
                )
                return out | {"result": result.to_dict()}
            except JudgeError as exc:
                if exc.status in FATAL_STATUS:
                    raise StopRunError(str(exc)) from None
                if not exc.retryable or attempt == MAX_ATTEMPTS:
                    return out | {"error": str(exc)}
                delay = exc.retry_after if exc.retry_after is not None else 2.0**attempt
                if delay > MAX_WAIT_SECONDS:
                    raise StopRunError(f"{exc}; server asks to wait {delay:.0f}s") from None
                if exc.status == 429:
                    print(f"  rate limit (HTTP 429), waiting {delay:.0f}s", flush=True)
                    self._paused_until = max(self._paused_until, time.monotonic() + delay)
                else:
                    await self._sleep(delay)
        raise AssertionError("unreachable")


async def run(
    records: list[dict], items_path: Path, concurrency: int = 2, runner: Runner | None = None
) -> tuple[dict[str, dict], str | None]:
    """Check all records not done yet. Returns (output per id, reason if stopped early)."""
    runner = runner or Runner()
    previous = load_done(items_path)
    done, todo = {}, []
    for r in records:
        old = previous.get(r["id"], {})
        if "result" in old and old.get("fingerprint") == fingerprint(r):
            done[r["id"]] = old
        else:
            todo.append(r)
    print(f"{len(done)} items already done, {len(todo)} to check")
    stopped: str | None = None
    queue = iter(todo)

    with items_path.open("a", encoding="utf-8", newline="\n") as f:
        f.write("\n")  # ends a line that a crash may have cut off

        async def worker() -> None:
            nonlocal stopped
            for record in queue:
                if stopped:
                    return
                try:
                    item = await runner.check(record)
                except StopRunError as exc:
                    stopped = str(exc)
                    return
                done[record["id"]] = item
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
                f.flush()
                print(
                    f"[{len(done)}/{len(records)}] {item['id']}: {outcome(record, item)}",
                    flush=True,
                )

        await asyncio.gather(*(worker() for _ in range(concurrency)))
    return done, stopped


def summarise(records: list[dict], done: dict[str, dict], threshold: float, seed: int) -> dict:
    """Metrics over the scored items, with the unscored ones counted next to them."""
    scored = [r for r in records if "result" in done.get(r["id"], {})]
    errors = Counter(done[r["id"]]["error"] for r in records if "error" in done.get(r["id"], {}))
    results = [done[r["id"]]["result"] for r in scored]
    labels = [r["label"] for r in scored]
    scores = [risk_score(res) for res in results]
    groups = [r.get("group", r["id"]) for r in scored]
    counts = {
        "total": len(records),
        "scored": len(scored),
        "failed": errors.total(),
        "not_attempted": len(records) - len(scored) - errors.total(),
        "hallucinated_among_scored": sum(labels),
    }

    def ci(metric):
        return bootstrap_ci(metric, labels, scores, groups, seed=seed)

    return {
        "datasets": sorted({r.get("dataset", "unknown") for r in records}),
        "judge_model": settings.judge_model,
        "judge_host": urlsplit(settings.judge_api_url).hostname,
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "complete": len(scored) == len(records),
        "counts": counts,
        "failures": dict(errors),
        "verdicts": dict(Counter(res["verdict"] for res in results)),
        "auroc": auroc(labels, scores),
        "auroc_ci95": ci(auroc),
        "threshold": threshold,
        "at_threshold": classification(labels, scores, threshold),
        "f1_ci95": ci(lambda y, s: classification(y, s, threshold)["f1"]),
    }


async def _main(args: argparse.Namespace) -> int:
    records = load_records(args.data, args.limit, args.seed)
    items_path = args.out.with_name(args.out.name + ".items.jsonl")
    items_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"Sending {len(records)} items to {urlsplit(settings.judge_api_url).hostname}")
    try:
        done, stopped = await run(records, items_path, args.concurrency)
    finally:
        await close_judge()
    summary = summarise(records, done, args.threshold, args.seed)
    summary |= {
        "seed": args.seed,
        "limit": args.limit,
        "stopped_early": stopped,
        "data_sha256": hashlib.sha256(args.data.read_bytes()).hexdigest(),
    }
    text = json.dumps(summary, indent=2, ensure_ascii=False)
    args.out.write_text(text + "\n", encoding="utf-8")
    print(text)
    if not summary["complete"]:
        print("INCOMPLETE: metrics cover the scored items only. Run again to retry the rest.")
    return 0 if summary["complete"] else 1


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure the hallucination detector")
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--limit", type=int, help="check a random sample of this size")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--out", type=Path, default=Path("results.json"))
    parser.add_argument("--seed", type=int, default=0, help="for sampling and the bootstrap")
    parser.add_argument(
        "--threshold", type=float, default=0.0, help="flag answers with a risk above this"
    )
    args = parser.parse_args()
    if args.concurrency < 1 or (args.limit is not None and args.limit < 1):
        parser.error("--concurrency and --limit must be at least 1")
    raise SystemExit(asyncio.run(_main(args)))


if __name__ == "__main__":
    main()
