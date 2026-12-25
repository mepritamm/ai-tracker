# Setup and Help — UI contract audit

Read-only audit of the "Setup and Help" feature against
`docs/design/ui-modules-and-tokens.md` and the repo's hard rules.

- Worktree: `/Users/pritammondal/Documents/Projects/AIengg/ai-tracker/.claude/worktrees/setup-and-help`
- HEAD: `c9b3f0e` (== `personal/main`)
- Range audited: `2d2bfbd..HEAD` (commits `ab42f84`, `53860cf`, `0e5ae75`, `475f1cd`, `c9b3f0e`)
- Files audited: `aitracker/web/ext_zzz_help.js`, `aitracker/web/ext_zzz_help.css`, and the
  help hunks in `ext_cr_board.js`, `ext_cr_boot.js`, `ext_cr_dialogs.js`, `ext_cr_term.js`
- Environment: `node --version` → **v26.15.0** (render smoke did **not** skip)

## Verdict

The token half is clean; the primitive half is not. `ext_zzz_help.css` names no raw
colour, uses only `var(--z-*)` for stacking, has no `var(--x,#hex)` fallbacks and no
view-scoped colour blocks. But `ext_zzz_help.js` uses **zero** `UI.*` primitives and
hand-builds every button, chip, card, toast and icon — and the view has no
render-smoke assertion. Two deviations (cross-view nav by raw hash, board→help coupling)
are structural.

## Violations

### 1. Controls hand-built instead of `UI.*` primitives — HIGH

Rule broken: *"Controls are built with the UI.* primitives: UI.button, UI.chip, UI.seg,
UI.card, UI.modals, UI.toast, UI.tooltip and UI.icon. No hand-built equivalents."*

`aitracker/web/ext_zzz_help.js` contains **no** `UI.` reference at all (0 matches), while
every other view file (`ext_cr_board.js`, `ext_cr_detail.js`, `ext_cr_dialogs.js`,
`ext_cr_term.js`, `ext_health.js`, `ext_insights.js`, `ext_launch.js`, `ext_models.js`,
`ext_vt.js`, `ext_cr_boot.js`, `app.js`, `shared.js`) uses at least one.

| Kind | `ext_zzz_help.js` lines | Should be |
|---|---|---|
| Hand-built `<button>` (18) | 146, 284, 287, 292, 455, 784, 1232, 1246, 1264, 1389, 1527, 1531, 1726, 1771, 1990, 2002, 2140, 2247 | `UI.button(label, {kind, size, icon, onClick})` |
| Hand-built chip (3) | 85, 122, 910 | `UI.chip(text, {kind:'badge', tone:'state'|'meta'})` |
| Hand-built card (1) | 473 (`cr-help-go-card`) | `UI.card({...})` |
| Hand-built toast/undo bar (1) | 1526–1550 (`cr-help-undo`, `role=status`, 10 s timer) | `UI.toast(msg, opts)` |
| Text glyph used as icon (5) | 460 `↗`, 1248 `↗`, 1393 `↗`, 1533 `×`, 2143 `☰` | `UI.icon('arrow-up-right'|'close'|'menu')` (keep the existing `aria-label` on the close button) |

Mirrored hand-built styles in `aitracker/web/ext_zzz_help.css` (same rule, CSS side):

| Selector | Lines | Duplicates |
|---|---|---|
| `.cr-help-btn`, `.cr-help-btn.is-solid` | 120–134 | `.ui-btn` |
| `.cr-help-chip`, `.cr-help-chip--{done,default,todo,optional,blocked,unknown,info}`, `--edited` | 140–155, 351 | `.ui-chip` |
| `.cr-help-undo`, `.cr-help-undo button` | 526–553 | `.ui-toast` |

Note: `cr-help-note` is defined in `ext_cr_dialogs.css:337`, not the help stylesheet, so
that one is correctly shared.

### 2. Cross-view navigation bypasses `UI.nav` / `UI.view` — MEDIUM

Rule broken: *"Cross-view navigation goes only through UI.nav or UI.view."*

- `aitracker/web/ext_zzz_help.js:439–450` — `HELP.gotoHref` composes a raw
  `#config/<section>?show=<anchor>` and `HELP.goDoIt` opens it via
  `window.open(href, 'aitracker-app')` (call sites at 461, 1394, 1868; the same-session
  path is also reachable from `ext_zzz_help.js:2306`).
  Should be `UI.nav.open('config', {section, anchor})` — the seam `ext_health.js:61`
  already uses (`UI.nav.open('config', {section: item.fix.target})`), with `UI.view.set`
  for the classic switch instead of a named-tab hand-off.

Not a violation (correctly uses an established seam): `HELP.ctx.emit('open:config', …)`
at `ext_zzz_help.js:1253` and `ext_cr_board.js:2299` go over the CR bus that
`ext_cr_board.js:2016/2602/2648/2655` already use; `CR.dialogs` (help at :1335) is the
shared modal host term/detail also use.

### 3. Board depends on the help view directly — LOW

Rule broken: *"Views depend on Shared and never on each other."*

- `aitracker/web/ext_cr_board.js:2284` (`CR.help.search`) and `:2304` (`CR.help.route`)
  reach into the help view for the command palette. There is no shared search registry,
  so this is a view→view dependency. Acceptable short-term (guarded, read-only calls),
  but it belongs in a shared seam; note it rather than block on it.

### 4. No render-smoke assertion for the help view — HIGH

Rule broken: *"A rendered panel has a render-smoke assertion in tests/test_render_smoke.py."*

`tests/test_render_smoke.py` drives only `CR.detail.mount` (`:271`) and the classic
`render(d)`. It exercises the help route only as far as "the bundle loads with no
uncaught exception"; the help view (`CR.help.route()` → `HELP.frame`) is never rendered.
A throw inside the help render path would pass the smoke, exactly the failure the test
exists to catch.

### 5. Radius and motion literals — LOW

Rule broken: *"Colours, radius, z-index, motion and shadows come only from tokens.css
semantic tokens."* (These match existing literal use in `ext_cr_dialogs.css` /
`ext_cr_detail.css`, so they are new debt in a known pattern, not new-debt outliers.)

- `aitracker/web/ext_zzz_help.css:466` and `:478` — `border-radius: 0` → `var(--radius-none)`.
- `aitracker/web/ext_zzz_help.css:567` — `border-radius: 50%` (no circle token exists; note only).
- `aitracker/web/ext_zzz_help.css:569` — `animation: cr-help-spin 0.9s linear infinite` →
  duration from a motion token (`--motion-*` exist; no spin token exists, so either add
  one or accept the literal).

## Clean (no violations)

| Rule | Result |
|---|---|
| Colours: no hex / rgb / named values | Clean. `white-space`, `transparent`, `currentColor` are not palette values; no `background`/`color`/`fill`/`stroke` literal. |
| `var(--x,#hex)` fallbacks | None. |
| `z-index` literals | None; all `var(--z-modal)` / `var(--z-toast)` / `calc(var(--z-modal) - n)` (lines 418, 462, 474, 485, 531). |
| View-scoped colour blocks / `:root` overrides | None. |
| Shadows | No `box-shadow` at all. |
| `hidden` respected | `.cr-view[hidden] { display:none }` (`ext_cr_boot.css:132`); `HELP.h` sets `el.hidden` (js:44); `cr-help-edit-error` has no `display` rule, so `hidden` wins. |
| Icon-only controls have an accessible name | `aria-label` on nav toggle (2142), nav close (785), search (766), stepbar (1773), undo close (1532), hints toggle (1993); `aria-expanded` set. |
| Modals through `UI.modals` | The `cr-help-scrim` (2144) is a mobile nav-drawer scrim, not a modal (no `role=dialog`, no focus trap); no modal is hand-built. |
| Module manifest | Both files listed: `tests/test_ui_modules.py:47` (`ext_zzz_help.css`) and `:48` (`ext_zzz_help.js`), layer `cr`. |
| Help hunks in other files | `ext_cr_boot.js` (view slot `hidden` at 249, `CR.help.load/route` at 274–275, `UI.toast` fallback at 476, re-hint on data), `ext_cr_dialogs.js` (`data-help-anchor`/`data-help-label` attributes, `findHelpAnchor`, `cr-help-note`), `ext_cr_term.js` (`mkAction("Setup and Help","help",{icon:"help"})` → `ctx.emit('open:help')`) all route through existing seams. |

## Test results

Each module run on its own, one process per module, `TRACKER_AUTH`/`OR_KEY_CMD` unset:

| Module | Result |
|---|---|
| `tests.test_ui_modules` | Ran 26 tests — OK |
| `tests.test_ui_theme` | Ran 27 tests — OK |
| `tests.test_ui_primitives` | Ran 22 tests — OK |
| `tests.test_ui_widgets` | Ran 11 tests — OK |
| `tests.test_render_smoke` | Ran 9 tests — OK (did **not** skip; node present) |
| `tests.test_cr_detail_regression` | Ran 9 tests — OK |

The gate is green because neither the token ratchet nor the primitives test enforces
*view* use of `UI.*` or help's render coverage — the violations above are doc-level, not
gate-level.

## Recommended fixes

1. Rebuild the help controls on `UI.button` / `UI.chip` / `UI.card` / `UI.toast` /
   `UI.icon`; delete `.cr-help-btn`, `.cr-help-chip*`, `.cr-help-undo*`; keep `aria-label`.
2. Route `gotoHref`/`goDoIt` through `UI.nav.open('config', …)` / `UI.view.set`.
3. Add a help branch to `tests/test_render_smoke.py` that calls `CR.help.route()` on
   `/api/help` + `/api/help/state` fixtures and asserts the screen/nav/topic/guide panels
   render content.
4. Move help search behind a shared index seam so `ext_cr_board.js` no longer calls
   `CR.help.search` directly.
5. Replace `border-radius: 0` with `var(--radius-none)`; tokenise or accept the spin.
