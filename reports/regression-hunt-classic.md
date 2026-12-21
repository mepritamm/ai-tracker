# Regression hunt — CLASSIC dashboard view + terminals + launch (4578988..dc0ac09)

Scope: adversarial hunt. Read-only on source/tests; live server on :8855 + headless Chromium (Playwright 1.44 / chromium-1117). Known-bug area (`fix-cr-detail-empty`, Control Room session detail) was read-only and excluded from new findings.

## Verdict

**Classic view is NOT regressed by the UI normalisation.** Live end-to-end exercise produced zero console errors, zero page errors, and zero HTTP ≥400 in the classic path. The one error found is in the Control Room detail path — already owned by the parallel fix agent.

## Live results (headless Chromium, server :8855)

- Session list renders: 904 `.sitem` rows; first session `pick()` → detail renders real content (no raw "Context history data" label, no Heartbeat/Progress double-spinner, no blank panel).
- Theme toggle `#themebtn` flips `:root[data-theme]` light→dark correctly.
- View switch: `?ui=next` → `data-view="cr"`, `?ui=classic` → `data-view="classic"` round-trips.
- Launch picker: `+ New Claude session` opens `.modal.cwdmodal`; **Escape closes it** (legacy Escape path works).
- Terminals: `+ New terminal` / `+ New Claude session` / "Manage terminals" buttons render; no error on render. (No live pty was spawned — kept side-effect-free.)

## Findings

### 1. [Overlap — known bug, not new] Control Room `detail.update` TypeError — major
- **Defect**: `[CR] detail.update threw TypeError: Cannot set properties of null (setting 'innerHTML')` at `renderHeader` (`ext_cr_detail.js:2663`), wrapped by `ext_cr_boot.js:1031`. Triggered on any CR session-detail load.
- **Repro**: load `/?ui=next` with a session selected → console error; CR detail stays empty.
- **Direction/way**: this is the mechanism behind the known "detail shows Loading then every panel empty" bug the parallel agent (`fix-cr-detail-empty`) is fixing. Not a classic-view regression; report-only, handed back for dedup.

### 2. [Minor, not a bug] Redundant double-quote re-escape after new esc
- `esc(x).replace(/"/g,"&quot;")` at `shared.js:1087` (`modelChipHtml`), `app.js:401`, `app.js:1225`. New `UI.esc` (ui.js:194) already escapes `"`→`&quot;`, so the `.replace` is dead code. Harmless (correct result), but shows these call sites were authored against the old `&<>`-only esc and never revisited.
- No functional regression; low-priority cleanup.

### 3. [Resolved — not weakened] "Weakened test" probes
- `test_classic_markdown_and_links.py::test_quote_never_breaks_out_of_href`: `assertNotRegex(quote, r"<a [^>]*onmouseover")` was replaced by `assertNotIn('"onmouseover', quote)` — intentional, with a comment citing the S4 esc change. XSS guards survive (`<img onerror>` → `&lt;` in `test_cr_heartbeat_ui.py:233`; `javascript:` href in `test_classic_markdown_and_links.py:584`).
- `.tsplit` readonly guard moved to `shared.css`, still asserted in `test_cr_readonly_ui.py:189` and `test_term_split_menu.py:96`.
- Conclusion: no test was meaningfully weakened in this range.

## Static checks (clean)

- Full bundle parses in serve order (ui.js → shared.js → app.js → ext_*.js); `node --check` per file and on the concatenated bundle — no syntax kill, no duplicate top-level `const/let`.
- Load order correct: `SHARED_JS = ("ui.js","shared.js")` then `app.js` then sorted `ext_*.js` (page.py:14,28).
- `esc` delegate `function esc(s){return UI.esc(s)}` (shared.js:1473) preserves the old bare-name call sites.
- popOut `data-palette="${esc(pal)}"` (app.js:2043) safe — palette slugs are quote-free; theme/dark copied.

## PIDs

- Server: 8822 (killed), 5887 (killed earlier after free-port confusion).
- Chromium: per-run, all `browser.close()`d. Background `--dump-dom` (task b95xbzokf) already exited (code 144).
