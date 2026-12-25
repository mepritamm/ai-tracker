# Setup and Help — adversarial review, Scope B (screen, search, hints, editing)

Worktree `setup-and-help`, target HEAD `53860cf`. Scope B files reviewed: `ext_zzz_help.js`/`.css`
(view, routes, rail, `mdLite`, search, hints, Edit/Reset, responsive), `ext_cr_board.js` (top bar,
︎K), `ext_cr_boot.js` (router, global `?`, classic `#help` switch, second-tab context),
`ext_cr_dialogs.js` (retired dialog, Config `?` per section), `ext_cr_term.js` (placeholder pill).
Judged against `tracker-gap`, `conventions.md` rule 5/6 (data notes), `help-center-plan.md` and
`help-center-decisions.md`.

Verified-clean (no finding, stated so the next reviewer doesn't re-dig): `mdLite` and every render
path are escape-first — `HELP.h` builds text nodes/`textContent` only, the only `innerHTML` in the
help files is a comment; the link allowlist (`/^#help(\/|$)/ || /^#config(\/|$)/`) rejects
`javascript:`, `data:` and protocol-relative hrefs, and drops disallowed links to their label text.
Search highlighting is absent (results render via text nodes; `markTerms` uses `<mark>` + text
nodes). Edit buttons are gated on server `viewer.local && !viewer.readonly`; the server refuses
anyway. The retired Help dialog symbols (`renderHelp`, `HELP_TABS`, `CAPABILITIES`,
`REGISTRY.help`, `addHelpShortcuts`) are gone; `PROVIDER_NOTES`→`providerNoteFor` is the one
deliberate survivor. No CSS host/`.remote` gating. The drift tests parse real source files and will
go red.

## Findings

### F1 — MEDIUM — Unguarded `decodeURIComponent` in `HELP.parseHelpHash` crashes the help view on a malformed search hash
1. **Severity:** medium.
2. **Defect:** `aitracker/web/ext_zzz_help.js` search branch of `HELP.parseHelpHash` (~line 2219):
   `var q = qm ? decodeURIComponent(qm[1].replace(/\+/g, ' ')) : '';` — no try/catch. The
   neighbouring `parseConfigHash` in `ext_cr_boot.js` guards both of its `decodeURIComponent`
   calls; this one is the odd one out.
3. **Repro:** open `/#help/search?q=%E0%A4%A` (any malformed percent sequence — `%E0`, `%ZZ`).
   `decodeURIComponent` throws `URIError: URI malformed`. It propagates unguarded through
   `HELP.route()` → boot `routeFromHash` (`ext_cr_boot.js:1388`, `CR.help.route()`) and the
   `hashchange` listener registered in `HELP.mount`, so the exception is uncaught and the help
   view is left blank/stale. Expected: a malformed query renders the ordinary empty/“No help
   matches” state, like any other string.
4. **Fix direction:** catch invalid percent encodings and treat them as the empty query; do not let
   the error escape `parseHelpHash`. Must NOT change valid round-trips (`encodeURIComponent` output
   always decodes) and must not HTML-decode or double-process the query.
5. **Way:** mirror boot's `parseConfigHash` — wrap the decode at the search branch of
   `HELP.parseHelpHash` in `try { q = decodeURIComponent(...) } catch (e) { q = '' }`.
6. **Test:** add an exec case to `tests/test_help_screen_exec.py` — set
   `window.location.hash = '#help/search?q=%E0%A4%A'`, call `CR.help.route()`, assert no throw and
   that `renderSearch('')`/empty-state renders. Red today (throws), green after the guard.

### F2 — MEDIUM — First-visit hint never appears on the landing view (manifest loads after the initial `showView`)
1. **Severity:** medium.
2. **Defect:** the only callers of `CR.help.hint` are `showView` (`ext_cr_boot.js:241`) and the
   Help screen's own render (`HELP.frame`, `ext_zzz_help.js:2126`). At boot, `setView('cr')` →
   `onUiView` → `showView('board')` runs (`ext_cr_boot.js:171`) while `HELP.manifest` is still
   null, so `hint('board', slot)` returns early; when `/api/help` later resolves, `HELP.setData`
   calls `HELP.route()` but never re-runs `hint`. Board/sessions/detail/insights are only hinted on
   a *subsequent* `showView`. Only the `help` view self-heals (its `frame` re-hints it).
3. **Repro:** fresh browser (no `cr.help.hints`), load the Control Room and stay on Board → no
   `.cr-hint` is shown (expected per decision 8: a one-line board hint on first visit). Navigate
   Sessions → Board → the hint now appears. Actual (no hint on first visit) vs expected (hint once
   on first visit).
4. **Fix direction:** re-invoke `hint` for the currently-shown view once the manifest is available.
   Must NOT alter dismissal/toggle semantics and must not double-insert (`hint` already
   `removeHintsIn`- then-inserts, so it is idempotent).
5. **Way:** `HELP.setData` signals readiness, or boot re-runs `CR.help.hint(state.view, slot)` after
   load. Minimal and local: in `ext_cr_boot.js`, after the `CR.help.load()`/route call in `go()` and
   the first `showView`, add a one-shot so that when the manifest arrives the current view is
   re-hinted (e.g. `HELP.setData` accepting an `onReady` callback that boot sets to
   `function(){ CR.help.hint(state.view, currentSlot()); }`, or boot re-calling
   `showView(state.view)` guarded to hint-only).
6. **Test:** a boot-ordering exec test in the harness — call `showView('board')` first with
   `manifest` null, then `setData(manifest, state)` — asserting one `.cr-hint` for `board` is
   present in the slot without any further navigation. Red today (hint absent), green after the fix.

### F3 — NIT — Two `aria-current` values coexist in the guide view (confirm the intended reading)
1. **Severity:** nit/low.
2. **Defect:** the guide view marks the active nav link `aria-current="page"`
   (`HELP.renderNav` guideLinks, `ext_zzz_help.js:811-813`) *and* the rail's current step
   `aria-current="step"` (`renderRail`, `:1031`/`:1037`). Two landmarks each correctly mark exactly
   one current item, so this is almost certainly fine, but the brief's “exactly one `aria-current`”
   is not literally met.
3. **Repro:** open `#help/guide/launch/login` → `querySelectorAll('[aria-current]').length === 2`.
4. **Fix direction:** confirm this is acceptable before changing anything; if not, scope the nav
   link's `aria-current` to topic views only so the guide view carries a single `aria-current="step"`.
5. **Way:** in `renderNav`, only pass the `active` flag for guides when `current.kind === 'guide'`
   is false, or drop the rail/nav overlap by omitting the guide-link `page` marker in guide routes.
6. **Test:** an accessibility assertion that a guide route produces at most one
   `aria-current="step"` (already exists) plus, if tightened, at most one `aria-current` overall.

## Clean fix list
- **F1 (apply):** guard the `decodeURIComponent` in `HELP.parseHelpHash`'s search branch — one
  `try/catch`, mirroring `parseConfigHash`.
- **F2 (apply):** re-hint the current view when the `/api/help` manifest first arrives (boot
  one-shot or `setData` readiness callback).
- **F3 (confirm only):** leave as-is unless a screen-reader pass objects.