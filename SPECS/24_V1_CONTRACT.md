# 24: V1 Contract

Promise: self-host Dexora, add one handler, see which claims in a RAG answer the retrieved documents do not support.
This file is the interface between SDK, server, detector and UI. Where it disagrees with SPEC 22, this file wins for v1.

## Out of scope for v1
(SPEC 25 brought drift and router advice back.) (SPEC 26 brought GitHub sign-in.) Kaggle attention, R2 as a default, CI gate action. Tenant isolation by API key and the OTel bridge are in (ADR-067, ADR-064). Existing code stays, hidden from the main UI and off by default.

## 1. SDK to server: span payloads
Values are JSON (strings, numbers, lists, objects), not `repr()` output, whenever the value is JSON-able.

| Span | `input_data` | `output_data` |
|---|---|---|
| `retrieval` | `{"query": str}` | `{"documents": [{"id": str or null, "content": str, "metadata": {}}]}` |
| `llm_call` | `{"messages": [...], "tools": [...], "params": {...}}` in OpenAI chat format. Older: `{"prompts": [str]}` or decorator args/kwargs | `{"response": str, "tool_calls": [{"name", "args"}]}` |
| `tool_call` | `{"input": ...}` | `{"output": ...}` |
| `chain` | `{"args": [...], "kwargs": {...}}`, or the LangChain input object | `{"result": ...}`, or the LangChain output object |

- `metadata.error` holds the error text of a failed span. A trace whose root span failed has status `failed`.
- One string is capped at 32,000 characters. When anything was cut, span `metadata.truncated = true`.
- Trace `metadata.question` and `metadata.answer` (strings) are optional and take priority over inference.
- Helper: `client.log_rag(question, documents, answer, model=None, metadata=None) -> trace_id` emits a full RAG trace with no framework. `documents` is a list of str, dict or LangChain Document.

## 2. How the server builds a check
- documents: `documents` of every `retrieval` span, in start order.
- question: `metadata.question`, else `query` of the first retrieval span.
- answer: `metadata.answer`, else `response` of the last `llm_call` span.
- No documents or no answer: status `skipped` with a reason in `error`.

## 3. Detector (`dexora/server/engines/faithfulness.py`)
```python
@dataclass
class Claim:   text: str; verdict: str; doc_index: int | None; quote: str | None; reason: str
@dataclass
class CheckResult:  verdict: str; faithfulness: float; claims: list[Claim]; judge_model: str
                    # .to_dict() returns plain JSON types
class JudgeError(Exception): retryable: bool
async def check_faithfulness(question: str, answer: str, documents: list[dict], client=None) -> CheckResult
def judge_available() -> bool
async def close_judge() -> None
```
- Claim verdicts: `supported` (quote found in the cited document), `unsupported` (documents contradict it or do not contain it), `unverified` (not confirmed: the quote is not in the documents or shows a different number, the judge skipped a sentence with a number, or no evidence was found in documents the SDK had cut).
- Result verdict: `unsupported` if any claim is unsupported, else `unverified` if any is unverified, else `supported`. An answer with no factual claims (a refusal) is `no_claims` with faithfulness 1.0.
- faithfulness = supported / total claims.
- Any judge failure raises `JudgeError`. Never return a made-up score.

## 4. Check object (API)
```json
{"trace_id": "uuid", "agent_name": "str", "status": "pending|running|completed|error|skipped",
 "verdict": "supported|unsupported|unverified|no_claims|null", "faithfulness": 0.5,
 "claims": [{"text": "", "verdict": "", "doc_index": 0, "quote": "", "reason": ""}],
 "question": "str|null", "answer": "str|null",
 "documents": [{"id": null, "content": "", "metadata": {}}],
 "error": "str|null", "judge_model": "str|null", "attempts": 1,
 "created_at": "iso", "completed_at": "iso|null"}
```
| Endpoint | Scope | Notes |
|---|---|---|
| `GET /api/v1/checks?verdict=&status=&agent_name=&limit=&cursor=` | admin | `{"checks": [...], "next_cursor": str or null, "judge_enabled": bool, "counts": {"supported": n, "unsupported": n, "unverified": n, "no_claims": n, "pending": n, "error": n, "skipped": n}}`. List items omit `documents`. `pending` includes `running` |
| `GET /api/v1/traces/{id}/check` | admin | full object; 404 `CHECK_NOT_FOUND` when the trace has none |
| `POST /api/v1/traces/{id}/check` | admin | re-queue; 202 with the object; 409 `JUDGE_DISABLED` when off |
| `POST /api/v1/check` | ingest | body `{question, answer, documents}`; runs now and returns `{verdict, faithfulness, claims, judge_model}`; 502 `JUDGE_FAILED`; stores nothing |
| `DELETE /api/v1/traces/{id}` | admin | 204; removes trace, spans, attributions, check |

Existing: `GET /api/v1/traces` returns `{traces, total, next_cursor}`; trace status is `running|completed|failed`. Errors are `{"error": {"code", "message", "detail"}}`. WebSocket `/api/v1/ws/traces?token=` needs an admin key; events `trace:new` and `check:ready` (`{trace_id, verdict, faithfulness}`).

## 5. Settings (env)
`JUDGE_ENABLED` (false), `JUDGE_API_URL`, `JUDGE_API_KEY`, `JUDGE_MODEL`, `JUDGE_TIMEOUT_SECONDS`, `JUDGE_JSON_MODE`, `CHECK_MAX_ATTEMPTS`, `CHECK_CONCURRENCY`, `ALERT_WEBHOOK_URL`, `ALERT_WEBHOOK_SECRET`, `AUTO_ATTRIBUTION_ENABLED` (false), `RETENTION_DAYS` (0 = keep), `RATE_LIMIT_PER_MINUTE`, `INGEST_RATE_LIMIT_PER_MINUTE`, `TRUST_PROXY_HEADERS` (false).
The judge is off by default because it sends questions, documents and answers to `JUDGE_API_URL`. That URL can be a local OpenAI-compatible server, which needs no key.

## 6. Security rules
- A trace belongs to the key that created it. Another ingest key posting the same trace id gets 409 `TRACE_CONFLICT`.
- UI treats every API value as untrusted text.
- Admin keys never go in page URLs.
