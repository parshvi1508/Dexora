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

export function toast(message, type = 'info') {
  const container = ensureContainer();
  const icons = { info: '◈', success: '✓', warning: '⚠', error: '✕' };

  while (container.children.length >= TOAST_MAX) {
    container.removeChild(container.firstChild);
  }

  const el = document.createElement('div');
  el.className = `toast toast-${type}`;
  el.setAttribute('role', 'alert');
  el.innerHTML = `
    <span class="toast-icon">${icons[type] || icons.info}</span>
    <span class="toast-msg">${message}</span>
    <button class="toast-close" aria-label="Dismiss">×</button>
  `;

  el.querySelector('.toast-close').addEventListener('click', () => dismiss(el));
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
let animFrame = null;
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
  if (!particleCanvas) return;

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

  animFrame = requestAnimationFrame(animate);
}

export function destroyParticles() {
  if (animFrame) cancelAnimationFrame(animFrame);
  particles = [];
  window.removeEventListener('resize', resizeCanvas);
}

// ── Theme Image Preloader ──

const THEME_IMAGES = [
  '../assets/AETHERIA1.png',
  '../assets/AETHERIA2.png',
  '../assets/AETHERIA3.png',
  '../assets/AETHERIA4.png',
  '../assets/AETHERIA5.png',
  '../assets/AETHERIA6.png',
  '../assets/AETHERIA7.png',
  '../assets/AETHERIA8.png',
];

let preloaded = false;

export function preloadImages() {
  if (preloaded) return;
  preloaded = true;
  for (const src of THEME_IMAGES) {
    const img = new Image();
    img.src = src;
  }
}

export function getRandomAetheria() {
  const idx = Math.floor(Math.random() * 8) + 1;
  return `../assets/AETHERIA${idx}.png`;
}

export function getRandomEmptyScene() {
  const idx = Math.floor(Math.random() * 8) + 1;
  return `../assets/AETHERIA${idx}.png`;
}
