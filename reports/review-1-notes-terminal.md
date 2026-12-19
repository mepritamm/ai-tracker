# Review 1 — queued-note delivery and the terminal write path

Scope: d36a3da 1e2050f 4622a77 b180089 (note store, ids, claims, drains); da234f4 029a207 4c8036d
0c1000b e4b33d2 fa904d5 (fd reuse, input lock, generation, uncached foreground); 44dac47 74e75c7
(type_note, input-box verification); 541184d (worker vs the conventions "queued-note delivery"
exception); 1941944 3e49747 abf4e92 (queue controls, provenance, scoped notes/prompts/hook guard);
84bf5fa (external terminal setting); 9f52afe (PTY timing tests).
Code read in worktree `ti-INT` at 23094a1. `tests.test_term_notes` run: 93 tests OK.
Line numbers are `ti-INT` HEAD.

Counts: blocker 0 · major 2 · minor 9 (numbered m3, m5-m12; there is no m4).

---

## Contract check — "queued-note delivery" exception, clause by clause

| # | Clause (conventions.md, paraphrased tightly) | Verdict | Evidence |
|---|---|---|---|
| 1 | Only `term_notes.py`, on its own thread, never in a request handler, types `TRACKER_LINE_PREFIX`+a pushed note; while paused only Send-now | discharged | `term_notes.start()` thread; no route calls `tick`; `_eligible`, `claim_next_note(only_now=)`, `mark_sending` re-reads pause |
| 2 | Through `term_vt.type_note` | discharged | `term_notes.py:143` |
| 3 | Holds the pane input lock for text-then-Enter, never `clear_first`; lock also taken by keys, inject and **every swap or close** | partly — the swap/close half is not true | keys `_user_write`, inject `_inject_guard`, `_install_child`, `finish` take it; `_swap_in` claim+SIGTERM (`term_vt.py:4235`, `:4257-4259`) and `close_pty` retarget (`:4887`) do not. `write_gen` is the real guard (finding m6) |
| 4 | Before each write re-checks, uncached, process/owner unchanged, verified Claude alive and in foreground; stops without Enter | discharged | `_note_target_ok` (gen, fd, parked, `_claude_alive_in`, `tcgetpgrp`) before every chunk and every CR; `_fg_claude_ident` uncached; guard binds the fg pid to the session's pid file |
| 5 | Types only after two consecutive sweeps saw same input counter, screen, turn, and a locked re-check still sees them | discharged | `_ARMED` candidate `(pt, snap, turn)`; `type_note` compares `input_seq`, body rows, box snapshot, `write_gen`; guard re-checks `turn_id` |
| 6 | Pane from `_session_ptys` with Claude foreground; pid file `idle` never `waiting`; box on screen and empty; last prompt answered; (unless Send now) **no keystroke for 30 s** | partly | first five hold; the 30 s rule is implemented as "no `last_active` movement for `LIVE_WINDOW/10`" — `last_active` moves on screen output, swaps, injects and on every refused note attempt, and `LIVE_WINDOW` is live-editable (findings M2, m3) |
| 7 | Enter only while the box still shows the text | discharged | `_note_box_matches` before every CR (`term_vt.py:6138-6141`) |
| 8 | A command typed into a folder shell is preceded by Ctrl-U | discharged | `_inject_argv` writes `\x15` first (`term_vt.py:2218`) |
| 9 | One note per session per idle turn | partly | worker side holds (`claim_next_note` turn guard). The worker's own Enter fires `UserPromptSubmit`, whose hook drains the next note as context in the same turn (finding m8) |
| 10 | Claimed under the notes flock, marked sending before byte one; removed when the transcript shows it; possibly-sent note never retyped automatically | discharged | `claim_next_note`/`mark_sending`/`finish_claim`/`sweep_sending`/`confirm_unconfirmed`; `_eligible` excludes `unconfirmed` |
| 11 | Opens no terminal, **starts no process**, writes only `notes.json`/`note_queue.json`, no network | partly | writes and network hold. It does start processes every tick: `ps -o comm=` / `pgrep -x -P -g` (`_claude_in_pgid`), `ps` lstart (`running_sessions`), `_claude_work_children` (finding m6) |

External terminal (84bf5fa): **no defect found.** Default off (`resolve_external_terminal({})` is
False, non-bool → False); `open_terminal` refuses after the local-caller check while off
(`term_launch.py:174-177`); the only `osascript` call is behind it; `POST /api/config` gates
`EXTERNAL_TERMINAL` on `_local_caller` in both directions (`server.py:1031-1035`); read-only
callers are refused for every POST before the body is parsed. The SPA probe (`termExtProbe`) is a
`session:""` POST that can never launch.

---

## Major

### M1. Stop-hook suppression strands every note the worker can never type
- **Defect** — `server.py:1289-1291` (added in abf4e92): for `event == "Stop"` the route returns
  no note whenever `_attached_pty(sid)` is non-None, regardless of whether the terminal worker can
  deliver it. The worker refuses, permanently, any note that is non-ASCII, multi-line, or longer
  than the box's first row (`_note_line_fits`, `term_vt.py:5999-6006` — on an 80-col pane that is
  roughly 55 characters of note text after the 18-char prefix), and any pane whose foreground pid
  is not the session's pid file (an `attach` thin client — the guard fails every time).
  Repro: session open in a tracker pane, working; push a 120-character note (or one containing
  `’`, which macOS smart quotes insert). Turn ends → Stop hook → `{"note": null, "owner": "term"}`.
  Worker: idle → claim → `type_note` → "can't verify on screen … delivered by the hook on wake".
  Expected (pre-abf4e92 behaviour): the Stop hook delivers it at turn end. Actual: it waits until
  the user next types into that session (UserPromptSubmit) or resumes it.
- **Fix direction** — suppress the Stop drain only for a note the worker will actually type;
  every other note keeps the Stop path. Must NOT change: the hook still never pops a claimed or
  in-flight note; pause/Send-now semantics; the worker's own refusal rules.
- **Way** — server-owned predicate, no lock nesting:
  1. `term_vt.note_width(pt) -> int|None`: under `pt.lock`, the usable width from
     `_note_box_frame` (`right - (marker+2)`), or `None` when no frame; and `False`-ish for an
     attach/thin pane (`pt.attach_short` or `pt.fg.get("attach_short")`).
  2. `term_notes.typeable(text, width) -> bool`: `width` not None, printable ASCII,
     `len(TRACKER_LINE_PREFIX + text) < width` (same rule as `_note_line_fits`, one definition —
     have `_note_line_fits` call it).
  3. `store.pop_next_note_record(..., accept=None)`: optional predicate evaluated inside the
     mutate on the candidate note; skip notes where `accept(note)` is False.
  4. Route: for Stop with an attached pane, compute `width` first (outside the flock), then
     `pop_next_note_record(sid, now, ..., accept=lambda n: not typeable(n["text"], width))`.
  Claude only (the hook and the worker are Claude-only; Auggie has no drain), stated in the PR.
- **Test** — `tests/test_drain_hook.py` (or `test_term_notes`): patch `server._attached_pty` to a
  `Pty` with an 80-col `Screen` showing the empty-box frame; push `'x'*120` → POST
  `/api/notes/next {"event":"Stop"}` returns it; push `'short'` → returns `owner: term`, no note;
  push `'café'` → returned. Red today (all three return none).
- **Severity** — major (delivery regression for every session that has a tracker terminal).

### M2. An undeliverable note keeps its pane alive forever and churns the queue
- **Defect** — `type_note`'s `finally` calls `pt.touch()` whenever the input lock was taken
  (`term_vt.py:6162-6165`), including every refusal that wrote nothing ("can't verify on screen",
  "draft in the input box", "input box changed", "claude not in foreground", guard failure). The
  line-fit and guard refusals are only discovered *inside* `type_note`, after `_deliver` has
  claimed the note and `mark()` has set it `sending`; `_idle` never pre-checks them. Cycle for a
  too-long note: tick N arm → tick N+1 claim + `mark_sending` + refuse + `unmark_sending` +
  `touch()` → `_idle` reports "you're typing in it" for 30 s (`term_notes.py:82`) → re-arm → repeat
  every ~33 s, forever.
  Consequences: (a) `last_active` never ages, so `_idle_due` (`term_vt.py:1907-1912`) never fires —
  the pane is never idle-reaped and holds a `MAX_TERMS` slot indefinitely; (b) three locked
  rewrites of `notes.json` per cycle; (c) during each mark window the note reads `typing`, so
  Cancel/Remove return 409 "too late: being typed"; (d) the hold reason alternates between the true
  reason and the false "you're typing in it" (also `term_notes.py:116` when `claimed is None`).
  Repro: `test_unverifiable_text_held_with_reason` setup; after the two ticks
  `self.pt.last_active` is no longer 0, and `store.mark_sending` was called once.
- **Fix direction** — a refused attempt that wrote nothing must leave no trace on the pane or the
  queue, and a permanent refusal must be decided before claiming. Must NOT change: `touch()` after
  bytes were written; the claim-before-mark-before-write ordering for notes that are typeable.
- **Way** — (1) `type_note` finally: `if locked and sent: pt.touch()`. (2) `_idle` (or `_targets`):
  peek the next eligible note and hold with the line-fit reason, without claiming, when
  `term_notes.typeable(text, term_vt.note_width(pt))` is False (same helper as M1). (3) `_deliver`:
  when `claimed is None` hold "note changed", not "you're typing in it".
- **Test** — extend `test_unverifiable_text_held_with_reason`: assert `pt.last_active == 0` after
  both ticks, `mark_sending` never called (patch and count), and `hold_reason` is the line-fit
  reason after a third tick 31 s later. Red today.
- **Severity** — major (resource leak against the idle reap/terminal cap, plus false UI state).

---

## Minor

### m3. The 30 s typing window is not "no keystroke for 30 s"
- **Defect** — `term_notes.py:82` and `:114` use `now - pt.last_active < config.LIVE_WINDOW / 10`.
  `last_active` also moves on Claude body output (`_note_activity`, `term_vt.py:1880-1904`), busy
  holds, swaps, injects and (M2) refused note attempts; `LIVE_WINDOW` is live-editable, so setting
  it to 60 makes the window 6 s. Repro: Claude finishes a turn with no keystroke → the note waits
  30 s after the last output line and shows "you're typing in it".
- **Fix direction** — a keystroke clock and a fixed 30 s constant. Must NOT change: Send now
  bypasses only this window.
- **Way** — `Pty.last_key` stamped in `keys()` for non-focus data (next to `pt.touch()`,
  `term_vt.py:4810`) and in `_user_write`; `term_notes.NOTE_QUIET = 30.0`; both `_idle` and the
  `_deliver` re-check use `now - pt.last_key < NOTE_QUIET`.
- **Test** — `_idle` with `last_key = 0`, `last_active = now` → no hold; `last_key = now-5` →
  "you're typing in it"; `config.LIVE_WINDOW = 60` does not change either. Red today.

### m5. Stale hold reasons survive after a session stops being a target
- **Defect** — `tick` clears `_HOLD` only for sids in `_ARMED` (`term_notes.py:174-177`), but every
  reason path pops `_ARMED` first, so a held sid that drops out of `_targets` (pane closed, note
  removed, `unconfirmed`) keeps its reason until restart; `renderNotes` shows "held: working" /
  "held: sent · not confirmed" on pushed notes of a session with no tracker terminal.
- **Fix direction / Way** — after computing `active`, `with _LOCK: for sid in list(_HOLD): if sid
  not in active: _HOLD.pop(sid)` (keep `_ARMED` cleanup). Must not clear a hold for an active sid.
- **Test** — hold 's' with "working", next tick with `_targets` returning `[]` → `hold_reason('s')`
  is None. Red today.

### m6. Contract text overstates the guards (input lock on swap/close; "starts no process")
- **Defect** — the exception says the input lock is taken by "every swap or close of the pane's
  process" and that the worker "starts no process". `_swap_in` claims and SIGTERMs the old client
  without the input lock (`term_vt.py:4235`, `:4257-4259`); `close_pty` retargets without it
  (`:4887`). The worker spawns `ps`/`pgrep` each tick (`_claude_in_pgid`, `running_sessions`,
  `_claude_work_children`).
- **Fix direction** — amend the text to what the code guarantees: the generation (`write_gen`) is
  bumped under `_LOCK` on every retarget and checked before each note write; list the read-only
  probes the worker runs (`ps -o comm= -p <pgid>`, `pgrep -x -P <pgid> -g <pgid> claude`,
  `ps -o lstart= -p <pid>`, 1 s timeouts, once per sweep per target). No code change for the
  worker. Must not loosen any other clause.
- **Test** — none (doc); the existing `test_note_refuses_retarget_after_text` already proves the gen
  guard.

### m7. `_inject_write` ignores the write generation
- **Defect** — `term_vt.py:6219-6233` checks `fd` and `closing` only. A retarget that keeps the fd
  (`_swap_in` claim+SIGTERM, run without the input lock) between Compose's single
  `require_claude` check (`:6333`) and its text/CR writes would type the message into the folder
  shell and submit it there. Mitigated today by `_swap_in` refusing a pane with `viewers > 0`.
- **Fix direction / Way** — `_inject_guard` records `pt._inject_gen = pt.write_gen` under `_LOCK`
  when it pins; `_inject_write` also refuses `pt.write_gen != pt._inject_gen`. Must not change
  `_inject_argv`'s own write sequence (it is the retarget's writer; record its gen after its claim).
- **Test** — `TestInject`: start an inject, retarget the pane from the sleep hook between text and
  CR → no `\r` written, `ok: false`. Red today.

### m8. The worker's own Enter lets the hook drain a second note in the same turn
- **Defect** — Enter on a worker-typed note fires `UserPromptSubmit`; `/api/notes/next`
  (`server.py:1287-1300`) pops the next pushed note as `additionalContext` while the first is still
  `sending`. Two notes in one turn, against clause 9. (The plan, lines 585-586, called this
  acceptable; the contract text does not say so.)
- **Fix direction** — one or the other, not silence. Preferred: `pop_next_note_record` returns
  nothing for a sid while any of its notes is in flight. Must not block the hook when nothing is in
  flight.
- **Way** — in the mutate, `if any(_in_flight(n) for n in stack): return None, False` (before
  selection). Claude only.
- **Test** — mark a note `sending`, push another, POST `/api/notes/next {"event":"UserPromptSubmit"}`
  → `note: None`. Red today.

### m9. "(N more queued)" ignores the pause
- **Defect** — `store.py:642-643` counts pushed notes regardless of `_queue_is_paused`; a paused
  queue draining its one Send-now note tells Claude "(3 more queued)" that will not come.
- **Way** — when `paused`, count only `now is True` notes. Test: paused queue, one Send-now and two
  regular → `remaining == 0`. Red today.

### m10. Lines whose last token opens a Claude picker
- **Defect** — a note ending in an `@token` leaves Claude's file picker open; Enter then accepts
  the suggestion instead of submitting. `_note_box_matches` fails on the next pass, so the note is
  left mangled in the box and marked unconfirmed. Not yet confirmed on a real capture (rule 7).
- **Fix direction / Way** — capture a real screen first; if confirmed, `typeable` (M1 helper)
  rejects a line whose final whitespace-delimited token starts with `@`, held with the line-fit
  reason (so M1 lets the Stop hook take it).
- **Test** — `typeable("[ai-tracker note] look at @src/x.py", 200)` is False; fixture-based
  `type_note` sends no `\r`.

### m11. Unpinned foreground probes on `pt.fd` can read a reused descriptor
- **Defect** — `_foreground_is_claude(p.fd)` outside `_LOCK` in `registry.py:544`
  (`_attached_pty` — this decides M1's Stop suppression), `term_notes.py:52`, `term_vt.py:5579`
  (`attached`), `_claude_busy`, `_session_live`. If `finish` closes the master and another pane's
  open reuses the number between the attribute read and `tcgetpgrp`, the probe answers for the
  other pane. da234f4 fixed only `kill()`. Low probability; the note write itself is safe (pinned).
- **Way** — read `pgid = os.tcgetpgrp(pt.fd)` under `_LOCK` (as `kill()` now does) and pass the
  pgid to a `_fg_claude_pid_for_pgid(pgid)` split out of `_fg_claude_pid`.
- **Test** — `test_fd_close_and_write_sites`-style source assertion that every `tcgetpgrp(` on a
  `pt.fd` happens under `_LOCK` or on a pinned fd.

### m12. 9f52afe weakened one timing test
- **Defect** — `tests/test_folder_terminal.py:1274-1282`: the bound went from `< 5 s` to `< 20 s`
  for `startup_wait=0.5` (a 40x regression now passes), and the phases went from "prompt for one
  sample, then the rc job" to "rc job always", so the briefly-at-prompt branch is no longer
  exercised. The other 9f52afe changes still assert the real behaviour (inject never writes while
  body rows change; idle reap still asserted; INJECT_* restored in tearDown).
- **Way** — `it = iter([S]); phases = lambda _pt: next(it, J)` keeps one prompt sample then the
  job, deterministically; bound `< startup_wait + INJECT_MAX_WAIT + 3` with `monotonic`.
- **Test** — the test itself; check it fails with `FOLDER_STARTUP_WAIT` forced to 10.

---

## Overall clean fix list

1. **M1+M2+m10 (one helper):** add `term_notes.typeable(text, width)` and `term_vt.note_width(pt)`;
   `_note_line_fits` delegates to `typeable`; `_idle` holds an untypeable next note without
   claiming; `/api/notes/next` Stop pops only untypeable notes when a pane is attached (via a new
   `accept` predicate on `pop_next_note_record`, width computed before the flock).
2. **M2:** `type_note` touches the pane only when `sent`; `_deliver` uses "note changed" when the
   claimed note is gone.
3. **m3:** `Pty.last_key` stamped by keyboard writes; `NOTE_QUIET = 30.0`; `_idle`/`_deliver` use it.
4. **m5:** clear `_HOLD` for every sid not in this sweep's targets.
5. **m7:** record the write generation in `_inject_guard`; `_inject_write` refuses a changed one.
6. **m8:** `pop_next_note_record` returns nothing while the sid has a note in flight.
7. **m9:** `remaining` counts only Send-now notes while paused.
8. **m11:** foreground probes read `tcgetpgrp` under `_LOCK`.
9. **m6:** amend the conventions exception (generation guard instead of "lock on every swap/close";
   list the `ps`/`pgrep` probes).
10. **m12:** restore the one-prompt-then-job phase and a tight elapsed bound.
Every item ships the red-first test named in its finding. External-terminal setting: no change.
