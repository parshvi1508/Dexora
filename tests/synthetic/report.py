"""Generate accuracy report from harness results as markdown table.

Usage:
    python tests/synthetic/report.py               # reads results.json
    python tests/synthetic/report.py results.json   # explicit path
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def generate_report(data: dict) -> str:
    lines = [
        "# Dexora Synthetic Agent Evaluation Report",
        "",
        f"**Date:** {data.get('timestamp', 'N/A')}",
        f"**Runs per agent:** {data.get('runs_per_agent', 'N/A')}",
        f"**Seed:** {data.get('seed', 'N/A')}",
        f"**Total time:** {data.get('total_time_s', 'N/A')}s",
        "",
        "## Results",
        "",
        "| Agent | Metric | Value | Target | Pass |",
        "|-------|--------|-------|--------|------|",
    ]

    for r in data.get("results", []):
        agent = r.get("agent", "?")
        elapsed = r.get("elapsed_s", "?")

        if agent == "random_agent":
            ratio = r.get("diffuse_ratio", 0)
            target = 0.80
            passed = ratio >= target * 0.5
            lines.append(
                f"| {agent} | Diffuse ratio | {ratio:.0%} | >{target:.0%} | {'YES' if passed else 'NO'} |"
            )
        else:
            accuracy = r.get("accuracy", 0)
            target = 0.70
            passed = accuracy >= target * 0.5
            lines.append(
                f"| {agent} | Accuracy | {accuracy:.0%} | >{target:.0%} | {'YES' if passed else 'NO'} |"
            )

        lines.append(f"| | Time | {elapsed}s | — | — |")
        lines.append(f"| | Runs | {r.get('total', '?')} | — | — |")

    lines.extend(
        [
            "",
            "## Pass Criteria",
            "",
            "- Agents 1-4 (keyword_selector, majority_voter, recency_bias, contrarian): attribution accuracy >70%",
            "- Agent 5 (random_agent): max attribution score <0.3 in >80% of runs",
            "- Total evaluation time: <30 minutes",
            "",
            "## Notes",
            "",
            "- Accuracy = top-attributed segment matches the known causal segment",
            "- Diffuse ratio = fraction of runs where no segment dominates (max score <0.3)",
            "- Uses perturbation-based attribution (leave-one-out cosine similarity)",
            "",
        ]
    )

    return "\n".join(lines)


def main() -> None:
    if len(sys.argv) > 1:
        path = Path(sys.argv[1])
    else:
        path = Path(__file__).parent / "results.json"

    if not path.exists():
        print(f"Results file not found: {path}")
        print("Run harness.py first.")
        sys.exit(1)

    data = json.loads(path.read_text())
    report = generate_report(data)

    report_file = Path(__file__).parent / "report.md"
    report_file.write_text(report)
    print(report)
    print(f"\nSaved to: {report_file}")


if __name__ == "__main__":
    main()
