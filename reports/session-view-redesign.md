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
