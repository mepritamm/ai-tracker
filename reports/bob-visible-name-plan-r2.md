# Bob visible-name — technical plan, round 2 (user decisions 2026-12-30)

Worktree `~/Documents/Projects/AIengg/ai-tracker/.claude/worktrees/bob-visible-name`,
branch `chore/bob-visible-name` @ `baf0c57` + the uncommitted round-1 fixes, base `personal/main` `4f0f667`.
Shaped with `.claude/skills/bob-gap/SKILL.md` (shared seam, every path, a red test per path) and
`.claude/rules/conventions.md` rule 6 (any new write to a user file needs a verbatim exception).
Written by the plan author from the code as it stands; every symbol below was read, not assumed.

## 0. Contract (user answers, verbatim)

| # | Answer | Discharged by |
|---|---|---|
| Q1 | "1, show me whats there already for the old note in this machine" | §1 (inventory below + code) |
| Q2 | "1, make the update and restart button does that too!" | §3 |
| Q3 | "2, make sure the update and restart button does this as well" | §4 |
| Q4 | "2, make sure the `update and restart` button does this as well" | §2 |

**How each reaches Update and restart.** `bob/update.py` fast-forward-merges the checkout and re-execs.
Q1, Q2 and Q3 change only tracked files (`bob/**`, `tests/**`, `hooks/**`, `.claude/rules/conventions.md`),
so the merge itself delivers them; nothing runs at restart for them. Q4 adds a sweep rail to
`bob/rename_sweep.py`, which the restarted server already runs on its `rename-sweep` thread after the bind
(`server.run()` → `rename_sweep.run_at_start`). **`bob/update.py` is not changed by any step;**
`git diff 4f0f667..HEAD -- bob/update.py` is empty today and must stay empty (the gate step checks it).

What the merge does **not** reach, and needs nothing: `~/.claude/rules/*.md` are the user's own global
rules (not copies of `conventions.md`); `~/.claude/skills/bob-gap` and `bob-push` are symlinks into the
primary checkout, so they follow the merge. The repo `CLAUDE.md` has no bare `tracker` (checked).
`~/.claude/projects/*/memory` is never written by Bob (stale-name exception) and stays out of scope.

### Q1 inventory on this machine (read-only, 2026-12-30)
- Claude transcripts: **74** `.jsonl` files under `~/.claude/projects` (68 project dirs) contain
  `[ai-tracker note]`, **910** occurrences. Many are transcripts of sessions that *discussed* this code,
  not delivered notes; either way they are history and keep parsing (§1).
- Auggie (`~/.augment`): **0** files.
- `bob/notes.json` (primary checkout): 5 notes, **0 pushed, 0 sending/unconfirmed** — nothing is in
  flight, so nothing would be typed with one prefix and confirmed against the other at the restart.
  (`bob/note_queue.json` does not exist.) Notes store text **without** the prefix, so no stored note changes.

---

## 1. Q1 — note prefix `[ai-tracker note] ` → `[bob note] ` (keep recognising the old one)

**Seam:** `bob/util.py` owns the prefix; every reader goes through `is_bob_line()` or the constant.
Land recognition there once; the two places that slice or compare by length/equality switch to a helper.

### Changes
`bob/util.py` (lines 6-9):
```python
TRACKER_LINE_PREFIX = "[bob note] "                 # name kept (KEEP list, conventions.md queued-note text)
LEGACY_LINE_PREFIXES = ("[ai-tracker" " note] ",)   # typed by pre-rename installs; recognised, never typed
LINE_PREFIXES = (TRACKER_LINE_PREFIX,) + LEGACY_LINE_PREFIXES

def is_bob_line(text):
    return isinstance(text, str) and text.lstrip().startswith(LINE_PREFIXES)

def strip_line_prefix(text):
    """Text after Bob's note prefix (current or legacy), or None when it has none."""
    if not isinstance(text, str):
        return None
    s = text.lstrip()
    for p in LINE_PREFIXES:
        if s.startswith(p):
            return s[len(p):]
    return None
```
(The literal is split as `"[ai-tracker" " note] "` only so the §1 guard can say "the joined literal
appears nowhere"; if the implementer prefers one literal, the guard allowlists exactly `bob/util.py`.)

`bob/providers/claude.py:3736` — `text = request.get("text", "").lstrip()[len(TRACKER_LINE_PREFIX):]`
→ `text = strip_line_prefix(request.get("text", "")) or ""`. **This is a real bug otherwise:** slicing 11
chars off an 18-char legacy prefix leaves `note] …`, so every old note loses its ledger provenance.
Import `strip_line_prefix` in the `from ..util import …` line (8). The `TRACKER_LINE_PREFIX` import stays
only if still used; remove it if not.
Lines 3417 and 3482 already call `is_bob_line` → inherit legacy recognition. So do
`bob/providers/auggie.py:136` and `bob/plans.py:510` (`is_bob_line`), `bob/overview.py:57`,
`bob/plans.py:520`, `claude.py:3848` (`from_tracker` flag). No change there.

`bob/term_notes.py:97` `_seen()` — `prompt == util.TRACKER_LINE_PREFIX + text`
→ `prompt in tuple(p + text for p in util.LINE_PREFIXES)`. Needed for `_late_confirm` (600 s window):
a note the old process typed with the old prefix just before Update and restart is confirmed by the new
process. Lines 47 (`typeable`) and 130 (`line = …`) keep the **new** constant — new notes are typed as
`[bob note] `.

No change: `bob/server.py:1694` (`prefixed` uses the constant → hooks deliver the new prefix),
`hooks/drain-notes.py:135` (`payload.get("prefixed")`, server-supplied), `bob/web/app.js:1841` and
`bob/web/ext_cr_detail.js:4243` (read the `from_tracker` flag, not the text). The displayed request text of
an old note still shows `[ai-tracker note] …` — it is recorded history; not rewritten.

### Tests (each red when its line is reverted)
- `tests/test_tracker_lines.py`: `test_legacy_prefix_is_still_a_bob_line` — `is_bob_line` true for
  `util.LEGACY_LINE_PREFIXES[0] + "x"` and `util.TRACKER_LINE_PREFIX + "x"`; `strip_line_prefix` returns
  `"x"` for both and `None` for plain text. Red: revert `is_bob_line` to the single constant.
- `tests/test_tracker_lines.py`: `test_legacy_prefix_note_keeps_ledger_provenance` — copy the existing
  provenance test near line 156-196 with the transcript line written as `LEGACY_LINE_PREFIXES[0] + "hello"`;
  assert the request carries the same provenance as the new-prefix case. Red: revert claude.py:3736.
- `tests/test_term_notes.py`: `test_late_confirm_accepts_the_legacy_prefix` — `claude.first_prompt_after`
  patched to return `LEGACY_LINE_PREFIXES[0] + "hello"` (same harness as line 1162); `_seen` true and the
  unconfirmed note is confirmed. Red: revert `_seen`.
- `tests/test_selfcheck.py:730-734` (rule 9, both providers): add
  `assert parse_session(_mklines("s_legacy_note", [… content: LEGACY_LINE_PREFIXES[0] + "queued"]))["requests"][-1].get("from_tracker") is True`
  and `assert _auggie_first_request([{"exchange": {"request_message": LEGACY_LINE_PREFIXES[0] + "queued"}}]) == ""`.
- `tests/test_integration.py:1777` already asserts `prefixed == TRACKER_LINE_PREFIX + "n0"`; add one
  `self.assertEqual(TRACKER_LINE_PREFIX, "[bob note] ")` beside it so the value itself is pinned.
- Mechanical literal updates (expected consequence, not new behaviour): `tests/test_term_notes.py`
  21 literals `'[ai-tracker note] hello'` / `b'[ai-tracker note] hello…'` → `'[bob note] hello'` /
  `b'[bob note] hello…'` (they are arbitrary typed lines; type_note doesn't care which prefix);
  `tests/test_plans.py:267,313-316,371` — keep the cases but build them from `util.LEGACY_LINE_PREFIXES[0]`
  (legacy recognition) and duplicate 313 with `util.TRACKER_LINE_PREFIX`.
- Guard, `tests/test_bob_rename.py` new `test_old_note_prefix_is_only_recognised_never_typed`: across
  `bob/**/*.py`, `hooks/*`, `bob/web/**`, `tests/*.py` (this file excluded), the joined text
  `"[ai-tracker note]"` appears in no file (util.py builds it from parts), and `bob/util.py` contains
  `TRACKER_LINE_PREFIX = "[bob note] "`. Red: put the old literal back into `term_notes.py:130`.
  This replaces the "allowlist the old literal" idea: tests now name it only as `LEGACY_LINE_PREFIXES[0]`.

Width: the typed line is 7 chars shorter, so `note_line_typeable` (term_vt.py:6177) accepts slightly
longer notes. No test pins the old boundary (checked `tests/test_term_notes.py`); run the module anyway.

Modules: `test_tracker_lines test_term_notes test_plans test_drain_hook test_integration test_selfcheck
test_bob_rename`, one per process.

---

## 2. Q4 — Update and restart auto-edits clear old-name mentions in the user's Claude files

### Scope decision (what is edited, what stays report-only)
| File | Today | After |
|---|---|---|
| `~/.claude/CLAUDE.md`, `~/.claude/rules/*.md` (≤ 50) | report-only per line | **clear mentions auto-edited**; others still reported |
| shell profiles, fish config | report-only | report-only (they run as code; a bare `tracker` there is an alias, function, path or db user — the round-1 test case is `mysql -u tracker`) |
| `<repo>/.git/config` | report-only | report-only (remote URL handled by the git-remote rail; anything else is a branch/URL name) |
| `<repo>/.claude/launch.json` `"name": "tracker"` | report-only | report-only (the name is a key Claude Preview starts by; renaming breaks `preview_start("tracker")` callers) |
| `~/.claude/skills/<tracker…>` folder names | report-only | report-only |

### Classifier (one pure function, used by the check AND the action)
Add to `bob/rename_sweep.py` beside `_BARE_RE` (~line 1234):
```python
def _name_plan(text):
    """Classify every bare old-name mention in a Claude instruction file.

    Returns NamePlan(new_text, count, edit_lines, report_lines), a namedtuple: new_text has each CLEAR
    mention replaced by Bob; edit_lines are line numbers with at least one edit;
    report_lines are line numbers that still hold a mention after the edit
    (ambiguous, generic or protected). Pure: no I/O, no line text leaves it except
    in new_text.
    """
```
Rules, per occurrence of `_BARE_RE` on a line after `_BARE_KEPT_RE` is stripped (kept literals are never
mentions), processed line by line with a fenced-code flag (```` ``` ```` / `~~~` toggles):
1. **Protected → report, never edit:** inside a fenced block; inside an inline backtick span; inside a URL
   (`\w+://\S+`); in a token containing `/`, `\`, `.`, `@` or `=` (path, filename, `tracker.py`, `user@`);
   wrapped in `'…'` or `"…"` quotes (an id); followed by optional spaces and `:`/`=`/`(`/`[`; or the whole
   word is uppercase `TRACKER` (an identifier fragment).
2. **Generic → report, never edit:** the preceding word is `a`, `an`, `any`, `another`, `my`, `your`, `our`,
   `this`, `that`, or a qualifier noun from `_NAME_QUALIFIERS =
   {issue, bug, time, habit, expense, package, fitness, job, task, sequence, seq, progress, project,
   budget, order, gps, activity, event, error, ticket, asset, price, sleep, workout, mood, goal, status,
   todo, work, test, mileage, change, dependency, reference, ad, pixel, cookie}`.
3. **Clear → edit** when not protected/generic AND the preceding word is `the` or there is none (line /
   sentence start, after `-*>#(—–,;` punctuation) AND at least one of:
   (a) the next word is in `_NAME_NOUNS = {app, dashboard, server, ui, page, tab, service, config,
   settings, process}`; or
   (b) the line also contains an anchor `_NAME_ANCHOR_RE` — `ai-tracker`, `aitracker`, whole-word `Bob`,
   `bob-gap`, `bob-push`, `bob-add-contributor`, `make serve`, `python3? -m (bob|aitracker)`, or a port
   `8787`/`8790`.
   Also clear: the exact phrase `AI Session Tracker` (old product name) → `Bob`.
4. **Everything else → report** (e.g. `restart the Tracker after edits` with no anchor — the round-1
   test line — stays report-only, so that test is unchanged).

Replacement for a clear occurrence: `the tracker's` → `Bob's`, `the tracker` → `Bob` (article dropped,
any case: `The tracker` → `Bob`) **unless** a `_NAME_NOUNS` word follows, then only the word changes
(`the tracker dashboard` → `the Bob dashboard`); bare `tracker's` → `Bob's`, `tracker`/`Tracker` → `Bob`.
Hyphenated compounds (`tracker-created`) are not `_BARE_RE` hits today and stay out (no report, no edit).

**Guard note for the implementer:** every new regex/string literal in `rename_sweep.py` that contains the
bare word must start with the already-allowlisted literal `(?<![\w-])tracker` (or be built from
`_BARE_RE.pattern`), and titles/reasons must not contain the bare word — otherwise
`VisibleNameGuardTests` fails. Do not add ALLOW entries to `tests/test_bob_rename.py` (§1 owns that file).

### Check side — `_c_bare_name` (rename_sweep.py:1264)
For a path from `_bare_paths()` that is `~/.claude/CLAUDE.md` or under `~/.claude/rules/` (compute the set
once: `md_paths = _claude_md_paths(roots)` — extract the list-building already duplicated in
`_c_claude_md` 963-972 and `_bare_paths` 1246-1253 into one helper, used by all three):
```python
plan = _name_plan(text)
key = "bare-edit:" + path
editable = bool(plan.edit_lines) and _safe_target(path, roots) and key not in _edited_paths(roots)
if editable:
    out.append(_item(key, "edit", "old name in " + os.path.basename(path), path,
                     command="grep -niw tracker " + shlex.quote(path),
                     lines=plan.edit_lines, sig=_sig(path), fix={"rail": "name"},
                     reason="replace the old name with Bob"))
report = plan.report_lines if editable else sorted(set(plan.edit_lines) | set(plan.report_lines))
```
then emit the existing per-line `bare-name:<path>:<n>` user items for `report` only (same id, title
`"<file>:<n> mentions the old name"`, command `sed -n 'Np' …`), with reason
`"you reverted this; edit it by hand if it means Bob"` for lines in `edit_lines` when `key in _edited_paths`,
else the current `"edit it by hand if it means Bob"`. Every other bare path (profiles, git config,
launch.json, skill dirs) is unchanged — per-line user items only. `_BARE_MAX` (50) still caps the user
items; the edit item is one per file and counts as one. No line text in any item (O-H1 stays true).

Data shape — the edit item: `{"id": "bare-edit:<abs path>", "cls": "edit", "title": "old name in CLAUDE.md",
"path": <abs>, "lines": [n…], "sig": [dev, ino, size, mtime_ns], "fix": {"rail": "name"}, "command": …,
"reason": …, "required": false}`. Ledger: `rename_sweep.json` `swept.edited["bare-edit:<abs path>"] = sig`
(the token rail keeps its bare-path key). **Separate key is required**: this machine's CLAUDE.md/rules
were likely already edited by the token rail, so a shared path key would mark them "edited once" and the
name rail would never run.

### Sweep side
- `_EDIT_ORDER` (line 42): `{"local-skill-dir": 0, "skill-link": 1, "claude-md": 2, "bare-edit": 3,
  "shell-profile": 4, "git-remote": 5}`.
- `_ACTIONS["bare-edit"] = _a_bare_edit`:
```python
def _a_bare_edit(roots, item, ctx):
    def transform(text):
        plan = _name_plan(text)
        return plan.new_text, plan.count
    status, count, backup = _safe_rewrite(item["path"], roots, transform, backup_tag="name")
    if status == "rewritten":
        ctx["edit_note"] = "%d replacements (backup %s)" % (count, backup)
        ctx["edit_key"] = item["id"]
        return "edited", 0, 1
    if status == "unchanged":
        return "unchanged", 0, 0
    if status == "changed":
        return "skipped (changed since check)", 0, 0
    return status, 0, 0
```
- `_backup_bytes(path, roots, data, mode, tag="")` (line 301): prefix `basename + ".bob-bak-"` when no tag,
  else `basename + ".bob-" + tag + "-bak-"`, file `<file>.bob-name-bak-<YYYYmmddTHHMMSS>`. The two
  prefixes are disjoint (`".bob-name-bak-"` does not start with `".bob-bak-"`), so each rail keeps its own
  one backup and the name rail's backup holds the bytes just before *its* edit. `_safe_rewrite(path, roots,
  transform, check_tmp=None, backup_tag="")` passes it through (both backup unlink paths unchanged).
  Backups never end in `.md`, so the rules listing never picks them up.
- `_run_item` (line 2034-2036): `key = ctx.pop("edit_key", None) or edited_path;
  ctx.setdefault("edited", {})[key] = _sig(edited_path)`. The stderr line stays
  `bob: rename-sweep edit <path> <n> replacements (backup <name>)` — path, count, backup; never text.
- **Same-run second pass** in `sweep()` (after the husk loop, line ~2090): for every path where a
  `claude-md:` item ended `edited` this run, drop `roots._texts[path]`, re-run `_c_bare_name`'s per-path
  branch for that path only (a fresh check), and `_run_item` the resulting `bare-edit:` item. Without it a
  pre-rename install that needs both edits would get the name edit only at the *next* start, because the
  token edit changes the file's sig and the pre-computed name item is skipped as "changed since check" —
  i.e. one Update and restart would not finish the job.
- `run_at_start` needs no change (it already sweeps when any `edit` item exists). Setup's "Rename leftovers"
  row (`bob/health.py:235-255`) needs no change: it lists only `user` items, so an edited file drops off and
  its ambiguous lines remain with their commands.

### Exception text (conventions.md) — drafted verbatim
**New paragraph**, inserted directly after the "stale-name rename and re-link of user files" exception
(after line ~46, before the pending-work worker exception), same `   > *"…"*` format:

> *"Exception (old-name rewording in Claude instruction files, user-requested 2026-12-30: "2, make sure the `update and restart` button does this as well"): the `rename_sweep` SWEEP — same thread, gating, lock and re-lstat as the stale-name exception, and never in a linked worktree, a `.claude/worktrees/` checkout or a temp root — may additionally rewrite `~/.claude/CLAUDE.md` and `~/.claude/rules/*.md` (≤ 50 files), and no other file, replacing the whole word `tracker` (any case, never part of a hyphenated, dotted or underscored name) with `Bob` only where `rename_sweep._name_plan` classifies the mention as clear: outside fenced code blocks, inline code spans, URLs, paths, quoted words and `name:`/`name=` pairs; not after `a`, `an`, `any`, `another`, a possessive, `this`, `that` or a qualifier noun such as `issue`, `bug`, `time` or `habit`; preceded by `the` or by nothing; and either followed by `app`, `dashboard`, `server`, `UI`, `page`, `tab`, `service`, `config`, `settings` or `process`, or on a line that also names `ai-tracker`, `aitracker`, `Bob`, `bob-gap`, `bob-push`, `bob-add-contributor`, `make serve`, `python -m bob`/`aitracker` or port 8787/8790; plus the exact phrase `AI Session Tracker`. A preceding `the` is dropped unless one of those nouns follows, and a possessive `'s` is kept. Every other mention, and every mention in a shell profile, the fish config, `<repo>/.git/config`, `<repo>/.claude/launch.json` or a skill folder name, stays a report-only Setup item naming the file and line, never the line's text. The write uses the user-file exception's rails (regular file owned by this user with one link, never through a symlink, only when the result differs, same-directory temp renamed over the original after re-checking it did not change), with its own backup `<file>.bob-name-bak-<timestamp>` (`O_EXCL|O_NOFOLLOW`, mode `original & 0600`, at most one per file) and its own edit-once key `bare-edit:<path>` in `bob/rename_sweep.json`: a file this rail edited once is never edited by it again, and text the user restores stays report-only. When the same sweep has just rewritten that file's skill tokens, it re-checks the file and may make this edit in the same run. Each write is one stderr line naming the path, the replacement count and the backup name, never the text. No outbound network call is added."*

**Two amendments** to the existing user-file exception (lines 19-46), wording only:
- `(at most one backup per file)` → `(at most one backup per file for each rail; the old-name rail's backup is named in its own exception)`.
- `A path already edited once is never edited again:` → `A path already edited once by a rail is never edited again by that rail:`.
And in the stale-name exception (line 18): `Outside the writes listed in the user-file exception below,` →
`Outside the writes listed in the user-file exceptions below,`; and `manual fallback items and edited paths only` →
`manual fallback items and edited paths (some prefixed with the rail name) only`.

### Tests (Q4)
`tests/test_rename_sweep.py` (pure function, no fs):
1. `test_name_plan_classifies_mentions` — table, each row (input line → edited?, output):
   `restart the tracker after make serve` → `restart Bob after make serve`;
   `open the tracker dashboard` → `open the Bob dashboard`;
   `The tracker's port is 8790` → `Bob's port is 8790`;
   `AI Session Tracker notes` → `Bob notes`;
   `- tracker app keeps state in bob/` → `- Bob app keeps state in bob/`;
   unchanged + reported: `restart the Tracker after edits` (no anchor), `file it in the issue tracker (bob)`,
   `a tracker for Bob habits`, `` `tracker` palette id with Bob ``, `see https://x.example/tracker bob`,
   `name: tracker bob`, `"tracker" in launch.json bob`, a fenced block line `the tracker app`;
   not a mention at all: `tracker.theme`, `ai-tracker`, `TRACKER_AUTH`, `tracker-gap`.
   Also asserts `edit_lines`/`report_lines` for a 3-line mixed text.
   Red: drop rule 3(b)'s anchor requirement → `restart the Tracker after edits` gets edited.

`tests/test_rename_sweep_edit.py` (HermeticSweepTests, `self._roots()`, same helpers as
`test_claude_md_tokens_and_symlinked_rule` line 360):
2. `test_clear_old_name_is_edited_with_its_own_backup` — CLAUDE.md lines: clear, ambiguous, issue-tracker.
   check: one `bare-edit:` item, cls `edit`, `lines == [1]`; user items `bare-name:<p>:2` and `:3` only.
   sweep: line 1 rewritten, 2-3 byte-identical; exactly one `CLAUDE.md.bob-name-bak-*`, mode 0600, holding
   the original; stderr has the path, `1 replacements`, the backup name, and **not** the line text; the
   re-check has no `bare-edit:` item, still `:2`/`:3`. Red: remove `_ACTIONS["bare-edit"]`.
3. `test_old_name_edit_second_sweep_is_a_noop` — sweep twice; second run: no new backup, bytes unchanged,
   `rename_sweep.json` `edited` unchanged. Red: drop the ledger write in `_run_item`.
4. `test_restored_old_name_is_not_re_edited` — after the edit write the original back; check: no edit item,
   line 1 is a user item with reason containing `reverted`; sweep leaves the bytes. Red: check the ledger
   under the bare path instead of `bare-edit:<path>`.
5. `test_token_rail_edit_does_not_block_the_name_rail` — seed `rename_sweep.json`
   `swept.edited = {<CLAUDE.md path>: <sig>}` (the token rail's mark, as on this machine); CLAUDE.md has a
   clear mention; check yields the `bare-edit:` edit item and sweep edits it. Red: share the path key.
6. `test_tokens_and_old_name_in_one_file_finish_in_one_sweep` — file with `tracker-gap` and a clear
   mention; ONE sweep → `bob-gap` and `Bob` both present; `.bob-bak-*` holds the original,
   `.bob-name-bak-*` holds the post-token text. Red: remove the second pass (name edit is skipped), or
   remove the backup tag (name rail reuses `.bob-bak-*`, so only one backup exists).
7. `test_old_name_outside_claude_files_stays_report_only` — `.zshrc`, `<repo>/.git/config`,
   `<repo>/.claude/launch.json` each containing `the tracker dashboard runs on 8790 with Bob`; a symlinked
   rule file and a hard-linked rule file with the same line → all `user` items, bytes unchanged after sweep.
   Red: add the profile to the editable set.
8. Existing `test_bare_old_name_is_reported_with_file_line_never_edited` and
   `test_claude_md_tokens_and_symlinked_rule` must stay green unchanged (their lines are ambiguous or
   generic). If 8 needs edits, that is a classifier regression, not an expected change.

Modules: `test_rename_sweep test_rename_sweep_edit test_health test_bob_rename`, one per process.

---

## 3. Q2 — `conventions.md`: "the tracker" (this app) → "Bob", wording only

File `.claude/rules/conventions.md` (139 lines). Today 42 bare hits on lines 18, 53, 56, 58, 60, 62-67, 71,
76, 90, 96, plus 2 `tracker-created`.
- Rewrite (40 hits): `the tracker`/`The tracker` + verb → `Bob` + verb (`the tracker never` → `Bob never`,
  `the tracker opens` → `Bob opens`, …); `the tracker's own` → `Bob's own`; `a tracker terminal`/`pane` →
  `a Bob terminal`/`pane`; `tracker terminals`/`tracker panes`/`live tracker panes`/`one|other tracker
  terminal` → `Bob …`; `tracker-created` (2) → `Bob-created`.
- **Keep (2 bare hits):** line 18 `` `<repo>/dist/tracker.py` `` (a filename) and line 58 inside the
  user's quote `"… from the tracker app config itself, in the models section"`. Keep every path, label,
  env name and token: `ai-tracker*`, `aitracker*`, `com.aitracker.*`, `TRACKER_*`, `tracker-gap`,
  `tracker-push`, `tracker-add-contributor`, `.ai-tracker.bak`, `# >>> ai-tracker aliases`,
  `~/.ai-tracker-pending.lock`, `ai-tracker-*.log`. Conditions, paths, dates and quoted user words
  are byte-identical.
- Order: after §2's exception text is in (so the new paragraph is reviewed in its final file); the
  new paragraph is already written in Bob wording.
- Check (scratchpad script `verify_words.py old new`, also used by §4): word-level `difflib` over the
  file; every removed word ∈ `{the, The, tracker, Tracker, tracker's, tracker-created}`, every added word ∈
  `{Bob, Bob's, Bob-created}`, plus the §2 insertion/amendments as the only other hunks; and the bare hits
  left are exactly `18` and `58`. No unit test (it is a rules file, not shipped code).

---

## 4. Q3 — "tracker" (this app) → "Bob" in Python comments and docstrings, now

Inventory (tokenize, comments + first-statement docstrings, today): **108 hits in 37 files** — biggest
`tests/test_cr_rail_toggle.py` 22, `bob/models.py` 14, `tests/test_models_write.py` 7, `bob/config.py` 6,
`bob/agent_cli.py` 5, `hooks/drain-notes.py` 4, `bob/term_vt.py` 4; plus hyphen compounds
`tracker-created` 6, `tracker-issued` 5, `tracker-managed` 2, `tracker-launched/owned/side/made` 1 each.
`hooks/pre-commit` has none (its `tracker.py`/`test_tracker` are legacy filenames — keep). Non-docstring
string literals (178) and identifiers (60, `test_tracker.py`) are **out of scope**.

### Procedure (one decision-maker, cheap appliers, a mechanical verifier)
1. **Edit list (sonnet, one agent):** read each hit in context and write
   `reports/bob-visible-name-q3-edits.md`: per file, rows `path | line | old line | new line | why`. Keep
   (no row, listed under "kept" with the reason): `seq tracker`, `sequence tracker`, `issue tracker`, the
   palette id `tracker` / `tracker/classic`, `tracker.theme`-style keys, `tracker-next`, `tracker-gap|push|
   add-contributor`, `tracker.py`, `test_tracker`, quoted ids (`"tracker"`), anything in a user quote.
   Map: `the tracker` → `Bob`, `the tracker's` → `Bob's`, `a/the tracker terminal|pane` → `a/the Bob …`,
   `tracker-created|issued|managed|launched|owned|side|made` → `Bob-…`.
2. **Apply (haiku `sweeper`, ~6 agents in one message, ≈6 files each, disjoint):** apply exactly the rows
   for their files with Edit (old line → new line), nothing else; report files touched.
3. **Verify (haiku `gate-runner`):** scratchpad `verify_comment_only.py` over `git diff --name-only` vs the
   pre-Q3 commit:
   - every changed file is a `.py`/hook from the edit list;
   - `ast.dump(tree, include_attributes=False)` equal before/after after replacing every docstring
     `Constant` (first statement of Module/ClassDef/FunctionDef/AsyncFunctionDef) with `""`;
   - token streams equal as `(type, string)` lists excluding `COMMENT`, `NL` and docstring `STRING` tokens;
   - per changed comment/docstring, the `verify_words.py` rule (removed ⊆ `{the, The, tracker, Tracker,
     tracker's, tracker-<x>}`, added ⊆ `{Bob, Bob's, Bob-<x>}`).
   Then the touched test modules + `test_bob_rename`, one per process.
- **Excluded this round (logo session owns them):** `tests/test_ui_modules.py` (2 comment hits, next to its
  MANIFEST), `bob/web/index.html`, logo CSS. Listed in the edit file as "deferred: logo session" for a
  follow-up once that lands. `bob/web/**` is not in Q3 anyway (its comments already pass the round-1 guard).
- No new test: comments/docstrings are not user-visible and the verifier proves no code changed.

---

## 5. Sequencing (and why)

| Step | Who (model) | Files | Depends on |
|---|---|---|---|
| A1 Q1 prefix + tests + prefix guard | sonnet implementer | util.py, providers/claude.py, term_notes.py, test_tracker_lines, test_term_notes, test_plans, test_selfcheck, test_integration, test_bob_rename | — |
| A2 Q4 rail + tests | sonnet implementer | rename_sweep.py, test_rename_sweep.py, test_rename_sweep_edit.py | — |
| B  conventions: §2 exception + amendments, then §3 reword + verify_words | sonnet | .claude/rules/conventions.md | A2 (text must name the final symbols) |
| C  Q3 edit list → sweepers → verifier | sonnet → haiku ×6 → haiku | 37 files minus test_ui_modules.py | A1, A2 committed (Q3 touches rename_sweep.py, models.py and other files A1/A2 edit; running last avoids editing code another leg is changing) |
| D  one opus review (§1-§4, gap-aware) → reconcile → cheaper fixer | opus → main → sonnet | — | A-C |
| E  `/branch-sync` (logo session may have landed: expect test_ui_modules/index.html merges, not ours), full gate once (one module per process; OOM rule), `git diff 4f0f667..HEAD -- bob/update.py` empty, push branch, `/bob-push` | haiku/sonnet | — | D |

A1 and A2 touch disjoint files and run in parallel (A2 must not edit `tests/test_bob_rename.py`; its new
literals follow the guard note in §2). Commit each leg separately in the worktree (commit hook runs the
full gate: give the commit a >2 min timeout, `unset BOB_AUTH TRACKER_AUTH OR_KEY_CMD` first). Restart is
needed to see Q1 (server constant) and Q4 (sweep module) on the live 8790 service — that restart is the
user's Update and restart after `/bob-push`, never a `pkill`; worktree tests use test servers on their own ports.

## 6. Risky spot + fallback

**Q4 editing a line that does not mean Bob** (a user's CLAUDE.md that says "the tracker" for something
else on a line that also mentions Bob or port 8790). Mitigations already in the design: the anchor rule
is per line, generic/protected forms are never edited, only CLAUDE.md and rules are writable, one backup
per rail that holds the exact pre-edit bytes, the edit-once key, and the stderr line names the backup.
Fallback: `mv <file>.bob-name-bak-<ts> <file>` restores; the restored text is never re-edited;
`BOB_RENAME_SWEEP=0` turns the whole sweep off. If the opus review finds the anchor rule too loose, cut
to rule 3(a) only (strong nouns + `AI Session Tracker`) — one-line change in `_name_plan`, tests 1 and 2
adjust.

Secondary: Q3 accidentally touching code — caught mechanically by the AST/token verifier, not by review.
Q1: an old-prefix note in flight across the restart — covered by `_seen` accepting both prefixes (and
none is in flight on this machine today).

## 7. Decisions the user may want to overrule

1. **`the tracker` alone (no anchor on the line, no app/dashboard/… after it) stays report-only.** I chose
   the conservative side because a global CLAUDE.md can mean someone's issue/time tracker. Overrule →
   treat every unqualified `the tracker` in CLAUDE.md/rules as Bob (drop rule 3's "AND" clause); the
   round-1 test line `restart the Tracker after edits` would then be edited.
2. **Only `~/.claude/CLAUDE.md` and `~/.claude/rules/*.md` are auto-edited; shell profiles, git config and
   `.claude/launch.json` stay report-only**, and the name rail gets its own backup name
   (`<file>.bob-name-bak-<ts>`, not the brief's `.bob-bak-<ts>`) because the existing one-backup-per-file
   rule would otherwise reuse the token rail's older backup and lose the bytes just before this edit.
