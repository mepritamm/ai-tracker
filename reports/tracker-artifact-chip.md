# Artifact chip — durable file

## Contract (verbatim)
"can I have dedicated chip for all artifacts the session has generated if any, if not generated nothing shows up. [screenshot: session-header stat chips files/commands/reads/commits/tests/tokens/cost/branch] make sure the chip is clickable and get the chip in a different color for the artifact please ?"

| Clause | Verdict |
|---|---|
| Dedicated chip in the session-header chip row for artifacts the session generated | not discharged |
| No artifacts -> chip absent | not discharged |
| Chip clickable (opens the artifact / list of artifacts) | not discharged |
| Distinct colour | not discharged |

Mid-task user instruction: "spin up multiple cheaper or similar agents such that we dont burn much in this session".

Worktree: .claude/worktrees/tracker-artifact-chip, branch tracker-artifact-chip, base personal/main 41bfce3.

## Plan

**Real log shape (confirmed, rule 7).** Only real publishes on disk are `mcp__claude-artifacts__publish_files`,
and both live in **subagent** transcripts (`<sid>/subagents/agent-*.jsonl`), so agent transcripts MUST be scanned.
The tool_use input has no URL (`files/title/icon`, `slug`+`base_version` on republish). The **tool_result**
`content` is `[{"type":"text","text":"<JSON>"}]`; the JSON carries `slug` (UUID), `title`, `url`
(`https://claude.ai/artifact/<shortid>`), `updated_at`, `version`. Failed calls have `is_error:true` and plain
`Error: …` text. `read_artifact`/`get_artifact` return a url too, so match by **tool name**, not by URL. The url's short
id is not derivable from the slug. No `publish_version`/`edit_version`/`create_from_type` results exist locally;
assume the same JSON and drop entries that end up with no `url`. Auggie (`~/.augment`) and augment_ext have no
equivalent, so both emit `[]`.

**Data shape.** Detail dict `"artifacts": [{slug, title, url, at}]`, newest `at` first. Deduped by slug, and the
entry with the latest `at` wins for both title and url. No `counts` key: the client uses `artifacts.length`.

**Server (seam = the shared detail dict; mirrors the PR pipeline exactly)**
1. `aitracker/util.py` (next to `collect_prs`):
   `ART_TOOL_RE = re.compile(r"^mcp__[\w-]*artifacts__(publish_version|publish_files|edit_version|create_from_type)$")`.
   `collect_artifacts(acc, content, ts)` takes the raw tool_result `content` (str or list of blocks), json.loads each
   text, and keeps a dict that has `slug` plus a `url` starting `https://claude.ai/`. It calls `_art_put(acc, {slug,
   title, url, at: ts or updated_at})`, which replaces the stored entry only when `at` >= the stored one and never
   blanks a title or url.
   `artifacts_sorted(acc)` returns the entries that have a url, sorted by `at` descending.
2. `providers/claude.py` `_transcript_pass`: add `arts = {}` and `art_ids = set()`. In the tool_use branch (~L2338,
   beside `create_pull_request`), add `if name and ART_TOOL_RE.match(name): art_ids.add(bid)`. In the tool_result
   branch (~L2327), add `if rid in art_ids and not b.get("is_error"): collect_artifacts(arts, b.get("content"), ts)`.
   Pass the **raw** content, because `rtext` is `json.dumps(list)` there. Add `"arts"` to `_PASS_NAMES`.
3. Agent scan (~L1478–1587): add `arts`/`art_ids` beside `prs`/`pr_ids`. Add an `elif nm and ART_TOOL_RE.match(nm)`
   in the tool_use chain, the same `collect_artifacts(arts, cc, last_ts)` guard in the tool_result branch, and
   `"arts": arts` in the entry dict. The `_AGENT_CACHE` lives in memory and is cleared by the restart.
4. `parse_agents(path, hb=None, cost=None, hs=None, open_by=None, arts=None)`: this is a new **out-param**, not a 6th
   return value, because 21 callers unpack the 5-tuple. It follows the hb/cost/hs pattern: for each entry, call
   `_art_put(arts, ae)` for every `e.get("arts", {})` value. `parse_session` passes its `arts`, then sets
   `"artifacts": artifacts_sorted(arts)` in `result`.
5. `providers/auggie.py` (both dicts, L568 and L852) and `providers/augment_ext.py` (L284) get `"artifacts": []`.

**Client: one shared opener, two one-line call sites**
6. `web/app.js`: `function openArtifacts(list)` (global, like `openCostModal`).
   - One artifact: `window.open(url,"_blank","noopener")`.
   - More than one: `openText("Artifacts", n+" published", list.map(a=>"- ["+title(strip [])+"]("+url+")").join("\n"))`.
     This reuses the msg modal, and mdBlock already renders links `target=_blank rel=noopener`.
7. `web/ext_cr_detail.js` `statChipsHtml` (the screenshot's row): insert
   `arts.length ? statChip("artifacts", String(arts.length), {act:"arts", tint:"arts", title:…}) : ""`
   after `cost`. Add `case "arts": openArtifacts((ui.lastSession||{}).artifacts||[])` to the click switch at ~L1838.
   Classic `app.js` chip row (L2223–2233): add one `<span class="chip artchip clk" onclick="openArtifacts(lastData.artifacts)">`
   chip, only when the list is non-empty.
8. Colour. Violet is the artifact colour in both views.
   - Classic: `.chip.artchip{border-color:var(--violet)} .chip.artchip b{color:var(--violet)}`. `--violet` already
     exists in dark and light.
   - Cr view: add `--surface-artifact`/`--line-artifact`/`--text-artifact` to both `.tracker-next` (light, ~L82)
     and `.tracker-next.is-dark` (~L338) in `ext_cr.css`. Use light `#F1ECF8/#D6CBEA/#5B3F8F` and dark
     `rgba(167,139,250,.12)/#4A3D6B/#C4B1F2`.
   - Add `.cr .crd-statchip-arts{…}` and `button.crd-statchip-arts` font/cursor (copy the cost rule) in `ext_cr_detail.css`.
   - Phone: change `:not(.crd-statchip-cost)` at L1908 to `:not(.crd-statchip-cost):not(.crd-statchip-arts)`, so the
     clickable chip stays on phone.

**Tests (red before the fix)**
- `tests/test_selfcheck.py` (fixture style ~L120). One temp session has a main-transcript `publish_files` with a
  JSON result, a second call to the same slug with a later ts and a new title, an `is_error` call, a
  `read_artifact` call with a url, and one subagent `publish_files` with a different slug. Assert:
  - 2 entries, newest first;
  - the latest title wins;
  - no error and no read_artifact entry.
  Also assert `parse_auggie("sess1")["artifacts"] == []`.
- `tests/test_cr_logic.py` statchips harness (~L2182): the existing `zero`/`missing` cases must keep their exact
  chip list (absent when empty). Add a case with 2 artifacts that expects an `artifacts 2` button with
  `data-act="arts"` and class `crd-statchip-arts`.
- Integration (served page): grep that `openArtifacts` and `crd-statchip-arts` are present.

**Sequencing.** util helpers → claude main pass → agent scan and parse_agents → auggie/augment_ext → selfcheck
test (prove red by reverting step 2) → JS/CSS → cr_logic test → `make check` (`unset TRACKER_AUTH;`) → restart.

**Risky spot and fallback.** The results of `publish_version`, `edit_version` and `create_from_type` have never been
seen on disk. If one lacks `url`, the entry is dropped rather than shown linkless. Fallback: when such a result
names a slug that an earlier publish already recorded, `_art_put` keeps the earlier url and title. When a
missing-URL artifact is seen live, the parser can be extended later.

## Implementation

Commit cf7b214 (not pushed). Files: aitracker/util.py (ART_TOOL_RE, _art_put, collect_artifacts, artifacts_sorted), providers/claude.py (main pass, agent scan, parse_agents arts out-param, detail key), providers/auggie.py and augment_ext.py ("artifacts": []), web/app.js, app.css, ext_cr_detail.js/.css, ext_cr.css.
Tests: tests/test_selfcheck.py (artifacts block, auggie []), tests/test_cr_logic.py TestCRStatChips (chip absent when empty, present with 2, served page has opener); tests/test_header_and_cost_ui.py phone-CSS test updated (expected consequence of the :not(.crd-statchip-arts) change).
Red proof: disabling the main-pass art_ids.add made the selfcheck fail (slug-a missing); disabling the CR chip made the cr_logic test fail. Both restored, green.
Gate: commit hook full gate passed.

## Review

Adversarial review of cf7b214 (parent 41bfce3), opus. Started from the assumption that the report was false.
**Verdict: the claim holds on the live path. I found 0 high, 0 medium, 2 low and 3 nit findings.**

### What I checked myself (not taken from the implementer's report)
- **Real log shape.** I read every artifacts-MCP tool_use on disk. The names are `publish_files` x6, `guide`,
  `get_artifact`, `list_files` and `describe_capabilities`, all `mcp__claude-artifacts__*`, so `ART_TOOL_RE`
  matches the real names. A successful result is a `content` list with one text block of JSON that carries
  `slug`, `title`, `url` (`https://claude.ai/artifact/<short>`) and `updated_at`. The 2 error results are a
  plain `str` with `is_error: true`. All of this matches `collect_artifacts`.
- **Live path.** I ran `claude.parse_session` from this worktree on two real sessions.
  - Session 7fb3a088 (assistant) has the same slug published three times across two subagents, plus a failed
    publish and a `get_artifact` call. Result: 1 entry with the latest at=05:50:02.
  - Session cfac9151 has a publish after a failed one. Result: 1 entry.
  - In both, the title, url and newest-wins dedupe are correct.
- **Caches.** `_AGENT_CACHE` is keyed on (mtime_ns, size, sidecar mtime_ns), so an appended publish invalidates
  it. `file_pass` is keyed on the stat tuple. Neither cache is persisted to disk (there is no `pickle.dump` to a
  file), so a restart starts both clean. `parse_agents` copies each entry on first insert and never mutates a
  cached entry.
- **The out-param.** `parse_agents` has exactly one production caller, `claude.py:2499`, and it passes
  `arts`. `parse_any` routes only to `parse_session`. auggie (both dicts) and augment_ext emit
  `"artifacts": []`.
- **XSS.** The CR chip goes through `statChip`, which esc()es the label, value, act and title. The classic chip
  shows only a number. The server accepts only urls that start with `https://claude.ai/`. In the modal,
  md/mdBlock escape first, links are http(s) only, and mermaid runs with `securityLevel:"strict"`.
- **Clicks.** The CR click reads `ui.lastSession`, which is set to the rendered session at L2295 (the same
  pattern as cost). The classic click reads `lastData`, which is set only through
  `renderFor(sid, d)` with `d.id === cur`.
- **Chip absent when empty.** The `zero`/`missing`/`full` harness cases contain no artifacts chip.
  `artifacts_sorted` drops entries that have no url.
- **CSS.** The light and dark tokens are both defined in `ext_cr.css` (L87-89 and L345-347), and `--violet`
  exists in both classic themes. Specificity: `.cr .crd-statchip-arts` comes after `.cr .crd-statchip`, and
  the label/value rule is (0,3,0) against (0,2,0). The phone `:not()` keeps the chip visible.
- **Red-proof.** I patched `claude._art_put` to a no-op, which drops only the parse_agents merge.
  `tests/test_selfcheck._run()` then went RED (slug-b missing). `tests.test_cr_logic.TestCRStatChips` and
  `tests.test_header_and_cost_ui`: 18 tests OK.
- **openArtifacts in node with stubs.** `[]` and `undefined` do nothing. One artifact calls
  `window.open(url, "_blank", "noopener")`. Several call `openText` with one md list.

### F1 (low): a multi-line title breaks the modal list and can show a non-claude.ai link
- **Defect.** `aitracker/util.py` `collect_artifacts` stores `title` verbatim. In `aitracker/web/app.js:2610`
  (openArtifacts) only `[]` is stripped. mdBlock splits on `\n` before it parses links.
- **Repro** (node, stubbed openText). Input: titles `"A [x] \n- https://evil.example"` and `""`.
  - Actual md: `- [A x \n- https://evil.example](https://claude.ai/artifact/a)`.
    - Row 1 renders as the plain text "[A x"; the real artifact link is lost.
    - Row 2 autolinks `https://evil.example](https://claude.ai/artifact/a` (one trailing `)` is shed). The
      href goes to evil.example and looks like a second artifact.
  - Expected: one row per artifact, each linking to its claude.ai url.
  - The title is chosen by an agent, so content an agent was fed (prompt injection) can set it. This is not
    script execution.
- **Fix direction.** The server owns policy, so normalise the title once at the seam: collapse every
  whitespace run (including `\n`/`\r`/`\t`) to a single space and cap it at about 200 chars. Do NOT touch the
  url check, the slug dedupe, or the client's `[]` strip.
- **Way.** In `util.collect_artifacts`, replace the title expression with
  `t = o.get("title") if isinstance(o.get("title"), str) else ""; t = " ".join(t.split())[:200]`.
  - That one change covers both callers, the main pass (claude.py:2339) and the agent pass (claude.py:1570).
  - Optional client belt: in openArtifacts, `String(a.title||a.slug).replace(/[\[\]]/g,"").replace(/\s+/g," ")`.
- **Test (red before the fix).** In the `tests/test_selfcheck.py` artifacts block, change the subagent title
  to `"Sub\nagent - https://x.example"` and assert `arts_out[0]["title"] == "Sub agent - https://x.example"`.

### F2 (low): deleted artifacts stay listed
- **Defect.** Nothing handles `mcp__claude-artifacts__delete_artifact`, a tool the server offers. When a
  session publishes and then deletes an artifact, the chip still counts it and links to a dead page. There is
  no delete call on disk today.
- **Fix direction.** Drop a slug when a successful delete is seen after its latest publish. Do not drop it on a
  failed delete or on a delete that comes before a republish.
- **Way.**
  - Add `ART_DEL_RE = ^mcp__[\w-]*artifacts__delete_artifact$` in util.
  - In both passes, map the tool_use id to `input.slug`.
  - On a non-error result, write a `"del:"+slug -> at` tombstone through a new `_art_del(acc, slug, at)`, so it
    flows through the same acc and the parse_agents merge.
  - `artifacts_sorted` skips any entry whose tombstone `at` is >= the entry's `at`.
  - Cover both the main pass and the agent pass.
  - Acceptable alternative: no change. Document it as a known gap in the commit/PR, because there are no
    deletes on disk today.
- **Test.** In the selfcheck, add a main-transcript `delete_artifact` with `input {"slug": "slug-a"}` and a
  later ts. Expect `["slug-b"]`.

### F3 (nit, test gap): same-slug dedupe across transcripts is never asserted
- **Defect.** The fixture uses different slugs for the main transcript and the subagent. The real shape (the assistant
  7fb3a088) is one slug republished from two agents. If parse_agents were changed to append instead of
  `_art_put`, the result would be duplicate chips and the gate would stay green.
- **Fix.** Test only; no code change.
- **Test.** In `tests/test_selfcheck.py`, add a second subagent line that republishes `slug-a` with a later ts
  (10:10:01) and the title "Agent title". Assert:
  - the slugs are `["slug-a", "slug-b"]`;
  - `arts_out[0]["title"] == "Agent title"`;
  - the length is 2.

### F4 (nit): a mixed-type `at` can raise TypeError and 500 the whole detail
- **Defect.** In `util.collect_artifacts`, `at = ts or o.get("updated_at")` takes `updated_at` unchecked.
  `_art_put` compares with `>=`. A result line with no timestamp and a non-str `updated_at`, merged with a
  str-`at` entry, raises TypeError → `parse_session` fails → /api/session returns 500 for that session.
  Real data always has both timestamps as strings, so this is hardening only.
- **Way.** `upd = o.get("updated_at"); at = ts or (upd if isinstance(upd, str) else "")`.
- **Test.** Unit-call `collect_artifacts` twice: once with ts=None and `updated_at=5`, then with a str ts.
  It must not raise.

### F5 (nit): theme tokens unasserted; stale CSS comment
- **Defect 1.** `test_served_page_carries_the_artifacts_opener_and_chip_style` checks only that the class
  names exist. If the dark `--*-artifact` tokens were removed, dark mode would silently inherit the light
  values.
- **Defect 2.** The comment in `ext_cr_detail.css` near the tests chip still says "tests is the only chip that
  changes colour".
- **Way.**
  - Assert that `ext_cr.css` contains `--text-artifact:` exactly twice, once in the `.tracker-next` block and
    once in the `.is-dark` block.
  - Amend the comment to "tests (when failing) and artifacts (user-requested violet)".

### Overall clean fix list
1. `util.collect_artifacts`: collapse whitespace in the title and cap it at 200 chars (F1). Coerce `at` to a
   str (F4). This is one edit and covers both passes.
2. `tests/test_selfcheck.py` artifacts block: add the multi-line subagent title (F1), the cross-transcript
   republish of slug-a (F3), and a direct `collect_artifacts` type-robustness call (F4).
3. `tests/test_cr_logic.py`: assert `--text-artifact:` appears twice in `ext_cr.css`. Fix the stale CSS
   comment (F5).
4. F2: either tombstone on `delete_artifact` in both passes as designed above, or record "known gap: deleted
   artifacts stay listed" in the commit message. The reviewer's preference is to document it, because there
   are no deletes on disk.

Out of scope (not a defect): documents created through the claude.ai "Claude Docs" connector (`batch`) also
live at claude.ai artifact links, but the contract and the plan name only the artifacts-MCP tools, and there
are no Docs creations on disk.

## Reconciliation (main thread)

| Finding | Verdict | Action |
|---|---|---|
| F1 newline in title breaks modal list / spoofed row | confirmed | `collect_artifacts`: `title = " ".join(str(title).split())[:200]`; selfcheck asserts a "a\nb" title comes back "a b" |
| F2 delete_artifact not handled | overstated (no deletes on disk) | no code; document as known gap in this file |
| F3 no test for one slug republished from two agents | confirmed (test gap) | add that case to the existing selfcheck artifacts fixture |
| F4 non-str updated_at can 500 | confirmed (cheap guard) | use `updated_at` only when `isinstance(.., str)`; fold into the F1 selfcheck fixture |
| F5 colour assertion test + stale CSS comment | overengineered fix (test) / confirmed (comment) | fix the comment only; no CSS-colour test |

Known gap: an artifact deleted via delete_artifact still lists until the session view is rebuilt from a transcript without it — deletes are not tracked.

## Fixes + sync

Applied F1 (title normalise), F4 (str-only updated_at), F3/F1/F4 test fixture, F5 CSS comment. F1 proven red by reverting (selfcheck failed on title with newline), restored.
Rebased onto personal/main e822dfc; fix commit head 023ba80. test_tracker, test_cr_logic, test_header_and_cost_ui and node --check all green.
