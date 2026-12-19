# Claude Code transcript retention — research (opus researcher, 2026-12-16)

Source: live docs at code.claude.com, read 2026-12-16 (changelog up to v2.1.345, 2026-12-10). Installed `claude --version` not checked.

## Sourced facts
1. **Setting** `cleanupPeriodDays`: whole number of days, default `30`, minimum `1`; `0` fails validation (no off switch; use e.g. `3650`). — https://code.claude.com/docs/en/settings-reference#cleanupperioddays, https://code.claude.com/docs/en/claude-directory#cleaned-up-automatically
2. **Scope**: any settings file (user, project, project-local, managed, `--settings`); normal precedence. A managed value runs the sweep even when a lower-priority file has errors. — settings-reference; https://code.claude.com/docs/en/settings#settings-precedence; claude-directory
3. **When**: a background sweep after a session starts, at most once per session; if any session on the machine swept in the last 24 h, this session's sweep waits ≥10 min (a session that exits sooner does nothing). Silent. — settings-reference; https://code.claude.com/docs/en/monitoring-usage#retention-sweep-event
4. **What is deleted** (under `~/.claude/`, older than the cutoff): `projects/<p>/<s>.jsonl` (+ `.orphaned-*`, `.superseded-*`), `projects/<p>/<s>/{subagents,tool-results,mcp-tasks}/`, `file-history/<s>/`, `plans/`, `debug/`, `child-logs/`, `paste-cache/`, `image-cache/`, `uploads/`, `dev-mods/`, `session-env/`, `tasks/`, `shell-snapshots/`, `backups/`, `feedback-bundles/`, `feedback/drafts/`, `usage-data/`, `skills|plugins/.trash/`, `plugins/mcpb/`, legacy `todos/`, `statsig/`, `logs/`.
   **Not deleted:** `sessions/`, auto memory, `history.jsonl`, `stats-cache.json`. — claude-directory
5. **Age basis**: not stated outright. The wording ("a session you haven't used for longer than…", snapshots deleted "about 30 days after the session last saved one") points to last write, not creation. UNRESOLVED. — settings-reference; https://code.claude.com/docs/en/checkpointing#automatic-tracking
6. **Exemptions and skips**:
   - Sessions started or last continued in Claude Desktop/Cowork are kept at any age (v2.1.248+), via `desktopSessionCleanupPeriodDays`, default `0` = no limit, user or managed scope.
   - Bare `claude -p --bare` doesn't sweep.
   - The sweep pauses when retention can't be determined. Documented skip reasons: `user_source_disabled`, `settings_unknowable`, `settings_invalid_key_set`, `remote_settings_unknowable`.
   — claude-directory; settings-reference#desktopsessioncleanupperioddays; monitoring-usage
7. **Changelog**:
   - 2.1.345: macOS managed-preferences `cleanupPeriodDays`/`desktopSessionCleanupPeriodDays` ignored again (as before 2.1.341).
   - 2.1.341: a value there deleted older conversations.
   - 2.1.310: fixed cleanup deleting recent files at very large values.
   — https://code.claude.com/docs/en/changelog

## Local checks (key names only)
- No `cleanupPeriodDays` / `desktopSessionCleanupPeriodDays` in any of these: `~/.claude/settings.json`, this repo's `.claude/settings.local.json`, `/Library/Application Support/ClaudeCode/managed-settings.json` (only key: `hooks`), `/Library/Managed Preferences/**` (only claudefordesktop plists; a binary plist may defeat the search).
- No `~/.claude/remote-settings.json`.
- Other repos' settings not checked.

## Why a 2026-07-31 transcript survives (plausible, not sourced)
- P1 (strongest): the Desktop/Cowork exemption. Check the transcript's `entrypoint`.
- P2: it was appended or resumed within the last 30 days (mtime, not first message).
- P3: the sweep paused because of an unreadable or invalid settings source.
- P4: another repo's settings set a large value.
- P5: sweep timing.
- P6: the delete failed.
- P7: a different `CLAUDE_CONFIG_DIR`.

## Implication for the retention readout (plan item #6)
- The readout shows the effective value: the first of managed → project-local → project → user that sets it; else "30 (default)".
- Label the age basis as last-write (approximate).
- Flag Desktop-entrypoint sessions as exempt.
- Never edit settings (decision 14).
