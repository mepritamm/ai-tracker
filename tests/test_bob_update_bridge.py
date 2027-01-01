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
import runpy
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.request
from unittest import mock

from bob import config, schedule, server

try:
    import fcntl
except ImportError:                       # Windows
    fcntl = None

OLD_PREFLIGHT = (
    "import sys, json; sys.path.insert(0, sys.argv[1]); import aitracker.server, aitracker.cli; "
    "from aitracker import config, page; "
    "config.apply_overrides(json.load(open(sys.argv[2])) if sys.argv[2] else {}); "
    "page.build_page(); print(aitracker.__version__)")

OLD_CONFIG = {
    "OPENROUTER_API_KEY": "sk-or-test-0123456789abcdef",
    "TERMINAL": True,
    "LIVE_WINDOW": 321,
    "TERM_APP": "iTerm",
}

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _needs_fcntl(fn):
    return unittest.skipIf(fcntl is None, "no fcntl on this platform")(fn)


def _clean_env(**extra):
    """os.environ without Bob's own BOB_*/TRACKER_* mode vars or git's hook vars,
    plus `extra`. A rehearsal subprocess must not inherit a test runner's identity."""
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("BOB_", "TRACKER_", "GIT_")) and k != "PYTEST_CURRENT_TEST"}
    env.update(extra)
    return env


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
        # A real pre-rename config.json (not "{}"): the old pre-flight feeds it through the
        # new validators, so the keys an old install actually has must survive.
        self.cfg = _write(os.path.join(self.tmp.name, "old-config.json"),
                          json.dumps(OLD_CONFIG))
        self.env = _clean_env(
            TRACKER_PENDING_INTERVAL="off", TRACKER_SCHEDULER_AUTOINSTALL="0",
            GIT_TERMINAL_PROMPT="0", GIT_OPTIONAL_LOCKS="0", GCM_INTERACTIVE="never")

    def test_old_preflight_passes_on_head(self):
        r = subprocess.run([sys.executable, "-I", "-c", OLD_PREFLIGHT, self.tmp.name, self.cfg],
                           cwd=self.tmp.name, capture_output=True, text=True, env=self.env)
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
    def test_test_package_discards_inherited_git_environment(self):
        env = _clean_env(GIT_DIR="/unused-git-dir", GIT_INDEX_FILE="/unused-index",
                         GIT_WORK_TREE="/unused-tree", GIT_COMMON_DIR="/unused-common",
                         GIT_CONFIG_COUNT="0")
        code = ("import os; import tests; "
                "assert not any(key.startswith('GIT_') for key in os.environ)")
        r = subprocess.run([sys.executable, "-c", code], cwd=REPO, env=env,
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_only_the_alias_files_are_tracked(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = _clean_env()
        subprocess.run(["git", "-C", tmp.name, "init", "-q"], check=True, env=env)
        with open(os.path.join(REPO, ".gitignore")) as fh:
            ignore = fh.read()
        with open(os.path.join(tmp.name, ".gitignore"), "w") as fh:
            fh.write(ignore)
        for rel in ("aitracker/config.json", "aitracker/.bob-migrated",
                    "aitracker/gateway-settings/x.json", "aitracker/__init__.py",
                    "aitracker/__main__.py"):
            _write(os.path.join(tmp.name, rel), "")
        for rel in ("aitracker/config.json", "aitracker/.bob-migrated", "aitracker/gateway-settings"):
            r = subprocess.run(["git", "-C", tmp.name, "check-ignore", "-q", "--no-index", rel], env=env)
            self.assertEqual(r.returncode, 0, rel + " should be ignored")
        for rel in ("aitracker/__init__.py", "aitracker/__main__.py"):
            r = subprocess.run(["git", "-C", tmp.name, "check-ignore", "-q", "--no-index", rel], env=env)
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
        self.real_mix = os.path.join(REPO, "bob", "mix.json")
        self.mix = os.path.join(self.tmp.name, "mix.json")
        self.patches = [
            mock.patch.object(config, "_HERE", self.new),
            mock.patch.object(config, "GATEWAY_SETTINGS_DIR",
                              os.path.join(self.new, "gateway-settings")),
            # models._upgrade_created reads config.MIX_FILE at call time: keep every fixture
            # test away from the checkout's real wrapper records.
            mock.patch.object(config, "MIX_FILE", self.mix),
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

    def test_successful_migration_leaves_bytecode_for_the_sweep(self):
        self._write_old("__init__.py", "")
        self._write_old("__main__.py", "")
        self._write_old("config.json", "{}")
        self._write_old(os.path.join("__pycache__", "__init__.cpython-311.pyc"), "keep")
        self._write_old(os.path.join("__pycache__", "__main__.cpython-311.pyc"), "keep")
        self._write_old(os.path.join("__pycache__", "server.cpython-311.pyc"), "orphan")
        self._write_old(os.path.join("__pycache__", "cli.cpython-311.pyc"), "orphan")
        self._write_old(os.path.join("__pycache__", "notes.txt"), "keep")
        outside = os.path.join(self.tmp.name, "outside.pyc")
        with open(outside, "w") as fh:
            fh.write("outside")
        os.symlink(outside, os.path.join(self.old, "__pycache__", "linked.cpython-311.pyc"))
        rows = dict(config.migrate_state())
        self.assertEqual(rows["config.json"], "moved")
        cache = os.path.join(self.old, "__pycache__")
        # migrate_state() no longer purges bytecode; the sweep owns that path.
        for name in ("__init__.cpython-311.pyc", "__main__.cpython-311.pyc",
                     "server.cpython-311.pyc", "cli.cpython-311.pyc", "notes.txt"):
            self.assertTrue(os.path.isfile(os.path.join(cache, name)), name)
        self.assertTrue(os.path.islink(os.path.join(cache, "linked.cpython-311.pyc")))
        self.assertTrue(os.path.isfile(outside))

        from bob import rename_sweep
        home = os.path.join(self.tmp.name, "home")
        agents = os.path.join(home, "Library", "LaunchAgents")
        logs = os.path.join(home, "Library", "Logs")
        tdir = os.path.join(self.tmp.name, "t")
        for d in (home, agents, logs, tdir):
            os.makedirs(d, exist_ok=True)
        roots = rename_sweep.Roots(
            os.path.dirname(config._HERE), config._HERE, self.old,
            home, agents, logs, tdir, os.getuid(),
            tmp_root=os.path.join(self.tmp.name, "tmproot"),
            uv_tools=os.path.join(self.tmp.name, "uv"),
            localappdata=os.path.join(self.tmp.name, "local"),
            report_file=os.path.join(self.new, "rename_sweep.json"))
        with mock.patch("bob.models._cached", lambda: []):
            report = rename_sweep.check(roots)
            rename_sweep.sweep(roots, report)
        self.assertFalse(os.path.exists(os.path.join(cache, "server.cpython-311.pyc")))
        self.assertFalse(os.path.exists(os.path.join(cache, "cli.cpython-311.pyc")))
        self.assertTrue(os.path.isfile(os.path.join(cache, "__init__.cpython-311.pyc")))
        self.assertTrue(os.path.isfile(os.path.join(cache, "__main__.cpython-311.pyc")))
        self.assertTrue(os.path.isfile(os.path.join(cache, "notes.txt")))
        self.assertTrue(os.path.islink(os.path.join(cache, "linked.cpython-311.pyc")))
        self.assertTrue(os.path.isfile(outside))

        # a symlinked __pycache__ is never traversed by the sweep either
        other = os.path.join(self.tmp.name, "other")
        os.makedirs(other)
        real_cache = os.path.join(self.tmp.name, "real-cache")
        os.makedirs(real_cache)
        _write(os.path.join(real_cache, "server.cpython-311.pyc"), "orphan")
        os.symlink(real_cache, os.path.join(other, "__pycache__"))
        other_roots = rename_sweep.Roots(
            os.path.dirname(config._HERE), config._HERE, other,
            home, agents, logs, tdir, os.getuid(),
            tmp_root=os.path.join(self.tmp.name, "tmproot"),
            uv_tools=os.path.join(self.tmp.name, "uv"),
            localappdata=os.path.join(self.tmp.name, "local"),
            report_file=os.path.join(self.new, "rename_sweep.json"))
        with mock.patch("bob.models._cached", lambda: []):
            other_report = rename_sweep.check(other_roots)
            rename_sweep.sweep(other_roots, other_report)
        self.assertTrue(os.path.islink(os.path.join(other, "__pycache__")))
        self.assertTrue(os.path.isfile(os.path.join(real_cache, "server.cpython-311.pyc")))

    def test_stale_zero_byte_lock_is_not_state_and_is_removed(self):
        self._write_old("flags.json.lock", "", 0o600)
        _write(os.path.join(self.new, "flags.json.lock"), "", 0o600)
        self.assertFalse(config.legacy_state_pending())
        rows = dict(config.migrate_state())
        self.assertEqual(rows["flags.json.lock"], "removed (stale lock)")
        self.assertFalse(os.path.exists(os.path.join(self.old, "flags.json.lock")))
        from bob import rename_sweep
        home = os.path.join(self.tmp.name, "home")
        agents = os.path.join(home, "Library", "LaunchAgents")
        logs = os.path.join(home, "Library", "Logs")
        tdir = os.path.join(self.tmp.name, "t")
        for d in (home, agents, logs, tdir):
            os.makedirs(d, exist_ok=True)
        roots = rename_sweep.Roots(
            os.path.dirname(config._HERE), config._HERE, self.old,
            home, agents, logs, tdir, os.getuid(),
            tmp_root=os.path.join(self.tmp.name, "tmproot"),
            uv_tools=os.path.join(self.tmp.name, "uv"),
            localappdata=os.path.join(self.tmp.name, "local"),
            report_file=os.path.join(self.new, "rename_sweep.json"))
        with mock.patch("bob.models._cached", lambda: []):
            report = rename_sweep.check(roots)
        self.assertFalse([i for i in report["items"]
                          if i["id"].startswith("kept-state:")])

    def test_link_repaired_for_non_pristine_old_dir_without_marker(self):
        self._write_old("extra.txt", "x")
        _write(os.path.join(self.new, "gateway-settings", "claude-mix-abc.json"), "{}")
        rows = dict(config.migrate_state())
        self.assertEqual(rows["gateway-settings"], "old path symlinked")
        self.assertTrue(os.path.islink(os.path.join(self.old, "gateway-settings")))
        self.assertEqual(os.path.realpath(os.path.join(self.old, "gateway-settings")),
                         os.path.realpath(os.path.join(self.new, "gateway-settings")))

    def test_merge_by_hand_line_omits_index_and_locks(self):
        self._write_old("index.db", "old")
        _write(os.path.join(self.new, "index.db"), "new")
        self._write_old("flags.json.lock", "nonempty", 0o600)
        _write(os.path.join(self.new, "flags.json.lock"), "new", 0o600)
        with contextlib.redirect_stderr(io.StringIO()) as err:
            config.migrate_state(include_index=True)
        out = err.getvalue()
        self.assertNotIn("index.db", out)
        self.assertNotIn("flags.json.lock", out)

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
            [("all", "refused: a Bob server is still running on :%d; stop it first" % port)])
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

    @_needs_fcntl
    def test_startup_migration_defers_to_a_running_legacy_pending_scan(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        lock = _write(os.path.join(home.name, ".ai-tracker-pending.lock"), "")
        self._write_old("flags.json", "{}")
        held = open(lock)
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with mock.patch.dict(os.environ, {"HOME": home.name}), \
                 mock.patch.object(schedule, "_under_test", lambda: False), \
                 mock.patch.object(server, "MIGRATE_LOCK_WAIT", 0), \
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

    @_needs_fcntl
    def test_startup_migration_waits_for_a_legacy_pending_scan_to_finish(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        lock = _write(os.path.join(home.name, ".ai-tracker-pending.lock"), "")
        self._write_old("flags.json", "{}")
        held = open(lock)
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def release():
            time.sleep(2)
            fcntl.flock(held, fcntl.LOCK_UN)
            held.close()

        t = threading.Thread(target=release)
        t.start()
        self.addCleanup(t.join)
        with mock.patch.dict(os.environ, {"HOME": home.name}), \
             mock.patch.object(schedule, "_under_test", lambda: False), \
             mock.patch.object(server, "MIGRATE_LOCK_WAIT", 10), \
             contextlib.redirect_stderr(io.StringIO()) as err:
            server._auto_migrate_state()
        self.assertNotIn("deferred", err.getvalue())
        self.assertTrue(os.path.isfile(os.path.join(self.new, "flags.json")))

    def test_startup_migration_runs_when_fcntl_is_unavailable(self):
        # Windows: the old pending worker used msvcrt, so the lock file exists but `import
        # fcntl` raises. The migration must still run (M1).
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        _write(os.path.join(home.name, ".ai-tracker-pending.lock"), "")
        self._write_old("flags.json", "{}")
        with mock.patch.dict(os.environ, {"HOME": home.name}), \
             mock.patch.dict(sys.modules, {"fcntl": None}), \
             mock.patch.object(schedule, "_under_test", lambda: False), \
             contextlib.redirect_stderr(io.StringIO()) as err:
            server._auto_migrate_state()
        self.assertTrue(os.path.isfile(os.path.join(self.new, "flags.json")))
        self.assertNotIn("failed", err.getvalue())

    @_needs_fcntl
    def test_deferred_run_names_files_left_behind_when_bob_already_has_them(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        lock = _write(os.path.join(home.name, ".ai-tracker-pending.lock"), "")
        self._write_old("seen.json", '{"old": 1}')
        held = open(lock)
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with mock.patch.dict(os.environ, {"HOME": home.name}), \
                 mock.patch.object(schedule, "_under_test", lambda: False), \
                 mock.patch.object(server, "MIGRATE_LOCK_WAIT", 0), \
                 contextlib.redirect_stderr(io.StringIO()) as err:
                server._auto_migrate_state()
            self.assertIn("deferred", err.getvalue())
        finally:
            fcntl.flock(held, fcntl.LOCK_UN)
            held.close()
        _write(os.path.join(self.new, "seen.json"), '{"fresh": 1}')
        with mock.patch.dict(os.environ, {"HOME": home.name}), \
             mock.patch.object(schedule, "_under_test", lambda: False), \
             contextlib.redirect_stderr(io.StringIO()) as err:
            server._auto_migrate_state()
        out = err.getvalue()
        self.assertIn("already has", out)
        self.assertIn("seen.json", out)
        self.assertNotIn('{"old": 1}', out)          # names, never contents
        self.assertTrue(os.path.isfile(os.path.join(self.old, "seen.json")))
        with open(os.path.join(self.new, "seen.json")) as fh:
            self.assertEqual(fh.read(), '{"fresh": 1}')

    def test_index_cache_alone_does_not_keep_the_migration_pending(self):
        self._write_old("index.db", "cache")
        _write(os.path.join(self.new, "index.db"), "new")
        self.assertFalse(config.legacy_state_pending())

    @_needs_fcntl
    def test_startup_migration_skips_when_another_bob_holds_the_migrate_lock(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self._write_old("flags.json", "{}")
        with open(os.path.join(self.new, "migrate.lock"), "w") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                with mock.patch.dict(os.environ, {"HOME": home.name}), \
                     mock.patch.object(schedule, "_under_test", lambda: False), \
                     contextlib.redirect_stderr(io.StringIO()) as err:
                    server._auto_migrate_state()
            finally:
                fcntl.flock(held, fcntl.LOCK_UN)
        self.assertTrue(os.path.isfile(os.path.join(self.old, "flags.json")))
        self.assertFalse(os.path.exists(os.path.join(self.new, "flags.json")))
        self.assertNotIn("failed", err.getvalue())

    def test_startup_log_never_contains_the_key(self):
        secret = "sk-or-test-0123456789abcdef"
        self._write_old("config.json", json.dumps({"OPENROUTER_API_KEY": secret}))
        before = os.stat(self.real_mix).st_mtime_ns if os.path.exists(self.real_mix) else None
        wrapper = _write(os.path.join(self.tmp.name, "bin", "claude-mix"), "#!/bin/sh\n")
        with open(self.mix, "w") as fh:
            json.dump({"created": {wrapper: {"config_dir": self.tmp.name, "port": 4010,
                                             "template": 0, "at": 0}}}, fh)
        with mock.patch.object(schedule, "_under_test", lambda: False), \
             mock.patch.object(config, "CONFIG_FILE", os.path.join(self.new, "config.json")), \
             mock.patch("bob.models._upgrade_created", lambda: []), \
             contextlib.redirect_stderr(io.StringIO()) as err:
            server._auto_migrate_state()
        self.assertNotIn(secret, err.getvalue())
        self.assertIn("config.json", err.getvalue())
        after = os.stat(self.real_mix).st_mtime_ns if os.path.exists(self.real_mix) else None
        self.assertEqual(before, after)      # the real mix.json is never re-baked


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

    def test_service_start_reregisters_after_migration_and_before_bind(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old = os.path.join(tmp.name, "aitracker")
        new = os.path.join(tmp.name, "bob")
        os.makedirs(old)
        os.makedirs(new)
        _write(os.path.join(new, "__init__.py"), "")
        _write(os.path.join(old, "config.json"), "{}")
        order = []

        class Stop(Exception):
            pass

        def migrated(include_index=False):
            order.append("migrate")
            return []

        def reregister(port, host):
            order.append("reregister")
            return {"action": "skipped",
                    "reason": "no legacy com.aitracker.server for this checkout"}

        def bind(*a, **k):
            order.append("bind")
            raise Stop()

        with mock.patch.dict(os.environ, {"HOME": tmp.name}), \
             mock.patch.object(config, "_HERE", new), \
             mock.patch.object(config, "CONFIG_FILE", os.path.join(new, "config.json")), \
             mock.patch.object(config, "GATEWAY_SETTINGS_DIR",
                               os.path.join(new, "gateway-settings")), \
             mock.patch.object(config, "BIND_HOST", config.BIND_HOST), \
             mock.patch.object(config, "BIND_PORT", config.BIND_PORT), \
             mock.patch.object(config, "SERVICE", config.SERVICE), \
             mock.patch.object(schedule, "_under_test", lambda: False), \
             mock.patch.object(config, "migrate_state", migrated), \
             mock.patch.object(schedule, "reregister_legacy_service", reregister), \
             mock.patch.object(config, "apply_overrides", lambda o: None), \
             mock.patch.object(server, "secure_config_file", lambda: None), \
             mock.patch.object(server, "_page_response", lambda: None), \
             mock.patch.object(server.signal, "signal", lambda *a: None), \
             mock.patch.object(server, "bind", side_effect=bind), \
             mock.patch("bob.term_vt.adopt_inherited", lambda *a: None), \
             mock.patch("bob.models._upgrade_created", lambda: []):
            with self.assertRaises(Stop):
                server.run(port=8899, service=True)
        self.assertEqual(order, ["migrate", "reregister", "bind"])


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
        # The unbootstrapped Bob plist moved to a name launchd ignores, so exactly one
        # server plist remains and the automatic re-register does not retry.
        self.assertFalse(os.path.exists(schedule.svc_plist_path()))
        self.assertTrue(os.path.exists(schedule.svc_plist_path() + ".failed"))
        self.assertFalse(schedule.legacy_service_pending())
        with open(log) as fh:
            self.assertIn(self.legacy, fh.read())

    def test_failed_backup_rename_aborts_before_writing_the_bob_plist(self):
        real_replace = os.replace

        def flaky(src, dst):
            if src == self.legacy and dst == self.legacy + ".bob-bak":
                raise OSError("read-only volume")
            return real_replace(src, dst)

        with mock.patch.object(schedule, "_svc_refusal", lambda host: ""), \
             mock.patch.object(schedule.os, "replace", side_effect=flaky):
            # run= is stubbed so even a future reorder cannot reach launchctl.
            result = schedule.reregister_legacy_service(
                8790, "127.0.0.1", run=lambda *a, **k: None)
        self.assertEqual(result["action"], "failed", result)
        self.assertFalse(os.path.exists(schedule.svc_plist_path()))
        self.assertTrue(os.path.exists(self.legacy))
        self.assertFalse(os.path.exists(self.legacy + ".bob-bak"))

    def test_no_legacy_plist_prints_nothing(self):
        os.remove(self.legacy)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            server._auto_reregister_service(8790, "127.0.0.1")
        self.assertEqual(out.getvalue(), "")


class BundleBridgeTests(unittest.TestCase):
    """H1: the standalone bundle has no `bob.schedule`; the bridge must not import it."""

    def setUp(self):
        bundler = os.path.join(REPO, "scripts", "bundle.py")
        if not os.path.exists(bundler):
            self.skipTest("no bundler")
        runpy.run_path(bundler, run_name="__main__")
        self.dist = os.path.join(REPO, "dist", "bob.py")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "home")
        os.makedirs(self.home)

    def test_bundle_version_runs_from_a_temp_copy(self):
        script = os.path.join(self.tmp.name, "bob.py")
        shutil.copy(self.dist, script)
        env = _clean_env(HOME=self.home, USERPROFILE=self.home)
        r = subprocess.run([sys.executable, script, "--version"],
                           capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("state migration failed", r.stderr)

    def test_bundle_run_skips_migration_without_a_schedule_module(self):
        # A legacy dir makes legacy_state_pending() True in the bundle. The old
        # `from . import schedule` then raised ImportError, caught and printed as
        # "state migration failed" on every start.
        pkg = os.path.join(self.tmp.name, "bob")
        os.makedirs(pkg)
        script = os.path.join(pkg, "bob.py")
        shutil.copy(self.dist, script)
        _write(os.path.join(pkg, "__init__.py"), "")
        old = os.path.join(self.tmp.name, "aitracker")
        os.makedirs(old)
        _write(os.path.join(old, "flags.json"), "{}")
        driver = (
            "import contextlib, io, runpy, sys\n"
            "ns = runpy.run_path(%r, run_name='bob_bundle_bridge')\n"
            "class Stop(Exception):\n"
            "    pass\n"
            "def stop(*a, **k):\n"
            "    raise Stop()\n"
            # runpy.run_path returns a COPY of the module globals, so patching\n"
            # ns[...] would leave run() with the real bind and serve forever.
            "g = ns['run'].__globals__\n"
            "g['bind'] = stop\n"
            "g['secure_config_file'] = lambda: None\n"
            "g['_page_response'] = lambda: None\n"
            "g['signal'].signal = lambda *a: None\n"
            "err = io.StringIO()\n"
            "try:\n"
            "    with contextlib.redirect_stderr(err):\n"
            "        ns['run'](port=8899, service=False)\n"
            "except Stop:\n"
            "    pass\n"
            "sys.stderr.write(err.getvalue())\n" % script)
        env = _clean_env(HOME=self.home, USERPROFILE=self.home)
        r = subprocess.run([sys.executable, "-c", driver], cwd=self.tmp.name,
                           capture_output=True, text=True, timeout=60, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("state migration failed", r.stderr)


@unittest.skipUnless(os.name == "posix", "the rehearsal drives a POSIX server process")
class OldVersionRehearsalTests(unittest.TestCase):
    """Plan §4: a real pre-rename checkout Updates to this tree and starts as Bob."""

    OLD = "7ba524e"

    def setUp(self):
        env = _clean_env()
        r = subprocess.run(["git", "-C", REPO, "cat-file", "-e", self.OLD + "^{commit}"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
        if r.returncode != 0:
            self.skipTest("%s is not in this repository" % self.OLD)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.tree = os.path.join(self.tmp.name, "checkout")
        subprocess.run(["git", "clone", "-q", "--shared", REPO, self.tree], check=True, env=env)
        subprocess.run(["git", "-C", self.tree, "checkout", "-q", "-B", "rehearsal", self.OLD],
                       check=True, env=env)
        self.new_sha = subprocess.run(
            ["git", "-C", REPO, "rev-parse", "HEAD"], check=True,
            stdout=subprocess.PIPE, text=True, env=env).stdout.strip()
        self.home = os.path.join(self.tmp.name, "home")
        os.makedirs(self.home)
        self.bin = os.path.join(self.tmp.name, "bin")
        os.makedirs(self.bin)
        self.launchctl_log = os.path.join(self.tmp.name, "launchctl.log")
        stub = os.path.join(self.bin, "launchctl")
        _write(stub, "#!/bin/sh\necho \"$@\" >> \"%s\"\nexit 0\n" % self.launchctl_log)
        os.chmod(stub, 0o755)

    def _env(self, **extra):
        env = _clean_env(
            HOME=self.home, USERPROFILE=self.home,
            PATH=self.bin + os.pathsep + os.environ.get("PATH", ""),
            TRACKER_PENDING_INTERVAL="off", TRACKER_SCHEDULER_AUTOINSTALL="0",
            BOB_PENDING_INTERVAL="off", BOB_SCHEDULER_AUTOINSTALL="0",
            BOB_NO_BROWSER="1", TRACKER_NO_BROWSER="1", BOB_LOG_STAMP="0",
            BOB_RENAME_SWEEP_TMP_ROOT=self.tmp.name, TMPDIR=self.tmp.name)
        env.update(extra)
        return env

    def _old_state(self):
        old = os.path.join(self.tree, "aitracker")
        _write(os.path.join(old, "config.json"), json.dumps(OLD_CONFIG), 0o600)
        _write(os.path.join(old, "flags.json"), "{}", 0o600)
        _write(os.path.join(old, "flags.json.lock"), "", 0o600)
        _write(os.path.join(old, "gateway-settings", "claude-mix-abc.json"), "{}", 0o600)
        _write(os.path.join(old, "index.db"), "db", 0o600)
        _write(os.path.join(old, "__pycache__", "x.pyc"), "", 0o600)

    @staticmethod
    def _free_port():
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        return port

    def _wait_http(self, port, proc, timeout=60):
        deadline = time.time() + timeout
        url = "http://127.0.0.1:%d/" % port
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while time.time() < deadline:
            if proc.poll() is not None:
                self.fail("server exited early with %s" % proc.returncode)
            try:
                with opener.open(url, timeout=2) as r:
                    if r.status == 200:
                        return
            except Exception:
                time.sleep(0.5)
        self.fail("server did not answer on %s" % url)

    def test_old_checkout_preflights_ff_merges_and_starts_as_bob(self):
        self._old_state()
        old = os.path.join(self.tree, "aitracker")
        # The OLD update.py, from the old tree, smoke-tests this branch's commit.
        code = (
            "import sys; sys.path.insert(0, %r); "
            "from aitracker import update; "
            "ok, msg = update._preflight(%r); "
            "print(msg); sys.exit(0 if ok else 1)" % (self.tree, self.new_sha))
        r = subprocess.run([sys.executable, "-I", "-c", code], cwd=self.tree,
                           capture_output=True, text=True, timeout=180, env=self._env())
        self.assertEqual(r.returncode, 0, r.stderr)
        import bob
        self.assertEqual(r.stdout.strip().splitlines()[-1], bob.__version__)

        git_env = _clean_env()
        subprocess.run(["git", "-C", self.tree, "merge", "--ff-only", self.new_sha],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=git_env)
        r = subprocess.run(["git", "-C", self.tree, "status", "--porcelain",
                            "--untracked-files=no"],
                           check=True, stdout=subprocess.PIPE, text=True, env=git_env)
        self.assertEqual(r.stdout, "")       # the next Update's dirty check stays clean

        r = subprocess.run([sys.executable, "-m", "aitracker", "--version"], cwd=self.tree,
                           capture_output=True, text=True, timeout=60, env=self._env())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "bob " + bob.__version__)

        # First Bob start: the migration runs before the bind. Output goes to files, not
        # pipes: a chatty server must never block on a full pipe while we poll it.
        port = self._free_port()
        env = self._env(PORT=str(port), HOST="127.0.0.1")
        out_path = os.path.join(self.tmp.name, "server.out")
        err_path = os.path.join(self.tmp.name, "server.err")
        with open(out_path, "w") as out_fh, open(err_path, "w") as err_fh:
            proc = subprocess.Popen([sys.executable, "-m", "aitracker"], cwd=self.tree,
                                    env=env, stdout=out_fh, stderr=err_fh)
            try:
                self._wait_http(port, proc)
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=15)
        with open(err_path) as fh:
            err = fh.read()
        self.assertEqual(proc.returncode, 0, err)

        new = os.path.join(self.tree, "bob")
        self.assertFalse(os.path.exists(os.path.join(old, "config.json")))
        self.assertTrue(os.path.isfile(os.path.join(new, "config.json")))
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(new, "config.json")).st_mode), 0o600)
        self.assertTrue(os.path.isfile(os.path.join(new, "flags.json")))
        self.assertTrue(os.path.isfile(os.path.join(new, "index.db")))
        self.assertTrue(os.path.isdir(os.path.join(new, "gateway-settings")))
        self.assertTrue(os.path.islink(os.path.join(old, "gateway-settings")))
        self.assertTrue(os.path.exists(os.path.join(old, ".bob-migrated")))
        self.assertFalse(os.path.exists(self.launchctl_log), "no launchctl call")


if __name__ == "__main__":
    unittest.main()