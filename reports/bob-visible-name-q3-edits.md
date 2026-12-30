# Q3 edit list — comments and docstrings only (bob-visible-name)

Generated from the current worktree. 83 rows across 31 files. Every row is a literal
string replacement; `count` is the number of occurrences replaced. Nothing outside comments
and docstrings is touched. KEEP list (no row): `TRACKER_*`, `AITRACKER_*`, `tracker.py`,
`test_tracker`, `tracker-gap`/`tracker-push`/`tracker-add-contributor`, `tracker-*` skill dirs,
localStorage/CSS keys and classes (`tracker.theme`, `tracker.ui`, `tracker.uiState`,
`tracker.palette`, `tracker.rail[.mode]`, `tracker.next.statchips`, `tracker-next`,
`tracker-readonly`), JS identifiers (`trackerIsLocal`, `trackerReadOnly`), `from_tracker`,
palette id `tracker`/`tracker/classic`, `seq tracker`, `issue tracker`, `.ai-tracker.bak`,
the `# >>> ai-tracker aliases` fence, `com.aitracker.*`, the `aitracker/` alias package,
and the `tracker`/`Tracker` words inside user quotes.

Deferred to the logo session: `tests/test_ui_modules.py` (2 comment hits) and
`bob/web/index.html` `<head>` (localStorage keys/classes only; no edit needed there).

## bob/agent_cli.py

| # | old | new | count |
|---|---|---|---|
| 1 | `the tracker's own terminals` | `Bob's own terminals` | 1 |
| 2 | `Sessions not running in a tracker terminal:` | `Sessions not running in a Bob terminal:` | 1 |
| 3 | `stop the tracker terminals running on THAT wrapper` | `stop the Bob terminals running on THAT wrapper` | 1 |
| 4 | `restart its proxy with the tracker key` | `restart its proxy with Bob's key` | 1 |
| 5 | `A tracker pane showing a daemon job` | `A Bob pane showing a daemon job` | 1 |

## bob/config.py

| # | old | new | count |
|---|---|---|---|
| 1 | `They turn the tracker from a read-only viewer` | `They turn Bob from a read-only viewer` | 1 |
| 2 | `sessions the tracker opens, resumes or shows` | `sessions Bob opens, resumes or shows` | 1 |
| 3 | `A loaded tracker (old or new)` | `A loaded Bob (old or new)` | 1 |
| 4 | `the CURRENT tracker override` | `the CURRENT Bob override` | 1 |
| 5 | `history of every tracker run from this` | `history of every Bob run from this` | 1 |
| 6 | `a tracker-created wrapper` | `a Bob-created wrapper` | 1 |
| 7 | `sessions the tracker opens; read per launch` | `sessions Bob opens; read per launch` | 1 |

## bob/gateway.py

| # | old | new | count |
|---|---|---|---|
| 1 | `the tracker's key source` | `Bob's key source` | 1 |
| 2 | `the tracker never writes it` | `Bob never writes it` | 1 |
| 3 | `session the tracker opens or shows` | `session Bob opens or shows` | 1 |

## bob/models.py

| # | old | new | count |
|---|---|---|---|
| 1 | `so the tracker's own inherited` | `so Bob's own inherited` | 1 |
| 2 | `(a tracker --settings would replace it,` | `(Bob's --settings would replace it,` | 1 |
| 3 | `the wrapper's tracker terminals` | `the wrapper's Bob terminals` | 1 |
| 4 | `with the tracker's key.` | `with Bob's key.` | 1 |
| 5 | `Tracker panes currently running` | `Bob panes currently running` | 1 |
| 6 | `of the tracker panes running` | `of the Bob panes running` | 1 |
| 7 | `a yaml the tracker` | `a yaml Bob` | 1 |
| 8 | `for a tracker-created wrapper` | `for a Bob-created wrapper` | 1 |
| 9 | `since the tracker wrote it` | `since Bob wrote it` | 1 |
| 10 | `Write a tracker-managed wrapper` | `Write a Bob-managed wrapper` | 1 |
| 11 | `Regenerate a tracker-CREATED wrapper` | `Regenerate a Bob-CREATED wrapper` | 1 |
| 12 | `that the tracker created,` | `that Bob created,` | 1 |
| 13 | `A free tracker-managed name` | `A free Bob-managed name` | 1 |
| 14 | `The tracker never holds, reads or writes the key itself` | `Bob never holds, reads or writes the key itself` | 1 |
| 15 | `(tracker-created, or a recorded launch)` | `(Bob-created, or a recorded launch)` | 1 |
| 16 | `from the tracker's own environment` | `from Bob's own environment` | 1 |
| 17 | `The wrapper the tracker writes.` | `The wrapper Bob writes.` | 1 |
| 18 | `<the tracker's key command>` | `<Bob's key command>` | 1 |
| 19 | `the key saved in the tracker's config.json` | `the key saved in Bob's config.json` | 1 |

## bob/plans.py

| # | old | new | count |
|---|---|---|---|
| 1 | `not a tracker note` | `not a Bob note` | 1 |

## bob/providers/claude.py

| # | old | new | count |
|---|---|---|---|
| 1 | `Tracker notes` | `Bob notes` | 1 |

## bob/registry.py

| # | old | new | count |
|---|---|---|---|
| 1 | `renaming a session in the tracker (POST` | `renaming a session in Bob (POST` | 1 |
| 2 | `this title only exists in the tracker` | `this title only exists in Bob` | 1 |
| 3 | `a tracker override is in effect` | `a Bob override is in effect` | 1 |

## bob/server.py

| # | old | new | count |
|---|---|---|---|
| 1 | `sync of a tracker rename` | `sync of a Bob rename` | 1 |
| 2 | `# tracker can run for weeks;` | `# Bob can run for weeks;` | 1 |

## bob/store.py

| # | old | new | count |
|---|---|---|---|
| 1 | `the CURRENT tracker override` | `the CURRENT Bob override` | 1 |
| 2 | `if the tracker restarts` | `if Bob restarts` | 1 |

## bob/term_launch.py

| # | old | new | count |
|---|---|---|---|
| 1 | `running the tracker, so it must never act` | `running Bob, so it must never act` | 1 |

## bob/term_notes.py

| # | old | new | count |
|---|---|---|---|
| 1 | `idle tracker-owned Claude terminals` | `idle Bob-owned Claude terminals` | 1 |

## bob/term_run.py

| # | old | new | count |
|---|---|---|---|
| 1 | `someone holding the tracker password` | `someone holding the Bob password` | 1 |

## bob/term_vt.py

| # | old | new | count |
|---|---|---|---|
| 1 | `of the live tracker panes` | `of the live Bob panes` | 1 |
| 2 | `Stop the Claude in tracker pane` | `Stop the Claude in Bob pane` | 1 |
| 3 | `The tracker panes whose foreground` | `The Bob panes whose foreground` | 1 |
| 4 | `tracker-issued identity` | `Bob-issued identity` | 1 |
| 5 | `a tracker-issued attach` | `a Bob-issued attach` | 1 |
| 6 | `latch a tracker-launched new/cwd pane's id` | `latch a Bob-launched new/cwd pane's id` | 1 |
| 7 | `merged across every tracker run` | `merged across every Bob run` | 1 |

## bob/tindex.py

| # | old | new | count |
|---|---|---|---|
| 1 | `Serialize tracker writers` | `Serialize Bob writers` | 1 |

## tests/test_agent_cli_jobs.py

| # | old | new | count |
|---|---|---|---|
| 1 | `in two tracker terminals` | `in two Bob terminals` | 1 |

## tests/test_agent_cli_outside.py

| # | old | new | count |
|---|---|---|---|
| 1 | `not running in a tracker terminal` | `not running in a Bob terminal` | 1 |

## tests/test_bob_update_bridge.py

| # | old | new | count |
|---|---|---|---|
| 1 | `without the tracker's own BOB_*/TRACKER_*` | `without Bob's own BOB_*/TRACKER_*` | 1 |

## tests/test_cr_registry_fields.py

| # | old | new | count |
|---|---|---|---|
| 1 | `tracker-issued identity` | `Bob-issued identity` | 2 |

## tests/test_integration.py

| # | old | new | count |
|---|---|---|---|
| 1 | `from a tracker terminal/service` | `from a Bob terminal/service` | 1 |

## tests/test_login_session_cleanup.py

| # | old | new | count |
|---|---|---|---|
| 1 | `the tracker never lists as a managed` | `Bob never lists as a managed` | 1 |

## tests/test_models.py

| # | old | new | count |
|---|---|---|---|
| 1 | `whatever the tracker's own env carries` | `whatever Bob's own env carries` | 1 |
| 2 | `whatever the tracker inherited` | `whatever Bob inherited` | 1 |
| 3 | `no tracker config in argv` | `no Bob config in argv` | 1 |

## tests/test_models_write.py

| # | old | new | count |
|---|---|---|---|
| 1 | `never from the tracker` | `never from Bob` | 1 |
| 2 | `tracker-made: no confirm needed` | `Bob-made: no confirm needed` | 1 |
| 3 | `SAVED in the tracker` | `SAVED in Bob` | 1 |
| 4 | `as if the tracker had no record` | `as if Bob had no record` | 1 |
| 5 | `never let the tracker's real key source leak` | `never let Bob's real key source leak` | 2 |
| 6 | `the tracker's saved key even when` | `Bob's saved key even when` | 1 |
| 7 | `with the tracker's key env` | `with Bob's key env` | 1 |

## tests/test_pending_clean.py

| # | old | new | count |
|---|---|---|---|
| 1 | `# -- own tracker` | `# -- own Bob` | 1 |

## tests/test_rename_sweep.py

| # | old | new | count |
|---|---|---|---|
| 1 | `a tracker-created wrapper still baking` | `a Bob-created wrapper still baking` | 1 |

## tests/test_selfcheck.py

| # | old | new | count |
|---|---|---|---|
| 1 | `tracker-issued session identity` | `Bob-issued session identity` | 1 |

## tests/test_title_note.py

| # | old | new | count |
|---|---|---|---|
| 1 | `a tracker-side rename never reached` | `a Bob-side rename never reached` | 1 |

## tests/test_title_sync.py

| # | old | new | count |
|---|---|---|---|
| 1 | `a tracker rename best-effort syncs` | `a Bob rename best-effort syncs` | 1 |

## tests/test_wrapper_health.py

| # | old | new | count |
|---|---|---|---|
| 1 | `the tracker's saved key reaches every wrapper` | `Bob's saved key reaches every wrapper` | 1 |
| 2 | `A tracker-created v1 wrapper` | `A Bob-created v1 wrapper` | 1 |

## hooks/drain-notes.py

| # | old | new | count |
|---|---|---|---|
| 1 | `Anything unexpected — no tracker, no notes` | `Anything unexpected — no Bob, no notes` | 1 |
| 2 | `Finding the tracker: PORT env` | `Finding Bob: PORT env` | 1 |
| 3 | `If the tracker requires a login` | `If Bob requires a login` | 1 |
| 4 | `a wedged tracker must never stall` | `a wedged Bob must never stall` | 1 |

## bob/web/ext_cr_detail.js

| # | old | new | count |
|---|---|---|---|
| 1 | `a tracker-side rename didn't reach` | `a Bob-side rename didn't reach` | 1 |

## tests/fixtures/render_smoke/dom_shim.js

| # | old | new | count |
|---|---|---|---|
| 1 | `tracker's sprite icons` | `Bob's sprite icons` | 1 |
