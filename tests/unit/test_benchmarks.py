"""The runner of the benchmarks: it uses every server, and a stopped run loses nothing."""

from __future__ import annotations

import argparse
import ast
import asyncio
import base64
import io
import json
import tarfile
from pathlib import Path

import pytest

from dexora.server.core.config import settings
from evals import agents, kaggle_run, runner


@pytest.fixture
def args(tmp_path: Path, monkeypatch) -> argparse.Namespace:
    monkeypatch.setattr(settings, "xai_llm_api_url", "http://a.test/v1, http://b.test/v1")
    monkeypatch.setenv("EVAL_COMMIT", "abc")
    return runner.arguments("t").parse_args(["--out", str(tmp_path / "x.json"), "--jobs", "2"])


async def test_both_servers_work_and_a_stopped_run_continues(args) -> None:
    seen: list[tuple[str, str]] = []
    broken = {"3"}

    async def case(key: str, server: runner.Server) -> dict:
        seen.append((key, server.client._url))
        await asyncio.sleep(0.01)
        if key in broken:
            raise ConnectionError("the machine went away")
        return {"status": "ok"}

    keys = [str(n) for n in range(6)]
    first = await runner.run(keys, case, args, lambda done: {"cases": len(done)})
    assert sorted(first) == ["0", "1", "2", "4", "5"]
    assert {url for _, url in seen} == {"http://a.test/v1", "http://b.test/v1"}
    seen.clear()
    broken.clear()
    await runner.run(keys, case, args, lambda done: {"cases": len(done)})
    assert [key for key, _ in seen] == ["3"]
    assert json.loads(args.out.read_text("utf-8")) == {
        "cases": 6, "model": args.model, "effort": "low", "commit": "abc"
    }  # fmt: skip


async def test_results_of_another_version_are_not_mixed_in(args, monkeypatch) -> None:
    async def case(key: str, server: runner.Server) -> dict:
        return {"status": "ok"}

    await runner.run(["1"], case, args, lambda done: {})
    monkeypatch.setenv("EVAL_COMMIT", "def")
    with pytest.raises(SystemExit, match="Use another --out"):
        await runner.run(["1"], case, args, lambda done: {})


async def test_a_dead_server_stops_the_run(args) -> None:
    calls = []

    async def case(key: str, server: runner.Server) -> dict:
        calls.append(key)
        raise ConnectionError

    await runner.run([str(n) for n in range(100)], case, args, lambda done: {})
    assert len(calls) < 10


def test_the_session_gets_the_finished_cases(tmp_path: Path) -> None:
    (tmp_path / "causes.items.json").write_text('{"done": {}}', "utf-8")
    script = kaggle_run.session("abc", 90, kaggle_run.pack(tmp_path))
    ast.parse(script)
    assert "@" not in script
    done = script.split('MINUTES, DONE = "abc", "gpt-oss:20b", 90, "')[1].split('"')[0]
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(done))) as archive:
        assert archive.getnames() == ["causes.items.json"]


def test_a_shorter_result_does_not_replace_a_longer_one(tmp_path: Path) -> None:
    new, kept = tmp_path / "new", tmp_path / "kept"
    new.mkdir()
    for cases in ({"1": {}, "2": {}}, {"1": {}}):
        (new / "a.items.json").write_text(json.dumps({"done": cases}), "utf-8")
        kaggle_run.keep(new, kept)
    assert len(json.loads((kept / "a.items.json").read_text("utf-8"))["done"]) == 2


def test_real_agent_moments_are_random_but_repeatable() -> None:
    traj = [
        {"role": "system", "content": "Policy"},
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Hello"},
        {"role": "user", "content": "Cancel it"},
        {"role": "assistant", "content": "Done"},
    ]
    talks = {d: [{"task_id": n, "traj": traj} for n in range(5)] for d in agents.DOMAINS}
    found = agents.choose(talks, 6)
    assert found == agents.choose(talks, 6)
    assert len(found) == 6
    assert all(c["messages"][-1]["role"] == "user" for c in found.values())
