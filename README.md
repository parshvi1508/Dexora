# Dexora

Dexora shows why an AI agent chose a tool or an answer.

You run it on your own machine or server. The SDK records every step of your agent. On a step where a model decided, ask **Why?** Dexora then repeats that call without one part of the prompt at a time, and shows which part changed the decision.

Example: a support agent sends an email to a customer who asked for a phone call. Dexora repeats the call without the memory "User prefers email". The agent now calls. That memory was the cause.

| Page | What it answers |
|---|---|
| Runs | What did the agent do, step by step? |
| Why? | Which part of the prompt made it decide that, and what happens without it? |
| Drift | Does it still use its tools as it did before? |
| Checks | Which claims in an answer do the retrieved documents not support? |

A run also shows which steps look easy enough for a smaller model, with a button to test that. Coding agents can use all of this over [MCP](#debug-from-a-coding-agent-mcp).

## Limits

- **Why? costs model calls.** One explanation often takes 15 or more calls to `XAI_LLM_API_URL`, and sends the recorded prompt there. On 30 December 2026 the free Groq plan allowed 100 requests a day per model, which is about five explanations.
- **It needs the same model.** That URL must serve the model your agent used. Dexora does not use another model in its place.
- **It needs a decision that repeats.** If the unchanged prompt gives another result now, Dexora says so and blames nothing.
- **It tests at most 12 parts, one at a time.** Parts that only matter together are missed, except retrieved documents, which are also removed all at once.
- **Accuracy is not proven.** The test methods and results so far are in [evals/README.md](https://github.com/parshvi1508/Dexora/blob/master/evals/README.md). The judge behind Checks raised many false alarms in a partial test, so use a check as a hint where to look.
- **Checks compare with the documents, not the truth.** They run after the answer was given, and do not block it.
- **Long text is cut.** The SDK keeps the first 32,000 characters of each document and 200 documents per retrieval.
- **Tenants, not logins.** Each API key belongs to one tenant and sees only that tenant's data. There are no user accounts, passwords or roles inside a tenant: everyone with its admin key sees all of its runs.

## Install

```bash
pip install dexora
```

This is the SDK (Python 3.11 or later, two dependencies). It sends traces to a Dexora server, which you run yourself: on your machine with the quickstart below, or [for free on Render and Neon](https://github.com/parshvi1508/Dexora/blob/master/DEPLOYMENT.md#free-setup-render-and-neon).

| Install | Adds |
|---|---|
| `dexora` | SDK: `init`, `log_rag`, `trace` |
| `dexora[langchain]` | LangChain callback handler |
| `dexora[otel]` | OpenTelemetry span processor |
| `dexora[mcp]` | `dexora mcp`, for coding agents |
| `dexora[server]` | `dexora create-key` and the other key commands |

## Where to run the server

| You want | Do this |
|---|---|
| A public URL, free | [Render and Neon](https://github.com/parshvi1508/Dexora/blob/master/DEPLOYMENT.md#free-setup-render-and-neon). Nothing runs on your machine |
| Your machine, with Docker | [Quickstart](#quickstart) |
| Your machine, without Docker | [Without Docker](#without-docker) |

The server serves both the API and the web page, so there is one thing to deploy. Postgres is required. Redis is optional.

## Quickstart

You need Docker with Compose, and Python 3.11 or later for the SDK.

**1. Get the code**

```bash
git clone https://github.com/parshvi1508/Dexora.git
cd Dexora
cp .env.example .env
```

**2. Make the secrets**

```bash
python -c "import secrets as s; print(f'POSTGRES_PASSWORD={s.token_hex(24)}\nREDIS_PASSWORD={s.token_hex(24)}\nDEXORA_ADMIN_KEY=dxr_{s.token_urlsafe(32)}')"
```

Put the three printed lines in `.env`, in place of the three empty ones at the top. If you choose your own passwords, use only letters, digits, `-`, `_`, `.` and `~`.

**3. Connect a model**

For **Why?**, set `XAI_LLM_API_URL` in `.env` to the OpenAI-compatible endpoint your agent uses, and `XAI_LLM_API_KEY` to its key. The default URL is Groq.

For **Checks** (optional), set `JUDGE_ENABLED=true` and one of these:

- A hosted model: set `JUDGE_API_KEY`. The default URL is Groq. Any OpenAI-compatible chat completions URL works.
- A local model with [Ollama](https://ollama.com), so the text stays on your machine:

  ```bash
  JUDGE_API_URL=http://host.docker.internal:11434/v1/chat/completions
  JUDGE_MODEL=your-model   # one you have pulled
  ```

  On Linux, start Ollama with `OLLAMA_HOST=0.0.0.0` so the container can reach it, and block port 11434 from outside.

**4. Start it**

```bash
docker compose up -d --build
```

Open http://localhost:8000 and enter your `DEXORA_ADMIN_KEY`. If the judge is on, the **Try** page checks any answer you paste, before you connect an app.

**5. Create a key for your app**

```bash
docker compose exec api python -m dexora.server.cli create-key --scope ingest --name myapp
```

The key is shown once. An ingest key can send traces but cannot read them.

**6. Record your agent**

See [Use it in your app](#use-it-in-your-app). To try the checks without an agent, send one answer:

```bash
pip install dexora
```

```python
from dexora import init, log_rag

init(endpoint="http://localhost:8000", api_key="dxr_YOUR_INGEST_KEY", agent_name="myapp")

log_rag(
    question="How long do refunds take?",
    documents=["Refunds are paid within 14 days of the request."],
    answer="Refunds are paid within 14 days and include shipping costs.",
)
```

The trace appears in the UI. If the judge is on, its check follows. The claim about shipping costs is not in the document, so it should be marked unsupported.

**7. Try wrong answers**

Send these with the same question and document:

| Answer | Expected |
|---|---|
| `Refunds are paid within 14 days.` | Supported |
| `Refunds are paid within 60 days.` | Unsupported |

## Without Docker

You need Python 3.11 or later and a Postgres database, for example a free one from [Neon](https://neon.tech).

**1.** Clone the repository as above and put these in `.env`. The last two turn on the judge.

```bash
DATABASE_URL=postgresql://...   # as copied from Neon
REDIS_URL=                      # empty: not needed
DEXORA_ADMIN_KEY=dxr_...        # python -c "import secrets; print('dxr_' + secrets.token_urlsafe(32))"
JUDGE_ENABLED=true
JUDGE_API_KEY=...               # a Groq key
```

**2.** Install, create the tables and start:

```bash
pip install ".[server]"
python migrations/migrate.py
uvicorn dexora.server.main:create_app --factory --port 8000
```

**3.** In a second terminal, in the same folder, create a key for your app. Then continue with step 6 of the quickstart.

```bash
dexora create-key --scope ingest --name myapp
```

## Use it in your app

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

This records names, timing, errors, models and token counts. OpenTelemetry spans carry no documents, so they get no claim check. In the other direction, `GET /api/v1/traces/{id}/otlp` returns a stored trace as OTLP/JSON for any collector.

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

The agent can list runs, read their steps, ask why, repeat a step without some parts, compare with a smaller model, read drift and check an answer. The admin key lets it read everything recorded in that tenant, and recorded text can contain instructions written by others.

## Several teams on one server

A key reads and writes the data of one tenant. A new name makes a new tenant:

```bash
# Or in the page: Keys > Create key > Team. The team's admin key can then manage its own keys.
dexora create-key --tenant acme --scope ingest --name acme-app
dexora create-key --tenant acme --scope admin --name acme-team
```

With Docker, put `docker compose exec api python -m dexora.server.cli` in place of `dexora`. Without `--tenant`, a key belongs to `default`, as do all keys and traces from before this feature.

- Another tenant's trace answers 404, also when the caller knows its id.
- An admin key of `default` runs the server: only it can read server metrics and the failed-job queue. It does not see the traces of other tenants.
- Whoever runs the server can read everything in its database. The judge, the alert webhook and `RETENTION_DAYS` are the same for all tenants.

## Configuration

Set these in `.env`, then run `docker compose up -d` again. [.env.example](https://github.com/parshvi1508/Dexora/blob/master/.env.example) lists every setting.

| Setting | Default | Purpose |
|---|---|---|
| `POSTGRES_PASSWORD`, `REDIS_PASSWORD` | required | Passwords for the bundled database and cache |
| `DEXORA_ADMIN_KEY` | required | Opens the UI. Starts with `dxr_` |
| `XAI_LLM_API_URL` | Groq | Where **Why?** repeats calls. Must serve your agent's models |
| `XAI_LLM_API_KEY` | `JUDGE_API_KEY` if both URLs have the same host | Its key |
| `AUTO_ATTRIBUTION_ENABLED` | `false` | Explain failed and some other runs without a click |
| `DRIFT_MIN_SAMPLES` | `20` | Runs a drift baseline needs |
| `JUDGE_ENABLED` | `false` | Check answers. Sends their text to `JUDGE_API_URL` |
| `JUDGE_API_URL` | Groq | OpenAI-compatible chat completions URL |
| `JUDGE_API_KEY` | empty | Not needed for a local server |
| `JUDGE_MODEL` | `openai/gpt-oss-120b` | Model that judges the claims |
| `JUDGE_JSON_MODE` | `true` | Set to `false` if the server rejects `response_format` |
| `ALERT_WEBHOOK_URL` | empty | Receives a POST when an answer has unsupported claims |
| `ALERT_WEBHOOK_SECRET` | empty | Signs those requests |
| `RETENTION_DAYS` | `0` | Delete older traces. `0` keeps everything |
| `DEXORA_BIND`, `DEXORA_PORT` | `127.0.0.1`, `8000` | Where the UI and API listen |

## Security

- Dexora listens only on your own machine by default. Before you open it to a network, put an HTTPS proxy in front, because keys are sent with every request.
- Give apps ingest keys. Keep admin keys for people.
- The browser keeps the admin key only until the tab closes. The live-update connection carries it in its URL (`/api/v1/ws/traces?token=`), so keep that path out of your proxy's access logs.
- The SDK redacts common patterns such as email addresses and API keys before sending. It misses things. Do not send text you may not store.
- PAN, Aadhaar (written in groups of four, or after the word Aadhaar) and common UPI ids are redacted. Names, postal addresses, dates of birth and IP addresses are not.
- To replace the admin key, change `DEXORA_ADMIN_KEY` and restart. The old one stops working.
- Traces are stored in plain text in Postgres. You can delete one in the UI, or set `RETENTION_DAYS`.

## Problems

- **`Set POSTGRES_PASSWORD in .env`**: a required secret is empty. See step 2.
- **Your Neon or Upstash URL is ignored**: Docker Compose always uses its own Postgres and Redis, whatever `DATABASE_URL` and `REDIS_URL` say. Run it [without Docker](#without-docker), or on Render.
- **Checks stay on "Waiting"**: free judge plans limit requests per minute. Dexora waits and tries again, five times by default.
- **`password authentication failed`**: Postgres keeps the password from its first start. Put the old one back. If you do not need the stored data, `docker compose down -v` deletes the database so it can start fresh.
- **Something else**: run `docker compose logs api`, or open http://localhost:8000/api/v1/health.

## Development

```bash
pip install -e ".[dev]"
pytest tests/unit

# These need a database. They delete every row in it, so its name must contain "test".
docker compose -f docker-compose.test.yml up -d --wait
export DEXORA_TEST_DATABASE_URL=postgresql://dexora:dexora@localhost:5432/dexora_test
export REDIS_URL=redis://localhost:6379/0
pytest tests/integration
```

The API reference is at http://localhost:8000/docs while the server runs. Design decisions are in `decisions-tradeoffs/`.

To run Dexora on a server, see [DEPLOYMENT.md](https://github.com/parshvi1508/Dexora/blob/master/DEPLOYMENT.md).
