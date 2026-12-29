"""Synthetic agent evaluation harness: run agents, collect attributions, score accuracy.

Usage:
    python tests/synthetic/harness.py --agents all --runs 100
    python tests/synthetic/harness.py --agents keyword_selector,random_agent --runs 20

Outputs: tests/synthetic/results.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent.parent))

from dexora.server.engines.xai import PerturbationEngine
from tests.synthetic.agents.contrarian import Chunk as CChunk
from tests.synthetic.agents.contrarian import ContrarianAgent
from tests.synthetic.agents.document_selector import Document, DocumentSelectorAgent
from tests.synthetic.agents.majority_voter import Chunk as VChunk
from tests.synthetic.agents.majority_voter import MajorityVoterAgent
from tests.synthetic.agents.random_agent import Option, RandomAgent
from tests.synthetic.agents.recency_bias import DatedDocument, RecencyBiasAgent

DATASETS_DIR = Path(__file__).parent / "datasets"


def load_documents() -> list[dict]:
    return json.loads((DATASETS_DIR / "documents.json").read_text())


async def eval_keyword_selector(engine: PerturbationEngine, runs: int, rng: random.Random) -> dict:
    agent = DocumentSelectorAgent(keyword="CRITICAL")
    docs_raw = load_documents()
    correct = 0
    total = 0

    for _ in range(runs):
        sample = rng.sample(docs_raw, min(3, len(docs_raw)))
        docs = [Document(text=d["text"], source=d["source"]) for d in sample]
        selected = agent.select(docs)
        if not selected:
            continue

        total += 1
        segments = [{"text": d.text, "label": d.source} for d in docs]
        result = await engine.compute_segmented(segments, selected.text)

        if result.scores:
            top_idx = result.scores.index(max(result.scores))
            expected_idx = docs.index(selected)
            if top_idx == expected_idx:
                correct += 1

    return {
        "agent": "keyword_selector",
        "correct": correct,
        "total": total,
        "accuracy": correct / max(total, 1),
    }


async def eval_majority_voter(engine: PerturbationEngine, runs: int, rng: random.Random) -> dict:
    agent = MajorityVoterAgent()
    answers = ["Alpha", "Beta", "Gamma", "Delta"]
    correct = 0
    total = 0

    for _ in range(runs):
        majority = rng.choice(answers)
        chunks = [
            VChunk(text=f"evidence supporting {majority} from source A", answer=majority),
            VChunk(text=f"evidence supporting {majority} from source B", answer=majority),
            VChunk(
                text=f"evidence supporting {rng.choice([a for a in answers if a != majority])}",
                answer=rng.choice([a for a in answers if a != majority]),
            ),
        ]
        answer = agent.vote(chunks)
        if not answer:
            continue

        total += 1
        causal = agent.get_causal_inputs(chunks)
        segments = [{"text": c.text, "label": f"chunk_{i}"} for i, c in enumerate(chunks)]
        result = await engine.compute_segmented(segments, answer)

        if result.scores and len(result.scores) == 3:
            causal_total = sum(result.scores[i] for i in causal if i < len(result.scores))
            if causal_total > 0.5:
                correct += 1

    return {
        "agent": "majority_voter",
        "correct": correct,
        "total": total,
        "accuracy": correct / max(total, 1),
    }


async def eval_recency_bias(engine: PerturbationEngine, runs: int, rng: random.Random) -> dict:
    agent = RecencyBiasAgent()
    correct = 0
    total = 0

    for _ in range(runs):
        base = datetime(2024, 1, 1)
        docs = [
            DatedDocument(
                text=f"report from {(base + timedelta(days=rng.randint(0, 365))).strftime('%Y-%m-%d')} about topic {rng.randint(1, 50)}",
                date=base + timedelta(days=rng.randint(0, 365)),
                source=f"src_{i}",
            )
            for i in range(3)
        ]
        selected = agent.select(docs)
        if not selected:
            continue

        total += 1
        segments = [{"text": d.text, "label": d.source} for d in docs]
        result = await engine.compute_segmented(segments, selected.text)

        if result.scores:
            top_idx = result.scores.index(max(result.scores))
            expected_idx = docs.index(selected)
            if top_idx == expected_idx:
                correct += 1

    return {
        "agent": "recency_bias",
        "correct": correct,
        "total": total,
        "accuracy": correct / max(total, 1),
    }


async def eval_contrarian(engine: PerturbationEngine, runs: int, rng: random.Random) -> dict:
    agent = ContrarianAgent()
    correct = 0
    total = 0

    for _ in range(runs):
        majority_ans = f"ans_{rng.randint(1, 100)}"
        minority_ans = f"ans_{rng.randint(101, 200)}"
        minority_idx = rng.randint(0, 2)

        chunks = []
        for i in range(3):
            if i == minority_idx:
                chunks.append(
                    CChunk(text=f"dissenting: {minority_ans} evidence", answer=minority_ans)
                )
            else:
                chunks.append(
                    CChunk(text=f"mainstream: {majority_ans} evidence", answer=majority_ans)
                )

        decision = agent.decide(chunks)
        if not decision:
            continue

        total += 1
        causal = agent.get_causal_inputs(chunks)
        segments = [{"text": c.text, "label": f"chunk_{i}"} for i, c in enumerate(chunks)]
        result = await engine.compute_segmented(segments, decision)

        if result.scores and causal:
            top_idx = result.scores.index(max(result.scores))
            if top_idx in causal:
                correct += 1

    return {
        "agent": "contrarian",
        "correct": correct,
        "total": total,
        "accuracy": correct / max(total, 1),
    }


async def eval_random_agent(engine: PerturbationEngine, runs: int, rng: random.Random) -> dict:
    diffuse = 0
    total = 0

    for seed in range(runs):
        agent = RandomAgent(seed=seed)
        options = [Option(text=f"option_{i} content data", value=f"val_{i}") for i in range(5)]
        selected = agent.select(options)
        if not selected:
            continue

        total += 1
        segments = [{"text": o.text, "label": f"opt_{i}"} for i, o in enumerate(options)]
        result = await engine.compute_segmented(segments, selected.value)

        if result.scores and max(result.scores) < 0.3:
            diffuse += 1

    return {
        "agent": "random_agent",
        "diffuse_count": diffuse,
        "total": total,
        "diffuse_ratio": diffuse / max(total, 1),
    }


AGENT_MAP = {
    "keyword_selector": eval_keyword_selector,
    "majority_voter": eval_majority_voter,
    "recency_bias": eval_recency_bias,
    "contrarian": eval_contrarian,
    "random_agent": eval_random_agent,
}


async def run_harness(agents: list[str], runs: int, seed: int) -> list[dict]:
    engine = PerturbationEngine()
    rng = random.Random(seed)
    results = []

    for name in agents:
        fn = AGENT_MAP[name]
        print(f"  Running {name} ({runs} iterations)...")
        start = time.time()
        result = await fn(engine, runs, rng)
        result["elapsed_s"] = round(time.time() - start, 1)
        results.append(result)
        print(f"    Done: {result}")

    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Synthetic agent evaluation harness")
    parser.add_argument("--agents", default="all")
    parser.add_argument("--runs", type=int, default=100)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    if args.agents == "all":
        agents = list(AGENT_MAP.keys())
    else:
        agents = [a.strip() for a in args.agents.split(",")]

    print("Dexora Synthetic Evaluation Harness")
    print(f"  Agents: {agents}")
    print(f"  Runs per agent: {args.runs}")
    print(f"  Seed: {args.seed}")
    print()

    start = time.time()
    results = asyncio.run(run_harness(agents, args.runs, args.seed))
    total_time = time.time() - start

    output = {
        "timestamp": datetime.now().isoformat(),
        "runs_per_agent": args.runs,
        "seed": args.seed,
        "total_time_s": round(total_time, 1),
        "results": results,
    }

    output_file = Path(__file__).parent / "results.json"
    output_file.write_text(json.dumps(output, indent=2))
    print(f"\nResults saved: {output_file}")
    print(f"Total time: {total_time:.1f}s")

    from tests.synthetic.report import generate_report

    report = generate_report(output)
    report_file = Path(__file__).parent / "report.md"
    report_file.write_text(report)
    print(f"Report saved: {report_file}")


if __name__ == "__main__":
    main()
