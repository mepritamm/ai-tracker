# Deep links — adversarial review B (client side)

Branch `deep-links` HEAD 7d1a74e, base personal/main 5737a373. Reviewer assumed every
implementer claim false. Scope: `UI.route` (ui.js), view routes, `UI.modals.open` push/pop,
the 26 dialog routes and stale states, hash migration, `ext_vt` `?tty=`/`#tty=`, Config →
Data files "Link errors", board-search's search view.

## What held up (checked, not taken on trust)

- `node --check` clean on every `aitracker/web/*.js`; no stray `*/`.
- `tests.test_ui_routes tests.test_help_screen_exec tests.test_ui_dialog_routes`: 73 tests OK
  (the assembled bundle loads under the Node fake-DOM harness with no load-time throw).
- No route segment reaches `innerHTML`: error states go through `UI.banner`/`textContent`;
  `openMoved` text goes through `mdBlock` like the pre-existing task/prompt modals.
- No path or cwd in any client-built URL: diff/file/plan use `ref`; `/?tty=` standalone URLs
  no longer carry `location.pathname`; `/api/term/stream?job=` is encoded.
- Action dialogs from links open forms only (rename disabled read-only, model/effort no
  `onPick`, `/new` picker only, `/run/<job>` views a job). Login maps to
  `/config/Server?show=blk:claude-login` and only rings the control (`showMe`), no click.
- `checkSession` falls back to `/api/session` (404 for a missing id), so BOARD_INITIAL paging
  does not produce false `DL-SESSION`.

Harness repros used below are in
`/private/tmp/claude-501/s/917713893125/scratchpad/repro2.py` (scenarios A–C) and
`/private/tmp/claude-501/s/917713893125/scratchpad/repro3.py` (prototype keys). Run from the
worktree root with `python <script>`.

## Findings

### F1 — BLOCKER: one global `lastPushed` slot decides how every dialog closes; any navigation while a dialog is open yanks the user back

- **Defect:** `aitracker/web/ui.js:1472-1483` (`go`/`sync` overwrite `lastPushed`),
  `ui.js:1494` (`pushed()` compares against that one slot), `ui.js:1515` (popstate sets it to
  null), `ui.js:675-680` (`closeLayer`: not "pushed" ⇒ `UI.route.replace(layer.parent)`).
  Dialogs that navigate then close: fork-lineage `ext_cr_dialogs.js:4067`
  (`payload.onOpen(id); close();`), agent map `ext_cr_dialogs.js:4482`
  (`onOpenSession(s.id); close();`), Flags row `ext_cr_dialogs.js:3586` + `ext_cr_boot.js:1066`
  (`go('detail', f.session)`, dialog stays open, closed later). Nested dialogs: Config →
  Model catalog (`ext_cr_dialogs.js:2516`).
- **Repro (proved, scenario A):** on `/session/abc` open a routed layer
  (`session.agents`), then do what `pick(y)` does (`UI.route.sync({session, sid:'xyz'})`), then
  `layer.close()`. History ops: `push /session/abc/agents`, `push /session/xyz`,
  `replace /session/abc` → final path `/session/abc`, router renders session abc. Expected: the
  user stays on `/session/xyz`. In the browser: clicking a session in the agent map or fork
  lineage shows it for one frame and then snaps back; opening a session from Flags and then
  closing Flags dumps the user on `/board`. Nested: open Config (push), open Model catalog
  (push), close catalog (back → popstate nulls `lastPushed`), close Config → `replace(/board)`
  instead of back: a user who opened Config from a session lands on the board and gets a
  duplicate history entry.
- **Fix direction:** "was this dialog's entry pushed by the app, and is it still the current
  entry?" must be a property of the layer, not one global. Close must never rewrite history
  when the URL has already moved on. Do NOT change deep-link behaviour (a deep-linked dialog
  still replaces to its parent and never goes back out of the app).
- **Way:** in `openModal` (ui.js:804 and the adopt path ui.js:729), push with a state marker:
  give `writeHistory` an optional `state` argument and have `go()` write
  `{route, dlk: layer.id}` when called for a layer (add `UI.route.go(r, {layerId})`). In
  `closeLayer`: read `history.state`; if `state && state.dlk === layer.id` → `back()`;
  else if `UI.route.same(UI.route.current(), layer.route)` → `replace(layer.parent)`; else
  (the app navigated away while the dialog was open) → leave history alone. Remove `lastPushed`
  / `pushed()` (the classic and CR callers only reach it through `closeLayer`). The popstate
  handler then needs no `lastPushed = null`. Covers both engines' dialogs, since classic
  `_openModal` and CR `openHosted` both go through `UI.modals.open`.
- **Test (red before):** in `tests/test_ui_dialog_routes.py` add a harness case with a
  history fake that keeps a real stack (`back()` pops and fires `popstate`): (1) open a routed
  layer on `/session/abc`, `UI.route.sync({session,'xyz'})`, close → `location.pathname ===
  '/session/xyz'` and no `replaceState`; (2) open layer A (push), layer B (push), close B,
  close A → two `back()` calls, zero `replaceState`, final path the original. Both fail today.

### F2 — MAJOR: stepping inside a dialog pushes a history entry per step, so Close lands on the previous item and the dialog reopens; live polls push too

- **Defect:** `ui.js:729-730` (adopt re-render with a different route ⇒ `UI.route.go` push);
  callers that re-open the same overlay at another index without opts: classic
  `navModal`/`navFirst` (`app.js:1875-1876`) → `openReq/openCmd/openDiff/openMsg/openTodo/
  openShell/openAgent`; live `syncModal` re-open `curModal.open(newI)` (`app.js:1882+`); CR
  timeline nav `ext_cr_detail.js` (`_setNav(... openTimelineEntry ...)` + `openText(..., {route,
  parent})`); CR diagram steps `ext_cr_boot.js:1653` (`UI.route.go(...)` per Prev/Next/Latest).
- **Repro (proved, scenario B):** `openReq(0); navModal(1); front.close()` → ops `push
  /session/abc/prompt/0`, `push /session/abc/prompt/1`, `back`. In a browser the single `back`
  lands on `/prompt/0`; popstate → `renderRoute` finds no front layer → `openSessionDialog`
  reopens the prompt dialog. The user must press Close once per arrow press. Same for diagram
  Prev/Next. On a live narration dialog every new narration shifts the newest-first index
  (`openMsg` key `n<at>`), `syncModal` re-opens at `newI` with a new route and pushes on a poll.
- **Fix direction:** moving between items of one open dialog is a replace of that dialog's
  entry; only opening a dialog pushes. Do NOT change the first open (still one push), the
  deep-link open (`routePush:false`), or same-route re-renders (already deduped).
- **Way:** in the adopt branch (ui.js:724-731) when `!sameRoute`: update `open.route`, then
  `UI.route.sync(open.route, {replace: true})` (no dispatch, keeps F1's `dlk` marker by writing
  the same state object); same in `ext_cr_dialogs.js:613-619` (hosted `top.update` path).
  Diagram steps: `UI.route.go(..., {replace: true})` (ext_cr_boot.js:1653). Live re-opens from
  `syncModal` fall under the same adopt path, so they become replaces too.
- **Test (red before):** dialog-route harness: `openReq(0); navModal(1)` → exactly one
  `pushState` and one `replaceState`; with the stack-keeping history fake, `close()` ends on
  `/session/abc` with no dialog open. Diagram: `/session/abc/diagram/0`, press Next → one
  `replaceState`, zero new `pushState`.

### F3 — MAJOR: index routes use newest-first positions, so links drift and live dialogs show a false DL-MOVED (and record a bogus error)

- **Defect:** prompt index is into the reversed list `curReqs=[...requests].reverse()`
  (`app.js:1838`, `openReq` `app.js:~2197`, CR timeline converts its chronological `p<i>` key to
  newest-first `ri = reqs.length-1-pi` in `ext_cr_detail.js` `openTimelineEntry`); narration
  key `n<at>` is into the newest-first narrative (`shared.js` `openMsg`, `ext_cr_boot.js:1751`
  `resolveNarrationIndex`); task index is into the status-sorted `curTodos` (`app.js:1830`).
  `syncModal` (`app.js:1882+`) declares `DL-MOVED` the moment the item at the index changes,
  without looking for it elsewhere.
- **Repro (proved, scenario C):** with two prompts, `openReq(0)` (newest), then a poll brings
  a third prompt (`render` with one more request) and `syncModal()` → body becomes the
  `DL-MOVED` error and `UI.route.report('DL-MOVED', 'prompt', …)` fires. Expected: the dialog
  keeps showing the prompt the user opened. Copy-link drift: copy `/session/x/prompt/0`, the
  session takes one more prompt, open the link in a new tab → it silently shows a different
  prompt (no DL-MOVED: a fresh open has no identity to compare). Same for `/msg/n3` after one
  narration and `/task/2` after a task changes status.
- **Fix direction:** index segments must be stable under appends and status changes:
  chronological positions in the server's own order. DL-MOVED is for an item that is gone
  (rewind/compaction), never for one that merely shifted. Do NOT add an identity token to the
  URL (the plan chose index routes) and do NOT change the `DL-MOVED` code text.
- **Way:** prompt: route value = `len-1-i` (index into `d.requests`); `openSessionDialog`
  `session.prompt` (ext_cr_boot.js:1768) maps `idx → curReqs[len-1-idx]`; the CR timeline uses
  `pi` directly. Msg: value `n<total-1-at>` with `total = d.narrative_total`;
  `resolveNarrationIndex` converts back to the newest-first offset before paging. Task: value =
  index in `d.todos` (unsorted), `openTodo` maps from the sorted row via `td.indexOf(t)`.
  `syncModal`: on key mismatch, search `curReqs`/`curTodos` for the expected key; if found at
  `j`, set `curModal.i = j` and replace the route to the new chronological index (F2's
  replace); only if not found show `openMoved`.
- **Test (red before):** dialog-route harness: (1) open prompt via `/session/abc/prompt/0`,
  render with an appended newer prompt, `syncModal()` → no `DL-MOVED` in body, no report,
  pathname unchanged; (2) after the append, a fresh deep link `/session/abc/prompt/0` shows the
  first (oldest) prompt's text; (3) task: change the linked task's status, re-open
  `/session/abc/task/0` → same task content.

### F4 — MAJOR: switching Config sections never updates the URL

- **Defect:** `ext_cr_dialogs.js` `buildNav` click handler (`btn.addEventListener('click',
  function () { active = s; renderSection(); })`, ~line 3065) and the `wantModels` jump; the
  route is set only once at open (`ext_cr_dialogs.js:591-607`).
- **Repro:** open Config (URL `/config/Interface`), click Server → URL stays
  `/config/Interface`. Copy and open it in another tab → Interface, not Server. After closing
  the Model catalog (opened from Models), Back/Forward also restore the wrong section.
- **Fix direction:** the section the user is looking at is the URL; a section click replaces
  the Config entry (no history spam), and the hosted layer's route follows so `same()` checks
  stay true. Do NOT push per click and do NOT re-open the dialog.
- **Way:** in the nav click: `active = s;` then update the hosted entry and its modal layer
  (`entry.route = layer.route = {name:'config', section:s}`) and call
  `UI.route.sync(entry.route, {replace:true})`; then `renderSection()`. Same in the `update(p)`
  branch when `p.section` changes without a route, and when `wantModels` forces Models.
- **Test (red before):** in `tests/test_cr_dialogs_config_exec.py` (or the dialog-route
  harness): open Config, click the "Server" nav button → `location.pathname ===
  '/config/Server'`, one `replaceState`, `UI.modals.front().route.section === 'Server'`.

### F5 — MAJOR: the search view is a modal layer with no route, so Close leaves `/search` in the URL and Back does not close search

- **Defect:** `ext_search.js:395-399` opens `UI.modals.open({adopt: host, size: 'full',
  onClose})` with no `route`/`parent`; `renderRoute` (`ext_cr_boot.js:2026-2032`) only closes a
  front layer that has a `route`.
- **Repro:** in-app open search (URL `/search?q=foo`, pushed), press Escape → search closes,
  URL stays `/search?q=foo`; reload → search reopens. Or: open search, press browser Back →
  URL becomes `/board` but search stays on screen.
- **Fix direction:** search must behave like every other routed dialog: its layer carries the
  route, Close returns to the entry under it, Back closes it. Keep q/type changes as replaces.
  Do NOT change the deep-link path (router opens it suppressed).
- **Way:** pass `route: {name:'search', q, type}`, `parent: {name:'board'}`, and
  `routePush: UI.route.isRouting() ? false : undefined` to `UI.modals.open`, and drop the
  trailing `syncRoute(false)` (openModal now pushes). In `syncRoute`/`syncDraftRoute`, also set
  `searchLayer.route = route` before the replace so `same()` keeps holding.
- **Test (red before):** `tests/test_search_page.py`: open search via `UI.nav.open('search',
  {q:'a'})`, close → pathname is not `/search`; and with search open, dispatch a route to
  `/board` (`UI.route.go({name:'board'})`) → the search layer is closed.

### F6 — MAJOR: two report kinds are not in the server registry, so those link errors are never stored

- **Defect:** `app.js:2057` reports kind `"pending.item"`; `ext_cr_dialogs.js:4168` reports
  the drill kind, which is `"output"` for `command-output` (`ext_cr_dialogs.js:4650`). Neither is
  in `aitracker/deeplink.py` `KINDS` (line 28). Verified: `deeplink.validate('DL-PENDING',
  'pending.item', …)` and `('…','output',…)` raise `bad kind` → `POST /api/deeplink-error` 400.
  The harness replaces `UI.route.report` with a stub, so no test can see it.
- **Repro:** open `/pending/<gone id>` or a stale command drill pop-out on localhost → the
  code shows, but Config → Data files → Link errors and `/fix-flags links` stay empty.
- **Fix direction:** the server's KINDS list is the policy; the client must only send kinds
  from it. Do NOT widen KINDS to accept arbitrary names.
- **Way:** `app.js:2057` → `report("DL-PENDING","pending",{view:"pending",resolver:"pending.item"})`;
  in the drill error path map kind → registry kind (`{diff:'diff', output:'cmd', agent:'agent',
  shell:'shell'}`). Add `kinds` to `window.DEEPLINK` via a page marker (like `codes`/`views`)
  and make `report()` drop and `console.warn` an unknown kind, so a future slip is visible.
- **Test (red before):** in `tests/test_ui_dialog_routes.py` add a Python source scan: every
  string literal passed as the 2nd argument of `UI.route.report(`, `reportRoute(`, `err(`,
  `dialogError(` in `aitracker/web/*.js`, plus every value of the drill-kind map, is in
  `deeplink.KINDS`. Fails today on `pending.item` and `output`.

### F7 — minor: route-table lookups hit `Object.prototype`

- **Defect:** `ui.js:1235-1253` uses plain object literals `bare`/`one` and `if (bare[segs[2]])`.
- **Repro (proved):** `UI.route.parse('/session/abc/constructor')` → `name` is a function;
  `format()` → `'/'`; `start()` then `replaceState('/')` and `renderRoute` throws
  (`route.name.indexOf` is not a function) — logged, nothing rendered, nothing reported. Same
  for `toString`, `hasOwnProperty`, `__proto__`.
- **Fix direction:** unknown sub-route ⇒ `DL-ROUTE`, URL kept. No other parse change.
- **Way:** `Object.prototype.hasOwnProperty.call(bare, segs[2])` (same for `one`), or build
  both with `Object.create(null)`.
- **Test (red before):** `tests/test_ui_routes.py`: those four URLs parse to
  `{name:'error', code:'DL-ROUTE'}`.

### F8 — minor: the popstate listener runs in the standalone terminal tab

- **Defect:** `ui.js:1511-1519` installs `popstate` before the `?tty=`/`#tty=` standalone
  check returns (`ui.js:1525-1528`).
- **Repro:** in a `/?tty=...` tab, Back/Forward → `dispatch(parse('/'))` → `renderRoute`
  board root → in CR mode `ensureMounted(); go('board')` behind the full-window terminal.
- **Fix direction:** the standalone tab owns its URL contract; the router stays inert there.
- **Way:** move the standalone check before `addEventListener`, or `if (standalone) return;`
  first thing in the handler.
- **Test (red before):** `test_ui_routes`: start with `location.search='?tty=t1'`, fire
  `popstate` → no route listener called.

### F9 — minor: `report()` re-derives the server's local-caller rule and misses `[::1]`

- **Defect:** `ui.js:1547-1549` compares `location.hostname` to `"::1"`, but a browser reports
  `"[::1]"` for `http://[::1]:8790`, so IPv6-loopback pages never record errors.
- **Fix direction:** the server's 403 is the authority; the client check is only an
  optimisation and must not be stricter than the server.
- **Way:** accept `"[::1]"` as well (or drop the hostname check and rely on the existing
  403 latch `reportBlocked` plus `trackerReadOnly`).
- **Test (red before):** harness with `location.hostname='[::1]'` → `report()` calls fetch.

### F10 — minor: server/view policy duplicated in Shared

- **Defect:** `window.DEEPLINK.views` is published (`app.js:12`) but never read — `parse()`
  hard-codes every root (`ui.js:1225-1303`), contrary to the impl note "window.DEEPLINK.views
  reads it". `ui.js:1424-1430` reads `window["CR"].configSections` from the Shared module (a
  view dependency; the bracket form slips past the cross-view ratchet) and keeps a fallback copy
  `CONFIG_SECTIONS` (`ui.js:1173`); `PANEL_NAMES` (`ui.js:1170`) is another hand-kept list.
- **Fix direction:** one source each: shell roots from `DEEPLINK.views`; Config sections and
  panels registered by the view that owns them (`UI.route.registerSections(list)`), not read off
  `window.CR`.
- **Way:** in `parse()`, `if (DEEPLINK.views.indexOf(first) < 0) return DL-ROUTE` before the
  per-root branches; add `registerSections`/`registerPanels` to `routeApi`, call them from
  `ext_cr_dialogs.js` / `ext_cr_detail.js`; delete the fallback copies.
- **Test (red before):** `test_ui_routes` source scan: every root in `deeplink.SHELL_ROOTS`
  has a parse branch, and `ui.js` contains no `window["CR"]`/`window.CR` read.

### F11 — minor: the error state's "Back to …" pushes

- **Defect:** `ui.js:1595` `onClick: function(){ go(target); }`.
- **Repro:** open a stale link (`/session/x/diff/deadbeefdeadbeef`), click "Back to this
  session", then browser Back → the error dialog reopens.
- **Fix direction:** leaving a failed route replaces it.
- **Way:** `go(target, {replace: true})`.
- **Test (red before):** harness: click the banner button → `replaceState` used, no
  `pushState`.

### F12 — minor: Config → Data files "Link errors" goes stale and offers Clear where it cannot work

- **Defect:** `ext_cr_dialogs.js:2192` `linkErrors.loaded` is set once per dialog and never
  reset; `ext_cr_dialogs.js:3047-3053` shows Clear on read-only pages, where the POST 403s and
  `if (!r.ok) return;` swallows it.
- **Fix direction:** re-read the records each time the section is entered; Clear only where
  the caller may clear.
- **Way:** reset `linkErrors.loaded=false` when `active` changes away from Data files; render
  Clear only when `!trackerReadOnly && !linkErrors.denied`, and show the error text on a
  failed clear.
- **Test (red before):** harness: open Data files, record one error via the fake fetch, switch
  to Server and back → the row appears; with `trackerReadOnly=true` no Clear button.

### F13 — minor: `/config/Models` with OpenRouter off silently shows Interface

- **Defect:** `buildNav` (`ext_cr_dialogs.js` ~3060) falls back to Interface when Models is
  hidden; the URL keeps `/config/Models`, no `DL-SECTION`.
- **Fix direction:** same stale-section treatment as an unknown section.
- **Way:** when the requested section is not visible, mount the `DL-SECTION` notice and
  replace the route to `/config/Interface`.
- **Test (red before):** harness with `OPENROUTER_ENABLED=false`, go `/config/Models` →
  `DL-SECTION` shown and reported.

### F14 — minor: Help still emits hash hrefs

- **Defect:** `ext_zzz_help.js:215` (`gotoHref`), `:271-360`, `:579-592`, `:712-788`,
  `:1525-1595`, `:1764-1946` build `#help/...` / `#config/...`; `HELP.renderNav` returns
  `'#help'`. They still work through the `hashchange` fallback (`ext_cr_boot.js:1491-1511`), but
  copy-link yields hash URLs, each click renders twice (popstate of the old path, then
  hashchange), and a `#config/...` result from Help search goes through `goHref` → `renderRoute`
  config, which draws the board (`ext_cr_boot.js:2138`) and drops the Help view under Config.
- **Fix direction:** in-app links are real paths; the migration stays for old bookmarks.
- **Way:** build hrefs with `UI.route.format(...)` (help routes via `helpRouteFrom`, config via
  `{name:'config', section, show}`), intercept their clicks with `UI.route.goHref` +
  `preventDefault`; in `renderRoute` config, skip `go('board')` when the route came from an
  in-app push (`meta.initial`/`meta.pop` false) and a view is already shown.
- **Test (red before):** `tests/test_help_screen_exec.py`: rendered help nav/topic links have
  `href` starting with `/help`, `gotoHref(['Server','blk:x'])` returns `/config/Server?show=blk%3Ax`.

## Overall clean fix list (apply in this order)

1. **F1** — per-layer push marker in `history.state` (`dlk`), `closeLayer` backs only when the
   current entry is its own, replaces only when the URL still equals its route, otherwise
   leaves history alone; delete `lastPushed`/`pushed()`. Stack-keeping history fake + tests.
2. **F2** — dialog-internal steps (adopt re-render with a new route, hosted `top.update`,
   diagram Prev/Next/Latest) replace instead of push. Tests for arrows and diagram.
3. **F3** — chronological indices for prompt/msg/task routes (open + resolve both sides);
   `syncModal` re-locates by key and replaces the route, `DL-MOVED` only when the item is gone.
   Tests for append/status-change stability and no false DL-MOVED.
4. **F4** — Config nav click/updates sync the section with replace and update the layer route.
5. **F5** — search layer carries route/parent; drafts update `searchLayer.route`.
6. **F6** — registry kinds only (`pending` + resolver `pending.item`; drill `output`→`cmd`),
   `DEEPLINK.kinds` + drop unknown; source-scan test against `deeplink.KINDS`.
7. Minors **F7–F14**: prototype-safe route tables; inert popstate in standalone tabs; `[::1]`;
   single-source views/sections/panels; replace on "Back to …"; Link errors refresh + no Clear
   on read-only; hidden-section DL-SECTION; real-path help hrefs.

Every fix above ships with the named test proved red by reverting it. No fix touches the
server's CODES text, the `ref` scheme, or the deep-link (fresh tab) open path.
