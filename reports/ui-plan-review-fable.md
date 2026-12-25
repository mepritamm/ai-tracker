# UI normalisation — adversarial review (fable)

Reviewed against the landed code in `.claude/worktrees/fix-cr-detail-empty` (HEAD `f21c895`, base `personal/main` `c9b3f0e`). Read-only; the only write is this report. Independent of the opus review.

## Overall verdict

The three-module cut, the mode-vs-palette token layer, and the `UI.view`/`UI.nav` seam are the **right shape** for a zero-dependency, no-build vanilla JS/CSS app — and the landed code proves it: the seam is real, the ratchet/parity/contrast tests are real, and the one regression that shipped (empty CR detail) has a real root cause and a real fix. The design is **not over-built**; if anything it is slightly under-built in one place (the light palette is *derived*, not measured) and slightly over-built in another (the `classic` palette survives as a second full palette to maintain forever). The **process** is where the plan failed: the "gate runs once" policy plus a barrier test set that deliberately excluded `make check` and had no render-time smoke let a render-time throw ship green. That is the single most important finding.

---

## 1. The design — is the shape right?

**Three modules (Shared / Control Room / Classic).** Correct. The design's own §3 challenges are honest and the code confirms them: `app.js` is physically the classic file but hosts ~120 names the CR reads; the classic side calls into CR at 7 sites; the views couple through the DOM (`setUiMode` toggling `.app`/`footer.foot`/`#toasts`). The landed answer — a `UI.view`/`UI.nav` seam in `ui.js` with `data-region`/`data-nav` markers in `index.html` — resolves all three without folders or a build step. `ext_cr_boot.js:1196-1223` registers nav targets; `app.js:626/903/1726` and `ext_vt.js:2711/3484/4306` call `UI.nav.open`; `ext_vt.js:4307` answers `streams:recover` instead of writing `window.CR`. This is the shared-seam discipline the repo's own conventions demand, done once. **Keep.**

**Token layering (mode vs palette, color-mix tints, aliases).** Right. `tokens.css` separates `:root[data-theme]` (mode) from `:root[data-palette]` (palette), `--surface-page-tex` splits colour from texture, state tints use `color-mix(in srgb, …)`, and the `[data-force-theme="dark"]` scope (tokens.css:441) replaces the CR terminal's frozen literal palette (PP3). One genuine weakness, admitted in the file itself: **the light palette is a derivation, not a measurement** (tokens.css:102-116 — "every value in THIS block was derived — not measured — from the dark block's own relationships"). The dark block is verbatim from the prototype export; the light block is reverse-engineered. That is a latent correctness risk the contrast test cannot see (the test only checks *relative* contrast, not that the light values match any design intent). Flag, don't block.

**Primitive set.** Adequate and mostly adopted: `button`, `chip`, `icon`, `tooltip`, `seg`, `input`, `toggle`, `modals`, `popover`, `toast`, `banner`, `card`, `meter`, `spark`, `copy`, `nav`, `view`, `palette`. Adoption is uneven: `button`/`chip`/`seg`/`banner`/`modals`/`tooltip`/`popover`/`toggle`/`spark`/`input` are consumed across views; **`UI.card`, `UI.meter`, `UI.copy` are defined but essentially unused** (`UI.card` is only reached by *adding the class* in `ext_cr_detail.js:1450`, not by calling the builder; `meter`/`copy` have no callers outside `ui.js`). Dead surface in a zero-dependency app is a small but real cost — either adopt or cut.

**The view seam.** `UI.view.set` toggles `data-region` `hidden` and persists `tracker.ui`; `ext_cr_boot.js:148-183` reacts to `ui:view` with a mode guard so the real-browser double-call (event + direct) is idempotent. The `hidden`-vs-`display` trap is handled explicitly (`ext_cr_boot.css:157-161` `!important`, `ui.css:605` `:is([class^="ui-"]…)[hidden]`). This is the kind of detail that would otherwise be the next bug; it's covered.

**Verdict on shape:** right, with two notes — (a) the light palette needs a measured source or an explicit "derived, unverified" flag in the UI, and (b) three primitives are dead weight.

---

## 2. The process — why the empty-detail regression got through

**Root cause of the regression** (from `cr-detail-empty-fix.md` + code): the new `uiButtonHtml` helper in `ext_cr_detail.js:172-194` had two call conventions — `html: true` (label *is* markup) and `html: "<span…>"` (markup in opts, label empty). The first convention resolved `html` to the label string, which is truthy, so `UI.button` was called with `""` and then `el.innerHTML = html` overwrote the icon; the missing `.crd-ico` then threw in `renderHeader`, and because `renderHeader` ran *before* the per-panel `safeRender` isolation was in place, the whole detail pass aborted → every panel empty. The fix (`ext_cr_detail.js:179`) resolves both conventions and the per-panel `safeRender` (`:2513-2532`) now contains any single panel's throw.

**Why the gate passed.** The plan's §1.3 barrier test set is `test_ui_modules`, `test_page_bundle`, `test_ui_theme`, `test_ui_primitives`, `test_ui_nav`, `test_ui_widgets` — **all Python, none of which executes the assembled page's render path**. §1.6 ("load-time errors the gate cannot see") only guards *load-time* throws (a stray `*/`, a top-level throw), not *render-time* throws. And P1 ("no commits until `/tracker-push`; the hook's one run is the one gate") meant the only full `make check` ran at the very end, after the defect was already baked into the wave. The plan's own §5.5 "one adversarial review" is a *read* of the diff, not an *execution* of the render path — a reviewer reading `uiButtonHtml` would not have caught the boolean/string convention without running it.

**What should have caught it:** a render-time smoke in the barrier set from W2 (when `ui.js` primitives landed) onward. The fix retrofits exactly this — `tests/test_render_smoke.py` (node harness driving the real assembled bundle through both `CR.detail.mount/update` and `render(d)`) and `tests/test_cr_detail_regression.py` (6 tests, red-proof by reverting each fix). This is the correct, and now-proven, mechanism; the plan simply didn't have it in the barrier set.

**Process verdict:** the wave/slice sequencing, file-ownership table (no two slices share a file), and the ratchet/parity/contrast tests are sound. The two process defects are (1) the barrier set omitted render-time execution, and (2) "gate once at the end" deferred the only full run past the point where a cheap fix was possible. Both are now partially remediated by the landed smoke test — but the smoke test must be *in the barrier set*, not just in the final gate.

---

## 3. The 24 assumed decisions (§8) and open questions (§9)

Verdicts on the ones that matter; the rest are "keep" and are not re-litigated.

| Id | Decision | Verdict | Reasoning (grounded) |
|---|---|---|---|
| Q1 | manifest + prefix, no folders | **Keep** | Right for zero-build; `test_ui_modules.py` enforces it (`test_every_web_file_has_exactly_one_module`, `test_index_regions_map_exactly_once`). |
| Q1-palette | `[data-palette]` CSS blocks | **Keep, with a cost note** | Works (`tokens.css:620` classic block, `ui.js:115-154` `paletteApi`). But the classic palette is now a *second full palette* (light+dark, ~60 tokens each) maintained forever. Acceptable only because it's a global opt-in; watch for drift. |
| Q2 | one Shared module, two layers | **Keep** | `shared.js`/`shared.css` (widgets) vs `ui.js`/`ui.css` (primitives) is the right split. |
| Q2-tints | flat page + `-tex`, color-mix tints | **Keep** | `--surface-page-tex` gradient, `color-mix` state tints in tokens.css. |
| Q3 | 16 ANSI in palette | **Keep** | `--term-ansi-0..15` in tokens.css:419-433/595-610; `ext_vt.js:1950-1964` reads them. |
| Q4 | rows per view, no merge | **Keep** | Merging `renderSide`/`railRow`/`boardTiles`/`Detail.mount` would be over-build; the shared surfaces (`ui-card`/`ui-chip`/`ui-dot`) are the right altitude. |
| Q5 | `UI.nav` seam incl. `streams:recover` | **Keep** | Proven in code (see §1). |
| Q6 | runtime globals allowlisted, `app.js` one file | **Keep** | `test_cross_module_identifiers_ratchet` / `test_cr_call_sites_ratchet` enforce the falling counts. |
| Q7 | CR then Classic, parallel W4 | **Keep** | Disjoint files made parallel safe; the fan-out table is explicit. |
| Q8 | `ext_vt.*` one file, chrome marked | **Keep** | Avoids a split that would churn the terminal core. |
| Q9 | `shared.js`/`shared.css` | **Keep** | Landed. |
| Q10 | `auto` only with no stored key | **Keep** | `index.html:6` reads both legacy keys first. |
| Q11 | one `noteItem` | **Keep** | `shared.js` owns it; both views consume. |
| Q12 | Config stays CR, `UI.nav.open('config')` | **Keep** | `ext_cr_boot.js:1206-1210`. |
| Q13 | bundle = Shared + classic | **Keep** | `bundle.py:21-22` `SHARED_CSS/JS`; `test_shared_prefix_parity_and_order` asserts the tuples match `page.py`. |
| Q14 | Shared owns switcher + entry buttons | **Keep** | `ui.js:1152-1185` `view.set`; `data-nav` bound at `:1143-1150`. |
| Q15 | palette picker in Config → Interface | **Keep** | `ext_cr_dialogs.js:2433-2444` lists `UI.palettes`. |
| Q16 | density via `[data-density]` | **Keep** | `ui.css:616-617`. |
| Q17 | region map / `data-region` | **Keep** | `index.html` marks `data-region=classic|cr|host`; `ui.js:1164-1170` toggles only classic/cr. |
| Q18 | palette parity (classic adopts CR palette W4) | **Keep** | User-mandated; `PaletteParityTest` (`test_ui_theme.py:691`) zeroes the 118 divergences. |
| **P1** | no commits until `/tracker-push`; gate once | **Change** | This is the process failure. "Gate once at the end" + a barrier set without render smoke let the empty-detail regression ship green. See §2. |
| P2 | S4 moves verbatim, no alias layer | **Keep** | `test_find_def_locates_a_moved_symbol` proves `md` moved to `shared.js`. |
| P3 | `UI.nav.open` returns handler value | **Keep** | `ui.js:1103-1113`; `app.js:1726` relies on `=== undefined` to fall back to `pick(id)`. |
| P4 | toast wrappers flip in view steps | **Keep** | `ext_vt.js:3477-3485` routes through `UI.nav.open('toast')`. |

---

## 4. What remains unfinished or inconsistent after landing

1. **Legacy `crd-*`/`cr-*` classes kept beside `ui-*`** — deliberate ("class stays as the layout hook", `ext_cr_board.js:2415`, `ext_cr_detail.js:1445`), but it means two naming systems coexist indefinitely. Not a bug; a permanent readability tax.
2. **`--term-ansi-*` absent from the classic palette blocks** — the classic palette inherits the tracker terminal ramp (`test_ui_modules.py:720-724` comment acknowledges this). If a user picks the classic palette, their terminal colours are the tracker ramp, not classic's. Minor, but it's a parity hole the "palette parity" framing implies is closed.
3. **Dead primitives** — `UI.card` (only class-added, never built), `UI.meter`, `UI.copy` have no real consumers. Either adopt or remove.
4. **Light palette is derived, not measured** (tokens.css:102-116) — the single biggest latent correctness risk; the contrast test proves relative contrast, not design fidelity.
5. **`--accent-strong` in the light tracker palette is `#2E4438`** (a dark green, tokens.css:383) used as the solid-button hover background (`ui.css:248-251`) with `--text-on-action` foreground — worth a computed contrast check; the contrast test pairs `--text-*`/`--state-*`/`--series-*` but I did not see `--text-on-action` on `--accent-strong` in the pair list. Verify, don't assume.
6. **Standalone bundle is Shared + classic only** (no CR) — by design (`bundle.py:20`), but the standalone `dist/tracker.py` therefore never exercises the CR render path, which is exactly the path that regressed. The render-smoke test runs against `build_page()` (full tree), so it covers CR; but anyone testing only the bundle is blind to CR.

---

## Findings (claim challenged → evidence → fix direction)

1. **"The gate would have caught a render regression."** → False. Barrier set (§1.3) is all-Python; `make check` ran once at `/tracker-push` (P1). Evidence: `ui-normalisation-impl-plan.md:77-81, 105-107`; the empty-detail regression shipped green (`cr-detail-empty-fix.md`). **Fix:** add `tests.test_render_smoke` (and `test_cr_detail_regression`) to the barrier test set from W2 onward, and to the `make check` gate permanently (it already is, post-fix — keep it there).

2. **"`uiButtonHtml`'s two call conventions are unambiguous."** → False; the `html: true` vs `html: "<span…>"` split produced an empty icon and a `renderHeader` throw. Evidence: `ext_cr_detail.js:172-194` (pre-fix), fixed at `:179`. **Fix:** already fixed; the durable lesson is that a primitive's *string-vs-boolean* option must be normalised at the primitive boundary (`ui.js`), not at each call site.

3. **"The light palette is ground truth."** → False; it is derived from the dark block. Evidence: `tokens.css:102-116`. **Fix:** either source the real light stylesheet, or mark the light block "derived, unverified" in the UI and add a note to the palette picker.

4. **"Palette parity is complete."** → Overstated; the classic palette does not define `--term-ansi-*`, so terminal colours diverge under the classic palette. Evidence: `tokens.css:620-714` (classic light block has no `--term-ansi-*`); `test_ui_modules.py:720-724`. **Fix:** add the terminal ramp to the classic blocks, or document the inheritance as intended.

5. **"All primitives are adopted."** → False; `UI.card`/`UI.meter`/`UI.copy` are dead. Evidence: `ui.js:1228-1231` (definitions); no callers outside `ui.js` (grep). **Fix:** adopt `UI.card` in the CR detail mount (it already class-adds it) or delete the three.

6. **"`--accent-strong` hover is contrast-safe."** → Unverified. Evidence: `tokens.css:383` (`#2E4438`) vs `ui.css:248-251`; the contrast pair list (`test_ui_modules.py:746-772`) does not include `--text-on-action` on `--accent-strong`. **Fix:** add that pair to `_contrast_pairs`, or compute it once and record the ratio.

---

## (a) RECOMMENDED solution — minimal changes to the landed code and process

1. **Put the render smoke in the barrier set and keep it in `make check`.** (S, low) — the one change that would have caught the regression; it's already written, just make it a standing barrier item, not a one-off fix.
2. **Normalise string-vs-boolean options at the primitive boundary.** (S, low) — add a one-line guard in `ui.js` `button`/`chip` so `opts.html` is always a string-or-null; delete the per-call-site convention in `ext_cr_detail.js:179`.
3. **Add `--text-on-action` on `--accent-strong` to the contrast pairs.** (S, low) — close the one unverified contrast pair.
4. **Delete or adopt `UI.card`/`UI.meter`/`UI.copy`.** (S, low) — remove dead surface; adopt `UI.card` in the CR detail mount since it already class-adds it.
5. **Flag the light palette as derived in the UI.** (S, low) — a one-line note in the palette picker, so a future maintainer doesn't treat it as measured.
6. **Document the classic-palette terminal-ramp inheritance** (or add the ramp). (S, low) — close the parity hole explicitly.

## (b) BEST OPTIMAL solution — if starting from what exists, even if larger

1. **A single measured palette source of truth.** (L, medium) — replace the derived light block with the real light stylesheet (or a measured export), so both modes are ground truth; keep mode/palette/`color-mix` layering as-is.
2. **Retire the `classic` palette as a second full palette; keep it as a thin alias set.** (M, medium) — instead of ~120 maintained tokens, make `classic` a small set of overrides on the tracker palette, so parity is structural, not test-enforced.
3. **Fold the render smoke into a first-class "render gate" that runs on every wave barrier and every commit.** (M, low) — promote `test_render_smoke` from a regression test to a standing gate, with the node harness as a required dev dependency check.
4. **Adopt the full primitive set or cut it.** (M, low) — either wire `UI.card`/`UI.meter`/`UI.copy` into the views that hand-roll those shapes, or remove them; no half-adopted surface.
5. **One naming system.** (L, medium) — a follow-up pass to retire `crd-*`/`cr-*` layout hooks in favour of `ui-*` + `data-*` variants, so the two-class-name tax is paid once and gone.
6. **Per-wave commits instead of one end commit.** (S, low) — revertable history and a real gate at each barrier; the "gate once" policy is the process defect, not a feature.

---

*Reviewer: fable (or-mid). Read-only on source/tests; only this report written. Independent of the opus review.*