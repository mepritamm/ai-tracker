# Files/links grouping — reconciliation (2026-12-16)

Plan: `files-panel-grouping-plan.md` · Reviews: `files-panel-grouping-review-A.md` (server), `files-panel-grouping-review-B.md` (client) · Implementation commit `af274c9`, base `bd7ac33`.

| # | Finding | Verdict | Decision |
|---|---|---|---|
| A-M1 | Shortening uses Claude's *last* cwd; a `cd` into a subfolder unshortens other repo files and shifts folder groups between polls (4/15 real sessions with edits) | **confirmed** | Fix: shorten against the session's FIRST recorded cwd (stable "project root"), exposed by claude.py on meta; fall back to `meta.cwd`. No git-root detection (would add file I/O). |
| A-L1 | Relative `file_path` in a multi-cwd session → wrong absolute | **overstated** (0 of 2,385 real edits) | No change; note as known gap in the commit message. |
| A-L2 | `$HOME` guard / relative-cwd guard untested | **confirmed** | Add the two red tests. Skip the cwd-normalisation one (harmless per reviewer). |
| A-L3 | Client derives an absolute path in `ext_cr_detail.js:~3038` — policy in the browser | **confirmed** | Client uses the server `absolute` field only; copy disabled when absent. Links keep copying their URL (no `absolute` needed). |
| A-L4 | URL "extension" keeps `?query#frag` | **confirmed** | Strip `?`/`#` before taking the extension. |
| A-L5 | cwd `/` loses leading slashes; file == cwd shows `.`; home itself in `./` | **partly** | Fix only cwd `/` (produces a wrong path). Others: overstated, no change. |
| B1 | `copyEvidence` re-implements copy, no fallback on non-secure origins | **confirmed (high)** | Call existing `copyText(value, done)` (`app.js` ~3011). |
| B2 | Tests never exercise the real click handler (copy wiring / group-by re-render can break green) | **confirmed** | Node test dispatches through the delegated handler: copy click must not open diff; group-by click re-renders with new mode. Drop the no-op `stopPropagation` assertion. |
| B3 | Tap targets ~20px on phones | **confirmed** | Add `.crd-groupbar button`, `.crd-copy-evidence` to the existing 44px rule in the `max-width:480px` block. |
| B4 | `_dlKind` classifies local `reports/pull/…md` as PR | **confirmed** | Classify by host first; match `/pull/` on the URL path only. Red test. |
| B5 | mergeTimeline `rel` change untested | **confirmed** | Add a red assertion. |
| B6 | Source mode lost its header colours | **confirmed (regression)** | Restore the GENERATED HERE / WORKED ON header classes in Source mode. |
| B7 | Kind groups in first-appearance order | **confirmed** | Fixed order from the approved plan: PR, Jira, Confluence, Slack, GitHub, localhost, local file, other web. No need to ask — the user approved that list. |

Missed by both: none identified. Term_vt timing failure (`TestInject.test_inject_while_output_streaming_waits_then_sends_once_quiet`, test_term_vt.py:3502): A/B alternating 3×3 — base bd7ac33 failed 1/3 (load 41), branch passed 3/3. Pre-existing load flake, not caused by this change.
