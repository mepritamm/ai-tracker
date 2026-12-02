# Adversarial review: queued prompts + narration accumulator

Reviewed: `636d338` (landed by the pre-commit gate while this review ran; identical to the staged diff), base `41bfce3`.
Lens: tracker-gap (shared seam, every path, test goes red). Reviewer assumed the implementation report was false.

## Verdict

The primary fix holds. Queued human prompts now reach `requests`, the CR timeline and search. The tests go red on the real defect. Two defects remain:

- **important (new):** the defensive echo dedupe can delete a genuine prompt. It protects against a shape that never occurs in the corpus.
- **important (pre-existing, same accumulator):** loadOlder overwrites `total` with the server's newer count. The newest narration entries then go missing for good, and the delta-based resync cannot see it. The change's own `delta<0` resync makes one race worse.

Two nits: the plan's timestamp claim is wrong, and the classic-path test is a source pin. Everything else I attacked held.

Count: important 2 (one pre-existing), nit 2.

## What I checked, and what held

- **Real-defect RED.** In a scratch copy (`~/.claude/jobs/b19bd914/tmp/rv/w`) I put back base `claude.py` from `41bfce3` and ran `tests.test_narration`. 3 FAIL: `without_echo_is_a_request`, `list_shaped_queued_prompt`, `queued_prompt_is_searchable`. Restoring only the old CR condition FAILS `test_narration_accumulator_resyncs_instead_of_leaving_a_hole` (len 73 != 60). I did not run `red.py`: it rewrites the worktree's source files in place, which is not read-only-safe.
- **GREEN.** `unset TRACKER_AUTH; python -m unittest tests.test_narration tests.test_cr_timeline`: 48 OK.
- **Corpus, 355 main transcripts:**
  - `queued_command` commandMode values are only `prompt` (988) and `task-notification` (2951).
  - A missing origin occurs only on task-notification (294), so the "missing origin = human" default never reaches a prompt-mode line.
  - Human prompt-mode: 496. 36 are list-shaped and 3 carry `imagePasteIds`.
  - 0 slash commands, 0 isMeta, 0 sidechain. Top-level ts == attachment ts in all 496.
- **Before/after parse of every transcript** (`rv/cmp.py`, base vs new parser): requests 2181 to 2674. The +493 is exactly the count of human queued prompts not starting with `<`. So no dedupe fired and nothing was double-counted on real data.
- **Queue-operation reconciliation** (`rv/qops.py`). Every `remove reason=absorbed_mid_turn` with human text has a matching queued attachment: 0 absorbed without an attachment, so nothing is under-counted. 53 files have attachments without a remove line (older CLI). The 123 `promptSource:"queued"` user lines pair with `dequeue` ops. Each enqueue resolves exactly one way, so Claude Code never writes both.
- **Echo candidates.** 10 exact-text pairs, all `promptSource:"typed"`, so the dedupe never applies. `a1b5d1f5` L2025/L2186 is a genuine double submit: typed at 06:16:07, re-sent during a 30 s UserPromptSubmit hook timeout, then absorbed at 06:20. Showing it twice is correct.
- **Subagent files.** 586 contain `queued_command`: task-notification, coordinator (commandMode null) and peer only. 0 human prompt-mode. `_agent_file_pass` / `agent_detail` are correctly out of scope.
- **Other prompt readers.**
  - `_session_meta` reads the first prompt in 40 lines; a queued prompt can never be first.
  - `_tail_scan` `last` ignores attachments, but an absorbed prompt is always followed by assistant work, so working/ended does not change.
  - `overview.goal = requests[-1]` now includes queued prompts. Correct: that is the latest ask.
  - `registry.search_detail` reads `requests`, and `search_sessions` reads `_searchable_texts`. List search and in-session search agree.
  - No other code reads promptSource, lastPrompt or queue-operation for prompts.
- **`queued_pending` scope.** It is local to one `_transcript_pass(path)` call and cannot leak across files or sessions. It is not in `_PASS_NAMES`.
- **JS resync boundaries.** With total <= 60, `fresh.length == total` and delta <= total, so no false resync. With delta exactly 60, the full page is prepended, which is contiguous. A resync sets total and the next poll's delta is 0, so there is no loop. A CR resync builds a new object, which voids an in-flight loadOlderNarration (`ui.narrAcc !== acc`). The classic `narrState!==st` makes more() return null; `_winAdvance` treats that as "no page this time" and retries on the next scroll. The classic `_win.narr` larger than items after a resync is harmless (min).

## Findings

### F1 — important (new): the echo dedupe can swallow a genuine prompt

1. **Defect.** `aitracker/providers/claude.py:2237` counts every queued attachment text into `queued_pending`. `:2287-2288` then silently drops any later `promptSource:"queued"` user line with the same text, with no time or turn bound.
   - **Repro** (`~/.claude/jobs/b19bd914/tmp/rv/swallow.py`, run against the committed parser):
     - 10:00 typed "do X"
     - 10:01 queued attachment "yes" (absorbed mid-turn)
     - 10:30 typed "do Y"
     - 10:45 `promptSource:"queued"` user line "yes" (typed while busy, delivered at the turn boundary)
   - **Actual:** `[('10:00','do X'),('10:01','yes'),('10:30','do Y')]`. The 10:45 "yes" is gone, which is the very symptom this change fixes.
   - **Expected:** 4 requests. Before this change the 10:45 line was shown.
   - The guarded case, where Claude Code writes both an attachment and a queued user line for one prompt, has 0 occurrences in 355 transcripts. By construction it cannot happen: each enqueue resolves to exactly one of dequeue (user line) or `remove absorbed_mid_turn` (attachment). Short repeated prompts ("yes", "continue", "go ahead") are exactly what users type while Claude is busy.
2. **Fix direction.** Delete the dedupe: every human queued attachment and every user line is its own request. Do NOT touch `_queued_prompt`, `_prompt_kept`, the commandMode/origin filters or the search branch.
3. **The way.** In `_transcript_pass`:
   - remove `queued_pending = {}` (`:2166`) and the `queued_pending[q] = ...` increment (`:2237`);
   - make the user branch (`:2286-2291`) a plain `if _prompt_kept(s): requests.append({...}); collect_prs(prs, s, ts)`.
   No sibling path is involved: search never had a dedupe.
   - Alternative if the reconciler insists on a guard: bound it by proximity. Store the attachment epoch and drop only if `0 <= t_user - t_att <= 120 s`. It still swallows a fast re-type.
   - Recommendation: delete.
4. **Test.** In `tests/test_narration.py`, replace `test_queued_prompt_with_echo_counted_once` (`:126`). It pins a shape that never occurs. The new `test_same_text_queued_twice_is_two_requests` uses the repro rows: an attachment "yes", a typed line, then a `promptSource:"queued"` user line "yes" 44 min later. Assert `texts.count("yes") == 2`. It is RED on `636d338` (count 1) and green after the deletion.

### F2 — important (pre-existing, same accumulator; the new `delta<0` branch makes one race worse): loadOlder overwrites total, newest entries lost

1. **Defect.** `aitracker/web/ext_cr_detail.js:3545` (`if (j.total != null) acc.total = j.total;`) and `aitracker/web/app.js:2363` (`narrState.total=j.total!=null?j.total:narrState.total;`).
   - The older page is fetched at `offset = items.length`, counted from the newest entry. Suppose k entries landed since the last poll. Then the page starts k entries early, so the first k are duplicates. And total jumps to the new count, so the next poll sees delta == 0 and never prepends the k newest entries.
   - **Repro** (`~/.claude/jobs/b19bd914/tmp/rv/race.js`: verbatim committed ensureNarrAccumulator plus the loadOlder merge lines):
     - poll at total 100: items n100..n41;
     - 3 new entries land;
     - scroll fetches offset 60 (server total 103);
     - two polls at 103.
   - **Actual:** `len 103, exhausted true, dups [n43,n42,n41], missing [n103,n102,n101]`. The three newest entries are missing for good and the panel says it is complete.
   - **Expected:** n103..n1, no duplicates.
   - In a live session this needs only one narration entry to land in the <=2 s between the last poll and a scroll-back, which is common. This is the reported symptom ("narration goes missing"), and the change left it in place.
   - **New aggravation.** If an older-page response (total T+1) lands before a poll response computed at T, the poll now sees `delta<0` and resyncs, collapsing scrolled-in history. Repro output: `scrolled 180 -> after stale poll 60`. Before the change this case was a no-op.
2. **Fix direction.** An older-page fetch must never move total; only the poll path owns "what is new". Drop the k leading duplicates. Do NOT change the poll-side resync (it is correct) or the server routes.
3. **The way.** Both clients get the same 3-line shape.
   - CR `loadOlderNarration` (`ext_cr_detail.js:3541-3546`):
     ```js
     var shift = j.total != null ? j.total - acc.total : 0;   // entries that landed since our last poll
     if (shift < 0) { acc.loading = false; renderOlderStatus(node, acc); return; }  // shrank: next poll resyncs
     acc.items = acc.items.concat((j.items || []).slice(shift));
     // do NOT assign acc.total: the next poll's delta prepends those `shift` newest entries
     ```
     Keep the exhausted line. Ideally extract this as a pure `mergeOlderPage(acc, j)` on `_internal` so it can be tested.
   - Classic `moreNarr` (`app.js:2361-2363`): `const shift=j.total!=null?j.total-st.total:0; if(shift<0) return null; narrState.items=narrState.items.concat((j.items||[]).slice(shift));` and delete the `narrState.total=j.total...` line.
   - Both engines (CR and classic) must change together. Auggie needs nothing: the paging is server-side and provider-agnostic.
4. **Test.** In the `tests/test_cr_timeline.py` driver:
   - poll(100); `I.mergeOlderPage(ui.narrAcc, {items: full(103).slice(60,120), total: 103})`; poll(103).
   - Assert items == n103..n1, length 103, no duplicates, total == 103.
   - RED on `636d338`: dups n43..n41, missing n103..n101.
   - Classic: extend `test_classic_narration_resync_source_pin` to assert that moreNarr contains `.slice(shift)` and no longer contains `narrState.total=j.total`.

### F3 — nit: a queued prompt's `t` is the enqueue (typed) time, not the delivery time

1. **Defect.** The plan's claim (step 2: "delivery time, about 1 s from the enqueue") is false. In `2a2a388f` (and its fork `583208f5`) the attachment at L1092 has ts 03:52:34. Its `remove absorbed_mid_turn` is at 03:54:32, and it is written after a 03:53:24 queued user line. Across the corpus the change adds 5 new t-inversions in `requests` (5 before, 10 after). Consequences:
   - the CR mergeTimeline sorts by t, so the prompt renders before narration Claude wrote before it saw the prompt;
   - the classic Requests panel keeps file order, so two adjacent rows can show "4m ago" above "5m ago".
   Defensible ("when you asked"), but undocumented.
2. **Fix direction.** No code change. Correct the implementation notes: t = when the user typed it. Do NOT sort `requests`: `overview.goal = requests[-1]` relies on file order.
3. **The way.** Doc edit in `reports/narration-queued-prompts.md`, at the "ts is the line's top-level timestamp ... delivery time" sentence.
4. **Test.** None. This is a known-behaviour note.

### F4 — nit: the classic accumulator is only source-pinned

1. **Defect.** `test_classic_narration_resync_source_pin` (`tests/test_cr_timeline.py:759`) asserts substrings. A wrong edit that keeps the substring stays green. It follows the repo precedent, and the CR twin is behaviour-tested.
2. **Fix direction.** Accept as-is.
3. **The way.** Only worth revisiting if a shared pure merge helper ever becomes loadable by both clients.
4. **Test.** n/a. Documented gap.

## Overall clean fix list

1. **F1.** Delete the echo dedupe in `_transcript_pass` (`queued_pending`; `claude.py:2166`, `:2237`, `:2286-2291`): user lines append unconditionally. Replace `test_queued_prompt_with_echo_counted_once` with a same-text-twice equals 2 test (RED today).
2. **F2.** In both `loadOlderNarration` (`ext_cr_detail.js:3541-3546`) and classic moreNarr (`app.js:2361-2363`): drop the leading `shift = j.total - acc.total` duplicates, never assign total from the older page, and bail on `shift<0`. Add a Node driver case (poll 100, then older at 103, then poll 103 gives n103..n1 with no duplicates) and extend the classic source pin.
3. **F3.** Doc-only: t of a queued prompt is the enqueue time.
4. **F4.** No change.

Restart required after the fix lands (`make serve`): this is a parse change plus a page-bundle change.
