---
name: bob-gap
description: Close a capability GAP in bob (stdlib `http.server` backend + embedded vanilla-JS SPA) with ONE change at the SHARED SEAM so every path inherits it — never two forked implementations. The paths — the SESSION-LIST shape and SESSION-DETAIL dict produced by BOTH the Claude and Auggie producers (merged in `/api/list`, dispatched by `/api/session`); the SERVER→CLIENT contract (parse/endpoint AND `render()`/`renderSide()`); background AGENTS vs background SHELLS; LOCALHOST vs REMOTE (tunnel/phone/tablet) — a control that records user data must work from a remote host, never gated to localhost. MANDATORY — an eval (self-check / `tests/test_selfcheck.py`) AND unit tests in `tests/` for its paths + edge cases (both providers when it spans them), `make check` green; then RESTART and curl the endpoint to prove it end-to-end (the page is baked at startup). For ADDING or uplifting a capability in THIS repo — not a 🚩-flagged defect (that's /fix-flags). Worktree → `/branch-sync` → `/bob-push`. UI-touching changes follow the UI contract — module placement + manifest, semantic tokens only, `UI.*` primitives, both views/modes/palettes, render-smoke proof. Keeps Setup and Help in step.
---

# Close a Capability Gap in Bob — universally, across every path

You add (or uplift) a **capability** in **bob itself** — `bob.py`, a single zero-dependency
Python file: a stdlib `http.server` backend that parses Claude Code / Auggie session logs, plus an
embedded vanilla-JS SPA (the `PAGE` string). A *gap* is a missing capability, not a broken behavior — so
this is a small **feature**, not a bug fix.

> Not `/fix-flags` (that resolves an issue the user raised with the 🚩 button in the app — a specific
> defect, minimal diff). Here you build a capability and make **every path** expose it. No PR gate, no
> Jira. Work in a worktree; when verified, commit, `/branch-sync`, and push the branch to `personal` (Steps 0 and 5), then fast-forward `personal/main` via `/bob-push`.

**Close the gap at the SHARED SEAM — once — so every path inherits it.** Bob runs Claude and
Auggie sessions through parallel producers that emit the **same shapes**, and the browser renders those
shapes. A capability belongs on the shared shape (or the shared renderer), never duplicated per source or
split between server and client that then drift. The shared fix is almost always the *smaller* diff
**and** the only one that can't reopen on the path you forgot. Two parallel implementations *are* the
next gap.

## The paths (know them cold — the gap lives in the asymmetry)

- **Session list** — `/api/list` returns `list_sessions()` (Claude, top-N by mtime) **+** `list_auggie()`
  (Auggie conversations), merged and sorted. Every entry is the **same dict**:
  `{id, project, cwd, title, prompt, source, mtime}` (`source` ∈ `claude-desktop|cli|claude-vscode|auggie`;
  Auggie ids are prefixed `auggie:`). A per-session capability (a badge, the live filter, search ranking,
  rename) must work for **both producers** — land it on the shared dict, or on `renderSide()` which
  consumes it.
- **Session detail** — `/api/session?id=` dispatches to `parse_session(path)` (Claude) or
  `parse_auggie(uuid)` when the id starts `auggie:`. **Both return the same result dict** — keys:
  `meta, todos, files, reads, commands, commits, tests, requests, agents, agents_bg, shells, narrative,
  message, tokens, counts, overview, note, mtime, now`. A detail capability lands on that shape and is
  filled by **both** parsers (Auggie fills what it can — it has todos + meta only; Claude fills all).
  `render(d)` in `PAGE` consumes the shape.
- **Server → client** — the backend emits JSON; the SPA (`render`, `renderSide`, the modals) draws it.
  A capability spans **both** — add the field/endpoint server-side **and** render it. Never re-derive
  server policy in JS, never hardcode data the server should own.
- **Agents vs shells** — `agents_bg` (workflow/Task sub-agents under `<session-id>/**/agent-*.jsonl`) and
  `shells` (background bash) are **parallel** panels (`#bgpanel`/`#shpanel`, same `.bggrid`,
  live-first + "Show N finished" + completion toasts). A capability touching one almost always touches
  both — do them together.
- **Localhost vs remote (desktop/mobile/tablet)** — the SPA ships a phone block (`max-width:600px`) + a
  tablet master-detail block (`min-width:601px`/`max-width:900px`), with Sessions as a slide-in drawer on
  phones, and is reachable from a phone/tablet over a Cloudflare tunnel / Tailscale / LAN. **No control is
  gated by host** — do **not** add host/`location.hostname` gating (an old `.remote`-class that hid controls
  off-localhost was removed). The reasoning that once justified it ("🚩 flagging runs the AI locally, so
  it's pointless from a phone") was backwards: **anything the user merely records lands in the server's own
  JSON and is acted on locally later**, so it's exactly what you reach for on a phone. 🚩 flags queue to
  `flags.json` (where `/fix-flags` reads them on this machine); rename → `titles.json`; 📌 pin →
  `pins.json`; 📝 notes → `notes.json`. All of it must work from a *remote* host. Treat "is this
  local-only?" as **almost always no** for a user-data capability — the only genuinely local action is one
  that reaches out from the browser's own machine, which Bob has none of. A capability with a
  button/input isn't done until it works in **all three** viewports — desktop, tablet, phone — served to a
  *remote* host, not just on localhost desktop. Verify by resizing to a mobile/tablet viewport, and (for a
  new control) grep the served page: no rule may hide it by host. (Two bugs this rule has already caught:
  📝-note entry hidden on mobile because it reused the hidden `.addflag` class; and 🚩 flagging itself
  hidden on the tunnel/phone by `.remote .addflag` — the whole flag-while-away workflow, gone. Both were
  the *same* mistake: gating recorded user-data on host.)

## Step 0 — Start in a worktree (mandatory)
**Never implement in, commit in, or `git add -A` the primary checkout.** This repo is worked by multiple
concurrent sessions sharing one checkout, so it may hold another session's WIP. Before touching a file:
`git fetch personal`, then cut a worktree on its own branch from the freshest base (no `origin` remote,
only `personal`): `git worktree add -b <branch> .claude/worktrees/<name> personal/main` (or EnterWorktree,
then reset onto `personal/main`). Do **all** edits and `make check` there. Ship via `/bob-push`, which
commits in the worktree, runs `/branch-sync`, and pushes. Step 5 covers the sync and push. Mirrors another local tool's `smasher-gap`
Worktree-discipline thesis.

**Branch from the latest default branch, sync before every push.** Cut the worktree's branch from the latest `main` (this repo's default; remote `personal`, no `origin`) — never implement on `main` or in the primary checkout. **Run the `branch-sync` skill (`/branch-sync`) in that worktree right before every push** (including the push `/bob-push` makes), so the branch carries the latest `main` and `make check` ran on it.

## Step 1 — Frame the gap (name the capability + find the asymmetry)
Before touching code, state in plain terms:
1. **The capability, in one line** — what the app should now do, over *all* in-scope sessions/panels
   (not one source, one session, one panel). Quote the source: the user's ask.
2. **The asymmetry** — does it exist for **Claude** sessions but not **Auggie**? On the **server** but not
   the **client** (or vice-versa)? For **agents** but not **shells**? On **localhost** but not a
   **remote** host — **desktop** but not **mobile/tablet** (unusable in the phone/tablet layout, or a
   control mistakenly gated to localhost)? Name which side has it and which lacks it. If it exists nowhere,
   you're adding it to the shared shape/renderer and lighting up all.
3. **The consumers it must reach** — the concrete server hook (a key on the session/result dict, a new
   `/api/*` route) **and** the concrete client hook (`renderSide` for list, `render` for detail, a
   modal). Write both down now; Step 3 wires both, Step 4 proves both.

## Step 2 — Build the capability ONCE, at the shared seam
Implement on the point every path already flows through, so all inherit it. Stdlib-only Python + vanilla
JS — **no new dependencies**, no build step, no framework. Keep it one file.
- **Pick the lowest shared seam that covers the capability:**
  - a per-session attribute (title, source, a flag, ranking input) → the dict built by **both**
    `list_sessions()` and `list_auggie()`; render in `renderSide()`. Confirm the JSONL/Auggie field
    against **real data before coding** — the #1 cause of bad fixes here (titles live in
    `aiTitle`/`customTitle`; background work lives under the `<session-id>/` subdir; Auggie sub-tasks are
    UUID refs; boilerplate — skill/tool lists, system-reminders — must be excluded from search).
  - a per-session-detail attribute (a new panel, a count, a summary line) → the **result dict** filled by
    **both** `parse_session()` and `parse_auggie()` (Auggie degrades gracefully — empty lists, a `note`);
    render in `render(d)`.
  - liveness / "is it active" → the single `LIVE_WINDOW` constant (server) and `LIVE` const (client) —
    one number, don't reintroduce a second threshold.
  - a new data view of a file/command/agent/shell → a focused `/api/*` route + a modal; reuse `mdBlock`
    (markdown) / `renderDiff` / the existing modal shell rather than a parallel one.
  - user-owned overrides (rename, flags, pins, notes) → the on-disk JSON (`titles.json`/`flags.json`/
    `pins.json`/`notes.json`) via the `_load_json`/`_save_json` helpers — these are **read live** (no
    restart) and, being recorded data, must **never** be gated to localhost (see the localhost-vs-remote path).
- **The anti-pattern that reopens the gap:** filling the field only in `parse_session` (Claude) and
  forgetting `parse_auggie`; or rendering it in `render` but never emitting it server-side; or adding a
  threshold/label in JS that duplicates a server value; or hiding a recorded-data control by host. If
  you're writing the feature twice, you found the seam you should have used once. Collapse to it.
- **Broader, not speculative.** Generalize to the seam the capability needs — nothing wider. No new
  endpoint/config/abstraction for a path the gap never touches; the universal fix is the *smaller* diff.
- **Preserve the guarantees:** read-only w.r.t. session logs, no outbound network, no new dependency,
  writable state stays in the app's own JSON files, and the server keeps tolerating client disconnects
  (the `BrokenPipeError` guards).

## Step 3 — Wire EVERY consumer (a capability only one path can reach is half-built)
- **List capability:** emitted by both `list_sessions()` **and** `list_auggie()`, and drawn in
  `renderSide()` (and respected by search/live-filter if relevant).
- **Detail capability:** filled by both `parse_session()` **and** `parse_auggie()`, and drawn in
  `render(d)` — verify the Auggie branch degrades cleanly (no `undefined`, no JS throw on empty lists).
- **Agents/shells capability:** apply to **both** panels.
- **Localhost & remote:** a control the user records (a button/input feeding the app's own JSON) works on
  localhost desktop **and** from a remote host on phone/tablet — no host gating, usable in every viewport.
- **Server ↔ client:** the JSON key the server adds is the key the client reads — same name, no
  re-derivation.

## UI contract — every change that touches `bob/web/**` (mandatory)

The page is three modules — **Shared** (`tokens.css`, `ui.*`, `shared.*`, the shared `ext_*` widgets),
**Control Room** (`ext_cr*`, insights, lineage) and **Classic** (`app.*`, `ext_launch`, `ext_run`, the
classic terminal chrome). `tests/test_ui_modules.py` holds the manifest and the ratchets; this contract is
part of "done" for every UI change.

- **Place it in exactly one module.** It goes to **Shared** when both views render it from one
  implementation, one view calls the other's builder, the same concept is styled twice (chip vs pip,
  `.modal` vs `cr-dialog-*`, `toast()` vs `cr-toast`), or it is a design-system fact (colour, space, radius,
  type, layer, focus ring, icon). Otherwise it stays in the one view that renders it, built from Shared.
  Views depend on Shared and **never on each other**: no calling, reading, binding or toggling the other
  view's code or `index.html` region. Cross-view navigation goes through `UI.nav.open(...)` / `UI.view`
  (`ui:navigate`), never a `CR.*` or classic global. **Every new `web/*` file — and every new top-level
  `index.html` region — is added to `MANIFEST` / `REGION_MAP` in `tests/test_ui_modules.py` in the same
  change.**
- **Semantic tokens only.** Colours, radius, z-index, motion and shadows come from `tokens.css`. No
  hex/`rgb()`/`hsl()`/named colour, no `var(--x, #hex)` fallback, no `z-index` literal, and no colour
  declared on a `[data-view]`/`[data-region]` selector. A new token gets a light **and** dark value in `tokens.css`; it must pass the contrast floors in **both
  palettes** (`tracker` and `classic` — `ContrastTests`), resolve identically across the two views per mode
  (`PaletteParityTest`), and put no colour on a `[data-view]`/`[data-region]` selector (`test_no_view_scoped_colour`).
- **Build with `UI.*` primitives** — `UI.button`, `UI.chip`, `UI.seg`, `UI.card`, `UI.modals`, `UI.toast`,
  `UI.tooltip`, `UI.icon`, … — never a hand-built equivalent. Variation is a variant-map key
  (`data-kind`/`data-state`/`data-size`/`data-density`), not a new class. Respect `hidden` (the global
  `ui-*[hidden]` rule must keep winning); icon-only controls carry an accessible name (`aria-label`, no
  `title=`); every interactive element uses the one shared focus ring; dialogs go through `UI.modals` (one
  Escape router), never a new Escape listener; hover help is `UI.tooltip`.
- **Prove it in both views, both modes, both palettes, and both providers** (Claude + Auggie) where the
  capability spans them. Rendering reads semantic tokens; never branch on the theme in JS.
- **Tests ship with it.** Baselines move **down only** — a new file, colour literal, fallback, z-index
  literal or cross-view read may not raise one. When the change adds or alters a rendered panel, add a
  `tests/test_render_smoke.py` fixture/assertion: the render path executes, the panel is non-empty, no
  console error is captured, and no internal label leaks into visible text. **Prove each new test red** —
  revert the fix or inject the fault — before trusting it.
- **Pre-commit UI gate — BEFORE you commit any new or changed UI surface, do both.** (a) Run
  `tests/test_ui_control_classes.py`: every class a control hands the shared `termSplit` (`primaryCls`
  /`caretCls`) must be defined in `web/*.css`, and no surface may invent a control class. A split button's
  look comes only from the caller's class, so an invented name (`cr-plans-resume-btn`, 2026-12) renders a
  native, unthemed `<button>` and still slips past the `UI.*`-construction assertions. (b) Start a server,
  open the surface, and **screenshot it in both palettes (light + dark)**; compare each interactive control
  (button, split + its menu, chip, select/date, focus ring) against an existing primitive-built control —
  the session-detail Resume is the reference for a split. A control you never looked at is not done.
- **Layout — every surface scrolls to its last item, and long text is contained.** (a) Every page, view,
  panel and dialog scrolls to its last item: nothing is clipped by a parent's `overflow:hidden` or by an
  unbounded height. Long content scrolls inside a bounded region (the flex/grid child gets `min-height:0`
  + `overflow:auto`), and side columns scroll independently or stick. Check desktop and the
  ≤900px/≤600px breakpoints. (b) Long code, commands or config text never appears as loose text: it goes
  in a labelled, collapsed disclosure (`<details>`/`<summary>`) with a one-line plain explanation, a
  contained code box that scrolls inside its card (`min-width:0` + `overflow-x:auto`), and a Copy control
  that does not overlap the code. Any follow-up instruction is a separate step. A shared block — e.g. a
  Config block mounted in Setup and Help — is fixed **once**, so both surfaces inherit the fix.

## Setup and Help stays in step — every user-facing change (mandatory)

Any change to user-facing functionality or behaviour updates Setup and Help in the **same change**:

- **`bob/help_content.py`** — topics, guides and their steps, hints, `ACTIONS`, `AGENT_PROMPTS`,
  `REFERENCE` shortcuts and capabilities, and the Config anchors that **Go do it** / **Show me** use.
- **`bob/help_state.py` checks** — whenever a setup state changes.
- **The drift tests** — `tests/test_help_content.py`, `tests/test_help_state.py`,
  `tests/test_help_screen_exec.py` — which go red when a view, Config section, editable key, shortcut,
  health check, action or anchor has no help.

Help text is **built-in only**: never editable in the app, so there is no override file or route.

## Step 4 — MANDATORY: ship evals AND unit tests, then prove it end-to-end
**Every capability lands with BOTH an eval and unit tests — this is not optional.** A capability without
them is unfinished, no matter how well it runs by hand. Land them in the same change:

1. **Eval (behavioral assertion that fails if the logic breaks).**
   - *Parser / data-shape logic* → an assertion in the built-in self-check
     (`_selfcheck()` / `tests/test_selfcheck.py`), mirroring the fixture style: build a temp JSONL / temp
     `~/.augment` dir, call the parser/lister, assert the shape. Cover **both** the Claude and Auggie paths
     when the capability spans them.
   - *Server / endpoint / UI logic* → an eval in the integration suite (`tests/test_integration.py`) that
     boots the real server (ephemeral port) or builds the page and asserts the observable behavior
     (including, for a user-data control, that the served page does **not** gate it by host).
2. **Unit tests for the distinct paths + edge cases.** One assertion is a floor, not the target — test what
   can regress silently: the happy path **and** the branches (missing/empty input, the off/default state,
   malformed input, the security/auth path, both providers). New route, new config/env, new panel, new
   parser branch → each gets its own test.
3. **`make check` must print `selfcheck ok` with every test green** (`python3 -m bob --selfcheck` +
   the `tests/` suite; `python3 bob.py --selfcheck` in single-file layout). **Never regress it.**
4. **Restart the server** (`make serve`, or kill the `:8790` listener and relaunch) — the page is baked in
   at startup, so a client change won't show otherwise.
5. **Prove it live:** `curl` the relevant endpoint (`/api/list`, `/api/session?id=…`, `/api/search?q=…`)
   and confirm the new field/behavior in the JSON, for **both** a Claude and an Auggie session where the
   capability spans them. For a pure UI change, `curl /` and grep the served page for the new markup/JS.
6. **Report** per path: the capability, the seam it landed on, and the proof — the **new eval + test
   names** plus the curl/browser output.
7. **UI changes:** the **UI contract** above is part of done — module placement + manifest, semantic
   tokens, `UI.*` primitives, both views/modes/palettes, and the render-smoke assertion proved red.
8. **Setup and Help stays in step:** every user-facing change updates the help surfaces and drift tests
   named above in the same change; help text stays built-in only (no editor, override file or route).
9. **Layout checks:** every page/view/panel/dialog scrolls to its last item (bounded region, side columns
   scrolling independently or sticky, desktop + ≤900px/≤600px), and long code/commands/config sit in a
   labelled collapsed disclosure with a contained scrolling code box and a Copy control clear of the code
   — the two layout rules in the UI contract.

## Step 5 — Sync and push (always, the last step)
In the worktree, after Step 4 is green: commit, run the **`/branch-sync`** skill so the branch has the
latest `personal/main` (rebase a solo branch, merge a shared one), re-run `make check` until green, then
`git push personal <branch>` (the feature branch), then fast-forward `personal/main` from it with `git push personal HEAD:main` — that is `/bob-push`'s step 6. No force, no PR.

## Rules
- Confirm the data shape from **real** session files before changing any parser — assumption is the #1
  cause of bad fixes here.
- One stdlib file, no new deps, no build step. Atomic writes for on-disk state. Don't regress
  `--selfcheck`.
- **Evals + unit tests are mandatory, not optional.** Every capability ships with (a) a behavioral eval
  pinning it (self-check for parser/data, integration test for server/UI) **and** (b) unit tests for its
  distinct paths and edge cases — covering both providers when it spans them. `make check` stays 100%
  green. Code without both is incomplete work — do not report a capability as done until they exist and pass.
- **UI-touching changes follow the UI contract** (module placement + manifest, semantic tokens, `UI.*`
  primitives, both views/modes/palettes, render-smoke proof). The ratchets only go down.
- **Layout is part of done.** No surface clips its last item: long content scrolls inside a bounded
  region, side columns scroll independently or stick, at desktop and the ≤900px/≤600px breakpoints. Long
  code/commands/config never sit loose — they go in a labelled collapsed disclosure with a contained
  scrolling code box, a Copy control clear of the code, and any follow-up instruction as its own step;
  shared blocks (Config mounted in Setup and Help) are fixed once so both surfaces inherit it.
- **Setup and Help stays in step.** Any user-facing functionality or behaviour change updates
  `help_content.py`, the `help_state.py` checks when setup state changes, and the help drift tests in the
  same change. Help text is built-in only: never editable in the app, with no override file or route.
- **User-facing text uses the current name — Bob.** Anything a gap adds that a person reads (UI strings,
  Help/Setup text, README, log messages) says "Bob", never the old name. The check is whole-word, any case,
  bare 'tracker' included: `grep -niwE 'tracker|aitracker'` over the changed files; only code identifiers and
  the compatibility literals (`TRACKER_*` env fallback, `# >>> ai-tracker aliases` fence, `.ai-tracker.bak`,
  `TRACKER_LINE_PREFIX`, the `ai-tracker` command alias, the `tracker` palette key) may remain.
- **No host gating for recorded user-data.** Flags/rename/pin/notes (anything landing in the app's JSON)
  must work from a remote host on every viewport — never gate a control by `location.hostname`.
- **Restart to see UI/parse changes.** Only the JSON data files (`flags.json`/`titles.json`/`pins.json`/
  `notes.json`) are read live. Say which kind of change you made so the user knows whether to reload or restart.
- **This file is edited by multiple sessions.** Re-read the region right before editing; never assume it
  matches an earlier read. If a match fails, the file diverged — re-read.
- **Worktree discipline (mandatory).** Every implementation happens in a git worktree on its own branch,
  cut from fresh `personal/main` (`git fetch personal` first — not local HEAD; no `origin` remote here), and
  is validated there (`make check` green). Never move edits into the primary checkout. This is what keeps
  concurrent sessions from clobbering each other. See Steps 0 and 5.
- If the gap needs a product decision (two reasonable behaviors) or data that isn't on disk (e.g. Auggie's
  cloud transcript), **ask** or ship the honest local-only version with a `note`, rather than guessing.
- Always finish with Step 5: commit, `/branch-sync`, push the branch to `personal`, then fast-forward `personal/main` (no force, no PR). Ship via `/bob-push` from the worktree (worktree → commit there → `/branch-sync` → `make check` → push); no PR (see bob-push for why).
