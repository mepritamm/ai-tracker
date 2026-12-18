# Plan — diff pop-out: restore up/down context expansion, and make "New tab" honour Rendered

Worktree `.claude/worktrees/diff-expand-newtab-md`, branch `fix/diff-expand-newtab-md`, base `2c6bb6a`.
Shaped by `tracker-gap` (one seam, every path, a test that goes red) and `.claude/rules/conventions.md`
(stdlib only, no new asset, server owns policy, restart to see web changes).

## The user's report (verbatim)

> "for the files in the tracker-app you will find the up and down arrow where we could essentially find
> the lines above the diff can be selected , the same is missng entirely, 2. the markdown rendered file
> when opened in a new tab it opens without the markdown rendered."

## Which dialog this is

The dialog with the title `diff: <path>`, a `+N −M` header, a `Diff | Rendered` segmented toggle,
`Expand all` and `New tab` is the **Control Room** pop-out, not the classic modal:

- `ext_cr_detail.js:2065` opens `ctx.dialog("file-diff", {sessionId, path})`.
- `ext_cr_dialogs.js:3547` `renderDrillPopout('diff')` draws the loading chrome titled
  `DRILL_TITLE[kind] + ': ' + idVal` (= `diff: <path>`) and emits `cr:drill-request`.
- `ext_cr_boot.js:543` answers it: fetches `/api/diff`, re-opens the dialog with content.
- `ext_cr_dialogs.js:2735` `renderDiffPopout(payload)` draws toolbar + body (the update path at
  ~3574 moves the rebuilt body into the original chrome, so the header keeps `diff: <path>`).

The classic modal (`index.html:234` `#diffmodal`, `app.js:2516` `openDiff`) still has both features.
Both bugs are a **Control-Room-vs-classic parity gap**, not a server gap.

## Root causes

### Bug 1 — the up/down arrows were never wired in Control Room (a parity gap, not a later deletion)

- Classic got GitHub-style context expansion in **9da4713** ("File diffs: context expansion +
  expand-all", 2026-07-15): `openDiff` also fetches `/api/file` (`app.js:2529-2531`), and
  `renderOpDiff` (`app.js:2586`) anchors the edit's after-text in the real file with `_afterLines`
  (`app.js:2566`) + `_anchorIdx` (`app.js:2573`, refuses an ambiguous match) and draws
  `_expBar` up/down bars (`app.js:2582`, `ico('arrow-up'|'arrow-down')`), +20 lines per click
  (`diffExpandMore`, `app.js:2596`); `toggleDiffAll` does Expand all / Collapse.
- Control Room arrived in **9122c54** ("control room: an opt-in second dashboard", 2026-08-29).
  `renderDiffPopout` has the bar markup (`ext_cr_dialogs.js:2755-2761`, `.cr-context-bar`, styled in
  `ext_cr_dialogs.css:510`) but it is driven by payload hooks (`aboveCount`, `belowCount`,
  `onExpandAbove`, `onExpandBelow`, `onExpandAll`) that **no caller has ever supplied**:
  `ext_cr_boot.js:572-575` hard-codes `expandAboveLabel: false, belowCount: 0`, never fetches the
  file, and passes no callbacks. So both bars are suppressed and `Expand all` is a dead button.
  `git log -S expandAboveLabel` and `git log -S cr:drill-request` show only 9122c54 — it never worked.
- Secondary symptom of the same gap: hunk line numbers are `1..n` within the snippet
  (`parseDiffOpLines`, `ext_cr_boot.js:528`), not file line numbers.

### Bug 2 — "New tab" ignores Rendered mode

- `ext_cr_dialogs.js:2791-2795`: with no `payload.onNewTab` (no caller sets one), it opens a blank
  window and writes `document.body.textContent = payload.text || lines.map(l => l.text).join('\n')`
  in monospace — always the raw diff text, whatever `viewMode` is. The local `viewMode`
  (`ext_cr_dialogs.js:2751`) is never consulted.
- Classic does it right: its New tab calls `popOut('diffname','diffbody')` (`app.js:3078`), which
  copies the page's inlined `<style>` and the modal body's **rendered** `innerHTML` into the new tab.
- Related (fixed by the same change, see Decision 1): Control Room's Rendered view runs `mdBlock`
  over the **hunk lines including deleted ones** (`ext_cr_dialogs.js:2771`), not over the file.
  Classic renders the whole file (`renderMdView`, `app.js:~2600`, falling back to
  `reconstructAfter`, `app.js:2607`).

## The seam

No server change. `/api/diff` (`server.py:612`) and `/api/file` (`server.py:620`) already serve every
provider's data; Claude and Auggie both reach the pop-out through the same `cr:drill-request` →
`/api/diff` path, so a client fix covers both. Anchoring a recorded snippet in the file is presentation
the classic modal already does client-side; the fix **reuses those exact functions** (app.js is
concatenated ahead of every `ext_cr_*.js` into one `<script>`, `page.py:21` — the same
reachable-global pattern `renderDiffPopout` already uses for `mdBlock`). Nothing is re-derived and
nothing is forked: one windowing helper, one pop-out-to-tab helper, used by both dialogs.
No new dependency, no vendored asset.

## Changes (exact)

### 1. `aitracker/web/app.js` — two shared helpers (tiny refactors, classic behaviour unchanged)

a. **`_ctxWindow(at,len,fileLen,st)`** — new, placed just above `renderOpDiff` (`app.js:2586`):
```js
function _ctxWindow(at,len,fileLen,st){
  const end=at+len;
  return {upStart:Math.max(0,at-st.up), end:end, downEnd:Math.min(fileLen,end+st.down)};
}
```
`renderOpDiff` (`app.js:2589-2590`) replaces its inline `upStart/downEnd/end` arithmetic with
`const w=_ctxWindow(at,after.length,fileLines.length,st)` and reads `w.upStart/w.end/w.downEnd`.
Output identical.

b. **`popOutEl(title,el)`** — the body of `popOut` (`app.js:3078`) moved into a function that takes
the title string and the element; `popOut(titleId,bodyId)` becomes a 3-line wrapper that resolves the
ids and calls it. One addition: if `el.closest(".tracker-next")` finds a scope root (Control Room's
`#nextRoot`, `index.html:231`, class `tracker-next cr` + JS-toggled `is-dark`), the copied body is
wrapped in `<div class="<that root's className>">…</div>`, because every CR rule is scoped
(`.cr .cr-rendered-md`, `ext_cr_dialogs.css:532`; tokens on `.tracker-next`, `ext_cr.css:38/319`).
Only `className` is copied — never the `hidden` attribute. Escape `"` in the class string. Classic
bodies have no such ancestor, so classic output is byte-identical.

### 2. `aitracker/web/ext_cr_boot.js` — feed the pop-out the file (drill handler, `:543-586`)

In the `kind === 'diff'` branch (`:566-575`), after `/api/diff` resolves, fetch
`'/api/file?path=' + encodeURIComponent(d.file || arg)` through `sessJSON` exactly like classic
`openDiff` (`app.js:2529`): `STALE` → return; any error / `r.error` / tunnel 403 → `fileText = null`.
Then call `dialog(name, {...})` with:
- `path, lines, additions, deletions, sessionId` — unchanged;
- **new** `diff: lastOp ? lastOp.diff : ''` (raw op text, for anchoring with the shared `_afterLines`);
- **new** `fileText: <string|null>`;
- **delete** `expandAboveLabel: false, belowCount: 0`.

The file fetch never blocks the diff: if it throws, open with `fileText: null`.

### 3. `aitracker/web/ext_cr_dialogs.js` — expansion state lives in the pop-out

a. **New pure function `diffPopoutRows(payload, st)`** (module scope, next to `diffLineRow`
`:2724`). No DOM, so Node can run it. Keep `{`/`}` out of its string and regex literals (the
tests brace-match it out of the bundle).
- `fileLines = payload.fileText != null ? payload.fileText.split('\n') : []`
- `after = _afterLines({diff: payload.diff || ''})`, `at = _anchorIdx(after, fileLines)`
- `at < 0` (no file, or unique anchor not found) → return `{anchored:false, rows: payload.lines}`
  (today's output, unchanged).
- else `w = _ctxWindow(at, after.length, fileLines.length, st)` and return
  `{anchored:true, total:fileLines.length, rows:[ (w.upStart>0 ? {bar:'up', n:w.upStart} : nothing),
  context rows fileLines[w.upStart..at) as {type:null, no:i+1, text},
  payload.lines renumbered (non-del rows get at+1, at+2, …; del rows get no:null),
  context rows fileLines[w.end..w.downEnd) numbered,
  (w.downEnd<total ? {bar:'down', n:total-w.downEnd} : nothing) ]}`.

b. **`renderDiffPopout`** (`:2735`):
- add `var st = {up:0, down:0};` beside `viewMode` (`:2751`).
- `paintBody`'s `mode==='diff' && viewMode==='diff'` branch (`:2754-2762`): replace the
  `expandAboveLabel/aboveCount/belowCount` block with a loop over `diffPopoutRows(payload, st).rows`:
  a `{bar}` row becomes the existing `.cr-context-bar` element (`icon('arrow-up'|'arrow-down')`,
  text `' ' + n + ' more line(s) above|below'`, the classic wording) whose onclick does
  `st[bar] += 20; paintBody();`; any other row goes through `diffLineRow`.
- Rendered branch (`:2763-2773`): render `payload.fileText` when it is a non-empty string, else
  `reconstructAfter([{diff: payload.diff || ''}])` (`app.js:2607`, after-lines only — no deleted
  lines), else today's `lines` join (output-only payloads). See Decision 1.
- `Expand all` button (`:2790`): only appended when `mode === 'diff'` (it is a dead button in
  output/text mode today). Its onclick toggles: when collapsed set `st.up = st.down = total` and
  relabel `Collapse`; when expanded reset to `0/0` and relabel `Expand all`; then `paintBody()`.
  If `diffPopoutRows` reports `anchored:false`, render it `disabled` with
  `title="the edit could not be located in the current file"`. Keep the `payload.onExpandAll`
  escape hatch for the generic `diff` dialog (`:4049`) only if a caller exists — none does; drop it.
- `New tab` (`:2791-2795`): keep `payload.onNewTab` first; otherwise
  `popOutEl(title, body)` — the body element already holds whatever is on screen (rendered markdown
  in Rendered mode, the expanded diff in Diff mode). Remove the `textContent` writer here.
  (`renderRunOutput`'s own New tab at `:2857` is a live stream buffer — out of scope, untouched.)

### 4. No change

`server.py`, `registry.py`, providers, CSS (`.cr-context-bar` already styled; it gains
`cursor:pointer` already), `index.html`, `dist/tracker.py`.

## Sequencing

1. `app.js` helpers (`_ctxWindow`, `popOutEl`) + classic call sites — first, because both CR edits
   call them; `make check` must stay green here on its own (pure refactor).
2. `ext_cr_dialogs.js` `diffPopoutRows` + `renderDiffPopout` edits.
3. `ext_cr_boot.js` drill handler (feeds `diff` + `fileText`; without step 2 the extra fields are
   inert, so this order never ships a half-state).
4. Tests (below), each proved red by reverting its fix hunk with a scoped Edit (never `git stash`),
   then green.
5. `make check` (prefix `unset TRACKER_AUTH OR_KEY_CMD;`, Bash timeout > 6 min), `/branch-sync`,
   re-green, commit, push `fix/diff-expand-newtab-md` to `personal`.
6. Restart (`make serve`) — web change, page is baked at startup — and verify by hand (below).

## Tests — new file `tests/test_cr_diff_expand_newtab.py`

Idiom: `tests/test_cr_dialogs_markdownfork_and_scrim.py` — build the real page with
`page.build_page()`, brace-extract functions from the bundle, run them under Node
(`skipUnless(shutil.which("node"))`), plus static assertions on the shipped source.

| Test | What it asserts | Red before the fix because |
|---|---|---|
| `test_rows_anchored_show_up_and_down_bars` | Node: `_afterLines`,`_anchorIdx`,`_ctxWindow`,`diffPopoutRows` from the bundle; fileText `"a\nb\nc\nX\nd\ne"`, diff `"-old\n+X"`, `st={up:0,down:0}` → rows = `[{bar:'up',n:3}, del(no:null), add X(no:4), {bar:'down',n:2}]` | `diffPopoutRows`/`_ctxWindow` absent → extractor raises |
| `test_rows_expanded_number_by_file_line` | same input, `st={up:20,down:20}` → context `a,b,c` numbered 1–3, `X` 4, `d,e` 5–6, no bars | same |
| `test_rows_unanchored_fall_back_to_snippet` | `X` twice in the file (ambiguous), and `fileText:null` → `anchored:false`, rows === `payload.lines`, no bar rows | same |
| `test_ctx_window_matches_classic` | `_ctxWindow(5,2,10,{up:3,down:1})` → `{upStart:2,end:7,downEnd:8}`; and `renderOpDiff`'s source calls `_ctxWindow(` | helper absent |
| `test_drill_handler_feeds_file_and_diff` | static, the `cr:drill-request` handler text in `ext_cr_boot.js`: contains `/api/file?path=`, passes `fileText` and `diff:`; does **not** contain `expandAboveLabel: false` | today's handler hard-codes it, no file fetch |
| `test_popout_el_copies_rendered_html_with_cr_scope` | Node: `popOutEl` + `esc` from the bundle, fake `window.open` returning a doc whose `write()` captures text, fake `document.querySelectorAll` returning one `<style>` stub, element stub `{className:'cr-popout-body', innerHTML:'<h1 class="mdh">T</h1><strong>b</strong>', closest:()=>({className:'tracker-next cr is-dark'})}` → written HTML contains the innerHTML verbatim and `class="tracker-next cr is-dark"`; with `closest:()=>null` no wrapper | `popOutEl` absent |
| `test_cr_new_tab_uses_popout_el_not_textcontent` | static, `renderDiffPopout` extracted from the bundle: calls `popOutEl(`; contains no `document.body.textContent` | today it writes `textContent`, no `popOutEl` |
| `test_cr_rendered_prefers_file_text` | static on the extracted `renderDiffPopout`: the rendered branch references `payload.fileText` and `reconstructAfter(` | today it only joins `lines` |

Provider coverage: the drill path is provider-agnostic (`/api/diff` via `drill()`); the Auggie diff
shape is already pinned by `tests/test_auggie_drilldown.py`, which must stay green. No parser
changes, so no `_selfcheck()` assertion is needed beyond the module above.

Proving red: for each test, revert the one hunk it covers with a scoped Edit, run
`python -m unittest tests.test_cr_diff_expand_newtab -v` alone (one module per process —
the full gate can be OOM-killed), see it fail, re-apply, see it pass.

## Manual verification (after restart)

`curl -s localhost:8790/ | grep -c 'function diffPopoutRows\|function popOutEl'` → 2. In the browser,
Control Room → a session → Files → a `.md` file: (1) Diff view shows `N more lines above` /
`below` bars; a click reveals 20 lines with file line numbers; Expand all shows the whole file and
flips to Collapse. (2) Switch to Rendered → New tab → the tab shows headings/lists rendered, in the
current light/dark theme. Repeat Diff-mode New tab (styled diff, not raw text). Check phone width
(the bars are plain click targets, no hover). Via the read-only tunnel, `/api/file` is refused →
no bars and Expand all disabled, the diff still renders (same as classic).

## Risky spot and fallback

1. **Anchoring the newest op in the current file.** If a later edit changed those lines, or the
   after-text occurs more than once, `_anchorIdx` returns -1. Fallback is built in and is the
   classic behaviour: show the snippet alone, no bars, Expand all disabled with a reason in its title.
   Never guess a location.
2. **The new tab losing Control Room styling.** CR rules only match under `.cr`/`.tracker-next`;
   `popOutEl` re-creates that scope with a wrapper carrying the root's className, and the inlined
   `<style>` already contains every `ext_cr_*.css`. `.cr .cr-popout-body`'s `max-height:60vh`
   is overridden by the existing inline `overflow:visible;max-height:none`. If styling still looks
   off in a real browser, fallback is to open the classic look (no wrapper) — the markdown is still
   rendered HTML either way, which is the bug being fixed.
3. **Brace-matching.** `diffPopoutRows` and `popOutEl` must keep `{`/`}` out of string/regex literals
   or the extractor mis-cuts them (the tests fail loudly, not silently).

## Decisions you may want to overrule

1. **Rendered shows the whole file, not the hunk.** Today Control Room renders the edit snippet with
   its deleted lines mixed in; the plan renders the current file (falling back to the after-text only),
   matching classic. The alternative is rendering only the hunk's after-lines — smaller, but it is a
   fragment of a document, and the "New tab" would carry the fragment too.
2. **Only the newest edit is shown, as today.** Classic lists every recorded edit to the file, each
   with its own bars; Control Room shows the latest one. The plan keeps that and only restores the
   arrows on it (smallest diff). Showing every edit would need a per-op loop and per-op state in the
   pop-out — say so if you want full parity.

## Implementation

Done in worktree `.claude/worktrees/diff-expand-newtab-md` (branch `fix/diff-expand-newtab-md`),
sources only — `dist/tracker.py`, server, providers and CSS untouched. Both settled decisions held:
Rendered renders the whole current file (fallback: the edit's after-text, then the snippet), and only
the newest edit is shown.

### Files changed

- `aitracker/web/app.js`
  - `_ctxWindow(at,len,fileLen,st)` added at **app.js:2586**; `renderOpDiff` now calls it
    (**app.js:2593**) instead of re-deriving `upStart/end/downEnd` inline (same numbers).
  - `popOutEl(title,el)` added at **app.js:3082**; `popOut(titleId,bodyId)` is now the 3-line
    wrapper (**app.js:3103**). Classic bodies (no `.tracker-next` ancestor) produce the same HTML
    as before; a Control Room body is wrapped in `<div class="<root className>">` (quotes escaped)
    so the `.cr`/`.tracker-next` rules apply in the new tab. Only `className` is copied, never
    `hidden`.
- `aitracker/web/ext_cr_dialogs.js`
  - `diffPopoutRows(payload,st)` added at **ext_cr_dialogs.js:2740** (pure; no braces in its
    string/regex literals so the test can brace-match it). Anchors via the shared
    `_afterLines`/`_anchorIdx`, windows via `_ctxWindow`; unanchored/no-file returns
    `{anchored:false, rows: payload.lines}` unchanged.
  - `renderDiffPopout` (**ext_cr_dialogs.js:2765**): per-pop-out `st={up:0,down:0}` at :2777;
    the diff branch renders `diffPopoutRows` rows and turns `{bar}` rows into the existing
    `.cr-context-bar` (classic wording, +20 per click); the Rendered branch renders
    `payload.fileText` when non-empty, else `reconstructAfter([{diff}])`, else the snippet
    (:2806-2815); `Expand all` is only in diff mode, toggles to `Collapse`, and is `disabled`
    with a reason title when the edit can't be anchored (:2830-2846); `New tab` calls
    `popOutEl(title, body)` (:2855) — the `textContent` writer is gone.
- `aitracker/web/ext_cr_boot.js`
  - The `cr:drill-request` diff branch (**ext_cr_boot.js:566-591**) fetches
    `/api/file?path=` through `sessJSON` after `/api/diff`, passes `diff` + `fileText`, and
    opens the dialog via `openDiffPopout(ft)`; `STALE` returns, any error/403 opens with
    `fileText: null` (the diff still renders). The dead `expandAboveLabel: false, belowCount: 0`
    is removed.
- `tests/test_cr_diff_expand_newtab.py` (new, 9 tests).

### Tests added

`TestDiffPopoutRows` (Node, real bundle): `test_rows_anchored_show_up_and_down_bars`,
`test_rows_expanded_number_by_file_line`, `test_rows_unanchored_fall_back_to_snippet`,
`test_ctx_window_matches_classic`. `TestDrillHandlerFeedsFile` (static): 
`test_drill_handler_feeds_file_and_diff`. `TestPopOutEl` (Node, fake `window.open`):
`test_popout_el_copies_rendered_html_with_cr_scope`, `test_popout_el_classic_has_no_scope_wrapper`
(the plan's "closest:()=>null → no wrapper" half, split into its own test). `TestDiffPopoutStaticWiring`:
`test_cr_new_tab_uses_popout_el_not_textcontent`, `test_cr_rendered_prefers_file_text`.

### Red proof (each fix hunk reverted with a scoped Edit, module run, then restored)

| Test | Reverted hunk | Red result | Green after restore |
|---|---|---|---|
| rows ×3 + `test_ctx_window_matches_classic` | `_ctxWindow` in app.js and `diffPopoutRows` in ext_cr_dialogs.js | 4/4 FAIL — `AssertionError: function _ctxWindow() not found in the real bundle` | pass |
| `test_drill_handler_feeds_file_and_diff` | ext_cr_boot.js handler back to `expandAboveLabel: false, belowCount: 0` | FAIL — `'/api/file?path=' not found in ...` | pass |
| `test_popout_el_*` ×2 | app.js `popOutEl`/`popOut` back to the old single `popOut` | 2/2 FAIL — `function popOutEl() not found in the real bundle` | pass |
| `test_cr_new_tab_uses_popout_el_not_textcontent` | New tab back to the `textContent` writer | FAIL — `'popOutEl(' not found in ...` | pass |
| `test_cr_rendered_prefers_file_text` | Rendered branch back to the single `mdBlock(lines)` call | FAIL — `'payload.fileText' not found in ...` | pass |

Final runs (each prefixed `unset TRACKER_AUTH OR_KEY_CMD;`, one module per process):
- `python -m unittest tests.test_cr_diff_expand_newtab -v` → 9/9 OK.
- `python -m unittest tests.test_cr_diff_expand_newtab tests.test_cr_dialogs_markdownfork_and_scrim tests.test_auggie_drilldown` → 71/71 OK.
- Assembled page bundle extracted and `node --check` → `SYNTAX_OK`; `grep -c 'function diffPopoutRows\|function popOutEl'` → 2.

The pre-existing `test_cr_dialogs_markdownfork_and_scrim.py` asserts the exact string
`mdBlock((payload.lines || []).map(...).join('\n'), false, true)` inside `renderDiffPopout`; the
Rendered branch was therefore written so that final fallback keeps that exact call (the test stays
green unchanged — that module ran as part of the 71).

### Deviations

- One extra test beyond the plan's table (`test_popout_el_classic_has_no_scope_wrapper`) — the plan
  put the `closest:()=>null` case inside the scope test; splitting it makes the classic
  no-wrapper/byte-identical guarantee its own red-provable assertion.
- No other deviations. No commit, no full gate, no `/branch-sync` — left to the orchestrator as
  instructed.
