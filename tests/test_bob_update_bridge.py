"""The ai-tracker -> Bob update bridge: the tracked alias, the automatic first-start state
migration, and the one-time LaunchAgent re-registration.

The old pre-flight string below is FROZEN: every pre-rename version with Update ships exactly
these bytes (aitracker/update.py, commits 2bca388..46c61ac). Never edit it — it is the contract
the alias exists to satisfy.
"""
import contextlib
import io
import json
import os
import plistlib
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock

from bob import config, schedule, server

OLD_PREFLIGHT = (
    "import sys, json; sys.path.insert(0, sys.argv[1]); import aitracker.server, aitracker.cli; "
    "from aitracker import config, page; "
    "config.apply_overrides(json.load(open(sys.argv[2])) if sys.argv[2] else {}); "
    "page.build_page(); print(aitracker.__version__)")

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _archive(dest):
    """Extract `git archive HEAD` into dest (the shipped tree, not the working tree)."""
    out = subprocess.run(["git", "-C", REPO, "archive", "--format=tar", "HEAD"],
                         check=True, stdout=subprocess.PIPE).stdout
    with tarfile.open(fileobj=io.BytesIO(out)) as tf:
        tf.extractall(dest)
    return dest


def _write(path, text="x", mode=0o600):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write(text)
    os.chmod(path, mode)
    return path


class AliasTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        _archive(self.tmp.name)
        self.cfg = _write(os.path.join(self.tmp.name, "old-config.json"), "{}")

    def test_old_preflight_passes_on_head(self):
        r = subprocess.run([sys.executable, "-I", "-c", OLD_PREFLIGHT, self.tmp.name, self.cfg],
                           cwd=self.tmp.name, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        import bob
        self.assertEqual(r.stdout.strip(), bob.__version__)

    def test_alias_is_the_bob_module_not_a_second_copy(self):
        code = ("import sys; sys.path.insert(0, %r); "
                "import aitracker.server, aitracker.config, bob.server, bob.config; "
                "assert aitracker.config is bob.config; "
                "assert aitracker.server is bob.server; "
                "assert bob.server.__spec__.name == 'bob.server'" % REPO)
        r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_dash_m_aitracker_runs_bob_cli(self):
        code = ("import runpy, sys; sys.path.insert(0, %r); "
                "sys.argv = ['aitracker', '--version']; "
                "runpy.run_module('aitracker', run_name='__main__')" % self.tmp.name)
        r = subprocess.run([sys.executable, "-I", "-c", code], cwd=self.tmp.name,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        import bob
        self.assertEqual(r.stdout.strip(), "bob " + bob.__version__)


class GitignoreTests(unittest.TestCase):
    def test_only_the_alias_files_are_tracked(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        subprocess.run(["git", "-C", tmp.name, "init", "-q"], check=True)
        with open(os.path.join(REPO, ".gitignore")) as fh:
            ignore = fh.read()
        with open(os.path.join(tmp.name, ".gitignore"), "w") as fh:
            fh.write(ignore)
        for rel in ("aitracker/config.json", "aitracker/.bob-migrated",
                    "aitracker/gateway-settings/x.json", "aitracker/__init__.py",
                    "aitracker/__main__.py"):
            _write(os.path.join(tmp.name, rel), "")
        for rel in ("aitracker/config.json", "aitracker/.bob-migrated", "aitracker/gateway-settings"):
            r = subprocess.run(["git", "-C", tmp.name, "check-ignore", "-q", "--no-index", rel])
            self.assertEqual(r.returncode, 0, rel + " should be ignored")
        for rel in ("aitracker/__init__.py", "aitracker/__main__.py"):
            r = subprocess.run(["git", "-C", tmp.name, "check-ignore", "-q", "--no-index", rel])
            self.assertEqual(r.returncode, 1, rel + " must be tracked")


class MigrateFixture(unittest.TestCase):
    """Same temp-dir shape as test_bob_rename.MigrateStateTests, plus the marker/index rules."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.path.join(self.tmp.name, "aitracker")
        self.new = os.path.join(self.tmp.name, "bob")
        os.makedirs(self.old)
        os.makedirs(self.new)
        _write(os.path.join(self.new, "__init__.py"), "")
        self.patches = [
            mock.patch.object(config, "_HERE", self.new),
            mock.patch.object(config, "GATEWAY_SETTINGS_DIR",
                              os.path.join(self.new, "gateway-settings")),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def _write_old(self, rel, text="x", mode=0o600):
        return _write(os.path.join(self.old, rel), text, mode)

    def test_moves_state_writes_marker_and_keeps_mode(self):
        self._write_old("config.json", "{}", 0o600)
        self._write_old("notes.json", "[]", 0o640)
        rows = dict(config.migrate_state())
        self.assertEqual(rows["config.json"], "moved")
        self.assertEqual(rows["notes.json"], "moved")
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.new, "config.json")).st_mode), 0o600)
        self.assertTrue(os.path.exists(os.path.join(self.old, ".bob-migrated")))

    def test_alias_only_old_dir_is_a_noop_even_with_new_gateway_settings(self):
        _write(os.path.join(self.old, "__init__.py"), "")
        _write(os.path.join(self.old, "__main__.py"), "")
        os.makedirs(os.path.join(self.old, "__pycache__"))
        os.makedirs(os.path.join(self.new, "gateway-settings"))
        self.assertEqual(config.migrate_state(), [])
        self.assertFalse(os.path.lexists(os.path.join(self.old, ".bob-migrated")))
        self.assertFalse(os.path.lexists(os.path.join(self.old, "gateway-settings")))

    def test_half_migrated_completes_and_repairs_the_link(self):
        self._write_old(".bob-migrated", "")
        self._write_old("flags.json", "{}")
        _write(os.path.join(self.new, "gateway-settings", "claude-mix-abc.json"), "{}")
        rows = dict(config.migrate_state())
        self.assertEqual(rows["flags.json"], "moved")
        self.assertEqual(rows["gateway-settings"], "old path symlinked")
        self.assertTrue(os.path.islink(os.path.join(self.old, "gateway-settings")))
        self.assertEqual(os.path.realpath(os.path.join(self.old, "gateway-settings")),
                         os.path.realpath(os.path.join(self.new, "gateway-settings")))

    def test_refused_while_a_port_file_names_a_live_listener(self):
        self._write_old("flags.json", "{}")
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        self.addCleanup(srv.close)
        port = srv.getsockname()[1]
        self._write_old("port", str(port))
        self.assertEqual(
            config.migrate_state(),
            [("all", "refused: a tracker is still running on :%d; stop it first" % port)])
        self.assertTrue(os.path.isfile(os.path.join(self.old, "flags.json")))
        self.assertFalse(os.path.exists(os.path.join(self.old, ".bob-migrated")))

    def test_index_moves_only_as_a_complete_idle_set(self):
        self._write_old("index.db", "db")
        self._write_old("index.db-wal", "", 0o600)
        self._write_old("index.db-shm", "shm")
        rows = dict(config.migrate_state(include_index=True))
        self.assertEqual(rows["index.db"], "moved")
        self.assertEqual(rows["index.db-wal"], "moved")
        self.assertEqual(rows["index.db-shm"], "moved")
        self.assertTrue(os.path.isfile(os.path.join(self.new, "index.db")))

    def test_index_stays_when_wal_is_nonempty_or_a_destination_exists(self):
        self._write_old("index.db", "db")
        self._write_old("index.db-wal", "live")
        rows = dict(config.migrate_state(include_index=True))
        self.assertEqual(rows["index.db"], "kept (old WAL is non-empty)")
        self.assertTrue(os.path.isfile(os.path.join(self.old, "index.db")))
        os.remove(os.path.join(self.old, "index.db-wal"))
        _write(os.path.join(self.new, "index.db-wal"), "")
        rows = dict(config.migrate_state(include_index=True))
        self.assertEqual(rows["index.db"], "kept (destination exists)")
        self.assertTrue(os.path.isfile(os.path.join(self.old, "index.db")))

    def test_cli_default_leaves_the_index_cache(self):
        self._write_old("index.db", "cache")
        rows = dict(config.migrate_state())
        self.assertNotIn("index.db", rows)
        self.assertTrue(os.path.isfile(os.path.join(self.old, "index.db")))

    def test_startup_migration_defers_to_a_running_legacy_pending_scan(self):
        import fcntl
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        lock = _write(os.path.join(home.name, ".ai-tracker-pending.lock"), "")
        self._write_old("flags.json", "{}")
        held = open(lock)
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with mock.patch.dict(os.environ, {"HOME": home.name}), \
                 mock.patch.object(schedule, "_under_test", lambda: False), \
                 contextlib.redirect_stderr(io.StringIO()) as err:
                server._auto_migrate_state()
            self.assertIn("deferred", err.getvalue())
            self.assertTrue(os.path.isfile(os.path.join(self.old, "flags.json")))
        finally:
            fcntl.flock(held, fcntl.LOCK_UN)
            held.close()
        with mock.patch.dict(os.environ, {"HOME": home.name}), \
             mock.patch.object(schedule, "_under_test", lambda: False), \
             contextlib.redirect_stderr(io.StringIO()):
            server._auto_migrate_state()
        self.assertTrue(os.path.isfile(os.path.join(self.new, "flags.json")))

    def test_startup_log_never_contains_the_key(self):
        secret = "sk-or-test-0123456789abcdef"
        self._write_old("config.json", json.dumps({"OPENROUTER_API_KEY": secret}))
        with mock.patch.object(schedule, "_under_test", lambda: False), \
             mock.patch.object(config, "CONFIG_FILE", os.path.join(self.new, "config.json")), \
             contextlib.redirect_stderr(io.StringIO()) as err:
            server._auto_migrate_state()
        self.assertNotIn(secret, err.getvalue())
        self.assertIn("config.json", err.getvalue())


class RunOrderTests(unittest.TestCase):
    def test_migration_runs_before_config_is_applied(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old = os.path.join(tmp.name, "aitracker")
        new = os.path.join(tmp.name, "bob")
        os.makedirs(old)
        os.makedirs(new)
        _write(os.path.join(new, "__init__.py"), "")
        _write(os.path.join(old, "config.json"), json.dumps({"LIVE_WINDOW": 321}))
        applied = []

        class Stop(Exception):
            pass

        with mock.patch.object(config, "_HERE", new), \
             mock.patch.object(config, "CONFIG_FILE", os.path.join(new, "config.json")), \
             mock.patch.object(config, "GATEWAY_SETTINGS_DIR",
                               os.path.join(new, "gateway-settings")), \
             mock.patch.object(config, "BIND_HOST", config.BIND_HOST), \
             mock.patch.object(config, "BIND_PORT", config.BIND_PORT), \
             mock.patch.object(config, "SERVICE", config.SERVICE), \
             mock.patch.object(schedule, "_under_test", lambda: False), \
             mock.patch.object(config, "apply_overrides",
                               side_effect=lambda o: applied.append(dict(o))), \
             mock.patch.object(server, "secure_config_file", lambda: None), \
             mock.patch.object(server, "_page_response", lambda: None), \
             mock.patch.object(server.signal, "signal", lambda *a: None), \
             mock.patch.object(server, "bind", side_effect=Stop()), \
             mock.patch("bob.term_vt.adopt_inherited", lambda *a: None), \
             mock.patch("bob.models._upgrade_created", lambda: []):
            with self.assertRaises(Stop):
                server.run(port=8899, service=False)
        self.assertTrue(applied)
        self.assertEqual(applied[0].get("LIVE_WINDOW"), 321)


class ReregisterTests(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.root = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.addCleanup(self.root.cleanup)
        for p in (mock.patch.dict(os.environ, {"HOME": self.home.name}),
                  mock.patch.object(schedule, "_root", lambda: self.root.name),
                  mock.patch.object(schedule, "_is_temp", lambda p: False),
                  mock.patch.object(schedule, "_is_linked_worktree", lambda: False),
                  mock.patch.object(schedule.sys, "platform", "darwin"),
                  mock.patch.object(schedule.time, "sleep", lambda s: None),
                  mock.patch.object(schedule, "_under_test", lambda: False),
                  mock.patch.object(config, "SERVICE", True)):
            p.start()
            self.addCleanup(p.stop)
        self.legacy = os.path.join(self.home.name, "Library", "LaunchAgents",
                                   schedule.LEGACY_SVC_LABEL + ".plist")
        self._write_legacy(self.root.name)

    def _write_legacy(self, working_dir):
        os.makedirs(os.path.dirname(self.legacy), exist_ok=True)
        with open(self.legacy, "wb") as fh:
            fh.write(plistlib.dumps({
                "Label": schedule.LEGACY_SVC_LABEL,
                "ProgramArguments": [sys.executable, "-m", "aitracker", "--service"],
                "WorkingDirectory": working_dir,
                "EnvironmentVariables": {"PORT": "8790", "HOST": "127.0.0.1"},
            }))

    def test_reregisters_and_stages_the_restore_path(self):
        calls = []

        class Run:
            def __call__(self, argv, **kw):
                calls.append(argv)
                return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

        spawned = []
        result = schedule.reregister_legacy_service(8790, "127.0.0.1", run=Run(),
                                                    popen=lambda argv, **kw: spawned.append(argv))
        self.assertEqual(result["action"], "reregistered", result)
        with open(schedule.svc_plist_path(), "rb") as fh:
            plist = plistlib.load(fh)
        self.assertEqual(plist["ProgramArguments"], [sys.executable, "-m", "bob", "--service"])
        self.assertEqual(plist["EnvironmentVariables"]["PORT"], "8790")
        self.assertFalse(os.path.exists(self.legacy))
        self.assertTrue(os.path.exists(self.legacy + ".bob-bak"))
        self.assertEqual(spawned[0][-1], self.legacy + ".bob-bak")
        self.assertIn('if launchctl bootstrap "$3" "$4"', spawned[0][2])
        self.assertIn('mv -f "$5" "${5%.bob-bak}"', spawned[0][2])

    def test_skipped_when_the_bob_plist_exists(self):
        _write(schedule.svc_plist_path(), "")
        self.assertEqual(schedule.reregister_legacy_service(8790, "127.0.0.1")["action"],
                         "skipped")
        self.assertTrue(os.path.exists(self.legacy))

    def test_skipped_when_working_directory_is_another_checkout(self):
        self._write_legacy("/somewhere/else")
        self.assertEqual(schedule.reregister_legacy_service(8790, "127.0.0.1")["action"],
                         "skipped")
        self.assertTrue(os.path.exists(self.legacy))

    def test_skipped_when_not_the_service(self):
        with mock.patch.object(config, "SERVICE", False):
            self.assertEqual(schedule.reregister_legacy_service(8790, "127.0.0.1")["action"],
                             "skipped")

    def test_skipped_under_test(self):
        with mock.patch.object(schedule, "_under_test", lambda: True):
            self.assertEqual(schedule.reregister_legacy_service(8790, "127.0.0.1")["action"],
                             "skipped")

    def test_helper_restores_the_legacy_plist_when_bob_will_not_bootstrap(self):
        bindir = tempfile.TemporaryDirectory()
        self.addCleanup(bindir.cleanup)
        log = os.path.join(bindir.name, "calls.log")
        launchctl = os.path.join(bindir.name, "launchctl")
        with open(launchctl, "w") as fh:
            fh.write("#!/bin/sh\n"
                     'echo "$@" >> "%s"\n'
                     'case "$*" in\n'
                     '  *bootstrap*com.bob.server.plist) exit 1 ;;\n'
                     "esac\n"
                     "exit 0\n" % log)
        os.chmod(launchctl, 0o755)
        spawned = []
        result = schedule.reregister_legacy_service(8790, "127.0.0.1", run=lambda *a, **k: None,
                                                    popen=lambda argv, **kw: spawned.append(argv))
        self.assertEqual(result["action"], "reregistered", result)
        env = dict(os.environ)
        env["PATH"] = bindir.name + os.pathsep + env.get("PATH", "")
        # Run the exact sh -c body svc_spawn_deferred built, with a stub launchctl.
        subprocess.run(spawned[0], env=env, check=True)
        self.assertTrue(os.path.exists(self.legacy))
        self.assertFalse(os.path.exists(self.legacy + ".bob-bak"))
        with open(log) as fh:
            self.assertIn(self.legacy, fh.read())


if __name__ == "__main__":
    unittest.main()