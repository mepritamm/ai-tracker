# Bob rename — in-repo implementation log

Branch: `chore/bob-rename` in `.claude/worktrees/bob-rename` (base `personal/main` @ 7ba524e).
Scope: the in-repo half only. No tests/gates were run (per instruction), nothing was pushed, and
no out-of-repo step was performed. The out-of-repo steps are in `reports/bob-rename-runbook.md`.

## What changed

- `git mv aitracker bob`; every import, `sys.modules` name, `-m` invocation, test path and doc
  path followed. `pyproject.toml` is `name = "bob"`, scripts `bob = "bob.cli:main"` plus the
  deprecated `ai-tracker = "bob.cli:main"` alias, `packages = ["bob"]`, version path
  `bob/__init__.py`. `scripts/bundle.py` builds `dist/bob.py`; `Makefile` uses `python3 -m bob`.
- Env vars: `config.env(name)` reads `BOB_<name>` then legacy `TRACKER_<name>`; every package
  read was converted (config, cli, server, models, schedule, term_launch, term_run, tindex,
  util, providers, update). `config._env_initial` preserves the legacy value for the
  TERM_APP/TERM_ALLOW mirror. `AITRACKER_*` internals became `BOB_*`. `schedule._svc_env`
  copies non-secret `BOB_*` and legacy `TRACKER_*`; `models._ENV_DENY` strips both auth names.
- `config.migrate_state()` + `bob --migrate-state`: moves the state files from the sibling
  `aitracker/` dir (never overwriting, never following symlinks, modes preserved), moves
  `gateway-settings/` with `os.replace` and leaves the old path as a symlink, then re-bakes
  every `mix.json` `created` wrapper via `models._upgrade_created()` (new `@KEYCMD@`, one-time
  `.ai-tracker.bak`). `tindex.SCHEMA` 2→3 and `usage_acc._SCHEMA_VERSION` 3→4 force a cache
  rebuild so absolute plan/artifact paths are re-derived.
- `models.wrapper_for_settings_path` accepts the legacy gateway-settings paths in both the
  old package dir and the old repo dir (jobs' `respawnFlags` are strings from before the move).
- `schedule.py`: labels `com.bob.{pending,server}`; install/reinstall boots out and deletes
  legacy `com.aitracker.*` plists when present. Makefile tunnel guard accepts
  `${BOB_AUTH:-$TRACKER_AUTH}` and passes it to the child as `BOB_AUTH`.
- `hooks/drain-notes.py`: reads `bob/port`, `bob/token`, `bob/drain.log`, falling back to
  `aitracker/`; auth is `BOB_AUTH` then `TRACKER_AUTH`.
- Skills: `tracker-gap` → `bob-gap` (git mv); `bob-push` and `bob-add-contributor` were
  untracked/ignored in the primary checkout, so their current content was copied into the
  worktree under the new names and updated. They were force-added during implementation, then
  untracked again in review fix B-H1 (`git rm -r --cached`): they stay local-only, and
  `.gitignore` points at the `bob-*` skill dirs (and keeps the untracked pre-rename dirs
  ignored). `fix-flags` keeps
  its name; `resolve.py` finds `bob/flags.json` and `bob/deeplink_errors.json` with legacy
  fallbacks.
- UI/docs: page title and brand strings are "Bob - The Builder"; README heading, CLAUDE.md,
  AGENTS.md, `.claude/rules/conventions.md` and `docs/` were updated (including the new
  deep-link-errors, repo-plan and index-rollup notes). README notes the env-prefix change
  without spelling the legacy prefix.
- Kept verbatim: `TRACKER_LINE_PREFIX = "[ai-tracker note] "`, the
  `# >>> ai-tracker aliases` / `# <<< ai-tracker aliases <<<` fence markers, and the
  `.ai-tracker.bak` names. `from_tracker` (a data-shape field) is unchanged.
- Tests: added `tests/test_bob_rename.py` (env fallback + migration: mode preservation,
  no-overwrite, symlink skip, gateway-settings dir move/symlink, missing old dir).
- `reports/bob-rename-runbook.md`: the post-push out-of-repo steps.

## Leftover-grep result

Command (tracked files, `reports/` excluded):

```
git grep -niE 'aitracker|ai-tracker|TRACKER_|com\.aitracker|tracker-(push|gap|add-contributor)'
```

137 hits, all in the allowlisted contracts. Per-file counts:

| Hits | File | Why it stays |
|---|---|---|
| 28 | `tests/test_term_notes.py` | `TRACKER_LINE_PREFIX` + `[ai-tracker note]` bytes |
| 5 | `tests/test_bob_rename.py` | legacy env names and the `aitracker` dir name, used as fixtures to prove the fallback/migration |
| 13 | `bob/models.py` | `ai-tracker aliases` fence markers, `.ai-tracker.bak`, legacy gateway-settings shim, `TRACKER_AUTH` in `_ENV_DENY` |
| 11 | `tests/test_tracker_lines.py` | `TRACKER_LINE_PREFIX` + `[ai-tracker note]` bytes |
| 9 | `bob/config.py` | `LEGACY_ENV_PREFIX = "TRACKER_"`, the `env()` fallback, `aitracker` legacy dir in `migrate_state` |
| 7 | `hooks/drain-notes.py` | `aitracker/` fallback paths + `TRACKER_AUTH` fallback |
| 7 | `bob/schedule.py` | `com.aitracker.{pending,server}` legacy labels + `TRACKER_*` plist env fallback |
| 6 | `tests/test_wrapper_health.py` | `.ai-tracker.bak` |
| 5 | `tests/test_plans.py` | `[ai-tracker note]` bytes |
| 5 | `.claude/skills/fix-flags/resolve.py` | legacy `aitracker/` fallbacks for flags and deep-link errors |
| 4 | `tests/test_models_write.py` | fence markers + `.ai-tracker.bak` |
| 4 | `tests/test_integration.py` | `TRACKER_LINE_PREFIX` |
| 4 | `tests/test_drain_hook.py` | `TRACKER_LINE_PREFIX` |
| 4 | `.claude/rules/conventions.md` | legacy labels, fence/bak contracts, `TRACKER_LINE_PREFIX`, `TRACKER_AUTH` |
| 3 | `tests/test_selfcheck.py` | `TRACKER_LINE_PREFIX` |
| 3 | `Makefile` | `TRACKER_AUTH` fallback in the tunnel guard (F7) |
| 3 | `bob/term_notes.py` | `TRACKER_LINE_PREFIX` |
| 2 | `pyproject.toml` | the `ai-tracker` console-script alias |
| 2 | `bob/util.py` | `TRACKER_LINE_PREFIX` name + `[ai-tracker note]` bytes |
| 2 | `bob/server.py` | `TRACKER_LINE_PREFIX` |
| 2 | `bob/providers/claude.py` | `TRACKER_LINE_PREFIX` |
| 1 | `tests/test_bg_gateway_settings.py` | `.ai-tracker.bak` |
| 1 | `README.md` | the `ai-tracker aliases` fence marker |
| 1 | `hooks/pre-commit` | unsets legacy `TRACKER_AUTH` so the fallback can't turn the gate into blanket 401s |
| 1 | `bob/web/ext_models.js` | `.ai-tracker.bak` |
| 3 | `.gitignore` | ignores the legacy `aitracker/` dir (the migration leaves a symlink there) and the untracked pre-rename skill dirs |
| 1 | `.claude/skills/fix-flags/SKILL.md` | documents the legacy `aitracker/flags.json` fallback |

No functional `aitracker` import, `ai-tracker` command, `com.aitracker` label, or old skill
name remains outside those contracts. `test_tracker.py` (the file name) was restored after the
mechanical `tracker.py` → `bob.py` pass; the bundle is `dist/bob.py`.

## Notes / deviations

- `bob-push` and `bob-add-contributor` were untracked (gitignored) in the primary checkout, so
  a literal `git mv` was impossible; they were copied from the primary checkout into the
  worktree under the new names. They were force-added at first, then untracked again in review
  fix B-H1: their content (including `example-org/ai-tracker`, not the mechanical
  `example-org/bob`) stays local-only under the `.gitignore`d names. Their `.bak` files were
  not copied.
- `.gitignore` also keeps root-anchored `/flags.json` and `/titles.json` (stale state from the
  old single-file layout exists at the repo root) and `aitracker/` (the migration leaves the
  gateway-settings symlink there). The state patterns are scoped to `bob/`.
- `resolve.py` also prefers `bob/flags.json` now (the old skill looked at a stale repo-root
  `flags.json` first); this was needed for the renamed layout.
- `models._legacy_gateway_settings_path` matches the per-wrapper settings filename under
  either old package-dir name (`aitracker`/`bob`) in any checkout or sibling clone, because
  a job's `respawnFlags` is a string captured when the job started.
- No test suite, `make check`, `make bundle`, `--selfcheck`, `make serve`, `git push`, or any
  out-of-repo command was run. Syntax was checked with `ast.parse` only (286 Python files,
  no errors).
## Fix round 1 (code)

Applied the reconciled "Code agent" list (reviews A/B). No tests/gates were run; the test cases
named below were written, not executed.

- **B-H1** `.claude/skills/bob-push/SKILL.md:19`, `.claude/skills/bob-add-contributor/SKILL.md:3,15,43`
  (`example-org/bob` → `example-org/ai-tracker`); `git rm -r --cached` on both skill dirs (now
  untracked + gitignored). Impl log's force-added wording corrected above.
- **F1** `bob/models.py:2472` (shared `_check_created_bin` sha/regular-file guard, also used by
  `upgrade_wrapper` at `:2525`), `:2581` (guard in `_upgrade_created`), `:2584-2600` (unchanged
  bytes → no wrapper write, record refreshed). Tests `tests/test_bob_rename.py:147-193`.
- **F2** `bob/cli.py:264` (`AITRACKER_SERVICE_PID` counts as in-service); test
  `tests/test_service.py:369`.
- **F3** `bob/schedule.py:418-434` (`_read_legacy_svc_plist` + `svc_baked` fallback); test
  `tests/test_service.py:215`.
- **F4** `bob/schedule.py:111-127` (legacy opt-out path; `_set_optout(False)` removes it) and
  `:266` (`autoinstall_once`); test `tests/test_pending_schedule.py:191`.
- **F5** `bob/config.py:1191-1205` (live-listener refusal via either `port` file) and `:1163-1183`
  (`index.db*` dropped from `_STATE_FILES`); tests `tests/test_bob_rename.py:117,131`.
- **F7** `bob/config.py:1245-1254` (relative `../bob/gateway-settings` symlink + repair branch);
  test `tests/test_bob_rename.py:105`.
- **F9** `bob/schedule.py:35-50` (`_remove_legacy_jobs` label/bootout split), `:183` and `:219`
  (scheduler install/uninstall own the legacy pending label), `:356` and `:391-397` (service
  install/uninstall own the legacy server label; bootout deferred in-service); tests
  `tests/test_service.py:133-155`.
- **F10** `bob/schedule.py:307-308` (`BOB_SERVICE_PID`/`TRACKER_SERVICE_PID` never baked);
  test `tests/test_service.py:62`.
- **F11** `bob/config.py:1218-1219` (bundle/no-`__init__.py` no-op); test
  `tests/test_bob_rename.py:138`.
- **F12** `.claude/rules/conventions.md:17` (CLI-only state-migration exception, reconciled with
  F1/F5/F7).
- **F13** `bob/schedule.py:184` (delete `ai-tracker\pending` on a Windows install); test
  `tests/test_pending_schedule.py:129`.
- **F14** `hooks/pre-commit:15` (legacy branch runs `tracker.py` again).
- **F15** `bob/config.py:18-24` (`env()` docstring records the empty-value semantics).
- **F16** `.gitignore:39-41` (un-anchored `config.json`, `token`, `gateway-settings/` safety net).
- **B-L1** `.gitignore:37` (`bob/*.lock`).
- **B-L2** `bob/web/ext_zzz_help.js:1817`, `bob/help_content.py:529,915-930`, `bob/web/app.js:2445`
  ("Bob" as the product name; the two test pins updated with it).
- Not applied: **F6** (superseded by B-M1's runbook reorder), **F8** (rejected as overengineered;
  F5's live-listener guard rules out the concurrent writer).

## Gate regression round

Pre-push gate was red on 8 cases at HEAD `402188d`. Verdicts (**expected** = rename consequence,
test expectation updated; **wrong** = code/test bug fixed). No test was loosened to pass.

1. `tests/test_integration.py::TestBundle::test_bundle_is_syntactically_valid_and_self_contained`
   — **wrong (bundler)**. The rename added `cli.py --migrate-state` with a function-level
   `from . import models`; `strip_module` only removes top-level imports, so `dist/bob.py` still
   carried a relative import. `scripts/bundle.py` now rewrites that guarded block to
   `models = None` (the same standalone outcome) and asserts the source text is still present.
2. `tests/test_integration.py::TestBundle::test_bundle_readonly_gate_does_not_break_local_callers`
   — **expected (stale test isolation)**. `config.env()` falls back to legacy `TRACKER_*` and the
   gate shell exports `TRACKER_NO_BROWSER=1`; the renamed test only cleared `BOB_NO_BROWSER`.
   Restored the legacy-prefix pops (`TRACKER_NO_BROWSER`, `TRACKER_SERVICE_PID`,
   `AITRACKER_SERVICE_PID`) the old test had.
3. `tests/test_page_bundle.py::TestBundleAccounts::test_bundle_searches_without_an_index`
   — **expected**. The plan names the bundle `dist/bob.py`, so the test now imports `bob`;
   `import tracker` was a leftover from the `dist/tracker.py` name.
4. `tests/test_service.py::CliTest::test_cli_service_flags` — **expected (test isolation)**.
   `cli.main()` reads `config.env("NO_BROWSER")`, which falls back to `TRACKER_NO_BROWSER`; the
   gate env sets it. `CliTest._main` now pops both prefixes. The assertion is unchanged.
5. `tests/test_term_vt.py::TestRealCapturedStreams::test_vim_capture_renders_the_file_and_the_edits`
   — **expected**. Commit `402188d` updated the assertion to `# Bob - The Builder`, but the
   captured fixture `tests/fixtures/vt_vim.bin` still held the old README bytes; the fixture's
   two title occurrences now match a fresh capture of the renamed README.
6. `tests/test_term_vt.py::TestRetryWithFork::test_feeds_a_visible_note_into_the_new_screen`
   — **expected**. Base `7ba524e` passes: the longer `[ai-tracker]` prefix wrapped the note on
   word boundaries; the shorter `[bob]` prefix wraps mid-word at 80 columns, which is correct
   terminal behaviour. The assertion now compares whitespace-insensitively, so it still proves
   the full note rendered, just not where the wrap fell. Base-check worktree removed non-force.
7. `tests/test_tindex.py::IndexAvailabilityTest::test_index_lives_beside_the_package_and_out_of_git`
   — **expected**. The package dir moved, so the gitignore entry is `bob/index.db*`; the test now
   asserts that exact token, so it still fails if the entry is removed.
8. `tests/test_wrapper_health.py::TestSuiteHermetic::test_suite_never_reads_the_real_config_json`
   — **wrong (pre-existing test-isolation bug, exposed by the selfcheck)**. The same failure
   reproduces on pristine `7ba524e`. `TestTermRendererConfigDefault` called
   `importlib.reload(config)`, re-running `config.py` in place and resetting `CONFIG_FILE` from
   `tests/__init__.py`'s temp redirect back into the package dir — so later tests in the
   selfcheck's single process read the real `bob/config.json` (API key). It now execs
   `config.py`'s source into a throwaway namespace, preserving the env-parsing coverage without
   mutating shared module state. No real config was opened or printed.

Verification: the 8 cases pass (`Ran 8 tests … OK`); `python3 -m bob --selfcheck` passes.