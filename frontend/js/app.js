import * as api from './api.js';
import { attributionReady, loadAttribution, onDemo, resetAttribution } from './attribution.js';
import { loadCheckDetail, loadChecks, refreshChecks, resetChecks, setCheckAgent } from './checks.js';
import { initParticles, toast } from './components.js';
import { byId, num, pick, show } from './dom.js';
import { loadDrift, resetDrift } from './drift.js';
import { loadHealth } from './health.js';
import { loadConnect, resetConnect } from './connect.js';
import { initLanding } from './landing.js';
import { loadPlayground, resetPlayground } from './playground.js';
import { initThemes } from './theme.js';
import { closeTour, startTour } from './tour.js';
import { loadTests, resetTests } from './tests.js';
import { offerInvite, showSwitcher, takeInvite, waitingInvite } from './people.js';
import { getCurrentView, handleRoute, leavePage, register } from './router.js';
import { resetTry } from './try.js';
import { loadTraceDetail, loadTraces, refreshTraces, resetTraces, setTraceFilter } from './traces.js';

const KEY_FORMAT = /^dxr_[\x21-\x7e]+$/;
const REFUSED = {
  401: 'Dexora did not accept that key. It may be mistyped, revoked, or from another server.',
  demoOver: 'Your demo is over, because it is deleted after a day. Start a new one, or sign in to keep your work.',
  sessionOver: 'You are signed out, because your session ended. Sign in again.',
  signin: {
    cancelled: 'You did not finish signing in with GitHub.',
    expired: 'That sign-in was too old. Try again.',
    failed: 'GitHub did not answer as expected. Try again in a minute.',
  },
  403: 'That key is not an admin key. Ingest keys can only send traces; this page needs a key with admin scope.',
};

// ── Routes ──
register('#/', 'view-traces', 'traces', () => { loadTraces(); updateHeroStats(); });
register('#/checks', 'view-checks', 'checks', () => loadChecks());
register('#/checks/:id', 'view-check', 'checks', (p) => loadCheckDetail(p.id));
register('#/try', 'view-try', 'checks', () => {});
register('#/traces', 'view-traces', 'traces', () => { loadTraces(); updateHeroStats(); });
register('#/drift', 'view-drift', 'drift', () => loadDrift());
register('#/traces/:id', 'view-detail', 'traces', (p) => loadTraceDetail(p.id));
register('#/attribution/:id', 'view-attribution', 'traces', (p) => loadAttribution(p.id));
register('#/connect', 'view-keys', 'keys', () => loadConnect());
register('#/start', 'view-start', 'start', () => loadPlayground());
register('#/tests', 'view-tests', 'tests', () => loadTests());
register('#/health', 'view-health', 'health', () => loadHealth());
window.addEventListener('hashchange', () => {
  closeTour();
  if (takeInvite()) boot();
  else if (api.isSignedIn()) handleRoute();
});

// ── Key screen ──
function lock(message = '') {
  api.forgetApiKey();
  api.forgetWorkspace();
  api.disconnectWs();
  leavePage();
  // Leave nothing readable behind for the next person at this browser.
  [resetChecks, resetTraces, resetAttribution, resetTry, resetDrift, resetConnect, resetTests, resetPlayground, closeTour].forEach((reset) => reset());
  for (const id of ['filter-check-agent', 'filter-trace-agent']) byId(id).value = '';
  byId('filter-trace-failed').checked = false;
  document.querySelectorAll('dialog').forEach((d) => d.close());
  document.body.classList.add('locked');
  byId('key-input').value = '';
  showKeyMessage(message);
}

function unlock() {
  document.body.classList.remove('locked');
  showKeyMessage('');
  const guest = api.getWorkspace()?.kind === 'guest';
  show(byId('guest-bar'), guest);
  // The demo has one recorded run and no keys, so these pages have nothing to offer a guest.
  for (const link of document.querySelectorAll('.nav-link')) {
    show(link, !guest || !['drift', 'checks', 'keys'].includes(link.dataset.view));
  }
  showSwitcher();
  api.connectWs();
  handleRoute();
  if (api.getWorkspace()?.kind === 'github') offerInvite();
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
    await api.loadSession();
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

api.onAuthError((status) => {
  // Without a key it was a session that ended, so there is no key to complain about.
  const guest = api.getWorkspace()?.kind === 'guest';
  lock(api.getApiKey() ? REFUSED[status] : guest ? REFUSED.demoOver : REFUSED.sessionOver);
});
byId('btn-forget-key').addEventListener('click', async () => {
  try {
    await api.logout();
    lock('You are signed out.');
  } catch (err) {
    toast(`Could not sign out: ${err.message}`, 'error');
  }
});

/** Opens the recorded demo run, or runs the agent now, and shows the step where it decided. */
async function runDemo(button, live = false) {
  const label = [...button.childNodes];
  button.disabled = true;
  button.textContent = live ? 'The agent is running...' : 'Opening the demo...';
  try {
    const run = await api.runDemo(live);
    if (!api.isSignedIn()) await api.loadSession();
    history.replaceState(null, '', `#/attribution/${run.span_id}`);
    unlock();
  } catch (err) {
    if (document.body.classList.contains('locked')) showKeyMessage(err.message);
    else toast(live ? `The live run did not work: ${err.message}` : err.message, 'error');
  } finally {
    button.disabled = false;
    button.replaceChildren(...label);
  }
}
for (const id of ['btn-demo-start', 'btn-demo-run']) {
  byId(id).addEventListener('click', (e) => runDemo(e.currentTarget));
}
onDemo(runDemo);

/** The guide needs the demo on the screen. */
byId('btn-guide').addEventListener('click', async (e) => {
  await runDemo(e.currentTarget);
  setTimeout(startTour, 900);
});

/** Own prompt without an account: the demo makes the workspace, for a day. */
byId('btn-own-prompt').addEventListener('click', async (e) => {
  const button = e.currentTarget;
  button.disabled = true;
  try {
    if (!api.isSignedIn()) { await api.runDemo(); await api.loadSession(); }
    history.replaceState(null, '', '#/start');
    unlock();
  } catch (err) {
    showKeyMessage(err.message);
  } finally {
    button.disabled = false;
  }
});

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
bindFilter('trace-filter-form', 'filter-trace-agent', (name) => setTraceFilter(name, byId('filter-trace-failed').checked));
byId('filter-trace-failed').addEventListener('change', () => byId('trace-filter-form').requestSubmit());

api.onWsEvent((msg) => {
  const event = msg?.event;
  if (event === 'trace:new' || event === 'check:ready') {
    if (getCurrentView() === 'view-checks') refreshChecks();
    if (getCurrentView() === 'view-traces') refreshTraces();
  }
  if (event === 'check:ready' && msg.data?.verdict === 'unsupported') {
    toast('An answer has claims its documents do not support', 'warning');
  }
  if (event === 'drift:alert') {
    toast(`${msg.data?.agent_name} behaves differently from its baseline`, 'warning');
    if (getCurrentView() === 'view-drift') loadDrift();
  }
  if (event === 'attribution:ready' && getCurrentView() === 'view-attribution') {
    attributionReady(msg.data?.span_id);
  }
});

function updateHeroStats() {
  api.getHealth()
    .then((health) => { byId('hero-status').textContent = health.status === 'healthy' ? 'Healthy' : 'Degraded'; })
    .catch(() => { byId('hero-status').textContent = 'Offline'; });
  for (const [id, filter] of [['hero-trace-count', {}], ['hero-failed-count', { status: 'failed' }]]) {
    api.listTraces({ limit: 1, ...filter })
      .then((data) => { byId(id).textContent = num(data.total).toLocaleString(); })
      .catch(() => {});
  }
}

// ── Boot ──
/** The reason GitHub sign-in failed, once. */
function signInProblem() {
  const url = new URL(window.location.href);
  const reason = url.searchParams.get('signin');
  if (!reason) return '';
  url.searchParams.delete('signin');
  history.replaceState(null, '', url);
  return pick(REFUSED.signin, reason, REFUSED.signin.failed);
}

async function boot(message) {
  let ways = {};
  try {
    ways = await api.loadSession();
  } catch (err) {
    message = message || err.message;
    // Without this answer the page cannot offer the demo or GitHub, so it asks again by itself.
    if (err.status === 0 || err.status === 429 || err.status >= 500) {
      const seconds = Math.min(60, num(err.detail?.retry_after, 10));
      setTimeout(() => {
        if (!api.isSignedIn() && !byId('key-entry').contains(document.activeElement)) boot();
      }, seconds * 1000);
    }
  }
  for (const id of ['demo-entry', 'demo-hint']) show(byId(id), Boolean(ways.demo));
  show(byId('access-entry'), !ways.demo);
  show(byId('btn-demo-run'), Boolean(ways.demo));
  show(byId('btn-guide'), Boolean(ways.demo));
  for (const id of ['github-entry', 'github-hint', 'guest-signin']) show(byId(id), Boolean(ways.github));
  byId('key-entry').open = !ways.demo && !ways.github;
  // Cookies belong to the API's own address, so both links go there.
  for (const id of ['github-entry', 'guest-signin']) byId(id).href = `${api.API_ORIGIN}/api/v1/auth/github`;
  if (!message && waitingInvite() && api.getWorkspace()?.kind !== 'github') {
    message = ways.github ? 'You are invited to a shared workspace. Sign in with GitHub to join it.' : 'This server has no GitHub sign-in, so invites do not work here.';
  }
  if (api.isSignedIn() && !message) unlock();
  else lock(message);
}

initThemes();
initLanding();
const keyWasInUrl = stripKeyFromUrl();
takeInvite();
if (window.DEXORA_API_BASE) byId('link-docs').href = `${api.API_ORIGIN}/docs`;
if (keyWasInUrl) {
  boot('Keys are no longer accepted in the page address. That address is in your browser history, so replace the key if others use this browser.');
} else boot(signInProblem());
initParticles();
