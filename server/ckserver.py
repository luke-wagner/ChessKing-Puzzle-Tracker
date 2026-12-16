#!/usr/bin/env python3
"""Local server that receives events from the Chrome extension and stores them.

Listens on 127.0.0.1 only. Endpoints:
  GET  /health                     -> {"ok": true, "events": N, "db": "..."}
  GET  /stats/daily?month=YYYY-MM  -> {"month": "...", "days": {"YYYY-MM-DD": {"solved": n, "unique": n}}}
  POST /events                     -> body {"events": [...]}, returns {"stored": n, "duplicates": n}
"""

import argparse
import json
import logging
import os
import re
import signal
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

from cklogger import db, processor  # noqa: E402

MAX_BODY = 50 * 1024 * 1024
REQUIRED_HEADER = "X-CK-Logger"
SWEEP_EVERY_S = 300
MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

log = logging.getLogger("ckserver")


class Handler(BaseHTTPRequestHandler):
    server_version = "ckserver/0.1"
    conn = None
    lock = threading.Lock()
    last_sweep = 0.0

    def log_message(self, fmt, *args):
        log.debug("%s %s", self.address_string(), fmt % args)

    def _host_ok(self):
        # Refuse requests addressed to any other hostname, so a web page can't
        # reach this server through DNS rebinding and read your stats.
        port = self.server.server_port
        if self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return True
        self._send(421, {"error": "wrong host"})
        return False

    def _allowed_origin(self):
        origin = self.headers.get("Origin")
        return origin is None or origin.startswith("chrome-extension://")

    def _send(self, code, payload):
        body = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        origin = self.headers.get("Origin")
        if origin and origin.startswith("chrome-extension://"):
            self.send_header("Access-Control-Allow-Origin", origin)
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        if not self._host_ok():
            return
        if not self._allowed_origin():
            return self._send(403, {"error": "origin not allowed"})
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
        self.send_header("Access-Control-Allow-Methods", "GET, POST")
        self.send_header("Access-Control-Allow-Headers", f"Content-Type, {REQUIRED_HEADER}")
        self.end_headers()

    def do_GET(self):
        if not self._host_ok():
            return
        url = urlsplit(self.path)
        if url.path == "/health":
            with self.lock:
                n = self.conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
            return self._send(200, {"ok": True, "events": n, "db": str(db.db_path())})
        if url.path == "/stats/daily":
            if not self._allowed_origin():
                return self._send(403, {"error": "forbidden"})
            month = (parse_qs(url.query).get("month") or [""])[0]
            if not MONTH.match(month):
                return self._send(400, {"error": "month must look like 2026-12"})
            with self.lock:
                days = db.daily_solved(self.conn, month)
            return self._send(200, {"month": month, "days": days})
        self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._host_ok():
            return
        if self.path != "/events":
            return self._send(404, {"error": "not found"})
        # Web pages can't send a custom header cross-origin without a preflight
        # we refuse, so this keeps random sites from writing to the log.
        if not self._allowed_origin() or self.headers.get(REQUIRED_HEADER) != "1":
            return self._send(403, {"error": "forbidden"})
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            return self._send(413, {"error": "bad length"})
        try:
            events = json.loads(self.rfile.read(length))["events"]
            assert isinstance(events, list)
        except (ValueError, KeyError, TypeError, AssertionError):
            return self._send(400, {"error": "expected {\"events\": [...]}"})

        stored = dupes = rejected = 0
        now = int(time.time() * 1000)
        with self.lock:
            for ev in events:
                if not _valid(ev):
                    rejected += 1
                    continue
                if not db.store_event(self.conn, ev, now):
                    dupes += 1
                    continue
                stored += 1
                try:
                    processor.process(self.conn, ev)
                except Exception as e:  # keep the raw event even if processing fails
                    log.exception("processing failed for %s %s", ev.get("kind"), ev.get("name"))
                    self.conn.execute(
                        "UPDATE events SET process_error = ? WHERE event_id = ?",
                        (repr(e)[:1000], ev["event_id"]),
                    )
            if time.time() - Handler.last_sweep > SWEEP_EVERY_S:
                processor.sweep_idle(self.conn, now)
                Handler.last_sweep = time.time()
            self.conn.commit()
        if stored:
            log.info("stored %d events (%d duplicates, %d rejected)", stored, dupes, rejected)
        self._send(200, {"stored": stored, "duplicates": dupes, "rejected": rejected})


def _valid(ev):
    return (
        isinstance(ev, dict)
        and isinstance(ev.get("event_id"), str)
        and isinstance(ev.get("kind"), str)
        and isinstance(ev.get("name"), str)
        and isinstance(ev.get("ts_ms"), (int, float))
    )


def _raise_interrupt(signum, frame):
    raise KeyboardInterrupt


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=int(os.environ.get("CK_PORT", 8765)))
    p.add_argument("--db", help="database path (default: data/chessking.sqlite3, or $CK_DB_PATH)")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    if args.db:
        os.environ["CK_DB_PATH"] = args.db
    # systemd stops services with SIGTERM; exit the same way as Ctrl+C so the
    # database is closed cleanly and no lock is left behind.
    signal.signal(signal.SIGTERM, _raise_interrupt)
    if db.clear_stale_lock():
        log.warning("removed a stale database lock left by an earlier crash")
    Handler.conn = db.connect()
    log.info("database: %s", db.db_path())
    server = HTTPServer((args.host, args.port), Handler)
    log.info("listening on http://%s:%d", args.host, args.port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        Handler.conn.close()


if __name__ == "__main__":
    main()
