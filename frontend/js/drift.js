import * as api from './api.js';
import { byId, errorState, h, loadingState, num, pick, str, timeEl } from './dom.js';
import { stillHere } from './router.js';

const SIGNALS = {
  tools: 'Tools it calls',
  causes: 'What decides its steps',
};
const KINDS = {
  prompt: 'Instructions', question: 'Question', retrieved: 'Retrieved text',
  tool_result: 'Tool results', history: 'Earlier messages',
};

export function resetDrift() {
  byId('drift-content').replaceChildren();
}

export async function loadDrift() {
  const box = byId('drift-content');
  const active = stillHere();
  box.replaceChildren(loadingState('Loading agents...'));
  try {
    const data = await api.listAgents();
    if (!active()) return;
    const agents = Array.isArray(data.agents) ? data.agents : [];
    box.replaceChildren(agents.length
      ? h('div', {}, agents.map((a) => agentCard(a, num(data.baseline_runs, 20), active)))
      : h('div', { class: 'empty-state' }, h('p', {}, 'No agents yet.')));
  } catch (err) {
    if (active()) box.replaceChildren(errorState(`Could not load the agents: ${err.message}`, loadDrift));
  }
}

function agentCard(agent, needed, active) {
  const body = h('div', {});
  const badge = agent.is_drifting ? ['badge-warning', 'Changed']
    : agent.has_baseline ? ['badge-success', 'Has a baseline'] : ['badge-muted', 'No baseline'];
  const card = h('section', { class: 'attr-panel drift-card' },
    h('div', { class: 'check-row-head' },
      h('h2', {}, agent.agent_name),
      h('span', { class: `badge ${badge[0]}` }, badge[1]),
      h('span', { class: 'why-meta' }, `${num(agent.runs).toLocaleString()} runs, ${num(agent.failed).toLocaleString()} failed, last `),
      timeEl(agent.last_run)),
    body);
  if (agent.has_baseline) showStatus(agent.agent_name, body, needed, active);
  else {
    body.replaceChildren(
      h('p', { class: 'why-meta' }, `A baseline is what is normal for this agent. Dexora then compares new runs with it. It needs ${needed} finished runs.`),
      baselineButton(agent.agent_name, needed, body, active, 'Use the latest runs as baseline'));
  }
  return card;
}

function baselineButton(name, needed, body, active, label) {
  return h('button', {
    class: 'btn btn-secondary', type: 'button',
    onClick: async (e) => {
      const button = e.currentTarget;
      button.disabled = true;
      body.querySelector('.cf-error')?.remove();
      try {
        await api.setBaseline(name);
        if (active()) loadDrift();
      } catch (err) {
        button.disabled = false;
        if (active()) button.after(h('p', { class: 'cf-error', role: 'alert' }, err.message));
      }
    },
  }, label);
}

async function showStatus(name, body, needed, active) {
  body.replaceChildren(loadingState('Comparing...'));
  try {
    const status = await api.getDrift(name);
    if (!active()) return;
    body.replaceChildren(
      ...(Array.isArray(status.signals) ? status.signals : []).map(signal),
      h('p', { class: 'why-meta' }, 'Baseline from ', timeEl(status.baseline_at), `, ${num(status.baseline_runs)} runs.`),
      baselineButton(name, needed, body, active, 'Use the latest runs as new baseline'));
  } catch (err) {
    if (active()) body.replaceChildren(errorState(err.message, () => showStatus(name, body, needed, active)));
  }
}

function shares(distribution) {
  const entries = Object.entries(distribution || {}).map(([k, v]) => [k, num(v)]);
  const total = entries.reduce((sum, [, v]) => sum + v, 0) || 1;
  return new Map(entries.map(([k, v]) => [k, v / total]));
}

function signal(s) {
  const before = shares(s.baseline);
  const now = shares(s.current);
  const measured = typeof s.kl_divergence === 'number';
  const names = [...new Set([...before.keys(), ...now.keys()])]
    .sort((a, b) => (before.get(b) || 0) - (before.get(a) || 0)).slice(0, 12);
  const bar = (share, cls) => h('div', { class: 'bar-track' },
    h('div', { class: `drift-fill ${cls}`, style: { width: `${share * 100}%` } }));
  const percent = (share) => `${Math.round(share * 100)}%`;
  return h('div', { class: 'drift-signal' },
    h('h3', {}, pick(SIGNALS, s.signal, str(s.signal)), ' ',
      !measured ? h('span', { class: 'badge badge-muted' }, `${num(s.current_runs)} of ${num(s.runs_needed)} new runs`)
        : s.drifting ? h('span', { class: 'badge badge-warning' }, 'Changed')
          : h('span', { class: 'badge badge-success' }, 'As before')),
    measured && h('div', { class: 'drift-rows' },
      h('span', {}), h('span', { class: 'drift-head' }, 'Baseline'), h('span', { class: 'drift-head' }, 'Latest runs'),
      names.map((n) => [
        h('span', { class: 'drift-name', title: n }, s.signal === 'causes' ? pick(KINDS, n, n) : n),
        h('div', { class: 'drift-cell' }, bar(before.get(n) || 0, 'drift-fill-before'), h('span', {}, percent(before.get(n) || 0))),
        h('div', { class: 'drift-cell' }, bar(now.get(n) || 0, 'drift-fill-now'), h('span', {}, percent(now.get(n) || 0))),
      ])));
}
