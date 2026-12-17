# ADR-027: Sampling Heuristic for Auto-Attribution

## Context
Computing XAI attribution for every trace is expensive. Need selective dispatch.

## Decision
Auto-attribute: (1) failed traces, (2) traces with >3 tool calls, (3) random 10% sample of remainder.

## Rationale
- Failed traces = highest debugging value
- >3 tool calls = complex agent behavior worth explaining
- 10% random = baseline coverage without overwhelming compute
- All traces still get drift detection (cheap KL divergence check)

| Gain | Cost |
|------|------|
| ~85% compute reduction vs all-traces | Miss some interesting traces |
| Prioritizes high-value traces | 10% sample may miss edge cases |
| Tunable: change SAMPLE_RATE constant | Fixed heuristic, not adaptive |
