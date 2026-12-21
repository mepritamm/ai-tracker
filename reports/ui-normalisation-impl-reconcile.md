# UI normalisation — review reconcile (2026-12-21)

Sources: `ui-normalisation-impl-review-shared.md`, `-cr.md`, `-classic.md` (fable, one round, split by area).
Rule for the fix legs: each accepted finding is first proven with a test that is RED on the current worktree; if it cannot be made red, the finding is a false alarm — report it back, do not fix.

| # | Finding (source) | Verdict | Fix (scoped to the defect) |
|---|---|---|---|
| 1 | Classic palette never contrast-checked; `--line-focus` 1.45/1.81, `--state-idle` 2.91 (light), `--text-link` 4.34 (light) (Shared F1) | **Confirmed** | Add `classic` to `PALETTES` in test_ui_modules; adjust only those classic tokens to the minimum value that clears its floor (focus 3:1, text 4.5:1, state 3:1). Other classic values unchanged. |
| 2 | One Escape closes two layers: `app.js:2076` global handler still calls `closeDiff();closeMsg()` beside the UI.modals router (Shared F2) | **Confirmed** | Remove those two calls from the legacy handler (router owns them). Keep closeBgDrawer if it isn't a UI.modals layer. |
| 3 | Legacy overlay Escape listeners `ext_launch.js:184-188`, `ext_vt.js:2312-2316` ignore the modal stack (Classic F1) | **Confirmed (latent)** — same defect class as #2 | Skip those listeners when `UI.modals` is present and the overlay is adopted. One two-layer test in test_cr_modal_stack covers #2 and #3. |
| 4 | `ui.js:538` `"Esc"+"ape"` evades the Escape-site ratchet (Shared F3) | **Confirmed, minor** | Use the literal; set the ratchet to the measured count. |
| 5 | Exported shared `modelChip` unused (Shared F4) | **Confirmed** | Delete it (deletion over addition). |
| 6 | Unreachable `.image-lightbox` fallback in shared.js; `--z-toast:200` below `--z-modal:900` (Shared F5) | **Confirmed** | Delete the fallback. Put `--z-toast` above `--z-modal` so a toast is never hidden by a dialog. |
| 7 | Light `#msgmodal` bridge `ext_cr_boot.css:174-235` re-points the shared dialog to different tokens in CR vs classic; evades `test_no_view_scoped_colour` (CR M1) | **Confirmed** — the classic parity probe didn't open the message dialog, which is why it reported MATCH | Delete the bridge. Widen `test_no_view_scoped_colour` to catch `#nextRoot`/view-gated colour selectors, red before the delete. |
| 8 | Session detail (G2) only partly on primitives: ~40 `crd-btn/-iconbtn/-seg/-note-chip/-pill-state/-statchip` sites, dark `.crd-btn-solid` inversion differs from the board (CR M2) | **Confirmed** — G2's report overstated | Build them with UI.button / UI.seg / UI.chip as the board does; keep a `crd-*` class only where a test pins it; drop the dark solid-button inversion so detail matches the board. |
| 9 | UI.toast lost `role=status` + `aria-live` and pause-on-hover (CR m1) | **Confirmed** | Restore both on the shared toast host; accessibility basic, not optional. |
| 10 | `.ui-toasts` CSS dead because toasts reuse classic `#toasts` (CR m2) | **Confirmed** | Give the one host (`#toasts`) the `ui-toasts` class so one geometry applies; delete any now-duplicate classic toast geometry. |
| 11 | Lineage connectors all `--flow-2` though the design says one hue per lane (CR m3) | **Confirmed, minor** | Pick `--flow-N` by lane index (wrap at the token count). |
| 12 | Recreate confirms use native `window.confirm` (Classic F2) | **No change** — observation; it's why #3 is latent. |
| 13 | Favicon `data:` SVG holds classic hexes URL-encoded (Classic F3) | **No change, documented** — a data-URI favicon can't read CSS variables; re-tokenising needs a JS-drawn favicon, wider than the defect. Note it in the PR body. |

Not examined by any reviewer: the bundled single-file build (`make bundle`) rendering — the gate's bundle parity test covers assembly only.

## Fix legs
- **Fix A** (sonnet): #8 — owns `ext_cr_detail.js`, `ext_cr_detail.css`, CR detail tests.
- **Fix B** (sonnet): #1–7, #9–11 — owns tokens.css, ui.js, ui.css, shared.js, shared.css, app.js, ext_launch.js, ext_vt.js, ext_cr_boot.css, ext_z_lineage.css, ext_insights.js (lineage), index.html (toast host class), and tests test_ui_modules, test_ui_theme, test_cr_modal_stack, test_ui_primitives, test_ui_widgets.
- Gate: fix legs run only their own modules; the full gate runs once in /tracker-push.
