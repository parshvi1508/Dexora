"""Stress test runner. Exercises scenarios from stress_config.py with locust headless mode.

Usage:
    python tests/load/run_stress.py [scenario_name]
    python tests/load/run_stress.py all

Requires: pip install locust
Requires: Dexora API running at http://localhost:8000
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from stress_config import SCENARIOS

LOCUST_FILE = str(Path(__file__).parent / "locustfile.py")
BASE_URL = "http://localhost:8000"
RESULTS_DIR = Path(__file__).parent / "results"


def run_scenario(name: str, config: dict) -> dict:
    RESULTS_DIR.mkdir(exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    csv_prefix = str(RESULTS_DIR / f"{name}_{timestamp}")

    user_class = "TraceIngestionUser"
    if name == "malformed_payload":
        user_class = "MalformedPayloadUser"
    elif name == "burst":
        user_class = "BurstQueryUser"

    cmd = [
        sys.executable,
        "-m",
        "locust",
        "-f",
        LOCUST_FILE,
        "--headless",
        f"--users={config['users']}",
        f"--spawn-rate={config['spawn_rate']}",
        f"--run-time={config['run_time']}",
        f"--host={BASE_URL}",
        f"--csv={csv_prefix}",
        "--only-summary",
        user_class,
    ]

    print(f"\n{'=' * 60}")
    print(f"SCENARIO: {name}")
    print(f"  {config['description']}")
    print(f"  Users: {config['users']}, Spawn: {config['spawn_rate']}, Time: {config['run_time']}")
    print(f"{'=' * 60}")

    start = time.time()
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    elapsed = time.time() - start

    output = {
        "scenario": name,
        "config": config,
        "elapsed_s": round(elapsed, 1),
        "returncode": result.returncode,
        "stdout_tail": result.stdout[-2000:] if result.stdout else "",
        "stderr_tail": result.stderr[-500:] if result.stderr else "",
    }

    # Parse CSV stats if available
    stats_file = Path(f"{csv_prefix}_stats.csv")
    if stats_file.exists():
        output["stats_file"] = str(stats_file)

    result_file = RESULTS_DIR / f"{name}_{timestamp}.json"
    result_file.write_text(json.dumps(output, indent=2))
    print(f"  Result saved: {result_file}")
    print(f"  Exit code: {result.returncode}")
    if result.returncode != 0:
        print(f"  STDERR: {result.stderr[-500:]}")

    return output


def main() -> None:
    target = sys.argv[1] if len(sys.argv) > 1 else "baseline"

    if target == "all":
        scenarios = list(SCENARIOS.items())
    elif target in SCENARIOS:
        scenarios = [(target, SCENARIOS[target])]
    else:
        print(f"Unknown scenario: {target}")
        print(f"Available: {', '.join(SCENARIOS.keys())}, all")
        sys.exit(1)

    results = []
    for name, config in scenarios:
        try:
            r = run_scenario(name, config)
            results.append(r)
        except subprocess.TimeoutExpired:
            print(f"  TIMEOUT: {name} exceeded 600s")
            results.append({"scenario": name, "error": "timeout"})
        except Exception as e:
            print(f"  ERROR: {name}: {e}")
            results.append({"scenario": name, "error": str(e)})

    print(f"\n{'=' * 60}")
    print("SUMMARY")
    print(f"{'=' * 60}")
    for r in results:
        status = "PASS" if r.get("returncode") == 0 else "FAIL"
        print(f"  [{status}] {r['scenario']} ({r.get('elapsed_s', '?')}s)")


if __name__ == "__main__":
    main()
