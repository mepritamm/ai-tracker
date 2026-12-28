# Bob rename — landing + post-push runbook

Step 0 lands `chore/bob-rename` on `personal/main`; steps 1–15 are the out-of-repo migration
(service, directory, GitHub, Claude config/memory, global skill links). Do them in order, with
the service stopped. None of the out-of-repo steps is done by the in-repo change.

Paths used below:

- primary/old checkout: `/Users/pritammondal/Documents/Projects/AIengg/ai-tracker`
- new checkout: `/Users/pritammondal/Documents/Projects/AIengg/bob`
- linked worktrees (NOT clones — they share the main repo's `.git` and config; their directory
  names are kept): `/Users/pritammondal/Documents/Projects/AIengg/ai-tracker-opencode`,
  `/Users/pritammondal/Documents/Projects/AIengg/ai-tracker-tests`
- the landed branch's worktree, after step 4:
  `/Users/pritammondal/Documents/Projects/AIengg/bob/.claude/worktrees/bob-rename`

Preconditions:

- Run from Terminal.app/iTerm, **not** a tracker dashboard terminal: step 1 stops the 8790
  server that owns every dashboard PTY, so a runbook driven from a tracker terminal kills itself.
- Quit every Claude session first (`pgrep -x claude` must print nothing); steps 1, 9 and 11
  refuse while it runs. A live `claude` can write its in-memory `~/.claude.json` back over step 11.
- Between step 0 and step 1, do **not** press Config → Update in the dashboard: the old service
  would fast-forward the primary to code that has no `aitracker` package.

## 0. Land the branch — `/tracker-push` from the primary checkout

From `/Users/pritammondal/Documents/Projects/AIengg/ai-tracker` (the primary checkout), run
`/tracker-push` and let it push `chore/bob-rename` to `personal/main`. Do not land from the
worktree and do not use `bob-push`: `/bob-push` has no global link until step 10, and the landing
push is `/tracker-push` by decision.

Wait until it has landed, then confirm:

```bash
git -C /Users/pritammondal/Documents/Projects/AIengg/ai-tracker fetch personal
git -C /Users/pritammondal/Documents/Projects/AIengg/ai-tracker log --oneline -1 personal/main
```

For other clones/machines, the upgrade path is the README's new **“Upgrading from ai-tracker”**
section: stop the service, `python3 -m bob --migrate-state`, `make service-reinstall`; it names
`TRACKER_*` as deprecated (no "one release" limit).

## 1. Quiesce

Stop the LaunchAgents (old labels), any shell server/tunnel, the test server on 8899, and
close tracker terminals and Claude sessions on this checkout and its worktrees.

```bash
pgrep -x claude >/dev/null && { echo "quit every claude session first"; exit 1; }
launchctl bootout gui/$(id -u)/com.aitracker.server 2>/dev/null || true
launchctl bootout gui/$(id -u)/com.aitracker.pending 2>/dev/null || true
for p in 8790 8899; do
  for pid in $(lsof -nP -iTCP:$p -sTCP:LISTEN -t 2>/dev/null); do
    cmd=$(ps -o command= -p "$pid" 2>/dev/null)
    case "$cmd" in
      *aitracker*|*"/AIengg/bob"*|*"/AIengg/ai-tracker"*)
        kill "$pid" ;;
      *)
        echo "refusing to kill pid $pid on port $p: ${cmd:-unknown}"; exit 1 ;;
    esac
  done
done
for pid in $(pgrep -f "cloudflared tunnel --url http://(localhost|127\.0\.0\.1):" 2>/dev/null); do
  cmd=$(ps -o command= -p "$pid" 2>/dev/null)
  case "$cmd" in
    *cloudflared*tunnel*) kill "$pid" ;;
    *) echo "refusing to kill pid $pid: ${cmd:-unknown}"; exit 1 ;;
  esac
done
```

Both kills discover by port/pattern like the Makefile's, then verify the process identity with
`ps` and refuse anything that is not the tracker server or `cloudflared`, so unrelated listeners
and tunnels survive. Check before continuing (both must print nothing):

```bash
lsof -nP -iTCP:8790 -sTCP:LISTEN
pgrep -x claude
```

## 2. Back up the state (0700 dir, 0600 tar, deleted in step 15)

The tar holds `config.json` (the OpenRouter key) and `gateway-settings/` (master.key copies),
so it lives in a non-synced 0700 directory and is removed after a verified start.

```bash
test -d /Users/pritammondal/Documents/Projects/AIengg/ai-tracker/aitracker || { echo "state dir missing"; exit 1; }
test ! -e ~/.local/state/bob-migrate/state.tar || { echo "backup already exists"; exit 1; }
( umask 077
  mkdir -p ~/.local/state/bob-migrate
  chmod 700 ~/.local/state/bob-migrate
  tar -C /Users/pritammondal/Documents/Projects/AIengg/ai-tracker -cf ~/.local/state/bob-migrate/state.tar aitracker
  chmod 600 ~/.local/state/bob-migrate/state.tar
)
stat -f '%Sp %N' ~/.local/state/bob-migrate ~/.local/state/bob-migrate/state.tar
```

Expected: `drwx------` for the directory and `-rw-------` for the tar.

## 3. GitHub rename and the repo's remote

Borrow the owner's token for the one command; do **not** `gh auth switch` (the active account is
the EMU `pmondal_a360`, which 403s on `mepritamm/*`). Never recreate the old name.

```bash
GH_TOKEN=$(gh auth token --user mepritamm) gh repo rename bob -R mepritamm/ai-tracker --yes
git -C /Users/pritammondal/Documents/Projects/AIengg/ai-tracker remote set-url personal git@github-personal:mepritamm/bob.git
git -C /Users/pritammondal/Documents/Projects/AIengg/ai-tracker fetch personal
GH_TOKEN=$(gh auth token --user mepritamm) gh repo view mepritamm/bob --json name -q .name   # bob
```

The two sibling worktrees share this repo's config, so their `personal` remote is already
repointed; step 5 checks it.

## 4. Move the directory and leave the permanent compat symlink

```bash
test ! -e /Users/pritammondal/Documents/Projects/AIengg/bob || { echo "target exists"; exit 1; }
mv /Users/pritammondal/Documents/Projects/AIengg/ai-tracker /Users/pritammondal/Documents/Projects/AIengg/bob
test ! -e /Users/pritammondal/Documents/Projects/AIengg/ai-tracker && test ! -L /Users/pritammondal/Documents/Projects/AIengg/ai-tracker || { echo "old path still exists"; exit 1; }
ln -s bob /Users/pritammondal/Documents/Projects/AIengg/ai-tracker
```

The symlink is **permanent** — never remove it outside the rollback. Old transcripts, background
job `respawnFlags`, the legacy `aitracker/gateway-settings` path, and any session started at the
old cwd all resolve through it.

## 5. Repair every worktree's gitdir (mapped paths)

Back up the worktree registrations, then rewrite every gitdir with paths mapped to the new
checkout. `--relative-paths` makes the links path-independent.

```bash
test ! -e ~/.local/state/bob-migrate/git-worktrees.tar || { echo "backup already exists"; exit 1; }
tar -C /Users/pritammondal/Documents/Projects/AIengg/bob/.git -cf ~/.local/state/bob-migrate/git-worktrees.tar worktrees
git -C /Users/pritammondal/Documents/Projects/AIengg/bob worktree list --porcelain \
  | awk '/^worktree /{print substr($0,10)}' \
  | sed 's|^/Users/pritammondal/Documents/Projects/AIengg/ai-tracker/|/Users/pritammondal/Documents/Projects/AIengg/bob/|' \
  | xargs git -C /Users/pritammondal/Documents/Projects/AIengg/bob worktree repair --relative-paths
```

Do **not** hand-`mv` the two sibling worktrees: they are linked worktrees, and moving one behind
git's back leaves its `gitdir` naming a dead path (the pending worker's sanctioned
`git worktree prune` would then drop the registration). If a sibling ever must move, use
`git -C /Users/pritammondal/Documents/Projects/AIengg/bob worktree move <old> <new>` after this
step. Their `personal` remote is shared config, so no per-dir `set-url` is needed.

Verify (72 = primary + 2 siblings + 69 under `.claude/worktrees`):

```bash
git -C /Users/pritammondal/Documents/Projects/AIengg/bob worktree list --porcelain | grep -c '^worktree '   # 72
git -C /Users/pritammondal/Documents/Projects/AIengg/bob worktree list --porcelain | grep -c prunable        # 0
grep -l '/AIengg/ai-tracker/' /Users/pritammondal/Documents/Projects/AIengg/bob/.git/worktrees/*/gitdir 2>/dev/null || echo "no old gitdir paths"
for d in /Users/pritammondal/Documents/Projects/AIengg/ai-tracker-opencode /Users/pritammondal/Documents/Projects/AIengg/ai-tracker-tests; do
  git -C "$d" status -sb >/dev/null && echo "$d ok"
  git -C "$d" remote get-url personal
done
```

## 6. Pull the rename into the primary checkout

```bash
test "$(git -C /Users/pritammondal/Documents/Projects/AIengg/bob rev-parse --abbrev-ref HEAD)" = main || { echo "not on main"; exit 1; }
git -C /Users/pritammondal/Documents/Projects/AIengg/bob pull --ff-only personal main
```

## 7. Migrate state from the NEW path

```bash
cd /Users/pritammondal/Documents/Projects/AIengg/bob || exit 1
python3 -m bob --migrate-state
```

Running from the new path is what makes the migration stick: `_HERE` is now
`…/AIengg/bob/bob`, so `--migrate-state` moves each state file from `aitracker/` into `bob/`
(never overwriting an existing destination, never following a symlink, modes preserved —
`config.json` stays 0600), moves `gateway-settings/` with `os.replace` and leaves
`aitracker/gateway-settings` as a symlink to the new directory, and re-bakes **every** `mix.json`
`created` wrapper via `models._upgrade_created()` so its `@KEYCMD@` names
`…/AIengg/bob/bob/config.json`. Migrating before the move would bake the old directory name into
all of it, and the compat symlink could never go away.

## 8. Verify the migration (greps)

```bash
ls -l /Users/pritammondal/Documents/Projects/AIengg/bob/bob/config.json
readlink /Users/pritammondal/Documents/Projects/AIengg/bob/aitracker/gateway-settings
test -d /Users/pritammondal/Documents/Projects/AIengg/bob/aitracker/gateway-settings && echo "gateway-settings resolves"
grep -q '/AIengg/bob/bob/config.json' ~/.local/bin/claude-mine && echo "KEYCMD on new path" || echo "STALE KEYCMD"
grep -l '/AIengg/ai-tracker/' ~/.local/bin/claude-* 2>/dev/null || echo "no old path baked into wrappers"
test ! -e /Users/pritammondal/Documents/Projects/AIengg/bob/bob/bob/config.json && echo "no doubled bob path"
```

## 9. Claude memory: move only `memory/`

The project key changes with the directory name. Move the memory directory (30 files) and
rewrite the ones that name the old repo/skills. Leave the transcripts and the worktree project
keys where they are. The `tracker-gap` memory file is renamed together with its MEMORY.md index
link, and the auth-unset advice keeps **both** names: `config.env()` still reads a set
`TRACKER_AUTH`, so a BOB_AUTH-only unset would bring the blanket-401 gate failures back.

```bash
old=~/.claude/projects/-Users-pritammondal-Documents-Projects-AIengg-ai-tracker
new=~/.claude/projects/-Users-pritammondal-Documents-Projects-AIengg-bob
test ! -e "$new/memory" || { echo "target memory exists"; exit 1; }
mkdir -p "$new"
mv "$old/memory" "$new/memory"
test -f "$new/memory/tracker-gap-for-capability-gaps.md" || { echo "memory file missing"; exit 1; }
mv "$new/memory/tracker-gap-for-capability-gaps.md" "$new/memory/bob-gap-for-capability-gaps.md"
test ! -e ~/.local/state/bob-migrate/memory.pre-sed || { echo "backup already exists"; exit 1; }
cp -R -p "$new/memory" ~/.local/state/bob-migrate/memory.pre-sed
for f in "$new"/memory/*.md; do
  grep -qE 'ai-tracker|aitracker|tracker-' "$f" || continue
  sed -i '' \
    -e 's/unset TRACKER_AUTH/unset BOB_AUTH TRACKER_AUTH/g' \
    -e 's/env -u TRACKER_AUTH/env -u BOB_AUTH -u TRACKER_AUTH/g' \
    -e 's/TRACKER_AUTH/__KEEP_TRACKER_AUTH__/g' \
    -e 's/ai-tracker/bob/g' \
    -e 's/aitracker/bob/g' \
    -e 's/tracker-push/bob-push/g' \
    -e 's/tracker-gap/bob-gap/g' \
    -e 's/tracker-add-contributor/bob-add-contributor/g' \
    -e 's/TRACKER_/BOB_/g' \
    -e 's/__KEEP_TRACKER_AUTH__/TRACKER_AUTH/g' \
    "$f"
done
test ! -e "$old/memory" || { echo "old memory path still exists"; exit 1; }
ln -s "$new/memory" "$old/memory"
```

The `old/memory` symlink keeps sessions started at the compat path (old transcripts' cwd) on the
same memory. Verify:

```bash
grep -o '\]([^)]*\.md)' "$new/memory/MEMORY.md" | sed 's/^](//; s/)$//' \
  | while read -r f; do test -f "$new/memory/$f" || echo "broken index link: $f"; done
grep -h 'unset BOB_AUTH' "$new"/memory/*.md | grep -vc TRACKER_AUTH   # 0
readlink "$old/memory"                                                 # the new memory dir
```

## 10. Global skill links and rule references

```bash
bk() { test ! -e "$2" || { echo "backup exists: $2"; exit 1; }; cp -p "$1" "$2"; }
bk ~/.claude/CLAUDE.md ~/.local/state/bob-migrate/CLAUDE.md.bak
bk ~/.claude/rules/02-orchestrator.md ~/.local/state/bob-migrate/02-orchestrator.md.bak
bk ~/.claude/skills/push/SKILL.md ~/.local/state/bob-migrate/push-SKILL.md.bak
bk ~/.claude/skills/cleanup/SKILL.md ~/.local/state/bob-migrate/cleanup-SKILL.md.bak
for s in tracker-gap tracker-push; do
  if [ -L "$HOME/.claude/skills/$s" ]; then rm -f "$HOME/.claude/skills/$s"
  elif [ -e "$HOME/.claude/skills/$s" ]; then echo "$s exists and is not a symlink"; exit 1
  fi
done
test -d /Users/pritammondal/Documents/Projects/AIengg/bob/.claude/skills/bob-gap || { echo "bob-gap missing from the landed tree"; exit 1; }
link_skill() {
  src=$1; dst=$2
  if [ -L "$dst" ]; then
    [ "$(readlink "$dst")" = "$src" ] && { echo "$dst already correct"; return 0; }
    echo "$dst is a symlink to $(readlink "$dst"), not $src"; exit 1
  elif [ -e "$dst" ]; then
    echo "$dst exists and is not a symlink"; exit 1
  fi
  ln -s "$src" "$dst"
}
link_skill /Users/pritammondal/Documents/Projects/AIengg/bob/.claude/skills/bob-gap ~/.claude/skills/bob-gap
link_skill /Users/pritammondal/Documents/Projects/AIengg/bob/.claude/skills/bob-push ~/.claude/skills/bob-push
sed -i '' -e 's/tracker-gap/bob-gap/g' -e 's/tracker-push/bob-push/g' -e 's/ai-tracker/bob/g' ~/.claude/CLAUDE.md
sed -i '' -e 's/tracker-push/bob-push/g' ~/.claude/rules/02-orchestrator.md
sed -i '' -e 's/tracker-push/bob-push/g' ~/.claude/skills/push/SKILL.md
sed -i '' -e 's/pkill -f aitracker/pkill -f bob or -f aitracker/' -e 's/ai-tracker dashboards/Bob dashboards/' ~/.claude/skills/cleanup/SKILL.md
```

`~/.claude/skills/tracker-add-contributor` has no global link; nothing to do there. The
`bob-push` link dangles until step 12 copies the local-only skill into the primary.

## 11. `~/.claude.json` and `~/.claude/settings.json`

`~/.claude.json` has three durable project keys to rename (the main checkout and two
worktrees). Leave the transient `/tmp/claude-*` scratchpad keys and historical value strings
alone. Refuse while Claude runs, keep a 0600 backup, validate **before** replacing, and create
the temp file 0600 so the account/OAuth/MCP config never becomes world-readable.

```bash
pgrep -x claude >/dev/null && { echo "quit every claude first"; exit 1; }
test ! -e ~/.claude.json.bobtmp || { echo "stale temp file"; exit 1; }
test ! -e ~/.local/state/bob-migrate/claude.json.bak || { echo "backup already exists"; exit 1; }
cp -p ~/.claude.json ~/.local/state/bob-migrate/claude.json.bak
python3 - <<'PY'
import json, os
p = os.path.expanduser("~/.claude.json")
old = "/Users/pritammondal/Documents/Projects/AIengg/ai-tracker"
new = "/Users/pritammondal/Documents/Projects/AIengg/bob"
pairs = [(old, new)] + [
    (old + "/.claude/worktrees/" + n, new + "/.claude/worktrees/" + n)
    for n in ("optimistic-hawking-764ee3", "great-noyce-d77059")
]
t = open(p).read()
for o, n in pairs:
    t = t.replace(json.dumps(o), json.dumps(n))
json.loads(t)  # validate before writing
tmp = p + ".bobtmp"
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    f.write(t)
os.replace(tmp, p)
json.load(open(p))
print("claude.json ok")
PY
stat -f '%Sp' ~/.claude.json   # -rw-------
python3 -c 'import json,os;d=json.load(open(os.path.expanduser("~/.claude.json")));print(sum(k.startswith("/Users/pritammondal/Documents/Projects/AIengg/bob") for k in d["projects"]))'   # 3
```

`~/.claude/settings.json` has exactly three references — the `SessionStart`, `Stop` and
`UserPromptSubmit` drain-notes hook commands. Back it up, rewrite those, and validate:

```bash
test ! -e ~/.local/state/bob-migrate/settings.json.bak || { echo "backup already exists"; exit 1; }
cp -p ~/.claude/settings.json ~/.local/state/bob-migrate/settings.json.bak
sed -i '' 's|/Users/pritammondal/Documents/Projects/AIengg/ai-tracker/hooks/drain-notes.py|/Users/pritammondal/Documents/Projects/AIengg/bob/hooks/drain-notes.py|g' ~/.claude/settings.json
python3 -c 'import json,os; json.load(open(os.path.expanduser("~/.claude/settings.json"))); print("settings.json ok")'
```

## 12. Install the local-only skills into the primary; retire the old skill dirs

`bob-push` and `bob-add-contributor` are local-only (untracked, gitignored) skills. Copy the
edited worktree copies into the primary, then move the stale `tracker-push/` and
`tracker-add-contributor/` dirs into the backup so they stop loading as project skills whose
gates are scoped to `aitracker/web`.

```bash
wt=/Users/pritammondal/Documents/Projects/AIengg/bob/.claude/worktrees/bob-rename
test -f "$wt/.claude/skills/bob-push/SKILL.md" || { echo "worktree bob-push missing"; exit 1; }
test -f "$wt/.claude/skills/bob-add-contributor/SKILL.md" || { echo "worktree bob-add-contributor missing"; exit 1; }
test ! -e /Users/pritammondal/Documents/Projects/AIengg/bob/.claude/skills/bob-push || { echo "already copied"; exit 1; }
test ! -e /Users/pritammondal/Documents/Projects/AIengg/bob/.claude/skills/bob-add-contributor || { echo "already copied"; exit 1; }
cp -R "$wt/.claude/skills/bob-push" /Users/pritammondal/Documents/Projects/AIengg/bob/.claude/skills/
cp -R "$wt/.claude/skills/bob-add-contributor" /Users/pritammondal/Documents/Projects/AIengg/bob/.claude/skills/
for s in tracker-push tracker-add-contributor; do
  src=/Users/pritammondal/Documents/Projects/AIengg/bob/.claude/skills/$s
  if [ -d "$src" ]; then
    test ! -e "$HOME/.local/state/bob-migrate/$s" || { echo "backup exists: $s"; exit 1; }
    mv "$src" ~/.local/state/bob-migrate/
  fi
done
ls /Users/pritammondal/Documents/Projects/AIengg/bob/.claude/skills | grep -c '^tracker-'   # 0
test -f /Users/pritammondal/Documents/Projects/AIengg/bob/.claude/skills/bob-push/SKILL.md && echo "bob-push installed"
```

## 13. Reinstall the service and scheduler

```bash
cd /Users/pritammondal/Documents/Projects/AIengg/bob || exit 1
make service-install
make pending-install
```

`svc_install`/`sched_install` boot out and delete any legacy `com.aitracker.*` plists first.
The first start also rebuilds `index.db` (schema bump), so the plan/artifact rollups re-index
under the new path.

## 14. Verify the service and the app

```bash
launchctl print gui/$(id -u)/com.bob.server >/dev/null && echo "com.bob.server up"
launchctl print gui/$(id -u)/com.bob.pending >/dev/null && echo "com.bob.pending up"
launchctl print gui/$(id -u)/com.aitracker.server 2>/dev/null && echo "STALE server job" || echo "no com.aitracker.server"
ls ~/Library/LaunchAgents/com.aitracker.* 2>/dev/null && echo "STALE plists" || echo "no com.aitracker plists"
curl -s http://127.0.0.1:8790/ | grep -o '<title>[^<]*</title>'
cd /Users/pritammondal/Documents/Projects/AIengg/bob && python3 -m bob --version
grep -l '/AIengg/ai-tracker/' ~/.local/bin/claude-* 2>/dev/null || echo "no stale KEYCMD"
python3 .claude/skills/fix-flags/resolve.py links
```

Expected: `com.bob.server`/`com.bob.pending` up, no `com.aitracker.*` job or plist, title
`Bob - The Builder`, `bob 1.1.0`, no stale KEYCMD, and `resolve.py links` reads the migrated
`bob/deeplink_errors.json` (or prints "no link errors").

Then, in the browser:

- Config → Server shows the OpenRouter key as **set**.
- One pre-rename session resumes, and its repo plan files appear under the new path.
- Launch a session on **each** tracker-created wrapper (`claude-mine` and any other
  `mix.json` `created` entry) from a plain shell, so the re-baked `OR_KEY_CMD` is exercised.

## 15. Delete the backup tar

```bash
for f in state.tar claude.json.bak; do
  test ! -e "$HOME/.local/state/bob-migrate/$f" || rm -f "$HOME/.local/state/bob-migrate/$f"
done
ls -la ~/.local/state/bob-migrate
```

The remaining pre-migration backups (old skill dirs, `memory.pre-sed`, `settings.json.bak`,
`git-worktrees.tar`, the `*.bak` config copies) stay until you are satisfied; remove the
directory then.

## Rollback (only if the start is not clean)

Minimal reverse: boot out the new jobs, restore the directory name and worktree registrations,
restore the backups, and reinstall the old service from a reverted tree. It deliberately does
not reverse GitHub, memory, or the global skill links.

```bash
launchctl bootout gui/$(id -u)/com.bob.server 2>/dev/null || true
launchctl bootout gui/$(id -u)/com.bob.pending 2>/dev/null || true
if [ -L /Users/pritammondal/Documents/Projects/AIengg/ai-tracker ]; then
  rm /Users/pritammondal/Documents/Projects/AIengg/ai-tracker
fi
test ! -e /Users/pritammondal/Documents/Projects/AIengg/ai-tracker || { echo "old path occupied"; exit 1; }
mv /Users/pritammondal/Documents/Projects/AIengg/bob /Users/pritammondal/Documents/Projects/AIengg/ai-tracker
git -C /Users/pritammondal/Documents/Projects/AIengg/ai-tracker worktree list --porcelain \
  | awk '/^worktree /{print substr($0,10)}' \
  | sed 's|^/Users/pritammondal/Documents/Projects/AIengg/bob/|/Users/pritammondal/Documents/Projects/AIengg/ai-tracker/|' \
  | xargs git -C /Users/pritammondal/Documents/Projects/AIengg/ai-tracker worktree repair --relative-paths
test -f ~/.local/state/bob-migrate/state.tar || { echo "no state backup"; exit 1; }
tar -xf ~/.local/state/bob-migrate/state.tar -C /Users/pritammondal/Documents/Projects/AIengg/ai-tracker
test -f ~/.local/state/bob-migrate/claude.json.bak || { echo "no claude.json backup"; exit 1; }
cp -p ~/.local/state/bob-migrate/claude.json.bak ~/.claude.json
test -f ~/.local/state/bob-migrate/settings.json.bak || { echo "no settings backup"; exit 1; }
cp -p ~/.local/state/bob-migrate/settings.json.bak ~/.claude/settings.json
: "${landed_base:?set landed_base to the commit before the rename landed}"
: "${landed_tip:?set landed_tip to the landed rename tip}"
git -C /Users/pritammondal/Documents/Projects/AIengg/ai-tracker rev-parse --verify --quiet "$landed_base^{commit}" >/dev/null || { echo "landed_base is not a commit"; exit 1; }
git -C /Users/pritammondal/Documents/Projects/AIengg/ai-tracker rev-parse --verify --quiet "$landed_tip^{commit}" >/dev/null || { echo "landed_tip is not a commit"; exit 1; }
git -C /Users/pritammondal/Documents/Projects/AIengg/ai-tracker merge-base --is-ancestor "$landed_base" "$landed_tip" || { echo "landed_base is not an ancestor of landed_tip"; exit 1; }
git -C /Users/pritammondal/Documents/Projects/AIengg/ai-tracker revert --no-edit "$landed_base".."$landed_tip"
cd /Users/pritammondal/Documents/Projects/AIengg/ai-tracker && make service-install && make pending-install
launchctl print gui/$(id -u)/com.aitracker.server >/dev/null && echo "com.aitracker.server back"
git -C /Users/pritammondal/Documents/Projects/AIengg/ai-tracker worktree list --porcelain | grep -c prunable   # 0
```

The revert is local; push it if the rollback sticks.