# Adversarial review A: rename_sweep, A3 user-file edits, tindex.wake, service watch

Scope: `bob/rename_sweep.py` (and what it calls), the A3 edit class, `tindex.wake()`,
`schedule.watch_once()`, the health/ext_health Setup rows, and the new tests.
Branch `chore/bob-update-bridge`, HEAD `f2eebcb` (commits `8ed8bca`, `f2eebcb`).
Method: read-only. No tests or gates run. One scratch experiment (outside the repo) showed that
`bash -n` with `BASH_ENV` set and `zsh -n` with a `ZDOTDIR/.zshenv` run neither startup file, so
the `-n` rail cannot run user code. That was not counted as a finding.

Counts: **High 1 · Medium 5 · Low 8**.

---

## H1. The service watch boots out and rewrites a healthy, loaded service from any foreground server

- **Where:** `bob/schedule.py:801-803` sets drift when `ProgramArguments != [sys.executable, …]`
  or `WorkingDirectory != _root()`. Then `:853` (loaded + drift + not in-service) calls
  `_watch_server_install` → `svc_install(port, host)`, which with `config.SERVICE` False runs
  `launchctl bootout com.bob.server` + `bootstrap` (`schedule.py` svc_install tail). The pending
  job has the same problem: `:737-739` → `:756` `sched_install`.
- **Repro 1 (another interpreter):** the service was installed with `/opt/homebrew/bin/python3`.
  The user starts `/usr/bin/python3 -m bob --port 8799` (or `.venv/bin/python -m bob`; a repo
  `.venv` is not refused by `_svc_refusal`, only `/.cache/uv/` and temp dirs are) from the
  primary checkout. After 120 s, `watch_once` sees a loaded job whose argv differs. **Actual:**
  it rewrites the plist to the foreground's interpreter and boots out the live service. That kills
  every dashboard terminal the service hosts, and the service now runs on an interpreter the user
  never chose (it breaks if that venv is deleted). **Expected:** report the drift and leave a
  healthy loaded service alone.
- **Repro 2 (another clone):** a second, non-worktree clone (or a copy at another path) runs a
  foreground server. Its `_root()` differs from the plist's `WorkingDirectory`. **Actual:** it
  hijacks `com.bob.server` and `com.bob.pending` to itself. If that clone's own watch later sees
  the first clone, the two take turns, up to 3 times a day each, because each checkout keeps its own
  `service_watch.json`. **Expected:** "A legacy plist for another checkout is never touched" is the
  rule for the sweep. The watch needs the same rule.
- **Repro 3 (fail-open rate limit):** `_watch_update` (`:609`) swallows write errors. If
  `service_watch.json` cannot be written (disk full, read-only checkout), `_watch_repair_gate`
  sees no history, so the bootout and reinstall repeat every 1800 s with no limit.
- **Fix direction:** a process that is not the job must never boot out a **loaded** job because of
  drift. Allowed: (a) in-service, rewrite the plist only (as now); (b) unloaded and nothing
  answering on the baked port, bootstrap (as now). Repair a loaded job's WD drift only when the
  plist's `WorkingDirectory` no longer exists (the legitimate case: the checkout directory was
  renamed). Repair its argv drift only when `ProgramArguments[0]` is missing or not executable.
  Otherwise return a report-only row such as "service belongs to <WD> / runs <python>; run make
  service-reinstall here to take it over". Treat a failed repair-record write as "paused".
  **Must NOT change:** the in-service plist-only path, the bridge early-return, the
  never-install-without-a-plist rule, or the port-busy check.
- **Way:** in `_watch_server`, before line 853, add
  `if loaded and not (config.SERVICE and XPC == SVC_LABEL): if os.path.isdir(plist WD) and os.access(argv[0], X_OK): return _watch_row(False, "drift", …)`.
  Do the same in `_watch_pending` before `:754`. Make `_watch_record_repair` return a bool and
  skip the install when it returns False. Update the conventions watch exception text to match.
- **Test (red now):** in `test_service_watch.py`, write a server plist with
  `WorkingDirectory="/other/existing/dir"` (a temp dir) and an existing argv[0]. Stub
  `launchctl print` with rc 0 and `state = running`, and keep `config.SERVICE` False. Assert
  `svc_install` is not called and the row is not ok. Add a second case with a different existing
  interpreter path, and a third where `store._update_json` raises: assert no install on two
  consecutive `watch_once` calls.

## M1. Old-index removal (and its `tindex.wake`) can never happen at server start

- **Where:** `bob/rename_sweep.py:1318` refuses when `roots.pkg/port` names a live listener.
  `server.py:1934` `publish_endpoint(actual)` writes `bob/port` before `:1964` starts the
  `rename-sweep` thread.
- **Repro:** start Bob with `aitracker/index.db*` left over and `bob/index.db` present. **Actual:**
  every start logs `old-index:… kept (live)`, because the port it probes is this process's own
  listener. The 2× cache stays forever, `counts.auto` never drops, and the A1 wake after removal is
  dead code. It also fails from `--migrate-state` while the service runs. **Expected:** the old
  cache is removed on the first clean start. The tests pass only because no fixture writes
  `bob/port` (`tests/test_rename_sweep.py:563-605` patch `_port_file_live` or omit it).
- **Fix direction:** a live `bob/port` is a Bob process, and Bob never opens `aitracker/index.db`.
  Keep only the legacy `aitracker/port` probe. **Must NOT change:** the WAL-empty,
  `_legacy_pending` and `bob/index.db`-exists guards.
- **Way:** drop the `roots.pkg` clause at `:1317-1318`. If you want belt and braces, skip it only
  when the port equals the bound port (pass `actual` into `run_at_start`). Update the stale-name
  exception text ("neither package's `port` file" → "the legacy package's `port` file").
- **Test (red now):** open a listening socket on `127.0.0.1:0`, write its port to
  `roots.pkg/port`, run check+sweep, and assert the three old index files are gone.

## M2. The sweep (A3 user-file edits and the git-remote network call) runs from linked worktrees and dev servers

- **Where:** `default_roots()` (`rename_sweep.py:89-125`) refuses only the bundle and
  `_under_test()`. `run_at_start` (`:2004`) has no linked-worktree check. `aitracker/__init__.py`
  is tracked (`git ls-files aitracker`), so `_repo_item_ok` is true in every worktree.
- **Repro:** `python3 -m bob --port 8799` (or `make serve`, which is foreground in a worktree) in
  `.claude/worktrees/<any>`. **Actual:** that branch's code, reviewed or not, rewrites the real
  `~/.claude/CLAUDE.md`, `~/.claude/rules/*.md` and `~/.zshrc`. It also runs `git ls-remote`
  against the shared common `.git/config` and may run `set-url personal` for the primary checkout.
  Several parallel worktree servers each hold their own `bob/migrate.lock`, so nothing serialises
  them. **Expected:** the same rule as the watch (`_svc_refusal`: "never in a linked worktree").
  A dev server may check, but must not sweep user files.
- **Fix direction:** in `run_at_start` and `run_cli` (non-check), return after `check()`/`_cache`
  when `schedule._is_linked_worktree()` is true, the root contains `/.claude/worktrees/`, or
  `schedule._is_temp(root)` is true. **Must NOT change:** the read-only check and the Setup row
  in a worktree.
- **Way:** add `if _sweep_refused(roots): return` after `_cache(rep, roots)` (`:2018`), with
  `_sweep_refused` testing `os.path.isfile(os.path.join(roots.repo, ".git"))` or the worktrees
  segment in `roots.repo`. Add "never in a linked worktree" to both conventions exceptions.
- **Test (red now):** build Roots whose repo has a `.git` **file**, give it an editable
  `.zshrc`/`CLAUDE.md` fixture, patch `default_roots`, call `run_at_start()`, and assert the
  files' bytes are unchanged and `sweep` was not called.

## M3. The shell-profile rename changes meaning when the same file still references the old name

- **Where:** `_c_shell_profile` (`rename_sweep.py:956-1038`) collects non-export uses into
  `other_names` (`:991`) but still emits the edit item for the same names. `_a_shell_profile`
  renames the export. `tests/test_rename_sweep_edit.py:432/454` asserts this outcome.
- **Repro:** `.zshrc`: `export TRACKER_AUTH=s3cret` plus
  `alias bobapi='curl -H "Authorization: Bearer $TRACKER_AUTH" …'`. **Actual:** the export
  becomes `BOB_AUTH`, the alias now expands an empty `$TRACKER_AUTH`, and `zsh -n` still passes.
  The same break crosses files: `.zprofile` exports and `.zshrc` uses. Bob gains nothing from the
  rename, because `config.env()` already falls back to `TRACKER_*` (`config.py:19-29`).
  **Expected:** no edit while any reference to that name remains.
- **Fix direction:** gather `TRACKER_<NAME>` uses across **all** `_PROFILE_FILES` first. Drop a
  name from `export_names` (so it gets a user item with its command) when any non-export use of
  it exists in any profile. **Must NOT change:** the export-only line rewrite, the `BOB_`-already
  skip, or the `-n` rail.
- **Way:** two-pass `_c_shell_profile`: pass 1 builds `used = {name: [(file, line)]}` from
  `_ENV_USE_RE` on non-export lines; pass 2 sets `export_names -= used.keys()`.
- **Test (red now):** fix the existing `test_shell_profile_exports_only_and_syntax_failure`
  fixture (it has `echo $TRACKER_AUTH`): assert `AUTH` is **not** edited and a user item lists
  line 6. Add a cross-file case.

## M4. An edit the user reverted is redone on every start, and each redo leaves another secret-bearing backup

- **Where:** `_safe_rewrite` / `_backup_bytes` (`rename_sweep.py:276-407`). Nothing records that a
  file was already edited once.
- **Repro:** the sweep edits `~/.zshrc`. The user restores it, or chezmoi/yadm re-applies the
  managed real file. **Actual:** the next start (KeepAlive restart, Update) rewrites it again and
  adds another `~/.zshrc.bob-bak-<ts>` with the token inside. This repeats without limit.
  **Expected:** a user's revert wins, and backups stay bounded.
- **Fix direction:** store `edited: {path: post-edit sig}` in `rename_sweep.json`. When a later
  check finds tokens in a path already in `edited`, classify it `user` ("you reverted this; run the
  command if you want it") and never edit it again. **Must NOT change:** the first-time edit path.
- **Way:** in `_run_item`, record `edited[path]` on an `edited` action. In the `_c_claude_md`,
  `_c_shell_profile` and `_c_git_remote` classifiers, demote to `user` when the path is in
  `edited`. Keep at most one backup per path: skip the backup when a `.bob-bak-*` sibling already
  exists, since that sibling holds the pre-edit bytes.
- **Test (red now):** sweep an editable `.zshrc`, write the original bytes back, then run check
  and sweep again. Assert the file still holds the original bytes and exactly one `.bob-bak-*`
  exists.

## M5. A manual fallback is never pruned, so a fixed item nags in Setup forever

- **Where:** `check()` re-appends every `swept.user_extra` (`rename_sweep.py:1279-1282`).
  `user_extra` entries are removed only inside `_run_item` for the same iid
  (`:1806-1808`, `:1817-1819`), and the `:manual` ids never equal an iid. `sweep()` prunes
  `failed` by `present`, but not `user_extra`.
- **Repro:** git-remote gets refused, which adds `git-remote:personal:manual`. The user then runs
  `git remote set-url` by hand. **Actual:** the base item disappears from the check, `_run_item`
  never runs for it, and the extra stays. If there are no other auto items, `run_at_start` returns
  before the sweep and nothing ever prunes it. Setup shows "1 need your action" permanently. The
  same holds for `wrapper-edited:*` extras and the `_fallback_item` auto fallbacks.
  **Expected:** an extra disappears once its base condition is gone.
- **Fix direction:** in `check()`, keep an extra only when its base id (the id with any `:manual`
  removed) is among the current items. **Must NOT change:** the FAIL_LIMIT fallback for an auto
  item that still exists.
- **Way:** in the merge loop:
  `base = extra["id"][:-7] if extra["id"].endswith(":manual") else extra["id"]; if base not in {it["id"] for it in items}: continue`.
- **Test (red now):** write `rename_sweep.json` with a `git-remote:personal:manual` extra and a
  git config whose personal URL is already `bob`. Assert `summary()`/`check()` lists no action.

---

## Low

**L1. Backups keep the original mode, sit beside the original, and have no cap.** `:281-284`
creates `~/.zshrc.bob-bak-<ts>` and `.git/config.bob-bak-<ts>` with the original bits, typically
0644, holding tokens. The test only covers a 0600 original (`test_rename_sweep_edit.py:459,570`).
*Fix:* create with `mode & 0o600` (never wider than the original, never group/other); together
with M4, at most one backup per file. Update the A3 exception text ("the original's permission
bits"). *Test:* a 0644 profile → a 0600 backup.

**L2. The report-only profile command renames env names Bob never reads, and the check stores
names outside the closed set.** `:989-991` adds every `TRACKER_<X>` to `other_names`, and
`_profile_report_command` (`:942-953`) builds
`perl -pi … s/\bTRACKER_(X)\b/BOB_$1/g`. That rewrites, for example, another tool's
`export TRACKER_API_KEY=` if the user copies the command. It also contradicts the check
exception's "closed set of TRACKER_* key names". *Fix:* keep `other_names & KNOWN_ENV` for the
command. List unknown names only as a count, or by line number, with a `grep` command.
*Test:* `export TRACKER_CUSTOM=x` → no `CUSTOM` in any item's `names`/`command`.

**L3. The exception text does not match the code.** (a) A3 promises CLAUDE.md "the exact old
checkout path" replacement; `_a_claude_md` (`:1593-1606`) replaces only the tokens. (b) The
stale-name exception says `rename_sweep.json` holds "counts and item ids only", but it holds
`recent[].path`, and full `user_extra` items with title, command and line numbers. (c) The check
calls `models._check_created_bin` → `_sha256_file`, an unbounded read outside the 2 MiB budget.
*Fix:* correct the texts, or implement the path replacement. Use `_read` with the budget for the
sha, or note that it is exempt.

**L4. Crash-loop is a false positive from a historical exit code.** `schedule.py:814` counts every
check while `last exit code` ≠ 0, but that is the *previous* instance's code. One old crash
followed by a healthy KeepAlive restart turns the row red at the second check, and the early return
also suppresses drift repair. *Fix:* parse `runs = N` and count a crash only when `runs` grew since
the last check (persist `runs` beside `crash`). *Test:* two checks with the same
`runs`/`last exit code = 1` and `state = running` → ok.

**L5. Git remote details.** `_ls_remote_main(roots, url)` (`:1646`) puts the raw URL, including
any `user:token@`, in argv, which `ps` shows for up to 20 s. Use the remote name `personal` for the
old side. `git remote set-url personal <new>` changes only the first `url`, so `pushurl` and extra
`url` lines keep `ai-tracker` (harmless while GitHub redirects). Also, `GIT_SSH_COMMAND=ssh -o
BatchMode=yes` overrides a user's `core.sshCommand`, which makes a refusal likely for
key-per-account setups. The refusal is safe; the user just gets a manual item. *Fix:* pass
`personal` for the old ls-remote. Append `-o BatchMode=yes` to an existing
`core.sshCommand` instead of replacing it.

**L6. "Never through a symlink" checks only the leaf.** `_safe_target`/`_safe_rewrite` lstat the
file, but `~/.claude` or `~/.claude/rules` may be a symlink into a dotfiles repo, so the edit and
backup land there. *Fix:* require `os.path.realpath(dirname(path)) == dirname(path)` (after
`realpath(home)`), else `user`.

**L7. Copy-paste commands use `'%s'` quoting.** For example `:882`, `:1724`, `_foreign_plist`,
`_claude_md_command`. A home path containing `'` produces a broken `rm -rf '…'`. *Fix:*
`shlex.quote` every interpolated path and URL.

**L8. The local-skill copy can leave a temp dir that blocks it forever.** A crash between
`copytree` and `os.rename` (`:1556-1590`) leaves `<repo>/.claude/skills/bob-push.bob-tmp`. Every
later run returns `refused` at `:1555`, and that name is not gitignored (`.gitignore:54-58`), so
`git add -A` can sweep it in. *Fix:* if the tmp is ours (owned, older than 1 h), `rmtree` it before
retrying, and add `.claude/skills/*.bob-tmp/` to `.gitignore`.

---

## Checked and found sound

- The check is read-only: no subprocess, no socket. `ls-remote` happens only in `_a_git_remote`.
  `_port_file_live` is used only by sweep actions.
- The sig re-lstat before each action is in `_run_item`. pyc/log unlinks remove a symlink itself,
  never its target. Dirs are removed only by `rmtree` when `avoids_symlink_attacks` holds.
- `/tmp` items require uid ownership and are at least 1 h old. The 7-day log grace is mtime-based
  and correct, and the legacy-plist guard is re-checked in the action.
- Foreign legacy plists are user-only. `XPC_SERVICE_NAME` blocks self-bootout of the legacy server.
- Token regex: `tracker-gap-for-capability-gaps.md` and `my-tracker-push-notes` are not matched.
  Symlinked and hard-linked CLAUDE.md, rules and profiles are refused (`nlink==1`, lstat).
- Privacy: log lines and Setup carry paths, line numbers, key names and backup basenames only. The
  git command uses the userinfo-stripped URL. ext_health renders through `textContent`.
  `/api/health` is local-only.
- `tindex.wake()`: a wake sent during a sweep is not lost (the Event stays set). It is a no-op
  before `start()`.
- Hermeticity: `test_rename_sweep_edit.py` and `test_service_watch.py` patch HOME. git and zsh are
  fakes on PATH, and the unlink/replace/rmtree/subprocess guards confine paths to the temp tree.
  `test_rename_sweep.py` does not patch HOME. Its Roots are temp and launchctl is blocked, but
  `os.symlink`, `os.open(O_CREAT)` and `copytree` are not guarded. Add HOME patching there too
  (cheap insurance).

## Clean fix list (apply in this order)

1. **H1** `schedule._watch_server`/`_watch_pending`: report-only for a loaded job from a non-service
   process unless its WD/interpreter is gone; fail closed when the repair record can't be written.
   Three tests. Update the watch exception text.
2. **M2** `rename_sweep.run_at_start`/`run_cli`: no sweep in a linked worktree, a
   `.claude/worktrees/` root or a temp root. Test. Exception text.
3. **M1** drop the `roots.pkg/port` probe in `_a_old_index`. Test with a live own-port listener.
   Exception text.
4. **M3** cross-profile use scan; no export rename while a use remains. Fix the existing test
   fixture's expectation.
5. **M4** record edited paths; a reverted edit → `user`; one backup per path. Test.
6. **M5** prune `user_extra` whose base id is absent from the current check. Test.
7. **L1** backups `mode & 0o600`. **L2** closed-set names only in commands and items.
   **L7** `shlex.quote`. **L8** stale `.bob-tmp` cleanup + gitignore. **L6** parent-symlink
   refusal. **L5** remote name for the old ls-remote. **L4** `runs`-based crash detection.
   **L3** exception-text corrections. Add HOME patching to `test_rename_sweep.py` setUp.
