# Sweep reviews: reconciliation (main thread, 2026-12-29)
These cover reviews A (`bob-sweep-review-A.md`) and B (`bob-sweep-review-B.md`). Apply every item using its review's Fix direction and Way. Nothing is rejected.

1. Merge A-H1 and B-H1 into one watch fix in `schedule._watch_server`/`_watch_pending`:
   - repair only a job whose plist `WorkingDirectory` is THIS checkout's root, and treat another root as an "other install" row that is report-only;
   - treat an interpreter mismatch as drift only when the old interpreter is gone;
   - a non-service process may repair the server only when it is unloaded and its plist belongs to this root;
   - fail closed when the repair record can't be written.
   Add A's three tests and B's two. Update the watch exception text.
2. B-H2: fix `_c_pyc` (source lives next to `__pycache__`, not inside it; also skip `__init__*`/`__main__*`) and add a selfcheck assertion.
3. A-M2: no sweep in a linked worktree, a `.claude/worktrees/` root or a temp root (in `run_at_start` and `run_cli`). Test it and update the exception text.
4. A-M1: drop the own-port probe in `_a_old_index`. Test it.
5. A-M3: don't rename an export while any `$TRACKER_X` use remains in any scanned profile, and fix the existing fixture's expectation.
6. A-M4: record edited paths; a reverted edit becomes a `user` item; at most one backup per path.
7. A-M5: prune stale `:manual` entries.
8. B-M1: a healthy watch row adds no banner item.
9. B-M2 (= A-L4): detect a crash loop from `state`/`runs` growth, not a stale exit code; drop `has_state` from the drift test.
10. B-M3: ignore `*.lock` in the pending and kept-state checks, and unlink zero-byte legacy locks whose destination exists.
11. Lows, all accepted: A-L1 (backups ≤0600), L2, L3, L5, L6, L7 (`shlex.quote`), L8; HOME patching in `test_rename_sweep.py` setUp; B-L1, L2 (no example-org remote items), L3, L4 (pop `BOB_AUTH`/`TRACKER_AUTH` in `tests/__init__.py`), L5, L6.

Preserved, so don't touch: `bob/update.py`, the `run()` order, the bridge re-register and `.failed` handling, `autoinstall_once`, the tindex cadence, and bundle isolation.
