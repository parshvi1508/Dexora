"""Fault injection script: kill services, observe API degradation and recovery.

Usage:
    python tests/fault/inject.py --scenario redis-down --duration 30
    python tests/fault/inject.py --scenario pg-down --duration 30
    python tests/fault/inject.py --scenario all

Requires: Docker running with Dexora stack (docker compose up)
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time

import httpx

API_BASE = "http://localhost:8000"
HEALTH_ENDPOINT = f"{API_BASE}/api/v1/health"

SCENARIOS = {
    "redis-down": {
        "description": "Stop Redis, verify API degrades (no cache/WS), then recover",
        "container": "redis",
        "expect_during": {"redis": "down"},
        "expect_after": {"redis": "up"},
    },
    "pg-down": {
        "description": "Stop PostgreSQL, verify 503 on data endpoints, then recover",
        "container": "postgres",
        "expect_during": {"status": "degraded", "database": "down"},
        "expect_after": {"status": "healthy", "database": "up"},
    },
}


def docker_stop(container_substr: str) -> str | None:
    result = subprocess.run(
        ["docker", "ps", "--filter", f"name={container_substr}", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
    )
    names = result.stdout.strip().split("\n")
    name = next((n for n in names if n), None)
    if not name:
        print(f"  No running container matching '{container_substr}'")
        return None
    subprocess.run(["docker", "stop", name], capture_output=True)
    print(f"  Stopped: {name}")
    return name


def docker_start(name: str) -> None:
    subprocess.run(["docker", "start", name], capture_output=True)
    print(f"  Started: {name}")


def check_health() -> dict | None:
    try:
        resp = httpx.get(HEALTH_ENDPOINT, timeout=5.0)
        return resp.json()
    except Exception:
        return None


def wait_for_health(expect: dict, timeout: float = 60.0) -> tuple[bool, float]:
    start = time.time()
    while time.time() - start < timeout:
        health = check_health()
        if health and all(health.get(k) == v for k, v in expect.items()):
            return True, time.time() - start
        time.sleep(1.0)
    return False, timeout


def monitor_during(duration: float) -> list[dict]:
    snapshots = []
    start = time.time()
    while time.time() - start < duration:
        health = check_health()
        snapshots.append(
            {
                "elapsed_s": round(time.time() - start, 1),
                "health": health,
            }
        )
        time.sleep(2.0)
    return snapshots


def run_scenario(name: str, config: dict, duration: float) -> dict:
    print(f"\n{'=' * 60}")
    print(f"SCENARIO: {name}")
    print(f"  {config['description']}")
    print(f"{'=' * 60}")

    baseline = check_health()
    if not baseline:
        print("  API not reachable. Start the stack first.")
        return {"scenario": name, "error": "api_unreachable"}

    print(f"  Baseline health: {baseline.get('status')}")

    container_name = docker_stop(config["container"])
    if not container_name:
        return {"scenario": name, "error": "container_not_found"}

    print(f"\n  Monitoring for {duration}s with {config['container']} down...")
    snapshots = monitor_during(duration)

    degraded_ok = False
    for snap in snapshots:
        h = snap["health"]
        if h and all(h.get(k) == v for k, v in config["expect_during"].items()):
            degraded_ok = True
            break

    print(f"  Degradation detected: {degraded_ok}")

    print(f"\n  Restarting {container_name}...")
    docker_start(container_name)

    recovered, recovery_time = wait_for_health(config["expect_after"])
    print(f"  Recovery: {'YES' if recovered else 'NO'} in {recovery_time:.1f}s")

    result = {
        "scenario": name,
        "degraded_correctly": degraded_ok,
        "recovered": recovered,
        "recovery_time_s": round(recovery_time, 1),
        "snapshots_count": len(snapshots),
        "pass": degraded_ok and recovered,
    }

    status = "PASS" if result["pass"] else "FAIL"
    print(f"\n  Result: [{status}]")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Dexora fault injection")
    parser.add_argument("--scenario", default="all", choices=list(SCENARIOS.keys()) + ["all"])
    parser.add_argument("--duration", type=float, default=30.0)
    args = parser.parse_args()

    if args.scenario == "all":
        scenarios = list(SCENARIOS.items())
    else:
        scenarios = [(args.scenario, SCENARIOS[args.scenario])]

    results = []
    for name, config in scenarios:
        r = run_scenario(name, config, args.duration)
        results.append(r)

    print(f"\n{'=' * 60}")
    print("SUMMARY")
    print(f"{'=' * 60}")
    for r in results:
        status = "PASS" if r.get("pass") else "FAIL"
        print(f"  [{status}] {r['scenario']} (recovery: {r.get('recovery_time_s', '?')}s)")

    sys.exit(0 if all(r.get("pass") for r in results) else 1)


if __name__ == "__main__":
    main()
