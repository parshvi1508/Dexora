"""Rate limits: one team must not use up the requests of another behind the same proxy."""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from dexora.server.core.ratelimit import RateLimiter

GOOD = {"key-a", "key-b"}


def _client(limit: int = 5) -> TestClient:
    app = FastAPI()
    app.middleware("http")(RateLimiter(limit))

    @app.get("/api/v1/thing")
    async def thing(request: Request) -> dict:
        if request.headers.get("x-api-key") not in GOOD:
            raise HTTPException(401)
        request.state.key_accepted = True
        return {}

    @app.get("/api/v1/open")
    async def open_to_all() -> dict:
        return {}

    return TestClient(app)


def _get(client: TestClient, key: str, path: str = "/api/v1/thing") -> int:
    return client.get(path, headers={"X-API-Key": key}).status_code


def test_a_busy_key_does_not_block_another() -> None:
    client = _client()
    assert _get(client, "key-b") == 200
    codes = [_get(client, "key-a") for _ in range(10)]
    assert codes.count(200) == 6  # the first one still counts against the address
    assert codes[-1] == 429
    assert _get(client, "key-b") == 200


def test_made_up_keys_share_the_budget_of_their_address() -> None:
    client = _client()
    assert [_get(client, f"guess-{i}") for i in range(7)] == [401] * 5 + [429] * 2


def test_an_open_endpoint_does_not_give_a_made_up_key_its_own_budget() -> None:
    client = _client()
    codes = [_get(client, "guess", "/api/v1/open") for _ in range(7)]
    assert codes == [200] * 5 + [429] * 2


def test_visitors_behind_one_proxy_have_their_own_budgets() -> None:
    app = FastAPI()
    app.middleware("http")(RateLimiter(2, ip_header="cf-connecting-ip"))

    @app.get("/api/v1/open")
    async def open_to_all() -> dict:
        return {}

    client = TestClient(app)

    def visit(address: str, forged: str = "") -> int:
        headers = {"CF-Connecting-IP": address, "X-Forwarded-For": forged}
        return client.get("/api/v1/open", headers=headers).status_code

    # An address that the visitor made up does not give a new budget.
    assert [visit("192.0.2.1", f"198.51.100.{n}") for n in range(3)] == [200, 200, 429]
    assert visit("192.0.2.2") == 200
