# Bob visible-name review — runtime slice (sonnet)

Worktree: `~/Documents/Projects/AIengg/ai-tracker/.claude/worktrees/bob-visible-name`
HEAD `baf0c57`, base `personal/main 4f0f667`. Read-only review; no source edits.

Scope: goal item 1 at runtime — everything Bob shows a person from `bob/web/*`, `bob/*.py`,
`bob/providers/*.py`, including served HTML, CLI, startup/log lines, terminal titles, notify,
launchd/Setup text, generated wrapper/litellm text, and the JS/Python twins of those strings.

Method: `git grep -nIiwE 'tracker'` and `git grep -nIiE 'ai-?tracker|aitracker|ai tracker'` over
`bob/ scripts/`; a tokenize pass over every Python string literal (comments/docstrings separated);
a line-by-line review of every web hit; decoded the inline PWA manifest; built
`page.build_page()` and inspected the served HTML text nodes; traced the suspect strings through
the API to the SPA renderer; ran `tests.test_bob_rename.VisibleNameGuardTests` (passes, 2 tests).

## Findings

### 1. HIGH — `TRACKER_LINE_PREFIX`'s value is old-name text that Bob renders and types into sessions

**Defect.** `bob/util.py:6` is `TRACKER_LINE_PREFIX = "[ai-tracker note] "`. The constant *name*
is an identifier and can stay; its *value* is user-visible in three places:

- New notes are typed into a Claude pane with it: `bob/term_notes.py:130`
  (`line = util.TRACKER_LINE_PREFIX + text`) and returned to the drain hook by
  `bob/server.py:1694` (`"prefixed": TRACKER_LINE_PREFIX + note`), which emits it as the
  user-visible block reason at `hooks/drain-notes.py:135`.
- It is stored verbatim in `requests[].text` for every delivered note:
  `bob/providers/claude.py:3418` and `:3483` append `q`/`s` unchanged with
  `from_tracker: True`. I parsed a fixture containing
  `util.TRACKER_LINE_PREFIX + "hello"`; `parse_session()` returned
  `{'text': '[ai-tracker note] hello', 'from_tracker': True}`.
- Both renderers print that field verbatim next to the "note delivered by Bob" chip:
  classic `bob/web/app.js:1841` (`md(r.text)`) and control room
  `bob/web/ext_cr_detail.js:4243` (`mdHtml(ctx, e.text)`). Neither renderer contains any
  prefix-stripping logic (there is no `ai-tracker` literal in `bob/web/` outside the
  `.ai-tracker.bak` filename).

Concrete repro: deliver a queued note (or open any historical session that received one).
The request/prompt row reads "[ai-tracker note] hello"; the terminal shows the same line;
the Stop-hook block reason carries it too. Expected: no "ai-tracker" in any Bob surface.

The sweep's keep reason ("typed into sessions and matched in transcripts/hooks") describes
the compatibility constraint, not a reason to keep emitting the old brand. New output and
legacy recognition can be separated; the old literal does not have to remain the value.

**Fix direction.** Keep the `TRACKER_LINE_PREFIX` name and the `from_tracker` wire key.
Change the value used for newly emitted text to `[bob note] `. Keep recognizing
`[ai-tracker note] ` for old transcripts, but never emit it. Do not change note delivery,
claim/ledger semantics, or the `from_tracker` key.

**Way.**
- `bob/util.py`: set `TRACKER_LINE_PREFIX = "[bob note] "`; add
  `LEGACY_LINE_PREFIXES = ("[ai-tracker note] ",)` and a helper that returns the matched
  prefix (e.g. `line_prefix(text)`), with `is_bob_line()` delegating to it.
- `bob/providers/claude.py`: at both append sites (`:3418`, `:3483`), normalize a legacy
  prefix to the current one (or strip the prefix from display text) before storing
  `requests[].text`; update the ledger strip at `:3736` to use the matched-prefix helper
  so old and new notes both hash correctly. Keep `from_tracker: True`.
- `bob/term_notes.py`, `bob/server.py`, `hooks/drain-notes.py` need no literal edits: they
  already consume the constant / server `prefixed` value.
- `bob/plans.py` and the other `is_bob_line()` callers keep working through the helper, so
  legacy notes stay non-human.
- Tests that pin the old literal must move: `tests/test_term_notes.py:279-655` (expected
  typed bytes) and any fixture that should now exercise the new value.
  `tests/test_plans.py:313-316` should remain as legacy-recognition cases, with new-prefix
  cases added.

**Test (red before the fix).**
- `tests/test_tracker_lines.py`: assert `util.TRACKER_LINE_PREFIX == "[bob note] "`;
  assert `is_bob_line("[bob note] hi")` and `is_bob_line("[ai-tracker note] hi")`.
- Parse a fixture containing the legacy literal and assert
  `requests[-1]["from_tracker"] is True` **and**
  `"ai-tracker" not in requests[-1]["text"]` (fails today: the text is
  `[ai-tracker note] ...`). Parse a new-prefix fixture and assert the same.
- `tests/test_term_notes.py`: expected bytes become `b'[bob note] hello'` (fails today).

### 2. MEDIUM — `sync_aliases` refusal says "the tracker"

**Defect.** `bob/models.py:2115`:
`raise ModelError("%s has no LiteLLM config the tracker can sync" % os.path.basename(path))`.
It is returned to the browser by `api_wrapper_action` (`bob/models.py:2842-2843`,
`400 {"error": str(e)}`) and rendered by the Config → Models runner
(`bob/web/ext_models.js:252`, `status.textContent = ... j.error`). It is also stored as
`auto_sync.error` by `auto_sync_one` (`bob/models.py:1320-1321`) and rendered at
`bob/web/ext_models.js:405`. Neighbouring refusals in the same module already say "Bob"
(`:1799`, `:1804`, `:1881`, `:1957`).

Concrete repro (run in the worktree): patch `models._cached()` to
`[{"path": "/tmp/claude-or"}]` and `models.wrapper_entry()` to
`{"kind": "or-lib", "config_dir": "/tmp"}`, then call
`models.sync_aliases("/tmp/claude-or")`. Actual:
`claude-or has no LiteLLM config the tracker can sync`. Expected:
`claude-or has no LiteLLM config Bob can sync`.

**Fix direction.** Change only the display text to "Bob". Do not change the refusal
condition, the `ModelError` type, or any sync behaviour.

**Way.** One-line edit at `bob/models.py:2115`. Sibling check: the other user-facing
`ModelError` strings in `models.py` already use "Bob"; the only remaining non-docstring
"tracker" literals in that module are the fence markers, `.ai-tracker.bak`, the
`bg_parity` wire value, the `TRACKER_AUTH` env name, and the legacy `aitracker` path
component, all legitimately kept.

**Test (red before the fix).** In
`tests/test_models_write.py::test_refuses_unscanned_or_non_mix_path_and_symlinked_yaml`
(`:104-112`), replace the bare `assertRaises` for `orp` with
`with self.assertRaises(models.ModelError) as cm: models.sync_aliases(orp)` and assert
`str(cm.exception) == "claude-or has no LiteLLM config Bob can sync"`.

### 3. LOW — two Setup titles in `rename_sweep` are app-authored old-name prose (plus one latent sibling)

**Defect.**
- `bob/rename_sweep.py:1202`: title `"remote %s still points at ai-tracker; left alone"`
  for a non-`personal` remote.
- `bob/rename_sweep.py:1330`: title `"uv tool ai-tracker is installed"`.
- `bob/rename_sweep.py:776`: reason `"not a tracker-managed wrapper"` (same stale prose;
  currently latent, see below).

The first two are not search patterns; they are `_item` titles. `summary()` includes
`cls == "user"` items (`bob/rename_sweep.py:2174-2185`), `bob/health.py:249-253` copies
`title` into the `/api/health` `fix.items`, and `bob/web/ext_health.js:68-76` renders
`entry.title` in Setup status. So a person opening Setup sees the old name in Bob-authored
sentences. The sweep's blanket keep reason for this file ("its literals are what it
searches for") does not cover display prose. The `:776` reason is not copied by
`health.py` (only title/command/dialog are), so it is not visible today; it should still be
corrected with its siblings.

Concrete repro:
- Put `url = git@github.com:acme/ai-tracker.git` under `[remote "origin"]` in the test
  repo and run the rename check. Setup's "Rename leftovers" fix list shows
  "remote origin still points at ai-tracker; left alone". Expected Bob-era prose, e.g.
  "remote origin still points at the old repository name; left alone".
- Create a fake `uv-receipt.toml` under the uv tools `ai-tracker` dir. Setup shows
  "uv tool ai-tracker is installed". Expected e.g. "the pre-rename uv tool is installed".

**Fix direction.** Rephrase only the app-authored prose. Keep every detection regex,
item id, `path`, and `command` exactly as-is: the commands must still name the real
artifacts (`uv tool uninstall ai-tracker`, `launchctl ... com.aitracker.*`, etc.), and
bare-name report titles that quote a user's file (goal 3) must keep quoting it.

**Way.**
- `bob/rename_sweep.py:1202` → `"remote %s still points at the old repository name; left alone"`.
- `bob/rename_sweep.py:1330` → `"the pre-rename uv tool is installed"` (the command below
  it still names `ai-tracker`).
- `bob/rename_sweep.py:776` → `"not a Bob-managed wrapper"`.
- Update the pinning tests `tests/test_rename_sweep.py:1011-1012` and
  `tests/test_rename_sweep_edit.py:563-564`; add a title assertion to
  `tests/test_rename_sweep.py::test_user_uv_tool_uses_temp_root` (`:1047-1053`) and a
  reason assertion to `test_update_wrapper_edited_is_required_user_item` (`:874-876`).

**Test (red before the fix).** Assert the three new strings, and assert the two Setup
titles do not match `(?<![\w-])tracker(?![\w-])` / `ai-tracker`. Do not assert the whole
report is old-name-free: bare-name findings intentionally quote user text.

## Cleared (examined, not findings)

- `bob/web/index.html:3,10` — `<title>Bob - The Builder</title>` and
  `apple-mobile-web-app-title=Bob`; decoded the base64 manifest: `name="Bob - The Builder"`,
  `short_name="Bob"`, no old name/description.
- `bob/web/app.js:1597,2318` — `document.title` is `title + " · Bob"` and
  `"Bob - The Builder"`; `ext_vt.js:4365` is only a stale comment.
- `bob/web/**` — no old name in `aria-label`, `title=`, `placeholder=`, `confirm()`/`alert()`,
  toasts, empty states, notification titles, or terminal pane titles. Remaining hits are
  identifiers/stored state: `tracker-next`, `tracker-readonly`, `tracker-refreshing`,
  `tracker:session-error`, `tracker.uiState`, `tracker.theme`, `tracker.palette`,
  `tracker.rail(.mode)`, `tracker.next.seen`, palette id `tracker` (display name "Bob"),
  `from_tracker`, `bg_parity: "tracker"`, `trackerIsLocal`/`trackerReadOnly`.
- `bob/web/ext_models.js:408` — `.ai-tracker.bak` is the real backup filename, not prose.
- `bob/web/vendor/xterm.js` — `Tracker` symbols belong to the vendored library.
- `bob/page.py:7-52` — every substitution marker still exists in its web source; built
  `build_page()` (2.3 MB) and found no old name in HTML text nodes.
- `bob/help_content.py` — no `tracker`/`ai-tracker` hit; Help/Setup copy says Bob.
- `bob/cli.py:12-27,236-240` — `--help`/`--version` say `bob`; temp prefixes at
  `:46,63,88,176` are unshown temp-dir names; `AITRACKER_SERVICE_PID` at `:274-276` is the
  real legacy env fallback.
- `bob/server.py` — startup, HTTP error, login and deeplink strings say Bob;
  `.ai-tracker-pending.lock` at `:1868` is opened read-only and never created.
- `bob/deeplink.py:90,101` — title/back-link say Bob.
- `bob/schedule.py:19-26,82-102,295-328` — new labels are `com.bob.*`, ProgramArguments
  `python -m bob`, logs `bob-{server,pending}.log`; `com.aitracker.*`,
  `.ai-tracker-sched-optout`, `ai-tracker\pending`, and `TRACKER_*` at
  `:22-23,122,194,315-318,383` are real cleanup/compat identifiers.
- `bob/models.py:2072-2073` — the full fence line is a byte-for-byte on-disk contract
  (comment at `:2068-2071`); `:656,2151,2533,2601` `.ai-tracker.bak` are real filenames;
  `:600,2999` `bg_parity` is a wire value; `:2680` `TRACKER_AUTH` is an env name;
  `:1586` `aitracker` is the real legacy path component. Wrapper/YAML/hooks templates and
  echo lines say Bob.
- `bob/notify.py`, `bob/accounts.py` (User-Agent `bob`), `bob/health.py`,
  `bob/help_state.py`, `bob/update.py`, `bob/pending.py` — no old name in user-facing
  strings; `bob/update.py` diff against base is empty.
- `bob/agent_cli.py`, `bob/gateway.py`, `bob/registry.py`, `bob/store.py`,
  `bob/term_vt.py`, `bob/term_launch.py`, `bob/term_gate.py`, `bob/term_run.py`,
  `bob/tindex.py`, `bob/plans.py`, `bob/overview.py`, `bob/providers/*.py` — remaining
  hits are comments/docstrings or the `from_tracker` wire key.
- `bob/rename_sweep.py` — search/cleanup literals, artifact ids, paths and commands
  (`com.aitracker.*`, `.ai-tracker-pending.lock`, `dist/tracker.py`, old log/temp names,
  `TRACKER_*`, `ai-tracker` URLs/package names in commands) are real artifacts;
  bare-name report titles intentionally quote user files (goal 3).
- `scripts/run_tests_parallel.py` — only test-module names/comments.

## Out-of-slice observation (not counted here)

`hooks/drain-notes.py:119-125` writes "the tracker wants a login" / "is the tracker
running" into `bob/drain.log`, a file the user is told to read. If goal 1 covers hook log
lines, that belongs to the hooks/docs reviewer; the hook's `additionalContext`
(`:141`) already says "bob dashboard".

## Overall clean fix list

1. `bob/util.py:6-9` — new `TRACKER_LINE_PREFIX = "[bob note] "`, legacy prefix tuple and
   matched-prefix helper; `is_bob_line()` uses the helper.
2. `bob/providers/claude.py:3418,3483,3736` — normalize/strip the legacy prefix before
   storing `requests[].text`; ledger stripping uses the matched prefix. Keep
   `from_tracker` and all provenance behaviour.
3. `bob/models.py:2115` — "Bob can sync".
4. `bob/rename_sweep.py:1202,1330,776` — Bob-era prose; leave detection, ids, paths,
   commands and user-file report snippets untouched.
5. Tests — update `tests/test_term_notes.py` expected bytes; add new/legacy prefix
   assertions in `tests/test_tracker_lines.py` and `tests/test_plans.py`; assert the
   `sync_aliases` message in `tests/test_models_write.py`; update the two rename-sweep
   title assertions and add the uv-title / wrapper-reason assertions.
6. Optional hardening: `tests/test_bob_rename.py::VisibleNameGuardTests` currently scans
   only `bob/web/*.js`, `index.html`, `help_content.py` and README, so it passes while
   findings 1 and 2 exist. Consider a tokenize-based scan of non-docstring Python string
   literals for bare `tracker` **and** `ai-tracker`/`aitracker`, with an explicit allowlist
   for the kept forms (the legacy prefix used only for recognition, the fence, `.ai-tracker.bak`,
   env/path/labels), or keep the targeted assertions above.
