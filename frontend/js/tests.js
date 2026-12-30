import * as api from './api.js';
import { confirmDialog, toast } from './components.js';
import { byId, codeBlock, errorState, h, loadingState, num, str, timeEl } from './dom.js';
import { stillHere } from './router.js';

const list = (value) => (Array.isArray(value) ? value : []);

export function resetTests() {
  byId('tests-content').replaceChildren();
}

export async function loadTests() {
  const box = byId('tests-content');
  const active = stillHere();
  box.replaceChildren(loadingState('Loading tests...'));
  try {
    const tests = list((await api.listTests()).tests);
    if (!active()) return;
    box.replaceChildren(...(tests.length
      ? [...tests.map((t) => card(t, active)), api.getWorkspace()?.kind === 'guest' ? '' : ciHelp()]
      : [h('div', { class: 'empty-state' },
        h('p', {}, 'No tests yet.'),
        h('p', { class: 'empty-hint' }, 'Open a run, ask Why? on a step, fix the prompt, and keep the right decision as a test.'))]));
  } catch (err) {
    if (active()) box.replaceChildren(errorState(`Could not load the tests: ${err.message}`, loadTests));
  }
}

function expected(expect) {
  const rules = [];
  if (Array.isArray(expect?.tools)) rules.push(expect.tools.length ? `calls ${expect.tools.map(str).join(', ')}` : 'calls no tool');
  for (const [name, value] of Object.entries(expect?.args || {})) rules.push(`gives ${name}: ${str(value)}`);
  if (expect?.must_contain) rules.push(`contains "${str(expect.must_contain)}"`);
  if (expect?.must_not_contain) rules.push(`does not contain "${str(expect.must_not_contain)}"`);
  return `Right when the answer ${rules.join(' and ')}.`;
}

function outcome(result, when) {
  if (!result) return h('p', { class: 'why-meta' }, 'Not run yet.');
  return h('div', {},
    h('p', {}, h('span', { class: `badge ${result.passed ? 'badge-success' : 'badge-error'}` }, result.passed ? 'passed' : 'failed'),
      ` ${num(result.right)} of ${list(result.runs).length} runs right `, when ? timeEl(when) : ''),
    list(result.runs).filter((r) => r.problem).map((r) => h('p', { class: 'cf-error wrap' }, str(r.problem))));
}

function card(test, active) {
  const box = h('div', { 'aria-live': 'polite' }, outcome(test.last_result, test.last_run_at));
  return h('article', { class: 'why-part' },
    h('h2', { class: 'why-heading wrap' }, test.name),
    h('p', { class: 'wrap' }, expected(test.expect)),
    list(test.removed).length > 0 && h('details', {}, h('summary', {}, 'Left out of the prompt'),
      list(test.removed).map((text) => h('blockquote', { class: 'wrap' }, text))),
    h('p', { class: 'why-meta' }, `Model: ${str(test.model)}. One run of this test makes 3 model calls.`),
    box,
    h('div', { class: 'try-actions' },
      h('button', { class: 'btn btn-secondary', type: 'button', onClick: (e) => run(test, box, e.currentTarget, active) }, 'Run test'),
      h('button', { class: 'btn btn-ghost', type: 'button', onClick: (e) => remove(test, e.currentTarget, active) }, 'Delete')));
}

async function run(test, box, button, active) {
  button.disabled = true;
  box.replaceChildren(h('div', { class: 'cf-status', role: 'status' }, h('div', { class: 'spinner-sm' }), 'Repeating the call 3 times...'));
  try {
    const result = await api.runTest(test.id);
    if (active()) box.replaceChildren(outcome(result, new Date().toISOString()));
  } catch (err) {
    if (active()) box.replaceChildren(h('p', { class: 'cf-error', role: 'alert' }, err.message));
  } finally {
    button.disabled = false;
  }
}

async function remove(test, button, active) {
  const ok = await confirmDialog({ title: `Delete the test ${str(test.name)}?`, body: 'This cannot be undone.', confirmLabel: 'Delete test' });
  if (!ok) return;
  button.disabled = true;
  try {
    await api.deleteTest(test.id);
    if (active()) loadTests();
  } catch (err) {
    button.disabled = false;
    toast(`Could not delete the test: ${err.message}`, 'error');
  }
}

function ciHelp() {
  return h('section', { class: 'attr-panel' }, h('h2', {}, 'Run them in CI'),
    h('p', {}, 'The command fails when a decision is wrong again. With --system it tries a new system prompt first.'),
    codeBlock(`pip install dexora\nexport DEXORA_ENDPOINT=${api.API_ORIGIN}\nexport DEXORA_ADMIN_KEY=dxr_YOUR_KEY\ndexora test --system prompt.txt`));
}

/** Offered under a cause: save the step without it, and what the right decision is. */
export function testForm(spanId, causes, result, active, system = null) {
  const prefix = system ? 'fix' : 'test'; // both forms can be on the page
  const tools = list(result?.example?.tools).map(str);
  const args = list(result?.changes).filter((c) => c.to !== null && typeof c.to !== 'object').map((c, n) => ({
    name: str(c.argument),
    input: h('input', { type: 'text', id: `${prefix}-arg-${n}`, class: 'input-field', maxlength: '500', autocomplete: 'off', value: String(c.to) }),
  }));
  const name = h('input', { type: 'text', id: `${prefix}-name`, class: 'input-field', maxlength: '200', required: true, autocomplete: 'off', value: tools.length ? `Must call ${tools.join(', ')}` : '' });
  const right = h('input', { type: 'text', id: `${prefix}-right`, class: 'input-field', maxlength: '500', required: true, autocomplete: 'off', value: tools.join(', ') });
  const error = h('p', { class: 'cf-error hidden', role: 'alert' });
  const button = h('button', { class: 'btn btn-secondary', type: 'submit' }, 'Save test');
  const box = h('details', { class: 'why-rest why-test' }, h('summary', {}, system ? 'Keep your new prompt as a test' : 'Keep this as a test'),
    h('form', {
      class: 'try-form',
      onSubmit: async (e) => {
        e.preventDefault();
        button.disabled = true;
        const wanted = right.value.trim();
        const body = { span_id: spanId, name: name.value.trim(), remove_parts: causes.map((p) => p.index) };
        if (system) body.system = system;
        if (tools.length) body.expect_tools = wanted.split(',').map((t) => t.trim()).filter(Boolean);
        else body.must_contain = wanted;
        const typed = args.map((a) => [a.name, a.input.value.trim()]).filter(([, value]) => value);
        if (typed.length) body.expect_args = Object.fromEntries(typed);
        try {
          await api.createTest(body);
          if (active()) box.replaceWith(h('p', { class: 'notice', role: 'status' }, 'Saved. ', h('a', { href: '#/tests' }, 'Open Tests'), ' to run it.'));
        } catch (err) {
          error.textContent = err.message;
          error.classList.remove('hidden');
          button.disabled = false;
        }
      },
    },
    h('p', {}, system ? 'Saves this step with your new prompt. The test fails when the decision is not the right one.'
      : 'Saves this step with your question but without the instructions, memories or documents that caused it. The test fails when the decision is not the right one.'),
    h('label', { for: name.id }, 'Name'), name,
    h('label', { for: right.id }, tools.length ? 'The right tool (several: separate with commas)' : 'The right answer contains'), right,
    args.map((a) => [h('label', { for: a.input.id }, `The right ${a.name} (empty: any)`), a.input]),
    h('div', { class: 'try-actions' }, button), error));
  return box;
}
