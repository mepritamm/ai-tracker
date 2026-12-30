"""A1/A2 for the Bob rename sweep: tindex wake integration and the sweep log format.

Hermetic: every fixture lives under one temp dir. The filesystem/subprocess
wrappers below fail the test on any path outside it, so a regression can never
reach the real ~/.claude, ~/Library, shell profiles or config.json.
"""
import contextlib
import glob
import io
import json
import os
import shutil
import stat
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


def _find(report, iid):
    for item in report.get("items", []):
        if item.get("id") == iid:
            return item
    raise AssertionError("missing %r in %r" % (iid, [i.get("id") for i in report.get("items", [])]))


def _write(path, text="", mode=None):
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


def _read(path):
    with open(path, "rb") as fh:
        return fh.read()


class HermeticSweepTests(unittest.TestCase):
    def setUp(self):
        self._tmp_obj = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp_obj.cleanup)
        self.tmp = os.path.realpath(self._tmp_obj.name)
        self.calls = []
        self._patch_hermetic()
        # A fake HOME: no A3 test may reach the real ~/.claude, profiles or
        # git config, even through expanduser().
        self.fake_home = os.path.join(self.tmp, "home")
        os.makedirs(self.fake_home, exist_ok=True)
        p = mock.patch.dict(os.environ, {"HOME": self.fake_home,
                                         "USERPROFILE": self.fake_home})
        p.start()
        self.addCleanup(p.stop)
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
                mock.patch.object(rename_sweep, "_sweep_refused", return_value=False), \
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

    # -- A3: user-file edits ----------------------------------------------
    def _skill_dir(self, roots, name, text="x"):
        path = os.path.join(roots.repo, ".claude", "skills", name)
        os.makedirs(path, exist_ok=True)
        _write(os.path.join(path, "SKILL.md"), text)
        return path

    def _skill_link(self, roots, name, target):
        base = os.path.join(roots.home, ".claude", "skills")
        os.makedirs(base, exist_ok=True)
        link = os.path.join(base, name)
        os.symlink(target, link)
        return link

    def _fake_shell(self, name, rc):
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir, exist_ok=True)
        log = os.path.join(self.tmp, name + ".log")
        path = os.path.join(bindir, name)
        _write(path, "#!/bin/sh\necho \"$@\" >> '%s'\nexit %d\n" % (log, rc))
        os.chmod(path, 0o755)
        return bindir, log

    def test_skill_link_created_then_old_removed(self):
        roots = self._roots()
        old_dir = self._skill_dir(roots, "tracker-gap", "old")
        new_dir = self._skill_dir(roots, "bob-gap", "new")
        old_link = self._skill_link(roots, "tracker-gap", old_dir)
        report = rename_sweep.check(roots)
        self.assertEqual(_find(report, "skill-link:tracker-gap")["cls"], "edit")
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            rename_sweep.sweep(roots, report)
        new_link = os.path.join(roots.home, ".claude", "skills", "bob-gap")
        self.assertTrue(os.path.islink(new_link))
        self.assertEqual(os.path.realpath(new_link), os.path.realpath(new_dir))
        self.assertFalse(os.path.lexists(old_link))
        self.assertIn("bob: rename-sweep edit", buf.getvalue())

    def test_existing_bob_entry_is_never_replaced(self):
        roots = self._roots()
        old_dir = self._skill_dir(roots, "tracker-gap", "old")
        self._skill_dir(roots, "bob-gap", "new")
        base = os.path.join(roots.home, ".claude", "skills")
        os.makedirs(os.path.join(base, "bob-gap"), exist_ok=True)
        old_link = self._skill_link(roots, "tracker-gap", old_dir)
        report = rename_sweep.check(roots)
        self.assertEqual(_find(report, "skill-link:tracker-gap")["cls"], "user")
        rename_sweep.sweep(roots, report)
        self.assertTrue(os.path.isdir(os.path.join(base, "bob-gap")))
        self.assertTrue(os.path.islink(old_link))

    def test_real_tracker_skill_dir_is_never_removed(self):
        roots = self._roots()
        base = os.path.join(roots.home, ".claude", "skills")
        real = os.path.join(base, "tracker-gap")
        _write(os.path.join(real, "SKILL.md"), "old")
        report = rename_sweep.check(roots)
        self.assertNotIn("skill-link:tracker-gap",
                         [i["id"] for i in report["items"]])
        rename_sweep.sweep(roots, report)
        self.assertTrue(os.path.isdir(real))

    def test_local_skill_copy_replaces_tokens_and_keeps_other_slugs(self):
        roots = self._roots()
        src = os.path.join(roots.repo, ".claude", "skills", "tracker-push")
        payload = ("tracker-push tracker-gap tracker-add-contributor\n"
                   "example-org/bob\nexample-org/bob-extra\nexample-org/bob.git\n")
        _write(os.path.join(src, "SKILL.md"), payload)
        _write(os.path.join(src, "SKILL.md.bak"), "tracker-push\n")
        before = _read(os.path.join(src, "SKILL.md"))
        report = rename_sweep.check(roots)
        self.assertEqual(_find(report, "local-skill-dir:tracker-push")["cls"], "edit")
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            rename_sweep.sweep(roots, report)
        dst = os.path.join(roots.repo, ".claude", "skills", "bob-push")
        text = _read(os.path.join(dst, "SKILL.md")).decode()
        self.assertIn("bob-push bob-gap bob-add-contributor", text)
        self.assertIn("example-org/bob\n", text)
        self.assertIn("example-org/bob-extra", text)
        self.assertIn("example-org/bob.git", text)
        self.assertEqual(_read(os.path.join(dst, "SKILL.md.bak")),
                         b"tracker-push\n")
        self.assertEqual(_read(os.path.join(src, "SKILL.md")), before)
        self.assertNotIn("tracker-push tracker-gap", buf.getvalue())

    def test_claude_md_tokens_and_symlinked_rule(self):
        roots = self._roots()
        cmd = os.path.join(roots.home, ".claude", "CLAUDE.md")
        original = ("tracker-gap tracker-gapless stack-gap tracker-push "
                    "tracker-add-contributor\n"
                    "file it in the issue tracker\n"
                    "keep TRACKER_AUTH and the ai-tracker alias\n")
        _write(cmd, original, 0o600)
        rules = os.path.join(roots.home, ".claude", "rules")
        a = os.path.join(rules, "a.md")
        _write(a, "use tracker-gap\n", 0o644)
        target = os.path.join(self.tmp, "repo-rule.md")
        _write(target, "tracker-push\n")
        b = os.path.join(rules, "b.md")
        os.symlink(target, b)
        report = rename_sweep.check(roots)
        self.assertEqual(_find(report, "claude-md:" + cmd)["cls"], "edit")
        self.assertEqual(_find(report, "claude-md:" + a)["cls"], "edit")
        self.assertEqual(_find(report, "claude-md:" + b)["cls"], "user")
        bare = [i for i in report["items"] if i["id"].startswith("bare-name:")]
        self.assertEqual([i["id"] for i in bare], ["bare-name:%s:2" % cmd])
        self.assertEqual(bare[0]["cls"], "user")
        self.assertIn("CLAUDE.md:2", bare[0]["title"])
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            rename_sweep.sweep(roots, report)
        self.assertEqual(
            _read(cmd).decode(),
            "bob-gap tracker-gapless stack-gap bob-push bob-add-contributor\n"
            "file it in the issue tracker\n"
            "keep TRACKER_AUTH and the ai-tracker alias\n")
        self.assertEqual(_read(a).decode(), "use bob-gap\n")
        self.assertEqual(_read(target), b"tracker-push\n")
        backups = glob.glob(cmd + ".bob-bak-*")
        self.assertEqual(len(backups), 1)
        self.assertEqual(stat.S_IMODE(os.stat(backups[0]).st_mode), 0o600)
        self.assertEqual(_read(backups[0]).decode(), original)
        backups_a = glob.glob(a + ".bob-bak-*")
        self.assertEqual(len(backups_a), 1)
        self.assertEqual(stat.S_IMODE(os.stat(backups_a[0]).st_mode), 0o600)
        self.assertEqual(_read(backups_a[0]).decode(), "use tracker-gap\n")
        self.assertNotIn("tracker-gap tracker-gapless", buf.getvalue())
        # A second sweep writes nothing and makes no second backup.
        report2 = rename_sweep.check(roots)
        rename_sweep.sweep(roots, report2)
        self.assertEqual(glob.glob(cmd + ".bob-bak-*"), backups)
        self.assertEqual(glob.glob(a + ".bob-bak-*"), backups_a)
        # A hard-linked file is refused and stays report-only.
        # Under rules/: the classifier scans CLAUDE.md and rules/*.md only.
        hard = os.path.join(rules, "hard.md")
        hard2 = os.path.join(rules, "hard2.md")
        _write(hard, "tracker-gap\n")
        os.link(hard, hard2)
        report3 = rename_sweep.check(roots)
        self.assertEqual(_find(report3, "claude-md:" + hard)["cls"], "user")
        rename_sweep.sweep(roots, report3)
        self.assertEqual(_read(hard), b"tracker-gap\n")

    # -- Q4: bare old-name rail -------------------------------------------
    def _claude_md(self, roots, text, mode=0o600):
        path = os.path.join(roots.home, ".claude", "CLAUDE.md")
        _write(path, text, mode)
        return path

    def test_clear_old_name_is_edited_with_its_own_backup(self):
        roots = self._roots()
        original = ("restart the tracker service after make serve\n"
                    "restart the Tracker after edits\n"
                    "file it in the issue tracker\n")
        path = self._claude_md(roots, original)
        report = rename_sweep.check(roots)
        item = _find(report, "bare-edit:" + path)
        self.assertEqual(item["cls"], "edit")
        self.assertEqual(item["lines"], [1])
        self.assertEqual(item["fix"], {"rail": "name"})
        bare = [i for i in report["items"]
                if i["id"].startswith("bare-name:%s:" % path)]
        self.assertEqual(sorted(i["id"] for i in bare),
                         sorted(["bare-name:%s:2" % path,
                                 "bare-name:%s:3" % path]))
        self.assertTrue(all(i["cls"] == "user" for i in bare))
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            rename_sweep.sweep(roots, report)
        self.assertEqual(
            _read(path).decode(),
            "restart the Bob service after make serve\n"
            "restart the Tracker after edits\n"
            "file it in the issue tracker\n")
        backups = glob.glob(path + ".bob-name-bak-*")
        self.assertEqual(len(backups), 1)
        self.assertEqual(stat.S_IMODE(os.stat(backups[0]).st_mode), 0o600)
        self.assertEqual(_read(backups[0]).decode(), original)
        self.assertEqual(glob.glob(path + ".bob-bak-*"), [])
        err = buf.getvalue()
        self.assertIn(path, err)
        self.assertIn("1 replacements", err)
        self.assertIn(os.path.basename(backups[0]), err)
        self.assertNotIn("restart the tracker", err)
        again = rename_sweep.check(roots)
        self.assertNotIn("bare-edit:" + path,
                         [i["id"] for i in again["items"]])
        self.assertEqual(
            sorted(i["id"] for i in again["items"]
                   if i["id"].startswith("bare-name:%s:" % path)),
            sorted(["bare-name:%s:2" % path, "bare-name:%s:3" % path]))

    def test_old_name_edit_second_sweep_is_a_noop(self):
        roots = self._roots()
        path = self._claude_md(roots, "open the tracker dashboard on 8790\n")
        rename_sweep.sweep(roots, rename_sweep.check(roots))
        first = _read(path)
        backups = glob.glob(path + ".bob-name-bak-*")
        swept = rename_sweep._load_swept(roots)
        edited = dict(swept.get("edited") or {})
        self.assertIn("bare-edit:" + path, edited)
        rename_sweep.sweep(roots, rename_sweep.check(roots))
        self.assertEqual(_read(path), first)
        self.assertEqual(glob.glob(path + ".bob-name-bak-*"), backups)
        self.assertEqual(rename_sweep._load_swept(roots).get("edited"), edited)

    def test_restored_old_name_is_not_re_edited(self):
        roots = self._roots()
        original = "open the tracker dashboard on 8790\n"
        path = self._claude_md(roots, original)
        rename_sweep.sweep(roots, rename_sweep.check(roots))
        self.assertIn("Bob", _read(path).decode())
        _write(path, original, 0o600)
        report = rename_sweep.check(roots)
        self.assertNotIn("bare-edit:" + path,
                         [i["id"] for i in report["items"]])
        item = _find(report, "bare-name:%s:1" % path)
        self.assertEqual(item["cls"], "user")
        self.assertIn("reverted", item["reason"])
        rename_sweep.sweep(roots, report)
        self.assertEqual(_read(path).decode(), original)

    def test_token_rail_edit_does_not_block_the_name_rail(self):
        roots = self._roots()
        path = self._claude_md(roots, "open the tracker dashboard on 8790\n")
        _write(roots.report_file, json.dumps({"swept": {"edited": {
            path: rename_sweep._sig(path)}}}))
        report = rename_sweep.check(roots)
        self.assertEqual(_find(report, "bare-edit:" + path)["cls"], "edit")
        rename_sweep.sweep(roots, report)
        self.assertEqual(_read(path).decode(),
                         "open the Bob dashboard on 8790\n")

    def test_tokens_and_old_name_in_one_file_finish_in_one_sweep(self):
        roots = self._roots()
        original = "tracker-gap\nopen the tracker dashboard on 8790\n"
        path = self._claude_md(roots, original)
        rename_sweep.sweep(roots, rename_sweep.check(roots))
        self.assertEqual(_read(path).decode(),
                         "bob-gap\nopen the Bob dashboard on 8790\n")
        token_backups = glob.glob(path + ".bob-bak-*")
        name_backups = glob.glob(path + ".bob-name-bak-*")
        self.assertEqual(len(token_backups), 1)
        self.assertEqual(len(name_backups), 1)
        self.assertEqual(_read(token_backups[0]).decode(), original)
        self.assertEqual(_read(name_backups[0]).decode(),
                         "bob-gap\nopen the tracker dashboard on 8790\n")

    def test_old_name_outside_claude_files_stays_report_only(self):
        roots = self._roots()
        line = "the tracker dashboard runs on 8790 with Bob\n"
        profile = os.path.join(roots.home, ".zshrc")
        _write(profile, line, 0o600)
        cfg = os.path.join(roots.repo, ".git", "config")
        _write(cfg, line)
        launch = os.path.join(roots.repo, ".claude", "launch.json")
        _write(launch, line)
        rules = os.path.join(roots.home, ".claude", "rules")
        os.makedirs(rules, exist_ok=True)
        target = os.path.join(self.tmp, "linked-rule.md")
        _write(target, line)
        link = os.path.join(rules, "link.md")
        os.symlink(target, link)
        hard = os.path.join(rules, "hard.md")
        hard2 = os.path.join(rules, "hard2.md")
        _write(hard, line)
        os.link(hard, hard2)
        paths = (profile, cfg, launch, link, hard, hard2)
        before = {p: _read(p) for p in paths}
        report = rename_sweep.check(roots)
        self.assertFalse([i for i in report["items"]
                          if i["id"].startswith("bare-edit:")])
        for p in paths:
            items = [i for i in report["items"]
                     if i["id"].startswith("bare-name:%s:" % p)]
            self.assertTrue(items, p)
            self.assertTrue(all(i["cls"] == "user" for i in items), p)
        rename_sweep.sweep(roots, report)
        for p in paths:
            self.assertEqual(_read(p), before[p], p)

    def test_safe_rewrite_skips_a_concurrent_change(self):
        roots = self._roots()
        path = os.path.join(roots.home, ".claude", "CLAUDE.md")
        _write(path, "tracker-gap\n")

        def transform(text):
            with open(path, "a") as fh:
                fh.write("intruder\n")
            return text.replace("tracker-gap", "bob-gap"), 1

        status, _count, backup = rename_sweep._safe_rewrite(path, roots, transform)
        self.assertEqual(status, "changed")
        self.assertIsNone(backup)
        self.assertIn("intruder", _read(path).decode())
        leftovers = glob.glob(os.path.join(os.path.dirname(path),
                                           ".CLAUDE.md.bob-tmp-*"))
        self.assertEqual(leftovers, [])
        self.assertEqual(glob.glob(path + ".bob-bak-*"), [])

    def test_changed_since_read_leaves_no_backup_and_next_edit_backs_up_current_bytes(self):
        roots = self._roots()
        path = self._claude_md(roots, "v1 tracker-gap\n")

        def racing(text):
            _write(path, "v2 tracker-gap\nUSER LINE ADDED\n")
            return text.replace("tracker-gap", "bob-gap"), 1

        status, _count, backup = rename_sweep._safe_rewrite(
            path, roots, racing, backup_tag="name")
        self.assertEqual(status, "changed")
        self.assertIsNone(backup)
        self.assertEqual(glob.glob(path + ".bob-name-bak-*"), [])
        status, _count, backup = rename_sweep._safe_rewrite(
            path, roots,
            lambda text: (text.replace("tracker-gap", "bob-gap"), 1),
            backup_tag="name")
        self.assertEqual(status, "rewritten")
        backups = glob.glob(path + ".bob-name-bak-*")
        self.assertEqual(len(backups), 1)
        self.assertEqual(_read(backups[0]).decode(),
                         "v2 tracker-gap\nUSER LINE ADDED\n")
        self.assertEqual(_read(path).decode(),
                         "v2 bob-gap\nUSER LINE ADDED\n")

    def test_shell_profile_exports_only_and_syntax_failure(self):
        roots = self._roots()
        path = os.path.join(roots.home, ".zshrc")
        original = ("# export TRACKER_AUTH=s3cret-XYZ\n"
                    "export TRACKER_AUTH=s3cret-XYZ\n"
                    "export TRACKER_TERM_APP=iTerm\n"
                    "export BOB_TERM_APP=iTerm\n"
                    "export TRACKER_CUSTOM=foo\n"
                    "echo $TRACKER_AUTH\n")
        _write(path, original, 0o600)
        bindir, _log = self._fake_shell("zsh", 0)
        report = rename_sweep.check(roots)
        item = _find(report, "shell-profile:" + path)
        self.assertEqual(item["cls"], "user")
        self.assertEqual(item["names"], ["AUTH", "TERM_APP"])
        # Line 2 is the blocked export (its `echo $TRACKER_AUTH` use keeps it
        # from being renamed); 3 is skipped (BOB_TERM_APP exists), 5 is an
        # unknown name, 6 is the non-export use. All are reported.
        self.assertEqual(item["lines"], [2, 3, 5, 6])
        self.assertEqual(_find(report, "shell-profile-skip:%s:TERM_APP" % path)["cls"],
                         "user")
        self.assertFalse([i for i in report["items"]
                          if i.get("cls") == "edit"
                          and i.get("id") == "shell-profile:" + path])
        # The `echo $TRACKER_AUTH` use keeps the export from being renamed:
        # rewriting it would leave the alias expanding an empty name.
        buf = io.StringIO()
        with mock.patch.dict(os.environ, {
                "PATH": bindir + os.pathsep + os.environ.get("PATH", "")}):
            with contextlib.redirect_stderr(buf):
                rename_sweep.sweep(roots, report)
        text = _read(path).decode()
        self.assertEqual(text, original)
        self.assertNotIn("s3cret-XYZ", buf.getvalue())
        self.assertNotIn("s3cret-XYZ", __import__("json").dumps(report))
        self.assertEqual(glob.glob(path + ".bob-bak-*"), [])

        # A failing `zsh -n` leaves the original in place and surfaces the
        # exact command as a user item.
        roots2 = self._roots()
        path2 = os.path.join(roots2.home, ".zshrc")
        _write(path2, "export TRACKER_AUTH=value\n", 0o644)
        badbin, _log = self._fake_shell("zsh", 1)
        report2 = rename_sweep.check(roots2)
        with mock.patch.dict(os.environ, {
                "PATH": badbin + os.pathsep + os.environ.get("PATH", "")}):
            rename_sweep.sweep(roots2, report2)
        self.assertEqual(_read(path2), b"export TRACKER_AUTH=value\n")
        self.assertEqual(glob.glob(path2 + ".bob-bak-*"), [])
        extras = rename_sweep._load_swept(roots2).get("user_extra") or []
        self.assertIn("shell-profile:%s:manual" % path2,
                      [e.get("id") for e in extras])

    def test_shell_profile_use_in_another_file_blocks_export_rename(self):
        roots = self._roots()
        zprofile = os.path.join(roots.home, ".zprofile")
        zshrc = os.path.join(roots.home, ".zshrc")
        _write(zprofile, "export TRACKER_AUTH=value\n")
        _write(zshrc, "alias bobapi='echo $TRACKER_AUTH'\n")
        report = rename_sweep.check(roots)
        self.assertFalse([i for i in report["items"] if i.get("cls") == "edit"])
        item = _find(report, "shell-profile:" + zprofile)
        self.assertEqual(item["cls"], "user")
        self.assertIn(1, item["lines"])
        self.assertIn("AUTH", item["names"])

    def test_unknown_export_name_stays_out_of_names_and_commands(self):
        roots = self._roots()
        path = os.path.join(roots.home, ".zshrc")
        _write(path, "export TRACKER_CUSTOM=x\n")
        report = rename_sweep.check(roots)
        for item in report["items"]:
            self.assertNotIn("CUSTOM", item.get("names") or [])
            self.assertNotIn("CUSTOM", item.get("command") or "")

    def test_bash_profile_uses_bash_n(self):
        roots = self._roots()
        path = os.path.join(roots.home, ".bashrc")
        _write(path, "export TRACKER_AUTH=value\n")
        bindir, log = self._fake_shell("bash", 0)
        report = rename_sweep.check(roots)
        with mock.patch.dict(os.environ, {
                "PATH": bindir + os.pathsep + os.environ.get("PATH", "")}):
            rename_sweep.sweep(roots, report)
        self.assertEqual(_read(path), b"export BOB_AUTH=value\n")
        with open(log) as fh:
            self.assertIn("-n", fh.read())

    def _fake_git(self):
        bindir = os.path.join(self.tmp, "gitbin")
        os.makedirs(bindir, exist_ok=True)
        log = os.path.join(self.tmp, "git.log")
        script = os.path.join(bindir, "git")
        _write(script, "#!%s\n"
               "import os, sys\n"
               "with open(os.environ['FAKE_GIT_LOG'], 'a') as fh:\n"
               "    fh.write(repr(sys.argv[1:]) + '\\n')\n"
               "args = sys.argv[1:]\n"
               "if 'ls-remote' in args:\n"
               "    url = args[-2]\n"
               "    sha = (os.environ.get('FAKE_OLD_SHA', '')\n"
               "           if 'ai-tracker' in url or url == 'personal'\n"
               "           else os.environ.get('FAKE_NEW_SHA', ''))\n"
               "    if sha:\n"
               "        sys.stdout.write(sha + '\\trefs/heads/main\\n')\n"
               "        sys.exit(0)\n"
               "    sys.exit(2)\n"
               "sys.exit(0)\n" % sys.executable)
        os.chmod(script, 0o755)
        return bindir, log

    def test_git_remote_same_sha_and_rate_limit(self):
        roots = self._roots()
        cfg = os.path.join(roots.repo, ".git", "config")
        original = ('[remote "personal"]\n'
                    '\turl = https://example.com/acme/ai-tracker.git\n'
                    '[remote "example-org"]\n'
                    '\turl = https://example.com/example-org/ai-tracker.git\n')
        _write(cfg, original, 0o600)
        bindir, log = self._fake_git()
        env = {"PATH": bindir + os.pathsep + os.environ.get("PATH", ""),
               "FAKE_GIT_LOG": log,
               "FAKE_OLD_SHA": "a" * 40,
               "FAKE_NEW_SHA": "b" * 40}
        report = rename_sweep.check(roots)
        self.assertEqual(_find(report, "git-remote:personal")["cls"], "edit")
        other = _find(report, "git-remote:example-org")
        self.assertEqual(other["cls"], "user")
        self.assertEqual(other["title"],
                         "remote example-org still points at ai-tracker; left alone")
        self.assertIsNone(other["command"])
        with mock.patch.dict(os.environ, env):
            rename_sweep.sweep(roots, report)
        with open(log) as fh:
            calls = fh.read()
        self.assertEqual(calls.count("ls-remote"), 2)
        self.assertNotIn("set-url", calls)
        extras = rename_sweep._load_swept(roots).get("user_extra") or []
        self.assertIn("git-remote:personal:manual",
                      [e.get("id") for e in extras])
        # Within 24 h the second sweep makes no network call.
        with mock.patch.dict(os.environ, env):
            rename_sweep.sweep(roots, report)
        with open(log) as fh:
            self.assertEqual(fh.read().count("ls-remote"), 2)
        # Past the stamp, matching shas set the URL once; example-org is untouched.
        data = __import__("json").loads(_read(roots.report_file))
        data["swept"]["remote_check_at"] = 0
        _write(roots.report_file, __import__("json").dumps(data))
        env["FAKE_NEW_SHA"] = "a" * 40
        with mock.patch.dict(os.environ, env):
            rename_sweep.sweep(roots, rename_sweep.check(roots))
        with open(log) as fh:
            calls = fh.read()
        self.assertEqual(calls.count("ls-remote"), 4)
        self.assertEqual(calls.count("set-url"), 1)
        self.assertIn("'personal'", calls)
        self.assertIn("https://example.com/acme/bobthebuilder.git", calls)
        for line in calls.splitlines():
            if "set-url" in line:
                self.assertNotIn("example-org", line)
        backups = glob.glob(cfg + ".bob-bak-*")
        self.assertEqual(len(backups), 1)
        self.assertEqual(_read(backups[0]).decode(), original)
        self.assertEqual(stat.S_IMODE(os.stat(backups[0]).st_mode), 0o600)


    def test_backup_mode_is_0600_for_a_0644_profile(self):
        roots = self._roots()
        path = os.path.join(roots.home, ".zshrc")
        _write(path, "export TRACKER_AUTH=value\n", 0o644)
        bindir, _log = self._fake_shell("zsh", 0)
        with mock.patch.dict(os.environ, {
                "PATH": bindir + os.pathsep + os.environ.get("PATH", "")}):
            rename_sweep.sweep(roots, rename_sweep.check(roots))
        backups = glob.glob(path + ".bob-bak-*")
        self.assertEqual(len(backups), 1)
        self.assertEqual(stat.S_IMODE(os.stat(backups[0]).st_mode), 0o600)

    def test_reverted_edit_is_user_and_keeps_one_backup(self):
        roots = self._roots()
        path = os.path.join(roots.home, ".zshrc")
        original = "export TRACKER_AUTH=value\n"
        _write(path, original, 0o600)
        bindir, _log = self._fake_shell("zsh", 0)
        env = {"PATH": bindir + os.pathsep + os.environ.get("PATH", "")}
        with mock.patch.dict(os.environ, env):
            rename_sweep.sweep(roots, rename_sweep.check(roots))
        self.assertIn("export BOB_AUTH=value", _read(path).decode())
        backups = glob.glob(path + ".bob-bak-*")
        self.assertEqual(len(backups), 1)
        _write(path, original, 0o600)
        report = rename_sweep.check(roots)
        self.assertEqual(_find(report, "shell-profile:" + path)["cls"], "user")
        with mock.patch.dict(os.environ, env):
            rename_sweep.sweep(roots, report)
        self.assertEqual(_read(path).decode(), original)
        self.assertEqual(glob.glob(path + ".bob-bak-*"), backups)

    def test_manual_extra_is_pruned_when_its_base_item_is_gone(self):
        roots = self._roots()
        cfg = os.path.join(roots.repo, ".git", "config")
        _write(cfg, '[remote "personal"]\n'
                    '\turl = https://example.com/acme/bob.git\n')
        _write(roots.report_file, json.dumps({"swept": {"user_extra": [{
            "id": "git-remote:personal:manual", "cls": "user",
            "title": "stale", "path": cfg, "required": True,
            "command": "true", "reason": ""}]}}))
        report = rename_sweep.check(roots)
        self.assertNotIn("git-remote:personal:manual",
                         [i.get("id") for i in report["items"]])
        rename_sweep._cache(report, roots)
        summary = rename_sweep.summary()
        self.assertNotIn("git-remote:personal:manual",
                         [i.get("id") for i in summary["action"]])


if __name__ == "__main__":
    unittest.main()
