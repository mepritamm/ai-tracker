# Review 3: new routes, security surface and UI

Reviewer: opus adversarial pass. Code: `ti-INT` range 7eaf456..23094a1 plus scratchpad
P8b.patch (image gallery), P8c.patch (lineage), P8d.patch (find bar). Contract:
`ti-INT/.claude/rules/conventions.md` (data notes and the notify-command exception).
Paths below are relative to `ti-INT` unless they name a patch.

Counts: 0 blocker, 5 major, 11 minor. Areas checked with no defect are listed at the end.

---

## MAJOR

### M1. Notify: the shipped `{title}` example is AppleScript injection (command execution)

- **Defect.** `aitracker/notify.py:103-114` (`_safe`, `_argv`) strips only non-printable
  characters. The Config help text that ships with the feature
  (`aitracker/web/ext_cr_dialogs.js:2491`) tells the user to save
  `["/usr/bin/osascript","-e","display notification \"{title}\" with title \"Claude done\""]`,
  which puts the token inside an AppleScript string literal.
  Repro: a session whose title is `x" & (do shell script "touch /tmp/pwn") & "`, or whose cwd
  basename contains `"` (a cloned repo directory name), finishes a long turn. Actual: argv[2]
  becomes `display notification "x" & (do shell script "touch /tmp/pwn") & "" with title ...`
  and osascript runs the shell command. Expected: the title is shown as text. The title comes
  from `session_label()`: the user's rename, or Claude's AI title / custom title, which the
  model derives from conversation content (repo text, web pages). So text an attacker can
  plant ends up executed.
- **Fix direction.** Values must never be parsed as code by the documented example, and the
  sanitiser should not let a value close a quoted string. Keep single-pass substitution, the
  120-character cap, and the token set exactly as the exception states.
- **Way.** (1) Change the help-text example to pass the title as data:
  `["/usr/bin/osascript","-e","on run argv","-e","display notification (item 1 of argv) with title \"Claude done\"","-e","end run","{title}"]`
  (and update the README line at `README.md:265` if it gets an example). (2) Defence in depth
  in `_safe`: also drop `"`, `\` and the backtick (`c.isprintable() and c not in '"\\\x60'`).
  This stays within the exception ("control-character-stripped" is a minimum). Both `{title}`
  and `{project}` go through `_safe`, so one edit covers both.
- **Test.** `tests/test_notify.py`: `_argv(['/usr/bin/osascript','-e','display notification "{title}"'], {'title': 'a" & (do shell script "id") & "', 'cwd': '/p/x"y', 'seconds': 60})`
  must contain no `"` coming from the value (red today). Add a test asserting that the help
  text's example keeps `{title}` as its own argv element (not inside a `-e` script).
- **Severity.** Major.

### M2. Events watcher runs `claude.running_sessions()` every second (spawns `ps`, reads transcripts), beyond its data note

- **Defect.** `aitracker/events.py:69` (`_fingerprint`) calls `claude.running_sessions()` on
  every 1 s sweep. That function (`providers/claude.py:1339-1384`) runs
  `ps -o lstart= -p <pid>` once per live pid (`_ps_lstart`, `subprocess.run`), globs
  `PROJECTS/*/<sid>.jsonl`, and reads transcript metadata (`_session_meta`, `session_state`,
  `session_label`) for every live session. Repro: open the dashboard with 5 live Claude
  sessions and watch `ps` spawns: about 5 per second, forever. The watcher is started by the
  first `/api/events` stream and never stops, and every page load opens a stream (see M3,
  m6). The update-channel data note allows only this: "its watcher thread stats directories
  and files the tracker already reads". Running a process, and reading transcripts every
  second, is outside that.
- **Fix direction.** The fingerprint needs only (session id, pid, procStart, status) from the
  pid files: no `ps`, no transcript reads, no title. Keep the content-free payload and the
  1 s cadence.
- **Way.** Move `notify._session_statuses()` (pid files only, `O_NOFOLLOW`, no process
  checks) into `providers/claude.py` as one shared `pidfile_statuses()`, and have both
  `notify.py` and `events._fingerprint` call it. Hash
  `(id, pid, procStart, status_raw)`. Auggie has no pid files, so it keeps its session-file
  stat; no Auggie change is needed.
- **Test.** `tests/test_events.py`: patch `subprocess.run` and `claude._session_meta` to raise
  and assert that `events.sweep()` still publishes a version on a pid-file status change
  (red today, because the fingerprint goes through `running_sessions`).
- **Severity.** Major (contract breach and steady CPU cost).

### M3. One SSE stream per tab, plus terminal streams, exhausts the browser's 6-connection limit; the server cap of 8 never triggers

- **Defect.** `aitracker/web/ext_cr_boot.js:394-412` opens `new EventSource('/api/events')`
  in every tab, and each open terminal pane holds another long-lived stream
  (`/api/term/screen` or `/api/term/raw`). On `http://127.0.0.1` (HTTP/1.1) Chrome allows 6
  connections per host across all tabs of a profile. Repro: two tabs, each with the event
  stream and two terminal panes, is 6 held sockets. Actual: every later `fetch` (`/api/list`,
  `/api/session`, keystrokes) queues forever and the dashboard freezes with no error. The
  server-side `MAX_EVENT_STREAMS = 8` (`events.py:15`) is above the browser limit, so the 503
  fallback never fires. Expected: the event stream never starves short requests.
- **Fix direction.** Hold at most one event stream per browser profile and leave room for
  polls. Keep the polling fallback and the 15 s slowdown while a stream is open.
- **Way.** In `ext_cr_boot.js`, open the EventSource only while
  `document.visibilityState === 'visible'` (close it on `hidden`, reopen on `visible`;
  `onerror` already restores 5 s polling). Better: elect one leader tab through
  `BroadcastChannel('ai-tracker-events')` and relay `v` events to the others. Lower
  `MAX_EVENT_STREAMS` to 4 so a stream-heavy client degrades to polling instead of
  deadlocking.
- **Test.** A JS harness test in `tests/test_events.py`: dispatching `visibilitychange` to
  hidden closes the EventSource and resets the intervals to the polling rate (red today: no
  visibility handling).
- **Severity.** Major.

### M4. Recovery banner: false "pause" every minute in a throttled background tab, a banner that never clears, and terminal-stream churn

- **Defect.** `aitracker/web/app.js:1674-1679` (`sideTick`) treats any interval gap over
  `LIST_GAP_MS` (+10 s while streaming) as sleep. Browsers throttle chained timers in hidden
  tabs to about once a minute after 5 minutes (Chrome intensive throttling, Safari and
  Firefox background throttling, App Nap). Repro: leave the dashboard in a background tab for
  10 minutes. Actual: `recoverAfterPause()` (`app.js:1667`) fires on every tick, about once a
  minute. Each call sets `slept=true`, calls `CR.recoverStreams()` (closes and reopens every
  open terminal's EventSource), and repolls. Because `slept` is never cleared,
  `listRecovered` (`app.js:1664`) re-shows "Connection recovered after a pause." with Reload
  on every poll until the page is reloaded. This happens even after a genuine sleep. The
  existing test `test_tick_then_visibility_does_not_reconnect_twice` pins only the
  single-tick case.
- **Fix direction.** Sleep detection belongs to a visible page. A hidden page is covered by
  the `visibilitychange` handler (`HIDDEN_RECOVERY_MS`). The banner is a one-time notice, not
  a permanent state. Keep the server-owned thresholds and `pageChanged` staying sticky.
- **Way.** In `sideTick`: `if (document.visibilityState === 'hidden') { lastListTick = now; loadSide(); return; }`
  before the gap check. In `listRecovered`: show the slept message once, then clear `slept`
  (a toast, or clear it after one successful poll), or add a dismiss control.
  `pageChanged` keeps its sticky Reload banner.
- **Test.** `tests/test_recovery.py`: hidden tab, `now += 60000; sideTick()` three times gives
  `recoveries === 0`. After a visible sleep plus two successful `listRecovered` calls, the
  banner is hidden. Both are red today.
- **Severity.** Major.

### M5. Lineage (P8c) reads the 96 KB tail of every transcript on each request, and read-only visitors can reach it

- **Defect.** P8c.patch `registry.lineage()` globs `PROJECTS/*/*.jsonl` and calls
  `_continued_in(path)` for every transcript (`providers/claude.py:1140-1162`: seek and read
  98304 bytes). It also globs `JOBS_DIR/*/state.json`. Repro: 3,000 transcripts means about
  290 MB of reads per click on Lineage. `/api/lineage` is added to `_RO_GET_ALLOW`, so a
  tunnel visitor can loop it. `etag=True` saves nothing, because the client uses plain
  `fetch` and the work happens before the hash.
- **Fix direction.** Do bounded work per request. Keep the "never resolves or writes forks"
  property and the 20-edge / 2000-node limits.
- **Way.** Memoise `_continued_in` results in memory keyed by `(path, st_size, st_mtime_ns)`
  (bounded LRU, for example 4096 entries) so repeat requests stat files instead of reading
  them. Optionally reuse the `tindex` file table when it is available. Add a module-level
  semaphore (1 to 2) around `lineage()`.
- **Test.** `tests/test_lineage.py`: call `lineage()` twice with `_continued_in`'s `open`
  counted; the second call opens 0 files when nothing changed (red today).
- **Severity.** Major.

---

## MINOR

### m1. `/api/image` (P8b): unbounded concurrent 32 MiB reads and JSON parses; list and fetch limits disagree
- **Defect.** P8b `_image_at` reads a line of up to 32 MiB, `json.loads` it, then
  base64-decodes it, on every request, with no concurrency limit (ThreadingHTTPServer). It is
  read-only-allowed. Repro: 20 parallel requests for a large screenshot line use several GB of
  RAM. Off-by-one: `_tp_step` lists refs when `len(raw) <= LIMIT` (no newline), while the
  fetch rejects `len(line) > LIMIT` (newline included), so a line of exactly LIMIT bytes is
  listed but returns 404. Auggie: `parse_auggie` lists every `image_node`, but
  `_auggie_image` refuses session files over 32 MiB, so those thumbnails show as broken.
- **Fix.** Add `threading.BoundedSemaphore(2)` around the drill in the `/api/image` branch
  (return 503 when busy). Use one limit for both checks (`len(raw) + 1`). Have
  `parse_auggie` omit image metadata when the file size is over `IMAGE_RECORD_LIMIT`. Keep
  nosniff, no-store and the four media types.
- **Test.** `test_image_gallery.py`: an exactly-limit line is either both listed and served,
  or neither. An over-limit Auggie file lists no images.

### m2. P8b and P8c allow-list hunks sit on a stale base; nothing pins the full read-only set
- **Defect.** Both patches edit `_RO_GET_ALLOW` from a base without `/api/insights` and
  `/api/events` (see the hunk context). Applied to ti-INT, they conflict, and a hand
  resolution can silently drop `/api/events`, `/api/insights` or `/api/retention`. Tests
  assert membership only for `/api/retention` and `/api/insights`, not `/api/events`, and
  not that `/api/notify/status` and `/api/prompts` stay out.
- **Fix.** After integration, add one test asserting `_RO_GET_ALLOW ==` the exact expected
  frozenset, with `/api/image` and `/api/lineage` included. Any later accidental add or drop
  then goes red.

### m3. `NOTIFY_CMD` argv is visible to read-only tunnel visitors through `GET /api/config`
- **Defect.** `aitracker/server.py:645-664` returns `config.snapshot()`, which includes
  `NOTIFY_CMD`, and `/api/config` is in `_RO_GET_ALLOW`. A notify command commonly carries a
  webhook URL (Slack, ntfy, Pushover) or a token argument, despite the "do not put secrets"
  hint.
- **Fix.** In the `/api/config` GET branch, when `self._readonly()`, replace the
  `NOTIFY_CMD` value with `{"set": bool(...)}` (or `[]`). Local callers are unchanged.
- **Test.** A read-only request to `/api/config` does not contain the saved argv strings.

### m4. Notify argv details
- Substitution also runs on argv[0] (`notify.py:114`). Leave element 0 untouched:
  `[cmd[0]] + [sub(p) for p in cmd[1:]]`.
- Substituted elements can exceed the 200-character element cap (several tokens, each up to
  120 characters). Cap each element at a sensible maximum after substitution.
- A value starting with `-` becomes an option for commands that take the token as a whole
  argument. Prefix such a value with a space, or document it.
- `models._clean_env()` meets the exception's list, but `OR_KEY_CMD` (a command that prints
  the OpenRouter key) is inherited by the notify child. Strip it as well. This tightens the
  exception; it does not widen it.
- **Test.** `_argv(['/x/{title}', '{title}'], ...)` leaves argv[0] unchanged. The env passed
  to `update._run` has no `OR_KEY_CMD`.

### m5. Unread: every completed session is unread on first run and after `seen.json` eviction
- **Defect.** `registry.py` (unread block): no seen record means `at = 0`, so
  `turn_end > 0` marks every ended session unread on upgrade, and again for any session
  evicted past 2000 entries. The Claude fallback `turn_end = mtime if ended` changes whenever
  something appends after the end (a title line, for example), so the session flips back to
  unread.
- **Fix.** Record a `since` epoch in `seen.json` on first use and treat
  `turn_end <= since` as read. Prefer the `turn_duration` timestamp and do not fall back to
  mtime for sessions with an existing seen mark. Covers Claude and Auggie alike: the rule
  lives in `registry.all_sessions`.

### m6. The events watcher never stops, and `remember()` globs every transcript on each `/api/list` call
- `events.start()` starts the thread once; it keeps sweeping after the last stream closes.
  Stop the loop when `_streams == 0` (clear `_started`).
- `remember()` (`events.py:34`) runs `glob(PROJECTS/*/*.jsonl)` inside the `/api/list`
  handler on every poll. Reuse the paths `all_sessions` already resolved, or memoise by
  directory mtime.

### m7. The 15 s streaming interval is a client literal in two files
- `app.js:1678` (`15000-LIST_POLL_MS`) and `ext_cr_boot.js:384,391` hard-code 15000. Rule 5
  says thresholds are server-owned. Add `LIST_STREAM_POLL_MS` to config, bake it in
  `page.build_page` and `_page_response`'s cache key, and use it in all three places.

### m8. Find bar (P8d): a scrollback fetch per keystroke, no current-match marker in grid mode, and an undeclared non-find render change
- `input` calls `scan(0)`, which calls `fetchScrollback(tty, 1, 5000)` on every keystroke
  (stale responses are dropped, but each one still costs the server). Debounce about 200 ms.
- In grid mode, `select()` only scrolls; every hit is painted the same, so "3 of 9" has no
  visible current match. Add a `vtfindhit--current` class for `state.index`.
- `_paintRow` now renders unstyled text in gaps and after the last styled run
  (`Screen._encode_row` emits styled runs only). The old code padded those gaps with spaces.
  That is a real rendering fix on the non-find path, bundled silently into the find bar. Keep
  it, name it in the commit message, and pin it with a no-query test (`"ab" + bold "cd"`
  renders `ab`).
- No new download: it uses the existing `/api/term/scrollback`, and xterm is touched only
  through `owner.term`. The `typeof` guards are present at both call sites.

### m9. Image gallery collapses whenever a new image arrives
- `renderImageGallery` rebuilds the container and sets `grid.hidden=true` on every signature
  change, so a live session closes the open gallery each time a screenshot lands. Carry the
  previous expanded state across the rebuild.

### m10. `/api/retention` scans every transcript on each request and is read-only-allowed
- `retention.claude_retention()` iterates `PROJECTS/*/*.jsonl` and opens each one
  (`_identity`) in the handler. Same remedy as M5: an mtime-keyed memo and a semaphore.
  (The other reviewer owns retention's data contract; this note covers the read-only
  exposure only.)

### m11. Lineage shows hidden sessions' titles to read-only visitors
- P8c `lineage()` adds every fork or continuation neighbour, including sessions in
  `hidden.json`, with its title. Filter by `load_hidden()` when the request is read-only, or
  always, to match `/api/list`.

---

## Checked, no defect (deliberately left alone)

- **ETag (4cfad9e).** The digest excludes `now`. `X-Server-Now` is restored on 304 by
  `cachedJSON`. Fresh headers (`X-Page-Hash`, `X-Read-Only`, `X-Term-Count`) still arrive on
  304. `no-store` is kept. A 404 gets no tag. Left alone: the second
  `json.dumps(sort_keys=True)` doubles serialisation CPU per poll (acceptable).
- **Header search (2e8ce4a).** Every user string goes through `h()` as a text node
  (`markTerms` builds `<mark>` nodes, not HTML). The query uses `encodeURIComponent`. It
  uses the existing read-only-allowed `/api/search`. No XSS.
- **SSE payload and cap.** Version counters and session ids only. The cap is enforced under
  the lock. A 503 is not treated as an open stream (6edf622 is correct). No socket from the
  watcher. The process and transcript-read issue is M2.
- **Recovery hash (fb8a069).** `_page_response` keys on exactly the values `build_page`
  substitutes. The build is byte-stable (sorted ext glob). The hash rides `X-Page-Hash` and
  `Server-Timing` and is computed server-side. The merge spot in `applyStreamIntervals`
  correctly resets `lastListTick`.
- **Notify clauses met.** Background thread only. `update._run` (no shell, stdin closed, own
  group, cwd `~`, 15 s timeout). Env strips `ANTHROPIC_*`, `*_API_KEY`,
  `OPENROUTER_API_KEY`, `GH_TOKEN`, `GITHUB_TOKEN`, `TRACKER_AUTH`. Validator: absolute
  executable regular file, at most 8 extra elements of at most 200 printable characters.
  Settable only by a local caller (`server.py:1004`). Busy to idle from pid files, once per
  turn, 20 per hour, quiet for 60 s. Test is local-only and only signals the thread. Status
  is local-only and not read-only-allowed.
- **Image route (P8b).** No traversal (`find_session`/`_safe_session_id` plus a realpath
  root check plus a final-component symlink refusal). SVG and other types get 415. `nosniff`,
  `no-store`, `inline`. HEAD goes through the same auth and read-only gate. Auggie
  `image_node` is covered. The client builds the DOM only, with encoded URLs.
- **Lineage (P8c).** Read-only: uses `load_forks()`, never `resolve_fork_child`. An empty or
  unresolved child is rejected by `safe_path_component`. The client renders through `text:`.
  Cycles are handled with `seen`.
- **Unread markup.** It reuses the existing `onclick="...('${s.id}')"` interpolation pattern
  (pre-existing, ids come from filenames). No new XSS class; left alone, to be fixed with the
  existing rows if ever.
- **`_RO_GET_ALLOW`.** New GETs: `/api/insights`, `/api/events`, `/api/retention` (allowed
  deliberately). `/api/prompts` and `/api/notify/status` are refused. No POST is reachable
  (deny-all before body parse).

---

## Overall clean fix list

1. Notify: change the help-text example to `on run argv` with `{title}` as its own argv
   element. In `_safe`, also drop `"`, `\` and the backtick. Do not substitute into argv[0].
   Cap substituted elements. Strip `OR_KEY_CMD` from the child env. (M1, m4)
2. Add `providers.claude.pidfile_statuses()` (moved from `notify._session_statuses`). Use it
   in `events._fingerprint` and `notify`, with no `running_sessions()` in the watcher. Stop
   the watcher at 0 streams. Memoise `remember()`'s glob. (M2, m6)
3. Event stream: only from a visible tab (or one leader tab through BroadcastChannel). Lower
   `MAX_EVENT_STREAMS` to 4. (M3)
4. Recovery: skip sleep detection while hidden. Make the slept banner one-shot. Make the
   streaming interval a server-baked `LIST_STREAM_POLL_MS`. (M4, m7)
5. Lineage: `_continued_in` memo keyed by size and mtime, a semaphore, and hidden-session
   filtering. (M5, m11)
6. Image: a semaphore around decode, one shared limit check, and Auggie oversized files list
   no images. Keep the gallery's expanded state across rebuilds. (m1, m9)
7. After integrating P8b and P8c: an exact-set test for `_RO_GET_ALLOW`. (m2)
8. Redact `NOTIFY_CMD` in `GET /api/config` for read-only callers. (m3)
9. Unread: a `since` epoch in `seen.json`, and no mtime fallback once a session has a seen
   mark. (m5)
10. Find bar: debounce the scan, add a current-match class, and name and pin the gap-text
    render fix. (m8)
11. Retention: memo and semaphore, as in item 5. (m10)
