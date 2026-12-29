const PAGE_SIZE = 20;
const MAX_REFRESH = 100;

/**
 * Cursor-paginated list. `fetchPage({cursor, limit})` returns `{items, next_cursor}`;
 * `onState(state, detail)` gets 'loading', 'ready' (page) or 'error' (Error).
 */
export function pagedList({ fetchPage, renderItem, container, moreBtn, onState }) {
  let latest = 0;
  let cursor = null;
  let count = 0;

  async function load({ append = false, silent = false } = {}) {
    const mine = ++latest; // a newer load makes older responses irrelevant
    if (!append && !silent) {
      container.replaceChildren();
      moreBtn.classList.add('hidden');
      onState('loading');
    }
    // A live refresh reloads everything the user has already paged through.
    const limit = silent ? Math.min(MAX_REFRESH, Math.max(PAGE_SIZE, count)) : PAGE_SIZE;
    moreBtn.disabled = true;
    try {
      const page = await fetchPage({ cursor: append ? cursor : null, limit });
      if (mine !== latest) return;
      const items = Array.isArray(page.items) ? page.items : [];
      const focused = container.contains(document.activeElement)
        ? document.activeElement.getAttribute('href') : null;
      const nodes = items.map(renderItem);
      if (append) container.append(...nodes);
      else container.replaceChildren(...nodes);
      if (focused && !append) {
        [...container.querySelectorAll('a')].find((a) => a.getAttribute('href') === focused)
          ?.focus({ preventScroll: true });
      }
      count = append ? count + items.length : items.length;
      cursor = page.next_cursor || null;
      moreBtn.classList.toggle('hidden', !cursor);
      onState('ready', { ...page, count });
    } catch (err) {
      if (mine === latest) onState('error', err);
    } finally {
      if (mine === latest) moreBtn.disabled = false;
    }
  }

  let timer = null;
  /** Coalesces bursts of live events. Skipped for very long lists, which a refresh would shorten. */
  function refreshSoon(delay = 500) {
    clearTimeout(timer);
    if (count > MAX_REFRESH) return;
    timer = setTimeout(() => load({ silent: true }), delay);
  }

  function reset() {
    latest++;
    clearTimeout(timer);
    cursor = null;
    count = 0;
    container.replaceChildren();
    moreBtn.classList.add('hidden');
  }

  return { load, refreshSoon, reset };
}
