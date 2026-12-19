# Adversarial review — Part A (MCP drift detection, commit c43b680)

Reviewer: opus, read-only. Scope: `aitracker/providers/claude.py:18-160` (config reader, `mcp_state`,
`_mcp_evidence`), `:2295/2304/2377/2773` (pass wiring), `registry.py:304`, `web/app.js:2764-2770`,
`web/ext_cr_detail.js:2436-2442`, `tests/test_mcp_drift.py`. Lens: `tracker-gap` + conventions rule 6
"Data note (MCP config …)".

Method: read the changed regions; checked `~/.claude.json` key shapes (keys only, no values); scanned
the 40 newest real transcripts for MCP evidence record types; ran the shipped `mcp_state` read-only
over the 25 newest real transcripts and printed only server names / counts.

## What holds (attacked, not broken)

- **Header / env / command / args / headersHelper values** never reach an output: `_mcp_entries`
  (claude.py:44-57) copies only `name`, `scope`, `type` (whitelisted), `_safe_url(url)`. Odd shapes
  (non-dict spec, list headers, non-str name, >120-char name) are skipped or never read. The
  `file_pass` blob holds only the sanitised shape. Userinfo, query and fragment are dropped
  (`_safe_url`, claude.py:26-41). Tests cover detail repr, `_mcp_cfg_pass` repr, the pickled cache
  blob and the real `/api/session` body (test_mcp_drift.py:82-101). `/api/list` does not carry `mcp`.
- **Evidence sources match real transcripts**: `deferred_tools_delta` in 36/40 recent files,
  `mcp_instructions_delta` 39/40, `api-request-shape` 39/40 (14/40 carry `mcp__` tool names).
  Normalisation `[^A-Za-z0-9_-]→_` matches (`plugin_dynatrace_dynatrace`, `claude_ai_*` seen);
  connectors/plugins are never in `configured`, so never "missing".
- **Liveness**: `_host_start` None/0.0 → `stale False`, `started None`; finished sessions never badge.
  Auggie → `mcp: None` via `registry.parse_any` setdefault; both renderers guard `m && m.stale`.
- **Cost**: `~/.claude.json` (328 KB here) goes through `util.file_pass` — one `stat` per poll, a
  re-parse only when the CLI rewrites it (~every 20 s, ~5 ms). Transcript evidence rides the existing
  cached pass (zero extra I/O). Bounded: 8 MiB / 256 KiB reads, ≤200 entries, names ≤120 chars.
- **cwd0** is the first cwd (test row 2 moves to `/changed`; reverting to last-cwd turns the
  `configured` set assertion red). Tests are meaningful, not tautological.

## Findings

### F1 (MEDIUM) — badge text asserts a cause the rule cannot establish; real live false positive
- Defect: `ext_cr_detail.js:2439-2440` and `app.js:2768` print "MCP config changed since this session
  started: X not loaded" whenever `stale`. The evidence rule (`mcp_state`, claude.py:117-123) only
  knows "configured, never seen". In a tool-search-OFF session (no `deferred_tools_delta`, so no
  `failedMcpServers`), a server that FAILED at start is indistinguishable from one ADDED after start.
- Repro (real data, names only): live session `eee5cde2` (entrypoint cli; transcript has only
  `mcp_instructions_delta`×7 + `api-request-shape`×6, no deferred delta) → `stale: True`,
  `missing: ['dynatrace-nonprod', 'assistant-ops']` (user / local scope). Neither was added after start as
  far as the evidence shows; expected: no "config changed" claim. For a bg job the same state offers
  Reload, which stops the running turn and cannot fix a server that is down.
- Fix direction: (a) honest, server-owned wording; (b) only assert `stale` (and offer Reload) when the
  transcript carries failure-recording evidence. Must NOT change: names-only shape, the
  `loaded is None → stale None` unknown rule, connector exclusion.
- Way: in `_mcp_evidence` set `seen["delta"] = True` on a `deferred_tools_delta` attachment (add
  `"delta": False` to the initial dict at claude.py:2304 and in the test helper dicts). In `mcp_state`:
  `stale = bool(hs and missing) if loaded is not None and seen.get("delta") else None` (keep
  `missing` populated so the UI can still list it informationally), and emit
  `label` = `"Configured MCP server(s) not loaded in this session: X (added after it started, or failed
  to connect)"` when `missing and hs`, else `""`. Both renderers print `m.label` (show row when
  `m.label || m.reload_status`); Reload button stays keyed on `m.stale` (Part B policy). Delete both
  JS literals (also closes F5).
- Test: in test_mcp_drift add a transcript with only `api-request-shape` + `mcp_instructions_delta`
  and a configured-but-absent server, host live → assert `stale is None` and `label` non-empty;
  red on current code (stale True). Assert the label string appears in neither JS file.

### F2 (MEDIUM) — non-CLI launches badge every configured server
- Defect: `mcp_state` compares against `~/.claude.json`/`.mcp.json` regardless of how the session was
  launched. Desktop (`claude-desktop`) and SDK/`-p` (`sdk-cli`) sessions often run with their own MCP
  set (`--mcp-config`, `--strict-mcp-config`). In the last 300 transcripts: sdk-cli 108,
  claude-desktop 104, cli 81, claude-vscode 6.
- Repro (real data): desktop transcript `3e0d7871` → 10 loaded, `missing` = 20+ user-scope
  local orchestration app servers. Not live now (stale False); while live it would badge "config changed" for
  every one. Expected: unknown (no badge).
- Fix direction: only judge sessions whose launcher reads the shared config: entrypoint in
  `{"cli", "claude-vscode"}` (bg jobs report `cli` — verified in `~/.claude/sessions/*.json`); others
  → `stale None`, `label ""`. Must NOT change Auggie (`None`) or the CLI path.
- Way: pass `meta.get("entrypoint")` from `parse_session` (claude.py:2773) into
  `mcp_state(seen, hs, entrypoint)`; first line: `judged = entrypoint in ("cli", "claude-vscode")`.
  Keep `configured`/`loaded` as is.
- Test: same fixture with `'entrypoint': 'claude-desktop'` on the first row → `stale is None`; red today.

### F3 (MEDIUM) — sanitised URL still carries the path, which is a common home for keys
- Defect: `_safe_url` (claude.py:26-41) keeps the path; `configured[].url` is returned on every
  `/api/session` poll, including to read-only / tunnel viewers. Many hosted MCP providers put the API
  key or a per-user secret in the path (e.g. `https://<host>/api/mcp/s/<key>/mcp`). No renderer reads
  `url` (grep of app.js / ext_cr_detail.js: zero uses), so it is pure exposure.
- Repro: spec `{"type":"http","url":"https://mcp.example.com/s/SECRET-IN-PATH/mcp"}` →
  `/api/session` body contains `SECRET-IN-PATH`. Expected: absent.
- Fix direction: return no path. Must NOT change names/scope/type or the HTTP-only scheme filter.
- Way: in `_safe_url` drop `u.path` (`urlunsplit((scheme, host, "", "", ""))`) — or drop the `url`
  key from `_mcp_entries` entirely since nothing consumes it. Update the data note in
  `.claude/rules/conventions.md` rule 6 ("scheme, host, port — never path, userinfo, query or fragment").
  Adjust test_mcp_drift.py:86 expectation to `https://example.com:8080`.
- Test: put `SECRET-FIXTURE-TOKEN-123` in the fixture URL path too; the existing body/cache/repr
  `assertNotIn` checks go red on current code.

### F4 (LOW) — server names containing `__` are never matched
- Defect: `_mcp_evidence.tool` (claude.py:132-134) takes the segment before the FIRST `__`; a configured
  server `my__srv` has tools `mcp__my__srv__x` → recorded as `my` → `my__srv` reported missing.
- Fix: in `tool()`, add every prefix candidate: for each `__` split point in `name[5:]` (excluding the
  last, which starts the tool name) add the joined prefix. Must NOT drop the first-segment entry.
- Test: `addedNames: ['mcp__my__srv__x']`, configured `my__srv` → not missing; red today.

### F5 (LOW) — label duplicated in two renderers (rule 5: server owns labels)
- Both JS files build the same sentence. Folded into F1's `label` field; test: assert the literal is
  absent from both JS files and `m.label` is read by both.

### F6 (LOW) — `.mcp.json` opened without a regular-file check; NUL path not caught
- Defect: `_mcp_json` (claude.py:60-69) `open()`s `<cwd0>/.mcp.json`; a FIFO there blocks the
  request thread forever. `mcp_configured` catches only `OSError`; `os.stat` on a path with an
  embedded NUL raises `ValueError` → whole `/api/session` 500 for that session.
- Fix: in `_mcp_json`, `os.open(path, O_RDONLY|O_NONBLOCK)` + `fstat` → return `{}` unless
  `S_ISREG`; in `mcp_configured` catch `(OSError, ValueError)` around both `file_pass` calls.
- Test: `os.mkfifo(<cwd>/.mcp.json)` → `mcp_configured(cwd)` returns user servers within a timeout;
  hangs today.

### F7 (INFO, no change) — forks/continued sessions inherit the parent's evidence
- A fork copies parent lines, so a server the parent loaded masks one the fork's process lacks
  (false negative only — never a false badge). Document as a known gap in the durable file.

## Clean fix list (apply in this order)
1. F3: `_safe_url` → scheme://host[:port] only (or drop `url`); fixture secret also in URL path;
   update the rule-6 data note wording.
2. F1+F5: `seen["delta"]` flag; `stale` requires it; server-owned `mcp.label`; both renderers print
   `m.label`; delete the two JS literals; tests for tool-search-off session and literal absence.
3. F2: `mcp_state(seen, hs, entrypoint)`; judge only `cli` / `claude-vscode`; desktop test.
4. F4: prefix candidates in `tool()`; `my__srv` test.
5. F6: regular-file check in `_mcp_json`; catch `ValueError` in `mcp_configured`; FIFO test.
6. F7: one line in reports/mcp-drift-reload.md known gaps.
Gate after: `unset TRACKER_AUTH OR_KEY_CMD; make check` → `selfcheck ok`; restart needed (parse + UI).
