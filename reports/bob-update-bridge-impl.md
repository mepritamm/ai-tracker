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