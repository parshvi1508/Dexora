# Dexora Product Documentation

## What is Dexora?
Dexora is an open-source observability and debugging platform for AI agents. It provides trace capture, attribution analysis, and drift detection for any Python-based AI agent framework.

## Quick Start

### Installation
```
pip install dexora
```

### Setup
1. Start the backend: `docker-compose up -d`
2. Add two lines to your agent code:
   ```python
   from dexora.sdk.adapters.langchain import DexoraCallbackHandler

   handler = DexoraCallbackHandler()
   ```
3. Pass the handler as a callback to your agent chain.

## Key Features

### Trace Capture
Every LLM call, tool invocation, and memory retrieval is captured as a span within a trace. Each trace represents one complete agent run. Overhead is less than 3 milliseconds per span.

### Attribution Analysis
Dexora uses Explainable AI (XAI) techniques to answer **why** an agent made a decision. The perturbation method works with any model by systematically removing input segments and measuring output change. Attribution scores range from 0.0 (no influence) to 1.0 (sole driver of output).

### Drift Detection
When agent behavior changes over time, drift detection catches it. The system tracks attribution distributions across runs and computes KL divergence. A spike above the threshold (default 0.15) triggers an alert.

### Memory Influence Score
For RAG agents, Dexora computes how much each retrieved document chunk influenced the final output versus the user's original query. High memory influence (above 0.5) may indicate the retrieval is overriding user intent.

## API Endpoints
- `POST /api/v1/traces/ingest` — submit trace data
- `GET /api/v1/traces` — list all traces
- `GET /api/v1/traces/{id}` — get trace detail with spans
- `GET /api/v1/spans/{id}/attribution` — get attribution scores
- `POST /api/v1/attribution/compute` — trigger attribution computation
- `POST /api/v1/drift/baseline` — create drift baseline
- `GET /api/v1/drift/{agent_name}` — check drift status
