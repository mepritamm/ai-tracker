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
