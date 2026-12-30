// Runs before the page is drawn, so a saved theme does not flash the default colours first.
try {
  const saved = localStorage.getItem('dexora-theme');
  if (saved) document.documentElement.dataset.theme = saved;
} catch { /* private window: the default theme */ }
