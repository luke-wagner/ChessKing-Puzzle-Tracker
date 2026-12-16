# What the logger stores

This is based on the recon sessions of Dec 16, 2026 (details in `RECON.md`)
and matches the code in `server/cklogger/db.py`.

## The short version

Every time you open a puzzle, the logger records:

- **which puzzle it was**: course, lesson, puzzle ID and its position on the
  lesson grid
- **the starting position**, as a FEN
- **everything Chess King sent about that puzzle**, kept in full. That
  includes the solution tree, the commentary and the scoring rules.
- **each move you played**, when you played it, and whether it was right or
  wrong
- **the hint the site showed you after a wrong move**. This course has no hint
  button: a wrong move makes the site play out why it fails and show a comment.
- **how it ended**: solved, abandoned or skipped, the points you earned, the
  time the site recorded, and your rating afterwards

On top of that, it keeps every raw event the extension saw, so nothing is lost
if we later want something we didn't plan for. Nothing is trimmed for now.

## Where the data comes from

| What | Source |
|---|---|
| Course, lesson and puzzle IDs | The page address (for example `course/8 … lesson=p13;task=215`), the site's requests, and its board events (`"220@8"` = puzzle 220, course 8) |
| Position on the grid | The page's own puzzle list |
| Starting position (FEN) and solution | The site's "load puzzle" request (`/learning/course/lesson/task`) |
| Each move, right or wrong | The page's board events. Chess King's server never sees individual moves. |
| Hints | Wrong-move refutations come from board events. The hint *text* is read from what's shown on screen. |
| Solved, points and time | The board's "solved" event and the site's "puzzle solved" request (`/learning/course/task/solve`) |
| Rating | The server's reply to the "puzzle solved" request |

## The tables

All times are stored as milliseconds since 1970 (`*_ms` columns). The
`attempts_readable` view shows them as normal dates and seconds.

### 1. `events`: the raw timeline (source of truth)

There's one row for everything the extension saw, in order. It records:
- puzzle loads and solves (`network`)
- moves and other board activity (`board`)
- text shown on screen (`ui`)
- page opened, hidden or closed (`page`)

Each row has the time, the session, the page load it came from, the
course/lesson/puzzle IDs and the full details as JSON.

Every table below is calculated from this one. `cktool.py rebuild` throws the
others away and recalculates them, so improving the logic later never loses
data.

### 2. `sessions`: one row per sitting

A session starts with your first puzzle activity and ends after 30 minutes
without any. Each row stores the start and end time, how many events it
contained, the extension version and your browser details.

### 3. `tasks`: one row per puzzle you've ever opened

Reopening a puzzle updates the same row and increments `times_loaded`. Each
row stores:
- course, lesson and puzzle ID, lesson type ("practice") and grid position
- starting FEN
- the most points available and the puzzle's difficulty rating, as the site
  reports them
- the full puzzle content (XML) and the full "load puzzle" response
- the first and last time you opened it

### 4. `attempts`: one row each time you work on a puzzle

This is the main table for analysis. Each row stores:
- which session and which puzzle (including its grid position)
- when you opened it, made your first move, and when it ended
- **outcome**:
  - `solved`
  - `abandoned`: you moved at least once, then left
  - `skipped`: opened but never moved
  - `in_progress`: still open
- **end reason**:
  - `solved`
  - `next_task_loaded`
  - `page_closed`
  - `replay`
  - `switched_task`
  - `idle_timeout`: no activity for 6 hours
- points earned vs. points available, and the site's "success" percentage
- the solve time as the site recorded it (seconds since the puzzle opened)
- number of moves, wrong moves and hints shown
- your rating afterwards and how much it changed
- `opened_inferred`: set to 1 if the logger missed the puzzle loading (for
  example if the extension was reloaded mid-puzzle). The open time is then
  your first activity instead.

**Time to first move** and **time to end** appear directly in
`attempts_readable`.

### 5. `moves`: one row per move *you* played

Each row stores:
- which attempt, and the move number within it
- the time of the move
- the move (`f5g5`), the from/to squares, the piece, and any piece captured
- the position before the move (FEN)
- the site's raw `status` (0 wrong, 50 partial credit, 100 correct) and
  `is_correct` (1 for any status above 0)
- whether the site played out a refutation in response
- the hint text shown on screen after a wrong move. On this course, that's
  mostly annotation symbols like `??` or `?!`, not written advice.

The site's replies (its own moves in a line, refutation animations) are kept
in `events` but aren't rows here. The site doesn't report the position after
your move, so it isn't stored directly. It can be worked out later from
`fen_before` plus the move.

### 6. `network_log`: raw copies of the site's puzzle traffic

This holds every Chess King request under `/learning/`: method, path, what was
sent, what came back, status, timing. It does **not** include cookies, login
or security tokens, or other headers.

## Things to know

- **Puzzle IDs are not the numbers on the grid.** Grid puzzles #1-5 had
  site IDs 215, 217, 219, 220 and 223. `grid_index` counts from 0, and
  `attempts_readable.grid_number` is the number you see on screen.
- **Nothing assumes a single course.** Every row carries the course ID, and
  IDs are stored as text because other courses may number things differently.
  The lesson appears as `p13` in the address but `13` in the site's data.
- **Adding fields is cheap.** Each table has an `extra` column, and the raw
  `events` table keeps everything, so new fields can be pulled out later.
- **Rating only changes on a first solve.** Re-solving a puzzle within 24
  hours (and possibly ever) leaves it unchanged, so `rating_change` is often 0.
- **Everything stays on your computer**, in `data/chessking.sqlite3` (not
  tracked in Git).
