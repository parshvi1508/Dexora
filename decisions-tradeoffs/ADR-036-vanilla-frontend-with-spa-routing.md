# ADR-036: Vanilla JS Frontend with SPA Routing

## Context
Dashboard needed for trace visualization, attribution heatmaps, drift monitoring, and health checks. Framework choice matters for bundle size, deployment simplicity, and hiring signal.

## Decision
Vanilla JS with hash-based SPA routing, served as static files by FastAPI's StaticFiles mount.

## Rationale
- **Zero build step**: No webpack, vite, node_modules. Frontend is 8 files. Deploy by copying a folder.
- **Bundle size**: ~15KB total (HTML + CSS + JS). React alone is 45KB gzipped.
- **Same deployment**: FastAPI serves both API and frontend. No separate frontend host.
- **Demonstrates fundamentals**: Proves understanding of DOM APIs, routing, state management without framework abstractions.
- **CSS custom properties for theming**: One `theme.css` controls all colors, no SASS/PostCSS needed.

## Views
| View | Features |
|------|----------|
| Trace List | Sortable table, agent filter, cursor pagination, WebSocket live updates |
| Trace Detail | Metadata cards, nested span waterfall with timing bars |
| Attribution | Confidence badges, input heatmap, segment bar chart, counterfactual replay |
| Drift | KL divergence gauge, threshold markers, baseline creation |
| Health | Service status cards, endpoint metrics table (P50/P99/avg) |

| Gain | Cost |
|------|------|
| Zero build tooling, zero dependencies | Manual DOM manipulation, no virtual DOM |
| Tiny bundle, instant load | No component reuse framework |
| Single Docker image serves everything | Need discipline for code organization |
