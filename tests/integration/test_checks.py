"""Integration: check queue, retries, API and webhook, with a fake judge."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import orjson
import pytest
from httpx import AsyncClient

from dexora.server import checks
from dexora.server.core.config import settings
from dexora.server.engines import faithfulness
from dexora.server.engines.faithfulness import CheckResult, Claim, JudgeError

T0 = datetime(2026, 1, 1, tzinfo=UTC)
DOC = {"id": "d1", "content": "Refunds take 5 days.", "metadata": {}}


def rag_trace(answer: str = "Refunds take 9 days.", docs: list | None = None, **extra) -> dict:
    root, at = str(uuid4()), [(T0 + timedelta(seconds=i)).isoformat() for i in range(3)]

    def span(i: int, kind: str, inp: dict, out: dict) -> dict:
        return {
            "id": str(uuid4()), "parent_span_id": root, "name": kind, "span_type": kind,
            "started_at": at[i], "ended_at": at[i], "input_data": inp, "output_data": out,
        }  # fmt: skip

    documents = [DOC] if docs is None else docs
    return {
        "id": str(uuid4()), "agent_name": "support", "status": "completed",
        "started_at": at[0], "ended_at": at[2],
        "spans": [
            span(2, "llm_call", {"prompts": ["p"]}, {"response": answer}),
            span(1, "retrieval", {"query": "How long?"}, {"documents": documents}),
            span(0, "chain", {}, {}) | {"id": root, "parent_span_id": None},
        ],
    } | extra  # fmt: skip


@pytest.fixture
def judge(monkeypatch):
    """Turn the judge on and record its calls. Set `.reply` to a result or an exception."""

    class Judge:
        calls: list = []
        reply: object = CheckResult(
            "unsupported",
            0.0,
            [Claim("Refunds take 9 days.", "unsupported", 0, None, "document says 5 days")],
            "fake",
        )

    fake = Judge()
    fake.calls = []

    async def check(question, answer, documents, client=None):
        fake.calls.append((question, answer, documents))
        if isinstance(fake.reply, BaseException):
            raise fake.reply
        return fake.reply

    monkeypatch.setattr(faithfulness, "check_faithfulness", check)
    monkeypatch.setattr(faithfulness, "judge_available", lambda: True)
    monkeypatch.setattr(settings, "alert_webhook_url", "")
    return fake


@pytest.fixture
def step(app):
    events: list = []

    async def notify(channel: str, data: dict) -> None:
        events.append((channel, data))

    async def run() -> bool:
        return await checks.process_next(app.state.db, app.state.blob, notify)

    run.events = events
    return run


async def send(client: AsyncClient, **kw) -> str:
    payload = rag_trace(**kw)
    resp = await client.post("/api/v1/traces/ingest", json=payload)
    assert resp.status_code == 201, resp.text
    return payload["id"]


async def get(client: AsyncClient, tid: str) -> dict:
    resp = await client.get(f"/api/v1/traces/{tid}/check")
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_ingest_to_result(client: AsyncClient, judge, step) -> None:
    tid = await send(client)
    pending = await get(client, tid)
    assert (pending["status"], pending["verdict"], pending["faithfulness"]) == (
        "pending",
        None,
        None,
    )

    assert await step() is True
    assert judge.calls == [("How long?", "Refunds take 9 days.", [DOC])]
    done = await get(client, tid)
    assert (done["status"], done["verdict"], done["faithfulness"]) == (
        "completed",
        "unsupported",
        0.0,
    )
    assert done["documents"] == [DOC]
    assert done["claims"][0]["reason"] == "document says 5 days"
    assert step.events == [
        (
            "check:ready",
            {
                "trace_id": tid,
                "tenant_id": "default",
                "verdict": "unsupported",
                "faithfulness": 0.0,
            },
        )
    ]
    assert await step() is False

    listed = (await client.get("/api/v1/checks?verdict=unsupported")).json()
    assert [c["trace_id"] for c in listed["checks"]] == [tid]
    assert "documents" not in listed["checks"][0]
    assert listed["counts"]["unsupported"] == 1
    assert (await client.get("/api/v1/checks?verdict=supported")).json()["checks"] == []


async def test_no_job_when_judge_is_off(client: AsyncClient, judge, monkeypatch) -> None:
    monkeypatch.setattr(faithfulness, "judge_available", lambda: False)
    tid = await send(client)
    resp = await client.get(f"/api/v1/traces/{tid}/check")
    assert (resp.status_code, resp.json()["error"]["code"]) == (404, "CHECK_NOT_FOUND")
    resp = await client.post(f"/api/v1/traces/{tid}/check")
    assert (resp.status_code, resp.json()["error"]["code"]) == (409, "JUDGE_DISABLED")
    assert (await client.get("/api/v1/checks")).json()["judge_enabled"] is False


async def test_skipped_without_documents(client: AsyncClient, judge, step) -> None:
    tid = await send(client, docs=[])
    await step()
    check = await get(client, tid)
    assert (check["status"], check["verdict"]) == ("skipped", None)
    assert "no retrieved documents" in check["error"]
    assert judge.calls == []


async def test_metadata_overrides_spans(client: AsyncClient, judge, step) -> None:
    await send(client, metadata={"question": "Q", "answer": "A"})
    await step()
    assert judge.calls[0][:2] == ("Q", "A")


async def test_retry_then_error_never_scores(client: AsyncClient, judge, step, app, monkeypatch):
    monkeypatch.setattr(settings, "check_max_attempts", 2)
    judge.reply = JudgeError("judge returned 503", retryable=True)
    tid = await send(client)
    await step()
    check = await get(client, tid)
    assert (check["status"], check["attempts"]) == ("pending", 1)
    assert await step() is False, "must wait for the backoff"

    await app.state.db.execute("UPDATE hallucination_checks SET next_attempt_at=now()")
    await step()
    check = await get(client, tid)
    assert (check["status"], check["verdict"], check["faithfulness"]) == ("error", None, None)
    assert check["error"] == "judge returned 503"

    judge.reply = CheckResult("supported", 1.0, [], "fake")
    assert (await client.post(f"/api/v1/traces/{tid}/check")).status_code == 202
    await step()
    assert (await get(client, tid))["verdict"] == "supported"


async def test_permanent_and_unknown_errors(client: AsyncClient, judge, step) -> None:
    judge.reply = JudgeError("bad key", retryable=False)
    tid = await send(client)
    await step()
    assert (await get(client, tid))["status"] == "error"

    judge.reply = RuntimeError("secret internals")
    tid = await send(client)
    await step()
    assert "secret" not in (await get(client, tid))["error"]


async def test_crashed_worker_job_is_recovered_once(client: AsyncClient, judge, step, app) -> None:
    db = app.state.db
    tid = await send(client)
    old = await db.fetchrow(checks.CLAIM_SQL)  # a worker claims it, then dies
    assert await step() is False
    await db.execute("UPDATE hallucination_checks SET locked_at = now() - interval '1 hour'")
    assert await step() is True
    assert (await get(client, tid))["status"] == "completed"
    # The first worker waking up late must not overwrite the result.
    assert await checks._finish(db, UUID(tid), old["locked_at"], "error", error="late") is False


async def test_shutdown_returns_job_to_queue(client: AsyncClient, judge, app, monkeypatch) -> None:
    started = asyncio.Event()

    async def hang(*_a, **_k):
        started.set()
        await asyncio.sleep(60)

    monkeypatch.setattr(faithfulness, "check_faithfulness", hang)
    tid = await send(client)

    async def notify(*_a) -> None: ...

    task = asyncio.create_task(checks.process_next(app.state.db, app.state.blob, notify))
    await started.wait()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    check = await get(client, tid)
    assert (check["status"], check["attempts"]) == ("pending", 0)


async def test_parallel_workers_do_each_job_once(client: AsyncClient, judge, step) -> None:
    for _ in range(12):
        await send(client)
    results = await asyncio.gather(*(step() for _ in range(16)))
    assert sum(results) == 12
    assert len(judge.calls) == 12


async def test_check_now(client: AsyncClient, judge) -> None:
    body = {"question": "q", "answer": "a", "documents": [{"content": "c"}]}
    resp = await client.post("/api/v1/check", json=body)
    assert (resp.status_code, resp.json()["verdict"]) == (200, "unsupported")
    judge.reply = JudgeError("down", retryable=True)
    resp = await client.post("/api/v1/check", json=body)
    assert (resp.status_code, resp.json()["error"]["code"]) == (502, "JUDGE_FAILED")
    assert (await client.get("/api/v1/checks")).json()["checks"] == []


async def test_webhook_signed_and_sent_once(client: AsyncClient, judge, step, app, monkeypatch):
    monkeypatch.setattr(settings, "alert_webhook_url", "https://hooks.example.test/x")
    monkeypatch.setattr(settings, "alert_webhook_secret", "s3cret")
    seen: list[httpx.Request] = []
    status = 500

    def receive(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status)

    tid = await send(client)
    await step()
    async with httpx.AsyncClient(transport=httpx.MockTransport(receive)) as hook:
        assert await checks.send_next_alert(app.state.db, hook) is True
        assert await checks.send_next_alert(app.state.db, hook) is False, "must back off"
        await app.state.db.execute("UPDATE hallucination_checks SET alert_next_at=now()")
        status = 200
        assert await checks.send_next_alert(app.state.db, hook) is True
        await app.state.db.execute("UPDATE hallucination_checks SET alert_next_at=now()")
        assert await checks.send_next_alert(app.state.db, hook) is False
    assert len(seen) == 2
    req = seen[-1]
    signed = f"{req.headers['x-dexora-timestamp']}.".encode() + req.content
    expected = hmac.new(b"s3cret", signed, hashlib.sha256).hexdigest()
    assert req.headers["x-dexora-signature"] == f"sha256={expected}"
    body = orjson.loads(req.content)
    assert (body["trace_id"], body["unsupported_claims"]) == (tid, ["Refunds take 9 days."])


async def test_retention_deletes_only_old(client: AsyncClient, judge, app) -> None:
    old, new = await send(client), await send(client)
    await app.state.db.execute(
        "UPDATE traces SET created_at = now() - interval '40 days' WHERE id=$1", UUID(old)
    )
    assert await checks.apply_retention(app.state.db, app.state.blob, 30) == 1
    assert (await client.get(f"/api/v1/traces/{old}")).status_code == 404
    assert (await client.get(f"/api/v1/traces/{new}")).status_code == 200


async def test_new_answer_replaces_the_verdict(client: AsyncClient, judge, step) -> None:
    payload = rag_trace()

    async def ingest() -> None:
        assert (await client.post("/api/v1/traces/ingest", json=payload)).status_code == 201

    await ingest()
    assert await step() is True
    await ingest()  # an SDK retry of the same content costs no second check
    assert await step() is False
    assert (await get(client, payload["id"]))["verdict"] == "unsupported"

    payload["spans"][0]["output_data"]["response"] = "Refunds take 5 days."
    await ingest()
    waiting = await get(client, payload["id"])
    assert (waiting["status"], waiting["verdict"]) == ("pending", None)
    assert waiting["answer"] == "Refunds take 5 days."
    assert await step() is True
    assert judge.calls[-1][1] == "Refunds take 5 days."


async def test_new_answer_while_the_old_one_is_checked(
    client: AsyncClient, judge, step, monkeypatch
) -> None:
    payload = rag_trace()
    await client.post("/api/v1/traces/ingest", json=payload)

    async def slow_check(question, answer, documents, client_=None):
        payload["spans"][0]["output_data"]["response"] = "Refunds take 5 days."
        await client.post("/api/v1/traces/ingest", json=payload)
        return judge.reply

    monkeypatch.setattr(faithfulness, "check_faithfulness", slow_check)
    await step()
    current = await get(client, payload["id"])
    assert (current["status"], current["verdict"]) == ("pending", None)


async def test_new_answer_with_judge_off_drops_the_verdict(
    client: AsyncClient, judge, step, monkeypatch
) -> None:
    payload = rag_trace()
    await client.post("/api/v1/traces/ingest", json=payload)
    await step()
    monkeypatch.setattr(faithfulness, "judge_available", lambda: False)
    payload["spans"][0]["output_data"]["response"] = "Refunds take 5 days."
    await client.post("/api/v1/traces/ingest", json=payload)
    assert (await client.get(f"/api/v1/traces/{payload['id']}/check")).status_code == 404


async def test_cut_documents_are_marked(client: AsyncClient, judge, step) -> None:
    payload = rag_trace()
    payload["spans"][1]["metadata"] = {"truncated": True}
    await client.post("/api/v1/traces/ingest", json=payload)
    await step()
    assert judge.calls[0][2] == [DOC | {"truncated": True}]
