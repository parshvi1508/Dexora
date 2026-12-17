# 14 — Attribution Visualization

## Role
Senior frontend engineer building production-grade attribution visualization components for Dexora's observability dashboard. Focus: making XAI attribution data understandable at a glance.

## Goal
Build user-facing visualization of attribution results — the core differentiator of Dexora. Users see which input segments drove their AI agent's output, how confident the attribution is, and whether RAG retrieval vs user query matters more.

## Why This Matters
Without visualization, Dexora's XAI engine outputs JSON that nobody reads. The heatmap and score displays turn raw attribution data into actionable insight. This is the feature that separates Dexora from "another trace logger."

## Target Output
- Attribution heatmap component (text segments colored by influence score)
- Score bar chart (ranked segment contributions)
- Memory Influence Score display (RAG chunk vs user query ratio)
- Counterfactual replay trigger + result display
- Confidence indicator with method badge

## Constraints
- Must work with existing `GET /api/v1/spans/{span_id}/attribution` response shape
- Must handle "no attribution yet" state with compute trigger button
- Color scale must be accessible (not just red-green)
- Responsive: readable on mobile, full detail on desktop
- Performance: render <200ms for 50-segment attribution

## Data Contract

### Attribution Response Shape
```json
{
  "attribution": {
    "id": "uuid",
    "span_id": "uuid",
    "method": "perturbation",
    "input_segments": ["User asked about", "deployment guide", "section 3.2"],
    "scores": [0.12, 0.73, 0.15],
    "computed_at": "ISO-8601",
    "confidence": 0.87
  },
  "cached": false
}
```

### Counterfactual Response Shape
```json
{
  "original_output": "...",
  "counterfactual_output": "...",
  "removed_segment": "deployment guide",
  "similarity_score": 0.34,
  "impact": "high"
}
```

## Component Specifications

### Component 1: AttributionHeatmap
Displays input text with segments colored by attribution score.

**Props:**
```typescript
interface HeatmapProps {
  segments: string[];
  scores: number[];     // 0.0 to 1.0
  method: string;
  confidence: number;
  onSegmentClick?: (index: number) => void;
}
```

**Behavior:**
- Each segment rendered as inline `<span>` with background opacity mapped to score
- Color scale: low (subtle cool tone) → high (vivid warm tone)
- Hover: tooltip showing exact score, label, rank
- Click: trigger counterfactual for that segment
- Accessible: scores also shown as text overlay, not just color

### Component 2: ScoreBarChart
Horizontal bar chart ranking segments by contribution.

**Props:**
```typescript
interface ScoreBarChartProps {
  segments: string[];
  scores: number[];
  highlightIndex?: number;
}
```

**Behavior:**
- Segments on Y-axis (truncated to 40 chars), scores on X-axis
- Sorted by score descending
- Active segment highlighted when heatmap segment hovered
- Bar width proportional to score (max = 100%)

### Component 3: MemoryInfluenceScore
Prominent metric showing RAG context vs user query influence.

**Props:**
```typescript
interface MemoryInfluenceProps {
  ragScore: number;      // 0.0 to 1.0
  queryScore: number;    // 0.0 to 1.0
  threshold?: number;    // alert if rag > threshold
}
```

**Behavior:**
- Split gauge or ratio bar: RAG influence vs Query influence
- If RAG > threshold: amber warning ("agent relying heavily on retrieved context")
- Tooltip explains what the score means

### Component 4: ConfidenceBadge
Shows attribution confidence and method used.

**Props:**
```typescript
interface ConfidenceBadgeProps {
  confidence: number;
  method: "perturbation" | "attention";
}
```

**Behavior:**
- Badge color: green (>0.8), amber (0.5–0.8), red (<0.5)
- Method shown as secondary label
- Tooltip: "Computed via [method]. Confidence [X]% based on [N] segment comparisons"

## State Handling

| State | Display |
|-------|---------|
| Loading | Skeleton shimmer over heatmap area + "Computing attribution..." |
| No attribution | "Attribution not yet computed" + "Compute Now" button |
| Computing | Progress indicator + "Analyzing [N] segments..." |
| Ready | Full heatmap + bar chart + scores |
| Error | Error message + retry button |
| Empty segments | "No input segments found for this span" |

## ADR Reference
- ADR-031: Heatmap color scale uses sequential single-hue (accessibility)
- ADR-020: Perturbation over attention as default method (existing)
- ADR-004: XAI computation strategy (existing)

## Validation Criteria
- [ ] Heatmap renders with correct color intensity per score
- [ ] Hover shows exact attribution score per segment
- [ ] Bar chart sorted descending by score
- [ ] "Compute Now" triggers POST and shows loading state
- [ ] WebSocket `attribution:ready` event updates view without refresh
- [ ] Counterfactual click shows before/after comparison
- [ ] Accessible: works with screen reader, not color-dependent
- [ ] Renders <200ms for 50-segment attribution
- [ ] Empty state and error state handled gracefully
