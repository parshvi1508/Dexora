import * as api from './api.js';
import { toast } from './components.js';
import { byId, errorState, h, isUuid, loadingState, num, str } from './dom.js';
import { stillHere } from './router.js';

const POLL_MS = 3000;
const MAX_POLLS = 20;

let currentSpanId = null;
let reload = () => {};

/** Called when the server says an attribution is ready. */
export function attributionReady(spanId) {
  if (spanId === currentSpanId) reload();
}

export function resetAttribution() {
  currentSpanId = null;
  byId('attr-content').replaceChildren();
}

export function loadAttribution(spanId) {
  const box = byId('attr-content');
  const active = stillHere();
  currentSpanId = spanId;
  if (!isUuid(spanId)) {
    box.replaceChildren(errorState('This is not a valid span id.'));
    return;
  }
  let timer = null;
  let polls = 0; // above 0 while waiting for a computation we started

  async function load() {
    clearTimeout(timer);
    if (!active()) return;
    try {
      const data = await api.getAttribution(spanId);
      if (!active()) return;
      polls = 0;
      box.replaceChildren(renderResult(spanId, data.attribution || {}, active));
    } catch (err) {
      if (!active()) return;
      if (err.status !== 404) box.replaceChildren(errorState(`Could not load the attribution: ${err.message}`, load));
      else if (polls > 0 && polls < MAX_POLLS) { polls++; timer = setTimeout(load, POLL_MS); }
      else if (polls >= MAX_POLLS) {
        polls = 0;
        box.replaceChildren(errorState('No result yet. The server log shows whether the computation failed.', load));
      } else box.replaceChildren(notComputed(compute));
    }
  }

  async function compute() {
    box.replaceChildren(loadingState('Computing attribution...'));
    try {
      await api.triggerAttribution(spanId);
      if (!active()) return;
      polls = 1;
      timer = setTimeout(load, POLL_MS);
    } catch (err) {
      if (!active()) return;
      toast(`Could not start: ${err.message}`, 'error');
      box.replaceChildren(notComputed(compute));
    }
  }

  reload = load;
  box.replaceChildren(loadingState('Loading attribution...'));
  load();
}

function notComputed(compute) {
  return h('div', { class: 'empty-state' },
    h('p', {}, 'Attribution has not been computed for this span.'),
    h('p', { class: 'empty-hint' }, 'It re-runs the prompt several times with parts removed, and sends that text to XAI_LLM_API_URL.'),
    h('button', { class: 'btn btn-primary', type: 'button', onClick: compute }, 'Compute now'));
}

function renderResult(spanId, attr, active) {
  const scores = Array.isArray(attr.scores) ? attr.scores : [];
  const segments = (Array.isArray(attr.input_segments) ? attr.input_segments : []).map((seg, index) => ({
    index,
    text: str(typeof seg === 'string' ? seg : seg?.text),
    label: str(seg?.label),
    score: num(scores[index]),
  }));
  const ranked = [...segments].sort((a, b) => b.score - a.score);
  ranked.forEach((seg, i) => { seg.rank = i + 1; });
  const max = Math.max(0.01, ...segments.map((s) => s.score));
  const share = (score) => Math.min(1, Math.max(0, score / max));

  const cfPanel = h('div', { class: 'attr-panel cf-panel hidden' });
  const replay = (seg) => showCounterfactual(cfPanel, spanId, seg, active);
  const bars = new Map();
  const chips = new Map();
  const highlight = (map, cls, index) => map.forEach((el, i) => el.classList.toggle(cls, i === index));

  const heatmap = h('div', { class: 'heatmap' }, segments.map((seg) => {
    const chip = h('button', {
      type: 'button',
      class: 'heatmap-segment',
      title: `Score ${seg.score.toFixed(3)}, rank ${seg.rank}${seg.label ? `, ${seg.label}` : ''}`,
      style: { background: `rgba(0, 212, 255, ${(0.08 + share(seg.score) * 0.5).toFixed(3)})` },
      onMouseenter: () => highlight(bars, 'bar-row-active', seg.index),
      onMouseleave: () => highlight(bars, 'bar-row-active', -1),
      onClick: () => replay(seg),
    }, seg.text, h('span', { class: 'segment-score-overlay' }, seg.score.toFixed(2)));
    chips.set(seg.index, chip);
    return chip;
  }));

  const chart = h('div', { class: 'bar-chart' }, ranked.map((seg) => {
    const row = h('div', {
      class: 'bar-row',
      onMouseenter: () => highlight(chips, 'heatmap-segment-active', seg.index),
      onMouseleave: () => highlight(chips, 'heatmap-segment-active', -1),
    },
    h('span', { class: 'bar-label', title: seg.text }, seg.label || seg.text.slice(0, 60)),
    h('div', { class: 'bar-track' },
      h('div', { class: 'bar-fill', style: { width: `${share(seg.score) * 100}%` } }, seg.score.toFixed(2))));
    bars.set(seg.index, row);
    return row;
  }));

  const confidence = typeof attr.confidence === 'number' && Number.isFinite(attr.confidence)
    ? `confidence: ${(attr.confidence * 100).toFixed(0)}%` : 'confidence not available';

  return h('div', {},
    h('div', { class: 'badge-row' },
      h('span', { class: 'badge badge-info' }, attr.method || 'unknown method'),
      h('span', { class: 'badge badge-muted' }, confidence),
      h('span', { class: 'badge badge-muted' }, `${segments.length} segments`)),
    h('div', { class: 'attr-grid' },
      h('div', { class: 'attr-panel glass-panel' },
        h('h2', {}, 'Input heatmap'),
        h('p', { class: 'attr-hint' }, 'Select a segment to re-run the prompt without it'),
        heatmap),
      h('div', { class: 'attr-panel glass-panel' }, h('h2', {}, 'Segment scores'), chart)),
    cfPanel);
}

async function showCounterfactual(panel, spanId, seg, active) {
  const token = {};
  panel.latest = token; // a later click replaces this request
  const current = () => active() && panel.latest === token;
  const title = () => h('h2', {}, 'Without this segment');

  panel.classList.remove('hidden');
  panel.replaceChildren(title(), h('div', { class: 'cf-status', role: 'status' },
    h('div', { class: 'spinner-sm' }), 'Re-running the prompt without the segment...'));
  panel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });

  try {
    const data = await api.getCounterfactual(spanId, seg.index);
    if (!current()) return;
    const impact = num(data.impact, null);
    const tone = impact > 0.5 ? 'high' : impact > 0.2 ? 'med' : 'low';
    panel.replaceChildren(title(),
      h('p', { class: 'cf-removed' },
        h('span', { class: 'cf-removed-label' }, 'Removed:'),
        h('span', { class: 'cf-removed-text wrap' }, data.removed_segment?.text || seg.text)),
      impact !== null && h('p', { class: 'cf-impact-row' },
        h('span', { class: `cf-impact-badge cf-impact-${tone}` }, `Output changed ${(impact * 100).toFixed(0)}%`)),
      h('div', { class: 'cf-comparison' },
        outputColumn('Original output', data.original_output),
        outputColumn('Without the segment', data.counterfactual_output)));
  } catch (err) {
    if (current()) panel.replaceChildren(title(), h('p', { class: 'cf-error', role: 'alert' }, err.message));
  }
}

function outputColumn(label, text) {
  return h('div', { class: 'cf-col' },
    h('div', { class: 'cf-col-label' }, label),
    h('div', { class: 'cf-col-text', tabindex: '0' }, text));
}
