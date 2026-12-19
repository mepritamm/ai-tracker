# Adversarial review: commit aeba172 (MCP chip), branch `mcp-chip`

Reviewer: opus, 2026-12-15. Method: `git show --stat`, per-file `git show aeba172 -- <file>`, grep and sed ranges.
I also replayed `_mcp_evidence` and `mcp_state` over real local transcripts (names and statuses printed only, no
config values). Head reviewed: aeba172 (base 6fcfc54).

Findings: **1 high, 2 medium, 3 low.** The two server status bugs both come from real transcript shapes that the
plan's evidence pass missed: auth-stub tools, and snapshot semantics plus `mcp_instructions_delta.removedNames`.

## Findings

### F1 (HIGH): servers that only expose auth stubs are counted as "active"
- **Defect:** `aitracker/providers/claude.py:131` (`if tools - gone or norm in connected: status = "active"`).
  Current Claude CLI builds do not list an unauthenticated server in `needsAuthMcpServers`. Instead they surface two
  stub tools, `mcp__<srv>__authenticate` and `mcp__<srv>__complete_authentication`, in
  `deferred_tools_delta.addedNames`. Any tool means "active", so every server waiting for sign-in is reported active.
- **Repro (real data, this machine):** I replayed transcript `ce252714…` (entrypoint `cli`, one of the latest three CLI
  transcripts, each with 9 such servers) through `_mcp_evidence` and `mcp_state(seen, 1, "cli")`. Actual result: chip
  `MCP 43`, summary `43 active`, and `plugin_design_figma`, `convoy` and `claude_ai_Google_Drive` all `active`. Their
  only tools are `authenticate` and `complete_authentication`. Expected: those 9 rows are `needs-auth` ("needs
  sign-in (/mcp)"), the chip reads `MCP 34`, and the summary includes `9 needs sign-in`. This is the core contract
  claim ("shows the MCP servers active in that session"), and today's builds get it wrong.
- **Fix direction:** classify by real tools, not by any tool. A server whose live tools are only the two auth stubs
  is `needs-auth`. Do NOT change `names`/`loaded`/`missing`/`stale`/`label`, because a stub server is still loaded,
  so drift and the reload gate must not move. Do NOT add auth stubs to `gone`.
- **Way:** in `mcp_state`'s row loop (`claude.py:127-141`):
  ```python
  AUTH_STUBS = ("authenticate", "complete_authentication")   # module constant
  live = tools - gone
  real = {t for t in live if t.rsplit("__", 1)[-1] not in AUTH_STUBS}
  if real: status = "active"
  elif norm in problem: status = problem[norm]          # see F2: problem is now the latest snapshot
  elif live: status = "needs-auth"                     # only auth stubs left
  elif norm in connected: status = "active"            # instructions but no tools (prompts/resources-only)
  elif tools: status = "disconnected"
  elif norm in missing_norms: status = "not-loaded"
  else: status = "disconnected"                        # seen once (pending/failed), now gone (F2)
  ```
  `missing_norms = {_mcp_norm(n) for n in missing}` is computed once, and the row loop already iterates it.
  `count`, `chip` and `summary` derive from the row statuses, so they follow without further edits.
- **Test (red before fix):** add `test_servers_auth_stub_is_needs_auth` to `tests/test_mcp_drift.py`.
  1. Feed `deferred_tools_delta.addedNames = ['mcp__plugin_design_figma__authenticate',
     'mcp__plugin_design_figma__complete_authentication', 'mcp__real__run']` with `mcp_configured` mocked to `[]`.
  2. Assert row `plugin_design_figma` has status `needs-auth`, `count == 1`, `chip == 'MCP 1'`, and
     `'1 needs sign-in' in summary`.
  3. Then feed `removedNames` (the two stubs) and `addedNames ['mcp__plugin_design_figma__get_file']`, and assert the
     row is `active` and `count == 2`.

  Today step 2 fails: the status is `active` and the count is 2.

### F2 (MEDIUM): disconnect and reconnect are misreported. `connected` never shrinks, and `problem` is sticky, not a snapshot
- **Defect:** `aitracker/providers/claude.py:180-193` (`_mcp_evidence`).
  - `mcp_instructions_delta.removedNames` exists in real transcripts (42 of 465 instruction deltas in the last 20
    days) and is ignored, so once a name enters `connected` it stays `active` forever.
  - `pendingMcpServers`, `needsAuthMcpServers` and `failedMcpServers` are full snapshots in every delta. The observed
    sequence `[a,b] → [] → [a,b] → []` appears as each server connects, drops and reconnects. The code only ever adds
    with last-write-wins and never clears.
- **Repro (shape from real transcript `0f59d72f…`, another local tool, mid-session):**
  1. delta P=`[work-knowledge-mcp]`.
  2. delta add `mcp__work-knowledge-mcp__*`, then instructions I+ `work-knowledge-mcp`.
  3. delta P=`[work-knowledge-mcp]` with removedNames of all its tools, then instructions I- `work-knowledge-mcp`.

  Actual after step 3: `active` (because `norm in connected`). Expected: `pending` ("still connecting when last
  seen"). The mirror case is also wrong. A server that was pending at start, connected, and later dropped with no
  snapshot listing it shows the sticky `pending` instead of `disconnected`. Separately, a name seen only in an
  earlier `failedMcpServers` that is neither configured nor in tools falls into the `not-loaded` branch. That gives
  an unconfigured plugin the note "configured after this session started — Reload MCP loads it", which is false.
- **Fix direction:** make the evidence follow the transcript's own semantics.
  - Instructions removal discards from `connected`.
  - Each of the three problem lists, when present as a list in a delta, replaces that status's membership.
  - `not-loaded` is only for configured-but-missing names.
  - Do NOT touch `names` (a server once seen still counts as loaded for drift, per the prior plan's A-F4/"/mcp
    reconnect covers it"), and do NOT clear `tools`.
- **Way:** in `_mcp_evidence`:
  - `mcp_instructions_delta` branch: `for name in items(a.get("removedNames")): if isinstance(name, str) and name:
    seen.setdefault("connected", set()).discard(_mcp_norm(name[:120]))`.
  - `deferred_tools_delta` branch, per `(key, status)`: `if isinstance(a.get(key), list): prob = seen.setdefault("problem", {});
    for n in [k for k, v in prob.items() if v == status]: del prob[n]`, then add the current members as today.
    Ordering inside one delta is irrelevant because the three keys use different statuses.
  - In `mcp_state`, use the status ladder from F1 (the `missing_norms` test for `not-loaded`, else `disconnected`).
  - Leave the transcript-pass cache alone. It is in-memory only (`util.file_pass`), so a restart rebuilds it.
- **Test (red before fix):** add `test_servers_snapshot_disconnect_reconnect` to `tests/test_mcp_drift.py`.
  - Run the 3-step sequence above with `mcp_configured` mocked to `[{'name':'work-knowledge-mcp','scope':'user','type':'stdio'}]`.
  - Assert `pending` after step 3, then `active` after a 4th step (P=`[]`, tools re-added, I+).
  - Second case: `failedMcpServers=[{'name':'plugin:x:y','error':'boom'}]`, then a delta with `failedMcpServers=[]`.
    Assert the row is `disconnected`, not `not-loaded`, and that no row note contains "Reload" unless the row is a
    `missing` entry.

  Today step 3 asserts `active`.

### F3 (MEDIUM): the popover opens rightward and is clipped near the right edge (tablet, narrow desktop, both views)
- **Defect:** `aitracker/web/app.css:669` positions `.mcpchip-pop` at `left:0` with
  `width:max-content; max-width:min(380px, 100vw-24px)`, so it grows to the right of the chip. Two ancestors clip
  horizontally: CR's `.cr .crd{overflow:hidden}` (`ext_cr_detail.css:35`) and classic's
  `main{overflow-x:hidden}` (`app.css:195`).
  - In CR the chip sits after the state pill, roughly 450–550 px into row1 on a 768 px tablet. In classic it follows
    the session title in `.htop`.
  - A 380 px popover then runs past the viewport and is cut off, so long names, notes and the Reload button can be
    unreachable.
  - The plan's §5 fallback (`_tsplitFit`-style clamp) was not implemented. The toggle handler (`app.js:2781`) only
    positions the ≤600 px case. The split menu does not hit this because it is `right:0` and opens leftward.
- **Repro:** worktree server, CR detail, viewport 768×1024, a session with a long metaline and a server note like
  "configured after this session started — Reload MCP loads it". Open the chip. Actual: the right edge of the popover
  is cut at the viewport and `.crd` edge. Expected: the popover lies fully inside the viewport (12 px margin). I
  reasoned this from the CSS; I could not run a browser here. The implementer also skipped the 390/768/1280 resize
  check.
- **Fix direction:** clamp on open at widths above 600 px by shifting `left` negative so the right edge stays at or
  inside `innerWidth-12`, without crossing 12 px on the left. Keep the ≤600 px fixed sheet as is. Do not switch the
  desktop case to `position:fixed`, because it must scroll with the header.
- **Way:** extend the `toggle` listener in `renderMcpChip` (`app.js:2781`):
  ```js
  det.addEventListener("toggle",()=>{
    pop.style.top=""; pop.style.left="";
    if(!det.open)return;
    if(window.innerWidth<=600){pop.style.top=Math.min(sum.getBoundingClientRect().bottom+4,window.innerHeight*0.4)+"px";return;}
    const r=pop.getBoundingClientRect(), over=r.right-(window.innerWidth-12);
    if(over>0)pop.style.left=-Math.min(over,Math.max(0,r.left-12))+"px";
  });
  ```
  This is one place, and it covers both views because both mount the same `renderMcpChip`.
- **Test (red before fix):** add `test_popover_clamped_to_viewport` to `tests/test_mcp_chip.py` (node harness).
  1. Set `window.innerWidth=768`.
  2. Build a chip, then stub `w.pop.getBoundingClientRect=()=>({left:500,right:880,top:0,bottom:0})`.
  3. Set `w.det.open=true` and dispatch `toggle`.
  4. Assert `w.pop.style.left === '-124px'`.
  5. With `innerWidth=375`, assert `style.left === ''` and `style.top` set.

  If the fake DOM lacks `style` or `dispatch` for `toggle`, add them to `_tsplit_dom.FAKE_DOM`. Then verify live at
  768 px and 1280 px.

### F4 (LOW): "All configured servers are loaded." shows while rows say failed, needs sign-in, connecting or disconnected
- **Defect:** `aitracker/web/app.js` footer condition at the end of `renderMcpChip`:
  `!m.stale && !(m.missing||[]).length && !m.reload_status`. A configured server that failed is in `names`, so it is
  not in `missing`, and the footer contradicts the row directly above it.
- **Repro:** `mcp.servers=[{name:'a',status:'failed',note:'failed to start'}]`, `stale:false`, `missing:[]`. Actual:
  the list says "failed to start" and the footer says "All configured servers are loaded." Expected: no footer.
- **Fix direction:** show the footer only when every row is `active` and nothing is missing or reloading. This is a
  client-side empty-state on server-owned statuses, so it re-derives no policy. Do not add new text.
- **Way:** change the condition to
  `!m.stale&&!(m.missing||[]).length&&!m.reload_status&&(m.servers||[]).every(r=>r.status==="active")`.
- **Test (red before fix):** extend `test_hidden_without_servers_and_no_reload_when_fresh`. A third render with one
  `failed` row asserts `w.reload.textContent === ''`.

### F5 (LOW, test gaps): session-switch isolation is untested, and the XSS assertion is vacuous
- **Defect:**
  - Isolation: the code is correct. `w.sid!==d.id` closes the popover, and `d.id` is in `sig`, so the Reload closure
    is rebuilt for the new id. But no test pins it, and both views rely on it: classic reuses `#ov_mcpchip` across
    sessions, and CR reuses the mounted `.crd-mcp-slot`.
  - XSS: `test_stale_chip_popover_has_reload` checks that the name `'<img>'` comes back as text. The fake DOM's
    `innerHTML` does not parse HTML, so that assertion would still pass if the renderer switched to `innerHTML`.
- **Fix direction:** tests only. No production change.
- **Way:** in `tests/test_mcp_chip.py`:
  - **(a)** `test_session_switch_closes_and_retargets`:
    1. Render stale `d1` (`id:'s1'`, `reload:{allowed:true}`) and set `det.open=true`.
    2. Render stale `d2` (`id:'s2'`, same servers).
    3. Assert `det.open===false` and a new button object.
    4. Stub `fetch` to capture the body, call `button.onclick()`, and assert `JSON.parse(body).session==='s2'`.
  - **(b)** In `test_slot_next_to_status_pill`, assert
    `'innerHTML' not in extract(read('app.js'),'renderMcpChip')`.
- **Test:**
  - (a) goes red if `w.sid!==d.id` or `d.id` is removed from `sig`.
  - (b) goes red if `innerHTML` is introduced.

### F6 (LOW): Escape closes the popover but drops keyboard focus
- **Defect:** `app.js:2784`. The Escape listener sets `chip.open=false`. If focus was on the Reload or Copy button
  inside the popover, focus falls to `body`.
- **Fix direction / Way:** in the same listener, close the chip and `if(chip.contains(document.activeElement)) chip.querySelector("summary").focus()`.
  Keep `w.sum` reachable, for example by storing `det._sum=sum` at build time so the fake DOM needs no
  `querySelector`. Do not stop propagation, because other Escape handlers (dialogs, terminal) must still run.
- **Test:** node harness. Focus the reload button, dispatch Escape on `document`, and assert
  `document.activeElement===w.sum`, if the fake DOM tracks `activeElement`. Otherwise record this as a manual check
  in the PR notes.

## Verified fine (with evidence)
- **Secrets:** rows carry only `name/scope/type/status/note`.
  - `name` is either the sanitised `_mcp_entries` key (≤120) or a transcript raw name (≤120, `claude.py:162`).
  - `failedMcpServers` items do contain an `error` field (seen in real data), but only `.get("name")` is read
    (`claude.py:186`).
  - `summary` and `chip` are built from counts.
  - The HTTP secret test now also covers `servers` (`test_mcp_drift.py:206-208`).
- **XSS:** `renderMcpChip` uses only `createElement`/`textContent`/`title`/`setAttribute`. There is no `innerHTML`
  (but see F5b for the test).
- **Load-time:** `node --check` passes for `app.js` and `ext_cr_detail.js`. `app.css` has balanced braces (536/536)
  and comments (62/62), and the new block is balanced (15/15). There are no dangling references to the removed
  `paintMcp`, `#ov_mcp_row`, `#ov_mcp_reload`, `.crd-mcp-notice`, `.crd-mcp-text` or `.crd-mcp-reload` anywhere in
  `aitracker/` or `tests/`. No CSS rules are left for the removed notice.
- **Placement:**
  - CR slot sits directly after `.crd-pill-state` and before the agents pill (`ext_cr_detail.js:1372-1373`).
  - Classic slot sits right after `#activebadge` (`index.html:117`).
  - Both old notices are removed.
  - CR row1 is not hidden on phone; its ≤600 px block only hides backline, AI button and seg elapsed.
- **Survives the poll:** the CR skeleton is built once per `mount` (`ext_cr_detail.js:1586`). `host._mcp` is built
  once per slot, and the signature diff keeps the same `details` element and Reload button
  (`test_open_state_survives_poll` would go red on a per-call rebuild).
- **Reload wiring:** `renderMcpReload` is unchanged and still owns the `/api/session/mcp-reload` two-step confirm.
  It renders only when `stale` (or after a failed reload). The server's local-caller gate still applies.
- **Hiding:**
  - desktop and `sdk-cli` get `servers None` (`claude.py:118` `judged`);
  - Auggie gets `mcp None` (`registry.py:332`);
  - with no evidence, `loaded None` means no rows;
  - the client hides the chip when there are no rows and no `reload_status`.
- **No host gating:** `renderMcpChip` and the CSS contain no `location`/hostname checks.
- **Per-poll cost:** nothing new is read from disk. `mcp_configured` was already `file_pass`-cached (stat only). The
  new work is O(rows ≤200) in `mcp_state` per detail poll, plus one `JSON.stringify` per render. `/api/list` does
  not build `mcp`.
- **Test-harness change:** in `test_tsplit_shared.py`, narrowing the `::-webkit-details-marker` ban to the split
  block is justified, because that block still bans it.

## Clean fix list
1. **F1 + F2, server status (one edit set, `aitracker/providers/claude.py`):**
   - `_mcp_evidence`: `mcp_instructions_delta.removedNames` discards the norm from `connected`.
   - `_mcp_evidence`: each problem list, when present as a list, replaces that status's members in `problem`
     (snapshot semantics).
   - `mcp_state`: the row status ladder becomes, in order: real (non-auth-stub) live tools → `active`; `problem` →
     its status; only auth stubs live → `needs-auth`; `connected` → `active`; tools seen → `disconnected`; a
     `missing` norm → `not-loaded`; otherwise → `disconnected`.
   - Leave `names/loaded/missing/stale/label` and the reload gate unchanged.
   - Tests: `test_servers_auth_stub_is_needs_auth` and `test_servers_snapshot_disconnect_reconnect` in
     `tests/test_mcp_drift.py`.
2. **F3, popover clamp (`aitracker/web/app.js` toggle listener in `renderMcpChip`):** reset `top`/`left` on every
   toggle. On open above 600 px, shift `left` negative by the right-edge overflow (bounded by the left margin). Keep
   the ≤600 px fixed sheet. Test: `test_popover_clamped_to_viewport`. Then do the 390/768/1280 live check on a
   worktree server, which the implementer skipped.
3. **F4, footer (`aitracker/web/app.js`):** show the footer only when every row is `active` and nothing is missing or
   reloading. Extend `test_hidden_without_servers_and_no_reload_when_fresh`.
4. **F5, tests only (`tests/test_mcp_chip.py`):** add `test_session_switch_closes_and_retargets`, and add a static
   no-`innerHTML` assertion on the extracted `renderMcpChip`.
5. **F6, Escape focus (`aitracker/web/app.js` Escape listener):** restore focus to the chip's summary when focus was
   inside it. Add a harness test if the fake DOM supports `activeElement`, else a manual check.

After applying: run `node --check` on `app.js`, run `unset TRACKER_AUTH OR_KEY_CMD; make check`, restart a worktree
server on a free port (never 8790), curl `/api/session?id=<ce252714 sid>`, and confirm the 9 stub servers read
`needs-auth`.
