# Dexora: Project Blueprint

Dec 11, 2026 · @Parshvi Jain

> **Note**: This is the original planning document. Actual implementation diverged in several areas — see `decisions-tradeoffs/` ADRs for rationale. Key divergences: asyncio over Celery (ADR-003), no TimescaleDB (ADR-008), asyncpg over ORM (ADR-006), rule-based router over ML classifier (ADR-021), perturbation-first over attention (ADR-020).
>
> **Product pivot (Dec 2026)**: Dexora is no longer positioned as "observability with XAI". It is positioned as **"RAG hallucination detection + CI gate for AI agents, free-tier self-hostable, with explainable attribution per alert"**. See SPECS 21–23 for the gap-closing specs and SPEC 22 for the hero product. Legacy specs 06, 09, 14, 22 (memory influence ADR) remain the attribution substrate underneath.

## What Dexora Is

Dexora is an open-source observability and debugging tool for AI agents. It instruments agent reasoning chains, captures traces of every step an agent takes, and then uses Explainable AI (XAI) techniques to answer the question current tools cannot: **why** did the agent make that decision, not just what it did.

It ships as a Python SDK (`pip install dexora`) plus a self-hosted backend (FastAPI + PostgreSQL + Redis). Framework-agnostic: works with LangChain, LangGraph, CrewAI, or any custom Python agent via adapters.

- **Traces** every LLM call, tool invocation, and memory retrieval with <3ms overhead
- **Attributes** each decision to specific input segments using attention extraction (open-weight models) or input perturbation (any model)
- **Detects drift** when agent behavior changes over time by tracking attribution distributions
- **Routes inference** to the cheapest model that can handle each step's complexity

One line: Jaeger for AI agents, with XAI built in.

## Why It Needs to Exist

Current agent observability tools (Langfuse, LangSmith, Arize Phoenix) trace **what** happened: which LLM was called, what tools were invoked, how long each step took. None of them explain **why** an agent chose one tool over another, why it hallucinated, or why a retrieved memory chunk overrode the user's actual question.

The gap:

| Problem | Current tools | Dexora |
| --- | --- | --- |
| Agent picks wrong tool | Show the tool call log | Show which input tokens drove the tool selection, with attribution scores |
| Hallucination after RAG | Show retrieved chunks + output | Show memory influence score: how much each chunk shifted the output |
| Agent behavior changes silently | No detection | KL divergence on attribution distributions triggers drift alerts |
| Debugging costs too much | Re-run with verbose logging | Counterfactual replay: "what if this context was removed?" |

This is not a monitoring dashboard with extra charts. It is a causal debugger for agent reasoning.

## What a User Actually Does With It

The user is a developer who builds and runs AI agents in production.

**Setup (under 5 minutes):**

1. `pip install dexora`
2. `docker-compose up` (boots backend + dashboard)
3. Add 2 lines to their agent code: import the adapter, pass it as a callback

**Daily use:**

- Open dashboard at `localhost:8080`
- See every run listed with status, latency, cost, model used
- Click a run to see the trace waterfall: each step, each tool call, each LLM invocation
- Click "Why?" on any step to see attribution heatmap: which input segments drove this decision
- Get alerted when agent behavior drifts from baseline
- Run counterfactual replay: remove a context segment, see predicted alternative path

**The debugging scenario that sells it:**

Agent starts failing for 30% of conversations. No code changes, no infra issues.

1. Open dashboard, see failure rate spiked 3 days ago
2. Click a failing run, trace shows step 3 (tool selection) picking the wrong tool
3. Click "Why?" and see: a retrieved memory chunk "user prefers email" has 0.73 attribution weight, overriding the task context
4. Root cause found: stale memory preference conflicting with current task
5. Fix: adjust memory retrieval relevance threshold
6. Drift alert clears next day

That story, with screenshots, is your interview answer.

## Tech Stack (All Free, All Open Source)

No paid APIs at any point. Every component runs locally or self-hosted.

| Layer | Tool | Why this one |
| --- | --- | --- |
| Backend API | FastAPI | Async-native, you know it, production-proven |
| Message queue | Redis Streams | Lighter than Kafka at this scale, built-in backpressure |
| Async workers | Celery + Redis broker | Retry, dead-letter, rate limiting out of the box |
| Primary DB | PostgreSQL | Traces, run metadata, attribution scores |
| Time-series metrics | TimescaleDB (PG extension) | Same PG instance, no new service, free community edition |
| Full-text search | PostgreSQL tsvector | Skip Elasticsearch for MVP, upgrade path exists |
| Local LLM inference | Ollama (wraps llama.cpp) | For model router classifier + XAI computation, free, runs on CPU |
| Open-weight models | Llama 3.1 8B (routing), Qwen 2.5 7B (fallback) | Small enough for local, free weights |
| Dashboard | React + Vite + Recharts | Standard, fast build, good charting |
| Tracing standard | OpenTelemetry Python SDK | Industry standard, framework-agnostic |
| Load testing | Locust | Python-native, scriptable |
| Containers | Docker + docker-compose | Single command boots entire stack |
| CI | GitHub Actions | Free for public repos |

**Trade-off: Ollama on CPU is slow (\~2-5 tok/s).** Acceptable because router input is short (classify this prompt's complexity = small input). GPU recommended for >100 runs/hour. Document this, do not hide it.

## Architecture Overview

&#91;embedded content: architecture: SDK to dashboard, 7 components\]

The SDK sits inside the user's agent process. It captures traces with <3ms overhead and emits them to Redis Streams asynchronously. The ring buffer holds the last N traces in memory if Redis goes down. Celery workers consume from the stream, write structured trace data to PostgreSQL, and trigger the XAI Engine for attribution computation on flagged runs. TimescaleDB (a PostgreSQL extension, same instance) stores time-series metrics for drift detection. FastAPI serves the REST API and WebSocket connections to the React dashboard.

## Stage Gates

Each stage has a gate: a concrete condition that must be true before moving on. No gate passed = no next stage started. Trade-offs noted at each gate.

### Stage 0: Skeleton (Week 1)

Build the minimal repo structure, Docker Compose file (PostgreSQL + Redis + Celery worker), and a single FastAPI health endpoint. The SDK is a single Python file with the `@trace` decorator that writes a JSON blob to Redis Streams.

**Gate:** `docker compose up` starts all services. One decorated function call produces a trace row in PostgreSQL. Dashboard shows "1 trace" on a blank page.

**Trade-off:** You will want to design the schema carefully here. Resist. Use a single `traces` table with a JSONB column for the payload. Schema refinement is Stage 2 work. Getting the pipeline flowing end-to-end matters more than getting the schema right.

### Stage 1: Real Tracing (Weeks 2-3)

Add span hierarchy (parent\_span\_id), timing data, token counts, and prompt/completion capture to the trace format. Build the ring buffer for SDK-side failure isolation. Add framework adapters for LangChain and LangGraph (these are thin wrappers that call the same `@trace` internals).

**Gate:** A LangChain agent with 3+ tool calls produces a full trace tree with correct parent-child relationships. Kill Redis mid-run; the ring buffer holds traces and replays them when Redis recovers. Zero traces lost in the failure test.

**Trade-off:** You could support CrewAI and AutoGen here too. Do not. Two adapters prove the pattern. More adapters are Stage 5 polish, not core value. Each adapter is \~50 lines; the abstraction layer matters, not the adapter count.

### Stage 2: XAI Attribution Engine (Weeks 4-5)

This is the core differentiator. Build attention extraction for open-weight models (Llama 3.1 via Ollama) and input perturbation for closed models (any OpenAI-compatible API). Store attribution scores in a dedicated `attributions` table linked to spans. Compute memory influence scores for RAG contexts.

**Gate:** For a retrieval-augmented agent, the system produces per-token attribution scores that correctly identify which retrieved document chunk most influenced the final answer. Ground truth validated against a synthetic agent with known decision logic (you wrote the agent, you know which chunk should matter). Attribution accuracy > 70% on the synthetic suite.

**Trade-off:** Attention extraction is fast but noisy. Input perturbation is accurate but slow (N+1 forward passes for N input segments). Default to attention for open-weight models, perturbation for closed models. Do not try to unify them into one method. The two-path design is the honest engineering answer. \[VERIFY: 70% accuracy target against your synthetic suite\]

### Stage 3: Dashboard and Drift Detection (Week 6)

Build the React dashboard: trace timeline view, span detail panel with attribution heatmap, and a drift detection chart using KL divergence on attribution distributions over time. WebSocket for live trace streaming.

**Gate:** Dashboard renders a 1000-trace dataset in under 2 seconds. Drift detection correctly flags when a synthetic agent's behavior changes (you change the system prompt; the attribution distribution shifts; the alert fires). No false positives on 100 stable runs.

**Trade-off:** You will want to build a beautiful dashboard. Do not spend more than 2 days on UI. The heatmap and the drift chart are the two visuals that matter. Everything else is a table. Use Recharts, not D3. The goal is functional, not pretty. Pretty is Stage 5.

### Stage 4: Inference Router and Stress Testing (Week 7-8)

Build the complexity classifier (a small model via Ollama that scores query complexity 1-5) and the routing logic (simple queries to Llama 3.1 8B, complex to Qwen 2.5 7B or the user's preferred model). Add Locust stress testing: 50 concurrent agents, 10,000 traces, sustained throughput. Add fault injection: Redis down, Celery worker crash, database full.

**Gate:** Router correctly classifies 80%+ of queries against a labeled test set of 200 queries. System sustains 500 traces/second with p99 latency under 100ms for trace ingestion. All fault injection scenarios recover gracefully with zero data loss. \[VERIFY: 500 traces/sec on your hardware, may need to adjust target\]

**Trade-off:** The router is a demo of inference engineering, not a production model router. It proves you can build one. The routing logic is intentionally simple (threshold on complexity score). A production system would need A/B testing, cost tracking, and latency budgets. Acknowledge this in the README, do not build it.

### Stage 5: Polish and Documentation (Week 9)

Write the README with architecture diagram, quickstart (5-step), and a "Why Dexora" section. Record a 3-minute demo video. Add CrewAI adapter if time allows. Clean up code, add type hints everywhere, write docstrings for public APIs.

**Gate:** A developer who has never seen the project can go from `git clone` to seeing their first trace in under 10 minutes following only the README. Test this with one real person. If they cannot, the README is wrong, not the person.

**Trade-off:** You will want to add more features. Do not. A clean, documented, working tool with 6 stages of shipped gates is more impressive than a feature-rich mess. The README is the most important file in the repo. Spend real time on it.

## Lightweight Code Philosophy

Dexora is not a framework. It is a tool. The difference matters.

A framework asks you to restructure your code around it. A tool wraps around the code you already have. The SDK should be one decorator and one config call. If instrumenting an existing agent takes more than 3 lines of code, the SDK has failed.

**Target line counts (total, not per file):**

- SDK core (decorator, ring buffer, Redis emitter): \~400 lines
- Each framework adapter (LangChain, LangGraph): \~50 lines each
- XAI attribution engine (both paths): \~600 lines
- Inference router: \~200 lines
- API server (FastAPI): \~300 lines
- Dashboard (React): \~800 lines
- Total: under 2,500 lines of application code

If a function exceeds 30 lines, it is doing too much. If a module exceeds 200 lines, it needs splitting. If a class has more than 5 methods, question whether it needs to be a class at all.

**Specific constraints:**

- No abstraction layers that exist "in case we need them later." YAGNI is enforced, not suggested.
- No custom logging framework. Use Python's stdlib `logging` module.
- No ORM. Use raw SQL with `asyncpg`. The queries are simple; an ORM adds complexity for zero benefit at this scale.
- No custom serialization. Use Pydantic models and their built-in JSON serialization.
- No monorepo tooling. One repo, one pyproject.toml, one docker-compose.yml.
- Configuration via environment variables and a single `.env` file. No YAML config, no TOML config, no config service.

The test: if you remove a file and nothing breaks except the feature it implements, the architecture is right. If removing a file causes cascading failures across unrelated features, the architecture is wrong.

## Stress Testing Plan

Stress testing is not optional polish. It is the proof that the async pipeline actually works under load, and the proof that failure modes are handled, not just hoped away.

### Load Testing (Locust)

- **Baseline:** 50 concurrent simulated agents, each producing 10 traces/second. Sustained for 5 minutes. Target: zero dropped traces, p99 ingestion latency under 100ms.
- **Burst:** 200 concurrent agents for 30 seconds (simulating a deployment spike). Target: queue depth grows but no data loss. Recovery to baseline within 60 seconds after burst ends.
- **Sustained:** 50 agents for 1 hour. Target: no memory leaks, no connection pool exhaustion, no degradation in latency percentiles.

### Fault Injection

- **Redis down:** Kill Redis container mid-test. SDK ring buffer holds traces. Restart Redis. All buffered traces replay and appear in PostgreSQL within 30 seconds. \[VERIFY: ring buffer size vs. expected trace volume during outage window\]
- **Celery worker crash:** Kill one of two Celery workers. Remaining worker picks up the load. No duplicate processing (idempotency via trace\_id). Restart crashed worker; it rejoins without manual intervention.
- **Database full:** Fill PostgreSQL to disk limit. Celery workers back off with exponential retry. No crash, no data corruption. When disk space freed, processing resumes.
- **Slow XAI computation:** Inject artificial 10-second delay in attribution computation. Trace ingestion pipeline is not blocked (attribution is async, decoupled from trace storage). Dashboard shows traces immediately; attribution scores appear later.

### Synthetic Agent Eval Suite

This is the ground-truth validation for XAI attribution accuracy. Build 5 synthetic agents with known decision logic:

1. **Document selector:** Always picks the document containing a specific keyword. Attribution should highlight that keyword.
2. **Majority voter:** Picks the answer that appears in 2+ retrieved chunks. Attribution should spread across the agreeing chunks.
3. **Recency bias agent:** Always prefers the most recently dated document. Attribution should weight the date field.
4. **Contrarian agent:** Always picks the answer that contradicts the majority. Attribution should highlight the minority chunk.
5. **Random agent:** Picks randomly. Attribution should show diffuse, low-confidence scores (no single dominant source).

Each synthetic agent runs 100 times. Attribution accuracy = percentage of runs where the top-attributed input matches the known causal input. Target: >70% accuracy on agents 1-4, and <30% peak attribution on agent 5 (confirming it correctly identifies the absence of a clear signal). \[MEASURE: actual accuracy numbers on your hardware with your chosen models\]

## What This Proves to a Hiring Manager

Dexora is not a weekend project dressed up as a portfolio piece. Each stage maps directly to a skill that AI infrastructure teams need and that most candidates cannot demonstrate with coursework or Kaggle notebooks.

| Stage | Skill demonstrated | Why it matters for the role |
| --- | --- | --- |
| Stage 0 (Skeleton) | Docker Compose orchestration, async pipeline design | Shows you can stand up a multi-service system from scratch, not just write scripts |
| Stage 1 (Tracing) | Distributed tracing, OpenTelemetry concepts, failure isolation | Core observability infrastructure; ring buffer shows you think about what happens when things break |
| Stage 2 (XAI Engine) | Attention mechanism internals, input perturbation, attribution scoring | The differentiator; most backend engineers cannot explain how attention works, let alone extract and use it |
| Stage 3 (Dashboard) | Real-time data visualization, WebSocket, KL divergence for drift | Proves you can build the full loop from data collection to human-readable insight |
| Stage 4 (Router) | Inference engineering, model routing, load testing methodology | Shows you understand cost/latency trade-offs in production LLM serving |
| Stage 5 (Polish) | Technical writing, developer experience design | A clean README and 10-minute onboarding proves you build for other engineers, not just for yourself |

**The narrative in one sentence:** "I built an observability tool for AI agents that uses XAI techniques to explain why an agent made a decision, with async distributed tracing, drift detection, and inference routing, all on a free open-source stack."

That sentence hits four keywords most AI infra JDs mention: observability, XAI/explainability, distributed tracing, and inference engineering. The fact that it is a working tool (not a notebook, not a blog post) is the proof.

## Timeline and Realistic Expectations

### Build Timeline

9 weeks full-time, or 14-16 weeks at \~25 hours/week alongside other work. This assumes you are the sole developer and that you have a machine that can run Ollama with a 7B-8B parameter model (minimum 16GB RAM, ideally with a GPU but CPU works, just slower).

| Week | Stage | Key deliverable |
| --- | --- | --- |
| 1 | Stage 0 | Docker Compose up, first trace in DB |
| 2-3 | Stage 1 | Span hierarchy, ring buffer, 2 framework adapters |
| 4-5 | Stage 2 | XAI attribution engine, synthetic eval suite |
| 6 | Stage 3 | Dashboard with heatmap and drift detection |
| 7-8 | Stage 4 | Inference router, Locust stress tests, fault injection |
| 9 | Stage 5 | README, demo video, code cleanup |

### What Can Go Wrong

- **Ollama on CPU is slow.** Attribution computation on a 7B model without GPU takes 5-15 seconds per inference. This is fine for the tool (attribution is async), but makes development iteration painful. Mitigation: use Llama 3.1 8B Q4 quantized for development, full precision only for final benchmarks.
- **React dashboard scope creep.** The temptation to build a beautiful UI is real. Mitigation: the gate says "functional, not pretty." If the heatmap renders and the drift chart works, Stage 3 is done.
- **Framework adapter breakage.** LangChain and LangGraph change their APIs frequently. Pin your dependency versions. Do not chase latest.

### Realistic GitHub Adoption

&#91;Likely\] 50-200 stars in the first 6 months if you do three things: post a clear demo GIF in the README, write one technical blog post explaining the XAI attribution approach, and share it in 2-3 relevant communities (r/MachineLearning, LangChain Discord, AI infra Slack groups). Do not expect thousands of stars. This is a niche tool for a niche audience. 50 real users who find it useful and file issues are worth more than 5,000 stars from people who never install it.

&#91;Guessing\] The blog post will drive more traffic than the GitHub README alone. Write it after Stage 3 is complete so you have the attribution heatmap screenshots to show.

### What This Is Not

This is not a startup. This is not a product you are going to sell. This is a proof-of-engineering artifact that demonstrates you can design, build, test, and document a real tool in the AI agent infrastructure space. It lives on your resume and your GitHub. It answers the interview question "tell me about a system you built" with something that the interviewer can clone and run in 10 minutes.
