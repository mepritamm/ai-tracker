# Tracker model picker: adversarial review of the implementation (S1–S6, S8)

Reviewer: opus, one pass, read-only (2026-12-02). Commits: fb60074 S1, 1b7ac48 S2, 71808f6 S3, 6c84cab S4, ba753c7 S5,
b4cb9ee S6, b2387df S8. Reviewed against `tracker-gap` (seam, every provider/gateway/resume path, red tests), the plan's
AMENDMENTS, the critique's Reconciliation, the progress claims and the four new rule-6 paragraphs (conventions.md:27-30).

Method: grep and sed ranges over `aitracker/models.py` (read in full), the per-commit diffs of `term_vt.py`,
`term_gate.py`, `registry.py`, `agent_cli.py`, `server.py`, `web/ext_models.js`, `ext_launch.js`, `ext_vt.js`,
`ext_cr_dialogs.js` and `app.js`, the real `~/.local/bin/claude-mix`, `~/.local/bin/claude-or` and
`~/.config/openrouter-poc/lib.sh` (names and env lines only, no key values), and `~/.config/claude-mix/litellm.yaml`
(model lines only).
Gate: `tests.test_models`, `tests.test_models_write` and `tests.test_models_ui` ran **91 OK**.
Red proofs were done with in-memory monkeypatches only; no file was edited.
- **H2:** `term_vt._propagate_mix` set to a no-op → `test_clear_successor_inherits_mix` goes RED (TypeError: the record is None).
- **M1:** `env_prefix` with its `-u` pairs stripped → `test_env_prefix_unsets_unpicked_role_vars` goes RED.
- **S3 seam:** `models.resume_argv_for` set to return None → `TestResume` goes RED (6 FAIL, 2 ERROR).

Probe: `Gate.handoff()` with no listener held the lock for the whole cap (2.6 s with `GATE_CAP=2`, so 90 s in
production). Probe: macOS `/usr/bin/env -u VAR -u UNSET_VAR A=1` behaves as the argv shape assumes. Bash is 3.2.57.

Counts: **0 High, 3 Medium, 7 Low.**

---

## Medium

### M-1 — An opened but untouched picker launches "as today", while it shows the configured default wrapper and roles
1. **Defect (Medium).** `aitracker/web/ext_models.js` `mount().get()` (the `if (!det.open || !touched || …) return null` line).
   - `build()` preselects `defaults.wrapper` (MIX_WRAPPER) and `fillRoles(true)` prefills MIX_ROLES.
   - `get()` returns null unless the user changed a select.
   - Repro: set Config → Models → Default wrapper = claude-mix and Role defaults implementer=or-high. Open New Claude session → Models. The section shows "claude-mix", with implementer "or-high". Press a folder. Actual: the body has no `wrapper`/`roles`, and the session launches on the gateway's plain launcher. Expected: it launches what the dialog shows, claude-mix with implementer=or-high.
   - Net effect: MIX_WRAPPER and MIX_ROLES never take effect unless the user also edits the form.
   - The plan (§3.3) defines MIX_WRAPPER as the "Default launcher in the picker".
2. **Fix direction.** When the section is open and loaded, launch exactly what is displayed. Must NOT change:
   - collapsed ⇒ null (plain launches byte-identical);
   - wrapper select = "default (as today)" ⇒ null;
   - no client-side policy.
3. **Way.** In `get()`, drop the `!touched` term: `if (!det.open || !data || data.error || !wsel.value) return null;`. Then delete the now-unused `touched` variable and its two listeners. No server change: `launch_argv`/`validate` already check the prefilled values, which come from the server's `servable`.
4. **Test.** Add `tests/test_models_ui.py::test_open_untouched_picker_sends_displayed_default`.
   - Run `ext_models.js` under `node` with a ~40-line DOM stub. It needs `createElement` returning objects with `appendChild`/`addEventListener`/`querySelector`/`value`/`open`, and a `fetch` stub returning a body whose `defaults.wrapper` is set.
   - Call `mount(host)`, set `det.open = true`, fire `toggle`, and assert `get()` returns `{wrapper, roles}`. Also assert that with `open = false` it returns null.
   - RED before the fix: `get()` is null.

### M-2 — Two resume-command sites still fall back to plain `claude --resume` for a picker session whose wrapper is unusable
1. **Defect (Medium; it breaks the rule-6 promise and A2/M7).**
   - The sites: `aitracker/agent_cli.py:356` (`resume_cmd(e["id"], e.get("model")) or "claude --resume " + e["id"]`) and `aitracker/term_vt.py:2073` (`_daemon_commands`, the same `or` fallback).
   - `registry.resume_cmd` returns None when `models.resume_argv_for` raises: missing wrapper, wrapper no longer recognised, or corrupt record.
   - Repro: `models.record_session("S", "/Users/x/.local/bin/claude-gone", {"implementer": "or-high"})`, then `term_vt._daemon_commands("abcd", "S")`. Actual: `[..., "claude --resume S"]`. Expected: no plain resume command, or the reason the session cannot be resumed.
   - The rule-6 launch paragraph says "a missing one is refused, never replaced by plain `claude`". These are the copy-to-run commands shown for daemon and outside-tracker sessions.
2. **Fix direction.** When the session HAS a picker record but its resume is unusable, show no resume command. Must NOT change:
   - the plain fallback for sessions with no picker record;
   - the existing OpenRouter-launcher-missing behaviour (that is pre-existing, not this change).
3. **Way.**
   - Add one helper in `registry.py` next to `resume_cmd`: `def resume_cmd_or_plain(sid, model)`. It returns `resume_cmd(sid, model)`, else `""` when `_models()` is not None and `_models().mix_record(sid)` is not None, else `"claude --resume " + sid`.
   - Use it at both sites, and drop the empty entry from the `command` list.
   - Bundle-safe: `_models()` already returns None in `dist/tracker.py`.
4. **Test.** Add `tests/test_models.py::TestResume::test_daemon_and_agent_commands_never_plain_for_missing_wrapper`.
   - Record S with a missing wrapper, then assert no element of `term_vt._daemon_commands("abcd", S)` contains `claude --resume`.
   - Assert a plain unrecorded S2 still yields `claude --resume S2`.
   - RED before the fix.

### M-3 — The proxy-start gate holds the whole 90 s cap after a launch that never spawned
1. **Defect (Medium).** `aitracker/term_vt.py` `open_pty` `finally: for g in gates: g.handoff()`, together with `models.Gate._wait`. Its loop is `while time.time() < end and not (self._port and _port_ready(self._port))`.
   - The gate is taken before the 429 check, the folder-shell busy/deferred paths and `_spawn_dedicated`. A refused launch therefore still hands off and polls the port, which never opens, for `GATE_CAP`. Refusals include: 429 too many terminals, spawn 500, a deferred start that never typed, and the shell not taking the line.
   - Repro, with the wrapper's proxy down:
     1. A `POST /api/term/pty` `{mode:new, wrapper:<claude-mix>}` is refused with 429.
     2. Close a pane and retry. The second request blocks inside `spawn_gate` for about 90 s before it does anything.
   - The probe above shows the hold is the full cap.
   - The upgrade restart and resume-all call `open_pty` sequentially, so N sessions of one broken wrapper cost N×90 s.
   - `test_gate_released_on_every_open_pty_exit` misses this: it mocks `spawn_gate`, and the `_Launch` setUp patches `_port_ready=True`.
2. **Fix direction.** Release the gate at once when nothing was spawned or typed. Keep "hold until port-ready, at most 90 s" only for a launch that actually started the wrapper. Must NOT change:
   - the 90 s cap;
   - the fact that every exit releases;
   - that `_wait` never runs under `_LOCK`.
3. **Way.**
   - Add `self.launched = False` to `Gate.__init__`.
   - In `_open_pty`, set `g.launched = True` for every gate in `gates` at the four success points:
     - after `_inject_argv` ok;
     - after `fp.deferred.start()` (treat a deferred start as launched);
     - in `_spawn_dedicated` after `spawn()` returns (pass `gates` or return a flag);
     - when `_swap_in` returns a reply.
   - In `open_pty`'s `finally`: `g.handoff() if getattr(g, "launched", False) else g.release()`.
4. **Test.** Add `tests/test_models.py::TestLaunch::test_gate_released_at_once_when_launch_refused`.
   - Patch `_port_ready` to return False and `config.MAX_TERMS` to 0 so the request gets a 429.
   - After the call, assert `models._GATES[self.mix_path].acquire(blocking=False)` is True.
   - RED before the fix: `_wait` holds the lock.

---

## Low

### L-1 — Rule 6 and the template comment say "own session"; the code gives the proxy its own process group
1. **Defect (Low, doc overclaim).**
   - Overclaim sites: conventions.md:30 ("starts its LiteLLM proxy detached (own session, parent launchd)") and `models.py` ~697 ("started in its own session"). The plan amendment said setsid/double-fork.
   - What the code does: `( set -m; nohup … & echo $! > PID )`. On bash 3.2 this gives the proxy its own **process group**, re-parented to launchd. It stays in the pane's session and keeps the pane as its controlling tty.
   - The behaviour is sufficient: `test_template_proxy_is_detached` proves it survives `killpg` of the pane and is not counted by `_claude_work_children`. So the defect is the text only.
2. **Fix direction.** Correct the wording. Keep `set -m`: macOS ships no `setsid(1)`, and adding a python/perl shim would widen the template.
3. **Way.** In conventions.md:30 and the models.py comment, replace "own session" with "own process group (bash `set -m` in a subshell that exits; parent launchd; `nohup`)".
4. **Test.** None needed. `test_template_proxy_is_detached` already pins the behaviour. (No change, documentation only.)

### L-2 — The recreate confirm token is called "one-shot" but can be replayed until it expires
1. **Defect (Low, overclaim).** `models._token_ok` (~848) checks only the HMAC and the expiry. conventions.md:30 says "a one-shot HMAC token".
   - Repro:
     1. `recreate_wrapper(p, True, tok)` succeeds.
     2. Delete `p` again.
     3. The same `tok` within 10 min succeeds again without a new confirm.
   - In practice this is harmless: recreate refuses while the path exists.
2. **Fix direction.** Make it one-shot. Must NOT change: the HMAC, the path binding or the 10-minute TTL.
3. **Way.**
   - Add `_USED = set()` guarded by `_JOB_LOCK`, or a new small lock.
   - In `recreate_wrapper`, after `_token_ok` passes: `if token in _USED: raise ModelError("the confirmation was already used; ask again")`, then `_USED.add(token)`.
   - Optionally prune entries whose expiry has passed.
4. **Test.** Add `tests/test_models_write.py::test_recreate_token_is_one_shot`: recreate with the token, `os.unlink(path)`, then recreate with the same token raises ModelError. RED before the fix.

### L-3 — "Install LiteLLM" skips the server's notice that names the exact command
1. **Defect (Low, rule-6 overclaim).**
   - In `ext_models.js` `actions()`, the LiteLLM row shows its own generic `confirm("Install LiteLLM? This runs \`uv tool install\` …")`. It then posts `{action:"install_litellm", confirm_litellm:true}` immediately.
   - The server's `NeedsConfirm` text, which names `uv tool install litellm[proxy]==1.110.2`, is never shown.
   - conventions.md:30(c) says "after the user confirmed a notice naming the exact command".
2. **Fix direction.** Let the server's 409 notice drive the confirm, as Create already does. Must NOT change: the server gate.
3. **Way.** Replace the onClick body with `run(b, s, { action: "install_litellm" })`. `run()` already turns a 409 `needs` into `confirm(j.notice)` and a retry with `confirm_litellm: true`.
4. **Test.** Add a source assertion in `tests/test_models_ui.py::test_install_uses_server_notice`: `ext_models.js` contains no `install_litellm", confirm_litellm: true` literal. RED before the fix.

### L-4 — On first run, the template's `umask 077` stays in force for the Claude session
1. **Defect (Low).**
   - In `WRAPPER_TEMPLATE`, `[ -f "$D/master.key" ] || { umask 077; printf … >"$D/master.key"; }` runs in the current shell. It is copied from claude-mix, which has the same bug.
   - On the first launch of a created wrapper, `exec … claude` inherits umask 077. Every file Claude's tools create in that session (Write, git, builds) is then 0600 or 0700.
2. **Fix direction.** Scope the umask to the key write. Must NOT change: `master.key` stays 0600.
3. **Way.** Write the line as `[ -f "$D/master.key" ] || ( umask 077; printf 'sk-%s' "$(openssl rand -hex 24)" >"$D/master.key" )`.
4. **Test.** Add `tests/test_models_write.py::TestTemplateRuntime::test_first_run_keeps_caller_umask`.
   - Make the stub claude write `$(umask)` to a file.
   - Remove `master.key` before the run, and assert the value equals the runner's umask (`0022`). Also assert `master.key` is mode 0600.
   - RED before the fix.

### L-5 — H2 leftovers: a `/clear` successor is recorded only on the 60 s tick, and a daemon target inherits the pane's mix
1. **Defect (Low).**
   - **Timing.** `_propagate_mix` runs only inside `remember_terminals`. `_pane_fingerprint` ignores session ids, so a `/clear` is picked up at the next forced recompute, `REMEMBER_FULL_EVERY` = 60 s later.
     - Repro: `/clear`, then exit or close the pane within 60 s. The successor id never gets a record, and resuming it later silently uses plain claude.
   - **Daemon rows.** Rows use `target = bg or sid`, so a mix pane showing a daemon-hosted session (`_background_target`) copies its wrapper and roles onto that session. That session's model env lives in the daemon, not in this pane.
2. **Fix direction.**
   - Propagate once more before a pane's record is lost.
   - Never propagate to a daemon target.
   - Must NOT change: first write wins; there is no ps fork under `_LOCK`.
3. **Way.**
   - In `_propagate_mix`, skip rows with `r.get("daemon")`.
   - In `close_pty`, before signalling (outside `_LOCK`), call `_propagate_mix([row for row in upgrade_candidates(light=True) if row["tty"] == pid])`. That is one ps fork, and only on close.
   - The idle-reap path calls the same helper.
4. **Tests.** In `tests/test_models.py::TestPaneMix`:
   - `test_close_propagates_successor_before_kill`: the setup of `test_clear_successor_inherits_mix`, then `close_pty` without a remember tick; SID2's record exists.
   - `test_daemon_target_not_inherited`: a row with `daemon=True` records nothing.
   - Both are RED before the fix.

### L-6 — Create copies a key-script `source` line with no check on who owns the sourced file
1. **Defect (Low, security hardening).**
   - `models.key_source_line` (~1079) takes the first `. "<…lib.sh>"` from any scanned wrapper, in PATH order and from any PATH directory. It pastes that line into a new 0755 executable.
   - The regex bars command substitution. But the sourced path can be anywhere, including a world-writable directory. It is not checked to exist, to be owned by the user, or to be non-group/other-writable.
   - A `~` inside the double quotes is accepted, but bash does not expand it there, so the created wrapper breaks.
   - Repro: put a wrapper on a PATH dir that contains `. "/tmp/x/lib.sh"` plus `or_key`. Create copies it, and every launch of the new wrapper sources `/tmp/x/lib.sh`.
   - Exploiting it needs a writable PATH entry, hence Low.
2. **Fix direction.** Accept a source line only when its resolved file is safe. Must NOT change: the line is still copied (the test_gateway scrub forbids hard-coding the plugin name).
3. **Way.**
   - In `key_source_line`, resolve the quoted path with only `$HOME`/`${HOME}` and `${VAR:-default}` → default expansion. Then require `os.stat`: regular file, `st_uid == os.getuid()`, `not st_mode & 0o022`.
   - Prefer wrappers in `WRAPPER_BIN_DIR`, and also require the wrapper itself to be owned by the uid.
   - Drop `~` from the character class.
4. **Test.** Add `tests/test_models_write.py::test_key_source_refuses_unsafe_lib`: a scanned wrapper sourcing a 0o666 `lib.sh` gives `key_source_line() == ""`, and the 0o644 case is accepted. RED before the fix.

### L-7 — The Sync warning says running sessions are unaffected, but the next launch restarts the shared proxy under them
1. **Defect (Low, UX accuracy).**
   - `ext_models.js` sync confirm: "sessions already running are not restarted".
   - Both the template and the user's claude-mix restart the proxy on the next launch when `litellm.yaml -nt litellm.pid`. Live sessions then lose the proxy for a few seconds.
   - conventions.md:29 promises a warning "that the shared proxy restarts on the next launch".
2. **Fix direction.** Say it. Must NOT change: the confirm only appears when `live_sessions > 0`.
3. **Way.** New text: `N live session(s) use <name>. Sync rewrites its alias block; the shared proxy restarts on the next launch of <name>, and those sessions lose it for a few seconds then. Continue?`
4. **Test.** Add a source assertion in `tests/test_models_ui.py`: `ext_models.js` contains `restarts on the next launch`. RED before the fix.

### Info (no change; same as designed or not reachable)
These are known gaps or deliberate choices. Document them in the PR.
- **`ID_RE` uses `$`.** It accepts a trailing `\n`. Not reachable: every request id must also be in the catalog, and the config validators `.strip()`. Optional hardening: `ID_RE.fullmatch`, or `\Z`.
- **Missing-wrapper recreate is in-app only.** A Tier-3 external-terminal resume (`/api/term/open`) of a missing-wrapper session returns 400 without `recreate`, and it takes no proxy gate. Documented deviation; keep.
- **Recreating the user's own claude-mix uses a different port.** It takes a fresh port, because the old one is no longer claimed. An old proxy still on 4010 with the same `litellm.pid` path is then orphaned. Rare; document.
- **The recreate retry in `ext_launch.js` `pickDirectory` is dead code.** That path cannot produce `recreate`. Harmless.
- **A7 is unverified.** Whether Claude Code accepts `/` in the role env is still owed by S9's live run.

---

## Clean fix list
Ordered; each item is small enough for a sonnet fixer. "Test" means add it and see it RED before the fix.

1. **M-1** `ext_models.js` `get()`: drop the `touched` gate, keeping collapsed and blank-wrapper ⇒ null. Test: the node-stub `test_open_untouched_picker_sends_displayed_default`.
2. **M-2** `registry.resume_cmd_or_plain()`: plain only when there is no picker record. Use it at `agent_cli.py:356` and `term_vt.py:2073`, and drop empty entries. Test: `test_daemon_and_agent_commands_never_plain_for_missing_wrapper`.
3. **M-3** `Gate.launched`: set it at the four success points in `_open_pty`/`_spawn_dedicated`. In the `finally`, a gate that was not launched calls `release()`. Test: `test_gate_released_at_once_when_launch_refused`.
4. **L-4** Template: `( umask 077; … )` subshell for `master.key`. Test: `test_first_run_keeps_caller_umask`.
5. **L-2** One-shot recreate token (`_USED` set). Test: `test_recreate_token_is_one_shot`.
6. **L-3** The Install button posts without `confirm_litellm`, so the server's 409 notice drives the confirm. Test: a source assertion.
7. **L-6** `key_source_line`:
   - resolve the sourced path;
   - require it to be owned by the user, not g/o-writable, and a regular file;
   - prefer `WRAPPER_BIN_DIR`;
   - drop `~` from the class.
   Test: `test_key_source_refuses_unsafe_lib`.
8. **L-5**
   - `_propagate_mix` skips `daemon` rows;
   - `close_pty` (and the idle reap) propagate the closing pane once before the kill.
   Tests: `test_close_propagates_successor_before_kill`, `test_daemon_target_not_inherited`.
9. **L-7** Reword the Sync confirm. Test: a source assertion.
10. **L-1** Reword "own session" → "own process group" in conventions.md:30 and the models.py template comment (doc only).

## Verified OK
- **H1 (template):** `set -m` in an exiting subshell gives the proxy its own pgid, parent launchd. It is not a claude child and is not counted by `_claude_work_children`, and it survives `killpg` of the pane. The test is real: the wrapper runs under `start_new_session=True`.
- **H1 (user's own claude-mix):** flagged `proxy_in_pane`, with an A6 "Create managed copy" offer. The user's script is never edited.
- **H2:** `Pty.mix` / `fg["mix"]` are set on new, resume, `_folder_retype` and `_swap_in`. `_propagate_mix` runs on the tick, with first write wins and `parent=` recorded. A folder shell's later hand-typed claude does not inherit. Proven RED without it (in-memory revert).
- **H3a:** the mkdir start lock with stale-pid recovery is released before `exec` and on every exit (trap). `test_template_single_proxy_under_concurrent_start` runs real bash.
- **H3b:** the per-wrapper lock is never taken under `_LOCK`. Release happens on another thread, which is legal for `threading.Lock`. It is bounded (95 s acquire, 90 s hold), and resume-all and the upgrade restart inherit it through `open_pty`. No deadlock: one gate per request, taken before the `_RESUME_SPAWNING` reservation.
- **M1:** `env -u` works with macOS `/usr/bin/env` (probed). Unpicked role vars are unset per kind, and PLAIN also unsets BASE_URL/CUSTOM_HEADERS/AUTH_TOKEN. Proven RED without it.
- **M2:** per-wrapper aliases are parsed with the api_base-derived provider (checked against the real claude-mix yaml). `servable` and `validate` share `_serves`. PLAIN accepts claude-* Anthropic ids only.
- **M3/A1:** or-lib maps to `OR_START_MODEL`/`OR_MODEL_*`. lib.sh lets caller env win (lib.sh:5-18). claude-or does not export FABLE, so the reviewer role's `ANTHROPIC_DEFAULT_FABLE_MODEL` passes through. Nothing is rewritten.
- **M4:**
  - `term_gate.resume_argv` is the one argv seam: Tier 2 pty, Tier 3 `build_script`, the fork backstop, resume-all and the upgrade restart.
  - `registry.resume_cmd` is the one string seam.
  - The detail `resume_cmd` = null hides the copy row.
  - Exceptions: the two fallbacks in M-2.
- **M5:** registry uses `__import__` and `term_gate` uses a late import. models.py is not in the bundle `ORDER`, and the bundle test regenerates `dist/` in setUp and asserts `resume_cmd` degrades.
- **M6:** the scan runs on a daemon thread. `validate` re-reads only the chosen path, and `GET /api/models` returns the cache.
- **M8:** `default_wrapper` only selects among scanned entries, and `MIX_WRAPPER` never adds a path.
- **Argv/env injection:** role keys ∈ `ROLE_IDS`; values match `ID_RE` (no leading `-`, no `=` or space) and are in the catalog. The wrapper must be an exact scanned path. Paths with `=` or whitespace are refused (L1). `_strip_env` is safe because of L1.
- **Route gates:**
  - `GET /api/models` is same-site and not in `_RO_GET_ALLOW`.
  - `POST /api/models/wrapper` requires `_local_caller` (no proxy header, same Origin, loopback peer, loopback Host without auth), and read-only is refused by the global POST gate.
  - wrapper/roles on `/api/term/pty` add nothing beyond the existing terminal gate.
- **Create:**
  - `NAME_RE` requires `claude-` + `[a-z0-9-]`.
  - It refuses a name that is on PATH or exists as a bin or config entry, including a dangling symlink (`O_EXCL|O_NOFOLLOW`).
  - Directories are made 0700 and files are 0600 / 0755.
  - The executable is written last, and a failed create removes what it wrote.
  - Concurrent same-name creates are stopped by the exclusive `mkdir`.
- **Recreate:**
  - The path must be absolute, normalised, directly in `WRAPPER_BIN_DIR` and match `NAME_RE`.
  - It must be created or recorded.
  - An existing yaml/hooks/master.key is kept, and an existing wrapper is never overwritten.
  - A user's own wrapper needs the HMAC token and expiry check (replayable: L-2).
- **LiteLLM install:**
  - The argv is fixed: `[which uv, tool, install, litellm[proxy]==1.110.2]`.
  - It runs on a background thread through `update._run` with a 900 s timeout.
  - The env denylist removes `OPENROUTER_API_KEY`, `ANTHROPIC_*`, `*_API_KEY`, `GH_TOKEN`, `GITHUB_TOKEN` and `TRACKER_AUTH`.
  - It runs once while one is already running.
- **A5:**
  - Neither the template, the yaml (which uses `os.environ/OPENROUTER_API_KEY`) nor the launch argv carries a key or a tracker `config.json` reference (tested).
  - The key comes from the user's own lib.sh `or_key` at run time.
- **Alias sync:**
  - It touches the fenced block only, and refuses a damaged or duplicated fence, a flow-style or duplicate `model_list:`, a symlinked or oversized yaml, and a file changed underneath it.
  - It skips ids already defined outside the fence (L3).
  - The write is atomic (temp file with `O_EXCL|O_NOFOLLOW` + `os.replace`).
  - A one-time `.ai-tracker.bak` is kept for a yaml the tracker did not create.
  - It is reachable only from the explicit button (A4).
- **Launch record:**
  - It is written only after `_inject_argv` ok, after the deferred start typed the line, or after `_spawn_dedicated` spawned (L9).
  - There is no count pruning (L8).
  - `mix.json` and `mix.json.lock` are gitignored.
- **Plain launches unchanged:** with the section collapsed, no `wrapper`/`roles` keys are sent (JS `get()`). The server's `launch_argv` returns None when both are absent, and login rows never take a wrapper.
- **Auggie untouched:** `meta.mix` is set on the Claude detail only, `parse_auggie` is unchanged, and the chip is guarded on `m.mix`. The Claude-only scope is stated.
- **SPA renders server data only:** `servable`, roles, labels and defaults all come from `GET /api/models`, and every server string is `textContent`. `test_no_hardcoded_model_ids_or_wrappers_in_new_ui` and the `node --check` parse of every `web/*.js` plus the baked script (load-time JS safety) are green.
- **Startup notes/title name the wrapper rather than `env` (L11):** `_argv_name`/`_cmd_argv0`. **Exact `live_count` (L12):** claude-mix2 ≠ claude-mix.

---

## Reconciliation (main thread, 2026-12-02)

| Finding | Verdict | Direction for the fixer |
|---|---|---|
| M-1 defaults never apply unless the form is edited | **Confirmed** — fix direction set by main thread | "Default" must mean default. (a) Opened picker with a wrapper selected (incl. the prefilled default) ⇒ send `wrapper`+`roles`. (b) **Server-side** (policy lives on the server): a mode=new launch with no `wrapper` key uses `MIX_WRAPPER`+`MIX_ROLES` when `MIX_WRAPPER` is set; empty ⇒ exactly today. The picker's first option becomes an explicit "plain claude (no wrapper)" that sends `wrapper:""` to opt out. Tests: server default applied / opt-out honoured / unset ⇒ unchanged argv. |
| M-2 plain `claude --resume` fallback at agent_cli.py:356, term_vt.py:2073 | **Confirmed** (breaks rule-6 promise) | Route both through the seam; missing wrapper ⇒ the `recreate` refusal, never plain claude. Test per call site. |
| M-3 gate held 90 s after a refused launch | **Confirmed** (probe) | Release `models.Gate` on every refusal/failure exit of open_pty (429, spawn fail, nothing typed) — try/finally shape. Test: refused launch then immediate second launch acquires without waiting. |
| L umask 077 leaks into the session | Confirmed | Scope the umask to the first-run file creation (subshell) only. |
| L recreate token replayable | Confirmed (overclaims "one-shot") | Consume the token on first use (server-side used-set with expiry). Test: second use → 403. |
| L Install button skips notice | Confirmed | SPA shows the server's notice text naming the exact command before confirm. |
| L copied key-script line: no owner check | Confirmed (security) | Only copy a `. "<path>"` line whose target is a regular file owned by the current uid and not group/world-writable; else refuse Create. Test with a fake world-writable lib.sh. |
| L H2 leftovers (/clear successor only on 60 s tick; daemon-hosted inherits) | Confirmed, low | Daemon-hosted sessions must not inherit the pane mix (fix). The 60 s tick lag: **no change** — known gap, document it in the progress file. |
| L Sync warning wording | Confirmed | Fix the copy. |
| L rule-6 "own session" vs own process group | Confirmed (overclaim) | Correct the conventions.md wording to what the code does. |
| Info notes | Not actioned | — |

**Still owed (both reviewers):** S9 live proof that Claude Code accepts `/` in role ids (Amendment A7).
