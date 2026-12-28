"""Augment VSCode/Cursor extension sessions.

Same product family as Auggie (~/.augment) but a different disk layout: the
extension lives inside the IDE's per-workspace storage and writes JSON for
tasks + agent-edit checkpoints while the chat transcript (user/assistant
turns) is kept in a LevelDB kv-store — binary, unreadable stdlib-only. So
this provider surfaces what's honestly available (todos + files-touched +
metadata) and pins a note into `narrative` explaining what isn't.

One "session" per task file (matches Auggie CLI's per-transcript rows);
grouped visually in the sidebar by workspace via `cwd`. Two providers so
the source badge distinguishes the IDE — mirrors Claude's per-surface
`claude-desktop` / `cli` / `claude-vscode` split under one product.
"""
import glob, json, os, sys, time, urllib.parse
from .. import config
from ..store import load_titles, load_notes, _load_json
from ..util import _first_line, push_when, _window, _git_branch, safe_path_component, context_window, todo_summary, todo_times_approximate, now_phrase
from ..overview import empty_heartbeat
from .base import Provider, DirectScanRequired


_STATE_TO_TODO = {"COMPLETE": "completed", "COMPLETED": "completed", "DONE": "completed",
                  "IN_PROGRESS": "in_progress", "STARTED": "in_progress",
                  "NOT_STARTED": "pending", "CANCELLED": "pending"}


def _ide_root(kind):
    """Late-bound so tests can repoint. `kind` ∈ {'vscode','cursor'}."""
    return config.VSCODE_WS_ROOT if kind == "vscode" else config.CURSOR_WS_ROOT


def _decode_folder(folder_uri):
    """workspace.json's `folder` is `file:///Users/foo/bar%20baz` — return `/Users/foo/bar baz`."""
    if not folder_uri:
        return ""
    if folder_uri.startswith("file://"):
        folder_uri = folder_uri[len("file://"):]
    return urllib.parse.unquote(folder_uri)


def _scan_workspaces(kind):
    """Yield (ws_hash, aug_dir, folder) for every workspace with Augment extension state."""
    root = _ide_root(kind)
    if not root or not os.path.isdir(root):
        return
    for ws in os.listdir(root):
        aug_dir = os.path.join(root, ws, "Augment.vscode-augment")
        if not os.path.isdir(aug_dir):
            continue
        ws_json = os.path.join(root, ws, "workspace.json")
        folder = ""
        if os.path.isfile(ws_json):
            try:
                with open(ws_json, encoding="utf-8") as fh:
                    folder = _decode_folder(json.load(fh).get("folder", ""))
            except (OSError, ValueError):
                folder = ""
        yield ws, aug_dir, folder


def _tasks_dir(aug_dir):
    return os.path.join(aug_dir, "augment-user-assets", "task-storage", "tasks")


def _shards_dir(aug_dir):
    return os.path.join(aug_dir, "augment-user-assets", "agent-edits", "shards")


def _iter_tasks(aug_dir, include_filename=False):
    """Yield task UUID, object and mtime; optionally include its file name."""
    d = _tasks_dir(aug_dir)
    if not os.path.isdir(d):
        return
    for fn in os.listdir(d):
        p = os.path.join(d, fn)
        try:
            mt = os.path.getmtime(p)
            with open(p, encoding="utf-8") as fh:
                t = json.load(fh)
        except (OSError, ValueError):
            continue
        row = (t.get("uuid") or fn, t, mt)
        yield row + (fn,) if include_filename else row


def _files_touched(aug_dir):
    """Distinct absolute file paths touched, latest first, from agent-edit shards.
    Shard shape: {id, checkpoints:{<shard-uuid>:<abs-path>: <chkpt>}, metadata:{lastModified,…}}."""
    sd = _shards_dir(aug_dir)
    if not os.path.isdir(sd):
        return []
    latest = {}   # path -> mtime
    for fn in os.listdir(sd):
        p = os.path.join(sd, fn)
        try:
            with open(p, encoding="utf-8") as fh:
                shard = json.load(fh)
        except (OSError, ValueError):
            continue
        mt = ((shard.get("metadata") or {}).get("lastModified") or 0) / 1000.0
        for key in (shard.get("checkpoints") or {}).keys():
            # key is "<shard-uuid>:<abs-path>" — split off the first colon
            _, _, path = key.partition(":")
            if not path:
                continue
            if path not in latest or mt > latest[path]:
                latest[path] = mt
    return [{"path": p, "t": t or ""} for p, t in
            sorted(latest.items(), key=lambda kv: kv[1] or 0, reverse=True)]


def _resolve_subtasks(root, allmap, seen=None):
    """Depth-first flatten of subTasks (uuid refs) into todo dicts. Same shape as Auggie CLI.
    Seeds the current root's uuid into `seen` so a subtree pointing back at its own root
    (malformed but observed in the wild) can't recurse into it."""
    seen = seen or set()
    ru = root.get("uuid")
    if ru:
        seen.add(ru)
    out = []
    for uu in (root.get("subTasks") or []):
        if uu in seen or uu not in allmap:
            continue
        seen.add(uu)
        t = allmap[uu]
        out.append({"content": t.get("name") or t.get("description") or "",
                    "status": _STATE_TO_TODO.get((t.get("state") or "").upper(), "pending"),
                    "t": "",
                    # Same shape as Claude's todos, but honestly null: see auggie.py's
                    # _auggie_resolve for why this task-storage family can't join a real
                    # start/end pair onto a todo (task-storage's own lastUpdated is one
                    # instant, not a range, and the extension has no separate event log).
                    "started_at": None, "ended_at": None})
        out += _resolve_subtasks(t, allmap, seen)
    return out


def _todos_from(task, allmap):
    """The task's own subTasks → todo list. Empty for a leaf task."""
    return _resolve_subtasks(task, allmap)


def _title_for(task, folder):
    """Skip the boilerplate 'Current Task List' root: use its first subTask's name if any,
    else the folder's basename, else 'Augment session'."""
    n = (task.get("name") or "").strip()
    if n and n != "Current Task List":
        return n
    return os.path.basename(folder) if folder else "Augment session"


def _mtime_of(task, aug_dir):
    """Prefer task.lastUpdated (ms since epoch), fall back to filesystem mtime of shards."""
    lu = task.get("lastUpdated")
    if isinstance(lu, (int, float)) and lu > 0:
        return lu / 1000.0
    sd = _shards_dir(aug_dir)
    if os.path.isdir(sd):
        try:
            return max(os.path.getmtime(os.path.join(sd, f)) for f in os.listdir(sd)) or 0
        except (OSError, ValueError):
            pass
    return 0


def _list(kind, prefix, src_label):
    """Session-summary dicts for one IDE. Same shape as list_auggie()."""
    titles = load_titles()
    out = []
    for ws, aug_dir, folder in _scan_workspaces(kind):
        # ONE pass over the task files, materialized so the todo-tree lookup below can
        # share it. There used to be a SEPARATE `allmap` built from a second _iter_tasks()
        # pass here — it just opened and json-parsed every task file a second time on
        # every /api/list. Measured on real data: 665 Augment tasks read as 1330 opens,
        # ~0.12s of a 0.40s warm /api/list (~30%). Building allmap from THIS SAME pass
        # (already fully in memory) costs nothing extra — no second read, same list.
        tasks = list(_iter_tasks(aug_dir))
        allmap = {u: t for u, t, _ in tasks}
        for uu, task, mt_file in tasks:
            gid = "%s%s:%s" % (prefix, ws, uu)
            mt = _mtime_of(task, aug_dir) or mt_file
            title = _title_for(task, folder)
            todo_total, todo_done, todo_current, todo_current_index = todo_summary(_todos_from(task, allmap))
            ended = (task.get("state") or "").upper() in ("COMPLETE", "COMPLETED", "DONE")
            # now_line: parity with Claude/Auggie, LIVE only (inside LIVE_WINDOW, not ended).
            # This provider has NO narration source at all (chat transcript lives in the
            # extension's LevelDB kv-store, unreadable stdlib-only -- see the module
            # docstring), so the in-progress todo is the only signal it can honestly offer;
            # with none, this stays "" rather than fabricating something from files-touched.
            now_line = ""
            if not ended and (time.time() - mt) < config.LIVE_WINDOW and todo_current:
                now_line = "▶ " + now_phrase(todo_current)
            out.append({
                "id": gid, "project": os.path.basename(folder) if folder else "Augment", "cwd": folder,
                "title": titles.get(gid) or title,
                "prompt": (task.get("description") or "")[:200],
                "source": src_label, "mtime": mt,
                "agent": False, "group": "", "groupLabel": "", "parentId": "", "bg": 0, "first": 0, "agent_files_n": 0,
                "waiting": False, "ended": ended,
                "todo_total": todo_total, "todo_done": todo_done, "todo_current": todo_current,
                "todo_current_index": todo_current_index,
                "pr_num": None, "pr_url": None, "pr_repo": None, "pr_state": "",  # Augment Ext has no PR extraction
                "now_line": now_line,
                "model": "",  # no chat transcript at all (LevelDB, unreadable stdlib-only) -- honestly unknown
                # board "failing" tile signal -- same LevelDB gap as `model` above: no
                # command/tool-result stream to read a pass/fail off, so honestly None
                # rather than a guess (see ext_cr_board.js's sessionState()).
                "fail_cmd": None,
            })
    return out


def _parse(kind, prefix, src_label, sid):
    """Detail dict for one task. Same shape as parse_auggie()."""
    if not sid.startswith(prefix):
        return None
    rest = sid[len(prefix):]
    ws, _, uu = rest.partition(":")
    if not ws or not uu:
        return None
    # both components are untrusted, straight from the URL, and get joined into a
    # filesystem path below (aug_dir, ws_json) — reject a traversal/separator/glob
    # payload here rather than letting it reach os.path.join. Same seam Auggie uses.
    ws = safe_path_component(ws)
    uu = safe_path_component(uu)
    if ws is None or uu is None:
        return None
    root = _ide_root(kind)
    aug_dir = os.path.join(root, ws, "Augment.vscode-augment")
    if not os.path.isdir(aug_dir):
        return None
    # locate this task
    allmap = {u: t for u, t, _ in _iter_tasks(aug_dir)}
    task = allmap.get(uu)
    if not task:
        return None
    # workspace folder
    ws_json = os.path.join(root, ws, "workspace.json")
    folder = ""
    if os.path.isfile(ws_json):
        try:
            with open(ws_json, encoding="utf-8") as fh:
                folder = _decode_folder(json.load(fh).get("folder", ""))
        except (OSError, ValueError):
            folder = ""

    todos = _todos_from(task, allmap)
    done = sum(1 for x in todos if x["status"] == "completed")
    files = _files_touched(aug_dir)
    title = load_titles().get(sid) or _title_for(task, folder)
    mt = _mtime_of(task, aug_dir)
    now = time.time()

    # Narrative-lite: one system note explaining the LevelDB gap, then a synthetic
    # entry per file-touched shard so the timeline shows *something* rather than being
    # empty. The SPA renders narrative as-is (newest-first), so no client change needed.
    NOTE = ("Augment %s extension session. Chat transcript lives in the extension's "
            "augment-kv-store (LevelDB) which the tracker cannot read stdlib-only. "
            "What follows is what IS available on disk: todos from task-storage, and "
            "files touched from agent-edit checkpoints." % kind.upper())
    narrative = [{"t": now, "text": NOTE}]

    return {
        "meta": {"cwd": folder, "title": title, "source": src_label, "entrypoint": src_label,
                 "gitBranch": _git_branch(folder), "model": ""},
        "todos": todos,
        # Same shared-shape field Auggie CLI reports (see auggie.py's parse_auggie): this
        # family never does Claude's exact id join. Unlike Auggie CLI, this provider has no
        # chatHistory-equivalent AT ALL to name-match against either (the chat transcript
        # lives in the extension's augment-kv-store LevelDB — unreadable stdlib-only, per
        # the module docstring above), so started_at/ended_at above stay null, not just
        # approximate. True here still means "don't trust this as an exact join" — the
        # honest, conservative value given the provider has no timing source of any kind.
        "todo_times_approximate": todo_times_approximate("augment"),
        "files": files, "reads": [], "commands": [], "commits": [], "tests": [],
        "requests": [], "agents": [], "agents_bg": [], "agent_sessions": [], "shells": [],
        "decisions": [], "waiting": False,
        # Same field/shape contract as Claude/Auggie's detail dict (see parse_session's
        # parse_error), honestly None here always: this provider has no chat transcript to
        # parse at all (per the LevelDB gap in the module docstring above) -- "can't know",
        # not "nothing failed", but the two read the same to the client, which is correct:
        # there's no line/record for it to point at either way.
        "parse_error": None,
        "artifacts": [],
        "prs": [],
        "narrative": narrative,
        "message": NOTE[:2000],
        "tokens": {"in": 0, "out": 0},
        "heartbeat": empty_heartbeat("Augment's VS Code extension keeps usage in its own store — nothing to chart."),
        # no per-turn usage data survives stdlib-only (chat transcript is in the extension's
        # LevelDB kv-store) — honestly empty, never a fabricated occupancy/limit.
        "context": context_window(None, None),
        "counts": {"done": done, "todos": len(todos), "created": 0, "edited": len(files),
                   "read": 0, "commits": 0, "tests": 0,
                   "tests_failed": 0, "errors": 0, "agents": 0, "searches": 0},
        "overview": {
            "where": os.path.basename(folder) if folder else "Augment",
            "goal": task.get("description") or task.get("name") or "",
            "now": (_first_line(NOTE) if not files else "▶ edited %d file(s)" % len(files)),
            "now_kind": "file" if files else "narration",
            "sofar": (("%d/%d tasks done" % (done, len(todos))) if todos
                      else ("%d file(s) touched" % len(files) if files else "No activity recorded yet.")),
            "commits": [],
        },
        "mtime": mt,
        "now": now,
        "notes": load_notes().get(sid, []),
        "push_when": push_when(False, 0, 0),
    }


def _search(kind, prefix, src_label, q, limit=500):
    """Match task name/description; emits the FULL shared search-result shape —
    {id, project, title, agent, matches, snippet, inQuery, titleMatch, mtime} —
    same as ClaudeProvider.search()/search_auggie(), so renderSide() (web/app.js)
    can draw an augment-ext hit exactly like any other source."""
    ql = (q or "").strip().lower()
    if not ql:
        return []
    terms = ql.split()
    ix = sys.modules.get('aitracker.tindex')
    term_sets = [ix.shortlist(prefix, [t]) for t in terms] if ix else []
    indexed = bool(term_sets) and all(ids is not None for ids in term_sets)

    def rows():
        for ws, aug_dir, folder in _scan_workspaces(kind):
            for uu, task, mt_file, filename in _iter_tasks(aug_dir, include_filename=True):
                yield ws, aug_dir, folder, uu, task, mt_file, filename

    if indexed:
        selected = []
        for row in rows():
            ws, aug_dir, folder, uu, task, mt_file, filename = row
            identity = filename[:-5] if filename.endswith('.json') else filename
            indexed_id = '%s%s:%s' % (prefix, ws, identity)
            # Use the file's indexed identity: a skipped file may name a different
            # UUID now and must still be scanned before emitting its real ID.
            # The fallback workspace title is read live, not stored in the index.
            title = _title_for(task, folder).lower()
            if all(t in title or indexed_id in ids for t, ids in zip(terms, term_sets)):
                selected.append(row)
        selected.sort(key=lambda r: _mtime_of(r[4], r[1]) or r[5], reverse=True)
        ix.note_search(True, len(selected) > 2000)
        records = selected[:2000]
    else:
        if ix:
            ix.note_search(False)
        records = rows()
    hits = []
    for ws, aug_dir, folder, uu, task, mt_file, filename in records:
        title = _title_for(task, folder)
        body = task.get("description") or ""
        tl, bl = title.lower(), body.lower()
        hay = tl + " " + bl
        if not all(t in hay for t in terms):
            continue
        title_match = all(t in tl for t in terms)
        in_query = bool(body) and all(t in bl for t in terms)
        count = sum(hay.count(t) for t in terms)
        if ql in bl:
            snippet = _window(body, ql)
        else:
            hit = next((t for t in terms if t in bl), None)
            snippet = _window(body, hit) if hit else ""
        gid = "%s%s:%s" % (prefix, ws, uu)
        hits.append({
            "id": gid, "project": os.path.basename(folder) if folder else "Augment",
            "title": title, "agent": False,
            "matches": count, "snippet": snippet, "inQuery": in_query,
            "titleMatch": title_match,
            "mtime": _mtime_of(task, aug_dir) or mt_file,
        })
        if not indexed and len(hits) >= limit:
            return hits
    return hits


class _AugmentExtBase(Provider):
    """Shared logic; the two concrete providers just carry (kind, prefix, src_label)."""
    kind = "vscode"        # overridden
    prefix = "augment-vscode:"
    src_label = "augment-vscode"

    def available(self):
        root = _ide_root(self.kind)
        return bool(root) and os.path.isdir(root)

    def list(self, limit=None):
        return _list(self.kind, self.prefix, self.src_label)

    def parse(self, sid):
        return _parse(self.kind, self.prefix, self.src_label, sid)

    def search(self, q):
        return _search(self.kind, self.prefix, self.src_label, q)

    def index_docs(self):
        # Enumerate names only: decoding the task belongs to the bounded extractor.
        root = _ide_root(self.kind)
        if not root or not os.path.isdir(root):
            return []
        docs = []
        for ws in os.listdir(root):
            tasks = _tasks_dir(os.path.join(root, ws, "Augment.vscode-augment"))
            if not os.path.isdir(tasks):
                continue
            for name in os.listdir(tasks):
                path = os.path.join(tasks, name)
                if os.path.isfile(path):
                    identity = name[:-5] if name.endswith('.json') else name
                    docs.append(("%s%s:%s" % (self.prefix, ws, identity), path))
        return docs

    def index_text(self, path, offset, ino, max_bytes, deadline):
        # Tasks are whole-file rewrites. Never index an identity we guessed wrong.
        if offset:
            return 0, [], True
        with open(path, "rb") as fh:
            st = os.fstat(fh.fileno())
            if ino and st.st_ino != ino:
                return 0, [], True
            if st.st_size > max_bytes or time.monotonic() >= deadline:
                return 0, [], False
            data = fh.read(max_bytes)
        task = json.loads(data)
        if not isinstance(task, dict):
            raise ValueError("not a task object")
        filename = os.path.basename(path)
        expected = filename[:-5] if filename.endswith('.json') else filename
        if (task.get("uuid") or filename) != expected:
            raise DirectScanRequired("task id differs from file name")
        if time.monotonic() >= deadline:
            return 0, [], False
        name = task.get("name") or ""
        description = task.get("description") or ""
        if not isinstance(name, str) or not isinstance(description, str):
            raise ValueError("invalid task text")
        name = name.strip()
        # The actual search substitutes a workspace title for this placeholder;
        # that live title must be considered separately when shortlisting.
        if name == "Current Task List":
            name = ""
        return len(data), [name, description], False


class AugmentVscodeProvider(_AugmentExtBase):
    kind = "vscode"
    prefix = "augment-vscode:"
    src_label = "augment-vscode"


class AugmentCursorProvider(_AugmentExtBase):
    kind = "cursor"
    prefix = "augment-cursor:"
    src_label = "augment-cursor"
