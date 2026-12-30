import * as api from './api.js';
import { confirmDialog, toast } from './components.js';
import { byId, codeBlock, h, num, str } from './dom.js';
import { loadKeys } from './keys.js';
import { stillHere } from './router.js';

export function resetConnect() {
  byId('connect-content').replaceChildren();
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
  box.replaceChildren(
    section('1. Your model key', modelKey(space, active)),
    section('2. Record your agent',
      h('p', {}, 'Give every person and every app its own key, so that you can remove one without the others.'),
      h('div', { id: 'keys-content' }),
      h('p', {}, 'Then add this to your LangChain or LangGraph agent:'),
      codeBlock(`pip install "dexora[langchain]"`),
      codeBlock(`from dexora import init
from dexora.sdk.adapters.langchain import DexoraCallbackHandler

init(endpoint="${api.API_ORIGIN}", api_key="dxr_YOUR_APP_KEY", agent_name="myagent")

agent.invoke(inputs, config={"callbacks": [DexoraCallbackHandler()]})`)),
    section('Or import runs from Langfuse', langfuse(active)),
    section('Ask from a coding agent (MCP)',
      h('p', {}, 'Create a key of type Person, run pip install "dexora[mcp]", and add this to your MCP client:'),
      codeBlock(JSON.stringify({ mcpServers: { dexora: { command: 'dexora', args: ['mcp'], env: { DEXORA_ENDPOINT: api.API_ORIGIN, DEXORA_ADMIN_KEY: 'dxr_YOUR_KEY' } } } }, null, 2))),
    space.kind === 'github' ? section('Your workspace',
      h('p', {}, `Signed in as ${str(space.login)}. Only you can see this workspace, and the person who runs this server.`),
      h('button', { class: 'btn btn-danger', type: 'button', onClick: removeAll }, 'Delete workspace')) : '');
  loadKeys();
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
