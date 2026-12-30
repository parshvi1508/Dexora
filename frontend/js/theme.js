import { h } from './dom.js';
import { disclosure } from './landing.js';

const STORE = 'dexora-theme';
const THEMES = [
  { id: 'aetheria', name: 'Aetheria', line: 'The Realm Beyond the Clouds' },
  { id: 'verdant', name: 'Verdant', line: 'The Heart of the Wild' },
  { id: 'noir', name: 'Noir', line: 'The City of Hidden Clues' },
];
const current = () => THEMES.find((t) => t.id === document.documentElement.dataset.theme) || THEMES[0];

function choose(id) {
  document.documentElement.dataset.theme = id;
  try { localStorage.setItem(STORE, id); } catch { /* private window: until the tab closes */ }
  document.querySelectorAll('[data-theme-name]').forEach((el) => { el.textContent = current().name; });
  document.querySelectorAll('.theme-option input').forEach((el) => { el.checked = el.value === id; });
}

/** Fills every [data-theme-menu] on the page. They all show and change the same choice. */
export function initThemes() {
  document.querySelectorAll('[data-theme-menu]').forEach((slot, i) => {
    const panel = h('fieldset', { class: 'theme-panel', id: `theme-panel-${i}` },
      h('legend', {}, 'Theme'),
      THEMES.map((theme) => {
        const thumb = h('img', { class: `theme-thumb theme-thumb-${theme.id}`, alt: '', loading: 'lazy' });
        thumb.src = '../assets/web/AETHERIA2.webp';
        return h('label', { class: 'theme-option' },
          h('input', { type: 'radio', name: `theme-${i}`, value: theme.id, onChange: () => choose(theme.id) }),
          thumb,
          h('span', {}, h('strong', {}, theme.name), h('small', {}, theme.line)),
          h('span', { class: 'theme-tick', 'aria-hidden': 'true' }, '✓'));
      }));
    const button = h('button', { class: 'theme-button', type: 'button', 'aria-controls': panel.id },
      h('span', { 'aria-hidden': 'true' }, '✦'), h('span', { class: 'sr-only' }, 'Theme: '), h('span', { 'data-theme-name': true }));
    slot.classList.add('theme-menu');
    slot.append(button, panel);
    disclosure(button, slot, () => panel.querySelector('input:checked')?.focus());
  });
  choose(current().id);
}
