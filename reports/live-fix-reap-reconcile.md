# Fix 1 — reconciliation of reports/live-fix-reap-review.md (main thread, 2026-12-20)

Plan: reports/live-fix-reap-plan.md · Impl: reports/live-fix-reap-impl.md (2a86620) · Review: reports/live-fix-reap-review.md (PASS)

| Finding | Verdict | Action |
|---|---|---|
| M1: nothing tests that the reaper waits only on its own pids; `waitpid(-1)` passes every new test | CONFIRMED: a hole in the safety guarantee's test | APPLY (test only): adopt child A, let child B exit 7, assert B's own waitpid still returns status 7. Prove it red with `_reap_now` → `waitpid(-1, WNOHANG)`, then restore. |
| L1: a child started in the same second as the new image is skipped until the next Update | CONFIRMED, benign | DOCUMENT: one `ponytail:` comment at the comparison. Code unchanged. |
| L2: the own-children guard test only catches a reversed comparison | CONFIRMED, cheap | APPLY: a boundary test on a canned `ps` listing. |
| L3: if the reaper thread fails to start or dies, `_ORPHAN_THREAD` stays set and nothing is reaped again | CONFIRMED | APPLY, smallest shape: clear the flag in a `finally` when the thread exits and when start fails, so the next hand-off restarts it. One test. |
| L4: tests patch the global `os.kill` / `subprocess.run` | OVERSTATED: test hygiene only, each patch is scoped to one test | LEAVE. Note it in the impl report. |
| Info items, conventions wording | Reviewer: no new wording needed (narrower than the existing `ps -A` at term_vt.py:5120) | None. |
