# 12 — Cloud Deployment (Production)

> **Superseded (30 December 2026).** Railway was never used. The API runs on Render, Postgres on Neon, and Redis, which is optional, on Upstash: see ADR-070 and `DEPLOYMENT.md`.

## Role
DevOps engineer deploying Dexora to free-tier cloud with custom domain. Replacing Render + Supabase with better alternatives.

## Goal
Deploy Dexora backend + frontend on free-tier cloud services. Live URL with custom domain. Real data accessible. No cold-start sleep if possible.

## Target Output
- Backend API live at `api.yourdomain.com`
- Frontend live at `yourdomain.com` or `app.yourdomain.com`
- PostgreSQL on cloud (free tier)
- Redis on cloud (free tier)
- Custom domain configured with HTTPS
- Seed data populated on deployed DB

## Constraints
- **$0 budget**. Free tiers only
- **No Render** (user preference). No Supabase (user preference)
- **Custom domain available** — user owns one
- **Must handle demo traffic**: ~50 req/hour, not production scale
- **Backend = Docker container** (already have Dockerfile)
- **Frontend = static site** (Vite build output)

## Service Selection

### Backend API Hosting (replacing Render)

| Service | Free Tier | Cold Start | Custom Domain | Docker |
|---------|-----------|------------|---------------|--------|
| **Railway** | $5 credit/mo, 500 hrs exec | No sleep | Yes (HTTPS) | Yes |
| **Fly.io** | 3 shared VMs, 256MB each | Auto-stop after 15min | Yes (HTTPS) | Yes |
| **Koyeb** | 1 nano instance, 512MB | No sleep on nano | Yes (HTTPS) | Yes |
| **Coolify** (self-host) | Free (need VPS) | No | Yes | Yes |

**Recommendation**: **Railway** — simplest Docker deploy, $5/mo free credit covers demo usage (~200 hrs), custom domain with auto-HTTPS, no cold start config needed. If $5 credit runs out mid-month, **Koyeb** as backup (always-on nano, 512MB, free forever).

### PostgreSQL (replacing Supabase)

| Service | Free Tier | Storage | Connections |
|---------|-----------|---------|-------------|
| **Neon** | 0.5 GB, auto-suspend | 0.5 GB | Pooled (no limit) |
| **CockroachDB Serverless** | 10 GiB storage, 50M RU/mo | 10 GiB | Generous |
| **Aiven** | 5 GB, 1 node | 5 GB | Standard PG |
| **ElephantSQL** | 20 MB (tiny) | 20 MB | 5 |

**Recommendation**: **Neon** — PG-compatible, generous free tier, connection pooling built in, auto-suspend (wakes on query, ~500ms). If you need always-on: **Aiven** (5GB, no suspend).

### Redis (keep Upstash — it's good)

Upstash free tier (10K cmds/day, 256MB) is best free Redis. No change needed. Alternative: **Redis Cloud** by Redis Labs (30MB free, always-on).

### Frontend Hosting

| Service | Free Tier | Custom Domain | Build |
|---------|-----------|---------------|-------|
| **Vercel** | Unlimited static, 100GB BW | Yes (HTTPS) | Vite supported |
| **Netlify** | 100GB BW, 300 build min/mo | Yes (HTTPS) | Vite supported |
| **Cloudflare Pages** | Unlimited BW, 500 builds/mo | Yes (HTTPS) | Vite supported |

**Recommendation**: **Cloudflare Pages** — unlimited bandwidth, fastest edge CDN, free custom domain + HTTPS, 500 builds/month.

## Final Stack

| Component | Service | Cost |
|-----------|---------|------|
| Backend API | Railway (or Koyeb) | $0 (within free credit) |
| PostgreSQL | Neon | $0 |
| Redis | Upstash | $0 |
| Frontend | Cloudflare Pages | $0 |
| Domain | User's custom domain | Already owned |
| DNS/CDN | Cloudflare | $0 |
| Monitoring | UptimeRobot | $0 |
| CI/CD | GitHub Actions | $0 |

## DNS Configuration

```
yourdomain.com       → CNAME → Cloudflare Pages (frontend)
app.yourdomain.com   → CNAME → Cloudflare Pages (alternative)
api.yourdomain.com   → CNAME → Railway/Koyeb (backend)
```

If domain DNS is on Cloudflare (recommended): proxy through Cloudflare for DDoS protection + caching.

## Deployment Steps

### Step 1: Neon PostgreSQL
1. Sign up at neon.tech
2. Create project → select region (us-east or eu-central)
3. Copy connection string: `postgresql://user:pass@ep-xxx.us-east-2.aws.neon.tech/neondb?sslmode=require`
4. Run migrations: `python migrations/migrate.py "<connection_string>"`
5. Note: Neon auto-suspends after 5min idle. First query after suspend: ~500ms. Acceptable for demo

### Step 2: Upstash Redis
1. Sign up at console.upstash.com
2. Create database → region matching Neon
3. Copy `rediss://` URL (TLS)

### Step 3: Railway Backend
1. Sign up at railway.app (GitHub auth)
2. New Project → Deploy from GitHub repo
3. Railway auto-detects Dockerfile
4. Set environment variables:
   ```
   DATABASE_URL=postgresql://...@neon.tech/neondb?sslmode=require
   REDIS_URL=rediss://...@upstash.com:6379
   LOG_LEVEL=info
   ENVIRONMENT=production
   DB_POOL_MAX=5
   LLM_PROVIDER=groq
   LLM_API_KEY=gsk_...
   CORS_ORIGINS=https://yourdomain.com,https://app.yourdomain.com
   ```
5. Add custom domain: `api.yourdomain.com` → Railway provides CNAME target
6. Health check path: `/api/v1/health`

### Step 4: Cloudflare Pages (Frontend)
1. Cloudflare dashboard → Pages → Create project
2. Connect GitHub repo → set build config:
   - Build command: `cd frontend && npm run build`
   - Output directory: `frontend/dist`
   - Environment variable: `VITE_API_URL=https://api.yourdomain.com`
3. Add custom domain: `yourdomain.com` or `app.yourdomain.com`
4. Auto-deploys on push to main

### Step 5: Seed Deployed DB
```bash
# From local machine, targeting deployed DB
DATABASE_URL="postgresql://...@neon.tech/neondb" python demo/seed_data.py
```

### Step 6: DNS Records
Add in Cloudflare DNS (or your registrar):
```
Type   Name              Target
CNAME  api               <railway-cname>.up.railway.app
CNAME  @  or app         <pages-project>.pages.dev
```

### Step 7: Verify
```bash
curl https://api.yourdomain.com/api/v1/health
# Should return: {"status":"healthy","database":"connected","redis":"connected"}

curl https://api.yourdomain.com/api/v1/traces
# Should return seeded traces
```

## CI/CD Updates

GitHub Actions workflow needs:
- Deploy trigger for Railway (webhook or `railway up` CLI)
- Deploy trigger for Cloudflare Pages (auto on push, or Wrangler CLI)
- Environment secrets: `RAILWAY_TOKEN`, `CLOUDFLARE_API_TOKEN`

## Validation Criteria
- [ ] `https://api.yourdomain.com/api/v1/health` returns 200
- [ ] `https://api.yourdomain.com/api/v1/traces` returns seeded traces
- [ ] `https://yourdomain.com` loads frontend dashboard
- [ ] Frontend fetches from API without CORS errors
- [ ] Custom domain HTTPS works (no certificate warnings)
- [ ] Neon DB wakes within 1s after idle
- [ ] Railway stays within $5/mo free credit for demo traffic
- [ ] GitHub Actions deploys both on push to main
