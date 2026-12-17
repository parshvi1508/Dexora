"""LangChain adapter: thin callback wrapper around SDK tracing."""

from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

from langchain_core.callbacks import BaseCallbackHandler

from dexora.sdk.core import DexoraClient, SpanContext, _current_span, get_client

logger = logging.getLogger(__name__)


class DexoraCallbackHandler(BaseCallbackHandler):
    """LangChain callback handler that emits Dexora traces.

    Usage:
        from dexora.sdk.adapters.langchain import DexoraCallbackHandler
        handler = DexoraCallbackHandler()
        chain.invoke(input, config={"callbacks": [handler]})
    """

    def __init__(self, client: DexoraClient | None = None) -> None:
        self._client = client
        self._trace_id: str | None = None
        self._span_stack: list[SpanContext] = []

    @property
    def client(self) -> DexoraClient:
        return self._client or get_client()

    def on_chain_start(self, serialized: dict[str, Any] | None, inputs: dict[str, Any], **kwargs: Any) -> None:
        if self._trace_id is None:
            self._trace_id = self.client.start_trace()
        parent = _current_span.get()
        name = (serialized or {}).get("name") or kwargs.get("name", "chain")
        span = SpanContext(
            trace_id=self._trace_id,
            parent_span_id=parent.span_id if parent else None,
            name=name,
            span_type="chain",
            input_data=_truncate(inputs),
        )
        self._span_stack.append(span)
        _current_span.set(span)

    def on_chain_end(self, outputs: dict[str, Any], **kwargs: Any) -> None:
        if not self._span_stack:
            return
        span = self._span_stack.pop()
        span.output_data = _truncate(outputs)
        self.client._add_span(span.trace_id, span)
        if not self._span_stack:
            self.client.end_trace(self._trace_id or "", "completed")
            self._trace_id = None

    def on_llm_start(self, serialized: dict[str, Any] | None, prompts: list[str], **kwargs: Any) -> None:
        parent = _current_span.get()
        name = (serialized or {}).get("name") or kwargs.get("name", "llm")
        span = SpanContext(
            trace_id=self._trace_id or "",
            parent_span_id=parent.span_id if parent else None,
            name=name,
            span_type="llm_call",
            input_data={"prompts": [p[:4000] for p in prompts]},
            model=kwargs.get("invocation_params", {}).get("model_name") or kwargs.get("model_name"),
        )
        self._span_stack.append(span)

    def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        if not self._span_stack:
            return
        span = self._span_stack.pop()
        span.output_data = {"response": repr(response)[:500]}
        if hasattr(response, "llm_output") and response.llm_output:
            usage = response.llm_output.get("token_usage", {})
            span.tokens_used = usage.get("total_tokens")
        self.client._add_span(span.trace_id, span)

    def on_tool_start(self, serialized: dict[str, Any] | None, input_str: str, **kwargs: Any) -> None:
        parent = _current_span.get()
        name = (serialized or {}).get("name") or kwargs.get("name", "tool")
        span = SpanContext(
            trace_id=self._trace_id or "",
            parent_span_id=parent.span_id if parent else None,
            name=name,
            span_type="tool_call",
            input_data={"input": input_str[:500]},
        )
        self._span_stack.append(span)

    def on_tool_end(self, output: str, **kwargs: Any) -> None:
        if not self._span_stack:
            return
        span = self._span_stack.pop()
        span.output_data = {"output": output[:500]}
        self.client._add_span(span.trace_id, span)

    def on_chain_error(self, error: BaseException, **kwargs: Any) -> None:
        if self._span_stack:
            span = self._span_stack.pop()
            span.metadata["error"] = str(error)
            self.client._add_span(span.trace_id, span)
        if not self._span_stack and self._trace_id:
            self.client.end_trace(self._trace_id, "failed")
            self._trace_id = None


def _truncate(data: Any, max_len: int = 4000) -> dict[str, Any]:
    try:
        return {k: repr(v)[:max_len] for k, v in (data if isinstance(data, dict) else {"data": data}).items()}
    except Exception:
        return {"error": "truncation failed"}
