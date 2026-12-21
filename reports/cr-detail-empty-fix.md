# Control Room detail renders empty — root cause + fix

Worktree: `.claude/worktrees/fix-cr-detail-empty` (branch `fix-cr-detail-empty`, base `personal/main` dc0ac09).
Evidence: headless-Chromium CDP probe against a test server from the worktree; console shows
`[CR] detail.update threw TypeError: Cannot set properties of null (setting 'innerHTML')` at
`renderHeader` (assembled page line 21946 → `ext_cr_detail.js:2795`).

## Plan (written before editing)

### (a) How the detail chain worked before the normalisation (4578988)
`renderUpdate` (`ext_cr_detail.js:2498`) is one straight-line pass:
`renderBackline → renderHeader → renderStatChips → renderPhone* → renderForkBanner →
renderImageGallery → renderLiveEntry → applyProgressView → renderSpine → renderDecisions →
renderPRs → renderLinks → renderSummary → renderPlan → renderFiles → renderCommands →
renderAgentsPanel → renderRunPanel → renderTerminalPanel → renderTimeline → renderHeartbeat`.

The header's Search / Flag / Rename controls were literal `<button>` strings that already
contained `<span class="crd-ico"></span>` (4578988 `ext_cr_detail.js:1403`), so
`renderHeader` could fill `.crd-rename .crd-ico`, `.crd-job-gateway`, the state pill, etc.
`applyProgressView` then set `hidden` on the two progress sections (heartbeat vs spine), the
chosen progress renderer filled its panel, and every later panel renderer filled its body.
Only a mid-pass throw could leave the tail empty.

### (b) Where the chain breaks now (dc0ac09)
`uiButtonHtml(label, opts, attrs)` (`ext_cr_detail.js:172`) supports two call conventions:
`html: true` means “`label` is HTML”, while three header call sites pass
`html: '<span class="crd-ico"></span>…'` with an empty label. The implementation only honoured
the first convention (`if (opts.html) el.innerHTML = label`), so the Search/Flag/Rename buttons
were emitted **empty**. `.crd-rename .crd-ico` therefore does not exist and `renderHeader`
throws at `ext_cr_detail.js:2795`. Everything after it in the pass is skipped:
stat chips, `applyProgressView`, spine, decisions/PRs/links/summary/plan/files/commands/agents/
run/terminal/timeline/heartbeat. That is why every panel is empty, why **both** Heartbeat and
Progress spine are visible (neither `hidden` was ever set), and why the header still shows the
raw `Context history data` toggle (the shared `contextSeriesHtml` now renders it with the
normalised `.ui-btn` ghost-button chrome, so it reads as a stray label).

### (c) Minimal fix at the shared seam + how every link is re-verified
1. `ext_cr_detail.js` `uiButtonHtml`: resolve one `html` value for both conventions
   (`typeof opts.html === "string" ? opts.html : opts.html ? label : null`) and use it in the
   primitive and fallback paths. Same for the local `buttonHtml` fallback adapter in
   `renderPlan`, so the harness-sliced copy cannot drift.
2. `ext_cr_detail.js` `renderUpdate`: isolate every renderer with a `safe(name, fn, wrap)`
   wrapper (the `renderHeartbeat` try/catch precedent, applied per panel): on a throw it logs,
   paints an inline `errorHtml` notice into that panel, continues the pass, and at the end calls
   the existing `CR.detail.stale(sid, …)` keep-last-good path instead of leaving a half-rendered
   view. This is the F1/F2 earlier-fix pattern.
3. Progress visibility: `applyProgressView` stays the single owner of both panels' `hidden`
   state, at its one call site in `renderUpdate`, now guarded like every other step so a throw
   above it can no longer skip it (F3 / commit 89c2267's “one renderer, one call site”
   direction). Belt and braces at the shared seam: `ui.css` gets
   `:is([class^="ui-"],[class*=" ui-"])[hidden]{display:none!important}`, so `hidden` beats every
   ui-* primitive's own `display` (decoratePanel made both progress panels `.ui-card`, display:flex)
   without depending on the `.tracker-next` ancestor. Scoped to ui-* elements so classic's
   non-primitive markup is untouched.
4. `shared.js` `contextSeriesHtml`: make the toggle an icon button — the words move to
   `aria-label`/`title`, the visible content is an `aria-hidden` glyph (F4: text → attribute,
   never markup-stripped). Applies to classic and Control Room because they share this builder.
5. Icons (E): no separate defect — `ico()`/`UI.icon.html` render every style correctly; the
   empty round buttons/pills were the header slots `renderHeader` never reached (cause A). The
   context toggle's glyph comes from `ico("diagram")` so it follows the icon style too.
6. Health banner (F): not a regression — `/api/health` is fetched at start and every 60 s, its
   rows reach the banner, and Fix routes through `UI.nav.open('config')` to Config in both views.
   "Not checked yet" is `health.py`'s own text (unchanged in the range) until Config's probes run.
7. Overflow (G): not reproduced in headless Chromium at 1100–1840 px on either the broken or the
   fixed tree (also with classic 15 px scrollbars forced); no fix shipped.
8. index.html head (H): drop the two dead `localStorage['tracker.palette'|'tracker.ui']` bracket
   fallbacks that re-read the same key as `getItem`; keep the real `localStorage.theme` fallback.
9. Verification: re-run the same CDP probe and assert no `[CR] detail.update threw`, every panel
   body is non-empty, `heartbeat.hidden !== spine.hidden`, the context toggle has an accessible
   name and no visible "Context history data" text, in both views and both themes. Add focused
   tests (red before the fix, green after) for the button html conventions, the progress-panel
   invariant, the context-toggle accessible name, and the per-panel isolation.

## Fix applied

| Cause | Verdict | Where |
|---|---|---|
| A header throw | fixed | `ext_cr_detail.js` `uiButtonHtml` resolves `opts.html` string *and* `html:true` (and the `renderPlan` fallback adapter) |
| B no per-panel guard | fixed | `ext_cr_detail.js` `safeRender` + `run(...)` around every step of `renderUpdate`; on a throw: inline `errorHtml` in that panel, continue, then `CR.detail.stale(sid,"render error")` |
| C both progress panels | fixed (consequence of A) + base rule | single `applyProgressView` call (guarded); `ui.css` ui-* `[hidden]` rule |
| D raw "Context history data" | fixed | `shared.js` `contextSeriesHtml`: icon-only `.ctx-toggle`, words in `aria-label` only (title dropped: title-attr ratchet), glyph via `ico("diagram")` |
| E icons/pills empty | fixed by A | header `.crd-ico` slots, state pill, pin, agent-map icon all fill in icons/emoji/text |
| F banner | not a bug | fetch + poll + Fix routing verified live |
| G overflow | not reproduced | — |
| H dead fallbacks | fixed | `index.html` head script |

Found, not fixed (cosmetic, pre-existing clip): `.crd-images` (now `.ui-card`, display:flex) stretches its
"Images (N)" toggle full width, so the label sits centred instead of left; the label's vertical clip is
the same at 4578988. Direction if wanted: `.cr .crd-images.ui-card{display:block}` in ext_cr_detail.css.

## Tests / red proof

New `tests/test_cr_detail_regression.py` (6 tests, real assembled page through the render-smoke node
harness). Red proof = copy of the fixed web tree with exactly one fix reverted
(`AITRACKER_RENDER_SMOKE_WEB_DIR`):

| Reverted | Test that goes red |
|---|---|
| A (`var html = opts.html ? label : null`) | `test_header_icons_render_in_every_icon_style` |
| B (`safeRender` → `fn(); return true;`) | `test_header_throw_leaves_later_panels_and_one_progress_panel` |
| C (pristine ui.css) | `test_ui_css_hidden_rule_covers_primitives` |
| D (pristine shared.js) | `test_context_toggle_is_icon_only` |
| H (pristine index.html) | `test_no_bracket_reads_of_palette_or_ui` |
| pristine dc0ac09 web | 4 fail + 2 error |

`test_health_banner_shows_server_rows` is a guard (F is not broken). `tests.test_render_smoke`: OK (9).
Affected modules (37, one process each, incl. test_ui_modules/primitives/widgets/theme,
test_cr_detail_primitives, test_context_series, test_page_css): all OK.

## Repro after fix

Headless Chromium against a server from the worktree (port 8655), session 19cedf14, screenshots in
`reports/cr-detail-empty-shots/` (`after-*` fixed, `base-*` = dc0ac09):
CR + classic × light + dark × 1280/1440/1840 — 0 console errors, 0 empty panels, exactly one progress
panel (heartbeat; spine when set), 0 empty icon slots/buttons/pills, no missing sprite refs, no raw
context label, banner rendered within the viewport, no horizontal overflow; emoji and text icon
styles also clean. dc0ac09 under the same probe: `[CR] detail.update threw … renderHeader`, 11 empty
panels, both progress panels shown, visible "Context history data".
