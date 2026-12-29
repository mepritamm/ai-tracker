# Bob update bridge — technical plan

Status: PLAN ONLY (no code). Base: `personal/main` = `14041ec` (the rename). Lands as ONE
follow-up commit on the same branch/PR as the rename (rule 9).

Requirement (user, verbatim): *"When someone is using the old version and clicks Update and
restart, that should seamlessly work as well, so let's remove that dependency."* — i.e. Update and
restart must work for ANY pre-rename install, with no manual runbook step. The automatic state
migration on first start is user-approved (exception text in §6).

---

## 1. Findings in the OLD code (7ba524e; every pre-rename version with Update is identical)

The Update path exists in four commits (2bca388 … 46c61ac, 2026-11-15/16). All four ship the same
pre-flight surface and the same restart argv — checked with
`git show <c>:aitracker/update.py | grep -oE "import aitracker…|from aitracker…|\"-m\", \"aitracker\"…"`.

### (1) The pre-flight — `aitracker/update.py:_preflight(target)` (lines 223-246)
- `git -C <root> archive --format=tar <target>` → extracted by `_safe_extract` into
  `tempfile.mkdtemp(prefix="aitracker-preflight-")`. The checkout is never touched.
- Then `_run([sys.executable, "-I", "-c", _PREFLIGHT_CODE, tmp, cfg], PREFLIGHT_TIMEOUT, env)`:
  - argv: the RUNNING interpreter, `-I` (isolated: no PYTHONPATH, no cwd/script dir on `sys.path`),
    `-c <code>`, `tmp`, `cfg` = old `config.CONFIG_FILE` (`<repo>/aitracker/config.json`) or `""`.
  - cwd: inherited (the service's cwd = repo root, irrelevant under `-I`).
  - env: `_git_env({"TRACKER_PENDING_INTERVAL": "off", "TRACKER_SCHEDULER_AUTOINSTALL": "0"})`.
  - code (lines 194-198), verbatim:
    ```
    import sys, json; sys.path.insert(0, sys.argv[1]); import aitracker.server, aitracker.cli;
    from aitracker import config, page;
    config.apply_overrides(json.load(open(sys.argv[2])) if sys.argv[2] else {});
    page.build_page(); print(aitracker.__version__)
    ```
- So it needs, inside the TARGET tree: a package `aitracker` exposing submodules `server`, `cli`,
  `config` (with `apply_overrides`), `page` (with `build_page`) and `__version__`. The target
  (`14041ec`) has no `aitracker/` → `ModuleNotFoundError: No module named 'aitracker'` → 409.
  **The pre-flight runs BEFORE `git merge --ff-only`, so the failed press left the checkout
  untouched** — nothing to repair on this machine.

### (2) The restart — `restart_in_place(port, held)` (lines 347-379)
- After `git merge --ff-only <target>` (line 318), `start_restart` runs `restart_in_place` on a
  timer thread: `tunnel.stop`, `os.environ["PORT"]=port`, `os.environ["TRACKER_NO_BROWSER"]="1"`,
  `term_vt.remember_terminals(final=True)`, `_cloexec_all()` (every fd ≥3 incl. the listening
  socket and the pending flock is closed at exec), then
  **`os.execv(sys.executable, sys.orig_argv or [sys.executable, "-m", "aitracker", *argv[1:]])`**.
- No `launchctl` call. Same PID, same cwd, same env. Under launchd that argv is the plist's:
  `com.aitracker.server` → `["…/python3", "-m", "aitracker", "--service"]`,
  `WorkingDirectory=<repo>`, `PYTHONPATH=<repo>`, `KeepAlive=true`, `ThrottleInterval=30`,
  plus env `PORT=8790`, `HOST`, `TRACKER_TERM_APP=iTerm`, `LANG`, `SHELL`.
- `com.aitracker.pending` runs `python -m aitracker --pending --if-due` daily.

### (3) Untracked state across the ff-merge
- In the primary checkout every state file under `aitracker/` is **ignored-untracked**
  (`git status --ignored aitracker` lists config.json, flags.json, titles.json, mix.json,
  notes.json, seen.json, pins.json, hidden.json, forks.json, last_terms.json, last_login.json,
  auto_mode_trust.json, title_sync.json, pending.json, port, drain.log, *.lock, index.db* (455 MB),
  gateway-settings/, `__pycache__/`).
- A ff-merge to a commit that deletes every tracked `aitracker/*.py` removes only tracked files;
  ignored files stay, so `aitracker/` survives as a directory of state + `__pycache__/` + the empty
  husk of `web/`/`providers/`. `__init__.py` is gone, so `aitracker` becomes a **namespace package**:
  `python -m aitracker` → *"No module named aitracker.__main__"* (sourceless `__pycache__/*.pyc` are
  not loaded) → exit 1 → launchd KeepAlive loop every 30 s. **Anyone who already `git pull`ed to
  14041ec with the old plist is in that loop today**; the bridge fixes them on their next pull.
- The old update's dirty gate is `status --porcelain --untracked-files=no` before and after the
  pre-flight, so untracked state never blocks the merge.

### (4) The NEW code (14041ec)
- `bob/config.py` has **no** fallback to `<repo>/aitracker/` state: every `*_FILE` is
  `os.path.join(_HERE, …)` with `_HERE=bob/`. A new process with no migration starts with no
  OpenRouter key, flags, titles, mix records, notes, seen, pins, last terminals.
- `config.migrate_state()` (config.py:1209): no-op for the bundle (`bob/__init__.py` absent), for a
  missing/symlinked old dir; **refuses everything** while `<old>/port` or `bob/port` names a port
  accepting a loopback connect (`_listening_state_port`, 1 s connect each); moves each
  `_STATE_FILES` entry with `os.replace` only when the destination is absent (mode kept); never
  moves `index.db*`; moves `gateway-settings/` as one dir and leaves
  `aitracker/gateway-settings -> ../bob/gateway-settings`; repairs a missing link when
  `bob/gateway-settings` exists and the old one doesn't. **CLI-only** today (`cli.py:242`), which
  then runs `models._upgrade_created()` (re-bakes `@KEYCMD@` in tracker-created wrappers).
- Already handled by the rename: `config.env()` falls back `BOB_*`→`TRACKER_*` (so
  `TRACKER_TERM_APP`, `TRACKER_NO_BROWSER`, the pre-flight's `TRACKER_*` work);
  `cli.main` treats `AITRACKER_SERVICE_PID` as in-service; `schedule.svc_baked()` falls back to the
  legacy plist's PORT/HOST; `svc_install` removes the legacy server plist and, in-service, defers
  the bootout to `svc_spawn_deferred`'s helper (which boots out `com.aitracker.server` first);
  `sched_install` removes `com.aitracker.pending` and `autoinstall_once` (server start) installs
  `com.bob.pending` when missing; `models._legacy_gateway_settings_path` already matches
  respawnFlags that name `…/aitracker/gateway-settings/…`; `hooks/drain-notes.py` reads
  `bob/port|token` then the legacy `aitracker/` ones.
- `server.run()` applies `config.json` (`secure_config_file()` + `apply_overrides`) at the top of
  `run()`, NOT at import, and only then binds — so a migration placed before that line takes effect
  for the whole process.
- `.gitignore` ignores `aitracker/` wholesale.
- `bundle` and `package` (uv) installs: old `update_status()` returns `can_update=False` with a
  reason ("Standalone build…", "Installed package… reinstall it with uv") — **there is no in-app
  Update to bridge** for either; nothing changes for them (see §7).

**Root cause:** the old Update pre-flights and then re-execs `python -m aitracker`, and the new
tree has no `aitracker` package — and even past that, new code never picks up the state left in
`aitracker/`.

---

## 2. The bridge (smallest set that makes the old button work end to end)

Three pieces, one commit:

| # | Piece | Makes work |
|---|---|---|
| A | Tracked alias package `aitracker/{__init__,__main__}.py` → `bob` | old pre-flight passes; old exec argv and old plists (`-m aitracker --service` / `--pending`) run Bob |
| B | `server.run()` auto-runs the state migration on first start, before config is applied and before bind | key, flags, titles, mix, notes, seen, pins, last terminals, gateway-settings + respawn paths, re-baked wrappers |
| C | `server.run()` re-registers a service still on `com.aitracker.server` as `com.bob.server` (deferred helper, with a restore-on-failure fallback) | the service moves to the new label/argv by itself |

Why all three are needed: A alone brings Bob up with empty state (no key). B alone never runs —
the pre-flight fails first. C alone is optional for function (A keeps the old plist working) but is
required by the user's "re-registers itself as `com.bob.*`".

Sequence on a pre-rename install pressing Update and restart, after this lands:
1. Old pre-flight imports `aitracker.server/cli/config/page` from the archive → the alias returns
   the `bob.*` modules → `apply_overrides(old config.json)` through Bob's validators →
   `build_page()` → prints `bob.__version__`. rc 0.
2. Old code ff-merges. Tracked `aitracker/*.py` are replaced by the two alias files; state stays.
3. Old code `execv`s `python -m aitracker --service` (same PID). Alias `__main__` calls
   `bob.cli.main()` → `server.run(service=True)`.
4. `run()`: `adopt_inherited` (must stay first) → **B** `_auto_migrate_state()` → **C**
   `_auto_reregister_service(port, host)` → `secure_config_file()` → `apply_overrides(bob/config.json)`
   → bind → … `autoinstall_once` swaps `com.aitracker.pending` → `com.bob.pending` (existing code).
5. ~1 s later the C helper boots out `com.aitracker.server` (SIGTERM to this process), bootstraps
   `com.bob.server` (`python -m bob --service`, same PORT/HOST/env) — the second start finds
   nothing to migrate and nothing to re-register. Browser's update poller reconnects.

---

## 3. Exact changes

### A. `aitracker/__init__.py` (new, tracked, ~15 lines)
```python
"""Pre-rename alias. `aitracker` is `bob` (renamed 2026-12). An install still on a pre-rename
version runs its in-app Update by (1) importing aitracker.server/.cli/.config/.page from the new
tree and (2) re-exec'ing `python -m aitracker`, and its launchd plists run `-m aitracker`. This
package makes those land on bob. It holds no state and is never imported by bob itself."""
import sys
import bob
from bob import __version__, cli, config, page, server   # the old pre-flight's whole surface
for _n in ("cli", "config", "page", "server"):
    sys.modules[__name__ + "." + _n] = getattr(bob, _n)
del _n
```
Mechanism: `import aitracker.server` imports the parent first, then CPython checks
`sys.modules["aitracker.server"]` before any finder runs, so the alias is THE `bob.server` object —
one `config` module, no duplicate state. No `__path__` trick (that would load `bob/*.py` a second
time under `aitracker.*` names with separate globals), no meta-path finder (its loader overwrites
`bob.X.__spec__`).

### `aitracker/__main__.py` (new, tracked)
```python
from bob.cli import main
main()
```
(Called as `python -m aitracker …`; `sys.argv[1:]` is passed through untouched, so `--service`,
`--pending --if-due`, `--migrate-state` all work.)

### `.gitignore`
Replace the `aitracker/` line (and its comment) with:
```
# Legacy pre-rename package dir: only the two alias files are tracked; state left behind by a
# pre-rename install (moved by the startup migration), its gateway-settings symlink and the
# .bob-migrated marker stay ignored.
aitracker/*
!aitracker/__init__.py
!aitracker/__main__.py
```
(`aitracker/` can't be re-included past a directory ignore; `aitracker/*` can.)

### B. `bob/config.py`
- `_MIGRATED_MARKER = ".bob-migrated"`.
- `def legacy_state_pending() -> bool` — True only when `bob/__init__.py` exists, `old` is a real
  dir (not a symlink, not `_HERE`), and at least one `_STATE_FILES` name, `index.db`, or a real
  (non-symlink) `gateway-settings/` dir is present in `old`. Pure `lstat`s; no socket.
- `def migrate_state(include_index=False) -> list[tuple[str, str]]` — existing body plus:
  1. after the port check, write `old/.bob-migrated` (empty, `O_CREAT|O_EXCL`, ignore EEXIST)
     **before the first move**, when `legacy_state_pending()` is True;
  2. the "repair a missing gateway-settings link" branch runs only when `old/.bob-migrated`
     exists — otherwise a fresh clone (whose `aitracker/` now always exists because of the alias)
     would grow a spurious symlink on every start;
  3. when `include_index` is True: move `index.db`, then `index.db-wal`, `index.db-shm` only if
     none of the three destinations `lexists`, the old `index.db-wal` is absent or 0 bytes, and
     each source is a regular non-symlink file; otherwise a row `index.db: kept (…)`. (Decision 1.)
  Docstring updated: "CLI and first start" instead of "CLI-only".
- Nothing else in config changes; no fallback reads of legacy paths (one source of truth: `bob/`).

### B. `bob/server.py`
```python
def _auto_migrate_state():
    """First start after the rename: move <repo>/aitracker/ state into bob/ before config.json is
    applied or anything binds. Never raises, never blocks startup; a refusal is retried next start."""
```
Body (try/except around everything, `print(..., file=sys.stderr, flush=True)` only):
1. return if `os.environ.get("BOB_SELFCHECK")`/test run (reuse `schedule._under_test()`), or
   `not config.legacy_state_pending()`;
2. legacy pending guard: if `~/.ai-tracker-pending.lock` EXISTS, open it read-only and try
   `fcntl.flock(LOCK_EX|LOCK_NB)`; held by someone (an old-code pending run still in memory) →
   log `bob: state migration deferred: a pre-rename pending scan is running` and return. Never
   create that file.
3. `rows = config.migrate_state(include_index=<Decision 1>)`; log each as
   `bob: state %-24s %s` (names and actions only — never a value);
4. if any row for `config.json` or `mix.json` says `moved`: `m = sys.modules.get("bob.models")`
   (bundler-safe lookup, same style as `bob.tindex`) and log each `m._upgrade_created()` row as
   `bob: wrapper <path> re-baked|skipped: <error>`.
Call site in `run()`: immediately after the `adopt_inherited` block, before
`config.BIND_HOST = host` — i.e. before `secure_config_file()`/`apply_overrides` and long before
`bind`, `tindex.start()`, `usage_acc`, `term_notes`, `start_worker`.

At that point the port is free: the old image's listening socket was closed by `_cloexec_all` at
exec, so `_listening_state_port` sees no listener on 8790 unless an unrelated tracker really is
running on the same checkout's state — then it refuses, which is correct.

### C. `bob/schedule.py`
- `def legacy_service_pending() -> bool`: darwin, not `_under_test()`, `config.SERVICE` is True,
  the `com.aitracker.server` plist exists and its `WorkingDirectory` realpath == `_root()`
  realpath, and `svc_plist_path()` (`com.bob.server`) does not exist.
- `_remove_legacy_jobs(run, labels, bootout=True, backup=False)`: with `backup=True`, `os.replace`
  the plist to `<path>.bob-bak` instead of `os.remove`.
- `svc_install(port, host, run=subprocess.run, legacy_backup=False)`: passes
  `backup=legacy_backup` to its in-service `_remove_legacy_jobs` call; nothing else changes.
- `svc_spawn_deferred(reinstall, popen=subprocess.Popen, restore="")`: when `restore` (a
  `.bob-bak` path) is given, the helper becomes
  ```sh
  sleep 1; launchctl bootout "$1"; launchctl bootout "$2";
  if launchctl bootstrap "$3" "$4" || { sleep 2; launchctl bootstrap "$3" "$4"; }; then
      rm -f "$5"
  else
      mv -f "$5" "${5%.bob-bak}" && launchctl bootstrap "$3" "${5%.bob-bak}"
  fi
  ```
  (`$5` = restore path; argv code-derived; without `restore` the helper is byte-identical to today.)
- `def reregister_legacy_service(port, host, run=subprocess.run, popen=subprocess.Popen) -> dict`
  → `{"action": "skipped"|"reregistered"|"failed", "reason": str}`; never raises:
  `if not legacy_service_pending(): skipped`; `rc = svc_install(port, host, run, legacy_backup=True)`;
  `rc == 3` → `svc_spawn_deferred(True, popen, restore=<legacy plist>.bob-bak)` → reregistered;
  `rc == 2` (refusal: temp python, worktree, non-loopback) → leave the legacy plist alone, skipped
  with the refusal; anything else → failed.
- `bob/server.py`: `_auto_reregister_service(port, host)` called right after `_auto_migrate_state()`
  only when `service` is True (set `config.SERVICE = service` first — move that one assignment up
  two lines, nothing else), logs one line `bob: service re-registered as com.bob.server` /
  `skipped: …`.
- The new plist's env is built by the existing `_svc_env` from THIS process's environment, which
  is the legacy plist's (launchd-provided) env: `TRACKER_TERM_APP` etc. are carried, the
  `TRACKER_NO_BROWSER` the old restart set is excluded, `PORT` = the current port.

### Docs
- `.claude/rules/conventions.md`: replace the state-migration exception and amend the LaunchAgents
  exception (exact text in §6); rule 1 gains one sentence: "`aitracker/__init__.py` and
  `aitracker/__main__.py` are the only tracked files outside `bob/`, the pre-rename alias; never add
  code to them."
- `CLAUDE.md` Layout: one line `aitracker/  pre-rename alias → bob (lets old installs' Update and plists run Bob)`.
- `README.md`: in the rename note, "An install on a pre-rename version updates in place with Config
  → Update and restart; its state moves into `bob/` on first start."

---

## 4. Tests (new `tests/test_bob_update_bridge.py`; each must go RED with its fix reverted)

1. **Old pre-flight passes on HEAD** — `git archive HEAD` → `_safe_extract`-equivalent into a temp
   dir; run `[sys.executable, "-I", "-c", OLD_PREFLIGHT, tmp, cfg]` where `OLD_PREFLIGHT` is the
   shipped string copied verbatim (comment: "frozen — every pre-rename version ships exactly
   this; never edit") and `cfg` a fixture config.json. Expect rc 0 and stdout == `bob.__version__`.
   Red: delete `aitracker/__init__.py` → ModuleNotFoundError.
2. **Alias identity** — `import aitracker.server, aitracker.config` in a subprocess; assert
   `aitracker.config is bob.config` and `aitracker.server is bob.server` and
   `bob.server.__spec__.name == "bob.server"`. Red: a `__path__`-based shim.
3. **`python -I -m aitracker --version`** from the extracted archive (`cwd=tmp`, `sys.path` via
   `-c "import runpy,sys; sys.path.insert(0,tmp); runpy.run_module('aitracker', run_name='__main__')"`)
   prints `bob <ver>`. Red: delete `__main__.py`.
4. **`.gitignore`** — in a temp repo copy of `.gitignore`: `git check-ignore aitracker/config.json
   aitracker/.bob-migrated aitracker/gateway-settings` all ignored; `aitracker/__init__.py`,
   `aitracker/__main__.py` not ignored.
5. **Auto-migrate** (extend the `test_bob_rename` temp-dir fixture; patch `config._HERE`,
   `legacy_package_dir`, `GATEWAY_SETTINGS_DIR`):
   - moves state, `config.json` stays 0600, `.bob-migrated` written;
   - no-op (no rows, no symlink, no marker) when the old dir holds only `__init__.py`,
     `__main__.py`, `__pycache__/` even with `bob/gateway-settings/` present (red: drop the marker
     guard → spurious symlink);
   - half-migrated (some files already in `bob/`, `gateway-settings` moved but link missing,
     marker present) → completes, link repaired;
   - refused when a port file names a live listener (reuse the existing socket fixture);
   - deferred when the legacy pending lock is flocked by another fd (red: drop the guard);
   - stderr captured with a fixture `OPENROUTER_API_KEY` in config.json → key never appears;
   - `include_index=True`: moves db/wal/shm when wal is 0 bytes; keeps all three when wal is
     non-empty or any destination exists.
6. **`run()` order** — patch `bind` to raise a sentinel; assert `_auto_migrate_state` ran before
   `apply_overrides` read `bob/config.json` (the applied value is the migrated one). Red: move the
   call after `apply_overrides`.
7. **Re-register** — fake HOME with a legacy plist (`WorkingDirectory=_root()`), `config.SERVICE`
   True, fake `run`/`popen`: writes `com.bob.server.plist` with `ProgramArguments ==
   [sys.executable, "-m", "bob", "--service"]` and the legacy PORT, renames the legacy plist to
   `.bob-bak`, spawns the helper with `$5`; skipped when the bob plist exists, when
   `WorkingDirectory` is another root, when not SERVICE, under test. Helper script check: run the
   `sh -c` body with `launchctl` replaced by a stub on PATH that fails `bootstrap` for the bob
   plist → the `.bob-bak` is restored and bootstrapped (red: drop the else-branch).
8. Existing: `make check` (`selfcheck ok`), `test_bob_rename`, `test_bundle_runtime`
   (bundle ignores `aitracker/`; `legacy_state_pending()` is False in the bundle).

**Rehearsal (scripted, outside the gate, never on the live 8790 service or real launchd):**
clone the primary into the scratchpad at `7ba524e`; seed `aitracker/` with a fixture state set
(fake key); point its upstream at a local bare repo holding the bridge commit; start the OLD code
foreground on a spare port (`PORT=88xx python3 -m aitracker`, not `--service`); `curl` the local
`POST /api/update/apply`; assert: 202, same PID back on the port, `/api/config` shows the key
saved (masked), flags/titles present, `aitracker/` holds only alias files + marker + gateway link
+ `__pycache__`, `bob/config.json` mode 0600, log has no key. Then repeat with `--service` env but
a fake HOME so the re-register writes into the fake `~/Library/LaunchAgents` with `launchctl`
stubbed. Tear down everything it created.

---

## 5. Risky spot and fallback

**Risky spot: C — booting out the job that is running us.** If `com.bob.server` fails to
bootstrap, the service would be down with nothing to restart it.
**Fallback:** the legacy plist is renamed to `.bob-bak`, not deleted; the helper retries the
bootstrap once after 2 s and, on a second failure, restores and bootstraps the legacy plist — which
still works, because A keeps `-m aitracker --service` valid. The next start then retries C. If C is
skipped/refused (worktree, temp python, non-loopback HOST), nothing is touched and A keeps the
legacy job running.

Second risk: **B moving state and then the user rolling back** with the old code's printed recover
line (`git checkout --detach <old>` + `make serve`): old code reads `aitracker/` and finds the key
gone. Fallback: document the reverse in the README note (`python3 -m bob --migrate-state` is
forward-only; to roll back move the `bob/*.json`, `bob/config.json`, `bob/gateway-settings/` files
back by hand). Not automated — rollback after a successful pre-flight is the rare path.

Third: a crash in new code after exec loops under KeepAlive (30 s throttle). Mitigated by the old
pre-flight having already imported the exact tree with the user's real config; B and C are
try/except-wrapped and never stop startup.

---

## 6. conventions.md exception text (user-approved auto-run; LaunchAgents amendment needs sign-off)

**Replace** the state-migration exception with:

> *"Exception (state migration, user-requested rename; automatic first start user-approved
> 2026-12-29: \"When someone is using the old version and clicks Update and restart, that should
> seamlessly work as well, so let's remove that dependency.\"): `bob/config.py` `migrate_state()`
> may move the app-owned state files and `gateway-settings/` from the pre-rename sibling
> `<repo>/aitracker/` into `<repo>/bob/`, and `bob/models.py` `_upgrade_created()` may then
> re-bake each wrapper recorded in `mix.json.created`. It is reached by the CLI
> `python3 -m bob --migrate-state` and by `bob/server.py` `run()` at process start — after
> `adopt_inherited` and before `config.json` is applied, before the bind and before any thread or
> worker starts; never from a request handler, a poll or a thread — and that startup run happens
> only when `config.legacy_state_pending()` finds an app-owned state file, `index.db` or a real
> `gateway-settings/` directory in `<repo>/aitracker/`, never in a test run, and not while a
> pre-existing `~/.ai-tracker-pending.lock` is flocked by another process (that file is opened
> read-only and never created). It runs only when `<repo>/aitracker` is a real directory (never a
> symlink) and this checkout is a package (`bob/__init__.py` exists); it refuses and moves nothing
> while either package dir's `port` file names a port accepting a loopback connection. Files move
> with `os.replace` only when the destination is absent, so nothing is overwritten and modes are
> kept. At the startup run only, `index.db`, `index.db-wal` and `index.db-shm` may move together,
> only when none of the three destinations exists and the old WAL is absent or empty; otherwise
> the cache is left where it is and never deleted. `gateway-settings/` moves as one directory and
> the old path is left as a single relative symlink (`../bob/gateway-settings`); a run that moves
> anything first writes the empty marker `<repo>/aitracker/.bob-migrated`, and a missing symlink is
> recreated only while that marker exists. Each result is logged to stderr as a file name and an
> action, never a value. `_upgrade_created` runs after a startup run that moved `config.json` or
> `mix.json`, and rewrites only a regular non-symlink file owned by this user whose recorded
> sha256 still matches (when the record has one), after a one-time `<bin>.ai-tracker.bak` copy,
> and skips the write when the rendered bytes are unchanged; `litellm.yaml`, `hooks.py` and
> `master.key` are never touched. A refused or failed startup run never stops the server and is
> retried at the next start. Nothing is deleted. No outbound network call is added. The tracked
> files `<repo>/aitracker/__init__.py` and `__main__.py` only alias the `bob` package so a
> pre-rename install's Update pre-flight, its `python -m aitracker` re-exec and its legacy
> LaunchAgents run Bob; they hold no state and write nothing.*"

**Amend** the LaunchAgents exception — append after its first sentence:

> *"Also (user-requested 2026-12-29, the same rename requirement): once, automatically, from
> `bob/server.py` `run()` at start, before the bind, when this process runs with `--service`, the
> legacy `com.aitracker.server.plist` exists with a `WorkingDirectory` equal to this checkout's
> root and `com.bob.server.plist` does not exist, and `_svc_refusal` allows an install:
> `svc_install` writes `com.bob.server.plist` (argv `[sys.executable, -m, bob, --service]`, the
> running PORT/HOST and the existing `_svc_env`), renames the legacy plist to
> `com.aitracker.server.plist.bob-bak`, and starts the existing detached `svc_spawn_deferred`
> helper, which boots out `com.aitracker.server`, bootstraps `com.bob.server` (retrying once after
> 2 s), deletes the `.bob-bak` on success, and otherwise moves it back and bootstraps it. Never in
> a test run, a linked worktree or from a request handler."*

---

## 7. Failure modes covered

| Mode | Handling |
|---|---|
| Half-migrated (crash mid-loop) | per-file `os.replace`, dest-absent rule → idempotent; `legacy_state_pending()` stays True until done → retried every start (and the C restart is a second start seconds later); marker guards the symlink repair |
| Dest already created by new code before migrating (someone ran `python -m bob` on 14041ec by hand) | row `kept (destination exists)` logged; legacy copy left in place, nothing overwritten; same as the CLI today |
| `config.json` 0600 | `os.replace` keeps the mode; `secure_config_file()` re-chmods right after; test 5 asserts 0600 |
| Key never logged | rows carry names/actions only; `_upgrade_created` errors are ModelError strings; test 5 greps captured stderr for the fixture key |
| Background jobs' `respawnFlags` naming `<repo>/aitracker/gateway-settings/<x>.json` | old path symlinked to `bob/gateway-settings`; `_legacy_gateway_settings_path` already matches; `wrapper_for_settings_path` unchanged |
| Wrappers' baked `@KEYCMD@` (`python -I -c … <repo>/aitracker/config.json`) | `_upgrade_created` re-bakes created wrappers after `config.json` moves; a hand-edited one is skipped and logged (its proxy keeps the key already in its env until restarted); tracker launches pass `OR_KEY_CMD` per launch regardless; the user's own lib.sh wrappers have no baked path |
| Old-code pending scan still running across the update | legacy lock flock check defers the migration; next start retries |
| `com.aitracker.pending` | existing `autoinstall_once` → `sched_install` installs `com.bob.pending`, boots out/removes the legacy one; until then the alias runs it on Bob |
| Port 8790 "live" at migration | only possible if a genuinely separate tracker uses that state → refusal is correct; Bob still starts (with empty state) and retries at next start — see Decision 3 |
| Users already on 14041ec in a KeepAlive crash loop | the bridge commit fixes them on their next `git pull` (no Update needed: the loop restarts into the alias) |
| uv `package` / `bundle` installs | old Update refuses for both (`can_update=False`), so no bridge path exists or is needed; `legacy_state_pending()` is False in the bundle; a uv reinstall keeps its existing reinstall semantics |
| Repo dir later renamed `ai-tracker` → `bob` | out of scope (runbook); C writes `WorkingDirectory=_root()` at the time it runs |

---

## 8. Decisions for the user

1. **Move the 455 MB `index.db` at the first start, or rebuild it?** Recommended: **move** (startup
   run only, all three files, only with an empty WAL and absent destinations). Rebuild means every
   transcript re-indexed (search/usage incomplete for a long while) and a 455 MB orphan left in
   `aitracker/`. The CLI `--migrate-state` keeps leaving it, as today.
2. **Keep the `aitracker/` alias permanently?** Recommended: **yes, indefinitely** — two files, no
   state, and any pre-rename install that updates months from now still needs it; test 1 freezes
   the old pre-flight string so it can't rot. Alternative: delete after a dated cutoff (strands
   anyone who updates later in a KeepAlive loop).
3. **If the startup migration is refused (live listener on the legacy port), start anyway?**
   Recommended: **start, log the refusal, retry every start** (and optionally a one-line health
   row "pre-rename state not moved yet: <reason>" in Config → Server). Alternative: refuse to start
   until it moves — safer for state, but a stuck port would take the dashboard down.
