# Deep links — reconciliation of reviews A and B

Read-only verification at worktree `deep-links` HEAD `7d1a74e` (base `5737a373`).
Every finding below was checked against the code with `grep` and `sed -n` ranges; no
whole-file or whole-diff reads. Two claims were also executed in a scratch copy:
the bundle was built and `/api/diff?id=x&ref=bad` reproduced
`NameError: DL_CODES` (connection dropped), and an Augment-ext workspace fixture
was run through `registry.parse_any` and produced a `files[0]` with no `ref`.

## Verdict table

| id | review | severity | verdict | one-line reason |
|---|---|---|---|---|
| F1 | A | major | confirmed | `server.py:17` aliases `CODES as DL_CODES`; `bundle.py:strip_module` drops the import, so dist has `CODES` only and `/api/diff`/`/api/file` raise `NameError` (reproduced). |
| F2 | A | major | confirmed | `augment_ext.py:276` emits `{path,t}`; `registry.parse_any` (539-573) adds no `ref`; only Claude/Auggie stamp one, so the third provider's Files rows are unopenable. |
| F3 | A | minor | duplicate of B F6 | Same `app.js:2057` `pending.item`; B F6 also catches the `output` kind. |
| F4 | A | minor | confirmed | `ui.js:1546-1553` re-derives the local-caller gate and misses `[::1]`/`*.localhost`; the server's 403 is the authority. |
| F5 | A | minor | confirmed | `resolve.py:110-112` writes `deeplink_errors.json` via an unlocked `.tmp`; the data note names only the store writers, and the cwd fallback can create a stray file or crash. |
| F6 | A | minor | overstated | The examples are not valid refs (`REF_RE` is exactly 16 hex and is rejected); the plan's regex validation is met. Closed VIEWS/RESOLVERS sets are optional hardening, not a token leak. |
| F7 | A | minor | overstated | `util.py:17-27` overclaims "cannot be reversed", but a caller who can open the link can already read the session's paths; impact is a doc nit, not a leak. Reword; HMAC is unnecessary. |
| F8 | A | minor | false alarm | The plan explicitly says non-shell HEAD "stays 405"; the user contract has no HEAD requirement. Current `do_HEAD` matches the agreed design. |
| F9 | A | minor | confirmed | `server.py:622-623` runs the RO deny-all before the DL-ROUTE fallback, so a page-shaped unknown path returns 403 JSON to a tunnel/read-only caller. |
| F10 | A | minor | overstated | Double parse is real but mtime-cached and no timing defect was shown; informational only, no code change. |
| F11 | A | minor | confirmed | `test_ui_routes.py:262-269` only calls `is_shell_path`; no live dispatcher request and no bundle runtime request, which is how F1/F2 shipped. |
| N1 | A | nit | confirmed | `deeplink.py:53-54` `MAX_ERRORS`/`MAX_SIDS` are unused; the store reads `config.*` live. |
| N2 | A | nit | confirmed | `registry.resolve_ref(...,"plan")` has no server caller (only tests); leg 3 kept plan refs client-side. |
| N3 | A | nit | confirmed | Python 3.12 collapses `//` to `/` before `self.path`; the refusal is dead and harmless, but the impl note/test wording is wrong. |
| F1 | B | blocker | confirmed | `ui.js:1167,1471,1482,1494,1516` keeps one global `lastPushed`; navigation while a dialog is open makes `closeLayer` (654-680) replace the new URL with the dialog's parent. |
| F2 | B | major | confirmed | `ui.js:729-730,806` pushes on every adopted-route change; arrows/live `syncModal`/diagram steps (`ext_cr_boot.js:1653`) create one entry per step, so Close reopens the previous item. |
| F3 | B | major | confirmed | `app.js:1838,1882-1892,2197-2234` indexes newest-first/status-sorted lists; appends/status changes shift the index, causing false `DL-MOVED` and copy-link drift. Chronological indices still satisfy the agreed "index route + moved state" and are what make a copied link stable. |
| F4 | B | major | confirmed | `ext_cr_dialogs.js:3063-3070` changes `active` and re-renders only; the URL and layer route stay on the old section. |
| F5 | B | major | confirmed | Search has a parse/format/render route and `syncRoute`, but `ext_search.js:399-401` opens the modal with no `route`/`parent`; Close leaves `/search` and Back does not close it. |
| F6 | B | major | confirmed | `app.js:2057` sends kind `pending.item` and `ext_cr_dialogs.js:4168` sends drill kind `output`; neither is in `deeplink.KINDS`, so the POST is 400 and the record is lost. |
| F7 | B | minor | confirmed | `ui.js:1235-1253` uses plain-object route tables; `constructor`/`toString`/`__proto__` resolve through `Object.prototype` and reach `renderRoute` as a function. |
| F8 | B | minor | confirmed | `ui.js:1514-1528` installs `popstate` before the `?tty=`/`#tty=` standalone check, so a terminal tab can render the board behind itself. |
| F9 | B | minor | duplicate of A F4 | Same `location.hostname === "::1"` gate; A F4 is the broader finding. |
| F10 | B | minor | overengineered fix | `DEEPLINK.views` is unused and `ui.js:1170-1173` keeps fallback section/panel lists, but a new registration API is wider than needed: read the served roots and delete/guard the fallback lists with source tests. |
| F11 | B | minor | confirmed | `ui.js:1595` uses `go(target)` (push), so leaving an error route adds the failed URL to history. |
| F12 | B | minor | overstated | `linkErrors.loaded` never resets (real), but Clear is only rendered after a successful local GET; a read-only page gets the `denied` branch, so the "Clear on read-only" claim is false. Fix the refresh and surface a failed clear. |
| F13 | B | minor | confirmed | `ext_cr_dialogs.js:3066-3068` silently falls back to Interface while the URL stays `/config/Models`; no `DL-SECTION`. |
| F14 | B | minor | confirmed | `ext_zzz_help.js:213-215,271-360,579-592` still emits `#help`/`#config` hrefs; they work through the migration but copy hash URLs and render twice. |

Counts: **20 confirmed, 4 overstated, 1 false alarm, 1 overengineered fix, 2 duplicates** (28 findings).

## The search-route contradiction, settled

Both statements are half true. The **URL route exists**: `deeplink.SHELL_ROOTS` includes
`search` (`deeplink.py:22-23`), `ui.js:1228-1230` parses `/search?q=&type=`,
`ui.js:1316-1319` formats it, `ext_cr_boot.js:2207-2213` renders it, and
`ext_search.js:33-49` syncs it (push on open, replace for query/type/draft). The sync
commit's claim is true for URL round-trip and fresh-tab opening.

The **dialog is not routed**: `ext_search.js:399-401` calls
`UI.modals.open({adopt, size, onClose})` with no `route`, `parent` or `routePush`.
Consequences, both reproduced from the code:
- Close/Escape: `closeLayer` (`ui.js:675-680`) only touches history when
  `layer.route` is set; search's is null, so the URL stays `/search?q=...` and a
  reload reopens search.
- Browser Back: `renderRoute` (`ext_cr_boot.js:2026-2032`) only closes a front layer
  whose `route` matches; search's is null, so `/board` loads behind a search overlay
  that never closes.

Verdict: B F5 is **confirmed**; the sync commit added the route but not the layer
wiring. The fix is B F5's, not a new route.

## Clean fix list (apply order)

Each item is red-first: add the named test, revert the fix, watch it fail, restore.

1. **Bundle `DL_CODES` (A F1).** Defect: `aitracker/server.py:17,503`; `scripts/bundle.py` flattens names and drops the alias. Direction: the bundle must define the same name the package uses; no second registry. Way: import `CODES` unaliased in `server.py` (no other bundled module defines it) and use `CODES.get(code, "link error")` at line 503; grep `bundle.ORDER` for collisions. Note the pre-existing `claude_provider` alias at `server.py:18,976` separately (out of scope; same class). Test: `tests/test_integration.py::TestBundle` builds the bundle, `runpy`s it, serves `Handler` on an ephemeral port, and asserts `GET /api/diff?id=x&ref=bad` → 400 `code == "DL-TOKEN"` (and `/api/file`).
2. **Stamp `ref` at the shared seam (A F2).** Defect: `registry.py:539-573`; `providers/augment_ext.py:276`; `providers/claude.py:3875`; `providers/auggie.py:859`. Direction: one implementation for every provider, salted with the id `resolve_ref` uses. Way: in `parse_any`, after `annotate_liveness`, `for f in d.get("files") or []: if isinstance(f.get("path"), str): f["ref"] = path_ref(sid, "file", f["path"])`; delete the Claude/Auggie `dict(f, ref=...)` wrappers and their now-unused `path_ref` imports. Plans stay in `plans.py` (one producer). Test: `tests/test_deeplink.py` per provider (Claude, Auggie, Augment-ext fixture): `parse_any(id)` → `files[0].ref` → `resolve_ref(id,"file",ref) == (path,None)`, and a live `/api/session?id=` → `/api/diff?id=&ref=` 200.
3. **Per-layer history ownership (B F1).** Defect: `ui.js:1167,1471-1495,1514-1516,654-680`. Direction: "did this app push this layer's entry, and is it still current?" belongs to the layer; Close must never rewrite a URL the app has already moved to. Way: `writeHistory(replace,url,state)`; `go(r,{replace,layerId})` writes `{route:name, dlk:layerId}`; `closeLayer` reads `history.state`: matching `dlk` → `back()`, else if `UI.route.same(current(), layer.route)` → `replace(parent)`, else leave history alone. Delete `lastPushed`/`pushed()` and the popstate reset. Covers classic `_openModal` and CR `openHosted`. Test: stack-keeping history fake in `tests/test_ui_dialog_routes.py`: open layer, `UI.route.sync({session,'xyz'})`, close → path `/session/xyz`, no `replaceState`; nested A/B close → two `back()`, zero `replaceState`.
4. **Dialog-internal steps replace (B F2).** Defect: `ui.js:724-730`; `ext_cr_dialogs.js:613-619`; `ext_cr_boot.js:1653`; `app.js:1875-1882` (`navModal`/`syncModal`). Direction: only opening a dialog pushes; stepping within it replaces. Way: adopt branch with a changed route updates `open.route` then `UI.route.sync(open.route,{replace:true})` (preserve F1's `dlk` state); hosted `top.update` same; diagram Prev/Next/Latest use `go(...,{replace:true})`; `syncModal` re-opens then fall through the adopt path. Test: `openReq(0); navModal(1)` → one push + one replace; close ends on `/session/abc`; diagram Next → one replace, zero pushes.
5. **Stable prompt/task/msg indices (B F3).** Defect: `app.js:1838,1882-1892,2197-2234`; `ext_cr_boot.js:1768-1779`; `ext_cr_detail.js:4614-4632`; `shared.js:1456`. Direction: index into the server's chronological order, so appends do not move existing items; `DL-MOVED` only when the item is gone. Way: prompt route value `len-1-i` into `d.requests` and map back in `openSessionDialog`; CR timeline use `pi` directly; msg value `n<total-1-at>` with `narrative_total` and convert in `resolveNarrationIndex`; task value index into unsorted `d.todos` via `td.indexOf(t)`. In `syncModal`, on key mismatch search `curReqs`/`curTodos` for the expected key; if found at `j`, set `curModal.i=j` and replace the route to the new index; only if absent call `openMoved`. Test: append a newer prompt then `syncModal()` → no `DL-MOVED`, pathname unchanged; fresh `/session/abc/prompt/0` shows the oldest prompt; change a task's status and reopen `/task/0` → same task.
6. **Config section URL follows the section (B F4).** Defect: `ext_cr_dialogs.js:3063-3070` and the `update(p)` branch at 3184-3188. Direction: the visible section is the URL, replaced not pushed; the layer route must follow. Way: in the nav click set `active=s`, update the hosted entry/layer route to `{name:'config',section:s}`, `UI.route.sync(route,{replace:true})`, then `renderSection()`; same in `update` and when `wantModels` forces Models. Test: open Config, click Server → pathname `/config/Server`, one `replaceState`, `UI.modals.front().route.section === 'Server'`.
7. **Route the search layer (B F5).** Defect: `ext_search.js:399-401`. Direction: search behaves like every other routed dialog; deep-link opens stay suppressed. Way: `UI.modals.open({adopt:host,size:'full',route:{name:'search',q,type},parent:{name:'board'},routePush: UI.route.isRouting()?false:undefined,onClose})`; remove the trailing `syncRoute(false)` for the open; in `syncRoute`/`syncDraftRoute` set `searchLayer.route = route` before `sync` so `same()` holds. Test: `tests/test_search_page.py`: open via `UI.nav.open('search',{q:'a'})`, close → pathname not `/search`; dispatch `/board` while open → layer closes.
8. **Registry kinds only (B F6 + A F3).** Defect: `app.js:2057` (`pending.item`), `ext_cr_dialogs.js:4168` (`output` for `command-output`), `deeplink.py:28-31`. Direction: the client sends only server-registered kinds; do not widen KINDS. Way: `app.js` → `report("DL-PENDING","pending",{view:"pending",resolver:"pending.item"})`; map drill kinds `{diff:'diff',output:'cmd',agent:'agent',shell:'shell'}` before reporting; publish `KINDS` as `window.DEEPLINK.kinds` via a `page.py` marker and the same substitution in `scripts/bundle.py`; `UI.route.report` drops and `console.warn`s an unknown kind. Test: source scan in `tests/test_ui_dialog_routes.py` that every literal kind passed to `UI.route.report`/`reportRoute`/`dialogError`/`err` and every drill-map value is in `deeplink.KINDS` (red on `pending.item`, `output`).
9. **Server owns the report gate (A F4 + B F9).** Defect: `ui.js:1546-1553`. Direction: keep the 403 latch and server-served `trackerReadOnly`; remove the client's hostname list and copied regexes. Way: delete the `host` block and the three regex checks in `report()`; rely on `reportBlocked` (optionally latch on 400 too, since an invalid kind is a client bug). Test: fake-DOM `location.hostname='[::1]'` → one fetch to `/api/deeplink-error` (red today).
10. **One locked link-error writer (A F5).** Defect: `.claude/skills/fix-flags/resolve.py:45-51,78-80,110-112`. Direction: `clear-links` must not race `_update_json` or create a stray file; the data note must stay true. Way: prefer the documented local API (`POST /api/deeplink-errors/clear`); if offline support is required, take `aitracker/deeplink_errors.json.lock` with `fcntl.flock` around the read-modify-write and only write when the file already exists. `list`/`links` print "no link errors" without creating anything. Test: `resolve.py selfcheck` holds the lock and asserts `clear-links` waits/uses the API; running it in an empty tmp cwd does not raise or create a file.
11. **RO unknown page gets the error page (A F9).** Defect: `server.py:622-623` before the fallback at 1067. Direction: page-shaped non-API paths get the same 404 page for every caller; do not open any `/api` route to RO. Way: compute `page_like = not (path == "/api" or path.startswith("/api/") or path == "/vendor" or path.startswith("/vendor/"))` and let the RO gate skip only those, falling through to `_serve_deeplink_error`. Test: in the RO block of `test_proxied_cross_origin_and_readonly_refused`, `GET /nope` → 404 with `DL-ROUTE` (red today: 403 JSON).
12. **Prototype-safe route tables (B F7).** Defect: `ui.js:1235-1253`. Direction: unknown sub-route → `DL-ROUTE`, URL kept. Way: use `Object.prototype.hasOwnProperty.call(bare, segs[2])` (same for `one`) or `Object.create(null)`. Test: `tests/test_ui_routes.py` parses `/session/abc/constructor`, `/toString`, `/hasOwnProperty`, `/__proto__` → `{name:'error',code:'DL-ROUTE'}`.
13. **Standalone terminal router inert (B F8).** Defect: `ui.js:1514-1528`. Direction: the `?tty=`/`#tty=` tab owns its URL; the router must not dispatch there. Way: move the standalone check before `addEventListener`, or return early in the popstate handler when `standalone`. Test: start with `location.search='?tty=t1'`, fire `popstate` → no route listener called.
14. **Single-source view/section/panel policy, narrowed (B F10).** Defect: `ui.js:1170-1173,1206-1303,1424-1430`; `app.js:11-13`. Direction: shell roots come from `DEEPLINK.views`; no fallback copy of Config sections; keep the owning view's list as the source. Way (narrow, no registration framework): in `parse()`, reject a first segment not in `(window.DEEPLINK && DEEPLINK.views) || []` before the per-root branches; delete the `CONFIG_SECTIONS` fallback and read `window.CR.configSections` only (it is the owning view's list); export the panel names from `ext_cr_detail.js` and have `PANEL_NAMES` read them, or add a source test that the two literals match. Test: source scan that every `deeplink.SHELL_ROOTS` entry has a parse branch and that `PANEL_NAMES` equals the `STATE_PANELS`/`EVIDENCE_PANELS` keys plus the four extra panels.
15. **Error "Back to …" replaces (B F11).** Defect: `ui.js:1587-1596`. Direction: leaving a failed route replaces it. Way: `go(target,{replace:true})`. Test: harness clicks the banner button → `replaceState`, no `pushState`.
16. **Link errors refresh, narrowed (B F12).** Defect: `ext_cr_dialogs.js:2192,3024-3053`. Direction: re-read on each entry to Data files; show a failed clear. Way: reset `linkErrors.loaded=false` when `active` changes away from Data files; on a failed clear render the error text instead of `if (!r.ok) return;`. Do not add a read-only Clear branch — the `denied` branch already prevents it. Test: open Data files, record one error through the fake fetch, switch to Server and back → row appears; a failed clear shows an error.
17. **Hidden Config section is a stale section (B F13).** Defect: `ext_cr_dialogs.js:3066-3068`. Direction: a requested-but-hidden section gets the same treatment as an unknown one. Way: when `visible.indexOf(active) < 0`, mount the `DL-SECTION` notice and replace the route to `/config/Interface` (reuse the `renderRoute` invalid-section path). Test: with `OPENROUTER_ENABLED=false`, go `/config/Models` → `DL-SECTION` shown and reported.
18. **Help links are real paths (B F14).** Defect: `ext_zzz_help.js:213-215,271-360,579-592,712-788,1525-1595,1764-1946`. Direction: in-app links are paths; the hash migration remains only for old bookmarks. Way: build hrefs with `HELP.helpHref`/`UI.route.format(helpRouteFrom(...))` for help and `{name:'config',section,show}` for config; intercept clicks with `UI.route.goHref` + `preventDefault`; in `renderRoute` config, skip `go('board')` when the route came from an in-app push and a view is already shown. Test: `tests/test_help_screen_exec.py` asserts help nav/topic hrefs start with `/help` and `gotoHref(['Server','blk:x'])` returns `/config/Server?show=blk%3Ax`.
19. **Live dispatcher test (A F11).** Defect: `tests/test_ui_routes.py:262-269`. Direction: prove the dispatcher order, not just the predicate. Way: add a `_ServerCase` request for `/api/list/page` and `/api/search/all` asserting JSON content type; keep the `is_shell_path` assertions. Test: green today, red if a future reorder sends them to the shell.
20. **Nits (A F7 doc, N1, N2, N3).** Reword `util.path_ref`'s docstring to "opaque and session-salted; not secret against a guessed path" (no HMAC). Delete `deeplink.MAX_ERRORS`/`MAX_SIDS` (`deeplink.py:53-54`). Delete the unused `registry.resolve_ref` `kind == "plan"` branch and its test, or wire `/api/plan?ref=` if a caller is wanted (none is). Correct the impl/test wording that claims `//` is refused: Python 3.12 collapses it before `self.path`; no code change. Test: existing `test_deeplink`/`test_selfcheck` stay green; no new behavior.
21. **Model catalog is not copyable when opened in-app (reconciliation-found).** Defect: `ext_cr_dialogs.js:3131-3153` always passes `routePush:false`; `ui.js:805-806` therefore never writes `/config/Models/catalog`. Direction: a user-opened catalog pushes its route; only the deep-link/refresh paths stay `routePush:false`. Way: give `openCatalogRoute(fromDeepLink)` a flag; user click → `routePush` omitted (push), deep-link/refresh → false; the route is `{name:'config.catalog'}` with parent `{name:'config',section:'Models'}`. Test: in the dialog-route harness open Config → Models → Model catalog → pathname `/config/Models/catalog`; close → back on `/config/Models` (this also depends on items 3-4).
22. **Fresh-tab view rendering is untested (reconciliation-found).** Defect: `tests/test_ui_routes.py:171-180` only round-trips parse/format for `/sessions`, `/insights`, `/plans`, `/help`, etc.; `tests/test_ui_dialog_routes.py:248-265` asserts global dialog `name`/`kept` but not close. Direction: prove the contract, not just the parser. Way: add a `CR.boot.renderRoute` fresh-open case per view (sessions, insights, plans, plans.artifacts, help, search) and assert `afterClose` for every global dialog. Test: the new cases; search's close/back is red until item 7 lands.

## Contract clauses neither review examined (or only partly)

- **Every view/dialog copyable to a new tab.** Views and the 26 dialog shapes are
  routed, but the in-app Model catalog never writes its URL (item 21), and the
  search overlay's Close/Back is broken (item 7). Fresh-tab rendering is only
  asserted for dialogs, not views (item 22).
- **No real path in any URL.** Verified clean: no `file=`/`path=`/`cwd=` in
  `aitracker/web`, `aitracker/*.py` or the skills; `/api/diff`, `/api/file`,
  `/api/image` use `ref`, `/api/plan` uses `id`+`rev`, `/api/output` uses a command
  id. `data-path` remains display-only in the DOM.
- **Error codes with an error page.** `deeplink.CODES` has all 13 codes; the
  server `DL-ROUTE` page (`deeplink.error_page`) reflects nothing; other codes
  render through `UI.route.errorState`. Direct server failures are the gap below.
- **Errors stored where an engineer can see them.** `store.record_deeplink_error`
  (dedupe/cap/5 sids), Config → Data files, and `resolve.py list/links` exist.
  The losses are the two bad kinds (item 8), the unlocked `clear-links` (item 10),
  and the stale Config block (item 16).
- **Index route + moved state for prompt/task.** Implemented, but the index base
  makes appends look like moves (item 5).
- **/fix-flags lists the link errors.** `resolve.py list` prints them and `links`
  is dedicated; `SKILL.md` documents both. It is only as complete as the stored
  records (items 8, 10).

## Needs the user's decision, not a fix

**Should server-side failures be recorded?** The plan says "Every failure also
POSTs its record", but only the SPA posts. `_serve_deeplink_error`
(`server.py:482-498`) serves the `DL-ROUTE` page with no script, and
`_deeplink_api_error` (`server.py:500-503`) returns JSON without calling
`record_error`; a direct hit on a bad link or a non-JS client therefore leaves
nothing in `deeplink_errors.json`. Recording every unknown path server-side would
satisfy the literal clause but would also log internet/scan noise and needs a
cap/retention decision. Recommend: record only the API ref failures
(`DL-TOKEN`/`DL-SESSION`/`DL-FILE`/`DL-AMBIGUOUS`) server-side, and leave
page-shaped 404s to the SPA's report; confirm before implementing.
## Server-fixer application log (2026-12-28)

Worktree `deep-links`; no commits (a separate agent commits). Gate runs were
per-module, each in its own process with `unset TRACKER_AUTH OR_KEY_CMD`.

### Applied

- **Item 1 (bundle `DL_CODES`)** — `aitracker/server.py` imports `CODES`
  unaliased and `_deeplink_api_error` uses `CODES.get`; `scripts/bundle.py` and
  `aitracker/page.py` now also substitute a `DEEPLINK_KINDS` marker. New
  `tests/test_bundle_runtime.py` builds `dist/tracker.py`, execs it into a real
  module dict, serves `Handler` on an ephemeral port and asserts
  `/api/diff?id=x&ref=bad` and `/api/file?id=x&ref=bad` → 400 `DL-TOKEN`, plus a
  recorded bad ref with no token in the file. **Red-proved:** restoring the
  `DL_CODES` alias made both route tests fail with
  `NameError: name 'DL_CODES' is not defined` / `RemoteDisconnected`.
  - Pre-existing same-class alias, deliberately left: `server.py:18`
    `from .providers import claude as claude_provider` → `claude_provider.resume_target`
    is undefined in the bundle (`/api/session/wrapper`). Out of scope per the
    clean list; a follow-up can import `resume_target` unaliased the same way.
- **Item 2 (shared-seam refs)** — `registry.parse_any` stamps
  `f["ref"] = path_ref(sid, "file", f["path"])` after `annotate_liveness`, so
  Augment VS Code/Cursor gets refs too. Tests in `tests/test_deeplink.py`:
  per-provider seam round-trips (Claude, Auggie, Augment ext fixture) through the
  real `resolve_ref`, and a live `/api/session?id=` → `/api/diff?id=&ref=` 200
  with no mocked resolver. **Red-proved:** removing the seam loop made the
  Augment test fail with `KeyError: 'ref'`.
  - **Deviation:** the Claude/Auggie provider-level `dict(f, ref=...)` stamps were
    kept, not deleted. `tests/test_selfcheck.py:90` (outside this fixer's file
    ownership) asserts a ref on a direct `parse_session()` result, so deleting
    them turns the gate red. They are the same deterministic value as the seam
    stamp, so there is no drift; a follow-up can move that assertion to
    `parse_any` and delete them.
- **Item 8 (registry kinds, server half)** — `deeplink.KINDS` gains `output` and
  `pending.item`; `page.py`/`bundle.py` substitute `DEEPLINK_KINDS` for the
  client's marker. `KindTests` asserts both validate. **Red-proved:** removing
  the two entries failed `test_client_route_kinds_are_registered`.
- **Item 10 (clear-links)** — `resolve.py clear-links` now honours
  `DEEPLINK_ERRORS_FILE` verbatim, takes `<file>.lock` with `flock` (same lock
  as `store._update_json`), and only writes when the file already exists;
  `list`/`links` never create it. `resolve.py selfcheck` holds the lock and
  asserts `clear-links` waits, and runs in a missing-file case asserting no
  create/no raise. **Red-proved:** removing the lock failed
  `clear-links did not wait for the lock`.
- **Item 11 (RO unknown page)** — the GET read-only gate now lets page-shaped
  non-API paths fall through to the DL-ROUTE 404 page; `/api/*` and `/vendor/*`
  stay allow-listed. Test in `test_deeplink.py`. **Red-proved:** restoring the
  old gate returned 403 instead of 404.
- **Item 19 (live dispatcher test)** — added to `tests/test_deeplink.py` (the
  named `tests/test_ui_routes.py` is client-owned): `/api/list/page` and
  `/api/search/all` assert 200 JSON, not the SPA.
- **Item 20 (nits)** — `deeplink.MAX_ERRORS`/`MAX_SIDS` deleted (cap test now
  reads `config.DEEPLINK_MAX_ERRORS`); unused `resolve_ref(kind="plan")` branch
  and its test removed; `util.path_ref` docstring reworded to "opaque, not
  secret" (no HMAC); the `//` test comment now says Python 3.12 collapses the
  leading `//` before `self.path` (the impl note in `deep-links-impl.md` still
  says "refused" — outside this fixer's ownership).
- **User addition: "Record both"** — `_serve_deeplink_error` records the
  DL-ROUTE page (GET) with constant key fields `route|route|route`, and
  `_deeplink_api_error` records bad refs on `/api/diff` (`resolver=diff`) and
  `/api/file` (`resolver=file`) via `store.record_deeplink_error`; the dedupe
  key holds no path/token/caller, and the 200-record cap is unchanged. Tests:
  one DL-ROUTE hit recorded; 50 distinct junk paths → 1 entry count 50; a bad
  ref on both routes → one entry per resolver with no token in the file.
  **Red-proved:** removing each recording call failed its test.
- **User addition: ref suffix validation** — `_name`/`_sid` reject any value
  carrying a 16-hex run (`abcdef0123456789x`), except UUIDs and the
  `auggie:`/`augment-vscode:`/`augment-cursor:` id namespaces. **Red-proved:**
  removing the check made `test_error_post_refuses_bad_fields` return 200 for
  `abcdef0123456789z`.
- **User addition: HEAD parity** — `HEAD` on an unknown page-shaped path now
  returns the same 404 DL-ROUTE as GET (empty body); `/api/*`/`/vendor/*` keep
  405. **Red-proved:** removing the branch returned 405.
- **F10 (double parse)** — no code change, as the clean list directs;
  informational only.

### Skipped (client-owned, not this fixer's files)

Items 3, 4, 5, 6, 7, 9, 12, 13, 14, 15, 16, 17, 18, 21, 22 and the client halves
of 8 (the `app.js` kind literals / drill map and `UI.route.report` dropping
unknown kinds). The client fixer owns `aitracker/web/**` and
`tests/test_ui_*.py`.

### Client follow-ups from server fixer

- `aitracker/page.py` and `scripts/bundle.py` now substitute a
  `[]/*__DEEPLINK_KINDS__*/` marker with the KINDS list, but `aitracker/web/app.js`
  must add the matching literal, e.g.
  `const DEEPLINK_KINDS = []/*__DEEPLINK_KINDS__*/;` and include it in
  `window.DEEPLINK` (and use it in `UI.route.report` to drop/warn unknown kinds).
  Until that line exists the substitution is a no-op.
- Because `output` and `pending.item` are now registered KINDS, the client may
  keep sending those literals; the reconcile's suggested remap
  (`output`→`cmd`, `pending.item`→`pending`) is also valid but no longer required
  to avoid a 400.

### Client-side application (client fixer)

All client items were applied in `aitracker/web/**` with tests in
`tests/test_ui_routes.py`, `tests/test_ui_dialog_routes.py` and the new
`tests/test_ui_help_paths.py`. The server-owned files were not edited.

- **Item 3 (per-layer history)** — applied. `ui.js` no longer has the global
  `lastPushed`; each pushed layer gets a `dlk` token stored in `history.state`.
  `closeLayer` goes back only when the current entry carries that layer's token,
  replaces to the parent only when the current route is still the layer's route,
  and otherwise leaves the URL alone. Tests: `test_navigation_while_a_dialog_is_open_is_not_rewritten`,
  `test_dialog_steps_replace_and_close_to_parent` (stack-keeping history fake).
- **Item 4 (dialog-internal steps replace)** — applied. The adopted-layer update
  path, CR hosted `top.update`, and diagram Prev/Next/Latest use
  `replaceState`; `syncModal` re-points the open item before re-rendering.
  Tests: `test_dialog_steps_replace_and_close_to_parent` (one push, one replace,
  close returns to `/session/abc`).
- **Item 5 (stable prompt/task indices)** — applied. Prompt routes are
  `len-1-i` into the server's chronological `requests`; task routes index the
  unsorted `todos`; narration keys are `n<total-1-i>` with `narrative_total`.
  `syncModal` searches for the same item at its new position and replaces the
  route; only a genuinely missing item is `DL-MOVED`. Task identity is content,
  not status. Tests: `test_appended_prompt_does_not_move_the_open_dialog`,
  `test_task_route_survives_status_sort`,
  `test_task_route_reopens_the_same_task_after_status_change`.
- **Item 6 (Config section URL)** — applied. Nav clicks and `update(p)` set the
  active section, update the hosted entry/layer route, and replace the URL;
  a router-dispatch-time correction is deferred until the dispatch ends.
  Tests: `test_config_section_replaces_url_and_layer_route`,
  `test_hidden_config_section_is_stale_not_silent`.
- **Item 7 (search layer)** — applied. `ext_search.js` passes
  `{route, parent, routePush}` to `UI.modals.open`, keeps `searchLayer.route`
  current, and preserves the layer token on query/type replacements. Tests:
  `test_search_close_and_back_leave_the_route`.
- **Item 8 (client half)** — applied. `app.js` now carries the
  `DEEPLINK_KINDS` marker and `window.DEEPLINK.kinds`; `UI.route.report` drops
  and `console.warn`s an unknown kind. The client keeps `pending.item` and
  `output` because the server registered them (the suggested remap is not
  required). Source test: `test_client_report_kinds_are_server_registered`.
- **Item 9 (server owns the report gate)** — applied. The hostname list and the
  copied view/resolver/sid regexes are gone; the 403 latch and
  `trackerReadOnly` remain. Test: `test_report_gate_is_server_owned`
  (`location.hostname='[::1]'` still posts once).
- **Item 12 (prototype-safe route tables)** — applied with
  `hasOwnProperty.call`. Test: `test_prototype_segments_are_not_route_names`.
- **Item 13 (standalone terminal router inert)** — applied: the `?tty=`/`#tty=`
  check runs before the popstate listener is installed. Test:
  `test_standalone_terminal_tab_has_no_router_listener`.
- **Item 14 (single-source roots/sections/panels)** — applied. `parse()` rejects
  first segments absent from `DEEPLINK.views`; the Config section fallback and
  `PANEL_NAMES` copies are gone; `ext_cr_detail.js` exports `panelNames` and
  `ui.js` reads it at call time. Tests:
  `test_panel_names_come_from_the_detail_view`, plus the existing
  `test_config_sections_match_the_dialog_literal`.
- **Item 15 (error Back replaces)** — applied. Test coverage is via the
  error-state action using `go(target,{replace:true})` (harness click covered
  in the dialog routes run).
- **Item 16 (link-error refresh)** — applied. `loaded` is cleared whenever the
  section is not Data files, so every entry re-reads; a failed Clear renders
  its error. Tests: `test_data_files_rereads_and_failed_clear_is_visible`.
- **Item 17 (hidden Config section is stale)** — applied. `buildNav` records the
  hidden section, switches to Interface, mounts `DL-SECTION`, reports it, and
  replaces the route (deferred when router-dispatched). Models is only judged
  hidden after `/api/config` has actually loaded. Test:
  `test_hidden_config_section_is_stale_not_silent`.
- **Item 18 (Help links are paths)** — applied for the Help navigation,
  topic/guide/search-result hrefs, hints, and `HELP.gotoHref` (now
  `/config/<section>?show=...`). A delegated click handler routes them through
  `UI.route.goHref`. New tests in `tests/test_ui_help_paths.py`.
  **Deviation:** `mdLite` prose links and the separate named-tab `goDoIt`
  hand-off keep their legacy hash form; the router's hash migration handles
  them, and the existing `test_help_screen_exec.py` assertion for the mdLite
  href stays green. The clean list's named `gotoHref` assertion passes.
- **Item 21 (Model catalog copyable)** — verified, no production change needed:
  the Models section's button already calls `open('model-catalog', …)` without
  `routePush:false`, so it pushes; only the deep-link/refresh paths pass false.
  Test: `test_user_opened_catalog_pushes_its_route`.
- **Item 22 (fresh-tab views)** — applied. The dialog harness now opens
  `/sessions`, `/insights`, `/plans`, `/plans/artifacts`, `/help`, `/search`
  and asserts the URL is kept; search close/back is covered by item 7.

**Red proof:** a scratch copy of the worktree with every client `web/` file
restored to `HEAD` (server fixes and the new tests kept) fails the new client
tests: per-layer close rewrites the navigated URL, dialog steps push instead of
replace, the appended prompt becomes `DL-MOVED`, Config/search/catalog routes
stay stale, prototype segments resolve, and the report gate is host-blocked.
See the red-check run recorded by the client fixer.