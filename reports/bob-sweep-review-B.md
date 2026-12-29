# Bob sweep — adversarial regression review B (current behaviour preserved)

Branch `chore/bob-update-bridge` HEAD `f2eebcb`, base `personal/main` `14041ec`. Read-only review: no tests
or gates were run. Two throwaway probes ran from the scratchpad: an `ast` duplicate-name scan of the
bundle ORDER files, and one direct call of `rename_sweep._c_pyc` on a temp fixture (evidence for H2).

## 0. Facts established

- `git diff 14041ec..HEAD -- bob/update.py` is **empty** (0 lines). The Update flow's own code is
  unchanged: fetch only on press, `merge --ff-only <preflighted sha>`, `restart_in_place` re-exec with
  `sys.orig_argv`, and the `bob-preflight-` temp dir removed in `finally` (`bob/update.py:223-246, 347-372`).
- HEAD's pre-flight script (`bob/update.py:194-198`) imports `bob.server`, `bob.cli`, `config` and
  `page`. `bob.cli` now imports `bob.rename_sweep` (`bob/cli.py:7`). That module has no import-time side
  effects (only defs and constants), so a Bob → Bob pre-flight is unaffected.
- The pre-rename pre-flight (`7ba524e:aitracker/update.py` `_PREFLIGHT_CODE`, run with `-I`) imports
  `aitracker.server`/`.cli`, then `from aitracker import config, page`, `apply_overrides`, `build_page`
  and `aitracker.__version__`. `aitracker/__init__.py:5-9` provides every one of these by aliasing in
  `sys.modules`. `-m aitracker` reaches `bob.cli.main` (`aitracker/__main__.py`).
- **Bundle:** `rename_sweep`/`health` are not in `scripts/bundle.py` ORDER. The top-level
  `from . import rename_sweep` is stripped. Every runtime use goes through
  `sys.modules.get("bob.rename_sweep")`/`("bob.schedule")`, which is `None` in the bundle, so the
  bundle gets no sweep, no watcher and no migration (`legacy_state_pending()` returns False without
  `__init__.py`). Compared with 14041ec, no new top-level name collides across the flattened ORDER
  files (ast probe).
- **Start-up cost with no legacy state** (fresh clone, or already migrated):
  - Before the bind, `_auto_migrate_state()` → `legacy_state_pending()` (`bob/config.py:1211-1229`)
    makes 1 `isfile`, 2 `abspath`, `islink`+`isdir`, about 40 `lexists` (the `_STATE_FILES` tuple,
    including the `.lock` names) and 2 checks on `gateway-settings`. That is pure lstats, well under
    1 ms, with no socket.
  - In service mode `_auto_reregister_service` adds `legacy_service_pending()`: one `isfile` on the
    legacy plist, then `_svc_refusal()`, which does a few stats.
  - The bind is not delayed. The only blocking wait before the bind is the 150 s legacy-lock poll
    (`bob/server.py:1838-1853`), and it is reachable only while legacy state is pending.
- **After the bind:**
  - `rename-sweep` waits up to 60 s for the autoinstall event, then runs `check()`. The check is
    bounded at 2 MiB of reads (`_READ_BUDGET`) and also lists TMPDIR and `/tmp`.
  - The watcher sleeps 120 s, then runs every 1800 s.
  - Both are daemon threads with `except` around their bodies: `run_at_start` catches `Exception`,
    and the watcher loop catches `BaseException`. Neither can kill the server or a request thread.
  - One exception path does reach a request: `health.checks()` calls `rs.summary()` unguarded (L5).

## 1. A8 checklist (verified at HEAD)

| # | A8 item | Verdict | Evidence |
|---|---|---|---|
| 1 | Old pre-flight through the `aitracker` alias; `python -m aitracker [...]` runs Bob | **preserved** | `aitracker/__init__.py:5-9`, `aitracker/__main__.py:1-2` |
| 2 | In-app Update: fetch on press, ff-only preflighted sha, no stash/reset/checkout, same-argv re-exec, temp dir removed | **preserved** | `bob/update.py` unchanged (empty diff) |
| 3 | `run()` order: adopt → migrate → reregister (service only) → `secure_config_file` → `apply_overrides` → `_page_response` → bind → workers; new threads only after the bind | **preserved** | `bob/server.py:1910-1932` before the bind, `1933-1967` after |
| 4 | Migration: triggers, `migrate.lock`, 150 s poll, port refusal, no overwrite, marker, symlink + repair, index all-or-none, "left behind" line, `_upgrade_created` after a config/mix move; CLI rows then the re-bake | **preserved vs d69606c**; changed vs 14041ec (L1, M3) | `bob/config.py:1293-1357`, `bob/server.py:1820-1879`, `bob/cli.py:246-261` |
| 5 | Re-register: `legacy_service_pending` conditions, `.bob-bak` rename + abort, deferred helper with retry, `.failed` + restore, Install deletes `.failed`; the watcher never deletes `.failed` and never runs while bridge files exist | **preserved** | `bob/schedule.py:359-385, 429-460, 486-534, 885-890` |
| 6 | `autoinstall_once()` runs once, first, on the same thread, with the same opt-out, refusals and log line | **preserved** | `bob/server.py:376-383` |
| 7 | `svc_install`/`sched_install`/`svc_spawn_deferred`/`_remove_legacy_jobs` not modified by the amendment | **preserved** | `git diff d69606c..HEAD -- bob/schedule.py` changes only the import and the appended watch block. Against 14041ec their defaults are unchanged: `legacy_backup=False` and `restore=""` take the historical path. |
| 8 | tindex cadence is 30 s when `wake()` is not called; one worker, same lock and budgets | **preserved** | `bob/tindex.py:557-558` (`_WAKE.wait(_INTERVAL)`). A wake can be lost in the wait→clear race, which costs at most one 30 s interval. |
| 9 | `/api/health` still local-only; the `service` row unchanged; banner behaviour for existing rows unchanged | **partially broken** | Existing rows are unchanged, but a healthy watch row now keeps the banner visible on every page (M1), and a false crash-loop row turns it red (M2) |
| 10 | KEEP list: `TRACKER_*` fallback, `AITRACKER_SERVICE_PID`, fences, `.ai-tracker.bak`, the stand-in, the example-org remote and its name | **partially broken** | Nothing is acted on, but the sweep tells the user to rename the example-org remote (L2) |
| 11 | Bundle installs: no sweep, no watcher | **preserved** | `bob/server.py:385-387, 1961`; see section 0 |

**Total: 9 preserved, 2 partially broken.** Two further current behaviours are outside A8 but broken:
two installs sharing one Mac (H1), and d69606c's orphaned-bytecode rule (H2).

## 2. Findings

### H1 — the watcher repoints and boots out a service or scheduled job that belongs to another install (High)

- **Where:** `bob/schedule.py:728-759` (`_watch_pending`) and `789-853` (`_watch_server`). The drift
  test compares the plist's `ProgramArguments` with **this** process's `sys.executable`
  (`:737`, `:801`) and its `WorkingDirectory` with **this** process's `_root()`. On drift it calls
  `sched_install` or `svc_install(port, host)` (`:836`, `:853`). Outside the service that means
  `launchctl bootout` and then `bootstrap` of `com.bob.server` (`:396-399`).
- **Repro:**
  - **Setup:** `com.bob.server` is installed from checkout A (`/…/ai-tracker`, `/opt/homebrew/bin/python3`)
    and running, with live dashboard terminals.
  - **Trigger:** a foreground Bob starts anywhere `_svc_refusal` lets through (it refuses only
    worktrees, temp dirs, temp pythons and non-loopback hosts). Examples: the `uv tool install`ed
    `bob` command (root = site-packages, python under `~/.local/share/uv/tools/…`), a second clone,
    or `python3 -m bob` in A launched through a different python path or symlink.
  - **Old (14041ec):** nothing touched the service. `autoinstall_once` also deliberately leaves a
    pending job whose root exists as `present` (`bob/schedule.py:281-283`).
  - **New:** 120 s after start the foreground watcher sees drift. It rewrites
    `com.bob.server.plist` to its own root and interpreter, then boots out the running service,
    which kills every terminal that service hosts, and bootstraps itself. The pending job is
    repointed the same way.
  - **Worse:** `service_watch.json` lives in each install's `config._HERE`, so every install has its
    own 3-per-day budget. The installs can ping-pong.
- **Fix direction:** a watcher repairs only a job that belongs to its own install. It must never
  rewrite a job whose plist names another live root or interpreter.
  - **Keep:** repairs of a job that is missing, dead or unloaded for this checkout; the rate limit;
    the bridge and `.failed` guards; the rule that the service rewrites only its own plist.
- **Way:**
  1. In both `_watch_pending` and `_watch_server`, read the plist's `WorkingDirectory` and
     `ProgramArguments[0]` first. If `realpath(WorkingDirectory) != realpath(_root())` and that
     directory still exists, return `_watch_row(True, "other install", "installed for <wd>")` with no
     repair. This mirrors `autoinstall_once`'s `present` rule.
  2. Treat an interpreter mismatch as drift only when the plist's interpreter no longer exists
     (`os.path.exists(args[0])` is false).
  3. From a non-service process, repair `com.bob.server` only when it is not loaded *and* the
     plist's `WorkingDirectory` is this root.
- **Test:** add to `tests/test_service_watch.py`:
  1. A loaded server plist with `WorkingDirectory=/other/root` (an existing temp dir) and another
     existing python. `watch_once` from this root calls neither `svc_install` nor `sched_install`
     (no `bootstrap` or `bootout` argv recorded in `Rec`), and the row state is `other install`.
  2. The same plist with a deleted interpreter, for this root, is repaired.
  - Both are red at HEAD.

### H2 — the sweep deletes the tracked stand-in's own `__init__`/`__main__` bytecode; two tests assert the opposite (High: regression vs d69606c, and the gate evidence is suspect)

- **Where:** `bob/rename_sweep.py:461-463`, `src = os.path.join(d, module + ".py")`, where `d` is the
  `__pycache__` directory. The source is looked for at `aitracker/__pycache__/__init__.py`, which never
  exists, so **every** `.pyc` is classified `auto` "orphaned bytecode". That includes
  `__init__.cpython-*.pyc` and `__main__.cpython-*.pyc`.
- **Old behaviour:** d69606c's `config._purge_orphan_pycache` used `src = os.path.join(old, module + ".py")`.
  The rule was moved into the sweep in 8ed8bca and broke in the move.
- **Repro:** the scratchpad probe built a legacy dir containing `__init__.py`, `__main__.py`,
  `__pycache__/__init__.cpython-311.pyc` and `server.cpython-311.pyc`. `_c_pyc` returned **both**
  `pyc:aitracker/__pycache__/__init__.cpython-311.pyc` and `…server…`.
  - **Expected:** only `server`.
  - **Effect:** on every start after `-m aitracker` has run (the legacy launchd jobs, an old
    pre-flight), the stand-in's bytecode is removed and later regenerated: churn, and a deletion the
    `keep` classifier (`:1204-1215`) says must not happen.
  - **Tests:** `tests/test_rename_sweep.py:495-525` (`test_auto_pyc_orphans_kept_and_symlinks`
    asserts `__init__`/`__main__` pyc still exist after `sweep`) and
    `tests/test_bob_update_bridge.py` (`test_successful_migration_leaves_bytecode_for_the_sweep`,
    the same assertion) should therefore be **red**. Re-run them before trusting any "gate green"
    claim in `reports/bob-update-bridge-impl.md`.
- **Fix direction:** look for the source module in the package directory that owns the cache.
  - **Keep:** regular-file-only, no symlink traversal, the uid check, and the item ids.
- **Way:**
  1. In `_c_pyc`, use `src = os.path.join(os.path.dirname(d), module + ".py")`.
  2. Additionally skip any name matching `__init__*.pyc`/`__main__*.pyc` in the top cache, so the
     rule stays consistent with `_c_keep`.
- **Test:** the two existing tests above become green. Add one assertion to `RenameSweepSelfCheck`
  (`tests/test_selfcheck.py`): write `__init__.cpython-311.pyc` and check that the auto count stays 1.
  Revert the fix and watch it go red.

### M1 — a healthy "Background job watch" row keeps the Setup banner on every page (Medium)

- **Where:** `bob/health.py:225-229`, `optional=not bad`. A healthy watch row has `ok: true,
  optional: true`. `bob/web/ext_health.js:44` shows every `optional === true` row, so the banner
  appears with "Background job watch: com.bob.pending: ok; com.bob.server: ok" and a Fix button.
- **Repro:**
  - **Old:** a healthy Mac setup has a hidden banner.
  - **New:** 120 s after start the banner is visible on every page and stays there.
  - The impl log's "healthy setup test stays green" holds only because tests never call
    `note_service_watch`.
- **Fix direction:** a healthy watch row must be invisible, like every other healthy row.
  - **Keep:** a failing row stays `ok: false` and non-optional (red).
- **Way:** `_item('service-watch', not bad, …, 'Server', optional=False)`. Ensure that a row whose
  only non-ok states are informational (`bridge pending`, `port busy`, `not installed`, `opted out`)
  is ok (`watch_once` already marks them `ok: True`).
- **Test:** in `tests/test_health.py`, call `note_service_watch({LABEL: {ok: True, state: "ok"}, ...})`,
  then `checks()`. Assert the `service-watch` row has `optional` false, and that the existing
  "healthy setup has no banner items" filter (ok false, null or optional) yields nothing.

### M2 — a stale `last exit code` on a running job reports "crash-loop" in red (Medium)

- **Where:** `bob/schedule.py:812-822`. `launchctl print` keeps `last exit code = N` from the previous
  run while the current run is healthy. One crash, OOM kill (`Killed: 9`, a known event on this
  machine) or non-zero exit increments the counter on every check. The second check, 30 min later,
  returns `crash-loop`, `ok: False`, as a required red Setup row. It returns before the drift branch,
  and the counter is reset only by a later `last exit code = 0`.
  - Also, `has_state` (`:806`) treats a loaded job whose output has no `state = ` line as drift. From
    a non-service process that leads to `svc_install`, i.e. a bootout of a healthy service.
- **Repro:** two `watch_once` calls on output `state = running\npid = 42\nruns = 3\nlast exit code = 137`.
  - **Old:** no row.
  - **New:** the second call returns `crash-loop`.
- **Fix direction:** call it a crash loop only when the job is not running, or when `runs` grew
  between checks with a non-zero exit. A missing `state` line alone must never trigger a reinstall.
  - **Keep:** a real crash loop is still reported and never auto-repaired.
- **Way:**
  1. Parse `pid = ` and `runs = ` from the same output.
  2. Store `{runs, exit}` instead of a bare count in `crash[label]`.
  3. Increment only if `state != running` or `runs` > the stored value with exit != 0; reset when
     `state = running` and `runs` is unchanged.
  4. Drop `has_state` from the drift test, or treat it as `unknown` with no repair.
- **Test:** add to `tests/test_service_watch.py` the two-call running-job case above (expect `ok`), and a
  case where `runs` goes 3→4→5 with exit 1 (expect `crash-loop`).

### M3 — kept legacy files (including empty `.lock` files) latch `legacy_state_pending()` True for good (Medium)

- **Where:** `bob/config.py:1222-1229` triggers on any `_STATE_FILES` entry, and that tuple includes
  every `*.lock` (`:1169-1185`). `migrate_state` keeps a source whose destination exists
  (`:1323-1325`).
- **Who is affected:** a 14041ec install that ran Bob from `bob/` already has `bob/*.json(.lock)`, while
  its `aitracker/` still holds the old copies (14041ec's migration was CLI-only). After the update:
  - every start re-runs the migration and prints "state left in … — merge by hand" (`:1350-1356`);
  - `run_at_start` and `run_cli` return before any sweep (`bob/rename_sweep.py:2027, 2071`), so
    **the sweep never runs** for that install;
  - every kept file, including empty lock files, becomes a *required* `kept-state` row
    (`bob/rename_sweep.py:797-811`), so the Setup banner is red with `diff …; rm …` for lock files.
- **Fix direction:** stale lock files are not state.
  - **Keep:** never overwrite a real state file, and still report a kept real file.
- **Way:**
  1. In `legacy_state_pending` and `_c_kept_state`, ignore `*.lock` names.
  2. In `migrate_state`, when a `.lock` source is a zero-byte regular file whose destination
     exists, unlink it (row `removed (stale lock)`) instead of keeping it.
  3. Have the "merge by hand" line exclude locks and `index.db*` (see L6).
- **Test:** add to `tests/test_bob_update_bridge.py` an old dir holding only `flags.json.lock` (0 bytes),
  with the destination present. `legacy_state_pending()` is False, `migrate_state()` removes it, and
  no `kept-state` item is produced.

### L1 — gateway-settings symlink repair now requires the `.bob-migrated` marker (Low)

- **Where:** `bob/config.py:1343-1344`. 14041ec repaired a missing `aitracker/gateway-settings` link
  unconditionally. 14041ec's CLI migration wrote no marker, so an install migrated then and later
  missing its link no longer gets it back. Old background jobs whose `respawnFlags` name the old path
  then fail.
- **Fix direction:** also repair when the old dir is not a pristine stand-in.
  - **Keep:** a fresh clone gets no link.
- **Way:** treat "no marker but `aitracker/` contains anything besides `__init__.py`, `__main__.py`
  and `__pycache__`" as migrated, or write the marker whenever a run finds an existing
  gateway-settings symlink.
- **Test:** an old dir with an extra file, no marker, `bob/gateway-settings` present and no link → the
  link is recreated. A pristine stand-in → no link.

### L2 — the sweep advises renaming the example-org remote, which is on the KEEP list (Low)

- **Where:** `bob/rename_sweep.py:1090-1126` matches every remote ending in `ai-tracker`. Only
  `personal` is editable; every other remote becomes a user item whose command is
  `git remote set-url example-org …/bob`. The archived example-org repository keeps its name
  (see `_ADVISOR_RE` restore at `:1572`), so following that command breaks the remote.
- **Fix direction / way:** skip URLs containing `example-org/` (put them in the `keep` class), or only
  report remotes named `personal`.
- **Test:** a git config with an example-org remote produces no `git-remote:example-org` user item.

### L3 — the new Setup steps stay "Not checked yet" for good in several setups (Low)

- **Where:** `bob/help_content.py:776-778, 873-875`, `bob/server.py:388, 1954`. The watch runs only
  on darwin. It sits inside the autoinstall thread, so `SCHEDULER_AUTOINSTALL=0` or `SERVICE_WATCH=0`
  disables it, and it never reports in the first 120 s. The `rename` row is absent in the bundle.
  `help_state._health_check` turns a missing row into `unknown`.
- **Fix direction:** have the watch report `not supported`/`off` immediately. Start it from its own
  thread so the scheduler opt-out doesn't silence the server watch.
  - **Keep:** non-local callers still see nothing.
- **Way:** call `health.note_service_watch({...ok: True, state: "off"})` when the watch is skipped, and
  move the loop into its own thread started after `autoinstall_done`.
- **Test:** with `SERVICE_WATCH=0`, the health row is `ok: True` and not optional.

### L4 — the sweep's shell-profile rewrite (`TRACKER_AUTH` → `BOB_AUTH`) defeats the documented gate workaround (Low)

- **Where:** `bob/rename_sweep.py` shell-profile rail. The developer workaround for `make check`
  401s is `unset TRACKER_AUTH OR_KEY_CMD`. Once `~/.zshrc` exports `BOB_AUTH`, that unset no longer
  works and the gate fails about 33 tests. The tests are not hermetic about AUTH.
- **Fix direction:** make the tests independent of the caller's auth env.
  - **Keep:** the sweep's rewrite.
- **Way:** in `tests/__init__.py`, `os.environ.pop("BOB_AUTH", None); os.environ.pop("TRACKER_AUTH", None)`.
- **Test:** `BOB_AUTH=u:p make check` is green.

### L5 — `health.checks()` calls `rs.summary()` unguarded (Low)

- **Where:** `bob/health.py:234-253`. A malformed `rename_sweep.json` (for example a `user_extra`
  entry whose `fix` is not a dict) raises inside `checks()` and gives `/api/health` a 500, which
  takes down every existing Setup row with it.
- **Fix direction / way:** wrap the rename block in `try/except Exception: pass`.
  - **Keep:** the row's content.
- **Test:** write a report file with `user_extra: [{"id": "x", "fix": []}]` → `checks()` still returns
  the other rows.

### L6 — the "merge by hand with `--migrate-state`" line can name `index.db` (Low)

- **Where:** `bob/config.py:1350-1356`. `_move_index_cache` adds `("index.db", "kept (destination exists)")`,
  so the line tells the user to merge a rebuildable cache. The CLI never moves the index (it does not
  pass `include_index`).
- **Fix direction / way:** filter `index.db*` (and locks, M3) out of `kept`.
- **Test:** a destination `index.db` plus a legacy `index.db` → no stderr line mentioning index.db.

### Tests: weakened or edited?

`git diff 14041ec..HEAD --stat -- tests/` touches six files that already existed at 14041ec:
`__init__.py` (+6), `test_health.py` (+44), `test_selfcheck.py` (+35), `test_tindex.py` (1 line), and
`test_bob_update_bridge.py` and `test_rename_sweep*.py`, which are new in this branch.

- **`test_tindex.py:88`:** the mock moved from `time.sleep` to `_WAKE.wait`, with the same two-sweep
  assertion. This is equivalent, not weakened.
- **`test_health.py` and `test_selfcheck.py`:** additions only.
- **`tests/__init__.py`:** redirects `config.MIX_FILE` to a temp file. This is more hermetic and weakens
  no existing assert.
- **Inside the branch (d69606c → HEAD):** the orphaned-bytecode test was rewritten from `migrate_state`
  to the sweep. Its kept-bytecode assertions survive, but they are the ones H2 should turn red.

## 3. Clean fix list

1. **H1:** `schedule._watch_pending`/`_watch_server` skip repair for a plist whose existing
   `WorkingDirectory` is another root ("other install" row). Treat an interpreter mismatch as drift
   only if the old interpreter is gone. From a non-service process, repair the server only when it is
   unloaded and the plist is this root's. Add two `test_service_watch` cases.
2. **H2:** `rename_sweep._c_pyc`: `src = os.path.join(os.path.dirname(d), module + ".py")`, plus skip
   `__init__*`/`__main__*`. Re-run `test_rename_sweep` and `test_bob_update_bridge`, and add a selfcheck
   assertion.
3. **M1:** `health.py:229` `optional=False`, with a health test that a healthy watch row adds no
   banner item.
4. **M2:** base crash-loop on `state`/`runs` growth rather than a stale `last exit code`, and drop
   `has_state` from the drift test. Add two watch tests.
5. **M3:** ignore `*.lock` in `legacy_state_pending`/`_c_kept_state`, and unlink zero-byte legacy
   locks whose destination exists in `migrate_state`. Add a bridge test.
6. **L1:** repair the gateway-settings link for a non-pristine old dir without the marker.
7. **L2:** keep example-org remotes out of the git-remote user items.
8. **L3:** report watch `off`/`unsupported` immediately, and run the watch on its own thread.
9. **L4:** pop `BOB_AUTH`/`TRACKER_AUTH` in `tests/__init__.py`.
10. **L5:** wrap the rename block in `health.checks()`.
11. **L6:** filter `index.db*` and locks out of the "merge by hand" line.

Leave alone (verified preserved): `bob/update.py`, the `run()` order, the bridge's re-register and
`.failed` handling, `autoinstall_once`, tindex cadence, and bundle isolation.
