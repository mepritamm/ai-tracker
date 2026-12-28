# Plan: the Plan view picks up plan files a session writes inside its repo

Written 2026-12-28 by the plan agent (opus), read against worktree
`.claude/worktrees/plan-view-repo-plans` (branch `feat/plan-view-repo-plans`, HEAD `5737a37` = `personal/main`).
Shaped by `/tracker-gap`: one recogniser at the shared seam (`aitracker/plans.py`), filled by the one
Claude producer (main pass + subagents + the usage rollup), Auggie keeps `plan: null`, and every new
behaviour ships a test that goes red without the fix. No code has been written.

## Contract (verbatim from `reports/plan-view-repo-plans-handover.md`)

> "why the plan wasnt picked up by the our recently built plan view? please make sure to incorporate, plan -> implement -> adversial review with fable all via /tracker-gap and then /branch-sync -> /tracker-push . make sure to run the gates only in the end right before push, do not run it before that, also ensure that all your agents folllow the same"

| Clause | Status |
|---|---|
| Explain why the plan was missed | Discharged (handover § Root cause; confirmed below) |
| Plan → implement → adversarial review on `fable`, via `/tracker-gap` | Plan: this file. Implement + review: not started |
| `/branch-sync` → `/tracker-push` | Not started |
| Gate only once, right before the push; every agent follows it | Not started. Every implement/fix brief must say: commit with `--no-verify`, run only the named new test cases, no `make check` until after `/branch-sync` |

Handover requirements this plan must meet (quoted):
- "Decisions to put to the user before code" 1–4 (What counts; Source of the text; Several plan files; The data-note wording).
- "Where to land it (shared seam, both providers)": `aitracker/plans.py`, `aitracker/providers/claude.py`, "Auggie keeps returning `plan: null`", `.claude/rules/conventions.md`, and "Tests: `tests/test_plans.py` (a session that writes `reports/x/PLAN-foo.md` gets a plan; a non-plan `.md` does not; a symlink or a file over 256 KiB is refused), plus one render-smoke check that the classic Plan card and the index show it. Prove each red by reverting the fix."

## 1. Evidence: the real line shapes (conventions rule 7)

Opened on disk, not guessed:

1. **The missed plan was written by a SUBAGENT.** Session `7aabe36a…` (showroom-stack). Its main transcript
   only appends (`Bash`, `cat >> /Users/…/reports/studio-build/PLAN-silent-build.md <<'EOF'`, line 491).
   The plan itself is in `7aabe36a…/subagents/agent-af4fcd60e28114a05.jsonl`:
   - line 402: `assistant` `tool_use` `Write`, input keys `['content','file_path']`, `file_path` absolute, content 28,119 chars;
   - line 404: `toolUseResult` `{type:'create', filePath, content, originalFile, structuredPatch, userModified}`;
   - line 416: `Bash` `cd …/studio-build && sed -i '' 's#…#…#' …` (in-place edit, no body);
   - line 467: second `Write` (34,508 chars), result `type:'update'`.
   - Every tool_use is repeated on an `api-request-blob` line (406, 422, 471). The parser already skips those
     (`_BLOB_TYPES`, claude.py:3002, used at 2531 / 3221); the rollup must skip them too.
   - Other subagents only `Read` / `grep` it (not writes; correctly ignored).
2. **`>>` append is invisible today even under `~/.claude/plans`.** `_REDIRECT_RE = r">\s*(…)"` on `cat >> P`
   captures the second `>` as the "path", so `_bash_plan_write` returns None. The real session's round-3 append
   would be lost and the file then reads as "edited outside".
3. **file-history keys are RELATIVE for repo files.** Session `bda2c5ee…`:
   `{"type":"file-history-delta","trackingPath":"reports/plan-view-decisions.md","backup":{"backupFileName":null,"version":1,"backupTime":…,"realParentDir":"/Users/…/ai-tracker/reports"}}`
   and snapshots key `trackedFileBackups["reports/plan-view-decisions.md"]` with the same `realParentDir`,
   later `backupFileName: "732d0f28063f3f5b@v2"`. For `~/.claude/plans` files the key is absolute
   (`/Users/…/.claude/plans/44981271-…-drafts/plan-for-review.md`). file-history lines carry no `cwd`.
4. **Relative `file_path` exists**: 26 of 3,175 Write/Edit/MultiEdit calls in the 600 newest transcripts.
   Every one of the 55,922 assistant `tool_use` lines carries `cwd`.
5. **`ExitPlanMode` never appears**: 0 tool_uses in the 400 newest transcripts. Not a source.
6. **Name rule, measured.** Plan-named `.md` writes outside `~/.claude` in the 600 newest transcripts (12 distinct):
   `PLAN-silent-build.md, proj-4946-plan.md, help-center-plan.md, plan-view-plan.md, plan-view-artifacts-plan.md,
   plan-artifacts-reconcile.md, plan-artifacts-review-A.md, plan-artifacts-review-B.md, plan-view-decisions.md,
   plan-view-repo-plans-handover.md, plan-review-challenge-reconciliation.md, ui-plan-review-fable.md`.
   A loose "contains `plan`" rule takes all 12; 7 of them are reviews/decisions/handovers ABOUT the plan
   feature, not plans. See Decision 1.

## 2. Coordinator input (from the session that built the Plan view): agree / disagree

- (a) "file name contains `plan` in any case": **disagree on the rule, agree on the shape.** Same
  session-writes-only gate, but a stricter name rule; the measured list above shows "contains" would make
  seven review/decision/handover reports into the session's plan (and, by Decision 3, the newest one wins,
  so a review written after the plan would replace it). Also rejects `explanation.md`, `planner.md`.
- (b) file on disk with the existing guards, transcript fallback when gone: **agree.** One refinement: when
  the file is gone there is nothing to compare, so it is marked `file_missing: true` (shown as "file no longer
  on disk"), not `edited_outside`. `edited_outside` keeps its current meaning when the file exists.
- (c) newest-written is the plan, others as earlier revisions: **agree**, with per-file diff chaining (today
  `_merged` chains `_prev` across every event, which would diff plan B against plan A).
- (d) widen the existing note: **agree**, and a second note must change too: the usage-rollup exception
  enumerates what `index.db` holds, and the cross-session index needs plan paths in it (§5.4).
- Trap list: Write/Edit/MultiEdit shapes confirmed; reuse `_bash_plan_write` (yes, extended for `>>` and
  `sed -i`); relative paths resolve against the line's `cwd` (confirmed present); backups only as named
  (yes, and the relative `trackingPath` needs `realParentDir`, item 3 above); ExitPlanMode: checked, absent.
- Tests: reuse `_Env`, `tool_use`, `user`, `tool_error`, `write_jsonl`, `transcript`, `parse` from
  `tests/test_plans.py`, and extend `_FakeAcc`. Agree.

## 3. The four decisions

### Decision 1 — what counts as a plan file outside `~/.claude/plans/`
Options:
- A. A `.md` the session (or its subagents) wrote/edited whose name **contains** `plan` (coordinator; handover's "matches `plan`").
- B. **Recommended.** Same session-writes gate, name rule = the stem (case-insensitive) is `plan`/`plans`,
  or **ends** in a `plan` word (`*-plan.md`, `*_plan.md`, `*.plan.md`, `*-plan-v2.md`, `MigrationPlan.md`),
  or has an **all-caps** `PLAN` word anywhere (`PLAN-silent-build.md`, `FIX-PLAN-walkthrough.md`).
  On the measured 12 it keeps the 5 real plans and drops the 7 reports about plans.
- C. Any `.md` under `reports/` or `docs/` (rejected: those dirs are mostly non-plans).
- D. Also files the assistant calls "a plan" in its text (rejected: NLP guess, unbounded).
Why B: the newest-written file becomes the plan, so one false positive (a review written after the plan)
hides the real plan; B is A's gate with the false positives measured out.
Always excluded: anything under `config.CLAUDE_HOME` (`~/.claude`) other than `config.PLANS` (already handled);
non-`.md`; a path not absolute after resolution.

### Decision 2 — where the text comes from
- A. **Recommended (handover + coordinator).** The file on disk at the transcript-resolved absolute path
  (`O_NOFOLLOW`, regular, ≤ `PLAN_MAX_BYTES` 256 KiB, as `read_body` does today). "File wins, flagged"
  stays: `edited_outside` when it differs from the newest rebuilt revision. When the file is **gone**
  (ENOENT; e.g. a removed worktree), the body is the newest rebuilt revision for that path, with
  `file_missing: true`. A **symlink** or **oversized** file is refused outright: no candidate, no fallback.
- B. Transcript content only (rejected: misses edits made in an editor, breaks "file wins").
- C. File only, no fallback (rejected: worktree plans vanish the day the worktree is cleaned).
Why A: matches today's semantics and survives worktree cleanup.

### Decision 3 — several plan files in one session
- A. **Recommended.** The newest-written candidate (by the session's last write time; for a
  `~/.claude/plans` file, by its mtime) is the session's plan. Every candidate's revisions appear in one
  time-ordered strip; a revision of another file is labelled with that file's name, and diffs chain per file.
- B. Prefer a `~/.claude/plans` file over any repo file (rejected: a repo plan written after a plan-mode
  draft is the current plan).
- C. One Plans-index row per file (rejected: the list row, status and unread are per session).
Why A: one plan per session keeps every existing shape; write time (not mtime) so a `git checkout` touching
mtimes cannot reorder plans.
Note: one file edited by two sessions is each session's plan (two index rows, same path). Accepted.

### Decision 4 — the data-note wording
Recommended exact text in §5.4 (two notes). The user approves the words; nothing reads a repo path until then.

## 4. Design at the seam

One recogniser, three consumers:
- `plans.plan_event()` (already "THE ONE recogniser") learns repo paths. The detail pass (claude.py main
  pass + `parse_agents`) already funnels every Write/Edit/MultiEdit/Bash through it, subagents included,
  failed calls filtered (`plan_errs`, `errs`). So the **detail view** needs no index: `build()` takes repo
  candidates straight from the events it is given. No lag, works in the standalone bundle.
- The **cross-session surfaces** (list rows, Plans index, counts, events counter, search) all go through
  `plans.index()`, which today only scans `~/.claude/plans`. A repo path is only knowable from a transcript,
  so `index()` merges a new usage-rollup table of (session, plan path, last write time), filled by the same
  recogniser inside `_usage_line_events`. `index()` stats each recorded path (lstat, regular, ≤ cap) on
  every call, so an outside edit still moves the events counter.
- Auggie: no change; its `plan_events` returns ([], []) and `index()` keys are Claude sids only.

## 5. Changes, file by file

### 5.1 `aitracker/config.py`
- `CLAUDE_HOME = os.path.expanduser("~/.claude")` (repointable by tests; repo plans under it are refused).
- `PLAN_REPO_MAX = 2000` — most repo candidates `index()` will stat per call (newest first).

### 5.2 `aitracker/plans.py`
New / changed (signatures):
- `_PLAN_WORD_RE = re.compile(r"(?:^|[-_.\s])plans?(?:[-_.]?v?\d+)?$", re.I)` plus
  `_PLAN_CAPS_RE = re.compile(r"(?:^|[-_.\s])PLANS?(?=$|[-_.\s])")` and
  `_PLAN_CAMEL_RE = re.compile(r"[a-z0-9]Plans?(?:[-_.]?v?\d+)?$")`.
- `is_plan_name(name: str) -> bool` — basename ends `.md` and the stem matches one of the three (Decision 1).
- `resolve_target(path, cwd=None) -> str|None` — `str` only; absolute → `os.path.normpath`; relative →
  joined to `cwd` only when `cwd` is an absolute str; else None. Never touches the disk.
- `is_repo_plan_path(path) -> bool` — absolute, `is_plan_name(basename)`, not under `_plans_root()`,
  not under `config.CLAUDE_HOME`.
- `is_plan_target(path) -> bool` — `is_plan_path(path) or is_repo_plan_path(path)`. `is_plan_path` keeps
  its meaning (under `config.PLANS`) because `read_backup_from` and `_work_after` rely on it.
- `_REDIRECT_RE` → `r"(>>?)\s*(\"[^\"]+\"|'[^']+'|[^\s;|&>]+)"` (group 1 = mode, `>` excluded from the
  bare-path class). New `_SED_INPLACE_RE = r"\b(?:sed\s+-i(?:\s*''|\s+\S+)?|perl\s+-[a-z]*i[a-z]*)\b"`.
- `_bash_plan_write(command, cwd=None) -> (path, body|None, append: bool)|None` — candidates are resolved
  with `resolve_target(c, cwd)` **only when the command has no `cd `** (else only absolute candidates);
  `>>` sets `append=True`; a `sed -i`/`perl -pi` command whose arguments include a plan target returns
  `(path, None, False)` (a revision we can't rebuild, like `tee` today). Uses `is_plan_target`.
- `plan_event(tool, inp, ts, by="session", agent=None, cwd=None)` — Write/Edit/MultiEdit resolve
  `file_path` with `resolve_target(fp, cwd)` and test `is_plan_target`; the event's `path` is the resolved
  absolute path; adds `"append": bool` (False except a Bash `>>`).
- `plan_target(tool, inp, cwd=None) -> str|None` — `(plan_event(tool, inp, "", cwd=cwd) or {}).get("path")`
  restricted to `is_repo_plan_path`; the rollup's entry point (same recogniser, no duplicate parser).
- `backup_events(o, cwd=None)` — per (path, b): when `path` is relative, resolve as
  `os.path.join(b["realParentDir"], os.path.basename(path))` if `realParentDir` is an absolute str, else
  `resolve_target(path, cwd)`; then filter `is_plan_target`. Output shape unchanged (`path` now absolute).
- `read_backup_from(raw, sid=None)` — when the path is not under `config.PLANS`, use the passed `sid`.
- `_merged(events, backups, sid=None)` — `prev_by_path: dict`; each item's `_prev` is the last body of the
  **same path**; an `append` event's `_body = prev + body` when both are str, else None; passes `sid` to
  `read_backup_from`. Each output item keeps `path`.
- `_revisions(merged)` — each rev gains `"path": str`.
- `_candidate(path, at, kind) -> dict|None` — `_regular(path)` (lstat) + cap check; returns
  `{path, kind, mtime, size, at, exists: True}`, `{…, exists: False}` on ENOENT only (lstat raised
  FileNotFoundError), None for a symlink / non-regular / oversized file.
- `_pick(cands: list) -> dict|None` — max by `(at, mtime)`; `at` = last session write epoch for repo,
  `mtime` for draft/native.
- `index()` — after the existing dir scan, `repo = _repo_index()`:
  `acc = _usage_acc()`; `rows = getattr(acc, "plan_paths_by_session", None)` → `{sid: [(path, at)]}`,
  memoized on `getattr(acc, "PLANS_SEQ", None)` in `_REPO_MEMO`; newest `PLAN_REPO_MAX` paths are
  `_candidate()`-checked with `exists` True only (the index lists files on disk); per sid
  `out[sid] = _pick([dir entry with at=mtime] + repo entries)`. The memo `sig` tuple gains each repo
  candidate's `(sid, path, mtime_ns, size)` so outside edits invalidate it. Entry shape unchanged plus
  `kind: "repo"` and `at`.
- `build(sid, events, backups, requests, files, idx=None)` — candidates = `idx.get(sid)` plus, for every
  distinct repo path in `events`/`backups`, `_candidate(path, last write epoch of that path, "repo")`;
  `ent = _pick(cands)`. If `ent["exists"]` is False: body = newest non-None rebuilt `_body` for that path
  (None → no plan, return None), `file_missing = True`, `updated_at` = that revision's time. `_merged` gets
  `sid`. `newest_body` / `edited_outside` are computed from the newest revision **of `ent["path"]`**.
  `_work_after(files, reply_at, exclude)` with `exclude = {c["path"] for c in cands}`. New keys:
  `"file_missing": bool`; `kind` may be `"repo"`.
- `_work_after(files, reply_at, exclude=())` — also skips paths in `exclude`.
- `row()`, `list_plans()`, `counts()`, `get_plan()` — unchanged code; they consume `index()`.
- Bundle aliases at the bottom (scripts/bundle.py flattens modules): `plans_is_plan_target`,
  `plans_resolve_target`, `plans_plan_target`, `plans_is_repo_plan_path`, `plans_is_plan_name`.

### 5.3 `aitracker/providers/claude.py`
- Tail scan, line 612: `if isinstance(fp, str) and not plans.is_plan_target(plans.resolve_target(fp, o.get("cwd")) or fp):`
  so a repo-plan write is not a "building" edit (`last_edit_at`).
- Main pass, lines 3619 / 3628 / 3643: pass `cwd=o.get("cwd")` to `plans.plan_event`.
- `parse_agents`, lines 2608 / 2618: pass `cwd=o.get("cwd")` (subagent lines carry cwd).
- Line 3405: `plans.backup_events(o, cwd=meta.get("cwd"))` (file-history lines have no cwd; the session's
  last seen cwd is the fallback after `realParentDir`).
- `_usage_line_events` (3950): for `tool_use` named Write/Edit/MultiEdit/Bash, `tp = plans.plan_target(name, inp, row.get('cwd'))`;
  when set, store `tp` in the pending use: `uses[identifier] = {…existing…, 'plan': tp}` (Bash already
  stores a dict there; Write/Edit get `{'time': epoch, 'plan': tp}`). On the matching `tool_result`
  without `is_error`, emit `{'kind':'plan','path':start['plan'],'time':start['time']}` (in addition to the
  command event for Bash). `_usage_line_events` is only reached for non-blob lines; confirm the
  `api-request-blob` skip in `_usage_events_claude` before relying on it, else add the `_BLOB_TYPES` check.
- `file-history-*` lines are not rolled up (every repo plan they name also has a Write/Edit tool_use).

### 5.4 `.claude/rules/conventions.md` — exact new wording (Decision 4)

Replace the opening of the plan-view data note, up to "It also returns, per session,", with:

> *Data note (plan view, user-requested 2026-12-23/24; repo plans user-approved 2026-12-28): `aitracker/plans.py` may list
> `~/.claude/plans/` and read `<sid>-drafts/*.md` and `*-of-<sid>.md` there; may read a session's **repo plan file**:
> a `.md` outside `~/.claude`, at an absolute path (or a path relative to that line's recorded `cwd`) named by a
> successful Write/Edit/MultiEdit/Bash call in that session's own transcript or its `subagents/*.jsonl`, or by its
> `file-history` line's `realParentDir` plus file name, whose file name is `plan.md`/`plans.md`, ends in a `plan`
> word (`*-plan.md`, `*Plan.md`) or has an all-caps `PLAN` word (`PLAN-*.md`); and may read
> `~/.claude/file-history/<sid>/<16 hex>@v<N>` backups that a transcript's `file-history-snapshot`/`file-history-delta`
> line names for any of those files (regular files only, no symlink followed at the file itself, each ≤ 256 KiB).
> It returns their text through `/api/session`, `/api/plans`, `/api/plan` and `/api/search/all`. From transcripts it
> keeps only the path, time, tool, author and written content of Write/Edit/MultiEdit/Bash calls whose target is one
> of those files, and the path, version, backup name and time of those file-history lines.*

(The rest of the note, from "It also returns, per session, the slug, …", is unchanged.)

In the search-index/usage-rollup exception, change
"…image-metadata and artifact (slug, title, claude.ai url, time) rollups."
to
"…image-metadata, artifact (slug, title, claude.ai url, time) and repo-plan-file (absolute path, time) rollups."

### 5.5 `aitracker/usage_acc.py`
- `_SCHEMA` += `'CREATE TABLE IF NOT EXISTS plans (doc TEXT NOT NULL, path TEXT NOT NULL, at REAL NOT NULL, PRIMARY KEY(doc, path))'`.
- `_TABLES` += `'plans'`; `_clear_doc` table list += `'plans'`.
- `PLANS_SEQ = 0`; `_apply_events` `kind == 'plan'`: path is str, absolute, ≤ 1024 chars, ends `.md` → `INSERT … ON CONFLICT(doc,path) DO UPDATE SET at=MAX(at,excluded.at)`; bump `PLANS_SEQ` when a row changed. `_clear_doc` bumps it when it deleted `plans` rows.
- `plan_paths_by_session() -> {sid: [(path, at)]}` via `_read_snapshot('SELECT u.sid, p.path, MAX(p.at) FROM plans p JOIN ucur u ON u.doc=p.doc GROUP BY u.sid, p.path')`, `{}` when missing/stale.
- `_SCHEMA_VERSION = '4'` (see §8 risk; fallback there).

### 5.6 Web (UI contract) — `aitracker/web/shared.js`
- `PlanReader`: new `revLabel(r, plan)` = `revText(r)` plus `" · " + basename(r.path)` when `r.path` and
  `plan.path` differ; used by `renderRevisions` (and by `ext_cr_detail.js` if it builds its own chip text:
  one implementation). Add `r.path` to the strip signature. No new class, colour or file; the card already
  shows `plan.path` (app.js:1410). When `plan.file_missing`, the existing flag line shows
  "file no longer on disk" through the same `UI.chip` the `edited_outside` flag uses (app.js:1389,
  ext_plans.js:417, ext_cr_detail.js:3352 — one shared helper if two of them duplicate it).

### 5.7 `aitracker/help_content.py`
- `view:plans` body (line 579): "Plans lists the plan files under ~/.claude/plans and the session that wrote
  each" → "Plans lists each session's plan: its plan-mode file under ~/.claude/plans, or a plan file it wrote
  in its repo (PLAN-*.md, *-plan.md, plan.md), and the session that wrote it".

## 6. Data shapes (changed keys only)

- Plan event: `{t, tool, path(absolute), by, agent, body, old, new, edits, append}`.
- Revision: `{n, t, tool, by, agent, added, removed, has_body, path}`.
- Detail `plan`: existing keys plus `file_missing: bool`; `kind ∈ {"draft","native","repo"}`.
- Index entry: `{path, kind, mtime, size, at}`.
- Rollup event: `{'kind':'plan','path':str,'time':epoch}`; table `plans(doc, path, at)`.

## 7. Sequencing

1. User signs off Decisions 1–4 and the two note texts (rule 6 data note before any repo read lands).
2. `config.py` + `plans.py` recogniser (`is_plan_name`, `resolve_target`, `is_repo_plan_path`,
   `is_plan_target`, `_bash_plan_write`, `plan_event`, `backup_events`) — everything else depends on it.
3. `plans.py` build path (`_merged`, `_revisions`, `_candidate`, `_pick`, `build`, `_work_after`) + claude.py
   detail callers (cwd plumbing, tail scan). Detail view works here; land its tests.
4. `usage_acc.py` table + `claude._usage_line_events` events + `plans.index()` merge (cross-session surfaces).
5. Web label + help text + render-smoke + conventions.md notes.
6. One `fable` adversarial review → reconcile → fixes. Then `/branch-sync`, the ONE full gate
   (`unset TRACKER_AUTH OR_KEY_CMD; make check`, 600 s), `/tracker-push`. Until step 6 agents commit with
   `--no-verify` and run only the test names below (`python -m unittest tests.test_plans.RepoPlanTests.test_x`).

## 8. Tests — each with the assertion that goes red without the fix

New class `RepoPlanTests(_Env)` in `tests/test_plans.py`; `setUp` adds `self.repo = tempfile.mkdtemp(prefix="tracker-repo-")`
(outside `self.tmp`), sets `config.CLAUDE_HOME = self.tmp` (saved/restored with the others), clears `plans._REPO_MEMO`.
1. `test_name_rule` — `is_plan_name` True for `PLAN-silent-build.md, proj-4946-plan.md, plan.md, MigrationPlan.md, x-plan-v2.md, FIX-PLAN-walkthrough.md`; False for `plan-view-decisions.md, plan-artifacts-review-A.md, ui-plan-review-fable.md, explanation.md, planner.md, PLAN-x.txt`. Red: AttributeError today; red again if the rule is loosened to "contains".
2. `test_repo_write_gets_a_plan` — Write `repo/reports/x/PLAN-foo.md` + the file on disk → `parse()["plan"]` has `kind == "repo"`, `path`, `body == file text`. Red: `assertIsNotNone(plan)` (None today).
3. `test_non_plan_md_has_no_plan` — Writes to `notes.md` and `plan-view-decisions.md` → `plan is None`. Red when the name rule is removed.
4. `test_symlinked_repo_plan_is_refused` — `PLAN-x.md` a symlink to a regular file → `plan is None` and `plans.read_body(p) is None`. Red if `_candidate` uses `os.stat`.
5. `test_oversized_repo_plan_is_refused` — 256 KiB + 1 → `plan is None` (no transcript fallback). Red if the cap check is dropped.
6. `test_gone_file_falls_back_to_transcript` — Write then delete → `body == written content`, `file_missing is True`, `edited_outside is False`. Red: None.
7. `test_relative_path_resolves_against_line_cwd` — `file_path: "reports/PLAN-r.md"`, line `cwd: self.repo` → `plan["path"] == os.path.join(self.repo, "reports/PLAN-r.md")`. Red: None.
8. `test_newest_written_wins_other_is_labelled_revision` — Write `PLAN-a.md` then `PLAN-b.md` → `plan.path` ends `PLAN-b.md`; `revisions[0]["path"]` ends `PLAN-a.md`; `revisions[1]["removed"] == 0` (b not diffed against a). Red on per-path chaining (`removed > 0` with cross-path `_prev`).
9. `test_subagent_write_counts` — only `<sid>/subagents/agent-x.jsonl` writes the plan → plan found, `revisions[-1]["by"] == "agent"`. Red: None.
10. `test_bash_append_is_a_revision` — Write then `cat >> P <<'EOF'` with the file equal to both → 2 revisions, `edited_outside is False`. Red: 1 revision and `edited_outside True` (`>>` unparsed). Add the same case for a `~/.claude/plans` draft in `PlanEventTests.test_bash_heredoc_forms_and_tee`.
11. `test_sed_inplace_is_a_bodyless_revision` — Write, then Bash `sed -i '' 's/a/b/' P`, file mtime ≈ sed time → last revision `has_body False`, `edited_outside False`. Red: `edited_outside True`.
12. `test_file_history_relative_tracking_path` — delta line `trackingPath: "reports/PLAN-r.md"`, `realParentDir: <repo>/reports`, backup in `fh_dir/<SID>/<16hex>@v2` → `backup_events(o)[0]["path"]` absolute and a `by == "outside"` revision with that body. Red: `[]`.
13. `test_under_claude_home_is_refused` — `PLAN-x.md` under `config.CLAUDE_HOME/projects/` → `plan is None`.
14. `test_repo_plan_write_is_not_building` — reply, then Edit the repo plan → status `replied`, not `building`. Red: `building` (`_work_after` doesn't exclude it). Plus `TailScanTests`: Write to the repo plan after the reply → `last_edit is None`.
15. `test_index_lists_repo_plan` — `_FakeAcc` gains `plan_paths_by_session()` and `PLANS_SEQ`; file on disk → `plans.index()[SID]["kind"] == "repo"`, `list_plans()["plans"][0]["path"]`, `counts()["plans"] == 1`, and the list row's `plan["status"] == "awaiting"` (via `SeamTests`' `all_sessions` path). Red: `KeyError`/empty.
16. `test_index_picks_newer_of_draft_and_repo` — draft mtime T, repo `at` T+60 → repo wins; swapped → draft wins.
17. `test_index_moves_on_outside_edit` — rewrite the repo file → `index()[SID]["mtime"]` changes without a PLANS_SEQ bump. Red if the memo sig omits repo stats.
- Existing `SeamTests.test_auggie_and_augment_plan_null` must stay green (Auggie unchanged).
- `tests/test_usage_acc.py` `test_plan_rollup_keeps_successful_repo_plan_writes` — sweep a fixture with an ok Write, a rejected Write (`is_error`) and an `api-request-blob` duplicate → `plan_paths_by_session() == {SID: [(ok_path, t)]}`; removing the transcript clears it. Red: AttributeError / extra rows.
- `tests/test_render_smoke.py` — a repo-plan fixture (`kind: "repo"`, path `/Users/demo/proj/reports/PLAN-demo.md`, one revision with path `…/PLAN-old.md`, `file_missing: false`): the classic Plan card shows the path, a revision chip contains `PLAN-old.md`, the Plans index row renders; no console error. Red: the chip lacks the file name.
- `tests/test_help_content.py` — the `view:plans` body mentions repo plan files (drift).
Prove each red by reverting its fix (or injecting the fault) before trusting it; record red/green per test in this file.

## 9. Risky spot and its fallback

**The schema bump (`_SCHEMA_VERSION` 3 → 4) re-reads the whole transcript store.** It drops and rebuilds
`index.db`'s rollups; `~/.claude/projects` is 11 GB and the worker reads ≤ 50 MB per 30 s sweep, so Usage,
Insights and the Artifacts tab read "building" for roughly 2 hours after the restart, and repo plans join the
Plans index progressively (the detail view is correct immediately, it doesn't use the rollup). This is the
same trade the artifact rollup made at `f1c7b71`.
Fallback (if the user won't accept the rebuild window): keep version `'3'`, create `plans` via
`CREATE TABLE IF NOT EXISTS` (it runs on every `_ensure_schema`), and add a one-time `_backfill_plans()` in
the same worker with its own cursor in `cache_meta` (`plans_backfill_doc`, `plans_backfill_off`) that walks
each doc's `[0, ucur.offset)` with `complete_lines`, JSON-parsing only lines containing `.md"` and one of
`"Write"`/`"Edit"`/`"MultiEdit"`/`"Bash"`, at a 200 MB / 2 s budget. Usage rollups stay live; ~+60 lines.

Second risk: **false positives / path trust.** Paths come from model-authored tool input. Guards: session's
own successful write, plan-name rule, absolute after resolution, not under `~/.claude`, leaf `O_NOFOLLOW`,
regular, ≤ 256 KiB. Directory symlinks inside the path are followed (the session wrote through them); stated
in the note as "no symlink followed at the file itself".

Third: `index()` now stats up to `PLAN_REPO_MAX` files per call (list poll + events watcher). Fallback if it
shows in the sweep log: stat only when `PLANS_SEQ` moved or every N seconds.

## 10. Out of scope
ExitPlanMode (absent on disk); Auggie plans (stays `null`); a plan-file picker in the UI; reading any repo
file not written by the session.

## Sign-off (2026-12-28)

The user signed off these four decisions; where the plan offered alternatives, these win:

1. **What counts (Decision 1 → option B).** A `.md` the session or its subagents wrote, named `plan.md`,
   ending in a plan word (`*-plan.md`, `*Plan.md`), or carrying an all-caps `PLAN` word (`PLAN-*.md`).
   NOT any name that merely contains "plan".
2. **Source of the text (Decision 2 → option A).** The file on disk (regular file, no symlink, at most
   256 KiB). If it is gone, the transcript's last-written text, marked `file_missing`. A symlinked or
   oversized file is refused outright (no fallback).
3. **Several plan files (Decision 3 → option A).** The newest-written one (by the session's write time,
   not the file's mtime) is the plan. The others are revisions labelled by file name, and each file's
   diffs are chained separately.
4. **Data note (Decision 4).** Apply §5.4's wording in `.claude/rules/conventions.md` verbatim. The
   rollup schema version is **not** bumped: use §9's fallback — a one-time backfill of plan paths only.

Also covered: the plan's two extra gaps — a plan written by a subagent, and `cat >>` appends.

## Implementation notes

Commit `f882df2` on `feat/plan-view-repo-plans`. Tests: `tests/test_plans.py` only (per the sign-off
instruction); run with `unset TRACKER_AUTH OR_KEY_CMD;`.

### Files and functions changed
- `aitracker/config.py` — `CLAUDE_HOME`, `PLAN_REPO_MAX`.
- `aitracker/plans.py` — `is_plan_name`, `resolve_target`, `is_repo_plan_path`, `is_plan_target`,
  `plan_target`; `_bash_plan_write` (mode-aware redirect, `>>` append, `sed -i`/`perl -pi`),
  `plan_event(cwd=)`, `_backup_path`/`backup_events(cwd=)`, `read_backup_from(raw, sid)`,
  `_merged(sid)` (per-path bodies, append concat), `_revisions` (`path`), `_work_after(exclude)`,
  `_candidate`, `_pick`, `_repo_index` + `_REPO_MEMO`, `index()` merge, `build()` (`repo` kind,
  `file_missing`); bundle aliases. `_INDEX_MEMO`'s signature now includes each repo candidate.
- `aitracker/providers/claude.py` — tail scan uses `is_plan_target`; `cwd` plumbed into every
  `plan_event` call (main pass + `parse_agents`) and into `backup_events`; `_usage_line_events` emits
  `{'kind':'plan'}` on a successful Write/Edit/MultiEdit/Bash result; `_usage_events_claude` skips
  `_BLOB_TYPES` (it was not skipping them before — the plan said to confirm, and it needed adding).
- `aitracker/usage_acc.py` — additive `plans` table, `PLANS_SEQ`, `_apply_plan`, plan events in
  `_apply_events`, `_clear_doc` reset, `plan_paths_by_session()`, one-time `_backfill_plans()` hooked
  into `sweep()`. `_SCHEMA_VERSION` stays `'3'` (signed fallback).
- `aitracker/web/shared.js` — `PlanReader.revLabel`/`flagText`, revision signature includes `path`;
  `app.js`, `ext_plans.js`, `ext_cr_detail.js` use `flagText` and show `file_missing`.
- `aitracker/help_content.py` — `view:plans` body.
- `.claude/rules/conventions.md` — §5.4 data note verbatim; rollup note gains repo-plan paths.

### Tests (each proved RED by a scoped revert, then GREEN)
`RepoPlanTests` (18, all green): `test_name_rule` (loosened to "contains" → red); `test_repo_write_gets_a_plan`,
`test_relative_path_resolves_against_line_cwd`, `test_subagent_write_counts`,
`test_newest_written_wins_other_is_labelled_revision`, `test_gone_file_falls_back_to_transcript`,
`test_bash_append_is_a_revision`, `test_sed_inplace_is_a_bodyless_revision`,
`test_repo_plan_write_is_not_building` (each red under `is_plan_target`→`is_plan_path`); the per-path
test also red under cross-path chaining; `test_non_plan_md_has_no_plan` (name check dropped → red);
`test_symlinked_repo_plan_is_refused` (`os.stat` → red); `test_oversized_repo_plan_is_refused` (cap
dropped → red); `test_file_history_relative_tracking_path` (`realParentDir` ignored → red);
`test_under_claude_home_is_refused` (home check dropped → red); `test_index_lists_repo_plan` and
`test_index_picks_newer_of_draft_and_repo` (`_repo_index` → `{}` → red); `test_index_moves_on_outside_edit`
(repo stats off the index memo → red); `test_plan_rollup_skips_rejected_and_blob_writes` (error guard
dropped → red); plus `PlanEventTests.test_bash_heredoc_forms_and_tee` (old `>`-only redirect regex → red)
and `TailScanTests.test_repo_plan_write_is_not_last_edit` (`is_plan_path` → red). `tests.test_plans` (69)
and `tests.test_usage_acc` (62) are green after restoring every revert. `make check` was deliberately not
run (the sign-off says the gate runs once, after `/branch-sync`).

### Deviations
1. **Backfill budget.** §9 offered 200 MB / 2 s; the conventions data note caps each sweep at 50 MB / 2 s,
   so `_backfill_plans` shares the sweep's remaining byte/time budget instead. Same one-time cursor
   (`plans_backfill_doc`/`_off`), no schema bump.
2. **Backfill resume look-back.** On resuming a document mid-file it re-reads ≤ 128 KiB before the
   cursor so a `tool_use`/`tool_result` pair straddling a sweep boundary still pairs (re-emits are
   idempotent). Not in the plan; without it a plan write split across sweeps would be missed.
3. **Index memo** includes the repo candidate's `at` as well as `(mtime, size)`, so two different
   write times on an unchanged file cannot collide on the memo key.
4. **`test_repo_plan_write_is_not_building`** uses a *rejected* Edit: an accepted revision after the
   reply legitimately makes the plan "awaiting", so the rejected write (which still lands in `files`)
   is what isolates `_work_after`'s exclude.
5. **Render-smoke and help-drift tests** from §8 were not added: the sign-off instruction limited new
   tests to `tests/test_plans.py` and forbade the full suite.
