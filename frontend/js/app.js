import * as api from './api.js';
import { attributionReady, loadAttribution, resetAttribution } from './attribution.js';
import { loadCheckDetail, loadChecks, refreshChecks, resetChecks, setCheckAgent } from './checks.js';
import { initParticles, toast } from './components.js';
import { byId, num, show } from './dom.js';
import { loadHealth } from './health.js';
import { getCurrentView, handleRoute, leavePage, register } from './router.js';
import { resetTry } from './try.js';
import { loadTraceDetail, loadTraces, refreshTraces, resetTraces, setTraceAgent } from './traces.js';

const KEY_FORMAT = /^dxr_[\x21-\x7e]+$/;
const REFUSED = {
  401: 'Dexora did not accept that key. It may be mistyped, revoked, or from another server.',
  403: 'That key is not an admin key. Ingest keys can only send traces; this page needs a key with admin scope.',
};

// ── Routes ──
register('#/', 'view-checks', 'checks', () => { loadChecks(); updateHeroStats(); });
register('#/checks/:id', 'view-check', 'checks', (p) => loadCheckDetail(p.id));
register('#/try', 'view-try', 'try', () => {});
register('#/traces', 'view-traces', 'traces', () => loadTraces());
register('#/traces/:id', 'view-detail', 'traces', (p) => loadTraceDetail(p.id));
register('#/attribution/:id', 'view-attribution', 'traces', (p) => loadAttribution(p.id));
register('#/health', 'view-health', 'health', () => loadHealth());
window.addEventListener('hashchange', () => { if (api.getApiKey()) handleRoute(); });

// ── Key screen ──
function lock(message = '') {
  api.forgetApiKey();
  api.disconnectWs();
  leavePage();
  // Leave nothing readable behind for the next person at this browser.
  [resetChecks, resetTraces, resetAttribution, resetTry].forEach((reset) => reset());
  for (const id of ['filter-check-agent', 'filter-trace-agent']) byId(id).value = '';
  document.querySelectorAll('dialog').forEach((d) => d.close());
  document.body.classList.add('locked');
  byId('key-input').value = '';
  showKeyMessage(message);
  byId('key-input').focus();
}

function unlock() {
  document.body.classList.remove('locked');
  showKeyMessage('');
  api.connectWs();
  handleRoute();
}

function showKeyMessage(message) {
  byId('key-message').textContent = message;
  show(byId('key-message'), Boolean(message));
}

byId('key-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const key = byId('key-input').value.trim();
  if (!KEY_FORMAT.test(key)) {
    showKeyMessage('Dexora keys start with "dxr_". Copy the whole key and try again.');
    return;
  }
  const btn = byId('key-submit');
  btn.disabled = true;
  showKeyMessage('');
  api.setApiKey(key);
  try {
    await api.listTraces({ limit: 1 }); // any admin endpoint proves the key
    byId('key-input').value = '';
    unlock();
  } catch (err) {
    // 401 and 403 already went through onAuthError.
    if (!REFUSED[err.status]) {
      api.forgetApiKey();
      showKeyMessage(err.message);
    }
  } finally {
    btn.disabled = false;
  }
});

api.onAuthError((status) => lock(REFUSED[status]));
byId('btn-forget-key').addEventListener('click', () => lock('The key was removed from this browser.'));

/** Older versions accepted ?api_key=. URLs end up in history and logs, so drop it unread. */
function stripKeyFromUrl() {
  const url = new URL(window.location.href);
  if (!url.searchParams.has('api_key')) return false;
  url.searchParams.delete('api_key');
  history.replaceState(null, '', url);
  return true;
}

// ── Events ──
byId('btn-refresh-checks').addEventListener('click', () => loadChecks());
byId('btn-more-checks').addEventListener('click', () => loadChecks({ append: true }));
byId('btn-refresh-traces').addEventListener('click', () => loadTraces());
byId('btn-more-traces').addEventListener('click', () => loadTraces({ append: true }));
byId('btn-back-detail').addEventListener('click', () => history.back());

function bindFilter(formId, inputId, apply) {
  byId(formId).addEventListener('submit', (e) => {
    e.preventDefault();
    apply(byId(inputId).value.trim());
  });
}
bindFilter('check-filter-form', 'filter-check-agent', setCheckAgent);
bindFilter('trace-filter-form', 'filter-trace-agent', setTraceAgent);

api.onWsEvent((msg) => {
  const event = msg?.event;
  if (event === 'trace:new' || event === 'check:ready') {
    if (getCurrentView() === 'view-checks') refreshChecks();
    if (getCurrentView() === 'view-traces') refreshTraces();
  }
  if (event === 'check:ready' && msg.data?.verdict === 'unsupported') {
    toast('An answer has claims its documents do not support', 'warning');
  }
  if (event === 'attribution:ready' && getCurrentView() === 'view-attribution') {
    attributionReady(msg.data?.span_id);
  }
});

function updateHeroStats() {
  api.getHealth()
    .then((health) => { byId('hero-status').textContent = health.status === 'healthy' ? 'Healthy' : 'Degraded'; })
    .catch(() => { byId('hero-status').textContent = 'Offline'; });
  api.listTraces({ limit: 1 })
    .then((data) => { byId('hero-trace-count').textContent = num(data.total).toLocaleString(); })
    .catch(() => {});
}

// ── Boot ──
const keyWasInUrl = stripKeyFromUrl();
if (window.DEXORA_API_BASE) byId('link-docs').href = `${api.API_ORIGIN}/docs`;
if (keyWasInUrl) {
  lock('Keys are no longer accepted in the page address. That address is in your browser history, so replace the key if others use this browser.');
} else if (api.getApiKey()) unlock();
else lock();
initParticles();
