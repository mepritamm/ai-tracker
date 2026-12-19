# Fix 2 — reconciliation of reports/live-fix-health-review.md (main thread, 2026-12-20)

Plan: reports/live-fix-health-plan.md · Impl: reports/live-fix-health-impl.md (00fae57) · Review: reports/live-fix-health-review.md

| Finding | Verdict | Action |
|---|---|---|
| F1 high — new usage row re-creates the "building" banner (live file keeps usage at building) | CONFIRMED. The fix would re-introduce the very symptom it removes. Reverses plan decision 2 (that was my default, not the user's). | APPLY, smallest shape: reuse the readiness helper the index now uses, plus a persisted `usage_ready_at` marker → `stale` (ok) once a first build has finished. No new mechanism. |
| F2 medium — `ready` while changed docs behind the cutoff stay unindexed; sweep always restarts at doc 0 | OVERSTATED for this change. The starvation predates it; the change only alters the label, and search stays correct (direct scan). The fix (rotate the sweep start) edits `sweep()`, which the plan deliberately left alone because the search-performance session works there. | DEFER. Follow-up noted for the search-performance session: starvation makes those docs fall back to direct scan, which costs search speed. |
| F3 medium — a malformed Auggie file never gets a row, so the first build stays at "building 99%" forever | CONFIRMED. Pre-existing, but it is the same "stuck building" symptom this fix exists to remove. | APPLY: an unchanged, unparseable file is marked `complete=2` (scanned directly at search time), as the review proposes. Smallest edit in the per-doc branch; no change to the sweep order. |
| L1 — a recovered corrupt index still shows the old totals and last-sweep time | CONFIRMED, cheap | APPLY: reset them on rebuild. |
| L2 — "N of N indexed" counts docs that are scanned directly | CONFIRMED, wording | APPLY: say "indexed or scanned directly", or count the two separately, whichever is the shorter diff. |
| Nit — a test accepts `building` on an empty corpus; "1 documents" | CONFIRMED | APPLY: tighten the test; singular/plural. |
| Missed by both? | The review didn't say whether the `usage_ready_at` marker survives the usage cache's own schema rebuild. | The applier covers it with one test (rebuild clears the marker, mirroring the index). |

Every applied item ships its red-first test from the review.
