# Tracker model picker — implementation progress

## S1 core
- Files: `aitracker/models.py` (new), `aitracker/config.py` (MIX_WRAPPER/MIX_MODELS/MIX_ROLES keys, MIX_FILE,
  WRAPPER_BIN_DIR, WRAPPER_CONFIG_ROOT, MIX_ROLE_IDS, MIX_ID_RE, `_v_mix_roles`), `.gitignore` (mix.json), `tests/test_models.py`.
- Tests: `TestCore.{test_env_prefix_fixed_table_order, test_env_prefix_unsets_unpicked_role_vars, test_id_re_rejects_injection,
  test_catalog_union_and_provider, test_mix_roles_validator_and_defaults, test_launch_record_roundtrip_keeps_everything_and_first_write_wins}`.
- Red: with `env_prefix`'s unset list emptied, `test_env_prefix_unsets_unpicked_role_vars` FAILS (1 failure); restored -> 6 OK.
- Green: `tests.test_models` 6 OK; `test_cr_routes`, `test_gateway`, `test_pending_config` OK.
- Deviations: ROLE ids + ID regex live in `config` (`MIX_ROLE_IDS`, `MIX_ID_RE`) so the validator and models share one copy
  (config cannot import models). `env_prefix(roles, kind, plain)` takes a per-kind table (`KIND_ENV`: plain/mix/or-lib; A1/M3).
  `record_session` has no count pruning (L8) and first write wins; `parent=` carries the /clear/fork source (H2). The MIX_ROLES
  route test is the validator unit test (the generic POST /api/config path already runs every VALIDATORS entry).

- tracker-gap check: seam = `models.env_prefix`/`record_session` (one module every launch/resume path will call) and the config keys; covers
  Claude env, or-lib env and PLAIN tables; Auggie N/A (no role-slot env: stated Claude-only decision); red without it: `test_env_prefix_unsets_unpicked_role_vars`.

## S2 discover + classify + GET /api/models
- Files: `aitracker/models.py` (classify/discover/wrapper_entry/default_wrapper/api_models, background scan thread),
  `aitracker/server.py` (`GET /api/models`, same-site, not in `_RO_GET_ALLOW`, lazy `from . import models` so the bundle 404s),
  `.claude/rules/conventions.md` (rule-6 scan exception), `tests/test_models.py`.
- Tests: `TestDiscover.{test_signature_matches_mix_and_or_not_real_claude, test_classify_roles_overridable_hard_unset_absent,
  test_alias_provider_from_api_base, test_path_with_equals_or_space_skipped, test_mix_wrapper_config_does_not_add_unsigned_path,
  test_scan_cached_and_bounded, test_api_models_shape_no_secrets}`, `TestModelsRoute.test_route_shape_ro_and_cross_site`.
- Red: with alias provider derived from the id spelling instead of api_base, and the route path renamed -> 1 FAIL + 1 ERROR; restored -> 14 OK.
- Green: `tests.test_models` 14 OK; test_cr_routes, test_page_bundle, test_gateway OK.
- Deviations: `test_validate_rechecks_only_chosen_path` and `test_live_count_exact` move to S4 (they need validate/live_count). The
  `or_key_source` / `uv` / `litellm` fields of the GET body move to S6 (nothing reads them before create/install). `or-lib` detection
  is "a line starting with `or_models`" (the plugin's lib function), so no plugin name is hard-coded (test_gateway's scrub test).
  A tracker-created wrapper's `created` flag reads `mix.json.created` (written by S6). `proxy_in_pane` is the F3 flag Config will show (S8).
- tracker-gap check (S2): seam = `models.classify/discover` + one `GET /api/models` the SPA (S8) will render; claude-mix (litellm) and the or-lib
  wrapper both classified; Auggie N/A; red without it: `test_alias_provider_from_api_base`, `test_route_shape_ro_and_cross_site`.

## S3 resume seam (+ H2 pane mix, M4, M5)
- Files: `aitracker/models.py` (`resume_argv_for`, `pane_mix`), `term_gate.resume_argv` (one line, the Tier 2 + Tier 3 + backstop seam),
  `registry.py` (`_models()` bundle-safe import; `resume_cmd` via the sidecar; `meta["mix"]` on Claude detail only), `agent_cli.py`
  daemon-row command, `term_vt.py` (`Pty.mix`, `fg["mix"]` claim, `_pane_mix`, `_propagate_mix` in the `remember_terminals` tick,
  `_daemon_commands`, 400 carries `recreate`), `.claude/rules/conventions.md` (launch/resume exception), tests.
- Tests: `TestResume.*` (10), `TestPaneMix.*` (3) in tests/test_models.py; `TestBundle.test_bundle_resume_cmd_and_meta_without_models`;
  `test_term_vt_upgrade.test_row_keys_are_the_contract` updated for the new `mix` row key (expected consequence, internal row).
- Red: seam line in `term_gate.resume_argv` reverted -> 4 FAIL (sidecar resume, missing-wrapper, resume_cmd/tier-3, /clear successor); restored -> 27 OK.
- Green: test_models, test_gateway, test_term_gate, test_term_launch, test_folder_terminal, test_term_vt_upgrade, test_resume_*, test_agent_cli_*, test_cr_routes, TestBundle.
- Deviations: A2 (missing wrapper) -> ModelError carries `.recreate=<path>` and the pty 400 returns `recreate`; the confirm-and-rebuild flow itself lands with S6/S8 (needs the template).
  `meta.mix` is detail-only (L7 documented option); `mix_name` list chip belongs to S8.
  `models` is imported lazily by term_gate and via `__import__` in registry (the bundle has no models.py).
- tracker-gap check: seam = `term_gate.resume_argv` + `registry.resume_cmd` (the only two), so Tier 2 pty, Tier 3 script, fork backstop, resume-all, upgrade restart and
  the daemon-row commands all inherit; Claude only (Auggie N/A: no roles; its `resume_argv` path is untouched); both gateways (anthropic model + OR launcher fall-through unchanged);
  red without it: `test_sidecar_session_resumes_through_wrapper_with_roles`.

## S4 launch ({wrapper, roles} on POST /api/term/pty mode=new)
- Files: `aitracker/models.py` (`validate`, `launch_argv`, `Gate`/`spawn_gate`, `live_count`, `live_sessions` in the GET body),
  `aitracker/term_vt.py` (`open_pty` gate release on every exit; new-mode branch; `_record_launch` after the shell/pty took the line;
  `_strip_env`/`_cmd_argv0`/`_argv_name`/`_wrapper_live_count`; title, gateway and startup notes skip the env prefix),
  `.claude/rules/conventions.md` (gate socket sentence), `tests/test_models.py`.
- Tests: `TestLaunch.*` (13): argv + record after spawn, rejects (8 subtests), byte-identical legacy/login path, plain unsets routing and refuses OR/alias,
  alias launchable before sync, claude-or via OR_* vars with the file untouched and no key in argv (A5), validate does no directory walk (M6),
  same-wrapper serialization (H3b), gate released on every open_pty exit, title/gateway/startup-note skip env (L11), exact live_count (L12).
- Red: PLAIN accepting any id + the new-mode branch disabled -> 11 FAIL + 2 ERROR; restored -> 63 OK. Related modules (term_vt*, folder_*, pending_pty_prompt, integration, cr_routes, gateway) green.
- Deviations: record written after spawn (L9) so `launch_argv` returns `(argv, sid, mix)`; the response `session` for a new launch stays "" (resolve_spawned latches it as today).
  H3a (the template's own start lock) belongs to S6; H3b gate is a loopback port poll, bounded 90 s, fixed 3 s hold when the wrapper's PORT is unknown.
  MIX_WRAPPER default is surfaced in GET /api/models (S2) and consumed by the SPA (S8); the server never applies it implicitly to a request without a wrapper.
- tracker-gap check: seam = `models.launch_argv` called from the single `_open_pty` new-mode branch, which feeds all three delivery paths (typed into a folder shell, deferred
  start, dedicated pty) and records once for all; resume of the same sessions already inherits via S3; Claude only (Auggie N/A: no role env), PLAIN + mix + or-lib kinds covered;
  red without it: `test_new_with_roles_argv_and_sidecar_written_after_spawn`, `test_rejects_*`.

## S5 alias sync (explicit button only)
- Files: `aitracker/models.py` (`sync_aliases`, `api_wrapper_action`, `live_panes`, FENCE_*; `catalog()` now skips a wrapper alias whose api_base is not OpenRouter),
  `aitracker/server.py` (`POST /api/models/wrapper`, `_local_caller`, read-only denied by the global POST gate, 404 on the bundle), `aitracker/term_vt.py`
  (`_wrapper_live` lists panes; `_wrapper_live_count` = its len), `.claude/rules/conventions.md` (alias-sync exception), `tests/test_models_write.py` (new).
- Tests: `TestAliases.{test_sync_writes_only_fenced_block_idempotent, test_adding_an_id_never_writes_yaml, test_sync_refuses_flow_or_duplicate_or_missing_model_list,
  test_block_entries_have_or_api_base_and_env_key, test_skips_ids_defined_outside_fence, test_refuses_unscanned_or_non_mix_path_and_symlinked_yaml,
  test_backup_kept_once_for_discovered_yaml_only, test_result_names_live_mix_sessions, test_file_changed_underneath_is_not_overwritten}`,
  `TestWrapperRoute.{test_wrapper_actions_refuse_non_local_and_bad_actions, test_sync_over_http_writes_block_and_names_live}`.
- Red: before the code 1 FAIL + 18 ERROR; with the L3 "id already outside the fence" filter removed `test_skips_ids_defined_outside_fence` FAILS; restored -> 11 OK (74 with test_models).
- Deviations: L3's "lock file" is a process lock plus an mtime/size recheck right before the rename (a lock file in the user's config dir would be one more write there).
  New: `.ai-tracker.bak` only for a yaml the tracker did not create. The provider of a wrapper alias now comes from its api_base in `catalog()` too (a local-proxy alias is never synced as OpenRouter).
- tracker-gap check (S5): seam = `models.sync_aliases` behind one `api_wrapper_action` dispatcher (S6 adds its actions there), `validate` already reads the yaml aliases it writes, so launch inherits the synced ids;
  covers the litellm `mix` kind (the only kind with a yaml; `or-lib`/plain/Auggie N/A: no proxy yaml); red without it: `test_skips_ids_defined_outside_fence`, `test_sync_writes_only_fenced_block_idempotent`.

## S6 create / recreate wrapper + LiteLLM install (A2, A5, A6, H1, H3a, L2, L4, L10)
- Files: `aitracker/models.py` (WRAPPER_TEMPLATE/YAML_TEMPLATE/HOOKS_PY, `create_wrapper`, `recreate_wrapper` + HMAC confirm token, `managed_name`, `_excl_write`,
  `_free_port`, `litellm_status`, `start_litellm_install` + background job, `_clean_env`, `key_source_line`/`or_key_source`, `api_wrapper_action` actions create/recreate/install_litellm,
  GET /api/models gains `uv`, `litellm`, `or_key_source`, per-wrapper `managed_name`; `classify` treats `set -m` as detached), `.claude/rules/conventions.md` (wrappers/install exception), `tests/test_models_write.py`.
- Tests: `TestCreate.*` (12: three files + modes + record, no tracker key/config.json in files or argv, refusals incl. dangling symlink, bin-written-last, distinct ports, 409-then-install with fixed argv + env denylist + off-request-thread,
  install needs uv/confirm and runs once, recreate tracker-created keeps edited yaml, recreate user's own needs token + recorded path, hazard flag + managed copy, GET fields no secrets, key-source metachar rejection),
  `TestTemplateRuntime.{test_template_proxy_is_detached, test_template_single_proxy_under_concurrent_start}` (the template RUN with real bash, stub litellm/claude).
- Red: before the code 19 ERROR; template with `set -m` removed -> detached test FAILS; lock acquire removed -> concurrent-start test FAILS; restored -> `tests.test_models_write` 25 OK, with test_models/test_gateway/test_page_bundle 130 OK.
- Deviations: (1) the public-source scrub (test_gateway) forbids naming the OpenRouter plugin, so the template's key line is COPIED from a scanned wrapper (`key_source_line`), not hard-coded; Create is refused when no scanned wrapper shows one.
  `or_key_source` = that presence. (2) Created wrapper defaults only the main model (`claude-opus-5-5`); tiers stay on Claude unless the picker sets them (no invented or-high/mid/low aliases). (3) L10: the bind probe is kept and named in rule 6.
  (4) Create with a confirmed missing LiteLLM writes the files and starts the install job; the wrapper itself refuses to run until it finishes. (5) No `GET` endpoint for the job; its state is `litellm.job` in GET /api/models.
- tracker-gap check (S6): seam = one template + one `_write_files` used by create AND recreate (A2 merged) and one `api_wrapper_action` dispatcher; the A6 managed copy is `create` with `managed_name`; works for both gateways (created wrapper is a `mix` kind the S4 launch and S3 resume already handle);
  Auggie N/A (no wrapper/role env); red without it: `test_template_proxy_is_detached`, `test_template_single_proxy_under_concurrent_start`, `test_no_tracker_key_in_template_files_or_launch_argv`.

## S8 SPA (picker section, Config -> Models, resume recreate, meta.mix)
- Files: `aitracker/web/ext_models.js` + `ext_models.css` (new; `window.ExtModels` = load/act/mount/confirmRecreate/actions), `ext_launch.js` (collapsed Models section in the "new" picker; `opts.mix` adds `wrapper`/`roles` only when the section was opened AND changed; 400 `recreate` string -> confirm/rebuild/retry),
  `ext_vt.js` (same 400 path in `_openVTFresh`), `ext_cr_dialogs.js` (Config -> Models tab on `serverRow`: MIX_WRAPPER select, MIX_ROLES five selects, MIX_MODELS textarea, plus ExtModels.actions: Sync, Create wrapper, managed copy, Install LiteLLM, job status polled while running), `app.js` (detail meta chip `m.mix`),
  `aitracker/models.py` (`_serves`/`_servable`: GET /api/models wrappers gain `servable`, the one predicate `validate` also uses), `tests/test_models_ui.py` (new), `tests/test_models.py`.
- Tests: `TestModelPickerPage.{test_page_has_picker_hooks, test_no_hardcoded_model_ids_or_wrappers_in_new_ui, test_every_web_js_and_the_baked_script_parse (node --check each web/*.js + the baked script)}`; `test_api_models_shape_no_secrets` asserts every `servable` id passes `validate`.
- Red: before the code `test_page_has_picker_hooks` FAILED ('mixsec' missing); green: tests.test_models_ui + test_models + test_models_write + test_page_bundle + test_cr_dialogs_config_exec + test_cr_routes 246 OK; node --check OK on all changed files.
- Deviations: server gained `servable` per wrapper so the SPA never re-derives which ids a wrapper serves (rule 5). Resume-400 recreate is wired in the in-app terminal (`_openVTFresh`) and the picker's `pickDirectory`; the external-terminal /api/term/open paths do not return this 400. Hazard note uses the S2 `proxy_in_pane` flag. No DOM-level (node) behavioural test of the picker (no jsdom in repo): untouched => no wrapper/roles keys is by construction in `get()`.
- tracker-gap check (S8): seam = one `ExtModels` module + server `servable`/`models.validate` predicate; every kind (plain/mix/or-lib/fixed) rendered from server data; Auggie N/A (no wrapper UI for it; detail `meta.mix` is null there and the chip is guarded); not host-gated; red without it: `test_page_has_picker_hooks`, parse test.

## Review fixes (fixer, 2026-12-02) — one commit "Model picker review fixes"
Source: Reconciliation table in reports/tracker-model-picker-review.md. Red = test failed before the fix; revert-red = fix reverted by scoped edit, test red again, restored.

| Finding | Test(s) | Red -> green | tracker-gap check |
|---|---|---|---|
| M-1 defaults never applied | tests/test_models_ui.py::TestPickerGet::test_open_untouched_picker_sends_displayed_default, ::test_open_picker_on_plain_option_sends_explicit_opt_out (node DOM stub); tests/test_models.py::TestLaunch::test_configured_default_applies_when_body_has_no_wrapper, ::test_empty_wrapper_opts_out_of_the_configured_default | UI: red (get() null) -> green; server default: red (argv `["claude"]`) -> green | Seam: `models.launch_argv` (server owns policy: MIX_WRAPPER+MIX_ROLES apply when the body has no `wrapper`; `wrapper:""` = explicit opt-out; unusable default or an unservable default role falls back/drops, never refuses). All `mode=new` launches go through it (picker, quick launch); login rows excluded; resume paths use the recorded launch. SPA only renders: open section sends what it shows, first option "plain claude (no wrapper)" sends `wrapper:""`. |
| M-2 plain `claude --resume` fallback | tests/test_models.py::TestResume::test_daemon_and_agent_commands_never_plain_for_missing_wrapper | red -> green | Seam: new `registry.resume_cmd_or_plain` (plain only with no launch record); used at both sites (`agent_cli.py` outside-agent row, `term_vt._daemon_commands`). |
| M-3 gate held 90 s after refusal | tests/test_models.py::TestLaunch::test_gate_released_at_once_when_launch_refused | red -> green; revert-red yes | Seam: `Gate.launched` set by `_mark_launched` at inject-ok, deferred start, `_swap_in`, `_spawn_dedicated`; `open_pty` finally releases at once when not launched (handoff only if launched). Covers new/resume/resume-all/upgrade (all via open_pty). |
| L-4 umask 077 leak | tests/test_models_write.py::TestTemplateRuntime::test_first_run_keeps_caller_umask | revert-red yes -> green | Seam: `WRAPPER_TEMPLATE` (one template; every created/recreated wrapper). |
| L-2 replayable token | tests/test_models_write.py::TestCreate::test_recreate_token_is_one_shot | red -> green; revert-red yes | Seam: `models.recreate_wrapper` via `_consume_token` (pruned used-set). Note: a tracker-created record already skips the token path, so replay only mattered for user-own wrappers. |
| L-3 Install skips notice | tests/test_models_ui.py::TestPickerGet::test_install_and_sync_copy_come_from_the_server_notice | red -> green | Seam: `ext_models.js` `run()` shows the server's 409 notice (names the exact uv command). |
| L-6 key-script owner check | tests/test_models_write.py::TestCreate::test_key_source_refuses_unsafe_lib | red -> green | Seam: `models.key_source_line` (resolves `$HOME`/`${VAR:-default}`, requires regular, uid-owned, not g/o-writable, wrapper too; WRAPPER_BIN_DIR preferred; `~` dropped). `_Create` fixture now creates the seed's lib.sh. |
| L-5 daemon inherit + close | tests/test_models.py::TestPaneMix::test_daemon_target_not_inherited, ::test_close_propagates_successor_before_kill | both red -> green | Seam: `term_vt._propagate_mix` skips `daemon` rows; `close_pty` propagates once (only when the pane has a mix) before the kill. Idle-reap path NOT changed: `_reap` runs under `_LOCK` and cannot fork ps (documented deviation). The 60 s remember-tick lag is document-only: a `/clear` followed by closing/exiting within 60 s on a non-tracker-close path (child exits on its own, idle reap) can lose the successor's record. |
| L-7 Sync wording | same source-assertion test as L-3 | red -> green | Seam: `ext_models.js` sync confirm now says the shared proxy restarts on the next launch. |
| L-1 "own session" wording | none (docs) | n/a | conventions.md rule-6 paragraph and the models.py template comment now say "own process group (bash `set -m` in an exiting subshell; parent launchd; nohup)". |

## S9 live proof — Amendment A7 (2026-12-02)
- `ANTHROPIC_MODEL=anthropic/claude-haiku-5-5 claude-mix -p ...` → rc 0, is_error false, result "ok", modelUsage `anthropic/claude-haiku-5-5`; control without "/" → ok. **Verdict: "/" accepted — alias names = OpenRouter ids; or--vendor--model fallback not needed.** Proxy was not running before; the run-started litellm (pid 3733) was stopped. No files edited.

## Config -> Models: one dedicated, grouped section (user: "have a dedicated section in the config")
- Files: `aitracker/web/ext_models.js` (`actions` replaced by `wrappers`/`catalog`/`litellm` panels over a shared `runner`; `load(cb, force, rescan)` -> `GET /api/models?refresh=1`), `aitracker/web/ext_cr_dialogs.js` (`modelsSection`: sub-headings Wrappers, Defaults, Models, LiteLLM, OpenRouter model listing; Rescan sets `mdlRescan`), `aitracker/web/ext_models.css`, `tests/test_models_ui.py` (`TestConfigModelsSection`).
- Audit: MIX_WRAPPER/MIX_ROLES/MIX_MODELS were already rendered only in the Models tab (no generic row in Server or elsewhere); a test now pins that. Default-wrapper select now offers only scanned non-plain wrappers plus "plain claude (no wrapper)".
- Red: none of the new hooks (`mixwrappers`, `refresh=1`, sub-section order) existed at HEAD (grep count 0), so the new tests fail there; green: test_models_ui + test_cr_dialogs_config_exec + test_agents_ui + test_usage_ui 44 OK; node --check on every web/*.js OK.
- Deviations: the server never sends a `missing` flag (the scan only lists wrappers that exist), so the "missing" status and Recreate button render only if `w.missing` arrives; LiteLLM version shows only if `litellm.version` is sent (it is not today). No server code changed. OpenRouter listing is a disabled placeholder, no fetch.
- tracker-gap check: seam = the one Config -> Models section on `serverRow` + `ExtModels` panels; renders only GET /api/models data (every wrapper kind, both gateways); Auggie N/A (no wrapper UI); not host-gated; red without it: `TestConfigModelsSection.{test_subsections_present_in_order, test_panels_and_actions_hooks_in_baked_page, test_old_actions_blob_is_gone}`.

## Browser check (61b2100)
Result: NOT PERFORMED. The Claude-in-Chrome extension was not connected (tabs_context_mcp and list_connected_browsers both returned "Browser extension is not connected"), so checks (a)-(d) have no browser evidence and no screenshots.
- Scratch server (python -m aitracker, PORT=8861, from the worktree) started and returned HTTP 200 on / via curl only.
- Teardown: scratch server PID 87948 killed, port 8861 confirmed free. Live 8787/8790 untouched.
- To finish: connect Chrome with the extension signed in, then rerun checks (a)-(d).

## Browser check via Playwright (61b2100)
Scratch server on port 8861 (stopped after). Playwright session via linkpage-browser-core. Screenshots: /Users/pritammondal/Documents/Projects/AIengg/link-page/LinkPage/tools/platform-playwright/.artifacts/2026-11-23T11-53-21-090Z/ (689-click, 690/692-screenshot Config -> Models, 698-screenshot classic New-session Models section).
- (a) PASS: iframe re-load of the page with error/unhandledrejection/console.error hooks: zero errors; ExtLaunch, ExtModels, ExtVT globals exist. No errors during Config/Models/Rescan/New-session either.
- (b) PASS with defect D1: headings in order Wrappers, Defaults, Models, LiteLLM, OpenRouter model listing. After Rescan: claude-mix ("mix · proxy runs inside the terminal pane") and claude-or ("or-lib · installed") listed with kind/status and paths.
- (c) PASS: Rescan re-rendered the list with no errors.
- (d) PASS in the classic UI (+ New Claude session): collapsed "Models" details; wrapper select options: plain claude (no wrapper), claude, claude-mix, claude-or; 5 role selects (plain: all disabled; claude: 5 options each; claude-mix: 8; claude-or: 4).
Defects:
- D1: On first open of Config -> Models the Wrappers block says "No wrappers found yet; the scan is still running." and stayed that way for 10+ s, although GET /api/models already returned scanning:false with 3 wrappers. Only clicking Rescan fixed it (initial load not re-polled/refreshed).
- D2: The Control Room (?ui=next) "New session" dialog (ext_cr_term.js _openDirectoryPicker -> ext_cr_dialogs directory-picker) has NO Models section; ExtModels.mount is only called by the classic picker (ext_launch.js:233). Gap vs the spec if Control Room is meant to carry the picker.
No confirm()/alert appeared. No forbidden buttons clicked.

## Browser-check defects D1-D3 fix
- D1: ext_models.js `watchScan` (bounded 20 x 1.5 s re-poll while `scanning:true`, stops when closed) wired into Config -> Models (ext_cr_dialogs.js modelsSection) and `mount`; `load` no longer caches a `scanning:true` response.
- D2: Control Room directory-picker (ext_cr_dialogs.js renderDirectoryPicker) mounts the same `ExtModels.mount` for mode `new`; ext_cr_term.js `_pickDirectory` sends `wrapper`/`roles`; 400 `recreate` -> `ExtModels.confirmRecreate` in `_pickDirectory` and `_openExternal`.
- D3: the "claude" entry was the PLAIN pseudo-wrapper; models.plain_entry now carries server-owned `label` "claude (Anthropic, per-role models)"; both SPA selects show `w.label || w.name`.
- Tests (tests/test_models_ui.py): test_scanning_true_then_false_ends_rendered_with_wrappers, test_scanning_response_is_not_cached, test_control_room_new_session_mounts_the_same_picker, test_plain_wrapper_label_is_server_owned_and_distinct. Red before (4 FAIL with fixes reverted), green after (84 ok in test_models_ui+test_models).
- tracker-gap check: seam = the single ExtModels component + server `label` on the wrapper shape; covers classic launcher, Control Room new-session, Control Room external resume, ext_vt resume (already), Config; both providers N/A (wrappers are launch-side). Red test: the four above. Restart required (baked page).

## Browser re-check (4a29af8)

Server: `unset TRACKER_AUTH; PORT=8861 python -m aitracker`, PID 94342, stopped by PID after the checks; port 8861 confirmed free.

- D1 (Config -> Models, no Rescan): PASS in Control Room (`/?ui=next`, Config button, Models nav). `claude-mix` and `claude-or` listed on open, no "scan is still running". Caveat: the classic UI (`/`) has no Config control in this build; Config is a Control Room dialog only, so the classic-side D1 could not be run.
- D3 (classic New-session -> Models): PASS. Wrapper options are exactly `plain claude (no wrapper)`, `claude (Anthropic, per-role models)`, `claude-mix`, `claude-or`. No bare `claude`.
- D2 (Control Room New session -> Models): PASS. Models section present; wrapper select has the same four options; 5 role selects follow.
- JS errors: none captured in either UI. Hooks were installed after load, so load-time errors are not covered.
- Screenshots (run dir): classic 698-703, Control Room 704-709 (under `.artifacts/2026-11-23T11-53-21-090Z/`).
- Only clicks: session open, cwd-modal/New-session open, Models summary/nav expanders, Config open. No Sync, Create, Recreate, Install, Save, or directory/launch buttons.
- Teardown: browser session `s27` closed; PID 94342 stopped; port 8861 has no listeners.

## Gaps: missing-wrapper status + LiteLLM version
- G1: `models._missing_wrappers` (models.py, called from `api_models`) emits mix.json `created` + recorded-launch wrapper paths that no longer exist, only those `recreate_wrapper` would accept (in WRAPPER_BIN_DIR, NAME_RE, not on PATH, not in the scan, de-duplicated) as `{path,name,kind:"missing",missing:true,recreatable:"auto"|"confirm"}`. SPA (ext_models.js `wrappers()`): status "missing (...)" + Recreate button calling `confirmRecreate` (same path as a failed resume; 409 token step handled there); missing entries filtered out of the picker select, catalog, and Config default-wrapper select (ext_cr_dialogs.js:2096).
- G2: `models._litellm_version` (models.py) read-only: resolve binary, find uv tool dir via `uv-receipt.toml` (<=4 levels), version from `litellm-<ver>.dist-info` dir NAME (nothing opened; symlinks refused); `litellm.version` in `litellm_status()`, already rendered by `litellm()` in ext_models.js. conventions.md rule-6 scan exception extended with exactly this read.
- Tests: tests/test_models_gaps.py (6): missing recorded/created emitted with recreatable, existing never duplicated, unrecreatable not offered, SPA excludes missing + uses confirmRecreate, version from fake uv tool dir, unknown -> null. Red before: 5 of 6 failing/erroring before any code change; green after (118 ok across test_models*, gaps). Deviation: version taken only from dist-info name (receipt has no installed version).
- tracker-gap check: seam = `api_models`/`litellm_status` server shape + single ExtModels component consumed by classic launcher, Control Room new-session and Config; providers N/A (launch-side); red test: test_models_gaps. Restart required (baked page).
