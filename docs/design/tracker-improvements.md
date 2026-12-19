# Tracker improvements design

## Search index
Provider adapters supply searchable records through the shared registry. A private, rebuildable index supplies candidates; changed, unindexed, oversized and duplicate-identity records are read directly. Matches are verified before the server returns them to the page. This hybrid avoids relying on stale index entries without rescanning the entire corpus for every change.

**Follow-up:** Search is still slow on a large corpus. Start with the search-performance handover and profile metadata and snippet reads on a warm server, comparing results with a full scan.

## Background usage sweep
A separate worker builds a private, rebuildable usage cache in small, time- and byte-capped sweeps on a timer. The server supplies partial results and build status; the page shows progress and limitations instead of waiting for a complete build.

**Follow-ups:** Copied history can be counted twice; start with cross-session aggregation while preserving per-session history. Setup health lacks a separate usage-cache row. A repeated session identity can also omit a project's configured servers from Insights; start with session-to-project association.

## Queued-note delivery
The notes worker claims a note in app-owned state and delivers it only when the target terminal is verified idle and its prompt is empty. A lock and write generation fence the terminal writes; eligible notes go through the terminal, while unsupported or uncertain input is held for hook delivery or copying instead.

**Follow-ups:** A note ending in an @word may open a file picker; confirm with a real terminal capture before changing delivery. Some foreground probes remain unpinned; start with those checks outside the protected write path and synchronize their reads.

## Patterns to reuse
- Keep policy and limits on the server, with the page rendering them; put shared capabilities at the provider seam.
- Update app-owned state atomically and coordinate claims; never modify transcripts.
- Fence terminal writes with a lock and generation, rechecking the target before each write.
- Prove regression tests by reverting the fix and observing a failure, then restore it and rerun the tests.
