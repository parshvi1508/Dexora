// DOM helpers. Every API value is untrusted text: it reaches the page only through
// text nodes and attributes set here. Nothing in this app parses strings as HTML.

const BLOCKED_ATTRS = new Set(['srcdoc', 'style', 'src', 'action', 'formaction']);
const SAFE_HREF = /^(#\/|https:\/\/|\/docs$|\/api\/v1\/auth\/github$)/;

/** Any JSON value as display text. */
export function str(value) {
  if (value === null || value === undefined) return '';
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

/** A finite number, or the fallback. */
export function num(value, fallback = 0) {
  return typeof value === 'number' && Number.isFinite(value) ? value : fallback;
}

/** Look up an API value in a fixed table, ignoring inherited keys like "constructor". */
export function pick(table, key, fallback) {
  return typeof key === 'string' && Object.hasOwn(table, key) ? table[key] : fallback;
}

/**
 * Create an element. Children become text nodes unless they are nodes already.
 * Props: `class`, `style` (object, set through CSSOM), `onClick`-style listeners, attributes.
 */
export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (name === 'class') el.className = value;
    else if (name === 'style') {
      for (const [prop, v] of Object.entries(value)) el.style.setProperty(prop, String(v));
    } else if (/^on[A-Z]/.test(name) && typeof value === 'function') {
      el.addEventListener(name.slice(2).toLowerCase(), value);
    } else if (/^on/i.test(name) || BLOCKED_ATTRS.has(name.toLowerCase())) {
      throw new Error(`attribute not allowed: ${name}`);
    } else if (name === 'href' && !SAFE_HREF.test(value)) {
      throw new Error('unsafe href');
    } else el.setAttribute(name, value === true ? '' : String(value));
  }
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(str(child)));
  }
  return el;
}

export const byId = (id) => document.getElementById(id);

export function show(el, visible) {
  el?.classList.toggle('hidden', !visible);
}

export function loadingState(label = 'Loading...') {
  return h('div', { class: 'loading-state', role: 'status' }, h('div', { class: 'spinner' }), h('p', {}, label));
}

export function errorState(message, onRetry) {
  return h('div', { class: 'error-state', role: 'alert' },
    h('p', {}, message),
    onRetry && h('button', { class: 'btn btn-secondary', type: 'button', onClick: onRetry }, 'Try again'));
}

const UUID = /^[0-9a-f]{8}-?([0-9a-f]{4}-?){3}[0-9a-f]{12}$/i;
export const isUuid = (value) => typeof value === 'string' && UUID.test(value);

export const shortId = (id) => str(id).slice(0, 8) || '—';

function parseTime(value) {
  const ms = typeof value === 'string' ? Date.parse(value) : NaN;
  return Number.isNaN(ms) ? null : ms;
}

export function timeEl(value) {
  const ms = parseTime(value);
  if (ms === null) return h('span', {}, '—');
  const mins = Math.floor((Date.now() - ms) / 60000);
  let label = 'just now';
  if (mins >= 1440) label = `${Math.floor(mins / 1440)}d ago`;
  else if (mins >= 60) label = `${Math.floor(mins / 60)}h ago`;
  else if (mins >= 1) label = `${mins}m ago`;
  const date = new Date(ms);
  return h('time', { datetime: date.toISOString(), title: date.toLocaleString() }, label);
}

/** Milliseconds between two ISO times, or null when either is missing. */
export function durationMs(start, end) {
  const a = parseTime(start);
  const b = parseTime(end);
  return a === null || b === null ? null : Math.max(0, b - a);
}

export function formatMs(ms) {
  if (ms === null) return '—';
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 59950) return `${(ms / 1000).toFixed(1)} s`;
  const seconds = Math.round(ms / 1000);
  return `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
}

/** Give the user a file made on this page. */
export function saveJson(name, data) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Code block with a copy button. */
export function codeBlock(text) {
  const btn = h('button', { class: 'btn btn-ghost code-copy', type: 'button' }, 'Copy');
  const pre = h('pre', { tabindex: '0' }, h('code', {}, text));
  btn.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(pre.textContent);
      btn.textContent = 'Copied';
    } catch {
      // No clipboard access (plain HTTP on another host): select it for a manual copy.
      window.getSelection()?.selectAllChildren(pre);
      btn.textContent = 'Selected';
    }
    setTimeout(() => { btn.textContent = 'Copy'; }, 2000);
  });
  return h('div', { class: 'code-block' }, pre, btn);
}
