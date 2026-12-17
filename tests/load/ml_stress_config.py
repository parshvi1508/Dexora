"""Stress test configuration for ML inference engines per SPEC 06.

Tests: attribution on high-segment spans, drift on 10K traces,
router on 1000 prompts, concurrent perturbation limits.
"""

ML_SCENARIOS = {
    "attribution_20_segments": {
        "description": "Attribution on span with 20 segments → concurrent perturbation <30s",
        "engine": "perturbation",
        "segments": 20,
        "concurrent_limit": 5,
        "targets": {
            "total_time_s": 30,
            "all_scores_valid": True,
        },
    },
    "attribution_zero_segments": {
        "description": "Attribution on span with 0 segments → empty scores, no error",
        "engine": "perturbation",
        "segments": 0,
        "targets": {
            "empty_scores": True,
            "no_error": True,
            "confidence": 0.0,
        },
    },
    "drift_10k_traces": {
        "description": "Drift detection KL computation on 10K trace distributions → <1s",
        "distribution_count": 10000,
        "distribution_dims": 5,
        "targets": {
            "total_time_s": 1.0,
            "all_kl_valid": True,
        },
    },
    "router_1000_prompts": {
        "description": "Router classifies 1000 prompts → <1s total (rule-based)",
        "prompt_count": 1000,
        "targets": {
            "total_time_s": 1.0,
            "all_scores_valid": True,
        },
    },
    "attribution_concurrent_burst": {
        "description": "50 concurrent attribution requests, semaphore bounds to 5",
        "concurrent_requests": 50,
        "semaphore_limit": 5,
        "targets": {
            "no_error": True,
            "max_concurrent_actual": 5,
        },
    },
    "long_prompt_10k_tokens": {
        "description": "Attribution on 10K+ token prompt, segment into chunks",
        "token_count": 10000,
        "chunk_size": 500,
        "targets": {
            "segments_created": True,
            "no_error": True,
        },
    },
    "synthetic_full_suite": {
        "description": "Full synthetic suite: 5 agents × 100 runs → <10 minutes",
        "agents": 5,
        "runs_per_agent": 100,
        "targets": {
            "total_time_m": 10,
            "agent_1_4_accuracy": 0.70,
            "agent_5_max_attr": 0.30,
        },
    },
}
