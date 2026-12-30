"""The blueprint's story end to end: record a run, ask why, find the stale memory (SPEC 25)."""

from __future__ import annotations

import asyncio
import json

import pytest

from dexora.sdk.core import DexoraClient, trace
from dexora.server.engines import why

MEMORY = "Memory: user prefers email"


class Model:
    """Prefers email only because of the memory. The small model never does."""

    configured = True

    async def chat(self, model, messages, tools, params) -> dict:
        text = "\n".join(str(m["content"]) for m in messages)
        email = MEMORY in text and model == "agent-model"
        name = "send_email" if email else "call_phone"
        return {"content": None, "tool_calls": [{"function": {"name": name, "arguments": "{}"}}]}


class ToServer:
    """Emitter that hands finished traces to the test."""

    def __init__(self) -> None:
        self.sent: list[dict] = []

    def emit_batch(self, traces):
        self.sent += traces
        return len(traces)

    def close(self) -> None: ...


@pytest.fixture
async def run(client, monkeypatch) -> dict:
    monkeypatch.setattr(why, "_llm", Model())
    emitter = ToServer()
    sdk = DexoraClient(emitter=emitter, agent_name="support")
    monkeypatch.setattr("dexora.sdk.core._default_client", sdk)

    @trace(span_type="llm_call")
    async def chat(model, messages, tools=None):
        return await Model().chat(model, messages, tools, {})

    @trace()
    async def agent(request: str):
        messages = [
            {"role": "system", "content": f"You are a support agent.\n{MEMORY}"},
            {"role": "user", "content": request},
        ]
        return await chat("agent-model", messages, tools=[{"name": "f", "input_schema": {}}])

    await agent("Please call me back.")
    await asyncio.to_thread(sdk.shutdown)
    (sent,) = emitter.sent
    sent = json.loads(sent) if isinstance(sent, (str, bytes)) else sent
    resp = await client.post("/api/v1/traces/ingest", json=sent)
    assert resp.status_code == 201, resp.text
    return sent


async def test_why_names_the_stale_memory(app, client, run) -> None:
    span = next(s for s in run["spans"] if s["span_type"] == "llm_call")
    assert span["model"] == "agent-model"
    resp = await client.post("/api/v1/attribution/compute", json={"span_id": span["id"]})
    assert resp.status_code == 202
    await app.state.task_runner.shutdown()

    found = (await client.get(f"/api/v1/spans/{span['id']}/attribution")).json()["attribution"]
    assert (found["method"], found["details"]["status"]) == ("counterfactual", "ok")
    changed = [n for n, p in enumerate(found["input_segments"]) if p["changed"]]
    assert [found["input_segments"][n]["text"] for n in changed] == [MEMORY]
    assert found["scores"][changed[0]] == 1.0

    body = {"span_id": span["id"], "remove_parts": changed}
    what_if = (await client.post("/api/v1/attribution/counterfactual", json=body)).json()
    assert [r["tools"] for r in what_if["runs"]] == [["call_phone"]] * 3
    body["remove_parts"] = [40]
    resp = await client.post("/api/v1/attribution/counterfactual", json=body)
    assert (resp.status_code, resp.json()["error"]["code"]) == (400, "NOT_REPLAYABLE")


async def test_router_advice_and_its_test(client, run) -> None:
    (step,) = (await client.get(f"/api/v1/traces/{run['id']}/routing")).json()["steps"]
    assert step["recommended_tier"] == "small"
    resp = await client.post(f"/api/v1/spans/{step['span_id']}/try-model", json={"model": "tiny"})
    assert (resp.json()["model"], resp.json()["same_tools"]) == ("tiny", 0)


async def test_clicking_why_again_does_not_pay_again(app, client, run, monkeypatch) -> None:
    release, calls = asyncio.Event(), []

    class Slow(Model):
        async def chat(self, model, messages, tools, params) -> dict:
            calls.append(model)
            await release.wait()
            return await super().chat(model, messages, tools, params)

    monkeypatch.setattr(why, "_llm", Slow())
    span = next(s for s in run["spans"] if s["span_type"] == "llm_call")
    url, body = f"/api/v1/spans/{span['id']}/attribution", {"span_id": span["id"]}
    assert (await client.get(url)).json()["error"]["detail"] == {"computing": False}

    clicks = [await client.post("/api/v1/attribution/compute", json=body) for _ in range(10)]
    assert {c.status_code for c in clicks} == {202}
    assert sum("task_id" in c.json() for c in clicks) == 1
    assert (await client.get(url)).json()["error"]["detail"] == {"computing": True}

    release.set()
    await app.state.task_runner.shutdown()
    assert (await client.get(url)).json()["computing"] is False


async def test_a_team_can_only_run_a_few_explanations_at_once(app, client, run) -> None:
    from dexora.server.api.attributions import MAX_JOBS_PER_TENANT, _job

    stop = asyncio.Event()
    for n in range(MAX_JOBS_PER_TENANT):
        app.state.task_runner.submit(_job("default", n), stop.wait())
    body = {"span_id": run["spans"][0]["id"]}
    resp = await client.post("/api/v1/attribution/compute", json=body)
    assert (resp.status_code, resp.json()["error"]["code"]) == (429, "TOO_MANY_EXPLANATIONS")
    stop.set()
