"""LangGraph adapter: wraps graph execution with Dexora tracing."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from dexora.sdk.core import DexoraClient, SpanScope, get_client, instrument
from dexora.sdk.payload import derive_qa


class DexoraGraphTracer:
    """Traces LangGraph node executions as spans.

    Usage:
        from dexora.sdk.adapters.langgraph import DexoraGraphTracer
        tracer = DexoraGraphTracer(agent_name="my_graph")
        result = await tracer.run(graph, input_data)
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

    async def run(self, graph: Any, input_data: dict[str, Any], **kwargs: Any) -> Any:
        """Run the graph in a span. Extra arguments such as `config` go to `ainvoke`."""
        scope = SpanScope(self._agent_name, "chain", lambda: self.client)
        scope.record("input_data", lambda: _as_dict(input_data, "input"))
        try:
            with scope:
                result = await graph.ainvoke(input_data, **kwargs)
        except BaseException as exc:
            scope.finish(exc)
            raise
        scope.record("output_data", lambda: _as_dict(result, "output"))
        scope.finish(None, **derive_qa(input_data, result))
        return result

    def trace_node(self, node_name: str, node_type: str = "chain") -> Callable[..., Any]:
        """Decorator that traces one graph node, sync or async."""

        def wrapper(func: Callable[..., Any]) -> Callable[..., Any]:
            return instrument(func, node_name, node_type, client=lambda: self.client)

        return wrapper


def _as_dict(value: Any, key: str) -> dict[str, Any]:
    return value if isinstance(value, dict) else {key: value}
