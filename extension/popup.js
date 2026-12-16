// Toolbar popup: this month as a calendar, each day shaded by how many
// puzzles you solved. Data comes from the local server's /stats/daily.
const SERVER = 'http://127.0.0.1:8765';
const BINS = [1, 5, 15, 30]; // lower bounds of bins 1-4 (matches the legend)

const pad = (n) => String(n).padStart(2, '0');
const binOf = (n) => BINS.reduce((b, min, i) => (n >= min ? i + 1 : b), 0);
const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

const now = new Date();
const year = now.getFullYear();
const month = now.getMonth(); // 0-based
const monthKey = `${year}-${pad(month + 1)}`;
const daysInMonth = new Date(year, month + 1, 0).getDate();
const today = now.getDate();

document.getElementById('month').textContent =
  now.toLocaleDateString(undefined, { month: 'long', year: 'numeric' });

async function load() {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 4000);
  try {
    const r = await fetch(`${SERVER}/stats/daily?month=${monthKey}`, { signal: ctrl.signal });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    render((await r.json()).days || {});
  } catch (e) {
    render(null);
    const err = document.getElementById('error');
    err.hidden = false;
    err.innerHTML = 'Can’t reach the local logger server. Check it with ' +
      '<code>systemctl --user status chessking-logger</code>';
  } finally {
    clearTimeout(timer);
  }
}

function render(days) {
  const grid = document.getElementById('grid');
  const readout = document.getElementById('readout');
  grid.replaceChildren();

  const firstWeekday = new Date(year, month, 1).getDay();
  for (let i = 0; i < firstWeekday; i++) {
    const blank = document.createElement('div');
    blank.className = 'day blank';
    blank.setAttribute('aria-hidden', 'true');
    grid.append(blank);
  }

  let activeDays = 0, total = 0;
  for (let d = 1; d <= daysInMonth; d++) {
    const date = new Date(year, month, d);
    const label = date.toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' });
    const info = days && days[`${monthKey}-${pad(d)}`];
    const solved = info ? info.solved : 0;
    const cell = document.createElement('div');
    cell.className = 'day';
    cell.textContent = d;
    cell.setAttribute('role', 'gridcell');

    if (d > today) {
      cell.classList.add('future');
      cell.setAttribute('aria-label', `${label}: upcoming`);
    } else {
      if (d === today) cell.classList.add('today');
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
  grid.addEventListener('mouseleave', () => { readout.innerHTML = '&nbsp;'; });

  document.getElementById('summary').textContent = days
    ? `${plural(total, 'puzzle')} solved on ${activeDays} of ${today} days so far`
    : 'No data';
}

load();
