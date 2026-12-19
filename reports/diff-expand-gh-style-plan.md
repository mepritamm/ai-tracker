# Plan — GitHub-style expand bars (classic + Control Room), and the giant CR arrow

Worktree `.claude/worktrees/diff-expand-gh-style`, branch `fix/diff-expand-gh-style`, base `7eaf456`.
Shaped by `tracker-gap` (one seam, every path inherits it, a test that goes red) and
`.claude/rules/conventions.md` (stdlib only, no new asset, edit `aitracker/web/*` not `dist/`, restart
to see web changes — this is a **UI change: `make serve` restart required**).

## The user's reports (verbatim)

1. "try to have the up and down arrow in that shape of the git commit instead of the current one."
   (GitHub PR view: a full-width row the height of one code line, a blue-tinted cell in the
   line-number gutter with a compact "unfold" icon — dotted line over an up-arrow above the first
   hunk, dotted line under a down-arrow below the last — and the hunk header
   `@@ -43,6 +43,8 @@ …` in the code column, tinted bar background.)
2. Control Room pop-out (dark): the up arrow renders as a GIANT arrow filling the diff body (~700px).

## Root cause of the giant arrow

- `aitracker/web/ext_cr_dialogs.js:2791` builds the bar with `icon(r.bar === 'up' ? 'arrow-up' : 'arrow-down')`
  (no `cls`). `icon()` (`ext_cr_dialogs.js:84-96`) delegates to `_ctx.icon` =
  `ext_cr_boot.js:58-68`, which **deliberately** emits a bare
  `<svg viewBox="0 0 24 24" aria-hidden focusable="false"><use href="#i-arrow-up"/></svg>` — no
  class, no width/height ("every call site's layout was tuned against that").
- The only CSS for the bar, `ext_cr_dialogs.css:510` `.cr .cr-context-bar { padding; background; color; cursor }`,
  has **no svg size rule**. An inline `<svg>` with only a `viewBox` is sized as a replaced element to
  the containing block's width at the viewBox's 1:1 ratio → it fills the 700px-wide `.cr-popout-body`.
- Classic is fine only because app.js's `ico()` (`app.js:96`, via `_icoHTML` `app.js:91-95`) adds
  `class="ico"`, sized by `app.css:107` `.ico{width:calc(1em * var(--ico-scale));height:…}`.
  So the two renderers draw the same bar through two different icon helpers and two CSS rules —
  the fork is the bug.

## Change (one shared definition, both renderers call it)

### 1. Two new sprite icons — `aitracker/web/index.html` sprite + `app.js` glyph maps
- Add `<symbol id=i-unfold-up viewBox="0 0 24 24" …>` and `<symbol id=i-unfold-down …>` inside the
  existing `<svg class=brandsprite>` block (same `fill='none' stroke='currentColor' stroke-width='1.8'
  stroke-linecap='round'` attrs as siblings). Shape (octicon fold-up/fold-down style): a dotted
  horizontal line (`stroke-dasharray='2 3'`, e.g. `M3 19h18` for up / `M3 5h18` for down) and an
  arrow (`M12 15V5M8 9l4-4 4 4` for up; mirrored `M12 9v10M8 15l4 4 4-4` for down).
- Add `"unfold-up"`/`"unfold-down"` to **both** `ICO_EMOJI` and `ICO_TEXT` (`app.js:84-85`) —
  `tests/test_icons.py::test_both_maps_cover_every_sprite_icon_and_nothing_else` requires it.
  Text: `"⤒"`/`"⤓"`; emoji: `"🔼"`/`"🔽"`.

### 2. Shared pure helpers — `aitracker/web/app.js`, next to `_ctxWindow` (~line 2586)
app.js is concatenated ahead of every `ext_cr_*.js` (page.py `build_page`), and CR already calls
`_afterLines` / `_anchorIdx` / `_ctxWindow` from it — same seam.

```js
// GitHub-style hunk header for the VISIBLE window around an anchored edit.
// New side is exact (anchored in the current file); old side = same start, length
// adjusted by the edit's +/- counts. Returns "" when nothing to say.
function _hunkHeader(diff, w){
  let add=0, del=0;
  (diff||"").split("\n").forEach(l=>{ if(/^(\+\+\+|---)/.test(l)) return;
    if(l[0]==="+") add++; else if(l[0]==="-") del++; });
  const n=w.downEnd-w.upStart, s=w.upStart+1;
  return `@@ -${s},${n-add+del} +${s},${n} @@`;
}
// ONE markup for the expand row, both renderers. dir 'up'|'down'; hd shown in the
// code column (up bar only, GitHub puts nothing on the bottom expander); attrs is an
// optional raw attribute string the caller owns (classic's inline onclick).
function diffExpBarHTML(dir, n, hd, attrs){
  const t=`${n} more line${n===1?'':'s'} ${dir==='up'?'above':'below'} — click for 20`;
  return `<div class="dexp" data-dir="${dir}" role=button tabindex=0 title="${esc(t)}" aria-label="${esc(t)}"${attrs?' '+attrs:''}>`+
         `<span class=dexp-gut>${ico(dir==='up'?'unfold-up':'unfold-down')}</span>`+
         `<span class=dexp-hd>${esc(hd||'')}</span></div>`;
}
```
Keep braces out of string/regex literals the CR test brace-matcher scans (see note at
`ext_cr_dialogs.js:2736-2739`) — the helpers above already avoid `{`/`}` inside literals except
template `${}`; if the extractor chokes, switch the two template strings to concatenation.

### 3. Classic — `app.js` `_expBar` (2582-2585) and `renderOpDiff` (2590-2598)
- `_expBar(idx,dir,n,hd)` → `return diffExpBarHTML(dir,n,hd,`onclick="diffExpandMore(${idx},'${dir}')"`);`
- `renderOpDiff`: compute `const hd=_hunkHeader(op.diff,w);` and pass `hd` to the **up** bar only
  (`_expBar(idx,'up',upStart,hd)`); down bar gets `""`. Click behaviour (`diffExpandMore` +=20,
  `toggleDiffAll`) untouched.

### 4. Control Room — `ext_cr_dialogs.js` `diffPopoutRows` (2740-2763) + `renderDiffPopout` paintBody (2788-2795)
- `diffPopoutRows`: up bar row becomes `{ bar: 'up', n: w.upStart, hd: _hunkHeader(payload.diff || '', w) }`;
  down row unchanged (`hd` omitted).
- paintBody bar branch: replace the `h('div', { class: 'cr-context-bar' …}, [icon(...), …])` with
  ```js
  var tmp = document.createElement('div');
  tmp.innerHTML = diffExpBarHTML(r.bar, r.n, r.hd || '');
  var bar = tmp.firstElementChild;
  bar.onclick = function () { st[r.bar] += 20; paintBody(); };
  body.appendChild(bar);
  ```
  The `icon()` call and the `cr-context-bar` class go away. Expand all / Collapse untouched.

### 5. CSS — ONE rule set in `aitracker/web/app.css` (replacing `.diffexp` at 557-558), themed by tokens
```css
.dexp{display:flex;align-items:stretch;min-height:1.5em;cursor:pointer;user-select:none;
  background:var(--dexp-bg,var(--blue-deep));color:var(--dexp-fg,var(--muted));
  border-top:1px solid var(--dexp-line,var(--line));border-bottom:1px solid var(--dexp-line,var(--line))}
.dexp-gut{flex:none;width:var(--dexp-gut-w,40px);display:flex;align-items:center;justify-content:center;
  background:var(--dexp-gut-bg,var(--blue-line));color:var(--dexp-ico,var(--blue))}
.dexp-gut > svg,.dexp-gut > .ico{width:calc(16px * var(--ico-scale));height:calc(16px * var(--ico-scale))}
.dexp-gut > .ico-glyph{width:auto;height:auto;font-size:calc(13px * var(--ico-scale))}
.dexp-hd{flex:1;padding:0 12px;white-space:pre;overflow:hidden;text-overflow:ellipsis;align-self:center}
.dexp:hover .dexp-gut,.dexp:focus-visible .dexp-gut{background:var(--dexp-ico,var(--blue));color:var(--dexp-ico-on,#fff)}
```
- The `> svg` selector sizes the icon **whatever helper drew it** (incl. CR's `refreshIcons()`
  `ext_cr_boot.js:75-86`, which re-swaps sprite `<svg>`s to boot's class-less form on an
  `iconstylechange`) — this is the real fix for #2, not just the helper switch. It uses
  `var(--ico-scale)` so `test_no_icon_svg_rule_hardcodes_a_px_width_without_ico_scale` stays green.
- Classic light/dark come from the existing `:root`/`html.light` tokens (`--blue-deep`, `--blue-line`,
  `--blue`, `--muted`, `--line`) — no new colour.
- CR (`ext_cr_dialogs.css:510`, replace the `.cr .cr-context-bar` rule) **only sets tokens**, so the
  definition isn't forked; CR's own `.tracker-next` / `.tracker-next.is-dark` tokens make it follow
  CR's theme (which is independent of `html.light`):
  ```css
  .cr .cr-popout-body { --dexp-bg: var(--surface-provenance); --dexp-fg: var(--text-secondary);
    --dexp-line: var(--line-subtle); --dexp-gut-bg: var(--fill-row-hover); --dexp-ico: var(--line-focus);
    --dexp-ico-on: var(--surface-provenance); --dexp-gut-w: 68px; }
  ```
  `68px` = `.cr-diffline-no` 54px + `.cr-diffline-prefix` 14px (`ext_cr_dialogs.css:512-513`), so the
  icon cell sits in the line-number gutter and the header aligns with code text, as on GitHub.

## Tests (each must go RED on base 7eaf456; prove by reverting the fix)

Extend `tests/test_cr_diff_expand_newtab.py`:
1. `TestDiffPopoutStaticWiring.test_both_renderers_use_shared_bar_helper` — `_extract_function(bundle,
   "renderDiffPopout")` contains `diffExpBarHTML(` and not `cr-context-bar` / `icon(r.bar`; and
   `_extract_function(bundle, "_expBar")` contains `diffExpBarHTML(`. RED today (neither calls it).
2. `test_bar_icon_is_size_constrained_in_every_scope` — parse the assembled page's CSS (or `app.css`)
   for a rule whose selector contains `.dexp-gut > svg` with `width:` and `height:` both containing
   `var(--ico-scale)`; and assert `ext_cr_dialogs.css` has no `cr-context-bar` rule left. RED today.
3. Node `test_exp_bar_markup_github_shape` — extract `esc`, `_icoEsc`, `_icoHTML`, `ico`, `ICO_EMOJI`,
   `ICO_TEXT`, `_icoStyle` and `diffExpBarHTML` (use `_extract_const`/`_extract_function`; if the
   `let _icoStyle` isn't extractable, stub `global.ico = n => '<svg class="ico"><use href="#i-'+n+'"/></svg>'`).
   Assert up-bar HTML has `class="dexp"`, `class=dexp-gut`, `#i-unfold-up`, the escaped header text in
   `dexp-hd`, `title` "3 more lines above"; down-bar has `#i-unfold-down` and an empty `dexp-hd`.
4. Update `_node_diff_rows` (line 101) to also extract `_hunkHeader`, and update
   `test_rows_anchored_show_up_and_down_bars` expectation: up row gains `hd` = the computed
   `@@ -s,o +s,n @@` for the fixture (this is an intended change to an existing assertion).
5. `tests/test_icons.py` needs no edit — its sprite/map/ref tests cover the two new icons
   automatically (they go red if either map or the sprite misses one).

Gate: `unset TRACKER_AUTH OR_KEY_CMD; make check` → `selfcheck ok`. Then `make serve` (restart) and
eyeball both the classic file modal and the CR `diff: <path>` pop-out in light and dark, plus the
`text` / `emoji` icon styles (Config) — the bar must stay one line tall.

## Risky spot + fallback

- **New tab:** `popOutEl` (`app.js:~3082`) copies `<style>` tags but not the `brandsprite`, so the
  `<use href="#i-unfold-up">` icon is blank in a popped-out tab (true of every sprite icon there
  today), and the bar's click does nothing there. Fallback: in `popOutEl`, prepend
  `document.querySelector('svg.brandsprite')?.outerHTML` to the new tab body (one line) — or leave it
  (an inert tinted header row is acceptable in a static copy). Recommend the one-line sprite copy.
- **Brace-matching extractor** in the CR test harness: if `diffExpBarHTML` / `_hunkHeader` template
  literals trip `_extract_function`, rewrite them with `+` concatenation.
- `_hunkHeader`'s old-side numbers assume nothing above the edit changed since it was recorded; the
  new side is exact. Acceptable — matches what the bar is anchored on.

## Decision you may want to overrule

- **Hunk header text:** plan shows GitHub's full `@@ -s,o +s,n @@` (old side derived, approximate if
  the file changed above the edit since). Alternative: new-side only `@@ +s,n @@` (always exact), or
  keep the old "N more lines above" text in the code column. The count moves to the bar's tooltip
  either way.

## Implementation

Implemented in worktree `.claude/worktrees/diff-expand-gh-style` on `fix/diff-expand-gh-style`.
This is a **UI change**: the page is baked at startup, so `make serve` restart is required to see it.
No commit made (per the implementer brief).

### Files changed

- `aitracker/web/index.html:65-66` — new `i-unfold-up` / `i-unfold-down` sprite symbols
  (dotted line + arrow, same stroke attrs as siblings).
- `aitracker/web/app.js:84-85` — `unfold-up` / `unfold-down` added to both `ICO_EMOJI` and
  `ICO_TEXT`; `app.js:2585-2600` — shared `_hunkHeader()` + `diffExpBarHTML()`;
  `app.js:2601-2602` — classic `_expBar()` now delegates to the shared helper;
  `app.js:2614-2618` — `renderOpDiff()` passes the full `@@ -s,o +s,n @@` header to the up bar
  only; `app.js:3104,3119` — `popOutEl()` copies `svg.brandsprite` into the New-tab document so
  `<use href="#i-unfold-*">` resolves there (risky-spot fallback).
- `aitracker/web/ext_cr_dialogs.js:2747` — CR up row carries `hd`; `ext_cr_dialogs.js:2790-2795` —
  CR paints the shared `diffExpBarHTML()` node and wires its click, replacing the old
  `cr-context-bar` / `icon(r.bar …)` markup.
- `aitracker/web/app.css:557-565` — one `.dexp` rule set replacing `.diffexp`; gutter icon sized
  by `calc(16px * var(--ico-scale))` (also catches CR's class-less refreshed SVGs), bar is
  `min-height:1.5em` with no vertical padding so it stays one code-line tall.
- `aitracker/web/ext_cr_dialogs.css:510-512` — CR only supplies `--dexp-*` tokens (including the
  68px gutter = 54px line number + 14px prefix); the `.cr-context-bar` rule is gone.
- `tests/test_cr_diff_expand_newtab.py:106,136,187,290,298-365` — extraction of `_hunkHeader`,
  updated anchored/trailing-newline row expectations, sprite-copy coverage, shared-markup Node
  test, shared-renderer static test, and icon-size CSS test.

### Verification

`unset TRACKER_AUTH OR_KEY_CMD; python -m unittest tests.test_cr_diff_expand_newtab tests.test_icons`
from the worktree → **24 tests, OK** (14 pop-out/shared-bar tests + 10 icon tests).

Each new/changed assertion was proved RED by a scoped Edit that reverted the relevant fix, then
restored:

- Hunk-header row expectations (`test_rows_anchored_show_up_and_down_bars`,
  `test_rows_trailing_newline_no_phantom_row`): removed `hd` from `diffPopoutRows` → both failed
  with `{'bar':'up','n':…}` vs the expected `hd`; restored.
- `test_exp_bar_markup_github_shape`: replaced `diffExpBarHTML` body with the old `.diffexp`
  markup → failed (`class="dexp"` absent); restored.
- `test_both_renderers_use_shared_bar_helper`: restored the old CR `cr-context-bar` /
  `icon(r.bar …)` branch → failed (`diffExpBarHTML(` absent); restored.
- `test_bar_icon_is_size_constrained_in_every_scope`: changed the gutter rule to `16px` without
  `var(--ico-scale)` → failed; restored.
- `test_popout_el_copies_the_icon_sprite_into_the_new_document`: removed `${sprite}` from the
  New-tab body → failed; restored.
- `tests.test_icons` (existing): removed the two new map entries → failed with
  `['unfold-down', 'unfold-up']` missing from `ICO_EMOJI`; restored.

### Notes / deviations

- The plan named only the anchored-row expectation; `test_rows_trailing_newline_no_phantom_row`
  also asserted the at-rest up bar, so its expected `hd` was updated too (same intended change).
- Added one extra test for the New-tab sprite fallback, since the brief made it a settled decision.
- Light/dark check was by reading the tokens used: classic resolves `--blue-deep` / `--blue-line`
  / `--blue` / `--muted` / `--line` from `app.css:1-2`; CR resolves `--surface-provenance`,
  `--text-secondary`, `--line-subtle`, `--fill-row-hover`, `--line-focus` from the
  `.tracker-next` / `.tracker-next.is-dark` blocks in `ext_cr.css`. No new colour literals.
- Per the brief, the full `make check` gate and a browser eyeball were not run; the targeted
  suites above are the verification.
