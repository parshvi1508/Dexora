"""Drift: real changes are found, small samples are not called drift (SPEC 25)."""

from __future__ import annotations

import random

import pytest

from dexora.server.engines.drift import MIN_WINDOW, WINDOW, g_test, kl_divergence


class TestKl:
    def test_same_is_near_zero(self) -> None:
        assert kl_divergence({"a": 5, "b": 5}, {"a": 1, "b": 1}, 100) == pytest.approx(0, abs=1e-3)

    def test_empty_is_not_measured(self) -> None:
        assert kl_divergence({}, {"a": 1.0}) is None
        assert kl_divergence({"a": 1.0}, {"a": 0.0}) is None

    def test_a_new_tool_is_finite(self) -> None:
        assert 0 < kl_divergence({"new": 1.0}, {"old": 1.0}, 20) < 10


def drifts(current: dict, n: int, baseline: dict, m: int, threshold: float = 0.15) -> bool:
    return kl_divergence(current, baseline, m) > threshold and g_test(current, n, baseline, m)


def sample(rng: random.Random, weights: dict[str, float], n: int) -> dict[str, float]:
    found: dict[str, float] = {}
    for name in rng.choices([*weights], [*weights.values()], k=n):
        found[name] = found.get(name, 0) + 1
    return found


class TestDecision:
    @pytest.mark.parametrize(
        "weights",
        [
            {"a": 0.5, "b": 0.5},
            {"a": 0.85, "b": 0.1, "c": 0.05},
            {f"t{i}": 1 / 8 for i in range(8)},
        ],
    )
    @pytest.mark.parametrize("n", [MIN_WINDOW, WINDOW])
    def test_stable_agents_raise_no_alarm(self, weights, n) -> None:
        """SPEC 00 asks for no false alarm in 100 stable runs. This allows 1 in 200 looks."""
        rng = random.Random(1)
        looks = 2000
        alarms = sum(
            drifts(sample(rng, weights, n), n, sample(rng, weights, 20), 20) for _ in range(looks)
        )
        assert alarms / looks <= 0.005

    def test_changed_agent_is_found(self) -> None:
        rng = random.Random(2)
        before, after = {"search": 0.9, "email": 0.1}, {"search": 0.2, "email": 0.8}
        found = sum(
            drifts(sample(rng, after, WINDOW), WINDOW, sample(rng, before, 20), 20)
            for _ in range(500)
        )
        assert found / 500 > 0.8

    def test_one_new_tool_call_is_not_drift(self) -> None:
        assert not drifts({"a": 19, "new": 1}, 20, {"a": 20}, 20)
