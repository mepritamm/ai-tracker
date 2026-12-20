# Fix 3a — reconciliation of reports/live-fix-observe-review.md (main thread, 2026-12-20)

Plan: reports/live-fix-observe-plan.md · Impl: reports/live-fix-observe-impl.md (1ae7850) · Review: reports/live-fix-observe-review.md

| Finding | Verdict | Action |
|---|---|---|
| H1 high: `_Stamped.write` lets another thread run between print()'s text write and its "\n" write, so lines merge and lose their stamp (1284 bad lines in a 16k-line stress test vs 0 unwrapped) | CONFIRMED: a regression the plan wrongly called "unchanged" | APPLY: a per-thread partial-line buffer (`threading.local`), and each whole stamped line written in ONE call under one lock. `flush()` passes through and emits the thread's pending partial so prompts aren't held back. SweepLog emits its line in one write. Add the review's `test_stamped_threads_never_merge_lines`, red first. No more than that: no queue, no writer thread. |
| L: the index worker's first line says `bytes=0` | CONFIRMED, cosmetic; the real fix is inside tindex `sweep()`, which the search-performance session owns | LEAVE. Note it in the impl report as a known gap. |
| L: tests/__init__ uses `setdefault` for TRACKER_LOG_STAMP, so a developer who exports =1 gets stamped test output | CONFIRMED, one line | APPLY: force it to "0" in tests/__init__. |
| L: README says "nothing while idle", but with a live session each worker logs every 10 min | CONFIRMED, wording | APPLY: fix the README sentence. |
| L: the usage worker's stale-bytes path is unreachable | CONFIRMED, if truly dead | APPLY by deletion only if it is provably unreachable and removing it is the shorter diff; otherwise leave it with a one-line `ponytail:` comment. |
| Missed by both? | Does the H1 fix keep `fileno()`/`isatty()`/`encoding` passthrough for code that hands sys.stdout/sys.stderr to subprocesses? | The applier asserts that in one test. |
