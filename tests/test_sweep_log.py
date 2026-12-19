"""Server log observability: timestamped log lines and one rate-limited line per background sweep."""
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from aitracker import cli, config, notify, registry, tindex, usage_acc, util
from aitracker.providers.claude import ClaudeProvider
from tests.test_agent_cache import _asst


class _Stop(Exception):
    """Ends a worker loop after one iteration."""


class _Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


class StampTests(unittest.TestCase):
    def test_log_stamp_format(self):
        t = 1766239385.0
        stamp = util.log_stamp(t)
        self.assertRegex(stamp, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d $")
        self.assertEqual(time.strftime("%Y-%m-%dT%H:%M:%S ", time.localtime(t)), stamp)

    def test_stamped_prefixes_each_line_once(self):
        inner = io.StringIO()
        with mock.patch.object(util, "log_stamp", return_value="T "):
            s = util._Stamped(inner)
            for chunk in ("a\nb", "c\n", "\n", "d"):
                s.write(chunk)
            self.assertEqual("T a\nT bc\n\n", inner.getvalue())   # "d" waits for its newline or a flush
            s.flush()
        self.assertEqual("T a\nT bc\n\nT d", inner.getvalue())

    def test_stamped_print_gives_one_stamp_per_line(self):
        inner = io.StringIO()
        with mock.patch.object(util, "log_stamp", return_value="T "):
            print("hello", file=util._Stamped(inner))
        self.assertEqual("T hello\n", inner.getvalue())

    def test_stamped_does_not_split_on_carriage_return(self):
        inner = io.StringIO()
        with mock.patch.object(util, "log_stamp", return_value="T "):
            util._Stamped(inner).write("x\ry\n")
        self.assertEqual("T x\ry\n", inner.getvalue())

    def test_stamped_delegates_attributes(self):
        class Inner(io.StringIO):
            encoding = "test-enc"
            def fileno(self): return 7
            def isatty(self): return True
        s = util._Stamped(Inner())
        self.assertEqual(7, s.fileno())
        self.assertEqual("test-enc", s.encoding)
        self.assertTrue(s.isatty())

    def test_stamp_streams_idempotent_and_off_switch(self):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            with mock.patch.dict(os.environ, {"TRACKER_LOG_STAMP": "0"}):
                self.assertFalse(util.stamp_streams())
                self.assertIs(out, sys.stdout)
                self.assertIs(err, sys.stderr)
            with mock.patch.dict(os.environ, {"TRACKER_LOG_STAMP": "1"}):
                self.assertTrue(util.stamp_streams())
                self.assertIsInstance(sys.stdout, util._Stamped)
                self.assertIsInstance(sys.stderr, util._Stamped)
                self.assertTrue(util.stamp_streams())
                self.assertIs(out, sys.stdout._s)
                self.assertIs(err, sys.stderr._s)

    def test_cli_main_stamps_before_run(self):
        seen = []
        def fake_run(**kw):
            seen.append((isinstance(sys.stdout, util._Stamped), isinstance(sys.stderr, util._Stamped)))
        with mock.patch.object(sys, "stdout", io.StringIO()), mock.patch.object(sys, "stderr", io.StringIO()), \
                mock.patch.object(sys, "argv", ["aitracker"]), \
                mock.patch.object(cli, "run", side_effect=fake_run), \
                mock.patch.dict(os.environ, {"TRACKER_LOG_STAMP": "1"}):
            cli.main()
        self.assertEqual([(True, True)], seen)

    def test_stamped_threads_never_merge_lines(self):
        # print() writes the text and the "\n" separately; another thread must not slip a line between them.
        inner = io.StringIO()
        old = sys.getswitchinterval()
        try:
            sys.setswitchinterval(1e-6)
            with mock.patch.object(util, "log_stamp", return_value="T "):
                w = util._Stamped(inner)
                def run(i):
                    for k in range(500):
                        print("t%d l%d" % (i, k), file=w)
                threads = [threading.Thread(target=run, args=(i,)) for i in range(8)]
                for t in threads:
                    t.start()
                for t in threads:
                    t.join()
        finally:
            sys.setswitchinterval(old)
        lines = inner.getvalue().split("\n")
        self.assertEqual("", lines.pop())
        bad = [ln for ln in lines if not re.fullmatch(r"T t\d+ l\d+", ln)]
        self.assertEqual([], bad[:5])
        self.assertEqual(4000, len(lines))

    def test_stamped_flush_emits_partial_then_continues(self):
        inner = io.StringIO()
        with mock.patch.object(util, "log_stamp", return_value="T "):
            s = util._Stamped(inner)
            s.write("prompt> ")
            self.assertEqual("", inner.getvalue())
            s.flush()
            self.assertEqual("T prompt> ", inner.getvalue())
            s.write("answer\nnext\n")
        self.assertEqual("T prompt> answer\nT next\n", inner.getvalue())

    def test_stamped_stream_still_handed_to_subprocess(self):
        # Code that passes sys.stdout/sys.stderr to a child needs fileno/isatty/encoding to pass through.
        with tempfile.TemporaryFile("w+") as f:
            s = util._Stamped(f)
            self.assertEqual(f.fileno(), s.fileno())
            self.assertEqual(f.isatty(), s.isatty())
            self.assertEqual(f.encoding, s.encoding)
            subprocess.run([sys.executable, "-c", "print('child')"], stdout=s, check=True)
            f.seek(0)
            self.assertEqual("child\n", f.read())

    def test_test_suite_forces_stamps_off(self):
        # A developer who exports TRACKER_LOG_STAMP=1 must not get stamped test output.
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = dict(os.environ, TRACKER_LOG_STAMP="1")
        out = subprocess.run([sys.executable, "-c", "import os, tests; print(os.environ['TRACKER_LOG_STAMP'])"],
                             cwd=root, env=env, capture_output=True, text=True, check=True).stdout
        self.assertEqual("0", out.strip())


def _lines(log, notes):
    """Feed (t, stop, kwargs) notes through `log`; return the emitted lines with their times."""
    out = []
    with contextlib.redirect_stderr(io.StringIO()):
        for t, stop, kw in notes:
            log.clock.t = t
            line = log.note(stop, 5, **kw)
            if line:
                out.append((t, line))
    return out


class SweepLogTests(unittest.TestCase):
    def setUp(self):
        self.clock = _Clock(0.0)

    def test_sweep_line_exact_format(self):
        log = util.SweepLog("usage", clock=self.clock)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            line = log.note("budget", 2004.4, nbytes=100, pct=14, docs=812)
        want = "ai-tracker: sweep worker=usage stop=budget pct=14 docs=812 sweeps=1 busy=0 bytes=100 ms=2004 max_ms=2004"
        self.assertEqual(want, line)
        self.assertEqual(want + "\n", err.getvalue())

    def test_idle_worker_is_quiet(self):
        log = util.SweepLog("index", clock=self.clock)
        got = _lines(log, [(30.0 * i, "done", {}) for i in range(241)])
        self.assertEqual([0.0], [t for t, _ in got])

    def test_building_emits_every_ten_minutes_with_aggregates(self):
        log = util.SweepLog("usage", clock=self.clock)
        got = _lines(log, [(30.0 * i, "budget", {"nbytes": 10}) for i in range(51)])
        self.assertEqual([0.0, 600.0, 1200.0], [t for t, _ in got])
        second = got[1][1]
        self.assertIn(" sweeps=20 ", second)
        self.assertIn(" bytes=200 ", second)

    def test_class_change_emits_after_gap(self):
        log = util.SweepLog("usage", clock=self.clock)
        got = _lines(log, [(0.0, "budget", {}), (30.0, "done", {}), (60.0, "done", {}),
                           (90.0, "lock-busy", {}), (120.0, "budget", {}), (150.0, "budget", {}),
                           (180.0, "lock-busy", {})])
        self.assertEqual([0.0, 60.0, 120.0], [t for t, _ in got])
        self.assertIn(" stop=done ", got[1][1])
        self.assertIn(" sweeps=2 busy=0 ", got[1][1])    # done@30 was aggregated, not lost
        self.assertIn(" sweeps=2 busy=1 ", got[2][1])    # budget and lock-busy are one class

    def test_busy_counted_not_flapping(self):
        log = util.SweepLog("usage", clock=self.clock)
        got = _lines(log, [(30.0 * i, "lock-busy" if i % 2 else "budget", {}) for i in range(21)])
        self.assertEqual([0.0, 600.0], [t for t, _ in got])
        self.assertIn(" sweeps=20 busy=10 ", got[1][1])

    def test_idle_with_progress_still_reports(self):
        log = util.SweepLog("index", clock=self.clock)
        got = _lines(log, [(30.0 * i, "done", {"progressed": i == 5}) for i in range(41)])
        self.assertEqual([0.0, 600.0], [t for t, _ in got])

    def test_error_class_and_reason_sanitised(self):
        self.assertEqual("error:no-file-locking-on-this-platform",
                         util.sweep_stop("unavailable", "no file locking on this platform"))
        self.assertEqual("error:unavailable", util.sweep_stop("unavailable", ""))
        log = util.SweepLog("index", clock=self.clock)
        got = _lines(log, [(0.0, "error:OSError", {}), (90.0, "error:OSError", {}),
                           (180.0, "error:ValueError", {})])
        self.assertEqual([0.0, 180.0], [t for t, _ in got])

    def test_force_bypasses_window(self):
        log = util.SweepLog("notify", clock=self.clock)
        got = _lines(log, [(0.0, "done", {}), (10.0, "done", {"force": True, "runs": 1})])
        self.assertEqual([0.0, 10.0], [t for t, _ in got])
        self.assertIn(" runs=1 ", got[1][1])

    def test_after_uses_bytes_indexed_delta(self):
        log = util.SweepLog("index", clock=self.clock)
        seen = []
        log.note = lambda stop, ms, **kw: seen.append((stop, kw["nbytes"], kw["progressed"]))
        for n in (100, 250, 50, 50):
            log.after({"state": "building", "bytes_indexed": n, "docs": 3, "built_pct": 40}, 0.0)
        self.assertEqual([("budget", 0, False), ("budget", 150, True), ("budget", 0, False),
                          ("budget", 0, False)], seen)

    def test_sweep_stop_table(self):
        self.assertEqual(["budget", "done", "done", "lock-busy", "off"],
                         [util.sweep_stop(s) for s in ("building", "ready", "idle", "busy", "off")])

    def test_stale_index_is_work_not_error(self):
        # 'stale' (was ready, new data still to index) is unfinished work, like 'building'.
        self.assertEqual("budget", util.sweep_stop("stale"))


class WorkerWiringTests(unittest.TestCase):
    def _capture_target(self, module, start):
        targets = []
        class FakeThread:
            def __init__(self, target, **kw): targets.append(target)
            def start(self): pass
        with mock.patch.object(module.threading, "Thread", FakeThread):
            self.assertTrue(start())
        return targets[0]

    def test_index_loop_logs(self):
        status = {"state": "building", "docs": 7, "bytes_indexed": 0, "built_pct": 30, "reason": ""}
        err = io.StringIO()
        with mock.patch.object(tindex, "_STARTED", False), \
                mock.patch.object(tindex, "available", return_value=(True, "")), \
                mock.patch.object(tindex, "_SWEEP_LOG", util.SweepLog("index")), \
                mock.patch.object(tindex, "sweep"), \
                mock.patch.object(tindex, "status", return_value=status), \
                mock.patch.object(tindex.time, "sleep", side_effect=_Stop):
            target = self._capture_target(tindex, tindex._real_start)
            with contextlib.redirect_stderr(err), self.assertRaises(_Stop):
                target()
        self.assertIn("ai-tracker: sweep worker=index stop=budget pct=30 docs=7 ", err.getvalue())

    def test_usage_loop_logs(self):
        def fake_sweep():
            usage_acc._LAST_BYTES = 4096
            usage_acc._STATE.update(state="building", docs=3, built_pct=12, reason="")
        err = io.StringIO()
        with mock.patch.object(usage_acc, "_STARTED", False), \
                mock.patch.object(usage_acc, "_STATE", dict(usage_acc._STATE)), \
                mock.patch.object(usage_acc, "_LAST_BYTES", 0), \
                mock.patch.object(usage_acc, "_SWEEP_LOG", util.SweepLog("usage")), \
                mock.patch.object(usage_acc, "sweep", side_effect=fake_sweep), \
                mock.patch.object(usage_acc.time, "sleep", side_effect=_Stop):
            target = self._capture_target(usage_acc, usage_acc._real_start)
            with contextlib.redirect_stderr(err), self.assertRaises(_Stop):
                target()
        self.assertIn("ai-tracker: sweep worker=usage stop=budget pct=12 docs=3 sweeps=1 busy=0 bytes=4096 ",
                      err.getvalue())

    @unittest.skipUnless(usage_acc.sqlite3 is not None, "SQLite unavailable")
    def test_usage_sweep_records_bytes_consumed(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = os.path.join(tmp, "projects", "one")
            os.makedirs(project)
            with open(os.path.join(project, "session.jsonl"), "w") as f:
                for i in range(20):
                    f.write(json.dumps(_asst("2026-07-13T12:00:%02dZ" % i, [], "m%d" % i,
                                             {"input_tokens": 10, "output_tokens": 1})) + "\n")
            budget = 1 << 20
            with mock.patch.object(config, "INDEX_DB", os.path.join(tmp, "index.db")), \
                    mock.patch.object(config, "PROJECTS", os.path.dirname(project)), \
                    mock.patch.object(registry, "PROVIDERS", [ClaudeProvider()]), \
                    mock.patch.object(usage_acc, "_STATE", dict(usage_acc._STATE)), \
                    mock.patch.object(usage_acc, "_NEXT", 0), \
                    mock.patch.object(usage_acc, "_LAST_BYTES", -1):
                usage_acc.sweep(budget_bytes=budget)
                consumed = usage_acc._LAST_BYTES
        self.assertGreater(consumed, 0)
        self.assertLessEqual(consumed, budget)

    def test_notify_loop_logs_off_and_errors(self):
        for cmd, tick, want in ((None, None, "worker=notify stop=off runs=0 "),
                                (["/bin/echo"], ValueError("boom"), "worker=notify stop=error:ValueError runs=0 ")):
            err = io.StringIO()
            patches = [mock.patch.object(config, "NOTIFY_CMD", cmd),
                       mock.patch.object(notify, "_SWEEP_LOG", util.SweepLog("notify")),
                       mock.patch.object(notify._TEST, "wait", side_effect=_Stop)]
            if tick is not None:
                patches.append(mock.patch.object(notify, "tick", side_effect=tick))
            with contextlib.ExitStack() as stack:
                for p in patches:
                    stack.enter_context(p)
                with contextlib.redirect_stderr(err), self.assertRaises(_Stop):
                    notify._loop()
            self.assertIn(want, err.getvalue())
            self.assertNotIn("boom", err.getvalue())


if __name__ == "__main__":
    unittest.main()
