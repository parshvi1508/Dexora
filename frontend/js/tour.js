import { byId, h } from './dom.js';

const SEEN = 'dexora-tour-seen';
const STEPS = [
  { at: '.why-decision', title: 'What the agent did', text: 'The customer asked for a phone call. The agent sent an email. That is the mistake we look into.' },
  { at: '.why-part-cause', title: 'Why it did that', text: 'Dexora asked the model again without one line of the prompt at a time. Without this line the agent makes the call, so this line is the cause.' },
  { at: '.why-fix', title: 'Fix it', text: 'Press "Take the cause out", or write a better rule. Then press "Try this prompt" and see what the agent does.' },
  { at: '.why-test', title: 'Keep it fixed', text: 'Save the right decision as a test. Run it before each release, and the mistake cannot come back unseen.' },
  { at: '.nav-link[data-view="start"]', title: 'Now with your own prompt', text: 'Paste the prompt of your agent and what the user asked. No install needed.', go: '#/start' },
];
let step = -1;

const seen = () => { try { return Boolean(localStorage.getItem(SEEN)); } catch { return false; } };

export function closeTour() {
  step = -1;
  byId('tour').replaceChildren();
  document.querySelectorAll('.tour-target').forEach((el) => el.classList.remove('tour-target'));
}

/** The first time, by itself. Later only when somebody asks for the guide. */
export function offerTour() {
  if (!seen()) startTour();
}

export function startTour() {
  try { localStorage.setItem(SEEN, '1'); } catch { /* private window: the guide opens each time */ }
  show(0, 1);
}

function show(next, direction) {
  // A step whose part is not on this page is left out.
  while (STEPS[next] && !document.querySelector(STEPS[next].at)) next += direction;
  if (!STEPS[next]) { if (next >= STEPS.length || step < 0) closeTour(); return; }
  closeTour();
  step = next;
  const { at, title, text, go } = STEPS[step];
  const target = document.querySelector(at);
  target.classList.add('tour-target');
  const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const forward = go
    ? h('a', { class: 'btn btn-primary', href: go, onClick: closeTour }, 'Try my own prompt')
    : h('button', { class: 'btn btn-primary', type: 'button', onClick: () => show(step + 1, 1) }, 'Next');
  byId('tour').replaceChildren(h('section', { class: 'tour-card', role: 'dialog', 'aria-label': 'Guide', onKeydown: (e) => { if (e.key === 'Escape') closeTour(); } },
    h('p', { class: 'why-part-label' }, `Step ${step + 1} of ${STEPS.length}`),
    h('h2', {}, title), h('p', {}, text),
    h('div', { class: 'try-actions' }, forward,
      step > 0 && h('button', { class: 'btn btn-ghost', type: 'button', onClick: () => show(step - 1, -1) }, 'Back'),
      h('button', { class: 'btn btn-ghost', type: 'button', onClick: closeTour }, 'Close'))));
  forward.focus({ preventScroll: true });
  // On a phone the card covers the lower part of the screen, so the target goes to the top.
  const phone = window.matchMedia('(max-width: 720px)').matches;
  target.scrollIntoView({ behavior: calm ? 'auto' : 'smooth', block: phone ? 'start' : 'center' });
}
