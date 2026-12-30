# Adversarial review r2: folder rename (71a0ba5) and grants (69253a7)

Reviewer: opus, read-only. Worktree `.claude/worktrees/bob-visible-name`, HEAD 69253a7, base personal/main 4f0f667.
Scope: `bob/folder_rename.py`, the `bob/server.py run()` hook, the launchd restart after the rename, the rename_sweep
repairs, the provider dedupe, requirement (b) session by session, the Phase 3 grant/code mismatches, CLAUDE.md:35,
and the runbook. I edited nothing. My only probes were hermetic scratch scripts under
`/private/tmp/claude-501/s/763579857901/scratchpad/r2f/` (temp dirs only; nothing touched the real ~/.claude,
LaunchAgents or checkout).

## Tests run (`unset TRACKER_AUTH BOB_AUTH OR_KEY_CMD; python3 -m unittest tests.<m>`)

| module | result |
|---|---|
| test_folder_rename | 7 OK |
| test_rename_sweep | 49 OK |
| test_rename_sweep_edit | 27 OK |
| test_provider_index | 9 OK |
| test_service_watch | 23 OK |

All five pass. None of them covers H1, M1, M2, L1 or L2 below. My probes showed M1, M2, L1 and L2 are live on
this HEAD.

Counts: **1 high, 5 medium, 8 low, 1 unproven.**

---

## HIGH

### H1. The Claude project-slug move is cut off from the folder rename, so the new slug can be created first and is then never moved

- **Defect.** `folder_rename.run_at_start` (bob/folder_rename.py:379-393, called at bob/server.py:1955-1957)
  renames the checkout before the bind and re-execs. The slug move happens elsewhere: `_a_projects_slug`
  (bob/rename_sweep.py, `_project_slug_moves` / `_c_projects_slug` / `_a_projects_slug`) runs only on the
  `rename-sweep` thread, after the bind. That thread first waits up to 60 s for autoinstall
  (rename_sweep.py:2979-2986). It then returns without sweeping in any of these cases:
  - migration not in `none`/`migrated`
  - the start re-registered the service
  - `legacy_state_pending()`
  - `BOB_RENAME_SWEEP=0`
  - the lock is busy
  - `_sweep_refused`

  (rename_sweep.py:2989-3005). `folder_rename.plan` consults none of these, and `BOB_RENAME_SWEEP` least of
  all. Any `claude` started at the new physical path before the move creates
  `~/.claude/projects/-…-bobthebuilder/`. Bob's own "Resume all prior terminals" right after Update and restart
  does this. So does a user who types `claude` in a new shell. The research (fact 1) says even a launch
  through the old symlink resolves to the new slug. From then on `_project_slug_moves` returns `"exists"`
  forever (pinned by test_rename_sweep.py:1402). The old slug stays a real directory holding every prior
  transcript and `memory/`. The new slug holds only the post-rename session.
- **Repro.** Set `BOB_RENAME_SWEEP=0` (or have the migration deferred at that start). Press Update and restart:
  the folder is renamed and the slugs are not. Run `cd …/bobthebuilder && claude --continue`. Per #86713 it
  silently starts a new session, and project memory is absent. The next sweep only reports "already exists;
  the old slug was left alone".
  - Expected: memory, `--continue` and `/resume` see the full history (requirements b and d).
  - Actual: history and memory are split until a manual merge.
- **Fix direction.** Move the slugs inside the folder rename itself, synchronously and before the bind,
  straight after the compat link lands. The sweep classifier stays as the retry and the reporter. Keep these
  unchanged:
  - move, never copy or merge
  - the real directory carries the new name
  - an existing target is reported and never merged
  - the rollback on a failed second rename
- **Way.**
  - Refactor `_project_slug_moves(roots)` into a pure `slug_moves(home, uid, old_paths, new_real)`, plus a
    `move_slug(old_dir, new_dir, uid)` taken from `_a_projects_slug`, both in rename_sweep.py.
  - In `folder_rename.rename()`, after `os.rename(tmp, old)` succeeds and before `_write_ledger`, call them
    with `old_paths=[old, logical_from]` and `new_real=new`.
  - Record `slugs_moved` / `slugs_exist` counts in the ledger, and add them to the ledger text in M-text-4.
  - Do not gate this on `BOB_RENAME_SWEEP`: it belongs to the folder rename and follows `BOB_FOLDER_RENAME`.
  - Amend the folder-rename exception text: "…then moves the Claude project slug folders exactly as the
    post-rename exception's (f) describes, before the ledger write; (f) on the sweep thread is the retry."
- **Test (red today).** In `tests/test_folder_rename.py`:
  - Build `home/.claude/projects/<slug(old)>/{s1.jsonl,memory/}` and `<slug(old)>--claude-worktrees-wt/`.
  - Call `folder_rename.rename(r)` with no sweep.
  - Assert `<slug(new)>` is a real directory that holds `s1.jsonl` and `memory/`.
  - Assert `<slug(old)>` is a symlink to `slug(new)`, and the same for the worktree slug.
  - Run a second variant with `BOB_RENAME_SWEEP=0` patched into the environment.

---

## MEDIUM

### M1. A linked worktree or sibling checkout gets a red Setup row and a fix command that moves the worktree

- **Defect.** In `plan()` (folder_rename.py:245-247) a `.git` *file* gives `refuse("not a git checkout")`.
  This test comes before the `.claude/worktrees` test, so every linked worktree whose name lacks "bob" is
  "refused". `_refusal` (202-212) writes the ledger, and `status()` (396-412) returns
  `mv '<worktree>' '<parent>/bobthebuilder' && ln -s …`. `health.py` adds this as a non-optional failing row
  for any state outside done/skip.
- **Repro (probe2).** Roots repo `…/ai-tracker-opencode` with `.git` = `gitdir: …`:
  - `rename()` gives `{'state': 'refused', 'reason': 'not a git checkout'}`
  - the ledger is written in the worktree
  - `status()["command"] == "mv '…/ai-tracker-opencode' '…/bobthebuilder' && ln -s bobthebuilder '…/ai-tracker-opencode'"`

  This hits every dev-worktree dashboard, including `.claude/worktrees/<name without bob>` and the runbook's
  `ai-tracker-opencode` / `ai-tracker-tests`. If the user follows the command, the worktree takes the
  `bobthebuilder` name. The primary checkout is then refused with "target exists", and the worktree has been
  moved by hand, which the runbook forbids.
- **Fix direction.** A checkout that is not a primary checkout is a *skip*, not a refusal: no ledger, no failing
  row, no command. Keep real refusals, with their command, for a primary checkout: target exists, git busy,
  another Bob running, service owns, parent not writable, synced folder, paused.
- **Way.**
  - In `plan()`, make "not a git checkout", "not this checkout", "linked worktree" and "temp root" set
    `out["reason"]` and return `out`, whose action is still "skip".
  - In `status()`, return None when there is no ledger and the basename has no "bob".
  - In `health.py`, show the OK row only for `state == "done"` or a basename that contains "bob".
  - Update the grant text: "a linked worktree, a non-toplevel checkout or a temp root is skipped silently and
    writes nothing".
- **Test.** Add the probe2 scenario to test_folder_rename.py:
  - assert `rename(r)["action"] == "skip"`
  - assert `bob/folder_rename.json` was not written
  - assert `status()` is None (or has no `command`)
  - red today

### M2. The settings.json hook rail re-edits after the user reverts it, although the grant says "edited once"

- **Defect.** `_c_settings_hook` (rename_sweep.py, after `_settings_hook_paths`) never consults
  `_edited_paths(roots)`, unlike `_c_claude_md` and `_c_bare_name`. Post-rename grant (e) says "under the
  user-file write guards … (backup, O_EXCL|O_NOFOLLOW, re-check, **edited once**)".
- **Repro (probe).** The sweep edits settings.json, then the user restores the old `<old>/hooks/drain-notes.py`
  text. The next `check()` again yields `settings-hook:<path>` with cls `edit`, and the sweep re-edits it (the
  probe printed `re-edited: True`).
  - Expected: a report-only item.
  - Actual: the user's revert is overwritten on the next start.
- **Fix direction.** Narrow the code to match the text. Keep the JSON-validity checks, the drain-notes-only
  needle and the backup.
- **Way.** In `_c_settings_hook`:
  - `edited = _edited_paths(roots)`
  - if `path in edited`, append `_item("settings-hook:"+path, "user", …, command=cmd, reason="you reverted
    this; repoint it by hand if you want")` and `continue`
  - this mirrors `_c_claude_md`
- **Test.** Add to test_rename_sweep.py:
  - sweep, rewrite the old body, `check()`
  - assert the item's cls is `user`
  - sweep again and assert the file still holds the old path
  - red today

### M3. The stale-name CHECK grant does not list the new reads, and `~/.claude.json` breaks its read caps

- **Defect.** conventions.md:18 says the CHECK reads "≤ 256 KiB a file, ≤ 2 MiB a run" and "only the paths
  listed here plus …". 71a0ba5 adds these reads:
  - `~/.claude/settings.json` (`_c_settings_hook`)
  - `~/.claude.json` at up to **8 MiB** (`_c_claude_json_projects`)
  - `<repo>/.git/worktrees/*/gitdir` (≤ 200, `_c_worktree_repair`)
  - `<repo>/.git/HEAD` or the gitdir `HEAD` (`_git_head_branch`)
  - `<uv tool dir>/bob/uv-receipt.toml` (`_c_uv_tool`)
  - the names of every `~/.claude/projects/*` entry (`_project_slug_moves`)
  - `bob/folder_rename.json`

  `_read` checks the budget only for `> 0` *before* a read (rename_sweep.py:229), so an 8 MiB `.claude.json`
  read pushes the run past 2 MiB. Rule 6 says code doing more than the text is a defect.
- **Fix direction.** Correct the text, and make the budget honest. Keep the `.claude.json` scan to the
  `projects` key names.
- **Way.**
  - In conventions.md:18, after "`<repo>/.claude/launch.json`," insert: "`<repo>/.git/HEAD` (or a linked
    worktree's gitdir `HEAD`), `<repo>/.git/worktrees/*/gitdir` (≤ 200), `~/.claude/settings.json`,
    `~/.claude.json` (≤ 8 MiB, its own budget, parsed only for its `projects` key names), `bob/folder_rename.json`,".
  - Change "the uv tool receipt `<uv tool dir>/ai-tracker/uv-receipt.toml`" to "the uv tool receipts
    `<uv tool dir>/{ai-tracker,bob}/uv-receipt.toml`".
  - Change "the names of `~/.claude/projects/*/memory` directories" to "the names of `~/.claude/projects/*`
    entries and their `memory` directories".
  - In code, `_c_claude_json_projects` passes its own `[8 * 1024 * 1024]` budget instead of `_budget(roots)`.
- **Test.** In test_rename_sweep.py, write a 3 MiB `.claude.json` and run `check()`. Assert that a later
  classifier's 100 KiB read is still served: shell-profile items still appear. This is red today when
  claude-json runs before them. Today it runs late, so also assert `roots._read_budget[0] >= 0` after `check()`.

### M4. The runbook rollback leaves the slugs, the hook and the skill links pointing at a missing path

- **Defect.** reports/bob-rename-runbook.md, "Rollback": it removes the checkout symlink and moves the folder
  back, but:
  - it does not undo step 6. The old slug stays a symlink to the `-…-bobthebuilder` real directory, which is
    exactly the #98899 layout (the cwd's slug is a symlink), so `--resume` finds nothing.
  - it does not undo step 7. Every session's Stop/UserPromptSubmit hook then runs
    `…/bobthebuilder/hooks/drain-notes.py`, which no longer exists: a hook error on every turn.
  - it does not undo step 9: dangling skill links.
- **Fix direction.** The rollback must reverse every forward step in reverse order. Keep "never copy".
- **Way.** Before the `mv` back, add:

  ```bash
  P=~/.claude/projects; O=-Users-example-user-Documents-Projects-AIengg-ai-tracker; N=-Users-example-user-Documents-Projects-AIengg-bobthebuilder
  for l in "$P/$O" "$P/$O"--claude-worktrees-*; do
    [ -L "$l" ] || continue; t="$P/$(readlink "$l")"; [ -d "$t" ] && [ ! -L "$t" ] || continue
    rm "$l" && mv "$t" "$l" || exit 1
  done
  cp -p ~/.claude/settings.json ~/.local/state/bob-migrate/settings.json.rollback
  sed -i '' -e 's|/AIengg/bobthebuilder/hooks/drain-notes.py|/AIengg/ai-tracker/hooks/drain-notes.py|g' ~/.claude/settings.json
  for s in ~/.claude/skills/*; do [ -L "$s" ] || continue; t=$(readlink "$s")
    case "$t" in ~/Documents/Projects/AIengg/bobthebuilder/*) ln -sfn "~/Documents/Projects/AIengg/ai-tracker/${t#*/AIengg/bobthebuilder/}" "$s";; esac; done
  ```

  Also add a crash-recovery line (see L6).
- **Test.** This is a document, so the check is a dry run: in a scratch HOME, run steps 4-9 and then the
  rollback, and assert that no `bobthebuilder` path remains in `settings.json`, the skill links or `readlink`
  of the slugs.

### M5. The `~/.claude.json` command (code and runbook step 8) misses the worktree project keys

- **Defect.** `_c_claude_json_projects` fires when any key equals `<old>` or starts with `<old>/`. Its snippet,
  and runbook step 8, run `t.replace(json.dumps(o), json.dumps(n))`, which matches only the exact quoted
  string `"<old>"`. The research counts "ai-tracker plus 2 worktrees" keys. The two
  `<old>/.claude/worktrees/*` keys are never migrated, so their trust, allowedTools and MCP lists are lost for
  new-path launches. The Setup item then never clears.
- **Fix direction.** Map key prefixes on the parsed dict. Copy only when the new key is absent. Never overwrite
  a new key, and keep the "quit Claude first" rule.
- **Way.** Snippet body:

  ```python
  d=json.load(open(p))
  pr=d.get("projects",{})
  for o,n in PAIRS:
      for k in list(pr):
          if k==o or k.startswith(o+"/"):
              pr.setdefault(n+k[len(o):], pr[k])
  ```

  Then write through `O_EXCL` to a temp file and `os.replace`. Make the same change in runbook step 8.
- **Test.** In test_rename_sweep.py, build a `.claude.json` with `<old>` and `<old>/.claude/worktrees/wt` keys,
  `exec` the item's python body against a temp HOME, and assert both new keys exist. Red today, because only
  `<old>` maps.

---

## LOW

### L1. The old-root report matches a substring, so lines naming the new path or a sibling are flagged
- **Defect.** In `_c_old_root`, `if old + "/" not in line and old not in line` reduces to `old not in line`. The
  `<parent>/bob` root (always in `_old_roots` once it is absent) is a substring of `<parent>/bobthebuilder`.
  `<parent>/ai-tracker` is a substring of `…/ai-tracker-opencode` and `…/ai-tracker-tests`.
- **Repro (probe).** A CLAUDE.md line `cd <repo>` (the new path only) gives the item `old-root:…:1`, with command
  `perl -pi.bob-bak -e 's#…/bob/#…/bobthebuilder/#g'`. That is a permanent false Setup item.
- **Fix direction.** Match only a whole path component.
- **Way.** Use `re.search(re.escape(old) + r"(?=/|$|[\s'\"`)\]:;,])", line)`. Apply the same to
  `_c_claude_json_projects`, which is already prefix-safe.
- **Test.** Put lines naming `<repo>` and `<parent>/ai-tracker-tests` in a file: no old-root item. Red today.

### L2. Retention, pending and events read the projects dir twice, and the provider's "real directory wins" is not guaranteed
- **Defect.**
  - `_project_files` keeps "the first spelling glob returns", and glob order is directory-hash order, not
    sorted, so the symlink spelling can win.
  - `retention.claude_retention` (retention.py:136) still globs: probe shows 2 files for 1 session, so Setup's
    at-risk and oldest counts double.
  - `pending.py:240/296` and `events.py:46-70` also walk both spellings.
- **Fix direction.** Dedupe at every `PROJECTS/*` walk, and prefer the non-symlink parent.
- **Way.**
  - Sort the `_project_files` candidates by `os.path.islink(os.path.dirname(p))` (False first) before the
    `seen` loop.
  - Use `_project_files()` in retention.py.
  - In pending.py, skip `proj` entries where `os.path.islink`.
  - events.py may stay as it is (it only stats).
- **Test.** In test_health.py, a retention case with a real directory and a symlink alias: `at_risk == 1`. In
  test_provider_index.py, the alias sorted before the real name: assert that the kept path's parent is not a
  link.

### L3. `BOB_FOLDER_RENAMED` is set but never read, is not in the grant, and leaks
- **Defect.** folder_rename.py:364 sets it, and no code reads it (`grep -rn FOLDER_RENAMED bob/`). Every
  dashboard terminal and `claude` child inherits it. `schedule._svc_env` copies every `BOB_*` into the service
  plist (schedule.py:314-319), so the service watch's repair bakes it into the plist.
- **Fix.** Delete line 364.
- **Test.** Flip `test_reexec_maps_argv_and_pythonpath` to `assertNotIn("BOB_FOLDER_RENAMED", os.environ)`.
  Red today.

### L4. The uv receipt command no longer uninstalls `ai-tracker` and uses the logical repo path
- **Defect.** `_c_uv_tool`'s command for the `ai-tracker` receipt is `uv tool install --force … <repo>`. That
  installs tool `bob` and leaves `tools/ai-tracker` in place, so the item never clears. The old command did
  `uv tool uninstall ai-tracker && …`. Also, when Bob runs through an editable `bob` console script, `_HERE`
  stays the old string after the re-exec (the `.pth` names the old path). `roots.repo` is then the old path,
  and the command reinstalls from the old path.
- **Fix.** For the `ai-tracker` receipt, prefix `uv tool uninstall ai-tracker && `. Use
  `shlex.quote(os.path.realpath(roots.repo))`.
- **Test.** Assert that the `uv-tool:ai-tracker` command starts with `uv tool uninstall ai-tracker &&` and
  names `realpath(repo)`.

### L5. The pending worker is not paused around the two renames
- **Defect.** Research step 1 says to pause the worker, because it runs `git worktree prune`. `rename()` does not
  take `update._pending_lock()`. A prune already running in a separate pending process during the
  microsecond window, when `<old>` is missing, would drop every registration under `.claude/worktrees/`.
- **Fix.** In `rename()`, wrap the symlink and both renames in `with update._pending_lock() as got:`, and on
  `not got` call `_refusal(roots, "pending busy")`. Add "while holding `update._pending_lock()`" to the grant
  text.
- **Test.** Patch `_pending_lock` to yield False: assert action `refuse`, reason `pending busy`, and the
  directory untouched.

### L6. A crash between the two renames has no recovery path
- If the process dies after `os.rename(old, new)` and before `os.rename(tmp, old)`, the old path is missing.
  launchd's `WorkingDirectory` no longer resolves, so the job cannot start. No ledger was written, so Setup
  cannot help.
- **Fix:** no code change; document it in the runbook: "If `<parent>/.bobthebuilder-link-*` exists and the old
  path is missing: `mv <parent>/.bobthebuilder-link-<pid> <old>`."

### L7. The health row text is wrong for skip states
- `status()` reports state `skip` when there is no ledger, so a checkout named `bob`, or a start with
  `BOB_FOLDER_RENAME=0`, shows "The checkout folder is bobthebuilder.".
- **Fix:** take the text from the real basename, e.g. "The checkout folder is <basename>.", or fold this into
  M1's row rule.
- **Test:** with roots named `bob` and no ledger, the row text does not say bobthebuilder.

### L8. `_reexec` maps only the realpath `from`
- An argv or `PYTHONPATH` entry spelled with `logical_from` (a symlinked parent) is not mapped. It still
  resolves through the symlink, so this is harmless.
- **Fix:** map both, `for o in {old, logical_from}`.
- **Test:** add a `logical_from` variant to the re-exec test.

---

## UNPROVEN

### U1. Whether Claude Code counts the old-slug symlink as a second project in cross-project lookups
- Research fact 3: `--resume <id>` from an unrelated folder works "only when exactly one project holds that
  id", and Ctrl+A widens the picker to every project. If Claude enumerates `projects/` with a stat that follows
  symlinks, every moved session is in two "projects". Cross-project `--resume <id>` would then fail and Ctrl+A
  would list duplicates. If it uses `Dirent.isDirectory()` (false for symlinks), all is well.
- The research marks the safety of the slug symlink as inferred.
- **Evidence that would settle it:** in a scratch `CLAUDE_CONFIG_DIR` holding a real directory and a symlink
  alias with one session, run `claude --resume <id>` from `/tmp` and open the Ctrl+A picker. This needs a
  logged-in CLI, so I did not run it.

---

## Requirement (b), session by session (checked against the research)

The two running sessions (this one in `.claude/worktrees/bob-visible-name` and the logo session in the old
path) have their cwd string recorded as the old path. Their process cwd is an inode, so it follows the move.

1. **At the folder rename**
   - The old path becomes a relative symlink. Bash-tool spawns `chdir(<old>)` and resolve; #23755 is avoided.
   - Hooks (`<old>/hooks/drain-notes.py`) resolve. The sweep later repoints them; Claude applies that live.
   - Skills resolve through the compat link and are relinked later.
   - In the microsecond gap between the two renames, a hook or Bash spawn would see ENOENT. That is acceptable.
2. **Transcripts and memory.** Writes go to `projects/<old-slug>/…`:
   - before the slug move, that is the real directory;
   - after it, a symlink to the new real directory, which works.
   - In the microsecond gap inside `_a_projects_slug`, an append could fail. If Claude re-creates the directory,
     the second rename fails and the slug splits. Low, but it is the same gap shape.
3. **This worktree.** `git worktree repair` rewrites `.git` and `.git/worktrees/bob-visible-name/gitdir` to the
   new path. I verified this in a scratch repo (git 2.54). Worktrees outside the checkout, such as the
   `ai-tracker-opencode` / `ai-tracker-tests` siblings, keep `.git` pointing at `<old>/.git/worktrees/*`: repair
   leaves them because the path still resolves. **The compat symlink is load-bearing forever**, as the runbook
   says.
4. **After Update and restart**
   - Bob terminals close (`remember_terminals(final=True)`). "Resume all" runs `cd <old or new> && claude
     --resume <id>`, which resolves to the new physical path and therefore the new slug.
   - **That works only after the slug move. Before it, the run races H1.**
   - Once the slugs are moved:
     - `claude --resume <id>` from the new folder finds the id in the current project.
     - `--continue` picks the newest session in the new slug. This may be one of the still-running old-path
       sessions, the usual two-writer caveat.
     - `/resume` lists the new slug plus its `--claude-worktrees-*` slugs.
   - Running sessions are not moved (`/cd` is manual, runbook step 11), which matches research step 6.
5. **`~/.claude.json`** is report-only, as the research advises. A new-path launch gets one trust prompt and
   loses project-scoped allowedTools and MCP lists until the user runs the snippet (see M5 for the worktree-key
   gap).

## Launchd restart after the rename

- The service re-execs in place (same PID), so launchd still owns it.
- On a later KeepAlive start, `WorkingDirectory` = `<old>` (a symlink) resolves. `-m bob` takes
  `sys.path[0] = getcwd()`, the physical new path, and `_HERE` is then new. The plist's `PYTHONPATH=<old>` is
  later in the path and harmless.
- It is repointed by `schedule._watch_server` / `_watch_pending`: the new `wd != _root()` drift branch
  (schedule.py:807-810, 927-930) runs `svc_install` / `sched_install`. For this process's own job that only
  rewrites the plist, first at 120 s after start.
- `_watch_other_root` compares realpaths, so the old symlink is not misread as "other install".
- Covered by test_service_watch's two new tests. **Cleared.**

## Phase 3 grant/code mismatches: decision and exact text

| # | Mismatch | Decision | Exact new text (conventions.md) |
|---|---|---|---|
| 1 | Q4 anchor also matches `python3 -m` | correct the text | replace "`python -m bob`/`aitracker`" with "`python -m` or `python3 -m` followed by `bob` or `aitracker`" |
| 2 | Skill-folder items have no line number | correct the text | replace "stays a report-only Setup item naming the file and line, never the line's text" with "stays a report-only Setup item naming the file and line (for a skill folder name, the folder), never the line's text" |
| 3 | Folder rename checks only 3 port files | correct the text (a worktree Bob inside the checkout survives through the symlink) | replace "no port file under `<repo>` names a port accepting a loopback connection" with "none of `<repo>/bob/port`, `<repo>/aitracker/port` and `<repo>/dist/port` names a port accepting a loopback connection" |
| 4 | Ledger stores extra fields | correct the text | replace "(0600, via `store._update_json`; paths and error codes only)" with "(0600, via `store._update_json` and its `.lock` sibling; only `v`, `state`, the `from`/`to`/`logical_from` paths, the time `at`, the `failures` count and `reason`, which is a fixed refusal reason or an errno or exception name)". Add the slug counts if H1 lands. |
| 5 | Skill relink covers only `<old>/.claude/skills/` | correct the text (other links keep resolving through the compat symlink) | replace "(d) replace a `~/.claude/skills/<name>` symlink whose target starts with the old path by one to the same path under the new checkout, when that target holds a `SKILL.md`" with "(d) replace a `~/.claude/skills/<name>` symlink owned by this user whose absolute target starts with `<old>/.claude/skills/` by one to the same path under the new checkout, when that new target is a directory holding a `SKILL.md`; any other link into the old checkout is left to resolve through the compat symlink" |
| 6 | Moved-root requires the new path | correct the text, in two places | post-rename (a): "rewrite `cwd` values in `bob/last_terms.json` and `bob/mix.json` `sessions` that equal the old path or start with `<old>/`, only when the mapped path is an existing directory". Stale-name exception: replace "only when `<parent>/ai-tracker` no longer exists, the checkout is not named `ai-tracker` and the new path is a directory" with "only when the old path is absent or a symlink resolving to this checkout and the new path is a directory" |
| 7 | `_old_config_paths` adds `<old>/aitracker/config.json` | correct the text (pre-migration wrappers baked that path) | (b): "re-bake created wrappers naming `<old>/bob/config.json` or `<old>/aitracker/config.json` through `models._upgrade_created()` under its guards" |
| new | (e) "edited once" for settings.json | **narrow the code** (M2) | text unchanged |
| new | CHECK reads (M3) | correct the text, plus the budget fix | see M3 |
| new | `BOB_FOLDER_RENAMED` (L3) | narrow the code | text unchanged |
| new | Non-primary checkouts refused (M1) | narrow the code | add: "a linked worktree, a non-toplevel checkout or a temp root is skipped silently and writes nothing" |

## CLAUDE.md:35, corrected text

Replace the bullet with:

> - **Sanctioned repo writes** (each is a rule-6 exception in `.claude/rules/conventions.md`; nothing else writes
>   to a repo): `term_gate.recreate_worktree()` (`git worktree add`, and `prune` when the target is registered
>   but missing, on a one-click confirm); `update.py` (`git fetch` + `git merge --ff-only` on Check for updates /
>   Update and restart); `pending.py` (non-force `git worktree remove`, `git branch -d`, `git worktree prune`);
>   `rename_sweep.py` (`git worktree repair` and `git remote set-url` after the checkout rename); and
>   `folder_rename.py`, which renames the checkout folder itself to `bobthebuilder` and leaves the old path as a
>   symlink.

The old line was already false before this branch: it left out the update and pending writes.

## Runbook verdict

It mostly works as the manual forward path:
- quiesce before moving
- move, then symlink
- repair with mapped paths and no `--relative-paths`
- slugs moved in the correct direction
- the hook edit is JSON-validated
- the service is reinstalled from the new path

It is **not a correct fallback** until:
- M4 is fixed: the rollback breaks resume and hooks
- M5 is fixed in step 8: the worktree keys are missed
- L6 gets its crash-recovery line

Also, step 6 should run straight after step 4, before anything starts `claude` in the new folder: the same race
as H1.

## Checked and cleared

- Call order in `server.run()`: `adopt_inherited` → `config.SERVICE` → folder rename → `_auto_migrate_state` →
  re-register → bind. `adopt_orphans` waits only on named pids, so the `git rev-parse` child of `_git_toplevel`
  is not stolen. The test pins folder → migrate → bind.
- The re-exec'd image re-runs the hook as a no-op ("already named"), so there is no loop. `_cloexec_all` drops
  update's held pending-lock fd at exec. A failed exec leaves the process running through the symlink.
- argv and `PYTHONPATH` are mapped (for `-m bob` nothing needs mapping, and `chdir(new)` makes `sys.path[0]`
  new). `sys.executable` inside the old tree still resolves.
- "No bob in the name" is case-insensitive and uses the realpath basename. A `bobthebuilder` target, whether a
  directory or a dangling link, is refused.
- `index.lock` is checked in the main and per-worktree gitdirs. The service-owns check compares realpaths.
  Paused after 5 failures; refusals do not count toward that.
- The rollback when the second rename fails is tested (the second `os.rename` raises, and the directory comes
  back).
- The ledger lives at the new path after success and is gitignored (`bob/*.lock` covers its lock).
- Slug move:
  - the relative symlink `old → new` points the right way (#98899)
  - it is moved, never copied
  - `--claude-worktrees-*` slugs are included
  - an existing target is reported, never merged
  - a uid check; rollback on a failed second rename
  - sibling `ai-tracker-*` slugs are not matched (exact name or `--claude-worktrees-` prefix)
- Worktree repair argv: `git -C <repo> worktree repair <mapped…>`, chunks of 100, under the non-blocking pending
  lock, no `--relative-paths`. Passing the main worktree path is harmless (rc 0 in the scratch repo).
- Settings hook: JSON-checked before and after, only `<old>/hooks/drain-notes.py` is replaced, backup through
  `_safe_rewrite` (O_EXCL|O_NOFOLLOW, nlink 1, re-lstat, sig check). The only gap is M2.
- Remote:
  - an `ai-tracker` final segment (any owner) or `example-user/bob` becomes `bobthebuilder`
  - only `personal` or the tracked remote is editable; others are report-only
  - ls-remote must match on old and new before `set-url`
  - another owner's `bob` is untouched (tested)
  - `bob/update.py` is unchanged: `git diff --stat 4f0f667..HEAD -- bob/update.py` is empty (requirement f)
- `CLAUDE.md` App-owned-state line for `folder_rename.json`: accurate.
