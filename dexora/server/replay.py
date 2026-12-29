"""Failure replay: the inputs that produced a trace, ready to feed to the agent again."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from dexora.server.models.trace import TraceDetail

REPLAY_BUNDLE_VERSION = 1


def build_replay_bundle(trace: TraceDetail) -> dict[str, Any]:
    """Inputs, outputs and span tree in start order, with the first error pulled out."""
    data = trace.model_dump(mode="json")
    spans = sorted(data["spans"], key=lambda s: (s["started_at"], s["id"]))
    for s in spans:
        s["errored"] = bool(s["metadata"].get("error"))
    failing = next((s for s in spans if s["errored"]), None)
    return {
        "bundle_version": REPLAY_BUNDLE_VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "trace_id": data["id"],
        "agent_name": data["agent_name"],
        "status": data["status"],
        "started_at": data["started_at"],
        "ended_at": data["ended_at"],
        "model_used": data["model_used"],
        "total_tokens": data["total_tokens"],
        "is_reproducible_failure": data["status"] == "failed",
        "failure": failing
        and {
            "span_id": failing["id"],
            "name": failing["name"],
            "error": failing["metadata"]["error"],
        },
        "replay_inputs": [
            {k: s[k] for k in ("name", "span_type", "input_data")} | {"span_id": s["id"]}
            for s in spans
            if s["parent_span_id"] is None
        ],
        "spans": spans,
    }
