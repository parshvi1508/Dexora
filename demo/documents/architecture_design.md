# Dexora Architecture Design

## System Overview
Dexora is an observability platform for AI agents. It collects traces from agent execution,
computes XAI attributions to explain decisions, and detects behavioral drift over time.

## Core Components

### SDK Layer
- Python SDK with decorators (@trace, @span) for manual instrumentation
- LangChain adapter (callback handler) for automatic tracing
- Async-first design with batched trace ingestion
- PII scrubbing before data leaves the application

### API Server (FastAPI)
- Trace ingestion: POST /api/v1/traces/ingest (batch spans)
- Trace query: GET /api/v1/traces (filtered, paginated)
- Attribution compute: POST /api/v1/attribution/compute (async task)
- Drift detection: POST /api/v1/drift/baseline, GET /api/v1/drift/{agent}
- Kaggle workflow: GET /traces/export, POST /attributions/import
- Authentication: API key with scoped permissions (read, write, admin)

### Storage Layer
- PostgreSQL: Traces, spans, attributions, drift baselines, API keys
- Redis: Task queue, rate limiting, caching, real-time metrics

### Attribution Engine
Two complementary XAI methods:

#### Perturbation-Based (Server-Side)
- Masks each input segment, re-runs LLM via Groq API
- Measures output change to quantify segment importance
- No GPU needed. Runs on API server. Real-time capable.
- Cost: ~5 Groq API calls per attribution (one per segment)

#### Attention-Based (GPU Required)
- Loads open-weight model (Llama 3.1 8B, 4-bit quantized)
- Extracts attention weights from last 3 transformer layers
- Averages across attention heads for robust scoring
- Requires GPU. Batch process on Kaggle or cloud GPU.
- Cost: Free on Kaggle (30 hrs/week), or ~$0.50/hr cloud GPU

### Drift Detection
- Computes behavioral fingerprint from trace distributions
- KL divergence between current and baseline distributions
- Configurable thresholds and alerting
- Baseline auto-refresh option for expected evolution

## Security Model
- API key authentication with scoped permissions
- PII scrubbing at SDK level before transmission
- TLS in transit, encrypted at rest
- Audit logging for all administrative actions
- No model weights or training data stored

## Deployment Architecture
- Docker Compose for development
- Kubernetes for production (Helm chart provided)
- Cloud-agnostic: works on AWS, GCP, Azure, or self-hosted
- Minimum requirements: 2 vCPU, 4GB RAM, 20GB storage
