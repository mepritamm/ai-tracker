"""Rename this checkout's folder to ``bobthebuilder`` once, before the server binds.

Runs only from ``bob/server.py`` ``run()`` at process start (after ``adopt_inherited``,
before ``_auto_migrate_state``), or from the CLI ``python3 -m bob --rename-folder``.
The old path is left as a permanent symlink to the new directory, so every recorded
old path — running sessions, hooks, jobs, worktrees, launchd — keeps resolving.
The process re-execs from the new path so ``config._HERE`` and every derived path
are the new string. Never copies, merges, deletes or overwrites a directory.
"""
import errno
import os
import plistlib
import socket
import stat
import sys
import time

from . import config, schedule, store

TARGET = "bobthebuilder"
MAX_FAILURES = 5


class Roots:
    """Injectable path table (mirrors rename_sweep.Roots) so tests stay hermetic."""

    def __init__(self, repo, home, agents, uid=None, service=False):
        self.repo = repo
        self.home = home
        self.agents = agents
        self.uid = os.getuid() if uid is None else uid
        self.service = bool(service)


def _pkg(repo):
    return os.path.join(repo, "bob")


def _ledger_path(roots, repo=None):
    return os.path.join(repo or roots.repo, "bob", "folder_rename.json")


def _load_ledger(roots):
    data = store._load_json(_ledger_path(roots), {})
    return data if isinstance(data, dict) else {}


def _write_ledger(roots, data, repo=None):
    path = _ledger_path(roots, repo)
    payload = dict(data)

    def mut(current):
        if current == payload:
            return False
        current.clear()
        current.update(payload)
        return True

    store._update_json(path, mut)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _log(line):
    try:
        sys.stderr.write(line + "\n")
        sys.stderr.flush()
    except Exception:
        pass


def _port_file_live(path):
    """True when `path` names a port accepting loopback connections."""
    try:
        with open(path) as fh:
            port = int(fh.read().strip())
    except (OSError, TypeError, ValueError):
        return False
    try:
        with socket.create_connection(("127.0.0.1", port), 0.3):
            return True
    except OSError:
        return False


def _git_toplevel(repo):
    """Read-only `git rev-parse --show-toplevel`; None on any failure."""
    try:
        from . import update
        rc, out, _err = update._run(
            ["git", "-C", repo, "rev-parse", "--show-toplevel"], 10,
            env=update._git_env())
    except Exception:
        return None
    if rc != 0:
        return None
    text = out.decode("utf-8", "replace").strip()
    return text or None


def _service_plist(roots):
    path = os.path.join(roots.agents, "com.bob.server.plist")
    try:
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_size > 1024 * 1024:
            return None
        with open(path, "rb") as fh:
            data = plistlib.load(fh)
    except (OSError, ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _service_owns(roots, repo):
    """True when a com.bob.server plist names this checkout as WorkingDirectory."""
    data = _service_plist(roots)
    if not data:
        return False
    wd = data.get("WorkingDirectory")
    if not isinstance(wd, str) or not wd:
        return False
    try:
        return os.path.realpath(wd) == os.path.realpath(repo)
    except OSError:
        return False


def _under_test():
    try:
        return bool(schedule._under_test())
    except Exception:
        return False


def _is_temp(path):
    try:
        return bool(schedule._is_temp(path))
    except Exception:
        return False


def _has_bob(name):
    return "bob" in (name or "").lower()


def _old_roots(roots):
    """Old checkout paths the post-rename repairs may rewrite.

    From the folder-rename ledger (``from`` / ``logical_from``) when it names this
    checkout, plus the historical ``<parent>/ai-tracker`` and ``<parent>/bob``
    spellings. An old path must be absent or a symlink resolving to this checkout.
    """
    repo = os.path.abspath(roots.repo)
    real = os.path.realpath(repo)
    out = []

    def add(path):
        if not isinstance(path, str) or not path:
            return
        path = os.path.abspath(path)
        if path in out:
            return
        if os.path.lexists(path):
            if not os.path.islink(path):
                return
            try:
                if os.path.realpath(path) != real:
                    return
            except OSError:
                return
        out.append(path)

    ledger = _load_ledger(roots)
    to = ledger.get("to")
    to_here = False
    if isinstance(to, str) and to:
        to_here = os.path.abspath(to) == repo
        if not to_here:
            try:
                to_here = os.path.realpath(to) == real
            except OSError:
                to_here = False
    if to_here:
        add(ledger.get("from"))
        add(ledger.get("logical_from"))
    parent = os.path.dirname(repo)
    add(os.path.join(parent, "ai-tracker"))
    add(os.path.join(parent, "bob"))
    return out


def _mapped(value, old, new):
    if value == old:
        return new
    if value.startswith(old + os.sep):
        return new + value[len(old):]
    return value


def _refusal(roots, reason, extra=None):
    ledger = _load_ledger(roots)
    if ledger.get("state") != "paused":
        data = {"v": 1, "state": "refused", "reason": reason,
                "at": time.time(), "failures": int(ledger.get("failures") or 0)}
        if extra:
            data.update(extra)
        _write_ledger(roots, data)
    return {"action": "refuse", "state": "refused", "reason": reason,
            "old": os.path.realpath(roots.repo),
            "new": os.path.join(os.path.dirname(os.path.realpath(roots.repo)), TARGET)}


def plan(roots):
    """Read-only decision: {action: rename|skip|refuse, reason, old, new}."""
    repo = os.path.abspath(roots.repo)
    real = os.path.realpath(repo)
    base = os.path.basename(real)
    parent = os.path.dirname(real)
    new = os.path.join(parent, TARGET)
    out = {"action": "skip", "reason": "", "old": real, "new": new}

    if _under_test():
        out["reason"] = "test run"
        return out
    if config.env("FOLDER_RENAME") == "0":
        out["reason"] = "disabled"
        return out
    if os.name == "nt":
        out["reason"] = "windows"
        return out
    if not os.path.isfile(os.path.join(_pkg(real), "__init__.py")):
        out["reason"] = "bundle"
        return out
    if _has_bob(base):
        out["reason"] = "already named"
        return out

    def refuse(reason):
        out.update({"action": "refuse", "reason": reason, "old": real,
                    "new": new})
        return out

    git = os.path.join(real, ".git")
    # A linked worktree / sub-checkout / temp root is not this install: skip
    # silently (no ledger, no failing Setup row, no mv command). Only a real
    # primary checkout gets the refusals below and their manual command.
    if not os.path.isdir(git) or os.path.islink(git):
        out["reason"] = "not a git checkout"
        return out
    top = _git_toplevel(real)
    if top is None or os.path.realpath(top) != real:
        out["reason"] = "not this checkout"
        return out
    if os.sep + ".claude" + os.sep + "worktrees" + os.sep in real + os.sep:
        out["reason"] = "linked worktree"
        return out
    if _is_temp(real):
        out["reason"] = "temp root"
        return out
    for marker in (os.path.join("Library", "Mobile Documents"),
                   os.path.join("Library", "CloudStorage")):
        if real.startswith(os.path.join(roots.home, marker) + os.sep):
            return refuse("synced folder")
    if os.path.lexists(new):
        return refuse("target exists")
    try:
        pst = os.lstat(parent)
        if pst.st_uid != roots.uid or not os.access(parent, os.W_OK | os.X_OK):
            return refuse("parent not writable")
    except OSError:
        return refuse("parent not writable")
    if os.path.lexists(os.path.join(git, "index.lock")):
        return refuse("git busy")
    wt = os.path.join(git, "worktrees")
    try:
        names = sorted(os.listdir(wt))
    except OSError:
        names = []
    for name in names:
        if os.path.lexists(os.path.join(wt, name, "index.lock")):
            return refuse("git busy")
    for rel in (("bob", "port"), ("aitracker", "port"), ("dist", "port")):
        if _port_file_live(os.path.join(real, *rel)):
            return refuse("another Bob is running")
    if not roots.service and _service_owns(roots, real):
        return refuse("service owns this checkout")
    ledger = _load_ledger(roots)
    if ledger.get("state") == "paused":
        return refuse("paused")
    out["action"] = "rename"
    out["reason"] = ""
    return out


def _record_failure(roots, old, new, reason):
    ledger = _load_ledger(roots)
    failures = int(ledger.get("failures") or 0) + 1
    state = "paused" if failures >= MAX_FAILURES else "failed"
    data = {"v": 1, "state": state, "from": old, "to": new,
            "logical_from": os.path.abspath(roots.repo), "at": time.time(),
            "failures": failures, "reason": reason}
    _write_ledger(roots, data)
    return {"action": "rename", "state": state, "from": old, "to": new,
            "failures": failures, "reason": reason}


def _move_project_slugs(roots, old, new, logical_from):
    """Move the Claude project slug dirs inside the folder rename (H1).

    Runs synchronously after the compat link, before the bind/ledger, so a
    ``claude`` started at the new path cannot create the new slug first and
    split the history. The sweep's projects-slug classifier stays as the retry.
    Never raises: a failure here leaves the sweep to report it.
    """
    moved = exists = 0
    try:
        from . import rename_sweep
        moves = rename_sweep.slug_moves(
            roots.home, roots.uid, [old, logical_from], new)
        for old_dir, new_dir, action in moves:
            if action == "exists":
                exists += 1
                continue
            status = rename_sweep.move_slug(old_dir, new_dir, roots.uid)
            if status == "edited":
                moved += 1
            elif status == "kept (exists)":
                exists += 1
    except Exception as exc:
        _log("bob: folder rename: slug move failed: %s" % type(exc).__name__)
    return moved, exists


def _rename_locked(roots, old, new, tmp, failures, now):
    """The symlink + two renames, the slug moves and the ledger, under the lock."""
    try:
        if os.path.lexists(tmp):
            return _record_failure(roots, old, new, "EEXIST")
        os.symlink(TARGET, tmp)             # relative: survives a move of <parent>
    except OSError as exc:
        return _record_failure(roots, old, new,
                               errno.errorcode.get(exc.errno, type(exc).__name__))
    try:
        os.rename(old, new)
    except OSError as exc:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return _record_failure(roots, old, new,
                               errno.errorcode.get(exc.errno, type(exc).__name__))
    try:
        os.rename(tmp, old)                 # the old path becomes the compat symlink
    except OSError as exc:
        try:
            os.rename(new, old)             # roll back; the old path is a directory again
        except OSError:
            pass
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return _record_failure(roots, old, new,
                               errno.errorcode.get(exc.errno, type(exc).__name__))
    logical_from = os.path.abspath(roots.repo)
    moved, exists = _move_project_slugs(roots, old, new, logical_from)
    data = {"v": 1, "state": "done", "from": old, "to": new,
            "logical_from": logical_from,
            "at": time.time() if now is None else now,
            "failures": failures, "reason": "",
            "slugs_moved": moved, "slugs_exist": exists}
    _write_ledger(roots, data, repo=new)
    _log("bob: checkout renamed %s -> %s (compat link kept)" % (old, new))
    return {"action": "rename", "state": "done", "from": old, "to": new,
            "logical_from": logical_from, "failures": failures,
            "reason": "", "slugs_moved": moved, "slugs_exist": exists}


def rename(roots, now=None):
    """Plan and perform the rename. Never execs. Returns the ledger-like result."""
    decision = plan(roots)
    if decision["action"] == "skip":
        return {"action": "skip", "state": "skipped", "reason": decision["reason"]}
    if decision["action"] == "refuse":
        return _refusal(roots, decision["reason"])
    old = os.path.realpath(roots.repo)
    parent = os.path.dirname(old)
    new = os.path.join(parent, TARGET)
    tmp = os.path.join(parent, ".bobthebuilder-link-%d" % os.getpid())
    ledger = _load_ledger(roots)
    failures = int(ledger.get("failures") or 0)
    from . import update
    try:
        lock = update._pending_lock()
    except Exception:
        return _refusal(roots, "pending busy")
    with lock as got:
        if not got:
            return _refusal(roots, "pending busy")
        return _rename_locked(roots, old, new, tmp, failures, now)


def _reexec(old, new, logical_from=None):
    """Map argv + PYTHONPATH from the old path to the new one and exec in place."""
    olds = [old]
    if logical_from and logical_from != old:
        olds.append(logical_from)

    def mapped(value):
        for source in olds:
            value = _mapped(value, source, new)
        return value

    argv = list(getattr(sys, "orig_argv", None)
                or [sys.executable, "-m", "bob", *sys.argv[1:]])
    argv = [mapped(a) for a in argv]
    pythonpath = os.environ.get("PYTHONPATH")
    if pythonpath:
        os.environ["PYTHONPATH"] = os.pathsep.join(
            mapped(p) for p in pythonpath.split(os.pathsep))
    try:
        os.chdir(new)
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except Exception:
                pass
        from . import update
        update._cloexec_all()
        os.execv(sys.executable, argv)
    except Exception as exc:
        _log("bob: folder rename: re-exec failed: %s" % type(exc).__name__)


def run_at_start(service=False):
    """Server start hook: plan, rename, re-exec. Never raises."""
    try:
        roots = default_roots(service)
        if roots is None:
            return None
        result = rename(roots)
        if result.get("action") == "refuse":
            _log("bob: folder rename skipped: %s" % result.get("reason"))
        elif result.get("state") == "done":
            _reexec(result["from"], result["to"],
                    result.get("logical_from"))
        return result
    except Exception as exc:
        _log("bob: folder rename failed: %s" % type(exc).__name__)
        return None


def status():
    """Read-only Setup row input; never writes."""
    try:
        roots = default_roots(bool(getattr(config, "SERVICE", False)))
        if roots is None:
            return None
        ledger = _load_ledger(roots)
        repo = os.path.realpath(roots.repo)
        name = os.path.basename(repo)
        if not ledger and not _has_bob(name):
            # A linked worktree / sibling checkout / temp root: no ledger,
            # no failing row, no command (M1).
            return None
        state = ledger.get("state") or "skip"
        old = ledger.get("from") or repo
        new = ledger.get("to") or os.path.join(os.path.dirname(repo), TARGET)
        cmd = "mv %s %s && ln -s %s %s" % (
            _shquote(old), _shquote(new), TARGET, _shquote(old))
        return {"state": state, "name": name, "from": old, "to": new,
                "reason": ledger.get("reason") or "", "command": cmd}
    except Exception:
        return None


def _shquote(text):
    return "'" + str(text).replace("'", "'\"'\"'") + "'"


def default_roots(service=False):
    """Build the path table; None for the bundle, a test run or import failure."""
    try:
        pkg = config._HERE
        if not os.path.isfile(os.path.join(pkg, "__init__.py")):
            return None
        if _under_test():
            return None
        repo = os.path.dirname(pkg)
        home = os.path.expanduser("~")
        return Roots(repo, home, os.path.join(home, "Library", "LaunchAgents"),
                     service=service)
    except Exception:
        return None


def run_cli(check_only=False):
    """`python3 -m bob --rename-folder [--check]`; never execs."""
    roots = default_roots(False)
    if roots is None:
        print("bob: folder rename unavailable in this build", flush=True)
        return 1
    decision = plan(roots)
    if check_only:
        print("bob: folder rename %s: %s (%s -> %s)" % (
            decision["action"], decision["reason"], decision["old"],
            decision["new"]), flush=True)
        return 0
    if decision["action"] == "refuse":
        print("bob: folder rename refused: %s" % decision["reason"], flush=True)
        return 1
    result = rename(roots)
    if result.get("state") == "done":
        print("bob: checkout renamed %s -> %s" % (
            result["from"], result["to"]), flush=True)
        return 0
    print("bob: folder rename %s: %s" % (
        result.get("state"), result.get("reason") or "nothing to do"), flush=True)
    return 0 if result.get("action") == "skip" else 1