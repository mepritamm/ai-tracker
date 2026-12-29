# Bob runtime stale-name check + sweep — technical plan

Status: PLAN ONLY (no code). Branch `chore/bob-update-bridge` (worktree
`.claude/worktrees/bob-update-bridge`, HEAD `d69606c`, base `personal/main` `14041ec`). Lands as
one more commit on the same branch (rule 9). Shaped per `/bob-gap`: one seam, server owns policy,
client only renders, Setup/Help kept in step, tests per path + one selfcheck assertion.

## Contract (user, verbatim)

1. *"have a functionality written in the update and restart which should have the stale-name sweep
   built within itself"* — each install's Update / first start sweeps its OWN old-name leftovers;
   nothing depends on a developer sweeping the repo.
2. *"which checks for stale name and then have the stale-name sweep"* — two phases: a read-only
   **CHECK** that finds and classifies every stale item, then a **SWEEP** that acts only on what the
   check returned. The check is cheap enough for every start, and its result is the single source
   for the Setup-status items and the "cleaned N / M need your action" summary.

Default scope (main thread's, user may overrule): auto-remove only app-owned/app-generated leftovers
under strict guards; update in place only app-owned state pointers the current code doesn't already
fix; never edit user-owned files outside the app (detect read-only, surface the exact command);
keep every compatibility item in impl.md's KEEP list.

---

## 1. Inventory — what an old install leaves with the old name

Method: `git show 7ba524e:<path>` of every module/Makefile/pyproject/scripts/.gitignore, grepped for
paths it writes (`expanduser`, `/tmp`, `mkdtemp`, `.ai-tracker`, `com.aitracker`, `tracker.py`),
cross-checked against what the current code (d69606c) already handles, and against this machine's
real leftovers (read-only `ls`; values never read).

Observed on this machine: `~/Library/LaunchAgents/com.aitracker.{pending,server}.plist` (server log
written today, i.e. the old job is live), `~/Library/Logs/ai-tracker-{pending,server}.log` (428 KB),
`~/.ai-tracker-pending.lock` (empty), `<repo>/dist/tracker.py` (1.4 MB) + `dist/seen.json*`,
`<repo>/aitracker/{providers,web/vendor}/` husks + `__pycache__` (py312 and py314 `.pyc`),
`aitracker/index.db*` (~455 MB), `~/.claude/skills/{tracker-gap,tracker-push}` symlinks into
`<repo>/.claude/skills/`, untracked `<repo>/.claude/skills/{tracker-push,tracker-add-contributor}/`,
`<repo>/.claude/launch.json` (imports `aitracker.server`), `~/.claude/CLAUDE.md` and
`~/.claude/rules/02-orchestrator.md` mentioning `tracker-gap`/`tracker-push`, `~/.zshrc` (one
comment line only). No `uv tool` install named `ai-tracker`; no `/tmp/aitracker-*` files; no
`aitracker/` paths inside any state JSON. `~/.claude.json` mentions old names only in Claude Code's
own skill-usage counters — nothing actionable, so it is not read.

### AUTO — app-owned, removed by the sweep (guards in §4)

| id | What | Written by (old) | Already handled? |
|---|---|---|---|
| `pyc` | orphaned `.pyc` under `<repo>/aitracker/__pycache__/` **and** `aitracker/providers/__pycache__/` | Python import of the old package | top level only (`config._purge_orphan_pycache`) — **fold in and extend** |
| `husk` | empty dirs `aitracker/web/vendor`, `aitracker/web`, `aitracker/providers/__pycache__`, `aitracker/providers` | ff-merge leaves them | no |
| `old-index` | `aitracker/index.db`, `-wal`, `-shm` once `bob/index.db` exists (Decision 1) | old `tindex` | no — migration keeps it "never deleted" |
| `legacy-pending` | `~/Library/LaunchAgents/com.aitracker.pending.plist` (WorkingDirectory = this checkout) when `com.bob.pending` is installed | old `schedule.sched_install` | only on install; `autoinstall_once` returns `present` without removing it, so both daily jobs run |
| `legacy-server-dup` | `com.aitracker.server.plist` (this checkout) while `com.bob.server` is loaded and this process is NOT the legacy job | old `svc_install` | only via re-register / install |
| `legacy-server-bak` | `com.aitracker.server.plist.bob-bak` older than 10 min, `com.bob.server` loaded, no legacy plist, no `.failed` | the bridge's own helper if it died before its delete | no |
| `old-logs` | `~/Library/Logs/ai-tracker-{server,pending}.log` (win: `%LOCALAPPDATA%\ai-tracker-pending.log`) once no legacy plist or `.bob-bak` remains, mtime > 7 days (Decision 2) | old plists' Standard*Path | no |
| `old-lock` | `~/.ai-tracker-pending.lock` (empty) once no legacy pending plist exists, no state is pending, and its flock is free | old `config.PENDING_LOCK` | no (read-only probe only) |
| `old-bundle` | `<repo>/dist/tracker.py` when `dist/bob.py` exists and its first line pair is the old bundle header (Decision 2) | old `make bundle` | no |
| `old-tmp` | `/tmp/aitracker-tunnel.log`, `/tmp/aitracker-cf.log`; `$TMPDIR/aitracker-preflight-*` dirs older than 1 h | old Makefile `tunnel`; old update pre-flight killed mid-run | no |

### UPDATE IN PLACE — app-owned state pointers

| id | What | Action |
|---|---|---|
| `wrapper-keycmd` | a wrapper in `mix.json.created` whose text still names `<repo>/aitracker/config.json` (the baked `@KEYCMD@`) while the key now lives in `bob/config.json` — happens when the migration ran via the CLI before this feature, or `_upgrade_created` was skipped because no key was saved yet | call the existing `models._upgrade_created()` (same guards: regular, non-symlink, owned, sha256 match, one-time `.ai-tracker.bak`); a wrapper it skips becomes a USER item |
| `moved-root` | after the user renames the checkout dir (runbook step `ai-tracker` → `bob`): `last_terms.json` `cwd` values and `mix.json` `sessions[*].cwd` under `<dirname(repo)>/ai-tracker/` | rewrite the prefix to `<repo>/` only when the old root no longer exists, the current root's basename is not `ai-tracker`, and the rewritten path is an existing dir |

Checked and NOT needed: `config.json` values (user-typed; any old path found is reported, never
rewritten), `pending.json`, `notes.json`, `forks.json` (no package-dir paths), gateway settings
files (no paths), opt-out marker (`schedule` already honours `.ai-tracker-sched-optout`).

### USER — detected read-only, surfaced with the exact command

| id | Where | Command shown (paths filled in) | Required? |
|---|---|---|---|
| `kept-state` | files left in `aitracker/` because `bob/` already had them | `diff '<old>/<f>' '<bob>/<f>'` then `rm '<old>/<f>'` for the copy you don't want | required |
| `skill-link` | `~/.claude/skills/{tracker-gap,tracker-push,tracker-add-contributor}` symlinks resolving into `<repo>/.claude/skills/<old>` | `rm ~/.claude/skills/tracker-gap && ln -s '<repo>/.claude/skills/bob-gap' ~/.claude/skills/bob-gap` | required when dangling, else optional |
| `local-skill-dir` | untracked `<repo>/.claude/skills/{tracker-push,tracker-add-contributor}/` | `mv '<repo>/.claude/skills/tracker-push' '<repo>/.claude/skills/bob-push'` (only when `bob-push` absent), then the relink above | optional |
| `claude-md` | `~/.claude/CLAUDE.md`, `~/.claude/rules/*.md` lines naming `tracker-gap`/`tracker-push`/`tracker-add-contributor` | `grep -nE 'tracker-(gap\|push\|add-contributor)' '<file>'` and "replace with bob-gap / bob-push / bob-add-contributor"; file + line numbers only | optional |
| `shell-profile` | non-comment lines in `~/.zshrc ~/.zprofile ~/.zshenv ~/.bashrc ~/.bash_profile ~/.profile ~/.config/fish/config.fish` assigning a known `TRACKER_<NAME>` key or running `python3 -m aitracker` / the `ai-tracker` command word | `perl -pi.bob-bak -e 's/\bTRACKER_(AUTH\|TERM_APP)\b/BOB_$1/g' ~/.zshrc` built from the names found; works today via the fallback | optional |
| `git-remote` | `<repo>/.git/config` remote URLs whose repo segment is `ai-tracker(.git)` | `git -C '<repo>' remote set-url <name> <url with bob>` — only after renaming on GitHub (GitHub redirects meanwhile) | optional |
| `launch-json` | `<repo>/.claude/launch.json` with the word `aitracker` | `perl -pi.bob-bak -e 's/\baitracker\b/bob/g' '<repo>/.claude/launch.json'` (works via the alias today) | optional |
| `uv-tool` | `${UV_TOOL_DIR:-${XDG_DATA_HOME:-~/.local/share}/uv/tools}/ai-tracker/uv-receipt.toml` | `uv tool uninstall ai-tracker && uv tool install '<repo>'` (uninstall first: bob also ships an `ai-tracker` script and uv refuses a duplicate executable) | optional |
| `wrapper-edited` | a created wrapper `_upgrade_created` skipped, or a scanned non-created wrapper, still naming `<old>/config.json` | fix dialog Config → Models (Upgrade) / "edit line N of `<path>`" | required |
| `projects-slug` | after a checkout-dir rename: `~/.claude/projects/<slug(old root)>/memory/` exists, `<slug(new root)>/memory` doesn't | `mkdir -p ~/.claude/projects/<new> && cp -R ~/.claude/projects/<old>/memory ~/.claude/projects/<new>/` | optional |
| `foreign-legacy-plist` | `com.aitracker.*.plist` whose WorkingDirectory is another or missing checkout | `launchctl bootout gui/$(id -u)/com.aitracker.server; rm ~/Library/LaunchAgents/com.aitracker.server.plist` | required |
| `reregister-failed` | `com.bob.server.plist.failed` | fix dialog Config → Server (Install service) | required |

### KEEP — classified, counted, never touched

impl.md's KEEP list (tests, migration code, plist removal, `AITRACKER_SERVICE_PID`, `TRACKER_*`
fallback, fence markers, `.ai-tracker.bak` names, `TRACKER_LINE_PREFIX`, drain-notes and fix-flags
fallbacks, `.gitignore` lines, conventions text, README section, the `aitracker/` stand-in,
pyproject alias) plus the runtime ones: `aitracker/{__init__,__main__}.py` and their `.pyc`,
`aitracker/.bob-migrated`, the `aitracker/gateway-settings` symlink (background jobs' respawnFlags),
`.ai-tracker-sched-optout` (a user's opt-out, honoured), every `*.ai-tracker.bak`, the
`litellm.yaml` fence, the Windows `ai-tracker\pending` task (existing `sched_install` deletes it).

---

## 2. Design — one module, two phases

New `bob/rename_sweep.py` (stdlib, package-only; not added to `scripts/bundle.py`, so the bundle
has no sweep and `sys.modules.get("bob.rename_sweep")` is None there). Imported by `bob/cli.py`
next to the existing package-only imports so the server's bundler-safe lookup finds it.

```python
SWEEP_VERSION = 1
CLASSES = ("auto", "update", "user", "keep")
CHECK_TTL = 300          # s; health may ask for a fresh check at most this often
FAIL_LIMIT = 3           # starts an auto item may fail before it is surfaced as a user item

class Roots:             # every path the module may touch, built in ONE place
    def __init__(self, repo, pkg, legacy, home, agents, logs, tmp, uid): ...

def default_roots():     # the only caller of expanduser/gettempdir/"LaunchAgents"
    # None for the bundle, a missing package, or schedule._under_test()
def check(roots) -> dict:            # read-only; returns the report (below)
def sweep(roots, report) -> list:    # acts only on report["items"] with cls auto/update
def run_at_start(reregistered=False) # server thread entry; never raises
def run_cli(roots=None) -> list      # --migrate-state and --rename-check
def summary() -> dict | None         # last check + cumulative cleaned, for health
```

**Item shape** (one dict per finding, the single source for every consumer):
`{"id": "<category>:<stable-key>", "cls": "auto|update|user|keep", "title": str,
"path": str (display), "required": bool, "command": str|None, "fix": {...}|None,
"sig": [dev, ino, size, mtime_ns] (auto/update only), "reason": str}`. No file content, no env
value, no line text ever enters an item — only paths, line numbers and key names.

**Report** returned by `check()`:
`{"v": 1, "at": ts, "items": [...], "counts": {"auto": n, "update": n, "user": n, "keep": n},
"required": n}`.

### Phase 1 — CHECK (read-only, cheap, every start)

A table of classifier functions `_CLASSIFIERS = (_c_pyc, _c_husk, _c_old_index, ...)`, each
`f(roots) -> [items]`. Rules for every classifier:
- `os.lstat` / `os.listdir` / `os.readlink` and bounded reads only (≤ 256 KiB per file, ≤ 50 rules
  files, ≤ 2 MiB total per check); **no subprocess, no socket, no write**. Plist reads use
  `plistlib` on ≤ 64 KiB files.
- **Match exact basenames and exact known paths, never a substring of a full path.** This checkout
  lives in a directory named `ai-tracker`, so any `"ai-tracker" in path` test flags everything.
- Each classifier catches its own exceptions; one failure logs one line
  (`bob: rename check <category> failed: <ExcType>`) and drops only that category.
- Cost: ~30 lstats, two listdirs, ≤ ~12 small reads. Measured budget to assert in a test: < 50 ms on
  the fixture tree.

### Phase 2 — SWEEP (acts only on the check's items)

`sweep(roots, report)` iterates `report["items"]` with `cls in ("auto", "update")` and dispatches to
`_ACTIONS[category]`. For each item it **re-validates right before acting**: re-`lstat` and compare
`sig`; a mismatch is `skipped (changed since check)`. Only these operations exist:
`os.unlink` (never follows a symlink), `os.rmdir` (empty dirs only), `shutil.rmtree` (only for
`old-tmp` dirs, only when `shutil.rmtree.avoids_symlink_attacks`), `schedule._remove_legacy_jobs`
(existing code-derived bootout + remove), `models._upgrade_created()` (existing), and
`store._update_json` mutators for `moved-root`. Subprocess confirmations happen here, never in the
check: `launchctl print gui/<uid>/com.bob.server` (via `schedule._sched_run`) and
`schedule.sched_status()`, each only for an item that needs it.

Each action returns `(item_id, action)`; logged as `bob: sweep <id> <action>` (stderr, one line,
no content). A per-item exception logs `bob: sweep <id> failed: <ExcType> [errno]` and continues.

### When it runs (gating)

`bob/server.py` `run()`:
1. Unchanged: `adopt_inherited` → `_auto_migrate_state()` → `_auto_reregister_service()` →
   config apply → bind → workers.
2. `_auto_migrate_state()` returns a small status: `"none"` (nothing pending), `"migrated"`,
   `"deferred"`, `"refused"`, `"busy"`, `"failed"`. `_auto_reregister_service` returns its action.
3. After `start_worker()`, next to the `sched-autoinstall` thread, start a daemon thread
   `rename-sweep` → `rename_sweep.run_at_start(reregistered=...)` (bundler-safe lookup). Never on
   the bind path: startup is never blocked.
4. `run_at_start`: `roots = default_roots()`; None → return. Join the `sched-autoinstall` thread
   (timeout 60 s) so the two never race on the pending plist. Run `check()`, cache it.
   **Sweep only when all hold:** migration status was `none` or `migrated` (never deferred/refused/
   busy/failed) and `config.legacy_state_pending()` is now False; this start did NOT re-register the
   service (the process is about to be replaced; the `com.bob.server` start sweeps);
   `config.env("RENAME_SWEEP") != "0"` (kill switch: check still runs, nothing is acted on); the
   report has auto/update items; and it can take `flock(LOCK_EX|LOCK_NB)` on the existing
   `bob/migrate.lock` (shared with the migration; busy → skip this start).
5. After the sweep, re-run `check()` and cache that as the current report (so Setup shows the
   post-sweep truth).

"Once per install" is the report file's `swept.version`: the first successful sweep writes
`SWEEP_VERSION`; later starts re-check (free) and sweep again only when the check finds auto/update
items — e.g. the log grace expired, or a new category arrived with a version bump. An item whose
action failed `FAIL_LIMIT` starts in a row is re-classed `user` with the exact `rm`/`rmdir` command
(the fallback for a guard that keeps refusing).

`run_cli` (CLI `--migrate-state`, after the existing rows and re-bake; and a new read-only
`--rename-check` that prints the check table without sweeping): same gating minus the thread, prints
`bob: <id> <action>`.

### Idempotence

Every auto action is self-gating (re-lstat + guards) and its effect removes the item from the next
check; `moved-root` rewrites only values that still carry the old prefix; `_upgrade_created` skips
unchanged bytes. Check → sweep → check yields zero auto/update items, and a second sweep makes no
write (report file bytes identical except `at`). The cumulative counters only count actions that
actually removed/rewrote something.

### The report file

`bob/rename_sweep.json` (app-owned, gitignored, written only through `store._update_json`, 0600):
`{"v": 1, "swept": {"version": 1, "at": ts, "removed": n, "rewritten": n, "failed": {id: count},
"recent": [{"id", "action", "at"}] (newest 50)}}`. It is written only when a sweep ran or an item
failed — a fresh clone never grows one. The current check result stays in memory (`summary()`),
re-checked on the thread at most every `CHECK_TTL` when health asks (single-flight, never in the
handler itself).

### Setup status — the check is the single source

- `bob/health.py` `checks()` gains one row via `sys.modules.get("bob.rename_sweep")`:
  `{'id': 'rename', 'title': 'Rename leftovers', 'ok': None|True|False, 'optional': bool,
  'detail': 'Cleaned N old-name items; M need your action.', 'fix': {'kind': 'commands',
  'items': [{'title', 'command'} | {'title', 'dialog': 'Models'|'Server'}]}}`. `ok` is None until
  the first check, False when any `required` user item exists, True otherwise; `optional` True when
  only optional user items remain (so the banner shows it neutral); nothing to say → `ok` True and
  not optional → the banner hides it. `N` = `swept.removed + swept.rewritten`; `M` = user items.
- `/api/health` is already local-only (403 otherwise): correct here, because every command names
  this machine's paths and acts on this machine. (bob-gap's remote rule is about user-data controls;
  this row records nothing.)
- `bob/web/ext_health.js`: render `fix.kind === 'commands'` as a "Show" toggle listing each
  `title` + the command in a `<code>` with a copy button (`UI.button`), and a dialog item as the
  existing Fix button. Renders only; text and commands are server-owned.
- `bob/help_content.py` "stay-current" guide: new step
  `{"id": "rename", "title": "Old-name leftovers are cleaned up", "check": ("health", "rename"),
  "optional": True, "body": "After the rename, Bob removes its own old files and lists the ones only
  you can change, with the command to run."}`. `help_state.py` needs no change (it reads health rows).

---

## 3. Exact file changes

| File | Change |
|---|---|
| `bob/rename_sweep.py` | new (≈ 450 lines): `Roots`, `default_roots`, 22 classifiers, actions, `check`, `sweep`, report I/O, `run_at_start`, `run_cli`, `summary` |
| `bob/config.py` | move `_purge_orphan_pycache` out (into `rename_sweep._c_pyc`/`_a_pyc`, generalised to `providers/__pycache__`); drop its call and its row from `migrate_state()`; add `RENAME_SWEEP_FILE = os.path.join(_HERE, "rename_sweep.json")` |
| `bob/server.py` | `_auto_migrate_state` returns the status string; `run()` keeps both results and starts the `rename-sweep` thread after `start_worker()` |
| `bob/cli.py` | `--migrate-state` ends with `rename_sweep.run_cli()`; new `--rename-check` (read-only); HELP lines; package import of `rename_sweep` |
| `bob/schedule.py` | none new; reuse `_remove_legacy_jobs`, `_sched_run`, `sched_status`, `_legacy_plists`, `_svc_target`, `_under_test` |
| `bob/models.py` | none; reuse `_upgrade_created`, `_read_wrapper`, `_cached` |
| `bob/health.py` | the `rename` row |
| `bob/help_content.py` | the `stay-current.rename` step |
| `bob/web/ext_health.js` | `commands` fix rendering |
| `.gitignore` | `bob/rename_sweep.json` |
| `.claude/rules/conventions.md` | §5 texts |
| `tests/test_rename_sweep.py` | new (§6); `tests/test_bob_update_bridge.py` pycache test retargeted to the sweep |
| `tests/test_selfcheck.py` / `cli._selfcheck` | one assertion: `check()` on a temp tree with one orphan `.pyc` and one alias file returns exactly one auto item |
| `README.md` | one sentence in "Upgrading from ai-tracker": Bob cleans its own leftovers and lists the rest in Setup status |

---

## 4. Guards (shared helpers, used by the check AND re-applied by the sweep)

- `_own_regular(path, roots)`: `os.lstat` → `S_ISREG`, `st_uid == roots.uid`, not a symlink.
  `_own_dir(path)`: same with `S_ISDIR`.
- `_inside(path, base)`: `os.path.realpath(os.path.dirname(path)) == os.path.realpath(base)` and
  `base` itself is not a symlink — no symlinked ancestor inside the repo. Repo items additionally
  require `config._real_legacy_dir()` (real dir, not this package) and `bob/__init__.py`.
- Exact-path lists only (§1 tables); globbing only `aitracker-preflight-*` directly under
  `tempfile.gettempdir()` and `*.pyc` directly in the two `__pycache__` dirs.
- `pyc`: source module `<dir>/<mod>.py` absent (so `__init__`/`__main__` `.pyc` are kept).
- `husk`: only the four known relative dirs, bottom-up `os.rmdir` (fails on non-empty → kept).
- `old-index`: `legacy_state_pending()` False; `bob/index.db` exists; old WAL absent or empty; all
  present files regular/owned; neither `aitracker/port` nor `bob/port` names a live listener
  (`config._listening_state_port`, run in the sweep only). Deleting an inode another process holds
  open is harmless on POSIX; a live old server is excluded anyway.
- `legacy-pending` / `legacy-server-dup` / `foreign-legacy-plist`: plist `WorkingDirectory`
  realpath == `realpath(repo)` decides ours vs foreign. `legacy-pending` needs `com.bob.pending.plist`
  present and, in the sweep, `sched_status()` installed with `root_exists`. `legacy-server-dup`
  needs `com.bob.server.plist` present with WorkingDirectory == this checkout, `launchctl print` rc 0,
  and `os.environ.get("XPC_SERVICE_NAME") != "com.aitracker.server"` (launchd sets it; never boot
  out the job we are). darwin only; never in a test run.
- `legacy-server-bak`: also mtime > 10 min (the restore helper finishes in seconds).
- `old-logs`: no legacy plist and no `.bob-bak`; mtime older than 7 days.
- `old-lock`: size 0; no legacy pending plist; `flock(LOCK_EX|LOCK_NB)` on an `O_RDONLY` fd
  succeeds; unlink while holding it.
- `old-bundle`: `dist/` is a real dir in the checkout; `dist/bob.py` exists; the file's first
  300 bytes contain `"""AI Session Tracker — standalone single-file build` (old
  `scripts/bundle.py` HEADER); `dist/port` absent or not live.
- `old-tmp`: owned, regular (files) / real dir (preflight dirs), mtime > 1 h, exact names.
- `moved-root`: §1 conditions; `store._update_json` mutator touches only string values that start
  with `old_root + os.sep`; each rewritten value must `os.path.isdir`.
- User files (`skill-link`, `claude-md`, `shell-profile`, `git-remote`, `launch-json`, `uv-tool`,
  `projects-slug`): `readlink`/`lstat`/bounded read only; profile lines that start with `#` after
  whitespace are skipped; the `TRACKER_` match is the closed set of names `config.env()` knows; the
  `ai-tracker` match is a command word (`(^|[\s;&|])ai-tracker(\s|$)`), never a path segment.

---

## 5. conventions.md text

**Edit** the state-migration exception: replace the sentence from *"Nothing else is deleted: after a
successful migration …"* through *"never anything else."* with: *"Nothing else is deleted by the
migration; leftovers are the rename-sweep exception's."*

**Amend** the LaunchAgents exception, after the re-register paragraph: *"Also (user-requested
2026-12-29, the stale-name sweep): `bob/rename_sweep.py`, on its own `rename-sweep` thread after the
bind (never in a request handler, never in a test run, never in a start that re-registered the
service), may boot out and remove `com.aitracker.pending.plist` through `_remove_legacy_jobs` when
its WorkingDirectory is this checkout and `com.bob.pending` is installed with an existing root; may
do the same for `com.aitracker.server.plist` when its WorkingDirectory is this checkout,
`com.bob.server.plist` for this checkout exists, `launchctl print gui/<uid>/com.bob.server` exits 0
and this process's `XPC_SERVICE_NAME` is not `com.aitracker.server`; and may delete
`com.aitracker.server.plist.bob-bak` older than 10 minutes under the same conditions with no legacy
plist and no `com.bob.server.plist.failed`. A legacy plist for another checkout is never touched."*

**Add** a new exception after the state-migration one:

> *"Exception (stale-name check and sweep, user-requested 2026-12-29: "have a functionality written
> in the update and restart which should have the stale-name sweep built within itself" and "which
> checks for stale name and then have the stale-name sweep"): `bob/rename_sweep.py` — and only it —
> runs a read-only CHECK and then a SWEEP that acts only on what the check returned. The CHECK uses
> lstat, listdir, readlink and bounded reads (≤ 256 KiB a file, ≤ 2 MiB a run), starts no process,
> opens no socket and writes nothing; it reads only the paths listed here plus `~/.claude/skills`
> symlink targets, `~/.claude/CLAUDE.md`, `~/.claude/rules/*.md` (≤ 50 files), `~/.zshrc`,
> `~/.zprofile`, `~/.zshenv`, `~/.bashrc`, `~/.bash_profile`, `~/.profile`,
> `~/.config/fish/config.fish`, `<repo>/.git/config`, `<repo>/.claude/launch.json`, the uv tool
> receipt `<uv tool dir>/ai-tracker/uv-receipt.toml`, and the names of `~/.claude/projects/*/memory`
> directories, keeping only paths, line numbers and the closed set of `TRACKER_*` key names it
> recognises — never a line's text, a value or a file's contents. It never edits any of those files;
> each finding is shown in Setup status (local callers only) with the command for the user to run.
> The SWEEP runs on its own background thread after the bind, never in a request handler, never in a
> test run, never while `config.legacy_state_pending()` is true or after a refused, deferred, busy or
> failed migration, never in a start that re-registered the service, never when `BOB_RENAME_SWEEP=0`,
> and only while holding `flock(LOCK_EX|LOCK_NB)` on `bob/migrate.lock`. Before each action it
> re-lstats the path and skips it if its device, inode, size or mtime changed since the check. It may
> delete, only as regular files owned by this user and never through a symlink: `<repo>/aitracker/
> __pycache__/*.pyc` and `<repo>/aitracker/providers/__pycache__/*.pyc` whose source module is
> absent; `<repo>/aitracker/index.db`, `index.db-wal`, `index.db-shm` when `bob/index.db` exists, the
> old WAL is absent or empty and neither package's `port` file names a live listener;
> `~/Library/Logs/ai-tracker-server.log`, `~/Library/Logs/ai-tracker-pending.log` and
> `%LOCALAPPDATA%\ai-tracker-pending.log` older than 7 days when no `com.aitracker.*` plist or
> `.bob-bak` exists; `~/.ai-tracker-pending.lock` when it is empty, no legacy pending plist exists, no
> state is pending and its flock is free; `<repo>/dist/tracker.py` when `dist/bob.py` exists, the file
> starts with the old bundle header and `dist/port` names no live listener; `/tmp/aitracker-tunnel.log`
> and `/tmp/aitracker-cf.log` older than 1 hour. It may remove with `os.rmdir` (empty only) the
> directories `<repo>/aitracker/web/vendor`, `web`, `providers/__pycache__` and `providers`, and
> with `shutil.rmtree` (only when `rmtree.avoids_symlink_attacks`) real directories
> `<tempdir>/aitracker-preflight-*` owned by this user and older than 1 hour. It may rewrite, through
> `store._update_json`, `cwd` values in `bob/last_terms.json` and `bob/mix.json` `sessions` that start
> with `<parent>/ai-tracker/` to `<repo>/`, only when `<parent>/ai-tracker` no longer exists, the
> checkout is not named `ai-tracker` and the new path is a directory; and it may call
> `models._upgrade_created()` under that exception's guards. It writes the app-owned, gitignored
> `bob/rename_sweep.json` (0600) with counts and item ids only. Each action and each failure is one
> stderr line naming the item, never a file's contents. It never deletes or edits anything under
> `~/.claude`, `~/.claude.json`, a shell profile, a git remote, a `litellm.yaml`, a `*.ai-tracker.bak`,
> `<repo>/aitracker/{__init__,__main__}.py`, `.bob-migrated` or the `gateway-settings` symlink. No
> outbound network call is added.*"

---

## 6. Tests — `tests/test_rename_sweep.py` (each red before its fix)

Every test builds `Roots(repo=tmp/"ai-tracker", pkg=..., home=tmp/"home", agents=..., logs=...,
tmp=tmp/"t", uid=os.getuid())` — the repo dir is deliberately named `ai-tracker` so the substring
trap is exercised everywhere. Red-before-fix: the implementer writes each test first, runs it red
against the module with that classifier/action entry removed from `_CLASSIFIERS`/`_ACTIONS`, then
restores it — one revert per category, recorded in impl.md.

- **Hermeticity guard (class setUp/tearDown for the whole module):** wrap `os.unlink`, `os.rmdir`,
  `os.replace`, `shutil.rmtree`, `subprocess.run`, `subprocess.Popen` with recorders that fail the
  test if any path argument's realpath is outside `tmp` or any argv starts with `launchctl`/
  `schtasks` without the fake runner; plus `test_default_roots_is_none_under_test` and an AST test
  that `expanduser`, `gettempdir`, `"LaunchAgents"`, `"/tmp"` appear only inside `default_roots`.
- **Check is read-only and cheap:** fixture with one item of every category → tree hash and every
  mtime unchanged, `subprocess.run` never called, < 50 ms; classification table test (each fixture
  path → expected `cls`/`id`).
- **Substring trap:** an empty fixture whose repo is named `ai-tracker` and whose `.zshrc` has
  `cd ~/Projects/ai-tracker` → zero items.
- **AUTO, one test each:** `pyc` (top + providers; `__init__`/`__main__` pyc kept; symlinked `.pyc`
  and symlinked `__pycache__` kept with targets intact); `husk` (non-empty `web/` kept);
  `old-index` (dest absent → user/none; non-empty WAL → kept; symlink → kept; live port → kept;
  happy → removed); `legacy-pending` (foreign checkout → `foreign-legacy-plist` user item; ours +
  bob installed → `_remove_legacy_jobs` called with `(LEGACY_LABEL,)` via fake run);
  `legacy-server-dup` (`XPC_SERVICE_NAME=com.aitracker.server` → untouched; print rc 1 → untouched);
  `legacy-server-bak` (young → kept; `.failed` present → kept; happy → removed); `old-logs` (6-day
  mtime → kept; legacy plist present → kept); `old-lock` (flock held by another fd → kept; non-empty
  → kept); `old-bundle` (no `bob.py` → user item; wrong header → kept; live `dist/port` → kept);
  `old-tmp` (other uid via patched lstat → kept; symlink → kept; 30-min-old → kept).
- **UPDATE:** `wrapper-keycmd` → `_upgrade_created` called once (mocked); a skipped row becomes a
  `wrapper-edited` user item. `moved-root`: values under the old root rewritten; unrelated values,
  non-strings, and rewrites to a missing dir untouched; old root still existing → no rewrite.
- **USER, one test each:** item present with the exact command; file bytes and mtime unchanged;
  profile: comment line ignored, value after `=` never appears in the item or the logs (fixture
  value `s3cret-XYZ` asserted absent from report JSON and captured stderr); `git-remote` with a
  linked-worktree `.git` file resolved; `uv-tool` honours `UV_TOOL_DIR`.
- **TOCTOU:** file replaced (new inode) between check and sweep → `skipped (changed since check)`.
- **Idempotence:** check → sweep → check: zero auto/update; second sweep writes nothing (report
  bytes equal except `at`); counters unchanged.
- **Gating:** `legacy_state_pending` True / migration status `deferred`|`refused`|`busy`|`failed` /
  `reregistered=True` / `BOB_RENAME_SWEEP=0` / busy `migrate.lock` → sweep never called; check still
  cached.
- **Failure isolation & fallback:** an action raising `PermissionError` logs exactly one line and the
  rest run; after `FAIL_LIMIT` failing starts the item is re-classed `user` with an `rm` command;
  `run_at_start` never raises.
- **Wiring:** `run()` starts the `rename-sweep` thread after bind (bind sentinel, like
  `RunOrderTests`); CLI `--migrate-state` prints sweep rows; `--rename-check` writes nothing.
- **Setup:** health `rename` row detail `"Cleaned 3 old-name items; 1 need your action."`, `ok`
  False for a required item, optional-only → neutral, none → hidden; `fix.kind == 'commands'`;
  `/api/health` stays 403 for non-local; help step `stay-current.rename` resolves via
  `help_state.state()`; `ext_health.js` render-smoke for the commands toggle.
- **Moved test:** the existing pycache test in `test_bob_update_bridge.py` now asserts
  `migrate_state()` deletes nothing and the sweep removes the orphan.

Gate cadence: implement rounds run only `tests.test_rename_sweep`, `tests.test_bob_update_bridge`,
the health/help tests (one module per process, `unset TRACKER_AUTH OR_KEY_CMD`); the full gate once
after `/branch-sync`, before the push; then restart (`make serve`) and `curl /api/health` locally to
see the row.

---

## 7. Sequencing

1. `rename_sweep.py` skeleton: `Roots`, `default_roots`, guards, report shape, `check()` with the
   KEEP + AUTO classifiers; hermeticity guard and check tests first (red: module missing).
2. Fold `pyc`: move `_purge_orphan_pycache` into the sweep (+ providers), drop it from
   `migrate_state`, retarget its test — lands before anything deletes more, so there is one deletion
   path from the start.
3. AUTO actions + `sweep()` + TOCTOU + report file; tests per category.
4. UPDATE (`wrapper-keycmd`, `moved-root`) and USER classifiers with commands.
5. Wiring: server status return, `rename-sweep` thread, gating; CLI `--migrate-state` /
   `--rename-check`.
6. Setup: health row, help step, `ext_health.js`, `.gitignore`, README sentence.
7. conventions.md texts (§5) in the same commit as the code they authorise.
8. Module tests green → `/branch-sync` → full gate → restart + curl → push the branch.

## 8. Risky spot and fallback

**Risk:** a destructive action on the wrong target — the `legacy-server-dup` bootout killing the
only running server job, `old-index`/`old-bundle` deleting something still in use, or a classifier
matching the checkout's own `ai-tracker` directory name and flagging everything. **Mitigations:**
exact-path classifiers (substring trap test); our-vs-foreign by plist WorkingDirectory realpath;
`XPC_SERVICE_NAME` + `launchctl print` before any server bootout and no sweep in a start that
re-registered; live-port probes before deleting index/bundle; re-lstat signature before every
action. **Fallback:** `BOB_RENAME_SWEEP=0` turns the sweep off while keeping the check (Setup still
lists everything); an item that keeps failing is surfaced after `FAIL_LIMIT` starts as a user item
with its exact command; every sweep action is a `bob: sweep …` line in the service log, and the
LaunchAgent actions reuse the already-reviewed `_remove_legacy_jobs`. If `legacy-server-dup` proves
fragile in review, drop it to a USER item (`foreign-legacy-plist` command) — the re-register path
already covers the common case.

## 9. Not covered (and why)

- `~/.claude/jobs/*/state.json` respawnFlags naming `<old repo>/aitracker/gateway-settings/…` after
  a checkout-dir rename: Claude-owned files; the symlink and `_legacy_gateway_settings_path` cover
  the no-dir-rename case.
- A `com.bob.server` plist whose WorkingDirectory vanished after a dir rename: launchd cannot start
  Bob there, so no sweep can run; `make serve` re-installs it (runbook).
- Installed PWA names: browser-owned; the manifest already says Bob.
- Bundle and `uv tool` installs have no in-app Update; the check reports a `uv tool` install when a
  package-checkout Bob runs, nothing more.

---

## Decisions for the user

1. **Delete the old `aitracker/index.db*` cache (~455 MB here) once `bob/index.db` exists?**
   Recommend **yes**: it is a rebuildable cache, the guards exclude a live old server, and it
   reverses the current exception's "never deleted" clause only for this case.
2. **Delete the old logs (`~/Library/Logs/ai-tracker-*.log`) and the old bundle `dist/tracker.py`?**
   Recommend **yes**: logs only after every legacy plist is gone plus a 7-day grace (so a failed
   re-register still has its log), the bundle only when `dist/bob.py` exists and it is not running;
   otherwise each is reported instead.
3. **Read user files outside the app (shell profiles, `~/.claude/CLAUDE.md` + `rules/`,
   `.git/config`, `~/.claude/projects` memory dir names) to report old-name references?**
   Recommend **yes**, report-only with file + line numbers and key names, never text or values — or
   say "skills symlinks only" to keep the read scope to `~/.claude/skills`.

---

## Amendment 1 (user answers 2026-12-29)

Delta on top of the base plan above, which an implementer is already building. Nothing in the base
plan is removed: every section stays, and this amendment only adds to it or narrows its "never edit"
wording where the user widened the scope. **Binding constraint (user):** extend the Update and
restart button's current behaviour and remove none of it (checklist in A8).

User answers (verbatim):
1. *"1 the update and restart does initiates that and notifies the search engine to built a new one for it"*
2. *"1 and notify the log engine"*
3. *"1 and link and rename to the new name as well"*
4. *"1 and have a check which checks the current one is alive and kicking, for this check you can have them running in the background if anything comes up then refresh it with the new one"*

### A1. Decision 1 — delete the old index, then wake the indexer

- Base `old-index` stays as planned (delete `aitracker/index.db*` only once `bob/index.db` exists).
  When the new one does not exist yet (the old cache was kept, e.g. its WAL was non-empty),
  `tindex` builds `bob/index.db` from scratch on its first loop (it already sweeps immediately on
  `start()`), and a later start's check finds `old-index` and deletes it. No second indexer.
- **Wake-up (new, minimal):** `bob/tindex.py` `start()`'s loop ends with `time.sleep(_INTERVAL)`
  (30 s) and has no trigger. Add `_WAKE = threading.Event()` and `def wake(): _WAKE.set()`. The loop
  becomes `_WAKE.wait(_INTERVAL); _WAKE.clear()`: identical cadence when nobody calls `wake()`, an
  immediate sweep when someone does. `wake()` before `start()` is a no-op (the first loop sweeps at
  once anyway); it starts no thread and no second indexer.
- `rename_sweep.run_at_start` calls `sys.modules.get("bob.tindex").wake()` (bundler-safe lookup)
  after a sweep that removed `old-index`, and after any start whose migration moved `index.db`.
  The `rename-sweep` thread starts after `ix.start()` in `run()` (it already starts after
  `start_worker()`), so the wake always reaches a running worker.
- Tests: `tindex.wake()` makes the worker sweep within 1 s instead of 30 s (patched `_INTERVAL` =
  10 s, a counting `sweep` stub); without `wake()` the cadence is unchanged; `run_at_start` calls
  `wake` exactly once after an `old-index` removal and never when nothing was removed.

### A2. Decision 2 — delete the old logs and bundle, and record it in Bob's log

- Base `old-logs` (7-day grace, only after every legacy plist and `.bob-bak` is gone) and
  `old-bundle` stay as planned.
- **Bob's own log** is its stamped stderr (`util.stamp_streams`), which the service's
  `StandardErrorPath` sends to `~/Library/Logs/bob-server.log`. Every sweep action already logs one
  line; the amendment fixes their format so it never collides with `util.SweepLog`'s
  `bob: sweep worker=…` lines: `bob: rename-sweep <id> <action> [<path>]` (path for a deleted or
  edited file; never contents), plus a `recent` entry in `bob/rename_sweep.json` (base plan). A
  deletion of an old log names the log's path and its size in bytes.
- **New service logs go to the new paths:** already true. `schedule.launchd_plist()` uses
  `sched_log_path()` = `~/Library/Logs/bob-pending.log` and `service_plist()` uses `svc_log_path()`
  = `~/Library/Logs/bob-server.log`, for both `StandardOutPath` and `StandardErrorPath`. Only the
  legacy plists write `ai-tracker-*.log`. The A4 watcher treats a `com.bob.*` plist whose
  `StandardOutPath`/`StandardErrorPath` differs from those paths as drift and repairs it, and a
  test pins both plist builders to the `bob-*.log` paths.
- Tests: the log line format (one line, path + size, no content); `service_plist()` and
  `launchd_plist()` log paths; the deletion lands in `recent`.

### A3. Decision 3 — rename and re-link user-owned items (new class `edit`)

New class between `update` and `user`: **`edit`** = a user-owned item the sweep may change, under
the rails below; anything a rail refuses falls back to the base plan's `user` item with its command
(so the base plan's report-only path is the fallback, not removed). `CLASSES` becomes
`("auto", "update", "edit", "user", "keep")`; the Setup row's "Cleaned N" counts edits too.

**Shared rails for every `edit` write** (`rename_sweep._safe_rewrite(path, transform)`):
1. `os.lstat`: a regular file owned by this user, `st_nlink == 1`, not a symlink. A symlinked file
   (dotfile managers; `~/.claude/rules/*.md` that link into a repo, which the user's own rules say
   change only through that repo's PR) is never written: it stays a `user` item.
2. Read ≤ 256 KiB; `transform(text) -> (new_text, count)`; `count == 0` or `new_text == text`
   → no write, no backup.
3. Backup next to the file: `<file>.bob-bak-<YYYYmmddTHHMMSS>`, opened
   `O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW` with the original's permission bits (so a 0600 file gets a
   0600 backup), written and fsynced before anything else.
4. New content into `<dir>/.<name>.bob-tmp-<pid>` (`O_EXCL|O_NOFOLLOW`, `fchmod` to the original
   mode, fsync), then re-`lstat` the original and compare dev/ino/size/mtime with step 1: changed →
   delete the temp, skip ("changed while editing"). Else `os.replace(tmp, file)`.
5. Shell profiles only: before the replace, `zsh -n <tmp>` for zsh files and `bash -n <tmp>` for
   bash/sh files (`update._run`, 10 s, no shell, stdin closed); a non-zero exit deletes the temp and
   reports. Fish files are report-only.
6. One log line `bob: rename-sweep edit <path> <count> replacements (backup <basename>)`; never the
   text. Known limit: `os.replace` creates a new inode, so extended attributes on the original are
   not carried over (stdlib has no `listxattr` on macOS); the backup keeps the original bytes.

**Items:**

| id | Action | Extra rails |
|---|---|---|
| `skill-link` (was `user`) | for each of `bob-gap`, `bob-push`, `bob-add-contributor`: when `~/.claude/skills/<new>` does not exist (`lexists` false) and its target dir exists with a `SKILL.md`, `os.symlink(<repo>/.claude/skills/<new>, ~/.claude/skills/<new>)`. Then, and only if `os.path.realpath` of the new link is that dir and it has `SKILL.md`, `os.unlink` the old `~/.claude/skills/tracker-*` **symlink** | the old entry must be a symlink whose `readlink` resolves into `<repo>/.claude/skills/tracker-*` (dangling allowed); a real dir or a link elsewhere is never removed; an existing `bob-*` entry is never replaced |
| `local-skill-dir` (was `user`) | when `<repo>/.claude/skills/bob-push` (or `bob-add-contributor`) is missing and `tracker-push` (or `tracker-add-contributor`) is a real untracked dir: `shutil.copytree(src, dst + ".bob-tmp", symlinks=True)`, then in the copy's `SKILL.md` replace the exact tokens (`tracker-push`→`bob-push`, `tracker-gap`→`bob-gap`, `tracker-add-contributor`→`bob-add-contributor`), then **revert** `example-org/bob` (as a whole repo slug, `example-org/bob(?![\w.-])`) back to `example-org/ai-tracker` (the archived example-org repo keeps its name), then `os.rename` the temp dir to `dst`. The `tracker-*` source dir is left untouched (user-owned; nothing deleted) | source not a symlink, owned by this user; `dst` absent; `SKILL.md*` backups in the source are copied as they are; runs before `skill-link` so the new link has a target |
| `claude-md` (was `user`) | `~/.claude/CLAUDE.md` and `~/.claude/rules/*.md`: replace only `(?<![\w-])tracker-(gap\|push\|add-contributor)(?![\w-])` with `bob-\1`, and, only when `moved-root` is active (the checkout dir was renamed), the exact old checkout path string `<parent>/ai-tracker` followed by `/` or end of token with `<repo>` | shared rails; symlinked rules files stay `user` |
| `shell-profile` (was `user`) | non-comment lines of `~/.zshrc ~/.zprofile ~/.zshenv ~/.bashrc ~/.bash_profile ~/.profile`: replace `\bTRACKER_(<KNOWN>)\b` with `BOB_\1`, where `<KNOWN>` is the closed set of names Bob reads through `config.env()` (`rename_sweep.KNOWN_ENV`, pinned by an AST test that collects every literal passed to `config.env(`) | a name whose `BOB_` form is already assigned in that file is skipped and reported (no duplicate exports); shared rails incl. the `-n` syntax check; fish stays `user` |
| `git-remote` (was `user`) | remote **`personal` only**, URL whose repo segment is `ai-tracker` or `ai-tracker.git`: new URL = same with segment `bob`. Run `git ls-remote --heads <old-url> main` and `git ls-remote --heads <new-url> main`; only when both succeed and return the **same** `refs/heads/main` sha (i.e. GitHub resolves both to one renamed repo, not an unrelated `bob` repo) run `git -C <repo> remote set-url personal <new-url>` | at most once per 24 h (stamp in `rename_sweep.json`); `update._run` with `GIT_TERMINAL_PROMPT=0`, `GIT_SSH_COMMAND="ssh -o BatchMode=yes"`, `-c credential.interactive=never`, 20 s timeout, `GIT_DIR`/`GIT_WORK_TREE` removed; any failure or mismatch keeps the base `user` item ("rename the GitHub repo first"); other remotes (the archived example-org one) are never touched |
| `projects-slug` | unchanged: **report only** (a moving project key is out of scope) | — |
| `launch-json`, `uv-tool`, `kept-state`, `foreign-legacy-plist`, `reregister-failed`, `wrapper-edited` | unchanged: report only | — |

Sweep order: `local-skill-dir` → `skill-link` → `claude-md` → `shell-profile` → `git-remote`
(network last, so a slow remote never delays the local fixes).

### A4. Decision 4 — remove `com.aitracker.pending`, and watch the `com.bob.*` jobs

- Base `legacy-pending` stays (boot out and remove `com.aitracker.pending.plist` for this checkout
  once `com.bob.pending` is installed).
- **Service watch (new)**, `bob/schedule.py` `watch_once(run=subprocess.run, now=None) -> dict`,
  plus `bob/server.py` `_autoinstall_thread`: after its existing single `autoinstall_once()` call
  (unchanged, still first), it loops `watch_once()` every `SERVICE_WATCH_INTERVAL` (default 1800 s,
  first run 120 s after start, so the re-register helper and the sweep finish first) while the
  process lives. Kill switch `BOB_SERVICE_WATCH=0`. Never in a test run (`_under_test()`), never off
  darwin, never when `_svc_refusal` refuses (worktree, temp python, non-loopback), so it only acts
  from the primary checkout.
- **What it checks** (cheap: two plist reads + two `launchctl print` calls per interval):
  - `com.bob.pending`: plist exists; `ProgramArguments == [<existing executable>, "-m", "bob",
    "--pending", "--if-due"]`; `WorkingDirectory == _root()`; both log paths ==
    `sched_log_path()`; `launchctl print` rc 0. Opt-out (`.bob-sched-optout` or the legacy one)
    → nothing to check, status `opted out`.
  - `com.bob.server`: only when its plist exists (an uninstalled service is never installed by the
    watcher): `ProgramArguments == [<existing executable>, "-m", "bob", "--service"]`,
    `WorkingDirectory == _root()`, both log paths == `svc_log_path()`, `Label == SVC_LABEL`, and
    `launchctl print` rc 0 with a `state`.
- **Repair** (through the existing install functions only):
  - pending drift or not loaded → `sched_install(run)` (the existing path: writes the plist, removes
    the legacy pending job, bootout + bootstrap of the pending label only — never touches the server).
  - server drift **while this process is the service** (`config.SERVICE` and
    `XPC_SERVICE_NAME == "com.bob.server"`) → `svc_install(*svc_baked())`, which in-service writes
    the plist atomically and returns 3; the watcher does **not** call `svc_spawn_deferred`, so the
    running job is never booted out by itself. The corrected plist takes effect at the next load
    (login, Config → Reinstall, or the next KeepAlive restart after a bootout); the Setup row says
    "plist refreshed; takes effect at next restart". A service cannot safely reinstall its own
    running job, so it never tries.
  - server plist present but **not loaded**, and this process is not the service → `svc_install(
    *svc_baked())` (bootout + bootstrap) only when no listener answers on the baked port
    (`config._listening_state_port`-style 1 s connect); when one does (e.g. a foreground `make serve`
    on the same port), report only, because the bootstrapped job would sit waiting for the port.
  - loaded but crash-looping (non-zero `last exit code` on two consecutive watches) → report only:
    a reinstall cannot fix a crash.
- **Order and guards** against the bridge: the watcher does nothing while
  `schedule.legacy_service_pending()` is true, while a `com.aitracker.server.plist` or
  `com.bob.server.plist.bob-bak` exists, while `com.bob.server.plist.failed` exists (that marker is
  the bridge's retry guard and `svc_install` deletes it — the watcher must not), in a start that
  re-registered the service, and within 120 s of start.
- **Rate limit** (persisted in the app-owned, gitignored `bob/service_watch.json`, 0600, via
  `store._update_json`): at most one repair per job per hour and three per job per 24 h; past the
  limit the job's status becomes `repair paused` with the command (`make service-reinstall` /
  `make pending-install`) and nothing is retried until a successful check resets the counter.
  Each repair and each failure logs one `bob: service-watch <label> <action>` line.
- **Setup status:** `watch_once` hands `health.note_service_watch({label: {ok, state, detail}})`
  (states and short text only, never paths or pids, like `note_service`); `health.checks()` adds a
  `service-watch` row (`fix` dialog Server). The existing `service` row is not changed.
  `help_content` "keep-running" guide gains an optional step
  `{"id": "watch", "check": ("health", "service-watch")}`.

### A5. Tests added (each red before its fix; implementer reverts one branch at a time)

- **A1** wake: see A1.
- **A2** log line format, plist log paths, deletion in `recent`.
- **A3** per item: link created then old link removed only after the new one resolves; an existing
  `bob-*` entry kept; a real `tracker-*` dir never removed; copytree + token replace + the
  `example-org/bob` → `example-org/ai-tracker` revert (fixture with both strings) and the source left
  byte-identical; `claude-md` replaces `tracker-gap` but not `stack-gap`/`tracker-gapless`, a
  symlinked rules file is untouched and reported; `shell-profile` renames only known names on
  non-comment lines, skips a name whose `BOB_` form exists, refuses a temp that fails `zsh -n`
  (stub), never logs the value (fixture `s3cret-XYZ` absent from logs and report);
  backup exists with the original mode (0600 case and 0644 case) and original bytes; a second sweep
  makes no write and no second backup; a hard-linked file is refused; a concurrent change between
  read and replace is skipped; `git-remote` with a fake `git` on PATH: mismatched shas → no
  `set-url`, matching → `set-url personal` once, an example-org remote never touched, second run
  within 24 h makes no network call.
- **A4** watch: healthy jobs → no install call; pending drift → `sched_install` once; server drift
  in-service → `svc_install` called, `svc_spawn_deferred` never called, no `bootout` of
  `com.bob.server` in the fake run log; not loaded + port free → bootstrap; not loaded + port busy →
  report only; `.failed` / legacy plist / `.bob-bak` present → no action and `.failed` survives;
  rate limit (4th repair in 24 h refused, status `repair paused`); no plist → never installs the
  server; opt-out → never installs pending; crash loop → report only; the `autoinstall_once()`
  call still runs first and once.
- **Hermeticity (extends the base guard):** every A3/A4 test runs with `HOME` set to a temp dir
  (so `expanduser`, `plist_path()`, `svc_plist_path()`, `_optout_path()` all resolve under it, giving
  a fake `~/Library/LaunchAgents`, `~/Library/Logs`, `~/.claude/skills`, `~/.zshrc`), a fake
  `launchctl`/`git`/`zsh` first on `PATH` that record argv and refuse anything unexpected, and the
  base plan's recorders on `os.unlink/rmdir/replace/symlink`, `shutil.rmtree/copytree`,
  `subprocess.run/Popen`. A module-level `tearDownModule` asserts that the real
  `~/Library/LaunchAgents`, `~/.claude/skills`, `~/.claude/CLAUDE.md` and `~/.zshrc` have the
  same `(ino, mtime_ns, size)` as at `setUpModule` (stat only, never read).

### A6. Exception text (conventions.md) — replaces/extends base §5

- In the base plan's new stale-name exception, **replace** *"It never deletes or edits anything
  under `~/.claude`, `~/.claude.json`, a shell profile, a git remote, …"* with: *"Outside the
  writes listed in the user-file exception below, it never deletes or edits anything under
  `~/.claude`, `~/.claude.json`, a shell profile, a git remote, a `litellm.yaml`, a
  `*.ai-tracker.bak`, `<repo>/aitracker/{__init__,__main__}.py`, `.bob-migrated` or the
  `gateway-settings` symlink."* and add: *"After a sweep that deleted `aitracker/index.db` (or a
  start whose migration moved `index.db`) it calls `tindex.wake()`, which only shortens the
  existing worker's wait; no second indexer starts."*
- **Add** after it:

> *"Exception (stale-name rename and re-link of user files, user-requested 2026-12-29: "1 and link
> and rename to the new name as well"): the `rename_sweep` SWEEP — same thread, gating and lock as
> the stale-name exception — may write these user-owned files, and only these: create the symlinks
> `~/.claude/skills/{bob-gap,bob-push,bob-add-contributor}` (only where no entry of that name exists,
> each pointing at `<repo>/.claude/skills/<same name>`, which must hold a `SKILL.md`) and then
> remove `~/.claude/skills/{tracker-gap,tracker-push,tracker-add-contributor}` only when it is a
> symlink resolving into `<repo>/.claude/skills/` and the new link resolves; copy
> `<repo>/.claude/skills/tracker-push` and `tracker-add-contributor` to `bob-push` /
> `bob-add-contributor` when those are missing (copytree with symlinks kept, into a temp dir then
> renamed), replacing in the copy's `SKILL.md` only the tokens `tracker-push`, `tracker-gap`,
> `tracker-add-contributor` and restoring `example-org/bob` to `example-org/ai-tracker`, and leaving
> the source untouched; in `~/.claude/CLAUDE.md` and `~/.claude/rules/*.md` replace only those three
> tokens with their `bob-` forms and, only after the checkout directory was renamed, the exact old
> checkout path; in `~/.zshrc`, `~/.zprofile`, `~/.zshenv`, `~/.bashrc`, `~/.bash_profile` and
> `~/.profile` rename, on non-comment lines, `TRACKER_<NAME>` to `BOB_<NAME>` for the closed set of
> names `config.env()` reads, skipping a name whose `BOB_` form the file already assigns, and only
> when `zsh -n` / `bash -n` accepts the result; and run `git -C <repo> remote set-url personal <url>`
> with the `ai-tracker` repo segment replaced by `bob`, only after `git ls-remote --heads` on the old
> and the new URL (non-interactive: `GIT_TERMINAL_PROMPT=0`, ssh BatchMode, no credential prompt,
> 20 s, at most once per 24 h) both succeed and report the same `refs/heads/main` commit — the only
> outbound connection this exception adds, made by git with its own credentials. Every file write is
> to a regular file owned by this user with one link, never through a symlink, only when the result
> differs, after a backup `<file>.bob-bak-<timestamp>` created with `O_EXCL|O_NOFOLLOW` and the
> original's permission bits, through a same-directory temp file renamed over the original after
> re-checking that the original did not change. Each write is one stderr line naming the path, the
> replacement count and the backup name, never the text. A refused write stays a Setup-status item
> with the command for the user. The `~/.claude/projects` memory folders, `~/.claude.json`, fish
> config, other git remotes and every file not named here are never written."*

- **Amend** the LaunchAgents exception, after the base plan's stale-name paragraph:

> *"Also (user-requested 2026-12-29: "have a check which checks the current one is alive and
> kicking … if anything comes up then refresh it with the new one"): `bob/schedule.py`
> `watch_once()`, from the server's `sched-autoinstall` thread after its one `autoinstall_once()`
> call, first 120 s after start and then every `SERVICE_WATCH_INTERVAL` (default 1800 s), never in a
> test run, a linked worktree, with a temporary interpreter, a non-loopback HOST or when
> `BOB_SERVICE_WATCH=0`, may read `com.bob.{pending,server}.plist` and run `launchctl print` for both
> labels, and repair a drifted or unloaded job only through the existing `sched_install` (pending)
> and `svc_install` (server) with the baked port and host. It never installs a server job whose plist
> does not exist, never installs a pending job while an opt-out file exists, never calls
> `svc_spawn_deferred` and never boots out `com.bob.server` while this process is that job (it only
> rewrites the plist, effective at the next load), bootstraps an unloaded server job from another
> process only when nothing answers on its baked port, and does nothing while a
> `com.aitracker.server.plist`, `com.bob.server.plist.bob-bak` or `com.bob.server.plist.failed`
> exists or within a start that re-registered the service. Repairs are limited to one per job per
> hour and three per job per 24 h, recorded in the app-owned, gitignored `bob/service_watch.json`
> (0600); past the limit the job is shown as paused in Setup status with the command to run."*

### A7. Sequencing (after base step 4, before base step 5's wiring is finalised)

1. A2 log-line format into the base sweep (one constant) — trivial, lands with base step 3.
2. A1 `tindex.wake()` (+ test), then the `run_at_start` call — independent of everything else.
3. A3 rails `_safe_rewrite` + tests first, then items in sweep order; `git-remote` last.
4. A4 `watch_once` + rate-limit file + tests; then the `_autoinstall_thread` loop; then the health
   row and help step.
5. A6 conventions texts in the same commit as the code.
6. Module tests → `/branch-sync` → full gate once → restart + `curl /api/health` → push.

### A8. Current behaviour preserved — reviewer checklist

Each line must still hold, unchanged, after the amendment (verify against `d69606c`):
- Old pre-flight (`aitracker` alias imports `server/cli/config/page`, `apply_overrides`,
  `build_page`, `__version__`) passes; `python -m aitracker [--service|--pending --if-due|
  --migrate-state]` runs Bob.
- In-app Update: `git fetch` only on the user's press, `merge --ff-only <preflighted sha>`, no
  stash/reset/checkout; `restart_in_place` re-execs with the same argv; `bob-preflight-` temp dir
  removed in `finally`.
- `run()` order: `adopt_inherited` → `_auto_migrate_state` → `_auto_reregister_service` (service
  only) → `secure_config_file` → `apply_overrides` → `_page_response` → bind → workers. The new
  thread and the watcher start only after bind; nothing new runs before bind.
- Migration: same triggers, `migrate.lock`, 150 s legacy-lock poll, port refusal, no overwrite,
  marker, gateway-settings symlink + repair, index all-or-none, the loud "left behind" line,
  `_upgrade_created` after a config/mix move; CLI `--migrate-state` still prints its rows and the
  re-bake (sweep rows are appended after them).
- Re-register: `legacy_service_pending` conditions, `.bob-bak` rename + abort, deferred helper with
  retry, `.failed` on failure + restore, Config Install deleting `.failed` — the watcher never
  deletes `.failed` and never runs while the bridge's files exist.
- `autoinstall_once()` still runs once, first, on the same thread, with the same opt-out and
  worktree/temp/bundle refusals and log line.
- `svc_install` / `sched_install` / `svc_spawn_deferred` / `_remove_legacy_jobs` unchanged
  (reused, not modified).
- tindex cadence unchanged when `wake()` is not called (30 s), one worker, same lock and budgets.
- `/api/health` still local-only; the existing `service` row text and semantics unchanged; banner
  behaviour for existing rows unchanged.
- Compatibility KEEP list (impl.md + base plan §1) untouched: `TRACKER_*` fallback still read (the
  profile rename is additive), `AITRACKER_SERVICE_PID`, fences, `.ai-tracker.bak`, the `aitracker/`
  stand-in, the example-org remote and its `ai-tracker` name.
- Bundle installs: no sweep, no watcher (package-only modules; `svc_refusal` refuses the bundle).

### A9. Risks and fallbacks (added)

- **Shell profile edit breaks a login shell.** Rails: exact names only, non-comment lines, `-n`
  syntax check of the result, backup with the original mode, atomic replace. Fallback: the backup
  file plus the logged path; `BOB_RENAME_SWEEP=0` stops all sweep actions. Safer alternative if the
  reviewer objects: rewrite only lines matching `^\s*export\s+TRACKER_<NAME>=` and report any other
  use.
- **`git remote set-url` points at the wrong repo.** The identical-`main`-sha check across old and
  new URLs makes an unrelated `bob` repo fail closed; the network call is once a day at most and
  non-interactive. Fallback: the base report item.
- **The watcher fights the bridge or kills its own service.** It never runs while any bridge file
  exists or in a re-register start, never boots out the job it is, and is rate-limited.
  Fallback: `BOB_SERVICE_WATCH=0`; after the limit it only reports.
- **Skill copy duplicates or confuses names.** Only into a missing `bob-*`, via temp + rename; the
  `tracker-*` source and links are removed/kept per the link-after-resolve rule.
