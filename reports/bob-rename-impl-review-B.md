# Bob rename — adversarial implementation review B (non-Python slice)

Branch `chore/bob-rename` @ 33e2094 (base `personal/main` 7ba524e). Read-only review: no tests, no
gates, no runbook step executed. Slice: UI strings, docs/rules paths, Makefile, .gitignore, repo
skills, leftover grep, and the out-of-repo runbook (`reports/bob-rename-runbook.md`).

Counts: **3 HIGH, 6 MEDIUM, 5 LOW.**

## Verified clean (claims that held)

- Leftover grep reproduced: 137 hits, same per-file table as the impl log.
- Every `bob/…` path in CLAUDE.md, `.claude/rules/conventions.md`, README.md and AGENTS.md either exists
  (31) or is an ignored state path (13); 20 symbols named in the conventions exceptions
  (`gateway.or_key_cmd`, `term_vt.LOGIN_ARGV`, `models.Gate`, `models._live_port`, `agent_cli.mcp_reload_start`,
  `term_vt.type_note`, `models.gateway_settings_path`, `term_gate.recreate_worktree`, …) all exist.
- Makefile:24/28 tunnel guard is `$${BOB_AUTH:-$$TRACKER_AUTH}` and passes `BOB_AUTH` to the child (F7 done).
  `hooks/pre-commit:5` unsets both names.
- Every currently-ignored file in the primary checkout's `aitracker/` maps to an ignored `bob/` path
  (checked with `git check-ignore --no-index`).
- UI: `<title>`, logo titles, rail brand and the apple-web-app title say Bob; `localStorage` keys
  (`tracker.theme`, `tracker.palette`, `tracker.rail.mode`, …) were deliberately kept, so prefs survive;
  `BroadcastChannel('bob-help')` matches on both sides; the `/BOB_TERMINAL/` regex in ext_cr_boot.js matches
  term_gate.py:58's error text.
- Skill frontmatter names match their dirs (`bob-push`, `bob-gap`, `bob-add-contributor`, `fix-flags`).
- Runbook facts: `~/.claude.json` has exactly the 3 project keys named; `~/.claude/settings.json` has exactly
  3 drain-notes commands with the literal path the sed targets; `~/.claude/skills/tracker-{gap,push}` are
  symlinks (so `rm -f` is safe); only `rules/02-orchestrator.md` and `skills/push/SKILL.md` name
  `tracker-push` besides CLAUDE.md; `claude-mine` is the only `mix.json` `created` wrapper and lives in
  `~/.local/bin`.

---

## H1 — HIGH — The two force-added skills leak exactly the names bob-push's own gate forbids, into the public repo

- **Where:** `.claude/skills/bob-push/SKILL.md` (14 hits), `.claude/skills/bob-add-contributor/SKILL.md` (7 hits);
  `.gitignore:43-44`; `README.md:439,536`.
- **Repro:** `git grep -cIiE "$P" HEAD` with bob-push §2b's own `P` regex (plus `pmondal_`) → the two skills
  are the only NEW hits (docs hits are pre-existing on base). They contain work-org, work-email and
  work-account identifiers, the local orchestration app, `PROJ-123`, the assistant, a customer tenant, the
  internal portal, an eval service, another local tool, `api.example.com`, and `tenant-b` — the scrub table
  at bob-push:125-128 says these must never reach `personal`. Expected: the skills stay local-only, as before
  the rename (old `.gitignore` ignored `tracker-push/`, `tracker-add-contributor/`) and as README:439/536
  still says ("a `.gitignore`d, local-only skill, not part of the public tree"). Actual: tracked, and still
  listed in `.gitignore` (tracked + ignored: any new file added there later is silently not committed).
  Consequence: the landing push's §2b check on `git grep HEAD` blocks, or, if bypassed, publishes work-org
  identities. The mechanical rename also produced `example-org/bob` (bob-add-contributor:15,43;
  bob-push:19), a repo that never existed (it was `example-org/ai-tracker`).
- **Fix direction:** untrack both skills; keep them local under the new names. Do NOT drop the `.gitignore`
  lines, do NOT touch `bob-gap` (it was already public as `tracker-gap`).
- **Way:** in the worktree `git rm -r --cached .claude/skills/bob-push .claude/skills/bob-add-contributor`
  (files stay on disk). In the worktree copies, change `example-org/bob` back to `example-org/ai-tracker` in the
  historical notes. Add a runbook step after step 3: copy the two edited worktree dirs into the primary
  (`cp -R <worktree>/.claude/skills/bob-{push,add-contributor} <primary>/.claude/skills/`), then move the stale
  `tracker-push/`, `tracker-add-contributor/` dirs into `~/.local/state/bob-migrate/` (otherwise they keep
  loading as project skills `/tracker-push`, whose gates are scoped to `aitracker/web`). Fix the impl log's
  "force-added" line.
- **Check:** `git ls-files .claude/skills | grep -cE 'bob-(push|add-contributor)'` → 0;
  `git grep -nIiE "$P" HEAD -- . ':!docs' ':!reports'` → empty; after the runbook,
  `test -f <new>/.claude/skills/bob-push/SKILL.md` and `ls <new>/.claude/skills | grep -c tracker-` → 0.

## H2 — HIGH — Runbook step 6 renames the "sibling clones", but they are linked worktrees of the main repo

- **Where:** `reports/bob-rename-runbook.md:12-13, 97-108`.
- **Repro:** `git -C ../ai-tracker-opencode rev-parse --git-common-dir` and the same for `ai-tracker-tests` →
  `/Users/…/AIengg/ai-tracker/.git`; both appear in `git worktree list`. So they are not clones. Step 6's
  `mv` happens after step 5's repair, leaving `.git/worktrees/<name>/gitdir` naming a path that no longer
  exists → git marks them prunable, and the pending worker's sanctioned `git worktree prune` (conventions.md
  rule 6) deletes the registrations → both dirs become "not a git repository". The per-dir `remote set-url`
  is redundant (a worktree shares the main repo's config) and the "supply chain risk" rationale doesn't apply.
- **Fix direction:** don't hand-`mv` linked worktrees. Either keep their directory names, or move them with git.
  Do NOT recreate them as clones.
- **Way:** replace runbook:101-108 with `git -C <new> worktree move <old-opencode-path> <new-opencode-path>`
  (and the same for tests), run after step 5, or delete the rename entirely. Replace the set-url loop with
  `git -C "$d" remote get-url personal` (a check only). Fix lines 12-13 to call them worktrees.
- **Check:** `git -C <new> worktree list --porcelain | grep -c prunable` → 0; `git -C <each dir> status -sb` works.

## H3 — HIGH — Step 8 makes `~/.claude.json` world-readable and validates only after overwriting it

- **Where:** `reports/bob-rename-runbook.md:139-157`.
- **Repro:** `stat -f %Sp ~/.claude.json` → `-rw-------` today. `open(tmp, "w")` creates `.bobtmp` with the
  process umask (0644), and `os.replace` puts that mode on `~/.claude.json` (account, OAuth and MCP config).
  `json.load` runs after `os.replace`, so a broken rewrite is already live; there's no backup. A running
  `claude` process can also write its in-memory copy back over the edit.
- **Fix direction:** keep the 0600 mode, validate before replacing, keep a backup, and refuse to run while
  Claude is up. Do NOT widen the rewrite beyond the 3 keys.
- **Way:** before the heredoc, `pgrep -x claude >/dev/null && { echo "quit every claude first"; exit 1; }` and
  `cp -p ~/.claude.json ~/.local/state/bob-migrate/claude.json.bak`. In the script, `json.loads(t)` before writing,
  write with `fd = os.open(tmp, os.O_WRONLY|os.O_CREAT|os.O_EXCL, 0o600)`, then `os.replace`. Delete the `.bak`
  with the tar in step 13.
- **Check:** `stat -f %Sp ~/.claude.json` → `-rw-------`; `python3 -c 'import json,os;d=json.load(open(os.path.expanduser("~/.claude.json")));print(sum(k.startswith("/Users/pritammondal/Documents/Projects/AIengg/bob") for k in d["projects"]))'` → 3.

## M1 — MEDIUM — Migrating before the directory move bakes the old dir name into everything, so the compat symlink can never go

- **Where:** runbook steps 3-5 (`:41-87`), step 11 check (`:201`); `bob/config.py:1219` (`os.symlink(dst, src)`
  with absolute `dst`).
- **Repro:** step 3 runs `python3 -m bob --migrate-state` from `…/AIengg/ai-tracker`, so `_HERE` is
  `…/ai-tracker/bob`. The re-baked `claude-mine` `@KEYCMD@` names `…/ai-tracker/bob/config.json`, and the
  `aitracker/gateway-settings` symlink targets `…/ai-tracker/bob/gateway-settings`. After step 4 both resolve
  only through the `ai-tracker -> bob` compat symlink, and the 69 worktrees' `.git` files keep naming
  `…/ai-tracker/.git/worktrees/*` (repair compares realpaths, so it leaves them). Step 11's
  `grep 'aitracker/config.json'` can't see the dependency. Expected: new state under the new path, with the
  symlink only for old transcripts and job `respawnFlags`.
- **Fix direction:** move the directory first, then pull and migrate from the new path; make worktree links
  path-independent. Do NOT remove the compat symlink step.
- **Way:** reorder to 1 → 2 → 4 (mv + symlink) → 5 (repair) → 3 (pull + migrate, `cd …/AIengg/bob`). In step 5
  use `git -C <new> worktree repair --relative-paths` (git 2.54 has it), with paths from
  `worktree list --porcelain` mapped by `sed "s|^/…/AIengg/ai-tracker/|/…/AIengg/bob/|"`. Add one line: the
  compat symlink is permanent (old transcripts, job respawnFlags, the legacy gateway-settings path).
- **Check:** `grep -L '/AIengg/bob/bob/config.json' ~/.local/bin/claude-mine` → empty;
  `readlink <new>/aitracker/gateway-settings` → a `/AIengg/bob/bob/…` path;
  `grep -l '/AIengg/ai-tracker/' <new>/.git/worktrees/*/gitdir` → empty.

## M2 — MEDIUM — Step 7's blanket sed breaks the memory index and reverses the "unset TRACKER_AUTH" advice

- **Where:** `reports/bob-rename-runbook.md:117-130`.
- **Repro:** (a) `s/tracker-gap/bob-gap/g` rewrites MEMORY.md's link `(tracker-gap-for-capability-gaps.md)` to
  `(bob-gap-for-capability-gaps.md)`, but the file is not renamed → broken index link. (b) `s/TRACKER_/BOB_/g`
  turns `unset TRACKER_AUTH` / `env -u TRACKER_AUTH` in `make-check-needs-auth-unset.md`,
  `commit-hook-runs-full-gate.md` and `full-gate-oom-killed.md` into BOB_AUTH-only, while `config.env()` still
  reads a set `TRACKER_AUTH` → the blanket-401 gate failures the memory exists to prevent come back. (c) `mv`
  into an existing `$new/memory` nests it. (d) A session started at the compat path `…/ai-tracker` (old
  transcripts' cwd, tracker resumes) still keys to the old project dir, which no longer has `memory/`.
- **Fix direction:** rewrite names, not contracts; keep both auth names in unset advice; don't orphan the old key.
- **Way:** `test ! -e "$new/memory" || exit 1` before `mv`; rename the file alongside the link
  (`mv "$new/memory/tracker-gap-for-capability-gaps.md" "$new/memory/bob-gap-for-capability-gaps.md"`); put
  `-e 's/unset TRACKER_AUTH/unset BOB_AUTH TRACKER_AUTH/g' -e 's/env -u TRACKER_AUTH/env -u BOB_AUTH -u TRACKER_AUTH/g'`
  ahead of the generic `s/TRACKER_/BOB_/g` and make that one skip `TRACKER_AUTH`; finish with
  `ln -s "$new/memory" "$old/memory"`.
- **Check:** a one-liner listing every `](x.md)` target in MEMORY.md that doesn't exist → empty;
  `grep -h 'unset BOB_AUTH' "$new"/memory/*.md | grep -vc TRACKER_AUTH` → 0; `readlink "$old/memory"`.

## M3 — MEDIUM — `gh repo rename` runs as the wrong account and needs `--yes`

- **Where:** `reports/bob-rename-runbook.md:92`.
- **Repro:** the repo's own skill (bob-add-contributor:23) records that the active gh account is the EMU
  work account, which 403s on `mepritamm/*`. With `-R`, `gh repo rename` also asks for confirmation and fails
  non-interactively.
- **Fix direction:** borrow the owner's token for one command. Do NOT `gh auth switch`.
- **Way:** `GH_TOKEN=$(gh auth token --user mepritamm) gh repo rename bob -R mepritamm/ai-tracker --yes`.
- **Check:** `GH_TOKEN=$(gh auth token --user mepritamm) gh repo view mepritamm/bob --json name -q .name` → `bob`;
  `git -C <new> ls-remote personal HEAD` works.

## M4 — MEDIUM — Quiesce doesn't fence the runner, Claude, or the landing window

- **Where:** `reports/bob-rename-runbook.md:3-6, 15-28`.
- **Repro:** step 1 kills the 8790 server, which owns every dashboard PTY, so a runbook driven from a tracker
  terminal kills itself. Nothing checks that no `claude` is running before steps 7-8 (H3, M2). `pkill -f
  "cloudflared tunnel"` kills unrelated tunnels (the Makefile uses a port-scoped pattern). `kill "$pid"`
  breaks when lsof returns two pids. Between landing and step 1 the old service still runs; an in-app
  "Update and restart" would fast-forward the primary to code with no `aitracker` package.
- **Fix direction:** add explicit preconditions; scope the kills. Do NOT add a broad `pkill`.
- **Way:** a preamble: run from Terminal.app/iTerm, not a dashboard terminal; don't press Update between landing
  and step 1; `pgrep -x claude && exit 1`. Use `pkill -f "cloudflared tunnel --url http://(localhost|127.0.0.1):"`
  and `kill $pid` (unquoted) or a loop over pids.
- **Check:** after step 1, `lsof -nP -iTCP:8790 -sTCP:LISTEN` and `pgrep -x claude` → empty.

## M5 — MEDIUM — The rollback (step 12) can't work

- **Where:** `reports/bob-rename-runbook.md:216-227`.
- **Repro:** after step 5 the gitdir files hold `/…/AIengg/bob/…` paths. Rollback removes the symlink and moves
  `bob` back, so `worktree list --porcelain` prints `/…/bob/…` paths that no longer exist, and every
  `worktree repair` fails with "not a valid path". It also leaves `com.bob.*` loaded (step 10), whose plist
  names the now-missing `/…/AIengg/bob` (KeepAlive loop), and restores nothing from steps 6-9 (GitHub name,
  remote URL, `~/.claude.json`, settings.json, memory, skill links). "git revert the rename commit" is 10 commits.
- **Fix direction:** make it a full reverse of steps 4-10, in reverse order.
- **Way:** `launchctl bootout gui/$(id -u)/com.bob.{server,pending}` first; map the repair paths with
  `sed "s|/AIengg/bob/|/AIengg/ai-tracker/|"`; restore the `.bak` copies (H3) and settings.json, move memory back,
  restore the skill links, `gh repo rename ai-tracker -R mepritamm/bob --yes` + `set-url`; revert with
  `git revert --no-edit 7ba524e..<landed tip>`; then reinstall the old service from the reverted tree.
- **Check:** after a rehearsal in a scratch clone: `git worktree list --porcelain | grep -c prunable` → 0 and
  `launchctl print gui/$(id -u)/com.bob.server` fails.

## M6 — MEDIUM — No upgrade path for anyone else who pulls the rename

- **Where:** `README.md:72-91`; `bob/cli.py:242` (`--migrate-state` exists but is documented only in `cli.py`).
- **Repro:** a clone or another machine that pulls gets an empty `bob/` (OpenRouter key, flags, titles and mix
  records seem lost) and its `com.aitracker.server` plist still runs `-m aitracker` → crash loop. README:91 also
  doesn't say which prefix was replaced ("the previous env-var prefix"), and says the fallback lasts "one
  release", which no code enforces (reconciliation F8: keep the fallback, note it as deprecated).
- **Fix direction:** document the upgrade. Do NOT add auto-migration on startup (out of scope for this slice).
- **Way:** add a short "Upgrading from ai-tracker" subsection under Background service: stop the service,
  `python3 -m bob --migrate-state`, `make service-reinstall`. Name `TRACKER_*` on README:91 (allowlist that one
  line in the leftover grep) and replace "for one release" with "deprecated".
- **Check:** `grep -n 'migrate-state' README.md` → ≥1 line; `grep -n 'TRACKER_\*' README.md` → the deprecation note.

## L1 — LOW — Seven lock files the store writes inside `bob/` aren't ignored

- **Where:** `.gitignore:2-36`; `bob/store.py:897` (`lock_path = path + ".lock"`); `bob/config.py:1157-1175`
  (migrates them into `bob/`).
- **Repro:** `git check-ignore --no-index bob/{flags,titles,title_sync,pins,model_keep,pending,auto_mode_trust}.json.lock`
  → none ignored. The gap predates the rename, but these files now sit in the source package where a
  `git add bob/` commits them.
- **Fix direction / Way:** add `bob/*.lock` (and keep the explicit lines). Nothing else changes.
- **Check:** the same `check-ignore` → all ignored.

## L2 — LOW — The brand still shows as lowercase "bob" or "Tracker" in user-visible text

- **Where:** `bob/web/ext_zzz_help.js:1817` ("Learn bob by setting it up"); `bob/help_content.py:529` ("bob
  reads the session logs…") and the prompt strings at 915-930; `bob/web/app.js:2445` (pop-out fallback title
  `"Tracker"`).
- **Fix direction:** "Bob" as the product name in prose. Keep the `tracker.*` localStorage keys, the `.tracker-next`
  classes and the "Tracker" palette id.
- **Way:** edit those strings only; update any help-content test that pins the exact text.
- **Check:** `git grep -nE "Learn bob|\"bob reads|\\|\\|\"Tracker\"" -- bob` → empty.

## L3 — LOW — The leftover grep can't see wrong replacements

- **Where:** `reports/bob-rename-impl.md` "Leftover-grep result".
- **Repro:** the pattern only finds old names. It can't flag new strings that the mechanical pass made wrong:
  `example-org/bob` (H1), README:24's `mepritamm/bob` clone URL (404 until runbook step 6; fine after it, through
  GitHub's redirect), and the runbook's "66 worktrees" (actual 72: main + 2 siblings + 69).
- **Fix direction / Way:** add a reverse check to the log: `git grep -nE 'example-org/bob|github\.com[:/][^ ]*/bob'`
  and justify each hit; correct the count to 72.
- **Check:** that grep shows only `mepritamm/bob`, after the GitHub rename.

## L4 — LOW — Unguarded runbook commands

- **Where:** runbook:36-38, 44, 66.
- **Way:** step 2 `(umask 077; mkdir -p ~/.local/state/bob-migrate && tar …)` so the tar is never 0644 even
  briefly; step 3 `git pull --ff-only personal main` (pull.ff/pull.rebase are unset); step 4
  `test ! -e …/AIengg/bob || exit 1` before `mv`. Step 5 verification should count all 72, not `| head`.
- **Check:** `stat -f %Sp ~/.local/state/bob-migrate ~/.local/state/bob-migrate/state.tar` → `drwx------`, `-rw-------`.

## L5 — LOW — How the rename lands is unstated, and one global skill is missed

- **Where:** runbook:3 ("after … has landed"); runbook step 9 (`:169-176`); `~/.claude/skills/cleanup/SKILL.md:20,22`.
- **Repro:** `/bob-push` has no global link until step 9, so landing uses the old `/tracker-push`. Its UI/MANIFEST
  and help-drift triggers are scoped to `aitracker/web` and `aitracker` (old tracker-push SKILL.md:39,56,66,84),
  so on this push they see only deletions and skip `bob/**`. The global cleanup skill still says "Never run
  `pkill -f aitracker`" and names "ai-tracker dashboards"; after the rename the dangerous pattern is
  `pkill -f bob`, which also matches every process with an `…/AIengg/bob/…` path in its argv.
- **Way:** runbook preamble: "land by following `<worktree>/.claude/skills/bob-push/SKILL.md` (Read it), not
  /tracker-push". Step 9: add
  `sed -i '' -e 's/pkill -f aitracker/pkill -f bob or -f aitracker/' -e 's/ai-tracker dashboards/Bob dashboards/' ~/.claude/skills/cleanup/SKILL.md`.
- **Check:** `grep -rn 'aitracker\|ai-tracker' ~/.claude/skills/cleanup/SKILL.md ~/.claude/CLAUDE.md ~/.claude/rules/` → empty.

---

## Clean fix list

1. **H1:** `git rm -r --cached .claude/skills/bob-push .claude/skills/bob-add-contributor`; keep the `.gitignore`
   lines; fix `example-org/bob` → `example-org/ai-tracker` in the local copies; runbook step copies them into the
   primary and moves the old `tracker-push/`, `tracker-add-contributor/` dirs into the backup dir; correct the impl log.
2. **H2:** delete the sibling `mv`s (or use `git worktree move` after step 5); replace the set-url loop with `get-url`
   checks; call them worktrees.
3. **H3:** `pgrep -x claude` guard, `cp -p` backup, `json.loads` before writing, tmp created 0600 via `os.open`.
4. **M1:** reorder to quiesce → backup → mv + compat symlink → `worktree repair --relative-paths` (mapped new paths)
   → pull + migrate from the new path; say the compat symlink is permanent; check for `/bob/bob/config.json`.
5. **M2:** memory: existence guard, rename the `tracker-gap-…` file with its link, rewrite auth unsets to keep both
   names, symlink `old/memory` → `new/memory`.
6. **M3:** `GH_TOKEN=$(gh auth token --user mepritamm) gh repo rename bob -R mepritamm/ai-tracker --yes`.
7. **M4:** preamble (plain terminal, no `claude`, no Update between landing and step 1); port-scoped cloudflared
   kill; multi-pid-safe kill.
8. **M5:** a full reverse rollback (bootout `com.bob.*`, mapped repair paths, restore backups, links, GitHub name,
   revert range).
9. **M6:** README "Upgrading from ai-tracker" (`--migrate-state`, `service-reinstall`); name `TRACKER_*` as
   deprecated; drop "for one release".
10. **L1:** add `bob/*.lock` to `.gitignore`.
11. **L2:** "Bob" in ext_zzz_help.js:1817, help_content.py:529/915-930, app.js:2445.
12. **L3:** reverse grep for `example-org/bob`; worktree count 72.
13. **L4:** `umask 077` for the backup; `pull --ff-only personal main`; `test ! -e` before `mv`; full worktree check.
14. **L5:** land via the worktree's bob-push SKILL.md; sed the global cleanup skill.
