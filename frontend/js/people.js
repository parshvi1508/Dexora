import * as api from './api.js';
import { confirmDialog, toast } from './components.js';
import { byId, codeBlock, h, loadingState, str, timeEl } from './dom.js';
import { stillHere } from './router.js';

const ROLES = {
  owner: 'Owner: everything, also people and the model key',
  member: 'Member: runs, Why?, tests and keys',
  viewer: 'Viewer: reads only',
};
const INVITE = 'dexora_invite';

/** People of the workspace, invites and the setting for failed runs. */
export async function mountPeople(peopleBox, settingBox) {
  const active = stillHere();
  peopleBox.replaceChildren(loadingState('Loading people...'));
  try {
    const data = await api.getWorkspaceInfo();
    if (!active()) return;
    peopleBox.replaceChildren(...peopleView(data, () => { if (active()) mountPeople(peopleBox, settingBox); }));
    settingBox?.replaceChildren(setting(data));
  } catch (err) {
    if (active()) peopleBox.replaceChildren(h('p', { class: 'cf-error', role: 'alert' }, err.message));
  }
}

function peopleView(data, reload) {
  const owner = data.role === 'owner';
  const people = Array.isArray(data.people) ? data.people : [];
  const act = async (button, call, done) => {
    button.disabled = true;
    try {
      await call();
      if (done) toast(done, 'success');
      reload();
    } catch (err) {
      button.disabled = false;
      toast(err.message, 'error');
    }
  };
  const rows = people.map((p) => {
    const me = p.id === data.user_id;
    const role = owner && p.role !== 'owner'
      ? h('select', {
        class: 'input-field', 'aria-label': `Role of ${str(p.login)}`,
        onChange: (e) => act(e.currentTarget, () => api.setRole(p.id, e.currentTarget.value), 'Role changed'),
      }, ['member', 'viewer'].map((r) => h('option', { value: r, selected: r === p.role }, r)))
      : str(p.role);
    const canRemove = p.role !== 'owner' && (owner || me);
    return h('tr', {},
      h('td', { class: 'cell-title' }, str(p.login), me ? ' (you)' : ''),
      h('td', {}, role),
      h('td', { 'data-label': 'Joined' }, timeEl(p.joined_at)),
      h('td', {}, canRemove && h('button', {
        class: 'btn btn-ghost', type: 'button',
        onClick: async (e) => {
          const button = e.currentTarget;
          const ok = await confirmDialog({
            title: me ? 'Leave this workspace?' : `Remove ${str(p.login)}?`,
            body: me ? 'You need a new invite to come back. Personal keys you made here stop working.'
              : 'They lose access at once, and their personal keys stop working. Runs and app keys stay.',
            confirmLabel: me ? 'Leave' : 'Remove',
          });
          if (!ok) return;
          if (!me) { act(button, () => api.removePerson(p.id), 'Removed'); return; }
          try {
            await api.removePerson(p.id);
            window.location.assign(window.location.pathname);
          } catch (err) { toast(err.message, 'error'); }
        },
      }, me ? 'Leave' : 'Remove')));
  });
  return [
    h('ul', { class: 'why-meta' }, Object.values(ROLES).map((text) => h('li', {}, text))),
    h('div', { class: 'table-wrap' }, h('table', { class: 'data-table data-table-static cards' },
      h('thead', {}, h('tr', {}, ['Person', 'Role', 'Joined', ''].map((t) => h('th', {}, t)))), h('tbody', {}, rows))),
    ...(data.can_invite ? [inviteForm(reload)] : []),
    ...(data.invites || []).map((i) => h('p', { class: 'why-meta' }, `Open invite for a ${str(i.role)}, until ${new Date(i.expires_at).toLocaleDateString()} `,
      h('button', { class: 'btn btn-ghost', type: 'button', onClick: (e) => act(e.currentTarget, () => api.withdrawInvite(i.id), 'Invite withdrawn') }, 'Withdraw'))),
  ];
}

function inviteForm(reload) {
  const role = h('select', { id: 'invite-role', class: 'input-field' }, ['member', 'viewer'].map((r) => h('option', { value: r }, r)));
  const result = h('div', { 'aria-live': 'polite' });
  return h('div', {}, h('form', {
    class: 'inline-form',
    onSubmit: async (e) => {
      e.preventDefault();
      const button = e.submitter;
      if (button) button.disabled = true;
      try {
        const made = await api.createInvite(role.value);
        const link = `${window.location.origin}${window.location.pathname}#/join/${made.token}`;
        result.replaceChildren(h('div', { class: 'notice', role: 'status' },
          h('p', {}, `Send this link to one person. It works once, for ${str(made.days)} days, and is not shown again. Whoever has it can join.`),
          codeBlock(link),
          h('button', { class: 'btn btn-ghost', type: 'button', onClick: reload }, 'Done')));
      } catch (err) {
        result.replaceChildren(h('p', { class: 'cf-error', role: 'alert' }, err.message));
      } finally {
        if (button) button.disabled = false;
      }
    },
  }, h('label', { for: 'invite-role' }, 'Invite a'), role, h('button', { class: 'btn btn-primary', type: 'submit' }, 'Make invite link')), result);
}

function setting(data) {
  const error = h('p', { class: 'cf-error hidden', role: 'alert' });
  const box = h('input', {
    type: 'checkbox', checked: data.explain_failures === true, disabled: data.role !== 'owner',
    onChange: async (e) => {
      const input = e.currentTarget;
      input.disabled = true;
      error.classList.add('hidden');
      try {
        await api.setExplainFailures(input.checked);
      } catch (err) {
        input.checked = !input.checked;
        error.textContent = err.message;
        error.classList.remove('hidden');
      } finally {
        input.disabled = false;
      }
    },
  });
  return h('div', {},
    h('label', { class: 'check-inline' }, box, 'Explain failed runs without a click'),
    h('p', { class: 'why-meta' }, 'Off by default, because every explanation calls your model 15 times or more. It explains the last model step of a failed run, within your daily limit.'),
    error);
}

// ── Invite links ──
/** Take an invite out of the address. It waits in this tab while its reader signs in. */
export function takeInvite() {
  const token = /^#\/join\/([\w-]{20,100})$/.exec(window.location.hash)?.[1];
  if (!token) return false;
  try { sessionStorage.setItem(INVITE, token); } catch { /* storage is blocked: the link has to be opened again */ }
  history.replaceState(null, '', `${window.location.pathname}#/`);
  return true;
}

export function waitingInvite() {
  try { return sessionStorage.getItem(INVITE) || ''; } catch { return ''; }
}

/** Ask before joining: a link from a stranger must not move anyone into their workspace. */
export async function offerInvite() {
  const token = waitingInvite();
  if (!token) return;
  sessionStorage.removeItem(INVITE);
  const ok = await confirmDialog({
    title: 'Join a shared workspace?',
    body: 'You were sent an invite. Everyone in that workspace sees what you record there. Join only if you know who sent it. Your own workspace stays.',
    confirmLabel: 'Join',
  });
  if (!ok) return;
  try {
    await api.joinWorkspace(token);
    window.location.reload();
  } catch (err) {
    toast(err.message, 'error');
  }
}

/** Choose between the workspaces of this person, in the top bar. */
export function showSwitcher() {
  const space = api.getWorkspace() || {};
  const all = Array.isArray(space.others) ? space.others : [];
  const box = byId('workspace-switch');
  if (all.length < 2) { box.replaceChildren(); return; }
  box.replaceChildren(h('select', {
    class: 'input-field', 'aria-label': 'Workspace',
    onChange: async (e) => {
      const select = e.currentTarget;
      select.disabled = true;
      try {
        await api.switchWorkspace(select.value);
        window.location.assign(window.location.pathname);
      } catch (err) {
        select.disabled = false;
        select.value = space.tenant_id;
        toast(err.message, 'error');
      }
    },
  }, all.map((w) => h('option', { value: w.tenant_id, selected: w.tenant_id === space.tenant_id },
    w.role === 'owner' ? 'My workspace' : `${str(w.owner) || str(w.tenant_id)} (${str(w.role)})`))));
}
