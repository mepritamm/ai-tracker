# Claude Code sessions across the folder move (ai-tracker → bobthebuilder)

Research by an opus researcher, 2026-12-30. Local Claude Code is 2.1.358. Saved by the main thread
because the researcher had no write tool.

## Facts
1. **Slug.** The slug is the working-directory path with every non-alphanumeric character replaced by `-`
   (sourced: code.claude.com/docs/en/sessions). It is built from the **resolved physical path**, so a
   symlink at the old path gives the new slug (sourced: anthropics/claude-code#71568, staff). New slug:
   `-Users-example-user-Documents-Projects-AIengg-bobthebuilder`.
2. **Trap (#98899, open).** If the new slug is a symlink to the old real directory, `--resume` finds
   nothing. The real directory must carry the new physical-path name, and the old name is the symlink.
3. **Resume.** `--resume <id>` works from any folder. It searches the current project and its worktrees,
   then every project, but only when exactly one project holds that id. Duplicates break it, so move
   the slug folders and never copy them. `--continue` is per-folder, and after an unmigrated rename it
   silently starts a new session (#86713). The picker's Ctrl+A widens it to every project. `/cd` moves a
   running session to the new folder's storage.
4. **Memory** lives at `projects/<slug>/memory/` and is shared by the repo's worktrees. Moving the main
   slug folder moves the memory with it.
5. **Running process.** Renaming its launch folder with no symlink left behind breaks its Bash tool
   (#23755). Edits to hooks in settings.json apply live. `sessions/<pid>.json` records the cwd.
   Inferred: the process keeps writing to the slug it computed at start.
6. **Old path recorded** (observed, key names only):
   - `~/.claude.json` projects keys for ai-tracker plus 2 worktrees (trust, allowedTools, mcp lists,
     lastSessionId…)
   - `~/.claude/settings.json` drain-notes.py hook at lines 379, 420 and 525
   - 19 `jobs/*/state.json` files (cwd, originCwd)
   - `daemon/roster.json` cwd
   - `history.jsonl`: 648 lines with `project`
   - transcripts, which are full of absolute paths
   - skill symlink targets: unresolved by the researcher
   - an orphaned `claude-tracker` slug and key left from an earlier rename

## Lossless procedure (recommended order)
1. Pause Bob's pending worker, which runs `git worktree prune`. Then
   `mv ai-tracker bobthebuilder && ln -s bobthebuilder ai-tracker`. The symlink keeps every recorded old
   path working: running sessions, hooks, jobs, roster, the worktrees' .git files and launchd.
2. In `~/.claude/projects`, **mv** the main slug and every `…ai-tracker--claude-worktrees-*` slug to its
   bobthebuilder name, then `ln -s` each old name to its new name. Move, never copy.
3. Run `git worktree repair <new paths…>` in the new checkout before any symlink is removed.
4. Rewrite the 3 hook paths in `~/.claude/settings.json` (applied live).
5. Copy the `~/.claude.json` projects entries to the new keys, only with every Claude process
   stopped, because Claude rewrites that file. Otherwise accept one trust prompt.
6. Resume running sessions from the new folder (`claude --resume <id>`), or use `/cd <new>` inside each one.
7. Keep both kinds of symlink until no sessions, jobs or roster entry refers to the old path. Never
   hand-edit the jobs or roster files.

Inferred, not documented: that a running process keeps its starting slug, that the slug symlink is safe
while sessions run, and that writing `~/.claude.json` races with Claude's own writes.

Sources: code.claude.com/docs/en/{sessions,memory,claude-directory,permissions,settings};
github.com/anthropics/claude-code/issues/{71568,98899,86713,96323,23755}; git-scm.com/docs/git-worktree.
