# ADR-019: DevOps Architecture Decisions

> **Partly replaced by ADR-070 (30 December 2026)**: the database is Neon, not Supabase, so points 2 and 7 no longer hold. Point 5: no keep-alive ping is set up, so the first visit after a quiet time is slow. The rest stands.

## Status
Accepted

## Context
Dexora needs production-ready deployment on $0 budget. Must work locally (Docker Compose) and on free-tier cloud (Render+Supabase+Upstash).

## Decisions

### 1. Multi-stage Dockerfile over single-stage
**Choice**: Two-stage build (builder → runtime)
**Why**: Single-stage was shipping dev deps + build artifacts. Multi-stage cuts image to <150MB, non-root user (uid 1000), built-in HEALTHCHECK.
**Tradeoff**: Slightly longer initial build (cached after first run). Worth it for security + size.

### 2. Render + Supabase + Upstash over Railway
**Choice**: Split across 3 free-tier providers
**Why**: More total free resources (750hrs + 500MB PG + 10K Redis cmds/day). Railway gives only $5/month credit for everything.
**Tradeoff**: Three accounts to manage. Cross-service latency +5-10ms. Acceptable for portfolio project.

### 3. GitHub Actions over other CI
**Choice**: GitHub Actions
**Why**: Unlimited minutes for public repos. Services (PG, Redis) built in. No external CI account needed.
**Tradeoff**: Slower than paid CI. 3-minute target pipeline is fine.

### 4. JSON structured logging over plain text
**Choice**: JSON to stdout in production, plain text in debug mode
**Why**: JSON is parseable by Render/Better Stack log ingestion. Includes request_id, trace_id for correlation.
**Tradeoff**: Raw terminal logs harder to read (mitigated by plain text in debug mode).

### 5. UptimeRobot keep-alive over accepting cold starts
**Choice**: 14-minute ping to prevent Render spin-down
**Why**: Cold start is ~30s. Unacceptable for demo. Free UptimeRobot monitor (1 of 50) prevents it.
**Tradeoff**: Uses 1 free monitor slot. Alternative: accept cold starts.

### 6. No Kubernetes, no Terraform
**Choice**: Manual setup + render.yaml blueprint
**Why**: 3 services total. K8s and IaC are massive overhead for single-service deploy. render.yaml gives reproducible deploy without Terraform state.
**Tradeoff**: Manual scaling. Fine for portfolio project.

### 7. DB_POOL_MAX=2 for Supabase
**Choice**: Override pool size to match Supabase free-tier limit
**Why**: Supabase free = 2 direct connections. Exceeding → connection refused.
**Tradeoff**: Lower concurrency. Use connection pooler (Supavisor) for better throughput.

## Consequences
- Deploy is one-command locally: `docker compose up`
- Cloud deploy is push-to-main → auto-deploy via webhook
- Total monthly cost: $0
- Cold start: avoided by UptimeRobot
- CI: <3 minutes for full lint + test + build pipeline
