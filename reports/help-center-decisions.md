# Help center — user decisions (2026-12-24)

These answers settle the open choices in `help-center-plan.md`. Where they conflict with the plan, the answers here win.

1. **"Write from Help" means both.** Help can do the setup, and the user can edit the help text from the Help screen.
2. **Help content and rules live in Python on the server.** `help_content.py` is served by `GET /api/help`, and the server decides when a step is done. This is plan D3 as written.
3. **"Do it here" covers both kinds of write:**
   - (1) the `POST /api/config` writes: the editable keys and the OpenRouter key;
   - (2) the action buttons: service install, tunnel start, in-app update, wrapper create/recreate, and Claude login.
   Each action button runs inside the guide step through its existing route, with exactly the confirm dialog Config uses today, including that action's own warning and caution text. Read-only and tunnel visitors are refused, the same as in Config.
4. **The top-bar "Help" button is replaced by "Setup and Help".**
   - "Setup and Help" opens the full screen.
   - `?` opens the same screen on the topic for the view or Config section you're on.
   - The old Help dialog and the quick-peek idea are retired.
   - The view name and route stay `help` (`#help/...`), but the label everywhere is "Setup and Help".
5. **Help text edits are saved to an app-owned override file.** A gitignored `aitracker/help_overrides.json` is layered over the built-in text.
   - Each topic or step gets "Reset to built-in".
   - The built-in text in `help_content.py` stays the source of truth, and the drift tests still guard it.
   - Writes come only from a local caller, never a read-only or tunnel visitor.
   - This needs a conventions.md data note.
6. **"Ask Claude to set this up" ships early, in the same phase as "Do it here".**
   - It is offered on every guide step that has a fixed prompt, not only the three steps that need edits outside the app.
   - It runs on this machine only, through the existing `POST /api/term/pty mode=new` path.
7. **The classic UI gets no Help.** A `#help` link opened in classic switches to the Control Room.
8. **First-visit page hints are in this build.**
   - Each view gets a one-line hint on first visit, which can be dismissed.
   - The state is kept in the browser.
   - Setup and Help has a toggle to turn hints off and a "show hints again" button.
9. **Delivery:** all phases go on one worktree branch, with one adversarial review at the end, then the branch is pushed.
   - The full gate does NOT run after every phase. It runs once at each checkpoint, after every 2–3 similar phases, and again at the end.
   - Between checkpoints, run only the modules a phase touches.
10. **Service install, Tunnel start and Claude login gain a confirm, in Config and in Help.** The confirm names the effect. It lives in the shared block, so both surfaces get it.
11. **`?` while a Config dialog or the terminal overlay is open** opens Setup and Help on the matching topic in a named second tab, and the dialog or terminal stays where it is. On a normal view, `?` opens Setup and Help in place.
12. (2026-12-25) Help text is not editable in the app; decisions 1 (editing half) and 5 are withdrawn.
