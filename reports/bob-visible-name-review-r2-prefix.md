# Adversarial review r2: note prefix, Q4 auto-edit, comment pass (157acfb, 69253a7)

Reviewer: opus, adversarial. Worktree `chore/bob-visible-name`, head 69253a7, base personal/main 4f0f667.
Range: af249ff..69253a7, limited to the note prefix + Q4 rail (157acfb) and the comment pass (69253a7, without
conventions.md and CLAUDE.md). Nothing in the worktree was edited. All repro scripts are in the session
scratchpad (`r2p_*.py`).

**Counts: 0 high, 2 medium, 3 low.**

## Findings

### M1 (medium): `_name_plan` rewrites mentions that mean another tracker (breaks hard requirement (e))

- **Defect.** `bob/rename_sweep.py:1514-1530` (`_name_plan`). After a leading `the` (or nothing), a mention is edited when
  EITHER a `_NAME_NOUNS` word follows it (no anchor needed) OR `_NAME_ANCHOR_RE` matches *anywhere on the line*
  (`:1526`). The anchor is checked for the whole line, not for the mention, so a line that names Bob and also
  "the tracker" meaning Jira or Linear gets rewritten. The noun rule alone also rewrites issue-tracker phrases.
  Repro (`r2p_plan.py`, pure function, input → actual output):
  - `Jira is the tracker we use, Bob is the dashboard.` → `Jira is Bob we use, Bob is the dashboard.`
  - `Tracker is our Jira replacement; Bob only reads logs.` → `Bob is our Jira replacement; …`
  - `When the tracker flags a bug, tell Bob.` → `When Bob flags a bug, tell Bob.`
  - `Ask the tracker team; Bob is unrelated.` → `Ask Bob team; Bob is unrelated.` (garbled too)
  - `The tracker page in Confluence lists our bugs.` → `The Bob page in Confluence …` (no anchor at all)
  - `Use the tracker UI to file issues in Jira.` → `Use the Bob UI …` (no anchor at all)
  - `The tracker service in our k8s cluster (not Bob).` → `The Bob service …`

  Expected: unchanged, and listed as a report-only line. The code does match the conventions.md exception text
  ("either followed by app… or on a line that also names … Bob"), so the defect is in the agreed rule itself.
  The plan's risk section (plan-r2 §risk, lines 383-389) named this exact failure. The user's real
  `~/.claude/CLAUDE.md` and `rules/*.md` have no bare mention today (I ran the pure classifier on copies of the
  text), so nothing would be damaged on this machine now. Any later line like these would be damaged, though.
  There is a backup, but the edit is silent.
- **Fix direction.** Make the edit rule conjunctive: edit only when a `_NAME_NOUNS` word follows the mention AND
  the line carries an anchor, plus the exact phrase `AI Session Tracker`. Every other mention, including
  `the tracker` + anchor with no noun, becomes report-only. Do NOT change the protection rules (fence, backtick,
  URL, path, quote, `name:`), the backup/ledger rails, or which files the rail reads.
- **Way.** `_name_plan`, at `:1525-1529`: change `if nxt not in _NAME_NOUNS and not _NAME_ANCHOR_RE.search(body)` to
  `if nxt not in _NAME_NOUNS or not _NAME_ANCHOR_RE.search(body)`. The `the`-dropping branch at `:1535`
  (`prev == "the" … and nxt not in _NAME_NOUNS`) becomes dead code. Keep the possessive branch only when a noun
  follows `'s` (or drop it). In the same commit, update the conventions.md exception text ("followed by … **and**
  on a line that also names …"), because rule 6 requires the text to match the code exactly. Also update the stale
  comment at `:1365-1368`, which still says "Report-only … these lines are never edited".
- **Test.** In `tests/test_rename_sweep.py::test_name_plan_classifies_mentions`, add the seven lines above to
  `reported` (each unchanged, `report_lines == [1]`). With the current code they fail, so the test is red. Two
  current `clear` rows are no longer clear under the fix and move to `reported`:
  `restart the tracker after make serve` and `The tracker's port is 8790`. That is an expected change. Keep
  `open the tracker dashboard` clear only if the row gains an anchor (for example `… on 8790`).

### M2 (medium): `_safe_rewrite` keeps a stale backup, so the "one backup" may not hold the bytes that were replaced

- **Defect.** `bob/rename_sweep.py:437` and `:445`: on `changed` (the file moved between read and re-lstat) or a
  failed `os.replace`, the backup created in that call is left on disk. `_backup_bytes` (`:317`) then reuses any
  existing `<file>.bob-name-bak-*` on the next sweep. The next edit therefore replaces bytes that are in no
  backup. Repro (`r2p_bak.py`, temp HOME): v1 is read, the user saves v2 (adds `USER LINE ADDED`), and sweep 1
  returns `('changed', 0, 'CLAUDE.md.bob-name-bak-…')`. Sweep 2 returns `('rewritten', 1, same backup)`. The file
  is now `v2 … Bob dashboard\nUSER LINE ADDED`, but the backup holds only v1. Restoring the backup silently loses
  the user's v2 edit. Expected: the backup holds the exact bytes the rewrite replaced. This is a shared seam, so
  the token rail, the shell-profile rail and the settings-hook rail have the same problem.
- **Fix direction.** A backup created by a call that did not rewrite must not outlive that call. Keep the "at most
  one backup per file and rail" rule for the success path. Do not change the backup naming, the mode, or
  O_EXCL|O_NOFOLLOW.
- **Way.** In `_safe_rewrite`, record whether `_backup_bytes` created the file in this call: have it return
  `(name, created)`, or compare the `os.listdir` before and after. On the `changed` path (`:431-437`) and the
  `os.replace` failure path (`:438-445`), unlink that backup when it was created here, as the `check_tmp` refusal
  path already does (`:420-424`), and return `backup=None`. Callers only use `backup` for the log line on
  `rewritten`.
- **Test.** In `tests/test_rename_sweep_edit.py`, add
  `test_changed_since_read_leaves_no_backup_and_next_edit_backs_up_current_bytes`. Its transform writes v2 to
  the file, as in `r2p_bak.py`. Assert that after call 1 no `*.bob-name-bak-*` exists, and that after call 2 the
  backup bytes equal v2. Red today: the backup exists after call 1 and holds v1.

### L1 (low): the visible-name guard misses f-strings (Python 3.12) and `ai-tracker`/`aitracker` in visible text

- **Defect.** `tests/test_bob_rename.py:347` only scans `tokenize.STRING` tokens. On the Python 3.12.3 used here,
  f-strings tokenize as `FSTRING_START/MIDDLE/END`, so `print(f"restart the tracker {y}")` is never scanned. Also,
  `BARE` (`:220`) excludes hyphen-joined forms on purpose, so a user-visible `"restart ai-tracker now"` passes. The
  only `ai-tracker` check is the literal note prefix (`:405`). Repro (planted temp file through
  `_py_file_hits`): of the f-string line, the plain-string line and the `ai-tracker` line, only the plain-string
  line is reported. **No current miss:** I scanned every f-string middle and every non-docstring literal in `bob/`
  and `hooks/`. The only `ai-tracker`/`aitracker` literals are KEEP items (file names, plist labels, the fence,
  env names, the alias package). The one visible string, `ext_models.js:408`, names the `.ai-tracker.bak` file.
- **Fix direction.** Widen the scanner without widening the allowlist. Do not start flagging the KEEP literals.
- **Way.** In `_py_file_hits`, also scan `tok.type == getattr(tokenize, "FSTRING_MIDDLE", -1)`. Add a second,
  narrower check for `(?<![\w.-])(ai-tracker|aitracker)(?![\w-])` over the same web, served and Python-literal
  sources, with its own small ALLOW (the `.ai-tracker.bak`, `com.aitracker.*`, `# >>> ai-tracker aliases`, env and
  package literals).
- **Test.** Add two rows to `test_guard_catches_a_bare_mention`, run through a planted temp `.py` file:
  `f"open the tracker {x}"` and `"restart ai-tracker now"`. Both must be flagged. Red today.

### L2 (low): old notes show the literal `[ai-tracker note] ` in the SPA next to the "note delivered by Bob" chip

- **Defect.** `bob/providers/claude.py:3440` and `:3505` keep the prefixed text in `requests[].text`. Then
  `app.js:1841` and `ext_cr_detail.js:4243` render `md(r.text)`, so old notes read
  "note delivered by Bob / [ai-tracker note] …" and new ones read "… / [bob note] …". The prefix is shown twice,
  and the old name stays visible. This already happened at base, so it is not a regression. Nothing is shown twice
  as a request, mislabelled as user text, or loses provenance (see Cleared).
- **Fix direction.** Optional: no change is needed to meet the claim. If it is done, strip the prefix server-side
  (rule 5) and keep `from_tracker`.
- **Way.** In `parse_session`, after the ledger loop (`:3766`), set `request["text"] = strip_line_prefix(...)` for
  `from_tracker` rows. The ledger must keep running on the prefixed text first.
- **Test.** In test_tracker_lines, assert that a legacy-prefix row's `requests[-1]["text"] == "queued task"`.

### L3 (low): the Q3 verify script is unsound in two ways, though the conclusion holds

- **Defect.** `/private/tmp/claude-501/s/763579857901/scratchpad/verify_comment_only.py`:
  1. It compares `HEAD` with the working copy. Now that 69253a7 is committed, a re-run is vacuous (it always
     passes).
  2. The JS strip (`//[^\n]*`) is not string-aware. On any line whose string holds `//` (a URL), everything after
     it is dropped on both sides, so an edited literal there would be invisible.

  Docstring blanking does not hide a visible change: nothing in `bob/` or `hooks/` reads `__doc__` or
  `inspect.getdoc`.
- **Re-proof.** I wrote my own check (`r2p_verify.py`): a token-level comparison of 71a0ba5 against 69253a7 that
  drops comments and keeps every non-docstring literal, plus a string-aware JS/CSS strip. All 29 `.py` files and
  `ext_cr_detail.js` are equal outside comments and docstrings. `tests/fixtures/render_smoke/dom_shim.js` was
  flagged only because my stripper misread an apostrophe. Its diff is the single comment line `:402`
  ("the tracker's sprite" → "Bob's sprite").
- **Fix direction / way.** If the script is kept, take explicit revisions (`git show A:p` against `B:p`) and use a
  string-aware JS strip. **Test:** none (tooling).

## Cleared (checked, no defect)

- **Prefix constants** (`bob/util.py:6-22`). New text is typed only as `TRACKER_LINE_PREFIX`, by `term_notes.py:130`
  (typing) and `server.py:1694` (Stop-hook `prefixed`). Every reader uses `is_bob_line` or `strip_line_prefix`, so
  both prefixes are recognised:
  - `claude.py:600` (last human reply), `:781` (list prompt/title), `:3439` (queued), `:3504` (user message),
    `:3758` (ledger strip)
  - `plans.py:510/520`, `auggie.py:136`, `overview.py:57` / `claude.py:3870` (via `from_tracker`)
  - `term_notes._seen` (`:97`, so the late confirmation of a pre-update `unconfirmed` note still matches the old
    prefix)

  The only literal comparisons left anywhere are in tests. `tindex.py` and search do not classify note lines.
- **Revert-red.** Reverting the ledger strip to `lstrip()[len(TRACKER_LINE_PREFIX):]` makes
  `test_tracker_lines::test_legacy_prefix_note_keeps_ledger_provenance` fail with `KeyError: 'via'`. Legacy
  `_seen` is covered by `test_term_notes:1172`. Legacy title/goal/human-reply handling is covered by
  `test_selfcheck:735-737`, `test_plans:267/313-317/372` and `test_tracker_lines:53`.
- **Real transcript shapes** (read-only grep over 86 files under `~/.claude/projects` with the old prefix). Every
  hit is a mention inside tool_use, tool_result, thinking or assistant text. No user message starts with the old
  prefix on this machine, so nothing can be shown twice or mislabelled. The "about 900 lines" are discussion of
  the prefix, not delivered notes.
- **Drain hook.** `hooks/drain-notes.py` uses `os.path.abspath(__file__)`, not realpath, so when it runs from the
  old path through the compat symlink, `HERE` is the old path. `bob/port` and `bob/token` resolve through the
  symlink, with the `aitracker/` fallback. The Stop reason uses whatever prefix the server sends, and an old
  server's `[ai-tracker note]` is still recognised. The sweep's `_c_settings_hook` repoints only absolute
  `<old>/hooks/drain-notes.py`. A `~`/`$HOME` form is left alone and keeps working through the symlink.
- **Guard.** The old-prefix test (`test_bob_rename.py:405`) bans the joined literal in `bob/`, `hooks/`, `tests/`
  and `web/`. The only recognition site is `util.py:7`, written as a split literal. Typing is pinned by
  `test_integration:1778` and the drain and term_notes tests.
- **Q4 rail.**
  - The edit item exists only for `_claude_md_paths` (`:1594`). Shell profiles, `.git/config`, `launch.json` and
    skill-folder names produce only `cls: user` report items, which `_ACTIONS` never runs.
  - The edit-once key `bare-edit:<path>` is separate from the token rail's `<path>` key. Restored text is reported
    as "you reverted this" (`:1599-1617`).
  - The sig check runs before the action (`_run_item`). The temp file is O_EXCL|O_NOFOLLOW with the original mode
    and is renamed over the file only after a re-lstat. A symlink, an extra hard link, a foreign owner or a file
    over 256 KiB is refused. Rules files reached through a symlinked parent are refused (`_parent_real`).
  - The second-pass re-check after a token edit works (`test_tokens_and_old_name_in_one_file_finish_in_one_sweep`).
  - Classifier cases cleared:
    - kept and reported: issue/bug/time-tracker, Pivotal/Linear/GPS Tracker, backticks, fences (including an
      unterminated fence), URLs, paths, `tracker-gap`, Markdown table cells, `**tracker**`, `- tracker:`,
      `TRACKER`, `the tracker.` at the end of a sentence
    - known limitation, outside the spec: a 4-space indented code block is edited
- **Comment pass.**
  - `git grep -nIiwE tracker` gives 1116 hits. Every non-docstring string literal and f-string in `bob/` and
    `hooks/` with a bare `tracker` is a KEEP item (`models.py:600/2072/2999`, the `rename_sweep` literals). No
    print, `_log` or `stderr` line in `bob/` carries a bare `tracker`.
  - The 13 `tracker-*` tokens are the CSS classes `tracker-next`, `-readonly` and `-refreshing`, the
    `tempfile.TemporaryDirectory(prefix='tracker-…-selfcheck-')` prefixes in `cli.py:50/67/92/180`, and the skill
    tokens.
  - The rest are CSS, localStorage keys, test fixtures and test prose.
  - One stale item, before this range and outside the diff: `hooks/pre-commit:15` still runs
    `python3 tracker.py --selfcheck && … test_tracker` (no change; known, same as base).
- **Tests run** (each in its own process, `unset TRACKER_AUTH BOB_AUTH OR_KEY_CMD`), all OK:
  - test_rename_sweep 49, test_rename_sweep_edit 27, test_health 23, test_tracker_lines 22
  - test_term_notes 98, test_plans 74, test_drain_hook 6, test_bob_rename 21
  - test_selfcheck 17, test_integration 137

## Overall clean fix list

1. **M1:** `rename_sweep._name_plan:1526`: `and` → `or`. Drop the `the`-only and anchor-only edit branches, update
   the conventions.md exception text to match, and fix the stale comment at `:1365-1368`. Add the 7 repro lines to
   `test_name_plan_classifies_mentions.reported` and move the 2 rows that are no longer clear.
2. **M2:** `rename_sweep._safe_rewrite:431-445`: unlink a backup created in this call on `changed` or a replace
   failure. Add the race test in `test_rename_sweep_edit`.
3. **L1:** `test_bob_rename._py_file_hits:347`: also scan `FSTRING_MIDDLE`, and add a narrow
   `ai-tracker|aitracker` visible-text check with its own ALLOW. Add two planted guard rows.
4. **L2 (optional):** strip the note prefix server-side after the ledger loop, `claude.py:~3766`.
5. **L3:** no product change; fix the verify script only if it is reused.
