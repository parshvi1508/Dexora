# Deployment

This page shows how to put Dexora on the internet.

```mermaid
flowchart LR
    U["Visitors and your agents"] --> R["Render: web page and API"]
    R --> N[("Neon: Postgres database")]
    R --> G["Groq: runs the model"]
    R -. "optional" .-> S[("Upstash: Redis")]
    H["GitHub: push to master"] -- "tests pass" --> R
```

**Tested on Render with Neon** on 30 December 2026: keys, traces, live updates, checks with a Groq judge, deletion, the demo and **Why?**. GitHub sign-in works there too. The Langfuse import has only been tested with made-up answers. Other hosts are untested. The first request after a sleep can get a 502 from Render; try again after a minute.

## What it needs

| Part | Required | Notes |
|---|---|---|
| Container from `Dockerfile` | yes | Applies database migrations, then serves the API and UI on `PORT` (7860 if unset) |
| PostgreSQL 16 | yes | `DATABASE_URL`. A Neon connection string works as copied |
| Redis | no | `REDIS_URL`. Set it to an empty value to run without. With a single instance you lose the cache, and automatic attribution (off by default) no longer survives a restart |
| HTTPS | yes | Keys are sent with every request |

`GET /api/v1/health` queries the database: 200 when it is up, 503 when it is down. The body also reports Redis. `GET /api/v1/live` only says that the process runs. Point frequent probes at `/live`, because each query keeps a serverless database awake.

## Free setup: Render and Neon

Render runs the server, which is the API and the web page together. Neon stores the data. Your local `.env` is not used: Render has its own settings. Limits as read from their documentation on 29 December 2026:

| | Free plan | What it means here |
|---|---|---|
| Render web service | Sleeps after 15 minutes without requests, 750 hours a month | The first request after a sleep takes about a minute |
| Neon | 1 GB, 100 compute hours a month, sleeps after 5 minutes without queries | Enough for about 400 hours awake at 0.25 CU. Dexora stops polling an idle queue so that it can sleep |

1. **Database.** In the [Neon console](https://console.neon.tech), create or open a project, choose **Connect** and copy the connection string. Cap autoscaling at 0.25 CU so the hours last.
2. **Admin key.** Make one and keep it in a password manager:

   ```bash
   python -c "import secrets; print('dxr_' + secrets.token_urlsafe(32))"
   ```
3. **Service.** In the [Render dashboard](https://dashboard.render.com), choose **New > Blueprint** and pick this repository. Render reads `render.yaml` and asks for `DATABASE_URL`, `DEXORA_ADMIN_KEY`, `XAI_LLM_API_KEY` (for Why?) and `JUDGE_API_KEY` (a [Groq](https://console.groq.com/keys) key). Set `region` in `render.yaml` close to your database first. `XAI_LLM_API_KEY` may stay empty when it is the same provider as the judge. Leave `REDIS_URL` empty. To use an Upstash database anyway, paste its `rediss://` URL there, with the password in it or in `REDIS_PASSWORD`; the only gain is the cache.
4. **Sign-in (optional).** Without it, only people with a key get in.
   1. On GitHub, open [Settings > Developer settings > OAuth Apps](https://github.com/settings/developers) and make an app. Homepage: `https://YOUR-SERVICE.onrender.com`. Callback URL: `https://YOUR-SERVICE.onrender.com/api/v1/auth/github/callback`.
   2. In Render, open the service, then **Environment**, and set `GITHUB_CLIENT_ID` and `GITHUB_CLIENT_SECRET`.
   3. Anyone with a GitHub account can now make a workspace. Each one uses its own model key, never yours.

   The demo spends your `XAI_LLM_API_KEY`, at most `DEMO_CALLS_PER_DAY` calls a day for each model. On Groq it uses three models, because the free plan counts each one apart. Once a day the server runs the demo agent, explains it, and keeps the result. Visitors see that recording, so the demo also works when the model is out of quota. A new server starts with a recording that ships with Dexora, made with the same open model on another machine. The log says `demo recorded` when it has its own. Set the limit to `0` to hide the button.

   If your service existed before these settings, Render does not ask for the new values. Add the two GitHub values and check that `SECRET_KEY` and `DEMO_CALLS_PER_DAY` are there.
5. **Check.** Open `https://YOUR-SERVICE.onrender.com` and enter the admin key. Then create an ingest key, as shown under [Check it](#check-it).

While the service sleeps, checks and explanations that are still waiting do not run. They continue when it wakes. To avoid the slow first request, let an uptime monitor open `/api/v1/live` every 10 minutes. That uses about 730 of the 750 free hours a month, so run no other free service in the same account, and it does not wake the database. A long-running app keeps retrying its traces, but a short script can exit before the service is awake and lose them: open the site once before you run such a script.

## Use your own domain

This example uses `dexora.example.com`. A subdomain is easier than a whole domain, and your main site can stay where it is.

1. **Render.** Open the service, then **Settings > Custom Domains**. Add `dexora.example.com`.
2. **DNS.** Where your domain is managed, add a `CNAME` record. Name: `dexora`. Value: `YOUR-SERVICE.onrender.com`.
3. **Render.** Choose **Verify**. Render then makes the HTTPS certificate by itself. This can take some minutes.
4. **GitHub.** In your OAuth app, change the homepage and the callback URL to the new address: `https://dexora.example.com/api/v1/auth/github/callback`. Do this right after step 3, because GitHub sends people to the first callback URL of the app. Sign-in then works only from the new address.
5. **Check.** Open the new address, sign in with GitHub, and open the demo.

Agents that send runs to the old address keep working, as long as the Render subdomain is on. On 30 December 2026 the free Render plan included two custom domains.

## Your own server

1. Follow the [quickstart](docs/setup.md#quickstart). Leave `DEXORA_BIND` at `127.0.0.1`.
2. Put an HTTPS reverse proxy (Caddy, nginx) in front of `127.0.0.1:8000`. It must pass WebSocket upgrades for `/api/v1/ws/traces`. Keep that path out of access logs, because its URL carries the admin key.
3. If the proxy overwrites `X-Forwarded-For`, set `TRUST_PROXY_HEADERS=true`. Otherwise every client shares one rate limit.
4. Back up the database:

   ```bash
   docker compose exec -T postgres sh -c 'pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB"' > dexora.sql
   ```

To update, run `git pull`, then `docker compose up -d --build`. Migrations run at startup.

## Container hosts (untested)

Set the variables from [.env.production.example](.env.production.example) in the host's dashboard. `DATABASE_URL` and `DEXORA_ADMIN_KEY` are the minimum.

| Host | Config in this repository | Notes |
|---|---|---|
| Render | `render.yaml` | See above |
| Hugging Face Spaces | none | Not free: creating a Docker Space [needs a paid plan](https://huggingface.co/docs/hub/spaces-overview). Its documentation also says outgoing connections work only on ports 80, 443 and 8080, and Postgres uses 5432 |

Free plans change often, and some pause the service or delete the database after a while. Read the host's current terms before you store anything you need.

The image starts with its own command. Do not override it with a plain `uvicorn` command, because that skips the migrations.

Render deploys `master` by itself once the checks on GitHub pass.

## Check it

```bash
curl https://your-host/api/v1/health
```

1. Open the site and enter the admin key.
2. Create an ingest key. On a host without a shell, run this on your machine, with `DATABASE_URL` set to the production database:

   ```bash
   pip install "dexora[server]"
   dexora create-key --scope ingest --name myapp
   ```
3. Send the example run from [step 6 of the quickstart](docs/setup.md#quickstart) with `endpoint` set to your host.
4. If the judge is on, confirm that the trace gets a check.

## Release the SDK to PyPI

Once, on [pypi.org](https://pypi.org/manage/account/publishing/): add a pending GitHub publisher with project `dexora`, owner `parshvi1508`, repository `Dexora`, workflow `publish.yml` and environment `pypi`. No token is needed.

For each release:

1. Change `__version__` in `dexora/__init__.py` and merge it to `master`. PyPI never accepts the same version twice.
2. Publish a GitHub release with the tag `v` plus that version, for example `v0.1.0`. The workflow builds, checks and uploads the package.
