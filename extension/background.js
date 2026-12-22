// Service worker: stamps events with a session ID, queues them in extension
// storage, and sends them to the local server. If the server is down, events
// wait in the queue and the toolbar badge shows how many.
const SERVER = 'http://127.0.0.1:8765';
const VERSION = chrome.runtime.getManifest().version;
const SESSION_GAP_MS = 30 * 60 * 1000; // a new session starts after 30 idle minutes
const BATCH_SIZE = 200;
const ALLOWED_HOST = 'learn.chessking.com';

// Storage reads/writes must not interleave, so all queue work runs in order.
let chain = Promise.resolve();
const serial = (fn) => (chain = chain.then(fn, fn));

let flushTimer = null;
function scheduleFlush(delay = 1000) {
  if (flushTimer) return;
  flushTimer = setTimeout(() => { flushTimer = null; flush(); }, delay);
}

chrome.runtime.onMessage.addListener((msg, sender) => {
  if (!msg || msg.type !== 'ck_event' || !msg.ev || !sender.tab) return;
  try {
    if (new URL(sender.url).hostname !== ALLOWED_HOST) return;
  } catch { return; }
  const ev = msg.ev;
  if (typeof ev.kind !== 'string' || typeof ev.name !== 'string' || typeof ev.event_id !== 'string') return;
  serial(async () => {
    const now = Date.now();
    let { queue = [], session = null } = await chrome.storage.local.get(['queue', 'session']);
    if (!session || now - session.last > SESSION_GAP_MS) session = { id: crypto.randomUUID(), started: now };
    session.last = now;
    ev.session_id = session.id;
    ev.ext_version = VERSION;
    ev.tab_id = sender.tab.id;
    queue.push(ev);
    await chrome.storage.local.set({ queue, session });
  });
  scheduleFlush();
});

function flush() {
  return serial(async () => {
    for (let i = 0; i < 50; i++) {
      const { queue = [] } = await chrome.storage.local.get('queue');
      if (!queue.length) { await setBadge(''); return; }
      const batch = queue.slice(0, BATCH_SIZE);
      try {
        const r = await fetch(SERVER + '/events', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-CK-Logger': '1' },
          body: JSON.stringify({ events: batch }),
        });
        if (!r.ok) throw new Error('HTTP ' + r.status);
      } catch (e) {
        await setBadge(String(queue.length), '#b00020');
        return;
      }
      await chrome.storage.local.set({ queue: queue.slice(batch.length) });
    }
  });
}

async function setBadge(text, color) {
  try {
    await chrome.action.setBadgeText({ text });
    if (color) await chrome.action.setBadgeBackgroundColor({ color });
    await chrome.action.setTitle({
      title: text ? `Chess King Puzzle Logger: ${text} events waiting (is the local server running?)` : 'Chess King Puzzle Logger',
    });
  } catch {}
}

// Retry every minute in case the server was down.
chrome.alarms.get('flush').then((a) => { if (!a) chrome.alarms.create('flush', { periodInMinutes: 1 }); });
chrome.alarms.onAlarm.addListener((a) => {
  if (a.name === 'flush') flush();
  if (a.name === 'puzzle-timer') timerDone();
});

// The popup's 15-minute timer: it sets the 'puzzle-timer' alarm, we announce the end.
async function timerDone() {
  await chrome.storage.local.remove('timer');
  chrome.notifications.create('puzzle-timer', {
    type: 'basic',
    iconUrl: 'icons/icon-128.png',
    title: 'Time’s up!',
    message: 'Your 15-minute puzzle timer has finished.',
    priority: 2,
    requireInteraction: true,
  });
}
chrome.runtime.onStartup.addListener(() => flush());
