# Session view redesign (placement P2)

Durable file for the approved plan `plan-for-review.md` (8123ca79-9902-4bb3-a45f-f3ca8750229b).

## Contract (verbatim user asks)

1. "I would like to design something where the conversation spills out into the left hand side, right below those resume and other buttons and also fold the image into the state / evidence section, design it such a way its much more readable and usable. Also for the classic view fold that into a config setting where the user can select the view what they owuld want and then drop the back to classic dashboard view button, instead of that fold it into a config setting"
2. "instead of the conversation in the left keep it in the right, just right below those buttons 'resume'"
3. "I pick P2"
4. "The conversation label must come below the overview, conversation and then narration. Not how the screenshot showed us, get it fixed"

## Discharge ledger

| # | Clause | Status |
|---|--------|--------|
| 1 | Conversation on the right, below the resume/other buttons (P2) | discharged — `.crd-col-convo` holds the eyebrow + `.crd-now` + timeline, DOM-first and grid-column 2 on wide; `test_p2_layout_places_every_region` + `test_p2_columns_place_side_and_convo` |
| 2 | Fold images into the state/evidence section (segmented rail) | discharged — State/Evidence/Images `UI.seg` rail; `.crd-images` in `[data-rail-tab=images]`; Auggie tab disabled; `renderImageGallery(opts.open)` |
| 3 | Classic view folded into a Config setting (UI_VIEW) | discharged — `config.UI_VIEW` (cr\|classic, default cr), served pre-paint via `__UI_VIEW__`, Config → Interface → View `serverRow`, `chooseView()` POSTs |
| 4 | Drop the "back to classic dashboard" button | discharged — `.cr-back` + `ui:backToClassic` gone; `test_no_cr_back_button_or_handler` |
| 5 | Right column reads overview → CONVERSATION label → narration (Now card, then TIMELINE) | discharged — `.crd-goalline` moved to the top of `.crd-col-convo`, above the eyebrow; `test_overview_leads_then_conversation_label_then_narration` + `test_p2_layout_places_every_region` (`convoChildOrder`) |
| 6 | Left column shows its full content from the top (no clipped stat chips) | discharged — grid row is a definite `minmax(0, 1fr)`; each column its own scroll pane; the inert `position: sticky` side column is gone; `.crd-col > * { flex: 0 0 auto }` keeps the clamped overview from collapsing; `test_p2_columns_are_two_scroll_panes_not_a_clipped_sticky_side` |

Control inventory (plan § F): every control preserved, at-risk wiring handled —
`focus-agents` and `revealPending` select the panel's rail tab first; the fork card
is appended to the Evidence group body; `.crd-phone-awaiting` stays a direct
`.crd-columns` child; narration has its own `run("narration", …, .crd-goalline)`
step; `#crd-hb-body` / `#crd-spine-body` unchanged. `test_every_detail_control_still_renders`
asserts every fixture entry against both the Claude (extended) and Auggie fixtures.

## Plan sections

- A. Layout placement P2 (ext_cr_detail.js + .css, shared.js renderImageGallery opts.open)
- B. Config key UI_VIEW (config.py, index.html, page.py, server.py, ui.js, shared.js chooseView, ext_cr_dialogs.js)
- C. Removals (back button, tracker.ui writes)
- D. Migration (localStorage tracker.ui → server UI_VIEW)
- E. Help (help_content.py)
- F. Control inventory (every existing control survives; fixture generated from base; smoke self-check)

## Test red-proof log (each proved red by a scoped revert, then restored)

- **P2 follow-up (this round).**
  - `test_page_css.test_p2_columns_are_two_scroll_panes_not_a_clipped_sticky_side` (new): RED when `position: sticky; top: 0` is put back on the `.crd-col-convo, .crd-col-side` pane rule ("the side column must not be position: sticky"). Restored → green.
  - `test_cr_detail_latest_and_now.test_overview_leads_then_conversation_label_then_narration` (new): RED when `.crd-goalline` is moved back into `.crd-lead` ("the overview must sit above the Conversation label"). Restored → green.
  - `test_render_smoke.test_p2_layout_places_every_region` (updated): RED on the same revert ("narration still in the side column"); it now also asserts the `convoChildOrder` goalline=0 → eyebrow → now → body.
  - `test_cr_agent_map_entry.test_skeleton_button_between_row2_and_the_lead_panels` (lower bound moved from `.crd-goalline` to `.crd-statchips`, which the move made the lead's first panel): RED when `.crd-statchips` is placed above `.crd-id-row3`. Restored → green.

- `test_cr_routes.TestApiConfigUiView` (3): RED when `UI_VIEW` removed from `config.EDITABLE` (2 failures + 1 error: "unknown config key" / "invalid value"). Restored → green.
- `test_cr_board_gateway.TestViewPickerRemovals.test_no_cr_back_button_or_handler`: RED when a `class: 'cr-back'` button restored to the topbar. Restored → green.
- `test_cr_board_gateway.TestViewPickerRemovals.test_interface_renders_a_ui_view_server_row`: RED when the View `serverRow` key renamed away from `UI_VIEW`. Restored → green.
- `test_cr_board_gateway.TestViewPickerRemovals.test_boot_migrates_tracker_ui_to_server_key` (new): RED when the `migrateUiView();` boot call is dropped. Restored → green.
- `test_cr_detail_primitives` rail control: RED when `selectRailTab`'s `hidden` toggle is neutralised. Restored → green.
- `test_image_gallery` opts.open: RED when `renderImageGallery` ignores `opts`. Restored → green.
- `test_page_css.test_p2_columns_place_side_and_convo`: RED when the wide `grid-column` values are swapped. Restored → green.
- `test_render_smoke.test_p2_layout_places_every_region`: RED when `.crd-statchips` restored into `.crd-header`. Restored → green.
- `test_render_smoke.test_every_detail_control_still_renders`: RED when `data-act="collapse-all"` renamed. Restored → green.
- `test_ui_nav`/`test_ui_theme` view persistence: RED when `UI.view.set` writes `localStorage['tracker.ui']`. Restored → green.

## Notes / deviations

- **P2 follow-up layout fix (round 2).** The clipping's cause: `.crd-col-side` was `position: sticky; top: 0` with `max-height: 100%` inside a CONTENT-SIZED grid row. A sticky box taller than its scrollport does not stick — scrolling `.crd-columns` slid the whole side column up with the content and its first stat chips were cut mid-chip. Fix: the grid row is now `minmax(0, 1fr)` (definite, = the visible area), `overflow: hidden` on the grid, and each column is its own scroll pane (`overflow-y: auto; min-height: 0`), so both always start at their own top. A second-order bug fell out of that: a definite-height flex column shrinks its children, and the clamped overview (`overflow: hidden` ⇒ automatic minimum size 0) collapsed to 0px — fixed with `.crd-col > * { flex: 0 0 auto; }`.
- The overview paragraph is `.crd-goalline` (server `headline`), moved from `.crd-lead` to the top of `.crd-col-convo`. `paintGoalLine` already selected from the root, so no renderer change. Its 3-line clamp + click-to-expand are unchanged.
- Help text updated in step (`help_content.py` `view:detail` body) — the narration is no longer described as sitting above the rail.
- Screenshots: `reports/session-view-shots/detail-light.png` / `detail-dark.png` (worktree server on 8801, session 8123ca79) show the overview above the CONVERSATION label and the left column full from "Open agent map".

- The tracker-gap pre-commit UI gate `tests/test_ui_control_classes.py` does NOT exist on this branch's base (`ab23dc0`); it is uncommitted in the `plan-view-controls` worktree. Run against this tree it fails ONLY on `ext_plans.js`'s `cr-plans-resume-btn`, a pre-existing defect that `personal/main` (`09352bd`) has since fixed — not introduced by this change (no new `primaryCls`/`caretCls` in the diff). The change adds a `UI.seg` control, which that gate's docstring calls always-safe.
- The plan's "Risky spot" fallback was used: `viewStored()` keeps a harness-only `localStorage['tracker.ui']` read, used only when `html` has no `data-view` (the production page always has one). This avoided sweeping ~12 test harnesses.
- `test_help_screen_exec.test_classic_hash_switches_to_control_room` now asserts the contract change (no `tracker.ui` write) rather than the switch, because that harness's `documentElement` is a no-op dummy that can't observe `data-view`.
- Branch base is `ab23dc0`, behind `personal/main` (`09352bd`); not rebased (uncommitted WIP; not pushed), so the ext_plans gate fix is absent locally. Not part of this deliverable.

## FINAL layout spec — supersedes "P2" and the earlier "overview in the right column" instructions

Contract, verbatim:

5. "the conversation must stay in the right hand side as per the artifact design and the state/evidence must utilised it, and the image must be folded into the evidences section. divide the space into 2, with conversation and narration stay in the right and the other state, evidence stays in the left. The overview and the chips must stay on top of both the state and evidence on the left and the narration and conversation on the right."
6. "I saw the conversation being too large can you decrease the width a bit ? if those whitespaces being properly utilised"

This supersedes ledger clause 5 above (which put the overview + label before the Now card in the right column): the overview now lives in a full-width band ABOVE both columns, and the right column reads narration (Now card) → CONVERSATION label → TIMELINE.

### Discharge ledger (final spec)

| # | Clause | Status |
|---|--------|--------|
| 7 | Full-width band across the top spanning both halves: header, then overview, then stat chips; "Open agent map" beside the chips; Heartbeat as a collapsed row under them (spine with it) | discharged — `.crd-band` is the first child of `.crd-columns`, `grid-column: 1 / -1`, holds `.crd-goalline`, a `.crd-bandrow` (`.crd-id-row3` + `.crd-statchips`), then the heartbeat/spine panels; heartbeat+spine default COLLAPSED (`OPEN_BY_DEFAULT` no longer lists them); `test_p2_layout_places_every_region` (bandHasGoalline/bandHasStatchips/bandHasIdRow3/bandHasHeartbeat/bandBeforeColumns), `test_cr_detail_latest_and_now` |
| 8 | Two equal columns 50/50, no empty gutter | discharged — `grid-template-columns: minmax(0,1fr) minmax(0,1fr)`; `test_p2_columns_place_side_and_convo` |
| 9 | LEFT: State then Evidence stacked, both shown, with Expand all/Collapse all; segmented State\|Evidence\|Images control REMOVED | discharged — two `.crd-rail-sec` sections each with its own Expand/Collapse pair (`data-col="state"`/`"evidence"`); no `crd-rail-seg`/`selectRailTab`/`railTab`; `test_no_segmented_rail_and_both_groups_always_shown` |
| 10 | Images: collapsible card INSIDE Evidence using shared `renderImageGallery`; omitted for Auggie | discharged — `.crd-imagescard` panel appended to the Evidence group body at mount, `renderImageGallery(..., {open:true})` inside, `hidden` when no images; `test_p2_layout_places_every_region` (imagesInEvidence + imagesCardHidden) |
| 11 | RIGHT: narration (Now card) → CONVERSATION label → TIMELINE | discharged — `.crd-now` precedes `.crd-col-eyebrow` precedes `.crd-col-body` inside `.crd-col-convo`; `test_overview_in_band_then_narration_conversation_label_timeline` + `test_p2_layout_places_every_region` (`convoChildOrder`) |
| 12 | Timeline text capped at a reading measure (~80ch) inside the half | discharged — `.crd-col-convo .crd-timeline-panel { max-width: 80ch }` |
| 13 | Left column not clipped at top; both columns scroll to their last item | discharged — two-row grid (`auto minmax(0,1fr)`), each column its own scroll pane (`overflow-y:auto; min-height:0`); `test_p2_columns_are_two_scroll_panes_not_a_clipped_sticky_side` |
| 14 | Narrow ≤1024px: one column — header/overview/chips, then narration+conversation, then State, then Evidence | discharged — band resets to `grid-column:auto; grid-row:auto` (order 0), convo `order:1`, side `order:2` (State then Evidence stacked); 1024px media rule |
| 15 | Every control in the plan's Control inventory still renders/works; code that selected a rail tab first now just scrolls (tabs gone) | discharged — `focus-agents` and `revealPending` drop `selectRailTab` and just expand + `scrollIntoView`; `test_every_detail_control_still_renders` passes on Claude + Auggie fixtures |
| 16 | Setup and Help in step for the new detail layout + UI_VIEW setting | discharged — `view:detail` body rewritten; `config:interface` already names UI_VIEW (Config → Interface → View); `test_help_content`, `test_help_state`, `test_help_screen_exec`, `test_help_blocks_exec`, `test_models_ui` green |

### Round-3 red-proof log (each proved red by a scoped revert, then restored)

- `test_page_css.test_p2_columns_place_side_and_convo`: RED when the columns reverted to `minmax(320px,400px) minmax(0,1fr)`. Restored → green.
- `test_page_css.test_p2_columns_are_two_scroll_panes_not_a_clipped_sticky_side`: RED when `grid-template-rows` reverted to `minmax(0,1fr)` (no band row). Restored → green.
- `test_cr_detail_latest_and_now.test_overview_in_band_then_narration_conversation_label_timeline`: RED when the Now card moved below the CONVERSATION label. Restored → green.
- `test_cr_detail_primitives.test_no_segmented_rail_and_both_groups_always_shown`: RED when a `crd-rail-seg` token was reintroduced. Restored → green.
- `test_cr_heartbeat_ui.test_panel_default_collapsed`: RED when heartbeat/spine restored to `OPEN_BY_DEFAULT`. Restored → green.
- `test_render_smoke.test_p2_layout_places_every_region`: RED when the overview moved out of `.crd-band` into the conversation column. Restored → green.

### Round-3 notes

- `.crd-lead` is gone; the band (`.crd-band`/`.crd-bandrow`) replaces it. `.crd-col-rail` and the `UI.seg` rail are removed.
- Sync: branch rebased onto `personal/main` (`26cf893`, the tracker-gap layout/scroll rules) before this round; work intact.
- Screenshots `reports/session-view-shots/detail-light.png` / `detail-dark.png` re-captured for the final layout.

## Review reconciliation

The orchestrator's verdict: all 10 findings in `reports/session-view-review.md` are
**confirmed, accepted**. Applied in the review's order; each fix carries its test, proved
red by reverting the fix (scoped Edit) and restored.

| id | verdict | commit |
|---|---|---|
| B1 | confirmed, accepted | `334eb9c` (+ `cd4f079` follow-up: the narrow implicit rows were shrinking to ~100px under the definite-height grid, so the stacked conversation overflowed over State/Evidence; `grid-auto-rows: max-content` keeps the stack sequential. Verified with headless Chrome at 900px and 500px: one column, side x=24 w=852, below the conversation.) |
| M1 | confirmed, accepted | `2e4501c` |
| M2 | confirmed, accepted | `4e303dd` |
| M4 | confirmed, accepted | `16273ca` (with M5) |
| M5 | confirmed, accepted | `16273ca` (with M4) |
| m2 | confirmed, accepted | `8d238e6` |
| m1 | confirmed, accepted | `26aaac3` |
| M3 | confirmed, accepted | `2aa37ae` (with m4) |
| m4 | confirmed, accepted | `2aa37ae` (with M3) |
| m3 | confirmed, accepted | `a5c945a` |

### Red-proof status (per finding)

- B1 — red when `grid-row: auto` is removed from the 1024px block; red again when
  `grid-auto-rows: max-content` is removed. Restored → green.
- M1 — red when the rows revert to `auto minmax(0,1fr)` / `overflow: hidden`. Restored → green.
- M2 — red when the loading/error rules name only `.crd-col-body`/`.crd-header`. Restored → green.
- m2 — red when the wide `max-height: none` rule is removed. Restored → green.
- M4 — red when `applyServerUiView` sets the view unconditionally (`afterSameClassic` becomes
  `classic`). Restored → green.
- M5 — red when the POST-success branch does not `setView(want)` (`view` becomes `cr`).
  Restored → green.
- m1 — red when the View row also calls `chooseView` (2 POSTs, not 1). Restored → green.
- M3 — red on a scratch `web/` copy with the review's three mutations (fork card always
  hidden → `.crd-forkcard` reported hidden; agents pill dead → agents panel stays collapsed;
  overview toggle dead → `crd-goal-open` never set). Restored → green.
- m3 — red when the two Config strings are reverted. Restored → green.

Touched modules run one per process (`tests.test_page_css`, `test_render_smoke`,
`test_cr_board_gateway`, `test_ui_control_classes`, `test_help_content`, `test_help_state`,
`test_help_screen_exec`, `test_help_blocks_exec`, `test_models_ui`): all green. The full
suite runs once after branch-sync (not run here, per the gate cadence).

Screenshots re-captured for the final layout: `reports/session-view-shots/detail-light.png`
(wide, light), `detail-dark.png` (wide, dark), `detail-900.png` (900px, one column).

## Follow-up 1 — overview in the band, heartbeat into the left column

Contract, verbatim (2026-12-26):

> "can you move the overview right below the chips covering the entire space and the heartbeat must be squeezed into left panel where state and evidence is there. By this conversation starts from a bit upwards such that its easily readable. Take favourable decisions where the main focus is on the conversation and narration"

### Discharge ledger

| # | Clause | Verdict |
|---|--------|---------|
| F1.1 | Overview moves directly BELOW the chip row and spans the full width | **discharged** — `.crd-band` is now `.crd-bandrow` (agent map + stat chips) → `.crd-goalline`, `grid-column: 1 / -1`; `test_render_smoke.test_p2_layout_places_every_region` (`bandChildOrder.row < goal`) |
| F1.2 | Overview clamped to 2 lines with an expand toggle (reuse the existing one) | **discharged** — `-webkit-line-clamp: 2` (was 3); the existing click → `.crd-goal-open` toggle is unchanged; `test_page_css.test_band_overview_clamp_and_heartbeat_fit_the_half_column`; measured 36.4px = 2 lines live |
| F1.3 | Heartbeat leaves the band: compact collapsed card at the TOP of the LEFT column, above STATE | **discharged** — `.crd-hb` (and its alternate `.crd-progress` spine) are the first children of `.crd-col-side`; the full-width heartbeat row is gone; `test_p2_layout_places_every_region` (`bandHasHeartbeat` false, `sideHasHeartbeat`, `sideChildOrder.hb < state < evidence`) |
| F1.4 | Its one-line summary (out/in/cached/calls/age/agents) stays visible when collapsed and fits the half column | **discharged** — collapsed the panel head still renders `.crd-panel-count` (unchanged behaviour); new CSS lets the head `flex-wrap: wrap` and the summary `min-width: 0; overflow: hidden; text-overflow: ellipsis`; live at 1280 the summary renders on one line (panel 567px) without clipping |
| F1.5 | RIGHT column order unchanged (Now → CONVERSATION → TIMELINE), starting directly under the overview | **discharged** — skeleton DOM untouched for `.crd-col-convo`; `convoChildOrder` assertion still passes |
| F1.6 | Tighten the vertical gaps so the conversation starts higher | **discharged** — `.crd-columns` gap 18→12px, `.crd-band` gap 14→8px, and the ~56px full-width heartbeat row is gone; conversation label top 675 → 603px at 1280×713 viewport (Now card 598 → 526) |
| F1.7 | Narrow ≤1024px: header, chips, overview, conversation, then heartbeat, State, Evidence | **discharged** — the heartbeat rides inside `.crd-col-side` (order 2), so the narrow stack is band (chips+overview) → convo (order 1) → side (heartbeat, State, Evidence); measured at 900px: convo top 760, side top 1420, side's first child `data-panel="heartbeat"` |
| F1.8 | Every control in the control-inventory test still renders | **discharged** — `test_ui_control_classes` + `test_render_smoke.test_every_detail_control_still_renders` green on Claude and Auggie fixtures |
| F1.9 | Setup and Help in step where it describes the heartbeat / band placement | **discharged** — `help_content.py` `view:detail` body rewritten (chips → clamped overview; heartbeat leads the left column); the Config "Progress view" row's description no longer says "full-width band"; `test_help_content`/`test_help_state`/`test_help_screen_exec`/`test_help_blocks_exec` green |
| F1.10 | Loading/error must not leave the moved heartbeat visible | **discharged** — `.crd-col-side` added to the `.crd-is-loading` / `.crd-is-error` hide lists; `test_page_css.test_loading_and_error_hide_every_per_session_region` |

### Red-proof log (each proved red by a scoped revert, then restored)

- `test_render_smoke.test_p2_layout_places_every_region` — RED with the overview restored above the chip row
  (`1 not less than 0`); RED again with the heartbeat section moved between State and Evidence
  (`{'hb': 2, 'state': 1, ...}`).
- `test_page_css.test_band_overview_clamp_and_heartbeat_fit_the_half_column` — RED with the clamp back at 3 lines.
- `test_page_css.test_loading_and_error_hide_every_per_session_region` — RED with `.crd-col-side` dropped from the rule.

### Notes

- The progress spine (the alternate panel for that slot, per Config → Progress view) moved with the heartbeat:
  they are one slot, and leaving the spine in the band would have re-opened the same row when a user picks it.
- Screenshots: `reports/session-view-shots/detail-light.png`, `detail-dark.png` (1280×713 viewport) and
  `detail-900.png` (900px, one column) — worktree server on 8833, base 39cd621 server on 8834 for the before-measure.

## Follow-up 1: review reconciliation

Source: `reports/session-view-2-review.md` (branch `session-view-2`, head 14fa6e0, base 39cd621). All six findings
were judged confirmed by the orchestrator and applied as written, none widened.

- **M1** — confirmed, accepted — fixing commit `7273d72`.
- **m1** — confirmed, accepted — fixing commit `7273d72`.
- **m2** — confirmed, accepted — fixing commit `7273d72`.
- **m3** — confirmed, accepted — fixing commit `7273d72`.
- **m4** — confirmed, accepted — fixing commit `7273d72`.
- **m5** — confirmed, accepted — fixing commit `7273d72`.

Red-proofs (each by a scoped Edit, then restored): M1's `@container`/`container-type` removed → `test_page_css`
red; M1's `title` line removed → `test_cr_heartbeat_ui` red; m1's side-column rule removed → `test_page_css` red;
m2's spine moved back into the band → `test_render_smoke` red (`bandHasSpine`); m3's heartbeat moved before
`.crd-col-side` → `test_cr_detail_latest_and_now` red; m4's `help_content.py` and `ext_cr_dialogs.js` reverted to
39cd621 → `test_help_content` and `test_cr_board_gateway` red; m5's `gap: 12px` → `test_page_css` red.

M1 checked live at 1100px and 1280px with the session rail expanded (300px): the cache/span pieces are
`display:none`, the visible "out · in · calls · incl. N agents" fits (scrollWidth ≤ clientWidth) at both widths,
and `.crd-panel-count.title` equals the full summary text.

## Follow-up 2 — overview inline on the session-name row

Contract, verbatim (2026-12-26):

> "I hope you are keeping the overview inline with the session name itself and lifting it upwards, such that conversation/narration feed get more of the space"

### Discharge ledger

| # | Clause | Verdict |
|---|--------|---------|
| F2.1 | Overview moves OUT of its own band row and INLINE onto the session-name row | **discharged** — `.crd-goalline` is now a child of `.crd-id-row2` (title, then Rename/Pin, then the overview), not a `.crd-band` row; `test_render_smoke.test_p2_layout_places_every_region` (`titleRowHasGoalline` true, `bandHasGoalline` false, `titleRowOrder.goal < overview`) |
| F2.2 | Fills the remaining width of that row, clamped to ONE line with an ellipsis, keeping the existing expand toggle | **discharged** — `flex: 1 1 auto; min-width: 0; -webkit-line-clamp: 1`; the existing `.crd-goal-open` toggle is unchanged and lays out with `flex-basis: 100%`; `test_page_css.test_band_overview_clamp_and_heartbeat_fit_the_half_column` (clamp 1, flex 1 1 auto, row wraps) |
| F2.3 | Expanded, it may wrap under the title row | **discharged** — `.crd-goal-open { flex-basis: 100% }` on the wrapping `.crd-id-row2`; live at 1280 the expanded line spans the header width below the title |
| F2.4 | Rendered as secondary text (the muted token) so the title stays dominant; full text on hover (`title`) | **discharged** — `color: var(--text-muted)`; `paintGoalLine` sets `goalEl.title` to the full `goalText` followed by the click hint; `test_goalline_clamp.test_hover_title_carries_the_full_text` |
| F2.5 | The chip row then follows directly under the title row, and the two columns start right after the chips; the now-empty overview row and its gap are gone | **discharged** — `.crd-band` now holds only `.crd-bandrow`; the old `.crd-band > .crd-goalline` margin rule is deleted; `test_cr_detail_latest_and_now.test_overview_on_title_row_then_narration_conversation_label_timeline` |
| F2.6 | Narrow (≤1024px): the overview drops onto its own line under the title, clamped to 2 lines; rest of the order unchanged | **discharged** — `@media (max-width:1024px) { .crd-goalline { flex-basis: 100%; -webkit-line-clamp: 2; margin-top: 6px } }`; `test_page_css` (narrow block assertions); live at 900px |
| F2.7 | Every control in the control-inventory test still renders and works | **discharged** — `test_ui_control_classes` and `test_render_smoke.test_every_detail_control_still_renders` green on both fixtures |
| F2.8 | Conversation label y-position at 1280×800 moves up | **discharged** — measured with headless Chrome (CDP, 1280×800, same session): conversation label top **619px → 571px** (48px higher); the band shrank 71px → 26px (the overview row left it) while the header grew 141px → 170px (the overview moved into it) |
| F2.9 | Help, README and comments describe the new placement | **discharged** — `help_content.py` `view:detail` body ("inline on the title row"), README session-detail paragraph (inline, one line wide / two narrow), and the CSS/JS placement comments; `test_help_content.test_session_detail_help_tracks_the_left_column_placement` now asserts the help text |

### Red-proof log (each proved red by a scoped revert, then restored)

- `test_render_smoke.test_p2_layout_places_every_region` — RED with the overview moved back into the band
  (`overview not in the header`).
- `test_cr_detail_latest_and_now.test_overview_on_title_row_then_narration_conversation_label_timeline` — RED
  with the overview moved back into the band (`the overview must sit on the title row, before the band`).
- `test_page_css.test_band_overview_clamp_and_heartbeat_fit_the_half_column` — RED with the clamp back at 2 lines,
  and RED again with the ≤1024px rule removed (`the narrow block must restyle the overview`).
- `test_help_content.test_session_detail_help_tracks_the_left_column_placement` — RED with the help body reverted
  to "below the chip band".

### Notes

- Before-measure ran from a `git archive HEAD` snapshot on a second worktree-less server (8842); after on the
  worktree server (8841). Both hit the same session and the same 1280×800 CDP viewport.
- Screenshots re-captured at 1280×800 (light, dark) and 900px (one column): `reports/session-view-shots/`.

## Follow-up 3 — the right column fills its width, and the split adapts

Contract, verbatim (2026-12-26):

> "theres some more space left just right after the narration, can you widen up the narration and conversation such that it covers that space, and utilise it, make it auto-compactible which adjusts to different screens and different views"

### Discharge ledger

| # | Clause | Verdict |
|---|--------|---------|
| F3.1 | The TIMELINE card, the Now card and the CONVERSATION label row all fill the right column edge to edge | **discharged** — the `max-width: 80ch` on `.crd-col-convo .crd-timeline-panel` is deleted and the Now card's `margin: 16px 24px 0` became `16px 0 0`; measured at 1850×990 (rail closed) the label's right edge and the timeline panel's right edge are both **1826px** and the Now card's too (gap **0px**; was **57.8px** for the panel and **24px** for the Now card) |
| F3.2 | The narration text itself uses the width (no leftover strip right of the prose) | **discharged** — the `max-width: 88ch` on `.crd-narration-text` is deleted; prose now flows to the card width and still wraps at word boundaries (`overflow-wrap: anywhere` keeps a long path/URL inside the card) |
| F3.3 | The split favours the conversation and adapts | **discharged** — `.crd-columns { grid-template-columns: minmax(320px, 2fr) minmax(0, 3fr) }` (18px gutter unchanged): about 40/60, and both columns shrink together (the ratio is a constant 0.40 at 1100 / 1200 / 1280 / 1850 rail-closed). The 320px floor is only a guard and never takes effect: two columns exist only while the container is over 1024px, where the narrowest side column is ~384px. Measured at 1850 rail-closed the split is 691 / 1037px (was 864 / 864) |
| F3.4 | Auto-compact via CONTAINER queries, not just viewport media queries | **discharged** — `.cr .crd` is `container-type: inline-size; container-name: crd`, and the old `@media (max-width: 1024px)` block is now `@container crd (max-width: 1024px)`. It therefore reacts to the session rail (300px) opening/closing and to any Config view that changes the page's width. Measured: at 1280 viewport the detail has 1224px with the rail closed (two columns) and 980px with it open (one column) — same window, different layout |
| F3.5 | Too narrow → the existing single-column order (band, conversation, heartbeat, State, Evidence) | **discharged** — the same block's `grid-template-columns: 1fr`, `grid-auto-rows: max-content`, `order: 1/2` rules move verbatim into the container query; measured at 1024×800 and 900×800 the conversation is full width (666 / 842px) with `.crd-col-side` stacked below it |
| F3.6 | Text flows to the card width; inline code and long lines never overflow | **discharged** — no width cap left inside the timeline; `overflow-wrap: anywhere` and the existing `min-width: 0` on flex children keep long tokens inside the card (the 1850 shot shows long `/private/tmp/...` paths wrapping inside the TIMELINE panel) |
| F3.7 | Every control in the control-inventory test still renders and works | **discharged** — `test_ui_control_classes` + `test_render_smoke.test_every_detail_control_still_renders` green on both fixtures |
| F3.8 | Tests assert: no fixed max-width / ch cap on the right column's cards, the new grid template, the container-query fallback | **discharged** — `test_page_css.test_p2_columns_place_side_and_convo` (grid template + `container-type`/`container-name` on `.crd` + the `@container` fallback) and the new `test_page_css.test_right_column_cards_fill_the_column_and_compact_by_container` (no `max-width` on the timeline panel, none on `.crd-narration-text`, no Now-card inset, container query present, the 1024 media rule gone); `test_cr_detail_latest_and_now` pins the Now card's flush margin |
| F3.9 | Help, README and comments describe the new split | **discharged** — `help_content.py` `view:detail` ("the conversation taking the larger share … compact to one when the detail has too little width"), the README session-detail paragraph, and the CSS/JS placement comments |

### Red-proof log (each proved red by a scoped Edit, then restored)

- `test_p2_columns_place_side_and_convo` — RED with the grid back at `minmax(0,1fr) minmax(0,1fr)`.
- `test_right_column_cards_fill_the_column_and_compact_by_container` — RED with the `80ch` cap restored on
  `.crd-col-convo .crd-timeline-panel`, and RED again with `@container crd (max-width: 1024px)` reverted to
  `@media (max-width: 1024px)`.
- `test_cr_detail_latest_and_now.test_crd_now_css_rule_exists_with_expected_chrome` — RED with the Now card's
  `margin: 16px 0 0` reverted to `16px 24px 0`.

### Measurements (headless Chrome, CDP; worktree server 8900 vs base dc1e914 server 8901, same session aio-4881)

| viewport / rail | right column width before → after | label–panel right gap before → after |
|---|---|---|
| 1850×990 closed | 864 → **1037** | 57.8 → **0** |
| 1440×900 open | 537 → **644** | 0 → 0 |
| 1280×800 open | 452 (2 cols) → **922 (1 col)** | 0 → 0 |
| 1280×800 closed | 579 → **695** | 0 → 0 |
| 1024×800 | 666 (1 col both) | 0 → 0 |

### Notes

- At 1280 the rail open leaves the detail 980px, which is under the 1024px container threshold, so that window now
  stacks to one column where it used to show two ~452px halves — the "responds to the space it actually has"
  behaviour the ask named. Closing the rail restores two columns (1224px of detail).
- Tiers (m2): the detail's column collapse is its own `@container crd (max-width: 1024px)` width query, so its
  effective boundary is about a **1080px viewport with the rail as orbs** and about **1324px with the full rail
  open** — deliberately different from the board/rail's viewport `max-width: 1023px` overlay tier (see the
  `ext_cr_board.css` comment). The full rail at 1280x800 now stacks the header too.
- Accepted trade-off (m3): with no `ch` cap, the widest prose block runs about **174 characters per line** at
  2560px with the rail closed (base was ~102 characters; ~114 at 1850). The user asked for that width, so this is
  recorded, not fixed. If it is ever revisited, cap the GRID (for example a `140ch` second track), never the cards.
- Touched modules run one per process, all green (`test_page_css`, `test_render_smoke`, `test_cr_heartbeat_ui`,
  `test_cr_detail_latest_and_now`, `test_goalline_clamp`, `test_ui_control_classes`, `test_help_content`,
  `test_help_state`, `test_help_screen_exec`, `test_help_blocks_exec`, `test_models_ui`); no full-suite run per
  the gate cadence.
- Screenshots: `reports/session-view-shots/detail-1850-dark.png` (1850×990, dark), `detail-light.png`
  (1440×900, light), `detail-900.png` (900 wide, one column).

### Follow-up 3: review reconciliation

- **M1** — confirmed and accepted: `test_right_column_cards_fill_the_column_and_compact_by_container` now scans every rule whose selector reaches `crd-timeline-panel` / `crd-now` / `crd-narration-text` / `crd-col-convo` for a `ch` max-width (phone blocks excluded), and both Now-card margin checks are anchored. All three of the review's scratch mutations (`.crd-now` margin `16px 0 0 24px`, `.cr .crd-timeline-panel { max-width: 80ch }`, `.cr .crd-entry .crd-narration-text { max-width: 88ch }`) were applied in turn and each turned a test red; then reverted. No production CSS changed. — `58fdc86`
- **m1** — confirmed: docs only. `help_content.py` `view:detail`, the `.crd-columns` comment and ledger F3.3 now say the columns split about 40/60 and shrink together, the 320px floor never takes effect, and the layout drops to one column below the container threshold; a `test_help_content` assertion pins it (red on the old wording). No CSS change. — `58fdc86`
- **m2** — confirmed: the 1024px container threshold is unchanged; the `ext_cr_board.css` tier comment (and the `.crd-col-convo` note in `ext_cr_detail.css`) now describe the container-based switch, with the effective boundaries (~1080px viewport with the orb rail, ~1324px with the full rail) recorded in the ledger Notes. — `58fdc86`
- **m3** — accepted as documentation only: the ~174-characters-per-line result at 2560px is recorded as an accepted trade-off in the CSS comment and the ledger Notes. No code change. — `58fdc86`
- **m4** — confirmed and accepted: `README.md:258` says the detail is narrow (a small window, or the rail open); the two heartbeat comments say the side column (about 40%); the ledger's 1850 row and F3.1 are relabelled rail closed. — `58fdc86`
