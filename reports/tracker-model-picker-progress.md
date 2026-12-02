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
