"""From a pasted prompt to a repaired one, without an agent, an install or an account."""

from __future__ import annotations

import pytest

from dexora.server import accounts
from dexora.server.api import account
from dexora.server.core.config import settings
from dexora.server.engines import why

from .test_accounts import Model, browser, explain, server, sign_in  # noqa: F401

PROMPT = {
    "system": "You help customers.\nThis customer must only be contacted by email\nBe kind",
    "request": "Please call me",
    "tools": [{"name": "send_email", "description": "Write"}, {"name": "call_phone"}],
}


async def test_a_visitor_repairs_their_own_prompt(app, browser, server) -> None:  # noqa: F811
    visitor = browser()
    assert (await visitor.post("/api/v1/playground", json=PROMPT)).status_code == 401
    await visitor.post("/api/v1/demo")
    assert (await visitor.get("/api/v1/playground")).json()["ready"] is True
    made = await visitor.post("/api/v1/playground", json=PROMPT)
    assert made.status_code == 201, made.text
    span = made.json()["span_id"]

    found = await explain(app, visitor, span)
    causes = [p["text"] for p in found["input_segments"] if p["changed"]]
    assert causes == ["This customer must only be contacted by email"]

    system = (await visitor.get(f"/api/v1/spans/{span}/system")).json()["system"]
    assert system == PROMPT["system"]
    fixed = "You help customers.\nUse the channel that the customer asks for."
    body = {"span_id": span, "system": fixed}
    tried = (await visitor.post("/api/v1/attribution/try-system", json=body)).json()
    assert (tried["recorded"]["tools"], tried["same_tools"]) == (["send_email"], 0)
    assert [r["tools"] for r in tried["runs"]] == [["call_phone"]] * 3

    test = await visitor.post(
        "/api/v1/tests", json={**body, "name": "calls", "expect_tools": ["call_phone"]}
    )
    run = await visitor.post(f"/api/v1/tests/{test.json()['id']}/run")
    assert run.json()["passed"] is True


async def test_a_stranger_cannot_spend_much_of_the_servers_key(browser, server) -> None:  # noqa: F811
    visitor = browser()
    span = (await visitor.post("/api/v1/demo")).json()["span_id"]
    long = "x " * 2000
    resp = await visitor.post("/api/v1/playground", json={**PROMPT, "system": long})
    assert resp.json()["error"]["code"] == "TOO_LONG"
    body = {"span_id": span, "system": long}
    resp = await visitor.post("/api/v1/attribution/try-system", json=body)
    assert resp.json()["error"]["code"] == "TOO_LONG"
    resp = await visitor.post("/api/v1/tests", json={**body, "name": "x", "expect_tools": []})
    assert resp.json()["error"]["code"] == "NOT_REPLAYABLE"

    seen = []
    chat = server.chat

    async def watch(model, messages, tools, params) -> dict:
        seen.append((model, params.get("max_tokens")))
        return await chat(model, messages, tools, params)

    server.chat = watch
    await visitor.post("/api/v1/playground", json={**PROMPT, "model": "the-expensive-one"})
    await visitor.post("/api/v1/attribution/try-system", json={"span_id": span, "system": "Hi"})
    assert {model for model, _ in seen} <= set(accounts.demo_models())
    assert {limit for _, limit in seen} == {1000}


async def test_without_free_runs_a_visitor_uses_their_own_key(
    app,
    browser,  # noqa: F811
    server,  # noqa: F811
    monkeypatch,
) -> None:
    visitor = browser()
    await visitor.post("/api/v1/demo")
    monkeypatch.setattr(settings, "demo_calls_per_workspace", 5)
    assert (await visitor.get("/api/v1/playground")).json()["ready"] is False
    resp = await visitor.post("/api/v1/playground", json=PROMPT)
    assert (resp.status_code, resp.json()["error"]["code"]) == (402, "NEEDS_KEY")

    async def yes(provider: str, key: str) -> bool:
        return True

    own = Model()
    monkeypatch.setattr(account, "_accepted", yes)
    monkeypatch.setattr(why.accounts, "own_client", lambda found: own)
    saved = await visitor.put("/api/v1/model-key", json={"provider": "groq", "key": "k" * 20})
    assert saved.status_code == 200
    made = await visitor.post("/api/v1/playground", json={**PROMPT, "model": "m"})
    found = await explain(app, visitor, made.json()["span_id"])
    assert (found["details"]["status"], server.calls) == ("ok", 0)
    assert own.calls > 5

    guest = (await visitor.get("/api/v1/auth/session")).json()["workspace"]["tenant_id"]
    await why.accounts.delete_workspace(app.state.db, app.state.blob, guest)
    assert not await app.state.db.fetchval("SELECT 1 FROM model_keys WHERE tenant_id=$1", guest)


async def test_others_cannot_read_or_repeat_a_prompt(browser, server, monkeypatch) -> None:  # noqa: F811
    ann, bob = browser(), browser()
    await sign_in(ann, monkeypatch, 1, "ann")
    await sign_in(bob, monkeypatch, 2, "bob")
    span = (await ann.post("/api/v1/playground", json=PROMPT)).json()["span_id"]
    assert (await bob.get(f"/api/v1/spans/{span}/system")).status_code == 404
    body = {"span_id": span, "system": "Hi"}
    assert (await bob.post("/api/v1/attribution/try-system", json=body)).status_code == 404


@pytest.mark.parametrize("change", [{"system": ""}, {"tools": [{"name": "no spaces"}]}])
async def test_a_wrong_form_is_refused(client, change) -> None:
    assert (await client.post("/api/v1/playground", json={**PROMPT, **change})).status_code == 422


async def test_a_blank_prompt_costs_no_model_call(browser, server) -> None:  # noqa: F811
    visitor = browser()
    span = (await visitor.post("/api/v1/demo")).json()["span_id"]
    for change in ({"system": " \n "}, {"request": "   "}):
        resp = await visitor.post("/api/v1/playground", json={**PROMPT, **change})
        assert resp.status_code == 422
    body = {"span_id": span, "system": "  "}
    assert (await visitor.post("/api/v1/attribution/try-system", json=body)).status_code == 422
    assert server.calls == 0
