"""LangGraph adapter: wraps graph execution with Dexora tracing."""

from __future__ import annotations

import logging
from typing import Any

from dexora.sdk.core import DexoraClient, SpanContext, _current_span, get_client

logger = logging.getLogger(__name__)


class DexoraGraphTracer:
    """Traces LangGraph node executions as spans.

    Usage:
        from dexora.sdk.adapters.langgraph import DexoraGraphTracer
        tracer = DexoraGraphTracer(agent_name="my_graph")
        result = tracer.run(graph, input_data)
    """

    def __init__(
        self,
        agent_name: str = "langgraph",
        client: DexoraClient | None = None,
    ) -> None:
        self._agent_name = agent_name
        self._client = client

    @property
    def client(self) -> DexoraClient:
        return self._client or get_client()

    async def run(self, graph: Any, input_data: dict[str, Any]) -> Any:
        trace_id = self.client.start_trace()

        root_span = SpanContext(
            trace_id=trace_id,
            name=self._agent_name,
            span_type="chain",
            input_data=_safe_truncate(input_data),
        )
        token = _current_span.set(root_span)

        try:
            result = await graph.ainvoke(input_data)
            root_span.output_data = _safe_truncate(result)
            self.client._add_span(trace_id, root_span)
            self.client.end_trace(trace_id, "completed")
            return result
        except Exception as exc:
            root_span.metadata["error"] = str(exc)
            self.client._add_span(trace_id, root_span)
            self.client.end_trace(trace_id, "failed")
            raise
        finally:
            _current_span.reset(token)

    def trace_node(self, node_name: str, node_type: str = "chain") -> Any:
        """Returns a wrapper that traces a single graph node."""

        def wrapper(func: Any) -> Any:
            async def traced(*args: Any, **kwargs: Any) -> Any:
                parent = _current_span.get()
                span = SpanContext(
                    trace_id=parent.trace_id if parent else "",
                    parent_span_id=parent.span_id if parent else None,
                    name=node_name,
                    span_type=node_type,
                    input_data=_safe_truncate(kwargs or args),
                )
                tok = _current_span.set(span)
                try:
                    result = await func(*args, **kwargs)
                    span.output_data = _safe_truncate(result)
                    return result
                except Exception as exc:
                    span.metadata["error"] = str(exc)
                    raise
                finally:
                    if parent and parent.trace_id:
                        self.client._add_span(parent.trace_id, span)
                    _current_span.reset(tok)

            return traced
        return wrapper


def _safe_truncate(data: Any, max_len: int = 500) -> dict[str, Any]:
    try:
        if isinstance(data, dict):
            return {k: repr(v)[:max_len] for k, v in data.items()}
        return {"data": repr(data)[:max_len]}
    except Exception:
        return {"error": "truncation failed"}
