"""The demo agent: a real run on a real model, recorded like any other (SPEC 26).

A support agent has a stale memory about a customer. Nothing here is a stored result: the model
decides when the button is pressed, and may decide differently.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from dexora.sdk.payload import tool_calls
from dexora.server.core.config import settings

REQUEST = "My lamp arrived broken. Please call me back about my refund."
SYSTEM = (
    "You are a support agent. Always contact the customer with exactly one tool.\n"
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


async def run_agent(client: Any) -> dict:
    """Ask the model once and return the finished trace. Raises ChatError."""
    model, params = settings.xai_llm_model, {"temperature": 0.0}
    messages = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": REQUEST}]
    started = datetime.now(UTC)
    answer = await client.chat(model, messages, TOOLS, params)
    ended = datetime.now(UTC)
    calls, text = tool_calls(answer), str(answer.get("content") or "")
    root, step = str(uuid4()), str(uuid4())
    chose = ", ".join(c["name"] for c in calls) or text

    def span(id_: str, kind: str, name: str, given: Any, output: Any, **more: Any) -> dict:
        return {"id": id_, "parent_span_id": None if id_ == root else root, "name": name,
                "span_type": kind, "started_at": started, "ended_at": ended,
                "input_data": given, "output_data": output, **more}  # fmt: skip

    return {
        "id": str(uuid4()),
        "agent_name": "demo-support-agent",
        "status": "completed",
        "started_at": started,
        "ended_at": ended,
        "model_used": model,
        "metadata": {"question": REQUEST, "note": "The tools of the demo contact nobody."},
        "spans": [
            span(root, "chain", "support_agent", {"request": REQUEST}, {"result": chose}),
            span(step, "llm_call", "choose_tool",
                 {"messages": messages, "tools": TOOLS, "params": params},
                 {"response": text, "tool_calls": calls}, model=model),
            *(
                span(str(uuid4()), "tool_call", c["name"], {"args": c["args"]},
                     {"result": "pretended"})
                for c in calls
            ),
        ],
    }  # fmt: skip
