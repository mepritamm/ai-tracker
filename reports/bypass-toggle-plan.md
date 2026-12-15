# Plan: Config toggle to turn off "bypass permissions" for tracker-opened Claude sessions

Author: plan agent (opus), 2026-12-15. Base: `personal/main` = `d221a16` (primary checkout HEAD is the same commit).
Contract (user, verbatim): *"add a button in the config to turn off 'bypass-permissions'"*.

## 0. What exists today (grounded)

- `aitracker/gateway.py:89` `ALLOW_BYPASS = "--allow-dangerously-skip-permissions"` (the flag string).
- `aitracker/gateway.py:111` `session_flags(routed, own_settings=False)` returns `[ALLOW_BYPASS] + (trust --settings if routed and not own_settings)` — unconditional.
- `aitracker/gateway.py:118` `add_session_flags(argv, routed, own_settings=False)` appends the flags without duplicating one already in `argv`.
- Every Claude session seam calls `add_session_flags` (no other place adds the flag):
  - new pane, plain / Gateway=OpenRouter: `aitracker/term_vt.py:3466`
  - new pane, model picker: `aitracker/models.py:624` (`launch_argv`, def at :609)
  - picker resume: `aitracker/models.py:274` and `:280` (`resume_argv_for`, def at :257)
  - plain / OpenRouter-launcher resume: `aitracker/term_gate.py:764` (`resume_argv`, def at :706) — reached by term_vt resume/fork, `agent_cli` upgrade restarts and `mcp_reload_start`
  - shown resume command: `aitracker/registry.py:227` and `:232` (`resume_cmd`, def at :211; `_plain_resume` at :231). `meta["resume_cmd"]` is recomputed on every `parse_any` (`registry.py:391`), and `agent_cli.py:482/486` calls `resume_cmd` directly — so both are live, not cached.
- Live-editable Config keys: `aitracker/config.py:255` `EDITABLE`, `:362` `VALIDATORS` (`_v_bool` at :287), `:673` `_RESOLVERS`, `:701` `_PLAIN_ATTR_KEYS`, module globals seeded at :710-725, `apply_overrides` (:728) repoints the plain globals at startup and on every GET/POST `/api/config`.
- POST `/api/config`: `aitracker/server.py:836-910`. Generic branch: authenticated (`_authok`), not read-only (`_readonly` deny-all at :723), same-origin (:718), then `EDITABLE` + `VALIDATORS`. `PENDING_CLEAN="safe"` additionally requires `_local_caller` (server.py:899-902; `_local_caller` def at :226).
- SPA: Config → **Terminal** tab, `aitracker/web/ext_cr_dialogs.js:2335-2391`; `serverRow(label, key, sub, ctlFn, onFail)` at :2093; `toggleCtl(value, onChange)` at :950; "Terminal enabled" row uses `toggleCtl(value !== false, onCommit)` at :2363-2367; env chip table `_ENVCHIP` at :861.

The gap: a hard-coded, default-ON, silent flag with no off switch. Auggie has no equivalent flag, so the capability is Claude-only by nature (stated, not an asymmetry to close).

## 1. The switch — one config key, read at call time by the one seam

**Key: `BYPASS_PERMISSIONS`** (bool, default `True`). Not `ALLOW_BYPASS`: that name is already `gateway.ALLOW_BYPASS` (the flag string) and two meanings for one name would confuse every reader. **No env var** (same as `GATEWAY`/`HEADER_LINE`): config.json > built-in `True`. Not in `RESTART_REQUIRED` (read per call).

### `aitracker/config.py`
- `EDITABLE` (:255): append `"BYPASS_PERMISSIONS"`.
- `VALIDATORS` (:362): `"BYPASS_PERMISSIONS": _v_bool,   # offer bypass in Shift+Tab for sessions the tracker opens; read per launch`.
- New resolver next to `resolve_header_line` (:554):
  ```python
  def resolve_bypass_permissions(overrides):
      """Whether Claude sessions the tracker opens, resumes or shows carry --allow-dangerously-skip-permissions
      (bypass offered in Shift+Tab; never started in bypass). config.json > built-in True; a non-bool is ignored."""
      v = overrides.get("BYPASS_PERMISSIONS")
      return v if isinstance(v, bool) else True
  ```
- `_RESOLVERS` (:673): `"BYPASS_PERMISSIONS": resolve_bypass_permissions,`.
- `_PLAIN_ATTR_KEYS` (:701): append `"BYPASS_PERMISSIONS"` (so `apply_overrides` repoints it and tests can set `config.BYPASS_PERMISSIONS` directly, same idiom as `config.TERMINAL`).
- Module global after :725: `BYPASS_PERMISSIONS = resolve_bypass_permissions({})`.

### `aitracker/gateway.py` (the only behavioural change — every seam inherits it)
```python
def session_flags(routed, own_settings=False):
    """... `config.BYPASS_PERMISSIONS` (Config → Terminal, read at call time) decides the bypass flag;
    the trust --settings is independent of it."""
    return (([ALLOW_BYPASS] if config.BYPASS_PERMISSIONS else [])
            + (["--settings", auto_mode_settings()] if routed and not own_settings else []))


def add_session_flags(argv, routed, own_settings=False):
    out, f = list(argv), session_flags(routed, own_settings)
    if not config.BYPASS_PERMISSIONS:
        out = [a for a in out if a != ALLOW_BYPASS]   # off means off, even for a replayed argv that already carries it
    ...unchanged...
```
The strip line exists because the function's own contract is "a recorded or replayed argv" may already hold the flag; no current caller passes one, so it costs one line and makes "off" unconditional. Prompts are appended by callers after this function (`term_vt._with_prompt`), so a prompt is never in `argv` here and cannot be stripped.

**Does it also gate the OpenRouter trust `--settings`? No.** The user asked only about bypass; the trust list is an auto-mode classifier input, unrelated to the permission-mode cycle. The two stay independent (test T4 pins it).

No per-seam change in `term_vt`, `models`, `term_gate`, `registry`, `agent_cli`, `term_launch`.

## 2. SPA — Config → Terminal tab, directly after "Terminal enabled"

`aitracker/web/ext_cr_dialogs.js`, insert after the `serverRow('Terminal enabled', ...)` block (:2363-2367), reusing `serverRow` + `toggleCtl` (no new component):
```js
body.appendChild(serverRow('Offer bypass permissions', 'BYPASS_PERMISSIONS',
  'ON: Claude sessions the tracker opens or resumes get --allow-dangerously-skip-permissions, so "bypass permissions" is one of the modes in Shift+Tab (a session never starts in it). OFF: sessions the tracker opens or resumes from now on do not offer it, and the copy-paste resume commands leave it out. Takes effect on the next launch or resume; a session already running keeps the modes it started with. Can be changed only from this machine.',
  function (value, onCommit) {
    return toggleCtl(value !== false, onCommit);
  }));
```
`_ENVCHIP` (:861): add `BYPASS_PERMISSIONS: null,   // no env var -- config.json > built-in default`.
On a refused POST (403 from a non-local caller), `serverRow`'s existing failure path shows the error badge and `renderSection()` snaps the toggle back — no new code. No host check anywhere in the row's path (server owns the policy).

## 3. Who may change it

Generic `/api/config` guard (authenticated, not read-only, same-origin) **plus `_local_caller`, in both directions**, exactly the `PENDING_CLEAN="safe"` pattern. In `aitracker/server.py`, immediately after the `PENDING_CLEAN` block (:899-902):
```python
if key == "BYPASS_PERMISSIONS":                 # a permission-mode policy: this machine only, both directions
    ok, err = _local_caller(self)
    if not ok:
        return self._json({"error": "bypass permissions can only be changed from this machine"}, 403)
```
Reading it (GET `/api/config`, a bool) stays as open as every other key, including read-only tunnel visitors (`_RO_GET_ALLOW` has `/api/config`); it reveals nothing sensitive.

## 4. `conventions.md` replacements (rule 6 exceptions)

All three sentences live in `.claude/rules/conventions.md`; replace each quoted span exactly.

**(a) Model picker launch and resume exception (line 28).** In the argv shape, replace `--session-id <uuid4> | --resume <sid>, --allow-dangerously-skip-permissions, (--settings <trust>)]` with:
> `--session-id <uuid4> | --resume <sid>, (--allow-dangerously-skip-permissions), (--settings <trust>)]`

and replace the sentence
> `--allow-dangerously-skip-permissions` (user-requested 2026-12-15) is appended by `gateway.add_session_flags` to every Claude session the tracker opens, resumes or shows (never to `auth login`, `attach`, `stop`, `--version`, `doctor`, `update` or `-p /usage`).

with
> `--allow-dangerously-skip-permissions` (user-requested 2026-12-15) is appended by `gateway.add_session_flags` to every Claude session the tracker opens, resumes or shows (never to `auth login`, `attach`, `stop`, `--version`, `doctor`, `update` or `-p /usage`) while the live-editable `BYPASS_PERMISSIONS` key (Config → Terminal, default on, changeable only by a local caller; user-requested 2026-12-15: "add a button in the config to turn off 'bypass-permissions'") is on; when it is off the flag is neither added nor kept, and the trust `--settings` is unaffected.

**(b) Agent CLI Doctor/Upgrade exception (line 20).** Replace
> Each session is resumed through `term_vt.open_pty` as `term_gate.resume_argv`'s `claude --resume <id> --allow-dangerously-skip-permissions` (never a bare `claude`),

with
> Each session is resumed through `term_vt.open_pty` as `term_gate.resume_argv`'s `claude --resume <id>` plus `--allow-dangerously-skip-permissions` while `BYPASS_PERMISSIONS` is on (never a bare `claude`),

**(c) Reload MCP exception (line 31).** Replace
> running `claude --resume <sessionId> --allow-dangerously-skip-permissions` (`term_gate.resume_argv`,

with
> running `claude --resume <sessionId>` plus `--allow-dangerously-skip-permissions` while `BYPASS_PERMISSIONS` is on (`term_gate.resume_argv`,

## 5. Tests that go RED without the change

Isolation first (risky spot, §6): every test that sets the key restores it with `addCleanup`; `tests/test_cr_routes.py:40` `_CFG_ATTRS` gains `"BYPASS_PERMISSIONS"` so `_snap/_restore` covers the HTTP tests; `tests/test_gateway.py:9` `_ATTRS` and `tests/test_models.py:11` `_Base._KEYS` gain it too.

| # | File / class / test | Assertion | Red without change because |
|---|---|---|---|
| T1 | `tests/test_gateway.py` `TestSessionFlags.test_bypass_default_on` | `config.resolve_bypass_permissions({}) is True` and, with `config.BYPASS_PERMISSIONS = True`, `gateway.session_flags(False) == [gateway.ALLOW_BYPASS]` | resolver missing (AttributeError) |
| T2 | same, `test_bypass_off_drops_flag_plain` | `config.BYPASS_PERMISSIONS = False` → `gateway.session_flags(False) == []` | flag is unconditional today |
| T3 | same, `test_bypass_off_strips_replayed_flag` | off → `gateway.add_session_flags(["x", gateway.ALLOW_BYPASS], False) == ["x"]` | today returns `["x", ALLOW_BYPASS]` |
| T4 | same, `test_bypass_off_keeps_trust_settings` | off → `gateway.session_flags(True) == ["--settings", gateway.auto_mode_settings()]` and `session_flags(True, own_settings=True) == []` | today starts with `ALLOW_BYPASS` |
| T5 | `tests/test_gateway.py` `TestResumeLauncher.test_resume_argv_bypass_off` (reuses the `s-a` / `s-or` fixtures at :217/:248) | off → `term_gate.resume_argv("s-a") == ["claude", "--resume", "s-a"]`; `resume_argv("s-or") == [self.launcher, "--resume", "s-or", "--settings", gateway.auto_mode_settings()]` | flag present today |
| T6 | `tests/test_gateway.py` (class owning :267, the `_meta` helper) `test_resume_cmd_bypass_off` | off → `self._meta(_AN_MODEL)["resume_cmd"] == "claude --resume zz-1"`; `ALLOW_BYPASS not in self._meta(_OR_MODEL)["resume_cmd"]` and `"--settings"` still in it | shown command carries the flag today |
| T7 | `tests/test_models.py` `TestSessionFlags.test_launch_and_resume_bypass_off` | off → plain `launch_argv(...)[0][-2:] == ["--session-id", sid]`; mix launch tail after wrapper `== ["--session-id", sid, "--settings", gateway.auto_mode_settings()]`; `resume_argv_for(SID)[-3:] == ["claude", "--resume", SID]` | flag present today |
| T8 | `tests/test_pending_pty_prompt.py` (class of :93) `test_new_pane_bypass_off` | off → spawned argv for a plain new pane with prompt `"do it"` is `["claude", "do it"]` (the `term_vt._open_pty` path, :3466) | today `["claude", ALLOW_BYPASS, "do it"]` |
| T9 | `tests/test_cr_routes.py` `TestApiConfigWrite.test_bypass_permissions_round_trip_and_applies_live` | POST `{"key":"BYPASS_PERMISSIONS","value":false}` → 200, `{"ok":True,"key":"BYPASS_PERMISSIONS","value":False,"restart":False}`; GET shows `{"value":False,"overridden":True,"restart":False}`; `config.BYPASS_PERMISSIONS is False`; `gateway.session_flags(False) == []` | unknown key → 400 today |
| T10 | same class, `test_bypass_permissions_rejects_junk` | POST value `"no"`, `0`, `None` → 400 each and `"BYPASS_PERMISSIONS"` not in config.json | — (guards the validator) |
| T11 | same class, `test_bypass_permissions_refused_when_proxied` | POST with header `X-Forwarded-For: 1.2.3.4` → 403 and not written (same idiom as `tests/test_mcp_reload.py`) | 200 without the `_local_caller` check |
| T12 | `tests/test_cr_dialogs_config_exec.py` new class `ConfigBypassToggle.test_row_renders_and_posts_false` (node harness like `ConfigOpenRouterNoteLive`, mock GET `/api/config` returning `BYPASS_PERMISSIONS:{value:true}`) | open `config` section `Terminal`; a `.cr-cfg-row` named `Offer bypass permissions` exists with a `.cr-toggle.is-on`; clicking it records POST body `{"key":"BYPASS_PERMISSIONS","value":false}`; the harness sets no hostname, so the row renders with no host gating | row missing today |
| T13 | `tests/test_selfcheck.py` `_selfcheck()` config block (~:957) | `assert "BYPASS_PERMISSIONS" in config.EDITABLE and config.resolve_bypass_permissions({"BYPASS_PERMISSIONS": False}) is False and config.resolve_bypass_permissions({"BYPASS_PERMISSIONS": "off"}) is True` (conventions rule 9's one selfcheck assertion) | key missing |

Existing tests that assert `ALLOW_BYPASS` (test_resume_fork_session, test_pending_pty_prompt, test_mcp_reload, test_gateway, test_models) stay green because the default is ON — they are the "default ON keeps the flag" coverage. Prove red: revert the `gateway.py` hunk → T2-T9 go red; revert the server.py hunk → T11 red; revert the SPA hunk → T12 red.

Live check after `make serve` (tracker-gap step 4.5): toggle OFF in Config → Terminal; `curl -s localhost:8790/api/session?id=<a claude sid> | jq -r .meta.resume_cmd` has no `--allow-dangerously-skip-permissions`; open a new tracker pane and confirm Shift+Tab no longer cycles to bypass; toggle ON and confirm it returns.

## 6. Risky spot and fallback

**Risk: test-order leakage.** `BYPASS_PERMISSIONS` is a plain module global that `apply_overrides` repoints on every GET/POST `/api/config`. An HTTP test that POSTs `false` and does not restore it turns every later `ALLOW_BYPASS` assertion (≈20 across 6 files) red in an order-dependent way, and a test's stray `config.json` could do the same. Fallback: the `_CFG_ATTRS` / `_ATTRS` / `_KEYS` additions in §5, `addCleanup` in each new test, and run the gate twice with different module orders (`python -m unittest tests.test_cr_routes tests.test_gateway` and the reverse) before claiming green.

Second, out of scope and stated: a user's own wrapper script that itself passes `--allow-dangerously-skip-permissions` / `--dangerously-skip-permissions`, or a `permissions.defaultMode` in their Claude settings, is not touched by this toggle. It governs only what the tracker adds. The help text says "sessions the tracker opens", which is accurate.

## 7. Decisions the user may want to overrule

1. **Local caller only, both directions** (like `PENDING_CLEAN=safe`). The alternative is to let any authenticated write-capable caller (e.g. a TRACKER_AUTH tunnel user) turn it OFF and keep only turning it ON local. Chosen because it is a permission policy and one rule is simpler to state.
2. **Trust `--settings` stays on when bypass is off.** The user asked only about bypass. If they want one switch for "everything the tracker adds to a session", it would gate both, but that also changes auto-mode behaviour on OpenRouter sessions.

## 8. Sequencing

1. Worktree from `personal/main`. 2. config.py + gateway.py + T1-T7, T13 (red, then green). 3. server.py guard + T9-T11. 4. SPA row + T12. 5. conventions.md (a)-(c). 6. Gate twice in two orders (§6), `make serve`, live check. 7. `/branch-sync`, push the branch to `personal`.

## Implementation

- Changed `.claude/rules/conventions.md`, `aitracker/config.py`, `aitracker/gateway.py`, `aitracker/server.py`, `aitracker/web/ext_cr_dialogs.js`, and six test modules: `test_gateway`, `test_models`, `test_pending_pty_prompt`, `test_cr_routes`, `test_cr_dialogs_config_exec`, and `test_selfcheck`.
- Added T1–T13 as specified, including the real HTTP and executed Node UI cases, with global restoration. The proxied-write test checks both on and off.
- Scoped revert proofs: gateway flag generation T2/T4–T9 seven failures; replay stripping T3 failed; local-only guard T11 failed in both directions; toggle row T12 failed; permissive validator T10 failed; default resolver T1 and self-check T13 failed. Each fix was restored. The default and validation probes deliberately made the relevant resolver/validator incorrect rather than removing the whole config registry.
- After two base advances, fast-forwarded the worktree branch and reran both changed-module orders (193 tests each). Full `unset TRACKER_AUTH OR_KEY_CMD; make check JOBS=2` passed with `selfcheck ok` after fetch. At this gate, HEAD was `50d4636efaff160ac8ec1377c138529472d8a320` with the implementation uncommitted; base `personal/main` was `50d4636efaff160ac8ec1377c138529472d8a320`.
- The default-concurrency gate on that base had an HTTP timeout in `tests.test_cr_routes` and a `tests.test_update` lock-test failure; both modules passed in isolation. The full rerun passed with two workers.
- The first full gate exposed an existing source-text check that rejects even the flag text in `config.py`; shortened the resolver docstring without changing behavior, reran the failing module successfully, then passed the full gate.
- The tests cover the real HTTP path, launch/resume seams and executed UI toggle. A manual Shift+Tab check and restart of the user's live dashboard were not performed. No push, per the explicit instruction.
