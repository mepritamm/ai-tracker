# Search performance — technical plan (rule 8)

Date: 2026-12-21. Worktree `search-perf`, base `c13adbc` (`personal/main`). Plan only: no source edited.
Inputs: `reports/search-perf-profile.md`, `reports/search-perf-research-opus.md` (Option B),
`reports/search-perf-research-fable.md` (Option A), `reports/search-perf-plan-challenge.md` (folded in, §9), prototypes in
`<scratch>/resA/`, and the code read at the line numbers cited below.

## 0. Decisions for the user

1. **A vs B — recommended: B** (contentless index + per-chunk line `pos`/`len`; re-read only the matched
   JSONL lines and the unindexed tail, and feed them to the **unchanged** `_match_content`).
   B still needs a one-clause wording addition to the search-index exception
   (`.claude/rules/conventions.md:58-66`): add "per-chunk source-line byte offsets and lengths" to the list of
   what `index.db` holds. A needs the exception's core promise reversed ("contentless: the text itself is not
   stored") and the guard test `test_different_chunks_are_intersected_and_content_not_stored`
   (`tests/test_tindex.py:131-138`) inverted.
2. **Hit cap — recommended: no cap now; decide after the HTTP validation (§4 step 6).** If B misses the warm
   target for very common words (`the`, `claude`), cap enrichment at the newest 200 candidates and set the
   existing `X-Search-Truncated` header (`server.py:745-747`), which the SPA already renders as "More
   results — refine your search". A cap changes the hit count the user sees (601 → 200 for `the`), so it is a
   product call, not an implementation detail.
3. **Landing — DECIDED (2026-12-22): in-place rebuild on upgrade**, no-index fallback until warm; swap dropped.
4. **Database — DECIDED: SQLite, not Postgres, not now** (§10.1). Reopen only for a shared or multi-machine index
   or many concurrent writers.

## 1. Reconciliation — where the code disagrees with the two researchers

| Claim | Who | Verdict against the code |
|---|---|---|
| Dominant cost is the whole-file read + per-term re-split at `claude.py:1905-1918` | both | **Confirmed.** `fh.read()` 1905-1906, `data.lower()` 1909, `_match_content` per term 1918 (re-`splitlines()` the whole file, 1851). |
| `snippet()`/`highlight()` unusable | both | **Confirmed.** Contentless table (`tindex.py:107`) → NULL; trigram snippets count trigrams. |
| B is "exact, 0 diffs" | Opus | **Overstated.** `protob.py` does not call `_match_content`; it calls `proto.score`, which drops `_match_content`'s raw-line prefilter (`if ql not in line.lower()`, `claude.py:1852`) and `str.splitlines()` semantics, and it diffs B against A, not against the oracle. Parity held on 4 queries but is not by construction. **Fix in this plan:** B feeds the byte-exact matched lines to the unchanged `_match_content`, which makes it exact by construction (see §3.4). |
| Reject terms containing `"` or `\` from the index path | Opus | **Not needed under this plan.** `_match_content` counts a line only when the raw line *and* a searchable text both contain the term; FTS (a superset test on the searchable text) finds every such line. The rule was needed only for `proto.score`, which skips the raw-line test. Dropped. |
| Migrate with `ALTER TABLE ADD COLUMN` instead of a rebuild | Opus | **Rejected.** The granted exception says "a schema-version mismatch drops and rebuilds it" (`conventions.md:64`). A one-time ~15 min rebuild runs at today's speed (all docs stale → hybrid full reads, still under the 2,000 cap at 1,252 docs). Simpler and matches the text. |
| Every indexed candidate is guaranteed to contain every term, so the read is only for count/snippet | Fable | **Overstated.** The FTS test is case- and diacritic-folded (`remove_diacritics 1`); `_match_content` also requires the raw line to contain the term. An FTS candidate can score 0 and be dropped. The re-score is also the membership check — both designs must keep it. |
| A is exact | Fable | **Not by construction.** Scoring from stored chunk text skips the raw-line prefilter and `str.splitlines()` splitting on U+2028/U+2029/U+0085 (raw in Node JSON output; today those lines fail `json.loads` and score 0). A would count them. Rare, but a silent divergence from the full scan. |
| A costs "+~1.3 GB disk" | Fable | **Wrong by ~40×.** Opus measured searchable text at 34.3 MB of 1.30 GB (2.6%); index 104 → ~140 MB. |
| A also helps Auggie | (implicit) | **True, and B doesn't.** Auggie stays on whole-file reads under B (whole-JSON rewrites, JSON-escaped text). It is 66 MB / 88 files, ~5% of bytes; measured in §4 step 6, follow-up only if it exceeds 0.5 s of a query. |
| docs/chunk/FTS read in separate implicit transactions | Opus | **Confirmed and load-bearing for B.** If the sweep commits between reading `docs.offset` and reading chunk positions, positions past the old offset plus the tail read from the old offset count the same lines twice. Fix: one `BEGIN` on the read connection **and** drop positions `>= tail_from`. |
| Single-term query scores the file twice | (neither) | **New finding.** When `len(terms) == 1`, `ql == terms[0]`, so `ql in dl` re-runs `_match_content(data, ql)` (`claude.py:1924-1925`) on the same input. Free 2× on single-word queries. |

Net: **B, implemented so it reuses today's scorer on the exact matched bytes**, plus a single-pass scorer.
A is ~3× faster on common words but buys it by storing transcript text and by losing exactness at the edges.

## 2. Current vs proposed flow

```mermaid
flowchart LR
  Q[/api/search q/] --> SA[registry.search_all]
  SA --> C[claude.search_sessions]
  C --> SL[tindex.shortlist: per-term FTS ∩, stat loop → stale]
  SL --> SEL[candidates ∪ stale ∪ title hits]
  SEL --> RD["open(f).read() — WHOLE FILE (0.36–1.37 GB/query)"]
  RD --> MC["_match_content × (terms + phrase)"]
  MC --> OUT[hits]
```

```mermaid
flowchart LR
  Q[/api/search q/] --> SA[registry.search_all]
  SA --> C[claude.search_sessions]
  C --> PL["tindex.plan: ONE read txn — candidates + OR-query (doc,pos,len) + tail_from"]
  PL --> SEL[candidates ∪ stale ∪ title hits]
  SEL --> R{read plan per file}
  R -- "indexed / appended" --> LR["pread matched lines (+ tail from docs.offset), guard newlines"]
  R -- "rewritten / dup id / complete=2 / guard fail" --> FR[full read — today's path]
  LR --> MT["_match_terms (single pass, same semantics as _match_content)"]
  FR --> MT
  MT --> OUT[hits]
```

## 3. Technical plan

### 3.1 `aitracker/tindex.py` — schema, positions, read plan

- `SCHEMA = 1` → `SCHEMA = 2` (`tindex.py:27`). `_writer()` (`tindex.py:88-114`) already drops `fts`/`chunk`/`docs`
  on mismatch; change only the `chunk` DDL (`tindex.py:106`):
  `CREATE TABLE IF NOT EXISTS chunk (rowid INTEGER PRIMARY KEY, doc INTEGER NOT NULL, pos INTEGER, len INTEGER)`.
  `usage_acc` versions itself through `cache_meta` (`usage_acc.py:29-40`), not `user_version`, so its tables are untouched
  (covered by `test_schema_bump_rebuild_keeps_independent_tables`).
- **`index_text` contract widened** (document in `providers/base.py:33`): each item of `texts` is either `str`
  (no position; today's providers and test fixtures keep working) or `(text, pos, length)` with `pos` the absolute
  byte offset of the source line and `length` its byte length including the trailing `\n`.
  Insert loop (`tindex.py:265-267`):
  ```python
  for item in texts:
      text, pos, length = item if isinstance(item, tuple) else (item, None, None)
      if isinstance(text, str) and text:
          row = db.execute('INSERT INTO chunk(doc,pos,len) VALUES(?,?,?)', (doc_id, pos, length)).lastrowid
          db.execute('INSERT INTO fts(rowid,body) VALUES(?,?)', (row, text.lower()))
  ```
- **Shared restart predicate** — extract from `sweep()` (`tindex.py:226-227`) so the sweep and the read plan
  cannot drift:
  ```python
  def _restart(old, path, st):
      """old = the sweep's 7-column docs row (id,path,ino,size,mtime_ns,offset,complete) — no other shape;
      True when the indexed prefix is not this file's prefix."""
      return bool(old and (old[6] == 2 or old[1] != path or old[2] != st.st_ino or st.st_size < old[5] or
                           (old[3] == st.st_size and old[4] != st.st_mtime_ns)))
  ```
  The helper takes exactly the row `sweep()` already selects (`tindex.py:226`). Callers that read a wider row
  **project it to this shape first** (see `plan()` step 5); the helper is never widened to a second column order.
- **New** `ReadPlan = namedtuple('ReadPlan', 'lines tail_from')` — `lines`: sorted tuple of `(pos, len)`;
  `tail_from`: int (read `[tail_from, EOF)`) or `None` (no tail). A sid absent from `reads` means "full read".
- **`shortlist` stays the narrow path; `plan` is a separate, Claude-only entry point.** Extract today's
  `shortlist` body (`tindex.py:314-361`) into `_shortlist_core(db, p, terms) -> (candidates, rows, stats)` with the
  same guards, stat loop and per-term `MATCH` intersection; `shortlist(provider, terms)` opens its read
  connection and calls it exactly as today — **no `BEGIN`, no position query** — so Auggie (`auggie.py:961`,
  one call) and augment-ext (`augment_ext.py:323`, one call per term) pay nothing new. The core's `docs` read
  becomes the 8-column `SELECT id,sid,path,ino,size,mtime_ns,offset,complete` (two more ints per row; the
  sids, stale set and result are unchanged), so both entry points share one candidate rule and cannot drift.
- **New** `plan(provider, terms) -> SearchPlan | None` where
  `SearchPlan = namedtuple('SearchPlan', 'candidates reads')`; `candidates` is exactly what `shortlist`
  returns for the same input; `reads: dict[sid, ReadPlan]`. Only `claude.search_sessions` calls it. Body:
  0. The same early exits as `shortlist`, inherited through the core: no `fcntl`, FTS unavailable, no terms, or
     **any term under 3 characters or non-ASCII** (`tindex.py:318`) → `None`. B therefore does nothing for
     queries like `no` or `café`: they keep today's full scan of every candidate. This is the stated boundary of
     the speed-up, not a bug, and §6's targets do not apply to those queries.
  1. `db.execute('BEGIN')` right after the `user_version` check; `db.execute('COMMIT')` (or close) at the end, so
     `docs`, `chunk` and `fts` come from one WAL snapshot.
  2. `_shortlist_core(db, p, terms)` inside that transaction (8-column rows keyed by sid).
  3. Per-term `MATCH` intersection for `candidates` — unchanged (it is the core's).
  4. One position query over **all** terms (OR), not the intersection, so title-only hits and per-term counts
     still see every line holding any term:
     `SELECT DISTINCT chunk.doc, chunk.pos, chunk.len FROM fts JOIN chunk ON chunk.rowid=fts.rowid JOIN docs ON docs.id=chunk.doc WHERE fts MATCH ? AND docs.provider=? ORDER BY chunk.doc, chunk.pos`
     with `MATCH '"t1" OR "t2" …'` (same quoting as `tindex.py:350`). `DISTINCT` is load-bearing: one line yields
     several chunks (`_searchable_texts` yields several texts per line).
  5. Per sid with a `docs` row and `st = os.stat(path)` (already taken in the stale loop), first project the
     8-column row to the sweep's shape: `old = (row.id, row.path, row.ino, row.size, row.mtime_ns, row.offset,
     row.complete)`; keep `row.sid`/`row.offset` from the named fields for `reads`. Then:
     - duplicate id, `complete == 2`, `_restart(old, path, st)`, or any chunk of the doc with `pos IS NULL` →
       no entry (full read);
     - else (this **includes `complete == 0`**, a doc the sweep has only partly indexed: today it is "stale" and
       fully read; under B its indexed prefix is served from positions and `[offset, EOF)` is the tail — the same
       lines are scored, fewer bytes are read; intended, tested in T2)
       `tail_from = row.offset if st.st_size > row.offset else None`;
       `lines = tuple(p for p in positions[doc] if p[0] + p[1] <= row.offset)` (drops anything a concurrent
       sweep could have added past the snapshot's offset — belt and braces for the transaction).
  6. Kill switch: `if os.environ.get('TRACKER_SEARCH_LINE_READS') == '0': reads = {}` (read at call time;
     every file falls back to today's full read with the index shortlist intact). It is also T4's oracle.
- The 20+ existing `shortlist` tests keep their contract unchanged; T9 proves `shortlist` runs no `BEGIN` and no
  position query.

### 3.2 `aitracker/providers/claude.py` — emit positions, consume the plan

- `ClaudeProvider.index_text` (`claude.py:3803-3823`): record each line's **start** offset; emit tuples.
  Today the loop body runs `pos += len(line)` (`claude.py:3816`) and only then `texts.extend(...)` (3820), so
  `pos` after the increment is the line's **end**. Capture `start` as the **first statement of the loop body,
  before the deadline check and before `pos += len(line)`**. The whole loop after the change:
  ```python
  for line in data[:end].splitlines(keepends=True):
      start = offset + pos            # FIRST: absolute byte offset where this line begins
      if time.monotonic() >= deadline:
          break
      pos += len(line)                # unchanged; pos is now this line's end
      try:
          row = json.loads(line.decode("utf-8", errors="ignore"))
          if isinstance(row, dict):
              texts.extend((text, start, len(line)) for text, _ in _searchable_texts(row))
      except (ValueError, UnicodeDecodeError):
          continue
  return offset + pos, texts, False   # unchanged cursor
  ```
  Using `offset + pos` *after* the increment would store every line's end, shift every position by one line,
  trip the newline guard on each read and silently turn every search back into a full read (right answers, no
  speed-up, no error). T1 compares stored positions against the sliced source bytes, so that shift fails it.
  Keep `splitlines(keepends=True)` and the `rfind(b"\n")` boundary unchanged (the chunk set must not change).
- `search_sessions` (`claude.py:1870-1935`): replace `ix.shortlist('', terms)` (1882) with
  `p = ix.plan('', terms)`; `candidates = p.candidates if p else None`; `reads = p.reads if p else {}`.
  Replace the read at 1903-1906 with `data = _search_data(f, reads.get(sid))`; everything from `dl =` on is
  unchanged except the scorer call (3.3).
- **New** helper:
  ```python
  def _search_data(path, rp):
      """Return the text search scores: the whole file, or only the indexed lines that
      hold a query term plus the unindexed tail. Falls back to the whole file when a
      stored position no longer lands on a line boundary."""
  ```
  With `rp is None` → today's `open(path, encoding="utf-8", errors="ignore").read()`. Otherwise one
  `os.open(path, O_RDONLY)`, then per `(pos, len)` (adjacent ranges coalesced into one `os.pread`):
  `chunk = os.pread(fd, len + 1, pos - 1)` for `pos > 0` (else `os.pread(fd, len, 0)`); **guard**: the byte
  before must be `b"\n"`, the slice must be exactly `len` bytes and end in `b"\n"`. Then the tail
  `os.pread(fd, size - tail_from, tail_from)`. Any guard failure or `OSError` → full read of that file and one
  stderr line (`search: position guard failed sid=<8 chars>`). Decode the joined bytes with
  `decode("utf-8", errors="ignore")` — the same decode today's read applies — so `_match_content` sees the
  identical line strings, in file order.
- Why this is exact by construction: `_match_content` only counts/snips a line whose raw text and one of its
  searchable texts both contain the needle; every such text is an FTS chunk of that line, so the line is in
  `lines` (or in the tail, or the file is fully read). Lines left out contribute 0 to every needle, and file
  order is preserved, so "first user snippet / first any snippet" picks the same text. The `all(t in dl)` fast
  reject and the `ql in dl` phrase test may see a smaller `dl`, but both only gate work whose result is 0 or
  identical (argued line by line in the review brief; proved by the parity test).

### 3.3 Single-pass scorer (both paths)

- **New** `_match_terms(data, needles) -> list[(count, snippet, in_user)]` in `claude.py`, same per-needle
  semantics as `_match_content` (`claude.py:1846-1867`): one `data.splitlines()`, one `line.lower()`, one
  `json.loads` and one `_searchable_texts` per line that contains **any** needle; per needle the same raw-line
  and text tests.
- `search_sessions`: `needles = terms + ([ql] if len(terms) > 1 and ql in dl else [])`; one call; when
  `len(terms) == 1` reuse `per[0]` as the phrase result. Keep `_match_content` as a thin wrapper — `tests/test_narration.py`, `tests/test_selfcheck.py:357` and `tests/test_tracker.py:133` call it
  (`return _match_terms(data, [ql])[0]`).

### 3.4 Providers that stay on full reads (gap: cover every provider)

- **Auggie** (`auggie.py:1186-1215`) and **augment-ext** (`augment_ext.py:415`) keep returning `str` items →
  `pos NULL` → no read entry → today's whole-file read. Reason: both rewrite whole JSON documents in place, and
  their texts are JSON-escaped in the file, so a byte range is not the scored text. They keep the index
  shortlist they have today, through the unchanged `shortlist` path (no position query). Measured separately
  in §4 step 6.
- The seam is `tindex.plan`; any future line-oriented provider opts in by emitting tuples and calling `plan`.
- **Boundary for every provider:** a query with any term under 3 characters or non-ASCII gets no index help
  (`plan`/`shortlist` return `None`, `tindex.py:318`) and keeps today's full scan. Documented in the PR.

### 3.5 Conventions (only after decision 1)

`.claude/rules/conventions.md:62-63`: "trigram postings of the text `search()` matches (contentless: the text itself
is not stored), **per-chunk source-line byte offsets and lengths,** per-file byte cursors, …". Nothing else changes:
handlers still open one short read connection; no new write path.

## 4. Sequencing (each step lands green before the next)

1. **tindex**: `SCHEMA=2`, `chunk(pos,len)`, tuple contract, `_restart` (7-column), `_shortlist_core`,
   `plan()`/`ReadPlan` beside an unchanged `shortlist`, kill switch. Tests T1, T2, T6, T8, T9, T10. Nothing reads
   positions yet, so behaviour is unchanged.
2. **claude.index_text** emits positions (start captured first); **search_sessions** consumes `plan()` via
   `_search_data`. Tests T3, T4, T5. This is the change that moves the number.
3. **`_match_terms`** single pass + single-term reuse. Test T7.
4. **Conventions wording** (approved text only).
5. **Rebuild gate (named maintenance step M).** The `SCHEMA` bump makes `_writer()` drop and commit empty
   `docs`/`chunk`/`fts` (`tindex.py:102-104`); until the sweep refills them every doc is stale, the shortlist
   returns all ~1,250 docs and each query reads the whole ~1.3 GB corpus (roughly today's worst, 60 s+ under
   load) for ~15 min. M: build the index to completion — `tindex.sweep()` in a loop until `/api/health`'s index
   row says `ok: true` and `tindex.status()['state'] == 'ready'` in the serving process — **before** any §6
   measurement, and say so in the PR. **Landing (user decision, 2026-12-22): accept the one-time slow rebuild in
   place on upgrade.** `_writer()` rebuilds only `fts`/`chunk`/`docs`; `usage_acc`'s tables in the same file are
   untouched. While it builds, search runs on the no-index fallback and turns warm by itself when the sweep
   finishes. During the window a rare word is slower than today (`selfcheck` reads all ~1.27 GB, ~60 s, instead
   of 357 MB, ~14 s). The pre-warm swap is dropped (§10: unsafe under launchd KeepAlive, and it discards usage
   rollups and rate snapshots).
6. **Validation on the real corpus** (§6), then `/branch-sync`, gate, push.

Order rationale: the schema and plan are inert until a provider emits positions, so step 1 can't regress search;
step 3 is independent of the index and is easy to bisect if parity breaks; step 5 comes before step 6 because
any number measured during the rebuild is the full-scan cost, not B's.

Why not an in-app build-alongside-and-swap: it is not cheap. Shadow tables inside `index.db` mean every
statement in `sweep()`, `shortlist`, `plan` and `usage_acc`'s shared connection takes a table-set parameter,
plus an atomic rename of a contentless FTS5 table and its shadow tables; a separate `index.db.next` file is
outside the exception's file list (`conventions.md:60-61`). A once-per-bump, 15-minute window on a single-user
dashboard costs less.

## 5. Tests — each proved red by reverting its fix

| # | File / name | Asserts | Red when |
|---|---|---|---|
| T1 | `tests/test_tindex.py::test_chunk_positions_point_at_source_lines` | fixture provider emitting `(text,pos,len)`; after `sweep()`, `plan('fixture:',['alpha']).reads[sid].lines` slices of the file are exactly the lines holding `alpha` | `pos`/`len` not stored, or `plan` missing |
| T2 | `tests/test_tindex.py::test_plan_appended_file_reads_tail_and_drops_positions_past_offset` | append after sweep → `tail_from == docs.offset`; a chunk row inserted by hand with `pos >= offset` is excluded from `lines`; and a `complete == 0` doc (sweep stopped by a tiny byte budget mid-file) gets a read entry with `tail_from == docs.offset`, not a full read | the `p+len <= offset` filter is removed, or `complete == 0` is routed to a full read |
| T3 | `tests/test_index_search.py::test_search_reads_only_matched_lines_and_tail` | Claude fixture: 2 MB of filler lines + 1 matching line, and a second transcript appended after `build()`; patch `builtins.open` and `os.pread`: the big file is never opened for a full read and `os.pread` bytes `< 64 KiB`; hits equal the forced scan | `_search_data` reverted to `fh.read()` |
| T4 | `tests/test_index_search.py::test_indexed_line_reads_equal_full_scan` | parity of `search_sessions` with `TRACKER_SEARCH_LINE_READS=0` (the kill switch: same index, same candidate set, whole-file reads) vs unset, `tindex` present in both, so the read path is the only variable; on: two terms, a phrase, a title-only hit, a user-prompt hit, one line yielding two chunks, a raw U+2028 line, a term only in tool output, an appended tail | `DISTINCT`/dedupe removed (double counts), or lines unsorted (snippet changes) |
| T5 | `tests/test_index_search.py::test_rewritten_prefix_falls_back_to_full_read` | overwrite bytes before `docs.offset` in place (`r+b`, same inode, size ≥ offset) so a stored position no longer starts a line → results equal the forced scan, one guard line on stderr | the newline guard is removed |
| T6 | `tests/test_tindex.py::test_schema_bump_rebuild_keeps_independent_tables` (existing) | update to `SCHEMA=2`: a v1 DB is dropped and rebuilt, `independent_usage` survives | — (regression guard) |
| T7 | `tests/test_narration.py::test_match_terms_equals_match_content` | `_match_terms(data, needles) == [_match_content(data, n) for n in needles]` on a fixture incl. U+2028, a `"` term, user and assistant hits | single-pass loop diverges (e.g. lowering once per file instead of per line) |
| T8 | `tests/test_tindex.py::test_plan_detects_shrunk_prefix_falls_back_to_full_read` | sweep a fixture file to `complete=1`, then `os.truncate(path, 2)` (same inode, size < offset) → `plan('fixture:', ['alpha']).reads` has no entry for that sid | `plan` passes the 8-column row to `_restart` unprojected (restart never fires) |
| T9 | `tests/test_tindex.py::test_shortlist_does_not_run_the_position_query` | wrap the read connection's `execute`; `shortlist('fixture:', ['alpha'])` issues no `BEGIN` and no `chunk.pos` select, while `plan(...)` issues both | `shortlist` is made to delegate to `plan` |
| T10 | `tests/test_tindex.py::test_bump_then_query_is_not_hybrid_until_warm` | write a v1 DB, run one `_writer()` (empty v2 tables): `plan`/`shortlist` return every sid as a candidate (or `None` over the cap) and `reads` is empty; after `sweep()` to `ready` the read entries appear — the rebuild window is known and bounded, not silent | the rebuild leaves `reads` populated from an empty index, or `shortlist` drops stale docs |

The existing `test_different_chunks_are_intersected_and_content_not_stored` stays green under B (it is the
contentless rule's guard; A would have to invert it). Run the full gate with `unset TRACKER_AUTH OR_KEY_CMD;`.

## 6. Performance target (measured with the profile's own scripts)

Re-run `measure_http.py` and `PROFILE_RUNS=3 profile_search.py` from
`<scratch>` on an isolated server (port 8800, SCHEMA 2 index built to
completion by step M, `/api/health` index `ok: true`), same 5 queries × 3 runs, recording `uptime` load beside each run.

| Query | Today median (profile) | Target median, warm | Bytes read target (profile_search) |
|---|---:|---:|---:|
| `selfcheck` | 13.9 s | **≤ 2 s** | ≤ 10 MB |
| `search index` | 42.9 s | **≤ 2 s** | ≤ 40 MB |
| `claude` | 63.3 s | **≤ 2 s** | ≤ 70 MB |
| `the` | 58.5 s | **≤ 3 s** (2 s stretch; miss → decision 2) | ≤ 120 MB |
| `zzznotfoundqx` | 0.5 s | ≤ 0.5 s | ≤ 35 MB (Augment task files dominate) |
| first query after restart (cold `_META_CACHE`) | — | ≤ 5 s | — |
| **during the step-M rebuild** (empty v2 index, `building N%`) | — | not a target: full scan of every doc, ~1.3 GB, up to ~60 s+ under load — expected, once per schema bump | ~1.3 GB |
| any term < 3 chars or non-ASCII (`no`, `café`) | today's | not a target: no index help, today's full scan (§3.4 boundary) | today's |

Also (protocol amended in §10): header `used` or `used:hybrid`, reported as it is; **parity**: hits (id, matches, snippet, inQuery, titleMatch) equal the
same server run with `TRACKER_SEARCH_LINE_READS=0` (kill switch: same index and candidates, whole-file reads) for `selfcheck` and
`search index` at least, allowing only rows for sessions whose size changed between the two runs; per-provider
time for Auggie recorded (follow-up if > 0.5 s). Loads above 30 inflate times ~2× (the profile ran at 19–106):
report times with the load, and judge the bytes-read column as the load-independent check.

## 7. The risky spot and its fallback

**Risk:** positions are valid only while the bytes before `docs.offset` are unchanged — the append-only
assumption the sweep already makes (`tindex.py:226-232`), now also deciding *what is read*. A transcript rewritten
in place with the same inode and size ≥ offset (an unproven `/rewind` or crash-recovery behaviour) would make a
position read the wrong bytes and silently change a count or snippet.

**Fallbacks, in order:** (1) `_restart` catches shrink, inode/path change, and same-size rewrite → full read;
(2) the per-line newline guard catches a shifted prefix → full read + stderr line; (3) the snapshot `BEGIN` and the
`pos + len <= offset` filter stop double counting across a concurrent sweep; (4) `TRACKER_SEARCH_LINE_READS=0`
turns line reads off without a release (index shortlist stays). Residual: a same-length rewrite of one line that
keeps every newline in place passes the guard; Claude Code does not edit lines in place, and the next sweep of a
changed mtime cannot detect it either — documented in the PR, same as base.

## 8. Not covered / open

- End-to-end HTTP timing of B is unproven (prototype was in-process); step 6 is the proof.
- Landing on the live service: decided, in-place rebuild (§4 step 5, §10).

## 9. Changes from challenge (`reports/search-perf-plan-challenge.md`)

1. **`_restart` row shape (F1, HIGH).** `_restart` takes only the sweep's 7-column row; `plan()` projects its
   8-column `docs` row to that shape before calling it (§3.1 step 5). New test T8 (shrunk prefix).
2. **Rebuild window (F2).** In-app build-alongside-and-swap judged not cheap (shadow tables through every
   statement, or a file outside the exception's list); kept the drop-and-rebuild and made it a named, gated
   maintenance step M before any measurement, with a zero-code pre-warm swap for landing (§4 step 5). §6 names
   the rebuild-window cost. New test T10.
3. **Narrow `shortlist` (F3).** `shortlist` no longer delegates to `plan`; both share `_shortlist_core`, and only
   Claude calls `plan` (no `BEGIN`, no position query for Auggie or augment-ext). New test T9.
4. **Inherited conditions stated (F4).** `complete == 0` → tail read, intended (§3.1 step 5, T2 extended); terms
   under 3 characters or non-ASCII → no index help, today's full scan (§3.1 step 0, §3.4, §6).
5. **T4 oracle (F5).** Parity now flips only `TRACKER_SEARCH_LINE_READS=0`, `tindex` present on both sides, so
   the read path is the one variable; §6's HTTP parity uses the same lever.
6. **`start` placement (F6).** §3.2 now shows the whole loop with `start = offset + pos` as the first statement,
   before `pos += len(line)`, and says what goes wrong if it is placed after.

Unchanged: Option B, and no hit cap for now (both remain the user's decisions, §0).
- Cold title checks (`_session_meta` over non-candidates, ~2 s once) are left as is; a running server's list
  poll keeps `_META_CACHE` warm.
- Auggie / augment-ext enrichment unchanged (≈5% of bytes); measured, not optimised.

## 10. Changes from adversarial reviews

Sources: `reports/search-perf-review-opus.md`, `reports/search-perf-review-fable.md`; verdict per finding in
`reports/search-perf-review-reconciliation.md` (11 confirmed, 3 overstated, 1 overengineered fix, 2 missed by both,
0 false alarms). Both reviews recommend B amended; neither changes Option B or "no hit cap for now".

### 10.1 Decisions recorded

- **Landing:** one-time slow rebuild in place on upgrade; no-index fallback while it builds; warm by itself when
  done. Swap dropped (O-F4: launchd KeepAlive restarts the server mid-swap; Fa-F2: the whole-file swap discards the
  `usage_acc` tables `ucur`, `minute`, `usage_latest`, … that share `index.db`).
- **SQLite and warm serving; Postgres DECIDED: not now.** The index query is 0.5% of request time, so a faster
  database cannot speed search; the cost is re-reading transcripts. `sqlite3` with FTS5 trigram ships with Python
  (stdlib-only rule). One user, one machine, ~34 MB of searchable text. Postgres `ts_headline` would need stored
  text (Option A). The index sits behind `tindex.py`. "No DB by default, build in the background, serve warm" is
  already the shape: the 30 s sweep worker builds `index.db` in 50 MB / 2 s slices, undone docs take the full read,
  done docs take positions. **Reopen if** the index must be shared across machines or users, or take many concurrent
  writers.

### 10.2 Design changes

1. **Server single-flight on `/api/search` (O-F1, M1).** Control Room's subscriber re-fetches every classic search
   (`web/app.js:1790,1794`; `web/ext_cr_board.js:3338-3344,1615-1620,1637`) and `ThreadingHTTPServer` runs both.
   In `server.py`'s `/api/search` branch: a module dict `q -> (Event, slot)` under a lock; the first caller runs
   `search_all` inside `index.search_report()` and stores `(hits, headers)`; concurrent identical `q` wait and reuse
   it; the leader sets the Event and removes the entry in `finally`; if the leader raised, waiters get that error
   too (as built: `registry.search_shared`), never a hang or an empty result. No cache beyond the in-flight run; response shape and headers unchanged.
2. **Bind reads to the planned inode; tail to EOF (O-F2, O-F3).** `ReadPlan = namedtuple('ReadPlan',
   'lines tail_from ino')`. `_search_data` calls `os.fstat(fd)` right after `os.open`: `st_ino != rp.ino` or
   `st_size` below the largest planned end → full read + the stderr line. The tail is
   `os.pread(fd, st.st_size - tail_from, tail_from)` with that fstat's size.
3. **Narrow failure handling (O-F8).** The length variable is `length`; only `(OSError, ValueError)` around the read
   plan is caught, falling back to a full read for that file; nothing wider.
4. **Stream position rows for candidates only (Fa-F6a).** The OR position query's rows are filtered to candidate
   doc ids as the cursor streams; positions of non-candidate docs are never kept.
5. **Eligible-subset shortlist (O-F5, optional, in).** `_shortlist_core` returns `None` only when no term is
   ≥ 3 ASCII characters; otherwise it intersects over the eligible terms. `plan()` sets `reads = {}` when any term
   was ineligible, so those candidates get full reads; scoring still uses every term. Auggie (`_score_segments`
   requires every term) and augment-ext (per-term calls) are unaffected or improved.
6. **Not adopted:** per-line CRC (O-F9: no observed in-place rewrite; it cannot see Fa-F1's unpositioned line);
   strict "full read for every changed doc" (Fa-F1 strict mode, offered as an option below); extraction change for
   raw U+2028 joining two JSON objects on one line (Fa-F5: malformed input; documented); client-side de-dup (the
   server fix covers both clients).

### 10.3 Sequencing (replaces §4's order)

0. **`_match_terms` single-pass scorer + goldens first** (was step 3): independent of the index; T7's frozen oracle
   exists before B lands.
1. **Single-flight** (§10.2.1): lands before the schema bump so the one-time rebuild window is not doubled (M2).
2. tindex (§4 step 1) with `ReadPlan.ino`, streaming filter.
3. Claude positions + `_search_data` with fstat, EOF tail, narrow except.
4. Conventions wording. 5. In-place rebuild gate (§4 step 5). 6. Validation (§6 as amended below).
7. Eligible-subset shortlist (§10.2.5), last, own test.

### 10.4 Tests (amend §5)

- **T3:** call `_session_meta(f)` for the fixture before patching (or assert no single `open` reads > 96,000 bytes,
  the `_tail_scan` cap at `claude.py:521`) and `os.pread` bytes < 64 KiB (O-F7).
- **T7:** compare `_match_terms` with a frozen copy of today's `_match_content` kept in the test file, plus
  hand-computed goldens: counts, the phrase, first user snippet over first assistant snippet (Fa-F4).
- **Claude-path mocks:** tests that patch `tindex.shortlist` to force a scan (`tests/test_index_search.py:79,173,235,302`)
  also patch `tindex.plan` to return `None`; Auggie and extension mocks unchanged. Frozen-fixture parity compares
  full ordered records with no "size changed" waiver (Fa-F4).
- **T11** `tests/test_search_single_flight.py`: patched `search_all` counts and sleeps
  0.3 s; two concurrent GETs → one call, identical bodies and `X-Search-Index`; and a leader that raises gives
  its waiters the error, and the next request works.
- **T12** `test_replaced_file_between_plan_and_read_falls_back`: `os.replace` a same-line-length file between `plan()`
  and the read → equals the kill-switch run.
- **T13** extend T2/T4: append a matching line between `plan()` and the read → present, count equals the kill-switch run.
- **T14** `test_rewrite_plus_append_before_sweep`: Fable's repro (same-length rewrite + append). Asserts the
  kill-switch path finds the hit; under the default B asserts the documented append-only behaviour (or, if the user
  picks strict mode, the hit) so the choice is pinned either way.
- **T15** `test_tindex.py::test_shortlist_uses_eligible_subset_of_terms` + an `ai tracker` parity case in T4.

### 10.5 Measurement (amend §6)

- Run only at 1-minute load < 20; record the load beside each row; add per-provider times (Claude / Auggie /
  augment-ext). Never decide the hit cap on a run above load 20 (O-F6).
- Count `os.pread` bytes in the profiler (it wraps `os.read` only) and guard fallbacks; paired B-on / B-off
  (kill switch) runs on the same warm DB and server; prove the positional path by bytes, not by the header
  (`used:hybrid` means stale docs were present) (Fa-F3).
- Readiness is `tindex.status()['state'] == 'ready'`; `/api/health` exposes no build percent (Fa-F2).
- Expected at load < 20 (Opus re-measure): `selfcheck` ≈0.4–0.8 s, `search index` ≈0.8–1.2 s, `claude` ≈1.2–1.6 s,
  `the` ≈1.5–2.5 s, +2.3–2.6 s for a cold `_session_meta`; Auggie + augment-ext ≈0.35–0.45 s of each.

### 10.6 Documented limits and remaining risk

- **Append-only trust (Fa-F1).** A same-length in-place rewrite plus an append before the next sweep can hide a hit
  that today's stale scan finds, for ≤30 s; after the sweep, today's index already hides it. No evidence Claude Code
  rewrites in place. Default: keep tail reads. **Open for the user:** strict mode (full read for every doc whose stat
  moved since it was indexed) trades ~2–3 s of today's stale-scan cost for exactness in that window.
- A raw U+2028/U+2029/U+0085 joining two JSON objects on one physical line (malformed JSONL) scores differently (Fa-F5).
- The kill switch reaches the launchd service only through `TRACKER_SEARCH_LINE_READS=0 make service-reinstall`
  (`schedule.py:260-262` copies non-secret `TRACKER_*` from the installer's environment).


## 11. Install and upgrade (user requirement, 2026-12-22)

> "make sure the design and the solution which we are implementing can easily be taken care during initial
> installation or updates to the newer version without any additional hassle"

No manual step, command, setting or prompt on any of these paths. Each is a check with a test, run after the
implementation lands and before the adversarial review:

1. **Fresh install:** no index file. The server starts, search answers correctly from the no-index fallback, the
   background sweep builds schema 2, and search goes warm with no restart.
2. **Upgrade from schema 1:** an existing populated index. Only the search tables are rebuilt; the usage rollups and
   rate snapshots in the same file are unchanged, row for row. Search stays correct throughout.
3. **Every way of updating:** the in-app Update button, `git pull` plus `make serve` and a `uv` reinstall all reach
   the same automatic rebuild. The standalone bundle (`dist/tracker.py`) has no index: it always scans, as it did
   before this change, so there is nothing to rebuild.
4. **Interrupted rebuild:** a stop or crash partway through resumes or restarts by itself on the next start.
5. **Rollback to the previous version:** the older code opens the schema 2 file without crashing or returning wrong
   results, and rebuilds its own search tables.
6. **Unusable index:** a corrupt, locked or read-only file, or a Python whose SQLite lacks FTS5 or the trigram
   tokenizer, falls back to correct (slow) search, never an error page.
7. **Visible progress:** the existing setup-health progress shows the rebuild, so a slow first search is explained.

## 12. Changes from the code review

Source: `reports/search-perf-code-review-reconciliation.md`. This section overrides earlier ones where they differ.

1. **Damaged position rows (A3).** `tindex.plan()` uses a position only when it is an integer range inside the indexed
   prefix (`pos >= 0`, `len > 0`, `pos + len <= offset`). Otherwise that one file is read whole; the others keep line reads.
2. **Shrunk files (A2).** `_restart()` restarts on any size below the last recorded one, not only below the indexed
   offset. Search and the sweep share it. A pure append still reuses the prefix.
3. **Same-size rewrite between plan and read (A1).** `ReadPlan` also carries the `size` and `mtime_ns` that `plan()` saw.
   On the opened file, a smaller size, or an equal size with another mtime, means a whole-file read plus the stderr
   line. A larger size is an append: the tail is read.
4. **One snapshot per lookup (B2).** `_read_index()` opens the transaction before it checks the schema version, so
   `shortlist()` has the same single snapshot as `plan()`, for every provider.
5. **Retry after another version changed the index (B1).** 60 s instead of one hour, so search warms up by itself soon
   after an overlapping old copy exits. While both copies run, this one rebuilds at most once a minute. The health row no
   longer says another copy is running.

Documented limits:

- **Auggie derived titles with a folding letter (A4).** A query that mixes short and long words can miss a session whose
  derived title matches only through a letter such as `ß`. Fixing it needs a separate title-indexing path.
- **Short-word queries (`ai tracker`).** A word under 3 ASCII characters has no postings, so the candidates are read
  whole: correct, but slower. Line reads for them need 1-2 character postings, a separate storage decision.
