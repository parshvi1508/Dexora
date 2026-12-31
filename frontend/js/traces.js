import * as api from './api.js';
import { decisionText } from './attribution.js';
import { mountCheckSummary } from './checks.js';
import { confirmDialog, toast } from './components.js';
import { byId, durationMs, errorState, formatMs, h, isUuid, loadingState, num, pick, saveJson, shortId, str, timeEl } from './dom.js';
import { pagedList } from './pagedlist.js';
import { getCurrentView, navigate, stillHere } from './router.js';

const TRACE_STATUS = { completed: 'badge-success', failed: 'badge-error', running: 'badge-info' };
const SPAN_TYPES = { llm_call: 'llm', tool_call: 'tool', retrieval: 'retrieval', chain: 'chain' };
const MAX_INDENT = 8;
const FIRST_RUN_POLL_MS = 5000;

const statusBadge = (status) =>
  h('span', { class: `badge ${pick(TRACE_STATUS, status, 'badge-muted')}` }, status || 'unknown');

// ── List ──
let agentName = '';
let failedOnly = false;

const list = pagedList({
  container: byId('trace-tbody'),
  moreBtn: byId('btn-more-traces'),
  renderItem: traceRow,
  fetchPage: async (page) => {
    const data = await api.listTraces({ ...page, agentName, status: failedOnly ? 'failed' : undefined });
    return { ...data, items: data.traces };
  },
  onState: (state, detail) => {
    const box = byId('trace-state');
    byId('trace-table').classList.toggle('hidden', state !== 'ready' || !detail.count);
    if (state === 'loading') box.replaceChildren(loadingState('Loading runs...'));
    else if (state === 'error') box.replaceChildren(errorState(`Could not load runs: ${detail.message}`, () => loadTraces()));
    else {
      byId('trace-total').textContent = `${num(detail.total).toLocaleString()} total`;
      box.replaceChildren(...(detail.count ? [] : [emptyTraces()]));
      // The live socket needs Redis, which is optional, so look again while the first run is awaited.
      if (!detail.count && getCurrentView() === 'view-traces') list.refreshSoon(FIRST_RUN_POLL_MS);
    }
  },
});

export function loadTraces(opts) {
  return list.load(opts);
}

export function refreshTraces() {
  list.refreshSoon();
}

export function setTraceFilter(name, onlyFailed) {
  agentName = name;
  failedOnly = onlyFailed;
  list.load();
}

export function resetTraces() {
  list.reset();
  agentName = '';
  failedOnly = false;
  for (const id of ['trace-state', 'trace-total', 'trace-detail']) byId(id).replaceChildren();
}

function emptyTraces() {
  if (agentName || failedOnly) {
    return h('div', { class: 'empty-state' }, h('p', {}, 'No runs match these filters.'));
  }
  return h('div', { class: 'onboarding' }, h('h2', {}, 'Waiting for your first run'),
    h('p', {}, 'Your agent runs on your side and sends its steps here. This page updates by itself.'),
    h('ol', {},
      h('li', {}, 'Connect your agent, or run our small example.'),
      h('li', {}, 'Open its run here and pick the step where it decided wrong.'),
      h('li', {}, 'Press Why? to see what caused it, then keep the right decision as a test.')),
    h('p', { class: 'try-actions' },
      h('a', { class: 'btn btn-primary', href: '#/start' }, 'Try a prompt now, no install'),
      h('a', { class: 'btn btn-secondary', href: '#/connect' }, 'Connect an agent')));
}

function traceRow(t) {
  const href = isUuid(t.id) ? `#/traces/${t.id}` : '#/';
  return h('tr', { onClick: (e) => { if (!e.target.closest('a')) navigate(href); } },
    h('td', {}, statusBadge(t.status)),
    h('td', { class: 'cell-title' }, t.agent_name || '-'),
    h('td', { class: 'mono' }, h('a', { href, title: str(t.id) }, shortId(t.id))),
    h('td', { class: 'mono' }, formatMs(durationMs(t.started_at, t.ended_at))),
    h('td', { class: 'mono col-optional' }, num(t.total_tokens) ? num(t.total_tokens).toLocaleString() : '-'),
    h('td', { class: 'col-optional' }, t.model_used || '-'),
    h('td', {}, timeEl(t.started_at)));
}

// ── Detail ──
export async function loadTraceDetail(traceId) {
  const active = stillHere();
  const box = byId('trace-detail');
  byId('detail-title').textContent = `Run ${shortId(traceId)}`;
  if (!isUuid(traceId)) {
    box.replaceChildren(errorState('This is not a valid run id.'));
    return;
  }
  box.replaceChildren(loadingState('Loading run...'));

  let t;
  try {
    t = await api.getTrace(traceId);
  } catch (err) {
    if (!active()) return;
    box.replaceChildren(err.status === 404
      ? errorState('This run does not exist. It may have been deleted.')
      : errorState(`Could not load the run: ${err.message}`, () => loadTraceDetail(traceId)));
    return;
  }
  if (!active()) return;

  const spans = (Array.isArray(t.spans) ? t.spans : []).filter((s) => s && typeof s === 'object');
  const cost = num(t.total_cost_usd);
  const check = h('div', {});
  const routing = h('div', {});
  box.replaceChildren(
    h('div', { class: 'detail-meta' },
      metaCard('Agent', t.agent_name),
      metaCard('Status', statusBadge(t.status)),
      metaCard('Duration', formatMs(durationMs(t.started_at, t.ended_at)), 'mono'),
      metaCard('Model', t.model_used || '-'),
      metaCard('Tokens', num(t.total_tokens) ? num(t.total_tokens).toLocaleString() : '-', 'mono'),
      cost > 0 && metaCard('Cost', `$${cost.toFixed(4)}`, 'mono'),
      metaCard('Started', timeEl(t.started_at))),
    h('section', { class: 'spans-container glass-panel' },
      h('h2', {}, 'Steps'),
      h('p', { class: 'why-meta' }, 'Select a step to see its input and output. Ask why on a step where a model decided.'),
      spans.length ? waterfall(spans) : h('p', { class: 'empty-hint' }, 'No steps recorded.')),
    routing,
    // Only runs with documents can be checked.
    ...(spans.some((s) => s.span_type === 'retrieval')
      ? [h('section', { class: 'spans-container glass-panel' }, h('h2', {}, 'Answer check'), check)] : []),
    h('div', { class: 'danger-row' },
      h('button', { class: 'btn btn-secondary', type: 'button', onClick: () => download('replay', api.getReplay, traceId) }, 'Download replay'),
      h('button', { class: 'btn btn-secondary', type: 'button', onClick: () => download('otlp', api.getOtlp, traceId) }, 'Download OpenTelemetry'),
      api.getWorkspace()?.role !== 'viewer' && h('button', { class: 'btn btn-danger', type: 'button', onClick: (e) => removeTrace(traceId, e.currentTarget) }, 'Delete run')));
  if (check.isConnected) mountCheckSummary(traceId, check);
  loadRouting(traceId, spans, routing, active);
}

/** Steps that look easy enough for a smaller model than the one they used. */
async function loadRouting(traceId, spans, box, active) {
  let steps;
  try {
    ({ steps } = await api.getRouting(traceId));
  } catch {
    return; // advice is optional
  }
  if (!active() || !Array.isArray(steps)) return;
  const names = new Map(spans.map((s) => [s.id, s.name]));
  const smaller = steps.filter((s) => s.recommended_tier === 'small' && s.recommended_model && s.model && s.recommended_model !== s.model);
  if (!smaller.length) return;
  box.replaceChildren(h('details', { class: 'spans-container glass-panel' },
    h('summary', {}, `${smaller.length} ${smaller.length === 1 ? 'step looks' : 'steps look'} simple enough for a smaller model`),
    h('p', { class: 'why-meta' }, 'This is a guess from the wording of the request. Test it to see whether the decision stays the same.'),
    smaller.slice(0, 20).map((step) => {
      const result = h('div', { 'aria-live': 'polite' });
      return h('div', { class: 'why-part' },
        h('p', { class: 'why-part-label' }, names.get(step.span_id) || shortId(step.span_id)),
        h('p', { class: 'why-meta' }, `Used ${str(step.model)}. Suggested: ${str(step.recommended_model)}.`),
        h('button', { class: 'btn btn-secondary', type: 'button', onClick: (e) => testModel(step, result, e.currentTarget, active) }, 'Test it, 3 runs'),
        result);
    })));
}

async function testModel(step, box, button, active) {
  button.disabled = true;
  box.replaceChildren(loadingState('Repeating the step on the smaller model...'));
  try {
    const data = await api.tryModel(step.span_id, step.recommended_model);
    if (!active()) return;
    const runs = Array.isArray(data.runs) ? data.runs : [];
    const usedTools = data.recorded?.tools?.length > 0;
    box.replaceChildren(
      h('p', {}, usedTools ? `Same tools in ${num(data.same_tools)} of ${runs.length} runs.`
        : `${Math.round(num(data.word_overlap) * 100)}% of the words match the recorded answer. Read them before you decide.`),
      h('p', { class: 'why-run wrap' }, h('strong', {}, 'Recorded: '), decisionText(data.recorded)),
      ...runs.map((r) => h('p', { class: 'why-run wrap' }, h('strong', {}, 'Smaller: '), decisionText(r))));
  } catch (err) {
    if (active()) box.replaceChildren(h('p', { class: 'cf-error', role: 'alert' }, err.message));
  } finally {
    button.disabled = false;
  }
}

function metaCard(label, value, cls = '') {
  return h('div', { class: 'meta-card' },
    h('div', { class: 'meta-label' }, label),
    h('div', { class: `meta-value wrap ${cls}` }, value));
}

/** The run as a file: to run the agent again on the same input, or for an OpenTelemetry collector. */
async function download(kind, load, traceId) {
  try {
    saveJson(`dexora-${kind}-${shortId(traceId)}.json`, await load(traceId));
  } catch (err) {
    toast(`Could not get the file: ${err.message}`, 'error');
  }
}

async function removeTrace(traceId, btn) {
  const ok = await confirmDialog({
    title: `Delete run ${shortId(traceId)}?`,
    body: 'This permanently removes the run, its steps, explanations and check. It cannot be undone.',
    confirmLabel: 'Delete run',
  });
  if (!ok) return;
  const active = stillHere();
  btn.disabled = true;
  try {
    await api.deleteTrace(traceId);
    toast('Run deleted', 'success');
    if (active()) navigate('#/');
  } catch (err) {
    btn.disabled = false;
    toast(`Could not delete the run: ${err.message}`, 'error');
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
      && h('a', { class: 'btn btn-secondary span-actions', href: `#/attribution/${span.id}` }, 'Why?'));
    return [row, detail];
  }));
}
