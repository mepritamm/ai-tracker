# Adversarial review — diff expand + new-tab markdown (worktree `diff-expand-newtab-md`)

Reviewed uncommitted changes vs `personal/main` (app.js, ext_cr_boot.js, ext_cr_dialogs.js) against
`tracker-gap` and the plan's Implementation section. Assumed the implementer's report false.
`python3 -m unittest tests.test_cr_diff_expand_newtab` -> 9/9 OK. The 9 shipped tests pass **with the
bug below present**, because every diff fixture in the test file omits the trailing newline that real
`/api/diff` ops carry.

## Finding 1 — MEDIUM: trailing-newline artifact becomes a spurious numbered row + duplicate line number

- **Defect** `aitracker/web/ext_cr_dialogs.js:2749-2754`. `diffPopoutRows` numbers the edit's
  context/add rows with a free-running counter over `payload.lines`, but `payload.lines` comes from
  `parseDiffOpLines(lastOp.diff)` (ext_cr_boot.js:531), which keeps the trailing `""` that
  `"\n"`-terminated diffs always produce, while `after = _afterLines(...)` (line 2742, app.js:2570)
  strips exactly that trailing line. The counter therefore consumes one extra row beyond `after.length`.
- **Repro** (input) `fileText="a\nb\nX\nc\nd"`, `diff="-old\n+X\n"` (real op shape: trailing newline).
  `parseDiffOpLines` -> `[{del "old"},{add "X"},{type:null,text:""}]`.
  Actual `diffPopoutRows(payload,{up:0,down:20})` -> `[bar up n2, {del no:null}, {add no3 "X"},
  {null no4 ""}, {null no4 "c"}, {null no5 "d"}]`.
  A spurious blank row numbered `4` appears, and the real file line `c` is **also** numbered `4`
  (duplicate). With `down:0` the spurious blank `no4` row still renders above the "…below" bar.
  Expected: no `{type:null,text:""}` row; `c`=4, `d`=5, line numbers unique.
- **Fix direction** Number the non-del rows from the already-trimmed `after` sequence, not from a
  counter over raw `payload.lines`; skip any non-del entry beyond `after.length`. Must NOT change
  `parseDiffOpLines` itself (its `no` field also feeds the unanchored snippet fallback and the
  adds/dels counts) and must NOT touch classic `renderOpDiff` (it shares the same `_afterLines` but
  renders no per-line file numbers, so it is unaffected).
- **Way** `ext_cr_dialogs.js:2749-2754`. Replace the `var no = at; ... no += 1` loop with a pointer
  into `after`:
  ```js
  var ai = 0;
  (payload.lines || []).forEach(function (l) {
    if (l.type === 'del') { rows.push({ type: 'del', no: null, text: l.text }); return; }
    if (ai >= after.length) return;            // drop the stripped trailing artifact
    rows.push({ type: l.type, no: at + ai + 1, text: l.text });
    ai += 1;
  });
  ```
  This keeps del rows interleaved in place, numbers context/add rows as `at+1..at+after.length`, and
  makes line 2755's below-context numbering (`j+1` from `w.end`) contiguous with no duplicate.
- **Test that proves it (red before fix)** In `tests/test_cr_diff_expand_newtab.py`, add a case whose
  `diff` ends in `\n` (matching real `/api/diff`): `payload["diff"]="-old\n+X\n"`,
  `fileText="a\nb\nX\nc\nd"`, `lines` = the `parseDiffOpLines` output above. Assert
  `res["rows"]` equals
  `[{bar:"up",n:2},{type:"del",no:None,text:"old"},{type:"add",no:3,text:"X"},{type:None,no:4,text:"c"},{type:None,no:5,text:"d"}]`
  for `{"up":20,"down":20}` (no empty `text:""` row, all `no` unique). Red on current code (yields the
  phantom `{null,no4,""}` + duplicated `4`), green after the fix.

## Checked and clean
- Anchoring when after-text is ambiguous (`_anchorIdx` returns -1) -> snippet-only fallback; matches classic.
- `/api/file` 403 / missing / stale (`r.error`, `catch`, `STALE`) -> `fileText:null` -> unanchored fallback, bars/Expand-all disabled, diff still opens. Auggie sessions never produce a `diff` drill (no files), so the new fetch path cannot regress them; the other drill kinds (output/shell/agent) are untouched.
- XSS in the new tab: body is `h()`-built (`createTextNode`, `diffLineRow:2731`) or `mdBlock` output (escaped via `md`/`esc`), `title` is `esc()`'d, `popOutEl` copies only `style, link[rel=stylesheet]` (no `<script>`), and `scope.className` is `"`-escaped. No script copied, no unescaped file text.
- Classic modal: `popOut` now delegates to `popOutEl`; classic `#diffbody`/`#msgbody` have no `.tracker-next` ancestor, so `scope` is null and the emitted HTML is byte-identical to the old `popOut`. `renderOpDiff` refactor via `_ctxWindow` is algebraically identical.

## Overall clean fix list
1. **Fix Finding 1** (medium): stop numbering from raw `payload.lines`; number from `after` and skip
   non-del entries past `after.length` (`ext_cr_dialogs.js:2749-2754`), plus the trailing-newline test
   above. No other change.

## Reconciliation (orchestrator)
| Finding | Verdict | Reason |
|---|---|---|
| MEDIUM phantom "" row + duplicate line no. (`diffPopoutRows`) | confirmed | reproduced by reviewer in node; every `\n`-terminated diff hits it; fix scoped to the loop, shared parser untouched |
Missed by both: none identified. False alarms / overbuilt fixes: none.
