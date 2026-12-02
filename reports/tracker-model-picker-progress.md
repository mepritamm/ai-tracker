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
