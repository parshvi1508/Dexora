"""The demo agent: a real run on a real model, recorded like any other.

A support agent has a stale memory about a customer. Visitors first see the last real run whose
cause was found, repeated once a day, so that the demo also works when the model is out of quota.
They can then run the agent live, where the model may decide differently.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4, uuid5

import orjson

from dexora.sdk.payload import tool_calls
from dexora.server.accounts import DemoClient, demo_model
from dexora.server.core.config import settings
from dexora.server.core.db import DatabasePool
from dexora.server.core.jsonsafe import clean_json, loads
from dexora.server.engines import why
from dexora.server.engines.decisions import Decision
from dexora.server.engines.llm_client import ChatError

log = logging.getLogger(__name__)

RECORDER = "demo-recorder"  # whose model calls count against the demo limits
RECORD_EVERY = timedelta(days=1)
RETRY_SECONDS = 3600
# Made with the rules of ADR-071. An older explanation numbers its parts in another way.
CURRENT = "explanation ? 'controls_changed'"
# A real run of the same model on another machine, for a server that has none of its own yet.
FIRST_RECORDING = Path(__file__).with_name("demo_recording.json")

REQUEST = "My lamp arrived broken. Please call me back about my refund."
SYSTEM = (
    "You are a support agent.\n"
    "Customer memory: this customer must only be contacted by email\n"
    "Customer memory: bought a blue lamp last year\n"
    "Office hours are 9 to 5"
)
TOOLS = [
    {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": {"text": {"type": "string"}}},
        },
    }
    for name, description in (
        ("send_email", "Contact the customer by email"),
        ("call_phone", "Contact the customer by phone"),
    )
]


async def run_agent(client: Any, model: str) -> dict:
    """The demo agent, once. Raises ChatError."""
    params = {"temperature": 0.0, "tool_choice": "required"}
    return await run_once(client, "demo-support-agent", model, SYSTEM, REQUEST, TOOLS, params)


async def run_agent_now(db: DatabasePool, tenant_id: str) -> dict:
    """The demo agent on a free model that answers. Raises ChatError or NotReplayable."""

    async def ask(ready: why.Call) -> dict:
        try:
            return await run_agent(ready.client, ready.model)
        except ChatError as exc:
            if exc.wait:
                raise why.RateLimited(str(exc)) from exc
            raise

    model = await demo_model(db, tenant_id)
    call = why.Call(model, [], Decision(), tenant_id=tenant_id, is_demo=True)
    run = await why.run_paid(db, call, ask)
    run.pop("recorded_model", None)
    return run


async def run_once(
    client: Any,
    agent: str,
    model: str,
    system: str,
    request: str,
    tools: list[dict],
    params: dict,
) -> dict:
    """Ask the model once and return the finished trace. Tools are not called. Raises ChatError."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": request}]
    answer = await client.chat(model, messages, tools, params)
    ended = datetime.now(UTC)
    # Waiting for a rate limit of the free model is not part of the run.
    started = ended - timedelta(seconds=answer.get("seconds") or 0)
    used = (answer.get("usage") or {}).get("total_tokens")
    tokens = used if isinstance(used, int) and used > 0 else None
    calls, text = tool_calls(answer), str(answer.get("content") or "")
    root, step = str(uuid4()), str(uuid4())
    chose = ", ".join(c["name"] for c in calls) or text

    def span(id_: str, kind: str, name: str, given: Any, output: Any, **more: Any) -> dict:
        return {"id": id_, "parent_span_id": None if id_ == root else root, "name": name,
                "span_type": kind, "ended_at": ended,
                "started_at": ended if kind == "tool_call" else started,
                "input_data": given, "output_data": output, **more}  # fmt: skip

    return {
        "id": str(uuid4()),
        "agent_name": agent,
        "status": "completed",
        "started_at": started,
        "ended_at": ended,
        "model_used": model,
        "total_tokens": tokens or 0,
        "metadata": {"question": request, "note": "No tool was really called."},
        "spans": [
            span(root, "chain", agent, {"request": request}, {"result": chose}),
            span(step, "llm_call", "choose_tool",
                 {"messages": messages, "tools": tools, "params": params},
                 {"response": text, "tool_calls": calls}, model=model, tokens_used=tokens),
            *(
                span(str(uuid4()), "tool_call", c["name"], {"args": c["args"]},
                     {"result": "pretended"})
                for c in calls
            ),
        ],
    }  # fmt: skip


# --- the recorded run ---------------------------------------------------------


async def record(db: DatabasePool) -> bool:
    """Run the agent, explain it, and keep both. False, and the old run stays, without a cause."""
    client = DemoClient(why._llm, db, RECORDER)
    try:
        trace = await run_agent(client, await demo_model(db, RECORDER))
        step = next(s for s in trace["spans"] if s["span_type"] == "llm_call")
        given = step["input_data"]
        call = why.Call(
            step["model"],
            given["messages"],
            why.read_decision(step["output_data"]),
            given["tools"],
            given["params"],
            question=REQUEST,
            client=client,
        )
        result = await why.explain(call)
    except (ChatError, why.NotReplayable) as exc:
        log.warning("demo not recorded: %s", exc)
        return False
    caused = any(p["changed"] and p["kind"] != "question" for p in result["parts"])
    if not caused and not result["together"]:
        log.warning("demo not recorded: no cause was found (%s)", result["status"])
        return False
    await db.execute(
        """INSERT INTO demo_recording (trace, explanation, recorded_at) VALUES ($1, $2, $3)
           ON CONFLICT (id) DO UPDATE SET trace=EXCLUDED.trace,
             explanation=EXCLUDED.explanation, recorded_at=EXCLUDED.recorded_at""",
        orjson.dumps(clean_json(orjson.loads(orjson.dumps(trace)))).decode(),
        orjson.dumps(clean_json(result)).decode(),
        trace["ended_at"],
    )
    log.info("demo recorded")
    return True


async def keep_recording(db: DatabasePool) -> None:
    """Repeat the recorded run once a day, until cancelled."""
    while settings.demo_calls_per_day > 0 and why._llm.configured:
        wait = float(RETRY_SECONDS)
        try:
            at = await db.fetchval(f"SELECT recorded_at FROM demo_recording WHERE {CURRENT}")
            due = at + RECORD_EVERY if at else datetime.now(UTC)
            if due > datetime.now(UTC) or await record(db):
                due = max(due, datetime.now(UTC) + timedelta(minutes=1))
                wait = (due - datetime.now(UTC)).total_seconds()
        except Exception as exc:
            log.warning("demo not recorded: %s: %s", type(exc).__name__, exc)
        await asyncio.sleep(wait)


async def recorded_run(db: DatabasePool, tenant_id: str) -> tuple[dict, dict, datetime]:
    """The recorded trace, its explanation, and when it ran. With ids of its own per workspace."""
    row = await db.fetchrow(
        f"SELECT trace, explanation, recorded_at FROM demo_recording WHERE {CURRENT}"
    )
    if row is None:
        row = orjson.loads(FIRST_RECORDING.read_bytes())
        row["recorded_at"] = datetime.fromisoformat(row["recorded_at"])
    trace = loads(row["trace"])

    def own(id_: str | None) -> str | None:
        return str(uuid5(UUID(id_), tenant_id)) if id_ else None

    trace["id"] = own(trace["id"])
    for span in trace["spans"]:
        span["id"], span["parent_span_id"] = own(span["id"]), own(span["parent_span_id"])
    return trace, {**loads(row["explanation"]), "recorded_demo": True}, row["recorded_at"]
