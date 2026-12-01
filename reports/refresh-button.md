# Plan: always-on Refresh button (beside Alerts / Config)

User ask: "can I have always on Refresh button in the app right beside the alerts or config button such that
upon clicking on the refresh button it polls and update the tracker and gets all the latest items in place quickly"

## Findings (read from the repo, worktree `refresh-button` @ be41b49)
- **Alerts + Config live in the Control Room top bar**: `buildTopBar()` in `aitracker/web/ext_cr_board.js`.
  Alerts = `els.bell` (`.cr-bell`, appended at :2466); Config = `.cr-icon-btn` (:2472-2475, emits `open:config`).
  Classic mode (the default, `getUiMode()` ext_cr_boot.js:229) has no Config button; its "alerts" control is
  the sound bell `#bell` in `.sidetop2` (index.html:85).
- **There is exactly one data loop, shared by both UIs** (ext_cr_boot.js:962-995 rides it via `SIDE_EXT`/`EXT`):
  - `loadSide()` app.js:1574: `GET /api/list` every 5s (`setInterval(loadSide,5000)`, app.js:1724), guarded by
    `sideBusy` (app.js:1568, cleared in `finally`). Then `renderSide()`, `SIDE_EXT` (CR board/rail/dialogs/
    terminal badge, completion notices), `loadFlags()` (`/api/flags`), `loadPending()`.
  - `poll()` app.js:1934: `GET /api/session?id=cur` every 2s (`timer`, armed in `track()` app.js:1726, re-armed at
    `cr.pollIntervalMs` by ext_cr_boot.js:377-381), guarded by `pollBusy` + `pollSeq`/id staleness check (:1933).
    Lands via `sessLanded()` -> `render(d)` -> `EXT` (CR detail), then `loadFlags()` + `checkCompletions(d)`.
  - There is no `/api/alerts` endpoint: alerts = `checkCompletions` + CR's completion notices on these two polls.
- **Server caching: no `?fresh=1` needed (YAGNI).** `/api/list` (server.py:478) calls `all_sessions()` live;
  `/api/session` (server.py:647) calls `parse_any()` live. Provider caches are all **mtime/size-keyed**
  (`_META_CACHE`, `_TAIL_MEMO`, `_WT_CACHE` in providers/claude.py:89-121,300; `_AUGGIE_LIST_CACHE`
  providers/auggie.py:129) so a changed file is a miss. The only TTL cache, `_newest_models_cache`
  (registry.py:136, 60s), feeds the model-update nudge, not items. `_json()` sends `Cache-Control: no-store`
  (server.py:346), so the browser cannot serve a stale reply either. **Zero server change.**

## Design: one function, two entry points (no second fetch path)
`refreshNow()` in app.js just calls the existing `loadSide()` and `poll()` concurrently. Both keep their own
in-flight guards, so clicks + timers can never exceed one `/api/list` and one `/api/session` in flight.

### 1. `aitracker/web/app.js` — insert right after `poll()` ends (before `const KICON`, app.js:1959)
```js
// Refresh button (CR top bar + classic sidebar): re-run the SAME two polls now. No new fetch path;
// sideBusy/pollBusy still cap each at one in-flight request, refreshBusy collapses repeat clicks.
let refreshBusy=false;
async function refreshNow(){
  if(refreshBusy)return;
  refreshBusy=true;
  const btns=document.querySelectorAll("[data-refresh]");
  document.documentElement.classList.add("tracker-refreshing");
  btns.forEach(b=>b.setAttribute("aria-busy","true"));
  try{ await Promise.allSettled([loadSide(),poll(),new Promise(r=>setTimeout(r,400))]); }  // 400ms: min visible spin
  finally{
    refreshBusy=false;
    document.documentElement.classList.remove("tracker-refreshing");
    btns.forEach(b=>b.removeAttribute("aria-busy"));
  }
}
```
- `poll()` already no-ops when `!cur`; `loadSide()` already handles `serverRestarted()`. Nothing re-derived.
- Uses `aria-busy`, not `disabled`: disabling the focused button would drop keyboard focus to `<body>`.
- Timers are left alone (no `clearInterval`/re-arm): the next tick simply finds fresh data.

### 2. `aitracker/web/ext_cr_board.js` `buildTopBar()` — insert between `paintBell();` (after :2466) and Config (:2472)
```js
els.topbar.appendChild(h('button', {
  class: 'cr-icon-btn cr-refresh', type: 'button', 'data-refresh': '',
  title: 'Refresh now', 'aria-label': 'Refresh now',
  onclick: function () { if (typeof refreshNow === 'function') refreshNow(); }
}, [glyph('redo', ''), h('span', { class: 'cr-topbar-label' }, ['Refresh'])]));
```
Reusing `.cr-icon-btn` + `.cr-topbar-label` inherits every existing responsive rule for free: icon-only at
1280-1659px (ext_cr_board.css:498-507), wraps with the bar below 1280px (:475), 44x44 icon-only tap target
at <=480px (:560-568). No host gating, never inside a collapsible panel -> always visible. `redo` is an
existing sprite symbol (index.html:45) with ICO_EMOJI/ICO_TEXT entries (app.js:84-85), so test_icons stays green.

### 3. `aitracker/web/index.html` classic sidebar — after `#bell` (index.html:85)
`<button type=button class=refreshbtn id=refreshbtn data-refresh onclick=refreshNow() title="Refresh now" aria-label="Refresh now"><svg class=ico data-ico=redo viewBox="0 0 24 24" aria-hidden=true focusable=false><use href="#i-redo"/></svg></button>`

### 4. `aitracker/web/app.css` — append after `.bell:hover,...` (app.css:593); must stay AFTER the line-273
reduced-motion block (test_classic_reduced_motion.py locates blocks by content and checks source order)
```css
.refreshbtn{background:none;border:0;padding:0;margin-left:6px;color:inherit;cursor:pointer;font-size:14px;opacity:.85;line-height:1}
.refreshbtn:hover{opacity:1}
@keyframes refreshSpin{to{transform:rotate(360deg)}}
.tracker-refreshing [data-refresh] svg,.tracker-refreshing [data-refresh] .ico-glyph{display:inline-block;animation:refreshSpin .8s linear infinite}
@media (prefers-reduced-motion: reduce){.tracker-refreshing [data-refresh]{opacity:.5}.tracker-refreshing [data-refresh] svg,.tracker-refreshing [data-refresh] .ico-glyph{animation:none}}
```
One stylesheet covers both modes (page.py:25 inlines app.css + every ext_*.css into one `<style>`).

## Test — new `tests/test_refresh_button.py` (stdlib unittest, static checks on `page.build_page()`,
same idiom as tests/test_classic_reduced_motion.py / tests/test_cr_topbar_layout.py `_read_page()`)
- `refreshNow` is defined once; its body calls `loadSide()` and `poll()` and is guarded by `refreshBusy`
  (and contains no `fetch(` — proves no forked fetch path).
- CR: `buildTopBar` source contains a `cr-refresh` button whose onclick calls `refreshNow`, positioned after
  `appendChild(els.bell)` and before `title: 'Config'` (index ordering on the assembled JS).
- Classic: assembled HTML has a `<button ... data-refresh ... onclick=refreshNow()` with an `aria-label`.
Deleting the button, the wiring, or swapping in a raw fetch turns it red. Optional (node-gated, skipUnless):
extend `_TOPBAR_RENDER_JS_TAIL` in test_cr_topbar_layout.py to assert a `.cr-refresh` renders in the real topbar.

## Sequencing
1. app.js `refreshNow` -> 2. CR button -> 3. classic button -> 4. CSS -> 5. test -> `make check` (`selfcheck ok`)
-> restart (`make serve`, page is baked at startup) -> `curl -s localhost:PORT/ | grep -c 'data-refresh'` and click
in both modes at 1920 / 1440 / 390px widths; confirm one `/api/list` + one `/api/session` per click in DevTools.

## Risky spot + fallback
**Top-bar width budget.** The labelled tier (>=1660px) was tuned to 1319px worst-case content with only ~41px
headroom (ext_cr_board.css:455-470). A labelled Refresh adds ~95px, so at 1660-~1715px the bar may hit its
`overflow-x:auto` safety net (still reachable, but scrolls). Fallback, in order: (a) raise the icon-only tier's
`max-width: 1659px` to `1759px` (test_cr_topbar_layout.py only asserts >=1619, stays green; update the
ARITHMETIC comment); or (b) drop the `.cr-topbar-label` and ship Refresh icon-only (~48px). Verify by measuring
`topbar.scrollWidth <= clientWidth` at 1660/1700/1760.
Minor: if a timer poll is already in flight, the guarded call returns at once and the spin ends after 400ms
while that request lands a moment later — acceptable; it is the same fresh request.

## Decisions you may want to overrule
1. **Classic button too.** The plan adds it in classic's sidebar next to the bell (classic is the default UI and
   has no Config button). On phones that sidebar is a drawer, so in classic it is "always on" only on desktop/
   tablet. Overrule -> CR top bar only (drop steps 3 and the `.refreshbtn` CSS).
2. **Labelled "Refresh" vs icon-only in the CR bar.** Plan keeps the visible word (matches the earlier
   "text beside the icons" ask) and accepts the tier-boundary bump above. Overrule -> icon-only, no CSS tier change.
(No keyboard shortcut and no server `?fresh=1` — both YAGNI given the findings above.)

## Implementation notes
- app.js: `refreshNow()` + `refreshBusy` inserted before `const KICON` (~:1959). ext_cr_board.js `buildTopBar()`: `.cr-refresh` button between `paintBell()` and Config. index.html: `#refreshbtn` after `#bell`. app.css: `.refreshbtn`, `refreshSpin`, reduced-motion override after `.bell:hover`. ext_cr_board.css: icon-only tier `max-width` 1659px -> 1759px (plan fallback (a)); ARITHMETIC comment only got a one-line note.
- Tests: `tests/test_refresh_button.py` (7 tests): delegates/no-fetch, in-flight guard + aria-busy, no host gating, CR position Alerts<Refresh<Config, classic button wiring, spin + reduced-motion CSS, tier >= 1759.
- Red proof (scoped Edit reverts, restored): guard removed -> inflight test red; classic wiring removed -> classic test red; reduced-motion `animation:none` removed -> css test red; breakpoint back to 1659 -> tier test red; `loadSide(),poll()` replaced by `fetch(` -> delegation test red; `data-refresh` dropped from CR button -> CR test red.
- Green: test_refresh_button, test_cr_topbar_layout, test_classic_reduced_motion, test_cr_rail_toggle, test_icons; `node --check` on both JS files. Full suite not run; no browser/width measurement done (not run in a live server).
- No deviations from the plan.

## User decisions (2026-12-01)
- Both views (CR top bar + classic sidebar); text label "Refresh" (icon-only >=1760px and on narrow); placement Alerts · Refresh · Config; add `r` shortcut.

### Shortcut implementation
- `aitracker/web/app.js` (new document keydown listener right after the msg/diff modal-arrow handler, ~:3104): `r` -> `refreshNow()`. Single listener serves both views (app.js loads in both). Skips: `defaultPrevented`, `repeat`, ctrl/meta/alt/shift, INPUT/TEXTAREA/SELECT/contenteditable, `.xterm`/`#cr-term-root` ancestors, `#msgmodal`/`#diffmodal` open, open `.cr-dialog-layer`.
- Buttons: `index.html` #refreshbtn and `ext_cr_board.js` `.cr-refresh` now `title "Refresh now (r)"` + `aria-keyshortcuts="r"`.
- Tests (4 new, `tests/test_refresh_button.py`): calls_refreshnow, modifier_and_repeat_guards, editable_terminal_and_modal_guards, buttons_advertise_shortcut. Static checks only (no DOM run).
- Red proof (scoped reverts, restored): drop `e.repeat` -> guards test red; `.xterm,#cr-term-root` removed -> editable/terminal test red; `refreshNow()` call removed -> calls test red; `aria-keyshortcuts` removed from classic button -> advertise test red. Green after restore: 11 tests OK; `node --check` app.js + ext_cr_board.js OK.

## Adversarial review (opus)

Reviewed the uncommitted change on branch `worktree-refresh-button` @ be41b49 (no source edited). Method: per-file diff
hunks, grep/sed ranges, `node --check`, the related test modules one per process (`unset TRACKER_AUTH`), an in-memory
mutation run on `tests/test_refresh_button.py`, a node harness that executes the real `refreshNow`/`loadSide`/`poll`
source, and headless Chrome (CDP) against a scratch server from this worktree (port 8899, stopped afterwards)
measuring layout and network calls in both views.

**Findings: 3 important, 4 nit.**

### F1 (important) — the change turns an existing gate test RED
- (a) `tests/test_integration.py:2201-2211` `TestPollerInFlightGuard.test_poll_has_its_own_inflight_flag_independent_of_loadSide`
  takes `poll()`'s body as everything from `async function poll(){` up to `\nconst KICON=` ("poll is the last stmt before
  KICON") and asserts `"sideBusy" not in body`. `refreshNow` was inserted at app.js:1959-1974, between `poll()` and
  `const KICON=` (:1975), and its comment and body contain `sideBusy`. Repro: `unset TRACKER_AUTH; python3 -m unittest
  tests.test_integration` → `FAILED (failures=1)`, AssertionError `'sideBusy' unexpectedly found`. Expected: green
  (it is green on base). The implementation notes say "Full suite not run". That is how this was missed.
- (b) Move the block. Do NOT edit the test: its invariant (poll and loadSide use separate flags) is still correct.
- (c) Cut the `// Refresh button ...` comment, `let refreshBusy=false;` and `async function refreshNow(){...}` from
  app.js:1959-1974 and paste them right **after** the `const KICON=...;` line. Nothing reads `refreshNow` at load
  time (inline `onclick` and `typeof refreshNow` resolve on click), so the position is free.
- (d) `tests.test_integration` (that test) goes green. It is red now, so the proof already exists.

### F2 (important) — a click while a poll is already in flight does nothing new, but still shows "done"
- (a) app.js:1962-1974 calls `loadSide()` and `poll()`, which return immediately when `sideBusy` (:1575) or
  `pollBusy` (:1942) is set by a timer tick. The spinner then stops after 400 ms with the old data, and no
  request is issued after the click. Node harness on the real source, with a timer-driven `loadSide()` in flight
  and then `refreshNow()`: `{"fetchesIssued":1,"refreshMs":404,"sessionsAfterRefreshDone":0,"spinnerOn":false}`.
  The data lands only later, from a request issued *before* the click. How often this happens: on this machine
  `/api/list` took 0.15 s idle but **8.5 s** while one `/api/search` ran (12.5 s). With a 5 s interval the list is
  then almost always in flight, so under load Refresh is a 400 ms fake spin for the list. Expected: the spinner
  covers a list/session response issued at or after the click.
- (b) Keep the existing guards: still at most one `/api/list` and one `/api/session` in flight, no new fetch path,
  no change to `loadSide()`/`poll()` bodies, no timer re-arming. Only `refreshNow` changes.
- (c) In `refreshNow`, take a snapshot before the calls, then wait for the in-flight one and re-run it once:
  ```js
  const sb=sideBusy, pb=pollBusy;   // already in flight from a timer tick -> our call below is a no-op
  try{
    await Promise.allSettled([loadSide(),poll(),new Promise(r=>setTimeout(r,400))]);
    for(let i=0;((sb&&sideBusy)||(pb&&pollBusy))&&i<300;i++) await new Promise(r=>setTimeout(r,50));   // <=15s
    if(sb||pb) await Promise.allSettled([sb?loadSide():0, pb?poll():0]);   // one request issued after the click
  }
  ```
  This covers both endpoints, and the CR board, rail, dialogs and alerts too, because they all ride
  `SIDE_EXT`/`EXT` on these same two loops (ext_cr_boot.js:975-995).
- (d) A node-gated test (same idiom as `tests/test_integration.py:2291` `_extract_js_block` + `subprocess.run(["node",...])`).
  Extract `let sideBusy=false;`..loadSide, `let pollBusy`..poll and the refreshNow block, and stub
  `fetch`/`document`/`renderSide`/`SIDE_EXT`. Start `loadSide()` with an unresolved fetch, call `refreshNow()`,
  resolve the first fetch at 600 ms, then assert two `/api/list` fetches were issued and `refreshNow` settled
  only after the second resolved. Red today (1 fetch, settles at ~404 ms).

### F3 (important) — the new tests are string greps that pass with broken behaviour
- (a) `tests/test_refresh_button.py` only checks that substrings are present. In-memory mutation run (`build_page`
  patched, 11 tests): all three mutants **survive green**: (1) `refreshBusy=true;` deleted, so the repeat-click guard
  never arms; (2) the editable-target guard's `||` changed to `&&`, so `r` fires while typing in `#q` and rename inputs;
  (3) `await Promise.allSettled([loadSide(),poll(),...` changed to `void [loadSide(),poll()];await Promise.allSettled([...`,
  so the spinner no longer tracks the fetch. Expected: each mutant goes red.
- (b) Keep the cheap static checks (CR position, classic markup, CSS tier). Add ONE behavioural node test. Do not
  add a DOM framework.
- (c) Extend F2's node test file or class (node-gated with `skipUnless(shutil.which("node"))`) with:
  two back-to-back `refreshNow()` calls → `loadSide` stub called once; the keydown handler block (from the
  "`r` = Refresh now." comment to the next `});` line, run against a stubbed `document.addEventListener` and
  dollar helper) dispatched with target `{tagName:"INPUT"}`, a target whose `closest(".xterm,#cr-term-root")` is
  truthy, `shiftKey:true`, and `repeat:true` → `refreshNow` stub not called; plain `{tagName:"DIV"}` → called once.
- (d) Re-run the three mutants above: each turns red.

### F4 (nit) — Refresh does not refresh the pending-work card for up to 60 s
- (a) app.js:2606 `loadPending()` returns early unless `pendingDirty` is set or 60 s have passed (5 s while a scan is
  running). `loadSide()` calls it, but a Refresh within 60 s of the last read keeps the old card. Repro: run
  `make pending` from the CLI and press Refresh. The card and board tile keep the old report for up to 60 s.
  Expected: they update now.
- (b) Mark the pending report stale on Refresh. Do not change the 60 s cadence or the read-only skip.
- (c) In `refreshNow`, before the `Promise.allSettled`: `pendingDirty=true;` (the `let` at :2603 is initialized
  long before any click).
- (d) Add to the F2 harness: `pendingAt=Date.now()`, then `refreshNow()` → `/api/pending` fetched. A static
  `assertIn("pendingDirty=true", body)` is acceptable if the harness is skipped.

### F5 (nit) — an active search is not re-run (decision: NO code change)
- (a) In search mode the classic list renders `searchResults` (app.js:1345) and the CR rail renders `sessionsSearchResults`
  (ext_cr_board.js:1730-1762). Refresh re-fetches `/api/list` only, so search hits stay as they were.
- (b)/(c) No change. `/api/search` measured 12.5 s here and pushed `/api/list` to 8.5 s while it ran. Re-running it on
  every Refresh (or every `r`) would make Refresh slower and stall the list it exists to refresh. Document it in the
  report and commit message: "Refresh does not re-run an active search; press Enter in the search box".
- (d) None.

### F6 (nit) — `r` is not listed in the Control Room's Help → Keyboard
- (a) ext_cr_dialogs.js:636-638 `HELP_SHORTCUTS` lists `?`, `Esc` and `⌘K` only. The new global shortcut is only
  findable through the button's tooltip.
- (b) Add one row. Do not change the help layout.
- (c) Append `['r', 'Refresh now']` to the `HELP_SHORTCUTS` literal.
- (d) `assertIn("['r', 'Refresh now']", page)` in `test_refresh_button.py`. Red before the fix.

### F7 (nit) — the ARITHMETIC comment still justifies 1659
- (a) ext_cr_board.css:454-474 still says "labelled mode starts at 1660px" and lists 1659/1660 measurements. Only a
  one-line note at :498 mentions 1759.
- (b)/(c) Comment only: replace the boundary numbers with the measurements below. No CSS change.
- (d) None (comment).

### Verified, not defects
- **Layout (headless Chrome, CR view, rail open, live data, 1006 sessions):** `.cr-topbar` `scrollWidth-clientWidth = 0`
  with Refresh present at 1280/1300/1440/1512/1600/1660/1700/1759 (icon-only, 33 px), 1760/1800/1920 (labelled,
  85 px), and 390/480 (44 px icon-only), 768/1024/1279 (wrapped, labelled). Labelled content at 1920 was 1402 px
  against a 1460 px `clientWidth` at 1760. Using the doc's worst-case count numbers (1319 + 85 + 14) gives about
  42 px headroom at 1760.
- **Click and `r` (headless Chrome):** a CR `.cr-refresh` click fires `/api/list` + `/api/session` (+ `/api/flags`) and
  sets `tracker-refreshing` and `aria-busy`, which clear by 600 ms. The classic `#refreshbtn` click does the same.
  `r` on body fires. `r` with focus in the CR rail search input or the classic `#q` does not. Shift+R and
  CapsLock `R` do not fire. No `Runtime.exceptionThrown` in either view.
- `refreshBusy` cannot stick: `Promise.allSettled` never rejects, and the reset is in `finally`.
- `buildTopBar()` runs once (ext_cr_board.js:967, from `buildShell`), so there are no duplicate buttons or listeners.
- No load-time throw: `node --check` passes on both files; `refreshNow`/`refreshBusy`/`refreshSpin` have no other
  definitions under `aitracker/`; inline `onclick` and `typeof refreshNow` resolve at click time.
- No server-side staleness: the list and session routes compute live behind mtime-keyed caches, with `no-store`
  (as the plan says).
- Classic and CR terminals: ext_vt's capture element is a TEXTAREA (ext_vt.js:911) and xterm's helper is a
  TEXTAREA, both covered by the tag guard.
- Classic `#refreshbtn` is 14x14 px, the same as its `#bell`/theme siblings. Not host-gated.
- Green here: test_refresh_button, test_cr_topbar_layout, test_cr_readonly_ui, test_cr_rail_toggle, test_icons,
  test_classic_reduced_motion, test_session_isolation, plus 51 other page/CR modules run one per process.
  The ONLY red is F1.

### Clean fix list (apply in this order; cheapest agent)
1. **F1** Move the `refreshNow` block (app.js:1959-1974) to just after `const KICON=...;`. Gate: `tests.test_integration` green.
2. **F2** In `refreshNow`, snapshot `sideBusy`/`pollBusy`, wait for the in-flight tick (<=15 s), then re-run that
   loop once (code above). No change to `loadSide`/`poll`.
3. **F4** Add `pendingDirty=true;` at the top of `refreshNow`'s try.
4. **F3** Add ONE node-gated behavioural test class to `tests/test_refresh_button.py`: repeat-click collapse, in-flight
   wait + re-issue (F2), pending re-read (F4), and the `r` guards (INPUT/.xterm/shift/repeat = no call; plain DIV =
   one call). Prove each red by reverting its fix.
5. **F6** Add `['r', 'Refresh now']` to `HELP_SHORTCUTS` (ext_cr_dialogs.js:636-638), with one assertIn.
6. **F7** Update the ARITHMETIC comment numbers (comment only). **F5**: no code. Note "Refresh does not re-run an
   active search" in the commit message.
Then: `node --check` both JS files, run the touched modules one per process, then the full gate (`make check`).

## Reconciliation (main thread)
| # | Verdict | Action |
|---|---|---|
| F1 | confirmed | move refreshNow after KICON; test untouched |
| F2 | confirmed (core) | wait-then-rerun in refreshNow; loadSide/poll untouched |
| F3 | confirmed | one node-gated behavioural test |
| F4 | confirmed | pendingDirty=true |
| F5 | accepted known gap | no code; noted in commit message |
| F6 | confirmed | HELP_SHORTCUTS entry + assert |
| F7 | confirmed | comment only |
Missed by both: none identified.

### Fixes applied
- F1/F2/F4: `aitracker/web/app.js` refreshNow now sits right after `const KICON=` (~:1975-2000); snapshots sideBusy/pollBusy, sets `pendingDirty=true`, waits <=15s, re-runs the in-flight loop. `tests.test_integration` green (130 tests).
- F3: `tests/test_refresh_button.py` `RefreshBehaviourTest.test_refreshnow_behaviour_and_r_key_guards` (node-gated, runs real refreshNow + r handler). Red proof (scoped reverts, restored): F2 re-run removed -> `started 1 != 2`; `if(refreshBusy)return` removed -> `side 3 != 1`; r guard `||`->`&&` -> `5 != 0`.
- F6: `ext_cr_dialogs.js` HELP_SHORTCUTS `['r', 'Refresh now']`; `RefreshBehaviourTest.test_help_lists_r_shortcut`.
- F7: comment-only update in `ext_cr_board.css` ARITHMETIC block (1759/1760 boundary).
- F5: no code. Commit message must say "Refresh does not re-run an active search".
- Gate: test_refresh_button 13 OK, test_integration OK, test_cr_topbar_layout OK, test_cr_dialogs_config_exec / test_cr_dialog_theme_and_close_label OK; node --check app.js, ext_cr_dialogs.js OK.
