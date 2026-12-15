# Adversarial review: wrapper-label-resume (opus, one pass)

Head `a17d573` plus the staged test/report edits and the **uncommitted** `aitracker/term_vt.py` `_open_pty` change. Base `585a02a`.
Reviewer stance: I assumed the implementer's report was false. Each finding below was demonstrated by a probe
(`/private/tmp/claude-501/s/332137424342/scratchpad/probe/test_probe_wlr.py`, built on the repo's own `_Resume` fixtures) or by code reading at the cited line.

**Severity count: blocker 0, should-fix 4, nit 2.** The open-for-review item (brief item 5) is N5 (nit).

---

## S1 (should-fix, high). Server-initiated restarts re-resolve the wrapper after the session has stopped, so the label and the confirmed command differ from the wrapper that actually resumes

- **Where:** `aitracker/agent_cli.py:994-1000` `_agent_resume` builds `{"session", "mode": "resume", cols, rows}` with no wrapper. `open_pty` then re-runs `models.wrapper_for` **after** `stop_for_upgrade` has killed the process. `term_vt.upgrade_candidates` (`term_vt.py:4715`) resolves `argv` while the session is still live, but only uses it for display (`command`, `term_vt.py:4736`). That command is what the user confirms in the upgrade warning. The same thing happens in agent upgrade restarts and in the `proxy_cycle` restarts (the `agent_cli.py:722/879/905` callers).
- **Why it differs:** the `live` tier (`models._live_pick` → `_live_port`, `models.py:868/908`) only works while `claude.running_sessions()` still lists the pid. Once the pid is gone, the resolver falls to the record, then alias, then default/port-order.
- **Repro (probe `Probe.test_live_label_vs_post_stop_resume`, FAILS):** two mix wrappers, `claude-mix:4010` and `claude-mine:4011`. The first route is `customEndpoint/login`, there is no record, and lsof shows a peer on `127.0.0.1:4011`.
  - While live: `wrapper_for` returns `claude-mine` (`live`, `exact`), and `resume_argv` uses `.../claude-mine`.
  - After stop: `running_sessions()==[]`, and `resume_argv` uses `.../claude-mix` (`port-order`, `guess`). No picker opens on a server path.
  - Expected: the same wrapper both times.
- **Second shape (same root cause):** the record names `claude-mix`, and the user resumed the session through "Resume on…" onto `claude-mine` (a pick is never stored). `_wrapper_live(claude-mine)` counts that pane (argv0, `term_vt.py:2394`), so `proxy_cycle` for `claude-mine` stops it. Re-resolution then gives the record, `claude-mix`, with `exact` confidence, so the session silently moves to another proxy.
- **Fix direction:** an automated restart must resume on the wrapper that was resolved and shown **before the stop**, which is `wrapper_for`'s answer at plan time. Rule 6 already describes that as "the same value the session heading shows".
  - Must NOT change: the resolver order, the user's one-shot pick semantics, plain/no-info sessions (send nothing), Reload MCP (plain-only, already consistent).
  - Must NOT add any `mix.json` write.
- **Way:**
  1. In `term_vt.upgrade_candidates`, replace `argv = term_gate.resume_argv(target)` with `argv, info = term_gate.resume_plan(target)`. Put it on the row:
     - `row["resume_wrapper"] = info["path"]` when `info` exists, has no `error`, and is not `silent_gateway`;
     - `row["resume_gateway_path"] = info["path"]` when `info["silent_gateway"]` is set.
     - The `command` display stays as it is.
  2. In `agent_cli._agent_resume`, copy whichever of those two keys the `cand` has into `body`. Both already pass through `open_pty`'s validation: `models.validate(..., resume=True)` for the wrapper, and the gateway stale check for the gateway path. This depends on S3, so that a pre-resolved mix wrapper isn't refused by `blocked_defaults`.
  3. Check every caller that builds a `cand` dict by hand (`agent_cli.py:719` builds one for resume-all from `r["session"]`). Those sessions aren't live, so leave them without the key.
- **Test (red now):** add `test_upgrade_restart_keeps_live_resolved_wrapper` to `tests/test_wrapper_label_resume.py`.
  - Use `two_mix()` and `route(SID)` with no record.
  - Mock `running_sessions`/`_ps_lstart`/`update._run` (peer 4011) and build the row with `upgrade_candidates()` (fixture as in `test_every_resume_seam_uses_the_resolver`).
  - Then set `running_sessions` to `[]` and call `agent_cli._agent_resume(job, tv, row, False)` with `tv.call_route` mocked.
  - Assert the captured body has `resume_wrapper == other`. Today the key is absent, and the resolver at that point gives `claude-mix`.

## S2 (should-fix). The bg-agent refusal retry drops the user's resume pick (and the gateway stale check)

- **Where:** `aitracker/term_vt.py:2729` `_retry_with_fork` calls `term_gate.resume_argv(sid)` with no `choice`/`gateway_path`. The pick reaches only the first spawn (`_open_pty`, `term_vt.py:3436-3445`, working-tree version). Nothing keeps it on the `Pty`.
- **Repro:**
  1. A guess session (two mix wrappers, no live port), so the picker opens. The user picks `claude-mine`.
  2. The session is a background agent, so Claude prints the refusal.
  3. `_resume_backstop` → `_retry_with_fork` re-resolves to `claude-mix` (port-order guess) and spawns `claude-mix --resume <sid> --fork-session`.
  - Expected: `claude-mine ... --fork-session`.
  - The folder-pane retype path (`_folder_retype`, same `argv`) has the same problem.
- **Fix direction:** the retry must reuse exactly the wrapper the first spawn used. Must NOT re-run the resolver and must NOT re-type the prompt; today's retry carries no prompt, so keep that.
- **Way:** in `_open_pty`'s resume branch, store the pre-prompt resolved argv on the pty (`pt.resume_base = list(argv)`, set before `_with_prompt`; it's the same object both the dedicated and the folder spawn see). In `_retry_with_fork`, use `argv = list(pt.resume_base)` when it is set, else today's `term_gate.resume_argv(sid)`. Keep the existing `--fork-session` append. Initialise `resume_base = None` in `Pty.__init__`.
- **Test (red now):**
  - Add `test_fork_retry_keeps_resume_pick` next to the existing `_retry_with_fork` tests (`tests/test_resume_fork_session.py`).
  - Open a resume with `resume_wrapper=<other mix>` (two-mix fixture, `_fork_child` mocked), then call `_retry_with_fork(pt, SID, 80, 24)`.
  - Assert the forked argv has `<other mix>` immediately before `--resume`.

## S3 (should-fix, regression vs base). An exact resume from the UI is refused when any of the mix wrapper's own role defaults is blocked

- **Where:** `aitracker/models.py:1000`: `validate(choice, {}, resume=True)` runs with `check_defaults=True`, so `blocked_defaults` (`models.py:798-800`) raises.
  - The SPA sends `resume_wrapper` on **every** exact answer (`ext_models.js:521`). That includes every recorded picker session on `claude-mix` (the record tie-break gives `exact`).
  - Base resumed those through `resume_argv_for` with no validation.
- **Repro (probe `Probe.test_choice_refused_by_blocked_defaults`):** with `blocked_defaults` returning `{"opus": ...}`:
  - `term_gate.resume_argv(SID)` succeeds (`[claude-mix, --resume, SID]`);
  - `term_gate.resume_argv(SID, choice=claude-mix)` raises `ModelError: Opus-tier: default is off the key`.
  - So one session resumes when the server starts it and is refused when the user clicks Resume.
- **Fix direction:** a resume pick is checked for "claude or scanned, re-classified now", which is all rule 6 requires. It is not checked for new-launch role-default policy. Must NOT drop the scan-membership or re-classification checks, and must NOT relax new-launch `validate`.
- **Way:** `models.resume_plan`: `entry, _ = validate(choice, {}, check_defaults=False, resume=True)`. One line. No sibling: `_resume_from_info` never validates.
- **Test (red now):** `test_resume_choice_ignores_blocked_defaults`.
  - Patch `models.blocked_defaults` to return a non-empty dict.
  - Assert `models.resume_plan(SID, choice=self.mix_path)` succeeds.
  - Also assert `models.validate(self.mix_path, {})` (a new launch) still raises.

## S4 (should-fix, needs a user decision: regression vs base and contract C3). An or-lib picker session on a non-configured launcher no longer resumes on its recorded wrapper

- **Where:** `aitracker/models.py:912-915`. For `cls == "or-lib"`, the configured `gateway.or_launcher()[0]` is preferred, and the record tie-break (`:921-924`) exists only for `cls == "mix"`. `_resume_argv` then drops the record's roles, because `rec.wrapper != entry.path`.
- **Repro (probe `ProbeOr.test_or_lib_record_lost`, FAILS):** two or-lib wrappers `claude-or` (configured) and `claude-or2`. The route is `customEndpoint/token`, and the record is `claude-or2`.
  - Today: the resume goes to `.../claude-or` (inferred), without the recorded roles.
  - Base (`585a02a` `resume_argv_for`): resumed on `.../claude-or2` with the recorded roles.
  - The UI opens the picker, but every server-initiated resume moves the session silently.
- **Fix direction:** let a valid record break an or-lib tie the same way it breaks a LiteLLM tie, only when the record names one of the route-class candidates. The route still decides the class. Must NOT let the record override `anthropic`, or move a session into another class.
  - This is outside the current rule-6 text, which says "only when it says a LiteLLM endpoint and the scan lists two or more `mix` wrappers". **Ask the user** before landing it. If declined: no code change, and say in the PR that or-lib picker sessions now resume on the configured launcher.
- **Way:**
  - In `wrapper_for`'s `cls in ("mix","or-lib")` branch, move the `isinstance(recorded, str)` tie-break (`:921-924`) above the or-lib configured-launcher preference, and run it for both classes when `len(cands) >= 2`.
  - Amend rule 6's wrapper-resume sentence to "a LiteLLM endpoint or an OpenRouter-launcher token route, and the scan lists two or more wrappers of that class".
- **Test:** promote `ProbeOr.test_or_lib_record_lost` into `tests/test_wrapper_label_resume.py` as `test_record_breaks_or_lib_tie`. Assert the argv has `claude-or2` and the recorded roles. It is red now.

## N5 (nit; brief item 5, the open item). A fresh exact answer can silently differ from the chip the user saw

- **Where:** `aitracker/web/ext_models.js:521`. When the answer is exact, the fresh `w.path` is returned without comparing it to `#hwrap`'s `data-wrapper-path`. Plan R3-5 dropped the 409 on the premise that "the client always sends the path it showed", and this code does not do that.
- **Verdict: a real gap, but narrow.** It needs exact→different-exact between the last poll and the click, and the 2 s poll closes it. The one realistic case is S1's second shape: the chip showed `claude-mine` (live) and the session exits. The record then gives `claude-mix` as exact, and a click before the next poll resumes on `claude-mix` with no prompt. In the other transitions (wrapper deleted, scan change, live → guess) the answer stops being exact, so the dialog opens.
- **Fix direction:** no server 409. In the client, open the dialog when the visible chip for this sid shows a different path. Must NOT add a round-trip, and must NOT change the entry points that show no chip (control room, pending-work).
- **Way:** before line 521, set `var shown = chip && !chip.hidden && chip.dataset.sessionId === sid ? chip.dataset.wrapperPath : '';`, then `if (shown && shown !== w.path) force = true;`. The dialog preselects the fresh `w.path`, and `w.note` already explains the source.
- **Test:** extend `test_heading_wrapper_chip_and_resume_picker` (page grep, matching that file's style) to assert `ext_models.js` compares `dataset.wrapperPath` to `w.path` before the exact early return. This is a source-shape assertion; the repo has no JS runtime.

## N6 (nit, letter of rule 6). The code reads "first/latest allowlisted route", but the data note says "first/latest route"

- **Where:**
  - `aitracker/providers/claude.py` `_head_route`: the loop keeps reading past a first route marker that isn't allowlisted, until it finds an allowlisted one.
  - `_tail_scan_raw`: `if pair: route = pair` keeps the latest *valid* route, not the latest one.
  - The rule-6 data note permits "the first one within the file's first 1 MiB, and the latest one in the existing 96 KB tail".
- **Repro:** head lines `{provider:"bedrock"}` then `{customEndpoint,login}`. Today the head gives `customEndpoint`, so the session is labelled mix; under the rule text the first route is unusable and the head gives no class. Privacy is unaffected: only allowlisted provider/credential pairs are ever kept.
- **Fix direction:** make the code match the approved text rather than widening the text. Must NOT change the allowlists or the 1 MiB/96 KB bounds.
- **Way:**
  - `_head_route`: on the first `api-request-route` object, set `route = dict(pair, offset=start) if pair else None` and `break` either way. `first_valid` keeps today's meaning.
  - `_tail_scan_raw`: set `route = pair` (None when invalid). `route_latest_invalid` already exists.
  - Update `test_first_route_reads_first_allowlisted_line` to the first-marker meaning.
- **Test:** `test_first_route_unknown_provider_is_not_skipped`: write a bedrock line, then a customEndpoint line, and assert `first_route(...) is None`. It is red now.

---

## Checked and holding (no finding)

- **Uncommitted `term_vt._open_pty` change (coordinator follow-up):**
  - It passes `choice`/`gateway_path` into `term_gate.resume_argv`, so the pick and the stale check survive. The label and the resolver stay the same call, so label==resume holds for the first spawn.
  - Deriving `path = argv[argv.index("--resume") - 1]` is safe: `add_session_flags` only appends (`gateway.py:131-140`), and `wrap_launcher`/`env_prefix` end with the executable.
  - The spawn gate now re-classifies the on-disk path, which is equivalent to before or stricter.
  - It does **not** fix S2: `_retry_with_fork` still re-resolves without the pick.
- **Base behaviour:**
  - `add_session_flags` is on every resume path (`_resume_argv`, the silent/model gateway branches, the `info is None` plain path).
  - `BYPASS_PERMISSIONS` stripping, the auto-mode `--settings` and the `passes_own_settings` routing are unchanged.
  - `validate`'s `resume=True` skips only the `_or_enabled()` key gate (`models.py:753`).
- **lsof scoping (`_live_port`):**
  - The pid comes only from `running_sessions()`, and `procStart` is re-checked by `_ps_lstart`.
  - 3 s timeout; one run at a time under `_LIVE_PORT_LOCK`; a miss backs off 30 s; a hit is cached by (pid, procStart).
  - Only a loopback peer whose port equals a scanned mix port is kept.
  - It triggers only on a valid custom+login first route with ≥2 candidates, or a proven absence with ≥1 mix wrapper.
- **`resume_gateway_path`:** it is only compared (`models.py:966-975`); argv uses `gateway.launcher(...)`.
- **`resume_wrapper`:** only `claude` or a scanned path is accepted.
- **No plain fallback:** a missing launch wrapper raises with `recreate`, and `resume_cmd_or_plain` returns `""` for a resolvable session.
- **No mix.json writes:** `wrapper_for`/`resume_plan` write none (`record_session` is called only from `term_vt` launch/propagate).
- **Providers:** Auggie gets `meta.wrapper=None` before the Claude-only branch (`registry.py:408`). The SPA chip renders server fields only (`app.js:2209`).
- **Daemon rows:** `term_vt._daemon_commands` (`:2076`) still passes `model=None`, which is the same input as `term_gate.resume_argv`, so they agree.
- **Tests spot-checked:**
  - `test_label_and_resume_never_disagree` is a real-path test, but static: one candidate, never live. It cannot see S1.
  - `test_every_resume_seam_uses_the_resolver` covers the upgrade row display, daemon rows and the external tier, but not `_agent_resume` or `_retry_with_fork`. That is where S1 and S2 live.
  - `test_heading_wrapper_chip_and_resume_picker` is grep-only.

## Clean fix list (folds every accepted fix)

1. **S3**: `models.resume_plan` → `validate(choice, {}, check_defaults=False, resume=True)`, plus `test_resume_choice_ignores_blocked_defaults`. (Land first; S1 depends on it.)
2. **S1**:
   - `term_vt.upgrade_candidates` uses `term_gate.resume_plan(target)` and puts `resume_wrapper` (or `resume_gateway_path` for `silent_gateway`) on the row.
   - `agent_cli._agent_resume` copies it into the `open_pty` body.
   - Add `test_upgrade_restart_keeps_live_resolved_wrapper`.
3. **S2**:
   - Add `pt.resume_base` (pre-prompt resolved argv) in `_open_pty`'s resume branch.
   - `_retry_with_fork` reuses it before falling back to `term_gate.resume_argv(sid)`.
   - Add `test_fork_retry_keeps_resume_pick`.
4. **S4** (only after user approval and a rule-6 text amendment): extend the record tie-break to or-lib with ≥2 candidates, before the configured-launcher preference. Add `test_record_breaks_or_lib_tie`. If declined, document the behaviour change in the PR.
5. **N5**: in `ext_models.resumeChoice`, force the dialog when the visible chip's `data-wrapper-path` differs from the fresh exact `w.path`. Add a page assertion.
6. **N6**: make `_head_route` stop at the first route marker and `_tail_scan_raw` keep only the latest one. Add `test_first_route_unknown_provider_is_not_skipped`.

---

## Reconciliation (main thread, 2026-12-15)

| # | Verdict | Reason | Action |
|---|---|---|---|
| S1 | confirmed | probe fails: live-resolved `claude-mine` vs post-stop `claude-mix`; restarts must reuse the pre-stop resolution (rule 6: "the same value the session heading shows") | apply as designed (after S3) |
| S2 | confirmed (by reading) | `_retry_with_fork` re-resolves and drops the pick / gateway stale check | apply as designed; the test must go red first |
| S3 | confirmed, regression vs base | resume picks must not inherit new-launch role-default checks; consistent with the `resume=True` key exemption | apply: `check_defaults=False` on the resume path only |
| S4 | confirmed; user decided | user: "it should always use the original launcher anyways". Rule 6 amended: the launch record picks within the route's class for both `mix` and `or-lib` (ahead of the configured launcher), never across classes | apply, extended to or-lib with ≥1 candidate in class: the record wins whenever its wrapper is a scanned wrapper of the route's class |
| N5 | confirmed, narrow | the chip can lag the fresh exact answer by one poll | apply: page-side dialog when the chip path ≠ fresh path; no server 409 |
| N6 | confirmed (letter of rule) | stricter reading matches the approved text; privacy unaffected | apply as designed |
| — | missed by both | none found beyond the above; tunnel red-proof remains classifier-blocked (documented) | — |

Fix order: S3 → S1 → S2 → S4 → N6 → N5. One commit; full gate after.
