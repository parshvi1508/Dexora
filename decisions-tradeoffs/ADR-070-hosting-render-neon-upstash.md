# ADR-070: Hosting on Render, Neon and Upstash

**Status**: Accepted (30 December 2026). Replaces the hosting parts of ADR-001, ADR-019 and ADR-037, and SPECS 04, 12 and 19.

## Context
Older files name Supabase, Railway and Hugging Face Spaces. Each was a plan at its time. None of them runs Dexora.

## Decision
| Part | Host | State |
|---|---|---|
| API and web page | Render, free web service (`render.yaml`) | Live |
| PostgreSQL | Neon, free plan | Live |
| Redis | Upstash, free plan | Optional. Used once `REDIS_URL` is set on Render |

Render deploys `master` after the checks on GitHub pass.

## Alternatives
- **Railway**: trial credit instead of a lasting free plan. `railway.json` stays for people who pay for it.
- **Hugging Face Spaces**: Docker Spaces need a paid plan, and outgoing connections to Postgres are blocked.
- **Supabase**: works too. Neon sleeps and wakes by itself.
- **Postgres on Render**: the free database expires.

## Trade-offs
Render sleeps after 15 minutes without requests, so the first visit takes about a minute. Neon sleeps after 5 minutes. A single instance works without Redis. It loses the shared cache, and queued automatic explanations do not survive a restart.
