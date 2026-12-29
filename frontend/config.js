// Production config — set DEXORA_API_BASE before other scripts load.
// When frontend is served from same origin as API (HF Spaces, docker-compose), leave empty string.
// When frontend is on separate domain (Cloudflare Pages), set full API URL.
// Example: window.DEXORA_API_BASE = 'https://api.yourdomain.com/api/v1';
window.DEXORA_API_BASE = '';
