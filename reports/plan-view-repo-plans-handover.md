# Handover: Plan view misses plans written inside the repo

Written 2026-12-28. Base: `personal/main` at `30811c6` (Plan view + Artifacts tab landed).

## The contract (user, verbatim)
> "why the plan wasnt picked up by the our recently built plan view? please make sure to incorporate, plan -> implement -> adversial review with fable all via /tracker-gap and then /branch-sync -> /tracker-push . make sure to run the gates only in the end right before push, do not run it before that, also ensure that all your agents folllow the same"

| Clause | Status |
|---|---|
| Explain why the plan was missed | Discharged (below) |
| Plan → implement → adversarial review on `fable`, via `/tracker-gap` | Not started |
| `/branch-sync` → `/tracker-push` | Not started |
| Gate only once, right before the push; every agent follows it | Not started (rule recorded in memory `gate-cadence.md`) |

## Symptom
Session "showroom-fly-test" (Claude Code, branch `docs/azure-speech-key`) wrote and revised its plan at
`reports/studio-build/PLAN-silent-build.md` inside its own repo. Its detail view shows "PLAN FOR REVIEW — No plan for this session", and the Plans index doesn't list it.

## Root cause
`aitracker/plans.py` only recognises plans under `~/.claude/plans/`:
- drafts: `~/.claude/plans/<sid>-drafts/*.md`
- native: `~/.claude/plans/*-of-<sid>.md`
- revisions: transcript Write/Edit/MultiEdit/Bash calls, and `file-history` backups, **only when the target is a `.md` under `~/.claude/plans/`**.
A plan written anywhere else, which is how most sessions write them (a repo `reports/`, `docs/`, `PLAN*.md`), is invisible.
The read-access data note in `.claude/rules/conventions.md` (the "plan view" note) is scoped to `~/.claude/plans` too, so widening the read needs that note changed, with the user's approval (they approved each earlier widening explicitly).

## Decisions to put to the user before code
1. **What counts as a plan file outside `~/.claude/plans/`.** Recommended: a `.md` the session itself wrote or edited (from its transcript) whose file name matches `plan` case-insensitively (`PLAN-*.md`, `*-plan.md`, `plan.md`). Alternatives: any `.md` under `reports/` or `docs/`, or also files the assistant *calls* a plan in its text.
2. **Source of the text.** Recommended: the file on disk at the transcript-recorded absolute path (regular file, no symlink, ≤ 256 KiB, same as today), falling back to the content the transcript wrote when the file is gone. "File wins, flagged" (decision from the Plan view) still applies.
3. **Several plan files in one session.** Recommended: newest-written is the session's plan; the others show as earlier plans in the revision list.
4. **The data-note wording** for reading those repo paths (the planner drafts it; the user approves it).

## Where to land it (shared seam, both providers)
- `aitracker/plans.py`: plan discovery and revisions (the `~/.claude/plans` filter is the line to widen).
- `aitracker/providers/claude.py`: whatever extracts plan-target tool calls from the transcript (it filters on the plans directory).
- Auggie keeps returning `plan: null` (decision from the Plan view).
- `.claude/rules/conventions.md`: the plan-view data note.
- Tests: `tests/test_plans.py` (a session that writes `reports/x/PLAN-foo.md` gets a plan; a non-plan `.md` does not; a symlink or a file over 256 KiB is refused), plus one render-smoke check that the classic Plan card and the index show it. Prove each red by reverting the fix.

## Process rules for whoever builds it
- Worktree off `personal/main` (`git fetch personal`), never the primary checkout.
- Plan by a separate `opus` agent → user sign-off on the 4 decisions → implement through `/tracker-gap`.
  The sonnet route is broken (`model_not_found`): implement on `haiku`, fall back to `fable`. Review: one adversarial review on `fable` → reconcile → apply the fixes.
- **Gate only once:** agents commit with `--no-verify` (the commit hook runs the full gate) and run only the single new test cases they must prove red/green. No `make check`, no module sweeps before the end.
- Then `/branch-sync`, the full gate (`unset TRACKER_AUTH OR_KEY_CMD; make check`, 600 s timeout), then `/tracker-push`.
  Known: `test_models_write.test_template_v2_proxy_gets_tracker_key` fails if `OR_KEY_CMD` is set in the shell; it is the same on a clean `main`.
- Plain git, one command per Bash call; never `git stash`, never `pkill -f aitracker`, never touch ports 8787 or 8790.
- Restart with `make serve` to see it.
