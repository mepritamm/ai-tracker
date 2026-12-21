# Adversarial post-implementation review — CLASSIC module + palette parity

Area: `app.css`, `app.js`, `ext_launch.*`, `ext_run.*`, `ext_vt.*`, `index.html` (+ `tokens.css`/`ui.*`/`shared.*` as the palette foundation they consume), and their tests.
Worktree: `.claude/worktrees/ui-normalise` @ `personal/main` 84cd7b3 (uncommitted).
Method: `tracker-gap` loaded; targeted `grep`/`sed -n` only (no broad `git diff`, no whole-file reads); every test module run **one process at a time**; independent headless-Chromium computed-style probe (Chrome `--headless=new --dump-dom`) over the real CSS, plus a full colour-literal sweep of every `web/*.css`, `web/*.js` and `index.html`.

## Parity verdict — match

Colour parity holds in **both directions, both modes, all palettes, and `TERM_THEME=black`**.
Independent browser probe (9 scenarios: light/dark × tracker/classic × classic/CR + term-black):
for all 20 probed semantic tokens (page/raised/top surfaces, text primary/muted, line default/subtle,
accent/strong, six state colours, state-wait, scrim, shadow, surface-inverse) `getComputedStyle()` on
`html`, a classic-region element (`.side`) and a `.tracker-next` CR element resolve **identical values —
0 mismatches** in every scenario. `--surface-page` = `#DFEAEC`/`#24211C` (tracker) and `#f4efe3`/`#0c0f15`
(classic, opt-in) with both views equal; `--accent` = `#3B5747`/`#8FB187` (tracker, both views equal) and
`#2f6bd8`/`#4c8dff` (classic, both views equal). The `[data-palette="classic"]` opt-in is genuinely global:
it never selects on `data-view`, so classic and CR move together (PP4 correct).

| Concept × mode × palette | verdict |
|---|---|
| token layer (20 tokens) light/dark × tracker/classic × classic/CR/term-black | **match** |
| classic alias names / `--st-*` / `-rgb` triples | **absent** (deleted per X1; no reader left — grep clean) |
| `data-view` / `data-region` colour selectors | **none** (0 violations) |
| colour literals in `web/*.css` outside `tokens.css` (hex/rgb/hsl/named) | **none** |
| colour literals in `web/*.js` | **none** (one false-positive `#411` in a comment) |
| `var(--x, <colour>)` with undefined `--x` (undefined-fallback) | **none** |
| private custom-property palettes with a colour literal outside `tokens.css` | **none** (only `var(--token)` aliases: `--dot-color`, `--brand-*`, `--crd-shimmer`, `--dexp-*`, …) |
| `index.html` colour literals | `#24211C` theme-color only (the one named waiver, equals dark `--surface-page` ✓) + favicon `data:` SVG (see Finding 3) |

The gate is green and **`tests/test_ui_theme.py::PaletteParityTest` is real**: 8 sub-tests
(`test_classic_and_cr_resolve_same_palette`, `test_force_dark_scope_resolves_dark`,
`test_no_view_scoped_colour`, `test_semantic_keysets_equal`, `test_no_private_palette_outside_tokens`,
`test_no_undefined_colour_fallback`, `test_js_and_html_colour_literals_ratchet`,
`test_default_palette_is_control_room`) with `PALETTE_WAIVERS = {}` (zero waivers). `unittest` modules run
one per process — all 24 pass (list below).

## Findings

### F1 — minor — legacy "own-overlay Escape" listeners close from under any stacked modal
**(1) defect:** `ext_launch.js:184-188` and `ext_vt.js:2312-2316` each register a document-level `keydown`
listener that calls `closePicker()` / `closeVT()` whenever the overlay's own `style.display === "flex"`.
This guard is "is my overlay open", **not** "is my overlay the front layer". `UI.modals` already owns a
stacked Escape router (`ui.js:601-612`: close `modalTop()` only). If any modal/overlay ever stacks above
the picker or the terminal overlay, one Escape fires **both** — the legacy listener closes the overlay from
underneath while the router also closes the top layer.
**(2) repro** (view × mode × input → actual vs expected): open the New-session/terminal picker (or CR
terminal overlay); open any second modal over it (`UI.modals.open(…)`); press Escape → **both** the top modal
*and* the underlying overlay close, where the router contract promises "Escape closes only the front layer".
Concrete-ish reachability today is low: `ExtVT.confirmRecreate`/`ExtModels.confirmRecreate` fall back to
native `window.confirm` (the browser owns that Escape; the page listeners never see it), so nothing in the
current flow actually stacks over these two — the defect is latent, not user-visible yet.
**(3) fix direction:** do **not** change the terminal-focus `stopPropagation` path (`ext_vt.js:1336-1339`),
the legacy no-`UI`-shell path, or the `display:none` lifecycle — those are correct and load-bearing. Only
make the two listeners stack-aware: when `window.UI && UI.modals` is present, either delete these duplicate
listeners (the router already closes the front layer and its `onClose` resets `pkLayer`/tightens `overlay`),
or guard each with "and I'm the front layer" (`UI.modals.front()`). Keep the current code only for shells
that load the file without `ui.js`.
**(4) the way:** in `ext_launch.js` `buildPicker()`, replace the unconditional
`document.addEventListener("keydown", …)` (lines 184-188) with `if (window.UI && UI.modals) return;` before
registering (the adopted path is fully owned by the router — `pkLayer.close()` already runs on router Escape);
same one-line pattern at `ext_vt.js:2312` (`if (!window.UI || !UI.modals) return;` before the listener).
**(5) test that proves it (red before):** `tests/test_cr_modal_stack.py` already mounts the router
module; add a case that opens the picker (`ExtLaunch`-style overlay) via `UI.modals.open({adopt})`, pushes a
second `UI.modals.open({title})`, dispatches `keydown Escape`, and asserts the picker overlay is **still**
`display:flex` (only the top closed) — red today (the legacy listener closes it), green after the guard. A
mirror case for the `ext_vt` overlay if its module test harness allows.

### F2 — minor (observation, no change unless asked) — the launch/run "recreate" checks are pure `window.confirm`
Not a parity defect: `pickDirectory` (`ext_launch.js:347-357`), `ExtVT.confirmRecreate`
(`ext_vt.js:3197-3222`) and `ExtModels.confirmRecreate` (`ext_models.js:148-166`) confirm via native
`window.confirm`. Fine functionally, but note they are the reason F1 is currently latent. No change; keep.

### F3 — minor (observation) — favicon `data:` SVG carries classic-only hexes that avoid every sweep
`index.html:5` inlines a favicon as a `data:image/svg+xml` whose colours are **URL-encoded** (`%23f5b443`,
`%2329d398`, `%2311161f`), so `test_js_and_html_colour_literals_ratchet`'s plain-text scan of `index.html`
cannot see them. `#f5b443` (amber) does not equal the CR `--text-thinking`/`--state-awaiting` (`#D9B855`/
`#E5CB79`/`#E58F3C`). If the ask is read to include the favicon, it is the one surviving classic-only colour;
if the favicon is treated as fixed brand art (it cannot read CSS tokens anyway unless re-authored as an
inlined SVG that uses `currentColor` or a `<style>`), mark it exempt in the ratchet with a named waiver.
**Direction:** leave the favicon alone unless the user explicitly wants it re-tokenized; if so, convert the
stroke/glow greens/ambers to the token values once (there is no live trigger). **Test:** add the favicon to
the ratchet waiver dict with a comment, or assert `%23`-encoded hexes in `index.html` are absent outside the
favicon `href`.

## Clean fix list

1. **F1** — make `ext_launch.js:184-188` and `ext_vt.js:2312-2316` stack-aware (skip registration when
   `window.UI && UI.modals`; the router already closes them). Two one-line guards + two stack cases in
   `test_cr_modal_stack.py`. Nothing else changes.
2. F2, F3 — **no code change**; document in the PR that "recreate" flow is native-confirm, and that the
   favicon is the lone non-tokenized colour (intentional, add a ratchet waiver comment if desired).

## Test results (one module per process — all pass)

test_ui_theme · test_ui_modules · test_ui_primitives · test_ui_widgets · test_ui_nav ·
test_classic_markdown_and_links · test_classic_reduced_motion · test_state_color_parity_app ·
test_state_colors · test_term_theme · test_term_vt_client · test_term_launch · test_term_split_menu ·
test_tsplit_shared · test_view_parity · test_session_isolation · test_integration · test_cr_modal_stack ·
test_cr_dialog_theme_and_close_label · test_cr_msgmodal_light_theme_bridge · test_cr_readonly_ui ·
test_cr_dialogs_markdownfork_and_scrim · test_cr_diff_expand_newtab · test_uistate.

## Processes stopped (only the PIDs this review started)

http.server (probe static server, port 8891) PID **47077**; headless Chrome PIDs **47087** and the two
follow-on `--user-data-dir` under this session's scratchpad (mini_vc / mini_vcr runs) — all confirmed gone
(`ps` re-check: server dead, no scratchpad headless Chrome remains). The user's own dashboard (8787) and
service (8790) were never touched and nothing was `pkill`ed.
