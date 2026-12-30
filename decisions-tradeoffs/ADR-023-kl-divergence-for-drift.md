# ADR-023: KL Divergence Over JS Divergence for Drift Detection

## Context
Need to detect when an agent's attribution patterns shift over time. Options: KL divergence, Jensen-Shannon divergence, Wasserstein distance.

## Decision
KL divergence with epsilon smoothing and max(0.0) clamping.

## Rationale
- **Sensitive to changes**: KL is asymmetric and detects even subtle distribution shifts
- **Standard in ML**: Well-understood, easy to explain in portfolio context
- **Cheap**: O(n) computation, handles 10K distributions in <1s
- **Epsilon smoothing**: Prevents log(0) with 1e-10 additive constant
- **Clamped**: max(0.0) prevents numerical artifacts from producing negative values

## Alert Conditions
- Single trace KL > 2.0: immediate anomaly alert
- Rolling 50-trace average KL > 0.5: gradual drift alert
- Baseline auto-refreshes every 500 traces (configurable)
- Insufficient data (<min_samples): refuses to compute, returns warning

## Why Not JS Divergence
JS is symmetric and bounded [0, ln2], which is nicer mathematically. But KL's sensitivity to even small shifts is more valuable for early drift detection. The asymmetry (order matters) is handled by convention: always compute KL(current || baseline).

| Gain | Cost |
|------|------|
| Sensitive to small shifts | Asymmetric (order matters) |
| O(n) computation | Unbounded (can be very large) |
| Standard, well-understood | Requires epsilon smoothing |
| Cheap on 10K distributions | Numerical edge cases need clamping |
