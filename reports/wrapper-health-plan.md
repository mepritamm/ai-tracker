# Wrapper health: working key, full aliases, reachable defaults, proxy restart, in-app Test — technical plan (rev 2)

Branch/worktree: `worktree-openrouter-test-key` (`.claude/worktrees/openrouter-test-key`), base `personal/main` @ f3f23f5.

Shape: `/tracker-gap`. Each capability lands once, at a shared seam, and covers:
- every wrapper kind (`or-lib`, `mix`, `fixed`, `plain`);
- every launch path (picker launch, picker resume, Gateway=OpenRouter launch/resume, typed/external).

## Decisions (user, 2026-12-11)

These answer draft-1's D1–D4 and four earlier questions. Answers are as relayed by the coordinator; the user's own words are in quotes.

1. **Key.** Created wrappers read the tracker's saved key (template v2). D1 = **yes**: everything the app launches or restarts (including the user's own claude-or and claude-mix) gets the tracker key via `OR_KEY_CMD`. Shell launches keep the Keychain key, and the app shows a one-line hint.
2. **D2 = upgrade in place.** The app regenerates the existing app-created claude-mine to template v2, keeping `litellm.yaml`, `hooks.py` and `master.key`. This is allowed only for wrappers recorded in `mix.json.created`, which needs a rule-6 change.
3. **Proxy.** User: *"when key is changed or pushed, automatically restarts with a small popup saying that this will reboot the LiteLLM proxy"*.
   - On saving or changing the key, the SPA shows a small popup naming each proxy that will reboot, plus the live tracker panes on it. The app then restarts them automatically.
   - Also keep the stale marker and the manual Restart proxy button.
   - Scope = **all** wrapper proxies: the user's claude-mix on 4010 and the app-created ones.
   - Restart hands over the tracker key (`OR_KEY_CMD`).
4. **Blocked models.** User: *"it should dynamically look for the models and look for the models that are blocked, the models that are blocked, gets a brief disclaimer and user shouldnt be able to select that in the wrapper, if user is changing the default wrapper then it should notify the user to change any blocked model and ask the user to select something else"*.
   - The server derives "blocked" dynamically: an id missing from the key's listing, or one that got a guardrail 404.
   - Blocked ids show a brief disclaimer and are not selectable.
   - When the default wrapper changes, or the defaults hold a blocked id, the app notifies the user and asks for a replacement. It never replaces anything silently.
5. **Aliases = AUTO-SYNC.** The app rewrites the fenced alias block automatically whenever the key's model listing changes, and on create and upgrade, for every listed, non-blocked id. The explicit Sync button stays.
6. **Test.** User: *"3 must and then shows the cost for the real model test"*.
   - The per-wrapper Test always runs free checks first: key valid, alias present, model in the key listing, not blocked.
   - It then offers a real per-model completion test with an estimated cost from the listing's prices. It sends only after the user confirms.
   - The Config → Server **Test key** button goes ahead as planned.

### Final answers (user, 2026-12-11) — plan signed off for implementation

7. **claude-mix auto-sync** = *"Auto-insert the block"*.
   - Auto-sync also **inserts** the managed alias block into a user-owned `litellm.yaml` that lacks it.
   - Before the first insert it takes a one-time `.ai-tracker.bak` backup.
   - It refuses the same cases as `sync_aliases`: a symlink, a file over 256 KiB, a damaged fence, a bad `model_list`, and an mtime/size race.
8. **After a background auto-sync changes a wrapper's aliases** — user: *"close the terminal and then restart the proxy and prompt the user that the terminal is getting restarted"*.
   - Notify the user in the SPA, naming the wrapper and the tracker terminals that will restart.
   - Stop the tracker terminals running sessions on that proxy.
   - Restart the proxy with the tracker key, through the same path as the key-change flow.
   - Resume those sessions through `term_vt.open_pty`.
   - Reuse the agent-upgrade restart seam: `term_vt.stop_for_upgrade`, the resume-all/`_agent_resume` path, its resume preconditions, and the `continue, re-read CLAUDE.md` prompt rule.
   - Never touch sessions that are not in tracker terminals.
9. **claude-mine upgrade** = *"Yes, with backup"* (as planned).
10. **Confirmed defaults:**
    - Cancel in the key-save popup saves nothing.
    - Open claude-or sessions keep the old key until relaunched, and the popup says so.

## 0. The ask (verbatim) and the contract

> "can you make sure that the wrapper can be generated correctly and it should be able to have access to the models
> correctly and all of that should happen right from the app itself"

Plus a **Test key** button in Config → Server.

| # | Clause | Lands at |
|---|---|---|
| C1 | Wrappers get a **working** key from the app: created ones (v2, upgraded in place) and the user's own lib.sh wrappers (claude-or, claude-mix) | `gateway.or_key_env()` → `models.env_prefix`, the Gateway launcher sites and proxy restart; template v2; `models.upgrade_wrapper` |
| C2 | Aliases cover every listed, non-blocked model, **auto-synced** on listing change, create and upgrade, with the Sync button kept | `models.catalog()` key source; `models._or_alias_ids()`; `models.auto_sync()` called from the listing thread |
| C3 | Blocked models: derived dynamically, shown with a disclaimer, not selectable; default-wrapper change asks for replacements | `catalog()[i].blocked/blocked_reason` → `_serves`/`validate`; `api_models.role_conflicts`; SPA replacement dialog |
| C4 | A key change brings up a popup and restarts **all** proxies automatically; the stale marker and manual Restart stay | `POST /api/config` secret branch `restart_proxies`; `models.restart_proxies()`; `proxy_status` |
| C5 | Test = free checks always, then a real test after a cost estimate and confirm; plus Test key | `models.wrapper_checks()`; `models.start_wrapper_test()` with a 409 cost confirm; `accounts.openrouter_probe`; `GET /api/usage/openrouter?fresh=1` |
| C6 | Tests that go red without each change, with node-driven SPA tests as in f3f23f5 | `tests/test_wrapper_health.py` (new), `tests/test_models_ui.py`, `tests/test_usage_ui.py` |

Root causes, from the probe matrix in `~/.claude/jobs/1fd90b0e/tmp/wrapper-probe-report.md`:
1. lib.sh `or_key()` returns the dead Keychain key, so every request gets a 401. → C1, C4.
2. Six models the key lists have no alias. → C2.
3. `anthropic/claude-{sonnet,haiku}-5.5` fall into the `anthropic/*` catch-all, which sends them to Anthropic directly. → C2.
4. kimi-k3, glm-5.3-flash and gpt-6.1-sol get a guardrail 404 but are still offered as defaults. → C3.

## 1. C1 — a working key, from the app

### Options (unchanged; C + D chosen by the user)

| Option | Verdict |
|---|---|
| A. Write the tracker key into the Keychain item `openrouter-poc` | Rejected. `security … -w <key>` puts the key in argv, the prompt form needs a tty, and the item is the plugin's state. It is kept only as a **one-line hint** for shell launches. |
| B. Fingerprint-compare the wrapper's key with the tracker's | Rejected. It would mean reading the Keychain secret. The C5 checks and test detect a dead key instead. |
| **C. `OR_KEY_CMD` points at the tracker's saved key** | **Chosen (decision 1).** lib.sh `or_key()` (L45-55) tries `$OPENROUTER_API_KEY` → `$OR_KEY_CMD` → Keychain → key file, and a caller-set `OR_KEY_CMD` beats the env file (L9-18). |
| **D. Template v2 reads the tracker key directly** | **Chosen (decisions 1 and 2), plus an in-place upgrade of created v1 wrappers.** |

### Implementation

1. **`aitracker/gateway.py`** — add `or_key_cmd()`, `or_key_env()` and `_saved_or_key()`.
   - `_saved_or_key()` is moved from `accounts._acct_or_key` (accounts.py:233), which stays as an alias so there is one validator.
   - `or_key_cmd()` returns `" ".join(shlex.quote(a) for a in (sys.executable, "-I", "-c", _OR_KEY_PROG, config.CONFIG_FILE))`, or `""` when no key is saved.
   - `_OR_KEY_PROG` prints `OPENROUTER_API_KEY` from the JSON if it starts with `sk-or-`. Otherwise it exits 1, so lib.sh falls through to its own sources.
   - `or_key_env()` returns `["-u","OPENROUTER_API_KEY","OR_KEY_CMD=<cmd>"]`, or `[]`.
2. **`models.env_prefix`** (models.py:111-130) — append `or_key_env()` for every kind except `plain`.
   - Both callers inherit it: `launch_argv` (L540) and `resume_argv_for` (L204/210).
   - `mix.json` stores wrapper + roles only, so a resume re-derives the command.
3. **Gateway=OpenRouter launches** — add `gateway.launcher_argv(gw)`, which returns `[ENV_BIN] + or_key_env() + [launcher(gw)]` for OPENROUTER. Call sites:
   - `term_gate.py:758`;
   - `term_vt.py:3457`;
   - `registry.py:224-225` (the display command, via `shlex.join`).

   `term_vt._strip_env` (L2362) already skips the prefix, so live-pane detection is unaffected.
4. **Template v2** (models.py:732-797; `TEMPLATE_VERSION` L723 → 2).
   - Drop `@KEYSRC@`. L776 becomes:
     ```bash
     key=$(sh -c "${OR_KEY_CMD:-@KEYCMD@}" 2>/dev/null) || key=""
     [ -n "$key" ] || { echo "@NAME@: no OpenRouter key: save one in the tracker (Config > Server)" >&2; exit 1; }
     ```
   - `_write_files` (L942-955) substitutes `@KEYCMD@` = `shlex.quote(gateway.or_key_cmd())`. Its precondition changes from `key_source_line()` to "key saved".
   - `api_models` gains `create_ready`, and `ext_models.js:203` uses it.
   - `_record_created` (L990) also records `sha256` of the bin it wrote, so a later upgrade can tell a hand-edited file.
5. **In-place upgrade (decision 2)** — `models.upgrade_wrapper(path)`, reached by `POST /api/models/wrapper {action:"upgrade", path}`.
   - **Allowed only for** a `path` in `mix.json.created` whose record has `template < TEMPLATE_VERSION`.
   - The bin must be a regular file (lstat, not a symlink) owned by us. If the record has a `sha256` (v2+), the current file must match it; v1 records have none, and decision 2 authorises those.
   - Steps:
     1. Copy the old bin once to `<bin>.ai-tracker.bak` (O_EXCL; skipped if it exists).
     2. Render v2 with the recorded `port` and name.
     3. Write a same-dir temp file (`O_EXCL|O_NOFOLLOW`, 0755) and `os.replace` it over the bin.
     4. Update the record to `template: 2`, `sha256`, `upgraded_at`.
   - It keeps `litellm.yaml`, `hooks.py` and `master.key` untouched, then runs one auto-sync (C2) for that wrapper.
   - `api_models` flags `upgradable: true`, and the card shows an **Upgrade** button.
   - Recreate (L1016) also writes v2.
6. **Hint for shell launches (decision 1).** When the free checks or the real test find `key_rejected`, or when the stale marker is set, on an `or-lib` or user-owned `mix` wrapper, the server adds one fixed line: "Launches from your own shell still use the Keychain key; update it with `security add-generic-password -U -s openrouter-poc -a "$USER" -w` (it prompts)."
7. **Text.** `ext_cr_dialogs.js:1852` currently says "Your OpenRouter launcher reads it from there". It becomes: "…and every wrapper the tracker launches or restarts".

## 2. C2 — aliases: every listed, non-blocked model, auto-synced

1. **`accounts.openrouter_listed()`** (new; accounts.py after L499) returns `(ids, known)` from the cached `_ORM` body, read under `_ORM._lock`. It never calls `get()` and opens no socket.
2. **`models.catalog()`** (L74-98) adds the source `"key"` for listed ids. Accounts is imported lazily inside the function. Every entry also gets `blocked` and `blocked_reason`; see C3.
3. **`models._or_alias_ids(wr, names_outside)`** returns OpenRouter catalog ids that are not blocked and not defined outside the fence. It is one policy, used by `sync_aliases` (L673 `want`), `_write_files` (L949 `ids`) and `auto_sync`.
4. **`anthropic/...` OpenRouter ids** become explicit aliases. `_alias_block` (L641-650) already writes `model: "anthropic/<id>"`, so this needs no change. The exact-match vs wildcard precedence is a risk; see §8.
5. **AUTO-SYNC (decision 5)** — `models.auto_sync(reason)`:
   - **Trigger.**
     - At the end of a successful `_acct_orm_producer` run (accounts.py:436-490, on the `_ORM` background thread, never a request handler), accounts calls `m = sys.modules.get("aitracker.models"); m and m.on_listing(ids)`. Using `sys.modules` avoids an import cycle.
     - `on_listing` compares a hash of the sorted ids, plus the blocked set, with `mix.json["synced"][path]`. If anything changed, it starts **one** daemon thread that runs `sync_aliases` for each eligible wrapper.
     - Create and upgrade call it directly, for that one wrapper.
   - **Eligible wrappers (decision 7).** Every scanned `mix` wrapper with a `config_dir`, the user's own claude-mix included.
     - For a yaml with no fence, `sync_aliases` **inserts** it under the single block-style `model_list:` line. The code already does this (`head + block + rest`, L670-676).
     - For a yaml the tracker did not create, the one-time `.ai-tracker.bak` (L679-681) is taken before the first write.
   - **Guards.** Every existing `sync_aliases` refusal applies unchanged:
     - a non-regular or symlinked yaml (L660-664);
     - a file over `YAML_MAX` 256 KiB;
     - a damaged or duplicated fence (`_fence_split`);
     - a missing, duplicated or flow-style `model_list:`;
     - an mtime/size change while writing;
     - and all of it runs under `_YAML_LOCK`.

     A refusal or failure is recorded per wrapper (`auto_sync: {state, at, error}`) and shown on the card. It never raises into the listing thread. Auto-sync is a no-op when the listing is unknown.
   - **Proxy and terminals (decision 8).** When an auto-sync for a wrapper both wrote the file (`res["written"]`) **and** changed that wrapper's managed alias set (sha256 of the sorted fence ids ≠ `mix.json.synced[path]`), it calls `models.request_proxy_cycle(path, "aliases")`. See C4.6. That stops the wrapper's tracker terminals, restarts the proxy with the tracker key, and resumes them.
     - The proxy status also reports `aliases_pending: yaml_mtime > pid_mtime`, for a manual Sync or a cycle that is waiting.
6. **The Sync button stays.** It calls the same `sync_aliases`, and while the listing is cold it gives the same "listing loading, retry" refusal.

## 3. C3 — blocked models (dynamic, disclaimed, unselectable; replacement on default change)

1. **Derivation (server, dynamic).**
   - An OpenRouter catalog id is `blocked` when either:
     - (a) the listing is `known` and the id is absent, with reason "not in your key's model list (workspace guardrail)"; or
     - (b) a C5 real test or probe got a 404 guardrail or "no endpoints" for it. This is held in `models._BLOCKED_SEEN = {id: at}` with reason "blocked by OpenRouter guardrail (seen <time>)".
   - (b) is cleared when the listing hash changes (`on_listing`), so the set recovers if an admin lifts the guardrail.
   - Anthropic ids are never blocked.
2. **Not selectable.**
   - `_serves` (L444) returns False for blocked ids, so `_servable` (L456) excludes them.
   - `validate` (L462) refuses them with `blocked_reason`.
   - `api_models` returns, per wrapper, `blocked: [{id, reason}]`, so pickers can list them **disabled** with the disclaimer: `ext_models.js` picker options and the role-default selects at `ext_cr_dialogs.js` around L2100. The selects get `<option disabled>id — reason</option>`, using the server's text.
   - `orListing` (ext_models.js L227+) only shows listed ids, which are never blocked by (a). A (b)-blocked row gets the same disclaimer from a new server row field, `blocked_reason`.
3. **Default-wrapper change and blocked defaults.**
   - `api_models` returns `role_conflicts: {<wrapper path>: [{role, id, reason, choices:[ids]}]}`. For each non-missing wrapper, it covers every MIX_ROLES entry that wrapper can't serve (blocked, or not servable). `choices` is that wrapper's servable, non-blocked ids, in server order.
   - In Config → Models → Defaults, changing **Default wrapper** (the `serverRow('Default wrapper', 'MIX_WRAPPER', …)` commit at `ext_cr_dialogs.js` around L2091) looks up `role_conflicts[newPath]`.
     - If it is non-empty, the SPA opens a small dialog: "<wrapper> can't run these defaults: reviewer = moonshotai/kimi-k3 — <reason>. Pick a replacement:". It has one select per conflict, filled from `choices`, plus "leave on the wrapper's own default" (blank).
     - **Save** writes MIX_WRAPPER and then MIX_ROLES through the existing `saveMix`. **Cancel** keeps the old wrapper.
   - If the **current** default wrapper has conflicts (today: reviewer kimi-k3 and cheap glm-5.3-flash), a notice with a **Fix** button opens the same dialog.
   - Nothing is auto-replaced. Meanwhile `_default_launch` (L502) keeps dropping the unservable role without failing, so launches work.
   - Rule 5 is respected: the server computes conflicts, reasons and choices, and the SPA only renders them.

## 4. C4 — proxy restart: automatic on key change (with popup), stale marker, manual button

1. **`models.proxy_status(entry)`** for `mix` wrappers with `config_dir` and `port` returns `{running, started_at, stale_key, aliases_pending, live}`:
   - `running` = `_port_ready(port)` (L549);
   - `started_at` = the pidfile mtime;
   - `stale_key` = `mix.json.key_at > started_at`;
   - `aliases_pending` = yaml mtime > pid mtime;
   - `live` = `live_panes(path)`.

   `api_models` attaches it as `proxy`.
2. **Key change.** The server.py secret branch (L835-855) stamps `key_at` in `mix.json` via `store._update_json`. It sits next to `usage_invalidate("openrouter")`.
3. **Popup, then automatic restart (decision 3).**
   - `openrouterKeyBlock.save` (ext_cr_dialogs.js:1883) first fetches `GET /api/models`. Then:
     - If any `mix` wrapper has `proxy.running`, it shows `window.confirm`: "Saving this key reboots the LiteLLM proxy for: claude-mix (port 4010; 2 live tracker panes: <titles>), claude-mine (port 4011). Those sessions lose the proxy for a few seconds. Continue?" The names, ports and pane titles all come from the server.
     - Live claude-or panes (from `/api/models` `wrappers[].live_sessions` for `or-lib`) get one more line: "claude-or sessions keep the old key until relaunched".
     - **OK** → `POST /api/config {key, value, restart_proxies: true}`. **Cancel** → nothing is saved. That is the reading of "automatically restarts"; see Undecided.
     - With no running proxies, there is no popup.
   - Server: after the 0600 write, `if body.get("restart_proxies") is True and models present: models.restart_proxies("key")`. It runs on one background job, never in the handler; the response is `{ok, restarting: [names]}`. Every **running** proxy of a scanned `mix` wrapper (user's and created) restarts **sequentially**. A proxy that isn't running picks up the key on its next start.
   - The SPA paints the per-proxy result from `api_models.wrappers[].proxy.restart` (`{state, detail, at}`), polling every 3 s with a cap, as the install job does at ext_cr_dialogs.js:2142.
4. **`models.restart_proxy(path)`** — shared by the automatic restart and the manual **Restart proxy** button (`POST /api/models/wrapper {action:"restart_proxy", path}`, confirm when `live_sessions > 0`). Steps:
   - (a) The path must be a scanned `mix` entry with `config_dir` and `port`.
   - (b) The pid comes from `<config_dir>/litellm.pid`: a regular file of at most 32 bytes holding an int.
   - (c) That pid must check out, via `update._run`:
     - it is the only result of `lsof -nP -iTCP:<port> -sTCP:LISTEN -t`;
     - `ps -o uid=,command= -p <pid>` shows our uid and `litellm`;
     - otherwise refuse and show `<wrapper> --stop`.
   - (d) SIGTERM that pid; wait ≤10 s for the port; then SIGKILL that pid only.
   - (e) `update._run([ENV_BIN, *gateway.or_key_env(), path, "--version"], timeout=150, env=_clean_env(), cwd=~)`. The wrapper's own code starts the proxy with the tracker key, then runs `claude --version` and exits. No session, transcript or pty is created.
   - (f) `_port_ready(port)`, then store `{state, detail}`.
5. **Rule 6 text (wrappers exception).**
   - Replace "and never starts or stops the LiteLLM proxy (the wrapper does)" with:
     > It restarts a scanned `mix` wrapper's LiteLLM proxy only (i) for every running one, sequentially on one background job, after a local caller saved or changed the OpenRouter key through `POST /api/config`'s secret branch with `restart_proxies: true` (the SPA sends it only after a confirm naming each proxy and its live tracker panes), or (ii) when a local caller presses Config → Models' Restart proxy. Never on a launch, poll, page load or listing refresh. It sends SIGTERM (then, after 10 s, SIGKILL) only to the single pid in that wrapper's `<config_dir>/litellm.pid`, only after `lsof -nP -iTCP:<port> -sTCP:LISTEN -t` and `ps -o uid=,command= -p <pid>` (both through `update._run`) show that pid is this user's `litellm` listening on the wrapper's port. It then runs `/usr/bin/env -u OPENROUTER_API_KEY OR_KEY_CMD=<keycmd> <wrapper> --version` through `update._run` (no shell, stdin closed, own process group, cwd `~`, 150 s timeout, credentials stripped from its env), so the wrapper's own code starts the proxy. It never signals any other process.
   - Replace "never edits a wrapper it did not create" with:
     > never edits a wrapper it did not create; a wrapper it did create (its path in `mix.json.created`, a regular non-symlink file owned by this user, and — when the record has one — unchanged since its recorded sha256) it may regenerate in place from the current template on a local caller's Upgrade press, after a one-time `<bin>.ai-tracker.bak` copy, keeping its `litellm.yaml`, `hooks.py` and `master.key`.
   - The secret paragraph in `server.py` / `config.py` (L144-152) gains: "Saving it may restart the wrapper proxies as the model-picker wrappers exception allows."
6. **Proxy cycle after an alias change (decision 8)** — stop the terminals, restart the proxy, resume. It **reuses the agent-upgrade seam.**
   - **Where it runs.**
     - `models.request_proxy_cycle(path, reason)` is called only from the auto-sync daemon thread (C2.5). It is never called from a request handler.
     - It hands off to a new agent job, `agent_cli._agent_launch("litellm", "proxy_cycle", _agent_job_proxy_cycle, (path, reason))` (agent_cli.py:391). That gives it the existing single job slot, so it never overlaps an agent upgrade, resume-all or tracker self-update (`_APPLY`), plus `_agent_set`/`_agent_push` progress and the `/api/agents` job snapshot.
     - If the slot is busy (409), the request is parked in `models._CYCLE_PENDING[path]` and retried by the same daemon thread every 30 s, up to 20 tries. After that it is recorded as `auto_sync.error = "proxy restart deferred — agent job busy"`, and `aliases_pending` stays true.
   - **Debounce (no loop).**
     - A cycle starts only when the alias set actually changed (the C2.5 hash).
     - It runs at most once per wrapper per `CYCLE_MIN_INTERVAL = 600 s`. A second change inside the window is coalesced into one cycle at the end of the window.
     - The `synced` hash is written **before** the cycle, so a re-sync of the same set never re-triggers one.
     - The proxy restart itself never writes the yaml, so it can't feed back into auto-sync.
   - **`_agent_job_proxy_cycle(job, path, reason)`**, in order:
     1. **Notice.**
        - Under `_pending_lock()`, read `cands = tv.upgrade_candidates()` (term_vt.py:4621). Keep only rows whose `tty` is a pane from `tv._wrapper_live(path)` (term_vt.py:2383): live tracker panes whose command or recorded mix is exactly this wrapper. Sessions outside tracker terminals are never candidates.
        - Split with `_agent_split(cands)` (agent_cli.py:288); a non-stoppable row → item `not_restarted` with its reason.
        - Set `job.step = "<wrapper>: aliases changed — restarting its LiteLLM proxy; tracker terminals <titles> close and resume in 10 s"`, and push one `pending` item per terminal.
        - Then sleep `CYCLE_NOTICE_S = 10`, so the SPA's toast lands before anything stops.
     2. **Stop.** For each work unit, use the same dup-group logic as `_agent_restart_all` (agent_cli.py:580-640). Factor its grouping into `_agent_units(rows, pairs)` so both jobs share it.
        - Stop through `_agent_stop_one` (agent_cli.py:645): `stop_for_upgrade` (term_vt.py:3959) for TUI panes, `claude stop <short>` for a daemon pane.
        - Record `(primary, busy)`. A failed or unconfirmed stop → that unit is reported and **not** resumed. The other units still go ahead.
        - Every candidate counts as confirmed: decision 8 is the standing confirmation, and the notice is the prompt.
     3. **Restart.** Run `models.restart_proxy(path)` (C4.4), with the same guards and the same `or_key_env()` argv as the key-change flow, then wait for `_port_ready`.
        - If the proxy doesn't come up, it still resumes, because the wrapper starts its own proxy on launch. The failure goes in the summary.
     4. **Resume.** For each stopped unit, call `_agent_resume(job, tv, primary, busy)` (agent_cli.py:747).
        - That is `open_pty {session, mode:"resume"}`, which goes through `term_gate.resume_argv` → `models.resume_argv_for`, i.e. `env … OR_KEY_CMD=… <wrapper> --resume <id>`.
        - `prompt: AGENT_RESUME_PROMPT` ("continue, re-read CLAUDE.md") is added **only** when the session was busy, which is the existing rule.
        - Copies in a dup group get the `closed` item as in `_agent_restart_group`.
        - The existing MAX_TERMS / `needs_slot` check is kept.
     5. **Summary.** `"<wrapper>: proxy restarted (aliases changed); resumed <n> of <m> terminal(s): …"`, then `state = "done"`.
   - **How the SPA learns of it.** It uses the existing header-not-body trick on the 2 s `/api/list` poll (server.py:489-499, `X-Term-Count`).
     - A new header, `X-Agent-Job: <id>:<action>`, is sent while an agent job is running or finished within the last 60 s.
     - `app.js` (next to L1581) reads it. For an unseen id with action `proxy_cycle`, it calls the existing `agentWatchJob(id)` (ext_cr_dialogs.js:1398), exposed on `window`.
     - It shows `toast({title: job.step})` straight away, so the wrapper and terminals are named before the stop, and the job summary toast follows when it finishes, which is existing behaviour.
     - All the text comes from the server.
   - **Rule 6 text (agent CLI exception).** Add after "…that the user confirmed by (terminal, session) in the warning.":
     > Also (user-requested 2026-12-11: "close the terminal and then restart the proxy and prompt the user that the terminal is getting restarted"): after an automatic alias sync changed a LiteLLM wrapper's managed alias set, `agent_cli`'s `proxy_cycle` job — started only from models.py's auto-sync thread, never from a request handler, at most once per wrapper per 600 s and only when the alias set actually changed — may stop the sessions running in tracker terminals on that wrapper (`term_vt._wrapper_live`), with the same `stop_for_upgrade` / `claude stop <short>` code and preconditions, after a 10 s notice published as its job step; restart that wrapper's proxy as the model-picker wrappers exception allows; and resume each stopped session once through `term_vt.open_pty` with the same resume preconditions and prompt rule. No per-terminal confirmation is asked (the user's standing decision); it never stops, signals or edits a session that is not running in a tracker terminal on that wrapper.

     The wrappers exception's restart trigger list gets item (iii): "after an automatic alias sync changed the alias set, inside the agent-CLI `proxy_cycle` job".

## 5. C5 — Test: free checks always, then a real test after a cost estimate and confirm

### Config → Server "Test key" (no server change)

`openrouterKeyBlock` (ext_cr_dialogs.js:1845-1892) gets a **Test key** button when `peek.key_set`.
- It calls `crCall('/api/usage/openrouter?fresh=1')` and re-polls every 1.5 s while `refreshing` (at most 20 times).
- It paints the result inline, using only server fields:
  - ok → "Key works · `remaining_text`/`limit_text` · checked <age>";
  - rejected → "OpenRouter rejected this key: `error`";
  - error → "`error` (retry in `retry_in` s)".

### Per-wrapper Test in Config → Models

**Phase 1: free checks**, always run. `POST /api/models/wrapper {action:"test", path}` starts a background job (single-flight, 202). It makes **no billable request**. Results go into `api_models.wrappers[].test = {phase:"checks", state, at, checks:[…], rows:[…], estimate}`.

Wrapper-level checks:
1. **Key valid**: `_OR` state from `accounts.openrouter_usage(fresh=True)`, the existing `/key` call, which isn't billed.
2. **Key listing loaded**: `openrouter_listed().known`.
3. **mix only**:
   - proxy running;
   - `proxy.stale_key` false;
   - `aliases_pending` false;
   - proxy aliases loaded: `GET http://127.0.0.1:<port>/v1/models` with `x-litellm-api-key: Bearer <master.key>`. This is free and lists model names; it is **not** LiteLLM's `/health`, which makes paid calls.
4. A hint (§1.6) where it applies.

Per-model rows, for each id in `servable ∪ blocked`:
- `alias present` (mix: in yaml aliases and in the proxy's `/v1/models`);
- `in key listing`;
- `not blocked`, with reason.

Every label comes from the server.

**Phase 2: the real test, with a cost estimate.**
- `test.estimate = {rows:[{id, in_per_m, out_per_m, usd}], total_usd, tokens:{in: 20, out: 8}}`, for ids that passed every phase-1 check. Prices come from the listing rows (`in_per_m` / `out_per_m`, accounts.py:405). `usd = (20*in + 8*out)/1e6`.
  - An unpriced id shows "price unknown".
  - Subscription aliases show "uses your Claude login — not tested".
- The SPA shows "Run real test on N models — est. $X.XXXX".
- `POST {action:"test", path, real:true}` without `confirm` → **409** `NeedsConfirm` with the server-recomputed estimate. This is the existing install-LiteLLM confirm pattern (models.py:862, `api_wrapper_action` L1200). The SPA's `run()` confirms it.
- With `confirm:true` it runs on the background job: at most 40 ids, 20 s each, a 180 s budget, one test at a time globally, and no repeat of the same wrapper within 30 s.
- Routes:
  - **mix**: `http.client` `POST 127.0.0.1:<port>/v1/messages`, headers `x-litellm-api-key` and `anthropic-version`, body `{model, max_tokens: 8, messages:[{role:"user", content:"ping"}]}`.
  - **or-lib**: `accounts.openrouter_probe(id)` → `POST https://us.openrouter.ai/api/v1/messages` (a constant URL; Bearer saved key; `_AcctNoRedirect`; reads ≤16 KiB).
- Results:
  - 200 → ok;
  - 401 → key_rejected (+ hint);
  - 400 "no healthy deployments"/"Invalid model" → not_aliased;
  - 404 guardrail/endpoints → blocked, which also records `_BLOCKED_SEEN`, so the id becomes unselectable (C3.1b);
  - anything else → error with a sanitised message (≤200 chars).
- Neither the master key nor the OpenRouter key appears in a result or a log.
- `fixed` and `plain` have no Test.

**Rule 6 text.**
- OpenRouter key/listing exception: "two kinds of outbound connection" → "three kinds…", adding:
  > `POST https://us.openrouter.ai/api/v1/messages` (`openrouter_probe`; body `{model: <MIX_ID_RE id>, max_tokens: 8, messages: [one 4-byte user message]}`), run only on models.py's wrapper-Test thread after a local caller confirmed the cost estimate for an `or-lib` wrapper; at most 40 per confirm, one test at a time, 20 s timeout, ≤16 KiB read; only the status and a sanitised `error.message` are kept.
- Picker launch exception: replace "that loopback connect is the only socket this path opens, and it sends nothing" with:
  > …and, on Config → Models' Test (local caller, never on a launch or poll), a `GET /v1/models` (free checks) and — only after the user confirmed the cost estimate — a `POST /v1/messages` per model to `127.0.0.1:<the wrapper's own PORT>`, authenticated with `<config_dir>/master.key` (read, never returned or logged).
- Picker launch exception, key text. Replace "No credential is ever placed in argv or a pty's env by this path; the wrapper obtains its own keys, and the tracker's `OPENROUTER_API_KEY` never reaches a wrapper." with:
  > No credential is ever placed in argv or a pty's env by this path. A non-plain wrapper's prefix carries `-u OPENROUTER_API_KEY OR_KEY_CMD=<keycmd>` while a key is saved, and the Gateway=OpenRouter launcher carries the same pair via `gateway.launcher_argv` (`term_vt` new-session, `term_gate.resume_argv`, `registry.resume_cmd`). `<keycmd>` is `gateway.or_key_cmd()`: a fixed command that prints the saved key from `aitracker/config.json` and contains only the config path. A wrapper that honours it (openrouter-poc `lib.sh`, a tracker-created wrapper) passes the key on as it always has (claude-or: Claude Code's env; mix: its proxy's env). The tracker itself never writes the key into argv, an env, any file but config.json, a response or a log.
- The argv-shape sentence becomes `[/usr/bin/env, (-u <VAR>)…, <VAR>=<id>…, (-u OPENROUTER_API_KEY OR_KEY_CMD=<keycmd>), <wrapper>, --session-id <uuid4> | --resume <sid>]`.
- Wrappers exception: the key-source clause becomes:
  > obtains the OpenRouter key at proxy start by running `${OR_KEY_CMD:-<keycmd>}` (template 2, shell-quoted into the file, which never holds the key); template-1 wrappers keep their copied `lib.sh` source line until upgraded.
- **Alias sync exception.** Replace "reached only by `POST /api/models/wrapper` `{action:"sync"}` from a local caller (`server._local_caller`, not read-only) pressing Config's "Sync models" button, never on a launch, poll, page load or when a model id is added" with:
  > reached by `POST /api/models/wrapper` `{action:"sync"}` from a local caller pressing "Sync models"; by create/upgrade/recreate of a tracker-created wrapper; and automatically (user-requested 2026-12-11, "AUTO-SYNC", "Auto-insert the block") on a daemon thread started by the OpenRouter listing's background producer when a successful listing's id set or the blocked set differs from the one last synced into that wrapper (`mix.json.synced`) — for every scanned LiteLLM wrapper, inserting the fenced block into a yaml that lacks it (one-time `.ai-tracker.bak` for a yaml the tracker did not create; every refusal above still applies). Never on a launch, poll or page load, never when a model id is added, and never on an unknown listing. A manual Sync restarts nothing; an automatic sync that changed a wrapper's alias set hands it to the agent-CLI `proxy_cycle` job (see that exception).

## 6. C6 — tests (each goes red with its change reverted)

These are in `tests/test_wrapper_health.py`, which reuses the `test_models_write.py` fixtures: `SENTINEL`, tmp bin/cfg, stub `litellm`/`claude`, and the template harness at L500ff.

| Test | Proves | Red without |
|---|---|---|
| `test_launch_and_resume_argv_carry_key_cmd_not_key` | or-lib and mix argv has `-u OPENROUTER_API_KEY`, `OR_KEY_CMD=…`; plain and no-key cases have neither; `SENTINEL` never appears in argv or `mix.json` | C1.2 |
| `test_key_cmd_prints_saved_key_and_fails_without` | `sh -c "<cmd>"` prints `SENTINEL`; with no key it exits non-zero | C1.1 |
| `test_lib_sh_or_key_prefers_tracker_cmd_over_keychain` | Copy of lib.sh `or_key()` with a stub `security` printing a dead key; with the prefix it returns `SENTINEL` | C1.2 |
| `test_gateway_launcher_argv_sites` | `term_gate.resume_argv` and `registry.resume_cmd` carry the prefix; `_cmd_argv0(shlex.join(argv))` still names the launcher | C1.3 |
| `test_template_v2_proxy_gets_tracker_key` | Stub litellm records `sha256($OPENROUTER_API_KEY)` = `sha256(SENTINEL)` even with a dead-key stub `security`; the bin has no `SENTINEL` | C1.4 |
| `test_create_needs_saved_key_not_lib_sh` | `create_ready` follows the saved key, not `or_key_source` | C1.4 |
| `test_upgrade_v1_in_place_keeps_yaml_hooks_master` | A v1 created wrapper → v2 bin, `.ai-tracker.bak` once, yaml, hooks and master.key byte-identical, record `template 2` + `sha256` | C1.5 |
| `test_upgrade_refuses_uncreated_symlink_or_edited` | Refuses: not in `created`, a symlink bin, a v2 record whose sha256 mismatches, already current | C1.5 |
| `test_catalog_blocked_dynamic` | Listing seeded: an alias id absent → blocked (a); `_BLOCKED_SEEN` → blocked (b); a listing-hash change clears (b); unknown listing → not blocked | C3.1 |
| `test_blocked_not_servable_validate_conflicts` | `_servable` excludes blocked ids; `validate` gives the reason; `api_models.role_conflicts[path]` names reviewer/cheap with `choices` that exclude blocked ids; `wrappers[].blocked` lists them | C3.2-3 |
| `test_sync_every_listed_id_incl_anthropic` | Fence = every listed, non-blocked id; `anthropic/claude-sonnet-5.5` → `anthropic/anthropic/…`; a stale fenced id is dropped; non-fence lines untouched | C2.3-4 |
| `test_auto_sync_on_listing_change` | A producer success with a new id set syncs every scanned mix wrapper; the same set again → no write; unknown listing → no write; runs on the auto-sync daemon thread (the request handler never writes) | C2.5 |
| `test_auto_sync_inserts_fence_into_unfenced_user_yaml` | A user yaml without a fence gets the block under `model_list:`, with `.ai-tracker.bak` written once (and not on the second sync); a symlink, a file over 256 KiB, a damaged fence, a flow-style or duplicate `model_list`, and an mtime race each leave the yaml byte-identical and record `auto_sync.error` | C2.5 / decision 7 |
| `test_cycle_only_on_alias_set_change_and_debounced` | The same alias set → no cycle; a changed set → exactly one `request_proxy_cycle`; a second change within 600 s → coalesced to one deferred cycle; `synced` written before the cycle; the proxy restart never re-triggers sync | C4.6 |
| `test_proxy_cycle_order_and_scope` | Fake `tv` from `tests/test_agent_cli_jobs.py`: candidates on wrapper A (one busy, one idle, one dup pair) and on wrapper B. Calls happen in the order notice step → `stop_for_upgrade` for A's panes only → `restart_proxy(A)` → `open_pty` resume. The prompt appears only for the busy one; the dup copy is `closed`; B and non-tracker sessions are untouched; a failed stop is not resumed | C4.6 |
| `test_proxy_cycle_defers_when_agent_job_busy` | `_agent_launch` gives 409 → parked; retried and run once the slot frees; gives up after 20 tries with `auto_sync.error` | C4.6 |
| `test_list_header_announces_proxy_cycle_job` | `/api/list` carries `X-Agent-Job: <id>:proxy_cycle` while the job runs and for 60 s after; absent otherwise | C4.6 |
| `test_key_save_with_restart_restarts_all_running_proxies` | `POST /api/config {…, restart_proxies:true}` stamps `key_at` and restarts each running stub proxy sequentially (new pidfiles); without the flag nothing restarts and `stale_key` is true; not-running proxies are skipped | C4.2-3 |
| `test_restart_proxy_guards_and_argv` | Refuses a pid that isn't the listener, a wrong uid, or a command without `litellm` (stub `lsof`/`ps`); run argv is exactly `[env, -u, OPENROUTER_API_KEY, OR_KEY_CMD=…, path, --version]` | C4.4 |
| `test_free_checks_make_no_billable_call` | A fake loopback proxy serves `/v1/models`; a mocked opener asserts no `POST /messages`; per-model rows (alias present / in listing / not blocked) and the estimate total come from listing prices | C5 phase 1 |
| `test_real_test_needs_cost_confirm_then_classifies` | `real:true` without confirm → 409 with the estimate; confirmed → the fake proxy's 200/401/400/404-guardrail map to ok/key_rejected/not_aliased/blocked, and the 404 adds to `_BLOCKED_SEEN`; or-lib goes through `openrouter_probe` (constant URL, Bearer, `max_tokens` 8); caps (40, 30 s repeat) hold; no key → no network; master key never in the result | C5 phase 2 |
| `test_wrapper_actions_new_refuse_non_local` | Extends `test_models_write` L163 to `test` / `upgrade` / `restart_proxy`: 403 when not local; 202, with no synchronous network | C4/C5 |

SPA tests, node-driven (the `test_models_ui.py` `_STUB` harness, L44-70, as in f3f23f5):
- **`TestWrapperHealthBehaviour`** (`test_models_ui.py`):
  - (a) Test renders the phase-1 checks and the estimate line. "Run real test" POSTs `real:true`, and a 409 goes through the existing confirm path.
  - (b) **Upgrade** appears only when `upgradable` is set.
  - (c) Restart proxy confirms when there are live panes; Cancel sends no POST.
  - (d) The `stale_key` and `aliases_pending` notices show.
  - (e) Blocked ids render as `disabled` options carrying the server reason, and can never be selected.
  - (f) Changing Default wrapper with `role_conflicts` opens the replacement dialog. Save posts MIX_WRAPPER then MIX_ROLES; Cancel posts nothing. The current-default conflict shows a Fix notice.
  - (g) `test_no_hardcoded_model_ids…` still holds.
- **`tests/test_usage_ui.py`**:
  - Test key calls `?fresh=1`, paints ok, rejected and error, polls while refreshing, and is absent when no key is set or read-only.
  - Saving the key with running proxies shows a popup naming each proxy, port and live pane. OK → POST carries `restart_proxies:true`; Cancel → no POST. With no running proxies there is no popup.
- **`tests/test_agents_ui.py`** (node, the existing agent-job harness):
  - An `/api/list` response with `X-Agent-Job: 7:proxy_cycle` makes app.js call `agentWatchJob(7)` once.
  - It toasts the server's `job.step`, which names the wrapper and terminals, and then the summary toast follows.
  - An already-seen id or another action → no toast.
- `test_every_web_js_and_the_baked_script_parse` stays green.

Gate: `unset TRACKER_AUTH; make check` → `selfcheck ok`. Run the new module alone first (OOM risk). The commit hook needs more than 2 minutes.

## 7. Sequencing

1. **S1 (C1.1-1.3, 1.7).** Key cmd/env, `env_prefix`, the Gateway sites. This unblocks claude-or and gives every later restart its key.
2. **S2 (C2.1-2.4, C3).** `openrouter_listed`, `catalog` blocked, `_or_alias_ids`, `_serves`/`validate`, `role_conflicts`, the Sync cold guard.
3. **S3 (C1.4-1.5).** Template v2, the Create precondition, `upgrade_wrapper` (records sha256).
4. **S4 (C4).** `key_at`, `proxy_status`, `restart_proxy`, `restart_proxies` from the secret branch. Needs S1 and S3.
5. **S5 (C2.5, decision 7).** Auto-sync from the listing thread, including fence insertion into user yamls. It comes after S2 (policy) and S4 (restart).
6. **S5b (C4.6, decision 8).**
   - Factor `_agent_units` out of `_agent_restart_all`, then run the existing agent-upgrade tests unchanged to prove it is a pure refactor.
   - Add `_agent_job_proxy_cycle`, `request_proxy_cycle` with its debounce and deferral, and the `X-Agent-Job` header.
   - Wire auto-sync → cycle last, once each part's red-first test exists.
7. **S6 (C5).** Free checks, estimate, 409 confirm, `openrouter_probe`, `_BLOCKED_SEEN`.
8. **S7.** SPA: wrapper card (Test, Upgrade, Restart, notices), disabled blocked options, the replacement dialog, Test key, the key-save popup, and the `X-Agent-Job` → `agentWatchJob` hook in app.js. Then the node tests, the rule-6 text (§1, §4 including the C4.6 agent-CLI addition, §5), the config.py L144-152 comment, and the README.
9. **Live proof** (restart-kind change, `make serve`):
   1. Upgrade claude-mine (backup written).
   2. Open Config → Models so the listing loads. Auto-sync should insert the block into claude-mix's yaml (`.ai-tracker.bak` appears), and because its alias set changed, a `proxy_cycle` toast should name claude-mix and its tracker terminals. Those terminals stop, the 4010 proxy restarts with the tracker key, and the sessions resume.
   3. Re-save the key; the popup shows; claude-mix and claude-mine restart.
   4. Test each wrapper. Free checks should be all green, then a confirmed real test should give 12/12 ok on claude-or, claude-mix and claude-mine.
   5. kimi-k3 and glm-5.3-flash should show as disabled and blocked, and the Defaults Fix dialog should ask for replacements.

## 8. Risky spots and fallbacks

- **Auto-sync writes (and inserts a fence into) the user's own yaml unattended (decision 7).**
  - Bounded: every `sync_aliases` refusal applies, a one-time `.ai-tracker.bak` is taken, and it is a no-op on an unknown listing. Failures are recorded, never raised.
  - Fallback: a `MIX_AUTO_SYNC` config switch (default on).
- **The proxy cycle restarts the user's terminals without a per-terminal confirm (decision 8).**
  - Bounded:
    - only tracker panes on that exact wrapper (`_wrapper_live`);
    - only when the alias set really changed;
    - at most once per wrapper per 600 s;
    - a 10 s notice first;
    - busy sessions are resumed with the prompt;
    - a failed stop is never followed by a resume, so it is never resumed twice;
    - it shares the agent job slot, so it never overlaps an upgrade, resume-all or self-update.
  - **Loop risk**, e.g. a guardrail flapping between listings, or a Test adding `_BLOCKED_SEEN`. The hash plus the 600 s debounce cap it at 6 cycles an hour at worst.
  - Fallback: the same `MIX_AUTO_SYNC=0` switch stops both the sync and the cycle.
- **No browser open during a cycle.** The cycle still runs: the notice is the job step and the result is in the `/api/agents` job snapshot. Busy sessions resume with "continue, re-read CLAUDE.md", so no work is lost; the next page load shows the summary toast within the 60 s header window, or in Config → Agents.
- **The listing producer now triggers writes.** `on_listing` only hashes and spawns a thread; it never writes on the `_ORM` thread. Its exceptions are swallowed, so the listing body is never lost.
- **The key-save popup races a proxy that starts in between.** The server restarts every proxy running at job time, not the list the SPA showed. The result names each proxy restarted, and the popup text says "running proxies".
- **Restarting the user's claude-mix (`proxy_in_pane`) via `--version`.** The new proxy sits in `update._run`'s process group, and a timeout kill would take it down. 150 s is more than the wrapper's 90 s readiness loop. Documented.
- **Restart kills the wrong process.** Guarded by pidfile = LISTEN owner = our uid = `litellm` in the command line. Otherwise it refuses and shows `<wrapper> --stop`.
- **LiteLLM exact-vs-wildcard precedence for `anthropic/...` ids** is unverified for 1.110.2.
  - Detection: phase-2 Test on claude-mine.
  - Fallback: template v2 drops the `anthropic/*` catch-all (the subscription ids are explicit).
- **The free checks pass but Claude Code still rejects an id.** Phase 2 reproduces the route without Claude Code. If the live proof disagrees, add an opt-in single-model "Deep test" (`<wrapper> -p ping --model <id> --no-session-persistence --settings {"disableAllHooks":true} --strict-mcp-config` via `update._run`), with its own cost notice.
- **Upgrading v1 has no sha baseline.** It overwrites claude-mine even if the user hand-edited it. Mitigation: a one-time `.ai-tracker.bak`, and decision 2 authorises this. v2+ upgrades require the sha256 to match.
- **Estimates are approximate.** OpenRouter may add per-request or provider minimums, so the SPA labels the figure as an "estimate".

## 9. Undecided — none (all resolved 2026-12-11)

- **U1. Key-save popup Cancel:** saves nothing (decision 10).
- **U2. Auto-sync on an unfenced user yaml:** auto-inserts the block (decision 7).
- **U3. After a background auto-sync:** the `proxy_cycle` job stops the terminals, restarts the proxy and resumes them (decision 8).
- **U4. Live claude-or panes on a key change:** they keep the old key until relaunched, and the popup says so (decision 10).

## Deviations (implementation, steps 1-8)

- Template 2 puts the key command in a `KEYCMD_DEFAULT=<shlex-quoted>` assignment and runs `sh -c "${OR_KEY_CMD:-$KEYCMD_DEFAULT}"`; embedding the quoted text inside the double-quoted `${...:-...}` (plan 1.4) would have left literal quote characters in the command.
- The shell-launch hint (plan 1.6) does not name the Keychain item: the repo's public-scrub test (`test_no_vendor_or_poc_names_in_sources`) bans that vendor/plugin name in sources, so `models.HINT_SHELL` says "the key your launcher script reads (for example a macOS Keychain item)".
- `MIX_AUTO_SYNC` (plan 8 fallback switch) is the env var `TRACKER_MIX_AUTO_SYNC=0`, not a config.json key (a config key needs EDITABLE/validator/resolver plumbing and its test fixtures); it stops both the sync and the cycle.
- `proxy_cycle` pushes no `pending` items (plan 4.6.1): the job step names the wrapper and terminals, and adding a new item outcome would have changed the summary/verify code shared with the upgrade job. `_agent_units`, `_agent_stop_unit` and `_agent_resume_unit` were factored out; the existing agent tests pass unchanged.
- Manual `restart_proxy` and `test` return 202 and run on a background thread (the plan's sync handler would block for up to 150 s); the SPA polls `/api/models` every 3 s while a test or restart is running.
- `create_wrapper` now waits for its rescan and, when the key listing is already known, runs one auto-sync for the new wrapper.
- A blocked alias NAME that is not itself a catalog id (e.g. an alias whose upstream is blocked) is not treated as blocked: blocking is by catalog id only.
- Ids in the SPA's Test estimate are the catalog ids that passed the free checks; `or-lib` wrappers' ids are every non-blocked listed OpenRouter id.
- The commit hook's full gate failed three times on load-sensitive tests unrelated to this change (`test_folder_terminal`, `test_term_vt` inject timing, `test_service` route) and passed on retry; no hook was bypassed.
