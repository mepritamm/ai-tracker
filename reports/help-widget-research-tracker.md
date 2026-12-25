# Help widget & settings — read-only survey (ai-tracker)

Scope: where help lives today, how Config works, the SPA's views, how assets load, test conventions, constraints.
All paths relative to the ai-tracker checkout (`~/Documents/Projects/AIengg/ai-tracker`).

## 1. Existing help surfaces

**A real Help dialog already exists — but only in the Control Room ("next") UI.**

- `aitracker/web/ext_cr_dialogs.js:798` `renderHelp(payload)`; registered at `:4204` (`REGISTRY.help`). Tabs at `:790-796`:
  `Coverage`, `States`, `Keyboard`, `Terminal`, `Per-tool` (builders `:658`, `:729`, `:751`, `:762`, `:773`).
- Data driving it: `CAPABILITIES` (61 rows) `:537-568`, `STATE_ROWS` `:571`, `LEGEND_ROWS` `:596`, `PROVIDER_NOTES` `:618-623`,
  `HELP_SHORTCUTS` `:636-640`, `TERMINAL_REFERENCE` `:645-656`.
- Entry points: Control Room top-bar Help button `ext_cr_board.js:2523-2532`; `?` key `ext_cr_board.js:3227-3231`
  (gated by `isBoardActive()` `:3209-3221`, so only the board view); terminal overlay pill `ext_cr_term.js:140-141`, action `:309`;
  bridge `ext_cr_boot.js:503` `on('open:help', …)`.
- Extension seam: `CR.dialogs.addHelpShortcuts(rows)` `ext_cr_dialogs.js:642`, exported `:4240` — no caller today.
- **Classic UI has no Help and no settings entry.** `index.html` only has `#tryNext` ("Try the new experience", `index.html:119`)
  and `#classicInsights`. The classic sidebar/main view has no `?`, no gear, no config.
- Help content source-of-truth doc: `reports/drift2/04-coverage-and-help.md` (the older `reports/drift/…` differs);
  header comment `ext_cr_dialogs.js:7` cites `design_handoff_control_room/04-coverage-and-help.md` (not in the repo).

**Tooltips / hints**
- Native `title=` attributes only; no custom tooltip component and no `role="tooltip"`. Examples: `app.js:238-246` (resume/open),
  `:1472-1518` (badges, pin, rename), `:2026` (bell), `:2417`; top-bar `ext_cr_board.js:2506-2532`.
- Empty states: static `.empty` divs in `index.html` (`loading…`, `no flags yet`, `no notes yet`, `—`);
  `emptyState({title,body,icon})` `ext_cr_dialogs.js:169`; copy map `BOARD_EMPTY_COPY` `ext_cr_board.js:2722-2725`,
  fallbacks `:2762-2763`.
- Onboarding: first-run panel `buildFirstRun()` `ext_cr_boot.js:1222-1275`, one-shot via `localStorage['tracker.next.seen']`
  (`:1268-1270`), entry `wireEntryButton()` `:1277-1290`. No tour/hotspot system.

**Keyboard shortcuts (all ad-hoc `document` listeners, no registry)**
| Key | Action | Where |
|---|---|---|
| `?` | open Help (board view only) | `ext_cr_board.js:3227` |
| `Esc` | close top-most dialog | `ext_cr_dialogs.js:354-371` |
| `Esc` | close diff/msg modal + bg drawer | `app.js:3362` |
| `Esc` | close terminal split menu | `app.js:3408-3412` |
| `r` | refresh now | `app.js:3644-3652`; button `index.html:88`, `ext_cr_board.js:2513` |
| `j` / `k` | move tile focus (board) | `ext_cr_board.js:3240-3246` |
| `j` / `k` | previous/next session (detail) | `ext_cr_detail.js:2202-2207` |
| `t` | open terminal for focused tile | `ext_cr_board.js:3248-3252` |
| `⌘K` / `Ctrl+K` | search sessions | `ext_cr_board.js:2319-2323` |
| `⌘Z` / `Ctrl+Z` | undo session removals | `ext_cr_board.js:2179-2181` |
| `←`/`→` | prev/next in diff & message modals | `app.js:3636-3640` |
| `Enter`/`Space` | toggle card header, pending row, rail footer | `app.js:3634`, `:2976`, `:3011`; `ext_cr_board.js:1498-1500` |
| `Enter`/`Esc` | session search / detail search | `app.js:3623-3624` |
| Terminal keys | copy, Shift-select, Alt+Enter, Ctrl+Space, mouse | `TERMINAL_REFERENCE` `ext_cr_dialogs.js:645-656` |

**Docs that can seed help**: `README.md` "Terminal — on by default" (`:98`), "What it shows" (`:205`), "Control Room" (`:245`),
"Good to know" (`:423`), "Testing" (`:505`); `docs/remote-access.md`; `docs/design/tracker-improvements.md`;
`docs/features/tracker-improvements.md`; `reports/ui-normalisation-design.md`; `reports/local-orchestration-app-ui-patterns.md`.

## 2. Config / settings UI

**Control Room only.** `renderConfig(payload)` `ext_cr_dialogs.js:2063`; registry `:4207`; `buildChrome` `:407`.
Sections `:2075` and branch lines:

| Section | Line | Notes |
|---|---|---|
| Interface | `:2298` | theme, icon style/size, rail mode, folded cards, progress view, notifications+sound (client prefs) |
| Board | `:2366` | board tile count, poll cadence (client prefs) |
| Terminal | `:2404` | `TERM_THEME`, `TERM_RENDERER`, `TERMINAL`, `MAX_TERMS`, `EXTERNAL_TERMINAL`, `TERM_APP`, `TERM_ALLOW`, `BYPASS_PERMISSIONS` |
| Models | `:2472` | only when an OpenRouter key exists; `renderModelCatalog` `:1966`, ExtModels panels |
| Agents | `:2474` | `agentsBlock()` `:1526`, `resumeAllWidget` `:1441` |
| Usage | `:2476` | `usageBlock()` `:1761` (Claude plan, OpenRouter, Auggie) |
| Notifications | `:2479` | sound/desktop prefs |
| Server | `:2488` | gateway, launcher, key, retention/login, update, service, `serverRow` `:2148` |
| Tunnel | `:2564` | tunnel switch, read-only toggle, share URL |
| Data files | `:2728` | read-only paths for flags/titles/pins/notes |

Helpers: `cfgRow` `:921`, `segmented` `:937`, `toggleCtl` `:954`, `sliderCtl` `:965`, `readonlyField` `:975`,
`fetchServerConfig` `:991`, `postConfigValue` `:997`, tunnel fetch/post `:1012-1050`.
Navigation: `buildNav` `:2738`, `renderSection` `:2294`; live read on open merges `GET /api/config` over payload defaults.
Client-only prefs are `localStorage` keys in `CFG_PREF_KEYS` `:829-843` (`tracker.rail.mode`, `cr.boardTileCount`, …).

**Server side**
- `GET /api/config` `server.py:682` → `config.snapshot(overrides)` `config.py:820` returns `{value, overridden, restart}` per key.
- `POST /api/config` `server.py:1034`: allowlist `config.EDITABLE` `config.py:271-274`; secrets `SECRET_EDITABLE` `:278`
  (`OPENROUTER_API_KEY` only, local caller, never echoed); validators `VALIDATORS` `:389`; env fallback names `_ENV_NAME` `:423`;
  `RESTART_REQUIRED = {PORT, HOST, TERMINAL}` `:300`; live apply via `apply_overrides` `:794`.
- Tunnel: `GET /api/tunnel` `server.py:704`, `/api/tunnel/reveal` `:718`, `POST /api/tunnel` `:1117`, `/api/tunnel/ctl` `:1159`;
  `TUNNEL_EDITABLE` `config.py:884`.
- Other Config-fed routes: `/api/update|scheduler|service` `:636`, `/api/claude/auth` `:644`, `/api/models` `:654`,
  `/api/usage/*` + `/api/auggie/auth` `:255`, `/api/agents` `:626`, `/api/retention` `:601`, `/api/health` `:607`, `/api/prompts` `:566`.
- Writes are local-caller gated (`_local_caller`), read-only visitors 403; `GET /api/config` is in `_RO_GET_ALLOW` `:375-377`.

## 3. Main navigation / views

Two UIs share one page (mode in `localStorage['tracker.ui']`, `ext_cr_boot.js:1294+`).

**Control Room** — `state.view` `ext_cr_boot.js:264`, `showView` `:294-302`, `go(view,sid)` `:305`; slots built by board
`viewSlots()` `ext_cr_board.js:3404`, created `:884-889`.
1. `board` — `renderBoard` `ext_cr_board.js:2735`; rail `renderRail` `:1370`; top bar `buildShell` `:855`.
2. `sessions` — `renderSessionsView` `ext_cr_board.js:1697` (header/list/pager `:931-933`).
3. `detail` — `window.CR.detail = {mount, update}` `ext_cr_detail.js:2291`; j/k `:2202`.
4. `insights` — `window.CR.insights.load` `ext_insights.js:93` (spend, tokens, timeline, models).
Dialogs (overlay layer `#cr-dialogs-root`, `ext_cr_boot.js:283-286`): Help, Config, flags, manage-terminals, model/effort,
fork-lineage, rename, diff/output/agent/shell pop-outs, run-output, narration-diagram, agent-map (`REGISTRY` `:4203-4224`).
Terminal host `#cr-term-root` (`ext_cr_term.js`, `ext_vt.js`).

**Classic** (`index.html`): sidebar `renderSide` `app.js:1346`; detail `render` `app.js:2403` / `renderFor` `:1992`;
cards State/Activity in `index.html:145-205`; drawers `#bgdrawer` (agents/shells) and `#allflags`; modals `#diffmodal`,
`#msgmodal`; extension hosts `#ext_launch_side`, `#ext_launch`, `#ext_run`, `#ext_vt`. Classic "Insights" hands off to the
Control Room (`#classicInsights` → `CR.openInsights` `ext_cr_boot.js:902`).

## 4. Asset loading & test conventions

- `aitracker/page.py:11` `build_page()`: `index.html`, then `app.css` + every `ext_*.css` (sorted) into ONE `<style>` at
  `__CSS__`; `app.js` + every `ext_*.js` (sorted) into ONE `<script>` at `__JS__` (last tag in `index.html`).
  Markers substituted at build: `LIVE_WINDOW`, `LIST_POLL_MS`, `LIST_GAP_MS`, `LIST_STREAM_POLL_MS`,
  `HIDDEN_RECOVERY_MS`, `LIST_FAILURE_COUNT`, `LIST_SLOW_START_MS`, `TERM_TAB_HOSTS`, `<html data-term-theme>`.
- Consequence: one throw or a stray `*/` in any `ext_*` file silently blanks everything after it.
- Lazy vendor assets only: mermaid `app.js:1172-1175` (`/vendor/mermaid.min.js`); xterm `_loadXtermAssets` `ext_vt.js:1893-1910`
  (`/vendor/xterm.js`, `xterm.css`, `addon-fit.js`). `vendor/` holds exactly these four.
- Tests: stdlib `unittest`, run by `make check` (`python -m unittest discover -s tests`).
  - Build the real page: `_read_page()` → `page.build_page()`; extract the last `<script>` (`test_page_bundle.py:30-47`,
    `test_cr_topbar_layout.py:77`).
  - JS executed under Node when behaviour matters: `test_page_bundle.py` (load-time throw / bare `CR.*` assignment),
    `test_capability_table.py` (real bundle + DOM stub, opens `CR.dialogs.open("help", {})`, asserts rendered count).
  - Mostly string/CSS assertions on the built page: `assertIn(...)` on extracted script/CSS blocks
    (`test_cr_topbar_layout.py:403-476`, `test_page_css.py`).
  - Counts pinned: `test_capability_table.py:248` asserts `len(CAPABILITIES) == 61`; Help's Coverage stat derives from the
    same array (`helpCoverageTab` `ext_cr_dialogs.js:671`), so adding a capability row requires updating the test.
  - ~1300 tests; gate is slow and memory-hungry (`reports`/memory notes).

## 5. Constraints that shape a help feature

1. **Stdlib only, no build step, no new deps.** Any front-end code must be plain JS/CSS files in `aitracker/web/`;
   vendored assets need explicit approval and lazy loading (`.claude/rules/conventions.md` rules 2, 6).
2. **No outbound network.** Help cannot fetch remote docs/telemetry; content must be baked or served locally. The Help dialog
   already advertises "0 bytes leaving" (`ext_cr_dialogs.js:669-676`), which any new help must not break.
3. **Page baked at startup.** Editing `aitracker/**` or `web/**` needs `make serve` to appear; only `flags.json`/`titles.json`
   (and other app-owned JSON) are live. A server-served help JSON would be live only if the route reads it per request.
4. **Server owns policy, client renders it** (conventions rule 5). Shell/UI state drives show/hide; the client must not
   re-derive thresholds. Capability/provider/state lists currently live JS-only and are pinned by tests — a Python
   self-check or a server route would be the consistent evolution.
5. **Read-only / tunnel visitors.** Help and Config are reachable in the Control Room; writes are local-only and 403'd
   server-side. Help must not reveal local paths, usernames or `config.json` values (Data files section shows paths only).
6. **Help must not drift from shipped behaviour** — the existing design doc (`reports/drift2/04-coverage-and-help.md`) and
   `tests/test_capability_table.py` exist precisely for that; new tabs/shortcuts need a matching test or derivation.
7. **Single script/style tag.** New files must be named `ext_*.js` / `ext_*.css` to be picked up (sorted), must not rely on
   load order beyond that sort, and must not introduce a load-time throw.
8. **Classic parity is a choice, not automatic.** Any help/settings surface added to the Control Room is invisible in classic;
   the classic header only offers "Try the new experience".
