# Help widget & settings — technical plan (ai-tracker)

Status: PLAN ONLY — no code written. Inputs: `reports/help-widget-research-reference-app.md`,
`reports/help-widget-research-tracker.md` (claims re-verified below against the code on `main` @ `c13adbc`).
Shape: `/tracker-gap` — land at the shared seam (one manifest, one dialog, one key handler), ship a test that
goes red for every drift it guards, keep `make check` green.

## 0. The one-paragraph answer

Do not build a second help system. ai-tracker already has a Control Room Help dialog (`renderHelp`,
`aitracker/web/ext_cr_dialogs.js:798`) with five hard-wired tabs. Turn it into the local orchestration app's two-pane guide
(topic nav on the left, content on the right) driven by **one JS manifest** (`HELP_TOPICS`, new file
`aitracker/web/ext_cr_help.js`) that has one topic per view and per Config section, plus the five existing
reference tabs as topics. Then make it **contextual** (the top-bar Help button, a global `?` key and a small
`?` per Config section all open the topic for where you are), **deep-linkable** (`#help/<topic>`), and
**searchable** (client-side over topics + shortcuts + capability rows). Optional last phase: local-orchestration-app-style
one-line first-visit page hints with a Config → Interface "Help" block to turn them off / show again.
What we deliberately do NOT copy from the local orchestration app: the hand-kept duplicate nav (ours is drift-tested against the
real `showView` views and Config `sections`), 108 markdown files fetched at runtime, the intro tour, and
state-only (non-linkable) open.

## 1. What is there today (verified)

| Fact | Where (verified) |
|---|---|
| Help dialog, 5 tabs `coverage/states/keyboard/terminal/per-tool` | `HELP_TABS` `ext_cr_dialogs.js:790-796`; `renderHelp(payload)` `:798-827`; already honours `payload.tab` (`:807`) |
| Data reused by Help | `CAPABILITIES` `:537` (61 rows, `[id,label,owner]`), `STATE_ROWS` `:571`, `PROVIDER_NOTES` `:618`, `HELP_SHORTCUTS` `:636-639`, `TERMINAL_REFERENCE` `:645-656`; `addHelpShortcuts` `:642` (exported `:4240`, no caller) |
| `HELP_SHORTCUTS` is **incomplete** — 4 rows (`? Esc ⌘K r`) | `:636-639`. Missing: board `j/k/t` (`ext_cr_board.js:3240-3252`), detail `j/k` (`ext_cr_detail.js:2206-2207`), `⌘Z` undo (`ext_cr_board.js:2179-2181`). This is live drift today. |
| `?` only works on the board grid | `bindKeyboard` `ext_cr_board.js:3222-3231`, gated by `isBoardActive()` `:3208-3218` |
| Help opens with no context | bridge `ext_cr_boot.js:503` `on('open:help', function () { dialog('help', {}); })`; top-bar button `ext_cr_board.js:2527-2530` emits `open:help` with no payload |
| Top bar is persistent across views | `buildShell` comment, `ext_cr_boot.js:266-274`; so one Help button serves every view |
| Views | `showView` `ext_cr_boot.js:296-303`: `board`, `sessions`, `detail`, `insights` |
| Config sections | `renderConfig` `ext_cr_dialogs.js:2063`; `var sections = [...]` `:2075`; `renderSection` `:2294`; `buildNav` `:2738`; already honours `payload.section` (`:2082`) |
| Client prefs | `CFG_PREF_KEYS` `ext_cr_dialogs.js:832` (research said `:829`); "Reset to defaults" clears every key in it (`:2793`) |
| Dialog stack | `open(name, payload)` `:444` — same-name topmost dialog gets `update(payload)` instead of a second copy; entries carry `onClose`; `topName()` exported |
| Markdown renderer | `app.js:398` `md(s,safe)`, `:427` `mdSafe`; exposed to modules as `ctx.markdown` (`ext_cr_boot.js:463-467`, `:484`) |
| No hash routing anywhere | only `ext_vt.js:4337` reads `#…tty=` (standalone terminal tab only) |
| Bundling | `page.py:12-33`: `app.js` + sorted `ext_*.js` into one `<script>`; `ext_cr_help.js` sorts after `ext_cr_dialogs.js`, before `ext_cr_term.js` |
| Classic UI has no Help/Config | `index.html` header (lines ~80-120): theme, bell, refresh, flags, `#tryNext`; `#cr-dialogs-root` is built inside `#nextRoot` (`ext_cr_boot.js:276-288`), hidden in classic |
| Tests | Node exec + DOM stub: `tests/test_capability_table.py` (`_JS_HARNESS`, `_JS_TAIL`, `_run_node`), `tests/test_cr_dialogs_config_exec.py`; both **skip when `node` is absent** |

## 2. Decisions (with the YAGNI cuts stated)

| # | Question | Decision | Why |
|---|---|---|---|
| D1 | One manifest? | Yes: `HELP_TOPICS` in new `ext_cr_help.js`, keyed by **surface** ids (`view:board`, `config:terminal`, `ref:keyboard`…). Reuses `CAPABILITIES` by id, `HELP_SHORTCUTS` by key — never re-types them. The local orchestration app's single manifest is its best idea; its hand-kept copy of the nav is its worst. Ours is checked against the real code. |
| D2 | Drift guard | A **Python-only** test (no Node, so it never silently skips) parses the real `showView` views and the Config `sections` literal and fails if any lacks a topic, and parses every bound single-char key and fails if it is missing from `HELP_SHORTCUTS`. | Exactly the failure the local orchestration app has (`settings-augment` missing, an orphan page). |
| D3 | Contextual open | Each surface carries `data-help-topic`; the top-bar Help button and the `?` key read the topmost one (topmost dialog panel, else the visible view slot). Config gets a small `?` button per section header. | One resolution rule instead of N buttons wired to N topics. |
| D4 | `?` key | Global (Control Room), moved out of the board-only handler into `ext_cr_boot.js`. Skips typing targets and terminals. | Today it silently does nothing outside the board. |
| D5 | Deep link | `#help` / `#help/<topic>`; Help writes the hash with `history.replaceState` on open/topic change and clears it on close; a `hashchange` or boot with that hash opens Help. A "Copy link" button in the Help header. The local orchestration app's guide can't be linked; this costs ~30 lines. |
| D6 | Search | Client-side, no deps, over topic title/summary/body + shortcut rows + capability labels + terminal reference. Pure function `searchHelp(q)` so it is testable without a DOM. The local orchestration app has none; the corpus is small (≈25 topics + ≈90 rows). |
| D7 | Content source | **Inline JS strings** in `ext_cr_help.js`, markdown-lite rendered by `mdSafe`. No server route, no `.md` files. | Page is baked at startup anyway; a route would add fetch/missing-file states and a second place to drift. ≈12–15 KB of text added to the page — data, not a vendored asset, so the lazy-load rule (conventions 2) doesn't apply. |
| D8 | Page hints | **Optional Phase 4**, one dismissible line per view from the topic's `summary`, "Learn more" → that topic. | Cheap once the manifest exists; cut if Phase 1-3 already feel enough. |
| D9 | Intro tour | **Not built.** | `buildFirstRun()` (`ext_cr_boot.js:1222-1275`) already does first-run; hints + a linkable guide cover the rest. the local orchestration app's tour is its heaviest piece and the one least used. |
| D10 | Settings | Config → Interface gets a "Help" block (Page hints on/off, Show hints again, Open Help). State in **localStorage** key `cr.help.hints`, registered in `CFG_PREF_KEYS`. **No server config key.** | It is a per-browser UI preference like every other Interface row; a server key would make a phone and a desktop share dismissals, and read-only/tunnel visitors get 403 on `POST /api/config` so they could never dismiss a hint. "Server owns policy" covers thresholds and labels, not which hints this browser has seen. |
| D11 | Classic UI | **Not built** beyond one Help topic ("Classic view") explaining it. A `#help/...` link opened in classic switches to the Control Room the same way `?ui=next` does (`applyQueryOverride`, `ext_cr_boot.js:1285`). | Dialogs live in `#nextRoot`; giving classic its own help means moving the dialog layer or forking a second renderer. |

## 3. Data shape — `HELP_TOPICS`

File `aitracker/web/ext_cr_help.js` (new, ≈350 lines, mostly prose). IIFE, `window.CR = window.CR || {}`
(the bundle test `test_no_bare_cr_assignments`, `tests/test_page_bundle.py:229`, forbids a bare `CR.x =`).
Load-time code is **pure data + pure functions**: no DOM access, no reference to `CR.dialogs` at load
(it loads after dialogs, but nothing should depend on that).

```js
// One entry per surface. Order = nav order.
// id       stable slug, used in #help/<id>, data-help-topic, payload.topic. ^[a-z0-9:-]+$
// group    nav group header: 'Start' | 'Views' | 'Terminal' | 'Config' | 'Reference'
// title    nav label + pane heading
// summary  one sentence; also the page-hint text (Phase 4) and the search snippet
// body     markdown-lite (mdSafe): what it is, what each control does, look-alikes ("use X, not Y")
// caps     optional CAPABILITIES ids this surface owns -> rendered as a "What it covers" list
// keys     optional HELP_SHORTCUTS key cells relevant here -> rendered as a small kbd table
// render   optional name of an existing builder for reference topics:
//          'coverage' | 'states' | 'keyboard' | 'terminal' | 'per-tool' (the 5 tabs, unchanged)
// see      optional related topic ids -> "See also" links
// hint     optional false to suppress the Phase-4 page hint for this surface
var HELP_TOPICS = [
  { id: 'start', group: 'Start', title: 'Getting started', summary: '…', body: '…', see: ['view:board', 'ref:keyboard'] },
  { id: 'view:board', group: 'Views', title: 'Board', summary: '…', body: '…', caps: [1,2,3,4,5,6,7,8,10,12,13], keys: ['?','j / k','t','⌘K / Ctrl+K','⌘Z / Ctrl+Z','r'] },
  { id: 'view:sessions', … }, { id: 'view:detail', … keys: ['j / k'] }, { id: 'view:insights', … },
  { id: 'terminal', group: 'Terminal', title: 'Terminals', …, see: ['ref:terminal', 'config:terminal'] },
  // one per Config section, slug = section name lower-cased, spaces -> '-':
  { id: 'config:interface', group: 'Config', title: 'Interface', … }, … { id: 'config:data-files', … },
  { id: 'classic', group: 'Start', title: 'Classic view', … },
  { id: 'ref:coverage', group: 'Reference', title: 'Coverage', render: 'coverage', summary: '…' },
  { id: 'ref:states', render: 'states' … }, { id: 'ref:keyboard', render: 'keyboard' … },
  { id: 'ref:terminal', render: 'terminal' … }, { id: 'ref:per-tool', render: 'per-tool' … },
];
var LEGACY_TAB = { coverage: 'ref:coverage', states: 'ref:states', keyboard: 'ref:keyboard',
                   terminal: 'ref:terminal', 'per-tool': 'ref:per-tool' };
var DEFAULT_TOPIC = 'ref:coverage';   // what dialog('help', {}) shows -- unchanged behaviour, keeps
                                      // tests/test_capability_table.py's {} open landing on Coverage

function configTopic(section)    // 'Data files' -> 'config:data-files'
function resolveTopic(payload)   // payload.topic | LEGACY_TAB[payload.tab] | DEFAULT_TOPIC; unknown id -> DEFAULT_TOPIC
function topicById(id)           // -> entry | null
function parseHelpHash(hash)     // '#help' -> DEFAULT_TOPIC, '#help/view:board' -> 'view:board', else null
function searchHelp(q, extra)    // -> [{kind:'topic'|'shortcut'|'capability'|'terminal', topic, title, snippet, score}]
                                 // extra = {shortcuts, capabilities, terminal} passed in by renderHelp at call time
function readHints() / writeHints(state)   // Phase 4: localStorage 'cr.help.hints' = {off:bool, dismissed:[ids]}

window.CR.help = { TOPICS: HELP_TOPICS, LEGACY_TAB, DEFAULT_TOPIC, configTopic, resolveTopic,
                   topicById, parseHelpHash, searchHelp, readHints, writeHints };
```

Search scoring (pure, ≤30 lines): lower-case, split the query on whitespace, every token must appear
(AND). Score: title hit 3, summary/label 2, body 1; ties by manifest order. Cap 30 results. A capability hit
maps to the first topic whose `caps` contains its id, else `ref:coverage`; a shortcut hit maps to
`ref:keyboard`; a terminal-reference hit to `ref:terminal`. Body text is searched as the raw string (no
markdown parsing). Empty query → no results list (the nav shows).

## 4. Files to change, by phase

Each phase ships green on its own (`make check` → `selfcheck ok`), in one worktree/branch (rule 9:
one branch for the session, one commit per phase). All work in a worktree off `personal/main`.

### Phase 1 — Manifest, two-pane Help, shortcut completeness (no behaviour change outside Help)

1. **Add** `aitracker/web/ext_cr_help.js` — §3. Write the body copy for every topic (seed from
   `README.md` "What it shows" `:205`, "Control Room" `:245`, "Terminal" `:98`, "Good to know" `:423`,
   and the Config rows' own description strings in `renderSection`). Keep each body ≤ ~800 chars.
2. **Change** `aitracker/web/ext_cr_dialogs.js`:
   - `HELP_SHORTCUTS` (`:636`): add `['j / k','Board: move tile focus · Detail: previous / next session']`,
     `['t','Open a terminal for the focused board tile']`, `['⌘Z / Ctrl+Z','Undo the last session removal']`.
   - `renderHelp(payload)` (`:798`): replace the tab-pill strip with a two-pane layout reusing Config's
     existing nav classes (`cr-cfg-main`, `cr-cfg-nav`, `cr-cfg-nav-btn`, `cr-cfg-body`) so no new layout CSS
     is needed: left = group headers + topic buttons from `CR.help.TOPICS` (read at call time); right =
     `renderTopic(entry)`. Keep `HELP_TABS` as the `render` lookup:
     `var BUILDERS = {coverage: helpCoverageTab, states: helpStatesTab, keyboard: helpKeyboardTab, terminal: helpTerminalTab, 'per-tool': helpPerToolTab}`.
   - **Add** `function renderTopic(entry) -> HTMLElement`: `h3` title, `BUILDERS[entry.render]()` if set,
     else `_ctx.markdown(entry.body)` (fallback `esc` text if `_ctx` absent), then optional "What it covers"
     (`CAPABILITIES` rows whose id ∈ `entry.caps`), "Keys" (`HELP_SHORTCUTS` rows whose key cell ∈
     `entry.keys`), "See also" buttons (switch topic in place).
   - `renderHelp` returns `update: function (p) { show(CR.help.resolveTopic(p)); }` so a second
     `open('help', {topic})` while Help is topmost switches topic instead of stacking (uses `open()`'s
     existing same-name branch, `:446-450`).
   - If `window.CR.help` is missing (a load failure in the new file), `renderHelp` falls back to the old
     five-tab pills — Help must never be the thing that breaks.
3. **Add CSS** to `aitracker/web/ext_cr_dialogs.css` (it holds `.cr-dialog-help` today):
   `.cr-help-group` (nav group header), `.cr-help-see`, `.cr-help-caps`. Small; no new layout.
4. **Tests**
   - **Add** `tests/test_help_manifest.py` (pure Python, regex over the source files — runs without Node):
     - `test_every_view_has_a_topic`: parse the quoted names on the `view = (view === …` line of
       `showView` in `ext_cr_boot.js`; assert ≥4 found (a refactor that breaks the regex fails instead of
       passing vacuously) and `view:<name>` ∈ topic ids.
     - `test_every_config_section_has_a_topic`: parse `var sections = [ … ];` in `ext_cr_dialogs.js`;
       assert ≥9 found and `config:<slug>` ∈ topic ids.
     - `test_no_orphan_topics`: every `view:*`/`config:*` topic maps back to a real view/section.
     - `test_topic_ids_unique_and_well_formed`, `test_see_links_resolve`, `test_caps_ids_exist`
       (parse `[N, '` ids from the `CAPABILITIES` literal), `test_render_names_exist` (each `render`
       value ∈ the `BUILDERS` keys found in `ext_cr_dialogs.js`).
     - `test_every_bound_key_is_documented`: regex
       `(?:e|ev)\.key\s*[!=]==?\s*["']([A-Za-z?/])["']` over `app.js` + `ext_cr_*.js`; lower-case each
       key; assert each appears in some `HELP_SHORTCUTS` key cell (parsed from its literal). Today this
       finds `? j k t r z` (`z` and `k` via the ⌘Z/⌘K handlers) — `j/t/z` are red on current `main`.
       The ID-parse helper lives in the test module (one `_topic_ids()` that regex-reads `id: '…'` from
       `ext_cr_help.js`).
   - **Add** `tests/test_help_dialog_exec.py` (Node; reuse `_JS_HARNESS`/`_JS_TAIL`/`_run_node` from
     `tests/test_capability_table.py` by import, adding only its own tail):
     `CR.dialogs.open('help', {topic:'config:terminal'})` renders the Terminal Config topic's title;
     `open('help', {tab:'keyboard'})` lands on `ref:keyboard` (legacy mapping); an unknown topic lands on
     `ref:coverage`; every topic in `CR.help.TOPICS` renders a non-empty pane without throwing.
   - **Unchanged and must stay green**: `tests/test_capability_table.py` (`{}` still lands on Coverage,
     stat still `61`), `tests/test_page_bundle.py` (executes, no bare `CR.` assignment, one script tag).
   - **Prove red** (rule Verification): delete one Config section's topic → `test_every_config_section…`
     red; add `'Help'` to `sections` without a topic → red; revert the `HELP_SHORTCUTS` additions →
     `test_every_bound_key_is_documented` red; break `resolveTopic`'s legacy map → exec test red.

### Phase 2 — Contextual open, global `?`, deep link

1. **`aitracker/web/ext_cr_board.js`**
   - `viewSlots()` / slot creation (`:884-889`): set `data-help-topic="view:<name>"` on each of the four
     view slots (static attribute — set once).
   - `bindKeyboard` (`:3222-3231`): **remove** the `?` branch (moved to boot; one handler, not two).
   - Top-bar Help button (`:2527-2530`): `ctx.emit('open:help', { fromContext: true })` (boot resolves).
2. **`aitracker/web/ext_cr_dialogs.js`**
   - `renderConfig`'s `renderSection` (`:2294`): set
     `chrome.panel.setAttribute('data-help-topic', CR.help ? CR.help.configTopic(active) : '')` on every
     render; append a small `?` button (`cr-icon-btn`, `aria-label="Help for <section>"`) to the section's
     first row area that calls `open('help', {topic: configTopic(active)})` — stacks Help over Config.
   - `renderHelp`: set `data-help-topic` to the current topic; on every topic change call
     `history.replaceState(null, '', location.pathname + location.search + '#help/' + id)`; return
     `onClose` that strips the hash (only if it still starts with `#help`). Add a "Copy link" header button
     (`navigator.clipboard.writeText(location.origin + location.pathname + '#help/' + id)`, toast on
     success, silent no-op on failure).
3. **`aitracker/web/ext_cr_boot.js`**
   - **Add** `function currentHelpTopic()`: topmost dialog panel (`#cr-dialogs-root` last
     `.cr-dialog-wrap` panel) with `data-help-topic` → that; else the visible view slot's attribute; else
     `'view:' + state.view`.
   - `on('open:help', …)` (`:503`): `dialog('help', { topic: (p && p.topic) || (p && p.fromContext ? currentHelpTopic() : undefined) })`.
   - **Add** a global `keydown` listener (in `init`, once): `?` (not with Ctrl/Meta/Alt), UI mode `next`,
     not `isTypingTarget` (copy the guard used at `ext_cr_board.js:3196` /
     `ext_cr_detail.js:2213` — or better, export one from board and reuse; do not write a third copy),
     not inside `.xterm, #cr-term-root`, and Help not already topmost → `emit('open:help', {fromContext:true})`.
   - **Add** `function openHelpFromHash()`: `var t = CR.help && CR.help.parseHelpHash(location.hash)`; if
     `t`: when UI mode is classic, `setUiMode('next')` first (D11); then `dialog('help', {topic: t})`.
     Call it at the end of `init()` (`:1297`) and on `window.addEventListener('hashchange', …)`.
4. **Tests**
   - `tests/test_help_dialog_exec.py` **add** `parseHelpHash` cases (it is JS, so it lives in the exec test):
     `#help` → `ref:coverage`; `#help/view:detail` → `view:detail`; `#tty=3`, `#helpx`, `#help/<script>`
     → `null`.
   - Exec: with the harness's DOM, show the `detail` view, dispatch a `keydown` `?` on `document` →
     Help topmost with topic `view:detail`; with a fake input focused → no dialog; open Config on
     `Terminal`, press `?` → topic `config:terminal`; boot with `location.hash = '#help/config:usage'` →
     Help open on that topic. (The harness already stubs `document`/`window`; add `location`,
     `history.replaceState`, `addEventListener('hashchange')` stubs as needed.)
   - **Add** to `tests/test_cr_topbar_layout.py` (string assertion on the built page, same style as its
     `:403-476` checks): the board's `bindKeyboard` no longer contains the `'?'` branch, and
     `ext_cr_boot.js` contains exactly one `'?'` keydown handler.
   - **Prove red**: restore the board's `isBoardActive`-gated `?` only → the detail-view `?` exec case red;
     drop the `data-help-topic` write in `renderSection` → the Config `?` case red.

### Phase 3 — Search

1. `ext_cr_help.js`: `searchHelp(q, extra)` per §3.
2. `ext_cr_dialogs.js` `renderHelp`: a search `<input type=search placeholder="Search help">` at the top of
   the nav (`aria-label`, Esc clears it — but must not also close the dialog: `stopPropagation` only when the
   field is non-empty). Results replace the nav list while the query is non-empty; Enter/click opens the
   result's topic. Pass `extra = {shortcuts: HELP_SHORTCUTS, capabilities: CAPABILITIES, terminal: TERMINAL_REFERENCE}`.
3. Tests (exec, `tests/test_help_dialog_exec.py`): `searchHelp('undo')` contains a `shortcut` hit → topic
   `ref:keyboard`; `searchHelp('pin')` contains capability 12 mapped to `view:board`;
   `searchHelp('tunnel read-only')` (two tokens, AND) returns `config:tunnel` first; `searchHelp('zzzz')` → `[]`;
   result count capped at 30. Prove red by making the match OR instead of AND.

### Phase 4 (optional, cuttable) — Page hints + Config → Interface "Help" block

1. `ext_cr_help.js`: `readHints()/writeHints()` over `localStorage['cr.help.hints']`, defensive JSON parse
   (corrupt value → defaults `{off:false, dismissed:[]}`).
2. `ext_cr_boot.js`: on `view:changed` (already emitted, `:325`) render a one-line hint band at the top of the
   visible view slot when `!off`, the topic exists, `hint !== false`, and its id ∉ `dismissed`. Band:
   summary text, "Learn more" (→ `open:help` with that topic), "Dismiss" (adds id), "Hide all hints"
   (`off:true`). Not shown to read-only visitors? — show it; it's per-browser state and harmless.
3. `ext_cr_dialogs.js` `CFG_PREF_KEYS` (`:832`): add `helpHints: 'cr.help.hints'` → the existing "Reset to
   defaults" (`:2793`) clears it for free. In `renderSection`'s `Interface` branch (`:2298`) add three
   `cfgRow`s using the existing `toggleCtl` (`:954`): "Page hints" (on/off ↔ `!off`), "Show hints again"
   (button: `writeHints({off:false, dismissed:[]})`), "Help" (button: open Help at `start`).
4. CSS: `.cr-help-hint` band (reuse the existing note/notice colour tokens; check phone tier ≤600px wraps).
5. Tests: exec — first `view:changed` to `board` renders the band; Dismiss then re-render → gone; "Show hints
   again" → back; Reset to defaults removes `cr.help.hints`; corrupt localStorage value → band shows (no
   throw). Python: `'cr.help.hints'` appears in `CFG_PREF_KEYS`. Prove red by removing the key from
   `CFG_PREF_KEYS` (reset test red).

## 5. Sequencing and why

P1 first: the manifest and its drift tests are the foundation, and P1 changes nothing outside the Help dialog,
so it is the safe first commit. P2 needs topic ids to exist (P1) and is where behaviour changes for users
(`?` everywhere, contextual open). P3 is independent of P2 but cheaper once the two-pane layout exists. P4
depends on P1's `summary` fields and is the only phase that adds persistent state — last, and cuttable.

After each phase: `unset TRACKER_AUTH OR_KEY_CMD; make check` in the worktree (memory: the gate needs those
unset; commits run the full gate — give Bash a >2 min timeout), restart a **test** server on a spare port
(never `pkill -f aitracker`) and load the page to confirm no load-time throw (memory: the gate misses
load-time JS/CSS errors — open the page and check the console, at desktop, ≤900px and ≤600px widths).
Then `/branch-sync`, push the branch to `personal`.

## 6. The risky spot and its fallback

**Risk: a load-time throw in `ext_cr_help.js`, or a reference error in the reshaped `renderHelp`, silently
kills every `ext_*` file sorted after it (`ext_cr_term.js`, `ext_health.js`, `ext_insights.js`, `ext_launch.js`,
`ext_models.js`, `ext_run.js`, `ext_vt.js`) — the terminal stops working, not just Help.** (Single script tag,
`page.py:21`; memory "gate misses load-time JS errors".)

Mitigations / fallback:
- `ext_cr_help.js` is data + pure functions only, IIFE-wrapped; no DOM, no `CR.dialogs` access at load.
- `renderHelp` reads `window.CR.help` at call time and falls back to the unchanged five-tab pills when it is
  absent, so a broken manifest degrades Help instead of breaking it.
- `tests/test_page_bundle.py::test_bundle_executes` already executes the whole bundle under Node; P1 adds
  `test_help_dialog_exec.py` which renders every topic. Plus the manual console check above.

**Secondary risk: the global `?` handler steals the key from a terminal or a text field.** Guard on
`isTypingTarget` + `.xterm, #cr-term-root` (the same exclusion `r` uses, `app.js:3643-3648`); the exec test
covers the input case. Fallback: if a regression shows up, gate `?` to "no dialog open and not in a
terminal" only, which is still wider than today's board-only.

**Tertiary: `#help` hash collides with something.** Only `ext_vt.js:4337` reads the hash, and only in a
`?tty=` standalone tab (`#…tty=`); `parseHelpHash` anchors on `^#help(\/|$)`. Help never writes the hash in
a standalone terminal tab (`vt-standalone` class on `<html>` → skip `replaceState`).

## 7. Deliberately NOT built

- **Intro tour** (D9) — `buildFirstRun` exists; hints + linkable guide cover it.
- **Markdown files / a `/api/help` route / a server-side manifest** (D7) — no network, page is baked,
  one less drift surface. If help text ever needs editing without a restart, revisit then.
- **A server config key for hints** (D10) — localStorage, like every Interface pref.
- **Help in the classic UI** (D11) — one "Classic view" topic; `#help` links switch to the Control Room.
- **A keyboard-shortcut registry refactor** — the drift test enforces completeness without rewriting six
  ad-hoc listeners.
- **Per-row `?` / tooltips inside Config sections** — per-section only; rows already carry descriptions.
- **"What's new"/changelog, AI "ask the docs", fuzzy/vector search, external doc links** — none needed for
  ≈25 topics; external links would also break the "0 bytes leaving" line (`ext_cr_dialogs.js:669-676`).
- **A Help nav item that can be hidden** (the local orchestration app's Settings → Navigation) — the top bar has no hideable
  items today.
- **Generating help text from `README.md` at build** — the README is user-facing prose with a different
  structure; hand-seeding once and drift-testing surfaces is cheaper than a generator.

## 8. Definition of done

- Every Control Room view and every Config section opens Help on its own topic from the top-bar button and
  from `?`; Config's per-section `?` does the same; `#help/<topic>` opens it on load and on paste; Copy link
  works; closing Help clears the hash.
- Search finds topics, shortcuts and capability rows.
- `HELP_SHORTCUTS` lists every bound single-char key.
- `make check` → `selfcheck ok`; each new test shown red by the reversion listed in its phase.
- Page loads with no console error at three widths; terminal still opens (the post-`ext_cr_help.js` files ran).
- Branch pushed to `personal`; landing via `/tracker-push` is the user's call.

## 9. Decisions you may want to overrule

1. **Page hints (Phase 4) at all?** Recommendation: **build P1-P3 now, defer P4** until you've used the
   contextual Help for a week. Hints are the local orchestration app's most visible feature but also the one people dismiss
   first, and they are the only part that adds persisted state.
2. **Default topic for a bare Help open stays Coverage.** Recommendation: **keep** — the top-bar button and
   `?` now always pass a context topic, so the bare default only affects old callers, and keeping it means
   `tests/test_capability_table.py` doesn't change. If you'd rather land on "Getting started", it's a
   one-line `DEFAULT_TOPIC` change plus that test's expectation.
3. **No classic-UI help; `#help` links force the Control Room.** Recommendation: **keep** — giving classic its
   own Help means moving `#cr-dialogs-root` out of `#nextRoot` or forking a renderer. Overrule if classic is
   still your daily driver, in which case the cheapest route is moving the dialog layer to `<body>` (one
   change in `buildRoots`, `ext_cr_boot.js:276-288`) and adding a Help button to the classic header.
