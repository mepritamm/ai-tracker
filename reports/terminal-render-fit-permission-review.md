# Adversarial review — xterm attach render / fit / permission prompts as decisions

Reviewer: fable (adversarial; implementers' reports assumed FALSE). Read-only.
Worktree: `.claude/worktrees/term-render-fit-perm` (HEAD c738519 + 9 uncommitted-modified files).
Scope: plan `reports/terminal-render-fit-permission-plan.md` §A/B/C + "Decisions taken".
Method: `git diff HEAD --stat`, per-file diffs, grep/sed line ranges; `node --check` on changed JS;
grep of modal seam; read of the new/changed tests. Gap shape checked against `/tracker-gap` and
`.claude/rules/conventions.md` (shared seam, both providers, tests red without fix).

## Verdict summary
- Gap shape: **held.** The fixes land at shared seams (`raw_stream`/`_tee_raw`/`Screen.serialize`,
  `postResize`/`XtermTerminal`, the shared `decisions`/`waiting` shapes + `util.permission_decision`).
  Both providers kept consistent (Auggie inherits empty `decisions`; pinned by a test). Grid renderer
  untouched. Tests are real and go red without the fix (serialize/`live_waits`/`pending_permission`
  did not previously exist; `node --check` clean on all changed JS; no load-time syntax errors).
- Lock audit: bootstrap and resize each take a single `pt.lock`; `serialize()` is a pure read and
  `_tee_raw` is called under the caller's held lock (no re-acquire). `_set_winsize` inside the lock is
  a non-blocking `TIOCSWINSZ`. **No deadlock found.**
- Atomic bootstrap: `q.put_nowait(size/boot)` then `pt.raw_queues.append(q)` all inside one `with
  pt.lock:`, with `_reader` excluded, so no gap and no duplicate (`test_bootstrap_and_live_bytes_are_atomic`
  proves it).
- Findings: **2 Medium, 2 Low. No blocker.** Nothing contracts-(A)(B)(C)-breaking; the two Mediums
  are a dead-font-swap refit for background-opened viewers and an unimplemented plan step (shipped
  selfcheck coverage). The permission marker gate (`status=="waiting"` ∧ `waitingFor=="permission
  prompt"` ∧ live pid ∧ procStart match) is strong; no false-positive path for an ordinary running
  Bash was found.

---

## Findings

### F1 (Medium) — B2's post-font-swap refit is neutralized by B4's focus gate for background-opened viewers
- **Defect.** `XtermTerminal.prototype._doResize` (ext_vt.js ~line 2140) now early-returns when
  `document.visibilityState === "hidden"` or `!document.hasFocus()`. B2 wires the late weight-swap
  correction through that same function: `_build` ends with
  `document.fonts.ready.then(function () { if (!self._destroyed) self._doResize(); })`. The contract's
  literal "open in a new tab" flow opens the tab un-focused (or the user opens the modal with focus
  elsewhere): `hasFocus()` is false on the `fontset.ready` tick, so the refit returns without fitting.
  A weight that finishes loading after `_build` (e.g. bold `700`) leaves xterm measured on the fallback
  for that weight until the user focuses *and* clicks the pane. Repro: open a session terminal in a
  new (background) tab on a machine where a weight swaps in late; the last row/col of the repo's
  tabbed terminal is mis-clipped until focus. (The *initial* `fit.fit()` in `_build` is not gated, so
  impact is confined to the late-swap correction — still the exact case B2 exists to cover.)
- **Direction.** The `fonts.ready` refit is a *fit* correction, not a size-ownership claim; it must not
  go through the owner/focus gate. Gate it only on `_destroyed`/`_term`/`_fitAddon` presence. Do NOT
  move the focus gate onto this path.
- **Way.** In `_build`, replace the `document.fonts.ready.then(() => self._doResize())` with a direct,
  ungated refit mirroring `_build`'s own sequence:
  `document.fonts.ready.then(function () { if (self._destroyed || !self.term || !self.fitAddon) return;
  try { self.fitAddon.fit(); } catch (e) {} self._correctFitOverflow(); });`
- **Test.** Node harness (`tests/test_term_vt_exec.py`): set `document.hasFocus = function(){return
  false;}` and `document.visibilityState='visible'`, then assert `fonts.ready` still calls
  `fitAddon.fit()` (red today: `_doResize` returns via the `hasFocus` gate).

### F2 (Medium) — Plan step "Self-check (`_selfcheck()`)" unimplemented; A and C not pinned in the shipped selfcheck
- **Defect.** Plan lines 412–414 promise "Self-check (`aitracker/cli.py::_selfcheck`, rule 9): one
  assertion for C (case 1, synthetic) and one for A (serialize round-trip)". `aitracker/cli.py` is not
  in the 9-file diff — `_selfcheck()` (the `--selfcheck` smoke gate bundled into `dist/tracker.py` by
  `make bundle`) contains only the pre-existing image/usage/parser checks and exercises neither the new
  `Screen.serialize` nor the permission-`live_waits`/`pending_permission` path. Conventions rule 9
  ("non-trivial logic ships one assertion in `_selfcheck()`") and the `/tracker-gap` "behavioural eval"
  clause are met for C via `tests/test_selfcheck.py::PermissionWaitTests` but the serializer's home is
  `tests/test_term_vt.py` only. Repro: `make bundle` then run the bundled `--selfcheck`; the serializer
  and permission logic are invisible to it. `make check` (unittest discover over `tests/`) IS covered,
  so this is a coverage hole in the standalone artifact, not in the CI gate.
- **Direction.** Add the two promised assertions to `cli.py::_selfcheck` (or record an explicit
  deviation in the plan). Never introduce secret-shaped fixtures.
- **Way.** In `cli.py::_selfcheck`'s `SessionRegressionChecks`, add
  (a) `test_screen_serialize_roundtrip`: `Screen(10,4).feed(short alt-screen stream)`, then
  `Screen(10,4).feed(s.serialize())` primary/alt/cursor equal; and
  (b) `test_permission_wait`: mirror `PermissionWaitTests.test_live_permission_list_and_detail`
  (temp `config.PROJECTS`/`LIVE_SESSIONS_DIR`, pid file `<os.getpid()>.json` with
  `status:"waiting"/waitingFor:"permission prompt"`, patch `_ps_lstart`/`_blocked_jobs`), asserting a
  list row with `waiting` True and a detail `kind:"permission"` entry.
- **Test.** `python -m aitracker --selfcheck` passes after addition; before, the two assertions are
  simply absent (the check that exercises no new logic).

### F3 (Low) — `_termFontReady` waits on a magic font descriptor that silently diverges from the theme
- **Defect.** ext_vt.js ~line 2049 hard-codes `f.load("400 12px 'JetBrains Mono'")`, while the xterm
  theme (~2068–2069) is `fontFamily: "'JetBrains Mono', monospace"` at `fontSize: 12.5`. The 12 vs 12.5
  is immaterial (any size fetches the face), but if the family/weight is changed (or a bold weight
  makes the measure differ), the preload waits on the wrong face; and `f.load` rejection is swallowed
  (`.catch(()=>{})`) so `Promise.race` resolves instantly and `_build` proceeds exactly as today, with
  no error to signal the wait was skipped. Silent drift.
- **Direction.** Derive the preload spec from the same source as the theme (family + a weight), and on
  `f.load` rejection fall back to the 1500 ms timeout rather than resolving immediately. Keep the race
  as the floor.
- **Way.** Have `_termFontReady` take the family string the theme uses (or read it from the theme
  object written in `_build`) and build the `f.load("<weight> <size> <family>")` descriptor from it;
  change the `.catch` to return the timeout promise.
- **Test.** Node harness asserting `document.fonts.load` is invoked with the SAME family the theme
  configures (red: hard-coded string is independent of the theme).

### F4 (Low, test-adequacy note — not a code defect) — serialize round-trip proves self-consistency, not xterm.js fidelity
- `TestScreenSerialize.assert_roundtrip` feeds `serialize()` output into the tracker's own `Screen` and
  diffs state. The only real consumer of that byte stream is xterm.js, and a symmetric escape-sequence
  bug (one the tracker parser collapses identically) would pass. The plan already enumerates the wide-
  char / DEC line-drawing / charset-designation gaps as accepted risk with a kill switch
  (`TRACKER_RAW_BOOTSTRAP=0`), so this is expected residual unverified surface, not a new bug. No fix;
  optionally name it in the PR.

---

## Clean fix list (fold everything accepted)
1. **F1** — ext_vt.js `_build`: un-gate the `fonts.ready` refit (direct `fit()`+`_correctFitOverflow`,
   gated only on `_destroyed`); add the harness test that fails when `hasFocus()===false`.
2. **F2** — cli.py `_selfcheck`: add `test_screen_serialize_roundtrip` and `test_permission_wait`.
3. **F3** — `_termFontReady`: derive the `fonts.load` descriptor from the theme; reject→timeout, not
   instant resolve; pin with a family-parity harness test.
4. **F4** — no code; add a one-line note in the PR that serializer fidelity vs xterm.js (wide chars/DEC
   charset) is untested-by-design behind the kill switch.

## Not re-reported (per brief)
- conventions.md C6 data note still pending user — noted, not a finding.
- Implementer-admitted limits (focus ownership per-document; bounded-queue frame drop; DECOM/alt
  cursor clamp) — documented, no change requested.

## Reconciliation (main thread, 2026-12-21)
| F | Verdict | Action |
|---|---|---|
| F1 fonts.ready refit gated by focus | Confirmed — local layout refit must not depend on size ownership | Apply: always refit locally; only the size POST stays ownership-gated; harness test hasFocus=false |
| F2 cli._selfcheck assertions | Overstated — `make check` runs tests/test_selfcheck.py (C covered) and test_term_vt (A/B covered) | Drop |
| F3 font literal / reject swallowed | Overstated — terminal font is fixed; reject falls back to the pre-change immediate fit | Drop |
| F4 serialize self-consistency only | Known accepted risk | Note in commit message |
Missed by both: no live browser check yet (gate is unit/harness only).
