# Chess King Puzzle Logger

Records your own puzzle sessions on [Chess King Learn](https://learn.chessking.com)
(the puzzles you open, every move you try, wrong moves and the hints they
trigger, solves, points and timing) into a SQLite database on this computer.

- `RECON.md`: how the site works, and why the logger hooks what it hooks
- `SCHEMA.md`: what is stored, in plain English

## Scope

- **Personal use only.** It passively records your own sessions as you solve.
  It never crawls, bulk-downloads or exports course content on its own.
- **Data stays on this computer.**
- **Not tied to one course.** Every row carries the course ID, and IDs are
  stored as text, because lesson and puzzle numbering may differ between courses.
- The data's eventual use is undecided, so the schema stays general and the
  raw events are kept in full.

Open questions:
- Whether Chess King's terms of service restrict client-side logging like this.
- Which Ivashchenko course(s) are owned (Vol 1, Vol 2, or a combined course)
  and their exercise counts. Logging so far is all course 8.

## How it fits together

```
Chess King page ──► extension/inject.js     watches puzzle requests + the board's event bus
                    extension/content.js    passes events to the extension
                    extension/background.js queues them, adds a session ID, sends them to ↓
                    extension/popup.*       toolbar popup: this month's puzzle calendar
server/ckserver.py  (127.0.0.1:8765)        stores raw events, works out attempts and moves
data/chessking.sqlite3                      the database (not tracked in Git)
server/cktool.py                            look at, export or rebuild the data
```

Nothing leaves your computer. The extension runs only on `learn.chessking.com`
and talks only to the local server. Login tokens are stripped before storage.

## Setup (once)

**1. Start the server automatically at login**

```bash
service/install-service.sh
```

This installs a systemd user service (`~/.config/systemd/user/chessking-logger.service`).
Useful commands:

```bash
systemctl --user status chessking-logger      # is it running?
journalctl --user -u chessking-logger -f      # live log
service/install-service.sh --remove           # uninstall
```

To run it by hand instead: `python3 server/ckserver.py`

**2. Load the extension in Chrome**

1. Go to `chrome://extensions`
2. Turn on **Developer mode** (top right)
3. Click **Load unpacked** and choose this project's `extension/` folder
4. Refresh any open Chess King tabs

Click the toolbar icon to see a monthly calendar (‹ › or PageUp/PageDown to
change month): each day is shaded by how
many puzzles you solved (it reads from the local server, so the server must be
running).

The bottom of the popup shows the server status: a green check means the
Python server is answering and no events are waiting; amber means it's up but
some events haven't been sent yet; red means it can't be reached. Hover over
it for details.

If the toolbar icon shows a red number, that many events are waiting because the
server isn't reachable. They'll be sent once it's back.

The toolbar icon is drawn by `tools/make_icons.py` (colours and shape are
settings at the top of the file). Run `python3 tools/make_icons.py` to rewrite
`extension/icons/`; it needs Google Chrome and Pillow.

After changing extension code: click the reload icon on the extension's card
in `chrome://extensions`, then refresh the Chess King tab.

## Looking at the data

```bash
cd server
python3 cktool.py summary              # totals
python3 cktool.py attempts -n 20       # recent attempts
python3 cktool.py moves 12             # moves in attempt 12
python3 cktool.py export attempts_readable -o ../exports/attempts.csv
python3 cktool.py sql "SELECT outcome, COUNT(*) FROM attempts GROUP BY outcome"
python3 cktool.py rebuild              # recompute everything from raw events
```

`rebuild` is safe to run at any time: the raw `events` table is never
changed, and every other table is recomputed from it. Run it after changing
`server/cklogger/processor.py`. Stop the service first so nothing writes during
the rebuild.

## Tests

```bash
cd server && python3 -m unittest discover tests
```

## Notes

- The database lives on the NAS share with this project. That share rejects
  SQLite's normal file locks (every write fails with "database is locked"), so
  the logger uses SQLite's `unix-dotfile` locking, which locks with a
  `chessking.sqlite3.lock` folder instead. To open the database in another tool
  (DB Browser, pandas, etc.), open it the same way, e.g. Python:
  `sqlite3.connect("file:data/chessking.sqlite3?vfs=unix-dotfile", uri=True)`.
  A plain open may report "database is locked".
- If a process ever crashes mid-write and leaves `data/chessking.sqlite3.lock`
  behind, the server removes it on its next start if it's over 2 minutes old.
  You can also delete it by hand while nothing is running.
- The logger depends on Chess King's page internals (`app.taskController`,
  the board's `fireEvent`). If the site changes, the network capture should
  keep working, and the board hooks fail quietly without breaking the site.
  `cktool.py sql "SELECT name, COUNT(*) FROM events GROUP BY name"` shows
  what's still arriving.
