const routes = {};
let currentView = null;

export function register(hash, viewId, handler) {
  routes[hash] = { viewId, handler };
}

export function navigate(hash) {
  window.location.hash = hash;
}

function matchRoute(hash) {
  if (routes[hash]) return { route: routes[hash], params: {} };

  for (const [pattern, route] of Object.entries(routes)) {
    const patternParts = pattern.split('/');
    const hashParts = hash.split('/');
    if (patternParts.length !== hashParts.length) continue;

    const params = {};
    let match = true;
    for (let i = 0; i < patternParts.length; i++) {
      if (patternParts[i].startsWith(':')) {
        params[patternParts[i].slice(1)] = hashParts[i];
      } else if (patternParts[i] !== hashParts[i]) {
        match = false;
        break;
      }
    }
    if (match) return { route, params };
  }
  return null;
}

export function handleRoute() {
  const hash = window.location.hash || '#/';
  const result = matchRoute(hash);

  document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
  document.querySelectorAll('.nav-link').forEach(l => l.classList.remove('active'));

  if (result) {
    const { route, params } = result;
    const viewEl = document.getElementById(route.viewId);
    if (viewEl) viewEl.classList.add('active');

    const navLink = document.querySelector(`.nav-link[href="${hash.split('/').slice(0, 2).join('/')}"]`)
      || document.querySelector(`.nav-link[href="#/"]`);
    if (navLink) navLink.classList.add('active');

    currentView = route.viewId;
    if (route.handler) route.handler(params);
  } else {
    const tracesView = document.getElementById('view-traces');
    if (tracesView) tracesView.classList.add('active');
    const defaultLink = document.querySelector('.nav-link[href="#/"]');
    if (defaultLink) defaultLink.classList.add('active');
  }
}

export function getCurrentView() {
  return currentView;
}

window.addEventListener('hashchange', handleRoute);
