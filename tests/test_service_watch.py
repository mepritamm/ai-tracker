"""A4 service watch: health checks, repairs, rate limits and the server loop.

Hermetic: HOME, the checkout root and config._HERE are temp dirs; launchctl is a
recorder. Nothing here touches the real ~/Library/LaunchAgents, ~/.claude or the
primary checkout.
"""
import os
import plistlib
import socket
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from bob import config, schedule, server


class Rec:
    """subprocess.run stand-in: records argv, never spawns."""

    def __init__(self, rcs=None, stdout=""):
        self.calls, self.rcs, self.stdout = [], rcs or {}, stdout

    def __call__(self, argv, **kw):
        self.calls.append(argv)
        return SimpleNamespace(returncode=self.rcs.get(argv[1], 0), stdout=self.stdout, stderr="")


class WatchBase(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.TemporaryDirectory()
        self.root = tempfile.TemporaryDirectory()
        self.state = tempfile.TemporaryDirectory()
        self.addCleanup(self.home.cleanup)
        self.addCleanup(self.root.cleanup)
        self.addCleanup(self.state.cleanup)
        for p in (
            mock.patch.dict(os.environ, {"HOME": self.home.name, "BOB_SERVICE_WATCH": "1"}),
            mock.patch.object(schedule, "_root", lambda: self.root.name),
            mock.patch.object(schedule, "_under_test", lambda: False),
            mock.patch.object(schedule, "_svc_refusal", lambda host: ""),
            mock.patch.object(schedule, "svc_baked", lambda: (8790, "127.0.0.1")),
            mock.patch.object(config, "BIND_HOST", "127.0.0.1"),
            mock.patch.object(config, "SERVICE", False),
            mock.patch.object(config, "_HERE", self.state.name),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.la = os.path.join(self.home.name, "Library", "LaunchAgents")
        os.makedirs(self.la, exist_ok=True)
        # A watch call reports into health; keep that module's global from leaking
        # into the health tests (which assert every row is ok in a healthy setup).
        try:
            from bob import health
        except ImportError:
            health = None
        if health is not None:
            health._SERVICE_WATCH = None
            self.addCleanup(setattr, health, "_SERVICE_WATCH", None)

    def write_pending(self, mutate=None):
        data = plistlib.loads(schedule.launchd_plist())
        if mutate:
            mutate(data)
        path = schedule.plist_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            plistlib.dump(data, f)
        return path

    def write_server(self, mutate=None):
        data = plistlib.loads(schedule.service_plist(8790, "127.0.0.1"))
        if mutate:
            mutate(data)
        path = schedule.svc_plist_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            plistlib.dump(data, f)
        return path

    def healthy_run(self, **kw):
        return Rec(stdout="\tstate = running\n\tlast exit code = 0\n", **kw)


class WatchTest(WatchBase):
    def test_healthy_jobs_no_install(self):
        self.write_pending()
        self.write_server()
        with mock.patch.object(schedule, "sched_install") as si, \
             mock.patch.object(schedule, "svc_install") as vi:
            st = schedule.watch_once(run=self.healthy_run(), now=1000)
        self.assertEqual(st[schedule.LABEL]["state"], "ok")
        self.assertEqual(st[schedule.SVC_LABEL]["state"], "ok")
        si.assert_not_called()
        vi.assert_not_called()

    def test_pending_drift_reinstalls_once(self):
        self.write_pending(lambda d: d.update(
            ProgramArguments=[os.path.join(self.root.name, "no-python")]))
        self.write_server()
        with mock.patch.object(schedule, "sched_install", return_value=0) as si, \
             mock.patch.object(schedule, "svc_install"):
            st = schedule.watch_once(run=self.healthy_run(), now=1000)
        self.assertEqual(si.call_count, 1)
        self.assertEqual(st[schedule.LABEL]["state"], "repaired")

    def test_server_drift_in_service_only_refreshes_plist(self):
        self.write_pending()
        self.write_server(lambda d: d.update(
            WorkingDirectory=os.path.join(self.root.name, "missing")))
        run = self.healthy_run()
        with mock.patch.object(config, "SERVICE", True), \
             mock.patch.dict(os.environ, {"XPC_SERVICE_NAME": "com.bob.server"}), \
             mock.patch.object(schedule, "sched_install", return_value=0), \
             mock.patch.object(schedule, "svc_install", return_value=3) as vi, \
             mock.patch.object(schedule, "svc_spawn_deferred") as spawn:
            st = schedule.watch_once(run=run, now=1000)
        vi.assert_called_once_with(8790, "127.0.0.1")
        spawn.assert_not_called()
        self.assertEqual(st[schedule.SVC_LABEL]["state"],
                         "plist refreshed; takes effect at next restart")
        self.assertFalse(any("bootout" in call for call in run.calls))

    def test_symlinked_working_directory_is_drift_for_server(self):
        old = os.path.join(self.home.name, "old-checkout")
        os.symlink(self.root.name, old)
        self.write_pending()
        self.write_server(lambda d: d.update(WorkingDirectory=old))
        with mock.patch.object(config, "SERVICE", True), \
             mock.patch.dict(os.environ, {"XPC_SERVICE_NAME": "com.bob.server"}), \
             mock.patch.object(schedule, "sched_install", return_value=0), \
             mock.patch.object(schedule, "svc_install", return_value=3) as vi, \
             mock.patch.object(schedule, "svc_spawn_deferred"):
            st = schedule.watch_once(run=self.healthy_run(), now=1000)
        vi.assert_called_once_with(8790, "127.0.0.1")
        self.assertIn("plist refreshed", st[schedule.SVC_LABEL]["state"])

    def test_symlinked_working_directory_is_drift_for_pending(self):
        old = os.path.join(self.home.name, "old-checkout")
        os.symlink(self.root.name, old)
        self.write_pending(lambda d: d.update(WorkingDirectory=old))
        self.write_server()
        with mock.patch.object(schedule, "sched_install", return_value=0) as si, \
             mock.patch.object(schedule, "svc_install"):
            st = schedule.watch_once(run=self.healthy_run(), now=1000)
        si.assert_called_once()
        self.assertEqual(st[schedule.LABEL]["state"], "repaired")

    def test_server_not_loaded_port_free_installs(self):
        self.write_pending()
        self.write_server()
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        with mock.patch.object(schedule, "svc_baked", lambda: (port, "127.0.0.1")), \
             mock.patch.object(schedule, "sched_install", return_value=0), \
             mock.patch.object(schedule, "svc_install", return_value=0) as vi:
            st = schedule.watch_once(run=Rec(rcs={"print": 113}), now=1000)
        vi.assert_called_once_with(port, "127.0.0.1")
        self.assertEqual(st[schedule.SVC_LABEL]["state"], "repaired")

    def test_server_not_loaded_port_busy_reports_only(self):
        self.write_pending()
        self.write_server()
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        port = listener.getsockname()[1]
        with mock.patch.object(schedule, "svc_baked", lambda: (port, "127.0.0.1")), \
             mock.patch.object(schedule, "sched_install", return_value=0), \
             mock.patch.object(schedule, "svc_install", return_value=0) as vi:
            st = schedule.watch_once(run=Rec(rcs={"print": 113}), now=1000)
        vi.assert_not_called()
        self.assertEqual(st[schedule.SVC_LABEL]["state"], "port busy")

    def test_bridge_files_block_actions_and_failed_survives(self):
        self.write_pending()
        self.write_server()
        failed = schedule.svc_plist_path() + ".failed"
        with open(failed, "wb") as f:
            f.write(b"x")
        with mock.patch.object(schedule, "sched_install") as si, \
             mock.patch.object(schedule, "svc_install") as vi:
            st = schedule.watch_once(run=self.healthy_run(), now=1000)
        self.assertEqual(st[schedule.LABEL]["state"], "bridge pending")
        self.assertEqual(st[schedule.SVC_LABEL]["state"], "bridge pending")
        si.assert_not_called()
        vi.assert_not_called()
        self.assertTrue(os.path.exists(failed))

    def test_legacy_and_backup_plists_also_block_actions(self):
        for name in ("com.aitracker.server.plist", "com.bob.server.plist.bob-bak"):
            with self.subTest(name=name):
                self.write_pending()
                self.write_server()
                with open(os.path.join(self.la, name), "wb") as f:
                    f.write(b"x")
                with mock.patch.object(schedule, "sched_install") as si, \
                     mock.patch.object(schedule, "svc_install") as vi:
                    st = schedule.watch_once(run=self.healthy_run(), now=1000)
                self.assertEqual(st[schedule.SVC_LABEL]["state"], "bridge pending")
                si.assert_not_called()
                vi.assert_not_called()
                os.remove(os.path.join(self.la, name))

    def test_rate_limit_fourth_repair_paused_then_healthy_resets(self):
        self.write_pending(lambda d: d.update(
            ProgramArguments=[os.path.join(self.root.name, "no-python")]))
        with mock.patch.object(schedule, "sched_install", return_value=0) as si, \
             mock.patch.object(schedule, "svc_install"):
            states = [schedule.watch_once(run=self.healthy_run(), now=t)[schedule.LABEL]["state"]
                      for t in (0, 3601, 7202, 10803)]
            self.assertEqual(states, ["repaired", "repaired", "repaired", "repair paused"])
            self.assertEqual(si.call_count, 3)
            self.write_pending()
            self.assertEqual(schedule.watch_once(run=self.healthy_run(), now=10804)[schedule.LABEL]["state"], "ok")
            self.write_pending(lambda d: d.update(
            ProgramArguments=[os.path.join(self.root.name, "no-python")]))
            self.assertEqual(schedule.watch_once(run=self.healthy_run(), now=10805)[schedule.LABEL]["state"],
                             "repaired")
            self.assertEqual(si.call_count, 4)

    def test_no_server_plist_never_installs(self):
        self.write_pending()
        with mock.patch.object(schedule, "svc_install") as vi:
            st = schedule.watch_once(run=self.healthy_run(), now=1000)
        vi.assert_not_called()
        self.assertEqual(st[schedule.SVC_LABEL]["state"], "not installed")

    def test_optout_never_installs_pending(self):
        with open(schedule._optout_path(), "w") as f:
            f.write("uninstalled\n")
        with mock.patch.object(schedule, "sched_install") as si, \
             mock.patch.object(schedule, "svc_install"):
            st = schedule.watch_once(run=self.healthy_run(), now=1000)
        si.assert_not_called()
        self.assertEqual(st[schedule.LABEL]["state"], "opted out")

    def test_crash_loop_reports_only_after_two_nonzero_checks(self):
        self.write_pending()
        self.write_server()
        # The first check only establishes the runs baseline (its exit code may
        # belong to an older instance). A crash counts when runs GREW with a
        # non-zero exit; two such checks in a row are a crash loop.
        runs = [Rec(stdout="\tstate = running\n\truns = %d\n\tlast exit code = 7\n" % n)
                for n in (3, 4, 5)]
        with mock.patch.object(schedule, "sched_install", return_value=0), \
             mock.patch.object(schedule, "svc_install") as vi:
            states = [schedule.watch_once(run=r, now=1000 + i)[schedule.SVC_LABEL]["state"]
                      for i, r in enumerate(runs)]
        self.assertEqual(states, ["ok", "ok", "crash-loop"])
        vi.assert_not_called()

    def test_stale_exit_code_on_a_running_job_is_not_a_crash_loop(self):
        self.write_pending()
        self.write_server()
        run = Rec(stdout="\tstate = running\n\truns = 3\n\tlast exit code = 137\n")
        with mock.patch.object(schedule, "sched_install", return_value=0), \
             mock.patch.object(schedule, "svc_install") as vi:
            first = schedule.watch_once(run=run, now=1000)
            second = schedule.watch_once(run=run, now=1001)
        self.assertEqual(first[schedule.SVC_LABEL]["state"], "ok")
        self.assertEqual(second[schedule.SVC_LABEL]["state"], "ok")
        vi.assert_not_called()

    def test_runs_growth_with_a_nonzero_exit_is_a_crash_loop(self):
        self.write_pending()
        self.write_server()
        runs = []
        for n in (3, 4, 5):
            runs.append(Rec(stdout="\tstate = running\n\truns = %d\n"
                                   "\tlast exit code = 1\n" % n))
        with mock.patch.object(schedule, "sched_install", return_value=0), \
             mock.patch.object(schedule, "svc_install"):
            states = [schedule.watch_once(run=r, now=1000 + i)[schedule.SVC_LABEL]["state"]
                      for i, r in enumerate(runs)]
        self.assertEqual(states, ["ok", "ok", "crash-loop"])

    def test_server_other_existing_root_is_report_only(self):
        other = tempfile.TemporaryDirectory()
        self.addCleanup(other.cleanup)
        self.write_pending()
        self.write_server(lambda d: d.update(
            WorkingDirectory=other.name,
            ProgramArguments=[sys.executable, "-m", "bob", "--service"]))
        run = Rec(stdout="\tstate = running\n\truns = 1\n\tlast exit code = 0\n")
        with mock.patch.object(schedule, "sched_install", return_value=0) as si, \
             mock.patch.object(schedule, "svc_install", return_value=0) as vi:
            st = schedule.watch_once(run=run, now=1000)
        si.assert_not_called()
        vi.assert_not_called()
        self.assertFalse(st[schedule.SVC_LABEL]["ok"])
        self.assertEqual(st[schedule.SVC_LABEL]["state"], "other install")
        self.assertFalse(any("bootout" in call or "bootstrap" in call
                             for call in run.calls))

    def test_server_other_existing_interpreter_is_report_only(self):
        self.write_pending()
        self.write_server(lambda d: d.update(
            ProgramArguments=["/bin/sh", "-m", "bob", "--service"]))
        run = Rec(stdout="\tstate = running\n\truns = 1\n\tlast exit code = 0\n")
        with mock.patch.object(schedule, "sched_install", return_value=0), \
             mock.patch.object(schedule, "svc_install", return_value=0) as vi:
            st = schedule.watch_once(run=run, now=1000)
        vi.assert_not_called()
        self.assertFalse(st[schedule.SVC_LABEL]["ok"])
        self.assertEqual(st[schedule.SVC_LABEL]["state"], "drift")

    def test_deleted_interpreter_for_this_root_is_repaired(self):
        self.write_pending()
        gone = os.path.join(self.root.name, "gone-python")
        self.write_server(lambda d: d.update(
            ProgramArguments=[gone, "-m", "bob", "--service"]))
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        with mock.patch.object(schedule, "svc_baked", lambda: (port, "127.0.0.1")), \
             mock.patch.object(schedule, "sched_install", return_value=0), \
             mock.patch.object(schedule, "svc_install", return_value=0) as vi:
            st = schedule.watch_once(run=Rec(rcs={"print": 113}), now=1000)
        vi.assert_called_once_with(port, "127.0.0.1")
        self.assertEqual(st[schedule.SVC_LABEL]["state"], "repaired")

    def test_repair_record_write_failure_pauses(self):
        self.write_pending(lambda d: d.update(
            ProgramArguments=[os.path.join(self.root.name, "gone-python")]))
        self.write_server()
        with mock.patch("bob.store._update_json",
                               side_effect=OSError("read-only")), \
             mock.patch.object(schedule, "sched_install", return_value=0) as si, \
             mock.patch.object(schedule, "svc_install", return_value=0) as vi:
            first = schedule.watch_once(run=self.healthy_run(), now=1000)
            second = schedule.watch_once(run=self.healthy_run(), now=1001)
        si.assert_not_called()
        vi.assert_not_called()
        self.assertEqual(first[schedule.LABEL]["state"], "repair paused")
        self.assertEqual(second[schedule.LABEL]["state"], "repair paused")


class AutoinstallThreadTest(WatchBase):
    def test_autoinstall_runs_first_then_watch(self):
        # The watch has its own thread now; autoinstall only installs.
        order = []
        with mock.patch.object(server, "autoinstall_once",
                               side_effect=lambda: order.append("auto") or {"action": "skipped"}), \
             mock.patch.object(schedule, "watch_once") as watch:
            server._autoinstall_thread(reregistered=True)
        self.assertEqual(order, ["auto"])
        watch.assert_not_called()

    def test_autoinstall_signals_done_after_autoinstall_once(self):
        done = threading.Event()
        with mock.patch.object(server, "autoinstall_once",
                               return_value={"action": "skipped"}):
            server._autoinstall_thread(reregistered=False, done=done)
        self.assertTrue(done.is_set())

    def test_kill_switch_skips_watch_loop(self):
        with mock.patch.dict(os.environ, {"BOB_SERVICE_WATCH": "0"}), \
             mock.patch.object(schedule, "watch_once") as watch, \
             mock.patch.object(server.time, "sleep") as sleep, \
             mock.patch.object(server, "_note_watch") as note:
            server._service_watch_thread()
        watch.assert_not_called()
        sleep.assert_not_called()
        note.assert_called_once()
        self.assertEqual(note.call_args[0][0], "off")


class MigrationMovedIndexTest(WatchBase):
    def test_flag_set_only_when_index_moved(self):
        with mock.patch.object(config, "legacy_state_pending", return_value=True), \
             mock.patch.object(schedule, "_under_test", return_value=False), \
             mock.patch.object(server, "_run_state_migration",
                               return_value=[("index.db", "moved")]):
            self.assertEqual(server._auto_migrate_state(), "migrated")
        self.assertTrue(server._MIGRATION_MOVED_INDEX)
        with mock.patch.object(config, "legacy_state_pending", return_value=True), \
             mock.patch.object(schedule, "_under_test", return_value=False), \
             mock.patch.object(server, "_run_state_migration",
                               return_value=[("flags.json", "moved")]):
            self.assertEqual(server._auto_migrate_state(), "migrated")
        self.assertFalse(server._MIGRATION_MOVED_INDEX)


if __name__ == "__main__":
    unittest.main()