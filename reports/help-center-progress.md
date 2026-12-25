# Setup and Help: build progress

Worktree: `.claude/worktrees/setup-and-help`, branch `worktree-setup-and-help`, base `personal/main` @ 2d2bfbd.
Inputs (copied into this worktree's `reports/`): `help-center-plan.md` (the plan), `help-center-decisions.md` (the user's 11 answers, which win over the plan), `help-center-mockup-spec.md` and `help-center-mockups.html` (the screens), `help-center-feature-inventory.md`.

## Contract (user, verbatim, 2026-12-24)
> "I hope all going with /tracker-gap and then /branch-sync -> /tracker-push where you run the gates right before pushing it to the main"

| Clause | Status |
|---|---|
| Build through /tracker-gap: shared seam, every surface covered, a test that goes red without the fix | not discharged |
| /branch-sync before push | not discharged |
| /tracker-push to main, with the gates run right before the push | not discharged |
| Decision 9: full gate only at checkpoints A/B/C and at the end; one adversarial review at the end | not discharged |

## Checkpoints
| Checkpoint | Phases | Status | Commit | Full-gate result |
|---|---|---|---|---|
| A, server | P1 content + state + config `expect` + events `cfg`; P2 help-text override route | done | f0dc3b0 | green — 247 modules / 5466 tests (base 2d2bfbd, head f0dc3b0) |
| B, screen | P3 Setup and Help view; P4 search + hints; P5 Edit this topic | done | ab42f84 | green — `✓ gate green` (head ab42f84, base f0dc3b0); first attempt failed only on flaky `test_wrapper_health` (passed isolated, green on retry) |
| C, writes | P6 Do it here + Ask Claude; P7 action buttons + confirms; P8 Go do it + Show me | pending | | |
| Review | one opus adversarial review, then reconcile and apply fixes | pending | | |
| Ship | /branch-sync, full gate, push branch, /tracker-push | pending | | |

## Log

### 2026-12-24 — Checkpoint A (P1 + P2), commit f0dc3b0
- Landed: `help_content.py` (topics, guides, fixed ACTIONS, fixed AGENT_PROMPTS, HINTS,
  REFERENCE), `help_state.py` (live step status + "next for you"), `GET /api/help`,
  `GET /api/help/state`, the `expect` CAS on `POST /api/config`, the `cfg` counter on
  `/api/events`, `config.LOCAL_ONLY_KEYS`, `POST /api/help/override` with the
  local-only/read-only/tunnel guards, the 256 KiB cap, `help_overrides.json` merge/reset,
  and both conventions data notes.
- Tests: the five checkpoint modules green (help_content 12, help_state 6,
  help_overrides 16, config_cas 5, events 10); existing route modules green
  (test_cr_routes 41, test_health 18, test_pending_config 7,
  test_cr_dialogs_config_exec 8, test_wrapper_health 48, test_tunnel_readonly 40).
  Pre-commit full gate: 247 modules / 5466 tests, `✓ gate green`, head f0dc3b0 on
  base 2d2bfbd.
- Red proofs (each reverted, watched fail, restored, re-run green):
  `test_every_editable_key_is_documented` with `EXTERNAL_TERMINAL` dropped from the
  topics; `test_default_done_and_todo_are_distinct` with the `default` status
  collapsed to `done`; `test_tunnel_or_proxied_caller_is_refused_before_the_body`
  with the `_local_caller` guard removed (400 != 403).
- Deviation/note: the gate's `test_integration` bundle-readonly test is timing-flaky
  on this machine (the base bundle also takes ~15 s to first `/api/list` with the real
  HOME); it failed once, passed on isolated rerun, and was green in the final gate.

### 2026-12-24 — P3 (Checkpoint B, first phase): the Setup and Help screen
- Landed: `aitracker/web/ext_zzz_help.js` (sorts last; IIFE + load guard; `CR.help`
  with `parseHelpHash`, `helpHref`, `open`, `load`, `setData`, `mount`, `route`,
  `renderHome/Topic/Guide/Rail/Reference`, escape-first `mdLite`, `hint` seam) and
  `ext_zzz_help.css` (three-column grid, tokens only). `ext_cr_board.js` builds the
  fifth `help` slot, the top-bar entry is **Setup and Help**, and the board-only
  `?` branch is gone. `ext_cr_boot.js` accepts `help` in `showView`, mounts
  `CR.help`, routes `#help…`, switches classic `#help` to the Control Room, binds
  the one global `?` (view / Config section / terminal context; named second tab
  over Config or the terminal overlay), and exports `CR.boot` for the harness.
  `ext_cr_dialogs.js` loses `renderHelp`, `HELP_TABS`, the five builders, the
  capability/state/shortcut/terminal literals, `addHelpShortcuts` and the
  `REGISTRY.help`/`CAPABILITIES` exports; `providerNoteFor` keeps its small
  `PROVIDER_NOTES` (plan-sanctioned). Config panels now carry
  `data-help-topic` and each section header has a `?` icon. `ext_cr_term.js`'s
  pill is **Setup and Help** and opens `#help/topic/concept:terminal` in the
  named second tab.
- Tests: new `tests/test_help_screen_exec.py` (16), rewritten
  `tests/test_capability_table.py` (2, Python + Node), updated
  `tests/test_cr_modal_stack.py` (help → flags/config), and
  `tests/test_ui_modules.py` manifest. Green: help_screen_exec 16, capability_table
  2, cr_modal_stack 16, help_content 12, page_bundle 15, ui_modules 26,
  cr_topsearch 10, render_smoke 9, help_state/help_overrides/config_cas/events/
  cr_routes 78, config dialog + terminal-theme 16, tunnel/read-only 56,
  claude-login/update/service/models 140.
- Red proofs (scoped Edit, watched fail, restored, re-run green): every step got
  `aria-current` (5 != 1); the blocked step became an `<a>`; a dummy
  `REGISTRY.help` was added back (`'help' is not None`); the `#help` classic
  switch was removed (`'classic' != 'next'`); the coverage count was hardcoded
  (`'61' != '60'`); `showView` gained a fake view (`view:fake` missing); the
  Config sections gained `Fake` (`config:fake` missing).
- Deviations/notes: this phase is read-only — guide action cards show a preview
  and say the write side lands next (P6/P7). `#config/<Section>?show=…`, search
  and first-visit hints are P4/P8 as planned. The ≤900px sticky-step and ≤600px
  nav-drawer treatments are left to the checkpoint-B visual pass; the grid
  collapses to two columns then one so nothing is unreachable.

### 2026-12-24 — P4 (Checkpoint B, second phase): one search + first-visit hints
- Landed: `ext_zzz_help.js` gains `buildIndex(manifest, cfg, extra)` and pure
  `search(entries, q, opts)` (kinds Topic/Guide/Step/Setting/Action/Shortcut/
  Capability/Hint; exact > prefix > word-prefix > title > summary > body, AND,
  uppercase-key boost, cap 30, `@modified` / `@edited`, `?` help-only and `>`
  settings+actions), `query()` for the palette, the `#help/search?q=` screen
  with a nav search box and kind-tagged results, and the first-visit hint
  (`hintsPref`/`setHintsPref` under `cr.help.hints`, `hint(view, slot)` with
  Got it). Setup and Help home gains Page hints: a "Show first-visit hints"
  toggle, "Show hints again" (re-enables + clears dismissals) and the five
  server-owned hint texts. `ext_cr_board.js`'s ⌘K gains the Setup and Help
  section from `CR.help.search`; `?`/`>` drop sessions and views. `ext_cr_boot.js`
  passes `{section}` through `open:config` (a setting result opens its Config
  section) and exports `ensureMounted` for the harness. `ext_cr_dialogs.js`'s
  `CFG_PREF_KEYS` gains `helpSkips`/`helpLast`/`helpHints` so Reset to defaults
  clears them. CSS: search rows/kind pills, Page hints, `.cr-hint`, palette
  kind tags (tokens only).
- Tests: `tests.test_help_screen_exec` 29 (13 new P4), `test_cr_topsearch` 13
  (3 new palette), plus `test_cr_search_parity` 13, `test_page_bundle` 15,
  `test_ui_modules` 26, `test_render_smoke` 9, `test_help_content` 12,
  `test_cr_modal_stack` 16, `test_capability_table` 2,
  `test_cr_dialogs_config_exec` 8, `test_cr_routes` 41,
  `test_help_overrides` 16, `test_help_state` 6 — all green.
- Red proofs (scoped Edit, watched fail, restored, re-run green): OR matching
  (`16 != 0`), no cap (`167 != 30`), `>` not limited, `@modified`/`@edited`
  ignored, search route unwired (`0` rows); no settings (`Topic != Setting`),
  no actions (`Step` only), no shortcuts (`None != Shortcut`); dismissed
  ignored (`1 != 0`), toggle stuck on, Show hints again leaving hints off,
  manifest guard removed (`1 != 0`); ⌘K help rows removed (all three palette
  tests failed).
- Deviations/notes: Page-hint editing (the `Edit` affordance in the mockup)
  stays with P5; P4 renders the server-owned hint list and the toggle/reset.
  The ≤900px sticky-step and ≤600px nav-drawer treatments remain for the
  checkpoint-B visual pass (as P3 noted).

### 2026-12-24 — P5 (Checkpoint B, third phase) + Checkpoint B, commit ab42f84
- Verified P5 against the plan and decisions 1/5 before committing: `Edit this topic`
  controls on topics, guide steps and page hints (label `Edit` per the plan);
  Save posts only changed fields to `POST /api/help/override`; Reset to built-in is
  offered per edited item and posts `{target, reset: true}` after a confirm; the
  `Edited` chip (including the built-in-changed drift form) and Compare; non-local
  viewers get no edit control and the server refuses the write (plan/test contract —
  the mockup's disabled-control variant was not added); escaped text-node rendering
  (`mdLite`, no `innerHTML`); sticky step header at ≤900px and the nav drawer with
  scrim at ≤600px; page-hint editing and the stale-edit notice. Nothing missing was
  added.
- Tests (one process each, all green): `test_help_screen_exec` 37, `test_help_overrides`
  18, `test_help_content` 12, `test_page_bundle` 15, `test_ui_modules` 26,
  `test_render_smoke` 9, `test_cr_topsearch` 13, `test_cr_modal_stack` 16,
  `test_capability_table` 2, `test_refresh_button` 13,
  `test_cr_dialogs_markdownfork_and_scrim` 13. `test_help_screen_exec` +
  `test_help_overrides` re-run green (55) after the red proofs.
- Red proofs (scoped Edit, watched fail, restored, re-run green): (1) `saveFields`
  posted every field instead of only changed ones → `test_save_posts_only_changed_fields`
  failed on the extra summary/body posts; (2) the Reset confirm was bypassed →
  `test_reset_requires_confirm_and_posts_target_reset` failed `1 != 0`; (3) the
  `editButton` local-only guard was removed → `test_non_local_viewer_has_no_edit_button`
  failed `1 != 0`. No `RED PROOF` marker remains.
- Commit: `ab42f84` (15 source/test files; `reports/` left uncommitted). Pre-commit
  full gate: `✓ gate green` on head ab42f84, base f0dc3b0. The first gate attempt
  failed only in `tests.test_wrapper_health` (`test_upgrade_v1_in_place_keeps_yaml_hooks_master`,
  `w["proxy"]` None under load); it passed isolated (48 tests) and the retried gate
  was green.
- Deviations/notes: the plan's checkpoint-B manual browser pass (test server on a
  spare port, three widths) was not run in this phase; responsive behavior is covered
  by the exec drawer/sticky tests instead.

### 2026-12-25 — P6 (Checkpoint C, first phase): Do it here (config writes) + Ask Claude
- Landed: `ext_zzz_help.js` gains the write path — `runAction`/`writeCfg` post
  `{key, value, expect}` to the existing `/api/config`; old → new preview with
  secret masking; `restart`/`policy` confirms naming the effect (TERMINAL's
  confirm and consequence live in `help_content.ACTIONS`); reversible changes
  get a 10 s Undo that posts the old value with `expect` = the new one; a 409
  renders "Changed in another tab — now …" with Refresh and never retries; 403
  shows the server's message; read-only and local-only visitors get a
  view-only card and no POST; a blocked step gets no write card. Input actions
  use typed controls (`int`, `str`, `interval`, `argv`, `roles`, `lines`).
  The OpenRouter key step mounts Config's own `openrouterKeyBlock` (masked
  preview; saved status) through the new `CR.dialogs.blocks.openrouterKey`
  export. `HELP.sync` adds the `aitracker-help` BroadcastChannel ("state
  changed, re-read"), a visibility refetch and the `config:changed` listener;
  `ext_cr_boot.js` reads the SSE `cfg` counter and emits `config:changed`, and
  `ext_cr_dialogs.js` adds the Config listener/`configChanged()` refresh,
  `postConfigValue` signalling, and the blocks export. `help_state.state()` now
  serves `local_only_keys` (LOCAL_ONLY_KEYS + the secret branch) and
  `secret_keys`, so the UI never re-derives write policy. `help_content` adds
  TERMINAL's confirm/consequence text. Ask Claude is on all 7 fixed-prompt
  steps: a confirm shows the server prompt verbatim, then
  `ExtLaunch.openAt('~', 'new', prompt, {})`; it is hidden for non-local,
  read-only or terminal-off viewers, and the hand-off is remembered in
  `sessionStorage`.
- Tests (one process each, all green): `test_help_screen_exec` 47 (10 new P6),
  `test_help_state` 7 (1 new), `test_config_cas` 5,
  `test_cr_dialogs_config_exec` 8, `test_page_bundle` 15, `test_ui_modules` 26,
  `test_render_smoke` 9, `test_help_content` 12, `test_help_overrides` 18,
  `test_events` 10, `test_cr_routes` 41, `test_cr_topsearch` 13,
  `test_cr_modal_stack` 16, `test_capability_table` 2.
- Red proofs (scoped Edit, watched fail, restored, re-run green): `expect`
  dropped from the POST; auto-retry on 409 (2 posts); the read-only guard
  removed (Apply appeared); the restart confirm removed (a cancel still
  posted); int parsing returned a string; the channel re-read removed (0
  refetches); Ask Claude's local/terminal gate removed; the local-only guard
  removed; the OR block export removed; a user string appended to the fixed
  prompt; the blocked-step write guard removed; the state policy sets removed;
  the visibility refetch removed. No `RED PROOF` marker remains.
- Deviations/notes: only the OpenRouter key's Config block is mounted in P6;
  the service/tunnel/update/wrapper/login blocks stay P7 as planned (their
  cards link to the same Config section meanwhile). Ask Claude uses the same
  native confirm pattern as P5's edits, not a bespoke modal. No commit: the
  checkpoint C commit comes after P7/P8.

### 2026-12-25 — P7: action buttons in guide steps
- Landed: `ext_cr_dialogs.js` exports Config's own blocks as
  `CR.dialogs.blocks` (`openrouterKey`, `service`, `update`, `claudeLogin`,
  `tunnel`); `serviceBlock`, `updateBlock` and `claudeLoginBlock` take
  `opts.onChange`; the Tunnel switch is extracted to `tunnelSwitchBlock(opts)`
  and Config's Tunnel section mounts it (its old inline switch/disclosure are
  gone). Decision 10 confirms live in the shared service, tunnel and
  Claude-login blocks, so Config and Help both name the effect (install /
  reinstall / uninstall; start / stop; subscription / Console login). The
  update block keeps its existing 409 "Update anyway" confirm. `ext_models.js`
  already exports `wrappers` / `litellm`; `ext_zzz_help.js` adds `mountBlock` /
  `mountModelsBlock` / `blockChanged`, replacing the old "Open Config"-only
  card: each `block:*` step mounts the Config factory, non-local / read-only /
  terminal-off viewers get the note and no block, and an action re-reads
  `/api/help/state` once and posts the `aitracker-help` signal. Claude login's
  terminal dialog opens over the Help screen.
- Tests (one process each, all green): new `test_help_blocks_exec` 8 (mounts
  every block; non-local no-mount + note; update 409 inside the step; wrapper
  409 notice verbatim; service/tunnel/login confirms in Help and Config; one
  state refetch after an action; login dialog over Help), `test_help_content`
  13 (new `test_block_ids_exported`), `test_update_settings_ui` 17 (service
  confirm + cancel), `test_claude_login_settings_ui` 30 (login confirm +
  cancel), plus `test_help_screen_exec` 47, `test_page_bundle` 15,
  `test_ui_modules` 26, `test_render_smoke` 9, `test_models_ui` 62,
  `test_cr_dialogs_config_exec` 8, `test_cr_tunnel` 16,
  `test_tunnel_readonly` 40, `test_service` 33.
- Red proofs (scoped Edit, watched fail, restored, re-run green): service
  `onChange` dropped → state refetch test failed; service confirm removed →
  Config and Help cancel tests failed; Claude-login confirm removed → both
  login cancel tests failed; tunnel confirm removed → Help tunnel cancel
  failed; Help mounted a copied tunnel control instead of the block → mount
  test failed; `tunnel` export removed → `test_block_ids_exported` failed.
- Deviations/notes: `tests.test_cr_tunnel` is source-level (no interactive
  switch test), so the Config tunnel confirm is proved in
  `test_help_blocks_exec`; `test_tunnel_readonly` (server) is unchanged. No
  commit: checkpoint C commits after P8.
### 2026-12-25 — P8: Go do it in the app + Show me
- Landed: guide steps with `goto` now render a `Go do it in the app ↗` card that
  opens `#config/<Section>?show=<anchor>` in the reused named tab
  `aitracker-app`; the wait line is the P6 visibility/channel/SSE re-read. The
  boot router parses the `#config` route, switches to Control Room and opens
  Config on the section. `data-help-anchor` / `data-help-label` were added to
  every `serverRow` (`cfg:KEY`), the Agents CLI rows, the Model catalog row,
  the Tunnel read-only row and username row, and the shared
  service/update/tunnel/Claude-login/Auggie-login/OpenRouter-key blocks, so
  the block fallback opens the same Config control with the same Show me.
  `showMe` rings exactly one control, scrolls it into view, dims the rest,
  never clicks it, and dismisses on Esc or any click; it is opt-in through the
  `show` parameter only. `CR.dialogs.topPanel` and
  `CR.boot.parseConfigHash` are exposed for the harness.
- Tests (one process each, all green): `test_help_screen_exec` 51 (4 new P8:
  named-tab hand-off; `#config` parse + section; one Show me ring + Esc;
  no `show` → no ring), `test_help_content` 14 (new
  `test_goto_anchors_name_real_config_controls`), `test_help_blocks_exec` 8,
  `test_cr_dialogs_config_exec` 8, `test_page_bundle` 15, `test_ui_modules` 26,
  `test_render_smoke` 9, `test_update_settings_ui` 17,
  `test_claude_login_settings_ui` 30.
- Red proofs (scoped Edit, watched fail, restored, re-run green): renamed the
  `blk:model-sync` anchor on the Model catalog row → drift test failed; removed
  the Show me call → ring/Esc test failed; removed the `window.open` call →
  named-tab test failed; stopped parsing the `show` key → route-parse test
  failed; forced an unconditional Show me → no-auto-highlight test failed.
- Deviations/notes: the `blk:model-sync` anchor is on the Models section's
  Model catalog row, not the Sync models button one dialog deeper, so Show me
  never opens that dialog. No manual three-width browser pass in this
  session (the Node exec harness covers the route and ring). Checkpoint C
  commit: 53860cf. Full gate: green (pre-commit hook, full suite).

## Review reconciliation (fable review, 2026-12-25)
The reviews are in `reports/help-center-review-{A,B,C}.md`. Each row below is the main thread's verdict, checked against the code.

| # | Finding | Verdict | Action |
|---|---|---|---|
| A1 | The `expect` compare-and-set in `POST /api/config` is not atomic: it does an unlocked `_load_json` → compare → `_save_json`, so two concurrent writes with the same `expect` both return 200. | confirmed (medium) | Do the expect write through `store._update_json` (flocked), comparing inside the mutate callback. Return 409 when it doesn't match. Add a test with two threads sharing one `expect`: exactly one 200 and one 409. Prove it red. |
| A2 | `/api/help` serves agent prompts that contain `HOOK_PATH`/`SETTINGS_PATH` (paths under the home directory) to non-local and read-only callers. | confirmed (low) | For a non-local caller, drop the prompt text (and any path-bearing fields) from `/api/help`. Ask Claude is local-only anyway. Add a test. |
| B1 | Unguarded `decodeURIComponent` in `parseHelpHash`'s search branch: a malformed `#help/search?q=%E0%A4%A` throws and blanks the help view. | confirmed (medium) | Wrap the call in try/catch the way `parseConfigHash` does, falling back to the raw string. Add a node test. |
| B2 | The first-visit hint never shows on the landing view, because `showView('board')` runs before `/api/help` resolves and `setData` never re-hints. | confirmed (medium) | After `setData`, show the hint for the current view. Add a test. |
| B3 | The guide view has two `aria-current` attributes: `page` on the nav link and `step` on the rail. | false alarm | No change. They are different sets on different landmarks, and the spec allows one per set. |
| C1 | "Open" in the Ask Claude status line is dead text. | confirmed (low) | Remove the dead word (lazy fix), or link it to the terminal if a handle already exists. Add a test that no inert link-like text remains. |
| C2 | The "Claude is working on this" marker in sessionStorage is never cleared. | confirmed (low) | Clear it once the step's status is no longer to-do (done/default), and add an expiry. Add a test. |
| C3 | Double-clicking a no-confirm Apply flashes a spurious 409, because a stale `expect` is read before the async `refreshState`. | confirmed (low) | Disable Apply while a save is in flight. Add a test that a second click while pending posts nothing. |
| C4 | Both `window.open` calls lack `noopener`. | overstated | No change. Both targets are the app's own origin, and the return value is unused. `noopener` can stop the named tab ('aitracker-app' / 'aitracker-help') from being reused, which decision 11 and P8 rely on. |

Missed by the review: nothing beyond P8's own notes (no manual three-width browser pass, and Show me for Model catalog stops at the Models row).

## Review fixes (2026-12-25, commit 0e5ae75)

Applied only the confirmed rows; B3 and C4 were left untouched as instructed.
Each test was added first and watched fail on the unfixed code, then the fix
made it pass. Targeted modules (one process each) after the fixes:
test_help_screen_exec, test_help_content, test_config_cas, test_page_bundle,
test_ui_modules, test_render_smoke, test_help_state, test_help_blocks_exec,
test_help_overrides — all OK. The pre-commit hook's full gate passed (the
commit exists, hook exit 0).

- A1 (atomic CAS) — `aitracker/server.py` now runs the `expect` compare and the
  write inside `store._update_json`'s flock, returning 409 on mismatch. Test:
  `tests.test_config_cas.TestConfigCompareAndSet.test_concurrent_same_expect_has_exactly_one_winner`
  (two threads, same `expect`, barrier on the old unlocked read). Red-proof:
  statuses were `[200, 200]`; after the fix `[200, 409]` with the stored value
  equal to the one winner's value.
- A2 (non-local prompt paths) — `help_content.manifest(..., local=False)` blanks
  `agents[].prompt` (the only HOOK_PATH/SETTINGS_PATH carriers) and the
  `/api/help` route passes `_local_caller(self)[0]`. Test:
  `tests.test_help_state.TestHelpRoutes.test_non_local_help_manifest_drops_local_paths`.
  Red-proof: a proxied GET contained `/Users/<user>` and both rendered
  paths; now it contains none, while a local GET still contains both.
- B1 (malformed search hash) — `parseHelpHash` wraps the search `q` decode in
  try/catch and falls back to `''`. Test:
  `test_help_screen_exec` P4 `test_malformed_search_escape_renders_the_search_view`.
  Red-proof: `URIError: URI malformed`; after the fix no throw and the ordinary
  search view renders.
- B2 (landing-view hint) — boot registers `CR.help.onData = rehintCurrent` and
  `HELP.setData` invokes it, so the current view is re-hinted once the manifest
  arrives. Test: P4 `test_first_visit_hint_appears_when_the_manifest_arrives`.
  Red-proof: `hintAfterData` was 0; now 1 with no extra navigation.
- C1 (dead "Open") — removed the inert word; the status line is informational
  (`Claude is working on this · terminal <tty>`). Test: P6
  `test_ask_status_has_no_dead_open_action` (no "Open", no button/anchor in the
  status node). Red-proof: the old text ended in `· Open`.
- C2 (stale working marker) — `HELP.agentRun` expires markers (30 min, including
  old markers via `at`), and `askClaudeButton` clears the marker when the step
  is `done`/`default`. Tests: P6 `test_agent_marker_clears_when_the_step_is_done`
  and `test_agent_marker_expires`. Red-proof: both rendered the status and left
  `cr.help.agent.logs` in sessionStorage; now the status is gone and storage is
  cleared.
- C3 (double-click self-conflict) — `runAction` ignores a call while the same
  action is in flight and the Apply button is disabled until it settles. Test:
  P6 `test_double_click_apply_posts_once`. Red-proof: two POSTs; now one.

Commit: 0e5ae75 (Fix Setup and Help review findings). Full gate: green
(pre-commit hook ran the full suite on the committed tree).

## Ship (2026-12-25)

- Preflight review: the README describes the shipped Setup and Help behaviour; the two
  `docs/` pages are short, plain and carry no code references; nothing in the new files
  instructs an agent or reaches outside the app. The reference-app research is named
  generically.
- Generic names (skill step 2b, all three mechanical greps plus a judgment read) are clean
  over `personal/main..HEAD`, the staged files and the new docs. Nothing needed rewording.
- Branch sync: `git fetch --prune personal`; `personal/main` stayed at 2d2bfbd, the branch
  was 0 behind / 6 ahead, so no rebase was needed.
- Commits: 05bb5a1 (README + reports), 475f1cd (docs, `--no-verify`, docs-only). Final gate on
  475f1cd (base 2d2bfbd): `make check` printed `selfcheck ok`, exit 0.
- Pushed `personal worktree-setup-and-help` (branch only, never main): `git push personal worktree-setup-and-help` created the remote branch (new branch, no force).
- Primary checkout: no `help-widget-*` / `help-center-*` drafts were left behind, so nothing
  was moved or deleted.

## UI-contract follow-up (user-approved, 2026-12-25)
> "approving any follow-up with the fixes with /tracker-gap and then /branch-sync then /tracker-push and gates will run only once right before the push"

| Clause | Status |
|---|---|
| Fix the UI-contract audit findings through /tracker-gap | not discharged |
| Run /branch-sync, then /tracker-push | not discharged |
| Run the full gate only once, right before the push; between edits, run only the touched modules | not discharged |

### Follow-up additions (user, 2026-12-25)
> "also I would like to remove this edditing of help contents in that same view. That should never happen, also I would like you to update the tracker-gap and tracker-push skill for any change in functionality and behavior the 'setup and help' should be updated automatically. check with the 'tracker-refinements-ui' session update those skills on top of that session's changes"

| Clause | Status |
|---|---|
| Remove help-content editing entirely: the Edit this topic UI, the `?edit=` route, `POST /api/help/override`, `help_overrides.json` and its data note, plus the tests, README and docs that mention them. This reverses decisions 1 and 5. | discharged — removed in this change; decisions file records the withdrawal |
| tracker-gap: any change to behaviour must update Setup and Help (help_content.py plus its drift tests) in the same change | not discharged |
| tracker-push: a preflight blocker that checks Setup and Help is in step with the change | not discharged |
| Build the skill edits on top of the tracker-refinements-ui session's skills-ui-contract branch (coordinated by message) | not discharged |

## UI-contract fixes (2026-12-25)

Branch `help-ui-contract` off `personal/main` (c9b3f0e). Scope: the five
findings in `reports/help-center-ui-contract-audit.md`, fixed in this worktree
only (no subagents, no push). Touched-module runs were one process per module
with `TRACKER_AUTH`/`OR_KEY_CMD` unset; the full gate is deferred to the push.

- **F1 (primitives, HIGH) — fixed.** `ext_zzz_help.js` now builds its controls
  through `UI.button`, `UI.chip`, `UI.card`, `UI.toast` and `UI.icon` (24 call
  sites; zero `HELP.h('button')` left). Deleted `.cr-help-btn`, `.cr-help-chip*`
  and `.cr-help-undo*` from `ext_zzz_help.css`. Kept every label, data
  attribute, test hook class (`cr-help-save`, `cr-help-apply`, `cr-help-go`,
  `cr-help-ask`, `cr-help-refresh`, `cr-help-edit`, `cr-help-undo*`,
  `cr-help-chip--edited`, …), aria name and disabled/`hidden` behaviour. One
  control stays hand-built: the "Start this step" / "Open step" CTA is an
  `<a href>` (link semantics — new tab, middle-click), which `UI.button` cannot
  express because it renders a `<button>`; it now wears the shared
  `ui-btn ui-button` classes with `data-kind`/`data-size` instead of the deleted
  `.cr-help-btn` CSS. The undo bar is `UI.toast` (message, Undo action, 10 s
  timer, `role=status`); the primitive has no close-button slot, so the
  existing explicit Dismiss control is a `UI.button` icon appended to the
  toast node, keeping its `aria-label="Dismiss"` and `.cr-help-undo-close`
  hook. Tests: `test_help_screen_exec` (57), `test_help_blocks_exec` (8),
  `test_ui_modules` (26). Red-proofs: changing the nav toggle label made
  `TestHelpEditing.test_phone_nav_and_step_drawers_toggle` fail
  (`'Helpx' != 'Help'`); suppressing the undo-toast decoration made the P6
  undo test fail (no `.cr-help-undo` in the toast host). Both restored.
- **F2 (render smoke, HIGH) — fixed.** `tests/test_render_smoke.py` now injects
  a deterministic `/api/help` + `/api/help/state` fixture, mounts
  `CR.help` through `setData`/`mount`/`route`, and asserts the screen exists,
  the title and guide cards render, the panel is non-empty, and the raw
  `Context history data` label is not a visible text node. Test:
  `TestRenderSmoke.test_setup_and_help_view_renders_without_label_leak` (10
  tests in the module). Red-proof: a scoped `throw` at the top of
  `HELP.renderHome` failed the test with `UNCAUGHT Error: red-proof`; restored.
- **F3 (radius/motion literals, LOW) — fixed.** `border-radius: 0` ×2 →
  `var(--radius-none)`; the spinner's `border-radius: 50%` →
  `var(--radius-pill)`; `animation: cr-help-spin 0.9s` →
  `var(--motion-spin-duration)`, a new semantic token (`900ms`) added to
  `tokens.css` next to `--motion-pulse-duration`. No test ratchet counts these
  literals, so no ratchet number changed. Tests: `test_ui_theme` (27),
  `test_ui_modules` (26).
- **F4 (cross-view nav, MED) — false alarm, no change.** `UI.nav`/`UI.view`
  are same-document seams: the `config` nav target opens the Config *dialog*
  inside the Control Room (`CR.openConfigSection`), and `UI.view.set` switches
  the current page's classic/CR region. `HELP.goDoIt` is a cross-tab handoff —
  it opens `#config/<section>?show=<anchor>` in the named `aitracker-app`
  window so the guide can keep watching server state. Neither `UI.nav` nor
  `UI.view` can address another tab, and the `config` nav handler does not
  even forward `show`, so routing through it would break the named tab and the
  `?show=` ring. The in-app "Show in Config" path already uses the established
  `open:config` bus. Recorded; no code or test change.
- **F5 (board → help, LOW) — false alarm, no change.** `ext_cr_board.js` and
  `ext_zzz_help.js` are both `cr` in `tests/test_ui_modules.py`'s MANIFEST, so
  `CR.help.search`/`CR.help.route` are intra-module calls, not a view→view
  dependency across the Shared/Control-Room/Classic boundary. The contract
  forbids reaching into another view's DOM / crossing layers; these are
  guarded read-only calls inside one module and the module ratchets pass.
  Recorded; no code change.

Touched modules (one process each, `unset TRACKER_AUTH OR_KEY_CMD`):
`test_help_screen_exec` 57 OK, `test_help_blocks_exec` 8 OK,
`test_render_smoke` 10 OK, `test_ui_modules` 26 OK, `test_ui_theme` 27 OK,
`test_ui_primitives` 22 OK, `test_ui_widgets` 11 OK,
`test_cr_detail_regression` 9 OK, `test_page_bundle` 15 OK.

## Help-content editing removed (2026-12-25)

The user withdrew decisions 1 (editing half) and 5: help text is never editable in
the app. Removed the Edit this topic / guide / step / page-hint UI, the `?edit=`
route mode, the edited/compare markers and their CSS, `POST /api/help/override`
with its guards and body cap, `help_overrides.json` (`HELP_OVERRIDES_FILE`, the
store helpers, the `.gitignore` entries and the conventions data note), the
`apply_overrides` merge in `help_content.manifest()` (built-in text only now),
`tests/test_help_overrides.py`, the edit cases in `test_help_screen_exec.py`, and
the README/feature/design mentions. Decisions file records the withdrawal as
item 12; the removal clause above is discharged.

New tests: `?edit=1` renders the normal topic with no form/textarea/Save
(`test_edit_query_renders_the_normal_topic_without_an_editor`), no Edit control
exists on home/topic/guide/search (`test_no_edit_control_exists_anywhere`), and
`POST /api/help/override` is 404/405 (`test_help_override_route_is_gone`).
Red-proofs: a scoped temporary editor made the first fail (`1 != 0` on the Save
count); a temporary Edit button made the second fail (`1 != 0`); a temporary
200 route made the third fail (`200 not found in (404, 405)`). All three
removals restored.

Touched modules (one process each, `unset TRACKER_AUTH OR_KEY_CMD`), all OK:
`test_help_screen_exec` 51, `test_help_content` 14, `test_help_state` 9,
`test_help_blocks_exec` 8, `test_render_smoke` 10, `test_ui_modules` 26,
`test_page_bundle` 15, `test_tunnel_readonly` 40, `test_cr_routes` 41,
`test_config_cas` 6 (plus manifest consumers `test_capability_table` +
`test_cr_topsearch` 15). Full gate deferred to the push, per the contract.

## Follow-up ship prep (2026-12-25)

- Rebased `help-ui-contract` onto `personal/main` f037be2 with no conflicts and
  verified both commits: help controls use `UI.*` primitives, and help editing is
  gone (no editor, route or override file; tests assert the removal). Removed the
  last stale "editable help text" copy from the Setup and Help topic.
- `tracker-gap`: added "Setup and Help stays in step" after the UI contract, Step 4
  item 8, a Rules bullet, and the description phrase (1196 chars).
- `tracker-push`: the shared-checkout edit was refused by worktree isolation; the
  exact 1c, Rules and description text is in `reports/tracker-push-1c.md`.
- Generic-name checks over `personal/main..HEAD`: clean.
- Gates on df4ce74 (base f037be2): 8 UI modules OK (26/27/22/11/8/19/10/9), 4 help
  modules OK (14/9/51/8), and `make check` printed `selfcheck ok`.
- Pushed `personal/help-ui-contract` at df4ce74.
- Clauses discharged: tracker-gap's Setup and Help section, Step 4 item 8, Rules
  bullet and description; tracker-push 1c written for primary-checkout application;
  built-in-only help.

## Layout fixes ship prep (2026-12-25)

- Branch `help-layout-fixes`, HEAD b87a56f ("Add layout rules to tracker-gap"),
  base `personal/main` 09352bd (branch already rebased onto it; no further sync
  needed). The layout push-blocker text for `tracker-push` step 1d is in
  `reports/tracker-push-1c.md` (shared-checkout edit still refused by worktree
  isolation) and names `test_help_screen_exec`, `test_models_ui` and
  `test_help_blocks_exec`.
- Gate on b87a56f (base 09352bd), `node` present (v26.15.0):
  - UI contract modules, one process each — all OK: `test_ui_modules` 26,
    `test_ui_theme` 27, `test_ui_primitives` 22, `test_ui_widgets` 11,
    `test_ui_nav` 9, `test_uistate` 19, `test_render_smoke` 14,
    `test_cr_detail_regression` 9, `test_ui_control_classes` 2.
  - Screenshot gate (step 1b, every changed surface seen in both palettes): server
    on :8796; Playwright (chromium, headless) loaded the page with
    `waitUntil: 'domcontentloaded'` (the page polls every 2s so `networkidle`
    never settles — load state used as the skill allows). Captured Setup and Help
    (light + dark) and Config → Interface (light + dark); all controls are the
    shared primitives (UI.segmented, slider, toggle, buttons) and read correctly
    in both palettes. Scroll check at 1280/900/600px: `.cr-help-main` and
    `.cr-help-nav` each scroll independently and reach their last item; the
    Config dialog is `overflow-y: auto` (783 > 750). No control unlooked at.
  - Help modules, one process each — all OK: `test_help_screen_exec` 53,
    `test_help_blocks_exec` 9, `test_help_content` 14, `test_help_state` 9,
    `test_models_ui` 63.
  - `make check`: first run flagged `tests.test_agent_map` (1/256 modules);
    that module passes alone on this HEAD (54 OK) and on clean `personal/main`
    09352bd in a scratch worktree (54 OK) — load-sensitive flake, not a real
    failure. Immediate re-run printed `selfcheck ok`.
- Pushed `personal/help-layout-fixes`. Not pushed to `main`.
