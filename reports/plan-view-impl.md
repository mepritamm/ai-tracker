# Plan view — server leg progress (branch `plan-view`)

Scope: SERVER + tests only, per the leg brief. No `aitracker/web/*` file was touched, no server was
started or stopped (8787/8790 untouched). The primary checkout was never edited.

## Files and functions

### New `aitracker/plans.py`
- `SID_RE`, `BACKUP_RE`; `is_plan_path(path)` (the one ".md under `config.PLANS`" test).
- `index()` — one `os.scandir(config.PLANS)`; `<sid>-drafts/*.md` (newest `.md` in the dir) and
  `*-of-<sid>.md`; skips symlinks/non-regular/over-cap; memoized on the dir tree's mtimes/sizes.
- `read_body(path, mtime, size)` — `O_NOFOLLOW`, regular, ≤ `PLAN_MAX_BYTES`, memoized `(path,mtime,size)`.
- `plan_event(tool, inp, ts, by, agent)` — the ONE Write/Edit/MultiEdit/Bash recogniser (Bash heredoc
  `cat > p <<'EOF' … EOF` / `<<EOF` / `<<-EOF`, `tee p`; `tee` without a heredoc is a body-less write).
- `backup_events(o)` / `read_backup(sid, name)` — snapshot `trackedFileBackups` and delta
  `trackingPath`/`backup`; null v1 names skipped; `SID_RE`/`BACKUP_RE` re-checked, `O_NOFOLLOW`,
  regular, ≤ cap.
- `is_human_reply(req)` — typed prompts only: not `from_tracker`, not `util.TRACKER_LINE_PREFIX`,
  not `Another Claude session sent a message…`, not `<…`.
- `status(plan_at, last_reply_at, work_after)` — pure → `(status, label)`.
- `build(sid, events, backups, requests, files, idx)` — the detail `plan` dict. File on disk is the
  body; events+backups merged by time (a backup equal to the previous known body is dropped, repeated
  snapshot entries deduped); Edit/MultiEdit rebuilt only on a unique `old` match, else `has_body:false`;
  numbering, +/- counts via `difflib`, cap 40 (newest kept, renumbered).
- `revision(sid, n, events, backups)` — body + unified diff vs the previous, 400-line cap, `None` when
  out of range.
- `row(sid, idx, seen_at, last_reply_at, tail_first, last_edit_at)` — the list-row `plan` shape.
- `list_plans(status, project, q, from, to, offset, limit)` — paged index.
- `get_plans(h, p)` / `get_plan(h, p)` / `register(extra_get, all_sessions, parse_any, plan_events)`.
  Registry functions are passed into `register` (and cached in `_REG`) so the standalone bundle, which
  has no package for relative imports, can call them. `_all_sessions`/`_parse_any`/`_plan_events` fall
  back to package imports for direct callers.

### `aitracker/config.py`
`PLANS`, `FILE_HISTORY`, `PLAN_MAX_BYTES = 262144`, `PLAN_MAX_REVISIONS = 40`,
`PLAN_DIFF_LINES = 400`, `PLANS_PAGE = 100` (all late-bound via `config.NAME`).

### `aitracker/providers/claude.py`
- Imports `plans`.
- `_tail_scan_raw` now also returns `last_reply` (newest typed prompt in the tail; tracker notes,
  hand-backs and `_prompt_kept` rejects excluded), `tail_first` (first timestamp in the window) and
  `last_edit` (newest non-plan Write/Edit/MultiEdit). `_session_meta` carries them; `list_sessions`
  rows carry `last_reply_at` / `tail_first_at` / `last_edit_at`.
- `_PASS_NAMES` gains `plan_events`, `plan_backups`; `_tp_init` seeds both; `_tp_step`:
  `file-history-snapshot`/`-delta` lines go to `plans.backup_events` and return; Write/Edit/MultiEdit/Bash
  tool_uses append `plans.plan_event(...)`. Fold kind bumped `claude.transcript.v1` →
  `claude.transcript.v2`.
- `_agent_file_pass` collects `plan_events`; `parse_agents(..., plan_events=None)` merges them
  (copy, `by="agent"`, the agent's short label). Cached entries are never mutated.
- `parse_session`: copies the cached lists, merges agent events (sorted), builds `result["plan"]`
  before `build_overview`, passes `plan=` to it.
- `ClaudeProvider.plan_events(sid)` → `(events, backups)` from the cached main pass + `parse_agents`.

### `aitracker/providers/base.py`
`Provider.plan_events(self, sid): return [], []`.

### `aitracker/registry.py`
- `from . import plans` (top-level; `plans` imports only config/util, so no cycle).
- `all_sessions()`: `plans.index()` once; each row gets `s["plan"] = plans.row(sid, idx, seen_at, …)`
  (`seen_at` is `0` for a manual unread mark, so the badge honours it), and an awaiting row's
  `now_line` becomes `⧖ plan awaiting your review` unless a `⧖` wait/permission line already owns it.
- `parse_any()`: `d.setdefault("plan", None)` (Auggie/Augment get null at the seam).
- `plan_events(sid)`: dispatches to `provider_for(sid).plan_events(sid)`.

### `aitracker/overview.py`
`build_overview(..., plan=None)`: after running agents, before the in-progress todo:
`now = "⧖ Plan awaiting your review — " + _first_line(title, 120)`, `now_kind = "plan"`.

### `aitracker/server.py`
`/api/plans`, `/api/plan` added to `_RO_GET_ALLOW`; bottom-of-file
`_plans_register(EXTRA_GET, all_sessions, parse_any, plan_events)`.

### `scripts/bundle.py`
`plans.py` added to `ORDER` (before providers/registry/server); `plans.` rewritten to `plans_`.
`plans.py` exports the matching aliases (`plans_index`, `plans_row`, `plans_build`, `plans_status`,
`plans_plan_event`, `plans_backup_events`, `plans_is_plan_path`, `plans_is_human_reply`,
`_plans_index`, `_plans_row`, `_plans_register`). Verified: `make bundle` compiles and the standalone
`dist/tracker.py` serves `/api/plans`, a Claude detail `plan`, a list row `plan`, and
`list_plans()` from a temp `HOME`.

### `.claude/rules/conventions.md`
Data note for `~/.claude/plans` + `~/.claude/file-history`, worded as plan §3.2 (user-approved,
decisions 16 and 19).

## Shapes as built

Detail `plan` (Claude; `null` for Auggie/Augment and Claude sessions with no plan file):
```json
{"path": "…/.claude/plans/<sid>-drafts/plan-for-review.md", "kind": "draft|native",
 "title": "first '# ' line, else file stem", "body": "file on disk (≤256 KiB)",
 "truncated": false, "updated_at": 1766524080.0,
 "status": "awaiting|replied|building", "status_label": "Awaiting your review|You replied|Being built",
 "revisions": [{"n":1,"t":"…","tool":"Write|Edit|MultiEdit|Bash|backup",
                "by":"session|agent|outside","agent":null,"added":25,"removed":0,
                "has_body":true}],
 "edited_outside": false, "edited_outside_at": null}
```
List-row `plan` (all providers, set at the seam): `{"at": <mtime>, "unread": bool,
"status": "awaiting|replied|building|unknown", "status_label": "…"}` or `null`.
Awaiting rows also get `now_line = "⧖ plan awaiting your review"` unless the row already has a
`⧖` wait/permission line.

`GET /api/plans?status=&project=&q=&from=&to=&offset=0&limit=100` →
```json
{"plans": [{"sid","title","project","cwd","path","kind","updated_at","status",
            "status_label","revisions":null,"live","unread"}],
 "total": N, "offset": o, "next_offset": o+len | null,
 "counts": {"awaiting","replied","building","unknown","all"},
 "projects": [...], "now": <epoch>}
```
Sorted `updated_at desc, sid`. `limit` clamped 1..100 (default 100), `offset` ≥ 0; bad ints fall
back like `/api/narration`. `from`/`to` are `YYYY-MM-DD` local days, inclusive, malformed ignored.
`counts` are computed after project/q/date filters and before the status filter + paging, so the
chips stay meaningful; `projects` after q/date filters (ignoring project/status) so the picker
stays usable.

`GET /api/plan?id=<sid>` → `{"plan": <detail plan>}`. When the session's transcript is gone
but its plan file is still indexed, the plan is built from the file (so an index row never 404s);
404 only when neither exists.
`GET /api/plan?id=<sid>&rev=<n>` → `{"n","t","tool","by","body"|null,"diff"|null}`;
400 for a non-uuid id or non-integer rev; 404 when the revision is out of range.

## Tests
`tests/test_plans.py` (31 tests, stdlib unittest) covers: index both name shapes + symlink/.txt/
non-uuid/oversize ignores; `plan_event` Write/Edit/MultiEdit/Bash heredoc+tee/non-plan/malformed;
backup snapshot/delta/null/bad-name/oversize/symlink; status four cases + tracker-note/hand-back
exclusion; Claude Write→reply→Edit = 2 revisions awaiting; reply + non-plan write = building;
reply-only = replied; tracker note + hand-back stays awaiting; backup revision only when new;
edited-outside flag with the file winning; same-body mtime skew not flagged; subagent heredoc
revision; ambiguous Edit rebuilds no body; 45-revision cap keeps newest and renumbers; tail-scan
reply/edit fields; row statuses/unread; overview plan line + agents precedence; Auggie/Augment
`plan: null` at the seam; row `plan` + unread flips; awaiting now_line + permission line wins;
routes registered + in `_RO_GET_ALLOW`; bad id 400; rev out of range 404; paging over 250 plans
(limit 100/500/x, offset 200, counts stable across pages); date/query filters.
`aitracker/cli.py` `_selfcheck()` gains `test_plan_view_claude_and_auggie`.

### Red proofs (each fix reverted with a scoped Edit, test watched fail, then restored)
| Fix reverted | Test that went red |
|---|---|
| `is_human_reply` tracker/hand-back/`<` exclusions | `StatusTests.test_only_typed_prompts_are_replies`, `PlanBuildTests.test_tracker_note_and_handback_do_not_count_as_reply` |
| `build` body-vs-newest-revision comparison | `PlanBuildTests.test_edited_outside_flag_and_file_wins` |
| Write `plan_event` append in `_tp_step` | `PlanBuildTests.test_write_reply_edit_is_awaiting_with_two_revisions` |
| `all_sessions` `s["plan"] = plans.row(...)` | `SeamTests.test_rows_carry_plan_and_unread_flips` |
| `build_overview` plan branch | `OverviewTests.test_awaiting_plan_line_and_agents_win` |
| `_RO_GET_ALLOW` plan paths | `RouteTests.test_registered_and_read_only` |
| `parse_agents` plan-event merge | `PlanBuildTests.test_subagent_heredoc_revision` |
| `plans.row` unknown-window branch | `RowTests.test_row_statuses_and_unread` |
| tail-scan `last_reply`/`tail_first`/`last_edit` | `TailScanTests.test_reply_window_and_last_edit` |
| revision cap keeps newest | `PlanBuildTests.test_revision_cap_keeps_newest_and_renumbers` |
| backup equal-to-previous drop | `PlanBuildTests.test_backup_revision_only_when_new` |
| `parse_session` `result["plan"] = plans.build(...)` | `PlanBuildTests.test_reply_only_is_replied` |
| index symlink + regular-file guards | `PlanIndexTests.test_symlinked_md_is_skipped` |
| `_read_capped` size cap | `BackupTests.test_read_backup_guards` |
| `is_plan_path` root guard | `PlanEventTests.test_non_plan_and_malformed` |
| `_apply_edits` unique-match rule | `PlanBuildTests.test_ambiguous_edit_has_no_rebuilt_body` |
| `get_plan` uuid guard | `RouteTests.test_bad_id_and_missing_revision` |
| `get_plans` limit clamp | `RouteTests.test_paging_over_250_plans` |
| `q` filter | `RouteTests.test_date_and_query_filters` |
| `/api/plan` orphan fallback (test written first, watched 404) | `RouteTests.test_plan_without_a_transcript_still_reads` |
All restored; `python -m unittest tests.test_plans` is green (31 tests).

## Deviations from the plan (deliberate)
1. **`edited_outside` mtime clause.** The plan says "file body differs from the newest
   transcript-derived body, **or mtime newer than every revision**". Applied literally, every plan
   is flagged: a real Write's file mtime is ~1.3 s after its transcript timestamp (measured on
   849bdd21). As built: when a transcript-derived body exists, only a body difference flags; the
   mtime clause (with 2 s skew) is used only when no body could be reconstructed. The body-differs
   case the plan tests is unchanged.
2. **`/api/plans` counts/projects scope.** The plan says they cover "the filtered set before paging".
   As built, `projects` is computed after q/date filters (ignoring project/status) so the picker
   doesn't collapse to the selected project, and `counts` after project/q/date but before the status
   filter so the status chips keep showing their totals (matching the mockup).
3. **`revisions` on index rows is `null`** (the shape allows `count|null`); computing counts would
   require parsing every session's transcript on every page.
4. **UI tests not added here.** The SPA source checks and the `tests/test_render_smoke.py` plan
   fixture in §3.4 belong to the UI legs (no `web/` files in this leg's scope).
5. **`plans.register` takes the registry functions as arguments** rather than importing them, so the
   standalone bundle can register the routes; the package path is unchanged behaviourally.
6. **Tail-scan reply parity.** `_tail_scan_raw` applies `_prompt_kept` in addition to
   `plans.is_human_reply`, so its `last_reply` matches the detail's `requests` filter (`Caveat:` and
   `[Request interrupted` are not replies either).
7. **List status for plans whose session is outside the provider's list window** is `unknown` (no
   cheap reply/tail data), never a fabricated awaiting.

## Other test files touched (not new tests)
- `tests/test_pass_cache.py`: fold cache key `claude.transcript.v1` → `claude.transcript.v2` (the
  plan requires the bump so a cached pass can't lack the new keys).
- `tests/test_tunnel_readonly.py`: the exact `_RO_GET_ALLOW` set gains `/api/plans`, `/api/plan`.

## Gate status
- `python -m unittest tests.test_plans`: 31 tests OK (after every red proof restored).
- `python -m unittest tests.test_page_bundle tests.test_integration.TestBundle tests.test_pass_cache
  tests.test_tunnel_readonly tests.test_plans`: OK (bundle rebuilt first; re-run after the
  status-rename and orphan-route changes).
- `make check`: PASS on the final HEAD (`EXIT=0`, the runner prints `selfcheck ok`), including
  after the orphan-route addition and the bundle/status-rename fixes.
- `python -m aitracker --selfcheck`: 5467 tests, one failure —
  `test_suite_never_reads_the_real_config_json` (`tests/test_wrapper_health.py`). This is a
  pre-existing full-discover ordering effect, not this change: `test_term_vt.py`'s
  `TestTermRendererConfigDefault` reloads `config`, which resets `config.CONFIG_FILE` to the
  package dir, and `TestSuiteHermetic` runs later in the same process. Reproduced with just those
  two classes on this tree (it fails there too); `make check` runs each module in its own
  subprocess, where `test_wrapper_health` passes. The earlier run's `test_resume_identity`
  error was a load-sensitive mock flake; it passes alone and did not recur.
## Classic UI (branch `plan-view`, this leg)

Scope: the classic session detail card, the rail badge, the Board/Overview surfacing, the shared
Resume handler extraction, and the "Notes" rename. No server file was changed in this leg. The
control-room `agentplan` panel and the Plans index pill are the next leg.

### Shared Resume function
- **`resumeHandlers(sid)`** in `aitracker/web/ext_launch.js` returns the one `{resume, resumeOn, open,
  external}` map for a session's split button. `external` calls `openTerm(mode, extra, picked, sid)`
  (the fourth arg was added; `target = sid || cur`, and the recreate retry passes `sidAtClick` through),
  so the pane, the plan card and any later caller share exactly one handler set. It is exported as
  `window.ExtLaunch.resumeHandlers`.
- Callers: the classic detail pane (`termSplitOn(split, resumeHandlers(cur))`) and the plan card
  (`termSplitOn(split, window.ExtLaunch.resumeHandlers(sid))`, with `planResumeFallback` only when
  `ExtLaunch` is absent). No new `/api/` resume route: Resume is still `ExtVT.open(..., "resume")`,
  external is still `POST /api/term/open`, and the resume dialog/wrapper/model re-pick is untouched.

### Files
- `aitracker/web/ext_launch.js` — `resumeHandlers(sid)`, `openTerm(..., sid)`, `ExtLaunch.resumeHandlers`,
  pane switched to the shared map.
- `aitracker/web/app.js` — `planBadge(p)` (inline clipboard SVG + unread dot, from the list row's `plan`);
  `renderPlanCard(plan, now)` (moves the existing `#card_plan`: full-width `span2` before `.statecol`
  while `awaiting`, else after `#card_todos` in `.statecol`), `planSetStatus`/`planSetFlag`/`planSetTitle`/
  `planSetPath`, `planRenderRevisions`, `planInlineDiff`, `renderPlanResume`, and the wide reading dialog
  (`ensurePlanWide`/`openPlanWide`/`closePlanWide`/`planWideShow`). The body is `mdBlock(text)` in a
  `.plan-body` scroller (no clamp; `scrollTop` reset only when `updated_at`/body changes, otherwise the
  reader's position is kept). `planFetchRevision` caches by `(sid, updated_at, rev)`. Status text is
  `plan.status_label` verbatim; no status label is written in JS. `openNow`/`flashTo` target
  `card_plan` (`plan:"card_plan"` in the jump map). Exports are wrapped in
  `typeof window!=="undefined"` so the `paintJobGateway`→`render` slice a node harness evaluates
  (tests/test_bg_job_rows) does not need a browser global. "Open file" is intentionally hidden:
  there is no generic safe file-open route for `~/.claude/plans`, so the path is shown as text
  instead of a dead link.
- `aitracker/web/index.html` — `#card_plan` (status chip, Resume slot, Read wide, flag, title, body,
  revisions, diff, path) between `#ext_vt` and `.statecol`; the notes panel label is now "Notes".
- `aitracker/web/app.css` — `.planbadge`, `#card_plan` placement, `.planchip`, `.planflag`, `.plantitle`,
  `.plan-body` (full body, `max-height:min(70vh,900px)`, reading padding, markdown block styles),
  `.planrevs`/`.planrev`/`.plandiff`/`.planfile`, `.plan-wide` dialog width.
- `aitracker/web/ext_cr_board.js` / `.css` — `sessionTile` adds `cr-tile--plan-awaiting` from
  `s.plan.status === 'awaiting'`; `tileLine` owns the structural second line with
  `⧖ plan awaiting your review`; CSS uses the same `--state-awaiting` left accent as `--awaiting`.
- `aitracker/web/ext_cr_detail.js` / `.css`, `aitracker/web/ext_cr_dialogs.js` — the notes panel label and
  help entry are "Notes" (panel id `plan` unchanged, so saved order/collapse state survives).
- `README.md` — a "Plan for review" entry; "Plan on the go" → "Notes".
- Tests: `tests/test_plan_classic_ui.py` (new), `tests/test_render_smoke.py` (plan fixture + card/rail
  assertions), `tests/test_list_headline_ui.py` (tile line/modifier + CSS accent), `tests/_websrc.py`
  (`AITRACKER_WEB_DIR` A/B hook; `find_def` keeps an `async` prefix), `tests/test_ui_modules.py`
  (`_openModal`/`_closeModal` added to the runtime bridge; `("title","app.js")` ceiling 45 → 50).

### Verification
- `unset TRACKER_AUTH OR_KEY_CMD; python -m unittest tests.test_plan_classic_ui` — 15 tests OK.
- `tests.test_render_smoke` — 10 tests OK; the assembled bundle loads through the last ext file in both
  themes, the classic card renders block markdown, the server label, the Resume split and full-width
  placement, Auggie gets no card, and the rail row has the SVG + unread dot.
- `tests.test_list_headline_ui` — 17 tests OK. `tests.test_ui_modules`, `tests.test_image_gallery`,
  `tests.test_term_theme`, `tests.test_ui_primitives`, `tests.test_plans`, `tests.test_pass_cache`,
  `tests.test_tunnel_readonly`, `tests.test_bg_job_rows` — OK. The first full-gate run caught the
  unguarded `window.renderPlanCard` export in the `test_bg_job_rows` node slice; it is guarded and
  that module passes.
- Red proofs (each fix reverted with a scoped Edit, the named test watched fail, then restored; the
  restored tree was diffed against a pre-proof backup and is byte-identical):

  | Reverted fix | Test(s) that went red |
  |---|---|
  | `resumeHandlers(sid)` extraction + export + pane call | `ExtLaunchSharedHandlerTests.test_handlers_are_defined_once_in_ext_launch_and_exported`, `test_classic_pane_and_plan_card_use_the_same_handlers`, `test_handler_map_has_all_four_actions_and_reuses_existing_routes` |
  | `plan.status_label` in `planSetStatus` | `ClassicPlanCardTests.test_status_label_is_server_owned_and_not_hard_coded` |
  | `mdBlock(text)` body render | `test_full_markdown_body_without_a_clamp`; `test_render_smoke.TestRenderSmoke.test_classic_renders_fixture_panels` |
  | `planBadge(s.plan)` in `sessionRow` | `test_plan_badge_uses_the_server_row_with_inline_svg_and_unread_dot`; `test_render_smoke...test_plan_row_badge_uses_inline_svg_and_unread_dot` |
  | `plan:"card_plan"` in `openNow` | `test_now_jump_map_targets_the_plan_card` |
  | "Read wide" defaulting to the latest revision instead of the current file | `ClassicPlanCardTests.test_read_wide_defaults_to_the_current_file` |
  | `plan.edited_outside` flag | `ClassicPlanCardTests.test_edited_outside_flag_uses_server_fields` |
  | revision timeline reading `plan.revisions` | `ClassicPlanCardTests.test_revision_timeline_and_diff_fetch` |
  | `statecol.insertBefore(card,todos.nextSibling)` | `test_placement_toggles_between_full_width_and_after_todos` |
  | `#card_plan` markup / `.plan-body` + `.plan-wide` CSS | `PlanHostTests.test_index_has_the_card_and_required_ids`, `test_css_has_plan_body_and_wide_dialog_rules` |
  | "Plan on the go" → "Notes" | `PlanHostTests.test_notes_rename_is_complete_in_web`, `test_index_has_the_card_and_required_ids` |
  | board plan line + modifier + CSS accent | `CrHeadlineRenderTests.test_plan_awaiting_owns_the_structural_line_and_modifier`, `HeadlineCssTests.test_plan_awaiting_uses_the_awaiting_left_accent` |

  `test_no_new_resume_api_route_string` is a guard, not a fix: it stays green on the pre-UI tree.

## Control room (branch `plan-view`, this leg)

Scope: the control-room Plan panel, its shared-helper extraction, and the tests/gate. No server file
was changed. The board awaiting tint and the `"Plan on the go"` → `"Notes"` rename were already landed by
the classic leg; both were verified here (the board modifier/CSS and all six label sites), not re-done.

### Shared vs new
- **One shared namespace, not a second renderer.** `app.js` now exposes `window.PlanView` (a `var
  PlanView` + guarded assignment; named in `tests/test_ui_modules.py`'s `RUNTIME_BRIDGE` so the
  classic→CR identifier ratchet stays at 82). It wraps the classic card's own `planRenderRevisions`,
  `openPlanWide`, `closePlanWideFor` and `planResumeFallback`. The panel calls `PlanView.*`; it does not
  re-implement the revision strip, the Body/Diff dialog, or the resume fallback.
- **Existing helpers reused as-is:** `mdBlock` (full document markdown), `ExtLaunch.resumeHandlers(sid)`
  (the shared `{resume, resumeOn, open, external}` map, exactly as the classic card/pane use), `termSplit`
  + `termSplitSet`/`termSplitOn`/`termSplitSnapshot`/`termSplitRestore`, `termResumable`/`termExtAllowed`/
  `termExtProbe`, `fmtClock`, `emptyHtml`, `setPanelBody`/`setPanelCount`, and the `.planchip`,
  `.plan-body`, `.planrevs`, `.planrev`, `.planflag` styles.
- **New:** `STATE_PANELS` gains `["agentplan", "Plan for review"]` immediately after `decisions`; the
  per-poll `run("agent plan", …)` call; `agentPlanStatusChip` (server `status_label`, `data-status` from
  the server `status`), `agentPlanBodyHtml`, and `renderAgentPlan` in `ext_cr_detail.js`; the
  `.crd-plan-bar`/`.crd-plan-meta`/`.crd-plan-actions`/`.crd-plan-resume`/`.crd-plan-revs` rules and the
  panel-scoped `.plan-body` measure in `ext_cr_detail.css`. The notes panel keeps id `plan` and its
  saved layout state.
- **Classic helpers extended, not forked:** `planRenderRevisions(plan, sid, now, opts)` accepts an
  `opts.el` host (per-element paint memo) and `opts.onPick`; the classic call is unchanged. `openPlanWide
  (rev, src)` accepts an explicit `{sid, plan, owner}` so the control room reads the session it is
  rendering rather than the classic pane's `lastData`; `closePlanWideFor(owner)` closes the dialog only
  when that owner opened it.

### Behaviour
- Status chip text is `plan.status_label` verbatim; the only status-derived UI is the awaiting tint
  (`crd-tint-awaiting`) and the board/rail behavior the classic leg already shipped.
- The whole plan renders as block markdown in a scrollable `.plan-body` starting at the top. A poll with
  the same plan does not rebuild the panel; the reader's `scrollTop` is kept. A changed body rebuilds and
  starts at the top again.
- The `edited_outside` flag renders the server's `edited_outside_at` as `edited outside the session (HH:MM)
  — the file on disk wins`.
- Revisions render through the classic strip. Clicking one opens the classic wide dialog's Body/Diff on
  `GET /api/plan?id=<sid>&rev=<n>`; "Read wide" opens the current file (rev 0). Both pass the panel's
  own `{sid, plan, owner: "agentplan"}`. The revision fetch is `raw` for this opener: the classic card's
  `sessJSON` stale-checks against the classic pane's `cur`, which would return `STALE` for a different
  control-room session, so the panel's revision read is a plain `fetch` of the id it is showing.
- Resume is a `termSplit` wired to `ExtLaunch.resumeHandlers(sid)` (fallback `PlanView.resumeFallback`),
  with the same `termSplitSnapshot("agentplan:")`/`termSplitRestore` poll preservation as the classic
  card. No new route. "Read wide" is built with the shared `uiButtonHtml` primitive (not a hand-rolled
  `crd-btn`), so the detail primitive gate stays green.
- A session with no plan gets an honest empty panel and no Resume control; Auggie/Augment stay `plan:
  null` at the seam.

### Tests
- `tests/test_plan_control_room.py` (new, 12 tests): registry order + notes id/label; the per-poll render
  call; server-field/helper wiring; the server-owned status chip; the `PlanView` namespace; `openPlanWide
  (rev, src)` and `planRenderRevisions(..., opts)`; no "Plan on the go" left in `web/`; board tint/CSS;
  panel CSS. Node tests extract the shipped `renderAgentPlan`/`agentPlanStatusChip`/
  `agentPlanBodyHtml` and drive them: awaiting tint, full body, flag, revision/wide handlers, shared
  Resume map, scroll memory on an identical poll, reset on a changed body, empty panel, and
  replied/building labels.
- `tests/test_render_smoke.py`: the Control-Room observation now records the `agentplan` body, class,
  status chip and Resume host. Claude asserts the full block body, `Awaiting your review`, the awaiting
  tint and Resume; Auggie asserts the honest empty panel and no Resume.
- `tests/test_ui_modules.py`: `PlanView` is added to `RUNTIME_BRIDGE` (the sanctioned shared plan
  surface), so the classic→CR identifier ratchet stays at its baseline.

### Red proofs (each fix reverted with a scoped Edit, watched fail, then restored)
| Reverted fix | Test(s) that went red |
|---|---|
| `agentplan` registry entry | `test_registry_has_agentplan_after_decisions_and_notes_keeps_its_id`; `test_render_smoke...test_control_room_renders_fixture_panels` |
| `run("agent plan", …)` call | `test_main_render_pass_paints_the_panel_with_the_live_session`; `test_render_smoke...test_control_room_renders_fixture_panels` |
| `agentPlanBodyHtml` `mdBlock` | `ControlRoomPlanRenderTests.test_awaiting_panel_renders_body_flag_revisions_and_shared_resume` |
| `plan.status_label` in `agentPlanStatusChip` | `test_status_chip_is_server_owned`; `test_replied_and_building_chips_use_the_server_label` |
| `fmtClock(edited_outside_at)` in the flag | `test_awaiting_panel_renders_body_flag_revisions_and_shared_resume` |
| `window.PlanView = PlanView` | `test_plan_view_namespace_exports_the_shared_helpers` |
| `openPlanWide(rev, src)` source | `test_wide_dialog_reuses_the_classic_one_with_an_explicit_source` |
| `planRenderRevisions(..., opts)` onPick | `test_wide_dialog_reuses_the_classic_one_with_an_explicit_source` |
| `planFetchRevision(..., raw)` for the control-room opener | `test_wide_dialog_reuses_the_classic_one_with_an_explicit_source` |
| hand-built `crd-btn` Read wide button (pre-fix) | `tests.test_cr_detail_primitives.TestDetailControlsUseSharedPrimitives.test_no_hand_built_legacy_controls_outside_pinned_mounts` |
| `ExtLaunch.resumeHandlers(sid)` in the panel | `test_awaiting_panel_renders_body_flag_revisions_and_shared_resume` |
| `.crd-plan-bar` CSS | `test_panel_css_has_the_reading_measure` |
| `["plan", "Notes"]` label | `test_notes_rename_is_complete_in_web`, `test_registry_has_agentplan_after_decisions_and_notes_keeps_its_id` |
| board `cr-tile--plan-awaiting` modifier | `test_list_headline_ui.CrHeadlineRenderTests.test_plan_awaiting_owns_the_structural_line_and_modifier` |

### Verification
- `unset TRACKER_AUTH OR_KEY_CMD; python -m unittest tests.test_plan_control_room` — 12 tests OK.
- Touched set together (`test_plan_control_room tests.test_render_smoke tests.test_ui_modules
  tests.test_plan_classic_ui tests.test_list_headline_ui tests.test_cr_detail_agents_pill_and_markdown
  tests.test_bg_job_rows tests.test_capability_table tests.test_page_bundle tests.test_tsplit_header
  tests.test_cr_crossview`) — 145 tests OK.
- `unset TRACKER_AUTH OR_KEY_CMD; make check` — PASS on the final tree (`selfcheck ok`, exit 0; 249 modules).
  The first run caught one real regression: the hand-built Read wide button failed
  `tests.test_cr_detail_primitives`; it now goes through `uiButtonHtml` and the re-run is green.
- Serve-time smoke on `127.0.0.1:8812` (worktree server, stopped by PID afterwards): `/` contains
  `agentplan`; `/api/plans?limit=2` returns paged rows with `next_offset`; `/api/session?id=849bdd21…`
  carries `plan` (2 revisions, `edited_outside: false`); `/api/plan?id=…&rev=2` returns the body; a
  `../etc` id is 400.

## Known limits

- Plans index paging is by offset: if plans change between two page loads, a row that re-sorts across the page boundary can be skipped (duplicates are dropped by sid); reopening the view or changing a filter reloads from offset 0 and brings it back.

## Sync (2026-12-25)

- **Rebase** (solo branch) of plan-view onto `personal/main` **f037be2**; new head **5082c97**. The internal merge cf6eff2 was dropped (it had no hand resolution) and its two sides replayed linearly; the UI normalisation was already in the old base 2d2bfbd, so the incoming commits were Setup and Help (f0dc3b0..c9b3f0e) plus f037be2 (docs/skills only).
- **Conflicts, both sides kept:** `conventions.md` (both data notes), `server.py` `_RO_GET_ALLOW` and `test_tunnel_readonly.py` (help + plans routes); `ext_cr_dialogs.js` (main deleted the old CAPABILITIES list; the Notes rename moved to its new home, `help_content.py`); `ext_cr_board.js` (help and plans view slots, appended, `viewSlots`); `ext_cr_boot.js` (`showView`, `go`, the `events:v` emit beside main's `cfg` handling, plans mount beside help mount); `events.py` / `test_events.py` (the `plans` and `cfg` counters both in the payload).
- **One sync-caused failure fixed** (commit 5082c97): `test_help_content.test_every_view_has_topic_and_hint` needs a `view:plans` topic and a `plans` hint in `help_content.py`; added both.
- **Review fixes from 19dcdd6 present:** `_plans_version` in `events.py`, `read_backup`'s realpath check (`plans.py:315`), "Notes ·" in `ext_cr_detail.js`; no "Plan on the go" left in `aitracker/`.
- **Tests:** the 16 listed UI/plan modules green one per process (node v26.15.0, render smoke ran); full gate green in the commit hook on d989ced (same code tree as 5082c97). `make check` on 5082c97: 255/256 modules, `test_mcp_drift.test_nonregular_symlink_and_nul_paths` failed once (a background thread hit the patched `json.loads` reading the real `mix.json`), green when rerun alone. No UI-contract (manifest, token, z-index) ratchet failed.
- **Pushed** `plan-view` to `personal` as a new branch (no force).

## UI contract (2026-12-25)

Compliance pass against the tracker-gap UI contract, on top of 5082c97 (merge base `personal/main` f037be2; `personal/main` has since moved to 60ecd91, not synced here). An earlier pass was cut off mid-way; its edits were kept and checked, then finished.

- **Rule 1, module placement.** The plan reader both views render (status chip, revision strip, revision fetch, diff lines, wide Body | Diff dialog) moved out of app.js into the Shared module as `window.PlanReader` (shared.js) with its styles in shared.css; app.js keeps only the classic card's layout. The `PlanView` bridge (app.js surface read by the control room) and its `RUNTIME_BRIDGE` entries are gone. The control-room Plan panel and the Plans index no longer call classic's `ExtLaunch.resumeHandlers` or `PlanView.resumeFallback`: both take the control room's own handler set (`crResumeHandlers`, the detail header's; exposed to the Plans index as `CR.detail.resumeHandlers`). Plans "Open session" is `UI.nav.open('session', {id, panel: 'agentplan'})`; the 'session' target hands the panel to `CR.detail.revealPanel` before it opens the session, replacing the Plans view's 30-try DOM poll of `#cr-view-detail [data-panel=agentplan]`. Classic's `ExtLaunch.resumeHandlers` (ext_launch.js) is unchanged. ext_plans.js/css stay `cr` in `MANIFEST`.
- **Rule 2, tokens.** No colour literal, fallback, z-index literal or new token in the plan CSS/JS. The duplicated `.planchip`/`.planrev`/`.cr-plans-chip`/`.cr-plans-open-session` colour rules were removed (the primitives own them). The Plans row's own `--accent` focus ring was replaced by the one shared ring (only its offset stays, because the scrolling list clips an outset ring). The rail badge's unread dot is `ui-dot data-state=awaiting`.
- **Rule 3, primitives.** Status chips are `UI.chip` (state tone) in all three surfaces; revision chips are `UI.chip` filter chips with `aria-pressed`, their hover help is `UI.tooltip` (no `title=`); the Plans status filters are `UI.chip` filters, its search is `UI.input`, Open session is `UI.button`; the wide dialog's close is an icon `UI.button` with `aria-label="Close"` and its Body | Diff switch is `UI.seg` tabs; the dialog opens through `UI.modals` (`_openModal`, before it is shown, so an Escape close restores the hidden overlay). Read wide is a `ui-btn` whose visible label is its accessible name (the earlier `aria-label` hid "Read wide" from speech input). The badge is `ico("clipboard")` (sprite `i-clipboard`, with 📋/❐ in the emoji/text glyph maps so it follows the chosen icon style, as test_icons requires) with `role=img` and an accessible name. `hidden` replaces `style.display` on the flag, revision strip and diff; both revision strips are `role=group` "Plan revisions". The Plans row time's full date is `UI.tooltip`. The Plans view's own document Escape listener was removed (one Escape router): Escape no longer closes an expanded row; a second click or Enter/Space does. The project picker and date inputs stay native (no primitive exists). The Plans board pill stays a `cr-pill` button like its sibling pills. A body that cannot go through `mdBlock` is now `UI.esc`'d instead of written raw.
- **Rule 4, render smoke** (tests/test_render_smoke.py). New `test_plans_view_renders_rows_and_preview` mounts `CR.plans` with stubbed `/api/plans` and `/api/plan` answers, checks no error, one row with title and label, the status chips, and that a row click opens the full block body with Open session and Resume. New `test_plan_surfaces_leak_no_internal_label` checks the classic card, the control-room panel and the Plans view each show visible text, the server label, and no `undefined`/`null`/`NaN`/`[object Object]`, hidden aria label or raw status key. The rail-badge assertion follows the `ui-dot` dot. Red proofs (scoped edit, watched fail, restored): classic chip rendering `plan.status`; classic card hidden; CR chip showing the raw key; CR panel throwing; Plans chip with the raw key; Plans row throwing; badge dot class reverted.
- **Rule 5.** The smoke runs light and dark, both views, Claude and Auggie: Auggie gets `plan: null`, no classic card and the control room's empty panel. No new token, so both palettes are covered by the existing ContrastTests/PaletteParityTest (green).
- **Rule 6.** conventions.md's update-channel note now names "a config counter and a plans counter". The plan-view data note still matches plans.py (lists `~/.claude/plans/`, reads drafts and `*-of-<sid>.md`, named file-history backups only).
- **Rule 7, ratchets.** Only lowered, to the measured values: `title app.js` 50→45, `escape ext_plans.js` 1→0, `escape shared.js` 3→2, `(classic, cr)` 82→80, `(cr, classic)` 25→22, `(cr, shared)` 18→14; `PlanView`, `_openModal`, `_closeModal` left `RUNTIME_BRIDGE`.
- **Tests added/changed and proved red** (each fix reverted with a scoped edit, watched fail, restored): test_plan_classic_ui (status chip via PlanReader, sprite badge, revision strip wiring, current-file wide read, shared CSS, primitives and accessible names, revision tooltip), test_plans_index_ui (UI.nav Open session and CR Resume set, hover help/focus ring/escape), test_plan_control_room (CR Resume set, server-owned chip, shared reader, UI.modals order, raw fetch, named revision group), test_ui_nav (`session` target reveals a panel), test_render_smoke (above), test_ui_modules (lowered identifier and Escape ratchets).
- **Full suite before the commit** (one module per process): 256 modules; the sync of the shared reader also needed `crResumeHandlers` extracted in test_external_terminal_setting/test_tsplit_header's harnesses and the plan block moved above shared.css's last-place read-only rule (test_cr_readonly_ui).
