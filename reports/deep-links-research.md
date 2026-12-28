# Deep links for every view, panel and dialog — research

Context: the user chose **real paths** (not hash routes) and asked that **every dialog** get a deep link,
with a stated policy for a stale or invalid id. These findings back the revised plan at
`~/.claude/plans/7a0a059a-0341-4d66-843f-343b2e2d61fa-drafts/plan-for-review.md`.

## 1. SPA fallback on the server

- Serve the inlined shell (`page.build_page` via `server._page_response`) with `200` and `Cache-Control: no-store`,
  but **only** when the first path segment is in a fixed list of known views. `/api/*`, `/vendor/*` and unknown
  first segments keep `send_error(404)`.
- Run the check after `_authok` and `_readonly`, and let shell paths through the read-only allow-list so tunnel
  visitors don't get a 403 (`_RO_GET_ALLOW` is an exact list today).
- HEAD must answer like GET, without a body — RFC 9110 §9.3.2: https://www.rfc-editor.org/rfc/rfc9110.html
- Match routes on the **raw** path: `urllib.parse.urlsplit` treats a leading `//` as a netloc and does not
  percent-decode — https://docs.python.org/3/library/urllib.parse.html
- Accept a trailing slash on the server; tidy it on the client.
- Don't add `<base href="/">`: it re-targets in-page `#fragment` links —
  https://developer.mozilla.org/en-US/docs/Web/HTML/Reference/Elements/base . Keep every URL absolute instead.
- Vue Router's history-mode guide recommends exactly this: an index.html fallback plus a client-side 404 —
  https://router.vuejs.org/guide/essentials/history-mode.html
- Google recommends the History API over fragments for app URLs —
  https://developers.google.com/search/docs/crawling-indexing/javascript/javascript-seo-basics

## 2. History semantics

- `pushState` to open a dialog or move to another view, panel or section; `replaceState` for filters and URL fixes.
- One `popstate` handler re-renders from `location`, so Back closes a dialog. `pushState` fires neither `popstate`
  nor `hashchange` — https://developer.mozilla.org/en-US/docs/Web/API/Window/popstate_event ,
  https://html.spec.whatwg.org/multipage/nav-history-apis.html
- Call `replaceState` once on the initial entry (so the entry carries router state).
- A deep link to a dialog draws its parent view underneath.
- Closing a dialog opened in the app calls `history.back()`; closing one reached by a deep link calls
  `replaceState` to the parent (otherwise Back would leave the app). This follows the React Router modal example —
  https://github.com/remix-run/react-router/blob/v6/examples/modal/src/App.tsx

## 3. Stale and invalid links

- Show a not-found state **inside the nearest valid parent** and keep the URL: a missing session shows in the
  sessions list with a notice; a missing file shows in that session's diff panel. Unknown top-level paths get a
  real 404. Use `replaceState` only to normalise a URL.
- This follows TanStack Router's fuzzy `notFoundMode` —
  https://tanstack.com/router/latest/docs/framework/react/guide/not-found-errors — and React Router's error
  boundaries — https://reactrouter.com/how-to/error-boundary
- Wrap `decodeURIComponent` in try/catch: it throws `URIError` on a bad `%` escape —
  https://developer.mozilla.org/en-US/docs/Web/JavaScript/Reference/Global_Objects/decodeURIComponent .
  A malformed path shows a not-found state at the root.

## 4. Migrating the existing hash links

- On boot, before the first render, `replaceState` `#help/...` and `#config/...` to path form; keep a
  `hashchange` fallback for links typed or clicked later. Move the remaining `location.hash` writes onto the router.
- Login already keeps the URL (`server.py` serves the login page at the requested path; it calls
  `location.reload()` on success), so add no `returnTo` parameter. If one is ever added, never accept a redirect
  URL from input — OWASP: https://cheatsheetseries.owasp.org/cheatsheets/Unvalidated_Redirects_and_Forwards_Cheat_Sheet.html

## 5. Security

- Put path segments into the page only with `textContent` or `setAttribute` on safe attributes, never `innerHTML`
  (OWASP DOM-based XSS Prevention Cheat Sheet).
- Build links from `encodeURIComponent` segments with an absolute `/` prefix.
- Never map URL paths to files on disk; keep the fixed `/vendor` table (`term_vt.py:6752-6759`).
- Add a self-check with an `<img onerror>` segment and an encoded `..%2f` segment — https://community.owasp.org/attacks/Path_Traversal

## Recommendations for this app

1. **One server-owned list of shell roots** (`server.SHELL_ROOTS`, read by `_is_shell_path(raw_path)`) decides the
   200 shell vs 404; `page.build_page` substitutes it into the JS the same way `LIVE_MARK` is substituted
   (`page.py:7,31`), so the client route table never holds a second copy.
2. **HEAD mirrors GET** for `/` and shell paths (headers only); every other HEAD keeps today's 405
   (`server.py:464-467`).
3. **One router in Shared** (`UI.route` in `ui.js`, beside `UI.nav` at `:1095`) parses, formats, pushes and
   handles `popstate`; dialogs register their route through **`UI.modals.open({route})`**, the one seam every
   dialog already passes through (CR hosted dialogs, `shared.js _openModal`, the image lightbox, the launch picker).
4. **Stable ids, not indexes**, in dialog URLs wherever the data has one (cmd/agent/shell ids, file path,
   narration key, image line); the index-based classic modals (prompt, task) get an index route with a
   "this item moved" state when it no longer matches.
5. **A deep link never performs an action.** Action dialogs (rename, model, effort, new session, folder picker)
   reopen their form only; one whose opening has a side effect (Claude login spawns a terminal) resolves to its
   parent Config section with the button highlighted.
6. **Stale ids degrade to the nearest valid parent with the URL kept**; unknown roots are a real 404; malformed
   escapes show the root not-found state.
7. **File paths travel as a query parameter** (`?file=`), not an encoded segment: `%2F` inside a path segment is
   decoded or rejected by some proxies, and the tracker is reached through a Cloudflare tunnel.

## Addendum (2026-12-28): the user's answers on paths and errors

- **No real path in any URL or API query.** This replaces recommendation 7 above (`?file=`). Paths become
  server-computed opaque refs: `util.path_ref(sid, kind, value)` = first 16 hex chars of
  `sha256(sid \0 kind \0 value)`. They are emitted on `files[].ref` and on the plan rows, and resolved only by
  scanning that session's own files or plans. A 64-bit collision inside one session is reported as
  `DL-AMBIGUOUS`, never guessed. The SPA's `?file=`/`?path=` callers (shared.js:1198, :1202; ext_cr_boot.js:607,
  :671) move to `&ref=`.
- **Error codes** are defined once, in `aitracker/deeplink.py` `CODES`, and served to the client through a
  `page.py` marker (same mechanism as `LIVE_MARK`).
- **Failures are recorded** in `aitracker/deeplink_errors.json` (gitignored, `store._update_json`, capped at 200
  keys and deduped by code+kind+view+resolver). Writes come from a local, non-read-only caller via
  `POST /api/deeplink-error`. Engineers read them in Config → Data files. This follows the
  `flags.json`/`seen.json` precedent.
- **Prompt and task routes:** the index route with a "moved" state was approved.
