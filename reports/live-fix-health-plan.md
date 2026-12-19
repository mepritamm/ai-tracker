# Plan: index health stuck on "building", plus a usage-cache health row

Worktree: `.claude/worktrees/live-fix-health`, branch `live-fix-health`, cut from `personal/main` @ `c13adbc`.
Source brief: `reports/HANDOVER-live-check-fixes.md` §2 (in the tracker-improvements worktree). Evidence:
`reports/live-check-api.md` rows "Health index" and "Index and usage DB", warning 2.

Scope fence: readiness rule in `tindex.sweep()` and health reporting only. `tindex.shortlist()`, the
providers' `search()` and the `/api/search` route are NOT touched (a parallel session owns the query path;
`perf/search-speed` currently has no diff to `tindex.py`). `shortlist()` never reads `_STATE['state']`
(only `reason == NO_FILE_LOCK`), so changing the state rule cannot change search results.

## 1. Confirmed cause (file:line on c13adbc)

`aitracker/tindex.py` counts a document as done only if the sweep *reaches* it before its deadline/byte
budget, and declares ready only if one sweep reaches every document:

- `tindex.py:203-206` — provider loop: once the 2 s deadline passes, `incomplete = True; break`; later
  providers are never enumerated and their documents never counted.
- `tindex.py:222-223` — `if time.monotonic() >= deadline or remaining <= 0: continue` runs BEFORE the
  "already indexed and unchanged" check at `tindex.py:226-229` (`done += 1`). So every document after the
  point where time or bytes run out is skipped *uncounted*, even though its `docs` row says complete.
- `tindex.py:280-284` — `state='ready' if done == total and not incomplete else 'building'`.

On a ~7 GB corpus with live sessions growing between 30 s sweeps, each sweep re-reads the changed live
transcripts first (sorted order), spends its time/bytes, and the unchanged complete documents behind them
go uncounted. Result: `building` almost forever while the DB holds 1,250/1,250 complete rows (evidence
table). The handover saw `ok: null`; the evidence run caught one lucky sweep (`ok: true`) — both are this
rule flickering.

Health side (`aitracker/health.py:144-155`): the index row carries no state or counts (only `state:
'updating'` on lock contention), and every non-busy detail says "search uses a direct scan meanwhile",
which is false when ready. There is no usage-cache row; `usage_acc` has no `status()` and its `_STATE`
(`usage_acc.py:176`) has no last-sweep time.

## 2. The new readiness rule (lives in `tindex.sweep`, after the document loop, before `db.commit()`)

"Ready = every known document is complete as of the last sweep." Counts come from the `docs` table after
this sweep's writes, not from which documents the loop happened to reach:

- For each provider that WAS enumerated this sweep: the document set is its enumerated ids. Ambiguous
  (duplicate) ids count done, as today. A unique id is done iff its `docs` row exists with `complete != 0`
  (`2` = always-scan also counts done, as today). Unvisited rows therefore count as they stood after the
  last sweep that touched them; rows this sweep left partial (`complete = 0`) and enumerated ids with no
  row are `pending`.
- For a provider NOT enumerated (deadline before `index_docs()`): only usable once the index has been
  ready before (below) — then its existing rows count (done/pending by `complete`). Otherwise the sweep
  cannot know the document set and the state is `building`.
- State:
  - not every provider enumerated AND never ready before → `building`
  - `pending == 0` → `ready`
  - `pending > 0` and ready before → `stale` (new or changed documents since; search already covers
    them by direct scan via `shortlist`)
  - otherwise → `building` (first build still in progress)
- "Ready before" is a persisted marker `cache_meta` key `index_ready_at` (time of the first ready sweep),
  written `INSERT OR IGNORE` in the same transaction as a ready result. `_writer()`'s schema-mismatch
  branch (`tindex.py:100-104`) deletes it together with the dropped tables; a quarantined corrupt file
  takes it with it. (`cache_meta` is shared with `usage_acc`; only this one key is touched.)
- `built_pct = round(100*done/total)` (100 when total is 0 and everything was enumerated); capped at 99
  while `pending > 0` or a provider went unenumerated.

### Exact changes — `aitracker/tindex.py`

- `_STATE` (line 41) gains `"total": 0, "pending": 0, "swept_at": None`. `docs` keeps meaning "done".
- `sweep()`:
  - drop the inline `done += 1` / `total += 1` counting (lines 218, 220, 228, 275) — or leave them unused;
    replace with a set `enumerated = {}` mapping provider prefix -> set of unique enumerated sids and a
    counter `ambiguous` per provider, filled where `docs` is listed (line 213-215).
  - new private helper, pure and unit-testable:
    ```python
    def _readiness(rows_by_provider, enumerated, ambiguous, ready_before):
        """rows_by_provider: {prefix: {sid: complete}}; enumerated: {prefix: set(sid)} for providers listed
        this sweep; ambiguous: count of duplicate ids. Returns (state, done, total, pending)."""
    ```
    `sweep()` fills `rows_by_provider` with one `SELECT sid, complete FROM docs WHERE provider=?` per
    provider from `_providers()` after the loop, reads `ready_before` from `cache_meta`, calls
    `_readiness`, writes the marker on `ready`, then commits.
  - `_STATE.update(state=..., docs=done, total=total, pending=pending, bytes_indexed=..., built_pct=pct,
    reason='', swept_at=time.time())`. `swept_at` is set only on a completed sweep (not on busy/unavailable).
- `_writer()`: in the `version != SCHEMA` branch add
  `db.execute("DELETE FROM cache_meta WHERE key='index_ready_at'")`.
- Keep the monotonic-call pattern on the provider-break path unchanged (the existing
  `test_deadline_does_not_report_unvisited_documents_as_ready` patches `monotonic` with exactly two values).

### Exact changes — `aitracker/usage_acc.py`

- `_STATE` (line 176) gains `'swept_at': None`; the successful `_STATE.update(...)` at line 374 adds
  `swept_at=time.time()`.
- New `def status():` mirroring `tindex.status()`: `dict(_STATE, state='unavailable',
  reason=tindex.NO_FILE_LOCK)` when `tindex.fcntl is None`, else `dict(_STATE)`.
- Its readiness rule is NOT changed here (the live 13-14% reading is a genuine build; see risks).

### Exact changes — `aitracker/health.py` (still read-only: in-memory status dicts only, no DB open)

Shared row shape for both progress rows, server-owned:
```
{id, ok, title, detail, optional, fix: None,
 state: 'ready'|'stale'|'building'|'updating'|'unavailable'|'idle',
 neutral: bool,                       # in-progress, not a failure: SPA renders muted
 progress: {docs, total, pending, built_pct, swept_at} | None}
```
- New `_progress_row(key, title, st, texts)` builds that shape from a status dict; `texts` is a small dict
  of per-state detail strings, so index and usage share one builder.
- `_index_row(idx)` replaces lines 144-155:
  - busy / `reason == 'BlockingIOError'` → state `updating`, ok None, neutral True (today's behaviour).
  - `NO_FILE_LOCK` → state `unavailable`, ok False, detail unchanged (keeps "direct scan" text).
  - `idle`/None → ok None, "Not checked yet. ... direct scan meanwhile." (unchanged text; existing test).
  - `building` → ok None, neutral True, "Building: {docs:,} of {total:,} documents indexed ({pct}%);
    search uses a direct scan for the rest meanwhile."
  - `ready` → ok True, "Up to date: {docs:,} of {total:,} documents indexed." (no direct-scan claim).
  - `stale` → ok True, neutral True, "{pending:,} new or changed documents are searched directly until
    the next sweep indexes them ({docs:,} of {total:,} indexed)."
  - other `unavailable` → ok False as today.
- `_usage_row(us)` — new row id `usage`, title "Usage cache", read from
  `sys.modules.get('aitracker.usage_acc')` (same lazy pattern as `agent_cli`/`models`; module absent →
  ok None "Not checked yet."): `ready` → ok True "Up to date ({docs:,} documents)."; `building` → ok None,
  neutral, "Building: {pct}% processed ({docs:,} documents)."; busy → `updating`; `NO_FILE_LOCK` → ok
  False "Unavailable on this platform (no file locking)."; other unavailable → ok False with reason.
  `progress.total/pending` are None for usage (it does not track them).
- `checks()` appends `_index_row(...)` then `_usage_row(...)`. 60 s cache unchanged (counts may lag ≤60 s;
  `swept_at` makes that visible).

### Exact changes — `aitracker/web/ext_health.js` (renders, derives nothing)

- Neutral class when `item.neutral === true || item.optional === true || item.state === 'updating'`
  (the last kept for compatibility).
- When `item.progress && item.progress.swept_at`, append ` (last sweep <rel>)` to the row text, `<rel>`
  from `Date.now()/1000 - swept_at` as "just now" / "N min ago" / "N h ago". Rows without progress keep
  the exact `title + ': ' + detail` text (existing node test asserts it).
- No restart-free path: this is a web/** change, so the page needs a restart to show it (report says so).

## 3. Tests first (each proved RED by reverting its fix)

`tests/test_tindex.py` (class `IndexTest`, existing `FixtureProvider`/`file()` helpers):
1. `test_complete_docs_behind_exhausted_budget_still_ready` — write `00-a.txt`, `01-b.txt`; `sweep()` →
   ready. Append `b'grown\n'` (6 bytes) to `00-a.txt`; `sweep(budget_bytes=6)` → a is re-read and
   exhausts `remaining`, b is skipped by `remaining <= 0`. Assert `state == 'ready'`, `docs == total == 2`,
   `pending == 0`. RED on base: `building`, `docs == 1`.
2. `test_complete_docs_behind_deadline_still_ready` — same, but a `ClockProvider(FixtureProvider)` whose
   `index_text` flips a module clock past the deadline (patch `tindex.time.monotonic` with a function
   reading that flag, 0.0 → 10.0). Assert ready. RED on base.
3. `test_new_file_after_ready_is_stale_not_building` — ready first; add `02-new.txt`, append to
   `00-a.txt`, `sweep(budget_bytes=<append size>)` so the new file is never reached. Assert
   `state == 'stale'`, `pending == 1`, `total == 3`, `built_pct < 100`; then `sweep()` → `ready`.
   RED on base (`building`).
4. `test_first_build_cut_short_is_building_not_stale` — fresh DB, two files, `sweep(budget_bytes=<first
   file size>)` → `building` (guards the marker; passes on base, protects against a wrong `stale`).
5. `test_schema_bump_clears_ready_marker` — ready, then set `PRAGMA user_version=0` through a direct
   connection, cut a sweep short → `building`, and `cache_meta` has no `index_ready_at`.
6. `test_swept_at_set_on_completed_sweep` — `swept_at` is a float after a sweep, unchanged on a busy return.
- Existing `test_deadline_does_not_report_unvisited_documents_as_ready` must stay green unchanged.

`tests/test_usage_acc.py`: `test_status_reports_swept_at_and_no_lock` — `status()` after a sweep carries
`swept_at`; with `tindex.fcntl` patched to None it reports unavailable/NO_FILE_LOCK. RED: no `status`.

`tests/test_health.py` (class `HealthChecks`):
7. `test_index_row_states_and_counts` — table over `tindex.status` mocks for ready/stale/building:
   ok True/True/None, `state`, `neutral` (False/True/True), `progress` docs/total/pending/swept_at
   echoed, ready detail has no "direct scan", building detail has "of 1,250". RED: no `progress`.
8. `test_usage_row_progress_and_absent_module` — `mock.patch.dict('sys.modules',
   {'aitracker.usage_acc': SimpleNamespace(status=lambda: {...})})` for building 14% / ready / no-lock,
   and `None` for absent → ok None "Not checked yet". RED: no `usage` row.
- Update `test_index_lock_contention_is_updating_not_failure` only to also assert `neutral is True`.
- `test_check_branches_and_cache`'s ok-False set: patch `aitracker.usage_acc` there to an idle status so
  the set stays exact.

`tests/test_health.py::test_both_views_hide_success_and_open_fix` (node): add one frame with
`{ok:null, neutral:true, state:'building', progress:{swept_at: now-120}}` → className
`setup-health-neutral` and text contains `last sweep 2 min ago`. RED with the old ext_health.js.

Red-proof procedure: write tests, run them on the unchanged code (fail), apply the fix (pass), then
revert each fix hunk one at a time with a scoped Edit (never `git stash`) and watch the matching test go
red. Run with `unset TRACKER_AUTH OR_KEY_CMD;`, one module per process (`python -m unittest
tests.test_tindex` etc.); full `make check` once, right before the push.

## 4. Sequencing

1. Tests 1-6 (tindex) red → `_readiness` + `sweep` + `_writer` marker → green. Search tests in
   `test_index_search.py`/`test_tindex.py` must stay green untouched.
2. `usage_acc.status()` + `swept_at` with its test.
3. health rows + tests 7-8.
4. ext_health.js + node test; `README.md:270` one sentence ("…and shows search-index and usage-cache
   progress").
5. Commit, `/branch-sync`, full gate, push `live-fix-health` to `personal`, `/tracker-push`. Restart is
   needed to see it (server + page change); the live 8790 service is not touched by this work.

Rationale: tindex first because the health row's states depend on it; the SPA last because it only
renders server fields.

## 5. Risky spot and fallback

- Risk: the readiness count moves from inline to a post-loop DB read; a mistake could report `ready`
  while documents are unindexed. Mitigation: `stale`/`building` both still route search through
  `shortlist()`'s own per-file stat freshness check, which is unchanged — a wrong state can never hide a
  result, only mislabel health. Tests 3 and 4 pin both directions.
- Risk: post-loop `SELECT` per provider adds work after the deadline. Bounded: one indexed query per
  provider over ~1,250 rows, no `stat`. Fallback if it shows in timings: keep the inline counters and only
  replace the "skipped past deadline" `continue` with a lookup in a per-provider dict loaded once.
- Risk: merge overlap with the search-performance session in `tindex.py`. This plan edits only `_STATE`,
  `_writer()`'s drop branch, `sweep()`'s tail and a new helper; `/branch-sync` resolves anything else.
- Known gap left (not fixed here): `usage_acc.sweep()` has the same shape (deadline check at
  `usage_acc.py:296` before the unchanged-doc check at `:303`); it may also flicker once its first build
  finishes. Its new health row shows build % and last sweep so that becomes visible; fix as a follow-up.

## Decisions the user may want to overrule

1. Three states, not two: `stale` (ok True, neutral, "N new or changed docs searched directly") is a new
   state, and it needs a persisted `cache_meta` marker `index_ready_at` to tell it from a first build.
   Alternative: in-memory flag only (simpler, but every restart starts as `building` until a clean pass).
2. The usage cache's own readiness rule is left as is (row added, rule unchanged); alternative is to apply
   the same "complete as of last sweep" rule to `usage_acc` in this branch.
