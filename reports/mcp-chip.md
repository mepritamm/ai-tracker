# MCP chip in the session header (2026-12-15)

## Contract (verbatim, user 2026-12-15)
> can you please put the badge 'MCP' beside the working label in the session name [Image #1] and also upon opening the 'MCP' label it shows the MCP servers active in that session and also shows a reload button for the new MCP to pop up! in the plan -> review chain review in the end, all the implementation plan review chain goes with /tracker-gap and then /tracker-push once thats done

Screenshot context: session header row = source label ("CLAUDE CLI"), project · branch · age · tokens, model pill ("Opus 5.5"), status pill "WORKING", "1 AGENT RUNNING" pill; title "ai-tracker stale MCP reload" below.

## Clause verdicts
| Clause | Verdict |
|---|---|
| 'MCP' badge beside the WORKING label | pending |
| Clicking it shows the MCP servers active in that session | pending |
| …and a reload button so new MCP servers show up | pending |
| plan → implement → one review at the end, via /tracker-gap | pending |
| /tracker-push once done | pending |

Branch: `mcp-chip` from personal/main 6fcfc54 (previous work, reports/mcp-drift-reload.md, landed there).


## Technical plan (opus)

Grounded at HEAD 6fcfc54 (= personal/main). Gap frame (tracker-gap Step 1): **capability** — one header control that
shows, for a Claude CLI/VS Code session, which MCP servers its transcript proves are loaded (plus configured ones that
are not), and carries the Reload MCP action. **Asymmetries today:** (a) the server only emits `loaded` (normalised names,
no scope/status) and `missing`; there is no "active list" shape; (b) the UI is a text notice
(`#ov_mcp_row`, `.crd-mcp-notice`) that appears only when something is missing — a healthy session shows nothing;
(c) two renderers each own a notice row. Close it at the shared seams: `claude.mcp_state` (server shape) and one
shared renderer in `app.js` (`renderMcpChip`) mounted by both views, exactly like `renderMcpReload` already is.

### 0. Evidence read for this plan
- Shape today: `aitracker/providers/claude.py:103-116` `mcp_state` → `{configured, loaded, missing, stale, label,
  started, reload}`; `:119-150` `_mcp_evidence`; accumulator init `:2298`; assembly `:2767`. Registry:
  `registry.py:332` (`setdefault("mcp", None)` — Auggie/others None), `:388-396` (reload_status + `mcp_reload_hint`
  only when stale or a failed reload).
- Renderers: `app.js:2731-2770` (`renderMcpReload`, `paintMcp`, called at `app.js:2334`); `index.html:120`
  (`#ov_mcp_row`); `ext_cr_detail.js:1426` (`.crd-mcp-notice` skeleton), `:2436-2444` (`renderMcpNotice`, called first
  in `renderHeader`). Status pill: `ext_cr_detail.js:1372` (`.crd-pill-state`), agents pill `:1381`.
- Real transcript shape (checked 2026-12-15 on two local transcripts, one `entrypoint: cli`):
  `deferred_tools_delta` carries `addedNames`, **`removedNames`, `readdedNames`**, `pendingMcpServers` (strings),
  `needsAuthMcpServers`, (`failedMcpServers` objects per the earlier plan). Tool prefixes are normalised
  (`claude_ai_Atlassian`, `plugin_dynatrace_dynatrace`); `mcp_instructions_delta.addedNames` carries the **raw**
  names (`claude.ai Atlassian`, `plugin:dynatrace:dynatrace`) — `_mcp_norm` maps raw → prefix form, so they dedupe.
  A server listed in `pendingMcpServers` later gains tools in a following delta (pending ≠ failed). Desktop sessions
  name connectors by UUID — unreadable, one more reason to keep the chip off desktop.
- Popover patterns in the SPA: none generic. `termSplit` (`app.js:171`) is a `role=menu` of actions — wrong
  semantics for a list plus a button; `openArtifacts` (`app.js:2623`) opens a one-shot `openText` modal, which would
  freeze the reload status at open time (the stale-dialog bug class noted in `ext_cr_detail.js`/tests). So: a native
  `<details>`/`<summary>` disclosure built once per slot and updated in place each poll (open state survives polls,
  keyboard + touch for free, no host gating). Surface CSS reuses the `.tsplit-list` tokens (`app.css:672`).
- SPA test harness: `tests/_tsplit_dom.py` (`extract()` real functions out of app.js, fake DOM with classList,
  attributes, listeners, `dispatch`) — enough for the chip; static assertions use `page.build_page()` like
  `tests/test_mcp_drift.py:78`.

### 1. Server shape — `aitracker/providers/claude.py`

**1a. `_mcp_evidence` (`:119`)** — three more pure accumulators (all `setdefault`, so the minimal dicts the tests
pass in still work; the pass cache is in-memory only, `util.py:827`, so no versioning):
- `raw`: `{norm: first raw name ≤120}` — filled in `server(name)` (instructions + pending/needsAuth/failed names).
- `connected`: set of norms from `mcp_instructions_delta.addedNames` (instructions are only sent for a connected
  server).
- `problem`: `{norm: "pending"|"needs-auth"|"failed"}` from the three `deferred_tools_delta` lists (last write wins).
- `gone`: set of full tool names — `removedNames` entries starting `mcp__` are added; `addedNames` **and
  `readdedNames`** entries are discarded from it (and `readdedNames` also feed `tool()`, which today ignores them).
- Accumulator init at `:2298` gains `"raw": {}, "connected": set(), "problem": {}, "gone": set()`.
`names`/`tools` semantics are **unchanged**, so `loaded`, `missing`, `stale`, `label` and the reload gate do not move
(a server dropped mid-session still never counts as missing — `/mcp reconnect` covers it, per the prior plan).

**1b. `mcp_state` (`:103`)** — refactor the existing tool→server loop to also build `tools_by_server`
(same longest-configured-prefix rule, A-F4), then add four keys:

```python
"servers": None | [ {"name": str, "scope": str, "type": str, "status": str, "note": str}, ... ],
"count":   int,      # rows with status "active"
"chip":    str,      # "MCP 12", or "MCP 12 +1" when stale (+N = configured servers a reload would load)
"summary": str,      # "12 active · 1 configured but not loaded · 1 needs sign-in" (title/aria + popover heading)
```
- `servers is None` (→ no chip) unless `judged` (`entrypoint in ("cli","claude-vscode")`, the A-F2 rule) **and**
  `loaded is not None` (transcript evidence). Desktop / `sdk-cli` / no-evidence → `None`, `count 0`, `chip ""`.
- One row per norm in `names ∪ tool servers`, plus one per `missing` entry:
  - `name`: configured entry's name when `_mcp_norm(e["name"])` matches, else `raw.get(norm, norm)`.
  - `scope`: configured entry's `scope` (`user|local|project`); else `"claude.ai"` when `norm.startswith("claude_ai_")`,
    `"plugin"` when `norm.startswith("plugin_")`, else `"other"` (IDE/`--mcp-config`/managed). Never `"missing"`-able:
    only configured names can be `not-loaded`, and connectors/plugins are never in `configured`.
  - `type`: configured entry's `type`, else `""`.
  - `status` (rank order for sorting): `active` (any tool of the server not in `gone`, or norm in `connected`) →
    `pending` / `needs-auth` / `failed` (from `problem`, only when not active) → `disconnected` (every tool seen is in
    `gone`) → `not-loaded` (the `missing` rows).
  - `note` (server-owned text): `""` for active; "still connecting when last seen"; "needs sign-in (/mcp)";
    "failed to start"; "disconnected during the session"; not-loaded → "configured after this session started — Reload
    MCP loads it" when `stale`, else "configured, not loaded in this session".
  - Sort by status rank then `name.casefold()`; cap 200 rows.
- **No new data leaves the box:** rows carry name/scope/type/status/note only; the type comes from the existing
  sanitised `_mcp_entries`. Transcript-derived names were already returned (`loaded`). No `conventions.md` change: the
  MCP data note covers config reads (unchanged) and the Reload MCP exception is unchanged (still stale-gated).
- `registry.parse_any` needs no change (Auggie stays `mcp: None`; reload hint wiring unchanged).

### 2. SPA — one shared control

**2a. `app.js` — new `renderMcpChip(host, d)`** next to `renderMcpReload` (`:2732`), exported
`window.renderMcpChip`. Replaces `paintMcp` (`:2765`; its call at `:2334` becomes `renderMcpChip($("ov_mcpchip"),d)`).
- First call per host builds and stores `host._mcp = {det, sum, pop, head, label, list, reload, sig}`:
  `<details class=mcpchip><summary class=mcpchip-btn></summary><div class=mcpchip-pop role=group
  aria-label="MCP servers">` + heading, label line, `<ul class=mcpchip-list>`, `<span class=mcpchip-reload>`.
  Built with `createElement`/`textContent` only (names are transcript data — never `innerHTML`).
- Every call: `show = !!(m && ((m.servers && m.servers.length) || m.reload_status))`; `det.hidden = !show`
  (closes it too). Session switch (`d.id !== w.sid`) closes it. `sum.textContent = m.chip || "MCP"`;
  `det.classList.toggle("mcpchip-warn", !!m.stale)`; `sum.title` and `aria-label` = `m.summary`.
- **Signature diff** — `sig = JSON.stringify([m.servers, m.label, m.stale, m.reload, m.reload_status])`; rebuild the
  list, label and `renderMcpReload(w.reload, d)` only when `sig` changed or `mcpReloadErrors[d.id]` changed. This keeps
  the Reload button (and its focus) stable across 2 s polls inside an open popover.
- Rows: `<li><b>name</b> <span class=mcpchip-scope>scope·type</span> <span class="mcpchip-st st-<status>">note or
  status</span></li>`. Not-stale and nothing missing → footer text "All configured servers are loaded." (client text
  for an empty state is fine; it re-derives nothing).
- Close behaviour: one module-level `document` click listener (capture) + `keydown Escape`, bound once on first build,
  closes every open `details.mcpchip` that does not contain the event target. Kept tiny; no `querySelector`
  dependence — track built chips in a module array like `TSPLITS`.
- **No host gating** for the chip or list. Reload keeps its server gate (`_local_caller` in `server.py:794`); a remote
  viewer's click gets the existing 403 message via `mcpReloadErrors`.

**2b. Mount points (one control — both old notices removed):**
- `index.html:120`: delete `#ov_mcp_row`; add `<span id=ov_mcpchip></span>` right after `#activebadge` in `.htop`
  (classic's liveness badge = its status pill).
- `ext_cr_detail.js:1372`: add `'<span class="crd-mcp-slot"></span>' +` immediately after the `.crd-pill-state`
  span, before `.crd-pill-agents`. Delete the `.crd-mcp-notice` skeleton line `:1426`. `renderMcpNotice` (`:2436`)
  shrinks to `if (window.renderMcpChip) window.renderMcpChip(qs(node, ".crd-mcp-slot"), session);` (keep the name so
  the `renderHeader` call site `:2444` is untouched).
- `app.css` (shared by both views; CR loads it): `.mcpchip{position:relative;display:inline-flex}`,
  `.mcpchip>summary` pill (list-style none, `::-webkit-details-marker{display:none}`, metrics of `.crd-pill`: 10.5px
  uppercase, 999px radius, neutral line), `.mcpchip-warn>summary` amber (`--amber`, `--amber-bg`, `--amber-line`),
  `.mcpchip-pop` = `.tsplit-list` surface tokens, `position:absolute;top:100%;left:0;z-index:80;
  width:max-content;max-width:min(380px,calc(100vw - 24px));max-height:60vh;overflow:auto`.
  `@media (max-width:600px){.mcpchip-pop{position:fixed;left:12px;right:12px;top:auto;max-width:none}}` (+ `top`
  set from the summary's rect on toggle — see §5). Tablet needs nothing extra (row1 already wraps, `ext_cr_detail.css:1825`).

**2c. README** `README.md:185` (MCP notice → MCP chip wording) and the capability table row `:259`.

### 3. Sequencing
1. **Server first** (1a+1b) + unit tests → `make check` → commit. The shape is additive; old renderers keep working.
2. **SPA** (2a+2b+css) + update the two string assertions that name the removed notices
   (`tests/test_mcp_drift.py:79-80` → assert `function renderMcpChip(host,d)` and the CR slot call;
   `tests/test_mcp_reload.py:271` → assert `window.renderMcpChip(qs(node, ".crd-mcp-slot"), session)`), new SPA tests,
   `node --check` both JS files → commit.
3. README → commit. Restart a **worktree** server on a free port (never the user's 8790; stop it by PID), curl
   `/api/session?id=<a live cli sid>` and show `mcp.servers/chip/summary`; grep the served page for
   `crd-mcp-slot` and `ov_mcpchip`; resize check at 390 / 768 / 1280 px.
4. One opus adversarial review, reconcile, `/branch-sync`, gate, `/tracker-push`.
Gate commands: `unset TRACKER_AUTH OR_KEY_CMD; make check` (one module per process if memory pressure; Bash timeout
>5 min for the commit hook).

### 4. Tests (each with its red-by-revert)
In `tests/test_mcp_drift.py` (reuse its fixture: `seen` active, `approved` active, `claude_ai_connector` tool-only,
`local` pending-only, `missing` not loaded):
- `test_servers_rows_status_scope` — rows: `seen` (user, http, active), `approved` (project, active),
  `claude_ai_connector` (`claude.ai`, active, never `not-loaded`), `local` (local, `pending`), `missing`
  (`not-loaded`, note mentions Reload since stale); `count == 3`; `chip == "MCP 3 +1"`; `summary` names all three
  groups; row keys exactly `{name,scope,type,status,note}`. **Red:** drop the `servers` assembly (KeyError); map the
  connector to `other` (scope assert); treat `problem` as active (`local` assert).
- `test_servers_raw_names_disconnect_and_readd` — instructions delta `claude.ai Gamma` + tool `mcp__claude_ai_Gamma__x`
  → one row named `claude.ai Gamma`, scope `claude.ai`; `plugin:x:y` → scope `plugin`; tool `mcp__gone__t` added then in
  `removedNames` → `disconnected`; then in `readdedNames` → `active`; `my__srv` longest-prefix still one row.
  **Red:** remove the `gone` discard on readd (→ stays disconnected); drop `raw` (name becomes `claude_ai_Gamma`).
- `test_servers_none_without_evidence_or_judgment` — `claude-desktop`/`sdk-cli` → `servers None`, `chip ""`;
  `{'names': set(), ...}` → `None`; Auggie detail `mcp is None` (existing line kept). **Red:** drop the `judged` guard.
- Extend `test_secret_absent_from_detail_cache_and_http`: HTTP payload has `servers` and every row's keys ⊆ the five
  above; the secret still absent from the body. **Red:** add `url` (or the spec) to a row.
New `tests/test_mcp_chip.py` (node, `skipUnless(HAS_NODE)` like `_tsplit_dom` users):
- `test_slot_next_to_status_pill` (static, no node): in `build_page()`, regex
  `crd-pill crd-pill-state"></span>'\s*\+\s*'<span class="crd-mcp-slot"></span>` and `ov_mcpchip` follows
  `id=activebadge`; `crd-mcp-notice` and `ov_mcp_row` absent (one control). **Red:** move the slot / restore a notice.
- `test_stale_chip_popover_has_reload` — extract `renderMcpReload`, `renderMcpChip` (+ any helper they call) via
  `_tsplit_dom.extract`, stub `copyText`/`window.confirm`; render a stale detail with `reload:{allowed:true}` → details
  shown, summary text `MCP 3 +1`, class `mcpchip-warn`, list has 5 `li`, popover subtree contains a `button` whose text
  is `Reload MCP`. **Red:** remove the `renderMcpReload` call in `renderMcpChip`.
- `test_open_state_survives_poll` — set `det.open = true`, render the same data again → same `details` object, still
  open, same Reload button object (signature diff). **Red:** rebuild per call.
- `test_hidden_without_servers_and_no_reload_when_fresh` — `mcp: null` → hidden; non-stale servers → no Reload button,
  footer text present. **Red:** drop `det.hidden` toggle.

### 5. Risky spot and fallback
**Popover placement under re-render.** The CR header re-renders every poll and the popover is absolutely positioned in
`.crd-id-row1`; a scroll/overflow ancestor could clip it, and a rebuilt button would steal focus mid-click. Mitigations
in the plan: build-once + signature diff (no rebuild while unchanged); `.tsplit-list` already renders as an absolute
overlay inside this same row (`.crd-split-slot`, `ext_cr_detail.js:1394`), so the containing block is proven not to clip.
**Fallback** if it does clip on some layout: on `toggle` (open), set `pop.style.position="fixed"` with `top/left` from
`sum.getBoundingClientRect()` clamped to the viewport (the `_tsplitFit` idea, `app.js:158`) — ~6 lines, no new deps.
Phone uses the fixed inset sheet from the start.

### 6. Decisions for the user (overrulable)
1. **Who gets the chip:** only Claude **CLI / VS Code** sessions with MCP evidence in the transcript (healthy or
   stale). Desktop, `-p`/`sdk-cli` and Auggie get no chip (desktop runs the app's own MCP set, names connectors by
   UUID, and cannot be reloaded from here). Alternative: show the read-only active list for desktop too.
2. **Reload stays stale-gated:** the button appears in the popover only when the server reports `stale` (a configured
   server the transcript never loaded, with delta evidence); otherwise the popover says everything is loaded. Making
   Reload available always would mean changing `mcp_reload_start`'s gate and the rule-6 Reload MCP exception wording.
   Related known gap (not fixed here): a session that started with **zero** MCP servers has no MCP evidence, so it shows
   no chip even after a server is added — fixing that is an evidence-rule change (treat a `deferred_tools_delta` with
   no `mcp__` names as `loaded = []`) with its own false-positive risk (A-F1), better as a follow-up.

## Implementation (implementer)

- `aitracker/providers/claude.py:103` `mcp_state` assembles sanitised rows, counts, chip and summary; `:157` `_mcp_evidence` accumulates raw names, connection/problem status and removed/readded tool names. Real transcript attachment keys verified without printing values.
- `aitracker/web/app.js:2767` `renderMcpChip` renders the disclosure once per host and preserves button state on unchanged polls; `index.html:117`, `ext_cr_detail.js:1373,2436` mount it in both headers; `app.css:676` styles desktop and phone. `README.md:185,259` describes the chip.
- `tests/test_mcp_drift.py` tests `test_servers_rows_status_scope`, `test_servers_raw_names_disconnect_and_readd`, `test_servers_none_without_evidence_or_judgment`, and expanded `test_secret_absent_from_detail_cache_and_http`; `test_mcp_reload.py` updates `test_page_wires_both_views`; `test_mcp_chip.py` tests `test_slot_next_to_status_pill`, `test_stale_chip_popover_has_reload`, `test_open_state_survives_poll`, `test_hidden_without_servers_and_no_reload_when_fresh` using real SPA functions and the node DOM harness.
- Red-by-scoped-revert: all listed tests failed with their respective server assembly/judgment, raw names, readd, secret-shaped row, mount, reload call, signature preservation or hidden toggle reverted; scope and pending-status mutations also failed the relevant row tests. Existing modified page-wiring tests failed when the CR call was reverted. Fixes restored; `python3 -m unittest discover -s tests -p 'test_mcp*.py'`: 26 passed. `node --check` passed for both changed JS files.
- Commit-hook first attempt stopped on the known pre-existing `tests.test_folder_terminal.TestFreshFolderShellQueuesInsteadOfOverflow.test_startup_wait_expiry_feeds_a_note_and_still_leaves_one_pty` timing flake; its isolated rerun passed. The single flake retry then exposed a real test import error: the hook loads `tests.test_mcp_chip` as a package, unlike discovery; changed the harness import to `tests._tsplit_dom` and the package-mode MCP suite passed (26 tests). Hook tested HEAD `6fcfc542376809b9a87f70a101fb6f28d925c666` against `personal/main` at the same SHA.
- The repaired hook run passed MCP and stopped at `tests.test_tsplit_shared.TestSources.test_15_css_block`: its old blanket marker ban conflicted with the explicitly planned native disclosure. Moved MCP CSS out of the split block and narrowed the marker assertion to that block; the assertion fails if a split marker is reintroduced. `tests.test_tsplit_shared` and the MCP package suite passed together (53 tests).
- Deviations: session id is part of the render signature to prevent a reused button retaining a prior session's reload target; gate is the requested commit hook rather than a separate `make check`. No server restarted, no push. Viewport/live-server checks deferred per explicit no-restart instruction. Full hook outcome recorded in the implementer handback.

## Reconciliation (main thread, 2026-12-15)
Review: `reports/mcp-chip.review.md` (opus). Verdict per finding:

| # | Sev | Verdict | Note |
|---|---|---|---|
| F1 | high | confirmed | Reviewer replayed real transcript ce252714: auth-stub-only servers counted active. Apply the review's fix as written. |
| F2 | medium | confirmed | `removedNames` ignored + sticky per-server status from snapshot lists. Apply; keep `loaded`/`missing`/`stale` and the reload gate semantics unchanged. |
| F3 | medium | confirmed | No edge clamp; `.crd{overflow:hidden}` / `main{overflow-x:hidden}` can clip. Apply the planned small clamp (fixed position from chip rect, flip left when it would overflow) — no positioning library. |
| F4 | low | confirmed | Footer wording must not claim "all loaded" when a row is failed/needs sign-in. One-line condition. |
| F5 | low | confirmed | Add session-switch test (popover closes, Reload targets new sid) and make the XSS test fail under `innerHTML`. |
| F6 | low | confirmed | Return focus to the chip on Escape. One line. |

Missed by both: none identified. Not examined by the review: a live browser render at 390/768/1280 (no browser in the review sandbox) — after `make serve` the user sees it live.

## Review fixes (fixer)

- F1 `test_servers_auth_stub_is_needs_auth`: red → green.
- F2 `test_servers_snapshot_disconnect_reconnect`: red → green; loaded/missing/stale unchanged.
- F3 `test_popover_clamped_to_viewport`: red → green; fixed chip-rect positioning with flip.
- F4 `test_hidden_without_servers_and_no_reload_when_fresh`: red → green.
- F5 `test_session_switch_closes_and_retargets` and `test_slot_next_to_status_pill`: already green on reviewed code; both red on scoped mutations, green on restoration (session close, signature, and innerHTML mutations).
- F6 `test_escape_restores_focus_only_inside_chip`: red → green.
