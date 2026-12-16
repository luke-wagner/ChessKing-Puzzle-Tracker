// Bridge: inject.js (page world) can't use extension APIs, so it posts events
// to the window and this script forwards them to the service worker.
window.addEventListener('message', (e) => {
  if (e.source !== window || e.origin !== location.origin) return;
  const d = e.data;
  if (!d || d.__ckLogger !== 1 || !d.ev) return;
  try {
    chrome.runtime.sendMessage({ type: 'ck_event', ev: d.ev }).catch(() => {});
  } catch {
    // Extension was reloaded or removed; this page needs a refresh to log again.
  }
});
