# Adversarial review — UI normalisation design (rev 4) + implementation plan, as landed

Reviewer: opus, read-only. Base read: worktree `.claude/worktrees/fix-cr-detail-empty` at `f21c895` (personal/main
`dc0ac09` + the CR-detail fix `ea8a228`). Line numbers are from that tree. Method: report headings + targeted
ranges, grep/sed on `aitracker/web/` and `tests/`. No broad diff, no whole-file reads.

## Verdict

The **shape** is mostly right for a zero-dependency, no-build vanilla app: three modules as a manifest + prefix
(not folders), one token file with mode and palette as two switches, a `UI` namespace, a `UI.nav` event seam that
really did remove every classic → `CR.*` call (`ext_cr_boot.js:1197-1216`, `ext_vt.js:4306`; `CR_CALL_BASELINE`
all zero, `tests/test_ui_modules.py:155`). Hex literals are confined to `tokens.css` (every other CSS file: 0).

What is wrong is **where the plan put its guarantees**. Almost every guard is a source-text regex or a ratchet
on names; the one behavioural guard (`test_bundle_executes`) only executes top-level code; the visual probe
measured colours of fixed selectors, which an empty panel passes. The design also never reconciled its
**rendering model**: `ui.js` primitives return DOM nodes (`ui.js:404-418`), while every view renders HTML strings,
so each view grew its own serializer + fallback adapter (`ext_cr_detail.js:103-207`). The shipped regression lives
exactly in that adapter, and the gate could not see it. Migration is also far less complete than the reports say:
`ext_cr_detail.js` still has 286 `class="crd-…"` templates against 25 primitive calls.

## How the empty-detail regression got through (process)

1. **Wrong seam, unowned:** primitives are DOM-only; `UI.button` has no `html` option at all (`ui.js:404-418`).
   The CR detail invented one in a local adapter, with two conventions (`html: true` vs `html: "<span…>"`,
   `ext_cr_detail.js:172-195`). Nothing in the plan's §2.5 `UI` signatures covers string rendering, so no test
   owned it.
2. **Fill-by-query render pass:** the header is a string skeleton later filled with `querySelector(...)​.innerHTML =`
   (`renderHeader`, `ext_cr_detail.js:~2795` per `cr-detail-empty-fix.md`). One missing slot threw and aborted
   every later panel — and the throw was swallowed into `console.error` (`ext_cr_boot.js:1031`).
3. **No behavioural render in any gate.** Barrier set (plan §1.3) = `test_ui_modules` (26 tests, 25 regex),
   `test_page_bundle` (executes load only), `test_ui_theme` (structure + resolved colours), `test_ui_primitives`
   (ui.js in isolation, not its consumers), `test_ui_nav`, `test_ui_widgets`. `tests/test_render_smoke.py` and
   `tests/test_cr_detail_regression.py` were **added by the fix** (`ea8a228`), not by the plan.
4. **The probe measured style, not content** (plan §1.4 selector list includes `.crd-panel`; its computed colour is
   correct whether the panel is empty or not). And the probe artefacts (`reports/ui-normalisation-probe/w*.json`)
   and wave rollback patches (`ui-normalisation-wave-<n>.patch`) exist nowhere on disk (primary `reports/`, the
   `ui-normalise` worktree, or this one) — the barrier evidence the plan relied on is unverifiable.
5. **Post-review fix legs were unreviewed and narrowly tested.** Reconcile #8 (CR detail onto primitives, ~40
   sites) was the largest code change after the review; per the reconcile it ran "only its own modules" and the
   rules forbid a second review. `uiButtonHtml` does not appear in any of the three review reports, consistent with
   it arriving in that leg (likely, not proven from history).
6. **"Gate runs once" (P1)** concentrated all detection into one `make check` that had no render test in it, so
   "once" equalled "never" for this class of bug.

## Findings

| # | Claim challenged | Evidence | Fix direction (what changes / what must not) | Test that proves it |
|---|---|---|---|---|
| F1 | "Primitives are the one implementation" | `ui.js:404-418` returns DOM; `ext_cr_detail.js:103-207` has its own `serialize()`, `uiPrimitiveReady`, `uiButtonHtml`, `uiChipHtml` | Add a string form to the primitive layer in `ui.js` (e.g. `UI.button.html(label, opts)` / `UI.chip.html`) built from the same `variants()` map, with `icon` and an explicit `contentHtml` option; delete the CR detail serializer + adapters. Do not change primitive markup/classes. | node test in `test_ui_primitives`: `UI.button.html(...)` and `UI.button(...).outerHTML` are equal for every variant; red if they diverge |
| F2 | Fallback paths are harmless | Fallback at `ext_cr_detail.js:189-194` emits `esc(label)` with no `.ui-btn__label` span, while `ui.js:415` wraps it — the two paths have already drifted. `window.UI &&`/`uiPrimitiveReady` guards: app.js 15, ext_cr_board 9, shared 8, dialogs 7, boot 7, detail 6, vt 4, health 3, models 2, launch 2 | Both assembly paths put `ui.js` first and a test pins it (`test_ui_theme.py:119`, `:123`). Delete the fallback branches; replace with one load-order assertion. `ext_cr_boot.js:1197` silently `return`s if `UI.nav` is missing — that should throw. | existing `test_page_js_starts_with_ui`; add a ratchet `uiPrimitiveReady|window\.UI\s*&&` count → 0 |
| F3 | G2 "detail on primitives" (reconcile #8 confirmed + fixed) | `grep -c 'class="crd-' ext_cr_detail.js` = 286; primitive uses = 25 | Report the real state; add `crd-`/`cr-` template counts per file to `test_ui_modules.BASELINE` so the migration ratchets instead of being claimed | ratchet fails if the count rises |
| F4 | Retrofitting `ui-card` is safe | `decoratePanel` (`ext_cr_detail.js:1448`, applied `:1769` to every `.crd-panel`) adds `.ui-card` (display:flex) post hoc; it beat `[hidden]` and showed both progress panels. Fix added a global `ui-*[hidden]` override in `ui.css` | Emit `ui-card` in the template instead of decorating after render; keep the `[hidden]` rule. Must not drop the `crd-panel` class tests pin. | `test_progress_view_shows_exactly_one_panel` (exists) |
| F5 | Render errors are visible | `ext_cr_boot.js:1031` catches `detail.update` and only `console.error`s | Keep the per-panel `safeRender` (now in), but route the outer catch through it too, so a throw is an inline notice + stale state, not a silent blank | render smoke already fails on captured errors per phase (`test_render_smoke.py:389-393`) |
| F6 | Gate protects render | `test_render_smoke.py:376,494`, `test_page_bundle.py:205,373`, `test_cr_detail_regression.py:175…271` all `skipUnless(node)` | On a machine without node the gate is green with zero render coverage. Make `make check` fail (or print a red line) when node is missing; at minimum count skips in the "selfcheck ok" line | run `make check` with `PATH` lacking node → must not print a clean ok |
| F7 | `UI.nav` is an event seam (Q5/P3) | P3 makes `open()` return a handler value; `model-update-notice` is a builder fetched through nav (`ext_cr_boot.js:1216`); `app.js:1726` branches on `=== undefined` | Navigation stays fire-and-forget; move the model-update-notice builder into `shared.js` (it is a shared widget by rule 2.2-2) and make `open()` return a boolean "handled". | `test_ui_nav`: `open()` returns only `true/false` |
| F8 | Assembly cannot drift (Q13 a) | `scripts/bundle.py:21-22` hand-copies `SHARED_CSS`/`SHARED_JS` | Q13 (b) now: `bundle.py` imports the tuples from `page.py`; delete the parity test's reason to exist (keep it as a 1-line check) | existing bundle parity test |
| F9 | Primitive set is needed | Exports used 0× outside `ui.js`: `card`, `loader`, `copy`, `variants`; `meter` 1, `cx` 1, `input` 2, `popover` 2, `toggle` 2 | Delete zero-consumer exports (or keep `card` only if F4 starts calling it); add a test "every `UI.*` export has ≥1 consumer outside ui.js" | new test, red today |
| F10 | Q2-tints (a): tints derived from state colours at S7 | `color-mix` appears 8× total (`tokens.css:386,417,565,594,819-821`, `ui.css:545`); state surface tints are still hand-kept | Decide (c) explicitly: explicit tint tokens, which the static contrast test can read. Delete the "derived from day one" claim from the design. Flat `--surface-page` + `-tex` split did land (`tokens.css:118-119,444-445`) — keep it. | contrast test already reads literal tokens |
| F11 | Palettes are complete | Light semantic block defines 188 custom properties (`tokens.css:98-436`); classic light block defines 93 (`:620-714`); the other 95 inherit CR values | A palette mixing its own ink with inherited CR surfaces is the parity bug class the amendment was about. Either require palettes to override a declared family list (surface/ink/line/accent/state) or assert the inherited remainder is palette-neutral; contrast must run on the *resolved* classic set (reconcile #1 added `classic` to `PALETTES`, `test_ui_modules.py:192` — confirm it resolves inheritance, not just the block) | test: resolved token map for `classic` contains every name in the family list from its own block |
| F12 | Fallback deletion ("287 fallbacks deleted") | 229 `var(--x, fallback)` remain; 93 in `ext_cr_dialogs.css` | `test_no_undefined_colour_fallback` covers colour only; extend the ratchet to all `var(--…,` with a falling baseline, or say the plan stopped at colour | ratchet |
| F13 | Barrier evidence | no probe JSON, no wave patch on disk | Keep barrier artefacts in `reports/` (or drop the claim). Probe must record content invariants (panel non-empty, one progress panel, no visible aria text) — which `test_render_smoke` now does offline | n/a (process) |
| F14 | Design token layer is "semantic" | `tokens.css:1-94` holds per-component type (`--fs-triage-count-*`, `--fs-tile-title-*`) in the semantic `:root` | Move component typography to `ui.css`/view component tokens; semantic file = colour, space, radius, type scale, motion, z | `test_ui_modules` CSS-ownership check |

Confirmed good (no change): hex only in `tokens.css`; `--z-toast` now above `--z-modal` (`tokens.css:62-63`);
classic alias names removed and tested (`test_ui_theme.py:176,326`); `data-view` never selects colour
(`test_no_view_scoped_colour`, `:803`); classic → CR calls are zero.

## Assumed decisions (§8) and open questions (§9) — keep or change

| Id | Verdict | Reason (grounded in landed code) |
|---|---|---|
| Q1 manifest + prefix | **Keep** | Folders would churn ~390 test refs and two assembly paths for no runtime gain; the ratchet works (`test_ui_modules.py:94-169`). |
| Q1-palette CSS blocks | **Keep, tighten** | Right form; but see F11 — define what a palette must override. |
| Q2 one Shared module | **Keep** | Layer B is still smaller than A + B's churn of a 4th module. |
| Q2-tints | **Change → (c)** | The derive step never happened (F10); explicit tints are what the static contrast test can check. Keep the flat/`-tex` split. |
| Q3 ANSI in palette | Keep | Cheap, already resolves vars. |
| Q4 rows per view | Keep | Merge is product work. |
| Q5 `UI.nav` | **Keep the seam, change P3** | Event nav removed every cross call; nav-as-RPC (P3) is the leak (F7). |
| Q6 runtime globals allowlisted | Keep for now; optimal plan lifts them | `app.js` still hosts `cur/EXT/poll`; fine as an allowlist. |
| Q7 order / parallel W4 | Keep | Disjoint files worked. |
| Q8 `ext_vt` one file | Keep | Split is its own change. |
| Q9 `shared.*` | Keep | |
| Q10 auto mode default | Keep | |
| Q11 one note item | Keep | |
| Q12 Config stays CR | Keep | `UI.nav.open('config')` works from classic. |
| Q13 bundle | **Change → (b) now** | Two-line change removes a drift class (F8). |
| Q14 Shared host owns switcher | Keep | |
| Q15 picker in Config | Keep | |
| Q16 density only | Keep | |
| Q17 `data-region` | Keep | Cheap and tested. |
| Q18 (c′) classic adopts CR palette | Keep | User-decided; simplest. |
| PP1–PP4 | Keep | |
| **P1 gate once, no commits** | **Change** | Not "commit per wave" necessarily — but the barrier set must include `test_render_smoke` + `test_cr_detail_regression` (seconds, node), and every reconcile fix leg runs them. A single gate with no render test is what let F1 ship. |
| P2 verbatim lift | Keep | |
| P3 nav returns value | **Change** (F7) | |
| P4 toast wrappers in view steps | Keep | |

## (a) RECOMMENDED — minimal changes now (ordered)

1. **Render smoke in every barrier, fix leg and `make check`; fail loudly without node** (F6, F13). Why: the only
   guard that catches "view renders nothing". Effort S. Risk: low (adds ~seconds; node is already required by
   `test_page_bundle`).
2. **String form of primitives in `ui.js`; delete the CR detail serializer/adapters** (F1). `UI.button.html`,
   `UI.chip.html` from the same variant map; header call sites use `icon:` instead of hand-built `crd-ico` spans.
   Why: removes the seam that broke and the two-convention API. Effort M. Risk: medium — markup must stay
   byte-compatible with what tests pin; render smoke + `test_cr_detail_primitives` cover it.
3. **Delete dead fallbacks and `window.UI &&` guards; let a missing `UI` throw** (F2, F5). Why: they already
   drifted and they turn a load failure into a silent blank. Effort S–M. Risk: low (order is test-pinned in both
   assembly paths).
4. **Emit `ui-card` in templates, stop post-render decoration** (F4). Effort S. Risk: low.
5. **`UI.nav.open` returns a boolean; move the model-update-notice builder to `shared.js`** (F7). Effort S.
   Risk: low.
6. **`bundle.py` imports the tuples from `page.py`** (F8, Q13 b). Effort S. Risk: none.
7. **Ratchets that tell the truth:** per-file `class="crd-|cr-"` template counts, all `var(--…,` fallbacks,
   "every `UI` export has a consumer"; delete the zero-consumer exports (F3, F9, F12). Effort S. Risk: low.
8. **Decide Q2-tints (c) and palette completeness in writing; add the resolved-palette family test** (F10, F11).
   Effort S. Risk: low.
9. **Correct the reports**: reconcile #8 is partial; probe/wave artefacts don't exist. Effort S. Risk: none.

## (b) BEST OPTIMAL — the design if starting from what exists (ordered)

1. **Strings-first primitives.** One implementation per primitive that returns markup (the views' native
   currency); the DOM builders become `template` wrappers over it. Views never touch `document.createElement` for
   a design-system element. Why: the app is string-rendered end to end; DOM-first primitives forced every view to
   re-serialize. Effort M. Risk: medium (touches every primitive; contained by step 2's tests).
2. **Behavioural gate as the primary gate:** render smoke matrix — 2 views × 2 modes × 2 providers × {empty,
   full, mid-turn} session — asserting no captured errors, every panel non-empty or an explicit empty state, one
   progress panel, no visible aria text, every icon slot filled. Grep/ratchet tests stay as secondary.
   Effort M. Risk: low; dom_shim upkeep is the cost.
3. **Finish the migration under a ratchet:** CR detail, board and dialogs build every button/chip/card/seg/
   toggle through primitives; view CSS holds layout only — enforce "no colour/border/background declarations in
   view CSS except on view-layout selectors" with a test, and drive `crd-`/`cr-` visual selectors to zero.
   Effort L. Risk: medium (largest visual surface; probe + render smoke per slice).
4. **Single render pass per panel:** each panel renderer builds its full string and assigns once (no skeleton +
   query-fill), wrapped by the `safeRender` contract; renderers are independent so a throw costs one panel.
   Effort M. Risk: low–medium.
5. **Token set trimmed to families** — colour, space, radius, type scale, motion, z in `tokens.css`; component
   typography in component tokens; a palette defines a required family and nothing else inherits silently;
   explicit tints. Effort M. Risk: low (contrast + parity tests already exist).
6. **One assembly seam** (`page.py` is the source of the file list for both the server and the bundle), and decide
   whether the bundle ships the CR (product call, Q13 c). Effort S–M. Risk: low.
7. **Lift the runtime bridge (Q6 b)** into `shared.js` so the dependency rule is literally true and the CR stops
   reading `app.js` globals. Effort M–L. Risk: medium (≈900 references, per design §Conclusion).
8. **Process:** commit per wave on the feature branch (revertable bisect points instead of patch files nobody
   kept), barrier = render matrix + module tests, reconcile fix legs over a size threshold get the render matrix,
   not a second review. Effort S. Risk: commit hook cost (~3–6 min per wave) — the user's call (P1).

## What remains unfinished or inconsistent after landing

- CR detail mostly legacy (286 `crd-` templates vs 25 primitive uses); 425 `.cr-*` and 286 `.crd-*` selectors vs
  43 `.ui-*` across the CSS.
- Two rendering paths per primitive (DOM in `ui.js`, string fallbacks in views) — already drifted (F2).
- Zero-consumer exports (`card`, `loader`, `copy`, `variants`).
- 229 `var(--x, fallback)` left; derived tints not done; classic palette partial (93/188).
- Bundle tuples hand-copied; bundle is classic-only and its rendering was never examined (reconcile footnote).
- Barrier probe/wave artefacts absent; favicon hexes (documented, accepted).
- Known cosmetic from the fix report: `.crd-images.ui-card` stretches its toggle (direction recorded there).
