# Help center — mockup spec (for the static HTML/CSS mockup builder)

You have not read the code, and you don't need to. This spec gives every label, value and state you
need. Draw **8 static screens** as HTML/CSS. Each screen is one file at a **1440×900** desktop frame,
except screen 8, which also has 390-wide phone frames. Put numbered **annotation pins** (yellow
circles ①②③ with a short note in a side legend) where this spec says "Annotate". The technical plan
is `reports/help-center-plan.md`.

## Visual language (copy these exactly — they are the app's real tokens)

Dark theme (`:root[data-theme="dark"]` in `aitracker/web/tokens.css`). Draw every screen in dark.

| Role | Token | Value |
|---|---|---|
| Page background | `--surface-page` | `#24211C` |
| Cards / panels | `--surface-raised` | `#2A251F` |
| Top bar | `--surface-top` | `#231F1A` |
| Sunken (inputs, code, active nav row) | `--surface-sunken` | `#1A1714` |
| Note / tip box | `--surface-note` | `#262B22` (border `--line-note` `#6E8A75`) |
| Primary text | `--text-primary` | `#FBFAF7` |
| Secondary text | `--text-secondary` | `#D8CFC2` |
| Muted text / captions | `--text-muted` | `#A89C8B` |
| Faint (disabled) | `--text-faint` | `#877866` |
| Links, eyebrows, accent | `--text-link` / `--accent` | `#8FB187` |
| Solid primary button fill | `--fill-action-solid` | `#8FB187`, text `--text-on-action` `#1E1B17` |
| Lines | `--line-subtle` `#403A31`, `--line-default` `#6E6354`, `--line-strong` `#7A6E5D` |
| Focus ring / Show-me ring | `--line-focus` | `#8FB187` |
| Done | `--state-done` `#8FB187` on `--surface-done` `#22322A` |
| Working / live | `--state-working` | `#29d398` |
| Awaiting / needs you | `--state-awaiting` `#E58F3C`, text `#F5C98E`, surface `#3A2A18` |
| Failed / blocked | `--state-failed` `#D2735A`, text `#E0A491`, surface `#3A211A` |
| Pending / default | `--state-pending` `#B79BE3` on `--surface-pending` `#2B2438` |
| Idle / unknown | `--state-idle` | `#877866` |

- Fonts: `--font-sans` **Inter** (UI), `--font-serif` **Newsreader** (page titles and H2, weight 400,
  letter-spacing −.02em), `--font-mono` **IBM Plex Mono** (setting keys, values, paths, prompts).
- Sizes: page title 29–32px serif. H2 25–28px serif. Tile/card title 14–16px/600. Body 13–14px/1.5.
  Rows 12–12.5px. Eyebrow 9.5–11px/600, uppercase, letter-spacing .06–.14em, colour `#8FB187`.
- Radius 8px (cards), 4px (chips/inputs), pill 999px (status chips). Spacing scale 4/8/12/16/24/32/48.
- Status always uses **a word plus colour**, never colour alone. Chip words: `Done`,
  `Already set (default)`, `To do`, `Optional`, `Cannot start yet`, `Check on this machine`, `Info`.
- Icons are thin line icons (16px). There is no emoji in the chrome.

## The app shell (shared by screens 1–5, 7, 8)

- **Top bar**, 48px, `#231F1A`, bottom line `#403A31`. Left to right: `‹ Classic dashboard` (muted
  link); the app name `ai-tracker` (serif 18px); the view pills `Board · Sessions · Insights ·`
  **`Help`** (Help active: underline `#8FB187`). Right side: a ⌘K search field `Search sessions, help,
  settings…  ⌘K`; then the icon buttons bell, theme, `?` Help, gear Config.
- **Session rail** on the left (collapsed to a 56px icon strip on Help screens). Show 6 tiny session
  dots, one green `#29d398` live.

---

## Screen 1 — Help home

**Purpose.** The landing page. Search, what to do next, and the guides with live progress.

**Layout.** Three columns under the top bar. Left nav 240px, centre content (max 760px), right
column 260px.

- **Left nav** (`#2A251F` panel, labelled "Help navigation"):
  - Search box `Search help, settings, shortcuts…` with hint `?` `>`.
  - Group **Start**: `Getting started` (active), `Classic view`.
  - **Guides** with mini progress: `See your sessions 2/2`, `Launch and resume Claude 2/4`,
    `Keep the tracker running 1/3`, `Use OpenRouter models 0/4`, `Mix models per role 0/4 · needs
    OpenRouter`, `Reach it from your phone 0/3`, `Keep disk and transcripts tidy 2/4`,
    `Update the tracker and agent CLIs 1/2`.
  - **Views**: `Board`, `Sessions`, `Session detail`, `Insights`, `Help`.
  - **Config**: `Interface`, `Board`, `Terminal`, `Agents`, `Usage`, `Models`, `Notifications`, `Server`,
    `Tunnel`, `Data files`.
  - **Reference**: `Coverage`, `States`, `Keyboard`, `Terminal`, `Per-tool`.
- **Centre:**
  - Eyebrow `HELP CENTER`. Serif title `Learn ai-tracker by setting it up`. Muted line
    `Ticks come from this machine's real state, not from pages you opened.`
  - **"Next for you" card** (border-left 3px `#E58F3C`). Title
    `Save your OpenRouter key`. Why line `Unlocks Models, the model catalog and the OpenRouter
    gateway (3 later steps wait on it).` Buttons: `Start this step` (solid), `Open in new tab ↗`
    (ghost), `Skip` (text). Under it, two smaller cards: `Install the background service — keeps the
    tracker up after you close the terminal` and `Wire the queued-note hook — optional`.
  - **Guide cards grid** (2 columns, 8 cards). Each card has a title, a one-line summary, a
    segmented progress bar (green done / purple default / grey todo) and a footer word:
    - `Launch and resume Claude from the browser` · `2 of 4 · next: Log in to Claude`.
    - `Mix models per role with LiteLLM` greyed, with chip `Cannot start yet — needs: OpenRouter key
      saved`.
- **Right column** "Your setup at a glance": a compact list of the health rows, each with a status
  chip.
  - `Queued-note hook — To do`
  - `Background service — Done`
  - `Claude login — Done`
  - `OpenRouter key — Optional`
  - `Claude CLI — Done (v2.4.1)`
  - `Auggie CLI — Optional`
  - `LiteLLM wrappers — Optional`
  - `Transcript retention — Done`
  - `Search index — Done`

  Footer link `Open the full checklist`.

**Annotate.** ① "Next for you" is rule-ranked from live state (failing checks first, then the first
unblocked to-do), no AI. ② The blocked guide card is not a link. ③ The progress bar separates
"default" (purple) from "done by you" (green). ④ The search accepts `?` (help only) and `>`
(settings and actions only).

## Screen 2 — A topic page (`#help/topic/config:terminal`)

**Purpose.** Reference reading about one surface, with the live settings it covers.

**Layout.** Same 3 columns. Left nav: Config → `Terminal` active.

- **Centre:**
  - Breadcrumb `Help › Config › Terminal`.
  - Title `Terminal`. Summary `Where tracker-opened terminals run, how they draw, and what they may start.`
  - Markdown body: 3 short paragraphs. A tip box (`#262B22`): `Tip: "Offer bypass permissions"
    only adds bypass to Claude's Shift+Tab cycle. A session never starts in bypass.`
  - **"Settings on this page"** table (live values). Columns: Setting | Key (mono) | Current |
    Default | (action). Rows:
    - `Terminal enabled` · `TERMINAL` · `on` · `on` · `Already set (default)` · chip `Restart needed`.
    - `Terminal renderer` · `TERM_RENDERER` · `xterm` · `xterm`.
    - `Max terminals` · `MAX_TERMS` · **`16`** · `12` · left bar `#8FB187` = changed from default ·
      `Reset`.
    - `Idle terminal TTL` · `TERM_IDLE_TTL_MIN` · `30` · `30`.
    - `Offer bypass permissions` · `BYPASS_PERMISSIONS` · `on` · `on` · chip `Only from this machine`.
    - `Terminal colours` · `TERM_THEME` · `black` · `black`.
    - `Model gateway` · `GATEWAY` · `anthropic` · `anthropic`.

    Each row ends in `Change here` and `Show in Config ↗`.
  - Keys block: `t` Open a terminal for the focused tile.
  - See also chips: `Terminals`, `Reference › Terminal`, `Guide: Launch and resume Claude`.
- **Right column** "On this page": anchor links `What it is`, `Settings`, `Keys`, `See also`. Button
  `Copy link`.

**Annotate.** ① Values are live from the server. ② A green left bar = changed from default (like VS
Code's modified indicator). ③ `Open in new tab` exists on every topic header (show it top-right of
the title).

## Screen 3 — A guide mid-way, with the step rail and an inline "Do it here"

**Route** `#help/guide/openrouter/gateway`. **Purpose.** The core experience: steps on the side,
doing the step inline.

**Layout.**
- **Left nav** collapsed to the guide list.
- **Centre:**
  - Eyebrow `GUIDE · 4 STEPS · ABOUT 3 MIN`. Title `Use OpenRouter models`. Step heading
    `Step 3 of 4 — Route new sessions through OpenRouter`. Body: 2 lines.
  - **Do-it-here card** (`#2A251F`, 1px `#6E6354`):
    - Row label `Model gateway` with mono key `GATEWAY`.
    - Preview line in mono: `GATEWAY: anthropic → openrouter` ("anthropic" struck through in muted,
      "openrouter" in `#8FB187`).
    - Consequence line: `New Claude sessions start through the OpenRouter launcher. Running sessions
      are not touched. Reversible.`
    - Buttons `Apply` (solid), `Show in Config ↗` (ghost), `Ask Claude…` absent (not an agent step).
    - Small muted line `Writes the same setting Config → Terminal writes. Checked against the current
      value first.`
  - Below the card, a manual fallback in a disclosure: `Prefer to do it yourself?` →
    `Config → Terminal → Model gateway → openrouter`.
  - Footer: `‹ Previous: Sync the model catalog` · `Next: Pick an OpenRouter launcher ›`.
- **Right step rail** (nav labelled "Steps in this guide", numbered `<ol>`):
  1. `Save your OpenRouter key` — chip `Done` (green check).
  2. `Sync the model catalog` — chip `Done`, sub `142 models listed`.
  3. **`Route new sessions through OpenRouter`** — highlighted row (`#1A1714`, left bar `#8FB187`),
     chip `To do`, small text `You are here`.
  4. `Pick an OpenRouter launcher` — chip `Optional`.

  Under the list: `2 of 4 done · ticks update live`.

**Second state on the same artboard** (a smaller inset, bottom-right): the **Undo snackbar** after
Apply. `GATEWAY  anthropic → openrouter  ·  Undo  ·  ×` (10 s, dark inverse `#100E0C`). Step 3's chip
is now `Done`.

**Third inset**: the **conflict state**: `Changed in another tab — now openrouter. Nothing was
overwritten.` with `Refresh`.

**Annotate.** ① The rail is a GOV.UK-style task list: any order, status words, `aria-current="step"`
on the current item. ② Apply sends the old value as `expect`, so a change made in another tab is
caught (inset 3). ③ Undo re-posts the old value. ④ No restart needed, so there is no confirm.

## Screen 4 — Blocked and restart states (same guide frame, different steps)

Two artboards side by side, each a cropped centre + rail.

- **4a Blocked** (`#help/guide/mix-models`): step rail item 1 `Save your OpenRouter key — Cannot start
  yet` (no link, muted, lock icon). Centre panel: chip `Cannot start yet`, line `Needs: OpenRouter key
  saved (Use OpenRouter models, step 1)`, button `Go to that step` (links to the other guide).
- **4b Restart confirm** (`#help/guide/launch/terminal`): a modal over the guide.
  - Title `Turn on terminals?`
  - Body: `TERMINAL: off → on`. `Takes effect after the tracker restarts. Until then, New session
    and Resume stay unavailable.`
  - Buttons `Turn on and remind me to restart` (solid), `Cancel`.
  - No Undo note: `You can turn it off again here.`

**Annotate.** ① A blocked step is never clickable. ② Confirms appear only for restart, policy or
irreversible changes, and they name the exact effect.

## Screen 5 — Two tabs: Help in one, the app in the other (side-by-side composite)

**Purpose.** Show the "Go do it in the app" + "Show me" flow and the live sync.

**Composite.** Two browser windows side by side (each 720×900, with a fake tab strip).
- **Left window, tab title `Help · ai-tracker`, URL `localhost:8790/#help/guide/keep-running/service`**:
  - Step `Install the background service`, chip `To do`.
  - Card text `This one changes launchd, so it's done in Config where its own confirm lives.`
  - Button `Go do it in the app ↗`.
  - A live-wait line with a small spinner: `Waiting for the change… checks when you come back to this tab.`
- **Right window, tab title `ai-tracker`, URL `localhost:8790/#config/Server?show=blk:service`**:
  - The Config dialog open on **Server**. Section nav on the left: `Interface Board Terminal Agents
    Usage Models Notifications Server Tunnel Data files` (Server active).
  - The **Background service** block is ringed: a 2px `#8FB187` outline, 4px offset, soft glow, a
    small tag above it `Here: Background service` and an `Esc` hint. The rest of the dialog is dimmed
    to 60%. The block shows `Not installed` and the button `Install`.
- **Below both**, a third strip "after": the left window's step now shows `Done` with a green check
  and a toast `Background service is installed — ticked from the server`.

**Annotate.** ① The link opens or reuses a named tab (`aitracker-app`), so tabs don't pile up.
② Show me highlights exactly one element. Esc or a click dismisses it. ③ Sync: the app tab posts
"state changed" on BroadcastChannel. The help tab re-reads the server (also on focus and on the
server's event stream). ④ The tick comes from `GET /api/help/state`, not from the click.

## Screen 6 — ⌘K search with kind tags

**Purpose.** One search for sessions, help and settings.

**Layout.** The ⌘K palette (640px wide, centred near the top, over a dimmed board). Query `openrouter`.
- Section **Sessions** (2 rows): `Fix OpenRouter 403 on us host · ai-tracker · 2h ago`,
  `Model tier picker · ai-tracker · yesterday`.
- Section **Help & settings**, each row with a kind tag pill on the left:
  - `SETTING` `Model gateway` · mono `GATEWAY = anthropic` · right: `Config › Terminal`.
  - `STEP` `Save your OpenRouter key` · `Use OpenRouter models · step 1 · To do`.
  - `ACTION` `Route new sessions through OpenRouter` · `GATEWAY → openrouter`.
  - `TOPIC` `Models` · `Config › Models`.
  - `SETTING` `OpenRouter launcher` · `OPENROUTER_LAUNCHER = (empty)`.
- Footer hints: `↑↓ move · ↵ open · ⌘↵ open in new tab · ? help only · > settings & actions`.
- **Inset 6b**: query `>@modified` shows only settings changed from default: `Max terminals
  MAX_TERMS = 16 (default 12)`, `Live window LIVE_WINDOW = 120 (default 300)`.
- **Inset 6c**: query `?undo` → `SHORTCUT  ⌘Z / Ctrl+Z  Undo the last session removal`.

Kind pill colours: Topic `#8FB187` outline, Step `#E58F3C`, Setting `#B79BE3`, Action solid `#8FB187`,
Shortcut/Capability `#A89C8B`.

**Annotate.** ① Ranking: exact key/title > prefix > words > body, with no "recently used" reordering.
② Settings show their live value.

## Screen 7 — "Ask Claude to set this up" confirm

**Route** `#help/guide/launch/hook`. A modal over the guide.

- Title `Ask Claude to set this up?`
- Fact list (each with an icon):
  - `Opens a new Claude session in a tracker terminal, in your home folder (~).`
  - `Claude asks before every edit and command — normal permissions, never bypass at start.`
  - `This step ticks itself when the tracker sees the hook in ~/.claude/settings.json.`
- **Prompt preview** (mono, sunken box, read-only, wraps):
  `Help me wire the ai-tracker queued-note hook. Add /Users/you/…/ai-tracker/hooks/drain-notes.py to
  the Stop, UserPromptSubmit and SessionStart hooks in /Users/you/.claude/settings.json. Show me the
  exact diff and ask before writing. Change nothing else.`
- Buttons `Open terminal and start` (solid), `Do it myself instead` (ghost, expands the manual steps),
  `Cancel`.
- **After-state inset**: the rail item shows `Claude is working on this · terminal 3 · Open`, with a
  green pulse dot. On the right, a strip of the terminal pane showing Claude asking `Edit
  ~/.claude/settings.json? (y/n)`.

**Annotate.** ① This is the only real agent in Help. Everything else is a scripted workflow. ② The
prompt is fixed by the server, with no typed text. ③ It is only shown on this machine, never to a
read-only or remote viewer.

## Screen 8 — Contextual "?", the quick-peek, read-only and phone

Four artboards.

- **8a Config section `?`.** The Config dialog on **Models**. In the section header, a small `?`
  icon button (tooltip `Help for Models`). A quick-peek dialog stacks on top (480px):
  - Title `Models`. Summary line. 3 bullets. A `Settings here` list: `Default wrapper MIX_WRAPPER`,
    `Role defaults MIX_ROLES`, `Extra model ids MIX_MODELS`.
  - Footer buttons `Open in Help center` and `Open in new tab ↗`.
- **8b Board `?`.** The board with the quick-peek on `Board`. Keys table: `? Open Help`,
  `j / k Move tile focus`, `t Open a terminal for the focused tile`, `⌘K Search`, `⌘Z Undo the last
  session removal`, `r Refresh now`.
- **8c Read-only viewer (tunnel).** The guide screen from Screen 3. A banner across the top:
  `View-only — you're on a shared link. Read everything; changes happen on the machine running the
  tracker.` The Do-it card's `Apply` is disabled and the `Ask Claude` button is absent. Rail chips for
  machine facts read `Check on this machine`. Empty-state variant: Help home with "Next for you"
  replaced by `Setup state is only visible on the machine running the tracker.`
- **8d Phone (390×844, two frames).** Frame 1: Help home. The nav is a drawer button `☰ Help`, the
  search sits on top, the Next card follows, then guide cards in one column. Frame 2: a guide step.
  The rail collapses to a sticky bar `Step 3 of 4 · Route through OpenRouter ▾`, open in the second
  frame as a sheet listing the 4 steps with chips. The Do-it card is full width.

**Annotate.** ① `?` never leaves your current view. The full Help center is one click away.
② Remote viewers can read and search everything. Writes are refused by the server, not just hidden.

## Sample data to reuse everywhere

- Port `8790`. App name `ai-tracker`. Home `/Users/you`.
- The 8 guide titles and the step names above.
- Real setting labels (Config row label → key): Live window `LIVE_WINDOW`; Header line `HEADER_LINE`;
  Session snapshot TTL `SNAPSHOT_TTL_MIN`; Pending-work scan `PENDING_INTERVAL` (`90d`); Pending-work
  cleanup `PENDING_CLEAN` (`dry-run`); Terminal colours `TERM_THEME`; Terminal renderer
  `TERM_RENDERER`; Max terminals `MAX_TERMS`; Idle terminal TTL `TERM_IDLE_TTL_MIN`; Terminal enabled
  `TERMINAL`; Offer bypass permissions `BYPASS_PERMISSIONS`; External terminal launch
  `EXTERNAL_TERMINAL`; External terminal app `TERM_APP`; Model gateway `GATEWAY`; OpenRouter launcher
  `OPENROUTER_LAUNCHER`; OpenRouter slot file `OPENROUTER_SLOTS_FILE`; Command allowlist `TERM_ALLOW`;
  Notify command `NOTIFY_CMD`; Notify minimum turn `NOTIFY_MIN_TURN`; Default wrapper `MIX_WRAPPER`;
  Role defaults `MIX_ROLES`; Extra model ids `MIX_MODELS`; Icon style `ICON_STYLE`; Icon size
  `ICON_SCALE`.
- Health rows: `Queued-note hook`, `Background service`, `Claude login`, `OpenRouter key`,
  `Claude CLI`, `Auggie CLI`, `LiteLLM wrappers`, `Transcript retention`, `Search index`, `Usage
  rollups`.

## Revision 2026-12-24

Applies the user's decisions (`reports/help-center-decisions.md`). Where this section and the screens
above disagree, this section wins.

- **Every screen — the top bar.** Remove the `Help` view pill and the `?` Help icon button. In their place,
  one top-bar entry **`Setup and Help`** (help icon + label; active state = underline `#8FB187`). Page
  titles and the ⌘K section heading read `Setup and Help`. The left nav header reads `Setup and Help`.
- **Screen 8 — retired as drawn.** There is no quick-peek dialog. Redraw 8a and 8b as:
  - **8a Config `?`.** The Config dialog on **Models** with the section-header `?` (tooltip
    `Setup and Help for Models`). Beside it, a second browser-tab frame showing `#help/topic/config:models`
    (the full topic page, Screen 2 layout). Annotate: Config stays open; the topic opens in the named tab.
  - **8b Board `?`.** The board, then the same window on `#help/topic/view:board` (Screen 2 layout) with
    the keys table `? Open Setup and Help on this page's topic`, `Esc Close the topmost dialog`,
    `⌘K / Ctrl+K Search sessions, help and settings`, `r Refresh now`, `j / k Move tile focus`,
    `t Open a terminal for the focused tile`, `⌘Z / Ctrl+Z Undo the last session removal`.
  - 8c and 8d keep their content; the banner reads `View-only — you're on a shared link. Read everything;
    changes happen on the machine running the tracker.`, and the action blocks and `Edit` are absent.
- **New Screen 9 — action button inside a guide step** (`#help/guide/keep-running/service` and
  `#help/guide/stay-current/update`, two artboards). The step card holds the **same row Config shows**:
  - 9a `Background service` — status line `Not installed. Install runs this dashboard from launchd at
    login on port 8790, with no shell; it takes over when you stop make serve.` and button `Install`.
  - 9b `Update` — status `main @ 2d2bfbd — Apply review fixes to the resume model picker`,
    `3 behind personal/main (checked 4 min ago)`, `No local changes`; buttons `Check for updates`,
    `Update and restart`; below, the open confirm (role alertdialog, `--state-awaiting` surface) with the
    server's text `2 open terminals will close.` and buttons `Update anyway` (danger) and `Cancel`.
  - A thin frame label above each row: `From Config → Server · same button, same warning`.
  - Annotate: ① This is Config's own control mounted here, not a copy. ② On a shared link the row is
    replaced by `Only from the machine running the tracker` + `Go do it in the app`.
- **Screen 3 / Screen 7 — Ask Claude on more steps.** The `Ask Claude to set this up` button appears on
  every step that has a fixed prompt: `A tool's logs were found`, `Claude CLI`, `Queued-note hook`,
  `Notify command`, `Install uv`, `Start the tunnel` (cloudflared), `Transcript retention`. Screen 7's
  modal is unchanged except annotation ① now reads: Ask Claude is offered on the 7 steps that have a fixed
  prompt; the prompt is always the server's.
- **New Screen 10 — "Edit this topic"** (`#help/topic/view:board?edit=1`). The topic header shows an
  `Edited` chip and buttons `Save`, `Cancel`, `Reset to built-in`. Fields: `Title` (input, counter
  `5 / 120`), `Summary` (textarea, `92 / 400`), `Body` (tall mono textarea, `1,240 / 20,000`). An inset
  shows the Reset confirm: `Replace your text with the built-in text? Your edit is removed.` with
  `Reset` / `Cancel`. A variant chip reads `Edited · built-in text changed since` with an open `Compare`
  disclosure showing the built-in text read-only. Annotate: ① Only on the machine running the tracker.
  ② Only words can be edited; what counts as done and what a button does cannot.
- **New Screen 11 — first-visit hint strip** (the Board view). Directly under the top bar, one line on
  `--surface-note` with `--line-note` border: `Each tile is a session. Live ones pulse; press ? for this
  page's help.`, link `Learn more`, button `Got it`. Annotate: shown once per page; dismissing it keeps
  it dismissed in this browser.
- **Screen 1 — Help home gains "Page hints".** A section below the guide cards: heading `Page hints`,
  toggle `Show a one-line hint on each page's first visit` (On), button `Show hints again`, and a list of
  the five hints (`Board`, `Sessions`, `Session detail`, `Insights`, `Setup and Help`) each with `Edit`.
