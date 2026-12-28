# Implementation review reconciliation (main thread, 2026-12-28)

These verdicts combine review A (`bob-rename-impl-review-A.md`) and review B (`bob-rename-impl-review-B.md`). The fixer applies only the accepted items, in the way the review's own "Way" line gives for each.

## Code agent (files under bob/, hooks/, scripts/, .gitignore, .claude/skills/, conventions.md)
- B-H1 confirmed (critical). Run `git rm -r --cached .claude/skills/bob-push .claude/skills/bob-add-contributor` and keep both untracked and gitignored, as they were before. The copies stay on disk in the worktree. In those local copies, revert `example-org/bob` to `example-org/ai-tracker`. Correct the impl log.
- A-F1 confirmed: add the sha256 guard to `_upgrade_created` (shared with `upgrade_wrapper`) and skip the write when the bytes are unchanged.
- A-F2 confirmed: `in_svc` also honours `AITRACKER_SERVICE_PID`, and the legacy bootout is deferred when in_svc.
- A-F3 confirmed: `svc_baked()` falls back to the legacy plist's PORT/HOST.
- A-F4 confirmed: honour the legacy `~/.ai-tracker-sched-optout`.
- A-F5 confirmed: refuse while either port file names a live listener. Drop `index.db*` from the migrated files; it's a cache.
- A-F6: superseded by B-M1, the runbook reorder.
- A-F7 confirmed, smallest fix: a relative symlink target, plus recreate the symlink when it's missing.
- A-F8 rejected as overengineered: F5's guard already rules out the concurrent writer.
- A-F9, F10, F11, F13 confirmed.
- A-F12 confirmed: add a conventions.md exception for `--migrate-state`'s writes and the CLI re-bake, worded like the existing exceptions.
- A-F14, F15, F16 confirmed (nits).
- B-L1 confirmed: add `bob/*.lock` to `.gitignore`.
- B-L2 confirmed: change the brand to "Bob" at ext_zzz_help.js:1817, help_content.py:529/915-930 and app.js:2445.

## Runbook/docs agent (reports/bob-rename-runbook.md, README.md)
- B-H2 confirmed: no `mv` of the linked worktrees; use `git worktree move` or leave them, and check with get-url.
- B-H3 confirmed: refuse if `pgrep -x claude`; back up with `cp -p`; `json.loads` before writing; create the temp file 0600 with `os.open`.
- B-M1 confirmed (replaces A-F6). Order: quiesce → backup → mv + permanent compat symlink → `git worktree repair` with mapped paths → pull → `bob --migrate-state` from the NEW path → check that no `/bob/bob/config.json` or old path is baked in.
- B-M2, M3, M4 confirmed. M3: `gh repo rename bob -R mepritamm/ai-tracker --yes` with the personal account token.
- B-M5 accepted, minimal: restore the backups, repair the worktrees, and boot out `com.bob.*` / reinstall `com.aitracker.*`. No more than that.
- B-M6 confirmed: a short README section, "Upgrading from ai-tracker".
- B-L3, L4 confirmed.
- B-L5: the landing push uses `/tracker-push` from the primary checkout, as the user asked (rejecting "use the worktree's bob-push"). Accepted: the runbook seds the global cleanup skill reference.
