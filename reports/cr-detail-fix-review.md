# Adversarial review — Control Room detail empty (fix-cr-detail-empty)

Reviewer assumes the fixer's report is false until proven. Base `personal/main` dc0ac09; worktree `.claude/worktrees/fix-cr-detail-empty` (uncommitted). Read-only on source/tests.

**Verdict: the fix is sound. 0 blocker, 0 major, 4 minor (one extends fixer's own diff, two cosmetic/consistency). Every claim A–E and H re-derived true; F and G verified false-as-reported (F not a bug, G not reproduced).**

## What I actually did (evidence)
- Read brief, fixer note, `git diff` per file (small files whole; ext_cr_detail.js in targeted ranges).
- Traced the `html:` convention: `uiButtonHtml` (ext_cr_detail.js:172), `uiChipHtml` (:196), the statchip inner (:1173), the model/effort buttons (:3733–3736), `UI.button/chip/icon` in ui.js (:257 html applyProps, button :382, chip :342).
- Traced `safeRender` (:2505), `renderUpdate` top (:2535), `CR.detail.stale` (:2484), the outside-renderUpdate calls (:2182, :4082 timeline paging; app.js:1369 classic).
- Ran `tests.test_cr_detail_regression` (6/6 OK, 2.0 s) and `tests.test_render_smoke` (9/9, 1.8 s), `unset TRACKER_AUTH OR_KEY_CMD;`.
- A/B: extracted pristine dc0ac09 web via `git archive dc0ac09 aitracker/web` to scratchpad, ran the new module against it → **4 FAIL + 2 ERROR** (matches fixer's "4 fail + 2 error" exactly). The two `ERROR`s (context toggle + banner) are `probes[0]` IndexError — the probe never fires because renderHeader throws and blanks the pass, which is precisely the regression the tests exist to catch.
- Inspected dom_shim.js (679 lines): innerHTML setter parses fragments (so `.crd-ico` becomes queryable), `querySelector→null` so `null.innerHTML` throws like a browser, `hidden` is a real boolean property. It does NOT mask the A bug or any of the others.
- No server/Chrome started; no PIDs to stop.

## Per-cause verification

**A (header throw via `opts.html`) — CONFIRMED FIXED, no XSS.** `html = typeof opts.html === "string" ? opts.html : (opts.html ? label : null)` resolves both conventions; the primitives-ready path calls `UI.button("", opts)` (ui.js's `button()` ignores `opts.html`) then `el.innerHTML = html`. Every `html:` string in ext_cr_detail is static ("Search"/"Flag"/"Rename") or esc-built (`'model · ' + esc(modelLabel) + modelMark`, statchip `esc(label)+esc(value)`). No untrusted session data raw. The same convention is NOT duplicated elsewhere: other files call `UI.button`/`UI.chip` directly with `icon:`/text, never `html:`; board/dialogs use their own `h()` helper (pre-existing, out of diff).

**B (per-panel guard `safeRender`) — CONFIRMED SOUND.** Does not "break keep-last-good": it renders every panel that succeeds, error-notices the one that threw, then `CR.detail.stale(sid,"render error")`. Does not "mark stale forever": `renderUpdate`'s top block (:2551–2553) clears `crd-is-refreshing` and removes `data-snap` on every clean poll. Does not "spam" on a persistent error: the notice repaint and `stale()` are idempotent; the 2 s `console.error` is correct surfacing of a live bug. One semantic wrinkle (note, not a fix): reusing `stale()` paints a "refreshing / render error" snapshot label on the whole header when the data is actually fresh and one panel failed — self-heals next poll.

**C (both progress panels + `[hidden]` CSS) — CONFIRMED FIXED; no duplicate to remove.** There was exactly one `applyProgressView` call in renderUpdate (now guarded); no second call existed at dc0ac09. Real cause of symptom 2 is A (applyProgressView never ran). The ui.css rule `:is([class^="ui-"],[class*=" ui-"])[hidden]{display:none!important}` is scoped to ui-* and has no competing non-`none` `display:!important` (grep-confirmed: the only other `display:...!important` rules are all `none`). It is redundant *inside* `.tracker-next` (ext_cr.css:74 already hides `[hidden]`) but harmless/defensive. Classic markup carries no ui-* classes → unaffected.

**D (icon-only context toggle) — CONFIRMED, one nit.** `ico("diagram")` resolves in all 3 styles (`ICO_EMOJI["diagram"]="📊"`, `ICO_TEXT="▦"`, sprite `#i-diagram`); `<button>` is keyboard-accessible; `contextSeriesSetOpen` (app.js:1627) manages `aria-expanded`+`table.hidden`. Nit = finding M1 (dropped `title`, no `UI.tooltip` — see below).

**E (icons/pills empty) — CONFIRMED consequence of A, no separate defect.**

**F (health banner) — VERIFIED NOT A REGRESSION.** `git log 4578988..dc0ac09 -- aitracker/health.py aitracker/web/ext_health.js aitracker/server.py` → only bfd3e1b (the normalisation rename); `health.py`'s "Not checked yet. Open Config → …" (health.py:92/130/142) is unchanged text tied to the lazy `ok:None` idle state. `ext_health.js` mounts after `.cr-topbar` (ext_cr_board.js:904 emits it), fetches `/api/health` at start + 60 s, filters `ok===false||ok===null||optional`. "Never resolves until Config" is pre-existing server laziness (background caches build, Config probes run), true at 4578988. The banner renders idle rows because the checks genuinely haven't run — not because the normalisation broke the poll.

**G (overflow) — NOT REPRODUCED, no fix shipped.** Nothing to break. Automatable harness cannot test layout (shim has no CSS/flow), so G rests on the fixer's headless-Chromium matrix (1280/1440/1840 × light/dark × CR/classic, 0 console errors, no horizontal overflow); I did not independently re-probe with Chromium. Note: overflow has no offline regression test — acceptable since no code changed, but it remains unguarded.

**H (dead fallbacks) — CONFIRMED FIXED; red test proves base still carries the dead reads.**

## Findings (severity-tagged)

**M1 (minor) — icon-only toggle lost hover discoverability.** `shared.js:1346` `.ctx-toggle` now has `aria-label` only; the fixer deliberately dropped `title` "for a ratchet", but this string path never runs through `UI.tooltip()` (whose title→`data-ui-title` move is the ratchet), so a plain `title="Context history data"` is harmless here and restores the hover hint a sighted mouse user loses versus the original self-labelled button (both views).
- Fix direction: add `title` on this one static-string button; do NOT make text visible again (smoke test asserts no visible "Context history data" in both views).
- Red test: extend `test_context_toggle_is_icon_only` to also assert `tog.getAttribute("title") === "Context history data"` (red before, green after); no visible-text regression.

**M2 (minor, cosmetic, pre-existing relative to the fix) — `.crd-images` label centred.** `decoratePanel` makes `.crd-images` (the only raw `.crd-panel` with no `.crd-panel-head`/`__label`) a flex `.ui-card`, centring its "Images (N)" toggle. No other panel is affected (heartbeat/spine/timeline raw panels all carry proper head+label). Fixer's own direction is right: `.cr .crd-images.ui-card{display:block}` in ext_cr_detail.css. Optional.

**M3 (minor, consistency) — "every renderer guarded" is overclaimed.** Two `renderTimelineEntries` event-handler calls (ext_cr_detail.js:2182 filter swap, :4082 scroll-appended paging) and header re-renders from click handlers run outside `renderUpdate` unwrapped. A throw there is an uncaught handler error — it cannot blank the whole detail (pre-fix behaviour too), so not a regression, but the fix's stated invariant doesn't cover them. Direction: either extend `safeRender` to those two handlers or state they are intentionally unguarded; no behavioural change required.

## Tests: non-vacuous, fast, in the gate
Real assembled page (`page.build_page()` bundle) run under node + a non-masking DOM shim, driven with payloads produced by the real `parse_session`/`parse_auggie` (synthetic logs), both views × both providers → catches the exact render-path regression the whole Python suite missed. 6+9 tests, ~2 s, ~95 MB RSS (no OOM risk). Auto-discovered by `make check` (`unittest discover -s tests`), so the regression is now gate-pinned. Red-on-base independently reproduced (4 FAIL + 2 ERROR).

## Clean fix list (all minor; nothing blocks merge)
1. `shared.js:1346` — add `title="Context history data"` to `.ctx-toggle` (M1) + the title assertion in the test.
2. `ext_cr_detail.css` — `.cr .crd-images.ui-card{display:block}` (M2, optional cosmetic).
3. Wrap or openly exclude the two unguarded timeline handler renders (M3, optional consistency).

PIDs stopped: none — no server/Chrome started; only short-lived `python3 -m tests.*` processes, which exited.
