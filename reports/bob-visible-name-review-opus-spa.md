# Bob visible-name review: SPA slice (opus, adversarial)

Scope: bob/web/** (excluding vendor/), bob/page.py, bob/server.py, plus bob/deeplink.py (it builds the 404 page server.py serves).
State reviewed: worktree `bob-visible-name`, HEAD 4f0f667 **plus the uncommitted working-tree edits** (bob/web/app.js, ext_cr_detail.js, ext_cr_dialogs.js, ext_models.js, ui.js, server.py, deeplink.py are modified and not committed).
Method: `git grep -nIiwE tracker`, `git grep -nIiE 'ai-?tracker|aitracker|session tracker'`, `git grep document.title`, `dashboard`. Then the **assembled runtime artifact** was checked: `page.build_page()` was run and every string/template literal containing "tracker" plus whitespace (that is, prose) was extracted. The base64 PWA manifest was decoded.

## Verdict on the known miss (tab title "<session> · tracker")

- Source line: **bob/web/app.js:1597**. At HEAD it reads `if(title)document.title=title+" · tracker";`. The working tree has `if(title)document.title=title+" · Bob";`.
- Sibling: **bob/web/app.js:2318**. At HEAD it reads `document.title="tracker";` (the title after closing a session). The working tree has `document.title="Bob - The Builder";`, which matches index.html `<title>`.
- The assembled page (`build_page()`) has 1 `" · Bob"` and 0 live `" · tracker"`. The one remaining `· tracker` is a code comment (see C1).
- **Status: fixed in the working tree only. Not committed and not test-pinned.** `git grep '· Bob' tests` finds nothing, and no test asserts the app.js title or scans the page for stale names. Reverting app.js:1597 keeps `make check` green, so the fix is unproven by the gate. See T1.

## Class A: user-visible stale (must change)

None remain in the SPA slice in the working tree. Every prose literal in the assembled page that contains "tracker" is one of these:
- the C1 comment
- `.ai-tracker.bak`, a real filename (B10)
- identifiers (B list)

The following were stale at HEAD and are now fixed (uncommitted):
- app.js:1597 and app.js:2318 (titles)
- app.js:1841, ext_cr_detail.js:820 and ext_cr_detail.js:4243 ("note delivered by Bob")
- the rename toasts in app.js and ext_cr_detail.js ("Renamed in Bob only")
- the queued-note toast and tooltip
- the view-only notes ("Bob never writes to it")
- the Augment degraded text
- ext_cr_dialogs.js: key-saved sub, live panes, kill-switch, bypass-permissions help
- ext_models.js: template confirm, bg-parity note, "Bob-made", restart-proxy confirm
- ui.js:151 palette name "Bob"; ui.js:1759 back-label fallback "Bob"
- server.py: `_NOT_LOCAL`, `_RO_BODY`
- deeplink.py: "Back to Bob"

Verified clean:
- index.html `<title>Bob - The Builder</title>` (l.3)
- apple-mobile-web-app-title "Bob" (l.10)
- PWA manifest (l.12), decoded: name "Bob - The Builder", short_name "Bob"
- logo title (l.82); CR rail brand title (ext_cr_board.js:1050)
- login page (server.py:94,98)
- deep-link 404 `<title>%s · Bob - The Builder</title>` (deeplink.py:90)
- Notification (app.js:1079) shows only the session title and carries no app name

## Cross-slice A (outside my slice, but the text reaches the SPA)

- **X1 bob/models.py:2115**: `raise ModelError("%s has no LiteLLM config the tracker can sync" ...)`. Config → Models' Sync response carries this text and the SPA shows it.
  - FIX: change it to `"%s has no LiteLLM config Bob can sync"`. Do not change the exception type.
  - TEST: a models unit test that calls `sync_aliases` with a non-mix path and asserts `"Bob can sync"` in str(e). It is red at HEAD.
- **X2 bob/rename_sweep.py:754/776/1551**: reasons `"edited since the tracker wrote it"` and `"not a tracker-managed wrapper"`. They reach the CLI sweep report, not the SPA. Hand them to the runtime reviewer.

## Class C: invisible or should-be-Bob, low priority

- **C1 bob/web/ext_vt.js:4365** (comment, shipped verbatim in the served page): ``// `document.title = title + " · tracker"` from the polled session (app.js ~1098)``.
  - FIX: change ` · tracker` to ` · Bob` and `~1098` to `~1597`. Code must not change.
  - WHY: T1's raw-source scan for `· tracker` would hit this comment. Also visible in view-source.
- **C2 tests/test_term_vt_client.py:1967**: the same stale comment (tests slice). Same fix.
- **C3 bob/server.py:188, 1772; app.js:1335; ext_cr_detail.js:1388, 1600; ext_cr_dialogs.js:2001, 2161; ext_cr_boot.js:497**: comments and docstrings that say "tracker" for the app.
  - Optional wording only. Recommend no change (comment churn, no user impact).
- **C4 "dashboard" as a noun**: ext_cr_dialogs.js:478, 1326, 1353, 1358, 1372, 1413, 1952, 2727, 2786, 2813, 2913; ext_cr_board.js:2264 "Remove from dashboard"; ext_cr_boot.js:630 and ext_cr_dialogs.js:2579 "classic dashboard" (a view name); server.py:98, 461.
  - These are a generic noun or a view name, not the product name. **No change.** Rewording to "Bob" would be wrong for "classic dashboard", which is the name of a view.
- **C5 ext_vt.js:4454** standalone terminal tab title `"TERMINAL — " + ...`, then the server row title. It has no app suffix, unlike the session tab's `" · Bob"`.
  - No change. Not stale, and appending would break the test_term_vt_client.py:1942-1944 contract. Document it as a deliberate difference.
- **C6 ext_cr_dialogs.js:3483** `w.document.title = cmd || 'command output'` (popup window). No change.
- **C7 deeplink.py:90** uses `"<code> · Bob - The Builder"` while the session tab uses `"<title> · Bob"`. This is cosmetic inconsistency only. No change, or unify to `· Bob` if the owner prefers.

## Class B: KEEP (guard-test allowlist), with reasons

| # | Literal | Where | Reason to keep |
|---|---|---|---|
| B1 | `tracker.uiState` | app.js:32 | localStorage key; renaming it loses every user's UI state |
| B2 | `tracker.rail.mode`, `tracker.rail` | ext_cr_board.js:629,1118,3710; ext_cr_dialogs.js:765,766,837,843,844 | localStorage key, cross-module `cr:pref` key, and the legacy key read for migration |
| B3 | `tracker.theme` | index.html:6; ui.js:45,78; CSS comment | localStorage key read by the pre-paint head script |
| B4 | `tracker.palette` + palette id `"tracker"` | index.html:6; ui.js:121,124,132-147,151; ext_cr_dialogs.js:2591 | stored palette value. The id is never shown (its display `name` is "Bob"). The id `tracker` is the "no data-palette attribute" default |
| B5 | `tracker.ui` | ext_cr_boot.js:2280-2303; ui.js:1718 | legacy key, read once for migration and then removed |
| B6 | `tracker.next.seen` | ext_cr_boot.js:1360,1361 | localStorage first-run flag |
| B7 | `tracker:session-error` | app.js:994,1001; ext_cr_boot.js:1224 | DOM CustomEvent name (internal contract) |
| B8 | CSS classes `.tracker-next` (436), `html.tracker-readonly` (28), `.tracker-refreshing` (5), `tracker-next cr` | *.css; index.html:250; app.js:675,1142,1153,2426; ext_cr_boot.js:1327 | selectors; never shown |
| B9 | `trackerReadOnly`, `trackerIsLocal`, `from_tracker` | app.js, shared.js, ext_cr_*.js, ui.js | JS identifiers and a server JSON field |
| B10 | `.ai-tracker.bak` | ext_models.js:408 | the real backup filename that models.py:2151 writes. The text must name the file on disk; change it only if models.py changes |
| B11 | `bg_parity === "tracker"` | ext_models.js:396 | server enum value (models.py:600) |
| B12 | `.ai-tracker-pending.lock`; `aitracker/`, `com.aitracker.server` | server.py:1868, 1823/1857/1916/1918 | compat path for a lock pre-rename code holds; migration docstrings |
| B13 | "seq tracker" | ext_vt.js:478,519,521,3324,3470 | a different meaning (sequence tracker), comments |

## Tests

- **T1 (new, closes the gap): tests/test_visible_name_spa.py**
  1. `p = page.build_page()`, then `assertIn('document.title=title+" · Bob"', p)` and `assertIn('document.title="Bob - The Builder"', p)`.
  2. Scan the **assembled** page for quoted or backtick literals that contain whitespace and match `(?i)\btracker\b`, minus the B allowlist (`.ai-tracker.bak`, `.tracker-next` CSS selector strings). Assert the result is empty.
  3. `assertNotIn('· tracker', p)`. This needs the C1 comment fixed.
  4. Decode the manifest data URL in index.html and assert name == "Bob - The Builder" and short_name == "Bob".
  5. `deeplink.error_page("DL-ROUTE")` contains "Back to Bob" and "· Bob".
  6. `server.login_page()` contains "Bob - The Builder".
  - Red proof: at HEAD (4f0f667) checks 1 and 2 fail (`" · tracker"`, `document.title="tracker"`, "Renamed in the tracker only", "note delivered by tracker"). Check 5 fails ("Back to the tracker").

## Reconciled fix list

1. **Commit** the working-tree SPA, server and deeplink edits. The title fix is at app.js:1597 and app.js:2318. It is currently unpushed and uncommitted.
2. **C1**: change the ext_vt.js:4365 comment to `" · Bob"` and `app.js ~1597`. Change the same comment in tests/test_term_vt_client.py:1967 (C2).
3. **X1**: change the models.py:2115 message to "Bob can sync" (cross-slice; the runtime reviewer may already own it).
4. **T1**: add the assembled-page guard test with the B1-B13 allowlist. Prove it red by reverting app.js:1597.
5. No change for C3-C7, or for any B row.
