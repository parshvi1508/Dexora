# Dexora

Dexora shows which claims in a RAG answer the retrieved documents do not support.

You run it on your own machine or server. Your app sends each question, the documents it retrieved and the answer. A judge model splits the answer into claims and looks for each one in the documents. The web page shows the result claim by claim, next to the quote it relied on.

| Claim result | Meaning |
|---|---|
| Supported | The judge gave a quote, and Dexora found that quote in the cited document |
| Unsupported | The documents contradict the claim or do not contain it |
| Unverified | Not confirmed: the quote is not in the document or shows a different number, the judge skipped the sentence, or the document was cut |

## Limits

- **Accuracy is not measured yet.** No public benchmark result exists. The judge is a language model and can be wrong. The test method is in [evals/README.md](https://github.com/parshvi1508/Dexora/blob/master/evals/README.md).
- **Long documents are cut.** The SDK keeps the first 32,000 characters of each document and 200 documents per retrieval. A claim that is not found in cut documents is marked unverified, not unsupported.
- **It does not block bad answers.** Checks run after the trace arrives, so your user may already have seen the answer.
- **It checks against the documents, not the truth.** A wrong document can support a wrong claim.
- **The judge receives the text.** When it is on, questions, documents and answers go to the URL you configure. It is off by default.
- **Tenants, not logins.** Each API key belongs to one tenant and sees only that tenant's data. There are no user accounts, passwords or roles inside a tenant: everyone with its admin key sees all of its traces.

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
| `dexora[server]` | The `dexora` command, which manages API keys |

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

**3. Turn on the judge** (optional; without it Dexora only stores traces)

In `.env`, set `JUDGE_ENABLED=true` and one of these:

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

**6. Send a trace**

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

### LangChain

```bash
pip install "dexora[langchain]"
```

```python
from dexora import init
from dexora.sdk.adapters.langchain import DexoraCallbackHandler

init(endpoint="http://localhost:8000", api_key="dxr_YOUR_INGEST_KEY", agent_name="myapp")

chain.invoke(question, config={"callbacks": [DexoraCallbackHandler()]})
```

The handler records the retriever's documents and the model's answer. A chain without a retriever has no documents to check against, so its check is skipped.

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


@trace("answer_question", span_type="chain")
def answer_question(question: str) -> str: ...
```

This records inputs, outputs, errors and timing. For a claim check, call `log_rag` with the documents and the answer.

## Several teams on one server

A key reads and writes the data of one tenant. A new name makes a new tenant:

```bash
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
- Names, addresses, dates of birth and national id numbers such as Aadhaar or PAN are not redacted.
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
