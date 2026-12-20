# Implementation: make the background sweeps observable (handover §3 step 1)

Plan: `reports/live-fix-observe-plan.md` (decisions taken as recommended: stamp via one stdout/stderr wrap in
`cli.main()` with `TRACKER_LOG_STAMP=0` off-switch; rate limit = one line per worker per 10 min while working,
at most one per minute on a state change, silent when idle, one line per notify run).

Branch `live-fix-observe`, base `personal/main` = `c13adbc` (fetched; unchanged, so no sync was needed).
Commit: `1ae7850` (not pushed, per brief).

## Contract (verbatim) and verdict

> 1. Add timestamps to the server's log lines, and one concise line per background sweep (worker,
>    docs/bytes done, duration, why it stopped: budget, lock busy, done) — rate-limited so an idle
>    server stays quiet. Test the format and the rate limit.

| Clause | Verdict |
|---|---|
| Timestamps on the server's log lines | discharged: `util.stamp_streams()` in `cli.main()` before `run()` |
| One concise line per sweep: worker, docs/bytes, duration, why it stopped | discharged: `util.SweepLog`, line `ai-tracker: sweep worker=<w> stop=<budget|lock-busy|done|off|error:X> pct= docs= sweeps= busy= bytes= ms= max_ms=` (notify: `runs= hour=`) |
| Rate-limited, idle server quiet | discharged: start-up line, then <=1/10 min while working or progressing, >=60 s between lines on class change, silent when idle; suppressed sweeps aggregated into the next line |
| Test the format and the rate limit | discharged: `tests/test_sweep_log.py` (21 tests) |

## Files changed

- `aitracker/util.py`: `import time`; `log_stamp`, `_Stamped`, `stamp_streams`, `SWEEP_LOG_EVERY`,
  `SWEEP_LOG_GAP`, `_SWEEP_STOP`, `sweep_stop`, `SweepLog` (`note`, `after`).
- `aitracker/cli.py`: `from .util import stamp_streams`; `stamp_streams()` on the line before `run(...)`.
- `aitracker/tindex.py`: import `util`, module global `_SWEEP_LOG`, two lines in `start()`'s `run()` loop
  (guarded by try/except). `sweep()` and the search/query path untouched.
- `aitracker/usage_acc.py`: `_LAST_BYTES` (bytes the last sweep consumed), `_SWEEP_LOG`, run-loop log call.
- `aitracker/notify.py`: import `util`, `_SWEEP_LOG`, `_loop()` logs each tick through the policy
  (`force` when a command ran).
- `tests/__init__.py`: `TRACKER_LOG_STAMP=0` default for the suite.
- `tests/test_sweep_log.py`: new.
- `README.md`: one line under the service log bullet.

## Tests, with red/green proof

Green: `unset TRACKER_AUTH OR_KEY_CMD; python3 -m unittest tests.test_sweep_log` -> `Ran 21 tests ... OK`.
Before util landed: same command -> `FAILED (errors=21)`.

Each mutation applied as a scoped text replacement, the module run, the original file written back
(script: scratchpad `redproof.py`; no `git stash`). After every restore: `OK`.

| Mutation (fix reverted) | Result | Tests that went red |
|---|---|---|
| `_Stamped.write` adds no stamp | FAILED (failures=3) | stamped_prefixes_each_line_once, stamped_print_gives_one_stamp_per_line, stamped_does_not_split_on_carriage_return |
| `stamp_streams` ignores `TRACKER_LOG_STAMP=0` | FAILED (failures=1) | stamp_streams_idempotent_and_off_switch |
| `SweepLog.note` always emits | FAILED (failures=6) | idle_worker_is_quiet, building_emits_every_ten_minutes_with_aggregates, class_change_emits_after_gap, busy_counted_not_flapping, idle_with_progress_still_reports, error_class_and_reason_sanitised |
| no aggregate reset after a line | FAILED (failures=4) | building_emits..., busy_counted..., class_change..., idle_with_progress... |
| `force` ignored | FAILED (failures=1) | force_bypasses_window |
| `after` without the >=0 clamp | FAILED (failures=1) | after_uses_bytes_indexed_delta |
| `stamp_streams()` call removed from `cli.main` | FAILED (failures=1) | cli_main_stamps_before_run |
| tindex loop log call removed | FAILED (failures=1) | index_loop_logs |
| usage_acc loop log call removed | FAILED (failures=1) | usage_loop_logs |
| `_LAST_BYTES = budget - max(0, remaining)` removed | FAILED (failures=1) | usage_sweep_records_bytes_consumed |
| notify loop log call removed | FAILED (failures=1) | notify_loop_logs_off_and_errors |

Neighbour modules, each in its own process, all `OK`: test_service, test_usage_acc, test_tindex, test_notify,
test_index_search, test_usage_routes, test_pending_tick, test_save_json_mode.

Full gate (commit hook, `git commit`): passed, `selfcheck ok`, 0 FAIL/ERROR lines, commit `1ae7850` created (run took ~20 min under load average ~30-40).

## Smoke (isolated server)

Scratch rsync copy of `aitracker/` (no index.db, no app json) under the session scratchpad, port 8805
(8800 was already held by another process, not ours), `TRACKER_NO_BROWSER=1 TRACKER_PENDING_CLEAN=off
TRACKER_PENDING_INTERVAL=off`, waited ~77 s, stopped by its own PID. Every line stamped; exactly one line
per worker; nothing after start-up:

```
2026-12-20T00:38:58 ai-tracker: sweep worker=notify stop=off runs=0 hour=0 sweeps=1 busy=0 bytes=0 ms=0 max_ms=0
2026-12-20T00:38:58 Starting AI session tracker on http://localhost:8805
2026-12-20T00:39:00 ai-tracker: sweep worker=index stop=budget pct=2 docs=20 sweeps=1 busy=0 bytes=0 ms=1626 max_ms=1626
2026-12-20T00:39:01 ai-tracker: sweep worker=usage stop=budget pct=0 docs=4 sweeps=1 busy=0 bytes=14077526 ms=2183 max_ms=2183
```

`make bundle` equivalent (`python3 scripts/bundle.py`) then `python3 dist/tracker.py --version` -> `ai-tracker 1.1.0`.

## Deviations from the plan

1. Plan test 10 says "lock-busy@90 + budget@120 (same class work, no immediate line)". Under the plan's own
   policy the class change done->work is reported once the 60 s gap has passed, so budget@120 emits one line
   aggregating both sweeps (`sweeps=2 busy=1`), and budget@150 then stays quiet. The test asserts that.
2. Wiring tests call `tindex._real_start` / `usage_acc._real_start` (tests/__init__.py stubs `start`), and
   patch `tindex.status` rather than `_STATE`, because the loop logs `status()`.
3. `_LAST_BYTES = budget - max(0, remaining)` (clamped) instead of `budget - remaining`, so a sweep whose
   CRC reads drove `remaining` below 0 never reports more than its budget.
4. Extra tests beyond the plan's 19: `test_stamped_print_gives_one_stamp_per_line` and
   `test_idle_with_progress_still_reports` (the "progress while done" branch of the policy).
5. README line added (plan step 6) under the service log bullet.

## Follow-ups

- The index line's first `bytes=` is 0 by design (the cumulative `bytes_indexed` counter has no baseline
  before the first sweep). Step 2 (profiling) may want `sweep()` to expose its own consumed bytes, as
  usage_acc now does; that is in tindex's sweep body, which this change left alone.
- Interleaving of two threads printing at once WAS a regression (review H1); fixed in the review-fix commit, see "Applied review fixes" below.
- Not pushed; the branch needs `/branch-sync` + push to `personal` when the caller ships it.

## Applied review fixes

Source: reports/live-fix-observe-reconcile.md (APPLY rows + the "missed by both" check). Every test was
written first and run red before the fix (or red by a scoped edit revert, restored with a file copy; no
git stash).

| Item | Change | Red | Green |
|---|---|---|---|
| H1 merged lines | `util._Stamped`: per-thread `threading.local` pend/cont, whole stamped lines written in one inner `write` + flush under an `RLock`; explicit `flush()` emits this thread's partial line (stamped unless it continues one); `SweepLog.note` writes `line + "\n"` once. No queue, no writer thread. | `test_stamped_threads_never_merge_lines`: `['T t0 l0t1 l0', 'T t2 l7t5 l0', '', '', ...]`; `test_stamped_flush_emits_partial_then_continues`: `'' != 'T prompt> '` (old code wrote the partial at once) | both OK |
| H1 expected change | `test_stamped_prefixes_each_line_once` now flushes before asserting the trailing `T d`: a partial line waits for its newline or a flush. | n/a (behaviour change) | OK |
| Missed by both: passthrough | `test_stamped_stream_still_handed_to_subprocess`: fileno/isatty/encoding equal the inner file's, and `subprocess.run(..., stdout=wrapped)` writes the child's output to it. | scoped removal of `_Stamped.__getattr__`: `AttributeError: '_Stamped' object has no attribute 'fileno'` | OK after restore |
| L2 hermetic suite | `tests/__init__.py`: `_os.environ["TRACKER_LOG_STAMP"] = "0"` (was `setdefault`). New `test_test_suite_forces_stamps_off` (subprocess with `TRACKER_LOG_STAMP=1`, `import tests`). | test: `'0' != '1'`; `TRACKER_LOG_STAMP=1 python3 -m unittest tests.test_service` stamped lines: 9 | test OK; same command: 0 |
| L4 + L1 README | Workers log about once per 10 minutes while a session is writing, nothing when there is no new data; the index worker's first line shows `bytes=0`. | docs | docs |
| L3 usage stale bytes | Not deleted: the lock-busy early return guards concurrent `sweep()` calls (tests call it directly), so removing it is not provably safe. One-line `ponytail:` comment on that return. | n/a | n/a |
| L1 tindex `bytes=0` | LEAVE (tindex `sweep()` is owned by the search-performance session). Known gap: the first index line's bytes is not known. | n/a | n/a |

Focused modules, one per process: test_sweep_log, test_service, test_notify, test_tindex, test_usage_acc: all OK.

Gate: `make check` rc=0, selfcheck ok, 0 FAILED, on head 1d93139 vs personal/main c13adbc (branch-sync: 0 behind, no rebase needed).
