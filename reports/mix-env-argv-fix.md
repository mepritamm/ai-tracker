# Fix: model-picker launch argv runs `-u` as the command (`env: -u: No such file or directory`)

Worktree `.claude/worktrees/fix-mix-env-argv`, branch `worktree-fix-mix-env-argv`, base `personal/main` c65fcd6.
Skill: `/tracker-gap` (land at the shared seam, cover every path, ship the test that goes red).

## Contract (verbatim)

> "the wrapper created from the app isnt working, I want you to debug and fix and get everything working for me, plan -> review loops all goes with /tracker-gap and once you are ready after addressing the issues from the review get /tracker-push"

| Clause | Status |
|---|---|
| debug the wrapper launch failure | discharged by this plan (root cause confirmed, below) |
| fix | not discharged: implementation pending |
| get everything working | not discharged: the downstream chain is verified working with the corrected order (below); extra defect D2 is still to fix |
| plan → review loop through /tracker-gap | plan written; review not yet run |
| /tracker-push once review issues are addressed | not discharged |

## Root cause (confirmed)

`env(1)` stops reading options at the first `NAME=VALUE`. Everything after that is assignments and then the
command. So in `env A=1 -u B prog`, `-u` is exec'd as the program.

Repro on this machine (macOS 27.2 `/usr/bin/env`):

```
$ /usr/bin/env A=1 -u B /usr/bin/true      -> env: -u: No such file or directory   rc=127
$ /usr/bin/env -u B A=1 /usr/bin/true      -> rc=0
```

GNU coreutils `env` behaves the same way: its getopt string starts with `+`, so it stops at the first non-option.
The fix is therefore portable.

**The faulty builder:** `aitracker/models.py` `env_prefix(roles, kind="mix", plain=False)`, lines 159-181, adds
the key pair **after** the role assignments:

```python
argv = [ENV_BIN]
for v in unset:
    argv += ["-u", v]
argv += ["%s=%s" % kv for kv in sets]          # VAR=id ...
if kind in ("or-lib", "mix"):
    from . import gateway
    argv += gateway.or_key_env()               # ["-u", "OPENROUTER_API_KEY", "OR_KEY_CMD=<cmd>"]  <-- -u after an assignment
```

**When it fires:** only when all three hold: the wrapper's kind is `mix` or `or-lib`, **at least one role is picked**
(so `sets` is non-empty), and **an OpenRouter key is saved** (so `or_key_env()` is non-empty). The user's launch met
all three (5 roles on `claude-mix`, key saved). The screenshot's argv matches this shape exactly.

**Why the gate missed it:** every test that exercises the key pair uses `roles={}`:
- `tests/test_wrapper_health.py::TestKeyCmd::test_launch_and_resume_argv_carry_key_cmd_not_key`
- `test_key_cmd_is_one_line_and_folder_shell_inject_accepts_it`
- `test_pane_cmd_round_trips_the_key_cmd_for_title_and_live_count`

The role-order tests in `tests/test_models.py::TestCore` (`test_env_prefix_fixed_table_order`,
`test_env_prefix_unsets_unpicked_role_vars`) run with no key saved. No test ever **executed** the prefix. The
documented shape in rule 6 (`.claude/rules/conventions.md` line 28) has the bug written into it:
`[/usr/bin/env, (-u <VAR>)…, <VAR>=<id>…, (-u OPENROUTER_API_KEY OR_KEY_CMD=<keycmd>), <wrapper>, …]`.

### Every `/usr/bin/env` composer, and whether it is affected

| Builder | Shape | Affected? |
|---|---|---|
| `models.env_prefix` (the seam) | unsets, sets, **then** key pair | **YES (the bug)** |
| `models.launch_argv` (models.py:596). New session from the picker: `term_vt._open_pty` line 3456 | `env_prefix(...)` + `[wrapper, --session-id, sid]` | yes, through the seam |
| `models.resume_argv_for` (models.py:256, 262) | `env_prefix(...)` + `[wrapper, --resume, sid]` | yes, through the seam |
| `term_gate.resume_argv` (term_gate.py:759): PTY resume, the `--fork-session` backstop (term_vt 2728), the agent-upgrade restarts (term_vt 4673/4880), `term_launch.build_script` (term_launch 228) | `models.resume_argv_for(sid) or gateway.wrap_launcher(...)` | yes, through the seam |
| `registry.resume_cmd` / `resume_cmd_or_plain` (registry.py:211): detail `meta.resume_cmd`, agent_cli rows (agent_cli 366/370), daemon rows (term_vt 2075) | `shlex.join(models.resume_argv_for(sid))` | yes, through the seam |
| `gateway.wrap_launcher` / `launcher_argv` (gateway.py:77-86), Gateway=OpenRouter launcher | `[env, -u OPENROUTER_API_KEY, OR_KEY_CMD=…, launcher]` | no: the `-u` is first |
| `models` proxy restart (models.py:1121) | `[ENV_BIN] + or_key_env() + [path, --version]` | no |
| plain-claude path (`env_prefix(..., "plain", plain=True)`) | unsets (roles + `PLAIN_UNSET`), then sets, no key pair | no: every `-u` comes before every set |
| `fixed` kind | no key pair | no |
| `term_vt._strip_env` (term_vt.py:2362): the reader, not a builder | skips `-u X` and `X=Y` tokens in any order | unaffected, and still correct after the fix |

So **one seam, `models.env_prefix`, feeds every broken path**: picker launch, PTY resume, fork-retry, Terminal.app
resume script, `resume_cmd` copy line, agent-upgrade restarts and daemon rows. Fixing it there fixes them all.
Nothing else needs touching.

### Downstream chain, verified with the corrected order ("get everything working")

All checks were read-only or harmless. No key value was printed and no model tokens were billed.

1. **Key command plus shell quoting through the pane's shell.** I built the real `gateway.or_key_cmd()` from the main
   checkout's config and `shlex.join`ed the argv (as `_inject_argv` does). Then I ran it through `/bin/zsh -c`, with
   `OPENROUTER_API_KEY=inherited` in the environment and a probe in place of the wrapper:
   - broken order: `rc 127, env: -u: No such file or directory`, which reproduces the screenshot exactly
   - fixed order: `rc 0`. The probe saw `KEYOK` (`sh -c "$OR_KEY_CMD"` printed an `sk-or-` key),
     `ANTHROPIC_MODEL=openai/gpt-6.2-sol`, and `OPENROUTER_API_KEY` **unset**.
   - The key command is one line, so `_inject_argv` does not refuse it as an "unsafe path".
2. **The real wrapper starts.** I ran `zsh -c "<fixed argv with the 5 picked role vars> ~/.local/bin/claude-mix --version"`
   and got `rc 0`, `2.1.346 (Claude Code)`. The proxy was already owned and up to date, so it was not restarted.
3. **Key source.** `~/.local/bin/claude-mix` is the user's **hand-made** wrapper. It is not in `mix.json.created`
   (only `claude-mine`, template 2, port 4011, is). It reads the key through openrouter-poc `lib.sh` `or_key()`,
   which honours `OR_KEY_CMD`. A cold start would therefore get the key. The tracker template 2 (`claude-mine`)
   reads `${OR_KEY_CMD:-$KEYCMD_DEFAULT}` directly.
4. **Proxies and aliases.** `127.0.0.1:4010` (claude-mix) and `:4011` (claude-mine) are both listening, and
   `/health/readiness` returns 200 on each. `GET /v1/models` (master.key auth, free) on both lists all four picked
   ids: `openai/gpt-6.2-sol`, `openai/gpt-6.1-terra`, `deepseek/deepseek-v4-pro-0813`,
   `deepseek/deepseek-v4.1-flash-1017`. The fenced alias block is present in both yamls.

So after the ordering fix the full launch path works. The only further defect found is D2.

### Extra defect D2: the Upgrade backup is scanned as a wrapper

- **Evidence.** `~/.local/bin/claude-mine.ai-tracker.bak` exists as `-rwxr-xr-x`. `models.upgrade` (models.py ~1699)
  writes it with `_excl_write(bak, …, 0o755)` into the bin dir, which is on PATH and is `WRAPPER_BIN_DIR`.
  `models._scan` (models.py:420) classifies every executable `#!` file in the scanned dirs, so the backup becomes a
  pickable `mix` wrapper.
- **It has already been acted on.** `aitracker/mix.json` `synced` holds a key for
  `/Users/pritammondal/.local/bin/claude-mine.ai-tracker.bak`, so the auto-sync ran on it. It shares
  `~/.config/claude-mine` with the real wrapper, so the same yaml was synced twice.
- **Impact.** The backup is a stale template-1 launcher. It appears in the New-session picker and in Config → Models,
  and launching it starts the old template against the shared config dir and port. Any extra `proxy_cycle`/sync
  bookkeeping is keyed on a path the user never chose.
- **Repro.** Run Upgrade on a created v1 wrapper, then `models.discover(refresh=True, wait=True)`. The scan result
  contains `<bin>.ai-tracker.bak`.

## Plan

### Step 1: the seam fix (`aitracker/models.py`, `env_prefix`)

Signature unchanged: `env_prefix(roles, kind="mix", plain=False) -> list[str]`. Emit the key pair **between the
unsets and the assignments**:

```python
argv = [ENV_BIN]
for v in unset:
    argv += ["-u", v]
if kind in ("or-lib", "mix"):
    from . import gateway       # the saved key reaches only wrappers that read OR_KEY_CMD
    # env(1) stops reading options at the first NAME=VALUE: every -u (this pair's included) precedes every assignment
    argv += gateway.or_key_env()     # ["-u", "OPENROUTER_API_KEY", "OR_KEY_CMD=<cmd>"] or []
argv += ["%s=%s" % kv for kv in sets]
return argv
```

Also update the docstring shape to
`[/usr/bin/env, (-u VAR)..., (-u OPENROUTER_API_KEY OR_KEY_CMD=cmd), VAR=id...]` and state the ordering rule.

Why this shape:
- It is a two-line move.
- The `-u OPENROUTER_API_KEY` / `OR_KEY_CMD=` pair stays contiguous, so the existing adjacency assertion in
  `test_launch_and_resume_argv_carry_key_cmd_not_key` (line 96) keeps passing unchanged.
- `or_key_env()` already has its own `-u` before its own assignment.
- No change is needed to `gateway.or_key_env`, `wrap_launcher`, the models.py:1121 restart, `_strip_env`, the
  readers, or any caller.

**Records already on disk need no migration.** `mix.json` stores only `wrapper` and `roles`; resume rebuilds the argv
through `env_prefix`. Sessions that failed this way were recorded at launch (the line was typed), but no transcript
exists for them, so nothing will try to resume them.

### Step 2: D2 (`aitracker/models.py`, `_scan`)

In the `for e in it:` loop, skip backups before reading:

```python
if e.name.endswith(".ai-tracker.bak"):
    continue                     # models.upgrade's one-time copy of a created wrapper: never a launcher
```

This makes the existing backup on disk invisible at once. No file is deleted: rule 6 forbids the tracker deleting a
wrapper. The stale `mix.json.synced[<bak>]` key becomes inert, because sync only iterates scanned wrappers. Leave it;
do not add a pruning pass. Keep `upgrade`'s `0o755` mode, so `mv x.ai-tracker.bak x` still restores a runnable file.

### Step 3: docs (rule 6 text)

In `.claude/rules/conventions.md` line 28 (the "model picker launch and resume" exception), replace the shape with:

`[/usr/bin/env, (-u <VAR>)…, (-u OPENROUTER_API_KEY OR_KEY_CMD=<keycmd>), <VAR>=<id>…, <wrapper>, --session-id <uuid4> | --resume <sid>]`

Then add one clause after it: "every `-u` precedes every assignment, because env(1) stops reading options at the first
`NAME=VALUE`". No other sentence in that paragraph changes.

The README has no copy of the shape (checked: no `/usr/bin/env`, `(-u`, `OR_KEY_CMD=` in README.md), so no README
edit is needed. `reports/wrapper-health-plan.md` line 300 and `reports/tracker-model-picker-critique.md` line 142 are
historical records: leave them.

### Sequencing

1. Tests first (Tests §), run red on c65fcd6.
2. Step 1, then the env tests go green.
3. Step 2, then the D2 test goes green.
4. Step 3.
5. `unset TRACKER_AUTH; make check`. Run one module per process if OOM-killed; `test_models` and
   `test_wrapper_health` are the hot ones.
6. This is a server-side Python change (no `web/` edit). The running background service picks it up only after a
   restart: `make serve` from the primary checkout after `/tracker-push`. Say so in the report.
7. Commit, `/branch-sync`, push, `/tracker-push`.

## Tests

All new tests live in **`tests/test_wrapper_health.py`**, in class `TestKeyCmd`, whose `_Create` fixture saves a
`SENTINEL` key, so the key pair is present.

**Module-level helper (one structural assertion, reused everywhere):**

```python
def assert_env_options_first(tc, argv):
    """env(1) stops reading options at the first NAME=VALUE: no `-u` may follow an assignment."""
    if not argv or os.path.basename(argv[0]) != "env":
        return
    i, assigned = 1, False
    while i < len(argv):
        a = argv[i]
        if a == "-u":
            tc.assertFalse(assigned, "`-u` after an assignment: %r" % argv); i += 2
        elif "=" in a and not a.startswith("-"):
            assigned = True; i += 1
        else:
            break
```

1. **`test_env_prefix_options_before_assignments_with_roles`** (RED on c65fcd6).
   - Set up `orw = self.wrapper("claude-or", OR_TEXT)` and `mix = self.wrapper("claude-mix", MIX_TEXT)`, then
     `models.discover(refresh=True, wait=True)`.
   - For `path in (orw, mix)` with `roles = {"main": "a/b", "implementer": "c/d"}`, run `assert_env_options_first` on
     each of:
     - `models.launch_argv({"wrapper": path, "roles": roles})[0]`
     - after `models.record_session(sid, path, roles)`: `models.resume_argv_for(sid)`,
       `term_gate.resume_argv(sid)` and `shlex.split(registry.resume_cmd(sid, None))`
   - Also check `models.env_prefix(roles, "plain", plain=True)` and the Gateway=OpenRouter path
     `gateway.launcher_argv(gateway.OPENROUTER)`, with `config.OPENROUTER_LAUNCHER` patched as
     `test_gateway_launcher_argv_sites` does. Both are already correct; they are regression guards for every composer.
   - Use only roles that the fixture wrapper's `classify` marks pickable (check `MIX_TEXT`/`OR_TEXT` in
     `tests/test_models.py`). If `validate` rejects a role, use the ones `test_env_prefix_fixed_table_order` uses.
2. **`test_env_prefix_executes_under_real_env`** (RED on c65fcd6: rc 127, stderr `env: -u: No such file or directory`).
   - Take `argv = models.launch_argv({"wrapper": mix, "roles": roles})[0]` and replace everything from the wrapper on
     (`argv[:-3]`) with `[sys.executable, "-I", "-c", "import os,json;print(json.dumps({k: os.environ.get(k) for k in ('ANTHROPIC_MODEL','OR_KEY_CMD','OPENROUTER_API_KEY')}))"]`.
   - Run it with `subprocess.run(..., env={"PATH": "/usr/bin:/bin", "OPENROUTER_API_KEY": "inherited"})`.
   - Assert: `rc == 0`; `ANTHROPIC_MODEL == "a/b"`; `OR_KEY_CMD == gateway.or_key_cmd()`;
     `OPENROUTER_API_KEY is None`; `SENTINEL` not in stdout.
   - Then run it again through a shell: `["/bin/sh", "-c", shlex.join(prefix + probe)]`. This is the
     `_inject_argv` typing path and proves the quoting survives.
3. **D2: `test_scan_skips_upgrade_backup`.** Put it in `TestKeyCmd`'s file next to
   `test_upgrade_v1_in_place_keeps_yaml_hooks_master` (line 284), reusing its setup. After the upgrade creates
   `binp + ".ai-tracker.bak"`, run `models.discover(refresh=True, wait=True)` and assert no scanned entry's `path`
   ends with `.ai-tracker.bak`. RED on c65fcd6.
   - Simpler alternative if the upgrade fixture is heavy: write an executable copy of `MIX_TEXT` at
     `<WRAPPER_BIN_DIR>/claude-x.ai-tracker.bak` and assert it is not scanned.

**Existing tests that must stay green unchanged:**
- `test_launch_and_resume_argv_carry_key_cmd_not_key`: the pair stays adjacent.
- `TestCore.test_env_prefix_unsets_unpicked_role_vars`: no key in that fixture, so the exact equality is unchanged.
- `test_title_gateway_and_startup_note_skip_env_prefix`: `_strip_env` is order-agnostic.

**Prove red:** run the three new tests on c65fcd6 (before Steps 1-2); they fail. Apply the fix; they pass. Then
revert only the `env_prefix` hunk and watch tests 1-2 go red again. Revert with a scoped Edit, never `git stash`.

## Risks

- **Risky spot.** Anything that parses a pane's typed command by **position** (e.g. "the token after the last `-u`").
  Checked: the only reader is `term_vt._strip_env`, which is order-agnostic; `_argv_name`, `_cmd_argv0` and
  `_wrapper_live` all go through it; and the agent_cli/daemon rows only display the string. Fallback: if the review
  finds a positional reader, make it use `_strip_env`, not a second parser.
- **`or_key_env()` order dependency.** Step 1 relies on `or_key_env` emitting its `-u` before its own assignment.
  Test 1's helper pins that for every caller, so a future reorder in `gateway` goes red.
- **D2 scope.** Skipping by suffix hides a user's own file only if it is literally named `*.ai-tracker.bak`, a name
  only the tracker writes. That is acceptable.
- **Live service.** The fix is invisible until the background service restarts with the new code. Until then, a
  launch with picked roles and a saved key still fails. Workaround until then: launch with no roles picked, or use
  Gateway=OpenRouter.

## Open decisions (for the user)

1. **Fold D2 into this branch?** It is the same subsystem and a one-line fix, and it makes "everything working" true
   in the picker (the stale `claude-mine.ai-tracker.bak` launcher disappears). Recommended: yes, same branch
   (rule 9). Overrule if you want this PR to be the ordering fix only.
2. **Move the pair vs. split it.** I move the `-u OPENROUTER_API_KEY OR_KEY_CMD=…` pair as a unit, ahead of the role
   assignments. The alternative is to change `gateway.or_key_env()` to return `(unset, set)` and merge each into its
   group. It is cleaner in theory, but it touches `wrap_launcher` and the proxy restart, which are not broken.
   Recommended: the move.

## Implementation evidence

Tests added in `tests/test_wrapper_health.py` (helper `assert_env_options_first`). Red = run on c65fcd6 source with the
tests in place and the fix not yet applied (models.py unchanged); green = after the fix.

| Test | Red (before fix) | Green |
|---|---|---|
| `TestKeyCmd.test_env_prefix_options_before_assignments_with_roles` | `AssertionError: True is not false : `-u` after an assignment: ['/usr/bin/env', '-u', 'OR_MODEL_HIGH', ..., 'OR_START_MODEL=vendor/new-model', ...` | pass |
| `TestKeyCmd.test_env_prefix_executes_under_real_env` | `AssertionError: 127 != 0 : env: -u: No such file or directory` | pass |
| `TestUpgrade.test_scan_skips_upgrade_backup` | `AssertionError: ['.../bin/claude-old.ai-tracker.bak'] is not false` | pass |

Decisions applied: key pair moved as a unit before the assignments (`gateway.or_key_env` untouched); D2 folded in;
rule-6 shape text fixed in `.claude/rules/conventions.md`.
