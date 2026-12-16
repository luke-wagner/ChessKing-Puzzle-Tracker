#!/usr/bin/env python3
"""Query, export and rebuild the puzzle log.

  cktool.py summary                    overview of what's been logged
  cktool.py attempts [-n 20]           most recent attempts
  cktool.py moves ATTEMPT_ID           moves in one attempt
  cktool.py export TABLE [--format csv|jsonl] [-o FILE]
  cktool.py sql "SELECT ..."           run any read-only query
  cktool.py rebuild                    recompute derived tables from raw events
"""

import argparse
import csv
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cklogger import db, processor  # noqa: E402

EXPORTABLE = ("attempts_readable", "attempts", "moves", "tasks", "sessions", "network_log", "events")


def print_rows(rows, max_width=40):
    rows = list(rows)
    if not rows:
        print("(no rows)")
        return
    cols = rows[0].keys()
    cell = lambda v: ("" if v is None else str(v)).replace("\n", " ")[:max_width]
    widths = [max(len(c), *(len(cell(r[c])) for r in rows)) for c in cols]
    print("  ".join(c.ljust(w) for c, w in zip(cols, widths)))
    print("  ".join("-" * w for w in widths))
    for r in rows:
        print("  ".join(cell(r[c]).ljust(w) for c, w in zip(cols, widths)))


def cmd_summary(conn, args):
    q = lambda sql: conn.execute(sql).fetchone()[0]
    print(f"database:       {db.db_path()}")
    print(f"raw events:     {q('SELECT COUNT(*) FROM events')}"
          f"  (processing errors: {q('SELECT COUNT(*) FROM events WHERE process_error IS NOT NULL')})")
    print(f"sessions:       {q('SELECT COUNT(*) FROM sessions')}")
    print(f"puzzles seen:   {q('SELECT COUNT(*) FROM tasks')}")
    print(f"attempts:       {q('SELECT COUNT(*) FROM attempts')}")
    print(f"moves:          {q('SELECT COUNT(*) FROM moves')}")
    print()
    print_rows(conn.execute(
        """SELECT course_id, outcome, COUNT(*) AS attempts,
                  ROUND(AVG(wrong_move_count), 2) AS avg_wrong,
                  ROUND(AVG((ended_ms - opened_ms) / 1000.0), 1) AS avg_seconds
           FROM attempts GROUP BY course_id, outcome ORDER BY course_id, outcome"""))


def cmd_attempts(conn, args):
    print_rows(conn.execute(
        """SELECT attempt_id, opened_at, course_id AS course, lesson_id AS lesson, task_id AS task,
                  grid_number AS grid, outcome, time_to_first_move_s AS first_move_s,
                  time_to_end_s AS total_s, points_earned AS pts, max_points AS max,
                  wrong_move_count AS wrong, hint_count AS hints, rating_after AS rating
           FROM attempts_readable ORDER BY attempt_id DESC LIMIT ?""", (args.n,)))


def cmd_moves(conn, args):
    print_rows(conn.execute(
        """SELECT ply, datetime(ts_ms / 1000, 'unixepoch', 'localtime') AS time, move_uci, piece,
                  is_correct, status, refutation_shown AS refuted, fen_before, hint_text
           FROM moves WHERE attempt_id = ? ORDER BY ply""", (args.attempt_id,)), max_width=70)


def cmd_export(conn, args):
    if args.table not in EXPORTABLE:
        sys.exit(f"table must be one of: {', '.join(EXPORTABLE)}")
    cur = conn.execute(f"SELECT * FROM {args.table}")
    cols = [c[0] for c in cur.description]
    out = open(args.output, "w", newline="", encoding="utf-8") if args.output else sys.stdout
    n = 0
    try:
        if args.format == "csv":
            w = csv.writer(out)
            w.writerow(cols)
            for row in cur:
                w.writerow(row)
                n += 1
        else:
            for row in cur:
                out.write(json.dumps(dict(zip(cols, row))) + "\n")
                n += 1
    finally:
        if args.output:
            out.close()
            print(f"wrote {n} rows to {args.output}", file=sys.stderr)


def cmd_sql(conn, args):
    conn.execute("PRAGMA query_only = ON")
    print_rows(conn.execute(args.query), max_width=80)


def cmd_rebuild(conn, args):
    for t in db.DERIVED_TABLES:
        conn.execute(f"DELETE FROM {t}")
    conn.execute("UPDATE events SET process_error = NULL")
    n = errors = 0
    for row in conn.execute("SELECT * FROM events ORDER BY id").fetchall():
        ev = db.row_to_event(row)
        try:
            processor.process(conn, ev)
        except Exception as e:
            errors += 1
            conn.execute("UPDATE events SET process_error = ? WHERE id = ?", (repr(e)[:1000], row["id"]))
        n += 1
    closed = processor.sweep_idle(conn, int(time.time() * 1000))
    conn.commit()
    print(f"replayed {n} events ({errors} errors), closed {closed} idle attempts")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--db", help="database path (default: data/chessking.sqlite3, or $CK_DB_PATH)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("summary")
    s = sub.add_parser("attempts")
    s.add_argument("-n", type=int, default=20)
    s = sub.add_parser("moves")
    s.add_argument("attempt_id", type=int)
    s = sub.add_parser("export")
    s.add_argument("table")
    s.add_argument("--format", choices=("csv", "jsonl"), default="csv")
    s.add_argument("-o", "--output")
    s = sub.add_parser("sql")
    s.add_argument("query")
    sub.add_parser("rebuild")
    args = p.parse_args()

    if args.db:
        os.environ["CK_DB_PATH"] = args.db
    conn = db.connect()
    globals()[f"cmd_{args.cmd}"](conn, args)


if __name__ == "__main__":
    main()
