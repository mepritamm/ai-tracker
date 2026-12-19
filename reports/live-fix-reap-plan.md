# Plan: reap finished terminal children (live-check F1 + W2)

Worktree: `.claude/worktrees/live-fix-reap`, branch `live-fix-reap`, cut from `personal/main` @ c13adbc.
Source brief: `HANDOVER-live-check-fixes.md` section 1. Evidence: `reports/live-check-logs.md` F1, W1, W2.

## 1. Confirmed mechanism

**The zombies are made by the in-app Update's in-place restart, not by a pane whose finish path never runs.**

- `aitracker/update.py:347-372` `restart_in_place()` ends in `os.execv(sys.executable, argv)`. The PID is kept,
  so every child of the old image stays a child of the new one. The exec wipes every thread and every `Pty`
  record, and `_cloexec_all()` (`update.py:329`) closes every pty master, so open panes' shells get SIGHUP and
  exit. The new image has no `Pty` for them and never calls `waitpid` on them: each becomes a permanent zombie.
- `aitracker/term_vt.py:1686-1698` `Pty.finish()`: when a child has not exited `FINISH_REAP_WAIT` (5 s,
  `term_vt.py:1264`) after its pty closed, it logs "still not reaped" and starts a daemon thread
  `_late_reap(pid)` (`term_vt.py:1714-1719`, a blocking `os.waitpid(pid, 0)`). That thread also dies at the
  exec, so a slow-exiting child handed to it before an Update is never reaped.
- Live proof (read-only `ps`, 2026-12-20): server PID 37482, `lstart` Dec 12 13:16 although `/api/service`
  reports a start of Dec 19 21:38 (W1: every restart was an exec). It has 58 `Z` children. Of the pids the log
  marks "still not reaped" **before** a `Starting AI session tracker` line, 71669, 23269, 82004 and 77505 are
  zombies of 37482 now; none created in the current incarnation is (the youngest zombie predates the last exec).
  `term_run.Job.finish()` (`term_run.py:331-347`) waits in its reader thread the same way, so a running
  `/api/term/run` job at exec time leaks the same way.
- Within one incarnation the existing design holds: `_reader` (`term_vt.py:1916`) always ends in
  `finally: pt.finish()` (`term_vt.py:1990-1991`), and the two swap paths waitpid their own abandoned child
  (`term_vt.py:2917-2921`, `3029-3033`). "Make pane retirement always reap" is already true per incarnation;
  the missing piece is a waiter that survives the exec.

**W2, the "leaked" shell, is not a signalling gap.** PID 57743 (and now 30082, `?Es`, 2 h 46 m) are the
shells of idle-reaped panes: the log line `idle-reaped` precedes each, and `_reader` calls `pt.kill()`
(`term_vt.py:1950`), which SIGKILLs the shell on every branch (`term_vt.py:1640-1650`). `E` means the process
is already in the kernel's exit; another signal does nothing. 57743 was later reaped by its `_late_reap`
thread (it is gone now). The only defect is that this waiter dies on an exec. **No new signal is added.**

## 2. The fix — one seam: `term_vt` owns every reap of the server's own children

### 2a. `aitracker/term_vt.py` — one orphan reaper instead of a thread per pid

Replace `_late_reap` with a registry and one polling thread:

```python
ORPHAN_POLL = 1.0          # s between WNOHANG passes over adopted pids
ORPHAN_MAX = 4096          # cap on the adopted set; past it new pids are dropped with one log line
_ORPHANS = set()           # pids this image waits on that no Pty/Job owns
_ORPHAN_LOCK = threading.Lock()
_ORPHAN_THREAD = None

def adopt_orphans(pids) -> int:
    """Wait on these pids -- our own children nobody else waits on -- from one daemon thread, WNOHANG,
    every ORPHAN_POLL. Only ever waitpid(pid, WNOHANG) on a named pid: never waitpid(-1), which would steal
    a subprocess.Popen's status (Popen then reports returncode 0 for a failed git/gh/lsof). Signals nothing.
    Returns how many were added. Starts the thread if it is not running."""

def _orphan_pass() -> None:
    """One WNOHANG pass: drop each pid that returns non-zero or raises ChildProcessError/OSError."""

def _orphan_loop() -> None:
    """Thread body (name 'term-orphan-reaper', daemon): _orphan_pass(); exit and clear _ORPHAN_THREAD when
    the set is empty (under _ORPHAN_LOCK, so adopt_orphans restarts it race-free); else sleep ORPHAN_POLL."""

def adopt_inherited(t0: float) -> int:
    """At startup: adopt every child of this process that started before this image (`t0`), i.e. one a
    previous image of the same PID left behind across an in-place exec, zombie or still exiting.
    Lists them with `ps -A -o pid=,ppid=,lstart=` (LC_ALL=C TZ=UTC, timeout 3 s, no shell); keeps rows
    with ppid == os.getpid() and lstart < floor(t0); runs _orphan_pass() once synchronously, then
    adopt_orphans() the rest. Prints one line when it adopted any:
    '[ai-tracker] adopted N children left by a previous image'. ps missing/timeout/unparseable -> adopts
    nothing and prints one line; never falls back to waitpid(-1)."""
```

`lstart` parse: `calendar.timegm(time.strptime(" ".join(s.split()), "%a %b %d %H:%M:%S %Y"))`, the same
`LC_ALL=C TZ=UTC` convention `providers/claude.py:_ps_lstart` (`claude.py:1082`) already uses. A row that
does not parse is skipped (not adopted).

`Pty.finish()` change (`term_vt.py:1695-1698`): keep the bounded WNOHANG loop and the log line, but replace
`threading.Thread(target=_late_reap, args=(pid,), daemon=True).start()` with `adopt_orphans([pid])`. Delete
`_late_reap` (its one caller is gone; grep tests for it first — none today).

`term_run.Job.finish()` is left as is: its blocking wait lives in its own reader thread within an
incarnation, and anything it leaves across an exec is caught by `adopt_inherited` in the next image.

### 2b. `aitracker/server.py` `run()` (`server.py:1500`) — call it first

First statements of `run()`, before `secure_config_file()` and before any thread or subprocess starts:

```python
tv = sys.modules.get("aitracker.term_vt")
if tv is not None:
    tv.adopt_inherited(float(_STARTED))      # _STARTED: server.py:273, set at this image's import
```

The `lstart < floor(_STARTED)` filter means even a child some import-time code spawned in this image is never
adopted, so ordering is belt and braces, not the guarantee. (The later `tv = ...` lookup at
`server.py:1534` stays as is.)

### 2c. `tests/__init__.py` — stub it like `start_remember`

Several tests call `server.run()` inside the test runner (`test_index_search.py:207`, `test_service.py:343`,
`test_term_notes.py:1074`, …). Without a stub, `adopt_inherited` would adopt the runner's own pre-import
children and could steal a test's Popen/pty status. Add, mirroring lines 45-46:
`_term_vt._real_adopt_inherited = _term_vt.adopt_inherited; _term_vt.adopt_inherited = lambda t0: 0`.

### 2d. No change to `update.py`

No pid hand-off through the environment is needed: after the exec the children are still ours, and
`adopt_inherited` finds them. This also clears the 58 existing zombies on the very Update that deploys the fix
(old code execs into new code, whose `run()` adopts them), with no manual process restart.

## 3. Failing tests first (new file `tests/test_term_reap_exec.py`, plus one case in an existing file)

1. **`test_children_survive_an_in_place_exec_are_reaped`** (the production path, behavioural). The test
   runs a harness script with `subprocess.run([sys.executable, harness], timeout=30)`:
   - Phase A (env `REAP_PHASE` unset): `term_vt.spawn(cwd, ["sh", "-c", "sleep 0.5"], 80, 24)` (a pane whose
     reader is mid-wait at exec) and `os.posix_spawn("/bin/sleep", ["sleep", "1"], os.environ)` (a child
     still running at exec, standing in for the slow-exiting `?Es` shell); `time.sleep(1.2)` so both start
     at least one second before phase B; set `REAP_PHASE=B`; `update._cloexec_all()`;
     `os.execv(sys.executable, [sys.executable, harness])`.
   - Phase B: `t0 = time.time()`; `term_vt.adopt_inherited(t0)` (the real one: the harness imports
     `aitracker.term_vt` without `tests/__init__`); sleep 3 s; print the count of `ps -A -o ppid=,stat=` rows
     with `ppid == os.getpid()` and stat starting `Z`.
   - Assert the printed count is `0`. RED today (count 2), because nothing in phase B waits on either pid.
2. **`test_adopt_inherited_skips_children_born_after_t0`** (the anti-steal guard): posix_spawn
   `sleep 0.2`; call `term_vt._real_adopt_inherited(time.time() - 5)`; assert it returns 0 and that the test's
   own `os.waitpid(pid, 0)` still returns that pid with exit status 0 (nobody stole it).
3. **`test_adopt_inherited_reaps_a_pre_existing_child`**: posix_spawn `sleep 0.2`; call
   `term_vt._real_adopt_inherited(time.time() + 2)` (so the child counts as pre-existing); assert within 3 s
   that `os.waitpid(pid, os.WNOHANG)` raises `ChildProcessError` and the pid has no `Z` row.
4. **`test_adopt_orphans_reaps_an_exited_child_without_finish`** (the brief's "exit without the finish path"):
   posix_spawn `sh -c 'exit 0'`, no Pty, no Popen; `term_vt.adopt_orphans([pid])`; assert reaped within
   `3 * ORPHAN_POLL` and that `term_vt._ORPHAN_THREAD` is `None` again once the set is empty.
5. **`test_reaper_never_signals`**: in tests 3 and 4, patch `term_vt.os.kill` and `term_vt.os.killpg` with
   `side_effect=AssertionError` for the duration of the adopt call and the wait.
6. **Ordering**, in `tests/test_update_restart.py` or next to `test_service.py:343`:
   `test_run_adopts_inherited_children_before_anything_starts` — patch `term_vt.adopt_inherited` to record
   `("adopt", t0)` and `server.secure_config_file` to record and raise `SystemExit`; call
   `server.run(open_browser=False)`; assert the order is `adopt` then `secure`, and `t0 == float(server._STARTED)`.
7. Existing U9/U10 (`tests/test_term_vt.py:2729-2750`) stay green: `finish()` still never pins the row and
   still records `rc`. Extend U9 by one assertion: after `term_vt._kill_group(pt.pid)`, the pid leaves
   `term_vt._ORPHANS` within 3 s (proves `finish()` hands off to the reaper, not a lost thread).

**Prove red:** with the tests in place and the fix reverted (`finish()` back to `_late_reap`, the
`adopt_inherited` call removed from `run()`, and `adopt_inherited`/`adopt_orphans` left as stubs returning 0
so the suite imports), tests 1, 3, 4, 6 and the U9 extension fail. Revert with a scoped Edit, never
`git stash`. Test 2 is green both ways by design (it guards the fix, it does not detect the bug).

## 4. Sequencing

1. Add the tests (section 3) with `adopt_orphans`/`adopt_inherited` as stubs returning 0; run them; record red.
2. Implement 2a (registry, thread, `adopt_inherited`, `finish()` hand-off, delete `_late_reap`).
3. Implement 2b and 2c together (the stub must land with the call, or `server.run()` tests touch the runner).
4. Run the new file and `tests/test_term_vt.py`, `tests/test_term_reap_parity.py`, `tests/test_update_restart.py`,
   `tests/test_service.py` one module per process (`unset TRACKER_AUTH OR_KEY_CMD;` first).
5. Revert the fix once to confirm red, restore, green.
6. `/branch-sync`, then one full `make check` (commit with a Bash timeout above 6 min: the hook runs the gate),
   push `live-fix-reap` to `personal`, land with `/tracker-push`.
7. Live confirmation is the user's step after landing: press Update in the app (an in-place exec), then
   `ps -eo ppid=,stat= | awk -v s=<pid> '$1==s && $2 ~ /^Z/' | wc -l` should drop to 0 within a few seconds.
   This server change needs a restart to take effect (it is the restart).

## 5. Risky spots and fallbacks

- **Stealing a status from a live waiter.** Only named pids are ever waited on, never `-1`. A pid is adopted
  only when (a) `finish()` has given up on it, or (b) it predates this image. No Popen or Pty in this image
  can own a pid from (b), and nothing else waits on a pid from (a). Test 2 pins (b). Fallback if it misbehaves
  in practice: drop the `adopt_inherited` call from `run()` (one line); `finish()`'s hand-off still works, and
  existing zombies clear on the next real process restart (launchd reaps the zombies of an exiting parent).
- **PID reuse.** An adopted pid stays our unreaped child until we reap it, so the kernel cannot hand that number
  to anyone else meanwhile; once reaped it leaves the set in the same pass.
- **`ps` unavailable or slow** at startup: adopts nothing, one log line, startup continues (3 s timeout).
- **A child that never exits** (long-lived inherited process): it is polled every second forever, one cheap
  syscall; the set is capped at `ORPHAN_MAX`.
- **Signalling.** The new code sends no signal at all. W2 needs none: the shell was already SIGKILLed by
  `Pty.kill()` and is in the kernel's exit.

## 6. Conventions

Stays inside existing rules; no new exception is needed. Rule 6 governs outbound network, writes and the
listed signalling exceptions: this change opens no socket, writes no file, and signals nothing. `waitpid`
on our own children is not a signal. The one new subprocess is a local read-only `ps` listing (pid, ppid,
start time) of the server's own children, like the `ps` runs `term_vt` and `providers/claude.py` already make;
no output beyond a count is logged or returned. Rule 8 guards are untouched (no request-path change).
Stdlib only (`calendar`, `time`, `os`, `subprocess`, `threading`).

## 7. Decisions the user may want to overrule

1. **Startup adoption by `ps` + start-time filter, not a pid hand-off through the environment at exec.**
   The hand-off would not clear the 58 zombies that exist today (the old code that execs would not write it)
   and misses children nobody tracked. Cost: one `ps` run at startup.
2. **No new signal for the `?Es` shell (W2).** The handover suggested SIGKILLing the leaked pid; it was
   already SIGKILLed and is in kernel exit, so the fix is only that its waiter survives an Update.
