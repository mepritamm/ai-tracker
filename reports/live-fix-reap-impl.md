# Implementation report: reap finished terminal children (live-check F1 + W2)

Plan: `reports/live-fix-reap-plan.md`. Branch `live-fix-reap`, base `personal/main` @ c13adbc (unchanged at commit
time). The commit is the one that adds this file; its SHA is in the hand-back message and `git log -1`.

## Files changed

- `aitracker/term_vt.py` — `_late_reap` deleted. New orphan reaper: `ORPHAN_POLL`, `ORPHAN_MAX`, `_ORPHANS`,
  `_ORPHAN_LOCK`, `_ORPHAN_THREAD`, `adopt_orphans(pids)`, `_reap_now(pid)`, `_orphan_pass()`, `_orphan_loop()`,
  `_parse_lstart(s)`, `adopt_inherited(t0)`. `Pty.finish()` hands a child it gave up on to `adopt_orphans([pid])`
  instead of a thread of its own. `import calendar` added (stdlib).
- `aitracker/server.py` — `run()` calls `term_vt.adopt_inherited(float(_STARTED))` as its first statement, via
  `sys.modules` (same bundler-safe lookup `start_remember` uses).
- `tests/__init__.py` — stubs `adopt_inherited` to `lambda t0: 0` (original kept as `_real_adopt_inherited`), so a
  `server.run()` inside the runner never waits on the runner's own children.
- `tests/test_term_reap_exec.py` — new (5 tests).
- `tests/test_term_vt.py` — U9 (`test_finish_does_not_pin_on_child_that_outlives_pty`) extended by the hand-off
  assertion.

Never signals anything; only `waitpid(pid, WNOHANG)` on named pids (never `waitpid(-1)`).

## Tests and red/green proof

| Test | RED (fix reverted) | GREEN |
|---|---|---|
| `test_children_survive_an_in_place_exec_are_reaped` (real `execv` in a throw-away interpreter) | `'2' != '0'` | ok |
| `test_adopt_inherited_skips_children_born_after_t0` (anti-steal guard) | green by design | ok |
| `test_adopt_inherited_reaps_a_pre_existing_child` (signals patched to raise) | `0 != 1` | ok |
| `test_adopt_orphans_reaps_an_exited_child_without_finish` (signals patched to raise; thread stops when idle) | not reaped | ok |
| `test_run_adopts_inherited_children_before_anything_starts` | `['secure'] != ['adopt', 'secure']` | ok |
| U9 extension (`finish()` hands the pid to `_ORPHANS`, reaped after the kill) | `pid not found in set()` | ok |

Red was recorded twice: once against stubs before the implementation, once against the finished implementation by a
scoped revert (finish hand-off back to a waitpid thread, `adopt_orphans`/`adopt_inherited` short-circuited to 0, the
`run()` call disabled), then restored (no `git stash`; `grep REVERTED` = 0 after restore).

Module runs (one per process, `unset TRACKER_AUTH OR_KEY_CMD;`): `test_term_reap_exec` 5 ok, `test_term_vt` 414 ok,
`test_term_reap_parity` 20 ok, `test_update_restart` 10 ok, `test_service` 33 ok. Full gate: the commit hook.

## Deviations from the plan

- **Reaped-check in tests uses `ps`, not `waitpid`.** The plan's `os.waitpid(pid, WNOHANG)` check reaps the child
  itself, so tests 3 and 4 passed against the stubs. The helper now checks the process table without reaping and
  cleans up with a blocking `waitpid` afterwards.
- **Test hermeticity.** Test 2 uses `t0 = 1.0` (no child of the shared runner can precede it) instead of
  `now - 5`, and test 3 feeds a canned `ps` listing (our child, a stranger's child, an unparseable row) instead of
  `t0 = now + 2`: with the real listing either could adopt another test's live child in the one-process gate and
  steal its exit status. The real `ps` parse is covered by test 1 (the exec harness) and test 2.
- `adopt_inherited` does its synchronous pass with a small `_reap_now(pid)` helper (shared with `_orphan_pass`)
  instead of round-tripping the pids through `_ORPHANS`.

## Conventions note

The new `ps -A -o pid=,ppid=,lstart=` (read-only, `LC_ALL=C TZ=UTC`, 3 s timeout, no shell, at server start only)
is a local process listing like the ones `term_vt` and `providers/claude.py` already run; it opens no socket, writes
nothing and signals nothing, so per the plan no rule-6 exception text was added. If the user wants every `ps` run
named in `.claude/rules/conventions.md`, that wording is theirs to add; none was invented here.

## Follow-ups

- Live confirmation after landing (user's step): press Update in the app, then
  `ps -eo ppid=,stat= | awk -v s=<server pid> '$1==s && $2 ~ /^Z/' | wc -l` should drop to 0 within seconds.
- Not pushed; `/branch-sync` + push + `/tracker-push` remain.
