const routes = [];
let currentView = null;
let generation = 0;

/** `nav` is the data-view of the navigation link to highlight. */
export function register(pattern, viewId, nav, handler) {
  routes.push({ parts: pattern.split('/'), viewId, nav, handler });
}

export function navigate(hash) {
  window.location.hash = hash;
}

function matchRoute(hash) {
  const parts = hash.split('/');
  for (const route of routes) {
    if (route.parts.length !== parts.length) continue;
    const params = {};
    const matched = route.parts.every((part, i) => {
      if (part.startsWith(':')) { params[part.slice(1)] = parts[i]; return true; }
      return part === parts[i];
    });
    if (matched) return { route, params };
  }
  return null;
}

/** Returns a function that says whether the user is still on the page they are on now. */
export function stillHere() {
  const mine = generation;
  return () => mine === generation;
}

/** Stops timers and late responses that belong to the current page. */
export function leavePage() {
  generation++;
  currentView = null;
}

export function handleRoute() {
  const match = matchRoute(window.location.hash || '#/');
  if (!match) {
    window.location.replace('#/');
    return;
  }
  const { route, params } = match;
  const changedView = currentView && currentView !== route.viewId;
  leavePage();
  currentView = route.viewId;

  document.querySelectorAll('.view').forEach((v) => v.classList.toggle('active', v.id === route.viewId));
  document.querySelectorAll('.nav-link').forEach((link) => {
    const active = link.dataset.view === route.nav;
    link.classList.toggle('active', active);
    if (active) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  });
  document.body.classList.toggle('show-hero', route.viewId === 'view-traces');

  if (changedView) {
    window.scrollTo({ top: 0, behavior: 'instant' });
    // Tell keyboard and screen reader users where they landed.
    document.querySelector(`#${route.viewId} h1`)?.focus({ preventScroll: true });
  }
  route.handler(params);
}

export function getCurrentView() {
  return currentView;
}
