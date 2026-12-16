# What the logger stores

**Status: draft.** This reflects what the first recon session (Dec 16, 2026)
showed about how Chess King Learn works. The parts about individual moves are
still provisional until we confirm how to capture them from the page.

## The short version

Every time you open a puzzle, the logger records:

- **which puzzle it was**: course, lesson and puzzle ID
- **the starting position**, as a FEN
- **everything Chess King sent about that puzzle**, kept in full. That
  includes the solution tree, the commentary and the scoring rules.
- **each move you played**, when you played it, and whether it was right or
  wrong
- **any hint the site showed you**. On this course, hints seem to appear
  after a wrong move rather than from a hint button.
- **how it ended**: solved or abandoned, the points you earned, the time the
  site recorded, and your rating afterwards

On top of that, it keeps a raw copy of every puzzle-related request and
response, so nothing is lost if we later want a field we didn't plan for.

Nothing is trimmed for now. We can decide later what to drop.

## Where the data comes from

| What | Source |
|---|---|
| Course, lesson and puzzle IDs | The page address (for example `course/8 … lesson=p13;task=215`) and every request the site makes |
| Starting position (FEN) and solution | The site's "load puzzle" request (`/learning/course/lesson/task`) |
| Solved, points and time | The site's "puzzle solved" request (`/learning/course/task/solve`) |
| Your individual moves and hints | **Not sent to Chess King's server.** The site checks your moves inside the browser, so we have to read them from the page itself. *(Still to confirm.)* |
| Abandoned | Inferred: you opened a puzzle and moved on, or closed the tab, without a "solved" request |

## The tables

The data lives in one SQLite database file, split into six tables.

### 1. `sessions`: one row each time you start using the site

A session begins when you open Chess King Learn with the logger running. It
ends when you close the tab or have been idle for a long time.

- session ID
- start and end time
- logger version and browser details, useful when debugging old data

### 2. `tasks`: one row per puzzle you've ever opened

This is the logger's knowledge of each puzzle, filled in from the site's
"load puzzle" response. If you open the same puzzle again, the row is updated
instead of duplicated.

- course ID, lesson ID, puzzle ID
- lesson type (for example "practice")
- starting FEN
- the most points available and the puzzle's difficulty rating, as reported
  by the site
- the full puzzle content as the site sent it (XML: solution lines, wrong-move
  responses, commentary, scoring settings)
- first and last time you opened it

### 3. `attempts`: one row each time you work on a puzzle

This is the main table for analysis. Opening a puzzle starts an attempt, and
solving it or leaving it ends the attempt.

- which session and which puzzle
- when you opened it, when you made your first move, when it ended
- **outcome**: `solved`, `abandoned`, or `unknown` (for example if the
  browser crashed)
- points earned vs. points available
- the solve time as the site itself recorded it, in seconds
- number of moves, wrong moves and hints shown
- your rating after the attempt, if the site reported it

From these you can calculate **time to first move** (first move minus
opened) and **time to solve** (ended minus opened) directly.

### 4. `moves`: one row per move inside an attempt

- which attempt, and the move number within it
- the time of the move
- the move itself, in the site's notation
- the position before and after (FEN)
- whether it was **your** move or the site's reply
- whether your move was **correct or incorrect**
- any hint or comment the site showed in response

*(Provisional: this depends on the next recon step.)*

### 5. `events`: an append-only timeline of everything

Every event the extension sees gets one row, in order: puzzle loaded, move
played, hint shown, puzzle solved, puzzle abandoned, page viewed. Each row has
a timestamp, the session, the course/lesson/puzzle IDs and the full event
details.

The tables above are built from this timeline. If we ever change how attempts
or moves are worked out, we can rebuild them from here without losing
anything.

### 6. `network_log`: raw copies of the site's puzzle traffic

This holds the full request and response for every Chess King call under
`/learning/`: method, path, what was sent, what came back, and when. It
does **not** include cookies, login tokens or other headers.

## Things to know

- **Puzzle IDs are not the numbers on the grid.** The grid shows 1-199, but
  the site's IDs were 215, 217, 219 and 220 for consecutive puzzles. The step
  of 2 may be a pattern in this course or a coincidence. We store the site's
  ID and, if we can read it, the grid number too.
- **Nothing assumes a single course.** Every row carries the course ID, and
  IDs are stored as text, because other courses may number things differently
  (lesson IDs already appear as both `13` and `p13`).
- **Adding fields is cheap.** Each table has an `extra` column for new data,
  and the raw `events` and `network_log` tables keep everything, so new
  fields can be pulled out later.
- **Everything stays on your computer.** The extension sends data only to the
  small local server, which writes the SQLite file.
