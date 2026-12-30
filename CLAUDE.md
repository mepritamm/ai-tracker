# CLAUDE.md — bob

Agent context. Read before editing. Hard rules: [`.claude/rules/conventions.md`](.claude/rules/conventions.md).

## What this is
A **zero-dependency** local web dashboard showing what your AI coding sessions are doing — live, across tools (Claude Code, Auggie, …). It only **reads** the logs each tool writes to disk; nothing leaves the machine, except, once you save an OpenRouter key, reads of OpenRouter's (us.openrouter.ai) key-usage endpoint when you open Config → Usage and of its model listing for your key when you open Config → Models or the New session model picker, and, right after that listing, of OpenRouter's public model listing (openrouter.ai, sent without your key) for benchmark scores.

## Layout (production package; still stdlib-only)
```
bob/            the Python package
  cli.py server.py page.py registry.py store.py overview.py util.py config.py
  providers/base.py providers/claude.py providers/auggie.py
  web/index.html app.css app.js        the SPA as real files (inlined at serve time by page.py)
legacy alias    a sibling package that forwards old installs' Update and plists to Bob
tests/test_selfcheck.py                 the self-check, as stdlib unittest
scripts/bundle.py                       make bundle -> dist/bob.py (standalone single file)
pyproject.toml  Makefile  README.md
```
Run from a clone via `python -m bob`, or install with `uv` → the `bob` command.

## Commands
```bash
make serve            # macOS primary checkout: install/restart the background service on 8790 (or next free, then locked) and return; worktree/other: foreground server
make stop             # stops a foreground server only; the background service restarts (KeepAlive) — `make service-uninstall` to stop it
make check            # the gate: python -m unittest discover -s tests  → prints "selfcheck ok"
make bundle           # regenerate the standalone dist/bob.py
python -m bob --version | --help | --selfcheck
```

## Architecture (the seams)
- **Providers.** Each tool is a `Provider` (`available/list/parse/search`) in `bob/providers/`. Registry (`registry.py`): `PROVIDERS`, `all_sessions()`, `parse_any(sid)`, `search_all(q)`. Routes call the seam, never a source. Ids namespaced by prefix (`""`=Claude, `auggie:`). **Add a tool = one module in `providers/` + one line in `PROVIDERS` + a `SRC` label in `bob/web/app.js`** (+ an optional `agent_cli` descriptor / `running()` for Config → Agents).
- **Shared shapes** both providers emit: the session-list dict and the session-detail dict (`meta/todos/files/commands/narration/agents_bg/shells/overview/counts/…`). The SPA renders any source uniformly.
- **Overridable paths are late-bound via `config.NAME`** (so tests and callers see one source of truth). `store.py`/`providers/*` reference `config.FLAGS_FILE` etc., not a copied import.
- **App-owned state:** `flags.json`/`titles.json` via `store._load_json`/`_save_json` — read **live**. Both gitignored. Also `last_terms.json` (written by `term_vt.remember_terminals` via `store._update_json`), and `last_login.json` (written by `store.record_login`). Also `folder_rename.json` (0600, gitignored, deliberately not in `_STATE_FILES`, written by `bob/folder_rename.py`), which records the checkout-folder rename; the old checkout path is left as a compat symlink to `bobthebuilder`.
- **Sanctioned repo writes** (each is a rule-6 exception in `.claude/rules/conventions.md`; nothing else writes
  to a repo): `term_gate.recreate_worktree()` (`git worktree add`, and `prune` when the target is registered
  but missing, on a one-click confirm); `update.py` (`git fetch` + `git merge --ff-only` on Check for updates /
  Update and restart); `pending.py` (non-force `git worktree remove`, `git branch -d`, `git worktree prune`);
  `rename_sweep.py` (`git worktree repair` and `git remote set-url` after the checkout rename); and
  `folder_rename.py`, which renames the checkout folder itself to `bobthebuilder` and leaves the old path as a
  symlink.
- **Liveness:** one constant — `LIVE_WINDOW` (config, default 300s, live-editable; every server consumer reads `config.LIVE_WINDOW` at call time). The SPA's `LIVE` is served by the server — `page.build_page()` substitutes it into `web/app.js` on every page load — never a second literal.

## The rule that bites everyone
The page is assembled from `bob/web/*` **at server startup** (`page.build_page`). After editing `bob/**` you **must restart** (`make serve`). Only `flags.json`/`titles.json` are read live.

## Worktree discipline
**Always work in a separate git worktree — never edit the primary checkout in place.** Multiple sessions share this one checkout; an in-place edit interleaves with another session's WIP and forces a `git add -A` that sweeps their unfinished work. Every implementation follows this flow:
1. **Worktree first** (`EnterWorktree`), before any edit, branched from the freshest base: `git fetch personal`, base = `personal/main`. (No `origin` remote here, and no `develop`; if a `develop` ever exists, use it.)
2. Do all edits + `make check` **in the worktree**.
3. Before pushing, run the **`/branch-sync`** skill in the worktree (rebase a solo branch, merge a shared one) so it has the latest base; the gate must be green after the sync.
4. **Always push the branch to `personal`** as a feature branch, never to `main` — pushing is part of finishing, not an optional ask. No in-place edits on the primary checkout.

## Conventions
- **Stdlib only, no new dependencies.** No build step for running (the `web/` inline is at serve time; `make bundle` is optional packaging).
- Land a capability at the **shared seam** so every provider inherits it — never two forked implementations.
- Confirm a log's real shape (open an actual `~/.claude`/`~/.augment` file) **before** writing a parser.
- Non-trivial logic ships an assertion in `tests/`; `make check` stays green.
- **Edit the sources (`bob/`, `bob/web/`), never `dist/bob.py`** — it's generated. Re-read a region before editing (multiple sessions touch this repo).

## Skills (`.claude/skills/`)
`/bob-gap` (add a capability at the seam), `/fix-flags` (resolve a 🚩), `/bob-push` (direct push of the worktree branch to `personal/main` — single remote, no PR).
