"""Setup and Help content: topics, guides, the fixed action table, fixed agent
prompts, first-visit hints and the reference tables the old Help dialog rendered.

Pure data plus small pure helpers. This module is the only source of help text: the
drift tests import these literals directly, never a merged manifest. Help prose is
not editable in the app; checks, actions, prerequisites, setting keys and agent
prompts are fixed data too.
"""
import copy
import hashlib
import json
import os

CHECK_KINDS = frozenset({
    "always", "providers_any", "cfg_eq", "cfg_set", "cfg_any", "health",
    "or_key", "tunnel_on", "tunnel_cred", "update_ok", "mix_roles",
})
HELP_EXEMPT = frozenset()
BLOCK_IDS = frozenset({"openrouterKey", "service", "update", "claudeLogin",
                       "tunnel", "wrappers", "litellm"})

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOOK_PATH = os.path.realpath(os.path.join(_ROOT, "hooks", "drain-notes.py"))
SETTINGS_PATH = os.path.expanduser("~/.claude/settings.json")

CAPABILITIES = [
        [
            1,
            "Every session, all tools, newest first",
            "board"
        ],
        [
            2,
            "Source badge (7 sources)",
            "board"
        ],
        [
            3,
            "Live dot + 5-minute live window",
            "board"
        ],
        [
            4,
            "Waiting-on-answer end-state",
            "board"
        ],
        [
            5,
            "Just-completed end-state",
            "board"
        ],
        [
            6,
            "\"N live\" filter",
            "board"
        ],
        [
            7,
            "Flag count badge + red edge",
            "board"
        ],
        [
            8,
            "Notes count badge",
            "board"
        ],
        [
            9,
            "Cross-session flag list",
            "dialogs"
        ],
        [
            10,
            "Search sessions, name matches first",
            "board"
        ],
        [
            11,
            "Rename a session",
            "detail"
        ],
        [
            12,
            "Pin above recency",
            "board"
        ],
        [
            13,
            "Agents · repo collapsible group",
            "board"
        ],
        [
            14,
            "In-transcript agents running badge",
            "board+detail"
        ],
        [
            15,
            "New terminal / new Claude session",
            "terminal"
        ],
        [
            16,
            "Manage terminals + live count",
            "terminal"
        ],
        [
            17,
            "Notification bell",
            "board"
        ],
        [
            18,
            "Theme toggle",
            "board+dialogs+terminal"
        ],
        [
            19,
            "Idle sessions don't bury live ones",
            "board"
        ],
        [
            20,
            "Progress ring -> progress spine",
            "detail"
        ],
        [
            21,
            "Stat chips (7)",
            "detail"
        ],
        [
            22,
            "State / Activity split",
            "detail"
        ],
        [
            23,
            "Panels collapse to header, persisted",
            "detail"
        ],
        [
            24,
            "Waiting-on-you header state",
            "detail"
        ],
        [
            25,
            "Summary Goal / Now / So far",
            "detail"
        ],
        [
            26,
            "Decisions & open questions",
            "detail"
        ],
        [
            27,
            "Narration, its own words",
            "detail"
        ],
        [
            28,
            "Narration prev/next + jump-to-latest",
            "detail"
        ],
        [
            29,
            "Live follow / hold your place",
            "detail"
        ],
        [
            30,
            "Unbounded history, page on scroll",
            "detail"
        ],
        [
            31,
            "Markdown rendering",
            "detail"
        ],
        [
            32,
            "Mermaid -> SVG, 8 families",
            "detail"
        ],
        [
            33,
            "Copy per code block",
            "detail"
        ],
        [
            34,
            "Prompts, incl. slash commands",
            "detail"
        ],
        [
            35,
            "Files + diff per edit",
            "detail+dialogs"
        ],
        [
            36,
            "Up/down context expansion",
            "dialogs"
        ],
        [
            37,
            "Expand all",
            "dialogs"
        ],
        [
            38,
            "Diff <> Rendered markdown",
            "dialogs"
        ],
        [
            39,
            "Open in new tab",
            "dialogs"
        ],
        [
            40,
            "Files written by agents, tagged",
            "detail"
        ],
        [
            41,
            "Commands with pass/fail",
            "detail"
        ],
        [
            42,
            "Pull requests, created only",
            "detail"
        ],
        [
            43,
            "merged/closed badges",
            "detail"
        ],
        [
            44,
            "Agent-opened PRs attributed",
            "detail"
        ],
        [
            45,
            "Links, generated vs worked on (new panel)",
            "detail"
        ],
        [
            46,
            "Notes: add/copy/push/remove",
            "detail"
        ],
        [
            47,
            "Delivery chips (turn-end / on idle / on wake / copy it)",
            "detail"
        ],
        [
            48,
            "Background agents & shells",
            "detail"
        ],
        [
            49,
            "Re-run collapse",
            "detail"
        ],
        [
            50,
            "Show N finished",
            "detail"
        ],
        [
            51,
            "Toast + sound + desktop notification",
            "dialogs"
        ],
        [
            52,
            "Fork lineage banner + back-link",
            "detail"
        ],
        [
            53,
            "Search within the session",
            "detail"
        ],
        [
            54,
            "Command runner + constraint stated",
            "detail"
        ],
        [
            55,
            "Model / effort switchers",
            "terminal+detail"
        ],
        [
            56,
            "Context readout",
            "terminal+detail"
        ],
        [
            57,
            "Open / resume / external terminal",
            "detail+terminal"
        ],
        [
            58,
            "Degraded provider messaging",
            "dialogs"
        ],
        [
            59,
            "Config dialog (new)",
            "dialogs"
        ],
        [
            60,
            "Progress spine (new)",
            "detail"
        ],
        [
            61,
            "Heartbeat panel (new)",
            "detail"
        ]
    ]

PROVIDER_NOTES = [
        {
            "name": "Claude Code",
            "ids": [
                "",
                "cli",
                "claude-desktop",
                "sdk-cli",
                "claude-vscode"
            ],
            "ok": "Full support, incl. background agents & shells and PR attribution."
        },
        {
            "name": "Auggie",
            "ids": [
                "auggie"
            ],
            "ok": "Full narration/todos/files/commands.",
            "degraded": "No background-work model — capability 48 shows empty-because-it-cannot-exist, not broken."
        },
        {
            "name": "Augment (VS Code)",
            "ids": [
                "augment-vscode"
            ],
            "degraded": "Chat transcript lives in a per-workspace LevelDB Bob cannot decode — narration degrades honestly; todos and files still read in full."
        },
        {
            "name": "Augment (Cursor)",
            "ids": [
                "augment-cursor"
            ],
            "degraded": "Same LevelDB limitation as Augment (VS Code)."
        }
    ]

HELP_SHORTCUTS = [
        [
            "?",
            "Open Setup and Help on this page's topic"
        ],
        [
            "Esc",
            "Close the topmost dialog"
        ],
        [
            "⌘K / Ctrl+K",
            "Search sessions, help and settings"
        ],
        [
            "All types →",
            "Open the shared results page from any search box"
        ],
        [
            "r",
            "Refresh now"
        ],
        [
            "j / k",
            "Move tile focus"
        ],
        [
            "t",
            "Open a terminal for the focused tile"
        ],
        [
            "⌘Z / Ctrl+Z",
            "Undo the last session removal"
        ]
    ]

TERMINAL_REFERENCE = [
        [
            "Scrollback",
            "Mouse wheel; full-screen programs get arrow keys instead."
        ],
        [
            "Copy",
            "Cmd+C / Ctrl+Shift+C — plain Ctrl+C always sends SIGINT."
        ],
        [
            "Native selection",
            "Hold Shift to force a browser selection even under mouse tracking."
        ],
        [
            "Modified keys",
            "Ctrl/Shift/Alt/Meta + arrows, Home/End, Insert/Delete/PgUp/PgDn, F1–F12."
        ],
        [
            "Alt+Enter",
            "Sends newline-without-submit, not a submit."
        ],
        [
            "Ctrl+Space",
            "Sends NUL."
        ],
        [
            "Mouse reporting",
            "Press/drag/release/wheel forwarded to any program that asks for it."
        ],
        [
            "Renderer switch",
            "Renderer control — xterm (default) or grid, per terminal. Colours: Config → Terminal → Terminal colours. The toolbar theme button shows in a full-tab terminal (flips that tab until reload) and everywhere with Follow app theme."
        ],
        [
            "Model / effort",
            "/model <name> and /effort <level> typed into the CLI when it is in the foreground."
        ]
    ]

STATE_ROWS = [
        [
            "Waiting on you",
            "orange",
            "Unanswered AskUserQuestion / ask-user",
            "Waiting on you · <age>",
            "none"
        ],
        [
            "Working",
            "wheat",
            "Active within the live window",
            "Working",
            "dot pulse, 2.4s"
        ],
        [
            "Flagged",
            "rust",
            "You raised a flag",
            "N flags open",
            "none"
        ],
        [
            "Failing",
            "brick",
            "A command/test returned non-zero",
            "fail + command name",
            "none"
        ],
        [
            "Landed",
            "forest",
            "Last turn completed inside the live window",
            "Landed",
            "none"
        ],
        [
            "Idle",
            "grey",
            "Untouched 5+ minutes",
            "counted, not listed",
            "none"
        ]
    ]

LEGEND_ROWS = [
        [
            "Waiting on you",
            "orange",
            "Waiting on you · <age>"
        ],
        [
            "Working now",
            "wheat",
            "Working"
        ],
        [
            "Your flags",
            "rust",
            "N flags open"
        ],
        [
            "Evidence",
            "dusk",
            "Evidence"
        ],
        [
            "Failures",
            "brick",
            "fail + command name"
        ],
        [
            "Landed",
            "forest",
            "Landed"
        ],
        [
            "Idle",
            "grey",
            "counted, not listed"
        ]
    ]
TOPICS = [
    {"id": "start", "group": "Start", "title": "Getting started",
     "summary": "What Bob reads, what it never does, and the shortest path to a working setup.",
     "body": "Bob reads the session logs Claude Code, Auggie and the Augment extensions "
             "already write on this Mac. It never writes into a session, and nothing leaves this "
             "machine except the optional usage and model-list reads described in the README.\n\n"
             "Work down the guides: each step ticks itself from what this machine actually has. "
             "Steps marked optional are safe to skip.",
     "settings": [], "see": ["guide:first-run", "view:board"]},

    {"id": "view:board", "group": "Views", "title": "Board",
     "summary": "Every session, newest first, with live state, flags and notes.",
     "body": "Each tile is one session. A pulsing dot means it is inside the live window; a red "
             "edge means it has an open flag. The first screen shows BOARD_INITIAL tiles in "
             "attention order; scrolling loads the rest a BOARD_PAGE at a time, in recent-use "
             "order. Press j/k to move, t to open a terminal on the focused tile, and ? for "
             "this page's help.",
     "caps": [1, 2, 3, 4, 5, 6, 7, 8, 10, 12, 13, 14, 17, 18, 19],
     "keys": ["?", "j / k", "t", "⌘K / Ctrl+K", "⌘Z / Ctrl+Z", "r"],
     "settings": ["LIVE_WINDOW", "HEADER_LINE", "SNAPSHOT_TTL_MIN", "BOARD_INITIAL", "BOARD_PAGE"]},
    {"id": "view:sessions", "group": "Views", "title": "Sessions",
     "summary": "The full session rail: filter, pin, search and open any session.",
     "body": "The Sessions view is the long list behind the board. It carries the same server "
             "state as the board, so a pin, flag or note made here is the same one the board shows.",
     "caps": [1, 9, 10, 11, 12], "keys": ["?", "⌘K / Ctrl+K", "r"],
     "settings": ["LIVE_WINDOW", "HEADER_LINE"]},
    {"id": "view:detail", "group": "Views", "title": "Session detail",
     "summary": "What one session did: files, commands, agents, narration and decisions.",
     "body": "The detail view reads the session's own transcript. The session overview sits "
             "inline on the title row — one line of muted text after the title and its Rename/Pin "
             "controls, click to expand — so it never costs the conversation its space. A full-width "
             "band across the top then holds the agent map beside the stat chips. Below the band sit "
             "two columns, the conversation taking the larger share (about 40/60; both shrink "
             "together, the left column never goes below 320px, and below the container threshold "
             "the layout drops to one column): the left column leads with the collapsed Heartbeat (or progress spine, per "
             "Config → Interface → Progress view), whose one-line summary stays visible, then "
             "stacks State and Evidence (Images is a collapsible card inside Evidence), and the "
             "right column leads with the narration — the live Now "
             "card — then the CONVERSATION label and the timeline. Panels collapse and stay "
             "collapsed; the narration is the session's own words, and the evidence panels show "
             "the files, commands and tests behind the summary. The columns compact to one when the "
             "detail has too little width (a narrow window, or the session rail taking its share), "
             "so nothing is clipped. The Control Room / classic choice "
             "is a server setting in Config → Interface → View, not a button on this page.\n\n"
             "A waiting command shows its script in full up to 65,536 characters, with Copy for the exact "
             "text; a longer one shows the first 65,536 characters and says how much was cut. "
             "Above it, Explain sends the script to the Explain model and shows a short AI-written "
             "summary; the button names the model and where the script goes. Pick or change that model "
             "in Config → Agents → Explain model; a LiteLLM wrapper's proxy must be running. The "
             "waiting-command view and Explain are for the machine's owner only: a tunnel or remote "
             "visitor sees the script inside the permission question instead, and Explain is refused. Search "
             "covers everything in the session: prompts, replies, commands and their output, files, "
             "agents and Claude's thinking. For Auggie sessions, search covers what the session view "
             "shows. A search result opens its record; a match in the conversation offers Go to "
             "message, and an agent result opens the agent map, where Back to agents returns to the "
             "list. The Explain setting can be changed only on the machine running Bob.",
     "caps": [11, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 52, 53, 54, 55, 56, 57, 60, 61],
     "keys": ["?", "Esc", "⌘K / Ctrl+K"], "settings": ["SNAPSHOT_TTL_MIN", "HEADER_LINE"]},
    {"id": "view:insights", "group": "Views", "title": "Insights",
     "summary": "Cost, tokens and tool use across sessions, from the local index.",
     "body": "Insights rolls up the local usage cache. It is a read of the same logs the rest "
             "of Bob uses; the cache can be rebuilt at any time.",
     "caps": [], "keys": ["?", "r"], "settings": []},
    {"id": "view:plans", "group": "Views", "title": "Plans",
     "summary": "Every plan a Claude session wrote, and every artifact it published.",
     "body": "Plans has two tabs. Plans lists each session's plan: its plan-mode file under "
             "~/.claude/plans, or a plan file it wrote in its repo (PLAN-*.md, *-plan.md, "
             "plan.md), and the session that wrote it; Artifacts lists, one row per session, the claude.ai "
             "artifacts that session or its subagents published or edited. Open a row in "
             "either tab to read it and resume the session it came from; a plan also lists "
             "its session's artifacts beneath it. The Plans pill shows all plans plus all "
             "artifacts (the Awaiting chip inside the view still counts plans awaiting "
             "review); while the artifact index is still building it shows the plans count "
             "with an indexing marker, never a partial sum.",
     "caps": [], "keys": ["?", "Esc"], "settings": []},
    {"id": "view:help", "group": "Views", "title": "Setup and Help",
     "summary": "Guides that tick themselves, reference pages, and built-in help text.",
     "body": "Setup and Help is the fifth Control Room view. A step's state comes from this "
             "machine, not from whether you have opened the page. Its prose is built in and "
             "read-only; the app has no help editor or override file.",
     "caps": [], "keys": ["?", "Esc"], "settings": []},

    {"id": "config:interface", "group": "Config", "title": "Config — Interface",
     "summary": "View, theme, icon style and icon size.",
     "body": "View picks which view the app opens in — the Control Room or the classic "
             "dashboard — and is server-wide (a phone on the tunnel switches the desktop too). "
             "The rest of the Interface settings change only this browser's presentation. "
             "Reset to defaults also clears the Setup and Help browser preferences.",
     "settings": ["UI_VIEW", "ICON_STYLE", "ICON_SCALE"], "see": ["config:terminal"]},
    {"id": "config:board", "group": "Config", "title": "Config — Board",
     "summary": "The session line, the live window, the snapshot cache and board paging.",
     "body": "The live window is the one liveness threshold: the board, the detail view and the "
             "server all read it from here. Board tiles is the server-owned first-screen size "
             "(BOARD_INITIAL); the board then loads older sessions a BOARD_PAGE at a time as "
             "you scroll. Both are served to the page on /api/list, so every browser sees the "
             "same board.",
     "settings": ["HEADER_LINE", "LIVE_WINDOW", "SNAPSHOT_TTL_MIN", "BOARD_INITIAL", "BOARD_PAGE"],
     "see": ["view:board"]},
    {"id": "config:terminal", "group": "Config", "title": "Config — Terminal",
     "summary": "Terminal on/off, renderer, colours, gateway and launch permissions.",
     "body": "Terminal settings apply to Bob's own terminals. Terminal enabled takes "
             "effect on restart; the bypass-permissions choice is read on every launch.",
     "settings": ["TERMINAL", "TERM_RENDERER", "TERM_THEME", "MAX_TERMS", "TERM_IDLE_TTL_MIN",
                 "TERM_APP", "TERM_ALLOW", "GATEWAY", "BYPASS_PERMISSIONS", "EXTERNAL_TERMINAL"],
     "see": ["concept:terminal", "concept:wrappers"]},
    {"id": "config:agents", "group": "Config", "title": "Config — Agents",
     "summary": "Claude and Auggie CLI versions, doctor and upgrade, and the Explain model.",
     "body": "The Agents section checks the CLIs Bob launches. Version checks run in "
             "the background; doctor and upgrade run only when you press their buttons. "
             "Explain model picks the subscription and model that write a waiting command's "
             "summary; the choice is stored on this machine and can be changed only there.",
     "settings": ["EXPLAIN_WRAPPER", "EXPLAIN_MODEL"], "see": ["guide:stay-current", "guide:launch"]},
    {"id": "config:usage", "group": "Config", "title": "Config — Usage",
     "summary": "Claude plan usage and the OpenRouter key's usage.",
     "body": "Usage reads are on demand and local. They use the CLIs' own credentials; the "
             "Bob sends nothing else.",
     "settings": [], "see": ["concept:wrappers"]},
    {"id": "config:models", "group": "Config", "title": "Config — Models",
     "summary": "Every model source, the wrappers, aliases and the default wrapper.",
     "body": "Models lists every model source Bob can see — your Claude subscription "
             "(~/.claude/cache/model-catalog, which a BOB_MODEL_CATALOG_DIR override can "
             "repoint), your OpenRouter key, and Auggie — the scanned LiteLLM wrappers, and "
             "the aliases Bob may add inside a wrapper's fenced block. Basic health is always on for "
             "your saved key and role picks: Bob rolls up each failed API request off a session's log, "
             "records what a wrapper Test returned, and uses it to flag unroutable models. A failed "
             "request counts only for the wrapper its session was launched on, and a proxy that was down "
             "is not held against a model. "
             "BOB_MODEL_HEALTH=0 switches that off. A pick, or a wrapper's own model, that was removed "
             "from your key, is unroutable or is missing from the running proxy takes a one-run fallback, a healthy "
             "model of the same tier and source, for that run only, on every launch and resume (Resume all, Upgrade "
             "and a proxy restart included), with a notice; it is refused only when there is none, and "
             "then nothing is started. An OpenRouter model whose tier is unknown is replaced only by another one of "
             "unknown tier, and the notice says so. "
             "When you resume a session and its wrapper's own model is not on your key, Bob asks first and names "
             "the model it will use: Just resume goes on, Select models opens the resume window with Models "
             "open, and closing the question starts nothing. In the resume window, a saved model that can't run "
             "now stays saved unless you pick another. "
             "Use this from now on in the notice saves it. A saved model of "
             "another tier is your choice and is used as it is. "
             "Bob never changes a saved model: only your own Save does. A save changes only the role you "
             "changed; if the roles changed in another tab it is refused, so check and save again. Model changes an earlier version "
             "made by itself are listed above the catalog; Dismiss all clears that list and changes no "
             "model. Bob also restarts a mix wrapper's "
             "proxy automatically when the error rollup shows two no-healthy-deployment failures within "
             "ten minutes for a model the wrapper names while its proxy is stale or down "
             "(BOB_PROXY_AUTOCYCLE=0 turns that off); a running proxy is never restarted for that. "
             "A wrapper whose proxy is down has Start proxy. While Bob starts or restarts a proxy, any "
             "other launch or resume of that wrapper is refused; try again when it has finished. "
             "Terminals you opened outside Bob are never stopped or resumed and may lose the proxy. "
             "Sync models refreshes "
             "all sources and publishes them into every wrapper's alias block, and any change is pushed to the page. A wrapper Bob did not create "
             "has a collapsed \"Make <name> work in the background\" block with the lines to "
             "add for a hand-typed launch.",
     "settings": ["OPENROUTER_LAUNCHER", "OPENROUTER_SLOTS_FILE", "MIX_WRAPPER", "MIX_MODELS",
                 "MIX_ROLES"],
     "see": ["guide:openrouter", "guide:mix-models"]},
    {"id": "config:notifications", "group": "Config", "title": "Config — Notifications",
     "summary": "A local command to run when a long turn finishes.",
     "body": "NOTIFY_CMD is an argv list, never a shell string. It runs only on this machine "
             "and only after a turn of at least the configured minimum.",
     "settings": ["NOTIFY_CMD", "NOTIFY_MIN_TURN"], "see": ["guide:keep-running"]},
    {"id": "config:server", "group": "Config", "title": "Config — Server",
     "summary": "Address, background service, login, update, retention and keys.",
     "body": "Server holds the settings that affect the process: the address it binds, the "
             "background service, Claude and Auggie login, in-app update, retention and the "
             "OpenRouter key.",
     "settings": ["PORT", "HOST", "OPENROUTER_API_KEY"], "see": ["guide:stay-current", "concept:remote-access"]},
    {"id": "config:tunnel", "group": "Config", "title": "Config — Tunnel",
     "summary": "A temporary public URL, its credential, and read-only mode.",
     "body": "The tunnel is a Cloudflare quick tunnel started by this process. Its credential "
             "is separate from BOB_AUTH; read-only mode lets a visitor look but not touch.",
     "settings": ["TUNNEL_URL", "TUNNEL_USER", "TUNNEL_PASS", "TUNNEL_READONLY"],
     "see": ["guide:remote", "concept:remote-access"]},
    {"id": "config:data-files", "group": "Config", "title": "Config — Data files",
     "summary": "The pending-work scan, cleanup policy, and app-owned files.",
     "body": "Data files holds the scheduled pending-work scan and its cleanup mode. Safe mode "
             "removes only merged worktrees and scratch directories, never with force.",
     "settings": ["PENDING_INTERVAL", "PENDING_CLEAN"], "see": ["guide:housekeeping"]},

    {"id": "concept:terminal", "group": "Concepts", "title": "Terminals",
     "summary": "Browser terminals, external terminals, and what Bob may launch.",
     "body": "A Bob terminal is a real shell on the machine running Bob. The "
             "terminal is not confined by an allowlist; the command runner in a session is. "
             "Treat a public tunnel with a terminal the way you would treat a root password.",
     "caps": [15, 16, 55, 56, 57], "keys": ["?", "Esc"],
     "settings": ["TERMINAL", "MAX_TERMS", "TERM_IDLE_TTL_MIN", "TERM_RENDERER", "TERM_THEME"],
     "see": ["config:terminal", "ref:terminal"]},
    {"id": "concept:notes-queue", "group": "Concepts", "title": "Queued notes",
     "summary": "Notes typed into a session when it next goes idle.",
     "body": "A queued note is delivered by Bob only when the session's own input box "
             "is idle and empty. It is typed, never injected into the transcript.",
     "caps": [8, 47], "keys": [], "settings": [], "see": ["view:detail"]},
    {"id": "concept:flags", "group": "Concepts", "title": "Flags",
     "summary": "A question you raise on a session, resolved later on this machine.",
     "body": "Flags are app-owned state, not transcript edits. They are recorded from any "
             "device and resolved where the work happens.",
     "caps": [7, 9], "keys": [], "settings": [], "see": ["view:board"]},
    {"id": "concept:deep-links", "group": "Concepts", "title": "Links and link errors",
     "summary": "Every view and dialog has a copyable URL; a stale one is recorded.",
     "body": "Copy the address of any view, panel or dialog and open it in another tab. Session "
             "dialogs use the session's own opaque refs, never a filesystem path. When a link "
             "no longer resolves — a pruned session, a file that left the session, a prompt "
             "that moved — the app keeps the URL, shows a DL- code and records it under "
             "Config → Data files → Link errors. The /fix-flags skill lists the same records "
             "next to the flags; triage them there or clear them from Config.",
     "caps": [], "keys": [], "settings": [], "see": ["view:detail", "config:data-files"]},
    {"id": "concept:wrappers", "group": "Concepts", "title": "Wrappers and gateways",
     "summary": "Plain Claude, the OpenRouter launcher, and LiteLLM mix wrappers.",
     "body": "A wrapper is the executable Bob launches. The model picker can create "
             "and upgrade LiteLLM wrappers; resuming always keeps the wrapper a session was "
             "launched with. A wrapper Bob did not create has a collapsed \"Make <name> "
             "work in the background\" block with the lines to add for a hand-typed launch.",
     "caps": [55, 57], "keys": [], "settings": ["GATEWAY", "OPENROUTER_LAUNCHER", "MIX_WRAPPER",
                                                   "MIX_MODELS", "MIX_ROLES"],
     "see": ["guide:mix-models", "config:models"]},
    {"id": "concept:remote-access", "group": "Concepts", "title": "Remote access",
     "summary": "Tunnel, Tailscale or LAN access, and what stays on this machine.",
     "body": "A tunnel terminates on this machine, so a tunnel visitor is never a local "
             "caller. Read-only tunnel mode serves the dashboard and refuses every write.",
     "caps": [57, 58], "keys": [], "settings": ["TUNNEL_URL", "TUNNEL_USER", "TUNNEL_PASS",
                                                   "TUNNEL_READONLY"],
     "see": ["guide:remote", "config:tunnel"]},
    {"id": "concept:classic", "group": "Concepts", "title": "Classic UI",
     "summary": "The original single-page dashboard, without Setup and Help.",
     "body": "The classic UI has no Help screen. Pick it in Config → Interface → View; a #help "
             "link opened while the classic UI is selected switches the browser to the Control Room.",
     "caps": [], "keys": [], "settings": [], "see": ["view:help"]},

    {"id": "ref:coverage", "group": "Reference", "title": "Capability coverage",
     "summary": "The capability map, provider by provider.",
     "body": "Every capability Bob ships, and where it appears.",
     "render": "capabilities", "settings": []},
    {"id": "ref:states", "group": "Reference", "title": "Session states",
     "summary": "The six words the board uses, and when each one applies.",
     "body": "Waiting outranks everything, including recency.",
     "render": "states", "settings": []},
    {"id": "ref:keyboard", "group": "Reference", "title": "Keyboard shortcuts",
     "summary": "The shortcuts the Control Room binds.",
     "body": "Shortcuts never fire while you are typing in an input, a textarea or a terminal.",
     "render": "shortcuts", "settings": []},
    {"id": "ref:terminal", "group": "Reference", "title": "Terminal reference",
     "summary": "Selection, copy, modified keys and the renderer.",
     "body": "Terminal keys are passed to the program in the terminal.",
     "render": "terminal", "settings": []},
    {"id": "ref:per-tool", "group": "Reference", "title": "Per-tool coverage",
     "summary": "What each provider can and cannot read.",
     "body": "A degraded provider says why it is empty; it is not broken.",
     "render": "providers", "settings": []},
]

GUIDES = [
    {"id": "first-run", "rank": 10, "title": "See your sessions",
     "summary": "Find the logs, then read the board.",
     "steps": [
         {"id": "running", "title": "Bob is running", "check": ("always",),
          "body": "This page is served by Bob, so this step is already true."},
         {"id": "logs", "title": "A tool's logs were found", "check": ("providers_any",),
          "agent": "logs",
          "body": "Bob looks in ~/.claude/projects and ~/.augment/sessions. If nothing "
                  "is found, the guide on the right can ask Claude to look."},
         {"id": "board", "title": "Read the board", "check": None, "topic": "view:board",
          "body": "Open the board and find a session you recognise."},
         {"id": "board-size", "title": "Set the board's first-screen size",
          "check": ("always",), "topic": "config:board",
          "goto": ["Board", "cfg:BOARD_INITIAL"],
          "body": "Board tiles is server-wide now: the first screen shows BOARD_INITIAL tiles, "
                  "then scrolling loads the rest a BOARD_PAGE at a time."},
     ]},
    {"id": "launch", "rank": 20, "title": "Launch and resume Claude from the browser",
     "summary": "Turn the terminal on, check the CLI, log in, and choose the permission mode.",
     "steps": [
         {"id": "terminal", "title": "Browser terminals are enabled", "check": ("cfg_eq", "TERMINAL", True),
          "action": "cfg:TERMINAL=on",
          "body": "The terminal is off by default. Turning it on takes a restart."},
         {"id": "cli", "title": "Claude Code CLI is installed", "check": ("health", "claude-version"),
          "agent": "cli", "goto": ["Agents", "blk:agent-claude"],
          "body": "Bob launches the CLI it finds on its own PATH."},
         {"id": "login", "title": "Claude is logged in", "check": ("health", "claude-login"),
          "needs": ["launch.terminal", "launch.cli"], "action": "block:claude-login",
          "body": "Login runs the CLI's own auth flow in a dedicated terminal."},
         {"id": "bypass", "title": "Offer bypass permissions", "check": ("cfg_any", "BYPASS_PERMISSIONS"),
          "action": "cfg:BYPASS_PERMISSIONS=on", "optional": True,
          "body": "On by default: sessions Bob opens include the bypass flag. Turn it "
                  "off if you want the normal permission prompts."},
         {"id": "hook", "title": "Queued-note hook is wired", "check": ("health", "hook"),
          "agent": "hook", "optional": True,
          "body": "The hook lets a queued note wake a session when it next goes idle."},
     ]},
    {"id": "keep-running", "rank": 30, "title": "Keep it running",
     "summary": "Install the background service and tune the live window and notifications.",
     "steps": [
         {"id": "service", "title": "The background service is installed",
          "check": ("health", "service"), "action": "block:service",
          "body": "The service keeps Bob on its port across logins."},
         {"id": "watch", "title": "Background jobs stay installed",
          "check": ("health", "service-watch"), "optional": True,
          "body": "Bob checks that its scheduled scan and background service are installed and loaded, and repairs them if they drift."},
         {"id": "live", "title": "The live window suits you", "check": ("cfg_set", "LIVE_WINDOW"),
          "action": "cfg:LIVE_WINDOW", "optional": True,
          "body": "The default is 300 seconds. A shorter window makes the live dot stricter."},
         {"id": "notify", "title": "A finish notification is set", "check": ("cfg_set", "NOTIFY_CMD"),
          "action": "cfg:NOTIFY_CMD", "agent": "notify", "optional": True,
          "body": "NOTIFY_CMD runs a local command after a long turn finishes."},
         {"id": "notify-min", "title": "The notification threshold suits you",
          "check": ("cfg_set", "NOTIFY_MIN_TURN"), "action": "cfg:NOTIFY_MIN_TURN", "optional": True,
          "body": "The minimum turn length before a notification, in seconds."},
     ]},
    {"id": "openrouter", "rank": 40, "title": "Use OpenRouter models",
     "summary": "Save the key, choose the gateway, and check the launcher.",
     "steps": [
         {"id": "key", "title": "An OpenRouter key is saved", "check": ("or_key",),
          "action": "secret:OPENROUTER_API_KEY",
          "why": "Unlocks Models and the OpenRouter gateway",
          "body": "The key is stored in config.json on this machine and is never returned by a route."},
         {"id": "account", "title": "The OpenRouter health row is clean",
          "check": ("health", "openrouter"), "optional": True,
          "body": "This row is optional until a key is saved."},
         {"id": "gateway", "title": "New sessions use the OpenRouter gateway",
          "check": ("cfg_eq", "GATEWAY", "openrouter"),
          "action": "cfg:GATEWAY=openrouter", "needs": ["openrouter.key"],
          "body": "Resumes keep the gateway they were launched with; this affects new sessions."},
         {"id": "launcher", "title": "An OpenRouter launcher is configured",
          "check": ("cfg_set", "OPENROUTER_LAUNCHER"), "action": "cfg:OPENROUTER_LAUNCHER",
          "needs": ["openrouter.key"], "optional": True,
          "body": "The launcher is the executable that starts Claude against OpenRouter."},
         {"id": "slots", "title": "A slot file is configured", "check": ("cfg_set", "OPENROUTER_SLOTS_FILE"),
          "action": "cfg:OPENROUTER_SLOTS_FILE", "optional": True,
          "body": "Optional: a file of model slots for the OpenRouter launcher."},
         {"id": "catalog", "title": "The model catalog is loaded", "check": None,
          "goto": ["Models", "blk:model-sync"], "needs": ["openrouter.key"],
          "body": "Open Config → Models to load every source — your key, your Claude subscription and Auggie — and keep them pushed to the page."},
     ]},
    {"id": "mix-models", "rank": 50, "title": "Mix models with LiteLLM wrappers",
     "summary": "Install uv and LiteLLM, create a wrapper, and choose role defaults.",
     "steps": [
         {"id": "uv", "title": "uv is available", "check": None, "agent": "uv",
          "needs": ["openrouter.key"], "optional": True,
          "body": "uv installs LiteLLM. The guide can ask Claude to check first."},
         {"id": "litellm", "title": "LiteLLM is installed", "check": ("health", "wrappers"),
          "action": "block:litellm", "needs": ["openrouter.key"],
          "body": "The install runs in the background and is confirmed first."},
         {"id": "wrapper", "title": "A mix wrapper exists", "check": ("health", "wrappers"),
          "action": "block:wrappers", "needs": ["openrouter.key", "mix-models.litellm"],
          "body": "Create or recreate a Bob-managed claude-* wrapper."},
         {"id": "mix-wrapper", "title": "A default wrapper is chosen", "check": ("cfg_set", "MIX_WRAPPER"),
          "action": "cfg:MIX_WRAPPER", "needs": ["openrouter.key"], "optional": True,
          "body": "The default wrapper for new sessions."},
         {"id": "mix-roles", "title": "Role defaults are set", "check": ("mix_roles", "MIX_ROLES"),
          "action": "cfg:MIX_ROLES", "needs": ["openrouter.key"], "optional": True,
          "body": "Map opus/sonnet/haiku/subagent roles to the wrapper's model names."},
         {"id": "mix-models", "title": "Extra model ids are listed", "check": ("cfg_set", "MIX_MODELS"),
          "action": "cfg:MIX_MODELS", "optional": True,
          "body": "Optional extra ids to offer in the picker, one per line."},
     ]},
    {"id": "remote", "rank": 60, "title": "Open it from another device",
     "summary": "Start the tunnel, read the credential once, and choose read-only.",
     "steps": [
         {"id": "start", "title": "The tunnel is running", "check": ("tunnel_on",),
          "action": "block:tunnel", "agent": "cloudflared",
          "body": "Starting the tunnel creates a public URL and a separate credential."},
         {"id": "credential", "title": "The tunnel credential is available",
          "check": ("tunnel_cred",), "goto": ["Tunnel", "blk:tunnel-cred"],
          "needs": ["remote.start"],
          "body": "The generated password is shown once. Reveal it in Config → Tunnel."},
         {"id": "readonly", "title": "Read-only mode is chosen", "check": None,
          "goto": ["Tunnel", "blk:tunnel-start"], "needs": ["remote.start"],
          "body": "Turn on read-only when you only want to look from the other device."},
     ]},
    {"id": "housekeeping", "rank": 70, "title": "Keep transcripts and clean up",
     "summary": "Retention, the pending-work scan, and the background caches.",
     "steps": [
         {"id": "retention", "title": "Transcripts are not at risk of cleanup",
          "check": ("health", "retention"), "agent": "retention",
          "body": "Claude Code's cleanupPeriodDays decides how long transcripts stay."},
         {"id": "interval", "title": "The pending-work scan is scheduled",
          "check": ("cfg_set", "PENDING_INTERVAL"), "action": "cfg:PENDING_INTERVAL", "optional": True,
          "body": "How often Bob looks for merged worktrees and scratch directories."},
         {"id": "clean", "title": "Safe cleanup is chosen", "check": ("cfg_eq", "PENDING_CLEAN", "safe"),
          "action": "cfg:PENDING_CLEAN=safe", "optional": True,
          "body": "Safe mode deletes merged worktrees and scratch dirs, never with force."},
         {"id": "index", "title": "The search index is healthy", "check": ("health", "index"),
          "optional": True, "body": "The index is a cache; search falls back to a direct scan."},
         {"id": "usage", "title": "The usage cache is healthy", "check": ("health", "usage"),
          "optional": True, "body": "The usage cache is a cache; it can be rebuilt."},
     ]},
    {"id": "stay-current", "rank": 80, "title": "Stay current",
     "summary": "Update Bob and the agent CLIs.",
     "steps": [
         {"id": "update", "title": "Bob is up to date", "check": ("update_ok",),
          "action": "block:update",
          "body": "Check for updates fetches this checkout's own upstream only when you ask. "
                  "Update and restart installs it in place; on an install from before the "
                  "rename, the first start moves your saved settings and data (the OpenRouter "
                  "key, kept private, flags, titles, notes, wrappers and the search index) "
                  "from the previous version's folder into Bob's own folder, then "
                  "re-registers the background service under its new name. After each "
                  "update the check also lists, in Setup status, any line in your own files "
                  "(CLAUDE.md, rules, shell profiles, git config) that still uses the old "
                  "name, with its file and line; those lines are never edited for you. "
                  "The first start also moves the checkout folder to bobthebuilder and "
                  "leaves a link at the old path."},
         {"id": "rename", "title": "Old-name leftovers are cleaned up", "check": ("health", "rename"),
          "optional": True,
          "body": "After the rename, Bob removes its own old files and lists the ones only you can change, with the command to run."},
         {"id": "folder-rename", "title": "The checkout folder is bobthebuilder",
          "check": ("health", "folder-rename"), "optional": True,
          "body": "On the first start after this update, Bob moves the checkout folder to "
                  "bobthebuilder and leaves the old path as a link. If the row shows a "
                  "command, run it to finish the move by hand."},
         {"id": "claude", "title": "Claude Code is current", "check": ("health", "claude-version"),
          "goto": ["Agents", "blk:agent-claude"], "optional": True,
          "body": "Doctor and upgrade are in Config → Agents."},
         {"id": "auggie", "title": "Auggie is current", "check": ("health", "auggie-version"),
          "goto": ["Agents", "blk:agent-auggie"], "optional": True,
          "body": "Auggie is optional; this row is quiet when it is not installed."},
     ]},
]

ACTIONS = {
    "cfg:TERMINAL=on": {"kind": "cfg", "key": "TERMINAL", "value": True, "risk": "restart",
                          "confirm": "Turn on terminals?",
                          "consequence": "Takes effect after Bob restarts. Until then, "
                                         "New session and Resume stay unavailable."},
    "cfg:LIVE_WINDOW": {"kind": "cfg", "key": "LIVE_WINDOW", "input": "int", "risk": "reversible"},
    "cfg:NOTIFY_CMD": {"kind": "cfg", "key": "NOTIFY_CMD", "input": "argv", "risk": "policy"},
    "cfg:NOTIFY_MIN_TURN": {"kind": "cfg", "key": "NOTIFY_MIN_TURN", "input": "int", "risk": "reversible"},
    "cfg:BYPASS_PERMISSIONS=on": {"kind": "cfg", "key": "BYPASS_PERMISSIONS", "value": True,
                                  "risk": "policy"},
    "cfg:PENDING_INTERVAL": {"kind": "cfg", "key": "PENDING_INTERVAL", "input": "interval",
                             "risk": "reversible"},
    "cfg:PENDING_CLEAN=safe": {"kind": "cfg", "key": "PENDING_CLEAN", "value": "safe", "risk": "policy",
                               "consequence": "Each scheduled scan will delete merged worktrees and "
                                               "scratch dirs (never --force)."},
    "cfg:GATEWAY=openrouter": {"kind": "cfg", "key": "GATEWAY", "value": "openrouter",
                              "risk": "reversible"},
    "cfg:OPENROUTER_LAUNCHER": {"kind": "cfg", "key": "OPENROUTER_LAUNCHER", "input": "str",
                                "risk": "reversible"},
    "cfg:OPENROUTER_SLOTS_FILE": {"kind": "cfg", "key": "OPENROUTER_SLOTS_FILE", "input": "str",
                                  "risk": "reversible"},
    "cfg:MIX_WRAPPER": {"kind": "cfg", "key": "MIX_WRAPPER", "input": "str", "risk": "reversible"},
    "cfg:MIX_ROLES": {"kind": "cfg", "key": "MIX_ROLES", "input": "roles", "risk": "reversible"},
    "cfg:MIX_MODELS": {"kind": "cfg", "key": "MIX_MODELS", "input": "lines", "risk": "reversible"},
    "cfg:EXPLAIN_WRAPPER": {"kind": "cfg", "key": "EXPLAIN_WRAPPER", "input": "str",
                            "risk": "reversible"},
    "cfg:EXPLAIN_MODEL": {"kind": "cfg", "key": "EXPLAIN_MODEL", "input": "str",
                          "risk": "reversible"},
    "secret:OPENROUTER_API_KEY": {"kind": "block", "block": "openrouterKey", "local_only": True},
    "block:service": {"kind": "block", "block": "service", "local_only": True},
    "block:update": {"kind": "block", "block": "update", "local_only": True},
    "block:claude-login": {"kind": "block", "block": "claudeLogin", "local_only": True,
                          "needs_terminal": True},
    "block:tunnel": {"kind": "block", "block": "tunnel", "local_only": True},
    "block:wrappers": {"kind": "block", "block": "wrappers", "local_only": True},
    "block:litellm": {"kind": "block", "block": "litellm", "local_only": True},
}

AGENT_PROMPTS = {
    "logs": "Find where Claude Code and Auggie keep session logs on this Mac (~/.claude/projects and "
            "~/.augment/sessions) and tell me whether any exist and why Bob might not see them. "
            "Read only: change nothing.",
    "cli": "Check whether the Claude Code CLI is installed and on the PATH that a launchd service sees on "
           "this Mac. Explain what is missing and the exact fix, and run an install only after I approve it. "
           "Do not change anything else.",
    "hook": "Help me wire the Bob queued-note hook. Add {hook} to the Stop, UserPromptSubmit and "
            "SessionStart hooks in {settings}. Show me the exact diff and ask before writing. Change nothing else.",
    "notify": "Help me write a Bob NOTIFY_CMD for this Mac: a JSON argv list whose first element is an "
              "absolute path to an executable, using {title} {project} {minutes}. Test it once with my approval, "
              "then print the final JSON for me to paste into Setup and Help. Do not edit any file.",
    "uv": "Help me install uv for Bob's LiteLLM wrappers. Check whether uv is on PATH, explain the "
          "install command for this Mac, and run it only after I approve. Do not install anything else.",
    "cloudflared": "Check whether cloudflared is installed and on PATH on this Mac for Bob's tunnel. "
                   "Explain the install command and run it only after I approve. Do not start a tunnel or "
                   "install anything else.",
    "retention": "Help me check Claude Code's cleanupPeriodDays in {settings} so Bob keeps older "
                 "transcripts. Show the current value, propose a new one, show the exact diff and ask before "
                 "writing. Change nothing else.",
}

HINTS = {
    "board": "Each tile is a session. Live ones pulse; press ? for this page's help.",
    "sessions": "Every session from every tool, newest first. Filter, pin or search with ⌘K.",
    "detail": "What this session did: files, commands, agents and narration, in order.",
    "insights": "Cost, tokens and tool use across your sessions, from the local index.",
    "help": "Guides tick themselves from what this machine actually has set up.",
    "plans": "Plans and artifacts, newest first. Open a row to read it, or switch tabs.",
}


def _render_prompt(text):
    return text.replace("{hook}", HOOK_PATH).replace("{settings}", SETTINGS_PATH)


RENDERED_PROMPTS = {key: _render_prompt(text) for key, text in AGENT_PROMPTS.items()}


# Reference tables moved verbatim from ext_cr_dialogs.js (the old Help dialog).
# The SPA only renders these; it no longer owns the data.
REFERENCE = {
    "capabilities": CAPABILITIES,
    "providers": PROVIDER_NOTES,
    "shortcuts": HELP_SHORTCUTS,
    "terminal": TERMINAL_REFERENCE,
    "states": STATE_ROWS,
    "legend": LEGEND_ROWS,
}



def _digest(obj):
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def _indexes():
    topics = {t["id"]: t for t in TOPICS}
    guides = {g["id"]: g for g in GUIDES}
    steps = {}
    for g in GUIDES:
        for s in g["steps"]:
            steps["%s.%s" % (g["id"], s["id"])] = s
    return topics, guides, steps


_TOPICS, _GUIDES, _STEPS = _indexes()


def target_of(kind, ident):
    """Canonical item id: "topic:view:board", "guide:launch",
    "step:launch.login" or "hint:board"."""
    return "%s:%s" % (kind, ident)


def _raw_item(target):
    if not isinstance(target, str):
        return None, None
    kind, sep, ident = target.partition(":")
    if not sep or not ident:
        return None, None
    if kind == "topic":
        return kind, _TOPICS.get(ident)
    if kind == "guide":
        return kind, _GUIDES.get(ident)
    if kind == "step":
        return kind, _STEPS.get(ident)
    if kind == "hint":
        return (kind, {"id": ident, "text": HINTS[ident]}) if ident in HINTS else (kind, None)
    return None, None


def builtin_item(target):
    """A deep copy of the built-in item, or None for an unknown/stale target."""
    _kind, item = _raw_item(target)
    return copy.deepcopy(item) if item is not None else None


def _builtin_manifest(local=True):
    return {
        "topics": copy.deepcopy(TOPICS),
        "guides": copy.deepcopy(GUIDES),
        "actions": copy.deepcopy(ACTIONS),
        "hints": copy.deepcopy(HINTS),
        "reference": copy.deepcopy(REFERENCE),
        # Prompts render HOOK_PATH/SETTINGS_PATH, which name this machine's home
        # and checkout. A non-local viewer never gets them (Ask Claude is
        # local-only anyway); the step/action/check prose stays intact.
        "agents": {key: {"prompt": prompt if local else "", "cwd": "~"}
                   for key, prompt in RENDERED_PROMPTS.items()},
    }


def manifest(local=True):
    """The whole Setup and Help payload: built-in text only, plus a content version
    for the ETag. ``local`` false blanks the path-bearing agent prompts for a
    non-local caller."""
    merged = _builtin_manifest(local)
    merged["version"] = _digest({k: merged[k] for k in
                                 ("topics", "guides", "actions", "hints", "reference", "agents")})
    return merged
