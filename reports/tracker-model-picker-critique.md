# Tracker model picker — adversarial critique of the design + plan (before code)

Reviewer: opus critic, read-only. Base: worktree `tracker-model-picker` @ `41bfce3`.
Inputs: `reports/tracker-model-picker-design.md`, `reports/tracker-model-picker-plan.md`, `CLAUDE.md`,
`.claude/rules/conventions.md`, `.claude/skills/tracker-gap/SKILL.md`, `~/.local/bin/claude-mix`,
`~/.local/bin/claude-or`, `~/.config/claude-mix/{litellm.yaml,hooks.py}`, `~/.config/openrouter-poc/lib.sh`,
the openrouter-poc plugin 1.0.2 cache. Nothing launched, no network, no key value read or printed.

**Counts: 0 critical · 3 high · 8 medium · 14 low.**

The plan's skeleton is sound: a fixed ROLES table, an env prefix inside argv, a sidecar read at the single
`resume_argv` seam, and a fenced alias block. The three high findings show it breaks on the live path anyway.
(1) The planned proxy-lifetime fix creates three new failures. (2) The sidecar loses the mix after the
first `/clear`. (3) The user's own claude-mix races itself when the tracker resumes several mix sessions
at once.

---

## HIGH

### H1 — The `set -m` proxy fix turns LiteLLM into Claude's "tool work"
1. **Defect** (high, implementation). Plan §3.2 `create_wrapper` and §3.7 put the `nohup … litellm &` start
   inside `set -m … set +m`, so LiteLLM gets its own process group. The wrapper then runs
   `exec env … claude` (claude-mix:42-49), so **bash's pid becomes Claude's pid**, and LiteLLM is now a
   direct child of Claude in a different pgid. That is exactly how `term_vt._claude_work_children`
   (term_vt.py:4472-4499: `ppid == claude_pid and pgid != claude_pid`) defines Claude's tool work.
   Its consumers then misfire:
   - `_claude_busy` (term_vt.py:4804) → the idle reap thinks the pane that started the proxy always has
     work in flight, so it **is never reaped**.
   - `stop_for_upgrade` → `_agent_kids(pg)` (:3867) → `_agent_sweep` (:3914) SIGTERMs and then SIGKILLs
     LiteLLM's group. **The agent-upgrade restart still kills the shared proxy.** The same happens in
     `agent_cli.py:705,743`.
   - Parked takeover's strict "no unseen work" check (term_vt.py:3795) never comes back `[]`, so that
     pane can never be taken over.

   Repro: create a wrapper from the S6 template and launch it in a dedicated pty. `ps -o pid,ppid,pgid`
   shows litellm with `ppid = <claude pid>` and `pgid ≠ <claude pid>`, and
   `_claude_work_children(<claude pid>)` returns `[<litellm pid>]`. Expected `[]`.
   The planned test `test_template_proxy_survives_pane_group_kill` only checks pgid and survival of
   `Pty.kill`, so it passes while all three failures above are live.
2. **Fix direction.** The proxy has to leave Claude's process tree entirely: its own session or process
   group, **and** reparented to launchd (ppid ≠ Claude). Do not change `_claude_work_children` semantics.
   Its definition is right for real tool work.
3. **Way.** In the `models.py` wrapper template, replace the `set -m` block with a detached double fork,
   e.g. `( set -m; nohup env … "$LITELLM" … >"$LOG" 2>&1 & echo $! >"$PID" )`. The subshell exits, so
   LiteLLM is reparented to pid 1 in its own group. The same-dir readiness loop keeps reading `$PID`.
   If `set -m` misbehaves without a tty, make the plan's `python3 -c 'os.setsid(); os.fork() and os._exit(0); os.execvp(...)'`
   variant primary rather than the fallback. Use the LiteLLM tool venv's own python
   (`~/.local/share/uv/tools/litellm/bin/python`), which is guaranteed to exist when LiteLLM does.
   Apply the same shape to `recreate_wrapper`, which uses the same template.
4. **Test.** Extend `tests/test_models.py::TestCreate.test_template_proxy_survives_pane_group_kill` into
   `test_template_proxy_is_detached`. Use a real pty, a stub `litellm` sleeper, and a stub `claude` that
   sleeps. Assert (a) the stub proxy's ppid is not the stub Claude's pid, (b)
   `term_vt._claude_work_children(<stub claude pgid>) == []`, (c) it survives `Pty.kill()` **and**
   `_agent_sweep(_agent_kids(pg), shell_pid)`. It goes red against the plan's `set -m`-only template on
   (a) and (b).

### H2 — The sidecar is keyed by the launch id, so `/clear` (and forks) silently drop the mix
1. **Defect** (high, implementation/design). `record_session(sid, …)` is written once, for the
   `--session-id` uuid (plan §2.2, §3.2). Claude Code's `/clear`, and plan mode's "clear context and
   implement", start a **new session id inside the same process**. The repo already knows this:
   term_vt.py:1415-1417 says "a later `/clear` or a second `claude` in the same shell…". The fork
   backstop does the same thing (plan §3.5, gap (c)).

   Repro: launch a mix session, `/clear`, work, close the pane, then Resume the new session from the
   sidebar. `resume_argv_for(sid2)` returns None, so the plan falls back to `_launcher_for` →
   `gateway_of("claude-opus-5-5")` = anthropic → `["claude","--resume",sid2]`. Expected:
   `[/usr/bin/env, …, claude-mix, --resume, sid2]`.

   This is the exact bug the feature exists to close (design §1), and the user's plan → clear → implement
   workflow will hit it on almost every session.
2. **Fix direction.** Tie the mix record to the **pane/process** the tracker launched, not only to the
   first id. Any session id that pane is later seen running inherits the same `{wrapper, roles}`. Leave the
   non-sidecar path unchanged.
3. **Way.** Store `mix = {wrapper, roles}` on the `Pty` object at the `_open_pty` new/resume sites, next
   to `pt.spawned`/`pt.session`. In the periodic recorder that already reads each pane's live session id
   from `~/.claude/sessions/<pid>.json` (`upgrade_candidates(light=True)` → `remember_terminals` /
   `last_terms.json`), call `models.record_session(live_sid, …, parent=first_sid)` whenever
   `pt.mix and live_sid not in mix.json`. This also closes gap (c), because the fork's pid file names the
   fork id. It is one hook at a seam that already runs. The recorder stays off `_LOCK` for file I/O,
   following the existing pattern.
4. **Test.** `tests/test_models.py::TestResume.test_clear_successor_inherits_mix`. Open a fake mix pty,
   write a fake `sessions/<pid>.json` with `sessionId=sid2`, run the recorder once, and assert
   `term_gate.resume_argv(sid2)[:1] == ["/usr/bin/env"]` and that it contains the wrapper path.
   Red today: it returns `["claude","--resume",sid2]`.

### H3 — Back-to-back mix launches race claude-mix's proxy start and leave it permanently refusing
1. **Defect** (high, implementation; the race is in the user's wrapper, and the tracker's launch paths make
   it routine). In claude-mix:14-31, launcher A sees no listener, `nohup`s LiteLLM-A and writes `PID=A`.
   LiteLLM is still importing and not yet bound. Launcher B sees no listener either, starts LiteLLM-B and
   **overwrites `PID=B`**. B's LiteLLM loses the bind and exits. A's loop checks `kill -0 $(cat PID)`,
   which is the dead B, so A prints "proxy died" and exits 1. B's readiness curl succeeds against A's proxy
   and continues. Every later launch then finds the listener is A and the pid file names the dead B, so
   `owned()` fails: "port held by a process that is not this launcher's proxy; refusing" (:21). **No mix
   session can start until someone kills A by hand.**

   Triggers the plan adds or keeps:
   - Resume all (`agent_cli._agent_job_resume_all`, agent_cli.py:500-507, opens panes back to back).
   - The agent-upgrade restart of several panes, which also kills the proxy per H1/F3.
   - Two quick New-session clicks.
2. **Fix direction.** Never start two instances of one wrapper concurrently from the tracker, and make the
   tracker's own template start-safe. Do not edit the user's claude-mix silently.
3. **Way.**
   - (a) Template: wrap the start in a lock, `mkdir "$D/start.lock"` with a stale-owner check (pid inside,
     `kill -0`). Losers wait for readiness instead of starting a second proxy.
   - (b) Tracker: in `agent_cli._agent_job_resume_all` and the upgrade-restart loop, and in `_open_pty` for
     the same wrapper, serialize launches of one LiteLLM-kind wrapper. Before opening the next pane on that
     wrapper, wait until the previous pane's foreground is `claude` (`term_vt._foreground_is_claude`; the
     wrapper only `exec`s Claude after readiness) or a 90 s cap. Add a module-level per-wrapper
     `threading.Lock` in `models.py` that `launch_argv` callers hold until the fg flips.
   - (c) Config shows a one-line note on the discovered claude-mix, next to the F3 note.
4. **Test.**
   - `tests/test_models.py::TestLaunch.test_same_wrapper_launches_serialized`: patch `_foreground_is_claude`
     to flip after N polls, open two sidecar resumes on one wrapper through `resume_all`, and assert the
     second `spawn`/`_inject_argv` happens only after the flip. Red without the lock: both spawn
     immediately.
   - `TestCreate.test_template_single_proxy_under_concurrent_start`: run two template copies concurrently
     with a stub litellm that sleeps 2 s before binding, and assert exactly one stub started.

---

## MEDIUM

### M1 — Inherited role env silently overrides "wrapper default" and PLAIN
1. **Defect** (medium, security/correctness). `_fork_child` (term_vt.py:1775-1791) scrubs only `GIT_*` and
   `CLAUDE_CODE_CHILD_SESSION`. A tracker started from a mix session's Bash tool hands
   `ANTHROPIC_BASE_URL=http://127.0.0.1:4010`, `ANTHROPIC_CUSTOM_HEADERS` (the proxy master key),
   `ANTHROPIC_MODEL` and `ANTHROPIC_DEFAULT_*` to every pty. The usual case is the worktree's foreground
   `make serve`, which is how test servers run here. Folder-shell rc files can also export them.

   Repro: run the server with `ANTHROPIC_DEFAULT_SONNET_MODEL=or-high` in its env, and launch PLAIN or
   claude-mix with implementer left blank ("wrapper default"). The session gets `or-high`, and PLAIN still
   routes through the proxy. Expected: a blank role means the wrapper's own default, and PLAIN means
   Anthropic direct.
2. **Fix direction.** On picker and sidecar argv only, explicitly unset every ROLES var that wasn't picked.
   For PLAIN, also unset the routing vars. Today's no-picker path stays byte-identical.
3. **Way.**
   - `models.env_prefix(roles, plain=False)` returns `[ENV_BIN, "-u", VAR …for unpicked ROLES vars…, "VAR=id" …]`.
     With `plain=True` it adds `-u ANTHROPIC_BASE_URL -u ANTHROPIC_CUSTOM_HEADERS -u ANTHROPIC_AUTH_TOKEN`.
     macOS and GNU `env` both take `-u`.
   - The same prefix is used by `launch_argv` and `resume_argv_for`.
   - Amend the rule-6 paragraph's argv shape to `[/usr/bin/env, (-u <VAR>)…, <VAR>=<id>…, …]`.
4. **Test.** `TestCore.test_env_prefix_unsets_unpicked_role_vars` and
   `TestLaunch.test_plain_with_roles_unsets_base_url`. Red: the plan's `env_prefix` emits only `VAR=id`.

### M2 — Catalog provider and alias membership are inconsistent; at S4 no OR id is launchable on claude-mix
1. **Defect** (medium, correctness).
   - Plan §3.2 takes the provider from `gateway.gateway_of`, which says anthropic for any id without `/`
     (gateway.py:17-20). The yaml aliases `or-high/mid/low` would therefore be "anthropic", and if they
     reach the catalog, PLAIN accepts `or-high` and sends it to Anthropic.
   - §3.4 says "the catalog includes its yaml's upstream ids", i.e. `moonshotai/kimi-k3` from
     `model: anthropic/moonshotai/kimi-k3`. §3.2 `validate` requires an OR id on a LiteLLM wrapper to be in
     `entry.aliases` (the yaml `model_name`s: `or-high`…). Those two sets don't intersect, so at S4 **every
     OR pick on claude-mix is refused**. That contradicts §3.4's "the user's current claude-mix +
     or-high/mid/low is usable at S4".
2. **Fix direction.** A yaml-sourced id's provider comes from its route, not from its spelling. A wrapper's
   own `model_name`s are launchable on that wrapper. PLAIN accepts only real Claude ids.
3. **Way.** In `classify()`, parse each yaml entry into `(model_name, upstream, api_base host)`. Set
   `entry.aliases = [{name, provider: "openrouter" if host endswith openrouter.ai else "anthropic"}]`.
   `catalog()` lists upstream OR ids (for Sync), and the picker offers `entry.aliases` per wrapper.
   `validate` accepts an id on a LiteLLM wrapper if it is in that wrapper's aliases (any provider) or is a
   `claude-*` id. PLAIN accepts only `^claude-` ids from `ANTHROPIC_MODELS ∪ user ids`.
4. **Test.**
   - `TestDiscover.test_alias_provider_from_api_base` (`or-high` → openrouter).
   - `TestLaunch.test_plain_rejects_yaml_alias`.
   - `TestLaunch.test_existing_alias_launchable_before_sync` (claude-mix fixture, implementer=`or-high` →
     200).

   Red with the plan's `gateway_of` provider and the upstream-only catalog.

### M3 — S7 "rewrite fixed wrapper" is unnecessary for the only fixed wrapper, and it edits a plugin-owned file
1. **Defect** (medium, design/scope). `claude-or` already takes per-run model overrides. lib.sh:6-28 loads
   the env file "but let values already set in the caller's environment win" for `OR_MODEL_HIGH/MID/LOW/SUBAGENT`,
   `OR_START_MODEL` and `OR_AUTO_MODE_MODEL`, and the plugin SKILL.md documents `OR_MODEL_HIGH=… claude-or`.
   The file is also **plugin-installed** (plugin `install.sh:17`: `install -m 755 "$HERE/claude-or" "$BIN_DIR/claude-or"`),
   so a plugin update or re-install overwrites the rewrite. After that, sidecar resumes would pass
   `ANTHROPIC_DEFAULT_*` to a hard-set file and be silently ignored.

   S7 is the plan's largest write surface: regex rewrite, timestamped backups, `rewritten` state and a
   rule-6 clause (c). It buys nothing the env already gives.
2. **Fix direction.** Make wrappers that source lib.sh pickable through their own knobs. Write nothing.
   Defer the generic rewrite as a logged gap. **This literally deviates from §11a ("ask if the user wants to
   rewrite the hardset"), so it needs the user's OK.** It does deliver what that answer asked for ("something
   which can be extended or picked").
3. **Way.**
   - `classify()` gains `kind="or-lib"` when the text sources `openrouter-poc/lib.sh` and uses `OR_M_*`.
   - A per-kind role→env table: main→`OR_START_MODEL`, opus→`OR_MODEL_HIGH`, implementer→`OR_MODEL_MID`
     (+`OR_MODEL_SUBAGENT`, which fixes Q6), cheap→`OR_MODEL_LOW`, reviewer→`ANTHROPIC_DEFAULT_FABLE_MODEL`
     (absent in claude-or, so it passes through). Providers: openrouter only.
   - `env_prefix` takes the entry's table. ROLES stays the server-fixed role list, and the env names still
     come only from fixed tables.
   - Drop `rewrite_fixed`, `mix.json.rewritten`, rule-6 clause (c) and the S7 tests.
4. **Test.** `TestDiscover.test_claude_or_is_pickable_via_or_vars` (fixture = real claude-or text plus a lib.sh
   stub) and `TestLaunch.test_claude_or_argv_uses_or_model_vars_no_file_written` (mtime of the fixture
   unchanged). Red: the plan classifies it as `fixed` with roles read-only.

### M4 — Resume command strings that bypass the seam
1. **Defect** (medium, implementation). Two places build the daemon-hosted session command as a literal
   `"claude --resume " + id`: term_vt.py:4566 (upgrade candidates) and agent_cli.py:356 (Agents panel). For
   a mix session parked in Claude's daemon, the command the user is told to run is plain `claude`, which
   drops the mix. In addition, conventions rule 6's agent_cli paragraph promises the restart runs
   `claude --resume <id>`. With the sidecar it becomes `/usr/bin/env … <wrapper> --resume <id>`, and the
   plan's new paragraph doesn't list agent_cli or resume-all (term_vt.py:4554, 4759) as callers.
2. **Fix direction.** Every resume string or argv comes from `term_gate.resume_argv` / `registry.resume_cmd`.
   The paragraphs must name every runner.
3. **Way.** At term_vt.py:4566 and agent_cli.py:356, replace the second element with
   `registry.resume_cmd(id, model) or "claude --resume " + id`. Extend the plan's §4 paragraph to cover
   `agent_cli` (upgrade restart, resume-all), and amend the agent_cli paragraph's "as `claude --resume <id>`"
   to "as `term_gate.resume_argv(<id>)`".
4. **Test.** `TestResume.test_daemon_row_command_uses_sidecar` (agent_cli `agent_status` row for a sidecar
   session with `host=="daemon"`). Red: the command reads `claude --resume <id>`.

### M5 — `dist/tracker.py` bundle breaks if registry.py references `models.`
1. **Defect** (medium, implementation). bundle.py flattens registry.py into one namespace (ORDER, :11-16)
   and strips only the `config.` and `tunnel.` prefixes (:45-50). The plan's
   `registry.resume_cmd → models.resume_argv_for` and `parse_any → models.session_mix` would raise
   `NameError: models` in the bundle. `models.ModelError(gateway.GatewayError)` would too, because
   `gateway.` isn't stripped. The plan's "templates are string constants, so make bundle keeps working" never
   addresses ORDER. The terminal tier (term_gate/term_vt) is deliberately not bundled (bundle.py:70-85).
2. **Fix direction.** Treat models.py as terminal tier, so it is not bundled. Registry degrades gracefully
   when it is absent.
3. **Way.** In registry.py, use a lazy `try: from . import models … except Exception: models = None`
   inside `resume_cmd`/`parse_any`, mirroring the term_gate pattern bundle.py:70-85 already rewrites, and
   add the matching bundle.py rewrite (or an `ImportError` guard). Leave ORDER unchanged.
4. **Test.** `tests/test_page_bundle.py::test_bundle_resume_cmd_and_meta_without_models`: build the bundle,
   exec it, call `resume_cmd("x", "claude-opus-5-5")` and `parse_any` on a fixture, and assert no
   NameError. Red with the plan's direct reference.

### M6 — Discovery scan runs synchronously on the request thread
1. **Defect** (medium, implementation/perf). §3.2 `discover()` walks every PATH dir (up to 4000 files,
   reading up to 64 KiB each) inside `GET /api/models` and inside `validate()` on every launch after the
   60 s TTL expires. `?refresh=1` forces it. `/opt/homebrew/bin` alone holds hundreds of entries. A launch
   that lands on a cold cache pays the whole scan before spawn.
2. **Fix direction.** Do the scan off-thread. Launch validates against the last scan plus an exact re-check
   of the one chosen path.
3. **Way.** Run `discover()` in a background refresher thread, like accounts.py's pattern; the route
   returns the cached result plus `scanning: true`. `validate(wrapper)` = `wrapper in cache` **and** a
   re-`classify()` of that single file (stat, size cap, signature). `stat` before `open`, and skip anything
   over `WRAPPER_MAX_BYTES` without reading it.
4. **Test.** `TestDiscover.test_validate_rechecks_only_chosen_path` (patch `os.scandir` to count calls; one
   launch after TTL expiry performs 0 dir scans). Red: the plan rescans.

### M7 — "Missing wrapper on resume" deviates from signed decision #7
1. **Defect** (medium, contract). §7a #7: "if claude-mix is missing, reinstall per #6 first." Plan §2.3
   instead refuses. For the user's **discovered** claude-mix, it refuses permanently ("not created by the
   tracker"), so a deleted `~/.local/bin/claude-mix` strands every recorded session.
2. **Fix direction.** Keep "no writes on the resume path", which is right. Offer a one-click
   Recreate-from-template at the recorded path for discovered wrappers too, under the same local confirm as
   create. Put this to the user as an explicit deviation.
3. **Way.** `recreate_wrapper(path)` accepts `path ∈ mix.json.created` **or** a path recorded in any
   `mix.json.sessions[*].wrapper` whose basename matches `NAME_RE` and does not exist. The resume error
   carries `recreate: path` so the SPA can show the button.
4. **Test.** `TestCreate.test_recreate_allowed_for_recorded_discovered_path`. Red: the plan returns 400
   "not created by the tracker".

### M8 — The catalog is presented as a trust boundary, but it isn't
1. **Defect** (medium, security/design). Design §4 and plan §4 call catalog membership the trust boundary.
   But `MIX_MODELS` is an ordinary `EDITABLE` key. `POST /api/config` gates only `SECRET_EDITABLE` to
   local callers (server.py:803-820), so any non-read-only authenticated caller, including a tunnel
   visitor, can add any id to the catalog. The real protections are `ID_RE` (argv/yaml safety) and the
   OpenRouter workspace guardrail (litellm.yaml comment: "ZDR + US-only are enforced by the team OpenRouter
   workspace guardrail"). This matters because the rule-6 paragraph is the security record.
2. **Fix direction.** No code change to the gate, since terminals already give such a caller a shell.
   Correct the paragraphs so they don't overclaim, and make sure `MIX_WRAPPER` (also EDITABLE) can only
   **select** among scanned entries and never adds a path to the scan.
3. **Way.** Edit the plan's §4 wording: "each `<id>` must match `ID_RE`; catalog membership is a UI
   constraint, not an allowlist; org policy is enforced by the OpenRouter workspace". In `discover()`, drop
   "+ MIX_WRAPPER" as a scan source, and make `role_defaults`/the default wrapper fall back to "" when it
   isn't in the scan.
4. **Test.** `TestDiscover.test_mix_wrapper_config_does_not_add_unsigned_path` (set `MIX_WRAPPER=/bin/sh`;
   it is not in `discover()`, and launch → 400). Red: the plan lists it.

---

## LOW

### L1 — `/usr/bin/env` misreads a wrapper path that contains `=`
- **Defect.** env treats any leading operand with `=` as an assignment, so a scanned
  `/opt/x/claude-a=b` makes env run `--session-id` as the utility.
- **Fix.** Reject such paths.
- **Way.** In `discover()`/`classify()`, skip paths containing `=` or whitespace.
- **Test.** `TestDiscover.test_path_with_equals_skipped`. Red: it is listed today.

### L2 — `create_wrapper` symlink/TOCTOU
- **Defect.** An exists-check followed by a write follows a planted dangling symlink at
  `~/.local/bin/<name>`.
- **Fix.** Create exclusively, without following symlinks.
- **Way.** Write the bin file with `os.open(p, O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW, 0o755)`. Create the
  config dir with `os.mkdir(d, 0o700)` (not `makedirs(exist_ok=True)`), then open the files with the same
  flags at 0o600.
- **Test.** `TestCreate.test_refuses_dangling_symlink`. Red: the plan writes through it.

### L3 — Alias block can duplicate a `model_name` outside the fence
- **Defect.** LiteLLM treats a duplicate `model_name` as a load-balanced group, so requests would route
  randomly between the two deployments.
- **Fix.** Skip any id already present outside the fence.
- **Way.** In `sync_aliases`, filter on the parsed non-fence names.
- **Test.** `TestAliases.test_skips_ids_defined_outside_fence`.

### L4 — `_clean_env` is over-broad
- **Defect.** The KEY/TOKEN/SECRET/PASSWORD/AUTH substring filter strips `UV_KEYRING_PROVIDER`,
  `UV_INDEX_*_PASSWORD` and `SSH_AUTH_SOCK`, so private-index installs fail.
- **Fix.** Use an explicit denylist instead: `OPENROUTER_API_KEY`, `ANTHROPIC_*`, `*_API_KEY`,
  `GH_TOKEN`/`GITHUB_TOKEN`, `TRACKER_AUTH`. Keep `UV_*`.
- **Test.** Add a case to `TestCreate.test_litellm_missing_returns_409_then_installs_with_fixed_argv`:
  `UV_KEYRING_PROVIDER` is kept and `OPENROUTER_API_KEY` is dropped.

### L5 — Unverified: Anthropic ids that aren't explicit `model_name`s
- **Defect.** The yaml has no explicit route for `claude-fable-5-2`, so it depends on LiteLLM matching it
  to the `anthropic/*` wildcard. A request for `claude-fable-5-2` isn't literally `anthropic/…`.
- **Fix.** No code change. Add a role on `claude-fable-5-2` to live proof §3.8 step 3. If it fails, the
  template and Sync add explicit `claude-*` entries.

### L6 — Live-proof step 3 can leak the master key
- **Defect.** `ps -Eww` prints `ANTHROPIC_CUSTOM_HEADERS=x-litellm-api-key: Bearer sk-…` (claude-mix:40).
- **Fix.** Print names only:
  `ps -Eww -o command= -p <pid> | tr ' ' '\n' | sed -n 's/^\([A-Z_][A-Z0-9_]*\)=.*/\1/p' | sort -u`.

### L7 — List/detail parity
- **Defect.** The plan adds `meta.mix` to the detail only. The list chip (app.js:1438) never shows "via
  claude-mix" (tracker-gap Step 3).
- **Fix.** Either add `mix_name` to the list dict in `all_sessions()`, one `mix.json` read per list call,
  or document it as detail-only.

### L8 — Sidecar pruning by count silently reverts old sessions to plain `claude`
- **Defect.** Keeping the "newest 2000 by `at`" drops older sessions, which then resume on plain `claude`.
- **Fix.** Prune entries whose transcript no longer exists (`_claude.find_session`) instead.
- **Test.** `TestCore.test_prune_keeps_live_transcripts`.

### L9 — The sidecar is written before the 429 checks
- **Defect.** `launch_argv` runs before the `MAX_TERMS` 429 checks (term_vt.py:3420/3435/3590), so a
  refused launch leaves an orphan record.
- **Fix.** Either record after spawn succeeds, or accept the orphans (harmless) and prune per L8.

### L10 — The free-port bind probe opens a socket
- **Defect.** It is a socket operation, and the rule-6 text says "opens no socket".
- **Fix.** Either name it in clause (a), or drop the probe and rely on the wrapper's own port-held refusal
  plus the claimed-ports set.

### L11 — Startup notes name `env` instead of the wrapper
- **Defect.** term_vt.py:4159 and :4180 build the note from `os.path.basename(argv[0])`, so it reads "env
  starts at the prompt".
- **Fix.** Use the plan's `_cmd_argv0`.
- **Test.** Add an assertion to `test_term_vt.test_title_and_gateway_skip_env_prefix`.

### L12 — `live_count(path)` substring match
- **Defect.** "cmd contains path" counts `…/claude-mix2` panes as `…/claude-mix` panes.
- **Fix.** Match the exact argv token after the env prefix, using `_cmd_argv0`.
- **Test.** `TestDiscover.test_live_count_exact`.

### L13 — Sidecar trust
- **Defect.** On resume, the `mix.json` wrapper path is exec'd after only an exists + X_OK check. The file
  is same-user, app-owned and lives in the package dir, so anyone who can edit it can edit the code too.
- **Fix.** Low value. Re-run `classify()` on the recorded path at resume (the signature must still match),
  which is cheap, and refuse otherwise.
- **Test.** `TestResume.test_recorded_path_must_still_be_a_wrapper`.

### L14 — `uv tool install` supply chain and the proxy on loopback
- **Fix.** No change. It is version-pinned but not hash-pinned, and runs only after a confirm. LiteLLM on
  127.0.0.1 is guarded by the 0600 master key, as today.
- Document both in the PR. Show the exact argv in the notice text.

---

## The correct way

**Keep from the plan:**
- The fixed ROLES table and the env-in-argv prefix (F1 is right).
- One sidecar read inside `term_gate.resume_argv` and `registry.resume_cmd`.
- `ModelError ⊂ GatewayError`, so existing catches map to 400.
- Launch never writes the yaml. Alias sync is an explicit, fenced, atomic write.
- Wrapper creation only on a local confirm. LiteLLM install only after a notice.
- S3 before S4.

**Change:**
1. **A mix record follows the pane, not just the first id (H2).** `Pty.mix` is set at launch and resume.
   The existing session-id recorder copies it to every id the pane runs (after `/clear`, after a fork).
   Without this, the headline bug returns on the first `/clear`.
2. **Detach the proxy properly in the template (H1):** double fork or setsid so that ppid≠Claude and
   pgid≠pane, plus a start lock (H3a). Serialize launches of one LiteLLM-kind wrapper in the tracker (H3b).
   This protects the user's own claude-mix too, without editing it.
3. **The env prefix also unsets unpicked role vars, and the routing vars for PLAIN (M1).**
4. **Per-wrapper alias sets with a route-derived provider (M2).** The picker offers what each wrapper can
   actually serve.
5. **Per-kind role→env tables.** claude-or is pickable through its existing `OR_MODEL_*` knobs (M3).
6. **Scan in the background. Launch re-checks only the chosen path (M6).**

**Cut or defer:**
- S7 rewrite, its backups, `mix.json.rewritten` and rule-6 clause (c). Log a gap for unknown hard-set
  wrappers (needs the user's OK).
- `MIX_WRAPPER` as a scan source (M8).
- Merge `recreate` into `create` (same template; the path comes from the record).

The result is one new module plus edits at existing seams, about 30 % less write surface, and the
riskiest paths (proxy lifetime, `/clear`, concurrent start) are covered by tests that go red.

---

## Clean fix list (ordered by the plan's slices)

1. **S1 core**
   - `env_prefix(roles, table, plain)` emits `-u` for unpicked ROLES vars, and for PLAIN also the routing
     vars (M1).
   - Per-kind role→env tables: `mix` uses `ANTHROPIC_*`, `or-lib` uses `OR_*` (M3).
   - Sidecar prune by transcript existence (L8).
   - `record_session(..., parent=)` (H2).
   - Tests: `test_env_prefix_unsets_unpicked_role_vars`, `test_prune_keeps_live_transcripts`.
2. **S2 discover/classify**
   - Background scan, with an exact re-check of the chosen path at launch (M6).
   - Yaml parsed into per-wrapper aliases with an api_base-derived provider (M2).
   - `kind="or-lib"` for lib.sh-sourcing wrappers (M3).
   - Reject paths with `=` or whitespace (L1). Drop `MIX_WRAPPER` as a scan source (M8).
   - Exact-token `live_count` (L12).
   - Tests: `test_alias_provider_from_api_base`, `test_claude_or_is_pickable_via_or_vars`,
     `test_path_with_equals_skipped`, `test_mix_wrapper_config_does_not_add_unsigned_path`,
     `test_validate_rechecks_only_chosen_path`, `test_live_count_exact`.
3. **S3 resume seam**
   - Registry imports models lazily, so the bundle stays safe (M5).
   - Daemon-row commands at term_vt.py:4566 and agent_cli.py:356 go through `resume_cmd` (M4).
   - Re-classify the recorded path at resume (L13).
   - The `Pty.mix` propagation hook in the session-id recorder (H2).
   - Tests: `test_clear_successor_inherits_mix`, `test_daemon_row_command_uses_sidecar`,
     `test_bundle_resume_cmd_and_meta_without_models`, `test_recorded_path_must_still_be_a_wrapper`.
4. **S4 launch**
   - Validate against per-wrapper aliases; PLAIN takes `claude-*` ids only (M2).
   - Record the sidecar after spawn succeeds (L9).
   - Per-wrapper launch serialization, also used by resume-all and the upgrade restart (H3b).
   - Startup notes use `_cmd_argv0` (L11).
   - Tests: `test_plain_rejects_yaml_alias`, `test_existing_alias_launchable_before_sync`,
     `test_plain_with_roles_unsets_base_url`, `test_same_wrapper_launches_serialized`,
     `test_claude_or_argv_uses_or_model_vars_no_file_written`.
5. **S5 alias sync**
   - Skip ids already defined outside the fence (L3).
   - Hold a lock file around the read-modify-replace.
   - Test: `test_skips_ids_defined_outside_fence`.
6. **S6 create/recreate/install**
   - The template detaches the proxy by double fork or setsid (H1) and has a start lock (H3a).
   - Exclusive, no-follow creates (L2).
   - Recreate also covers recorded discovered paths (M7, after user OK).
   - Explicit env denylist (L4).
   - Name the bind probe in the rule-6 text, or drop it (L10).
   - Tests: `test_template_proxy_is_detached`, `test_template_single_proxy_under_concurrent_start`,
     `test_refuses_dangling_symlink`, `test_recreate_allowed_for_recorded_discovered_path`, plus the
     env-denylist case.
7. **S7** — **cut** (M3; it needs the user's OK because it deviates from §11a). Log "rewrite unknown
   hard-set wrappers" as gap (e).
8. **S8 SPA**
   - Picker shows per-wrapper aliases (M2).
   - Notes for the F3 and H3 limits on discovered claude-mix.
   - Either a list-row `mix_name` or detail-only documented (L7).
9. **S9 proof**
   - Add a `claude-fable-5-2` role to the live proof (L5).
   - Use the names-only `ps` command (L6).
   - Rule-6 paragraphs amended (M1 argv shape with `-u`, M4 agent_cli runners, M8 wording, L10). Clause (c)
     removed. L14 documented in the PR.
10. **S10** — unchanged, plus gap (e) from item 7.

---

## Reconciliation (main thread, 2026-12-02) — verdict per finding

Judged on the critic's cited file:line evidence; highs and M8 read in full, lows accepted from their headings
(not individually re-verified — the post-implementation opus review re-checks them).

| Finding | Verdict | Note |
|---|---|---|
| H1 proxy becomes Claude's tool work | **Confirmed** — fix accepted (setsid/double-fork detach in template) | **Overstated claim:** the template fix does *not* protect the user's own claude-mix (it still `nohup`s in the pane group). Keep the plan's Config warning + "create managed copy" offer for it. |
| H2 sidecar keyed by launch id; `/clear`/fork drop the mix | **Confirmed — headline** | Accept: `Pty.mix` set at launch/resume; existing session-id recorder copies it to every id the pane runs. |
| H3 concurrent proxy-start race | **Confirmed** | Accept template start lock. Tracker side kept minimal: one per-wrapper lock held only around spawn → port-ready (bounded wait), not a queue. |
| M1 inherited role env overrides picks | **Confirmed** | Accept: prefix uses `env -u` for unpicked role vars and routing vars on PLAIN. |
| M2 catalog/alias mismatch per wrapper | **Confirmed; fix simplified** | Picker offers, per chosen wrapper, the ids that wrapper's yaml can serve (+ alias-sync button). No separate "route-derived provider" model. |
| M3 cut S7 (rewrite claude-or) | **Confirmed — needs user OK** | claude-or already takes per-run `OR_MODEL_*`/`OR_START_MODEL` (lib.sh:6-28) → it becomes pickable *without* a rewrite, which meets the intent of §11a. Plugin reinstall would wipe a rewrite anyway. |
| M4 resume strings bypass seam | Confirmed | Accept. |
| M5 bundle breaks on `models.` ref | Confirmed | Accept. |
| M6 sync scan on request thread | Confirmed | Accept: background scan, launch re-checks only the chosen path. |
| M7 missing wrapper on resume ≠ decision #7 | **Confirmed — needs user OK** | Proposed: tracker-created → recreate from template; user's own missing claude-mix → offer (confirm) to create a tracker-managed wrapper at that name. |
| M8 catalog isn't a trust boundary | **Confirmed (security record)** | Accept: rule-6 wording = `ID_RE` + OpenRouter workspace guardrail; `MIX_WRAPPER` selects only among scanned entries. |
| L1–L14 | Accepted, folded into slices | L8: prefer no count-pruning at all (YAGNI) over pruning that silently reverts sessions. |

**Missed by both (add to plan):**
1. **Where a tracker-created wrapper gets its OpenRouter key.** Rule 6 says the tracker's `OPENROUTER_API_KEY`
   "never enters os.environ, the launchd plist, a terminal's environment". So a created wrapper / LiteLLM must
   read the key from the openrouter-poc's own config (as claude-mix/claude-or do today), never from tracker
   `config.json` — and the template + rule-6 text must say so. Test: created wrapper text and launch argv contain
   no key and no reference to tracker config.json.
2. **Provider scope.** The picker is Claude-only (Auggie has no role-slot env). State it in the plan per
   conventions rule 4, so it is a decision, not an omission.
