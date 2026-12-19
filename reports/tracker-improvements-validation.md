# tracker-improvements — real-app validation (2026-12-19)

Isolated server from the staged integration tree (scratchpad `val-tree`, port 8800, real `~/.claude` and `~/.augment` read-only). Load 145–175 throughout. Server and browser torn down afterwards; no 8800 listener left.

| Check | Verdict | Evidence |
|---|---|---|
| V0 page + list | PASS — 200, `/api/list` 1006 sessions, classic + Control Room render, no JS exceptions (console: fonts DNS, manifest icon, expected `/api/term/open` 403s) | `validation-classic.png`, `validation-console.json` |
| V1 search speed | PARTIAL — `tracker`: 96 matches, 262 s cold, 90 s repeat, both `X-Search-Index: scan:incomplete`; no warm-index timing (index never ready) | `validation-gallery.png` |
| V2 Insights | FAIL — after 30 min+: 0 %, $0, "Usage cache is not ready"; caveat visible | `validation-insights.png` |
| V3 detail panels | PARTIAL — sparkline, token mix, peak labels (no %), unread marker, gallery (2 images) render; `/api/lineage` 2 nodes / 1 edge, graph rendering untested | `validation-token-mix.png`, `validation-gallery.png` |
| V4 setup health | PASS — OpenRouter shown optional; unchecked items and the rebuilding index show as unknown, not failures | `validation-health.json` |
| V5 read-only | PASS — local GET of write route 404; read-only GET 403; read-only `/api/health`, `/api/term/list` 403, `/api/search` 200 | — |
| V6 terminal find | PASS — found `val-tree` 1 of 1; test pane closed, its PID stopped | `validation-terminal-find.png` |

Evidence files are in `/private/tmp/claude-501/s/981954996773/scratchpad/`.

## Defect found (V1/V2 root)
Index stalled: 7,409,664 bytes, 806 docs (66 MB of source), all Auggie, **0 Claude**, no growth 18:19 → 18:26; usage tables never written. Corpus ~7.2 GB. Root cause under investigation; V1/V2 re-run after the fix.

## Re-run after the duplicate-ID fix (val2-tree, 45 min)
Claude docs by minute (load1): 0:11 (127) · 5:148 (45) · 10:373 (51) · 15:443 (41) · 20–45:443 (14–52). Index **ready at 15:02** (443 Claude / 88 Auggie / 111 Cursor / 607 VS Code).
- **V2 Insights: PASS (partial build)** — non-zero from 15 min ($31.42 → $796.45 at 45 min); usage 35% built at 45 min (1,323 docs / 13,608 minute rows), full build ~2 h one-time.
- **V1 search: still scan** — 33.0 s at readiness, 38.6 s at 45 min, 96 matches, `scan:incomplete`. Cause: any grown Claude transcript (a live session) makes the Claude shortlist fall back to a full scan (`tindex.py:346-347`). Fix in progress (stale-file hybrid).
- Setup health shows no usage-cache row (index row only).
Server PID exited 0; no 8800 listener left.

## Re-time after the stale-file hybrid (val3-tree, warm copied index)
`tracker`: 35.4 s → 28.4 s → 18.1 s, all `X-Search-Index: used:hybrid`, 96 matches; `selfcheck`: 15.2 s, `used:hybrid`, 61 matches. Load ~30–37. **PASS** on header and counts (index now used). Remaining time is per-hit metadata/snippet reads that warm across requests — follow-up: profile `/api/search` on a warm server.
