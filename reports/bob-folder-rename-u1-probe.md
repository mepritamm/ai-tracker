# U1 probe — Claude Code resume resolution across a symlinked old project slug

Date: 2026-12-30
Claude Code version (scratch config): `2.1.358 (Claude Code)`

## Setup

- Scratch config: `CLAUDE_CONFIG_DIR=/private/tmp/claude-501/s/763579857901/scratchpad/u1cfg` on every invocation.
- Scratch project folders:
  - real: `/private/tmp/claude-501/s/763579857901/scratchpad/u1/newproj`
  - `oldproj` -> `newproj` (symlink)
  - `elsewhere` (separate real dir)
- Verified project slugs (Claude replaces `/` and `.` with `-`):
  - new: `-private-tmp-claude-501-s-763579857901-scratchpad-u1-newproj` (real directory)
  - old: `-private-tmp-claude-501-s-763579857901-scratchpad-u1-oldproj` -> `./-private-tmp-claude-501-s-763579857901-scratchpad-u1-newproj` (relative symlink)
- One transcript in the real project dir: `840007aa-d036-4391-85e8-2b8e50b54330.jsonl`; session id `840007aa-d036-4391-85e8-2b8e50b54330`. No other session files in either project dir. Running from `elsewhere` also made Claude create its own empty project dir (`...-u1-elsewhere`, containing only `memory/`).
- All commands were run with subprocess timeouts (60 s for resume-by-id / continue, 15 s for the interactive listing), stdout/stderr captured, exit code and timeout recorded. No credentials were supplied and no login was attempted.

## Results

### Case A — `claude --resume <id> -p "hi" --output-format json` from `elsewhere`, old-slug symlink PRESENT

- Exit code: 1. Timed out: no. stderr: empty.
- stdout (single JSON line; relevant fields quoted verbatim):
  `"session_id":"840007aa-d036-4391-85e8-2b8e50b54330"` ... `"is_error":true` ... `"api_error":"no_credential"` ... `"result":"Not logged in · Please run /login"`
- Verdict: **GOOD — session found.** Resolution succeeded and failed only at the auth step, as expected with an empty scratch config. Two runs (`u1-caseA-run.json`, `u1-caseA-rerun.json`) were identical.

### Case B — same command from `elsewhere`, old-slug symlink REMOVED (control)

- Only `u1cfg/projects/<old-slug>` was removed; the real dir and `u1/oldproj` symlink stayed. The old-slug symlink was restored afterward.
- Exit code: 1. Timed out: no. stderr: empty.
- stdout (relevant fields verbatim): `"session_id":"840007aa-d036-4391-85e8-2b8e50b54330"` ... `"api_error":"no_credential"` ... `"result":"Not logged in · Please run /login"`
- Verdict: **GOOD — session found, same as Case A.** The old-slug symlink is not needed for cross-project `--resume <id>` to resolve the session.

### Case C — `claude --resume` (no id) from `newproj`, interactive pty, ~15 s

Run once with the old-slug symlink present and once with it removed (control). Both runs were identical.

- Exit code: null (killed at the 15 s timeout). Timed out: yes.
- Visible output (ANSI stripped, verbatim text): `Welcome to Claude Code v2.1.358`, then `Let's get started.` and the first-run theme chooser `Choose the text style that looks best with your terminal` (`Auto (match terminal)`, `Dark mode`, ...). No session list was rendered.
- Verdict: **INCONCLUSIVE for duplicate/once/absent listing.** The empty scratch config stops at first-run onboarding before any `/resume` session enumeration, so the symlink and control are indistinguishable. This is a limitation of the empty-config setup, not evidence about listing behavior.

### Case D — `claude --continue -p "hi" --output-format json` from `newproj`

Run with the old-slug symlink present and with it removed (control). Both runs were identical.

- Exit code: 1. Timed out: no. stderr: empty.
- stdout (relevant fields verbatim): `"session_id":"840007aa-d036-4391-85e8-2b8e50b54330"` ... `"api_error":"no_credential"` ... `"result":"Not logged in · Please run /login"`
- Verdict: **GOOD — `--continue` resolves the session from the new folder in both symlink states.**

## Bottom line

- The symlinked old-slug did **not** make cross-project `claude --resume <id>` see the session twice or report it not found: from `elsewhere`, the session resolved identically with the old-slug symlink present (Case A) and removed (Case B).
- `claude --continue` from `newproj` also resolved the session identically with and without the old-slug symlink (Case D).
- The interactive `/resume` listing could not be evaluated: the empty scratch config stops at first-run onboarding before session enumeration (Case C), so no once-vs-twice conclusion is possible from this setup.

## Limitations / notes

- "Found" means resolution reached the auth step (`no_credential` / `Not logged in · Please run /login`). No authenticated API call was made, by design.
- One early capture (`u1-caseA.json`, stderr `No conversation found with session ID: 840007aa-d036-4391-85e8-2b8e50b54330`) predated the transcript being placed in the project dir and is invalid; it was excluded from the verdicts.
- The resume runs appended to the transcript (it grew from 112306 to 170377 bytes). Later records carry the invoking folder's cwd: final distinct `cwd` values were 21x `.../u1/newproj` and 11x `.../u1/elsewhere`; all 142 records carry the same sessionId. This did not change the A/B/D outcomes.
- Case C's pty capture required a Python pty (macOS `script` failed with an ioctl error). The listing itself was blocked by onboarding, not by the pty.

## Cleanup

`u1` and `u1cfg` were removed after the captures; both paths were verified absent (`ls` -> `No such file or directory`). Nothing else was removed. This report is the only artifact left in place.
