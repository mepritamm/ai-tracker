# ai-tracker UI normalisation — technical implementation plan

Plan only; no source changed. Author: plan agent (opus), shaped by the `tracker-gap` skill (land each capability
once at the shared seam, cover every view and both providers' renderers, ship the test that goes red).
Input: `reports/ui-normalisation-design.md` revision 4 (three modules, steps S1–S7 / CR1–CR5 / CL1–CL4, §9 Q1–Q18
+ Q1-palette + Q2-tints, §11 review). Supporting: `reports/ui-normalisation-review.md`,
`reports/ui-component-audit.md`, `reports/tracker-refinements-ui-inventory.md`, `reports/orchestration-app-ui-patterns.md`.
Grounded on `main` @ `84cd7b3` (2026-12-21) with targeted greps; every `file:line` below was read for this plan.

The user's rule for this piece: open questions are discussed **after** the whole piece is modified. Every §9 item is
therefore planned on its recommended option and listed in §8 "Assumed decisions" with what changes if it is
overruled. Nothing here blocks on a decision.

---

## 0. Conclusion first

- **Scope: the whole piece** — S1–S7, CR1–CR5, CL1–CL4 — in **7 waves (W0–W6), 15 implementation slices**, one worktree, one
  branch, one landing (`/branch-sync` → `/tracker-push`). Waves are barriers; inside a wave every slice owns a
  disjoint file set (§5), so cheaper agents run in parallel without touching the same file.
- **The plan simplifies the design in three places, all smaller diffs:**
  1. **S4 moves widgets verbatim, no alias layer.** The page is ONE concatenated `<script>` (`page.py:21`,
     `index.html:252`), so a `function md(...)` moved from `app.js` to `shared.js` keeps its global name and
     hoists across the whole script. The design's `var x = UI.shared.x` aliases are unnecessary; callers do not
     change at S4.
  2. **The `index.html` region map is an attribute, not a table only the test knows.** S2 puts
     `data-region="classic|cr|host"` on each top-level `<body>` child. The manifest test reads them (Q17), the
     view switcher toggles them by attribute without naming a classic selector (Q14), and the classic hold scopes
     itself by them (Q18). One mechanism answers three questions.
  3. **`UI.nav.open(target, args)` returns the handler's value.** One of the seven `CR.*` call sites
     (`ext_vt.js:2621`, `CR.dialogs.modelUpdateNotice`) is a *builder* that returns DOM, not a navigation. A
     synchronous registry (`UI.nav.on` registers, `UI.nav.open` calls it and returns its result, falling back to a
     `ui:navigate` event) covers builders and navigations with one seam.
- **Gate policy.** The full gate (`make check`) runs once, at the end, inside `/tracker-push`. Each slice proves its
  own work cheaply by running only its own test modules plus two cheap guards (`tests.test_ui_modules`,
  `tests.test_page_bundle`) — listed per step. **Conflict to flag:** the repo's installed pre-commit hook
  (`hooks/pre-commit`, installed at `.git/hooks/pre-commit`) runs the full suite on *every* commit. To honour
  "gate once", the plan makes **no commits until `/tracker-push`** and keeps per-wave rollback points as patch
  files (§2); the alternative (commit per wave, gate per commit) is assumed decision P1.
- **Too large for one change? Yes, I recommend splitting** at the end of Wave 3 (S1–S4: the foundation, the
  lift and the seam — no visible change except the seven CR leak fixes). Part 2 = Wave 4 (S5, S6, CR1–CR5,
  CL1–CL4). Part 3 = Wave 5 (S7 converge — the one visible classic palette shift). The plan below is still for the
  whole piece and runs straight through if the user keeps it as one (§9).
- **Amendment: palette parity (user, 2026-12-21)** — "fix the color palletes if any thats not matching with the
  control-room's color palette and vice-versa". The classic hold (Q18 a) is **dropped**: classic adopts the CR
  palette in **W4** (slice T's first sub-step PP0), every view-private colour in either view is replaced by a
  `tokens.css` token inside the W4 slice that already owns its file, and `PaletteParityTest` in
  `tests/test_ui_theme.py` fails on any classic↔CR divergence. The visible classic palette shift moves from Part 3
  (W5) to **Part 2 (W4)**. Full audit, per-slice replacement lists, test and review item: **§10**. Where an earlier
  section below still says "hold", "classic probes equal W0" or "the one visible change is S7", §10 overrides it.

```mermaid
flowchart LR
  W0["W0 · S1<br/>ratchet + manifest<br/>slice A"] --> W1["W1 · S2<br/>tokens · mode · palette<br/>regions · load order<br/>slice B"]
  W1 --> W2["W2 · S3<br/>ui.js / ui.css primitives<br/>slices C1 · C2"]
  W2 --> W3["W3 · S4<br/>lift widgets · UI.nav · UI.view<br/>slices D · E"]
  W3 --> W4["W4 · S5 S6 CR1–5 CL1–4<br/>slices F · G1 · G2 · G3 · G4 · H · T"]
  W4 --> W5["W5 · S7 converge<br/>+ cross-wave leftovers<br/>slices X1 · X2 (+ sweepers)"]
  W5 --> W6["W6 · ship<br/>visual pass · opus review<br/>branch-sync · tracker-push (the gate)"]
  W3 -. "recommended split point" .-> SPLIT(("Part 1 lands"))
```

---

## 1. Workflow (binding for every slice)

1. **Worktree** — one, cut by the first agent of W0: `git fetch personal`, then
   `git worktree add -b ui-normalisation .claude/worktrees/ui-normalisation personal/main`. Every slice works in
   `.claude/worktrees/ui-normalisation`. Never the primary
   checkout. Never `git stash` (shared stack across worktrees); revert with a scoped edit.
2. **Barriers** — a wave starts only when every slice of the previous wave has returned. At each barrier one
   `haiku` agent (a) runs the barrier test set (below), (b) writes the rollback point
   `reports/ui-normalisation-wave-<n>.patch` (`git diff personal/main` from the worktree — a file, not a commit),
   and (c) the barrier owner (`sonnet`) lowers the ratchet baselines in `tests/test_ui_modules.py` to the measured
   values. **Only the barrier owner edits the baseline table during W2–W5**; slices report their measured counts
   in their summary instead, so parallel slices never collide on that file.
3. **Barrier test set** (cheap, one module per process, `unset TRACKER_AUTH OR_KEY_CMD;` prefix — a set token
   turns server tests into blanket 401s):
   `python3 -m unittest -q tests.test_ui_modules`, `tests.test_page_bundle`, `tests.test_ui_theme` (from W1),
   `tests.test_ui_primitives` (from W2), `tests.test_ui_nav` (from W3), `tests.test_ui_widgets` (from W4), plus
   every module the wave's slices touched. Not `make check`.
4. **Visual check at barriers W1, W3, W4, W5** — one `sonnet` agent with a browser (claude-in-chrome or a
   the local orchestration app's browser-core web session on localhost): `make serve` in the worktree (foreground there, on a free
   port; stop it by its own PID — never `pkill -f aitracker`, that kills the user's live dashboard), then both
   views (`?ui=classic`, `?ui=next`) × light and dark. Two artefacts per view × mode:
   - a **computed-style probe**: a fixed JS snippet evaluated in the page that records `getComputedStyle` colour,
     background, border-colour, radius, font-size of a fixed selector list per view (classic: `.side .sitem`,
     `header.hd .hero`, `.card`, `.chip`, `.toast`, `#msgmodal .modal`, `.vttoolbar`; CR: `.cr-tile`,
     `.cr-rail-row`, `.crd-panel`, `.cr-dialog`, `.compose-card`, `.usage-mix`, `.cr-topsearch-input`) into
     `reports/ui-normalisation-probe/w<n>-<view>-<mode>.json`, diffed against the W0 baseline. This is how
     "classic pixel-identical" is proven — deterministic, cheaper than image diffs;
   - one screenshot per view × mode, kept beside the probe, for the eye.
   W0's barrier records the baseline probe before any change.
   **Amendment: palette parity (user, 2026-12-21)** — from the W4 barrier on, colour is no longer compared to W0
   for classic. The probe adds a **parity pass** (§10.5): for each concept pair (classic element ↔ CR element) and
   for every token name read off `document.documentElement` and off a classic-region / CR-scope element, colour,
   background and border-colour must be **equal across views** in the same mode. Shape properties (radius,
   font-size) keep their W0 comparison.
5. **Ship (W6)** — visual pass (all four combinations + `auto` OS flip); ONE adversarial review of the
   implementation (`opus`, `tracker-gap`-aware, briefed to assume the report is false; grep + `sed` ranges, no
   broad `git diff` — reviewers stall on it; split into 2–3 reviewers by wave); reconcile in
   `reports/ui-normalisation-reconcile.md`; a cheaper agent applies accepted fixes. **Amendment: palette parity
   (user, 2026-12-21)** — the post-implementation (fable) review carries the §10.6 checklist item: palette parity
   verified **both directions, both modes**, by computed-style probe on both views, not by reading CSS. Then
   `/branch-sync` (`sonnet`)
   and `/tracker-push` (which commits, runs `make check` once — the gate — and pushes the branch, then
   `personal/main`).
6. **Load-time errors the gate cannot see.** One `<style>` and one `<script>`: a throw or a stray `*/` in any file
   silently kills everything after it. Two guards are run by **every slice** before returning:
   `tests.test_page_bundle` (executes the whole assembled JS in node; `test_bundle_executes`) and S1's CSS
   balance check in `tests.test_ui_modules`. `node --check` on each JS file the slice edited.

---

## 2. Cross-cutting technical decisions (one place, so parallel slices agree)

### 2.1 Files

Five new web files, all Shared (born in S2 so the load order is fixed from day one; `ui.css`, `shared.css`,
`shared.js` start as a one-line header comment):

| File | Holds | First filled in |
|---|---|---|
| `aitracker/web/tokens.css` | semantic tokens (light/dark pairs, the only colour literals), classic alias blocks (literal), `.tracker-next` re-point block, classic view hold, `@keyframes ui-pulse`, later `--term-*` | S2 |
| `aitracker/web/ui.css` | component tokens, `.ui-*` primitives, the focus ring | S3 |
| `aitracker/web/ui.js` | `window.UI`: theme, palette, view, DOM helpers, primitives, modals, nav | S2 (theme/palette), S3, S4 (view) |
| `aitracker/web/shared.js` | Layer B widgets moved verbatim from `app.js` | S4 |
| `aitracker/web/shared.css` | the moved widgets' CSS | S4 |

Two new test helpers / tests: `tests/_websrc.py` (S1), and test modules `test_ui_modules.py` (S1),
`test_ui_theme.py` (S2), `test_ui_primitives.py` (S3), `test_ui_nav.py` (S4), `test_ui_widgets.py` (S5).

### 2.2 Load order — `page.py` and `scripts/bundle.py` (S2)

`aitracker/page.py` (today `:12-34`):

```python
SHARED_CSS = ("tokens.css", "ui.css", "shared.css")   # Shared foundation + widgets, before app.css
SHARED_JS = ("ui.js", "shared.js")                     # before app.js; bundle.py keeps the same tuples

def build_page():
    ...
    js = ("\n".join(read(n) for n in SHARED_JS) + "\n" + read("app.js") + read_ext(".js")).replace(LIVE_MARK, ...)
    ...
    css = "\n".join(read(n) for n in SHARED_CSS) + "\n" + read("app.css") + read_ext(".css")
    return html.replace("__CSS__", css).replace("__JS__", js)
```

The `"\n"` joins are deliberate: a file ending in a `//` comment with no newline would otherwise swallow the next
file's first line. The marker substitutions (`LIVE_MARK`, the six poll markers, `TERM_TAB_MARK`) keep running over
the whole JS string, unchanged.

`scripts/bundle.py:inlined_page()` (today `:54-61`) gets the same two tuples, hard-coded with a comment pointing at
`page.py` (Q13 option a), and inlines them in the same order before `app.css` / `app.js`. Its triple-quote assert
stays. S1's parity test (§3, S1-d) imports both and fails if the tuples differ.

### 2.3 `index.html` regions (S2)

Each top-level `<body>` child (`index.html:17-251`) gets `data-region`:

| Node | `data-region` |
|---|---|
| `svg.brandsprite` (icon `<symbol>`s), `#recovery-banner`, `#diffmodal`, `#msgmodal` | `host` |
| `div.app`, `footer.foot` | `classic` |
| `#toasts` | `classic` until CR4, then `host` (it is hidden in CR mode today via `CLASSIC_SIBLINGS`, `ext_cr_boot.js:228`) |
| `#nextRoot` | `cr` |

The first-run scrim is created by CR code at runtime outside `#nextRoot`; it carries the `.tracker-next` scope
class and gets `data-region="cr"` where it is built (`ext_cr_boot.js`, `buildFirstRun`).

### 2.4 Token selectors (S2)

```css
/* tokens.css — Shared foundation. The only file that may hold a colour literal. */
:root { /* non-colour: --space-*, --radius*, --font-*, --fs-*, --lh-*, --fw-*, --motion-*, --ease-*, --z-* */ }
:root:not([data-theme="dark"]) { /* semantic LIGHT: today's ext_cr.css:38 block values */ }
:root[data-theme="dark"]       { /* semantic DARK:  today's ext_cr.css:319 block values */ }

/* classic aliases — LITERAL classic values, selectors copied verbatim from app.css:1-2, 15-17, 83-84 */
:root, html[data-term-theme="black"] .vttermwrap, html[data-term-theme="black"] .vtmodal,
html[data-term-theme="black"] #ext_vt.vtfull { --app:#0c0f15; --card:#0e121a; ... }
html.light, html[data-term-theme="light"] #ext_vt.vtfull { --app:#f4efe3; --card:#fbf8f0; ... }

/* CR: classic names re-pointed at semantic ones — fixes the 7 leaking widgets inside the CR */
.tracker-next { --card: var(--surface-raised); --text: var(--text-primary); --line: var(--line-default); ... }

/* Classic hold until S7 (Q18 a): semantic names carry classic values in the classic and host regions
   while the classic view shows. Scoped by region, so a CR-scoped root (first-run scrim) is untouched. */
html[data-view="classic"]:not([data-theme="dark"]) :is([data-region="classic"], [data-region="host"]) { --surface-raised:#fbf8f0; ... }
html[data-view="classic"][data-theme="dark"]       :is([data-region="classic"], [data-region="host"]) { --surface-raised:#0e121a; ... }
```

**Two specificity traps this layout closes:**
- Every semantic declaration is removed from `.tracker-next { … }` and `.tracker-next.is-dark { … }` in
  `ext_cr.css` (moved to `tokens.css`). A leftover re-declaration on a scope element shadows the html-level dark
  value — the exact bug the comment at `ext_cr_boot.js:140-165` documents. The re-point block above is safe: it
  holds only `var()` references, which resolve against the element's inherited semantic values.
- The classic alias blocks keep the `html[data-term-theme="black"] .vttermwrap …` selectors (`app.css:1`) — they
  pin the terminal subtree to classic dark when `TERM_THEME=black`. Dropping them re-colours terminals in light
  mode.

**Gradient split (Q2-tints a).** `ext_cr.css:56` (light) and `:321` (dark) define `--surface-page` as a gradient.
S2 sets `--surface-page` to a flat colour — the gradient's worse-contrast stop: light `#DFEAEC`, dark `#24211C` —
and `--surface-page-tex` to today's gradient. The seven `background: var(--surface-page)` uses
(`ext_cr.css:438`, `ext_cr_board.css:45`, `ext_cr_boot.css:107,435`, `ext_cr_detail.css:495,548,1384`) become
`var(--surface-page-tex)` (pixel-identical). `ext_cr_board.css:251` uses `color: var(--surface-page)` — a gradient
in a `color` slot is invalid and falls back to inherited colour today; with the flat colour it starts working.
That is the one intended visible CR change in S2 besides the seven leak widgets; the S2 visual check names it.

### 2.5 The `UI` namespace — signatures (S2–S4)

`ui.js` is one IIFE that **only defines** `window.UI` at load: no DOM writes, no listeners, no reads of any
`app.js` global at top level (S1-d asserts it). Listeners and hosts install lazily on first use.

```js
// DOM helpers (S3)
UI.h(tag, attrs, ...children) → Element   // attrs: class|className, style (string|object), dataset,
                                           // on<event>: fn → addEventListener, text, html (raw, caller-escaped),
                                           // boolean attrs; children: string→text, Node, arrays flattened,
                                           // null/false/undefined skipped. h(tag, attrs, [kids]) still works,
                                           // so board.js:790 / dialogs.js:39 call shapes migrate by rename.
UI.esc(s) → string                         // & < > " ' escaped (superset of app.js:395 esc)
UI.cx(...parts) → string                   // strings, arrays, {cls: bool}; dedupes, drops falsy
UI.variants(name, opts) → {"data-<key>": value, ...}   // validates against UI[name].variants, fills
                                           // UI[name].defaults, unknown key → default + one console.warn per key
// Each builder carries its maps as plain array literals (the self-check parses them):
//   UI.button.variants = {kind: ["solid","outline","ghost","icon","danger"], size: ["sm","md"]}
//   UI.button.defaults = {kind: "outline", size: "md"}

// Primitives (S3) — every option optional; server-provided state names/labels, never derived thresholds
UI.chip(text, {kind:"badge"|"filter", tone, state, icon, title, pressed, onClick}) → Element
UI.dot(state, {pulse}) → Element
UI.loader(kind /*line|ring*/, {state, static}) → Element
UI.button(label, {kind, size, icon, pressed, title, onClick}) → Element
UI.icon(name, {size}) → Element;  UI.icon.html(name, cls) → string   // _icoHTML (app.js:91) + _icoStyle move here
UI.tooltip(el, text, {placement, delay}) → void                     // one lazily created .ui-tooltip host
UI.seg(items /*[{value,label,icon}]*/, {value, onChange, size, role:"tabs"|"toggle"}) → Element
UI.input({kind:"text"|"search"|"area", value, placeholder, ariaLabel, onInput}) → Element
UI.modals.open({title, body, actions, size:"sm"|"md"|"lg"|"media", onClose, adopt}) → {el, close, raise}
UI.modals.front() → layer|null;  UI.modals.closeAll() → void
//   z-index: calc(var(--z-modal) + index); front = last opened; scrim click raises a covered layer or closes the
//   front; ONE document keydown listener (installed on first open) closes the front on Escape unless
//   document.activeElement.closest('.xterm, .vttermwrap, [data-own-escape]') — the ext_vt.js:1336 rule;
//   focus trap, focus restore, body scroll lock, aria-modal. `adopt: el` wraps an existing node
//   (#msgmodal/#diffmodal) instead of building one, so index.html markup need not change in S5.
UI.popover(anchor, content, {placement}) → {el, close}
UI.toast(msg, {sub, kind, action, ms}) → void      // host = #toasts if present, else a lazily created .ui-toasts
UI.banner({kind:"info"|"warn"|"error"|"recovery", text, actions, dismissible}) → Element
UI.meter(value, {max, kind:"bar"|"ring"|"stack", parts, state}) → Element
UI.spark(series, {kind:"line"|"bars"}) → Element   // --series-1..8 then --series-other
UI.copy(text, {html, label}) → Element

// Mode / palette (S2)
UI.theme.apply(mode /*auto|light|dark*/) → void   // sets html[data-theme], toggles html.light (migration),
                                           // toggles .is-dark on EVERY .tracker-next (migration), updates
                                           // meta#themecolor, persists localStorage['tracker.theme'], dispatches
                                           // 'themechange' {theme: resolved} (ext_vt.js:1998 listens);
                                           // 'auto' follows prefers-color-scheme and re-applies on its change
UI.theme.current() → "auto"|"light"|"dark";  UI.theme.resolved() → "light"|"dark"
UI.palette.apply(id) → void                // 'tracker' REMOVES data-palette (stock = no attribute)
UI.palettes = [{id: "tracker", name: "Tracker", modes: ["light", "dark"]}]

// View switcher, Shared host (S4, Q14 a)
UI.view.set(mode /*classic|cr*/) → void    // html[data-view], hides [data-region=classic] or [data-region=cr],
                                           // persists localStorage['tracker.ui'] ('classic'|'next' kept as the
                                           // stored values), dispatches 'ui:view' {mode}
UI.view.current() → "classic"|"cr"

// Navigation seam (S3 builds it, S4 wires it)
UI.nav.on(target, fn) → off()              // one handler per target; re-registering replaces
UI.nav.open(target, args) → any            // calls the handler synchronously and returns its value; with no
                                           // handler, dispatches CustomEvent('ui:navigate', {target, args}) on
                                           // document and returns undefined
```

**Nav targets** (fixed here so slices D, E, F, G* agree): `insights`, `config` `{section}`, `session` `{id}`,
`detail:stale` `{id, label}`, `model-update-notice` `{…today's args}` (returns DOM), `streams:recover`, `toast`
`{title, meta}` (until CR4), `first-run`. The design's `config:<section>` / `session:<id>` spellings map to
target + args.

### 2.6 Tests read sources through one helper (S1)

`tests/_websrc.py`: `WEB` path; `read(name)`; `page_html()`/`page_js()`/`page_css()` (from `build_page()`);
`find_def(symbol) → (filename, source_of_the_definition)` scanning every `web/*.js` for
`function <symbol>(` / `<symbol> = function` / `const <symbol>=`. S4 repoints every test that slices a moved
symbol out of `"app.js"` to `find_def`, so later moves never break location-coupled tests again.

---

## 3. Module 1 — Shared

### S1 Ratchet + manifest (W0, slice A, `sonnet`)

**Files (new only):** `tests/test_ui_modules.py`, `tests/_websrc.py`.

**What it builds** (stdlib only):
- (a) `MANIFEST = {"app.css": "classic", "app.js": "classic", "ext_cr.css": "cr", …, "ext_vt.js": "shared",
  "ext_vt.css": "shared", "ext_compose.js": "shared", "ext_compose.css": "shared", "ext_models.js": "shared",
  "ext_models.css": "shared", "ext_health.js": "shared", "ext_zz_recovery.css": "shared",
  "ext_launch.*"/"ext_run.*": "classic", "ext_insights.js"/"ext_zz_insights.css"/"ext_z_lineage.css": "cr",
  "index.html": "host"}` — every file under `aitracker/web/` except `vendor/` must appear exactly once;
  `REGION_MAP = {"svg.brandsprite": "host", "div.app": "classic", "footer.foot": "classic", "#nextRoot": "cr",
  "#toasts": "classic", "#recovery-banner": "host", "#diffmodal": "host", "#msgmodal": "host"}` — every top-level
  body child (parsed with `html.parser`) matches exactly one entry; from S2 on, its `data-region` must equal the
  map (asserted only when the attribute exists, so S1 is green on today's code).
- (b) ratchet metrics, **per file**, in `BASELINE = {(metric, file): n}`: colour literals (hex/`rgb(`/`rgba(`/
  `hsl(`) in CSS outside `tokens.css` — excluding `url("data:…")` SVG payloads; `var(--x, #hex)` fallbacks
  (`grep -cE 'var\(--[a-z0-9-]+, *#[0-9a-fA-F]'` — today 287: dialogs 194, boot 74, app.css 6, detail 5,
  models 4, lineage 3, term 1); `z-index` literal lines outside `tokens.css`/`ui.css` (today 47); undefined
  `var(--name)` with no fallback (names defined nowhere — today includes `--accent`); `title=` attributes in JS;
  Escape-handling sites (`'Escape'`/`"Escape"` in keydown handlers) per JS file (today ~40 in 8 files).
  Assertion: measured ≤ baseline. The failure message prints the new number so the barrier owner can lower it.
- (c) cross-module counts per direction: identifiers (top-level `function`/`var`/`let`/`const` names defined in
  one module's files, referenced in another module's files, local re-definitions excluded; `RUNTIME_BRIDGE`
  allowlist = `cur EXT poll lastData cachedJSON sessions flags uiState trackerReadOnly LIVE $`) — baseline ~120
  names CR→classic; `CR.`/`window.CR.` call sites in shared/classic files (today 7 + the `ext_vt.js:4204`
  definition); **DOM reads** — string arguments of `getElementById`, `$(`, `querySelector(All)`, `closest`,
  `matches` and `CLASSIC_SIBLINGS`-style selector arrays in each JS file, resolved to an `index.html` region by id
  or class, counted when the region belongs to another view module (today: `ext_cr_boot.js` → `.app`,
  `footer.foot`, `#toasts`, `#classicInsights`, `#tryNext`).
- (d) load order: if `page.SHARED_CSS`/`SHARED_JS` exist, `bundle.py` (loaded with `importlib` as
  `test_page_bundle.py:422-427` already does) defines equal tuples; the built page's CSS starts with
  `tokens.css`'s first line and JS with `ui.js`'s; `ui.js` has no top-level statement other than the IIFE that
  assigns `window.UI` (static parse: the file is `(function(){ … })();` plus comments). Before S2 both absent →
  pass.
- (e) contrast helpers ported from the local orchestration app `lib/color.ts`: `normalize_hex`, `relative_luminance`,
  `contrast_ratio`, `pick_foreground`, plus `parse_color` (hex3/6/8, `rgb()`/`rgba()` composited over the
  surface) and `color_mix_srgb(a, pct, b)`; a token resolver that reads `tokens.css` once it exists and, before
  that, the `.tracker-next` (light) / `.tracker-next.is-dark` (dark) blocks of `ext_cr.css`, following `var()`
  chains. Floors per palette × mode: `--text-primary` on page ≥ 7:1, `--text-muted` on page ≥ 4.5:1, each
  `--text-s` on `--surface-s` ≥ 4.5:1, `--state-*` and `--series-*` vs page ≥ 3:1, `--line-focus` vs page
  ≥ 3:1, `--term-ansi-*` on `--term-bg` ≥ 4.5:1 once defined. Page = the flat colour; while it is still a gradient,
  the worse stop (§2.4). Today's failing pairs go in `CONTRAST_WAIVERS = {(palette, mode, fg, bg): measured_ratio}`;
  a waived pair may not get worse.
- (f) CSS syntax guard for every `web/*.css`: `/*` count == `*/` count, and `{`/`}` balance outside comments and
  strings (generalises `test_page_bundle.py:352`).

**Red proofs (each re-run, then reverted):** add `color:#123456` to `ext_cr_board.css`; add
`window.CR.openSession(1)` to `app.js`; add `document.getElementById('tryNext')` to `ext_cr_board.js`; add a new
`web/ext_foo.js` not in the manifest; append a stray `*/` to `ext_run.css`; set a waived pair's ratio worse.
Each must fail its named test.

**Local run:** `tests.test_ui_modules`, `tests.test_page_bundle`.

**Visual:** none (test-only). Barrier W0 records the baseline probe (§1.4).

### S2 Tokens + mode + palette + regions + load order (W1, slice B, `sonnet`)

**Files:** new `tokens.css`, `ui.js` (theme/palette only), `ui.css`/`shared.css`/`shared.js` (header comment
only); `aitracker/page.py`; `scripts/bundle.py`; `index.html` (first-paint script `:6`, `data-region` on body
children); `app.css` (delete `:1-2`, `:15-17`, `:83-84` token blocks — moved verbatim); `ext_cr.css` (delete the
semantic declarations of the `:38` and `:319` blocks — moved; `:438` → `-tex`); `ext_cr_board.css:45`,
`ext_cr_boot.css:107,435`, `ext_cr_detail.css:495,548,1384` (`-tex`, one token each); `ext_cr_boot.js` theme
section (`:96-215`) and `setUiMode` (one line: set `data-view`); `app.js:391` `setTheme` and `:376`
`applyTermTheme`; `tests/test_ui_modules.py` (switch the token resolver to `tokens.css`, lower baselines);
existing tests repointed: `tests/test_state_color_parity_app.py` (asserts classic-vs-CR hex parity by reading
`app.css`/`ext_cr.css` — repoint to `tokens.css` selectors), `tests/test_term_theme.py`,
`tests/test_cr_logic.py` (theme/`tracker.theme` assertions), `tests/test_integration.py` and
`tests/test_term_vt_client.py` (`localStorage.theme`, `setTheme`).

**Changes:**
1. `tokens.css` per §2.4, seeded with **today's exact values** (semantic light = `ext_cr.css:38` block, dark =
   `:319` block, classic aliases verbatim). Adds the design's new names with values that already exist:
   `--accent` (= classic `--blue` in classic, CR `--text-link`-family in CR — defines the missing token so
   `.unread-mark` stops falling back), `--state-wait`, `--flow-human`/`--flow-1..5` (from the lineage colours in
   `ext_z_lineage.css`), `--series-1..8` (= `--insight-series-1..8`), `--series-other`, `--series-seq-1..7`,
   `--series-ink`, `--radius` + derived steps, `--z-base/-popover/-modal/-toast/-tooltip`, motion tokens, one
   `@keyframes ui-pulse` (body copied from `ext_cr_board.css:1619-1621`; the two existing keyframes stay until CR2).
   **Tints stay explicit** (today's hand-picked hexes); `color-mix()` derivation waits for S7 (Q2-tints).
2. `ui.js`: `UI.theme`, `UI.palette`, `UI.palettes` per §2.5. `setTheme(t)` in `app.js` becomes
   `function setTheme(t){ UI.theme.apply(t) }` plus its classic-only `#themebtn` icon update kept where it is;
   `ext_cr_boot.js`: `getThemePref/setThemePref/resolveTheme/applyTheme` delegate to `UI.theme`;
   **`syncClassicTheme` and its re-entrancy guard and the first-paint sync call (`:203-215`) are deleted**.
   Both `'themechange'` (ext_vt) and CR's `'theme:changed'` events keep firing (UI.theme dispatches the first; CR's
   own `applyTheme` keeps emitting the second).
3. First-paint script (`index.html:6`), replacing the classic-only one:
   reads `localStorage['tracker.theme']`, else legacy `localStorage.theme`, else `auto` (Q10 a) → resolves with
   `matchMedia`; sets `data-theme`, toggles `html.light`; sets `data-palette` only for a non-stock id; sets
   `data-view` from `localStorage['tracker.ui']` (`next` → `cr`, else `classic`) and honours `?ui=`;
   keeps the existing `iconStyle`/`--ico-scale` lines. Wrapped in `try{}catch(e){}` as today.
4. `data-region` attributes (§2.3) and the classic hold block (§2.4).
5. `page.py` / `bundle.py` per §2.2.

**Tests that go red without the change — `tests/test_ui_theme.py`:**
- `test_page_css_starts_with_tokens` / `test_page_js_starts_with_ui` (built page);
  `test_bundle_inlines_shared_before_app` (call `inlined_page()`; index of `tokens.css` text < index of `app.css`
  text).
- `test_no_semantic_token_on_cr_scope_selectors` — no `--surface-`/`--text-`/`--line-`/`--state-` declaration
  with a literal value inside a `.tracker-next…{}` rule in any `ext_cr*.css` (the shadowing guard).
- `test_classic_alias_values_unchanged` — a pinned dict of every classic alias value from `app.css:1-2,15-17,83-84`
  at `84cd7b3` equals what `tokens.css` declares under the same selectors (the pixel-identity proxy).
- `test_classic_hold_covers_shared_widget_tokens` — every semantic name read by a Shared file has a classic value
  in both hold blocks.
- `test_surface_page_is_flat` — `--surface-page` resolves to a colour in both modes; `--surface-page-tex` holds
  the gradient; no `background: var(--surface-page)` remains.
- `test_first_paint_script` (node, `skipUnless(node)`): stub `localStorage`/`matchMedia`/`document.documentElement`
  and run the extracted inline script — `{theme:'light'}` → `light`; `{'tracker.theme':'auto'}` + OS dark →
  `dark`; neither → follows OS; `{'tracker.ui':'next'}` → `data-view="cr"`.
- `test_ui_theme_apply` (node): `UI.theme.apply('dark')` sets `data-theme`, removes `html.light`, adds
  `.is-dark` to every `.tracker-next`, persists `tracker.theme`, dispatches `themechange`.
- `test_sync_classic_theme_removed` (static).
- In `test_ui_modules`: undefined-var count drops (`--accent`), and the contrast resolver now reads `tokens.css`.

**Local run:** `tests.test_ui_modules`, `tests.test_ui_theme`, `tests.test_page_bundle`,
`tests.test_state_color_parity_app`, `tests.test_term_theme`, `tests.test_cr_logic`, `tests.test_term_vt_client`,
`tests.test_cr_msgmodal_light_theme_bridge`, `tests.test_cr_dialog_theme_and_close_label`,
`tests.test_classic_reduced_motion`; then `make bundle` builds and `dist/tracker.py --selfcheck` is NOT required
(bundle is optional packaging) but `python3 scripts/bundle.py` must exit 0.

**Visual (barrier W1):** classic probe identical to W0 in both modes; CR probe identical except the seven leak
widgets (`.compose-card`, `.vtfindbar`, `.usage-mix`, `.ctx-*`, `.image-gallery*`, `.recovery-banner`,
`.prompt-complete`) and `.cr-topsearch-mark`'s text colour (§2.4). Switching views no longer flips brightness
(one mode).

### S3 Primitives (W2, slices C1 + C2, `sonnet` each, parallel)

**C1 files:** `ui.js` (append DOM helpers + primitives + `UI.modals` + `UI.popover` + `UI.toast` + `UI.nav`),
`ui.css` (component tokens `--chip-h --btn-h --card-pad --input-h` with `[data-density="compact"]`; every `.ui-*`
rule; the one focus ring `:focus-visible { outline: 2px solid var(--line-focus); outline-offset: 1px }` for
`.ui-*` and every `button, [role=button], a, input, select, textarea` outside the CR, whose own ring at
`ext_cr.css:462` is equivalent and is removed in CR2); `app.js:88-96` (`_icoHTML`, `ico`, `_icoStyle` move into
`UI.icon.html`; `ico()` stays as `function ico(n,c){return UI.icon.html(n,c)}`).
**Not in S3** (moved to the view steps that restyle them, to keep S3 visually neutral and off view files): the
classic `toast()` wrapper (CL1) and CR `toast()` wrapper (CR4). The design's S3 list is otherwise unchanged; the
view-local-first cut stands (`toggle/empty/table/kv/row` are built in their view, §4.2 of the design).

**C2 files:** new `tests/test_ui_primitives.py`, written from the signatures in §2.5 (not from C1's code), so it
is an independent check:
- node smoke (reuse the DOM shim style of `tests/test_page_bundle.py:_JS_PREAMBLE`, extended with
  `createElement`/`setAttribute`/`classList`/`appendChild`/`addEventListener`/`dispatchEvent`/`activeElement`):
  each builder called with **no options** returns an element whose `data-*` equal its `defaults`;
  `UI.variants('button', {kind:'nope'})` → default + exactly one `console.warn` across two calls;
  `UI.cx('a', ['b', 'a'], {c: true, d: false})` → `"a b c"`; `UI.esc('<"&\'>')`;
  `UI.h('div', {class:'x', onclick: f}, 'a', [UI.h('i'), null])` structure;
  modal stack: open A, open B → `front()` is B, Escape closes B, Escape with `activeElement` inside `.xterm` closes
  nothing, scrim click on A's scrim raises A; `UI.nav.on('t', () => 42); UI.nav.open('t') === 42`; open without a
  handler dispatches `ui:navigate`; `UI.toast` with no `#toasts` creates `.ui-toasts`.
- static: every `UI.<name>.variants` key/value has a `.ui-<name>[data-<key>="<value>"]` rule in `ui.css`; every
  `.ui-*` class in `ui.css` has a builder; no file other than `ui.css` declares a `.ui-` selector; `ui.js`
  installs no listener at load (no top-level `addEventListener`).
- `node --check aitracker/web/ui.js`.

**Red proofs:** delete one variant rule from `ui.css`; make Escape close all layers; register a load-time
`document.addEventListener` in `ui.js`.

**Local run:** `tests.test_ui_primitives`, `tests.test_ui_modules`, `tests.test_page_bundle`; after C1 returns,
C2's suite must pass against C1's code (barrier).

**Visual:** none required (nothing renders `ui-*` yet); `ico()` output byte-identical — assert in C2:
`ico('check')` before/after equal (pin today's string).

### S4 Lift shared widgets + the seam (W3, slices D + E, `sonnet` each, parallel)

**Slice D — lift (files: `app.js`, `app.css`, `shared.js`, `shared.css`, the tests listed below).**
Move **verbatim** (function bodies unchanged) from `app.js` to `shared.js`: `md` (`:398`), `mdSafe` (`:427`),
`mdBlock` (`:458`), `mermaidSvg` (`:573`), `renderMermaid` (`:1240`), `upgradeMermaidIn` (`:1263`), `termSplit`
(`:178`), `scheduleSeen` (`:1755`), `markSessionUnread` (`:1766`), `modelChip` (`:1441`), `renderImageGallery`
(`:2367`), `openImageLightbox` (`:2392`), `openDiff` (`:2683`), `closeDiff` (`:2821`), `openText` (`:2853`),
`contextSeriesHtml` (`:2874`), `contextPeakHtml` (`:2884`), `usageMixHtml` (`:2914`), `openCostModal` (`:2931`),
`openMsg` (`:3140`), `closeMsg` (`:3226`), `attachPromptComplete` (`:3367`) and the global `focusin` hook
(`:3419`), `esc` (`:395`) as `function esc(s){return UI.esc(s)}`, plus each one's private helpers that nothing
else in `app.js` uses (`find_def` + a reference grep decides). Their CSS rules move from `app.css` to
`shared.css` (selectors unchanged). Global names are preserved (one `<script>`), so **no caller changes**.
Top-level `let/const` state these functions read (`curNarr`, `_setNav`, `$`, …) stays in `app.js` and is added
to `RUNTIME_BRIDGE` with its measured count (Shared→Classic direction; may only fall).
Also in `app.js`: `:1670` → `UI.nav.open('streams:recover')`; `:1958` →
`UI.nav.open('detail:stale', {id: cur, label: sessSnapLabel})`; `:3023` →
`function pendingOpenSession(id){ closeMsg(); if (UI.nav.open('session', {id}) === undefined) pick(id); }`
(the CR handler returns `true`; with no CR handler classic keeps `pick`).
**Tests repointed to `find_def` (same commit):** every test that slices a moved symbol out of `"app.js"` —
measured candidates: `test_context_series.py`, `test_image_gallery.py`, `test_usage_mix.py`, `test_mermaid.py`
(7 `app.js` refs), `test_md_fence_xss.py`, `test_prompts.py`, `test_compose_card.py`, `test_recovery.py`,
`test_classic_markdown_and_links.py` (`_APP_JS_PATH`, `:55`), `test_header_and_cost_ui.py`, `test_job_headline.py`,
`_tsplit_dom.py` + the 12 `termSplit` tests (`test_cr_detail_action_row_responsive.py`, `test_cr_readonly_ui.py`,
`test_external_terminal_setting.py`, `test_term_launch.py`, …), `test_integration.py` (mermaid). D greps
`tests/` for each moved name and repoints exactly the symbol-location assertions (design m5); tests that read
`build_page()` need nothing.

**Slice E — seam + host (files: `ui.js` [`UI.view` section only], `ext_health.js`, `ext_vt.js` [lines
`:2608-2625`, `:3385-3395`, `:4204` only], `ext_cr_boot.js` [`setUiMode`, `getUiMode`, `CLASSIC_SIBLINGS`,
`wireEntryButton`, `applyQueryOverride`, `init` registration], new `tests/test_ui_nav.py`, repointed
`tests/test_health.py`, `tests/test_recovery.py`, `tests/test_model_update_nudge.py`, `tests/test_cr_logic.py`,
`tests/test_cr_timeline.py`, `tests/test_term_vt_exec.py`).**
1. `UI.view` per §2.5 — the generic region toggler. `ext_cr_boot.js`'s `setUiMode(mode)` becomes a listener:
   `document.addEventListener('ui:view', e => { if (e.detail.mode === 'cr') { closeMsg(); closeDiff();
   ensureMounted(); applyTheme(); loadSide(); …; showView(state.view) } emit('ui:modeChanged', …) })`, and its
   remaining callers call `UI.view.set('cr'|'classic')`. `CLASSIC_SIBLINGS` is deleted — the switcher hides by
   `data-region`, so CR code reads no classic node.
2. Entry buttons (`#classicInsights`, `#tryNext`, `index.html` classic header): bound by **classic** code in
   `app.js`? No — D owns `app.js` this wave. They are bound by `UI.view` itself at first `UI.view.current()` call:
   any element with `data-nav="<target>"` gets a click → `UI.nav.open(target)`. E adds `data-nav="insights"` /
   `data-nav="first-run"` to the two buttons (`index.html:119`) — **E owns that one `index.html` line this
   wave** (D does not touch `index.html`). CR registers `UI.nav.on('insights', () => CR.openInsights())` and
   `UI.nav.on('first-run', …)` (today's `wireEntryButton` body) in `init`.
3. CR registrations in `ext_cr_boot.js` `init`: `session` → `CR.openSession(id); return true`; `config` →
   `CR.openConfigSection(section)`; `detail:stale` → `CR.detail.stale(id, label)`; `model-update-notice` →
   `return CR.dialogs.modelUpdateNotice(…)`; `toast` → `CR.dialogs.toast({title, meta})` (until CR4).
4. `ext_health.js:39-40` → `UI.nav.open('config', {section: item.fix.target})`.
5. `ext_vt.js:2621` → `var node = UI.nav.open('model-update-notice', args)` (keeps its own fallback when
   `undefined`); `:3392` → `if (UI.nav.open('toast', {title: msg, meta: sub}) === undefined) toast(msg, sub);`
   (classic `toast` is a Classic global — counted; it drops to 0 at CL1 when `toast` becomes a `UI.toast`
   wrapper and this line becomes `UI.toast`); `:4204` `window.CR.recoverStreams = function…` →
   `UI.nav.on('streams:recover', function…)`.

**Tests red without the change — `tests/test_ui_nav.py`:**
- static: zero `CR.`/`window.CR` tokens (outside comments) in `app.js`, `ext_health.js`, `ext_vt.js`;
  `ext_cr_boot.js` contains no `.app`, `footer.foot`, `#toasts`, `classicInsights`, `tryNext` selector string;
  `CLASSIC_SIBLINGS` absent.
- node: `UI.view.set('cr')` hides `[data-region=classic]`, shows `[data-region=cr]`, sets `data-view="cr"`,
  stores `tracker.ui = 'next'`, dispatches `ui:view`; a `data-nav` click calls the registered handler.
- `test_ui_modules`: `CR.*` call-site baseline → 0; DOM CR→classic baseline → 0; identifier counts drop (the
  moved widgets now count as Shared). The barrier lowers all three.
- D's red proof: move `contextSeriesHtml` back into `app.js` → the identifier count CR→classic rises.

**Local run (D):** `tests.test_ui_modules`, `tests.test_page_bundle`, every repointed module (one per process).
**Local run (E):** `tests.test_ui_nav`, `tests.test_ui_modules`, `tests.test_page_bundle`, `tests.test_health`,
`tests.test_recovery`, `tests.test_model_update_nudge`, `tests.test_cr_logic`, `tests.test_cr_timeline`,
`tests.test_term_vt_exec`, `tests.test_cr_crossview`.

**Visual (barrier W3):** probe identical to W1 in both views × modes; switch views both ways; open Insights and
first-run from classic; health Fix button opens Config; recovery reload path still fires (force a stream failure
or call `UI.nav.open('streams:recover')` in the console).

### S5 Restyle shared widgets (W4, slice F, `sonnet`)

**Files:** `shared.js`, `shared.css`, `ext_compose.js/.css`, `ext_health.js`, `ext_zz_recovery.css`,
`ext_models.js/.css`, new `tests/test_ui_widgets.py`. **Not** `index.html`, not `tokens.css`, not any `ext_cr*`
or `app.*` file (a widget call site inside a view file is switched by that view's slice, against the
signatures below).

**Changes (one widget at a time, each independently revertible inside the slice):**
- C setup-health → `UI.banner({kind:'warn'})` + `UI.button`; Fix → `UI.nav.open('config', …)` (already from S4).
- D recovery banner → `.ui-banner[data-kind=recovery]` styling for `#recovery-banner` (markup id kept).
- E unread marker → `UI.chip('', {kind:'badge', tone:'unread'})` (`.unread-mark` reads `--accent`, now defined).
- F cost modal → `UI.modals.open({size:'md'})`; token mix → `UI.meter(…, {kind:'stack', parts})`.
- G context sparkline + peaks → `UI.spark` / `UI.meter`.
- H image gallery → `ui-card[data-kind=section]` + lightbox `UI.modals.open({size:'media'})`.
- J/K note item (Q11 a): new `noteItem(note, {onSend, onDelete, onPause, onSendNow, readonly}) → Element` in
  `shared.js`, built from `UI.chip(tone:'state'|'scope')`, `UI.button(kind:'icon')`, and a pause toggle; the toggle
  becomes the Shared primitive `UI.toggle({checked, label, onChange})` (added to `ui.js` by F — F is the only
  `ui.js` writer in W4). Classic `renderNotes` (`app.js:3437`, H) and CR `renderPlan` (`ext_cr_detail.js:3042`,
  G2) switch to `noteItem` in their own slices.
- L prompt completion → `UI.popover`.
- M compose card → `ui-card[data-kind=floating]`; model picker → `UI.chip(tone:'model')`, `UI.h` replaces its
  `el()` (`ext_models.js:5`).
- Shared model chip: `modelChip(m, {size})` (moved in S4) → `UI.chip(tone:'model')`. Board's private
  `modelChip` (`ext_cr_board.js:781`) is deleted by G1, calling the shared one.
- Markdown re-scopes: `md`/`mdBlock` output gets `ui-` classes for code blocks + `UI.copy` code-copy; the CR's
  `.cr-rendered-md` re-scopes are deleted by G2/G3 in their files.
- `#msgmodal`/`#diffmodal`: `openMsg/openText/openDiff` open through `UI.modals.open({adopt: $('msgmodal')})` —
  markup unchanged, Escape/stack/focus come from the router. The CR's token clone of `#msgmodal`
  (`ext_cr_boot.css:160-303`) is deleted in W5 (X2), after both are in.
- `--um0..3` (`app.css:3`) → `--series-1..4` in the widgets; the `--um*` declaration itself is deleted by H.
  **Amendment: palette parity (user, 2026-12-21)** — D moved the declaration to `shared.css:5` in W3, so **F**
  deletes it (not H). F also carries the §10.3 F list (series/diagram/scrim/shadow/undefined-var replacements in
  `shared.*`, `ui.js`, `ext_models.*`, `ext_compose.css`, `ext_zz_recovery.css`).

**Tests — `tests/test_ui_widgets.py`:** for each shared file, no classic alias name (`--card --text --line
--raised --amber --chipbg --muted --line2 --head --dim --um0..3 --st-*`) and no colour literal; node render of
`contextSeriesHtml(fixture)`, `usageMixHtml(fixture)`, `noteItem(fixture)` → contains `ui-` classes and no inline
colour; `noteItem` is defined once and called from both `renderNotes` and `renderPlan` (asserted at barrier W4,
after G2/H). Ratchet per file lowered at the barrier.
**Local run:** `tests.test_ui_widgets`, `tests.test_ui_modules`, `tests.test_page_bundle`,
`tests.test_compose_card`, `tests.test_prompts`, `tests.test_usage_mix`, `tests.test_context_series`,
`tests.test_image_gallery`, `tests.test_health`, `tests.test_recovery`, `tests.test_mermaid`,
`tests.test_md_fence_xss`, `tests.test_header_and_cost_ui`, `tests.test_queue_note*`/notes modules (grep
`renderNotes|noteitem`).
**Visual:** each widget in **both** views × modes (a Shared widget is checked where each view hosts it). Classic
values hold via the region-scoped hold, so classic probes must not move. **Amendment: palette parity (user,
2026-12-21)** — superseded: T deletes the hold in W4 (PP0), so a Shared widget must render the **same colours in
both views** per mode (§10.5 parity pass), not classic's W0 colours.

### S6 Terminal core palette (W4, slice T, `sonnet`) — owns the terminal family this wave

**Amendment: palette parity (user, 2026-12-21)** — T runs **PP0 (palette flip, §10.2)** as its first sub-step,
before the S6 work below, because T is the W4 owner of `tokens.css`. T also owns `tests/test_ui_theme.py`,
`tests/test_state_color_parity_app.py` and `tests/test_term_theme.py` for W4 and writes `PaletteParityTest` (§10.4).

**Files:** `tokens.css` (append `--term-bg --term-fg --term-cursor --term-selection --term-ansi-0..15` per mode;
`html[data-term-theme="black"]` pins the terminal subtree to the stock dark `--term-*`), `ext_vt.js`
(`_xtermTheme` `:1928` reads `--term-*`, building xterm's `{background, foreground, cursor, selectionBackground,
black, red, …, brightWhite}`; the `rgba(76,141,255,.35)` literal goes), `ext_vt.css`, `ext_run.js/.css`
(`sgrClass` classes `.a30…a107` read `--term-ansi-*` — row 54), `tests/test_term_theme.py`.
Also CL3's terminal-chrome half (below) — same files, same slice.
**Tests:** `test_term_theme` extended: node-evaluate `_xtermTheme` with a `getComputedStyle` stub that returns
distinct values per `--term-*` name → the returned object carries all 16 ANSI keys from those values;
`test_ui_modules` ANSI floor (4.5:1 on `--term-bg`, waivers with measured ratios for slots that cannot meet it);
`.a31` etc. in `ext_run.css` reference `var(--term-ansi-1)`.
**Local run:** `tests.test_term_theme`, `tests.test_term_vt_client`, `tests.test_term_vt_exec`,
`tests.test_term_vt_*` (each its own process — PTY timing tests flake under load; A/B against base before blaming
the change), `tests.test_ui_modules`, `tests.test_page_bundle`.
**Visual:** open a terminal in each view × mode, `TERM_THEME=black` and `app`; run `ls --color; printf` an ANSI
palette line.

### S7 Converge (W5, slices X1 + X2 + haiku sweepers)

**X1 (`sonnet`) — `tokens.css`, `ui.css`, `tests/test_ui_modules.py`, `tests/test_ui_theme.py`:**
`--surface-s: color-mix(in srgb, var(--state-s) 12%, var(--surface-page))`,
`--line-s: color-mix(in srgb, var(--state-s) 40%, var(--surface-page))` for every state (Q2-tints a), ink stays
explicit; delete the classic hold blocks and the classic alias blocks — **but keep their values as the registered
`classic` palette** (Q1-palette a): `[data-palette="classic"][data-theme=…]` blocks + `UI.palettes` entry; the
Config → Interface picker (Q15 a) lists `UI.palettes` — the picker itself is a CR file (`ext_cr_dialogs.js`), done
by X2. Delete `@keyframes cr-board-pulse`/`crd-pulse` remnants if CR2 left any.
**Sweepers (`haiku`, one per file, mechanical, exact mapping table supplied by X1 from the design §4.1 token
table):** replace each remaining classic alias name with its semantic name; replace `html.light <sel>` with
`:root:not([data-theme="dark"]) <sel>` and `.tracker-next.is-dark <sel>` with `:root[data-theme="dark"] <sel>`;
delete any remaining `var(--x, #hex)` fallback's `, #hex` part (valid only because the undefined-var count is 0).
Files: `app.css`, `app.js`, `ext_launch.css`, `ext_run.css`, `ext_vt.css`, `ext_cr*.css`, `ext_zz_*.css`,
`ext_z_lineage.css`, `ext_models.css`, `ext_compose.css`, `shared.css`.
**X2 (`sonnet`) — `index.html`, `ext_cr_boot.css`, `ext_cr_boot.js`, `ext_cr_dialogs.js`, `ui.js`:** delete the
`#msgmodal` token clone (`ext_cr_boot.css:160-303`); `#toasts` → `data-region="host"`; delete the `toast` nav
handler (CR4 made CR `toast()` a `UI.toast` wrapper); `UI.theme.apply` stops toggling `html.light`/`.is-dark`;
palette picker row in Config → Interface.
**Tests:** every ratchet baseline 0 (colour literals outside `tokens.css`, fallbacks, z-index, undefined vars,
Escape sites outside `ui.js` and the terminal's own `ext_vt.js:1336` handler which is allowlisted, cross-module
DOM, `CR.*`); `RUNTIME_BRIDGE` counts only fall; `test_no_classic_alias_names` (none of the alias names declared
or read anywhere); floors hold for `tracker` and `classic` palettes × both modes; a `color-mix` tint test computes
each `--surface-s` with the S1 evaluator and holds `--text-s` on it ≥ 4.5:1.
**Visual (barrier W5):** full pass, both views × both modes × both palettes. **This is the one intended visible
change to the classic view** (it now paints with CR values on the `tracker` palette; picking `classic` in
Config restores the old look).
**Amendment: palette parity (user, 2026-12-21)** — the hold blocks and literal alias blocks are already gone (T,
PP0, W4), so X1 does **not** delete them; X1 deletes the remaining alias *names* (sweepers), the two `-rgb`
triples (`--st-working-rgb`, `--amber-rgb`) once nothing reads them, drives every `PaletteParityTest` waiver to 0,
and registers the old classic values as the `classic` palette **only** as a global
`[data-palette="classic"][data-theme=…]` block that applies to **both** views (never a `data-view` selector —
`test_no_view_scoped_colour` enforces it). The visible classic shift happened at W4, not here; W5's visual is the
palette-picker pass.

---

## 4. Modules 2 and 3 — the view steps (W4)

Row numbers are the design's §7 audit rows. Each view slice: builds with `UI.h`/`UI.cx`/`UI.esc`, styles with
semantic tokens, keeps only layout CSS, lowers its files' ratchet numbers (reported to the barrier), deletes
classes it orphans (dead-class grep: every `.cr-*`/`.crd-*`/classic class it removed from JS has no remaining
selector, and vice versa).

### Control Room (Module 2) — four slices by file

| Slice | Files (exclusive in W4) | Steps / rows | Tests (local run) |
|---|---|---|---|
| **G1** `sonnet` | `ext_cr_board.js/.css`, `ext_cr.css`, `ext_insights.js`, `ext_zz_insights.css`, `ext_z_lineage.css` | CR1: A (shell/top bar/⌘K: `.cr-topsearch-*` → `UI.input`, `UI.popover`), B (insights → `ui-card[panel]`, `UI.seg(role:'tabs')`, `UI.spark`/`UI.meter`; `--insight-series-*` → `--series-*`), I (lineage → `--flow-*`); CR2 rows 25–27, 31–36 on the board (`cr-orb-pip`/`cr-rail-dot`/`tn-dot` → `UI.dot`; `.cr-btn`/`.cr-icon-btn` → `UI.button`; `.cr-seg-btn`/`.cr-theme-seg` → `UI.seg`; board `h()` `:790` → `UI.h`, `esc` `:582` → `UI.esc`, `icon()` `:806` → `UI.icon`, private `modelChip` `:781` → shared); CR3 rows 15–18 (`.cr-tile` → `ui-card[tile][data-density=compact]`), 51–53 board meters; the `ext_cr.css:462` focus ring removed (ui.css owns it); `@keyframes cr-board-pulse` → `ui-pulse` | `test_cr_board_*`, `test_cr_rail_*`, `test_cr_topsearch`, `test_cr_topbar_layout`, `test_cr_group_by`, `test_cr_search_parity`, `test_cr_state_uniformity`, `test_cr_spine_window`, `test_cr_sessions_progress`, insights/lineage modules (grep), `test_ui_modules`, `test_page_bundle` |
| **G2** `sonnet` | `ext_cr_detail.js/.css` | CR2 detail rows (`.crd-btn`/`.crd-iconbtn`, `.crd-seg`, `.crd-pill-state`, `.crd-statchip-arts`, `.crd-note-chip`); CR3 detail cards (`.crd-panel` → `ui-card[panel]`) and meters (`.crd-spine-bar`); `renderPlan` (`:3042`) → shared `noteItem` (S5 signature); `esc` `:89` → `UI.esc`; `el(html)` `:172` stays (it parses an HTML string — a different contract from `UI.h`; noted, not unified); `.cr-rendered-md` re-scopes deleted; `@keyframes crd-pulse` → `ui-pulse` | `test_cr_detail_*`, `test_cr_agent_map_*`, `test_cr_timeline`, `test_cr_heartbeat_ui`, `test_cr_diff_expand_newtab`, `test_context_series`, `test_ui_widgets`, `test_ui_modules`, `test_page_bundle` |
| **G3** `sonnet` (+ `haiku` sweepers for the fallbacks) | `ext_cr_dialogs.js/.css`, `ext_cr_boot.js/.css` | CR1: N, O (code-copy → `UI.copy`), P, L's Quick-prompts list; CR2 dialogs rows; CR4: row 38 dialog host `.cr-scrim/.cr-dialog-*`/`.cr-popout` → `UI.modals` (one host per sub-step: Config, help, agent map, login, capability, lineage — each with its Escape test), per-file Escape handlers removed, row 40 CR `toast()` (`:273`) → `function toast(o){ UI.toast(o.title, {sub: o.meta, kind: o.kind}) }`, row 46 `cfgRow` (`:921`) → a CR-local `UI.h` row on semantic tokens; the **194 + 74** `var(--x, #hex)` fallbacks deleted (sweeper per file, only after the undefined-var check shows every `--x` defined); dialogs `h()` `:39`/`icon()` `:84` → `UI.h`/`UI.icon` | `test_cr_dialog*`, `test_cr_dialogs_*`, `test_cr_msgmodal_light_theme_bridge`, `test_cr_manage_terminals_*`, `test_cr_readonly_ui`, `test_cr_tunnel`, `test_cr_remove_session`, `test_capability_table`, `test_claude_login_settings_ui`, `test_cr_logic`, `test_ui_modules`, `test_page_bundle`; new Escape-order assertions per host in `tests/test_ui_widgets.py` are **not** G3's (F owns that file) — G3 adds them to `tests/test_cr_dialogs_poll_broadcast_seam.py`'s sibling `tests/test_cr_modal_stack.py` (new, G3-owned) |
| **G4** `sonnet` | `ext_cr_term.js/.css` | CR5 row 57: `.cr-term-pill` → `UI.chip`, `.cr-term-btn--*` → `UI.button`, `.cr-term-seg` → `UI.seg`, notices → `UI.banner`; layout-only CSS | `test_cr_term_*`, `test_cr_heartbeat_ui`, `test_term_launch`, `test_ui_modules`, `test_page_bundle` |

### Classic (Module 3) — one slice + the terminal slice

| Slice | Files (exclusive in W4) | Steps / rows | Tests (local run) |
|---|---|---|---|
| **H** `sonnet` | `app.css`, `app.js`, `ext_launch.js/.css`, `index.html` | CL1 rows 6 (`.bgtab` → `UI.seg`), 13a, 19–23, 29–30, 42, 45 (`.chip`/`.wrapchip`/`.agentbadge`/`.statusbadge`/`.livebadge`/`.activebadge` → `UI.chip`; `.dot` → `UI.dot`; `.srchbtn`/`.flagbtn`/`.mbtn`/`.mdbtn` → `UI.button`; `.searchbox`/`#noteinput`/`.runinput` → `UI.input`); classic `toast()` (`:2051`) → `function toast(msg, sub){ UI.toast(msg, {sub}) }` with `.ui-toast` reproducing classic geometry (the hold keeps colours); then `ext_vt.js:3392`'s fallback → handled by T (same wave, its file); CL2 rows 14, 44, 48, 62 (`.card` → `ui-card`, `.ring` → `UI.meter(kind:'ring')` with the `index.html` `--ring1/--ring2` svg gradient → `--series-ink`/`--series-2`, `.ovrow` KV and `.empty` as classic-local builders); CL3 launch picker (row 58) → `UI.modals`; CL4 rows 9, 11, 12a restyled in place (`renderSide` `:1346`, `sessionRow` `:1464`) on `UI.dot`/`UI.chip` (Q4 a — no merge with CR rows); `renderNotes` (`:3437`) → shared `noteItem`; `--um0..3` declaration deleted; 65 `title=` in `app.js` → `UI.tooltip` where the element is built in JS | `test_classic_*`, `test_header_and_cost_ui`, `test_job_headline`, `test_session_isolation`, `test_resume_all_ui`, `test_agents_ui`, `test_bg_job_rows`, `test_external_terminal_setting`, `test_term_launch`, list/poll modules (grep `renderSide|sessionRow`), `test_ui_widgets` (read-only), `test_ui_modules`, `test_page_bundle` |
| **T** `sonnet` | `ext_vt.js`, `ext_vt.css`, `ext_run.js/.css`, `tokens.css` | S6 (above) + CL3 classic terminal chrome (row 55): `.vttoolbar`/`.vtctxbar` buttons → `UI.button`, `.vtfindbar` input → `UI.input`, `.vtmodal` → `UI.modals.open({adopt})` keeping the terminal's own Escape (`[data-own-escape]` on the terminal container), `.vtpane` layout-only; `ext_vt.js:3392` → `UI.toast(msg, {sub})` once H's classic `toast` is a wrapper (barrier-ordered: T lands the line, the barrier confirms both); Q8 a — `ext_vt.*` stays one file, owned Shared, with `/* classic chrome */ … /* end classic chrome */` markers around the `.vt*` chrome blocks (S1 manifest records them; no split) | as in S6 |

**Visual (barrier W4):** all views × modes; CR: board, rail, detail, each dialog, an attached terminal; classic:
sidebar, header ring + chips, detail cards, background drawer, launch picker, a classic terminal, a command run.
Classic probes must equal W0 (the hold) except where a shape is deliberately normalised (radius/space scale), which
the slice lists in its summary. **Amendment: palette parity (user, 2026-12-21)** — colour no longer compares to W0:
the W4 barrier runs the §10.5 parity pass (classic ↔ CR equal per mode); shape still compares to W0. Every W4
slice also applies its §10.3 colour-replacement list and reports its `PaletteParityTest` waiver counts.

---

## 5. Slices, file ownership, models (the fan-out table)

| Wave | Slice | Model | Owns (exclusive during its wave) | Local test run |
|---|---|---|---|---|
| W0 | A — S1 | sonnet | `tests/test_ui_modules.py`, `tests/_websrc.py` | ui_modules, page_bundle |
| W1 | B — S2 | sonnet | `tokens.css`, `ui.js`, `ui.css`, `shared.css`, `shared.js` (stubs), `page.py`, `scripts/bundle.py`, `index.html`, token blocks of `app.css`/`ext_cr.css`, 6 `-tex` lines in `ext_cr_board/boot/detail.css`, theme section + one `setUiMode` line of `ext_cr_boot.js`, `setTheme`/`applyTermTheme` in `app.js`, `tests/test_ui_theme.py`, theme tests repointed | §S2 list |
| W2 | C1 — S3 code | sonnet | `ui.js`, `ui.css`, `app.js:88-96` | ui_primitives, ui_modules, page_bundle |
| W2 | C2 — S3 tests | sonnet | `tests/test_ui_primitives.py` | ui_primitives (vs C1 at barrier) |
| W3 | D — S4 lift | sonnet | `app.js`, `app.css`, `shared.js`, `shared.css`, repointed location tests | §S4-D list |
| W3 | E — S4 seam | sonnet | `ui.js` (`UI.view`), `ext_health.js`, `ext_vt.js` (3 sites), `ext_cr_boot.js`, `index.html:119`, `tests/test_ui_nav.py`, repointed seam tests | §S4-E list |
| W4 | F — S5 | sonnet | `shared.*`, `ext_compose.*`, `ext_health.js`, `ext_zz_recovery.css`, `ext_models.*`, `ui.js` (`UI.toggle` only), `tests/test_ui_widgets.py` | §S5 list |
| W4 | G1 — CR1/2/3 board | sonnet | `ext_cr_board.*`, `ext_cr.css`, `ext_insights.js`, `ext_zz_insights.css`, `ext_z_lineage.css` | §4 G1 |
| W4 | G2 — CR2/3 detail | sonnet | `ext_cr_detail.*` | §4 G2 |
| W4 | G3 — CR1/2/4 dialogs + boot | sonnet (+haiku sweepers) | `ext_cr_dialogs.*`, `ext_cr_boot.*`, `tests/test_cr_modal_stack.py` | §4 G3 |
| W4 | G4 — CR5 | sonnet | `ext_cr_term.*` | §4 G4 |
| W4 | H — CL1/2/3-launch/4 | sonnet | `app.css`, `app.js`, `ext_launch.*`, `index.html` | §4 H |
| W4 | T — S6 + CL3-vt | sonnet | `ext_vt.*`, `ext_run.*`, `tokens.css` | §S6 |
| W4 | T — **PP0 palette flip** (Amendment: palette parity, user, 2026-12-21) | sonnet | same slice T, plus `tests/test_ui_theme.py`, `tests/test_state_color_parity_app.py`, `tests/test_term_theme.py` (no other W4 slice touches them) | §10.2, §10.4 |
| W5 | X1 — S7 tokens | sonnet (+haiku sweepers per file) | `tokens.css`, `ui.css`, `tests/test_ui_modules.py`, `tests/test_ui_theme.py`; sweepers one file each | full UI test set |
| W5 | X2 — S7 host leftovers | sonnet | `index.html`, `ext_cr_boot.*`, `ext_cr_dialogs.js`, `ui.js` | §S7 |

Barrier owners (every wave): `haiku` for the test set + patch file; `sonnet` for baseline lowering and the visual
probe. W6: `opus` adversarial review (2–3 reviewers split by wave), `sonnet` fixer, `sonnet` `/branch-sync`,
`haiku` gate-runner inside `/tracker-push`. No leg outside the role table is put on `opus`.

**Intra-wave dependencies (by signature, not by file):** G2 and H call `noteItem` (F); G1 and H call the shared
`modelChip` (moved by D in W3, restyled by F); T's `ext_vt.js:3392` change assumes H's `toast` wrapper. Each
pairing is coded against §2.5/§3 signatures and confirmed at the W4 barrier with the full barrier test set.

---

## 6. Risky spots and fallbacks

| # | Risk | Where | Mitigation in this plan | Fallback |
|---|---|---|---|---|
| R1 | Classic pixel shift from aliasing (review M1), at S2 **and** S5 | `app.css:1` `--card:#0e121a` vs `ext_cr.css:322` `--surface-raised:#2A251F` | literal classic aliases (§2.4), region-scoped hold, `test_classic_alias_values_unchanged`, probe equality at W1/W3/W4 | keep the old `app.css` literal blocks in place for one more wave (delete-later), or revert the hold block alone |
| R2 | Gradient page surface vs `color-mix`/contrast (M2) | `ext_cr.css:56,321` | flat `--surface-page` + `-tex` in S2; seven `background:` uses repointed; floors on the flat colour | if a surface visibly changes, the `-tex` repoint was missed — grep `var(--surface-page)` in `background` |
| R3 | `.tracker-next` re-declaration shadowing the html-level dark values | `ext_cr_boot.js:140-165` comment; `ext_cr.css:38,319` | `test_no_semantic_token_on_cr_scope_selectors` | restore `.is-dark` sweep (UI.theme keeps toggling it until S7 anyway) |
| R4 | Terminal subtree pin lost | `app.css:1` `html[data-term-theme="black"] .vttermwrap…` selectors | copied verbatim; `test_term_theme` | — |
| R5 | CR↔Classic DOM coupling persists or reappears | `ext_cr_boot.js:228-240,1269-1280` | `UI.view` by `data-region`, `data-nav` buttons, DOM counter → 0 | allowlist the switcher reads (Q14 b) — a smaller ship, one test edit |
| R6 | `bundle.py` drifts from `page.py` | `scripts/bundle.py:54-61` | tuples + parity test (S1-d) | — |
| R7 | Load-time JS/CSS error silently blanks everything after it | one `<style>`, one `<script>` (`index.html:16,252`) | `ui.js` side-effect-free (S1-d static check), `test_page_bundle` executes the bundle per slice, CSS balance test, `"\n"` joins in `page.py` | revert the offending file from the wave patch |
| R8 | Moved function reads an `app.js` `let/const` during load (TDZ) | `shared.js` loads before `app.js` | moved code is functions only (they hoist across the one script); top-level state stays in `app.js`; `test_page_bundle` would throw | move the offending initialiser into the function |
| R9 | Test churn from moved symbols | ~20 test modules slice `"app.js"` | `tests/_websrc.py:find_def`, repoint in the same slice | — |
| R10 | Escape router steals a terminal's Escape; modal order changes | `ext_vt.js:1336`, ~40 sites | `[data-own-escape]`/`.xterm` skip; G3 moves one dialog host per sub-step with an Escape-order test | keep that host's own handler, allowlisted, one release |
| R11 | Parallel slices collide | `tokens.css`, `index.html`, `ui.js`, test baselines | §5 ownership; only the barrier owner edits baselines; one writer per shared file per wave | serialise the two slices |
| R12 | Theme preference migration surprises a user | two keys, two defaults | first-paint reads `tracker.theme` then `theme`; `auto` only with neither (Q10 a); `test_first_paint_script` | — |
| R13 | `#toasts` hidden in CR mode | `CLASSIC_SIBLINGS` | `toast` nav handler until CR4; `#toasts` → `host` in X2 | — |
| R14 | Gate flakiness at the end (PTY timing, OOM) | `term_vt` / folder-terminal tests; `Killed: 9` | gate runs one module per process (`hooks/pre-commit`, `scripts/run_tests_parallel.py`); A/B a red PTY test against base; run when load is low | re-run the single module |
| R15 | Pre-commit hook runs the whole suite on every commit | `.git/hooks/pre-commit` | no commits until `/tracker-push` (P1); wave patch files as rollback points | per-wave commits, 5 extra gate runs (P1 b) |
| R16 | Contrast floors fail on today's values and force a redesign | S1 | measured waivers, may only improve | widen a waiver with its measured ratio (never silently) |
| R17 | (Amendment: palette parity, user, 2026-12-21) A `var()` alias declared at `:root` resolves **there** and is inherited as a resolved colour, so a scope that redeclares semantic values (terminal pin, `[data-force-theme]`, `.tracker-next`) shows the root's mode for every alias name | `tokens.css` re-point block (`:568`) vs the term pin selectors (`:1`) | PP0 lists every scope root in the re-point block's selector **and** the matching semantic block; `test_force_dark_scope_resolves_dark` | add the missing scope selector to the re-point list |
| R18 | (Amendment: palette parity) Classic colour moves in W4 while H/F restyle the same widgets, so a visual diff cannot tell "restyle broke it" from "palette moved it" | W4 barrier | PP0 lands first inside T; the barrier checks colour by classic↔CR parity and shape by W0 — two independent probes | revert PP0 alone from the W4 patch (it is `tokens.css` lines only) |
| R19 | (Amendment: palette parity) A colour literal survives in a JS string or `index.html` attribute the CSS ratchet never counted (pie palette, mermaid `classDef`, `style=color:#f5b443`) | `shared.js:697,847,857,944`, `index.html:5,112,226,230`, `ext_cr_term.js:381`, `ext_vt.js:1933`, `ui.js:76`, `app.js:195` | `test_js_and_html_colour_literals_ratchet` counts both | — |

---

## 7. What "red before green" means per step (summary)

| Step | The assertion that goes red if the change is reverted |
|---|---|
| S1 | each ratchet/manifest/DOM/CSS-balance test fires on its injected defect (six proofs) |
| S2 | `test_page_css_starts_with_tokens`, `test_bundle_inlines_shared_before_app`, `test_surface_page_is_flat`, `test_sync_classic_theme_removed`, `test_first_paint_script`, `test_ui_theme_apply`, `test_no_semantic_token_on_cr_scope_selectors`; undefined-var ratchet (`--accent`) |
| S3 | `test_ui_primitives` (defaults, variants↔CSS, modal stack, nav return value, no load-time listener) |
| S4 | `test_ui_nav` (no `CR.` in shared/classic files, no classic selectors in CR, `UI.view` behaviour); ratchet `CR.*` and DOM counts at 0 |
| S5 | `test_ui_widgets` (no alias names/literals in Shared widget files; one `noteItem`) |
| S6 | `test_term_theme` (16 ANSI from `--term-*`), ANSI floor, SGR classes on `--term-ansi-*` |
| CR1–CR5, CL1–CL4 | per-file ratchet numbers lowered at the barrier (fallbacks, literals, z-index, Escape sites, dead classes); `test_cr_modal_stack` (G3) |
| S7 | every baseline 0, `test_no_classic_alias_names`, `color-mix` tint floors, `classic` palette floors |
| PP0–PP (Amendment: palette parity, user, 2026-12-21) | `PaletteParityTest` in `tests/test_ui_theme.py` (§10.4): red today on 118 token×mode divergences, the private palettes, the undefined-var colours, the JS/HTML literals and the light-only gap in `--fill-action-solid`; each sub-test proven red again by re-inserting one offender |

---

## 8. Assumed decisions (planned on the recommendation; discussed after the piece is modified)

Reversibility: **cheap** = one slice's files, no data migration; **medium** = touches several slices' output;
**costly** = redo of a wave.

| Id | Assumed option | If the user picks otherwise | Reversible |
|---|---|---|---|
| Q1 | (a) manifest + prefix, no folders | (b) folders: rename every web file, rewrite `page.py`'s glob and `bundle.py`, ~390 quoted test refs → a separate change before W0 | cheap now (nothing exists); costly after W4 |
| Q1-palette | (a) `[data-palette]` CSS blocks; classic converges in S7, old look kept as `classic` palette | (b) JS objects painted inline: `UI.palette.apply` writes style props; contrast test must parse JS. (c) no registry: X1 keeps the hold blocks permanently, no picker row | medium (X1/X2 only) |
| Q2 | (a) one Shared module, two layers | (b) a fourth module: manifest value `widgets` for `shared.*`/`ext_compose`/`ext_models`/`ext_health`/`ext_zz_recovery`; counters gain a direction | cheap (test-only) |
| Q2-tints | (a) flat page colour (worse stop) + `-tex`; derived tints at S7 | (b) keep gradient in the slot: S2 drops the `-tex` split, floors measure on `--surface-raised`; (c) no derived tints: X1 keeps explicit tint tokens | medium (S2 lines + X1) |
| Q3 | (a) 16 ANSI in the palette at S6, `ext_run` too | (b) T keeps the three-colour `_xtermTheme`, drops ANSI tokens and floor; row 54 stays | cheap (slice T) |
| Q4 | (a) rows restyled per view, no merge | (b) a merge step after S7 — new work, not in this plan | n/a (additive later) |
| Q5 | (a) `UI.nav` seam incl. `streams:recover` | (b) allowlist the 7 call sites: slice E shrinks to `UI.view`; `ext_vt.js:4204` keeps writing `window.CR` | cheap (slice E) |
| Q6 | (a) runtime globals allowlisted, `app.js` one file | (b)/(c) lift or split runtime: a separate refactor after this piece | n/a |
| Q7 | (a) CR then Classic — **in this plan both run in parallel in W4** (disjoint files); Classic's visible shift is still last (S7) | (b)/(c) only reorders W4 slices; no file changes | cheap |
| Q8 | (a) `ext_vt.*` one file, Shared, chrome block marked | (b) split `ext_vt_chrome.js` in slice T: +1 file, manifest entry, 72 test refs to check | medium |
| Q9 | (a) `shared.js`/`shared.css` | (b) into `ui.*`: D writes into `ui.js` (collides with E — serialise D/E); (c) leave in `app.js`: drop slice D, identifier counter allowlists the widgets | medium |
| Q10 | (a) `auto` only with no stored key, both keys read first | (b) classic dark / CR light kept: `UI.theme` keeps per-view preference keyed by `data-view` (larger S2); (c) one-line change in the first-paint script | cheap |
| Q11 | (a) one `noteItem` in `shared.js`; `UI.toggle` becomes Shared | (b) two renderers on primitives: F drops `noteItem`, G2/H restyle their own; `UI.toggle` returns to CR-local | cheap (F, G2, H) |
| Q12 | (a) Config stays CR, classic reaches it via `UI.nav.open('config')` | (b) Config host to Shared: a large move of `ext_cr_dialogs.js` Config sections — its own change; (c) classic health Fix buttons lose their target | n/a |
| Q13 | (a) bundle = Shared + classic, tuples hand-copied, parity test | (b) `bundle.py` imports the tuples from `page.py` (one seam, smaller); (c) full page incl. `ext_*` — product decision, extends `inlined_page()` | cheap |
| Q14 | (a) Shared host owns the switcher (`UI.view`) and entry buttons (`data-nav`) | (b) CR keeps `setUiMode`; DOM counter allowlists exactly those reads — slice E drops items 1–2 | cheap (slice E) |
| Q15 | (a) palette picker in Config → Interface | (b) a picker in both headers: X2 adds a classic header control (classic `index.html` + `app.js`) | cheap |
| Q16 | (a) density only via `[data-density]` | (b) view-private component tokens allowed: relax one ratchet metric | cheap |
| Q17 | (a) region map, three modules, file owned by Shared as host — **implemented as `data-region` attributes** (plan addition) | (b) a fourth "host" bucket: manifest value change only; (c) split `index.html` into fragments: `page.py` inlines them — new files | cheap / (c) medium |
| Q18 | ~~(a) literal aliases + `[data-view="classic"]` hold until S7~~ — **Amendment: palette parity (user, 2026-12-21): now (c′) classic adopts the CR palette in W4** (T, PP0): hold blocks deleted, classic alias names re-pointed at semantic tokens for every scope, `data-view` may never select a colour. Old choice (a) held classic's look W1–W4 and shifted it at W5/S7; new choice shifts it at the W4 barrier, ahead of the restyles' own visual pass. Visible change listed in §10.1 | back to (a): re-insert the two hold blocks and the literal alias blocks from the W3 patch; delete `PaletteParityTest`'s view-parity sub-tests (keep the private-palette ones) | medium (T's `tokens.css` lines + one test class) |
| PP1 (Amendment: palette parity) | Re-point mapping fixes applied to **both** views: `--amber-deep → --surface-agent-quiet` (was `--surface-sunken`, lost the amber hue on `mark` and the amber panels), `--selbg → --accent-surface` (was `--surface-selected` = row hover, `rgba(0,0,0,.04)`, which makes classic's selection near-invisible) | keep today's CR mappings: classic `mark` goes neutral and the selected sidebar row loses its tint | cheap (two lines) |
| PP2 (Amendment: palette parity) | One pulse keyframe, coloured by `currentColor` (`ui-pulse`), so a dot pulses in its own state colour — today CR's green working dot pulses gold (`rgba(217,184,85)`, `ext_cr_board.css:1619`) and classic's pulses green | keep a gold pulse on CR working tiles: needs a `--pulse` token per state | cheap |
| PP3 (Amendment: palette parity) | CR terminal pane stays always-dark, but through a `[data-force-theme="dark"]` scope reading the dark tokens, replacing its frozen literal palette (`ext_cr_term.css:280-397`); classic terminal keeps following `TERM_THEME` via the same mechanism | make the CR pane follow `TERM_THEME` too: one attribute in `ext_cr_term.js` instead of a fixed `dark` | cheap |
| PP4 (Amendment: palette parity) | The `classic` palette (Q1-palette a) survives only as a **global** opt-in palette (applies to both views) | drop it: X1 does not register it; old classic look is gone | cheap |
| P1 (plan) | No commits until `/tracker-push`; per-wave rollback = `reports/ui-normalisation-wave-<n>.patch`; the hook's one run at `/tracker-push` is the one gate | (b) commit per wave: 5–6 extra full-suite runs via the pre-commit hook (≈3–6 min each), finer revert granularity; (c) `--no-verify` per wave — bypasses the repo's hook; not planned without the user's say-so | cheap |
| P2 (plan) | S4 moves widgets verbatim; no `UI.shared.x` alias layer | design's alias layer: D adds a `UI.shared` object and `var x = …` lines — more code, same behaviour | cheap |
| P3 (plan) | `UI.nav.open` returns the handler's value (covers the `modelUpdateNotice` builder) | pure event bus: `ext_vt.js:2621` needs a different seam (a `UI.builders` registry) | cheap |
| P4 (plan) | Toast wrappers flip in the view steps (CL1 classic, CR4 CR), not in S3; terminal toasts route through a `toast` nav target until CR4 | design's S3 wrappers: S3 touches `app.js`/`ext_cr_dialogs.js` and changes both toasts' look in S3 | cheap |

**Count: 24 assumed decisions** — the design's 20 (Q1–Q18 + Q1-palette + Q2-tints) and 4 plan-level (P1–P4).
**Amendment: palette parity (user, 2026-12-21)** — 28: Q18 changed to (c′) and PP1–PP4 added. The "two most
worth overruling" note below about Q18 is settled by the user's requirement: the hold is gone.

**The two most worth overruling now** (they change the most work if decided later):
1. **Q18** — option (c) (accept that classic re-colours at S2) deletes the hold mechanism, the classic alias-value
   test and every "classic probe equals W0" check through W4, and lets S7 shrink to alias removal. It is the
   biggest lever on size; the cost is that the classic view changes colour early (and visibly) instead of last.
2. **P1 vs the user's "gate once"** — the installed pre-commit hook makes "gate once" mean "one commit". If the
   user prefers per-wave commits (revertable history, and a Part-1 landing per §9), say so before W0, because it
   changes how every barrier closes.
   (Runner-up: Q2-tints — option (b) removes the `-tex` split from S2 and the derived tints from S7.)

---

## 9. Size and the recommended split

Order of magnitude: five new web files (~2,000 lines: `tokens.css` ~500 moved + new, `ui.js` ~900, `ui.css`
~500), ~1,500 lines moved from `app.js`/`app.css` to `shared.*`, every `ext_cr*` file restyled (287 fallbacks
deleted alone), six new test modules, ~25 existing test modules repointed. That is too large to review well as
one landing and too large to bisect if something regresses after it ships.

**Recommended split (the user decides):**
- **Part 1 = W0–W3 (S1–S4).** Lands the ratchet, tokens, mode unification, primitives, the lift and the seam.
  Visible change: the seven CR leak widgets now on CR colours, `.cr-topsearch-mark` text colour, one shared mode
  for both views. Classic unchanged (probe-proven). Everything after builds on it; it is the riskiest structurally
  and the cheapest visually — the right thing to land and live with first.
- **Part 2 = W4 (S5, S6, CR1–CR5, CL1–CL4).** All restyles, in parallel slices; visible CR normalisation,
  classic shapes normalised but classic colours held.
- **Part 3 = W5 (S7).** The converge and the one classic palette shift, alone, with the `classic` palette as the
  escape hatch.
- **Amendment: palette parity (user, 2026-12-21)** — the classic palette shift moves into **Part 2** (W4, T's
  PP0), together with every per-file colour replacement (§10.3). Part 2's visible change is therefore "classic now
  paints in the Control Room palette, and the CR's own private colours (terminal pane, insights series, pulses,
  undefined-var greys/reds) are on tokens". Part 3 keeps alias-name removal, `color-mix` tints and the global
  `classic` palette (PP4).

Each part is its own `/branch-sync` → `/tracker-push` landing (ai-tracker lands by direct push to
`personal/main`; there are no PRs here, so rule 9's "one PR" reads as "one branch per part"). If the user keeps it
as one, the plan runs W0–W6 straight through on one branch; nothing in the slice table changes.

---

## 10. Amendment: palette parity (user, 2026-12-21)

**Requirement (verbatim):** "fix the color palletes if any thats not matching with the control-room's color
palette and vice-versa" and "review that and fix that even in the plan and implementation".
**Reading:** every colour the classic dashboard shows comes from the Control Room palette (same token, same value
per mode), and every Control Room colour comes from the shared token layer (`tokens.css`). No view-private colour,
no private palette, no near-duplicate hex, in either direction, in light and dark.

**Audit basis:** the worktree `.claude/worktrees/ui-normalise` as of W3-in-progress (W0–W2 done; D lifting widgets,
E done). Grep + targeted ranges of `tokens.css`, `app.css`, `shared.css`, `ui.css`, every `ext_*.css`, the web JS
files and `index.html`. Line numbers are the worktree's at audit time; D is still moving code into `shared.*`, so
F re-greps `shared.*` at W4 start.

### 10.1 Audit — mismatches by concept

**A. Token divergence (classic hold vs CR semantic values).** `tokens.css:623-717` (light hold) and `:721-815`
(dark hold) re-declare the semantic names with classic values inside the classic/host regions; `tokens.css:1-6`
declare the classic alias names (`--app … --accent`, `--pin-blue*`, `--st-*`, `--st-working-rgb`, `--amber-rgb`)
as literals. Comparing each hold value with the CR value of the same token, per mode: **118 divergences** (68 equal).

| Concept | Divergent (token×mode) | Examples (classic → CR, dark / light) | Target |
|---|---|---|---|
| surface | 39 | page `#0c0f15 → #24211C` / `#f4efe3 → #DFEAEC`; raised `#0e121a → #2A251F` / `#fbf8f0 → #FFFFFF`; sunken, top, overlay, hover, selected, note, provenance, agent-quiet, awaiting/failed/done/flagged tints, signal-fill, artifact | CR semantic values |
| text | 27 | primary `#e6edf3 → #FBFAF7` / `#2b2820 → #1E1B17`; muted `#8b98a8 → #A89C8B`; link `#4c8dff → #8FB187` / `#2f6bd8 → #3B5747`; thinking `#d9a441 → #E5CB79`; agent, eyebrow, artifact, on-action, inverse | CR |
| line | 24 | default `#1c2330 → #6E6354`; focus `#234063 → #8FB187` / `#bcc9e8 → #3B5747`; agent/awaiting/failed/done/flagged/dusk/note/artifact | CR |
| accent | 8 | `--accent #4c8dff → #8FB187` / `#2f6bd8 → #3B5747`; `--accent-strong`, `--accent-surface` | CR |
| state | 8 | thinking `#d9a441 → #D9B855`; wait `#a78bfa → color-mix(teal/violet)`; idle `#6b7585 → #877866` / `#958c76 → #A89C8B` (working/awaiting/failed/flagged/done/pinned already equal) | CR |
| fill | 4 | `--fill-action #4c8dff → sage gradient`; `--fill-row-hover` blue tint → neutral | CR |
| glow / shadow / scrim | 6 | classic glows on `--text-thinking` gold, shadows on `rgba(43,40,32)`, scrim `rgba(4,6,10,.55/.72)` | CR |
| series | 2 | `--series-other #8b98a8 / #6f6754 → var(--text-muted)` (series-1..8, seq, flow already equal) | CR |
| keyset gap (CR↔CR) | 1 | `--fill-action-solid` defined in dark only (`tokens.css:502`) | add light `#3B5747` |

**B. Private palettes (a second set of colours for a concept the tokens already name).**

| Where | What | Target |
|---|---|---|
| `shared.css:5` | `--um0..3` both modes = `--series-1..4` exactly (8 decls) | delete; read `--series-1..4` |
| `ext_zz_insights.css:2-3` | `--insight-series-1..8` both modes = `--series-1..8` exactly (16 decls) | delete; read `--series-N` |
| `ext_vt.css:418-430` | `--vt-{black,violet,cyan,white}-bg` from classic hues; light cyan uses the **stale** `#1f9d6b` (vs `--state-working #1c9163`) | `color-mix(in srgb, var(--term-ansi-N) 14%, transparent)` |
| `ext_run.css:26-37` | `--rn-*-bg`, same four, same stale green | same as above |
| `ext_cr_term.css:280-397`, `ext_cr_term.js:381` | "frozen dark" terminal-chrome palette: **near-duplicates** of the dark tokens — `#12100E`≈`--surface-inverse #100E0C`, `#E4D8CA`≈`--text-primary #FBFAF7`, `#26221C`≈`--surface-top #231F1A`, `#4A4237`≈`--line-subtle #403A31`, `#6F6455`≈`--line-default #6E6354`, `#7F2B1A`≈`--line-failed #B85A3F`, `#E8A488`≈`--text-failed #E0A491`; exact copies `#A89C8B #D8CFC2 #E5CB79 #E0A491 #FBFAF7`; `rgba(210,115,90,…)` = `--state-failed`; `rgba(18,16,14,.55/.82)` | `[data-force-theme="dark"]` scope + dark tokens (PP3) |
| `shared.js:857` | `MPIE_C` 10-colour pie palette (tailwind hues) | `UI.palette.series()` → `--series-1..8`, `--series-other` |
| `ext_cr_detail.css:922-923` | `--crd-shimmer` per mode | new token `--shimmer` |
| `tokens.css:1-6` | classic alias literal blocks (the classic palette itself) | re-point to semantic (PP0) |

**C. Undefined variable → a private colour is painted today.**
`app.css:138,520` `var(--bad,#c0392b|#c33)`; `ext_models.css:24,31` `var(--bad,#c0392b)`, `:26,28` `var(--panel, var(--bg,#fff))`,
`:13,18` `var(--border, rgba(128,128,128,.25))`; `ext_cr_detail.css:2310,2312,2314` `var(--cr-muted,#888)`,
`var(--cr-bad,#c33)`. Targets: `--bad → --text-failed` (text) / `--state-failed` (border), `--cr-muted → --text-muted`,
`--cr-bad → --text-failed`, `--panel → --surface-raised`, `--border → --line-default`.

**D. Literal colours that bypass tokens (by concept).**

| Concept | Sites | Target |
|---|---|---|
| scrim | `app.css:382` (`.72`), `:429`, `:484` (`.55`) `rgba(4,6,10,…)`; `shared.css:125` `rgba(0,0,0,.9)`; `ext_cr_term.css:30,312` | `var(--scrim)`; lightbox `color-mix(in srgb, var(--surface-inverse) 90%, transparent)` |
| shadow | `app.css:445,474,486` → overlay, `:507` → raised; `ext_vt.css:193,348,569`; `ext_compose.css:2`, `ext_zz_recovery.css:2` (`#0006`); `ext_cr_board.css:244` (`#0005`); `ext_models.css:25,27`; `shared.css:107` fallback | `var(--shadow-overlay)` / `var(--shadow-raised)` |
| accent / selection | `app.css:155` `flashcard` `rgba(76,141,255,…)`; `ext_vt.js:1933` selection `rgba(76,141,255,.35)`; `shared.js:944` scatter dot `#5b8def` | `color-mix(in srgb, var(--accent) N%, transparent)`; `--term-selection`; `--series-1` |
| on-accent | `app.css:425` `#fff` | `var(--text-on-accent)` |
| state | `app.css:359` `.prstate.merged` `rgba(167,139,250,.16)`; `index.html:226,230` `style=color:#f5b443`; `ext_cr_boot.css:74-83` `#tryNext` classic-amber gradient/border/text/focus; `shared.css:86` amber fallback `#f59e0b` (≠ classic `#f5b443`, a near-dup) | `--surface-pending`/`--state-pending`; `--state-awaiting`; `--surface-agent-quiet`/`--line-agent`/`--text-thinking`/`--line-focus`; drop fallback |
| pulse | `app.css:12-13` `rgba(var(--st-working-rgb|--amber-rgb),…)`; `ext_cr_board.css:1618-1621`, `ext_cr_detail.css:734-736` gold `rgba(217,184,85,…)` on a **green** working dot | `ui-pulse` on `currentColor` (PP2) |
| diagram / chart | `shared.css:73-74` sequence note `#f3d580/#a37a1c/#3b2600`; `shared.js:697,847` mermaid `classDef` hexes; `shared.js:1005-1023` two mermaid themes (CR branch on semantic, classic branch on alias names with classic hex fallbacks); `index.html:112` ring track `#1b2230` | `--surface-signal-fill`/`--line-agent`/`--text-on-signal`; computed `--surface-inverse`/`--line-strong`/`--text-inverse`; one branch on semantic tokens; `var(--line-subtle)` |
| browser chrome | `index.html:5` meta `#0c0f15`, `app.js:195` and `ui.js:76` `"#f4efe3"/"#0c0f15"` (classic page colours) | computed `--surface-page`; the HTML default is the one waiver and must equal dark `--surface-page` (`#24211C`) |
| terminal | `ext_vt.js:1932-1933` xterm reads `--app/--text/--ring2` with classic fallbacks | `--term-*` (S6) |

**E. Inert fallbacks** (`var(--x, <colour>)` with `--x` defined): `ext_cr_dialogs.css` 224, `ext_cr_boot.css` 74,
`ext_cr_detail.css:1398,1493`, `ext_z_lineage.css:4-6` (light-only values), `ext_cr_term.css` 2, `app.css:380,482,516`.
They paint nothing today but carry a second, mode-blind palette into the source. Already scheduled for deletion
(G3 sweep, G1, G2, H); the parity test now counts them.

**Totals:** 118 token×mode divergences (A) + 1 keyset gap; 8 private palettes (B); 5 undefined vars painting a private colour at 11 sites (C);
~55 literal sites in 9 concepts (D); ~310 inert fallbacks (E).

**Visible change to classic (the user's ask):** dark — page/cards go from blue-black (`#0c0f15/#0e121a`) to the
CR warm ink (`#24211C/#2A251F`), text to `#FBFAF7`, links/selection/focus/primary buttons from blue `#4c8dff` to
sage `#8FB187`, amber accents to `#E58F3C`/`#D9B855`, errors to `#D2735A`, violet to `#B79BE3`, scrims and shadows
to the CR values. Light — page `#f4efe3 → #DFEAEC`, cards `#fbf8f0 → #FFFFFF`, blue `#2f6bd8 → #3B5747`. State dots
working/awaiting/failed/flagged/done/pinned do not change (already equal). Visible change to CR: insights and
usage-mix series unchanged (identical values), the terminal pane chrome moves to exact dark tokens (slightly
brighter text, `#E4D8CA → #FBFAF7`), working-dot pulse turns green (PP2), the undefined-var greys/reds become
`--text-muted`/`--text-failed`, the pie chart takes the series palette.

### 10.2 PP0 — the palette flip (W4, slice T, first sub-step, `tokens.css` only)

1. **Delete** the two hold blocks (`tokens.css:619-815`, comment included).
2. **Replace** the literal alias blocks `tokens.css:1-6` by widening the re-point block (`:568`): selector list
   becomes `:root, .tracker-next, [data-force-theme], html[data-term-theme="black"] :is(.vttermwrap, .vtmodal,
   #ext_vt.vtfull), html[data-term-theme="light"] #ext_vt.vtfull`. Every scope that redeclares semantic values must
   also redeclare the aliases (R17: a `var()` resolves where it is declared). Keep `--st-working-rgb` and
   `--amber-rgb` as literal triples **equal to the CR tokens** (light `28,145,99` / `229,143,60`, dark
   `41,211,152` / `229,143,60`) until H stops reading them; X1 deletes them.
3. **Force-theme scopes:** the dark semantic block's selector gains `[data-force-theme="dark"],
   html[data-term-theme="black"] :is(.vttermwrap, .vtmodal, #ext_vt.vtfull)`; the light block gains
   `[data-force-theme="light"], html[data-term-theme="light"] #ext_vt.vtfull`. The terminal pin and the CR pane
   (PP3) are then one mechanism on one set of values.
4. **Mapping fixes (PP1):** `--amber-deep: var(--surface-agent-quiet)`, `--selbg: var(--accent-surface)`.
5. **Add:** light `--fill-action-solid: #3B5747`; `--shimmer` (light `rgba(255,255,255,.55)`, dark
   `rgba(255,235,180,.14)`); `@keyframes ui-pulse` rewritten on `color-mix(in srgb, currentColor 50%, transparent)`
   (PP2); `--term-*` per S6.
6. **Tests:** delete `test_classic_alias_values_unchanged`, `test_classic_hold_covers_shared_widget_tokens`,
   `test_classic_hold_matches_classic_aliases` (they assert the hold); repoint
   `tests/test_state_color_parity_app.py` (the classic `--st-*` are now `var()` refs — assert they resolve to the
   state tokens; `test_st_working_rgb_matches_st_working_hex` now compares to `--state-working`) and
   `tests/test_term_theme.py` (pin selectors now carry semantic values); add `PaletteParityTest` (§10.4).
7. **Signature published to the wave** (others code against it, confirmed at the barrier): `[data-force-theme]`,
   `--shimmer`, `--term-bg/-fg/-cursor/-selection`, `ui-pulse` on `currentColor`.

### 10.3 Colour replacements per W4 slice (file ownership unchanged — no two slices share a file)

| Slice | Files it already owns | Replacements |
|---|---|---|
| **T** | `tokens.css`, `ext_vt.*`, `ext_run.*` (+ the three tests in §10.2) | PP0 (§10.2); `ext_vt.css:418-430` and `ext_run.css:26-37` private tints deleted → SGR bg classes on `color-mix(in srgb, var(--term-ansi-N) 14%, transparent)` (N: black 0, violet 5, cyan 6, white 7); `ext_vt.css:193,348,569` → `var(--shadow-overlay)`; `ext_vt.js:1932-1933` → `--term-*` (selection = `color-mix(in srgb, var(--accent) 35%, transparent)`) |
| **H** | `app.css`, `app.js`, `index.html`, `ext_launch.*` | `app.css:12-13` pulses → `ui-pulse` (dot sets `color`) — stops reading the `-rgb` triples; `:138` → `var(--state-failed)`, `:520` → `var(--text-failed)`; `:155` → `color-mix(var(--accent))`; `:359` → `--surface-pending`/`--state-pending`; `:380,482,516` fallbacks dropped; `:382,429,484` → `var(--scrim)`; `:425` → `var(--text-on-accent)`; `:445,474,486` → `var(--shadow-overlay)`, `:507` → `var(--shadow-raised)`; `app.js:195` meta write deleted (UI.theme owns it); `index.html:112` → `style="stroke:var(--line-subtle)"`, `:226,230` → a class on `--state-awaiting`; `index.html:5` default → `#24211C` (the one waiver) |
| **F** | `shared.*`, `ui.js`, `ext_models.*`, `ext_compose.css`, `ext_zz_recovery.css`, `ext_health.js` | `shared.css:5` `--um*` deleted (moved here by D) → `--series-1..4`; `:73-74` → `--surface-signal-fill`/`--line-agent`/`--text-on-signal`; `:86` amber fallback dropped (`--surface-awaiting`, `--state-awaiting`); `:107` fallback dropped; `:125` → `color-mix(in srgb, var(--surface-inverse) 90%, transparent)`; `shared.js:857` `MPIE_C` and `:944` → new `UI.palette.series() → string[]` (computed `--series-1..8`, then `--series-other`); `:697,847` `classDef` from computed `--surface-inverse`/`--line-strong`/`--text-inverse`; `:1005-1023` one mermaid theme on semantic tokens, no literal fallbacks; `ui.js:76` → computed `--surface-page`; `ext_models.css:13,18` → `--line-default`, `:24,31` → `--text-failed`, `:25,27` → `--shadow-overlay`, `:26,28` `--panel/--bg` → `--surface-raised`; `ext_compose.css:2`, `ext_zz_recovery.css:2` → `--shadow-overlay`; re-grep anything D moved into `shared.*` after this audit |
| **G1** | `ext_cr_board.*`, `ext_cr.css`, `ext_insights.js`, `ext_zz_insights.css`, `ext_z_lineage.css` | `ext_zz_insights.css:2-3` deleted → `ext_insights.js` reads `--series-N`; `ext_z_lineage.css:4-6` fallbacks dropped; `ext_cr_board.css:244` → `--shadow-overlay`; `:1280` fallback dropped; `:1618-1623` `cr-board-pulse` → `ui-pulse` |
| **G2** | `ext_cr_detail.*` | `:734-736` `crd-pulse` → `ui-pulse`; `:922-923` → `var(--shimmer)` (the `.tracker-next.is-dark` rule deleted); `:1398,1493` fallbacks dropped; `:2310,2314` → `--text-muted`, `:2312` → `--text-failed` |
| **G3** | `ext_cr_dialogs.*`, `ext_cr_boot.*` | `ext_cr_boot.css:74-83` `#tryNext` → `--surface-agent-quiet` bg, `--line-agent` border, `--text-thinking` text, `--line-focus` focus; the 224 + 74 fallbacks (already planned) incl. the literal-only ones at `ext_cr_dialogs.css:50,146,234,260,402` |
| **G4** | `ext_cr_term.*` | `ext_cr_term.js` sets `data-force-theme="dark"` on the pane root and the statusbar host (PP3); every frozen literal in `ext_cr_term.css:30,280-397` → its dark token (`--term-bg`/`--surface-inverse`, `--term-fg`/`--text-primary`, `--text-muted`, `--text-secondary`, `--surface-top`, `--line-subtle`, `--line-default`, `--text-thinking`, `--text-failed`, `--line-failed`, `--fill-row-hover`, `color-mix(var(--state-failed) 22%/12%)`, `color-mix(var(--surface-inverse) 55%/82%)`), model pill → `--text-primary` bg / `--text-on-signal` text; `ext_cr_term.js:381` `DARK_PANE_THEME` → computed `--term-bg/-fg/-cursor` on the pane |
| **X1** (W5) | `tokens.css`, `ui.css`, two tests | delete `-rgb` triples and alias names (sweepers); every `PaletteParityTest` waiver → 0; `classic` palette only as a global `[data-palette]` block (PP4) |

Intra-wave dependencies (by signature, confirmed at the W4 barrier like `noteItem`): G2/G4/H/T read `--shimmer`,
`[data-force-theme]`, `--term-*`, `ui-pulse` that T adds; F adds `UI.palette.series` that only F calls.

### 10.4 The test — `tests/test_ui_theme.py::PaletteParityTest` (T writes it in W4; X1 zeroes its waivers in W5)

Reuses `test_ui_modules`' colour parser/resolver (`parse_color`, `_Tokens`, `color_mix_srgb`) and
`test_ui_theme`'s `_rule_body`/`_decls`. One waiver dict, `PALETTE_WAIVERS = {(check, file): count}`, edited only by
T and the barrier owner, ratchet-down only.

- `test_classic_and_cr_resolve_same_palette` — builds the effective custom-property map for two contexts per
  mode from every `tokens.css` block whose selector matches it (classic: `html[data-view=classic]` + a
  `[data-region=classic]` element; CR: `html[data-view=cr]` + a `.tracker-next` element; dark adds
  `[data-theme=dark]` / `.is-dark`, light adds `html.light`), then for **every semantic token and every classic
  alias name** asserts `_Tokens.color()` is equal in both contexts. Red today: 118 divergences.
- `test_force_dark_scope_resolves_dark` — inside `[data-force-theme="dark"]` and the term-black pin, under the
  **light** root, every semantic token and every alias resolves to its dark value (R17).
- `test_no_view_scoped_colour` — no rule in any web CSS file whose selector contains `data-view` or
  `data-region` declares a colour-valued property. Red today (the hold blocks).
- `test_semantic_keysets_equal` — the light and dark semantic blocks declare the same names. Red today
  (`--fill-action-solid`).
- `test_no_private_palette_outside_tokens` — no custom property declared outside `tokens.css` holds a colour
  literal (`--um*`, `--insight-series-*`, `--vt-*-bg`, `--rn-*-bg`, `--crd-shimmer`, …); waivers per file, 0 by the
  W4 barrier.
- `test_no_undefined_colour_fallback` — every `var(--x, <colour>)` in any web CSS names an `--x` declared in
  `tokens.css`/`ui.css`; zero tolerance from the W4 barrier (`--bad`, `--cr-muted`, `--cr-bad`, `--panel`,
  `--border`).
- `test_js_and_html_colour_literals_ratchet` — hex/`rgb(a)` literals in every web JS file (comments stripped) and in
  `index.html` attributes; baseline today `shared.js` ≈30, `ext_cr_term.js` 3, `ext_vt.js` 2, `ui.js` 1, `app.js` 1,
  `index.html` 4; 0 by the W4 barrier except the one named waiver (`index.html` `theme-color` default, asserted
  equal to dark `--surface-page`).

**Red proof (per sub-test, recorded in T's summary):** run on the W3 tree → red with the listed offenders; after
the wave → green; then re-insert one offender each (one hold line, `--um0:#338ced`, `var(--bad,#c33)`,
`"#5b8def"` in `shared.js`, drop light `--fill-action-solid`, delete the force-dark selector from the re-point
list) → red again; revert with a scoped edit (never `git stash`).
**Local run (T adds):** `tests.test_ui_theme`, `tests.test_state_color_parity_app`, `tests.test_state_colors`,
`tests.test_term_theme`, `tests.test_ui_modules`, `tests.test_page_bundle`. **Barrier W4** adds
`tests.test_ui_theme` (already in the set) and lowers `PALETTE_WAIVERS` to the measured values.

### 10.5 Parity pass in the computed-style probe (barriers W4, W5, and W6)

Both views × both modes, `TERM_THEME` `app` and `black`. In each view, `UI.theme.apply(mode)`, then:
1. **Token read:** for every name in the semantic light/dark blocks and every classic alias name,
   `getComputedStyle(el).getPropertyValue(name)` on `document.documentElement`, on a classic-region element
   (`.side`) and on a CR scope element (`.tracker-next`) — normalised to rgba — must be equal across the three.
2. **Concept pairs** (`color`, `background-color`, `border-color`, `box-shadow` colour): `.side` ↔ `.cr-rail`;
   `.card` ↔ `.crd-panel`; `header.hd .hero` ↔ `.cr-topbar`; `.dot.live` ↔ `.cr-tile-dot.is-working`; a `.chip` ↔
   `.ui-chip` in CR; `.toast`/`.ui-toast` (one element, both views); `.unread-mark`; `.usage-mix` segments;
   `#msgmodal .modal` in both views; scrim (`.overlay` ↔ `.cr-scrim`); a link `a` in `.msgbody` both views;
   the focus ring (`:focus-visible` outline) both views; a terminal `.xterm-viewport` background in both views
   (classic and CR pane, `TERM_THEME=black`).
3. **Literal sweep:** walk every element in both views and collect computed colours; any colour not in the set of
   token values for that mode (plus `transparent`, `currentColor`-derived and the `color-mix` results) is listed.
Written to `reports/ui-normalisation-probe/w<n>-parity-<mode>.json`; the barrier fails on any inequality in (1)
or (2) and lists (3) for the slice that owns the element.

### 10.6 Post-implementation (fable) review — checklist item

Add to the W6 review brief, as its own item with its own verdict:
**"Palette parity, both directions, both modes."** Assume the implementer's report is false. (a) Run the §10.5
probe yourself on both views in light and dark (and `TERM_THEME=black`) — do not accept the barrier's JSON;
report any token or concept pair whose computed colour differs between classic and CR, and any computed colour
not in the token set. (b) Grep every web CSS/JS file and `index.html` for colour literals, `var(--x, <colour>)`
with undefined `--x`, custom properties with literal colours outside `tokens.css`, and any selector containing
`data-view`/`data-region` that declares a colour. (c) Confirm `PaletteParityTest` is red when one hold line is
re-inserted. Each finding with `file:line`, repro (view × mode × element → actual vs expected colour), fix
direction, the token to use, and the test that proves it.
