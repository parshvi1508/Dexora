"""The MCP tools against the real API."""

from __future__ import annotations

import json

import httpx
import pytest

pytest.importorskip("mcp")

from mcp import Client  # noqa: E402

from dexora import mcp_server  # noqa: E402

from .test_why_flow import MEMORY, run  # noqa: E402, F401


@pytest.fixture
def connected(app, client, monkeypatch):
    def to_app() -> httpx.AsyncClient:
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test/api/v1/",
            headers=dict(client.headers),
        )

    monkeypatch.setattr(mcp_server, "_client", to_app)
    monkeypatch.setattr(mcp_server, "POLL_SECONDS", 0.05)


async def call(tool: str, /, **arguments) -> dict:
    async with Client(mcp_server.server) as session:
        result = await session.call_tool(tool, arguments)
    assert not result.is_error, result.content
    return json.loads(result.content[0].text)


async def test_a_coding_agent_finds_the_cause(connected, run) -> None:  # noqa: F811
    runs = (await call("list_runs", agent_name="support"))["runs"]
    steps = (await call("get_run", run_id=runs[0]["id"]))["steps"]
    step = next(s["step_id"] for s in steps if s["type"] == "llm_call")

    found = await call("why", step_id=step)
    assert (found["status"], [p["text"] for p in found["caused_by"]]) == ("ok", [MEMORY])
    part = found["caused_by"][0]["part"]
    without = await call("what_if", step_id=step, remove_parts=[part])
    assert without["runs"][0]["tools"] == ["call_phone"]
    assert (await call("try_smaller_model", step_id=step, model="tiny"))["same_tools"] == 0
    assert (await call("drift", agent_name="support"))["has_baseline"] is False


async def test_a_coding_agent_keeps_the_fix(connected, run) -> None:  # noqa: F811
    assert (await call("run_tests")) == {"all_passed": False, "tests": []}
    runs = (await call("list_runs", agent_name="support"))["runs"]
    steps = (await call("get_run", run_id=runs[0]["id"]))["steps"]
    step = next(s["step_id"] for s in steps if s["type"] == "llm_call")
    part = (await call("why", step_id=step))["caused_by"][0]["part"]

    right = {"step_id": step, "expect_tools": ["call_phone"]}
    await call("save_test", name="fixed", remove_parts=[part], **right)
    assert (await call("run_tests"))["all_passed"] is True
    await call("save_test", name="still wrong", **right)
    done = await call("run_tests")
    assert done["all_passed"] is False
    assert {t["name"]: t["passed"] for t in done["tests"]} == {"fixed": True, "still wrong": False}


async def test_errors_are_told_to_the_agent(connected) -> None:
    async with Client(mcp_server.server) as session:
        missing = {"run_id": "00000000-0000-0000-0000-000000000000"}
        result = await session.call_tool("get_run", missing)
        names = {t.name for t in (await session.list_tools()).tools}
    assert result.is_error
    assert "not found" in result.content[0].text.lower()
    assert names == {
        "list_runs", "get_run", "why", "what_if", "drift", "try_smaller_model", "check_answer",
        "save_test", "run_tests",
    }  # fmt: skip


def test_needs_a_key(monkeypatch, capsys) -> None:
    monkeypatch.delenv("DEXORA_ADMIN_KEY", raising=False)
    assert mcp_server.run() == 1
    assert "DEXORA_ADMIN_KEY" in capsys.readouterr().err
