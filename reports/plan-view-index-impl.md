# Plan view — Plans index leg (branch `plan-view-index`)

Base: `3c82024` (the server leg + classic Plan card). Scope: the control-room
**Plans** pill and its paged index. No server file, no classic card and no
control-room Plan panel change (the `agentplan` panel is the parallel leg).
The primary checkout was never edited; no server was started.

## Files

### New `aitracker/web/ext_plans.js`
`window.CR.plans = {mount, load, openSession}` on the `ext_insights.js` pattern.

- `mount(node, ctx)` builds the view once (filters + list) and subscribes to the
  existing bus: `view:changed` tracks whether Plans is the visible destination,
  `events:v` reloads from offset 0 while it is. No `EventSource` is constructed
  here; `ext_cr_boot.js` owns the one `/api/events` stream.
- `load(reset)` fetches `/api/plans?offset=&limit=100` plus `status`, `project`,
  `q`, `from`, `to` only when set. Reset (filter change, pill navigation, event
  bump) starts at offset 0 and replaces the list; append uses the server's
  `next_offset`. Rows are de-duplicated by `sid`. `counts`, `projects` and
  `status_label` are rendered verbatim; no status or count is derived in JS.
- Paging: `PAGE = 100`, `TRIGGER_ROW = 70`. One `IntersectionObserver` rooted at
  the list scroller observes row `rows.length - (100 - 70) - 1` (row 70 of the
  loaded hundred: 69, 169, …) and calls `load(false)` when it intersects and
  `next_offset` is non-null. A `loading next 100` row is shown while the next
  page is in flight and removed on arrival. The observer is re-armed after each
  append and disconnected on reset.
- Row click (`toggleRow`) expands one inline preview at a time (Esc or a second
  click closes): server `status_label` chip, title, `edited_outside` flag, the
  full body rendered by `mdBlock` in a `.plan-body` scroller starting at the
  top, a revision strip (`GET /api/plan?id=&rev=` shows the server's diff/body),
  a Resume split and an **Open session** button. The row also carries a Resume
  split while `status === "awaiting"`.
- Resume is `termSplit` + `window.ExtLaunch.resumeHandlers(sid)` — the same
  handler map the classic pane and Plan card use; no new resume route.
- `openSession(sid)` calls `ctx.go('detail', sid)` and then, for up to ~3 s,
  looks for `[data-panel="agentplan"]` in `#cr-view-detail` and scrolls it into
  view. The `agentplan` panel is the parallel control-room leg; until it lands
  the detail simply opens (the lookup is a bounded one-shot, not a poller).

### New `aitracker/web/ext_plans.css`
Token-only layout: a centred `max-width: 1280px` column, filter bar, status
chips, list rows and a full-width expanded preview. Reuses the classic Plan
card's `.plan-body` / `.planchip` / `.planrevs` / `.planrev` / `.plandiff` /
`.planfile` / `.planflag` classes. No colour literals, no `z-index`, no
`var(--x,#hex)` fallback (ratchets stay at zero).

### `aitracker/web/ext_cr_board.js`
- `els.viewPlans` (`#cr-view-plans`) added to the content slots and
  `viewSlots()`.
- `els.pillPlans` (`.cr-pill` + `.cr-pill-count`) after Insights; added to
  `updateDestinationActive`, the `view:changed` `lastTopLevelView` set and the
  Ctrl-K palette.
- `update(state)` writes the pill count as the number of list rows whose
  server-computed `plan.status === 'awaiting'` (a count of a server field).

### `aitracker/web/ext_cr_boot.js`
- `showView`/`go` accept `plans`; `go('plans')` calls `CR.plans.load()`.
- `ensureMounted` takes `slots.plans` and mounts `CR.plans`.
- `window.CR.openPlans` and `UI.nav.on('plans', …)`.
- The existing `/api/events` `v` listener emits `events:v` on the bus, so the
  Plans index refreshes through the one stream (no second EventSource/poller).

### Tests
- New `tests/test_plans_index_ui.py` (15 tests): source pins for the pill/view
  wiring, server-owned status/counts, the row-70 observer, the shared Resume
  handler and Open session target; plus a node render of the real bundle with
  mocked `/api/plans` / `/api/plan` / `IntersectionObserver` covering the first
  100 rows, row 70 observed, the `loading next 100` row, append to 200, chips
  and projects from the response, status/project/q/from params, the inline
  preview (markdown body, Resume split, Open session navigation, second-click
  close), the `events:v` reload from offset 0, and the pill's awaiting count.
- `tests/test_ui_modules.py`: manifest gains `ext_plans.js` / `ext_plans.css`;
  baselines gain `escape ext_plans.js = 1` and the new cross-module names.
- `tests/test_cr_topsearch.py`: palette list gains `Plans`.
- `tests/test_cr_topbar_layout.py`: five destination pills, three
  `.cr-pill-count` slots.

## Red proofs (each fix reverted with a scoped Edit, test watched fail, restored)
| Reverted | Test(s) that went red |
|---|---|
| `CR.plans` export of `openSession` | `test_ext_plans_is_a_lazy_cr_module` |
| `PAGE = 100` → 50 | `test_index_is_server_driven`, `test_first_page_is_100_and_row_seventy_is_observed` (`limit=100` missing) |
| `TRIGGER_ROW = 70` → 50 | `test_infinite_scroll_observes_row_seventy`, both row-70 node tests |
| `loading next 100` → `loading more` | `test_infinite_scroll_observes_row_seventy`, `test_second_page_appends_and_shows_loading_row` |
| `ExtLaunch.resumeHandlers(sid)` → `ExtLaunch.nope(sid)` | `test_row_click_expands_with_open_session_and_shared_resume`, `test_row_click_expands_preview_with_body_resume_and_open_session` |
| `ctx.go('detail', sid)` → `ctx.go('detail')` | node Open session navigation assertion |
| pill count write → `''` | `test_board_pill_and_view_slot`, `test_pill_count_is_the_server_awaiting_rows` |
| boot `emit('events:v')` → `emit('events:vX')` | `test_boot_routes_and_event_bridge` |
| `if (active) load(true)` → `if (false) load(true)` | `test_events_bridge_reloads_from_zero` |
| `max-width: 1280px` → 960px | `test_css_is_token_only_and_wide` |
| `next_offset` assignment → `null` | `test_second_page_appends_and_shows_loading_row` |
| `counts = data.counts` → `counts = counts` | `test_chips_and_projects_come_from_the_server` |
| `from` param dropped | `test_filters_are_query_params` |
| `mdBlock(text)` → `textContent` | node preview body assertion |
| injected load-time `throw` | `test_no_fatal` (setUpClass red) |

All restored; `grep` for the proof tokens (`red-proof`, `nope`, `events:vX`,
`loading more`, `PAGE = 50`, `TRIGGER_ROW = 50`, `max-width: 960px`) is clean.

## Deviations / notes
1. **Chip labels are short UI words** (`Awaiting`, `Replied`, `Building`, `All`),
   not the server's full `status_label`; row text always uses `status_label`
   verbatim. This keeps the "server owns status" rule unambiguous.
2. **Open session scrolls to the control-room `agentplan` panel**, not to the
   classic `#card_plan`. The Plans pill is a control-room destination and the
   parallel leg adds that panel; the lookup is defensive so this leg works
   before it lands.
3. **Pill count source is `/api/list` rows** (`plan.status === 'awaiting'`), per
   the plan, not `/api/plans` `counts.awaiting` (which also covers plan files
   whose session is outside the list window). The index's own chips use the
   `/api/plans` counts.
4. **Reset on `events:v` while Plans is visible** reloads from offset 0, as the
   plan specifies. It does not preserve scroll position.
5. **`ext_plans.js` mounts lazily** via `safeMount('plans', …)` in `ensureMounted`;
   `mount` is idempotent for the bus/keyboard bindings (`mounted` guard).

## Post-review fix (finishing leg)

**Plans slot was not a flex column, so the list could not scroll.** The slot
is a flex item of `.cr-content`, but `#cr-view-plans` had only `overflow:
hidden`; `.cr-plans`/`.cr-plans-list`'s `flex: 1` therefore had no definite
height. In a real browser the list expanded to its full content height
(3928px) inside the 713px clipped slot: row 70 was "visible" immediately, so
the observer would have fetched every page at once, and rows below the fold
were unreachable. Fixed in `ext_plans.css` with
`.cr-view#cr-view-plans:not([hidden]) { display: flex; flex-direction: column;
overflow: hidden; }` — `:not([hidden])` keeps `.cr-view[hidden]{display:none}`
winning while the view is away (unlike a plain ID rule, which would out-rank
it). Verified in headless Chrome against the real assembled page CSS: before,
`display:block`, `listClient == listScroll == 3928`, row 70 visible at once;
after, `display:flex`, a 601px scrollport over 3928px, row 70 below the fold,
and `display:none` when hidden. `test_css_is_token_only_and_wide` now pins the
flex-column rule (red-proofed).

## Open questions
None. If the parallel control-room Plan panel lands with a different
`data-panel` id than `agentplan`, the Open-session scroll target needs a
one-line update.