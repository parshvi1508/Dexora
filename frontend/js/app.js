import { setApiKey, getApiKey, connectWs, onWsEvent, getHealth, listTraces } from './api.js';
import { register, handleRoute, navigate, getCurrentView } from './router.js';
import { loadTraces, loadTraceDetail, loadAttribution, loadDrift, loadHealth, triggerCompute } from './views.js';
import { toast, initParticles, preloadImages } from './components.js';

// ── API Key setup ──
function ensureApiKey() {
  if (getApiKey()) return;
  const params = new URLSearchParams(window.location.search);
  const keyFromUrl = params.get('api_key');
  if (keyFromUrl) {
    setApiKey(keyFromUrl);
    return;
  }
  // Show inline key input instead of prompt()
  const banner = document.createElement('div');
  banner.id = 'api-key-banner';
  banner.style.cssText = 'position:fixed;bottom:0;left:0;right:0;z-index:999;padding:0.75rem 2rem;background:rgba(20,25,55,0.95);border-top:1px solid rgba(139,92,246,0.3);display:flex;align-items:center;gap:0.75rem;backdrop-filter:blur(12px)';
  banner.innerHTML = `
    <span style="color:var(--text-secondary);font-size:0.85rem">API Key:</span>
    <input type="text" id="api-key-input" class="input-field" placeholder="Enter API key..." style="flex:1;max-width:400px">
    <button id="api-key-save" class="btn btn-primary">Connect</button>
    <span style="color:var(--text-muted);font-size:0.75rem">or add ?api_key=... to URL</span>
  `;
  document.body.appendChild(banner);
  document.getElementById('api-key-save').addEventListener('click', () => {
    const val = document.getElementById('api-key-input').value.trim();
    if (val) {
      setApiKey(val);
      banner.remove();
      connectWs();
      handleRoute();
    }
  });
  document.getElementById('api-key-input').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') document.getElementById('api-key-save').click();
  });
}

// ── Register routes ──
register('#/', 'view-traces', () => loadTraces());
register('#/traces/:id', 'view-detail', (p) => loadTraceDetail(p.id));
register('#/attribution/:id', 'view-attribution', (p) => loadAttribution(p.id));
register('#/drift', 'view-drift', () => {});
register('#/health', 'view-health', () => loadHealth());

// ── Event bindings ──
document.getElementById('btn-refresh')?.addEventListener('click', () => loadTraces());
document.getElementById('btn-load-more')?.addEventListener('click', () => loadTraces({ append: true }));
document.getElementById('btn-back-traces')?.addEventListener('click', () => navigate('#/'));
document.getElementById('btn-back-detail')?.addEventListener('click', () => history.back());
document.getElementById('btn-compute-attr')?.addEventListener('click', () => triggerCompute());

document.getElementById('filter-agent')?.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') loadTraces();
});

document.getElementById('btn-check-drift')?.addEventListener('click', () => {
  const name = document.getElementById('drift-agent-input')?.value?.trim();
  if (name) loadDrift(name);
});
document.getElementById('drift-agent-input')?.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') {
    const name = e.target.value?.trim();
    if (name) loadDrift(name);
  }
});

// ── WebSocket events ──
onWsEvent((msg) => {
  if (msg.event === 'trace:new') {
    toast(`New trace from ${msg.data?.agent_name || 'agent'}`, 'info');
    if (getCurrentView() === 'view-traces') loadTraces();
  }
  if (msg.event === 'attribution:ready') {
    toast('Attribution computation complete', 'success');
    if (getCurrentView() === 'view-attribution') {
      const spanId = msg.data?.span_id;
      if (spanId) loadAttribution(spanId);
    }
  }
  if (msg.event === 'drift:alert') {
    const agentName = msg.data?.agent_name || 'agent';
    toast(`Drift detected for ${agentName}`, 'warning');
    const badge = document.getElementById('drift-badge');
    if (badge) {
      badge.textContent = '!';
      badge.style.display = 'inline-block';
    }
    if (getCurrentView() === 'view-drift') {
      if (agentName) loadDrift(agentName);
    }
  }
});

// ── Hero stats ──
async function updateHeroStats() {
  try {
    const health = await getHealth();
    const el = document.getElementById('hero-status');
    if (el) el.textContent = health.status === 'healthy' ? 'Healthy' : 'Degraded';
  } catch {
    const el = document.getElementById('hero-status');
    if (el) el.textContent = 'Offline';
  }
  try {
    const data = await listTraces({ limit: 1 });
    const countEl = document.getElementById('hero-trace-count');
    if (countEl && data.traces) countEl.textContent = data.total_count ?? data.traces.length;
  } catch {}
}

// ── Boot ──
ensureApiKey();
connectWs();
handleRoute();
initParticles();
preloadImages();
updateHeroStats();
