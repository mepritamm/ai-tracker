# ai-tracker SPA — UI Component Audit

Read-only audit of `aitracker/web/` (primary checkout, `main`). Goal: enumerate every UI
component the two views use, flag what should be generalised, and propose a component contract
so future UI work inherits the theme by default instead of spending design time.

Companion file: `reports/tracker-refinements-ui-inventory.md` (a separate agent inventories a
session's changes; this file is the component/theme audit, independent of it).

---

## 1. How the page is assembled

`aitracker/page.py:build_page()` inlines everything into one self-contained HTML page at serve
time:

- CSS = `app.css` + every `ext_*.css` (sorted glob) → dropped into `index.html`'s `__CSS__`.
- JS  = `app.js` + every `ext_*.js`  (sorted glob) → dropped into `index.html`'s `__JS__`.
- `page.py` also injects config markers (`LIVE_WINDOW`, list poll/gap timings, `TERM_TAB_HOSTS`,
  `TERM_THEME`).

So **all `ext_*` files land in one global namespace and one global stylesheet**. There is no CSS
module scope, no build step, no bundler — everything is vanilla JS/CSS with a flat global class
vocabulary. That global collision surface is the *cause* of most duplication below: every
`ext_*.css` that needs a token it doesn't own re-declares it locally (see §3).

### The two views

| Name the user uses | Code | Entry |
|---|---|---|
| **"dashboard view" / classic dashboard** | `app.js` + static shell in `index.html` | the default; `.app` tree is in `index.html` (lines ~77–220); detail pane is `app.js:renderFor()` |
| **"control-room view"** | `ext_cr_board.js` / `ext_cr_detail.js` / `ext_cr_dialogs.js` / `ext_cr_term.js` / `ext_insights.js` | `#nextRoot` (`index.html:235`, `<div id=nextRoot class="tracker-next cr" hidden>`) |

Switching: `ext_cr_boot.js:setUiMode('classic'|'next')` (persisted to `localStorage['tracker.ui']`).
The Control Room has **four sub-views** toggled by `showView()` (`ext_cr_boot.js:296`): `board`
(default, 8-tile board + rail + triage), `sessions` (full session list), `detail` (per-session
detail), `insights`.

### Two theme mechanisms (a finding on its own)

- Classic: `html.light` class toggle, dark-by-default. `app.js:setTheme()` (line 391) →
  `document.documentElement.classList.toggle("light", …)`, persisted to `localStorage.theme`.
- Control Room: `.tracker-next` (light **by default**) vs `.tracker-next.is-dark`
  (`ext_cr.css:38` light, `ext_cr.css:319` dark), driven by `ext_cr_boot.js:resolveTheme()/applyTheme()`
  (lines 116/140), persisted to `localStorage['tracker.theme']` (`'auto'|'light'|'dark'`).

They are kept in sync by a **hand-written two-way shim** (`ext_cr_boot.js:syncClassicTheme()`, with
a `_syncingClassicTheme` re-entrancy guard and a `themechange` listener) that converts one toggle
into the other's. Two theme systems + a sync shim is strictly more surface than one shared mechanism.

---

## 2. Component inventory

Legend: **Builder** = JS function that creates DOM; **Style** = CSS selector(s); **Views** = where
it renders (C = classic dashboard, CR-B = control-room board, CR-S = CR sessions, CR-D = CR detail,
CR-Dlg = CR dialogs, CR-T = CR terminal, CR-I = CR insights). **Dup** = number of near-duplicate
implementations/variant families of the same concept. Line refs are `file:line`.

### 2.1 Shell / layout

| Component | Builder | Style | Views | Dup |
|---|---|---|---|---|
| App frame | `index.html` static | `.app` (index.html:77) | C (hosts everything) | 1 |
| Sidebar + header | `index.html` static | `.side`, `.sidehead`, `.sidetop`, `.sidetop2` | C | — |
| Sidebar footer | static | `.sidefoot`, `#hostlbl` | C | — |
| CR shell + top bar | `ext_cr_board.js:buildShell()` (855) | `.cr-app`, `.cr-view`, `.cr-topbar`, `.cr-topbar-label` | CR-B | — |
| Body columns | static | `.body`, `.statecol`, `.actcol`, `.band` | C | — |
| Background-work drawer | `app.js:openBgDrawer()` (1783) | `.bgdrawer`, `.bgtab`, `.bggrid` | C | — |
| Mobile scrim | static | `.scrim` (C) vs `.cr-scrim`/`.cr-backdrop` (CR) | both | 2 |
| Footer | static | `.foot` (index.html:236) | C | — |

### 2.2 Session list (rail)

| Component | Builder | Style | Views | Dup |
|---|---|---|---|---|
| Session row (classic) | `app.js:sessionRow()` (1464) + `renderSide()` (1346) | `.sitem`, `.srow1`, `.shline`, `.smeta` | C | **2** |
| Session row (CR rail) | `ext_cr_board.js:railRow()` (~1163) + `renderSessionRows()` (1229) | `.cr-rail-row`, `.cr-rail-dot` | CR-B, CR-S | ↑ |
| Section band | static | `.secband` | C | 1 |
| Agent group (collapsible) | `app.js:sessionRow()` / `ext_cr_board.js` agent buckets | `.agrp`/`.agrphdr`/`.agrpkids` (C) vs `.cr-rail-agentrow` (CR) | both | 2 |
| Pin / rename affordances | `app.js:togglePin/renameSession()` | `.pin`, `.ren` (C) vs `.cr-rail-pin/rename/remove` (CR) | both | 2 |

### 2.3 Cards / tiles / panels

| Component | Builder | Style | Views | Dup |
|---|---|---|---|---|
| Detail card | static + `app.js:renderFor()` (1992) | `.card`, `.cbody`, `.ovrow`/`.ovk`/`.ovv` | C | **3** |
| Board tile | `ext_cr_board.js:boardTiles()` (390) | `.cr-tile` + `--hero`, `--agentgroup`, `.cr-tile-head/state/map/sidebar/action` | CR-B | ↑ |
| Detail section | `ext_cr_detail.js:Detail.mount()` (1588) | `.crd`, `.crd-header`, `.crd-panel`, `.crd-columns`, `.crd-spine` | CR-D | ↑ |
| Config section card | `ext_cr_dialogs.js` | `.cr-seccard` | CR-Dlg | — |
| Insights panel | `ext_insights.js` | `.insights-panel`, `.insights-page` | CR-I | — |

Three independent "card" systems (`card` / `cr-tile` / `crd`) plus `cr-seccard` = the single
largest visual inconsistency source (see §5).

### 2.4 Chips / badges / pills / dots

| Component | Builder | Style | Views | Dup |
|---|---|---|---|---|
| Generic chip | `app.js` (index.html `.chips` row) | `.chip`, `.wrapchip` | C | **~8** |
| Agent badge | `app.js:sessionRow()` | `.agentbadge` (`.runs`/`.live`) | C | ↑ |
| State badge | `app.js:sessionRow()` | `.statusbadge` (+ `.waiting`/`.done`) | C | ↑ |
| Live count pill | static | `.livebadge`, `.activebadge` | C | ↑ |
| Status dot (pulse) | `app.js` + CSS | `.dot` (pulseDot/pulseAmber keyframes) | C | ↑ |
| Model chip | `app.js:modelChip()` (1441) + `ext_cr_board.js:modelChip()` (781) | `.cr-model-chip` | both | ↑ |
| CR state pip | `ext_cr_board.js:glyph()` (837) | `.cr-orb-pip` | CR-B | ↑ |
| CR detail stat chip | `ext_cr_detail.js` | `.crd-statchip-arts`, `.crd-pill-state` | CR-D | ↑ |
| CR term pill | `ext_cr_term.js` | `.cr-term-pill`, `--model`, `--effort`, `--login` | CR-T | ↑ |
| Model picker chip | `ext_models.js` | `.mixchip` | C | ↑ |

### 2.5 Buttons

| Component | Builder | Style | Views | Dup |
|---|---|---|---|---|
| Header icon buttons | static | `.srchbtn`, `.flagbtn`, `.tn-entry` | C | **~8** |
| Modal nav/copy buttons | static | `.mbtn`, `.mdbtn`, `.mpos`/`.mnav` | C | ↑ |
| CR icon button | `ext_cr_board.js:h()` | `.cr-icon-btn` | CR-B | ↑ |
| CR button | `ext_cr_dialogs.js` | `.cr-btn` | CR-Dlg | ↑ |
| CR segmented | `ext_cr_dialogs.js` / board | `.cr-seg-btn`, `.cr-theme-seg`, `.crd-seg`, `.cr-term-seg`, `.cr-triage-cell` | CR | ↑ (segmented control appears 5×) |
| CR detail button | `ext_cr_detail.js` | `.crd-btn`, `.crd-iconbtn` | CR-D | ↑ |
| CR term button | `ext_cr_term.js` | `.cr-term-btn`, `--solid`/`--outline`/`--ghost` | CR-T | ↑ |
| Toggle switch | `ext_cr_dialogs.js` | `.cr-toggle`, `.cr-toggle-knob` | CR-Dlg | 1 |

### 2.6 Modals / dialogs / toasts

| Component | Builder | Style | Views | Dup |
|---|---|---|---|---|
| Modal host | `index.html` static + `app.js` close fns | `.overlay` > `.modal` > `.mh`/`.mb` (`#diffmodal`, `#msgmodal`) | C | **2** |
| CR dialog host | `ext_cr_dialogs.js` | `.cr-scrim`, `.cr-dialog-*` (`-help`/`-config`/`-cap`/`-map`/`-login`), `.cr-dialog-close`, `.cr-popout` | CR | ↑ |
| Toast | `app.js:toast()` (2051) | `.toasts` (index.html:237) | C | **2** |
| CR toast | `ext_cr_term.js` / `ext_cr_dialogs.js` | `.cr-toast` (`.cr-toast-clickable`) | CR | ↑ |
| Recovery banner | static | `.recovery-banner` (index.html:238) | both | 1 |

### 2.7 Forms / search / inputs

| Component | Builder | Style | Views | Dup |
|---|---|---|---|---|
| Search box | static | `.searchbox` | C | **2** |
| CR top search | `ext_cr_board.js` | `.cr-topsearch`, `.cr-topsearch-pop`, `--float` | CR-B | ↑ |
| Detail search card | static | `#dsearchcard`, `.searchbox.dsearch` | C | — |
| Command-runner input | `ext_run.js` | `.runinput`, `.runbar`, `.runout` | C | 1 |
| Config text field | `ext_cr_dialogs.js:cfgRow()` | `.cr-cfg-textfield-wide`, `.cr-cfg-status` | CR-Dlg | 1 |
| Compose note | `ext_compose.js` | `.compose-*` (`-head`/`-card`/`-input`/`-actions`) | C | 1 |

### 2.8 Status / progress / meters

| Component | Builder | Style | Views | Dup |
|---|---|---|---|---|
| Progress ring | static | `.ring`, `.ringctr`, `.ringpct`, `.ringsub` | C | — |
| Context meter + sparkline | `app.js` | `.ctxpeak`, `.ctxpeak-bar`, `.ctx-series`, `.ctx-history`, `.ctx-data` | C | — |
| Usage mix bar | `app.js` | `.usage-mix`, `.usage-mix-bar` | C | **3** (categorical palettes) |
| CR usage bar | `ext_cr_dialogs.js` | `.cr-usage-bar`, `.cr-usage-fill` | CR-Dlg | ↑ |
| CR detail timeline/spine bars | `ext_cr_detail.js` | `.crd-spine`, `.crd-spine-bar`, `.crd-timeline-filters` | CR-D | ↑ |
| Triage histogram | `ext_cr_board.js:triageCounts/activityHistogram()` (447/466) | `.cr-triage-cell`, `.cr-triage-hist`, `.cr-triage-count` | CR-B | ↑ |
| ANSI term colours | `ext_run.js:sgrClass()` | `.runout .a30…a107` (SGR map) | C | well-tokenised |

### 2.9 Terminal surfaces

| Component | Builder | Style | Views | Dup |
|---|---|---|---|---|
| Terminal (full/pop/in-tab) | `ext_vt.js` (+ xterm vendor) | `.vtfull`, `.vtpane`, `.vtrow`, `.vttoolbar`, `.vtctxbar`, `.vtpane`, `.vtswitchers`, `.vtmodal` | C | **2 chrome stacks** |
| Terminal splits | `app.js:termSplit()` (178) | `.tsplit` | C | — |
| CR terminal pane | `ext_cr_term.js:mount()` (skin over ext_vt core) | `.cr-term-pane`, `.cr-term-statusbar`, `.cr-term-pill`, `.cr-term-overlay`, `.cr-term-headpill` | CR-T | ↑ |
| Launch/attach picker | `ext_launch.js` | `.extlaunchbtn`, `.cwdmodal`, `.cwditem`, `.sidenewgroup` | C | 1 |

`ext_cr_term.js` is explicitly a *skin* over `ext_vt.js`'s transport/resize/xterm core (its header
comment says "must not duplicate that subsystem's transport"), so the duplication is the **chrome**
(toolbar, pills, status bar, overlay), not the pty plumbing. Acceptable, but the chrome could be one
parametrised component.

### 2.10 Markdown / diagram rendering

| Component | Builder | Style | Views | Dup |
|---|---|---|---|---|
| Markdown renderer | `app.js:md()/mdSafe()/mdBlock()` (398+) | `.md`, `.mmd`, `.mdh`, `.mdpre`, `.cblock` | both | 1 core, but re-styled per scope: `.cr` (ext_cr.css) and `.cr-rendered-md` (dialogs) re-scope |
| Mermaid diagrams | `app.js:mermaidSvg()/renderMermaid()/upgradeMermaidIn()` (573/1240/1263) | `.mmdsvg`, `.mmd`, `.css`, `.js` | both | 1 (shared, good) |
| Cod-copy button | static | `.codecopy` (ext_cr_boot.css) | both | 1 |

### 2.11 Empty states / misc

| Component | Builder | Style | Views | Dup |
|---|---|---|---|---|
| Empty state | everywhere | `.empty` | C (CR has no shared `.empty`; uses per-tile/`cr-tile` empty + first-run) | **2** |
| First-run / onboarding | `ext_cr_boot.js` | `.cr-firstrun`, `.cr-firstrun-tile/checks/preview/actions/copy` | CR-B | 1 |
| Session lineage | (detail) | `.cr-lineage-tree/row/connector/relation` | CR-D | 1 |
| Agent map | `ext_cr_dialogs.js` | `.cr-amap`, `.cr-amap-node`, `.cr-amap-dot`, `.cr-amap-list` | CR-Dlg | 1 |
| State table / diff view | `ext_cr_dialogs.js` | `.cr-state-table`, `.cr-diffline`, `.cr-diffline-prefix/text` | CR-Dlg | 1 |
| Icons | `app.js:ico()/applyIconStyle()` (91/357) + `ext_cr_board.js:icon()` (806) | `.ico`, `.ico-glyph`, sprite `#i-*` in index.html | both | 1 sprite, 2 builder fxns (`ico()` duplicated in board.js) |

**Component family count:** ≈ **55** distinct component families above, spanning both views.

---

## 3. Theme primitives

### 3.1 The two token vocabularies (root-cause finding)

The app currently ships **two parallel, incompatible design-token systems**, one per view, plus
hand-maintained parity shims between them:

**A. Classic `app.css` — flat, dark-by-default** (`app.css:1` `:root`, `html.light` override):

```
--app --side --card --raised --line --line2 --line3 --text --head --muted --dim
--green --green2 --amber --gold --blue --red --violet --ring1 --ring2 --glow
--selbg --sel-line --chipbg --hl
--amber-bg --amber-deep --amber-line --green-bg --green-deep --green-line
--blue-deep --blue-line --red-line --red-bg
--st-awaiting --st-working --st-working-rgb --st-landed --st-flagged --st-failed
--amber-rgb --st-awaiting-text --st-flagged-text --st-failed-text
--pin-blue --pin-blue-bg
--ico-scale --ico-chevron-down --ico-chevron --ico-check
`

**B. Control Room `ext_cr.css` — full 01-foundations.md scale, light-by-default**
(`ext_cr.css:38` `.tracker-next`, `:319` `.tracker-next.is-dark`):
`--surface-*` (15) · `--text-*` (13) · `--line-*` (11) · `--state-*` · `--fill-*` · `--shadow-*` ·
`--glow-*` · `--font-*` · `--fs-* --lh-* --fw-* --ls-*` (type scale) · `--space-* --gap-*` ·
`--radius-*` · `--motion-*` · `--ico-*`.

B is the richer, better-designed system (semantic groups + full type/space/radius/motion scale
that A entirely lacks). A is a flat bag with dedicated `-bg/-deep/-line` tints.

**The parity is maintained by hand**, copying hex values between the two files (each comment says so):
- `--pin-blue` (app.css) ⇄ `--text-dusk` (ext_cr.css) — hex copied verbatim, both themes
  (app.css:15 and the comment block above it).
- `--st-awaiting/-working/-landed/-flagged/-failed` (app.css) ⇄ `--state-awaiting/-working/-done/-flagged/-failed`
  (ext_cr.css, `--st-working` deliberately un-aliased to green), plus `--st-*-text` ⇄ `--text-*`.
- These break the moment either palette is retuned, because the coupling is a comment, not a
  `var()` repoint.

### 3.2 Fonts / radii / shadows

- Fonts: `'Source Sans 3', system-ui, sans-serif` body, `'JetBrains Mono', monospace` (app.css
  `html,body` + `.mono`). Same families are expected by the CR's `--font-*` tokens — one font pair
  declared two ways.
- Radii: classic hardcodes `border-radius` values (6/8/10/20px, e.g. `.searchbox` 8px, `.sitem`
  10px, `.livebadge` 20px) because A has **no `--radius-*` scale**; CR has `--radius-*` but several
  CR rules still hardcode `8px` (e.g. `.insights-panel { border-radius:8px }`, ext_zz_insights.css).
- Shadows: classic uses ad-hoc `box-shadow` literals; CR has `--shadow-*` but board still emits
  `box-shadow: 0 6px 24px #0005` (ext_cr_board.css:244) and scrims fall back to
  `var(--scrim, rgba(0,0,0,.35))` (ext_cr_board.css:1280).

### 3.3 Where styles bypass the tokens (hardcoded values)

Counts of hardcoded hex / `rgb()/rgba()` / named colours per file (excluding the `:root`/token
definition blocks where hex is legitimately the source of truth):

| File | hex | rgb()/rgba() | worst offenders |
|---|---|---|---|
| ext_cr_dialogs.css | **228** | 9 | `var(--text-primary, #1E1B17)`, `var(--surface-raised, #FFFFFF)` — **light-theme literals baked in as `var()` fallbacks** (≈30 occurrences, e.g. lines 47, 70–100, 262, 666–714). When a CR dialog element rendered outside `.tracker-next` scope, it silently falls back to a light cream that is wrong on dark. |
| ext_cr.css | 139 | 19 | mostly the doc's own literal values in the token definitions (legitimate), but several sit in rules. |
| app.css | 119 | 39 | many in token defs; `--um*`/usage-mix categorical hex and pulse keyframes were the fixed hardcode cases (now `--*-rgb`). |
| ext_cr_boot.css | 79 | 4 | `#msgmodal` re-defines classic's `--card/--text/...` tokens a second time (lines 173, 303) — a **token-mirroring** bypass, not a colour one. |
| ext_cr_term.css | 25 | 5 | pulse keyframes `rgba(217,184,85,…)` duplicated from board/detail (ext_cr_term.css , board.css:1619, detail.css:734 — the **same `@keyframes` body copied 3×**). |
| ext_zz_insights.css | 16 | 0 | a **third** categorical palette `--insight-series-1..8` with its own hex pairs, separate from app.css's `--um0..3` and the CR accents. |
| ext_zz_recovery.css | 1 | 0 | fine |
| ext_vt.css | 0 | 11 | scrim/shadows only (`.vtmodal` shadows), but the palette is otherwise inherited. |

**Named colours** (black/white/red/…): app.css uses ~200 named tokens (mostly `transparent/currentColor` in SVG/icon rules — benign, but worth a lint).

**Worst hardcoded-value examples:**

1. `ext_cr_dialogs.css` `var(--text-primary, #1E1B17)` — light literal as fallback ≈30×. On the classic
   dashboard (no `.tracker-next` ancestor) a CR dialog would render light-on-dark if ever reused there.
2. Same pulse `@keyframes` (`rgba(217,184,85,…)`) copied verbatim into `ext_cr_board.css:1619`,
   `ext_cr_detail.css:734`, `ext_cr_term.css` — a gold glow with no shared `--glow` token.
3. `ext_cr_boot.css:303` re-defining `--card/--text` inside `#msgmodal` — classic's tokens cloned under
   a CR id to make one dialog theme-correct, instead of that dialog using CR tokens.
4. `.tracker-next .cr-topsearch-pop { box-shadow:0 6px 24px #0005 }` (ext_cr_board.css:244) — 4-digit
   hex shadow hardcode inside a system that has `--shadow-*`.

### 3.4 Inconsistent *within* a view

- **CR detail uses a different prefix than the rest of CR**: `ext_cr_detail.css` styles everything as
  `crd-*` (507 `.cr`-scoped selectors), while board/dialogs/term use `cr-*`. Two parallel namespaces
  inside one view, both heavily duplicated (`.crd-btn` vs `.cr-btn`, `.crd-seg` vs `.cr-seg-btn`,
  `.crd-pill-state` vs `.cr-orb-pip`).
- CR default theme is **light** (`.tracker-next`), classic default is **dark** (`:root`) — the same
  "toggle" lands on opposite sides in the two views.

---

## 4. Generalisation candidates (ranked by payoff ÷ effort)

Effort: **S** = a handful of files, mechanical; **M** = new shared module + refactor call sites;
**L** = archival/payoff-spanning refactor.

| # | Shared primitive | Replaces (call sites / selectors) | Effort | Payoff |
|---|---|---|---|---|
| 1 | **One token vocabulary.** Make `.tracker-next`/`:root` both *repoint* to a single `--surf/--text/--line/--state/--accent` set (or adopt B as canonical and alias A's flat names to it). Deletes the `--st-*`⇄`--state-*`, `--pin-blue`⇄`--text-dusk` hex-copy shims, the `var(--x, #hex)` fallbacks, the `#msgmodal` token clone, and the 3 duplicated pulse keyframes. | `app.css:1` :root, `ext_cr.css:38/319`, `ext_cr_boot.css:173/303`, the `var(--…,#hex)` lines in ext_cr_dialogs.css | **L** | **Highest** — removes the root-cause of every inconsistency below, and future features get both themes free |
| 2 | **One chip/badge/pill factory** `chip(kind,text)` + one `.chip` (`.chip—state`, `.chip—agent`, `.chip—model`) with modifiers. | `.chip` `.wrapchip` `.agentbadge` `.statusbadge` `.livebadge` `.activebadge` (C) + `.cr-model-chip` `.crd-statchip-arts` `.cr-term-pill` `.mixchip` (CR) — ~8 families | **M** | Very high — the single most-numerous scattered concept |
| 3 | **One status-dot/badge primitive** (one builder + `.dot` with `data-state` modifier driving `--st-*` fill/border/text). | `.dot`+`.statusbadge` (C) vs `.cr-orb-pip`/`.cr-rail-dot`/`.crd-pill-state` (CR); the `--st-*`/`--st-*-text` vs `--state-*`/`--text-*` split | **S** | Very high — state is the most semantically load-bearing signal in the product |
| 4 | **One modal/dialog host + one toast.** `modal({title,...})` + `toast()`, shared. | `.overlay`/`.modal`/`.mh`/`.mb` (C) vs `.cr-scrim`/`.cr-dialog-*`/`.cr-popout` (CR); `app.js:toast()` vs `.cr-toast` | **M** | High — dialogs are where cross-view inconsistency is most visible |
| 5 | **One button set** `btn(kind)` (ghost/outline/solid/icon/seg). | `.srchbtn` `.flagbtn` `.tn-entry` `.mbtn` `.mdbtn` (C) + `.cr-btn` `.cr-icon-btn` `.cr-seg-btn` `.crd-btn` `.crd-iconbtn` `.cr-term-btn--*` (CR) | **M** | High |
| 6 | **One session-row/card family.** One `sessionRow()` + one detail renderer parameterised by density, instead of classic `renderSide/sessionRow/renderFor` and CR `renderSessionRows/railRow/boardTiles`/`CR.detail.mount`. | `app.js:1346/1464/1992` vs `ext_cr_board.js:1229/~1163/390` vs `ext_cr_detail.js:1588` | **L** | High (but largest risk; do last) |
| 7 | **One segmented-control primitive** `seg(items)`. | `.bgtab` (C) + `.cr-seg-btn` `.cr-theme-seg` `.crd-seg` `.cr-term-seg` (CR, appears 5×) | **S** | High |
| 8 | **One empty-state + one first-run/onboarding rule.** | `.empty` (C only) + `.cr-firstrun-*` (CR only) — CR has no shared empty state, classic has no first-run | **S** | Medium |
| 9 | **One search box** with modifiers. | `.searchbox`/`.searchbox.dsearch` (C) vs `.cr-topsearch--float` (CR) | **S** | Medium |
| 10 | **One progress/meter set** (bar, ring, sparkline) with `--accent` vars. | `.ring` `.ctxpeak` `.ctx-series` `.usage-mix` (C) vs `.cr-usage-bar` `.crd-spine-bar` `.cr-triage-hist` (CR) | **M** | Medium |
| 11 | **One categorical palette** for charts (kill `--um0..3` and `--insight-series-1..8`, keep one). | app.css `.usage-mix`, `ext_zz_insights.css` | **S** | Medium |
| 12 | **One theme mechanism.** Delete the classic↔CR sync shim; both views toggle the same root class/attr. | `app.js:setTheme()` vs `ext_cr_boot.js:resolveTheme/applyTheme/syncClassicTheme` | **M** | Medium |
| 13 | **One terminal chrome** (toolbar/pills/status bar) parameterised, over the existing shared transport. | `.vt-*` chrome vs `.cr-term-*` chrome (transport already shared) | **M** | Medium |

**Top 3 by payoff:** #1 (token unification), #2 (chip/badge factory), #4 (modal/toast host).
Close behind: #3 (status dot) and #7 (segmented control) as cheap quick wins.

---

## 5. Cross-view inconsistencies (same concept, different look)

1. **Cards**: classic `.card` (small radius, `--card` surface, `--line` border) vs CR board `.cr-tile`
   vs CR detail `.crd` — three paddings/borders/radii for "a panel", and CR has two of its own.
2. **Session row**: classic `.sitem` (hover `--selbg`, `.active` `--sel-line` border) vs CR `.cr-rail-row`
   (own spacing + dot gutter) — different hover/selected treatment.
3. **Status colour**: classic derives state colours from `--st-*` (dark default `:root`); CR from
   `--state-*` (light default `.tracker-next`). The same "working" session is `#29d398` in dashboard
   and CR dark vs a different green in CR light — and `--pin-blue`/`--text-dusk` parity is a copied hex.
4. **Buttons**: classic has no canonical button (icons + text buttons are bespoke per spot); CR has
   a real set (`cr-btn`, `cr-icon-btn`, 3 term variants, segmented). Classic buttons look "ad-hoc" next
   to CR's.
5. **Empty states**: classic has `.empty`; CR has none globally (its first-run and per-panel "empty"
   are ad-hoc). Same "nothing here" renders differently.
6. **Default theme**: classic opens dark, CR opens light (the mode-switch *looks* like a brightness flip).
7. **Radii/spacing**: classic hardcodes 6/8/10/20px radii (no scale); CR has `--radius-*` but hardcodes
   `8px` in the insights panel — neither is fully tokenised.
8. **Search**: classic search sits in the sidebar (`.searchbox`); CR search floats over the top bar
   (`.cr-topsearch--float`) — different affordance for the same action.

---

## 6. Minimal component contract (what a new feature should follow)

Conventions that (a) respect the repo's stdlib-only/no-build/no-deps/vanilla-JS-CSS rules and
(b) make a new component match the theme by default. This is the answer to "how do we stop spending
design time on every new feature."

**Naming.** One prefix per layer, and only these:
- Layout/containers → `.card`, `.panel` (retire the `cr-tile` vs `crd` vs `card` split — pick `.card`
  everywhere, add a `data-view` or modifier if density differs).
- Primitives → `.chip`, `.btn`, `.dot`, `.seg`, `.modal`, `.toast`, `.empty` (no `crd-`/`cr-term-`/
  `vt-` novelty prefixes for *shared* concepts; keep a file's own prefix only for genuinely
  file-private internals, e.g. one-off ANSI/SGR maps).

**Modifiers** are `data-state`/`data-kind` attributes or a `--modifier` class, never a new class per
case: `.chip[data-kind=agent]`, `.btn[data-kind=ghost]`, `.dot[data-state=working]`. State colours
come from ONE state token set (see vars below), applied via the modifier — so "add a new session
state" = one token + one enum value, not a new `.foo-badge` + hex.

**Token vars a component must consume (never hardcode):**
- Colour: the *single* surface/ink/line/accent set (adopt one vocabulary; target = `--surface-*`,
  `--text-*`, `--line-*`, `--state-*` with the classic flat names as thin aliases). A component
  never writes a hex/rgba literal; chart palettes use the ONE `--chart-series-*` set.
- Shape: `--radius-*`, `--space-*`, `--gap-*` (add this scale to classic's side — it currently has none).
- Type: `--fs-* --lh-* --fw-*` + the two font vars (`'Source Sans 3'` body, `'JetBrains Mono'` mono).
- Elevation: `--shadow-*`; motion: `--motion-*`; icons: `.ico`/sprite `#i-*` with `--ico-scale`.

**Builder**: one DOM-building style. Prefer the `h()` helper (ext_cr_board.js:790) or a single
`el()` helper over raw `innerHTML` string concatenation (today app.js/ext_cr_detail.js and
ext_vt.js mix three approaches); a shared helper also gives a single place to do `esc()`.

**Renderer vs policy**: keep "server owns policy, client renders it" (existing convention) — a UI
primitive takes its kind/label from the server field, never re-derives a threshold/state in JS.

**Registering**: a new component ships its styles in ONE file, consumes shared tokens, and adds
**no new token** unless there is genuinely no existing one — if a needed token value differs
between light/dark, add one light/dark pair at the shared root, not a file-local `:root` copy.

---

*Audit produced from the primary checkout at `main` (no edits made). Line refs are against the
current working tree; the `ext_*` files are concatenated in sorted-glob order by `page.py`, so
all of them share one global scope.*