# Tracker improvements

## Header session search
Search from the header across providers and projects, with name matches first. The index combines cached hits with direct checks of changed or unindexed sessions. Short or non-ASCII terms and an unavailable index use a bounded scan; refine searches with too many candidates.

## Insights
Compare cross-session spend by model, tool calls, command failures, timing and an agent-day timeline over a chosen 1–90 day window. Build progress, skipped oversized records and unpriced usage are shown; copied history in resumed or forked sessions can be counted twice.

## Setup health and retention warning
The settings page shows local setup checks and an approximate, read-only transcript retention warning. Optional features not configured are neutral, unavailable information is unknown, and cleanup settings are never changed.

## Unread markers
Unseen completions are marked in lists and the board. Keeping a session open in a visible tab for two seconds marks it seen; Mark unread restores the marker. Existing sessions are seeded as seen on first use.

## Prompt library
Save reusable quick prompts in the settings page and expand them by name in a note or terminal compose card. Notes can also be session-specific, project-wide or global, with optional expiry; scoped reminders are not automatically delivered.

## Queued notes delivered to an idle session
Push a note to queue it without interrupting work. An eligible tracker terminal receives one note on a verified idle turn after a quiet period; pause holds delivery, and Send now bypasses pause for that note. Automatic typing is limited to printable ASCII fitting one prompt row; other notes remain queued for hook delivery or copying, and a note already being typed cannot be recalled.

## Desktop notifications
Enable browser notifications and sound in settings and grant browser permission to receive completion alerts while the tab is in the background. A separate optional local command can notify after a long turn while no dashboard is polling; it is configured and tested locally, supports session context, and applies only to the supported command-line session type. Do not put secrets in its arguments.

## Image gallery
The gallery collects images recorded in supported transcripts so they can be viewed together. Availability depends on what each provider recorded; sources without readable images do not acquire inferred ones.

## Session lineage
See recorded parent, fork and continuation links between sessions. Where a provider does not record these relationships, the view shows a single session rather than inventing links.

## Terminal find bar
Search the current terminal buffer from the toolbar or the usual find shortcut, then move through matches with the arrows or Enter. The grid renderer searches its available scrollback, up to 5,000 history rows.

## Terminal replay and sizing
A newly opened terminal view restores the current screen and recent history before live output. Views fit their panes; when several share a terminal, the most recently focused view controls its size and the others mirror it. Replay of wide and line-drawing characters can be imperfect until the application redraws.

## Permission prompts
A supported live permission prompt appears as an open decision and marks the session as waiting. The tool is named only when it can be identified unambiguously; the entry disappears when the prompt ends.

## External terminal setting
Launching or resuming in an external terminal is off by default. Enable it in terminal settings to expose the local external-launch control; read-only or remote visitors cannot use it.

## Live updates and update banner
Change signals prompt the page to refresh without carrying transcript content. Polling continues more slowly while connected and returns to its normal cadence when the stream is unavailable. A restart or changed page shows a recovery or update banner.

## Context sparkline and token mix
See recorded context history, input, cache reads and writes, output and cache efficiency where available. Agent peaks are relative to the largest agent, not percentages of a context limit; missing measurements remain unavailable.
