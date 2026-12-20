# Adversarial review: live-fix-observe (commit 1ae7850)

Reviewer brief: assume the implementer's report is false. Base `personal/main` = `c13adbc`, head `1ae7850`.
Review only: no source edits; every experiment ran in a scratch rsync copy of the worktree.

## Verdict

**Revise (one High).** The change works as a feature (smoke server on port 8811: every line stamped, one
start-up line per worker, nothing after; bundle builds and `--version` runs; 21 new tests green; neighbour
modules test_notify, test_tindex, test_usage_acc, test_service green), but the stdout/stderr wrapper makes
concurrent log lines merge, which the plan (risk 2) and the implementer's report both call "unchanged / not a
regression". It is a regression, measured below.

Count: Blocker 0, High 1, Medium 0, Low 4 (two left alone by design).

## What I checked and found sound

- **Red-proof, re-run independently** (scoped text mutation in the scratch copy, file restored after each):
  removing `stamp_streams()` from `cli.main` turns `test_cli_main_stamps_before_run` red; removing the tindex
  loop's `_SWEEP_LOG.after(...)` turns `test_index_loop_logs` red; removing
  `_LAST_BYTES = budget - max(0, remaining)` turns `test_usage_sweep_records_bytes_consumed` red. All three
  green again after restore. The wiring tests do reach the real `start()` loop bodies (`_real_start`).
- **Placement:** `stamp_streams()` runs after every early-return branch of `cli.main()` (`--version`,
  `--help`, `--selfcheck`, pending CLI, service install/uninstall/status), so nothing a tool parses is stamped.
- **Bundle:** `python3 scripts/bundle.py` then `python3 dist/tracker.py --version` prints `ai-tracker 1.1.0`;
  the file parses; `stamp_streams` is defined and called. tindex/usage_acc/notify are not in ORDER (unchanged).
- **Stream users:** no `sys.stdout/err` `fileno/buffer/writelines/reconfigure`, no `stdout=sys.stdout`,
  no `faulthandler`, no `logging` handler, no `dup2` in `aitracker/`. `update.restart_in_place` only calls
  `.flush()` (delegated). Nothing reads `~/Library/Logs/ai-tracker-server.log` back. `log_message` is a no-op.
- **tindex scope:** only `from . import config, util`, the `_SWEEP_LOG` global, and three lines in
  `start()`'s `run()` loop. `sweep()` and the search/query path are untouched.
- **Leaks:** every line carries counts only. `stop=error:<x>` comes from fixed reason strings or exception
  class names, further reduced to `[A-Za-z0-9_-]`, 40 chars. notify logs `runs`/`hour` only, never title,
  project, argv or `NOTIFY_CMD`. No new file write, socket or process (conventions rule 6 intact).
- **Rate limiter thread-safety:** each `SweepLog` is driven by exactly one thread (the worker loop); no
  production code calls `tindex.sweep` / `usage_acc.sweep` outside the worker. No lock needed.

## Findings

### H1 (High) — the wrapper makes concurrent `print()` lines merge and lose their stamp

- **Defect:** `aitracker/util.py` `_Stamped.write` (lines ~1428-1446). `print(x, file=f)` issues two writes,
  `write(x)` then `write("\n")`. On a C-level stream (the real `sys.stderr` TextIOWrapper) both happen inside
  one C call with no bytecode boundary, so another thread cannot run between them. `_Stamped.write` is
  Python code, so the GIL can switch between the two writes: thread A writes `"lineA"` (stamped, `_bol=False`),
  thread B writes `"lineB"` (no stamp, `_bol` is False), then both newlines arrive.
- **Repro** (`scratchpad/lfo/race1.py`, real line-buffered file, 8 threads x 2000 `print()`,
  `sys.setswitchinterval(1e-6)`):
  - baseline, unwrapped file: `16000 lines, malformed 0`
  - wrapped with `_Stamped`: `16000 lines, malformed 1284`, e.g.
    `2026-12-20T01:15:54 thread2 line12thread0 line22` followed by an empty line.
  - The same 8 threads calling `w.write(line + "\n")` once each: `malformed 0`.
  The server prints from several threads at once (the notify, index and usage start-up lines land in the same
  second; ThreadingHTTPServer handlers, term_vt resume lines, tracebacks). Expected: one stamped line per
  logical line. Actual: merged lines with the second line's stamp missing, plus blank lines.
- **Fix direction:** make line assembly per thread and hand the inner stream only whole lines, in one write,
  under the lock. Must NOT change: split on `"\n"` only (no `splitlines`), no stamp on a `\r` segment, no stamp
  on an empty line, flush of the inner stream when a line completes, attribute delegation, idempotent wrap,
  the `TRACKER_LOG_STAMP=0` switch.
- **Way:** in `_Stamped`, replace the shared `_bol` with a `threading.local()` holding `pend` (this thread's
  unterminated text) and `cont` (its earlier partial was already flushed out, so the next line continues it);
  use `threading.RLock()` (a SIGTERM handler that prints while the main thread is inside `write` would
  otherwise deadlock on a plain Lock). Shape:
  ```python
  def write(self, text):
      if not text:
          return 0
      tl = self._tl
      head, nl, tail = (getattr(tl, "pend", "") + text).rpartition("\n")
      tl.pend = tail
      if nl:
          cont, tl.cont = getattr(tl, "cont", False), False
          out = "".join(("" if (i == 0 and cont) or not ln else log_stamp()) + ln + "\n"
                        for i, ln in enumerate(head.split("\n")))
          with self._lock:
              self._s.write(out)
              self._s.flush()
      return len(text)

  def flush(self):
      tl = self._tl
      pend = getattr(tl, "pend", "")
      if pend:
          with self._lock:
              self._s.write(("" if getattr(tl, "cont", False) else log_stamp()) + pend)
          tl.pend, tl.cont = "", True
      self._s.flush()
  ```
  `flush` must be defined on the class (it is currently delegated by `__getattr__`), so `print(..., flush=True)`
  and `update.restart_in_place`'s pre-exec `sys.stdout.flush()` still push a partial line out. Known edge to
  state in the docstring: an unterminated partial line written by a non-main thread that never flushes is
  dropped at exit (the interpreter flushes only through the main thread). Sibling path: `SweepLog.note` should
  also emit with one call, `sys.stderr.write(line + "\n"); sys.stderr.flush()`, so it is atomic even when the
  wrapper is off. Update plan risk 2 and the impl report's "unchanged" line.
- **Test (red before the fix):** in `tests/test_sweep_log.py` `StampTests`, add
  `test_stamped_threads_never_merge_lines`: wrap an `io.StringIO`, patch `util.log_stamp` to return `"T "`,
  set `sys.setswitchinterval(1e-6)` (restore the old value in `finally`), run 8 threads x 500
  `print("t%d l%d" % (i, k), file=w)`, then assert every line of the output matches `^T t\d+ l\d+$` and the
  count is 4000. Today this fails with roughly 8-11% malformed lines. Keep the existing \r, print and
  delegation tests green; add one for `flush()` emitting a stamped partial and the next write continuing it
  without a second stamp.

### L1 (Low, leave alone) — the index worker's first line always says `bytes=0`

- **Defect:** `util.SweepLog.after` (`nbytes = 0 if self._prev_bytes is None`). tindex's `bytes_indexed` is a
  DB-wide `SUM(offset)` (tindex.py ~280), so there is no baseline before the first sweep. Smoke on 8811:
  `worker=index stop=budget pct=2 docs=20 sweeps=1 busy=0 bytes=0 ms=828` although that sweep indexed data.
- **Direction:** no change now. Taking `bytes_indexed` before `sweep()` in the loop would report the whole
  existing index as the first sweep's bytes after a restart, which is worse. The correct fix is tindex's
  `sweep()` exposing its consumed bytes (as usage_acc's `_LAST_BYTES` does), which is in the sweep body another
  session owns; do it in handover step 2. Document it in the README line ("the first index line's bytes is
  not known").
- **Way / test:** when step 2 lands: a module global `_LAST_BYTES` in tindex set from `budget - remaining`,
  passed as `nbytes=`; a test like `test_usage_sweep_records_bytes_consumed` for tindex, red before.

### L2 (Low) — test suite is not hermetic when a developer exports `TRACKER_LOG_STAMP=1`

- **Defect:** `tests/__init__.py` uses `setdefault("TRACKER_LOG_STAMP", "0")`. With `TRACKER_LOG_STAMP=1`
  in the shell, `python3 -m unittest tests.test_service` passes but prints 9 stamped lines: an in-process
  `cli.main()` wraps the runner's real streams for the rest of the process.
- **Direction:** force the value; the suite should not depend on the caller's shell. Nothing else changes.
- **Way:** `_os.environ["TRACKER_LOG_STAMP"] = "0"` in `tests/__init__.py`.
- **Test:** `TRACKER_LOG_STAMP=1 python3 -m unittest tests.test_service 2>&1 | grep -cE '^[0-9]{4}-[0-9]{2}-[0-9]{2}T'`
  prints 9 before, 0 after.

### L3 (Low, leave alone) — usage worker never logs `lock-busy` for its own lock, and keeps stale bytes on that path

- **Defect:** `usage_acc.sweep` returns `dict(_STATE)` when `_SWEEP_LOCK` is held, before `_LAST_BYTES = 0`,
  so the run loop would log the previous sweep's bytes again and the previous state, not `lock-busy`.
- **Direction:** no change: only the worker thread calls `usage_acc.sweep` in production, so the path is
  unreachable today. If a second caller is ever added, move `_LAST_BYTES = 0` above the lock check and set
  `state='busy'` on that early return.
- **Test (if changed):** call `sweep()` with `_SWEEP_LOCK` held and `_LAST_BYTES=99`; assert `_LAST_BYTES == 0`.

### L4 (Low) — README says "nothing while it is idle"; with any live session the workers are never idle

- **Defect:** README line added at ~84. `SweepLog.after` counts progress whenever `bytes_indexed` or
  `docs/built_pct` moves, which happens on most sweeps while any Claude session is writing its transcript, so
  the index and usage workers each log every 10 minutes all working day (~6 lines/hour/worker, ~300/day), into
  a log with no rotation (~13 MB/year).
- **Direction:** behaviour is the agreed policy; fix the wording only. Say "at most one every 10 minutes while
  it has new data to index, and nothing when there is none".
- **Way:** edit the README bullet. **Test:** none needed (docs).

## Consolidated clean fix list

1. **H1:** `util._Stamped`: per-thread line buffer (`threading.local` `pend`/`cont`), whole stamped lines
   written in one inner `write` under a `threading.RLock`, inner flush per completed line, explicit `flush()`
   that emits a stamped partial; `SweepLog.note` writes `line + "\n"` in one call. Add
   `test_stamped_threads_never_merge_lines` and a partial-flush test; prove red by reverting `write`.
   Correct plan risk 2 and the impl report.
2. **L2:** `tests/__init__.py`: `_os.environ["TRACKER_LOG_STAMP"] = "0"` (not `setdefault`).
3. **L4 + L1:** README bullet: "at most one every 10 minutes while it has new data, nothing when there is
   none; the first index line's bytes is not known".
4. **L1, L3:** no code change; L1 goes to handover step 2 (tindex `sweep()` exposes its consumed bytes).

Then re-run `tests.test_sweep_log`, `tests.test_service`, `tests.test_notify`, `tests.test_tindex`,
`tests.test_usage_acc` (one module per process), the full gate, and a smoke server on a free port >= 8801.
