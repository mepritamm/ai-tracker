# Deep links — adversarial review A (server + security)

Reviewer: opus, read-only. Worktree `deep-links`, HEAD `7d1a74e`, base `personal/main` `5737a373`.
Scope: `aitracker/deeplink.py`, `util.path_ref`, `registry.resolve_ref`, `server.py` (shell paths,
HEAD, 404s, DL-ROUTE page, RO allow-list, `/api/deeplink-error(s)`, `/api/diff` + `/api/file`),
`page.py` injection, `store.record_deeplink_error`, the conventions data note, `.gitignore`,
fix-flags `resolve.py`, the `make bundle` path.

Counts: **0 blocker, 2 major, 9 minor** (+ 3 nits / leave-alone notes).

## What held up (probed, not taken on trust)

Probed live against an in-process server on a free port (stopped by `shutdown()`):
- `/api/list/page` and `/api/search/all` reach their JSON handlers (200 JSON), not the shell.
- `/api`, `/vendor` → plain `send_error` 404; `/nope`, `/favicon.ico`, `/Board`, `/session;x`,
  `/board/..`, `/board\..\api`, `/session%2F..%2F..%2Fetc`, absolute-form `http://127.0.0.1/session/x`
  → DL-ROUTE 404 page; none reflect the path.
- `/help/%00`, `/sessions/<svg onload…>` serve the SPA without reflecting the segment.
- `/api/diff` / `/api/file` with a bad sid or unknown ref → DL-SESSION/DL-TOKEN JSON before any FS access;
  no raw `file=`/`path=` reader remains anywhere in `aitracker/`, `scripts/`, `.claude/skills/`
  (grep clean; only tests that assert the refusal mention them).
- `POST /api/deeplink-error` from a proxied/tunnel caller is refused (401/403), and do_POST's
  `_readonly()` deny-all runs before the body; GET of the log is `_local_caller`-gated and not in
  `_RO_GET_ALLOW`.
- Login gate keeps the path: the login page does `location.reload()` on success.
- Dedupe (`code|kind|view|resolver`), 5-sid cap and 200-record eviction work; ref collisions inside
  one session return DL-AMBIGUOUS; a ref from session A used under session B returns DL-FILE.
- Red-proof spot checks on a scratch copy: removing `is_shell_path` from `do_HEAD` and removing
  `and not shell` from the GET RO gate each turn `tests.test_deeplink` red.
- Real data: the 4 local transcripts whose first `sessionId` differs from the filename still
  round-trip `files[0].ref → resolve_ref` (parse_session's `meta.sessionId` comes from later lines).

## Findings

### F1 — MAJOR — `make bundle`: `/api/diff` and `/api/file` crash with `NameError: DL_CODES`
- **Defect:** `aitracker/server.py:17` imports `from .deeplink import CODES as DL_CODES, …`;
  `server.py:503` (`_deeplink_api_error`) uses `DL_CODES`. `scripts/bundle.py:strip_module` drops
  every import line and flattens names, so the alias `DL_CODES` is never defined in
  `dist/tracker.py` (only `CODES` is).
- **Repro:** `git archive HEAD aitracker scripts | tar -x -C $S; python3 scripts/bundle.py`, then run
  the bundle's `Handler` in-process and `GET /api/diff?id=x&ref=bad` → `NameError: name 'DL_CODES' is
  not defined`, the connection closes with no response (same for `/api/file?id=x&ref=bad`).
  Expected: 400 JSON `{"code":"DL-TOKEN"}` like the package build. `--version` still runs, so the
  existing `TestBundle` (version/help/selfcheck only) stays green.
- **Fix direction:** make the bundle define the same name the package uses. Must NOT add a second
  copy of the registry or move policy into the bundle.
- **Way:** in `server.py:17` import `CODES` without an alias (no other module in `bundle.ORDER`
  defines `CODES`; grep-verified) and use `CODES.get(code, "link error")` at `server.py:503`. Same
  latent class, pre-existing: `server.py:18` `from .providers import claude as claude_provider` →
  `claude_provider.resume_target` (dist line ~27414) is undefined in the bundle too; either rewrite
  `claude_provider\.` to empty in `strip_module` like `tunnel.`, or note it as known.
- **Test (red before fix):** extend `tests/test_integration.py::TestBundle` with a case that builds the
  bundle, `runpy.run_path`s it, serves `Handler` on an ephemeral port and asserts
  `GET /api/diff?id=x&ref=bad` → 400 with `code == "DL-TOKEN"`. Optionally a static check: every
  `from .X import a as b` in a module listed in `bundle.ORDER` has `b` defined in the bundle.

### F2 — MAJOR — Augment VS Code / Cursor sessions get no `ref`; their Files rows can't open at all
- **Defect:** refs are stamped per provider (`providers/claude.py:3874`, `providers/auggie.py:858`),
  not at the shared seam. `providers/augment_ext.py:276` returns `"files": files` from
  `_files_touched` (`{path, t}` only), and `registry.parse_any` (`registry.py:539-573`) adds nothing.
  The client (`shared.js openDiff`, `ext_cr_detail` `data-ref`) now refuses a row with no ref
  (`DL-TOKEN`), and the server accepts no path param.
- **Repro:** open an `augment-vscode:`/`augment-cursor:` session → Files → any row. Actual: DL-TOKEN
  error state (and `/api/file` never called). Base: `/api/file?path=` showed the file text. This is
  the provider-asymmetry tracker-gap forbids (three providers, two covered).
- **Fix direction:** compute `ref` once at the shared seam so every provider (current and future)
  inherits it and it is salted with exactly the id `resolve_ref` will use. Must NOT keep the
  per-provider copies (two implementations of one capability), must NOT change `path`.
- **Way:** in `registry.parse_any`, after `annotate_liveness` (which dedupes but keeps each
  survivor's original `path`), add `for f in d["files"]: if isinstance(f.get("path"), str): f["ref"] =
  path_ref(sid, "file", f["path"])` using the requested `sid` (the same value `resolve_ref` and the
  router use, and the value `d["id"]` is set to). Delete the `dict(f, ref=…)` wrappers in
  `claude.py:3874` and `auggie.py:858` (and their now-unused `path_ref` imports). Plans keep their
  own stamping in `plans.py` (one producer).
- **Test (red before fix):** in `tests/test_deeplink.py`, an end-to-end case per provider (Claude,
  Auggie, Augment ext fixture): `parse_any(id)` → take `files[0]["ref"]` → `resolve_ref(id, "file",
  ref) == (files[0]["path"], None)`, plus a server request `GET /api/session?id=` →
  `/api/diff?id=&ref=` → 200. Today every server test mocks `resolve_ref` and the resolver test
  mocks `parse_any`, so nothing proves an emitted ref resolves through the real route; the Augment
  case is red now.

### F3 — MINOR — classic stale pending link reports kind `pending.item`, which the server rejects
- **Defect:** `aitracker/web/app.js:2057` `UI.route.report("DL-PENDING","pending.item",…)`;
  `deeplink.KINDS` has `pending` and `item` but not `pending.item` → `validate` raises → 400 → the
  record is silently lost (the client only stops on 403).
- **Repro:** classic view, open `/pending/<gone id>` → POST body `kind:"pending.item"` → 400, nothing
  in `deeplink_errors.json`. Expected: one `DL-PENDING|pending|pending|pending.item` record.
- **Fix direction:** client sends a registered kind; the registry stays the server's. Must NOT widen
  KINDS to accept dotted free-form kinds.
- **Way:** `app.js:2057` → kind `"pending"` (resolver `"pending.item"` is fine — it matches
  `_NAME_RE`), matching CR's `dialogError('DL-PENDING','pending',…)` at `ext_cr_boot.js:2006`.
- **Test:** a source scan in `tests/test_ui_dialog_routes.py`: every literal second argument of
  `UI.route.report(`, `reportRoute(`, `dialogError(` and `err(` across `web/*.js` is in
  `deeplink.KINDS` (red today on `pending.item`).

### F4 — MINOR — the client re-derives the server's reporting gate (rule 5)
- **Defect:** `aitracker/web/ui.js:1546-1553` hard-codes the loopback host list
  (`localhost|127.0.0.1|::1`) and copies `_NAME_RE`/`_SID_RE`. The server already decides
  (`_local_caller`, `deeplink.validate`). Drift is already visible: an IPv6 page has
  `location.hostname == "[::1]"` (bracketed), and a `*.localhost` term-tab host or an AUTH-on local
  hostname that the server accepts is skipped by the client.
- **Fix direction:** let the server's answer decide. Keep the 403 latch (`reportBlocked`) and the
  `trackerReadOnly` short-cut (that value IS server-served). Must NOT move the server gate to JS.
- **Way:** delete the hostname block and the three regexes in `report()`; on a 400 also latch or just
  drop. (If the request volume matters, the client already dedupes per key.)
- **Test:** `tests/test_ui_routes.py` fake-DOM case: `location.hostname = "[::1]"`, call
  `UI.route.report(...)` → assert one fetch to `/api/deeplink-error` (red today).

### F5 — MINOR — `resolve.py clear-links` is a second, unlocked writer; data note is inexact
- **Defect:** `.claude/skills/fix-flags/resolve.py` `clear-links` calls `save()` (fixed `.tmp` name,
  no `deeplink_errors.json.lock` flock) while the server may be inside `_update_json`. The rule-6
  data note (`conventions.md:78`) says the file "is written only through
  `store.record_deeplink_error` and `store.clear_deeplink_errors` … only from a local caller posting".
  When the file is missing and cwd isn't the repo, the fallback `aitracker/deeplink_errors.json`
  path makes `clear-links` crash (`FileNotFoundError`) or create a stray file.
- **Repro:** run `resolve.py clear-links` while the app posts a record → the post's write can be lost
  (classic lost-update; same race `_update_json` was introduced to fix).
- **Fix direction:** one writer path, as the note says. Must NOT add a third writer.
- **Way:** make `clear-links` POST `/api/deeplink-errors/clear` (the SKILL.md already documents it),
  or take the same `.lock` flock with `fcntl.flock` around a read-modify-write; and make `list`/`links`
  print "no link errors" without creating anything when the file is absent. If the direct write is
  kept, amend the data note to name `resolve.py clear-links` as a writer.
- **Test:** `resolve.py selfcheck` case: hold `deeplink_errors.json.lock` with `flock` in a thread,
  run `clear-links`, assert it waits (or that it calls the API); plus `clear-links` in an empty tmp
  cwd does not raise.

### F6 — MINOR — token-shaped values still reach the record (the "never a link token" promise)
- **Defect:** `deeplink.py:_name/_sid` refuse only a value that *fullmatches* 16 hex. `view`/
  `resolver` accept any `[a-z][a-z0-9_.-]{0,40}`; `sid` any `[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}`.
- **Repro:** POST `{"code":"DL-FILE","kind":"file","sid":"abcdef0123456789x","view":
  "abcdef0123456789z","resolver":"b"}` → 200, stored verbatim (probed).
- **Fix direction:** view/resolver are a closed vocabulary the router owns — validate against a
  server-owned set; sid against the providers' id shape. Must NOT start storing paths or refs.
- **Way:** add `VIEWS`/`RESOLVERS` tuples next to `KINDS` in `deeplink.py` (the names the client
  sends: `board, sessions, session.dialog, config, pending, …`; resolvers = KINDS ∪ the dotted few in
  use), `_name` checks membership; `_sid` refuses any 16+ hex run (`re.search(r"[0-9a-f]{16}", v)`)
  except the uuid shape and `auggie:`/augment prefixes. Ship the sets to the page like CODES only if
  the client needs them.
- **Test:** extend `test_error_post_refuses_bad_fields` with the two suffixed values above (red today).

### F7 — MINOR — `path_ref` overclaims "cannot be reversed"
- **Defect:** `util.py:17-27` is an unkeyed sha256 of `sid NUL kind NUL path`. The sid is in the same
  URL, so anyone holding a shared link can confirm guessed paths offline (`~/.ssh/config`,
  `/Users/<name>/…/.env`). Not a leak of unguessed paths, and the paths are already in `/api/session`
  for callers who can read it — so impact is low; the docstring/data note overstate it.
- **Fix direction:** either key it, or correct the claim. Must NOT make refs non-deterministic across
  polls (the client compares them).
- **Way:** preferred: HMAC-SHA256 with a per-install secret created once in an app-owned, gitignored,
  0600 file (`aitracker/deeplink_key`), read at call time; refs then stop being guess-checkable and
  survive restarts. Minimal: reword the docstring to "opaque and session-salted; not secret against a
  guessed path".
- **Test:** if keyed: `path_ref(sid,k,v) != sha256(sid\0k\0v)[:16]` and stable across two calls/a
  reload of the module.

### F8 — MINOR — HEAD and GET disagree on unknown page paths
- **Defect:** `server.py do_HEAD` (≈ line 507-518): any path that isn't `/api/image`, `/` or a shell path
  → `send_error(405)`; GET of the same page-shaped path → 404 DL-ROUTE page. (`/api/*` HEAD 405 is
  pre-existing.)
- **Repro:** `HEAD /nope` → 405; `GET /nope` → 404 (probed).
- **Fix direction:** HEAD mirrors GET status for page-shaped paths; keep 405 for `/api/*`.
- **Way:** in `do_HEAD`, after the shell branch: if not `/api…`/`/vendor…`, authok → call
  `_serve_deeplink_error("DL-ROUTE", 404)` (it already omits the body for HEAD).
- **Test:** `test_head_matches_get_and_other_head_405`: `HEAD /nope` → 404, empty body (red today).

### F9 — MINOR — a read-only/tunnel visitor on an unknown page path gets 403 JSON, not the DL-ROUTE page
- **Defect:** `server.py` GET RO gate (`if ro and p.path not in _RO_GET_ALLOW and not shell`) fires
  before the DL-ROUTE fallback, so `/nope` from a phone over the tunnel returns
  `{"error":"read-only…"}`, a page that names no code. The DL-ROUTE page reveals nothing.
- **Fix direction:** page-shaped non-API paths get the same 404 page for every caller. Must NOT
  open any `/api` route to RO.
- **Way:** compute `page_like = not (p.path.startswith("/api") or p.path.startswith("/vendor"))` and
  let the RO gate skip it when it isn't in EXTRA_GET; it then falls through to
  `_serve_deeplink_error`.
- **Test:** in `test_proxied_cross_origin_and_readonly_refused` (RO block): `GET /nope` → 404 with
  `DL-ROUTE` in the body (red today: 403 JSON).

### F10 — MINOR — `/api/diff` and `/api/file` now parse the session twice per open
- **Defect:** `resolve_ref` calls `parse_any(sid)` (full detail + `annotate_liveness`' `os.path.exists`
  per file); `/api/diff` then calls `drill(sid,"diff",fp)` which parses again. The CR diff dialog
  calls both endpoints, so four parses per open.
- **Fix direction:** leave alone unless it shows in timing — parse is mtime-cached in the Claude
  provider. If it matters, have `resolve_ref` take the already-built `files` list from a cached
  detail. Document in the PR.
- **Test:** none needed now.

### F11 — MINOR — test gaps that let F1/F2 ship
- `tests/test_ui_routes.py:263-269` proves `/api/list/page` and `/api/search/all` aren't shell paths
  only via `is_shell_path`, not through the dispatcher order. Add a live `_ServerCase` request for
  both → JSON content type (green today; guards a future reorder).
- No end-to-end ref round-trip (see F2's test) and no bundle runtime request (see F1's test).

### Nits / leave alone (direction stated)
- **N1** — `deeplink.py` `MAX_ERRORS`/`MAX_SIDS` are bound at import and unused (store reads
  `config.*` live). Delete them; no test.
- **N2** — `registry.resolve_ref(kind="plan")` has no server caller (plan dialogs check refs
  client-side). Keep only if leg 3 will route `/api/plan` through it; otherwise delete the branch and
  its test, or wire `/api/plan?ref=`.
- **N3** — the `//` refusal in `is_shell_path` is dead on this Python (3.12's `http.server` collapses a
  leading `//` to `/` before `self.path` is set): `GET //` serves the SPA and `//session/x` would be
  served as `/session/x`. Harmless (same origin, no redirect). No code change; fix the impl note
  ("`//` refused") and the test comment ("never the SPA").
- **Pre-existing, leave alone:** a relative `files[].path` is opened by `/api/file` relative to the
  server's cwd, not the session's (`annotate_liveness` anchors it with `_local_path(p, cwd)`; the
  resolver could return that anchored path). Same as base; mention in the PR.

## tracker-gap verdict
- Shared seam: **not met** for files — refs live in two providers and miss the third (F2). Plans are
  single-producer and fine. Server owns the code registry and shell roots (page.py substitution) —
  met; the client's report gate is a re-derivation (F4).
- Both providers: Claude + Auggie covered and tested; Augment ext not (F2).
- Tests go red: the server/shape tests I mutated do go red; the two shipped defects (F1, F2) have no
  test that could go red.

## Overall clean fix list
1. **F1** `server.py:17,503`: import `CODES` unaliased, use `CODES.get`; add bundle runtime request test
   to `TestBundle` (and either fix or note the pre-existing `claude_provider` alias).
2. **F2** stamp `ref` once in `registry.parse_any` after `annotate_liveness`, salted with the requested
   sid; remove the claude/auggie copies; add per-provider parse→resolve→`/api/diff` round-trip tests
   incl. an Augment ext fixture.
3. **F3** `app.js:2057` kind `"pending"`; add the KINDS source-scan test.
4. **F4** drop the hostname list and copied regexes from `UI.route.report`; rely on the server's 403;
   add the `[::1]` test.
5. **F5** route `resolve.py clear-links` through the locked store/API (or amend the data note); no
   stray-file creation.
6. **F6** server-owned VIEWS/RESOLVERS sets; refuse embedded 16-hex runs; extend the refusal test.
7. **F7** HMAC with a per-install key, or correct the docstring/data-note wording.
8. **F8** HEAD → 404 DL-ROUTE for page-shaped paths; test.
9. **F9** RO gate lets page-shaped non-API paths fall through to DL-ROUTE; test.
10. **F11** live dispatcher test for `/api/list/page` + `/api/search/all`.
11. N1–N3: delete dead constants, decide the plan resolver branch, fix the `//` wording. F10 and the
    relative-path note: document only.
