# Project brief: Chess King Learn interaction logger

## Background
- I own at least one Ivashchenko-based course on Chess King Learn
  (learn.chessking.com), and I use it in Chrome. I believe it may combine
  Volumes 1 and 2 of his "Manual of Chess Combinations", but I'm not certain.
  Chess King's listings suggest the Vol 2 course and a separate Vol 1-style
  course ("Chess Tactics for Beginners", ~1,268 exercises) may be distinct
  products. I'll confirm which course(s) I own and their exercise counts.
- Design implication: log the course ID on every event and don't assume a
  single course or a fixed ID format. Lesson and puzzle ID schemes may differ
  between courses.
- I looked for a free online compilation of all puzzles in the series and found
  no complete, legitimate one. The only official digital version is the
  Chess King course(s).
- I'm not sure yet how I'll use the data. For now I want to capture my own
  usage so I can repurpose or analyze it later.

## Goal
Build a "listener" that records how I interact with the Chess King Learn website
while I solve puzzles, and stores that data locally on my computer.

## What to capture (per event)
- Timestamp and session ID
- Course ID / lesson / puzzle ID
- FEN of the puzzle position
- Each move I attempt, and whether it was correct or incorrect
- Hints used
- Time to first move and time to solve
- Whether the puzzle ended solved or abandoned

Log more fields than the minimum if they're cheap to get. The schema should be
easy to extend.

## Constraints and scope
- Personal use only: log my own sessions as I solve puzzles. Do NOT bulk-crawl
  or export the course content. Passively record what I see and do.
- Data stays on my local machine.
- I use Chrome. (Confirm my OS and preferred language, Python or Node, before
  scaffolding.)

## Proposed architecture (open to challenge)
1. Chrome extension (Manifest V3), restricted to the Chess King Learn domain.
   - A page-context script wraps fetch/XHR (and WebSocket, if used) to capture
     puzzle payloads and answer submissions.
   - A DOM MutationObserver is the fallback if the data isn't in network traffic.
2. Content script relays events to the extension service worker.
3. Service worker POSTs events to a small local server on localhost
   (Python or Node) that writes to SQLite. Extensions can't write freely to
   disk, hence the server. A periodic JSONL export is a simpler fallback.
4. Analytics happens later, directly against the SQLite DB.

Alternatives considered: a Tampermonkey userscript (fastest prototype, clunkier
storage) and mitmproxy (no extension, but heavier HTTPS cert setup).

## Key unknown (do this first)
I don't know whether the site exposes puzzle ID and FEN in network responses or
only renders them on the board. Before writing real code, do a reconnaissance
step: open DevTools > Network while solving 2-3 puzzles, and inspect the requests,
responses, WebSocket frames and DOM structure. That result decides whether we
hook the network or the DOM. I can paste in sanitized samples, or use Claude in
Chrome to inspect the page.

## Suggested first steps
1. Ask me about the environment and preferences above.
2. Walk me through the recon step and help me interpret what I find.
3. Scaffold the project: extension, local server, SQLite schema.
4. Implement capture based on the recon result, with logging I can verify
   by hand against what I actually solved.
5. Write a small script to query and export the data, to confirm the pipeline
   end to end.

## Open questions
- Which course(s) I own (Vol 1, Vol 2, or a combined course) and how many
  exercises each has
- Exact data source for puzzle ID and FEN (network vs DOM)
- Whether Chess King's terms of service restrict this kind of client-side
  logging (worth a quick check; keep it to my own session data)
- What the data will eventually be used for (undecided, so keep the schema
  general)