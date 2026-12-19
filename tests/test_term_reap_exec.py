"""Children the server leaves across an in-place exec (the in-app Update) are reaped, never zombies.

The exec keeps the PID, so every child of the old image is still a child of the new one; the new image
has no Pty/Job for them. term_vt's orphan reaper waits on them by NAME (never waitpid(-1)), and signals
nothing. The one real exec happens in a throw-away child interpreter, never in the test runner."""
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

from aitracker import config, server, term_vt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

HARNESS = textwrap.dedent("""
    import os, subprocess, sys, time
    from aitracker import term_vt, update
    if os.environ.get("REAP_PHASE") != "B":
        # a pane whose reader is mid-wait at exec (its master closes at exec: SIGHUP)
        term_vt.spawn(os.getcwd(), ["sh", "-c", "sleep 3"], 80, 24)
        # a child still running at exec, exiting afterwards (the slow-exiting shell)
        os.posix_spawn("/bin/sleep", ["sleep", "2"], os.environ)
        time.sleep(1.2)                 # both start >= 1 s before phase B's t0
        os.environ["REAP_PHASE"] = "B"
        update._cloexec_all()
        os.execv(sys.executable, [sys.executable, __file__])
    t0 = time.time()
    term_vt.adopt_inherited(t0)         # the real one: this interpreter never imports tests/__init__
    time.sleep(3)
    out = subprocess.run(["ps", "-A", "-o", "ppid=,stat="], capture_output=True, text=True).stdout
    me = str(os.getpid())
    print(sum(1 for ln in out.splitlines() if ln.split()[:1] == [me] and ln.split()[1].startswith("Z")))
""")


def _reaped(pid):
    """Gone from the process table (not even a zombie), WITHOUT reaping it ourselves: a check that called
    waitpid would do the reaper's job and pass on its own."""
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout
    return not out.strip()


def _cleanup(pid):
    """Never leave a zombie in the runner, whatever the outcome."""
    try:
        os.waitpid(pid, 0)
    except ChildProcessError:
        pass


def _wait_for(cond, secs):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


def _no_signals():
    """Patch every signalling call term_vt could make: the reaper must send none."""
    return [mock.patch.object(term_vt.os, "kill", side_effect=AssertionError("reaper signalled")),
            mock.patch.object(term_vt.os, "killpg", side_effect=AssertionError("reaper signalled"))]


class ReapAcrossExec(unittest.TestCase):

    def test_children_survive_an_in_place_exec_are_reaped(self):
        """F1: a pane child and a still-running child at an in-place exec are reaped by the new image."""
        d = tempfile.mkdtemp(prefix="ait-reap-")
        self.addCleanup(lambda: __import__("shutil").rmtree(d, True))
        harness = os.path.join(d, "harness.py")
        with open(harness, "w") as fh:
            fh.write(HARNESS)
        env = dict(os.environ, PYTHONPATH=ROOT)
        env.pop("REAP_PHASE", None)
        r = subprocess.run([sys.executable, harness], capture_output=True, text=True, timeout=30, cwd=d, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip().splitlines()[-1], "0",
                         "zombies left after an in-place exec:\n" + r.stdout + r.stderr)

    def test_adopt_inherited_skips_children_born_after_t0(self):
        """Anti-steal guard: a child born in this image is never adopted, so its owner keeps its status."""
        pid = os.posix_spawn("/bin/sleep", ["sleep", "0.2"], os.environ)
        # the real ps listing; a t0 no child of this (shared) runner can precede, so nothing it owns is adopted
        self.assertEqual(term_vt._real_adopt_inherited(1.0), 0)
        self.assertNotIn(pid, term_vt._ORPHANS)
        got, status = os.waitpid(pid, 0)
        self.assertEqual(got, pid)
        self.assertEqual(os.WEXITSTATUS(status), 0)

    def test_adopt_inherited_reaps_a_pre_existing_child(self):
        pid = os.posix_spawn("/bin/sleep", ["sleep", "0.2"], os.environ)
        patches = _no_signals()
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        try:
            # A canned listing, so no other live child of this shared runner is adopted: our child born
            # long before t0, a stranger's child, and a row whose start time does not parse.
            me = os.getpid()
            listing = ("  %d %d Mon Jan  1 00:00:00 2024\n  %d 1 Mon Jan  1 00:00:00 2024\n  7 %d garbage\n"
                       % (pid, me, pid + 1, me))
            with mock.patch.object(term_vt.subprocess, "run", return_value=mock.Mock(stdout=listing)):
                self.assertEqual(term_vt._real_adopt_inherited(time.time()), 1)
            ok = _wait_for(lambda: _reaped(pid), 3)
        finally:
            _cleanup(pid)
        self.assertTrue(ok, "a pre-existing child was not reaped")

    def test_adopt_orphans_reaps_an_exited_child_without_finish(self):
        """A child that exits with no Pty/Popen waiting on it is reaped, and the thread stops when idle."""
        pid = os.posix_spawn("/bin/sh", ["sh", "-c", "exit 0"], os.environ)
        patches = _no_signals()
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        try:
            term_vt.adopt_orphans([pid])
            ok = _wait_for(lambda: _reaped(pid), 3 * term_vt.ORPHAN_POLL)
        finally:
            _cleanup(pid)
        self.assertTrue(ok, "an adopted child was not reaped")
        self.assertTrue(_wait_for(lambda: term_vt._ORPHAN_THREAD is None, 3 * term_vt.ORPHAN_POLL),
                        "the reaper thread kept running with nothing to wait on")


class RunOrder(unittest.TestCase):

    def test_run_adopts_inherited_children_before_anything_starts(self):
        calls = []

        def adopt(t0):
            calls.append(("adopt", t0))
            return 0

        def secure():
            calls.append(("secure",))
            raise SystemExit(0)

        with mock.patch.object(term_vt, "adopt_inherited", adopt), \
                mock.patch.object(server, "secure_config_file", secure), \
                mock.patch.object(config, "BIND_HOST", config.BIND_HOST), \
                mock.patch.object(config, "BIND_PORT", config.BIND_PORT), \
                mock.patch.object(config, "SERVICE", config.SERVICE), \
                mock.patch.dict(os.environ, {}, clear=False):
            with self.assertRaises(SystemExit):
                server.run(open_browser=False)
        self.assertEqual([c[0] for c in calls], ["adopt", "secure"])
        self.assertEqual(calls[0][1], float(server._STARTED))


if __name__ == "__main__":
    unittest.main()
