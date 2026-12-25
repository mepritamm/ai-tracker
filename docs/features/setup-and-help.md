# Setup and Help

Control Room has a **Setup and Help** screen in place of the old Help button and dialog. It holds the setup guides, the keyboard and capability references, and the page hints. Open it from the top-bar **Setup and Help** entry, with **`?`**, or from a **`#help`** link.

- `?` opens the topic for the view or Config section you are on. With a Config dialog or the terminal overlay open, it opens that topic in a named second tab and leaves the dialog or terminal alone.
- `#help` and `#help/<topic>` are linkable. Opening one in the classic UI switches to Control Room, which is the only UI that has Setup and Help.
- Guide steps tick themselves off from live state: the server decides whether a step is done from what it already reads, so a step completes when the thing is actually set up.
- **Do it here** changes the setting a step describes, with the same compare-and-set protection as Config and an Undo. Steps can also mount Config's own action blocks — service install, tunnel start, update, wrapper create/recreate and Claude login — with the same confirm and warning text. Service install, tunnel start and Claude login now confirm in Config too.
- **Ask Claude to set this up** appears on every step with a fixed prompt and opens a real Claude session in a tracker terminal on this machine.
- **Go do it** opens the exact Config section in one reused tab; **Show me** rings the control without running it.
- The top-bar ⌘K/Ctrl+K search also searches help. `? help` limits it to help, `> settings` to settings and actions.
- Each view shows a one-line hint on first visit. Dismiss it, turn hints off, or show them again from Setup and Help.
- Local users can edit a topic, guide, step or hint, compare it with the built-in text, and reset it to built-in. Edits are saved in an app-owned, gitignored override file and layered over the built-in text; the built-in text stays the source of truth.

## Settings

- **First-visit hints** — on/off, plus **Show hints again**. Stored in the browser.
- **Help text edits** — local callers only. Each edit records when it was made and which built-in text it replaced; **Reset to built-in** removes it.

## Limits

- Control Room only. The classic UI has no Help surface.
- Writes, action buttons and **Ask Claude** are local-only: read-only, proxied and tunnel visitors see the prose but not the controls.
- Hints are browser-local, not synced across browsers or machines.
- Editing changes the app's own override file, never the built-in content; a reset restores the built-in wording.
- Setup and Help adds no outbound network calls.