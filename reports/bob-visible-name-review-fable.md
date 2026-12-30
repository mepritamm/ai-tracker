# Bob visible-name review — non-runtime slice (fable)

Reviewer slice: everything outside runtime code. Worktree HEAD baf0c57, base personal/main 4f0f667.
Verdict on the implementer's "rename is complete" claim: **NOT COMPLETE** — the fix-flags skill and two
docs filenames still carry the old name, and the guard test that is supposed to catch this does not scan
them.

## Findings

### F1 (Medium) — fix-flags skill still names the app "tracker" in user-visible text

1. **defect**
   - `.claude/skills/fix-flags/SKILL.md:3` — skill `description:` reads "…the Claude Code session tracker
     app (bob.py)…" and "…flag an issue/gap in the tracker UI." A user opening `/fix-flags` in Claude Code
     sees "session tracker app" and "tracker UI".
   - `.claude/skills/fix-flags/SKILL.md:6` — heading `# Fix tracker flags`.
   - `.claude/skills/fix-flags/resolve.py:12` — docstring "…the claude-tracker project root relative to
     this script."
   - Repro: `git diff 4f0f667..HEAD -- .claude/skills/fix-flags/` is **empty** — the rename never touched
     this tracked, user-visible skill. `grep -niE 'tracker' .claude/skills/fix-flags/` returns the three
     lines above.
   - Secondary (pre-existing, same file, not caused by this rename but stale): `SKILL.md:3` "(bob.py)" and
     `SKILL.md:47` "Anything in `bob.py` itself — including the served HTML/CSS in the `PAGE` string" —
     the package is `bob/` and the page is assembled from `bob/web/*`, not a `PAGE` string.

2. **fix direction** — "session tracker app" → "Bob" (or "session dashboard"); "tracker UI" → "Bob UI";
   `# Fix tracker flags` → `# Fix Bob flags` (or `# Fix flags`); "claude-tracker project root" → "bob
   project root". **Must NOT change** the `aitracker/` fallback paths in `resolve.py:27,30,58,59` (pre-rename
   compat) or the `bob/flags.json` / `bob/deeplink_errors.json` primary paths.

3. **way** — edit the three lines named above. Optionally also fix the stale `bob.py`/`PAGE string` wording
   at `SKILL.md:3` and `:47` (→ "the `bob/` package" / "the served HTML/CSS assembled from `bob/web/*`").

4. **test** — the guard test `tests/test_bob_rename.py::VisibleNameGuardTests.hits()` does not scan
   `.claude/skills/`. Extend `hits()` to also glob `.claude/skills/*/SKILL.md` (and `*.py` docstrings) with
   the same `_bad()` matcher; red before the fix (it will report the three lines above), green after.

### F2 (Low) — `docs/*/tracker-improvements.md` filenames kept on a false premise

1. **defect** — `docs/design/tracker-improvements.md` and `docs/features/tracker-improvements.md` have had
   their *content* renamed (headings now "Bob improvements design" / "Bob improvements") but the *filenames*
   still say "tracker". The sweep report (`reports/bob-visible-name-sweep.md:177`) justifies keeping them
   with "links point at them" — but `git grep -nI "tracker-improvements" -- ':!reports' ':!dist'` returns
   **nothing**: there is no tracked link to either file. The only references are inside `reports/`
   (historical, itself kept). The justification is false.

2. **fix direction** — rename both files to `bob-improvements.md`. Nothing must change in their content
   (already renamed). No link needs updating (none exist).

3. **way** — `git mv docs/design/tracker-improvements.md docs/design/bob-improvements.md` and
   `git mv docs/features/tracker-improvements.md docs/features/bob-improvements.md`.

4. **test** — `git grep -l "tracker-improvements" -- ':!reports' ':!dist'` should return nothing after the
   rename (it already returns nothing, so the rename is safe); add a one-line guard if desired.

### F3 (Low) — README describes the same palette two ways (`tracker` vs `Bob`)

1. **defect** — `README.md:280` says the palette is "`tracker.palette` = `tracker` | `classic`, default
   `tracker` — the Control Room palette", while `README.md:282` says "**palette** (`Bob` — the default
   Control Room palette — or `classic` … stored in `tracker.palette`)". The stored id is `tracker` and its
   display name is `Bob` (`bob/web/ui.js:151` `{ id: "tracker", name: "Bob" }`). Two adjacent descriptions
   of one feature disagree on what the default is called — a "renamed in one copy but not its twin" case.

2. **fix direction** — reconcile the two bullets. Keep the stored id `tracker` (a KEEP code identifier);
   make the prose say the default palette is the one *shown as* "Bob". E.g. line 280 → "default `tracker`
   (shown as 'Bob')" or line 282 → "`tracker` (shown as 'Bob')". **Must NOT** rename the id `tracker`.

3. **way** — edit `README.md:280` and/or `:282` to use one consistent phrasing.

4. **test** — no automated test; a manual read. (The guard test's `KEPT` regex already exempts the quoted
   `tracker` id, so it will not catch this — it is a consistency nit, not a bare-name leak.)

### F4 (Low) — `hooks/drain-notes.py` writes "the tracker" into user-visible log lines

1. **defect** — `hooks/drain-notes.py:119-120` `_note("…the tracker wants a login… Restart the tracker so
   it republishes bob/token…")` and `:125` `_note("…is the tracker running, and is bob/port current?")`.
   These strings land in `bob/drain.log`, which the user reads to debug a stuck note. `git diff
   4f0f667..HEAD -- hooks/drain-notes.py` is empty — the rename missed it. (Note: the brief guessed
   `.githooks/`; the hooks live in `hooks/`. `drain-notes.py` is a Claude Code hook, not a git hook.)

2. **fix direction** — "the tracker" → "Bob" in the two `_note()` message strings. **Must NOT change** the
   `aitracker/` fallback paths at `:25,27,31,63` (pre-rename compat) or the `TRACKER_AUTH` fallback at `:34`.

3. **way** — edit the two message strings at `hooks/drain-notes.py:119-120` and `:125`.

4. **test** — `grep -niE 'the tracker' hooks/drain-notes.py` should return nothing after the fix (the
   docstring "no tracker" / "Finding the tracker" at `:21,24` are prose, not user-visible log text, but can
   be cleaned too).

### F5 (Low) — `hooks/pre-commit` legacy branch references pre-rename `tracker.py`/`test_tracker.py`

1. **defect** — `hooks/pre-commit` (the git hook) still has the dead legacy branch
   `elif [ -f test_tracker.py ]; then … python3 tracker.py --selfcheck && python3 -m unittest -q test_tracker …`.
   `tracker.py`/`test_tracker.py` are the pre-rename single-file names (now `bob.py`/`bob/`). The branch is
   unreachable in the current layout (the `ls tests/test_*.py` branch always matches first), but the names
   are stale. `git diff 4f0f667..HEAD -- hooks/pre-commit` is empty.

2. **fix direction** — either delete the dead `elif` branch, or rename `tracker.py`→`bob.py` /
   `test_tracker.py`→`test_bob.py` if the single-file fallback is still wanted. **Must NOT** touch the
   `unset BOB_AUTH TRACKER_AUTH` line (the `TRACKER_AUTH` fallback is a KEEP).

3. **way** — edit `hooks/pre-commit` (the `elif [ -f test_tracker.py ]` block).

4. **test** — none (dead code); a manual read.

### F6 (Minor) — the visible-name guard test does not scan CSS

1. **defect** — `tests/test_bob_rename.py::VisibleNameGuardTests.hits()` globs `bob/web/*.js`,
   `bob/web/index.html`, `bob/help_content.py`, and `README.md`, but **not** `bob/web/*.css`. The brief's
   goal #3 says the guard should cover "bob/web/** strings". A future `content: "tracker"` in a CSS file
   would slip through. (No such string exists today — `git grep -nI 'content:' bob/web/*.css` is clean.)

2. **fix direction** — add `bob/web/*.css` to the guard's scan (matching `content:` string literals only).

3. **way** — in `hits()`, add a loop over `glob.glob(os.path.join(self.ROOT, "bob", "web", "*.css"))`
   feeding a CSS-aware string extractor (or reuse `_line_hits`).

4. **test** — the guard test itself; add a `content: "tracker"` fixture to prove it goes red.

### F7 (Minor) — bob-gap check says "the word 'tracker'" but not literally "whole word"

1. **defect** — `.claude/skills/bob-gap/SKILL.md:251-252` says "…never the old name or the word 'tracker'.
   Check with `grep -niE 'tracker|aitracker'`…". The brief's goal #3 asks the skill check to say "whole
   word, bare 'tracker' included". The current text says "the word 'tracker'" (close) but not "whole word",
   and the grep is substring-based (over-inclusive, which is safe but not "whole word").

2. **fix direction** — add "whole word" to the wording, e.g. "…never the old name or the bare word
   'tracker' (whole word, any case)…". **Must NOT** change the KEEP allowlist that follows (it is correct).

3. **way** — edit `.claude/skills/bob-gap/SKILL.md:251`.

4. **test** — none (prose).

## Flagged — verbatim grant, ask user (do NOT rewrite without asking)

- `.claude/rules/conventions.md` — the exception texts (the `> *"Exception …"*` blocks, lines 17+) contain
  ~20+ occurrences of "the tracker" / "tracker terminal" / "The tracker …" naming the app (e.g. `:53` "the
  tracker itself sends nothing", "the tracker's own terminals"; `:58-67`, `:71,76,90,96`). These are the
  verbatim user-grant records; per the brief, flag but mark "verbatim grant, ask user" rather than
  proposing a rewrite. The **non-exception** rules (1–14, lines 1–16 and 130–145) are clean — no "tracker".

## Cleared (examined, no finding)

- `README.md` title "Bob - The Builder"; all 5 bare-"tracker" hits are KEEP (Upgrading section `:87,95`,
  localStorage keys `tracker.theme`/`tracker.palette` `:280,282`, palette id `tracker/classic` `:483`).
- README "Upgrading from ai-tracker" instructions correct for new names (`make service-uninstall`,
  `python3 -m bob --migrate-state`, `make service-reinstall`).
- README links to `docs/remote-access.md`, `claude-resume-command-matrix.md`, `session-isolation.md`,
  `session-switch-cache-plan.md` all resolve (files exist).
- No `example-user/ai-tracker` URL anywhere tracked; all repo URLs are `example-user/bob` (README:24, docs).
- `bob/help_content.py`, `CLAUDE.md`, `AGENTS.md` — zero bare-"tracker" hits.
- `.claude/launch.json` — does not exist (gitignored).
- `Makefile` — uses "Bob" throughout; `TRACKER_AUTH` fallback is a KEEP.
- `pyproject.toml` — name `bob`, description clean, `ai-tracker` command alias is a KEEP. (No
  `[project.urls]` section exists in base or HEAD, so there is no URL to point at example-user/bob — not a
  regression, but worth adding if a homepage is wanted.)
- `scripts/bundle.py` — header "Bob - The Builder", output `dist/bob.py`, no stale names.
- `.gitignore` — covers every new `bob/` state file the brief listed (flags, titles, mix, index.db*,
  gateway-settings/, migrate.lock via `bob/*.lock`, rename_sweep, service_watch, last_terms, last_login,
  seen, prompts, deeplink_errors, notes, note_queue, auto_mode_trust, config, port). No lost entry.
- `tests/` — 514 "tracker" hits are all code identifiers (`.tracker-next`, `html.tracker-readonly`,
  `tracker.uiState`/`tracker.palette`/`tracker.rail.mode`, `bg_parity:"tracker"`) — KEEP. The guard test
  `VisibleNameGuardTests` exists and passes (`python3 -m unittest tests.test_bob_rename.VisibleNameGuardTests` → OK).
- `aitracker/` alias package (`__init__.py`, `__main__.py`) — correct pre-rename alias, KEEP.
- `docs/remote-access.md`, `claude-resume-command-matrix.md`, `docs/design/`, `docs/features/`,
  `docs/implementation/` — clean (except the F2 filenames).
- Historical `docs/` plans/build-logs/handovers — intentionally kept per sweep report "Kept" section
  (dated records + verbatim user quotes); consistent with the brief's "historical reports/*" KEEP.
- `bob-push` / `bob-add-contributor` skills — gitignored local-only maintainer skills (README:449,546);
  not tracked, so their check text cannot be verified from the repo (pre-existing, not a rename regression).

## Overall clean fix list

1. F1 — fix-flags skill: "session tracker app"→"Bob", "tracker UI"→"Bob UI", `# Fix tracker flags`→`# Fix
   Bob flags`, "claude-tracker project root"→"bob project root" (SKILL.md:3,6; resolve.py:12); optionally
   fix stale `bob.py`/`PAGE string` (SKILL.md:3,47). Extend the guard test to scan `.claude/skills/`.
2. F2 — `git mv` the two `tracker-improvements.md` → `bob-improvements.md`.
3. F3 — reconcile README:280 vs :282 palette wording (keep id `tracker`, say "shown as 'Bob'").
4. F4 — drain-notes.py:119-120,125 "the tracker"→"Bob".
5. F5 — pre-commit legacy `tracker.py`/`test_tracker.py` → delete or rename to `bob.py`/`test_bob.py`.
6. F6 — guard test: also scan `bob/web/*.css`.
7. F7 — bob-gap check: add "whole word" wording.
8. Flagged (ask user): conventions.md exception-text "the tracker" occurrences — verbatim grants, no
   rewrite without user sign-off.
