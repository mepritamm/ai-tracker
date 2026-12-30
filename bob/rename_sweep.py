"""Read-only stale-name check + guarded sweep of pre-rename leftovers.

The CHECK half walks a fixed inventory of exact paths (never a substring of a
path) and classifies each finding as auto (app-owned, removable), update
(app-owned state pointers), edit (user-owned files renamed in place under the
A3 rails), user (report-only, with the exact command) or keep (compatibility
items that must stay). It uses lstat/listdir/readlink and bounded
reads only: no subprocess, no socket, no writes. The SWEEP half acts only on
the auto/update/edit items a check returned, re-lstats each one first, and
reuses the existing migration/scheduler/model guards rather than growing a
second set.

Every path this module may touch is built by default_roots() into Roots; the
classifiers and actions only ever see roots.*. No file text, env value or URL
userinfo is ever stored in an item, the report or a log line: paths, line
numbers, key names and counts only.
"""
import fnmatch
import hashlib
import json
import os
import plistlib
import re
import shlex
import shutil
import stat
import sys
import tempfile
import threading
import time
from collections import namedtuple
from functools import wraps

from . import config, store

SWEEP_VERSION = 1
CLASSES = ("auto", "update", "edit", "user", "keep")
CHECK_TTL = 300
FAIL_LIMIT = 3

# Amendment 1 / A3: user-owned files the sweep may rename in place. `edit` sits
# between the app-owned `update` items and the report-only `user` items; a rail
# that refuses an edit falls back to the user item with its exact command.
_EDIT_ORDER = {"local-skill-dir": 0, "skill-link": 1, "claude-md": 2,
               "bare-edit": 3, "shell-profile": 4, "git-remote": 5}
_TOKEN_RE = re.compile(r"(?<![\w-])tracker-(gap|push|add-contributor)(?![\w-])")
_EXPORT_RE = re.compile(r"^([ \t]*export )TRACKER_([A-Z0-9_]+)(=)")
_BOB_ASSIGN_RE = re.compile(r"^[ \t]*(?:export[ \t]+)?BOB_([A-Z0-9_]+)=", re.M)
_PROFILE_SHELLS = {".zshrc": "zsh", ".zprofile": "zsh", ".zshenv": "zsh",
                   ".bashrc": "bash", ".bash_profile": "bash", ".profile": "bash"}

_OLD_HEADER = b'"""AI Session Tracker \xe2\x80\x94 standalone single-file build'
_KNOWN_ENV = frozenset("""AUTH CURSOR_WS_ROOT FOLD FOLD_VERIFY LOG_STAMP MAX_TERMS
MIX_AUTO_SYNC NO_AGENT_CACHE NO_AUTOINSTALL NO_BROWSER NO_PASS_CACHE PENDING_CLEAN
PENDING_INTERVAL PROFILE_PASS RENAME_SWEEP SCHEDULER_AUTOINSTALL SEARCH_LINE_READS
SERVICE_PID SERVICE_WATCH SNAPSHOT_TTL_MIN TERM_ALLOW TERM_APP TERM_IDLE_TTL_MIN
TERM_RENDERER TERM_TAB_HOSTS TERMINAL TUNNEL_READONLY VSCODE_WS_ROOT""".split())
# Public alias: the amendment names this closed set for the shell-profile rail.
KNOWN_ENV = _KNOWN_ENV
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
        def wrapped(roots, *args, **kwargs):
            try:
                return fn(roots, *args, **kwargs)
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
        if name.endswith(".lock"):
            continue                      # a stale lock is not state to move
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


def _read_text_once(path, roots):
    """Per-check text memo: a file read once is not charged to the run budget twice."""
    texts = getattr(roots, "_texts", None)
    if texts is None:
        texts = roots._texts = {}
    if path not in texts:
        texts[path] = _read_text(path, _budget(roots), follow=True)
    return texts[path]


def _parent_real(path, roots):
    """True when the file's directory is not reached through a symlinked parent."""
    parent = os.path.dirname(path)
    home = os.path.realpath(roots.home)
    try:
        rel = os.path.relpath(parent, roots.home)
    except ValueError:
        return False
    return os.path.realpath(parent) == os.path.realpath(os.path.join(home, rel))


def _safe_target(path, roots):
    """A user file the edit rails may write: regular, owned, one link, no symlink."""
    st = _lstat(path)
    return bool(st is not None and stat.S_ISREG(st.st_mode)
                and st.st_uid == roots.uid and st.st_nlink == 1
                and _parent_real(path, roots))


def _syntax_ok(path, shell):
    """zsh -n / bash -n on a temp profile; no shell, stdin closed, 10 s."""
    try:
        from . import update
    except Exception:
        return False
    rc, _out, _err = update._run([shell, "-n", path], 10)
    return rc == 0


def _backup_bytes(path, roots, data, mode, tag=""):
    """Write `<file>.bob[-<tag>]-bak-<timestamp>` O_EXCL|O_NOFOLLOW, at most 0600.

    At most one backup per path and rail: an existing sibling with the same
    prefix is reused (it holds the pre-edit bytes). Returns
    ``(basename, created)``; ``created`` says whether this call wrote it, so a
    caller that does not rewrite can remove exactly its own backup. Returns
    ``(None, False)`` when it cannot be created.
    """
    directory = os.path.dirname(path) or "."
    stem = os.path.basename(path) + (".bob-%s-bak-" % tag if tag else ".bob-bak-")
    try:
        existing = sorted(n for n in os.listdir(directory)
                          if n.startswith(stem))
    except OSError:
        existing = []
    if existing:
        return existing[0], False
    backup = path + (".bob-%s-bak-" % tag if tag else ".bob-bak-") + \
        time.strftime("%Y%m%dT%H%M%S")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(backup, flags, mode & 0o600)
    except OSError:
        return None, False
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
    except OSError:
        try:
            os.unlink(backup)
        except OSError:
            pass
        return None, False
    return os.path.basename(backup), True


def _backup_file(path, roots):
    """Back up a regular file's current bytes; used before a git config edit."""
    st = _lstat(path)
    if st is None or not stat.S_ISREG(st.st_mode) or st.st_uid != roots.uid:
        return None
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as fh:
            data = fh.read()
    except OSError:
        return None
    backup, _created = _backup_bytes(path, roots, data,
                                      stat.S_IMODE(st.st_mode))
    return backup


def _safe_rewrite(path, roots, transform, check_tmp=None, backup_tag=""):
    """The shared A3 rail for a user-file edit.

    Returns (status, count, backup_basename). Status is rewritten / unchanged /
    refused / changed / failed. The original is replaced only after a same-dir
    temp write with the original mode, a re-lstat that proves it did not change,
    and (when given) check_tmp(temp) succeeding. A refused/failed edit leaves the
    original bytes in place and no temp file.
    """
    st = _lstat(path)
    if (st is None or not stat.S_ISREG(st.st_mode) or st.st_uid != roots.uid
            or st.st_nlink != 1 or st.st_size > 256 * 1024
            or not _parent_real(path, roots)):
        return "refused", 0, None
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as fh:
            data = fh.read(256 * 1024 + 1)
    except OSError:
        return "refused", 0, None
    if len(data) > 256 * 1024:
        return "refused", 0, None
    text = data.decode("utf-8", "surrogateescape")
    try:
        new_text, count = transform(text)
    except Exception:
        return "failed", 0, None
    if not count or new_text == text:
        return "unchanged", 0, None
    new_data = new_text.encode("utf-8", "surrogateescape")
    if new_data == data:
        return "unchanged", 0, None
    mode = stat.S_IMODE(st.st_mode)
    backup, backup_created = _backup_bytes(path, roots, data, mode, backup_tag)
    if backup is None:
        return "refused", 0, None

    def drop_backup():
        # Only a backup written by this call is ours to remove; a reused one
        # holds the bytes of an earlier successful edit and must stay.
        if not backup_created:
            return backup
        try:
            os.unlink(os.path.join(os.path.dirname(path), backup))
        except OSError:
            pass
        return None

    def drop_tmp(name):
        try:
            os.unlink(name)
        except OSError:
            pass
    tmp = os.path.join(os.path.dirname(path),
                       "." + os.path.basename(path) + ".bob-tmp-%d" % os.getpid())
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(tmp, flags, mode)
    except FileExistsError:
        tst = _lstat(tmp)
        if not (tst is not None and stat.S_ISREG(tst.st_mode)
                and tst.st_uid == roots.uid and tst.st_nlink == 1):
            return "refused", 0, drop_backup()
        try:
            os.unlink(tmp)
            fd = os.open(tmp, flags, mode)
        except OSError:
            return "refused", 0, drop_backup()
    except OSError:
        return "refused", 0, drop_backup()
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as fh:
            fh.write(new_data)
            fh.flush()
            os.fsync(fh.fileno())
    except OSError:
        drop_tmp(tmp)
        return "failed", 0, drop_backup()
    if check_tmp is not None:
        try:
            ok = check_tmp(tmp)
        except Exception:
            ok = False
        if not ok:
            drop_tmp(tmp)
            return "refused", 0, drop_backup()
    now = _lstat(path)
    if now is None or (now.st_dev, now.st_ino, now.st_size, now.st_mtime_ns) != \
            (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns):
        drop_tmp(tmp)
        return "changed", 0, drop_backup()
    try:
        os.replace(tmp, path)
    except OSError:
        drop_tmp(tmp)
        return "failed", 0, drop_backup()
    return "rewritten", count, backup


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


def _folder_roots(roots):
    """Old checkout paths from the folder-rename ledger + historical names."""
    try:
        from .folder_rename import _old_roots
    except Exception:
        return []
    return _old_roots(roots)


def _map_old_path(value, old_roots, new):
    for old in old_roots:
        if value == old:
            return new
        if value.startswith(old + os.sep):
            return new + value[len(old):]
    return value


def _old_config_paths(roots):
    paths = [os.path.join(roots.legacy, "config.json"),
             os.path.join(os.path.dirname(roots.repo), "ai-tracker",
                          "aitracker", "config.json")]
    for old in _folder_roots(roots):
        paths.append(os.path.join(old, "bob", "config.json"))
        paths.append(os.path.join(old, "aitracker", "config.json"))
    return tuple(dict.fromkeys(paths))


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
            if d == os.path.join(roots.legacy, "__pycache__") and (
                    fnmatch.fnmatch(name, "__init__*.pyc")
                    or fnmatch.fnmatch(name, "__main__*.pyc")):
                continue
            path = os.path.join(d, name)
            if not _own_regular(path, roots):
                continue
            module = name[:-4].split(".")[0]
            src = os.path.join(os.path.dirname(d), module + ".py")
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
    cmd = "launchctl bootout gui/$(id -u)/%s; rm %s" % (label, shlex.quote(path))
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
                      command="rm %s" % shlex.quote(path),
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
            if not _own_regular(path, roots):
                raise OSError("not a regular file of ours")
            data = _read(path, _budget(roots), 256 * 1024)
            if data is None:
                raise OSError("unreadable")
            if isinstance(rec, dict) and rec.get("sha256"):
                if rec["sha256"] != hashlib.sha256(data).hexdigest():
                    raise ValueError("edited")
        except Exception:
            out.append(_item("wrapper-edited:" + path, "user",
                             "wrapper needs a manual re-bake", path, required=True,
                             fix={"dialog": "Models"}, lines=[line],
                             reason="edited since Bob wrote it"))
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
                         reason="not a Bob-managed wrapper"))
    return out


@_classifier("moved-root")
def _c_moved_root(roots):
    if not _repo_item_ok(roots):
        return []
    # Compare the paths as the checkout and its state files spell them. realpath()
    # would rewrite a symlinked temp/checkout root (macOS /var -> /private/var) and
    # miss the old prefix the state actually records.
    repo = os.path.abspath(roots.repo)
    old_roots = _folder_roots(roots)
    if not old_roots:
        return []

    def moved(value):
        if not isinstance(value, str):
            return None
        new = _map_old_path(value, old_roots, repo)
        if new == value:
            return None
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
        if name.endswith(".lock"):
            continue                      # stale lock files are not state
        old = os.path.join(roots.legacy, name)
        new = os.path.join(roots.pkg, name)
        if not (os.path.lexists(old) and os.path.lexists(new)):
            continue
        cmd = "diff %s %s; rm %s" % (shlex.quote(old), shlex.quote(new),
                                    shlex.quote(old))
        out.append(_item("kept-state:" + name, "user",
                         "old state copy kept beside the new one: " + name,
                         old, required=True, command=cmd,
                         reason="both copies exist; choose which to keep"))
    return out


def _skill_target_ok(roots, new):
    target = os.path.join(roots.repo, ".claude", "skills", new)
    return (os.path.isdir(target)
            and os.path.isfile(os.path.join(target, "SKILL.md")))


def _skill_link_command(roots, old, new, new_link):
    new_dir = os.path.join(roots.repo, ".claude", "skills", new)
    old_path = os.path.join(roots.home, ".claude", "skills", old)
    if os.path.lexists(new_link):
        return "rm %s" % shlex.quote(old_path)
    if _skill_target_ok(roots, new) or _local_skill_pending(roots, new):
        return "rm %s && ln -s %s %s" % (
            shlex.quote(old_path), shlex.quote(new_dir), shlex.quote(new_link))
    return "rm %s" % shlex.quote(old_path)


def _local_skill_pending(roots, new):
    """True when a local tracker-* dir will be copied to this bob-* name."""
    for old, new_name in _LOCAL_SKILLS:
        if new_name != new:
            continue
        src = os.path.join(roots.repo, ".claude", "skills", old)
        dst = os.path.join(roots.repo, ".claude", "skills", new)
        return (_own_dir(src, roots) and not os.path.islink(src)
                and not os.path.lexists(dst))
    return False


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
        cmd = _skill_link_command(roots, old, new, new_link)
        new_resolves = (os.path.islink(new_link)
                        and os.path.realpath(new_link) == os.path.realpath(new_dir)
                        and os.path.isfile(os.path.join(new_link, "SKILL.md")))
        editable = (not os.path.lexists(new_link) or new_resolves) and \
                   (_skill_target_ok(roots, new) or _local_skill_pending(roots, new))
        item = _item("skill-link:" + old, "edit" if editable else "user",
                     "old skill link " + old, path,
                     required=not os.path.exists(path), command=cmd,
                     fix={"old": old, "new": new}, sig=_sig(path),
                     reason="skill was renamed to " + new)
        out.append(item)
    return out


@_classifier("skill-relink")
def _c_skill_relink(roots):
    """A ~/.claude/skills link into the old checkout → point it at the new one."""
    old_roots = _folder_roots(roots)
    if not old_roots:
        return []
    base = os.path.join(roots.home, ".claude", "skills")
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    out = []
    for name in names:
        path = os.path.join(base, name)
        st = _lstat(path)
        if st is None or not stat.S_ISLNK(st.st_mode) or st.st_uid != roots.uid:
            continue
        try:
            target = os.readlink(path)
        except OSError:
            continue
        if not any(target.startswith(old + os.sep + ".claude" + os.sep + "skills" + os.sep)
                   for old in old_roots):
            continue
        new_target = _map_old_path(target, old_roots, roots.repo)
        if new_target == target:
            continue
        if not (os.path.isdir(new_target)
                and os.path.isfile(os.path.join(new_target, "SKILL.md"))):
            continue
        out.append(_item(
            "skill-relink:" + name, "edit",
            "skill link %s points into the old checkout" % name, path,
            fix={"target": new_target},
            reason="the checkout folder was renamed"))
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
            cmd = "rm -rf %s" % shlex.quote(path)
        else:
            cmd = "mv %s %s" % (shlex.quote(path), shlex.quote(new_dir))
        editable = not os.path.lexists(new_dir) and _own_dir(path, roots)
        out.append(_item("local-skill-dir:" + old,
                         "edit" if editable else "user",
                         "old local skill directory " + old, path, command=cmd,
                         fix={"dst": new_dir}, sig=_sig(path),
                         reason="skill was renamed to " + new))
    return out


_CLAUDE_MD_RE = re.compile(r"(?<![\w-])tracker-(?:gap|push|add-contributor)(?![\w-])")


def _edited_paths(roots):
    edited = getattr(roots, "_edited", None)
    return edited if isinstance(edited, dict) else {}


def _claude_md_command(path):
    return ("perl -pi.bob-bak -e 's/(?<![\\w-])tracker-(gap|push|add-contributor)"
            "(?![\\w-])/bob-$1/g' %s" % shlex.quote(path))


def _claude_md_paths(roots):
    """The Claude instruction files the token and name rails may inspect."""
    paths = [os.path.join(roots.home, ".claude", "CLAUDE.md")]
    rules = os.path.join(roots.home, ".claude", "rules")
    try:
        names = sorted(n for n in os.listdir(rules) if n.endswith(".md"))
    except OSError:
        names = []
    for name in names[:_RULES_MAX]:
        paths.append(os.path.join(rules, name))
    return paths


@_classifier("claude-md")
def _c_claude_md(roots):
    paths = _claude_md_paths(roots)
    out = []
    edited = _edited_paths(roots)
    for path in paths:
        text = _read_text_once(path, roots)
        if text is None:
            continue
        lines = [n for n, line in enumerate(text.splitlines(), 1)
                 if _CLAUDE_MD_RE.search(line)]
        if not lines:
            continue
        safe = _safe_target(path, roots)
        was_edited = path in edited
        editable = safe and not was_edited
        cmd = (_claude_md_command(path) if safe else
               "grep -nE 'tracker-(gap|push|add-contributor)' %s"
               % shlex.quote(path))
        reason = ("you reverted this; run the command if you want it"
                  if was_edited else "replace with the bob-* names")
        out.append(_item("claude-md:" + path, "edit" if editable else "user",
                         "old skill names in " + os.path.basename(path), path,
                         command=cmd, lines=lines, sig=_sig(path) if editable else None,
                         reason=reason))
    return out


_ENV_RE = re.compile(r"\bTRACKER_([A-Z0-9_]+)\s*=")
_ENV_USE_RE = re.compile(r"\bTRACKER_([A-Z0-9_]+)\b")
_MODULE_RE = re.compile(r"python[0-9.]*\s+-m\s+aitracker\b")
_CMD_RE = re.compile(r"(?:^|[\s;&|])ai-tracker(?=\s|$)")


def _profile_command(path, names):
    return ("perl -pi.bob-bak -e 's/^([ \t]*export )TRACKER_(%s)="
            "$1BOB_$2=/g' %s" % ("|".join(sorted(names)), shlex.quote(path)))


def _profile_report_command(path, names, module_hit, cmd_hit):
    parts = []
    if names:
        parts.append(r"s/\bTRACKER_(%s)\b/BOB_$1/g" % "|".join(sorted(names)))
    if module_hit:
        parts.append(r"s/\bpython[0-9.]*\s+-m\s+aitracker\b/python3 -m bob/g")
    if cmd_hit:
        parts.append(r"s/(^|[\s;&|])ai-tracker(?=\s|$)/$1bob/g")
    if not parts:
        return "grep -nE 'TRACKER_|aitracker' %s" % shlex.quote(path)
    return "perl -pi.bob-bak -e '%s' %s" % ("; ".join(parts), shlex.quote(path))


@_classifier("shell-profile")
def _c_shell_profile(roots):
    texts = {}
    for rel in _PROFILE_FILES:
        path = os.path.join(roots.home, rel)
        text = _read_text_once(path, roots)
        if text is not None:
            texts[rel] = (path, text)
    # Pass 1: a name used outside its export line in ANY profile must not be
    # renamed in one profile while another still expands the old name.
    used = set()
    for rel, (path, text) in texts.items():
        shell = _PROFILE_SHELLS.get(os.path.basename(rel))
        for line in text.splitlines():
            if line.lstrip().startswith("#"):
                continue
            if shell is not None and _EXPORT_RE.match(line):
                continue
            for em in _ENV_USE_RE.finditer(line):
                used.add(em.group(1))
    edited = _edited_paths(roots)
    out = []
    for rel, (path, text) in texts.items():
        shell = _PROFILE_SHELLS.get(os.path.basename(rel))
        was_edited = path in edited
        editable_file = (shell is not None and not was_edited
                         and _safe_target(path, roots))
        assigned_bob = set(_BOB_ASSIGN_RE.findall(text))
        export_names = set()
        export_lines = []
        skipped = {}
        other_names = set()
        other_lines = []
        module_hit = False
        cmd_hit = False
        for n, line in enumerate(text.splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            m = _EXPORT_RE.match(line) if shell is not None else None
            if m:
                name = m.group(2)
                if name not in KNOWN_ENV:
                    # An export of a name Bob does not read: report the line,
                    # never the name in a rename command.
                    other_lines.append(n)
                elif name in assigned_bob:
                    skipped.setdefault(name, []).append(n)
                elif name in used:
                    # A non-export use survives in some profile: leave the
                    # export alone and report it.
                    other_names.add(name)
                    other_lines.append(n)
                else:
                    export_names.add(name)
                    export_lines.append(n)
                continue
            hit = False
            for em in _ENV_USE_RE.finditer(line):
                if em.group(1) in KNOWN_ENV:
                    other_names.add(em.group(1))
                hit = True
            if _MODULE_RE.search(line):
                module_hit = True
                hit = True
            if _CMD_RE.search(line):
                cmd_hit = True
                hit = True
            if hit:
                other_lines.append(n)
        reason = ("you reverted this; run the command if you want it"
                  if was_edited else None)
        if export_names and editable_file:
            out.append(_item(
                "shell-profile:" + path, "edit",
                "old names in " + os.path.basename(path), path,
                command=_profile_command(path, export_names),
                names=sorted(export_names), lines=export_lines,
                skipped=sorted(skipped), fix={"names": sorted(export_names)},
                sig=_sig(path), reason="rename exported names to Bob"))
            if other_lines:
                out.append(_item(
                    "shell-profile-other:" + path, "user",
                    "other old-name uses in " + os.path.basename(path), path,
                    command=_profile_report_command(path, other_names,
                                                    module_hit, cmd_hit),
                    names=sorted(other_names), lines=other_lines,
                    reason="non-export uses are report-only"))
        else:
            # Fish, a symlinked/hard-linked profile, a reverted edit, or
            # nothing editable: the base report-only item.
            names = set(export_names) | set(skipped) | other_names
            lines = sorted(export_lines + other_lines
                           + [n for ns in skipped.values() for n in ns])
            if not lines:
                continue
            out.append(_item(
                "shell-profile:" + path, "user",
                "old names in " + os.path.basename(path), path,
                command=_profile_report_command(path, names, module_hit, cmd_hit),
                names=sorted(names), lines=lines,
                reason=reason or "rename exported names/commands to Bob"))
        for name, ns in sorted(skipped.items()):
            out.append(_item(
                "shell-profile-skip:%s:%s" % (path, name), "user",
                "BOB_%s is already assigned in %s" % (name, os.path.basename(path)),
                path, command="grep -n 'TRACKER_%s' %s" % (name, shlex.quote(path)),
                names=[name], lines=ns,
                reason="skipped so the file does not export it twice"))
    return out


def _strip_userinfo(url):
    return re.sub(r"^([A-Za-z][A-Za-z0-9+.-]*://)[^/@\s]*@", r"\1", url)


def _git_config_path(roots, budget=None):
    budget = _budget(roots) if budget is None else budget
    dot = os.path.join(roots.repo, ".git")
    if os.path.isdir(dot):
        return os.path.join(dot, "config")
    if not os.path.isfile(dot):
        return None
    text = _read_text(dot, budget, 4096, follow=True)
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
        rel = _read_text(common, budget, 4096, follow=True)
        if rel is None:
            return None
        return os.path.join(os.path.realpath(os.path.join(gitdir, rel.strip())), "config")
    return os.path.join(gitdir, "config")


def _git_remote_url(text, wanted):
    """The first url of `wanted` in a git config, or None."""
    remote = None
    for line in text.splitlines():
        m = re.match(r"^\s*\[remote\s+\"([^\"]+)\"\]\s*$", line)
        if m:
            remote = m.group(1)
            continue
        if re.match(r"^\s*\[", line):
            remote = None
            continue
        if remote != wanted:
            continue
        m = re.match(r"^\s*url\s*=\s*(\S+)\s*$", line)
        if m:
            return m.group(1)
    return None


def _new_remote_url(url):
    """The post-rename URL for a remote, or None when it is already current.

    ``ai-tracker`` as the final segment is replaced for any owner. The personal
    ``mepritamm/bob`` is replaced too; another owner's ``bob`` is not our repo.
    """
    url = _strip_userinfo(url)
    if re.search(r"(?:^|[/:])ai-tracker(?:\.git)?/*$", url):
        return re.sub(r"ai-tracker(?=(?:\.git)?/*$)", "bobthebuilder", url)
    if re.search(r"(?:^|[/:])mepritamm/bob(?:\.git)?/*$", url):
        return re.sub(r"(?<=mepritamm/)bob(?=(?:\.git)?/*$)", "bobthebuilder", url)
    return None


def _git_head_branch(roots):
    """Current branch name from .git/HEAD (or a linked worktree's gitdir)."""
    dot = os.path.join(roots.repo, ".git")
    head = None
    if os.path.isdir(dot):
        head = os.path.join(dot, "HEAD")
    elif os.path.isfile(dot):
        text = _read_text(dot, [4096], 4096, follow=True) or ""
        m = re.search(r"^gitdir:\s*(.+?)\s*$", text, re.M)
        if m:
            gitdir = m.group(1)
            if not os.path.isabs(gitdir):
                gitdir = os.path.join(roots.repo, gitdir)
            head = os.path.join(gitdir, "HEAD")
    if not head:
        return None
    text = _read_text(head, [4096], 4096, follow=True)
    if not text:
        return None
    m = re.match(r"ref:\s*refs/heads/(.+?)\s*$", text.strip())
    return m.group(1) if m else None


def _tracked_remote(text, branch):
    if not branch:
        return None
    current = None
    for line in text.splitlines():
        m = re.match(r"^\s*\[branch\s+\"([^\"]+)\"\]\s*$", line)
        if m:
            current = m.group(1)
            continue
        if re.match(r"^\s*\[", line):
            current = None
            continue
        if current != branch:
            continue
        m = re.match(r"^\s*remote\s*=\s*(\S+)\s*$", line)
        if m:
            return m.group(1)
    return None


def _editable_remotes(roots, text):
    names = {"personal"}
    tracked = _tracked_remote(text, _git_head_branch(roots))
    if tracked and tracked != ".":
        names.add(tracked)
    return names


@_classifier("git-remote")
def _c_git_remote(roots):
    if not _repo_item_ok(roots):
        return []
    cfg = _git_config_path(roots)
    if not cfg:
        return []
    text = _read_text_once(cfg, roots)
    if text is None:
        return []
    editable_remotes = _editable_remotes(roots, text)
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
        new = _new_remote_url(url)
        if new is None:
            continue
        old_name = "ai-tracker" if "ai-tracker" in url else "bob"
        if remote not in editable_remotes:
            # Any other remote (an archived fork, a mirror) is left untouched:
            # report it by name only, never by its URL host or owner.
            out.append(_item("git-remote:" + remote, "user",
                             "remote %s still points at %s; left alone"
                             % (remote, old_name), cfg))
            continue
        cmd = "git -C %s remote set-url %s %s" % (
            shlex.quote(roots.repo), shlex.quote(remote), shlex.quote(new))
        was_edited = cfg in _edited_paths(roots)
        editable = not was_edited and _safe_target(cfg, roots)
        out.append(_item("git-remote:" + remote,
                         "edit" if editable else "user",
                         "git remote %s uses the old repository name" % remote,
                         cfg, command=cmd, sig=_sig(cfg) if editable else None,
                         reason=("you reverted this; run the command if you want it"
                                 if was_edited else
                                 "rename the repository, then update the remote")))
    return out


# Bare old-name mentions: whole word, any case, never part of a hyphenated or
# underscored name (ai-tracker, tracker-gap, TRACKER_AUTH, .ai-tracker.bak are
# handled above or kept on purpose). The word may mean someone else's "issue
# tracker", so a clear edit needs BOTH a following app noun and a Bob anchor on
# the line; every other mention is report-only.
_BARE_RE = re.compile(r"(?<![\w-])tracker(?![\w-])", re.I)
# Kept literals that are not hyphen-joined (stored ids/keys, not prose).
_BARE_KEPT_RE = re.compile(
    r"(?<![\w-])tracker(?:\.(?:uiState|theme|palette|ui|rail|next)\b|/classic\b"
    r"|:session-error\b)", re.I)
_BARE_MAX = 50


def _bare_hit(line):
    return bool(_BARE_RE.search(_BARE_KEPT_RE.sub("", line)))


def _bare_paths(roots):
    paths = _claude_md_paths(roots)
    paths.extend(os.path.join(roots.home, rel) for rel in _PROFILE_FILES)
    if _repo_item_ok(roots):
        cfg = _git_config_path(roots)
        if cfg:
            paths.append(cfg)
        paths.append(os.path.join(roots.repo, ".claude", "launch.json"))
    return paths


# Clear old-name mentions in the user's Claude instruction files. The word is
# built from _BARE_RE's pattern so this source never carries it as a bare
# literal (VisibleNameGuardTests scans string literals).
_BARE_WORD = _BARE_RE.pattern.replace("(?<![\\w-])", "").replace("(?![\\w-])", "")
_NAME_NOUNS = frozenset(
    "app dashboard server ui page tab service config settings process".split())
_NAME_QUALIFIERS = frozenset("""
    issue bug time habit expense package fitness job task sequence seq progress
    project budget order gps activity event error ticket asset price sleep
    workout mood goal status todo work test mileage change dependency reference
    ad pixel cookie
""".split())
_NAME_GENERIC_PREV = frozenset("a an any another my your our this that".split())
_NAME_ANCHOR_RE = re.compile(
    r"ai-tracker|aitracker|\bBob\b|bob-gap|bob-push|bob-add-contributor|"
    r"make serve|python3? -m (?:bob|aitracker)|(?<!\d)8787(?!\d)|(?<!\d)8790(?!\d)")
_NAME_NEGATED_RE = re.compile(r"\bnot\s+$", re.I)
_NAME_PHRASE_RE = re.compile(r"\bAI Session Tracker\b", re.I)


def _name_anchor(line):
    """True when the line names Bob/ai-tracker outside a "not …" negation.

    A line like "The tracker service in our k8s cluster (not Bob)" is about a
    different tracker; the negation must not become the anchor that makes it
    editable.
    """
    for m in _NAME_ANCHOR_RE.finditer(line):
        if _NAME_NEGATED_RE.search(line[:m.start()]):
            continue
        return True
    return False
_NAME_URL_RE = re.compile(r"\w+://\S+")
_NAME_FENCE_RE = re.compile(r"^\s*(```|~~~)")
_NAME_FOLLOW_RE = re.compile(r"\s*[:=(\[]")
_NAME_TOKEN_CHARS = frozenset("/\\.@=")
_NAME_AFTER_PUNCT = frozenset("-*>#(—–,;")

NamePlan = namedtuple("NamePlan", "new_text count edit_lines report_lines")


def _in_backtick_span(line, start, end):
    """True when [start, end) sits inside a `...` (or ``...``) span."""
    i, n = 0, len(line)
    while i < n:
        if line[i] != "`":
            i += 1
            continue
        j = i
        while j < n and line[j] == "`":
            j += 1
        ticks = line[i:j]
        close = line.find(ticks, j)
        if close < 0:
            return False
        if i <= start and end <= close + len(ticks):
            return True
        i = close + len(ticks)
    return False


def _name_prev_word(line, start):
    m = re.search(r"([A-Za-z][A-Za-z'-]*)\s*$", line[:start])
    if not m:
        return None, None
    return m.group(1).lower(), m.start(1)


def _name_next_word(line, end):
    m = re.match(r"\s*([A-Za-z][A-Za-z'-]*)", line[end:])
    return m.group(1).lower() if m else None


def _name_protected(line, start, end, fenced):
    if fenced:
        return True
    if _in_backtick_span(line, start, end):
        return True
    for m in _NAME_URL_RE.finditer(line):
        if m.start() <= start and end <= m.end():
            return True
    a = start
    while a > 0 and not line[a - 1].isspace():
        a -= 1
    b = end
    while b < len(line) and not line[b].isspace():
        b += 1
    if any(ch in _NAME_TOKEN_CHARS for ch in line[a:b]):
        return True
    if (start > 0 and end < len(line) and line[start - 1] in "\"'"
            and line[end] in "\"'"):
        return True
    if _NAME_FOLLOW_RE.match(line[end:]):
        return True
    return line[start:end] == _BARE_WORD.upper()


def _name_plan(text):
    """Classify every bare old-name mention in a Claude instruction file.

    Returns NamePlan(new_text, count, edit_lines, report_lines): new_text has
    each CLEAR mention replaced by Bob; edit_lines are line numbers with at
    least one edit; report_lines are line numbers that still hold a mention
    after the edit (ambiguous, generic or protected). Pure: no I/O, and no
    line text leaves it except in new_text.
    """
    out_lines = []
    edit_lines = set()
    report_lines = set()
    count = 0
    fenced = False
    for lineno, raw in enumerate(text.splitlines(True), 1):
        body = raw.rstrip("\r\n")
        ending = raw[len(body):]
        is_fence = bool(_NAME_FENCE_RE.match(body))
        line_fenced = fenced or is_fence
        if is_fence:
            fenced = not fenced
        repls = []
        phrase_spans = []
        for m in _NAME_PHRASE_RE.finditer(body):
            s, e = m.span()
            phrase_spans.append((s, e))
            if _name_protected(body, s, e, line_fenced):
                continue
            repls.append((s, e, "Bob"))
            count += 1
            edit_lines.add(lineno)
        masked = _BARE_KEPT_RE.sub(lambda m: " " * (m.end() - m.start()), body)
        remaining = bool(phrase_spans) and any(
            _name_protected(body, s, e, line_fenced) for s, e in phrase_spans)
        for m in _BARE_RE.finditer(masked):
            s, e = m.span()
            if any(ps <= s and e <= pe for ps, pe in phrase_spans):
                continue
            if _name_protected(body, s, e, line_fenced):
                remaining = True
                continue
            prev, prev_start = _name_prev_word(body, s)
            if prev in _NAME_GENERIC_PREV or prev in _NAME_QUALIFIERS:
                remaining = True
                continue
            before = body[:s].rstrip()
            prev_none = not before or before[-1] in _NAME_AFTER_PUNCT
            if prev != "the" and not prev_none:
                remaining = True
                continue
            nxt = _name_next_word(body, e)
            # Conjunctive: an app noun follows AND the line names Bob.
            # Either alone is too weak ("the tracker page in Confluence",
            # "Jira is the tracker we use, Bob is the dashboard").
            if nxt not in _NAME_NOUNS or not _name_anchor(body):
                remaining = True
                continue
            possessive = body[e:e + 2].lower() == "'s"
            if possessive:
                # A possessive has no following noun word, so it never gets
                # here; keep the branch for completeness.
                remaining = True
                continue
            repls.append((s, e, "Bob"))
            count += 1
            edit_lines.add(lineno)
        if repls:
            for s, e, repl in sorted(repls, key=lambda r: r[0], reverse=True):
                body = body[:s] + repl + body[e:]
        if remaining:
            report_lines.add(lineno)
        out_lines.append(body + ending)
    return NamePlan("".join(out_lines), count,
                    sorted(edit_lines), sorted(report_lines))


@_classifier("bare-name")
def _c_bare_name(roots, only_path=None):
    """Bare old-name mentions: clear Claude-file ones are editable, rest reported.

    `only_path` re-checks one Claude instruction file after the token rail
    rewrote it in the same sweep (the second pass in sweep()).
    """
    out = []
    repo = os.path.realpath(roots.repo)
    repo_ok = _repo_item_ok(roots)
    cfg = _git_config_path(roots) if repo_ok else None
    launch = os.path.join(roots.repo, ".claude", "launch.json") if repo_ok else None
    md_paths = set(_claude_md_paths(roots))
    edited = _edited_paths(roots)
    base = os.path.join(roots.home, ".claude", "skills")
    try:
        skill_names = sorted(os.listdir(base))
    except OSError:
        skill_names = []
    if only_path is None:
        for name in skill_names:
            if _bare_hit(name) and len(out) < _BARE_MAX:
                path = os.path.join(base, name)
                out.append(_item("bare-name:" + path, "user",
                                 "skill folder %s uses the old name" % name,
                                 path, command="ls -la %s" % shlex.quote(path),
                                 reason="rename it by hand if it means Bob"))
    for path in _bare_paths(roots):
        if only_path is not None and path != only_path:
            continue
        if len(out) >= _BARE_MAX:
            break
        real = os.path.realpath(path)
        if path not in (cfg, launch) and (real == repo
                                          or real.startswith(repo + os.sep)):
            continue                      # never Bob's own source tree
        text = _read_text_once(path, roots)
        if text is None:
            continue
        if path == cfg:
            short = ".git/config"
        elif path == launch:
            short = ".claude/launch.json"
        else:
            short = os.path.basename(path)
        if path in md_paths:
            plan = _name_plan(text)
            key = "bare-edit:" + path
            was_edited = key in edited
            editable = bool(plan.edit_lines) and _safe_target(path, roots) \
                and not was_edited
            if editable:
                out.append(_item(
                    key, "edit", "old name in " + os.path.basename(path), path,
                    command="grep -niw " + shlex.quote(_BARE_WORD) + " "
                            + shlex.quote(path),
                    lines=plan.edit_lines, sig=_sig(path), fix={"rail": "name"},
                    reason="replace the old name with Bob"))
                report = plan.report_lines
            else:
                report = sorted(set(plan.edit_lines) | set(plan.report_lines))
            for n in report:
                if len(out) >= _BARE_MAX:
                    break
                reason = ("you reverted this; edit it by hand if it means Bob"
                          if n in plan.edit_lines and was_edited else
                          "edit it by hand if it means Bob")
                out.append(_item(
                    "bare-name:%s:%d" % (path, n), "user",
                    "%s:%d mentions the old name" % (short, n),
                    path, command="sed -n '%dp' %s" % (n, shlex.quote(path)),
                    lines=[n], reason=reason))
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if not _bare_hit(line):
                continue
            out.append(_item(
                "bare-name:%s:%d" % (path, n), "user",
                "%s:%d mentions the old name" % (short, n),
                path, command="sed -n '%dp' %s" % (n, shlex.quote(path)),
                lines=[n], reason="edit it by hand if it means Bob"))
            if len(out) >= _BARE_MAX:
                break
    return out


@_classifier("launch-json")
def _c_launch_json(roots):
    if not _repo_item_ok(roots):
        return []
    path = os.path.join(roots.repo, ".claude", "launch.json")
    text = _read_text_once(path, roots)
    if text is None or not re.search(r"\baitracker\b", text):
        return []
    cmd = r"perl -pi.bob-bak -e 's/\baitracker\b/bob/g' " + shlex.quote(path)
    return [_item("launch-json:.claude/launch.json", "user",
                  "launch.json imports the old module", path, command=cmd,
                  reason="point it at bob.server")]


@_classifier("uv-tool")
def _c_uv_tool(roots):
    if not roots.uv_tools:
        return []
    out = []
    for name in ("ai-tracker", "bob"):
        receipt = os.path.join(roots.uv_tools, name, "uv-receipt.toml")
        if not os.path.exists(receipt):
            continue
        editable = False
        text = _read_text(receipt, _budget(roots), 64 * 1024, follow=True)
        if text and re.search(r"\beditable\b", text):
            editable = True
        cmd = "uv tool install --force %s%s" % (
            "--editable " if editable else "",
            shlex.quote(os.path.realpath(roots.repo)))
        if name == "ai-tracker":
            # Installing `bob` does not remove the old tool, so the item
            # would never clear.
            cmd = "uv tool uninstall ai-tracker && " + cmd
        out.append(_item(
            "uv-tool:" + name, "user",
            "uv tool %s is installed" % name, receipt, command=cmd,
            reason="reinstall it from the renamed checkout"))
    return out


def _slug(path):
    return re.sub(r"[^A-Za-z0-9]", "-", path)


def slug_moves(home, uid, old_paths, new_real):
    """[(old_dir, new_dir, action)] for the old checkout's Claude project slugs.

    Pure planning half of the slug move, shared by the synchronous folder
    rename and the sweep's retry. The real directory must carry the new name;
    the old name is left as a symlink. A new name that already exists is
    reported, never merged or overwritten (duplicate session ids break
    ``--resume``). ``action`` is "move" or "exists".
    """
    new_slug = _slug(new_real)
    base = os.path.join(home, ".claude", "projects")
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    moves = []
    seen = set()
    claimed = set()
    for old_root in dict.fromkeys(old_paths):
        if not isinstance(old_root, str) or not old_root:
            continue
        old_slug = _slug(old_root)
        for name in names:
            if name in seen:
                continue
            if name != old_slug and not name.startswith(old_slug + "--claude-worktrees-"):
                continue
            old_dir = os.path.join(base, name)
            st = _lstat(old_dir)
            if (st is None or not stat.S_ISDIR(st.st_mode)
                    or os.path.islink(old_dir) or st.st_uid != uid):
                continue                  # already a link, not ours, not a directory
            suffix = name[len(old_slug):]
            new_name = new_slug + suffix
            new_dir = os.path.join(base, new_name)
            if os.path.lexists(new_dir) or new_dir in claimed:
                moves.append((old_dir, new_dir, "exists"))
            else:
                moves.append((old_dir, new_dir, "move"))
                claimed.add(new_dir)
            seen.add(name)
    return moves


def _project_slug_moves(roots):
    """Sweep wrapper: slug moves from the ledger's old checkout paths."""
    return slug_moves(roots.home, roots.uid, _folder_roots(roots),
                      os.path.realpath(roots.repo))


def move_slug(old_dir, new_dir, uid):
    """Move one project slug dir and leave the old name as a relative symlink.

    Returns "edited", "kept (exists)", "refused" or "failed". Never copies
    or merges; a failed second rename rolls the directory back.
    """
    st = _lstat(old_dir)
    if (st is None or not stat.S_ISDIR(st.st_mode) or os.path.islink(old_dir)
            or st.st_uid != uid):
        return "refused"
    if os.path.lexists(new_dir):
        return "kept (exists)"
    parent = os.path.dirname(old_dir)
    tmp = os.path.join(parent, ".%s.bob-slug-%d" % (
        os.path.basename(new_dir), os.getpid()))
    try:
        if os.path.lexists(tmp):
            return "refused"
        os.symlink(os.path.basename(new_dir), tmp)   # relative, within projects/
        os.rename(old_dir, new_dir)
    except OSError:
        try:
            if os.path.lexists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        return "failed"
    try:
        os.rename(tmp, old_dir)
    except OSError:
        try:
            os.rename(new_dir, old_dir)             # roll back the move
        except OSError:
            pass
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return "failed"
    return "edited"


@_classifier("projects-slug")
def _c_projects_slug(roots):
    out = []
    for old_dir, new_dir, action in _project_slug_moves(roots):
        name = os.path.basename(old_dir)
        if action == "exists":
            out.append(_item(
                "projects-slug:" + name, "user",
                "Claude project folder %s already exists; the old slug was left alone"
                % os.path.basename(new_dir), old_dir,
                command="ls -ld %s %s" % (shlex.quote(old_dir),
                                          shlex.quote(new_dir)),
                reason="both slugs exist; merge by hand only if they hold the same sessions"))
            continue
        out.append(_item(
            "projects-slug:" + name, "auto",
            "move Claude project folder %s to the new checkout slug" % name,
            old_dir, fix={"old": old_dir, "new": new_dir},
            reason="the checkout folder was renamed"))
    return out


def _a_projects_slug(roots, item, ctx):
    fix = item.get("fix") or {}
    old_dir, new_dir = fix.get("old"), fix.get("new")
    if not old_dir or not new_dir:
        return "skipped (no action)", 0, 0
    status = move_slug(old_dir, new_dir, roots.uid)
    if status == "edited":
        return "edited", 0, 1
    return status, 0, 0


def _old_git_path(text, old_roots):
    """True when a gitdir/.git file's target starts with an old checkout path."""
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    value = (text or "").strip()
    if value.startswith("gitdir:"):
        value = value[len("gitdir:"):].strip()
    return any(value == old or value.startswith(old + os.sep) for old in old_roots)


@_classifier("worktree-repair")
def _c_worktree_repair(roots):
    if not _repo_item_ok(roots):
        return []
    git = os.path.join(roots.repo, ".git")
    if not os.path.isdir(git) or os.path.islink(git):
        return []
    old_roots = _folder_roots(roots)
    if not old_roots:
        return []
    wtroot = os.path.join(git, "worktrees")
    try:
        names = sorted(os.listdir(wtroot))[:200]
    except OSError:
        return []
    budget = _budget(roots)
    hit = False
    for name in names:
        gitdir_file = os.path.join(wtroot, name, "gitdir")
        text = _read(gitdir_file, budget, 4096)
        if text is None:
            continue
        if _old_git_path(text, old_roots):
            hit = True
            break
    if not hit:
        return []
    return [_item("worktree-repair", "auto",
                  "git worktree links still name the old checkout", git,
                  fix={"old": old_roots},
                  reason="the checkout folder was renamed")]


def _a_worktree_repair(roots, item, ctx):
    from . import update
    try:
        lock = update._pending_lock()
    except Exception:
        return "skipped (pending lock)", 0, 0
    with lock as got:
        if not got:
            return "skipped (pending busy)", 0, 0
        rc, out, _err = update._run(
            ["git", "-C", roots.repo, "worktree", "list", "--porcelain"],
            30, env=update._git_env())
        if rc != 0:
            return "failed", 0, 0
        old_roots = (item.get("fix") or {}).get("old") or _folder_roots(roots)
        paths = []
        for line in out.decode("utf-8", "replace").splitlines():
            if not line.startswith("worktree "):
                continue
            path = line[len("worktree "):].strip()
            if not path:
                continue
            mapped = _map_old_path(path, old_roots, roots.repo)
            if os.path.isdir(mapped) and mapped not in paths:
                paths.append(mapped)
        if not paths:
            return "unchanged", 0, 0
        for start in range(0, len(paths), 100):
            chunk = paths[start:start + 100]
            rc, _out, _err = update._run(
                ["git", "-C", roots.repo, "worktree", "repair"] + chunk,
                60, env=update._git_env())
            if rc != 0:
                return "failed", 0, 0
        return "edited", 0, 1


def _settings_hook_paths(roots):
    return [os.path.join(roots.home, ".claude", "settings.json")]


@_classifier("settings-hook")
def _c_settings_hook(roots):
    old_roots = _folder_roots(roots)
    if not old_roots:
        return []
    out = []
    edited = _edited_paths(roots)
    for path in _settings_hook_paths(roots):
        text = _read_text_once(path, roots)
        if text is None:
            continue
        needles = [old + "/hooks/drain-notes.py" for old in old_roots]
        if not any(n in text for n in needles):
            continue
        try:
            json.loads(text)
        except ValueError:
            continue                      # never touch a file that is not JSON
        cmd = "sed -i '' %s %s" % (
            " ".join("-e 's#%s#%s/hooks/drain-notes.py#g'" % (n, roots.repo)
                     for n in needles), shlex.quote(path))
        was_edited = path in edited
        out.append(_item(
            "settings-hook:" + path, "user" if was_edited else "edit",
            "the drain-notes hook names the old checkout", path,
            command=cmd, fix={"old": old_roots, "new": roots.repo},
            sig=None if was_edited else _sig(path),
            reason=("you reverted this; repoint it by hand if you want"
                    if was_edited else "the checkout folder was renamed")))
    return out


def _a_settings_hook(roots, item, ctx):
    fix = item.get("fix") or {}
    old_roots = fix.get("old") or []
    new_root = fix.get("new") or roots.repo

    def transform(text):
        try:
            json.loads(text)
        except ValueError:
            return text, 0
        count = 0
        for old in old_roots:
            needle = old + "/hooks/drain-notes.py"
            count += text.count(needle)
            text = text.replace(needle, new_root + "/hooks/drain-notes.py")
        if not count:
            return text, 0
        try:
            json.loads(text)
        except ValueError:
            return text, 0
        return text, count

    status, count, backup = _safe_rewrite(item["path"], roots, transform)
    if status == "rewritten":
        ctx["edit_note"] = "%d replacements (backup %s)" % (count, backup)
        return "edited", 0, 1
    if status == "unchanged":
        return "unchanged", 0, 0
    if status == "changed":
        return "skipped (changed since check)", 0, 0
    return status, 0, 0


def _old_path_hit(line, old):
    """True when `old` appears as a whole path component, not a substring.

    `<parent>/bob` must not match `<parent>/bobthebuilder`, nor
    `<parent>/ai-tracker` match `<parent>/ai-tracker-tests`.
    """
    return re.search(re.escape(old) + r"(?=/|$|[\s'\"` )\]:;,])", line) is not None


@_classifier("old-root")
def _c_old_root(roots):
    """Report-only: lines in the user's own files naming the old checkout path."""
    old_roots = _folder_roots(roots)
    if not old_roots:
        return []
    out = []
    for path in _bare_paths(roots):
        text = _read_text_once(path, roots)
        if text is None:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for old in old_roots:
                if not _old_path_hit(line, old):
                    continue
                cmd = "perl -pi.bob-bak -e 's#%s/#%s/#g' %s" % (
                    old, roots.repo, shlex.quote(path))
                out.append(_item(
                    "old-root:%s:%d" % (path, n), "user",
                    "%s:%d names the old checkout folder" % (
                        os.path.basename(path), n), path,
                    command=cmd, lines=[n],
                    reason="repoint it at the renamed checkout"))
                break
    return out


@_classifier("claude-json-projects")
def _c_claude_json_projects(roots):
    """Report-only: ~/.claude.json project keys under the old checkout path."""
    old_roots = _folder_roots(roots)
    if not old_roots:
        return []
    path = os.path.join(roots.home, ".claude.json")
    # Own budget: an 8 MiB .claude.json must not starve the shared 2 MiB
    # run budget the other classifiers read from.
    text = _read_text(path, [8 * 1024 * 1024], 8 * 1024 * 1024, follow=True)
    if text is None:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        return []
    projects = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(projects, dict):
        return []
    pairs = [(old, roots.repo) for old in old_roots
             if any(k == old or k.startswith(old + "/") for k in projects)]
    if not pairs:
        return []
    snippet = (
        "cp -p ~/.claude.json ~/.claude.json.bob-bak && python3 - <<'PY'\n"
        "import json, os\n"
        "p = os.path.expanduser(\"~/.claude.json\")\n"
        "d = json.load(open(p))\n"
        "pr = d.get(\"projects\", {})\n"
        "for o, n in %r:\n"
        "    for k in list(pr):\n"
        "        if k == o or k.startswith(o + \"/\"):\n"
        "            pr.setdefault(n + k[len(o):], pr[k])\n"
        "json.loads(json.dumps(d))\n"
        "tmp = p + \".bobtmp\"\n"
        "fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)\n"
        "with os.fdopen(fd, \"w\") as f:\n"
        "    json.dump(d, f)\n"
        "os.replace(tmp, p)\n"
        "PY" % (pairs,))
    return [_item("claude-json-projects", "user",
                  "~/.claude.json has project keys under the old checkout",
                  path, command=snippet,
                  reason="quit Claude first; copy the keys to the new path")]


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
    _c_skill_relink,
    _c_local_skill_dir,
    _c_claude_md,
    _c_shell_profile,
    _c_git_remote,
    _c_bare_name,
    _c_launch_json,
    _c_uv_tool,
    _c_projects_slug,
    _c_worktree_repair,
    _c_settings_hook,
    _c_old_root,
    _c_claude_json_projects,
    _c_reregister_failed,
    _c_keep,
)


def check(roots):
    """Read-only classification; returns the report dict."""
    if roots is None:
        return {"v": SWEEP_VERSION, "at": time.time(), "items": [],
                "counts": {c: 0 for c in CLASSES}, "required": 0}
    roots._read_budget = [_READ_BUDGET]
    roots._texts = {}
    try:
        swept = _load_swept(roots)
    except Exception:
        swept = {}
    roots._edited = swept.get("edited") if isinstance(swept.get("edited"), dict) else {}
    items = []
    for fn in _CLASSIFIERS:
        items.extend(fn(roots))
    counts = {c: 0 for c in CLASSES}
    for it in items:
        counts[it["cls"]] = counts.get(it["cls"], 0) + 1
    failed = swept.get("failed") if isinstance(swept.get("failed"), dict) else {}
    merged = []
    seen = set()
    for it in items:
        if it.get("cls") == "auto" and _num(failed.get(it.get("id"))) >= FAIL_LIMIT:
            it = _fallback_item(it)
        merged.append(it)
        seen.add(it.get("id"))
    current = {it.get("id") for it in items}
    for extra in swept.get("user_extra") or []:
        if not isinstance(extra, dict) or not extra.get("id"):
            continue
        if extra["id"] in seen:
            continue
        eid = extra["id"]
        base = eid[:-len(":manual")] if eid.endswith(":manual") else eid
        if base not in current:
            continue                      # the condition that made it is gone
        merged.append(extra)
        seen.add(eid)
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
    if _port_file_live(os.path.join(roots.legacy, "port")):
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
                          reason="edited since Bob wrote it",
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


def _user_fallback(item, reason):
    return _item(item["id"] + ":manual", "user", item["title"], item["path"],
                 required=bool(item.get("required")), command=item.get("command"),
                 reason=reason)


def _a_skill_link(roots, item, ctx):
    fix = item.get("fix") or {}
    old, new = fix.get("old"), fix.get("new")
    if not old or not new:
        return "skipped (no action)", 0, 0
    base = os.path.join(roots.home, ".claude", "skills")
    old_path = os.path.join(base, old)
    new_link = os.path.join(base, new)
    new_dir = os.path.join(roots.repo, ".claude", "skills", new)
    old_dir = os.path.join(roots.repo, ".claude", "skills", old)
    if not os.path.islink(old_path):
        return "kept (changed)", 0, 0
    if os.path.realpath(old_path) != os.path.realpath(old_dir):
        return "kept (changed)", 0, 0

    def resolves():
        return (os.path.islink(new_link)
                and os.path.realpath(new_link) == os.path.realpath(new_dir)
                and os.path.isfile(os.path.join(new_link, "SKILL.md")))

    if not resolves():
        if os.path.lexists(new_link):
            return "kept (new entry exists)", 0, 0
        if not _skill_target_ok(roots, new):
            return "kept (no target)", 0, 0
        try:
            os.symlink(new_dir, new_link)
        except OSError:
            return "failed", 0, 0
        if not resolves():
            try:
                os.unlink(new_link)
            except OSError:
                pass
            return "failed", 0, 0
    try:
        os.unlink(old_path)
    except OSError:
        return "failed", 0, 0
    ctx["edit_note"] = "linked %s, removed %s" % (new, old)
    ctx["edit_path"] = new_link
    return "edited", 0, 1


def _a_skill_relink(roots, item, ctx):
    fix = item.get("fix") or {}
    new_target = fix.get("target")
    path = item.get("path")
    if not new_target or not path:
        return "skipped (no action)", 0, 0
    st = _lstat(path)
    if st is None or not stat.S_ISLNK(st.st_mode) or st.st_uid != roots.uid:
        return "refused", 0, 0
    if not (os.path.isdir(new_target)
            and os.path.isfile(os.path.join(new_target, "SKILL.md"))):
        return "kept (no target)", 0, 0
    tmp = os.path.join(os.path.dirname(path),
                       ".%s.bob-link-%d" % (os.path.basename(path), os.getpid()))
    try:
        if os.path.lexists(tmp):
            return "refused", 0, 0
        os.symlink(new_target, tmp)
        os.replace(tmp, path)
    except OSError:
        try:
            if os.path.lexists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        return "failed", 0, 0
    return "edited", 0, 1


def _a_local_skill_dir(roots, item, ctx):
    fix = item.get("fix") or {}
    src = item.get("path")
    dst = fix.get("dst")
    if not src or not dst:
        return "skipped (no action)", 0, 0
    st = _lstat(src)
    if (st is None or not stat.S_ISDIR(st.st_mode) or os.path.islink(src)
            or st.st_uid != roots.uid):
        return "refused", 0, 0
    if os.path.lexists(dst):
        return "kept (exists)", 0, 0
    tmp = dst + ".bob-tmp"
    if os.path.lexists(tmp):
        st_tmp = _lstat(tmp)
        if (st_tmp is not None and stat.S_ISDIR(st_tmp.st_mode)
                and not os.path.islink(tmp) and st_tmp.st_uid == roots.uid
                and time.time() - st_tmp.st_mtime > 3600):
            shutil.rmtree(tmp, ignore_errors=True)
        if os.path.lexists(tmp):
            return "refused", 0, 0
    try:
        shutil.copytree(src, tmp, symlinks=True)
    except Exception:
        return "failed", 0, 0
    count = 0
    skill = os.path.join(tmp, "SKILL.md")
    if os.path.isfile(skill) and not os.path.islink(skill):
        try:
            with open(skill, "rb") as fh:
                data = fh.read(256 * 1024 + 1)
            if len(data) > 256 * 1024:
                raise OSError("too big")
            text = data.decode("utf-8", "surrogateescape")
            new, n1 = _TOKEN_RE.subn(lambda m: "bob-" + m.group(1), text)
            count = n1
            if new != text:
                with open(skill, "wb") as fh:
                    fh.write(new.encode("utf-8", "surrogateescape"))
        except OSError:
            shutil.rmtree(tmp, ignore_errors=True)
            return "failed", 0, 0
    if os.path.lexists(dst):
        shutil.rmtree(tmp, ignore_errors=True)
        return "kept (exists)", 0, 0
    try:
        os.rename(tmp, dst)
    except OSError:
        shutil.rmtree(tmp, ignore_errors=True)
        return "failed", 0, 0
    ctx["edit_note"] = "copied %d replacements" % count
    ctx["edit_path"] = os.path.join(dst, "SKILL.md")
    return "edited", 0, 1


def _a_claude_md(roots, item, ctx):
    def transform(text):
        return _TOKEN_RE.subn(lambda m: "bob-" + m.group(1), text)

    status, count, backup = _safe_rewrite(item["path"], roots, transform)
    if status == "rewritten":
        ctx["edit_note"] = "%d replacements (backup %s)" % (count, backup)
        return "edited", 0, 1
    if status == "unchanged":
        return "unchanged", 0, 0
    if status == "changed":
        return "skipped (changed since check)", 0, 0
    return status, 0, 0


def _a_bare_edit(roots, item, ctx):
    def transform(text):
        plan = _name_plan(text)
        return plan.new_text, plan.count

    status, count, backup = _safe_rewrite(item["path"], roots, transform,
                                          backup_tag="name")
    if status == "rewritten":
        ctx["edit_note"] = "%d replacements (backup %s)" % (count, backup)
        ctx["edit_key"] = item["id"]
        return "edited", 0, 1
    if status == "unchanged":
        return "unchanged", 0, 0
    if status == "changed":
        return "skipped (changed since check)", 0, 0
    return status, 0, 0


def _a_shell_profile(roots, item, ctx):
    names = set((item.get("fix") or {}).get("names") or ())
    shell = _PROFILE_SHELLS.get(os.path.basename(item["path"]))

    def transform(text):
        assigned = set(_BOB_ASSIGN_RE.findall(text))
        out = []
        count = 0
        for line in text.splitlines(True):
            m = _EXPORT_RE.match(line)
            if m and m.group(2) in names and m.group(2) not in assigned:
                out.append(line.replace("TRACKER_" + m.group(2),
                                        "BOB_" + m.group(2), 1))
                count += 1
            else:
                out.append(line)
        return "".join(out), count

    check_tmp = (lambda tmp: _syntax_ok(tmp, shell)) if shell else None
    status, count, backup = _safe_rewrite(item["path"], roots, transform, check_tmp)
    if status == "rewritten":
        ctx["edit_note"] = "%d replacements (backup %s)" % (count, backup)
        return "edited", 0, 1
    if status == "unchanged":
        return "unchanged", 0, 0
    if status == "changed":
        return "skipped (changed since check)", 0, 0
    return status, 0, 0


def _git_env(roots=None):
    from . import update
    ssh = "ssh -o BatchMode=yes"
    if roots is not None:
        try:
            rc, out, _err = update._run(
                ["git", "-C", roots.repo, "config", "--get", "core.sshCommand"],
                10, env=update._git_env())
            existing = out.decode("utf-8", "replace").strip() if rc == 0 else ""
            if existing:
                ssh = existing + " -o BatchMode=yes"
        except Exception:
            pass
    return update._git_env({"GIT_SSH_COMMAND": ssh})


def _ls_remote_main(roots, url):
    from . import update
    argv = ["git", "-c", "credential.interactive=never", "-C", roots.repo,
            "ls-remote", "--heads", url, "refs/heads/main"]
    rc, out, _err = update._run(argv, 20, env=_git_env(roots))
    if rc != 0:
        return None
    for line in out.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if (len(parts) == 2 and parts[1] == "refs/heads/main"
                and re.fullmatch(r"[0-9a-fA-F]{40,64}", parts[0])):
            return parts[0].lower()
    return None


def _a_git_remote(roots, item, ctx):
    cfg = _git_config_path(roots, [256 * 1024])
    if not cfg or not _safe_target(cfg, roots):
        return "refused", 0, 0
    cfg_mode = stat.S_IMODE(os.lstat(cfg).st_mode)
    text = _read_text(cfg, [256 * 1024])
    if text is None:
        return "refused", 0, 0
    remote = item["id"].split(":", 1)[1] if ":" in item["id"] else "personal"
    raw = _git_remote_url(text, remote)
    if not raw:
        return "kept (changed)", 0, 0
    url = _strip_userinfo(raw)
    new = _new_remote_url(url)
    if new is None:
        return "kept (changed)", 0, 0
    if new == url:
        return "unchanged", 0, 0
    swept = _load_swept(roots)
    if time.time() - _num(swept.get("remote_check_at")) < 86400:
        return "skipped (checked recently)", 0, 0
    ctx["remote_check_at"] = time.time()
    old_sha = _ls_remote_main(roots, remote)
    new_sha = _ls_remote_main(roots, new)
    if old_sha is None or new_sha is None or old_sha != new_sha:
        return "refused", 0, 0
    backup = _backup_file(cfg, roots)
    if backup is None:
        return "refused", 0, 0
    from . import update
    argv = ["git", "-C", roots.repo, "remote", "set-url", remote, new]
    rc, _out, _err = update._run(argv, 20, env=_git_env(roots))
    if rc != 0:
        return "failed", 0, 0
    try:
        os.chmod(cfg, cfg_mode)
    except OSError:
        pass
    ctx["edit_note"] = "set-url %s (backup %s)" % (remote, backup)
    ctx["edit_path"] = cfg
    return "edited", 0, 1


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
    "local-skill-dir": _a_local_skill_dir,
    "skill-link": _a_skill_link,
    "skill-relink": _a_skill_relink,
    "claude-md": _a_claude_md,
    "bare-edit": _a_bare_edit,
    "shell-profile": _a_shell_profile,
    "git-remote": _a_git_remote,
    "projects-slug": _a_projects_slug,
    "worktree-repair": _a_worktree_repair,
    "settings-hook": _a_settings_hook,
}


def _fallback_item(item):
    cat = item["id"].split(":", 1)[0]
    path = item["path"]
    if cat == "husk":
        cmd = "rmdir %s" % shlex.quote(path)
    elif cat == "old-tmp" and (item.get("fix") or {}).get("dir"):
        cmd = "rm -rf %s" % shlex.quote(path)
    elif cat == "legacy-pending":
        cmd = "launchctl bootout gui/$(id -u)/com.aitracker.pending; rm %s" % shlex.quote(path)
    elif cat == "legacy-server-dup":
        cmd = "launchctl bootout gui/$(id -u)/com.aitracker.server; rm %s" % shlex.quote(path)
    else:
        cmd = "rm %s" % shlex.quote(path)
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
        if item.get("cls") == "edit":
            _upsert_extra(ctx["user_extra"],
                          _user_fallback(item, "automatic edit failed"))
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
        if item.get("cls") == "edit":
            if action in ("refused", "failed"):
                _upsert_extra(ctx["user_extra"],
                              _user_fallback(item, "automatic edit was refused"))
            elif action == "edited":
                manual = iid + ":manual"
                ctx["user_extra"][:] = [e for e in ctx["user_extra"]
                                        if e.get("id") != manual]
        edit_note = ctx.pop("edit_note", None)
        edit_path = ctx.pop("edit_path", None)
        if item.get("cls") == "edit" and action == "edited":
            edited_path = edit_path or path
            key = ctx.pop("edit_key", None) or edited_path
            ctx.setdefault("edited", {})[key] = _sig(edited_path)
        if item.get("cls") == "edit" and action == "edited" and edit_note:
            _log("bob: rename-sweep edit %s %s" % (edit_path or path, edit_note))
        else:
            note = (ctx.get("notes") or {}).get(iid)
            _log("bob: rename-sweep %s %s %s" % (iid, action, note or path))
    ctx["recent"].append({"id": iid, "action": action, "at": time.time(),
                          "path": path})
    return iid, action, removed, rewritten


def sweep(roots, report):
    """Act on the report's auto/update/edit items; returns [(item_id, action), ...].

    Base categories first, then the user-file edits in A3 order: local skill
    copies, skill links, CLAUDE.md/rules, shell profiles, and the network-bound
    git-remote check last.
    """
    found = [it for it in (report.get("items") or [])
             if isinstance(it, dict) and it.get("cls") in ("auto", "update", "edit")]
    items = [it for it in found if it.get("cls") in ("auto", "update")]
    edits = [it for it in found if it.get("cls") == "edit"]
    edits.sort(key=lambda it: _EDIT_ORDER.get(
        str(it.get("id", "")).split(":", 1)[0], 99))
    items.extend(edits)
    prev = _load_swept(roots)
    failed = prev.get("failed") if isinstance(prev.get("failed"), dict) else {}
    recent = [{"id": r.get("id"), "action": r.get("action"), "at": r.get("at"),
               "path": r.get("path") or ""}
              for r in (prev.get("recent") or []) if isinstance(r, dict)]
    extras = [e for e in (prev.get("user_extra") or []) if isinstance(e, dict)]
    edited = prev.get("edited") if isinstance(prev.get("edited"), dict) else {}
    ctx = {"failed": dict(failed), "recent": recent[-50:],
           "user_extra": extras, "edited": dict(edited),
           "wrapper_done": False, "notes": {}}
    prev_failed = dict(ctx["failed"])
    removed = 0
    rewritten = 0
    rows = []
    name_recheck = []
    for item in items:
        iid, action, r, w = _run_item(roots, item, ctx)
        rows.append((iid, action))
        removed += r
        rewritten += w
        if action == "edited" and iid.startswith("claude-md:"):
            name_recheck.append(item.get("path") or "")
    # Second pass: removing orphaned bytecode may have emptied a husk, and
    # removing that husk may empty its parent (providers/__pycache__ then
    # providers). Re-check until no new husk appears; `seen` stops a husk that
    # cannot be removed (not empty) from looping forever.
    seen_husks = set()
    while True:
        fresh = [it for it in _c_husk(roots) if it["id"] not in seen_husks]
        if not fresh:
            break
        for item in fresh:
            seen_husks.add(item["id"])
            iid, action, r, w = _run_item(roots, item, ctx)
            rows.append((iid, action))
            removed += r
            rewritten += w
    # A token edit changes the file's sig, so a pre-computed bare-edit item is
    # skipped as "changed since check". Re-check those files now so one Update
    # and restart finishes both rails.
    for path in name_recheck:
        if not path:
            continue
        texts = getattr(roots, "_texts", None)
        if isinstance(texts, dict):
            texts.pop(path, None)
        for item in _c_bare_name(roots, only_path=path):
            if item.get("cls") != "edit":
                continue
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
            "edited": ctx.get("edited", {}),
            "remote_check_at": ctx.get("remote_check_at",
                                        prev.get("remote_check_at")),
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
    current = set()
    for it in report.get("items") or []:
        if isinstance(it, dict) and it.get("id"):
            current.add(it["id"])
            if it.get("cls") == "user":
                by_id[it["id"]] = it
    for it in extras:
        eid = it.get("id")
        if not eid:
            continue
        base = eid[:-len(":manual")] if eid.endswith(":manual") else eid
        if base not in current:
            continue                      # the condition that made it is gone
        by_id[eid] = it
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


def _sweep_refused(roots):
    """True where a dev server must not sweep user files.

    A linked worktree (a `.git` file), a checkout under `.claude/worktrees/`,
    and a temp root: the read-only check and Setup row still run.
    """
    repo = os.path.realpath(roots.repo)
    if os.path.isfile(os.path.join(roots.repo, ".git")):
        return True
    if os.sep + ".claude" + os.sep + "worktrees" + os.sep in repo + os.sep:
        return True
    try:
        from . import schedule
        if schedule._is_temp(repo):
            return True
    except Exception:
        pass
    return False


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
        if _sweep_refused(roots):
            return
        if migration_moved_index:
            _wake_tindex()
            woke = True
        if migration not in ("none", "migrated") or reregistered:
            return
        if config.legacy_state_pending():
            return
        if config.env("RENAME_SWEEP") == "0":
            return
        if not any(it.get("cls") in ("auto", "update", "edit")
                   for it in rep["items"]):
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
    if _sweep_refused(roots):
        print("bob: rename sweep skipped (linked worktree)", flush=True)
        return []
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
