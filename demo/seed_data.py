"""Seed deployed DB with realistic demo data. Idempotent, tagged for cleanup.

Usage:
    python -m demo.seed_data           # seed
    python -m demo.seed_data --clean   # remove seeded data
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import random
import uuid
from datetime import UTC, datetime, timedelta

import asyncpg
import orjson

from dexora.server.core.dsn import asyncpg_dsn

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger(__name__)

SEED_TAG = "dexora-demo-seed"
AGENT_NAME = "demo-rag-agent"

MODELS = ["openai/gpt-oss-20b", "openai/gpt-oss-120b"]
SPAN_NAMES_CHAIN = ["RetrievalQA", "StuffDocumentsChain", "LLMChain"]
SPAN_NAMES_RETRIEVAL = ["FAISS.similarity_search", "document_retriever"]
SPAN_NAMES_LLM = ["ChatGroq", "llm_call"]
DOC_CHUNKS = [
    "ai_safety_policy.md (chunk 1): Human oversight requirements",
    "ai_safety_policy.md (chunk 2): Drift monitoring threshold 0.15",
    "product_documentation.md (chunk 1): Trace capture overview",
    "product_documentation.md (chunk 2): Attribution analysis method",
    "company_faq.md (chunk 1): Tech stack Python/TypeScript",
    "deployment_guide.md (chunk 1): Docker setup steps",
]
QUERIES = [
    "What is our AI safety policy?",
    "How do I deploy Dexora?",
    "What programming languages are used?",
    "How does attribution work?",
    "What is the incident response process?",
    "What cloud providers are supported?",
    "How do I report a bug?",
    "What are the resource requirements?",
    "What is memory influence score?",
    "How does drift detection work?",
]


def _now() -> datetime:
    return datetime.now(UTC)


def _past(minutes: int) -> datetime:
    return _now() - timedelta(minutes=minutes)


def _gen_trace(idx: int) -> dict:
    """Generate one realistic trace with 3-5 spans."""
    trace_id = uuid.uuid4()
    base_time = _past(random.randint(5, 1440))
    model = random.choice(MODELS)
    query = QUERIES[idx % len(QUERIES)]

    spans = []
    total_tokens = 0
    t = base_time

    chain_span_id = uuid.uuid4()
    chain_dur = random.uniform(0.8, 2.5)
    spans.append(
        {
            "id": chain_span_id,
            "trace_id": trace_id,
            "parent_span_id": None,
            "name": "RetrievalQA",
            "span_type": "chain",
            "started_at": t,
            "ended_at": t + timedelta(seconds=chain_dur),
            "input_data": orjson.dumps({"query": query}).decode(),
            "output_data": None,
            "tokens_used": None,
            "model": None,
            "metadata": orjson.dumps({"source": SEED_TAG}).decode(),
        }
    )

    ret_span_id = uuid.uuid4()
    ret_dur = random.uniform(0.05, 0.3)
    t2 = t + timedelta(seconds=0.01)
    retrieved = random.sample(DOC_CHUNKS, k=min(3, len(DOC_CHUNKS)))
    spans.append(
        {
            "id": ret_span_id,
            "trace_id": trace_id,
            "parent_span_id": chain_span_id,
            "name": random.choice(SPAN_NAMES_RETRIEVAL),
            "span_type": "retrieval",
            "started_at": t2,
            "ended_at": t2 + timedelta(seconds=ret_dur),
            "input_data": orjson.dumps({"query": query}).decode(),
            "output_data": orjson.dumps({"documents": retrieved}).decode(),
            "tokens_used": None,
            "model": None,
            "metadata": orjson.dumps({"source": SEED_TAG, "k": 3}).decode(),
        }
    )

    llm_span_id = uuid.uuid4()
    llm_dur = random.uniform(0.3, 1.5)
    tokens = random.randint(80, 350)
    total_tokens += tokens
    t3 = t2 + timedelta(seconds=ret_dur + 0.01)
    spans.append(
        {
            "id": llm_span_id,
            "trace_id": trace_id,
            "parent_span_id": chain_span_id,
            "name": random.choice(SPAN_NAMES_LLM),
            "span_type": "llm_call",
            "started_at": t3,
            "ended_at": t3 + timedelta(seconds=llm_dur),
            "input_data": orjson.dumps(
                {"prompt": f"Answer based on context: {query}"[:200]}
            ).decode(),
            "output_data": orjson.dumps(
                {
                    "response": f"Based on the documentation, {query.lower().replace('?', '')}..."[
                        :200
                    ]
                }
            ).decode(),
            "tokens_used": tokens,
            "model": model,
            "metadata": orjson.dumps({"source": SEED_TAG}).decode(),
        }
    )

    spans[0]["output_data"] = spans[-1]["output_data"]
    spans[0]["ended_at"] = spans[-1]["ended_at"]

    return {
        "trace_id": trace_id,
        "agent_name": AGENT_NAME,
        "status": "completed",
        "started_at": base_time,
        "ended_at": spans[-1]["ended_at"],
        "metadata": orjson.dumps({"source": SEED_TAG, "query": query}).decode(),
        "total_tokens": total_tokens,
        "total_cost_usd": 0.0,
        "model_used": model,
        "spans": spans,
    }


def _gen_attribution(span: dict) -> dict:
    """Generate a realistic attribution result for an LLM span."""
    segments = [
        "system_prompt",
        "user_query",
        "retrieved_doc_1",
        "retrieved_doc_2",
        "retrieved_doc_3",
    ]
    raw = [random.uniform(0.05, 0.6) for _ in segments]
    total = sum(raw)
    scores = [round(s / total, 3) for s in raw]
    scores[-1] = round(1.0 - sum(scores[:-1]), 3)

    return {
        "id": uuid.uuid4(),
        "span_id": span["id"],
        "method": "perturbation",
        "input_segments": orjson.dumps(segments).decode(),
        "scores": orjson.dumps(scores).decode(),
        "computed_at": span["ended_at"],
        "confidence": round(random.uniform(0.75, 0.95), 3),
    }


def _gen_baseline(traces: list[dict]) -> dict:
    """Generate a drift baseline from trace attributions."""
    avg_dist = {
        "system_prompt": round(random.uniform(0.08, 0.15), 4),
        "user_query": round(random.uniform(0.25, 0.35), 4),
        "retrieved_doc": round(random.uniform(0.40, 0.55), 4),
        "other": 0.0,
    }
    avg_dist["other"] = round(1.0 - sum(avg_dist.values()), 4)

    return {
        "id": uuid.uuid4(),
        "agent_name": AGENT_NAME,
        "attribution_distribution": orjson.dumps(avg_dist).decode(),
        "computed_at": _now(),
        "sample_count": len(traces),
    }


async def seed(db_url: str) -> None:
    conn = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        traces = [_gen_trace(i) for i in range(20)]

        for t in traces:
            await conn.execute(
                """INSERT INTO traces (id, agent_name, status, started_at, ended_at,
                   metadata, total_tokens, total_cost_usd, model_used)
                   VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9)
                   ON CONFLICT (id) DO NOTHING""",
                t["trace_id"],
                t["agent_name"],
                t["status"],
                t["started_at"],
                t["ended_at"],
                t["metadata"],
                t["total_tokens"],
                t["total_cost_usd"],
                t["model_used"],
            )
            for s in t["spans"]:
                await conn.execute(
                    """INSERT INTO spans (id,trace_id,parent_span_id,name,span_type,
                       started_at,ended_at,input_data,output_data,tokens_used,model,metadata)
                       VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12)
                       ON CONFLICT (id) DO NOTHING""",
                    s["id"],
                    s["trace_id"],
                    s["parent_span_id"],
                    s["name"],
                    s["span_type"],
                    s["started_at"],
                    s["ended_at"],
                    s["input_data"],
                    s["output_data"],
                    s["tokens_used"],
                    s["model"],
                    s["metadata"],
                )

        log.info("[Seed] Inserted %d traces with spans", len(traces))

        llm_spans = [s for t in traces for s in t["spans"] if s["span_type"] == "llm_call"]
        attr_spans = random.sample(llm_spans, k=min(5, len(llm_spans)))
        for s in attr_spans:
            attr = _gen_attribution(s)
            await conn.execute(
                """INSERT INTO attributions (id,span_id,method,input_segments,scores,computed_at,confidence)
                   VALUES ($1,$2,$3,$4,$5,$6,$7)
                   ON CONFLICT (id) DO NOTHING""",
                attr["id"],
                attr["span_id"],
                attr["method"],
                attr["input_segments"],
                attr["scores"],
                attr["computed_at"],
                attr["confidence"],
            )
        log.info("[Seed] Inserted %d attributions", len(attr_spans))

        baseline = _gen_baseline(traces)
        await conn.execute(
            """INSERT INTO drift_baselines (id,agent_name,attribution_distribution,computed_at,sample_count)
               VALUES ($1,$2,$3,$4,$5)
               ON CONFLICT (agent_name) DO UPDATE SET
                 attribution_distribution=EXCLUDED.attribution_distribution,
                 computed_at=EXCLUDED.computed_at,
                 sample_count=EXCLUDED.sample_count""",
            baseline["id"],
            baseline["agent_name"],
            baseline["attribution_distribution"],
            baseline["computed_at"],
            baseline["sample_count"],
        )
        log.info("[Seed] Drift baseline created for '%s' (%d samples)", AGENT_NAME, len(traces))

        log.info("[Seed] Done. All data tagged with source='%s'", SEED_TAG)
    finally:
        await conn.close()


async def clean(db_url: str) -> None:
    conn = await asyncpg.connect(asyncpg_dsn(db_url))
    try:
        await conn.execute("DELETE FROM drift_baselines WHERE agent_name=$1", AGENT_NAME)
        await conn.execute("DELETE FROM drift_alerts WHERE agent_name=$1", AGENT_NAME)

        trace_ids = await conn.fetch(
            "SELECT id FROM traces WHERE metadata->>'source' = $1", SEED_TAG
        )
        ids = [r["id"] for r in trace_ids]

        if ids:
            await conn.execute(
                "DELETE FROM attributions WHERE span_id IN (SELECT id FROM spans WHERE trace_id = ANY($1::uuid[]))",
                ids,
            )
            await conn.execute("DELETE FROM spans WHERE trace_id = ANY($1::uuid[])", ids)
            await conn.execute("DELETE FROM traces WHERE id = ANY($1::uuid[])", ids)

        log.info("[Clean] Removed %d seeded traces, baselines, and alerts", len(ids))
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed/clean Dexora demo data")
    parser.add_argument("--clean", action="store_true", help="Remove seeded data")
    parser.add_argument(
        "--db-url",
        default=os.environ.get("DATABASE_URL", "postgresql://dexora:dexora@localhost:5432/dexora"),
    )
    args = parser.parse_args()

    if args.clean:
        asyncio.run(clean(args.db_url))
    else:
        asyncio.run(seed(args.db_url))


if __name__ == "__main__":
    main()
