# Deep links — leg 1 (server) implementation

Worktree: `.claude/worktrees/deep-links`, branch `deep-links`. Plan:
`~/.claude/plans/7a0a059a-0341-4d66-843f-343b2e2d61fa-drafts/plan-for-review.md`.
Research: `reports/deep-links-research.md` (+ addendum). Gate for this leg: only the
test modules touched/added; the full `make check` runs once at the end of the whole plan.

## Contract (verbatim) and discharge

> User: "I would want to have different url for each of the coomponent and features for this app, like how we have implemented help, such that we can copy that url and use it in a different tab"

- **Leg 1 discharge:** shell paths serve the app for every known view root, so each
  component URL resolves server-side; the client router that maps them is leg 2.
  Verdict: **discharged for the server half** (shell 200 + HEAD + RO allow-list +
  page markers); the per-component URL table is leg 2.

> Route style: "Real paths"

- **Leg 1 discharge:** `_is_shell_path` on the raw path, first segment in
  `SHELL_ROOTS`, no urlsplit/decode, `//`/`..` refused, trailing `/` accepted.
  Verdict: **discharged** (server).

> Dialogs: every dialog gets a deep link, with the stale-id handling researched and planned

- **Leg 1 discharge:** the server supplies the opaque `ref` tokens and resolvers
  (`path_ref`, `registry.resolve_ref`) and the error-code registry the dialog
  routes will use; the dialog routes themselves are leg 3. Verdict: **discharged
  for the server half**.

> "any real path in that api query must be avoided since thats a risky spot and hampers the app's security; so anything like must be hashed out; with an error code registered and an error page; the error code is then stored where the error has actually occurred where an real engineer can have a look. See how we have implemented the flags.json and other similar stuffs"

- **Leg 1 discharge:** `util.path_ref(sid, kind, path)` (16 hex of sha256), `ref`
  on `files[]` and plan rows, `registry.resolve_ref`; `/api/diff` and `/api/file`
  take `ref` (old path params kept only where leg 2 still needs them — see below);
  `deeplink.CODES`; the `DL-ROUTE` error page; `store.record_deeplink_error` into
  gitignored `aitracker/deeplink_errors.json` via `_update_json`, dedupe
  code|kind|view|resolver, cap 200, never a path/token; GET/clear local-only.
  Verdict: **discharged**.

> Prompt/task: "Index route + moved state"

- **Leg 1 discharge:** `DL-MOVED` is registered in `CODES` with its message; the
  route/state itself is leg 3. Verdict: **discharged for the registry**.

> /fix-flags: "Yes", it also lists the link errors

- **Leg 1 discharge:** `GET /api/deeplink-errors` + clear exist and the file is
  readable directly like `flags.json`; the `/fix-flags` skill wiring is leg 3.
  Verdict: **discharged for the server half**.

## 3-leg breakdown

- **Leg 1 — server (this leg):** `aitracker/deeplink.py` (CODES, shell-path view
  list, `record_error`, read/clear helpers), `util.path_ref`, `ref` on the shared
  detail shape (Claude `files[]` + plan rows; Auggie emits none), server-side
  `registry.resolve_ref`, `server.py` shell paths/HEAD/RO allow-list/404s/
  `DL-ROUTE` page/`/api/deeplink-error`(s)/`/api/diff`+`/api/file` `ref`,
  `page.py` markers (`window.DEEPLINK`), `.gitignore`, conventions rule-6 data
  note, tests.
- **Leg 2 — client router + views:** `UI.route` in `ui.js`, hash migration,
  `UI.modals.open({route})`, view/panel/section routes, `UI.route.errorState`,
  `/api/diff`+`/api/file` callers move to `ref`.
- **Leg 3 — dialogs + /fix-flags:** every dialog route, stale-id states
  (`DL-MOVED` prompt/task etc.), the Config → Data files "Link errors" block,
  `/fix-flags` lists link errors, help topic + drift test.

## Decisions

- `/api/diff` and `/api/file`: **keep the old `file=`/`path=` params working**
  (deprecated, same guards) because leg 2 has not moved its callers yet
  (`shared.js:1198/1202`, `ext_cr_boot.js:607/671`). `ref=` is accepted and
  preferred. Leg 2 must remove the path params once its callers are switched;
  the plan's test "refuse file=/path=" lands then.
- Error-code registry is the single source: `page.py` substitutes it; JS holds no
  copy.

## Progress log

- (start) durable file opened; reading server/util/store/plans/providers/page/tests.
- Implemented `aitracker/deeplink.py`: `CODES` (13), `SHELL_ROOTS`, `KINDS`,
  `is_shell_path`, `error_page`, `validate`, `record_error`, `list_errors`,
  `clear_errors`. Store writes are `store.record_deeplink_error` /
  `store.clear_deeplink_errors` through `_update_json` into
  `aitracker/deeplink_errors.json` (config `DEEPLINK_ERRORS_FILE`,
  `DEEPLINK_MAX_ERRORS=200`, `DEEPLINK_MAX_SIDS=5`).
- `util.path_ref(sid, kind, value)` = first 16 hex of
  sha256(sid NUL kind NUL value). Emitted as `ref` on `files[]` for BOTH
  providers (Auggie does emit paths — contrary to the plan's parenthetical) and
  on `plans.build` / `plans.row` / `list_plans` rows.
- `registry.resolve_ref(sid, kind, ref)`: format check -> DL-TOKEN, session
  missing -> DL-SESSION, scans that session's own files / `plans.index()`,
  no match -> DL-FILE/DL-PLAN, >1 distinct value -> DL-AMBIGUOUS.
- `server.py`: `_send_html` (shared HTML response), `_serve_deeplink_error`
  (DL-ROUTE page, no path reflection), `_deeplink_api_error`; do_GET shell
  branch after auth/RO, raw-path `_is_shell_path` (no urlsplit/decode, `//` and
  `..` refused, trailing `/` ok), RO gate passes shell paths, `/api/*` and
  `/vendor/*` keep plain 404, everything else gets the DL-ROUTE page; do_HEAD
  mirrors GET for `/` + shell (headers only, empty body), other HEAD 405;
  `GET /api/deeplink-errors` local-only; `POST /api/deeplink-error` and
  `POST /api/deeplink-errors/clear` local + non-read-only; `/api/diff` and
  `/api/file` accept `ref` (old `file=`/`path=` kept for leg 2).
- `page.py`: `DEEPLINK_CODES_MARK` / `SHELL_ROOTS_MARK` substituted like
  LIVE_MARK; `web/app.js` exposes `window.DEEPLINK = {codes, views}`.
  `scripts/bundle.py` includes `deeplink.py`, substitutes the same markers, and
  gained `html` in its flattened imports.
- `.gitignore` + conventions rule-6 data note landed verbatim.
- Tests: new `tests/test_deeplink.py` (32 tests with test_selfcheck) and
  `DeepLinkRefTests` in `tests/test_selfcheck.py`. Red-proof rounds (each
  reverted, watched fail, restored):
  1. shell branch + HEAD -> 3 failures (405/404).
  2. DL-ROUTE page -> 1 failure (plain 404, no code).
  3. page markers -> 1 failure (`{}` != CODES).
  4. provider + plan refs -> 2 KeyErrors.
  5. resolver -> 3 failures (round-trip/forged/malformed/ambiguous).
  6. validation + cap -> 5 failures (ValueError not raised, 200 != 400,
     cap).
  7. `/api/diff` + `/api/file` ref -> 1 failure (404).
- Green runs: `tests.test_deeplink tests.test_selfcheck` (32), plus
  `test_tunnel_readonly test_page_bundle test_ui_modules test_links_liveness
  test_agent_cache test_auggie_drilldown test_plans` (223) and
  `test_integration test_local_host_routes test_post_origin_guard
  test_path_traversal_shared_seam` (163). Bundle builds; markers substituted;
  `dist/tracker.py` is gitignored and left uncommitted.
- Commit: `8099141` on branch `deep-links` (full gate ran in the commit hook
  and passed; the first attempt was blocked by `test_cr_agent_map_ui`, which
  anchors on app.js's original first 200 bytes — the DEEPLINK globals now sit
  below that anchor). Not pushed: the orchestrating session owns branch-sync
  and the push after the remaining legs.

## Leg 2 (client router + views)

### Router API (`window.UI.route`, defined in `ui.js`)
- `parse(pathname, search) -> route` — pure; decodes each segment in
  try/catch, a bad escape or query escape is `{name:'error', code:'DL-ESCAPE'}`.
  Routes: `board` (`/`, `/board`), `sessions` (`/sessions[?q=]`), `session`
  (`/session/<sid>`), `session.panel` (`/session/<sid>/panel/<name>`),
  `insights`, `plans`, `plans.artifacts`, `config` (`/config/<Section>[?show=]`),
  `config.catalog`, `help`, `help.topic`, `help.guide`, `help.search`, plus the
  global/dialog route shapes leg 3 renders (`flags`, `terminals`, `term`, `new`,
  `new.folder`, `pending`, `pending.item`, `session.diff|cmd|agent|shell|msg|
  prompt|task|plan|artifacts|agents|diagram|lineage|image|cost|rename|model|
  effort|run`).
- `format(route) -> '/…'` — every segment through `encodeURIComponent`, query
  through the same; no real path is ever emitted.
- `go(route, {replace}) -> route` — push (default) or replace, then dispatch.
- `replace(route)`, `sync(route, {replace})`, `back()`, `pushed(route)` —
  `sync` is what app navigation calls (no-op while the router is dispatching or
  before boot); `pushed`/`back` let a dialog close return to the entry the app
  pushed.
- `start()` — installs the single `popstate` listener, migrates `#help`/`#config`
  to paths with `replaceState`, canonicalises once, dispatches. `?tty=`/`#tty=`
  standalone terminal tabs are left alone.
- `on(fn)`, `current()`, `same(a,b)`, `isRouting()`, `suppress(fn)`.
- `migrateHash()`, `fromHash(hash)`, `fromHref(href)`, `goHref(href, opts)`.
- `validPanel(name)`, `validSection(name)`, `panels`, `sections()`.
- `checkSession(sid) -> Promise<bool>` (list hit, else `/api/session`).
- `report(code, kind, {sid, view, resolver})` — deduped; skipped for
  `trackerReadOnly`, non-loopback hosts and after a 403.
- `errorState(code, back)`, `mountError(host, code, back)` — a `UI.banner`
  error whose text is the code + `window.DEEPLINK.codes[code]`, with a
  `UI.button` "Back to <parent>"; all text through `textContent`.

Leg 3's `UI.modals.open({route, parent, routePush:false})` is already wired in
`ui.js`: opening pushes the route (unless `routePush:false`, used when the
router itself opened the dialog from a deep link); closing calls
`UI.route.back()` when the app pushed that route, else
`UI.route.replace(parent)`.

### Routes landed
- `/`, `/board`, `/sessions[?q=]`, `/session/<id>`, `/session/<id>/panel/<name>`,
  `/insights`, `/plans`, `/plans/artifacts`, `/config/<Section>[?show=]`,
  `/help`, `/help/topic/<id>`, `/help/guide/<id>[/<step>]`,
  `/help/search?q=`. The router also parses the dialog/global shapes above;
  their rendering is leg 3.
- `ext_cr_boot.go()`/`showView()` sync the URL; `UI.nav` session + panel, Config
  dialog opens and Plans tab changes sync too. Sessions search uses
  `replaceState`; view/panel/section changes use `pushState`.
- `app.js start()` only restores `localStorage.sid`/the saved search on bare
  `/`; a real path wins. Classic `pick()` syncs `/session/<id>`.
- Hash migration runs in `UI.route.start()` before the first route render; the
  `hashchange` listener (`routeFromHash`) remains as fallback. All programmatic
  `location.hash` writes are gone (grep clean); anchors still work through the
  fallback.
- `ext_vt.js` standalone tab URLs (and the matching ext_cr_term/ext_launch
  builders) now start at `/?tty=...`, so a terminal tab never inherits a
  session path. `#tty=` parsing is untouched.

### No raw path in a URL (security)
- `shared.js openDiff`, `ext_cr_boot` drill handler, `ext_cr_dialogs` drill
  payload and `ext_cr_detail` file rows now use `ref` (`data-ref` +
  `data-path`; the path is display-only). Server `/api/diff` and `/api/file`
  accept only `id` + `ref`; the `file=`/`path=` params were deleted. A request
  without a valid ref is `DL-TOKEN` (400) before any filesystem access.
- Tests updated: `test_deeplink`, `test_auggie_drilldown`, `test_tunnel_readonly`,
  `test_openrouter_key_route`, `test_integration`, `test_cr_diff_expand_newtab`.

### Stale links
- Missing session → sessions list with `DL-SESSION`, URL kept, one report.
- Unknown panel → session detail with `DL-ROUTE`, URL kept, one report.
- Unknown Config section → Config's first section with `DL-SECTION`, URL kept,
  one report.
- Bad escape / unknown root → board with `DL-ESCAPE`/`DL-ROUTE` (unknown roots
  are normally the server's 404 page).
- Reports go to `POST /api/deeplink-error` with fixed view/resolver names, never
  the segment text.

### Tests + red-proof
- New `tests/test_ui_routes.py` (Node, `test_help_screen_exec` style): 24
  parse/format round-trips incl. `auggie:`; hash migration; boot replace/go
  push/sync replace; popstate; `<img onerror>` and `..%2f` stay one id and
  render no element; source scans for the router surface, no `path=`/`file=`
  API URL, and the Config section list matching the dialog literal.
- `tests/test_help_screen_exec.py` updated for real-path `HELP.open`
  (`/help/topic/config%3Aterminal`, `/help/topic/view%3Adetail`).
- Red-proof rounds (each reverted, watched fail, restored):
  1. `UI.route.format` broken -> 15 `test_ui_routes` failures (round-trip,
     XSS/one-id).
  2. Hash migration write pointed at `/` -> migration test red.
  3. `/api/diff` raw `file=` fallback restored -> `test_deeplink` red
     (200 != 400).
  4. `ext_cr_boot` `/api/file?id=&ref=` reverted to `?path=` ->
     `test_cr_diff_expand_newtab` red.
- Green runs after restore: `tests.test_ui_routes tests.test_deeplink
  tests.test_cr_diff_expand_newtab` (45), plus the touched server/UI modules.
  Full `python -m unittest discover -s tests`: 5717 tests, 4 failures — two
  were the old terminal-tab URL assertions (now updated to `"/?tty="`) and two
  are order/load-flaky (`test_update` process-group kill, `test_wrapper_health`
  config isolation) that pass individually and in their full modules (449).
  A final targeted run over every touched module: 972 tests, OK.
- Load-time JS check: `node --check` on all 12 touched `web/*.js` files, plus
  the full assembled bundle executed under the Node fake-DOM harness
  (`test_ui_routes`, `test_help_screen_exec`) with no load-time throw.

### Commit
- `849f396` on branch `deep-links`.

## Leg 3 (dialogs + /fix-flags)

### Dialog routes wired
- Session dialogs: `diff` (ref), `cmd` (id), `agent` (aid), `shell` (id),
  `msg` (narration key), `prompt` (index), `task` (index), `plan` (ref +
  optional `rev`), `artifacts`, `agents` (agent map), `diagram` (index),
  `lineage`, `image` (ref), `cost`, `rename`, `model`, `effort`, `run` (job).
- Global dialogs: `config.catalog`, `flags`, `terminals`, `term/<tty>`, `new`,
  `new/folder`, `pending`, `pending/<id>`. Login maps to
  `/config/Server?show=claude-login` (the route handler translates the anchor
  to `blk:claude-login`; no login terminal is opened).
- Every dialog opens through `UI.modals.open({route, parent, routePush})`: the
  CR hosted dialogs pass the payload route through `openHosted`, classic
  `_openModal` passes it, and `openModal` dedupes a re-rendered adopted overlay
  so a 2s poll cannot push the same route twice. A route change closes the
  dialog that belongs to the old URL (`closeAll({silent:true})`); opening the
  same route is a no-op.
- Classic command/shell/agent modals now open through `_openModal` instead of
  setting `#msgmodal` display directly.
- File and plan URLs carry only the server-issued `ref`; prompt/task use their
  index and the `DL-MOVED` state (identity captured at open, checked on the
  next poll). Action dialogs open their form only: model/effort have no
  `onPick`, rename is disabled on a read-only page, `/new` only opens the
  picker, and `/run/<jobId>` only views an existing job.
- Stale handling: malformed refs `DL-TOKEN`; missing file/plan/item
  `DL-FILE`/`DL-PLAN`/`DL-ITEM`; collision `DL-AMBIGUOUS`; missing plan rev
  `DL-REV`; prompt/task index changed `DL-MOVED`; terminal/job gone
  `DL-ENDED`; pending item gone `DL-PENDING`; missing session `DL-SESSION`;
  unknown Config section `DL-SECTION`. The URL is kept, the code renders in
  the dialog or parent, and `UI.route.report` records it once (skipped for
  read-only/non-loopback pages).

### /fix-flags
- `resolve.py list` now prints open flags plus `aitracker/deeplink_errors.json`
  records; new `links` and `clear-links` commands. `SKILL.md` documents the
  triage (stale target vs router bug) and the local API equivalents.

### Config / Help
- Config → Data files has a "Link errors" block (local-only
  `GET /api/deeplink-errors`, clear via `POST /api/deeplink-errors/clear`).
- `help_content.py` gains a `concept:deep-links` topic; the existing help
  drift tests cover it.

### Tests
- New `tests/test_ui_dialog_routes.py` (Node fake-DOM harness): 18 session
  dialog routes + 8 global dialog routes open with the route, keep the URL and
  close to the parent; stale ref/index cases assert `DL-FILE`, `DL-MOVED`,
  `DL-PLAN`, `DL-REV`, `DL-ENDED`, `DL-PENDING`; in-app open pushes and close
  goes back; no action POST is made; source scans assert no dialog route is
  built from a filesystem path.
- Red-proof rounds (reverted, watched fail, restored):
  1. `openSessionDialog` disabled -> 18 dialog-route failures.
  2. `DL-MOVED` changed to `DL-NOPE` -> stale prompt/task failure.
  3. `dialogError` code changed to `DL-NOPE` -> stale diff failure.
  4. `closeLayer` route handling disabled -> 18 close-to-parent failures.
- Green: `tests.test_ui_dialog_routes tests.test_ui_routes tests.test_ui_modules
  tests.test_cr_modal_stack tests.test_help_content tests.test_deeplink
  tests.test_help_screen_exec tests.test_plan_control_room
  tests.test_cr_dialogs_config_exec tests.test_cr_agent_map_ui
  tests.test_ui_primitives tests.test_classic_markdown_and_links
  tests.test_session_isolation` (257 + 53).
- Load check: `node --check` on all nine touched `web/*.js` files; the
  assembled bundle executes under the Node fake-DOM harness with no load-time
  throw (`test_ui_routes`, `test_ui_dialog_routes`, `test_help_screen_exec`).

### Contract verdict
- Every dialog in the plan's list is routed (26 route shapes). Login is
  intentionally not routed (terminal side effect) and resolves to Config
  Server with the button highlighted. No clause of the leg-3 scope is left
  undischarged.

### Base sync (board-search landed)
- Rebased the solo deep-links branch onto personal/main 5737a37 (board-search)
  via the branch-sync skill; all 3 commits replayed, new HEAD 6a692db.
- One conflict, `aitracker/server.py` import block: kept deep-links'
  `resolve_ref` + `.deeplink` CODES/error helpers and board-search's
  `list_page`, `search_everything`, `_search_everything`. Both features
  verified by grep (`UI.route`, `REF_RE`, `ext_search.js`/`.css`,
  `#search-root`, `BOARD_INITIAL`/`BOARD_PAGE`, `X-Board-Initial`/
  `X-Board-Page`/`X-List-More`, `/api/list/page`, `/api/search/all`).
  `tests/test_ui_modules.py` MANIFEST/REGION_MAP auto-merged with both
  sides' entries.

### Search view route
- `/search?q=&type=` joins the router: `search` added to the server's shell
  view roots in `aitracker/deeplink.py` (`window.DEEPLINK.views` reads it —
  no JS duplicate). `ui.js` parses/formats the path; `ext_cr_boot.js`
  `renderRoute` opens the shared search page via
  `UI.nav.open('search', {q, type})`; `ext_search.js` uses `UI.route.sync`
  (pushState) on open and `{replace:true}` (replaceState) for submit/Enter,
  type chips and draft typing. Router-driven opens are suppressed so a
  deep-linked q/type survives.
- Shell fallback: `server.py` serves the SPA only for `/` or shell roots;
  `/api/list/page` and `/api/search/all` have first segment `api` and fall
  through to their API handlers (asserted in `tests/test_ui_routes.py`).
- Red-proof: reverting only the `ui.js` search route registration gave
  `AssertionError: 'error' != 'search'` (FAILED, 1 failure); restored →
  13 tests OK.
- Targeted gate after the sync, each module in its own process:
  `tests.test_ui_routes` (13), `tests.test_ui_dialog_routes` (7),
  `tests.test_deeplink` (16), `tests.test_ui_modules` (26),
  `tests.test_search_page` (16), `tests.test_list_paging` (12) — 90 tests
  OK; `node --check` clean on all 13 touched `web/*.js` files.
- Commit-gate note: the full hook gate exposed a pre-existing hermeticity bug
  in `tests/test_models_write.py` — `run_wrapper` copied `os.environ` into the
  child, so a tracker-launched shell's `OR_KEY_CMD` (the real saved key) beat
  the test's `KEYCMD_DEFAULT` sentinel. Fixed by dropping
  `OR_KEY_CMD`/`OPENROUTER_API_KEY` from the child env in `run_wrapper` and
  `test_first_run_keeps_caller_umask`; red (real-key hash) → green, module
  30 tests OK both with and without the tracker env.

## Review fixes committed + synced

- Review-fix commit `d6a54a8` on `deep-links` (per-dialog history tokens,
  step replaceState, stable indices, Config/search routes, bundle NameError
  + runtime route coverage, shared-seam ref for all providers, KINDS served
  to the client, server-side error recording, HEAD/read-only parity, the
  clear-links lock).
- `git fetch personal`; `git rebase personal/main` → already up to date, no
  conflicts. Base SHA `5737a3732cd57a858fe0507cee6a67f4a74af144`; HEAD after
  the fix commit `d6a54a8f677b7206415bbd0ee8a96da7bc572823` (unchanged by the
  sync). Post-sync gate skipped per the session rule (gates run only inside
  `/tracker-push`).
- Targeted modules before the commit: `tests.test_deeplink` 22 OK,
  `tests.test_ui_routes` 17 OK, `node --check aitracker/web/app.js` clean.
  `deeplink_errors.json` (aitracker/, dist/) confirmed gitignored; review
  reports left untracked.
