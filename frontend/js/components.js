import { h } from './dom.js';

// ── Toast Notification System ──

const TOAST_DURATION = 4000;
const TOAST_MAX = 5;
let toastContainer = null;

function ensureContainer() {
  if (toastContainer) return toastContainer;
  toastContainer = document.getElementById('toast-container');
  if (!toastContainer) {
    toastContainer = document.createElement('div');
    toastContainer.id = 'toast-container';
    document.body.appendChild(toastContainer);
  }
  return toastContainer;
}

const TOAST_ICONS = { info: '◈', success: '✓', warning: '⚠', error: '✕' };

export function toast(message, type = 'info') {
  const container = ensureContainer();
  const kind = Object.hasOwn(TOAST_ICONS, type) ? type : 'info';

  while (container.children.length >= TOAST_MAX) {
    container.removeChild(container.firstChild);
  }

  const close = h('button', { class: 'toast-close', type: 'button', 'aria-label': 'Dismiss' }, '×');
  const el = h('div', { class: `toast toast-${kind}`, role: kind === 'error' ? 'alert' : 'status' },
    h('span', { class: 'toast-icon', 'aria-hidden': 'true' }, TOAST_ICONS[kind]),
    h('span', { class: 'toast-msg' }, message),
    close);

  close.addEventListener('click', () => dismiss(el));
  container.appendChild(el);
  requestAnimationFrame(() => el.classList.add('toast-visible'));

  const timer = setTimeout(() => dismiss(el), TOAST_DURATION);
  el.addEventListener('mouseenter', () => clearTimeout(timer));
  el.addEventListener('mouseleave', () => setTimeout(() => dismiss(el), 2000));

  return el;
}

function dismiss(el) {
  if (!el.parentNode) return;
  el.classList.remove('toast-visible');
  el.classList.add('toast-exit');
  setTimeout(() => el.remove(), 300);
}

// ── Ambient Particle System ──

let particleCanvas = null;
let particleCtx = null;
let particles = [];
const PARTICLE_COUNT = 35;

class Particle {
  constructor(w, h) {
    this.reset(w, h, true);
  }

  reset(w, h, initial = false) {
    this.x = Math.random() * w;
    this.y = initial ? Math.random() * h : h + 10;
    this.size = Math.random() * 2.5 + 0.5;
    this.speedX = (Math.random() - 0.5) * 0.3;
    this.speedY = -(Math.random() * 0.4 + 0.1);
    this.opacity = Math.random() * 0.4 + 0.1;
    this.hue = Math.random() > 0.6 ? 270 : 190; // violet or cyan
    this.drift = Math.random() * Math.PI * 2;
    this.driftSpeed = Math.random() * 0.005 + 0.002;
  }

  update(w, h) {
    this.drift += this.driftSpeed;
    this.x += this.speedX + Math.sin(this.drift) * 0.15;
    this.y += this.speedY;
    if (this.y < -10 || this.x < -10 || this.x > w + 10) {
      this.reset(w, h);
    }
  }

  draw(ctx) {
    ctx.beginPath();
    ctx.arc(this.x, this.y, this.size, 0, Math.PI * 2);
    ctx.fillStyle = `hsla(${this.hue}, 80%, 70%, ${this.opacity})`;
    ctx.fill();
  }
}

export function initParticles() {
  particleCanvas = document.getElementById('particle-canvas');
  if (!particleCanvas || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;

  particleCtx = particleCanvas.getContext('2d');
  resizeCanvas();
  window.addEventListener('resize', resizeCanvas);

  for (let i = 0; i < PARTICLE_COUNT; i++) {
    particles.push(new Particle(particleCanvas.width, particleCanvas.height));
  }

  animate();
}

function resizeCanvas() {
  if (!particleCanvas) return;
  particleCanvas.width = window.innerWidth;
  particleCanvas.height = window.innerHeight;
}

function animate() {
  if (!particleCtx || !particleCanvas) return;
  particleCtx.clearRect(0, 0, particleCanvas.width, particleCanvas.height);

  for (const p of particles) {
    p.update(particleCanvas.width, particleCanvas.height);
    p.draw(particleCtx);
  }

  requestAnimationFrame(animate);
}

// ── Confirmation dialog ──

/** Resolves true only when the user presses the confirm button. Esc and Cancel resolve false. */
export function confirmDialog({ title, body, confirmLabel }) {
  return new Promise((resolve) => {
    const cancel = h('button', { class: 'btn btn-secondary', type: 'button', autofocus: true }, 'Cancel');
    const confirm = h('button', { class: 'btn btn-danger', type: 'button' }, confirmLabel);
    const dialog = h('dialog', { class: 'dialog', 'aria-labelledby': 'dialog-title' },
      h('h2', { id: 'dialog-title' }, title),
      h('p', {}, body),
      h('div', { class: 'dialog-actions' }, cancel, confirm));
    cancel.addEventListener('click', () => dialog.close());
    confirm.addEventListener('click', () => dialog.close('confirm'));
    dialog.addEventListener('close', () => {
      dialog.remove();
      resolve(dialog.returnValue === 'confirm');
    });
    document.body.append(dialog);
    dialog.showModal();
  });
}
