# Dexora Production Deployment Guide

## Architecture

```
Browser --> Railway (API + Frontend) --> Neon PostgreSQL (free tier)
                                     --> Upstash Redis (free tier)
Kaggle GPU --> exported_traces.json --> Railway API /attributions/import
```

## Deployment Options

| Component | Option A (Recommended) | Option B |
|-----------|----------------------|----------|
| API Host | Railway (free, Docker) | Render (free, cold starts) |
| PostgreSQL | Neon (free, no expiry) | Supabase (free, 2 conn limit) |
| Redis | Upstash (free, 10K cmds/day) | Upstash (same) |
| GPU | Kaggle (free, 30 hrs/week) | Kaggle (same) |

## Option A: Railway + Neon (Recommended)

### Why Railway over Render
- No cold starts (persistent process, WebSocket works)
- No credit card needed
- 500 hours/month, 512MB RAM
- Docker deploy with same Dockerfile as local
- GitHub auto-deploy on push

### Step 1: Neon PostgreSQL

1. Sign up at [neon.tech](https://neon.tech) (free, no credit card)
2. Create a new project, pick region closest to you (us-east or eu-central)
3. Copy the connection string: `postgresql://user:pass@ep-xxx.us-east-2.aws.neon.tech/neondb?sslmode=require`
4. Run migrations locally:
   ```bash
   python migrations/migrate.py "postgresql://user:pass@ep-xxx.us-east-2.aws.neon.tech/neondb?sslmode=require"
   ```
5. Neon free tier: 0.5 GB storage, 190 compute hours/month, autosuspend after 5 min idle

### Step 2: Upstash Redis

1. Sign up at [console.upstash.com](https://console.upstash.com) (free)
2. Create database, select region matching your Railway region
3. Copy the `rediss://` URL (TLS, note the double-s)
4. Free tier: 10,000 commands/day, 256MB

### Step 3: Deploy to Railway

1. Sign up at [railway.app](https://railway.app) with GitHub
2. New Project, pick "Deploy from GitHub repo"
3. Connect your Dexora repository
4. Railway auto-detects the Dockerfile
5. Set environment variables in the Railway dashboard:

   ```
   DATABASE_URL=postgresql://user:pass@ep-xxx.neon.tech/neondb?sslmode=require
   REDIS_URL=rediss://default:xxx@xxx.upstash.io:6379
   DEXORA_API_KEY=<generate a new key>
   GROQ_API_KEY=<your groq key>
   XAI_LLM_MODEL=qwen/qwen3.8-27b
   LOG_LEVEL=info
   DB_POOL_MAX=5
   ```

6. Set health check path: `/api/v1/health`
7. Railway assigns a public URL like `dexora-production.up.railway.app`
8. (Optional) Add your custom domain in Railway Settings, point DNS CNAME to Railway

### Step 4: Verify

```bash
# Health check
curl https://your-app.up.railway.app/api/v1/health

# Open dashboard
# Visit https://your-app.up.railway.app in browser
# Enter your API key to connect

# Ingest a test trace
curl -X POST https://your-app.up.railway.app/api/v1/traces/ingest \
  -H "X-API-Key: YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"agent_name": "test", "spans": [{"name": "test", "span_type": "chain"}]}'
```

### Step 5: CI/CD with GitHub Actions

Create `.github/workflows/ci.yml`:

```yaml
name: CI
on:
  push:
    branches: [main]
  pull_request:
    branches: [main]

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - run: pip install -e ".[dev]"
      - run: pytest tests/unit/ -v --tb=short

  deploy:
    needs: test
    if: github.ref == 'refs/heads/main' && github.event_name == 'push'
    runs-on: ubuntu-latest
    steps:
      - run: curl -X POST "${{ secrets.RAILWAY_DEPLOY_HOOK }}"
```

Set `RAILWAY_DEPLOY_HOOK` in GitHub repo Settings, Secrets.
Get the webhook URL from Railway, Settings, Deploy Hooks.

## Option B: Render + Supabase

### Step 1: Supabase PostgreSQL

1. Create project at [supabase.com](https://supabase.com)
2. Settings, Database, Connection string, URI
3. Use Session mode pooler URL (port 5432)
4. Run migrations:
   ```bash
   python migrations/migrate.py "postgresql://postgres.[ref]:[pwd]@aws-0-us-west-1.pooler.supabase.com:5432/postgres"
   ```
5. Set `DB_POOL_MAX=2` (Supabase free tier limit)

### Step 2: Deploy to Render

1. New Web Service, Docker
2. Point to Dockerfile
3. Set env vars: `DATABASE_URL`, `REDIS_URL`, `DEXORA_API_KEY`, `GROQ_API_KEY`
4. Health check path: `/api/v1/health`

### Step 3: Keep-alive (Render spins down after 15 min idle)

Use UptimeRobot (free) to ping `/api/v1/health` every 14 minutes.

## Kaggle Workflow (stays the same in cloud)

Kaggle cannot connect to your cloud database directly (Neon or Supabase both allow external connections, but Kaggle notebooks have restricted outbound). Keep the export/import workflow:

1. Export from cloud API:
   ```bash
   curl -H "X-API-Key: KEY" "https://your-app.up.railway.app/api/v1/traces/export?needs_attribution=true" > traces.json
   ```
2. Upload `traces.json` as Kaggle dataset
3. Run `notebooks/kaggle_attention_extraction.ipynb` on Kaggle with GPU
4. Download `dexora_attributions_import.json`
5. Import to cloud API:
   ```bash
   curl -X POST -H "X-API-Key: KEY" -H "Content-Type: application/json" \
     "https://your-app.up.railway.app/api/v1/attributions/import" \
     -d @dexora_attributions_import.json
   ```

## Free Tier Limits

| Service | Limit | Mitigation |
|---------|-------|------------|
| Railway | 500 hrs/mo, 512MB RAM | Enough for demo traffic |
| Neon | 0.5 GB, 190 compute hrs | Autosuspend saves compute hours |
| Upstash | 10K cmds/day, 256MB | Conservative cache TTLs |
| Kaggle | 30 GPU hrs/week | Batch process, checkpoint often |
| GitHub Actions | Unlimited (public repo) | None needed |

## Production Checklist

- [ ] PostgreSQL created (Neon or Supabase), migrations run
- [ ] Redis created (Upstash), TLS URL set
- [ ] API deployed (Railway or Render) with Docker
- [ ] Environment variables set (DATABASE_URL, REDIS_URL, GROQ_API_KEY, DEXORA_API_KEY)
- [ ] Health check returns `{"status": "healthy"}`
- [ ] Frontend loads at root URL, can enter API key
- [ ] Trace ingest works end-to-end
- [ ] CI pipeline passes on push to main
- [ ] Deploy hook configured for auto-deploy
- [ ] No secrets in Docker image or git history
- [ ] CORS origins restricted (not `*` in production)
- [ ] Custom domain configured (optional)
