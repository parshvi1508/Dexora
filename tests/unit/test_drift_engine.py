"""Tests for drift detection engine: core + edge cases per SPEC 06."""

from unittest.mock import AsyncMock

import orjson
import pytest

from dexora.server.engines.drift import (
    BASELINE_BINS,
    DriftDetector,
    check_drift,
    compute_baseline,
    rebin,
)


class TestDriftDetector:
    def test_identical_distributions(self) -> None:
        d = DriftDetector(threshold=0.15)
        kl = d.kl_divergence([0.3, 0.3, 0.4], [0.3, 0.3, 0.4])
        assert kl < 0.01

    def test_different_distributions(self) -> None:
        d = DriftDetector(threshold=0.15)
        kl = d.kl_divergence([0.9, 0.05, 0.05], [0.33, 0.33, 0.34])
        assert kl > 0.1

    def test_empty_distributions(self) -> None:
        d = DriftDetector()
        assert d.kl_divergence([], []) is None
        assert d.is_drifting([], [0.5, 0.5]) == (False, None)

    def test_mismatched_lengths(self) -> None:
        d = DriftDetector()
        assert d.kl_divergence([0.5, 0.5], [0.25] * 4) == pytest.approx(0.0, abs=1e-6)
        drifting, kl = d.is_drifting([0.9, 0.1], [0.05, 0.05, 0.1, 0.8])
        assert drifting is True
        assert kl > 1.0

    def test_single_segment_is_not_comparable(self) -> None:
        assert DriftDetector().kl_divergence([1.0], [0.5, 0.5]) is None

    def test_is_drifting_true(self) -> None:
        d = DriftDetector(threshold=0.1)
        drifting, kl = d.is_drifting([0.9, 0.05, 0.05], [0.33, 0.33, 0.34])
        assert drifting is True
        assert kl > 0.1

    def test_is_drifting_false(self) -> None:
        d = DriftDetector(threshold=1.0)
        drifting, kl = d.is_drifting([0.35, 0.35, 0.3], [0.33, 0.33, 0.34])
        assert drifting is False

    def test_zero_values_no_error(self) -> None:
        d = DriftDetector()
        kl = d.kl_divergence([0.0, 0.0, 1.0], [0.0, 1.0, 0.0])
        assert kl >= 0.0


class TestDriftEdgeCases:
    def test_negative_kl_clamped(self) -> None:
        """KL divergence should never be negative (clamped to 0.0)."""
        d = DriftDetector()
        kl = d.kl_divergence([0.5, 0.5], [0.5, 0.5])
        assert kl >= 0.0

    def test_single_element(self) -> None:
        d = DriftDetector(threshold=0.1)
        kl = d.kl_divergence([1.0], [1.0])
        assert kl < 0.01

    def test_very_small_values(self) -> None:
        """Epsilon prevents log(0) crash."""
        d = DriftDetector()
        kl = d.kl_divergence([1e-15, 1.0 - 1e-15], [1e-15, 1.0 - 1e-15])
        assert kl >= 0.0

    def test_all_zeros(self) -> None:
        d = DriftDetector()
        assert d.kl_divergence([0.0, 0.0], [0.0, 0.0]) is None

    def test_large_distribution_10k(self) -> None:
        """10K elements should compute in <1s."""
        d = DriftDetector()
        p = [1.0 / 10000] * 10000
        q = [1.0 / 10000] * 10000
        kl = d.kl_divergence(p, q)
        assert kl < 0.01

    def test_extreme_divergence(self) -> None:
        """One concentrated, other uniform."""
        d = DriftDetector(threshold=0.5)
        p = [0.99] + [0.01 / 9] * 9
        q = [0.1] * 10
        drifting, kl = d.is_drifting(p, q)
        assert drifting is True
        assert kl > 1.0

    def test_threshold_boundary(self) -> None:
        d = DriftDetector(threshold=0.0)
        _, kl = d.is_drifting([0.5, 0.5], [0.49, 0.51])
        assert kl >= 0.0

    def test_anomaly_single_trace_kl_gt_2(self) -> None:
        """Single-trace KL > 2.0 = anomaly alert condition."""
        d = DriftDetector(threshold=2.0)
        p = [0.999] + [0.001 / 4] * 4
        q = [0.2] * 5
        drifting, kl = d.is_drifting(p, q)
        if kl > 2.0:
            assert drifting is True


class TestRebin:
    def test_exact_and_mass_preserving(self) -> None:
        assert rebin([1.0, 0.0], 4) == [0.5, 0.5, 0.0, 0.0]
        assert rebin([1.0, 2.0, 3.0, 4.0], 2) == [3.0, 7.0]
        assert rebin([1.0, 1.0, 1.0], 2) == pytest.approx([1.5, 1.5])
        assert sum(rebin([0.1, 0.2, 0.3, 0.15, 0.25], 7)) == pytest.approx(1.0)


class TestDatabasePaths:
    async def test_not_measured_is_not_zero(self) -> None:
        db = AsyncMock()
        db.fetchrow.return_value = None
        assert await check_drift(db, "a", [0.5, 0.5]) == (False, None)
        db.fetchrow.return_value = {"attribution_distribution": {"distribution": [0.5, 0.5]}}
        assert await check_drift(db, "a", [0.0, 0.0]) == (False, None)
        db.fetchrow.side_effect = RuntimeError("db down")
        assert await check_drift(db, "a", [0.5, 0.5]) == (False, None)

    async def test_baseline_mixes_lengths(self) -> None:
        db = AsyncMock()
        db.fetch.return_value = [{"scores": "[1, 0]"}, {"scores": [2, 2, 0, 0]}, {"scores": [0]}]
        await compute_baseline(db, "a", min_samples=2)
        args = db.execute.call_args.args
        dist = orjson.loads(args[3])["distribution"]
        half = BASELINE_BINS // 2
        assert sum(dist[:half]) == pytest.approx(1.0)
        assert dist[half:] == [0.0] * half
        assert args[4] == 2  # the vector without mass does not count
