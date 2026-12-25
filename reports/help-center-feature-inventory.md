# Help center — feature inventory

Read-only investigation for the Help-screen design, 2026-12-23. Covers the **classic dashboard**
(`web/index.html` + `web/app.js`), **Control Room** (`web/ext_cr_*.js`), the Python routes behind
both, and the settings a walkthrough would touch. Every claim carries a `file:line`.
Prior reads (not repeated): `reports/help-widget-research-tracker.md`, `reports/help-widget-plan.md`,
`reports/tracker-refinements-ui-inventory.md`, `reports/ui-component-audit.md`.

---

## 1. Feature areas

UI vocabulary: **classic** = `app.js` render functions into `index.html`; **CR** = Control Room
(`ext_cr_boot.js` shell, `ext_cr_board.js` board/rail/sessions, `ext_cr_detail.js` detail,
`ext_cr_dialogs.js` dialogs/Config, `ext_cr_term.js` terminal chrome). Both share `ext_vt.js`
(terminal) and the server routes below.

| # | Area | Where in UI | Render fn / file | Problem it solves |
|---|---|---|---|---|
| 1 | **Board** | CR default view, `#cr-view-board` | `renderBoard` `ext_cr_board.js:2841`; tiles via `renderTriage:2747` | One glance at every session: live dot, waiting, flagged, failing, landed. |
| 2 | **Session rail** | CR left rail; classic sidebar | `renderRail` `ext_cr_board.js:1399`; classic `renderSide` `app.js:298` | Persistent session switcher with pins, groups, unread, badges. |
| 3 | **Sessions list** | CR "Sessions" view; classic list | `renderSessionsView` `ext_cr_board.js:1726`; rows `renderSessionRows:1258` | Searchable, filterable table when the board's tiles aren't enough. |
| 4 | **Session detail** | CR detail column; classic cards | `CR.detail.mount/update` `ext_cr_detail.js:2477`; classic `render` `app.js:1314` | What a session is doing: summary, prompts, files, commands, agents, evidence. |
| 5 | **Insights / usage** | CR "Insights" view | `ext_insights.js:39,59,67,77` (spend, tools, failures, timeline); opened by `CR.openInsights` `ext_cr_boot.js:902` | Cross-session spend and tool behaviour over time. |
| 6 | **Global search** | CR header palette (⌘K) + classic detail search | `openTopSearch` `ext_cr_board.js:2258`; server `GET /api/search` `server.py:737`; in-session `GET /api/session_search:900`, classic `runDetailSearch` `app.js:765` | Find a session or a phrase across transcripts; server-backed index. |
| 7 | **Terminals** | CR terminal pane / full tab; classic terminal | `ext_vt.js`, `ext_cr_term.js`; routes `term_vt.py:6785-6796` | Watch and drive a live Claude session from the browser. |
| 8 | **New session** | "+ New Claude session" | `term_vt.open_pty` (`mode=new`); picker in `ext_cr_dialogs.js`/`ext_vt.js` | Launch `claude` in the right folder/wrapper. |
| 9 | **Resume** | Session row "Resume" / split button | `term_gate.resume_argv`; `/api/term/pty` `term_vt.py:6785` | Reopen a session, incl. background-daemon `claude attach`. |
| 10 | **Model picker / wrappers** | New-session + Resume dialogs | `models.api_models` `models.py:2849`; `GET /api/models` `server.py:655`; `api_session_models:2749` | Pick model per role; reuse a session's launch wrapper/model. |
| 11 | **Notes queue** | Detail plan card; classic `#noteinput` | `renderNotes` `app.js:2095`; `/api/notes` `server.py:1298`, `/next:1382`; delivery `term_notes.py` | Leave a note for a busy session; it lands when safe. |
| 12 | **Prompt library** | Config → Server "Quick prompts"; `!!name` | `quickPromptsBlock` `ext_cr_dialogs.js`; `/api/prompts` `server.py:567,1280`; completion `app.js` `attachPromptComplete` | Reuse saved prompts without retyping. |
| 13 | **Unread markers** | Rail / board tiles | `markSessionUnread`, `scheduleSeen` `app.js`; `/api/seen` `server.py:929`; `seen.json` | Don't lose a session that finished while you looked away. |
| 14 | **Flags** | Detail "Flag" button; cross-session list | `renderFlags` `app.js:2227`; `/api/flags` `server.py:616,1254`; `flags.json` | Bookmark a moment and come back to it. |
| 15 | **Titles** | Rename a session | `/api/title` `server.py:938`; `titles.json` | Give a session a human name. |
| 16 | **Config dialog** | CR gear → 10 sections | `renderConfig` `ext_cr_dialogs.js:2204` | All live settings in one place. |
| 17 | **Agent CLI doctor/upgrade** | Config → Agents | `agentsBlock`; `/api/agents` `server.py:627`, `/api/agents/run:1009`; `agent_cli.py` | Check/update the `claude`/`auggie` binaries the tracker launches. |
| 18 | **OpenRouter key + catalog** | Config → Server (key), Models (catalog) | key block in `ext_cr_dialogs.js`; `GET /api/models/openrouter` `server.py:678`; `POST /api/config` secret branch `server.py:1055` | Enable OpenRouter models and see what the key can use. |
| 19 | **LiteLLM wrappers** | Config → Models | `models.api_wrapper_action` `models.py:2716`; `/api/models/wrapper` `server.py:1032` | Create/repair a local proxy wrapper; sync aliases. |
| 20 | **Background service (launchd)** | Config → Server | `serviceBlock`; `/api/service` `server.py:642,964`; `schedule.py:370` | Keep the tracker running after the terminal closes. |
| 21 | **In-app Update** | Config → Server | `updateBlock`; `/api/update` `server.py:644`, `/api/update/fetch:962`; `update.py:122` | Pull and restart onto a newer commit. |
| 22 | **Pending-work cleanup** | Config → Board + "Pending work" dialog | `openPendingList` `app.js:1684`; `/api/pending` `server.py:623`, `/api/pending/run:995`; `pending.py` | Reclaim merged/stale worktrees and scratch dirs safely. |
| 23 | **Tunnel / remote access** | Config → Tunnel; login page | `/api/tunnel` `server.py:705,1138`; `/api/tunnel/ctl:1180`; `/login:917`; `tunnel.py:309` | Reach the dashboard from a phone, with its own credential. |
| 24 | **Notify command** | Config → Server | `/api/notify/status` / `/test` `notify.py:220-221`; `NOTIFY_CMD` | Ping the OS when a long turn ends and no tab is open. |
| 25 | **MCP reload** | Detail MCP chip | `renderMcpReload` `app.js:1751`; `/api/session/mcp-reload` `server.py:1001` | Restart a background session so it picks up changed MCP config. |
| 26 | **Help / capability map** | `?` key → Help dialog | `helpCoverageTab` `ext_cr_dialogs.js:785`; `CAPABILITIES` `ext_cr_dialogs.js:660` | What the app can see, per tool, and what it can't. |

### CAPABILITIES table (`ext_cr_dialogs.js:660-684`, 61 rows, pinned by `tests/test_capability_table.py`)

Rows are `[n, label, owner]` where owner ∈ board / detail / terminal / dialogs (some `a+b`).
Themes a help writer can use:

- **Session identity & triage (1–14, board):** all tools newest-first, 7 source badges, live dot +
  5-min window, waiting/just-completed end states, "N live" filter, flag & notes counts,
  cross-session flag list, search with name matches first, rename, pin, agents/repo groups,
  in-transcript agents badge.
- **Session detail (20–34, detail):** progress ring/spine, 7 stat chips, state/activity split,
  collapsible persisted panels, waiting-on-you header, Goal/Now/So-far summary, decisions &
  open questions, narration controls, live-follow, unbounded history paging, markdown, mermaid,
  copy code, prompts.
- **Evidence (35–50, detail+dialogs):** files+diff, context expansion, expand-all, diff↔rendered,
  open in new tab, agent-written files, commands pass/fail, PRs created/merged, agent PR
  attribution, links panel, plan add/copy/push/remove, delivery chips, background agents/shells,
  re-run collapse, "show N finished".
- **Terminal & signals (15–19, 51–58, terminal/dialogs):** new terminal/session, manage terminals,
  notification bell, theme toggle, idle-not-burying, toast+sound+desktop notification, fork
  lineage, in-session search, command runner, model/effort switchers, context readout,
  open/resume/external, degraded-provider messaging.
- **Config & new (59–61, dialogs/detail):** Config dialog, progress spine, Heartbeat panel.

---

## 2. Live-editable settings

`config.EDITABLE` `config.py:271-276`; validators `config.py:389-410`; `RESTART_REQUIRED`
`config.py:300`; per-key body `{value, overridden, restart}` `config.py:820-833`.
"Section" = the Config tab that renders it (`ext_cr_dialogs.js:2427-2900`).

| Key | Type / validator | Default | Restart? | Config section |
|---|---|---|---|---|
| `LIVE_WINDOW` | int 5…86400 (`_v_int`) | 300 | no (live) | Board |
| `TERM_RENDERER` | enum grid\|xterm | xterm | no | Terminal |
| `MAX_TERMS` | int 1…64 | 12 | no | Terminal |
| `TERMINAL` | bool | on | **yes** | Terminal |
| `TERM_APP` | enum Terminal\|iTerm | Terminal | no | Terminal |
| `TERM_ALLOW` | str ≤4000 | "" (built-in set) | no | Terminal |
| `PORT` | int 1…65535 | 8790 | **yes** | Server (read-only display) |
| `HOST` | str ≤255 | 127.0.0.1 | **yes** | Server (read-only display) |
| `ICON_STYLE` | enum icons\|emoji\|text | icons | no | Interface |
| `ICON_SCALE` | int 75…200 | 100 | no | Interface |
| `TERM_IDLE_TTL_MIN` | int 1…1440 | 30 | no | Terminal |
| `SNAPSHOT_TTL_MIN` | int 1…1440 | 30 | no | Board |
| `GATEWAY` | enum anthropic\|openrouter | anthropic | no | Terminal |
| `OPENROUTER_LAUNCHER` | str ≤1024 | "" | no | Terminal |
| `OPENROUTER_SLOTS_FILE` | str ≤1024 | "" | no | Terminal |
| `HEADER_LINE` | enum summary\|narration | summary | no | Board |
| `PENDING_INTERVAL` | `_v_interval` (`90d`/`2w`/`3m`/`off`) | 90d | no | Board |
| `PENDING_CLEAN` | enum off\|dry-run\|safe | dry-run | no | Board |
| `TERM_THEME` | enum black\|app | black | no | Terminal |
| `MIX_WRAPPER` | str ≤1024 | "" | no | Terminal |
| `MIX_MODELS` | str ≤4000 (ids, one/line) | "" | no | Terminal |
| `MIX_ROLES` | `_v_mix_roles` (`role=id`) | "" | no | Terminal |
| `BYPASS_PERMISSIONS` | bool | True | no | Terminal |
| `EXTERNAL_TERMINAL` | bool | False | no | Terminal |
| `NOTIFY_CMD` | `_v_notify_cmd` (JSON argv list) | [] | no | Server |
| `NOTIFY_MIN_TURN` | int 30…3600 | 120 | no | Server |

**Secret:** `SECRET_EDITABLE = ("OPENROUTER_API_KEY",)` `config.py:278`, validator `_v_or_key`
(16–256 safe chars, empty clears) `config.py:282-291`; never returned by `GET /api/config`.

**Tunnel (separate allowlist):** `TUNNEL_EDITABLE = (TUNNEL_URL, TUNNEL_USER, TUNNEL_PASS,
TUNNEL_READONLY)` `config.py:884`; `TUNNEL_USER/PASS` writes report `restart: true`
`server.py:1168`. Rendered in Config → Tunnel.

`GET /api/config` also adds server-owned, never-editable fields the dialog reads instead of
re-deriving: `AUTH_SET`, `OPENROUTER_CONFIGURED`, `OPENROUTER_ENABLED` `server.py:696-699`.
`NOTIFY_CMD` is blanked to `[]` for a read-only/non-local caller `server.py:695`.

---

## 3. Setup state a walkthrough can CHECK (no network)

All of these are existing GET routes; "done" is the field to assert. Several are **local-caller
only** (`_local_caller`, `server.py:233`) — a tunnel/remote visitor gets 403, so the Help screen
must say "check this on the machine".

| Route | Field to read | Done looks like | Guard |
|---|---|---|---|
| `GET /api/config` `server.py:683` | `AUTH_SET`, `OPENROUTER_CONFIGURED`, `OPENROUTER_ENABLED`, each key's `.value` | key true / value non-default | any authed; `NOTIFY_CMD` hidden remotely |
| `GET /api/claude/auth` `:645` | `logged_in`, `last_login` | `logged_in: true` | local only |
| `GET /api/auggie/auth` (via `_USAGE_GET`) `:680` | auth status | `Logged in.` (optional) | local + same-site |
| `GET /api/models` `:655` | `wrappers[]` (kinds plain/mix/or-lib), `catalog`, `uv`/`litellm` readiness | a usable wrapper + catalog | same-site |
| `GET /api/models/openrouter` `:678` | model list / listing status | non-empty list | local + same-site |
| `GET /api/usage/openrouter?peek=1` `:676` | `key_set` | key saved | local + same-site, never connects |
| `GET /api/agents` `:627` | per-agent `installed` (version), `path`, `can_doctor/can_upgrade` | `claude.installed` non-empty | local only |
| `GET /api/service` `:642` | `supported, installed, loaded, pid, state, root_exists` `schedule.py:370` | `installed && loaded` (optional) | local only |
| `GET /api/update` `:644` | `can_update`, `behind`, `dirty`, `reason` `update.py:122` | `can_update: true` | local only |
| `GET /api/health` `:608` | array of `{id, ok, detail, fix}` `health.py:165` | every `ok !== false` | local only |
| `GET /api/pending` `:623` | report items | (optional) | local only |
| `GET /api/retention` `:602` | `days`, `summary`, `at_risk` | `at_risk: 0` | any authed |
| `GET /api/tunnel` `:705` | `on, url, readonly`, `user`/`pass` set flags | `on` only if remote access wanted | any authed (masked) |
| `GET /api/flags` / `/api/prompts` `:616,567` | arrays | (content, not setup) | any authed |

`health.checks()` `health.py:165-216` already computes the walkthrough checklist:
`hook` (drain-notes in settings), `service`, `claude-login`, `openrouter`,
`claude-version`/`auggie-version`, `wrappers`, `retention`, `index`, `usage`. Each row carries
`fix.target` = the Config section to open (rendered by `ext_health.js`).

---

## 4. Write paths & guards

Two independent gates: **authenticated** (`_authok`, cookie/bearer; `/login` is the only
unauthenticated route `server.py:917`) and **read-only** (`_readonly`, `server.py:446` — a tunnel
visitor when `TUNNEL_READONLY` is on). `_RO_GET_ALLOW` `server.py:377` lists the GETs a read-only
caller may still reach; everything else GET is 403. Every POST is CSRF-checked
(`origin_matches_host` `server.py:926`) and, if read-only, denied before the body is parsed
`server.py:921`.

| POST route | Does | Guard beyond auth |
|---|---|---|
| `/api/config` `:1055` | Writes one `EDITABLE` key / secret key | local caller; allowlist-only; secret branch separate |
| `/api/tunnel` `:1138` | Writes one `TUNNEL_*` field | `TUNNEL_EDITABLE` allowlist |
| `/api/tunnel/ctl` `:1180` | start/stop/rotate tunnel/creds | same-origin loopback only (`_tunnel_route_ok`) |
| `/api/update/fetch` `/api/update/apply` `:962` | Fetch / apply+restart | local only |
| `/api/service` `:964` | install/reinstall/uninstall launchd | local only |
| `/api/scheduler` `:980` | install/uninstall pending scheduler | local only |
| `/api/pending/run` `:995` | Scan now | local only |
| `/api/session/mcp-reload` `:1001` | Stop+resume a bg session | local only + `confirm` |
| `/api/agents/run` `:1009` | doctor/upgrade (+confirm) | local only |
| `/api/terminals/resume-all` `:1023` | Restart sessions on old version | local only + `confirm` |
| `/api/models/wrapper` `:1032` | sync/create/recreate wrapper, install LiteLLM | local only |
| `/api/session/models` `:1043` | Save resume model picks | `term_gate.guard` (works over tunnel with auth) |
| `/api/term/open` `term_launch.py:264` | External Terminal/iTerm launch | term gate |
| `/api/term/pty`, `/keys`, `/resize`, `/inject`, `/close` `term_vt.py:6785-6789` | Drive a PTY | term gate; `/pty`/`/open` accept a recreate token |
| `/api/notes` `/pause` `/move` `/push` `/send-now` `server.py:1298-1382` | Note queue CRUD/delivery | auth (works remotely) |
| `/api/flags` `/resolve` `/delete` `:1254-1279` | Flags | auth (works remotely) |
| `/api/prompts` `:1280` | Prompt library | auth |
| `/api/title` `:938`, `/api/pin` `:1221`, `/api/hide` `:1231`, `/api/seen` `:929`, `/api/model-keep` `:1239` | App-owned state | auth |
| `/api/notify/test` `notify.py:221` | Run notify command once | auth; local flag checked inside |

**Refused for read-only/tunnel visitors:** `/api/config` writes, `/api/tunnel` writes,
`/api/term/*`, `/api/file`, `/api/diff`, `/api/shell`, `/api/agent`, `/api/pending*`,
`/api/update*`, `/api/service`, `/api/scheduler`, `/api/agents*`, `/api/session/mcp-reload`,
`/api/models/wrapper`, `/api/health`, `/api/pending`. **Still allowed remotely:** session list,
session detail, search, flags, notes, prompts, titles/pins, tunnel status, `/api/session/models`.

---

## 5. First hour (ordered, with dependencies)

1. **Run it.** `python3 -m aitracker` (or `make serve`) `README.md:44-56`. Nothing to install;
   Python 3.8+, stdlib only. → `GET /api/list` returns rows.
2. **Have a tool whose logs exist.** Claude Code `~/.claude/projects/**/*.jsonl`, Auggie
   `~/.augment/sessions/*.json` `README.md:28-40`. A tool appears only if its data is on disk —
   no setup step, but the walkthrough should confirm at least one session exists
   (`/api/list` non-empty).
3. **Background service (optional but recommended).** Config → Server → Install
   (`POST /api/service`). Depends on nothing above; check `/api/service.installed && loaded`.
4. **Queued-note hook (optional).** Wire `hooks/drain-notes.py` into Claude's `Stop`,
   `UserPromptSubmit`, `SessionStart` `README.md:241`; check `GET /api/health` row `hook`.
   Without it, notes to non-terminal sessions stay queued/copy-only.
5. **Claude/Auggie login (only for tracker-launched sessions).** Config → Server → Log in;
   `GET /api/claude/auth.logged_in`. Prerequisite for any New/Resume terminal.
6. **OpenRouter key (optional, unlocks Models).** Config → Server → key.
   `GET /api/usage/openrouter?peek=1.key_set` and `/api/config.OPENROUTER_ENABLED`. **Must come
   before** the model catalog, Models tab, `GATEWAY=openrouter`, and wrapper creation — all
   hidden until a key is saved (`orEnabled()` `ext_cr_dialogs.js:2881`).
7. **Model catalog (depends on 6).** Config → Models → Sync models
   (`GET /api/models/openrouter`). Free listing against `us.openrouter.ai`.
8. **LiteLLM wrapper (depends on 6, optional).** Config → Models → Create (needs `uv` + LiteLLM;
   install prompt). Enables per-role model mixing and background-agent parity.
9. **Update (optional).** Config → Server → Check for updates (`/api/update.can_update`); needs a
   git checkout, not the bundle (`reason` says so).
10. **Tunnel/remote (optional, last).** Config → Tunnel → start; then set a credential and decide
    read-only. Check `/api/tunnel.on`. Independent of 1–9, but a tunnel with no credential is the
    one state the Help screen must warn about.
11. **Pending-work cleanup (optional).** Config → Board → scan interval + cleanup mode; "Safe
    delete" is accepted only from the local machine (`PENDING_CLEAN`).
12. **Notify command (optional).** Config → Server → `NOTIFY_CMD` + Test
    (`/api/notify/test`), for turn-end pings when no tab is open.
