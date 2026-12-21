# Control Room regression hunt — 4578988..dc0ac09 (UI normalisation)

Adversarial, read-only on sources/tests. Live-tested on a server booted from the `ui-normalise`
worktree at dc0ac09 (PORT 8611) driven by headless Chrome (CDP), plus static grep of the pre/post
bundles. Change under review: `tokens.css`, `ui.js`/`ui.css` primitives, `shared.js`/`shared.css`
lifted from `app.js`, `UI.view`/`UI.nav` seam, CR board/detail/dialogs/term restyled onto `UI.*`.

**Load order (page.py:11-40):** CSS `tokens.css, ui.css, shared.css, app.css, ext_*.css` (sorted);
JS `ui.js, shared.js, app.js, ext_*.js` (sorted). All inlined into one `<script>`, one shared scope —
so "function moved file" is not a break unless renamed/removed; the real risks are dead/reordered
references and drop-through paths. No uncaught exceptions and zero console errors were seen on CR or
classic boot or on any exercised interaction; every `UI.nav` target (`session`, `config`, `insights`,
`first-run`, `detail:stale`, `model-update-notice`) resolves to a live `CR.*` handler.

## Findings

### 1. [major] Board tile state icon missing for `idle` sessions — emits `<use href="#i-">`  ✢ NOT covered by the detail-header fix

- **Defect + file:line.** `aitracker/web/ext_cr_board.js:2938-2944` — `sessionState()` (line 83) returns
  **six** states `awaiting/flagged/failing/working/landed/idle`, but `stateIcon()` maps only the first
  **five**, so `stateIcon('idle')` falls through `|| ['', '']`. `tileHead()` (`:3024-3026`) unconditionally
  renders `glyph(ew[0], ew[1])` as the tile's leading glyph, and `icon('')` → `UI.icon('')` →
  `iconHTML('')` (ui.js `:304-315`) emit `<svg class="ico" viewBox="0 0 24 24"><use href="#i-"></use></svg>`
  — a dangling `<use>` to a non-existent symbol, i.e. an empty, invisible round button on every idle tile.
  Same "N-of-M mapped, M states exist" bug class the file already fixed once for the rail
  (`ACTIVENESS_GROUP_ORDER` omitted `failing`, comment at `:110-118`); the parallel `stateIcon` map repeats
  it for `idle`.
- **Repro (verified live).** Open CR board `http://127.0.0.1:8611/?ui=next` → every *idle* session tile
  shows no state dot/glyph before its state word. CDP DOM dump: 147 `svg.ico` present, 7 of them
  `<use href="#i-">` (the idle tiles); every other `<use>` resolves (`document.querySelector(href)` truthy),
  those 7 do not. `<use href="#i-">` renders nothing per the SVG spec.
- **Fix direction.** Add the sixth entry so every `sessionState()` result maps to a real glyph — mirror the
  already-complete six-state list `ACTIVENESS_GROUP_ORDER` (line ~120). Do not special-case `tileHead` or
  silently skip the glyph.
- **The way.** In `stateIcon` (`ext_cr_board.js:2943`) add `idle: ['clock', '']` (or `['circle', '']`;
  both exist in the sprite). Optionally, as a shared-seam safety net, harden `iconHTML` (`ui.js:304`) so an
  empty/unknown `name` returns an empty span instead of `<use href="#i-">` — one guard that protects the
  board, rail, dialogs and terminal bar at once.
- **Test that proves it (red first).**
  - Unit: assert `stateIcon('idle')` returns a non-empty icon name and that the full state set
    (`'awaiting','flagged','failing','working','landed','idle'`) all return truthy names — put it beside the
    `ACTIVENESS_GROUP_ORDER` parity the rail fix already tests (`tests/test_ui_modules.py` / `test_cr_logic.py`).
  - Primitive: `iconHTML('')` output must NOT contain `href="#i-"` (and, ideally, `iconHTML(name)` for an
    unknown name too) — `tests/test_ui_primitives.py`. Both go red on dc0ac09, green after the fix.

### 2. [minor] `stateWord('idle')` renders lowercase raw `"idle"` — inconsistent with sibling states

- `ext_cr_board.js:2935-2943`: `stateWord` maps `awaiting→"Waiting on you"`, `working→"Working"`,
  `landed→"Landed"`, but `idle` (not in the map) falls through `|| state` → bare `"idle"`. Cosmetic
  label inconsistency adjacent to #1; fix in the same hunk by adding `idle: 'Idle'` (and existing `failing`
  special-case already returns its own text). Red test: assert `stateWord('idle', s) === 'Idle'`.

### 3. [minor] `UI.nav.on('config', …)` handler returns `undefined` (no return) — latent fallback hazard

- `ext_cr_boot.js:1206-1210`: the `config` handler calls `CR.openConfigSection(...)` but never returns a
  value, while the sibling `session` handler (`:1202-1205`) returns `true`. Callers that use the
  `nav.open(...) === undefined` fallback idiom (cf. `app.js:1726`, `ext_vt.js:3485-3489`) would wrongly
  treat Config as "unhandled" and double-dispatch. No caller does this today, so it is latent, not a live
  break. Fix: add `return true;` after the `openConfigSection` call.

### 4. [minor/note] CR never registers the `toast` nav target — the seam comment is unfulfilled

- `ext_vt.js:3485` calls `UI.nav.open('toast', {title, meta})`; nothing ever `UI.nav.on('toast', …)`, and
  nothing listens for `ui:navigate`, so it always returns `undefined` and the code falls back to the
  classic global `toast(msg, sub)` (`app.js:996`) — which renders, but drops the `{title, meta}` payload
  shape and never uses CR's `UI.toast`. Functionally non-breaking (message still appears); the intended
  "whichever view owns the toast surface" contract just isn't wired on the CR side. Fix (if desired):
  register `UI.nav.on('toast', …)` → `UI.toast(args.title, {sub: args.meta})` in `ext_cr_boot.js`.
  Otherwise the existing fallback comment is the contract and this can be closed as "no change".

## Covered by the parallel detail-header fix (confirmed, not re-reported as new)

- Empty detail panels + raw "Context history data" label + both Heartbeat/Progress spines + missing header
  icons were one `renderHeader` throw, rooted in `ext_cr_detail.js:172` `uiButtonHtml`:
  `window.UI.button(opts.html ? "" : label, opts)` then `if (opts.html) el.innerHTML = label;` — `opts.html`
  was treated as a boolean and the icon string discarded (`el.innerHTML = ""`), leaving empty round buttons
  / empty pills. That is the same symptom class as #1 but a *different* location, already fixed in the
  `fix-cr-detail-empty` worktree; do not duplicate.

## Not regressions (verified)

- Theme (`UI.theme.apply`) / palette (`UI.palette.apply`) both set `data-theme`/`data-palette` correctly,
  no exceptions; `UI.theme.set`/`UI.palette.set` do not exist and are not called anywhere (methods are
  `apply`, per ui.js `:56`/`:115`).
- `UI.nav.open('session')` returns `true` (handler returns true) and `app.js:1726`'s `=== undefined`
  fallback never double-runs — `pick()` is not reached on CR.
- No stale references to functions removed out of `app.js`/`ext_cr_*`: both views booted and interacted
  with zero uncaught exceptions / console errors across board, rail, search, Flags, Insights, theme/palette,
  toast, and session-open paths. (The bulk removed-name cross-check was still enumerating when the review
  was cut off; the live boot cleanly covers the load-path.)

## PIDs started by this hunt, killed

- Server `python3 -m aitracker PORT=8611` → pid **11921** (killed; port 8611 confirmed down).
- Headless Chrome ×2 (CDP 9333 / 9334, temp `crprobe-*` / `iconprobe-*` user-data-dirs) → SIGKILL'd by the
  probe scripts; no `crprobe`/`iconprobe` processes remain. Chrome on `--remote-debugging-port=9222` /
  `chrome-profile` (pids 58229/59552) is another session's — left running.
