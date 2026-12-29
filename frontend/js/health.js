import * as api from './api.js';
import { byId, h, loadingState, num, str } from './dom.js';
import { stillHere } from './router.js';

function card(label, value, tone = '') {
  return h('div', { class: 'health-card' },
    h('div', { class: 'health-label' }, label),
    h('div', { class: `health-value ${tone}` }, value));
}

export async function loadHealth() {
  const active = stillHere();
  const cards = byId('health-cards');
  const metricsBox = byId('metrics-table-wrap');
  cards.replaceChildren(loadingState());
  metricsBox.replaceChildren();

  let health;
  try {
    health = await api.getHealth();
  } catch (err) {
    if (active()) cards.replaceChildren(card('Status', 'UNREACHABLE', 'down'), h('p', { class: 'cf-error' }, err.message));
    return;
  }
  if (!active()) return;

  const upper = (value) => str(value).toUpperCase() || 'UNKNOWN';
  cards.replaceChildren(
    card('Status', upper(health.status), health.status === 'healthy' ? 'up' : 'degraded'),
    card('Database', upper(health.database), health.database === 'up' ? 'up' : 'down'),
    card('Redis (optional)', upper(health.redis), health.redis === 'down' ? 'degraded' : 'up'),
    card('Active tasks', num(health.active_tasks)));

  try {
    const metrics = await api.getMetrics();
    if (!active()) return;
    const rows = Object.entries(metrics || {});
    metricsBox.replaceChildren(rows.length ? metricsTable(rows) : h('p', { class: 'empty-hint' }, 'No metrics collected yet.'));
  } catch (err) {
    if (active()) metricsBox.replaceChildren(h('p', { class: 'cf-error' }, `Could not load metrics: ${err.message}`));
  }
}

function metricsTable(rows) {
  const columns = [['count', 'Requests'], ['p50_ms', 'P50 (ms)'], ['p99_ms', 'P99 (ms)'], ['avg_ms', 'Avg (ms)']];
  return h('table', { class: 'data-table data-table-static' },
    h('thead', {}, h('tr', {}, h('th', {}, 'Endpoint'), columns.map(([, label]) => h('th', {}, label)))),
    h('tbody', {}, rows.map(([path, m]) => h('tr', {},
      h('td', { class: 'mono' }, path),
      columns.map(([key]) => h('td', { class: 'mono' }, m?.[key]))))));
}
