# bob rename — adversarial implementation review, slice A (code)

Reviewer: opus, read-only. Branch `chore/bob-rename` @ 33e2094 (base `personal/main` 7ba524e).
Method: `git show`/`git diff -M` per file, grep, `sed -n` ranges, plus two static `ast` scans run
with `python3 -I` from the scratchpad. The scans executed no repo code. One looked for `env`
shadowing and top-level name clashes in the flattened bundle and found **none**. The other checked
that every `config.X`/`models.X`/… attribute and every relative import resolves, and found **no
broken symbol**. No tests, gates or bundle were run.

What holds up, checked and not re-litigated below: every pre-rename `TRACKER_*`/`AITRACKER_*` env
read goes through `config.env()` (I checked the base-wide list of 31 names). The one exception is
the legacy `AITRACKER_SERVICE_PID`, see F2. Other confirmed points:
- `_ENV_DENY`/`notify` strip both auth names.
- The plist filter still drops anything matching AUTH|PASS|TOKEN|SECRET|KEY.
- The fence markers, `.ai-tracker.bak` and `TRACKER_LINE_PREFIX` are kept verbatim.
- `is_tracker_line`→`is_bob_line` has no stale caller.
- The BroadcastChannel names agree.
- The bundle has no `env`/`migrate_state` collision, and its `from . import models` inside `main()`
  survives `strip_module` and raises `ImportError`, which the code catches.
- The preflight code imports `bob.*`.
- The conventions LaunchAgents/User-Agent/notify texts match the code.

---

## F1 — HIGH — `_upgrade_created` skips the sha256 "edited since written" guard
`bob/models.py:2554-2605` (lstat check at 2575, no sha check before the write)

- **Repro:** a created wrapper `~/.local/bin/claude-foo` with record `sha256=S`, and the user
  hand-edits the script so its sha is now S'. Run `python3 -m bob --migrate-state`.
  - Actual: the file is overwritten. If `claude-foo.ai-tracker.bak` already exists from an earlier
    Upgrade, no new backup is taken, so the user's edit is lost with no copy. The same thing happens
    on **every** later `--migrate-state` run, because `_upgrade_created` runs unconditionally
    (`cli.py:249`).
  - Expected: refused, like `upgrade_wrapper` (`models.py:2518`): "edited since the tracker wrote
    it; not overwriting".
- **Breaks the conventions:** the model-picker-wrappers exception allows an in-place regenerate
  only "when the record has one, unchanged since its recorded sha256".
- **Fix direction:** apply the same sha guard before writing. A tracker-written file still matches
  its recorded sha, so the legitimate re-bake is unaffected.
  - Must NOT change: the `.ai-tracker.bak` name, the template, or `upgrade_wrapper`.
- **Way:** after the lstat/uid check, add
  `if rec.get("sha256") and rec["sha256"] != _sha256_file(path): raise ModelError("edited since the tracker wrote it; not overwriting — change its key command by hand")`.
  Better: factor the shared guard (regular file, uid, sha, keycmd, port) into one helper that both
  `upgrade_wrapper` and `_upgrade_created` call. That avoids keeping two copies of the policy.
  Optional: skip the write when the rendered bytes equal the file, so repeat runs are no-ops.
- **Test** (`tests/test_bob_rename.py`): create a wrapper through the normal create path into a
  temp bin, append a line to it, then call `_upgrade_created()`.
  - Before the fix (red): the row is ok and the appended line is gone.
  - After the fix: the row has an "edited" error and the file still has the line.
  - Second case: an unedited file is re-baked and its new `@KEYCMD@` names
    `config.CONFIG_FILE`. Today no test covers `_upgrade_created` at all.

## F2 — MEDIUM — the legacy `AITRACKER_SERVICE_PID` is no longer recognised
`bob/cli.py:261` with `bob/schedule.py:340`

- **Repro:** the old `com.aitracker.server` is running. In one of its dashboard terminals (the env
  carries `AITRACKER_SERVICE_PID`), the user does `git pull` and then `make serve`, the flow
  CLAUDE.md teaches.
  - Actual: `in_svc` is False, so `svc_install` runs synchronously.
  - `_remove_legacy_jobs` then boots out `com.aitracker.server`. That is the process tree the
    command is running in (cli.py's own comment: "bootout would kill us").
  - The kill can land before the `com.bob.server` plist is written or bootstrapped, which leaves
    no dashboard service.
  - Expected: the deferred path (`config.SERVICE=True`, rc 3, `svc_spawn_deferred`).
- **Fix direction:** treat the legacy variable as "inside a service" too. The runbook's quiesce
  step hides this, but the code path is real.
- **Way:** `in_svc = bool(config.env("SERVICE_PID") or os.environ.get("AITRACKER_SERVICE_PID"))`.
  When in_svc, make `_remove_legacy_jobs` run in the detached helper rather than inline: pass a
  flag, or let `svc_spawn_deferred` boot out the legacy target before bootstrapping.
- **Test:** with `AITRACKER_SERVICE_PID=1` in the env and `svc_install` stubbed, `main()` with
  `--serve` must set `config.SERVICE` and take the rc-3 path. It is red today.

## F3 — MEDIUM — the port is chosen before the old service is booted out, so the locked port drifts
`bob/cli.py:269-271` and `bob/schedule.py:392` (`svc_baked` reads only `com.bob.server.plist`)

- **Repro:** the old service listens on 8790 (or on its own locked port, say 8795). Run
  `make serve` under bob.
  - Actual: `svc_baked()` returns None, so `port` becomes the next free port (8791, or 8790 when
    the old one locked 8795). Only after that does `svc_install` boot the old service out. The new
    service is installed and **locked** on a different port, and bookmarks and the hook's fallback
    break.
  - Expected: the new service inherits the old plist's `PORT`/`HOST`.
- **Way:** in `svc_baked()`, fall back to the legacy `com.aitracker.server.plist`'s
  `EnvironmentVariables` when the new plist is absent. The port the old service holds then counts
  as "baked", so the busy-port scan is skipped.
  - Must NOT change: the new-plist precedence.
- **Test** (`test_service.py`, temp HOME): write only a legacy plist with PORT=8795, then call
  `svc_baked()`. It should return `(8795, host)`; today it returns None.

## F4 — MEDIUM — the scheduler opt-out is lost and the scheduler is silently auto-installed
`bob/schedule.py:104` (`~/.ai-tracker-sched-optout` became `~/.bob-sched-optout`) and `:251`

- **Repro:** the user ran `make pending-uninstall` before the rename, so `~/.ai-tracker-sched-optout`
  exists. Start bob.
  - Actual: `autoinstall_once` sees no `.bob-sched-optout` and installs `com.bob.pending`, against
    the user's recorded opt-out. That job is the one that can delete worktrees in `safe` mode.
  - Expected: "skipped / opted out".
- **Way:** in `autoinstall_once`, treat either path as the opt-out:
  `os.path.exists(_optout_path()) or os.path.exists(os.path.expanduser("~/.ai-tracker-sched-optout"))`.
  Alternatively, `migrate_state` renames the legacy file. `_set_optout(False)` should also remove
  the legacy file.
- **Test:** temp HOME holding only `.ai-tracker-sched-optout`, then call `autoinstall_once()`.
  Expect `{"action":"skipped","reason":"opted out"}`; today the install is attempted.

## F5 — MEDIUM — `--migrate-state` has no guard against a live tracker, and moves a live SQLite db
`bob/config.py:1185-1222`, `_STATE_FILES` incl. `index.db`, `-wal`, `-shm`

- **Repro:** run the migration while an old (already loaded) `aitracker` process or a bob server
  is still up. The runbook step 1 is the only thing that prevents this.
  - Actual: `index.db`, `-wal` and `-shm` are renamed out from under an open WAL connection. The
    `.lock` files move while another process holds `flock` on their inodes, so the two processes
    lock different files.
  - The old process's next `_save_json` recreates `aitracker/flags.json` and friends, splitting
    state.
  - Its next gateway-settings write is refused, because the dir is now a symlink.
  - Expected: refuse with a clear message.
- **Way:**
  - At the top of `migrate_state`, read `<old>/port` and `<_HERE>/port`. If either names a port
    that `_port_busy` (or a connect to 127.0.0.1) reports as listening, return
    `[("all", "refused: a tracker is still running on :<p>; stop it first")]`.
  - Drop `index.db*` from `_STATE_FILES`. The schema bump (tindex 3, usage 4) rebuilds the cache
    anyway, so moving it buys nothing. Leave the old files, or unlink them only when no listener
    is up.
- **Test:** put a listening socket on a temp port, write it to `<old>/port`, then call
  `migrate_state()`. It should return a refusal and move nothing; today it moves everything.

## F6 — MEDIUM — the re-bake is baked against the pre-move repo path and interpreter
`bob/models.py:2564` (keycmd = `sys.executable` + `config.CONFIG_FILE`), in the runbook order
§3 then §4

- **Repro:** follow the runbook. §3 runs `--migrate-state` from `/…/ai-tracker`, so each wrapper
  bakes `/…/ai-tracker/bob/config.json`. §4 then moves the repo to `/…/bob`.
  - Actual: every re-baked wrapper (and the absolute symlink in F7) depends on the `ai-tracker`
    compat symlink forever. The §3 check `grep 'aitracker/config.json'` passes anyway, so the
    staleness is invisible.
  - Also: a `python3` other than the stable one (a venv, uv cache, or a worktree interpreter,
    which `_svc_refusal` rejects for the service) gets baked into every wrapper.
- **Fix direction:** re-bake after the move.
- **Way:**
  - Option (a), runbook: run `python3 -m bob --migrate-state` again after §4. With F1's guard and
    a "bytes unchanged → skip" check, the second run re-bakes only the paths that changed.
  - Option (b), code: refuse `--migrate-state` from an interpreter that `schedule._svc_refusal`'s
    python check rejects.
  - Add a §11 check: `grep -L "$(pwd)/bob/config.json" ~/.local/bin/claude-*` comes back empty.
- **Test:** `_upgrade_created()` with `config.CONFIG_FILE` patched to `/x/bob/config.json` writes
  a wrapper whose text contains `/x/bob/config.json`, and a second run with unchanged inputs writes
  nothing (mtime unchanged).

## F7 — LOW — the gateway-settings symlink is absolute and is not retried after a partial failure
`bob/config.py:1219`

- **Repro, part 1:** `os.symlink(dst, src)` stores `/…/ai-tracker/bob/gateway-settings`. After §4
  it resolves only through the compat symlink.
- **Repro, part 2:** if `os.replace` succeeds but `os.symlink` raises, the exception escapes. On a
  re-run, `src` no longer exists, so the symlink is never created, and old jobs' `--settings`
  paths go dangling silently.
- **Way:**
  - Use a relative target: `os.symlink(os.path.join(os.pardir, os.path.basename(_HERE), "gateway-settings"), src)`.
  - Add a repair branch: `elif not os.path.lexists(src) and os.path.isdir(dst) and not os.path.islink(dst): os.symlink(rel, src); rows.append(("gateway-settings", "old path symlinked"))`.
    It should run only when `old` exists.
- **Test:** move a temp tree after migration. `os.path.realpath(src)` must still equal the new
  dir, and `os.readlink(src)` must not be absolute. Then delete the symlink, re-run, and the
  symlink comes back.

## F8 — LOW — no-overwrite is check-then-replace, not atomic
`bob/config.py:1204/1210` and `:1215/1218`

- **Repro:** a destination created between `lexists(dst)` and `os.replace` is overwritten. For the
  directory, `os.rename` onto an existing **empty** `bob/gateway-settings` succeeds.
- **Way:**
  - For files, use `os.link(src, dst)` (raises `FileExistsError` atomically, keeps mode and
    inode), then `os.unlink(src)`. Fall back to `os.replace` only on `EXDEV`/`EPERM` after
    re-checking.
  - For the directory, keep the `lexists` check; this matters much less once F5's live guard
    lands.
- **Test:** monkeypatch `os.path.lexists` to return False once for `titles.json` while the dst
  exists. The dst content must survive. Today it is replaced.

## F9 — LOW — `sched_install` also removes the legacy *server* job, and uninstall leaves the legacy jobs
`bob/schedule.py:173`, `:196`, `:368`

- **Repro:**
  - A bob server started in the primary checkout (e.g. a foreground `python -m bob`) reaches
    `autoinstall_once`, then `sched_install`, then `_remove_legacy_jobs`. That boots out and
    deletes `com.aitracker.server` without installing `com.bob.server`, so the dashboard no longer
    starts at login.
  - Conversely, `make service-uninstall`/`pending-uninstall` never touch the legacy plists. Those
    `RunAtLoad`+`KeepAlive` plists then crash-loop `-m aitracker` at the next login.
- **Way:** split `_remove_legacy_jobs(run, labels)`:
  - `sched_install` and `sched_uninstall` pass `(LEGACY_LABEL,)`.
  - `svc_install` and `svc_uninstall` pass `(LEGACY_SVC_LABEL,)`. In `svc_uninstall`, do it before
    the `config.SERVICE` early return, and skip the bootout part when deferred.
- **Test** (temp HOME): with both legacy plists present, `sched_install(run=fake)` removes only
  `com.aitracker.pending.plist`, and `svc_uninstall(run=fake)` removes `com.aitracker.server.plist`.

## F10 — LOW — `_svc_env` now bakes the internal `BOB_SERVICE_PID` into the plist
`bob/schedule.py:289-292`

- **Repro:** run `make service-reinstall` from a dashboard terminal. The env carries
  `BOB_SERVICE_PID=<pid>`, and because the variable now matches the `BOB_` prefix, it is written
  to the 0644 plist as a stale pid. Before the rename it was `AITRACKER_`-prefixed and so excluded.
- **Way:** add `BOB_SERVICE_PID` and `TRACKER_SERVICE_PID` to the exclusion tuple next to
  `*_NO_BROWSER`.
- **Test:** `_svc_env` with `BOB_SERVICE_PID=1` in the env does not contain the key.

## F11 — LOW — the bundle's `--migrate-state` moves the package checkout's state into `dist/`
`bob/config.py:1180-1183` (flattened into `dist/bob.py`, where `_HERE` is `dist/`)

- **Repro:** `make bundle && python3 dist/bob.py --migrate-state` in a checkout that still has
  `aitracker/config.json`.
  - Actual: config.json (the OpenRouter key), mix.json, the gateway-settings dir and the rest move
    into `dist/`, and the package server loses them.
  - Expected: a no-op in the bundle.
- **Way:** at the top of `migrate_state`, return `[]` unless
  `os.path.isfile(os.path.join(_HERE, "__init__.py"))`, the same test `schedule.autoinstall_once`
  uses.
- **Test:** call `migrate_state()` with `_HERE` patched to a temp dir that has no `__init__.py`
  and a sibling `aitracker/` holding a file. It should return `[]` and leave the file in place.

## F12 — LOW — no conventions exception covers `--migrate-state`'s writes
`.claude/rules/conventions.md` (0 hits for "migrat")

- **Gap:** rule 6 allows app-state writes only via `_load_json`/`_save_json`. Nothing sanctions:
  - renaming ~40 files and a dir out of `aitracker/`;
  - creating a symlink;
  - re-baking wrappers outside "a local caller's Upgrade press".
- **Way:** add one exception paragraph naming `config.migrate_state` and `models._upgrade_created`.
  It should state:
  - CLI only;
  - the old dir sibling only;
  - no overwrite, no symlink follow, modes kept;
  - the single relative symlink;
  - the re-bake only of `mix.json.created` wrappers whose sha is unchanged (F1);
  - and that nothing is deleted.
- **Test:** none (doc). Reconcile the text with F1, F5 and F7 once they land.

## F13 — LOW — the Windows legacy task is never removed
`bob/schedule.py:25`, `_remove_legacy_jobs` returns early when not on darwin

- **Repro:** on Windows, `ai-tracker\pending` keeps running a module that no longer exists, every
  day.
- **Way:** in the `win32` branch of `sched_install`, `_sched_run(run, ["schtasks","/Delete","/TN",r"ai-tracker\pending","/F"])`
  (best effort).
- **Test:** on a faked `win32` platform, `sched_install(run=fake)` issues that delete argv.

## F14 — NIT — the pre-commit legacy branch was mangled by the mechanical pass
`hooks/pre-commit:15`

- **Problem:** the `[ -f test_tracker.py ]` branch now runs `python3 bob.py --selfcheck`. The old
  single-file layout's file was `tracker.py`.
- **Fix:** restore `tracker.py`, or delete the dead branch.

## F15 — NIT — inconsistent "empty means unset" semantics
`config.env` treats `BOB_X=""` as a value (tested). The Makefile `${BOB_AUTH:-$TRACKER_AUTH}` and
`drain-notes.py:101` (`or`) treat empty as unset.

- **Effect:** harmless today.
- **Fix:** document it in the `env()` docstring, or make the hook use the same rule.

## F16 — NIT — `.gitignore` lost its un-anchored belt
The base ignored `config.json`, `token` and the rest at any depth. Now only `bob/…` is ignored
(plus `/flags.json` and `/titles.json`). `dist/` is still ignored, so nothing leaks today.

- **Fix:** keep un-anchored `config.json`, `token` and `gateway-settings/` lines as a
  secret-bearing safety net.

---

## Clean fix list

1. **F1:** add the sha256 guard to `_upgrade_created` (ideally a guard shared with
   `upgrade_wrapper`) and skip unchanged bytes; add the two tests.
2. **F2:** `in_svc` also honours `AITRACKER_SERVICE_PID`; the legacy bootout goes through the
   deferred helper when in_svc.
3. **F3:** `svc_baked()` falls back to the legacy server plist's PORT/HOST.
4. **F4:** honour (or migrate) `~/.ai-tracker-sched-optout` in `autoinstall_once`/`_set_optout`.
5. **F5:** `migrate_state` refuses while either port file names a live listener; drop `index.db*`
   from `_STATE_FILES`.
6. **F6:** runbook re-runs `--migrate-state` after the directory move (needs F1 plus the
   no-change skip); add the §11 grep; optionally refuse a temp/worktree interpreter.
7. **F7:** relative symlink target, plus a repair branch when the symlink is missing.
8. **F8:** `os.link`+`unlink` for the per-file no-overwrite.
9. **F9:** split the legacy removal by label, and add it to both uninstall paths.
10. **F10:** exclude `BOB_SERVICE_PID`/`TRACKER_SERVICE_PID` from `_svc_env`.
11. **F11:** `migrate_state` is a no-op without `__init__.py` (bundle).
12. **F12:** add a conventions exception for the migration and the CLI re-bake.
13. **F13:** delete the legacy Windows task in `sched_install`.
14. **F14–F16:** pre-commit legacy branch, `env()` docstring note, un-anchored gitignore belt.
