# 25: Back to the blueprint

Dexora is a causal debugger for AI agents (SPEC 00): it shows why an agent chose a tool or an answer.
Where this file disagrees with SPEC 22 or 24, this file wins. SPEC 26 adds sign-in, import and tests.

## The flow
run recorded -> a signal says look here (failed run, unsupported claim, drift) -> **Why?** on an LLM step -> the part of the prompt that changed the decision -> what happens without it.

## 1. Recording (SDK)
An LLM call can only be replayed if all of it was recorded. `llm_call` spans hold, in OpenAI chat format:
`input_data = {"messages": [...], "tools": [...], "params": {...}}`, `output_data = {"response": str, "tool_calls": [{"name", "args"}]}`, and `model`.
- LangChain and LangGraph: from the chat model callback.
- `@trace(span_type="llm_call")`: from arguments named `messages`, `tools` and `model`, and from the returned response.

## 2. Why? (`dexora/server/engines/why.py`)
Remove one part of the prompt, run the same call again, see if the decision changes.
- **Same model, or no result.** The model of the span is used. If the endpoint does not serve it, the result is an error that says so. No substitute model, no text-overlap score.
- **Control runs first.** The unchanged call runs 3 times. If those runs do not give the recorded decision, the status is `not_reproduced` and no part is blamed.
- **Parts.** Retrieved documents found in the prompt, tool results, and the lines of every message. At most 12.
- **Decision.** The tool names, when the step called tools. Otherwise the text of the answer.
- **Effect.** Share of runs in which the decision changed (tools), or loss of word overlap compared with the control runs (text). A change is confirmed with 2 more runs.
- **Memory influence** (ADR-022): effect of retrieved parts divided by the effect of the question.
- **Redundant causes.** Two documents that say the same hide each other. So all retrieved parts are also removed together once.

## 3. Drift
Compares the last runs of an agent with a baseline the user sets. Two distributions: which tools it calls (free) and which kind of prompt part decides (needs Why? results).
An alert needs KL above `DRIFT_KL_THRESHOLD` **and** a G-test at 0.1%, so that a small sample is not an alarm. One open alert per agent; it closes when the behaviour returns.

## 4. Router
Advice only. The existing rules rate each LLM step from 1 to 5. **Test it** replays the step on the smaller model and reports whether the decision stays the same. Nothing is rerouted.

## 5. RAG checker
A signal, not the product: an unsupported answer links to **Why?** on the step that wrote it.

## 6. UI
Home is the list of runs. Then Drift, Checks, Try, Health.

## 7. MCP
`dexora mcp` (extra `dexora[mcp]`) is a stdio MCP server over the REST API, so that a coding agent can debug another agent: `list_runs`, `get_run`, `why`, `what_if`, `drift`, `try_smaller_model`, `check_answer`.

## Gate
On planted causes with a real model, the part named first is the planted one in more than 70% of the cases, and more often than plain text overlap finds it. The result is recorded in `evals/README.md`, also when it fails.
