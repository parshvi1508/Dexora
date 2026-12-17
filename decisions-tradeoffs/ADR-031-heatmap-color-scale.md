# ADR-031: Sequential Single-Hue Color Scale for Attribution Heatmap

## Context
Attribution heatmap colors segments by influence score (0.0–1.0). Color scale must be readable, accessible (colorblind-safe), and work on dark backgrounds.

## Decision
Sequential single-hue scale (cool→warm opacity ramp) instead of diverging red-green. Scores also shown as text overlay for screen readers.

## Rationale
- **Red-green diverging**: ~8% of males have red-green color deficiency. Attribution is not "good vs bad" — it's "low vs high influence"
- **Sequential single-hue**: One color family, varying lightness/opacity. Works for ordered magnitude data
- **Implementation**: Background opacity mapped to score (0.1→0.9). Single accent color from theme. Dark theme: lighter = higher score. Light theme: darker = higher score
- **Text fallback**: Each segment shows score on hover tooltip + bar chart provides non-color-dependent ranking

## Tradeoffs

| Decision | Chosen | Alternative | Why |
|----------|--------|-------------|-----|
| Scale type | Sequential single-hue | Diverging (red-green) | Accessibility; attribution is magnitude not polarity |
| Color encoding | Opacity ramp | Distinct hue steps | Smoother visual, fewer discrete buckets to design |
| Fallback | Text + bar chart | Pattern fills | Simpler implementation, bar chart already needed |

## Related
- SPEC 14: Attribution Visualization
- ADR-020: Perturbation over attention default
