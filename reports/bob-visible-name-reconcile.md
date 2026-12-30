# Bob visible-name — review reconciliation

Branch `chore/bob-visible-name` @ `baf0c57` (base `personal/main` 4f0f667), worktree
`.claude/worktrees/bob-visible-name`. Handed over by session bob-rename-e7 (stopped).

Reviews (all in primary checkout `reports/` unless noted):
- opus (sweep + guard logic): `bob-visible-name-review-opus.md` — 11 findings
- sonnet (runtime strings): `bob-visible-name-review-sonnet.md` — 3 findings
- fable (docs/skills/packaging): `bob-visible-name-review-fable.md` — 7 findings + 1 flag
- opus-spa (from session bob-references, worktree `reports/`): `bob-visible-name-review-opus-spa.md`

## Contract (handover goal, verbatim headline)
> "How have we missed this where in the title bar it still shows tracker, try to find similar gaps or
> places across the entire thing; also why do we still have the github repo in the old name"
> + user 2026-12-30: "for the name sweep in the update and restart and other places everywhere please
> have the bare name reference as well 'tracker'"
> + user this session: "run some adversial reviews with sonnet, opus and fable and try to find missing
> items … places where logically it should be 'bob' but we have a stale name"

| Clause | Status |
|---|---|
| 1 No visible "tracker"/old name | NOT discharged — findings below |
| 2 Repo `example-user/bob`, links updated | Discharged (remote + 0 old URLs, verified by haiku check) |
| 3 Bare "tracker" in check-and-sweep + repo guard | Partly — guard has a blind spot (M4), check leaks line text (H1) |
| 4 Landed via /bob-push after one green full gate | Not yet |

## Verdict table

| # | Finding | Verdict | Fix (cut to size) |
|---|---|---|---|
| O-H1 | `_c_bare_name` copies line text into Setup row/CLI (rule-6 exception: "never a line's text"); short secrets leak | **confirmed** | Title = `<file>:<n> mentions the old name`; delete `_snippet` + `_SECRET_*`; test asserts no line text (with the `-pS3cretPw1` case) |
| O-M1 | bare check re-reads files counted against the 2 MiB cap → later report silently dropped | confirmed | per-run text memo (a dict on the run context) so a second read is free; one starvation test |
| O-M2 | `<repo>/.claude/launch.json` (`"name": "tracker"`) never bare-scanned | confirmed | add to bare paths; test |
| O-M3 | launch-json fix command has literal backspace instead of `\b` (pre-existing) | confirmed | raw string; assert in existing test |
| O-M4/M5 | guard's comment strip hides 902 lines of ext_cr_detail.js; allowlist passes any `"Tracker"`; skips template literals | confirmed | **cut**: no JS tokenizer — scan the WHOLE text of `bob/web/**` (js/css/html, comments included, they ship in the page) for bare `tracker`, allowlist exact kept literals |
| O-L1 / S-6 | guard doesn't cover served HTML or `bob/*.py` visible strings | confirmed | guard also scans `page.build_page()` output, login + deeplink pages, and `bob/**/*.py` string literals via `tokenize` (docstrings excluded), exact allowlist |
| O-L2 | untested scan places | overstated | add only rules/*.md, git config, skill dir tests; skip cap/repo-skip |
| O-L3 | `unittest.main()` mid-file | confirmed | move to end |
| O-L4 / F7 | bob-gap / bob-push wording lacks "whole word, bare 'tracker' included" | confirmed | edit both SKILL.md |
| O-L5 | document no-dismissal / 50-cap / memory scope | confirmed (doc only) | in commit message + sweep report; no PR here |
| S-1/2 | `TRACKER_LINE_PREFIX = "[ai-tracker note] "` value is typed into terminals and shown in the UI | **needs user** — handover KEEP list names it; changing it needs legacy-prefix recognition in providers/claude.py | pending decision Q1 |
| S-3 / X1 | `models.py:2115` "the tracker can sync" | confirmed | "Bob can sync"; assert in test_models_write |
| S-4 | rename_sweep titles "remote … still points at ai-tracker" (1202), "uv tool ai-tracker is installed" (1330) | **false alarm** — they name the old thing literally (the remote URL / uv tool really are called ai-tracker) | no change |
| S-4b / X2 | rename_sweep reasons 754 "edited since the tracker wrote it", 776 "not a tracker-managed wrapper", ~1551 | confirmed | "Bob" |
| F1 | fix-flags skill says "session tracker app", "# Fix tracker flags", resolve.py "claude-tracker project root" | confirmed | → Bob |
| F2 | `docs/{design,features}/tracker-improvements.md` names kept on a false premise (no links) | confirmed | `git mv` → `bob-improvements.md` |
| F3 | README:280 vs :282 palette name inconsistent | confirmed | keep id `tracker`, say it's shown as "Bob" |
| F4 | `hooks/drain-notes.py:119-120,125` "the tracker" in drain.log | confirmed | → Bob |
| F5 | `hooks/pre-commit` legacy `tracker.py` branch | overstated — not visible text, dead legacy branch | no change; note it |
| F6 | guard skips `bob/web/*.css` | confirmed | covered by whole-text scan (O-M4) |
| F-flag | `.claude/rules/conventions.md` exception texts say "the tracker" ~20× | **needs user** — verbatim grants | pending decision Q2 |
| SPA-T1 | no test pins `" · Bob"` tab title | confirmed | covered by whole-text guard + one explicit assertion on app.js |
| SPA-C1/C2 | stale `" · tracker"` comment ext_vt.js:4365, tests/test_term_vt_client.py:1967 | confirmed | → `" · Bob"` |
| SPA-C3 | comments say "tracker" in web files | confirmed (web: shipped) | fix web comments via the guard; Python comments/docstrings = decision Q3 |
| SPA-C4..C7 | "dashboard" noun, terminal tab title, popup title, deeplink title format | false alarm / cosmetic | no change |

Missed by all reviewers: none named yet — the new whole-text + tokenize guard is the net for that.

## Pending user decisions
- Q1: change `TRACKER_LINE_PREFIX` value to `"[bob note] "` (keep recognising the old prefix in transcripts)?
- Q2: rewrite "the tracker" → "Bob" inside conventions.md exception texts (wording only)?
- Q3: also rename "tracker" in Python comments/docstrings (not user-visible; larger diff)?

## Apply plan
- Agent A (sonnet): `bob/rename_sweep.py` + `tests/test_rename_sweep*.py` — O-H1, O-M1, O-M2, O-M3, O-L2 subset, S-4b.
- Agent B (sonnet): guard rewrite in `tests/test_bob_rename.py` + everything it flags outside rename_sweep.py
  (models.py, web comments, ext_vt.js, test_term_vt_client.py) + F1, F2, F3, F4, O-L3, O-L4.
- Then: affected modules → one full gate → /bob-push (parallel-landing rules).

## Applied (agent A) — `bob/rename_sweep.py` + `tests/test_rename_sweep.py`

- O-H1: `_c_bare_name` title is now `"<file>:<n> mentions the old name"`; deleted `_snippet`,
  `_SECRET_KV_RE`, `_SECRET_LONG_RE`, `_SNIPPET`. Skill-folder title keeps the path name only.
  Test asserts the exact title and that `restart the` / `S3cretPw1` appear nowhere in the report.
- O-M1: `_read_text_once(path, roots)` memo on `roots._texts`, reset in `check()`; used by
  claude-md, shell-profile, git-remote, launch-json and bare-name. Starvation test
  (`test_bare_name_does_not_starve_launch_json`) proves the later launch-json report survives.
- O-M2: `<repo>/.claude/launch.json` added to `_bare_paths` (exempt from the repo-source skip);
  test proves `bare-name:<path>:1` is reported, class `user`, file untouched by sweep.
- O-M3: launch-json command is a raw string (`\b` literal); existing test asserts
  `s/\baitracker\b/bob/g` and no `\x08`.
- O-L2 subset: tests added for `rules/*.md`, `.git/config` and a `tracker` skill dir.
- S-4b: `not a tracker-managed wrapper` → `not a Bob-managed wrapper` (the two
  "edited since Bob wrote it" strings were already Bob in the base).
- Red/green proof: reverting the H1 title made
  `test_bare_old_name_is_reported_with_file_line_never_edited` fail (line text returned);
  reverting the raw string made `test_user_launch_json_command_and_file_untouched` fail
  (`\x08` back in the command). Both restored green.
- Modules (each in its own process): `tests.test_rename_sweep` 40 OK,
  `tests.test_rename_sweep_edit` 21 OK, `tests.test_health` 22 OK.

## Applied (agent B)

Guard rewrite + non-sweep fixes, in worktree `.claude/worktrees/bob-visible-name` (uncommitted).

- `tests/test_bob_rename.py`: `VisibleNameGuardTests` rewritten — whole-text scan of `bob/web/**`
  (js/css/html, comments included, vendor too), `page.build_page()` + `server.login_page()` +
  `deeplink.error_page()`, `bob/**/*.py` string literals via `tokenize` with docstrings excluded,
  `bob/help_content.py`, README (only the Upgrading section exempt) and
  `.claude/skills/{bob-gap,bob-push,bob-add-contributor,fix-flags}/SKILL.md` when present.
  Allowlist = 34 exact literals, each with a reason (stored keys, palette-id contexts, enums,
  on-disk contracts, seq tracker, name-check wording, generic "issue tracker"). `unittest.main()`
  moved to the end. Explicit `" · Bob"` app.js assertion + deep-plant / kept-literal self-tests.
- Fixed: `bob/models.py:2115` "Bob can sync" (asserted in `tests/test_models_write.py`),
  `bob/web/ext_vt.js:4365` + `tests/test_term_vt_client.py:1967` comments, app.js /
  ext_cr_detail.js / ext_cr_dialogs.js comments ("Bob"), F1 fix-flags SKILL.md + resolve.py,
  F2 `git mv` both `tracker-improvements.md` → `bob-improvements.md` (no tracked links),
  F3 README palette wording (id `tracker` shown as "Bob"), F4 `hooks/drain-notes.py` log strings,
  O-L4/F7 bob-gap wording ("whole word, bare 'tracker' included"). `bob-push/SKILL.md` got the same
  wording in the primary checkout (gitignored, outside git, per review L4).
- `PENDING_OTHER_AGENT` (temporary, in the guard): `"edited since the tracker wrote it"` — prose in
  `bob/rename_sweep.py` (primary lines 754/1551) owned by the sweep agent. Also theirs:
  `"not a tracker-managed wrapper"` (primary:776; hyphenated, not a guard hit).
- Red proof: restored `document.title=title+" · tracker"` in app.js and planted
  `el.title = "Open in the tracker";` at ext_cr_detail.js:750 → guard failed
  (`test_app_js_sets_the_bob_tab_title` + `test_no_bare_old_name_in_user_visible_text`); restored →
  17/17 OK.
- Modules (each own process, auth env unset): test_bob_rename 17 OK, test_models_write 30 OK,
  test_term_vt_client 281 OK, test_ui_modules 26 OK, test_selfcheck 17 OK, test_integration 137 OK.

## Round 2 — user decisions (2026-12-30, verbatim)
- Q1 note prefix: "1, show me whats there already for the old note in this machine" → change to "[bob note] ", keep old recognised. Scan: 314 lines / 73 transcripts (Dec 16–30), notes.json 5 entries (no prefix), drain hook in ~/.claude/settings.json points at …/ai-tracker/hooks/drain-notes.py.
- Q2 conventions wording: "1, make the update and restart button does that too!" (tracked file → arrives via the merge)
- Q3 comments/docstrings: "2, make sure the update and restart button does this as well" → rename now in this branch.
- Q4 bare hits in user files: "2, make sure the `update and restart` button does this as well" → sweep auto-edits clear cases (new exception text needed).
- Repo rename: "can you also rename the repo folder and update the github repo with this name 'bobthebuilder'?" → scope "Repo + folder only" (app/package/command stay Bob/bob); GitHub example-user/bob → example-user/bobthebuilder.
- Folder: "which I hope would rename the current folder where it is being installed and cloned, if not then make sure that update and restart button extends and does that even"
- Sessions: "make sure the runbook or anything you should update your claude and everything such that all the sessions running for this app, gets it and doesnt loose cause of the name migration" — HARD REQUIREMENT: no running or resumable Claude session, memory, hook or skill for this app is lost by the folder move.

Plans in flight: reports/bob-visible-name-plan-r2.md (Q1–Q4), reports/bob-folder-rename-plan.md (folder + GitHub), research reports/bob-folder-rename-claude-sessions.md.

## Round 2 approvals (2026-12-30, verbatim)
- Claude projects folders: "Move them + leave symlink (Recommended)" → supersedes the folder plan's memory-only link: mv each …ai-tracker… slug dir to its …bobthebuilder… name, old name left as a symlink; transcripts never edited; Bob dedupes by realpath. New exception text needed.
- Live sessions: "Rename anyway (Recommended)" (plan D2).
- Which folders: "nothing which already has bob, bobthebuilkder is the repo and git repo name" → read as: rename a checkout to `bobthebuilder` only when its name contains no "bob" (i.e. `ai-tracker`); a folder already named `bob`/`bobthebuilder`/anything with bob is left alone. Supersedes plan D1.
- Plans: "Approve both plans" (bob-visible-name-plan-r2.md + bob-folder-rename-plan.md, with the overrides above).

## Applied (Q4)

> *"Exception (old-name rewording in Claude instruction files, user-requested 2026-12-30: "2, make sure the `update and restart` button does this as well"): the `rename_sweep` SWEEP — same thread, gating, lock and re-lstat as the stale-name exception, and never in a linked worktree, a `.claude/worktrees/` checkout or a temp root — may additionally rewrite `~/.claude/CLAUDE.md` and `~/.claude/rules/*.md` (≤ 50 files), and no other file, replacing the whole word `tracker` (any case, never part of a hyphenated, dotted or underscored name) with `Bob` only where `rename_sweep._name_plan` classifies the mention as clear: outside fenced code blocks, inline code spans, URLs, paths, quoted words and `name:`/`name=` pairs; not after `a`, `an`, `any`, `another`, a possessive, `this`, `that` or a qualifier noun such as `issue`, `bug`, `time` or `habit`; preceded by `the` or by nothing; and either followed by `app`, `dashboard`, `server`, `UI`, `page`, `tab`, `service`, `config`, `settings` or `process`, or on a line that also names `ai-tracker`, `aitracker`, `Bob`, `bob-gap`, `bob-push`, `bob-add-contributor`, `make serve`, `python -m bob`/`aitracker` or port 8787/8790; plus the exact phrase `AI Session Tracker`. A preceding `the` is dropped unless one of those nouns follows, and a possessive `'s` is kept. Every other mention, and every mention in a shell profile, the fish config, `<repo>/.git/config`, `<repo>/.claude/launch.json` or a skill folder name, stays a report-only Setup item naming the file and line, never the line's text. The write uses the user-file exception's rails (regular file owned by this user with one link, never through a symlink, only when the result differs, same-directory temp renamed over the original after re-checking it did not change), with its own backup `<file>.bob-name-bak-<timestamp>` (`O_EXCL|O_NOFOLLOW`, mode `original & 0600`, at most one per file) and its own edit-once key `bare-edit:<path>` in `bob/rename_sweep.json`: a file this rail edited once is never edited by it again, and text the user restores stays report-only. When the same sweep has just rewritten that file's skill tokens, it re-checks the file and may make this edit in the same run. Each write is one stderr line naming the path, the replacement count and the backup name, never the text. No outbound network call is added."*

## Applied (Q1)
- `bob/util.py`: `TRACKER_LINE_PREFIX = "[bob note] "`; `LEGACY_LINE_PREFIXES = ("[ai-tracker" " note] ",)`; `LINE_PREFIXES`; `is_bob_line` and new `strip_line_prefix` recognise both.
- `bob/providers/claude.py:3736`: `strip_line_prefix(...) or ""` (old slicing left `note] …` on legacy lines); import swapped to `strip_line_prefix`.
- `bob/term_notes.py:97`: `_seen` accepts any `LINE_PREFIXES + text` (late confirm across the restart); typing stays on the new constant.
- Tests: new `test_legacy_prefix_is_still_a_bob_line`, `test_legacy_prefix_note_keeps_ledger_provenance` (test_tracker_lines), `test_late_confirm_accepts_the_legacy_prefix` (test_term_notes), `test_old_note_prefix_is_only_recognised_never_typed` (test_bob_rename); selfcheck + integration pins; mechanical `[bob note] hello` literals; test_plans legacy cases via `LEGACY_LINE_PREFIXES[0]`.
- Red proofs: is_bob_line revert → tracker_lines + test_tracker smoke red; claude.py `[11:]` revert → provenance KeyError; `_seen` revert → late-confirm red; constant revert → integration pin red; old literal planted in term_notes.py:130 → guard red. All restored.
- Final modules (own processes, auth env unset): test_tracker_lines 22, test_term_notes 98, test_plans 74, test_drain_hook 6, test_selfcheck 17, test_bob_rename 18, test_tracker 31, test_integration 137 — all OK.

## Applied (Phase 2)

Worktree `.claude/worktrees/bob-visible-name` (uncommitted). Implements
`reports/bob-folder-rename-plan.md` with the user's overrides: rename only a checkout whose folder
name contains no "bob" (case-insensitive); move Claude project slug folders and leave symlinks; rename
with live sessions; GitHub/remote target `example-user/bobthebuilder`; README/docs/pyproject links.
`bob/update.py` is unchanged; `git worktree repair` never gets `--relative-paths`; `~/.claude.json`
is report-only; the rename runs before the bind and re-execs from the new path.

- `bob/folder_rename.py` (new): `plan` / `rename` / `run_at_start` / `status` / `run_cli`; two-rename
  sequence with rollback, relative compat symlink, `bob/folder_rename.json` ledger (0600), 5-failure
  pause, `_reexec` maps `orig_argv` + `PYTHONPATH`, `run_at_start` called from `server.run()` before
  `_auto_migrate_state`, CLI `--rename-folder [--check]`. `default_roots()` is None under a test run.
- `bob/rename_sweep.py`: old roots from the ledger (`from`/`logical_from`, absent or symlink to this
  checkout) plus `<parent>/ai-tracker` and `<parent>/bob`; `_c_moved_root` generalised; `_old_config_paths`
  gains `<old>/bob/config.json`; `projects-slug` is now a real move + symlink (never copy/merge, existing
  target reported); new `worktree-repair` (no `--relative-paths`, ≤100 paths/call, pending lock), new
  `settings-hook` (exact `<old>/hooks/drain-notes.py` only, JSON-validated, `_safe_rewrite` rails), new
  `skill-relink`, new report-only `old-root` and `claude-json-projects`, `uv-tool` reads the `bob`
  receipt; `_new_remote_url` maps `ai-tracker` (any owner) and `example-user/bob` → `bobthebuilder`, edits
  `personal` or the branch's tracked remote.
- `bob/providers/claude.py`: `_project_files()` dedupes `PROJECTS/*` by realpath; every glob (list,
  paged, search, cwds, index, find) uses it so a real slug dir + its old-name symlink lists a session
  once. Test in `tests/test_provider_index.py`.
- `bob/schedule.py`: a `WorkingDirectory` that is a symlink resolving to this checkout counts as drift
  for both the server and pending jobs, so the existing install paths repoint the plist.
- `bob/server.py`, `bob/cli.py`, `bob/config.py`, `.gitignore`: hook, imports, `FOLDER_RENAME_FILE`,
  ignore. `bob/health.py`: `folder-rename` Setup row (ok when done/skipped; command when refused).
- README clone URL, `pyproject.toml` `[project.urls]`, `docs/terminal-tiers-build-log.md` and the
  `bob/help_content.py` Update topic now say `example-user/bobthebuilder` / `bobthebuilder`.
- Tests: new `tests/test_folder_rename.py` (7), new cases in `tests/test_rename_sweep.py` (moved root
  with ledger + symlink, slug move + symlink, existing slug target skipped, worktree repair argv,
  settings hook repoint + non-JSON refusal, remote target + tracked remote), `tests/test_service_watch.py`
  (symlinked WorkingDirectory for server + pending), `tests/test_provider_index.py` (dedupe),
  `tests/test_health.py` (folder-rename row), `tests/test_bob_rename.py` (README/pyproject/link guard).

### Conventions exception drafts (verbatim; apply in the later conventions step)

> *"Exception (checkout folder rename, user-requested 2026-12-30: "make sure that update and
> restart button extends and does that even"): `bob/folder_rename.py` — and only it — may rename
> this checkout's directory `<parent>/<name>` to `<parent>/bobthebuilder`, where `<name>` is the
> basename of the checkout's realpath and contains no `bob` (case-insensitive); a checkout already
> named `bob`, `bobthebuilder` or anything containing `bob` is never renamed. It runs only from
> `bob/server.py` `run()` at process start, after `adopt_inherited` and before
> `_auto_migrate_state`, the bind and any thread or worker, or from the CLI
> `python3 -m bob --rename-folder`; never from a request handler, a poll, a thread, the pending
> job, a test run, on Windows, or when `BOB_FOLDER_RENAME=0`. It renames only when
> `<repo>/.git` is a directory and `git -C <repo> rev-parse --show-toplevel` (read-only, 10 s)
> is the checkout; the checkout is not under `.claude/worktrees/`, a temp root,
> `~/Library/Mobile Documents` or `~/Library/CloudStorage`; `<parent>/bobthebuilder` does not
> exist, not even as a symlink; `<parent>` is this user's and writable; no `index.lock` exists in
> `<repo>/.git` or `<repo>/.git/worktrees/*`; no port file under `<repo>` names a port accepting
> a loopback connection; this process runs with `--service` or no `com.bob.server.plist` for this
> checkout exists; and the ledger is not paused. It first creates the relative symlink
> `<parent>/.bobthebuilder-link-<pid>` → `bobthebuilder`, then `os.rename`s the directory, then
> `os.rename`s that link onto the old path, which stays a permanent symlink to the new directory;
> if the second rename fails it renames the directory back and removes the link. It never copies,
> deletes or overwrites a directory and never removes the compat symlink. It writes only the
> app-owned, gitignored `bob/folder_rename.json` (0600, via `store._update_json`; paths and error
> codes only), then `os.chdir`s into the new path and re-executes the same process
> (`os.execv(sys.executable, argv)`) with every argv element and `PYTHONPATH` entry that starts
> with the old path rewritten to the new one and fds ≥ 3 marked close-on-exec through
> `update._cloexec_all()`; a failed exec leaves the process running. A refusal writes only the
> ledger and is retried at the next start; after 5 failed renames (not refusals) it pauses and
> Setup shows the manual commands. No outbound network call is added."*

> *"Exception (post-rename repairs, user-requested 2026-12-30: "make sure that update and restart
> button extends and does that even"): the `rename_sweep` SWEEP — same thread, gating and lock as
> the stale-name exception — reads the old checkout path only from `bob/folder_rename.json`
> (`from` / `logical_from`, when its `to` is this checkout and the old path is absent or a symlink
> resolving to it), plus the historical `<parent>/ai-tracker` and `<parent>/bob` spellings, and may:
> (a) rewrite `cwd` values in `bob/last_terms.json` and `bob/mix.json` `sessions` that start with
> the old path; (b) re-bake created wrappers naming `<old>/bob/config.json` through
> `models._upgrade_created()` under its guards; (c) while holding `update._pending_lock()`
> (non-blocking; skip when busy) run `git -C <repo> worktree repair <path>...` (never
> `--relative-paths`, at most 100 paths per call, 60 s, `update._git_env()`), passing each
> existing path `git worktree list --porcelain` reports, with an old-path prefix mapped to the
> new one — git then writes only `.git/worktrees/*/gitdir` and each listed worktree's `.git`
> file; (d) replace a `~/.claude/skills/<name>` symlink whose target starts with the old path by
> one to the same path under the new checkout, when that target holds a `SKILL.md` (made beside
> it, then `os.replace`d); (e) in `~/.claude/settings.json`, replace only occurrences of
> `<old>/hooks/drain-notes.py` with `<repo>/hooks/drain-notes.py`, under the user-file write guards
> of the stale-name rename exception (backup, `O_EXCL|O_NOFOLLOW`, re-check, edited once) and only
> when the result parses as JSON; (f) in `~/.claude/projects`, for every entry whose name is the
> slug of the old checkout path or starts with `<old-slug>--claude-worktrees-`, rename the real
> directory to the matching new-path slug and leave the old name as a symlink to the new name: a
> relative symlink is created beside the directory and `os.rename`d onto the old name, the move is
> rolled back if that second rename fails, only a real directory owned by this user is moved, a
> new name that already exists is skipped and reported, and nothing is copied or merged — the real
> directory must carry the new name because a symlink in the other direction breaks `--resume`
> (anthropics/claude-code#98899), duplicate session ids break `--resume`, and transcripts are never
> edited. `bob/providers/claude.py` dedupes `PROJECTS/*` by realpath so the old symlink and the new
> directory never list a session twice. The git-remote edit applies to `personal` or the remote
> the current branch tracks, and replaces a final `ai-tracker` segment, or `example-user/bob`, by
> `bobthebuilder`. Every other file naming the old path (shell profiles, `~/.claude.json`,
> `~/.claude/CLAUDE.md`, rules, `.claude/launch.json`, the uv receipt) is report-only. No outbound
> network call is added beyond the existing `git ls-remote` check."*

Amendments to existing texts (same later step):
- stale-name rename exception: "`git -C <repo> remote set-url personal <url>` with the `ai-tracker`
  repo segment replaced by `bob`" → "… set-url `<remote>` … replaced by `bobthebuilder`"
  (`<remote>` = `personal` or the current branch's tracked remote; the old `example-user/bob` is
  replaced too).
- service-watch exception: after "It repairs only a job whose plist `WorkingDirectory` is this
  checkout's root" add "(a `WorkingDirectory` that is a symlink resolving to this checkout counts,
  and is drift)".
- `CLAUDE.md` "App-owned state": add `folder_rename.json` (0600, gitignored, not in
  `_STATE_FILES`), and note the checkout-folder rename/compat symlink.

### Verification (Phase 2)

Each affected module in its own process with `unset TRACKER_AUTH BOB_AUTH OR_KEY_CMD;` (all OK):
`test_folder_rename` 7, `test_rename_sweep` 48, `test_rename_sweep_edit` 27, `test_health` 23,
`test_bob_rename` 21, `test_bob_update_bridge` 35, `test_selfcheck` 17, `test_service` 38,
`test_service_watch` 23, `test_pending_schedule` 40, `test_provider_index` 9,
`test_help_content` 15, `test_help_state` 9, `test_help_screen_exec` 53,
`test_bundle_runtime` + `test_page_bundle` 18. Broader: `test_list_paging` 12 OK, and the
remaining sweep of index/search/session/update/pending modules run separately (results in the
session log).

Red→green proof (each mutation made, the named test observed RED, then the file restored):
- compat symlink step (`os.rename(tmp, old)` removed) → `test_renames_and_leaves_relative_symlink` FAIL.
- `bob`-name skip disabled → all four `test_names_containing_bob_are_never_renamed` cases FAIL.
- target-exists refusal disabled → `target-dir` + `target-link` subtests FAIL.
- `.git`-file, `.claude/worktrees`, `index.lock`, live-port and service-owner refusals each disabled
  → the matching `test_refusals_leave_the_directory_alone` subtest FAIL.
- rollback removed → `test_second_rename_failure_rolls_back_and_pauses` FAIL/error.
- argv mapping removed → `test_reexec_maps_argv_and_pythonpath` FAIL.
- server hook call removed → `test_server_run_renames_before_migration_and_bind` FAIL
  (`['migrate','bind']` vs `['folder','migrate','bind']`).
- slug old-name symlink step removed → `test_projects_slug_moves_real_dirs_and_leaves_symlinks` FAIL.
- slug target-exists guard removed → `test_projects_slug_existing_target_is_skipped_and_reported` FAIL
  (item became `auto`).
- `--relative-paths` added to the repair argv → `test_worktree_repair_argv_uses_mapped_paths_without_relative` FAIL.
- settings hook replacement made a no-op → `test_settings_hook_repoints_only_the_exact_command` FAIL.
- remote target changed back to `bob` → `test_remote_target_and_tracked_remote` FAIL.
- symlink-WorkingDirectory drift removed from both watch paths → both
  `test_symlinked_working_directory_is_drift_*` FAIL (install called 0 times).
- realpath dedupe removed from `_project_files` → `test_claude_listing_dedupes_symlinked_project_dirs`
  FAIL (2 != 1).

Broader regression modules (own processes, same env): `test_list_paging` 12, `test_index_search` 27,
`test_search_entrypoints` 3, `test_session_isolation` 53, `test_integration` 137, `test_update` 18,
`test_update_routes` 10, `test_pending_tick` 22, `test_pending_clean` 28 — all OK. `test_rename_sweep`
is now 49 (skill-relink case added) and `test_health` 23.

Post-refactor re-run (same modules, own processes): all OK.

## Applied (Phase 3)

`.claude/rules/conventions.md` + `CLAUDE.md` only, in worktree `.claude/worktrees/bob-visible-name`
(uncommitted). Added verbatim to rule 6: the Q4 old-name-rewording exception (from this file) and the
Phase 2 checkout-folder-rename and post-rename-repair exceptions (from this file), inserted after the
user-file exception. Also applied the Q4 plan's wording amendments (per-rail backup / edit-once, plural
"user-file exceptions", rail-prefixed edited paths), which the drafts rely on.

Superseded/amended in the same edit:
- stale-name rename exception: `git -C <repo> remote set-url personal <url>` / `ai-tracker` segment →
  `bob` is now `set-url <remote> <url>` / `ai-tracker` segment → `bobthebuilder`, with `<remote>` =
  `personal` or the branch's tracked remote and the old `example-user/bob` replaced too.
- service-watch exception: after "It repairs only a job whose plist `WorkingDirectory` is this checkout's
  root" added "(a `WorkingDirectory` that is a symlink resolving to this checkout counts, and is drift)".
- `CLAUDE.md` "App-owned state": added `folder_rename.json` (0600, gitignored, deliberately not in
  `_STATE_FILES`, written by `bob/folder_rename.py`) and the checkout-folder rename/compat symlink note.
- Q2 reword: 42 replacements (`the tracker` → `Bob`, `a tracker terminal/pane` → `a Bob …`,
  `tracker-created` → `Bob-created`, `tracker's` → `Bob's`) in conventions.md; no bare `tracker` existed
  in CLAUDE.md prose, and its worktree wording names no old repo. Kept: `<repo>/dist/tracker.py` and the
  quoted user phrase "from the tracker app config itself, in the models section".

Hit count (`git grep -nIiwE 'tracker'` semantics, whole-word, case-insensitive): 69 before (committed
files) → 32 after (5 of the 32 are literal old-name references inside the new exception texts). Remaining:
legacy `ai-tracker` paths/logs/uv receipt/`ai-tracker` repo segment and `.ai-tracker.bak` (lines
17, 18, 38, 52, 67, 68), old `tracker-gap`/`tracker-push`/`tracker-add-contributor` skill names/tokens
(25, 27, 29, 30), `<repo>/dist/tracker.py` (18, plan keep), the Q4 literal word `tracker` and exact old
product phrase `AI Session Tracker` (50, both are the text the rail matches, not the app), and the quoted
user phrase at 61 (plan keep). No `tracker-created`, `tracker's` or prose `the tracker` remains.

Draft-vs-code mismatches (text left as drafted, not invented):
- Q4 anchor says `python -m bob`/`aitracker`; `_NAME_ANCHOR_RE` is `python3? -m (?:bob|aitracker)`, so
  `python3 -m` is also an anchor.
- Q4 says every other mention (incl. a skill folder name) is a Setup item "naming the file and line";
  `_c_bare_name` gives a skill folder no line number (it is a directory name, not file content).
- Folder draft says "no port file under `<repo>` names a port accepting a loopback connection";
  `folder_rename.plan` checks only `bob/port`, `aitracker/port` and `dist/port`.
- Folder draft says the ledger holds "paths and error codes only"; `folder_rename` also stores state,
  timestamps, failure count and reason (no secrets).
- Post-rename (d) says a `~/.claude/skills/<name>` symlink "whose target starts with the old path";
  `_c_skill_relink` only relinks targets under `<old>/.claude/skills/` and requires `SKILL.md` in the new
  target.
- Post-rename (a) says cwd values "that start with the old path"; `_c_moved_root` additionally requires
  the mapped new path to be an existing directory.
- Post-rename (b) says `_old_config_paths` gains `<old>/bob/config.json`; it also adds
  `<old>/aitracker/config.json`.

Verification: `git diff --check` clean; inserted paragraphs re-extracted and compared word-for-word to
the drafts (all three true). Tests: `unset TRACKER_AUTH BOB_AUTH OR_KEY_CMD; python3 -m unittest
tests.test_bob_rename` → 21 tests OK. `grep -rl conventions tests/` lists 17 files but every reference
is a comment/docstring; no test opens `.claude/rules/conventions.md`, so there is no conventions-reading
test to run.

### Applied (Phase 4) — Q3 comments and docstrings

- Hit count (`git grep -nIiwE 'tracker' -- bob tests scripts hooks`): **1200 before, 1116 after**.
  The remainder is the KEEP list (keys/classes/env names/identifiers, `seq tracker`, `issue tracker`,
  palette id, `tracker-*` skill dirs, user quotes). Edit list: `reports/bob-visible-name-q3-edits.md`
  (83 literal rows across 31 files; 29 `.py` + `bob/web/ext_cr_detail.js` +
  `tests/fixtures/render_smoke/dom_shim.js`).
- Code-unchanged proof (`/private/tmp/claude-501/s/763579857901/scratchpad/verify_comment_only.py`):
  for every changed `.py`, `ast.dump` of `HEAD:<path>` vs the working copy with module/class/function
  docstrings blanked is identical; for the two `.js` files, `//`/`/* */` comments and whitespace
  stripped is identical. **All 31 files OK — comments/docstrings only.**
- Modules (own process each, `unset TRACKER_AUTH BOB_AUTH OR_KEY_CMD;`), all OK:
  `test_agent_cli_jobs` 49, `test_agent_cli_outside` 9, `test_bob_update_bridge` 35,
  `test_cr_registry_fields` 62, `test_integration` 137, `test_login_session_cleanup` 14,
  `test_models` 90, `test_models_write` 30, `test_pending_clean` 28, `test_rename_sweep` 49,
  `test_selfcheck` 17, `test_title_note` 11, `test_title_sync` 12, `test_wrapper_health` 48,
  `test_bob_rename` 21, `test_ui_modules` 26.

## Review r2 reconciliation (opus x2 on af249ff..69253a7)
Reports: reports/bob-visible-name-review-r2-folder.md, reports/bob-visible-name-review-r2-prefix.md.

| # | Finding | Verdict | Fix |
|---|---|---|---|
| F-H1 | slug move runs later on the sweep thread; a claude started in the new folder first creates the new slug → permanent split | confirmed (breaks req b) | move the slugs inside folder_rename.rename() right after the compat link, before bind; sweep stays the retry; grant text updated |
| F-M1 | linked worktree gets a red Setup row + harmful `mv` command | confirmed | non-main checkout = silent skip |
| F-M2 | settings.json hook re-edited after user revert | confirmed | consult edited-paths record like _c_claude_md |
| F-M3 | CHECK grant omits new reads; ~/.claude.json read up to 8 MiB | confirmed | correct the grant text (same 8 MiB cap the MCP data note already allows); list the new reads |
| F-M4 | runbook rollback leaves slugs/hook/skill links on the missing path | confirmed | runbook rollback steps |
| F-M5 | ~/.claude.json command misses worktree keys | confirmed | include every key starting with the old path |
| F-L1..L8 | substring match, double reads, BOB_FOLDER_RENAMED leak, uv command, pending worker not paused, crash recovery, health text, _reexec mapping | confirmed, low | apply the report's designed fixes; L2 only if small |
| F-U1 | does the old-slug symlink count as a second project in cross-project `--resume <id>` (→ not-found)? | unproven, matters | probe with a scratch CLAUDE_CONFIG_DIR before shipping |
| Phase3 mismatches (7) | code does more than the grant says | confirmed | correct the TEXT, per the report's exact wording |
| CLAUDE.md:35 | "one sanctioned git write" is false | confirmed | report's corrected bullet |
| P-M1 | auto-edit rewrites "Jira is the tracker we use, Bob is…" | confirmed (breaks req e) | require noun AND anchor; update grant; 7 repro lines as tests |
| P-M2 | stale backup on a mid-edit change (shared write path) | confirmed | unlink this call's backup on changed/replace failure; race test |
| P-L1 | guard misses f-strings and ai-tracker/aitracker | confirmed | scan FSTRING_MIDDLE; narrow ai-tracker check with its own allowlist |
| P-L2 | strip prefix server-side | overengineered for now | skip |
| P-L3 | verify script re-run always passes | false alarm for product | skip |

## Applied (r2 fixes)

Worktree `.claude/worktrees/bob-visible-name`; uncommitted. `bob/update.py` untouched.
`tests/test_bob_rename.py` was NOT edited here (owned by the concurrent agent; P-L1 is theirs).

- **H1**: `bob/folder_rename.py` now calls `rename_sweep.slug_moves()` + `move_slug()` inside
  `_rename_locked`, after the compat symlink and before the ledger write/bind, with
  `slugs_moved`/`slugs_exist` in the ledger. `rename_sweep._project_slug_moves` is the shared
  `slug_moves(home, uid, old_paths, new_real)` wrapper; `_a_projects_slug` uses `move_slug`.
  The sweep remains the retry. Not gated on `BOB_RENAME_SWEEP`.
- **M1**: `folder_rename.plan()` returns a silent skip for a `.git` file, a non-toplevel checkout,
  a `.claude/worktrees/` path and a temp root (no ledger/row/command). `status()` returns None with
  no ledger and a basename without "bob"; it now carries `name`. `health.py` shows the OK row only
  for `state == "done"` or a basename containing "bob", uses the real basename, and stays silent for
  skip states.
- **M2**: `_c_settings_hook` consults `_edited_paths(roots)` and becomes a report-only "you reverted
  this" item, so a restored `settings.json` is never re-edited.
- **M3**: `_c_claude_json_projects` reads `.claude.json` on its own 8 MiB budget; the CHECK grant now
  lists the new reads (`settings.json`, `.claude.json`, gitdir/HEAD, both uv receipts,
  `folder_rename.json`, `projects/*` names).
- **M4/L6**: runbook rollback reverses slugs, the drain-notes hook and skill links before moving the
  folder back; crash-recovery line for a `.bobthebuilder-link-*` left between the two renames.
- **M5**: the Setup snippet and runbook step 8 copy every `projects` key equal to the old path or
  under `<old>/` (worktrees included) with `setdefault`, so no existing new key is overwritten.
- **L1**: `_c_old_root` matches whole path components (`_old_path_hit`), not substrings.
- **L2**: `claude._project_files` sorts real dirs before symlink aliases; `retention.claude_retention`
  uses it; `pending` skips symlinked `PROJECTS/*` dirs.
- **L3**: removed the unread `BOB_FOLDER_RENAMED` env assignment.
- **L4**: the `uv-tool:ai-tracker` command is `uv tool uninstall ai-tracker && …` and names
  `realpath(repo)`.
- **L5**: `folder_rename.rename()` holds `update._pending_lock()` across the symlink/renames/slugs.
- **L7**: the Setup row text uses the actual basename.
- **L8**: `_reexec` maps both `from` and `logical_from` in argv/PYTHONPATH.
- **P-M1**: `_name_plan` edits only when a `_NAME_NOUNS` word follows **and** `_name_anchor(line)` is
  true; an anchor preceded by `not` is ignored. The seven repro lines are report-only; the grant text
  now says the same, drops the `the`-dropping/possessive-edit wording, and notes skill-folder items
  have no line number.
- **P-M2**: `_safe_rewrite` tracks whether this call created the backup; a `changed` or failed replace
  unlinks only that backup (a reused one is kept), so the next edit backs up the current bytes.
- **Phase 3 / CLAUDE.md**: all 7 mismatch texts corrected per the review's exact wording; CLAUDE.md:35
  now lists every sanctioned repo write.
- **Skipped**: P-L1 (lives in `tests/test_bob_rename.py`, owned by the other agent), P-L2
  (overengineered per verdict), P-L3 (no product change).

**U1 probe (scratch `CLAUDE_CONFIG_DIR`, no real `~/.claude`, dummy key, `timeout`):**
one real slug dir + old-name symlink alias holding one session behaved exactly like the real dir
alone: `claude --resume <id>` from an unrelated cwd proceeded to the API call (rc 124 under the
timeout, no output). Two REAL dirs holding the same session id gave
`No conversation found with session ID: …` (rc 1). So the symlink alias is not counted as a second
project and does not break cross-project `--resume`; the real-directory-plus-symlink layout is safe.

**Red/green proof** (each mutant applied to the fixed file, its named test observed RED, then the
file restored and the test GREEN; all 17 mutants died, no survivor):
H1 slug move; M1 plan skip; M1 health row; M2 settings-hook edit-once; M3 `.claude.json` budget;
M5 worktree keys; L1 whole-path match; L2 provider real-dir-first sort; L2 retention dedupe (two
mutants); L2 pending symlink skip; L3 `BOB_FOLDER_RENAMED`; L4 uv uninstall prefix; L5 pending lock;
L8 logical_from mapping; P-M1 noun AND anchor; P-M2 backup cleanup.

**Modules** (each own process, `unset TRACKER_AUTH BOB_AUTH OR_KEY_CMD;`):
test_folder_rename 10, test_rename_sweep 53, test_rename_sweep_edit 28, test_health 25,
test_provider_index 9, test_service_watch 23, test_service 38, test_pending_schedule 41,
test_bob_update_bridge 35, test_selfcheck 17 — all OK.

## Ship notes
- Screens (light+dark, 13 shots): no "tracker"/"ai-tracker" in UI copy; see reports/bob-visible-name-screens.md.
- Pre-existing on base (this branch's web diff is 34 one-for-one string/comment swaps, none in these areas) — follow-ups, not this push:
  Board blank dashed empty state; native unstyled name/prompt inputs + "Save prompt" in Config → Server; stray
  horizontal scrollbar under the tab row; Help breadcrumb renders "? help · > settings" literally.
- Primary checkout's tracked reports/bob-rename-runbook.md had been edited in place; the new text moved into the
  worktree (paths/username → placeholders) and the primary restored to HEAD.
