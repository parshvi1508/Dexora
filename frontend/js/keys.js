import * as api from './api.js';
import { confirmDialog, toast } from './components.js';
import { byId, codeBlock, errorState, h, loadingState, str, timeEl } from './dom.js';
import { useKey } from './record.js';
import { stillHere } from './router.js';

const SCOPES = { ingest: 'App: sends runs, reads nothing', admin: 'Person: for you and your coding agent, with your rights' };

/** `created` is a key made just now. It is shown once and kept nowhere. */
export async function loadKeys(created = null) {
  if (created?.scope === 'ingest') useKey(str(created.key));
  const box = byId('keys-content');
  if (!box) return;
  const active = stillHere();
  box.replaceChildren(loadingState('Loading keys...'));
  try {
    const data = await api.listKeys();
    if (!active()) return;
    box.replaceChildren(createForm(data, active), ...(created ? [newKey(created)] : []), table(data, active));
  } catch (err) {
    if (active()) box.replaceChildren(errorState(`Could not load the keys: ${err.message}`, () => loadKeys()));
  }
}

function newKey(created) {
  return h('div', { class: 'notice', role: 'status' },
    h('p', {}, `Key for ${str(created.name)}, team ${str(created.tenant_id)}. Copy it now: it is not shown again.${created.scope === 'ingest' ? ' The code below has it filled in.' : ''}`),
    codeBlock(str(created.key)));
}

function createForm(data, active) {
  const name = h('input', { type: 'text', id: 'key-name', class: 'input-field', maxlength: '128', required: true, autocomplete: 'off', placeholder: 'priya, or support-bot' });
  const scope = h('select', { id: 'key-scope', class: 'input-field' },
    Object.entries(SCOPES).map(([value, label]) => h('option', { value }, label)));
  const team = data.is_operator
    && h('input', { type: 'text', id: 'key-team', class: 'input-field', maxlength: '64', autocomplete: 'off', pattern: '[a-z0-9][a-z0-9_\\-]*', title: 'a-z, 0-9, - and _', placeholder: str(data.tenant_id) });
  const error = h('p', { class: 'cf-error hidden', role: 'alert' });
  const button = h('button', { class: 'btn btn-primary', type: 'submit' }, 'Create key');
  return h('form', {
    class: 'try-form glass-panel',
    onSubmit: async (e) => {
      e.preventDefault();
      button.disabled = true;
      try {
        const body = { name: name.value.trim(), scope: scope.value };
        if (team && team.value.trim()) body.tenant_id = team.value.trim();
        const created = await api.createKey(body);
        if (active()) loadKeys(created);
        else toast(`A key for ${str(created.name)} was created, but you left the page. Revoke it and make a new one.`, 'warning');
      } catch (err) {
        error.textContent = err.message;
        error.classList.remove('hidden');
        button.disabled = false;
      }
    },
  },
  h('label', { for: 'key-name' }, 'Who or what is it for?'), name,
  h('label', { for: 'key-scope' }, 'It can'), scope,
  team && [h('label', { for: 'key-team' }, 'Team (a new name makes a new, separate team)'), team],
  h('div', { class: 'try-actions' }, button), error);
}

function table(data, active) {
  const keys = Array.isArray(data.keys) ? data.keys : [];
  return h('div', { class: 'table-wrap glass-panel' }, h('table', { class: 'data-table data-table-static cards' },
    h('thead', {}, h('tr', {}, ['Name', 'Team', 'Type', 'Last used', ''].map((label) => h('th', {}, label)))),
    h('tbody', {}, keys.map((key) => h('tr', {},
      h('td', { class: 'cell-title' }, key.name),
      h('td', { 'data-label': 'Team' }, key.tenant_id),
      h('td', { 'data-label': 'Type' }, key.scope),
      h('td', { 'data-label': 'Last used' }, key.last_used_at ? timeEl(key.last_used_at) : 'never'),
      h('td', {}, key.revoked_at ? h('span', { class: 'badge badge-muted' }, 'revoked')
        : key.id === data.current_key_id ? h('span', { class: 'badge badge-info' }, 'you')
          : key.name === 'bootstrap' ? 'DEXORA_ADMIN_KEY'
            : h('button', { class: 'btn btn-ghost', type: 'button', onClick: (e) => revoke(key, e.currentTarget, active) }, 'Revoke')))))));
}

async function revoke(key, button, active) {
  const ok = await confirmDialog({
    title: `Revoke the key of ${str(key.name)}?`,
    body: 'It stops working at once and cannot be turned on again. Runs it recorded stay.',
    confirmLabel: 'Revoke key',
  });
  if (!ok) return;
  button.disabled = true;
  try {
    await api.revokeKey(key.id);
    toast('Key revoked', 'success');
    if (active()) loadKeys();
  } catch (err) {
    button.disabled = false;
    toast(`Could not revoke the key: ${err.message}`, 'error');
  }
}
