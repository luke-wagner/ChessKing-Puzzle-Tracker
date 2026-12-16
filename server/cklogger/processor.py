"""Turns raw browser events into sessions, tasks, attempts, moves and network rows.

Behaviour is based on recon of learn.chessking.com (see RECON.md):

- POST /learning/course/lesson/task  -> a puzzle was opened (FEN + full content)
- board event taskMoveStats           -> one of your moves (status 0 = wrong, 50 = partial
                                        credit, 100 = correct)
- board event afterMoveSequenceDone   -> the site played a sequence; after a wrong move
                                        that's the refutation (the "hint")
- board event taskSolveStats          -> puzzle solved (points, time). Fires *before* the
                                        solving move's taskMoveStats.
- POST /learning/course/task/solve    -> server confirms the solve and returns your rating

`process` must be deterministic given events in insertion order, so derived
tables can be rebuilt from `events` at any time.
"""

import json
import re
import sqlite3

from .privacy import scrub

FEN_ATTR = re.compile(r'fen="([^"]+)"')
TASK_REF = re.compile(r"^\s*([^@\s]+)@([^@\s]+)\s*$")  # "220@8" -> task 220, course 8
SCORE = re.compile(r"(\d+)\s*/\s*(\d+)")

LOAD_TASK_PATH = "/learning/course/lesson/task"
SOLVE_PATH = "/learning/course/task/solve"

IDLE_TIMEOUT_MS = 6 * 60 * 60 * 1000
MOVE_LOOKBACK_MS = 3000   # moveAttemptedByPlayer fires just before taskMoveStats
HINT_WINDOW_MS = 15000    # visible text this soon after a wrong move counts as its hint
SOLVED_GRACE_MS = 10000   # the solving move's event arrives just after "solved"


def process(conn: sqlite3.Connection, ev: dict) -> None:
    _upsert_session(conn, ev)
    kind, name = ev["kind"], ev["name"]
    if kind == "network":
        _network(conn, ev)
    elif kind == "board":
        handler = BOARD_HANDLERS.get(name)
        if handler:
            handler(conn, ev)
    elif kind == "ui" and name == "visible_text":
        _visible_text(conn, ev)
    elif kind == "page" and name == "page_unload":
        a = _open_attempt(conn, ev["page_id"])
        if a:
            _close(conn, a, "page_closed", ev["ts_ms"])


def sweep_idle(conn: sqlite3.Connection, now_ms: int) -> int:
    """Close attempts with no activity for IDLE_TIMEOUT_MS. Returns how many."""
    rows = conn.execute(
        "SELECT * FROM attempts WHERE outcome = 'in_progress' AND last_activity_ms < ?",
        (now_ms - IDLE_TIMEOUT_MS,),
    ).fetchall()
    for a in rows:
        _close(conn, a, "idle_timeout", a["last_activity_ms"])
    return len(rows)


# --- sessions -------------------------------------------------------------

def _upsert_session(conn, ev):
    if not ev.get("session_id"):
        return
    data = ev.get("data") or {}
    ua = data.get("user_agent") if ev["kind"] == "page" and isinstance(data, dict) else None
    conn.execute(
        """INSERT INTO sessions (session_id, started_ms, ended_ms, event_count, extension_version, user_agent)
           VALUES (?, ?, ?, 1, ?, ?)
           ON CONFLICT(session_id) DO UPDATE SET
             started_ms = MIN(started_ms, excluded.started_ms),
             ended_ms = MAX(ended_ms, excluded.ended_ms),
             event_count = event_count + 1,
             extension_version = COALESCE(excluded.extension_version, extension_version),
             user_agent = COALESCE(excluded.user_agent, user_agent)""",
        (ev["session_id"], ev["ts_ms"], ev["ts_ms"], ev.get("ext_version"), ua),
    )


# --- network --------------------------------------------------------------

def _network(conn, ev):
    d = ev.get("data") or {}
    path = d.get("path") or ev["name"]
    req = scrub(d.get("request_body"))
    conn.execute(
        """INSERT OR IGNORE INTO network_log
           (event_id, session_id, page_id, ts_ms, method, path, query, status,
            request_body, response_body, duration_ms)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            ev["event_id"], ev.get("session_id"), ev.get("page_id"), ev["ts_ms"],
            d.get("method"), path, _json(scrub(d.get("query"))), d.get("status"),
            _json(req), d.get("response_body"), d.get("duration_ms"),
        ),
    )
    if d.get("status") != 200:
        return
    resp = _parse_json(d.get("response_body"))
    if path.endswith(LOAD_TASK_PATH) and isinstance(resp, dict):
        _task_loaded(conn, ev, resp, d.get("started_ms") or ev["ts_ms"])
    elif path.endswith(SOLVE_PATH) and isinstance(req, dict):
        _solve_confirmed(conn, ev, req, resp if isinstance(resp, dict) else {})


def _task_loaded(conn, ev, resp, opened_ms):
    task = resp.get("task")
    if not isinstance(task, dict) or task.get("id") is None:
        return
    course_id = _s(task.get("courseId", resp.get("courseId")))
    task_id = _s(task["id"])
    lesson_id = _s(resp.get("lessonId"))
    content = task.get("content")
    if isinstance(content, str) and content.startswith('"'):
        content = _parse_json(content) or content
    fen = None
    if isinstance(content, str):
        m = FEN_ATTR.search(content)
        fen = m.group(1) if m else None
    grid_index = ev.get("grid_index") if _s(ev.get("task_id")) == task_id else None

    conn.execute(
        """INSERT INTO tasks (course_id, task_id, lesson_id, lesson_type, grid_index, start_fen,
                              max_points, difficulty_rating, content_xml, raw_json,
                              first_seen_ms, last_seen_ms, times_loaded)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
           ON CONFLICT(course_id, task_id) DO UPDATE SET
             lesson_id = COALESCE(excluded.lesson_id, lesson_id),
             lesson_type = COALESCE(excluded.lesson_type, lesson_type),
             grid_index = COALESCE(excluded.grid_index, grid_index),
             start_fen = COALESCE(excluded.start_fen, start_fen),
             max_points = COALESCE(excluded.max_points, max_points),
             difficulty_rating = COALESCE(excluded.difficulty_rating, difficulty_rating),
             content_xml = COALESCE(excluded.content_xml, content_xml),
             raw_json = excluded.raw_json,
             last_seen_ms = excluded.last_seen_ms,
             times_loaded = times_loaded + 1""",
        (
            course_id, task_id, lesson_id, resp.get("lessonType") or task.get("type"), grid_index, fen,
            task.get("points"), task.get("rating"), content if isinstance(content, str) else None,
            json.dumps(resp), ev["ts_ms"], ev["ts_ms"],
        ),
    )

    a = _open_attempt(conn, ev["page_id"])
    if a and a["course_id"] == course_id and a["task_id"] == task_id and a["move_count"] == 0:
        return  # same puzzle loaded again before any move: keep the attempt
    if a:
        _close(conn, a, "next_task_loaded", opened_ms)
    _start_attempt(conn, ev, course_id, task_id, lesson_id, grid_index, opened_ms, inferred=False)


def _solve_confirmed(conn, ev, req, resp):
    course_id, task_id = _s(req.get("courseId")), _s(req.get("taskId"))
    a = conn.execute(
        """SELECT * FROM attempts WHERE page_id = ? AND course_id = ? AND task_id = ?
           ORDER BY attempt_id DESC LIMIT 1""",
        (ev["page_id"], course_id, task_id),
    ).fetchone()
    if a is None:
        a = _ensure_attempt(conn, ev, course_id, task_id)
    if a["outcome"] != "solved":
        # taskSolveStats was missed; fall back to what the solve request says
        conn.execute(
            """UPDATE attempts SET outcome = 'solved', end_reason = 'solved',
                 ended_ms = COALESCE(ended_ms, ?), points_earned = COALESCE(points_earned, ?),
                 site_time_s = COALESCE(site_time_s, ?), last_activity_ms = ?
               WHERE attempt_id = ?""",
            (ev["ts_ms"], _int(req.get("points")), _int(req.get("time")), ev["ts_ms"], a["attempt_id"]),
        )
    conn.execute(
        "UPDATE attempts SET rating_after = ?, rating_change = ? WHERE attempt_id = ?",
        (_int(resp.get("newRating")), _int(resp.get("ratingChange")), a["attempt_id"]),
    )


# --- board events ---------------------------------------------------------

def _board_task_ref(ev):
    d = ev.get("data") or {}
    m = TASK_REF.match(str(d.get("id", ""))) if isinstance(d, dict) else None
    if m:
        return m.group(2), m.group(1)
    return _s(ev.get("course_id")), _s(ev.get("task_id"))


def _task_started(conn, ev):
    course_id, task_id = _board_task_ref(ev)
    _ensure_attempt(conn, ev, course_id, task_id)


def _task_move(conn, ev):
    d = ev.get("data") or {}
    course_id, task_id = _board_task_ref(ev)
    a = _ensure_attempt(conn, ev, course_id, task_id)
    status = _int(d.get("status"))
    is_correct = None if status is None else int(status != 0)

    detail = {}
    row = conn.execute(
        """SELECT data FROM events WHERE page_id = ? AND kind = 'board'
             AND name = 'moveAttemptedByPlayer' AND ts_ms BETWEEN ? AND ?
           ORDER BY ts_ms DESC, id DESC LIMIT 1""",
        (ev["page_id"], ev["ts_ms"] - MOVE_LOOKBACK_MS, ev["ts_ms"]),
    ).fetchone()
    if row and row["data"]:
        detail = json.loads(row["data"]) or {}

    ts = ev["ts_ms"]
    conn.execute(
        """INSERT INTO moves (attempt_id, ply, ts_ms, move_uci, from_sq, to_sq, piece, captured,
                              fen_before, status, is_correct)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            a["attempt_id"], a["move_count"] + 1, ts, d.get("answerToken"),
            detail.get("from"), detail.get("to"), detail.get("piece"), detail.get("captured"),
            d.get("fen"), status, is_correct,
        ),
    )
    conn.execute(
        """UPDATE attempts SET move_count = move_count + 1,
             wrong_move_count = wrong_move_count + ?,
             first_move_ms = COALESCE(first_move_ms, ?),
             last_activity_ms = MAX(COALESCE(last_activity_ms, 0), ?)
           WHERE attempt_id = ?""",
        (1 if is_correct == 0 else 0, ts, ts, a["attempt_id"]),
    )


def _move_sequence_done(conn, ev):
    # The site plays a sequence after correct moves too (its reply), and the
    # whole solution tree rides along, so "refutation" text alone means
    # nothing. A sequence right after a wrong move is the refutation/hint.
    a = _open_attempt(conn, ev["page_id"])
    m = _last_move(conn, a) if a else None
    if m is None or m["is_correct"] != 0 or m["refutation_shown"]:
        return
    conn.execute("UPDATE moves SET refutation_shown = 1 WHERE move_id = ?", (m["move_id"],))
    conn.execute(
        "UPDATE attempts SET hint_count = hint_count + 1, last_activity_ms = ? WHERE attempt_id = ?",
        (ev["ts_ms"], a["attempt_id"]),
    )


def _task_solved(conn, ev):
    d = ev.get("data") or {}
    course_id, task_id = _board_task_ref(ev)
    a = _ensure_attempt(conn, ev, course_id, task_id)
    max_points = None
    overlay = d.get("overlay") if isinstance(d.get("overlay"), dict) else {}
    m = SCORE.search(str(overlay.get("points", "")))
    if m:
        max_points = int(m.group(2))
    conn.execute(
        """UPDATE attempts SET outcome = 'solved', end_reason = 'solved', ended_ms = ?,
             last_activity_ms = ?, points_earned = ?, site_time_s = ?, success_pct = ?,
             max_points = COALESCE(?, max_points)
           WHERE attempt_id = ?""",
        (
            ev["ts_ms"], ev["ts_ms"], _int(d.get("points")), _int(d.get("time")),
            _int(d.get("success")), max_points, a["attempt_id"],
        ),
    )


def _task_replay(conn, ev):
    course_id, task_id = _board_task_ref(ev)
    a = _open_attempt(conn, ev["page_id"])
    if a:
        _close(conn, a, "replay", ev["ts_ms"])
    if task_id:
        _start_attempt(conn, ev, course_id, task_id, _s(ev.get("lesson_id")),
                       ev.get("grid_index"), ev["ts_ms"], inferred=False)


BOARD_HANDLERS = {
    "taskStarted": _task_started,
    "taskMoveStats": _task_move,
    "afterMoveSequenceDone": _move_sequence_done,
    "taskSolveStats": _task_solved,
    "taskReplay": _task_replay,
}


# --- visible text (hints) -------------------------------------------------

def _visible_text(conn, ev):
    d = ev.get("data") or {}
    texts = [t.get("text") for t in d.get("texts") or [] if isinstance(t, dict) and t.get("text")]
    if not texts:
        return
    a = _open_attempt(conn, ev["page_id"])
    m = _last_move(conn, a) if a else None
    if m is None or m["is_correct"] != 0 or ev["ts_ms"] - m["ts_ms"] > HINT_WINDOW_MS:
        return
    text = "\n".join(texts)
    existing = m["hint_text"] or ""
    if text in existing:
        return
    conn.execute(
        "UPDATE moves SET hint_text = ? WHERE move_id = ?",
        ((existing + "\n---\n" + text) if existing else text, m["move_id"]),
    )


# --- attempts -------------------------------------------------------------

def _open_attempt(conn, page_id):
    return conn.execute(
        """SELECT * FROM attempts WHERE page_id = ? AND outcome = 'in_progress'
           ORDER BY attempt_id DESC LIMIT 1""",
        (page_id,),
    ).fetchone()


def _last_move(conn, a):
    return conn.execute(
        "SELECT * FROM moves WHERE attempt_id = ? ORDER BY ply DESC LIMIT 1",
        (a["attempt_id"],),
    ).fetchone()


def _ensure_attempt(conn, ev, course_id, task_id):
    """Return the open attempt for this puzzle, starting one if the load was missed."""
    a = _open_attempt(conn, ev["page_id"])
    if a and a["course_id"] == course_id and a["task_id"] == task_id:
        return a
    # The site fires taskSolveStats *before* the solving move's taskMoveStats,
    # so that move arrives just after its attempt was closed as solved.
    just_solved = conn.execute(
        """SELECT * FROM attempts WHERE page_id = ? AND course_id = ? AND task_id = ?
             AND outcome = 'solved' AND ? - ended_ms BETWEEN 0 AND ?
           ORDER BY attempt_id DESC LIMIT 1""",
        (ev["page_id"], course_id, task_id, ev["ts_ms"], SOLVED_GRACE_MS),
    ).fetchone()
    if just_solved:
        return just_solved
    if a:
        _close(conn, a, "switched_task", ev["ts_ms"])
    attempt_id = _start_attempt(conn, ev, course_id, task_id, _s(ev.get("lesson_id")),
                                ev.get("grid_index"), ev["ts_ms"], inferred=True)
    return conn.execute("SELECT * FROM attempts WHERE attempt_id = ?", (attempt_id,)).fetchone()


def _start_attempt(conn, ev, course_id, task_id, lesson_id, grid_index, opened_ms, inferred):
    cur = conn.execute(
        """INSERT INTO attempts (session_id, page_id, course_id, lesson_id, task_id, grid_index,
                                 opened_ms, opened_inferred, last_activity_ms)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (ev.get("session_id"), ev["page_id"], course_id, lesson_id, task_id, grid_index,
         opened_ms, int(inferred), opened_ms),
    )
    return cur.lastrowid


def _close(conn, a, reason, ts_ms):
    """End an unsolved attempt: abandoned if you moved, skipped if you didn't."""
    outcome = "abandoned" if a["move_count"] > 0 else "skipped"
    conn.execute(
        """UPDATE attempts SET outcome = ?, end_reason = ?, ended_ms = COALESCE(ended_ms, ?)
           WHERE attempt_id = ? AND outcome = 'in_progress'""",
        (outcome, reason, ts_ms, a["attempt_id"]),
    )


# --- helpers --------------------------------------------------------------

def _parse_json(s):
    if not isinstance(s, str):
        return None
    try:
        return json.loads(s)
    except ValueError:
        return None


def _json(v):
    return None if v is None else json.dumps(v)


def _s(v):
    return None if v is None else str(v)


def _int(v):
    try:
        return None if v is None or v == "" else int(float(v))
    except (TypeError, ValueError):
        return None
