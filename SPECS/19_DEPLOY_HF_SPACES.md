# 19 — Deploy on Hugging Face Spaces (Docker SDK)

> **Superseded on 2026-12-29.** Hugging Face now requires a paid plan to create Docker Spaces, and its documentation limits outgoing connections to ports 80, 443 and 8080, which excludes Postgres. The free setup is Render and Neon: see `DEPLOYMENT.md` and ADR-070.

## Role
DevOps picking a free host that does NOT sleep aggressively (no Render, no Railway), is actually usable for a demo, and can be swapped later without rewrite.

## Decision
**Primary**: Hugging Face Spaces (Docker SDK, free CPU basic: 2 vCPU, 16 GB RAM, port 7860). **Fallback**: Koyeb free (one `nano` service, 512 MB, no sleep) if HF idle-sleep hurts.

### Why HF Spaces
- Free CPU basic: 2 vCPU + 16 GB RAM (more RAM than Render/Railway free)
- Public URL `https://<user>-<space>.hf.space`
- Docker SDK = your existing `Dockerfile` works unchanged (port 7860 required)
- WebSockets supported
- One-click git push deploy from GitHub Actions
- No credit card

### HF Spaces caveats (handle these)
- Sleeps after **48 h of no HTTP traffic**; wake ~15–30 s on next request
- No free persistent disk (ephemeral `/tmp` only) → Neon + R2 do all persistence
- Public by default (private Space costs $9/mo); your admin auth must be real
- Build cap ~2 GB image; strip torch from server image (already a constraint)

### Keep-awake strategy
- GitHub Actions cron hits `GET /api/v1/health` every 6 h → never hits 48 h idle
- Workflow in `.github/workflows/keep_awake.yml`
- Cheaper than paying

### Fallback: Koyeb
- One free `nano` service, 512 MB RAM, 2 vCPU burst, no sleep
- Tight memory: drop `uvicorn --workers 2` to 1 worker, `--limit-concurrency 100`
- Use only if HF wake latency becomes a demo problem

### Rejected
- **Render free**: 15 min idle sleep. Rejected.
- **Railway**: trial credit only, not sustainable free. Rejected.
- **Fly.io**: needs card; removed truly-free tier Oct 2024. Rejected unless user has card.
- **Vercel / Cloudflare Workers**: serverless cold start + no persistent process → breaks Redis pub/sub listener + WS.
- **Oracle Always Free**: best resources (4 ARM cores, 24 GB RAM) but signup card friction. Document as "upgrade path".

## Target Output
- `Dockerfile.hf` — HF-specific (port 7860, non-root, no build-time secrets)
- `.github/workflows/deploy_hf.yml` — pushes to HF Space on main
- `.github/workflows/keep_awake.yml` — 6-hourly health ping
- `README.md` deploy section with one-line HF deploy badge

## Secrets on HF Space
Set via Space settings → Variables and secrets:
| Key | Where from |
|---|---|
| `DATABASE_URL` | Neon connection string |
| `REDIS_URL` | Upstash connection string |
| `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, `R2_BUCKET` | Cloudflare R2 |
| `GROQ_API_KEY` | Groq free |
| `HF_TOKEN` | HF Inference API (fallback LLM) |
| `DEXORA_ADMIN_KEY` | long random |
| `DEXORA_PUBLIC_DEMO_KEY` | public throttled key |
| `KAGGLE_USERNAME`, `KAGGLE_KEY` | Kaggle API (GH Actions uses) |
| `CF_API_TOKEN` | optional R2 lifecycle mgmt |
| `OTEL_SERVICE_NAME` | `dexora` |

## Dockerfile.hf delta
- `EXPOSE 7860`, `CMD ["uvicorn", "dexora.server.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "7860", "--workers", "1", "--proxy-headers"]`
- `USER 1000` (HF Spaces runs non-root)
- No `COPY tests`, no `venv/`, no `.git`; see `.dockerignore`
- Multi-stage build to keep image < 400 MB

## Tradeoffs
| Gain | Cost |
|---|---|
| Free + no credit card + 16 GB RAM | 48 h idle sleep (mitigated by cron ping) |
| Docker SDK means no vendor lock-in; same image runs on Koyeb/Oracle later | No persistent disk → must use Neon + R2 for everything stateful |
| HF ecosystem: future HF Inference integration path | Public by default on free tier |

## ADRs to touch
- **ADR-037** (cloud deployment strategy) → replace Render primary with HF Spaces; document Oracle as upgrade path
- **New ADR-044**: HF Spaces Docker SDK over PaaS alternatives. Reason: free RAM headroom + no card
- **New ADR-045**: keep-awake via GH Actions cron, not server self-ping. Reason: external and visible

## Metrics
- Add `deploy_build_duration_s` (from GHA) and `cold_start_duration_s` from first request after sleep
- Health endpoint already exists; reuse for keep-awake

## Milestone
`curl https://<you>-dexora.hf.space/api/v1/health` returns 200 with `{"status":"healthy"}` after 24 h of no other traffic (keep-awake working).
