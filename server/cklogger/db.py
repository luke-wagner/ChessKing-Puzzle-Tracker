"""SQLite schema and connection helpers.

`events` is the append-only source of truth. Every other table is derived
from it by `processor.process` and can be rebuilt with `cktool.py rebuild`.
"""

import json
import os
import sqlite3
import time
from pathlib import Path

from .privacy import scrub

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB_PATH = REPO_ROOT / "data" / "chessking.sqlite3"

DERIVED_TABLES = ("moves", "attempts", "tasks", "network_log", "sessions")

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id            INTEGER PRIMARY KEY,
    event_id      TEXT NOT NULL UNIQUE,   -- UUID generated in the browser
    session_id    TEXT,
    page_id       TEXT,                   -- one per page load (tab + reload)
    tab_id        INTEGER,
    ts_ms         INTEGER NOT NULL,       -- when it happened, epoch ms
    received_ms   INTEGER NOT NULL,       -- when the server stored it
    kind          TEXT NOT NULL,          -- page | network | board | ui
    name          TEXT NOT NULL,          -- e.g. taskMoveStats, /learning/course/task/solve
    course_id     TEXT,
    lesson_id     TEXT,
    task_id       TEXT,
    grid_index    INTEGER,
    url           TEXT,
    ext_version   TEXT,
    data          TEXT,                   -- JSON payload
    process_error TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_page ON events(page_id, kind, name, ts_ms);
CREATE INDEX IF NOT EXISTS idx_events_task ON events(course_id, task_id);

CREATE TABLE IF NOT EXISTS sessions (
    session_id        TEXT PRIMARY KEY,
    started_ms        INTEGER,
    ended_ms          INTEGER,
    event_count       INTEGER NOT NULL DEFAULT 0,
    extension_version TEXT,
    user_agent        TEXT,
    extra             TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
    course_id         TEXT NOT NULL,
    task_id           TEXT NOT NULL,
    lesson_id         TEXT,
    lesson_type       TEXT,
    grid_index        INTEGER,           -- 0-based position in the lesson grid
    start_fen         TEXT,
    max_points        INTEGER,
    difficulty_rating INTEGER,
    content_xml       TEXT,              -- full puzzle content as sent by the site
    raw_json          TEXT,              -- full "load puzzle" response
    first_seen_ms     INTEGER,
    last_seen_ms      INTEGER,
    times_loaded      INTEGER NOT NULL DEFAULT 0,
    extra             TEXT,
    PRIMARY KEY (course_id, task_id)
);

CREATE TABLE IF NOT EXISTS attempts (
    attempt_id       INTEGER PRIMARY KEY,
    session_id       TEXT,
    page_id          TEXT,
    course_id        TEXT,
    lesson_id        TEXT,
    task_id          TEXT,
    grid_index       INTEGER,
    opened_ms        INTEGER,
    opened_inferred  INTEGER NOT NULL DEFAULT 0, -- 1 = load not seen, opened_ms is first activity
    first_move_ms    INTEGER,
    ended_ms         INTEGER,
    last_activity_ms INTEGER,
    outcome          TEXT NOT NULL DEFAULT 'in_progress', -- in_progress | solved | abandoned | skipped
    end_reason       TEXT,
    points_earned    INTEGER,
    max_points       INTEGER,
    site_time_s      INTEGER,            -- solve time as the site reported it
    success_pct      INTEGER,
    move_count       INTEGER NOT NULL DEFAULT 0,
    wrong_move_count INTEGER NOT NULL DEFAULT 0,
    hint_count       INTEGER NOT NULL DEFAULT 0,
    rating_after     INTEGER,
    rating_change    INTEGER,
    extra            TEXT
);
CREATE INDEX IF NOT EXISTS idx_attempts_page ON attempts(page_id, outcome);
CREATE INDEX IF NOT EXISTS idx_attempts_task ON attempts(course_id, task_id);

CREATE TABLE IF NOT EXISTS moves (
    move_id          INTEGER PRIMARY KEY,
    attempt_id       INTEGER NOT NULL REFERENCES attempts(attempt_id),
    ply              INTEGER NOT NULL,   -- 1 = your first move in this attempt
    ts_ms            INTEGER NOT NULL,
    move_uci         TEXT,               -- e.g. f5g5
    from_sq          TEXT,
    to_sq            TEXT,
    piece            TEXT,
    captured         TEXT,
    fen_before       TEXT,
    status           INTEGER,            -- raw site value: 0 wrong, 100 solved
    is_correct       INTEGER,
    refutation_shown INTEGER NOT NULL DEFAULT 0,
    hint_text        TEXT,
    extra            TEXT
);
CREATE INDEX IF NOT EXISTS idx_moves_attempt ON moves(attempt_id, ply);

CREATE TABLE IF NOT EXISTS network_log (
    id            INTEGER PRIMARY KEY,
    event_id      TEXT UNIQUE,
    session_id    TEXT,
    page_id       TEXT,
    ts_ms         INTEGER,
    method        TEXT,
    path          TEXT,
    query         TEXT,
    status        INTEGER,
    request_body  TEXT,
    response_body TEXT,
    duration_ms   INTEGER,
    extra         TEXT
);

CREATE VIEW IF NOT EXISTS attempts_readable AS
SELECT
    a.attempt_id,
    datetime(a.opened_ms / 1000, 'unixepoch', 'localtime') AS opened_at,
    a.course_id, a.lesson_id, a.task_id,
    a.grid_index + 1 AS grid_number,
    a.outcome, a.end_reason,
    ROUND((a.first_move_ms - a.opened_ms) / 1000.0, 1) AS time_to_first_move_s,
    ROUND((a.ended_ms - a.opened_ms) / 1000.0, 1)      AS time_to_end_s,
    a.site_time_s,
    a.points_earned, a.max_points,
    a.move_count, a.wrong_move_count, a.hint_count,
    a.rating_after, a.rating_change,
    t.start_fen,
    a.session_id
FROM attempts a
LEFT JOIN tasks t USING (course_id, task_id);
"""


def db_path() -> Path:
    return Path(os.environ.get("CK_DB_PATH", DEFAULT_DB_PATH))


def connect(path=None) -> sqlite3.Connection:
    if str(path) == ":memory:":
        conn = sqlite3.connect(":memory:")
    else:
        path = Path(path or db_path()).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        # The project's SMB share rejects the byte-range locks SQLite normally
        # uses ("database is locked" on every write). The unix-dotfile VFS locks
        # with a <db>.lock directory instead, which works on network shares and
        # still keeps the server and cktool from writing at the same time.
        vfs = os.environ.get("CK_SQLITE_VFS", "unix-dotfile")
        uri = path.as_uri() + (f"?vfs={vfs}" if vfs else "")
        conn = sqlite3.connect(uri, uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    # WAL needs shared memory, which network file systems don't support.
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn


def clear_stale_lock(path=None, max_age_s=120) -> bool:
    """Remove a dotfile lock left by a process that died mid-write.

    Writes take milliseconds, so a lock older than max_age_s is abandoned.
    Returns True if one was removed.
    """
    lock = Path(str(Path(path or db_path()).resolve()) + ".lock")
    try:
        if time.time() - lock.stat().st_mtime > max_age_s:
            lock.rmdir() if lock.is_dir() else lock.unlink()
            return True
    except FileNotFoundError:
        pass
    return False


def store_event(conn: sqlite3.Connection, ev: dict, received_ms: int) -> bool:
    """Insert a raw event. Returns False if it was already stored."""
    cur = conn.execute(
        """INSERT OR IGNORE INTO events
           (event_id, session_id, page_id, tab_id, ts_ms, received_ms, kind, name,
            course_id, lesson_id, task_id, grid_index, url, ext_version, data)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            ev["event_id"], ev.get("session_id"), ev.get("page_id"), ev.get("tab_id"),
            int(ev["ts_ms"]), received_ms, ev["kind"], ev["name"],
            _text(ev.get("course_id")), _text(ev.get("lesson_id")), _text(ev.get("task_id")),
            ev.get("grid_index"), ev.get("url"), ev.get("ext_version"),
            json.dumps(scrub(ev.get("data"))),
        ),
    )
    return cur.rowcount == 1


def daily_solved(conn: sqlite3.Connection, month: str) -> dict:
    """Solved attempts per local calendar day for a month like "2026-12".

    Returns {"2026-12-16": {"solved": 53, "unique": 53}, ...}; days with
    nothing solved are left out. Re-solving a puzzle counts again in
    "solved" but not in "unique".
    """
    rows = conn.execute(
        """SELECT date(ended_ms / 1000, 'unixepoch', 'localtime') AS day,
                  COUNT(*) AS solved,
                  COUNT(DISTINCT course_id || ':' || task_id) AS uniq
           FROM attempts
           WHERE outcome = 'solved' AND ended_ms IS NOT NULL
             AND strftime('%Y-%m', ended_ms / 1000, 'unixepoch', 'localtime') = ?
           GROUP BY day""",
        (month,),
    ).fetchall()
    return {r["day"]: {"solved": r["solved"], "unique": r["uniq"]} for r in rows}


def row_to_event(row: sqlite3.Row) -> dict:
    ev = dict(row)
    ev["data"] = json.loads(ev["data"]) if ev["data"] else None
    return ev


def _text(v):
    return None if v is None else str(v)
