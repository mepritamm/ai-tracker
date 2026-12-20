# Plan: make the background sweeps observable (handover section 3, step 1 only)

Worktree: `.claude/worktrees/live-fix-observe`, branch `live-fix-observe`, base `personal/main` = `c13adbc`.
Source brief: `.claude/worktrees/tracker-improvements/reports/HANDOVER-live-check-fixes.md` §3 step 1 + "Common rules".
Out of scope: steps 2-3 (profiling, cap proposal) and anything in `tindex.py` beyond the sweep log line
(another session is changing the tindex search/query path).

## Contract (verbatim, step 1)

> 1. Add timestamps to the server's log lines, and one concise line per background sweep (worker,
>    docs/bytes done, duration, why it stopped: budget, lock busy, done) — rate-limited so an idle
>    server stays quiet. Test the format and the rate limit.

## What exists today (read from the code)

- No shared log helper. ~70 `print(...)` sites write to stdout or stderr with mixed prefixes
  (`ai-tracker: ...`, `[ai-tracker] terminal ...`, `ai-tracker resume req=...`, bare `transcript-pass ...`),
  across `server.py`, `cli.py`, `agent_cli.py`, `term_vt.py` (~30), `term_notes.py`, `store.py`, `util.py`,
  `update.py`, `providers/claude.py`. Under launchd both streams go to `~/Library/Logs/ai-tracker-server.log`
  (`schedule.svc_log_path`, plist `StandardOutPath`/`StandardErrorPath`). `server.Handler.log_message` is silenced.
- The only timestamped log is `pending._log` (own file, `time.strftime("%Y-%m-%dT%H:%M:%S")`).
- Workers, started from `server.run()` (server.py:1517-1534):
  - `tindex.start()` -> closure `run()`: `sweep(); time.sleep(_INTERVAL=30)`. `sweep()` returns `status()`
    = `{state: idle|building|ready|busy|unavailable, docs, bytes_indexed (cumulative), built_pct, reason}`.
    `busy` = `DB_LOCK.acquire(timeout=2)` failed. Logs nothing.
  - `usage_acc.start()` -> closure `run()`: `sweep(); time.sleep(30)`. Same state vocabulary; `busy` =
    `_transaction()` could not take `tindex.DB_LOCK` in 2 s (the index/usage contention step 2 will measure).
    Bytes consumed (`budget - remaining`) is a local, not exposed. Logs nothing.
  - `notify._loop()`: `tick()` every `NOTIFY_TICK=10` s via `_TEST.wait`; exceptions swallowed by `pass`.
    `tick()` returns the number of commands run. Logs nothing.
- Only the worker loops call `sweep()` in production (no other `.sweep(` caller in `aitracker/`).
- Tests call `server.run(...)` in-process (test_save_json_mode, test_index_search, test_service,
  test_term_notes, test_pending_routes, test_update_routes) and `cli.main()` (test_service, test_selfcheck,
  test_integration, test_pending_tick, test_save_json_mode). Existing stderr-text assertions
  (test_pass_cache, test_transcript_fold, test_resume_identity, test_selfcheck:1680) use
  `contextlib.redirect_stderr`, which replaces `sys.stderr` and so is unaffected by a stream wrapper.
- `dist/` is not tracked; `scripts/bundle.py` flattens `util.py` and `cli.py` into one namespace (imports
  dropped), so a helper used by `cli.py` must be imported as `from .util import name`, not `util.name`.
  `tindex/usage_acc/notify` are not in the bundle's ORDER.

## Design

### A. Timestamps: wrap the process's stdout/stderr once, at the production entry point

One helper in `aitracker/util.py` stamps every line written to `sys.stdout` / `sys.stderr`. It is installed
in `cli.main()` immediately before `run(...)` (the only path both `make serve` and the launchd `--service`
job take: `python -m aitracker`). **Zero edits to the ~70 existing print sites** (most are in `term_vt.py`,
which other sessions edit heavily).

Format: `YYYY-MM-DDTHH:MM:SS ` (local time, seconds, one space) — identical to `pending._log`, so the two
logs read the same. Example: `2026-12-20T14:03:05 ai-tracker: proxy cycle: ...`.

```python
# util.py  (add `import time` to line 1's import list)
def log_stamp(t=None):
    """Prefix for one server log line: local time to the second, then a space (same as pending._log)."""
    return time.strftime("%Y-%m-%dT%H:%M:%S ", time.localtime(t))

class _Stamped:
    """Line-stamping proxy for a text stream. Splits on "\n" only (never str.splitlines, which also
    splits on \r/\x0b/\x1c and would stamp mid-line). Flushes the inner stream when a write ends a line,
    so the launchd log (a block-buffered file) shows a line when it happens. Every other attribute
    (fileno, isatty, encoding, buffer, flush) delegates to the wrapped stream."""
    def __init__(self, stream):
        self._s, self._bol, self._lock = stream, True, threading.Lock()
    def write(self, text):
        if not text:
            return 0
        with self._lock:
            parts = text.split("\n")
            out = []
            for i, part in enumerate(parts):
                last = i == len(parts) - 1
                if part and self._bol:
                    out.append(log_stamp())
                out.append(part if last else part + "\n")
                if not last:
                    self._bol = True
                elif part:
                    self._bol = False
            self._s.write("".join(out))
            if "\n" in text:
                self._s.flush()
        return len(text)
    def __getattr__(self, name):
        return getattr(self._s, name)

def stamp_streams():
    """Stamp every server log line. Idempotent; off when TRACKER_LOG_STAMP=0 (the test suite sets it,
    so in-process cli.main() calls don't wrap the test runner's streams). Returns True when wrapped."""
    if os.environ.get("TRACKER_LOG_STAMP", "1") == "0":
        return False
    for name in ("stdout", "stderr"):
        cur = getattr(sys, name)
        if cur is not None and not isinstance(cur, _Stamped):
            setattr(sys, name, _Stamped(cur))
    return True
```

Note on the empty-line rule: a write of `"\n"` alone (print's `end=`) emits no stamp (empty part), so a
blank line stays blank and `print("x")` -> `write("x")` + `write("\n")` gives exactly one stamped line.

`cli.py`: add `stamp_streams` to an existing `from .util import ...` (new import line `from .util import
stamp_streams`), and call `stamp_streams()` on the line before `run(host=..., ...)` (cli.py:242). Nothing
earlier in `main()` (the `--selfcheck`, `--version`, service-install prints) is stamped — those are CLI
output for a human at a terminal, not server log lines.

`tests/__init__.py`: add `_os.environ.setdefault("TRACKER_LOG_STAMP", "0")` next to the ZDOTDIR line.

### B. One rate-limited line per background sweep

Shared in `aitracker/util.py` (both producers + notify use it; one policy, no fork):

```python
SWEEP_LOG_EVERY = 600.0   # while a worker is busy or making progress: at most one line per 10 min
SWEEP_LOG_GAP = 60.0      # never more than one line per worker per minute, even on state changes

_STOP = {"building": "budget", "ready": "done", "idle": "done", "busy": "lock-busy"}

def sweep_stop(state, reason=""):
    """Map a worker status to why the sweep stopped: budget | lock-busy | done | off | error:<reason>."""
    if state in _STOP:
        return _STOP[state]
    if state == "off":
        return "off"
    return "error:" + (re.sub(r"[^A-Za-z0-9_-]+", "-", str(reason or state)).strip("-")[:40] or "unknown")

class SweepLog:
    """One concise, rate-limited stderr line per background worker.
    Emits: the first sweep after start (proves the worker runs); a change of class
    (work = budget|lock-busy, done, off, each error:<x>) once SWEEP_LOG_GAP has passed since the last line;
    otherwise at most every SWEEP_LOG_EVERY while the class is work/error or the sweeps made progress;
    `force` emits regardless of the window and the gap. An idle worker (done, no progress) is silent.
    Each line aggregates the sweeps since the previous line, so suppressed sweeps are not lost."""
    def __init__(self, worker, every=SWEEP_LOG_EVERY, gap=SWEEP_LOG_GAP, clock=time.monotonic):
        ...  # worker, every, gap, clock; _last_at=None, _last_cls=None, _prev_bytes=None, _reset_acc()
    def note(self, stop, ms, progressed=False, force=False, nbytes=0, **fields):
        """Record one sweep; print and return the line when the policy says so, else None."""
    def after(self, status, started, nbytes=None):
        """Convenience for tindex/usage_acc: derive stop from status['state'/'reason'], ms from
        self.clock()-started, nbytes from `nbytes` or the delta of status['bytes_indexed'] (clamped >= 0;
        the index's cumulative counter drops when docs are removed), progressed = nbytes > 0 or
        docs/pct changed; fields pct=status['built_pct'], docs=status['docs']."""
```

Class key: `"work"` for budget/lock-busy, else the stop itself. Accumulators since the last emitted line:
`sweeps`, `busy` (count of lock-busy sweeps), `bytes` (sum), `max_ms`. Printed with
`print(line, file=sys.stderr, flush=True)` — `sys.stderr` looked up at call time (stamped in production,
redirectable in tests).

**Exact line format** (key=value, fixed order, greppable; the timestamp comes from A):

```
ai-tracker: sweep worker=<index|usage|notify> stop=<budget|lock-busy|done|off|error:X> <fields...> sweeps=<n> busy=<n> bytes=<n> ms=<last> max_ms=<max>
```
- index/usage fields: `pct=<built_pct> docs=<docs>` (docs = the worker's own done/cursor count).
- notify fields: `runs=<commands run since last line> hour=<len(_RUNS)>`, no bytes worth reporting (always 0;
  keep the column for one parser).
- No session ids, titles, paths or command text ever appear (notify's exception forbids leaking them; the
  line carries counts only).

Example (live index building, usage contending):
```
2026-12-20T14:03:05 ai-tracker: sweep worker=usage stop=budget pct=14 docs=812 sweeps=20 busy=6 bytes=734003200 ms=2004 max_ms=2210
```

Volume bound: idle server -> 0 lines after the one start-up line per worker. Building -> <= 6 lines/hour/worker.
Worst case (class flapping every sweep) -> <= 60 lines/hour/worker (the GAP floor).

### C. Wiring (smallest diff per worker)

`aitracker/tindex.py` — **only these lines** (the run loop + one import + one module global; `sweep()` and
the query path are not touched):
```python
from . import config, util                      # was: from . import config
_SWEEP_LOG = util.SweepLog("index")             # after _SEARCH = threading.local()

    def run():
        while True:
            started = time.monotonic()          # + 
            try:
                sweep()
            except Exception as exc:
                _STATE.update(state='unavailable', reason=type(exc).__name__)
            _SWEEP_LOG.after(status(), started) # +
            time.sleep(_INTERVAL)
```
Bytes for the index come from the `bytes_indexed` delta (net bytes indexed), because `sweep()`'s local
`remaining` is off limits here.

`aitracker/usage_acc.py`:
- module global `_LAST_BYTES = 0` next to `_NEXT`; `_SWEEP_LOG = util.SweepLog("usage")` (util is already
  imported).
- in `sweep()`: add `_LAST_BYTES` to the `global` line; set `_LAST_BYTES = 0` right after the
  `_SWEEP_LOCK.acquire(blocking=False)` succeeds; set `_LAST_BYTES = budget - remaining` on the success path after the
  `with _transaction()` block (next to the `_STATE.update(state='building' if incomplete ...)`). Not a
  `_STATE` key, so no route or `rollups()` shape changes.
- run loop: same two lines as tindex, `_SWEEP_LOG.after(dict(_STATE), started, nbytes=_LAST_BYTES)`.

`aitracker/notify.py` — `_loop()` stops swallowing silently:
```python
_SWEEP_LOG = util.SweepLog("notify")            # import util alongside config
def _loop():
    while True:
        started = time.monotonic()
        try:
            n = tick()
            stop = "done" if config.NOTIFY_CMD else "off"
        except Exception as exc:
            n, stop = 0, util.sweep_stop("unavailable", type(exc).__name__)
        try:
            _SWEEP_LOG.note(stop, (time.monotonic() - started) * 1000, progressed=n > 0, force=n > 0,
                            runs=n, hour=len(_RUNS))
        except Exception:
            pass  # monitoring must not take down the server
        _TEST.wait(NOTIFY_TICK)
```
`force=n > 0`: every notify command run gets a line (already capped at MAX_PER_HOUR=20). Default config
(`NOTIFY_CMD` unset) -> one `stop=off` line at start, then silence.

The tindex/usage `after(...)` calls also go inside `try/except Exception: pass` (a logging bug must never
kill a worker thread; the existing loops already guard `sweep()` the same way).

## Tests first (new file `tests/test_sweep_log.py`), then prove red

Run with `unset TRACKER_AUTH OR_KEY_CMD; python3 -m unittest tests.test_sweep_log -v` (one module per
process; the full gate gets OOM-killed when piped).

Format and stamping (util):
1. `test_log_stamp_format` — `log_stamp(fixed_epoch)` matches `^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d $` and equals
   `time.strftime("%Y-%m-%dT%H:%M:%S ", time.localtime(t))`.
2. `test_stamped_prefixes_each_line_once` — `_Stamped(io.StringIO())` with `util.log_stamp` patched to
   return `"T "`: writes `"a\nb"`, `"c\n"`, `"\n"`, `"d"` -> `"T a\nT bc\n\nT d"`. Covers print's split
   writes, blank lines and partial lines.
3. `test_stamped_does_not_split_on_carriage_return` — `"x\ry\n"` -> one stamp.
4. `test_stamped_delegates_attributes` — `fileno`/`encoding`/`isatty` come from the inner stream.
5. `test_stamp_streams_idempotent_and_off_switch` — with `TRACKER_LOG_STAMP=0` returns False and leaves
   `sys.stdout`/`sys.stderr` identical; with `=1` wraps both, a second call does not double-wrap; streams
   restored in `finally`.
6. `test_cli_main_stamps_before_run` — env `TRACKER_LOG_STAMP=1`, `mock.patch("aitracker.cli.run")` whose
   side effect records `isinstance(sys.stderr, util._Stamped)`; call `cli.main()` with plain argv (no
   service flags; patch whatever `test_service` already patches for the in-service guard) -> recorded True.
   Restore streams.

Sweep line and rate limit (util.SweepLog, fake clock):
7. `test_sweep_line_exact_format` — first `note("budget", 2004.4, nbytes=100, pct=14, docs=812)` returns
   exactly `ai-tracker: sweep worker=usage stop=budget pct=14 docs=812 sweeps=1 busy=0 bytes=100 ms=2004 max_ms=2004`
   and the same text lands on `redirect_stderr`.
8. `test_idle_worker_is_quiet` — after the first line, 240 `note("done", 5)` calls 30 s apart (2 h) -> 0 lines.
9. `test_building_emits_every_ten_minutes_with_aggregates` — `budget` every 30 s for 25 min -> lines at
   t=0, 600, 1200 only; the t=600 line says `sweeps=20` and the summed bytes.
10. `test_class_change_emits_after_gap` — budget@0 (line), done@30 (suppressed: < GAP), done@60 (line,
    `stop=done`), lock-busy@90 + budget@120 (same class `work`, no immediate line).
11. `test_busy_counted_not_flapping` — alternating budget/lock-busy every 30 s for 10 min -> 2 lines, the
    second with `busy=10`.
12. `test_error_class_and_reason_sanitised` — `sweep_stop("unavailable", "no file locking on this platform")`
    == `"error:no-file-locking-on-this-platform"`; a new error reason is a new class.
13. `test_force_bypasses_window` — `note("done", 1, force=True, runs=1)` inside the window emits.
14. `test_after_uses_bytes_indexed_delta` — `after({'state':'building','bytes_indexed':100,...})` then 250
    -> second sweep counted 150; a drop to 50 counts 0.
15. `test_sweep_stop_table` — building->budget, ready->done, idle->done, busy->lock-busy, off->off.

Wiring (one per worker; this is what goes red if a loop forgets to call the log):
16. `test_index_loop_logs` — patch `tindex._STARTED=False`, `tindex.available` -> `(True, '')`,
    `tindex.sweep` -> returns a building status, `tindex.time.sleep` -> raises a private `_Stop`, and
    `threading.Thread` -> capture `target`; call `tindex.start()`, run the captured target under
    `assertRaises(_Stop)` with `redirect_stderr` -> one line containing `worker=index stop=budget`.
    Reset `_SWEEP_LOG` to a fresh `SweepLog("index")` in setUp so test order does not matter.
17. `test_usage_loop_logs` — same pattern on `usage_acc` (patch `sweep` to set `_LAST_BYTES=4096` and
    `_STATE` building) -> `worker=usage ... bytes=4096`.
18. `test_usage_sweep_records_bytes_consumed` — real `usage_acc.sweep(budget_bytes=..)` over a temp
    fixture transcript (reuse the fixture helper `tests/test_usage_*.py` already use) -> `_LAST_BYTES > 0`
    and `<= budget`.
19. `test_notify_loop_logs_off_and_errors` — patch `notify._TEST.wait` to raise `_Stop`; with
    `NOTIFY_CMD=None` one line `worker=notify stop=off`; with `tick` raising `ValueError` -> `stop=error:ValueError`.

Prove red (per the Verification rule — revert the fix, watch it fail, restore):
- Tests 1-15 fail with `AttributeError` before util lands; after landing, prove the logic: make
  `_Stamped.write` return `self._s.write(text)` (no stamp) -> 2,3 red; make `SweepLog.note` always emit -> 8,
  9, 10, 11 red; drop the aggregate reset -> 9 red.
- 16/17/19: delete the `_SWEEP_LOG.after(...)` / `.note(...)` line in each loop -> red; restore.
- 6: delete the `stamp_streams()` call in `cli.main` -> red.
- 18: drop the `_LAST_BYTES = budget - remaining` line -> red.
Record each red/green pair (command + one-line result) in the PR/commit notes section of this file.

## Sequencing

1. `util.py`: `import time`, `log_stamp`, `_Stamped`, `stamp_streams`, `sweep_stop`, `SweepLog`,
   constants. Tests 1-5, 7-15 green. (Lands first: everything else depends on it, and it is pure.)
2. `tests/__init__.py` env default; `cli.py` import + call. Test 6 green; run test_service,
   test_selfcheck, test_integration modules (each in its own process) to confirm nothing else changed.
3. `usage_acc.py` wiring + `_LAST_BYTES`. Tests 17-18.
4. `notify.py` wiring. Test 19.
5. `tindex.py` wiring — last, smallest, and re-read right before editing (the other session is in this
   file; touch only `start()`'s `run()`, the import line and the module global).
6. README: one line under the service log bullet (README.md:83): lines are timestamped and each background
   worker writes `ai-tracker: sweep worker=...` at most every 10 min while it is working.
7. `/branch-sync`, full gate (`unset TRACKER_AUTH OR_KEY_CMD; make check` -> `selfcheck ok`; commit with a
   >2 min Bash timeout, the hook runs the gate), push the branch to `personal`.
8. Smoke on an isolated server: scratch `git checkout-index` copy, `PORT=8800 TRACKER_NO_BROWSER=1
   python -m aitracker > /tmp-scratch/out.log 2>&1` with a copied `index.db` (or empty), wait 70 s,
   confirm each line starts with a timestamp and there is exactly one `sweep worker=` line per worker,
   then stop it by its own PID. Never touch 8787/8790.

## Risky spots and fallbacks

1. **Global stream wrapper** surprises something that type-checks `sys.stdout`/uses `.buffer` writes.
   Grep found no `sys.stdout =`, `dup2` or `faulthandler` in `aitracker/`. Children started with inherited fds
   (`update._run`, ptys) bypass the wrapper — their output stays unstamped, same as today. Fallback: switch
   the install off with `TRACKER_LOG_STAMP=0` (also the user's escape hatch), or fall back to design B below.
2. **Interleaving**: `print()` issues two writes; two threads printing at once can still interleave exactly
   as today (the lock only protects one write). Not a regression; noted.
3. **Log spam**: bounded by GAP (60 s) per worker; typical building load 6 lines/hour/worker; idle 0.
   The service log has no rotation — at the bound that is ~4 KB/hour worst case.
4. **Tests that assert old stderr text**: all use `redirect_stderr` (bypasses the wrapper) and the suite runs
   with `TRACKER_LOG_STAMP=0`, so no existing assertion changes. If any integration test reads the server's
   real stdout line-by-line (none found), it would need the stamp stripped.
5. **Concurrent edits to tindex.py**: our hunk is confined to `start()`; if branch-sync conflicts there,
   keep both sides and re-add the two lines (use the branch-sync skill).
6. **Bundle**: `cli.py` uses `from .util import stamp_streams` (bundle drops the import; the name is in the
   flattened namespace). New util names (`log_stamp`, `_Stamped`, `stamp_streams`, `sweep_stop`, `SweepLog`,
   `SWEEP_LOG_*`) collide with nothing (grepped). `make bundle` smoke: `python dist/tracker.py --version`.

Alternative considered (fallback B): a `util.log(msg, stream=sys.stderr)` helper and converting every print
site. ~70 call sites across 9 files, half in `term_vt.py` which other sessions edit — a large, conflict-prone
diff for the same output. Rejected unless risk 1 materialises.

## Decisions the user may want to overrule

1. **Stamp by wrapping stdout/stderr at `cli.main()`** (zero call-site edits, also stamps tracebacks and
   third-party output) instead of converting ~70 print sites to a helper. Includes a new env off-switch
   `TRACKER_LOG_STAMP=0` (needed so the test suite's in-process `cli.main()` calls don't wrap the runner).
2. **Rate limit = 10 min while working, 60 s floor, silent when idle**, with one start-up line per worker and
   every notify command run logged. Say if you want 5 min, or no start-up line.

## Constraints honoured

Stdlib only; no new files besides the test module and this plan; no outbound network; no new state files;
the conventions exceptions for tindex/usage_acc ("never inside a request handler", caps unchanged) and
notify ("writes nothing", no ids in output) still hold — the new output is counts only, on stderr.
