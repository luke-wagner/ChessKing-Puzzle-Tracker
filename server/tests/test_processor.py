"""Replays a session shaped like the recon capture (RECON.md) through the processor.

Run from the server/ directory:  python3 -m unittest discover tests
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cklogger import db, processor  # noqa: E402

FEN_220 = "4q1k1/1pR3b1/3p4/Br1P1Qp1/3p4/pP3P1P/P5P1/1K6 w - - 0 1"
FEN_223 = "1kb5/1pq4p/6p1/8/8/1P4Q1/P4B1P/6K1 w - - 0 1"


def task_response(task_id, fen):
    content = f'<practice n="{task_id}" id="{task_id}"><record><line fen="{fen}"><move m="x"/></line></record></practice>'
    return json.dumps({
        "courseId": 8, "lessonId": 13, "taskId": task_id, "lessonType": "practice",
        "task": {"id": task_id, "courseId": 8, "content": json.dumps(content), "points": 20, "rating": 20},
    })


class Session:
    """Builds and feeds events the way the extension would send them."""

    def __init__(self, conn, page_id="page-1", t0=1_000_000):
        self.conn, self.page_id, self.t, self.n = conn, page_id, t0, 0

    def send(self, kind, name, data, dt=1000, **ctx):
        self.t += dt
        self.n += 1
        ev = {"event_id": f"{self.page_id}-{self.n}", "session_id": "s1", "page_id": self.page_id,
              "ts_ms": self.t, "kind": kind, "name": name, "data": data,
              "course_id": "8", "lesson_id": "p13", **ctx}
        if db.store_event(self.conn, ev, self.t):
            processor.process(self.conn, ev)

    def load_task(self, task_id, fen, grid_index):
        self.send("network", "/learning/course/lesson/task", {
            "method": "POST", "path": "/learning/course/lesson/task", "status": 200,
            "request_body": {"courseId": "8", "lessonId": "13", "taskId": str(task_id),
                             "__RequestVerificationToken": "SECRET"},
            "response_body": task_response(task_id, fen), "started_ms": self.t + 1, "duration_ms": 300,
        }, task_id=str(task_id), grid_index=grid_index)

    def move(self, task_id, fen, uci, status):
        self.send("board", "moveAttemptedByPlayer",
                  {"from": uci[:2], "to": uci[2:], "piece": "queen", "color": "white"}, dt=500)
        self.send("board", "taskMoveStats",
                  {"id": f"{task_id}@8", "fen": fen, "answerToken": uci, "status": status}, dt=5)


class ProcessorTest(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        s = Session(self.conn)
        s.send("page", "page_load", {"user_agent": "TestAgent"})
        # Puzzle 220 in the site's real event order (see RECON.md): a wrong
        # move's refutation sequence starts before its taskMoveStats, and
        # taskSolveStats fires before the solving move's taskMoveStats.
        s.load_task(220, FEN_220, grid_index=3)
        s.send("board", "moveAttemptedByPlayer", {"from": "f5", "to": "g5", "piece": "queen"}, dt=500)
        s.send("board", "taskStarted", {"id": "220@8"}, dt=1)
        s.send("board", "afterMoveSequenceDone", {"tutorsBefore": []}, dt=1)
        s.send("board", "taskMoveStats", {"id": "220@8", "fen": FEN_220, "answerToken": "f5g5", "status": 0}, dt=1)
        s.send("board", "afterMoveSequenceDone",
               {"tutorsBefore": ['<bTut0><movekind kind="refutation" type="advantage" id="220@8"/></bTut0>']}, dt=600)
        s.send("ui", "visible_text", {"trigger": "afterMoveSequenceDone",
                                      "texts": [{"cls": "comment", "text": "Not the best move."}]}, dt=300)
        s.send("board", "afterMoveSequenceDone", {"note": "refutation line continues"}, dt=600)
        s.send("board", "moveAttemptedByPlayer", {"from": "c7", "to": "c8", "piece": "rook"}, dt=5000)
        s.send("board", "taskSolveStats", {"id": "220@8", "time": 516, "points": 10, "success": 50,
                                           "overlay": {"points": "Score: 10 / 20"}}, dt=3)
        s.send("board", "taskMoveStats", {"id": "220@8", "fen": FEN_220, "answerToken": "c7c8", "status": 100}, dt=6)
        s.send("network", "/learning/course/task/solve", {
            "method": "POST", "path": "/learning/course/task/solve", "status": 200,
            "request_body": {"courseId": "8", "taskId": "220", "points": "10", "time": "516"},
            "response_body": json.dumps({"newRating": 1774, "ratingChange": 0, "ratingChanged": False}),
        }, dt=200)
        # Puzzle 223: one move, then leave the page
        s.load_task(223, FEN_223, grid_index=4)
        s.move(223, FEN_223, "h2h3", 0)
        s.send("page", "page_unload", {}, dt=4000)
        self.session = s

    def attempts(self):
        return self.conn.execute("SELECT * FROM attempts ORDER BY attempt_id").fetchall()

    def test_tasks_capture_fen_and_content(self):
        t = self.conn.execute("SELECT * FROM tasks WHERE task_id = '220'").fetchone()
        self.assertEqual(t["start_fen"], FEN_220)
        self.assertEqual(t["course_id"], "8")
        self.assertEqual(t["grid_index"], 3)
        self.assertEqual(t["max_points"], 20)
        self.assertIn("<practice", t["content_xml"])

    def test_solved_attempt(self):
        a = self.attempts()[0]
        self.assertEqual((a["task_id"], a["outcome"]), ("220", "solved"))
        self.assertEqual((a["points_earned"], a["max_points"], a["site_time_s"]), (10, 20, 516))
        self.assertEqual((a["move_count"], a["wrong_move_count"], a["hint_count"]), (2, 1, 1))
        self.assertEqual(a["rating_after"], 1774)
        self.assertEqual(a["opened_inferred"], 0)
        self.assertGreater(a["first_move_ms"], a["opened_ms"])
        self.assertGreater(a["ended_ms"], a["first_move_ms"])

    def test_moves(self):
        moves = self.conn.execute("SELECT * FROM moves WHERE attempt_id = 1 ORDER BY ply").fetchall()
        self.assertEqual([m["move_uci"] for m in moves], ["f5g5", "c7c8"])
        self.assertEqual([m["is_correct"] for m in moves], [0, 1])
        self.assertEqual(moves[0]["fen_before"], FEN_220)
        self.assertEqual((moves[0]["from_sq"], moves[0]["to_sq"], moves[0]["piece"]), ("f5", "g5", "queen"))
        self.assertEqual(moves[1]["piece"], "rook")
        self.assertEqual(moves[0]["refutation_shown"], 1)
        self.assertEqual(moves[0]["hint_text"], "Not the best move.")
        self.assertIsNone(moves[1]["hint_text"])

    def test_solving_move_joins_solved_attempt(self):
        # Exactly one attempt per puzzle, even though "solved" precedes the move
        self.assertEqual([a["task_id"] for a in self.attempts()], ["220", "223"])

    def test_correct_move_sequence_is_not_a_hint(self):
        s = Session(self.conn, page_id="page-5", t0=5_000_000)
        s.load_task(250, FEN_223, grid_index=0)
        s.move(250, FEN_223, "g3g7", 100)
        s.send("board", "afterMoveSequenceDone",
               {"variations": ['<movekind kind="refutation"/>'], "note": "site reply"}, dt=600)
        a = self.conn.execute("SELECT * FROM attempts WHERE task_id = '250'").fetchone()
        self.assertEqual((a["hint_count"], a["wrong_move_count"]), (0, 0))

    def test_abandoned_attempt(self):
        a = self.attempts()[1]
        self.assertEqual((a["task_id"], a["outcome"], a["end_reason"]), ("223", "abandoned", "page_closed"))
        self.assertEqual(a["grid_index"], 4)

    def test_tokens_never_stored(self):
        dump = "\n".join(self.conn.iterdump())
        self.assertNotIn("SECRET", dump)
        self.assertNotIn("VerificationToken", dump)
        # answerToken is the move itself and must survive the credential filter
        self.assertIn("answerToken", dump)

    def test_duplicates_ignored(self):
        before = self.conn.execute("SELECT COUNT(*) FROM moves").fetchone()[0]
        row = self.conn.execute("SELECT * FROM events WHERE name = 'taskMoveStats' LIMIT 1").fetchone()
        self.assertFalse(db.store_event(self.conn, db.row_to_event(row), 0))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM moves").fetchone()[0], before)

    def test_skipped_when_no_moves(self):
        s = Session(self.conn, page_id="page-2", t0=2_000_000)
        s.load_task(225, FEN_223, grid_index=5)
        s.load_task(226, FEN_223, grid_index=6)
        a = self.conn.execute("SELECT * FROM attempts WHERE task_id = '225'").fetchone()
        self.assertEqual((a["outcome"], a["end_reason"]), ("skipped", "next_task_loaded"))

    def test_missed_load_is_inferred(self):
        s = Session(self.conn, page_id="page-3", t0=3_000_000)
        s.move(230, FEN_223, "a2a3", 0)
        a = self.conn.execute("SELECT * FROM attempts WHERE task_id = '230'").fetchone()
        self.assertEqual((a["opened_inferred"], a["move_count"]), (1, 1))

    def test_idle_sweep(self):
        s = Session(self.conn, page_id="page-4", t0=4_000_000)
        s.load_task(240, FEN_223, grid_index=0)
        s.move(240, FEN_223, "a2a3", 0)
        closed = processor.sweep_idle(self.conn, s.t + processor.IDLE_TIMEOUT_MS + 1)
        self.assertEqual(closed, 1)
        a = self.conn.execute("SELECT * FROM attempts WHERE task_id = '240'").fetchone()
        self.assertEqual((a["outcome"], a["end_reason"]), ("abandoned", "idle_timeout"))

    def test_daily_solved_uses_local_days(self):
        import time as _time
        conn = db.connect(":memory:")
        # 23:59 on Dec 15 and 00:01 on Dec 16, local time: two different days
        for i, (day, hhmm) in enumerate([(15, (23, 59)), (16, (0, 1)), (16, (9, 0))]):
            t0 = int(_time.mktime((2026, 12, day, *hhmm, 0, 0, 0, -1)) * 1000) - 2000
            s = Session(conn, page_id=f"day-{i}", t0=t0)
            s.load_task(300 + (i % 2), FEN_223, grid_index=0)  # tasks 300, 301, 300
            s.send("board", "taskSolveStats", {"id": f"{300 + (i % 2)}@8", "time": 1, "points": 20}, dt=1000)
        self.assertEqual(db.daily_solved(conn, "2026-12"), {
            "2026-12-15": {"solved": 1, "unique": 1},
            "2026-12-16": {"solved": 2, "unique": 2},
        })
        self.assertEqual(db.daily_solved(conn, "2026-11"), {})

    def test_rebuild_matches_live(self):
        live = [dict(r) for r in self.conn.execute("SELECT * FROM attempts ORDER BY attempt_id")]
        live_moves = [dict(r) for r in self.conn.execute("SELECT * FROM moves ORDER BY move_id")]
        for t in db.DERIVED_TABLES:
            self.conn.execute(f"DELETE FROM {t}")
        for row in self.conn.execute("SELECT * FROM events ORDER BY id").fetchall():
            processor.process(self.conn, db.row_to_event(row))
        self.assertEqual([dict(r) for r in self.conn.execute("SELECT * FROM attempts ORDER BY attempt_id")], live)
        self.assertEqual([dict(r) for r in self.conn.execute("SELECT * FROM moves ORDER BY move_id")], live_moves)


if __name__ == "__main__":
    unittest.main()
