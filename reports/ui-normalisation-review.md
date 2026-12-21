# Adversarial review — ai-tracker UI normalisation (three modules)

Reviewed: `reports/ui-normalisation-design.md` (rev 3) against `aitracker/web/*`, `aitracker/page.py`,
`scripts/bundle.py`, `tests/`, and the three evidence reports. Assumed wrong until the code agreed.
Read-only; only this file written.

---

## 0. Overall verdict on the three-module design

**The three-module cut is right, and it is kept — but two of the three boundaries are softer than the
design admits, and the design over-builds against its own "keep it simple".**

- **The cut matches the code.** There really are two design systems and a shared middle: the Control Room
  calls ~120 of `app.js`'s top-level names, and `app.js`/`ext_vt.js`/`ext_health.js` dial back into `CR.*`.
  A 3-way split — Shared foundation+widgets, Control Room, Classic — is the correct shape (verified §1.1,
  ext_cr_term.js "must not duplicate that subsystem's transport", ext_compose.js "Shared note composer",
  ext_models.js consumed by both terminals). The user's direction is served.
- **A 2-module alternative (Classic = palette/skin of Shared) is NOT simpler.** Classic genuinely owns
  bespoke single-view components (session rows, `renderFor` detail cards, launch picker, `.vt*` terminal
  chrome). Folding Classic into Shared would make "Shared" mean "everything", which defeats the point.
- **What must change before implementation:** (1) the S1 manifest cannot be "every `web/*` file → one
  module" because `index.html` is one file the design itself splits across all three modules (finding B1);
  (2) S2's alias `--card: var(--surface-raised)` performs the §7 palette convergence early — classic-dark
  ≠ CR-dark — so one view's pixels change at S2, contradicting S2's own acceptance criteria (M1);
  (3) `--surface-page` in CR is a `linear-gradient`, so the `color-mix` tint derivation and the contrast
  floors that both treat it as a flat colour are invalid (M2); (4) the "CR never calls a Classic name"
  rule and its identifier-only test are blind to the real cross-view coupling, which is DOM selectors
  (`#classicInsights`, `#tryNext`, `setUiMode` in CR code) — M3.

Behind those four, the design's direction and sequencing (Shared first, CR canonical names, Classic's
palette shift last, one converge step S7) are sound and the load-order/bundle claims in §2.4 are accurate
(verified below).

---

## 1. Findings

### B1 — BLOCKER — the module manifest cannot express `index.html`
- **Claim challenged:** S1's manifest is "every `web/*` file in exactly one module" (§2.4, §8.2 S1).
- **Evidence:** `index.html` is one file, yet §2.1 assigns its `#nextRoot` to Control Room, its `.app`
  tree to Classic, and its `#recovery-banner`/`#diffmodal`/`#msgmodal`/`.toasts` to Shared; §7.1 rows 1, 37,
  41, 63 do the same. One file cannot be in exactly one module while four of its regions belong to three
  modules. The manifest rule as written has no way to classify `index.html`, and the cross-module
  reference counter greps identifiers, not HTML ids (`index.html:119` contains `#classicInsights`,
  `#tryNext`, `.app`, `#nextRoot` — both views' shells).
- **Fix direction:** add a fourth "host" bucket with a *region* manifest (id/class → module) for
  `index.html`, or assign index.html wholly to Shared-host and treat its two view shells as the module
  boundary exception. Do NOT split index.html into per-module fragments (adds files + page.py churn for
  no benefit). Straight correction to S1's spec, plus the new open question Q17.
- **Decision?** No — correction; Q17 records the choice of bucket shape.

### M1 — MAJOR — S2's aliases perform the S7 palette convergence early; one view changes pixels at S2
- **Claim challenged:** S2 ships "classic pixel-identical, CR changes only on the 7 leak widgets", while
  §4.1 defines aliases as `--card: var(--surface-raised)` on `:root` and inside `.tracker-next`.
- **Evidence:** classic-dark `:root` (`app.css:1`) and CR-dark `.tracker-next.is-dark` (`ext_cr.css:319`)
  hold **different** concrete values (e.g. CR `--surface-raised: #2A251F`, CR `--text-primary: #FBFAF7`;
  classic uses its own flat hexes). `--surface-raised` is "one name, one light + one dark value" in
  `tokens.css`, so a single dark value is either classic's (CR's `--surface-raised` consumers change) or
  CR's (classic's `--card` consumers change). One view's dark pixels necessarily move at S2 — the opposite
  of the stated acceptance criteria.
- **Fix direction:** S2 aliases must keep **literal classic values** (hex lives in `tokens.css`, removed
  at S7), i.e. `--card: #<classic dark>` / `html.light { --card: #<classic light> }`, NOT
  `var(--surface-raised)`. Re-pointing at the canonical semantic token is exactly the S7 convergence and
  must stay in S7. The cheapest correct lever is the one the design already owns: **register `classic` as a
  `[data-palette="classic"]` palette at S2** (Q1-palette's machinery, pulled forward) so the classic view
  rides its own values until S7 while CR rides stock.
- **Decision?** Yes — options: (a) literal-value aliases at S2, converge at S7 (recommended); (b) registered
  `classic` palette at S2 (cleanest, larger S2); (c) accept that classic re-colours to CR's values at S2
  (fastest, breaks the "classic pixel-identical" claim). Recommend (a); (b) as the S7 end-state already planned.

### M2 — MAJOR — `--surface-page` is a gradient; `color-mix` tints and contrast floors over it are invalid
- **Claim challenged:** "State tokens — one hue, derived tints `--surface-s: color-mix(in srgb,
  var(--state-s) 12%, var(--surface-page))`" (§4.1) and S1's floor "`--text-primary` on `--surface-page` ≥ 7:1".
- **Evidence:** `ext_cr.css:320` defines `--surface-page: linear-gradient(180deg, #1E1B17, #24211C)`.
  `color-mix()` takes `<color>`s, not `<image>`/`<gradient>`; mixing into a gradient is invalid and the
  whole declaration drops. The local orchestration app's `relative_luminance`/`contrast_ratio` (the S1 port) operate on flat
  sRGB, so the single most important contrast pair in the floor list cannot be computed.
- **Fix direction:** split texture from colour — make `--surface-page` a **flat hex** and move the gradient
  to a separate `--surface-page-tex` (or a `background-image` applied where the page surface is painted).
  `color-mix` and all floors then target the flat token. Do not leave the gradient in the colour slot
  "and mix over `--surface-raised` instead" silently — that changes which surface states tint against.
- **Decision?** Yes — options: (a) flat `--surface-page` + separate texture var (recommended); (b) keep the
  gradient, mix/floors over solid `--surface-raised` (simpler, but the page surface itself never gets
  tint-derived states, and `--text-primary`-on-page is never held to a floor). Recommend (a).

### M3 — MAJOR — the dependency rule's enforcement is blind to the real cross-view coupling (DOM)
- **Claim challenged:** "Control Room never calls a Classic name" (§2.3), enforced by identifier counting.
- **Evidence:** the cross-view wiring is DOM selectors, not identifiers, and it lives in **CR code**:
  `ext_cr_boot.js:1270` `document.getElementById('classicInsights')` (a `.app` button, `index.html:119`);
  the view switcher `setUiMode('classic'|'next')` (X4, assigned to CR in §7.3) shows/hides the classic
  `.app` vs `#nextRoot`. So CR already reads and controls classic's shell and its `#tryNext`/`#classicInsights`
  entry buttons — the rule "CR never calls a Classic name" is trivially true while CR owns the classic shell's
  visibility. The S1 counter (identifier match on JS globals) cannot see this.
- **Fix direction:** either (a) move the view-switcher + entry-button wiring (`setUiMode`, the
  `#classicInsights` handler, `#tryNext`) into Shared as a "host" concern (this re-answers Q14 from CR to
  Shared), or (b) extend the manifest/reference rule to count DOM id/class reads of `index.html` nodes
  across the boundary. Either way the generic-name noise (`start`/`base` collisions the design already
  concedes) should not be the only signal.
- **Decision?** Yes — recommend (a); it also cleanly owns B1's host bucket.

### M4 — MAJOR — "18 `CR.*` refs" over-scopes the seam (real count is ~7–9 across 3 files)
- **Claim challenged:** "18 `CR.*` references in classic/shared files" (§1.1, §2.3, C2, S4, Q5).
- **Evidence:** grep of classic/shared files: `app.js` = 2 (`CR.recoverStreams` :1670, `CR.openSession`
  :3023); `ext_health.js` = 2 (`CR.openConfigSection` :39-40); `ext_vt.js` = 5 (reads `CR.dialogs.modelUpdateNotice`
  :2621, `CR.dialogs.toast` :3392, and **defines** `window.CR.recoverStreams` :4204 — a shared file writing
  *into* the CR namespace). = **9 refs / ~7 edges**. The design's own example `ext_cr_boot.js:1270`
  (`#classicInsights`) is a **CR file**, not classic/shared.
- **Fix direction:** correct the count (7–9 edges, 3 files, incl. the `recoverStreams` definition which is
  the strongest back-edge because it makes CR depend on a method a shared file owns). S4's scope shrinks
  but the `UI.nav` seam is still warranted.
- **Decision?** No — straight correction.

### M5 — MINOR — fallback count "224×" is wrong (actual 194 × dialogs; total 287 not ~320)
- **Claim challenged:** "`var(--x, #hex)` appears **224×** in `ext_cr_dialogs.css` and 74× in `ext_cr_boot.css`
  (~320 in all)" (§1).
- **Evidence:** `grep -cE 'var\(--[a-z0-9-]+, *#[0-9a-fA-F]'` → `ext_cr_dialogs.css: 194`,
  `ext_cr_boot.css: 74`, total across `web/*.css` **287**. The 224 looks mis-copied from the audit §3.3's
  "228 hex" line (hex-total, not fallback-total). The 74 is correct.
- **Fix direction:** change 224 → 194, "~320" → "~287". The ratchet baseline in S1 must be measured, not
  asserted. Straight correction.

### m1 — MINOR — gold-pulse copy count and line refs
- The design says the gold pulse is copied 2× (`ext_cr_board.css:1618`, `ext_cr_detail.css:733`) and the
  audit's "3×" is wrong. Confirmed 2×: `rgba(217,184,85,…)` keyframe bodies exist only at
  `ext_cr_board.css:1619` and `ext_cr_detail.css:734` (design's 1618/733 are the `@keyframes` *name* lines;
  body is one lower). `ext_cr_term.css` has no copy — the audit's "3×" is the error. Keep the design's 2×,
  fix the two line numbers. A `--glow-agent` rgba(217,184,85) lives in `ext_cr.css:192/416` but that is a
  *token*, not the pulse. Straight correction.

### m2 — MINOR — "~400 quoted filenames in tests" overstates
- Measured string occurrences of `web` filenames in `tests/`: `ext_vt.js` 66 (✓ design's 66), `app.js` 37
  (✓), `ext_cr_detail.js` 35 (✓), and the 10 most-referenced names total **311**. "~400" is an
  overstatement; Q1(a)'s conclusion (folders are costly) still holds on ~311. "About 37 tests quote app.js"
  should read "37 occurrences across 24 files". Straight correction.

### m3 — MINOR — `--p-*` primitive layer is a third naming layer nothing consumes
- Brief §7 (simplicity). The design's 3-layer model (primitive `--p-*` hex → semantic → component) is one
  layer more than the local orchestration app actually uses: the local orchestration app has *semantic tokens carrying hex* + `[data-palette]`
  override blocks (2 layers). `--p-*` are named only by `tokens.css` itself; the contract (§4.3 line 3)
  forbids components from naming them, so they add indirection with no downstream consumer. The ratchet's
  "hex may only appear in tokens.css" achieves the single-home goal without `--p-*`.
- **Fix direction:** drop the `--p-*` layer; put the hex directly in the semantic token light/dark pairs
  and the `[data-palette]` blocks. Fewer tokens, one real source of truth still in one file. Simplification,
  not a decision.

### m4 — MINOR — single-view concepts promoted to Shared pre-emptively (contradicts §2.2)
- §2.2 rule: a component is Shared only if (rendered by both views | called across views | styled twice |
  a design-system fact); otherwise it belongs to the one view. But several "→ ui-x" assignments are
  single-view today and the design asserts the second view "will adopt" later: row 62 `.empty` (Classic,
  "CR adopts it for its ad-hoc empties"), row 46 `cfgRow`/`.cr-cfg-*` (CR-only), row 66 `.cr-state-table`
  → `UI.table` (CR-only), `UI.kv`/`UI.row` (row 14's `.ovrow/.ovk/.ovv` is Classic-only). Promoting these
  to Shared primitives before a second consumer exists is speculative work and widens the diff (§7).
- **Fix direction:** keep single-view concepts in their view module, styled with semantic tokens and the
  shared `UI.h`/`UI.cx`, until a second view actually consumes one — then lift it. The ratchet/contract
  applies inside a view regardless of which module owns the file. Simplification.

### m5 — MINOR — S4 "~37 tests re-pointed" understates the kind of churn
- The 37 are *string occurrences*, not 37 files needing rewrite; more importantly the tests that break are
  the ones asserting a moved symbol **inside `app.js`** (e.g. grep for `"usageMixHtml"` / `"termSplit"`
  with `app.js` as the expected location), not just the 24 files that mention `"app.js"`. S4's risk row
  ("tests that grep app.js for a moved name go red → repoint them") is right but should name it as N
  symbol-location assertions, TBD by the S4 diff. Clarification, not a decision.

---

## 2. Load order, flat layout, bundle — verification

**Confirmed accurate** (the design's §2.4 is grounded):
- `page.py:build_page()` `read_ext(suffix)` sorts `os.listdir` names starting `ext_` + suffix (:16-19);
  `js = read("app.js") + read_ext(".js")` (:21); `css = read("app.css") + read_ext(".css")` (:32). So today
  `app.*` precedes every sorted `ext_*`, CSS then JS, one `<style>`/`<script>`. The proposed order
  (`tokens→ui→shared→app→ext_*` for both) is a correct, minimal extension.
- `scripts/bundle.py:inlined_page()` (:54-59) inlines **only** `app.css`/`app.js`, independently of
  `build_page()` (it is a **separate hardcoded copy**, not a call into page.py, and it does no config-marker
  substitution). C7/Q13 are correct: the bundle breaks the moment `app.js` calls `UI` unless S2 adds the
  Shared foundation there too.
- The init-order hazard the brief asks about is **already anticipated** in S4's risk row ("a moved function
  that reads an `app.js` global at load time sees it undefined (shared.js loads first) → read the global
  lazily"). Add one line to S1: assert `ui.js`/`shared.js` perform **no top-level read of an `app.js`
  global** (extend the existing "side-effect-free at load" note from `ui.js` to `shared.js`).

Two corrections to §2.4:
1. "two `read()` calls … plus the same two in `bundle.py:inlined_page()`" implies a shared seam; there is
   none. `bundle.py` has its own reads (plus it intentionally omits `ext_*` and the terminal tiers). S2
   must edit **both** files by hand, and the pair can drift — add a self-check that the bundle's built
   `PAGE` starts with `tokens.css` (the design already intends this) *and* that page.py and bundle.py agree
   on the prefix list.
2. The "Fallback if page.py should not change: `ext_00_tokens.css` / `ext_00_ui.js`" is not a safe fallback
   as stated for JS: `app.js` loads **before** every `ext_*` including `ext_00_*`, so `app.js` still
   cannot reference `UI` — the design already concedes this ("app.js could use UI only at runtime"), which
   means every `app.js` call site must be made lazy, i.e. it is *not* a fallback, it is the S4 work
   rescheduled. Drop the "fallback" framing or relabel it "runtime-only variant".

CSS-specificity flips ("tokens/ui before app.css") are safe: `ui.css` uses the `ui-` prefix the design
explicitly chose because `.chip/.card/.modal` already exist in classic — provided no `.ui-*` class
collides, which S3's self-check ("no other file defines `.ui-*`") enforces.

---

## 3. Earlier decisions re-judged (brief §6)

- **Palette registry as CSS blocks (Q1-palette = a)** — **KEEP.** Right for a no-runtime-import app; the local orchestration app's
  inline-style paint exists only because it imports VS Code themes at runtime. CSS blocks + "stock = no
  attribute" keeps every palette readable from one file by the contrast test. (And it is the lever that
  fixes M1 — pull a registered `classic` palette forward to S2.)
- **`color-mix` tints (Q2-tints = a)** — **KEEP the idea, BLOCKED on M2.** Must mix over a solid surface;
  split `--surface-page` texture out first. Ink stays hand-tuned (correct — mixing toward white/black never
  guarantees contrast).
- **Terminal ANSI in the palette at S6 (Q3 = a)** — **KEEP.** Correct; folds the terminal theme into the
  palette and settles row 54. Note `_xtermTheme()` must `getComputedStyle`-resolve 16 vars (it already
  reads `--app/--text/--ring2` today, `ext_vt.js:1928`), so no new mechanism, just more vars.
- **Session rows separate (Q4 = a)** — **KEEP (a).** Restyle-in-place on shared surfaces is the right
  risk/benefit; unifying the two renderers is the audit's highest-risk refactor and the local orchestration app
  "one-row-density-varies" is a valid later step after S7.
- **Default mode auto (Q10 = a)** — **KEEP**, with the migration caveat the design half-states: classic is
  dark-default and CR light-default, so "no stored pref → auto" re-colours one view on a per-OS basis at S2.
  Read both persisted keys (`localStorage.theme`, `localStorage['tracker.theme']`) once and prefer them;
  auto only when neither exists. (The "brightness flip" the design cites is itself the proof the two
  defaults disagree — auto unifies, which is the point.)
- **Classic as a registered palette (Q1-palette second half)** — **KEEP the mechanism, move earlier** (see
  M1): it is the clean route to "classic keeps its look while CR goes canonical" during S2–S6.

---

## 4. Discrepancies (design vs code vs reports) — consolidated

| # | Where | Claim | Reality | Severity |
|---|---|---|---|---|
| 1 | §1/§5/CR4 | `var(--x,#hex)` 224× dialogs / ~320 all | 194 / 287 | M5 |
| 2 | §1.1/§2.3/C2/S4/Q5 | 18 `CR.*` refs classic/shared | ~7–9 edges, 3 files (+`#classicInsights` handler is in a CR file) | M4 |
| 3 | §4.1/§2 state tints | `--surface-page` treated as flat colour | it's `linear-gradient(...)` in `ext_cr.css:320` | M2 |
| 4 | §1 | gold pulse 2× at board:1618 / detail:733 | 2× correct, but bodies at 1619/734; audit's "3×" wrong | m1 |
| 5 | C4/Q1 | ~400 quoted filenames in tests | ~311 (66/37/35 confirmed) | m2 |
| 6 | §1.1 | `#msgmodal` re-token at `ext_cr_boot.css:163` | audit says 173/303 (minor off-by; not chased further) | n/a |
| 7 | §1/§1.1 | 47 z-index ✓, `syncClassicTheme`/`_xtermTheme`/`termSplit:178`/`setTheme:391`/`toast:2051` | all ✓ (47 z-index; ext_vt.js:1928; ext_cr_boot.js:133) | — |
| 8 | §7.2 | `--um0..3` byte-identical to `--insight-series-1..4` | ✓ both themes (app.css:3 `.usage-mix`/`.light`; ext_zz_insights.css:2-3) | — |
| 9 | §7.4 | 91 = 69 + 16 + 6; Shared 28 / CR 37 / Classic 26; 14 ⚑ | ✓ arithmetic consistent | — |
| 10 | C6 | `ext_vt.js` is 4,508 lines | ✓ (`wc -l` = 4508) | — |

---

## 5. Over-built, cut for "keep it simple" (brief §7)

1. **`--p-*` primitive layer** — drop (m3): semantic tokens carry the hex; `[data-palette]` blocks are the
   palettes. One fewer naming layer, one fewer thing the contract forbids.
2. **Single-view primitives** (`UI.kv`, `UI.table`, `UI.row`, `UI.toggle`, `UI.empty` before CR consumes
   it) — cut from S3's *must-build* list; build a primitive when its second view exists (m4).
3. **`UI.nav` event bus for ~7–9 call sites** — keep (Q5=a) but note option (b) (allowlist the calls) is a
   legitimate smaller ship; choose (a) only because the `recoverStreams` definition (ext_vt.js writing
   `CR.*`) makes a clean seam more valuable than a permanent allowlist.
4. **The contrast helper port + `color-mix` evaluator are correct to keep** — they are the teeth of the
   ratchet (convention rule 9: non-trivial logic ships an assertion). Do not cut them; fix M2 so they can
   run.
5. **Fold the load-order invariant into S1** (ui.js/shared.js no top-level `app.js`-global reads) rather
   than carrying it only as S4 prose.

---

## 6. Reconciled list of changes to apply to the design doc

1. **(B1)** Add a "host" bucket to the S1 manifest with a *region* map for `index.html`; new Q17.
2. **(M1)** S2 aliases keep literal classic values (or move the `classic` palette registration to S2); do
   not re-point `--card` at `--surface-raised` until S7. Re-state S2's "classic pixel-identical" to
   "classic pixel-identical **on a registered `classic` palette**".
3. **(M2)** Split `--surface-page` into a flat hex + `--surface-page-tex` gradient; note `color-mix`/floors
   target the flat token. Add precondition to Q2-tints.
4. **(M3)** Re-answer Q14 (view switcher + entry buttons) to Shared-host, or extend the S1 reference rule
   to DOM-selector reads. Reconcile with Q14's current "CR" answer.
5. **(M4)** "18 `CR.*` refs" → "~7–9 refs / 7 edges across app.js, ext_health.js, ext_vt.js (incl. the
   `recoverStreams` definition)"; shrink S4's CR-seam call-site count.
6. **(M5)** 224 → 194, ~320 → ~287; measure the S1 baseline rather than assert it.
7. **(m1)** gold-pulse 2× kept, line refs 1619/734.
8. **(m2)** ~400 → ~311; "37 tests" → "37 occurrences / 24 files".
9. **(m3)** Drop `--p-*`; keep hex in semantic pairs + palette blocks.
10. **(m4)** Keep single-view concepts in-view until a second consumer exists.
11. **(bundle §2.4)** state explicitly that `bundle.py:inlined_page()` is a second, independent assembly
    path, and add a self-check that page.py and bundle.py agree on the prefix list; relabel the
    `ext_00_*` "fallback" as a runtime-only variant (not a fallback).

## 7. New/changed open questions for §9

- **Q17 (new):** who owns the one-file host shell (`index.html`)? — (a) a "host" manifest bucket with a
  region map (recommended); (b) assign index.html wholly to Shared-host; (c) split into per-module
  fragments inlined by page.py.
- **Q14 (changed):** view switcher + `#classicInsights`/`#tryNext` entry wiring — (a) Shared-host
  (recommended, resolves M3); (b) CR, with the S1 reference rule extended to DOM-selector reads; (c) CR +
  exempt the shell.
- **Q2-tints (precondition added):** flat `--surface-page` + `--surface-page-tex` (a, recommended) vs.
  mix/floors over solid `--surface-raised` (b) — must be decided before S6/S7 tint work.
- **Q13 (amended):** decide whether S2 unifies page.py and bundle.py into one assembly seam (they are
  today two copies) or continues to mirror by hand with a parity self-check.

---

## 8. Counts

- **Severity:** 1 blocker, 4 major, 6 minor.
- **Decisions for the user:** 3 (M1 palette-convergence timing; M2 gradient/flat-surface; M3 view-switch
  ownership) + Q17 and the Q14/Q2-tints/Q13 amendments carry their own options.
- **Straight corrections:** B1 (manifest host bucket), M4, M5, m1, m2 (count/line fixes), m3, m4 (cuts),
  bundle parity note.