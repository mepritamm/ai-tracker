# Adversarial review — "rename ai-tracker → Bob" plan

Reviewed against personal/main **7ba524e**. Plan: `~/.claude/plans/205a5345-90cc-493e-a65b-5b31ae57d530-drafts/plan-for-review.md`.
Verdict: the plan is directionally sound and unusually thorough on the *repo-side* rename, but it under-covers the
**on-disk contracts that live outside the repo** — the baked wrapper `KEYCMD`, the litellm fence markers, and the
drain-notes hook — and its central fallback (the `ai-tracker -> bob` compat symlink) only repairs **one** of the two
path levels the rename breaks. Findings below, then one consolidated fix list.

---

## Findings

### F1 — HIGH — Baked `@KEYCMD@` in every tracker-created wrapper breaks at the package-dir level; the compat symlink does not cover it
- **Defect:** `models.py:2392` bakes `KEYCMD_DEFAULT=@KEYCMD@` into each created wrapper, where `keycmd = gateway.or_key_cmd()` (`models.py:2398`) is `python -I -c "<prog>" <config.CONFIG_FILE>` evaluated at **creation time** — i.e. the *old* absolute path `…/AIengg/ai-tracker/aitracker/config.json`. The plan's only mitigation is "Upgrade `claude-mine` from Config → Models" (plan §4 step 8), which is (a) manual, (b) names **one** wrapper, and (c) relies on the human remembering. The plan's fallback "compat symlink `ai-tracker -> bob`" (§4 step 4) repairs only the **repo-dir** level; the baked path also names the **package dir** `aitracker/`, which becomes `bob/`, so `…/bob/aitracker/config.json` is still missing.
- **Failure scenario:** after the move, a user launches a session on any created wrapper (claude-mine *or* any other template-2/3 wrapper) from a plain shell (no `OR_KEY_CMD` in env). The wrapper runs `sh -c "${OR_KEY_CMD:-$KEYCMD_DEFAULT}"` (`models.py:2223`) → `python -I -c … /old/path/config.json` → `FileNotFoundError` → `key=""` → wrapper exits `"no OpenRouter key"` (`models.py:2224`). Every OpenRouter session on that wrapper is down until each wrapper is manually upgraded.
- **Fix direction:** enumerate **all** created wrappers from `mix.json` `created` (not just claude-mine) and re-bake them, OR leave a package-dir-level shim, OR have the migration rewrite the baked `KEYCMD` in place. Must NOT rely on the repo-dir symlink alone.
- **Way:** `models.py` `_upgrade_created` / `_record_created`; the migration step must loop `_created()` and regenerate each wrapper's bin (which re-runs `or_key_cmd()` with the new path).
- **Check:** after the move, `grep -l "aitracker/config.json" ~/.local/bin/claude-*` returns nothing, and a session launches on each created wrapper.

### F2 — HIGH — The `ai-tracker aliases` fence markers in users' `litellm.yaml` are omitted from the plan
- **Defect:** `FENCE_BEGIN`/`FENCE_END` (`models.py:2050-2051`) are a **stable on-disk contract** with every user's `litellm.yaml`. The plan's verification grep (`git grep -niE 'aitracker|ai-tracker|…'` must return 0 outside the allowlist, §5) forces renaming them, but the plan never names them and its allowlist does not include them.
- **Failure scenario:** after renaming the fence to `bob aliases`, `sync_aliases` no longer recognizes the old `ai-tracker aliases` block. The old block's ids are now "outside the fence" (already `model_name`s, so skipped), but the sync inserts a **new** fence block with the same ids → duplicate `model_name` entries → "duplicate model_name would load-balance two deployments" (`models.py:2086`).
- **Fix direction:** keep the fence markers verbatim (`# >>> ai-tracker aliases …`) and add them to the grep allowlist, OR if renaming, add a migration that recognizes the old fence and rewrites it in place. Must NOT silently rename.
- **Way:** `models.py` `FENCE_BEGIN`/`FENCE_END` + `sync_aliases`.
- **Check:** a `litellm.yaml` carrying the old fence, after one sync, has exactly one fence block and no duplicate `model_name`s.

### F3 — HIGH — drain-notes hook's hard-coded `aitracker/port`, `aitracker/token`, `aitracker/drain.log` and its `TRACKER_AUTH` read are omitted from the risk inventory
- **Defect:** `hooks/drain-notes.py` is a **standalone script** (not a package read). `_published()` reads `os.path.join(HERE, "aitracker", name)` (`drain-notes.py:60-64`) where `HERE = dirname(dirname(__file__))` = repo root; `_note()` writes `HERE/aitracker/drain.log` (`:73`). After the move `HERE` = `…/bob`, so it reads `…/bob/aitracker/port` — broken at the package-dir level, which the compat symlink does not fix. The plan's §6 risk list names config.json, OR_KEY_CMD, gateway-settings, mix.json, gitdirs, cwd, index.db, resolve.py — but **not** the hook. The hook also reads `TRACKER_AUTH` directly (`:33,:91,:111`), which the plan's `config.env()` fallback does not govern (it's not a package read).
- **Failure scenario:** after the move, the hook can't find `port`/`token` → falls back to port 8790 with no token → if the server requires auth, note delivery "silently delivers nothing" — the exact failure the hook's own docstring warns about (`drain-notes.py:24-27`).
- **Fix direction:** rewrite the hook's `"aitracker"` literals to `"bob"` (or read via a shared constant), and decide the hook's auth var name to stay consistent with the package's `BOB_AUTH`/`TRACKER_AUTH` fallback. Must NOT leave the hook reading a stale path.
- **Way:** `hooks/drain-notes.py` `_published`/`_note`/`cred`.
- **Check:** after the move, a queued note is delivered to an idle session (hook finds port/token and authenticates).

### F4 — MEDIUM — The backup tar holds `config.json` (OpenRouter key) and `gateway-settings/` master.key copies; location and deletion are unspecified
- **Defect:** §4 step 3 "a tar of the package-dir state, chmod 600, kept outside the repo". `chmod 600` does not stop Time Machine / iCloud / other backup from capturing the file, and "outside the repo" is unspecified. The tar contains the OpenRouter key and the per-wrapper master.key copies.
- **Failure scenario:** the 600 tar lands in `~/Documents` or `~/` and is swept into a cloud/Time-Machine backup, leaving the key at rest indefinitely after the migration is long done.
- **Fix direction:** store the tar in a non-synced, 0700 location (e.g. `~/.local/state/`), and **delete it** after a verified successful migration. Must NOT leave a key-bearing archive behind.
- **Way:** §4 step 3.
- **Check:** after migration, the tar is gone (or in a 0700 dir), and `git check-ignore` confirms it was never inside the repo.

### F5 — MEDIUM — GitHub rename leaves `mepritamm/ai-tracker` squat-able; sibling clones' remotes are not updated
- **Defect:** §4 step 5 updates only the primary checkout's `personal` remote. The 2 sibling worktrees (`ai-tracker-opencode`, `ai-tracker-tests`) are **separate clones** with their own `.git/config` and `personal` remote; the plan says "rename the siblings to bob-* first *if you want that*" — "if you want" is not a step. After the rename, the old name is re-registerable, and any clone/script still using the old URL pulls from a squatter's repo.
- **Failure scenario:** a sibling clone (or another machine) runs `git fetch personal` against `mepritamm/ai-tracker` after the name is squatted → it fetches an attacker's refs.
- **Fix direction:** enumerate every clone (siblings, other machines) and update their `personal` remote URL, or keep the old name as a permanent read-only redirect. Must NOT leave any clone pointing at the old name.
- **Way:** §4 step 5.
- **Check:** `git -C <each sibling> remote get-url personal` returns the `bob` URL.

### F6 — MEDIUM — `~/.claude.json` (3) and `~/.claude/settings.json` (3) are rewritten without naming the references or validating the JSON
- **Defect:** §4 step 7 "rewrite the old repo paths in ~/.claude.json (3) and ~/.claude/settings.json (3, the drain-notes hook)". `~/.claude.json` is Claude Code's own config (project trust, MCP servers). The plan does not say what the 3 references are, nor add a parse check.
- **Failure scenario:** a wrong rewrite (e.g. a project-trust or MCP path) corrupts `~/.claude.json`, and Claude Code fails to start or loses trust/MCP config globally.
- **Fix direction:** identify the 3 references first, rewrite only those, and validate the JSON parses after. Must NOT blind-rewrite.
- **Way:** §4 step 7.
- **Check:** `python3 -c "import json;json.load(open('~/.claude.json'))"` succeeds after, and `claude` still starts.

### F7 — LOW — `make tunnel` guard and the package's auth fallback disagree
- **Defect:** §1 renames the Makefile's `TRACKER_AUTH` to `BOB_AUTH`, but the package's `config.env("AUTH")` falls back to `TRACKER_AUTH`. `make tunnel`'s `test -n "$$BOB_AUTH"` (`Makefile:23`) then rejects a user who only has legacy `TRACKER_AUTH` set, even though the package accepts it.
- **Fix direction:** the Makefile's tunnel guard must use the same fallback (accept `BOB_AUTH` or `TRACKER_AUTH`), or the plan must state the Makefile is a hard break. Must NOT silently diverge.
- **Way:** `Makefile` `tunnel` target.
- **Check:** `TRACKER_AUTH=x make tunnel` still works, or the break is documented.

### F8 — LOW — `config.env()` fallback keeps `TRACKER_AUTH` a live credential channel indefinitely
- **Defect:** the fallback (Decision 3) means the legacy `TRACKER_AUTH` env var remains a valid auth path. A stale `export TRACKER_AUTH=…` in a shell profile or plist continues to grant access to the renamed app.
- **Fix direction:** time-box the fallback (remove after one release) and have the migration actively unset/remove `TRACKER_AUTH` from any profile/plist. Must NOT leave the legacy credential name live forever.
- **Way:** `config.env()` + the migration.
- **Check:** after migration, `TRACKER_AUTH` is no longer set in the environment or any plist.

### F9 — LOW — `.ai-tracker.bak` names are omitted
- **Defect:** `models.py` writes `.ai-tracker.bak` one-time backups (`:656,:2129,:2505`) and skips them in the wrapper scan (`e.name.endswith(".ai-tracker.bak")`, `:656`). The plan's grep forces a rename to `.bob.bak`, which breaks the "one-time backup" guard (a user with an existing `.ai-tracker.bak` gets a second `.bob.bak`) and the scan-skip (old `.ai-tracker.bak` files are no longer skipped).
- **Fix direction:** keep `.ai-tracker.bak` verbatim (add to allowlist) or add a migration recognizing both. Must NOT silently rename.
- **Way:** `models.py` bak names + the scan skip.
- **Check:** a yaml with an existing `.ai-tracker.bak` does not get a second backup on the next sync.

### F10 — LOW — `--migrate-state` scope for the `gateway-settings/` directory is unspecified
- **Defect:** §1 says "moves each file from `<repo>/aitracker/`", but `gateway-settings/` is a **directory** of 0600 files holding master.key copies. If the migration only handles top-level files, the master.key copies are left stale or moved with a copy that drops 0600.
- **Fix direction:** state explicitly that `gateway-settings/` is either moved recursively preserving 0600, or left to regenerate (and the old dir removed). Must NOT copy in a way that drops 0600.
- **Way:** `--migrate-state` + `config.GATEWAY_SETTINGS_DIR`.
- **Check:** after migration, `bob/gateway-settings/*.json` are 0600 and carry the master.key header, and no `aitracker/gateway-settings/` remains.

### Note (not a finding) — plan overstates the `mix.json` risk
§1 claims "the mix.json `created` entry still name it [the gateway-settings path]". It does not: `_created()` entries hold the wrapper `path` (`~/.local/bin/<name>`), `config_dir` (`~/.config/<name>`) and `port` — all outside the repo and stable. Only `config.MIX_FILE` itself moves (handled by `--migrate-state`). The respawnFlags half of the claim is correct. This overstatement risks adding unnecessary migration complexity; drop it.

---

## Consolidated clean fix list (fold into the plan)

1. **F1** — Replace the single "Upgrade claude-mine" step with: enumerate every created wrapper from `mix.json` `created` and re-bake each (regenerating `@KEYCMD@` with the new `config.CONFIG_FILE`), or leave a package-dir-level shim so the old baked path still resolves. Do not rely on the repo-dir symlink alone.
2. **F2** — Keep the `# >>> ai-tracker aliases` / `# <<< ai-tracker aliases <<<` fence markers verbatim and add them to the §5 grep allowlist (or add an in-place fence migration).
3. **F3** — Add `hooks/drain-notes.py` to the rename scope explicitly: rewrite its `"aitracker"` literals (`port`/`token`/`drain.log`) and decide its `TRACKER_AUTH` read to match the package fallback; add it to the §6 risk list.
4. **F4** — Store the backup tar in a 0700, non-synced location and delete it after a verified migration.
5. **F5** — Update the `personal` remote URL in the sibling clones (and any other machine), not just the primary checkout; drop the "if you want that" hedge.
6. **F6** — Name the 3 `~/.claude.json` references before rewriting, and validate the JSON parses after.
7. **F7** — Make the `make tunnel` guard accept `BOB_AUTH` or `TRACKER_AUTH` (or document the hard break).
8. **F8** — Time-box the `TRACKER_AUTH` fallback and have the migration unset the legacy var.
9. **F9** — Keep `.ai-tracker.bak` verbatim (allowlist) or migrate both names.
10. **F10** — Specify `gateway-settings/` migration (recursive, 0600-preserving) or regeneration.
11. Drop the incorrect "mix.json `created` names the gateway-settings path" claim.

---

## Reconciliation (main thread, 2026-12-28)

- F1 confirmed. The migration loops over every `mix.json` `created` wrapper and regenerates its file with `_upgrade_created`, which writes the new `@KEYCMD@`. A grep check confirms none still names `aitracker/config.json`.
- F2 confirmed. Keep the `ai-tracker aliases` fence markers verbatim and allowlist them. No fence migration.
- F3 confirmed. `hooks/drain-notes.py` literals become `bob`, falling back to `aitracker/` when `bob/` is missing. It reads `BOB_AUTH`, then `TRACKER_AUTH`.
- F4 confirmed. The tar goes in `~/.local/state/bob-migrate/` (0700) and is deleted after a verified start.
- F5 overstated. Only this account can create `mepritamm/ai-tracker`, so nobody else can squat it. Accept updating the `personal` URL in the sibling clones, and never recreate the old name.
- F6 confirmed. Name the references first, rewrite only those, then `json.load` both files to check they parse.
- F7 confirmed, smallest fix: `test -n "$${BOB_AUTH:-$$TRACKER_AUTH}"`.
- F8 overengineered. Don't edit shell profiles, and the plist never carries auth anyway. Keep the fallback and add a one-line note in the README/CHANGELOG that `TRACKER_*` is deprecated.
- F9 confirmed. Keep `.ai-tracker.bak` verbatim and allowlist it.
- F10 confirmed. Move `gateway-settings/` recursively with modes kept (`os.replace` of the directory, no copying). Old background jobs' respawnFlags still name the old path, so leave `aitracker/gateway-settings` as a symlink to the new directory.
- Note confirmed. Drop the claim about the `mix.json` `created` path.
