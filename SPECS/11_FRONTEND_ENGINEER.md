# 11 — Frontend Engineer

## Role
Frontend engineer building Dexora's minimal contemporary dashboard. Four views. Clean, premium, dark-first. No bloat.

## Goal
Build a minimal but polished trace viewer + attribution visualizer that connects to existing REST API. The dashboard makes Dexora demo-able. Without it, the project is an invisible backend.

## Target Output
- 4 views: Trace List, Trace Detail, Attribution Heatmap, Drift Status
- Connects to existing API endpoints (no new backend work)
- Dark theme, responsive, contemporary design
- Deployable as static site (Vercel/Netlify free tier)
- <2000 LOC total

## Constraints
- **User is designing the frontend** — this spec defines functionality + API contracts, not visual design
- **Static deploy**: Build output = HTML/CSS/JS. No SSR needed
- **API base URL configurable** via env var (local dev vs deployed)
- **No auth UI** — API key passed as header (configured once in settings/env)
- **No WebSocket for MVP** — polling or manual refresh. WebSocket upgrade path exists in backend
- **Performance**: First paint <1.5s, trace list loads <500ms on 100 traces

## Tech Stack (Suggested — User Decides)

| Concern | Option | Why |
|---------|--------|-----|
| Framework | React 18 + Vite | Fast build, you know it, standard |
| Styling | Tailwind CSS | Utility-first, dark mode built in |
| Charts | Recharts or lightweight SVG | Attribution heatmap needs custom viz |
| HTTP | fetch or axios | Minimal, API is simple REST |
| Routing | React Router v6 | 4 routes, nothing fancy |
| State | React state + context | No Redux needed for 4 views |

## View Specifications

### View 1: Trace List (`/`)
**API**: `GET /api/v1/traces?cursor=...&limit=20`

Table columns:
- Status (success/error badge)
- Agent name
- Trace ID (truncated, copyable)
- Duration (ms)
- Span count
- Model used
- Timestamp (relative: "2m ago")

Features:
- Cursor pagination (backend already supports)
- Click row → navigate to Trace Detail
- Filter by agent name (query param)
- Sort by timestamp (default: newest first)

### View 2: Trace Detail (`/traces/:id`)
**API**: `GET /api/v1/traces/{trace_id}` + `GET /api/v1/traces/{trace_id}/spans`

Shows:
- Trace metadata header (agent, status, duration, model, timestamp)
- Span waterfall/timeline:
  - Each span as horizontal bar (width = duration proportional to total)
  - Nested spans indented (parent-child via parent_span_id)
  - Span type as colored badge (llm_call, tool_use, retrieval, chain)
  - Click span → expand to show input/output data (JSON, collapsible)
- "View Attribution" button on LLM call spans → navigates to Attribution view

### View 3: Attribution Heatmap (`/spans/:id/attribution`)
**API**: `GET /api/v1/spans/{span_id}/attribution`

Shows:
- Input text with segments highlighted by attribution score
  - Color intensity = attribution weight (low: subtle, high: vivid)
  - Hover segment → tooltip with exact score and label
- Bar chart: segment labels on Y axis, attribution scores on X axis
- Memory Influence Score (if present): prominent metric showing RAG chunk vs user query ratio
- Confidence score + method (perturbation / attention)
- If no attribution computed: "Attribution not yet computed" with button to trigger (`POST /api/v1/spans/{span_id}/attribution`)

### View 4: Drift Status (`/drift`)
**API**: `GET /api/v1/drift/{agent_name}`

Shows:
- Agent selector dropdown (or list all known agents)
- Per agent:
  - Status badge: Normal (green) / Drifting (amber) / No baseline (gray)
  - KL divergence value
  - Threshold line
  - Last checked timestamp
- If drifting: show which attribution distribution shifted most
- "Create Baseline" button for agents without one (`POST /api/v1/drift/baseline`)

## API Contract Summary

All endpoints exist. Frontend consumes:

```
GET  /api/v1/traces?cursor=&limit=20&agent_name=
GET  /api/v1/traces/{trace_id}
GET  /api/v1/traces/{trace_id}/spans
GET  /api/v1/spans/{span_id}/attribution
POST /api/v1/spans/{span_id}/attribution    (trigger computation)
GET  /api/v1/drift/{agent_name}
POST /api/v1/drift/baseline                 (create baseline)
GET  /api/v1/health                         (status indicator)
```

Headers: `X-API-Key: <key>` on all requests.

## File Structure
```
frontend/
  src/
    App.tsx
    api/client.ts          — API base URL, fetch wrapper, auth header
    views/
      TraceList.tsx         — table + pagination
      TraceDetail.tsx       — waterfall + span details
      Attribution.tsx       — heatmap + bar chart
      DriftStatus.tsx       — agent drift overview
    components/
      SpanWaterfall.tsx     — timeline visualization
      Heatmap.tsx           — text with colored segments
      StatusBadge.tsx       — reusable status indicator
    styles/
      globals.css           — Tailwind base + dark theme tokens
  index.html
  vite.config.ts
  tailwind.config.ts
  package.json
```

## Validation Criteria
- [ ] All 4 views render with real API data
- [ ] Trace list paginates correctly
- [ ] Span waterfall shows correct nesting
- [ ] Attribution heatmap colors match scores
- [ ] Drift status shows correct state per agent
- [ ] Dark theme consistent across views
- [ ] Responsive on mobile (readable, not perfect)
- [ ] Builds to static files, deployable on Vercel/Netlify
- [ ] No CORS errors against deployed API (API already has CORS middleware)
