# Narration: queued (mid-turn) prompts go missing, plus the poll-accumulator hole

Worktree: `.claude/worktrees/narration-queued-prompts`, branch `worktree-narration-queued-prompts`, base `personal/main` @ `41bfce3`.
Evidence: `reports/narration-gap-transcript-diff.md`, `reports/narration-gap-code-trace.md` (primary checkout).
Status: **plan written, awaiting sign-off. No source edits yet.**

## Contract (verbatim)

| # | Clause | Verdict |
|---|---|---|
| 1 | "I observed that few prompts or the narration goes missing in the tracker app, can you please have a look ? check it for the entire narration, review the current implementation and identify why thats happeninng, whats the bug" | discharged: root cause + fix, parser now emits queued attachments as requests (live parse_any 12 vs 10) and the accumulator resyncs; tests red on revert |
| 2 | "do a plan-> review chain and get me the design explained in mermaid and then go for the implementation" | discharged: plan + one opus review done, mermaid design in this file, implemented and reconciled |

## Root cause

1. **Primary: queued prompts are never parsed.** A prompt typed while Claude is busy is written as a line with no `message` key:
   `{"type":"attachment","timestamp":…,"uuid":…,"attachment":{"type":"queued_command","commandMode":"prompt","origin":{"kind":"human"},"humanTurn":true,"prompt":"<text>","timestamp":…,"source_uuid":…,"delivery_id":…}}`.
   `_transcript_pass` drops it at `aitracker/providers/claude.py:2204-2206` (`msg = o.get("message"); if not isinstance(msg, dict): continue`), before the prompt branch at `claude.py:2243-2256`. So it never reaches `requests`, and it is missing from the Requests panel (`app.js` ~2385), the Control Room timeline (`ext_cr_detail.js` `mergeTimeline`) and search (`_searchable_texts`, `claude.py:1214-1222`, has the same `message` guard).
2. **Secondary: the narration poll accumulator can leave a hole.** `/api/session` ships only the newest `NARR_PAGE`=60 entries (`server.py:660-665`). Both clients prepend `fresh.slice(0, delta)` (`app.js:2349-2351`, `ext_cr_detail.js:3511-3515`). If `delta > fresh.length` (more than 60 new entries between two polls: backgrounded tab, sleep), entries 61..delta are never fetched. Offset paging (`/api/narration?offset=items.length`) then skips the hole for good. `delta < 0` is not handled either.

### Real log shape (confirmed 2026-12-02 against the real transcripts)

- Session `729791c3…` lines 165 and 658: `type:"attachment"`, top-level `timestamp` equals `attachment.timestamp`, `prompt` is a str, `origin.kind:"human"`, `humanTurn:true`, `isSidechain:false`. Lines 164/263/349/572/835/968 are `commandMode:"task-notification"`, `origin.kind:"task-notification"`, prompt starts `<task-notification>`.
- Line 396 ("and then tell me the steps you would do") is **not** a queued_command attachment. It is a normal `type:"user"` line with `promptSource:"queued"` (enqueued at line 389 as a `queue-operation`, delivered at the turn boundary). It is parsed today.
- Corpus (`~/.claude/projects/*/*.jsonl`): 3934 queued_command attachments. 2947 are `task-notification` (origin `task-notification` or null; all prompts start `<task-notification>`). 987 are `commandMode:"prompt"`: 496 with `origin.kind:"human"` (395 with `humanTurn:true`, 101 without), 491 with `origin.kind:"peer"` (prompts start `<agent-message` / `<cross-session-message`). Human prompts: 460 str (3 start `<pasted_content`), 36 list (28 text-only, 8 image+text). None are sidechain.
- **Echo check:** no human queued attachment has a matching `promptSource:"queued"` user line. The 10 exact-text matches are all `promptSource:"typed"` re-types, 1 minute to 6 days apart. Claude Code delivers a queued prompt one way or the other, not both. Dedupe is defensive only.
- `attachment.source_uuid` never equals any `uuid`/`promptId` in its file (0/496), so it cannot be a dedupe key.
- Subagent files (`<sid>/**/agent-*.jsonl`) contain no human queued prompts (task-notification, coordinator or peer only), so `agent_detail` / `_agent_file_pass` are out of scope.
- **Auggie:** `~/.augment/sessions/*.json` (88 files) has top-level keys `sessionId, created, modified, chatHistory, agentState, rootTaskUuid, terminalId, subAgent*, customTitle`. No key anywhere matches `queue|pending|steer|interrupt` (the only "queue" hits are inside message text). `sessions-v2/` holds no files. Each user message is one `chatHistory` exchange, so Auggie has no queued-prompt shape and no change is needed. The accumulator fix is in the shared SPA code, so it covers both providers.

## Design

### (a) A JSONL line, from parse to timeline

```mermaid
flowchart TD
  L[jsonl line] --> J{json.loads ok?}
  J -- no --> PE[parse_error, skip]
  J -- yes --> Q{"_queued_prompt(o)<br/>attachment.queued_command<br/>commandMode=prompt<br/>origin.kind=human"}
  Q -- "text (NEW)" --> K1{"_prompt_kept(text)<br/>not &lt; / Caveat / interrupted"}
  K1 -- yes --> RQ["requests.append + collect_prs<br/>queued_pending[text] += 1"]
  K1 -- no --> SKIP[skip line]
  Q -- "task-notification / peer / not attachment" --> M{"has message dict?<br/>claude.py:2204"}
  M -- "no (OLD drop point:<br/>queued prompts died here)" --> SKIP
  M -- yes --> U{role=user and not tool_result?}
  U -- yes --> K2{"_prompt_kept(s)"}
  K2 -- no --> SKIP
  K2 -- yes --> D{"promptSource=queued and<br/>queued_pending[s] &gt; 0?"}
  D -- "yes: dedupe" --> DEC[queued_pending s -= 1, skip]
  D -- no --> RQ2[requests.append + collect_prs]
  U -- "no (assistant)" --> N[narrative.append]
  RQ --> DD[detail dict: requests, narrative newest 60 + narrative_total]
  RQ2 --> DD
  N --> DD
  DD --> SPA["SPA: Requests panel + CR mergeTimeline<br/>prompt bubbles + narration bubbles"]
```

Search (`_searchable_texts`) calls the same `_queued_prompt(o)` at its top, so a queued prompt becomes a searchable user-query segment. The extractor is shared and its two consumers are the parse loop and search.

### (b) The poll accumulator, before and after

```mermaid
sequenceDiagram
  participant C as SPA accumulator
  participant S as /api/session
  Note over C: items=10, total=10
  S->>C: poll: fresh = newest 60, total = 100 (delta 90)
  alt BEFORE
    C->>C: items = fresh.slice(0,90) + items (only 60 exist)
    Note over C: items=70 but total=100, so entries 11..40 are lost.<br/>loadOlder(offset=70) skips them for good
  else AFTER (delta > fresh.length or delta < 0)
    C->>C: resync: new acc, items = fresh (60), total = 100
    C->>S: scroll: /api/narration?offset=60
    S-->>C: entries 61..100, contiguous, no hole
  end
```

## Technical plan (rule 8)

### Files and changes, in order

**1. `aitracker/providers/claude.py`: two module-level helpers** (next to `_slash_prompt`, ~`claude.py:1338`)

```python
def _queued_prompt(o):
    """Text of a prompt the user typed while Claude was busy, or "". Claude Code logs it as
    {"type":"attachment","attachment":{"type":"queued_command","commandMode":"prompt",
    "origin":{"kind":"human"},"prompt":str|[blocks]}} with NO `message` key. Task-notification
    and peer (subagent/cross-session) queued commands are not user prompts."""
    a = o.get("attachment") if o.get("type") == "attachment" else None
    if not isinstance(a, dict) or a.get("type") != "queued_command" or a.get("commandMode") != "prompt":
        return ""
    if (a.get("origin") or {}).get("kind", "human") != "human":   # missing origin = older CLI, treated as human
        return ""
    p = a.get("prompt")
    if isinstance(p, list):
        p = "\n".join(b.get("text", "") for b in p if isinstance(b, dict) and b.get("type") == "text")
    return p.strip() if isinstance(p, str) else ""


def _prompt_kept(s):
    """The one prompt filter shared by both prompt branches of _transcript_pass. Moved
    verbatim from the type:user branch."""
    return bool(s) and not s.startswith("<") and not s.startswith("Caveat:") \
        and not s.startswith("[Request interrupted")
```

**2. `aitracker/providers/claude.py` `_transcript_pass` (def at `:2116`)**
- Next to `requests = []` (`:2138`), add `queued_pending = {}  # queued prompt text -> count not yet matched by a promptSource=queued user line`.
- Just before `msg = o.get("message")` (`:2204`), after the `cost-state` block:
  ```python
  q = _queued_prompt(o)
  if q:
      if _prompt_kept(q):
          requests.append({"t": ts, "text": q[:8000]})
          collect_prs(prs, q, ts)
          queued_pending[q] = queued_pending.get(q, 0) + 1
      continue
  ```
  `ts` is the line's top-level `timestamp`, which equals `attachment.timestamp` in every observed line. That is the ENQUEUE time (when the user typed it), not when Claude consumed it (review F3: ~5 transcripts show slight reordering in `requests`; accepted, `requests` stays in file order because `overview.goal = requests[-1]` relies on it). No fallback is needed.
- The user branch (`:2251-2254`) becomes:
  ```python
  if _prompt_kept(s):
      if o.get("promptSource") == "queued" and queued_pending.get(s):
          queued_pending[s] -= 1                      # already captured from its queued_command attachment
      else:
          requests.append({"t": ts, "text": s[:8000]})
          collect_prs(prs, s, ts)
  ```
  This only changes behaviour when an earlier queued attachment had the same text. `_PASS_NAMES` does not change: `queued_pending` is local.

**3. `aitracker/providers/claude.py` `_searchable_texts` (`:1214`)**: at the top, before `m = o.get("message")`:
  ```python
  q = _queued_prompt(o)
  if q:
      if not q.startswith("<") and not q.startswith("Caveat:"):
          yield (q, True)
      return
  ```
  This mirrors the function's own user-string filter. `queue-operation` lines are still not yielded, so a hit counts once.

**4. `aitracker/web/ext_cr_detail.js` `ensureNarrAccumulator` (`:3504-3518`)**
  ```js
  var acc = ui.narrAcc;
  var delta = acc && acc.sid === sid ? total - acc.total : 0;
  if (!acc || acc.sid !== sid || delta < 0 || delta > fresh.length) {
    // new session, OR fell more than a page behind / transcript shrank: resync to the newest page;
    // older entries re-fetch contiguously by offset. A NEW object also voids any in-flight
    // loadOlderNarration (it checks ui.narrAcc !== acc).
    acc = ui.narrAcc = { sid: sid, items: fresh.slice(), total: total, loading: false, error: null };
  } else {
    if (delta > 0) acc.items = fresh.slice(0, delta).concat(acc.items);
    else if (!acc.items.length) acc.items = fresh.slice();
    acc.total = total;
  }
  ```
  Also export it: add `ensureNarrAccumulator: ensureNarrAccumulator,` to `window.CR.detail._internal` (`:3896`).

**5. `aitracker/web/app.js` classic narration (`:2346-2363`)**
  ```js
  const delta=narrState.id===cur?total-narrState.total:0;
  if(narrState.id!==cur||delta<0||delta>fresh.length){
    if(narrState.id!==cur) _win.narr=30;   // window resets only on a session switch
    narrState={id:cur,items:fresh.slice(),total};
  } else {
    if(delta>0) narrState.items=fresh.slice(0,delta).concat(narrState.items);
    else if(!narrState.items.length) narrState.items=fresh.slice();
    narrState.total=total;
  }
  ```
  In `moreNarr`, capture `const st=narrState;` before the `await`, then after it `if(narrState!==st) return null;`. This stops an in-flight older page from being appended at a stale offset after a resync. `narrState` is always an object (`let narrState={id:null,items:[],total:0}` at `app.js:2540`, reset at `:2807`), so no undefined guard is needed.

**Sequencing.** Steps 1, 2, 3 land first: they are the primary bug, self-contained, Python only, with their tests. Steps 4 and 5 (JS) are independent and can land in the same commit or the next one. No server or route change. `dist/tracker.py` is not edited. After merge, a restart (`make serve`) is required, because this is a parse change plus a page-bundle change. The pass cache (`util.file_pass`) is in-memory only, so a restart re-parses with the new code.

### Tests (all in the existing `make check` suite; `_selfcheck()` = unittest discover of `tests/`)

**A. `tests/test_narration.py`: new class `TestQueuedPrompts`** (reuses `_write`). The fixture is shaped like the real lines, with full keys: `type, timestamp, uuid, isSidechain:false, attachment{type, commandMode, origin, humanTurn, prompt, timestamp, source_uuid, delivery_id}`:
1. a `type:user` prompt "start the work" at T0;
2. (i) a queued attachment, `commandMode:"prompt"`, `origin.kind:"human"`, prompt "QUEUED-ONLY also check the docs", with no echo;
3. (ii) a queued attachment "QUEUED-ECHO then run tests", then a later `type:user` line with the same content and `promptSource:"queued"`;
4. (iii-a) real-shaped `commandMode:"task-notification"`, `origin.kind:"task-notification"`, prompt `"<task-notification>\n<task-id>a1</task-id>…"`;
5. (iii-b) synthetic `commandMode:"task-notification"` with plain text "AGENT-DONE build finished" (pins the `commandMode` check independently of the `<` filter);
6. (iv) `commandMode:"prompt"`, `origin.kind:"peer"`, plain text "PEER-HANDBACK report" (pins the origin check);
7. a list-shaped human queued prompt `[{"type":"text","text":"QUEUED-LIST look here"},{"type":"image",…}]`;
8. one assistant text line.

Assertions on `parse_session(path)["requests"]` texts:
- `test_queued_prompt_without_echo_is_a_request`: "QUEUED-ONLY…" appears exactly once, and its `t` equals the attachment's timestamp.
- `test_queued_prompt_with_echo_counted_once`: "QUEUED-ECHO…" `count == 1`.
- `test_task_notification_queued_is_not_a_request`: no request contains `task-notification`, `AGENT-DONE` or `PEER-HANDBACK`.
- `test_list_shaped_queued_prompt`: "QUEUED-LIST look here" is present.
- `test_queued_prompt_is_searchable`: `_match_content(open(path).read(), "queued-only")[0] == 1` and `[2] is True` (hit in user query).
- Narrative unchanged: one entry.

**RED proofs (revert the fix, the case must fail):**
- (i), list, search: remove the `q = _queued_prompt(o) … continue` block in `_transcript_pass` (and the one in `_searchable_texts` for the search case). QUEUED-ONLY becomes absent, and the search count is 0.
- (ii): replace the dedupe `if … queued_pending … else` with an unconditional append. Count becomes 2. (With the whole fix reverted, (ii) passes by accident, so the dedupe line alone is what must be reverted.)
- (iii-b): delete `or a.get("commandMode") != "prompt"`. AGENT-DONE appears.
- (iv): delete the origin-kind check. PEER-HANDBACK appears.
- (iii-a) is guarded by `_prompt_kept`'s `<` rule. Its red proof is removing `_prompt_kept(q)` from the queued branch.

**B. `tests/test_cr_timeline.py`: accumulator, node-driven** (it already builds the real page and runs it under Node, and skips cleanly without node). In the driver JS (`_driver_js`, ~`:345-375`), add:
```js
var I = window.CR.detail._internal;
function page(n0, n1){ var a=[]; for(var k=n1;k>n0;k--) a.push({t:"x", text:"n"+k}); return a; }  // newest-first
var ui = { sid: "s" };
I.ensureNarrAccumulator(ui, { narrative: page(0,10), narrative_total: 10 });
I.ensureNarrAccumulator(ui, { narrative: page(10,13), narrative_total: 13 });            // normal delta 3
OUT.accSmall = ui.narrAcc.items.map(function(e){return e.text;});
I.ensureNarrAccumulator(ui, { narrative: page(53,113), narrative_total: 113 });          // delta 100 > 60
OUT.accGap = { len: ui.narrAcc.items.length, first: ui.narrAcc.items[0].text, last: ui.narrAcc.items[59].text, total: ui.narrAcc.total, exhausted: ui.narrAcc.exhausted };
I.ensureNarrAccumulator(ui, { narrative: page(0,5), narrative_total: 5 });               // shrank
OUT.accShrink = ui.narrAcc.items.length;
```
Tests:
- `accSmall == ["n13","n12","n11","n10",…,"n1"]` (13 items);
- `accGap == {len:60, first:"n113", last:"n54", total:113, exhausted:false}`;
- `accShrink == 5`.

RED: restore the old `if (!acc || acc.sid !== sid)` condition. `accGap.len` becomes 73 (13 old + 60), with `n54..n14` interleaved wrong, and `accShrink` becomes 13.

**C. Classic `app.js`.** `render()` is not node-harnessed, so add a source pin in the same test file (the repo already pins wiring this way: `test_repaint_sites_wired_source_pins`). Read `aitracker/web/app.js` and assert the narration block contains `delta<0||delta>fresh.length` and that `moreNarr` contains `narrState!==st`. RED: revert either line. It is the same condition as the CR accumulator, which test B proves behaviourally. Live check after restart: background a tab on an active session for longer than 60 narration entries, then scroll. Narration count equals `narrative_total` with no gap.

**Gate:** `unset TRACKER_AUTH; make check` prints `selfcheck ok`. On OOM, run modules separately (`python -m unittest tests.test_narration tests.test_cr_timeline`). Live proof: after `make serve`, `curl -s "localhost:<port>/api/session?id=729791c3-db3d-4495-accc-59678c9dc802" | jq '.requests|length'` gives **12** (was 10), and the two texts from lines 165/658 are present.

### Risky spot and fallback

- **Dedupe false positive.** The user types the same text twice: once queued mid-turn (attachment), and later again so that it is delivered at a turn boundary (`promptSource:"queued"` user line). The second would be swallowed. Corpus shows 0 such pairs (all 10 text matches are `typed`). The fallback, if the review wants it tighter: also require `|t_user − t_attachment| ≤ 120 s` (store the attachment epoch in `queued_pending`). That is a one-line change.
- **Future CLI shape drift:** `commandMode`, `origin.kind` or `prompt` renamed. The parser fails closed (it returns ""), which is today's behaviour, not a crash. The tests pin the current shape.
- **JS resync drops scrolled-in older entries** when it fires. This is intentional: they re-fetch contiguously by offset. The in-flight older fetch is voided by object identity (CR) or by the `st` guard (classic).

## Known gaps (left as-is, documented)

- **Prompts / assistant text starting with `<`** (`claude.py:2251`, `:2267`) are dropped. The corpus count of real prompts affected is 13 `<pasted_content …>` user lines, 3 queued, and 15 `<bash-input>` (`!` shell commands, arguably not prompts). A one-line narrowing for `<pasted_content` would exist on the detail path. But the same `<` filter sits in 6 other places (`_tail_scan_raw:274`, `_session_meta:374`, `_searchable_texts:1227/1238`, `_agent_file_pass:1528/1569`, `agent_detail:2084`). Narrowing only one would make the list, search and detail disagree, so it is not narrowest overall. Recommendation: leave it as a documented gap. If wanted, follow up by routing all 7 sites through `_prompt_kept`.
- **Image-only prompts** (7 in the corpus; 8 image+text queued prompts keep their text) produce no request. Showing a placeholder would be new UI behaviour, so it is left as a gap.
- `requests` is unpaged while narration is paged, so in the CR timeline old prompts can show before their narration is scrolled in. This is by design (code-trace item 8), unchanged.

## Decisions the user may want to overrule

1. **Dedupe is a text match on `promptSource:"queued"` only, with no time window.** It is precise for the observed shapes, and 0 echoes exist today. Overrule to add the ±120 s window (above) if you would rather tolerate a rare re-type than risk a rare swallow.
2. **`<`-prefixed and image-only prompts stay a documented known gap**, not narrowed in this change (it would fork 7 call sites). Overrule to also route all 7 through `_prompt_kept` with a `<pasted_content` allowance.
3. **Search is included** (`_searchable_texts` gets the same extractor), per tracker-gap's every-path rule. That is 4 extra lines. Overrule to keep this change to Requests and the timeline only.

## Implementation notes

Implemented as planned, no deviations except one extra fixture line (`<local-command-stdout>` human queued prompt) to pin `_prompt_kept` in the queued branch.
RED proofs (fix reverted by scoped edit, then restored; script `jobs/b19bd914/tmp/red.py`):
- drop queued block in `_transcript_pass`: FAIL `test_queued_prompt_without_echo_is_a_request`, `test_list_shaped_queued_prompt`
- drop queued block in `_searchable_texts`: FAIL `test_queued_prompt_is_searchable`
- dedupe off: FAIL `test_queued_prompt_with_echo_counted_once`
- commandMode check removed / origin check removed / `_prompt_kept(q)` removed: FAIL `test_task_notification_queued_is_not_a_request`
- CR accumulator old condition: FAIL `test_narration_accumulator_resyncs_instead_of_leaving_a_hole`
- classic `delta<0||delta>fresh.length` / `narrState!==st` reverted: FAIL `test_classic_narration_resync_source_pin`
GREEN: `tests.test_narration` 10 ok, `tests.test_cr_timeline` 38 ok.
Live in-process: `parse_any('729791c3-...')['requests']` = 12 (was 10).

## Review findings

## Reconciliation

| # | Verdict | Action |
|---|---|---|
| F1 dedupe swallows genuine repeat | confirmed | dedupe deleted; test expects 2 |
| F2 loadOlder overwrites total / late-poll truncation | confirmed (mostly pre-existing, worsened by delta<0 resync) | shift-skip in both views, total not overwritten |
| F3 timestamp wording | confirmed, doc-only | plan wording fixed |
| F4 classic test is source pin | accepted known gap | none |

## Gate results

- base personal/main 41bfce3 (branch not behind; no sync needed). Modules green on the fix: test_narration, test_cr_timeline, test_session_search, test_cr_search_parity, test_claude_detail_ended.
- RED proven: F1 test failed `1 != 2` against the dedupe; F2 tests failed (accRace 100 vs 103, accLate 180 != 60, classic pin) against the old total-overwrite merge. Green after the fixes.
- Full gate runs in the commit hook.
