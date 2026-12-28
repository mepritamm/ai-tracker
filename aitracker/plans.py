"""Plan view: Claude Code's "plan for review" files, their revisions and status.

Read-only. Discovers `~/.claude/plans/<sid>-drafts/*.md` and the native
`*-of-<sid>.md` files, rebuilds their revision history from the transcript's
Write/Edit/MultiEdit/Bash calls plus the file-history backups the transcript
names, and derives the server-owned awaiting/replied/building status. The file
on disk is always the body (a plan edited outside any session wins); the
transcript only explains how it got there.

Policy lives here; providers only collect the raw events (claude.py) and the
seam attaches the result to the shared detail/list shapes (registry.py).
"""
import difflib
import importlib
import os
import re
import stat
import time

from . import config
from .util import _ts_epoch, is_tracker_line, path_ref

SID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
BACKUP_RE = re.compile(r"^[0-9a-f]{16}@v\d{1,6}$")
_DRAFT_DIR_RE = re.compile(r"^(" + SID_RE.pattern[1:-1] + r")-drafts$")
_NATIVE_RE = re.compile(r"^.+-of-(" + SID_RE.pattern[1:-1] + r")\.md$")
_HEREDOC_RE = re.compile(r"<<-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")
_REDIRECT_RE = re.compile(r"(>>?)\s*(\"[^\"]+\"|'[^']+'|[^\s;|&>]+)")
_TEE_RE = re.compile(r"\btee\s+(?:-[^\s]+\s+)*(\"[^\"]+\"|'[^']+'|[^\s;|&]+)")
_SED_INPLACE_RE = re.compile(r"(?:\bsed\s+-i\b|\bperl\s+(?:-[A-Za-z]+\s+)*-[A-Za-z]*i[A-Za-z]*\b)")
# Decision 1: `plan.md`, a name ending in a plan word, or an all-caps PLAN word.
_PLAN_WORD_RE = re.compile(r"(?:^|[-_.\s])plans?(?:[-_.]?v?\d+)?$", re.I)
_PLAN_CAPS_RE = re.compile(r"(?:^|[-_.\s])PLANS?(?=$|[-_.\s])")
_PLAN_CAMEL_RE = re.compile(r"[a-z0-9]Plans?(?:[-_.]?v?\d+)?$")

STATUS_LABELS = {"awaiting": "Awaiting your review", "replied": "You replied",
                 "building": "Being built", "unknown": "—"}
HANDBACK_PREFIX = "Another Claude session sent a message"

_INDEX_MEMO = {"sig": None, "val": {}}
_BODY_MEMO = {}
_BODY_MEMO_MAX = 128


def _plans_root():
    return os.path.abspath(config.PLANS)


def _under_root(path, root):
    try:
        p = os.path.abspath(path)
        r = os.path.abspath(root)
        return os.path.commonpath([p, r]) == r
    except (ValueError, OSError, TypeError):
        return False


def is_plan_path(path):
    """True for a `.md` at/under config.PLANS (a plan-mode draft/native file)."""
    return (isinstance(path, str) and path.endswith(".md")
            and _under_root(path, _plans_root()))


def is_plan_name(name):
    """True for a file name that IS a plan (decision 1): `plan.md`, a name ending in a
    plan word (`*-plan.md`, `*Plan.md`), or one carrying an all-caps `PLAN` word."""
    if not isinstance(name, str) or not name.endswith(".md"):
        return False
    stem = os.path.basename(name)[:-3]
    if _PLAN_CAPS_RE.search(stem):
        return True
    return bool(_PLAN_WORD_RE.search(stem) or _PLAN_CAMEL_RE.search(stem))


def resolve_target(path, cwd=None):
    """An absolute normalized path, or None. Relative paths need an absolute `cwd`.
    Never touches the disk."""
    if not isinstance(path, str) or not path:
        return None
    if os.path.isabs(path):
        return os.path.normpath(path)
    if isinstance(cwd, str) and os.path.isabs(cwd):
        return os.path.normpath(os.path.join(cwd, path))
    return None


def is_repo_plan_path(path):
    """True for a plan file the session wrote inside its repo: absolute, plan-named,
    outside config.PLANS and outside config.CLAUDE_HOME."""
    return (isinstance(path, str) and os.path.isabs(path)
            and is_plan_name(os.path.basename(path))
            and not _under_root(path, _plans_root())
            and not _under_root(path, config.CLAUDE_HOME))


def is_plan_target(path):
    """Every file a plan event may name (draft/native under PLANS, or a repo plan)."""
    return is_plan_path(path) or is_repo_plan_path(path)


def _regular(path, follow=False):
    """(mtime, size) for a regular file, or None. Symlinks are refused unless follow."""
    try:
        st = os.stat(path) if follow else os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return None
    return st.st_mtime, st.st_size


def _read_capped(path, cap=None):
    """Read a regular file ≤ cap bytes, never following a symlink. None on any refusal."""
    cap = config.PLAN_MAX_BYTES if cap is None else cap
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > cap:
            return None
        with os.fdopen(fd, "rb") as fh:
            fd = None
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return None
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def read_body(path, mtime=None, size=None):
    """The plan file's text (≤ PLAN_MAX_BYTES), memoized on (path, mtime, size)."""
    sig = _regular(path)
    if sig is None:
        return None
    if mtime is None or size is None:
        mtime, size = sig
    key = (path, mtime, size)
    if key in _BODY_MEMO:
        return _BODY_MEMO[key]
    body = _read_capped(path)
    if len(_BODY_MEMO) >= _BODY_MEMO_MAX:
        _BODY_MEMO.pop(next(iter(_BODY_MEMO)))
    _BODY_MEMO[key] = body
    return body


_REPO_MEMO = {"sig": None, "val": {}}


def _repo_index():
    """sid -> candidate for repo plan files the usage rollup recorded, or {}. Stats each
    recorded path (newest PLAN_REPO_MAX first), so an outside edit still moves the events
    counter; memoized on the rollup sequence plus every path's (mtime_ns, size)."""
    acc = _usage_acc()
    getter = getattr(acc, "plan_paths_by_session", None) if acc else None
    if getter is None:
        return {}
    try:
        by_session = getter() or {}
    except Exception:
        return {}
    pairs = []
    for sid, entries in by_session.items():
        if not isinstance(sid, str) or not isinstance(entries, (list, tuple)):
            continue
        for entry in entries:
            if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                path, at = entry[0], entry[1]
                if isinstance(path, str) and is_repo_plan_path(path):
                    try:
                        at = float(at or 0)
                    except (TypeError, ValueError):
                        at = 0.0
                    pairs.append((sid, path, at))
    pairs.sort(key=lambda p: -p[2])
    pairs = pairs[:config.PLAN_REPO_MAX]
    sig = [("seq", getattr(acc, "PLANS_SEQ", None))]
    for sid, path, at in pairs:
        try:
            st = os.lstat(path)
            stat_sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            stat_sig = None
        sig.append((sid, path, at, stat_sig))
    sig = tuple(sig)
    if _REPO_MEMO["sig"] == sig:
        return {k: dict(v) for k, v in _REPO_MEMO["val"].items()}
    out = {}
    for sid, path, at in pairs:
        cand = _candidate(path, at, "repo")
        if not cand or not cand.get("exists"):
            continue                        # the index lists files still on disk
        cur = out.get(sid)
        if cur is None or (cand["at"], cand["mtime"]) > (cur["at"], cur["mtime"]):
            out[sid] = cand
    _REPO_MEMO["sig"] = sig
    _REPO_MEMO["val"] = {k: dict(v) for k, v in out.items()}
    return {k: dict(v) for k, v in out.items()}


def index():
    """sid -> {path, kind, mtime, size, at} for every plan file, memoized on the dir tree
    and the rollup's recorded repo plans."""
    root = _plans_root()
    entries = []
    try:
        with os.scandir(root) as it:
            entries = list(it)
    except OSError:
        entries = []
    sig = [root]
    for e in entries:
        try:
            if e.is_symlink():
                continue
            st = e.stat(follow_symlinks=False)
        except OSError:
            continue
        sig.append((e.name, st.st_mtime_ns, st.st_size, stat.S_ISDIR(st.st_mode)))
        if stat.S_ISDIR(st.st_mode) and _DRAFT_DIR_RE.match(e.name):
            try:
                with os.scandir(e.path) as kit:
                    kids = list(kit)
            except OSError:
                kids = []
            for k in kids:
                try:
                    if k.is_symlink():
                        continue
                    kst = k.stat(follow_symlinks=False)
                except OSError:
                    continue
                sig.append((e.name, k.name, kst.st_mtime_ns, kst.st_size))
    repo = _repo_index()
    # The rollup's repo candidates are part of the memo key: an outside edit to one of
    # them must be visible on the next call without a rollup bump.
    sig.extend(sorted((sid, e.get("path"), e.get("at"), e.get("mtime"), e.get("size"))
                      for sid, e in repo.items()))
    sig = tuple(sig)
    if _INDEX_MEMO["sig"] == sig:
        return {k: dict(v) for k, v in _INDEX_MEMO["val"].items()}
    out = {}
    for e in entries:
        try:
            if e.is_symlink():
                continue
            st = e.stat(follow_symlinks=False)
        except OSError:
            continue
        if stat.S_ISDIR(st.st_mode):
            m = _DRAFT_DIR_RE.match(e.name)
            if not m:
                continue
            best = None
            try:
                with os.scandir(e.path) as kit:
                    kids = list(kit)
            except OSError:
                kids = []
            for k in kids:
                if not k.name.endswith(".md"):
                    continue
                try:
                    if k.is_symlink():
                        continue
                    kst = k.stat(follow_symlinks=False)
                except OSError:
                    continue
                if not stat.S_ISREG(kst.st_mode) or kst.st_size > config.PLAN_MAX_BYTES:
                    continue
                if best is None or kst.st_mtime > best[0]:
                    best = (kst.st_mtime, kst.st_size, k.path)
            if best:
                out[m.group(1)] = {"path": best[2], "kind": "draft",
                                   "mtime": best[0], "size": best[1],
                                   "at": best[0], "exists": True}
        elif stat.S_ISREG(st.st_mode) and e.name.endswith(".md") \
                and st.st_size <= config.PLAN_MAX_BYTES:
            m = _NATIVE_RE.match(e.name)
            if not m:
                continue
            sid = m.group(1)
            cur = out.get(sid)
            if cur is None or st.st_mtime > cur["mtime"]:
                out[sid] = {"path": e.path, "kind": "native",
                            "mtime": st.st_mtime, "size": st.st_size,
                            "at": st.st_mtime, "exists": True}
    # A repo plan a session wrote (from the usage rollup) competes with a draft/native
    # file: the newest-written one is the session's plan (decision 3).
    cands = {sid: [ent] for sid, ent in out.items()}
    for sid, ent in repo.items():
        cands.setdefault(sid, []).append(ent)
    out = {}
    for sid, lst in cands.items():
        ent = _pick(lst)
        if ent is not None:
            e = dict(ent)
            e.pop("exists", None)
            out[sid] = e
    _INDEX_MEMO["sig"] = sig
    _INDEX_MEMO["val"] = {k: dict(v) for k, v in out.items()}
    return {k: dict(v) for k, v in out.items()}


def _unquote(s):
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        return s[1:-1]
    return s


def _bash_plan_write(command, cwd=None):
    """(path, body|None, append) for a `cat >/>> plan <<'EOF' …`, `tee plan`, or a
    `sed -i`/`perl -pi` edit of a plan, else None. Relative targets resolve against
    `cwd` only when the command does not `cd` (its own `cd` could move the base)."""
    if not isinstance(command, str):
        return None
    base = None if re.search(r"(?:^|[;&|]\s*)cd\s", command) else cwd
    lines = command.split("\n")
    # A redirect inside a heredoc BODY is text, not a write: skip body lines up to the tag.
    in_body = set()
    end = -1
    for i, line in enumerate(lines):
        if i <= end:
            in_body.add(i)
            continue
        hm = _HEREDOC_RE.search(line)
        if not hm:
            continue
        tag = hm.group(2)
        strip_tabs = "<<-" in line[hm.start():hm.start() + 4]
        for j in range(i + 1, len(lines)):
            in_body.add(j)
            probe = lines[j].lstrip("\t") if strip_tabs else lines[j]
            if probe.strip() == tag:
                end = j
                break
        else:
            end = len(lines) - 1
    for i, line in enumerate(lines):
        if i in in_body:
            continue
        hm = _HEREDOC_RE.search(line)
        cands, append = [], False
        m = _REDIRECT_RE.search(line)
        if m:
            append = m.group(1) == ">>"
            cands.append(_unquote(m.group(2)))
        m = _TEE_RE.search(line)
        if m:
            cands.append(_unquote(m.group(1)))
        target = next((r for r in (resolve_target(c, base) for c in cands)
                       if r and is_plan_target(r)), None)
        if not target:
            continue
        if not hm:
            return target, None, append    # a write we can't read (`tee`, `>>`, `> file`)
        tag = hm.group(2)
        strip_tabs = "<<-" in line[hm.start():hm.start() + 4]
        body_lines = []
        for nxt in lines[i + 1:]:
            probe = nxt.lstrip("\t") if strip_tabs else nxt
            if probe.strip() == tag:
                break
            body_lines.append(probe)
        body = "\n".join(body_lines)
        if body_lines:
            body += "\n"
        return target, body, append
    # An in-place edit counts only within the segment that runs sed/perl -i; a plan
    # merely read in a later `&&`/`;`/`|` segment is not its target.
    for seg in re.split(r"&&|\|\||[;|\n]", command):
        if not _SED_INPLACE_RE.search(seg):
            continue
        for tok in re.findall(r"[^\s;|&]+", seg):
            r = resolve_target(_unquote(tok), base)
            if r and is_plan_target(r):
                return r, None, False
    return None


def plan_event(tool, inp, ts, by="session", agent=None, cwd=None):
    """The ONE recogniser for a plan write, called by the main pass and parse_agents."""
    if not isinstance(inp, dict):
        return None
    if tool == "Write":
        fp = resolve_target(inp.get("file_path"), cwd)
        if not fp or not is_plan_target(fp):
            return None
        body = inp.get("content")
        return {"t": ts, "tool": "Write", "path": fp, "by": by, "agent": agent,
                "body": body if isinstance(body, str) else None, "old": None, "new": None,
                "edits": None, "append": False}
    if tool in ("Edit", "MultiEdit"):
        fp = resolve_target(inp.get("file_path"), cwd)
        if not fp or not is_plan_target(fp):
            return None
        if tool == "Edit":
            old, new = inp.get("old_string"), inp.get("new_string")
            edits = [(old, new)] if isinstance(old, str) and isinstance(new, str) else None
        else:
            raw = inp.get("edits")
            pairs = []
            if isinstance(raw, list):
                for e in raw:
                    if isinstance(e, dict) and isinstance(e.get("old_string"), str) \
                            and isinstance(e.get("new_string"), str):
                        pairs.append((e["old_string"], e["new_string"]))
            edits = pairs or None
        return {"t": ts, "tool": tool, "path": fp, "by": by, "agent": agent,
                "body": None, "old": None, "new": None, "edits": edits, "append": False}
    if tool == "Bash":
        hit = _bash_plan_write(inp.get("command"), cwd)
        if not hit:
            return None
        path, body, append = hit
        return {"t": ts, "tool": "Bash", "path": path, "by": by, "agent": agent,
                "body": body, "old": None, "new": None, "edits": None, "append": append}
    return None


def plan_target(tool, inp, cwd=None):
    """The resolved absolute repo-plan path a tool call writes, or None. The usage
    rollup's entry point: same recogniser, no duplicate parser."""
    ev = plan_event(tool, inp, "", cwd=cwd)
    path = (ev or {}).get("path")
    return path if is_repo_plan_path(path) else None


def _backup_path(path, b, cwd):
    """The absolute path a file-history entry names. Repo entries key by a RELATIVE
    `trackingPath` and carry the absolute `realParentDir`; file-history lines have no
    cwd, so `cwd` is only the last fallback."""
    rp = resolve_target(path, None)
    if rp is None:
        parent = b.get("realParentDir")
        if isinstance(path, str) and isinstance(parent, str) and os.path.isabs(parent):
            rp = os.path.normpath(os.path.join(parent, os.path.basename(path)))
        else:
            rp = resolve_target(path, cwd)
    return rp


def backup_events(o, cwd=None):
    """file-history snapshot/delta line -> the plan backups it names (see plan §1.3)."""
    if not isinstance(o, dict):
        return []
    typ = o.get("type")
    items = []
    if typ == "file-history-snapshot":
        snap = o.get("snapshot")
        tracked = snap.get("trackedFileBackups") if isinstance(snap, dict) else None
        if isinstance(tracked, dict):
            items = [(p, b) for p, b in tracked.items()]
    elif typ == "file-history-delta":
        items = [(o.get("trackingPath"), o.get("backup"))]
    out = []
    for path, b in items:
        if not isinstance(b, dict):
            continue
        rp = _backup_path(path, b, cwd)
        if not rp or not is_plan_target(rp):
            continue
        name = b.get("backupFileName")
        if not isinstance(name, str) or not BACKUP_RE.match(name):
            continue                      # v1 has null: the file was new, no backup
        t = b.get("backupTime")
        if not isinstance(t, str) or not t:
            t = o.get("timestamp") if isinstance(o.get("timestamp"), str) else ""
        version = b.get("version")
        out.append({"t": t, "path": rp, "file": name,
                    "version": version if isinstance(version, int) else None})
    return out


def read_backup(sid, name):
    """A named file-history backup's text; sid/name re-validated, no symlink, ≤ cap."""
    if not isinstance(sid, str) or not SID_RE.match(sid):
        return None
    if not isinstance(name, str) or not BACKUP_RE.match(name):
        return None
    path = os.path.join(config.FILE_HISTORY, sid, name)
    if not _under_root(path, config.FILE_HISTORY):
        return None
    # O_NOFOLLOW guards only the leaf: a symlinked `<sid>/` directory would still be followed.
    if os.path.realpath(os.path.dirname(path)) != os.path.join(
            os.path.realpath(config.FILE_HISTORY), sid):
        return None
    sig = _regular(path)
    if sig is None:
        return None
    key = (path, sig[0], sig[1])
    if key in _BODY_MEMO:
        return _BODY_MEMO[key]
    body = _read_capped(path)
    if len(_BODY_MEMO) >= _BODY_MEMO_MAX:
        _BODY_MEMO.pop(next(iter(_BODY_MEMO)))
    _BODY_MEMO[key] = body
    return body


def _human_text(text):
    return (isinstance(text, str) and bool(text)
            and not is_tracker_line(text)
            and not text.startswith(HANDBACK_PREFIX)
            and not text.startswith("<"))


def is_human_reply(req):
    """Only a prompt the user TYPED counts: not a tracker note, a subagent hand-back,
    or a `<...>` injected line. Accepts a request dict or a bare string."""
    if isinstance(req, str):
        return _human_text(req)
    if not isinstance(req, dict) or req.get("from_tracker"):
        return False
    return _human_text(req.get("text"))


def plan_status(plan_at, last_reply_at, work_after):
    """(status, label) — pure. plan_at/last_reply_at are epoch seconds (0/None = none)."""
    if not last_reply_at or (plan_at or 0) > last_reply_at:
        return "awaiting", STATUS_LABELS["awaiting"]
    if work_after:
        return "building", STATUS_LABELS["building"]
    return "replied", STATUS_LABELS["replied"]


def _apply_edits(prev, edits):
    if prev is None or not edits:
        return None
    body = prev
    for old, new in edits:
        if body.count(old) != 1:
            return None
        body = body.replace(old, new, 1)
    return body


def _merged(events, backups, sid=None):
    """Events + backups in time order, each with its reconstructed `_body` (or None).
    Bodies chain PER PATH: a revision of plan B is never diffed against plan A, and a
    `>>` append extends only its own file's previous body."""
    items = []
    for e in events or []:
        if isinstance(e, dict) and isinstance(e.get("path"), str):
            items.append(("event", _ts_epoch(e.get("t")), e))
    seen_backups = set()
    for b in backups or []:
        if isinstance(b, dict) and isinstance(b.get("path"), str):
            # Every later snapshot repeats the same trackedFileBackups entry.
            key = (b.get("path"), b.get("file"))
            if key in seen_backups:
                continue
            seen_backups.add(key)
            items.append(("backup", _ts_epoch(b.get("t")), b))
    items.sort(key=lambda x: x[1])          # stable: transcript order breaks equal timestamps
    out = []
    prev_by_path = {}
    for kind, _ep, raw in items:
        path = raw.get("path")
        prev = prev_by_path.get(path)
        if kind == "event":
            ev = dict(raw)
            tool = ev.get("tool")
            if tool == "Write" or tool == "Bash":
                body = ev.get("body") if isinstance(ev.get("body"), str) else None
                if ev.get("append"):
                    body = (prev + body) if isinstance(prev, str) and body is not None else None
            else:
                body = _apply_edits(prev, ev.get("edits"))
            ev["_body"] = body
        else:
            body = read_backup_from(raw, sid)
            if body is not None and body == prev:
                continue                    # a snapshot of what we already have
            ev = {"t": raw.get("t"), "tool": "backup", "path": path,
                  "by": "outside", "agent": None, "_body": body}
        ev["_prev"] = prev
        out.append(ev)
        prev_by_path[path] = body
    return out


def read_backup_from(raw, sid=None):
    """read_backup for a backup_events entry. A draft/native path names its sid; a repo
    path has no sid in it, so the session's own sid is used."""
    path = raw.get("path") or ""
    name = raw.get("file")
    if is_plan_path(path):
        parent = os.path.basename(os.path.dirname(path))
        m = _DRAFT_DIR_RE.match(parent)
        sid = m.group(1) if m else ""
        if not sid:
            m = _NATIVE_RE.match(os.path.basename(path))
            sid = m.group(1) if m else ""
    return read_backup(sid if isinstance(sid, str) else "", name)


def _diff_lines(a, b):
    return list(difflib.unified_diff((a or "").splitlines(), (b or "").splitlines(),
                                     fromfile="before", tofile="after", n=3))


def _counts(a, b):
    added = removed = 0
    for ln in _diff_lines(a, b):
        if ln.startswith("+++") or ln.startswith("---"):
            continue
        if ln.startswith("+"):
            added += 1
        elif ln.startswith("-"):
            removed += 1
    return added, removed


def _title(body, path):
    for ln in (body or "").splitlines():
        if ln.startswith("# "):
            t = ln[2:].strip()
            if t:
                return t[:300]
    return os.path.splitext(os.path.basename(path))[0]


def _revisions(merged):
    # Trim BEFORE diffing: difflib runs per kept revision, never over the whole history.
    if len(merged) > config.PLAN_MAX_REVISIONS:
        merged = merged[-config.PLAN_MAX_REVISIONS:]
    revs = []
    for ev in merged:
        body = ev.get("_body")
        prev = ev.get("_prev")
        added = removed = 0
        if body is not None:
            added, removed = _counts(prev, body)
        revs.append({"n": len(revs) + 1, "t": ev.get("t") or "", "tool": ev.get("tool"),
                     "by": ev.get("by") or "session", "agent": ev.get("agent"),
                     "added": added, "removed": removed, "has_body": body is not None,
                     "path": ev.get("path")})
    return revs


def _last_reply_at(requests):
    best = 0.0
    for r in requests or []:
        if is_human_reply(r):
            best = max(best, _ts_epoch(r.get("t") if isinstance(r, dict) else ""))
    return best


def _work_after(files, reply_at, exclude=()):
    if not reply_at:
        return False
    skip = set(exclude or ())
    for f in files or []:
        if not isinstance(f, dict):
            continue
        p = f.get("path")
        if not isinstance(p, str) or p in skip or _under_root(p, _plans_root()):
            continue
        if not os.path.isabs(p):
            rel = os.sep + os.path.normpath(p)
            if any(isinstance(x, str) and x.endswith(rel) for x in skip):
                continue                 # the same plan, recorded as a relative path
        if _ts_epoch(f.get("last")) > reply_at:
            return True
    return False


def _candidate(path, at, kind):
    """A plan-file candidate for one session. None for a symlink, a non-regular file or
    one over the cap (refused outright); `exists: False` only when it is simply gone."""
    if not isinstance(path, str) or not os.path.isabs(path):
        return None
    # The string check in is_repo_plan_path misses a symlinked parent that points into
    # ~/.claude; refuse on the real parent directory too.
    if _under_root(os.path.realpath(os.path.dirname(path)),
                   os.path.realpath(config.CLAUDE_HOME)):
        return None
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return {"path": path, "kind": kind, "mtime": 0.0, "size": 0,
                "at": at or 0.0, "exists": False}
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode) or st.st_size > config.PLAN_MAX_BYTES:
        return None
    return {"path": path, "kind": kind, "mtime": st.st_mtime, "size": st.st_size,
            "at": at or st.st_mtime, "exists": True}


def _pick(cands):
    """The newest-written candidate: (at, mtime), so a checkout touching mtimes cannot
    reorder plans."""
    best = None
    for c in cands or []:
        if not isinstance(c, dict):
            continue
        if best is None or ((c.get("at") or 0.0), (c.get("mtime") or 0.0)) > \
                ((best.get("at") or 0.0), (best.get("mtime") or 0.0)):
            best = c
    return best


def build(sid, events, backups, requests, files, idx=None):
    """The detail `plan` dict for one session, or None when it has no plan file."""
    idx = index() if idx is None else idx
    cands = [dict(idx[sid])] if sid in idx else []
    # A repo plan is only knowable from the transcript: take it from the events we were
    # handed, so the detail view needs no rollup and has no lag.
    last_write = {}
    for ev in events or []:
        if isinstance(ev, dict) and isinstance(ev.get("path"), str):
            last_write[ev["path"]] = max(last_write.get(ev["path"], 0.0),
                                         _ts_epoch(ev.get("t")))
    for ev in backups or []:
        if isinstance(ev, dict) and isinstance(ev.get("path"), str):
            last_write.setdefault(ev["path"], 0.0)
    for path in last_write:
        if is_repo_plan_path(path):
            c = _candidate(path, last_write[path], "repo")
            if c is not None:
                cands.append(c)
    merged = _merged(events, backups, sid)
    # A gone candidate with no rebuildable body cannot be shown; drop it so a readable
    # draft/repo file wins instead of the row opening empty.
    body_paths = {m.get("path") for m in merged if m.get("_body") is not None}
    cands = [c for c in cands if c.get("exists", True) or c.get("path") in body_paths]
    ent = _pick(cands)
    if not ent:
        return None
    exists = ent.get("exists", True)
    body = read_body(ent["path"], ent.get("mtime"), ent.get("size")) if exists else None
    if exists and body is None:
        body = ""
    revs = _revisions(merged)
    path_revs = [m for m in merged if m.get("path") == ent["path"]]
    # Only the NEWEST revision's body can say the file matches: an older one would flag an
    # unresolvable later Edit (e.g. replace_all) as an outside edit.
    newest_body = path_revs[-1].get("_body") if path_revs else None
    last_rev_ep = max([_ts_epoch(ev.get("t")) for ev in path_revs] or [0.0])
    file_missing = False
    edited_outside = False
    if not exists:
        if newest_body is None:
            return None                     # gone, and no transcript text to fall back to
        file_missing = True
        body = newest_body
        updated_at = last_rev_ep or ent.get("at") or 0.0
    else:
        updated_at = ent.get("mtime")
        if newest_body is not None:
            edited_outside = body != newest_body
        elif path_revs and (ent.get("mtime") or 0) > last_rev_ep + 2.0:
            # No transcript-derived body to compare (e.g. an Edit whose `old` didn't
            # match): the file was written after the last revision we can explain. The
            # 2 s slack is the normal gap between a Write's transcript timestamp and the
            # file's mtime (measured 1.3 s on a real session).
            edited_outside = True
    plan_at = max((ent.get("mtime") or 0.0) if exists else (updated_at or 0.0), last_rev_ep)
    reply_at = _last_reply_at(requests)
    st, label = plans_status(plan_at, reply_at,
                             _work_after(files, reply_at, {c["path"] for c in cands}))
    return {
        "path": ent["path"],
        "ref": path_ref(sid, "plan", ent["path"]),
        "kind": ent["kind"],
        "title": _title(body, ent["path"]),
        "body": body,
        "truncated": False,
        "updated_at": updated_at,
        "status": st,
        "status_label": label,
        "revisions": revs,
        "edited_outside": edited_outside,
        "edited_outside_at": updated_at if edited_outside else None,
        "file_missing": file_missing,
    }


def revision(sid, n, events, backups):
    """One revision's body + unified diff vs the previous, or None when out of range."""
    merged = _merged(events, backups, sid)
    revs = _revisions(merged)
    if n < 1 or n > len(revs):
        return None
    # _revisions keeps the newest PLAN_MAX_REVISIONS and renumbers from 1.
    ev = merged[len(merged) - len(revs) + (n - 1)]
    body = ev.get("_body")
    prev = ev.get("_prev")
    diff = None
    if body is not None and prev is not None:
        lines = _diff_lines(prev, body)
        diff = "\n".join(lines[:config.PLAN_DIFF_LINES])
    r = revs[n - 1]
    return {"n": r["n"], "t": r["t"], "tool": r["tool"], "by": r["by"],
            "body": body, "diff": diff}


def row(sid, idx, seen_at, last_reply_at, tail_first, last_edit_at):
    """The list-row `plan` shape, or None. Cheap: file mtime only, no revision scan."""
    ent = (idx or {}).get(sid)
    if not ent:
        return None
    plan_at = ent["mtime"] or 0.0
    if last_reply_at:
        st, label = plans_status(plan_at, last_reply_at, bool(last_edit_at and last_edit_at > last_reply_at))
    elif tail_first and tail_first > plan_at:
        st, label = "unknown", STATUS_LABELS["unknown"]
    else:
        st, label = "awaiting", STATUS_LABELS["awaiting"]
    try:
        unread = bool(plan_at > float(seen_at or 0))
    except (TypeError, ValueError):
        unread = False
    return {"at": plan_at, "unread": unread, "status": st, "status_label": label,
            "ref": path_ref(sid, "plan", ent["path"])}


def _day(s, end=False):
    """YYYY-MM-DD (local) -> epoch; malformed -> None. `end` makes it inclusive."""
    if not isinstance(s, str) or not re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return None
    try:
        t = time.mktime(time.strptime(s, "%Y-%m-%d"))
    except (ValueError, OverflowError):
        return None
    return t + (86400 - 1e-6 if end else 0)


_REG = {}


def _registered(name):
    fn = _REG.get(name)
    if fn is not None:
        return fn
    # Package callers that never imported the server (unit tests, scripts) still
    # work; the standalone bundle is always registered by server.py at startup.
    return getattr(importlib.import_module(".registry", __package__), name)


def _all_sessions():
    return _registered("all_sessions")()


def _parse_any(sid):
    return _registered("parse_any")(sid)


def _plan_events(sid):
    return _registered("plan_events")(sid)


def _usage_acc():
    """The usage rollup module, or None where it is absent (the standalone bundle). Loaded
    lazily so importing plans never requires the SQLite cache module."""
    try:
        return importlib.import_module(".usage_acc", __package__)
    except Exception:
        return None


def list_plans(status_f="", project="", q="", date_from="", date_to="", offset=0, limit=100):
    """Paged cross-session plan index (plan §3.1)."""
    idx = index()
    rows = _all_sessions()
    by_id = {r.get("id"): r for r in rows if isinstance(r, dict)}
    now = time.time()
    q = (q or "").strip().lower()
    lo, hi = _day(date_from), _day(date_to, end=True)
    built = []
    for sid, ent in idx.items():
        r = by_id.get(sid)
        body = read_body(ent["path"], ent["mtime"], ent["size"]) if q else None
        title = (r.get("title") if r else "") or _title(body or "", ent["path"])
        if q and q not in (title + " " + (body or "")).lower():
            continue
        if lo is not None and (ent["mtime"] or 0) < lo:
            continue
        if hi is not None and (ent["mtime"] or 0) > hi:
            continue
        if r and isinstance(r.get("plan"), dict):
            st = r["plan"].get("status") or "unknown"
            label = r["plan"].get("status_label") or STATUS_LABELS.get(st, "—")
            unread = bool(r["plan"].get("unread"))
        else:
            st, label, unread = "unknown", STATUS_LABELS["unknown"], False
        built.append({
            "sid": sid,
            "title": title,
            "project": (r.get("project") or "") if r else "",
            "cwd": (r.get("cwd") or "") if r else "",
            "path": ent["path"],
            "ref": path_ref(sid, "plan", ent["path"]),
            "kind": ent["kind"],
            "updated_at": ent["mtime"],
            "status": st,
            "status_label": label,
            "revisions": None,
            "live": bool(r and (now - (r.get("mtime") or 0)) < config.LIVE_WINDOW),
            "unread": unread,
        })
    projects = sorted({b["project"] for b in built if b["project"]})
    scoped = [b for b in built if not project or b["project"] == project]
    status_counts = {"awaiting": 0, "replied": 0, "building": 0, "unknown": 0, "all": len(scoped)}
    for b in scoped:
        status_counts[b["status"]] = status_counts.get(b["status"], 0) + 1
    if status_f and status_f != "all":
        scoped = [b for b in scoped if b["status"] == status_f]
    scoped.sort(key=lambda b: (-(b["updated_at"] or 0), b["sid"]))
    total = len(scoped)
    page = scoped[offset:offset + limit]
    nxt = offset + len(page)
    return {"plans": page, "total": total, "offset": offset,
            "next_offset": nxt if nxt < total else None,
            "counts": status_counts, "projects": projects, "now": now, "totals": counts()}


def list_artifacts(project="", q="", date_from="", date_to="", offset=0, limit=100):
    """Paged cross-session artifact index: one row per session (decision 5), joined to the
    list rows for title/project/cwd/live. Reads the usage rollup, never a transcript."""
    acc = _usage_acc()
    by_session, totals = acc.artifacts_by_session(config.PLAN_ARTIFACTS_ROW) if acc else ({}, {})
    rows = _all_sessions()
    by_id = {r.get("id"): r for r in rows if isinstance(r, dict)}
    now = time.time()
    q = (q or "").strip().lower()
    lo, hi = _day(date_from), _day(date_to, end=True)
    idx = index()
    built = []
    for sid, entries in by_session.items():
        r = by_id.get(sid)
        title = ((r.get("title") if r else "") or (entries[0].get("title") if entries else "") or "")
        if q:
            haystack = title + " " + " ".join(e.get("title") or "" for e in entries)
            if q not in haystack.lower():
                continue
        updated_at = _ts_epoch(entries[0].get("at")) if entries else 0.0
        if lo is not None and updated_at < lo:
            continue
        if hi is not None and updated_at > hi:
            continue
        built.append({
            "sid": sid,
            "title": title,
            "project": (r.get("project") or "") if r else "",
            "cwd": (r.get("cwd") or "") if r else "",
            "live": bool(r and (now - (r.get("mtime") or 0)) < config.LIVE_WINDOW),
            "updated_at": updated_at,
            "artifacts": entries,
            "artifacts_n": totals.get(sid, len(entries)),
            "has_plan": sid in idx,
        })
    projects = sorted({b["project"] for b in built if b["project"]})
    scoped = [b for b in built if not project or b["project"] == project]
    scoped.sort(key=lambda b: (-(b["updated_at"] or 0), b["sid"]))
    total = len(scoped)
    page = scoped[offset:offset + limit]
    nxt = offset + len(page)
    st = acc.status() if acc else {}
    pct = st.get("built_pct") or 0
    ready = st.get("state") in ("ready", "stale")
    note = "" if ready else "Artifact index building, %d%%" % pct
    return {"artifacts": page, "total": total, "offset": offset,
            "next_offset": nxt if nxt < total else None,
            "projects": projects, "now": now, "note": note, "totals": counts()}


def _rollup_artifacts(sid):
    """One session's artifacts from the rollup (for a pruned transcript / an artifact-only sid)."""
    acc = _usage_acc()
    if not acc:
        return []
    by_session, _ = acc.artifacts_by_session(config.PLAN_ARTIFACTS_ROW)
    return by_session.get(sid, [])


def counts():
    """The server-owned totals for the Plans pill (decision 6): every plan file plus every
    distinct artifact, or plans only while the artifact index is still building."""
    acc = _usage_acc()
    plans_n = len(index())
    st = acc.status() if acc else {}
    pct = st.get("built_pct") or 0
    artifacts_n = acc.artifact_count() if acc else 0
    ready = st.get("state") in ("ready", "stale")
    return {"plans": plans_n, "artifacts": artifacts_n, "artifacts_ready": ready,
            "built_pct": pct, "total": (plans_n + artifacts_n) if ready else plans_n}


def get_plans(h, p):
    try:
        from urllib.parse import parse_qs
        qs = parse_qs(p.query)
        try:
            off = max(0, int(qs.get("offset", ["0"])[0]))
        except (TypeError, ValueError):
            off = 0
        try:
            lim = int(qs.get("limit", [str(config.PLANS_PAGE)])[0])
        except (TypeError, ValueError):
            lim = config.PLANS_PAGE
        lim = min(config.PLANS_PAGE, max(1, lim))
        data = list_plans(qs.get("status", [""])[0], qs.get("project", [""])[0],
                          qs.get("q", [""])[0], qs.get("from", [""])[0],
                          qs.get("to", [""])[0], off, lim)
        h._json(data, 200)
    except Exception as e:
        import traceback
        traceback.print_exc()
        h._json({"error": str(e)}, 500)


def get_plan(h, p):
    try:
        from urllib.parse import parse_qs
        qs = parse_qs(p.query)
        sid = qs.get("id", [""])[0]
        if not SID_RE.match(sid or ""):
            h._json({"error": "bad id"}, 400)
            return
        rev = qs.get("rev", [None])[0]
        if rev is None:
            data = _parse_any(sid)
            if not data:
                # The plan file (or an artifact rollup row) can outlive its transcript
                # (Claude prunes old sessions): serve what is still on disk.
                idx = index()
                arts = _rollup_artifacts(sid)
                if sid not in idx and not arts:
                    h._json({"error": "session not found", "id": sid}, 404)
                    return
                h._json({"plan": build(sid, [], [], [], [], idx) if sid in idx else None,
                         "artifacts": arts}, 200)
                return
            h._json({"plan": data.get("plan"), "artifacts": data.get("artifacts") or []}, 200)
            return
        try:
            n = int(rev)
        except (TypeError, ValueError):
            h._json({"error": "bad rev"}, 400)
            return
        events, backups = _plan_events(sid)
        r = revision(sid, n, events, backups)
        if r is None:
            h._json({"error": "revision not found", "id": sid, "rev": n}, 404)
            return
        h._json(r, 200)
    except Exception as e:
        import traceback
        traceback.print_exc()
        h._json({"error": str(e)}, 500)


def get_artifacts(h, p):
    try:
        from urllib.parse import parse_qs
        qs = parse_qs(p.query)
        try:
            off = max(0, int(qs.get("offset", ["0"])[0]))
        except (TypeError, ValueError):
            off = 0
        try:
            lim = int(qs.get("limit", [str(config.PLANS_PAGE)])[0])
        except (TypeError, ValueError):
            lim = config.PLANS_PAGE
        lim = min(config.PLANS_PAGE, max(1, lim))
        data = list_artifacts(qs.get("project", [""])[0], qs.get("q", [""])[0],
                             qs.get("from", [""])[0], qs.get("to", [""])[0], off, lim)
        h._json(data, 200)
    except Exception as e:
        import traceback
        traceback.print_exc()
        h._json({"error": str(e)}, 500)


def get_plans_counts(h, p):
    try:
        h._json(counts(), 200)
    except Exception as e:
        import traceback
        traceback.print_exc()
        h._json({"error": str(e)}, 500)


def register(extra_get, all_sessions_fn=None, parse_any_fn=None, plan_events_fn=None):
    """Mount the read-only routes. Called from server.py after EXTRA_GET exists.

    The registry functions are passed in (not imported here) so the standalone
    bundle, which has no package to import relatively, can call them too.
    """
    _REG["all_sessions"] = all_sessions_fn
    _REG["parse_any"] = parse_any_fn
    _REG["plan_events"] = plan_events_fn
    extra_get["/api/plans"] = get_plans
    extra_get["/api/plan"] = get_plan
    extra_get["/api/artifacts"] = get_artifacts
    extra_get["/api/plans/counts"] = get_plans_counts


# scripts/bundle.py flattens every module into one namespace and strips imports;
# these aliases keep the cross-module calls resolvable in the standalone file.
status = plan_status          # package API (plans.status); the bundle keeps one `def status`
plans_index = index
plans_row = row
plans_build = build
plans_status = plan_status
plans_plan_event = plan_event
plans_backup_events = backup_events
plans_is_plan_path = is_plan_path
plans_is_plan_target = is_plan_target
plans_resolve_target = resolve_target
plans_plan_target = plan_target
plans_is_repo_plan_path = is_repo_plan_path
plans_is_plan_name = is_plan_name
plans_is_human_reply = is_human_reply
plans_list_plans = list_plans
plans_list_artifacts = list_artifacts
plans_read_body = read_body
plans_counts = counts
plans_get_artifacts = get_artifacts
plans_get_plans_counts = get_plans_counts
_plans_index = index
_plans_row = row
_plans_register = register