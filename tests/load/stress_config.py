"""Stress test configuration for different scenarios."""

SCENARIOS = {
    "baseline": {
        "users": 50,
        "spawn_rate": 10,
        "run_time": "5m",
        "description": "50 concurrent agents, 10 traces/sec sustained",
        "targets": {
            "p99_latency_ms": 100,
            "error_rate_pct": 0,
        },
    },
    "burst": {
        "users": 200,
        "spawn_rate": 50,
        "run_time": "30s",
        "description": "200 concurrent agents for 30s spike",
        "targets": {
            "data_loss": 0,
            "recovery_time_s": 60,
        },
    },
    "sustained": {
        "users": 50,
        "spawn_rate": 10,
        "run_time": "60m",
        "description": "50 agents for 1 hour, check for leaks",
        "targets": {
            "memory_growth_pct": 10,
            "latency_degradation_pct": 5,
        },
    },
    "pool_exhaustion": {
        "users": 100,
        "spawn_rate": 100,
        "run_time": "1m",
        "description": "100 instant connections, test pool backoff",
        "targets": {
            "graceful_503": True,
            "no_crash": True,
        },
    },
    "malformed_payload": {
        "users": 20,
        "spawn_rate": 20,
        "run_time": "1m",
        "description": "Flood with invalid payloads",
        "targets": {
            "all_422": True,
            "no_crash": True,
        },
    },
}
