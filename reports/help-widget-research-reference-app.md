# Local orchestration app help widget & settings — research

Repo: `<local-orchestration-app>` (C# ASP.NET host + React/Vite SPA).
Read-only survey; nothing in that repo was modified.

## 1. Where it lives

**Client (all under `app/client/src/`):**

| Concern | File | Key symbols |
|---|---|---|
| The guide modal (two-pane: nav + markdown) | `components/HelpModal.tsx` | `HelpModal({onClose, initialSlug})`, `useHelpDoc(slug)`, `NavRow`, `HELP_COMPONENTS` (lazy React-component pages), `HELP_DEFAULT_SLUG` |
| Manifest: nav tree + tour data | `lib/helpNav.ts` (529 lines) | `HELP_NAV: HelpEntry[]`, `HelpEntry`, `HelpTour`, `helpEntryList()`, `helpSlugExists()`, `HELP_DEFAULT_SLUG = "overview"` |
| Intro tour dialog | `components/IntroTourDialog.tsx` | `IntroTourDialog({hidden, onOpenGuide})` |
| Intro tour state/data | `lib/introTour.ts` | `TOUR_AREAS`, `buildIntroTour(hidden)`, `introTourSeen()`, `openIntroTour()`, `closeIntroTour()`, `useIntroTourOpen()` |
| First-visit page hint band | `components/PageHintBanner.tsx` | `PageHintBanner({onLearnMore})` |
| Hint derivation + storage | `lib/pageHints.ts` | `hintForPath(pathname)`, `readHintState()`, `writeHintState()`, `NO_HINT = {"/settings"}` |
| Host that owns modal + tour | `components/shell/AppShell.tsx` | `help` state, `setHelp({slug})`, auto-open tour effect |
| Toolbar that opens contextual help | `components/shell/TopRail.tsx` | `onLearnMore(slug)` → `setHelp({slug})` |
| Rail Help button | `components/shell/AppRail.tsx` | `openHelp`, `helpOpen`, `ActionRailItem` |
| Help nav item definition | `lib/managedNav.ts` | `{kind:"action", id:"#help", action:"help", label:"Help & Guide", icon:HelpCircle, defaultPlacement:"icon", hideable:true}` |
| Pipeline-gate micro-help (separate) | `lib/gate-help.ts` | `GATE_HELP`, `ENTRY_GATE_HELP`, `EXIT_GATE_HELP`, `gateHelp()`, `kindLabel()` |

**Content files:** `app/client/public/help/*.md` — 108 markdown files + `images/`.
Vite copies `public/` into `app/wwwroot/help/` at build (`vite.config.ts`, `outDir: ../wwwroot`), so ASP.NET
serves them as static files. **No server route or endpoint exists for help** (no `/api/help`, no C# module);
the SPA fetches `/help/<slug>.md` directly and guards against the SPA fallback returning `index.html` (200).

## 2. How it opens, what it shows, how content is authored

**Opening:**
- Rail pinned icon "Help & Guide" (`AppRail`) → `openHelp()` → `AppShell` sets `help = {}` → default page.
- **Contextual deep link:** `PageHintBanner` "Learn more" passes the current page's hint slug into
  `setHelp({slug})`, so Help opens on that page's guide entry. Same channel from the intro tour's
  "Read the guide" and from `IntroTourDialog.onOpenGuide`.
- **No `?`/keyboard shortcut.** No global key handler for help; the quick-launch palette (Ctrl+P) does not
  index help docs.
- **Not URL-addressable:** open state and selected slug are React state only (no query param / route), so a
  help page cannot be bookmarked or shared as a link.

**Contents of the modal:**
- Left: collapsible nav mirroring the app's tabs and sub-tabs, with optional section headers ("Experimental"),
  icons, `gapBefore` spacing.
- Right: rendered markdown (`<Markdown>`, react-query cached with `staleTime: Infinity`), or a lazy React
  component for a few pages that need a live diagram (only `architecture` → `ArchitectureDiagram`).
- Header: title "Help & Guide", a one-line subtitle, and an "Intro tour" button.
- **No search box**, no "what's new"/changelog, no AI ask box, no links to external docs. `helpNav` comments
  say search/vector indexing is a "later" idea.
- Missing file → "This help page hasn't been written yet."

**Intro tour** (`IntroTourDialog`): skippable, area-grouped walk (left nav + one stop at a time). Each stop
has purpose, "pick this over its look-alikes" (`insteadOf`), "Try it" (navigates to the route) and "Read the
guide". Stops whose tab is hidden in Settings → Navigation are omitted. Auto-opens once per browser
(`intro-tour-seen-v1` in localStorage), on the first non-setup page.

**Page hints:** one-line band under the toolbar on first visit to a page, from the same `tour` data
(`hintForPath`); dismissible per page or globally ("Hide all hints"), stored in
`page-hints-v1`.

**Authoring/storage:** plain hand-written markdown files under `public/help/`, one per slug, plus a single
static TypeScript manifest (`HELP_NAV`) that names each slug and its nav placement. No MDX, no generated
content, no front-matter requirement (`getting-started.md` happens to start with `---`, but it's unused).
Slug → filename is 1:1 (`pull-requests` → `/help/pull-requests.md`). Images live in `public/help/images/`.

## 3. Settings UI connected to help

- **Settings → Navigation** (`pages/SettingsPage.tsx`, `NavVisibilityCard`): Help & Theme are placeable,
  hideable items; Settings itself cannot be hidden. Persisted locally (`lib/navPrefs.ts`,
  `nav-prefs-v2`) **and** server-side via `/api/nav-prefs` (todos.db).
- **Settings → Updates** (`components/UpdatesTab.tsx`): buttons "Show the intro tour" (`openIntroTour`) and
  "Show page hints again" (`writeHintState({dismissed:[], off:false})`) — the reset for "don't show again".
- **Setup wizard** (`pages/SetupWizardPage.tsx`): "Take the intro tour" step.
- **Per-setting help text:** `AppConfigStore.cs` `ConfigKeyDef { Help, HelpUrl }` — a hint line under each
  Settings input plus a "Get token →" external link, rendered in `SettingsPage` and indexed by
  Settings search (`lib/settingsModel.ts` includes `s.help`). This is separate from the guide.

There is no dedicated "Help" settings section and no toggle for the guide itself; the only
show/hide controls are nav visibility and the hint/tour resets.

## 4. How help stays in sync with features

- **One manifest, three consumers.** `HELP_NAV[].tour` is the single source for the guide entry, the intro-tour
  stop, and the first-visit page hint (comment in `helpNav.ts`: "so the tour, the hints and the guide share one
  manifest instead of three lists that drift").
- **Tests:** `lib/introTour.test.ts` checks every tour stop is in a known `TOUR_AREAS`, points at an `/app/...`
  route and a guide slug that exists (`helpSlugExists`), one `order` per area, hide-filtering, and hint routing.
- **No test that every page has help.** The manifest is a static copy of the nav, not derived from
  `MANAGED_NAV`, so new tabs/routes silently get no guide entry unless someone adds one. I checked:
  109 nav slugs vs 108 `.md` files — `architecture` is a component page, `settings-augment` has **no file**
  (would render "hasn't been written yet"), and `team-decisivity.md` is an orphan not in the nav.
- **No build step** generating or validating docs. The design doc `docs/design/onboarding-and-setup.md`
  admits: "The help guide is reference, not workflow. ~90 pages, every one shaped like a tab."

## 5. Notable UX to copy / what looks over-built

**Worth copying:**
- Two-pane modal with a nav mirroring the real app tab/sub-tab tree (with optional non-clickable group
  headers and icons) — reads as a walk through the product.
- **Contextual open:** a first-visit hint band whose "Learn more" opens the guide on exactly that page's
  entry; the same slug flows from tour → guide.
- Single manifest carrying `purpose` + `insteadOf` (look-alike disambiguation) reused by tour, hints and guide.
- Lazy-loaded markdown renderer and lazy component pages so Help doesn't tax first paint; `staleTime: Infinity`
  fetch cache.
- Generated `index.html` guard for a missing doc (turns an SPA fallback into a clean "not written yet").
- "Replay tour" and "restore hints" resets in Settings → Updates.
- Per-setting `Help`/`HelpUrl` inline hints + a "Get token" deep link to the provider's token page.

**Looks over-built / gaps:**
- 529-line hand-maintained `helpNav.ts` duplicates the nav; nothing keeps it honest (drift already visible:
  `settings-augment` missing, `team-decisivity` orphaned). A registry/tag on routes or a test over `MANAGED_NAV`
  would be cheaper.
- ~108 hand-written markdown pages is a real authoring/maintenance tax.
- Modal is not deep-linkable (state-only) — a `#help/<slug>` route would let tips, PRs and docs link directly.
- No search in the guide (only a "later" comment), no "what's new" and no in-app doc links.
- `lib/gate-help.ts` is a second, unrelated help surface (pipeline gate tooltips) — fine, but shows help is
  spread across three mechanisms (guide, inline settings hints, gate tooltips).

## Key file list (absolute)
- `<local-orchestration-app>/app/client/src/components/HelpModal.tsx`
- `<local-orchestration-app>/app/client/src/lib/helpNav.ts`
- `<local-orchestration-app>/app/client/src/lib/introTour.ts`
- `<local-orchestration-app>/app/client/src/lib/pageHints.ts`
- `<local-orchestration-app>/app/client/src/components/PageHintBanner.tsx`
- `<local-orchestration-app>/app/client/src/components/IntroTourDialog.tsx`
- `<local-orchestration-app>/app/client/src/components/shell/AppShell.tsx`
- `<local-orchestration-app>/app/client/src/components/shell/TopRail.tsx`
- `<local-orchestration-app>/app/client/src/components/shell/AppRail.tsx`
- `<local-orchestration-app>/app/client/src/lib/managedNav.ts`
- `<local-orchestration-app>/app/client/src/lib/navPrefs.ts`
- `<local-orchestration-app>/app/client/src/components/UpdatesTab.tsx`
- `<local-orchestration-app>/app/client/src/pages/SettingsPage.tsx`
- `<local-orchestration-app>/app/client/public/help/` (108 `.md` + `images/`)
- `<local-orchestration-app>/app/AppConfigStore.cs` (`ConfigKeyDef.Help/HelpUrl`)
- `<local-orchestration-app>/docs/design/onboarding-and-setup.md`
