# ADR-033: Attention Attribution Confidence Scoring

## Context
Attention extraction produces per-segment attribution scores. A confidence score tells consumers how reliable these scores are. Naive approaches (always high, or based only on token coverage) produce misleading confidence, e.g., single-segment spans score 100% by definition but reveal nothing about relative importance.

## Decision
Confidence is primarily driven by segment count (the dominant quality signal), with secondary factors from token coverage and score spread.

Formula: `confidence = seg_factor + coverage * 0.15 + spread * 0.1`

| Segments | seg_factor | Typical range |
|----------|------------|---------------|
| 1        | 0.15       | 0.20 to 0.30     |
| 2        | 0.55       | 0.55 to 0.80     |
| 3+       | 0.75       | 0.75 to 1.00     |

- **coverage**: `min(1.0, seq_len / total_tokens)`, penalizes truncation
- **spread**: `max(scores) - min(scores)`, rewards differentiation between segments

## Rationale
- Single segment = trivially 100% score = no comparison possible = low confidence
- 2 segments = minimal comparison, moderate confidence
- 3+ segments = model can differentiate attention across instruction / context / query = high confidence
- Coverage penalizes truncated inputs where attention may miss relevant tokens
- Spread rewards cases where model clearly distinguishes segment importance

## Rejected Alternatives
- **Flat confidence from coverage only**: Gave 90% to useless single-segment results
- **Entropy-based**: More principled but harder to interpret and explain to users
- **Threshold-based binary**: Too coarse, loses nuance

| Gain | Cost |
|------|------|
| Honest signal about result quality | Heuristic, not theoretically grounded |
| Consumers can filter low-confidence results | Segment count dominates, may underweight other factors |
| Simple to compute and explain | Needs recalibration if segment parsing changes |
