"""Several people in one workspace: invites, roles, and what ends when somebody leaves (ADR-074)."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from httpx import AsyncClient

from dexora.server import why_jobs
from dexora.server.pipeline import _process_trace
from tests.integration.test_accounts import browser, server, sign_in  # noqa: F401

API = "/api/v1"


async def join(owner: AsyncClient, person: AsyncClient, role: str) -> None:
    token = (await owner.post(f"{API}/workspace/invites", json={"role": role})).json()["token"]
    done = await person.post(f"{API}/workspace/join", json={"token": token})
    assert done.status_code == 200, done.text


async def space(person: AsyncClient) -> dict | None:
    return (await person.get(f"{API}/auth/session")).json()["workspace"]


def run(status: str = "completed") -> dict:
    now = "2026-12-30T10:00:00Z"
    step = {
        "id": str(uuid.uuid4()), "name": "choose", "span_type": "llm_call", "model": "m",
        "started_at": now, "ended_at": now, "input_data": {"prompt": "Call or write?"},
        "output_data": {"response": "call"},
    }  # fmt: skip
    return {"id": str(uuid.uuid4()), "agent_name": "a", "status": status, "started_at": now,
            "ended_at": now, "spans": [step]}  # fmt: skip


@pytest.fixture
async def team(browser, server, monkeypatch) -> dict[str, AsyncClient]:  # noqa: F811
    """Ann owns a workspace. Max is a member of it and Vic a viewer."""
    people = {name: browser() for name in ("ann", "max", "vic", "eve")}
    for number, (name, client) in enumerate(people.items(), 1):
        await sign_in(client, monkeypatch, number, name)
    await join(people["ann"], people["max"], "member")
    await join(people["ann"], people["vic"], "viewer")
    return people


async def test_everyone_sees_the_same_runs_and_outsiders_none(team) -> None:
    body = run()
    assert (await team["max"].post(f"{API}/traces/ingest", json=body)).status_code == 201
    for name, status in (("ann", 200), ("max", 200), ("vic", 200), ("eve", 404)):
        got = await team[name].get(f"{API}/traces/{body['id']}")
        assert got.status_code == status, name
    assert [(await space(team[n]))["role"] for n in ("ann", "max", "vic")] == [
        "owner", "member", "viewer",
    ]  # fmt: skip
    seen = (await team["vic"].get(f"{API}/workspace")).json()
    assert [p["login"] for p in seen["people"]] == ["ann", "max", "vic"]


async def test_a_viewer_changes_nothing(team) -> None:
    body = run()
    await team["ann"].post(f"{API}/traces/ingest", json=body)
    span, vic = body["spans"][0]["id"], team["vic"]
    refused = [
        await vic.post(f"{API}/traces/ingest", json=run()),
        await vic.delete(f"{API}/traces/{body['id']}"),
        await vic.post(f"{API}/attribution/compute", json={"span_id": span}),
        await vic.post(f"{API}/keys", json={"name": "x", "scope": "admin"}),
        await vic.post(f"{API}/drift/baseline", json={"agent_name": "a"}),
        await vic.post(f"{API}/demo"),
        await vic.delete(f"{API}/auth/workspace"),
        await vic.delete(f"{API}/model-key"),
        await vic.post(f"{API}/workspace/invites", json={"role": "member"}),
    ]
    assert [r.status_code for r in refused] == [403] * len(refused)
    assert (await space(vic))["tenant_id"] == "gh-1"  # still signed in, in the same workspace


async def test_a_member_works_but_does_not_manage(team) -> None:
    me = team["max"]
    ann = (await me.get(f"{API}/workspace")).json()["people"][0]
    assert (await me.post(f"{API}/keys", json={"name": "app"})).status_code == 201
    for refused in (
        await me.post(f"{API}/workspace/invites", json={"role": "member"}),
        await me.delete(f"{API}/workspace/people/{ann['id']}"),
        await me.put(f"{API}/workspace/people/{ann['id']}", json={"role": "viewer"}),
        await me.put(f"{API}/workspace/settings", json={"explain_failures": True}),
        await me.delete(f"{API}/model-key"),
        await me.delete(f"{API}/auth/workspace"),
    ):
        assert refused.status_code == 403, refused.request.url


async def test_a_key_does_not_give_more_than_its_maker_has(team, browser) -> None:  # noqa: F811
    keys = [
        (await team["max"].post(f"{API}/keys", json={"name": n, "scope": n})).json()["key"]
        for n in ("admin", "ingest")
    ]
    person, app = ({"X-API-Key": k} for k in keys)
    anyone = browser()
    assert (await anyone.get(f"{API}/traces", headers=person)).status_code == 200
    made = await anyone.post(f"{API}/workspace/invites", json={"role": "member"}, headers=person)
    assert made.status_code == 403

    people = (await team["ann"].get(f"{API}/workspace")).json()["people"]
    max_id = next(p["id"] for p in people if p["login"] == "max")
    await team["ann"].put(f"{API}/workspace/people/{max_id}", json={"role": "viewer"})
    assert (await anyone.post(f"{API}/drift/baseline", json={"agent_name": "a"},
                              headers=person)).status_code == 403  # fmt: skip
    assert (await team["ann"].delete(f"{API}/workspace/people/{max_id}")).status_code == 204
    assert (await team["max"].get(f"{API}/traces")).status_code == 401
    assert (await anyone.get(f"{API}/traces", headers=person)).status_code == 401
    # The app he connected keeps recording.
    assert (await anyone.post(f"{API}/traces/ingest", json=run(), headers=app)).status_code == 201


async def test_an_invite_works_once(team, browser) -> None:  # noqa: F811
    token = (await team["ann"].post(f"{API}/workspace/invites", json={})).json()["token"]
    body = {"token": token}
    stranger = await browser().post(f"{API}/workspace/join", json=body)
    assert stranger.status_code == 401
    # Somebody who is in already opens the link: the invite stays for the right person.
    assert (await team["max"].post(f"{API}/workspace/join", json=body)).status_code == 200
    assert (await team["eve"].post(f"{API}/workspace/join", json=body)).status_code == 200
    assert (await team["eve"].post(f"{API}/workspace/join", json=body)).status_code == 404


async def test_two_people_cannot_use_one_invite_at_the_same_time(
    team,
    browser,  # noqa: F811
    monkeypatch,
) -> None:
    fay = browser()
    await sign_in(fay, monkeypatch, 9, "fay")
    token = (await team["ann"].post(f"{API}/workspace/invites", json={})).json()["token"]
    tries = await asyncio.gather(
        *(p.post(f"{API}/workspace/join", json={"token": token}) for p in (fay, team["eve"]))
    )
    assert sorted(t.status_code for t in tries) == [200, 404]


async def test_withdrawn_and_old_invites_do_not_work(app, team) -> None:
    ann, eve = team["ann"], team["eve"]
    token = (await ann.post(f"{API}/workspace/invites", json={})).json()["token"]
    (open_one,) = (await ann.get(f"{API}/workspace")).json()["invites"]
    assert "token" not in open_one
    await ann.delete(f"{API}/workspace/invites/{open_one['id']}")
    assert (await eve.post(f"{API}/workspace/join", json={"token": token})).status_code == 404
    token = (await ann.post(f"{API}/workspace/invites", json={})).json()["token"]
    await app.state.db.execute("UPDATE workspace_invites SET expires_at=now()")
    assert (await eve.post(f"{API}/workspace/join", json={"token": token})).status_code == 404


async def test_people_switch_between_workspaces(team) -> None:
    me = team["max"]
    others = (await space(me))["others"]
    assert [(w["tenant_id"], w["owner"]) for w in others] == [("gh-2", "max"), ("gh-1", "ann")]
    assert (
        await me.post(f"{API}/workspace/switch", json={"tenant_id": "gh-2"})
    ).status_code == 200
    assert ((await space(me))["tenant_id"], (await space(me))["role"]) == ("gh-2", "owner")
    for other in ("gh-4", "default"):
        resp = await me.post(f"{API}/workspace/switch", json={"tenant_id": other})
        assert resp.status_code == 404
    # The owner deletes the workspace: nobody is left in it, and Max keeps his own.
    await me.post(f"{API}/workspace/switch", json={"tenant_id": "gh-1"})
    assert (await team["ann"].delete(f"{API}/auth/workspace")).status_code == 204
    assert (await me.get(f"{API}/traces")).status_code == 401


async def test_people_leave_but_the_owner_stays(team) -> None:
    for name, status in (("vic", 204), ("ann", 404)):
        own = (await team[name].get(f"{API}/workspace")).json()["user_id"]
        resp = await team[name].delete(f"{API}/workspace/people/{own}")
        assert resp.status_code == status, name


async def test_a_workspace_has_a_limit_of_people(team) -> None:
    made = [await team["ann"].post(f"{API}/workspace/invites", json={}) for _ in range(18)]
    assert [m.status_code for m in made] == [201] * 17 + [409]


async def test_failed_runs_are_explained_when_the_owner_wants_it(app, team, monkeypatch) -> None:
    ann, db = team["ann"], app.state.db
    switch = f"{API}/workspace/settings"
    assert (await ann.put(switch, json={"explain_failures": True})).status_code == 409  # no key
    await db.execute(
        "INSERT INTO model_keys (tenant_id, provider, key_encrypted, key_hint)"
        " VALUES ('gh-1', 'groq', 'x', 'abcd')"
    )
    from dexora.server import accounts

    async def key(*_: object) -> tuple[str, str]:
        return "groq", "k"

    monkeypatch.setattr(accounts, "read_model_key", key)

    async def record(status: str) -> str:
        body = run(status)
        await ann.post(f"{API}/traces/ingest", json=body)
        await app.state.task_runner.shutdown()
        if app.state.redis.available:  # the stream worker does not run in tests
            await _process_trace(db, body["id"])
        return body["spans"][0]["id"]

    before = await record("failed")
    assert (await ann.put(switch, json={"explain_failures": True})).status_code == 200
    fine, failed = await record("completed"), await record("failed")
    waiting = [await why_jobs.is_running(db, "gh-1", uuid.UUID(s)) for s in (before, fine, failed)]
    assert waiting == [False, False, True]
