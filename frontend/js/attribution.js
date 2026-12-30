import * as api from './api.js';
import { toast } from './components.js';
import { byId, errorState, h, isUuid, loadingState, num, pick, str } from './dom.js';
import { testForm } from './tests.js';
import { stillHere } from './router.js';

const POLL_MS = 3000;
const MAX_POLLS = 60;
const RISKS = {
  memory_override: 'Retrieved text decided this, and the question did not matter.',
  high: 'Retrieved text mattered more than the question.',
  normal: 'Retrieved text and the question both mattered.',
  low: 'The question mattered far more than the retrieved text.',
};
const NOTES = {
  prompt_was_cut: 'The recorded prompt was cut because of its length, so the repeated call was not exactly the same.',
  some_history_not_tested: 'The conversation is long. The oldest messages were not tested.',
  some_runs_failed: 'The model did not answer some runs. Parts without a result say so.',
};

let currentSpanId = null;
let reload = () => {};

/** Called when the server says an explanation is ready. */
export function attributionReady(spanId) {
  if (spanId === currentSpanId) reload();
}

export function resetAttribution() {
  currentSpanId = null;
  byId('attr-content').replaceChildren();
}

const list = (value) => (Array.isArray(value) ? value : []);

/** What a run decided, in one line. */
export function decisionText(decision) {
  const tools = list(decision?.tools);
  if (tools.length) return `Called ${tools.map(str).join(', ')}`;
  return str(decision?.text) || 'No answer recorded';
}

export function loadAttribution(spanId) {
  const box = byId('attr-content');
  const active = stillHere();
  currentSpanId = spanId;
  if (!isUuid(spanId)) {
    box.replaceChildren(errorState('This is not a valid step id.'));
    return;
  }
  let timer = null;
  let polls = 0; // above 0 while waiting for a computation we started
  let oldId = null;

  async function load() {
    clearTimeout(timer);
    if (!active()) return;
    let found = null;
    let computing = true;
    try {
      const data = await api.getAttribution(spanId);
      found = data.attribution || {};
      computing = data.computing !== false;
    } catch (err) {
      if (!active()) return;
      if (err.status !== 404) {
        box.replaceChildren(errorState(`Could not load the explanation: ${err.message}`, load));
        return;
      }
      computing = err.detail?.computing !== false;
    }
    if (!active()) return;
    if (found && !(polls && found.id === oldId)) {
      polls = 0;
      oldId = found.id;
      box.replaceChildren(render(spanId, found, compute, active));
    } else if (polls && !computing) {
      polls = 0;
      box.replaceChildren(errorState('The computation stopped without a result, for example because the server restarted.', compute));
    } else if (polls && polls < MAX_POLLS) {
      polls++;
      timer = setTimeout(load, POLL_MS);
    } else if (polls) {
      polls = 0;
      box.replaceChildren(errorState('No result yet. The server log shows whether the computation failed.', load));
    } else box.replaceChildren(notComputed(spanId, compute, active));
  }

  async function compute() {
    box.replaceChildren(loadingState('Repeating the call without each part. This can take a minute...'));
    try {
      await api.triggerAttribution(spanId);
      if (!active()) return;
      polls = 1;
      timer = setTimeout(load, POLL_MS);
    } catch (err) {
      if (!active()) return;
      toast(`Could not start: ${err.message}`, 'error');
      box.replaceChildren(notComputed(spanId, compute, active));
    }
  }

  reload = load;
  box.replaceChildren(loadingState('Loading explanation...'));
  load();
}

const PAID_BY = {
  own: 'Your provider bills these calls to the key on your Connect page.',
  demo: 'The demo is free for you. The server pays.',
  server: 'The calls go to the model endpoint of this server.',
};

/** What the agent decided, and what finding out why will cost, before anything is spent. */
function notComputed(spanId, compute, active) {
  const box = h('section', { class: 'attr-panel why-decision' }, loadingState('Looking at this step...'));
  api.getCost(spanId).then((cost) => {
    if (active()) box.replaceChildren(...costView(cost, compute));
  }).catch((err) => {
    if (active()) box.replaceChildren(errorState(`Could not read this step: ${err.message}`));
  });
  return box;
}

function costView(cost, compute) {
  const said = cost.decision && [
    h('h2', {}, 'The agent decided'),
    cost.question && h('p', { class: 'why-meta wrap' }, `Asked: ${str(cost.question)}`),
    h('p', { class: 'why-decision-text wrap' }, decisionText(cost.decision))];
  if (!cost.possible) {
    return [...(said || []), h('div', { class: 'notice notice-warning' }, h('p', {}, cost.reason || 'This step cannot be explained.'),
      cost.paid_by === 'nobody' && h('a', { class: 'btn btn-secondary', href: '#/connect' }, 'Add a model key'))].filter(Boolean);
  }
  const price = typeof cost.usd_max === 'number'
    ? `at most about $${cost.usd_max < 0.01 ? cost.usd_max.toFixed(4) : cost.usd_max.toFixed(2)}, plus any hidden reasoning tokens`
    : 'price unknown for this model';
  return [...said,
    h('p', {}, `The prompt has ${num(cost.parts)} parts. Dexora repeats the call without each one to see which part caused this.`),
    h('dl', { class: 'cost' },
      h('dt', {}, 'Model calls'), h('dd', {}, `${num(cost.calls_min)} to ${num(cost.calls_max)}`),
      h('dt', {}, 'Tokens'), h('dd', {}, `up to about ${num(cost.tokens_max).toLocaleString()}`),
      h('dt', {}, 'Cost'), h('dd', {}, price),
      h('dt', {}, 'Model'), h('dd', {}, str(cost.model))),
    h('p', { class: 'why-meta' }, pick(PAID_BY, cost.paid_by, '')),
    h('button', { class: 'btn btn-primary', type: 'button', onClick: compute }, 'Find out why')].filter(Boolean);
}

function render(spanId, attr, compute, active) {
  const details = attr.details || {};
  const again = h('button', { class: 'btn btn-secondary', type: 'button', onClick: compute }, 'Run again');
  if (attr.method !== 'counterfactual') {
    return h('div', { class: 'notice' },
      h('p', {}, `This step has only an older ${str(attr.method)} estimate, which does not show what caused the decision.`),
      again);
  }
  if (details.status === 'error') {
    return h('div', { class: 'notice notice-warning', role: 'alert' },
      h('h2', {}, 'This step cannot be explained'),
      h('p', { class: 'wrap' }, details.error || 'No reason was recorded.'), again);
  }

  const parts = list(attr.input_segments).map((p, index) => ({ ...p, index }));
  const causes = parts.filter((p) => p.changed).sort((a, b) => num(b.effect) - num(a.effect));
  const rest = parts.filter((p) => !p.changed);
  const together = details.together?.changed ? details.together : null;
  const decided = h('section', { class: 'attr-panel why-decision' },
    h('h2', {}, 'Decision'),
    h('p', { class: 'why-decision-text wrap' }, decisionText(details.decision)),
    h('p', { class: 'why-meta' }, `Model: ${str(details.model)}. Repeated unchanged ${list(details.controls).length} times.`),
    again);

  if (details.status === 'not_reproduced') {
    return h('div', { class: 'why' }, decided,
      h('div', { class: 'notice notice-warning', role: 'status' },
        h('h2', {}, 'The decision does not repeat'),
        h('p', {}, 'The same prompt now gives a different result, so no part of it can be blamed. The model may be random here, or it may have been updated.')),
      h('section', { class: 'attr-panel' }, h('h2', {}, 'Unchanged runs'),
        list(details.controls).map((c) => h('p', { class: 'wrap why-run' }, decisionText(c)))));
  }

  const influence = pick(RISKS, details.influence?.risk_level, null);
  return h('div', { class: 'why' }, decided,
    list(details.flags).map((f) => pick(NOTES, f, null)).filter(Boolean)
      .map((note) => h('p', { class: 'notice' }, note)),
    h('section', {},
      h('h2', { class: 'why-heading' }, 'What caused it'),
      influence && h('p', { class: 'why-meta' }, influence),
      together && h('article', { class: 'why-part why-part-cause' },
        h('p', { class: 'why-part-label' }, 'All retrieved documents together'),
        h('p', {}, 'No single document decides, because they back each other up. Without all of them the decision changes.'),
        outcome(together)),
      causes.map((p) => partCard(spanId, p, active)),
      causes.length > 0 && testForm(spanId, causes, active),
      !causes.length && !together && h('p', { class: 'notice' },
        'No single part changed the decision. The model decides the same way without any one of them.')),
    rest.length > 0 && h('details', { class: 'why-rest' },
      h('summary', {}, `${rest.length} ${rest.length === 1 ? 'part' : 'parts'} that did not change it`),
      rest.map((p) => partCard(spanId, p, active))));
}

function outcome(result) {
  return h('p', { class: 'why-outcome wrap' }, h('strong', {}, 'Without it: '), decisionText(result.example));
}

function partCard(spanId, part, active) {
  const tested = num(part.runs) > 0;
  const box = h('div', { 'aria-live': 'polite' });
  return h('article', { class: `why-part${part.changed ? ' why-part-cause' : ''}` },
    h('p', { class: 'why-part-label' }, part.label,
      tested && part.changed && h('span', { class: 'badge badge-warning' }, `changed ${num(part.changed_runs)} of ${num(part.runs)} runs`)),
    h('blockquote', { class: 'wrap' }, part.text),
    part.changed ? outcome(part) : !tested && h('p', { class: 'why-meta' }, 'Not tested.'),
    h('button', { class: 'btn btn-ghost', type: 'button', onClick: (e) => whatIf(spanId, part, box, e.currentTarget, active) }, 'Try without it, 3 runs'),
    box);
}

async function whatIf(spanId, part, box, button, active) {
  button.disabled = true;
  box.replaceChildren(h('div', { class: 'cf-status', role: 'status' }, h('div', { class: 'spinner-sm' }), 'Repeating the call...'));
  try {
    const data = await api.getCounterfactual(spanId, [part.index]);
    if (!active()) return;
    box.replaceChildren(h('div', { class: 'cf-comparison' },
      column('Recorded', [data.recorded]), column('Without this part', list(data.runs))));
  } catch (err) {
    if (active()) box.replaceChildren(h('p', { class: 'cf-error', role: 'alert' }, err.message));
  } finally {
    button.disabled = false;
  }
}

function column(label, decisions) {
  return h('div', { class: 'cf-col' }, h('div', { class: 'cf-col-label' }, label),
    decisions.map((d) => h('div', { class: 'cf-col-text', tabindex: '0' }, decisionText(d))));
}
