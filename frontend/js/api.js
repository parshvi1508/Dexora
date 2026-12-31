// Empty/unset DEXORA_API_BASE means same origin: the server serves both the API and this page.
const API_BASE = window.DEXORA_API_BASE || `${window.location.origin}/api/v1`;
export const API_ORIGIN = API_BASE.replace(/\/api\/v1\/?$/, '');

// The admin key lives in sessionStorage: it is gone when the tab closes.
const KEY_NAME = 'dexora_api_key';

function storage(action) {
  try { return action(); } catch { return null; } // storage can be blocked by the browser
}

storage(() => localStorage.removeItem(KEY_NAME)); // older versions kept the key here
let apiKey = storage(() => sessionStorage.getItem(KEY_NAME)) || '';
let authHandler = () => {};

// Who is signed in: with GitHub or as a guest (an HttpOnly cookie this code cannot read), or with a key.
let workspace = null;
let providers = [];
export const getWorkspace = () => workspace;
export const getProviders = () => providers;
export const isSignedIn = () => Boolean(workspace);

export async function loadSession() {
  const data = await request('/auth/session');
  workspace = data.workspace || null;
  providers = Array.isArray(data.providers) ? data.providers : [];
  return data;
}

export function forgetWorkspace() {
  workspace = null;
}

export function setApiKey(key) {
  apiKey = key;
  storage(() => sessionStorage.setItem(KEY_NAME, key));
}

export function forgetApiKey() {
  apiKey = '';
  storage(() => sessionStorage.removeItem(KEY_NAME));
}

export function getApiKey() {
  return apiKey;
}

/** Called with 401 or 403 when the server refuses the current key. */
export function onAuthError(fn) {
  authHandler = fn;
}

/** What the server said went wrong. A refused field comes as a list: [{ loc: ["body", "tools", 0, "name"], msg }]. */
function reasonOf(body) {
  if (body?.error?.message) return String(body.error.message);
  if (typeof body?.detail === 'string') return body.detail;
  const first = Array.isArray(body?.detail) ? body.detail[0] : null;
  if (typeof first?.msg !== 'string') return '';
  const where = (Array.isArray(first.loc) ? first.loc.slice(1) : []).map((p) => (typeof p === 'number' ? p + 1 : p)).join(' ');
  return where ? `${where}: ${first.msg}` : first.msg;
}

async function request(path, { acceptStatus, mayBeForbidden, ...opts } = {}) {
  const keyUsed = apiKey;
  const headers = { ...opts.headers };
  if (opts.body) headers['Content-Type'] = 'application/json';
  if (keyUsed) headers['X-API-Key'] = keyUsed;

  let res;
  try {
    res = await fetch(`${API_BASE}${path}`, { ...opts, headers });
  } catch {
    const err = new Error('Cannot reach the Dexora API. Is the server running?');
    err.status = 0;
    throw err;
  }

  if (!res.ok && res.status !== acceptStatus) {
    const body = await res.json().catch(() => null);
    const err = new Error(reasonOf(body) || `The server answered with an error (HTTP ${res.status}). Try again.`);
    err.status = res.status;
    err.code = body?.error?.code;
    err.detail = body?.error?.detail;
    // Ignore a late refusal of a key that has since been replaced.
    const refused = res.status === 401 || (res.status === 403 && !mayBeForbidden && !workspace);
    if (refused && keyUsed === apiKey) authHandler(res.status);
    throw err;
  }

  if (res.status === 204) return null;
  return res.json();
}

function query(params) {
  const qs = new URLSearchParams();
  for (const [name, value] of Object.entries(params)) if (value) qs.set(name, value);
  return qs.size ? `?${qs}` : '';
}

const id = encodeURIComponent;

// 503 still carries a body that says what is down.
export const getHealth = () => request('/health', { acceptStatus: 503 });
// Only the server operator may read this; a tenant's admin key gets 403 and stays signed in.
export const getObservability = () => request('/observability', { mayBeForbidden: true });

export const listChecks = ({ cursor, limit = 20, verdict, status, agentName } = {}) =>
  request(`/checks${query({ cursor, limit, verdict, status, agent_name: agentName })}`);
export const getCheck = (traceId) => request(`/traces/${id(traceId)}/check`);
export const runCheck = (traceId) => request(`/traces/${id(traceId)}/check`, { method: 'POST' });

/** Checks an answer right away. The server stores nothing. */
export const checkNow = (body) => request('/check', { method: 'POST', body: JSON.stringify(body) });

export const listTraces = ({ cursor, limit = 20, agentName, status } = {}) =>
  request(`/traces${query({ cursor, limit, agent_name: agentName, status })}`);
export const getTrace = (traceId) => request(`/traces/${id(traceId)}`);
export const getReplay = (traceId) => request(`/traces/${id(traceId)}/replay`);
export const deleteTrace = (traceId) => request(`/traces/${id(traceId)}`, { method: 'DELETE' });

export const getAttribution = (spanId) => request(`/spans/${id(spanId)}/attribution`);
export const triggerAttribution = (spanId) =>
  request('/attribution/compute', { method: 'POST', body: JSON.stringify({ span_id: spanId }) });
export const getCounterfactual = (spanId, parts) =>
  request('/attribution/counterfactual', {
    method: 'POST',
    body: JSON.stringify({ span_id: spanId, remove_parts: parts }),
  });

export const getRouting = (traceId) => request(`/traces/${id(traceId)}/routing`);
export const tryModel = (spanId, model) =>
  request(`/spans/${id(spanId)}/try-model`, { method: 'POST', body: JSON.stringify({ model }) });

export const getCost = (spanId) => request(`/spans/${id(spanId)}/attribution/cost`);
/** The recorded run with its explanation, or a new run on the model. */
export const runDemo = (live = false) => request(live ? '/demo?live=true' : '/demo', { method: 'POST' });
export const logout = () => request('/auth/logout', { method: 'POST' });
export const deleteWorkspace = () => request('/auth/workspace', { method: 'DELETE' });
export const saveModelKey = (body) => request('/model-key', { method: 'PUT', body: JSON.stringify(body), mayBeForbidden: true });
export const removeModelKey = () => request('/model-key', { method: 'DELETE', mayBeForbidden: true });
export const getImportOptions = () => request('/import/langfuse', { mayBeForbidden: true });
export const importLangfuse = (body) => request('/import/langfuse', { method: 'POST', body: JSON.stringify(body), mayBeForbidden: true });
export const getPlayground = () => request('/playground');
export const runPrompt = (body) => request('/playground', { method: 'POST', body: JSON.stringify(body) });
export const getSystem = (spanId) => request(`/spans/${id(spanId)}/system`);
export const trySystem = (spanId, system) =>
  request('/attribution/try-system', { method: 'POST', body: JSON.stringify({ span_id: spanId, system }) });
export const listTests = () => request('/tests');
export const createTest = (body) => request('/tests', { method: 'POST', body: JSON.stringify(body) });
export const runTest = (testId) => request(`/tests/${id(testId)}/run`, { method: 'POST' });
export const deleteTest = (testId) => request(`/tests/${id(testId)}`, { method: 'DELETE' });

// ── Workspace ──
export const getWorkspaceInfo = () => request('/workspace');
const change = (path, method, body) => request(path, { method, body: body && JSON.stringify(body), mayBeForbidden: true });
export const setExplainFailures = (on) => change('/workspace/settings', 'PUT', { explain_failures: on });
export const createInvite = (role) => change('/workspace/invites', 'POST', { role });
export const withdrawInvite = (inviteId) => change(`/workspace/invites/${id(inviteId)}`, 'DELETE');
export const joinWorkspace = (token) => change('/workspace/join', 'POST', { token });
export const switchWorkspace = (tenantId) => change('/workspace/switch', 'POST', { tenant_id: tenantId });
export const setRole = (userId, role) => change(`/workspace/people/${id(userId)}`, 'PUT', { role });
export const removePerson = (userId) => change(`/workspace/people/${id(userId)}`, 'DELETE');

// ── Other formats and failed jobs ──
export const getOtlp = (traceId) => request(`/traces/${id(traceId)}/otlp`);
export const exportSteps = () => request('/traces/export?limit=100');
export const importScores = (body) => change('/attributions/import', 'POST', body);
export const listFailedJobs = () => request('/admin/dlq', { mayBeForbidden: true });
export const retryFailedJobs = () => change('/admin/dlq/retry', 'POST');

export const listKeys = () => request('/keys');
export const createKey = (body) => request('/keys', { method: 'POST', body: JSON.stringify(body), mayBeForbidden: true });
export const revokeKey = (keyId) => request(`/keys/${id(keyId)}`, { method: 'DELETE' });

export const listAgents = () => request('/drift');
export const getDrift = (agentName) => request(`/drift/${id(agentName)}`);
export const setBaseline = (agentName) =>
  request('/drift/baseline', { method: 'POST', body: JSON.stringify({ agent_name: agentName }) });

// ── WebSocket ──
const WS_PING_INTERVAL = 30000;
const WS_MAX_DELAY = 30000;
const WS_INVALID_TOKEN = 4001;

let ws = null;
let wsDelay = 1000;
let wsPingTimer = null;
let wsRetryTimer = null;
const wsListeners = new Set();

export function onWsEvent(fn) {
  wsListeners.add(fn);
  return () => wsListeners.delete(fn);
}

function setWsStatus(live) {
  const dot = document.getElementById('ws-indicator');
  dot?.classList.toggle('connected', live);
  dot?.classList.toggle('disconnected', !live);
  const label = document.getElementById('ws-label');
  if (label) label.textContent = live ? 'live' : 'offline';
}

export function connectWs() {
  disconnectWs();
  if (!isSignedIn()) return;

  const token = apiKey ? `?token=${encodeURIComponent(apiKey)}` : ''; // otherwise the cookie counts
  const url = `${API_ORIGIN.replace(/^http/, 'ws')}/api/v1/ws/traces${token}`;
  let socket;
  try { socket = new WebSocket(url); } catch { return; }
  ws = socket;

  socket.onopen = () => {
    wsDelay = 1000;
    setWsStatus(true);
    wsPingTimer = setInterval(() => {
      if (socket.readyState === WebSocket.OPEN) socket.send('ping');
    }, WS_PING_INTERVAL);
  };

  socket.onmessage = (e) => {
    if (e.data === 'pong') return;
    let msg;
    try { msg = JSON.parse(e.data); } catch { return; }
    wsListeners.forEach((fn) => fn(msg));
  };

  socket.onclose = (e) => {
    if (ws !== socket) return; // replaced or closed on purpose
    disconnectWs();
    if (e.code === WS_INVALID_TOKEN) return;
    wsRetryTimer = setTimeout(connectWs, wsDelay);
    wsDelay = Math.min(wsDelay * 2, WS_MAX_DELAY);
  };
}

export function disconnectWs() {
  clearInterval(wsPingTimer);
  clearTimeout(wsRetryTimer);
  const old = ws;
  ws = null;
  try { old?.close(); } catch { /* already closed */ }
  setWsStatus(false);
}
