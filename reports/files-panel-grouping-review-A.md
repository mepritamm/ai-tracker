# files-panel-grouping — adversarial review A (server side)

Reviewer: opus, "assume the report is false". Scope: `aitracker/util.py` (`display_path`, `annotate_liveness`),
`aitracker/registry.py:333-334`, the `files` producers (claude.py, auggie.py, augment_ext.py), and
`tests/test_files_display.py`, `tests/test_links_liveness.py`, `tests/test_auggie_drilldown.py`.
Branch `files-panel-grouping` @ af274c9, base bd7ac33. No source was edited; mutation runs were done on a
copy of `aitracker/` + `tests/` in the session scratchpad.

## Verdict

**Mostly HOLDS, with one medium defect; the sub-claim "copy is disabled when an absolute path can't be resolved
without guessing" is REFUTED on a narrow edge.**

- Holds: one helper at the shared seam (`util.display_path`, applied post-merge in `annotate_liveness`, called once
  from `registry.parse_any`), so Claude, Auggie and augment_ext all get it. Shortening only collapses the cwd prefix
  and `$HOME`→`~`; the tail is never cut. The sibling-prefix guard (`/w/proj` vs `/w/proj2`) is correct. The helper
  does no filesystem I/O, opens no socket and writes nothing, so conventions §6 is unaffected. `entry = dict(f)` means
  provider or cached dicts are never mutated. No provider already emits `rel/dir/ext/absolute`, so no keys collide.
  5,000 paths take 36 ms, which is negligible.
- Tests go red: dropping the annotate loop turns 4 tests red across all three modules. Removing the cwd `+ os.sep`
  guard, setting `absolute = local` unconditionally, or dropping the `home == os.sep` branch each turns one test red.
- Tests stay GREEN under three mutants (see L2).

Severity count: **0 high, 1 medium, 5 low, 3 info/no-change.**

---

## M1 (medium): the collapse root is `meta.cwd`, and for Claude that is the LAST cwd (last value wins), so a Bash `cd` into a subdirectory leaves repo files at full length, and the folder groups shift during the session

- **Defect.** `registry.py:334` passes `meta.cwd`. `providers/claude.py:2776-2779` sets `meta[k] = o[k]  # last value wins`
  for `cwd`. When the session's shell cwd moves into a subdirectory, every file elsewhere in the repo falls through
  to the `$HOME` branch of `util.py:396-402`.
- **Repro (real data, 400 most recent transcripts on this machine).** 197 of 400 sessions record more than one cwd.
  In 67 of them the last cwd is a non-worktree subdirectory of the first. Of the 15 such sessions with edits, 4 show
  files unshortened. Example: first cwd `~/…/workspace/example-service`, last cwd `…/example-service/analytics/trace-readout`;
  the file `…/example-service/reports/foundry-prod-replacement-dev.md` displays as
  `~/Documents/Projects/AIengg/workspace/example-service/reports/foundry-prod-replacement-dev.md`, but the expected
  narration-style display is `reports/foundry-prod-replacement-dev.md`. That is exactly the screenshot symptom the
  plan sets out to fix. The `./` group also changes meaning each time the session `cd`s, so rows jump between groups
  from one ~2 s poll to the next.
- **Fix direction.** Collapse against the session's **project root**, not its momentary shell cwd. Keep anchoring
  relative paths for liveness on `cwd` exactly as today; liveness and dedupe behaviour must not change. Auggie and
  augment_ext have a single cwd and must keep their current output.
- **Way.**
  1. In `providers/claude.py` `parse_session`, also keep the ordered distinct cwds (the same idea as `_tail_scan`'s
     `cwd_hist`, `claude.py:539-542`).
  2. Derive `meta["root"]`: start from `meta.cwd`. While the current root is not a recorded worktree path
     (`worktree-state.worktreePath`, already read via `_WT_CACHE` / `claude.py:637`), replace it with the shortest
     earlier recorded cwd that is a strict path-prefix ancestor of it, using the `+ os.sep` guard. An unrelated last
     cwd (`/tmp`, another repo) stays as it is.
  3. `util.display_path(path, cwd=None, home=None, root=None)`: anchor with `cwd`, then collapse with `root or cwd`.
  4. `annotate_liveness(files, cwd=None, root=None)` forwards `root`.
  5. `registry.py:334` passes `meta.get("root")`.
  6. Auggie, augment_ext and any future provider need no change, because `root` falls back to `cwd`.
- **Test (red today).** In `tests/test_links_liveness.py` `TestMalformedFilePathDoesNotBreakTheRoute`, write a
  session whose rows carry `cwd=W` and then `cwd=W/sub`, with a Write of `W/reports/a.md`. Assert that
  `parse_any(...)["files"][0]["rel"] == "reports/a.md"`; today it is the full absolute path. Add a second case where
  the cwd moves `W` → `W/.claude/worktrees/x` and a `worktree-state` line is present, with a Write of
  `W/.claude/worktrees/x/a.py`; assert `rel == "a.py"`, so the worktree stays the root. Also add a unit case for
  `display_path(..., root=)` in `tests/test_files_display.py`.
- **Decision for the user:** this widens the change into `claude.py`. If that is too much, the minimal alternative is
  "collapse against the first recorded cwd unless the session is in a worktree". Either way it ships with the same
  red test.

## L1 (low): a relative `file_path` gets a guessed, copyable `absolute` in a multi-cwd session (REFUTES the "never guesses" sub-claim)

- **Defect.** `util.py:388` resolves a relative path through `_local_path(path, cwd)`, which joins it onto the
  *last* cwd. `util.py:393` then emits that join as `absolute`.
- **Repro** (`scratchpad/multicwd.py`). The rows are: cwd `A`, then Write `notes.md` (the file exists at `A/notes.md`),
  then cwd `B = A/.claude/worktrees/wt`. Actual: `absolute = "A/.claude/worktrees/wt/notes.md"`, and the copy button
  is enabled for a file that does not exist there; `alive` is also False. Expected: `absolute = "A/notes.md"`, or
  `None` (copy disabled). The same mechanism produces `absolute = "/w/proj/C:\Users\x\a.py"` for a Windows-style
  `file_path`.
- **Real-world rate:** 0 relative Claude `file_path`s in 2,385 Write/Edit calls across 400 transcripts. Claude Code
  sends absolute paths, and Auggie anchors with its per-session cwd in `auggie._abs`. So the risk is theoretical.
- **Fix direction.** Do not emit a copyable absolute for a relative input whose anchor is ambiguous. Liveness and
  dedupe must not change.
- **Way (cheap).** In `display_path`, when the raw `path` is relative (not absolute, not `~`, not `file://`) and the
  caller marks the anchor as ambiguous, set `absolute = None`. The caller is `registry.parse_any`, passing
  `ambiguous = len(recorded cwds) > 1`; this reuses the cwd list from M1. The alternative is to anchor at ingestion
  in `claude.py` with the line's own `o["cwd"]`, the way Auggie's `_abs` does, but that changes `path`, which
  click-for-diff relies on. **Recommendation: fold into M1 only if M1 lands; otherwise no change — known gap,
  document it in the commit.**
- **Test.** Use the `multicwd.py` shape as a `test_links_liveness` case and assert that `absolute` is `None` or the
  true `A/notes.md`. It is red today.

## L2 (low): test gaps — three mutants survive

All three run on a scratch copy of `tests.test_files_display`, `tests.test_links_liveness` and
`tests.test_auggie_drilldown`:

1. `local.startswith(home.rstrip(os.sep) + os.sep)` → `local.startswith(home)`: **stays OK**. Without the guard,
   home `/Users/u` with `/Users/uX/a.py` would give `~X/a.py`.
2. `cwd = os.path.normpath(cwd) if cwd and os.path.isabs(cwd)` → `if cwd`, which accepts a relative cwd:
   **stays OK**, because `test_relative_cwd_never_guesses_server_absolute_path` asserts only `absolute`.
3. Dropping `normpath` on cwd: stays OK. Harmless, because `rstrip(os.sep)` covers a trailing slash; this one needs
   no test.

There is also no test pushing an **augment_ext** session through `parse_any`. It inherits the seam, but the
tracker-gap rule asks for every provider.

- **Fix direction.** Add assertions only; no code change.
- **Way.** In `TestDisplayPath.test_display_paths`, add `('/hx/a.py', '/w/proj', ('/hx/a.py', '/hx', 'py', '/hx/a.py'))`
  with home `/h`. In the relative-cwd test, also assert `display_path('x.py','relative','/h')`
  → `dir is None` (see L3) or at least `rel != 'x.py'`. Optionally add an augment_ext seam case using the existing
  augment_ext test fixture, if one exists.
- **Proof.** Each new assertion is red under its mutant above.

## L3 (low): the returned shape is inconsistent

- Non-local entries (http(s), and relative with no cwd) **lack** the `absolute` key, `util.py:390-391`. A relative
  path with a relative cwd gets `absolute: None` but a non-null `dir` (`'relative'`), which contradicts plan rule 4
  ("not a local path → dir None"). Repro: `display_path('x.py','vscode-remote://ssh-remote+h/home/p')` →
  `rel 'vscode-remote:/ssh-remote+h/home/p/x.py'`; `normpath` garbles `//` and the row is grouped under that
  garbage folder.
- The client papers over the gap by **re-deriving** absolute (`ext_cr_detail.js:3038`:
  `f.absolute || (path starts with "/" ? path : "")`), which breaks conventions §5 (server owns policy). That line
  is out of this review's scope; flag it to the client reviewer.
- **Fix direction.** Make the server shape total: every string-path entry carries `rel/dir/ext/absolute`. Drop the
  client fallback.
- **Way.** In `display_path`, the early return adds `"absolute": None`. When `absolute is None` (the anchor was not
  absolute), return `{"rel": path, "dir": None, ...}`, the same as rule 4. The non-string entry path stays as it is,
  with no keys.
- **Test.** Assert `display_path('https://x/y', None, '/h')['absolute'] is None` and
  `display_path('x.py','relative','/h')['dir'] is None`. Both are red today: a KeyError and `'relative'`.

## L4 (low): the `ext` of a URL includes the query string and fragment

- **Repro.** `display_path('https://x.com/a/b.html?x=1#y')['ext']` → `'html?x=1#y'`. The client's "type" group header
  would read `HTML?X=1#Y`. It only fires if a `files` entry is a URL, which is rare.
- **Fix direction / way.** In the non-local branch, take the extension from `urlparse(path).path`, or return `""`
  for http(s). Do not change local paths.
- **Test.** Add `display_path('https://x/b.html?q=1', None, '/h')['ext'] == 'html'` (or `''`), plus the matching
  fixture. Red today.

## L5 (low, cosmetic): degenerate roots

- A file equal to cwd → `rel "."`, `dir ""`.
- The home directory itself (`/Users/u`, cwd `/w/proj`) → `rel "~"`, `dir ""`. The client labels `""` as `./`
  (project root), so an outside path is filed under the project root.
- Session cwd `/` → `/w/proj/x.py` shows as `w/proj/x.py` (no leading slash), and `$HOME` is never collapsed.
- **Fix direction / way.** In `display_path`, only treat cwd as a collapse root when `cwd != os.sep`. For `local == home`,
  return `dir None`, or `"~"` with rel `"~"`. **Recommendation: no change unless cheap.** These inputs are
  essentially never produced. If changed, add one `test_display_paths` case each.

## Info / no change

- **`/tmp` ↔ `/private/tmp` and other symlinked cwds** are not collapsed, because there is deliberately no realpath
  (no I/O). Scan of 600 transcripts: 0 alias mismatches. No change: known gap, documented.
- **Case-insensitive APFS** (`/Users/U/…` vs `/Users/u/…`) is not collapsed. No change; never observed.
- **A file in the primary checkout while the session is in a worktree** shows as `~/…/repo/…`. This is correct per
  the "collapse only cwd/home" rule. M1's root rule must keep this, because the worktree is the root.
- **Overengineering:** none found in the server diff. It is about 25 lines at the right seam. One redundancy:
  `display_path` recomputes `_local_path` and `expanduser` per unique entry, which `annotate_liveness` already did.
  It is measured as negligible, so leave it.

---

## Overall clean fix list

1. **M1:** add a project `root` (Claude: walk `meta.cwd` up through earlier recorded cwds, stopping at a worktree
   path; other providers fall back to `cwd`). Thread `root` through `registry.parse_any` → `annotate_liveness` →
   `display_path`, collapsing with `root or cwd` and anchoring with `cwd` unchanged. Tests: the subdir-cd case and
   the worktree case in `test_links_liveness.py`, and a `root=` unit case in `test_files_display.py`.
2. **L3:** make the shape total. Every string-path entry carries `absolute` (`None` when not resolvable). A
   non-absolute anchor returns `rel = path`, `dir = None`. Ask the client reviewer to drop the
   `ext_cr_detail.js:3038` fallback. Tests: the two asserts in L3.
3. **L2:** add the home sibling-prefix case and the relative-cwd `dir`/`rel` assertion. Optionally add an
   augment_ext seam case.
4. **L4:** take the URL `ext` from `urlparse(path).path`, with one assert.
5. **L1:** if M1 lands, set `absolute = None` for a relative raw path in a multi-cwd session, with a test. Otherwise
   no change; document it as a known gap.
6. **L5 and info items:** no change. Document them as known gaps in the commit message.
