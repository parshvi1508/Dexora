"""Tests for the evaluation code, against values worked out by hand."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from dexora.server.engines.faithfulness import CheckResult, Claim, JudgeError
from evals import run_eval
from evals.metrics import auroc, bootstrap_ci, classification, risk_score
from evals.ragtruth import convert

LABELS = [1, 1, 0, 0, 0]
SCORES = [1.0, 0.5, 0.5, 0.0, 0.0]


def result(*verdicts) -> dict:
    return {"claims": [{"verdict": v} for v in verdicts]}


def test_risk_score() -> None:
    assert risk_score(result()) == 0.0
    assert risk_score(result("supported", "supported")) == 0.0
    assert risk_score(result("unsupported")) == 1.0
    assert risk_score(result("supported", "unverified", "unsupported", "supported")) == 0.375


def test_auroc() -> None:
    # 6 pairs: 1.0 beats three, 0.5 ties one and beats two -> 5.5 / 6
    assert auroc(LABELS, SCORES) == pytest.approx(5.5 / 6)
    assert auroc([0, 1], [0.1, 0.9]) == 1.0
    assert auroc([1, 0], [0.1, 0.9]) == 0.0
    assert auroc([1, 0, 1, 0], [0.3] * 4) == 0.5
    assert auroc([1, 1], [0.1, 0.2]) is None
    assert auroc([], []) is None


def test_classification() -> None:
    got = classification(LABELS, SCORES, 0.0)
    assert (got["tp"], got["fp"], got["fn"], got["tn"]) == (2, 1, 0, 2)
    assert got["precision"] == pytest.approx(2 / 3)
    assert got["recall"] == 1.0
    assert got["f1"] == pytest.approx(0.8)
    assert got["fpr"] == pytest.approx(1 / 3)
    strict = classification(LABELS, SCORES, 0.5)  # the threshold itself is not flagged
    assert (strict["tp"], strict["fp"], strict["fn"], strict["tn"]) == (1, 0, 1, 3)
    empty = classification([0], [0.0])
    assert empty["precision"] is empty["recall"] is empty["f1"] is None


def test_bootstrap() -> None:
    labels, scores = LABELS * 10, SCORES * 10
    low, high = bootstrap_ci(auroc, labels, scores, seed=1)
    assert 0.5 < low < 5.5 / 6 < high <= 1.0
    assert (low, high) == bootstrap_ci(auroc, labels, scores, seed=1)
    # Fifty copies in five groups hold the information of five items.
    wide = bootstrap_ci(auroc, labels, scores, groups=[i % 5 for i in range(50)], seed=1)
    assert wide[1] - wide[0] > high - low
    assert bootstrap_ci(auroc, [1], [1.0]) is None
    assert bootstrap_ci(auroc, [1, 1], [1.0, 0.5]) is None


def test_ragtruth_conversion() -> None:
    info = {"question": "q", "passages": "passage 1:First\ntext\n\npassage 2:Second\n\n"}
    sources = [
        {"source_id": "s1", "task_type": "QA", "source_info": info},
        {"source_id": "s2", "task_type": "Summary", "source_info": "article"},
    ]
    base = {"split": "test", "response": "r", "labels": [], "model": "m", "quality": "good"}
    responses = [
        {**base, "id": "1", "source_id": "s1"},
        {**base, "id": "2", "source_id": "s1", "labels": [{"text": "r"}]},
        {**base, "id": "3", "source_id": "s1", "split": "train"},
        {**base, "id": "4", "source_id": "s2"},
    ]
    got = list(convert(iter(responses), iter(sources)))
    assert [(r["id"], r["label"], r["group"]) for r in got] == [("1", 0, "s1"), ("2", 1, "s1")]
    assert [d["content"] for d in got[0]["documents"]] == ["First\ntext", "Second"]
    summary = list(convert(iter(responses), iter(sources), task="Summary"))
    assert summary[0]["documents"] == [{"id": "source", "content": "article"}]


def test_smoke_set_loads() -> None:
    path = Path(run_eval.__file__).with_name("smoke.jsonl")
    records = run_eval.load_records(path, None, 0)
    assert len(records) == 12
    assert {r["label"] for r in records} == {0, 1}
    assert all("not a benchmark" in r["dataset"] for r in records)
    assert run_eval.load_records(path, 5, 3) == run_eval.load_records(path, 5, 3)


class TestRun:
    RECORDS = [
        {"id": str(i), "question": "", "documents": [], "answer": f"a{i}", "label": i % 2}
        for i in range(4)
    ]

    def judge(self, monkeypatch, outcomes) -> list[str]:
        """`outcomes` maps an answer to errors to raise, one per call, before it succeeds."""
        calls = []

        async def fake(question, answer, documents, client=None):
            calls.append(answer)
            if outcomes.get(answer):
                raise outcomes[answer].pop(0)
            return CheckResult(
                "unsupported", 0.0, [Claim("c", "unsupported", None, None, "")], "m"
            )

        monkeypatch.setattr(run_eval, "check_faithfulness", fake)
        return calls

    async def test_failures_are_not_scored_and_resume_retries_them(
        self, monkeypatch, tmp_path
    ) -> None:
        items = tmp_path / "items.jsonl"
        calls = self.judge(monkeypatch, {"a1": [JudgeError("bad request", retryable=False)]})
        done, stopped = await run_eval.run(self.RECORDS, items)
        assert stopped is None
        summary = run_eval.summarise(self.RECORDS, done, 0.0, 0)
        assert summary["counts"] == {
            "total": 4,
            "scored": 3,
            "failed": 1,
            "not_attempted": 0,
            "hallucinated_among_scored": 1,
        }
        assert summary["failures"] == {"bad request": 1}
        assert not summary["complete"]
        assert summary["auroc"] == 0.5
        json.dumps(summary)

        calls.clear()
        with items.open("a", encoding="utf-8") as f:
            f.write('{"id": "0", "resu')  # crash in the middle of a line
        done, _ = await run_eval.run(self.RECORDS, items)
        assert calls == ["a1"]
        assert run_eval.summarise(self.RECORDS, done, 0.0, 0)["complete"]

        calls.clear()
        monkeypatch.setattr(run_eval.settings, "judge_model", "another-model")
        await run_eval.run(self.RECORDS, items)
        assert len(calls) == 4

    async def test_waits_for_retry_after(self, monkeypatch, tmp_path) -> None:
        now, waits = [100.0], []

        async def sleep(seconds) -> None:
            waits.append(seconds)
            now[0] += seconds

        monkeypatch.setattr(run_eval.time, "monotonic", lambda: now[0])
        limited = JudgeError("HTTP 429", retryable=True, retry_after=12, status=429)
        self.judge(monkeypatch, {"a0": [limited]})
        out = await run_eval.Runner(sleep=sleep).check(self.RECORDS[0])
        assert "result" in out
        assert waits == [12]

    @pytest.mark.parametrize(
        "error",
        [
            JudgeError("HTTP 401", status=401),
            JudgeError("HTTP 429", retryable=True, retry_after=3600, status=429),
        ],
    )
    async def test_stops_when_nothing_can_succeed(self, monkeypatch, tmp_path, error) -> None:
        calls = self.judge(monkeypatch, {"a0": [error]})
        done, stopped = await run_eval.run(self.RECORDS, tmp_path / "i.jsonl", concurrency=1)
        assert str(error) in stopped
        assert calls == ["a0"]
        assert run_eval.summarise(self.RECORDS, done, 0.0, 0)["counts"]["not_attempted"] == 4
