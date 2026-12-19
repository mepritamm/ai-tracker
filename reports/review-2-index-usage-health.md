# Review 2: index cache, transcript fold, usage, Insights, retention, setup health

Reviewer: opus adversarial pass. Code: `ti-INT` at 23094a1 (range 7eaf456..23094a1) plus
`scratchpad/P93.patch` (setup health). Scope: fe106df, b02125c, 1315476, 8e2a626 (search index);
0f3b923, f669f2f, 87b0d80, 213e1e7 (transcript fold and cursor); 85a53d0 (usage accounting);
eca8404 (mix); 647ac12 (context series, peak meter); 2c35693 (Insights); 23094a1 (retention);
P93 (setup health). Nothing in the repo was edited. All paths below are relative to `ti-INT`.

Counts: 0 blocker, 3 major, 8 minor (2 of them left alone with a direction).

## What held up (checked, not just read)

- **Index is a strict superset of the scan.** `ClaudeProvider.index_text` (claude.py:3728) indexes
  exactly `_searchable_texts` per record, the same unit `_match_content` matches per term; terms
  are ASCII, so Python `.lower()` vs FTS case folding and `remove_diacritics 1` can only add false
  positives. Lone CR, U+2028, JSON escapes: index and scan split or decode the same way or the
  index is wider. Title-only hits are re-added in `search_sessions`/`search_auggie`. Complete=2
  (skipped) docs are always scanned. No false-negative path found.
- **Cold fold == warm fold.** Replayed the 3rd-largest real transcript (31 MB) into a scratch file
  in 15 appends cut at random offsets, one right after a newline and one inside a multi-byte UTF-8
  character; `util.file_fold` after each append equalled `util.fold_full` every time
  (14 incremental, 1 full, 0 mismatches). `TRACKER_FOLD=0` keeps hits and refolds on growth
  (test_transcript_fold.py:279). Fold state+result for the three largest real transcripts
  (59/58/50 MB) is 1.2-2.1 MB, well under `FOLD_ENTRY_MAX_BYTES` (8 MB).
- **First-seen tokens vs last cost per message id**: in 400 recent real transcripts every one of
  1,399 multi-line message ids carries identical usage on every line, so the split changes nothing
  today.
- **Contract shape**: `index.db*` gitignored (`git check-ignore` confirms all four names), file
  created 0600 with `O_NOFOLLOW`, `.bad` keeps 0600, one `.bad` kept (`os.replace`), handlers
  (`shortlist`, `rollups`, Insights) only open `mode=ro`, both sweeps clamp to 50 MB / 2 s and
  charge failed reads to the budget (8e2a626), fail closed with no `fcntl`.
- **Peak meter**: `ctx_peak_relative` is server-computed (claude.py:2571); SPA shows tokens and a
  bar relative to the largest agent, no percentage of a limit. Mix and series render with
  `esc()`/`textContent`; no XSS found in ext_insights.js, ext_health.js, the mix bar or series.
- **Health index row** has `fix: None` and the "Not checked yet" prefix for idle state; other
  unknown rows say "Not checked yet. Open Config → X."; health reads only caches
  (`claude_auth_cached`, `openrouter_peek`, `_AGENT_VERSIONS`, `models._cached`, noted service and
  retention) plus `~/.claude/settings.json`.

---

## F1 (major): on Python 3.8-3.10 any SQLite error kills both background threads

- **Defect.** `tindex.py:272-273` and `usage_acc.py:66-67` read `exc.sqlite_errorcode` and
  `sqlite3.SQLITE_CORRUPT` / `sqlite3.SQLITE_NOTADB`. Those constants (and the attribute) arrived in
  Python 3.11; `pyproject.toml` declares `requires-python = ">=3.8"`. On 3.10 the `except
  sqlite3.Error` handler itself raises `AttributeError`, which no outer `except` catches, so it
  escapes `sweep()`. The `run()` loops (tindex.py:354, usage_acc.py:424) have no guard, so the
  `tindex` and `usage-acc` threads die for the life of the process: the index freezes, rollups stop,
  and a corrupt file is never quarantined (even with the constants, `getattr(...,0)` makes `code`
  0 on <3.11, so corruption reads as a generic failure forever).
  Repro: `/opt/homebrew/bin/python3.10 -m unittest -k corrupt tests.test_tindex tests.test_usage_acc`
  → 6 errors, `AttributeError: module 'sqlite3' has no attribute 'SQLITE_CORRUPT'`
  (usage_acc.py:67). On 3.12 the same tests pass.
- **Fix direction.** Classify corruption without 3.11-only API; never let a sweep exception kill
  its thread. Do not widen what is quarantined (BUSY/LOCKED must still not quarantine).
- **Way.** Add one helper in `tindex.py`, used by both modules:
  `def is_corrupt(exc): code = getattr(exc, 'sqlite_errorcode', None); if code is not None: return code & 0xff in (11, 26)` (SQLITE_CORRUPT, SQLITE_NOTADB);
  else fall back to the message: `'malformed' in str(exc) or 'not a database' in str(exc)`.
  Replace tindex.py:272-273 and usage_acc.py:66-67 with it. Wrap the body of both `run()` loops in
  `try: sweep() except Exception as exc: _STATE.update(state='unavailable', reason=type(exc).__name__)`
  so the thread survives. Both providers are covered because the sweeps are provider-agnostic.
- **Test.** Existing corruption tests run red on 3.10 today; add a version-independent test that
  monkeypatches `sqlite3` to drop `SQLITE_CORRUPT` (or passes an `sqlite3.DatabaseError('file is
  not a database')` without `sqlite_errorcode`) and asserts quarantine happens and `sweep()` returns
  a status instead of raising; plus a test that a `run()` iteration raising `RuntimeError` leaves
  the loop alive (call the loop body once with `sweep` patched to raise).

## F2 (major): the two sweeps fight over the same flock, and each loser reports "unavailable"

- **Defect.** `tindex._lock_dbfile()` takes `flock(LOCK_EX | LOCK_NB)` on the database's parent
  directory; `usage_acc._transaction` calls the same function. flock locks belong to the open file
  description, so two `os.open` calls in one process conflict. `server.py:1442-1447` starts both
  threads back to back, both sweep immediately, then every 30 s + sweep time, so they collide at
  every boot and again whenever their periods realign. The loser gets `BlockingIOError` → caught
  as `OSError` → `_STATE = {'state': 'unavailable', 'reason': 'BlockingIOError'}` for 30 s, and
  usage accumulation loses that cycle.
  Repro (scratch db, no providers): hold `tindex._lock_dbfile()`, call `usage_acc.sweep()` →
  `{'state': 'unavailable', ..., 'reason': 'BlockingIOError'}`; the reverse gives the same for
  `tindex.sweep()`. P93 turns this into a user-visible false failure: `health.checks` maps
  `state == 'unavailable'` to `ok: False` and caches it 60 s, so the banner shows
  "Search index" as broken.
- **Fix direction.** Same-process contention is "busy", not "unavailable". Keep the flock as the
  cross-process guard; keep fail-closed when there is no `fcntl`. Do not make either sweep block
  a request handler.
- **Way.** Add `tindex.DB_LOCK = threading.Lock()`; both `tindex.sweep` and
  `usage_acc.sweep` take it (blocking, with a timeout of a few seconds) before `_lock_dbfile()`,
  so in-process sweeps queue instead of colliding. In both sweeps catch `BlockingIOError` from
  `_lock_dbfile` separately: leave `_STATE` as it was (or set `state='busy'` and keep `built_pct`),
  return, and let the next tick retry. In P93 `health.checks`, treat a reason of
  `BlockingIOError`/`busy` as `ok: None` ("checking"), not a failure.
- **Test.** In test_usage_acc and test_tindex: hold `_lock_dbfile()` from the test, call the
  sweep, assert `state != 'unavailable'` and `reason != 'BlockingIOError'` (red today). In
  test_health: `tindex.status` returning `{'state': 'busy'}` gives `ok is None`.

## F3 (major): Insights double-counts spend for history copied into more than one transcript

- **Defect.** `usage_latest` is keyed `(doc, mid)` (usage_acc.py:27) and `rollups()` sums
  `minute` rows across all docs (usage_acc.py:381); Insights adds them into the spend total
  (insights.py:68-77). A message id that appears in two transcripts (resumed / forked sessions
  carry copied history; `continued-in` jobs) is charged once per file. Measured on the 400 newest
  real transcripts: 1,308 of 16,914 usage-bearing message ids appear in more than one file (25
  files), and ~6.1% of output + cache-read tokens are duplicates; 465 of those ids share the same
  record uuid, i.e. verbatim copies. Insights "Spend" is overstated by roughly that much.
  Input → two `.jsonl` files each holding the same `message.id` with usage → actual: Insights total
  = 2× its cost; expected: 1×.
- **Fix direction.** Cross-session totals must count each provider message id once. Per-session
  detail cost (the fold's `cost_last`, per file) must NOT change: a session's own history is still
  its history.
- **Way.** Keep the per-doc tables. In `rollups()`, compute spend from `usage_latest` deduplicated
  by message id instead of from `minute.usd`: e.g.
  `SELECT ... FROM usage_latest l JOIN ucur u ON u.doc=l.doc WHERE l.rowid IN (SELECT MIN(rowid) FROM usage_latest GROUP BY mid)`
  (scope the GROUP BY by provider via `ucur.provider`; synthetic `_<line>` ids must stay
  per-doc, so exclude ids starting with `_` from the dedup). Return that as the `minutes` rows
  Insights already consumes (minute, model, who, usd, priced, unpriced). Auggie goes through the
  same `usage_latest` path, so both providers are covered; Auggie `billing` events have no mid and
  stay per doc.
- **Test.** test_insights / test_usage_acc: two Claude docs with the same `message.id` and usage
  (and one doc with a unique id) → `insights.build(...)['spend']['total']` equals the cost of the
  unique messages once (red today: double). A same-doc repeat still counts once (existing).

## F4 (minor): `/api/retention` can read every byte of old transcripts on each request

- **Defect.** `retention._identity` (retention.py:62) walks a transcript backwards until it has
  `entrypoint` and `cwd`. A file with no `entrypoint` (older Claude Code logs) is read end to end,
  each chunk scanned with a Python-level `enumerate` over bytes and every line `json.loads`ed,
  with no cache, inside the request handler, for every transcript. Repro: a 20 MB synthetic log of
  `{"type":"user",...}` lines without `entrypoint` → `_identity` takes 0.86 s; N such files cost
  N× that per Config open. On this machine's 449 files the call takes 1.13 s today.
- **Fix direction.** Bound the work per file and cache it; never change what is counted.
- **Way.** Read at most the last 1 MiB (modern logs carry `entrypoint`/`cwd` on every line); use
  `chunk.rfind(b'\n', ...)` instead of the per-byte list; memo `(path, size, mtime_ns) → (entry,
  cwd)` in a bounded dict; a file whose tail has no `entrypoint` counts as `unknown` (already the
  fallback). Claude-only by nature (Auggie has no retention), so no Auggie path.
- **Test.** test_retention: a file with 2 MiB of entrypoint-less lines plus nothing else returns
  `('', '')` after reading ≤ 1 MiB (patch `open` to count bytes read; red today), and a second call
  with unchanged stat does not reopen the file.

## F5 (minor): settings readers block forever on a FIFO

- **Defect.** `retention._settings` (retention.py:13) and P93 `health._hook` use a plain
  `open(path, 'rb')`. The retention path includes `<cwd>/.claude/settings(.local).json` where
  `cwd` comes from a transcript. If any of those is a FIFO, `open()` blocks the handler thread
  indefinitely (`/api/retention`, and `/api/health` for `~/.claude/settings.json`). The MCP reader
  already guards against this (`_mcp_json`, claude.py:47: `O_NONBLOCK` + `S_ISREG`).
- **Fix direction.** Open non-blocking and require a regular file; keep following symlinks
  (dotfile managers symlink `settings.json`, so no `O_NOFOLLOW`).
- **Way.** Reuse the `_mcp_json` shape: `os.open(path, os.O_RDONLY | os.O_NONBLOCK)`, `fstat`,
  return `None` (unknown) unless `S_ISREG`, then read ≤ 1 MiB + 1. Apply to `retention._settings`
  and `health._hook`.
- **Test.** `os.mkfifo` a `settings.json` in a temp cwd; `resolve_settings(cwd)` returns within a
  second with `days_source == 'unknown'` (run under a thread with a join timeout; hangs today).

## F6 (minor): retention wording and health verdict when retention is unknown or managed

- **Defect.** (a) `retention.summary` (retention.py:149) always says "Set cleanupPeriodDays in
  ~/.claude/settings.json to keep more", including when `days_source == 'managed'`, where a user
  setting cannot override it. (b) P93 health maps retention to `ok = at_risk == 0`; when retention
  is unknown (`days is None`) every CLI session is counted `unknown`, `at_risk` stays 0, and the
  row reports healthy.
- **Fix direction.** Advice only when the user can act on it; unknown is not healthy.
- **Way.** In `summary`, emit the "Set cleanupPeriodDays…" sentence only when `days_source` is
  `default` or `user`; for `managed` say it is set by managed settings. In P93 `note_retention`,
  also keep `days`; in `checks`, `ok = None` when `days is None`, else `at_risk == 0`.
- **Test.** test_retention: managed source → summary lacks "~/.claude/settings.json". test_health:
  `note_retention({'at_risk': 0, 'days': None, ...})` → retention row `ok is None`.

## F7 (minor): setup health reports optional features as failures, and greets every restart with unknowns

- **Defect.** P93 `checks` makes `openrouter` False with no key, `wrappers` False with no `mix`
  wrapper, and `auggie-version` False when Auggie is not installed; `test_check_branches_and_cache`
  pins these as failures. A Claude-only user sees a permanent warning banner. In addition the six
  cache-fed rows are `None` after every restart until Config is opened, and the banner shows
  `ok === null` rows, so every reload starts with a block of "Not checked yet" lines. Dismiss is
  per page load.
- **Fix direction.** This is a product decision for the user; recommended: an optional integration
  that was never configured is `ok: None` with no banner row (or hidden), and failures are only for
  things the user set up that are broken. Keep "Not checked yet" wording for rows the user has set
  up but that have not been checked.
- **Way.** In `checks`, `openrouter`: `None` unless the OpenRouter launcher is configured
  (`openrouter_peek()['launcher_configured']`); `wrappers`: `None` when no wrapper of any kind was
  ever recorded; `auggie-version`: `None` when `_AGENT_VERSIONS['auggie']` reports "not installed".
  In ext_health.js, show `ok === null` rows only when at least one `ok === false` row exists, or
  behind a "details" toggle. Update `test_check_branches_and_cache` accordingly.
- **Test.** test_health: no key and no launcher configured → `openrouter` `ok is None`; banner JS
  test: an all-`null` list keeps the banner hidden.

## F8 (minor): the queued-note hook check reads only user settings

- **Defect.** P93 `_hook()` reads `~/.claude/settings.json` only. A `drain-notes.py` hook defined in
  managed settings (`/Library/Application Support/ClaudeCode/managed-settings.json`, which the data
  note permits) is reported as missing → `ok: False`, "Configure the queued-note hook".
- **Fix direction.** Check every user-wide scope the data note allows; keep copying only the
  boolean.
- **Way.** Loop `_hook` over `(retention.MANAGED_SETTINGS, ~/.claude/settings.json)` with the F5
  safe reader; True if either has it, None if both unreadable, else False.
- **Test.** test_health: managed file with the hook, user file without → `ok is True`.

## F9 (minor): Insights note and oversized count describe the cache, not the window

- **Defect.** insights.py:63-65 always prints "costs before YYYY-MM-DD were computed when the cache
  was initialized or rebuilt", even when the whole window is after `rebuilt_at` (irrelevant) and at
  day granularity (a rebuild at 15:00 labels the morning's costs as "after"). ext_insights.js:38
  prints "oversized records skipped: N" where N is `COUNT(*) FROM oversized` over the whole cache,
  next to a windowed report.
- **Fix direction.** Say it only when it applies to the window; label cache-wide counts as such.
- **Way.** Add the note only when `since < rebuilt_at`, with local date and time. Either filter
  `oversized` to docs with activity in the window, or reword the SPA line to
  "oversized records skipped (whole cache): N".
- **Test.** test_insights: `rebuilt_at` older than `since` → note empty (red today).

## F10 (minor): a transient I/O race permanently disables incremental folding

- **Defect.** In `util._file_fold`, `_FOLD_LAST.in_advance = advance` (util.py:1209) stays True
  through the final `_fold_crc(fh, committed)` (util.py:1228). If the file is truncated between the
  `os.stat` and that read, `_fold_crc` raises `OSError('fold boundary changed')`; `file_fold`'s
  handler (util.py:1163) then calls `_fold_disable(kind)`, which turns incremental folding off for
  every transcript until restart and counts a "mismatch" that never happened.
- **Fix direction.** Disable only on evidence of a wrong fold (verification mismatch, or an
  exception from `fold.step`/`finish`); I/O errors are transient: drop the entry and fold fully.
- **Way.** Clear `_FOLD_LAST.in_advance` before the final `_fold_crc`, or catch `OSError` around it
  and fall back to a full fold without disabling. Claude-only (Auggie does not use `file_fold`).
- **Test.** test_transcript_fold: prime the cache, append, patch `util._fold_crc` to raise
  `OSError` only on the post-loop call → result equals `fold_full` and `kind not in
  util._FOLD_DISABLED` (red today).

## F11 (minor): synthetic error messages add zero points to the context series and a legend slot

- **Defect.** claude.py:3107-3116 appends a context point for every new usage record, including
  Claude Code's `<synthetic>` API-error messages, whose usage is all zeros (90 such records in 400
  recent transcripts). The sparkline then dips to 0 tokens, which is not real context. The same
  records reach usage_acc as model `<synthetic>`, appear in `SELECT DISTINCT model` and take one of
  the seven Insights legend slots with $0.
- **Fix direction.** Only real-model usage feeds the series and the legend; no other point is
  invented or dropped.
- **Way.** In `_tp_step`, append to `ctx_points` only when `real_model(msg.get("model"))` is truthy;
  in `_usage_line_events` skip usage events when `real_model` of the model is falsy (or exclude
  them from `series` in `rollups`). Auggie has no synthetic records; its path is unchanged.
- **Test.** test_context_series: a transcript with a `<synthetic>` zero-usage line between two real
  ones → series has two points. test_insights: synthetic usage → legend has no `<synthetic>` entry.

## F12 (minor, left alone): one record without `output_tokens_details` hides the thinking split

- **Observation.** `usage_mix_add` marks a component unknown for the whole session if any record
  lacks it; 3 of 95 recent sessions show "Thinking output: Not reported" because of 1-2 records.
- **Direction.** No change: unknown-unless-always-reported is the honest rule and the SPA already
  says "Not reported". If wanted later, report coverage ("reported for N of M messages") rather
  than guessing. Document in the PR.

## F13 (minor, left alone): lone CR is now one line in the detail fold, but not elsewhere

- **Observation.** `complete_lines` splits on `\n` only, so `{}\r{}` is one bad line
  (test_transcript_fold.py:91 pins it), while `_session_meta` (text mode, universal newlines),
  `index_text` (`bytes.splitlines`) and the scan (`str.splitlines`) still split on CR. Claude Code
  never writes a raw CR inside a record, so no real log differs.
- **Direction.** No change; it is deliberate and matches `wc -l`. Document the difference in the PR
  so a later reader does not "fix" one reader alone.

---

## Overall clean fix list

1. **F1** `tindex.is_corrupt(exc)` (codes 11/26 when `sqlite_errorcode` exists, else message
   match) used by tindex.py:272 and usage_acc.py:66; guard both `run()` loops so a sweep exception
   sets `unavailable` and the thread keeps running. Tests: corruption without 3.11 attributes;
   loop survives an exception.
2. **F2** `tindex.DB_LOCK` taken by both sweeps before the flock; `BlockingIOError` from the flock
   is "busy" (state kept, retry next tick); P93 health treats busy as `ok: None`. Tests: held lock
   → no `unavailable`.
3. **F3** `rollups()` builds spend rows from `usage_latest` deduplicated by provider message id
   (ids starting `_` stay per doc); per-session detail cost unchanged. Test: same id in two docs
   counts once in Insights.
4. **F4** `_identity` reads ≤ 1 MiB from the end with `rfind`, memoised by `(path, size,
   mtime_ns)`. Test: bounded bytes read, cache hit.
5. **F5** settings reads via `O_NONBLOCK` + `S_ISREG` in `retention._settings` and
   `health._hook`. Test: FIFO returns promptly as unknown.
6. **F6** summary advice only for default/user source; health retention `ok=None` when `days is
   None`. Tests for both.
7. **F7** (user decision) optional integrations never configured are `ok: None`; banner shows
   unknown rows only alongside a failure. Update `test_check_branches_and_cache`.
8. **F8** `_hook` checks managed and user settings. Test: managed-only hook is found.
9. **F9** rebuilt-at note only when `since < rebuilt_at`, with time; oversized line labelled
   "whole cache" (or windowed). Test: note absent for a window after the rebuild.
10. **F10** final `_fold_crc` OSError falls back to a full fold without disabling the kind. Test:
    patched `_fold_crc` raise leaves the kind enabled.
11. **F11** context points and Insights series only for real models. Tests: synthetic line
    excluded from series and legend.
12. **F12, F13**: no code change; document in the PR.
