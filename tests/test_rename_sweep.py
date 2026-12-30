"""Hermetic tests for the runtime stale-name check and sweep.

Every Roots path lives under a per-test temp dir.  The guard in setUp records
(and rejects) any unlink/rmdir/replace/rmtree outside that tree and any
launchctl/schtasks subprocess, so a fixture can never reach the real home,
LaunchAgents, logs, shell profiles or wrappers.
"""
import ast
import contextlib
import glob
import hashlib
import io
import json
import os
import plistlib
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from bob import config, models, rename_sweep, schedule, store

try:
    import fcntl
except ImportError:                       # Windows
    fcntl = None


def write(path, text="", mode=None):
    """Write a fixture file, creating parents.  Bytes stay bytes."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    if isinstance(text, bytes):
        with open(path, "wb") as fh:
            fh.write(text)
    else:
        with open(path, "w") as fh:
            fh.write(text)
    if mode is not None:
        os.chmod(path, mode)
    return path


def make_roots(tmp, name="ai-tracker"):
    """The brief's Roots fixture; every path is under tmp."""
    repo = os.path.join(tmp, name)
    pkg = os.path.join(repo, "bob")
    legacy = os.path.join(repo, "aitracker")
    home = os.path.join(tmp, "home")
    agents = os.path.join(home, "Library", "LaunchAgents")
    logs = os.path.join(home, "Library", "Logs")
    tdir = os.path.join(tmp, "t")
    tmp_root = os.path.join(tmp, "tmproot")
    uv = os.path.join(tmp, "uv")
    local = os.path.join(tmp, "local")
    for d in (pkg, legacy, agents, logs, tdir, tmp_root, uv, local):
        os.makedirs(d, exist_ok=True)
    write(os.path.join(pkg, "__init__.py"), "")
    write(os.path.join(legacy, "__init__.py"), "")
    write(os.path.join(legacy, "__main__.py"), "")
    return rename_sweep.Roots(
        repo, pkg, legacy, home, agents, logs, tdir, os.getuid(),
        tmp_root=tmp_root, uv_tools=uv, localappdata=local,
        report_file=os.path.join(pkg, "rename_sweep.json"))


def _item(report, iid, cls=None):
    found = [it for it in report.get("items", []) if it.get("id") == iid]
    if not found:
        raise AssertionError("missing item %r in %r" % (iid, [i.get("id") for i in report.get("items", [])]))
    if cls is not None:
        allowed = cls if isinstance(cls, (tuple, list, set)) else (cls,)
        if found[0].get("cls") not in allowed:
            raise AssertionError("item %r cls %r not in %r" % (iid, found[0].get("cls"), allowed))
    return found[0]


def _ids(report):
    return [it.get("id") for it in report.get("items", [])]


def _age(path, seconds):
    when = time.time() - seconds
    os.utime(path, (when, when))


def _plist(path, label, working_dir):
    write(path, plistlib.dumps({"Label": label, "WorkingDirectory": working_dir}))


def _snapshot_path(path):
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode):
        payload = ("link", os.readlink(path))
    elif stat.S_ISREG(st.st_mode):
        with open(path, "rb") as fh:
            payload = ("file", fh.read())
    else:
        payload = ("other", stat.S_IFMT(st.st_mode))
    return st.st_mtime_ns, payload


def _snapshot_tree(root):
    """(path, size, mtime_ns, sha256-or-link) for every entry under root."""
    out = {}
    for base, dirs, files in os.walk(root):
        dirs.sort()
        files.sort()
        for name in dirs + files:
            path = os.path.join(base, name)
            st = os.lstat(path)
            if stat.S_ISLNK(st.st_mode):
                payload = ("link", os.readlink(path))
            elif stat.S_ISREG(st.st_mode):
                with open(path, "rb") as fh:
                    payload = ("file", hashlib.sha256(fh.read()).hexdigest())
            else:
                payload = ("other", stat.S_IFMT(st.st_mode))
            out[os.path.relpath(path, root)] = (st.st_size, st.st_mtime_ns, payload)
    return out


class RenameSweepTests(unittest.TestCase):
    """Base class: a temp tree plus the hermeticity guard."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        fake_home = os.path.join(self.tmp.name, "home")
        os.makedirs(fake_home, exist_ok=True)
        p = mock.patch.dict(os.environ, {"HOME": fake_home,
                                         "USERPROFILE": fake_home})
        p.start()
        self.addCleanup(p.stop)
        self.fs_calls = []
        self.sub_calls = []
        self._guard_patches = []
        root = os.path.realpath(self.tmp.name)

        def guard_paths(label, paths):
            for path in paths:
                if isinstance(path, int):
                    continue
                if isinstance(path, bytes):
                    path = os.fsdecode(path)
                real = os.path.realpath(path)
                if real != root and not real.startswith(root + os.sep):
                    raise AssertionError(
                        "%s escaped the temp tree: %r -> %r" % (label, path, real))

        def path_wrapper(orig, label, nargs):
            def wrapped(*args, **kwargs):
                paths = list(args[:nargs])
                # shutil.rmtree's symlink-safe path passes basenames with
                # dir_fd; they are relative to the already-checked directory.
                if not any(kwargs.get(k) is not None for k in
                           ("dir_fd", "src_dir_fd", "dst_dir_fd")):
                    guard_paths(label, paths)
                self.fs_calls.append((label, paths))
                return orig(*args, **kwargs)
            # rename_sweep checks shutil.rmtree.avoids_symlink_attacks before
            # using it; the guard must not hide that capability.
            if hasattr(orig, "avoids_symlink_attacks"):
                wrapped.avoids_symlink_attacks = orig.avoids_symlink_attacks
            return wrapped

        def sub_wrapper(orig, label):
            def wrapped(argv, *args, **kwargs):
                self.sub_calls.append((label, argv))
                first = None
                if isinstance(argv, (list, tuple)) and argv:
                    first = argv[0]
                elif isinstance(argv, str):
                    first = argv.split()[0] if argv.split() else ""
                if first and os.path.basename(str(first)) in ("launchctl", "schtasks"):
                    raise AssertionError("%s invoked %r" % (label, argv))
                return orig(argv, *args, **kwargs)
            return wrapped

        for name, nargs in (("unlink", 1), ("remove", 1), ("rmdir", 1), ("replace", 2)):
            orig = getattr(os, name)
            p = mock.patch.object(os, name, path_wrapper(orig, "os." + name, nargs))
            p.start()
            self._guard_patches.append(p)
        orig_rmtree = __import__("shutil").rmtree
        p = mock.patch("shutil.rmtree", path_wrapper(orig_rmtree, "shutil.rmtree", 1))
        p.start()
        self._guard_patches.append(p)
        for name in ("run", "Popen"):
            orig = getattr(subprocess, name)
            p = mock.patch.object(subprocess, name, sub_wrapper(orig, "subprocess." + name))
            p.start()
            self._guard_patches.append(p)
        # The wrapper classifier must never read a real scanned wrapper.
        p = mock.patch.object(models, "_cached", lambda: [])
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        for p in reversed(self._guard_patches):
            p.stop()

    # -- fixture helpers -------------------------------------------------
    def roots(self, name, repo_name="ai-tracker"):
        base = os.path.join(self.tmp.name, name)
        os.makedirs(base, exist_ok=True)
        return make_roots(base, repo_name)

    def wrapper(self, roots, created=True, text=None, rec=None):
        path = os.path.join(roots.repo, "bin", "claude-mix")
        body = text if text is not None else (
            "#!/bin/sh\nCFG=%s\n" % os.path.join(roots.legacy, "config.json"))
        write(path, body, 0o755)
        if created:
            record = rec if rec is not None else {
                "config_dir": os.path.join(roots.repo, "cfg"),
                "port": 4010, "template": 0}
            write(os.path.join(roots.pkg, "mix.json"),
                  json.dumps({"created": {path: record}}))
        return path

    def legacy_plist(self, roots, label, working_dir=None):
        path = os.path.join(roots.agents, label + ".plist")
        _plist(path, label, working_dir if working_dir is not None else roots.repo)
        return path

    def check(self, roots):
        return rename_sweep.check(roots)

    def sweep(self, roots, report=None):
        return rename_sweep.sweep(roots, report if report is not None else self.check(roots))

    # -- hermeticity / cheap check --------------------------------------
    def test_default_roots_is_none_under_test(self):
        self.assertIsNone(rename_sweep.default_roots())

    def test_path_literals_only_in_default_roots(self):
        path = os.path.join(os.path.dirname(__file__), "..", "bob", "rename_sweep.py")
        with open(path) as fh:
            tree = ast.parse(fh.read(), path)
        banned_names = {"expanduser", "gettempdir"}

        class Visitor(ast.NodeVisitor):
            def visit_FunctionDef(self, node):
                if node.name == "default_roots":
                    return
                self.generic_visit(node)

            def visit_Name(self, node):
                if node.id in banned_names:
                    raise AssertionError("path literal helper %s outside default_roots" % node.id)
                self.generic_visit(node)

            def visit_Attribute(self, node):
                if node.attr in banned_names:
                    raise AssertionError("path literal helper %s outside default_roots" % node.attr)
                self.generic_visit(node)

            def visit_Constant(self, node):
                if isinstance(node.value, str):
                    if "LaunchAgents" in node.value or node.value == "/tmp":
                        raise AssertionError(
                            "path literal %r outside default_roots" % node.value)
                self.generic_visit(node)

        Visitor().visit(tree)

    def _rich_fixture(self, roots):
        """One physical item of every non-conflicting category."""
        repo, pkg, legacy = roots.repo, roots.pkg, roots.legacy
        write(os.path.join(legacy, ".bob-migrated"), "")
        os.makedirs(os.path.join(pkg, "gateway-settings"), exist_ok=True)
        write(os.path.join(pkg, "gateway-settings", ".keep"), "")
        os.symlink(os.path.join("..", "bob", "gateway-settings"),
                   os.path.join(legacy, "gateway-settings"))
        write(os.path.join(roots.home, ".ai-tracker-sched-optout"), "")
        # bytecode: keep the alias modules, orphan server + providers
        write(os.path.join(legacy, "__pycache__", "__init__.cpython-311.pyc"), "keep")
        write(os.path.join(legacy, "__pycache__", "__main__.cpython-311.pyc"), "keep")
        write(os.path.join(legacy, "__pycache__", "server.cpython-311.pyc"), "orphan")
        write(os.path.join(legacy, "providers", "__pycache__",
                           "oldmod.cpython-311.pyc"), "orphan")
        # an empty husk (web itself is non-empty, so only vendor is a finding)
        os.makedirs(os.path.join(legacy, "web", "vendor"), exist_ok=True)
        # old index cache + its new counterpart
        write(os.path.join(pkg, "index.db"), "new")
        write(os.path.join(legacy, "index.db"), "old")
        # legacy launchd jobs for this checkout, plus the Bob jobs
        self.legacy_plist(roots, "com.aitracker.pending")
        self.legacy_plist(roots, "com.bob.pending")
        self.legacy_plist(roots, "com.aitracker.server")
        self.legacy_plist(roots, "com.bob.server")
        write(os.path.join(roots.agents, "com.aitracker.server.plist.bob-bak"), "bak")
        _age(os.path.join(roots.agents, "com.aitracker.server.plist.bob-bak"), 700)
        write(os.path.join(roots.agents, "com.bob.server.plist.failed"), "failed")
        # old logs and lock (suppressed by the legacy plists, still part of the tree)
        for name in ("ai-tracker-server.log", "ai-tracker-pending.log"):
            path = os.path.join(roots.logs, name)
            write(path, "old log")
            _age(path, 8 * 86400)
        write(os.path.join(roots.home, ".ai-tracker-pending.lock"), "")
        # old standalone bundle + current bundle
        write(os.path.join(repo, "dist", "tracker.py"),
              rename_sweep._OLD_HEADER + b"\nold bundle\n")
        write(os.path.join(repo, "dist", "bob.py"), "new bundle")
        # old temp artifacts
        tunnel = os.path.join(roots.tmp_root, "aitracker-tunnel.log")
        write(tunnel, "old tmp")
        _age(tunnel, 7200)
        preflight = os.path.join(roots.tmp, "aitracker-preflight-old")
        os.makedirs(preflight)
        _age(preflight, 7200)
        # a Bob-created wrapper still baking the old config path
        self.wrapper(roots)
        # user-owned files: report only
        write(os.path.join(roots.home, ".zshrc"),
              "# export TRACKER_AUTH=s3cret-XYZ\nexport TRACKER_AUTH=s3cret-XYZ\n")
        write(os.path.join(roots.home, ".claude", "CLAUDE.md"),
              "Use tracker-gap and tracker-push.\n")
        write(os.path.join(repo, ".git", "config"),
              '[remote "origin"]\n\turl = git@github.com:acme/ai-tracker.git\n')
        write(os.path.join(repo, ".claude", "launch.json"),
              '{"module": "aitracker.server"}')
        write(os.path.join(roots.uv_tools, "ai-tracker", "uv-receipt.toml"), "")
        # the old checkout slug's project-memory directory
        old_root = os.path.join(os.path.dirname(repo), "ai-tracker")
        old_slug = rename_sweep._slug(old_root)
        os.makedirs(os.path.join(roots.home, ".claude", "projects",
                                  old_slug, "memory"), exist_ok=True)
        # old and new local skill dirs, and a live skill symlink
        write(os.path.join(repo, ".claude", "skills", "tracker-push", "SKILL.md"),
              "tracker-push\n")
        write(os.path.join(repo, ".claude", "skills", "tracker-gap", "SKILL.md"),
              "tracker-gap\n")
        write(os.path.join(repo, ".claude", "skills", "bob-gap", "SKILL.md"),
              "bob-gap\n")
        os.makedirs(os.path.join(roots.home, ".claude", "skills"), exist_ok=True)
        os.symlink(os.path.join(repo, ".claude", "skills", "tracker-gap"),
                   os.path.join(roots.home, ".claude", "skills", "tracker-gap"))
        return roots

    def test_check_is_read_only_and_cheap(self):
        roots = self._rich_fixture(self.roots("rich"))
        before = _snapshot_tree(self.tmp.name)
        start = time.perf_counter()
        report = self.check(roots)
        elapsed = time.perf_counter() - start
        after = _snapshot_tree(self.tmp.name)
        self.assertEqual(before, after)
        self.assertEqual(self.sub_calls, [])
        self.assertLess(elapsed, 0.05)
        self.assertGreaterEqual(report["counts"].get("auto", 0), 1)
        self.assertGreaterEqual(report["counts"].get("update", 0), 1)
        self.assertGreaterEqual(report["counts"].get("user", 0), 1)
        self.assertGreaterEqual(report["counts"].get("keep", 0), 1)
        self.assertNotIn("s3cret-XYZ", json.dumps(report))
        self.assertFalse(os.path.exists(roots.report_file))

    def test_substring_trap(self):
        roots = self.roots("substring")
        # The fixture's alias files are compatibility KEEPs, not stale names.
        for name in ("__init__.py", "__main__.py"):
            os.unlink(os.path.join(roots.legacy, name))
        write(os.path.join(roots.home, ".zshrc"),
              "cd ~/Projects/ai-tracker\n")
        self.assertEqual(self.check(roots)["items"], [])

    # -- classification table -------------------------------------------
    def test_classification_table(self):
        # orphan pyc vs the compatibility __init__ pyc
        r = self.roots("cls-pyc")
        write(os.path.join(r.legacy, "__pycache__", "server.cpython-311.pyc"), "x")
        _item(self.check(r), "pyc:aitracker/__pycache__/server.cpython-311.pyc", "auto")
        r = self.roots("cls-pyc-keep")
        keep = os.path.join(r.legacy, "__pycache__", "__init__.cpython-311.pyc")
        write(keep, "x")
        _item(self.check(r), "keep:" + keep, "keep")

        # every empty husk directory, each in its own fixture (nested dirs are
        # only empty one at a time)
        for rel in rename_sweep._HUSKS:
            r = self.roots("cls-husk-" + rel.replace("/", "-"))
            os.makedirs(os.path.join(r.repo, *rel.split("/")), exist_ok=True)
            _item(self.check(r), "husk:" + rel, "auto")

        # old index cache
        r = self.roots("cls-index")
        write(os.path.join(r.pkg, "index.db"), "new")
        write(os.path.join(r.legacy, "index.db"), "old")
        _item(self.check(r), "old-index:aitracker/index.db", "auto")

        if sys.platform == "darwin":
            r = self.roots("cls-pending")
            self.legacy_plist(r, "com.aitracker.pending")
            self.legacy_plist(r, "com.bob.pending")
            _item(self.check(r), "legacy-pending:com.aitracker.pending", "auto")

            r = self.roots("cls-foreign")
            self.legacy_plist(r, "com.aitracker.pending", "/somewhere/else")
            _item(self.check(r),
                  "foreign-legacy-plist:com.aitracker.pending", "user")

            r = self.roots("cls-server-dup")
            self.legacy_plist(r, "com.aitracker.server")
            self.legacy_plist(r, "com.bob.server")
            _item(self.check(r), "legacy-server-dup:com.aitracker.server", "auto")

            r = self.roots("cls-server-bak")
            bak = os.path.join(r.agents, "com.aitracker.server.plist.bob-bak")
            write(bak, "bak")
            _age(bak, 700)
            _item(self.check(r),
                  "legacy-server-bak:com.aitracker.server.plist.bob-bak", "auto")

        r = self.roots("cls-log")
        log = os.path.join(r.logs, "ai-tracker-server.log")
        write(log, "old")
        _age(log, 8 * 86400)
        _item(self.check(r), "old-logs:ai-tracker-server.log", "auto")

        r = self.roots("cls-lock")
        write(os.path.join(r.home, ".ai-tracker-pending.lock"), "")
        _item(self.check(r), "old-lock:.ai-tracker-pending.lock", "auto")

        r = self.roots("cls-bundle")
        write(os.path.join(r.repo, "dist", "tracker.py"),
              rename_sweep._OLD_HEADER + b"\nold")
        write(os.path.join(r.repo, "dist", "bob.py"), "new")
        _item(self.check(r), "old-bundle:dist/tracker.py", "auto")

        r = self.roots("cls-tmp")
        tmp_log = os.path.join(r.tmp_root, "aitracker-tunnel.log")
        write(tmp_log, "old")
        _age(tmp_log, 7200)
        _item(self.check(r), "old-tmp:aitracker-tunnel.log", "auto")

        r = self.roots("cls-wrapper")
        wrapper = self.wrapper(r)
        _item(self.check(r), "wrapper-keycmd:" + wrapper, "update")

        r = self.roots("cls-moved", "bob")
        old_root = os.path.join(os.path.dirname(r.repo), "ai-tracker")
        os.makedirs(os.path.join(r.repo, "proj"))
        write(os.path.join(r.pkg, "last_terms.json"), json.dumps(
            {"s1": {"cwd": os.path.join(old_root, "proj")}}))
        _item(self.check(r), "moved-root:last_terms.json", "update")

        r = self.roots("cls-kept-state")
        write(os.path.join(r.legacy, "flags.json"), "{}")
        write(os.path.join(r.pkg, "flags.json"), "{}")
        _item(self.check(r), "kept-state:flags.json", "user")

        r = self.roots("cls-skill")
        target = os.path.join(r.repo, ".claude", "skills", "tracker-gap")
        write(os.path.join(target, "SKILL.md"), "old")
        os.makedirs(os.path.join(r.home, ".claude", "skills"), exist_ok=True)
        os.symlink(target, os.path.join(r.home, ".claude", "skills", "tracker-gap"))
        _item(self.check(r), "skill-link:tracker-gap", ("user", "edit"))

        r = self.roots("cls-claude-md")
        cmd = os.path.join(r.home, ".claude", "CLAUDE.md")
        write(cmd, "use tracker-gap\n")
        _item(self.check(r), "claude-md:" + cmd, ("user", "edit"))

        r = self.roots("cls-profile")
        profile = os.path.join(r.home, ".zshrc")
        write(profile, "export TRACKER_AUTH=s3cret-XYZ\n")
        _item(self.check(r), "shell-profile:" + profile, ("user", "edit"))

        r = self.roots("cls-git")
        write(os.path.join(r.repo, ".git", "config"),
              '[remote "origin"]\n\turl = git@github.com:acme/ai-tracker.git\n')
        _item(self.check(r), "git-remote:origin", ("user", "edit"))

        r = self.roots("cls-launch")
        write(os.path.join(r.repo, ".claude", "launch.json"),
              '{"module": "aitracker.server"}')
        _item(self.check(r), "launch-json:.claude/launch.json", "user")

        r = self.roots("cls-uv")
        write(os.path.join(r.uv_tools, "ai-tracker", "uv-receipt.toml"), "")
        _item(self.check(r), "uv-tool:ai-tracker", "user")

        r = self.roots("cls-slug", "bob")
        old_root = os.path.join(os.path.dirname(r.repo), "ai-tracker")
        old_slug = __import__("re").sub(r"[^A-Za-z0-9]", "-", old_root)
        os.makedirs(os.path.join(r.home, ".claude", "projects", old_slug, "memory"))
        _item(self.check(r), "projects-slug:" + old_slug, "auto")

        r = self.roots("cls-reregister")
        write(os.path.join(r.agents, "com.bob.server.plist.failed"), "failed")
        _item(self.check(r), "reregister-failed:com.bob.server", "user")

        r = self.roots("cls-local-skill")
        write(os.path.join(r.repo, ".claude", "skills", "tracker-push", "SKILL.md"),
              "tracker-push\n")
        _item(self.check(r), "local-skill-dir:tracker-push", ("user", "edit"))

    # -- AUTO: one check -> sweep -> assert per category ------------------
    def test_auto_pyc_orphans_kept_and_symlinks(self):
        r = self.roots("auto-pyc")
        cache = os.path.join(r.legacy, "__pycache__")
        write(os.path.join(cache, "__init__.cpython-311.pyc"), "keep")
        write(os.path.join(cache, "__main__.cpython-311.pyc"), "keep")
        write(os.path.join(cache, "server.cpython-311.pyc"), "orphan")
        write(os.path.join(cache, "cli.cpython-311.pyc"), "orphan")
        write(os.path.join(cache, "notes.txt"), "keep")
        write(os.path.join(r.legacy, "providers", "__pycache__",
                           "oldmod.cpython-311.pyc"), "orphan")
        outside = os.path.join(self.tmp.name, "pyc-target.pyc")
        write(outside, "target")
        os.symlink(outside, os.path.join(cache, "linked.cpython-311.pyc"))
        report = self.check(r)
        ids = _ids(report)
        self.assertIn("pyc:aitracker/__pycache__/server.cpython-311.pyc", ids)
        self.assertIn("pyc:aitracker/__pycache__/cli.cpython-311.pyc", ids)
        self.assertIn("pyc:aitracker/providers/__pycache__/oldmod.cpython-311.pyc", ids)
        self.assertNotIn("pyc:aitracker/__pycache__/linked.cpython-311.pyc", ids)
        self.sweep(r, report)
        for name in ("server.cpython-311.pyc", "cli.cpython-311.pyc"):
            self.assertFalse(os.path.exists(os.path.join(cache, name)))
        for name in ("__init__.cpython-311.pyc", "__main__.cpython-311.pyc", "notes.txt"):
            self.assertTrue(os.path.isfile(os.path.join(cache, name)))
        self.assertTrue(os.path.islink(os.path.join(cache, "linked.cpython-311.pyc")))
        self.assertTrue(os.path.isfile(outside))
        self.assertFalse(os.path.exists(os.path.join(
            r.legacy, "providers", "__pycache__", "oldmod.cpython-311.pyc")))

        # a symlinked __pycache__ is never traversed
        r2 = self.roots("auto-pyc-linked-cache")
        real_cache = os.path.join(self.tmp.name, "real-pycache")
        os.makedirs(real_cache)
        write(os.path.join(real_cache, "server.cpython-311.pyc"), "orphan")
        os.symlink(real_cache, os.path.join(r2.legacy, "__pycache__"))
        report = self.check(r2)
        self.assertFalse([i for i in _ids(report) if i.startswith("pyc:")])
        self.sweep(r2, report)
        self.assertTrue(os.path.islink(os.path.join(r2.legacy, "__pycache__")))
        self.assertTrue(os.path.isfile(os.path.join(real_cache, "server.cpython-311.pyc")))

    def test_auto_husk_bottom_up_and_nonempty_kept(self):
        r = self.roots("auto-husk")
        os.makedirs(os.path.join(r.legacy, "web", "vendor"))
        report = self.check(r)
        self.assertIn("husk:aitracker/web/vendor", _ids(report))
        self.assertNotIn("husk:aitracker/web", _ids(report))
        self.sweep(r, report)
        self.assertFalse(os.path.exists(os.path.join(r.legacy, "web")))

        r2 = self.roots("auto-husk-providers")
        os.makedirs(os.path.join(r2.legacy, "providers", "__pycache__"))
        report = self.check(r2)
        self.assertIn("husk:aitracker/providers/__pycache__", _ids(report))
        self.assertNotIn("husk:aitracker/providers", _ids(report))
        self.sweep(r2, report)
        self.assertFalse(os.path.exists(os.path.join(r2.legacy, "providers")))

        r3 = self.roots("auto-husk-nonempty")
        os.makedirs(os.path.join(r3.legacy, "web"))
        write(os.path.join(r3.legacy, "web", "keep.txt"), "keep")
        report = self.check(r3)
        self.assertFalse([i for i in _ids(report) if i.startswith("husk:")])
        self.sweep(r3, report)
        self.assertTrue(os.path.isfile(os.path.join(r3.legacy, "web", "keep.txt")))

    def test_auto_old_index_guards_and_happy_path(self):
        # destination bob/index.db absent -> no item
        r = self.roots("auto-index-no-new")
        write(os.path.join(r.legacy, "index.db"), "old")
        self.assertFalse([i for i in _ids(self.check(r)) if i.startswith("old-index:")])

        # non-empty old WAL -> no item
        r = self.roots("auto-index-wal")
        write(os.path.join(r.pkg, "index.db"), "new")
        write(os.path.join(r.legacy, "index.db"), "old")
        write(os.path.join(r.legacy, "index.db-wal"), "live")
        self.assertFalse([i for i in _ids(self.check(r)) if i.startswith("old-index:")])

        # symlinked old index -> no item
        r = self.roots("auto-index-link")
        write(os.path.join(r.pkg, "index.db"), "new")
        target = os.path.join(self.tmp.name, "index-target")
        write(target, "old")
        os.symlink(target, os.path.join(r.legacy, "index.db"))
        self.assertFalse([i for i in _ids(self.check(r)) if i.startswith("old-index:")])
        self.assertTrue(os.path.isfile(target))

        # live port -> the action keeps it
        r = self.roots("auto-index-live")
        write(os.path.join(r.pkg, "index.db"), "new")
        write(os.path.join(r.legacy, "index.db"), "old")
        report = self.check(r)
        self.assertIn("old-index:aitracker/index.db", _ids(report))
        with mock.patch.object(rename_sweep, "_port_file_live", return_value=True):
            rows = self.sweep(r, report)
        self.assertIn(("old-index:aitracker/index.db", "kept (live)"), rows)
        self.assertTrue(os.path.isfile(os.path.join(r.legacy, "index.db")))

        # happy path: all three old cache files go
        r = self.roots("auto-index-happy")
        write(os.path.join(r.pkg, "index.db"), "new")
        for name in ("index.db", "index.db-wal", "index.db-shm"):
            write(os.path.join(r.legacy, name), "" if name != "index.db" else "old")
        report = self.check(r)
        self.assertEqual(len([i for i in _ids(report) if i.startswith("old-index:")]), 3)
        self.sweep(r, report)
        for name in ("index.db", "index.db-wal", "index.db-shm"):
            self.assertFalse(os.path.exists(os.path.join(r.legacy, name)))

    @unittest.skipUnless(sys.platform == "darwin", "launchd-only classifier")
    def test_auto_legacy_pending_ours_and_foreign(self):
        r = self.roots("auto-pending")
        self.legacy_plist(r, "com.aitracker.pending")
        self.legacy_plist(r, "com.bob.pending")
        report = self.check(r)
        _item(report, "legacy-pending:com.aitracker.pending", "auto")
        with mock.patch.object(schedule, "sched_status",
                               return_value={"installed": True, "root_exists": True}), \
             mock.patch.object(schedule, "_remove_legacy_jobs", return_value=True) as remove:
            rows = self.sweep(r, report)
        self.assertIn(("legacy-pending:com.aitracker.pending", "removed"), rows)
        remove.assert_called_once_with(labels=(schedule.LEGACY_LABEL,))

        r = self.roots("auto-pending-foreign")
        self.legacy_plist(r, "com.aitracker.pending", "/somewhere/else")
        report = self.check(r)
        _item(report, "foreign-legacy-plist:com.aitracker.pending", "user")
        with mock.patch.object(schedule, "_remove_legacy_jobs", return_value=True) as remove:
            self.sweep(r, report)
        remove.assert_not_called()

    @unittest.skipUnless(sys.platform == "darwin", "launchd-only classifier")
    def test_auto_legacy_server_dup_guards(self):
        r = self.roots("auto-server-dup")
        self.legacy_plist(r, "com.aitracker.server")
        self.legacy_plist(r, "com.bob.server")
        report = self.check(r)
        _item(report, "legacy-server-dup:com.aitracker.server", "auto")
        with mock.patch.dict(os.environ, {"XPC_SERVICE_NAME": "com.bob.server"}), \
             mock.patch.object(schedule, "_sched_run",
                               return_value=mock.Mock(returncode=0)), \
             mock.patch.object(schedule, "_remove_legacy_jobs", return_value=True) as remove:
            rows = self.sweep(r, report)
        self.assertIn(("legacy-server-dup:com.aitracker.server", "removed"), rows)
        remove.assert_called_once_with(labels=(schedule.LEGACY_SVC_LABEL,))

        # running as the legacy job: the check itself stays silent
        r = self.roots("auto-server-dup-xpc")
        self.legacy_plist(r, "com.aitracker.server")
        self.legacy_plist(r, "com.bob.server")
        with mock.patch.dict(os.environ, {"XPC_SERVICE_NAME": "com.aitracker.server"}):
            report = self.check(r)
            self.assertNotIn("legacy-server-dup:com.aitracker.server", _ids(report))
            with mock.patch.object(schedule, "_remove_legacy_jobs", return_value=True) as remove:
                self.sweep(r, report)
            remove.assert_not_called()

        # Bob's job is not loaded: no removal
        r = self.roots("auto-server-dup-unloaded")
        self.legacy_plist(r, "com.aitracker.server")
        self.legacy_plist(r, "com.bob.server")
        report = self.check(r)
        with mock.patch.object(schedule, "_sched_run",
                               return_value=mock.Mock(returncode=1)), \
             mock.patch.object(schedule, "_remove_legacy_jobs", return_value=True) as remove:
            rows = self.sweep(r, report)
        self.assertIn(("legacy-server-dup:com.aitracker.server", "kept (not loaded)"), rows)
        remove.assert_not_called()

    @unittest.skipUnless(sys.platform == "darwin", "launchd-only classifier")
    def test_auto_legacy_server_bak_guards(self):
        r = self.roots("auto-bak-young")
        bak = os.path.join(r.agents, "com.aitracker.server.plist.bob-bak")
        write(bak, "bak")
        _age(bak, 60)
        self.assertNotIn("legacy-server-bak:com.aitracker.server.plist.bob-bak",
                         _ids(self.check(r)))

        r = self.roots("auto-bak-failed")
        bak = os.path.join(r.agents, "com.aitracker.server.plist.bob-bak")
        write(bak, "bak")
        _age(bak, 700)
        write(os.path.join(r.agents, "com.bob.server.plist.failed"), "failed")
        self.assertNotIn("legacy-server-bak:com.aitracker.server.plist.bob-bak",
                         _ids(self.check(r)))

        r = self.roots("auto-bak-happy")
        bak = os.path.join(r.agents, "com.aitracker.server.plist.bob-bak")
        write(bak, "bak")
        _age(bak, 700)
        report = self.check(r)
        _item(report, "legacy-server-bak:com.aitracker.server.plist.bob-bak", "auto")
        with mock.patch.object(schedule, "_sched_run",
                               return_value=mock.Mock(returncode=0)):
            self.sweep(r, report)
        self.assertFalse(os.path.exists(bak))

    def test_auto_old_logs_guards_and_removal(self):
        r = self.roots("auto-logs-young")
        log = os.path.join(r.logs, "ai-tracker-server.log")
        write(log, "old")
        _age(log, 6 * 86400)
        self.assertNotIn("old-logs:ai-tracker-server.log", _ids(self.check(r)))

        r = self.roots("auto-logs-legacy")
        log = os.path.join(r.logs, "ai-tracker-server.log")
        write(log, "old")
        _age(log, 8 * 86400)
        self.legacy_plist(r, "com.aitracker.pending")
        self.assertNotIn("old-logs:ai-tracker-server.log", _ids(self.check(r)))

        r = self.roots("auto-logs-happy")
        log = os.path.join(r.logs, "ai-tracker-server.log")
        write(log, "old")
        _age(log, 8 * 86400)
        report = self.check(r)
        _item(report, "old-logs:ai-tracker-server.log", "auto")
        self.sweep(r, report)
        self.assertFalse(os.path.exists(log))

    @unittest.skipIf(fcntl is None, "no fcntl on this platform")
    def test_auto_old_lock_guards_and_removal(self):
        r = self.roots("auto-lock")
        lock = os.path.join(r.home, ".ai-tracker-pending.lock")
        write(lock, "")
        report = self.check(r)
        _item(report, "old-lock:.ai-tracker-pending.lock", "auto")
        held = open(lock, "a")
        try:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            rows = self.sweep(r, report)
            self.assertIn(("old-lock:.ai-tracker-pending.lock", "kept (locked)"), rows)
            self.assertTrue(os.path.exists(lock))
        finally:
            fcntl.flock(held, fcntl.LOCK_UN)
            held.close()
        rows = self.sweep(r, report)
        self.assertIn(("old-lock:.ai-tracker-pending.lock", "removed"), rows)
        self.assertFalse(os.path.exists(lock))

        r = self.roots("auto-lock-nonempty")
        write(os.path.join(r.home, ".ai-tracker-pending.lock"), "busy")
        self.assertNotIn("old-lock:.ai-tracker-pending.lock", _ids(self.check(r)))

    def test_auto_old_bundle_guards_and_removal(self):
        r = self.roots("auto-bundle-no-bob")
        write(os.path.join(r.repo, "dist", "tracker.py"),
              rename_sweep._OLD_HEADER + b"\nold")
        report = self.check(r)
        auto = [i for i in report["items"]
                if i["id"] == "old-bundle:dist/tracker.py" and i["cls"] == "auto"]
        self.assertEqual(auto, [])
        _item(report, "old-bundle:dist/tracker.py", "user")

        r = self.roots("auto-bundle-header")
        write(os.path.join(r.repo, "dist", "tracker.py"), "not the old header")
        write(os.path.join(r.repo, "dist", "bob.py"), "new")
        self.assertNotIn("old-bundle:dist/tracker.py", _ids(self.check(r)))

        r = self.roots("auto-bundle-live")
        write(os.path.join(r.repo, "dist", "tracker.py"),
              rename_sweep._OLD_HEADER + b"\nold")
        write(os.path.join(r.repo, "dist", "bob.py"), "new")
        report = self.check(r)
        _item(report, "old-bundle:dist/tracker.py", "auto")
        with mock.patch.object(rename_sweep, "_port_file_live", return_value=True):
            rows = self.sweep(r, report)
        self.assertIn(("old-bundle:dist/tracker.py", "kept (live)"), rows)
        self.assertTrue(os.path.isfile(os.path.join(r.repo, "dist", "tracker.py")))

        r = self.roots("auto-bundle-happy")
        write(os.path.join(r.repo, "dist", "tracker.py"),
              rename_sweep._OLD_HEADER + b"\nold")
        write(os.path.join(r.repo, "dist", "bob.py"), "new")
        report = self.check(r)
        self.sweep(r, report)
        self.assertFalse(os.path.exists(os.path.join(r.repo, "dist", "tracker.py")))

    def test_auto_old_tmp_guards_and_removal(self):
        target = os.path.join(self.tmp.name, "tmp-owner-target")
        write(target, "old")
        _age(target, 7200)

        r = self.roots("auto-tmp-uid")
        path = os.path.join(r.tmp_root, "aitracker-tunnel.log")
        write(path, "old")
        _age(path, 7200)
        real_lstat = rename_sweep._lstat

        def other_uid(p):
            st = real_lstat(p)
            if p == path and st is not None:
                return mock.Mock(st_mode=st.st_mode, st_uid=st.st_uid + 1,
                                 st_size=st.st_size, st_mtime=st.st_mtime,
                                 st_mtime_ns=st.st_mtime_ns, st_dev=st.st_dev,
                                 st_ino=st.st_ino)
            return st

        with mock.patch.object(rename_sweep, "_lstat", side_effect=other_uid):
            report = self.check(r)
        self.assertNotIn("old-tmp:aitracker-tunnel.log", _ids(report))
        self.assertTrue(os.path.isfile(path))

        r = self.roots("auto-tmp-symlink")
        link = os.path.join(r.tmp_root, "aitracker-tunnel.log")
        os.symlink(target, link)
        self.assertNotIn("old-tmp:aitracker-tunnel.log", _ids(self.check(r)))
        self.assertTrue(os.path.islink(link))
        self.assertTrue(os.path.isfile(target))

        r = self.roots("auto-tmp-young")
        young = os.path.join(r.tmp_root, "aitracker-tunnel.log")
        write(young, "old")
        _age(young, 1800)
        self.assertNotIn("old-tmp:aitracker-tunnel.log", _ids(self.check(r)))

        r = self.roots("auto-tmp-happy")
        old_file = os.path.join(r.tmp_root, "aitracker-tunnel.log")
        write(old_file, "old")
        _age(old_file, 7200)
        old_dir = os.path.join(r.tmp, "aitracker-preflight-old")
        os.makedirs(old_dir)
        _age(old_dir, 7200)
        report = self.check(r)
        self.assertIn("old-tmp:aitracker-tunnel.log", _ids(report))
        self.assertIn("old-tmp:aitracker-preflight-old", _ids(report))
        self.sweep(r, report)
        self.assertFalse(os.path.exists(old_file))
        self.assertFalse(os.path.exists(old_dir))

    # -- UPDATE ----------------------------------------------------------
    def test_update_wrapper_keycmd_rebakes_created_wrapper(self):
        r = self.roots("update-wrapper")
        wrapper = self.wrapper(r)
        calls = []

        def upgrade():
            calls.append(1)
            write(wrapper, "#!/bin/sh\nCFG=%s\n" % os.path.join(r.pkg, "config.json"),
                  0o755)
            return [{"path": wrapper, "ok": True}]

        with mock.patch.object(models, "_upgrade_created", side_effect=upgrade):
            report = self.check(r)
            _item(report, "wrapper-keycmd:" + wrapper, "update")
            rows = self.sweep(r, report)
        self.assertEqual(len(calls), 1)
        self.assertIn(("wrapper-keycmd:" + wrapper, "rewritten"), rows)
        self.assertNotIn("wrapper-keycmd:" + wrapper, _ids(self.check(r)))

    def test_update_wrapper_edited_is_required_user_item(self):
        r = self.roots("update-wrapper-edited")
        # The classifier no longer calls models._check_created_bin (its sha read
        # was unbounded); a record whose sha256 no longer matches the file is
        # the edited case.
        wrapper = self.wrapper(r, rec={"config_dir": os.path.join(r.repo, "cfg"),
                                      "port": 4010, "template": 0,
                                      "sha256": "0" * 64})
        report = self.check(r)
        item = _item(report, "wrapper-edited:" + wrapper, "user")
        self.assertTrue(item["required"])
        self.assertEqual(item.get("lines"), [2])
        self.assertEqual(item.get("fix"), {"dialog": "Models"})

        # a scanned, non-created wrapper naming the old path is reported too
        r = self.roots("update-wrapper-scanned")
        wrapper = self.wrapper(r, created=False)
        with mock.patch.object(models, "_cached", return_value=[{"path": wrapper}]):
            report = self.check(r)
        item = _item(report, "wrapper-edited:" + wrapper, "user")
        self.assertTrue(item["required"])
        self.assertEqual(item.get("lines"), [2])

    def test_update_moved_root_rewrites_existing_dirs_only(self):
        r = self.roots("update-moved", "bob")
        old_root = os.path.join(os.path.dirname(r.repo), "ai-tracker")
        os.makedirs(os.path.join(r.repo, "proj"))
        old_proj = os.path.join(old_root, "proj")
        missing = os.path.join(old_root, "missing")
        write(os.path.join(r.pkg, "last_terms.json"), json.dumps({
            "s1": {"cwd": old_proj},
            "s2": {"cwd": "/unrelated"},
            "s3": {"cwd": 5},
            "s4": {"cwd": missing},
        }))
        write(os.path.join(r.pkg, "mix.json"), json.dumps({
            "sessions": {"s1": {"cwd": old_proj}, "s2": {"cwd": missing}},
        }))
        report = self.check(r)
        _item(report, "moved-root:last_terms.json", "update")
        _item(report, "moved-root:mix.json", "update")
        self.sweep(r, report)
        with open(os.path.join(r.pkg, "last_terms.json")) as fh:
            last = json.load(fh)
        self.assertEqual(last["s1"]["cwd"], os.path.join(r.repo, "proj"))
        self.assertEqual(last["s2"]["cwd"], "/unrelated")
        self.assertEqual(last["s3"]["cwd"], 5)
        self.assertEqual(last["s4"]["cwd"], missing)
        with open(os.path.join(r.pkg, "mix.json")) as fh:
            mix = json.load(fh)
        self.assertEqual(mix["sessions"]["s1"]["cwd"], os.path.join(r.repo, "proj"))
        self.assertEqual(mix["sessions"]["s2"]["cwd"], missing)

        # if the old checkout directory still exists there is nothing to move
        r = self.roots("update-moved-old-present", "bob")
        old_root = os.path.join(os.path.dirname(r.repo), "ai-tracker")
        os.makedirs(old_root)
        write(os.path.join(r.pkg, "last_terms.json"), json.dumps({
            "s1": {"cwd": os.path.join(old_root, "proj")}}))
        self.assertFalse([i for i in _ids(self.check(r))
                          if i.startswith("moved-root:")])

    # -- USER (report only; check never touches the file) ----------------
    def test_user_kept_state_command_and_file_untouched(self):
        r = self.roots("user-kept-state")
        old = os.path.join(r.legacy, "flags.json")
        new = os.path.join(r.pkg, "flags.json")
        write(old, '{"old": 1}')
        write(new, '{"new": 1}')
        before = _snapshot_path(old)
        item = _item(self.check(r), "kept-state:flags.json", "user")
        self.assertIn("diff", item["command"])
        self.assertIn("rm", item["command"])
        self.assertEqual(_snapshot_path(old), before)

    def test_user_skill_link_dangling_and_live(self):
        # live link -> optional
        r = self.roots("user-skill-live")
        target = os.path.join(r.repo, ".claude", "skills", "tracker-gap")
        new_dir = os.path.join(r.repo, ".claude", "skills", "bob-gap")
        write(os.path.join(target, "SKILL.md"), "old")
        write(os.path.join(new_dir, "SKILL.md"), "new")
        link = os.path.join(r.home, ".claude", "skills", "tracker-gap")
        os.makedirs(os.path.dirname(link), exist_ok=True)
        os.symlink(target, link)
        before = _snapshot_path(link)
        item = _item(self.check(r), "skill-link:tracker-gap", ("user", "edit"))
        self.assertFalse(item["required"])
        self.assertIn("ln -s", item["command"])
        self.assertIn(new_dir, item["command"])
        self.assertEqual(_snapshot_path(link), before)

        # dangling link -> required
        r = self.roots("user-skill-dangling")
        target = os.path.join(r.repo, ".claude", "skills", "tracker-gap")
        link = os.path.join(r.home, ".claude", "skills", "tracker-gap")
        os.makedirs(os.path.dirname(link), exist_ok=True)
        os.symlink(target, link)
        before = _snapshot_path(link)
        item = _item(self.check(r), "skill-link:tracker-gap", ("user", "edit"))
        self.assertTrue(item["required"])
        self.assertEqual(_snapshot_path(link), before)

    def test_user_claude_md_reports_line_numbers_only(self):
        r = self.roots("user-claude-md")
        path = os.path.join(r.home, ".claude", "CLAUDE.md")
        write(path, "nothing\nuse tracker-gap\ntracker-gapless\ntracker-push\n")
        before = _snapshot_path(path)
        report = self.check(r)
        item = _item(report, "claude-md:" + path, ("user", "edit"))
        self.assertEqual(item["lines"], [2, 4])
        self.assertNotIn("use tracker-gap", json.dumps(report))
        self.assertEqual(_snapshot_path(path), before)

    def test_user_shell_profile_hides_value_and_ignores_comments(self):
        r = self.roots("user-profile")
        path = os.path.join(r.home, ".zshrc")
        write(path, "# export TRACKER_AUTH=s3cret-XYZ\n"
                    "export TRACKER_AUTH=s3cret-XYZ\n")
        before = _snapshot_path(path)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            report = self.check(r)
        item = _item(report, "shell-profile:" + path, ("user", "edit"))
        self.assertEqual(item["names"], ["AUTH"])
        self.assertEqual(item["lines"], [2])
        self.assertNotIn("s3cret-XYZ", json.dumps(report))
        self.assertNotIn("s3cret-XYZ", err.getvalue())
        self.assertEqual(_snapshot_path(path), before)

    def test_bare_old_name_is_reported_with_file_line_never_edited(self):
        r = self.roots("user-bare")
        md = os.path.join(r.home, ".claude", "CLAUDE.md")
        write(md, "ok\nrestart the Tracker after edits\nsee bob-gap\n"
                  "keep TRACKER_AUTH, tracker.theme and .ai-tracker.bak\n")
        prof = os.path.join(r.home, ".zshrc")
        write(prof, "export GH_TOKEN=ghp_abcdef1234567890ABCDEFxyz # tracker\n"
                    "alias db='mysql -u tracker -pS3cretPw1'\n")
        before = (_snapshot_path(md), _snapshot_path(prof))
        report = self.check(r)
        bare = [i for i in report["items"] if i["id"].startswith("bare-name:")]
        self.assertEqual(sorted(i["id"] for i in bare),
                         sorted(["bare-name:%s:2" % md,
                                 "bare-name:%s:1" % prof,
                                 "bare-name:%s:2" % prof]))
        it = _item(report, "bare-name:%s:2" % md, "user")
        self.assertEqual(it["lines"], [2])
        self.assertEqual(it["title"], "CLAUDE.md:2 mentions the old name")
        self.assertNotIn("restart the", json.dumps(report))
        self.assertNotIn("ghp_abcdef1234567890ABCDEFxyz", json.dumps(report))
        self.assertNotIn("S3cretPw1", json.dumps(report))
        self.sweep(r, report)
        self.assertEqual((_snapshot_path(md), _snapshot_path(prof)), before)

    def test_name_plan_classifies_mentions(self):
        plan = rename_sweep._name_plan
        clear = {
            "restart the tracker service after make serve":
                "restart the Bob service after make serve",
            "open the tracker dashboard on 8790":
                "open the Bob dashboard on 8790",
            "AI Session Tracker notes": "Bob notes",
            "- tracker app keeps state in Bob/":
                "- Bob app keeps state in Bob/",
        }
        for line, want in clear.items():
            got = plan(line + "\n")
            self.assertEqual(got.new_text, want + "\n", line)
            self.assertEqual(got.edit_lines, [1], line)
            self.assertEqual(got.report_lines, [], line)
        reported = [
            "restart the tracker after make serve",
            "The tracker's port is 8790",
            "Jira is the tracker we use, Bob is the dashboard.",
            "Tracker is our Jira replacement; Bob only reads logs.",
            "When the tracker flags a bug, tell Bob.",
            "Ask the tracker team; Bob is unrelated.",
            "The tracker page in Confluence lists our bugs.",
            "Use the tracker UI to file issues in Jira.",
            "The tracker service in our k8s cluster (not Bob).",
            "restart the Tracker after edits",
            "file it in the issue tracker (bob)",
            "a tracker for Bob habits",
            "`tracker` palette id with Bob ",
            "see https://x.example/tracker bob",
            "name: tracker bob",
            '"tracker" in launch.json bob',
        ]
        for line in reported:
            got = plan(line + "\n")
            self.assertEqual(got.new_text, line + "\n", line)
            self.assertEqual(got.edit_lines, [], line)
            self.assertEqual(got.report_lines, [1], line)
        for line in ("tracker.theme", "ai-tracker", "TRACKER_AUTH",
                     "tracker-gap"):
            got = plan(line + "\n")
            self.assertEqual(got.new_text, line + "\n", line)
            self.assertEqual(got.edit_lines, [], line)
            self.assertEqual(got.report_lines, [], line)
        fenced = plan("```\nthe tracker app\n```\n")
        self.assertEqual(fenced.new_text, "```\nthe tracker app\n```\n")
        self.assertEqual(fenced.edit_lines, [])
        self.assertEqual(fenced.report_lines, [2])
        mixed = plan("the tracker app on 8790\nrestart the Tracker after edits\n"
                     "open the tracker dashboard\n")
        self.assertEqual(mixed.new_text,
                         "the Bob app on 8790\nrestart the Tracker after edits\n"
                         "open the tracker dashboard\n")
        self.assertEqual(mixed.edit_lines, [1])
        self.assertEqual(mixed.report_lines, [2, 3])
        self.assertEqual(mixed.count, 1)

    def test_bare_name_does_not_starve_launch_json(self):
        r = self.roots("user-bare-budget")
        rules = os.path.join(r.home, ".claude", "rules")
        os.makedirs(rules, exist_ok=True)
        blob = "x" * (200 * 1024)
        for n in range(6):
            write(os.path.join(rules, "r%d.md" % n), blob)
        path = os.path.join(r.repo, ".claude", "launch.json")
        write(path, '{"module": "aitracker.server"}')
        item = _item(self.check(r), "launch-json:.claude/launch.json", "user")
        self.assertIn("aitracker", item["command"])

    def test_bare_old_name_in_repo_launch_json_is_reported_not_edited(self):
        r = self.roots("user-bare-launch")
        path = os.path.join(r.repo, ".claude", "launch.json")
        write(path, '{"name": "tracker", "module": "bob.server"}')
        before = _snapshot_path(path)
        report = self.check(r)
        item = _item(report, "bare-name:%s:1" % path, "user")
        self.assertEqual(item["title"],
                         ".claude/launch.json:1 mentions the old name")
        self.sweep(r, report)
        self.assertEqual(_snapshot_path(path), before)

    def test_bare_old_name_in_rules_file_is_reported(self):
        r = self.roots("user-bare-rules")
        rules = os.path.join(r.home, ".claude", "rules")
        os.makedirs(rules, exist_ok=True)
        path = os.path.join(rules, "x.md")
        write(path, "the tracker\n")
        item = _item(self.check(r), "bare-name:%s:1" % path, "user")
        self.assertEqual(item["title"], "x.md:1 mentions the old name")

    def test_bare_old_name_in_git_config_is_reported(self):
        r = self.roots("user-bare-git")
        cfg = os.path.join(r.repo, ".git", "config")
        write(cfg, '[remote "tracker"]\n')
        item = _item(self.check(r), "bare-name:%s:1" % cfg, "user")
        self.assertEqual(item["title"], ".git/config:1 mentions the old name")

    def test_bare_old_name_skill_dir_is_reported(self):
        r = self.roots("user-bare-skill")
        path = os.path.join(r.home, ".claude", "skills", "tracker")
        os.makedirs(path)
        item = _item(self.check(r), "bare-name:" + path, "user")
        self.assertEqual(item["title"], "skill folder tracker uses the old name")

    def test_user_git_remote_and_linked_worktree(self):
        r = self.roots("user-git")
        cfg = os.path.join(r.repo, ".git", "config")
        write(cfg, '[remote "origin"]\n\turl = git@github.com:acme/ai-tracker.git\n')
        before = _snapshot_path(cfg)
        item = _item(self.check(r), "git-remote:origin", "user")
        self.assertEqual(item["title"],
                         "remote origin still points at ai-tracker; left alone")
        self.assertIsNone(item["command"])
        self.assertEqual(_snapshot_path(cfg), before)

        # a linked worktree's .git FILE + commondir resolves the real config
        r = self.roots("user-git-worktree")
        common = os.path.join(self.tmp.name, "user-git-worktree-common")
        gitdir = os.path.join(common, "worktrees", "wt")
        os.makedirs(gitdir)
        write(os.path.join(gitdir, "commondir"), "../..\n")
        cfg = os.path.join(common, "config")
        write(cfg, '[remote "personal"]\n'
                   '\turl = https://user:pw@example.com/acme/ai-tracker.git\n')
        dotgit = os.path.join(r.repo, ".git")
        write(dotgit, "gitdir: %s\n" % gitdir)
        before_cfg = _snapshot_path(cfg)
        before_dot = _snapshot_path(dotgit)
        item = _item(self.check(r), "git-remote:personal", ("user", "edit"))
        self.assertIn("https://example.com/acme/bobthebuilder.git", item["command"])
        self.assertNotIn("user:pw", item["command"])
        self.assertEqual(_snapshot_path(cfg), before_cfg)
        self.assertEqual(_snapshot_path(dotgit), before_dot)

    def test_user_launch_json_command_and_file_untouched(self):
        r = self.roots("user-launch")
        path = os.path.join(r.repo, ".claude", "launch.json")
        write(path, '{"module": "aitracker.server"}')
        before = _snapshot_path(path)
        item = _item(self.check(r), "launch-json:.claude/launch.json", "user")
        self.assertIn("aitracker", item["command"])
        self.assertIn("bob", item["command"])
        self.assertIn(r"s/\baitracker\b/bob/g", item["command"])
        self.assertNotIn("\x08", item["command"])
        self.assertEqual(_snapshot_path(path), before)

    def test_user_uv_tool_uses_temp_root(self):
        r = self.roots("user-uv")
        receipt = os.path.join(r.uv_tools, "ai-tracker", "uv-receipt.toml")
        write(receipt, "")
        before = _snapshot_path(receipt)
        item = _item(self.check(r), "uv-tool:ai-tracker", "user")
        self.assertTrue(item["command"].startswith(
            "uv tool uninstall ai-tracker && uv tool install --force"))
        self.assertIn(os.path.realpath(r.repo), item["command"])
        self.assertEqual(_snapshot_path(receipt), before)

    def test_user_projects_slug_after_checkout_rename(self):
        r = self.roots("user-slug", "bob")
        old_root = os.path.join(os.path.dirname(r.repo), "ai-tracker")
        old_slug = __import__("re").sub(r"[^A-Za-z0-9]", "-", old_root)
        new_slug = __import__("re").sub(r"[^A-Za-z0-9]", "-", os.path.realpath(r.repo))
        memory = os.path.join(r.home, ".claude", "projects", old_slug, "memory")
        os.makedirs(memory)
        before = _snapshot_path(memory)
        item = _item(self.check(r), "projects-slug:" + old_slug, "auto")
        self.assertEqual(item["fix"]["old"], os.path.join(
            r.home, ".claude", "projects", old_slug))
        self.assertEqual(item["fix"]["new"], os.path.join(
            r.home, ".claude", "projects", new_slug))
        self.assertEqual(_snapshot_path(memory), before)

    def test_user_reregister_failed_has_server_dialog(self):
        r = self.roots("user-reregister")
        path = os.path.join(r.agents, "com.bob.server.plist.failed")
        write(path, "failed")
        before = _snapshot_path(path)
        item = _item(self.check(r), "reregister-failed:com.bob.server", "user")
        self.assertTrue(item["required"])
        self.assertEqual(item.get("fix"), {"dialog": "Server"})
        self.assertEqual(_snapshot_path(path), before)

    # -- TOCTOU / idempotence / gating / failures ------------------------
    def test_toctou_replaced_file_is_skipped(self):
        r = self.roots("toctou")
        path = os.path.join(r.legacy, "__pycache__", "server.cpython-311.pyc")
        write(path, "old")
        report = self.check(r)
        iid = "pyc:aitracker/__pycache__/server.cpython-311.pyc"
        _item(report, iid, "auto")
        replacement = path + ".new"
        write(replacement, "new")
        os.replace(replacement, path)          # new inode, same name
        rows = self.sweep(r, report)
        self.assertIn((iid, "skipped (changed since check)"), rows)
        with open(path) as fh:
            self.assertEqual(fh.read(), "new")

    def test_idempotence_check_sweep_check_and_second_sweep(self):
        r = self.roots("idempotent")
        write(os.path.join(r.legacy, "__pycache__", "server.cpython-311.pyc"), "orphan")
        write(os.path.join(r.legacy, "providers", "__pycache__",
                           "oldmod.cpython-311.pyc"), "orphan")
        os.makedirs(os.path.join(r.legacy, "web", "vendor"))
        first_report = self.check(r)
        self.sweep(r, first_report)
        second_report = self.check(r)
        self.assertFalse([i for i in second_report["items"]
                          if i.get("cls") in ("auto", "update")])
        with open(r.report_file) as fh:
            first = json.load(fh)
        rows = self.sweep(r, second_report)
        self.assertEqual(rows, [])
        with open(r.report_file) as fh:
            second = json.load(fh)
        first_swept = dict(first.get("swept") or {})
        second_swept = dict(second.get("swept") or {})
        first_swept.pop("at", None)
        second_swept.pop("at", None)
        self.assertEqual(first_swept, second_swept)
        self.assertEqual(first.get("v"), second.get("v"))

    def _gate_case(self, name, pending=False, migration="none", reregistered=False,
                   env0=False, lock=False):
        r = self.roots(name)
        report = {"v": 1, "at": time.time(),
                  "items": [{"id": "pyc:x", "cls": "auto", "path": "x"}],
                  "counts": {"auto": 1, "update": 0, "user": 0, "keep": 0},
                  "required": 0}
        calls = []
        held = None
        if lock:
            held = open(os.path.join(r.pkg, "migrate.lock"), "a")
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with mock.patch.object(rename_sweep, "default_roots", return_value=r), \
                 mock.patch.object(rename_sweep, "_sweep_refused", return_value=False), \
                 mock.patch.object(rename_sweep, "check", return_value=report), \
                 mock.patch.object(rename_sweep, "sweep",
                                   side_effect=lambda *a: calls.append(a) or []), \
                 mock.patch.object(config, "legacy_state_pending",
                                   return_value=pending):
                if env0:
                    with mock.patch.dict(os.environ, {"BOB_RENAME_SWEEP": "0"}):
                        rename_sweep.run_at_start(reregistered=reregistered,
                                                  migration=migration)
                else:
                    rename_sweep.run_at_start(reregistered=reregistered,
                                              migration=migration)
        finally:
            if held is not None:
                fcntl.flock(held, fcntl.LOCK_UN)
                held.close()
        self.assertIs(rename_sweep._LAST["report"], report)
        return calls

    def test_gating_blocks_sweep_but_caches_check(self):
        for status in ("deferred", "refused", "busy", "failed"):
            with self.subTest(migration=status):
                self.assertEqual(self._gate_case("gate-" + status, migration=status), [])
        with self.subTest(reregistered=True):
            self.assertEqual(self._gate_case("gate-reregistered", reregistered=True), [])
        with self.subTest(pending=True):
            self.assertEqual(self._gate_case("gate-pending", pending=True), [])
        with self.subTest(env0=True):
            self.assertEqual(self._gate_case("gate-env", env0=True), [])
        if fcntl is not None:
            with self.subTest(lock=True):
                self.assertEqual(self._gate_case("gate-lock", lock=True), [])
        # control: with no gate the sweep is reached
        self.assertEqual(len(self._gate_case("gate-open")), 1)

    def test_failure_isolation_and_failed_item_becomes_user(self):
        r = self.roots("failures")
        pyc = os.path.join(r.legacy, "__pycache__", "server.cpython-311.pyc")
        write(pyc, "orphan")
        os.makedirs(os.path.join(r.legacy, "web", "vendor"))
        report = self.check(r)
        iid = "pyc:aitracker/__pycache__/server.cpython-311.pyc"
        _item(report, iid, "auto")

        def boom(roots, item, ctx):
            raise PermissionError("nope")

        err = io.StringIO()
        with mock.patch.dict(rename_sweep._ACTIONS, {"pyc": boom}):
            with contextlib.redirect_stderr(err):
                rows = self.sweep(r, report)
        lines = err.getvalue().splitlines()
        # A2 renamed the prefix to `bob: rename-sweep`; accept either shape.
        self.assertEqual(
            sum(1 for line in lines
                if iid in line and "failed: PermissionError" in line), 1)
        self.assertIn(("husk:aitracker/web/vendor", "removed"), rows)
        self.assertFalse(os.path.exists(os.path.join(r.legacy, "web", "vendor")))
        self.assertTrue(os.path.isfile(pyc))

        with open(r.report_file) as fh:
            data = json.load(fh)
        data.setdefault("swept", {}).setdefault("failed", {})[iid] = 3
        write(r.report_file, json.dumps(data))
        after = self.check(r)
        item = _item(after, iid)
        self.assertEqual(item["cls"], "user")
        self.assertTrue(item["required"])
        self.assertTrue(item["command"].startswith("rm "))
        self.assertIn(pyc, item["command"])

    def test_auto_old_index_ignores_own_port_file(self):
        r = self.roots("auto-index-own-port")
        write(os.path.join(r.pkg, "index.db"), "new")
        for name in ("index.db", "index.db-wal", "index.db-shm"):
            write(os.path.join(r.legacy, name), "" if name != "index.db" else "old")
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        write(os.path.join(r.pkg, "port"), str(listener.getsockname()[1]))
        report = self.check(r)
        self.assertEqual(len([i for i in _ids(report)
                              if i.startswith("old-index:")]), 3)
        self.sweep(r, report)
        for name in ("index.db", "index.db-wal", "index.db-shm"):
            self.assertFalse(os.path.exists(os.path.join(r.legacy, name)))

    def test_run_at_start_refuses_linked_worktree(self):
        r = self.roots("linked-worktree")
        write(os.path.join(r.repo, ".git"), "gitdir: /elsewhere\n")
        profile = os.path.join(r.home, ".zshrc")
        write(profile, "export TRACKER_AUTH=x\n")
        before = _snapshot_path(profile)
        with mock.patch.object(rename_sweep, "default_roots", return_value=r), \
             mock.patch.object(schedule, "_is_temp", return_value=False), \
             mock.patch.object(rename_sweep, "sweep") as sweep:
            rename_sweep.run_at_start()
        sweep.assert_not_called()
        self.assertEqual(_snapshot_path(profile), before)
        with mock.patch.object(schedule, "_is_temp", return_value=False), \
             mock.patch.object(rename_sweep, "sweep") as sweep:
            rows = rename_sweep.run_cli(roots=r)
        self.assertEqual(rows, [])
        sweep.assert_not_called()
        self.assertEqual(_snapshot_path(profile), before)

    def test_run_at_start_never_raises_when_check_raises(self):
        r = self.roots("raises")
        with mock.patch.object(rename_sweep, "default_roots", return_value=r), \
             mock.patch.object(rename_sweep, "check",
                               side_effect=RuntimeError("boom")), \
             mock.patch.object(rename_sweep, "sweep") as sweep:
            rename_sweep.run_at_start()
        sweep.assert_not_called()

    # -- checkout folder rename (Phase 2) --------------------------------
    def _renamed(self, name, repo_name="bobthebuilder"):
        r = self.roots(name, repo_name)
        old = os.path.join(os.path.dirname(r.repo), "ai-tracker")
        os.symlink(os.path.basename(r.repo), old)
        write(os.path.join(r.pkg, "folder_rename.json"), json.dumps({
            "v": 1, "state": "done", "from": old, "to": r.repo,
            "logical_from": old, "at": 1, "failures": 0, "reason": ""}))
        return r, old

    def test_moved_root_with_ledger_and_symlink_rewrites(self):
        r, old = self._renamed("moved-ledger")
        os.makedirs(os.path.join(r.repo, "proj"))
        old_proj = os.path.join(old, "proj")
        write(os.path.join(r.pkg, "last_terms.json"), json.dumps({
            "s1": {"cwd": old_proj}}))
        report = self.check(r)
        _item(report, "moved-root:last_terms.json", "update")
        self.sweep(r, report)
        with open(os.path.join(r.pkg, "last_terms.json")) as fh:
            self.assertEqual(json.load(fh)["s1"]["cwd"],
                             os.path.join(r.repo, "proj"))

    def test_projects_slug_moves_real_dirs_and_leaves_symlinks(self):
        r, old = self._renamed("slug-move")
        base = os.path.join(r.home, ".claude", "projects")
        old_slug = __import__("re").sub(r"[^A-Za-z0-9]", "-", old)
        new_slug = __import__("re").sub(r"[^A-Za-z0-9]", "-", os.path.realpath(r.repo))
        main = os.path.join(base, old_slug)
        wt = os.path.join(base, old_slug + "--claude-worktrees-wt")
        os.makedirs(os.path.join(main, "memory"))
        write(os.path.join(main, "s1.jsonl"), "session\n")
        os.makedirs(wt)
        write(os.path.join(wt, "s2.jsonl"), "worktree\n")
        report = self.check(r)
        _item(report, "projects-slug:" + old_slug, "auto")
        _item(report, "projects-slug:" + old_slug + "--claude-worktrees-wt", "auto")
        self.sweep(r, report)
        new_main = os.path.join(base, new_slug)
        new_wt = os.path.join(base, new_slug + "--claude-worktrees-wt")
        self.assertTrue(os.path.isdir(new_main))
        self.assertFalse(os.path.islink(new_main))
        with open(os.path.join(new_main, "s1.jsonl")) as fh:
            self.assertEqual(fh.read(), "session\n")
        self.assertTrue(os.path.isdir(new_wt))
        self.assertTrue(os.path.islink(main))
        self.assertEqual(os.readlink(main), new_slug)
        self.assertTrue(os.path.islink(wt))
        self.assertEqual(os.readlink(wt), new_slug + "--claude-worktrees-wt")

    def test_projects_slug_existing_target_is_skipped_and_reported(self):
        r, old = self._renamed("slug-exists")
        base = os.path.join(r.home, ".claude", "projects")
        old_slug = __import__("re").sub(r"[^A-Za-z0-9]", "-", old)
        new_slug = __import__("re").sub(r"[^A-Za-z0-9]", "-", os.path.realpath(r.repo))
        main = os.path.join(base, old_slug)
        new_main = os.path.join(base, new_slug)
        os.makedirs(main)
        write(os.path.join(main, "s1.jsonl"), "old\n")
        os.makedirs(new_main)
        write(os.path.join(new_main, "s1.jsonl"), "new\n")
        report = self.check(r)
        item = _item(report, "projects-slug:" + old_slug, "user")
        self.assertIn("already exists", item["title"])
        self.sweep(r, report)
        self.assertTrue(os.path.isdir(main))
        self.assertFalse(os.path.islink(main))
        with open(os.path.join(new_main, "s1.jsonl")) as fh:
            self.assertEqual(fh.read(), "new\n")

    def test_worktree_repair_argv_uses_mapped_paths_without_relative(self):
        r, old = self._renamed("wt-repair")
        gitdir = os.path.join(r.repo, ".git", "worktrees", "wt")
        os.makedirs(gitdir)
        write(os.path.join(gitdir, "gitdir"),
              old + "/.claude/worktrees/wt/.git\n")
        mapped = os.path.join(r.repo, ".claude", "worktrees", "wt")
        os.makedirs(mapped)
        report = self.check(r)
        _item(report, "worktree-repair", "auto")
        calls = []

        def fake_run(argv, timeout, env=None):
            calls.append(argv)
            if "list" in argv:
                out = "worktree %s\nworktree %s\n" % (
                    old, old + "/.claude/worktrees/wt")
                return 0, out.encode(), b""
            return 0, b"", b""

        class Lock(object):
            def __enter__(self):
                return True

            def __exit__(self, *a):
                return False

        with mock.patch("bob.update._pending_lock", lambda: Lock()), \
             mock.patch("bob.update._run", side_effect=fake_run):
            rename_sweep.sweep(r, report)
        repairs = [c for c in calls if "repair" in c]
        self.assertEqual(len(repairs), 1)
        argv = repairs[0]
        self.assertEqual(argv[:5], ["git", "-C", r.repo, "worktree", "repair"])
        self.assertNotIn("--relative-paths", argv)
        self.assertIn(r.repo, argv)
        self.assertIn(mapped, argv)
        self.assertNotIn(old, argv)

    def test_skill_link_into_old_checkout_is_relinked(self):
        r, old = self._renamed("skill-relink")
        target = os.path.join(r.repo, ".claude", "skills", "bob-gap")
        os.makedirs(target)
        write(os.path.join(target, "SKILL.md"), "bob-gap\n")
        link = os.path.join(r.home, ".claude", "skills", "bob-gap")
        os.makedirs(os.path.dirname(link))
        os.symlink(os.path.join(old, ".claude", "skills", "bob-gap"), link)
        report = self.check(r)
        _item(report, "skill-relink:bob-gap", "edit")
        self.sweep(r, report)
        self.assertTrue(os.path.islink(link))
        self.assertEqual(os.readlink(link), target)

    def test_settings_hook_repoints_only_the_exact_command(self):
        r, old = self._renamed("settings-hook")
        path = os.path.join(r.home, ".claude", "settings.json")
        write(path, json.dumps({"hooks": {"Stop": [{"hooks": [{
            "command": old + "/hooks/drain-notes.py"}]}]},
            "other": old + "/keep-me.txt"}))
        report = self.check(r)
        _item(report, "settings-hook:" + path, "edit")
        self.sweep(r, report)
        with open(path) as fh:
            data = json.load(fh)
        self.assertEqual(
            data["hooks"]["Stop"][0]["hooks"][0]["command"],
            os.path.join(r.repo, "hooks", "drain-notes.py"))
        self.assertEqual(data["other"], old + "/keep-me.txt")
        self.assertTrue(glob.glob(path + ".bob-bak-*"))

    def test_settings_hook_refuses_non_json(self):
        r, old = self._renamed("settings-bad")
        path = os.path.join(r.home, ".claude", "settings.json")
        write(path, "{not json " + old + "/hooks/drain-notes.py")
        report = self.check(r)
        self.assertFalse([i for i in report["items"]
                          if i["id"] == "settings-hook:" + path])
        self.sweep(r, report)
        with open(path) as fh:
            self.assertIn("{not json", fh.read())

    def test_settings_hook_is_not_re_edited_after_user_revert(self):
        r, old = self._renamed("settings-revert")
        path = os.path.join(r.home, ".claude", "settings.json")
        original = json.dumps({"hooks": {"Stop": [{"hooks": [{
            "command": old + "/hooks/drain-notes.py"}]}]}})
        write(path, original)
        report = self.check(r)
        _item(report, "settings-hook:" + path, "edit")
        self.sweep(r, report)
        with open(path) as fh:
            self.assertIn(r.repo, fh.read())
        write(path, original)             # the user restores the old path
        report = self.check(r)
        item = _item(report, "settings-hook:" + path, "user")
        self.assertIn("reverted", item["reason"])
        self.sweep(r, report)
        with open(path) as fh:
            self.assertEqual(fh.read(), original)

    def test_claude_json_read_has_its_own_budget(self):
        r = self.roots("claude-json-budget")
        write(os.path.join(r.home, ".claude.json"), json.dumps({
            "projects": {}, "pad": "x" * (3 * 1024 * 1024)}))
        profile = os.path.join(r.home, ".zshrc")
        write(profile, "export TRACKER_AUTH=x\n")
        report = self.check(r)
        _item(report, "shell-profile:" + profile)
        self.assertGreaterEqual(r._read_budget[0], 0)

    def test_old_root_report_ignores_new_path_and_sibling_prefix(self):
        r, old = self._renamed("old-root-prefix")
        parent = os.path.dirname(r.repo)
        path = os.path.join(r.home, ".claude", "CLAUDE.md")
        write(path, "cd %s\nsee %s\n" % (
            r.repo, os.path.join(parent, "ai-tracker-tests")))
        report = self.check(r)
        self.assertFalse([i for i in report["items"]
                          if i["id"].startswith("old-root:")])

    def test_claude_json_command_copies_worktree_project_keys(self):
        r, old = self._renamed("claude-json-keys")
        path = os.path.join(r.home, ".claude.json")
        wt = old + "/.claude/worktrees/wt"
        write(path, json.dumps({"projects": {old: {"trust": 1},
                                              wt: {"trust": 2}}}))
        report = self.check(r)
        item = _item(report, "claude-json-projects", "user")
        body = item["command"].split("python3 - <<'PY'\n", 1)[1].rsplit(
            "\nPY", 1)[0]
        with mock.patch.dict(os.environ, {"HOME": r.home}):
            exec(compile(body, "<claude-json-snippet>", "exec"),
                 {"__name__": "__main__"})
        with open(path) as fh:
            data = json.load(fh)
        self.assertEqual(data["projects"][r.repo], {"trust": 1})
        self.assertEqual(data["projects"][r.repo + "/.claude/worktrees/wt"],
                         {"trust": 2})
        self.assertEqual(data["projects"][old], {"trust": 1})

    def test_remote_target_and_tracked_remote(self):
        r, old = self._renamed("remote")
        cfg = os.path.join(r.repo, ".git", "config")
        write(cfg, '[remote "personal"]\n'
                   '\turl = git@github-personal:mepritamm/bob.git\n'
                   '[remote "origin"]\n'
                   '\turl = https://github.com/acme/ai-tracker.git\n'
                   '[remote "mirror"]\n'
                   '\turl = https://github.com/acme/ai-tracker.git\n'
                   '[remote "upstream"]\n'
                   '\turl = https://github.com/acme/bob.git\n'
                   '[branch "main"]\n'
                   '\tremote = origin\n')
        write(os.path.join(r.repo, ".git", "HEAD"),
              "ref: refs/heads/main\n")
        report = self.check(r)
        personal = _item(report, "git-remote:personal", "edit")
        self.assertIn("mepritamm/bobthebuilder.git", personal["command"])
        origin = _item(report, "git-remote:origin", "edit")
        self.assertIn("acme/bobthebuilder.git", origin["command"])
        mirror = _item(report, "git-remote:mirror", "user")
        self.assertIn("ai-tracker", mirror["title"])
        self.assertFalse([i for i in report["items"]
                          if i["id"] == "git-remote:upstream"])


if __name__ == "__main__":
    unittest.main()