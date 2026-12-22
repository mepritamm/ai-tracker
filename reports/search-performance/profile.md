# Search performance profile — `GET /api/search`

Date: 2026-12-19
Base: `c13adbcc0c843d491eab39543f552464aaeb7f87` (`personal/main`), worktree `search-perf`.
Scope: measurement only. No source file under `aitracker/` was changed and nothing was committed.

## Environment and index

- Isolated server: `127.0.0.1:8800`, started from this worktree. Ports 8787/8790 were never touched.
  The launcher disabled non-search background workers (usage accumulator, pending worker,
  terminal remember, notify, queued-note delivery, scheduler auto-install, tunnel autostart,
  browser) and did not write the endpoint file. The search-index sweep was left at its normal
  30 s cadence, so live transcripts were re-indexed exactly as in production.
- Warm-up: a fresh `aitracker/index.db` was built in this worktree by driving `tindex.sweep()`
  in a tight loop (read-only on `~/.claude` / `~/.augment`; no index copied from another
  checkout). `/api/health`'s `index` row reported `ok: true` before measuring.
- Index at measurement time: **1,252 docs**, all `complete=1` — Claude 446, Auggie 88,
  VS Code 607, Cursor 111 — **47,505 chunks / 47,505 FTS rows**, DB file
  **109,494,272 bytes** (104.4 MiB). Indexed source bytes by provider:
  Claude 1,267,334,658; Auggie 65,980,641; VS Code 167,875; Cursor 33,257
  (1,333,516,431 total).
- Machine load (`uptime`) was high and variable during the runs: 1-minute load 19–61,
  5-minute 25–101, 15-minute 34–106. Final reading: `60.60 100.65 106.07`.
  Treat absolute times as noisy; the phase *shares* are the stable result.
- Every response was HTTP 200 with `X-Search-Index: used:hybrid`; no response carried
  `X-Search-Truncated`.

## Method

Two independent measurements, both after warm-up:

1. **End-to-end HTTP** (`measure_http.py`): `http.client` GETs to the real server on 8800,
   three runs per query, timing the full request/response. This is the headline number.
2. **In-process phase breakdown** (`profile_search.py`): calls `registry.search_all()` under
   `sys.settrace`, timing only the search functions' own lines, plus a `builtins.open`/`os.open`
   wrapper counting files and logical content bytes. Phases:
   - **FTS query** — `tindex.shortlist` lines 350–353 (one FTS5 `MATCH` per term);
   - **shortlist** — candidate assembly: `index_docs()`, the `docs` table read, and the
     provider's shortlist call overhead;
   - **stale scan** — the `stat()` loop at `tindex.py:337-348` **plus** the direct full reads
     of stale/unindexed/duplicate-ID transcripts that the shortlist forces;
   - **per-hit enrichment** — everything else in the providers and `search_all`: title checks,
     full transcript reads for FTS hits, match counting, snippets, merge/sort;
   - **JSON** — `json.dumps(hits).encode()`, the same call as `server._json` (server.py:415).

   The open counter sees Python-level reads only (logical content bytes); SQLite's C-level
   file I/O is not visible to it.

Queries: `the` (common word), `selfcheck` (rare word), `search index` (phrase),
`claude` (many hits), `zzznotfoundqx` (no hits). Each was run three times after a warm-up pass.

## End-to-end HTTP round trip (port 8800)

| Query | Hits | Median ms | p95 ms | Min ms | Max ms |
|---|---:|---:|---:|---:|---:|
| `the` | 601 | 58,452.7 | 63,474.5 | 57,717.9 | 64,032.4 |
| `selfcheck` | 62 | 13,882.0 | 14,263.9 | 13,044.1 | 14,306.3 |
| `search index` | 147 | 42,921.7 | 44,341.8 | 42,179.7 | 44,499.6 |
| `claude` | 361 | 63,260.5 | 64,544.7 | 60,567.7 | 64,687.4 |
| `zzznotfoundqx` | 0 | 499.5 | 529.1 | 425.3 | 532.4 |
| **All 15 requests (mixed queries)** | — | **42,921.7** | **64,228.9** | 425.3 | 64,687.4 |

## Phase breakdown (in-process, median of 3 runs)

Absolute in-process totals are inflated by tracing and by running alongside the live server;
use the HTTP table for end-to-end time and this table for where the time goes.

| Query | Total ms (p95) | FTS query ms | Shortlist ms | Stale scan ms | Per-hit enrichment ms | JSON ms | Files opened | Bytes read |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `the` | 84,970.8 (85,011.7) | 205.5 | 12.4 | 3,426.5 | 75,642.5 | 2.0 | 1,340 | 1,366,499,364 |
| `selfcheck` | 23,001.7 (36,345.7) | 278.4 | 22.2 | 1,903.6 | 20,745.6 | 0.2 | 879 | 357,137,206 |
| `search index` | 65,875.8 (84,598.7) | 400.9 | 0.0 | 1,755.0 | 64,201.3 | 0.5 | 966 | 862,291,559 |
| `claude` | 56,459.1 (70,937.7) | 209.7 | 0.0 | 1,826.1 | 54,170.1 | 0.8 | 1,167 | 1,204,197,122 |
| `zzznotfoundqx` | 761.3 (932.1) | 4.1 | 0.0 | 367.9 | 397.5 | 0.0 | 823 | 31,649,039 |

"Files opened" counts open calls (distinct paths in parentheses are within ~1% of the same
number); bytes are logical content bytes. The 823 opens on a zero-hit query are 718 Augment
task files (only ~201 KB total), ~95 app-JSON reads (~16 KB), and the direct-scan transcripts.

### Share of request time (median of per-run shares)

| Query | FTS query | Shortlist | Stale scan | Per-hit enrichment | JSON |
|---|---:|---:|---:|---:|---:|
| `the` | 0.24% | 0.01% | 4.03% | 95.48% | 0.00% |
| `selfcheck` | 0.98% | 0.10% | 8.66% | 90.19% | 0.00% |
| `search index` | 0.62% | 0.00% | 2.71% | 96.72% | 0.00% |
| `claude` | 0.38% | 0.00% | 3.11% | 96.58% | 0.00% |
| `zzznotfoundqx` | 0.59% | 0.00% | 55.11% | 44.29% | 0.00% |
| **All 15 runs (median share)** | **0.54%** | **0.00%** | **4.03%** | **95.48%** | **0.00%** |

## Dominant cost

**`aitracker/providers/claude.py:1905-1918`** — for every candidate session the provider
`open(...).read()`s the entire JSONL (`claude.py:1905-1906`) and then calls
`_match_content()` once per search term (`claude.py:1918`), which re-splits the whole text
and `json.loads()` every matching line (`claude.py:1851-1855`). On this corpus that is
0.36–1.37 GB read per query and 90–97% of warm request time. The next fixed cost is the
forced direct read of stale/unindexed/duplicate transcripts selected at `tindex.py:339-347`
and read at `claude.py:1903-1906`; it is only 3–9% of hit queries but over half of the
zero-hit query. FTS itself is ≤0.4 s and JSON serialization is ≤2 ms.

**Biggest lever:** replace the per-hit full-file read + per-term re-parse
(`claude.py:1905-1918`) with matches/snippets served from the FTS index (or a hard cap on
per-hit bytes) — that one path is ~96% of warm request time.

## Caveats

- The corpus is live: sessions were appended/created during the runs, so hit counts moved by
  ±1 between passes (e.g. `selfcheck` 61/62, `the` 599–601). Reported hit counts are the
  stable values from the HTTP runs.
- In-process tracing adds overhead (global trace callback on every call), which is why its
  totals exceed HTTP for the same query. Phase shares, not its absolute totals, are the
  intended output. The HTTP server had no tracing.
- `files opened` / `bytes read` are Python-level logical reads; SQLite's own page I/O is not
  included. Bytes are content bytes consumed (UTF-8 encoded length for text reads).

## Re-run

Scripts live in `<scratch>`:

```bash
cd <worktree>
unset TRACKER_AUTH OR_KEY_CMD

# 1. build this worktree's own index (skip if aitracker/index.db is already warm)
python3 <scratch>/warm_index.py

# 2. isolated server on 8800 (non-search workers off, normal index sweep)
PORT=8800 python3 <scratch>/serve8800.py

# 3. confirm warm: /api/health index row ok=true, then measure HTTP
python3 <scratch>/measure_http.py

# 4. in-process phase/IO profile (server may stay up; it is idle during this)
PROFILE_RUNS=3 python3 <scratch>/profile_search.py

# 5. tables
python3 <scratch>/summarize_results.py
```

Stop only the server PID you started (`kill <pid>`); never `pkill -f aitracker`.
## After the change

Date: 2026-12-22. End-to-end `GET /api/search`, old code against the finished change.

### Setup

- **Old:** `git archive HEAD` (`f21c895`), port 8801. **New:** a copy of this worktree's uncommitted code, port 8800.
  Each had its own index. Background workers other than the index sweep were off, as in the first profile.
- **Code measured.** Search code was edited while this ran (13:53), so everything was measured again on the later
  code. The tables use only that later copy: `tindex.py` sha1 `e5bd9f62`, `providers/claude.py` `6084a0d9`,
  `registry.py` `c8660695`, `server.py` `d05a769c`. It still matched the worktree at 14:19.
- **Index build** (sweeps back to back, 0.05 s apart): new **116 s**, 1,269 docs, 40 sweeps, 103,088,128 bytes, at load
  154–183. Old 163 s, 56 sweeps, 100,827,136 bytes, at load 190–243. The real worker waits 30 s between sweeps, so
  40 sweeps would take roughly 20 minutes in the app (estimated, not measured).
- **Load.** It was about 280 at the start and took about 19 minutes to fall below 20. It rose again during some
  queries, so each row shows its load (1-minute average at request start).
- Bytes and file opens come from a separate request with counters on and the sweep paused. They count `open`,
  `os.read` and `os.pread`, not SQLite's own I/O. p95 is interpolated, as in the first profile; with samples this
  small it is close to the maximum.

### Warm round trip

| Query | Hits | Old, each run (load) | New median | New p95 | New runs, load | Target | Result |
|---|---:|---|---:|---:|---|---:|---|
| `the` | 608 | 43.1 s (16), 26.6 s (20) | **2.21 s** | 5.61 s | 13, load 13–17 | ≤ 3 s | met |
| `claude` | 355 | 34.1 s (16), 26.3 s (16) | **1.53 s** | 3.09 s | 13, load 12–16 | ≤ 2 s | met |
| `search index` | 146 | 34.5 s (20), 18.6 s (18) | **1.06 s** | 1.12 s | 9, load 13–14 | ≤ 2 s | met |
| `selfcheck` | 63 | 6.9 s (68), 6.1 s (24) | **0.47 s** | 0.53 s | 9, load 13–14 | ≤ 2 s | met |
| `zzznotfoundqx` | 0 | 1.2 s (57) | **0.25 s** | 0.39 s | 3, load 10 | ≤ 0.5 s | met |
| `ai tracker` | 100 | 30.7 s (46), 26.0 s (24) | **11.3 s** | 12.9 s | 7, load 9–57 | none | under load |
| `pr review` | 278 | 57.2 s (97), 33.0 s (21) | **24.8 s** | 33.0 s | 7, load 24–99 | none | under load |

- **The medians meet the targets, but not every run or group of three does.** The new-code medians pool every warm
  run in the load range shown. In the paired pass (load 16) the first three runs had medians of 3.17 s for `the` and
  2.45 s for `claude`, both over target. The three later groups of three, at load 13–17, were 2.0–2.1 s and 1.4–1.5 s.
- **The slowest runs** were mostly the first `the` or `claude` of a group, or came right after an old-code scan of over
  1 GB: up to 6.55 s for `the` and 3.52 s for `claude`. File-cache eviction is a likely cause but was not tested.
- `search index` also had 4 runs at load 20–52 (median 1.29 s, max 3.78 s) and `selfcheck` 4 at load 64–68
  (median 0.54 s). They are left out of the table.
- **Two-letter words still read whole files.** `ai` and `pr` are too short for the trigram index, so these queries only
  get a shorter candidate list. At load 24–29 `pr review` took 16.0–16.6 s; at load 67–99 it took 24.8–34.6 s.
  They return `scan:incomplete`; the other queries return `used:hybrid`.

### Files opened and bytes read

| Query | Opens, old → new | Bytes, old → new | Of which `pread`, new | Plan §6 bytes target | Result |
|---|---:|---:|---:|---:|---|
| `the` | 1,345 → 1,343 | 1,464.0 MB → 187.2 MB | 89.6 MB | ≤ 120 MB | missed |
| `claude` | 1,157 → 1,157 | 1,283.8 MB → 145.6 MB | 48.6 MB | ≤ 70 MB | missed |
| `search index` | 961 → 961 | 920.5 MB → 99.2 MB | 23.8 MB | ≤ 40 MB | missed |
| `selfcheck` | 877 → 877 | 402.8 MB → 39.7 MB | 4.2 MB | ≤ 10 MB | missed |
| `zzznotfoundqx` | 824 → 824 | 96.7 MB → 31.7 MB | 0.01 MB | ≤ 35 MB | met |
| `ai tracker` | 1,366 → 916 | 1,468.2 MB → 753.3 MB | 0 | none | |
| `pr review` | 1,366 → 1,092 | 1,468.4 MB → 1,196.9 MB | 0 | none | |

Claude transcripts are now read by position (`pread`). About 31.6 MB of every query is the fixed cost already seen on
the no-hit query. Most of the rest is probably Auggie sessions, which are still read whole.

Median time per provider, new code (Claude / Auggie / VS Code / Cursor): `the` 1,862 / 287 / 52 / 19 ms; `claude`
1,195 / 267 / 67 / 24 ms; `search index` 810 / 172 / 69 / 22 ms; `selfcheck` 375 / 20 / 58 / 17 ms. Auggie is under the
0.5 s follow-up line on these four. On `pr review`, under load, it was 780 ms.

### First query after a restart

Each value is one server restart on the new code. The server process was cold; the operating system's file cache was not
cleared. Old code was not measured cold.

| Query | Time (load) | Target ≤ 5 s |
|---|---|---|
| `the` | **7.02 s (16)**, 4.19 s (13), 4.57 s (25), 3.66 s (23) | missed in 1 of 4 |
| `claude` | 4.36 s (17), 3.08 s (22) | met |
| `search index` | 4.80 s (17), 2.61 s (12) | met |
| `selfcheck` | 2.76 s (16), 1.98 s (21) | met |

An earlier copy of the code also took 7.29 s for a cold `the` (load 22).

### Parity with the kill switch

For each query the same server and index answered twice, normally and with `TRACKER_SEARCH_LINE_READS=0`, with the
sweep paused. Full hit records (all fields, in order) were compared.

- **All 7 queries were equal**, 0 differences. Hits compared: `the` 608, `claude` 354, `search index` 145,
  `selfcheck` 63, no-hit 0, `ai tracker` 100, `pr review` 278.
- Files whose size or mtime changed between the two runs were excluded: 4 across the 7 pairs (one each for `claude`,
  `search index`, `selfcheck`, `ai tracker`). Two were hits, and those two pairs were also equal without the exclusion.
- `ai tracker` and `pr review` read whole files either way, so they do not test the position reads.
- The server log had no "position guard failed" lines.
- The 10 comparisons on the two earlier copies of the code were equal too.
