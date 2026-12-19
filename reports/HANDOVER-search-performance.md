# Handover — make session search fast (follow-up to tracker-improvements)

**Start condition:** the `tracker-improvements` work (integration branch `int-p8`) has landed on `personal/main` via `/tracker-push`. Branch a fresh worktree off `personal/main` (`git fetch personal`). If it has not landed yet, ask the user before starting — the search code below lives only on `int-p8` until then.

## Goal
`GET /api/search?q=<term>` on the real corpus should answer in **≤ 2 s warm, ≤ 5 s cold** (target to confirm with the user), index-backed, with the same match set as a full scan. Today it is index-backed but still slow.

## Measured state (2026-12-19, real corpus ~7.2 GB: 443 Claude, 88 Auggie, 111 Cursor, 607 VS Code docs; load 30–37)
| Query | Time | Header | Matches |
|---|---|---|---|
| `tracker` 1st / 2nd / 3rd | 35.4 / 28.4 / 18.1 s | `used:hybrid` | 96 |
| `selfcheck` | 15.2 s | `used:hybrid` | 61 |
| Before the stale-file fix | 33–39 s | `scan:incomplete` | 96 |
| Before the duplicate-ID fix | 90–262 s | `scan:incomplete` | 96 |

Evidence: `reports/tracker-improvements-validation.md`.

## What is already known (don't re-derive)
- **Index:** `aitracker/tindex.py` — FTS in `aitracker/index.db`, swept by a background worker (50 MiB / 2 s per sweep, 30 s sleep). The first full build takes ~15 min; it is ready when `/api/health` says so.
- **Hybrid shortlist:** `tindex.py` ~line 314 merges FTS hits with stale, unindexed and duplicate-ID files, scanned directly. Over 2,000 stale files it falls back to a full scan. The header is `used:hybrid`, set in `server.py` (~line 744); any provider falling back makes it `scan:…`.
- **Claude provider scan path:** `providers/claude.py` ~1885-1889. Duplicate session IDs across project dirs are scanned directly (fixed in `bf6e5aa`).
- **Known remaining cost (unprofiled):** after the shortlist, each hit still reads its transcript for title, metadata and snippet. A cold metadata cache also reads unmatched Claude transcripts for titles. Times fall 35 → 18 s as caches warm, which points at per-hit / per-session reads, not FTS.
- **Unverified:** how many files are "stale" on a typical live machine; whether `/api/search` reads whole files or tails; whether snippets could come from FTS (`snippet()` / `highlight()`) instead of re-reading the JSONL; whether titles could come from the list cache (`all_sessions()`) the server already holds.

## Plan
1. **Profile first, change nothing.** Run an isolated server (see Rules) on the warm index and wrap `/api/search` with `cProfile`, or time-stamp each stage: FTS query, shortlist build, stale scan, per-hit enrichment, JSON. Count bytes read and files opened per request (patch `open` in a test harness). Write the breakdown to `reports/search-perf-profile.md`.
2. **Research (opus `researcher`):**
   - SQLite FTS5 `snippet()` / `highlight()` / `bm25` costs and limits;
   - contentless and external-content tables, to avoid storing text twice;
   - whether FTS5 trigram fits substring queries;
   - WAL readers alongside the sweep writer.
   Cite primary docs (sqlite.org).
3. **Plan (opus):** from the profile, the 1–3 changes that remove the dominant costs. Likely candidates, to verify:
   - snippets from FTS instead of re-reading transcripts;
   - titles and metadata from the in-memory list cache or a small table in `index.db`;
   - caps on per-hit reads (tail N KB);
   - fewer stale files per query, e.g. tracking a byte offset per file so only the appended tail is scanned.
   Land at the shared seam (`registry.search_all` / `tindex`) for every provider (Claude, Auggie, Cursor, VS Code).
4. **Implement (sonnet) → ONE opus adversarial review → reconcile → apply → gate**, per CLAUDE.md's chain. Every new test is proved red by reverting the fix. Add a test that counts the files read per search on a fixture corpus with one growing transcript.
5. **Validate on the real corpus:** the same queries as the table above, three runs each, recording the header, count and load. Matches must equal a forced full scan (set the stale cap to 0, or use the fallback path) for at least two terms.

## Rules (binding)
- Isolated server only: build a tree with `git checkout-index -a --prefix=<scratch>/val-tree/`, `unset TRACKER_AUTH OR_KEY_CMD`, `PORT=8800`, scheduler auto-install and pending cleanup off, no browser. Stop only your own PID. **Never** touch ports 8787 or 8790, launchd, or `pkill -f aitracker`.
- To skip the 15-minute build, reuse a built index: `sqlite3 <old>/aitracker/index.db ".backup '<new>/aitracker/index.db'"`.
- Read-only on `~/.claude` and `~/.augment`; nothing outbound; stdlib only; no new dependency.
- Any new write or read path must fit an existing `.claude/rules/conventions.md` exception (the search-index note). A wording change needs the user's approval.
- `make check` / the commit hook needs `unset TRACKER_AUTH OR_KEY_CMD;` and runs ~235 modules (15–30 min). Load flakes (PTY timing, `test_service`, pending git timeouts, drain-hook timeout) get one retry, only after load < 120.
- Worktree → `/branch-sync` → push the branch to `personal` → `/tracker-push`. Never `--no-verify`, never force-push beyond `--force-with-lease`.
- Never name the local orchestration app (any spelling; see the progress log's name rule) in code, tests, docs or commit messages.

## Other open follow-ups from tracker-improvements (separate, smaller)
- Insights counts copied history twice (R2-F3; shipped with a caveat).
- Setup health has no usage-cache build row (index row only).
- Insights' configured-server list may omit a duplicate-ID session's project (`usage_acc.py` keeps one path per logical ID).
- Unpinned foreground probes in note delivery (R1-m11). Check with a live capture whether a note ending in `@word` opens Claude's file picker on Enter (R1-m10).
- Review items left documented: R2-F12, R2-F13 (see `reports/tracker-improvements-reconciliation.md`).
