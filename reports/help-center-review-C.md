# Scope C review — writes, actions, Show me (checkpoint C)

Reviewer scope: `ext_zzz_help.js` (Do it here, Ask Claude, cross-tab sync, Show me), `ext_cr_dialogs.js` (blocks, confirms, Config anchors), `ext_cr_boot.js` (`config:changed`, `#config/<Section>?show=`), and the P6/P7 server parts. Read-only on source; only this file written.

## What I verified is solid (no finding)

- **Guard parity.** `POST /api/config` enforces `LOCAL_ONLY_KEYS` (server.py:1186) and the `SECRET_EDITABLE` branch is local-only (server.py:1155). The client's `canWriteKey`/`canAskClaude` is UI only; the server is the gate. Secret keys never enter `config.snapshot()` (`EDITABLE` only, config.py:837), so `OPENROUTER_API_KEY` is never echoed via `/api/help/state`.
- **CAS.** `expect` compare-and-set is server-side (server.py:1219-1230) and type-safe (same validator coerces `expect` and `value`). The undo path (`undoLast`, ext_zzz_help.js:1484-1492) sends `expect: u.new` — the value *it* just wrote — so an intervening tab change is a 409, never an overwrite.
- **Show me has no selector injection.** The `show` value is only ever compared by exact `getAttribute('data-help-anchor') === anchor` walking the tree (ext_cr_dialogs.js:2168); it never reaches `querySelector`/`innerHTML`. It rings (scroll + class), never runs a control.
- **No forked logic.** Blocks are mounted (`CR.dialogs.blocks`), not copied; `openrouterKeyBlock(onSaved)` is deliberately called bare (ext_zzz_help.js:1328) while the others take `{onChange}` — matches each factory's signature.
- **BroadcastChannel is not trusted.** `onMessage` discards the payload and calls `refreshState(true)` (ext_zzz_help.js:1562-1567).
- **Ask Claude is safe.** Prompts are fixed server-side (`AGENT_PROMPTS`, help_content.py:871, not overrideable per the data note); `--allow-dangerously-skip-permissions` *does not start in bypass* (gateway.py:101 "adds bypass to Shift+Tab; does NOT start in bypass"), so the confirm text "never bypass at start" is accurate. Local-only is enforced server-side via `POST /api/term/pty`.
- P8 `#config/<Section>?show=` opens a reused named tab and re-enters Config only on an explicit "Go do it" click — no auto-launch.

Tests (`test_help_blocks_exec`, `test_help_screen_exec`, `test_update_settings_ui`, `test_claude_login_settings_ui`) are real: they assert mounted `.cr-help-block` elements, verbatim confirm text, POST counts on cancel/accept, and the update 409 `needs_confirm` inside the step. **106 tests pass.** None is a trivially-true "can't go red" assertion.

## Findings

### C1 — LOW — "Open" in the Ask Claude status is dead text
- **Defect.** ext_zzz_help.js:1691-1693 renders `'Claude is working on this · terminal <tty> · Open'` as a bare `<span>`; "Open" has no click handler, no `href`, no `open:term` emit. It reads as an action but does nothing.
- **Repro.** Click "Ask Claude to set this up" → accept → the row shows "... · Open"; clicking/tapping "Open" does nothing; the terminal it names cannot be opened from here.
- **Fix direction.** Make "Open" a real control (e.g. emit a terminal-open event with `run.tty`, or link to the terminal view) — or drop the word and leave the status informational. Do **not** change the ask/confirm flow or the `tty` provenance.
- **Way.** In `askClaudeButton`, swap the static string for a `button`/`a` wired to whatever `ExtLaunch`/the board exposes for opening an existing tty, gated on `run.tty` being present.
- **Test.** `test_help_screen_exec` (or `test_help_blocks_exec`) asserts the status node exposes an actionable element when `run.tty` is set (currently assertable as "no clickable `button`, `a`, or `[role=button]` inside `.cr-help-agent-status`"), which is false today and true after the fix.

### C2 — LOW — "Claude is working on this" never clears
- **Defect.** `HELP.agentRuns[agentId]` / `sessionStorage['cr.help.agent.<id>']` (ext_zzz_help.js:1649-1675) is written once and never invalidated. The status is not re-derived from any server signal, and `sessionStorage` outlives the Claude session, so a *finished* session still reads "Claude is working on this" for the rest of the tab's life.
- **Repro.** Ask Claude, let the session finish (or fail), return to the step — the badge still says "working on this · Open".
- **Fix direction.** Invalidate the marker when the launched session is no longer running. Prefer the server's live terminal/session list (already polled); do not fake a timeout. Must not change what `openAt` returns or the prompt.
- **Way.** In `askClaudeButton`, before trusting `HELP.agentRun(step.agent)`, cross-check the session/ttl against `ExtLaunch`/board state and clear `sessionStorage['cr.help.agent.'+agentId]` (and `HELP.agentRuns[agentId]`) when it is gone.
- **Test.** A harness renders `askClaudeButton`, seeds the storage run, marks the tty/session gone, re-renders, and asserts no `.cr-help-agent-status`. Red today (still shown), green after.

### C3 — LOW — double-click on a no-confirm Apply flashes a spurious 409
- **Defect.** `runAction` reads `HELP.currentValue(action.key)` at click time (ext_zzz_help.js:1479), and `writeCfg`'s success path calls `refreshState(true)` *asynchronously*. A fast second click (or a click under the 1s throttle) still carries the pre-write `expect`, so the server's CAS sees `current(V) != expected(E)` and returns 409 → the card renders "Changed in another tab — now V ... Nothing was overwritten." even though the *same user* made the change.
- **Repro.** On a fixed-value action (`cfg:TERMINAL=on`, no `window.confirm`), double-click "Apply and restart later". Second click yields a conflict banner; there was no other tab.
- **Fix direction.** Suppress the conflict banner when the 409 `current` equals the value just submitted (a self-conflict), or debounce/dedupe an in-flight apply for the same action id. Do not weaken the CAS itself — a genuine cross-tab change must still 409.
- **Way.** In `writeCfg`'s 409 branch, compare `res.body.current` to `value`; if equal, treat as no-op/self-success instead of `HELP.conflicts[id] = ...`.
- **Test.** `test_help_blocks_exec`/`test_update_settings_ui`: drive two consecutive applies with a stubbed `refreshState` that does not update `HELP.state` between them; assert no `.cr-help-conflict` is rendered when the 409 `current` equals the submitted value.

### C4 — LOW — `window.open` leaves the opener set
- **Defect.** ext_zzz_help.js:448 (`goDoIt`, `'aitracker-app'`) and 2248 (`HELP.open`, `'aitracker-help'`) call `window.open` without `noopener`. Targets are same-origin hash fragments today, so exposure is minimal; the hazard is latent if these ever grow an absolute URL.
- **Repro.** Inspect the two call sites; neither passes `noopener`.
- **Fix direction.** Pass `'noopener'` (or set `win.opener = null`). Must not change the named-tab reuse ("aitracker-app"/"aitracker-help") or the hash-target content.
- **Way.** `window.open(href, 'aitracker-app', 'noopener')` and the same for `'aitracker-help'`.
- **Test.** `test_help_screen_exec` can assert the third `window.open` argument equals `'noopener'` (stub `window.open`).

## Clean fix list

1. C1: wire "Open" in the Ask Claude status to actually open the recorded tty (or drop the word).
2. C2: invalidate the "working on this" marker against live session/tty state.
3. C3: self-conflict suppression in `writeCfg`'s 409 branch (keep the CAS, skip the banner when `current === value`).
4. C4: add `noopener` to both `window.open` calls.

All four are cosmetic/UX; none is a security, data-integrity or guard-parity regression. No HIGH or MEDIUM findings.