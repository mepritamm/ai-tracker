# Files panel: group by location / type, show narration-style paths — technical plan

Status: PLAN (no code yet). Author: opus plan agent, 2026-12-16. Shape: `tracker-gap`.

## The ask (verbatim)

> "I would like to group the files by type; location; and other relevant pieces, the file names needs to be
> shortened as well; the filename needs to be something similar like its there in the narration; dont shorten
> it too much"

Screenshot context: control-room detail → EVIDENCE → FILES lists rows like
`/Users/pritammondal/Documents/Projects/AIeng…  +4  AGENT  md` — the absolute path is ellipsised from the
right, so every row looks identical. The narration in the same session reads `reports/PROJ-4874/technical-plan.md`.

## Step 1 — Frame the gap

**Capability (one line):** every `files` entry, for every provider, carries a narration-style display path
(cwd-relative, `$HOME`→`~` outside the project) plus its folder and type, and the control-room Files panel
groups rows under folder (default) / type / who headers, showing the short path while click-for-diff keeps
using the real absolute `path`.

**Where things are today (recorded file:line):**

| Piece | Location |
|---|---|
| Files panel renderer (control room) | `aitracker/web/ext_cr_detail.js:2962` `renderFiles(wrap, session)` — row text is `esc(f.path)` (line 2975), footnote line 2982 |
| Click-for-diff | `ext_cr_detail.js:2048` `case "file-row": ctx.dialog("file-diff", {sessionId, path: data-path})` — must keep the ABSOLUTE `f.path` |
| Panel registered | `ext_cr_detail.js:1575` `["files","Files"]`, rendered at `:2341` |
| Timeline tool rows (same full path) | `ext_cr_detail.js:790-794` `mergeTimeline` → `target: f.path` |
| Existing group-header pattern to reuse | Links panel `ext_cr_detail.js:2905-2911` (`.crd-link-group`), CSS `ext_cr_detail.css:1154-1165` |
| Row CSS | `ext_cr_detail.css:1257-1276` (`.crd-file-row`, `.crd-file-path` with `text-overflow: ellipsis`) |
| `_internal` test export | `ext_cr_detail.js:3922` |
| Claude producer of `files` | `aitracker/providers/claude.py:2981-2989` (Write/Edit → `{path, ops, created, last}`; `path` = the model's raw `file_path`, absolute OR relative), agent merge `:3131`, emitted `:3160` |
| Auggie producer | `aitracker/providers/auggie.py:488` `_touch`, `:720-722` (paths anchored by `_abs()` `:479`), emitted `:831` |
| Augment-ext producer | `aitracker/providers/augment_ext.py:275` |
| **Shared seam every provider's detail dict passes** | `aitracker/registry.py:333-334` → `util.annotate_liveness(d["files"], meta.cwd)` (`aitracker/util.py:386-483`), with `_local_path` `util.py:361-383` |
| Classic dashboard files list | `aitracker/web/app.js:2436-2441` (shows `base(f.path)` + dir) — out of scope, unaffected (fields are additive) |

**How the narration "shortens" paths today:** it doesn't. Narration is the assistant's own text
(`session.narrative[].text`), and the model writes cwd-relative paths itself. No JS or Python helper
relativizes paths anywhere (grep: no `relpath`/`shortPath`/`tildify` in `web/*.js`; the only `relpath` in
Python is `pending.py:140`, unrelated). The board's `shortDir()` (`ext_cr_board.js:561`) and dialogs'
`cwdTail()` (`ext_cr_dialogs.js:3046`) only trim a cwd to its last 1-2 segments — too aggressive ("don't
shorten it too much") and client-side.

**Asymmetry:** none between providers (no provider emits a display path); the gap is server→client — the
fact "this path relative to the session's cwd" is policy that needs `meta.cwd` + the server's `$HOME`, which
the client does not reliably have (Auggie/augment_ext cwds, server HOME vs a remote phone). So per conventions
rule 5 (**server owns policy, client renders**) the server emits it; the client only groups by fields it is
handed. A client-only helper would fork the relativize logic from `_local_path`'s cwd anchoring (the same
"relative path against which root" decision), which is exactly the two-implementations smell.

**Consumers:** server hook = `util.annotate_liveness` (already the one seam all three providers and both
UIs flow through, already computes the absolute `local` for each path); client hook = `renderFiles` (+ the
one-token change in `mergeTimeline`).

## Step 2 — Design

### Data shape (additive keys on every `files` entry; nothing removed or renamed)

```
{path, ops, created, last, agent?, alive,          # existing
 rel:  "reports/PROJ-4874/technical-plan.md",       # NEW display path
 dir:  "reports/PROJ-4874" | "" | null,             # NEW folder group key ("" = project root, null = not a local path)
 ext:  "md" | ""}                                  # NEW lowercase extension, no dot ("" = none / dotfile)
```

`rel` rules (the "don't shorten too much" contract — only prefixes are collapsed, never the tail):
1. Under the session cwd (`local == cwd` or startswith `cwd + os.sep`) → `os.path.relpath(local, cwd)`
   e.g. `reports/PROJ-4874/technical-plan.md`, `.claude/worktrees/foo/aitracker/web/app.js`.
2. Else under `$HOME` → `"~" + local[len(home):]` e.g. `~/.claude/plans/x.md`,
   `~/Documents/Projects/AIengg/example-service/src/a.py`.
3. Else → the normalized absolute path (`/tmp/x.py`, `/abs/new.py`).
4. Not a local path (`http(s)://…`, or relative with no cwd) → `rel = path` unchanged, `dir = None`.
5. Non-string `path` (malformed model JSON; annotate_liveness already passes it through) → no new keys;
   the client falls back to `f.path`.

`dir` = `os.path.dirname(rel)` for local paths (so `""` for a file directly in cwd, `~/.claude/plans` for
outside ones). `ext` = `os.path.splitext(os.path.basename(rel))[1][1:].lower()` (`.env`, `Makefile` → `""`).

### Server change — `aitracker/util.py` (single seam, all providers inherit)

```python
def display_path(path, cwd=None, home=None):
    """Narration-style display fields for one `files`-shape path: {rel, dir, ext}.
    Collapses only the session-cwd prefix (-> relative) or $HOME (-> ~); never truncates
    the tail. Pure, no I/O (no stat, no network)."""
```
- Reuses `_local_path(path, cwd)` for anchoring (same root decision as liveness — not a second one).
- `home` defaults to `os.path.expanduser("~")` (injectable for tests); `cwd` and `home` are
  `os.path.normpath`'d; prefix tests use `+ os.sep` so `/a/bc` is not "under" `/a/b`.
- In `annotate_liveness` (`util.py:443-483`): after the merge loop, for each surviving entry whose `path`
  is a `str`, `entry.update(display_path(entry["path"], cwd))`. Done post-merge so a `./x` + absolute `x`
  duplicate pair gets one `rel`. Cost: pure string ops per unique path on the ~2 s poll — negligible.
- Docstring of `annotate_liveness` gains one sentence: it also attaches the display fields.

No change to `registry.py` (the call already passes `meta.cwd`), to any provider, or to `counts`.

### Client change — `aitracker/web/ext_cr_detail.js`

New pure helpers (next to `renderFiles`, ~line 2960), exported on `_internal` (`:3922`):

```js
// mode: "folder" (default) | "type" | "who". Returns [{key, label, files:[...]}],
// groups ordered by first appearance in `files` (already newest-first from the server),
// rows keep that order inside a group. No re-derivation of paths: reads f.rel/f.dir/f.ext only.
function groupFiles(files, mode) { ... }
function filesHtml(files, mode) { ... }   // the whole panel body string, pure, testable in node
```
Group keys / labels:
- `folder`: key `f.dir`; label `"./"` for `""` (project root), `"links & other"` for `null`/missing, else
  the `dir` string itself (`reports/PROJ-4874`, `~/.claude/plans`). Row text = `f.rel` minus the
  `dir + "/"` prefix (i.e. the file name, or `name` for root) — see Decision 2.
- `type`: key `f.ext`; label `ext.toUpperCase()` or `"no extension"`. Row text = full `f.rel`.
- `who`: key `f.agent ? "agent" : "main"`; labels `"main session"` / `"background agents"`. Row text = full `f.rel`.
- Header: reuse `.crd-link-group` markup exactly: `<div class="crd-link-group crd-files-group"><span>LABEL</span><span>N</span></div>`.

`renderFiles` becomes:
```js
var mode = ui.filesGroup || readFilesGroup();   // localStorage "cr.filesGroup", default "folder"
setPanelBody(wrap, filesGroupBar(mode) + filesHtml(files, mode) + footnote);
```
- Row markup unchanged except the visible text: `<span class="crd-file-path mono" title="ABS">REL</span>`
  where ABS = `esc(f.path)`, REL = `esc(rowText || f.path)`. `data-act="file-row" data-path="esc(f.path)"`
  is untouched → click-for-diff still sends the absolute path. Dead-row dimming, `+N/−N`, AGENT and `md`
  tags unchanged. (The `md` tag becomes redundant in `type` mode — leave it; one less branch.)
- Group toggle bar: three small buttons in the panel BODY (not the header — the header is the
  `toggle-panel` click target, `ext_cr_detail.js:1312`): `<div class="crd-files-groupbar">group by
  <button data-act="files-group" data-mode="folder" class="is-active">folder</button>…type…who</div>`,
  same `is-active` convention as the timeline filter chips (`:1665-1672`).
- New `case "files-group":` in the delegated click switch (next to `case "file-row":` `:2048`): set
  `ui.filesGroup`, `localStorage.setItem("cr.filesGroup", mode)` in try/catch (same as `:287`), re-render
  with `ui.lastSession`.
- `mergeTimeline` `:792`: `target: f.rel || f.path` (one token; the timeline's file tool rows then read
  like the narration too). `reads[]` stays absolute — out of scope (would need the same annotation on
  `d["reads"]` in `registry.py`; flag as a follow-up, not done here).

CSS — `aitracker/web/ext_cr_detail.css` near `:1257`:
- `.cr .crd-files-groupbar` (flex, gap 6px, 10.5px, muted, margin-bottom 6px; buttons styled like the
  timeline chips — copy that selector list rather than inventing a look).
- Rows inside a folder group: `.cr .crd-files-group + .crd-file-row` nothing new needed; keep
  `.crd-file-path` ellipsis (now it ellipsises a short relative path, rarely triggered).
- Phone/tablet blocks (`:2212` area already lists `.crd-file-row`): no host gating, nothing hidden; the
  groupbar wraps on narrow widths (`flex-wrap: wrap`).

Conventions check: stdlib only, no new deps, no outbound network, no new route, no new JSON state file
(the toggle is a client pref in localStorage, like `cr.cardsFolded` `:298`), not gated by host.

## Links panel — same group-by (user follow-up: "also the links also need the group by as well")

### Where it is today (file:line)

| Piece | Location |
|---|---|
| Link derivation — the ONE shared seam for both dashboards | `aitracker/web/app.js:2033` `deriveLinks(session)` → `window.deriveLinks` (`:2081`); helpers `_dlURL_RE` `:2030`, `_dlHostOf` `:2031`, `_dlIsLocalHost` `:2032` |
| Its inputs | `prs[]` (server, `util.collect_prs`), `files[]` with `created && alive!==false` (local paths, `url = f.path`), plus a regex URL scan of `narrative[]`/`requests[]`/`commands[]` text (`:2059-2073`) |
| Entry shape | `{url, group: "generated"|"worked", verb, agent, count, t}`; returns `{generated, worked, total}` |
| Control-room renderer | `aitracker/web/ext_cr_detail.js:2895` `renderLinks(wrap, session)` — row text `esc(e.url)` (full URL / full absolute path) |
| Classic renderer | `app.js:2089` `renderLinksPanel(d)` (`.linkgrp` headers) — out of scope, keeps working (new fields are additive) |
| Existing tests touching it | `tests/test_links_liveness.py:551` (node, `deriveLinks` skips dead files), `tests/test_classic_markdown_and_links.py`, `tests/test_cr_logic.py` |

**Grouping today:** one fixed split, `GENERATED HERE` (PRs created, files written, localhost endpoints) vs
`WORKED ON` (cited/fetched URLs), drawn with `.crd-link-group` headers (`ext_cr_detail.js:2905-2911`,
CSS `ext_cr_detail.css:1154-1165`) — the header style the Files panel now reuses.

**Where link policy lives:** unlike `files`, links are NOT a server field — `deriveLinks` is a client-side
derivation over text the server ships (its own comment, `app.js:2022-2028`, flags the missing server
`session.links[]` as known debt). Moving link derivation server-side is a bigger, separate change. So the
link classification lands **inside `deriveLinks`** — the one existing seam both dashboards call — not in
either renderer. That keeps "one implementation" without pretending this change fixes the older debt.

### Data shape (additive keys on each `deriveLinks` entry, computed once in `add()`)

```
{url, group, verb, agent, count, t,             # existing
 kind:  "pr" | "jira" | "confluence" | "slack" | "github" | "local" | "file" | "web",
 host:  "github.com" | "example-org.atlassian.net" | "localhost:8790" | "" (local file),
 label: "github.com/o/r/pull/12" | "reports/PROJ-4874/p.md" | "localhost:8790/api/x"}
```
- `kind` (new `_dlKind(url)` next to `_dlHostOf`, `app.js:2031`): PR = came from `prs[]` or matches the
  existing `/(pull|pull-requests|merge_requests)\/\d+/`; `atlassian.net/browse/` or `/jira/` → jira;
  `atlassian.net/wiki` or `confluence` → confluence; host ends `slack.com` → slack; `github.com` (non-PR) →
  github; `_dlIsLocalHost` → local; not `http(s)` → file; else web. Only fields the data actually carries —
  the URL itself and which source array it came from.
- `host` = `_dlHostOf(url)` (already exists), `""` for file entries.
- `label` = the narration-style display, same "collapse the prefix, never the tail" rule as `rel`:
  http(s) → drop `https://`/`http://` and a leading `www.`, drop a trailing `/`, keep host + full path +
  query; file entries → `f.rel || f.path` (passed through `add()` from the `files` loop, so links reuse the
  server's display path — no second relativizer).
- `add(url, group, verb, agent, t, label)` gains the optional `label` arg; dedupe key stays `url`.

### Shared group-by (one helper, one toggle, one header — used by Files AND Links)

Replace the files-only helpers in the Client section above with a panel-agnostic pair in
`ext_cr_detail.js` (exported on `_internal`):
```js
// rows: array already in display order; keyOf(row) -> group key; labelOf(key) -> header text.
// Returns [{key, label, rows}] in first-appearance order.
function groupRows(rows, keyOf, labelOf) { ... }
function groupedHtml(groups, rowHtml) { ... }     // header = the existing .crd-link-group markup
function groupBarHtml(panel, modes, active) { ... }  // data-act="group-by" data-panel=panel data-mode=m
var GROUP_MODES = {
  files: { folder: ..., type: ..., who: ... },          // keyOf/labelOf per mode (as specified above)
  links: { source: ..., kind: ..., host: ..., who: ... }
};
```
- Files: `filesHtml(files, mode)` = `groupedHtml(groupRows(files, M.keyOf, M.labelOf), fileRowHtml)`.
- Links: new `linksHtml(links, mode)` over `links.generated.concat(links.worked)`; modes
  `source` (today's GENERATED HERE / WORKED ON — same labels, same order), `kind` (PRS, JIRA, CONFLUENCE,
  SLACK, GITHUB, LOCAL FILES, LOCALHOST, WEB), `host` (`github.com`, …, `local files`), `who`
  (`main session` / `background agents`). Row: `<a href=url title=url class="crd-link-url mono">label</a>`
  + agent tag + verb (unchanged otherwise). The existing footnote stays in `source` mode.
- ONE click case: rename the planned `files-group` case to `case "group-by":` reading `data-panel` →
  `ui.groupBy[panel] = mode`, `localStorage["cr.groupBy." + panel]`, re-render from `ui.lastSession`.
  Allow-list `panel` ∈ {files, links} and `mode` ∈ `GROUP_MODES[panel]` (unknown → the default).
- CSS: rename the planned `.crd-files-groupbar` to a shared `.crd-groupbar`; no other new CSS (headers are
  `.crd-link-group` for both panels).

### Links tests (each red on revert)

- `tests/test_cr_files_grouping.py` (rename to `tests/test_cr_group_by.py`, one file for both panels):
  - `window.deriveLinks` over a session with `prs:[{url:"https://github.com/o/r/pull/12",created:true}]`,
    a created file `{path:"/w/p/reports/a.md", rel:"reports/a.md", alive:true}`, narration citing
    `https://example-org.atlassian.net/browse/PROJ-1`, `https://x.slack.com/archives/C1/p2`,
    `http://localhost:8790/api/session` → kinds `pr, file, jira, slack, local`; labels
    `github.com/o/r/pull/12`, `reports/a.md`, `example-org.atlassian.net/browse/PROJ-1`, …
  - `linksHtml(links,"kind")` → headers in first-appearance order; each `<a>` has `href` and `title` =
    full URL and visible text = label (no `https://`). `linksHtml(links,"source")` reproduces today's two
    headers `GENERATED HERE` / `WORKED ON` (regression guard for the current default view).
  - Shared-seam guard: `filesHtml` and `linksHtml` both emit headers via `groupedHtml` — assert both
    outputs contain `crd-link-group` and that `_internal.groupRows` is the function both modes use (call
    it directly with a links `keyOf` and a files `keyOf`).
  - RED proof: drop `kind/label` from `add()` → deriveLinks asserts fail; revert `renderLinks` → `linksHtml`
    missing → fail.
- Existing `tests/test_links_liveness.py:551` and `tests/test_classic_markdown_and_links.py` must stay
  green unchanged (shape is additive; `generated`/`worked`/`total` untouched).

### Links risk + fallback

`kind` rules are URL heuristics (an on-prem Jira or a self-hosted Confluence host would land in `web`).
Fallback: `web` is a correct, honest bucket and the row still opens; add a host pattern later if it bites.
Do not attempt to read titles or fetch anything (no outbound network, conventions rule 6).

## Step 3 — Sequencing (each step leaves `make check` green)

1. **Server first** — `util.display_path` + the `annotate_liveness` hook + its unit tests. Purely
   additive keys; the old client ignores them. Ships value to the API on its own.
2. **Client helpers** — `groupFiles` / `filesHtml` + `_internal` export + node test.
3. **Wire** — `renderFiles` swap, groupbar, `files-group` click case, localStorage pref, `mergeTimeline`
   `f.rel || f.path`, CSS. (Superseded by the shared names in the Links section: `groupRows`/`groupedHtml`/
   `groupBarHtml`, `case "group-by"`, `.crd-groupbar`.)
3b. **Links** — `deriveLinks` gains `kind/host/label` (`app.js`), then `linksHtml` + `renderLinks` swap on
   the shared helpers. Lands after step 3 so the shared helper exists first.
4. Restart (`make serve`) — this is a **web/** + server change, so the baked page needs a restart; the
   new JSON keys also need the server restart.

## Step 4 — Tests (each proved RED by reverting its fix)

New file `tests/test_files_display.py`:

- `TestDisplayPath` (pure, `home=` injected):
  - `/w/proj/reports/a/p.md`, cwd `/w/proj` → `rel "reports/a/p.md"`, `dir "reports/a"`, `ext "md"`.
  - file at cwd root → `dir ""`.
  - sibling-prefix trap: `/w/proj2/x.py` with cwd `/w/proj` → NOT relativized.
  - outside cwd under home `/h/.claude/plans/x.md`, home `/h` → `rel "~/.claude/plans/x.md"`, `dir "~/.claude/plans"`.
  - outside home `/tmp/x.py` → `rel "/tmp/x.py"` (absolute kept in full — "don't shorten too much").
  - relative input `sub/./a.py` with cwd → `rel "sub/a.py"`; relative with no cwd → `rel` literal, `dir None`.
  - `https://github.com/o/r/pull/1` → `rel` == url, `dir None`.
  - `.env` / `Makefile` → `ext ""`; `X.PY` → `"py"`.
  - the tail is never truncated: a 12-segment path under cwd returns all 12 segments.
- `TestAnnotateCarriesDisplay`: `annotate_liveness([{path:"/w/proj/a.py"},{path:"a.py"}], "/w/proj")`
  → one merged entry with `rel "a.py"`; a non-string path entry survives with no `rel` key and no raise.
  RED proof: delete the `entry.update(display_path(...))` line → these fail.

Through-the-seam (both providers):
- **Claude** — add to `tests/test_links_liveness.py` next to
  `test_relative_file_path_anchored_to_session_cwd_through_the_full_seam` (`:436`), reusing its
  `_write_session` fixture: an absolute file under `self.workdir` and a relative `sub/real.py` →
  `registry.parse_any(...)["files"]` rows carry `rel "sub/real.py"` and the absolute one carries its
  cwd-relative `rel`.
- **Auggie** — in `tests/test_auggie_drilldown.py` `test_session_route_carries_the_three_capabilities`
  (`:469`), over the real HTTP route: the `rel/app.py` entry has `rel == "rel/app.py"`, `/abs/new.py` has
  `rel == "/abs/new.py"` (outside cwd and home). RED proof: same revert.

Client (node harness, copy the `_JS_PREAMBLE`/`_run_node` pattern from `tests/test_links_liveness.py:480-560`),
new file `tests/test_cr_files_grouping.py`, `@skipUnless(node)`:
- `groupFiles(files,"folder")` on `[{rel:"reports/a/p.md",dir:"reports/a"},{rel:"x.py",dir:""},
  {rel:"reports/a/q.md",dir:"reports/a"},{rel:"~/.claude/z.md",dir:"~/.claude"}]` → groups
  `["reports/a" (2), "./" (1), "~/.claude" (1)]` in first-appearance order.
- `"type"` → `MD`(3), `PY`(1); `"who"` → main/agent split.
- `filesHtml(files,"folder")`: contains `data-path="/w/proj/reports/a/p.md"` (absolute, click-for-diff
  intact), visible text `p.md` under header `reports/a`, and `title="/w/proj/reports/a/p.md"`; does NOT
  contain the absolute path as row text. Entry with no `rel` (legacy) renders `f.path`.
- RED proof: revert `renderFiles` to the old map → `filesHtml`/`groupFiles` absent → test fails.

Gate: `unset TRACKER_AUTH OR_KEY_CMD; make check` → `selfcheck ok` (the self-check discovers `tests/`,
`cli.py:28`). Per memory, the full gate can OOM/flake on term_vt — run the three touched modules
individually first, then the full gate under low load.

Live proof after `make serve`: `curl /api/session?id=<claude sid>` and `?id=auggie:<id>` → every
`files[]` has `rel`/`dir`/`ext`; `curl /` | grep `crd-files-groupbar` and `files-group`.

## Risky spot + fallback

**Risk:** the session cwd is the *primary* checkout while the edits went to `.claude/worktrees/<name>/…`
or to a sibling repo — `rel` then starts with `.claude/worktrees/<name>/` (fine, still readable, groups
naturally per worktree) or falls to the `~/Documents/Projects/…` form (long, but complete and grouped).
Also macOS symlinked roots (`/private/tmp` vs `/tmp`, `/var` vs `/private/var`): `normpath` does not
resolve symlinks, so a path recorded under `/private/var/...` with cwd `/var/...` would not relativize.
**Fallback:** that only costs shortening, never correctness — the row shows the `~`/absolute form and the
diff still opens. Do NOT add `realpath` (a stat per path on every poll, and it can change `path` identity
used by `/api/diff`). If it bites in practice, a later change can compare `realpath` of cwd once per call.

Second risk: localStorage unavailable (private mode) → try/catch, default `folder`.

## Decisions for the user

1. **Group toggle vs one fixed grouping.** Plan ships a 3-way `group by: folder · type · who` toggle
   (default folder, remembered in localStorage) because you asked for type AND location AND "other
   relevant pieces". Cheaper alternative: folder-only headers, no toggle (type is already visible via the
   `md`/extension in the name, agent via the AGENT tag) — saves ~25 lines of JS + CSS.
2. **Row text inside a folder group.** Plan shows only the part after the group's folder (`p.md` under
   header `reports/PROJ-4874`), with the full narration-style path in type/who modes and the absolute path
   in the tooltip. Alternative: always show the full cwd-relative path (`reports/PROJ-4874/p.md`) even under
   its folder header — redundant but identical to the narration text in every mode.
3. **Links default grouping.** Plan keeps today's `source` view (GENERATED HERE / WORKED ON) as the Links
   default, with `kind · host · who` on the toggle, so nothing moves until you click. Alternative: default
   Links to `kind` (PRs / Jira / Confluence / Slack / GitHub / local files / localhost / web), which is
   probably the more useful first view but changes what you see today.

## Files touched

- `aitracker/util.py` — `display_path()` (new), `annotate_liveness()` hook + docstring line.
- `aitracker/web/ext_cr_detail.js` — `groupFiles`, `filesHtml`, `renderFiles`, `files-group` click case,
  `mergeTimeline` target, `_internal` export.
- `aitracker/web/ext_cr_detail.css` — shared `.crd-groupbar` (+ buttons), wrap on narrow.
- `aitracker/web/app.js` — `deriveLinks` `add()` gains `kind/host/label`; new `_dlKind`; files loop passes
  `f.rel` as label. (`renderLinksPanel`, classic, untouched.)
- `aitracker/web/ext_cr_detail.js` (links) — `renderLinks` → `linksHtml` on the shared `groupRows`/
  `groupedHtml`/`groupBarHtml`; one `case "group-by"` serving both panels.
- `tests/test_files_display.py` (new), `tests/test_cr_group_by.py` (new; files + links grouping, shared seam),
  `tests/test_links_liveness.py` (+1 seam test), `tests/test_auggie_drilldown.py` (+asserts).
- Not touched: providers (`claude.py`, `auggie.py`, `augment_ext.py`), `registry.py`, `app.js` (classic),
  `dist/tracker.py`.

## User decisions (2026-12-16)

1. Grouping: switchable "group by" bar on BOTH panels (files: folder / type / who; links: source / kind / host / who), choice remembered in localStorage.
2. Files row: under a folder header show just the file name. User said "have a copy path button instead of hovering": each file row gets a small copy-path button that copies the FULL ABSOLUTE path to the clipboard (navigator.clipboard.writeText, with a brief "copied" feedback); do NOT rely on a hover title for the full path. The copy button must not trigger the row's click-for-diff (stopPropagation). Give links the same copy button (copies the full URL) for consistency.
3. Links default grouping: by kind.
