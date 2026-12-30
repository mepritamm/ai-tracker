# Adversarial review: goal item 3 logic (rename_sweep bare-name check + guard test)

Reviewer: opus. Worktree `.claude/worktrees/bob-visible-name`, HEAD baf0c57, base 4f0f667.
Slice: `bob/rename_sweep.py` (`_c_bare_name`, `_BARE_RE`, `_BARE_KEPT_RE`, `_bare_hit`, and the sibling checks),
`tests/test_rename_sweep*.py`, and `tests/test_bob_rename.py::VisibleNameGuardTests`.

Gate run (this review): `tests.test_rename_sweep` 35 OK, `tests.test_rename_sweep_edit` 21 OK, `tests.test_bob_rename` 15 OK.
`git diff 4f0f667..HEAD -- bob/update.py` is empty (0 lines). That part of the claim holds.

Severity counts: HIGH 1, MEDIUM 5, LOW 5.

---

## H1. The CHECK now copies a line's text out of the user's files. The written rule forbids this, and the secret scrubber leaks short secrets.

1. **Defect.** `bob/rename_sweep.py:1297-1300` builds the item title as
   `"%s:%d mentions the old name: %s" % (short, n, _snippet(line))`. That title travels to `summary()`
   (:2157), then to `health.py:247-253` (the Setup row's `fix.items[].title`), then to `/api/health`, and also to
   `run_cli(check_only)` stdout (:2319). Two texts forbid copying line text. The rule-6 stale-name exception in
   `.claude/rules/conventions.md`, which this branch did not change, says the CHECK keeps "only paths, line numbers
   and the closed set of TRACKER_* key names ... never a line's text, a value or a file's contents". The module
   docstring (:14-16) says "No file text ... is ever stored in an item".
   The `_snippet` scrubber (`_SECRET_KV_RE` needs `key=`/`key:`, `_SECRET_LONG_RE` needs 24 or more characters
   mixing letters and digits) misses short secrets.
   Repro (run in the scratchpad against `make_roots`): put this in `.zshrc`:
   `alias db='mysql -u tracker -pS3cretPw1 prod'` and `# tracker vpn pin 482913 pass hunter2`. `check()` returns
   the titles `.zshrc:1 mentions the old name: alias db='mysql -u tracker -pS3cretPw1 prod'` and
   `.zshrc:2 ... pass hunter2`. Expected: `.zshrc:1 mentions the old name`, with no text from the line.
   The new test `test_bare_old_name_is_reported_with_file_line_never_edited` (tests/test_rename_sweep.py:~999)
   asserts `"restart the Tracker after edits"` is in the title, so the test locks the violation in.
2. **Fix direction.** Report file:line only. The user sees the line by running the row's command. Do NOT drop
   `lines=[n]`, the `sed -n 'Np' <path>` command, or file:line in the title. Do NOT try to fix this with a
   stronger scrubber: the rule bans the text outright. Amending the conventions exception is the only
   alternative, and it needs the user's approval. Not recommended.
3. **Way.** In `_c_bare_name`, set the title to `"%s:%d mentions the old name" % (short, n)`. Delete `_snippet`,
   `_SECRET_KV_RE`, `_SECRET_LONG_RE` and `_SNIPPET`. The skill-folder title may keep `name`, because names are
   paths and paths are allowed. Use `"skill folder %s uses the old name" % name`.
4. **Test.** In the existing test, replace `assertIn("restart the Tracker after edits", it["title"])` with
   `assertEqual(it["title"], "CLAUDE.md:2 mentions the old name")` and
   `assertNotIn("restart the", json.dumps(report))`. Add the `.zshrc` line
   `alias db='mysql -u tracker -pS3cretPw1'` and `assertNotIn("S3cretPw1", json.dumps(report))`. Both are red today.

## M1. The bare-name check re-reads files the earlier checks already read. That doubles their cost against the 2 MiB budget, so the launch-json check can be starved and its item silently dropped.

1. **Defect.** `_c_bare_name` (:1286-1291) re-reads CLAUDE.md, rules/*.md, every profile and .git/config. These
   are the same files `_c_claude_md` (:965), `_c_shell_profile` (:1016) and `_c_git_remote` (:1177) already read,
   and every read is charged to the shared `roots._read_budget` (`_READ_BUDGET` = 2 MiB, :1444).
   `_c_launch_json` runs next (:1431) and gets `None` from `_read` once the budget is spent.
   Repro: put six rules files of 200 KiB each (each under the 256 KiB per-file cap) in `~/.claude/rules`, and put
   `{"module": "aitracker.server"}` in `<repo>/.claude/launch.json`. `check()` then has no `launch-json` item.
   With `_c_bare_name` removed from `_CLASSIFIERS`, the item is present. The bare check is also silently partial:
   files after the budget runs out are skipped, and nothing says so.
2. **Fix direction.** Each file should cost the budget once per check. Keep the 256 KiB per-file and 2 MiB
   per-run caps exactly as they are.
3. **Way.** Add a per-check memo, `roots._texts = {}`, reset in `check()` next to `_read_budget`. Add a helper
   `_read_text_once(path, roots)` that returns the memoised text, or calls `_read_text(path, _budget(roots),
   follow=True)` and stores the result, including `None`. Use it in `_c_claude_md`, `_c_shell_profile`,
   `_c_git_remote`, `_c_launch_json` and `_c_bare_name`.
4. **Test.** Add `test_bare_name_does_not_starve_launch_json`: the six-file fixture above, then
   `_item(report, "launch-json:.claude/launch.json", "user")`. Red today.

## M2. A place the sweep already scans was missed: `<repo>/.claude/launch.json` is never checked for bare "tracker". The user's real file has one.

1. **Defect.** `_bare_paths` (:1251-1264) lists CLAUDE.md, rules, profiles and git config only. The user's real,
   gitignored `.claude/launch.json` (306 bytes) contains `{ "name": "tracker", ... }` and also `aitracker`.
   `_c_launch_json` reports only the `aitracker` part, and its command (see M3) never touches `"name": "tracker"`.
   After the user fixes the module, the stale launch name stays, and Setup never reports it.
   Expected: a `bare-name:<launch.json>:1` row.
2. **Fix direction.** Report-only, like the other bare hits. Never auto-edit this file. The `real.startswith(repo)`
   skip must not hide this file: it is inside the repo but is user-owned and gitignored.
3. **Way.** In `_bare_paths`, when `_repo_item_ok(roots)`, append `os.path.join(roots.repo, ".claude",
   "launch.json")`. In `_c_bare_name`, widen the exemption from the repo skip from `path != cfg` to
   `path not in (cfg, launch)`, and set `short` to `.claude/launch.json` for it.
4. **Test.** Fixture `launch.json` = `{"name": "tracker", "module": "bob.server"}`. Expect the bare-name item id
   `bare-name:<path>:1`, class `user`, and the file unchanged after `sweep`. Red today.

## M3 (exists on base, sibling check). The launch-json fix command contains backspace characters, so it does nothing.

1. **Defect.** `bob/rename_sweep.py:1316`: `cmd = "perl -pi.bob-bak -e 's/\baitracker\b/bob/g' %s"` is not a raw
   string, so `\b` becomes `\x08`. Measured: `repr(item["command"])` is
   `"perl -pi.bob-bak -e 's/\x08aitracker\x08/bob/g' ..."`. A user who pastes it gets a regex that never matches,
   and launch.json keeps `aitracker`. `test_user_launch_json_command_and_file_untouched` (:1035) only checks that
   `"aitracker"` and `"bob"` appear, so it stays green. It is the only string in the module containing a control
   character (AST scan).
2. **Fix direction.** Emit a literal `\b`. Change nothing else in the command.
3. **Way.** Make it a raw string: `cmd = r"perl -pi.bob-bak -e 's/\baitracker\b/bob/g' " + shlex.quote(path)`,
   or escape it as `\\b`.
4. **Test.** In `test_user_launch_json_command_and_file_untouched`, add
   `assertIn(r"s/\baitracker\b/bob/g", item["command"])` and `assertNotIn("\x08", item["command"])`. Red today.

## M4. The guard test cannot see 902 lines of `ext_cr_detail.js`.

1. **Defect.** `tests/test_bob_rename.py` `_js_hits` strips `/\*.*?\*/` across the whole file before it scans
   lines. `bob/web/ext_cr_detail.js:78` is the `//` comment `... concatenates every web/*.js file ...`. Its `/*`
   opens a fake block comment that runs to the next `*/`, 902 lines later. Mutation repro: insert
   `el.title = "Open in the tracker";` at line 300 or 700 and `_js_hits` returns `[]`. At line 990 the hit is
   reported. That file has visible strings this branch edited (16 lines in the diff). `shared.js:236` loses one
   more line the same way.
2. **Fix direction.** Strip comments without starting a block comment from inside a `//` comment, a string or a
   regex. Do not loosen what counts as a hit.
3. **Way.** Replace the regex strip with a small scanner over the whole text. It tracks the states code, `'`,
   `"`, backtick, `//` and `/* */`. Emit string literals with their start line number, and scan those. This also
   fixes M5's multi-line template literals.
4. **Test.** Add `test_guard_sees_past_slash_star_in_line_comment`. Write a temp file containing
   `// see web/*.js\nx = "open the tracker";\n/* c */\n`, then `assertTrue(list(self._js_hits(tmp)))`. Red today.

## M5. The guard's quoted-word allowlist and its per-line string matching let realistic stale labels through.

1. **Defect.** `KEPT` contains `(?<=['"`])tracker(?=['"`])`, which is case-insensitive. Any string that is
   exactly the word therefore passes: `_bad('document.title = "Tracker"')`, `label: 'Tracker'` and
   `` `Tracker` `` are all accepted. `STR` also runs per line, so the body of a multi-line template literal is
   never scanned. Measured with a probe file: `<h2>Tracker settings</h2>` inside a multi-line template, and
   `document.title = "Tracker"`, both pass. Only a single-line template on line 8 was caught.
2. **Fix direction.** Keep only the real stored ids: lowercase `tracker`, in comparison or assignment contexts
   (ui.js:121/124/147/151, ext_cr_dialogs.js:2591, ext_models.js:396). Every other whole-string occurrence must
   be flagged.
3. **Way.** Make that alternation case-sensitive and context-bound, for example
   `(?:===?|!==?|\bid\s*[:=]|:\s*)\s*(?<=['"])tracker(?=['"])`. A simpler option is an explicit set of
   `relpath:line-snippet` exemptions. Scan string literals over the whole text (M4's scanner) instead of per line.
4. **Test.** Extend `test_guard_catches_a_bare_mention` with `assertTrue(self._bad('document.title = "Tracker"'))`,
   plus a temp-file case with a multi-line template literal containing `Tracker`. Both are red today.

## L1. The guard does not cover user-visible strings in `bob/*.py`, and one stale string got through.

1. **Defect.** `bob/models.py:2115`: `raise ModelError("%s has no LiteLLM config the tracker can sync" % ...)`.
   Config → Models shows this error after a Sync on a wrapper with no LiteLLM config. The guard scans only
   `bob/web/*.js`, `index.html`, `help_content.py` and README. Server-rendered HTML (`server.py:92` login page,
   `deeplink.py:87` error page) and CSS are outside its scope too. They are clean today but unguarded. The goal
   names "served HTML (page.build_page output)", and the guard reads raw `index.html`, not `build_page()`.
2. **Fix direction.** Change the message to "... config Bob can sync". Extend the guard to cover the served HTML.
   Keep `FENCE_BEGIN` and the `bg_parity` value `"tracker"` (an internal enum, not shown).
3. **Way.** Edit models.py:2115. In the guard, add `page.build_page()` output, the login page builder in
   `server.py` and the `deeplink.py` page renderer. Optionally add an AST pass over the non-docstring `str`
   constants in `bob/*.py`, with a small exact allowlist (`FENCE_BEGIN`, `"tracker"` for bg_parity).
4. **Test.** The AST pass goes red on models.py:2115 today.

## L2. The bare-name tests cover only two of the scanned places.

1. **Defect.** Nothing tests rules/*.md, .git/config, skill-folder names, the repo-source skip or `_BARE_MAX`.
   Removing rules or git config from `_bare_paths`, or deleting the skill-folder loop, leaves every test green.
   The `.zshrc` fixture in test 1 has no `export TRACKER_*` line, so the shell-profile editor never runs, and a
   mutation that made that editor rewrite bare words would not be caught.
2. **Fix direction.** Add tests only. Change no code.
3. **Way.** In `test_rename_sweep.py`, add fixtures for `rules/x.md` ("the tracker"), `.git/config`
   (`[remote "tracker"]`), a skill dir named `tracker`, a `CLAUDE.md` symlinked into `roots.repo` (expect no item),
   51 hit lines (expect 50 items), and a `.zshrc` with both an export line and a bare word (expect the bare word
   unchanged after the sweep).
4. **Test.** Each one goes red under its mutation.

## L3. `VisibleNameGuardTests` sits below `if __name__ == "__main__": unittest.main()`.

1. **Defect.** `tests/test_bob_rename.py:202`. Running `python3 tests/test_bob_rename.py -v` executes 0
   VisibleName tests, because `main()` runs before the class is defined. Under `-m unittest` both run (measured).
2. **Fix.** Move the `__main__` block to the end of the file.
3. **Way.** A move only.
4. **Test.** Running the file directly lists both VisibleName tests.

## L4. The skill wording that goal item 3 asks for did not land.

1. **Defect.** The branch has no diff under `.claude/skills`. `bob-gap/SKILL.md:251-252` still reads "never the
   old name or the word 'tracker'", with `grep -niE 'tracker|aitracker'`. It does not say "whole word, bare
   'tracker' included". `bob-push` is gitignored (`.gitignore:54`), so it cannot be changed in this branch.
2. **Fix direction.** Change the bob-gap line to "whole word, any case, bare 'tracker' included". Edit bob-push
   locally, and say in the handover that it is outside git.
3. **Way.** Edit bob-gap SKILL.md:251-252. Use `grep -niwE 'tracker|aitracker'` there or keep the substring
   grep, but say which.
4. **Test.** None. This is doc text.

## L5. Known gaps to document, with no code change.

- Legitimate bare hits ("issue tracker", "time tracker") stay as permanent optional Setup rows. There is no way
  to dismiss them. This matches the goal ("report, never edit"), so the PR should say so.
- `_BARE_MAX` = 50 truncates silently. Consider one "+N more" row. Optional.
- Claude project memory contents (for example `MEMORY.md` "[Tracker server lifecycle]",
  `tracker-server-lifecycle.md:19`) cannot be scanned. The exception allows reading only the memory directory
  names, and slugs are hyphen-joined, so bare "tracker" can never match there. Document it. Widening the
  exception needs the user's approval.

---

## Cleared

- `bob/update.py` is unchanged: `git diff 4f0f667..HEAD -- bob/update.py` is empty.
- "issue tracker" is never auto-edited. Bare items are class `user`, and `sweep()` acts only on auto/update/edit.
  The claude-md editor replaces only the three `tracker-*` tokens. `test_rename_sweep_edit` asserts the line is
  unchanged, and it goes red if the editor touched bare words.
- `tracker-*` skills are still renamed. `_c_skill_link`, `_c_local_skill_dir` and `_c_claude_md` are unchanged.
  The edit test still asserts `bob-gap/bob-push/bob-add-contributor`.
- `_BARE_RE`: hyphen and underscore lookarounds keep `ai-tracker`, `tracker-gap`, `TRACKER_AUTH`, `.ai-tracker.bak`
  and `tracker_x` out. It is case-insensitive and catches "AI Tracker" and "AI Session Tracker". `_BARE_KEPT_RE`
  matches only Bob's own stored keys.
- The tests are hermetic. `default_roots()` returns None under test, so `check(None)` is empty. In linked
  worktrees `_sweep_refused` keeps the sweep off, and the check and Setup row still run, as the exception allows.
  `.git/config` resolves via `commondir`.
- Bounded reads: every bare read goes through `_read`, so the 256 KiB per-file and 2 MiB per-run caps hold. See
  M1 for the double charge.
- `follow=True` matches the existing claude-md, profile and git checks. Fish config is in `_PROFILE_FILES`.
- Setup row: `health.py:247` says "N need your action", and each item carries file:line (basename) and a command
  with the full path. `/api/health` is local-only (`server.py:795-798`).
- The memory dir names, uv receipt and last_terms/mix.json cwd checks look only at names, existence or paths, so a
  bare hit is not meaningful there (slugs are hyphen-joined).
- Templates in `bob/models.py` (WRAPPER/YAML/GATEWAY snippet) are clean. `FENCE_BEGIN` is kept on purpose: an
  exact-match contract (`l.strip() == FENCE_BEGIN`, :2083).
- On this machine the bare check finds no hits in CLAUDE.md, rules or profiles. The only real hit is launch.json
  (M2).

## Overall clean fix list

1. H1: `_c_bare_name` titles become `"<file>:<n> mentions the old name"`. Delete `_snippet` and the `_SECRET_*`
   regexes. Correct the test to assert that no line text is present, and add the `-pS3cretPw1` case.
2. M1: add a per-check text memo (`roots._texts`, `_read_text_once`) and use it in claude-md, shell-profile,
   git-remote, launch-json and bare-name. Add the starvation test.
3. M2: add `<repo>/.claude/launch.json` to `_bare_paths`, exempt from the repo skip. Add a test.
4. M3: make the launch-json command a raw string (`r"...\baitracker\b..."`). Assert it in the existing test.
5. M4 and M5: replace the guard's regex comment strip and per-line `STR` with a whole-text JS string scanner. Make
   the quoted-id allowlist lowercase and context-bound. Add the three red cases.
6. L1: models.py:2115 says "Bob". Add `build_page()`, the login page and the deeplink page (and optionally the
   bob/*.py str constants) to the guard.
7. L2: add the coverage tests (rules, git config, skill dir, repo skip, cap, export plus bare word in a profile).
8. L3: move `unittest.main()` to the end of tests/test_bob_rename.py.
9. L4: change the bob-gap SKILL.md:251-252 wording. Edit bob-push locally and state that.
10. L5: document in the PR body: no dismissal, a silent 50 cap, memory contents out of the exception's scope.
