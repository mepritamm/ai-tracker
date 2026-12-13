# Fix: model-picker launch argv runs `-u` as the command (`env: -u: No such file or directory`)

Worktree `.claude/worktrees/fix-mix-env-argv`, branch `worktree-fix-mix-env-argv`, base `personal/main` c65fcd6.
Skill: `/tracker-gap` (land at the shared seam, cover every path, ship the test that goes red).

## Contract (verbatim)

> "the wrapper created from the app isnt working, I want you to debug and fix and get everything working for me, plan -> review loops all goes with /tracker-gap and once you are ready after addressing the issues from the review get /tracker-push"

| Clause | Status |
|---|---|
| debug the wrapper launch failure | discharged by this plan (root cause confirmed, below) |
| fix | discharged: implemented (80914ae) and F2 applied |
| get everything working | not discharged: the downstream chain is verified working with the corrected order (below); extra defect D2 is still to fix |
| plan → review loop through /tracker-gap | discharged: plan, one review, reconciliation done |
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

## Adversarial review

Reviewer: separate opus agent, told to assume the implementer's report is false. Reviewed commit 80914ae (head) on
base c65fcd6, using `git show 80914ae -- <file>`, grep and sed ranges only. No file was edited except this section.

### Verdict

**The fix holds.** The defect lives in one builder (`models.env_prefix`), every launch and resume path reaches it, and
the reorder fixes all of them. No other composer can put `-u` after an assignment. No consumer parses the prefix by
position. All three new tests go red on the reverted source for the right reason. The findings below are about
evidence and test strength. None of them is a code defect in the fix.

### What was checked (attack surface)

| Attack | Result |
|---|---|
| Another `/usr/bin/env` composer with `-u` after an assignment | None. `grep ENV_BIN\|/usr/bin/env\|or_key_env\|wrap_launcher\|launcher_argv` finds only: `models.env_prefix` (fixed), `gateway.wrap_launcher` (gateway.py:80, `[env] + or_key_env() + [path]`, no assignments), and the proxy restart (models.py:1122, `[ENV_BIN] + or_key_env() + [path, --version]`, no assignments). |
| Paths that bypass the seam | None. `term_vt` new-session (term_vt.py:3456) uses `models.launch_argv`, which uses `env_prefix`. `models.resume_argv_for` (models.py:257/263) feeds `term_gate.resume_argv` (term_gate.py:759) and `registry.resume_cmd` (registry.py:218). `term_launch.build_script` (term_launch.py:228), the agent_cli restarts and the daemon rows (`agent_cli.py:370`, `term_vt.py:2075`, through `registry.resume_cmd_or_plain`) all go through those two. |
| SPA builds or edits the command | No. No `web/*.js` file contains `/usr/bin/env`, `OR_KEY` or a `-u` literal. It only shows the server's string. |
| Positional parsers broken by the new order | None. `term_vt._strip_env` (term_vt.py:2362) skips any run of `-u X` and `NAME=VALUE` in any order. `_cmd_argv0`, `_argv_name` and `_wrapper_live` use it. `test_pane_cmd_round_trips…` stays green. |
| Existing tests pinning the old order | None. `tests/test_models.py` TestCore runs with no key saved. `test_wrapper_health.py:149` checks only that `-u OPENROUTER_API_KEY` sits directly before `OR_KEY_CMD=`, and that pair is moved together. `:464` is the proxy restart. `python -m unittest tests.test_wrapper_health tests.test_models`: 117 tests, OK. |
| Tests reach the live path | Yes. Test 1 drives `models.launch_argv`, `resume_argv_for`, `term_gate.resume_argv` and `registry.resume_cmd`. I confirmed with an instrumented temp copy that the resume legs return a real env argv carrying `OR_KEY_CMD` and the role vars, so they are not vacuous. Test 2 runs the real `/usr/bin/env` directly and through `/bin/sh -c shlex.join(...)`, which is the typed-into-a-shell path that `_inject_argv` uses (term_vt.py:2157). |
| Revert check, done independently | I extracted `git archive HEAD` to a temp dir and reverse-applied only the models.py hunk. All three tests failed. Test 1: "`-u` after an assignment". Test 2: `127 != 0 : env: -u: No such file or directory`, the user's exact symptom. Test 3: `['…/bin/claude-old.ai-tracker.bak'] is not false`. Temp dir removed. |
| `.ai-tracker.bak` skip | Right place. `_scan` (models.py:433) is the only enumerator. `MIX_WRAPPER` only selects among scanned entries. `_SAFE_NAME_RE` allows dots, so before the fix the backup really was classified as `mix`, with the same `config_dir` and port. The auto-sync todo (models.py:686) iterates `_cached()` scan results, so excluding the backup from the scan also stops it from being synced and cycled. `litellm.yaml.ai-tracker.bak` lives in the config dir, not on PATH. |
| Shell quoting and wrapper reading `OR_KEY_CMD` | OK. `shlex.join` single-quotes the `OR_KEY_CMD=…` element, and `_inject_argv` waits for the prompt, so ZLE/readline is in raw mode and no canonical-line limit applies. Template 2 reads `${OR_KEY_CMD:-$KEYCMD_DEFAULT}` (models.py:1419). The user's `claude-mix` reads it through lib.sh `or_key()` (report §Downstream 3). Test 2 proves that `OPENROUTER_API_KEY` is unset and `OR_KEY_CMD` arrives byte-exact. |

### Findings

**F1 (Medium, process/evidence): the gate result and SHAs are not recorded, and the contract table is stale.**
- Defect: the `## Implementation evidence` section (reports/mix-env-argv-fix.md:273-285) records only the 3 new tests. It has no full `make check` result and no head/base SHA pair, which rule 5 requires on every gate result. The `## Contract` table (lines 10-16) still says "fix: not discharged" and "review not yet run". Repro: `grep -n 'selfcheck ok' reports/mix-env-argv-fix.md` finds only the plan's instruction, no result.
- Fix direction: run the full gate and record it. Do not change any code for this.
- Way: `git fetch personal`, then `/branch-sync` if the branch is behind, then `unset TRACKER_AUTH; make check`. Run one module per process if it is OOM-killed (`Killed: 9`); the known flaky `term_vt` backstop passes in isolation. Append the verdict with `head=<sha> base=<sha>` under Implementation evidence. Update each Contract row to discharged / not discharged.
- Test: none. This is evidence, not behaviour.

**F2 (Low, test strength): `assert_env_options_first` passes silently on `None` or `[]`.**
- Defect: tests/test_wrapper_health.py:26-28 returns early when `not argv`. Suppose `resume_argv_for(sid)` (or `term_gate.resume_argv`) later regressed to `None`, or to a bare `[wrapper, --resume, sid]` with no env prefix. The resume legs of test 1 would still pass, without checking any ordering. Repro: `mock.patch.object(models, "resume_argv_for", return_value=None)` around the resume legs makes them pass. Expected: fail. I confirmed today's legs are not vacuous, so this is latent.
- Fix direction: make the helper (or the call sites) require a real env prefix that carries at least one assignment. Do not change the helper's ordering logic.
- Way: in `assert_env_options_first`, replace the early return with `tc.assertTrue(argv and os.path.basename(argv[0]) == "env", "no env prefix: %r" % (argv,))`. Keep the helper unconditional for the `plain` and `launcher_argv` legs, which also start with env. The `launcher_argv` leg has no assignments; that is fine. Add `tc.assertTrue(any("=" in a for a in argv[1:]), argv)` only at the mix/or-lib call sites in test 1, as a one-line `self.assertTrue(...)` before each helper call. Do not put it in the helper.
- Test: the mock above turns red after the change.

**F3 (Nit, no change): stale `synced` / `auto_sync` keys for the backup in the live mix.json.**
- The user's `aitracker/mix.json` has one `synced` key and one `auto_sync` key for `~/.local/bin/claude-mine.ai-tracker.bak`. Both are read only by keyed lookup for wrappers that are scanned now (models.py:648/686/1993), so once the scan skips the backup they are inert. No `sessions` or `created` entry references the backup.
- Direction: no change. Pruning is unnecessary and would add a mix.json write path. Mention it in the push summary.

**F4 (Nit, no change): `upgrade_wrapper` writes a transient `<path>.tmp-<pid>` with mode 0755 into the PATH dir.**
- models.py:1701-1706. A scan that runs in the microseconds between `_excl_write(tmp)` and `os.replace` could list it until the next scan (SCAN_TTL). This is pre-existing and practically unreachable.
- Direction: no change. If it is ever seen, extend the `_scan` skip to `re.search(r"\.tmp-\d+$", e.name)` in the same line.

**F5 (Nit, no change): a user's own backups (`claude-mix.bak`, `claude-mix~`) are still scanned.**
- By design: the skip covers only the tracker's own `.ai-tracker.bak`. A user's file is theirs to classify. No change.

**Not examined, out of scope:** `dist/tracker.py`. It is untracked and generated, and it predates `env_prefix` with the key pair. A live launch through the running 8790 service: the service still runs the old code until `/tracker-push` and `make serve`. The report's §Risks already says so.

### Overall clean fix list

1. **F1:** branch-sync, then the full `make check` on the synced HEAD. Record the verdict with head and base SHAs under Implementation evidence, and update the Contract table.
2. **F2:** harden `assert_env_options_first` so it fails on a missing env prefix. Add a has-assignment `assertTrue` at the mix/or-lib call sites of `test_env_prefix_options_before_assignments_with_roles`. Prove it red with `resume_argv_for` mocked to `None`.
3. F3, F4 and F5 need no change; mention F3 in the push summary.
4. After landing: `make serve` from the primary checkout, so the background service picks up the fix. Then run one real launch of `claude-mix` with roles picked to prove it end to end.

## Reconciliation (main thread)

| # | Verdict | Action |
|---|---|---|
| F1 evidence/gate+SHAs | confirmed (process) | ship leg: branch-sync, full gate, both SHAs recorded |
| F2 helper passes on empty argv | confirmed | applied: helper requires env prefix + role assignment |
| F3 stale mix.json entries for .bak | confirmed, harmless | no change; mention in push report |
| F4 upgrade tmp file on PATH | overstated, pre-existing | no change |
| F5 hand-made backups scanned | by design | no change |

F2 proof: with one call site's argv set to None the ordering test failed ("empty argv"); restored, green.
