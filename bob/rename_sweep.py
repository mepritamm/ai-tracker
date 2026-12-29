"""Read-only stale-name check + guarded sweep of pre-rename leftovers.

The CHECK half walks a fixed inventory of exact paths (never a substring of a
path) and classifies each finding as auto (app-owned, removable), update
(app-owned state pointers), user (report-only, with the exact command) or keep
(compatibility items that must stay). It uses lstat/listdir/readlink and bounded
reads only: no subprocess, no socket, no writes. The SWEEP half acts only on
the auto/update items a check returned, re-lstats each one first, and reuses the
existing migration/scheduler/model guards rather than growing a second set.

Every path this module may touch is built by default_roots() into Roots; the
classifiers and actions only ever see roots.*. No file text, env value or URL
userinfo is ever stored in an item, the report or a log line: paths, line
numbers, key names and counts only.
"""
import fnmatch
import os
import plistlib
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
from functools import wraps

from . import config, store

SWEEP_VERSION = 1
CLASSES = ("auto", "update", "user", "keep")
CHECK_TTL = 300
FAIL_LIMIT = 3

_OLD_HEADER = b'"""AI Session Tracker \xe2\x80\x94 standalone single-file build'
_KNOWN_ENV = frozenset("""AUTH PROFILE_PASS TERM_TAB_HOSTS TERMINAL TERM_RENDERER
MAX_TERMS PENDING_INTERVAL PENDING_CLEAN TERM_IDLE_TTL_MIN SNAPSHOT_TTL_MIN TUNNEL_READONLY
TERM_APP TERM_ALLOW SERVICE_PID NO_BROWSER SCHEDULER_AUTOINSTALL RENAME_SWEEP NO_AUTOINSTALL
LOG_STAMP""".split())
_SKILLS = (("tracker-gap", "bob-gap"),
           ("tracker-push", "bob-push"),
           ("tracker-add-contributor", "bob-add-contributor"))
_LOCAL_SKILLS = (("tracker-push", "bob-push"),
                 ("tracker-add-contributor", "bob-add-contributor"))
_HUSKS = ("aitracker/web/vendor", "aitracker/web",
          "aitracker/providers/__pycache__", "aitracker/providers")
_PROFILE_FILES = (".zshrc", ".zprofile", ".zshenv", ".bashrc", ".bash_profile",
                  ".profile", os.path.join(".config", "fish", "config.fish"))
_LOG_NAMES = ("ai-tracker-server.log", "ai-tracker-pending.log")
_INDEX_NAMES = ("index.db", "index.db-wal", "index.db-shm")
_READ_BUDGET = 2 * 1024 * 1024
_RULES_MAX = 50


class Roots:
    def __init__(self, repo, pkg, legacy, home, agents, logs, tmp, uid,
                 tmp_root=None, uv_tools=None, localappdata=None, report_file=None):
        self.repo = repo
        self.pkg = pkg
        self.legacy = legacy
        self.home = home
        self.agents = agents
        self.logs = logs
        self.tmp = tmp
        self.uid = uid
        self.tmp_root = tmp_root
        self.uv_tools = uv_tools
        self.localappdata = localappdata
        self.report_file = report_file or os.path.join(pkg, "rename_sweep.json")


def default_roots():
    """Build the one path table; None for the bundle, a test run or an import failure."""
    try:
        from . import config as _config
        from . import schedule as _schedule
    except Exception:
        return None
    try:
        pkg = _config._HERE
        if not os.path.isfile(os.path.join(pkg, "__init__.py")):
            return None
        if _schedule._under_test():
            return None
        repo = os.path.dirname(pkg)
        home = os.path.expanduser("~")
        uv = os.environ.get("UV_TOOL_DIR")
        if not uv:
            xdg = os.environ.get("XDG_DATA_HOME")
            uv = (os.path.join(xdg, "uv", "tools") if xdg else
                  os.path.join(home, ".local", "share", "uv", "tools"))
        localappdata = os.environ.get("LOCALAPPDATA") if sys.platform == "win32" else None
        try:
            uid = os.getuid()
        except AttributeError:
            uid = 0
        report_file = getattr(_config, "RENAME_SWEEP_FILE", None)
        if not report_file:
            report_file = os.path.join(pkg, "rename_sweep.json")
        tmp_root = os.environ.get("BOB_RENAME_SWEEP_TMP_ROOT") or ("/tmp" if os.path.isdir("/tmp") else None)
        return Roots(repo, pkg, _config.legacy_package_dir(), home,
                     os.path.join(home, "Library", "LaunchAgents"),
                     os.path.join(home, "Library", "Logs"),
                     tempfile.gettempdir(), uid, tmp_root=tmp_root,
                     uv_tools=uv, localappdata=localappdata,
                     report_file=report_file)
    except Exception:
        return None


def _log(line):
    try:
        sys.stderr.write(line + "\n")
        sys.stderr.flush()
    except Exception:
        pass


def _classifier(name):
    def deco(fn):
        @wraps(fn)
        def wrapped(roots):
            try:
                return fn(roots)
            except Exception as e:
                _log("bob: rename check %s failed: %s" % (name, type(e).__name__))
                return []
        return wrapped
    return deco


def _lstat(path):
    try:
        return os.lstat(path)
    except OSError:
        return None


def _sig(path):
    st = _lstat(path)
    if st is None:
        return None
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]


def _own_regular(path, roots):
    st = _lstat(path)
    return bool(st is not None and stat.S_ISREG(st.st_mode) and st.st_uid == roots.uid)


def _own_dir(path, roots):
    st = _lstat(path)
    return bool(st is not None and stat.S_ISDIR(st.st_mode) and st.st_uid == roots.uid)


def _inside(path, base):
    return (os.path.realpath(os.path.dirname(path)) == os.path.realpath(base)
            and not os.path.islink(base))


def _state_files(roots):
    return getattr(config, "_STATE_FILES", ())


def _legacy_ok(roots):
    old = roots.legacy
    return (os.path.isdir(old) and not os.path.islink(old)
            and os.path.realpath(old) != os.path.realpath(roots.pkg))


def _legacy_pending(roots):
    """Roots mirror of config.legacy_state_pending() (no package-file requirement)."""
    if not _legacy_ok(roots):
        return False
    for name in _state_files(roots):
        if os.path.lexists(os.path.join(roots.legacy, name)):
            return True
    gs = os.path.join(roots.legacy, "gateway-settings")
    return os.path.isdir(gs) and not os.path.islink(gs)


def _port_file_live(path):
    """True when `path` names a port accepting loopback connections. Sweep only."""
    try:
        with open(path) as f:
            port = int(f.read().strip())
    except (OSError, TypeError, ValueError):
        return False
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), 0.3):
            return True
    except OSError:
        return False


def _budget(roots):
    b = getattr(roots, "_read_budget", None)
    if b is None:
        b = [_READ_BUDGET]
        roots._read_budget = b
    return b


def _read(path, budget, limit=256 * 1024, follow=False):
    """Bounded read; None when absent, not a regular file, too big or over budget."""
    if budget[0] <= 0:
        return None
    try:
        st = os.stat(path) if follow else os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
            return None
        with open(path, "rb") as f:
            data = f.read(limit + 1)
        if len(data) > limit:
            return None
        budget[0] -= len(data)
        return data
    except OSError:
        return None


def _read_head(path, n):
    """First n bytes of a regular file (for header checks on large files)."""
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode):
            return None
        with open(path, "rb") as f:
            return f.read(n)
    except OSError:
        return None


def _read_text(path, budget, limit=256 * 1024, follow=False):
    data = _read(path, budget, limit, follow)
    if data is None:
        return None
    return data.decode("utf-8", "replace")


def _plist(path, roots):
    data = _read(path, _budget(roots), 64 * 1024)
    if data is None:
        return None
    try:
        return plistlib.loads(data)
    except Exception:
        return None


def _first_line(text, needles):
    for n, line in enumerate(text.splitlines(), 1):
        for needle in needles:
            if needle and needle in line:
                return n
    return None


def _old_config_paths(roots):
    return (os.path.join(roots.legacy, "config.json"),
            os.path.join(os.path.dirname(roots.repo), "ai-tracker", "aitracker", "config.json"))


def _item(iid, cls, title, path, required=False, command=None, fix=None,
          sig=None, reason="", **extra):
    d = {"id": iid, "cls": cls, "title": title, "path": path,
         "required": bool(required), "command": command, "fix": fix,
         "sig": sig, "reason": reason}
    d.update(extra)
    return d


# --------------------------------------------------------------------- CHECK
def _repo_item_ok(roots):
    return _legacy_ok(roots)


@_classifier("pyc")
def _c_pyc(roots):
    if not _repo_item_ok(roots):
        return []
    out = []
    for d in (os.path.join(roots.legacy, "__pycache__"),
              os.path.join(roots.legacy, "providers", "__pycache__")):
        if not _own_dir(d, roots):
            continue
        for name in sorted(os.listdir(d)):
            if not name.endswith(".pyc"):
                continue
            path = os.path.join(d, name)
            if not _own_regular(path, roots):
                continue
            module = name[:-4].split(".")[0]
            src = os.path.join(d, module + ".py")
            if os.path.isfile(src) and not os.path.islink(src):
                continue
            rel = os.path.relpath(path, roots.repo)
            out.append(_item("pyc:" + rel, "auto", "orphaned bytecode " + name,
                             path, sig=_sig(path), reason="source module is absent"))
    return out


@_classifier("husk")
def _c_husk(roots):
    if not _repo_item_ok(roots):
        return []
    out = []
    for rel in _HUSKS:
        path = os.path.join(roots.repo, *rel.split("/"))
        if not _own_dir(path, roots):
            continue
        try:
            if os.listdir(path):
                continue
        except OSError:
            continue
        out.append(_item("husk:" + rel, "auto", "empty leftover directory " + rel,
                         path, sig=_sig(path), reason="empty directory"))
    return out


@_classifier("old-index")
def _c_old_index(roots):
    if not _repo_item_ok(roots) or _legacy_pending(roots):
        return []
    if not os.path.exists(os.path.join(roots.pkg, "index.db")):
        return []
    wal = os.path.join(roots.legacy, "index.db-wal")
    if os.path.lexists(wal):
        st = _lstat(wal)
        if st is None or not stat.S_ISREG(st.st_mode) or st.st_size != 0:
            return []
    present = []
    for name in _INDEX_NAMES:
        path = os.path.join(roots.legacy, name)
        if os.path.lexists(path):
            if not _own_regular(path, roots):
                return []
            present.append(path)
    return [_item("old-index:aitracker/" + os.path.basename(p), "auto",
                  "old search cache " + os.path.basename(p), p,
                  sig=_sig(p), reason="new index.db exists; old cache is unused")
            for p in present]


def _foreign_plist(label, path):
    cmd = "launchctl bootout gui/$(id -u)/%s; rm '%s'" % (label, path)
    return _item("foreign-legacy-plist:" + label, "user",
                 "LaunchAgent %s belongs to another checkout" % label,
                 path, required=True, command=cmd,
                 reason="WorkingDirectory is not this checkout")


@_classifier("legacy-pending")
def _c_legacy_pending(roots):
    if sys.platform != "darwin":
        return []
    label = "com.aitracker.pending"
    path = os.path.join(roots.agents, label + ".plist")
    if not os.path.lexists(path):
        return []
    p = _plist(path, roots)
    wd = p.get("WorkingDirectory") if isinstance(p, dict) else None
    if wd and os.path.realpath(wd) == os.path.realpath(roots.repo):
        if os.path.exists(os.path.join(roots.agents, "com.bob.pending.plist")):
            return [_item("legacy-pending:" + label, "auto",
                          "old pending LaunchAgent", path, sig=_sig(path),
                          reason="Bob's pending job is installed")]
        return []
    return [_foreign_plist(label, path)]


@_classifier("legacy-server-dup")
def _c_legacy_server_dup(roots):
    if sys.platform != "darwin":
        return []
    label = "com.aitracker.server"
    path = os.path.join(roots.agents, label + ".plist")
    if not os.path.lexists(path):
        return []
    p = _plist(path, roots)
    wd = p.get("WorkingDirectory") if isinstance(p, dict) else None
    if not wd or os.path.realpath(wd) != os.path.realpath(roots.repo):
        return [_foreign_plist(label, path)]
    bob = os.path.join(roots.agents, "com.bob.server.plist")
    if not os.path.lexists(bob):
        return []
    bp = _plist(bob, roots)
    bwd = bp.get("WorkingDirectory") if isinstance(bp, dict) else None
    if not bwd or os.path.realpath(bwd) != os.path.realpath(roots.repo):
        return []
    if os.environ.get("XPC_SERVICE_NAME") == "com.aitracker.server":
        return []
    return [_item("legacy-server-dup:" + label, "auto",
                  "duplicate old server LaunchAgent", path, sig=_sig(path),
                  reason="Bob's server job is installed for this checkout")]


@_classifier("legacy-server-bak")
def _c_legacy_server_bak(roots):
    if sys.platform != "darwin":
        return []
    path = os.path.join(roots.agents, "com.aitracker.server.plist.bob-bak")
    if not _own_regular(path, roots):
        return []
    if os.path.lexists(os.path.join(roots.agents, "com.aitracker.server.plist")):
        return []
    if os.path.lexists(os.path.join(roots.agents, "com.bob.server.plist.failed")):
        return []
    st = _lstat(path)
    if st is None or time.time() - st.st_mtime < 600:
        return []
    return [_item("legacy-server-bak:com.aitracker.server.plist.bob-bak", "auto",
                  "stale server LaunchAgent backup", path, sig=_sig(path),
                  reason="no legacy or failed job needs it")]


@_classifier("old-logs")
def _c_old_logs(roots):
    if sys.platform == "win32":
        if not roots.localappdata:
            return []
        paths = [os.path.join(roots.localappdata, "ai-tracker-pending.log")]
    elif sys.platform == "darwin" or sys.platform.startswith("linux"):
        paths = [os.path.join(roots.logs, n) for n in _LOG_NAMES]
    else:
        return []
    try:
        names = os.listdir(roots.agents)
    except OSError:
        names = []
    for name in names:
        if name.startswith("com.aitracker.") and (name.endswith(".plist")
                                                  or name.endswith(".plist.bob-bak")):
            return []
    out = []
    for path in paths:
        if not _own_regular(path, roots):
            continue
        st = _lstat(path)
        if st is None or time.time() - st.st_mtime < 7 * 86400:
            continue
        out.append(_item("old-logs:" + os.path.basename(path), "auto",
                         "old log " + os.path.basename(path), path,
                         sig=_sig(path), reason="no legacy job writes it"))
    return out


@_classifier("old-lock")
def _c_old_lock(roots):
    if _legacy_pending(roots):
        return []
    if os.path.lexists(os.path.join(roots.agents, "com.aitracker.pending.plist")):
        return []
    path = os.path.join(roots.home, ".ai-tracker-pending.lock")
    if not _own_regular(path, roots):
        return []
    st = _lstat(path)
    if st is None or st.st_size != 0:
        return []
    return [_item("old-lock:.ai-tracker-pending.lock", "auto",
                  "stale pending-worker lock", path, sig=_sig(path),
                  reason="empty and unused")]


@_classifier("old-bundle")
def _c_old_bundle(roots):
    if not _repo_item_ok(roots):
        return []
    dist = os.path.join(roots.repo, "dist")
    if not os.path.isdir(dist) or os.path.islink(dist):
        return []
    path = os.path.join(dist, "tracker.py")
    if not _own_regular(path, roots):
        return []
    head = _read_head(path, 300)
    if head is None or _OLD_HEADER not in head:
        return []
    if not os.path.exists(os.path.join(dist, "bob.py")):
        return [_item("old-bundle:dist/tracker.py", "user",
                      "old standalone bundle has no Bob counterpart", path,
                      command="rm '%s'" % path,
                      reason="build the Bob bundle or remove the old one")]
    return [_item("old-bundle:dist/tracker.py", "auto", "old standalone bundle",
                  path, sig=_sig(path), reason="Bob bundle exists; old header matches")]


@_classifier("old-tmp")
def _c_old_tmp(roots):
    out = []
    if roots.tmp_root:
        for name in ("aitracker-tunnel.log", "aitracker-cf.log"):
            path = os.path.join(roots.tmp_root, name)
            if not _own_regular(path, roots):
                continue
            st = _lstat(path)
            if st is None or time.time() - st.st_mtime < 3600:
                continue
            out.append(_item("old-tmp:" + name, "auto", "old temp log " + name,
                             path, sig=_sig(path), reason="older than an hour"))
    try:
        names = sorted(os.listdir(roots.tmp))
    except OSError:
        names = []
    for name in names:
        if not fnmatch.fnmatch(name, "aitracker-preflight-*"):
            continue
        path = os.path.join(roots.tmp, name)
        if not _own_dir(path, roots):
            continue
        st = _lstat(path)
        if st is None or time.time() - st.st_mtime < 3600:
            continue
        out.append(_item("old-tmp:" + name, "auto", "old preflight dir " + name,
                         path, fix={"dir": True}, sig=_sig(path),
                         reason="older than an hour"))
    return out


@_classifier("wrapper-keycmd")
def _c_wrapper_keycmd(roots):
    if not _repo_item_ok(roots):
        return []
    from . import models
    mix = store._load_json(os.path.join(roots.pkg, "mix.json"), {})
    created = mix.get("created") if isinstance(mix, dict) else None
    if not isinstance(created, dict):
        created = {}
    needles = _old_config_paths(roots)
    out = []
    seen = set()
    for path, rec in created.items():
        if not isinstance(path, str):
            continue
        seen.add(path)
        text = models._read_wrapper(path)
        if text is None:
            continue
        line = _first_line(text, needles)
        if line is None:
            continue
        try:
            models._check_created_bin(path, rec if isinstance(rec, dict) else {})
        except Exception:
            out.append(_item("wrapper-edited:" + path, "user",
                             "wrapper needs a manual re-bake", path, required=True,
                             fix={"dialog": "Models"}, lines=[line],
                             reason="edited since the tracker wrote it"))
        else:
            out.append(_item("wrapper-keycmd:" + path, "update",
                             "wrapper names the old config path", path,
                             sig=_sig(path), reason="re-bake with the current key path"))
    try:
        wrappers = models._cached()
    except Exception:
        wrappers = []
    for w in wrappers:
        path = w.get("path") if isinstance(w, dict) else None
        if not isinstance(path, str) or path in seen:
            continue
        text = models._read_wrapper(path)
        if text is None:
            continue
        line = _first_line(text, needles)
        if line is None:
            continue
        out.append(_item("wrapper-edited:" + path, "user",
                         "wrapper names the old config path", path, required=True,
                         fix={"dialog": "Models"}, lines=[line],
                         reason="not a tracker-managed wrapper"))
    return out


@_classifier("moved-root")
def _c_moved_root(roots):
    if not _repo_item_ok(roots):
        return []
    real_repo = os.path.realpath(roots.repo)
    if os.path.basename(real_repo) == "ai-tracker":
        return []
    old_root = os.path.join(os.path.dirname(real_repo), "ai-tracker")
    if os.path.exists(old_root):
        return []
    prefix = old_root + os.sep

    def moved(value):
        if not isinstance(value, str) or not value.startswith(prefix):
            return None
        new = roots.repo + value[len(old_root):]
        return new if os.path.isdir(new) else None

    out = []
    last = os.path.join(roots.pkg, "last_terms.json")
    data = store._load_json(last, {})
    keys = []
    if isinstance(data, dict):
        for key, rec in data.items():
            if not isinstance(rec, dict):
                continue
            new = moved(rec.get("cwd"))
            if new:
                keys.append((key, rec.get("cwd"), new))
    if keys:
        out.append(_item("moved-root:last_terms.json", "update",
                         "remembered terminal paths moved with the checkout", last,
                         fix={"keys": keys}, sig=_sig(last),
                         reason="checkout directory was renamed"))
    mixp = os.path.join(roots.pkg, "mix.json")
    data = store._load_json(mixp, {})
    sessions = data.get("sessions") if isinstance(data, dict) else None
    keys = []
    if isinstance(sessions, dict):
        for sid, rec in sessions.items():
            if not isinstance(rec, dict):
                continue
            new = moved(rec.get("cwd"))
            if new:
                keys.append(("sessions", sid, rec.get("cwd"), new))
    if keys:
        out.append(_item("moved-root:mix.json", "update",
                         "session launch paths moved with the checkout", mixp,
                         fix={"keys": keys}, sig=_sig(mixp),
                         reason="checkout directory was renamed"))
    return out


# --------------------------------------------------------------------- USER
@_classifier("kept-state")
def _c_kept_state(roots):
    if not _repo_item_ok(roots):
        return []
    out = []
    for name in _state_files(roots):
        old = os.path.join(roots.legacy, name)
        new = os.path.join(roots.pkg, name)
        if not (os.path.lexists(old) and os.path.lexists(new)):
            continue
        cmd = "diff '%s' '%s'; rm '%s'" % (old, new, old)
        out.append(_item("kept-state:" + name, "user",
                         "old state copy kept beside the new one: " + name,
                         old, required=True, command=cmd,
                         reason="both copies exist; choose which to keep"))
    return out


@_classifier("skill-link")
def _c_skill_link(roots):
    out = []
    base = os.path.join(roots.home, ".claude", "skills")
    for old, new in _SKILLS:
        path = os.path.join(base, old)
        if not os.path.islink(path):
            continue
        target = os.path.join(roots.repo, ".claude", "skills", old)
        if os.path.realpath(path) != os.path.realpath(target):
            continue
        new_dir = os.path.join(roots.repo, ".claude", "skills", new)
        new_link = os.path.join(base, new)
        if os.path.isdir(new_dir):
            cmd = "rm '%s' && ln -s '%s' '%s'" % (path, new_dir, new_link)
        else:
            cmd = "rm '%s'" % path
        out.append(_item("skill-link:" + old, "user",
                         "old skill link " + old, path,
                         required=not os.path.exists(path), command=cmd,
                         reason="skill was renamed to " + new))
    return out


@_classifier("local-skill-dir")
def _c_local_skill_dir(roots):
    if not _repo_item_ok(roots):
        return []
    out = []
    base = os.path.join(roots.repo, ".claude", "skills")
    for old, new in _LOCAL_SKILLS:
        path = os.path.join(base, old)
        if not os.path.isdir(path) or os.path.islink(path):
            continue
        new_dir = os.path.join(base, new)
        if os.path.isdir(new_dir):
            cmd = "rm -rf '%s'" % path
        else:
            cmd = "mv '%s' '%s'" % (path, new_dir)
        out.append(_item("local-skill-dir:" + old, "user",
                         "old local skill directory " + old, path, command=cmd,
                         reason="skill was renamed to " + new))
    return out


_CLAUDE_MD_RE = re.compile(r"\btracker-(?:gap|push|add-contributor)\b")


@_classifier("claude-md")
def _c_claude_md(roots):
    paths = [os.path.join(roots.home, ".claude", "CLAUDE.md")]
    rules = os.path.join(roots.home, ".claude", "rules")
    try:
        names = sorted(n for n in os.listdir(rules) if n.endswith(".md"))
    except OSError:
        names = []
    for name in names[:_RULES_MAX]:
        paths.append(os.path.join(rules, name))
    out = []
    for path in paths:
        text = _read_text(path, _budget(roots), follow=True)
        if text is None:
            continue
        lines = [n for n, line in enumerate(text.splitlines(), 1)
                 if _CLAUDE_MD_RE.search(line)]
        if not lines:
            continue
        cmd = "grep -nE 'tracker-(gap|push|add-contributor)' '%s'" % path
        out.append(_item("claude-md:" + path, "user",
                         "old skill names in " + os.path.basename(path), path,
                         command=cmd, lines=lines,
                         reason="replace with the bob-* names"))
    return out


_ENV_RE = re.compile(r"\bTRACKER_([A-Z0-9_]+)\s*=")
_MODULE_RE = re.compile(r"python[0-9.]*\s+-m\s+aitracker\b")
_CMD_RE = re.compile(r"(?:^|[\s;&|])ai-tracker(?=\s|$)")


@_classifier("shell-profile")
def _c_shell_profile(roots):
    out = []
    for rel in _PROFILE_FILES:
        path = os.path.join(roots.home, rel)
        text = _read_text(path, _budget(roots), follow=True)
        if text is None:
            continue
        names = set()
        lines = []
        module_hit = False
        cmd_hit = False
        for n, line in enumerate(text.splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            hit = False
            for m in _ENV_RE.finditer(line):
                if m.group(1) in _KNOWN_ENV:
                    names.add(m.group(1))
                    hit = True
            if _MODULE_RE.search(line):
                module_hit = True
                hit = True
            if _CMD_RE.search(line):
                cmd_hit = True
                hit = True
            if hit:
                lines.append(n)
        if not lines:
            continue
        parts = []
        if names:
            parts.append(r"s/\bTRACKER_(%s)\b/BOB_$1/g" % "|".join(sorted(names)))
        if module_hit:
            parts.append(r"s/\bpython[0-9.]*\s+-m\s+aitracker\b/python3 -m bob/g")
        if cmd_hit:
            parts.append(r"s/(^|[\s;&|])ai-tracker(?=\s|$)/$1bob/g")
        cmd = "perl -pi.bob-bak -e '%s' '%s'" % ("; ".join(parts), path)
        out.append(_item("shell-profile:" + path, "user",
                         "old names in " + os.path.basename(path), path,
                         command=cmd, names=sorted(names), lines=lines,
                         reason="rename exported names/commands to Bob"))
    return out


def _strip_userinfo(url):
    return re.sub(r"^([A-Za-z][A-Za-z0-9+.-]*://)[^/@\s]*@", r"\1", url)


def _git_config_path(roots):
    dot = os.path.join(roots.repo, ".git")
    if os.path.isdir(dot):
        return os.path.join(dot, "config")
    if not os.path.isfile(dot):
        return None
    text = _read_text(dot, _budget(roots), 4096, follow=True)
    if text is None:
        return None
    m = re.search(r"^gitdir:\s*(.+?)\s*$", text, re.M)
    if not m:
        return None
    gitdir = m.group(1)
    if not os.path.isabs(gitdir):
        gitdir = os.path.join(roots.repo, gitdir)
    common = os.path.join(gitdir, "commondir")
    if os.path.isfile(common):
        rel = _read_text(common, _budget(roots), 4096, follow=True)
        if rel is None:
            return None
        return os.path.join(os.path.realpath(os.path.join(gitdir, rel.strip())), "config")
    return os.path.join(gitdir, "config")


@_classifier("git-remote")
def _c_git_remote(roots):
    if not _repo_item_ok(roots):
        return []
    cfg = _git_config_path(roots)
    if not cfg:
        return []
    text = _read_text(cfg, _budget(roots), follow=True)
    if text is None:
        return []
    out = []
    remote = None
    for line in text.splitlines():
        m = re.match(r"^\s*\[remote\s+\"([^\"]+)\"\]\s*$", line)
        if m:
            remote = m.group(1)
            continue
        if re.match(r"^\s*\[", line):
            remote = None
            continue
        if remote is None:
            continue
        m = re.match(r"^\s*url\s*=\s*(\S+)\s*$", line)
        if not m:
            continue
        url = _strip_userinfo(m.group(1))
        if not re.search(r"(?:^|[/:])ai-tracker(?:\.git)?/*$", url):
            continue
        new = re.sub(r"ai-tracker(?=(?:\.git)?/*$)", "bob", url)
        cmd = "git -C '%s' remote set-url %s %s" % (roots.repo, remote, new)
        out.append(_item("git-remote:" + remote, "user",
                         "git remote %s uses the old repository name" % remote,
                         cfg, command=cmd,
                         reason="rename the repository, then update the remote"))
    return out


@_classifier("launch-json")
def _c_launch_json(roots):
    if not _repo_item_ok(roots):
        return []
    path = os.path.join(roots.repo, ".claude", "launch.json")
    text = _read_text(path, _budget(roots), follow=True)
    if text is None or not re.search(r"\baitracker\b", text):
        return []
    cmd = "perl -pi.bob-bak -e 's/\baitracker\b/bob/g' '%s'" % path
    return [_item("launch-json:.claude/launch.json", "user",
                  "launch.json imports the old module", path, command=cmd,
                  reason="point it at bob.server")]


@_classifier("uv-tool")
def _c_uv_tool(roots):
    if not roots.uv_tools:
        return []
    receipt = os.path.join(roots.uv_tools, "ai-tracker", "uv-receipt.toml")
    if not os.path.exists(receipt):
        return []
    cmd = "uv tool uninstall ai-tracker && uv tool install '%s'" % roots.repo
    return [_item("uv-tool:ai-tracker", "user", "uv tool ai-tracker is installed",
                  receipt, command=cmd, reason="reinstall it as bob")]


def _slug(path):
    return re.sub(r"[^A-Za-z0-9]", "-", path)


@_classifier("projects-slug")
def _c_projects_slug(roots):
    real_repo = os.path.realpath(roots.repo)
    if os.path.basename(real_repo) == "ai-tracker":
        return []
    old_root = os.path.join(os.path.dirname(real_repo), "ai-tracker")
    old_slug = _slug(old_root)
    new_slug = _slug(real_repo)
    base = os.path.join(roots.home, ".claude", "projects")
    old_mem = os.path.join(base, old_slug, "memory")
    new_base = os.path.join(base, new_slug)
    if not os.path.isdir(old_mem) or os.path.exists(os.path.join(new_base, "memory")):
        return []
    cmd = "mkdir -p '%s' && cp -R '%s' '%s/'" % (new_base, old_mem, new_base)
    return [_item("projects-slug:" + old_slug, "user",
                  "Claude project memory is under the old checkout slug", old_mem,
                  command=cmd, reason="copy it to the renamed checkout's slug")]


@_classifier("reregister-failed")
def _c_reregister_failed(roots):
    path = os.path.join(roots.agents, "com.bob.server.plist.failed")
    if not os.path.exists(path):
        return []
    return [_item("reregister-failed:com.bob.server", "user",
                  "Bob's service re-registration failed", path, required=True,
                  fix={"dialog": "Server"},
                  reason="Config > Server can retry the install")]


# --------------------------------------------------------------------- KEEP
@_classifier("keep")
def _c_keep(roots):
    out = []

    def add(path, title):
        if os.path.lexists(path):
            out.append(_item("keep:" + path, "keep", title, path,
                             reason="compatibility item; left in place"))

    if _legacy_ok(roots):
        for name in ("__init__.py", "__main__.py", ".bob-migrated"):
            add(os.path.join(roots.legacy, name), "compatibility " + name)
        gs = os.path.join(roots.legacy, "gateway-settings")
        if os.path.islink(gs):
            add(gs, "gateway-settings symlink for background jobs")
        pc = os.path.join(roots.legacy, "__pycache__")
        if os.path.isdir(pc) and not os.path.islink(pc):
            try:
                names = sorted(os.listdir(pc))
            except OSError:
                names = []
            for name in names:
                if (fnmatch.fnmatch(name, "__init__*.pyc")
                        or fnmatch.fnmatch(name, "__main__*.pyc")):
                    add(os.path.join(pc, name), "compatibility bytecode " + name)
    add(os.path.join(roots.home, ".ai-tracker-sched-optout"), "scheduler opt-out")
    mix = store._load_json(os.path.join(roots.pkg, "mix.json"), {})
    created = mix.get("created") if isinstance(mix, dict) else None
    if isinstance(created, dict):
        for path, rec in created.items():
            if not isinstance(path, str):
                continue
            add(path + ".ai-tracker.bak", "wrapper backup")
            if isinstance(rec, dict) and isinstance(rec.get("config_dir"), str):
                add(os.path.join(rec["config_dir"], "litellm.yaml.ai-tracker.bak"),
                    "LiteLLM config backup")
    return out


_CLASSIFIERS = (
    _c_pyc,
    _c_husk,
    _c_old_index,
    _c_legacy_pending,
    _c_legacy_server_dup,
    _c_legacy_server_bak,
    _c_old_logs,
    _c_old_lock,
    _c_old_bundle,
    _c_old_tmp,
    _c_wrapper_keycmd,
    _c_moved_root,
    _c_kept_state,
    _c_skill_link,
    _c_local_skill_dir,
    _c_claude_md,
    _c_shell_profile,
    _c_git_remote,
    _c_launch_json,
    _c_uv_tool,
    _c_projects_slug,
    _c_reregister_failed,
    _c_keep,
)


def check(roots):
    """Read-only classification; returns the report dict."""
    if roots is None:
        return {"v": SWEEP_VERSION, "at": time.time(), "items": [],
                "counts": {c: 0 for c in CLASSES}, "required": 0}
    roots._read_budget = [_READ_BUDGET]
    items = []
    for fn in _CLASSIFIERS:
        items.extend(fn(roots))
    counts = {c: 0 for c in CLASSES}
    for it in items:
        counts[it["cls"]] = counts.get(it["cls"], 0) + 1
    try:
        swept = _load_swept(roots)
    except Exception:
        swept = {}
    failed = swept.get("failed") if isinstance(swept.get("failed"), dict) else {}
    merged = []
    seen = set()
    for it in items:
        if it.get("cls") == "auto" and _num(failed.get(it.get("id"))) >= FAIL_LIMIT:
            it = _fallback_item(it)
        merged.append(it)
        seen.add(it.get("id"))
    for extra in swept.get("user_extra") or []:
        if isinstance(extra, dict) and extra.get("id") and extra["id"] not in seen:
            merged.append(extra)
            seen.add(extra["id"])
    items = merged
    counts = {c: 0 for c in CLASSES}
    for it in items:
        counts[it["cls"]] = counts.get(it["cls"], 0) + 1
    required = sum(1 for it in items if it.get("required"))
    return {"v": SWEEP_VERSION, "at": time.time(), "items": items,
            "counts": counts, "required": required}


# --------------------------------------------------------------------- SWEEP
def _a_unlink(roots, item, ctx):
    if item["id"].startswith("old-logs:"):
        try:
            size = os.lstat(item["path"]).st_size
        except OSError:
            size = None
        if size is not None:
            ctx.setdefault("notes", {})[item["id"]] = "%s (%d bytes)" % (
                item["path"], size)
    os.unlink(item["path"])
    return "removed", 1, 0


def _a_husk(roots, item, ctx):
    try:
        os.rmdir(item["path"])
    except OSError:
        return "kept (not empty)", 0, 0
    return "removed", 1, 0


def _a_old_index(roots, item, ctx):
    if _legacy_pending(roots) or not os.path.exists(os.path.join(roots.pkg, "index.db")):
        return "kept (changed)", 0, 0
    if (_port_file_live(os.path.join(roots.legacy, "port"))
            or _port_file_live(os.path.join(roots.pkg, "port"))):
        return "kept (live)", 0, 0
    os.unlink(item["path"])
    return "removed", 1, 0


def _a_old_bundle(roots, item, ctx):
    dist = os.path.join(roots.repo, "dist")
    head = _read_head(item["path"], 300)
    if (not os.path.exists(os.path.join(dist, "bob.py")) or head is None
            or _OLD_HEADER not in head):
        return "kept (changed)", 0, 0
    if _port_file_live(os.path.join(dist, "port")):
        return "kept (live)", 0, 0
    os.unlink(item["path"])
    return "removed", 1, 0


def _a_old_tmp(roots, item, ctx):
    if (item.get("fix") or {}).get("dir"):
        if not getattr(shutil.rmtree, "avoids_symlink_attacks", False):
            return "skipped (no safe rmtree)", 0, 0
        shutil.rmtree(item["path"])
        return "removed", 1, 0
    os.unlink(item["path"])
    return "removed", 1, 0


def _a_old_logs(roots, item, ctx):
    try:
        names = os.listdir(roots.agents)
    except OSError:
        names = []
    for name in names:
        if name.startswith("com.aitracker.") and (name.endswith(".plist")
                                                  or name.endswith(".plist.bob-bak")):
            return "kept (legacy job present)", 0, 0
    return _a_unlink(roots, item, ctx)


def _a_old_lock(roots, item, ctx):
    try:
        import fcntl
    except ImportError:
        return "skipped (no fcntl)", 0, 0
    path = item["path"]
    if _legacy_pending(roots):
        return "kept (changed)", 0, 0
    if os.path.lexists(os.path.join(roots.agents, "com.aitracker.pending.plist")):
        return "kept (changed)", 0, 0
    try:
        if os.path.getsize(path) != 0:
            return "kept (changed)", 0, 0
    except OSError:
        return "kept (changed)", 0, 0
    fd = os.open(path, os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return "kept (locked)", 0, 0
        os.unlink(path)
        return "removed", 1, 0
    finally:
        os.close(fd)


def _a_legacy_pending(roots, item, ctx):
    if sys.platform != "darwin":
        return "skipped (not darwin)", 0, 0
    from . import schedule
    if not os.path.exists(os.path.join(roots.agents, "com.bob.pending.plist")):
        return "skipped (not installed)", 0, 0
    st = schedule.sched_status()
    if not (st.get("installed") and st.get("root_exists")):
        return "skipped (not installed)", 0, 0
    ok = schedule._remove_legacy_jobs(labels=(schedule.LEGACY_LABEL,))
    return ("removed", 1, 0) if ok else ("failed", 0, 0)


def _a_legacy_server_dup(roots, item, ctx):
    if sys.platform != "darwin":
        return "skipped (not darwin)", 0, 0
    if os.environ.get("XPC_SERVICE_NAME") == "com.aitracker.server":
        return "skipped (running as legacy job)", 0, 0
    import subprocess
    from . import schedule
    r = schedule._sched_run(subprocess.run,
                            ["launchctl", "print", "gui/%d/com.bob.server" % roots.uid])
    if r is None or r.returncode != 0:
        return "kept (not loaded)", 0, 0
    ok = schedule._remove_legacy_jobs(labels=(schedule.LEGACY_SVC_LABEL,))
    return ("removed", 1, 0) if ok else ("failed", 0, 0)


def _a_legacy_server_bak(roots, item, ctx):
    if sys.platform != "darwin":
        return "skipped (not darwin)", 0, 0
    if os.path.lexists(os.path.join(roots.agents, "com.aitracker.server.plist")):
        return "kept (legacy job present)", 0, 0
    if os.path.lexists(os.path.join(roots.agents, "com.bob.server.plist.failed")):
        return "kept (legacy job present)", 0, 0
    import subprocess
    from . import schedule
    r = schedule._sched_run(subprocess.run,
                            ["launchctl", "print", "gui/%d/com.bob.server" % roots.uid])
    if r is None or r.returncode != 0:
        return "kept (not loaded)", 0, 0
    os.unlink(item["path"])
    return "removed", 1, 0


def _a_wrapper_keycmd(roots, item, ctx):
    from . import models
    if not ctx.get("wrapper_done"):
        rows = models._upgrade_created()
        ctx["wrapper_done"] = True
        ctx["wrapper_rows"] = {r.get("path"): r for r in rows if isinstance(r, dict)}
        extras = ctx["user_extra"]
        for path, row in ctx["wrapper_rows"].items():
            eid = "wrapper-edited:" + str(path)
            if row.get("ok"):
                ctx["user_extra"][:] = [e for e in extras if e.get("id") != eid]
                continue
            line = None
            text = models._read_wrapper(path) if isinstance(path, str) else None
            if text:
                line = _first_line(text, _old_config_paths(roots))
            extra = _item(eid, "user", "wrapper needs a manual re-bake", path,
                          required=True, fix={"dialog": "Models"},
                          reason="edited since the tracker wrote it",
                          **({"lines": [line]} if line else {}))
            for i, e in enumerate(extras):
                if e.get("id") == eid:
                    extras[i] = extra
                    break
            else:
                extras.append(extra)
    row = ctx.get("wrapper_rows", {}).get(item["path"])
    if row is not None and row.get("ok"):
        return "rewritten", 0, 1
    return "kept (edited)", 0, 0


def _a_moved_root(roots, item, ctx):
    keys = (item.get("fix") or {}).get("keys") or []
    box = [0]

    def mut(d):
        n = 0
        for entry in keys:
            if not isinstance(entry, (list, tuple)):
                continue
            if len(entry) == 3:
                key, old, new = entry
                rec = d.get(key)
                if isinstance(rec, dict) and rec.get("cwd") == old:
                    rec["cwd"] = new
                    n += 1
            elif len(entry) == 4 and entry[0] == "sessions":
                _, sid, old, new = entry
                sessions = d.get("sessions")
                rec = sessions.get(sid) if isinstance(sessions, dict) else None
                if isinstance(rec, dict) and rec.get("cwd") == old:
                    rec["cwd"] = new
                    n += 1
        box[0] = n
        return n > 0

    store._update_json(item["path"], mut)
    if box[0]:
        return "rewritten", 0, box[0]
    return "kept (unchanged)", 0, 0


_ACTIONS = {
    "pyc": _a_unlink,
    "husk": _a_husk,
    "old-index": _a_old_index,
    "old-logs": _a_old_logs,
    "old-bundle": _a_old_bundle,
    "old-tmp": _a_old_tmp,
    "old-lock": _a_old_lock,
    "legacy-pending": _a_legacy_pending,
    "legacy-server-dup": _a_legacy_server_dup,
    "legacy-server-bak": _a_legacy_server_bak,
    "wrapper-keycmd": _a_wrapper_keycmd,
    "moved-root": _a_moved_root,
}


def _fallback_item(item):
    cat = item["id"].split(":", 1)[0]
    path = item["path"]
    if cat == "husk":
        cmd = "rmdir '%s'" % path
    elif cat == "old-tmp" and (item.get("fix") or {}).get("dir"):
        cmd = "rm -rf '%s'" % path
    elif cat == "legacy-pending":
        cmd = "launchctl bootout gui/$(id -u)/com.aitracker.pending; rm '%s'" % path
    elif cat == "legacy-server-dup":
        cmd = "launchctl bootout gui/$(id -u)/com.aitracker.server; rm '%s'" % path
    else:
        cmd = "rm '%s'" % path
    return _item(item["id"], "user",
                 "automatic cleanup keeps failing: " + item["title"], path,
                 required=True, command=cmd,
                 reason="failed %d times; run the command yourself" % FAIL_LIMIT)


def _upsert_extra(extras, item):
    for i, e in enumerate(extras):
        if e.get("id") == item["id"]:
            extras[i] = item
            return
    extras.append(item)


def _load_swept(roots):
    data = store._load_json(roots.report_file, {})
    if not isinstance(data, dict):
        return {}
    sw = data.get("swept")
    return sw if isinstance(sw, dict) else {}


def _write_swept(roots, swept):
    report = {"v": SWEEP_VERSION, "swept": swept}

    def mut(d):
        if d == report:
            return False
        d.clear()
        d.update(report)
        return True

    store._update_json(roots.report_file, mut)
    try:
        os.chmod(roots.report_file, 0o600)
    except OSError:
        pass


def _run_item(roots, item, ctx):
    """Act on one auto/update item; returns (id, action, removed, rewritten)."""
    iid = item["id"]
    cat = iid.split(":", 1)[0]
    path = item.get("path") or ""
    if item.get("sig") is not None and _sig(item.get("path")) != item.get("sig"):
        action = "skipped (changed since check)"
        _log("bob: rename-sweep %s %s %s" % (iid, action, path))
        ctx["recent"].append({"id": iid, "action": action, "at": time.time(),
                              "path": path})
        return iid, action, 0, 0
    fn = _ACTIONS.get(cat)
    if fn is None:
        action = "skipped (no action)"
        _log("bob: rename-sweep %s %s %s" % (iid, action, path))
        ctx["recent"].append({"id": iid, "action": action, "at": time.time(),
                              "path": path})
        return iid, action, 0, 0
    try:
        action, removed, rewritten = fn(roots, item, ctx)
    except Exception as e:
        errno = getattr(e, "errno", None)
        _log("bob: rename-sweep %s failed: %s%s %s" % (
            iid, type(e).__name__, " [%s]" % errno if errno is not None else "",
            path))
        ctx["failed"][iid] = _num(ctx["failed"].get(iid)) + 1
        if item.get("cls") == "auto" and ctx["failed"][iid] >= FAIL_LIMIT:
            _upsert_extra(ctx["user_extra"], _fallback_item(item))
        action, removed, rewritten = "failed", 0, 0
    else:
        if action == "failed":
            ctx["failed"][iid] = _num(ctx["failed"].get(iid)) + 1
            if item.get("cls") == "auto" and ctx["failed"][iid] >= FAIL_LIMIT:
                _upsert_extra(ctx["user_extra"], _fallback_item(item))
        else:
            ctx["failed"].pop(iid, None)
            ctx["user_extra"][:] = [e for e in ctx["user_extra"]
                                    if e.get("id") != iid]
        note = (ctx.get("notes") or {}).get(iid)
        _log("bob: rename-sweep %s %s %s" % (iid, action, note or path))
    ctx["recent"].append({"id": iid, "action": action, "at": time.time(),
                          "path": path})
    return iid, action, removed, rewritten


def sweep(roots, report):
    """Act on the report's auto/update items; returns [(item_id, action), ...]."""
    items = [it for it in (report.get("items") or [])
             if isinstance(it, dict) and it.get("cls") in ("auto", "update")]
    prev = _load_swept(roots)
    failed = prev.get("failed") if isinstance(prev.get("failed"), dict) else {}
    recent = [{"id": r.get("id"), "action": r.get("action"), "at": r.get("at"),
               "path": r.get("path") or ""}
              for r in (prev.get("recent") or []) if isinstance(r, dict)]
    extras = [e for e in (prev.get("user_extra") or []) if isinstance(e, dict)]
    ctx = {"failed": dict(failed), "recent": recent[-50:],
           "user_extra": extras, "wrapper_done": False, "notes": {}}
    prev_failed = dict(ctx["failed"])
    removed = 0
    rewritten = 0
    rows = []
    for item in items:
        iid, action, r, w = _run_item(roots, item, ctx)
        rows.append((iid, action))
        removed += r
        rewritten += w
    # Second pass: removing orphaned bytecode may have emptied a husk.
    for item in _c_husk(roots):
        iid, action, r, w = _run_item(roots, item, ctx)
        rows.append((iid, action))
        removed += r
        rewritten += w
    present = {it.get("id") for it in (report.get("items") or []) if isinstance(it, dict)}
    ctx["failed"] = {k: v for k, v in ctx["failed"].items() if k in present}
    dirty = ctx["failed"] != prev_failed
    if items or removed or rewritten or ctx["failed"] or dirty:
        version = prev.get("version") or SWEEP_VERSION
        swept = {
            "version": version,
            "at": time.time(),
            "removed": _num(prev.get("removed")) + removed,
            "rewritten": _num(prev.get("rewritten")) + rewritten,
            "failed": ctx["failed"],
            "recent": ctx["recent"][-50:],
            "user_extra": ctx["user_extra"],
        }
        _write_swept(roots, swept)
    return rows


# --------------------------------------------------------------------- cache / entry points
_LAST = {"report": None, "at": 0.0, "roots": None}
_LOCK = threading.Lock()
_REFRESHING = False


def _num(value):
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _cache(report, roots):
    with _LOCK:
        _LAST["report"] = report
        _LAST["at"] = report.get("at") or time.time()
        _LAST["roots"] = roots


def _refresh_async():
    global _REFRESHING
    with _LOCK:
        if _REFRESHING:
            return
        _REFRESHING = True

    def run():
        global _REFRESHING
        try:
            roots = default_roots()
            if roots is not None:
                _cache(check(roots), roots)
        except Exception:
            pass
        finally:
            with _LOCK:
                _REFRESHING = False

    try:
        threading.Thread(target=run, name="rename-sweep-check", daemon=True).start()
    except Exception:
        with _LOCK:
            _REFRESHING = False


def summary():
    """Last check + cumulative cleaned count for Setup; never sweeps or writes."""
    with _LOCK:
        report = _LAST["report"]
        at = _LAST["at"]
        roots = _LAST["roots"]
    if report is None:
        return None
    if time.time() - at > CHECK_TTL:
        _refresh_async()
    swept = _load_swept(roots) if roots is not None else {}
    extras = [e for e in (swept.get("user_extra") or []) if isinstance(e, dict)]
    by_id = {}
    for it in report.get("items") or []:
        if isinstance(it, dict) and it.get("cls") == "user":
            by_id[it["id"]] = it
    for it in extras:
        if it.get("id"):
            by_id[it["id"]] = it
    action = list(by_id.values())
    cleaned = _num(swept.get("removed")) + _num(swept.get("rewritten"))
    return {"at": report.get("at"), "counts": report.get("counts"),
            "required": report.get("required", 0), "cleaned": cleaned,
            "action": action,
            "required_action": sum(1 for it in action if it.get("required"))}


def _take_lock(roots, blocking):
    try:
        import fcntl
    except ImportError:
        return True
    try:
        fh = open(os.path.join(roots.pkg, "migrate.lock"), "a")
    except OSError:
        return None
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
    except OSError:
        try:
            fh.close()
        except OSError:
            pass
        return None
    return fh


def _release_lock(fh):
    if fh is True or fh is None:
        return
    try:
        import fcntl
        fcntl.flock(fh, fcntl.LOCK_UN)
    except Exception:
        pass
    try:
        fh.close()
    except OSError:
        pass


def _wake_tindex():
    t = sys.modules.get("bob.tindex")
    if t is not None:
        try:
            t.wake()
        except Exception:
            pass


def run_at_start(reregistered=False, migration="none", autoinstall=None,
                 migration_moved_index=False):
    """Server thread entry: check, then (gated) sweep. Never raises."""
    woke = False
    try:
        roots = default_roots()
        if roots is None:
            return
        if autoinstall is not None:
            try:
                if isinstance(autoinstall, threading.Event):
                    autoinstall.wait(60)
                else:
                    autoinstall.join(60)
            except Exception:
                pass
        rep = check(roots)
        _cache(rep, roots)
        if migration_moved_index:
            _wake_tindex()
            woke = True
        if migration not in ("none", "migrated") or reregistered:
            return
        if config.legacy_state_pending():
            return
        if config.env("RENAME_SWEEP") == "0":
            return
        if not any(it.get("cls") in ("auto", "update") for it in rep["items"]):
            return
        fh = _take_lock(roots, False)
        if fh is None:
            return
        try:
            try:
                rows = sweep(roots, rep)
            except Exception as e:
                _log("bob: rename sweep failed: %s" % type(e).__name__)
                rows = []
            if not woke and any(
                    isinstance(r, (list, tuple)) and len(r) >= 2
                    and str(r[0]).startswith("old-index:") and r[1] == "removed"
                    for r in rows):
                _wake_tindex()
                woke = True
        finally:
            _release_lock(fh)
        rep = check(roots)
        _cache(rep, roots)
    except Exception as e:
        _log("bob: rename sweep failed: %s" % type(e).__name__)
        return


def run_cli(roots=None, check_only=False):
    """CLI entry: print the check table, or sweep and print the action rows."""
    roots = roots or default_roots()
    if roots is None:
        return []
    rep = check(roots)
    if check_only:
        for it in rep["items"]:
            line = "bob: %s %s %s" % (it["cls"], it["id"], it["title"])
            if it.get("command"):
                line += " | " + it["command"]
            print(line, flush=True)
        return rep["items"]
    if config.legacy_state_pending() or config.env("RENAME_SWEEP") == "0":
        print("bob: rename sweep skipped", flush=True)
        return []
    fh = _take_lock(roots, True)
    if fh is None:
        print("bob: rename sweep skipped", flush=True)
        return []
    try:
        try:
            rows = sweep(roots, rep)
        except Exception as e:
            _log("bob: rename sweep failed: %s" % type(e).__name__)
            return []
    finally:
        _release_lock(fh)
    for iid, action in rows:
        print("bob: %s %s" % (iid, action), flush=True)
    return rows
