# Setup

This page shows how to run your own Dexora server.

You do not need this page to try Dexora. The [live site](https://dexora.parshvi.tech) works without an account. To put a server on the internet for free, read [DEPLOYMENT.md](../DEPLOYMENT.md).

## Where to run the server

| You want | Do this |
|---|---|
| A public URL, free | [Render and Neon](../DEPLOYMENT.md#free-setup-render-and-neon). Nothing runs on your machine |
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

See [Use it in your app](guide.md#use-it-in-your-app). To try the checks without an agent, send one answer:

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

## Configuration

Set these in `.env`, then run `docker compose up -d` again. [.env.example](../.env.example) lists every setting.

| Setting | Default | Purpose |
|---|---|---|
| `POSTGRES_PASSWORD`, `REDIS_PASSWORD` | required | Passwords for the bundled database and cache |
| `DEXORA_ADMIN_KEY` | required | Opens the UI. Starts with `dxr_` |
| `XAI_LLM_API_URL` | Groq | Where **Why?** repeats calls. Must serve your agent's models |
| `XAI_LLM_API_KEY` | `JUDGE_API_KEY` if both URLs have the same host | Its key |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | empty | Sign in with GitHub. See [DEPLOYMENT.md](../DEPLOYMENT.md) |
| `SECRET_KEY` | empty | Encrypts the model keys that workspaces save |
| `WORKSPACE_CALLS_PER_DAY` | `2000` | Model calls one workspace may repeat in a day. `0` means no limit |
| `DEMO_CALLS_PER_DAY` | `0` | Model calls visitors may spend on the demo and on their own prompts, for each model. On Groq, visitors are spread over three free models. `0` hides it |
| `AUTO_ATTRIBUTION_ENABLED` | `false` | Explain failed runs, and some others, of teams that use keys. A workspace can turn on its failed runs by itself on the **Connect** page |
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
- After signing in with GitHub, the browser holds a session cookie that scripts cannot read. It ends after 14 days or when you sign out. An admin key stays in the browser only until the tab closes. The live-update connection carries it in its URL (`/api/v1/ws/traces?token=`), so keep that path out of your proxy's access logs.
- The SDK redacts common patterns such as email addresses and API keys before sending. It misses things. Do not send text you may not store.
- PAN, Aadhaar (written in groups of four, or after the word Aadhaar) and common UPI ids are redacted. Names, postal addresses, dates of birth and IP addresses are not.
- To replace the admin key, change `DEXORA_ADMIN_KEY` and restart. The old one stops working.
- With the demo switched on, visitors can run short prompts of their own on your model key, inside `DEMO_CALLS_PER_DAY`. Set it to `0` to stop that.
- Model keys of workspaces are encrypted. Traces are stored in plain text in Postgres. You can delete one in the UI, or set `RETENTION_DAYS`.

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

The API reference is at http://localhost:8000/docs while the server runs. Design decisions are in [decisions-tradeoffs](../decisions-tradeoffs/README.md).

To run Dexora on a server, see [DEPLOYMENT.md](../DEPLOYMENT.md).

Commits are numbered: `v1.01.01`, `v1.01.02` and so on. These are not releases. The releases on PyPI have their own numbers, such as `0.4.0`. Release tags and benchmark results name the commits from before the numbering, which hold the same code.
