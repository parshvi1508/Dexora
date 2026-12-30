# ADR-037: Cloud Deployment Strategy (Free Tier)

> **Replaced by ADR-070 (30 December 2026)**: the API runs on Render, not Railway. Neon and Upstash stayed. The limits below are from the time of writing.

## Context
Dexora runs locally via Docker Compose. For portfolio demonstration and recruiter access, it needs a public URL. Budget is zero.

## Decision
Deploy on Railway (API + DB) with Neon as PostgreSQL provider and Upstash as Redis provider. All free tier.

## Alternatives Considered

| Option | PostgreSQL | Redis | API Host | Why not |
|--------|-----------|-------|----------|---------|
| **Railway** | Neon (free) | Upstash (free) | Railway (free) | **Chosen** |
| Render | Render PG (90-day expiry) | Upstash | Render | PG expires, 512MB RAM limit, cold starts |
| Fly.io | Neon | Upstash | Fly.io | Need credit card even for free tier |
| Supabase + Vercel | Supabase PG | Upstash | Vercel serverless | FastAPI on Vercel is awkward, cold starts break WebSocket |

## Why Railway
- No credit card required for hobby plan
- Docker deploy (same Dockerfile as local)
- Persistent process (no cold starts, WebSocket works)
- 500 hours/month free, 512MB RAM, 1GB disk
- Private networking between services
- GitHub auto-deploy on push

## Why Neon for PostgreSQL
- Free tier: 0.5 GB storage, 190 compute hours/month
- No expiry (Render PG deletes after 90 days)
- Serverless autoscale, connection pooling built in
- PostgreSQL 16 compatible

## Why Upstash for Redis
- Free tier: 10,000 commands/day, 256MB
- REST API fallback if WebSocket connection pooling needed
- No expiry, no credit card

## Migration Path
Local `.env` values become Railway environment variables. No code changes needed, only config.

| Gain | Cost |
|------|------|
| Public URL for portfolio demo | Free tier limits (500 hrs, 10K Redis cmds) |
| Zero cost | Neon cold starts on first connection (~2s) |
| Same Docker image as local | No GPU for attention extraction (stays on Kaggle) |
