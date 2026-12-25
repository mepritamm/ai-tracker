# Setup and Help: adversarial review brief

**Worktree:** `~/Documents/Projects/AIengg/ai-tracker/.claude/worktrees/setup-and-help`
**Branch:** `worktree-setup-and-help`. The base is 2d2bfbd and HEAD is 53860cf.
**Commits:** checkpoint A is f0dc3b0 (server), checkpoint B is ab42f84 (screen) and checkpoint C is 53860cf (writes).
**Review target:** the code as it is at HEAD.

## Rules for every reviewer
- ASSUME THE IMPLEMENTER'S REPORT IS FALSE. Try to break the code.
- Load the `tracker-gap` skill and judge against it. Also judge against `CLAUDE.md` and `.claude/rules/conventions.md`, especially rule 5 (the server owns policy), the rule-6 exceptions, and the two help data notes. Use `reports/help-center-plan.md` and `reports/help-center-decisions.md` too; the decisions win over the plan.
- Stay READ-ONLY on source. The only file you write is your own report.
- Never run `git diff` across the whole range, and never read whole large files. Use `git show --stat <sha>`, `grep -n` and `sed -n` line ranges.
- You may run single test modules: `unset TRACKER_AUTH OR_KEY_CMD; python -m unittest tests.<m> 2>&1 | tail -3`. Small `python -I` or `node` probes are fine too.
- Never start a server on port 8787 or 8790. Never pkill aitracker.

## For EVERY finding give
1. The severity.
2. The defect, with file:line.
3. A concrete repro: input → actual result vs expected result.
4. The fix direction: what to change, and what must NOT change.
5. The way: the function or line to edit, and the code shape.
6. The test that proves it. It must go red before the fix.

Close with an overall clean fix list.

## Scope A: server (checkpoint A)
**Files:** `help_content.py`, `help_state.py`; the `/api/help`, `/api/help/state` and `/api/help/override` routes, plus the `expect` compare-and-set in `server.py`; `config.LOCAL_ONLY_KEYS`; the `cfg` counter in `events.py`; `store.py`.
**Tests:** `tests/test_help_content.py`, `test_help_state.py`, `test_help_overrides.py`, `test_config_cas.py`, `test_events.py`.

**Hunt for:**
- Guard bypasses: read-only, tunnel, proxied or non-local callers reaching a write, or leaking health, auth, `NOTIFY_CMD` or secrets through `/api/help`, `/api/help/state` or a 409's `current`.
- CAS races and type confusion: int vs str, secret keys, normalizing keys.
- Override-file abuse: a size-cap bypass; keys that inject checks, actions, prompts or settings; odd keys; unbounded growth; wrong merge order; stale-hash handling.
- `help_state` starting a process or doing network access against its data note.
- Drift tests that can't go red.
- Wrong statuses for defaults.

## Scope B: screen, search, hints, editing (checkpoint B)
**Files:** `web/ext_zzz_help.js` and `ext_zzz_help.css` (the view, the routes, the step rail, `mdLite`, search, hints, Edit this topic and Reset, the responsive layout); the related changes in `ext_cr_board.js` (top bar, ⌘K), `ext_cr_boot.js` (router, global `?`, the classic `#help` switch, the second-tab context), `ext_cr_dialogs.js` (the retired Help dialog, the Config `?` per section) and `ext_cr_term.js`.
**Tests:** `test_help_screen_exec.py`, `test_cr_topsearch.py`, `test_capability_table.py`, `test_cr_modal_stack.py`, `test_ui_modules.py`.

**Hunt for:**
- XSS in `mdLite`, search highlighting, override text, hint text and hash params. Look for link-allowlist bypasses: `javascript:`, `data:`, protocol-relative.
- Load-time throws: one script tag means one throw kills every later file. Check whether the fallback works.
- `?` firing while typing in an input or a terminal.
- Hash-routing loops, and clashes with `ext_vt.js`'s `#…tty=`.
- A view, Config section or shortcut with no topic that the drift test misses.
- JS re-deriving server policy.
- Wrong hint state for read-only visitors.
- Edit shown to non-local callers.
- Dead `open:help` emitters, or a pill that now throws.
- Accessibility: exactly one `aria-current`, labelled nav landmarks, status not conveyed by colour only.

## Scope C: writes, actions, Show me (checkpoint C)
**Files:** `ext_zzz_help.js` (Do it here: `POST /api/config` with `expect`, preview, Undo, confirms, 409, masking; Ask Claude via `ExtLaunch.openAt`; BroadcastChannel, visibility and `cfg` SSE sync; `mountBlock`/`mountModelsBlock`; Go do it / Show me with `#config/<Section>?show=`, the named tab and the ring); `ext_cr_dialogs.js` (the `CR.dialogs.blocks` exports, `opts.onChange`, the `tunnelSwitchBlock` extraction, the decision-10 confirms, the Config anchors); `ext_cr_boot.js` (`config:changed`); the P6 and P7 parts of `help_state.py` and `help_content.py`.
**Tests:** `test_help_blocks_exec.py`, `test_help_screen_exec.py`, `test_update_settings_ui.py`, `test_claude_login_settings_ui.py`.

**Hunt for:**
- Guard parity with Config: read-only, tunnel, non-local, LOCAL_ONLY and secret keys.
- Forked logic: a control or confirm copied instead of mounted.
- `tunnelSwitchBlock` changing Config's behaviour or wording.
- Confirm bypasses: double-click, Enter, the Undo path.
- Undo restoring the wrong value, or overwriting newer values without `expect`.
- A stale `expect` sent after a refresh.
- Ask Claude prompts that are not fixed server-side, not local-only, or not safe under `term_vt._with_prompt`.
- `window.open` and opener issues.
- BroadcastChannel data trusted without a refetch.
- Show me auto-launching, selector injection through `show`, Esc and focus restore.
- Stacked or leaked listeners.
- Tests that can't go red.
