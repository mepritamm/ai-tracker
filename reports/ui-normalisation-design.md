# ai-tracker UI normalisation — design proposal (three modules)

Design only; no code changed. Evidence: `reports/ui-component-audit.md` (component audit, both views),
`reports/tracker-refinements-ui-inventory.md` (the 16 features the tracker-refinements session added),
`reports/orchestration-app-ui-patterns.md` (design-system patterns from the sibling local orchestration app, ADOPT/ADAPT/SKIP),
and spot checks of `aitracker/web/*.css|js`, `aitracker/page.py` and `scripts/bundle.py` on `main`
(2026-12-19, re-checked 2026-12-21).
Revision 2 folded in the local orchestration app patterns. Revision 3 re-cut the whole design into the three modules the user
asked for — Shared, Control Room, Classic dashboard — assigned every component and feature to exactly one of
them, planned each module step by step, and collected every open question in §9 without resolving any.
**Revision 4 (this one) folds in the adversarial review** (`reports/ui-normalisation-review.md`): the blocker
and the majors are fixed in the design itself where they are corrections, every decision they raise is in §9,
the counts are re-measured, the over-built parts are cut, and §11 records each finding with its evidence and
what happened to it (applied, moved to §9, or rejected). Every finding was re-checked against the code; where
the review was wrong or incomplete, §11 says so.

The user's direction, verbatim: *"lets keep it simple; we modularize the UI components into 3 parts: 1- shared
(by both classic dashboard and the control-room) 2 - control-room components 3 - classic dashboard components.
lets modularize it and then plan on them on how to go over them."*

## Conclusion first

The three-module split is the right shape and it is kept: **Module 1 Shared** (tokens, mode + palette switch,
`ui-*` primitives, the component contract, the ratchet test, and the feature widgets both views render),
**Module 2 Control Room** (`ext_cr*`, insights, lineage, CR dialogs, CR terminal chrome) and **Module 3 Classic
dashboard** (`app.css`, the classic half of `app.js`, `ext_launch`, `ext_run`, classic terminal chrome). View
modules depend on Shared and never on each other. Work goes Shared first, then the two views, then one
converge step that only Shared can do.

Three things in the code make the split harder than "three folders", and §3 challenges the decision on each:

1. **`app.js` is not only the classic dashboard.** The Control Room calls about 120 of its top-level names
   (~900 references: `termSplit`, `md`/`mermaidSvg`, `openCostModal`, `contextSeriesHtml`, `renderImageGallery`,
   `openMsg`/`openDiff`, `toast`, `ico`, `esc`, `setTheme`, `cur`, `EXT`, `poll`, …). Much of "Shared" is
   physically inside the classic file today, so Module 1 must first lift those out, or the dependency rule is
   false on day one.
2. **The classic side calls into the Control Room** — 7 call sites in 3 shared/classic files (`app.js` ×3,
   `ext_health.js` ×1, `ext_vt.js` ×2) plus one place where shared code *defines* a CR method
   (`ext_vt.js:4204` `window.CR.recoverStreams = …`). A small navigation seam in Shared replaces the calls.
3. **The views also couple through the DOM, not only through names (rev 4).** The Control Room's own code hides
   and shows the classic shell (`setUiMode` toggles `.app`, `footer.foot`, `#toasts`, `ext_cr_boot.js:228-240`) and
   wires the classic header's `#classicInsights`/`#tryNext` buttons (`:1269-1280`). And `index.html` is one file
   holding all three modules' regions. The manifest therefore classifies `index.html` by region, and the
   dependency test counts DOM-selector reads across the boundary as well as identifiers (§2.3, S1).
4. **Moving files into `web/shared/`, `web/cr/`, `web/classic/` is the expensive way to modularise**: ~390
   quoted filename references in `tests/`, `page.py`'s flat `ext_*` glob and `scripts/bundle.py` all name today's
   files. The proposal makes modules a **manifest plus a name prefix**, enforced by a test, with only five new files.
5. **Two palettes cannot share one semantic value per mode until they converge (rev 4).** Classic-dark `--card`
   is `#0e121a`; CR-dark `--surface-raised` is `#2A251F`. Until S7 the classic view must hold its own values by a
   view-scoped mechanism (§4.1, §9 Q18), and CR's `--surface-page` is a gradient in both modes, so it is split
   into a flat colour and a texture before anything mixes over it or measures contrast against it (§9 Q2-tints).

Count: 91 assignments (69 audit rows, 16 refinements features, 6 cross-cutting items) → Shared 28, Control Room
37, Classic 26; 14 flagged ambiguous. Plan: Shared 7 steps (the last runs after both views), Control Room 5,
Classic 4. Open questions and decisions: **20** (§9: rev 3's 18 plus two new ones from the review, Q17 and Q18;
three existing ones amended). Review outcome (§11): 12 findings — 9 applied (3 of them with a decision split off
to §9), 2 decisions moved to §9 whole, 1 rejected; the three-module split is kept. None of §9 is resolved: the
questions are discussed after the whole piece has been modified.

## Recommendations (fable + opus adversarial reviews, 2026-12-25)

Two independent adversarial reviews of this design and its implementation plan, as landed
(`reports/ui-plan-review-fable.md`, `reports/ui-plan-review-opus.md`; both read the
`fix-cr-detail-empty` worktree at `f21c895`). This section folds them into one list. Every claim kept
below was re-checked against that tree with grep and line ranges on 2026-12-25; where a review was
wrong, the line says so. The decision ids refer to §9 (Q*) and the implementation plan's
`P*`/`PP*` decisions (`reports/ui-normalisation-impl-plan.md`).

### Where the reviews agree

| # | Finding | Evidence (re-checked) |
|---|---|---|
| A1 | The shape is right: manifest + prefix modules, mode vs palette as two switches, the `UI.view`/`UI.nav` seam. Keep it. | Classic → `CR.*` calls are zero; nav targets registered at `ext_cr_boot.js:1196-1223`; `streams:recover` answered at `ext_vt.js:4307`. |
| A2 | The failure was process, not design: no behavioural render test was in the barrier set, so a render-time throw shipped green. | Barrier set (impl plan §1.3) is all source-text / load-only tests; `tests/test_render_smoke.py` and `tests/test_cr_detail_regression.py` arrived with the fix, not the plan. |
| A3 | Render smoke must be a standing gate item (every barrier, every fix leg, `make check`), not a one-off regression test. | Same; P1 "gate once" put the only full run after the defect was baked in. |
| A4 | The empty CR detail came from the `opts.html` string-vs-boolean convention in a view-local adapter; the boundary belongs in the primitive layer, not at each call site. | `ext_cr_detail.js:172-194` (`uiButtonHtml`, two conventions, fixed at `:179`); `ui.js:404-418` `button()` has no `html` option at all. |
| A5 | Dead primitives: `UI.card` and `UI.copy` have no consumer outside `ui.js` (opus adds `loader`, `variants`). Adopt or delete. | grep: `card`, `copy`, `loader`, `variants` → 0 consumers. fable's `meter` is **wrong**: `ext_cr_detail.js` uses it. |
| A6 | Legacy `crd-*`/`cr-*` naming survives beside `ui-*`; the migration is far less complete than the reports say. | `ext_cr_detail.js`: 286 `class="crd-` templates vs 11 `ui*Html(` adapter calls + 5 direct `UI.*(` calls; CSS selectors `.cr-` 905, `.crd-` 634, `.ui-` 189. |
| A7 | P1 must change; keep Q1, Q2, Q3, Q4, Q5 (the seam), Q6–Q12, Q14–Q18, P2, P4, PP1–PP4. | Both verdict tables. |

### Where they differ

| # | Topic | fable | opus | Call | Why |
|---|---|---|---|---|---|
| D1 | Primitive rendering boundary | Normalise `opts.html` (string-or-null) inside `ui.js` `button`/`chip`. | Add string forms (`UI.button.html`, `UI.chip.html`) built from the same `variants()` map, delete the view serializer/adapters (`ext_cr_detail.js:103-207`); strings-first primitives as the ideal. | **opus, in two steps**: string forms now, strings-first later. | `ui.js` `button()` has no `html` option to normalise, and the adapter's fallback already drifted (`:189-194` emits `esc(label)` with no `.ui-btn__label` span). One string API removes both. |
| D2 | Classic palette | Retire it as a second full palette; make it a thin alias/override set over the tracker palette. | Keep CSS blocks, but declare the families a palette must override and test the resolved set. | **Both, merged**: declare the required families now (test), shrink classic to those overrides later. | Classic light defines 93 properties vs 180 in the tracker light block; the rest inherit silently. A family list makes "thin" structural. |
| D3 | Q2-tints | Keep (says `color-mix` tints landed). | Change → (c) explicit tint tokens. | **opus**. | `color-mix` appears 8× (`tokens.css:386,417,565,594,819-821`, `ui.css:545`); none derives a state surface tint. fable's premise is false. |
| D4 | Q13 bundle | Keep. | Change → (b): `bundle.py` imports the tuples from `page.py`. | **opus**. | `scripts/bundle.py:21-22` hand-copies `SHARED_CSS`/`SHARED_JS`; a two-line import removes the drift class the parity test exists for. |
| D5 | P3 `UI.nav.open` returns the handler's value | Keep (`app.js:1726` relies on `=== undefined`). | Change: return a boolean "handled"; move the model-update-notice builder into `shared.js`. | **opus**. | `ui.js:1103-1113` turns nav into RPC; `ext_cr_boot.js:1216` fetches a builder through it. `app.js:1726` becomes `if (!UI.nav.open(...)) pick(id)`. |
| D6 | P1 replacement | Commit per wave now. | Not necessarily per-wave commits; the barrier set must include the render tests. | **opus now, fable later**: render tests in every barrier now; per-wave commits are the user's call (each commit runs the 3–6 min hook). | The render tests fix the defect class; commits are about revertability. |
| D7 | Light palette | Flag it: it is derived, not measured. | Not raised. | **fable**: say so in the picker/design now; measured source when it exists. | `tokens.css:102-116` says so in the file itself. |
| D8 | `--text-on-action` on `--accent-strong` (solid-button hover) | Unverified pair; add it. | Not raised. | **fable, downgraded**: add the pair, no bug. | Computed now: tracker light 10.06, tracker dark **4.54** (just over 4.5), classic light 4.69, classic dark 5.99. `_contrast_pairs` (`tests/test_ui_modules.py:746-766`) does not check it, so a small token change could break it unseen. |
| D9 | Classic `--term-ansi-*` | Parity hole: add the ramp or document it. | Folded into F11 (inherited tokens). | **Document as intended**, and exclude the terminal ramp from D2's required families. | 0 `--term-ansi-*` in the classic blocks (`tokens.css:620-714`, `:719-…`); the terminal reads one ramp in both palettes, which is a choice, not drift. |

### Recommended now (minimal, ordered)

| # | Change | Reason | Effort | Risk | From |
|---|---|---|---|---|---|
| R1 | Put `test_render_smoke` + `test_cr_detail_regression` in every barrier, every fix leg and `make check`; fail (or print a red line) when node is missing instead of skipping. | The only guard that sees "a view renders nothing". All render tests are `skipUnless(node)` (`test_render_smoke.py:376,494`, `test_cr_detail_regression.py:175-271`), so a node-less machine is green with zero render coverage. | S | low | both (node: opus) |
| R2 | String forms in `ui.js` (`UI.button.html`, `UI.chip.html`, from the same variant map, `icon:` + explicit `contentHtml`); delete the CR detail serializer and `ui*Html` adapters. Test: string form equals `outerHTML` of the DOM form for every variant. | Removes the seam that broke and the two-convention option. | M | medium (markup must stay byte-compatible; R1 covers it) | opus (fable's normalisation folds in) |
| R3 | Delete the `uiPrimitiveReady` / `window.UI &&` fallbacks (counted: app.js 14, ext_cr_board 9, shared 8, ext_cr_dialogs 7, ext_cr_boot 7, ext_cr_detail 6, ext_vt 4, ext_health 3, ext_insights/launch/models 2 each); let a missing `UI` throw; route `ext_cr_boot.js:1031`'s `console.error` catch through `safeRender`. Ratchet the guard count to 0. | Load order is test-pinned in both assembly paths; the fallbacks have drifted and turn a load failure into a silent blank. | S–M | low | opus |
| R4 | Emit `ui-card` in the detail templates instead of `decoratePanel` (`ext_cr_detail.js:1448-1456`) adding it after render; keep the `[hidden]` rule (`ui.css:605`). This also gives `UI.card` its consumer. | Post-hoc decoration beat `[hidden]` once already. | S | low | opus (fable: adopt `UI.card`) |
| R5 | Delete the zero-consumer exports (`copy`, `loader`, `variants`, and `card` if R4 doesn't call it); add "every `UI.*` export has a consumer outside `ui.js`". | Dead surface; the test is red today. | S | low | both |
| R6 | `UI.nav.open` returns a boolean; move the model-update-notice builder into `shared.js`; update `app.js:1726`. | Keeps nav fire-and-forget (D5). | S | low | opus |
| R7 | `scripts/bundle.py` imports `SHARED_CSS`/`SHARED_JS` from `page.py`. | D4. | S | none | opus |
| R8 | Truth-telling ratchets: per-file `class="crd-|cr-"` template counts; `var(--x, fallback)` count (127 today in CSS, 93 of them in `ext_cr_dialogs.css`; opus's 229 is overstated); add `--text-on-action`/`--accent-strong` to `_contrast_pairs`. | Migration and contrast progress become measured, not claimed. | S | low | opus, fable (contrast pair) |
| R9 | Decide in writing: Q2-tints → (c) explicit tints; palette required families (excluding the terminal ramp) with a resolved-palette test; mark the light palette "derived, unverified" in the picker. | D2, D3, D7, D9. | S | low | opus, fable |
| R10 | Correct the reports: reconcile #8 (CR detail onto primitives) is partial; the probe JSON and wave patches the plan relied on do not exist on disk. | The barrier evidence is unverifiable. | S | none | opus |

### Best optimal (the ideal from what exists, ordered)

| # | Change | Reason | Effort | Risk | From |
|---|---|---|---|---|---|
| O1 | Behavioural gate as the primary gate: render matrix of 2 views × 2 modes × 2 providers × {empty, full, mid-turn}, asserting no captured errors, every panel non-empty or an explicit empty state, one progress panel, every icon slot filled. Grep ratchets become secondary. | Tests what users see. | M | low (dom_shim upkeep) | both |
| O2 | Strings-first primitives: one markup implementation per primitive; DOM builders become thin `template` wrappers. | The app renders strings end to end. | M | medium | opus |
| O3 | Single render pass per panel: each renderer builds its whole string and assigns once, inside `safeRender`; no skeleton + `querySelector` fill. | One throw costs one panel, never the pass. | M | low–medium | opus |
| O4 | Finish the migration under a ratchet: detail, board and dialogs build every button/chip/card/seg/toggle through primitives; view CSS holds layout only (tested); drive `crd-`/`cr-` visual selectors to zero. | One naming and one styling system. | L | medium | both |
| O5 | Palette system: a measured light source replacing the derived block; tokens trimmed to families (component typography such as `--fs-triage-count-*` moves out of the semantic `:root`, `tokens.css:1-94`); classic shrinks to an override set of the required families; explicit tints. | Parity becomes structural, not test-enforced. | M–L | medium (measured source is blocked until the stylesheet surfaces) | both |
| O6 | One assembly seam: `page.py` owns the file list for server and bundle; decide whether the bundle ships the CR (Q13 c) — today it never exercises the path that regressed. | Removes the second assembly path. | S–M | low | both |
| O7 | Lift the runtime bridge (Q6 b) into `shared.js` so the CR stops reading `app.js` globals. | Makes the dependency rule literally true. | M–L | medium (~900 references) | opus |
| O8 | Commit per wave on the feature branch; barrier = render matrix + module tests; fix legs above a size threshold get the render matrix instead of a second review. | Revertable history, a real gate at each barrier. | S | hook cost 3–6 min per wave — the user's call | both |

### Decisions either review wants changed

| Id | Current | Proposed | By | Call |
|---|---|---|---|---|
| P1 | No commits until `/tracker-push`; gate runs once. | Render tests in every barrier and fix leg (both); commit per wave (fable now, opus optimal). | both | **Change**: render tests now (R1); per-wave commits are the user's call (O8). |
| P3 | `UI.nav.open` returns the handler's value. | Return a boolean; builders move to `shared.js`. | opus | **Change** (R6). |
| Q2-tints | (a) flat `--surface-page` + `-tex` split; from S7 state tints mixed from `--state-*` with `color-mix`. | (c) same split, explicit per-state tint tokens. | opus | **Change to (c)** (R9): the split landed (`tokens.css:118-119`), the derive step never did. |
| Q13 | (a) `bundle.py` hand-copies the Shared tuples, parity test guards them. | (b) import from `page.py` now; (c) bundle-ships-CR later. | opus | **Change to (b)** (R7); (c) stays open (O6). |
| Q1-palette | Free-form `[data-palette]` blocks. | Keep, but declare required override families (opus); classic as a thin alias set (fable). | both | **Keep, tighten** (R9, O5). |

## 1. Problem: why new features drift off-theme

The page is one global stylesheet and one global script (`page.py` concatenates `app.css` + every
`ext_*.css`, `app.js` + every `ext_*.js`). Inside that one namespace there are two design systems:

| | Classic dashboard | Control Room (CR) |
|---|---|---|
| Tokens | flat bag: `--card --text --line --muted --amber --chipbg --st-*` (`app.css:1-2,15-17,83-84`) | scales: `--surface-* --text-* --line-* --state-*`, type/space/radius/motion (`ext_cr.css:38`, `:319`) |
| Theme switch | `html.light` class, dark by default (`app.js:setTheme`) | `.tracker-next.is-dark`, light by default (`ext_cr_boot.js:resolveTheme/applyTheme`) |
| Kept in sync by | `syncClassicTheme()` shim and hex values copied by hand (`--pin-blue`≈`--text-dusk`, `--st-*`≈`--state-*`) | |

A feature author has no single answer to "which colour do I use", so each one improvises:

- **Classic names leak into CR.** `.tracker-next` never redefines `--card/--line/--text/--raised/--amber/--chipbg`, so `.compose-card`, `.vtfindbar`, `.usage-mix`, `.ctx-*`, `.image-gallery*`, `.recovery-banner` and `.prompt-complete` render in the classic palette inside the CR. **Six of those seven are Shared widgets** (§7) — the leak is a module problem, not a CR problem.
- **Private palettes.** `--um0..3` (`app.css:3`) and `--insight-series-1..8` (`ext_zz_insights.css:2-3`). Spot check: `--um0..3` are byte-identical to `--insight-series-1..4` in both themes, so they merge losslessly. Both already keep separate light and dark ramps, which is right; nothing stops a 9th series inventing a hue.
- **Hand-kept tint families.** Every hue carries parallel tint tokens kept in step by hand: `--amber-bg/-deep/-line`, `--green-bg/-deep/-line`, `--red-bg/-line`, `--blue-deep/-line` (`app.css:1-2`), and CR's `--surface-s`/`--line-s` per state (`ext_cr.css:71,115,138`).
- **An undefined token.** `--accent` is used (`app.css`, `.unread-mark`) and defined nowhere; it always falls back.
- **Literal fallbacks.** `var(--x, #hex)` appears **194×** in `ext_cr_dialogs.css` and 74× in `ext_cr_boot.css`, **287** across all `web/*.css` (measured 2026-12-21 with `grep -cE 'var\(--[a-z0-9-]+, *#[0-9a-fA-F]'`; rev 3's "224" and "~320" were wrong, and the audit's "~30" undercounts). Each bakes a light-theme value into a rule.
- **No layer manager.** 47 literal `z-index` lines across `web/*.css` and Escape handled in 8 JS files (~40 sites); `ext_vt.js:1336` stops Escape bubbling on purpose so a terminal inside a modal keeps the key. Modal-on-modal order is whatever each call site hardcoded.
- **The terminal is themed apart.** `_xtermTheme()` (`ext_vt.js:1928`) reads only background, foreground and cursor from classic `--app/--text/--ring2`; the 16 ANSI colours are xterm's defaults in every theme.
- **No shared components.** ~8 chip/badge families, ~8 button families, 5 segmented controls, 2 modal hosts, 2 toasts, 3 card systems (`card`, `cr-tile`, `crd`), 5 DOM builders (`h()` in board.js:790 and dialogs.js:39, `el()` in detail.js:172, insights.js:7, models.js:5), and `title=` attributes standing in for tooltips. The gold pulse `@keyframes` is copied twice (named at `ext_cr_board.css:1618` and `ext_cr_detail.css:733`, bodies at `:1619-1621` and `:734-736`; the audit's "3×" is 2×).

### 1.1 New in revision 3: the views already lean on each other

Measured for the module split (identifier match of `app.js`'s top-level `function`/`var` names inside
`ext_cr*.js` + `ext_insights.js`, local re-definitions excluded; a heuristic, so a few hits such as `start` or
`base` are name collisions, but the order of magnitude holds):

| From → to | Scale | Examples (`file:line` of the definition) |
|---|---|---|
| CR → `app.js` | ~120 names, ~900 refs (board 218, boot 319, detail 253, dialogs 94, term 48) | `termSplit` (`app.js:178`), `setTheme` (`:391`), `toast` (`:2051`), `md`/`mdSafe`/`mermaidSvg`/`upgradeMermaidIn`, `openCostModal`, `contextSeriesHtml`, `renderImageGallery`, `openMsg`/`openDiff`/`openText`, `ico`, `esc`, `cur`, `EXT`, `poll`, `markSessionUnread` |
| Classic/Shared → CR | 7 call sites + 1 definition in 3 files (18 raw `CR.` tokens, guards and comments included) | `app.js:1670` → `CR.recoverStreams`, `app.js:1958` → `CR.detail.stale`, `app.js:3023` → `CR.openSession`, `ext_health.js:39-40` → `CR.openConfigSection`, `ext_vt.js:2621` → `CR.dialogs.modelUpdateNotice`, `ext_vt.js:3392` → `CR.dialogs.toast`; and `ext_vt.js:4204` **defines** `window.CR.recoverStreams` |
| CR → Classic DOM (rev 4) | the view switcher and the classic entry buttons, in CR code | `ext_cr_boot.js:228-240` `setUiMode` hides/shows `.app`, `footer.foot`, `#toasts` (`CLASSIC_SIBLINGS`); `:1269-1280` binds `#classicInsights` (→ `CR.openInsights`) and `#tryNext` (→ first-run) in the classic header |
| Shared overlays used by both | stated in code | `ext_cr_boot.js:221`: "#diffmodal/#msgmodal are NOT listed here: they're shared overlays"; `ext_cr_boot.css:163` re-tokens `#msgmodal` for CR |
| Shared ext files already | stated in code | `ext_compose.js:1` "Shared note composer for both terminal hosts"; `ext_models.js:3` (used by `ext_vt.js` and `ext_cr_dialogs.js`); `ext_cr_term.js` is a skin over `ext_vt.js`'s core |

```mermaid
flowchart LR
  subgraph CL["app.css + app.js — classic file, dark default"]
    A["--card --text --line --amber --st-*"]
    RT["runtime + shared widgets<br/>termSplit · md · toast · cur · EXT<br/>openCostModal · contextSeriesHtml"]
  end
  subgraph CRS["ext_cr*.css/js — light default"]
    B["--surface-* --text-* --line-* --state-*<br/>--surface-page = a gradient"]
    SW["setUiMode · entry-button wiring"]
  end
  HT["index.html — one file<br/>.app · #nextRoot · shared overlays"]
  B -- "CR uses ~120 app.js names<br/>~900 refs" --> RT
  RT -. "7 CR.* call sites<br/>+ ext_vt defines CR.recoverStreams" .-> B
  SW -- "hides .app · .foot · #toasts<br/>binds #classicInsights · #tryNext" --> HT
  H["hex copied by hand · syncClassicTheme()"] -.-> A
  H -.-> B
  F["287 var(--x, #hex) · 47 z-index · ~40 Esc"] --> CRS
  A -- "7 widgets leak classic names" --> CRS
```

## 2. The three modules

### 2.1 What each module holds

| Module | Holds | Files (existing names kept; **new** in bold) |
|---|---|---|
| **1 Shared** | Layer A *foundation*: tokens (palette → semantic → component), the mode + palette switch, the `ui-*` primitives with their variant maps, DOM helpers, the modal stack, the component contract, the ratchet test. Layer B *shared widgets*: every component one implementation of which renders in both views (markdown + mermaid, cost/usage modal, context sparkline, image gallery, note item, compose card, model picker, health + recovery banners, terminal split button, terminal core, the shared overlays). Layer C *runtime bridge*: the `app.js` globals both views read (`cur`, `EXT`, `poll`, `cachedJSON`), listed in a shrinking allowlist (§9 Q6) | **`web/tokens.css`**, **`web/ui.css`**, **`web/ui.js`**, **`web/shared.css`**, **`web/shared.js`**; existing `ext_compose.*`, `ext_models.*`, `ext_health.js`, `ext_zz_recovery.css`, `ext_vt.*` (core; its classic chrome is flagged, Q8); `index.html` as the **host file**, classified by region (below) |
| **2 Control Room** | Everything only `#nextRoot` renders: shell + top bar, board tiles, rail, triage, CR detail, CR dialogs (Config, help, agent map, lineage, login, capability), insights, CR terminal chrome, first-run | `ext_cr.css`, `ext_cr_boot.*`, `ext_cr_board.*`, `ext_cr_detail.*`, `ext_cr_dialogs.*`, `ext_cr_term.*`, `ext_insights.js`, `ext_zz_insights.css`, `ext_z_lineage.css`; the `#nextRoot` region of `index.html` |
| **3 Classic dashboard** | Everything only the `.app` tree renders: sidebar, session rows, header ring + chips, detail cards (`renderFor`), background drawer, search box, command runner, launch picker, classic terminal chrome (`.vt*`) | `app.css`, `app.js` (minus what Module 1 lifts out), `ext_launch.*`, `ext_run.*`; the `.app` and `footer.foot` regions of `index.html` |

**`index.html` is one file holding all three modules (rev 4, finding B1).** A file-level manifest cannot put it
in "exactly one module", so the manifest gives it a **region map** instead of a single owner: each top-level node
of the page shell, by id or class, is assigned to a module — `#nextRoot` → Control Room; `.app`, `footer.foot` →
Classic; `#recovery-banner`, `#diffmodal`, `#msgmodal`, `#toasts`, the first-paint script and the two view-entry
buttons' host slot → Shared host. The file itself is not split into fragments (that would add files and `page.py`
churn for no benefit). Where the region map lives — a host bucket inside Shared, or a fourth "host" bucket — is
§9 Q17; who owns the view switcher that toggles those regions is Q14.

### 2.2 Boundary rule — what makes a component Shared

A component belongs to **Shared** when any of these holds; otherwise it belongs to the one view that renders it.

1. **Rendered by both views from one implementation** (the compose card, the cost modal, `#msgmodal`).
2. **Called across views** — one view's code calls the other's builder (CR detail calling `contextSeriesHtml`
   from `app.js`). The builder moves to Shared; the call stays.
3. **The same concept styled twice**, once per view (chip vs `cr-orb-pip`, `.overlay/.modal` vs `.cr-dialog-*`,
   `toast()` vs `.cr-toast`). The *primitive* goes to Shared (`ui-chip`, `UI.modals`, `UI.toast`); each view keeps
   its call sites and deletes its own styling.
4. **A design-system fact**: a colour, a space/radius/type step, a layer, a focus ring, an icon. Always Shared.

A view-owned component **stays in its view module but consumes Shared**: it builds with `UI.h`, styles with
semantic tokens, and its own CSS holds layout only (contract §4.3). "View-owned" never means "may keep its own
palette".

### 2.3 Dependency rule

- **View modules depend on Shared; Shared depends on nothing but the browser.** Control Room never calls a
  Classic name and Classic never calls a `CR.*` name — **and neither reads, binds or toggles a DOM node in the
  other view's `index.html` region** (rev 4: the real coupling today is DOM, §1.1). The one sanctioned place
  that toggles both views' regions is the view switcher; its owner is Q14 (recommended: Shared host).
- **Cross-view navigation goes through Shared:** `UI.nav.open(target, args)` dispatches a `ui:navigate`
  event; the CR listens for `insights`, `config:<section>`, `session:<id>`; Classic listens for `session:<id>`
  when it is the active view. This replaces the 7 `CR.*` call sites, and the shared core's
  `CR.recoverStreams` definition becomes a Shared event the CR subscribes to (§9 Q5).
- **Shared layers depend downwards only:** widgets (B) use foundation (A); foundation never names a widget.
- **Enforced, not reviewed:** `tests/test_ui_modules.py` holds the module manifest (every `web/*` file → one
  module; `index.html` → a region map) and counts cross-module references per direction in two ways: the
  identifier match of §1.1, **and DOM-selector reads** (`getElementById`/`querySelector`/`closest` strings and
  class names that resolve to another module's `index.html` region). Each count may only go down; its baseline
  is measured from today's code, so the rule is true by construction while the migration runs.

### 2.4 File layout and load order

No directories: modules are a manifest in the test plus a name prefix (`ui*`/`tokens`/`shared*` = Shared
foundation and widgets, `ext_cr*`/`ext_insights`/`ext_z*_insights|lineage` = CR, `app.*`/`ext_launch`/`ext_run`
= Classic; the five shared `ext_*` files are listed by name in the manifest; `index.html` by region). Reason and
alternatives: §9 Q1.

`page.py:build_page()` load order (CSS, then JS; one concatenated `<style>` and one `<script>` as today):

1. `tokens.css` → `ui.css` → `shared.css` → `app.css` → every `ext_*.css` (sorted, unchanged)
2. `ui.js` → `shared.js` → `app.js` → every `ext_*.js` (sorted, unchanged)

Shared loads first so the cascade puts tokens under everything and `window.UI` exists when `app.js` runs.
Verified against the code: `build_page()` reads `app.css`/`app.js` and then the sorted `ext_*` names
(`page.py:16-21,32`). **There are two assembly paths, not one (rev 4):** `scripts/bundle.py:inlined_page()`
(`:54-59`) is an independent, hard-coded copy that inlines only `app.css`/`app.js` (no `ext_*`, no config-marker
substitution). S2 therefore edits both files by hand, and S1's self-check asserts that the two agree on the
Shared prefix list (`tokens.css`, `ui.*`, `shared.*` before `app.*`), so they cannot drift silently. Whether to
merge them into one seam is §9 Q13.

A **runtime-only variant** exists if `page.py` should not change: name the files `ext_00_tokens.css` /
`ext_00_ui.js`. It is not a fallback: they would sort first among `ext_*` but still load after `app.*`, so every
`app.js` call into `UI` would have to be made lazy — that is S4's work moved earlier, not avoided.

The module boundaries, what lives where, and the seams that still cross between the two views:

```mermaid
flowchart TB
  subgraph M1["Module 1 · Shared"]
    F["A Foundation<br/>tokens.css · ui.css · ui.js"]
    W["B Shared widgets<br/>shared.* · ext_compose · ext_models<br/>ext_health · ext_zz_recovery · ext_vt core"]
    BR["C Runtime bridge<br/>cur · EXT · poll · cachedJSON"]
    NAV["UI.nav · ui:navigate"]
    HOST["Host: index.html region map<br/>view switcher (Q14)"]
  end
  subgraph M2["Module 2 · Control Room"]
    CR["ext_cr* · ext_insights<br/>ext_z_lineage · ext_zz_insights"]
  end
  subgraph M3["Module 3 · Classic"]
    CL["app.css · app.js classic half<br/>ext_launch · ext_run · .vt chrome"]
  end
  W --> F
  CR --> W
  CL --> W
  CR --> NAV
  CL --> NAV
  HOST -- "shows one view" --> CR
  HOST -- "shows one view" --> CL
  CR -. "allowed while migrating" .-> BR
  CR -. "⚑ today: setUiMode toggles .app" .-> CL
  CL -. "⚑ today: 7 CR.* calls" .-> CR
```

The two dotted ⚑ arrows are the seams that exist today and must reach zero: the DOM toggling and entry-button
wiring move to the host (Q14), and the `CR.*` calls become `UI.nav` events (S4). The runtime bridge is the one
allowlisted cross-module dependency that may stay (Q6).

## 3. Challenges to the three-module decision

The user asked to be challenged where the design or the decision has a discrepancy. Each one below is evidenced;
the open question it raises is in §9.

| # | Discrepancy | Evidence | What this design does about it |
|---|---|---|---|
| C1 | "Classic dashboard components" is not a clean module today: `app.js` is also the shared runtime and the home of most shared widgets | §1.1: ~120 `app.js` names used by CR; `ext_cr_boot.css:163` and `ext_cr_boot.js:221` call `#msgmodal`/`#diffmodal` shared | Module 1 Layer B lifts the widgets into `shared.js` (step S4), Layer C names the runtime globals in an allowlist that only shrinks. Whether `app.js` is ever split physically is Q6 |
| C2 | The dependency runs both ways | 7 `CR.*` call sites in `app.js`, `ext_health.js`, `ext_vt.js`, plus `ext_vt.js:4204` defining `CR.recoverStreams` (rev 3 said "18 refs": that is the raw token count) | `UI.nav` seam and a Shared event for `recoverStreams` (step S4); Q5 |
| C3 | "Shared" means two different things — a design system (tokens, primitives) and shared *features* (markdown, cost modal, compose). They change at different rates and for different reasons | §7 assignments: 15 audit rows + 10 features are shared features, not primitives | One module, two layers with a one-way rule (widgets → foundation). Q2 asks whether the widgets deserve a fourth module |
| C4 | Folders are the obvious reading of "modularize", and the costliest | ~390 quoted filenames in `tests/` (measured 2026-12-21: 72× `"ext_vt.js"` in 12 files, 53× `"app.js"` in 33 files, 42× `"ext_cr_detail.js"` in 24 files, …; 436 counting `web/…` path forms), `page.py`'s flat `os.listdir` glob, `bundle.py` reads `app.*` by name | Manifest + prefix, five new files, no renames (Q1) |
| C5 | Config is a CR dialog, yet it configures both views; the classic dashboard has no settings surface except health Fix buttons that jump into the CR | `ext_cr_dialogs.js` Config sections; `ext_health.js:39-40` | Config stays in Module 2; features N/O/P/L-list are CR. Q12 asks whether classic should reach Config |
| C6 | The terminal straddles modules inside one 4,508-line file | `ext_vt.js` = transport + `_xtermTheme` (both views) + `.vt*` toolbar/find bar/modal (classic only); `ext_cr_term.js` header: "must not duplicate that subsystem's transport" | Core → Shared, `.vt*` chrome flagged Classic; split the file or not is Q8 |
| C7 | The standalone bundle silently ships a different app | `scripts/bundle.py:inlined_page()` reads only `app.css`/`app.js` | S2 adds the foundation to the bundle; Q13 asks what the bundle should contain |
| C8 | "Shared first, then the two views" is right for the foundation, but the old P5 converge (drop aliases, derive tints, pick the classic palette) can only run after both views stop reading aliases | design rev 2 §6 P5 | Shared gets a last step S7 that runs after M2 and M3 (§8) |
| C9 | Session rows are one concept in two renderers; the rule in §2.2(3) says "Shared", the risk says "leave them" | audit candidate #6, `app.js:1346/1464/1992` vs `ext_cr_board.js:1229/~1163/390` | Assigned per view and flagged; Q4 (rev 2's decision 4) decides |
| C10 (rev 4) | `index.html` is one file holding all three modules, so "every file in exactly one module" cannot hold for it | `#nextRoot`, `.app`, shared overlays all in `index.html`; review B1 | Region map in the manifest (§2.2); bucket shape is Q17 |
| C11 (rev 4) | The cross-view coupling that matters is DOM, in CR code, and an identifier counter cannot see it | `ext_cr_boot.js:228-240` (`setUiMode` toggles classic regions), `:1269-1280` (binds classic buttons); review M3 | Rule extended to DOM reads, S1 counts them; switcher ownership is Q14 |
| C12 (rev 4) | One semantic token has one value per mode, but the two views use different values until S7 | classic dark `--card:#0e121a` (`app.css:1`) vs CR dark `--surface-raised:#2A251F` (`ext_cr.css:322`); review M1 | Classic aliases keep literal values; a view-scoped hold for the classic view until S7; mechanism is Q18 |
| C13 (rev 4) | CR's page surface is a gradient, not a colour, so nothing can mix over it or measure contrast against it | `ext_cr.css:56` (light) and `:321` (dark) `--surface-page: linear-gradient(…)`; review M2 | Split into a flat `--surface-page` + `--surface-page-tex`, decided in Q2-tints before S1's floors are final |

## 4. Module 1 — Shared

### 4.1 Foundation: one token layer, mode separate from palette

Two layers, loaded before everything else (rev 4 drops rev 3's third, primitive `--p-*` layer: nothing but
`tokens.css` itself would have named it, and the contract forbids components from naming it, so it was a
naming layer with no consumer — review m3):

1. **Semantic tokens** (`web/tokens.css`) — the only place a hex literal may appear, and the names components
   use: one name with a light value and a dark value, written as hex directly in the light/dark pair, plus one
   override block per registered palette (`[data-palette]`, below). Seeded with today's exact values. Where a
   tint is a mix of one hue, it is derived with CSS `color-mix()` (a browser feature, not a dependency) instead
   of kept by hand; see "State tokens" below.
2. **Component tokens** (`web/ui.css`) — `--chip-h`, `--card-pad`, `--btn-h`, set on the primitive
   class from semantic tokens, with a density modifier (`[data-density="compact"]` for the CR board).

**Colour and texture are separate tokens (rev 4, review M2).** CR's `--surface-page` is a
`linear-gradient(…)` in both modes today (`ext_cr.css:56`, `:321`). A gradient is an image, not a colour:
`color-mix()` drops the whole declaration when one argument is a gradient, and a contrast ratio cannot be
computed against it. The proposal (Q2-tints, recommended option) is a flat `--surface-page` colour that every
mix and every contrast floor targets, plus `--surface-page-tex` holding the gradient, painted only where the page
background is (`ext_cr.css:438` today). Until Q2-tints is decided, S1 measures page contrast against the
gradient's darker stop in light mode and lighter stop in dark mode, the worse case.

#### Mode and palette are two switches

Today "theme" means one thing per view. The local orchestration app splits it in two (`theme-provider.tsx:69-94`,
`lib/themes.ts`), and the split fits here:

- **Mode** is light, dark or auto. `UI.theme.apply(mode)` (`auto` follows `prefers-color-scheme` and
  re-applies on its `change` event) sets `data-theme="light|dark"` on `<html>`, persists to
  `localStorage['tracker.theme']` (migrating the old `localStorage.theme` once) and, during migration, also
  sets `html.light` and `.is-dark` so old selectors keep matching. This deletes `syncClassicTheme()`. On first
  load it reads **both** persisted keys and keeps whichever the user set; `auto` applies only when neither exists
  (classic defaults dark and CR light, so a bare "auto" would re-colour one view for existing users — Q10).
- **Palette** is what the mode paints with. A palette is one block in `tokens.css`,
  `[data-palette="<id>"][data-theme="light|dark"] { --surface-page: …; … }`, plus one metadata entry in
  `UI.palettes` (`{id, name, modes: ['light','dark']}`) that the Config picker lists. The **stock palette
  has no block and no attribute**: `UI.palette.apply('tracker')` *removes* `data-palette`, so a user who chose
  nothing is on the stylesheet's own values and there is one source of truth. That is the local orchestration app's "stock
  palettes clear the inline vars" rule, adapted: the local orchestration app paints a non-stock palette as inline styles because
  it imports VS Code themes at runtime; ai-tracker has no import, so a CSS block is enough, and the contrast
  test can read every palette from one file.
- **The terminal rides the palette.** Each palette (stock included) defines `--term-bg --term-fg
  --term-cursor --term-selection` and `--term-ansi-0..15`; `_xtermTheme()` reads those instead of
  `--app/--text/--ring2`. The existing `TERM_THEME` config (`black|app`, served as `<html data-term-theme>`)
  keeps its meaning: `app` follows the active palette, `black` pins the terminal subtree to the stock dark
  values. Scope of the 16 ANSI colours is Q3.

A two-line inline script in `index.html` sets `data-theme` and `data-palette` before first paint. Both views
read the same attributes, so the mode switch stops being a per-view concern: classic's `#themebtn` and the CR's
theme segment both call `UI.theme.apply`.

#### Holding the classic look until S7 (rev 4, review M1)

Rev 3 said S2 adds aliases like `--card: var(--surface-raised)` and leaves classic pixel-identical. Both cannot be
true: classic-dark `--card` is `#0e121a` (`app.css:1`) and CR-dark `--surface-raised` is `#2A251F`
(`ext_cr.css:322`); light is `#fbf8f0` against `#FFFFFF`. One semantic name has one value per mode, so pointing a
classic name at it re-colours the classic view at S2 — which is the S7 convergence done early. The spot-check
adds a second point the review missed: the same shift returns at S5, when the shared widgets move onto semantic
tokens and start rendering CR values inside the classic view.

So until S7 the classic view needs its own values under the semantic names, scoped to the classic view, not to
`<html>` (a page-wide `[data-palette="classic"]` would re-colour the Control Room too, since both views live in
one document). The recommended mechanism (Q18, not decided here):

- `:root` classic aliases keep **literal classic hex** (`--card: #0e121a`), not `var(--surface-raised)`;
- `.tracker-next` re-points the classic names at the semantic ones (`--card: var(--surface-raised)`) — this
  is what fixes the seven leaking widgets inside the CR, and it changes only CR pixels;
- a **view-scoped block** keyed on a `data-view="classic|cr"` attribute that the view switcher sets on
  `<html>` gives the semantic names their classic values while the classic view is showing
  (`[data-view="classic"] { --surface-raised: #0e121a; … }`), so shared overlays outside `.app` (`#msgmodal`,
  `#diffmodal`, `#toasts`) follow the active view too. At S7 this block is either deleted (classic converges)
  or kept as the registered `classic` palette (Q1-palette).

#### Semantic token list

CR's names are canonical (they are the designed system); gaps are filled in the same pattern.

| Group | Tokens | Replaces (classic → canonical) |
|---|---|---|
| Surface | `--surface-page` (a flat colour, rev 4) `--surface-page-tex` (the gradient, painted only as the page background; Q2-tints) `--surface-raised` `--surface-top` `--surface-sunken` `--surface-overlay` (new) `--surface-inverse` `--surface-hover` (= `--fill-row-hover`) `--surface-selected` (new) | `--app`→page, `--side`→sunken, `--card`→raised, `--raised`→top, `--chipbg`→sunken, `--selbg`→selected, `--glow`→hover |
| Text | `--text-primary` `--text-secondary` `--text-muted` `--text-faint` (new) `--text-link` `--text-on-accent` (= `--text-on-action`) `--text-inverse` `--text-eyebrow` | `--text`→primary, `--head`→secondary, `--muted`→muted, `--dim`→faint |
| Line | `--line-subtle` `--line-default` `--line-strong` `--line-focus` (the one focus ring) | `--line2`→subtle, `--line`→default, `--line3`→strong, `--sel-line`→focus |
| State | per state *s* ∈ `working thinking awaiting wait done flagged failed idle pending`: one hue `--state-s`; tints `--surface-s`, `--line-s`; ink `--text-s` (explicit, contrast-tested) | `--st-awaiting`→`--state-awaiting`, `--st-landed`→`--state-done`, `--st-*-text`→`--text-*`, `--amber-bg`→`--surface-awaiting`, `--red-bg`→`--surface-failed`, `--green-bg`→`--surface-done` |
| Accent | `--accent` `--accent-strong` `--accent-surface` `--accent-dusk` (= `--text-dusk`) `--glow-agent` `--glow-working` | `--blue`/`--ring1`→accent, `--hl`→accent-surface, `--pin-blue`→accent-dusk; defines the missing `--accent` |
| Series (charts) | `--series-1..8` (separate light and dark ramps), `--series-other` (the 9th-and-later fold), `--series-seq-1..7` (one-hue ramp for ordered buckets; dark runs it the other way so "later" stays prominent), `--series-ink` (= `--series-1`, single-series charts) | `--um0..3`, `--insight-series-1..8`, `--ring2` |
| Flow (lanes) | `--flow-human` `--flow-1..5`: hue = identity of a lane or person, same hue in both modes | lineage graph colours (feature I) |
| Terminal | `--term-bg` `--term-fg` `--term-cursor` `--term-selection` `--term-ansi-0..15` | `_xtermTheme()` reads of `--app/--text/--ring2`, its `rgba(76,141,255,.35)` literal; `ext_run.js` SGR classes |
| Space | `--space-1..7` (4 8 12 16 24 32 48px), `--gap-row` `--gap-panel` `--gap-section`, `--space-page-x/-y` (CR's fluid clamps kept) | classic hardcoded paddings |
| Radius | one base `--radius` (CR's 8–10px clamp); `--radius-sm: calc(var(--radius) - 4px)`, `--radius-md: var(--radius)`, `--radius-lg: calc(var(--radius) + 4px)`, `--radius-none`, `--radius-pill` | classic 6/8/10/20px literals, `.insights-panel` 8px |
| Font | `--font-sans` (Source Sans 3) `--font-mono` (JetBrains Mono) `--font-serif`; `--fs-xs` `--fs-sm` `--fs-body` `--fs-row` `--fs-h2` `--fs-title` (clamps of CR's `-min/-max`), `--lh-*`, `--fw-*` | font pair declared twice |
| Shadow | `--shadow-raised` `--shadow-overlay` `--shadow-popover` (new) `--scrim` | `0 6px 24px #0005` (`ext_cr_board.css:244`), `var(--scrim, rgba(...))` |
| Motion | `--motion-fast` (120ms) `--motion-base` (200ms) `--motion-pulse-duration` (2.4s) `--ease-standard`; one `@keyframes ui-pulse` (dots) and one loader set (working glyphs) | `cr-board-pulse`, `crd-pulse`, `pulseDot`, `pulseAmber` |
| Layer | `--z-base` `--z-popover` `--z-modal` (stack base; each layer adds its index) `--z-toast` `--z-tooltip` | 47 literal `z-index` values |

**State tokens: one hue, derived tints.** Each state declares one hue; its tints are mixes of it:
`--surface-s: color-mix(in srgb, var(--state-s) 12%, var(--surface-page))` and
`--line-s: color-mix(in srgb, var(--state-s) 40%, var(--surface-page))`, where `--surface-page` is the flat colour
(the gradient lives in `--surface-page-tex`; a mix over a gradient is invalid CSS and drops the declaration). A new state (`--state-wait`, the local orchestration app's
"waiting on a person — reviewer or CI", deliberately not warning or failure) is one line. **Ink stays
explicit**: `--text-s` and `--text-on-accent` are hand-tuned values, because mixing a hue toward white or
black does not guarantee contrast; the ratchet test holds them to the floor. Today's tints are opaque hand-picked
hexes (`--surface-awaiting: #FDF0E4`), so deriving them changes pixels; S2 seeds the explicit values and the
switch to derived tints is Q2-tints (decided in S7).

**Aliases.** Each classic name stays during migration as one line. On `:root` it keeps its **literal classic
value** (`--card: #0e121a`, light `#fbf8f0`), so the classic view does not move. Inside `.tracker-next` it is
re-pointed at the semantic token (`--card: var(--surface-raised)`) — that second copy is what makes a
classic-named widget take the CR palette inside the CR. Aliases are deleted in S7 (rev 4; the rev 3 text pointed
the `:root` copy at the semantic token too, which re-coloured classic at S2 — review M1, mechanism in Q18).

```mermaid
flowchart TB
  S["Semantic tokens · tokens.css · the only hex<br/>surface · text · line · state · series · flow"]
  M["Mode: UI.theme.apply(auto|light|dark)<br/>data-theme on html"] --> S
  R["Palette registry<br/>stock = no attribute · [data-palette] blocks"] --> S
  V["Classic hold until S7 (Q18)<br/>[data-view=classic] block"] -.-> S
  PG["--surface-page flat colour"] --> DT["Derived tints<br/>color-mix of one --state-s over it"]
  TX["--surface-page-tex gradient<br/>page background only"]
  S --> PG
  S --> TX
  S --> TT["--term-* → _xtermTheme()"]
  S --> C["Component tokens<br/>ui.css · [data-density]"]
  DT --> C
  C --> PR["ui-* primitives · ui.js<br/>variant maps + UI.cx"]
  PR --> W["Shared widgets · Control Room · Classic"]
  A["classic aliases: literal hex on :root<br/>var() inside .tracker-next"] -. "removed in S7" .-> W
```

How one state reaches the screen, and what the test checks:

```mermaid
flowchart LR
  P["--surface-page<br/>flat colour (not the gradient)"]
  H["--state-awaiting<br/>one hue per mode"] --> SF["--surface-awaiting<br/>color-mix 12% over page"]
  H --> LN["--line-awaiting<br/>color-mix 40% over page"]
  P --> SF
  P --> LN
  H --> DOT["ui-dot · ui-loader<br/>solid hue"]
  TX["--text-awaiting<br/>explicit, hand-tuned"] --> CH["ui-chip[data-state=awaiting]"]
  SF --> CH
  LN --> CH
  W["--state-wait (new)<br/>one line"] -.-> H
  T["S1 contrast floors<br/>flat sRGB only"] -- "text on surface ≥ 4.5:1" --> CH
  T -- "dot vs page ≥ 3:1" --> DOT
```

### 4.2 Foundation: the `ui-*` primitives

All builders live in `ui.js` on `window.UI`; all styles in `ui.css`. Class prefix `ui-` because `.chip`,
`.card` and `.modal` already exist in classic and must not be restyled by accident mid-migration.
Builders take server-provided state names and labels; they never derive a threshold (convention rule 5).

**Only concepts that meet §2.2 become Shared primitives (rev 4, review m4).** A concept that one view uses
today stays in that view's module, built with `UI.h`/`UI.cx` and styled with semantic tokens, and is lifted into
`ui.js` the day a second view consumes it. Five rows below are therefore marked *view-local first*: toggle (CR
only today; it joins Shared in S5 if feature J's pause toggle lands in the shared note item, Q11), table and
config row (CR only), key-value rows (Classic only), empty state (Classic `.empty`; CR's empties are ad hoc).
The contract and the ratchet apply to them all the same, whichever module owns the file.

**Variant maps with named defaults** (the local orchestration app's `cva` shape, `components/ui/button.tsx`, translated to
vanilla). Each builder owns a plain object, e.g.
`UI.button.variants = {kind: {solid, outline, ghost, icon, danger}, size: {sm, md}}` with
`UI.button.defaults = {kind: 'outline', size: 'md'}`. `UI.variants(name, opts)` validates the options against
the map, fills the defaults, and returns the `data-*` attributes; an unknown key falls back to the default
and logs once. So `UI.button('Save')` is correct with no options, variation is a key in a map rather than a
new class, and the self-check can assert that every key in every map has a `[data-kind="…"]` rule in
`ui.css`. `UI.cx(...parts)` joins truthy class names and drops duplicates (the local orchestration app's `cn()` without
tailwind-merge, which only exists to reconcile Tailwind utilities).

| Primitive | Builder signature | CSS contract | Replaces |
|---|---|---|---|
| DOM helpers | `UI.h(tag, attrs, ...children) → Element`, `UI.esc(s) → string`, `UI.cx(...parts) → string`, `UI.variants(name, opts) → attrs` | — | `h()` board.js:790, dialogs.js:39; `el()` detail.js:172, insights.js:7, models.js:5; `esc()` board.js:582, detail.js:89, app.js:395 |
| Card | `UI.card({title, meta, actions, body, kind, density}) → Element` | `.ui-card[data-kind=panel\|tile\|floating\|section][data-density]` › `.ui-card__head` `__body` `__foot` | `.card` `.cr-tile` `.crd-panel` `.cr-seccard` `.insights-panel` `.compose-card` |
| Badge (status, not interactive) | `UI.chip(text, {kind: 'badge', tone, state, icon, title}) → Element` | `.ui-chip[data-kind=badge][data-tone=state\|agent\|model\|count\|meta\|scope\|unread][data-state]` | `.wrapchip` `.agentbadge` `.statusbadge` `.livebadge` `.activebadge` `.cr-model-chip` `.crd-statchip-arts` `.crd-pill-state` `.cr-term-pill` `.mixchip` `.crd-note-chip` `.unread-mark` |
| Filter chip (toggles) | `UI.chip(text, {kind: 'filter', pressed, onClick}) → Element` | `.ui-chip[data-kind=filter][aria-pressed]` | `.chip` filter rows, insights filters |
| Status dot | `UI.dot(state, {pulse}) → Element` | `.ui-dot[data-state][data-pulse]` (one `ui-pulse`) | `.dot` `.cr-orb-pip` `.cr-rail-dot` `.tn-dot` |
| Loader | `UI.loader(kind, {state, static}) → Element` | `.ui-loader[data-kind=line\|ring][data-state][data-static]`; `data-static` holds the pose and stops the motion | the duplicated gold-pulse working glyphs |
| Button | `UI.button(label, {kind, size, icon, pressed, onClick}) → Element` | `.ui-btn[data-kind=solid\|outline\|ghost\|icon\|danger][data-size=sm\|md]`; an svg inside is locked to the icon size | `.srchbtn` `.flagbtn` `.mbtn` `.mdbtn` `.cr-btn` `.cr-icon-btn` `.crd-btn` `.crd-iconbtn` `.cr-term-btn--*` |
| Icon | `UI.icon(name, {size}) → Element` | `.ui-icon[data-size]` (inline svg) | wraps today's `ico()`/`_icoHTML()` (`app.js:91-96`) and `ext_cr_board.js:icon()` (806); one registry for both views |
| Tooltip | `UI.tooltip(el, text, {placement, delay}) → void` | `.ui-tooltip[data-state=open\|closed]`, one host, shown on hover and keyboard focus | `title=` attributes (65 lines in `app.js` alone), ad-hoc hover cards |
| Segmented / tabs | `UI.seg(items, {value, onChange, size, role: 'tabs'\|'toggle'}) → Element` | `.ui-seg` › `.ui-seg__item[aria-pressed\|aria-selected]`; roving tabindex, arrow keys | `.bgtab` `.cr-seg-btn` `.cr-theme-seg` `.crd-seg` `.cr-term-seg`, insights range buttons |
| Toggle *(view-local first: CR)* | `UI.toggle({checked, label, onChange}) → Element` | `.ui-toggle` › `.ui-toggle__knob` | `.cr-toggle` |
| Input | `UI.input({kind, value, placeholder, onInput}) → Element` | `.ui-input[data-kind=text\|search\|area]` | `.searchbox` `.cr-topsearch-input` `.compose-input` `.runinput` `.cr-cfg-textfield-wide` `#noteinput` |
| Modal stack | `UI.modals.open({title, body, actions, size, onClose}) → {el, close, raise}`, `UI.modals.front()` | `.ui-scrim` + `.ui-modal[data-size=sm\|md\|lg\|media]` per layer, `z-index: calc(var(--z-modal) + index)`; front = last opened; a scrim click raises the covered modal or closes the front; Escape closes the front unless focus is in a terminal; focus trap, focus restore, scroll lock, `aria-modal` | `.overlay/.modal/.mh/.mb`, `.cr-scrim/.cr-dialog-*`, `.cr-popout`, `.image-lightbox`, `.vtmodal`, `#msgmodal` token clone, mobile `.scrim`, the ~40 per-file Escape handlers |
| Popover | `UI.popover(anchor, content, {placement}) → {el, close}` | `.ui-popover` (above modals: `--z-popover`) | `.cr-topsearch-pop`, `.prompt-complete`, launch menus |
| Toast | `UI.toast(msg, {sub, kind, action, ms}) → void` | `.ui-toasts` › `.ui-toast[data-kind]` | `toast()` app.js:2051, `toast()` dialogs.js:273, `.cr-toast` |
| Banner | `UI.banner({kind, text, actions, dismissible}) → Element` | `.ui-banner[data-kind=info\|warn\|error\|recovery]` | `.recovery-banner` `.setup-health` `.setup-health-neutral`, CR term notices |
| Empty state *(view-local first: Classic)* | `UI.empty({title, hint, action}) → Element` | `.ui-empty` | `.empty`, `.cr-topsearch-empty`, insights empty panels, first-run fragments |
| Meter / sparkline | `UI.meter(value, {max, kind: bar\|ring\|stack, parts, state})`, `UI.spark(series, {kind: line\|bars})` | `.ui-meter[data-kind][data-state]`; a stack takes `parts: [{label, value, kind: 'cached'\|'fresh'}]` (cached = the hue mixed 40% toward the track, fresh = solid); a stopped row drains to `--text-muted`. `.ui-spark` colours from `--series-*`, never more than 8 + `--series-other` | `.ring` `.ctxpeak-bar` `.usage-mix-bar` `.cr-usage-bar` `.crd-spine-bar` `.cr-triage-hist` `.ctx-series` |
| Table / KV *(view-local first: table CR, KV Classic)* | `UI.table(cols, rows, {dense})`, `UI.kv(pairs)` | `.ui-table[data-density]`, `.ui-kv` | `.cr-state-table`, insights tables, `.ovrow/.ovk/.ovv` |
| Config row *(view-local first: CR)* | `UI.row({label, hint, control, status})` | `.ui-row` | `cfgRow()` dialogs.js and its `.cr-cfg-*` variants |
| Copy button | `UI.copy(text, {html, label})` → a `ui-btn[icon]` | writes `text/plain` (and `text/html` when given), flashes "copied", swallows a refused clipboard | `.codecopy`, ad-hoc copy buttons (feature O) |
| Theme / palette | `UI.theme.apply(mode)`, `UI.theme.current()`, `UI.palette.apply(id)`, `UI.palettes` | `[data-theme]`, `[data-palette]` | `setTheme()` app.js:391, `resolveTheme/applyTheme/syncClassicTheme` (ext_cr_boot.js), `applyTermTheme()` app.js:376 |
| Navigation seam (new, rev 3) | `UI.nav.open(target, args)`, `UI.nav.on(target, fn)`, `UI.nav.emit(event)` | — (a `ui:navigate` CustomEvent on `document`) | the 7 call sites (`CR.openSession`, `CR.openConfigSection`, `CR.recoverStreams`, `CR.detail.stale`, `CR.dialogs.toast` → `UI.toast`, `CR.dialogs.modelUpdateNotice`) and the shared core's `CR.recoverStreams` definition (`ext_vt.js:4204`), which becomes an emitted event the CR subscribes to |

```mermaid
flowchart LR
  O1["chip · wrapchip · agentbadge · statusbadge<br/>livebadge · cr-model-chip · mixchip"] --> N1["ui-chip<br/>badge | filter"]
  O2["dot · cr-orb-pip · cr-rail-dot · tn-dot"] --> N2["ui-dot · ui-loader"]
  O3["srchbtn · mbtn · cr-btn · cr-icon-btn<br/>crd-btn · cr-term-btn--*"] --> N3["ui-btn"]
  O4["bgtab · cr-seg-btn · cr-theme-seg<br/>crd-seg · cr-term-seg"] --> N4["ui-seg"]
  O5["overlay/modal · cr-dialog-* · cr-popout<br/>image-lightbox · vtmodal · ~40 Esc handlers"] --> N5["UI.modals stack"]
  O6["card · cr-tile · crd-panel · cr-seccard<br/>insights-panel · compose-card"] --> N6["ui-card"]
  O7["title= attrs · ico() · icon() · CR.open*"] --> N7["UI.tooltip · UI.icon · UI.nav"]
```

### 4.3 Foundation: the component contract (on-theme by default, in every module)

A new feature, in any module, is done only when:

1. **It composes `ui-*` primitives.** It adds a new primitive only when none fits. A concept both views use goes to `ui.js`/`ui.css` (Module 1), with a variant map and named defaults; a concept only one view uses stays in that view's file, on semantic tokens and `UI.h`, until a second view needs it (rev 4).
2. **It writes no colour.** No hex, `rgb()`, named colour or `var(--x, #hex)` outside `tokens.css`. Status uses `--state-*` via `data-state`.
3. **It uses semantic names only** — never a classic alias, never a raw hex (rev 4: the `--p-*` primitive layer is gone; the hex lives in the semantic pairs).
4. **Variation is a key in the primitive's variant map** (`data-kind`, `data-state`, `data-size`, `data-density`), not a new class.
5. **Its own CSS file holds layout only** (grid, placement), under its own prefix, using `--space-*`, `--radius-*`, `--fs-*`, and no `z-index` literal (layers come from `--z-*` and `UI.modals`).
6. **It builds DOM with `UI.h`**, joins classes with `UI.cx` and escapes with `UI.esc`.
7. **It renders in every mode and palette** because it reads semantic tokens; it never checks the theme in JS.
8. **A new light/dark pair** goes into `tokens.css` as one semantic token with two values, never as a file-local `:root` block. A new tint is a `color-mix()` of an existing hue where possible.
9. **Every interactive element gets the shared focus ring** (`:focus-visible` → 2px `--line-focus`, 1px offset), from `ui.css`, never restyled per widget.
10. **Charts use at most 8 categorical series**, in fixed slot order; the 9th and later fold into "Other" (`--series-other`), never a new hue. Ordered buckets use `--series-seq-*`; a single-series chart uses `--series-ink`.
11. **Hover help is `UI.tooltip`**, not `title=`; a dialog is a `UI.modals` layer, never its own Escape listener.
12. **(rev 3) It lives in exactly one module and names nothing from the other view module.** A component both views render goes to Module 1 Layer B; a jump to the other view is `UI.nav.open`, never `CR.*` or a classic global. It never reads, binds or toggles a DOM node in the other view's `index.html` region (rev 4). A new file, or a new top-level region of `index.html`, is added to the manifest in `tests/test_ui_modules.py` in the same commit.

The ratchet test enforces 2, 3, 5 (z-index), 8, 12 and the contrast floors mechanically; the self-check
enforces 4 (every variant key has a CSS rule); review enforces the rest.

### 4.4 Shared widgets (Layer B) and runtime bridge (Layer C)

| Shared widget | Today | Target home |
|---|---|---|
| Markdown + mermaid (`md/mdSafe/mdBlock`, `mermaidSvg/renderMermaid/upgradeMermaidIn`) | `app.js:398+, 573, 1240, 1263`; CR re-scopes `.cr`, `.cr-rendered-md` | `shared.js`/`shared.css`; CR re-scopes deleted |
| Cost modal + token mix (F) | `app.js:usageMixHtml/openCostModal` (2914/2931), called from `ext_cr_detail.js:1855` | `shared.js`, on `UI.modals` + `UI.meter[stack]` |
| Context sparkline + agent peaks (G) | `app.js:contextSeriesHtml/contextPeakHtml` (2874/2884), called from CR detail and `ext_vt.js` | `shared.js`, on `UI.spark`/`UI.meter` |
| Image gallery + lightbox (H) | `app.js:renderImageGallery/openImageLightbox` (2367/2392), called from CR detail | `shared.js`, on `ui-card[section]` + `UI.modals[size=media]` |
| Note item + scope/expiry (J, K) | classic `renderNotes` (`app.js:3437-3523`) and CR `renderPlan` (`ext_cr_detail.js:3042`) — two renderers | one `UI`-built note item in `shared.js`; each view keeps its composer (Q11) |
| `!!` prompt completion (L) | `app.js:attachPromptComplete` (3367) + global `focusin` hook (3419); used by `ext_compose.js` and CR inputs | `shared.js`, on `UI.popover` |
| Unread state (E) | `app.js:scheduleSeen/markSessionUnread` (1755/1766), used by CR board/term and `ext_vt.js` | `shared.js`; marker = `ui-chip[tone=unread]` |
| Terminal split button | `app.js:termSplit` (178), used by CR board/detail/term and `ext_launch.js` | `shared.js`, on `ui-btn` + `UI.popover` |
| Model chip | `app.js:modelChip` (1441) and `ext_cr_board.js:modelChip` (781) | one builder in `shared.js` → `ui-chip[tone=model]` |
| Toast, icon | `app.js:toast` (2051), `ico()` (91-96) | `UI.toast`, `UI.icon` (foundation); old names become one-line wrappers, then go |
| Shared overlays `#diffmodal`, `#msgmodal` (`openDiff/openMsg/openText`) | `index.html` + `app.js`; CR clones tokens in `ext_cr_boot.css:163-303` | `UI.modals` layers; token clone deleted |
| Compose card (M) | `ext_compose.*` (already shared) | stays; `ui-card[floating]` |
| Model picker | `ext_models.*` (already shared) | stays; `ui-chip`, `UI.h` replaces its `el()` |
| Setup-health banner (C), recovery banner (D) | `ext_health.js` + `app.css:730-734`; `ext_zz_recovery.css` + `index.html` | stay; `ui-banner`; Fix buttons call `UI.nav.open('config:…')` |
| Terminal core | `ext_vt.js` transport + `_xtermTheme` (1928) | stays; reads `--term-*` (Q3, Q8) |

**Runtime bridge (Layer C)** — not UI components, but the reason CR still names `app.js`: `cur`, `EXT`,
`poll`, `lastData`, `cachedJSON`, `sessions`, `flags`, `uiState`, `trackerReadOnly`, `LIVE`. They are listed in the
test's allowlist with today's reference counts; Module 1's steps only move the *widgets*. Whether the runtime is
lifted out of `app.js` is Q6. One back-edge is not a global but a definition: the shared terminal core assigns
`window.CR.recoverStreams` (`ext_vt.js:4204`) and `app.js:1670` calls it, so a shared file writes into the CR
namespace. S4 turns it into a `UI.nav` event the CR subscribes to; it is not allowlisted.

## 5. Module 2 — Control Room

Owns: `ext_cr.css` (its token block becomes the seed of `tokens.css` in S2, then shrinks to CR layout), shell +
top bar + ⌘K search (A), board tiles, rail and triage, CR detail (`crd-*`), CR dialogs and Config (including
N, O, P and the Quick prompts list of L), insights (B), lineage (I), agent map, first-run, CR terminal chrome
(`ext_cr_term.*`). Internal inconsistency to remove while here: two prefixes inside one view (`cr-*` and
`crd-*`, audit §3.4) collapse because both become `ui-*` consumers; CR keeps `cr-` only for layout classes.
Biggest debt: the 194 + 74 `var(--x, #hex)` fallbacks in `ext_cr_dialogs.css` / `ext_cr_boot.css` (287 across
all CSS). It also hands its view-switcher and classic entry-button wiring (`setUiMode`, `wireEntryButton`) to the
host if Q14 says so (recommended).

## 6. Module 3 — Classic dashboard

Owns: `app.css` (minus its token blocks, which move to `tokens.css` in S2), the classic half of `app.js`
(`renderSide`, `sessionRow`, `renderFor`, header ring + chips, background drawer, flags UI, search box),
`ext_launch.*`, `ext_run.*` (its SGR classes consume `--term-ansi-*`), and the classic terminal chrome in
`ext_vt.*` (`.vtfull`, `.vtpane`, `.vttoolbar`, `.vtfindbar`, `.vtmodal`; flagged, Q8). Biggest debt: no
radius/space scale and bespoke per-spot buttons; the visible risk is the palette shift in S7 (Q1-palette).

## 7. Assignment table

Every inventory row of the audit (§2.1–§2.11, 67 rows; rows 12 and 13 name both views, so each is split per
view → 69), every refinements feature (A–P, 16), and six cross-cutting items: 91 assignments, each to exactly one
module. **Owner** is the module that owns the component after migration; **Target** says whether its styling is
deleted in favour of a Shared primitive ("→ ui-x"), moved into Shared, or kept and made to consume Shared.
⚑ = ambiguous; the open question that settles it is named. **Rev 4:** where a Target names `ui-kv`, `ui-table`,
`ui-row`, `ui-toggle` or `ui-empty`, read it as the owning view's local builder of that shape (§4.2), lifted to
Shared only when a second view consumes it; the owner column is unchanged. `index.html` rows name a region of the
host file, not the whole file (§2.2).

### 7.1 Audit inventory (69)

| # | Component (audit §) | Today: files / selectors | Owner | Target |
|---|---|---|---|---|
| 1 | App frame (2.1) | `index.html` region `.app` (+ `footer.foot`) | Classic | stay; layout on tokens |
| 2 | Sidebar + header | `.side .sidehead .sidetop .sidetop2` | Classic | stay; tokens |
| 3 | Sidebar footer | `.sidefoot #hostlbl` | Classic | stay; tokens |
| 4 | CR shell + top bar | `ext_cr_board.js:buildShell` (855), `.cr-app .cr-view .cr-topbar` | CR | stay; tokens |
| 5 | Body columns | `.body .statecol .actcol .band` | Classic | stay; `--space-*` |
| 6 | Background-work drawer | `app.js:openBgDrawer` (1783), `.bgdrawer .bgtab .bggrid` | Classic | stay; `.bgtab` → ui-seg |
| 7 | Mobile scrim | `.scrim` (C) / `.cr-scrim .cr-backdrop` (CR) | Shared | → `.ui-scrim` (UI.modals) |
| 8 | Footer | `.foot` | Classic | stay; tokens |
| 9 | Session row (classic) (2.2) | `app.js:sessionRow/renderSide` (1464/1346), `.sitem .srow1 .shline .smeta` | Classic ⚑ Q4 | stay; consume ui-dot/ui-chip; unify only if Q4 |
| 10 | Session row (CR rail) | `ext_cr_board.js:railRow/renderSessionRows` (~1163/1229), `.cr-rail-row .cr-rail-dot` | CR ⚑ Q4 | same |
| 11 | Section band | `.secband` | Classic | stay; tokens |
| 12a | Agent group (classic) | `.agrp .agrphdr .agrpkids` | Classic ⚑ Q4 | follows row 9 |
| 12b | Agent group (CR) | `.cr-rail-agentrow` | CR ⚑ Q4 | follows row 10 |
| 13a | Pin / rename (classic) | `app.js:togglePin/renameSession`, `.pin .ren` | Classic | → ui-btn[icon] |
| 13b | Pin / rename / remove (CR) | `.cr-rail-pin/-rename/-remove` | CR | → ui-btn[icon] |
| 14 | Detail card (2.3) | `app.js:renderFor` (1992), `.card .cbody .ovrow .ovk .ovv` | Classic | shell → ui-card[panel], rows → ui-kv |
| 15 | Board tile | `ext_cr_board.js:boardTiles` (390), `.cr-tile*` | CR | → ui-card[tile][density=compact] |
| 16 | Detail section | `ext_cr_detail.js:Detail.mount` (1588), `.crd .crd-panel .crd-columns .crd-spine` | CR | → ui-card[panel] |
| 17 | Config section card | `.cr-seccard` | CR | → ui-card[section] |
| 18 | Insights panel | `.insights-panel .insights-page` | CR | → ui-card[panel] |
| 19 | Generic chip (2.4) | `.chip .wrapchip` | Classic | → ui-chip filter/badge |
| 20 | Agent badge | `.agentbadge` | Classic | → ui-chip[tone=agent] |
| 21 | State badge | `.statusbadge` | Classic | → ui-chip[tone=state] |
| 22 | Live count pill | `.livebadge .activebadge` | Classic | → ui-chip[tone=count] |
| 23 | Status dot | `.dot`, `pulseDot/pulseAmber` | Classic | → ui-dot |
| 24 | Model chip | `app.js:modelChip` (1441) + `ext_cr_board.js:modelChip` (781), `.cr-model-chip` | Shared | move: one builder → ui-chip[tone=model] |
| 25 | CR state pip | `ext_cr_board.js:glyph` (837), `.cr-orb-pip` | CR | → ui-dot |
| 26 | CR detail stat chip | `.crd-statchip-arts .crd-pill-state` | CR | → ui-chip |
| 27 | CR term pill | `.cr-term-pill(--model/--effort/--login)` | CR | → ui-chip |
| 28 | Model picker chip | `ext_models.js`, `.mixchip` | Shared | stay in `ext_models`; → ui-chip |
| 29 | Header icon buttons (2.5) | `.srchbtn .flagbtn .tn-entry` | Classic | → ui-btn[icon] |
| 30 | Modal nav/copy buttons | `.mbtn .mdbtn .mpos .mnav` | Classic | → ui-btn |
| 31 | CR icon button | `.cr-icon-btn` | CR | → ui-btn[icon] |
| 32 | CR button | `.cr-btn` | CR | → ui-btn |
| 33 | CR segmented (5×) | `.cr-seg-btn .cr-theme-seg .crd-seg .cr-term-seg .cr-triage-cell` | CR | → ui-seg |
| 34 | CR detail button | `.crd-btn .crd-iconbtn` | CR | → ui-btn |
| 35 | CR term button | `.cr-term-btn--solid/--outline/--ghost` | CR | → ui-btn |
| 36 | Toggle switch | `.cr-toggle .cr-toggle-knob` | CR | → ui-toggle |
| 37 | Modal host + shared overlays (2.6) | `.overlay .modal .mh .mb`, `#diffmodal`, `#msgmodal` ("shared overlays", `ext_cr_boot.js:221`) | Shared | → UI.modals; delete `#msgmodal` token clone |
| 38 | CR dialog host | `ext_cr_dialogs.js`, `.cr-scrim .cr-dialog-* .cr-popout` | CR | contents stay; host → UI.modals |
| 39 | Toast | `app.js:toast` (2051), `.toasts` | Shared | → UI.toast |
| 40 | CR toast | `ext_cr_dialogs.js:toast` (273), `.cr-toast` | CR | call sites → UI.toast; class deleted |
| 41 | Recovery banner | `index.html #recovery-banner`, `ext_zz_recovery.css` | Shared | → ui-banner[recovery] |
| 42 | Search box (2.7) | `.searchbox` | Classic | → ui-input[search] |
| 43 | CR top search | `.cr-topsearch*` | CR | → ui-input + ui-popover (feature A) |
| 44 | Detail search card | `#dsearchcard .searchbox.dsearch` | Classic | → ui-card + ui-input |
| 45 | Command-runner input | `ext_run.js`, `.runinput .runbar .runout` | Classic | → ui-input |
| 46 | Config text field | `ext_cr_dialogs.js:cfgRow`, `.cr-cfg-textfield-wide .cr-cfg-status` | CR | → ui-row + ui-input |
| 47 | Compose note | `ext_compose.*`, `.compose-*` | Shared | stay in `ext_compose`; → ui-card[floating] |
| 48 | Progress ring (2.8) | `.ring .ringctr .ringpct .ringsub` | Classic | → ui-meter[ring] |
| 49 | Context meter + sparkline | `app.js:contextSeriesHtml/contextPeakHtml`, `.ctxpeak* .ctx-*` | Shared | move to `shared.js`; → ui-spark/ui-meter |
| 50 | Usage mix bar | `app.js:usageMixHtml`, `.usage-mix*`, `--um0..3` | Shared | move; → ui-meter[stack], `--series-*` |
| 51 | CR usage bar | `.cr-usage-bar .cr-usage-fill` | CR | → ui-meter[bar] |
| 52 | CR spine / timeline bars | `.crd-spine-bar .crd-timeline-filters` | CR | → ui-meter, filters → ui-chip[filter] |
| 53 | Triage histogram | `ext_cr_board.js:triageCounts/activityHistogram` (447/466) | CR | → ui-spark[bars] |
| 54 | ANSI SGR colours | `ext_run.js:sgrClass`, `.runout .a30…a107` | Classic ⚑ Q3 | consume `--term-ansi-*` if Q3 puts ANSI in the palette |
| 55 | Terminal (2.9) | `ext_vt.js` core + `.vtfull .vtpane .vttoolbar .vtctxbar .vtmodal` chrome | Shared ⚑ Q8 | core stays Shared; `.vt*` chrome is Classic-only |
| 56 | Terminal split button | `app.js:termSplit` (178), `.tsplit` | Shared | move to `shared.js` |
| 57 | CR terminal pane | `ext_cr_term.js:mount`, `.cr-term-*` | CR | → ui-* primitives |
| 58 | Launch / attach picker | `ext_launch.*`, `.extlaunchbtn .cwdmodal .cwditem` | Classic | → UI.modals + ui-btn |
| 59 | Markdown renderer (2.10) | `app.js:md/mdSafe/mdBlock`, `.md .mdh .mdpre`; re-scoped in `.cr`, `.cr-rendered-md` | Shared | move to `shared.js/.css`; delete re-scopes |
| 60 | Mermaid diagrams | `app.js:mermaidSvg/renderMermaid/upgradeMermaidIn`, `.mmd .mmdsvg` | Shared | move |
| 61 | Code-copy button | `.codecopy` (styled in `ext_cr_boot.css`, used by `app.js`, CR detail, `ext_models`) | Shared | → UI.copy |
| 62 | Empty state (2.11) | `.empty` | Classic | Classic-local empty builder on tokens; lifted to `ui-empty` only if the CR adopts it for its ad-hoc empties |
| 63 | First-run | `ext_cr_boot.js`, `.cr-firstrun*`; opened from classic `#tryNext` | CR ⚑ Q14 | stay; entry via `UI.nav` |
| 64 | Session lineage | `.cr-lineage-*` | CR | ui-chip + `--flow-*` (feature I) |
| 65 | Agent map | `.cr-amap*` | CR | ui-dot + tokens |
| 66 | State table / diff | `.cr-state-table .cr-diffline*` | CR | CR-local table builder on tokens |
| 67 | Icons | `app.js:ico/applyIconStyle` (91/357) + `ext_cr_board.js:icon` (806), sprite `#i-*` | Shared | → UI.icon |

### 7.2 The 16 tracker-refinements features

| # | Feature | Owner | Moves onto | Tokens it drops / gains |
|---|---|---|---|---|
| A | Header search + ⌘K palette | CR | `ui-input[search]`, `ui-popover`, `ui-empty`, `ui-kv` rows; truncated paths get `UI.tooltip` | `0 6px 24px #0005` → `--shadow-popover`; match mark → `--accent-surface` |
| B | Insights view | CR ⚑ Q5 (classic `#classicInsights` opens it) | `ui-card[panel]`, `ui-seg` (tabs role), `ui-spark`/`ui-meter`, `ui-table`, `ui-empty`; classic entry → `UI.nav.open('insights')` | `--insight-series-1..8` → `--series-*` + `--series-other`; `8px` → `--radius-md` |
| C | Setup-health banner | Shared ⚑ Q5 (its Fix buttons call `CR.openConfigSection`) | `ui-banner[warn]` + `ui-btn` (Fix → `UI.nav.open('config:<section>')`) | classic fallbacks → `--surface-awaiting`, `--text-awaiting` |
| D | Restart / after-sleep banner | Shared | `ui-banner[recovery]` + `ui-btn` (Reload) | `--raised`, `--amber` → semantic |
| E | Unread markers + Mark unread | Shared | `ui-chip[badge][tone=unread]` or `ui-dot`, `ui-btn[ghost]`; logic in `shared.js` | undefined `--accent` → defined `--accent` |
| F | Token mix + cache chart, cost modal | Shared | `ui-meter[stack]` cached/fresh, `UI.modals` (rev 4: rev 3 also listed `ui-table`, but `openCostModal` builds no table, `app.js:2931`) | `--um0..3` → `--series-1..4` (identical values) |
| G | Context sparkline + agent peaks | Shared | `ui-spark[line]`, `ui-meter[bar]` (drains to muted when stopped) | `--blue`, `--muted`, `--card` → `--series-ink`, `--text-muted`, `--surface-raised` |
| H | Image gallery + lightbox | Shared | `ui-card[section]`, `UI.modals[size=media]` | `--chipbg`, `--line3` → `--surface-sunken`, `--line-strong` |
| I | Lineage graph | CR | `UI.modals` host, `ui-chip[tone=meta]`, lanes on `--flow-*`, current row on `--accent-surface` | 4 `var(--x, #hex)` fallbacks removed; gains `--flow-*` |
| J | Queued-note UI + queue controls | Shared ⚑ Q11 | one note-item renderer (`.noteitem` and `.crd-notecard` collapse), `ui-chip[tone=state]` (queued/sent/held/not confirmed; held reads `--state-wait`), `ui-btn[icon]` group, `ui-toggle` (pause) | classic `.noteitem` palette → semantic |
| K | Scoped notes with expiry | Shared ⚑ Q11 | `ui-input`, select styled as `ui-input`, `ui-chip[tone=scope]` | — |
| L | Quick prompts + `!!` completion | Shared (completion); its Config list is CR | completion → `ui-popover`; Config list → `ui-table` + `ui-btn` + `ui-row` (Module 2) | `--card`, `--amber-bg` → `--surface-overlay`, `--accent-surface` |
| M | Compose card over the terminal | Shared | `ui-card[floating]`, `ui-input[area]`, `ui-btn` solid/outline, `ui-chip[badge]` | `--card`, `--line`, `--text` → semantic |
| N | External terminal setting | CR | `ui-row` + `ui-toggle` + `ui-input` (Config → Terminal); the split button's external item is Shared row 56 | config fallbacks removed |
| O | Retention readout | CR | `ui-row` + `UI.copy` | — |
| P | Notify command + Test | CR | `ui-row` + `ui-input` + `ui-btn` + `ui-toast` | — |

Adjacent, not from that session: `.vtfindbar` (`ext_vt.css:578-583`) is classic terminal chrome (row 55); the S2
aliases fix its leak, and Module 3 restyles it with A's input.

### 7.3 Cross-cutting items (6)

| # | Item | Today | Owner | Target |
|---|---|---|---|---|
| X1 | DOM helpers | 5 builders (`h()` ×2, `el()` ×3), `esc()` ×3 | Shared | `UI.h`, `UI.esc`, `UI.cx` |
| X2 | Theme / mode mechanism | `app.js:setTheme/applyTermTheme`, `ext_cr_boot.js:resolveTheme/applyTheme/syncClassicTheme` | Shared | `UI.theme`, `UI.palette` |
| X3 | Tooltips | `title=` (65 lines in `app.js`), ad-hoc hover cards | Shared | `UI.tooltip` |
| X4 | View switcher | `ext_cr_boot.js:setUiMode` (toggles `.app`, `footer.foot`, `#toasts`), `wireEntryButton` (`#classicInsights`, `#tryNext`), `localStorage['tracker.ui']` | CR ⚑ Q14 | owner per Q14 (review recommends Shared host, which would move this row to Shared); classic entry via `UI.nav` either way |
| X5 | Runtime globals | `cur`, `EXT`, `poll`, `lastData`, `cachedJSON`, `sessions`, `flags`, … in `app.js` | Classic ⚑ Q6 | allowlisted bridge; counts only fall |
| X6 | Config dialog host | `ext_cr_dialogs.js` Config sections | CR ⚑ Q12 | stays; reachable from classic via `UI.nav` |

### 7.4 Totals

| | Audit rows | Features | Cross-cutting | Total | ⚑ |
|---|---|---|---|---|---|
| Shared | 15 | 10 | 3 | **28** | 4 (row 55; features C, J, K) |
| Control Room | 29 | 6 | 2 | **37** | 6 (rows 10, 12b, 63; feature B; X4, X6) |
| Classic | 25 | 0 | 1 | **26** | 4 (rows 9, 12a, 54; X5) |
| **All** | 69 | 16 | 6 | **91** | **14** |

## 8. Plan: how to go over the modules

### 8.1 Order

Shared foundation first (nothing else can land without it), then the shared widgets (they are both views' leak
sources), then Control Room, then Classic, then Shared's converge step. CR goes before Classic because CR's
names are canonical, so its migration is mostly deleting fallbacks and duplicate prefixes with no palette
change, and most of the refinements features live there; Classic carries the visible palette shift, which
should land last and alone (order is Q7). Steps inside a view module can interleave with the other view's once
S4 is in, because from then on the two never touch the same file.

```mermaid
flowchart LR
  S1["S1 Ratchet + manifest<br/>region map · DOM counts<br/>bundle parity · floors"] --> S2["S2 Tokens · mode · palette<br/>literal aliases · classic hold (Q18)<br/>flat page colour (Q2-tints)"]
  S2 --> S3["S3 ui.js / ui.css<br/>shared primitives only<br/>UI.modals · UI.nav"]
  S3 --> S4["S4 Lift shared widgets<br/>app.js → shared.js<br/>7 CR.* calls → UI.nav"]
  S4 --> S5["S5 Restyle shared widgets<br/>C D E F G H J K L M"]
  S5 --> S6["S6 Terminal core palette<br/>--term-* (Q3)"]
  S5 --> CR["M2 Control Room<br/>CR1–CR5"]
  S5 --> CL["M3 Classic<br/>CL1–CL4"]
  CR --> S7["S7 Converge<br/>tints · aliases · classic hold"]
  CL --> S7
  S6 --> S7
  S2 -. "fixes 7 leaks in the CR<br/>via .tracker-next aliases" .-> S5
```

### 8.2 Steps per module

Every step is one shippable commit series on the one branch (rule 9); both views, both modes and the stock
palette work after every step. **Visual check** = `make serve`, then each view × each mode (light, dark, auto)
on the stock palette, screenshot before/after of the step's components; the page is baked at server start.
**Gate** = `make check` → `selfcheck ok`, with the step's assertion proven red by reverting the change.

#### Module 1 — Shared

| Step | What lands | Files touched (owner) | Verified by | Risk → fallback |
|---|---|---|---|---|
| **S1 Ratchet + manifest** (rev 2 P0) | `tests/test_ui_modules.py`, stdlib only: (a) module manifest — every `web/*` file in exactly one module, and `index.html` by a **region map** (top-level ids/classes → module; rev 4, B1, bucket shape Q17); (b) counts of hex/rgb outside `tokens.css`, `var(--x, #hex)` fallbacks, `z-index` literals outside `tokens.css`/`ui.css`, undefined `var(--name)`; (c) cross-module reference counts per direction — identifiers (§1.1 method) **and DOM-selector reads into another module's region** (rev 4, M3); (d) load-order invariant: `ui.js`/`shared.js` make no top-level read of an `app.js` global, and `page.py` and `bundle.py` put the same Shared prefix list before `app.*` (rev 4); (e) contrast floors per palette and mode with helpers ported from the local orchestration app `lib/color.ts` (`normalize_hex`, `relative_luminance`, `contrast_ratio`, `pick_foreground`) plus a `color-mix(in srgb, …)` evaluator: `--text-primary` on the flat `--surface-page` colour ≥ 7:1 (worst gradient stop until Q2-tints splits it out), `--text-muted` and every `--text-s` on its `--surface-s` ≥ 4.5:1, `--state-*` and `--series-*` vs page ≥ 3:1, `--line-focus` ≥ 3:1, `--term-ansi-*` on `--term-bg` ≥ 4.5:1 once defined. Every number has a baseline **measured from the code** that may only fall (today: 287 fallbacks, 47 `z-index` lines, 7 `CR.*` call sites + 1 definition); today's failing pairs go in a waiver list with the measured ratio | new test file only | the test itself: add a hex to an `ext_cr*.css`, add a `CR.` call to `app.js`, add a `getElementById('tryNext')` to an `ext_cr*.js`, drop `tokens.css` from `bundle.py`, lower a contrast — each goes red | false positives (SVG data URIs, `currentColor`, the heuristic name collisions, DOM ids shared by name across regions) → allowlist by file:pattern; floors that force a redesign now → waiver list |
| **S2 Tokens + mode + palette** (P1) | `tokens.css` (semantic tokens with their hex, incl. `--state-wait`, `--flow-*`, `--series-other`, `--series-seq-*`, `--radius` base, `--z-*`, `--accent`; `--surface-page` split into a flat colour + `--surface-page-tex` if Q2-tints says so; classic aliases as **literal classic values on `:root`** and re-pointed at semantic tokens inside `.tracker-next`; the classic view's hold on its own values by the Q18 mechanism), one `ui-pulse`; `UI.theme` + `UI.palette` (stock only; reads both persisted theme keys before falling back to `auto`, Q10); first-paint inline script (also sets `data-view` if Q18 = a); `page.py` and `bundle.py` load order; classic literal blocks (`app.css:1-2,15-17,83-84`) and the CR token blocks (`ext_cr.css:38,319`) move into `tokens.css`; `syncClassicTheme` deleted. Tints keep today's explicit values | `tokens.css`, `ui.js` (theme only), `page.py`, `bundle.py`, `index.html` (Shared); token blocks removed from `app.css` (Classic) and `ext_cr.css` (CR) | ratchet: undefined-var count 0, hex outside palette drops, floors hold; selfcheck asserts the built page starts with `tokens.css` and the bundle contains it; visual: classic pixel-identical (held by the Q18 mechanism, never by pointing a classic alias at a CR value), CR changes only on the 7 leak widgets | `html.light` out-specifies `:root`, or order shifts → keep the old literal blocks one release; revert = one line in `page.py` |
| **S3 Primitives** (P2) | `ui.js` (`UI.h/esc/cx/variants`, then the shared primitives `chip/dot/loader/button/icon/tooltip/seg/input/modals/popover/toast/banner/meter/spark/copy/nav`; rev 4 cut `toggle/empty/table/kv/row` from this must-build list — they start view-local, §4.2), `ui.css` with the focus ring; one Escape router in `UI.modals`; classic `toast()` and CR `toast()` become one-line wrappers over `UI.toast`; `ico()` wraps `UI.icon` | `ui.js`, `ui.css` (Shared); one-line wrappers in `app.js` (Classic) and `ext_cr_dialogs.js` (CR) | `node --check` + a node smoke calling each builder with no options (skipped without node, as `tests/test_agents_ui.py:132`); selfcheck: every `.ui-*` class has a builder, no other file defines `.ui-*`, every variant key has a CSS rule | a load-time throw in `ui.js` blanks everything after it (one script tag) → `ui.js` side-effect-free at load; the router could steal a terminal's Escape → it skips when focus is inside `.xterm`, as `ext_vt.js:1336` does |
| **S4 Lift shared widgets** (new) | Move, unchanged, the Layer B code out of `app.js` into `shared.js`/`shared.css` (markdown + mermaid, cost modal, context series, image gallery, unread, `termSplit`, model chip, prompt completion, `openDiff/openMsg/openText`); old names stay as `var x = UI.shared.x` aliases until callers move; replace the 7 `CR.*` call sites with `UI.nav.open` / `UI.toast`, and `ext_vt.js:4204`'s `CR.recoverStreams` definition with a `UI.nav` event the CR subscribes to | `shared.js`, `shared.css` (Shared); deletions in `app.js`/`app.css` (Classic); `UI.nav.on` handlers in `ext_cr_boot.js` (CR); `ext_health.js` (Shared) | cross-module counts drop to the allowlisted runtime bridge only; every existing test that asserts a moved symbol's location in `app.js` is repointed (they name files by string — `"app.js"` is quoted 53× across 33 test files, but the ones that break are the symbol-location assertions, a number the S4 diff fixes); visual: nothing changes | a moved function that reads an `app.js` global at load time sees it undefined (`shared.js` loads first) → read the global lazily inside the function; tests that grep `app.js` for a moved name go red → repoint them in the same commit; revert per widget |
| **S5 Restyle shared widgets** (P3, shared half) | C, D, E, F, G, H, J, K, L-completion, M, model chip, markdown re-scopes, code-copy, `#msgmodal`/`#diffmodal` onto `UI.modals`; `--um0..3` deleted; one note-item renderer if Q11 says so | `shared.*`, `ext_compose.*`, `ext_health.js`, `ext_zz_recovery.css`, `ext_models.*` (Shared) | ratchet lowered per widget; screenshots of each widget in **both** views × modes (a shared widget must be checked where each view hosts it); existing feature tests green | a widget looks right in one view only → one commit per widget, revert one alone |
| **S6 Terminal core palette** (P4, terminal part) | `--term-*` incl. 16 ANSI per palette (if Q3), `_xtermTheme()` reads them, `TERM_THEME=app` follows the palette | `ext_vt.js` core (Shared), `tokens.css` | ANSI floor in the contrast test; open a terminal in each view × mode | a hard-to-read ANSI colour in one palette → waiver with ratio, or keep xterm's default for that slot |
| **S7 Converge** (P5) — runs after CR5 and CL4 | Tints switch to `color-mix()` over the flat page colour (Q2-tints); the classic hold (Q18) is deleted as classic adopts the semantic values, or kept as a registered `classic` palette (Q1-palette); aliases, `html.light`/`.is-dark` classes, all `var(--x, #hex)` fallbacks and private palettes deleted; ratchet baselines 0; allowlist reduced to whatever Q6 left | `tokens.css`, `ui.css` (Shared); grep-confirmed nothing else | ratchet at 0; no alias name left; floors hold for every palette; full visual pass both views × modes × palettes | users notice the shift → keep the old values as a selectable palette for one release |

#### Module 2 — Control Room

| Step | What lands | Files (all CR) | Verified by | Risk → fallback |
|---|---|---|---|---|
| **CR1 CR features** (P3, CR half) | A, B, I, N, O, P, and L's Config list onto primitives; `ext_zz_insights.css` palette deleted; lineage on `--flow-*` | `ext_cr_board.*`, `ext_insights.js`, `ext_zz_insights.css`, `ext_z_lineage.css`, `ext_cr_dialogs.*` | ratchet per feature; screenshots CR × modes; feature tests green | one feature regresses → per-feature commits |
| **CR2 Chips, dots, buttons, segments, toggle** (P4) | rows 13b, 25–27, 31–36; `crd-*` vs `cr-*` duplicates collapse; `cr-orb-pip` → ui-dot | `ext_cr_board.*`, `ext_cr_detail.*`, `ext_cr_dialogs.*` | dead-class grep (no selector left without a user); ratchet | dense board looks heavier → `data-density=compact` tokens |
| **CR3 Cards and meters** | rows 15–18 → ui-card with density; 51–53 → ui-meter/ui-spark | `ext_cr_board.*`, `ext_cr_detail.*`, `ext_cr_dialogs.*` | screenshots board/detail × modes | tile height shifts → component tokens per density |
| **CR4 Dialogs, toasts, fallbacks** | row 38 host onto `UI.modals`, per-file Escape handlers removed, row 40 onto `UI.toast`, row 46 onto `ui-row`; the 194 + 74 `var(--x, #hex)` fallbacks deleted | `ext_cr_dialogs.*`, `ext_cr_boot.*` | z-index count and fallback count fall; existing dialog tests (`test_cr_dialog_theme_and_close_label.py` etc.) green; Escape order tested per host | Escape order changes → one host per commit with its tests |
| **CR5 CR terminal chrome** | row 57 onto primitives (pills → ui-chip, buttons → ui-btn, notices → ui-banner) | `ext_cr_term.*` | screenshots of an attached terminal × modes; `tests/test_cr_*term*` green | statusbar spacing → layout-only CSS in `ext_cr_term.css` |

#### Module 3 — Classic dashboard

| Step | What lands | Files (all Classic) | Verified by | Risk → fallback |
|---|---|---|---|---|
| **CL1 Chips, dots, buttons, inputs** (P4) | rows 6 (`.bgtab`), 13a, 19–23, 29–30, 42, 45 | `app.css`, `app.js`, `ext_run.*` | dead-class grep; ratchet; screenshots sidebar/header × modes | classic looks "CR-ish" early → the literal aliases and the Q18 classic hold keep classic values until S7 |
| **CL2 Cards, meters, empty** | rows 14, 44, 48, 62 | `app.css`, `app.js`, `index.html` (`.app` tree) | screenshots detail page × modes | ring gradient (`--ring1/--ring2` in `index.html` svg) → series tokens |
| **CL3 Launch picker, classic terminal chrome** | row 58 onto `UI.modals`; row 55's `.vt*` chrome onto primitives (find bar uses A's input) | `ext_launch.*`, `ext_vt.css` / chrome half of `ext_vt.js` (Q8) | `tests/test_term_vt_*` green; open/pop/split a terminal × modes | `ext_vt.js` is shared with CR's skin → touch only `.vt*` chrome; core is S6 |
| **CL4 Session rows** | rows 9, 11, 12a restyled in place on ui-dot/ui-chip; unified with CR rows only if Q4 says so (then CR rows 10/12b join this step) | `app.js`, `app.css` (+ `ext_cr_board.*` if unified) | screenshots sidebar × modes; list/poll tests green | the largest refactor in the audit → restyle-only is the default |

### 8.3 What each step must prove

| Check | How | Applies to |
|---|---|---|
| Ratchet falls | S1 baselines updated downward in the same commit; never raised | every step |
| Red-before-green | revert the step's change and watch its assertion fail (Verification §) | every step with an assertion |
| Both views | shared steps (S2–S7) screenshot in classic and CR; view steps screenshot their own view | all |
| Both themes | light, dark, auto (OS flip) on the stock palette; S7 adds every registered palette | all |
| Bundle | `make bundle` builds, the bundle page starts with `tokens.css`, and S1's parity check holds (`page.py` and `bundle.py` list the same Shared prefixes) | S2, S3, S4, S7 |

### 8.4 Old phases → new steps (nothing lost)

| Rev 2 phase | Rev 3 step(s) |
|---|---|
| P0 Ratchet + contrast floors | S1 (+ module manifest and cross-module counts, new) |
| P1 Tokens + mode + palette | S2 (+ `bundle.py`, new) |
| P2 `ui.js` / `ui.css` primitives | S3 (+ `UI.nav`, new) |
| — | S4 lift shared widgets out of `app.js` (new; prerequisite of the dependency rule) |
| P3 Pilot: 16 features | S5 (C D E F G H J K L-completion M) + CR1 (A B I N O P, L-list) |
| P4 Legacy families | CR2–CR5, CL1–CL4; terminal palette → S6 |
| P5 Converge + remove | S7 (runs last, after both views) |

## 9. Open questions & decisions

Collected, not resolved: they are discussed after the whole piece has been modified. Each has options and a
recommendation. Rev 4 merges rev 3's 18 entries with the review's three decisions (M1, M2, M3) and its new or
amended questions (Q17, Q14, Q2-tints, Q13), de-duplicated: M2 is the precondition of Q2-tints and M3 is Q14, so
they amend those entries rather than adding new ones; M1 is new (Q18), as is Q17. **20 entries.** "rev 2 #n" marks
the four decisions carried from revision 2; the last column says what rev 4 did to each.

| # | Question | Options | Recommendation | Rev 4 |
|---|---|---|---|---|
| Q1 | How are modules made physical? | (a) manifest + name prefix, enforced by `tests/test_ui_modules.py`, five new files, `index.html` by region map; (b) directories `web/shared/`, `web/cr/`, `web/classic/` with renames; (c) a module comment header per file, no test | (a): (b) breaks ~390 quoted filenames in tests, `page.py`'s flat glob and `bundle.py`; (c) is not enforced | carried; count re-measured; review confirmed the load-order and flat-glob claims |
| Q1-palette (rev 2 #1) | Palette registry form, and what happens to the classic palette at the end | (a) `[data-palette]` CSS blocks + `UI.palettes` metadata, stock = no attribute; classic converges onto CR values in S7, old look kept as a registered `classic` palette; (b) the local orchestration app's JS objects painted as inline styles; (c) no registry, classic keeps its values permanently as a second set | (a); (b) only if VS Code theme import is wanted later, and it puts values outside the file the contrast test reads | amended: review KEEP, "move earlier" — but a page-wide palette attribute would re-colour the CR too, so the S2–S6 hold is view-scoped and lives in Q18 |
| Q2 | Are shared widgets part of Module 1, or a fourth module? | (a) one Shared module, two layers (foundation, widgets) with a one-way rule; (b) four modules: Foundation, Shared widgets, CR, Classic | (a), keeping the user's "keep it simple"; revisit if Layer B grows past the foundation in size | carried |
| Q2-tints (rev 2 #2) | The page surface is a gradient today; is it split into colour + texture, and are state tints derived with `color-mix()`? Decide before S1's floors are final and before S2 | (a) flat `--surface-page` colour + `--surface-page-tex` gradient; from S7 `--surface-s`/`--line-s` are mixed from `--state-s` over the flat colour, ink stays hand-tuned, new states derived from day one; (b) keep the gradient in the colour slot, mix and measure over solid `--surface-raised` (the page surface itself never gets derived tints, and text on the page is never held to a floor); (c) split the surface as in (a) but keep explicit per-state tint tokens forever (~30 lines kept by hand) | (a) | amended with the M2 precondition (both modes are gradients: `ext_cr.css:56`, `:321`) |
| Q3 (rev 2 #3) | The terminal's 16 ANSI colours ride the palette | (a) in S6, every palette defines `--term-ansi-0..15`, held to 4.5:1, and `ext_run`'s SGR classes read them too; (b) keep today's three-colour terminal theme; ANSI later | (a); it also settles row 54 | carried; review KEEP (`_xtermTheme()` already resolves vars, `ext_vt.js:1928`) |
| Q4 (rev 2 #4) | Unify session rows and the detail renderer | (a) share surfaces only (`ui-card`, `ui-chip`, `ui-dot`), keep `renderSide/sessionRow/renderFor` and `railRow/boardTiles/Detail.mount` per view; (b) a merge step (the local orchestration app's rule: live and finished items are one row, only density varies) — then rows become Shared | (a) now; (b) as a later step after S7 | carried; review KEEP |
| Q5 | How does one view open the other's destination? | (a) `UI.nav.open(target)` + `ui:navigate` event, CR listens; the shared core's `CR.recoverStreams` definition becomes an event; (b) allowlist the 7 `CR.*` call sites as a permanent seam; (c) move Insights and Config into Shared | (a): small and testable; (b) is a legitimate smaller ship, but it would leave a shared file writing into the CR namespace (`ext_vt.js:4204`) for good | amended: count corrected to 7 call sites + 1 definition |
| Q6 | The runtime globals in `app.js` (`cur`, `EXT`, `poll`, `cachedJSON`, …) that CR reads | (a) allowlisted bridge whose counts only fall, `app.js` stays one file; (b) lift them into a `shared.js` runtime section in S4; (c) split `app.js` into `app_core.js` + `app.js` | (a) for this piece (it is not UI work); (b)/(c) as a separate refactor | carried |
| Q7 | Which view module goes first after Shared? | (a) Control Room, then Classic; (b) Classic, then CR; (c) interleave by component family across both | (a): CR names are canonical and most refinements features live there; Classic's palette shift lands last and alone | carried; review: sequencing sound |
| Q8 | `ext_vt.*` holds the shared terminal core and the classic-only chrome | (a) keep one file, owned Shared, with the `.vt*` chrome block marked Classic in the manifest; (b) split into `ext_vt.js` (core) + `ext_vt_chrome.js` (classic) in CL3 | (a); a split of a 4,508-line file quoted 72× in tests is its own change | carried; line count confirmed |
| Q9 | Where do lifted shared widgets live? | (a) new `shared.js`/`shared.css`; (b) inside `ui.js`/`ui.css`; (c) leave them in `app.js` and only tag them in the manifest | (a): keeps primitives and features apart; (c) leaves the dependency rule false | carried |
| Q10 | Default mode | (a) `auto` (follow the OS) only when the user has no stored preference, after reading both legacy keys (`localStorage.theme`, `localStorage['tracker.theme']`); (b) keep classic dark / CR light; (c) `auto` for everyone, ignoring stored preferences | (a) — switching views today looks like a brightness flip, and reading both keys first avoids re-colouring an existing user's view | amended with the review's migration caveat (option (c) added to name what (a) avoids) |
| Q11 | Notes: one note-item renderer or two (features J, K) | (a) one `UI`-built note item in `shared.js`, each view keeps its composer; (b) keep `.noteitem` and `.crd-notecard`, both on primitives | (a): two renderers is how the note surfaces already drift (inventory §6); it also makes `ui-toggle` a Shared primitive (J's pause toggle) | carried; consequence for the toggle added |
| Q12 | Config is a CR dialog that configures both views | (a) stays in Module 2, classic reaches it through `UI.nav.open('config:…')`; (b) move the Config host to Shared; (c) classic gets no settings | (a) | carried |
| Q13 | The standalone bundle: what it contains, and whether it keeps its own assembly path | (a) Shared foundation + classic (`tokens.css`/`ui.*`/`shared.*` + `app.*`), added to `bundle.py` by hand, with S1's parity check holding `page.py` and `bundle.py` to the same prefix list; (b) as (a), but `bundle.py` reads the prefix list from `page.py` so there is one assembly seam; (c) the full page incl. every `ext_*` like `page.py`; (d) leave `bundle.py` alone | (a) in S2, smallest change that cannot drift unnoticed; (b) when `bundle.py` is next touched; (c) is a product decision; (d) breaks the bundle once `app.js` calls `UI` | amended: the two paths are independent copies today (`bundle.py:54-59`) |
| Q14 | Who owns the view switcher and the classic entry buttons (`setUiMode`, `data-view`, `#classicInsights`/`#tryNext` wiring)? First-run itself stays CR | (a) Shared host: the switcher, the region toggling and the entry-button binding move out of `ext_cr_boot.js` into Shared, which then emits `UI.nav` events the CR answers (X4 → Shared: Shared 29 / CR 36); (b) CR keeps them, and S1's DOM counter allowlists exactly those reads; (c) CR keeps them and the host shell is exempt from the counter | (a): it is the only owner for which "CR never touches classic DOM" is true, and it is where Q17's host region lives | amended: re-answered from CR to Shared host per review M3 (rev 3 recommended CR) |
| Q15 | Palette picker location | (a) Config → Interface (CR) lists `UI.palettes`, classic reaches it via Q12's seam; (b) a picker in both headers | (a) | carried |
| Q16 | Is "view-owned" allowed its own component tokens (e.g. CR `--card-pad` for density)? | (a) only via `[data-density]` on Shared component tokens; (b) a view may declare private component tokens in its own file | (a): contract line 8 forbids file-local `:root` pairs; density covers the known case | carried |
| Q17 (new) | How does the manifest own `index.html`, a single file holding all three modules' regions? | (a) a region map in the manifest: each top-level id/class assigned to one of the three modules, the file entry itself owned by Shared as host — still three modules; (b) a fourth "host" bucket in the manifest holding `index.html` and its region map; (c) split `index.html` into per-module fragments that `page.py` inlines | (a): keeps the user's three modules and gives the test something to check; (c) adds files and `page.py` churn for no benefit | new (review B1) |
| Q18 (new) | How does the classic view keep its look from S2 until S7, when one semantic token has one value per mode? | (a) literal classic values in the `:root` aliases + a view-scoped `[data-view="classic"]` block giving the semantic names classic values while that view shows (deleted at S7, or kept as the `classic` palette); (b) register the `classic` palette at S2 (scoped by view, not page-wide), with a Config picker entry — same effect, larger S2; (c) accept that classic re-colours to CR values at S2 | (a): the smallest change that keeps "classic pixel-identical" true through S5, when shared widgets start reading semantic tokens | new (review M1; view scoping added by the rev 4 spot-check) |

## 10. Inspired by the local orchestration app (by module)

The local orchestration app (its `client/src` tree) is React 19 + Tailwind v4 + shadcn with a build step, so nothing
is lifted; the design decisions are. Each was checked in its source file.

| Pattern | the local orchestration app source | Module | Lands here |
|---|---|---|---|
| Mode separate from palette; stock palette clears the overrides | `components/theme-provider.tsx:69-94` (`applyPalette`, `isDefaultPalette`), `lib/themes.ts:291` | Shared A | §4.1, `UI.theme` + `UI.palette`, S2; adapted to `[data-palette]` CSS blocks |
| Terminal theme inside each palette | `lib/themes.ts:20` (`TerminalPalette`), `resolveTerminalPalette` | Shared B (terminal core) | `--term-*`, `_xtermTheme()`, S6 (Q3) |
| `--wait` status and `--flow-*` lane hues | `index.css:54-61` (light), `:93-97` (dark) | Shared A | `--state-wait`, `--flow-*`, S2; used by J (Shared) and I (CR) |
| Tints mixed from one hue | `index.css:54` (`color-mix` for `--wait`), `components/SubagentMeter.tsx:20` | Shared A | State tokens, Q2-tints, S7 |
| One radius base, derived steps | `index.css:185-188` | Shared A | `--radius` and its `calc()` steps, S2 |
| Contrast helpers and floors as a test | `lib/color.ts` (`normalizeHex`, `relativeLuminance`, `contrastRatio`, `pickForeground`), `lib/themes.test.ts:66-84` | Shared A | S1 contrast floors, stdlib Python port |
| Variant map with named defaults | `components/ui/button.tsx` (`cva`), `components/ui/badge.tsx` | Shared A | `UI.variants`, per-builder maps, S3 |
| Class join | `lib/utils.ts` (`cn`) | Shared A | `UI.cx`, without tailwind-merge |
| Modal z-order stack | `components/ui/modal-stack.tsx` (front = last, scrim per layer), `lib/terminalEscape.ts` | Shared A | `UI.modals`, S3; hosts move in S5 (shared overlays), CR4, CL3 |
| Tooltip, icon lock, focus ring | `components/ui/tooltip.tsx`; `components/ui/button.tsx:7` (`focus-visible:ring-2`, `[&_svg]:size-4`) | Shared A | `UI.tooltip`, `UI.icon`, contract line 9 |
| Badge separate from filter chip | `components/ui/badge.tsx`, `components/ui/chip.tsx` | Shared A | `ui-chip[data-kind=badge\|filter]` |
| Validated chart palette: 8 slots, "Other", ordered ramp, single ink | `lib/chartPalette.ts:1-26` (`MAX_SERIES`, `OTHER`, `RAMP`, `primaryInk`) | Shared A | Series tokens, contract line 10; consumed by F/G (Shared B) and B (CR) |
| Cached/fresh meter, drained when stopped | `components/SubagentMeter.tsx:20,35-40` | Shared A + B | `UI.meter` stack parts; features F and G |
| Loader glyphs with a frozen pose | `components/StatusLoaders.tsx:59,134` (`--static`) | Shared A | `UI.loader[data-static]` |
| Copy button, plain and rich | `components/common.tsx:15` (`useCopied`) | Shared A | `UI.copy`; feature O (CR), row 61 |
| Roving tabindex tabs | `components/ui/tabs.tsx` (Radix) | Shared A | `UI.seg` keyboard behaviour |
| One row for live and finished items, density varies | the local orchestration app session/run lists (rev 2 #4) | Q4 | CL4 only if Q4 = (b) |

Skipped, with the reason:

- **Tailwind v4, `@theme`, `@utility`** — needs a build step; only the naming and derivation conventions are taken.
- **React, Radix, `class-variance-authority`, `clsx`, `tailwind-merge`** — runtime dependencies; their behaviour (focus trap, roving tabindex, variant maps, class join) is hand-written in `ui.js`.
- **`lucide-react`** — a dependency; ai-tracker already ships inline-svg icons behind `ico()`.
- **Inline-style palette paint and VS Code theme import** — only needed for palettes that arrive at runtime; ai-tracker has none (Q1-palette, option b).
- **Monaco, dockview, xyflow, sigma, recharts** — heavy vendored libraries; the dashboard's charts stay hand-drawn svg on `--series-*`.
- **Global status bar with a pure rollup model** (`components/shell/StatusBar.tsx`, `lib/statusBarModel.ts`) — a feature, not normalisation; its "counts come from one pure function" rule fits convention rule 5 and is a follow-up candidate after S7.
- **Feature folders per module** (the local orchestration app's `components/ui/` vs feature folders) — the idea is taken as a manifest, not as directories, because of the build-free flat glob (Q1).

## 11. Review & challenges (revision 4)

An adversarial review of revision 3 (`reports/ui-normalisation-review.md`) assumed the design wrong until the code
agreed. Revision 4 re-checked every finding against `aitracker/web/*`, `aitracker/page.py`, `scripts/bundle.py`
and `tests/` (2026-12-21) before applying it. Outcome: **12 findings — 9 applied (3 of them with a decision split
off to §9), 2 moved to §9 whole, 1 rejected.**

### 11.1 Verdict on the three-module split

**Kept.** The review's verdict: the cut matches the code — two design systems and a shared middle; the Control
Room calls ~120 of `app.js`'s names, and `app.js`, `ext_vt.js` and `ext_health.js` call back into `CR.*`; files
already describe themselves as shared (`ext_compose.js:1`, `ext_models.js:3`, `ext_cr_term.js`). It also
rejected the obvious two-module alternative (Classic as a palette or skin of Shared): Classic owns real
single-view components (session rows, `renderFor` cards, launch picker, `.vt*` chrome), and folding them into
Shared would make "Shared" mean everything. Rev 4 agrees. The review's caveat — two of the three boundaries are
softer than rev 3 admitted (the host file, and DOM coupling) — is what B1 and M3 fix.

### 11.2 Verdicts on the earlier decisions

| Decision | Review verdict | What rev 4 did |
|---|---|---|
| Q1 manifest + prefix, no folders | load order and flat-glob claims verified (`page.py:16-21,32`) | kept; manifest gains the `index.html` region map (B1) |
| Q1-palette — palettes as CSS blocks, stock = no attribute | KEEP; move the registered `classic` palette earlier to fix M1 | kept as the end state; the early hold is view-scoped (Q18), because a page-wide attribute also re-colours the CR |
| Q2-tints — derived tints | KEEP the idea, BLOCKED on M2 | precondition added: flat page colour + texture (Q2-tints, now decided before S1's floors) |
| Q3 — ANSI in the palette at S6 | KEEP | unchanged |
| Q4 — session rows stay separate | KEEP (a); merge later | unchanged |
| Q5 — `UI.nav` seam | keep (a); (b) is a legitimate smaller ship | unchanged recommendation; count and the `recoverStreams` definition added |
| Q10 — default mode auto | KEEP, with a migration caveat | caveat written into Q10 and `UI.theme.apply` |
| Q7 order, Shared first, CR canonical, S7 converge last | sound | unchanged |

### 11.3 Findings

| Id | Severity | Claim challenged | Evidence (re-checked for rev 4) | How the design changed | Outcome |
|---|---|---|---|---|---|
| B1 | Blocker | S1's manifest puts "every `web/*` file in exactly one module" | `index.html` holds `#nextRoot` (CR), `.app`/`footer.foot` (Classic) and the shared overlays; `index.html:119` holds both views' entry buttons | §2.2 region map; S1 (a) classifies `index.html` by region; §7 rows read as regions | applied; bucket shape → Q17 |
| M1 | Major | S2 aliases `--card: var(--surface-raised)` and keeps classic pixel-identical | classic-dark `--card:#0e121a` (`app.css:1`) ≠ CR-dark `--surface-raised:#2A251F` (`ext_cr.css:322`); light `#fbf8f0` ≠ `#FFFFFF` | `:root` aliases keep literal values; `.tracker-next` copy re-points (the leak fix); §4.1 "Holding the classic look until S7"; S2 text no longer contradicts itself | moved to §9 whole (Q18) |
| M2 | Major | tints `color-mix(…, var(--surface-page))` and floors on `--surface-page` | `--surface-page: linear-gradient(…)` at `ext_cr.css:321` (dark) **and `:56` (light)**; the review cited only dark | §4.1 colour vs texture; S1 floors target the flat colour, worst stop until decided; token diagrams redrawn | moved to §9 whole (Q2-tints precondition) |
| M3 | Major | "CR never calls a Classic name", enforced by identifier counts | `ext_cr_boot.js:228-240` `setUiMode` hides `.app`, `footer.foot`, `#toasts`; `:1269-1280` binds `#classicInsights`, `#tryNext` | §2.3 rule covers DOM; S1 (c) counts DOM-selector reads; boundary diagram flags the seam | applied (enforcement); ownership → Q14, re-recommended Shared host |
| M4 | Major | "18 `CR.*` refs in classic/shared files" | 18 is the raw `CR.` token count (guards and comments included); call sites are 7 — `app.js:1670,1958,3023`, `ext_health.js:39-40`, `ext_vt.js:2621,3392` — plus the `ext_vt.js:4204` definition. The review said 9 refs / ~7 edges and **missed `app.js:1958` `CR.detail.stale`** | counts corrected in §1.1, §2.3, C2, S4, Q5; the definition becomes a `UI.nav` event | applied (with the review's own count corrected) |
| M5 | Minor | fallbacks "224× in `ext_cr_dialogs.css`, ~320 in all" | `grep -cE 'var\(--[a-z0-9-]+, *#[0-9a-fA-F]'`: dialogs 194, boot 74, all CSS 287 | §1, §5, CR4 corrected; S1 baselines are measured, not asserted | applied |
| m1 | Minor | gold-pulse line references | keyframe names at `ext_cr_board.css:1618`/`ext_cr_detail.css:733`, bodies at `:1619`/`:734`; 2× confirmed, no copy in `ext_cr_term.css` | §1 cites both | applied |
| m2 | Minor | "~400 quoted filenames in tests" overstates; real ~311 | measured: **390** bare-quoted occurrences across all `web/*` names (436 with `web/…` path forms); the review's 311 sums only the top ten names (measured 308). Per-file numbers moved since rev 3: `ext_vt.js` 72×/12 files, `app.js` 53×/33, `ext_cr_detail.js` 42×/24 | headline kept as ~390; per-file numbers and the "37 tests" phrase updated (C4, S4, Q8) | **rejected** (the headline); per-file counts refreshed |
| m3 | Minor | the `--p-*` primitive layer | named only by `tokens.css`; the contract forbids components from naming it; the local orchestration app has two layers, not three | §4.1 drops it; contract line 3 rewritten | applied |
| m4 | Minor | single-view concepts promoted to Shared pre-emptively | `.cr-toggle`, `.cr-state-table`, `cfgRow` CR-only; `.ovrow` kv and `.empty` Classic-only; and feature F's `ui-table` is unfounded (`openCostModal` builds no table, `app.js:2931`) | §4.2 "view-local first"; S3 must-build list cut; §7 note; F row corrected; toggle joins Shared only via Q11 | applied |
| m5 | Minor | "~37 tests re-pointed" at S4 | what breaks is symbol-location assertions, not every file that quotes `"app.js"` | S4 verification text rewritten | applied |
| R-bundle | Minor | `page.py` and `bundle.py` share one seam; `ext_00_*` is a safe fallback | `bundle.py:54-59` is an independent hard-coded copy; `app.js` loads before every `ext_*` including `ext_00_*` | §2.4 rewritten; S1 (d) parity check and load-order invariant; `ext_00_*` relabelled a runtime-only variant | applied; seam choice → Q13 |

### 11.4 Found during the rev 4 spot-check, missed by the review

1. **The gradient is in both modes** (`ext_cr.css:56` as well as `:321`), so M2 is not a dark-mode-only problem.
2. **`app.js:1958` calls `CR.detail.stale`** — a seventh call site the review's 9-ref count left out.
3. **M1 recurs at S5**, not only S2: once shared widgets read semantic tokens, they render CR values inside the
   classic view. Literal aliases alone do not hold the classic look; a view-scoped block does (Q18 option a).
4. **The review's fix for M1 option (b) needs scoping**: a `[data-palette="classic"]` on `<html>` re-colours the
   Control Room too, because both views live in one document. Q18 scopes it by `data-view`.
5. **Feature F does not need a table** — `ui-table` came from the inventory, not the code.

### 11.5 Cut for "keep it simple"

The `--p-*` layer (m3); the five single-view primitives from S3's must-build list (m4); and the `ext_00_*`
"fallback", which was S4's work rescheduled. Kept against the cut instinct, as the review advised: the contrast
helpers and the `color-mix` evaluator (they are the ratchet's teeth, convention rule 9) and the `UI.nav` seam
(the `recoverStreams` definition makes a seam worth more than a permanent allowlist).
