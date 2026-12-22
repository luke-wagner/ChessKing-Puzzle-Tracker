// Toolbar popup: a month as a calendar, each day shaded by how many puzzles
// you solved. Data comes from the local server's /stats/daily. Opens on the
// current month; the arrows step back and forth (never past this month).
const SERVER = 'http://127.0.0.1:8765';
const BINS = [1, 5, 15, 30]; // lower bounds of bins 1-4 (matches the legend)

const pad = (n) => String(n).padStart(2, '0');
const binOf = (n) => BINS.reduce((b, min, i) => (n >= min ? i + 1 : b), 0);
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

const now = new Date();
const thisYear = now.getFullYear();
const thisMonth = now.getMonth(); // 0-based
let view = { year: thisYear, month: thisMonth };
let requestId = 0;

const $ = (id) => document.getElementById(id);
const readout = $('readout');

$('prev').addEventListener('click', () => step(-1));
$('next').addEventListener('click', () => step(1));
$('current').addEventListener('click', () => { view = { year: thisYear, month: thisMonth }; load(); });
document.addEventListener('keydown', (e) => {
  if (e.key === 'PageUp') step(-1);
  if (e.key === 'PageDown') step(1);
});
$('grid').addEventListener('mouseleave', () => { readout.innerHTML = '&nbsp;'; });

function isCurrent() {
  return view.year === thisYear && view.month === thisMonth;
}

function step(delta) {
  const d = new Date(view.year, view.month + delta, 1);
  if (d.getFullYear() > thisYear || (d.getFullYear() === thisYear && d.getMonth() > thisMonth)) return;
  view = { year: d.getFullYear(), month: d.getMonth() };
  load();
}

async function load() {
  const id = ++requestId; // ignore replies to months we've already clicked past
  const monthKey = `${view.year}-${pad(view.month + 1)}`;
  $('month').textContent = new Date(view.year, view.month, 1)
    .toLocaleDateString(undefined, { month: 'long', year: 'numeric' });
  $('next').disabled = isCurrent();
  $('current').hidden = isCurrent();
  $('summary').textContent = 'Loading…';
  $('error').hidden = true;
  readout.innerHTML = '&nbsp;';

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 4000);
  let days = null;
  try {
    const r = await fetch(`${SERVER}/stats/daily?month=${monthKey}`, { signal: ctrl.signal });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    days = (await r.json()).days || {};
  } catch (e) {
    if (id === requestId) {
      $('error').hidden = false;
      $('error').innerHTML = 'Can’t reach the local logger server. Check it with ' +
        '<code>systemctl --user status chessking-logger</code>';
    }
  } finally {
    clearTimeout(timer);
  }
  if (id === requestId) render(monthKey, days);
}

function render(monthKey, days) {
  const grid = $('grid');
  grid.replaceChildren();
  const { year, month } = view;
  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const lastDay = isCurrent() ? now.getDate() : daysInMonth; // days that have happened

  const firstWeekday = new Date(year, month, 1).getDay();
  for (let i = 0; i < firstWeekday; i++) {
    const blank = document.createElement('div');
    blank.className = 'day blank';
    blank.setAttribute('aria-hidden', 'true');
    grid.append(blank);
  }

  let activeDays = 0, total = 0;
  for (let d = 1; d <= daysInMonth; d++) {
    const label = new Date(year, month, d)
      .toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
    const info = days && days[`${monthKey}-${pad(d)}`];
    const solved = info ? info.solved : 0;
    const cell = document.createElement('div');
    cell.className = 'day';
    cell.textContent = d;
    cell.setAttribute('role', 'gridcell');

    if (d > lastDay) {
      cell.classList.add('future');
      cell.setAttribute('aria-label', `${label}: upcoming`);
    } else {
      if (isCurrent() && d === lastDay) cell.classList.add('today');
      if (days) cell.classList.add('b' + binOf(solved));
      if (solved) { activeDays++; total += solved; }
      let text = days ? `${label}: ${plural(solved, 'puzzle')} solved` : `${label}: no data`;
      if (info && info.unique !== info.solved) text += ` (${info.unique} different)`;
      cell.setAttribute('aria-label', text);
      cell.tabIndex = 0;
      const show = () => { readout.textContent = text; };
      cell.addEventListener('mouseenter', show);
      cell.addEventListener('focus', show);
    }
    grid.append(cell);
  }

  $('summary').textContent = !days ? 'No data'
    : `${plural(total, 'puzzle')} solved on ${activeDays} of ${lastDay} days${isCurrent() ? ' so far' : ''}`;
}

// Server status row: is the Python server answering, and are any events
// stuck in the extension's queue waiting to be sent to it?
async function checkServer() {
  const el = $('status');
  const set = (state, label, tip) => {
    el.className = 'status ' + state;
    $('status-text').textContent = label;
    el.title = tip;
  };

  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 4000);
  let health = null;
  try {
    const r = await fetch(`${SERVER}/health`, { signal: ctrl.signal });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    health = await r.json();
  } catch {
    // leave health null
  } finally {
    clearTimeout(timer);
  }

  let queued = 0;
  try { queued = ((await chrome.storage.local.get('queue')).queue || []).length; } catch {}

  if (!health || !health.ok) {
    set('down', 'Python server not reachable',
      `Can’t reach the logger server at ${SERVER}.` +
      (queued ? ` ${plural(queued, 'event')} waiting; they’ll be sent once it’s back.` : '') +
      '\nCheck it with: systemctl --user status chessking-logger');
  } else if (queued) {
    set('waiting', `Server up · ${plural(queued, 'event')} waiting to send`,
      `The Python server is running, but ${plural(queued, 'event')} haven’t been sent yet. ` +
      'The extension retries every minute.');
  } else {
    set('ok', 'Server connected',
      `Python backend is up and running.\n${Number(health.events).toLocaleString()} events stored. ` +
      'No events waiting to send.');
  }
}

// 15-minute timer. The end time lives in extension storage and a chrome.alarm
// fires at that moment, so the timer keeps running after the popup closes;
// background.js shows a notification when it's done.
const TIMER_MS = 15 * 60 * 1000;
let tick = null;

$('timer-start').addEventListener('click', async () => {
  const endsAt = Date.now() + TIMER_MS;
  await chrome.storage.local.set({ timer: { endsAt } });
  await chrome.alarms.create('puzzle-timer', { when: endsAt });
  showTimer(endsAt);
});
$('timer-cancel').addEventListener('click', async () => {
  await chrome.alarms.clear('puzzle-timer');
  await chrome.storage.local.remove('timer');
  showTimer(null);
});

function showTimer(endsAt) {
  clearInterval(tick);
  const running = endsAt && endsAt > Date.now();
  $('timer').classList.toggle('running', !!running);
  $('timer-start').hidden = !!running;
  $('timer-cancel').hidden = !running;
  if (!running) { $('timer-text').textContent = '15-minute timer'; return; }
  const update = () => {
    const left = Math.max(0, Math.ceil((endsAt - Date.now()) / 1000));
    $('timer-text').textContent = `${Math.floor(left / 60)}:${pad(left % 60)} left`;
    if (!left) showTimer(null);
  };
  update();
  tick = setInterval(update, 250);
}

chrome.storage.local.get('timer').then(({ timer }) => showTimer(timer && timer.endsAt));

load();
checkServer();
