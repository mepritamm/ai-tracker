# Part B (Reload MCP) — adversarial review (opus)

Scope: the STAGED Part B diff on `worktree-mcp-drift-reload` (HEAD `c43b680`, index not committed at review time).
Method: read-only; grep + sed ranges of the staged regions; `node --check` on both changed JS files (pass).
Contract checked: conventions.md rule 6 "Exception (Reload MCP …)", plus plan §3, §6, "Decision 3 resolved".

## Contract clause verdicts

| Clause | Verdict | Evidence |
|---|---|---|
| `<claude> stop <short>` only from agent_cli, on its own background thread, never sync in the handler | DISCHARGED | `agent_cli._agent_mcp_run` → `_agent_stop_daemon_job` (`_run`, cwd `~`, `AGENT_STOP_TIMEOUT`); handler only parses + starts the thread |
| `<claude>` = `shutil.which("claude")` | DISCHARGED | `mcp_reload_start` |
| `<short>` = `[0-9a-f]{4,64}` job dir whose state.json names the session AND whose roster worker is alive; never from the request | DISCHARGED | `claude.job_short` (state.json `ids`), `registry.mcp_reload_hint` (`worker.sessionId == sid`), re-derived in the thread; route passes only `session`/`confirm`; test `test_route_short_ignored_and_guards` |
| local caller only (not read-only, proxied, tunnelled, cross-origin) | DISCHARGED | `server.py:794` `_local_caller` + do_POST's `_readonly()` deny-all before body parse |
| `confirm: true` required | DISCHARGED | `confirm is not True` → 409 needs_confirm |
| only when detail reports `mcp.stale` | DISCHARGED | checked in start AND re-checked in the thread |
| never on poll/schedule/page load | DISCHARGED | only the POST route reaches it |
| refused during agent upgrade / in-app update / another reload | DISCHARGED | `_AGENT_JOB_LOCK` (non-blocking) + `_APPLY.locked()`; update_apply refuses while `_AGENT_JOB_LOCK` held |
| refused while a tracker terminal attached to that session runs | DISCHARGED | `term_vt.mcp_reload_reserve` refuses on `_session_pty(sid)` / `_RESUME_SPAWNING`, and blocks new tracker opens until released |
| after BOTH recorded worker pids gone, one tracker terminal via `open_pty` mode=resume running `claude --resume <sid>` (`term_gate.resume_argv`) | DISCHARGED | `pids=[pid, replPid]` both required ints; `outcome == "ok"` only when both gone; `call_route(open_pty, {mode:"resume", _mcp_reload_token})` |
| never `claude attach` | DISCHARGED | no `attach` in the body; backstop's attach AND fork recovery suppressed by the per-call token (`no_recovery`) |
| never stops interactive / desktop / model-picker / OpenRouter sessions | DISCHARGED (stop side) / NOT DISCHARGED (show-only commands, F2) | `allowed` requires job, not desktop, no mix record, gateway == anthropic |
| signals no other process | DISCHARGED | `_swap_in` (the only SIGTERM in open_pty) needs `bg`, which is forced `""` for the reload |
| never edits transcript / state.json / roster; no network | DISCHARGED | reads only |

Attack results that came back clean: request-supplied `short`/token injection (a JSON value can never be `is` the in-process `object()` token); suppression scope — `no_recovery` is computed per call from the reserved token, not a module flag, so ordinary resumes and backstops are unchanged and there is no shared mutable state to race; double-click / two tabs (lock + reservation → second 409); reservation release on every exit (start's `finally` when not handed off, thread's `finally` otherwise, Thread-start failure covered); status map is locked; SPA uses server-owned variant/commands/confirm text, no host gating, `node --check` passes for both files.

## Findings

### F1 — HIGH — the job is stopped before anything checks that the resume can open; on 429/409/400 the user is left with a killed turn and no session running
- **Defect**: `agent_cli.py` `_agent_mcp_run` (stop at the `_agent_stop_daemon_job` call, open after it). `mcp_reload_start` never checks terminal capacity, placement, or launcher. Repro: open `config.MAX_TERMS` tracker terminals (or a session whose worktree was removed, so `term_gate.place` answers 409 recreate) → click Reload MCP → confirm. Actual: `claude stop <short>` runs, the running turn dies, then `open_pty` returns 429/409 → status "failed", no terminal, no job. Expected: refuse with a clear reason BEFORE stopping, nothing stopped.
- **Fix direction**: preflight everything the resume needs, immediately before the stop, inside the worker thread (keeps the "never sync in handler" shape and narrows the race). Must NOT change the stop/resume argv, the token mechanism, or add a slot-reservation framework.
- **The way**: in `_agent_mcp_run`, after the existing re-derivation guard and before `_agent_stop_daemon_job`:
  1. `argv = tv.term_gate.resume_argv(sid)` in `try/except gateway.GatewayError` → failed "launcher unavailable; nothing was stopped".
  2. `cwd = tv.term_gate.session_cwd(sid, resume=True)`; `pl = tv.term_gate.place(sid, cwd, "resume")`; `pl.get("error") or not pl.get("shell")` → failed "…nothing was stopped" (include `pl["error"]`).
  3. capacity via the existing resume-all seam: `plan = tv.resume_all_plan(); need = tv._ra_need([pl["shell"]], set(plan["idle"]))`; `need > plan["free"]` → failed "no free tracker terminal; close one and retry. Nothing was stopped."
  Mirror the same three checks in `mcp_reload_start` (cheap, before 202) only if you want the SPA to get the refusal synchronously; the thread check is the one that matters.
- **Test**: in `test_mcp_reload.py`, `_agent_mcp_run` with a `tv` mock whose `resume_all_plan()` returns `{"free":0,"idle":[]}` and `_ra_need` returns 1 → assert `_agent_stop_daemon_job` not called, status `failed`, detail contains "Nothing was stopped". Same for `place` returning `{"error":"x"}` and `resume_argv` raising `GatewayError`. Red today (stop is called).

### F2 — MEDIUM — show-only commands are wrong for non-allowed background jobs and for desktop sessions
- **Defect**: `registry.py:243-258` `mcp_reload_hint` always returns `["/exit", resume_cmd]`. Repro A: a bg job launched through the model picker (or on OpenRouter, or with an unknown gateway) whose MCP config drifted → card shows `/exit` then `/usr/bin/env … claude-mix --resume <sid>`. Actual: there is no REPL to `/exit`; running the resume against a live bg job hits the background-session refusal. Expected (plan §3 table): `["claude stop <short>", resume_cmd_or_plain(sid, model)]`. Repro B: `entrypoint == "claude-desktop"` → shows `/exit` + a terminal resume, which moves a desktop conversation into the CLI. Expected (plan §3): no commands, note "Restart this conversation in the Claude app." `tests/test_mcp_reload.py:54` asserts the wrong commands, so the test codifies the defect.
- **Fix direction**: branch commands by `kind`; showing the short is display-only (nothing runs), so it stays within the contract. Must NOT change `allowed` or the stoppable path.
- **The way**: in `mcp_reload_hint`: `if desktop: commands, note = [], "Restart this conversation in the Claude app to reload MCP."`; `elif is_job: commands = ["claude stop " + short] + ([cmd] if cmd else [resume_cmd_or_plain(sid, meta.get("model"))])`; else keep `["/exit"] + [cmd]`. Keep the existing `note` for a missing launcher on the non-desktop kinds. `short` is already derived server-side here; the SPA renders `commands`/`note` unchanged.
- **Test**: replace `test_picker_openrouter_desktop_show_only`'s single assertion with: picker and openrouter → `commands[0] == "claude stop " + SHORT` and `commands[1]` is the resume cmd; desktop → `commands == []` and `"Claude app" in note`. Red today.

### F3 — MEDIUM — the token → `no_recovery` plumbing through `open_pty` is untested; reverting it stays green
- **Defect**: `test_real_terminal_reservation` only proves an open WITHOUT the token is refused; `test_backstop_does_not_attach_or_fork_reload` calls `_resume_backstop(..., True)` directly. Reverting any of `term_vt.py` `bg = "" if no_recovery …` (≈3395), `extra = {"no_recovery": True}` (≈3710), the folder `_start_backstop(..., True)` (≈3681) or `_deferred_folder_start`'s arg (≈3653) leaves every test green — i.e. the live path could still `claude attach` into a pre-warmed spare (the exact thing Decision 3 forbids). Nothing proves a tokenless resume keeps attach recovery either.
- **Fix direction**: add tests only; no code change.
- **The way**: (a) reserve a token, then `open_pty(_Internal(), None, {"session": SID, "mode": "resume", "_mcp_reload_token": token})` with the same `term_gate` stubs as the reservation test, `_background_target` as a Mock, and `_spawn_dedicated` patched to capture kwargs → assert reply is not 409, `_background_target.assert_not_called()`, and captured `no_recovery is True`. (b) the same open with no token and no reservation → `_background_target` called once and `no_recovery` absent/False. (c) folder path: if a folder-shell fixture exists in `test_term_vt.py`, assert `_start_backstop` receives `True` with the token.
- **Test**: (a) is red when the `extra` line or the `bg` line is reverted.

### F4 — LOW — "unconfirmed" stop is reported as "Stop failed", and the follow-up hint can show `/exit`
- **Defect**: `agent_cli.py` `_agent_mcp_run`: `outcome != "ok"` treats `unconfirmed` (rc 0, worker still alive after `AGENT_DAEMON_STOP_WAIT`) like `failed`. The job usually did stop; the user is told "Stop failed or worker exit was not confirmed" and, once the worker is gone, the recomputed hint is `kind:"interactive"` with `/exit` first.
- **Fix direction**: distinct message for `unconfirmed` (the job may already be stopped; resume with the shown command), mirroring `AGENT_UNCONFIRMED`. Do NOT auto-resume on unconfirmed (contract requires both pids gone).
- **The way**: `msg = "Stopped, but the worker did not exit within 8 s; when it is gone, resume with the command below." if outcome == "unconfirmed" else "Stop failed; nothing changed."`. F2's job branch already gives the right command while the worker lives.
- **Test**: extend `test_changed_job_and_unconfirmed_stop_never_resume` to assert the two outcomes produce different `detail` strings; red today.

### F5 — LOW (known gap, document) — interrupted turn is not continued
- Reload kills a mid-turn job and resumes with no prompt, unlike the agent-upgrade restart (`continue, re-read CLAUDE.md`). The contract text pins the argv to `claude --resume <sessionId>`, and the confirm says the turn is killed, so: **no change**; note it in the push message/README as a known gap.

### F6 — LOW (document) — external-terminal opens are not held off during the stop window
- `/api/term/open` (Tier 3, `term_launch`) never consults `_MCP_RELOAD_RESERVED`; a user clicking "Open in Terminal" mid-reload races the tracker resume. Contract scopes the guard to tracker terminals. **No change**; document.

### Info (no action)
- The reload holds `_AGENT_JOB_LOCK` without setting `_AGENT_JOB`, so an Upgrade/resume-all refused during a reload says "an agent job is already running" with a stale snapshot. `models.request_proxy_cycle` parks and retries, so no alias cycle is lost. Cosmetic.
- `mcp_reload_hint` runs `job_short` (JOBS_DIR scan for non-direct dirs) + roster read on every ~2 s detail poll of a stale session; `file_pass` caches the reads. Acceptable.

## Overall clean fix list
1. **F1** `agent_cli._agent_mcp_run`: before the stop, preflight `term_gate.resume_argv` (GatewayError), `term_gate.place(..., "resume")` (error/no shell) and capacity via `resume_all_plan()` + `_ra_need`; on any failure set status failed "…Nothing was stopped" and return. + 3 tests asserting the stop is never called.
2. **F2** `registry.mcp_reload_hint`: commands by kind — job → `["claude stop <short>", resume_cmd or resume_cmd_or_plain]`; desktop → `[]` + "restart in the Claude app" note; interactive unchanged. Fix the test that asserts `/exit` for picker/OpenRouter/desktop.
3. **F3** tests only: tokened `open_pty` skips `_background_target` and passes `no_recovery=True` to `_spawn_dedicated`; tokenless open is unchanged.
4. **F4** distinct status text for `unconfirmed` vs `failed`; extend the existing test.
5. **F5, F6** no code change — record as known gaps in the push message.
