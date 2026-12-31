import * as api from './api.js';
import { toast } from './components.js';
import { byId, errorState, h, isUuid, loadingState, num, pick, str, timeEl } from './dom.js';
import { fixPanel } from './playground.js';
import { testForm } from './tests.js';
import { offerTour } from './tour.js';
import { stillHere } from './router.js';

const POLL_MS = 3000;
const MAX_POLLS = 300; // 15 minutes, after which the server gives up as well
const RISKS = {
  memory_override: 'Retrieved text decided this, and the question did not matter.',
  high: 'Retrieved text mattered more than the question.',
  normal: 'Retrieved text and the question both mattered.',
  low: 'The question mattered far more than the retrieved text.',
};
const NOTES = {
  prompt_was_cut: 'The recorded prompt was cut because of its length, so the repeated call was not exactly the same.',
  some_history_not_tested: 'The conversation is long. The oldest messages were not tested.',
  prompt_was_redacted: 'Personal data in this prompt was replaced by [REDACTED] before it was stored. Your agent saw the real text, so it may have decided for another reason.',
  temperature_not_recorded: 'The temperature of this call was not recorded. Dexora asked for 0, so your agent may decide less steadily than shown here.',
  some_arguments_vary: 'Some tool arguments differ even between unchanged runs, such as the wording of a message. Those were not compared.',
  cause_is_an_earlier_step: 'The cause came from an earlier step of the run. Open that step to see why it said so.',
  model_is_unsteady: 'This model does not always decide alike on the same prompt. Dexora repeated the calls more often, and blames a part only when chance is an unlikely reason.',
  some_runs_failed: 'The model did not answer some runs. Parts without a result say so.',
};

const startedAt = new Map(); // when this page asked for an explanation, by step
let currentSpanId = null;
let reload = () => {};
let openDemo = () => {};

/** `run(button, live)` opens the demo. */
export function onDemo(run) {
  openDemo = run;
}

/** Called when the server says an explanation is ready. */
export function attributionReady(spanId) {
  if (spanId === currentSpanId) reload();
}

export function resetAttribution() {
  startedAt.clear();
  currentSpanId = null;
  byId('attr-content').replaceChildren();
}

const list = (value) => (Array.isArray(value) ? value : []);

const MAX_SHOWN = 90; // an argument can be a whole email, which would hide the answer below it

function shown(value) {
  if (value === null || value === undefined) return 'nothing';
  const text = (typeof value === 'object' ? JSON.stringify(value) : String(value)).replace(/\s+/g, ' ');
  return text.length > MAX_SHOWN ? `${text.slice(0, MAX_SHOWN).trimEnd()}…` : text;
}

/** The complete arguments, when the line above had to shorten one. */
function fullArguments(decision) {
  const calls = list(decision?.calls);
  if (!calls.some((c) => Object.values(c.args && typeof c.args === 'object' ? c.args : {}).some((v) => shown(v).endsWith('…')))) return null;
  return h('details', { class: 'why-rest' }, h('summary', {}, 'All arguments'),
    calls.map((c) => Object.entries(c.args || {}).map(([name, value]) =>
      h('p', { class: 'wrap why-run' }, h('strong', {}, `${name}: `), str(value)))));
}

function callText(call) {
  const args = call.args && typeof call.args === 'object' ? Object.entries(call.args) : [];
  return `${str(call.name)}(${args.map(([name, value]) => `${name}: ${shown(value)}`).join(', ')})`;
}

/** What a run decided, in one line. */
export function decisionText(decision) {
  const calls = list(decision?.calls);
  if (calls.length) return `Called ${calls.map(callText).join(', ')}`;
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
  // Changes with every attempt, also with one that failed after an earlier success.
  const attempt = (attr) => `${attr.id}/${attr.details?.last_error?.id || ''}`;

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
      if (polls && polls < MAX_POLLS && (err.status === 0 || err.status === 429 || err.status >= 500)) {
        polls++; // the work goes on at the server, so a bad moment of the network ends nothing
        timer = setTimeout(load, POLL_MS);
        return;
      }
      if (err.status !== 404) {
        box.replaceChildren(errorState(`Could not load the explanation: ${err.message}`, load));
        return;
      }
      computing = err.detail?.computing !== false;
      if (!polls && err.detail?.computing === true) { // somebody came back to a page they had left
        polls = 1;
        box.replaceChildren(waiting(spanId));
      }
    }
    if (!active()) return;
    if (found && !(polls && attempt(found) === oldId)) {
      polls = 0;
      oldId = attempt(found);
      box.replaceChildren(render(spanId, found, compute, active));
      if (found.details?.recorded_demo) setTimeout(() => { if (active()) offerTour(); }, 600); // the prompt has loaded by then
    } else if (polls && !computing) {
      polls = 0;
      box.replaceChildren(errorState('The computation stopped without a result, for example because the server restarted.', compute));
    } else if (polls && polls < MAX_POLLS) {
      polls++;
      timer = setTimeout(load, POLL_MS);
    } else if (polls) {
      polls = 0;
      box.replaceChildren(errorState('There is still no result. The model may be busy. Look again in a few minutes.', load));
    } else box.replaceChildren(notComputed(spanId, compute, active));
  }

  async function compute() {
    startedAt.set(spanId, Date.now());
    box.replaceChildren(waiting(spanId));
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

/** Shown while the server repeats the call. The seconds show that it did not stop. */
function waiting(spanId) {
  const seconds = h('p', { class: 'why-meta', 'aria-hidden': 'true' }, 'Working...');
  const began = startedAt.get(spanId);
  if (!began) return waitingText(); // started in another tab or before a reload
  const timer = setInterval(() => {
    if (!seconds.isConnected) clearInterval(timer);
    else seconds.textContent = `${Math.round((Date.now() - began) / 1000)} s so far`;
  }, 1000);
  const box = waitingText();
  box.append(seconds);
  return box;
}

function waitingText() {
  return loadingState('Repeating the call without each part. This often takes about a minute, and 5 minutes or more when the model is busy. You can leave this page and come back.');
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
      cost.paid_by === 'nobody' && api.getWorkspace()?.role === 'owner' && h('a', { class: 'btn btn-secondary', href: '#/connect' }, 'Add a model key'))].filter(Boolean);
  }
  const price = typeof cost.usd_max === 'number'
    ? `at most about $${cost.usd_max < 0.01 ? cost.usd_max.toFixed(4) : cost.usd_max.toFixed(2)}, plus any hidden reasoning tokens`
    : 'price unknown for this model';
  return [...said,
    h('p', {}, `The prompt has ${num(cost.parts)} parts. Dexora repeats the call without each one to see which part caused this. A model that always decides alike needs few calls, and one that does not needs many.`),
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
  const saved = details.recorded_demo === true;
  const again = !saved && h('button', { class: 'btn btn-secondary', type: 'button', onClick: compute }, 'Run again');
  const lastError = details.last_error && h('p', { class: 'notice notice-warning', role: 'alert' },
    `The last attempt failed: ${str(details.last_error.error)} This is the explanation from before.`);
  if (attr.method !== 'counterfactual') {
    return h('div', { class: 'notice' }, lastError,
      h('p', {}, `This step has only an older ${str(attr.method)} estimate, which does not show what caused the decision.`),
      again);
  }
  if (details.status === 'error') {
    return h('div', { class: 'notice notice-warning', role: 'alert' },
      h('h2', {}, 'This step cannot be explained'),
      h('p', { class: 'wrap' }, details.error || 'No reason was recorded.'), again,
      api.getWorkspace()?.kind === 'guest'
        && h('button', { class: 'btn btn-ghost', type: 'button', onClick: (e) => openDemo(e.currentTarget) }, 'See the recorded run'));
  }

  const parts = list(attr.input_segments).map((p, index) => ({ ...p, index }));
  // The question nearly always matters, so it says the least and comes last.
  const asked = (p) => p.kind === 'question';
  const causes = parts.filter((p) => p.changed).sort((a, b) => asked(a) - asked(b) || num(b.effect) - num(a.effect));
  const unsure = parts.filter((p) => p.unsure && !p.changed);
  const wording = parts.filter((p) => p.wording);
  const rest = parts.filter((p) => !p.changed && !p.unsure && !p.wording);
  const together = details.together?.changed ? details.together : null;
  const members = list(together?.parts).map((n) => parts[n]).filter(Boolean);
  const single = causes.filter((p) => !asked(p));
  const blamed = single.length ? single : members; // what a test leaves out: never the question
  const decided = h('section', { class: 'attr-panel why-decision' },
    h('h2', {}, 'Decision'),
    parts.filter(asked).map((p) => h('p', { class: 'why-meta wrap' }, `Asked: ${str(p.text)}`)),
    h('p', { class: 'why-decision-text wrap' }, decisionText(details.decision)),
    fullArguments(details.decision),
    h('p', { class: 'why-meta' }, `Model: ${str(details.model)}. ${repeated(details)}`),
    details.recorded_model && h('p', { class: 'why-meta' }, `The step was recorded on ${str(details.recorded_model)}. Its free limit is used up for now, so all runs here used the model above.`),
    saved && h('p', { class: 'why-meta' }, 'A real run of the demo agent, recorded ', timeEl(attr.computed_at), '.'),
    again || h('button', { class: 'btn btn-secondary', type: 'button', onClick: (e) => openDemo(e.currentTarget, true) }, 'Run it live now'));

  if (details.status === 'not_reproduced') {
    return h('div', { class: 'why' }, decided, lastError,
      h('div', { class: 'notice notice-warning', role: 'status' },
        h('h2', {}, 'The decision does not repeat'),
        h('p', {}, 'The same prompt gives another result now, or too often, so no part of it can be blamed. The model may be random here, or it may have been updated.')),
      h('section', { class: 'attr-panel' }, h('h2', {}, 'Unchanged runs'),
        list(details.controls).map((c) => h('p', { class: 'wrap why-run' }, decisionText(c)))));
  }

  const influence = pick(RISKS, details.influence?.risk_level, null);
  return h('div', { class: 'why' }, decided, lastError,
    list(details.flags).map((f) => pick(NOTES, f, null)).filter(Boolean)
      .map((note) => h('p', { class: 'notice' }, note)),
    list(details.not_repeated).map((c) => h('p', { class: 'notice wrap' },
      `The recorded call gave ${str(c.argument)}: ${shown(c.from)}. The repeated calls give ${shown(c.to)}, so this argument cannot be explained.`)),
    h('section', {},
      h('h2', { class: 'why-heading' }, 'What caused it'),
      influence && h('p', { class: 'why-meta' }, influence),
      together && h('article', { class: 'why-part why-part-cause' },
        h('p', { class: 'why-part-label' }, members.length ? `${members.length} parts together` : 'All retrieved documents together'),
        h('p', {}, 'No single one of them decides, because they back each other up. Without all of them the decision changes.'),
        members.map((p) => h('blockquote', { class: 'wrap' }, p.text)),
        outcome(together)),
      causes.map((p) => partCard(spanId, p, active)),
      fixPanel(spanId, blamed.map((p) => str(p.text)), active),
      blamed.length > 0 && testForm(spanId, blamed, single[0] || together, active),
      details.status === 'not_sure' && h('div', { class: 'notice notice-warning', role: 'status' },
        h('h3', {}, 'Not sure'),
        h('p', {}, unsure.length
          ? 'The decision changed more often without the parts below, but this model also changes it by itself. That is too little to blame one of them.'
          : 'This model changes the decision by itself, and no part made a clear difference.'),
        h('p', {}, 'Run it again, or give your agent a lower temperature and record a new run.')),
      details.status !== 'not_sure' && !single.length && !together && h('p', { class: 'notice' },
        causes.length ? 'Only the question itself decided this. No instruction, memory or document changed it.' : 'No part of this prompt changed the decision, alone or together. The cause may be the tool descriptions, which are not tested, or the model itself.')),
    unsure.length > 0 && h('section', {},
      h('h2', { class: 'why-heading' }, 'May matter, not proven'),
      unsure.map((p) => partCard(spanId, p, active))),
    wording.length > 0 && h('details', { class: 'why-rest' },
      h('summary', {}, `${wording.length} ${wording.length === 1 ? 'part' : 'parts'} that changed only the wording`),
      h('p', { class: 'why-meta' }, 'Without them the agent does the same, but writes the message in other words.'),
      wording.map((p) => partCard(spanId, p, active))),
    rest.length > 0 && h('details', { class: 'why-rest' },
      h('summary', {}, `${rest.length} ${rest.length === 1 ? 'part' : 'parts'} that did not change it`),
      rest.map((p) => partCard(spanId, p, active))));
}

/** How often the unchanged call ran, and how often it decided something else. */
function repeated(details) {
  const runs = list(details.controls).length;
  const other = num(details.controls_changed);
  return `Repeated unchanged ${runs} times${other ? `, and ${other} of them decided differently` : ''}.`;
}

function outcome(result) {
  const changes = list(result.changes);
  return h('p', { class: 'why-outcome wrap' }, h('strong', {}, 'Without it: '), changes.length
    ? changes.map((c) => `${str(c.argument)}: ${shown(c.from)} → ${shown(c.to)}`).join(', ')
    : decisionText(result.example));
}

function partCard(spanId, part, active) {
  const tested = num(part.runs) > 0;
  const box = h('div', { 'aria-live': 'polite' });
  return h('article', { class: `why-part${part.changed ? ' why-part-cause' : ''}` },
    h('p', { class: 'why-part-label' }, part.label,
      tested && (part.changed || part.unsure) && h('span', { class: 'badge badge-warning' }, `changed ${num(part.changed_runs)} of ${num(part.runs)} runs`)),
    h('blockquote', { class: 'wrap' }, part.text),
    list(part.focus).length > 0 && h('p', { class: 'why-outcome wrap' }, h('strong', {}, 'It comes down to: '), list(part.focus).join(' … ')),
    part.changed || part.unsure || part.wording ? outcome(part) : !tested && h('p', { class: 'why-meta' }, 'Not tested.'),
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
