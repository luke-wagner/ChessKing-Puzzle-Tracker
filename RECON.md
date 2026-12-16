# Recon findings: Chess King Learn (Dec 16, 2026)

Done with Claude in Chrome on course 8, lesson p13, puzzles 215-223, by
hooking network calls and the page's own board event bus in a live tab.

## Identifiers

- Page address: `/learning/course/8/tasks#lesson=p13;task=220`
- Board events identify a puzzle as `"220@8"` (task@course).
- Requests send `courseId=8, lessonId=13, lessonType=practice`. The `p` in
  `p13` appears to mean "practice".
- Puzzle IDs are **not** grid numbers and have gaps: grid #1-5 were
  215, 217, 219, 220, 223. The grid position comes from
  `app.taskController.vm.taskList` (each item has `id` and `index`).

## Network (server sees only load and solve)

| Request | When | Useful contents |
|---|---|---|
| `POST /learning/course/lesson/task` | Each puzzle opened | `task.content` XML: starting FEN (`<line fen>`), full solution tree, wrong-move refutations (`movekind kind="refutation"`), scoring (`<start totalscore time ideascore movescore>`), comment string IDs (`CVal0 val="29994,127"`); also `points`, `rating` |
| `POST /learning/course/task/solve` | Puzzle solved | Sent: `courseId, taskId, points, time` (seconds since the puzzle opened). Reply: `newRating, ratingChange` |

- There is no request for individual moves, wrong moves or abandoning, and
  no WebSocket traffic for puzzles.
- Bodies are form-encoded and include an anti-forgery token, which must
  **never** be stored.
- `/clmap/...` fetches are analytics pings and can be ignored.

## Board event bus (where moves live)

`app.taskController.vm.cc.events.fireEvent(name, data)` is shared through
the prototype by every board on the page. Wrapping it catches:

| Event | Data |
|---|---|
| `taskStarted` | `{id: "220@8"}`, fired on the **first move**, not on load |
| `moveAttemptedByPlayer` | `{from, to, board, source}`: raw squares |
| `taskMoveStats` | `{id, fen, answerToken: "f5g5", status}`: one per player move. `fen` is the position before the move. `status` was `0` for a wrong move and `100` for the solving move. |
| `afterMoveSequenceDone` | After a wrong move, `tutorsBefore` contains `<movekind kind="refutation" type="advantage">`, meaning the site plays out why the move fails |
| `taskSolveStats` | `{id, time, points, success, overlay: {result, points: "Score: 10 / 20"}}` |
| `taskNext` | Moving on to the next puzzle |

## Hints

The course has no hint button. A wrong move triggers a refutation line and a
comment. Comments are stored as string IDs in the XML, so the readable hint
text exists only in the rendered page and has to be read from the DOM when
it appears.

## Confirmed by the first real session (Dec 16, 2026, 53 puzzles)

- **Move status:** `0` = wrong, `100` = correct (any correct move, not just
  the final one), `50` = partial credit (seen once, mid-puzzle, with no
  refutation and full points for the puzzle).
- **Event order is not intuitive.** Per player move, after
  `moveAttemptedByPlayer`:

  | Move | Order |
  |---|---|
  | Solving move | `taskSolveStats` → `taskMoveStats(100)` |
  | Correct, not final | `taskMoveStats(100)` → site reply (`moveSet`, `afterMoveSequenceDone`) |
  | Wrong | `afterMoveSequenceDone` → `taskMoveStats(0)` → refutation line (repeated `moveSet`/`afterMoveSequenceDone`) |

- **Every `afterMoveSequenceDone` mentions "refutation"**, because the whole
  solution tree rides along. Only a sequence following a wrong move is a
  refutation.
- **The "hint" is mostly symbols.** After a wrong move, the visible comment
  area (`cc-notation__comments`) shows annotation glyphs such as `??`, `?!` and
  `±`, sometimes with the source game ("Alekhin - Rubinstein, San Remo
  1931"), rather than prose advice.
- **Rating only moves on first solves.** The solved overlay said "Evaluation
  and rating haven't changed. At least 24 hours must pass…" on re-solves, and
  `ratingChange` was 0 throughout.
- The page reopens on the last puzzle you viewed, so a session usually starts
  with a `skipped` attempt if you then pick a different puzzle.

## Still unconfirmed

- Whether other courses use the same event bus. Assume yes, but log the
  course ID and keep raw data either way.
