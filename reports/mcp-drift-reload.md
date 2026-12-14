# MCP drift badge + Reload MCP — durable file

Worktree: `.claude/worktrees/mcp-drift-reload`, branch `worktree-mcp-drift-reload`, base `personal/main` b9422e7.

## Contract (verbatim, user 2026-12-14)

Feature for ai-tracker: let me see when a Claude session is running with a stale MCP server list,
and reload it from the dashboard in one click — the same fix I did by hand today.

### Why (observed 2026-12-14)
- A background job (pre-warmed `claude bg-spare` process, started 11:49) never showed `hodor`,
  a user-scope HTTP server in ~/.claude.json `mcpServers`. Claude Code reads MCP config ONCE at
  process start; `/mcp reconnect` only retries servers the session already knows, and
  `/reload-plugins` only reloads plugins + claude.ai connectors. Nothing in-session re-reads
  ~/.claude.json.
- The documented fix that keeps the conversation: `claude stop <id>` then `claude attach <id>`
  (by ID, not name — attach starts a fresh process from where it left off). `claude --resume <id>`
  on a STILL-RUNNING background job just re-attaches to the same stale process.
  Docs: https://code.claude.com/docs/en/agent-view.md ,
  https://code.claude.com/docs/en/sessions.md , https://code.claude.com/docs/en/commands.md
- claude.ai connectors (e.g. Dragonboat) are a separate /mcp section ("claude.ai <name>") and are
  NOT in ~/.claude.json — never flag them as missing.

### What to build (lazy version first)
1. Drift badge per Claude session: "MCP config changed since this session started" when
   ~/.claude.json (or the project's .mcp.json / per-project `mcpServers`) mtime > the session
   process start time. Bonus if cheap: config server NAMES with no `mcp__<name>__*` tool ever
   seen in that session's transcript — names only.
2. "Reload MCP" action:
   - background job (has ~/.claude/jobs/<id>/state.json): `claude stop <id>` then
     `claude attach <id>` via the existing terminal spawn path; confirm first (it kills the
     running turn).
   - interactive session: we don't own that process — show the command
     (`/exit`, then `claude --resume <sid>`); never kill it.
3. MCP health panel (optional, button-triggered, never polled): run `claude mcp list`, show
   name + status. It executes every headersHelper, so on-demand only.

### Hard constraints
- NEVER read into a response, display, log or send header/env VALUES from ~/.claude.json or
  .mcp.json — names, type, url and mtime only. A real config on this machine holds an inline
  Bearer token.
- Stdlib only (repo has no deps). Reuse existing seams; no new subsystem.

### Existing seams (from a quick scan — verify before relying on them)
- resume argv: aitracker/models.py:241-263, aitracker/registry.py:212-225
- terminal spawn: aitracker/term_vt.py:1800 `spawn(cwd, argv, ...)`
- background-job attach/refusal hints: aitracker/term_gate.py:565-588, 724-811
- background jobs read from ~/.claude/jobs/<sid8>/state.json: aitracker/providers/claude.py:2620
- routes: aitracker/server.py do_GET ~455, do_POST ~715; subprocess pattern to copy:
  aitracker/gateway.py:145-156 (`claude auth status --json`), served at server.py:529
- UI: aitracker/web/app.js, ext_launch.js, ext_run.js, ext_vt.js
- note: tracker-gap's SKILL.md still says tracker.py — the code is the aitracker/ package now.

### Process (this repo's CLAUDE.md governs)
- Load `tracker-gap` for plan, implementation and review. Work in a worktree.
- Plan first: separate opus agent writes the technical plan (files, signatures, tests, risky
  spot). Show me the plan + the 1–2 decisions I might overrule; no code until I agree.
- Tests: drift detection (mtime vs start time; names-only — assert a fixture token string never
  appears in any API response), and stop→attach argv for a background job vs show-command for
  an interactive one. Prove each test red by reverting the fix. `make check` green.
- One adversarial opus review after the fix → reconcile → apply → re-run `make check` →
  `/tracker-push`.

First step: read aitracker/providers/claude.py around the jobs/state.json reader and
aitracker/term_gate.py's attach hints, and establish how a session's process start time is
known (a state.json field vs `ps -o lstart`).

## Clause verdicts
| Clause | Status |
|---|---|
| Worktree | discharged (this file) |
| First step: start-time source | pending |
| Plan (opus) + sign-off | pending |
| 1 drift badge / 2 Reload MCP / 3 health panel | pending |
| Tests red-proved, make check | pending |
| Review → reconcile → apply → tracker-push | pending |

## Findings
(agents append below)

### Start-time & seams (haiku Explore)

**Q: can the tracker know a session's PROCESS START TIME?** Yes for (b) interactive; only indirectly for (a) bg jobs.

**(a) Background jobs — `~/.claude/jobs/<id>/state.json`**
- Reader `_job_fields` at `aitracker/providers/claude.py:970-983`: reads ONLY `needs, output.result, state, tempo, detail, updatedAt, sessionId, resumeSessionId`. **No start-time field read.**
- The real `state.json` DOES carry time-ish keys (key names only): `createdAt` (ISO-8601 e.g. `2026-12-12T07:36:29.895Z`), `firstTerminalAt` (ISO-8601), `updatedAt` — but `createdAt`/`firstTerminalAt` are unused by the tracker.
- Job→process mapping: `_live_workers()` (`claude.py:671-684`) reads the daemon roster `config.DAEMON_ROSTER`, keeping only `pid/sessionId/replPid`. A worker pid's own start time is obtainable via `_ps_lstart(pid)` but is **not** currently fetched for jobs.

**(b) Interactive sessions — `~/.claude/sessions/<pid>.json`**
- Real file keys (names only): `pid, pidDomain, procStart, sessionId, kind, entrypoint, jobId, status, statusUpdatedAt, startedAt, updatedAt, cwd, version, name, nameSince, ...`.
- `procStart` format: **`ps -o lstart` string, UTC**, e.g. `Mon Dec 14 07:37:42 2026`. `startedAt` = epoch-ms.
- Tracker reads only `pid/procStart/sessionId/kind/entrypoint/jobId/parkedJobId/version/status/cwd` (`running_sessions` `claude.py:853-899`) — **`startedAt` ignored; `procStart` validated but NOT returned.**
- Parsing helper: `_host_start(sid)` at `claude.py:1977-2003` — sessionId → epoch start = `calendar.timegm(time.strptime(" ".join(procStart.split()), "%a %b %d %H:%M:%S %Y"))`, min over live `<pid>.json` files. **This is the sessionId→start helper.** (None = no live host; 0.0 = unparseable.)
- `_ps_lstart(pid)` at `claude.py:732-739` — the `ps -o lstart=` helper (`LC_ALL=C TZ=UTC`, 2 s timeout, "" on failure). Also mirrored at `term_vt.py:3923-3952` for tool-work children.

**(3) `lstart`/`procStart`/`start_time` helpers:** `_ps_lstart` (claude.py:732), `_host_start` (claude.py:1977), `term_vt` `_agent_kids`/signal helpers (`term_vt.py:3923-3952`). No separate `ps -o lstart` beyond these.

**(4) Seams verified (actual lines):**
- `models.resume_argv_for` `models.py:240-263` (not `resume argv` symbol) → returns `[... , wrapper, --resume, sid]`.
- `registry.resume_cmd` `registry.py:209-225`; `resume_cmd_or_plain` just below.
- `term_vt.spawn(cwd, argv, cols, rows, login="")` `term_vt.py:1800`; `open_pty` `:3241`; `_spawn_dedicated` `:3707`.
- `term_gate`: `REFUSAL_MARKER`/`BG_REFUSAL_MARKERS` `:560-600`; `attach_target(output, sid)` `:806`; `attach_argv(target)` `:846`; `_ATTACH_HINT_RE` `:779`. Used in `term_launch.py:132`, `term_vt.py:2888`.
- `server.py` `do_GET` `:455`, `do_POST` `:715`; `/api/claude/auth` route `:529`.
- `gateway._auth_run` `:145-160` runs `claude auth status --json`; public wrapper `gateway.py:135-141`.
- `agent_cli`: `stop` table entry `:347`; `_agent_stop_daemon` `:821-843` runs `[spec["path"], "stop", short]` via `_run` (`:835`); `"attached"` handling `:879`. **`claude stop <short>` exists; `claude attach` is driven from `term_gate.attach_argv`, not agent_cli.**

**(5) `~/.claude.json`:** **zero matches** for `claude.json` in `*.py`/`*.js` — nothing reads it.

**Seam that is NOT where the brief said:** the model-picker resume argv lives in `models.resume_argv_for` (`models.py:240`), not a symbol literally at 241-263; `attach` argv lives in `term_gate.attach_argv` (`:846`), not in `agent_cli.py`.

## Technical plan (opus)

Shaped by `tracker-gap`: one capability ("this live Claude session is missing MCP servers the config now
has, and here is the one-click / one-command fix"), landed on the shared **detail dict** (`mcp`), filled by
the Claude producer, set to an honest `None` for every other provider at the `registry.parse_any` seam, and
drawn by BOTH detail renderers (control room `ext_cr_detail.js`, classic `app.js`).

### 0. Evidence gathered for this plan (read before coding)

- **The literal contract rule ("config mtime > process start") cannot work.** `~/.claude.json` is rewritten
  by every running Claude Code process: measured 13:15:34 → 13:15:57 (23 s apart, size changed) with no
  config edit. Its mtime is newer than every live session's start at all times, so an mtime badge would be
  permanently on. → Replaced by an evidence rule (§1); see Decision 1.
- **Every session's transcript records the servers it actually loaded** (names only):
  - `{"type":"attachment","attachment":{"type":"deferred_tools_delta", "addedNames":[…"mcp__<srv>__<tool>"…],
    "pendingMcpServers":[…], "needsAuthMcpServers":[…], "failedMcpServers":[{"name":…}]}}` (bg job
    a8dacde4: 629 `mcp__` names).
  - `{"type":"api-request-shape","shape":{"tools":[{"name":…}, …]}}` — the full tool list of the request;
    carries `mcp__…` names when tool search is off (interactive 2dd9bc5a/eee5cde2 have NO
    `deferred_tools_delta` but do have this line).
  - `attachment.type == "mcp_instructions_delta"` → `addedNames` = server names.
  Server-name → tool-prefix normalisation verified on real data: `re.sub(r"[^A-Za-z0-9_-]", "_", name)`
  ("claude.ai Atlassian" → `mcp__claude_ai_Atlassian__`, "dynatrace-nonprod" unchanged, "plugin:design:x" →
  `plugin_design_x`).
- **Start time for BOTH kinds is already on disk.** A bg job's REPL (roster `replPid`) writes
  `~/.claude/sessions/<replPid>.json` with `kind:"bg"` and a real `procStart` (checked: roster
  a8dacde4 replPid 40672 ↔ `40672.json` kind bg). So `claude._host_start(sid)` (claude.py:1977, already
  computed as `hs` in `parse_session` at :2522) covers interactive and bg alike, with no `ps` call. It is the
  **process** start, i.e. the pre-warm time of a `bg-spare` — correct, because MCP config is read at process
  start. `state.json createdAt` is rejected: for a pre-warmed spare it is AFTER the process start, so a config
  edit between pre-warm and job assignment would be missed (exactly the 11:49 `hodor` case).
- `~/.claude.json` keys (names only): top-level `mcpServers` (user scope; `hodor` has `headersHelper`,
  `dynatrace-nonprod` has inline `headers`); `projects[<cwd>]` has `mcpServers`, `enabledMcpjsonServers`,
  `disabledMcpjsonServers` (+ possibly `disabledMcpServers`, `enableAllProjectMcpServers`).

### 1. Drift detection (detail dict `mcp`)

**Rule:** `missing = configured − loaded` (normalised names). `stale = live and evidence and bool(missing)`.
No mtime comparison, no fingerprint history, no new state file. A server that was known at start and later
dropped is NOT flagged (`/mcp reconnect` fixes those in-session); only never-known names need a restart.
claude.ai connectors and plugin servers never appear in `configured` (they are not in `~/.claude.json`), so
they can never be "missing".

**Config reader — names only** (new section in `aitracker/providers/claude.py`, next to `_job_fields`):

```python
# config.py (late-bound, overridable like JOBS_DIR):
CLAUDE_JSON = os.path.expanduser("~/.claude.json")

_MCP_TYPES = ("stdio", "http", "sse", "ws", "sse-ide", "ws-ide")
_MCP_CFG_MAX = 8 << 20          # ~/.claude.json is ~330 KB today
_MCPJSON_MAX = 256 << 10

def _mcp_norm(name) -> str:                     # the CLI's tool-prefix normalisation
    return re.sub(r"[^A-Za-z0-9_-]", "_", name)

def _safe_url(u) -> str:
    """scheme://host[:port]/path for http(s)/ws(s); "" otherwise. Drops userinfo, query, fragment
    (a query string can carry a key)."""

def _mcp_entries(servers, scope) -> list:
    """[{name, scope, type, url}] from one mcpServers object. Reads ONLY each spec's `type` (string, from
    _MCP_TYPES, else "stdio" when `command` is a key, else "?") and `url` (through _safe_url). Never touches
    headers / headersHelper / env / command / args values. Names capped at 120 chars, at most 200 entries."""

def _mcp_cfg_pass(path) -> dict:
    """Pure fn of ~/.claude.json (cached by util.file_pass, so the pickled cache holds ONLY this sanitised
    shape): {"user": [entries], "projects": {key: {"servers": [entries], "disabled": [names],
    "json_on": [names], "json_off": [names], "json_all": bool}}} -- only projects that carry one of those
    keys. {} when the file is > _MCP_CFG_MAX or not a JSON object."""

def _mcpjson_pass(path) -> list:   # pure fn of <cwd>/.mcp.json -> _mcp_entries(d["mcpServers"], "project")

def mcp_configured(cwd) -> list:
    """Effective server list for a session started in `cwd`: local (projects[cwd].mcpServers) > project
    (<cwd>/.mcp.json, only names approved by json_all / json_on and not in json_off) > user; minus
    projects[cwd].disabled. Never raises; [] on any error."""
```

`cwd` is the session's **first** `cwd` (the process's launch dir — projects are keyed by it), not
`meta["cwd"]` (last-wins; changes when a session enters a worktree). `.mcp.json` is read from that dir only
(no parent walk) — under-reports rather than invents.

**Transcript evidence** — in `_transcript_pass` (claude.py:2152, per-line loop after `json.loads`), add one
accumulator to `_PASS_NAMES` (pure, cached with the pass, zero extra I/O):

```python
mcp_seen = {"names": set(), "evidence": False, "cwd0": ""}
# cwd0: first o["cwd"] seen
# attachment deferred_tools_delta: addedNames starting "mcp__" -> n[5:].split("__", 1)[0];
#   pending/needsAuth names and failedMcpServers[].name -> _mcp_norm
# attachment mcp_instructions_delta: addedNames -> _mcp_norm
# type api-request-shape: shape.tools[].name starting "mcp__" -> server part
# assistant tool_use name starting "mcp__" -> server part (cheap extra source)
# evidence = True only once at least one MCP server name was collected from any source
```

`evidence` is False for old CLIs and for sessions that had zero MCP servers at start → `loaded: None`,
`stale: None` (unknown, never a false badge).

**Assembly** in `parse_session` (claude.py, beside `"job": job_for(...)`):

```python
"mcp": mcp_state(sid, mcp_seen, hs),
```
```python
def mcp_state(sid, seen, hs) -> dict:
    """{configured:[{name,scope,type,url}], loaded:[names]|None, missing:[names], stale:bool|None,
        started: epoch|None, reload: None}   -- `reload` is filled by registry.parse_any (needs resume_cmd)."""
```
`started = hs if hs else None`; `live = bool(hs)` (None = no live host, 0.0 = unknown → not flagged).
`reload_status` (see §3) is attached here too from `agent_cli`'s in-memory table, read via
`sys.modules.get("aitracker.agent_cli")` (registry↔agent_cli import cycle avoided, same idiom as `_models()`).

**Seam:** `registry.parse_any` gets `d.setdefault("mcp", None)` next to `d.setdefault("job", None)`
(registry.py:303) — Auggie / Augment ext: honest `None`. **List dict: unchanged in v1** (Decision 2).

**Caching / no ps storms:** `~/.claude.json` and `.mcp.json` go through `util.file_pass` (one `stat` per
poll; a ~5 ms re-parse only when the CLI rewrites the file, ~every 20 s). `_host_start` is already computed
per detail poll. No new subprocess anywhere in §1.

**Secret-free proof:** a fixture `~/.claude.json` whose `headers.Authorization`, `headersHelper`, `env`,
`args` and URL query/userinfo all contain `FIXTURE-SECRET-7f3a` (also a `.mcp.json` with it). Asserted absent
from: `repr(_mcp_cfg_pass(...))`, the pickled `file_pass` blob, and the bodies of `GET /api/session?id=…`,
`GET /api/list`, and the 409/202 bodies of the reload POST.

### 2. "Configured but never seen" (the bonus)

Folded into §1 — `missing` IS that list, built from richer evidence than `mcp__<name>__*` tool calls
(a server whose tools are loaded but never called is correctly "loaded"). No separate field.

### 3. Reload MCP

`mcp.reload` (computed in `registry.parse_any`'s Claude-only branch right after `meta["resume_cmd"]`, only
when `mcp.stale`), via a new `claude.mcp_reload_hint(sid, meta, resume_cmd)`:

| Session | `reload` |
|---|---|
| bg job (a job dir whose state.json names `sid` AND whose roster worker is alive) | `{"kind":"job","short":"<hex>","allowed":true}` |
| bg job launched through the model picker (`models.mix_record(sid)`) or on the OpenRouter gateway | `{"kind":"job","allowed":false,"commands":["claude stop <short>", resume_cmd_or_plain]}` (bare `claude attach` cannot carry a wrapper's env) |
| live interactive (TUI) | `{"kind":"interactive","commands":["/exit", meta.resume_cmd]}` — `resume_cmd` is `registry.resume_cmd` → `models.resume_argv_for`, so a picker launch resumes on its wrapper; `None` → just `["/exit"]` + note |
| `entrypoint == "claude-desktop"` | `{"kind":"desktop","commands":[]}` + "restart this conversation in the Claude app" |

Refactor (no behaviour change): `job_for` (claude.py:1007) → `_job_hit(sid) -> (short, f) | None` +
`job_for` calls it; new `job_short(sid) -> str` returns the hit's dir name when it matches
`[0-9a-f]{4,64}`. Liveness = `_live_workers().get(short)` with an alive `pid`.

**One-click path (bg job):**
- Route `POST /api/session/mcp-reload` `{session, confirm}` in `server.do_POST`, beside `/api/agents/run`:
  `_local_caller` (403), `isinstance(body, dict)` (400), session a Claude id. The request names only the
  session; short, pids and argv are re-derived server-side. Calls `agent_cli.mcp_reload_start(sid, confirm)`.
- `agent_cli.mcp_reload_start(sid, confirm) -> (code, body)`:
  - 409 + show-commands when the hint is not `job/allowed`; 409 busy when `agent_job_running()`,
    `_APPLY.locked()` or a reload is in flight (one global `_MCP_RELOAD_LOCK`); 409 when
    `registry._attached_pty(sid)` — "open in tracker terminal T: close it, then Reload" (lazy v1);
    409 when terminals are disabled.
  - `confirm is not True` → 409 `{"needs_confirm": true, "message": MCP_RELOAD_CONFIRM}` naming the session
    and the missing servers: "This stops <title>'s background job — its current turn is interrupted — then
    reattaches it in a tracker terminal, which re-reads your MCP config (adds: hodor)."
  - else start a daemon thread → 202 `{"started": true}`.
- Thread `_mcp_reload_run(sid, short, pids, path)`:
  1. `ok = _stop_daemon_job(path, short, pids)` — **factored out of `_agent_stop_daemon`** (agent_cli.py:835-855:
     `_run([path, "stop", short], AGENT_STOP_TIMEOUT, cwd=~)` + the `AGENT_DAEMON_STOP_WAIT` pid-gone loop),
     returning `"ok" | "failed" | "unconfirmed"`; `_agent_stop_daemon` calls it too (one implementation).
  2. `tv.call_route(tv.open_pty, {"session": sid, "mode": "resume", "attach": True, "cols": 120, "rows": 32})`.
  3. Status in `_MCP_RELOAD = {sid: {"step": "stopping|attaching|done|failed", "detail", "tty", "at"}}`
     (memory only, ≤64 entries, 10 min TTL), surfaced as `mcp.reload_status` on the next detail poll.
- `term_vt._open_pty` resume branch (~term_vt.py:3412), one change:
  ```python
  if body.get("attach") is True:
      short = _claude.job_short(sid)            # the request never names the job
      argv = term_gate.attach_argv(short) if short else []
      if not argv: return handler._json({"error": "no background job for this session"}, 409)
      mix = None                                # attach is bare `claude`, like the existing backstop
  else:   argv = term_gate.resume_argv(sid) ... (unchanged)
  ```
  A client sending `attach:true` on `/api/term/pty` can only attach the job of the session it named, which a
  plain resume of that session already does via the bg-refusal backstop (`_retry_with_attach`).
- After the attach, the restarted job writes new `deferred_tools_delta` / `api-request-shape` lines, so
  `missing` empties and the badge clears by itself.

**Conventions:** no existing exception covers it — the current `<claude> stop <short>` permission is scoped
to the agent-update restart and `proxy_cycle`. New text drafted under "Conventions text for approval".

### 4. Health panel (`claude mcp list`) — DEFER

Ponytail: §1's evidence already names the missing server and §3 fixes the common cause. `claude mcp list`
runs every `headersHelper` (shell commands) and connects to every server, needs its own exception, a
background runner and an output parser. If wanted later: copy `gateway._auth_run` (gateway.py:145) into
`agent_cli` as a button-only job, parse lines `^<name>: .* - (✓ Connected|✗ Failed…|Needs auth)` to
`{name, status}` only, cap 200 rows, never forward the command/URL part. Drafted exception text below.

### 5. Files, signatures, sequencing, tests

Sequencing (each step `make check` green; UI/parse changes need a `make serve` restart — page baked at startup):

1. `config.CLAUDE_JSON`; `_mcp_norm`, `_safe_url`, `_mcp_entries`, `_mcp_cfg_pass`, `_mcpjson_pass`,
   `mcp_configured` (no caller yet).
2. `mcp_seen` in `_transcript_pass` + `_PASS_NAMES`; `mcp_state`; `"mcp"` in `parse_session`;
   `setdefault("mcp", None)` in `parse_any`.
3. `_job_hit` / `job_short` refactor; `mcp_reload_hint`; wired in `parse_any`.
4. UI (badge + commands), both views.
5. `_stop_daemon_job` factor; `open_pty` `attach` flag; `mcp_reload_start` + `_mcp_reload_run`; route; confirm
   dialog. **Only after the conventions exception is approved and pasted into
   `.claude/rules/conventions.md` rule 6.**
6. README "What it reads" line for `~/.claude.json` / `.mcp.json` (names only).

SPA touch points (restart needed):
- `ext_cr_detail.js`: `renderMcpNotice(node, session)` called from `renderHeader` (:2435), modelled on
  `renderParseErrorNotice` (:3274) — hidden unless `session.mcp && session.mcp.stale`; text "MCP config changed
  since this session started (<HH:MM>): <missing> not loaded"; job → "Reload MCP" button (`crCall('/api/session/mcp-reload','POST',…)`,
  409 `needs_confirm` → existing confirm dialog → resend with `confirm:true`; shows `mcp.reload_status`);
  interactive → the `commands` in a code block with Copy; desktop → text. A `.crd-mcp-notice` slot in the
  header template + CSS in `ext_cr_detail.css`.
- `app.js`: `paintMcp(d)` beside `paintHeadline` (:2731) + an `ov_mcp` row in `index.html`; same field, same
  wording, no re-derivation.
- No host gating: the notice and commands render everywhere; the button is shown everywhere and the server's
  403 message is shown for a remote/read-only caller (same as Config → Agents → Upgrade).

Tests (`tests/test_mcp_drift.py` unit, `tests/test_mcp_reload.py` route/job, plus one UI grep test). Each
proved red by reverting the named line:

| Test | Asserts | Red by |
|---|---|---|
| `test_cfg_names_only` | `_mcp_cfg_pass` has names/type/url; `FIXTURE-SECRET-7f3a` absent from repr and from the pickled `file_pass` blob | copy `spec` into the entry |
| `test_safe_url` | `https://u:p@h:8/x?k=T#f` → `https://h:8/x`; `file:///x` → `""` | return the raw url |
| `test_effective_set` | local > project > user; `.mcp.json` name only when approved; `disabled` removed | drop the approval filter |
| `test_evidence_sources` | deferred delta + failed/pending + `api-request-shape` + instructions delta all count; config {a,b,c,hodor} → `missing == ["hodor"]` | remove the `api-request-shape` branch |
| `test_no_evidence_is_unknown` | transcript without any source → `loaded is None`, `stale is None` | default `evidence=True` |
| `test_not_live_not_stale` | missing names but no live `<pid>.json` → `stale is False` | drop the `hs` gate |
| `test_spare_start_is_process_start` | `<pid>.json` procStart earlier than state.json `createdAt` → `started` == procStart | use `createdAt` |
| `test_cwd0_keys_project` | transcript whose cwd moves into a worktree still reads `projects[<first cwd>]` | use `meta["cwd"]` |
| `test_auggie_mcp_none` | `parse_any("auggie:…")["mcp"] is None` | remove the setdefault |
| `test_reload_hint_kinds` | job / picker-job (commands, `allowed:false`) / interactive (`/exit` + `resume_cmd`, wrapper path for a stubbed mix record) / desktop | hard-code `claude --resume` |
| `test_reload_needs_confirm` | no confirm → 409 `needs_confirm`, `_run` never called | skip the confirm check |
| `test_reload_runs_stop_then_attach` | stubbed `_run` gets exactly `[path,"stop",short]`; stubbed `open_pty` body `{"session":sid,"mode":"resume","attach":True}` after pids gone | reorder / drop `attach` |
| `test_reload_refusals` | interactive / picker / busy / attached-pane / unknown session → 409, `_run` not called | remove one guard each |
| `test_open_pty_attach_argv` | `attach:true` spawns `["claude","attach",short]`; no job → 409, nothing spawned | ignore the flag |
| `test_reload_route_guards` (integration, real server) | proxied header / cross-origin / non-loopback / read-only → 403; secret absent from `/api/list`, `/api/session`, reload bodies | remove `_local_caller` |
| `test_mcp_notice_ui` | both `ext_cr_detail.js` and `app.js` read `mcp.stale` / `mcp.reload`; no `location.hostname` in either new block | delete one renderer |

Gate notes (memory): `unset TRACKER_AUTH; make check`; give commits a >5 min timeout (hook runs the full gate).

### 6. Risky spot and fallback

1. **`claude attach <short>` on a STOPPED job** must start a fresh worker (contract cites the docs and the
   user did it by hand today). If it instead errors or opens nothing, the job is stopped and nothing
   resumes it. Mitigation: before landing step 5, one manual P3 on a scratch bg job (`claude --bg`, add a
   dummy user-scope server, Reload, confirm the new pane and that `missing` clears). Fallback, one constant
   `MCP_RELOAD_ATTACH = True` in `agent_cli`: `False` sends `open_pty` without `attach` → `claude --resume <sid>`
   (the path the agent-upgrade daemon restart already uses in production; wrapper-aware; the conversation
   then continues in the tracker pane instead of as a background job). On any attach failure the status
   says so and shows `resume_cmd_or_plain` for the user to run.
2. **False "missing"** for a configured server that died at start without a `failedMcpServers` entry
   (tool-search-off sessions record no failures). Wording says "not loaded", not "stale"; a Reload that
   doesn't clear it points at the server itself (the deferred health panel is the follow-up).
3. **Project key mismatch** (`projects[...]` keyed differently from the transcript's first cwd) → fewer
   configured names → under-report, never a false badge.

### Conventions text for approval (rule 6 additions, verbatim drafts)

> *Exception (Reload MCP, user-requested 2026-12-14: "reload it from the dashboard in one click"):
> `aitracker/agent_cli.py`'s `mcp_reload_start` — and only it, on its own background thread, never
> synchronously inside a request handler — may run `<claude> stop <short>` through `update._run` (no shell,
> stdin closed, own session and process group, cwd `~`, `AGENT_STOP_TIMEOUT`), where `<claude>` is
> `shutil.which("claude")` on the server's own PATH and `<short>` is the `[0-9a-f]{4,64}` job directory whose
> `state.json` names the requested session and whose daemon-roster worker is alive — derived server-side,
> never taken from the request. It runs only when a local caller (`server._local_caller`; not read-only,
> proxied or tunnelled) POSTs `/api/session/mcp-reload` with `confirm: true` for a Claude session whose
> detail reports `mcp.stale`, never on a poll, schedule or page load, and not while an agent upgrade, an
> in-app update, another reload, or a tracker terminal attached to that session is running. After both
> recorded worker pids are gone it opens one tracker terminal through `term_vt.open_pty` (`mode=resume`,
> `attach: true`) running `claude attach <short>` (`term_gate.attach_argv`). It never stops an interactive,
> desktop, model-picker or OpenRouter session (those get show-only commands), signals no other process,
> and never edits a transcript, `state.json` or the roster. No outbound network call.*

> *Data note (MCP config, user-requested 2026-12-14): `aitracker/providers/claude.py` may read
> `~/.claude.json` (≤ 8 MiB) and `<session cwd>/.mcp.json` (≤ 256 KiB) only to extract each MCP server's name,
> scope, type and a sanitised URL (scheme, host, port, path — never userinfo, query or fragment), plus the
> per-project enable/disable name lists. Header, `headersHelper`, env, command and args values are never
> copied into a returned object, a cache entry, a response, a log or a file; a self-check fixture token
> proves it.*

> *(Deferred — only if the health panel is built) Exception (MCP health): `agent_cli` may run
> `<claude> mcp list` through `update._run` (cwd `~`, 60 s, own process group), only when a local caller
> presses Check MCP health, never on a poll, at most one at a time; it keeps only each line's server name
> and status word. The CLI runs every configured `headersHelper` and contacts every server with its own
> configuration; the tracker opens no socket for it.*

### Decisions for the user

1. **Replace the mtime rule with the evidence rule.** `~/.claude.json` mtime moves every ~20 s, so
   "mtime > start" would flag every session forever. Recommend: badge = "configured server names this live
   session never loaded" (from its own transcript), unknown (no badge) when the transcript has no MCP
   evidence. Alternative: a persisted names-fingerprint history (`mcp_seen.json`) dated by the tracker's
   own observation — only correct while the tracker is polling, so not recommended.
2. **Detail header only in v1, no sidebar/board badge.** A per-row badge needs transcript evidence for every
   live row on each 2 s `/api/list` poll (full re-read of multi-MB live transcripts) or a new incremental
   reader. Recommend detail-only now; add a list `mcp_stale` with an offset-tracking reader later if wanted.
3. **Reload = `claude stop` + `claude attach` (contract), refused for picker/OpenRouter jobs.** Recommend
   attach (keeps it a background job; what you did by hand), with the one-constant fallback to the
   production stop + `claude --resume` path if the P3 check fails. Health panel deferred.

## Sign-off (2026-12-14)
User: "please go ahead and implement the plan via /tracker-gap and then /tracker-push".
Approved: decisions 1–3 as recommended; the Reload MCP rule-6 exception and the ~/.claude.json/.mcp.json data note (health-panel exception NOT added — panel deferred).

## Implementation log

### Attach verification (sonnet)

**Verdict: ATTACH_PREWARMED, not proven to reload MCP.** Stop → attach switched to a different REPL process for the same session, but that process was a pre-warmed spare that started *before* the stop. It therefore need not have read the latest config; no config was changed in this experiment. Recommend `MCP_RELOAD_ATTACH = False` and verify the `claude --resume <sessionId>` fallback before shipping; that fallback was not tested here. A post-stop PID change alone is insufficient evidence of an MCP reload.

- Claude Code `2.1.346`; inspected `claude --help`, `claude attach --help`, and `claude stop --help` first. [Agent view](https://code.claude.com/docs/en/agent-view.md) says ID-based attach restarts a stopped session; [sessions](https://code.claude.com/docs/en/sessions.md) says stop before resuming a running background session with flags. Neither proves the claimed fresh-config process semantics.
- Created one scratch job from `/private/tmp/claude-501/s/063229848367/scratchpad` using `claude --bg --model haiku --name attach-check-ed93b8bb --session-id ed93b8bb-fa25-4df5-9917-b0976cd442e8 'Reply with exactly OK.'` with inherited Anthropic overrides and child-session markers removed. Exit 0; stderr: `warning: --bg manages the session id; ignoring --session-id (use --resume <id> to continue an existing session)`. Actual short ID `ae284f90`; actual session ID `ae284f90-ab88-44c6-9cd1-108cc1514271`.
- Before stop, daemon roster host `53201`, REPL `53209`; its `~/.claude/sessions/53209.json` and `TZ=UTC ps -o pid=,lstart=,command= -p 53209` both gave `Mon Dec 14 07:51:44 2026`, `kind=bg`, same session ID, process `claude bg-spare`. Transcript last initial-turn record was timestamped `2026-12-14T14:17:05.583Z`.
- `claude stop ae284f90`: exit 0, stdout `stopped ae284f90`, empty stderr. `ps -p 53201,53209` exit 1 with empty output; roster no longer held the worker.
- Non-TTY `claude attach ae284f90` with stdin `/dev/null`: exit 0; stdout contained terminal control sequences and `Attaching…`; stderr exactly `Waking session ae284f90…\n`. The daemon then recorded host `70223`, REPL `70229` for the **same session ID**. `~/.claude/sessions/70229.json` and `TZ=UTC ps` agreed on `Mon Dec 14 14:16:56 2026` and `claude bg-spare` — earlier than the initial turn finished and the stop, so this was not a process newly started after stop.
- The exact same transcript path and inode `341980326` grew from 56 lines/1,464,027 bytes before stop to 60 lines/1,465,698 bytes after attach. A further attachment using a PTY and follow-up `Reply with exactly STILL_OK.` appended the user message at line 63 (`14:19:13Z`) and assistant response at line 80 (`14:19:20Z`), both with the same session ID and inode. Non-TTY was sufficient to wake the job; the PTY was needed to send that follow-up interactively, not tested as a requirement for waking.
- Unknown-ID test `claude attach 248df30bbbca4c03b48922e7cc61726d`: exit 1, empty stdout, stderr exactly `No session matching '248df30bbbca4c03b48922e7cc61726d'. Run 'claude agents' to list running sessions.\n`.
- Teardown: after reconfirming roster/session ownership, `claude stop ae284f90` and `claude rm ae284f90` each exited 0; its job directory, both old and new worker PIDs, and roster entry are gone. PTY attach child `73662` hung while exiting after Ctrl-Z; signalled only that recorded child, then terminated its recorded harness `73628` (harness exit 143); both are gone. Removed only this session's transcript (inode checked), its empty exact-ID directories, the empty scratch project directory, and the scratch state file. A shared daemon idle spare (`72254` / `72262`, started `14:17:56Z`/`14:17:57Z`) was observed after the test; its ownership cannot be proven from the recorded evidence, so it was **not** touched. No claim is made that no shared spare remains.

### Decision 3 resolved (main thread)
Attach verification = ATTACH_PREWARMED: `claude attach` woke the job in a spare REPL started before the stop, so MCP config can stay stale. Per approved decision 3 fallback: Reload MCP = `claude stop <short>` → `claude --resume <sessionId>` in a tracker terminal (agent-upgrade restart path). Conventions exception text updated to match. Known gap: an idle pre-warmed spare itself keeps stale config until it is consumed; the tracker does not touch spares.

### Part A — drift detection (implementer)

- `aitracker/config.py:6`, `aitracker/providers/claude.py:23-160`: bounded, cached config reads produce only name/scope/type/sanitised URL; approval/disable and local > project > user precedence; malformed evidence lists are ignored.
- `aitracker/providers/claude.py:2289,2298,2371,2625,2767`: transcript evidence is accumulated in the existing pass, first cwd retained, process start from `_host_start`, and `mcp_state` assembles the detail field. `aitracker/registry.py:304` sets `mcp=None` for other providers.
- `aitracker/web/ext_cr_detail.js:2436`, `aitracker/web/app.js:2732`, `aitracker/web/index.html:120`: both detail headers render the server's stale/missing signal, with an empty reload slot. No action/route added.
- `tests/test_mcp_drift.py:test_evidence_and_shared_shape`: RED (`stale` was None) with the `_mcp_evidence` call scoped out; GREEN when restored. Covers Claude, Auggie, unknown and inactive states, project approval and connector exclusion, evidence sources and page wiring.
- `tests/test_mcp_drift.py:test_secret_absent_from_detail_cache_and_http`: RED when `_mcp_entries` included the fixture spec, GREEN when restored. Confirms fixture secret absent from detail, cached sanitized config and the real `/api/session` JSON. `tests/test_selfcheck.py` asserts Auggie's shared `mcp` field is None. Real JSONL verified field names only for deferred-tools and instructions deltas and API request-shape tools.
- Focused tests green; full `make check` green (`selfcheck ok`) at head/base `b9422e7`, with `TRACKER_AUTH` and inherited `OR_KEY_CMD` unset. Initial run identified bundle import coverage, fixed by using the existing bundle's `urllib.parse` import; inherited `OR_KEY_CMD` contaminated an unrelated wrapper-key test, which passed when unset. `node --check` passed on both changed JS files.
- Deviations: data note and Reload exception were added by the main thread and remain uncommitted. This worker has not committed the implementation; the main thread must handle the commit. Reload control/route intentionally omitted. UI/parser changes require a server restart; none was done by this worker to avoid disturbing the user's running service.

### Part B — Reload MCP (implementer)

- `aitracker/providers/claude.py:1150,1184` derives the short from the session's job state; `aitracker/registry.py:241,380` provides the reload policy, commands and in-memory status on the shared detail shape.
- `aitracker/server.py:794`, `aitracker/agent_cli.py:232,249,292,939` enforce local/confirmation/busy checks, run the shared stop-and-wait on a background thread, then request a resume terminal. `aitracker/term_vt.py:1317,2983,3120,3376,3498,4124` reserves the session against concurrent opens and disables attach/fork recovery on this internal reload only. `aitracker/web/app.js:2731` and `aitracker/web/ext_cr_detail.js:2436` share the UI renderer.
- `tests/test_mcp_reload.py`: `test_background_stop_then_resume`, `test_interactive_show_only`, `test_picker_openrouter_desktop_show_only`, `test_confirm_and_busy`, `test_route_short_ignored_and_guards`, `test_real_terminal_reservation`, `test_backstop_does_not_attach_or_fork_reload`, `test_job_short_derived_from_matching_state`, `test_changed_job_and_unconfirmed_stop_never_resume`, `test_page_wires_both_views`. Focused tests green alongside `tests.test_mcp_drift` and the existing agent-job/route tests. No real daemon or PTY process was stopped.
- RED proofs (scoped changes restored): omitted `_run` stop or selected cwd instead of resume (background test); removed commands (interactive); removed picker/gateway/desktop exclusions and separately the gateway exclusion; bypassed confirm; used request short as session; removed local-caller guard; removed read-only guard; removed no-attach backstop guard. Each corresponding focused test failed, then passed after restoration. Both changed JS files passed `node --check`.
- Initial full `make check` at HEAD `c43b6805190d1a86f7515ced70101cfdb56b7dee`, base `b9422e796520770dacb742eb64d6268fd5a8f4c2`: 189/191 modules passed; session-isolation exposed the new renderer's unsupported `replaceChildren` in its DOM fixture, and `test_term_vt.TestInject.test_inject_while_output_streaming_waits_then_sends_once_quiet` failed under parallel load. After replacing the clear with `textContent`, all 65 focused/session-isolation tests, including the inject test in isolation, passed. A serial rerun was stopped early by the coordinator to avoid duplicating the commit hook's full serial gate.
- Deviations: automatic reload is conservatively disabled if gateway or picker-record support is unknown; attach/fork backstop suppression and a private PTY reservation are required to honor the approved no-attach/no-other-process safety contract. No server was restarted.

## Reconciliation (main thread) — review-A.md + review-B.md
| # | Finding | Verdict | Fix to apply |
|---|---|---|---|
| A-F1 | failed-at-start server reads as "config changed" (live false positive) | confirmed | Set `stale` only when a `deferred_tools_delta` is present in the transcript (no evidence → no badge). Server sends an honest `mcp.label` ("MCP servers configured but not loaded in this session: …"); both renderers print `mcp.label` only. |
| A-F2 | desktop / `sdk-cli` sessions run their own MCP list → every server "missing" | confirmed | Judge only `source` ∈ {cli, claude-vscode}; others get `stale: false` (field still present). |
| A-F3 | `_safe_url` keeps path; keys can live in a path; served to read-only/tunnel viewers; unused by UI | confirmed | Drop `url` from the `mcp` payload entirely (smallest). Main thread narrows the rule-6 data note to name/scope/type. |
| A-F4 | server names containing `__` mis-match | confirmed, low | Match a tool to a server by prefix `mcp__<name>__` against configured names (longest first), not by split. |
| A-F5 | badge sentence duplicated in two renderers | confirmed | Folded into A-F1 (`mcp.label`). |
| A-F6 | `.mcp.json` no regular-file check; uncaught `ValueError` | confirmed | `os.path.isfile` + not symlink-followed per existing pattern; catch `ValueError` with the other parse errors. |
| A-F7 | forked sessions inherit parent evidence | known gap | No change; note in report. |
| B-1 | `claude stop` runs before checking the resume can open → turn killed, nothing resumes | confirmed, high | Before the stop: check `resume_argv` builds, `place()` succeeds, and capacity (`resume_all_plan()` + `_ra_need`); refuse with a reason otherwise. |
| B-2 | show-only commands always `/exit` + resume | confirmed | `mcp_reload_hint`: interactive → `/exit` then resume_cmd; picker/OpenRouter/unknown-gateway background job → `claude stop <short>` then resume_cmd; desktop → no commands, note "restart it in the Claude app". Fix `tests/test_mcp_reload.py:54`. |
| B-3 | no test on the live path token → open_pty → suppressed attach/fork retries | confirmed | Add a test through `open_pty` that goes red when `bg = ""` or `no_recovery` is reverted. |
| B-low (+2 known-gap) | see review-B.md | apply the low fix unless wider than its defect; known-gap items → note only | — |
Missed by both: none identified. Apply order: after Part B commit lands (no working-tree edits during a running hook).

### Review fixes applied (implementer)

All tests below passed after restoring each temporary scoped mutation. HEAD under test: `db0421b6406213431ea2bc241225c9b2dd9bbaba`; fetched `personal/main`: `b9422e796520770dacb742eb64d6268fd5a8f4c2` (ancestor). Mutations were restored without git stash.

| Row | Change and proof |
|---|---|
| A-F1 | `aitracker/providers/claude.py:103,119,2298,2767` requires deferred-delta evidence and owns the honest label; `tests/test_mcp_drift.py:test_labels_evidence_sources_and_renderers` and `test_transcript_without_delta_is_not_stale` red with evidence guard or label reverted, green restored. |
| A-F2 | `aitracker/providers/claude.py:103,2767` limits judgment to cli/vscode; `test_labels_evidence_sources_and_renderers` red with source filter removed, green restored. |
| A-F3 | `aitracker/providers/claude.py:27` omits URL and secret path entirely; `test_secret_absent_from_detail_cache_and_http` red with URL reintroduced, green restored (checks payload, cache and HTTP). |
| A-F4 | `aitracker/providers/claude.py:103,119` matches the longest configured name prefix for tool evidence; `test_tool_name_longest_configured_prefix` red with matching reverted, green restored. |
| A-F5 | `aitracker/web/app.js:2765` and `aitracker/web/ext_cr_detail.js:2436` render `m.label`; `test_labels_evidence_sources_and_renderers` red with either renderer reverted, green restored. |
| A-F6 | `aitracker/providers/claude.py:43,84` nonblocking no-follow open, fstat regular-file guard, ValueError handling; `test_nonregular_symlink_and_nul_paths` red on each individual guard mutation, green restored. |
| A-F7 | Known gap only: forks can inherit parent evidence, masking a server absent in the fork. No code change or test applicable. |
| B-1 | `aitracker/agent_cli.py:293` preflights launcher, placement, capacity immediately before stop; `test_resume_preflight_refuses_before_stop` red for each removed guard, green restored. Capacity remains a point-in-time preflight, not a reservation. |
| B-2 | `aitracker/registry.py:241` emits interactive, job and desktop-specific instructions; `test_picker_openrouter_desktop_show_only` red for job and desktop reversions, green restored; `test_interactive_show_only` green. |
| B-3 | `tests/test_mcp_reload.py:167` exercises actual `open_pty` token and tokenless path; red independently when `aitracker/term_vt.py:3395` background suppression or `:3710` no-recovery propagation is reverted; green restored. |
| B-low | `aitracker/agent_cli.py:326` distinguishes uncertain stop from failure, without automatic resume; `test_unconfirmed_stop_message_distinct` red with distinction reverted, green restored. |

Known gaps B-5/B-6: reload does not continue the interrupted turn; external-terminal opens are not reserved during the stop window. Neither changed under the scoped contract.

Focused gate: 49 tests green (`tests.test_mcp_drift`, `tests.test_mcp_reload`, `tests.test_term_vt.TestSessionOwnership`, `tests.test_folder_terminal.TestFolderOwnership`, `tests.test_term_vt_client.TestTtyAddressedCallsCarryTheirSession`); both changed JS files pass `node --check`; `git diff --check` clean. Server restart intentionally not performed.

## Shipped (2026-12-14)
personal/main b9422e7..6fcfc54 (c43b680 drift, db0421b reload, 4bbfa63 review fixes, fb015f7 reviews, 6fcfc54 README); branch worktree-mcp-drift-reload pushed; LICENSE ok. Health panel deferred. Known gaps: idle pre-warmed spares keep stale config; forked sessions inherit parent evidence (A-F7); folder_terminal startup-wait test flakes ~1/10 on base too.
