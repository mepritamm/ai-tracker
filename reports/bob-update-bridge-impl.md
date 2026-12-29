# Bob update bridge — implementation log

Branch `chore/bob-update-bridge`, worktree `.claude/worktrees/bob-update-bridge`, base
`personal/main` = `14041ec`. Plan: `reports/bob-update-bridge-plan.md` (copied here). No push,
per the instruction. No tests, gates, selfcheck, `make serve`, launchctl or live-service calls were
run; only `ast.parse` syntax checks.

## Contract (from the user)

- Approved: automatic state migration at first start; automatic LaunchAgent re-register
  `com.aitracker.server` → `com.bob.server` with rollback; decisions 1–3 as recommended
  (move `index.db` at first start; keep the `aitracker/` stand-in permanently; on a live-old-port
  refusal start anyway and retry every start).
- Also: PWA manifest name `Bob - The Builder` / short_name `Bob` (re-encoded); startup log strings
  `bob/server.py:1820,1822` → `Bob`; grep the whole tree for base64/URL-encoded old-name blobs.
- conventions.md exception text covering the auto-migration and the LaunchAgent re-register.
- Minimal diff, stdlib only. Tests written, not run.

## Changes

**A — alias package (tracked)**
- `aitracker/__init__.py`: imports `bob`, exposes `bob.{cli,config,page,server}` under the
  `aitracker.*` names via `sys.modules`; `aitracker.__version__` is Bob's. No `__path__` shim, no
  finder (one module object per module, so no duplicate globals).
- `aitracker/__main__.py`: `from bob.cli import main; main()` — `--service`, `--pending --if-due`,
  `--migrate-state` all pass through.
- `.gitignore`: `aitracker/*` + the two negations; state, the gateway-settings symlink, the
  `.bob-migrated` marker and `__pycache__` stay ignored.

**B — state migration at first start**
- `bob/config.py`: `_MIGRATED_MARKER`, `legacy_state_pending()` (pure lstats; false for the bundle,
  a missing/symlinked old dir, and for the alias-only dir), `migrate_state(include_index=False)`:
  writes the marker before the first move when legacy state is pending; repairs the
  `gateway-settings` symlink only while the marker exists; `include_index=True` (startup only)
  moves `index.db`, `index.db-wal`, `index.db-shm` all-or-none (absent destinations, old WAL
  absent or empty, regular non-symlink sources). CLI `--migrate-state` keeps leaving the cache.
- `bob/server.py`: `_auto_migrate_state()` after `adopt_inherited`, before `config.json` is applied
  and before bind. Skips under `schedule._under_test()`; defers (logged) while a pre-existing
  `~/.ai-tracker-pending.lock` is flocked by another process (opened read-only, never created);
  logs `bob: state <name> <action>` rows only; runs `models._upgrade_created()` when
  `config.json` or `mix.json` moved. Never raises.
- `bob/server.py`: startup lines now `Starting Bob on http://localhost:…`.

**C — LaunchAgent re-register**
- `bob/schedule.py`: `legacy_service_pending()` (darwin, not test, `config.SERVICE`, legacy plist
  WorkingDirectory realpath == this checkout, no `com.bob.server` plist); `_remove_legacy_jobs(
  ..., backup=False)` renames to `.bob-bak` when asked; `svc_install(..., legacy_backup=False)`;
  `svc_spawn_deferred(reinstall, popen, restore="")` — with `restore` the helper retries the Bob
  bootstrap once, deletes `.bob-bak` on success, else `mv`s it back and bootstraps the legacy
  plist; without `restore` the argv and script are byte-identical to before;
  `reregister_legacy_service()` returns `skipped|reregistered|failed`, never raises.
- `bob/server.py`: `_auto_reregister_service(port, host)` called from `run()` immediately after the
  migration when `service` is True (`config.SERVICE = service` moved up two lines so the guard
  sees it); logs one line. Refusals (worktree, temp python, non-loopback) leave the legacy job
  running through the alias and retry next start.

**Tests** — `tests/test_bob_update_bridge.py` (written, NOT run): frozen old pre-flight against
`git archive HEAD`; alias identity; `runpy` `python -m aitracker --version`; `.gitignore`
`check-ignore --no-index`; migration (marker, alias-only no-op, half-migrated repair, live-port
refusal, legacy-lock defer, key-free stderr, index all-or-none, CLI leaves index); `run()` order
(migration before `apply_overrides`, bind sentinel); re-register (plist contents, `.bob-bak`,
helper argv, skip cases, restore helper with a stub `launchctl` that refuses the Bob bootstrap).

**Docs**
- `.claude/rules/conventions.md`: rule 1 gains the two-alias-files sentence; the state-migration
  exception replaced with the approved automatic-first-start text; LaunchAgents exception amended
  with the approved re-register paragraph.
- `CLAUDE.md` layout line for `aitracker/`; README rename note gains the automatic-update sentence.

**Other fixes**
- `bob/web/index.html` line 12: manifest decoded, `name` = `Bob - The Builder`, `short_name` =
  `Bob`, re-encoded base64 in place (same JSON, key order preserved). Verified decode.
- Full-tree scan for `base64,…` and `%XX` runs containing `ai session tracker`, `ai tracker`,
  `aitracker`, `ai-tracker`: only hit was `dist/bob.py`, a gitignored generated artifact
  (`make bundle` regenerates it from the fixed source); not edited, per the repo rule.

## Deviations from the plan

- `legacy_service_pending()` uses `os.path.lexists(svc_plist_path())` for the "Bob plist exists"
  test (a broken symlink also counts as present), which is the conservative reading.
- `reregister_legacy_service` treats any `svc_install` rc other than 3/2 as `failed`, exactly as
  the plan's rc table; rc 0 cannot occur on the `config.SERVICE` path.
- The `.gitignore` test uses `git check-ignore --no-index`: plain `check-ignore` in this repo's
  worktree reports the negative-pattern alias files with rc 0 (index/untracked-cache behaviour),
  so `--no-index` is what makes the assertion pattern-based and deterministic.

## Not done / not verified

- No test, gate, selfcheck, server, launchctl, bundle, or rehearsal run (explicit instruction).
  The scripted old-version rehearsal in plan §4 was not executed. No commit was pushed.
## Fix round 1 (review reconciliation, 2026-12-29)

Applied the binding `## Reconciliation` from `reports/bob-update-bridge-review.md`. No tests,
gates, selfcheck, server or launchctl were run; only `ast.parse` syntax checks.

- **H1** — `bob/server.py:1807-1810` (`_auto_migrate_state`: `legacy_state_pending()` first, then
  `sys.modules.get("bob.schedule")`, return on None/`_under_test()`) and `bob/server.py:1858-1860`
  (`_auto_reregister_service`: same bundler-safe lookup, `skipped` when absent). No `from .`
  import is left in the bundle.
- **H2** — `tests/test_bob_update_bridge.py:155-160` (`MigrateFixture` patches `config.MIX_FILE`),
  `:363-378` (`test_startup_log_never_contains_the_key` mocks `bob.models._upgrade_created`,
  writes a temp `mix.json` with a `created` record, asserts the real `bob/mix.json` mtime is
  unchanged), `tests/__init__.py:73-78` (hermetic `MIX_FILE`).
- **M1** — `bob/server.py:1832` (`except (OSError, ImportError)` around the legacy-lock probe).
- **M2** — `bob/server.py:1820-1830` (poll the legacy lock every 1 s up to `MIGRATE_LOCK_WAIT`
  = 150 s before deferring) and `bob/config.py:1345-1350` (one loud stderr line naming files left
  in `aitracker/` because `bob/` already has them; the `.bob-fresh` reconcile was rejected).
- **M3** — `bob/schedule.py:35-62` (`_remove_legacy_jobs` returns False when a backup rename
  fails), `:369-383` (`svc_install` deletes `.failed` and aborts before writing the Bob plist
  when the `.bob-bak` rename failed), `:442-447` (helper renames the Bob plist to `.failed`
  before restoring the legacy one), `:485-495` (`legacy_service_pending` honours `.failed`),
  `:518-527` (`reregister_legacy_service` returns `failed` when the legacy plist is still there).
- **L1** — `bob/config.py:1206-1220` (`index.db` is no longer a `legacy_state_pending` trigger).
- **L2** — `bob/server.py:1772-1799` (`_run_state_migration` under the app-owned
  `bob/migrate.lock`, skip when busy; runs unlocked where `fcntl` is unavailable).
- **L3** — `bob/server.py:1869-1873` (no "skipped" line on a normal service start; only a real
  `_svc_refusal` reason prints).
- **L4** — `.claude/rules/conventions.md:16-17` (LaunchAgents and state-migration exception texts
  reworded for `.failed`, the `.bob-bak` abort, `migrate.lock`, the 150 s poll, the loud
  left-behind line and the index-cache trigger).
- **T** — `tests/test_bob_update_bridge.py`: real old config + old env in the pre-flight
  (`:84-99`), M1 no-fcntl case (`:294`), M2 poll/defer/loud-line cases (`:270`, `:310`), L1
  cache-only case (`:340`), L2 migrate-lock case (`:346`), H2 real-`mix.json`-untouched case
  (`:363`), RunOrder service=True (`:418`), M3 `.failed`/abort cases (`:542-586`), L3
  no-legacy-prints-nothing (`:589`), H1 bundle cases (`BundleBridgeTests`, `:596`), and the
  end-to-end `7ba524e` rehearsal (`OldVersionRehearsalTests`, `:657`, `:728`) which skips when
  the commit is absent and stubs every `launchctl` call through a PATH stub.

## Stale-name sweep (2026-12-29)

Pattern: `git grep -nIiE 'aitracker|ai-tracker|ai session tracker|ai tracker|tracker-(push|gap|add-contributor)|com\.aitracker|TRACKER_' -- . ':!reports'`.

- **Hits before: 215. Hits after: 210.** No tests, gates, selfcheck or server were run; the only
  checks were `ast.parse` on the edited Python and the greps quoted here.
- **Renamed (5 files):**
  - `README.md:133` — the model-picker prose no longer quotes the fenced
    `# >>> ai-tracker aliases` marker; it says "the fenced managed-alias block" (the marker
    itself is unchanged in code). The README grep now hits only lines 87 and 89, both inside
    "Upgrading from ai-tracker".
  - `CLAUDE.md:14` — the layout line for the sibling alias package no longer prints the old
    directory name.
  - `.claude/skills/fix-flags/SKILL.md:8` — "in the session tracker" → "in Bob"; the
    old-state-path parenthetical dropped (the fallback itself stays in `resolve.py`).
  - `bob/models.py:2069` — the fence-contract comment says "the original fence markers"; the
    `FENCE_BEGIN`/`FENCE_END` literals are untouched.
  - `pyproject.toml:15` — the deprecated-alias comment says "pre-rename command lines"; the
    `ai-tracker = "bob.cli:main"` alias entry is untouched.
- **Deleted docs: none.** `docs/` had zero hits for the pattern, and no doc there describes a
  feature that no longer exists — the plans/designs (agent map, usage panel, terminal tiers,
  queued notes, search, etc.) all describe shipped or in-flight features. Nothing met the
  DELETE test, so nothing was removed.
- **Encoded blobs:** the `bob/web/index.html` manifest decodes to
  `{"name":"Bob - The Builder","short_name":"Bob",...}`; the apple-touch-icon is image bytes;
  the only other `data:…;base64` is mermaid's runtime iframe template; `docs/screenshot.png`
  has no old-name strings. No old name is carried in an encoded blob.
- **KEEP categories (210 hits):**
  - tests asserting legacy behaviour — **118**
  - migration and legacy code paths (`config.py` migration, `server.py` migration/lock,
    `models.py` legacy gateway-settings path) — **9**
  - legacy plist removal / opt-out (`schedule.py`, `server.py` re-register) — **15**
  - `AITRACKER_SERVICE_PID` — **2**
  - `TRACKER_*` fallback (`config.env()` + docs, service env, Makefile, `_ENV_DENY`,
    `hooks/pre-commit`) — **17**
  - `# >>> ai-tracker aliases` fence markers — **2**
  - `.ai-tracker.bak` names — **8**
  - `util.TRACKER_LINE_PREFIX` and the bytes it emits — **9**
  - `hooks/drain-notes.py` legacy fallbacks — **7**
  - `.claude/skills/fix-flags/resolve.py` fallback — **5**
  - `.gitignore` legacy lines (aitracker + pre-rename skill dirs) — **5**
  - `conventions.md` text describing those legacy paths — **6**
  - README "Upgrading from ai-tracker" section — **3**
  - `aitracker/` stand-in package files — **3**
  - `pyproject.toml` compatibility alias entry — **1**
- **Stale bytecode on Update:** `bob/config.py` `_purge_orphan_pycache(old)` runs at the end of
  a successful `migrate_state()` (startup and the CLI). It deletes only
  `<repo>/aitracker/__pycache__/*.pyc` whose source module no longer exists in `aitracker/`,
  regular files only, never through a symlink (neither a symlinked `__pycache__` nor a
  symlinked `.pyc` is followed), and nothing else. One test was added to
  `tests/test_bob_update_bridge.py` (not run, per the instruction); the state-migration
  exception in `conventions.md` now states exactly this.

## Runtime check + sweep (2026-12-29)

Branch `chore/bob-update-bridge`, on top of `d69606c`. Implements
`reports/bob-runtime-sweep-plan.md` (base plan) plus Amendment 1's A1 (indexer wake),
A2 (log format) and A4 (service watch). The amendment's A3 user-file rewrite class was
**not** implemented: it appeared in the plan file mid-run and conflicts with the user's
binding decision (3) — shell profiles, `~/.claude/CLAUDE.md`, `~/.claude/rules/*.md` and
`.git/config` are read for file:line reports only and never edited — and with the base
plan's rule that user-owned files outside the app are report-only. `skill-link`,
`local-skill-dir`, `claude-md`, `shell-profile` and `git-remote` therefore stay `user`
items with their exact commands; `_safe_rewrite`, the `edit` class and the user-file
exception were not added.

### What landed

- `bob/rename_sweep.py` (new): one read-only CHECK over the exact-path inventory, then a
  SWEEP that acts only on the check's `auto`/`update` items. Classes:
  - **auto**: `pyc` (top-level and `providers/__pycache__`, source-absent only), `husk`
    (empty dirs, bottom-up, with a second pass after pyc removal), `old-index`,
    `legacy-pending`, `legacy-server-dup`, `legacy-server-bak`, `old-logs`, `old-lock`,
    `old-bundle`, `old-tmp`.
  - **update**: `wrapper-keycmd` (re-bakes through `models._upgrade_created()`), `moved-root`
    (`last_terms.json` / `mix.json` `sessions[*].cwd`).
  - **user** (read-only, with exact commands): `kept-state`, `skill-link`,
    `local-skill-dir`, `claude-md`, `shell-profile`, `git-remote`, `launch-json`,
    `uv-tool`, `projects-slug`, `foreign-legacy-plist`, `wrapper-edited`,
    `reregister-failed`.
  - **keep**: alias files, `.bob-migrated`, the `gateway-settings` symlink, the opt-out
    marker, `*.ai-tracker.bak` and `litellm.yaml.ai-tracker.bak`.
- Two phases share one item shape; every auto/update item carries a
  `[dev, ino, size, mtime_ns]` signature that the sweep re-checks before acting. Check
  uses lstat/listdir/readlink and bounded reads only — no subprocess, no socket, no write.
  Sweep re-applies the guards (live-port probes, `sched_status`, `launchctl print`,
  plist/WorkingDirectory checks) and logs one line per action/failure.
- **Bug fixed:** `com.aitracker.pending` is now removed when `com.bob.pending` is already
  installed. `autoinstall_once()` returns `present` without touching the legacy job; the
  sweep's `legacy-pending` classifier finds it and `_remove_legacy_jobs` removes it. The
  A4 watcher also repairs pending drift through the existing `sched_install`.
- **pyc cleanup folded in:** `_purge_orphan_pycache` was removed from `config.migrate_state()`;
  the sweep owns it (same source-absent/regular-file/no-symlink rules, now also covering
  `aitracker/providers/__pycache__`). `migrate_state()` deletes nothing.
- **Gating:** `server.run()` starts the `rename-sweep` thread after bind, next to
  `sched-autoinstall`. It runs only when migration was `none`/`migrated`, the start did not
  re-register the service, `legacy_state_pending()` is false, `BOB_RENAME_SWEEP != 0`, the
  check has auto/update items, and `bob/migrate.lock` is free. It never blocks or fails
  startup/update; failures are one stderr line each.
- **A1 indexer wake:** `bob/tindex.py` gained `_WAKE`/`wake()`; the worker waits on the event
  instead of `time.sleep`, so cadence is unchanged unless woken. `run_at_start` wakes it once
  after an `old-index` removal or a migration that moved `index.db`. The autoinstall thread
  now signals a `done` event after `autoinstall_once()`, so the sweep waits for the install
  decision rather than the watcher's 120 s first sleep.
- **A2 log format:** `bob: rename-sweep <id> <action> <path>`; old-log deletions include
  `(<size> bytes)`; `recent` entries carry `path`.
- **A4 service watch:** `bob/schedule.py` `watch_once()` checks `com.bob.pending` and
  `com.bob.server` (plist shape, WorkingDirectory, log paths, loaded state), repairs only
  through `sched_install`/`svc_install`, never installs a server job that was never
  installed, never calls `svc_spawn_deferred`, never boots out the job it is, and does
  nothing while bridge files (`.bob-bak`, `.failed`, legacy server plist) exist. Rate limited
  to one repair per job per hour and three per 24 h in `bob/service_watch.json` (0600);
  past the limit it reports `repair paused`. `_autoinstall_thread` runs
  `autoinstall_once()` first (unchanged), then watches after 120 s and every
  `SERVICE_WATCH_INTERVAL` (1800 s), with `BOB_SERVICE_WATCH=0` as the kill switch.
- **Setup status:** `health.checks()` gains a `rename` row (only once a check exists) with
  `Cleaned N old-name items; M need your action.` and `fix.kind = "commands"` (each command
  or a Models/Server dialog), and a `service-watch` row. `ext_health.js` renders a Show
  toggle with Copy buttons; `help_state.py` needs no change (it reads health rows).
  `help_content.py` gained `stay-current.rename` and `keep-running.watch`. `/api/health`
  stays local-only.
- **CLI:** `--migrate-state` appends sweep rows; new read-only `--rename-check`.
- **Docs/state:** `.gitignore` gained `bob/rename_sweep.json` and
  `bob/service_watch.json`; README's "Upgrading from ai-tracker" notes the automatic
  cleanup; `conventions.md` gained the stale-name exception, the watcher paragraph and the
  `tindex.wake()` sentence.

### Tests written (not run, per instruction)

`tests/test_rename_sweep.py`, `tests/test_rename_sweep_edit.py`,
`tests/test_service_watch.py`, `tests/test_tindex_wake.py`, plus the retargeted pycache test
in `tests/test_bob_update_bridge.py`, the selfcheck assertion in `tests/test_selfcheck.py`,
the commands-toggle render test in `tests/test_health.py`, and the cadence update in
`tests/test_tindex.py`. All fixtures are temp-dir hermetic; the guards wrap
`os.unlink/remove/rmdir/replace`, `shutil.rmtree`, and `subprocess.run/Popen`, and
`test_rename_sweep_edit.py` / `test_service_watch.py` use temp HOME/roots. No test touches
the real `~/.claude`, `~/Library/LaunchAgents`, `~/Library/Logs`, shell profiles or real
wrappers.

### Verification

No tests, selfcheck, server or gate were run (explicit instruction). Every changed Python
file was `ast.parse`-checked; `bob/schedule.py` was also checked to contain no indented
relative import, so the standalone bundle stays free of `from .` (the watcher is
package-only and `sys.modules.get("bob.schedule")` is None in the bundle).

### Deviations from the plan

- A3's user-file `edit` class is implemented in the follow-up below (it was report-only in
  the first A1/A2/A4 landing).
- `run_at_start` waits on a `threading.Event` set after `autoinstall_once()` rather than
  joining the (now long-lived) sched-autoinstall thread.
- `rename_sweep` uses roots-based port probes instead of
  `config._listening_state_port`, so tests never connect to the real checkout's port.
- `husk` is classified only when empty at check time; a second husk pass in the same
  sweep removes directories emptied by the pyc action.
- The `rename` Setup row is absent until the first check (rather than an `ok: None`
  placeholder), so the existing "healthy setup" health test stays green.

## A3 user-file edits (Amendment 1, 2026-12-29)

User-approved: "link and rename to the new name as well", using the safer forms the main
thread adopted. `CLASSES` is now `("auto", "update", "edit", "user", "keep")`; `check()`
classifies the user-owned items as `edit`, and `sweep()` runs them after the base
categories in the order local-skill copy -> skill link -> CLAUDE.md/rules -> shell profile ->
git remote (network last). A rail that refuses falls back to the report-only `user` item with
its exact command, so the base plan's fallback is unchanged.

- **Shared rails** (`rename_sweep._safe_rewrite`): lstat regular file owned by this user,
  `st_nlink == 1`, never a symlink; bounded 256 KiB read; `transform()` with a count and a
  no-op when bytes are unchanged; `<file>.bob-bak-<timestamp>` created `O_EXCL|O_NOFOLLOW`
  with the original mode and fsynced before the edit; same-directory `.<name>.bob-tmp-<pid>`
  with `fchmod` to the original mode; re-lstat dev/ino/size/mtime before `os.replace`; the
  shell-profile `-n` syntax check runs on the temp before the replace. A failed syntax check
  deletes the temp and the backup and leaves the original bytes in place. One log line per
  edit names path, replacement count and backup, never text.
- **Skills**: `local-skill-dir` copies `tracker-push`/`tracker-add-contributor` into a temp
  dir, replaces only the three `tracker-*` tokens in the copy's `SKILL.md`, reverts the
  `example-org/bob` repo slug to `example-org/ai-tracker`, then renames the temp dir; the
  source is never modified. `skill-link` creates a missing `bob-*` symlink only when its
  target has `SKILL.md`, verifies it resolves, and only then removes the old `tracker-*`
  symlink (which must resolve into this checkout). Existing `bob-*` entries and real
  `tracker-*` directories are never replaced/removed.
- **CLAUDE.md / rules**: only the exact `tracker-gap`/`tracker-push`/`tracker-add-contributor`
  tokens (boundary regex, so `stack-gap` and `tracker-gapless` are untouched); symlinked or
  hard-linked files stay report-only.
- **Shell profiles**: only whole lines matching `^\s*export TRACKER_[A-Z0-9_]+=` for the
  closed set of names `config.env()` reads (`KNOWN_ENV`) are renamed, skipping a name whose
  `BOB_` form is already assigned; unknown names and non-export uses (including
  `echo $TRACKER_...`) are report-only. `zsh -n` for zsh files and `bash -n` for bash/sh
  files runs on the temp before the replace; a failure leaves the original and surfaces the
  manual command. Fish stays report-only.
- **`personal` git remote**: `edit` only for the remote named `personal`; `git ls-remote
  --heads` on the old and new URLs must both succeed and return the same
  `refs/heads/main` sha, at most once per 24 h (`remote_check_at` in
  `bob/rename_sweep.json`, `GIT_TERMINAL_PROMPT=0`, ssh BatchMode, no credential prompt,
  20 s). Only then `git remote set-url personal <new>`; the config is backed up first and
  its mode restored. Any mismatch/failure keeps the report-only item. The example-org remote
  and every other remote are never touched.
- **Setup**: edits count toward `swept.rewritten`, so the health row's "Cleaned N" includes
  them; refused/failed edits are added to `user_extra` (id `<item>:manual`) and appear in
  Setup status with their command. The memory-folder move stays report-only.

Tests added to `tests/test_rename_sweep_edit.py` (fake `HOME`/`USERPROFILE`, fake
`zsh`/`bash`/`git` on `PATH`, hermetic wrappers): link create-then-remove, existing `bob-*`
kept, real `tracker-*` dir kept; copy tokens + `example-org/bob` revert + source
byte-identical; exact tokens, symlinked rule untouched, 0600/0644 backups, second sweep no
new backup, hard-linked file refused, concurrent-change skip; export-only profile rewrite
with the value never logged, duplicate `BOB_` skip, non-export report-only, failing
`zsh -n` leaves bytes and a manual item; `bash -n` path; git-remote mismatched shas -> no
`set-url`, matching -> once, example-org untouched, 24 h rate limit. No tests, selfcheck,
server or gate were run (explicit instruction); changed Python was `ast.parse`-checked only.

## Sweep review fixes (2026-12-29, reconcile items 1-11)

Applied `reports/bob-sweep-reconcile.md` in order, using the A/B findings' Fix direction,
Way and Test. `bob/update.py` is untouched (`git diff 14041ec..HEAD -- bob/update.py` is
empty); the Preserved list was not changed. No tests, selfcheck, gate or server were run;
changed Python was `ast.parse`-checked and imported only.

1. **Watch ownership/repair (A-H1 + B-H1)** — `bob/schedule.py:711` (`_watch_other_root`),
   `:731` (`_watch_interpreter_gone`), `:780` (`_watch_pending`), `:867` (`_watch_server`),
   `:675`/`:845` (fail-closed repair record), `:700` (`runs`/`exit` baseline). Another existing
   checkout's plist is an `other install` row; an existing different interpreter is report-only
   `drift`; a non-service process never boots out a loaded server job; an unwritable repair
   record pauses the repair. Tests: `tests/test_service_watch.py:256`, `:274`, `:286`, `:302`.
2. **B-H2 `_c_pyc`** — `bob/rename_sweep.py:475`: source is looked up beside `__pycache__`,
   and the top cache's `__init__*`/`__main__*` bytecode is skipped. Selfcheck assertion:
   `tests/test_selfcheck.py:1940`.
3. **A-M2 no sweep in a dev checkout** — `bob/rename_sweep.py:2130` (`_sweep_refused`),
   `:2155` (`run_at_start`), `:2206` (`run_cli`): a `.git` file, a `.claude/worktrees/` root or
   a temp root returns after the read-only check/cache. Test:
   `tests/test_rename_sweep.py:1196`.
4. **A-M1 own-port probe dropped** — `bob/rename_sweep.py:1410`: only the legacy package's
   `port` is probed. Test: `tests/test_rename_sweep.py:1179`.
5. **A-M3 cross-profile uses** — `bob/rename_sweep.py:1010`: pass 1 collects non-export
   `TRACKER_*` uses across every profile; a used name is not renamed (unknown names stay out of
   `names`/`command`, A-L2). Tests: `tests/test_rename_sweep_edit.py:476`, `:489`, and the
   corrected fixture at `:424`.
6. **A-M4 reverted edits** — `bob/rename_sweep.py:1882` (`_run_item` records `edited`),
   `:1342` (`check` loads it), `:940` (`_edited_paths` demotes claude-md/shell-profile/git-remote
   to `user`), `:292` (`_backup_bytes` reuses one `.bob-bak-*`, mode `original & 0600`, A-L1).
   Tests: `tests/test_rename_sweep_edit.py:587`, `:599`.
7. **A-M5 stale manual extras** — `bob/rename_sweep.py:1342` (`check`) and `:2052`
   (`summary`) keep an extra only when its base id is in the current items. Test:
   `tests/test_rename_sweep_edit.py:619`.
8. **B-M1 healthy watch row** — `bob/health.py:228`: `optional=False`, so a healthy row adds
   no banner item; a failing row stays required. Test: `tests/test_health.py:100`.
9. **B-M2 crash loop from `runs` growth** — `bob/schedule.py:867` (state/`runs` baseline,
   stale `last exit code` ignored, `has_state` no longer drift). Tests:
   `tests/test_service_watch.py:231`, `:243`, and the updated `:214`.
10. **B-M3 stale locks** — `bob/config.py:1212` (`legacy_state_pending`), `:1302`
    (`migrate_state` unlinks a zero-byte lock whose destination exists; `kept` excludes
    locks/`index.db*`), `bob/rename_sweep.py:836` (`_c_kept_state`) and `:190`
    (`_legacy_pending`). Tests: `tests/test_bob_update_bridge.py:259`, `:294`.
11. **Lows** — A-L1 `bob/rename_sweep.py:292` (`mode & 0600`); A-L2 `:1010` (unknown names
    out of `names`/`command`); A-L3 `.claude/rules/conventions.md` (CLAUDE.md token-only text,
    `rename_sweep.json` contents, bounded wrapper sha at `bob/rename_sweep.py:721`); A-L5
    `:1739`/`:1755`/`:1770` (`personal` for the old ls-remote, append to `core.sshCommand`);
    A-L6 `:263`/`:274`/`:338` (parent-symlink refusal); A-L7 `shlex.quote` in the command
    builders (`bob/rename_sweep.py:542`, `:836`, `:861`, `:920`, `:936`, `:987`, `:1169`,
    `:1217`, `:1230`, `:1252`, `:1830`); A-L8 `:1638` (stale `.bob-tmp` cleanup) +
    `.gitignore`; HOME patching `tests/test_rename_sweep.py:130`; B-L1
    `bob/config.py:1252` (`_legacy_has_extra`) with test `tests/test_bob_update_bridge.py:285`;
    B-L2 `bob/rename_sweep.py:1169` (example-org remote skipped); B-L3 `bob/server.py:387`,
    `:401` (watch on its own thread, immediate `off`/`not supported` row) with test
    `tests/test_health.py:120`; B-L4 `tests/__init__.py:29` (auth env popped); B-L5
    `bob/health.py:256` (rename block guarded) with test `tests/test_health.py:141`; B-L6
    `bob/config.py:1302` (`index.db*`/locks out of the merge-by-hand line) with test
    `tests/test_bob_update_bridge.py:294`.
