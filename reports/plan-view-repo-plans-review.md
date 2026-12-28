# Plan view repo plans — adversarial review of f882df2 + reconciliation

Reviewer: `opus` (two `fable` runs broke: malformed / degenerate output; user said use opus).
Verdict: REFUTED as shipped. Both suites green in the worktree (test_plans 69, test_usage_acc 62); `node --check` clean on the 4 changed JS files; §5.4 wording verbatim; real session 7aabe36a picks PLAN-silent-build.md as kind `repo`.
Probe scripts (repros): /private/tmp/claude-501/s/025027510393/scratchpad/probes/p1.py … p6.py

## Findings, designed fixes, and the main thread's verdict

| # | Sev | Verdict | Apply? |
|---|---|---|---|
| F1 backfill never stops | High | confirmed (repro) | yes |
| F2 backfill cursor moves backwards | Med | confirmed (repro) | yes |
| F3 backfill prefilter misses Bash writes | Med | confirmed | yes |
| F4 detail pass counts api-request-blob as a revision | Med | confirmed (real session) | yes |
| F5 gone newest repo file hides the draft | Med | confirmed (repro) | yes |
| F6 Bash false positives read files the session never wrote | Med | confirmed; privacy (data note) | yes |
| F7 test gaps (backfill untested; blob test can't fail) | Med | confirmed (revert stays green) | yes |
| F8 relative plan path marks session "building" | Low | confirmed | yes (one-line) |
| F9 symlinked parent bypasses ~/.claude exclusion | Low | confirmed; safety | yes (one realpath check) |
| F10 index() opens index.db on every poll | Low | overengineered fix | NO — gating on PLANS_SEQ would go stale when the backfill adds rows; cost is one indexed GROUP BY |
| I4 FIFO swap between lstat and open | Info | pre-existing, not this change | NO — note only |
| I1–I3 name-rule edges, `cd X && sed -i rel`, gone repo plans not in index | Info | by design / signed rule | NO — note in commit message |

### F1 (usage_acc.py ~312-381, `_backfill_plans`)
`plans_backfill_done` is written, never read; after the last doc the cursor resets to ''/0 and restarts at doc 0, so every sweep re-reads up to the remaining 50 MB forever.
Fix: read `plans_backfill_done` in the existing `cache_meta` query; return 0 immediately when '1'; never reset the cursor after completion. Keep the shared 50 MB / 2 s budget and cursor keys.
Test: on a UsageAcc fixture, first call returns > 0, second returns 0 (patch `open` to raise on the second call). Red today.

### F2 (usage_acc.py ~351, ~368)
`off = pos` can land inside the 128 KiB look-back window, behind the saved offset (saved 4476, max_bytes=100 → 302).
Fix: `off = max(off_saved, pos)`; skip the backfill entirely when the remaining budget < 1 MiB. Keep the look-back for tool_use/tool_result pairing.
Test: that probe; assert new offset ≥ saved offset. Red today.

### F3 (usage_acc.py ~303, `_plan_line`)
Prefilter requires bytes `.md"`; `cat >> /x/PLAN.md <<'EOF'` serialises as `.md <<`, a quoted path as `.md\"`. Live sweep emits the event, backfill does not.
Fix: prefilter `b'.md' in raw` and one of `"Write"`/`"Edit"`/`"MultiEdit"`/`"Bash"`; skip non-Claude docs (`provider != ''`); skip lines larger than `record_budget` as the live sweep does. Do not change `_usage_line_events`.
Test: backfill a Bash-heredoc fixture; assert one plan row. Red today.

### F4 (providers/claude.py `_tp_step` ~3617-3647)
The api-request-blob copy of a tool call (same tool id, t=None) becomes an extra empty revision (session 7aabe36a shows a phantom v1 "Bash · session").
Fix: guard the three `plans.plan_event` calls with `o.get("type") not in _BLOB_TYPES` (same as the AskUserQuestion branch ~3671). `files`/commands unchanged.
Test: Write, then `cat >>` with result, then a blob duplicate → exactly two revisions, none with empty `t`. Today three.

### F5 (plans.py `build`, the `if not exists: … return None` branch)
Newest candidate is a gone repo file with no rebuilt body → returns no plan instead of falling back; index() lists the draft, so the row opens empty.
Fix: compute `_merged` before `_pick`; drop candidates with `exists False` whose path has no non-None `_body`. Keep decision 2's refusal of symlinked/oversized files.
Test: draft at T+10, successful Edit at T+50 on missing `wt/PLAN-x.md` → detail plan kind `draft`. Red today.

### F6 (plans.py `_bash_plan_write`)
(a) every line of the command is scanned, so a redirect inside a heredoc BODY counts as a write: `cat > notes.md <<'EOF'\n> PLAN.md is…\nEOF` → `/repo/PLAN.md`.
(b) `_SED_INPLACE_RE` matches anywhere, then any plan-named token counts: `sed -i '' 's/a/b/' src/x.py && cat reports/PLAN-x.md` → that file.
Fix: skip heredoc body lines (from the `<<TAG` line to the line equal to TAG); look for sed/perl -i targets only within the same `&&` / `;` / `|` / newline segment as the match. `cat >>` and `tee` must keep working.
Test: `_bash_plan_write` returns None for both commands and the parse yields no plan. Red today.

### F7 (tests)
No test touches `_backfill_plans` (removing its call from `sweep()` stays green). `test_plan_rollup_skips_rejected_and_blob_writes` can't fail on the blob skip (blob id `w3` has no result).
Fix: the F1–F3 tests; give the blob line a matching result so removing the `_BLOB_TYPES` skip turns it red (assert 2 tool events, not 3). Note: the skip changes Usage/Insights tool/img rollups (blob lines used to add t=0 rows) only for docs swept after this — keep it, say so in the commit message.

### F8 (plans.py `_work_after`)
`files` keyed by raw relative path, exclude set holds absolute paths → a rejected relative Edit after the reply reads `building`.
Fix: also treat a relative `p` as excluded when an excluded path ends with `os.sep + normpath(p)`. No new field.
Test: that probe → `replied`. Red today.

### F9 (plans.py `_candidate` / `is_repo_plan_path`)
String-only check: `repo/skills -> CLAUDE_HOME/skills` lets a ~/.claude file be read as a repo plan.
Fix: in `_candidate`, refuse when realpath(dirname(file)) is under realpath(CLAUDE_HOME). Keep the leaf O_NOFOLLOW.
Test: that probe → no plan.

## Clean fix list (to apply)
1. `_backfill_plans`: early return when done (F1), monotonic cursor + 1 MiB minimum budget (F2), loose prefilter + skip non-Claude docs + line cap (F3).
2. `_tp_step`: skip blob lines for plan events (F4).
3. `build()`: drop bodiless gone candidates before `_pick` (F5).
4. `_bash_plan_write`: skip heredoc bodies; segment-local sed/perl scan (F6).
5. Tests for F1–F6, F8, F9, plus the fixed blob test (F7); each proved red by reverting its fix.
6. F8 relative exclude; F9 realpath check.
Not applied: F10 (would go stale), I4 (pre-existing). I1–I3 + the t=0 tool-row change go in the commit message.
Not examined by the review: render-smoke tests, the dist bundle, the full gate.

## Fixes applied (worktree `plan-view-repo-plans`, branch `feat/plan-view-repo-plans`)

Each fix was proved red by reverting its own change, then green with it restored. Tests run with
`python -m unittest tests.test_plans tests.test_usage_acc` (139 tests, OK).

- **F1** `_backfill_plans` reads `plans_backfill_done` and returns 0 when set. Test
  `tests.test_usage_acc.PlanBackfillTests.test_backfill_runs_once_then_stops` — red (second call
  re-opened the transcript), green.
- **F2** cursor is `max(off, pos)`, and the pass is skipped when the remaining budget is under
  1 MiB. Test `test_backfill_cursor_does_not_move_backwards` — red (offset moved 4476 → 302),
  green.
- **F3** prefilter is `b'.md'` plus a `Write/Edit/MultiEdit/Bash` marker, non-Claude docs are
  skipped, and lines over `record_budget` are not parsed (the budget is passed from `sweep`).
  Test `test_backfill_counts_a_bash_heredoc_plan_write` — red (no plan row), green.
- **F4** the three `_tp_step` `plan_event` calls are gated on `o.get("type") not in _BLOB_TYPES`.
  Test `tests.test_plans.RepoPlanTests.test_blob_copy_of_a_plan_write_is_not_a_revision` — red
  (3 revisions), green.
- **F5** `build()` computes `_merged` first and drops `exists False` candidates with no non-None
  `_body`. Test `test_gone_repo_plan_without_body_falls_back_to_draft` — red (no plan), green.
- **F6** `_bash_plan_write` skips heredoc body lines and scans sed/perl targets only within the
  segment that runs them. Test
  `tests.test_plans.PlanEventTests.test_bash_heredoc_body_and_unrelated_sed_are_not_writes` — red
  (heredoc body read as a write), green; the existing heredoc/tee/append tests still pass.
- **F7** backfill tests above, plus `test_plan_rollup_skips_rejected_and_blob_writes` now gives
  the blob line a matching result and asserts 2 tool events. Proved red by removing the blob skip
  in `_usage_events_claude` (2 != 3), green with it.
- **F8** `_work_after` excludes a relative path whose absolute exclude entry ends with
  `os.sep + normpath(p)`. Test `test_relative_rejected_edit_after_reply_is_replied` — red
  (building), green.
- **F9** `_candidate` refuses when `realpath(dirname(path))` is under `realpath(CLAUDE_HOME)`.
  Test `test_symlinked_parent_into_claude_home_is_refused` — red (plan returned), green.

Not applied: F10 (would go stale), I4 (pre-existing). I1–I3 and the t=0 tool-row change are noted
in the commit message.

Deviations: the F2 skip lives inside `_backfill_plans` (not at the `sweep` call site), so a direct
caller with a sub-1 MiB budget also no-ops; the F6 test passes `cwd="/repo"` to `plan_event` so the
heredoc-body redirect actually resolves to a repo plan and goes red on the unfixed code.
