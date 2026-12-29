"""End-to-end demo: real LangChain RAG agent traced through Dexora.

Runs 5 queries, triggers attribution on one span, creates drift baseline.
One command: python -m demo.run_agent

Requires:
  - Dexora backend running (docker-compose up)
  - GROQ_API_KEY env var set (free tier), optionally GROQ_MODEL
  - DEXORA_API_KEY env var set (admin scope)
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time

import httpx
from dotenv import load_dotenv

from demo.agent import DEMO_QUERIES, build_chain, build_vectorstore
from dexora.sdk import init as dexora_init
from dexora.sdk.adapters.langchain import DexoraCallbackHandler

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
    stream=sys.stdout,
)
log = logging.getLogger(__name__)

DEXORA_ENDPOINT = os.environ.get("DEXORA_ENDPOINT", "http://localhost:8000")
DEXORA_API_KEY = os.environ.get("DEXORA_API_KEY", "")
AGENT_NAME = "demo-rag-agent"


def _header() -> None:
    print()
    print("=" * 60)
    print("  Dexora E2E Demo — Real Agent, Real Traces, Real XAI")
    print("=" * 60)
    print()


def _check_prereqs() -> bool:
    ok = True
    if not os.environ.get("GROQ_API_KEY"):
        print("[ERROR] GROQ_API_KEY not set. Get free key at console.groq.com")
        ok = False
    if not DEXORA_API_KEY:
        print("[ERROR] DEXORA_API_KEY not set. Create one via admin endpoint or migration.")
        ok = False
    return ok


async def _check_health() -> bool:
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.get(f"{DEXORA_ENDPOINT}/api/v1/health")
            data = r.json()
            if data.get("status") == "healthy":
                print(f"[OK] Dexora backend healthy at {DEXORA_ENDPOINT}")
                return True
            print(f"[WARN] Backend degraded: {data}")
            return True
    except Exception as e:
        print(f"[ERROR] Cannot reach Dexora at {DEXORA_ENDPOINT}: {e}")
        return False


async def _run_queries(chain, handler: DexoraCallbackHandler) -> list[dict]:
    results = []
    for i, query in enumerate(DEMO_QUERIES, 1):
        print(f'\n[{i}/{len(DEMO_QUERIES)}] Query: "{query}"')
        t0 = time.perf_counter()

        try:
            result = await asyncio.to_thread(
                chain.invoke, {"query": query}, config={"callbacks": [handler]}
            )
            elapsed = time.perf_counter() - t0
            answer = result.get("result", "")[:100]
            sources = [
                doc.metadata.get("source", "?").split("/")[-1]
                for doc in result.get("source_documents", [])
            ]
            print(f"  → Answer: {answer}...")
            print(f"  → Sources: {', '.join(sources)}")
            print(f"  → Time: {elapsed:.1f}s")
            results.append(result)
        except Exception as e:
            print(f"  → ERROR: {e}")

    return results


async def _trigger_attribution() -> dict | None:
    """Find first LLM span and trigger attribution."""
    headers = {"X-API-Key": DEXORA_API_KEY}
    async with httpx.AsyncClient(timeout=30, base_url=DEXORA_ENDPOINT) as c:
        r = await c.get(
            "/api/v1/traces", params={"agent_name": AGENT_NAME, "limit": 1}, headers=headers
        )
        if r.status_code != 200:
            print(f"[WARN] Cannot list traces: {r.status_code}")
            return None

        traces = r.json().get("traces", [])
        if not traces:
            print("[WARN] No traces found for attribution")
            return None

        trace_id = traces[0]["id"]
        r2 = await c.get(f"/api/v1/traces/{trace_id}/spans", headers=headers)
        if r2.status_code != 200:
            print(f"[WARN] Cannot list spans: {r2.status_code}")
            return None

        spans = r2.json()
        llm_spans = [s for s in spans if s["span_type"] == "llm_call"]
        if not llm_spans:
            print("[WARN] No LLM spans found")
            return None

        span_id = llm_spans[0]["id"]
        print(f"\n[Attribution] Triggering for span {span_id[:8]}...")

        r3 = await c.post(
            "/api/v1/attribution/compute",
            json={"span_id": span_id, "method": "perturbation"},
            headers=headers,
        )
        if r3.status_code == 202:
            task = r3.json()
            print(f"  → Task: {task.get('task_id', '?')}, status: {task.get('status', '?')}")

            await asyncio.sleep(3)

            r4 = await c.get(f"/api/v1/spans/{span_id}/attribution", headers=headers)
            if r4.status_code == 200:
                attr = r4.json().get("attribution", {})
                segments = attr.get("input_segments", [])
                scores = attr.get("scores", [])
                if segments and scores:
                    print("  → Attribution scores:")
                    for seg, score in zip(segments, scores):
                        label = "← HIGH" if score > 0.4 else ""
                        print(f"     {seg}: {score:.3f} {label}")
                    return attr
                else:
                    print(
                        "  → Attribution still computing, "
                        f"check /api/v1/spans/{span_id}/attribution later"
                    )
            else:
                print(f"  → Attribution not ready yet (status {r4.status_code})")
        else:
            print(f"  → Attribution trigger failed: {r3.status_code} {r3.text[:200]}")

    return None


async def _create_baseline() -> None:
    """Create drift baseline from accumulated traces."""
    headers = {"X-API-Key": DEXORA_API_KEY}
    async with httpx.AsyncClient(timeout=15, base_url=DEXORA_ENDPOINT) as c:
        print(f"\n[Drift] Creating baseline for '{AGENT_NAME}'...")
        r = await c.post(
            "/api/v1/drift/baseline",
            json={"agent_name": AGENT_NAME, "min_samples": 10},
            headers=headers,
        )
        if r.status_code == 201:
            task = r.json()
            print(f"  → Task: {task.get('task_id', '?')}, status: {task.get('status', '?')}")

            await asyncio.sleep(2)

            r2 = await c.get(f"/api/v1/drift/{AGENT_NAME}", headers=headers)
            if r2.status_code == 200:
                drift = r2.json()
                has_baseline = drift.get("has_baseline", False)
                is_drifting = drift.get("is_drifting", False)
                print(f"  → Baseline: {'established' if has_baseline else 'computing...'}")
                print(f"  → Drifting: {is_drifting}")
            else:
                print(f"  → Drift status check: {r2.status_code}")
        else:
            print(f"  → Baseline creation: {r.status_code} {r.text[:200]}")


async def main() -> None:
    _header()

    if not _check_prereqs():
        sys.exit(1)

    if not await _check_health():
        sys.exit(1)

    client = dexora_init(
        endpoint=DEXORA_ENDPOINT,
        agent_name=AGENT_NAME,
        api_key=DEXORA_API_KEY,
        scrub_pii=True,
    )
    handler = DexoraCallbackHandler(client=client)

    print("\n[1/4] Loading documents and building vector store...")
    t0 = time.perf_counter()
    vectorstore = build_vectorstore()
    print(f"  → Vector store ready ({time.perf_counter() - t0:.1f}s)")

    print("\n[2/4] Running queries through RAG agent...")
    chain = build_chain(vectorstore)
    await _run_queries(chain, handler)

    await client.flush()
    await asyncio.sleep(1)

    print("\n[3/4] Triggering attribution analysis...")
    await _trigger_attribution()

    print("\n[4/4] Creating drift baseline...")
    await _create_baseline()

    await client.close()

    print("\n" + "=" * 60)
    print("  Demo complete!")
    print(f"  → Traces: {DEXORA_ENDPOINT}/api/v1/traces?agent_name={AGENT_NAME}")
    print(f"  → Drift:  {DEXORA_ENDPOINT}/api/v1/drift/{AGENT_NAME}")
    print("=" * 60)
    print()


if __name__ == "__main__":
    asyncio.run(main())
