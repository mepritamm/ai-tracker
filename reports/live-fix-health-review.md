# Adversarial review: live-fix-health (commit 00fae57 on personal/main c13adbc)

Reviewer brief: assume the implementer's report is false. Inputs read: `reports/live-fix-health-plan.md`,
`reports/live-fix-health-impl.md`, the commit diff per file, surrounding code by line range.

## Verdict

The headline symptom is fixed: complete documents behind a sweep's deadline or byte budget now count, and the
index no longer reports `building` forever on a corpus whose rows are all complete. The marker does not touch
the search path (`shortlist()` is byte-for-byte unchanged and never reads `cache_meta`). Health does no I/O and
no writes in the request handler (it copies `tindex.status()` / `usage_acc.status()` dicts). The SPA only adds a
CSS class from the server's `neutral` flag and formats `swept_at`; it derives no policy. The bundle path is safe
(`server._health_module()` returns None without the package, so `sys.modules.get('aitracker.usage_acc')` is
never reached there).

But the change re-creates the reported symptom in a new place (the usage row), and the new readiness rule calls
the index `ready` in conditions where documents are not indexed, which removes the only signal of a real
starvation without fixing it.

Count: **1 high, 2 medium, 2 low, 1 nit.** No blocker.

Gate re-run here (one module per process, `unset TRACKER_AUTH OR_KEY_CMD`): `test_tindex` 32 OK,
`test_health` 17 OK, `test_usage_acc` 50 OK, `test_index_search` 13 OK.

Red-proofs re-run by me (scoped edit of a copy, restored with `cp`, `cmp` confirmed identical; no stash):

| Hunk reverted | Result |
|---|---|
| `_writer()` `DELETE ... index_ready_at` removed | `test_schema_bump_clears_ready_marker` FAIL |
| `_readiness` `elif ready_before: 'stale'` -> `'building'` | `test_new_file_after_ready_is_stale_not_building`, `test_readiness_unenumerated_...` FAIL |
| `counted.extend(providers[index:])` removed | `test_deadline_does_not_report_unvisited_documents_as_ready` FAIL (pre-existing test) |
| unvisited rows forced pending (old inline-count semantics) | `test_complete_docs_behind_deadline_still_ready`, `..._exhausted_budget_still_ready`, `test_new_file_after_ready_...` FAIL |

The new tests do exercise the live sweep path (they drive `tindex.sweep()` against a real SQLite file), not
only the pure helper.

Probe scripts used for the repros below: `/private/tmp/claude-501/s/040747636997/scratchpad/probe_usage.py`,
`probe_changed.py`, `probe_unreached.py`, `probe_bad.py` (run from the worktree root; each subclasses the
existing test harness).

---

## F1 (HIGH): the new usage-cache row puts "building" back in the setup banner

**Defect.** `aitracker/health.py:139` maps usage `building` to `(None, True, ...)`, i.e. `ok: None`, and the
banner (`aitracker/web/ext_health.js:22`) shows every `ok === null` row. `/api/health` has no other consumer
(grep: only `ext_health.js`), so the banner is the only surface. `usage_acc.sweep()` reports `building`
whenever any document is incomplete at the end of a sweep (`usage_acc.py:353-356, 296-300, 315-318`),
which includes a live transcript whose last line is mid-write and any sweep cut by its deadline. The
implementer's own report says the usage cache "can flicker between building and ready like the index did".
Health caches each snapshot for 60 s, so one unlucky sweep pins the row for a minute. Also `idle` (first 60 s
after a restart, health is fetched before the first 2 s sweep finishes) and `busy` (DB_LOCK contention with
tindex, `usage_acc.py:48-49`) are `ok: None` and show too.

**Repro** (`probe_usage.py`): one project with `live.jsonl` = one complete user row + `{"type":"assistant","partial`
(no newline). Three `usage_acc.sweep()` calls -> `status()['state'] == 'building'`, `built_pct 0`;
`health._usage_row(status)` -> `ok None, neutral True` -> banner line "Usage cache: Building: 0% processed
(1 documents). (last sweep just now)". Expected: a cache that has finished its first build and is only
catching up on live appends does not appear in the setup banner, exactly as the index now behaves.

**Fix direction.** Give the usage cache the same first-build vs catching-up split the index got, so its row is
`ok: None` only during a genuine first build. Do NOT change which bytes usage_acc reads, its rollup math, its
`_NEXT` rotation, or its `built_pct` meaning. This flips plan decision 2 (usage rule unchanged): put that to
the user; the alternative (keep the rule, make the row `ok: True` for `building`) hides the row entirely,
because ok-True rows are rendered nowhere, which defeats the "health lacked a usage-cache row" request.

**Way.**
- `aitracker/usage_acc.py` sweep tail (around `:370-375`): inside the existing `_transaction()`, read
  `SELECT 1 FROM cache_meta WHERE key='usage_ready_at'`; when `not incomplete`, `INSERT OR IGNORE` it; report
  `state = 'ready' if not incomplete else ('stale' if ready_before else 'building')`.
- Clear `usage_ready_at` wherever usage drops its tables on a schema change (`usage_acc.py:35-40`, the block
  that rewrites `usage_schema_version`).
- `aitracker/health.py` `_USAGE_TEXTS`: add `'stale': (True, True, 'Catching up on new activity ({built_pct}% processed).')`.
  `_PROGRESS_STATES` already includes `stale`.
- Check `ext_insights.js:38` / `insights.py` still read `built_pct` only (they do not read `state`).
- Leave `idle` as `ok: None` (honestly unknown, <= 60 s); optionally map usage `busy` to `ok: True, neutral`
  since lock contention is not a setup problem (index keeps its existing `updating` row).

**Test (red before the fix).** In `tests/test_usage_acc.py`: complete sweep of one finished doc -> `ready`;
append a newline-less partial line; sweep -> assert `state == 'stale'` (today `building`). Second test: fresh DB
with the partial-line doc only -> `building`. In `tests/test_health.py`: usage status `{'state': 'stale', ...}`
-> row `ok is True`, `neutral is True`. Optionally extend the node banner test: a frame containing only a usage
`stale` row -> banner hidden.

## F2 (MEDIUM): `ready` is reported while changed documents are not indexed; the starvation it masked stays

**Defect.** `_readiness` (`aitracker/tindex.py:183-223`) counts an unvisited row as done if its stored
`complete` is truthy, without checking whether the file changed since. The commit message and the `stale`
health text say "new or changed documents after a first complete build mean stale", which is false for
changed documents the sweep did not reach, and for new documents of a provider the sweep did not reach
(`counted.extend(providers[index:])`, `tindex.py:251-253`, then `values = list(rows.values())`).
The sweep always restarts at provider 0 / document 0 (`tindex.py:249-270`), unlike `usage_acc`, which rotates
with `_NEXT` (`usage_acc.py:180, 275, 365`). The plan's own root-cause note says a live transcript re-read
first consumes each sweep's time/bytes, i.e. a persistent cutoff. Under that exact condition documents behind
the cutoff are never re-indexed when they change, and a provider after the cutoff (Auggie follows Claude in
`registry.PROVIDERS`) is never enumerated, so its new sessions are never indexed. Before this change that
showed as `building`; now it reads `ready`. Search stays correct (`shortlist()` stats every file and direct-scans
mismatches), but it degrades to direct scans, and past `_DIRECT_SCAN_CAP` to a full scan, with no signal.
The mislabel is invisible in the UI today (ready and stale are both ok True), so this is medium, not high.

**Repro A** (`probe_changed.py`): `00-a.txt`, `01-b.txt` -> `sweep()` ready. Append `grown\n` to a and
`delta\n` to b; `sweep(budget_bytes=6)` -> actual `state 'ready', pending 0`; b's new bytes are not in fts.
Expected `stale` (pending 1).
**Repro B** (`probe_unreached.py`): providers `[A, B]`, both ready. Add `b2.txt` to B; deadline passes inside A
-> actual `ready 2/2 pending 0`. Expected not `ready` (B's set is unknown and it has an unindexed document).

**Fix direction.** Fix the cause, not the label: make every document and every provider reachable within a
bounded number of sweeps, so "complete as of the last sweep that touched it" is bounded-fresh. Do NOT reintroduce
the old inline counting (that brings `building forever` back), do NOT touch `shortlist()`, and do NOT exceed the
2 s / 50 MB sweep caps.

**Way.** In `tindex.sweep()` add a module-level `_NEXT = (provider_index, doc_index)` like `usage_acc._NEXT`:
iterate providers starting at `_NEXT[0]` (wrapping), and within the start provider start docs at `_NEXT[1]`
(wrapping); when the deadline or byte budget cuts the loop, store the position of the first document not
handled; reset to `(0, 0)` after a full uncut pass. Keep the deletion of missing rows per enumerated provider
as is. With rotation, an unreached provider becomes the first one next sweep, so the `ready_before` shortcut in
`_readiness` for unreached providers stays acceptable. Optional cheap tightening: in the post-loop count,
`os.stat` only the unvisited enumerated rows (no reads) and count a `(path, ino, size, mtime_ns)` mismatch as
pending, stopping at `deadline + 0.25 s` (unchecked rows then make the result at most `stale`).

**Test (red before the fix).** `test_tindex`: two docs, both ready; append to both; `sweep(budget_bytes=6)`
twice; assert b's appended term is now found by `shortlist(prefix, ['delta'])` returning b via fts (not via the
stale set) and `docs` row offset == size. Today b is never visited because a is re-read first every time.
Second test with two providers and a deadline inside provider A each sweep: after two sweeps B's new document
has a complete row.

## F3 (MEDIUM, pre-existing, same symptom class): one unparsable document keeps the first build `building` forever

**Defect.** `tindex.sweep()` catches `(OSError, ValueError, TypeError)` per document and `continue`s without
writing a row (`tindex.py:321-322`). `AuggieProvider.index_text` raises `ValueError` for a non-object document or
a malformed exchange (`providers/auggie.py:1196-1197, 1205-1206` and the next exchange check). A persistently
malformed (e.g. truncated) Auggie session therefore never gets a row, is `pending` on every sweep, and the first
build never reaches `ready`: the banner shows "Building: N-1 of N documents indexed (99%)" indefinitely, which
is the reported symptom by another route. After a first ready it is a permanent `stale`.

**Repro** (`probe_bad.py`): fixture provider whose `index_text` raises `ValueError('malformed exchange')` for
`01-bad.txt`; five sweeps -> `['building'] * 5`, `pending 1`. Expected `ready`, with the bad document left to
direct scan.

**Fix direction.** Treat a stable document whose extract raises `ValueError`/`TypeError` like an unkeyable
document: record it as always-scan (`complete = 2`), so search scans it directly and readiness counts it.
Keep `OSError` (vanished file, permission blip) as a retry with no row. Do NOT mark a document whose stat
changed during the read (that is a mid-write Auggie rewrite; it must be retried).

**Way.** In the per-document `try` of `tindex.sweep()`, wrap the `provider.index_text(...)` call the same way
`DirectScanRequired` is handled (`tindex.py:285-290`): on `ValueError`/`TypeError` re-stat; if
`(ino, size, mtime_ns)` is unchanged set `forced_scan = True` and fall through (the existing `skipped` branch
then writes `complete = 2`); else `continue`. The existing `restart` rule (`old[6] == 2`) already retries the
document when the file changes later.

**Test (red before the fix).** The `probe_bad.py` scenario as a `test_tindex` case: assert `ready` after one
sweep and the bad doc's row has `complete == 2`; plus `shortlist()` returns the bad id in its candidate set.

## F4 (LOW): quarantine recovery leaves stale `total`/`pending`/`swept_at`

**Defect.** `tindex.py:345` `_STATE.update(state='building', docs=0, built_pct=0, reason=...)` keeps the previous
`total`, `pending` and `swept_at`. Health then renders "Building: 0 of 1,250 documents indexed (0%)
(last sweep 12 min ago)" for an index that was just deleted.
**Direction / way.** Add `total=0, pending=0, swept_at=None` to that update (one line). Nothing else changes.
**Test.** Extend `test_corrupt_database_is_quarantined_and_rebuilt`: sweep once ready (total 1), then corrupt,
assert `status()['total'] == 0` and `swept_at is None` on the quarantine result.

## F5 (LOW): "Up to date: N of N documents indexed" counts documents that are not indexed

**Defect.** `done` includes ambiguous ids and `complete = 2` (always-scan) rows (`_readiness`, `tindex.py:193-207`),
so the ready text claims they are indexed. Invisible today (ready rows are ok True and not rendered).
**Direction.** Leave the counting (it is the established meaning of "done"); change the wording to
"N of N documents covered (indexed or scanned directly)" in `_INDEX_TEXTS['ready']` and `['building']`.
**Test.** `test_index_row_states_and_counts` asserts the new wording; no behaviour test needed.

## F6 (NIT)

- `tests/test_usage_acc.py::test_status_reports_swept_at_and_no_lock` accepts `'building'` on an empty corpus;
  an empty corpus is deterministically `ready` (`usage_acc.py:370-375`). Assert `'ready'`.
- "(1 documents)" in `_USAGE_TEXTS['building'/'ready']`: pluralise server-side or drop the count text.

---

## Consolidated clean fix list

1. **F1 (high, needs the user's call on decision 2):** usage_acc gets a persisted `usage_ready_at` marker
   (cleared on its schema reset) and a `stale` state after a first complete build; health maps usage `stale`
   to `ok: True, neutral: True`. Tests: usage stale after append; first build still `building`; health row ok
   True for stale.
2. **F2 (medium):** rotate tindex's sweep start (provider and document) with a module `_NEXT`, reset after an
   uncut pass; optional stat-only check of unvisited rows bounded at deadline + 0.25 s. Tests: a changed
   document behind a persistent cutoff is re-indexed within two sweeps; a provider behind the cutoff gets its
   new document indexed.
3. **F3 (medium):** stable document whose `index_text` raises `ValueError`/`TypeError` -> `complete = 2`
   (always-scan) via the existing `forced_scan` path; `OSError` and unstable files still retried. Test: one
   malformed doc -> `ready`, row `complete == 2`, still a `shortlist()` candidate.
4. **F4 (low):** quarantine branch resets `total`, `pending`, `swept_at`. Test extends the quarantine test.
5. **F5 (low):** wording "covered (indexed or scanned directly)" in the ready/building index texts.
6. **F6 (nit):** tighten the empty-corpus usage assertion to `ready`; fix "1 documents".

Unchanged by all of the above: `shortlist()` and the query path, the 2 s / 50 MB sweep caps, health doing no
I/O in the handler, the SPA rendering only server fields, and the index marker/state rules already in 00fae57.
