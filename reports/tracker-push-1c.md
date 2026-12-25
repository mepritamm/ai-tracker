# tracker-push: Setup and Help in step (not applied)

This session is isolated in the worktree, so the edit to the shared-checkout
`/Users/pritammondal/.claude/skills/tracker-push/SKILL.md` was refused. Apply the following text there.

## Frontmatter description — append this sentence

```text
Preflight also runs the Setup and Help gate for user-facing changes.
```

## Preflight — insert immediately after step 1b, before step 2

```markdown
1c. **Setup and Help in step (when the push changes user-facing behavior).**
   - **Trigger:** `git diff --name-only personal/main...HEAD -- aitracker README.md` lists a non-test
     `aitracker/**` path, or the README feature list changed. A tests-only change does not trigger it.
     ```bash
     git diff --name-only personal/main...HEAD -- aitracker README.md
     ```
   - **Check:** the change updates `aitracker/help_content.py`, or the session states why the change has
     no user-facing effect.
   - **Run** one per process:
     ```bash
     for t in tests.test_help_content tests.test_help_state tests.test_help_screen_exec \
              tests.test_help_blocks_exec; do
       python -m unittest "$t" || exit 1
     done
     ```
   - **Push blocker:** help text must stay built-in only. It must not be made editable — no editor,
     override file, or route.

   Any failure blocks the push exactly like step 1.
```

## Rules — add this bullet

```markdown
- **Setup and Help stays in step.** Any push that changes user-facing behavior updates
  `aitracker/help_content.py` (and `help_state.py` when setup state changes) and passes the help drift
  tests; help text is built-in only — never editable, with no override file or route.
```

## Layout check — insert after step 1c (also not applied)

The shared-checkout edit was refused for the whole file, so this step was not applied either. Add it
immediately after the step 1c block above:

~~~markdown
1d. **Layout check (same trigger as 1c — a push blocker).** The two layout rules in `/tracker-gap`'s UI
   contract must hold:
   - every page/view/panel/dialog scrolls to its last item (long content in a bounded region, side
     columns scrolling independently or sticky) at desktop and the ≤900px/≤600px breakpoints;
   - long code/commands/config never sit loose — they go in a labelled collapsed disclosure with a
     contained scrolling code box, a Copy control clear of the code, and any follow-up as its own step.
   Run one per process:
   ```bash
   for t in tests.test_help_screen_exec tests.test_models_ui tests.test_help_blocks_exec; do
     python3 -m unittest "$t" || exit 1
   done
   ```
   `test_help_screen_exec` covers the help screen's bounded, independently scrolling columns,
   `test_models_ui` the Config scroll and the shared background block, `test_help_blocks_exec` the
   contained code block with Copy clear of the code. Any failure blocks the push exactly like step 1.
~~~
