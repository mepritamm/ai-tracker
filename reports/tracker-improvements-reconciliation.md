# Reconciliation of the three adversarial reviews (2026-12-19)

Reviews: `review-1-notes-terminal.md` (R1), `review-2-index-usage-health.md` (R2),
`review-3-routes-ui.md` (R3), all against ti-INT 23094a1 plus scratch patches P8b/P8c/P8d/P93.
Each finding's defect, fix direction, way and red test are in its review file; this file is the
verdict. Fixers apply only the ACCEPT rows, using the review's "way", and keep each fix as small
as its defect.

| ID | Verdict | Note |
|---|---|---|
| R1-M1 Stop hook strands untypeable notes | confirmed, ACCEPT | Matches the agreed v1 limit: notes the worker can't type are delivered by the hook. The hook defers only for notes the worker can type. |
| R1-M2 undeliverable note re-claimed forever | confirmed, ACCEPT | Mark it held without claiming; never touch the pane idle clock or rewrite notes.json for a held note. |
| R1-m3 30 s window tied to LIVE_WINDOW/10 | confirmed, ACCEPT | Use a fixed 30 s constant, as the contract says. |
| R1-m5 stale hold reasons | ACCEPT | |
| R1-m6 contract text vs code (lock on swap/close; ps/pgrep) | confirmed, USER DECISION | Wording change to a conventions exception needs the user. |
| R1-m7 _inject_write ignores generation | ACCEPT | |
| R1-m8 worker Enter lets hook drain a second note same turn | ACCEPT | |
| R1-m9 "(N more queued)" ignores pause | ACCEPT | |
| R1-m10 @token picker on Enter | unconfirmed, DEFER | Check during real-app validation; fix only if a live capture confirms it. |
| R1-m11 unpinned foreground probes | DEFERRED | Covering every probe needs a new shared pinned probe plus migrating many test mocks (past the fixer's size limit). Minor: a reused fd can only misread the foreground, and every write still re-checks the write generation and the pid. Follow-up. |
| R1-m12 9f52afe loosened a timing test | ACCEPT | Restore the branch it lost; keep the state-based wait. |
| R2-F1 Py3.8–3.10 sqlite names crash threads | confirmed (repro), ACCEPT | |
| R2-F2 sweeps fight over one flock | confirmed (repro), ACCEPT | |
| R2-F3 Insights double-counts copied history | confirmed (6% real tokens), DEFERRED | A correct fix needs per-document per-message first-token data plus global recompute (schema rebuild), beyond this PR. Ships with a visible Insights caveat; a follow-up story. |
| R2-F4 / R3-m10 retention reads whole old transcripts per request | ACCEPT (merged) | |
| R2-F5 FIFO blocks settings readers | ACCEPT | Stat as a regular file before open, as the conventions already require. |
| R2-F6 retention wording when managed decides | ACCEPT | The health unknown part is already fixed in P93. |
| R2-F7 optional features count as failures | USER DECISION | |
| R2-F8 hook check reads only user settings | ACCEPT | Managed settings are already in the data note. |
| R2-F9 Insights note/oversized count not windowed | ACCEPT | |
| R2-F10 transient I/O disables incremental fold globally | ACCEPT | Per file, not global. |
| R2-F11 synthetic zero-usage points | ACCEPT | |
| R2-F12, F13 | left alone, documented | Known gaps for the PR notes. |
| R3-M1 notify example is AppleScript injection | confirmed, ACCEPT | The example passes the tokens as argv (`on run argv`), never inside a script string. Strip `"` and `\` from token values as defence in depth. |
| R3-M2 events watcher calls running_sessions every second | confirmed, ACCEPT | Stat only, as the data note says. |
| R3-M3 one SSE stream per tab exhausts connections | confirmed, ACCEPT | Minimal: close the stream while the tab is hidden and resume on visible (polling covers the gap). No cross-tab leader election. |
| R3-M4 sleep banner false positives in background tabs | confirmed, ACCEPT | Ignore gaps while hidden; the banner clears on the next good poll. |
| R3-M5 lineage reads 96 KB tail of every transcript per request | ACCEPT | Memo by (path, size, mtime); cap the work per request. |
| R3-m1 /api/image unbounded concurrent reads | ACCEPT | A small semaphore and consistent limits. |
| R3-m2 allow-list on stale base; no pin | ACCEPT | Add a test pinning the exact read-only set. |
| R3-m3 NOTIFY_CMD visible to read-only visitors | confirmed, ACCEPT | Redact for read-only and tunnel callers. |
| R3-m4 notify argv details | ACCEPT | |
| R3-m5 every session unread on first run | ACCEPT | Seed seen on first run. |
| R3-m6 watcher never stops; remember() globs per /api/list | ACCEPT | |
| R3-m7 15 s interval is a client literal | ACCEPT | Server serves it (server owns policy). |
| R3-m8 find bar: fetch per keystroke, no current match, extra render change | ACCEPT | Debounce; mark the current match; revert the undeclared render change. |
| R3-m9 gallery collapses on new image | ACCEPT | |
| R3-m11 lineage shows hidden titles to read-only visitors | confirmed, ACCEPT | |

Missed by all three reviews: nothing found in reconciliation beyond the R1-m10 live check. The
P93 health edits made after review 2 (no Fix link on index and hook checks, unknown retention,
at-risk count) were not re-reviewed; they get covered by the gate and validation.

Fixer rule: if an ACCEPT fix grows past about 40 lines or needs a new mechanism, stop and report
instead of building it.
