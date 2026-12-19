# Adversarial review: live-fix-reap (commit 2a86620 on personal/main c13adbc)

Reviewer brief: assume the implementer's report is false. Review only; no source edits, no commits.
Head 2a86620, base c13adbc.

## Verdict

**PASS. No blocker, no high.** 1 medium (a test gap on the core safety property), 4 low, 3 informational.

The mechanism holds up. After an in-place `os.execv` the PID is the same, so the new image's `run()` lists
its own children with `ps` and waits on each pid by name, `WNOHANG`, and signals nothing.

## What was checked, and how

- **Red proofs, re-run by scoped revert and restore.** The file was copied out, patched, run, and the copy
  put back. No `git stash`. `git status` was clean afterwards and `grep REVERTED` found 0.
  - `adopt_inherited` short-circuited to `return 0`. Two tests went RED:
    `test_children_survive_an_in_place_exec_are_reaped` (`'2' != '0'`) and
    `test_adopt_inherited_reaps_a_pre_existing_child` (`0 != 1`).
  - `finish()` handing off to a bare `waitpid` thread again. The U9 extension went RED
    (`pid not found in set()`).
  - `_reap_now` changed to `os.waitpid(-1, WNOHANG)`. **All 5 tests stayed GREEN** (finding M1).
- **Module runs.** Each ran alone, with `unset TRACKER_AUTH OR_KEY_CMD;`. All OK:
  - `test_term_reap_exec`: 5 tests.
  - `test_term_vt.TestIdleTimeout`: 27 tests.
  - `test_update_routes`, `test_update_restart` and `test_save_json_mode`. These call `server.run()` through
    the stub.
- **A real macOS zombie.** It was made in a throwaway interpreter: fork, `_exit(3)`, no wait.
  - `ps -A -o pid=,ppid=,lstart=` under `LC_ALL=C TZ=UTC` lists it with its ppid and a full lstart.
  - `_parse_lstart` parses that lstart into the right epoch. Zombies are therefore found, which is the target
    case.
- **Locale.** Nothing in `aitracker/` calls `setlocale`, so Python's `strptime` stays in the C `LC_TIME`. The
  `%a %b` names match `ps`'s C-locale output, and `" ".join(s.split())` absorbs the space padding of `%e`.
- **Taking a child from its owner.** Every waiter in `aitracker/` was grepped: `term_run.Job.finish`,
  `update._run` (Popen), the swap paths at `term_vt.py:3014` and `3126`, and subprocess users in pending,
  agent_cli and term_notes.
  - Each one waits on its own named pid.
  - None of them waits on a pid `finish()` has given up on.
  - Nothing calls `os.wait`, `wait3`, `wait4` or `waitid`, and nothing installs a SIGCHLD handler.
  - Across an exec no thread survives, so every child of the old image has no owner, and adopting it takes
    nothing from anyone.
- **Children made before `run()`.**
  - No module in `aitracker/` or `aitracker/providers/` starts a thread or a subprocess at import time.
  - `cli.main`'s `--serve` and `--install-service` paths use `subprocess.run`, which waits, or exit before
    `run()`.
  - So at the first line of `run()` the new image has no unwaited child of its own.
- **Production wiring.**
  - `server.py` imports `term_vt` at module import, in the `_term_modules()` loop at the bottom, so
    `sys.modules.get("aitracker.term_vt")` is not None when `run()` starts.
  - The bundle has no `term_*` modules and `update_kind()` refuses the Update for a bundle, so the `None`
    branch there is correct.
  - `make check` runs each module as `tests.<mod>`, so the stub in `tests/__init__.py` is applied.
- **Races in the reaper.**
  - `_orphan_loop` clears `_ORPHAN_THREAD` under `_ORPHAN_LOCK`. `adopt_orphans` adds pids and checks
    `_ORPHAN_THREAD` under the same lock, so there is no lost wakeup.
  - `finish()` calls `adopt_orphans` holding neither `_LOCK` nor `input_lock`.
  - Idle cost: the thread exits once the set is empty. A long-lived adopted child costs one `waitpid` a second.
- **`_late_reap`.** No code or test references it any more.

## Findings

### M1 (medium): no test pins "waitpid on named pids only, never -1"

**Defect.** The module's central safety claim is never tested: "only ever `waitpid(pid, WNOHANG)` on a
named pid, never `waitpid(-1)`" (`aitracker/term_vt.py:1724`, and `_reap_now` at `1750`).

Repro: change `term_vt.py:1750` to `os.waitpid(-1, os.WNOHANG)`, then run
`python3 -m unittest tests.test_term_reap_exec`.

- Actual: 5/5 OK.
- Expected: RED. The mutation lets the reaper take any child of the process, including a Popen's exit status
  (Popen then reports returncode 0 for a failed git, gh or lsof run). That is the failure the plan names as
  its main risk.

Test 2 (`test_adopt_inherited_skips_children_born_after_t0`) never starts the reaper, so it cannot see this.

**Fix direction.** Tests only; do not change `_reap_now`. The mutation must turn the suite red.

**The way.** In `tests/test_term_reap_exec.py`, add `test_reaper_waits_only_on_named_pids`:

1. Start two children: A = `sh -c 'sleep 0.3'` and B = `sh -c 'exit 7'`.
2. Call `term_vt.adopt_orphans([A])`.
3. Wait until A is gone (`_reaped(A)`, 3 s), so the reaper has made at least one pass after B exited.
4. Assert `os.waitpid(B, 0)` returns B with `WEXITSTATUS == 7`.

With the `-1` mutation the reaper reaps B first, the final `waitpid` raises `ChildProcessError`, and the
test goes RED. In `finally`, clean up with `_cleanup(A)` and `_cleanup(B)`.

**Test.** The test itself; prove it red with the mutation above.

### L1 (low): old-image children born in the same wall-clock second as `t0` are never adopted

**Defect.** `adopt_inherited` (`term_vt.py:1785-1814`) keeps a child only if `born < int(t0)`, and `ps lstart`
has whole-second resolution. A child the old image started in `[floor(t0), exec)` has `born == cutoff`, so it
is skipped. If it then exits, it stays a zombie until the next exec, which does adopt it.

- How it happens: the exec and this image's `_STARTED` fall in the same second, which needs an import faster
  than the fraction of a second left, and a child was started in that sliver. A pane opened in the last second
  before Update is one example.
- A backward clock step between a child's birth and `t0` widens the window the same way.
- Actual: one residual zombie that lasts until the next Update.
- Expected (ideal): none.

**Fix direction.** Leave the code as it is. The strict `<` on a floored `t0` is exactly what guarantees a child
of this image is never adopted, and the leak repairs itself on the next exec. Document the window in
`adopt_inherited`'s docstring.

- Do not loosen the comparison to `<=`. That would rely on "no import-time spawns" holding forever.
- Do not pass a pid list through the environment. The old code that execs cannot write it (plan §7.1).

**The way.** Add one sentence to the docstring: "a child the previous image started in the same wall-clock
second as t0 is not adopted (it is adopted on the next exec)".

**Test.** No behaviour change. L2's boundary test pins the documented behaviour.

### L2 (low): the anti-steal test only pins the comparator's direction, not the boundary

**Defect.** `test_adopt_inherited_skips_children_born_after_t0` uses `t0 = 1.0`. It fails only if the
comparison is inverted or the filter is removed. Each of these mutations passes it:

- `born <= cutoff`
- using `t0` without flooring it
- a generous cutoff such as `int(t0) + 60`

The first and third would adopt children this image started, which is a real steal. The `t0 = 1.0` choice was
made for hermeticity (implementation report, "Deviations"), which is right for the real listing.

**Fix direction.** Add a canned-listing boundary test next to test 3. Keep test 2 as it is.

**The way.**

1. Patch `term_vt.subprocess.run` to return a listing with three rows whose ppid is `os.getpid()`:
   - pid A born at `floor(t0) - 1`
   - pid B born at `floor(t0)`
   - pid C born at `floor(t0) + 1`
2. Use `t0 = floor(now) + 0.5`, and format each lstart as `time.strftime("%a %b %e %H:%M:%S %Y", time.gmtime(x))`.
3. Patch `term_vt.adopt_orphans` and `term_vt._reap_now`, so that no real pid is waited on.
4. Assert that the return value is 1, and that `_reap_now` and `adopt_orphans` saw only A.

**Test.** That test. It is RED under `born <= cutoff` and under `int(t0) + 60`.

### L3 (low): a reaper thread that fails to start, or dies, disables reaping for the rest of the process

**Defect.** In `adopt_orphans` (`term_vt.py:1720-1744`), `_ORPHAN_THREAD` is assigned before `.start()`.

- If `start()` raises (`RuntimeError: can't start new thread` under thread exhaustion), `_ORPHAN_THREAD` stays
  a thread that never ran. No later `adopt_orphans` ever starts one again, and every pid handed over from then
  on is never reaped.
- The exception also propagates out of `Pty.finish()` before `self.done = True` (`term_vt.py:1709`), which
  pins the row. That half is the same as base, where `Thread(...).start()` sat in the same spot.
- Likewise, an unexpected exception in `_orphan_loop` would leave `_ORPHAN_THREAD` set forever.
- Repro: patch `threading.Thread.start` to raise once, call `adopt_orphans([pid])`, remove the patch, call
  `adopt_orphans([pid2])`. Actual: neither pid is reaped. Expected: the second call starts the thread.

**Fix direction.**

- Never leave `_ORPHAN_THREAD` pointing at a thread that is not running.
- Never let `adopt_orphans` raise into `finish()`.
- Do not add a signal, and do not change the WNOHANG named-pid pass.

**The way.**

- In `adopt_orphans`, wrap `start()` in `try/except RuntimeError`. On failure, set `_ORPHAN_THREAD = None`
  (still under the lock) and print one log line. The pids stay in `_ORPHANS`, and the next `adopt_orphans`
  call retries the start.
- In `_orphan_loop`, wrap the body in `try/finally`. On an abnormal exit, clear `_ORPHAN_THREAD` under the lock.

**Test.** The repro above, as `test_adopt_orphans_recovers_from_a_failed_thread_start`. It is RED before the fix.

### L4 (low): test patches reach every thread in the shared runner, and the "never signals" check is indirect

**Defect.**

- `_no_signals()` (`tests/test_term_reap_exec.py`) patches `term_vt.os.kill` and `killpg`. That object is the
  global `os` module, so for up to 3 s any thread in the runner that signals gets an `AssertionError`. This
  includes another test's leftover `_reader` running `pt.kill()`.
- Test 3 patches `term_vt.subprocess.run`, which is the global `subprocess.run`, with a Mock.
- An `AssertionError` raised inside the daemon reaper thread is only printed. The test then fails, if at all,
  as "not reaped", never as "the reaper signalled".

**Fix direction.** Make the patches fire only for the reaper's own calls, and record them rather than raise.
Do not weaken what is asserted.

**The way.** Use `side_effect=rec`, where `rec` appends `(threading.current_thread().name, args)` and returns
`None`. Then assert that no recorded call came from `term-orphan-reaper` or from the test's own thread during
`adopt_*`. For the `ps` mock, `wraps=` the real `subprocess.run` and return the canned output only when `argv`
starts with `["ps", "-A"]`.

**Test.** Existing tests 3 and 4, made exact. Prove it by making `_orphan_pass` call `os.kill(pid, 0)`: it
should fail as "signalled".

### I1 (info): conventions need no new wording

- Rule 6 governs outbound network, writes and the listed signalling exceptions. This change opens no socket,
  writes no file and sends no signal. A `waitpid` on our own children is not a signal.
- The new `ps -A -o pid=,ppid=,lstart=` reads fewer fields than an existing, undocumented whole-system listing
  at `term_vt.py:5120` (`ps -A -ww -o pid=,ppid=,pgid=,args=`).

Direction: no change. If the user wants every `ps` run named in `conventions.md`, that is a data-note wording
decision for them, and it applies to `:5120` too.

### I2 (info): W2, the shell stuck in exit, is handled as far as any user-space fix can

A process in state `E` is reaped only once the kernel finishes its exit. The fix guarantees a waiter exists
across an exec, polling once a second, and adds no signal. That matches the plan's analysis that `pt.kill()`
already SIGKILLed it. Test 1 uses `sleep 2` as a stand-in, because a real kernel-stuck exit can't be staged.

Direction: no change. Confirm live after landing with the implementation report's `ps -eo ppid=,stat=` check.

### I3 (info): the exit status of a child the server gave up on is thrown away

This applies to `finish()` after `FINISH_REAP_WAIT`, and to inherited children. It is the same as base
(`_late_reap` discarded it too), and `pt.rc` stays None (U9).

Direction: no change.

## Consolidated clean fix list

1. **M1:** add `test_reaper_waits_only_on_named_pids` to `tests/test_term_reap_exec.py` (adopt A, let B exit
   with code 7, assert B's own `waitpid` still returns status 7). Prove it RED with the `waitpid(-1)` mutation.
2. **L2:** add a canned-listing boundary test (rows at `floor(t0)-1`, `floor(t0)` and `floor(t0)+1`, with
   `adopt_orphans` and `_reap_now` stubbed) asserting that only the first is adopted.
3. **L3:** in `term_vt.adopt_orphans`, handle a failed `start()` by resetting `_ORPHAN_THREAD = None` under the
   lock and logging one line. Wrap `_orphan_loop` in `try/finally` so an abnormal exit clears
   `_ORPHAN_THREAD`. Add the failed-start recovery test.
4. **L4:** make `_no_signals` and the `ps` mock record or filter per thread instead of patching the global
   `os.kill`, `os.killpg` and `subprocess.run` for the whole runner. Assert that the reaper made no signalling
   calls.
5. **L1:** add one docstring sentence on the same-second window. No code change.
6. **I1, I2, I3:** no change.
