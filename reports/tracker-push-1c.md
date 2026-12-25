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
