# Technical plan — xterm attach render, xterm fit, permission prompts as decisions

Author: plan agent (opus), 2026-12-17. Shaped by `/tracker-gap`: each fix lands once at a shared
seam (server raw-stream seam, `postResize`/`XtermTerminal`, the shared `decisions`/`waiting`
shapes), ships tests that go red without it, and keeps `make check` green. Source not edited.

Re-verified against the tree at `21e81c2` (file:line below are from that read):

- `term_vt.raw_stream` (term_vt.py:5984-6040) subscribes a fresh `queue.Queue` under `pt.lock`
  and replays nothing; its docstring calls this "a KNOWN GAP". `_reader` (term_vt.py:1888-1963)
  does `screen.feed(data)` and `_tee_raw(pt, data)` inside the SAME `with pt.lock:` — so a
  snapshot taken under `pt.lock` at subscribe time is exactly the state the next teed byte
  continues from. That is the atomicity hook for A.
- `resize_pty` (term_vt.py:4802-4831) calls `_set_winsize` OUTSIDE `pt.lock`, then
  `screen.resize` inside it.
- `vendor/addon-fit.js` `proposeDimensions()` reads `getComputedStyle(term.element.parentElement)`
  height/width (border-box under app.css's global `box-sizing: border-box`) and subtracts only the
  `.xterm` element's own padding. The parent is `.vtpane.vtxpane` (padding 4px 6px,
  ext_vt.css:284; 10px 14px in fullscreen via `#ext_vt.vtfull .vtpane`, ext_vt.css:508) — so cols
  are over-proposed by ~1-4 and rows by ~1. `_correctFitOverflow` (ext_vt.js:1932-1952) trims rows
  only.
- `postResize` (ext_vt.js:360-364): fire-and-forget fetch, `.catch` swallows, no ordering.
  `_build` (ext_vt.js:1830-1846) only POSTs from `term.onResize`, which xterm does not fire when
  fit lands on the constructor's 80x24.
- Live pid file shape confirmed on disk (`~/.claude/sessions/10887.json`, read keys only):
  `status: "waiting"`, `waitingFor: "permission prompt"`, `statusUpdatedAt: <int epoch ms>`.
  `_PIDFILE_FIELDS` (claude.py:1256) omits `waitingFor`/`statusUpdatedAt`. Subagent
  `agent-*.meta.json` carries `description`, `toolUseId`, `finished` (bool) — confirmed.
- Trap found while confirming the shape: a naive whole-file "unmatched tool_use" scan of a
  subagent transcript reports dozens of open calls, because `api-request-blob` lines echo
  `tool_use` blocks. The pending-call scan MUST skip `_BLOB_TYPES` (claude.py:2564) and only
  consider `assistant`/`user` lines — and it must only consider calls after the last real user
  prompt, not the whole file.

---

## A. A newly attached xterm viewer starts blank

**Capability.** Every xterm (raw-stream) viewer of an existing PTY — modal, new tab, SSE
reconnect — immediately shows the current screen, then live bytes with no gap or duplicate.

**Asymmetry.** Grid viewers get a `since=-1` full repaint from `Screen`; raw viewers get only
future bytes. Seam: `raw_stream()` — the one route every xterm viewer uses. No client renderer
change, no SIGWINCH trick, no delay.

### A1. `Screen.serialize(scrollback=0) -> bytes` (term_vt.py, new public method on `Screen`)

Pure read of emulator state (never touches `v`/`row_v`, like `history()`). Emits, in order:

1. `ESC c` (RIS). xterm.js `fullReset` → core `reset()` → `_bufferService.reset()` (verified in
   vendor/xterm.js), so an EventSource auto-reconnect that receives a second bootstrap repaints
   cleanly instead of stacking.
2. `ESC[?7l` — autowrap off while painting, so a row wider than the receiving xterm truncates
   instead of wrapping into the next row.
3. Primary buffer: the last `min(scrollback, len(self.scrollback))` history lines, then all
   `rows` primary rows, joined by `ESC[0m\r\n` (no trailing CRLF after the last row). Written
   linearly so history lands in xterm's own scrollback. Each line = `_paint_line(text, runs)`:
   for each segment, `ESC[0m` + (`ESC[<code>m` if styled) + chars; ends `ESC[0m`.
   Use `self._encode_row(self.primary[r])` (not `_row_entry`, which reads `self.grid`).
4. If `self.alt`: position at `_saves[0]` (the primary save `_enter_alt` stored) with its SGR
   (`ESC[0;<code>m`) and DECOM, then `ESC[?1049h` (which itself DECSCs into xterm's primary slot
   and clears the alt buffer), then paint each alt row with `ESC[<r+1>;1H` + `_paint_line` (alt has
   no scrollback, so absolute positioning, not CRLF).
5. Current-buffer DECSC slot: if `self._saves[int(self.alt)]` is set (and, for the primary while
   not alt, it is not the slot consumed in step 4), CUP to it, apply its SGR/origin, `ESC 7`.
6. Modes: `ESC[?7h` if `self.autowrap`; `ESC[<top+1>;<bot+1>r` if the region is not full-screen;
   `ESC[?6h` if `origin_mode`; `ESC[?1000h`/`?1002h`/`?1003h` from the three `_mouse_*` flags;
   `?1006h`, `?1004h`, `?2004h` when set; `?25l` when the cursor is hidden; `?1h` and `ESC =` when
   tracked (A2); `ESC]0;<title>BEL` when `self.title` (title is control-char-stripped).
7. Cursor: `ESC[<row>;<col>H` (row relative to `scroll_top` when `origin_mode`). If
   `pending_wrap`, instead CUP to `(cur_r, cols-1)` and re-emit that one cell's char under its own
   SGR, which recreates the pending-wrap state in xterm.
8. Current SGR: `ESC[0m` then `ESC[<self._cur_code>m` if non-empty.
9. `self._pending` appended verbatim — a partial escape or UTF-8 sequence the parser is holding;
   the next teed bytes complete it in xterm exactly as they will in `Screen`.

Helpers: `_paint_line(text, runs)` (static) and `_sgr_for(attrs)` extracted from
`_recompute_code` (term_vt.py:1003) so a saved cursor's attrs can be turned into a code; 
`_recompute_code` then becomes `self._cur_code = self._sgr_for(self._attrs())` (no behavior change).

### A2. Track two input-encoding modes the bootstrap must restore (term_vt.py `Screen`)

`self.app_cursor` (DECCKM `?1`, in `_dispatch_private` next to `?7`, term_vt.py:836) and
`self.app_keypad` (`ESC =` / `ESC >` in `_handle_escape`, currently the "unrecognized ESC" 2-byte
branch). Both reset in `_reset()`. Not added to `snapshot()` (grid client does not need them).
Without them a fresh viewer of `less`/`vim` sends `CSI A` where the app enabled `SS3 A`.

### A3. Atomic bootstrap at subscribe (term_vt.py `raw_stream`, `_raw_stream_body`)

In `raw_stream`, replace `with pt.lock: pt.raw_queues.append(q)` with:

```python
with pt.lock:
    if pt.screen is not None:
        q.put_nowait(("size", pt.screen.cols, pt.screen.rows))
        try:
            boot = pt.screen.serialize(scrollback=RAW_BOOT_SCROLLBACK)
        except Exception:
            boot = b""                       # fallback: today's behavior, never a 500
        if boot:
            q.put_nowait(boot)
    pt.raw_queues.append(q)
```

Same lock `_reader` holds across `feed`+`_tee_raw`, so no byte can land between the snapshot
and the subscription (gap) or be both in the snapshot and the queue (duplicate).
`RAW_BOOT_SCROLLBACK = 1000` module constant (Decision 2).

`_raw_stream_body`: items are now `bytes` or a `("size", cols, rows)` tuple. A tuple writes
`event: size\ndata: {"cols":C,"rows":R}\n\n` (named, like `notice`, so the default `onmessage`
byte writer never sees JSON). Bytes path unchanged. Update both docstrings (remove the KNOWN GAP
paragraph; document the bootstrap frame and the `size` event).

`_tee_raw(pt, data)` is generalized to `_tee_raw(pt, item)` — its drop-oldest logic is item-
agnostic already; only the docstring changes.

### A tests (red without the fix)

- `tests/test_term_vt.py::TestScreenSerialize` (new): round-trip `Screen(c,r).feed(s.serialize())`
  must equal the source on: every primary row's `_encode_row`, alt grid rows, `alt`, cursor,
  `pending_wrap`, scroll region, `origin_mode`, `autowrap`, `cursor_visible`, mouse flags,
  `mouse_sgr`, `focus_events`, `bracketed_paste`, `app_cursor`, `app_keypad`, `_cur_code`, both
  `_saves` slots, and the last N scrollback lines. Cases: each real capture in
  `tests/fixtures/vt_{zsh,vim,tput}.bin` fed in 3 random split points; synthetic alt-screen with
  primary content + DECSC in both buffers; DECSTBM + DECOM; SGR mid-state; pending wrap; a
  stream cut inside an escape and inside a UTF-8 char, then the remainder fed to BOTH screens —
  states must stay equal (proves step 9).
- `TestRawStreamRoute::test_late_viewer_gets_current_screen` (new, beside term_vt.py tests at
  tests/test_term_vt.py:3766): real pty prints a marker, wait for it in `pt.screen`, THEN attach a
  raw viewer; first frame is `event: size`, next `data:` frame decodes to bytes containing the
  marker. Red today (blank).
- `test_attach_mid_stream_is_gap_free` (new): child prints 2000 numbered lines with small sleeps;
  attach mid-run; after exit, `Screen(c,r).feed(<all bytes received by the viewer>)` rows equal
  `pt.screen` rows. Catches both a gap and a duplicate. (PTY-timing test: keep the line count
  modest; see memory note on load-sensitive term_vt tests.)
- `test_bootstrap_serialize_failure_falls_back` (patch `Screen.serialize` to raise → stream still
  opens, size event still sent, no 500).

---

## B. xterm viewers do not fit their pane, and viewers fight over one PTY size

**Capability.** An xterm viewer always proposes the cols/rows that fit its pane's content box;
the PTY ends at the size the viewer the user is using asked for; every other viewer of that PTY
renders at the PTY's real size instead of mis-wrapping.

**Seam.** `postResize` (both renderers call it) and `XtermTerminal` (modal and new tab both build
it), plus `resize_pty` on the server.

### B1. Fit against the content box (ext_vt.js `XtermTerminal`, ext_vt.css)

- Constructor (ext_vt.js:1796-1800): after creating `pane`, add
  `var host = document.createElement("div"); host.className = "vtxhost"; pane.appendChild(host);
  this.host = host;`. `_build` (ext_vt.js:1830) calls `term.open(this.host)` instead of
  `this.pane`. Everything else that references `this.pane` (bell flash, observePane, focus) stays.
- ext_vt.css: `.vtxpane { padding: 4px 6px; display: flex; flex-direction: column; }`,
  new `.vtxhost { flex: 1 1 auto; min-height: 0; min-width: 0; position: relative; padding: 0; }`,
  and move `.vtxpane .xterm { height: 100% }` to `.vtxhost .xterm { height: 100%; }`.
  addon-fit now reads the host — a zero-padding box exactly the content box — in normal and
  fullscreen (the fullscreen 10px/14px stays on the pane, outside the host). Vendored addon is
  not edited (rule 2).
- `_correctFitOverflow` (ext_vt.js:1932): measure against `this.host.getBoundingClientRect()`
  (no padding arithmetic), and also trim cols: if `.xterm-screen` right edge > host right + 0.5,
  `term.resize(term.cols - 1, term.rows)`. Same 2-iteration bound.

### B2. Wait for the font before the first measure; refit after (ext_vt.js)

- `XtermTerminal.prototype.attach`: `_loadXtermAssets().then(_termFontReady).then(build)` where
  `function _termFontReady() { var f = document.fonts; if (!f || !f.load) return Promise.resolve();
  return Promise.race([f.load("400 12px 'JetBrains Mono'").catch(function(){}),
  new Promise(function (r) { setTimeout(r, 1500); })]); }` — xterm.js measures the cell once at
  `open()`; measuring the fallback face then swapping (`display=swap`, index.html:15) is the
  mis-measure.
- In `_build`, after the first fit: `if (document.fonts && document.fonts.ready)
  document.fonts.ready.then(function () { self._doResize(); });` (cheap; covers a late swap of a
  weight).

### B3. Serialized, coalesced resize POSTs; always an explicit initial size (ext_vt.js)

Replace `postResize` (ext_vt.js:360) with a per-tty single-flight pump:

```js
var _rz = {};   // tty -> {busy, want:{cols,rows}, sent:"c x r"|null}
function postResize(tty, cols, rows, force) {
  var s = _rz[tty] || (_rz[tty] = { busy: false, want: null, sent: null, tries: 0 });
  s.want = { cols: cols, rows: rows };
  if (force) s.sent = null;
  return _rzPump(tty, s);
}
function _rzPump(tty, s) {
  if (s.busy || !s.want) return Promise.resolve();
  var w = s.want, key = w.cols + "x" + w.rows;
  if (key === s.sent) return Promise.resolve();
  s.busy = true;
  return fetch("/api/term/resize", { method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(ttyBody(tty, w)) })
    .then(function (r) { s.sent = r && r.ok ? key : null; s.tries = r && r.ok ? 0 : s.tries + 1; },
          function () { s.sent = null; s.tries++; })
    .then(function () { s.busy = false;
      if (s.sent === null && s.tries > 2) return;          // give up until the next fit/focus
      if (s.tries) return new Promise(function (r) { setTimeout(r, 400); }).then(function () { return _rzPump(tty, s); });
      return _rzPump(tty, s); });                           // latest `want` wins; dedupe vs sent
}
```

Latest-wins per tty, at most one in flight, a failed POST is retried and never recorded as sent.
Grid renderer (`measureAndResize`) inherits it unchanged.

`_build` (ext_vt.js:1846): after `fit.fit(); this._correctFitOverflow();` add
`postResize(self.ttyId, term.cols, term.rows, true);` — always assert this viewer's size, even
when fit landed on 80x24 and `onResize` never fired.

### B4. Size ownership: the viewer you used last owns the size; others mirror the PTY (ext_vt.js)

(Decision 1.) Client rules, all in `XtermTerminal`:

- **Claim** on interaction: `this.pane.addEventListener("focusin", claim)` and a
  `visibilitychange` listener (visible + pane connected) → `claim = debounce(function () {
  self._doResize(); postResize(self.ttyId, self.term.cols, self.term.rows, true); }, 150)`.
  Removed in `destroy()` with the other listeners.
- **Mirror** the authoritative size: in `_openStream`, `self.es.addEventListener("size", fn)`
  where `fn` parses `{cols, rows}` and, if they differ from `term.cols/rows`, sets
  `self._remoteSize = true; term.resize(cols, rows); self._remoteSize = false;`.
  The `term.onResize` handler (ext_vt.js:1839) becomes
  `if (!self._remoteSize) postResize(self.ttyId, sz.cols, sz.rows);` — mirroring never posts,
  so two open viewers cannot ping-pong. A non-owner may clip or leave blank space until it is
  focused; that is the visible cost of one PTY having one size.
- Ordering is safe: the `size` event travels on the same SSE connection, in queue order, ahead
  of the child's SIGWINCH repaint bytes (B5), so a mirroring viewer resizes before it writes them.
  The owner receives the echo of its own POST, which equals its fit (no-op).

### B5. Server: ioctl + Screen resize + size broadcast under one lock (term_vt.py `resize_pty`)

```python
with pt.lock:
    changed = (cols, rows) != (pt.screen.cols, pt.screen.rows)
    _set_winsize(pt.fd, rows, cols)          # moved inside: the reader can no longer feed
    pt.screen.resize(cols, rows)              # post-SIGWINCH bytes into the old-size Screen
    if changed:
        _tee_raw(pt, ("size", cols, rows))    # ordered with the bytes the child emits next
```

The ioctl is a non-blocking syscall; holding `pt.lock` across it delays the reader by
microseconds. Response shape unchanged (`{ok: true}`).

### B tests (red without the fix)

- tests/test_term_vt_exec.py (node harness, mocked `Terminal`/`FitAddon`/`fetch`/`EventSource`):
  - `test_xterm_opens_into_zero_padding_host`: `term.open` receives an element with class
    `vtxhost` whose parent is the `.vtpane` (red: opened on the pane).
  - `test_resize_posts_are_serialized_latest_wins`: three `postResize` calls while the first
    fetch is pending → exactly two fetches, second body is the third size; a rejected fetch is
    retried and not counted as sent (red: three concurrent fetches).
  - `test_initial_size_posted_even_without_onResize`: fit mock leaves 80x24, no `onResize` → one
    resize POST at build (red: none).
  - `test_size_event_mirrors_without_posting`: dispatch `size` {cols:120, rows:40} → `term.resize`
    called with it, no fetch (red: no listener).
  - `test_focus_claims_size`: `focusin` on the pane → a forced POST of the fitted size.
  - `test_build_waits_for_font`: `document.fonts.load` pending → `term.open` not yet called;
    resolve → called (and the 1.5 s timeout path also builds).
- tests/test_term_vt.py: `test_resize_ioctl_runs_under_pty_lock` (patch `_set_winsize` to
  record `pt.lock.locked()` → True; red today) and `test_resize_tees_size_event_to_raw_viewers`
  (queue receives `("size", c, r)`; and none when the size is unchanged).
- CSS assertion (existing static-CSS test style): `.vtxhost` has no padding and
  `.vtxhost .xterm { height: 100% }` exists.

---

## C. Permission prompts count as open decisions / "waiting on you"

**Capability.** When Claude Code is blocked on a tool-permission prompt, the session shows as
waiting on the user everywhere (board "Waiting on you", rail, detail glow), and the detail's
Decisions panel shows an open entry naming the pending tool call when that can be known for
certain.

**Asymmetry.** `waiting` is derived only from unanswered `AskUserQuestion` (claude.py:564-583,
`_tail_scan`; 3183-3188, `_transcript_pass`) and blocked daemon jobs (`_blocked_jobs`,
claude.py:1407). The pid file already says `waiting`/`permission prompt`; only `session_state()`
(used by agent_cli) reads it. Auggie writes no permission evidence on disk → it inherits the
shape and fills nothing (documented asymmetry; `decisions`/`waiting`/`needs` already defaulted by
`registry.all_sessions`/`parse_any`).

**Seam.** The shared `decisions` entry shape and the list dict's `waiting`/`needs`/`now_line`.
The entry builder lives in `util.py` so any provider that later finds permission evidence emits
the same shape. Existing renderers (app.js:2462-2476, ext_cr_detail.js:1176-1200 and 2846-2875,
overview "now") render it with no structural change.

### C1. Read the live wait (providers/claude.py, beside `_blocked_jobs`)

```python
_WAIT_FIELDS = ("pid", "procStart", "sessionId", "status", "waitingFor", "statusUpdatedAt")
_WAIT_KINDS = ("permission prompt",)        # the only waitingFor value ever copied out

def live_waits():
    """sid -> {"for": "permission prompt"|"other", "since": float epoch s|None, "pid": int}
    for pid files whose status is "waiting", validated like running_sessions(): int pid named
    by the file, alive, procStart == ps lstart. The status filter runs FIRST, so `ps` forks only
    for waiting files (normally zero). Never raises."""
```

- `waitingFor` is compared to `_WAIT_KINDS`; any other value becomes `"other"` and is never
  stored, returned or logged (same pattern as the wrapper-label data note).
- `statusUpdatedAt` kept only when `type(...) is int` and > 0 → seconds.
- `_PIDFILE_FIELDS` / `running_sessions()` unchanged (no reason to widen them).

### C2. Find the pending call, conservatively (providers/claude.py)

```python
_NOT_PERMISSION = {"AskUserQuestion", "Agent", "Task"}   # already a decision / a subagent's parent

def _open_calls(path, nbytes=96000):
    """Memoized via util.file_pass("claude.opencalls", ...): tool_use blocks on `assistant` lines
    in the 96 KB tail, AFTER the last real typed user prompt, with no tool_result in the tail.
    Skips _BLOB_TYPES and every non assistant/user line. Each:
    {"id", "tool", "t" (iso), "desc", "cmd", "file"} — desc = input.description[:200] if str,
    cmd = input.command[:300] only for Bash, file = input.file_path[:300] only for
    Read/Edit/Write/NotebookEdit/MultiEdit. No other input field is copied (MCP inputs can hold
    secrets)."""

def pending_permission(sid, path, wait):
    """(call|None, n_candidates). Candidates = _open_calls(main) + _open_calls(each
    <sid>/subagents/agent-*.jsonl whose .meta.json `finished` is not True; newest 32 by mtime),
    minus _NOT_PERMISSION, minus calls whose timestamp is later than wait["since"] + 2 s.
    Exactly one candidate -> that call, with "agent" = the subagent meta `description`[:80]
    ("" for main). Otherwise None. Never raises."""
```

Conservative direction is deliberate: excluding a tool that can prompt could MIS-attribute to a
different call; leaving a non-prompting tool in only makes the result ambiguous (unattributed,
which is honest). ExitPlanMode stays a candidate — it is a real approval prompt.

### C3. Shared entry builder (util.py)

```python
def permission_decision(t, call=None, n=0):
    """Provider-neutral open decision for a tool-permission prompt. Same shape as an
    AskUserQuestion entry plus kind="permission", tool, agent. The prompt's on-screen reason is
    never logged, so it is never shown or guessed."""
    # attributed:   q = "Allow **<tool>**" + (": `<cmd>`" | " `<file>`") + ("\n\n<desc>")
    #               + ("\n\n_in subagent: <agent>_")
    # unattributed: q = "Claude Code is waiting on a permission prompt. The tool and reason are
    #               shown only in the session's own terminal." (+ " <n> calls are pending." if n>1)
    return {"kind": "permission", "open": True, "t": t, "answer": "",
            "tool": call["tool"] if call else "", "agent": call.get("agent", "") if call else "",
            "questions": [{"q": q, "header": "Permission", "options": []}]}
```

Transient by design: the entry exists only while the pid file says waiting; nothing records the
prompt or its answer, so there is no "decided" history for it (stated in the panel copy).

### C4. Wire it into the list and the detail (providers/claude.py)

- `list_sessions` (claude.py:1569): `waits = live_waits()` once per call. Per row:
  `w = waits.get(sid)`; `perm_wait = bool(w)`. If `w and w["for"] == "permission prompt"`:
  `call, n = pending_permission(sid, f, w)` (only these rows pay for it) and
  `needs = "permission: " + now_phrase(call desc/cmd/tool)` or `"permission prompt"`;
  `now_line = "⧖ " + needs` (live by construction — the pid is alive). A `"other"` wait sets
  `waiting` only. `"waiting": sm["waiting"] or job_waiting or perm_wait`; `"needs"` prefers the
  blocked-job question, then the permission phrase.
- `parse_session` (claude.py:3311-3335): `w = live_waits().get(sid)`; when it is a permission
  wait, append `permission_decision(iso(w["since"]), *pending_permission(sid, path, w))` to the
  decisions list before the existing sort (open entries still sort first); `"waiting": ... or
  bool(w)`. `meta["ended"]` is untouched (an open tool call already makes the tail not ended).
- Auggie (`providers/auggie.py`): no code change; one test pins that its detail carries no
  `kind: "permission"` entry.

### C5. SPA copy only (no new data path)

- app.js:2474 footer: `x.kind==="permission"` → "awaiting your approval — approve or deny in the
  session's terminal" instead of "awaiting your answer".
- ext_cr_detail.js:2866 / 1195 foot lines: same one-line kind switch ("Approve or deny in the
  session's terminal. The tracker never writes to it."). Board needs no change (`waiting`,
  `needs` already drive "Waiting on you" and the awaiting tile line, ext_cr_board.js:84, 2946).

### C6. Conventions data note (`.claude/rules/conventions.md`, rule 6)

Add: *Data note (permission prompt as open decision, user-requested 2026-12-17: "this kind of
operation or question should also counted as decisions/open questions"): `aitracker/providers/
claude.py` may read, from `~/.claude/sessions/<pid>.json`, `status`, `waitingFor` (kept only as
the fixed value "permission prompt", any other value reduced to "other") and `statusUpdatedAt`
(int), for a file whose pid is alive and whose procStart matches; and, for a session in such a
wait, the tails of its main transcript and its unfinished `subagents/agent-*.jsonl` (newest 32)
plus their `.meta.json` `description`/`finished`, copying out only a pending call's tool name,
`input.description` (≤200), a Bash `input.command` (≤300) and a file tool's `input.file_path`
(≤300). No other tool input value is copied into a response, cache, log or file; nothing is
written.* (Commands are already exposed in `commands`; this adds no new class of content.)

### C tests (new `tests/test_permission_waits.py`, fixture style of tests/test_jobs_waiting.py)

Temp `config.PROJECTS` + `config.LIVE_SESSIONS_DIR`; pid file `<os.getpid()>.json`;
`_ps_lstart` patched to the written procStart.

1. Main-transcript Bash open, pid waiting/permission → list row `waiting` True, `needs` names the
   description; detail has one open `kind: "permission"` entry with `tool: "Bash"` and the command;
   detail `waiting` True. (Red today: `waiting` False, no entry.)
2. Subagent-only Bash open with meta description → entry `agent` = that description.
3. Running Bash, pid `status: "busy"` → no entry, `waiting` False (the marker gates it).
4. Two open candidates (main Bash + subagent Edit) → one unattributed entry, `tool` "", text says
   2 calls pending; `waiting` True.
5. The only call has a tool_result → unattributed entry while the pid says waiting; nothing once
   the pid says busy.
6. Dead pid; pid alive but procStart mismatch (reused pid); file name ≠ pid → nothing.
7. `waitingFor: "something else"` → `waiting` True, no decision entry, and the raw string appears
   nowhere in the JSON of list or detail.
8. A call timestamped after `statusUpdatedAt + 2 s` is not a candidate.
9. `api-request-blob` line echoing a `tool_use` is ignored (the trap above).
10. Hygiene: an MCP tool_use whose input holds a fixture token → token absent from list/detail
    JSON.
11. Finished subagent (`finished: true`) open call is not a candidate.
12. Auggie detail has no permission entry.
13. Perf guard: with 20 non-waiting pid files, `live_waits()` runs `ps` zero times.

Self-check (`aitracker/cli.py::_selfcheck`, rule 9): one assertion for C (case 1, synthetic) and
one for A (serialize round-trip of a short synthetic alt-screen stream).

---

## Sequencing (one worktree, one branch, one push — rules 5/9 and conventions 13/14)

1. **A server** (A1-A3 + tests). Server-only; fixes the blank modal by itself, because the
   client already writes every unnamed frame. Lands first because B5's `size` item and the
   bootstrap share the queue-item generalization.
2. **B server** (B5 + tests) — adds the `size` event the client starts consuming in 3.
3. **B client** (B1-B4 + node tests + CSS). Depends on 2 for the mirror path; B1/B2/B3 are useful
   on their own.
4. **C** (C1-C6 + tests + selfcheck), independent of 1-3; may run in parallel with them.
5. `make check` (prefix `unset TRACKER_AUTH OR_KEY_CMD;`; one module per process if memory
   pressure kills the run), `/branch-sync`, push to `personal`.
6. Restart (`make serve`) — UI and parse changes are baked at startup — then prove end to end:
   open an idle Claude session's terminal in the modal (screen present immediately, no keypress),
   open it in a new tab (fits, no clipped last row/col in normal and fullscreen), focus the modal
   again (tab mirrors), and with a session parked on a permission prompt curl `/api/list` and
   `/api/session?id=` for `waiting: true` and the `kind: "permission"` entry.

## Risky spots and fallbacks

- **Serializer fidelity (A).** `Screen` treats every code point as one column (documented gap)
  and ignores charset designation, so a bootstrapped row containing wide chars/emoji or DEC
  line-drawing can be offset or show ASCII until the app redraws that row; per-row painting with
  autowrap off confines any offset to its row. Fallback: `serialize()` raising → no bootstrap
  (today's behavior); a kill switch `TRACKER_RAW_BOOTSTRAP=0` in config (read at call time)
  restores today's stream exactly if a real session shows garbage.
- **Bootstrap size.** 1000 history lines ≈ 100-200 KB once per attach (base64 +33%). Bounded by
  the constant; fine on loopback, acceptable on a tunnel. Decision 2 can lower it.
- **Size mirroring (B4).** A non-owner viewer shows the PTY's size, not its own pane; if users
  find that worse than a mis-wrap, revert B4's mirror listener alone (B1-B3, B5 still stand).
- **Permission attribution (C).** Attribution requires exactly one candidate; anything else is the
  honest unattributed entry, never a guess. The only signal that a prompt exists is the pid
  file — if a future Claude Code renames `waitingFor`, the entry degrades to `waiting` only
  (case 7), not to a wrong claim.

## Decisions for the user

1. **Who owns the terminal size when the modal and a new tab show the same session?**
   Recommended: the viewer you last focused owns it; the other renders at the session's real size
   (may clip or leave space) until you click into it. Alternatives: smallest viewer always wins
   (tmux style: nothing clips, larger panes waste space and the size changes when a small tab
   opens), or keep last-resize-wins with no mirroring (today: the other viewer mis-wraps).
2. **How much history to replay when a terminal view opens.** Recommended: last 1000 lines of the
   session's scrollback plus the screen. Alternatives: visible screen only (smallest, but
   scrolling up in a fresh view shows nothing), or all 5000 retained lines.
3. **Permission prompts we cannot pin to one tool call.** Recommended: still show an open
   "waiting on a permission prompt" decision (no tool named) and mark the session waiting.
   Alternative: mark the session waiting but add no decision entry unless exactly one call is
   identified.

## Decisions taken (2026-12-21, main thread)
User asked to run plan → implement → one fable review → branch-sync → tracker-push without stopping. The three open decisions take the plan's recommendations:
1. Size owner when two viewers show one PTY: the last-focused viewer.
2. Replay depth on viewer open: last 1000 lines.
3. Permission prompt not pinned to one call: generic open decision ("permission prompt", no tool named) plus waiting.
Contract: "see why the terminals when already opened takes time to render in the main app screen ... opening it in a new tab renders but not in the app; also when the terminal is rendered in the new tab it doesnt fit properly" + "this kind of operation or question [permission prompt] should also counted as decisions/open questions". Verdicts filled at ship.
