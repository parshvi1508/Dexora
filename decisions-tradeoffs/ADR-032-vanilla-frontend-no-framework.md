# ADR-032: Vanilla HTML/JS Frontend for MVP Dashboard

## Context
SPEC 11 suggested React + Vite + Tailwind. But the user wants a minimal functioning frontend to connect to the backend, with plans to redesign later. Framework setup adds build tooling overhead before first pixel.

## Decision
Vanilla HTML + CSS + JavaScript for MVP dashboard. No build step. Single `index.html` served by FastAPI's `StaticFiles` mount. Upgrade to React when redesign happens.

## Rationale
- **Zero build step**: Open `index.html` in browser or serve via FastAPI. Works immediately
- **User redesigning later**: Framework investment wasted if UI gets rewritten. Vanilla = disposable scaffold
- **Asset integration**: Theme images and video (`assets/`) load directly via relative paths
- **FastAPI serves it**: `app.mount("/", StaticFiles(...))` — no separate frontend server needed
- **Migration path**: When React redesign happens, API client code and component structure transfer directly

## Tradeoffs

| Decision | Chosen | Alternative | Why |
|----------|--------|-------------|-----|
| Framework | Vanilla JS | React + Vite | MVP disposable; user redesigning; zero config |
| Serving | FastAPI StaticFiles | Vite dev server | One process, no CORS issues, deploy as one unit |
| Styling | CSS custom properties | Tailwind | No build, theme tokens in CSS vars, easy to swap |
| Bundling | None (ES modules) | Webpack/Vite | Modern browsers support ES modules natively |

## Related
- SPEC 11: Frontend Engineer
- SPEC 14: Attribution Visualization
