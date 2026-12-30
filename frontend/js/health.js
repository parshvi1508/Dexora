import * as api from './api.js';
import { toast } from './components.js';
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
  byId('failed-jobs').replaceChildren();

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
    const stats = await api.getObservability();
    if (!active()) return;
    cards.append(
      card('Traces per minute', num(stats?.ingestion?.traces_per_minute)),
      card('Failed jobs waiting', stats?.dlq_depth ?? '—', stats?.dlq_depth ? 'degraded' : ''));
    if (stats?.dlq_depth) failedJobs(byId('failed-jobs'), active);
    const rows = Object.entries(stats?.request_latency || {});
    metricsBox.replaceChildren(rows.length ? metricsTable(rows) : h('p', { class: 'empty-hint' }, 'No metrics collected yet.'));
  } catch (err) {
    if (!active()) return;
    metricsBox.replaceChildren(err.status === 403
      ? h('p', { class: 'empty-hint' }, 'Server metrics are visible to the server operator only.')
      : h('p', { class: 'cf-error' }, `Could not load metrics: ${err.message}`));
  }
}

/** Runs that could not be handed to Why?, with a button to try them again. */
async function failedJobs(box, active) {
  let data;
  try { data = await api.listFailedJobs(); } catch { return; }
  if (!active()) return;
  const tasks = Array.isArray(data.tasks) ? data.tasks : [];
  const button = h('button', { class: 'btn btn-secondary', type: 'button', onClick: async () => {
    button.disabled = true;
    try {
      const done = await api.retryFailedJobs();
      toast(`${num(done.retried)} tried again, ${num(done.failed)} failed again`, done.failed ? 'warning' : 'success');
      if (active()) loadHealth();
    } catch (err) {
      button.disabled = false;
      toast(err.message, 'error');
    }
  } }, 'Try them again');
  box.replaceChildren(h('section', { class: 'metrics-section glass-panel' }, h('h2', {}, `Failed jobs (${num(data.total)})`),
    h('ul', {}, tasks.slice(0, 20).map((t) => h('li', { class: 'wrap' }, str(t?.last_attempt_at), ' ', str(t?.error)))), button));
}

function metricsTable(rows) {
  const columns = [['count', 'Requests'], ['p50_ms', 'P50 (ms)'], ['p99_ms', 'P99 (ms)'], ['avg_ms', 'Avg (ms)']];
  return h('table', { class: 'data-table data-table-static' },
    h('thead', {}, h('tr', {}, h('th', {}, 'Endpoint'), columns.map(([, label]) => h('th', {}, label)))),
    h('tbody', {}, rows.map(([path, m]) => h('tr', {},
      h('td', { class: 'mono' }, path),
      columns.map(([key]) => h('td', { class: 'mono' }, m?.[key]))))));
}
