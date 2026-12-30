"""Keep a cause that was found as a test, so that the wrong decision cannot come back."""

from __future__ import annotations

import uuid
from typing import Any

import orjson

from dexora.server.accounts import FREE_CHARS
from dexora.server.core.blob import BlobStore
from dexora.server.core.db import DatabasePool
from dexora.server.core.jsonsafe import clean_json, loads
from dexora.server.engines.decisions import Decision, arguments
from dexora.server.engines.why import (
    RUNS,
    Call,
    NotReplayable,
    _repeat,
    compare,
    load_call,
    numbered_parts,
    run_paid,
    without,
)

MAX_TESTS = 200


def judge(decision: Decision, expect: dict) -> str | None:
    """What is wrong with a decision, or None when it is right."""
    tools = expect.get("tools")
    if tools is not None and list(decision.tools) != sorted(tools):
        return f"called {', '.join(decision.tools) or 'no tool'}, not {', '.join(tools) or 'none'}"
    for name, wanted in (expect.get("args") or {}).items():
        given = [v for (_, _, path), v in arguments(decision).items() if path == name]
        if not any(_is(v, wanted) for v in given):
            return f"{name} is {', '.join(map(str, given)) or 'missing'}, not {wanted}"
    said = " ".join([decision.text, orjson.dumps(decision.calls).decode()]).lower()
    if (need := expect.get("must_contain")) and need.lower() not in said:
        return f"does not contain {need!r}"
    if (ban := expect.get("must_not_contain")) and ban.lower() in said:
        return f"contains {ban!r}"
    return None


def _is(value: Any, wanted: str) -> bool:
    """Whether an argument has the value that a person typed."""
    if isinstance(value, bool):
        return wanted.strip().lower() == str(value).lower()
    if isinstance(value, (int, float)):
        try:
            return float(wanted) == value
        except ValueError:
            return False
    return str(value).casefold().split() == wanted.casefold().split()


def with_system(messages: list[dict], system: str) -> list[dict]:
    """The messages with another system prompt in the place of the recorded one."""
    rest = [m for m in messages if m["role"] != "system"]
    return [{"role": "system", "content": system}, *rest]


def system_of(messages: list[dict]) -> str | None:
    texts = [m["content"] for m in messages if m["role"] == "system"]
    return "\n\n".join(texts) if texts and all(isinstance(t, str) for t in texts) else None


async def try_system(db: DatabasePool, call: Call, system: str) -> dict:
    """Repeat a step with another system prompt. Raises NotReplayable."""
    messages = with_system(call.messages, system)
    return await run_paid(db, call, lambda ready: compare(ready, messages, ready.model))


async def save_test(
    db: DatabasePool,
    blob: BlobStore | None,
    tenant_id: str,
    span_id: uuid.UUID,
    name: str,
    remove: list[int],
    expect: dict,
    system: str | None = None,
) -> uuid.UUID | None:
    """Store the call of a step, without some parts or with another system prompt.

    None when the workspace is full."""
    call = await load_call(db, blob, span_id)
    if call is None:
        raise NotReplayable("This step does not exist.")
    if system and call.is_demo and len(system) > FREE_CHARS:
        raise NotReplayable(f"In the demo, a prompt may have {FREE_CHARS} characters.")
    removed = await numbered_parts(db, call, span_id, remove)
    messages = with_system(call.messages, system) if system else call.messages
    stored = {
        "model": call.model,
        "messages": without(messages, removed),
        "tools": call.tools,
        "params": call.params,
    }
    return await db.fetchval(
        """INSERT INTO decision_tests (tenant_id, name, call, removed, expect, is_demo)
           SELECT $1, $2, $3, $4, $5, $6
           WHERE (SELECT count(*) FROM decision_tests WHERE tenant_id=$1) < $7
           RETURNING id""",
        tenant_id,
        name,
        orjson.dumps(clean_json(stored)).decode(),
        orjson.dumps(clean_json([p.text for p in removed])).decode(),
        orjson.dumps(clean_json(expect)).decode(),
        call.is_demo,
        MAX_TESTS,
    )


async def run_test(
    db: DatabasePool, tenant_id: str, row: Any, system: str | None, model: str | None
) -> dict:
    """Repeat a saved call and judge every run. Raises NotReplayable."""
    stored, expect = loads(row["call"]), loads(row["expect"])
    if row["is_demo"] and (system or model):
        raise NotReplayable("A test of the demo runs only as it was saved.")
    messages = with_system(stored["messages"], system) if system else stored["messages"]
    call = Call(
        model or stored["model"],
        messages,
        Decision(),
        stored["tools"],
        stored["params"],
        tenant_id=tenant_id,
        is_demo=row["is_demo"],
    )

    async def repeat(ready: Call) -> dict[str, Any]:
        return {"runs": await _repeat(ready, messages, RUNS), "model": ready.model}

    done = await run_paid(db, call, repeat)
    runs = done["runs"]
    if len(runs) < RUNS:
        raise NotReplayable("The model did not answer every run. Try again later.")
    problems = [judge(r, expect) for r in runs]
    result = {
        "passed": not any(problems),
        "right": problems.count(None),
        "runs": [{**r.summary(), "problem": p} for r, p in zip(runs, problems)],
        "model": done["model"],
        "changed_system": bool(system),
    }
    if not system and not model:  # a trial of something else is not the state of the test
        await db.execute(
            "UPDATE decision_tests SET last_result=$2, last_run_at=now() WHERE id=$1",
            row["id"],
            orjson.dumps(clean_json(result)).decode(),
        )
    return result
