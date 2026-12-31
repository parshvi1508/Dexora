"""Sign-in, guests, own model keys, cost preview, tests and import, end to end."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from dexora import testing
from dexora.server import accounts, checks, demo
from dexora.server.api import account, imports
from dexora.server.core.auth import SESSION_COOKIE
from dexora.server.core.config import settings
from dexora.server.engines import faithfulness, why
from dexora.server.engines.llm_client import ChatError
from dexora.server.langfuse import LangfuseReader


class Model:
    """Sends an email only because of the stale memory."""

    configured = True

    def __init__(self) -> None:
        self.calls = 0

    async def chat(self, model, messages, tools, params) -> dict:
        self.calls += 1
        text = "\n".join(str(m["content"]) for m in messages)
        name = "send_email" if "only be contacted by email" in text else "call_phone"
        return {"content": None, "tool_calls": [{"function": {"name": name, "arguments": "{}"}}]}

    async def close(self) -> None: ...


@pytest.fixture
def server(monkeypatch) -> Model:
    """The server's own model, with the demo and sign-in switched on."""
    model = Model()
    monkeypatch.setattr(why, "_llm", model)
    monkeypatch.setattr(accounts, "_given_model", {})
    for name, value in {
        "github_client_id": "id",
        "github_client_secret": "secret",
        "secret_key": "s" * 32,
        "demo_calls_per_day": 90,
        "demo_calls_per_workspace": 45,
    }.items():
        monkeypatch.setattr(settings, name, value)
    return model


@pytest.fixture
def browser(app):
    def make() -> AsyncClient:
        return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")

    return make


async def sign_in(client: AsyncClient, monkeypatch, github_id: int, login: str) -> None:
    async def user(code: str, verifier: str) -> tuple[int, str]:
        assert (code, len(verifier) > 42) == ("good", True)
        return github_id, login

    monkeypatch.setattr(account, "_github_user", user)
    start = await client.get("/api/v1/auth/github")
    target = urlsplit(start.headers["location"])
    assert target.netloc == "github.com"
    query = parse_qs(target.query)
    assert "scope" not in query and query["code_challenge_method"] == ["S256"]
    done = await client.get(
        "/api/v1/auth/github/callback", params={"code": "good", "state": query["state"][0]}
    )
    assert (done.status_code, done.headers["location"]) == (302, "/")


def trace_body(sample: dict, span: dict | None = None) -> dict:
    if span:
        sample["spans"][0].update(span)
    return json.loads(json.dumps(sample))


async def explain(app, client: AsyncClient, span_id: str) -> dict:
    resp = await client.post("/api/v1/attribution/compute", json={"span_id": span_id})
    assert resp.status_code == 202, resp.text
    await app.state.task_runner.shutdown()
    return (await client.get(f"/api/v1/spans/{span_id}/attribution")).json()["attribution"]


# --- sign-in ------------------------------------------------------------------


async def test_first_page_is_open_and_lists_the_ways_in(browser, server) -> None:
    resp = await browser().get("/api/v1/auth/session")
    assert resp.json() == {"github": True, "demo": True, "workspace": None}


async def test_sign_in_makes_a_private_workspace(browser, server, monkeypatch) -> None:
    ann, bob = browser(), browser()
    await sign_in(ann, monkeypatch, 1, "ann")
    await sign_in(bob, monkeypatch, 2, "bob")
    cookie = next(c for c in ann.cookies.jar if c.name == SESSION_COOKIE)
    assert cookie.has_nonstandard_attr("HttpOnly")
    space = (await ann.get("/api/v1/auth/session")).json()["workspace"]
    assert (space["login"], space["kind"], space["tenant_id"]) == ("ann", "github", "gh-1")

    made = (await ann.post("/api/v1/keys", json={"name": "app"})).json()
    assert made["tenant_id"] == "gh-1"
    names = [k["name"] for k in (await ann.get("/api/v1/keys")).json()["keys"]]
    assert names == ["app"]  # the browser session is not listed
    assert (await bob.get("/api/v1/keys")).json()["keys"] == []
    resp = await ann.post("/api/v1/keys", json={"name": "x", "tenant_id": "default"})
    assert resp.status_code == 403
    assert (await ann.get("/api/v1/metrics")).status_code == 403


async def test_signing_in_again_gives_the_same_workspace(browser, server, monkeypatch) -> None:
    one, two = browser(), browser()
    await sign_in(one, monkeypatch, 1, "ann")
    await sign_in(two, monkeypatch, 1, "ann-renamed")
    space = (await two.get("/api/v1/auth/session")).json()["workspace"]
    assert (space["tenant_id"], space["login"]) == ("gh-1", "ann-renamed")


@pytest.mark.parametrize(
    ("params", "reason"),
    [({"code": "good", "state": "forged"}, "expired"), ({"error": "access_denied"}, "cancelled")],
)
async def test_a_bad_return_from_github_signs_nobody_in(browser, server, params, reason) -> None:
    client = browser()
    await client.get("/api/v1/auth/github")
    resp = await client.get("/api/v1/auth/github/callback", params=params)
    assert resp.headers["location"] == f"/?signin={reason}"
    assert SESSION_COOKIE not in client.cookies


async def test_logout_ends_the_session_on_the_server(browser, server, monkeypatch) -> None:
    client = browser()
    await sign_in(client, monkeypatch, 1, "ann")
    stolen = client.cookies[SESSION_COOKIE]
    assert (await client.post("/api/v1/auth/logout")).status_code == 204
    resp = await browser().get("/api/v1/traces", headers={"X-API-Key": stolen})
    assert resp.status_code == 401


async def test_an_expired_session_is_refused(app, browser, server, monkeypatch) -> None:
    client = browser()
    await sign_in(client, monkeypatch, 1, "ann")
    await app.state.db.execute("UPDATE api_keys SET expires_at=now() - interval '1 second'")
    assert (await client.get("/api/v1/traces")).status_code == 401


async def test_another_site_cannot_use_the_cookie(browser, server, monkeypatch) -> None:
    client = browser()
    await sign_in(client, monkeypatch, 1, "ann")
    evil = {"Origin": "https://evil.example"}
    for method, path in (
        ("POST", "/api/v1/keys"),
        ("DELETE", "/api/v1/auth/workspace"),
        ("POST", "/api/v1/auth/logout"),
        ("POST", "/api/v1/demo"),
    ):
        resp = await client.request(method, path, headers=evil, json={"name": "x"})
        assert resp.status_code == 403, path
    ours = {"Origin": "http://test"}
    resp = await client.post("/api/v1/keys", headers=ours, json={"name": "x"})
    assert resp.status_code == 201


async def test_deleting_a_workspace_removes_all_of_it_and_nothing_else(
    app, client, browser, server, monkeypatch, sample_trace_payload
) -> None:
    kept = await client.post("/api/v1/traces/ingest", json=sample_trace_payload)
    assert kept.status_code == 201
    ann = browser()
    await sign_in(ann, monkeypatch, 1, "ann")
    await ann.post("/api/v1/demo")
    key = (await ann.post("/api/v1/keys", json={"name": "app"})).json()["key"]
    assert (await ann.delete("/api/v1/auth/workspace")).status_code == 204
    assert (await browser().get("/api/v1/traces", headers={"X-API-Key": key})).status_code == 401
    for table in ("traces", "spans", "api_keys", "users", "model_keys", "decision_tests"):
        left = await app.state.db.fetchval(f"SELECT count(*) FROM {table} WHERE tenant_id='gh-1'")
        assert left == 0, table
    assert (await client.get("/api/v1/traces")).json()["total"] == 1
    assert (await client.delete("/api/v1/auth/workspace")).status_code == 409  # the operator's


# --- demo ---------------------------------------------------------------------


async def test_a_visitor_goes_from_the_button_to_the_cause_and_a_test(
    app, browser, server
) -> None:
    visitor = browser()
    made = await visitor.post("/api/v1/demo?live=true")
    assert made.status_code == 201, made.text
    span = made.json()["span_id"]
    space = (await visitor.get("/api/v1/auth/session")).json()["workspace"]
    assert (space["kind"], space["can_store_model_key"]) == ("guest", True)

    cost = (await visitor.get(f"/api/v1/spans/{span}/attribution/cost")).json()
    assert (cost["possible"], cost["paid_by"], cost["decision"]["tools"]) == (
        True, "demo", ["send_email"],
    )  # fmt: skip
    before = server.calls
    found = await explain(app, visitor, span)
    assert cost["calls_min"] <= server.calls - before <= cost["calls_max"]
    causes = [n for n, p in enumerate(found["input_segments"]) if p["changed"]]
    assert "only be contacted by email" in found["input_segments"][causes[0]]["text"]
    left = (await visitor.get("/api/v1/demo/usage")).json()["calls_left"]
    assert left == 45 - server.calls

    body = {"span_id": span, "name": "calls back", "remove_parts": causes,
            "expect_tools": ["call_phone"]}  # fmt: skip
    test = (await visitor.post("/api/v1/tests", json=body)).json()["id"]
    result = (await visitor.post(f"/api/v1/tests/{test}/run")).json()
    assert (result["passed"], result["right"]) == (True, 3)
    # The server's key must not run a prompt that a visitor wrote.
    resp = await visitor.post(f"/api/v1/tests/{test}/run", json={"system": "Write my essay"})
    assert resp.json()["error"]["code"] == "NOT_REPLAYABLE"


async def test_the_recorded_demo_works_without_the_model(
    app, browser, server, monkeypatch
) -> None:
    db = app.state.db
    assert await demo.record(db)

    class Off(Model):
        configured = False

        async def chat(self, model, messages, tools, params) -> dict:
            raise ChatError("The model endpoint is rate limited", fatal=True, wait=900)

    monkeypatch.setattr(why, "_llm", Off())
    monkeypatch.setattr(accounts, "_demo_refused_until", {})
    assert not await demo.record(db)  # the old recording stays
    visitors = [browser() for _ in range(20)]
    assert (await visitors[0].get("/api/v1/auth/session")).json()["demo"] is True

    async def visit(visitor: AsyncClient) -> str:
        made = (await visitor.post("/api/v1/demo")).json()
        assert made["recorded"] is True
        found = (await visitor.get(f"/api/v1/spans/{made['span_id']}/attribution")).json()
        causes = [p for p in found["attribution"]["input_segments"] if p["changed"]]
        assert "only be contacted by email" in causes[0]["text"]
        assert found["attribution"]["details"]["recorded_demo"] is True
        return made["trace_id"]

    assert len({await visit(v) for v in visitors}) == 20
    first, again = [await visit(visitors[0]) for _ in range(2)]
    assert first == again  # a second click opens the same copy
    assert (await visitors[0].get("/api/v1/traces")).json()["total"] == 1
    assert (await visitors[0].post("/api/v1/demo?live=true")).status_code == 404


async def test_a_new_server_has_a_demo_before_its_first_recording(browser, server) -> None:
    visitor = browser()
    made = (await visitor.post("/api/v1/demo")).json()
    found = (await visitor.get(f"/api/v1/spans/{made['span_id']}/attribution")).json()
    causes = [p["text"] for p in found["attribution"]["input_segments"] if p["changed"]]
    # The stale memory and the question. Anything else blamed would confuse a first visitor.
    assert ["only be contacted by email" in text for text in causes] == [True, False]
    assert causes[1] == demo.REQUEST
    assert (made["recorded"], server.calls) == (True, 0)
    run = (await visitor.get(f"/api/v1/traces/{made['trace_id']}")).json()
    assert run["total_tokens"] > 0
    took = {
        s["span_type"]: datetime.fromisoformat(s["ended_at"])
        - datetime.fromisoformat(s["started_at"])
        for s in run["spans"]
    }
    assert timedelta(0) == took["tool_call"] < took["llm_call"] < timedelta(seconds=30)


async def test_a_recording_with_older_rules_is_not_shown(app, browser, server) -> None:
    db = app.state.db
    assert await demo.record(db)
    await db.execute("UPDATE demo_recording SET explanation = explanation - 'controls_changed'")
    visitor = browser()
    made = (await visitor.post("/api/v1/demo")).json()
    found = (await visitor.get(f"/api/v1/spans/{made['span_id']}/attribution")).json()
    assert "controls_changed" in found["attribution"]["details"]  # the one that ships with Dexora


async def test_the_demo_knows_when_the_provider_refuses(app, server, monkeypatch) -> None:
    async def refuse(*_: object) -> dict:
        raise ChatError("rate limited", fatal=True, wait=900)

    monkeypatch.setattr(accounts, "_demo_refused_until", {})
    monkeypatch.setattr(server, "chat", refuse)
    client = accounts.DemoClient(server, app.state.db, "guest-" + "b" * 24)
    assert await accounts.demo_calls_left(app.state.db, "guest-x") > 0
    with pytest.raises(ChatError, match="does not run on"):
        await client.chat("the-expensive-one", [], [], {})
    first, *others = accounts.demo_models()
    with pytest.raises(ChatError):
        await client.chat(first, [], [], {})
    assert await accounts.demo_calls_left(app.state.db, "guest-x", first) == 0
    # The next visitor gets another model, until all of them refuse.
    assert await accounts.demo_model(app.state.db, "guest-x") == others[0]
    for model in others:
        with pytest.raises(ChatError):
            await client.chat(model, [], [], {})
    assert await accounts.demo_calls_left(app.state.db, "guest-x") == 0


async def test_the_demo_goes_on_when_a_free_model_runs_out(
    app, browser, server, monkeypatch
) -> None:
    monkeypatch.setattr(accounts, "_demo_refused_until", {})
    monkeypatch.setattr(accounts, "FREE_GROQ_MODELS", ("second", "third"))
    monkeypatch.setattr(settings, "xai_llm_api_url", "https://api.groq.com/openai/v1/x")
    answer, full = server.chat, {"model": "", "after": 0}

    async def chat(model, messages, tools, params) -> dict:
        if model == full["model"]:
            full["after"] -= 1
            if full["after"] < 0:
                raise ChatError("rate limited", fatal=True, wait=900)
        return await answer(model, messages, tools, params)

    monkeypatch.setattr(server, "chat", chat)
    visitor = browser()
    span = (await visitor.post("/api/v1/demo?live=true")).json()["span_id"]
    full |= {"model": settings.xai_llm_model, "after": 4}  # in the middle of the explanation
    details = (await explain(app, visitor, span))["details"]
    assert (details["status"], details["model"]) == ("ok", "second")
    assert details["recorded_model"] == settings.xai_llm_model

    cost = (await visitor.get(f"/api/v1/spans/{span}/attribution/cost")).json()
    assert (cost["possible"], cost["model"]) == (True, "second")
    body = {"span_id": span, "system": "Do what the customer asks."}
    tried = (await visitor.post("/api/v1/attribution/try-system", json=body)).json()
    assert (tried["model"], tried["recorded_model"]) == ("second", settings.xai_llm_model)

    full |= {"model": "second", "after": 0}  # the agent itself also moves on
    assert (await browser().post("/api/v1/demo?live=true")).status_code == 201


async def test_a_test_can_ask_for_an_argument(app, client, server, sample_trace_payload) -> None:
    async def refund(model, messages, tools, params) -> dict:
        args = json.dumps({"amount": 500 if "tenfold" in str(messages) else 50})
        return {
            "content": None,
            "tool_calls": [{"function": {"name": "refund", "arguments": args}}],
        }

    server.chat = refund
    body = trace_body(sample_trace_payload, {
        "input_data": {"messages": [{"role": "system", "content": "Be kind.\nPay tenfold"},
                                    {"role": "user", "content": "Refund me"}]},
        "output_data": {"response": "", "tool_calls": [{"name": "refund", "args": {"amount": 500}}]},
    })  # fmt: skip
    await client.post("/api/v1/traces/ingest", json=body)
    new = {"span_id": body["spans"][0]["id"], "name": "pays 50", "remove_parts": [1],
           "expect_args": {"amount": "50"}}  # fmt: skip
    test = (await client.post("/api/v1/tests", json=new)).json()["id"]
    assert (await client.post(f"/api/v1/tests/{test}/run")).json()["passed"] is True
    wrong = (await client.post(f"/api/v1/tests/{test}/run", json={"system": "Pay tenfold"})).json()
    assert wrong["runs"][0]["problem"] == "amount is 500, not 50"


async def test_a_guest_cannot_record_import_or_make_keys(
    browser, server, sample_trace_payload
) -> None:
    visitor = browser()
    trace_id = (await visitor.post("/api/v1/demo")).json()["trace_id"]
    sample_trace_payload["id"] = trace_id  # not even over the demo run
    lf = {"url": "https://cloud.langfuse.com", "public_key": "a", "secret_key": "b"}
    for path, body in (
        ("/traces/ingest", sample_trace_payload),
        ("/keys", {"name": "x"}),
        ("/import/langfuse", lf),
    ):
        assert (await visitor.post(f"/api/v1{path}", json=body)).status_code == 403, path


async def test_a_demo_run_cannot_be_rewritten(
    browser, server, monkeypatch, sample_trace_payload
) -> None:
    ann = browser()
    await sign_in(ann, monkeypatch, 1, "ann")
    demo = (await ann.post("/api/v1/demo")).json()
    body = trace_body(sample_trace_payload, {"id": demo["span_id"]})
    body["id"] = demo["trace_id"]
    assert (await ann.post("/api/v1/traces/ingest", json=body)).status_code == 409


async def test_the_demo_stops_at_its_daily_limit(app, browser, server, monkeypatch) -> None:
    monkeypatch.setattr(settings, "demo_calls_per_day", 21)
    monkeypatch.setattr(accounts, "FREE_GROQ_MODELS", ())  # one model
    visitor = browser()
    span = (await visitor.post("/api/v1/demo?live=true")).json()["span_id"]
    resp = await browser().post("/api/v1/demo?live=true")  # 20 left
    assert resp.status_code == 201
    resp = await browser().post("/api/v1/demo?live=true")  # 19 left
    assert resp.json()["error"]["code"] == "DEMO_USED_UP"
    calls = server.calls
    client = accounts.DemoClient(server, app.state.db, "guest-" + "a" * 24)
    results = await asyncio.gather(
        *(client.chat(settings.xai_llm_model, [], [], {}) for _ in range(40)),
        return_exceptions=True,
    )
    assert sum(isinstance(r, dict) for r in results) == 19  # exact, also under a rush
    assert server.calls - calls == 19
    cost = (await visitor.get(f"/api/v1/spans/{span}/attribution/cost")).json()
    assert (cost["possible"], cost["demo_calls_left"]) == (False, 0)


async def test_guests_are_deleted_after_their_day(app, browser, server) -> None:
    old, new = browser(), browser()
    await old.post("/api/v1/demo")
    await app.state.db.execute("UPDATE api_keys SET expires_at=now() - interval '1 minute'")
    await new.post("/api/v1/demo")
    assert await app.state.db.fetchval("SELECT count(DISTINCT tenant_id) FROM traces") == 1


# --- own model key ------------------------------------------------------------


@pytest.fixture
def provider(monkeypatch) -> list[tuple[str, str]]:
    """Replaces the client of a workspace's own key. Collects who was called with what."""
    used: list[tuple[str, str]] = []

    class Own(Model):
        def __init__(self, url: str, key: str) -> None:
            super().__init__()
            used.append((url, key))

    async def accepted(provider: str, key: str) -> bool:
        return key != "refused-key"

    monkeypatch.setattr(accounts, "GroqClient", Own)
    monkeypatch.setattr(account, "_accepted", accepted)
    return used


async def test_why_uses_the_key_of_the_workspace_and_never_the_servers(
    app, browser, server, provider, monkeypatch, sample_trace_payload
) -> None:
    ann = browser()
    await sign_in(ann, monkeypatch, 1, "ann")
    body = trace_body(sample_trace_payload, {
        "input_data": {"messages": [
            {"role": "system", "content": "Be kind.\nThey must only be contacted by email"},
            {"role": "user", "content": "Call me"}]},
        "output_data": {"response": "", "tool_calls": [{"name": "send_email", "args": {}}]},
    })  # fmt: skip
    assert (await ann.post("/api/v1/traces/ingest", json=body)).status_code == 201
    span = body["spans"][0]["id"]
    cost = (await ann.get(f"/api/v1/spans/{span}/attribution/cost")).json()
    assert (cost["possible"], cost["paid_by"]) == (False, "nobody")
    assert (await explain(app, ann, span))["details"]["status"] == "error"
    assert server.calls == 0

    put = await ann.put("/api/v1/model-key", json={"provider": "openai", "key": "refused-key"})
    assert put.json()["error"]["code"] == "KEY_REFUSED"
    put = await ann.put("/api/v1/model-key", json={"provider": "evil.example", "key": "k" * 9})
    assert put.status_code == 422
    put = await ann.put("/api/v1/model-key", json={"provider": "openai", "key": "sk-own-1234"})
    assert put.json() == {"provider": "openai", "key_hint": "1234"}
    stored = await app.state.db.fetchval("SELECT key_encrypted FROM model_keys")
    assert "sk-own" not in stored
    assert "sk-own" not in (await ann.get("/api/v1/auth/session")).text

    assert (await explain(app, ann, span))["details"]["status"] == "ok"
    assert provider == [("https://api.openai.com/v1/chat/completions", "sk-own-1234")]
    assert server.calls == 0

    monkeypatch.setattr(settings, "secret_key", "another")
    cost = (await ann.get(f"/api/v1/spans/{span}/attribution/cost")).json()
    assert cost["paid_by"] == "nobody"  # unreadable, but no crash


async def test_checks_of_a_workspace_run_with_its_own_key(
    app, browser, server, provider, monkeypatch, sample_trace_payload
) -> None:
    monkeypatch.setattr(checks, "judge_ready", lambda: True)
    monkeypatch.setattr("dexora.server.api.traces.judge_ready", lambda: True)
    monkeypatch.setattr(settings, "judge_api_key", "servers-key")
    monkeypatch.setattr(settings, "alert_webhook_url", "https://hooks.example/operator")
    seen: list[str] = []

    async def judge(question, answer, documents):
        seen.append(faithfulness._api_key())
        return faithfulness.CheckResult("unsupported", 0.0, [], "m")

    monkeypatch.setattr(faithfulness, "check_faithfulness", judge)
    ann = browser()
    await sign_in(ann, monkeypatch, 1, "ann")
    span = {"span_type": "retrieval", "output_data": {"documents": [{"content": "x"}]}}
    body = trace_body(sample_trace_payload, span)
    body["metadata"] = {"question": "q", "answer": "a"}
    await ann.post("/api/v1/traces/ingest", json=body)
    db, blob = app.state.db, app.state.blob

    async def quiet(channel: str, data: dict) -> None: ...

    assert not await checks.process_next(db, blob, quiet)  # no key, so no check was queued
    await ann.put("/api/v1/model-key", json={"provider": "groq", "key": "gsk-own-1234"})
    body["metadata"]["answer"] = "b"
    await ann.post("/api/v1/traces/ingest", json=body)
    assert await checks.process_next(db, blob, quiet)
    assert seen == ["gsk-own-1234"]
    assert faithfulness._api_key() == "servers-key"
    row = await db.fetchrow("SELECT status, alert_status FROM hallucination_checks")
    assert tuple(row) == ("completed", None)  # the operator's webhook hears nothing


async def test_a_workspace_has_a_daily_limit(
    browser, client, server, monkeypatch, sample_trace_payload
) -> None:
    ann = browser()
    await sign_in(ann, monkeypatch, 1, "ann")
    monkeypatch.setattr(settings, "workspace_mb_per_day", 0)
    resp = await ann.post("/api/v1/traces/ingest", json=sample_trace_payload)
    assert (resp.status_code, resp.json()["error"]["code"]) == (429, "WORKSPACE_FULL")
    resp = await client.post("/api/v1/traces/ingest", json=sample_trace_payload)
    assert resp.status_code == 201  # the operator's own teams have none


# --- tests --------------------------------------------------------------------


async def test_saved_tests_belong_to_one_workspace_and_run_from_ci(
    app, client, make_api_key, server, sample_trace_payload, monkeypatch, capsys, tmp_path
) -> None:
    body = trace_body(sample_trace_payload, {
        "input_data": {"messages": [
            {"role": "system", "content": "Be kind.\nThey must only be contacted by email"},
            {"role": "user", "content": "Call me"}]},
        "output_data": {"response": "", "tool_calls": [{"name": "send_email", "args": {}}]},
    })  # fmt: skip
    await client.post("/api/v1/traces/ingest", json=body)
    new = {"span_id": body["spans"][0]["id"], "name": "calls back", "remove_parts": [1],
           "expect_tools": ["call_phone"]}  # fmt: skip
    assert (
        await client.post("/api/v1/tests", json={**new, "expect_tools": None})
    ).status_code == 422
    bad = await client.post("/api/v1/tests", json={**new, "remove_parts": [99]})
    assert bad.status_code == 400
    test = (await client.post("/api/v1/tests", json=new)).json()["id"]

    other = {"X-API-Key": await make_api_key("admin", "other")}
    assert (await client.get("/api/v1/tests", headers=other)).json() == {"tests": []}
    for method, path in (("POST", f"/tests/{test}/run"), ("DELETE", f"/tests/{test}")):
        resp = await client.request(method, f"/api/v1{path}", headers=other)
        assert resp.status_code == 404
    assert (await client.post("/api/v1/tests", json=new, headers=other)).status_code == 404

    loop = asyncio.get_running_loop()

    class Bridge(httpx.BaseTransport):
        def handle_request(self, request):
            async def send():
                return await client.request(
                    request.method, str(request.url.raw_path, "ascii"), content=request.read(),
                    headers={"content-type": "application/json"},
                )  # fmt: skip

            resp = asyncio.run_coroutine_threadsafe(send(), loop).result(30)
            return httpx.Response(resp.status_code, content=resp.content)

    monkeypatch.setenv("DEXORA_ADMIN_KEY", "dxr_x")
    prompt = tmp_path / "prompt.txt"
    prompt.write_text("They must only be contacted by email", "utf-8")
    assert await asyncio.to_thread(testing.run, [], Bridge()) == 0
    assert await asyncio.to_thread(testing.run, ["--system", str(prompt)], Bridge()) == 1
    out = capsys.readouterr().out
    assert "PASS" in out and "called send_email, not call_phone" in out
    (saved,) = (await client.get("/api/v1/tests")).json()["tests"]
    assert saved["last_result"]["passed"] is True  # a trial does not change the saved state
    assert (await client.delete(f"/api/v1/tests/{test}")).status_code == 204
    assert await asyncio.to_thread(testing.run, [], Bridge()) == 2  # nothing ran: not a pass


# --- import -------------------------------------------------------------------


def langfuse_run(n: int) -> list[dict]:
    at = f"2026-12-2{n}T10:00:0"
    messages = [
        {"role": "system", "content": "Be kind.\nThey must only be contacted by email"},
        {"role": "user", "content": "Call me, a@b.com"},
    ]
    tool = {"type": "function", "function": {"name": "send_email", "parameters": {}}}
    return [
        {"id": f"r{n}", "traceId": f"t{n}", "type": "AGENT", "name": "root", "startTime": at + "0Z",
         "endTime": at + "3Z", "parentObservationId": None, "isRootObservation": True,
         "traceName": "support/bot", "input": '{"q": "Call me"}', "output": "done"},
        {"id": f"g{n}", "traceId": f"t{n}", "type": "GENERATION", "name": "llm",
         "startTime": at + "1Z", "endTime": at + "2Z", "parentObservationId": f"r{n}",
         "model": "gpt-x", "modelParameters": '{"temperature": "0", "max_tokens": "inf"}',
         "usageDetails": {"input": 10, "output": 5, "total": 15}, "totalCost": 0.001,
         "input": json.dumps({"messages": messages, "tools": [tool]}),
         "output": json.dumps({"role": "assistant", "content": None, "tool_calls": [
             {"id": "c", "function": {"name": "send_email", "arguments": "{}"}}]})},
    ]  # fmt: skip


async def test_langfuse_runs_are_imported_once_and_can_be_explained(
    app, browser, server, provider, monkeypatch
) -> None:
    asked: list[httpx.Request] = []

    def langfuse(request: httpx.Request) -> httpx.Response:
        asked.append(request)
        if request.headers["authorization"] != httpx.BasicAuth("pk", "sk")._auth_header:
            return httpx.Response(401)
        query = request.url.params
        if "traceId" in query:
            return httpx.Response(
                200, json={"data": langfuse_run(int(query["traceId"][1])), "meta": {}}
            )
        if "cursor" not in query:  # an empty page with a cursor is allowed
            return httpx.Response(200, json={"data": [], "meta": {"cursor": "next"}})
        return httpx.Response(200, json={"data": [langfuse_run(n)[0] for n in (1, 2)], "meta": {}})

    transport = httpx.MockTransport(langfuse)
    monkeypatch.setattr(
        imports, "LangfuseReader", lambda *a: LangfuseReader(*a, transport=transport)
    )
    ann = browser()
    await sign_in(ann, monkeypatch, 1, "ann")
    url = "/api/v1/import/langfuse"
    body = {"url": "https://cloud.langfuse.com", "public_key": "pk", "secret_key": "sk"}
    done = (await ann.post(url, json=body)).json()
    assert done == {"imported": 2, "already_here": 0, "skipped": 0, "can_be_explained": 2,
                    "problem": None}  # fmt: skip
    assert (await ann.post(url, json=body)).json()["already_here"] == 2

    run = (await ann.get("/api/v1/traces")).json()["traces"][0]
    assert (run["agent_name"], run["total_tokens"], run["total_cost_usd"]) == (
        "support_bot",
        15,
        0.001,
    )
    detail = (await ann.get(f"/api/v1/traces/{run['id']}")).json()
    assert "a@b.com" not in json.dumps(detail)
    step = next(s for s in detail["spans"] if s["span_type"] == "llm_call")
    assert step["input_data"]["params"] == {"temperature": 0}
    await ann.put("/api/v1/model-key", json={"provider": "openai", "key": "sk-own-1234"})
    found = await explain(app, ann, step["id"])
    assert [p["text"] for p in found["input_segments"] if p["changed"]] == [
        "They must only be contacted by email"
    ]

    count = len(asked)
    resp = await ann.post(url, json={**body, "url": "http://169.254.169.254"})
    assert (resp.status_code, len(asked)) == (422, count)
    resp = await ann.post(url, json={**body, "secret_key": "wrong"})
    assert "did not accept" in resp.json()["error"]["message"]


async def test_an_explanation_moves_on_when_our_own_count_of_a_model_is_full(
    app, browser, server, monkeypatch
) -> None:
    monkeypatch.setattr(accounts, "_demo_refused_until", {})
    monkeypatch.setattr(accounts, "FREE_GROQ_MODELS", ("second",))
    monkeypatch.setattr(settings, "xai_llm_api_url", "https://api.groq.com/openai/v1/x")
    visitor, db = browser(), app.state.db
    span = (await visitor.post("/api/v1/demo?live=true")).json()["span_id"]
    # Enough calls to begin with, and too few to finish.
    await db.execute("DELETE FROM daily_usage")
    kind = accounts._of_model(settings.xai_llm_model)
    used = settings.demo_calls_per_day - why.MIN_FREE_CALLS
    assert await accounts.spend(db, accounts.EVERYONE, kind, used, settings.demo_calls_per_day)
    details = (await explain(app, visitor, span))["details"]
    assert (details["status"], details["model"]) == ("ok", "second"), details


async def test_visitors_at_the_same_time_get_different_models(app, server, monkeypatch) -> None:
    monkeypatch.setattr(accounts, "_demo_refused_until", {})
    monkeypatch.setattr(accounts, "FREE_GROQ_MODELS", ("second", "third"))
    monkeypatch.setattr(settings, "xai_llm_api_url", "https://api.groq.com/openai/v1/x")
    db, own = app.state.db, settings.xai_llm_model
    given = [await accounts.demo_model(db, f"guest-{n}") for n in "abcd"]
    assert given == [own, "second", "third", own]
    # Each stays on its model, also after others came.
    assert [await accounts.demo_model(db, f"guest-{n}") for n in "abcd"] == given
    # Until that model is nearly used up.
    used = settings.demo_calls_per_day - 5
    assert await accounts.spend(db, accounts.EVERYONE, accounts._of_model("second"), used, 90)
    assert await accounts.demo_model(db, "guest-b") != "second"
