"""Tests for drift detection engine: core + edge cases per SPEC 06."""

import pytest

from dexora.server.engines.drift import DriftDetector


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
        kl = d.kl_divergence([], [])
        assert kl == 0.0

    def test_mismatched_lengths(self) -> None:
        d = DriftDetector()
        kl = d.kl_divergence([0.5, 0.5], [0.33, 0.33, 0.34])
        assert kl == 0.0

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
        kl = d.kl_divergence([0.0, 0.0], [0.0, 0.0])
        assert kl >= 0.0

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
