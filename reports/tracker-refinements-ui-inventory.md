# tracker-refinements — UI feature inventory

Read-only investigation, 2026-12-19. Purpose: give the restyle agent a complete map of the UI this
session added, so it can be brought in line with the app's existing Control Room and classic-dashboard
themes.

## 1. Session identity and scope

- Title: `tracker-refinements` (line `{"type":"custom-title","customTitle":"tracker-refinements"}` and
  `{"type":"agent-name","agentName":"tracker-refinements"}`).
- Session id: `9d81a7bb-126c-4bb7-8850-fd7e8d08481e`.
- Transcript: the session JSONL under `~/.claude/projects/`
  (15,016 lines; do not read end to end).
- Active: 2026-12-15T08:10Z to 2026-12-19T16:08Z.
- cwd in transcript: `~/Documents/Projects/AIengg/ai-tracker` (orchestration); actual edits
  were made in worktrees. Primary worktree: `.claude/worktrees/tracker-improvements` (branch
  `tracker-improvements`). Phase/integration worktrees: `ti-A`, `ti-A2`, `ti-B`, `ti-C`, `ti-D`, `ti-INT`,
  `ti-P8` (branch `int-p8`).
- Branch at end: `int-p8` = `c13adbc` = local `main` = `personal/main`. The session shipped via
  `/branch-sync` then `/tracker-push` on 2026-12-19.
- Scope source: `reports/queue-note-and-drop-external-resume-plan.md` (P0-P10, "all 27 items kept"),
  itself derived from an earlier reuse survey of the local orchestration app. Progress/validation evidence:
  `reports/tracker-improvements-progress.md`, `reports/tracker-improvements-validation.md`,
  `reports/tracker-improvements-reconciliation.md`.
- `aitracker/titles.json` has no entry for this session (11 entries, none matching); the title lives only in
  the transcript. `~/.claude/sessions/*.json` has no surviving record for this id (the matching
  `32297.json` is the later coordinator session, not this one).

## 2. Merged status

Everything below is on `main` / `personal/main` at `c13adbc`. Nothing in this inventory is branch-only.

- The 16 commits on `tracker-improvements` after its merge base with `main` are all patch-equivalent to
  commits on `main` (`git cherry main tracker-improvements` marks every one `-`).
- `ti-A`, `ti-INT`, `int-p8`, `perf/search-speed` have no unmerged commits. `ti-B`, `ti-C`, `ti-D` contain
  only pre-integration versions of the same features (same subjects/files as the final `main` commits);
  they are superseded, not extra UI.
- The final integration commits on `main` are dated 2026-12-18/19 (e.g. `c645f50`, `c00d80c`, `de717d3`,
  `d5300b0`, `421f199`).

## 3. View vocabulary used below

- **Classic dashboard** — `aitracker/web/index.html` + `app.js` (session rail/list, detail cards, terminal).
  Theme tokens are the global `:root` / `html.light` set in `app.css`.
- **Control Room (CR)** — the `.tracker-next` / `.cr` mode built by `ext_cr_boot.js`, `ext_cr_board.js`,
  `ext_cr_detail.js`, `ext_cr_term.js`, `ext_cr_dialogs.js`. Theme tokens are scoped in `ext_cr.css`.
- **Config** — the CR Config dialog (`ext_cr_dialogs.js`), sections Interface, Board, Terminal, Agents,
  Usage, Models, Notifications, Server, Tunnel, Data files.
- **Terminal** — `ext_vt.js` (shared by both views) and the CR terminal chrome `ext_cr_term.js`.

## 4. UI features added (all on main)

### 4.1 Control Room shell / navigation

**A. Universal header search + quick-open palette (P4)**
- Files: `aitracker/web/ext_cr_board.js`, `aitracker/web/ext_cr_board.css`.
- JS: `openTopSearch`, `closeTopSearch`, `positionTopSearch`, `renderTopSearch`, `topSearchKey`,
  `bindSearchKey`, `paletteRows`, `runTopSearchAction`, `markTerms`, `commitSessionsSearch`,
  `closeSearchLayers`; mount at `ext_cr_board.js:2452` (`#cr-topsearch-input`, `#cr-topsearch-list`).
- CSS: `.cr-topsearch`, `.cr-topsearch-input`, `.cr-topsearch-icon`, `.cr-topsearch-pop`,
  `.cr-topsearch--float`, `.cr-topsearch-heading`, `.cr-topsearch-view`, `.cr-topsearch-hit`,
  `.cr-topsearch-all`, `.cr-topsearch-empty`, `.cr-topsearch-mark` (`ext_cr_board.css:239-253`).
- Behavior: one server-backed search for the CR header; ⌘K/Ctrl+K opens it; palette rows jump to Board,
  Sessions, Insights, Terminals, Config (`paletteRows`, `ext_cr_board.js:2248`). The old rail search box and
  Sessions-view search box were removed in the same commit.
- Commit: `df1d288` (branch equivalent `bc61eb8`).

**B. Insights destination (P7)**
- Files: `aitracker/web/ext_insights.js`, `aitracker/web/ext_zz_insights.css`, `ext_cr_board.js`,
  `ext_cr_boot.js`, `index.html` (classic entry button `#classicInsights`).
- JS: `window.CR.insights = {mount, load, draw}`; `CR.openInsights()` (`ext_cr_boot.js:902`);
  CR top-bar pill `els.pillInsights` (`ext_cr_board.js:2446`); view slot `#cr-view-insights`
  (`ext_cr_board.js:886`). Classic `#classicInsights` calls `CR.openInsights()` (`ext_cr_boot.js:1270`).
- Panels (`ext_insights.js`): **Spend over time** (`:39`), **Tool distribution** (`:59`),
  **Command failures and timing** (`:67`), **Agent day timeline** (`:77`).
- CSS: `.insights-page`, `.insights-controls`, `.insights-panel`, `.insights-chart`, `.insights-legend`,
  `.insights-swatch`; local series palette `--insight-series-1..8` (`ext_zz_insights.css:2-3`).
- Commits: `c645f50`; readiness/empty-state fix in `421f199`.

**C. Setup-health banner (P9)**
- Files: `aitracker/web/ext_health.js`, `app.css` (`.setup-health*`), `ext_cr_boot.js` (config-section
  opener), `health.py`, `server.py`.
- JS: `mount`, `poll`, `start`, `window.updateSetupHealth`; mounts after classic `main > .hd` and CR
  `.cr-topbar`; Fix buttons call `CR.openConfigSection(item.fix.target)`.
- CSS: `.setup-health`, `.setup-health-neutral` (`app.css:730-734`).
- Commit: `d5300b0`.

**D. Restart / after-sleep recovery banner (P9)**
- Files: `index.html` (`#recovery-banner`, `#recovery-message`, `#recovery-reload`), `app.js`,
  `ext_cr_boot.js`, `ext_vt.js`, `ext_zz_recovery.css`, `config.py`, `page.py`, `server.py`.
- JS: `recoveryBanner`, `listFailed`, `listRecovered`, `recoverAfterPause`, `sideTick`,
  `applyListHeaders`, `initialPageHash` (`app.js:1642-1667` and nearby).
- CSS: `.recovery-banner` (`ext_zz_recovery.css:2`).
- Commit: `ca9b141`.

**E. Unread session completions (P9)**
- Files: `app.js`, `app.css`, `ext_cr_board.js`, `ext_cr_boot.js`, `ext_cr_term.js`, `ext_vt.js`,
  `store.py` (`seen.json`), `registry.py`, `server.py`.
- JS: `scheduleSeen`, `markSessionUnread` (`app.js:1755`, `:1766`); CR rail/board/Sessions render
  `.unread-mark` and Mark-unread buttons (`.cr-rail-rename`, `.cr-tile-map`); `ext_cr_term.js:1270` and
  `ext_vt.js:2775` mark seen only while the session is actually visible/attached.
- CSS: `.unread-mark`, `.unread-action` (`app.css:717-719`).
- Commit: `fe9217c`.

### 4.2 Session detail (both views)

**F. Token composition + cache efficiency (P7)**
- Files: `app.js`, `app.css`, `ext_cr_detail.js`, `tindex.py`, `util.py`.
- JS: `usageMixHtml` (`app.js:2914`), `openCostModal` (`:2931`); classic cost chip calls
  `openCostModal(lastData.cost, lastData.usage_mix)` (`app.js:2474`); CR detail cost action calls the same
  (`ext_cr_detail.js:1855`).
- CSS: `.usage-mix`, `.usage-mix-bar`, `.usage-mix-s0..s3`, `.usage-mix-swatch`, local `--um0..--um3`
  (`app.css:3`).
- Commit: `2450e4b`.

**G. Context growth sparkline + relative agent peaks (P7)**
- Files: `app.js`, `app.css`, `ext_cr_detail.js`, `ext_vt.js`, `util.py`.
- JS: `contextSeriesHtml` (`app.js:2874`), `contextPeakHtml` (`:2884`), `contextSeriesOpen`,
  `contextSeriesSetOpen`, `contextSeriesToggle`; classic header meta (`app.js:2457`) and agent rows
  (`:2512`); CR detail mounts into `.crd-ctx-series-slot` (`ext_cr_detail.js:2511`) and agent rows
  (`:3225`).
- CSS: `.ctx-history`, `.ctx-series`, `.ctx-point`, `.ctx-data`, `.ctxpeak`, `.ctxpeak-bar`
  (`app.css:4-5`).
- Commit: `b486083`.

**H. Session image gallery + lightbox (P8)**
- Files: `app.js`, `app.css`, `ext_cr_detail.js`, `server.py`, `registry.py`, `util.py`, `cli.py`.
- JS: `renderImageGallery` (`app.js:2367`), `openImageLightbox` (`:2392`); classic inserts
  `#image-gallery` before `#card_narr` (`app.js:2412`); CR detail renders into `.crd-images`
  (`ext_cr_detail.js:1482`, `:2374`).
- CSS: `.image-gallery`, `.image-gallery-toggle`, `.image-gallery-grid`, `.image-gallery-item`,
  `.image-lightbox` (`app.css:721-729`).
- Commit: `de717d3`.

**I. Conversation lineage graph (P8)**
- Files: `ext_cr_term.js`, `ext_cr_dialogs.js`, `ext_z_lineage.css`, `registry.py`, `server.py`
  (`/api/lineage`).
- JS: CR terminal "Lineage" button (`data-action="lineage"`, `.cr-term-btn`) and "See lineage"
  (`.cr-term-notice-link`); `_openLineageDialog` (`ext_cr_term.js:1114`); dialog renderer
  `renderForkLineage` (`ext_cr_dialogs.js:3629`), registered as `fork-lineage`.
- CSS: `.cr-lineage-tree`, `.cr-lineage-row`, `.cr-lineage-row.is-current`, `.cr-lineage-connector`,
  `.cr-lineage-relation` (`ext_z_lineage.css:2-6`).
- Commit: `c00d80c`.

### 4.3 Notes, queue, prompts, compose (classic + Control Room)

**J. Queued-note delivery UI + queue controls (P2)**
- Files: `app.js`, `app.css`, `ext_cr_detail.js`, `ext_cr_detail.css`, `ext_cr_boot.js`,
  `ext_cr_dialogs.js`, `store.py`, `term_notes.py`, `term_vt.py`, `server.py`, `registry.py`.
- Classic: `#noteinput`, `#note-scope`, `#note-expiry` (`index.html`); `renderNotes`, `addNote`,
  `removeNote`, `pushNote`, `copyNote`, `queueNoteAction`, `pauseNoteQueue`, `toggleQueuedNote`,
  `sendQueuedNoteNow`, `moveQueuedNote` (`app.js:3437-3523`); `.noteitem`, `.noteitem.queued`,
  `.noteitem .nft`, `.note-queue-toggle`, `.noteadd` (`app.css:353-361`).
- CR detail: `renderPlan` (`ext_cr_detail.js:3042`) with `.crd-plan-input`, `.crd-note-scope`,
  `.crd-note-expiry`, `.crd-plan-footer`, `.crd-note-actions`, `.crd-note-chip`, `.crd-notecard`,
  `.crd-note-queue-input` (`ext_cr_detail.css:539-540`, `:1224-1244`); phone queue input and
  `cr:note-push` emitters (`ext_cr_detail.js:1469-1472`, `:1948-1954`, `:2070-2076`).
- Queue controls: pause/resume, cancel, send-now, move up/down, per-turn refusal, "being typed" and
  held states, `sent · not confirmed — re-queue`.
- Delivered-note provenance: `from_tracker` label "note delivered by tracker" in classic requests
  (`app.js`, commit `44ecf06`) and CR prompt bubble `.crd-note-chip` (`ext_cr_detail.js`).
- Commits on main: `cbe03ff`, `484d59c`, `8b899f8`, `9b2bd9f`, `b6c7e60`, `b355d61`, `8d9ae3a`,
  `a860754`, `9dac99f`, `fa7523b`, `8db69eb`, `f746642`, `79d0dc0`, `bb58557`, `44ecf06`.

**K. Scoped notes with expiry (P6)**
- Files: `app.js` (`addNote` sends `scope`/`expires`; `renderNotes` shows `scope: repo|all` and
  `expires <label>`), `ext_cr_detail.js` (`renderPlan` scope/expiry controls), `index.html`,
  `store.py`, `server.py`, `registry.py`, `util.py`.
- UI: scope select (`session` / `repo` / `global`) + date input in both note composers.
- Commit: `902562b`.

**L. Quick prompts library + `!!` completion (P6)**
- Files: `app.js` (`attachPromptComplete`, `app.js:3367`; global `focusin` hook at `:3419`),
  `app.css` (`.prompt-complete`, `.prompt-complete-host`, `:349-352`), `ext_cr_dialogs.js`
  (`quickPromptsBlock`, `:2032`; `.cr-cfg-prompts`), `store.py`, `server.py` (`/api/prompts`).
- UI: Config → Server → Quick prompts (save/edit/delete); typing `!!name` in `#noteinput`,
  `.crd-plan-input`, `.crd-note-queue-input`, `.crd-phone-input`, `.compose-input` opens the completion
  menu; use count is recorded.
- Commit: `902562b`.

**M. Compose card over the terminal (P6)**
- Files: `ext_compose.js`, `ext_compose.css`, `ext_vt.js`, `ext_cr_term.js`.
- JS: `window.ComposeCard.open(host, {sid, tid})` (`ext_compose.js:5`, `:77`); classic terminal toolbar
  button `addComposeButton` (`ext_vt.js:880`, label "Compose"); CR terminal action `compose`
  (`ext_cr_term.js:316-318`). Card supports send / queue / queue-instead / send-anyway, shows queued
  notes and delivery state.
- CSS: `.compose-host`, `.compose-card`, `.compose-head`, `.compose-input`, `.compose-actions`,
  `.compose-draft-actions`, `.compose-note`, `.compose-status` (`ext_compose.css:2-9`).
- Commit: `902562b`.

### 4.4 Config / settings

**N. External terminal launch behind a setting (P1')**
- Files: `ext_cr_dialogs.js`, `app.js`, `ext_cr_detail.js`, `config.py`, `server.py`, `term_launch.py`.
- UI: Config → Terminal → `External terminal launch` (`EXTERNAL_TERMINAL`, default off) and
  `External terminal app` (`TERM_APP`) (`ext_cr_dialogs.js:2441-2444`); `termExtReset` (`app.js`);
  `mountHeaderSplit` wiring in CR detail; Resume split button shows/hides the external item from the
  server's answer.
- Commit: `c6225af` (branch equivalent `008c269`).

**O. Transcript retention readout (P8)**
- Files: `ext_cr_dialogs.js`, `retention.py`, `server.py`.
- UI: Config → Server → `Transcript retention` row with copy button (`ext_cr_dialogs.js:2534`);
  reads `/api/retention`; read-only (no settings write).
- Commit: `8551d51`.

**P. Notify command + session-named notifications (P9)**
- Files: `ext_cr_dialogs.js`, `notify.py`, `config.py`, `server.py`.
- UI: Config → Server → `Notify command` (`NOTIFY_CMD`), `Notify minimum turn` (`NOTIFY_MIN_TURN`),
  `Test notify command` (`ext_cr_dialogs.js:2490-2518`); browser/OS notification title uses the session
  title (`db94e87`).
- Commits: `637eda8`, `db94e87`.

### 4.5 Non-visual plumbing (no restyle needed, listed for completeness)

- Conditional GET / ETag + `cachedJSON` (`b2fa891`): `app.js` `cachedJSON`, used by list/session/flags
  pollers; no visible UI.
- Transcript full-text index + search backend (`502a3cf`, `6785622`, `8d5a059`, `9439251`,
  `1ea5e18`, `812d69d`, `421f199`): `tindex.py`, provider seam, `/api/search`, `X-Search-Index`; the
  visible search UI is item A.
- Incremental transcript fold/usage engine (`35d4236`, `ea68c35`, `f23c274`, `1ea5e18`, `283757a`):
  `util.py`, `usage_acc.py`, `tindex.py`; feeds F/G/B.
- SSE update channel (`581efd6`, `2c67ff9`): `events.py`, `ext_cr_boot.js`; no visible UI.
- Turn-end guard (`902562b`, `hooks/drain-notes.py`): hook only.
- Naming scrub (`fe29497`) and integration fixes (`d5300b0`, `421f199`): no standalone UI.

## 5. Existing theme primitives (for the restyle)

### Classic dashboard (`app.css`)
- Dark `:root` at `app.css:1`; light `html.light` at `app.css:2`. Tokens: `--app`, `--side`, `--card`,
  `--raised`, `--line`, `--line2`, `--line3`, `--text`, `--head`, `--muted`, `--dim`, `--green`,
  `--green2`, `--amber`, `--gold`, `--blue`, `--red`, `--violet`, `--ring1`, `--ring2`, `--glow`,
  `--selbg`, `--sel-line`, `--amber-bg`, `--amber-deep`, `--amber-line`, `--green-bg`, `--green-deep`,
  `--green-line`, `--blue-deep`, `--blue-line`, `--chipbg`, `--red-line`, `--red-bg`, `--hl`.
- State palette at `app.css:83`: `--st-awaiting`, `--st-working`, `--st-working-rgb`, `--st-landed`,
  `--st-flagged`, `--st-failed`, `--amber-rgb`, `--st-*-text`.
- Icon scale/URLs at `app.css:9`; pin colors at `:15`.
- Common classes: `.side` (`:99`), `.chip` (`:228`), `.card` (`:305`), `.modal` (`:533`),
  `.noteadd` (`:353`), `.noteitem` (`:356`).

### Control Room (`ext_cr.css`)
- Light scope `.tracker-next` at `ext_cr.css:38`; dark scope `.tracker-next.is-dark` at `:319`.
- Token families: `--surface-page`, `--surface-raised`, `--surface-top`, `--surface-sunken`,
  `--surface-note`, `--surface-provenance`, `--surface-agent-*`, `--surface-awaiting/failed/done/flagged`,
  `--text-primary`, `--text-secondary`, `--text-muted`, `--text-link`, `--text-thinking`,
  `--text-awaiting`, `--text-failed`, `--text-agent`, `--text-on-action`, `--text-dusk`,
  `--text-eyebrow`, `--line-subtle`, `--line-default`, `--line-strong`, `--line-agent`,
  `--line-awaiting`, `--line-failed`, `--line-done`, `--line-flagged`, `--line-focus`, `--line-dusk`,
  `--line-note`, `--state-*`, `--fill-action`, `--fill-row-hover`, `--shadow-raised`,
  `--shadow-overlay`, `--glow-agent`, `--glow-agent-soft`, `--radius-pill`, `--radius-sm`.
- Component scopes/classes: `.tracker-next .cr-topbar` (`ext_cr_board.css:83`), `.cr-pill` (`:168`),
  `.cr-rail` (`:619`), `.cr-view`/`.cr-board`; `.cr .crd-header` (`ext_cr_detail.css:67`),
  `.crd-pill`, `.crd-panel`, `.crd-btn`; `.cr-term-btn`, `.cr-dialog-*`, `.cr-btn`, `.cr-help-note`,
  `.cr-cfg-*`.
- Note: `.tracker-next` does **not** redefine classic names (`--card`, `--line`, `--text`, `--raised`,
  `--amber`, `--chipbg`, `--line3`, `--app`, `--ring1`, etc.), so a component using those names inside CR
  renders with the classic palette, not the CR palette.

## 6. Theme-mismatch hotspots (what the restyle should target)

- Uses classic tokens while rendered inside CR:
  - `.compose-card` (`ext_compose.css:2`: `--card`, `--line`, `--text`)
  - `.vtfindbar` / `.vtfindhit` (`ext_vt.css:578-583`: `--app`, `--text`, `--chipbg`, `--line3`, `--amber`)
  - `.usage-mix` (`app.css:3`: `--line`, `--card`, `--text` plus its own `--um0..3` hex)
  - `.ctx-history` / `.ctx-series` / `.ctxpeak` (`app.css:4-5`: `--blue`, `--muted`, `--line`, `--card`)
  - `.image-gallery*` / `.image-lightbox` (`app.css:721-729`: `--text`, `--line3`, `--chipbg`)
  - `.recovery-banner` (`ext_zz_recovery.css:2`: `--text`, `--raised`, `--amber`)
  - `.prompt-complete` (`app.css:349-352`: `--card`, `--line`, `--text`, `--amber-bg`)
- Uses CR tokens correctly: `.cr-topsearch*` (`ext_cr_board.css:239+`), `.cr-lineage-*`
  (`ext_z_lineage.css`), `.setup-health` (`app.css:730`, CR tokens with classic fallback), CR note
  controls `.crd-*` (`ext_cr_detail.css`).
- Undefined token: `--accent` is not defined in any stylesheet; `.unread-mark` (`app.css:717`) always
  falls back to classic `--ring1`, including inside CR.
- Hardcoded palettes instead of theme tokens: `--insight-series-1..8` (`ext_zz_insights.css:2-3`) and
  `--um0..3` (`app.css:3`) define their own light/dark hex values.
- Classic-only note styles (`.noteitem`, `.noteadd`) are not reused by CR; CR has its own `.crd-*` note
  UI, so the two note surfaces can drift independently.

## 7. Adjacent work NOT from this session (do not attribute to tracker-refinements)

These are on the same branch/main and may also look off-theme, but they came from other sessions:

- Model picker / model catalog / wrapper labels / bypass toggle / MCP chip / agent-message narration /
  files-and-links grouping: pre-existing base commits (`3392750`..`2c6bb6a`, `aeba172`, `97c2a6d`,
  `af274c9`, `17a51c1`, etc.), already on the branch when this session's plan was grounded.
- Diff-expand bars and Control Room diff pop-out (`7eaf456`, `c07fa57`): explicitly called out in the
  session progress log as another session's work.
- Owned-process CPU/memory card (survey #18): not in the P0-P10 plan and not implemented; no UI exists.
- Pushover phone push (survey #28): skipped by decision; only the local notify command (item P) landed.
