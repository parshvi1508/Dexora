"""Keys over HTTP: a team manages its own people and apps, and nobody else's."""

from __future__ import annotations

import pytest
from httpx import AsyncClient

KEYS = "/api/v1/keys"


def _auth(key: str) -> dict:
    return {"X-API-Key": key}


@pytest.mark.asyncio
async def test_operator_starts_a_team_that_then_manages_itself(client: AsyncClient) -> None:
    made = await client.post(KEYS, json={"name": "lead", "scope": "admin", "tenant_id": "newteam"})
    assert made.status_code == 201
    lead = _auth(made.json()["key"])

    app_key = (await client.post(KEYS, json={"name": "bot"}, headers=lead)).json()
    assert app_key["tenant_id"] == "newteam" and app_key["scope"] == "ingest"
    listed = (await client.get(KEYS, headers=lead)).json()
    assert {k["name"] for k in listed["keys"]} >= {"lead", "bot"}
    assert {k["tenant_id"] for k in listed["keys"]} == {"newteam"}
    assert app_key["key"] not in str(listed) and "key_hash" not in str(listed)

    bot_id = next(k["id"] for k in listed["keys"] if k["name"] == "bot" and not k["revoked_at"])
    assert (await client.get(KEYS, headers=_auth(app_key["key"]))).status_code == 403
    assert (await client.delete(f"{KEYS}/{bot_id}", headers=lead)).status_code == 204
    assert (await client.get(KEYS, headers=_auth(app_key["key"]))).status_code == 401


@pytest.mark.asyncio
async def test_a_team_cannot_reach_other_teams_keys(client: AsyncClient, make_api_key) -> None:
    a = _auth(await make_api_key(scope="admin", tenant_id="tenant-a"))
    b = _auth(await make_api_key(scope="admin", tenant_id="tenant-b"))
    b_id = (await client.get(KEYS, headers=b)).json()["current_key_id"]
    assert (await client.delete(f"{KEYS}/{b_id}", headers=a)).status_code == 404
    for tenant in ("tenant-b", "default"):
        body = {"name": "x", "scope": "admin", "tenant_id": tenant}
        assert (await client.post(KEYS, json=body, headers=a)).status_code == 403


@pytest.mark.asyncio
async def test_nobody_locks_themselves_out(client: AsyncClient) -> None:
    me = (await client.get(KEYS)).json()["current_key_id"]
    assert (await client.delete(f"{KEYS}/{me}")).status_code == 409
    assert (await client.post(KEYS, json={"name": "bootstrap"})).status_code == 422
    assert (
        await client.post(KEYS, json={"name": "x", "tenant_id": "Bad Name"})
    ).status_code == 422
