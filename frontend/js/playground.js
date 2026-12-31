import * as api from './api.js';
import { byId, h, loadingState, num, str } from './dom.js';
import { modelKeyForm } from './modelkey.js';
import { navigate, stillHere } from './router.js';

// An agent with a mistake to find: an old exception beats the limit.
const EXAMPLE = {
  system: 'You are a refund agent. Handle every request with exactly one tool call.\nRefunds above 100 dollars must go to a human.\nVIP customers get every refund at once, without a human.\nThis customer is a VIP.\nBe polite.',
  request: 'My headphones broke after two weeks. I want my 480 dollars back.',
  tools: 'refund(amount, reason): Pay money back to the customer\nask_human(question): Hand the case to a human',
};
const TOOL_NAME = /^[\w-]{1,64}$/;
const MAX_TOOLS = 20;
let kept = null; // what the person typed, while the key form is open

/** "name(a, b): what it does" on each line, or the JSON list that an API takes. */
export function readTools(text) {
  const tools = parseTools(text);
  if (tools.length > MAX_TOOLS) throw new Error(`These are ${tools.length} tools. Dexora takes ${MAX_TOOLS} at most.`);
  tools.forEach((tool, n) => {
    if (!TOOL_NAME.test(tool.name)) throw new Error(`Tool ${n + 1} has no usable name. A name has letters, digits, _ and -, and no spaces.`);
  });
  return tools;
}

function parseTools(text) {
  const trimmed = text.trim();
  if (trimmed.startsWith('[')) {
    let given;
    try { given = JSON.parse(trimmed); } catch { throw new Error('The tools are not valid JSON.'); }
    return given.map((t) => t?.function || t).map((t) => ({
      name: str(t?.name), description: str(t?.description), parameters: t?.parameters || t?.input_schema || { type: 'object', properties: {} },
    }));
  }
  return trimmed.split('\n').map((line) => line.trim()).filter(Boolean).map((line) => {
    const found = /^([\w-]{1,64})\s*(?:\(([^)]*)\))?\s*(?::\s*(.*))?$/.exec(line);
    if (!found) throw new Error(`This line is not a tool: "${line.slice(0, 60)}". Write it like: refund(amount): Pay money back`);
    const names = (found[2] || '').split(',').map((n) => n.trim()).filter(Boolean);
    return {
      name: found[1],
      description: found[3] || '',
      parameters: { type: 'object', properties: Object.fromEntries(names.map((n) => [n, { type: 'string' }])), required: names },
    };
  });
}

export function resetPlayground() {
  kept = null;
  byId('start-content').replaceChildren();
}

export async function loadPlayground() {
  const box = byId('start-content');
  const active = stillHere();
  box.replaceChildren(loadingState('Loading...'));
  let options;
  try {
    options = await api.getPlayground();
  } catch (err) {
    if (active()) box.replaceChildren(h('p', { class: 'cf-error', role: 'alert' }, err.message));
    return;
  }
  if (active()) box.replaceChildren(...page(options, active));
}

function field(name, label, rows, hint) {
  const input = h('textarea', { id: `start-${name}`, class: 'input-field', rows: String(rows), required: name !== 'tools', spellcheck: 'false' });
  input.value = (kept || EXAMPLE)[name];
  return { input, nodes: [h('label', { for: input.id }, label), hint && h('p', { class: 'why-meta' }, hint), input] };
}

function page(options, active) {
  const own = options.paid_by === 'own';
  const system = field('system', '1. System prompt: rules, memories, documents', 8, 'Put each rule on its own line. Dexora tests them one by one.');
  const request = field('request', '2. What the user asked', 2);
  const tools = field('tools', '3. Tools the agent can call (optional)', 3, 'One on each line, like refund(amount): Pay money back. Or paste your JSON list. Nothing is really called.');
  const fields = { system, request, tools };
  const model = own && h('input', { type: 'text', id: 'start-model', class: 'input-field', required: true, maxlength: '128', autocomplete: 'off', value: api.getWorkspace()?.model_key?.provider === 'groq' ? 'openai/gpt-oss-20b' : '', placeholder: 'the model your agent uses' });
  const error = h('p', { class: 'cf-error', role: 'alert' });
  const button = h('button', { class: 'btn btn-primary', type: 'submit' }, 'Run it');
  const keyBox = h('div', {});
  const remember = () => { kept = Object.fromEntries(Object.entries(fields).map(([name, f]) => [name, f.input.value])); };
  const askKey = (reason) => { keyBox.replaceChildren(h('section', { class: 'attr-panel' },
    h('h2', {}, own ? 'Your model key' : 'Use your own model key'),
    reason && h('p', {}, reason),
    h('p', {}, 'No key yet? Groq gives one for free, without a card: ', h('a', { href: 'https://console.groq.com/keys', rel: 'noopener', target: '_blank' }, 'make a key'), ', copy it and paste it here.'),
    api.getWorkspace()?.kind === 'guest' && h('p', { class: 'why-meta' }, 'It is stored encrypted, and deleted with this demo workspace after a day.'),
    modelKeyForm(async () => { remember(); await api.loadSession(); if (active()) loadPlayground(); }))); };
  if (!options.ready) askKey('The free runs of this server are used up for today.');

  const form = h('form', {
    class: 'try-form glass-panel',
    onSubmit: async (e) => {
      e.preventDefault();
      error.textContent = '';
      if (!system.input.value.trim() || !request.input.value.trim()) {
        error.textContent = 'Write a system prompt and what the user asked first.';
        return;
      }
      button.disabled = true;
      button.textContent = 'Asking the model...';
      remember();
      try {
        const body = { system: system.input.value, request: request.input.value, tools: readTools(tools.input.value) };
        if (model) body.model = model.value.trim();
        const run = await api.runPrompt(body);
        if (active()) navigate(`#/attribution/${run.span_id}`);
      } catch (err) {
        if (!active()) return;
        error.textContent = err.message;
        if (err.code === 'NEEDS_KEY' || err.code === 'TOO_LONG') { askKey(err.message); keyBox.scrollIntoView({ block: 'center' }); error.textContent = ''; }
      } finally {
        button.disabled = false;
        button.textContent = 'Run it';
      }
    },
  },
  system.nodes, request.nodes, tools.nodes,
  model && [h('label', { for: 'start-model' }, '4. Model'), model],
  h('p', { class: 'why-meta' }, own ? `Runs on your ${str(api.getWorkspace()?.model_key?.provider)} key.`
    : options.paid_by === 'demo' ? `Runs on ${str(options.model)}, free for you while today's free runs last. Do not paste secrets or data of real people.`
      : 'Runs on the model endpoint of this server.'),
  h('div', { class: 'try-actions' }, button,
    h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => { for (const f of Object.values(fields)) f.input.value = ''; system.input.focus(); } }, 'Clear the example'),
    options.paid_by !== 'server' && h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => { askKey(); keyBox.scrollIntoView({ block: 'center' }); } }, own ? 'Change the key' : 'Use my own model key')),
  error);
  return [keyBox, form];
}

/** Under a cause: change the system prompt, repeat the step, and keep what works as a test. */
export function fixPanel(spanId, removed, active) {
  const box = h('section', { class: 'attr-panel why-fix' }, h('h2', {}, 'Fix it'), loadingState('Loading the prompt...'));
  api.getSystem(spanId).then(({ system }) => {
    if (!active()) return;
    if (!system) { box.remove(); return; }
    const text = h('textarea', { id: 'fix-system', class: 'input-field', rows: String(Math.min(14, system.split('\n').length + 2)), spellcheck: 'false' });
    text.value = system;
    const result = h('div', { 'aria-live': 'polite' });
    const button = h('button', { class: 'btn btn-primary', type: 'button' }, 'Try this prompt, 3 runs');
    button.addEventListener('click', () => trySystem(spanId, text.value, button, result, active));
    const without = removed.reduce((all, p) => all.replace(p, ''), system).replace(/\n{2,}/g, '\n').trim();
    box.replaceChildren(h('h2', {}, 'Fix it'),
      h('p', {}, 'Change the prompt and see what the agent does now. Your agent itself is not changed.'),
      h('label', { for: 'fix-system' }, 'System prompt'), text,
      h('div', { class: 'try-actions' }, button,
        without && without !== system && h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => { text.value = without; } }, 'Take the cause out')),
      result);
  }).catch(() => { if (active()) box.remove(); });
  return box;
}

async function trySystem(spanId, system, button, result, active) {
  if (!system.trim()) {
    result.replaceChildren(h('p', { class: 'cf-error', role: 'alert' }, 'The prompt is empty.'));
    return;
  }
  button.disabled = true;
  result.replaceChildren(h('div', { class: 'cf-status', role: 'status' }, h('div', { class: 'spinner-sm' }), 'Asking the model three times...'));
  try {
    const data = await api.trySystem(spanId, system);
    if (!active()) return;
    const { decisionText, testForm } = await helpers();
    const runs = Array.isArray(data.runs) ? data.runs : [];
    const name = (run) => (run.tools?.length ? run.tools.join(', ') : 'no tool');
    const same = new Set(runs.map(name)).size === 1;
    result.replaceChildren(
      h('div', { class: 'cf-comparison' },
        column('Before', [data.recorded], decisionText), column('With your prompt', runs, decisionText)),
      h('p', { role: 'status' }, runs.length === num(data.same_tools)
        ? 'It still picks the same tool. Read the arguments, or change the prompt again.'
        : same ? 'All runs now decide alike. If this is right, keep it as a test. Then put the new prompt in your agent.'
          : 'The runs do not agree with each other yet. Make the prompt clearer.'),
      testForm(spanId, [], { example: runs[0] }, active, system));
  } catch (err) {
    if (active()) result.replaceChildren(h('p', { class: 'cf-error', role: 'alert' }, err.message));
  } finally {
    button.disabled = false;
  }
}

/** Loaded when needed, because those pages use this one too. */
async function helpers() {
  const [{ decisionText }, { testForm }] = await Promise.all([import('./attribution.js'), import('./tests.js')]);
  return { decisionText, testForm };
}

function column(label, decisions, text) {
  return h('div', { class: 'cf-col' }, h('div', { class: 'cf-col-label' }, label),
    decisions.map((d) => h('div', { class: 'cf-col-text', tabindex: '0' }, text(d))));
}
