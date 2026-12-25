# Setup and Help — technical plan (ai-tracker)

Status: PLAN ONLY, no code written. Base: `main` @ `2d2bfbd`. Shape: `/tracker-gap`. Revised 2026-12-24
to match every answer in `reports/help-center-decisions.md` (that file wins wherever this one ever
disagrees). The capability lands at the shared seams (one content module, one state route, the existing
`POST /api/config`, the existing Config block factories, the existing new-session path), covers every
surface (views, Config sections, settings, health checks, shortcuts, page hints), and ships a drift test
that goes red for each thing it guards.
Inputs: `reports/help-center-research-patterns.md` (§ refs below), `reports/help-center-feature-inventory.md`,
`reports/help-widget-research-reference-app.md`, `reports/help-widget-plan.md` (the earlier, smaller plan).
Companion: `reports/help-center-mockup-spec.md` (screens; see its "Revision 2026-12-24").

## 0. The answer in one paragraph

Build **Setup and Help** as a fifth Control Room view (route and view id stay `help`: `#help/...`; the
label everywhere is "Setup and Help"). A top-bar entry **"Setup and Help"** replaces today's Help button;
`?` opens the same screen on the topic for the view or Config section you are on. The old Help dialog
(`renderHelp`, `HELP_TABS`) and the quick-peek idea are **retired**; the reference data they rendered
moves into the server's content module. Everything the screen shows comes from `aitracker/help_content.py`
(topics, guides, a fixed action table, fixed agent prompts, page hints, reference tables) served by
`GET /api/help`, layered with the user's own text edits from the gitignored `aitracker/help_overrides.json`.
`aitracker/help_state.py` judges each step from **live server state** (done / already the default / to
do / optional / blocked / check on this machine) and ranks "what to do next". Inside a guide step,
**"Do it here"** does both kinds of write: (1) `POST /api/config` keys (with an old → new preview,
compare-and-set and Undo) and the OpenRouter key; (2) the **action buttons** — service install, tunnel
start, in-app update, wrapper create/recreate (and LiteLLM install), Claude login — by mounting the
**same block factories Config mounts**, so each runs its existing route with exactly Config's confirm,
warning and caution text, and read-only/tunnel visitors are refused exactly as in Config. **"Ask Claude
to set this up"** ships in the same phase, on every step that has a fixed server-side prompt (7 steps),
local only, through the existing `POST /api/term/pty mode=new`. **"Edit this topic"** lets a local user
rewrite a topic's, guide's, step's or hint's prose through a new local-only `POST /api/help/override`;
each edited item has **"Reset to built-in"**. **First-visit hints**: each view shows a one-line,
dismissable hint once; Setup and Help has a "Page hints" toggle and "Show hints again". One search (in
Setup and Help and in ⌘K) covers topics, steps, settings with their live values, actions, shortcuts and
capability rows. The classic UI gets no Help; a `#help` link opened there switches to the Control Room.

## 1. What exists today (re-verified on `2d2bfbd`)

| Fact | Where |
|---|---|
| Views: `showView` normalises to `board/sessions/detail/insights` | `ext_cr_boot.js:220-227`; slots built `ext_cr_board.js:912-916`, exported `viewSlots` `:3519`; insights mounted `ext_cr_boot.js:949-950` |
| Help dialog: 5 pill tabs, bare open → Coverage | `HELP_TABS` `ext_cr_dialogs.js:913-919`, `renderHelp` `:921-951`, registered `REGISTRY.help` `:4347`; bridge `on('open:help', …dialog('help', {}))` `ext_cr_boot.js:427` |
| Help data | `CAPABILITIES` `ext_cr_dialogs.js:660` (61 rows), `PROVIDER_NOTES` `:741`, `HELP_SHORTCUTS` `:759-762` (4 rows), `addHelpShortcuts` `:765` (exported `:4383`, **no caller** — grep), `TERMINAL_REFERENCE` `:769`, builders `helpCoverageTab` `:781`, `helpStatesTab` `:852`, keyboard/terminal/per-tool builders up to `:911`; `CAPABILITIES` exported `:4403` |
| Tests that pin the dialog | `tests/test_capability_table.py` (opens `dialog('help')`, asserts 61 + the Coverage stat, `:185`, `:221-254`); `tests/test_cr_modal_stack.py` uses `help` as a generic dialog (`:329`, `:349`, `:421`; harness lines open `'help'`) |
| Terminal overlay Help pill | `mkAction("Help", "help", …)` `ext_cr_term.js:162`; `_onAction` `case "help": ctx.dialog("help", {})` `:368` |
| `?` works only on the board | `bindKeyboard` `ext_cr_board.js:3338-3344`, gated by `isBoardActive()` `:3324` |
| Top-bar Help button | `ext_cr_board.js:2596-2598` (`emit('open:help')`, label `'Help'`) |
| ⌘K palette | `openTopSearch` `ext_cr_board.js:2258`, `markTerms` `:2264` |
| Config sections (10) | `var sections = [...]` `ext_cr_dialogs.js:2204`; `payload.section` honoured `:2211`; `renderSection` `:2423`; Server section mounts the blocks `:2688-2704`; Tunnel section `:2705-2740` |
| Config action blocks (closures returning one element; `null` when `crReadOnly()`) | `updateBlock()` `:1348` (409 `needs_confirm` alert "Update anyway / Cancel" `:1385-1393`, `:1418-1419`); `serviceBlock()` `:1441` (no modal confirm; status line is the caution `:1452-1454`); `claudeLoginBlock()` `:1766` (always-visible warning `cr-claude-login-warn` `:1776`; no modal confirm); `openrouterKeyBlock(onSaved)` `:1986` (restart-proxies confirm `restartPopup` `:2044-2056`, remove-key confirm `:2012`) |
| Tunnel start lives inside `renderConfig`'s closure | `postTunnelCtl` `:1161`; `pollTunnel` `:2233-2249`; `onTunnelToggle` `:2254-2265`; disclosure `<p class="cr-tunnel-disclosure">` + switch row `:2707-2723`. No modal confirm on start; the disclosure and row text are the caution |
| Wrapper/LiteLLM actions | `ext_models.js`: `runner().run` turns the server's 409 `notice` into `window.confirm` `:239-253`; `confirmRecreate` `:214-235`; `wrappers(d, repaint, rescan)` `:309-384`; `litellm(d, repaint)` `:402-414`; all exported `window.ExtModels` `:747` |
| Action routes are local-only | `/api/update/*`, `/api/service`, `/api/scheduler` → `_local_caller` `server.py:957-961`; `/api/models/wrapper` `:1032-1036`; `/api/tunnel/ctl` `:1180-1189`; secret key branch `:1065`; read-only deny-all before any body `:921`; `_local_caller` `:233` |
| Claude login is the terminal-opening path | `claudeLoginBlock.login` `:1801-1822` → `ExtLaunch.openAt('~','new','/login'|'/login --console',{gateway:'anthropic',tab:false})` (`ext_launch.js:405`) → `POST /api/term/pty mode=new`; server maps the prompt through `term_vt.LOGIN_ARGV` (`term_vt.py:3718`, `:3734`, table `:4083`) to `claude auth login`; inline it stacks the `claude-login` dialog (`:1812`, `REGISTRY['claude-login']`) |
| `POST /api/config` | `server.py:1055-1137`. NOTIFY_* local-only (`:1097`), `PENDING_CLEAN=safe` (`:1122`), BYPASS/EXTERNAL (`:1126`). **No compare-and-set today.** |
| `GET /api/config` is RO-allowed; `NOTIFY_CMD` blanked for non-local | `_RO_GET_ALLOW` `server.py:375-379`; `:683-704` |
| Health checklist | `health._item` `health.py:90-94`; `checks()` `:165-216`, ids `hook service claude-login openrouter claude-version auggie-version wrappers retention index usage`; route local-only `server.py:608-615`; `_health_module()` `:321-329` |
| SSE | `events.stream` `events.py:135`; payload `{list, sessions}`; fingerprint `:69-70` (config.json **not** watched); client `ext_cr_boot.js:318-347` |
| New-session path | `_open_pty` `term_vt.py:3506`; `_with_prompt` `:3479-3487` (string ≤4000, no leading `-`, no control char); `term_gate.guard` `term_gate.py:54` |
| App-owned JSON | `store._load_json` `store.py:11`, `_save_json` `:29`, `_update_json(path, mutate, strict, blocking, root_type)` `:882` (flock + `.lock`); precedent `config.PROMPTS_FILE` `config.py:45` + `store.save_prompt` `store.py:366` |
| Client prefs reset list | `CFG_PREF_KEYS` `ext_cr_dialogs.js:955` |
| Classic / Control Room switch | `applyQueryOverride` `ext_cr_boot.js:1228-1233` (`?ui=` → `localStorage['tracker.ui']`), `init` `:1239-1244` |
| Bundle | `page.py:23` sorts `ext_*`; the standalone `dist/tracker.py` is classic-only and inlines no `ext_*` (`scripts/bundle.py:18-20`) |
| Commit hook = full gate | `hooks/pre-commit`: every `tests/test_*.py`, one module per process |

## 2. Decisions

| # | Decision | Why |
|---|---|---|
| D1 | **A screen, not a dialog.** View `help`, mounted like Insights. Label **"Setup and Help"** (top-bar entry, page title, ⌘K section, terminal pill, `aria-label`s). The route/view id stays `help`. | Decision 4. A view keeps the top bar and rail and gets a real URL. |
| D2 | **Retire the Help dialog and the quick-peek.** `REGISTRY.help`, `renderHelp`, `HELP_TABS`, `addHelpShortcuts` are deleted. `?` and every `open:help` emit navigate to `#help/topic/<context topic>` (see §4.3). | Decision 4. |
| D3 | **Content and rules live in Python** (`help_content.py`), served by `GET /api/help`; the server decides when a step is done. | Decision 2. Done-predicates, prerequisites and the action table are server policy (conventions rule 5); drift tests import `config`, `health`, `term_vt` directly, no Node needed. |
| D4 | **State is computed live on the server** (`GET /api/help/state`). Statuses `done`, `default`, `todo`, `optional`, `blocked` (+`needs`), `unknown` (check on this machine), `info`. Never ticked because a page was viewed. | Research §1/§2. A default must not look like an achievement. |
| D5 | **"Do it here" covers both kinds of write.** (1) `POST /api/config` keys, plus the OpenRouter key through Config's own `openrouterKeyBlock`. (2) Action buttons by mounting Config's own block factories in the step: `serviceBlock`, `updateBlock`, `claudeLoginBlock`, the new shared `tunnelSwitchBlock`, and `ExtModels.wrappers` / `ExtModels.litellm`. No Help-only write route, no copied confirm text. | Decision 3. One implementation means one set of warnings; Config's existing UI tests become the proof that nothing was forked. |
| D6 | **Compare-and-set**: optional `expect` on `POST /api/config` → 409 `{error:'changed', current}` when stale. | Two tabs; Undo must not overwrite a change made elsewhere. Absent `expect` = today. |
| D7 | **Sync = signal + re-read.** BroadcastChannel `aitracker` `{type:'state-changed', keys}`; refetch on `visibilitychange → visible`; new `cfg` counter on the SSE `v` payload. Action blocks report through a new optional `opts.onChange`. | Research §6: the server is the truth. |
| D8 | **"Ask Claude" on every step with a fixed prompt** — 7 prompts (§3.1), each a fixed server-side single-line string with only server-filled path placeholders. Local, non-read-only, terminal-enabled viewers only. Ships with Do it here. | Decision 6. |
| D9 | **Recommender = rules, no LLM** (failing health first, then first `todo` with met `needs`, then optional). Top 5. | Explainable; each card says why. |
| D10 | **Client-only prefs** in localStorage, registered in `CFG_PREF_KEYS`: `cr.help.skips`, `cr.help.last`, `cr.help.hints`. | Progress is server state; skips and hint dismissal are per-browser (decision 8). |
| D11 | **`ext_zzz_help.js` / `.css`** sort last. | A load-time throw there kills nothing after it. |
| D12 | **Help text is editable from Setup and Help** into the gitignored `aitracker/help_overrides.json`, layered over the built-in text at read time, local callers only, per-item "Reset to built-in". Only prose fields are editable; checks, actions, needs, settings, agent prompts are not. | Decisions 1 and 5. The built-in module stays the source of truth the drift tests guard. |
| D13 | **First-visit hints** per view, text from the server (`help_content.HINTS`), dismissal in the browser. | Decision 8. |
| D14 | **No Help in classic.** `#help` in classic flips `tracker.ui` to `next`. | Decision 7. |
| D15 | **Delivery: one branch, three gate checkpoints, one commit per checkpoint** (the pre-commit hook *is* the full gate), one adversarial review at the end. | Decision 9. |

## 3. Data shapes and server

### 3.1 `aitracker/help_content.py` (new; pure data + small pure helpers, ≈1000 lines, mostly prose)

```python
TOPICS = [  # order = nav order
  {"id": "start", "group": "Start", "title": "Getting started", "summary": "…", "body": "markdown",
   "settings": [], "see": ["guide:first-run", "view:board"]},
  {"id": "view:board", "group": "Views", "title": "Board", "summary": "…", "body": "…",
   "caps": [1, 2, 3], "keys": ["?", "j / k", "t", "⌘K / Ctrl+K", "⌘Z / Ctrl+Z", "r"],
   "settings": ["LIVE_WINDOW", "HEADER_LINE", "SNAPSHOT_TTL_MIN"]},
  # view:sessions view:detail view:insights view:help
  # config:interface … config:data-files (slug of each of the 10 sections)
  # ref:coverage ref:states ref:keyboard ref:terminal ref:per-tool  ("render": <reference table name>)
  # concept topics: terminal, notes-queue, flags, wrappers, remote-access, classic
]
GUIDES = [
  {"id": "first-run", "rank": 10, "title": "See your sessions", "summary": "…", "steps": [
     {"id": "running", "title": "The tracker is running", "check": ("always",), "body": "…"},
     {"id": "logs", "title": "A tool's logs were found", "check": ("providers_any",), "agent": "logs"},
     {"id": "board", "title": "Read the board", "check": None, "topic": "view:board"},
  ]},
  {"id": "launch", "rank": 20, "title": "Launch and resume Claude from the browser", "steps": [
     {"id": "terminal", "check": ("cfg_eq", "TERMINAL", True), "action": "cfg:TERMINAL=on"},
     {"id": "cli", "check": ("health", "claude-version"), "agent": "cli", "goto": ("Agents", "blk:agent-claude")},
     {"id": "login", "check": ("health", "claude-login"), "needs": ["launch.terminal", "launch.cli"],
      "action": "block:claude-login"},
     {"id": "bypass", "check": ("cfg_any", "BYPASS_PERMISSIONS"), "action": "cfg:BYPASS_PERMISSIONS", "optional": True},
     {"id": "hook", "check": ("health", "hook"), "optional": True, "agent": "hook"},
  ]},
  # keep-running:  service (action block:service), LIVE_WINDOW (cfg), notify (cfg NOTIFY_CMD + agent notify)
  # openrouter:    key (action secret:OPENROUTER_API_KEY), catalog (goto Models), GATEWAY (cfg), launcher (cfg)
  # mix-models:    uv (agent uv), litellm (action block:litellm), wrapper (action block:wrappers),
  #                MIX_WRAPPER (cfg), MIX_ROLES (cfg)               — needs openrouter.key
  # remote:        start (action block:tunnel, agent cloudflared), credential (goto Tunnel), TUNNEL_READONLY (cfg)
  # housekeeping:  retention (check health retention, agent retention), PENDING_INTERVAL, PENDING_CLEAN, index
  # stay-current:  update (action block:update), claude/auggie versions (goto Agents)
]
ACTIONS = {   # the ONLY writes Help can make
  "cfg:TERMINAL=on": {"kind": "cfg", "key": "TERMINAL", "value": True, "risk": "restart"},
  "cfg:LIVE_WINDOW": {"kind": "cfg", "key": "LIVE_WINDOW", "input": "int", "risk": "reversible"},
  "cfg:PENDING_CLEAN=safe": {"kind": "cfg", "key": "PENDING_CLEAN", "value": "safe", "risk": "policy",
                             "consequence": "Each scheduled scan will delete merged worktrees and scratch dirs (never --force)."},
  "secret:OPENROUTER_API_KEY": {"kind": "block", "block": "openrouterKey", "local_only": True},
  "block:service":      {"kind": "block", "block": "service",     "local_only": True},
  "block:update":       {"kind": "block", "block": "update",      "local_only": True},
  "block:claude-login": {"kind": "block", "block": "claudeLogin", "local_only": True, "needs_terminal": True},
  "block:tunnel":       {"kind": "block", "block": "tunnel",      "local_only": True},
  "block:wrappers":     {"kind": "block", "block": "wrappers",    "local_only": True},
  "block:litellm":      {"kind": "block", "block": "litellm",     "local_only": True},
  # … one cfg:* entry per guide setting (≈12)
}
BLOCK_IDS = frozenset({"openrouterKey", "service", "update", "claudeLogin", "tunnel", "wrappers", "litellm"})
AGENT_PROMPTS = {   # single line, ≤4000, no leading '-', no control chars; {hook} {settings} filled server-side
  "logs":   "Find where Claude Code and Auggie keep session logs on this Mac (~/.claude/projects and ~/.augment/sessions) and tell me whether any exist and why ai-tracker might not see them. Read only: change nothing.",
  "cli":    "Check whether the Claude Code CLI is installed and on the PATH that a launchd service sees on this Mac. Explain what is missing and the exact fix, and run an install only after I approve it. Do not change anything else.",
  "hook":   "Help me wire the ai-tracker queued-note hook. Add {hook} to the Stop, UserPromptSubmit and SessionStart hooks in {settings}. Show me the exact diff and ask before writing. Change nothing else.",
  "notify": "Help me write an ai-tracker NOTIFY_CMD for this Mac: a JSON argv list whose first element is an absolute path to an executable, using {title} {project} {minutes}. Test it once with my approval, then print the final JSON for me to paste into Setup and Help. Do not edit any file.",
  "uv":     "Help me install uv for ai-tracker's LiteLLM wrappers. Check whether uv is on PATH, explain the install command for this Mac, and run it only after I approve. Do not install anything else.",
  "cloudflared": "Check whether cloudflared is installed and on PATH on this Mac for ai-tracker's tunnel. Explain the install command and run it only after I approve. Do not start a tunnel or install anything else.",
  "retention": "Help me check Claude Code's cleanupPeriodDays in {settings} so ai-tracker keeps older transcripts. Show the current value, propose a new one, show the exact diff and ask before writing. Change nothing else.",
}
HINTS = {   # one line each, ≤140 chars, one per Control Room view (decision 8)
  "board": "Each tile is a session. Live ones pulse; press ? for this page's help.",
  "sessions": "Every session from every tool, newest first. Filter, pin or search with ⌘K.",
  "detail": "What this session did: files, commands, agents and narration, in order.",
  "insights": "Cost, tokens and tool use across your sessions, from the local index.",
  "help": "Guides tick themselves from what this machine actually has set up.",
}
EDITABLE_FIELDS = {"topic": ("title", "summary", "body"), "guide": ("title", "summary"),
                   "step": ("title", "body"), "hint": ("text",)}
FIELD_MAX = {"title": 120, "summary": 400, "body": 20000, "text": 160}
OVERRIDES_MAX_BYTES, OVERRIDES_MAX_ENTRIES = 262144, 400
REFERENCE = {   # moved from ext_cr_dialogs.js; the SPA only renders these
  "capabilities": [[1, "Every session, all tools, newest first", "board"], …],   # the 61 rows of CAPABILITIES :660
  "providers": […],        # PROVIDER_NOTES :741
  "shortcuts": [["?", "Open Setup and Help on this page's topic"], ["Esc", "Close the topmost dialog"],
                ["⌘K / Ctrl+K", "Search sessions, help and settings"], ["r", "Refresh now"],
                ["j / k", "Move tile focus"], ["t", "Open a terminal for the focused tile"],
                ["⌘Z / Ctrl+Z", "Undo the last session removal"]],   # HELP_SHORTCUTS :759 + the 3 missing rows
  "terminal": […],         # TERMINAL_REFERENCE :769
  "states": […],           # the rows helpStatesTab :852 builds today
}
LOCAL_ONLY_HINT = "Only from the machine running the tracker"

def target_of(kind: str, ident: str) -> str          # "topic:view:board" | "guide:launch" | "step:launch.login" | "hint:board"
def builtin_item(target: str) -> dict | None         # the built-in item, or None (unknown/stale target)
def validate_override(target, field, value) -> tuple[bool, str, str | None]   # (ok, error, coerced)
def apply_overrides(manifest: dict, overrides: dict) -> dict   # pure; touches only EDITABLE_FIELDS
def manifest(overrides: dict | None = None) -> dict
# -> {"topics", "guides", "actions", "hints", "reference",
#     "agents": {id: {"prompt": <rendered>, "cwd": "~"}},
#     "edits": {target: {"fields": ["body"], "at": ts, "builtin_changed": bool}},
#     "stale_overrides": int, "version": sha1(built-in + applied overrides)}
```

`check` kinds form a closed set evaluated in `help_state.py`: `always`, `providers_any`,
`cfg_eq(key, v)`, `cfg_set(key)`, `cfg_any(key)`, `health(id)`, `or_key`, `tunnel_on`, `tunnel_cred`,
`update_ok`, `None` (info). Content cannot contain code. Prompt placeholders: `{hook}` =
realpath of the repo's `hooks/drain-notes.py` (the file `health.py:71` looks for), `{settings}` =
`os.path.expanduser("~/.claude/settings.json")`; `{title}`/`{project}`/`{minutes}` in `notify` are
literal text for the user, never filled. No placeholder is ever filled from a request.

### 3.2 `GET /api/help` → `help_content.manifest(store.load_help_overrides())`
`etag=True` (the `_json` helper supports it) over the merged version. RO-allowed (docs; overrides
are the local user's own prose, not secrets). Item fields carry the merged text; `edits` says which
fields were edited and whether the built-in text changed since (`base` hash mismatch), so the UI can say
"Built-in text changed since you edited this".

### 3.3 `aitracker/help_state.py` (new, ≈230 lines) → `GET /api/help/state`

```python
def state(handler_local: bool, readonly: bool, now=None) -> dict
# -> {"viewer": {"local", "readonly", "terminal": config.TERMINAL},
#     "cfg_version": events.cfg_version(),
#     "steps": {"launch.login": {"status": "todo"|"done"|"default"|"optional"|"blocked"|"unknown"|"info",
#                                "detail": str, "value": <eff|None>, "default": <…|None>, "needs": [...]}},
#     "guides": {"launch": {"done": 2, "total": 4, "optional_open": 1}},
#     "next": [{"step": "openrouter.key", "why": "Unlocks Models and the OpenRouter gateway"}]}  # ≤5
```
Unchanged from the first plan: config read = `_load_json(config.CONFIG_FILE)` → `apply_overrides` →
`snapshot`; `default` compares by value (a new `config.default_of(key)` over `_RESOLVERS[key]({})`, added
only if `_RESOLVERS` covers all EDITABLE keys — verify while implementing). `health(id)` / `or_key` /
service / agents only when `handler_local`, else `unknown` + `LOCAL_ONLY_HINT`; health from
`health.checks()` (TTL cache, Claude auth from the 60 s cache, never a CLI run). `NOTIFY_CMD` blanked for
non-local. `blocked` = a `needs` step not `done`/`default`. Route beside `/api/health`; `_help_module()`
mirrors `_health_module()`; `/api/help` and `/api/help/state` join `_RO_GET_ALLOW`.

### 3.4 New route: `POST /api/help/override` (help text edits)

- Body `{target, field, value}` sets one field; `{target, field, reset: true}` resets one field;
  `{target, reset: true}` resets every field of that item ("Reset to built-in").
- Guards, in order: the existing origin/auth/read-only deny-all (`server.py:915-922`, before the body is
  read) → `_local_caller(self)` (403 with its message; refuses proxied, tunnelled, cross-origin, non-loopback) →
  `help_content.builtin_item(target)` exists (else 404 `unknown help item`) → `field in EDITABLE_FIELDS[kind]`
  (else 400) → `validate_override` (str; `len ≤ FIELD_MAX[field]`; no control chars except `\n` and `\t`
  in `body`; single line for `title`/`summary`/`text`; non-empty after strip — an empty value is a reset)
  → 400 with the reason.
- Write: `store.set_help_override(target, field, value, base_hash, now)` /
  `store.reset_help_override(target, field=None)` → `store._update_json(config.HELP_OVERRIDES_FILE, mutate,
  strict=True)`. `mutate` refuses (ValueError) when the serialised result exceeds `OVERRIDES_MAX_BYTES` or
  `OVERRIDES_MAX_ENTRIES` → 413 `{error: 'help edits are full (256 KiB)'}`; `OSError` → 503. File shape:
  `{"version": 1, "entries": {"step:launch.login": {"body": {"text": "…", "at": 1767000000, "base": "<sha1 of the built-in body>"}}}}`.
- `store.load_help_overrides()` = `_load_json(config.HELP_OVERRIDES_FILE, {})`, read live; a malformed
  file reads as `{}` (built-in text shows).
- Response `{ok, version, item: <merged item>, edits: <that item's edit record>}`; the SPA re-renders and
  posts `state-changed`.
- Merge order: built-in item → override fields (`apply_overrides`, prose only). An override for a target
  that no longer exists is skipped and counted in `stale_overrides` (shown as "N old edits no longer match a
  topic" with a "Remove them" button = per-target resets); it is never deleted automatically.
- `config.py`: `HELP_OVERRIDES_FILE = os.path.join(_HERE, "help_overrides.json")` beside `PROMPTS_FILE`
  (`:45`). `.gitignore`: add `help_overrides.json` and `help_overrides.json.lock`.
- Drift tests keep guarding the built-in text because they import `help_content.TOPICS/GUIDES/HINTS/ACTIONS`
  directly, never the merged manifest (§5 tests).

### 3.5 Server changes to existing routes
- `POST /api/config` (non-secret branch, before the write `server.py:1131`): optional `expect`, coerced
  by the same validator; invalid → 400; stale → 409 `{"error": "changed", "key", "current"}` (`NOTIFY_CMD`
  blanked for non-local).
- `config.py`: `LOCAL_ONLY_KEYS = frozenset({"NOTIFY_CMD", "NOTIFY_MIN_TURN", "BYPASS_PERMISSIONS",
  "EXTERNAL_TERMINAL"})`; `server.py:1097` and `:1126` read it (no behaviour change).
- `events.py`: `_cfg_version` bumped in `sweep()` when `config.CONFIG_FILE`'s stat changes; payload
  `{list, sessions, cfg}`; `cfg_version()` accessor.
- No change to `/api/service`, `/api/update/*`, `/api/tunnel/ctl`, `/api/models/wrapper`, `/api/term/pty`:
  Help calls them through the shared blocks with the same bodies Config sends.

### 3.6 Conventions data notes (added to `.claude/rules/conventions.md`, data-note block, in the P1/P2 commit)

> *Data note (Setup and Help state): `aitracker/help_state.py` reads only what `GET /api/config`,
> `/api/health`, `/api/usage/openrouter?peek=1`, `/api/tunnel` and the providers' `available()` already
> read. It runs no process (Claude auth from the 60 s cache only), opens no socket and writes nothing. Its
> non-local answer carries no health, auth, agent or service field.*

> *Data note (help text overrides, user-approved 2026-12-24: "App-owned override file"):
> `aitracker/help_overrides.json` (gitignored, written through `store._update_json`, atomic, read live)
> holds only the Setup and Help prose a local caller edited: per item its `title`/`summary`/`body` (topics,
> guides, steps) or `text` (page hints), each with its edit time and a hash of the built-in text it
> replaced. Only `POST /api/help/override` from a local caller (`server._local_caller`; never read-only,
> proxied or tunnelled) writes it, and Reset to built-in removes an entry. `GET /api/help` layers it over
> `aitracker/help_content.py` at read time. It never holds a check, action, prerequisite, setting key,
> agent prompt or credential, is capped at 256 KiB, touches no session log, starts no process and opens
> no socket.*

The existing Decision 8 note ("version counters and session ids") gains "and a config counter".

## 4. Front end

### 4.1 Files
- **New `aitracker/web/ext_zzz_help.js`** (≈1100 lines). IIFE that sets `window.CR.help`; nothing touches
  the DOM at load. Holds: `parseHelpHash(h) -> {kind:'home'|'topic'|'guide'|'search', id, step, q} | null`,
  `helpHref(route)`, `open(p)` (`{topic?, newTab?}` → set hash / named tab), `load()`, `mount(slotEl, ctx)`,
  `renderHome/renderTopic/renderGuide/renderRail/renderReference(name)`, `mdLite(text) -> Node`
  (escape-first: paragraphs, lists, inline code, code blocks, links only to `#help/…` / `#config/…`; used for
  built-in and edited text alike, so an edit cannot inject markup or an external link),
  `runAction(actionId, input)`, `undoLast()`, `mountBlock(stepEl, blockId)`, `askClaude(agentId)`,
  `editItem(target)`, `buildIndex(manifest, cfg, extra)`, `search(entries, q, opts)` (pure), `showMe(anchor)`,
  `sync` (BroadcastChannel + visibility + SSE), `hint(view, slotEl)`, `hintsPref()/setHintsPref(p)`.
- **New `aitracker/web/ext_zzz_help.css`**: `.cr-help-screen` grid (`240px | 1fr | 260px`), rail, chips,
  do-it card, `.cr-help-block` frame around a mounted Config block, preview diff, Undo snackbar, show-me
  ring, `.cr-help-edit` editor, `.cr-hint` strip. Tokens only. ≤900px rail → sticky "Step 3 of 5 ▾";
  ≤600px nav → drawer.
- **`ext_cr_board.js`**: `els.viewHelp` slot (`:912-916`, `:967`, `viewSlots` `:3519`). Replace the Help
  button (`:2596-2598`) with the top-bar entry **"Setup and Help"** (`glyph('help')` + label, `aria-label`
  "Setup and Help", `emit('open:help', {})` → home). Delete the board-only `?` branch (`:3342-3346`).
  ⌘K `renderTopSearch`: a "Setup and Help" section from `CR.help.search`; `?…` help only, `>…` settings +
  actions only.
- **`ext_cr_boot.js`**: `showView` accepts `help` (`:221` + a `viewHelp.hidden` line) and calls
  `CR.help && CR.help.hint(view, slot)` after the switch. Mount `CR.help.mount(els.viewHelp, ctx)` next to
  insights (`:949`). Replace the bridge `:427` with `on('open:help', function (p) { CR.help ? CR.help.open(p
  || {}) : toast({title: 'Setup and Help failed to load'}) })`. One global `?` keydown (skip typing targets,
  `.xterm, #cr-term-root`) → `emit('open:help', {topic: currentHelpTopic()})` where `currentHelpTopic()` =
  the active Config section's `data-help-topic` if Config is topmost, else `view:<state.view>`.
  `routeFromHash()` on init and `hashchange`: `#help…` → view `help`; `#config/<Section>?show=<anchor>` →
  `dialog('config', {section})` then `CR.help.showMe(anchor)`. Skip in a `?tty=` standalone terminal tab.
  SSE `v.cfg` changed → `emit('config:changed')`. `applyQueryOverride` (`:1228`): also
  `if (/^#help(\/|$)/.test(location.hash)) localStorage.setItem('tracker.ui', 'next')` — a `#help` link
  opened in classic lands in the Control Room (D14).
- **`ext_cr_term.js`**: pill `mkAction("Setup and Help", "help", …)` (`:162`); `_onAction` `case "help"`
  (`:368`) → `ctx.emit('open:help', {topic: 'concept:terminal', newTab: true})` (the overlay is modal; a
  new named tab keeps the terminal in place — decision 11).
- **`ext_cr_dialogs.js`**:
  - **Delete** `renderHelp` + `HELP_TABS` (`:913-951`), `REGISTRY.help` (`:4347`), `addHelpShortcuts`
    (`:765`, export `:4383`), the five tab builders and the data literals `CAPABILITIES` / `PROVIDER_NOTES` /
    `HELP_SHORTCUTS` / `TERMINAL_REFERENCE` (`:660-911`) — the data moves to `help_content.REFERENCE`, the
    rendering to `CR.help.renderReference`. Keep `providerNoteFor` (export `:4381`) reading from a small
    `PROVIDER_NOTES` it still needs, *or* point it at `CR.help` data — decide by grepping its callers in P3;
    the `CAPABILITIES` export (`:4403`) is removed.
  - **Export the action blocks** on `CR.dialogs.blocks = {service: serviceBlock, update: updateBlock,
    claudeLogin: claudeLoginBlock, openrouterKey: openrouterKeyBlock, tunnel: tunnelSwitchBlock}`.
  - **Optional `opts` on each block** (Config call sites pass nothing → identical behaviour):
    `serviceBlock(opts)` calls `opts.onChange(st)` after `st` is assigned in `act()` (`:1486-1501`) and in
    the deferred branch; `updateBlock(opts)` after `post()`/`applyNow()` settle (`:1404-1423`);
    `claudeLoginBlock(opts)` at the end of `load()` (`:1790-1800`); `openrouterKeyBlock(onSaved)` unchanged
    (Help passes its own `onSaved`).
  - **Extract `tunnelSwitchBlock(opts)`** from `renderConfig`: the disclosure `<p>` (`:2707-2711`), the
    switch row + status (`:2716-2723`), `onTunnelToggle` (`:2254-2265`) and `pollTunnel` (`:2233-2249`)
    move into one factory that takes `{tunnel, onChange(tunnel, resp)}` and owns its own poll. Config's
    Tunnel branch calls it with an `onChange` that assigns its `tunnel`, fetches the reveal when
    `resp.generated` (as today) and calls `renderSection()`. Help's `onChange` refetches help state and,
    when `resp.generated`, shows "New credentials were made — see them in Config → Tunnel" with Go do it
    (`blk:tunnel-cred`). Returns `null` under `crReadOnly()` like the others.
  - `serverRow` sets `data-help-anchor="cfg:<KEY>"` on the row; explicit anchors on `blk:service`,
    `blk:update`, `blk:claude-login`, `blk:or-key`, `blk:agent-claude`, `blk:agent-auggie`,
    `blk:wrapper-create`, `blk:model-sync`, `blk:tunnel-start`, `blk:tunnel-cred`.
  - `postConfigValue` success → `CR.help && CR.help.signal([key])`.
  - Config listens for `config:changed` / BroadcastChannel → re-fetch `/api/config`, `renderSection()` if open.
  - Each section header gets a `?` icon (`aria-label="Setup and Help for <Section>"`) →
    `emit('open:help', {topic: 'config:<slug>', newTab: true})`; the panel carries `data-help-topic`.
  - `CFG_PREF_KEYS` (`:955`): `helpSkips: 'cr.help.skips'`, `helpLast: 'cr.help.last'`,
    `helpHints: 'cr.help.hints'` (so Config → Interface "Reset to defaults" clears them).
- **`ext_models.js`**: no change; Help calls the exported `ExtModels.load/wrappers/litellm`.

### 4.2 Routes (hash)
`#help` home · `#help/topic/<id>` · `#help/guide/<gid>` (first not-done step) · `#help/guide/<gid>/<sid>` ·
`#help/topic/<id>?edit=1` (editor open) · `#help/search?q=<urlencoded>` · `#config/<Section>?show=<anchor>`.
Every link is a real `<a href>`. Ids match `^[a-z0-9:.-]+$`; anything else → home.

### 4.3 `?` and "Setup and Help"
- Top-bar "Setup and Help" → `#help` (home). `?` on a view → `#help/topic/view:<view>` in place (the
  previous hash is a history entry, so Back returns). `?` or a section `?` while Config is topmost, and the
  terminal pill → the same route in the named tab `aitracker-help` (`window.open(href, 'aitracker-help')`),
  so the dialog or terminal stays where it was. `?` in a typing target or an xterm does nothing.

### 4.4 "Do it here" — config writes (`runAction`, kind `cfg`)
1. The card shows `KEY: <current> → <new>`, the risk line, badges `Restart needed` / `Only from this
   machine` (from `LOCAL_ONLY_KEYS`) / `View-only`.
2. `reversible` → `POST /api/config {key, value, expect: current}` → snackbar "LIVE_WINDOW 300 → 120 ·
   Undo" (10 s); Undo = `POST {key, value: old, expect: new}`. `restart` / `policy` → a confirm naming the
   consequence first; no Undo for `policy`.
3. 409 → "Changed in another tab: now `<current>`", re-read, no retry. 403 → the server's message.
   Read-only → card disabled with "View-only: open this on the machine running the tracker"; no POST.
4. After any result: refetch `/api/help/state`, update the rail, `signal([key])`.

### 4.5 "Do it here" — action buttons (`mountBlock`, kind `block`)
- `mountBlock(stepEl, blockId)`: when `viewer.local && !viewer.readonly` (and, for `claudeLogin`,
  `viewer.terminal`), build `CR.dialogs.blocks[blockId]({onChange: refresh})` (or, for `wrappers` /
  `litellm`, `ExtModels.load(function (d) { … ExtModels.wrappers(d, repaint, rescan) })` with
  `repaint = reload + re-render + refresh` and `rescan = ExtModels.load(cb, true, true)`), wrap it in
  `<div class="cr-help-block" data-block="<id>">`, and append it under the step text. Otherwise show the
  step's "Only from the machine running the tracker" note and a Go do it link. A block that returns `null`
  (client `crReadOnly()`) gets the same note.
- **Confirms and warnings are Config's own**, because the code is: update's 409 `needs_confirm` alert with
  the server's terminal-count text; LiteLLM install's and wrapper create/recreate's server 409 `notice`
  confirms (`runner().run`, `confirmRecreate`); the OpenRouter key's `restartPopup` confirm and remove-key
  confirm; the tunnel disclosure + row caution (now in `tunnelSwitchBlock`); the service status caution
  ("takes over when you stop make serve"); Claude login's `cr-claude-login-warn` line. Decision 10 adds a
  modal confirm to **service install, tunnel start and Claude login inside the shared `serviceBlock`,
  `tunnelSwitchBlock` and `claudeLoginBlock`**, each naming the effect; Config and Help therefore show the
  same new confirm from the same code. Cancel sends nothing; the existing action route runs only after
  the shared confirm is accepted.
- **Refusal is the server's**, unchanged: read-only deny-all (`server.py:921`), `_local_caller` on every
  action route (§1). Help never calls a route Config doesn't call, with a body Config doesn't send.
- **Claude login from Help.** `claudeLoginBlock.login` opens `claude auth login` through `ExtLaunch.openAt`
  → `POST /api/term/pty mode=new prompt '/login'` → `term_vt.LOGIN_ARGV`; inline it stacks the existing
  `claude-login` dialog over the Help view (the dialog stack is view-independent), and on end calls
  `load(true, ended)` → `opts.onChange` → Help refetches state; `launch.login` ticks from health
  `claude-login` (the fresh `/api/claude/auth?fresh=1` the block already makes refreshes the cache
  `help_state` reads). With `TERMINAL` off, `term_gate.guard` refuses and the block shows "Log in failed:
  …"; Help avoids that by blocking the step on `launch.terminal`.
- `update` and `service` end with `window.location.reload()` after a restart; the `#help/guide/…` hash
  survives, so the user lands back on the same step.

### 4.6 "Ask Claude to set this up" (same phase as Do it here)
Shown on a step with `agent` when `viewer.local && viewer.terminal && !viewer.readonly`. A confirm shows
the rendered prompt verbatim, the folder `~`, and "Claude asks before each edit (normal permissions).
Nothing runs until you approve in the terminal." Then `ExtLaunch.openAt('~', 'new', manifest.agents[id].prompt,
{})` — the normal launch path (`POST /api/term/pty mode=new`, `term_gate.guard`, the user's configured
gateway, `gateway.add_session_flags` as for any New session). The step shows "Claude is working on this
in terminal <n> · Open" (sessionStorage) and ticks when `/api/help/state` sees the check pass (for
`logs`/`cli`/`cloudflared`, a re-read after the terminal closes). Help adds no flag, sends no user text,
writes no file. Manual instructions stay visible beside the button.

### 4.7 "Edit this topic" (help text overrides)
- Topic, guide and step headers show **Edit** when `viewer.local && !viewer.readonly`; hints are edited
  from Setup and Help → "Page hints" (a list of the five hints with Edit). Edit swaps the prose for
  `<textarea>`s per editable field (counter `n / FIELD_MAX`), buttons **Save**, **Cancel**, and — on an
  edited item — **Reset to built-in** (confirm: "Replace your text with the built-in text? Your edit is
  removed."). Save → `POST /api/help/override` per changed field; the response's `item` re-renders.
- An edited item shows a small `Edited` chip; if `builtin_changed`, the chip reads `Edited · built-in text
  changed since` with a "Compare" disclosure showing the current built-in text read-only.
- Non-local viewers see the merged text and the `Edited` chip, never the Edit button; the server refuses
  anyway.

### 4.8 First-visit hints
- `CR.help.hint(view, slotEl)` after each `showView`: if `hintsPref().off` or `view ∈ dismissed`, nothing;
  else insert one `<div class="cr-hint" role="note">` at the top of the slot: hint text, "Learn more" →
  `#help/topic/view:<view>`, and **Got it** (adds the view to `dismissed`). Text from `manifest.hints`
  (merged with edits). No hint before `/api/help` has loaded; no hint in classic.
- Pref `cr.help.hints` = `{"off": false, "dismissed": ["board", …]}`.
- Setup and Help home, section "Page hints": toggle **Show a one-line hint on each page's first visit**
  (On/Off) and button **Show hints again** (clears `dismissed`).

### 4.9 Go do it in the app + Show me, and search
Unchanged from the first plan (named tab `aitracker-app`, `showMe` ring, "Waiting for this to change…");
it remains for steps with no inline action (`goto` only: Agents versions, Models catalog, Tunnel
credentials). Search: entries `{kind, id, title, text, href|action, value?, modified?}`; kinds `Topic`,
`Step`, `Setting`, `Action`, `Shortcut`, `Capability`, `Guide`, `Hint`; ranking exact 100 > prefix 60 >
word-prefix 40 > all tokens in title 30 > summary 15 > body 5; AND; `[A-Z_]{3,}` boosts settings; cap
30; no frecency; `@modified` = settings ≠ default; `@edited` = items with help-text edits. Searches the
merged (edited) text.

## 5. Phases and gate checkpoints

One worktree off `personal/main` (`git fetch personal`), one branch. **Between checkpoints** each phase
runs only its own modules: `unset TRACKER_AUTH OR_KEY_CMD; python3 -m unittest -q tests.<m> …` (one
process per listed module group; never the whole suite in one process). **At each checkpoint**: `git
fetch personal`; if behind, `/branch-sync`; then **one commit** — the pre-commit hook runs the full gate
(every module, one per process); a red hook blocks the commit and the checkpoint is not done. Record head
+ base SHA on each checkpoint result. Each new test is proven red by the listed reversion before the
checkpoint commit.

### Checkpoint A — server (P1 + P2), commit 1

**P1 — Content, state, CAS, cfg counter.** `help_content.py` (TOPICS, GUIDES, ACTIONS, AGENT_PROMPTS,
HINTS, REFERENCE copied verbatim from the JS literals, helpers), `help_state.py`, `GET /api/help`,
`GET /api/help/state`, `_help_module`, RO allowlist, `LOCAL_ONLY_KEYS`, `expect` CAS, `events` `cfg`,
the help-state data note.
- `tests/test_help_content.py` (pure Python): `test_every_view_has_topic_and_hint` (regex the view names in
  `showView`, ≥4 now / ≥5 after P3; each has `view:<v>` topic and a `HINTS[v]` ≤140 chars, single line);
  `test_every_config_section_has_topic` (parse `var sections = [...]`, ≥10);
  `test_every_editable_key_is_documented` (EDITABLE ∪ SECRET_EDITABLE ∪ TUNNEL_EDITABLE ⊆ topic settings ∪
  `HELP_EXEMPT`); `test_every_health_check_is_bound`; `test_actions_valid` (cfg: key ∈ EDITABLE/SECRET,
  fixed value passes `VALIDATORS`, `RESTART_REQUIRED` ⇒ `risk == "restart"`; block: `block ∈ BLOCK_IDS`);
  `test_needs_and_see_resolve`; `test_ids_unique_well_formed`; `test_check_kinds_closed`;
  `test_agent_prompts_pass_pty_guard` (`term_vt._with_prompt(["claude"], p)` → len 2 for every rendered
  prompt); `test_agent_prompts_are_not_login_rows` (`p.strip() not in term_vt.LOGIN_ARGV` and ≠
  `"auggie auth login"`); `test_every_agent_is_used` (each AGENT_PROMPTS id appears on ≥1 step, each step
  `agent` resolves); `test_reference_capabilities` (61 rows, `[int, str, str]`, ids unique).
- `tests/test_help_state.py`: default vs done vs todo; blocked; non-local → `unknown`, no local fields,
  `NOTIFY_CMD` blanked; `next` order; integration `/api/help` 200 + ETag, `/api/help/state` for a
  read-only tunnel visitor 200 with no local fields.
- `tests/test_config_cas.py`: match → 200; stale → 409 + current; invalid expect → 400; absent unchanged.
- `tests/test_events.py`: a config.json touch bumps `cfg`, not `sessions`.
- Run: `tests.test_help_content tests.test_help_state tests.test_config_cas tests.test_events
  tests.test_cr_routes` (it posts to `/api/config`).
- Prove red: drop one EDITABLE key from every topic; add a fake section; break the CAS compare; remove
  `CONFIG_FILE` from the fingerprint; make one prompt `/login`; drop one CAPABILITIES row.

**P2 — Help text overrides (server).** `HELP_OVERRIDES_FILE`, `.gitignore`, `store.load_help_overrides /
set_help_override / reset_help_override`, `help_content.validate_override / apply_overrides /
builtin_item`, `POST /api/help/override`, merge in `GET /api/help`, the override data note.
- `tests/test_help_overrides.py`: set → GET shows merged text + `edits`; reset field / reset item →
  built-in; unknown target 404; non-editable field (`check`, `action`, `agent`, `needs`) 400 and never
  merged even if hand-written into the file; over `FIELD_MAX` 400; control char 400; file over 256 KiB
  413; read-only 403 before body; tunnel/proxied/cross-origin 403 (`_local_caller`); malformed file →
  built-in; stale target counted, not shown; `builtin_changed` when the base hash differs; ETag changes
  after a write; the drift tests' built-in import is unaffected by a file override (one test edits a
  step's body via the file and asserts `help_content.GUIDES` unchanged).
- Run: `tests.test_help_overrides tests.test_help_content tests.test_help_state`.
- Prove red: let `apply_overrides` copy every key; drop `_local_caller`; drop the size check.
- **Checkpoint A gate** → commit "Add the Setup and Help content, state and text-override server".

### Checkpoint B — the screen, read side (P3 + P4 + P5), commit 2

**P3 — Setup and Help screen; retire the dialog.** View slot, mount, router, home/topic/guide/rail,
`renderReference`, `mdLite`, top-bar "Setup and Help", global `?`, section `?`, `open:help` bridge,
terminal pill, classic `#help` switch, the §4.1 deletions in `ext_cr_dialogs.js`.
- `tests/test_help_screen_exec.py` (Node harness from `test_render_smoke.py`): `#help/guide/launch/login`
  → exactly one `aria-current="step"`; a blocked step has no `<a>` and shows "Cannot start yet"; bad topic
  → home; every topic renders; `ref:coverage` shows the manifest's capability count; `?` on detail →
  `#help/topic/view:detail`; `?` in an input → nothing; `?` with Config topmost → `window.open` to
  `aitracker-help` with `config:<slug>`; exactly one `'?'` keydown handler (string test on boot +
  board); top bar has no `'Help'`-only button and has one "Setup and Help"; `CR.dialogs.open('help')` is
  not registered; terminal pill text is "Setup and Help"; `#help` with `tracker.ui=classic` → `next` after
  `applyQueryOverride`; `mdLite` renders `<script>` as text and drops an `https://` link.
- Rewrite `tests/test_capability_table.py`: Python asserts `help_content.REFERENCE["capabilities"]` has 61
  rows; exec asserts the `ref:coverage` render shows that same number (no literal). Edit
  `tests/test_cr_modal_stack.py`: replace `'help'` in the host loop (`:329`) and harness with `'flags'`/
  `'config'`, the order test (`:349`) and legacy tail (`:421`) with `'flags'`; delete
  `test_capability_table_renders_from_the_shared_registry` (moved).
- Run: `tests.test_help_screen_exec tests.test_capability_table tests.test_cr_modal_stack
  tests.test_render_smoke tests.test_page_bundle tests.test_ui_modules tests.test_cr_topsearch`.
- Prove red: two `aria-current`; link a blocked step; leave `REGISTRY.help`; remove the classic switch.

**P4 — Search everywhere + first-visit hints.** `buildIndex`/`search`, help-screen search, ⌘K section,
`?`/`>` prefixes, `@modified`/`@edited`; `hint()`, pref, home "Page hints" toggle + "Show hints again".
- Exec (in `tests/test_help_screen_exec.py`): `LIVE_WINDOW` → Setting first; `openrouter key` → Step +
  Action; `undo` → Shortcut; `?pin` → no sessions; `>` → Setting/Action only; cap 30; AND; first
  `showView('board')` renders one `.cr-hint`; Got it → none on the next visit; toggle off → none on any
  view; Show hints again → back; no hint before `/api/help` loads.
- Run: `tests.test_help_screen_exec tests.test_cr_topsearch tests.test_cr_search_parity tests.test_render_smoke`.
- Prove red: OR matching; hint ignores `dismissed`.

**P5 — Edit this topic (UI).** Edit / Save / Cancel / Reset to built-in, `Edited` chip, Compare, Page-hint
edits, stale-edit notice.
- Exec: Save posts `{target, field, value}` only for changed fields; Reset posts `{target, reset: true}`
  after a confirm; non-local viewer has no Edit button; a 403/413 shows the server's message; an edited
  hint shows on the next `showView`.
- Run: `tests.test_help_screen_exec tests.test_help_overrides`.
- Prove red: Edit visible to a non-local viewer; Reset without confirm.
- **Checkpoint B gate** (also restart a test server on a spare port, never `pkill -f aitracker`; load
  `/#help`, `/#help/guide/openrouter/key`, `/#help/topic/view:board?edit=1`; console clean at desktop,
  ≤900px, ≤600px) → commit "Add the Setup and Help screen and retire the Help dialog".

### Checkpoint C — the write side (P6 + P7 + P8), commit 3

**P6 — Do it here (config writes) + Ask Claude.** `runAction`, preview, Undo, confirms, OR key via
`CR.dialogs.blocks.openrouterKey`, BroadcastChannel, visibility refetch, SSE `cfg` → `config:changed`,
Config listener; `askClaude` + confirm + hand-off + watch, all 7 prompts.
- Exec: apply carries `expect`; Undo posts old with `expect` = new; 409 renders "Changed in another tab",
  no retry; read-only → no POST; `restart` action confirms first; a channel message → one state refetch;
  Ask Claude absent when `viewer.local` or `terminal` is false; its `openAt` args equal `('~', 'new',
  manifest.agents[id].prompt, {})`; the confirm shows the prompt verbatim; every step with `agent` renders
  the button.
- Run: `tests.test_help_screen_exec tests.test_config_cas tests.test_cr_dialogs_config_exec`.
- Prove red: drop `expect`; auto-retry on 409; append a user string to the prompt.

**P7 — Action buttons in guide steps.** `CR.dialogs.blocks`, `opts.onChange` on the three blocks,
`tunnelSwitchBlock` extraction, `mountBlock`, `ExtModels` wiring.
- Exec (`tests/test_help_blocks_exec.py`): each `block:*` step mounts exactly the element its Config
  factory builds (`.cr-svc-block`, `.cr-update-block`, `.cr-claude-login-block`, `.cr-tunnel-disclosure`
  + switch, `.mixwrappers`, `.mixlitellm`); with `viewer.local` false none mounts and the note shows;
  update's 409 `needs_confirm` renders "Update anyway" inside the step; a wrapper create's 409 `notice`
  reaches `window.confirm` verbatim; `onChange` → one `/api/help/state` refetch. Service install, tunnel
  start and Claude login each open the **shared confirm naming the effect** both in Config and in the
  mounted Help block; Cancel leaves the action route uncalled and accepting calls it once.
- Python (`tests/test_help_content.py`): `test_block_ids_exported` — every `BLOCK_IDS` member appears in
  the `CR.dialogs.blocks = {…}` literal or the `ExtModels` export (`ext_models.js:747`).
- Config's existing UI tests change with the new shared confirms and must stay green (they are the
  "not copied" proof): `tests.test_update_settings_ui tests.test_claude_login_settings_ui
  tests.test_cr_tunnel tests.test_tunnel_readonly tests.test_service tests.test_models_ui
  tests.test_cr_dialogs_config_exec`; the service, tunnel and Claude-login tests now confirm the named
  effect before asserting the action.
- Run: the above + `tests.test_help_blocks_exec tests.test_help_content`.
- Prove red: copy the tunnel disclosure into Help instead of mounting the block (the exec test checks the
  element came from `CR.dialogs.blocks.tunnel`); drop `onChange` in `serviceBlock`; remove the new
  confirm from any of the three shared blocks (its Config and Help exec tests go red).

**P8 — Go do it + Show me.** `data-help-anchor`s, `#config/...` route, `window.name`, `showMe`.
- Python: every step `goto` anchor is a literal `data-help-anchor` or a `serverRow(…, 'KEY'` call.
- Exec: `#config/Server?show=cfg:NOTIFY_CMD` opens Config on Server and rings one element; Esc clears it.
- Run: `tests.test_help_content tests.test_help_screen_exec`.
- Prove red: rename an anchor.
- **Checkpoint C gate** + the three-width manual check → commit "Add Do it here, Ask Claude and Show me to
  Setup and Help".

### End
One adversarial review (`opus`, split into 2-3 agents by area — server/overrides, screen/hints/search,
writes/blocks — with grep + `sed` ranges, never a whole-diff read). Reconcile in the durable file
(`reports/help-center-review.md`), apply accepted fixes with a cheaper agent, re-run the touched modules,
then `/branch-sync`, the final full gate (commit hook), and push the branch to `personal`.

## 6. Risky spots and fallbacks

1. **Load-time throw kills later files.** `ext_zzz_help.js` sorts last, IIFE, no DOM at load; the render
   smoke runs the assembled page. Fallback: `CR.help` missing → the top-bar entry and `?` toast "Setup and
   Help failed to load" instead of doing nothing; every other view is unaffected.
2. **Retiring the dialog breaks something that opened it.** All three openers (`ext_cr_boot.js:427`,
   `ext_cr_board.js:2597/:3344`, `ext_cr_term.js:368`) move to `open:help`; P3's test asserts
   `REGISTRY.help` is gone and greps for `dialog('help'`/`dialog("help"` returns nothing in `web/`.
3. **The shared blocks behave differently outside Config.** They close over `crReadOnly`, `crCall`,
   `toast`, `open` — module-level in `ext_cr_dialogs.js`, not Config-specific — except the tunnel controls,
   which is why `tunnelSwitchBlock` is extracted rather than reached into. Fallback per block: if a block
   throws while mounting, the step shows Go do it + Show me to the same block in Config.
4. **Claude login dialog over a non-Config view.** The `claude-login` dialog stacks on the modal root,
   which is view-independent; P7's exec test mounts it from the Help slot. Fallback: Go do it to
   `blk:claude-login`.
5. **Two tabs racing a write.** CAS (409) + re-read; Undo is CAS too. Help-text edits are last-write-wins
   per field (prose, local user only); acceptable.
6. **An edit hides a later built-in fix.** `builtin_changed` chip + Compare; Reset to built-in is one
   click; drift tests never read the merged text.
7. **Status lies.** Defaults read "Already set (default)"; proxy checks say what they check; local facts
   on a phone read "Check on this machine".
8. **Ask Claude edits the wrong file.** Prompts demand a diff and approval; normal permissions; the tick
   comes from the server's own check; manual steps always shown.
9. **State cost.** `health.checks()` TTL-cached; `/api/help/state` fetched on open, focus, signal, SSE
   `cfg`, block `onChange` only; one in flight, ≥1 s apart.
10. **Commit hook runtime (180–380 s) and OOM.** Only three commits; the hook runs one module per
    process; give the commit Bash a >6 min timeout.

## 7. Deliberately not built (YAGNI)

- **Auto-launched tours / coach-mark sequences.** Only opt-in single-element Show me and one-line hints.
- **Server-side per-user progress.** Progress is server *state*; skips and hint dismissal are per-browser.
- **An LLM "ask the docs" chat**, vector or fuzzy search, frecency.
- **Editing checks, actions, prerequisites, agent prompts or reference tables from the UI**, markdown
  files on disk, i18n, images/videos per step, external doc links.
- **A Help-only write route or copied confirm text** for any action button.
- **Help in the classic UI** (D14).
- **A keyboard-shortcut registry refactor** — the drift test enforces completeness.
- **Help-text history beyond one edit per field** (Reset to built-in is the only undo).

## 8. Decided 2026-12-24

Decided (see `reports/help-center-decisions.md`): content in Python (D3); Do it here covers config writes
and the action buttons with Config's own confirms (D5); "Setup and Help" replaces the Help button, `?`
opens it in context, dialog and quick-peek retired (D1, D2); text edits into `help_overrides.json` with
Reset to built-in (D12); Ask Claude with Do it here on every step with a fixed prompt (D8); no classic
Help (D14); first-visit hints in this build (D13); three checkpoints, one review (D15).

The two questions left by the first draft are now closed (decisions 10 and 11):
1. **Service install, tunnel start and Claude login gain a confirm, in Config and in Help.** It names the
   effect and lives in the shared `serviceBlock`, `tunnelSwitchBlock` and `claudeLoginBlock`, so both
   surfaces get it from one implementation. Config's existing service, tunnel and Claude-login UI tests
   are updated to confirm before the action; the shared exec test goes red without each confirm (§4.5,
   P7).
2. **`?` opens Setup and Help in context.** On a normal view it navigates in place to
   `#help/topic/view:<view>` (Back returns). With a Config dialog or the terminal overlay open it opens
   the matching topic (`config:<slug>` or `concept:terminal`) in the named second tab
   `aitracker-help`, leaving the dialog or terminal and its half-typed input in place. It does nothing
   while a typing target or xterm has focus (§4.3).

## 9. Definition of done

- "Setup and Help" top-bar entry; `#help` home (search, next step, guide cards, Page hints), topics,
  reference pages and 8 guides; the Help dialog and quick-peek are gone.
- The rail shows done/default/todo/optional/blocked/unknown in words.
- Do it here: config writes with preview, CAS, Undo; the OpenRouter key; service install, tunnel start,
  update, wrapper create/recreate, LiteLLM install and Claude login through Config's own blocks and
  confirms; refused for read-only and remote viewers by the server.
- Ask Claude on the 7 prompt steps, local only.
- Edit this topic / Reset to built-in, local only, ≤256 KiB, built-in text still guarded by drift tests.
- First-visit hints on all five views, dismissable, toggle + Show hints again.
- `?` contextual on every view and Config section; `#help` in classic opens the Control Room.
- Search in Setup and Help and ⌘K finds topics, steps, settings (with value), actions, shortcuts,
  capabilities and hints.
- Three checkpoint commits green through the pre-commit gate, every new test shown red by its listed
  reversion, a clean console at three widths, one adversarial review reconciled, branch pushed to
  `personal`.
