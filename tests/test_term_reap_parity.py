"""Foreground-wrapper parity and idle-reap standing-helper regression tests."""
import os
import subprocess
import threading
from pathlib import Path
import time
import unittest
from unittest import mock

from bob import config, term_vt


SUPERVISOR = '/bin/sh -c exec 3<&0; "$@" & watcher=$!; (read -r _ <&3; kill 0) & stopper=$!; wait $watcher; kill $stopper sh /usr/bin/git -c core.safecrlf=false fsmonitor--daemon run'
TREE = f'''4935 4761 4935 claude --resume test
7698 4935 7698 {SUPERVISOR}
7700 7698 7698 /usr/bin/git -c core.safecrlf=false fsmonitor--daemon run
7701 7698 7698 {SUPERVISOR}
'''
TOOL = '8000 4935 8000 /bin/zsh -c source snapshot.sh && uv run playwright\n'


def result(stdout='', code=0):
    return subprocess.CompletedProcess([], code, stdout, '')


class TestWorkChildren(unittest.TestCase):
    def children(self, table, strict=False):
        with mock.patch.object(term_vt.subprocess, 'run', return_value=result(table)) as run:
            found = term_vt._claude_work_children(4935, strict=strict)
        self.assertEqual(run.call_args.args[0], ['ps', '-A', '-ww', '-o', 'pid=,ppid=,pgid=,args='])
        return found

    def test_fsmonitor_tree_is_not_work(self):
        self.assertEqual(self.children(TREE), [])
        self.assertEqual(self.children(TREE, True), [])

    def test_real_tool_shell_still_work_beside_fsmonitor(self):
        self.assertEqual(self.children(TREE + TOOL), [8000])

    def test_foreign_member_in_fsmonitor_group_stays_work(self):
        self.assertEqual(self.children(TREE + '9000 7698 7698 python job.py\n'), [7698])

    def test_lookalikes_stay_work(self):
        self.assertEqual(self.children(TREE + '8001 4935 8001 /bin/sh -c echo fsmonitor--daemon run\n'
                                      '8002 4935 8002 /usr/bin/git fsmonitor--daemon start\n'), [8001, 8002])

    def test_claude_daemon_exclusion_unchanged(self):
        self.assertEqual(self.children(TREE + '8001 4935 8001 /usr/bin/claude daemon run\n'), [])

    def test_ps_failure_semantics_unchanged(self):
        for failure in (OSError('no ps'), result(code=1)):
            with mock.patch.object(term_vt.subprocess, 'run', side_effect=failure if isinstance(failure, Exception) else None,
                                   return_value=failure):
                self.assertEqual(term_vt._claude_work_children(4935), [])
                self.assertIsNone(term_vt._claude_work_children(4935, strict=True))

    def test_mcp_in_wrapper_group_not_work(self):
        with mock.patch.object(term_vt.subprocess, 'run', return_value=result(
                '500 1 500 bash wrapper\n501 500 500 claude\n502 501 500 node mcp-server\n')):
            self.assertEqual(term_vt._claude_work_children(501), [])


class TestForegroundParity(unittest.TestCase):
    def setUp(self):
        term_vt._FG_CACHE.clear()

    def tearDown(self):
        term_vt._FG_CACHE.clear()

    def test_fg_claude_pid_exec_and_plain(self):
        with mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=500), \
             mock.patch.object(term_vt.subprocess, 'run', return_value=result('claude\n')) as run:
            self.assertEqual(term_vt._fg_claude_pid(7), 500)
            self.assertTrue(term_vt._foreground_is_claude(7))
            self.assertEqual(run.call_count, 1)

    def test_fg_claude_pid_non_exec_wrapper(self):
        with mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=500), \
             mock.patch.object(term_vt.subprocess, 'run', side_effect=[result('bash\n'), result('501\n')]) as run:
            self.assertEqual(term_vt._fg_claude_pid(7), 501)
            self.assertTrue(term_vt._foreground_is_claude(7))
            self.assertEqual(run.call_args.args[0], ['pgrep', '-x', '-P', '500', '-g', '500', 'claude'])

    def test_fg_claude_pid_rejects(self):
        for name in ('node', 'vim'):
            term_vt._FG_CACHE.clear()
            with mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=500), \
                 mock.patch.object(term_vt.subprocess, 'run', return_value=result(name)) as run:
                self.assertEqual(term_vt._fg_claude_pid(7), 0)
                self.assertEqual(run.call_count, 1)
        for output in ('501\n502\n', 'nonsense'):
            term_vt._FG_CACHE.clear()
            with mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=500), \
                 mock.patch.object(term_vt.subprocess, 'run', side_effect=[result('bash'), result(output)]):
                self.assertEqual(term_vt._fg_claude_pid(7), 0)
        term_vt._FG_CACHE.clear()
        with mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=500), \
             mock.patch.object(term_vt.subprocess, 'run', side_effect=[result('bash'), OSError('pgrep failed')]):
            self.assertEqual(term_vt._fg_claude_pid(7), 0)
        self.assertNotIn(500, term_vt._FG_CACHE)
        with mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=500), \
             mock.patch.object(term_vt.subprocess, 'run', side_effect=[result('bash'), result(code=2)]):
            self.assertEqual(term_vt._fg_claude_pid(7), 0)
        self.assertNotIn(500, term_vt._FG_CACHE)
        with mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=500), \
             mock.patch.object(term_vt.subprocess, 'run', side_effect=[result('bash'), result(code=1)]) as run:
            self.assertEqual(term_vt._fg_claude_pid(7), 0)
            self.assertEqual(term_vt._fg_claude_pid(7), 0)
            self.assertEqual(run.call_count, 2)

    def test_claude_busy_parity_plain_vs_wrapper(self):
        pt = term_vt.Pty(pid=500, fd=7, screen=term_vt.Screen(), cmd='claude')
        pt.session, pt.mode = 'session', 'resume'
        for shell in (False, True):
            for work in (False, True):
                term_vt._FG_CACHE.clear()
                claude_pid = 501 if shell else 500
                tree = (f'{claude_pid} 1 500 claude\n7698 {claude_pid} 7698 {SUPERVISOR}\n'
                        '7700 7698 7698 /usr/bin/git fsmonitor--daemon run\n')
                if work:
                    tree += f'8000 {claude_pid} 8000 /bin/zsh -c tool\n'
                def proc(argv, **kwargs):
                    if argv[0] == 'pgrep':
                        return result('501\n')
                    if argv[1] == '-A':
                        return result(tree)
                    return result('bash' if shell else 'claude')
                with self.subTest(shell=shell, work=work), \
                     mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=500), \
                     mock.patch.object(term_vt.subprocess, 'run', side_effect=proc):
                    self.assertEqual(term_vt._claude_busy(pt), work)

    def test_reader_reaps_fsmonitor_only_pane(self):
        for work in (False, True):
            term_vt._FG_CACHE.clear()
            pt = term_vt.Pty(pid=4935, fd=7, screen=term_vt.Screen(), cmd='claude')
            pt.session, pt.mode = 'session', 'resume'
            pt.last_active = time.time() - config.TERM_IDLE_TTL_MIN * 60 - 10
            def proc(argv, **kwargs):
                return result(TREE + (TOOL if work else '')) if argv[1] == '-A' else result('claude')
            with self.subTest(work=work), \
                 mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=4935), \
                 mock.patch.object(term_vt.subprocess, 'run', side_effect=proc), \
                 mock.patch.object(term_vt, '_note_activity'), mock.patch.object(term_vt, '_session_live', return_value=False), \
                 mock.patch.object(term_vt, '_feed_note'), mock.patch.object(term_vt.select, 'select', side_effect=ValueError()), \
                 mock.patch.object(pt, 'kill') as kill, mock.patch.object(pt, 'finish'):
                term_vt._reader(pt)
                self.assertEqual(kill.called, not work)
                self.assertEqual(pt.last_hold, 'busy' if work else '')

    def test_ui_uses_server_idle_note_as_text_in_shared_row(self):
        js = (Path(term_vt.__file__).parent / 'web' / 'ext_vt.js').read_text()
        row = js.split('function buildTermRow(', 1)[1].split('function renderCapBlock(', 1)[0]
        self.assertIn('document.createTextNode("  ·  " + t.idle_note)', row)
        self.assertNotIn('innerHTML', row)
        self.assertEqual(js.count('buildTermRow('), 3)

    def test_repl_and_parked_takeover_use_wrapper_child_pid(self):
        provider = mock.Mock()
        pt = term_vt.Pty(pid=100, fd=7, cwd='/tmp', screen=term_vt.Screen())
        pt.folder = True
        pt.fg = {'session': 'old'}
        pt.ident = {'pgid': 500, 'state': 'parked', 'parked_sid': 'old'}
        provider.parked_job_id.return_value = 'job'
        with mock.patch.object(term_vt, '_provider', return_value=provider), \
             mock.patch.object(term_vt, '_fg_claude_pid', return_value=501), \
             mock.patch.object(term_vt, '_refresh_fg'), mock.patch.object(term_vt, '_pane_sid', return_value=('', 'parked')), \
             mock.patch.object(term_vt, '_fg_pgid', return_value=500), mock.patch.object(term_vt, '_shell_cwd', return_value='/tmp'), \
             mock.patch.object(term_vt, '_thin_client_short', return_value=''), \
             mock.patch.object(term_vt, '_claude_work_children', return_value=[]) as work:
            term_vt._repl_is_local(pt)
            provider.repl_is_local.assert_called_once_with(501)
            candidate = term_vt._swap_candidate(pt, 'new', '/tmp')
            self.assertEqual(candidate['kind'], 'parked')
            provider.parked_job_id.assert_called_once_with(501, 'old')
            work.assert_called_once_with(501, strict=True)

    def test_upgrade_candidates_use_child_for_identity_but_keep_group(self):
        pt = term_vt.Pty(tid='test', pid=500, fd=7, cwd='/tmp', screen=term_vt.Screen())
        pt.session, pt.mode = 'old', 'resume'
        provider = mock.Mock()
        provider.running_sessions.return_value = [{'pid': 501, 'id': 'actual', 'host': 'tui', 'version': 'v1'}]
        with mock.patch.object(term_vt, 'PTYS', {'test': pt}), mock.patch.object(term_vt, '_reap'), \
             mock.patch.object(term_vt, '_provider', return_value=provider), \
             mock.patch.object(term_vt, '_foreground_is_claude', return_value=True), \
             mock.patch.object(term_vt, '_fg_claude_pid', return_value=501), \
             mock.patch.object(term_vt, '_background_target', return_value=''), \
             mock.patch.object(term_vt.gateway, 'or_launcher', return_value=('', '')):
            rows = term_vt.upgrade_candidates(light=True)
        self.assertEqual((rows[0]['session'], rows[0]['version'], rows[0]['pid']), ('actual', 'v1', 500))

    @staticmethod
    def _identity():
        return mock.patch.object(term_vt, '_identity_read', return_value=[
            {'pid': 501, 'pgid': 500, 'tty': 't', 'sid': 'A', 'proc_start': 'start'}])

    def test_stop_for_upgrade_sweeps_wrapper_child_tools(self):
        pt = term_vt.Pty(tid='pane', pid=500, fd=7, screen=term_vt.Screen())
        def killpg(pg, sig):
            pt.done = True
        with mock.patch.object(term_vt, 'PTYS', {'pane': pt}), \
             mock.patch.object(term_vt, '_reap'), mock.patch.object(term_vt, '_refresh_fg'), \
             mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=500), self._identity(), \
             mock.patch.object(term_vt, '_agent_kids', return_value=[(600, 'start')]) as kids, \
             mock.patch.object(term_vt, '_agent_sweep') as sweep, \
             mock.patch.object(term_vt.os, 'killpg', side_effect=killpg) as kill:
            term_vt.stop_for_upgrade('pane', 'A', 500, 501, 'start')
        kids.assert_called_once_with(501)
        kill.assert_called_once_with(500, term_vt.signal.SIGTERM)
        sweep.assert_called_once_with([(600, 'start')], 500)

    def test_stop_for_upgrade_uses_validated_group_not_stale_fd_cache(self):
        pt = term_vt.Pty(tid='pane', pid=500, fd=7, screen=term_vt.Screen())
        term_vt._FG_CACHE[500] = (999, time.monotonic() + 60)
        def killpg(pg, sig):
            pt.done = True
        with mock.patch.object(term_vt, 'PTYS', {'pane': pt}), \
             mock.patch.object(term_vt, '_reap'), mock.patch.object(term_vt, '_refresh_fg'), \
             mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=500), self._identity(), \
             mock.patch.object(term_vt, '_agent_kids', return_value=[]) as kids, \
             mock.patch.object(term_vt, '_agent_sweep', return_value=0), \
             mock.patch.object(term_vt.os, 'killpg', side_effect=killpg):
            term_vt.stop_for_upgrade('pane', 'A', 500, 501, 'start')
        kids.assert_called_once_with(501)

    def test_kill_probe_serialised_with_close(self):
        master, slave = os.openpty()
        pt = term_vt.Pty(pid=987654, fd=master)
        inside, go, finished = threading.Event(), threading.Event(), threading.Event()
        def probe(fd):
            inside.set()
            go.wait(5)
            return 0
        def finish():
            pt.finish()
            finished.set()
        try:
            with mock.patch.object(term_vt.os, 'tcgetpgrp', side_effect=probe), \
                 mock.patch.object(term_vt.os, 'kill'), mock.patch.object(term_vt.os, 'killpg'), \
                 mock.patch.object(term_vt.os, 'waitpid', side_effect=ChildProcessError), \
                 mock.patch.object(term_vt, '_group_alive', return_value=False):
                killer = threading.Thread(target=pt.kill)
                killer.start()
                self.assertTrue(inside.wait(3))
                closer = threading.Thread(target=finish)
                closer.start()
                try:
                    self.assertFalse(finished.wait(0.2))
                    os.fstat(master)
                finally:
                    go.set()
                    killer.join(5)
                    closer.join(5)
                self.assertFalse(killer.is_alive())
                self.assertFalse(closer.is_alive())
                self.assertTrue(finished.is_set())
                with self.assertRaises(OSError):
                    os.fstat(master)
        finally:
            go.set()
            os.close(slave)
            if pt.fd >= 0:
                os.close(pt.fd)

    def test_activity_after_busy_hold_clears_idle_note_not_history(self):
        pt = term_vt.Pty(pid=1, cwd='/tmp', cmd='shell')
        pt.last_hold = 'busy'
        pt.last_active = 100
        pt.busy_touch = 100
        with mock.patch.object(term_vt.time, 'time', return_value=101):
            pt.touch()
        self.assertNotIn('held:', term_vt._idle_note(pt, 101))
        self.assertEqual(pt.last_hold, 'busy')

    def test_live_list_idle_note(self):
        now = 10000
        panes = []
        for name, hold, idle, live, login in [('busy','busy',30,0,False), ('live','live',100,10001,False),
                                             ('none','',180,0,False), ('expired','live',180,9999,False),
                                             ('busy_expired','busy',config.TERM_IDLE_TTL_MIN * 60 + 60,0,False),
                                             ('login','busy',30,0,True)]:
            pt = term_vt.Pty(tid=name, pid=1, cwd='/tmp', cmd='shell')
            pt.last_active, pt.last_hold, pt.live_hold, pt.login = now-idle, hold, live, login
            if hold == 'busy':
                pt.busy_touch = pt.last_active
            panes.append(pt)
        with mock.patch.object(term_vt, 'PTYS', {p.id:p for p in panes}), \
             mock.patch.object(term_vt.time, 'time', return_value=now):
            rows = {r['tty']:r for r in term_vt._live_list(orl='')}
        self.assertEqual(rows['busy']['idle_note'], 'idle 0 min · held: tool work')
        self.assertEqual(rows['live']['idle_note'], 'idle 1 min · held: session live')
        self.assertEqual(rows['none']['idle_note'], 'idle 3 min')
        self.assertEqual(rows['expired']['idle_note'], 'idle 3 min')
        self.assertNotIn('held:', rows['busy_expired']['idle_note'])
        self.assertEqual(rows['login']['idle_note'], '')
