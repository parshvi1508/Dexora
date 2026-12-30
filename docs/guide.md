# Guide

This page shows how to use Dexora with your own agent.

You need a server first. Use the [live site](https://dexora-s608.onrender.com), or [run your own](setup.md).

## Install

```bash
pip install dexora
```

This is the SDK (Python 3.11 or later, two dependencies). It sends traces to a Dexora server, which you run yourself: on your machine with the [quickstart](setup.md#quickstart), or [for free on Render and Neon](../DEPLOYMENT.md#free-setup-render-and-neon).

| Install | Adds |
|---|---|
| `dexora` | SDK: `init`, `log_rag`, `trace`, and the `dexora test` command |
| `dexora[langchain]` | LangChain callback handler |
| `dexora[otel]` | OpenTelemetry span processor |
| `dexora[mcp]` | `dexora mcp`, for coding agents |
| `dexora[server]` | `dexora create-key` and the other key commands |

## Use it in your app

Dexora does not run your agent. The agent stays your own program, and the SDK sends a copy of each step. No agent yet? The **Connect** page has a small one to copy, with a planted mistake to find: [first_agent.py](../frontend/first_agent.py).

### LangChain and LangGraph

```bash
pip install "dexora[langchain]"
```

```python
from dexora import init
from dexora.sdk.adapters.langchain import DexoraCallbackHandler

init(endpoint="http://localhost:8000", api_key="dxr_YOUR_INGEST_KEY", agent_name="myapp")

agent.invoke(inputs, config={"callbacks": [DexoraCallbackHandler()]})
```

The handler records prompts, tools, tool calls, retrieved documents and answers. A run without a retriever has no documents to check against, so its check is skipped.

### OpenTelemetry

```bash
pip install "dexora[otel]"
```

```python
from opentelemetry.sdk.trace import TracerProvider
from dexora import init
from dexora.sdk.adapters.otel_bridge import DexoraSpanProcessor

init(endpoint="http://localhost:8000", api_key="dxr_YOUR_INGEST_KEY", agent_name="myapp")

provider = TracerProvider()
provider.add_span_processor(DexoraSpanProcessor())
```

This records names, timing, errors, models and token counts. OpenTelemetry spans carry no documents, so they get no claim check. In the other direction, **Download OpenTelemetry** on a run gives it as OTLP/JSON for any collector.

### Any Python function

```python
from dexora import trace


@trace(span_type="llm_call")
def choose(model, messages, tools):
    return client.chat.completions.create(model=model, messages=messages, tools=tools)


@trace()
def agent(request: str): ...
```

This records inputs, outputs, errors and timing. **Why?** needs the whole call, so give the function that calls the model `span_type="llm_call"` and arguments named `model`, `messages` and `tools`, and return the response.

For a claim check, call `log_rag` with the documents and the answer.

## Import from Langfuse

On the **Connect** page, choose your Langfuse region and enter the public and secret key of a project. Dexora copies its latest runs, at most 20 at a time. The keys are used once and not stored. Importing again adds only new runs.

- It needs Langfuse Cloud, or a self-hosted Langfuse version 4 whose address is in `LANGFUSE_URLS`.
- **Why?** works on model calls that Langfuse recorded with their messages and model name.
- The import is tested against made-up answers in the documented format, not yet against a real Langfuse project.

## Keep a decision right

Under the cause, **Fix it** repeats the step three times with a prompt you change. When the decision is right, choose **Keep your new prompt as a test**. Or choose **Keep this as a test** to save the call without the cause. A test repeats the saved call three times and passes only when every run is right.

```bash
export DEXORA_ENDPOINT=http://localhost:8000
export DEXORA_ADMIN_KEY=dxr_YOUR_ADMIN_KEY
dexora test                       # exit code 1 when a decision is wrong, 2 when a test could not run
dexora test --system prompt.txt   # try a new system prompt first
```

Each test costs three model calls per run.

## Debug from a coding agent (MCP)

```bash
pip install "dexora[mcp]"
```

```json
{
  "mcpServers": {
    "dexora": {
      "command": "dexora",
      "args": ["mcp"],
      "env": {
        "DEXORA_ENDPOINT": "http://localhost:8000",
        "DEXORA_ADMIN_KEY": "dxr_YOUR_ADMIN_KEY"
      }
    }
  }
}
```

Then ask your coding agent, in the repository of the agent you want to fix:

> Look at the last run of my agent in Dexora. It chose the wrong tool. Find out why, fix the prompt, and prove the fix with a test.

It has a tool for each step: `list_runs`, `get_run`, `why`, `what_if`, `save_test` and `run_tests`, which can try a new system prompt before you ship it. It can also compare with a smaller model, read drift and check an answer. The admin key lets it read everything recorded in that tenant, and recorded text can contain instructions written by others.

## Work together

Signing in with GitHub gives you your own workspace. On **Connect > People**, make an invite link and send it to one person. It works once, for 7 days.

| Role | Can |
|---|---|
| Owner | Everything, also people, the model key and deleting the workspace |
| Member | Record and read runs, ask **Why?**, manage tests and keys |
| Viewer | Read |

Somebody who leaves or is removed loses access at once, also with the personal keys they made there. App keys keep recording. If you are in several workspaces, choose one in the top bar.

## Several teams on one server

A key reads and writes the data of one tenant. A new name makes a new tenant:

```bash
# Or in the page: Connect > Create key > Team. The team's admin key can then manage its own keys.
dexora create-key --tenant acme --scope ingest --name acme-app
dexora create-key --tenant acme --scope admin --name acme-team
```

With Docker, put `docker compose exec api python -m dexora.server.cli` in place of `dexora`. Someone who signs in with GitHub gets a tenant of their own. Without `--tenant`, a key belongs to `default`, as do all keys and traces from before this feature.

- Another tenant's trace answers 404, also when the caller knows its id.
- An admin key of `default` runs the server: only it can read server metrics and the failed-job queue. It does not see the traces of other tenants.
- Whoever runs the server can read everything in its database. The judge, the alert webhook and `RETENTION_DAYS` are the same for all tenants.

## Limits

**Cost**

- One explanation often needs 15 to 30 model calls. It can need about 100 when the model is random. The page shows the number before you start, and a price when it knows one.
- The free Groq plan allowed 100 requests a day for each model on 30 December 2026. That is about three to six explanations.
- `WORKSPACE_CALLS_PER_DAY` limits what one workspace can spend.

**What Why? can explain**

- It needs the same model that your agent used. It never uses another model instead.
- It needs a decision that repeats. If the same prompt gives another result now, Dexora says so and blames nothing.
- It explains one model call at a time. When the cause came from an earlier step, it tells you, and you ask **Why?** on that step.
- It tests at most 12 parts of a prompt. A part is a line or a sentence. When a long part is the cause, Dexora then looks for the sentence inside it.
- It tests parts one by one first. It tests them together only when no single part is the cause. So if one part is the cause, a second cause that needs a partner is not found.
- It does not test the descriptions of your tools.

**Checks**

- Checks compare an answer with the documents, not with the truth.
- In a partial test, most alarms were false. Use a check as a hint where to look.
- Checks run after the answer was given. They do not block it.

**Other**

- The SDK keeps the first 32,000 characters of each document, and 200 documents for each search.
- A workspace has one owner, who can invite up to 19 people. The owner cannot hand it over.
- Teams that use keys have no roles. Everyone with an admin key can do everything in that team.
