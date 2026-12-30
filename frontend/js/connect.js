import * as api from './api.js';
import { confirmDialog, toast } from './components.js';
import { byId, codeBlock, h, num, saveJson, str } from './dom.js';
import { loadKeys } from './keys.js';
import { mountPeople } from './people.js';
import { recordSteps, resetRecord } from './record.js';
import { stillHere } from './router.js';

export function resetConnect() {
  byId('connect-content').replaceChildren();
  resetRecord();
}

/** Everything that links Dexora with the outside: model key, app keys, Langfuse, coding agents. */
export function loadConnect() {
  const box = byId('connect-content');
  const active = stillHere();
  const space = api.getWorkspace() || {};
  if (space.kind === 'guest') {
    box.replaceChildren(h('div', { class: 'empty-state' },
      h('p', {}, 'The demo has no keys. Sign in with GitHub to connect your own agent.')));
    return;
  }
  const people = h('div', { class: 'stack' });
  if (space.role === 'viewer') {
    box.replaceChildren(h('p', { class: 'notice' }, 'You can read this workspace, but not change it. Its owner can give you another role.'),
      section('People', people));
    mountPeople(people);
    return;
  }
  const owner = space.role === 'owner';
  const failures = h('div', {});
  box.replaceChildren(
    section('How it works',
      h('p', {}, 'Your agent is your own program. It keeps running where it runs now, and sends Dexora a copy of each step. Three steps:'),
      h('ol', {}, ['Make a key for your app', 'Add a few lines to your agent and run it', 'Open Runs and ask Why? on a step'].map((t) => h('li', {}, t)))),
    section('1. Make a key for your app', h('div', { id: 'keys-content' })),
    section('2. Record your agent', recordSteps()),
    section('3. Ask Why?',
      owner ? modelKey(space, active) : h('p', {}, space.model_key ? 'The owner saved a model key. Why? uses it.' : 'Why? needs a model key. Ask the owner of this workspace to add one.'),
      h('a', { class: 'btn btn-primary', href: '#/' }, 'Open Runs')),
    section('Failed runs', failures),
    ...(space.kind === 'github' ? [section('People', people)] : []),
    h('details', { class: 'attr-panel' }, h('summary', {}, 'Import runs from Langfuse'), langfuse(active)),
    section('Or let your coding agent do it (MCP)',
      h('p', {}, 'Claude Code, Cursor and others can find the cause, change your prompt and test the change, without this page. Once your agent is recorded, make a key of type Person, run pip install "dexora[mcp]", and add this to your MCP client:'),
      codeBlock(JSON.stringify({ mcpServers: { dexora: { command: 'dexora', args: ['mcp'], env: { DEXORA_ENDPOINT: api.API_ORIGIN, DEXORA_ADMIN_KEY: 'dxr_YOUR_KEY' } } } }, null, 2)),
      h('p', {}, 'Then ask it:'),
      codeBlock('Look at the last run of my agent in Dexora. It chose the wrong tool. Find out why, fix the prompt, and prove the fix with a test.')),
    h('details', { class: 'attr-panel' }, h('summary', {}, 'Attention scores from a GPU notebook'), notebook()),
    ...(space.kind === 'github' && owner ? [h('details', { class: 'attr-panel' }, h('summary', {}, 'Delete this workspace'),
      h('p', {}, `This is the workspace of ${str(space.login)}. The people in it and the person who runs this server can read it.`),
      h('button', { class: 'btn btn-danger', type: 'button', onClick: removeAll }, 'Delete workspace'))] : []));
  loadKeys();
  mountPeople(people, failures);
}

/** Steps go out and scores come back as files, because the notebook runs on another machine. */
function notebook() {
  const result = h('p', { 'aria-live': 'polite' });
  const file = h('input', { type: 'file', id: 'scores-file', accept: 'application/json,.json', class: 'input-field' });
  const run = async (button, call) => {
    button.disabled = true;
    result.textContent = '';
    try { result.textContent = await call(); } catch (err) { result.textContent = err.message; } finally { button.disabled = false; }
  };
  return h('div', { class: 'stack' },
    h('p', {}, 'Another view than Why?: where a small open model looks when it reads your prompt. It does not show a cause. Download the steps, run ',
      h('a', { href: 'https://github.com/parshvi1508/Dexora/blob/master/notebooks/kaggle_attention_extraction.ipynb', rel: 'noopener', target: '_blank' }, 'the notebook'), ' on Kaggle, and upload its result.'),
    h('button', { class: 'btn btn-secondary', type: 'button', onClick: (e) => run(e.currentTarget, async () => {
      const data = await api.exportSteps();
      if (!num(data.count)) return 'Every step has an explanation already.';
      saveJson('exported_traces.json', data);
      return `${num(data.count)} steps saved. They contain your prompts.`;
    }) }, 'Download steps'),
    h('label', { for: 'scores-file' }, 'Result of the notebook'), file,
    h('button', { class: 'btn btn-secondary', type: 'button', onClick: (e) => run(e.currentTarget, async () => {
      if (!file.files[0]) return 'Choose a file first.';
      let body;
      try { body = JSON.parse(await file.files[0].text()); } catch { return 'This file is not JSON.'; }
      const done = await api.importScores(body);
      return `${num(done.imported)} imported, ${num(done.skipped)} skipped.`;
    }) }, 'Upload scores'), result);
}

function section(title, ...children) {
  return h('section', { class: 'attr-panel' }, h('h2', {}, title), children);
}

async function refresh(active) {
  await api.loadSession();
  if (active()) loadConnect();
}

function modelKey(space, active) {
  const own = space.model_key;
  if (!space.can_store_model_key) {
    return h('p', {}, 'Why? uses the model endpoint of this server. To store a key per team, its operator sets SECRET_KEY.');
  }
  const provider = h('select', { id: 'model-provider', class: 'input-field' },
    api.getProviders().map((p) => h('option', { value: p.id, selected: p.id === own?.provider }, p.name)));
  const key = h('input', { type: 'password', id: 'model-key', class: 'input-field', required: true, minlength: '8', maxlength: '512', autocomplete: 'off', spellcheck: 'false' });
  const error = h('p', { class: 'cf-error hidden', role: 'alert' });
  const button = h('button', { class: 'btn btn-primary', type: 'submit' }, own ? 'Replace key' : 'Save key');
  return h('div', {},
    h('p', {}, 'Why? repeats the call on the model your agent used, so choose the provider your agent uses. The calls are billed to this key. It is stored encrypted and never shown again.'),
    own && h('p', { role: 'status' }, h('span', { class: 'badge badge-success' }, 'saved'), ` ${str(own.provider)} key ending in ${str(own.key_hint)}`),
    !own && space.kind === 'team' && h('p', { class: 'why-meta' }, 'Without one, the model endpoint of this server is used.'),
    h('form', {
      class: 'try-form',
      onSubmit: async (e) => {
        e.preventDefault();
        button.disabled = true;
        try {
          await api.saveModelKey({ provider: provider.value, key: key.value.trim() });
          toast('Model key saved', 'success');
          await refresh(active);
        } catch (err) {
          error.textContent = err.message;
          error.classList.remove('hidden');
          button.disabled = false;
        }
      },
    },
    h('label', { for: 'model-provider' }, 'Provider'), provider,
    h('label', { for: 'model-key' }, 'API key'), key,
    h('div', { class: 'try-actions' }, button,
      own && h('button', {
        class: 'btn btn-ghost', type: 'button',
        onClick: async (e) => {
          e.currentTarget.disabled = true;
          try { await api.removeModelKey(); await refresh(active); } catch (err) { toast(err.message, 'error'); }
        },
      }, 'Remove key')), error));
}

function langfuse(active) {
  const url = h('select', { id: 'lf-url', class: 'input-field' });
  const pub = h('input', { type: 'text', id: 'lf-public', class: 'input-field', required: true, maxlength: '200', autocomplete: 'off', placeholder: 'pk-lf-...' });
  const secret = h('input', { type: 'password', id: 'lf-secret', class: 'input-field', required: true, maxlength: '200', autocomplete: 'off', placeholder: 'sk-lf-...' });
  const count = h('input', { type: 'number', id: 'lf-count', class: 'input-field', min: '1', max: '20', value: '10', required: true });
  const result = h('div', { 'aria-live': 'polite' });
  const button = h('button', { class: 'btn btn-primary', type: 'submit' }, 'Import runs');
  api.getImportOptions().then((data) => {
    if (active()) url.replaceChildren(...(data.urls || []).map((u) => h('option', { value: u }, u)));
  }).catch(() => {});
  return h('div', {},
    h('p', {}, 'Keep Langfuse and use Dexora for the Why?. This copies your latest runs. The two keys are used once and not stored.'),
    h('form', {
      class: 'try-form',
      onSubmit: async (e) => {
        e.preventDefault();
        button.disabled = true;
        result.replaceChildren(h('div', { class: 'cf-status', role: 'status' }, h('div', { class: 'spinner-sm' }), 'Reading runs. This can take a minute...'));
        try {
          const done = await api.importLangfuse({ url: url.value, public_key: pub.value.trim(), secret_key: secret.value.trim(), limit: Number(count.value) });
          if (!active()) return;
          secret.value = '';
          result.replaceChildren(h('div', { class: 'notice', role: 'status' },
            h('p', {}, `${num(done.imported)} imported, ${num(done.already_here)} were here already, ${num(done.skipped)} skipped. Why? can explain ${num(done.can_be_explained)} of the new ones.`),
            done.problem && h('p', { class: 'cf-error' }, done.problem),
            h('a', { href: '#/' }, 'Open runs')));
        } catch (err) {
          if (active()) result.replaceChildren(h('p', { class: 'cf-error', role: 'alert' }, err.message));
        } finally {
          button.disabled = false;
        }
      },
    },
    h('label', { for: 'lf-url' }, 'Langfuse region'), url,
    h('label', { for: 'lf-public' }, 'Public key'), pub,
    h('label', { for: 'lf-secret' }, 'Secret key'), secret,
    h('label', { for: 'lf-count' }, 'How many of the latest runs (20 at most)'), count,
    h('div', { class: 'try-actions' }, button)), result);
}

async function removeAll() {
  const ok = await confirmDialog({
    title: 'Delete your workspace?',
    body: 'All runs, explanations, tests and keys in it are deleted for good. Apps that use its keys stop recording.',
    confirmLabel: 'Delete everything',
  });
  if (!ok) return;
  try {
    await api.deleteWorkspace();
    window.location.reload();
  } catch (err) {
    toast(`Could not delete the workspace: ${err.message}`, 'error');
  }
}
