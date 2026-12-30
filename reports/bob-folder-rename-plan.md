# Plan — Update and restart renames the checkout folder to `bobthebuilder` (+ repo links)

Branch: `chore/bob-visible-name` (worktree `…/ai-tracker/.claude/worktrees/bob-visible-name`).
Author: plan agent (opus), 2026-12-30. Read-only investigation; nothing in the repo was edited.
Sibling plan (do not duplicate): `reports/bob-visible-name-plan-r2.md` — note prefix, conventions
wording, comments, auto-editing bare "tracker" in user files. This plan only touches **old absolute
paths** and **repo URLs**; where both plans read the same user file (shell profiles, CLAUDE.md,
rules), this plan is report-only for path strings and r2 owns word edits.

## 0. Contract (user's words, verbatim) and verdict per clause

| Clause | Covered by |
|---|---|
| "can you also rename the repo folder and update the github repo with this name 'bobthebuilder'?" | GitHub: already done on this machine — `git remote -v` shows `personal git@github-personal:example-user/bobthebuilder.git`. Links/sweep target: §6. Folder: §2–§5. |
| Scope "Repo + folder only" — `example-user/bob` → `example-user/bobthebuilder`; `…/AIengg/ai-tracker` → `…/AIengg/bobthebuilder`; app name stays Bob, package/command stay `bob`; README/docs/pyproject links and the sweep's git-remote rewrite target updated in this branch. | §6 (links + remote target); package/command unchanged (no `bob/` rename, `pyproject.toml` `name = "bob"`, `[project.scripts] bob` untouched). |
| "Runbook, you run it" | §8 (runbook rewritten as the manual fallback / this-machine checklist). |
| "which I hope would rename the current folder where it is being installed and cloned, if not then make sure that update and restart button extends and does that even" | Today it does **not** (verified: `bob/update.py` `restart_in_place` re-execs the same argv in the same cwd; nothing renames a directory). §2–§5 add it: every user's first start of the new code (which Update and restart triggers) renames the checkout. |

**Feasibility verdict: feasible and safe enough, because a permanent compat symlink at the old
path keeps every un-rewritten reference working.** The rename itself is one `os.rename` on the same
filesystem (atomic, metadata only). Everything holding the old path is either rewritten by the
post-rename sweep or keeps resolving through the symlink. The only genuinely unrecoverable window
is a crash in the microseconds between the two `os.rename` calls (§9).

## 1. What exists today (read from the code)

- `bob/update.py` `restart_in_place(port, held)` (:347): `argv = sys.orig_argv or [sys.executable,
  "-m", "bob", *sys.argv[1:]]`, `_cloexec_all()`, `os.execv(sys.executable, argv)` — same pid,
  same cwd. **Stays unchanged**: the old image cannot know the new path (it is still running the
  pre-merge code), so the rename must run in the *new* image, which every Update produces anyway.
- `bob/server.py` `run()` (:1941): `adopt_inherited` → `config.SERVICE/BIND_*` →
  `_auto_migrate_state()` (:1954) → `_auto_reregister_service` (:1957) → `apply_overrides` →
  `bind` (:1967) → threads (`sched-autoinstall`, `service-watch`, `rename-sweep` :2001).
- `config._HERE = dirname(abspath(__file__))` (config.py:11) — the string every state path,
  `schedule._root()`, `update._root()` and `rename_sweep.default_roots()` derive from. It is frozen
  at import, so a process that renames its own checkout must re-exec to pick up the new string.
- `bob/rename_sweep.py`: `_c_moved_root` (:791) and `_c_projects_slug` (:1343) hard-code the old
  basename `ai-tracker` and **return [] when the old path exists** — with a compat symlink at the
  old path they would never fire. `_c_git_remote` (:1181) / `_a_git_remote` (:1871) rewrite only
  the remote named `personal`, final segment `ai-tracker` → `bob`, after `_ls_remote_main` on both
  URLs returns the same `refs/heads/main` sha, at most once per 24 h (`remote_check_at`).
  `_old_config_paths` (:464) feeds `_c_wrapper_keycmd`. `_sweep_refused` (:2240) refuses a linked
  worktree, `.claude/worktrees/`, temp roots.
- `bob/schedule.py`: plists carry `WorkingDirectory: _root()` and `PYTHONPATH=_root()`
  (`launchd_plist` :81, `service_plist`/`_svc_env` :320–335). `svc_install(port, host)` returns 3
  in-service (plist written, no reload). `_watch_server` / `_watch_pending` (:868 / :780) flag drift
  only when `realpath(wd) != realpath(_root())` — **a symlinked old `WorkingDirectory` is never
  drift**, so nothing would ever repoint the plists.
- `bob/models.py` `_legacy_gateway_settings_path` (:1572) matches by file basename + package-dir
  name (`aitracker`/`bob`) in any checkout — **already rename-proof**, no change.
- `bob/term_gate.py` `session_cwd` (:131) documents (verified on claude 2.1.280) that
  `claude --resume <sid>` finds the session **by id, not by cwd** — so the Claude project-slug
  change does not break resume; only per-slug **memory** and `~/.claude.json` per-project keys move.
- Providers label a session's project with `os.path.basename(cwd)` (claude.py:1972, :2223).
- No test pins `example-user/bob` today; README.md:24–25 is the only live link
  (`git clone https://github.com/example-user/bob.git` / `cd bob`). `pyproject.toml` has no URL.
- This machine: primary checkout `…/AIengg/ai-tracker` on `main`, 75 registered worktrees
  (72 under `.claude/worktrees/`, siblings `ai-tracker-opencode`, `ai-tracker-tests`), git 2.54.

## 2. Where the rename runs, and why

**A pre-bind step in the new image: `bob/folder_rename.py` `run_at_start(service)`, called from
`server.run()` right after `adopt_inherited(...)` / `config.SERVICE` / `BOB_SERVICE_PID` and
BEFORE `_auto_migrate_state()`.** It renames, places the compat symlink, writes the ledger,
`chdir`s and **re-execs** the same argv from the new path. The second image starts clean: its
`_HERE`, `_root()`, `sys.path[0]` are the new path, and migration, re-registration, bind and every
thread see only the new path.

Why there and not elsewhere:
- *Not in `update.py`*: the old image runs old code (no knowledge of the target), and Update is not
  the only way the new code first starts (launchd restart, `make serve`, login). Brief: keep
  `update.py` unchanged — achieved.
- *Not after the bind / on a thread*: request threads, `tindex`, the pending worker and the term
  modules would all hold old-path strings; the bound socket would have to be handed over or closed
  for a re-exec. Before the bind nothing is running and the port is free (the previous image's
  socket died at its exec).
- *Not in the detached deferred helper*: it is a `/bin/sh` launchctl helper; giving it directory
  writes widens a shell script with no guards and no tests.
- *Before `_auto_migrate_state`*: a pre-rename user's migration re-bakes created wrappers' KEYCMD
  from `_HERE`; running it after the rename bakes the final path instead of the old one.
- *After `adopt_inherited`*: honours its "FIRST, before any thread or subprocess" comment;
  `adopt_inherited` is exec-safe (it adopts children born before the image's `_STARTED`; the second
  image re-adopts the same ones).
- Only `server.run()` calls it: the pending job (`--pending`), `--selfcheck`, the Update
  pre-flight (imports only, never `run()`), and tests never rename.

The re-exec is the second exec in a row after an Update (~1 s of imports). A failed exec is not
fatal: the first image keeps running with cwd = new path and `_HERE` = old path, which resolves
through the symlink; the next start finishes the job (idempotent — §3 skip rule).

## 3. Gate — refuse / defer / skip (all checked before any write)

`plan(roots) -> {"action": "rename"|"skip"|"refuse", "reason": str, "old": str, "new": str}`,
read-only. `roots` is a small injectable struct (like `rename_sweep.Roots`) so tests drive it.

Skip (silent, no ledger write):
1. `schedule._under_test()`, `config.env("FOLDER_RENAME") == "0"`, bundle (`bob/__init__.py`
   missing), `os.name == "nt"` (Windows refuses a rename while the process's cwd is inside; a
   report row says so instead — see "refuse" #9 for the row).
2. `basename(realpath(repo)) == "bobthebuilder"` — already done (loop guard for the re-exec, and
   for a process started via the old symlink path: compare the **realpath** basename).
3. `basename(realpath(repo))` not in `OLD_NAMES = ("ai-tracker", "bob")` — a folder the user named
   themselves is left alone (decision D1).

Refuse (ledger `state: "refused"` + reason; Setup row with commands; retried every start, cheap):
4. `<repo>/.git` is not a directory (linked worktree or not a git checkout), or
   `git -C <repo> rev-parse --show-toplevel` (read-only, `update._run`, 10 s, `update._git_env()`)
   is not `realpath(repo)`.
5. Path under `.claude/worktrees/`, a temp root (`schedule._is_temp`), `~/Library/Mobile
   Documents`, or `~/Library/CloudStorage` (a file-provider move re-syncs the whole tree).
6. `os.path.lexists(<parent>/bobthebuilder)` — target exists (incl. a dangling symlink). Never
   merged, never overwritten.
7. `<parent>` not owned by this uid or not writable (`os.access(parent, W_OK|X_OK)`).
8. Git busy: any `<repo>/.git/index.lock` or `<repo>/.git/worktrees/*/index.lock` exists (defer).
9. Another live Bob on this checkout: a port file `<repo>/bob/port`, `<repo>/aitracker/port`,
   `<repo>/dist/port` names a port that accepts a loopback connect (reuse the logic of
   `rename_sweep._port_file_live`, :202). This image has not bound yet, so any listener is someone
   else (a foreground `make serve` beside the service, a second dashboard).
10. Not the owner of the checkout's service: `service is False` **and**
    `~/Library/LaunchAgents/com.bob.server.plist` exists with `WorkingDirectory` resolving to this
    checkout. (A foreground start while the service owns the checkout must not move it.)
11. Ledger `paused` (5 failed `os.rename` calls; §4).

**Not** a refusal (deliberate): a dirty work tree (contents are untouched); live Claude sessions or
shells whose cwd is inside the checkout, including `.claude/worktrees/*` (decision D2). Their cwd
follows the inode; their old-path strings resolve through the symlink; `claude --resume` is
id-based (term_gate.py:139). Bob's own terminals are already closed by Update ("N open terminals
will close").

## 4. The rename step (exact sequence) — `bob/folder_rename.py`

```python
TARGET = "bobthebuilder"
OLD_NAMES = ("ai-tracker", "bob")
MAX_FAILURES = 5

class Roots:            # repo, parent, home, agents (LaunchAgents dir), uid, service
    ...
def default_roots(service: bool) -> Roots | None
def plan(roots: Roots) -> dict                        # §3, read-only
def rename(roots: Roots, now: float | None = None) -> dict   # §4 steps 1–5, no exec
def run_at_start(service: bool) -> dict | None        # plan → rename → _reexec; never raises
def _mapped(value: str, old: str, new: str) -> str    # old or old+sep prefix → new
def _reexec(old: str, new: str) -> None               # step 6
def status() -> dict                                  # Setup row (ledger + plan, read-only)
def run_cli(check_only: bool = False) -> int          # `python3 -m bob --rename-folder [--check]`
```

`rename()`:
1. `old = realpath(repo)`, `parent = dirname(old)`, `new = join(parent, TARGET)`,
   `link_tmp = join(parent, ".bobthebuilder-link-%d" % os.getpid())`.
2. `os.symlink(TARGET, link_tmp)` (relative target, so the link survives a move of `<parent>`).
3. `os.rename(old, new)`. On error: unlink `link_tmp`, ledger `failed` (+1 `failures`, `reason`
   = `errno` name only), `paused` at `MAX_FAILURES`; return.
4. `os.rename(link_tmp, old)` — the old path becomes the **permanent** compat symlink. On error:
   `os.rename(new, old)` (roll back), unlink `link_tmp`, ledger `failed`; return.
5. Ledger `bob/folder_rename.json` (written at the **new** path explicitly:
   `join(new, "bob", "folder_rename.json")`, via `store._update_json`, then `os.chmod(…, 0o600)`):
   `{"v": 1, "state": "done", "from": old, "to": new, "logical_from": abspath(repo), "at": now,
   "failures": n, "reason": ""}`. Paths and codes only. `logical_from` is the path the user/plists
   spelled (differs from `from` when `<parent>` itself sits behind a symlink); the sweep treats
   both as old roots.

`_reexec(old, new)` (step 6):
- `argv = [_mapped(a, old, new) for a in (getattr(sys, "orig_argv", None) or [sys.executable,
  "-m", "bob", *sys.argv[1:]])]` — maps a script-path start (`python /…/ai-tracker/bob/__main__.py`)
  as well as `-m bob` (unchanged).
- `PYTHONPATH` entries mapped the same way (the launchd plist sets `PYTHONPATH=<old root>`).
- `os.environ["BOB_FOLDER_RENAMED"] = new` (log/diagnostic only; the §3 #2 skip is the real guard).
- `os.chdir(new)`; flush stdio; `update._cloexec_all()`; `os.execv(sys.executable, argv)`.
- On exception: one stderr line `bob: folder rename: re-exec failed: <Type>`; return (keep running).

Log lines (stderr, no file contents): `bob: checkout renamed <old> -> <new> (compat link kept)`,
`bob: folder rename skipped: <reason>` (refusals only, not skips).

`server.run()` addition (between the `BOB_SERVICE_PID` line and `_auto_migrate_state()`):

```python
fr = sys.modules.get("bob.folder_rename")     # bundler-safe lookup; the bundle has no rename
if fr is not None:
    fr.run_at_start(service)                  # may os.execv; returns when nothing moved
```

and `from . import folder_rename` next to `from . import rename_sweep` in `bob/cli.py:7` (so the
module is in `sys.modules` before `run()`), mirroring rename_sweep's bundle treatment in
`scripts/bundle.py` (grep its module list before editing). `bob/config.py`: `FOLDER_RENAME_FILE =
os.path.join(_HERE, "folder_rename.json")` next to `RENAME_SWEEP_FILE` (:120). `.gitignore`:
`bob/folder_rename.json`. CLI: `--rename-folder` (runs `rename()` and prints; never execs; refuses
while a service owns the checkout, so the manual route is stop → rename → reinstall) and
`--rename-folder --check` (prints `plan()`).

## 5. Everything that holds the old absolute path, and how each is handled

The compat symlink is the floor for every row: it keeps the old string resolving. "Fix" columns are
what this plan additionally does so the old path can, in principle, be dropped later (it is never
dropped automatically).

| Holder | Fix | Where (code) | Kind |
|---|---|---|---|
| Running process cwd / argv / `_HERE` / `sys.path` | chdir + re-exec with mapped argv and `PYTHONPATH` | `folder_rename._reexec` | auto, pre-bind |
| `com.bob.server.plist` `WorkingDirectory`, `PYTHONPATH` | service-watch treats `wd != _root()` **and** `realpath(wd) == realpath(_root())` as drift → existing `svc_install` (in-service: rc 3, plist rewritten, effective at next load; never boots itself out). Until next load, KeepAlive respawns use the old wd through the symlink. | `schedule._watch_server` (:868 drift block) | auto, existing repair path |
| `com.bob.pending.plist` same fields | same drift rule → existing `sched_install` (bootout/bootstrap of the pending job, not us) | `schedule._watch_pending` (:780 drift block) | auto, existing repair path |
| Registered git worktrees (72 nested + 2 siblings here) | `git -C <new> worktree repair <path>…` with each registered path from `git worktree list --porcelain` mapped `<old>/…` → `<new>/…` (siblings passed unmapped so their `.git` files point at the new main gitdir). **No `--relative-paths`**: it sets `extensions.relativeWorktrees`, which git < 2.48 cannot read — unacceptable for an automatic step on other users' machines. ≤100 paths per call, 60 s each, only paths that exist (missing ones are left for pending's prune). Holds `update._pending_lock()` non-blocking (skip this start if busy) so it never races pending's `worktree remove/prune`. | new sweep classifier `worktree-repair` (check: bounded reads of `<new>/.git/worktrees/*/gitdir`, ≤ 200 files, items when a gitdir starts with an old root) + action `_a_worktree_repair` | auto, sweep |
| `~/.claude/settings.json` hook commands (3 here: SessionStart, Stop, UserPromptSubmit `…/hooks/drain-notes.py`) | replace only the exact string `<old>/hooks/drain-notes.py` (and `logical_from` form) with `<new>/hooks/drain-notes.py`; JSON must parse before and after; existing user-file guards (`_safe_rewrite`, `.bob-bak-<ts>` backup, `O_EXCL|O_NOFOLLOW`, edited-once). Any other old-root string in the file: report-only. | new classifier `settings-hook` + action using `_safe_rewrite` (:347) | auto (decision D3) |
| `~/.claude/skills/*` symlinks into `<old>/.claude/skills/<n>` (bob-gap, bob-push …) | relink to `<new>/.claude/skills/<n>` when that dir holds `SKILL.md`: `os.symlink(new_target, <link>.bobtmp)` + `os.replace`. Links not into the old root untouched. | extend `_c_skill_link`/`_a_skill_link` (:898/:1696) with a `relink` fix | auto, sweep |
| uv tool `bob` (receipt `<uv tools>/bob/uv-receipt.toml` naming the old dir; editable `.pth`) | report-only: `uv tool install --force [--editable] <new>` (editable when the receipt says so). The tool keeps working through the symlink. | extend `_c_uv_tool` (:1327) to read the `bob` receipt too | user row |
| Shell profiles, `~/.claude/CLAUDE.md`, `~/.claude/rules/*.md`, `.claude/launch.json` lines containing the old root | report-only `old-root:<path>` items with `path:line` and a `perl -pi.bob-bak -e 's#<old>/#<new>/#g' <file>` command. Word edits are r2's. | new classifier `old-root` over `_bare_paths(roots)` (:1246) | user row |
| `~/.claude.json` `projects["<old>…"]` keys (trust, local MCP servers, allowed tools) | report-only, with the runbook §11 python snippet (quit Claude first). Never auto: a live `claude` rewrites this file from memory; the existing rule says `~/.claude.json` is never written. Effect if ignored: Claude started at the new path may ask folder trust again and miss local-scope MCP servers; sessions started via the old path are unaffected. | new classifier `claude-json-projects` (read keys only, ≤ 8 MiB, same limit as providers/claude.py) | user row |
| Claude project slug (`~/.claude/projects/<slug(cwd)>`) — **memory** | create `~/.claude/projects/<slug(new)>/` (0700) and in it `memory` → `<slug(old)>/memory` (absolute symlink), only when the old memory is a real dir and the new slug has no `memory` entry. Works whichever path (logical or physical) Claude derives the slug from. Never move, copy or delete anything there; transcripts stay where they are (resume is id-based). Worktree sessions use the main checkout's memory slug, so one link covers them. | upgrade `_c_projects_slug` (:1343) from a `cp -R` user row to an `update` item + `_a_projects_slug` | auto (new exception) |
| Claude project slug — transcripts | none: old sessions stay under the old slug, new ones land under the new slug; Bob globs `PROJECTS/*/*.jsonl` so it lists both, without duplicates (no slug-dir symlink — that would double every session in every glob in providers/claude.py). | — | — |
| `bob/last_terms.json` cwd, `bob/mix.json` `sessions.*.cwd` | rewrite `<old>/…` → `<new>/…` | `_c_moved_root` (:791) generalised: old roots = ledger `from`/`logical_from` when `to` is this checkout and the old path is a symlink resolving to it, plus today's `<parent>/ai-tracker` heuristic; drop the "old root must not exist" condition in favour of "absent **or** a symlink to this checkout" | auto, existing action `_a_moved_root` |
| Created wrappers' baked KEYCMD `<old>/bob/config.json` | add `<old>/bob/config.json` to `_old_config_paths` (:464) → existing `wrapper-keycmd` items → `_a_wrapper_keycmd` → `models._upgrade_created()` | rename_sweep | auto, existing |
| Gateway settings paths in jobs' `respawnFlags` | none needed: `_legacy_gateway_settings_path` matches by basename + package dir in any checkout | models.py:1572 | — |
| `bob/index.db` (repo plan-file paths, derived) | none: cache; old strings read through the symlink. Known gap: a plan file edited before and after the rename can appear under both spellings (follow-up: realpath the key in `plans.py`). | — | known gap |
| Session list `project` label (`basename(cwd)`) | none in this plan: pre-rename sessions show `ai-tracker`, new ones `bobthebuilder`. Follow-up option: alias via the ledger at the shared list seam. | — | known gap |
| Live Claude sessions / shells with cwd inside (incl. this worktree) | none: they keep working (inode cwd + symlink). Not a refusal (D2). | — | — |
| `config.json` values that might name repo paths | none; not opened (app-owned, resolves through the symlink). | — | — |

**Is the symlink alone sufficient?** For *function*, yes — every row above keeps working without
the "Fix" column. It is not sufficient for *hygiene*: (a) plists and the service-watch would pin
the old string forever (realpath-equal, never drift); (b) `git worktree list` and pending's
classification would keep old spellings; (c) memory would split by slug for sessions whose slug is
derived from the physical path; (d) the old path could never be retired. Risks of the symlink: a
tool that `realpath`s gets the new path (fine — that is the real directory); a user who deletes the
symlink breaks every un-rewritten holder (the Setup row lists what still references it); Claude's
slug can diverge between sessions started at the old vs the new path (memory link covers it;
`~/.claude.json` keys are the remaining user row).

## 6. GitHub side and links (`example-user/bob` → `example-user/bobthebuilder`)

- **Remote rewrite target** (`rename_sweep._c_git_remote` :1181 / `_a_git_remote` :1871):
  - new URL: final segment `ai-tracker` → `bobthebuilder` (any owner, as today), and
    `example-user/bob` → `example-user/bobthebuilder` (owner-pinned: a generic `alice/bob` is someone
    else's repo and is never probed). One helper `_new_remote_url(url) -> str | None` used by both
    the check and the action (today they duplicate the regex).
  - editable remote: `personal` **or the remote the current branch tracks**
    (`branch.<b>.remote`, read from the same git config text) — every other user cloned with the
    README command and has `origin`, which today is report-only forever. Other remotes stay
    report-only.
  - keep the `_ls_remote_main` same-sha guard and 24 h rate limit; GitHub redirects old names, so
    both URLs answer with the same sha after a rename.
- `README.md:24–25` → `git clone https://github.com/example-user/bobthebuilder.git` / `cd bobthebuilder`.
- `pyproject.toml`: add `[project.urls] Repository = "https://github.com/example-user/bobthebuilder"`
  (there is no link today; optional — drop if you'd rather keep pyproject untouched).
- `docs/terminal-tiers-build-log.md:199,259` keep `example-user/bob` (historical log); `reports/` untouched.
- Help/Setup text: one sentence in the Update topic of `bob/help_content.py` — "Update and restart
  also moves the checkout folder to `bobthebuilder` and leaves a link at the old path." (grep
  `help_content.py` for the Update section first; user-visible strings say Bob.)
- **Guard test** (new, `tests/test_bob_rename.py`): README's clone URL is `example-user/bobthebuilder`
  and `cd bobthebuilder`; no tracked file outside `reports/` and `docs/terminal-tiers-build-log.md`
  matches `github\.com[/:]example-user/bob(?!thebuilder)\b` (via `git ls-files`).

## 7. Conventions — new exception texts (verbatim drafts for `.claude/rules/conventions.md` rule 6)

> *"Exception (checkout folder rename, user-requested 2026-12-30: "make sure that update and
> restart button extends and does that even"): `bob/folder_rename.py` — and only it — may rename
> this checkout's directory `<parent>/<name>` to `<parent>/bobthebuilder`, where `<name>` is the
> basename of the checkout's realpath and is `ai-tracker` or `bob`. It runs only from `bob/server.py`
> `run()` at process start, after `adopt_inherited` and before `_auto_migrate_state`, the bind and
> any thread or worker, or from the CLI `python3 -m bob --rename-folder`; never from a request
> handler, a poll, a thread, the pending job, a test run, on Windows, or when `BOB_FOLDER_RENAME=0`.
> It renames only when `<repo>/.git` is a directory and `git -C <repo> rev-parse --show-toplevel`
> (read-only, 10 s) is the checkout; the checkout is not under `.claude/worktrees/`, a temp root,
> `~/Library/Mobile Documents` or `~/Library/CloudStorage`; `<parent>/bobthebuilder` does not exist,
> not even as a symlink; `<parent>` is this user's and writable; no `index.lock` exists in
> `<repo>/.git` or `<repo>/.git/worktrees/*`; no port file under `<repo>` names a port accepting a
> loopback connection; this process runs with `--service` or no `com.bob.server.plist` for this
> checkout exists; and the ledger is not paused. It first creates the relative symlink
> `<parent>/.bobthebuilder-link-<pid>` → `bobthebuilder`, then `os.rename`s the directory, then
> `os.rename`s that link onto the old path, which stays a permanent symlink to the new directory; if
> the second rename fails it renames the directory back and removes the link. It never copies,
> deletes or overwrites a directory and never removes the compat symlink. It writes only the
> app-owned, gitignored `bob/folder_rename.json` (0600, via `store._update_json`; paths and error
> codes only), then `os.chdir`s into the new path and re-executes the same process
> (`os.execv(sys.executable, argv)`) with every argv element and `PYTHONPATH` entry that starts
> with the old path rewritten to the new one and fds ≥ 3 marked close-on-exec through
> `update._cloexec_all()`; a failed exec leaves the process running. A refusal writes only the
> ledger and is retried at the next start; after 5 failed renames (not refusals) it pauses and Setup
> shows the manual commands. No outbound network call is added."*

> *"Exception (post-rename repairs, same request): the `rename_sweep` SWEEP — same thread, gating
> and lock as the stale-name exception — reads the old checkout path only from
> `bob/folder_rename.json` (`from` / `logical_from`, when its `to` is this checkout and the old
> path is absent or a symlink resolving to it) and may: (a) rewrite `cwd` values in
> `bob/last_terms.json` and `bob/mix.json` `sessions` that start with the old path; (b) re-bake
> created wrappers naming `<old>/bob/config.json` through `models._upgrade_created()` under its
> guards; (c) while holding `update._pending_lock()` (non-blocking; skip when busy) run
> `git -C <repo> worktree repair <path>...` (never `--relative-paths`, at most 100 paths per call,
> 60 s, `update._git_env()`), passing each existing path `git worktree list --porcelain` reports,
> with an old-path prefix mapped to the new one — git then writes only `.git/worktrees/*/gitdir`
> and each listed worktree's `.git` file; (d) replace a `~/.claude/skills/<name>` symlink whose
> target starts with the old path by one to the same path under the new checkout, when that target
> holds a `SKILL.md` (made beside it, then `os.replace`d); (e) in `~/.claude/settings.json`,
> replace only occurrences of `<old>/hooks/drain-notes.py` with `<repo>/hooks/drain-notes.py`,
> under the user-file write guards of the stale-name rename exception (backup, `O_EXCL|O_NOFOLLOW`,
> re-check, edited once) and only when the result parses as JSON; (f) create
> `~/.claude/projects/<slug of the new path>/` (0700) and in it the symlink `memory` →
> `~/.claude/projects/<slug of the old path>/memory`, only when that is a real directory and the new
> slug has no `memory` entry — for this one symlink this supersedes the clause that the
> `~/.claude/projects` memory folders are never written; nothing under `~/.claude/projects` is moved,
> deleted or edited. The git-remote edit applies to `personal` or the remote the current branch
> tracks, and replaces a final `ai-tracker` segment, or `example-user/bob`, by `bobthebuilder`. Every
> other file naming the old path (shell profiles, `~/.claude.json`, `~/.claude/CLAUDE.md`, rules,
> `.claude/launch.json`, the uv receipt) is report-only. No outbound network call is added beyond
> the existing `git ls-remote` check."*

Amendments to existing texts (same commit):
- stale-name rename exception: "`git -C <repo> remote set-url personal <url>` with the `ai-tracker`
  repo segment replaced by `bob`" → "… set-url `<remote>` … replaced by `bobthebuilder`
  (`<remote>` = `personal` or the current branch's tracked remote)".
- service-watch exception: after "It repairs only a job whose plist `WorkingDirectory` is this
  checkout's root" add "(a `WorkingDirectory` that is a symlink resolving to this checkout counts,
  and is drift)".
- `CLAUDE.md` "App-owned state" line: add `folder_rename.json`.

## 8. Runbook update — `reports/bob-rename-runbook.md` (primary checkout)

Rewrite as "manual fallback + this-machine checklist"; sections to change:
- Header / "Paths used below": new checkout `…/AIengg/bobthebuilder`; note the automatic rename
  does §4, §5, §9, §10-links, §11-settings.json and §13 by itself on the first start of the new
  code; run the runbook only when Setup shows the folder-rename row refused/paused.
- §0 Land the branch: `/bob-push`, then **Update and restart** in the dashboard (this triggers the
  rename on this machine — the service owns the checkout).
- §3 GitHub: already renamed here (`personal` is `example-user/bobthebuilder`); keep only the verify
  line `gh repo view example-user/bobthebuilder --json name -q .name`.
- §4 Move: `mv …/ai-tracker …/bobthebuilder && ln -s bobthebuilder …/ai-tracker` (service stopped),
  or `python3 -m bob --rename-folder` from the old path.
- §5 Repair: mapped `git worktree repair` to `…/bobthebuilder/`; keep `--relative-paths` here only
  as an explicit opt-in for this machine (git 2.54); default absolute, same as the automation.
- §9 Memory: replace the move+sed with the automation's shape (new-slug `memory` symlink → old);
  keep the sed rewrite of memory *contents* as r2's concern.
- §10 Skill links → `…/bobthebuilder/.claude/skills/*`; §11 `~/.claude.json` keys and
  `settings.json` hooks → `…/bobthebuilder`; §13 `make service-reinstall` from the new path;
  §14 verify adds `readlink …/ai-tracker` (= `bobthebuilder`) and `python3 -m bob --rename-folder --check`.
- Rollback: `launchctl bootout gui/$UID/com.bob.server; rm …/ai-tracker && mv …/bobthebuilder
  …/ai-tracker; git -C …/ai-tracker worktree repair <mapped back>; make service-reinstall`, and
  delete `bob/folder_rename.json` so the next start doesn't think it is done (it would re-rename:
  set `BOB_FOLDER_RENAME=0` in the plist env if the rollback must stick).

## 9. Sequencing, tests, risky spot

**Release question: no later release needed.** The renaming code runs in the new image, which is
the same commit that carries every path-aware repair; the old image only fast-forwards and execs
(unchanged). Within the branch, land in this order so no bisect point renames without its repairs:

1. Commit A — repairs first (inert until a ledger exists): generalised `_c_moved_root`,
   `_old_config_paths`, `worktree-repair`, `settings-hook`, skill relink, `projects-slug` upgrade,
   `old-root` / `claude-json-projects` / uv rows; `_new_remote_url` + tracked-remote rule;
   service-watch symlink drift. Update the expected-change tests that pin `bob.git`
   (test_rename_sweep.py:1081; test_rename_sweep_edit.py:340, :354, :592, :638 → `bobthebuilder`).
2. Commit B — `bob/folder_rename.py`, `config.FOLDER_RENAME_FILE`, `.gitignore`, `server.run()`
   hook, CLI flags, health row (`bob/health.py`, next to the `rename` row :235: `folder-rename`,
   ok when done/skipped, commands when refused/paused).
3. Commit C — README, pyproject, help sentence, guard test, conventions exceptions, CLAUDE.md line.
4. Runbook rewrite (out of repo, primary `reports/`).

Tests (each proven RED by reverting the line it names; run only these modules during implement,
full gate once after `/branch-sync`; prefix `unset BOB_AUTH TRACKER_AUTH OR_KEY_CMD;`):
- `tests/test_folder_rename.py` (new; temp parent with a real `git init`, `Roots` injected, temp-root
  check patched off):
  1. renames `ai-tracker` and `bob`; old path is a symlink whose `readlink` is `bobthebuilder`;
     ledger `done`, mode 0600 — red: drop step 4.
  2. no-op for `bobthebuilder` (incl. started through the old symlink) and for `my-dash` — red:
     compare `abspath` instead of `realpath` basename.
  3. refuses (nothing moved) for: target exists, dangling-symlink target, `.git` file, path under
     `.claude/worktrees/`, `index.lock` present, a listening port file, a service plist for this
     checkout while `service=False`.
  4. second `os.rename` fails (patched) → directory back at the old path, no temp link, ledger
     `failed`, `failures` 1; five failures → `paused` and `plan()` refuses.
  5. `_reexec` maps `orig_argv` script paths and `PYTHONPATH`, keeps `-m bob`, calls `chdir(new)`
     then `execv` (patched) — red: skip the `PYTHONPATH` map.
  6. `server.run()` calls `run_at_start` before `_auto_migrate_state` and before `bind` (patch all
     three, record order) — red: move the call after the migration.
- `tests/test_rename_sweep.py` / `test_rename_sweep_edit.py` additions:
  7. moved-root with ledger + compat symlink present → items and rewrite (today returns []) .
  8. real repo + linked worktree under it, renamed with symlink → `worktree-repair` item; action
     makes `.git/worktrees/x/gitdir` name the new path and `git worktree list` show it; skipped when
     the pending lock is held.
  9. skill relink; settings.json hook rewrite (only the exact string, backup created, refused when
     the file is not JSON); projects memory link created, refused when the new slug has `memory`.
  10. remote: `…:acme/ai-tracker.git` → `acme/bobthebuilder.git`; `example-user/bob.git` →
      `example-user/bobthebuilder.git`; `acme/bob.git` untouched; `origin` editable when it is the
      branch's tracked remote, report-only otherwise.
- `tests/test_schedule*` (whichever holds watch tests): plist `WorkingDirectory` = symlink to root →
  drift → `svc_install` / `sched_install` called (mock `run`) — red: revert the drift condition.
- `tests/test_bob_rename.py`: the §6 guard test.

**Risky spot: the two renames and the next launchd spawn.** If the process dies between
`os.rename(old, new)` and `os.rename(link_tmp, old)` (microseconds; power loss or SIGKILL), the old
path is missing, and launchd's next KeepAlive spawn with the old `WorkingDirectory` fails — the
service cannot self-heal because it cannot start. Mitigations: the link is pre-created so the gap
is one syscall; the in-process failure path rolls back; the runbook's §4/rollback and the Setup row
(once anything starts) carry `ln -s bobthebuilder <old>`; `bob/folder_rename.json` is only written
after both renames, so a start that finds the new dir with no ledger and no old symlink logs
`bob: folder rename: compat link missing, run: ln -s bobthebuilder <old>` (a `plan()` check,
report-only). Secondary risk: `git worktree repair` on 75 worktrees with live sessions — idempotent,
writes only git's link files, and skipped entirely leaves everything working through the symlink.

## 10. Decisions you may want to overrule

- **D1 — which folders get renamed.** Plan: only a checkout whose folder is `ai-tracker` or `bob`
  (the names our clone instructions ever produced); a folder the user named themselves is left
  alone. Alternative: rename any checkout of this repo, whatever its name.
- **D2 — rename while Claude sessions/shells are live inside the checkout.** Plan: yes (the
  symlink keeps them working; deferring would never fire on a machine like this one, which always
  has sessions in `.claude/worktrees/`). Alternative: defer until no process has a cwd inside
  (an `lsof -a -d cwd` check), which may postpone the rename indefinitely.
- (Minor) **D3 — auto-edit `~/.claude/settings.json` hook paths** vs report-only (they work
  through the symlink either way).
