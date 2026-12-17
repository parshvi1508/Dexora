# Dexora

**AI Agent Observability with Explainable Attribution**

Dexora is an observability platform for AI agents. It captures execution traces, explains why an agent produced each response using XAI (Explainable AI) methods, and detects when agent behavior drifts from baseline.

Think of it as "Datadog for AI agents", but focused on explainability rather than just metrics.

## Why Dexora Exists

When an AI agent answers a question wrong in production, teams ask: "Why did it say that?"

Traditional observability (latency, error rates, logs) cannot answer this. Dexora can. It traces every step of agent execution, then runs attribution analysis to show which parts of the input (system instructions, retrieved context, user query) drove the output.

This matters for:
- **Debugging**: "The agent ignored the retrieved docs and hallucinated" vs "The agent over-relied on system instructions"
- **Compliance**: Auditable explanation of every AI decision
- **Drift monitoring**: "Agent behavior changed after we updated the prompt template"

## How It Works

```mermaid
flowchart TD
    subgraph SDK ["Python SDK (runs in your app)"]
        A["@dexora.trace decorator"] --> B["LangChain callback handler"]
        B --> C["Batch span emitter"]
        C --> D["PII scrubber"]
    end

    subgraph API ["Dexora API Server"]
        E["Trace ingestion"] --> F["PostgreSQL storage"]
        E --> G["Redis cache"]
        H["Perturbation engine"] --> I["Groq API (free tier)"]
        J["Drift engine"] --> K["KL divergence baseline"]
        L["Kaggle export endpoint"]
    end

    subgraph Kaggle ["Kaggle GPU Notebook (batch)"]
        M["Load exported traces"] --> N["4-bit quantized Llama 3.1 8B"]
        N --> O["Extract attention weights"]
        O --> P["Score input segments"]
    end

    D -->|"HTTP POST /traces/ingest"| E
    L -->|"JSON file upload"| M
    P -->|"POST /attributions/import"| H

    style SDK fill:#1a1a2e,stroke:#e94560,color:#eee
    style API fill:#1a1a2e,stroke:#0f3460,color:#eee
    style Kaggle fill:#1a1a2e,stroke:#16213e,color:#eee
```

## User Flow

```mermaid
flowchart LR
    subgraph Step1 ["1. Instrument"]
        A1["Add SDK to your agent"] --> A2["Traces auto-captured"]
    end

    subgraph Step2 ["2. Observe"]
        B1["View traces in dashboard"] --> B2["See span-level detail"]
    end

    subgraph Step3 ["3. Explain"]
        C1["Run perturbation attribution\n(real-time, via API)"] --> C2["See which input segments\ndrove each response"]
    end

    subgraph Step4 ["4. Deep Analyze"]
        D1["Export traces to Kaggle"] --> D2["Run attention extraction\n(GPU, batch)"]
        D2 --> D3["Import results back"]
    end

    subgraph Step5 ["5. Monitor"]
        E1["Set drift baseline"] --> E2["Get alerts when\nbehavior changes"]
    end

    Step1 --> Step2 --> Step3 --> Step4 --> Step5
```

## Two XAI Methods

Dexora uses two complementary methods to explain agent decisions. Neither requires training a model, they both work with pre-trained models as-is.

### Perturbation-based (real-time, no GPU needed)

Masks each input segment, re-runs the LLM via Groq API, and measures how much the output changes. If removing a segment changes the output a lot, that segment was important.

```
Input: [system_instructions] [retrieved_context] [user_query]
                                    |
Mask "retrieved_context", re-run LLM, compare output
                                    |
Output changed 73% --> retrieved_context had 73% attribution
```

### Attention-based (batch, Kaggle GPU)

Loads a 4-bit quantized open-weight model (Llama 3.1 8B) on Kaggle's free T4 GPUs, feeds in the same prompts, and reads which tokens the model's attention heads focused on per input segment.

```
Input tokens --> Llama 3.1 8B (4-bit NF4) --> Attention weight matrix
                                    |
Aggregate attention per segment --> system_instructions: 15%, retrieved_context: 72%, user: 13%
```

## Quick Start

### Prerequisites

- Docker and Docker Compose
- Python 3.11 or later
- A Groq API key (free at groq.com, for perturbation attribution)

### 1. Start the services

```bash
docker compose up -d
```

This starts the API server (port 8000), PostgreSQL (port 5433), and Redis (port 6380).

### 2. Verify health

```bash
curl http://localhost:8000/api/v1/health
```

Expected: `{"status": "healthy", "database": "up", "redis": "up"}`

### 3. Run the demo agent

The demo runs a LangChain RAG agent with 20 diverse queries against local documents, capturing traces automatically.

```bash
cd demo
pip install -e ".[dev]"
python run_agent.py
```

### 4. Check traces

```bash
curl -H "X-API-Key: YOUR_KEY" http://localhost:8000/api/v1/traces
```

### 5. Run attribution (optional, needs Groq key)

Set `GROQ_API_KEY` in `.env`, restart the API, then:

```bash
curl -X POST -H "X-API-Key: YOUR_KEY" \
  http://localhost:8000/api/v1/attribution/compute \
  -H "Content-Type: application/json" \
  -d '{"span_id": "SPAN_ID_HERE"}'
```

## SDK Usage

### Decorator-based tracing

```python
from dexora.sdk import DexoraSDK

sdk = DexoraSDK(api_url="http://localhost:8000", api_key="YOUR_KEY")

@sdk.trace(agent_name="my-agent")
def answer_question(question: str) -> str:
    # Your agent logic here
    return response
```

### LangChain integration

```python
from dexora.sdk.adapters.langchain import DexoraLangChainHandler

handler = DexoraLangChainHandler(
    api_url="http://localhost:8000",
    api_key="YOUR_KEY",
    agent_name="my-rag-agent"
)

chain = RetrievalQA.from_chain_type(llm=llm, retriever=retriever)
chain.invoke({"query": question}, config={"callbacks": [handler]})
# Traces captured automatically: LLM calls, retriever spans, chain spans
```

## API Reference

| Method | Path | What it does |
|--------|------|-------------|
| GET | `/api/v1/health` | Service health check |
| POST | `/api/v1/traces/ingest` | Ingest agent execution traces |
| GET | `/api/v1/traces` | List traces with filtering and pagination |
| GET | `/api/v1/traces/{trace_id}` | Full trace detail with spans |
| GET | `/api/v1/traces/{trace_id}/spans` | List spans for a trace |
| POST | `/api/v1/attribution/compute` | Trigger perturbation attribution for a span |
| GET | `/api/v1/spans/{span_id}/attribution` | Get attribution results |
| POST | `/api/v1/attribution/counterfactual` | Counterfactual analysis |
| POST | `/api/v1/drift/baseline` | Create drift detection baseline |
| GET | `/api/v1/drift/{agent_name}` | Check drift status |
| GET | `/api/v1/router/classify` | Classify text intent |
| GET | `/api/v1/traces/export` | Export traces for Kaggle batch processing |
| POST | `/api/v1/attributions/import` | Import Kaggle attribution results |
| GET | `/api/v1/admin/dlq` | View dead letter queue |

## Kaggle Workflow (Attention Extraction)

Since this project runs on hardware without a GPU, attention extraction happens on Kaggle's free T4 GPUs (30 hours per week).

**Steps:**

1. Export traces from local Dexora: `GET /traces/export?needs_attribution=true`
2. Save the JSON file, upload it as a Kaggle dataset
3. Run `notebooks/kaggle_attention_extraction.ipynb` on Kaggle with GPU enabled
4. Download the results JSON
5. Import back: `POST /attributions/import` with the results

The notebook handles 4-bit NF4 quantization (fits 8B model in about 5GB VRAM), OOM recovery, batch processing, and checkpointing.

## Confidence Scoring

Attribution results include a confidence score (0.0 to 1.0) that reflects how trustworthy the scores are:

| Segments | Confidence range | Meaning |
|----------|-----------------|---------|
| 1 segment | 0.15 to 0.30 | Trivially 100%, no comparison possible |
| 2 segments | 0.55 to 0.80 | Minimal comparison, moderate reliability |
| 3 or more | 0.75 to 1.00 | Strong differentiation, high reliability |

For RAG agents, prompts are automatically decomposed into three segments: `system_instructions`, `retrieved_context`, and `user_query`, which gives the highest confidence scores and the most useful attribution breakdown.

## Architecture Decisions

Every significant technical decision is documented in `decisions-tradeoffs/` as an Architecture Decision Record (ADR). There are 35 ADRs covering:

- Why PostgreSQL over SQLite (ADR-001)
- Why asyncio over Celery (ADR-003)
- Dual-path XAI strategy (ADR-004)
- Perturbation as default method (ADR-020)
- Confidence scoring methodology (ADR-033)
- LLM-only export filtering (ADR-034)
- RAG segment decomposition (ADR-035)

See `decisions-tradeoffs/` for the full list.

## Project Structure

```
dexora/
  sdk/                 # Python SDK for instrumenting AI agents
    adapters/          # LangChain, LangGraph callback handlers
    core.py            # Trace context, decorators
    buffer.py          # Ring buffer for trace batching
    emitter.py         # HTTP batch emitter
    scrubber.py        # PII scrubbing before emission
  server/
    api/               # Route handlers
      traces.py        # Trace ingestion and querying
      attributions.py  # XAI attribution endpoints
      drift.py         # Drift detection endpoints
      kaggle.py        # Export/import for Kaggle workflow
      router.py        # Intent classification
      admin.py         # Dead letter queue management
    core/              # Infrastructure
      db.py            # asyncpg connection pool
      redis.py         # Redis client
      auth.py          # API key authentication
      ratelimit.py     # Rate limiting
      config.py        # Settings from environment
    engines/           # Business logic
      xai.py           # Attribution engine (strategy pattern)
      drift.py         # KL divergence drift detection
      router.py        # Rule-based intent classifier
      embedder.py      # Text embedding for similarity
      llm_client.py    # Groq API client
    models/            # Pydantic schemas
    pipeline.py        # Async ingestion pipeline
    main.py            # FastAPI app factory
demo/
  agent.py             # RAG agent with 20 diverse queries
  documents/           # Knowledge base (architecture, ops, security docs)
  run_agent.py         # End-to-end demo runner
notebooks/
  kaggle_attention_extraction.ipynb  # GPU notebook for attention extraction
  exported_traces.json               # Pre-exported traces for Kaggle
migrations/            # SQL schema migrations
tests/
  unit/                # 70 tests, no external dependencies
  integration/         # Full API tests against real PostgreSQL and Redis
  chaos/               # Fault injection (DB kill, Redis kill, concurrency)
  load/                # Locust stress tests
  synthetic/           # Attribution accuracy benchmarks
decisions-tradeoffs/   # 35 Architecture Decision Records
SPECS/                 # 15 role-based specification documents
```

## Tech Stack

| Component | Technology | Why |
|-----------|-----------|-----|
| API framework | FastAPI with uvicorn | Async-native, OpenAPI docs for free |
| Database | PostgreSQL 16 with asyncpg | JSONB for trace payloads, no ORM overhead |
| Cache | Redis 7 with hiredis | Rate limiting, response caching |
| LLM API | Groq (free tier) | Fast inference for perturbation attribution |
| GPU compute | Kaggle (free tier, 30 hrs/week) | Attention extraction with open-weight models |
| Quantization | bitsandbytes NF4 | Fits 8B model in about 5GB VRAM |
| Containerization | Docker Compose | Single command local deployment |
| SDK | Python with decorators and callbacks | Zero-config instrumentation |

## Testing

```bash
# Unit tests (fast, no external dependencies)
pytest tests/unit/ -v

# Integration tests (needs PostgreSQL and Redis running)
docker compose up -d postgres redis
python migrations/migrate.py
pytest tests/integration/ -v

# Chaos tests (simulates infrastructure failures)
pytest tests/chaos/ -v

# Load tests (needs full stack running)
docker compose up -d
python tests/load/run_stress.py baseline
```

## Current Status

| Area | Progress | Notes |
|------|----------|-------|
| Backend API | 95% | 15 endpoints, auth, rate limiting, all working |
| Python SDK | 90% | Decorators, LangChain adapter, PII scrubbing |
| XAI Attribution | 85% | Both methods working, confidence scoring calibrated |
| Drift Detection | 80% | KL divergence baselines, needs more production testing |
| Demo Pipeline | 90% | 20 queries, 27 real traces in database |
| Frontend | 85% | Trace list, detail waterfall, attribution heatmap, drift, health dashboard |
| WebSocket | 90% | Live trace streaming, reconnect with backoff |
| Documentation | 95% | 37 ADRs, 15 SPECS, deployment guide |
| Tests | 95% | 166 unit tests passing, integration and chaos suites |
| Cloud Deploy | 0% | Deployment guide ready, needs Railway setup |

## License

MIT
