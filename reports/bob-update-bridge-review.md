# Bob update bridge: adversarial review

Reviewed: branch `chore/bob-update-bridge`, commit `1620eb5` on `personal/main` `14041ec`, against the
old app at `7ba524e` (`aitracker/update.py`, `schedule.py`, `cli.py`, `server.py`, `.gitignore`).
Read-only; no tests, gates or servers run. Static checks only (`ast` walks, base64 decode).

Counts: **High 2 · Medium 3 · Low 4** (plus test gaps, listed under T).

## What holds up (checked, no finding)

- **Old pre-flight on the new tree.** The old `_PREFLIGHT_CODE` (`7ba524e:aitracker/update.py:194-198`)
  runs `python -I -c` with `sys.path[0] = <archive>`, imports `aitracker.server, aitracker.cli`, takes
  `config, page` from `aitracker`, calls `config.apply_overrides(<old aitracker/config.json>)`,
  `page.build_page()`, prints `aitracker.__version__`. `aitracker/__init__.py` imports
  `bob.{__version__,cli,config,page,server}` and puts the four modules in `sys.modules` under the
  `aitracker.*` names, so `import aitracker.server` resolves from `sys.modules` and `from aitracker
  import config, page` finds the attributes. `-I` keeps the real checkout off `sys.path`.
  `bob.config.apply_overrides` only runs resolvers and ignores unknown keys (`bob/config.py:895`).
  The archive contains the two tracked alias files. OK.
- **Old restart.** `restart_in_place` execs `sys.orig_argv` (or `[python, -m, aitracker, *argv[1:]]`)
  with `PORT` and `TRACKER_NO_BROWSER=1`. `python -m aitracker` runs `aitracker/__main__.py` →
  `bob.cli.main()`. `--service`, `--pending --if-due` and `--migrate-state` pass through;
  `TRACKER_NO_BROWSER` is covered by `config.env()`'s legacy fallback; `AITRACKER_SERVICE_PID` is
  handled in `cli.py`. The old listening socket is non-inheritable, so it closes at exec and the
  migration's port guard sees a free port when the old process is the caller. OK.
- **ff-merge vs untracked state.** The target tree tracks only `aitracker/__init__.py` and
  `__main__.py` under `aitracker/`, and both are already tracked at `7ba524e` (modified, not added),
  so no untracked file sits in the way. `aitracker/*` plus the two negations works (`aitracker/*`
  matches entries, not the dir, so negation applies). Stale `aitracker/__pycache__/*.pyc` is
  harmless: Python never imports a sourceless pyc from `__pycache__`, and `__init__`'s pyc is
  revalidated by source mtime/size.
- **Run order.** No module-level code in `bob/` reads `config.json`, `mix.json` or `index.db`, and no
  module starts a thread at import (ast walk). `_auto_migrate_state()` runs after `adopt_inherited`,
  before `apply_overrides(_load_json(CONFIG_FILE))` (`bob/server.py:1852`) and before `bind`
  (`:1855`). `bob.models` is loaded by then (server's term-module loop imports `term_vt`, which
  imports `models`) except on Windows, where wrappers don't apply.
- **Migration safety.** Per-file `os.replace` keeps modes (config.json stays 0600, gateway-settings
  dir modes kept); symlink sources are skipped; destinations are never overwritten; a crash
  mid-loop resumes on the next start (each move is atomic). Marker is written only when state is
  pending, so fresh clones (alias files only) never get it or the symlink. Logged rows are names and
  actions only. `_upgrade_created` goes through `_check_created_bin` (lstat, regular, own uid,
  sha256 when recorded).
- **Plist.** `_svc_env` drops `*AUTH|PASS|TOKEN|SECRET|KEY*`, `*NO_BROWSER`, `*SERVICE_PID`; argv is
  `[python, -m, bob, --service]`. Re-register is darwin-only; Linux/Windows skip it. The new
  process waits `SVC_GRACE` (3 s) before binding, so the helper's `sleep 1; bootout` kills it
  before it binds: no port clash. Booting out a job stops KeepAlive, so no respawn loop on success.
- **uv installs.** `pyproject.toml` packages only `bob`; an installed old tool can't use in-app
  Update (`update_kind() == "package"`). Unaffected.
- **PWA manifest.** Decodes to valid JSON; `name` = `Bob - The Builder`, `short_name` = `Bob`; key
  order and every other field (icons included) identical to `14041ec`.
- **Startup strings.** `bob/server.py:1886,1888` now say `Starting Bob on …`; no test asserts the
  old text.

---

## H1 (High): the bundle breaks: in-function `from . import schedule`

`bob/server.py:1774` and `:1815`.

- **Repro.** `scripts/bundle.py` `strip_module` drops only *top-level* `import`/`from` lines
  (`^(import |from )`). The two new indented `from . import schedule` lines survive into
  `dist/bob.py`. (1) `tests/test_integration.py:1972` `assertNotIn("from .", src)` goes red, so
  `make check` is red. (2) At runtime, every start of `dist/bob.py` raises `ImportError: attempted
  relative import with no known parent package` inside `_auto_migrate_state`, caught, and prints
  `bob: state migration failed: ImportError: …` on every start. Expected: the bundle has no
  relative import and prints nothing.
- **Fix direction.** Remove the relative-import text from both functions. Keep the patchable
  `schedule._under_test` lookup (the tests patch the module attribute). Don't touch the bundler.
- **Way.** In `_auto_migrate_state`, check `config.legacy_state_pending()` first (it is already
  False in the bundle), then `schedule = sys.modules.get("bob.schedule")` (the module server
  already imports at line 23; same "bundler-safe lookup" style as `bob.models`/`bob.tindex`), and
  return if it is `None` or `schedule._under_test()`. In `_auto_reregister_service`, use the same
  `sys.modules.get("bob.schedule")` and return `skipped` when it is `None`.
- **Test.** The existing `test_bundle_is_syntactically_valid_and_self_contained` is the red test.
  Add one that runs `dist/bob.py --version` from a temp copy, plus a short `run()`-stub, and asserts
  stderr has no `state migration failed`.

## H2 (High): a test rewrites the developer's real wrappers

`tests/test_bob_update_bridge.py:226-234` (`test_startup_log_never_contains_the_key`).

- **Repro.** The test patches `config._HERE` and `config.CONFIG_FILE` but not `config.MIX_FILE`,
  which was computed at import (`bob/config.py:119`) and names the checkout's real `bob/mix.json`.
  Moving `config.json` triggers `bob.models._upgrade_created()` (real, not mocked;
  `bob/server.py:1797-1804`). `gateway.or_key_cmd()` reads the patched temp config, which holds the
  valid-format key `sk-or-test-0123456789abcdef` (27 safe chars passes `_v_or_key`), so the key
  command is non-empty. Every wrapper in the real `mix.json.created` whose sha256 still matches is
  re-baked with a `@KEYCMD@` that names the temp `config.json` (deleted at teardown). The real
  `mix.json` also gets new sha256/`upgraded_at` values, and `<bin>.ai-tracker.bak` is written. Run
  in the primary checkout (any `make check` there, including the commit hook), this breaks
  `claude-mix`-style wrappers launched outside the tracker. Expected: the test touches only temp
  paths.
- **Fix direction.** Isolate the test. Don't change `_upgrade_created`.
- **Way.** Add `mock.patch("bob.models._upgrade_created", lambda: [])` (as `RunOrderTests` already
  does). Better: also add `mock.patch.object(config, "MIX_FILE", <tmp>/mix.json)` to
  `MigrateFixture.setUp`, so no fixture test can reach the real file. Optionally, belt and braces:
  `tests/__init__.py` repoints `_config.MIX_FILE` to a temp file the way it already does for
  `CONFIG_FILE` (line 71).
- **Test.** In that test, write a temp `mix.json` with one `created` record that points at a temp
  wrapper, and assert the real `MIX_FILE`'s mtime is unchanged (red before: the real file is
  rewritten when it has records).

## M1 (Medium): Windows never migrates (`import fcntl` escapes the `except OSError`)

`bob/server.py:1782-1792`.

- **Repro.** On Windows, the old pending worker locked `~/.ai-tracker-pending.lock` with `msvcrt`,
  so the file exists after any scan. `os.path.exists(lock)` is True. `import fcntl` raises
  `ModuleNotFoundError`, which is not an `OSError`, so it skips the inner `except OSError: pass`
  and lands in the outer `except Exception`: `bob: state migration failed: ModuleNotFoundError …`
  on every start. Windows users (whose path is `git pull` + restart, since in-app Update is refused
  there) start with empty state, and Bob then creates `bob/seen.json`, `last_terms.json` and so on,
  which feeds M2's permanent split. Expected: the migration runs on Windows.
- **Fix direction.** Make the legacy-lock probe best-effort per platform. Keep the read-only,
  never-create rule.
- **Way.** `except (OSError, ImportError): pass` around the probe. Or branch on `os.name == "nt"`
  and use `msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)`/`LK_UNLCK` as old `pending._pending_lock`
  did (that needs a handle opened `r+`, which is still never-create). The minimal fix is to catch
  `ImportError` and proceed.
- **Test.** `mock.patch.dict(sys.modules, {"fcntl": None})` (import raises `ImportError`), create
  the lock file under a temp HOME, call `server._auto_migrate_state()`, assert
  `bob/flags.json` moved (red before).

## M2 (Medium): a deferred or refused first start strands old state for good

`bob/server.py:1784-1789` (defer), `bob/config.py:1301-1318` (`kept (destination exists)`).

- **Repro.** Decision 3 (start anyway) and the legacy-lock defer both let Bob serve with an empty
  `bob/`. Bob then writes, with no user action, `bob/port`, `seen.json` (list read),
  `last_terms.json` (recorder tick), `title_sync.json`, `pending.json`/`pending.log` (worker) and
  `*.lock`. If the user re-enters the OpenRouter key, it also writes `bob/config.json`. At the
  next start the migration finds those destinations and logs `kept (destination exists)` for
  each. The old `config.json`, seen markers, last terminals and title sync stay in `aitracker/`
  forever, and `legacy_state_pending()` stays True, so this repeats every start. Triggers: an
  old-image pending scan running when the update lands (the `com.aitracker.pending` job started
  before the merge), or a second old tracker process alive (a `make tunnel` instance, or a
  foreground server next to the service). Expected: the deferred start doesn't turn into a
  permanent half-migration.
- **Fix direction.** Cut the window, and make the later run reconcile only files Bob regenerates
  on its own. Never overwrite a user-authored file without a backup. Keep "start anyway".
- **Way.** (1) In `_auto_migrate_state`, poll the legacy lock instead of deferring at once: retry
  `LOCK_NB` every 1 s for up to ~150 s (the old scan's own bound, `GH_BUDGET_S` 120 + slack), and
  only then defer. (2) On any defer or refusal, write `aitracker/.bob-deferred` holding the
  timestamp. On a later run, for the auto-created set only (`port`, `seen.json`, `last_terms.json`,
  `title_sync.json`, `pending.json`, `pending.log`, `drain.log` and every `*.lock`), where the
  destination exists and its mtime is ≥ that timestamp, `os.replace(dst, dst + ".bob-fresh")`
  first, then move the old file in. For every other file, keep `kept (destination exists)`, but
  log it at warning level, naming `--migrate-state`'s manual merge. Extend the conventions.md
  exception text with the `.bob-fresh` rename if (2) lands.
- **Test.** Hold the legacy lock in a thread that releases it after 2 s; assert
  `_auto_migrate_state()` moves the state (red before: deferred). Then: defer (lock held past the
  bound), create `bob/seen.json`, release, run again; assert the old `seen.json` is in `bob/` and
  the fresh one is `seen.json.bob-fresh` (red before: kept).

## M3 (Medium): a failed re-register leaves both plists, and both load at next login

`bob/schedule.py:421-426` (helper), `:470` (guard), `:52-57` (rename swallowed).

- **Repro.** (a) The helper's failure branch restores `com.aitracker.server.plist` and bootstraps
  it, but leaves the unbootstrapped `com.bob.server.plist` on disk. At the next login launchd loads
  both. Two KeepAlive services run Bob: one blocks in the strict-port wait forever, and both run
  the startup migration at once with no lock (see L3). (b) `_remove_legacy_jobs(backup=True)`
  swallows a failed `os.replace(path, path + ".bob-bak")`. `svc_install` still writes the bob plist,
  and the helper boots out legacy and bootstraps bob. The legacy plist is still on disk, so at the
  next login both load again. Expected: after any outcome exactly one server plist exists.
- **Fix direction.** Keep the "don't retry forever" guard (today the leftover bob plist is what
  stops a re-register loop). Move that guard to a name launchd ignores. Abort before writing the
  bob plist when the backup rename failed.
- **Way.** Failure branch: `mv -f "$4" "$4.failed"; mv -f "$5" "${5%.bob-bak}" && launchctl
  bootstrap "$3" "${5%.bob-bak}"`. `legacy_service_pending()` also returns False when
  `svc_plist_path() + ".failed"` exists. `svc_install`/`svc_install(--reinstall)` from Config deletes
  the `.failed` file. In `_remove_legacy_jobs`, return whether the backup rename happened. In
  `reregister_legacy_service`, return `failed` (writing nothing) when the legacy plist still exists
  after the call. Update the LaunchAgents exception text: it may also rename
  `com.bob.server.plist` to `.failed`.
- **Test.** Extend `test_helper_restores_the_legacy_plist_when_bob_will_not_bootstrap`: assert
  `svc_plist_path()` is absent and `svc_plist_path() + ".failed"` exists after the helper runs, and
  that `legacy_service_pending()` is then False (red before: bob plist present). Second test: make
  the backup rename raise (patch `os.replace` for that path) and assert `action == "failed"` and no
  bob plist was written.

## L1 (Low): a kept `index.db` keeps the migration "pending" forever

`bob/config.py:1216`.

- **Repro.** `legacy_state_pending()` counts `aitracker/index.db`. When the cache is kept (WAL
  non-empty because the old image exec'd mid-sweep without closing the sqlite connection, or a
  `bob/index.db` already exists, for example after the documented CLI runbook plus one Bob start),
  the old file never leaves. Every start then re-runs the migration: socket probe, plus a
  `bob: state index.db kept (…)` row. Expected: a kept cache is terminal.
- **Fix direction.** The cache alone must not make the migration pending. Never delete it.
- **Way.** Drop `"index.db"` from the loop at `:1216`. `_move_index_cache` still runs in any
  startup run that real state triggered.
- **Test.** Old dir holds only `index.db` plus `bob/index.db`: assert `legacy_state_pending()` is
  False (red before).

## L2 (Low): no lock around the startup migration

`bob/server.py:1795`.

- **Repro.** Two Bob processes starting together (M3's two plists, or a foreground and the service)
  both run `migrate_state`. One's `os.replace(src, dst)` hits `FileNotFoundError` after the other
  moved `src`, aborts mid-loop and logs `state migration failed`. It resumes on the next start, so
  nothing is lost. Expected: one runs, the other waits or skips.
- **Fix direction.** Serialize the startup run only.
- **Way.** `fcntl.flock(LOCK_EX|LOCK_NB)` on an app-owned `bob/migrate.lock` (already gitignored
  by `bob/*.lock`) around `config.migrate_state(include_index=True)`. Busy means skip this start.
  Add the file to the exception text.
- **Test.** Hold the lock and call `_auto_migrate_state()`; assert nothing moved and no `failed`
  row.

## L3 (Low): re-register logs "skipped" on every normal service start

`bob/server.py:1824`.

- **Repro.** Every `com.bob.server` start prints `bob: service re-registration skipped: no legacy
  com.aitracker.server for this checkout`, forever. Expected: silence when there is nothing to do.
- **Way.** Print the skipped line only when `reason` is a `_svc_refusal` reason (a legacy plist
  exists, but the install was refused).
- **Test.** stdout capture: with no legacy plist, `_auto_reregister_service` prints nothing.

## L4 (Low, docs): the exception texts promise more than the code does

`.claude/rules/conventions.md` (LaunchAgents and state-migration exceptions).

- The LaunchAgents text says the legacy plist "is renamed to `.bob-bak`", but a failed rename is
  silently ignored (M3b). It also says failure "moves it back and bootstraps it" without disclosing
  that `com.bob.server.plist` stays behind (M3a).
- The migration text says a refused run "is retried at the next start", but a run that created
  destinations in between won't complete it (M2).
- **Way.** Reword after M2/M3 land. No other text/code mismatch found: lock opened read-only and
  never created, marker, the index-move conditions, `_upgrade_created` gating and the
  `--service`/WorkingDirectory/no-bob-plist guards all match the code.

---

## T: test gaps (the suite proves pieces, not the bridge)

`tests/test_bob_update_bridge.py` exercises the real old pre-flight *string* against `git archive
HEAD`, which is good, but:

1. **No end-to-end rehearsal (plan §4 was never run).** Missing: `git init` a repo at `7ba524e`
   (or `git worktree add` it), put state under `aitracker/` (`config.json` 0600 with a key,
   `flags.json`, a non-ignored `flags.json.lock`, a real `gateway-settings/`, `index.db`,
   `__pycache__/`), import the *old* `aitracker.update` from that tree and run its real
   `_preflight(<new sha>)` with that real config, then `git merge --ff-only <new sha>`. Assert the
   merge succeeds, `git status --porcelain --untracked-files=no` is empty (the next Update's dirty
   check), `python -m aitracker --version` prints Bob's, and `_auto_migrate_state()` with `_HERE` on
   that tree moves everything. This is the one test that proves the contract.
2. **The pre-flight test feeds `"{}"`** instead of an old config with real keys (`OPENROUTER_API_KEY`,
   `TERMINAL`, `LIVE_WINDOW`, `TERM_APP`), and doesn't set the old env
   (`TRACKER_PENDING_INTERVAL=off`, `TRACKER_SCHEDULER_AUTOINSTALL=0`, the `_git_env` keys).
3. **No bundle case for the bridge** (H1). The existing integration test catches it only by luck.
4. **No Windows/no-`fcntl` case** (M1). The defer test imports `fcntl` unconditionally, so it
   errors on Windows; guard it with `skipUnless(hasattr(os, "fork"))` or similar.
5. **No defer-then-retry split case** (M2), and no restore-leaves-one-plist assertion (M3).
6. **`RunOrderTests` covers `service=False` only.** Add `service=True`: assert
   `reregister_legacy_service` is called after the migration and before `bind`.
7. **Isolation:** `MigrateFixture` must patch `MIX_FILE` (H2).

---

## Clean fix list

1. **H1** `bob/server.py:1774,1815`: replace `from . import schedule` with
   `sys.modules.get("bob.schedule")`, checking `config.legacy_state_pending()` first; `None` means
   return/skip.
2. **H2** `tests/test_bob_update_bridge.py`: mock `bob.models._upgrade_created` in
   `test_startup_log_never_contains_the_key`; patch `config.MIX_FILE` to a temp file in
   `MigrateFixture.setUp` (optionally also in `tests/__init__.py`).
3. **M1** `bob/server.py:1791`: `except (OSError, ImportError): pass` (or an `msvcrt` branch on nt).
4. **M2** `bob/server.py` `_auto_migrate_state`: poll the legacy lock for up to ~150 s before
   deferring. `bob/config.py` `migrate_state`: after a recorded defer, reconcile only the
   auto-created files via a `.bob-fresh` rename, and log the others loudly. Update the exception
   text.
5. **M3** `bob/schedule.py`: the helper's failure branch renames the bob plist to `.failed`;
   `legacy_service_pending` honours `.failed`; abort the re-register when the `.bob-bak` rename
   failed. Update the exception text.
6. **L1** `bob/config.py:1216`: drop `"index.db"` from the pending trigger.
7. **L2** `bob/server.py`: `flock` `bob/migrate.lock` around the startup migration; skip when busy.
8. **L3** `bob/server.py:1824`: don't log the no-legacy skip.
9. **L4** `.claude/rules/conventions.md`: reword both exceptions once 4–5 land.
10. **T1–T7**: add the end-to-end `7ba524e` rehearsal test first; it's the only proof the Update
    path works.

---

## Reconciliation (main thread, 2026-12-29)
- H1 confirmed: apply as written.
- H2 confirmed (a test must never re-bake the real wrappers): mock `_upgrade_created` and patch `MIX_FILE` in the fixture, and also in `tests/__init__.py`'s hermetic setup.
- M1 confirmed: `except (OSError, ImportError)`.
- M2 partly accepted. Accept polling the legacy lock for up to ~150 s before deferring. Reject the `.bob-fresh` reconcile as overbuilt: the defer only happens while the old server still listens, and during an Update the old process becomes the new one, so its port is already free. Instead, when files stay behind in `aitracker/` because the `bob/` copy exists, log one loud line naming the files (never their contents).
- M3 confirmed: apply as written.
- L1, L2, L3 confirmed. L4 confirmed: reword both exception texts to match the final code.
- T confirmed: add the end-to-end rehearsal test from the old `7ba524e` (skip when that commit isn't in the repo). It builds a scratch clone at 7ba524e with fake state, runs the old `update.py` pre-flight against this branch's tree, ff-merges, starts via `python -m aitracker`, and asserts the state was moved, config.json is 0600 and the server answers. No launchctl: stub schedule.
