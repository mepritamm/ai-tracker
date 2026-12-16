# Files/Links group-by: adversarial review B (client side)

Reviewed commit af274c9 (branch files-panel-grouping, base bd7ac33). Scope: `aitracker/web/app.js` (deriveLinks),
`aitracker/web/ext_cr_detail.js` (renderFiles, renderLinks, the group-by helpers, the mergeTimeline file rows),
`aitracker/web/ext_cr_detail.css`, `tests/test_cr_group_by.py`.

VERDICT: the claim does not fully hold. The grouping renders correctly, and the load-time, XSS and
stale-mode checks pass. But the copy button, which the user explicitly asked for, fails on any non-secure
origin because it forks app.js's copy helper and leaves out the fallback. The tests also do not cover the
two pieces of click wiring the user's decisions depend on.

Method: I did not edit the worktree. I copied `aitracker/` and `tests/` to the scratchpad, applied each
mutation to the copy, and ran `unset TRACKER_AUTH OR_KEY_CMD; python -m unittest tests.test_cr_group_by
tests.test_files_display tests.test_links_liveness tests.test_cr_timeline tests.test_cr_logic`. I used
`page.build_page()` through the test helpers and a node probe for the classification edge cases.

## Checks that passed (no finding)
- **Load-time:** `node --check` passes on app.js and ext_cr_detail.js. ext_cr_detail.css has 104 `/*` and
  104 `*/`, and 466 `{` and 466 `}`.
- **XSS:** every interpolated value is escaped with `esc()` (ext_cr_detail.js:89, which escapes `& < > " '`):
  the group label, data-panel, data-mode, data-copy, href, title, the link label and the file label. The
  only unescaped value is `aria-label`, and it is a constant. `validGroupMode` uses `hasOwnProperty`, so
  `__proto__` and stale values fall back to the default (tested).
- **Duplicate listeners:** none. The click handler is delegated and bound once per node
  (ext_cr_detail.js:1818). Panel re-renders only replace innerHTML.
- **Group-by state:** it survives the 2 s re-render. `ui` lives for the page load and `groupMode` reads
  `ui.groupBy`, then localStorage. A stale stored mode is validated.
- **Click while loading:** a group-by click before a session loads would hit `renderFiles(…, null)`, but it
  cannot happen. `.crd-is-loading .crd-col-body` is `visibility:hidden` (css:2303).
- **Classic dashboard:** `renderLinksPanel` uses only generated, worked and total. The new fields are
  additive, `Object.create(null)` with `Object.keys` is safe, and test_classic_markdown_and_links,
  test_links_liveness and test_files_display all pass.
- **Edge cases:** an empty group is impossible because groups are created on first row. "who" with no agent
  data gives one "main session" group. Ordering is stable (Map insertion order and input order).
- **Shared seam:** link `kind`, `host` and `label` are computed once in the shared `deriveLinks`. Files read
  the server's `rel`, `dir`, `ext` and `absolute`, which `annotate_liveness` fills for every provider
  (the Auggie route is asserted in test_auggie_drilldown).

## Findings

### B1 (HIGH): the copy button forks app.js's copy helper and has no fallback, so it fails over plain http
- **Defect:** `copyEvidence` (ext_cr_detail.js:2958-2967) throws "Clipboard unavailable" whenever
  `navigator.clipboard` is missing and shows "failed". It never tries the textarea/execCommand fallback.
  `navigator.clipboard` is undefined on any non-secure origin, for example the dashboard opened over LAN or
  a Tailscale IP at `http://100.x.y.z:8790`. app.js already has `copyText(text, done)` (app.js:3011) with
  exactly that fallback (`fallbackCopy`). The other CR modules reuse it on purpose: the note-copy comment at
  ext_cr_detail.js:2018-2025 and ext_cr_term.js:1040 both say "rather than reimplementing".
- **Repro:** open a session over `http://<LAN-ip>:8790`, then press "copy" on a file row. Actual: the button
  reads "failed" and the clipboard is unchanged. Expected: the full absolute path is copied, which is the
  user's decision ("copies the FULL absolute path").
- **Fix direction:** route the copy through the existing `copyText`. Keep: the `data-copy` value, the
  "copied" feedback, the disabled state when there is no absolute path, and the rule that the button never
  opens the diff. Do not write a third fallback implementation.
- **Way:** replace the body of `copyEvidence(button)` with this:
  ```js
  var value = button.getAttribute("data-copy"); if (!value) return;
  var done = function () { button.textContent = "copied"; setTimeout(function () { button.textContent = "copy"; }, 1500); };
  if (typeof copyText === "function") copyText(value, done);
  ```
  This one call serves both the Files and the Links rows.
- **Test:** in test_cr_group_by, set `navigator.clipboard` to undefined and stub `document.execCommand`
  (record that it was called with "copy" and return true). `document.createElement`, `body.appendChild` and
  `removeChild` need stubs too if the preamble lacks them. Call `copyEvidence` and assert that execCommand
  ran and the button reads "copied". The test is red on af274c9, which never calls execCommand.

### B2 (MEDIUM): no test exercises the real click dispatch, and the stopPropagation assertion guards nothing
- **Defect:** `test_renderers_and_copy_feedback` checks that `copyEvidenceClick` calls `stopPropagation` on
  a fake event. In the real page the diff does not open because the delegated handler's
  `ev.target.closest("[data-act]")` finds the copy button's own `data-act="copy-evidence"` before the row's
  `data-act="file-row"`. stopPropagation runs inside that same handler, so it cannot affect the switch.
  The `case "group-by":` branch (ext_cr_detail.js:2048-2058) is not exercised by any test.
- **Repro (mutations on the scratch copy, five test modules):**
  - remove `data-act="copy-evidence"` from `copyButton`: **all OK**, yet in the real page clicking copy now
    opens the diff and copies nothing;
  - delete the group-by re-render (both `renderFiles` and `renderLinks` lines): **all OK**, yet clicking a
    mode does nothing until the next poll;
  - delete `ui.groupBy[panel] = mode;` or the `localStorage.setItem`: **all OK** (each alone is masked by
    the other);
  - delete `event.stopPropagation()`: **FAILED**. The only red test is the one guarding the inert line.
- **Fix direction:** test through the delegated handler, with a click on the copy button inside a file row.
  Do not change the production dispatch.
- **Way:** in node, build a minimal fake `node` that records the listener `addEventListener("click", fn)`
  registers. If mounting is too heavy, export the handler's `act` switch as `_internal.onDetailClick(ev, ui, ctx)`
  (a one-line refactor). Then dispatch a fake event whose `target.closest("[data-act]")` returns the copy
  button inside a row, and assert that `ctx.dialog` was not called and the copy ran. Next, dispatch a
  group-by event with `data-panel="files" data-mode="type"` and assert that `ui.groupBy.files === "type"`,
  that `localStorage["cr.groupBy.files"] === "type"`, and that the files panel body now has the "MD" header.
  If B1 lands, drop `copyEvidenceClick` and its stopPropagation test (see Overengineering).
- **Test:** the tests above go red under the first two mutations listed.

### B3 (MEDIUM-LOW): the new buttons are about 20 px tall on phones, inside a 44 px row whose tap opens the diff
- **Defect:** the `@media (max-width: 480px)` block (ext_cr_detail.css:2205-2230) sets a 44 px minimum on
  every dense row and on the timeline chip buttons. It does not cover `.crd-groupbar button` or
  `.crd-copy-evidence` (css:1165, about 10.5 px font plus 3 px padding).
- **Repro:** on a phone viewport, aim for "copy" and miss by a few px. The row's `file-row` action opens
  the diff modal. The tracker-gap skill requires a new control to work on desktop, tablet and phone.
- **Fix direction:** add the two selectors to the existing touch-target rule. Do not change desktop density.
- **Way:** add `.cr .crd-groupbar button, .cr .crd-copy-evidence` to the
  `.cr .crd-timeline-filters button { min-height: 44px; }` rule in that media block, or give the copy button
  a `::before` hit-area extension in the same style as `.crd-iconbtn::before` (css:2195).
- **Test:** a CSS regex assertion in test_cr_group_by, in the same style as
  `test_group_headers_preserve_case`. Inside the `max-width: 480px` block, `crd-copy-evidence` and
  `crd-groupbar button` must appear in a rule with `min-height: 44px`. It is red today.

### B4 (LOW): `_dlKind` puts local files whose path contains `/pull/<n>` or `/pull-requests/<n>` under PRS, and checks the query string too
- **Defect:** in app.js:2034 the PR regex runs on the whole string before the `!host` check.
- **Repro (node probe):** a created file `/Users/me/repo/reports/pull/1234-review.md` gives kind `"pr"`, so
  it is listed under "PRS" with the label `reports/pull/1234-review.md`. `/docs/pull-requests/12.md` also
  gives `"pr"`. `https://foo.atlassian.net/browse/X-1?x=/pull/3` gives `_dlKind` `"pr"`. Expected: `file`,
  `file`, `jira`.
- **Fix direction:** only an http(s) URL path, with the query and hash removed, can be a PR, or anything
  that came from `prs[]`. Do not touch the text-scan skip at app.js:2087, which is the same as base.
- **Way:**
  ```js
  if (fromPr) return "pr";
  if (!host) return "file";
  var path = url.replace(/^https?:\/\/[^\/?#]+/i, "").split(/[?#]/)[0];
  if (/\/(pull|pull-requests|merge_requests)\/\d+/.test(path)) return "pr";
  ```
- **Test:** add to `test_link_classification_and_labels` a created file at `/w/p/reports/pull/12-review.md`
  and assert that its kind is `file`. It is red today.

### B5 (LOW): the `mergeTimeline` change to `target: f.rel || f.path` is untested
- **Defect:** reverting it (ext_cr_detail.js:793) keeps all five modules green. The timeline-entry dialog
  (ext_cr_detail.js:3856) now shows the relative path, while Read rows still show absolute paths. The plan
  scoped that out on purpose, as a follow-up.
- **Fix direction:** keep the behaviour and add the missing test.
- **Way and test:** in test_cr_timeline (or test_cr_group_by), call
  `mergeTimeline({files:[{path:"/w/a/b.py", rel:"a/b.py"}]})` and assert that `target === "a/b.py"`, and
  that a legacy file without `rel` gives `target === path`. It is red on revert. Mention the Read-row
  asymmetry in the PR body.

### B6 (LOW): Source mode lost its header colours and the "· referenced or fetched" text
- **Defect:** `groupedHtml` emits a bare `crd-link-group`, so the base header classes `crd-link-generated`
  and `crd-link-worked` (css:1168-1169, now dead) and the "N · referenced or fetched" suffix are gone. The
  plan said source mode keeps "same labels, same order".
- **Fix direction:** either accept it and delete the dead CSS, or let `labelOf` and the group carry an
  optional class.
- **Way:** the smallest option is to delete css:1168-1169. Do not add a class plumbing layer only for this.
- **Test:** none if accepted. If the classes are kept, assert that `linksHtml(links,"source")` contains
  `crd-link-generated`.

### B7 (LOW, judgement; no change unless the user wants it): kind groups appear in first-appearance order and some hosts fall into WEB
- In Kind mode the headers appear in the order kinds first show up, not in the order the user listed
  (PR, Jira, Confluence, Slack, GitHub, localhost, local file, other web). With polling and newest-first
  data, folder groups and kind groups move around as activity changes. The plan chose first-appearance on
  purpose.
- `www.github.com` and `gist.github.com` go to WEB, and so do on-prem Jira, `atlassian.net/issues/?jql=`
  and Azure DevOps `/pullrequest/<n>`. The plan lists this as a known risk.
- **Direction:** ask the user. If they want a fixed order, sort the kind groups by a constant
  `KIND_ORDER` array in `linksHtml` only, keep first-appearance order for every other mode, and add one
  assertion on the header order.

## Overengineering
- `copyEvidenceClick` exists only to call `stopPropagation`, which is inert inside the delegated handler
  (B2), and to give the test something to assert. With B1 it collapses to a direct `copyEvidence(t)` call
  in the switch.
- `if(fromPr)e.kind="pr"` on dedupe (app.js:2054) is effectively dead. PR URLs are skipped by the text
  scan, and files never pass `fromPr`. It is harmless, so delete it only if you are touching the line.
- Nothing else is wider than its defect. GROUP_MODES and the shared groupRows/groupedHtml/groupBarHtml are
  the right size.

## Overall clean fix list
1. **B1:** `copyEvidence` calls the existing app.js `copyText(value, done)`. Add a test for the
   no-clipboard fallback.
2. **B2:** test through the delegated click dispatch: a copy click inside a row must not open the diff,
   and group-by must update state, localStorage and the panel. Drop the `copyEvidenceClick` wrapper and its
   stopPropagation assertion.
3. **B3:** add `.crd-groupbar button` and `.crd-copy-evidence` to the 44 px touch-target rule in the
   `max-width: 480px` block. Add a CSS assertion.
4. **B4:** in `_dlKind`, check `fromPr`, then `!host` returns file, then the PR regex on the URL path only.
   Add a local `/pull/<n>` file test case.
5. **B5:** add a `mergeTimeline` `rel` test. Note the Read-row asymmetry in the PR body.
6. **B6:** delete the dead `.crd-link-generated`/`.crd-link-worked` CSS, or document the change.
7. **B7:** ask the user about a fixed kind order. Otherwise make no change and document it.
