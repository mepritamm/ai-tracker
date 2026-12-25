# Adversarial review — UI contract in tracker-gap + tracker-push

Reviewed against the code in this worktree (`aitracker/web/`, `tests/`), grep/sed ranges + the six
gate modules run one-per-process on `HEAD c9b3f0e`. Verdict: **ship after two edits** — no blocker,
no false-symbol, the gate runs and passes; two coverage holes and three small prose/edge nits.

Verified-correct (assumed false; checked true):
- All six gate modules exist and pass one-per-process (`test_ui_modules` 26, `test_ui_theme` 27,
  `test_ui_primitives` 22, `test_ui_widgets` 11, `test_render_smoke` 9, `test_cr_detail_regression` 9)
  — exit 0 each, with node present. No `TRACKER_AUTH` unset needed for them (static/node-shim tests,
  no server or `/api` route).
- `command -v node` gate matches the code: `test_render_smoke.py:48 _HAS_NODE = shutil.which("node")`
  under `@unittest.skipUnless(_HAS_NODE, …)`.
- Cited symbols all exist: `MANIFEST`/`REGION_MAP` + `ManifestTests` (`test_ui_modules.py`),
  `PALETTES = ("tracker", "classic")`, `ContrastTests`, `PaletteParityTest`, ratchet methods
  `test_colour_literals_ratchet`/`test_fallback_ratchet`/`test_zindex_ratchet`/`test_undefined_var_ratchet`
  (824–833), `UI.button/chip/seg/card/modals/toast/tooltip/icon/nav/view` (ui.js export 1215–1233),
  `ui:navigate` (ui.js:1109), the `hidden` rule `:is([class^="ui-"], [class*=" ui-"])[hidden]{display:none!important}`
  (ui.css:605), `tests/fixtures/render_smoke/` (dom_shim.js, claude/, auggie/).
- Palettes are `tracker`/`classic` in code → tracker-gap's "both palettes (`tracker` and `classic`)"
  is correct (Control Room is the default markerless palette). `tracker.next`/`data-palette="classic"`.
- `test_no_view_scoped_colour` and `test_focus_ring_is_the_one_shared_ring` back the contract's stricter
  claims; `test_cr_detail_regression` (A–H) backs the empty-detail regression class (icon markup kept,
  per-panel throw guards, `hidden` vs `ui-card`).
- No org/product token and no absolute home-directory path in the genuinely-new text; frontmatter parses.

## Findings

### 1. MEDIUM — the step-1b trigger is prose, not checkable. tracker-push/SKILL.md, step 1b.
The gate fires "when the push touches `aitracker/web/**` or a UI test", but no git command decides
that. The only snippets given are the **added**-file manifest check (`--diff-filter=A`), which misses a
pure **edit** to an existing web file (a literal in `tokens.css`, a fix in `ui.js`) and the whole "or a
UI test" half. An agent can silently skip the gate on exactly the change the contract exists to catch.
Direction: add an explicit trigger — union of branch-range + untracked over *both* `aitracker/web` and
the UI test modules, `--diff-filter=A` only inside the manifest sub-check (not the trigger).
Replace (the paragraph beginning "Changed-files check (push range…"):
```
Changed-files check — RUN step 1b when this union is non-empty (push range `personal/main...HEAD`
plus the working tree; no `--diff-filter`, or a pure edit escapes the gate):
  { git diff --name-only personal/main...HEAD -- aitracker/web \
      tests/test_ui_modules.py tests/test_ui_theme.py tests/test_ui_primitives.py \
      tests/test_ui_widgets.py tests/test_ui_nav.py tests/test_render_smoke.py \
      tests/test_cr_detail_regression.py
    git ls-files --others --exclude-standard aitracker/web tests; } | sort -u
The `--diff-filter=A` manifest check below stays as written, but it is the manifest check, not the trigger.
```

### 2. MEDIUM — `test_ui_nav` is a real module, demoted to "e.g.". tracker-push/SKILL.md, step 1b loop.
`tests/test_ui_nav.py` exists (8 tests) and is the ratchet for the contract's strictest rule — cross-view
navigation through `UI.nav.open(...)`/`UI.view`, no `CR.*`/classic-global read (`NavSeamStaticTests`).
Leaving it to "Add any other `tests.test_ui_*` module that exists (e.g. `tests.test_ui_nav`)" means the
literal loop never runs it. Direction: make it mandatory. Replace the `for t in …` line-list and drop the
hedge sentence:
```
   for t in tests.test_ui_modules tests.test_ui_theme tests.test_ui_primitives tests.test_ui_widgets \
            tests.test_ui_nav tests.test_render_smoke tests.test_cr_detail_regression; do
```
and replace "Add any other `tests.test_ui_*` module that exists (e.g. `tests.test_ui_nav`)." with
"The set above is the contract gate; the rest of `tests/` runs once in `make check`, so none other needs
enumerating here." (Also fixes the `test_ui_*`-glob blind spot: `test_uistate.py` is spelled without the
`ui_` separator and would be missed by that hedge.)

### 3. LOW — vendor false-block in the manifest check. tracker-push/SKILL.md, step 1b changed-files block.
"Each listed file must be a `MANIFEST` key" over `aitracker/web` contradicts the code: `_web_files()`
(test_ui_modules.py:202) walks `aitracker/web` **excluding `vendor/`** ("vendor/ is third-party and
deliberately outside the manifest", line 21). A legitimate vendored-asset add (`aitracker/web/vendor/xterm*.js`,
`mermaid.min.js`, `addon-fit.js`) would be flagged by the gate while `ManifestTests` passes. Direction:
exclude `vendor/` in the gate, mirroring `_web_files()`. Replace:
```
     { git diff --name-only --diff-filter=A personal/main...HEAD -- 'aitracker/web' ':(exclude)aitracker/web/vendor'
       git ls-files --others --exclude-standard aitracker/web | grep -v '^aitracker/web/vendor/'; } | sort -u
     Each listed file must be a `MANIFEST` key — `aitracker/web/vendor/` is third-party and outside
     `MANIFEST`, skipped here exactly as `_web_files()` skips it.
```

### 4. LOW — contrast/parity conflation. tracker-gap/SKILL.md, UI contract, "Semantic tokens only" bullet.
"pass the contrast floors in **both palettes** (`tracker` and `classic`) — `ContrastTests` and
`PaletteParityTest`" reads as if both classes check contrast. Only `ContrastTests.test_contrast_floors_and_waivers`
iterates `PALETTES × {light,dark}`; `PaletteParityTest` checks light/dark parity across the two views, not
contrast. Replace:
```
A new token gets a light **and** dark value in `tokens.css`; it must pass the contrast floors in **both
palettes** (`tracker` and `classic` — `ContrastTests`), resolve identically across the two views per mode
(`PaletteParityTest`), and put no colour on a `[data-view]`/`[data-region]` selector (`test_no_view_scoped_colour`).
```

### 5. NIT — tracker-gap `description` is 2057 chars. tracker-gap/SKILL.md frontmatter.
Already ~1800 before this edit and lengthened further; well past the ~1024-char description guidance
(valid YAML, so not a functional break — but it dilutes skill matching). Optional, pre-existing in large
part; if trimmed, cut the non-UI clauses, not the new UI sentence.

### 6. INFO — tracker-push `description` line re-emits pre-existing tokens. tracker-push/SKILL.md frontmatter.
The modified `description` line is one YAML line, so the append forces the whole line to show in the diff;
it still carries the pre-existing work-account name and personal-remote identity (org/host tokens).
These are not newly added — the new sentence is clean — so this is a note, not a blocker. No work-org,
`PROJ-`, assistant or internal-portal token appears in any new text.

## Verdict
No blocker, no invented symbol, no "second full suite" (step 1b runs six targeted modules; the full suite
still runs once in the commit hook's `make check`). Apply #1 and #2 (mandatory before next use), take #3
and #4, #5/#6 optional.