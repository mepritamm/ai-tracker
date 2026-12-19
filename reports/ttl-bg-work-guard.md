# Idle-TTL reap vs live background work: technical plan

Branch `worktree-ttl-bg-work-guard` @ `0eb1aba` (= `personal/main`). Plan only; no code changed.
Shaped by `/tracker-gap`: one shared seam, both reap paths, a test that goes red for each.

## Contract (verbatim)

> "why this session was closed by the ttl when it was running 2 monitors for 2 different shell, please fix this issue"

Screenshot: `~/.claude/jobs/217d27f0/tmp/pasted-394a264c6983.png`, session "PROJ-4120 root cause investigation (3)", CC 2.1.329.

| Clause | Plan verdict |
|---|---|
| "why this session was closed by the ttl" | Answered below, from real data. The data does **not** support the premise. |
| "when it was running 2 monitors for 2 different shell" | Already handled: today's reaper holds a pane while its session has a live Monitor or background shell. I checked this live (see Evidence 4). |
| "please fix this issue" | The remaining real gap is a background **agent**, which leaves no child process, or any in-flight task while the files are quiet. This plan fixes that, and adds a reap log line so the next "why" can be answered. |

## Root cause

### 1. The reap predicate

`aitracker/term_vt.py`:

- `_idle_due` (term_vt.py:1870-1875) checks `not pt.login and now - pt.last_active > TTL*60 and now >= pt.live_hold`.
- `_reader` (term_vt.py:1894-1909) runs when the predicate is due:
  1. `_claude_busy(pt)` (term_vt.py:4782). True only if the pty's foreground Claude has setsid'd child processes (`_claude_work_children`, term_vt.py:4466). In that case it calls touch.
  2. Else `_session_live(pt, now)` (term_vt.py:4822). True if the session's transcript or agent files were written within `max(LIVE_WINDOW, TTL*60)`, **or** the daemon REPL (`providers/claude.daemon_repl_pid`, claude.py:695) has setsid'd child processes. In that case it sets a HOLD and re-probes every `SESSION_LIVE_RECHECK` (30 s).
  3. Else it writes "[ai-tracker] closed: no activity…" to the screen and calls `pt.kill()`. **Nothing is logged** to `~/Library/Logs/ai-tracker-server.log`.
- `_note_activity` (term_vt.py:1845) **never** touches a Claude *client* pane (`claude attach`, thin, parked). For those panes the only things that keep them open are the holds in steps 1 and 2.

### 2. What the real data shows for this incident

Facts, all read-only:

- **The session.** `820623c5-2616-4ee6-9998-e90ad4a66637` (`~/.claude/projects/-Users-…-workspace-repos-example-service/820623c5….jsonl`, customTitle "PROJ-4120 root cause investigation (3)").
  - It is a **Claude daemon background job**. `~/.claude/sessions/8967.json` has `kind:"bg"`, `jobId:"820623c5"`, REPL pid 8967, alive since Nov 20.
  - The tracker pane only *displays* it. Pane `ae33640752a1` has cmd `claude --resume 820623c5…`. Its foreground is actually `/Users/…/.local/bin/claude attach 820623c5` (pid 92623), which is the bg-refusal → attach swap.
  - **Closing the pane did not stop the session.** REPL 8967 kept running.
- **TTL.** `config.json` sets `TERM_IDLE_TTL_MIN: 10`, so the window is `max(300, 600)` = 600 s.
- **Timeline** (`~/.claude/jobs/820623c5/timeline.jsonl`, UTC; IST = UTC+5:30):
  - `13:49:19` → `state:"blocked"`, "recreate `~/.work-aio4120-session.env` … so the Platform API field inventory can run."
  - `13:51:22` → still `blocked` ("needs input"). The last transcript line is `13:51:23` (the task-notification for the agent "drop brain fallback", which had already finished at 13:51:16).
  - `14:39:43` → the user typed "continue please" in a **new** pane (`ae33640752a1`, started 14:39:24 UTC = 20:09 IST). The screenshot is this re-attached pane, taken at 20:11 IST.
- **Background work in the 13:51 → 14:39 UTC window: none.**
  - The main transcript has **zero** `"name":"Monitor"` tool_uses and **zero** `run_in_background:true`.
  - No file under `subagents/` was written between 13:51 and 14:40 UTC. The agent files that contain Monitor calls all ended by 07:54 UTC (`agent-a3be120953e218e54`), or started after the re-attach (`agent-a6085faf8fb265f11`, 14:40 UTC).
  - `/private/tmp/claude-501/…/820623c5…/tasks/` has no shell output created or written between 18:30 and 20:13 IST.
  - The "2 shells + Monitor" the user remembers line up with **07:40–07:54 UTC**: shells `b2c6avx01`, `b8b3m9orj`, `bvpg204rz`, `b7ylhhlo5`, `bvrxyev9a`, `bbm8la4vh`, `bhmy97xcu`, plus agent `a3be12` with Monitor. That pane was held throughout, because the agent file kept the session inside the window. Or they line up with the agent the user started *after* re-attaching (14:40 UTC: shells `bged6r23s` and `bxk00deg2`).
- **Inference.** The pane was reaped at about **14:01:30–14:02 UTC (19:31–19:32 IST)**. That is 600 s after the last write, plus up to one 30 s re-probe. The reaper was working as designed: a client pane on a job that had been **waiting on the user** (`blocked`) for 10 min. There is no server log line to confirm the exact second (see Fix 3).

**Root cause, in one sentence:** term_vt.py:1894-1909 closed a `claude attach` client pane (`_note_activity` never touches those) once `_session_live` (term_vt.py:4822) found no transcript or agent write in 600 s and no REPL child process. The job was `blocked` on user input with nothing in flight, so neither guard fired. No Monitor or background shell was live then. There is also no log, so the user could not see why.

### 3. The real gap the incident points at (verified)

The process-tree guard sees **processes**. Claude Code also runs **in-process** background work:

- background agents (`local_agent`)
- the CLI's own in-flight queue

None of this has a child process, and it writes nothing while an API call is streaming. A background agent in a long Opus turn (several minutes of thinking on a large context) is invisible to both guards. So is a main turn waiting on one ("Waiting for 1 background agent to finish", visible in the screenshot). With TTL at 1–5 min, the window falls to `LIVE_WINDOW` (300 s), and the pane is reaped while the agent is still working.

The CLI already publishes the authoritative answer in `~/.claude/jobs/<short>/state.json`:

```json
"inFlight": {"tasks": N, "queued": Q, "kinds": ["local_agent","monitor","local_bash", ...], "drainableMonitors": D}
```

### 4. Evidence the Monitor and shell case is already held (live probe, 2026-11-21 ~20:20 IST)

In this session's own daemon REPL (93383) I started one `Monitor` (`sleep 90`) and one `Bash run_in_background` (`sleep 90`):

- `ps`: both are direct children of 93383, each in its **own** pgid (1913 and 1932), so `_claude_work_children(93383)` returned `[1913, 1932, 2346]`.
- `daemon_repl_pid('217d27f0-…')` = 93383, and `daemon_repl_pid('820623c5-…')` = 8967. The roster resolves correctly.
- At the same time, `state.json.inFlight` = `{'tasks': 3, 'kinds': ['local_agent','monitor','local_bash'], 'drainableMonitors': 0}`. It dropped to `tasks: 1` (`local_agent`) as soon as both probes ended, so it is live and accurate.
- Existing test `TestIdleSessionLive.test_U5a_daemon_repl_tool_work_holds_off_reap` (tests/test_term_vt.py:6466) already pins the process-tree hold.

Stale-file trap, seen on disk: **dead** jobs keep stale `inFlight`. Examples are `9383c8c3` (`state:done`, `tasks:7`), `b26848e1` and `13ae03d9`. Idle jobs carry `artifact_watch` with `drainableMonitors:1` (`4405110a`, `7d44ec42`, `e7a94a24`). So the new signal must be read **only** for a job whose roster worker is alive, and must subtract `drainableMonitors`.

## Fix

The shared seam is the Claude provider beside `daemon_repl_pid`, consumed by `_session_live`. That is the single function every client pane (attach, thin, parked, daemon) already goes through.

### Fix 1: `aitracker/providers/claude.py` (new function after `daemon_repl_pid`, about line 702)

```python
def job_inflight(sid):
    """# of background tasks the LIVE Claude-daemon job running session `sid` still has in flight
    (state.json inFlight.tasks - drainableMonitors: agents, monitors, background shells; an
    artifact watch is drainable and never counts). Only a job whose roster worker is alive is read
    -- a dead job's state.json keeps a stale inFlight. 0 on any missing/odd shape. Never raises."""
    try:
        for short, w in _live_workers().items():
            if w.get("sessionId") != sid or not safe_path_component(short):
                continue
            with open(os.path.join(config.JOBS_DIR, short, "state.json")) as fh:
                st = json.load(fh)
            inf = st.get("inFlight") if isinstance(st, dict) else None
            if not isinstance(inf, dict):
                return 0
            n, d = inf.get("tasks"), inf.get("drainableMonitors") or 0
            if type(n) is not int or type(d) is not int:
                return 0
            return max(0, n - d)
        return 0
    except Exception:
        return 0
```

- Reads only `inFlight` from state.json. Nothing is logged, and it is the same file `_blocked_jobs` / `_job_fields` already read.
- Roster: only pid, sessionId and replPid are used, via `_live_workers()`, which is unchanged.

### Fix 2: `aitracker/term_vt.py` `_session_live` (term_vt.py:4840-4841, the daemon branch)

Before:

```python
hosts = [h for h in (_claude.daemon_repl_pid(s) for s in sids) if h > 0]
return bool(hosts) and _foreground_is_claude(pt.fd) and any(_claude_work_children(h) for h in hosts)
```

After. The in-flight read is a file read, so it goes **before** the `ps` fork:

```python
hosts = [h for h in (_claude.daemon_repl_pid(s) for s in sids) if h > 0]
if not hosts or not _foreground_is_claude(pt.fd):
    return False
return any(_claude.job_inflight(s) > 0 for s in sids) or any(_claude_work_children(h) for h in hosts)
```

Docstring updates:

- `_session_live`: add "or its live daemon job reports in-flight background tasks (agents/monitors/shells)".
- `_reader`: in the "deferred twice" paragraph, add the same phrase.

What must NOT change:

- `_idle_due`, including the `pt.login` exemption.
- `_claude_busy`.
- The ordering: transcript window first, then the daemon branch.
- `live_hold` is a HOLD and never touches, so a pane still closes once the job drains.
- `_foreground_is_claude` gating, so a bare shell with a live session id is still reaped (U4).

### Fix 3: reap diagnosability, `aitracker/term_vt.py` `_reader` else-branch (term_vt.py:1904)

Before `pt.kill()`, add one server-log line in the existing `[ai-tracker] terminal %s:` style:

```python
print("[ai-tracker] terminal %s: idle-reaped after %ds (session %s, last hold %r)"
      % (pt.id, int(now - pt.last_active), ",".join(_pty_session_ids(pt)) or "-", pt.last_hold), flush=True)
```

- With this line, the next "why was it closed" can be answered from `~/Library/Logs/ai-tracker-server.log`. Today no record exists, so this incident had to be reconstructed from the transcript and timeline.
- `_pty_session_ids` is an unlocked attribute read (F5), safe on the reader thread.

### Data and schema

None. No new config, route, JSON file or dependency. Read-only with respect to `~/.claude` (conventions rule 6). stdlib only.

### Server-side change, restart required

No `web/` change. This is a server change: after landing it, run `make serve` (or Update and restart).

## Sequencing

1. **Fix 1** (`job_inflight`) and its unit tests (T1–T4). It is pure, so land it first.
2. **Fix 2** (the `_session_live` branch) and the reap tests (T5–T9).
3. **Fix 3** (the reap log line) and T10.
4. `unset TRACKER_AUTH; make check`. Run it one module per process if OOM-killed (memory: full-gate OOM). The commit hook runs the full gate, so allow a Bash timeout over 6 min.
5. `/branch-sync`, re-run the gate, push the branch to `personal`.

## Tests

Each test must go RED with its fix reverted. Revert with a scoped Edit, never `git stash`.

### Unit tests for `job_inflight`

New class `TestJobInflight` in `tests/test_session_liveness.py`. It uses temp `config.JOBS_DIR` and `config.DAEMON_ROSTER`, with the worker and supervisor pid set to `os.getpid()`.

| # | Name | Setup → expected | Red when |
|---|---|---|---|
| T1 | `test_live_job_counts_inflight_minus_drainable` | `{"tasks":3,"drainableMonitors":1}` → 2 | function absent / returns 0 |
| T2 | `test_dead_job_stale_inflight_is_zero` | roster worker pid dead (e.g. 2**22+7) and `tasks:7` → 0 | the liveness gate is dropped |
| T3 | `test_artifact_watch_only_is_zero` | `{"tasks":1,"kinds":["artifact_watch"],"drainableMonitors":1}` → 0 | the drainable subtraction is dropped |
| T4 | `test_malformed_state_is_zero` | non-dict / `tasks:"3"` / `tasks:True` / missing file → 0, no raise | the type checks are dropped |

### Reap tests

These go in `tests/test_term_vt.py` `TestIdleSessionLive` (line 6346), reusing `_fg`, `_write`, `_roster`, `_work`, `_pty`, `_go` and `_drain`.

- Add `config.JOBS_DIR` to `setUp` / `tearDown`'s saved tuple.
- Add a helper `_job(inflight)` that writes `JOBS_DIR/x/state.json` with `{"sessionId": SID, "inFlight": inflight}`. The worker key `"x"` matches `_roster()`.

| # | Name | Scenario | Assert | Red when |
|---|---|---|---|---|
| T5 | `test_U5c_background_shell_live_holds_off_reap` | Transcript stale (`LIVE_WINDOW+600`), roster, `_work([])` (the shell is not a direct REPL child: a `nohup`/double-forked shell, or `ps` failed and `_claude_work_children` returned `[]`), job `{"tasks":1,"kinds":["local_bash"]}` | `not pt.done` after 2.5 s | Fix 2 reverted. (A shell that *is* a REPL child is already held: `test_U5a`, unchanged.) |
| T6 | `test_U5d_monitor_live_holds_off_reap` | Same as T5 but `kinds:["monitor"]`, `_work([])` (in-flight signal only) | held | Fix 2 reverted |
| T7 | `test_U5e_background_agent_live_holds_off_reap` | Stale transcript, roster, `_work([])` (no child process), job `{"tasks":1,"kinds":["local_agent"]}` | held | Fix 2 reverted (**the core regression**) |
| T8 | `test_U5f_drained_job_is_reaped` | Stale transcript, roster, `_work([])`, job `{"tasks":0}` then `{"tasks":1,"drainableMonitors":1}` | `_drain(pt,5).done` | the in-flight count is used without the drainable subtraction, or the hold becomes sticky |
| T9 | `test_U5g_bare_shell_with_inflight_job_is_reaped` | `_fg(False)`, roster, job `tasks:1` | reaped | the `_foreground_is_claude` gate is dropped |

Existing tests that must stay green unchanged:

- **Truly idle session still reaped:** `test_U5b_daemon_repl_idle_is_reaped` (6476) and `test_U2_quiet_session_is_reaped`. Both write no job file, so `job_inflight` = 0.
- **Login pty exemption unchanged:** `TestIdleTimeout.test_login_pty_is_not_idle_reaped` (tests/test_term_vt.py:2235).
- **Integration:** `tests/test_integration.py::TestTermIdleTtlEndToEnd`.
- **U6** (`test_U6_sessionless_pty_never_probes`): extend its mock list to assert `job_inflight` is also `assert_not_called()`. The ids gate stays first.

### Diagnosability test

| # | Name | Scenario | Assert | Red when |
|---|---|---|---|---|
| T10 | `test_idle_reap_logs_one_line` (in `TestIdleTimeout`) | Reap a plain `sleep` pty under `contextlib.redirect_stdout` | exactly one line containing `idle-reaped` and the tty id | Fix 3 reverted |

### Selfcheck assertion (conventions rule 9)

In `tests/test_selfcheck.py`, wherever `daemon_repl_pid` is exercised, add one `job_inflight` assertion: live job `tasks:2, drainable:1` → 1.

Auggie: there is no background-task model on disk, and `_session_live` already returns False for non-Claude ids (`_pty_session_ids` → Claude labels only). Nothing changes for Auggie. State that in the commit message.

## Risky spot and fallback

**Risk: a live job whose state.json `inFlight` never drains pins a pane until the job ends.** Causes would be a CLI bug, or a 30-min Monitor that the agent re-arms forever. The impact is bounded:

- It applies only while the roster worker is alive.
- `drainableMonitors` (artifact watches) are excluded.
- Closing an attach pane never stopped the job anyway; it only freed a `MAX_TERMS` slot.

**Fallback, if the reviewer or user wants a hard bound:** count `inFlight` only while `state.json`'s mtime is within `max(LIVE_WINDOW, TTL*60) * 6`. That is one `os.path.getmtime` in `job_inflight`. The file is rewritten on every fan change, as observed: 3 → 1 within seconds. The bound is not in the main plan because nothing on disk shows a stuck count on a live job.

**Second risk: `inFlight` is an undocumented CLI field.** If a CLI version drops it, `job_inflight` returns 0. Behaviour then falls back exactly to today's process-tree and transcript guards, with no regression.

## Decisions the user may want to overrule

1. **Keep reaping a client pane whose job is `blocked` (needs input) with nothing in flight.** That is exactly what happened here: the session waited 48 min for the user's `.env` answer.
   - The plan keeps it, because it is the TTL's purpose and the job itself survives the pane.
   - Alternative: never idle-reap a `claude attach` / thin-client pane while its daemon job is alive. That is one more check in `_session_live`: `return True` when `hosts` is non-empty. The catch is that a forgotten attach pane then holds a `MAX_TERMS` slot for as long as the job lives.
2. **What counts as "work".** The plan counts `inFlight.tasks - drainableMonitors`, which covers agents, Monitors and background shells, and excludes artifact watches. It does **not** count `~/.claude/sessions/<replPid>.json` `status:"busy"`, which would also cover a main-thread API call longer than the window with no writes. Adding it is one more file read in the same helper. It is left out to keep the diff to the reported class of work, and because a hung REPL would then read as "busy" forever.

## Implementation

Fix 1 `providers/claude.py job_inflight`, Fix 2 `term_vt._session_live` (job_inflight before ps), Fix 3 `_reader` idle-reaped log line; plan followed as written (docstrings updated). Server-side change: restart required.

Review fixes applied (F1, F2, F4, F7): `_reader` calls `resolve_spawned()` when the pane has no latched id; `job_inflight` counts only when `inFlight.kinds` has `local_agent` (shells/monitors stay with the `ps` check). Known gap (F3): a local interactive REPL pane (no roster worker) is never in-flight-checked (noted in the `_session_live` docstring).

Red/green (each red by a scoped revert of the named piece, restored, then green):

| Test | Red when | Result |
|---|---|---|
| T1 test_live_job_counts_inflight_minus_drainable | drainable subtraction dropped | red / green |
| T2 test_dead_job_stale_inflight_is_zero | roster liveness gate dropped | red / green |
| T3 test_artifact_watch_only_is_zero | drainable subtraction dropped | red / green |
| T4 test_malformed_state_is_zero | type checks dropped | red / green |
| T5 U5c, T6 U5d, T7 U5e | Fix 2 reverted | red / green |
| T8 U5f_drained_job_is_reaped | no drainable subtraction | red / green |
| T9 U5g_bare_shell_with_inflight_job_is_reaped | `_foreground_is_claude` gate dropped | red / green |
| T10 test_idle_reap_logs_one_line | log line removed | red / green |
| U6 (extended: job_inflight not called) | n/a, guards ids-first ordering | green |
| selfcheck (2b) job_inflight assertion | n/a | green |

Gate (modules one per process): test_session_liveness, TestIdleSessionLive+TestIdleTimeout (46 ok), full `--selfcheck` run 3944 tests: 2 failures, both unrelated/load-sensitive: `TestInject.test_inject_while_output_streaming...` (passes in isolation) and `TestBundle.test_bundle_readonly_gate_does_not_break_local_callers` ("BROWSER stub never called", environment; no overlap with touched code).

## Review

Adversarial review (opus), done 2026-11-21 against the staged diff on `0eb1aba`. Read-only: no code was edited. Probes ran with `python3 -I` against the real `~/.claude`, reading key names and non-secret fields only.

**Verdict: the core claim holds, with conditions.** It holds for a daemon-backed pane whose session id the tracker already knows, such as an attached `claude --resume` viewer pane or a folder pane with a labelled foreground job. Two parts of the wider claim do not hold:
- A tracker-launched `new` pane is protected only after something latches its session id (F1).
- A job's in-flight count has no upper bound on how long it can hold a pane (F2).

The user's own incident is not changed by this fix (F6).

### What I verified (no finding)

**The `state.json` shape is real.**
- 149 of the 164 `~/.claude/jobs/*/state.json` files carry `inFlight`.
- The keys are exactly `tasks`, `queued`, `kinds` and `drainableMonitors`.
- The kinds seen are `local_agent`, `local_bash`, `monitor` and `artifact_watch`.
- During this review, the live job `217d27f0` read `{"tasks":1,"kinds":["local_agent"]}`. That task is this reviewer agent.
- The file is replaced atomically: its inode changed between two writes 60 s apart. So a partial read cannot reap a pane.

**The ids line up.** For all 164 jobs, `daemonShort` equals the directory name and `sessionId[:8]` equals the directory name. For every live worker, `sessionId == resumeSessionId`. So `job_inflight` matching on roster `sessionId` finds the same worker that `daemon_repl_pid` finds.

**The attached viewer pane reaches the new check.** A pane opened as `mode="resume"` with `pt.session = <full uuid>` goes through these steps:
1. `_pty_session_ids` returns that id.
2. `daemon_repl_pid` returns the REPL pid.
3. The `_foreground_is_claude` gate passes.
4. `job_inflight(sid)` is called, at `term_vt.py:4849`.

A spare worker such as `969445c9` has no `state.json`. That case hits `FileNotFoundError`, returns 0, and falls through to `ps`, which is correct.

**The tests run the real code.**
- `TestIdleSessionLive` mocks only `_foreground_is_claude` and `_claude_work_children`.
- `job_inflight`, `_live_workers` and `daemon_repl_pid` are the real functions, reached through the lazy import and reading the temporary `config.JOBS_DIR` and `config.DAEMON_ROSTER` at call time.

**Revert proof.** I re-ran this myself without editing the code: `/tmp/rv_revert.py` patches `claude.job_inflight` to return 0.
- U5c, U5d and U5e all go **red**: 3 failures.
- With the fix in place, all 24 tests are green: `TestIdleSessionLive`, `TestJobInflight` and T10.

**Exceptions and malformed input.** Every case returns 0 and nothing raises: a non-dict file, bad JSON, `tasks` as a string, `tasks` as a bool, `drainableMonitors` as a string, a missing file, or a dead worker. `_session_live` also keeps its outer `except` around everything.

**Cost of one reaper tick.**
- `_session_live` runs only when `_idle_due` is true, so at most once per `SESSION_LIVE_RECHECK` (30 s) for each held pane.
- Each run parses the roster (about 14 KB) twice, once in `daemon_repl_pid` and once in `job_inflight`, plus one `state.json` (31 KB at most on disk).
- No lock is held during this: not `pt.lock`, not `_LOCK`.
- When the in-flight count is above 0, the `ps` fork is skipped, so a held pane is now cheaper than before.

**Conventions.**
- stdlib only.
- Read-only with respect to `~/.claude`.
- The new function sits on the Claude provider seam, next to `daemon_repl_pid`.
- Auggie ids never match a roster worker.
- There is no second liveness constant.
- The new log line contains only the tty id, a duration, the session uuid(s) (already logged by the resume-retry lines) and the hold label. It contains no roster secrets.

### Findings

**F1, Medium: the guard is unreachable for a tracker-launched `new` (or `cwd`) pane until something latches `pt.spawned`.**
- **Where:**
  - `term_vt.py:4836-4838`: `_session_live` returns False when `sids` is empty.
  - `term_vt.py:4818-4819`: `_pty_session_ids` returns `(spawned,)`.
  - `pt.spawned` is set only by `resolve_spawned()`. Its callers are the `/api/term/list` poll (`term_vt.py:4421`) and `open_pty`'s resume-time scan (`term_vt.py:3385`).
- **Repro:**
  1. Open a dashboard "new" terminal and start a background agent. With CC 2.1.329, every `claude` here is a fleet daemon worker, so the pane is a thin client and its tools live under the daemon REPL.
  2. Close every dashboard tab, which is exactly the case that `7ee2d01` un-gated the reaper for.
  3. The agent's turn runs longer than `max(LIVE_WINDOW, TTL)`.

  Actual: `spawned == ""`, so `sids == ()`, `_session_live` returns False and the pane is reaped. `_claude_busy` is also False, because the thin client has no children. Expected: the pane is held while `job_inflight > 0`. Every earlier hold in `_session_live` has the same blind spot, but the claim under review explicitly covers "a plain tracker-launched claude pane".
- **Fix direction:** latch before judging. Do not change the hold policy, `_idle_due` or the ids-first ordering inside `_session_live`. Do not call `resolve_spawned` while holding `pt.lock` or `_LOCK`, because `_LOCK` is not reentrant.
- **The way:** in `_reader`, in the `_idle_due` branch, before the `_claude_busy` / `_session_live` chain, add:

  ```python
  if not _pty_session_ids(pt):
      resolve_spawned()
  ```

  The reader thread holds no lock at that point. `resolve_spawned` takes `_LOCK` itself and throttles each pty through `spawn_probe` (5 s), so it adds at most one cwd glob per idle decision. It already skips `resume` ptys, forked dirs and login ptys. Add one sentence to the `_reader` docstring.
- **Test (red before the fix):** add `test_U5h_unlatched_new_pty_latches_then_holds` to `TestIdleSessionLive`.
  - Setup: `self._pty(session="", mode="new")`, with `pt.started` set before a transcript for `self.SID` is written in the `PROJECTS` dir that maps to `os.getcwd()`. That transcript is stale (`age=LIVE_WINDOW+600`). Add `_roster()`, `_work([])`, `_job({"tasks":1,"kinds":["local_agent"]})` and `_go(0.001)`. Never call `list_ptys`.
  - Assert: after 2.5 s, `not pt.done` and `pt.spawned == SID`.
  - Today this is reaped. Check that `newest_session_in_cwd` accepts the fixture's mtime ordering; the transcript must be newer than `pt.started`.

**F2, Medium: a live worker with a stale in-flight count holds a pane with no upper bound.**
- **Where:** `providers/claude.py:704-724` (`job_inflight`) and `term_vt.py:4849`.
- **Data:**
  - 5 jobs on disk have a final `state.json` with net in-flight above 0. Each was written at the `done` or `blocked` transition, with no later rewrite: `13ae03d9` (done, `local_bash`:1), `83bfa4a6` (done, `monitor`:1), `b26848e1` (done, `local_bash`:1), `9383c8c3` (done, `local_bash`:7) and `1eec5b7f` (blocked, `local_bash`:1).
  - Workers outlive `done`: the worker for `7799d32a` is alive about 37 h after its job went `done`.
  - The plan gates only on whether the worker is alive. So if a worker stays alive after its last `state.json` write still shows a task, the pane is held every 30 s for as long as the worker lives.
  - I could not prove from disk that a count stays stale while its worker lives, so this risk is unverified. Nothing bounds it, though.
  - Every observed stale entry is a **process** kind (`local_bash`, `monitor`). The authoritative and self-healing `_claude_work_children` check already answers those kinds. `job_inflight` adds new information only for `local_agent`, which has no process.
- **Repro:** live roster worker plus REPL; `state.json` `{"state":"done","inFlight":{"tasks":1,"kinds":["local_bash"]}}`; no child process (`_work([])`); stale transcript. Actual: held forever. Expected: reaped, because `ps` shows no shell.
- **Fix direction:** count only in-process work, so a stale count can come only from an agent-only job. Keep the dead-worker gate, the `drainableMonitors` subtraction and the malformed-input handling that returns 0.
- **The way:** in `job_inflight`, after the type checks, add:

  ```python
  k = inf.get("kinds")
  if not isinstance(k, list) or "local_agent" not in k:
      return 0
  ```

  Update the docstring to say that background shells and monitors are left to the `ps` check. A cheaper alternative is the plan's own fallback: ignore `inFlight` when the `state.json` mtime is older than `max(LIVE_WINDOW, TTL*60) * 6`. It bounds both kinds but also cuts a genuine agent off after that age. My recommendation is the kinds gate.
- **Tests (red before the fix):**
  - Repurpose U5c and U5d as "process kind with no `ps` child is reaped": `_held({"tasks":1,"kinds":["local_bash"]})` and then `_held({"tasks":1,"kinds":["monitor"]})`, each asserting `_drain(pt,5).done`. Today both are held, so the tests are red.
  - Add the T1 variant `{"tasks":2,"kinds":["local_bash"]}` → 0.
  - Keep U5e (`local_agent`) as it is.
  - U5a stays green, because a real REPL child still holds through `ps`.

**F3, Low: a local interactive REPL pane is not covered.** A local REPL is a `kind:"interactive"` Claude that hosts its own conversation; see `repl_is_local` at `claude.py:738`.
- **Where:** `term_vt.py:4846-4848`. Such a pane has no roster worker, so `hosts == []` and `_session_live` returns before `job_inflight`.
- **Repro:** a local REPL with an in-process background agent in one API call longer than the window. Actual: reaped. Closing this pane **kills** the agent, which is worse than the daemon case, where closing only frees a slot. Expected under the claim: held.
- No live interactive-kind session exists on this machine today (all 6 are `bg`), and no on-disk in-flight signal for a local REPL is known.
- **Fix direction:** no code change in this change. Add it to `_session_live`'s "Known gaps" docstring and to the commit message. A follow-up could read `~/.claude/sessions/<pid>.json` `status` once its semantics are confirmed on real data.
- **Test:** none, documentation only.

**F4, Low: the tests claim more than they prove, and one real-world exclusion is not pinned.**
1. U5c, U5d and U5e run the same code path, since `kinds` is never read. Their names suggest three behaviours.
2. U5f's hold phase (`sleep(1.5)`, then `assertFalse(pt.done)`) is **green** with `job_inflight` forced to 0. The reap lands after that assertion, so only the drain phase proves anything. Sleep 2.5 s, as U5c does, so the hold phase spans a re-probe.
3. U5g is green with Fix 2 reverted. That is correct for a gate guard, but the implementation table implies every test was proven red against Fix 2.
4. Nothing pins `queued` as excluded. Live jobs carry `queued:1` with `tasks:0` (`7799d32a`, 37 h after `done`), so a later "count queued too" edit would hold such panes for days.

- **Fix direction:**
  - Add `"queued": 1` to the T1 fixture (expecting 2) and to U5f's drained fixture: `{"tasks":0,"queued":1}`.
  - In U5f, sleep 2.5 before the hold assertion.
  - Fold U5c and U5d into F2's repurposed tests.
- **Red:** counting `queued` turns T1 and U5f red.

**F5, Nit: the log line runs before `pt.kill()` in `_reader`'s `try`/`finally`, which has no `except` (`term_vt.py:1908-1910`).**
- If the stdout write raises (a foreground server whose terminal went away), the kill is skipped. `finish()` still closes the fd, so the child gets SIGHUP and the pane still ends. The impact is cosmetic.
- Every reap test now also prints to the gate's stdout.
- **Optional:** move the `print` to just after `pt.kill()`. No test.

**F6, Info: the user's incident is not changed by this fix.**
- I re-checked it. The timeline shows `blocked` from 13:49:19 to 14:39:44 UTC. No file under `…/820623c5-…/` was written between 13:52 and 14:39 UTC. The last subagent ended at 19:21:16 IST (13:51:16 UTC), and the next one started at 20:24 IST.
- So nothing was in flight, and the reap matched the plan's Decision 1.
- The contract clause "please fix this issue" is discharged only by the explanation and the new log line. **Decision 1 must go to the user as a decision.** It must not be reported as fixed.

**F7, Nit: `_session_live`'s docstring is out of date.**
- It still reads "Order: ids (free) -> stat -> roster -> ps", but the order is now roster, then `state.json`, then `ps`.
- The edited line is over 140 characters.
- **Fix:** rewrap, write "ids -> stat -> roster -> state.json -> ps", and add F3 to "Known gaps".

### Clean fix list (one pass, for a cheaper implementer)

1. **F2:** in `providers/claude.py` `job_inflight`, return 0 unless `inFlight.kinds` is a list containing `"local_agent"`, and update the docstring. In `tests/test_term_vt.py`, repurpose U5c and U5d as `local_bash` and `monitor` with no `ps` child → reaped. In `tests/test_session_liveness.py`, add the T1 variant `kinds:["local_bash"]` → 0. Update the `tests/test_selfcheck.py` (2b) fixture to `"kinds":["local_agent"]` so it still returns 1.
2. **F1:** in `term_vt.py` `_reader`'s `_idle_due` branch, before `_claude_busy`, add `if not _pty_session_ids(pt): resolve_spawned()`, with no lock held, plus one docstring sentence. Add test U5h (an unlatched `new` pty latches its session, then is held).
3. **F4:** add `"queued": 1` to T1 and U5f's drained fixture, and sleep 2.5 s before U5f's hold assertion.
4. **F7 and F3:** rewrap `_session_live`'s docstring with the order "ids -> stat -> roster -> state.json -> ps", and add the local-REPL gap to "Known gaps". Name F3 in the commit message.
5. **F5 (optional):** move the `idle-reaped` print to just after `pt.kill()`.
6. **F6:** no code change. Put Decision 1 to the user explicitly.

Gate after the fixes:
- `unset TRACKER_AUTH;` then run `test_term_vt.TestIdleSessionLive`, `test_term_vt.TestIdleTimeout`, `test_session_liveness` and `test_selfcheck`, one module per process.
- Re-prove U5e and U5h red with `job_inflight` forced to 0, using `/tmp/rv_revert.py <worktree> revert <tests>`, which patches without editing any file.
- This is a server change: restart is required (`make serve`).

## Reconciliation

| # | Verdict | Action |
|---|---|---|
| F1 | confirmed | applied (resolve_spawned in _reader, U5h) |
| F2 | confirmed, narrow | applied (local_agent only) |
| F3 | known gap | documented only |
| F4 | confirmed | applied |
| F5 | nit | dropped — ordering has no behavioural effect |
| F6 | confirmed | no code; user's incident (blocked session, nothing in flight) is Decision 1, put to the user |
| F7 | confirmed | applied |
| missed by both | — | TestBundle.test_bundle_readonly_gate_does_not_break_local_callers fails identically on base 0eb1aba (pre-existing, environmental) |

### Red/green proof (each by a scoped revert of the fix, restored, then green)

| Test | Reverted piece | Result |
|---|---|---|
| test_U5h_unlatched_new_pty_latches_then_holds (new) | `resolve_spawned()` call in `_reader` | red / green |
| test_U5c_background_shell_inflight_without_child_is_reaped (repurposed) | `local_agent` kinds gate in `job_inflight` | red / green |
| test_U5d_monitor_inflight_without_child_is_reaped (repurposed) | same | red / green |
| TestJobInflight.test_process_kinds_are_left_to_ps (new) | same | red / green |
| test_U5f_drained_job_is_reaped (hold phase now 2.5 s, drained fixture `queued:1`) | `queued` added to the count | red / green |
| TestJobInflight.test_live_job_counts_inflight_minus_drainable (fixture `queued:1`, `kinds`) | `queued` added to the count | red / green |
| U5e, U5g, T2-T4, artifact-watch test (fixtures now carry `local_agent`) | n/a, guard tests | green |

U5g is a gate-guard test (`_foreground_is_claude`), red only when that gate is dropped (per the earlier table), not against F2.
