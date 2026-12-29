"""A1/A2 for the Bob rename sweep: tindex wake integration and the sweep log format.

Hermetic: every fixture lives under one temp dir. The filesystem/subprocess
wrappers below fail the test on any path outside it, so a regression can never
reach the real ~/.claude, ~/Library, shell profiles or config.json.
"""
import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from functools import wraps
from unittest import mock

from bob import config, models, rename_sweep


class HermeticSweepTests(unittest.TestCase):
    def setUp(self):
        self._tmp_obj = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp_obj.cleanup)
        self.tmp = os.path.realpath(self._tmp_obj.name)
        self.calls = []
        self._patch_hermetic()
        p = mock.patch.object(models, "_cached", return_value=[])
        p.start()
        self.addCleanup(p.stop)

    # -- hermeticity -----------------------------------------------------
    def _check_path(self, path):
        if isinstance(path, int):
            return
        try:
            p = os.path.realpath(os.fsdecode(path))
        except (TypeError, ValueError):
            return
        self.calls.append(p)
        if p != self.tmp and not p.startswith(self.tmp + os.sep):
            raise AssertionError("hermetic: path outside temp tree: %r" % (path,))

    def _check_argv(self, args, kwargs):
        if isinstance(args, (list, tuple)):
            for a in args:
                if isinstance(a, (str, bytes, os.PathLike)):
                    try:
                        if os.path.isabs(os.fsdecode(a)):
                            self._check_path(a)
                    except (TypeError, ValueError):
                        pass
        cwd = kwargs.get("cwd")
        if cwd is not None:
            self._check_path(cwd)

    def _patch_hermetic(self):
        def wrap1(mod, name):
            real = getattr(mod, name)

            @wraps(real)
            def guarded(path, *a, **kw):
                self._check_path(path)
                return real(path, *a, **kw)

            p = mock.patch.object(mod, name, guarded)
            p.start()
            self.addCleanup(p.stop)

        def wrap2(mod, name):
            real = getattr(mod, name)

            @wraps(real)
            def guarded(src, dst, *a, **kw):
                self._check_path(src)
                self._check_path(dst)
                return real(src, dst, *a, **kw)

            p = mock.patch.object(mod, name, guarded)
            p.start()
            self.addCleanup(p.stop)

        wrap1(os, "unlink")
        wrap1(os, "remove")
        wrap1(os, "rmdir")
        wrap2(os, "replace")
        wrap1(shutil, "rmtree")
        real_run = subprocess.run
        real_popen = subprocess.Popen

        def guarded_run(*args, **kwargs):
            self._check_argv(args[0] if args else kwargs.get("args"), kwargs)
            return real_run(*args, **kwargs)

        def guarded_popen(args, *a, **kw):
            self._check_argv(args, kw)
            return real_popen(args, *a, **kw)

        p = mock.patch.object(subprocess, "run", guarded_run)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(subprocess, "Popen", guarded_popen)
        p.start()
        self.addCleanup(p.stop)

    # -- fixtures --------------------------------------------------------
    def _roots(self):
        repo = os.path.join(self.tmp, "repo")
        pkg = os.path.join(repo, "bob")
        legacy = os.path.join(repo, "aitracker")
        home = os.path.join(self.tmp, "home")
        agents = os.path.join(home, "Library", "LaunchAgents")
        logs = os.path.join(home, "Library", "Logs")
        tmp = os.path.join(self.tmp, "tmp")
        uv = os.path.join(self.tmp, "uv", "tools")
        for d in (pkg, legacy, agents, logs, tmp, uv):
            os.makedirs(d, exist_ok=True)
        return rename_sweep.Roots(
            repo, pkg, legacy, home, agents, logs, tmp, os.getuid(),
            tmp_root=tmp, uv_tools=uv,
            report_file=os.path.join(pkg, "rename_sweep.json"))

    def test_auto_action_log_line_has_id_action_path(self):
        roots = self._roots()
        path = os.path.join(roots.tmp_root, "aitracker-tunnel.log")
        with open(path, "w") as fh:
            fh.write("old\n")
        old = time.time() - 7200
        os.utime(path, (old, old))
        rep = rename_sweep.check(roots)
        self.assertIn("old-tmp:aitracker-tunnel.log",
                      [it["id"] for it in rep["items"]])
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            rename_sweep.sweep(roots, rep)
        self.assertIn(
            "bob: rename-sweep old-tmp:aitracker-tunnel.log removed " + path,
            buf.getvalue().splitlines())

    def test_old_log_deletion_logs_size_and_lands_in_recent(self):
        roots = self._roots()
        path = os.path.join(roots.logs, "ai-tracker-server.log")
        payload = b"old log line\n" * 20
        with open(path, "wb") as fh:
            fh.write(payload)
        old = time.time() - 8 * 86400
        os.utime(path, (old, old))
        rep = rename_sweep.check(roots)
        self.assertIn("old-logs:ai-tracker-server.log",
                      [it["id"] for it in rep["items"]])
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            rename_sweep.sweep(roots, rep)
        lines = buf.getvalue().splitlines()
        self.assertIn(
            "bob: rename-sweep old-logs:ai-tracker-server.log removed %s (%d bytes)"
            % (path, len(payload)), lines)
        swept = rename_sweep._load_swept(roots)
        entry = [r for r in swept["recent"]
                 if r["id"] == "old-logs:ai-tracker-server.log"][0]
        self.assertEqual(entry["path"], path)
        self.assertEqual(entry["action"], "removed")

    # -- A1 --------------------------------------------------------------
    def _run_wake(self, report, rows, migration_moved_index=False):
        roots = self._roots()
        calls = []
        fake = types.ModuleType("bob.tindex")
        fake.wake = lambda: calls.append(1)
        sweep = mock.Mock(return_value=rows)
        with mock.patch.object(rename_sweep, "default_roots", return_value=roots), \
                mock.patch.object(rename_sweep, "check", return_value=report), \
                mock.patch.object(rename_sweep, "sweep", sweep), \
                mock.patch.object(config, "legacy_state_pending", return_value=False), \
                mock.patch.object(config, "env", return_value="1"), \
                mock.patch.dict(sys.modules, {"bob.tindex": fake}):
            rename_sweep.run_at_start(
                migration_moved_index=migration_moved_index)
        return calls, sweep

    def test_wake_once_after_old_index_removal(self):
        report = {"at": time.time(), "items": [
            {"id": "old-index:aitracker/index.db", "cls": "auto",
             "path": "/unused", "sig": None}]}
        calls, sweep = self._run_wake(
            report, [("old-index:aitracker/index.db", "removed")])
        self.assertEqual(len(calls), 1)
        sweep.assert_called_once()

    def test_no_wake_when_nothing_removed(self):
        report = {"at": time.time(), "items": [
            {"id": "old-index:aitracker/index.db", "cls": "auto",
             "path": "/unused", "sig": None}]}
        calls, sweep = self._run_wake(report, [])
        self.assertEqual(calls, [])
        sweep.assert_called_once()

    def test_migration_moved_index_wakes_once_without_sweep(self):
        report = {"at": time.time(), "items": []}
        calls, sweep = self._run_wake(report, [], migration_moved_index=True)
        self.assertEqual(len(calls), 1)
        sweep.assert_not_called()

    def test_autoinstall_event_is_waited_on_not_joined(self):
        roots = self._roots()
        event = threading.Event()
        event.set()
        report = {"at": time.time(), "items": []}
        with mock.patch.object(event, "wait", wraps=event.wait) as waited, \
                mock.patch.object(rename_sweep, "default_roots", return_value=roots), \
                mock.patch.object(rename_sweep, "check", return_value=report), \
                mock.patch.object(rename_sweep, "sweep") as sweep:
            started = time.monotonic()
            rename_sweep.run_at_start(reregistered=True, autoinstall=event)
            elapsed = time.monotonic() - started
        waited.assert_called_once_with(60)
        self.assertLess(elapsed, 5)
        sweep.assert_not_called()

    def test_autoinstall_thread_is_joined(self):
        roots = self._roots()
        autoinstall = types.SimpleNamespace(join=mock.Mock())
        report = {"at": time.time(), "items": []}
        with mock.patch.object(rename_sweep, "default_roots", return_value=roots), \
                mock.patch.object(rename_sweep, "check", return_value=report), \
                mock.patch.object(rename_sweep, "sweep") as sweep:
            rename_sweep.run_at_start(reregistered=True, autoinstall=autoinstall)
        autoinstall.join.assert_called_once_with(60)
        sweep.assert_not_called()


if __name__ == "__main__":
    unittest.main()
