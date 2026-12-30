# Bob visible-name — screenshot inspection

Throwaway server on port **8813** (`python3 -m bob`, cwd = this worktree), PID 70473. Process killed and confirmed gone; browser-core session `s14` (`http://127.0.0.1:8813/`) closed.

## Screenshot location

All shots landed in the browser-core capture dir:

`~/Library/Application Support/<orchestration app>/data/capture/2026-12-25T14-05-53-579Z/`

(taken 2026-12-30 14:42–14:47). 13 PNGs, not 6 — light/dark pairs plus retakes.

## Shots

| # | Path (same dir; only filename below) | Palette | Surface |
|---|---|---|---|
| 29 | `29.png` | light | Board, 0 sessions (empty state) |
| 39 | `39.png` | light | Board, 25 sessions |
| 38 | `38.png` | light | Help → "Stay current" guide |
| 30 | `30.png` | dark | Board, sessions |
| 32 | `32.png` | dark | Board, sessions |
| 35 | `35.png` | dark | Board, sessions (+ desktop-alert toast) |
| 40 | `40.png` | dark | Board, 0 sessions (Setup status banner) |
| 31 | `31.png` | dark | Config → Interface |
| 34 | `34.png` | dark | Config → Interface (Setup checklist behind) |
| 36 | `36.png` | dark | Config → Server |
| 33 | `33.png` | dark | Help Center landing |
| 37 | `37.png` | dark | Help → "Stay current" guide |
| 41 | `41.png` | dark | Help → "Stay current" guide (retake of 37) |

## Findings

1. **Branding — clean.** No "tracker" / "ai-tracker" in the app chrome. Header, Config, Setup checklist and Help all say **Bob** ("Learn Bob by setting it up", "Update Bob and the agent CLIs", "Bob is up to date"). The only `ai-tracker` text is the checkout path / project label on session rows and cards (`…/AIengg/ai-tracker`), which is the folder name, not UI copy.
2. **Board empty state is blank** — light (29) and dark (40) both show a large dashed rounded rectangle with **no text and no call to action**. Reads as a broken render rather than an empty state.
3. **Unstyled native controls in Config → Server, "Quick prompts" (36).** The `name` input, the `Prompt text` textarea (default white fill on the dark modal) and the `Save prompt` button are the browser's default `<input>/<textarea>/<button>` — square corners, grey button, Arial placeholder. Every other control in Config is a styled pill / monospace field (e.g. the `Test` button beside them).
4. **Stray horizontal scroll strip** under the top tab row (Board/Sessions/Terminals/Insights/Plans) on Board and Help pages — a thin scrollbar with arrows spanning the header in every shot. Looks like an unintended inner scroll area.
5. **Help rail breadcrumb reads `? help · > settings`** (33, 37, 38, 41) — the `?` and `>` glyphs appear as literal text; likely a breadcrumb/seperator rendering glitch.

No other layout breakage: session cards, stat row, Setup banner, Config panes and Help guides all render correctly in both palettes.
