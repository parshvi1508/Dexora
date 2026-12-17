const API_BASE = window.DEXORA_API_BASE || 'http://localhost:8000/api/v1';
let apiKey = localStorage.getItem('dexora_api_key') || '';

export function setApiKey(key) {
  apiKey = key;
  localStorage.setItem('dexora_api_key', key);
}

export function getApiKey() {
  return apiKey;
}

async function request(path, opts = {}) {
  const url = `${API_BASE}${path}`;
  const headers = { 'Content-Type': 'application/json' };
  if (apiKey) headers['X-API-Key'] = apiKey;

  const res = await fetch(url, { ...opts, headers: { ...headers, ...opts.headers } });

  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const err = new Error(body?.error?.message || `HTTP ${res.status}`);
    err.status = res.status;
    err.code = body?.error?.code;
    throw err;
  }

  if (res.status === 204 || res.status === 304) return null;
  return res.json();
}

export async function getHealth() {
  return request('/health');
}

export async function getMetrics() {
  return request('/metrics');
}

export async function listTraces({ cursor, limit = 20, agentName, status } = {}) {
  const params = new URLSearchParams();
  if (cursor) params.set('cursor', cursor);
  if (limit) params.set('limit', limit);
  if (agentName) params.set('agent_name', agentName);
  if (status) params.set('status', status);
  const qs = params.toString();
  return request(`/traces${qs ? '?' + qs : ''}`);
}

export async function getTrace(traceId) {
  return request(`/traces/${traceId}`);
}

export async function listSpans(traceId) {
  return request(`/traces/${traceId}/spans`);
}

export async function getAttribution(spanId) {
  return request(`/spans/${spanId}/attribution`);
}

export async function triggerAttribution(spanId, method = 'perturbation') {
  return request('/attribution/compute', {
    method: 'POST',
    body: JSON.stringify({ span_id: spanId, method }),
  });
}

export async function getCounterfactual(spanId, segmentIndex) {
  return request('/attribution/counterfactual', {
    method: 'POST',
    body: JSON.stringify({ span_id: spanId, remove_segment_index: segmentIndex }),
  });
}

export async function getDrift(agentName) {
  return request(`/drift/${encodeURIComponent(agentName)}`);
}

export async function createBaseline(agentName, minSamples = 50) {
  return request('/drift/baseline', {
    method: 'POST',
    body: JSON.stringify({ agent_name: agentName, min_samples: minSamples }),
  });
}

// WebSocket
let ws = null;
let wsReconnectDelay = 1000;
let wsPingTimer = null;
const WS_PING_INTERVAL = 30000;
const wsListeners = new Set();

export function onWsEvent(fn) {
  wsListeners.add(fn);
  return () => wsListeners.delete(fn);
}

function startPing() {
  stopPing();
  wsPingTimer = setInterval(() => {
    if (ws?.readyState === WebSocket.OPEN) ws.send('ping');
  }, WS_PING_INTERVAL);
}

function stopPing() {
  if (wsPingTimer) { clearInterval(wsPingTimer); wsPingTimer = null; }
}

export function connectWs() {
  if (!apiKey) return;
  const wsBase = API_BASE.replace(/^http/, 'ws').replace(/\/api\/v1$/, '');
  const url = `${wsBase}/api/v1/ws/traces?token=${encodeURIComponent(apiKey)}`;

  try { ws?.close(); } catch {}

  ws = new WebSocket(url);

  ws.onopen = () => {
    wsReconnectDelay = 1000;
    startPing();
    document.getElementById('ws-indicator')?.classList.replace('disconnected', 'connected');
    const label = document.getElementById('ws-label');
    if (label) label.textContent = 'live';
  };

  ws.onmessage = (e) => {
    if (e.data === 'pong') return;
    try {
      const msg = JSON.parse(e.data);
      wsListeners.forEach(fn => fn(msg));
    } catch {}
  };

  ws.onclose = () => {
    stopPing();
    document.getElementById('ws-indicator')?.classList.replace('connected', 'disconnected');
    const label = document.getElementById('ws-label');
    if (label) label.textContent = 'offline';
    setTimeout(() => {
      wsReconnectDelay = Math.min(wsReconnectDelay * 2, 30000);
      connectWs();
    }, wsReconnectDelay);
  };

  ws.onerror = () => ws?.close();
}

export function disconnectWs() {
  stopPing();
  try { ws?.close(); } catch {}
  ws = null;
}
