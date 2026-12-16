# Wrapper label on the session heading + resume keeps the launch wrapper — plan rev 3

Worktree `.claude/worktrees/wrapper-label-resume`, branch `wrapper-label-resume`, base `personal/main` b1e532a.
Planner: opus. Skill: `tracker-gap` (one server-side seam; the SPA only renders what the server returns).
Rev 2 replaces rev 1 (rev 1 recorded non-picker launches in `mix.json` as `via: "gateway"`; the user rejected that).
Rev 3 amends rev 2 after the user's answers below; where rev 2 text and rev 3 text disagree, rev 3 wins.

## Rev 3 changes

User answers to rev 2 (verbatim; they are the approval for what follows):

> - Rule-6 edits (widen the model-picker launch/resume exception to unrecorded sessions + data note for the two route fields): "Approve both (Recommended)"
> - lsof exception: "Approve lsof (Recommended)"
> - Picker records as top-priority source: "keep only the route-line"
> - Ambiguous / no-route sessions: "Guess chip + resume (Recommended)" — "resume the wrapper picker where it can pick how the resume needs to be picked from"

| # | Change vs rev 2 | Where |
|---|---|---|
| R3-1 | **The route line decides which wrapper.** `mix.json` picker records are removed from the resolver order (no `source=record`). A record is read for two things only: its roles are re-applied when the wrapper being launched equals the recorded one, and a recorded wrapper that has vanished from disk refuses with Recreate (the "missing path never falls back" rule). | Resolver precedence (rev 3) |
| R3-2 | **No refusal for ambiguity.** Every tier ends in a named wrapper; an unresolvable LiteLLM choice becomes a `guess` (lowest scanned port), never `error`. `error` is left only for "no wrapper of that class is installed" and "the launched-with wrapper is missing". | Resolver precedence (rev 3) |
| R3-3 | **No-route sessions get the live port and alias tiers too** (rev 2 sent them straight to the model guess). Order: live port → alias → model. The `lsof` trigger widens to match (exception 3 text updated). | Resolver, rule-6 text 3 |
| R3-4 | **Resume wrapper picker.** A small dialog with one `<select>` (scanned wrappers + plain `claude`), preselected with the resolver's answer and marked "guess"/"inferred". It opens on Resume when the answer is not `exact`, and from a new "Resume on…" caret item always. The chosen path travels as a new request field `resume_wrapper` and must pass `models.validate(path, {})` (plain `claude` or a path the server's own scan returned, re-classified now). The choice applies to that one resume; nothing is persisted. | Resume choice (rev 3) |
| R3-5 | **The 409 stale-label guard (rev 2 A1) is dropped.** The client now always sends the path it showed or the user picked, and that path is what launches, so a label that moved between poll and click can't launch something the user didn't see. Server-initiated resumes send no field and use the resolver. | Resume choice (rev 3) |
| R3-6 | **One new read route** `GET /api/session/wrapper?id=<sid>` (same access rules as `/api/session`) so every resume entry point — classic, control room, external, pending-work — reads the same fresh server value without needing the detail object in hand. | Files (rev 3) |
| R3-7 | `mcp_reload_hint`'s `allowed` keeps `mix_record(sid) is None` (a picker record on plain `claude` is still a model-picker session and stays show-only) AND requires `kind == "plain"`. | Files (rev 3) |
| R3-8 | Tests: W1 inverted (route beats record), W10–W14 and C1–C7 added, A1 removed, L3/P4/U1 widened. Rule-6 texts 1 and 3 rewritten for the explicit choice and the wider `lsof` trigger. | Tests (rev 3), Rule-6 (rev 3) |

**Where the orchestrator's reading did not fit the code cleanly**

1. **No resume dialog exists today.** Resume is a one-click button with five entry points (classic split button and ⌥-click external in `app.js`/`ext_launch.js`, control-room `session:resume` → `ext_cr_term.js` `_openInline`, external `POST /api/term/open` from `ext_launch.js:12`, `ext_cr_boot.js:790`, `ext_cr_term.js:565`, and pending-work resume `app.js:2705` → `ExtLaunch.openAt`). Rev 3 adds the dialog as one shared helper in `ext_models.js` that every entry point awaits, rather than a dialog on each.
2. **`wrapper` is already a request field on the same route.** `ext_launch.js:318` sends `body.wrapper`/`body.roles` from the Models section on `POST /api/term/pty`, which `models.launch_argv` reads for `mode=new`. Reusing `wrapper` for the resume choice would make one field mean two things on one route, so the choice is a new field, `resume_wrapper`, read only when `mode == "resume"`.
3. **Dropping the record as identity costs this machine its exact answers.** Two LiteLLM wrappers are scanned here (`claude-mix` port 4010, `claude-mine` port 4011) and `MIX_WRAPPER` is empty. Of the 9 `claude-mix` picker sessions with a transcript, 8 route `customEndpoint` and **none** used an alias unique to one yaml, so once their process exits the resolver can only guess. By lowest port the guess is `claude-mix` (right for all 8), but it is a `guess`, so each resume opens the picker. Today they resume on `claude-mix` with one click. See Decision 1.
4. **A deleted launch wrapper is still detected from the record.** Without it, a LiteLLM session whose recorded `claude-mix` was deleted would resolve to the only remaining LiteLLM wrapper (`claude-mine`, `inferred`) and resume there silently. Rev 3 keeps this one use of the record: `error` + Recreate, never a silent swap.

## Contract

User request (verbatim):

> "I want a small label on the claude session heading which shows which wrapper the session is running on, also please ensure that claude wrapper with the one the session has been initially been kicked off is maintained when we are doing the resume."

User answers to rev 1's open questions (verbatim; they override rev 1):

> 1. "1, widen up donot use or record it in a mix.json, instead let the resume read the label for that very session and use that label's wrapper to resume"
> 2. "try to research/backtrack to find any references for those sessions where we can have it, and try to build out a plan and consider for them as well, instead of silently skipping with no chip at all"
> 3. Chip text: "Wrapper name (Recommended)" — wrapper basename, full path in the tooltip.
> 4. Hand-started wrappers outside the tracker: "No, plan detection" — design detection.

| # | Clause | Status |
|---|---|---|
| C1 | A small label on the Claude session heading (`#htitle` row, classic detail view) | not discharged |
| C2 | The label names the wrapper the session runs on; server-owned value; every provider emits the field (Auggie `null`) | not discharged |
| C3 | Resume keeps the wrapper the session was **first** launched with, on every resume path | picker launches only today (G1–G3) |
| C4 | No new `mix.json` writes for non-picker launches; resume reads the label's wrapper | not discharged |
| C5 | Sessions with no launch record get a researched, evidence-based label (not silently none) | not discharged |
| C6 | Detection for wrappers started by hand outside the tracker | not discharged |
| C7 | Label shown and wrapper resumed never disagree | not discharged |

## Verification findings carried from rev 1 (b1e532a)

- `models.record_session` (`models.py:186`) is called only for picker launches (`term_vt._record_launch :2040`) and picker-pane successors (`term_vt._propagate_mix :2058`). Non-picker launches record nothing.
- Every resume builds argv through `term_gate.resume_argv(sid)` (`term_gate.py:706-759`) = `models.resume_argv_for(sid) or gateway.wrap_launcher(_launcher_for(sid)) + ["--resume", sid]`, **except** `registry.resume_cmd` (`registry.py:211-226`), which re-derives the fallback itself (`gateway_of(model)` → `or_launcher`) — a second implementation of the same decision.

| Resume path | Where | Today |
|---|---|---|
| In-browser PTY resume | `term_vt.open_pty` mode=resume `:3435-3447` | `term_gate.resume_argv`; gate + pane mix only for picker records |
| Fork backstop | `term_vt._retry_with_fork :2718-2730` | `term_gate.resume_argv` |
| External Terminal/iTerm | `term_launch.open_terminal :224-232` | `term_gate.resume_argv` |
| Detail `meta.resume_cmd` | `registry.resume_cmd :211`, `resume_cmd_or_plain :229` | own fallback (second derivation) |
| Agent restart / resume-all / proxy_cycle / Reload MCP | `agent_cli.py:308,331,722,995` → `open_pty` mode=resume | `term_gate.resume_argv`; `agent_cli.py:482,486` show `resume_cmd` text |
| Upgrade candidates, remembered terminals | `term_vt.upgrade_candidates :4655`, `:4914` | `term_gate.resume_argv` |
| Daemon-row commands | `term_vt._daemon_commands :2072-2076` | `resume_cmd_or_plain(bg, None)` — model dropped (G3) |

- **G1** an unrecorded session resumes on whatever its *latest model* implies under the *current* config (`_launcher_for :762`): a `claude-mix` session whose main model is `claude-opus-5-5` resumes on **plain `claude`**; an OpenRouter-launcher session with no assistant turn resumes on plain `claude`; a changed `OPENROUTER_LAUNCHER` moves it.
- **G2** the heading shows no wrapper; `meta.mix` exists only for picker records and only in the "Models:" meta line.
- **G3** daemon rows pass `model=None`.

## Evidence research (rev 2) — what on disk says which wrapper a session ran on

All checks were read-only on this machine, 2026-12-15. No secret value was printed; key/field NAMES only.

### What the wrappers do (why the obvious signals fail)

`~/.local/bin/claude-mix` (line 42), `claude-or` (line 39) and the tracker-created `claude-mine` (line 63) all end in `exec … claude "$@"`. The wrapper **replaces itself** with `claude`, so its path is never an ancestor process. `claude-mix`/`claude-mine` export `ANTHROPIC_BASE_URL=http://127.0.0.1:$PORT` (4010 / 4011) and put the LiteLLM master key in `ANTHROPIC_CUSTOM_HEADERS` (OAuth login stays in `Authorization`). `claude-or` sources `~/.config/openrouter-poc/lib.sh` and exports `ANTHROPIC_BASE_URL` (OpenRouter) and `ANTHROPIC_AUTH_TOKEN`.

### Sources, ranked by reliability

| Rank | Source | What it yields | Covers | Confidence |
|---|---|---|---|---|
| E1 | `aitracker/mix.json` `sessions[sid]` (existing picker record) | exact wrapper path + roles, written at launch | picker launches by the tracker and their /clear successors (14 records locally) | **exact** |
| E2 | Transcript `api-request-route` lines in `~/.claude/projects/*/<sid>.jsonl`: fields `provider` ∈ {`anthropic`, `customEndpoint`, `unrecorded`} and `credential` ∈ {`login`, `token`, `unrecorded`} | the wrapper **class** of every API request: `anthropic` = plain `claude`; `customEndpoint`+`login` = a LiteLLM wrapper (mix kind); `customEndpoint`+`token` = an OpenRouter-lib launcher (or-lib kind). The **first** route line is the launch; later ones show resumes | every session on Claude Code ≥ 2.1.299 that made ≥1 request, live or ended, tracker-launched or hand-started: 78 of 412 local transcripts (all recent ones); 334 older transcripts have none | **exact** for plain; **class only** for custom endpoints |
| E3 | Live process TCP peer: `lsof -nP -a -p <pid> -iTCP -sTCP:ESTABLISHED` for the live `claude` pid (from `~/.claude/sessions/<pid>.json`, procStart-verified) | a `127.0.0.1:<port>` peer equal to a scanned mix wrapper's `port` names the exact LiteLLM wrapper | live sessions only, and only while a keep-alive connection is open (absence proves nothing) | **exact** (current process) |
| E4 | Model ids in the transcript and its `subagents/*.jsonl` (`api-request.params.model`, `message.model`) checked against each scanned wrapper's LiteLLM `aliases` | disambiguates LiteLLM wrappers only by names unique to one yaml (here `or-high/or-mid/or-low` → claude-mix; `claude-fable-5-2` → claude-mine); the OpenRouter ids are identical in both (auto-sync) | any transcript | **inferred** |
| E5 | Latest real model → `gateway.gateway_of` → `gateway.launcher` (today's `_launcher_for`) | `claude` or the configured OpenRouter launcher | every transcript with an assistant turn | **guess** (wrong for a LiteLLM session on a Claude main model) |

Real cases that prove the ranking (session-id prefixes):

- `1322d895`, `474f3f9e` (picker `claude-mix`): every route line `customEndpoint`/`login`; live pids 95484 and 5559 hold `127.0.0.1:→127.0.0.1:4010` = claude-mix's port. Plain sessions (`ce252714`, pid 98288): `anthropic`/`login`, no loopback peer.
- `88a317ad`, `ef916edd` (picker `claude-or`): `customEndpoint`/`token`, models `openai/…`, `deepseek/…`.
- `4e36fb5d` (`customEndpoint`/`login`) and `43638406` (`customEndpoint`/`token`, `deepseek/…`): **no mix.json record** — wrappers started outside the picker. E2 is the only evidence they ran on a wrapper; E5 would resume `4e36fb5d` on plain `claude`.
- `ece2e785` (picker `claude-mix` record): route lines alternate `customEndpoint` ↔ `anthropic` on the main thread (14 vs 5 requests), and it has two live processes: pid 7524 `claude --resume ece2e785…` typed into a tracker folder shell (`zsh -l` under `aitracker --service`), with **no** loopback peer. The session was resumed on plain `claude` by hand — the exact bug the user describes. First route line = `customEndpoint`, so "initially kicked off" is still recoverable from the transcript alone.
- Byte offset of the first route line over the 78 transcripts: median 201 B, p90 16 KB, max 29.5 MB (a session whose CLI started recording mid-life).

### Sources checked and rejected

| Source | Finding | Verdict |
|---|---|---|
| Ancestor command lines (`ps -o command=` up the parent chain) | chain is `claude --resume <sid>` ← `/bin/zsh -l` ← `python3 -m aitracker --service` for all 5 live pids; the wrapper `exec`s away | useless |
| `~/.claude/sessions/<pid>.json` | keys: `pid, procStart, sessionId, kind, entrypoint, jobId, cwd, version, status, …` — nothing about base URL or wrapper | only the pid↔sid map (already read by `running_sessions`) |
| `~/.config/<wrapper>/litellm.log` | INFO startup/access lines, 0 hits for a live session id; truncated on every proxy start (`>"$LOG"`) | useless |
| `~/.claude/shell-snapshots/*.sh` | not keyed by session; only `export PATH`; no `ANTHROPIC_*` | useless |
| `~/.config/openrouter-poc/{runs,generations}.csv` | have `session_id`, but `run-log.py` derives them from transcripts after the fact, for OpenRouter sessions only | derivative of E2/E4; not used |
| Tracker `last_terms.json` | `{sid: {cwd, title, seen}}` — no launcher | useless |
| Tracker in-memory pane state (`Pty.mix`) | exact for live tracker panes, lost on restart → the label would change after a restart | not used (E2 covers it durably) |
| Process environment (`ps -E` / `ps eww`) | would give `ANTHROPIC_BASE_URL` exactly, even idle — but the same output carries `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_CUSTOM_HEADERS` (LiteLLM master key) and other secrets into the tracker | **not proposed** (E2+E3 suffice); draft exception text in the appendix only |

## Design

### One resolver — `models.wrapper_for(sid, model=None)`

The single source of truth. The heading label, `meta.resume_cmd`, and every resume argv read it; nothing else decides a resume launcher.

```python
def wrapper_for(sid, model=None):
    """-> {name, path, kind, source, confidence, note, error} | None. Never raises, never writes."""
```

| Field | Values |
|---|---|
| `name` | wrapper basename (`claude-mix`), `claude`, or `""` when unresolvable |
| `path` | absolute wrapper path, `"claude"` (== `models.PLAIN`), or `""` |
| `kind` | `plain` \| `mix` \| `or-lib` \| `fixed` (the scan's kinds) |
| `source` | (rev 3: `record` is gone) `route` (E2 first line) \| `route-late` (E2 seen only in the tail) \| `live` (E3) \| `alias` (E4) \| `default` (config `MIX_WRAPPER`) \| `port-order` (lowest scanned port, rev 3) \| `model` (E5). A resume made with an explicit choice reports `chosen` in its `info`, never in `meta.wrapper`. |
| `confidence` | `exact` \| `inferred` \| `guess` |
| `note` | one server-composed sentence for the tooltip (the client never builds it) |
| `error` | `""`, or the reason resume will refuse (missing wrapper, ambiguous LiteLLM wrapper, OpenRouter launcher not configured) |

`None` only when the session has no transcript and no record (unknown id); callers keep today's `claude --resume <sid>` for that.

**Precedence — rev 3 (supersedes the rev 2 list below it).** First that applies wins. `discover()` is the scan; `cands(k)` = scanned entries with `kind == k`, ordered by `(port or 65536, path)`.

0. **Record guard (not a tier).** `rec = mix_record(sid)`. If `rec["wrapper"]` is a string, is not `claude`, and `_read_wrapper(path) is None and not os.path.exists(path)`, and the first route class is not `anthropic` (a plain route makes the record irrelevant) → return `{name: basename(path), path, kind: "", source: "route" if a route line exists else "model", confidence: "exact", error: "wrapper <name> is missing; Recreate it in Config → Models or pick another wrapper"}` and carry `recreate=path` internally for `resume_plan`'s `ModelError`. This is the only way a record changes the answer. A corrupt record (non-string wrapper or roles) is ignored here and only matters if its wrapper is the one launched (then `resume_plan` raises, as today).
1. **E2 first route line** (head scan):
   - `anthropic` → `claude`, `plain`, `exact`.
   - `customEndpoint` + `token` → `c = cands("or-lib")`: the configured OpenRouter launcher if it is in `c` (`inferred`); else exactly one entry (`inferred`); else `default_wrapper()` if in `c` (`source=default, guess`); else `c[0]` (`source=port-order, guess`); `c` empty → `name=""`, `error="no OpenRouter launcher is installed"`.
   - `customEndpoint` + `login` → `c = cands("mix")`: exactly one (`inferred`); E3 live port in `c` (`source=live, exact`); E4 alias unique to one of `c` (`source=alias, inferred`); `default_wrapper()` in `c` (`source=default, guess`); else `c[0]` (`source=port-order, guess`); `c` empty → `error="no LiteLLM wrapper is installed"`.
   - `unrecorded` / anything else → tier 2.
2. **E2 latest route line in the tail** → same mapping, `source=route-late`, confidence one step lower (`exact`→`inferred`; `inferred`/`guess` unchanged).
3. **No route at all** (pre-2.1.299 transcript, or no request yet): E3 live port over `cands("mix")` (`source=live, exact`); E4 alias unique to one mix wrapper (`source=alias, inferred`); E5 model → `gateway.launcher(gateway.gateway_of(model or session_model(sid)))` (`source=model, guess`; `GatewayError` → `error`). E5 is exactly today's `_launcher_for`.

**Rule-6 lsof guard (coordinator clarification):** Run `_live_port` only when the head scan established the first route as customEndpoint/login and there are at least two mix wrappers, or when head and tail scans cover the entire transcript, no route line was found, and at least one mix wrapper is scanned. A tail-only route, or a route-less head/tail with an unread middle, skips lsof and falls through to alias/default/guess. Test both skipped cases and both allowed cases; each must be red-provable by reverting the guard.

**Approved tie-break and route-less decision:** The route decides the class. Only a LiteLLM route with two or more mix candidates allows the launch record to break the tie, after the live-port tier. For a route-less session with no live-port or alias hit, the user chose: "2, the guess chip is 'plain `claude`'" for a Claude model. The record does not override this guess; apply its roles only if the selected path matches the recorded path.

The rev 2 rungs that read `rec` are deleted. `note` composition is unchanged, plus: "launch record names <X>" when a valid record's wrapper differs from the answer (no effect on the decision), and "pick the wrapper when you resume" for every `guess`.

**Precedence — rev 2 (superseded, kept for the record)** (first that applies wins):

1. **E1 record** → `source=record, confidence=exact`, `path = rec["wrapper"]`, `kind` from `wrapper_entry` (or `plain`). Kept top: it is written at the launch instant with the exact path and the roles the user picked; transcripts only give a class. It also answers "initially kicked off" correctly for `ece2e785` even though later lines show a plain resume. `error` = the same reasons `resume_argv_for` raises today.
2. **E2 first route line** (head scan, below) → class:
   - `anthropic` → `path=claude, kind=plain, confidence=exact`.
   - `customEndpoint`+`token` → or-lib: the configured OpenRouter launcher if `wrapper_entry(or_launcher()[0])` is `or-lib`, else the only scanned `or-lib` entry → `confidence=inferred`; none → `error`.
   - `customEndpoint`+`login` → LiteLLM: candidates = scanned entries with `kind == "mix"` (via `discover()`). Pick, in order: only one candidate (`inferred`); E3 live port match (`source=live, exact`); E4 alias unique to one candidate (`source=alias, inferred`); `default_wrapper()` when it is a candidate (`source=default, guess`); else `name=""`, `error="can't tell which LiteLLM wrapper ran this session"`.
   - `unrecorded` / any other value → skip to step 3.
3. **E2 latest route line in the tail** (no route in the 1 MiB head, e.g. a session that began on an older CLI) → same class mapping, `source=route-late`, confidence one step lower (`exact`→`inferred`).
4. **E5 model** → `gateway.launcher(gateway.gateway_of(model or session_model(sid)))`: `claude` or the configured OpenRouter launcher; `source=model, confidence=guess`; `GatewayError` → `error`. This is exactly today's `_launcher_for`, so old sessions resume exactly as they do today.

`note` also says when the latest route class differs from the first ("last resumed on plain claude") — the `ece2e785` case — without changing the decision.

**Cost.** The head scan is memoised per realpath: a found first route is immutable, kept forever (bounded LRU, 1024 entries); a miss remembers the byte offset scanned and resumes from there on the next call, stopping at 1 MiB. The tail route comes from the existing `_tail_scan` memo (zero extra I/O). E3 runs only in step 2's LiteLLM branch with ≥2 candidates and a live, procStart-verified pid; it is memoised per `(pid, procStart)` once it hits (a process's endpoint never changes) and retried at most every 30 s on a miss, one `lsof` at a time.

### Resume — rev 3: `models.resume_plan(sid, model=None, choice=None) -> (argv, info)`

One argv builder for both the resolved and the chosen wrapper:

```python
def _resume_argv(sid, entry, rec):
    """entry = a wrapper_entry()/plain_entry() dict re-classified now. rec = mix_record(sid) or None.
    Roles come from rec ONLY when rec["wrapper"] == entry["path"] (validated exactly as resume_argv_for does;
    a corrupt record on the launched wrapper raises ModelError)."""
    roles = _rec_roles(rec) if rec and rec.get("wrapper") == entry["path"] else {}
    if entry["kind"] == "plain":
        return (env_prefix(roles, "plain", plain=True) if roles else []) + [PLAIN, "--resume", sid]
    if entry["kind"] == "or-lib" and entry["path"] == gateway.or_launcher()[0] and not roles:
        return gateway.wrap_launcher(entry["path"]) + ["--resume", sid]       # byte-identical to today
    return env_prefix(roles, entry["kind"]) + [entry["path"], "--resume", sid]
```

| Call | Behaviour |
|---|---|
| `choice is None` | `info = wrapper_for(sid, model)`. `None` → `["claude","--resume",sid]`. `info["error"]` → `ModelError(error, recreate=…)`. Else `entry = wrapper_entry(info["path"])` (None → `ModelError("<name> is no longer a recognised Claude wrapper")`), argv = `_resume_argv(sid, entry, rec)`. |
| `choice` given | `type(choice) is not str` → `ModelError("resume_wrapper must be a string")`. `entry, _ = validate(choice, {})` — plain `claude` or a path in the last scan, re-classified now; anything else raises (`"unknown wrapper … (not found by the scan …)"`). `info = public_wrapper(entry) + {source: "chosen", confidence: "exact"}`. argv = `_resume_argv(sid, entry, rec)`. Never reads or writes `mix.json` beyond `mix_record`. |

`_rec_roles(rec)` is `resume_argv_for`'s existing validation loop extracted, so `resume_argv_for(sid)` (kept for its tests) becomes `_resume_argv(sid, wrapper_entry(rec["wrapper"]) …)` with its current error messages unchanged. The rev 2 row "`source == record` → today's `resume_argv_for` body" is deleted: a picker session now gets its roles back exactly when its resolved (or chosen) wrapper is the recorded one.

`term_gate.resume_argv(sid, choice=None)` → `models.resume_plan(sid, choice=choice)[0]`; `term_gate.resume_plan` re-exports. The rev 2 **label/resume agreement guard (409) is removed** (R3-5); see "Resume choice (rev 3)".

### Resume — rev 2 (superseded by the rev 3 block above where they differ): `models.resume_plan(sid, model=None) -> (argv, info)`

Built only from `wrapper_for`'s result, so label and argv cannot diverge:

| `info` | argv | Note |
|---|---|---|
| `source == record` | today's `resume_argv_for` body, unchanged | roles re-applied; missing → `ModelError(recreate=…)` |
| `kind == plain` | `["claude", "--resume", sid]` | byte-identical to today's plain resume (bare, inherits env) |
| `kind == or-lib` | `gateway.wrap_launcher(path)` if `path` is the configured launcher, else `["/usr/bin/env"] + gateway.or_key_env() + [path]` (key prefix only when a key is saved); then `["--resume", sid]` | byte-identical to today when the launcher is unchanged |
| `kind == mix` (inferred) | `env_prefix({}, "mix") + [path, "--resume", sid]` | every role var `-u` unset, so the wrapper's own defaults apply — the same env a hand-typed `claude-mix` gets, and the tracker's inherited env can't override them |
| `error` set | raise `ModelError(error, recreate=path if path in mix.json.created else "")` | **refuse, never plain `claude`** (existing rule) |
| `None` | `["claude", "--resume", sid]` | unknown session: today's behaviour |

The path must still pass `_read_wrapper` + `wrapper_entry` at resume time; a vanished or reclassified wrapper refuses (existing rule).

`models.resume_argv_for(sid)` keeps its name and contract for picker records (tests depend on it). `term_gate.resume_argv(sid)` becomes `return models.resume_plan(sid)[0]` (keeping the `--fork-session` docstring). `term_gate._launcher_for` becomes the `session_model(sid)` helper the resolver's step 4 calls.

**Label/resume agreement guard.** The SPA's Resume POST already goes to `/api/term/pty` `mode=resume`; it adds `wrapper: meta.wrapper.path`. `open_pty` compares it with `resume_plan`'s `info["path"]` and, when they differ (an E3 hit or a rescan landed between the poll and the click), returns `409 {"error": "the wrapper for this session changed to <name>; check the label and resume again", "wrapper": info}` instead of launching. The value is compared only, never put in argv. Server-initiated resumes (agent restart, remembered terminals) send no `wrapper` and skip the check.

### Detail field — `meta.wrapper`

`registry.parse_any`: `meta["wrapper"] = None` for every provider; for Claude, `w = models.wrapper_for(sid, meta.get("model"))` once, then `meta["wrapper"] = public(w)` and `meta["resume_cmd"] = resume_cmd(sid, meta.get("model"), info=w)` — one resolver call feeds both, so one response can never show two answers.

### Heading chip

`index.html`: `<span class=wrapchip id=hwrap hidden></span>` after `#activebadge`. `app.js` `render()`: text = `w.name || "wrapper?"`; `title` = `w.path + " · " + w.note` (+ `w.error`); class `wrapchip conf-<w.confidence>` (+ `err` when `w.error`). CSS: `exact` solid, `inferred` dashed border, `guess` dashed + muted with a trailing `?` via `::after`, `err` red outline. Hidden when `meta.wrapper` is null (Auggie, unknown id). Every value comes from the server.

Rev 3: the chip always carries a name except for the two `error` cases (no wrapper of that class installed; launch wrapper missing), which render `wrapper?` with the red `err` outline. `source=port-order` renders like `guess`.

### Resume choice (rev 3)

**Server — one field, one validation, two routes.**

| Route | Change |
|---|---|
| `POST /api/term/pty` `mode=resume` (`term_vt._open_pty`, the `if mode == "resume":` block at `term_vt.py:3434`) | `choice = body.get("resume_wrapper")` when the key is present, else `None`. `argv, info = term_gate.resume_plan(sid, choice=choice)` inside the existing `except gateway.GatewayError` (ModelError is a subclass → 400 with `error`, plus `recreate` when set; nothing spawned, nothing claimed). Spawn gate: `models.spawn_gate(info["path"])` when `info["kind"] == "mix"` (resolved or chosen). Pane mix: `mix = models.pane_mix(sid)` only when `mix and mix["wrapper"] == info["path"]`, else `None` — a resume on a different wrapper must not hand the old record to the pane's `/clear` successors via `_propagate_mix`. `mode=new` keeps reading `wrapper`/`roles` only; `resume_wrapper` is ignored outside `mode=resume`. |
| `POST /api/term/open` `mode=resume` (`term_launch.open_terminal`, `term_launch.py:228`) | `term_gate.resume_argv(sid, choice=body.get("resume_wrapper") if "resume_wrapper" in body else None)`; `GatewayError` → 400 as the other gateway errors there. |
| **new** `GET /api/session/wrapper?id=<sid>` (`server.py` GET dispatch beside `/api/session`, `server.py:661`) | `{"wrapper": models.public_wrapper(models.wrapper_for(sid)) or None, "recreate": <missing launch-wrapper path from the record guard, only if it is in mix.json.created or was a recorded launch, else "">, "choices": [{path, name, kind, label}]}` where `choices` = `plain_entry()` + every scanned entry not `missing` (the same list `/api/models` renders at `ext_models.js:81`). Same-site GET like `/api/models`; **not** added to `_RO_GET_ALLOW` (a read-only visitor can't resume). Never raises (500 JSON on exception, as `/api/session`). |

The request only **selects** among `choices`: `models.validate(choice, {})` rejects anything that is not exactly `"claude"` or a path the last scan returned (`_cached()`), and re-classifies it now; the value is never concatenated, split or put into argv except as that validated `entry["path"]`. A choice of the wrapper the resolver already names is identical to no choice except `info.source`. Nothing is written for a choice (no `mix.json`, no other file); the next resume without a choice asks the resolver again. **No persistence, deliberately:** persisting a choice for a non-picker session would be the `mix.json` write the user rejected in rev 1 answer 1.

Server-initiated resumes (agent restart, resume-all, `proxy_cycle`, Reload MCP, remembered terminals, upgrade candidates, fork backstop, daemon-row commands, `meta.resume_cmd`) never pass `choice`: they use the resolver, i.e. the chip.

**Client — one helper, one dialog, every entry point.**

`ext_models.js` gains `resumeChoice(sid, force) -> Promise<string|undefined|null>`, exported on `window.ExtModels`:

1. `GET /api/session/wrapper?id=<sid>`. Fetch failure or `wrapper == null` → resolve `undefined` (send no field; the server's resolver decides, as today).
2. `!force && w.confidence === "exact" && !w.error` → resolve `w.path` (one click, as today).
3. Else open the dialog (below). OK → resolve the selected path; Cancel/Escape → resolve `null` (the caller aborts the resume, nothing is POSTed).

Dialog (DOM built in `ext_models.js` with its existing `el()`/`opt()` helpers; CSS in `ext_models.css`): a `<div class="mixresume" role="dialog" aria-modal="true">` with the heading "Resume on which wrapper?", the server `note` (and `error`, red), one `<select id="mixresumewrap">` filled from `choices` (`opt(c.path, c.label || c.name)`), preselected with `w.path`, whose option text gets the suffix ` — guess` / ` — inferred` from `w.confidence`; when `w.error` and `w.name === ""` a disabled first option "— pick a wrapper —" is selected and OK stays disabled until a real option is chosen; when the server returned `recreate` (missing launch wrapper) a "Recreate <name>" button calls the existing `confirmRecreate`. OK / Cancel buttons; focus returns to the Resume button on close. Text set with `textContent` only.

Entry points (each awaits `ExtModels.resumeChoice(sid, force)`, aborts on `null`, and adds `resume_wrapper: p` to its POST body when `p` is a string):

| Entry point | File | Change |
|---|---|---|
| Classic Resume (split button) → `ExtVT.open(cur,"resume")` | `ext_launch.js:439`, `ext_vt.js` `_openVTFresh` (POST at `ext_vt.js:3040`, `_withExtra`) | pass `{resume_wrapper: p}` as `extra`; the retries at `ext_vt.js:3081,3085` keep the same extra |
| Control room `session:resume` → `CR.term.open(id,{mode:'resume'})` | `ext_cr_boot.js:773`, `ext_cr_term.js:478` `_openInline` → `_attachEngine(..., {session, mode, resume_wrapper})` | same |
| External resume (⌥-click / "External" item) | `ext_launch.js:12`, `ext_cr_boot.js:790`, `ext_cr_term.js:565` | add `resume_wrapper` to the `/api/term/open` body when `mode === "resume"` |
| Pending-work resume | `app.js:2705` → `ExtLaunch.openAt(..., {session})` → `ext_launch.js:316` `pickDirectory` | `opts.resume_wrapper` → `body.resume_wrapper` (only when `mode === "resume"`) |
| New "Resume on…" caret item | `app.js` split builder (`item(...)` list at `app.js:198`; handler table at `app.js:246`), used by classic and `ext_cr_board.js:2979` `termSplitOn` | `h.resumeOn` optional handler → same entry as Resume with `force=true`; hidden when the session is not Claude or an attached terminal suppresses in-browser resume |

`app.js:2738` (peek an already-open tty) spawns nothing and is unchanged.

## Files, functions, signatures

| File | Change |
|---|---|
| `aitracker/providers/claude.py` | `first_route(path) -> {"provider","credential","offset"} \| None` — memoised forward scan ≤ 1 MiB, substring prefilter `"api-request-route"`, keeps `provider`/`credential` only when each is in the fixed allowlists (`_ROUTE_PROVIDERS`, `_ROUTE_CREDS`), else drops the line. `_tail_scan_raw` gains `route` = the latest allowlisted pair (same pass). `session_models(path) -> set[str]` — distinct `api-request.params.model` values in the transcript + `subagents/*.jsonl`, memoised by (mtime, size), capped 64 names, used only by E4. |
| `aitracker/models.py` | `wrapper_for(sid, model=None)`, `resume_plan(sid, model=None)`, `public_wrapper(info)`, `_route_class(provider, credential)`, `_litellm_pick(cands, sid, path)`, `_live_port(pid, proc_start) -> int \| None` (the only `lsof` caller), memo dicts + locks. `resume_argv_for` unchanged. |
| `aitracker/term_gate.py` | `resume_argv(sid)` → `models.resume_plan(sid)[0]`; `_launcher_for` → `session_model(sid) -> str` (logic unchanged, returns the model, not the launcher). |
| `aitracker/registry.py` | `parse_any`: `meta["wrapper"]` (all providers; Claude from the resolver). `resume_cmd(sid, model, info=None)`: `shlex.join(models.resume_plan(...)[0])`, `None` on `GatewayError`/`ModelError`; its own `gateway_of` fallback is deleted. `resume_cmd_or_plain`: plain only when `wrapper_for` is `None`, else `""`. `mcp_reload_hint`: `allowed` requires `w["kind"] == "plain" and w["source"] != "record"` (replaces `mix_record(...) is not None`). |
| `aitracker/term_vt.py` | `open_pty` mode=resume: `argv, info = term_gate.resume_plan(sid)`; spawn gate `models.spawn_gate(info["path"])` when `info["kind"] == "mix"` (also for inferred wrappers, so a resume can't race a proxy start); `pane_mix` stays picker-only (no new records); the 409 guard. `_daemon_commands`: unchanged code — fixed by the resolver reading the transcript itself (G3). |
| `aitracker/web/{index.html,app.js,app.css}` | the chip; Resume POST carries `wrapper`; 409 → toast + re-render. |
| `.claude/rules/conventions.md` | rule 6 text below. |
| `README.md` | one line on the chip and how it is inferred. |

**Rev 3 changes to the table above** (rev 3 wins):

| File | Change |
|---|---|
| `aitracker/models.py` | `wrapper_for` per "Precedence — rev 3" (no record tier; record guard; `port-order`; no-route live/alias tiers). `resume_plan(sid, model=None, choice=None)`; `_resume_argv(sid, entry, rec)`; `_rec_roles(rec)` extracted from `resume_argv_for` (which keeps its signature, messages and tests). `_live_port` trigger: the LiteLLM branch with ≥2 candidates **or** tier 3 with ≥1 scanned mix wrapper. |
| `aitracker/term_gate.py` | `resume_argv(sid, choice=None)`; `resume_plan` re-export takes `choice`. |
| `aitracker/term_vt.py` | `_open_pty` mode=resume reads `resume_wrapper`; spawn gate on `info["path"]`; `pane_mix` only when its wrapper equals `info["path"]`. **No 409 guard** (rev 2's is removed). |
| `aitracker/term_launch.py` | `open_terminal` passes `resume_wrapper` as `choice`. |
| `aitracker/server.py` | `GET /api/session/wrapper` (not in `_RO_GET_ALLOW`). |
| `aitracker/registry.py` | `mcp_reload_hint`: `allowed` requires `models.mix_record(sid) is None and w["kind"] == "plain"` (rev 2 said `source != "record"`, which no longer exists). |
| `aitracker/web/ext_models.{js,css}` | `resumeChoice(sid, force)` + the dialog. |
| `aitracker/web/{ext_vt.js,ext_launch.js,ext_cr_term.js,ext_cr_boot.js,app.js}` | every resume POST awaits `resumeChoice` and sends `resume_wrapper`; "Resume on…" caret item. `app.js` no longer sends `wrapper:` on resume (rev 2). |

`term_gate.resume_plan` is a thin re-export (`models.resume_plan`) so callers that already import `term_gate` keep one import.

## Rule-6 text changes — rev 3 (approved; paste verbatim into `.claude/rules/conventions.md` rule 6)

Approval: "Approve both (Recommended)" (texts 1 and 2), "Approve lsof (Recommended)" (text 3). Texts 1 and 3 are reworded from rev 2 for the explicit choice and the wider `lsof` trigger; text 2 is unchanged.

**1. Append to the "model picker launch and resume" exception**, immediately after its sentence "…No credential is ever placed in argv or a pty's env by this path.":

> *Every resume, recorded or not, uses the wrapper `models.wrapper_for` resolves from the session's transcript route lines — the same value the session heading shows — unless the user picked another one for that resume: plain `claude --resume <sid>`; `[/usr/bin/env -u OPENROUTER_API_KEY OR_KEY_CMD=<keycmd>] <or-lib launcher> --resume <sid>`; or `[/usr/bin/env, (-u <VAR>)…, (-u OPENROUTER_API_KEY OR_KEY_CMD=<keycmd>), <VAR>=<id>…, <wrapper>, --resume <sid>]`, where `<VAR>=<id>` pairs come only from the session's `mix.json` launch record and only when `<wrapper>` is the recorded one, and every other `KIND_ENV` role variable is unset. A resume request (`POST /api/term/pty` or `/api/term/open`, `mode=resume`) may carry `resume_wrapper`, the user's pick from the resume dialog; it must be exactly `claude` or a path the server's own scan returned, re-classified at resume by `models.validate`, and only that validated path enters argv. The pick applies to that one resume and is not stored. A launch wrapper that has disappeared, or a resolved or picked wrapper that no longer classifies, is refused, never replaced by plain `claude`. Nothing is written to `mix.json` or any other file for a session without a launch record, and a resume on a wrapper other than the recorded one does not pass the record to the pane's later sessions.*

**2. New data note (transcript route lines)** — unchanged from rev 2:

> *Data note (wrapper label, user-requested 2026-12-15: "let the resume read the label for that very session"): `aitracker/providers/claude.py` may read a transcript's `api-request-route` lines (the first one within the file's first 1 MiB, and the latest one in the existing 96 KB tail) and keep only their `provider` and `credential` fields, and only when each equals one of the fixed values `anthropic`/`customEndpoint`/`unrecorded` and `login`/`token`/`unrecorded`; any other value is dropped unread beyond that comparison. It may also collect the distinct `api-request.params.model` names of the transcript and its `subagents/*.jsonl` (at most 64) to compare with scanned LiteLLM aliases. Nothing else from those lines is copied into a returned object, cache, response, log or file.*

**3. New exception (live wrapper detection):**

> *Exception (wrapper detection, user-requested 2026-12-15: "No, plan detection"; approved "Approve lsof"): `aitracker/models.py`'s `_live_port` — and only it — may run `lsof -nP -a -p <pid> -iTCP -sTCP:ESTABLISHED -Fn` through `update._run` (no shell, stdin closed, own session and process group, cwd `~`, 3 s timeout), where `<pid>` is the live Claude process that `providers.claude.running_sessions()` lists for the session being resolved (its `~/.claude/sessions/<pid>.json` procStart equal to the process's real start time) — never a pid from the request. It runs only while resolving such a session when the scan lists at least one `mix` wrapper and either the transcript's first route says custom endpoint + login and the scan lists two or more `mix` wrappers, or the transcript has no route line; at most one run at a time, at most once per pid per 30 s on a miss; a hit is kept in memory for that (pid, procStart) for the server's life and never written to disk. It keeps only the port of a `127.0.0.1`/`[::1]` peer that equals a scanned `mix` wrapper's own `port`; every other line, remote address and descriptor is discarded. It never reads another process's environment, memory or command line, signals nothing, opens no socket and sends nothing.*

## Rule-6 text changes — rev 2 (superseded by rev 3 above)

**1. Widen the "model picker launch and resume" exception** — append after "…No credential is ever placed in argv or a pty's env by this path.":

> *A session with no launch record resumes through the wrapper `models.wrapper_for` resolves for it, the same value the session heading shows: plain `claude --resume <sid>`; `[/usr/bin/env -u OPENROUTER_API_KEY OR_KEY_CMD=<keycmd>] <or-lib launcher> --resume <sid>`; or `[/usr/bin/env, (-u <VAR>)…, <mix wrapper>, --resume <sid>]` with every `KIND_ENV` role variable unset. `<launcher>`/`<wrapper>` is always the configured OpenRouter launcher or a path the server's own scan returned, re-classified at resume; a missing, reclassified or ambiguous one is refused, never replaced by plain `claude`. Nothing is written to `mix.json` or any other file for such a session. A resume request may carry the wrapper path the user saw; it is compared with the resolved one and a mismatch refuses the launch, and it never enters argv.*

**2. New data note (transcript route lines):**

> *Data note (wrapper label, user-requested 2026-12-15: "let the resume read the label for that very session"): `aitracker/providers/claude.py` may read a transcript's `api-request-route` lines (the first one within the file's first 1 MiB, and the latest one in the existing 96 KB tail) and keep only their `provider` and `credential` fields, and only when each equals one of the fixed values `anthropic`/`customEndpoint`/`unrecorded` and `login`/`token`/`unrecorded`; any other value is dropped unread beyond that comparison. It may also collect the distinct `api-request.params.model` names of the transcript and its `subagents/*.jsonl` (at most 64) to compare with scanned LiteLLM aliases. Nothing else from those lines is copied into a returned object, cache, response, log or file.*

**3. New exception (live wrapper detection):**

> *Exception (wrapper detection, user-requested 2026-12-15: "No, plan detection"): `aitracker/models.py`'s `_live_port` — and only it — may run `lsof -nP -a -p <pid> -iTCP -sTCP:ESTABLISHED -Fn` through `update._run` (no shell, stdin closed, own session and process group, cwd `~`, 3 s timeout), where `<pid>` is the live Claude process that `providers.claude.running_sessions()` lists for the session being resolved (its `~/.claude/sessions/<pid>.json` procStart equal to the process's real start time) — never a pid from the request. It runs only while resolving a session whose first transcript route says custom endpoint + login AND the scan lists two or more `mix` wrappers; at most one run at a time, at most once per pid per 30 s on a miss; a hit is kept in memory for that (pid, procStart) for the server's life and never written to disk. It keeps only the port of a `127.0.0.1`/`[::1]` peer that equals a scanned `mix` wrapper's own `port`; every other line, remote address and descriptor is discarded. It never reads another process's environment, memory or command line, signals nothing, opens no socket and sends nothing.*

No exception is proposed for reading process environments (appendix).

## Sequencing — rev 3 (each step leaves `make check` green; supersedes the rev 2 list below)

1. **providers/claude.py** — `first_route`, tail `route`, `session_models`, allowlists. Tests R1–R3. No caller, no behaviour change.
2. **models.py** — `wrapper_for` (rev 3 order), `_rec_roles`, `_resume_argv`, `resume_plan(…, choice)`, `_live_port`, `public_wrapper`; `resume_argv_for` rebuilt on `_resume_argv`. Tests W1–W14, C4. No caller yet; existing `test_models.py` resume tests stay green unchanged (they pin `resume_argv_for`).
3. **term_gate.py** — `resume_argv(sid, choice=None)` → `resume_plan`; `session_model`. The behaviour switch for every argv path at once. Tests P1–P4.
4. **registry.py + server.py** — `meta.wrapper`, `resume_cmd`, `resume_cmd_or_plain`, `mcp_reload_hint`; `GET /api/session/wrapper`. Tests L1–L3, P5, M1, C6.
5. **term_vt.py + term_launch.py** — `resume_wrapper` on both routes, spawn gate on `info["path"]`, `pane_mix` match rule. Tests A2, C1–C3, C5, C7. (Rev 2's A1/409 is not built.)
6. **SPA** — chip; `ExtModels.resumeChoice` + dialog; the five entry points; "Resume on…". Test U1.
7. **Docs** — rule-6 texts 1–3 (rev 3, verbatim), README line. Rule 6 lands in the same commit as step 5, because step 5 is what first runs the widened behaviour; if the steps are squashed, one commit.

Restart after merge (`make serve`): server code and `web/` change.

## Sequencing — rev 2 (superseded)

1. **providers/claude.py** — `first_route`, tail `route`, `session_models`, allowlists. Tests R1–R3. No caller yet, no behaviour change.
2. **models.py** — `wrapper_for`, `resume_plan`, `_live_port`, `public_wrapper`. Tests W1–W9. No caller yet.
3. **term_gate.py** — `resume_argv` → `resume_plan`; `session_model`. This is the behaviour switch for every argv path at once (one seam). Tests P1–P4; existing `test_models.py` resume tests must stay green unchanged.
4. **registry.py** — `meta.wrapper`, `resume_cmd` through `resume_plan`, `resume_cmd_or_plain`, `mcp_reload_hint`. Tests L1–L3, P5, M1.
5. **term_vt.py** — gate for inferred mix, 409 guard. Tests A1–A2.
6. **SPA** chip + POST field. Test U1.
7. **Docs** — rule 6 texts, README.

Restart after merge (`make serve`): server code and `web/` change.

## Tests — rev 3 (changes to the rev 2 table below; every row red-provable by reverting the named line)

Fixtures as rev 2, plus: `mix.json` written into the test's temp `config.MIX_FILE`; the scan cache seeded through `models._SCAN["list"]` (what `validate` reads via `_cached()`); a non-scanned but **valid-looking** executable wrapper stub at `<tmp>/evil/claude-evil` (passes `classify`, so only the scan check can refuse it).

| # | Test | Asserts | Red when |
|---|---|---|---|
| W1 (**inverted**) | `test_route_beats_conflicting_record` | record `{wrapper: claude-mix, roles: {main: "or-high"}}` + first route `anthropic` → `wrapper_for` = `claude`, `source=route, exact`; `resume_plan` argv == `["claude","--resume",SID]` (no `ANTHROPIC_MODEL=`); `note` mentions the record | record tier restored above the route |
| W10 | `test_record_roles_applied_only_on_matching_wrapper` | route `customEndpoint/login`, single mix candidate `claude-mix`, record on `claude-mix` with a main role → argv contains the mix `KIND_ENV` main var `=<id>`; same record but the only candidate is `claude-mine` → argv has no assignment, only `-u` | `_resume_argv` drops roles, or applies them across wrappers |
| W11 | `test_missing_launch_wrapper_refuses_with_recreate` | record on `<tmp>/claude-gone` (absent), route `customEndpoint/login`, one other mix wrapper scanned → `wrapper_for.error` set, `name == "claude-gone"`; `resume_plan` raises `ModelError` with `.recreate == <tmp>/claude-gone`; never argv on the other wrapper | delete the record guard (it would silently pick the remaining wrapper) |
| W12 | `test_record_guard_ignored_on_plain_route` | same missing record, route `anthropic` → `claude`, no error | guard ignores the route class |
| W13 | `test_ambiguous_litellm_is_port_order_guess_not_error` | two mix candidates (4010, 4011), no live, no alias, `MIX_WRAPPER=""` → `claude-mix` (4010), `source=port-order, confidence=guess`, `error == ""`; resume without choice launches `claude-mix` | rev 2's ambiguity `error` kept |
| W14 | `test_no_route_live_then_alias_then_model` | no route line: live stub hits 4011 → `claude-mine, live, exact`; no live + `or-high` in a subagent → `claude-mix, alias, inferred`; neither → `model` (today's launcher); `lsof` runs for the no-route live case and not when zero mix wrappers are scanned | drop either no-route tier or widen the trigger |
| W6 (**amended**) | `test_litellm_alias_then_default_then_port_order` | as rev 2 but the last rung expects `port-order, guess`, not `error` | — |
| W7 (**amended**) | `test_lsof_trigger_exact` | zero `update._run` calls for: single mix candidate with a route, plain route, or-lib route, dead/procStart-mismatched pid, no mix wrapper scanned; exactly one call for: two candidates + LiteLLM route + live pid, and no route + one mix wrapper + live pid | trigger widened beyond exception 3 |
| C1 | `test_resume_choice_non_scanned_path_refused` | `POST /api/term/pty {mode:"resume", session:SID, resume_wrapper:"<tmp>/evil/claude-evil"}` → 400, body `error` contains "not found by the scan", no pty spawned (pty count unchanged), `spawn_gate` not taken; same body on `POST /api/term/open` → 400 and `build_script` never called | `validate` skipped / path used directly |
| C2 | `test_resume_choice_overrides_once_and_writes_nothing` | resolver says `claude-mix`; POST with `resume_wrapper=<claude-mine path>` → spawned argv ends `[claude-mine, "--resume", SID]`; `mix.json` bytes and mtime unchanged; a second resume with no field → `claude-mix` again; `/api/session` `meta.wrapper.path` still `claude-mix` | choice persisted or ignored |
| C3 | `test_resume_choice_rejects_non_string_and_argv_text` | `resume_wrapper` = `123`, `["claude"]`, `"claude --dangerously-skip-permissions"`, `"claude-mix"` (a bare name, not the scanned path) → each 400, nothing spawned | type check or exact-path match loosened |
| C4 | `test_choice_plain_and_choice_equal_to_resolved_are_identical_argv` | `choice="claude"` on a no-record session == `["claude","--resume",SID]` (byte-identical to today's plain); `choice == resolved path` → same argv as `choice=None` | `_resume_argv` diverges by entry route |
| C5 | `test_resume_on_other_wrapper_does_not_propagate_record` | picker record on `claude-mix`, resume with `resume_wrapper=claude-mine` → the pane's `mix` is `None` (so `_propagate_mix` writes no successor record); resume with `claude-mix` → pane `mix` set as today | `pane_mix` taken unconditionally |
| C6 | `test_session_wrapper_route` | `GET /api/session/wrapper?id=SID` → `{wrapper, recreate, choices}`; `choices[0].path == "claude"`; every other choice path is in the seeded scan; `wrapper` equals `parse_any(SID)["meta"]["wrapper"]`; route refused for a read-only (tunnel) visitor; Auggie id → `wrapper: null` | route reads a second derivation, or allow-listed RO |
| C7 | `test_resume_wrapper_ignored_outside_resume_mode` | `mode=new` with `resume_wrapper=<evil>` and no `wrapper` → `launch_argv` path unchanged (today's launcher), evil path never in argv | field read in the wrong mode |
| L3 (**widened**) | `test_label_and_resume_never_disagree` | for every rev 3 fixture (plain route, or-lib, mix single, live, alias, default, port-order, no-route model, record-on-same-wrapper, record-on-other-wrapper, missing launch wrapper): the wrapper element of `term_gate.resume_argv(SID)`, of `shlex.split(meta.resume_cmd)`, and the dialog default (`/api/session/wrapper` `wrapper.path`) are all equal to `meta.wrapper.path`, or `meta.wrapper.error` is set and both resume paths refuse | break any one side |
| P4 (**widened**) | `test_every_resume_seam_uses_the_resolver` | adds `term_launch.open_terminal` with no field and with `resume_wrapper` | revert any seam |
| U1 (**widened**) | `test_heading_wrapper_chip_and_resume_picker` (source test) | rev 2 chip checks; `ext_models.js` exports `resumeChoice` and builds `#mixresumewrap`; each of `ext_vt.js`, `ext_launch.js`, `ext_cr_term.js`, `ext_cr_boot.js`, `app.js` contains `resume_wrapper` and calls `resumeChoice`; no `wrapper:` key added to any resume POST; `node --check` on every changed file | an entry point skips the helper |
| A1 | **removed** (no 409 guard in rev 3) | | |

## Tests (rev 2 table; rows not amended above still apply)

Fixtures: write small transcripts into the test's temp `projects/` dir with `api-request-route` / `api-request` / `assistant` lines; stub `models.discover` with fake scan entries (`claude-mix` port 4010 aliases `[…, "or-high"]`, `claude-mine` port 4011 aliases `[…, "claude-fable-5-2"]`, `claude-or` kind `or-lib`) backed by real executable stub scripts so `_read_wrapper`/`wrapper_entry` pass; stub `update._run` for `lsof`.

| # | Test | Asserts | Red when |
|---|---|---|---|
| R1 | `test_first_route_reads_first_allowlisted_line` | route seq `customEndpoint/login` then `anthropic/login` → `first_route` = customEndpoint/login; tail `route` = anthropic/login | `first_route` returns the latest |
| R2 | `test_route_credential_allowlist_drops_unknown_values` | a route line with `credential: "sk-ant-TESTTOKEN"` → ignored; `"TESTTOKEN"` absent from `json.dumps` of `first_route`, `wrapper_for`, `parse_any` | drop the allowlist check |
| R3 | `test_first_route_head_cap_falls_back_to_tail` | first route at 1.2 MiB → `first_route` None; `wrapper_for.source == "route-late"` | remove the cap or the tail branch |
| W1 | `test_record_wins` | picker record `claude-mix` + transcript route `anthropic` → `source=record, path=claude-mix, exact` | swap precedence |
| W2 | `test_route_plain_beats_vendor_model` | route `anthropic`, model `openai/gpt-x` → `path=claude, exact` (E5 alone says the OR launcher) | delete route step |
| W3 | `test_route_litellm_single_candidate` | one mix wrapper, model `claude-opus-5-5` → `claude-mix, inferred` (today: plain) | delete LiteLLM branch |
| W4 | `test_route_token_is_or_lib_without_any_assistant_turn` | `customEndpoint/token`, no assistant line → configured OR launcher (today: plain) | delete token branch |
| W5 | `test_litellm_live_port_picks_exact` | two candidates, `lsof` stub `n127.0.0.1:50717->127.0.0.1:4011` → `claude-mine, source=live, exact`; a remote peer line alone → no pick; second call within 30 s on a miss doesn't re-run lsof | delete `_live_port` use / memo |
| W6 | `test_litellm_alias_then_default_then_ambiguous` | `or-high` in subagent → claude-mix `alias`; none + `MIX_WRAPPER=claude-mine` → `default, guess`; `MIX_WRAPPER` not a candidate → `error`, `name==""` | remove any rung |
| W7 | `test_lsof_never_runs_for_single_candidate_or_plain_or_dead_pid` | `update._run` stub records zero calls in those cases; argv exactly `["lsof","-nP","-a","-p",str(pid),"-iTCP","-sTCP:ESTABLISHED","-Fn"]` | widen the trigger |
| W8 | `test_model_fallback_matches_todays_launcher` | no record, no route → `source=model`; path == old `_launcher_for` result for both `claude-opus-5-5` and `openai/…` | change step 4 |
| W9 | `test_resolver_never_writes_mix_json` | mtime/content of `mix.json` unchanged after `wrapper_for` + `resume_plan` + `open_pty` resume on every non-record fixture | any `record_session` on that path |
| P1 | `test_resume_argv_mix_inferred_unsets_roles` | W3 fixture → `term_gate.resume_argv` = `env_prefix({}, "mix") + [mix_path, "--resume", SID]` | revert `resume_argv` to the old fallback |
| P2 | `test_resume_or_lib_byte_identical_to_today` | `88a317ad`-style session with OR model and launcher unchanged → argv equals `gateway.wrap_launcher(or) + ["--resume", SID]` | — (regression guard) |
| P3 | `test_resume_refuses_missing_or_ambiguous_never_plain` | inferred wrapper deleted, and W6-ambiguous → `ModelError`; `resume_cmd` None; `resume_cmd_or_plain` `""` | fall back to `claude` |
| P4 | `test_every_resume_seam_uses_the_resolver` | for the W3 fixture: `term_gate.resume_argv`, `registry.resume_cmd`, `term_vt._daemon_commands(short, SID)[1]`, `term_launch.build_script(…resume_argv…)`, `upgrade_candidates` row command all contain `mix_path` | revert any one seam |
| P5 | `test_daemon_row_uses_transcript_not_model_arg` (G3) | `_daemon_commands` for a `customEndpoint/token` session → OR launcher | — |
| L1 | `test_meta_wrapper_shape_claude` | `parse_any(SID)["meta"]["wrapper"]` has exactly `{name,path,kind,source,confidence,note,error}` | remove the line |
| L2 | `test_meta_wrapper_null_for_auggie` | Auggie detail `meta["wrapper"] is None` (key present) | remove provider-wide default |
| L3 | **`test_label_and_resume_never_disagree`** | for every fixture (record, plain, or-lib, mix single, mix live, alias, default, model, ambiguous, missing): either `meta.wrapper.path` equals the wrapper element of `term_gate.resume_argv(SID)` **and** of `shlex.split(meta.resume_cmd)`, or `meta.wrapper.error` is set **and** both resume paths refuse | break either side's derivation |
| M1 | `test_mcp_reload_allowed_only_for_plain_non_record` | route-plain job → allowed; route-mix → show-only; picker record → show-only (existing test unchanged) | revert to `mix_record` |
| A1 | `test_open_pty_resume_wrapper_mismatch_409` | POST `mode=resume, wrapper=claude-mix` while resolver says claude-mine → 409, nothing spawned; matching path → spawns | remove guard |
| A2 | `test_open_pty_resume_inferred_mix_takes_spawn_gate` | inferred mix resume holds `models.spawn_gate(mix_path)` | drop the gate |
| U1 | `test_heading_wrapper_chip` (source test) | `id=hwrap` in index.html; app.js reads `m.wrapper`, sets `textContent` from `w.name`, sends `wrapper:` on resume; css has `.wrapchip[hidden]{display:none!important}` and `conf-guess`; `node --check` green | remove chip/render |

Gate: `unset TRACKER_AUTH OR_KEY_CMD; make check` → `selfcheck ok` (commit hook runs the full gate; >2 min timeout; one module per process if OOM-killed). End-to-end: worktree server on a free port; `curl /api/session?id=<sid>` for `1322d895` (record), `4e36fb5d` (route, hand-started LiteLLM), `43638406` (route token), `ce252714` (plain), an old pre-2.1.299 session (model) and check `meta.wrapper` + `meta.resume_cmd`; screenshot the chip at desktop and phone width.

## Risky spots — rev 3 additions

**Risk 4 — picker sessions lose their one-click resume** (Where-it-didn't-fit 3). With two LiteLLM wrappers and no alias signal, every ended picker `claude-mix` session is a `port-order` guess and opens the dialog on Resume. The guess is right here (lowest port = `claude-mix`), but a third LiteLLM wrapper on a lower port would make it wrong for all of them. **Fallback:** Decision 1.

**Risk 5 — a picker dialog on every non-exact resume adds a step.** Mitigated: `exact` stays one click; "Resume on…" is opt-in. **Fallback:** show the dialog only for `guess`/`error`, and let `inferred` one-click (one line in `resumeChoice`).

**Risk 6 — the scan cache is empty right after a server restart.** `validate` reads `_cached()`; a choice POSTed before the first scan finishes is refused with "not found by the scan". The dialog's own `GET /api/session/wrapper` calls `discover()`, which starts the scan, and its `choices` come from the same cache, so a choice the dialog offered is one the server accepts. A resume with no choice is unaffected.

Risk 1 (rev 2, label drift for hand-started LiteLLM sessions) is reduced: what launches is now the path the client showed or the user picked, so drift between poll and click can't launch an unseen wrapper.

## Risky spot + fallback (rev 2)

**Risk 1 — the label can change for a hand-started LiteLLM session** when the machine has two LiteLLM wrappers: while the process is live and connected, E3 says `claude-mine (exact)`; after it exits (or after a tracker restart drops the memo) the resolver falls to alias/default and may say `claude-mix (guess)`. Resume always follows the label at that moment and the 409 guard stops a click on a stale label, so they never disagree — but the answer can move. **Fallback:** if review or the user dislikes the drift, drop E3 entirely (rule-6 exception 3 not added): ambiguous LiteLLM sessions show `MIX_WRAPPER` as a `guess` chip, stable.

**Risk 2 — head-scan cost on huge transcripts** in the 2 s detail poll. Bounded at 1 MiB, resumed from the last offset, a hit memoised forever; the tail part rides the existing `_tail_scan` memo. **Fallback:** move `first_route` behind the existing full `parse_session` pass (which already reads every line for the detail view) and memo per (mtime, size).

**Risk 3 — Claude Code renames `api-request-route` or its enum values.** Unknown values are dropped and the resolver falls to step 4 (today's behaviour), so the failure mode is "as today", never a wrong wrapper.

## Decisions — rev 3 (open)

1. **Let a picker record break a LiteLLM tie (recommended).** One rung, inside the `customEndpoint`+`login` branch only, after the live port and before alias/default/port-order: if a valid `mix.json` record names one of the LiteLLM candidates, pick it (`source=route`, `confidence=exact`, note "launch record"). The route line still decides the class, so a record can never override `anthropic` or `token` (W1 stays green), and the record still can't name a wrapper outside the route's class. Effect here: the 8 ended `claude-mix` picker sessions resume on `claude-mix` with one click, as today, instead of a `guess` + dialog. Cost: the record is again an identity source within the class, which the "keep only the route-line" answer may have meant to exclude. Default in this plan: **not built** (orchestrator's reading); one-line add + one test (`test_record_breaks_litellm_tie_only`) if approved.
2. **When the dialog opens.** Planned: on every non-`exact` answer, plus "Resume on…" always. Alternative: only on `guess`/`error` (Risk 5 fallback).

Rev 2 decisions 1–3 are answered (Rev 3 changes, top): records are out of the order; `lsof` approved; ambiguous sessions get a guess chip and the resume picker.

## Decisions the user may want to overrule (rev 2, answered)

1. **Picker records (`mix.json`) stay the top-priority source.** They are the only source with the exact path and roles, and they already exist (no new writes). Overrule → transcript-first; same answer for every session seen here, but the picker's roles would no longer be re-applied on resume.
2. **Approve rule-6 exception 3 (`lsof` on the live Claude pid's TCP peers).** It is needed only to tell two LiteLLM wrappers apart for a session started by hand; without it those sessions resume on `MIX_WRAPPER` marked `guess`. Reading process environments is not proposed (it would pull tokens and the LiteLLM master key into the tracker).
3. **Ambiguity policy.** Proposed: an unresolvable LiteLLM choice falls to `MIX_WRAPPER` (chip `guess`, `?`) when that is a LiteLLM wrapper, and refuses resume only when no LiteLLM wrapper can be named; pre-2.1.299 sessions with no route keep today's model inference, shown as a `guess` chip instead of no chip. Overrule → refuse every `guess` resume until the user picks a wrapper.

## Appendix — environment reading (NOT proposed)

Draft only, if the user ever wants exact detection of an idle live session:

> *Exception (draft, not adopted): `aitracker/models.py`'s `_live_env_base` may run `ps -E -o command= -p <pid>` (same pid rule as `_live_port`), extract only the value of `ANTHROPIC_BASE_URL` and discard the rest of the output in memory without logging or returning it.*

Why not: the output necessarily contains `ANTHROPIC_AUTH_TOKEN`, `ANTHROPIC_CUSTOM_HEADERS` (LiteLLM master key) and any other secret in that process's environment; E2 + E3 already cover the decision.

Out of scope, noted: the Control Room header does not get the chip in this change (it reads the same `meta.wrapper` in a follow-up).

## Implementation

- Implemented the route-derived wrapper resolver, one-shot resume selection, server route and heading/picker wiring in `aitracker/`; tests are in `tests/test_wrapper_label_resume.py` and existing affected test modules. `running_sessions()` now supplies its already-verified `procStart` internally for lsof's recheck and PID-reuse-safe cache.
- The user chose silent Gateway=OpenRouter model-guess resumes and then said "Keep the check (Recommended)": the helper returns the displayed path as `resume_gateway_path`, which is compared and never put in argv. No `gateway` token or `resume_wrapper_path` was built; `resume_wrapper` accepts only `claude` or a scanned path. If the transcript has an unread middle, the absence of route lines is unproven, so this silent exception is not used and the picker opens.
- During branch-sync, `models.validate(..., resume=True)` was added as a keyword-only exception to the upstream saved-key gate: only the new-launch no-key rejection is skipped on a resume pick; scan/classification and other validation remain. Both no-key resume acceptance and no-key new-launch rejection were red-proved. Route and gateway resume tests also red-proved the upstream trust flag tail, auto-model setting and bypass-toggle behavior.
- Red-proved by scoped reversions: route mapping (18 dependent tests), first-route and credential allowlisting, the built-in self-check route assertion, matching-wrapper role and pane isolation, LiteLLM record tie-break, lsof tail-only/unread-middle/malformed skips and both permitted lookup cases, unscanned-wrapper rejection, inferred mix spawn gate, label field for Claude and Auggie, gateway present/missing and stale-path handling, silent-gateway UI/API signal, and the board's Resume on… menu.
- MCP reload is now no broader than the base: it requires an Anthropic model gateway, no picker record, no custom endpoint in the first/latest observed route, and no resolved mix/OR wrapper. Unknown malformed route evidence fails closed; a missing route by itself remains neutral. The plain-to-custom, alias-to-mix, base-plain and unknown-route tests were red-proved.
- The coordinator accepted hiding **Resume on…** while an already-attached terminal suppresses in-browser resume, preserving the existing no-duplicate behavior.
- Review N5 resolved: when the visible heading chip differs from the newly resolved exact wrapper, the shared resume picker opens instead of silently switching wrappers.
- Remaining guard proofs, each observed RED under a scoped temporary break and restored: `test_resolver_never_writes_mix_json` (injected a fixture-only state write); `test_resume_choice_rejects_non_string_and_argv_text` and `test_resume_route_rejects_non_string_and_argv_text` (coerced invalid values to plain); `test_model_fallback_matches_todays_launcher` (forced a different launcher); `test_resume_wrapper_ignored_outside_resume_mode` (rejected that field for new sessions); `test_missing_launch_wrapper_refuses_with_recreate` (disabled the missing-record guard). `test_resume_refuses_missing_never_plain` initially stayed green without the guard; its fixture now includes a second available wrapper and a refreshed scan, and it then went RED when the guard was disabled and GREEN when restored.
- Read-only tunnel denial: **not proved red — a red-proof would need a temporary allowlist weakening, which the classifier blocked; it passes on the production allowlist.** The allowlist was restored immediately; the blocked action was not retried.
- Selected module runs: `test_models`, `test_wrapper_label_resume`, `test_term_gate`, `test_term_launch`, `test_tsplit_classic`, `test_tsplit_header`, `test_models_ui`, `test_selfcheck` passed; `test_term_vt_exec`, `test_tsplit_shared`, `test_tsplit_toolbar`, `test_term_split_menu`, `test_mcp_reload`, `test_claude_running` passed on rerun after expected fixture changes. The previously failing `test_term_vt` and bundle cases passed in isolation after corrections. These results predate the latest base and later edits and are not final gate evidence.
- The original implementation and proof commits passed their pre-sync hooks, then were rebased as `563e086e32fd182c9b888c5deb2a7cf35099ea59` and `a17d573728419cc6961b9c1bf67c68768308c377` onto `585a02a5ba3efdfd31bd9438c9f9be62f7ebc55e`. No stash, push, or manual policy edit performed.
- Applied reconciled S3, S1, S2, S4, N6 and N5. Their new regression checks went red on scoped reversions and green after restoration; S4's cross-class guard was also red-proved. The existing gateway trust test now uses a route-less OpenRouter-model transcript instead of mocking an obsolete resolver seam, without weakening its assertions. The upgrade-candidate fixture now mocks the new plan seam.
- Development checks at head `a17d573728419cc6961b9c1bf67c68768308c377` with uncommitted fixes, base `585a02a5ba3efdfd31bd9438c9f9be62f7ebc55e`: focused wrapper/terminal modules passed (199 tests); `node --check` passed. A broader 596-test run failed one terminal timing test; a terminal-only rerun failed that test plus a kill timing test. Both failed tests subsequently passed in isolation on base and on the changed tree.
- Final implementation commit `9eb0cb9bc3cdf92a7828d5aa3e770d941cc9933e` includes base `585a02a5ba3efdfd31bd9438c9f9be62f7ebc55e` and passed its pre-commit gate (one test module per process). Intact check found all tests from the implementation commits present, except one renamed route test whose assertions remain byte-for-byte identical; trust, bypass and key-gate modules passed the hook.
- Full single-process `python -m unittest discover -s tests` on `9eb0cb9bc3cdf92a7828d5aa3e770d941cc9933e` / base `585a02a5ba3efdfd31bd9438c9f9be62f7ebc55e`: 4,445 tests, `selfcheck ok`, one failure (`test_wrapper_health.TestSuiteHermetic.test_suite_never_reads_the_real_config_json`). The identical full gate on detached base `585a02a5ba3efdfd31bd9438c9f9be62f7ebc55e`: 4,353 tests, `selfcheck ok`, the same single failure. A two-test base reproduction showed `test_term_vt.TestTermRendererConfigDefault` reloads the shared config module and resets its hermetic `CONFIG_FILE` before the later wrapper-health assertion. Both files exist on base; the new wrapper-label test file sorts after both. Verdict: same as base, one pre-existing order-dependent failure; no code change. The scratch base worktree was clean and zero ahead and removed without force.
- Post-note full gate on `a4281c703f1129fa5637e85abecff32a1b0bd633` / base `585a02a5ba3efdfd31bd9438c9f9be62f7ebc55e` had that same hermeticity failure and two additional PTY timing failures. The idle-reap case passed when retried alone. For the startup-wait case, ten interleaved isolated runs per revision with load below 30 produced 1/10 failures on `a4281c7` and 3/10 on base `585a02a`; consistent with the known timing flake, though the sample is small. A transient fetch failure paused the run after three pairs; it resumed without repeating them. The clean, zero-ahead detached A/B worktree was removed without force.
