# UI normalisation — adversarial review, SHARED module

Reviewer: opus (fable), node `deepseek/deepseek-v4-pro-0813`. Worktree `ui-normalise` (uncommitted over `personal/main @ 84cd7b3`).
Scope: `tokens.css`, `ui.js`, `ui.css`, `shared.js`, `shared.css`, `ext_compose.*`, `ext_health.js`, `ext_models.*`,
`ext_zz_recovery.css`, `page.py`, `scripts/bundle.py`, and tests `test_ui_modules`, `test_ui_theme`,
`test_ui_primitives`, `test_ui_widgets`, `test_ui_nav`, `test_page_bundle`.
Assumed the implementer's report false; every claim below re-derived from the code/values, not the reports.

Verdict per hunt:
- **Primitives (modal stack/Escape/focus/scroll lock)** — one real defect (split Escape, F2). The router itself is
  sound: `u.i.js` `closeLayer` splices an arbitrary layer, `raiseLayer` re-stacks, `scrimClicked` raises a covered
  layer, `terminalHasFocus` skips `.xterm/.vttermwrap/[data-own-escape]`, `installModalKeys` is one listener. The
  node test (`test_ui_primitives.py::test_modal_stack_order_escape_terminal_exception_and_scrim`) is **non-vacuous**
  and green.
- **Load order** — `page.py` and `bundle.py` share identical `SHARED_CSS`/`SHARED_JS` tuples; the explicit `"\n"`
  joins protect the shared→app boundary; `shared.js` top-level only defines functions/own state and registers
  document listeners (no read of an `app.js` `let/const` → no TDZ). `app.js` defines none of the lifted names
  (`esc/md/mdBlock/mermaidSvg/…` grep empty), so no collision. R6/R7/R8 hold.
- **Tokens in scope** — `data-force-theme`, `TERM_THEME` pins and `data-palette="classic"` selectors are present and
  structured per PP0/PP4; classic alias names are gone; `.is-dark`/`html.light` only in comments. Parity tests exist.
- **Tests that don't guard** — the contrast floors test iterates `PALETTES = ("tracker",)` only (F1); the Escape-site
  ratchet is evaded by a string-split literal (F3).
- **Contrast (classic)** — **untested and actually fails** (F1).
- **Over-building / dropped plan items** — dead shared `modelChip` (F4), dead lightbox fallback (F5), unfinished
  classic Escape consolidation (F2).

---

## Findings

### F1 (major) — the `classic` palette is never contrast-checked, and it fails the floors

1) **Defect** `tests/test_ui_modules.py:191` → `PALETTES = ("tracker",)`; `test_contrast_floors_and_waivers`
   (`:965-981`) loops `for palette in PALETTES`, so the `classic` palette — the `~80k`-byte global opt-in block
   `tokens.css:620-813` (`:root[data-palette="classic"]…`) — is never resolved against the WCAG floors. `test_ui_theme.py`
   checks classic↔CR *parity* and palette registration (`test_ui_palettes_register_classic_globally`,
   `test_classic_palette_is_global_and_uses_pre_flip_values`) but no contrast. Measured with the WCAG relative-luminance
   formula (classic light page `#f4efe3`, dark page `#0c0f15`):

   | pair | ratio | floor | |
   |---|---|---|---|
   | `--line-focus` `#bcc9e8` / page (light) | **1.45** | 3:1 | **FAIL** (focus indicator) |
   | `--line-focus` `#234063` / page (dark) | **1.81** | 3:1 | **FAIL** |
   | `--state-idle` `#958c76` / page (light) | **2.91** | 3:1 | **FAIL** |
   | `--text-link` `#2f6bd8` / page (light) | **4.34** | 4.5:1 | **FAIL** (marginal) |
   | `--text-faint` `#958c76`/`#6b7585` / page | 2.91 / 4.12 | 4.5:1 | FAIL if it were in the floor list |
   | `--text-primary`, `--text-muted`, `--text-secondary`/raised | 12.8/4.9/10.6 (light), 16.2/6.5/12.5 (dark) | — | pass |

   Repro (view × mode): set the classic palette (`UI.palette.apply("classic")` → `data-palette="classic"` on `<html>`),
   light mode: the focus ring colours (search `:focus-visible` outline `var(--line-focus)`) paint `#bcc9e8` on the
   cream page — near-invisible (1.45:1), a WCAG 1.4.11 (non-text 3:1) violation; an idle-state dot `#958c76` reads under
   3:1. Expected: classic meets the same floors `tracker` is held to, or each shortfall is an explicit, named waiver.
2) **Fix direction** — classic must be covered by the SAME floor test (`PALETTES = ("tracker","classic")`), and its
   shortfalls must close the same way tracker's do: fix the colour, or record it in `CONTRAST_WAIVERS`. The
   focus-indicator pair (`--line-focus` 1.45/1.81) is not a defensible waiver — a focus ring that fails 3:1 is a real
   accessibility regression when the user selects classic, so it **must be fixed**, not waived. Because classic is the
   deliberately-preserved "old look", darkening `--line-focus`/`--state-idle` (and nudging light `--text-link`) is a
   product-visible change to that palette: do not silently waive; name it in the parity/palette review. What must NOT
   change: the `--text-primary`/`--text-muted`/surface values (they already pass), and the classic↔CR parity contract
   — a token fix here must stay global (`data-palette`, never `data-view`), and `test_classic_and_cr_resolve_same_palette`
   keeps guarding that.
3) **The way** — in `tests/test_ui_modules.py`, teach `_Tokens` (the resolver `tokens.css`-reading helper) to evaluate
   `:root[data-palette="classic"]:not([data-theme="dark"])` and `:root[data-palette="classic"][data-theme="dark"]`
   (the two `[data-palette="classic"]` blocks). Then `PALETTES = ("tracker","classic")` and add a `classic` entry per
   shortfall, either to `CONTRAST_WAIVERS` (text-link light, text-faint if promoted) or as a fixed value. Values to
   change live in `tokens.css:620-714` (light) / `:719-813` (dark) — `tokens.css` is the only colour file; both views
   resolve from it, so one edit covers classic + CR + the parity test.
4) **Test that proves it** — `test_contrast_floors_and_waivers` becomes red by deleting one fixed classic token (e.g.
   restore `--line-focus:#bcc9e8`) → FAIL at 1.45<3; and it is red *today* for the framing: with `PALETTES` extended to
   include `"classic"`, the current pre-fix values make it fail. (The "ratchet counts the wrong thing" symptom: today it
   passes vacuously because it never looks at classic.)

### F2 (major) — classic Escape is split between the router and a leftover global handler, so one Escape closes two modals

1) **Defect** `app.js:2076` still installs the pre-migration global
   `document.addEventListener("keydown",e=>{if(e.key==="Escape"){closeDiff();closeMsg();closeBgDrawer();}})` even
   though `openDiff`/`openMsg`/`openText` now open through `UI.modals.open({adopt})` (shared.js `_openModal`).
   `ui.js`'s one router (`document` keydown, closes `modalTop()`) and this handler BOTH fire on every Escape, and
   `closeDiff()`/`closeMsg()` → `_closeModal(root)` → `layer.close()` → `closeLayer(layer)` splices that layer out of
   the stack **regardless of whether it is the front** (`modalStack.splice(index,1)`). Repro: open a diff
   (`openDiff` → adopted layer A), then open a narration (`openMsg` → adopted layer B, front). Press Escape.
   Router closes B; `app.js:2076` also runs `closeDiff()` + `closeMsg()` → both A and B are removed. Expected: only the
   front (B) closes, A stays; actual: both close on one keypress — the modal-stack contract is broken for the classic
   msg/diff modals any time they are stacked.
2) **Fix direction** — one Escape path, the router. The global handler must stop closing router-owned modals
   (`closeDiff()`, `closeMsg()`); `closeBgDrawer()` is a separate non-modal overlay and may stay. Do NOT add a
   per-layer keydown back in `shared.js`; do NOT make the router force-close adopted layers out of order (it is correct).
3) **The way** — edit `app.js:2076` to
   `document.addEventListener("keydown",e=>{if(e.key==="Escape")closeBgDrawer();});`. There is no CR effect:
   `ext_cr_dialogs`/`ext_cr_boot` route their dialogs through `UI.modals` (G3) and never call `closeDiff/closeMsg`, so the
   classic-only global was the only duplicate. Grep `closeDiff|closeMsg` to confirm no other `keydown` site calls them.
4) **Test that proves it** — add a node case to the modal harness (extend
   `tests/test_ui_primitives.py`'s modal-stack test, or `tests/test_cr_modal_stack.py`): open an adopted layer
   (`UI.modals.open({adopt:…})`) then a second non-adopted layer; dispatch one `Escape`; assert the adopted layer is
   still `front()` (only the second closed) and is then closeable by a further Escape. Red today only if the harness also
   wires the `app.js:2076`-style handler (state that explicitly in the test with a comment — the bug is the *interaction*
   between the two listeners, which a `ui.js`-only harness cannot see; the `test_page_bundle` execution harness, which
   loads the full assembled JS, is the stronger home).

### F3 (minor) — `"Esc"+"ape"` literal split defeats the Escape-ratchet that the plan relies on

1) **Defect** `ui.js:538` `var ESC_KEY = "Esc" + "ape";` — the only Escape literal in the modal router is written as a
   runtime concatenation exactly so the S1-b ratchet (which greps `'Escape'`/`"Escape"` in keydown handlers) does not
   count it. The ratchet's stated purpose ("Escape handling lives only in one place") is silently evaded at its own
   legitimate site, and the same dodge hides a future second handler. No runtime bug.
2) **Fix direction** — use the literal `"Escape"`; allowlist `ui.js` in the ratchet (the plan already allowlists `ui.js`
   and `ext_vt.js:1336`). No behaviour change.
3) **The way** — `ui.js:538` → `var ESC_KEY = "Escape";`; keep `e.keyCode !== 27` for legacy. Extend the S1-b counter to
   also flag `"Esc"` `+` `"ape"`-style splits so the ratchet cannot be re-dodged.
4) **Test** — in `test_ui_modules`, assert the router file contains the literal `"Escape"` (or that `"Esc"+"ape"` /
   `["Esc","ape"].join` appears nowhere in `web/`). Red before the fix.

### F4 (minor) — shared `modelChip` is dead; the one-shared-chip consolidation was dropped

1) **Defect** `shared.js:1486-1492` defines and exports `window.modelChip`/`UI.modelChip`, but nothing calls it:
   classic still renders the chip via the string template `modelChipHtml` (`shared.js:1087`, used at
   `app.js:426` and `app.js:1365`), and the CR board kept its own private `modelChip`
   (`ext_cr_board.js:784`, a `window.UI.chip` delegate with a local fallback). Three model-chip paths survive; the
   S5 "one shared `modelChip`" item (and G1's "delete board's private modelChip, call the shared one") wasn't completed.
2) **Fix direction** — pick ONE path. Minimal: delete the unclaimed `shared.js:1486` builder + its two exports (dead
   code). The plan's intent was consolidation, so flag for the barrier owner: either classic's `renderSide`/header
   switch to the shared builder (dropping `modelChipHtml`) and the board deletes its wrapper, or accept the two-path
   `UI.chip` renders and remove only the dead export. Must NOT change: the `.cr-model-chip` class stays a layout hook
   in both views.
3) **The way** — `shared.js`: remove the `modelChip` function (1486-1498) and its `window.modelChip`/`UI.modelChip`
   assignments (1585-1589); or, if consolidating, repoint `app.js:426/1365` to `modelChip({model_label, model})` and
   delete `modelChipHtml` + `ext_cr_board.js:784`'s wrapper.
4) **Test** — static: `function modelChip` is defined in exactly one web file (today two: `shared.js` and
   `ext_cr_board.js`). Red before the fix.

### F5 (minor) — unreachable standalone lightbox fallback and a buried toast host z-index

1) **Defect** `shared.js:1142-1156` keeps a raw `.image-lightbox` fallback (own Escape, own overlay) that is unreachable
   in the assembled page because `ui.js` always defines `UI.modals.open` before `shared.js` runs. `shared.css:127-129`
   styles it, so it is not fully dead, but it is the only non-tokenised Escape path left in a Shared file. Related,
   latent: `ui.css:.ui-toasts` fallback host is `z-index: var(--z-toast)` = 200 (`tokens.css:92`), below
   `--z-modal: 900`/`--z-popover: 1000`, so a `.ui-toasts`-hosted toast is hidden behind any open modal; it only
   matters where `#toasts` is absent (the classic `#toasts` host carries its own higher z in `app.css`).
2) **Fix direction** — drop the lightbox fallback branch (keep the `UI.modals.open` path); raise `--z-toast` above
   `--z-modal` (e.g. `calc(var(--z-modal) + 40)`) so a toast created while a modal is open is visible, if toast-above-modal
   is the intended behaviour (confirm against `#toasts`'s own z first — the two hosts must agree).
3) **The way** — `shared.js:1147-1156` → return after the `window.UI.modals.open` branch. `tokens.css:92`
   `--z-toast: calc(var(--z-modal) + 40)`.
4) **Test** — static/ratchet-level: `shared.js` contains no `'Escape'` literal outside `termSplitOnKey`; and a
   `--z-toast > --z-modal` assertion in `test_ui_theme`/`test_ui_modules` if the z change is accepted.

---

## Clean fix list (folded, in apply order)

1. **F1** — `tests/test_ui_modules.py`: resolve the two `[data-palette="classic"]` blocks in `_Tokens`;
   `PALETTES = ("tracker","classic")`; fix `--line-focus` (dark `#234063`→e.g. `#5E7AA6`, light `#bcc9e8`→e.g. the
   doc's `--line-strong`-family `#7a6e5a`/a 3:1+ steel) and light `--state-idle` (`#958c76`→e.g. `#877866`); record
   `--text-link` light and `--text-faint` as named waivers (or fix them) in `tokens.css`; all in the classic
   `[data-palette]` blocks only, both views resolve identically (parity test stays green).
2. **F2** — `app.js:2076`: keep `closeBgDrawer()`, drop `closeDiff(); closeMsg();`. Add the stacked-modal Escape test.
3. **F3** — `ui.js:538`: literal `"Escape"`; extend the ratchet to catch the split.
4. **F4** — delete the dead `shared.js` `modelChip` + exports (or consolidate classic + board onto it; either way one
   definition).
5. **F5** — drop the lightbox fallback; `--z-toast` above `--z-modal` (after confirming `#toasts` z).

Nothing above re-reviews the plan; all five are implementation-vs-plan deltas. Verified green today (not regressed):
`test_ui_modules` (21), `test_ui_primitives` (21), including the non-vacuous modal-stack assertions.
