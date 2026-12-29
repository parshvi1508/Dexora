import * as api from './api.js';
import { mountCheckSummary } from './checks.js';
import { confirmDialog, toast } from './components.js';
import { byId, durationMs, errorState, formatMs, h, isUuid, loadingState, num, pick, shortId, str, timeEl } from './dom.js';
import { pagedList } from './pagedlist.js';
import { navigate, stillHere } from './router.js';

const TRACE_STATUS = { completed: 'badge-success', failed: 'badge-error', running: 'badge-info' };
const SPAN_TYPES = { llm_call: 'llm', tool_call: 'tool', retrieval: 'retrieval', chain: 'chain' };
const MAX_INDENT = 8;

const statusBadge = (status) =>
  h('span', { class: `badge ${pick(TRACE_STATUS, status, 'badge-muted')}` }, status || 'unknown');

// ── List ──
let agentName = '';

const list = pagedList({
  container: byId('trace-tbody'),
  moreBtn: byId('btn-more-traces'),
  renderItem: traceRow,
  fetchPage: async (page) => {
    const data = await api.listTraces({ ...page, agentName });
    return { ...data, items: data.traces };
  },
  onState: (state, detail) => {
    const box = byId('trace-state');
    byId('trace-table').classList.toggle('hidden', state !== 'ready' || !detail.count);
    if (state === 'loading') box.replaceChildren(loadingState('Loading traces...'));
    else if (state === 'error') box.replaceChildren(errorState(`Could not load traces: ${detail.message}`, () => loadTraces()));
    else {
      byId('trace-total').textContent = `${num(detail.total).toLocaleString()} total`;
      box.replaceChildren(...(detail.count ? [] : [emptyTraces()]));
    }
  },
});

export function loadTraces(opts) {
  return list.load(opts);
}

export function refreshTraces() {
  list.refreshSoon();
}

export function setTraceAgent(name) {
  agentName = name;
  list.load();
}

export function resetTraces() {
  list.reset();
  agentName = '';
  for (const id of ['trace-state', 'trace-total', 'trace-detail']) byId(id).replaceChildren();
}

function emptyTraces() {
  return h('div', { class: 'empty-state' },
    h('p', {}, agentName ? 'No traces from this agent.' : 'No traces yet.'),
    !agentName && h('p', { class: 'empty-hint' }, h('a', { href: '#/' }, 'See how to send your first trace')));
}

function traceRow(t) {
  const href = isUuid(t.id) ? `#/traces/${t.id}` : '#/traces';
  return h('tr', { onClick: (e) => { if (!e.target.closest('a')) navigate(href); } },
    h('td', {}, statusBadge(t.status)),
    h('td', {}, t.agent_name || '—'),
    h('td', { class: 'mono' }, h('a', { href, title: str(t.id) }, shortId(t.id))),
    h('td', { class: 'mono' }, formatMs(durationMs(t.started_at, t.ended_at))),
    h('td', { class: 'mono col-optional' }, t.total_tokens ?? '—'),
    h('td', { class: 'col-optional' }, t.model_used || '—'),
    h('td', {}, timeEl(t.started_at)));
}

// ── Detail ──
export async function loadTraceDetail(traceId) {
  const active = stillHere();
  const box = byId('trace-detail');
  byId('detail-title').textContent = `Trace ${shortId(traceId)}`;
  if (!isUuid(traceId)) {
    box.replaceChildren(errorState('This is not a valid trace id.'));
    return;
  }
  box.replaceChildren(loadingState('Loading trace...'));

  let t;
  try {
    t = await api.getTrace(traceId);
  } catch (err) {
    if (!active()) return;
    box.replaceChildren(err.status === 404
      ? errorState('This trace does not exist. It may have been deleted.')
      : errorState(`Could not load the trace: ${err.message}`, () => loadTraceDetail(traceId)));
    return;
  }
  if (!active()) return;

  const spans = (Array.isArray(t.spans) ? t.spans : []).filter((s) => s && typeof s === 'object');
  const cost = num(t.total_cost_usd);
  const check = h('div', {});
  box.replaceChildren(
    h('div', { class: 'detail-meta' },
      metaCard('Agent', t.agent_name),
      metaCard('Status', statusBadge(t.status)),
      metaCard('Duration', formatMs(durationMs(t.started_at, t.ended_at)), 'mono'),
      metaCard('Model', t.model_used || '—'),
      metaCard('Tokens', t.total_tokens ?? '—', 'mono'),
      cost > 0 && metaCard('Cost', `$${cost.toFixed(4)}`, 'mono'),
      metaCard('Started', timeEl(t.started_at))),
    h('section', { class: 'spans-container glass-panel' }, h('h2', {}, 'Check'), check),
    h('section', { class: 'spans-container glass-panel' },
      h('h2', {}, 'Spans'),
      spans.length ? waterfall(spans) : h('p', { class: 'empty-hint' }, 'No spans recorded.')),
    h('div', { class: 'danger-row' },
      h('button', { class: 'btn btn-secondary', type: 'button', onClick: () => downloadReplay(traceId) }, 'Download replay'),
      h('button', { class: 'btn btn-danger', type: 'button', onClick: (e) => removeTrace(traceId, e.currentTarget) }, 'Delete trace')));
  mountCheckSummary(traceId, check);
}

function metaCard(label, value, cls = '') {
  return h('div', { class: 'meta-card' },
    h('div', { class: 'meta-label' }, label),
    h('div', { class: `meta-value wrap ${cls}` }, value));
}

/** Save the inputs, outputs and span tree as JSON, to run the agent again on the same input. */
async function downloadReplay(traceId) {
  try {
    const bundle = await api.getReplay(traceId);
    const url = URL.createObjectURL(new Blob([JSON.stringify(bundle, null, 2)], { type: 'application/json' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `dexora-replay-${shortId(traceId)}.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (err) {
    toast(`Could not get the replay: ${err.message}`, 'error');
  }
}

async function removeTrace(traceId, btn) {
  const ok = await confirmDialog({
    title: `Delete trace ${shortId(traceId)}?`,
    body: 'This permanently removes the trace, its spans, attributions and check. It cannot be undone.',
    confirmLabel: 'Delete trace',
  });
  if (!ok) return;
  const active = stillHere();
  btn.disabled = true;
  try {
    await api.deleteTrace(traceId);
    toast('Trace deleted', 'success');
    if (active()) navigate('#/traces');
  } catch (err) {
    btn.disabled = false;
    toast(`Could not delete the trace: ${err.message}`, 'error');
  }
}

/**
 * Depth-first order with depths. Spans whose parent is missing become roots, and every span
 * appears exactly once even when parent links form a cycle.
 */
export function orderSpans(spans) {
  const ids = new Set(spans.map((s) => s.id));
  const children = new Map();
  const roots = [];
  for (const s of spans) {
    const parent = s.parent_span_id;
    if (!parent || !ids.has(parent)) roots.push(s);
    else if (children.has(parent)) children.get(parent).push(s);
    else children.set(parent, [s]);
  }

  const seen = new Set();
  const ordered = [];
  const visit = (root) => {
    const stack = [[root, 0]];
    while (stack.length) {
      const [span, depth] = stack.pop();
      if (seen.has(span)) continue;
      seen.add(span);
      ordered.push({ span, depth });
      for (const child of (children.get(span.id) || []).slice().reverse()) stack.push([child, depth + 1]);
    }
  };
  roots.forEach(visit);
  spans.forEach(visit); // whatever is left is only reachable through a cycle
  return ordered;
}

function waterfall(spans) {
  const starts = spans.map((s) => Date.parse(s.started_at)).filter(Number.isFinite);
  const ends = spans.map((s) => Date.parse(s.ended_at)).filter(Number.isFinite);
  const t0 = Math.min(...starts);
  const total = Math.max(1, Math.max(...starts, ...ends) - t0);

  return h('div', { class: 'waterfall' }, orderSpans(spans).map(({ span, depth }, i) => {
    const ms = durationMs(span.started_at, span.ended_at);
    const width = Math.min(100, Math.max(2, ((ms ?? 0) / total) * 100));
    const start = Date.parse(span.started_at);
    const left = Math.min(100 - width, Math.max(0, ((Number.isFinite(start) ? start - t0 : 0) / total) * 100));
    const failed = span.metadata?.error;

    const detail = h('div', { class: 'span-detail hidden', id: `span-detail-${i}`, tabindex: '0' },
      JSON.stringify({
        input: span.input_data, output: span.output_data,
        model: span.model, tokens: span.tokens_used, metadata: span.metadata,
      }, null, 2));
    const toggle = h('button', {
      class: 'span-name', type: 'button', 'aria-expanded': 'false', 'aria-controls': detail.id,
    }, span.name || shortId(span.id));

    const row = h('div', {
      class: 'span-row',
      onClick: (e) => {
        if (e.target.closest('a')) return;
        const open = detail.classList.toggle('hidden') === false;
        toggle.setAttribute('aria-expanded', String(open));
      },
    },
    h('div', { class: 'span-indent', style: { width: `${Math.min(depth, MAX_INDENT) * 16}px` } }),
    h('span', { class: `span-type-badge span-type-${pick(SPAN_TYPES, span.span_type, 'other')}` }, span.span_type || '?'),
    toggle,
    failed && h('span', { class: 'badge badge-error', title: str(failed) }, 'error'),
    span.metadata?.truncated === true && h('span', { class: 'badge badge-muted', title: 'Long text was cut before it was sent' }, 'truncated'),
    h('span', { class: 'span-duration' }, formatMs(ms)),
    h('div', { class: 'span-bar-track', 'aria-hidden': 'true' },
      h('div', { class: 'span-bar-fill', style: { width: `${width}%`, 'margin-left': `${left}%` } })),
    span.span_type === 'llm_call' && isUuid(span.id)
      && h('a', { class: 'btn btn-ghost span-actions', href: `#/attribution/${span.id}` }, 'Attribution (experimental)'));
    return [row, detail];
  }));
}
