"""Hermetic tests for the checkout-folder rename (bob/folder_rename.py).

Every path lives under a per-test temp dir. The real ~/.claude, LaunchAgents, git
checkout and server are never touched.
"""
import errno
import json
import os
import plistlib
import re
import stat
import sys
import tempfile
import unittest
from unittest import mock

from bob import folder_rename


def write(path, text="", mode=None):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
    if mode is not None:
        os.chmod(path, mode)
    return path


class _Lock(object):
    def __init__(self, got=True):
        self.got = got

    def __enter__(self):
        return self.got

    def __exit__(self, *a):
        return False


class FolderRenameTests(unittest.TestCase):
    def setUp(self):
        self.tmp_obj = tempfile.TemporaryDirectory()
        self.tmp = self.tmp_obj.name
        self.patches = [
            mock.patch.object(folder_rename.schedule, "_under_test", lambda: False),
            mock.patch.object(folder_rename.schedule, "_is_temp", lambda p: False),
            mock.patch.object(folder_rename, "_git_toplevel",
                              lambda repo: os.path.realpath(repo)),
            mock.patch("bob.update._pending_lock", lambda: _Lock()),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp_obj.cleanup()

    def roots(self, name, service=False, home_name="home", base=None):
        base = base or self.tmp
        repo = os.path.join(base, name)
        pkg = os.path.join(repo, "bob")
        os.makedirs(pkg, exist_ok=True)
        write(os.path.join(pkg, "__init__.py"), "")
        if not os.path.lexists(os.path.join(repo, ".git")):
            os.makedirs(os.path.join(repo, ".git"))
        home = os.path.join(base, home_name)
        agents = os.path.join(home, "Library", "LaunchAgents")
        os.makedirs(agents, exist_ok=True)
        return folder_rename.Roots(repo, home, agents, uid=os.getuid(),
                                   service=service)

    def case_roots(self, case, name, service=False):
        base = os.path.join(self.tmp, case)
        os.makedirs(base, exist_ok=True)
        return self.roots(name, service=service, base=base)

    def test_renames_and_leaves_relative_symlink(self):
        r = self.roots("ai-tracker")
        result = folder_rename.rename(r)
        new = os.path.join(self.tmp, "bobthebuilder")
        self.assertEqual(result["state"], "done")
        self.assertTrue(os.path.isdir(new))
        self.assertTrue(os.path.islink(r.repo))
        self.assertEqual(os.readlink(r.repo), "bobthebuilder")
        ledger_path = os.path.join(new, "bob", "folder_rename.json")
        with open(ledger_path) as fh:
            ledger = json.load(fh)
        self.assertEqual(ledger["state"], "done")
        self.assertEqual(ledger["from"],
                         os.path.join(os.path.dirname(os.path.realpath(new)),
                                      "ai-tracker"))
        self.assertEqual(ledger["to"], os.path.realpath(new))
        self.assertEqual(stat.S_IMODE(os.stat(ledger_path).st_mode), 0o600)

    def test_any_name_without_bob_is_renamed(self):
        r = self.roots("my-dash")
        result = folder_rename.rename(r)
        self.assertEqual(result["state"], "done")
        self.assertTrue(os.path.isdir(os.path.join(self.tmp, "bobthebuilder")))

    def test_rename_moves_project_slugs_without_sweep(self):
        for disabled in (False, True):
            with self.subTest(sweep_disabled=disabled):
                r = self.case_roots("slug-%s" % disabled, "ai-tracker")
                old = os.path.realpath(r.repo)
                new = os.path.join(os.path.dirname(old), "bobthebuilder")
                old_slug = re.sub(r"[^A-Za-z0-9]", "-", old)
                new_slug = re.sub(r"[^A-Za-z0-9]", "-", new)
                base = os.path.join(r.home, ".claude", "projects")
                main = os.path.join(base, old_slug)
                wt = os.path.join(base, old_slug + "--claude-worktrees-wt")
                os.makedirs(os.path.join(main, "memory"))
                write(os.path.join(main, "s1.jsonl"), "session\n")
                os.makedirs(wt)
                write(os.path.join(wt, "s2.jsonl"), "worktree\n")
                env = {"BOB_RENAME_SWEEP": "0"} if disabled else {}
                with mock.patch.dict(os.environ, env):
                    result = folder_rename.rename(r)
                self.assertEqual(result["state"], "done")
                self.assertEqual(result["slugs_moved"], 2)
                self.assertEqual(result["slugs_exist"], 0)
                new_main = os.path.join(base, new_slug)
                new_wt = os.path.join(base, new_slug + "--claude-worktrees-wt")
                self.assertTrue(os.path.isdir(new_main))
                self.assertFalse(os.path.islink(new_main))
                self.assertTrue(os.path.isdir(os.path.join(new_main, "memory")))
                with open(os.path.join(new_main, "s1.jsonl")) as fh:
                    self.assertEqual(fh.read(), "session\n")
                self.assertTrue(os.path.isdir(new_wt))
                self.assertTrue(os.path.islink(main))
                self.assertEqual(os.readlink(main), new_slug)
                self.assertTrue(os.path.islink(wt))
                self.assertEqual(os.readlink(wt),
                                 new_slug + "--claude-worktrees-wt")
                with open(os.path.join(new, "bob", "folder_rename.json")) as fh:
                    ledger = json.load(fh)
                self.assertEqual(ledger["slugs_moved"], 2)
                self.assertEqual(ledger["slugs_exist"], 0)

    def test_non_primary_checkout_is_a_silent_skip(self):
        r = self.case_roots("probe", "ai-tracker-opencode")
        os.rmdir(os.path.join(r.repo, ".git"))
        write(os.path.join(r.repo, ".git"), "gitdir: /elsewhere\n")
        result = folder_rename.rename(r)
        self.assertEqual(result["action"], "skip")
        self.assertFalse(os.path.lexists(
            os.path.join(r.repo, "bob", "folder_rename.json")))
        with mock.patch.object(folder_rename, "default_roots",
                               lambda *a, **k: r):
            self.assertIsNone(folder_rename.status())

    def test_pending_busy_refuses_without_touching_the_directory(self):
        r = self.roots("ai-tracker")
        with mock.patch("bob.update._pending_lock", lambda: _Lock(False)):
            result = folder_rename.rename(r)
        self.assertEqual(result["action"], "refuse")
        self.assertEqual(result["reason"], "pending busy")
        self.assertTrue(os.path.isdir(r.repo))
        self.assertFalse(os.path.islink(r.repo))
        self.assertFalse(os.path.lexists(
            os.path.join(self.tmp, "bobthebuilder")))

    def test_names_containing_bob_are_never_renamed(self):
        for name in ("bob", "bobthebuilder", "my-bob-app", "BOBStudio"):
            with self.subTest(name=name):
                r = self.roots(name)
                before = os.path.realpath(r.repo)
                result = folder_rename.plan(r)
                self.assertEqual(result["action"], "skip")
                self.assertEqual(os.path.realpath(r.repo), before)
                self.assertFalse(os.path.islink(r.repo))

    def test_refusals_leave_the_directory_alone(self):
        def refused(case, name, setup):
            with self.subTest(case=case):
                r = self.case_roots(case, name)
                setup(r)
                self.assertEqual(folder_rename.plan(r)["action"], "refuse")
                self.assertTrue(os.path.isdir(r.repo))
                self.assertFalse(os.path.islink(r.repo))

        def target_dir(r):
            os.makedirs(os.path.join(os.path.dirname(r.repo), "bobthebuilder"))

        def target_link(r):
            os.symlink("nowhere", os.path.join(os.path.dirname(r.repo),
                                                "bobthebuilder"))

        def git_file(r):
            os.rmdir(os.path.join(r.repo, ".git"))
            write(os.path.join(r.repo, ".git"), "gitdir: /elsewhere\n")

        def index_lock(r):
            write(os.path.join(r.repo, ".git", "index.lock"), "")

        def live_port(r):
            write(os.path.join(r.repo, "bob", "port"), "8790")

        def service_owner(r):
            with open(os.path.join(r.agents, "com.bob.server.plist"), "wb") as fh:
                plistlib.dump({"WorkingDirectory": r.repo}, fh)

        def skipped(case, name, setup):
            with self.subTest(case=case):
                r = self.case_roots(case, name)
                setup(r)
                decision = folder_rename.plan(r)
                self.assertEqual(decision["action"], "skip")
                self.assertTrue(os.path.isdir(r.repo))
                self.assertFalse(os.path.islink(r.repo))
                self.assertFalse(os.path.lexists(
                    os.path.join(r.repo, "bob", "folder_rename.json")))

        refused("target-dir", "ai-tracker", target_dir)
        refused("target-link", "ai-tracker", target_link)
        skipped("git-file", "ai-tracker", git_file)
        skipped("worktree", os.path.join(".claude", "worktrees", "ai-tracker"),
                lambda r: None)
        refused("index-lock", "ai-tracker", index_lock)
        with mock.patch.object(folder_rename, "_port_file_live", lambda p: True):
            refused("live-port", "ai-tracker", live_port)
        refused("service-owner", "ai-tracker", service_owner)

    def test_second_rename_failure_rolls_back_and_pauses(self):
        real_rename = os.rename
        calls = {"n": 0}

        def flaky(a, b):
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError(errno.EIO, "boom")
            return real_rename(a, b)

        for attempt in range(1, 6):
            r = self.roots("ai-tracker")
            with mock.patch.object(folder_rename.os, "rename", side_effect=flaky):
                result = folder_rename.rename(r)
            self.assertTrue(os.path.isdir(r.repo))
            self.assertFalse(os.path.islink(r.repo))
            self.assertFalse(os.path.lexists(os.path.join(self.tmp, "bobthebuilder")))
            self.assertFalse([n for n in os.listdir(self.tmp)
                             if n.startswith(".bobthebuilder-link-")])
            with open(os.path.join(r.repo, "bob", "folder_rename.json")) as fh:
                ledger = json.load(fh)
            self.assertEqual(ledger["failures"], attempt)
            self.assertEqual(ledger["state"],
                             "paused" if attempt >= 5 else "failed")
            calls["n"] = 0
            paused = r
        self.assertEqual(folder_rename.plan(paused)["action"], "refuse")
        self.assertEqual(folder_rename.plan(paused)["reason"], "paused")

    def test_reexec_maps_argv_and_pythonpath(self):
        old = os.path.join(self.tmp, "old")
        logical = os.path.join(self.tmp, "logical-old")
        new = os.path.join(self.tmp, "bobthebuilder")
        argv = [sys.executable, old + "/bob/__main__.py", "--service"]
        with mock.patch.object(sys, "orig_argv", argv, create=True), \
             mock.patch.dict(os.environ, {"PYTHONPATH": old + os.pathsep
                                          + logical + "/lib"}), \
             mock.patch.object(folder_rename.os, "chdir") as chdir, \
             mock.patch.object(folder_rename.os, "execv") as execv, \
             mock.patch("bob.update._cloexec_all"):
            os.environ.pop("BOB_FOLDER_RENAMED", None)
            folder_rename._reexec(old, new, logical)
            self.assertEqual(os.environ["PYTHONPATH"],
                             new + os.pathsep + new + "/lib")
            self.assertNotIn("BOB_FOLDER_RENAMED", os.environ)
        chdir.assert_called_once_with(new)
        self.assertEqual(execv.call_args[0][0], sys.executable)
        self.assertEqual(execv.call_args[0][1],
                         [sys.executable, new + "/bob/__main__.py", "--service"])

    def test_server_run_renames_before_migration_and_bind(self):
        from bob import config, server
        order = []
        stub = mock.Mock()
        stub.run_at_start.side_effect = lambda service: order.append("folder")

        class Stop(Exception):
            pass

        def bind(*a, **k):
            order.append("bind")
            raise Stop()

        with mock.patch.dict(sys.modules, {"bob.folder_rename": stub}), \
             mock.patch.object(server, "_auto_migrate_state",
                               side_effect=lambda: order.append("migrate") or "none"), \
             mock.patch.object(server, "bind", side_effect=bind), \
             mock.patch.object(server, "secure_config_file", lambda: None), \
             mock.patch.object(server, "_page_response", lambda: None), \
             mock.patch.object(server.signal, "signal", lambda *a: None), \
             mock.patch.object(config, "apply_overrides", lambda o: None), \
             mock.patch("bob.term_vt.adopt_inherited", lambda *a: None):
            with self.assertRaises(Stop):
                server.run(port=8899, service=False)
        self.assertEqual(order, ["folder", "migrate", "bind"])


if __name__ == "__main__":
    unittest.main()
