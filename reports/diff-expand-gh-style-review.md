# Adversarial review — diff expand GitHub-style bars (worktree diff-expand-gh-style, vs 7eaf456)

Verdict: the shared `diffExpBarHTML`/`_hunkHeader`/`.dexp*` refactor is sound. Header line math
verified correct, sprite copy safe, theme tokens present in both scopes, no leftover `.diffexp`
selectors, and both added tests were proved RED by a scoped revert (restored exactly). Two low
findings below; neither blocks ship.

## Confirmed clean (verified, not just trusted)
- **Hunk header math** (`app.js:_hunkHeader`, `ext_cr_dialogs.js:2747`): for a single anchored
  hunk the recomputed `@@ -s,n-add+del +s,n @@` equals difflib's own header. Walked insert, delete,
  replace, and full-window cases — `old_start == new_start` holds at the window top because all
  +/- sit below the anchor, so the files are identical above it. New side `+s,n` matches the line
  numbers `diffPopoutRows` actually prints (`no: i+1` / `at+ai+1`). No off-by-one.
- **Unified `renderDiff`/`parseDiffOpLines` shapes**: CR strips `@@`/`+++`/`---` (clean single
  header); classic keeps them in `renderDiff` (see Finding 2).
- **Sprite copy** (`app.js:3104,3119`): copies `<symbol>` defs only (no script/on* attrs), one
  copy, no id duplication in the new doc; `.brandsprite{position:absolute;width:0;height:0...}`
  (app.css:106) is carried into the new-tab head so the copy is hidden even if it painted.
- **Theme tokens**: `--blue/--blue-deep/--blue-line/--muted/--line` defined in `:root` (app.css:1)
  and `html.light` (app.css:2); CR override (ext_cr_dialogs.css:510-512) is token-only, no forked
  bar markup.
- **Icon sizing**: `.dexp-gut > svg, .dexp-gut > .ico` and `.dexp-gut > .ico-glyph` cover icons,
  emoji and text modes; `ICO_EMOJI`/`ICO_TEXT` both gained `unfold-up`/`unfold-down`, so no
  fallback-to-svg. `refreshIcons` (ext_cr_boot.js) re-swaps `.dexp-gut` icons on style change and
  the same `.dexp-gut > svg` rule still sizes them.
- **Classic wiring**: `diffExpandMore`/`toggleDiffAll` untouched; `_expBar` delegates to the shared
  helper; no `.diffexp` selector remains in JS/CSS/tests.
- **Red proofs**: reverting the sprite-copy assignment in `popOutEl` → `test_popout_el_copies_the_icon_sprite_into_the_new_document`
  FAILS; reverting the `.dexp-gut > svg` sizing rule → `test_bar_icon_is_size_constrained_in_every_scope`
  FAILS. Both hunks restored byte-exact; `git diff --stat` back to the original 6-file diff.

## Finding 1 — LOW (a11y): `.dexp` is a focusable button with no keyboard activation
- **Defect**: `app.js:2597` `diffExpBarHTML` emits `role=button tabindex=0`; the classic path
  (`_expBar` → `attrs="onclick=…"`) wires only mouse, and the CR path (`ext_cr_dialogs.js:2791-2794`)
  sets only `bar.onclick`. Tab reaches the bar, a screen reader calls it a button, but Enter/Space
  do nothing. The app already solves exactly this for `.card>h2` via a delegated Enter/Space
  keydown at `app.js:3312` — `.dexp` is not covered, so this is a real (if small) new gap.
- **Repro**: open classic file-diff modal with an up/down bar visible → Tab to the bar → press
  Enter → no expansion; mouse click works.
- **Fix direction**: keep `role=button tabindex=0` and the mouse handlers; add keyboard
  activation, do NOT remove the `onclick` path. Way: classic `_expBar` appends a second attr
  `onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();diffExpandMore(${idx},'${dir}')}"`;
  CR in `paintBody` set `bar.onkeydown = function(e){ if(e.key==='Enter'||e.key===' '){ e.preventDefault(); bar.onclick(); } };`
  (single shared shape, both renderers).
- **Test that goes red**: node/static assertion in `tests/test_cr_diff_expand_newtab.py`
  `TestSharedExpandBar` that `_expBar` output contains `onkeydown` (classic) — plus a CR static
  pin that `paintBody` assigns `onkeydown`. Fails against current source.

## Finding 2 — LOW (cosmetic): classic modal now shows the hunk header twice
- **Defect**: the up bar renders a recomputed `@@ -s,o +s,n @@` in `.dexp-hd`, and the diff body
  below it still renders `renderDiff(op.diff)` including difflib's own `@@` (class `dl dat`) plus the
  `--- before`/`+++ after` (`dl dh`) lines (`app.js:2616` + `renderDiff` at ~2639). Unexpanded they
  are byte-identical → visibly duplicated. CR does not have this because `parseDiffOpLines`
  (ext_cr_boot.js:531) strips those headers.
- **Repro**: classic file-diff modal for an edit whose `upStart > 0` → two `@@` lines stack (bar
  header, then the in-hunk header).
- **Fix direction**: do NOT drop the bar header (that is the GitHub-style part). Strip the raw
  `---`/`+++`/`@@` header lines from the classic body so the bar's header is the single source —
  i.e. make classic match CR. Way: in `renderDiff` (app.js ~2636-2642) `if(/^(@@|\+\+\+|---)/.test(l)) return '';`
  before the class decision, or filter `op.diff` before `renderDiff`. Must NOT touch the
  `.dat`/`.dh` classes used elsewhere or change CR/xterm paths.
- **Test that goes red**: node test in `TestDiffPopoutRows`-style harness running `renderDiff`
  (or a static assertion on `renderDiff`) that its output for a `@@`-prefixed line is empty.
  Fails against current source (current code emits `<span class="dl dat">@@…`).

## Overall clean fix list
1. (LOW, a11y) `diffExpBarHTML`/`_expBar`/CR `paintBody`: add Enter/Space keydown activating the
   same expand action — classic inline `onkeydown`, CR `bar.onkeydown = …`; add a red-green test.
2. (LOW, cosmetic) classic `renderDiff`: strip `@@`/`+++`/`---` header lines so the bar's
   `@@ -s,o +s,n @@` is the single header, matching CR; add a red-green test.
## Reconciliation (orchestrator)
| Finding | Verdict | Action |
|---|---|---|
| LOW a11y: bars not keyboard-activatable | confirmed | Enter/Space handlers in both renderers |
| LOW cosmetic: classic shows @@ twice | confirmed, fix overstated | stripping all @@ would drop multi-hunk separators; narrowed to the leading ---/+++ and first @@ at the renderOpDiff call site, renderDiff unchanged |
Missed by both: none identified.
