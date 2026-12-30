import { byId, show } from './dom.js';

const calm = window.matchMedia('(prefers-reduced-motion: reduce)');
const LINES = [
  "Psst... something interesting is hiding in your agent's trace.",
  'Shall we investigate?',
  "Something doesn't add up here.",
  "Let's follow the evidence.",
];

/** A button that opens and closes a panel inside `box`. Escape and a click outside close it. */
export function disclosure(button, box, onOpen) {
  const set = (open) => {
    button.setAttribute('aria-expanded', String(open));
    box.classList.toggle('open', open);
  };
  set(false);
  button.addEventListener('click', () => {
    const open = !box.classList.contains('open');
    set(open);
    if (open) onOpen?.();
  });
  box.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || !box.classList.contains('open')) return;
    set(false);
    button.focus();
  });
  document.addEventListener('pointerdown', (e) => { if (!box.contains(e.target)) set(false); });
  box.addEventListener('focusout', (e) => { if (e.relatedTarget && !box.contains(e.relatedTarget)) set(false); });
  return () => set(false);
}

/** Decorative videos play only while they are on the screen. The poster stays when one cannot play. */
function playInView() {
  const visible = new Map();
  const update = (video) => {
    if (visible.get(video) && !calm.matches) video.play().catch(() => {});
    else video.pause();
  };
  const seen = new IntersectionObserver((entries) => {
    for (const { target, isIntersecting } of entries) {
      visible.set(target, isIntersecting);
      update(target);
    }
  });
  document.querySelectorAll('video[data-ambient]').forEach((video) => seen.observe(video));
  calm.addEventListener('change', () => visible.forEach((_, video) => update(video)));
}

function revealOnScroll() {
  const parts = document.querySelectorAll('[data-reveal]');
  const seen = new IntersectionObserver((entries) => {
    for (const { target, isIntersecting } of entries) {
      if (!isIntersecting) continue;
      target.classList.remove('waiting');
      seen.unobserve(target);
    }
  }, { rootMargin: '0px 0px -12% 0px' });
  parts.forEach((el) => { el.classList.add('waiting'); seen.observe(el); });
}

function companion() {
  const bubble = byId('companion-says');
  let next = 0;
  let timer;
  const say = () => {
    bubble.textContent = LINES[next];
    next = (next + 1) % LINES.length;
    bubble.classList.add('open');
    clearTimeout(timer);
    timer = setTimeout(() => bubble.classList.remove('open'), 7000);
  };
  byId('companion').addEventListener('click', say);
  // The first line comes by itself, once, and only to somebody who is on the landing page.
  setTimeout(() => { if (next === 0 && document.body.classList.contains('locked')) say(); }, 3000);
}

export function initLanding() {
  byId('key-message-close').addEventListener('click', () => show(byId('key-message'), false));
  const closeMenu = disclosure(byId('land-burger'), byId('land-nav'));
  // The address after # belongs to the pages of the app, so these links scroll and leave it alone.
  document.querySelectorAll('[data-scroll]').forEach((link) => link.addEventListener('click', (e) => {
    e.preventDefault();
    closeMenu();
    const target = byId(link.dataset.scroll);
    target.scrollIntoView({ behavior: calm.matches ? 'auto' : 'smooth' });
    target.setAttribute('tabindex', '-1');
    target.focus({ preventScroll: true });
  }));
  new IntersectionObserver(([entry]) => {
    byId('key-screen').classList.toggle('scrolled', !entry.isIntersecting);
  }, { rootMargin: '-1px 0px 0px 0px' }).observe(byId('land-edge'));
  playInView();
  revealOnScroll();
  companion();
}
