# Bob rename — manual fallback + this-machine checklist

The landed code does this automatically on the first start of the new version (which **Update and
restart** produces): it renames the checkout to `bobthebuilder`, leaves the old path as a symlink,
re-execs from the new path, repairs worktrees, repoints the drain-notes hook, moves Claude project
slug folders (with symlinks), relinks global skills, rewrites Bob's own state, and updates the git
remote. Run this runbook only when Setup shows the folder-rename row **refused** or **paused**, or
when you want to do the move by hand.

Paths used below:

- old checkout: `~/Documents/Projects/AIengg/ai-tracker`
- new checkout: `~/Documents/Projects/AIengg/bobthebuilder`
- sibling worktrees: `…/AIengg/ai-tracker-opencode`, `…/AIengg/ai-tracker-tests` (shared repo config)
- branch worktree after the move: `…/AIengg/bobthebuilder/.claude/worktrees/bob-visible-name`
- GitHub: `mepritamm/bobthebuilder` (`personal` already points at it)

Preconditions:

- Run from Terminal.app/iTerm, **not** a Bob dashboard terminal: step 1 stops the server that owns
  every dashboard PTY.
- The automatic rename is safe with Claude sessions running: the old path is a symlink, so a running
  process keeps its inode cwd and every recorded old path keeps resolving. Only step 8
  (`~/.claude.json`) requires every Claude process stopped, because Claude rewrites that file from
  memory.
- Never rename a folder whose name already contains `bob` (case-insensitive), and never overwrite an
  existing `bobthebuilder`.

## 1. Quiesce

Stop the service/scheduler, any shell server or tunnel, and the test server on 8899. Do not use
`pkill -f` against the dashboard; discover by port and verify the process before killing.

```bash
launchctl bootout gui/$(id -u)/com.bob.server 2>/dev/null || true
launchctl bootout gui/$(id -u)/com.bob.pending 2>/dev/null || true
for p in 8790 8899; do
  for pid in $(lsof -nP -iTCP:$p -sTCP:LISTEN -t 2>/dev/null); do
    cmd=$(ps -o command= -p "$pid" 2>/dev/null)
    case "$cmd" in
      *aitracker*|*"/AIengg/bobthebuilder"*|*"/AIengg/ai-tracker"*) kill "$pid" ;;
      *) echo "refusing to kill pid $pid on port $p: ${cmd:-unknown}"; exit 1 ;;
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
lsof -nP -iTCP:8790 -sTCP:LISTEN && exit 1 || true
```

## 2. Back up the state (0700 dir, 0600 tar, deleted in step 13)

```bash
test -d ~/Documents/Projects/AIengg/ai-tracker/bob || { echo "state dir missing"; exit 1; }
test ! -e ~/.local/state/bob-migrate/state.tar || { echo "backup already exists"; exit 1; }
( umask 077
  mkdir -p ~/.local/state/bob-migrate
  chmod 700 ~/.local/state/bob-migrate
  tar -C ~/Documents/Projects/AIengg/ai-tracker -cf ~/.local/state/bob-migrate/state.tar bob
  chmod 600 ~/.local/state/bob-migrate/state.tar
)
stat -f '%Sp %N' ~/.local/state/bob-migrate ~/.local/state/bob-migrate/state.tar
```

Expected: `drwx------` for the directory and `-rw-------` for the tar.

## 3. GitHub and the repo's remote

The repo is already renamed to `mepritamm/bobthebuilder`; `personal` already points at it. Verify
(the owner token is needed only if the rename has not happened on another machine):

```bash
GH_TOKEN=$(gh auth token --user mepritamm) gh repo view mepritamm/bobthebuilder --json name -q .name   # bobthebuilder
git -C ~/Documents/Projects/AIengg/ai-tracker remote set-url personal git@github-personal:mepritamm/bobthebuilder.git
git -C ~/Documents/Projects/AIengg/ai-tracker fetch personal
git -C ~/Documents/Projects/AIengg/ai-tracker ls-remote --heads personal refs/heads/main
git -C ~/Documents/Projects/AIengg/ai-tracker ls-remote --heads https://github.com/mepritamm/bobthebuilder.git refs/heads/main
```

The two SHAs must match. Do not recreate the old name. The sweep's automatic rewrite accepts an
`ai-tracker` final segment from any owner and `mepritamm/bob` only; another owner's `bob` is not
our repo.

## 4. Move the directory and leave the permanent compat symlink

```bash
test ! -e ~/Documents/Projects/AIengg/bobthebuilder || { echo "target exists"; exit 1; }
mv ~/Documents/Projects/AIengg/ai-tracker ~/Documents/Projects/AIengg/bobthebuilder
test ! -e ~/Documents/Projects/AIengg/ai-tracker && test ! -L ~/Documents/Projects/AIengg/ai-tracker || { echo "old path still exists"; exit 1; }
ln -s bobthebuilder ~/Documents/Projects/AIengg/ai-tracker
readlink ~/Documents/Projects/AIengg/ai-tracker   # bobthebuilder
```

The symlink is **permanent** — never remove it outside the rollback. Running sessions, hooks, jobs,
the daemon roster, worktree `.git` files, launchd and old transcripts all resolve through it.

**Do step 6 immediately after this step**, before step 5 or anything else starts a `claude` in the
new folder: otherwise the new slug is created first and the old history stays split.

Crash recovery: if `<parent>/.bobthebuilder-link-*` exists and the old path is missing (the process
died between the two renames), restore it with
`mv ~/Documents/Projects/AIengg/.bobthebuilder-link-<pid> ~/Documents/Projects/AIengg/ai-tracker`.

## 5. Repair every worktree's gitdir (mapped paths, no `--relative-paths`)

Back up the registrations, then repair with every registered path; old-path prefixes are mapped to
the new checkout and sibling paths are passed through unchanged. `--relative-paths` is deliberately
not used: it sets `extensions.relativeWorktrees`, which older git versions cannot read.

```bash
test ! -e ~/.local/state/bob-migrate/git-worktrees.tar || { echo "backup already exists"; exit 1; }
tar -C ~/Documents/Projects/AIengg/bobthebuilder/.git -cf ~/.local/state/bob-migrate/git-worktrees.tar worktrees
git -C ~/Documents/Projects/AIengg/bobthebuilder worktree list --porcelain \
  | awk '/^worktree /{print substr($0,10)}' \
  | sed 's|^~/Documents/Projects/AIengg/ai-tracker/|~/Documents/Projects/AIengg/bobthebuilder/|' \
  | xargs git -C ~/Documents/Projects/AIengg/bobthebuilder worktree repair
```

Do **not** hand-`mv` the sibling worktrees. If one must move, use `git worktree move` after this step.
Verify:

```bash
git -C ~/Documents/Projects/AIengg/bobthebuilder worktree list --porcelain | grep -c '^worktree '
git -C ~/Documents/Projects/AIengg/bobthebuilder worktree list --porcelain | grep -c prunable   # 0
grep -l '/AIengg/ai-tracker/' ~/Documents/Projects/AIengg/bobthebuilder/.git/worktrees/*/gitdir 2>/dev/null || echo "no old gitdir paths"
for d in ~/Documents/Projects/AIengg/ai-tracker-opencode ~/Documents/Projects/AIengg/ai-tracker-tests; do
  git -C "$d" status -sb >/dev/null && echo "$d ok"
  git -C "$d" remote get-url personal
done
```

## 6. Move Claude project slug folders and leave symlinks

The slug is the physical path with every non-alphanumeric character replaced by `-`. The real
directory must carry the **new** name; the old name becomes the symlink. The reverse breaks
`--resume` (anthropics/claude-code#98899). Move, never copy or merge: duplicate session ids break
`--resume`. Transcripts are never edited.

```bash
# The slug is the checkout path with every non-alphanumeric character replaced by "-"; put your user name in place of <you>.
old=~/.claude/projects/-Users-<you>-Documents-Projects-AIengg-ai-tracker
new=~/.claude/projects/-Users-<you>-Documents-Projects-AIengg-bobthebuilder
for d in "$old" "$old"--claude-worktrees-*; do
  [ -d "$d" ] && [ ! -L "$d" ] || continue
  suffix=${d#"$old"}
  target="$new$suffix"
  if [ -e "$target" ] || [ -L "$target" ]; then
    echo "SKIP (target exists): $d -> $target"
    continue
  fi
  mv "$d" "$target" || exit 1
  ln -s "$(basename "$target")" "$d" || exit 1
done
ls -ld "$old" "$new"
readlink "$old"     # -Users-<you>-Documents-Projects-AIengg-bobthebuilder
```

This moves the memory directory with the main slug; no separate memory copy or link is needed.

## 7. Repoint the drain-notes hook in `~/.claude/settings.json`

Only the exact `<old>/hooks/drain-notes.py` string is replaced. Back up, rewrite, validate:

```bash
test ! -e ~/.local/state/bob-migrate/settings.json.bak || { echo "backup already exists"; exit 1; }
cp -p ~/.claude/settings.json ~/.local/state/bob-migrate/settings.json.bak
sed -i '' -e 's|~/Documents/Projects/AIengg/ai-tracker/hooks/drain-notes.py|~/Documents/Projects/AIengg/bobthebuilder/hooks/drain-notes.py|g' ~/.claude/settings.json
python3 -c 'import json,os; json.load(open(os.path.expanduser("~/.claude/settings.json"))); print("settings.json ok")'
grep -n 'drain-notes.py' ~/.claude/settings.json
```

Claude applies settings.json hook edits live, so running sessions pick this up.

## 8. `~/.claude.json` — report-only, with the command

Bob never writes this file: a live Claude rewrites it from memory. If you want the trust/local-MCP
project keys copied to the new path, quit **every** Claude process first, back up, and run:

```bash
pgrep -x claude >/dev/null && { echo "quit every claude first"; exit 1; }
cp -p ~/.claude.json ~/.local/state/bob-migrate/claude.json.bak
python3 - <<'PY'
import json, os
p = os.path.expanduser("~/.claude.json")
d = json.load(open(p))
pr = d.get("projects", {})
for o, n in (("~/Documents/Projects/AIengg/ai-tracker",
              "~/Documents/Projects/AIengg/bobthebuilder"),):
    for k in list(pr):
        if k == o or k.startswith(o + "/"):
            pr.setdefault(n + k[len(o):], pr[k])
json.loads(json.dumps(d))
tmp = p + ".bobtmp"
fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump(d, f)
os.replace(tmp, p)
json.load(open(p))
print("claude.json ok")
PY
stat -f '%Sp' ~/.claude.json   # -rw-------
```

If you skip this, Claude started at the new path may ask folder trust once and miss local-scope MCP
servers; sessions started through the old path are unaffected.

## 9. Global skill links and Bob's own state

```bash
for s in bob-gap bob-push bob-add-contributor; do
  link=~/.claude/skills/$s
  [ -L "$link" ] || continue
  target=$(readlink "$link")
  case "$target" in
    ~/Documents/Projects/AIengg/ai-tracker/*)
      ln -sfn "~/Documents/Projects/AIengg/bobthebuilder/${target#*/AIengg/ai-tracker/}" "$link" ;;
  esac
done
cd ~/Documents/Projects/AIengg/bobthebuilder || exit 1
python3 -m bob --migrate-state
```

`--migrate-state` moves app state from the legacy package dir, re-bakes every Bob-created wrapper's
`OR_KEY_CMD` to the new `bob/config.json`, and runs the rename sweep. The sweep also rewrites
`last_terms.json` / `mix.json` cwd values from the old path and repairs the `personal` (or tracked)
remote.

## 10. Reinstall the service and scheduler

```bash
cd ~/Documents/Projects/AIengg/bobthebuilder || exit 1
make service-reinstall
make pending-install
```

## 11. Resume sessions from the new folder

Running sessions keep working through the symlink. For each session you want to move to the new
project slug, either run `/cd ~/Documents/Projects/AIengg/bobthebuilder` inside it,
or resume it from the new folder:

```bash
cd ~/Documents/Projects/AIengg/bobthebuilder
claude --resume <session-id>
```

`--resume <id>` finds a session by id, not by cwd. Keep both symlinks (the checkout and the project
slugs) until no session, job or roster entry refers to the old path. Never hand-edit `jobs/*` or
`daemon/roster.json`.

## 12. Verify

```bash
readlink ~/Documents/Projects/AIengg/ai-tracker                 # bobthebuilder
readlink ~/.claude/projects/-Users-<you>-Documents-Projects-AIengg-ai-tracker  # the new slug
cd ~/Documents/Projects/AIengg/bobthebuilder && python3 -m bob --rename-folder --check
launchctl print gui/$(id -u)/com.bob.server >/dev/null && echo "com.bob.server up"
launchctl print gui/$(id -u)/com.bob.pending >/dev/null && echo "com.bob.pending up"
curl -s http://127.0.0.1:8790/ | grep -o '<title>[^<]*</title>'
grep -n 'drain-notes.py' ~/.claude/settings.json
python3 .claude/skills/fix-flags/resolve.py links
```

In the browser: Config → Server shows the OpenRouter key as **set**; one pre-rename session resumes;
its repo plan files appear under the new path; launch a session on each Bob-created wrapper; and the
session list shows each session once (the old slug symlink must not duplicate it).

## 13. Delete the backup tar

```bash
rm -f ~/.local/state/bob-migrate/state.tar ~/.local/state/bob-migrate/claude.json.bak
ls -la ~/.local/state/bob-migrate
```

Keep the remaining backups until you are satisfied, then remove the directory.

## Rollback (only if the start is not clean)

```bash
launchctl bootout gui/$(id -u)/com.bob.server 2>/dev/null || true
launchctl bootout gui/$(id -u)/com.bob.pending 2>/dev/null || true
# Undo step 6 (slugs), step 7 (hook) and step 9 (skill links) first.
P=~/.claude/projects; O=-Users-<you>-Documents-Projects-AIengg-ai-tracker; N=-Users-<you>-Documents-Projects-AIengg-bobthebuilder
for l in "$P/$O" "$P/$O"--claude-worktrees-*; do
  [ -L "$l" ] || continue; t="$P/$(readlink "$l")"; [ -d "$t" ] && [ ! -L "$t" ] || continue
  rm "$l" && mv "$t" "$l" || exit 1
done
cp -p ~/.claude/settings.json ~/.local/state/bob-migrate/settings.json.rollback
sed -i '' -e 's|/AIengg/bobthebuilder/hooks/drain-notes.py|/AIengg/ai-tracker/hooks/drain-notes.py|g' ~/.claude/settings.json
for s in ~/.claude/skills/*; do [ -L "$s" ] || continue; t=$(readlink "$s")
  case "$t" in ~/Documents/Projects/AIengg/bobthebuilder/*) ln -sfn "~/Documents/Projects/AIengg/ai-tracker/${t#*/AIengg/bobthebuilder/}" "$s";; esac
done
rm ~/Documents/Projects/AIengg/ai-tracker
mv ~/Documents/Projects/AIengg/bobthebuilder ~/Documents/Projects/AIengg/ai-tracker
git -C ~/Documents/Projects/AIengg/ai-tracker worktree list --porcelain \
  | awk '/^worktree /{print substr($0,10)}' \
  | sed 's|^~/Documents/Projects/AIengg/bobthebuilder/|~/Documents/Projects/AIengg/ai-tracker/|' \
  | xargs git -C ~/Documents/Projects/AIengg/ai-tracker worktree repair
rm -f ~/Documents/Projects/AIengg/ai-tracker/bob/folder_rename.json
cd ~/Documents/Projects/AIengg/ai-tracker && make service-reinstall && make pending-install
```

If the rollback must stick, set `BOB_FOLDER_RENAME=0` in the service plist environment so the next
start does not rename the checkout again.