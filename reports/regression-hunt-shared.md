# Regression hunt — shared wiring + page assembly + server side

Range `4578988..dc0ac09` (UI module split: `app.js`/`app.css` → `ui.js`/`shared.js`/`tokens.css`/`ui.css`/`shared.css` + Control-Room `ext_cr_*`). Assumed broken until shown otherwise.

Verdict: **no blocker, no major.** The wiring/assembly/server axes are clean. One minor dead-code nit below.
The known bug (empty detail panels / both progress panels / raw "Context history data" label) lives in
`ext_cr_detail.js` runtime render and is being fixed in the `fix-cr-detail-empty` worktree — orthogonal to
what was found here (that is a runtime render defect, not a load-order/wiring defect).

## Method (all read-only)
- `git diff --stat` then targeted per-file diffs (no broad `git diff`).
- Assembled the page via `page.build_page()` and bundle via a side-effect-free import of `scripts/bundle.py`.
- Ran the full concatenated `__JS__` (head bootstrap + `ui.js`+`shared.js`+`app.js`+sorted `ext_*.js`) in Node
  v26 in a `vm` context with a permissive DOM stub — a permissive stub surfaces identifier errors
  (ReferenceError/TDZ/duplicate-global SyntaxError) but not DOM-shape-dependent errors (caveat: a load-time
  crash that only happens against a *real* DOM would not reproduce here).
- Cross-checked nav handler registry, event listeners, localStorage migration, and top-level declaration collisions.

## Check 1 — page assembly (page.py + bundle.py)
- `SHARED_CSS = ("tokens.css","ui.css","shared.css")`, `SHARED_JS = ("ui.js","shared.js")` — identical tuples in
  `page.py` and `bundle.py` (`tests/test_ui_modules.py` asserts the parity).
- Load order is `ui.js → shared.js → app.js → sorted ext_*.js` in both. All 15 JS and 18 CSS files on disk are
  inlined; none dropped, none unexpected.
- Markers all substituted (`LIVE_WINDOW`=300, `LIST_POLL_MS/GAP/STREAM`, `TERM_TAB_HOSTS`, `TERM_THEME`); no
  `__*__` marker survives in the served page.
- `bundle.py::inlined_page()` builds without tripping its `assert '"""' not in page`; the bundle JS
  (head + `ui.js`+`shared.js`+`app.js`, no `ext_*`) runs clean too — the classic standalone build degrades
  gracefully (`window.ExtLaunch/ExtModels/ExtVT` are all guarded with `if(!L…)`/ternary/`if(window.ExtVT…)`).

## Check 2 — globals & init order
- **No load-time throw** across all 16 segments (single concatenated script). No cross-file TDZ: `SESSION_RESET`
  (`app.js:851`) and every other top-level `let/const/class` init before first use.
- No duplicate top-level `const/let/class` across the now-split files (would be a SyntaxError, ruled out by the
  single-script run). Only multi-file top-level name is `window.CR`, correctly merge-guarded
  (`window.CR = window.CR || {}` in `ext_cr_board.js:9`, `ext_cr_boot.js:29`, `ext_insights.js:2`).

## Check 3 — event / seam wiring
- `UI.nav` handler registry: registered (`session`, `detail:stale`, `streams:recover`, `config`, `insights`,
  `first-run`, `model-update-notice`) vs opened (`session`, `detail:stale`, `streams:recover`, `config`,
  `model-update-notice`, `toast`). The load-order-sensitive opens are all **lazy** (inside `recoverAfterPause`,
  `sessSetLabel`, `pendingOpenSession`), so later-loaded `ext_cr_boot.js` registrations are in place.
- `nav.open('toast')` (`ext_vt.js:3485`) has no registered handler **by design** — the caller checks
  `if (handled !== undefined) return;` and falls back to app.js `toast()` then an inline banner (documented in the
  source). Not a bug.
- Event listeners not doubled: one `ui:view` listener (`ext_cr_boot.js:177`), distinct single-purpose `themechange`
  handlers in `app.js:204`, `shared.js:1081`, `ext_vt.js:743/2033`, `ext_cr_boot.js:127`.
- localStorage migration: `tracker.theme` correctly falls back to legacy `theme` (head bootstrap + `ui.js`
  `themeApi.current()`). `tracker.ui`/`tracker.palette` are new features with no prior key.

## Check 4 — server side
- Only Python source changed in range is `aitracker/page.py` (12 lines — the shared-prefix assembly, read-only on
  `web/`, no network, no credential) and `scripts/bundle.py` (15 lines). **No** change to `server.py`, `config.py`,
  `registry.py`, `store.py`, `providers/*`, routes, or config keys. No data/safety-rule violation introduced.

## Check 5 — tests
- ~90 test files rewritten for the split. Removed assertions are token-refactor relocations (e.g. `--pin-blue` →
  `--accent-surface`/`--text-dusk`, `.tracker-next.is-dark` → `:root[data-theme="dark"]`), each replaced by a
  concrete string/count assertion — no `assertTrue(True)`, no `>=0` vacuity, no coverage dropped.

## Finding (MINOR)
**Redundant "migration" localStorage fallbacks in `aitracker/web/index.html` head script.**
`tracker.palette` falls back to `localStorage['tracker.palette']` and `tracker.ui` falls back to
`localStorage['tracker.ui']` — the same key, read twice (getItem then bracket). This is dead code implying a
rename-migration that does not exist (palette and the view switcher are new; only `theme` had a prior key and its
fallback is correct). Harmless today, but the pattern will silently break the day one of these keys *is* renamed.
- Repro: set `localStorage.tracker.ui='next'`, reload → view restores correctly (no failure today); the fallback is a no-op.
- Fix direction: delete the two `if(!p)try{p=localStorage['tracker.palette']}catch(e){}` / `if(!v)try{v=localStorage['tracker.ui']}catch(e){}` lines, or make them fall back to the real legacy key.
- Way: `aitracker/web/index.html` head `<script>` — two dead `try{…localStorage['tracker.*']…}catch` lines.
- Red test: a static assert that the head script contains no `localStorage['tracker.palette']` / `localStorage['tracker.ui']` bracket reads (parity test in `tests/test_ui_modules.py`).

## PIDs
None started (no server/Chrome launched); nothing to stop.
