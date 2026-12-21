# Control Room module — post-implementation adversarial review

Reviewer: fable (adversarial). Scope: `ext_cr*.css/js` (board, boot, detail, dialogs, term),
`ext_insights.js`, `ext_zz_insights.css`, `ext_z_lineage.css`, `test_cr_*`. Worktree
`.claude/worktrees/ui-normalise`, base `personal/main 84cd7b3`. Gate spot-checks green
(`test_cr_modal_stack`, `test_cr_msgmodal_light_theme_bridge`, `test_cr_dialog_theme_and_close_label`,
`test_cr_logic`, `test_cr_dialogs_markdownfork_and_scrim`, `test_cr_detail_agents_pill_and_markdown`
— 129 tests, all OK). Verdict per finding: confirmed by reading the shipped code, not the report.

Summary counts: **0 blocker · 2 major · 3 minor**.

---

## Finding 1 (MAJOR) — light-mode `#msgmodal` bridge survives palette parity; a view-scoped colour block
`aitracker/web/ext_cr_boot.css:174-235`

**(1) Defect.** The old dark bridge was deleted (and `test_cr_msgmodal_light_theme_bridge.py`
now asserts `#nextRoot.is-dark` is absent), but the **light** half was kept: a block of
`:root:not([data-theme="dark"]) #nextRoot:not([hidden]) ~ #msgmodal …` rules that set `color` /
`background` / `border-color` on the shared narration overlay's children. PP0 gave classic and CR
one semantic token set on `:root`, and `#msgmodal` is a sibling of `#nextRoot` (a `:root`
descendant), so this block is either redundant or a divergence — and it is a divergence:

- `.pp` → `var(--text-muted)` (#877866) vs classic `app.css:393` `.modal .mh .pp { color: var(--text-faint) }` (#A89C8B, `tokens.css:379`).
- `.x:hover` → `background: var(--fill-row-hover)` vs classic `app.css:395` `background: var(--line-default)` (#877866).
- `.mdbtn:hover`/`.mbtn:hover` → `border-color: var(--line-focus)` vs classic `app.css:398/401` `border-color: var(--accent)`.

Repro (light mode): open the same narration dialog once from classic and once from Control Room.
Subtitle grey differs (#A89C8B vs #877866) and the close-button hover fill differs. That is a
classic↔CR palette divergence on a shared overlay — exactly what the user asked to remove ("fix
the color palletes if any … not matching … and vice-versa"), and a `data-*`-less view scope that
evades the §10.4 `test_no_view_scoped_colour` guard (its selector contains neither `data-view` nor
`data-region`).

**(2) Fix direction.** Delete the whole bridge. After PP0 both views resolve identical `:root`
semantic tokens; `#msgmodal` inherits them with no bridge. Do NOT keep it "as defensive no-op"
(today it is not a no-op) and do NOT leave it while changing the tokens it read. If any residual
classic↔CR difference genuinely needs fixing (e.g. `--text-faint` vs `--text-muted` downstream),
that is a token-convergence change (unify the tokens, or re-point `app.css`'s `.pp` at
`--text-muted`), never a view-scoped CSS bridge.

**(3) The way.** Delete `ext_cr_boot.css` rules `:root:not([data-theme="dark"]) #nextRoot:not([hidden]) ~ #msgmodal …` (≈lines 173-235, through the `.mdt th/.mdt td` and `.mdh` rules). Flip
`tests/test_cr_msgmodal_light_theme_bridge.py` Task-1 from "the light bridge exists (≥10 rules)"
to "no `#msgmodal` colour rule is scoped by `#nextRoot`" (sibling of the already-shipped
`test_the_dark_token_clone_is_gone`).

**(4) Test that proves it.** Extend §10.4's parity guard (or add to this file): assert no rule in
any web CSS whose selector contains `#nextRoot` (or `[hidden]`, or an `[id]`) declares a
colour-valued property — red today (this block), green after deletion. Re-inserting one bridge
line makes it red again.

---

## Finding 2 (MINOR) — CR toasts lost `role=status`/`aria-live` and pause-on-hover when moved to `UI.toast`
`aitracker/web/ui.js:806-840` (`toasts`/`toast`), `aitracker/web/ext_cr_dialogs.js:305-322`

**(1) Defect.** The CR `toast()`'s shared branch delegates to `UI.toast`. The old CR toast carried
`role="status"` per toast and `aria-live="polite"` on the host (`ext_cr_dialogs.js:415`); the shared
`toast()` builds `.ui-toast` with neither, and `toasts()` hosts it in a container that also carries
no `aria-live` (see Finding 3). Screen readers no longer announce CR confirmations. Additionally the
shared path does a flat `setTimeout(ms)` with no `mouseenter`/`focusin` disarm, so the CR spec's
"pause on hover / never auto-dismiss while focused" (`ext_cr_dialogs.js` NOTE) is lost — a 12 s
"tunnel restored" toast with an action button disappears under a hovering pointer. The shared branch
also `return function () {}` instead of a live dismiss handle (latent today — no caller captures it —
but a contract change).

**(2) Fix direction.** Rebuild a11y + pause on the shared toast so every consumer inherits it, not
per-view. Add `aria-live="polite"` to the toast host and `role="status"` to each `.ui-toast`; disarm
the timeout on `mouseenter`/`focusin`, re-arm on `mouseleave`/`focusout` when `!document.hidden`; return
a real dismiss closure (or the timeout id). Must NOT re-introduce the desktop `Notification()` path
(FIX 3's removal is correct and stays).

**(3) The way.** Edit `toasts()` to attach `setAttr(host, "aria-live", "polite")` and `role="status"`
on each `toast()` element; wrap the timeout in the same arm/disarm shape the legacy CR branch used
(without `document.hidden` deadlock — keep `arm()` gated on visibility). This is the shared seam; the
classic `toast()` wrapper (H) inherits it.

**(4) Test that proves it.** Extend `test_cr_modal_stack.py`'s `test_toast_goes_to_the_shared_host`
to also assert the host has `aria-live="polite"` and the toast `role="status"`; add a
`test_ui_widgets` case asserting the timer is cleared on `mouseenter` (fake timers, like the preamble).

---

## Finding 3 (MINOR) — `.ui-toasts` stack CSS is dead; CR toasts render in the classic `#toasts` geometry
`aitracker/web/ui.js:807-817`, `aitracker/web/ui.css:424-462`, `aitracker/web/index.html:234`

**(1) Defect.** `toasts()` first does `getElementById("toasts")` and returns the **classic** host
(`index.html:234` `<div class=toasts id=toasts …>`). The host therefore never carries class
`ui-toasts`, so the shared stack's token geometry (`right:var(--space-4)`, `bottom:var(--space-4)`,
`gap:var(--space-2)`, `max-width:360px`, `ui.css:424-432`) is dead, and `.ui-toast` elements inherit
the classic container (`app.css:462`: `right:18px;bottom:18px;gap:10px;max-width:340px`). Not a crash,
but the shared `.ui-toasts` block is unreachable CSS and the two hosts silently disagree.

**(2)/(3) Fix direction + way.** Drop the special-case `#toasts` reuse in `toasts()` and let the shared
host be `.ui-toasts` — OR, to keep one element, give the classic host the `ui-toasts` class and fold the
geometries. Either way there must be exactly one host class and one geometry. Do not create a second
stack for classic.

**(4) Test.** `test_page_bundle`/"served page" assertion that exactly one toast host exists and it
carries `ui-toasts` (or the tokens resolve to the same box), so the dead-rule cannot silently return.

---

## Finding 4 (MAJOR) — G2 detail primitive migration not done; intra-CR button divergence + false report
`aitracker/web/ext_cr_detail.js` (≈40 legacy class emissions), `aitracker/web/ext_cr_detail.css:447-458`

**(1) Defect.** G2's class-name swap did not land. `ext_cr_detail.js` still emits
`crd-btn`/`crd-btn-solid` (9+), `crd-iconbtn` (3), `crd-note-chip` (4), `crd-pill-state` (3),
`crd-statchip` (4), `crd-seg` (dozens) — with only **3** `UI.*` primitive adoptions in the whole file —
while G1 board is fully migrated (20 `UI.*` calls, zero `cr-btn`/`cr-orb-pip` emissions). The CSS was
re-tokened (`.crd-btn-solid`, `.crd-iconbtn` etc. now read semantic tokens, so no hex palette), but the
shared-primitive layer was not adopted. Consequence: detail's solid button keeps its dark-mode inversion
`[data-theme="dark"] .crd-btn-solid, .crd-btn-outline { background: var(--text-primary); color:
var(--surface-inverse) }` (`ext_cr_detail.css:452-455`) while the board's migrated
`UI.button(kind:"solid")` renders sage (`--fill-action`/`--text-on-action`) — the two halves of the same
Control Room no longer match, which is the "not matching" the user asked to fix (and §10.5's concept-pair
list checks `a`, focus ring, `.chip ↔ .ui-chip`, but not `.crd-btn-solid ↔ .ui-button[solid]`, so it slips
the parity probe too).

**(2) Fix direction.** Complete G2 as planned: `.crd-btn*` → `UI.button`, `.crd-iconbtn` →
`UI.button(kind:"icon")`, `.crd-seg` → `UI.seg`, `.crd-note-chip`/`.crd-pill-state`/`.crd-statchip` →
`UI.chip`, `.crd-panel` → `UI.card`, then delete the now-dead `crd-*` rules. Must NOT fork a parallel
button/tab/chip style to keep the inverted look — adopt the board's primitive look so detail and board
agree. If deferral was intended, the G2 report must say so plainly; as it stands the report is false.

**(3) The way.** Sweep `ext_cr_detail.js`'s `h('button', {class:'crd-btn…'})` template strings to the
`h(…)`/`UI.button`/`UI.chip` calls G1 used, and remove the corresponding `crd-btn*`/`crd-iconbtn`/`.crd-seg`
CSS blocks from `ext_cr_detail.css`.

**(4) Test that proves it.** A parity assertion that the served page contains no `crd-btn`/`crd-iconbtn`
class emissions in `ext_cr_detail.js` (mirror `test_cr_modal_stack.py:93`'s "delegates to shared UI"
style), red before the swap; plus a computed-style concept pair `.crd-panel .crd-btn-solid` ↔
`.ui-button[data-kind="solid"]` in dark (equal background/colour).

---

## Finding 5 (MINOR) — lineage connector painted one hue, comment claims "one hue per lane"
`aitracker/web/ext_z_lineage.css:6`, `aitracker/web/ext_cr_dialogs.js:3785-3793`

**(1) Defect.** The CSS comment says lanes/connectors read "one hue per lane", but
`.cr .cr-lineage-connector { color: var(--flow-2) }` hardcodes flow-2 (`#0f6b6b`) for every connector,
and `renderForkLineage` sets no per-lane/depth `--flow-N` — the SVG path uses `stroke="currentColor"`.
Every connector in a multi-fork lineage renders teal; the comment is wrong.

**(2)/(3) Fix direction + way.** Either set `line.style.color = 'var(--flow-' + ((depth - 1) % 5 + 1) + ')'`
per row (the "lane" = depth reading), or, if a single accent hue is honestly intended, drop the "one hue
per lane" sentence so the doc matches the code. Do not add a second lineage palette.

**(4) Test.** Node harness over `renderForkLineage` asserting two depths ≥1 produce different
`style.color` (or, if single-hue, update the comment and assert one hue); red while the comment/code
disagree.

---

## Clean fix list (every accepted fix, folded)

1. **Delete the light `#msgmodal` bridge** (`ext_cr_boot.css` ~173-235) + flip `test_cr_msgmodal_light_theme_bridge.py` Task-1 to assert absence + add a `#nextRoot`-scoped colour guard to the parity test. *(Finding 1)*
2. **`ui.js` toast a11y + pause:** `aria-live="polite"` host, `role="status"` per toast, hover/focus disarm of the timeout, real dismiss return; extend `test_cr_modal_stack`/`test_ui_widgets`. *(Finding 2)*
3. **Single toast host:** make `#toasts` carry `ui-toasts` (or stop reusing it); delete the dead `.ui-toasts`/`.toasts` geometry ambiguity; page-bundle assertion. *(Finding 3)*
4. **Complete G2 detail migration:** `crd-btn*`/`crd-iconbtn`/`crd-seg`/`crd-note-chip`/`crd-pill-state`/`crd-statchip`/`crd-panel` → `UI.button`/`UI.seg`/`UI.chip`/`UI.card`, drop dead `crd-*` CSS, unify detail solid button with board; parity test + no-legacy-emission test. *(Finding 4)*
5. **Lineage connectors:** per-depth `--flow-N` (or fix the comment); harness test. *(Finding 5)*

Gate: after fixes, re-run `tests.test_cr_*` + `tests.test_ui_*` + `tests.test_page_bundle` one module per
process (`unset TRACKER_AUTH OR_KEY_CMD`).
