"""The notification worker, its local-only HTTP routes, and the served settings."""
import http.client
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from aitracker import config, models, notify, server
from aitracker.page import build_page
from aitracker.providers import claude


class NotifyTests(unittest.TestCase):
    def setUp(self):
        self.cmd = mock.patch.object(config, 'NOTIFY_CMD', ['/bin/echo', '{title}', '{project}', '{minutes}'])
        self.minimum = mock.patch.object(config, 'NOTIFY_MIN_TURN', 120)
        self.poll = mock.patch.object(server, 'LAST_LIST_POLL', 0.0)
        self.cmd.start(); self.minimum.start(); self.poll.start()
        self.addCleanup(self.cmd.stop); self.addCleanup(self.minimum.stop); self.addCleanup(self.poll.stop)
        notify._BUSY_SINCE.clear(); notify._SENT.clear(); notify._RUNS.clear(); notify._TEST.clear()
        self.rows = []
        self.live = mock.patch.object(notify, '_session_statuses', side_effect=lambda: list(self.rows))
        self.run = mock.patch.object(notify.update, '_run', return_value=(0, b'', b''))
        self.sessions = mock.patch.object(claude, 'running_sessions', return_value=[])
        self.live.start(); self.runner = self.run.start(); self.running = self.sessions.start()
        self.addCleanup(self.live.stop); self.addCleanup(self.run.stop); self.addCleanup(self.sessions.stop)
        notify.LAST.update(at=0.0, rc=None, reason='', sid='')

    def row(self, status, sid='abc', **kw):
        return dict(id=sid, status_raw=status, state=status, pid=kw.get('pid', 1), procStart=kw.get('start', 'start'), cwd=kw.get('cwd', '/tmp/project'))

    def transition(self, t=1000, sid='abc', seconds=180):
        self.rows = [self.row('busy', sid)]
        notify.tick(t)
        self.rows = [self.row('idle', sid)]
        return notify.tick(t + seconds)

    def test_edge_fires_once_per_turn(self):
        self.assertEqual(self.transition(), 1)
        self.assertEqual(notify.tick(1200), 0)
        self.assertEqual(self.runner.call_count, 1)
        self.assertEqual(self.transition(1300), 1)

    def test_notification_uses_matching_running_session_metadata(self):
        self.running.return_value = [
            {'id': 'abc', 'pid': 2, 'procStart': 'start', 'title': 'Wrong PID', 'cwd': '/wrong'},
            {'id': 'other', 'pid': 1, 'procStart': 'start', 'title': 'Wrong session', 'cwd': '/wrong'},
            {'id': 'abc', 'pid': 1, 'procStart': 'start', 'title': 'Real title', 'cwd': '/work/actual-project'},
        ]
        self.assertEqual(self.transition(), 1)
        self.assertEqual(self.runner.call_args.args[0], ['/bin/echo', 'Real title', 'actual-project', '3'])
        self.running.assert_called_once_with()

    def test_unmatched_or_reused_pid_uses_generic_title(self):
        self.running.return_value = [{'id': 'abc', 'pid': 1, 'procStart': 'start', 'title': 'Matched', 'cwd': '/matched'}]
        self.assertEqual(self.transition(), 1)
        self.assertEqual(self.runner.call_args.args[0][1], 'Matched')
        for live in ([{'id': 'abc', 'pid': 2, 'procStart': 'start', 'title': 'Wrong', 'cwd': '/wrong'}],
                     [{'id': 'abc', 'pid': 1, 'procStart': 'reused', 'title': 'Wrong', 'cwd': '/wrong'}]):
            with self.subTest(live=live):
                notify._BUSY_SINCE.clear(); notify._SENT.clear(); notify._RUNS.clear()
                self.running.return_value = live
                self.assertEqual(self.transition(), 1)
                self.assertEqual(self.runner.call_args.args[0], ['/bin/echo', 'Claude session', 'project', '3'])

    def test_short_turn_does_not_fire(self):
        self.assertEqual(self.transition(seconds=60), 0)
        self.assertEqual(self.runner.call_count, 0)
        self.running.assert_not_called()

    def test_not_quiet_does_not_fire_and_is_consumed(self):
        server.LAST_LIST_POLL = 1170
        self.assertEqual(self.transition(), 0)
        self.assertEqual(notify.tick(1300), 0)
        self.runner.assert_not_called()
        self.running.assert_not_called()

    def test_waiting_is_not_turn_end(self):
        self.rows = [self.row('busy')]; notify.tick(1000)
        self.rows = [self.row('waiting')]; notify.tick(1100)
        self.rows = [self.row('busy')]; notify.tick(1140)
        self.rows = [self.row('idle')]; self.assertEqual(notify.tick(1180), 1)
        self.assertEqual(self.runner.call_args.args[0][-1], '3')

    def test_off_reads_nothing(self):
        config.NOTIFY_CMD = []
        notify._BUSY_SINCE['old'] = 1
        notify.tick(1000)
        self.assertFalse(notify._BUSY_SINCE)
        notify._session_statuses.assert_not_called()

    def test_review_tokens_strip_script_metacharacters(self):
        self.assertEqual(notify._argv(['/bin/echo', '{title}', '{project}'], {'title':'a"\\`b', 'cwd':'/p/x"y', 'seconds':1}), ['/bin/echo', 'ab', 'xy'])

    def test_review_token_output_limit(self):
        self.assertLessEqual(len(notify._argv(['/bin/echo', '{title}' * 8], {'title':'x' * 120, 'seconds':1})[1]), 200)

    def test_review_notify_env_removes_key_command(self):
        with mock.patch.dict(os.environ, {'OR_KEY_CMD':'sensitive'}): self.transition()
        self.assertNotIn('OR_KEY_CMD', self.runner.call_args.kwargs['env'])

    def test_review_argv_safety(self):
        argv = notify._argv(['/x/{title}', '{title}', '{title}' * 3], {'title': '-a"\\`', 'cwd': '/p', 'seconds': 1})
        self.assertEqual(argv[0], '/x/{title}')
        self.assertEqual(argv[1], ' -a')
        self.assertLessEqual(len(argv[2]), 200)
        with mock.patch.dict(os.environ, {'OR_KEY_CMD': 'secret'}):
            self.transition()
        self.assertNotIn('OR_KEY_CMD', self.runner.call_args.kwargs['env'])

    def test_argv_tokens_no_shell_or_recursive_replacement(self):
        value = '"; rm -rf ~ #\n{project}'
        argv = notify._argv(config.NOTIFY_CMD, {'title': value, 'cwd': '/tmp/project', 'seconds': 180})
        self.assertIsInstance(argv, list)
        self.assertEqual(argv, ['/bin/echo', '; rm -rf ~ #{project}', 'project', '3'])
        self.transition()
        self.assertEqual(self.runner.call_args.args[0][1], 'Claude session')

    def test_env_stripped_and_timeout(self):
        with mock.patch.dict(os.environ, {'TRACKER_AUTH':'x', 'OPENROUTER_API_KEY':'x', 'GH_TOKEN':'x',
                                          'GITHUB_TOKEN':'x', 'ANTHROPIC_API_KEY':'x', 'FOO_API_KEY':'x', 'PATH':'safe'}):
            self.transition()
        args, kw = self.runner.call_args
        self.assertEqual(args[1], 15)
        self.assertEqual(kw['cwd'], os.path.expanduser('~'))
        self.assertEqual(kw['env']['PATH'], 'safe')
        for name in ('TRACKER_AUTH', 'OPENROUTER_API_KEY', 'GH_TOKEN', 'GITHUB_TOKEN', 'ANTHROPIC_API_KEY', 'FOO_API_KEY'):
            self.assertNotIn(name, kw['env'])

    def test_rate_limit(self):
        self.rows = [self.row('busy', str(i)) for i in range(25)]; notify.tick(10000)
        self.rows = [self.row('idle', str(i)) for i in range(25)]; notify.tick(10120)
        self.assertEqual(self.runner.call_count, 20)

    def test_rate_limit_prunes_across_hour(self):
        self.rows = [self.row('busy', str(i)) for i in range(21)]; notify.tick(1000)
        self.rows = [self.row('idle', str(i)) for i in range(20)] + [self.row('busy', '20')]
        notify.tick(1120)
        self.assertEqual(self.runner.call_count, 20)
        self.rows = [self.row('idle', '20')]; notify.tick(4721)
        self.assertEqual(self.runner.call_count, 21)

    def test_validator(self):
        with tempfile.NamedTemporaryFile() as f:
            for bad in ('/bin/echo', ['relative'], ['/no/such/exe'], [f.name], ['/bin/echo'] * 10,
                        ['/bin/echo', 'x' * 201], ['/bin/echo', 'x\n']):
                with self.subTest(bad=bad): self.assertFalse(config._v_notify_cmd(bad)[0])
        self.assertTrue(config._v_notify_cmd([])[0])
        self.assertTrue(config._v_notify_cmd(['/bin/echo', '{title}'])[0])
        self.assertEqual(config.resolve_notify_min_turn({'NOTIFY_MIN_TURN': True}), 120)
        self.assertEqual(config.resolve_notify_min_turn({'NOTIFY_MIN_TURN': 30}), 30)

    def test_test_request_bypasses_quiet_but_not_hourly_limit(self):
        server.LAST_LIST_POLL = 1000
        notify._TEST.set()
        self.assertEqual(notify.tick(1001), 1)
        self.assertEqual(notify.LAST['reason'], 'test: completed')
        notify._RUNS.extend([1001] * 19)
        notify._TEST.set()
        self.assertEqual(notify.tick(1002), 0)
        self.assertEqual(self.runner.call_count, 1)

    def test_start_idempotent_and_macos_only(self):
        with mock.patch.object(notify, '_STARTED', False), mock.patch.object(notify.sys, 'platform', 'linux'):
            self.assertFalse(notify._real_start())
        with mock.patch.object(notify, '_STARTED', False), mock.patch.object(notify.sys, 'platform', 'darwin'), \
             mock.patch.object(notify.threading, 'Thread') as thread:
            self.assertTrue(notify._real_start())
            self.assertFalse(notify._real_start())
            thread.return_value.start.assert_called_once()

    def test_only_raw_pid_status_triggers(self):
        self.rows = [dict(self.row(None), state='busy')]; notify.tick(1000)
        self.rows = [dict(self.row(None), state='idle')]; notify.tick(1180)
        self.runner.assert_not_called()

    def test_process_identity_change_cannot_finish_old_turn(self):
        self.rows = [self.row('busy', pid=10, start='old')]; notify.tick(1000)
        self.rows = [self.row('idle', pid=10, start='new')]; notify.tick(1180)
        self.runner.assert_not_called()

    def test_disappeared_session_forgets_its_turn(self):
        self.rows = [self.row('busy')]; notify.tick(1000)
        self.rows = []; notify.tick(1100)
        self.rows = [self.row('idle')]; notify.tick(1200)
        self.runner.assert_not_called()


class NotifyPidFileTests(unittest.TestCase):
    def test_empty_clean_environment_does_not_reinherit_credentials(self):
        with mock.patch.dict(os.environ, {'TRACKER_AUTH': 'secret', 'FOO_API_KEY': 'secret'}, clear=True), \
             mock.patch.object(notify.update.subprocess, 'Popen') as spawn:
            spawn.return_value.communicate.return_value = (b'', b'')
            spawn.return_value.returncode = 0
            notify._run_once(['/bin/echo'], 'test', '', 1000)
            env = spawn.call_args.kwargs['env']
            self.assertEqual(env, {'PATH': os.defpath})
            self.assertNotIn('TRACKER_AUTH', env)
            self.assertNotIn('FOO_API_KEY', env)
        notify._RUNS.clear()

    def test_reads_are_limited_to_pid_files_and_running_sessions(self):
        import builtins
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, 'LIVE_SESSIONS_DIR', d), \
             mock.patch.object(config, 'NOTIFY_CMD', ['/bin/echo', '{title}', '{project}']), \
             mock.patch.object(config, 'NOTIFY_MIN_TURN', 120), mock.patch.object(server, 'LAST_LIST_POLL', 0), \
             mock.patch.object(claude, 'running_sessions', return_value=[]) as running, \
             mock.patch.object(notify.update, '_run', return_value=(0, b'', b'')) as run:
            path = os.path.join(d, '123.json')
            row = {'pid': 123, 'procStart': 'start', 'sessionId': 'sid', 'status': 'busy',
                   'cwd': '/tmp/proj', 'name': 'must not be used'}
            def save():
                with open(path, 'w') as f: json.dump(row, f)
            save()
            notify._BUSY_SINCE.clear(); notify._SENT.clear(); notify._RUNS.clear(); notify._TEST.clear()
            real_open = os.open
            def only_pid_file(name, flags, *args, **kwargs):
                if kwargs.get('dir_fd') is None:
                    self.assertEqual(os.fspath(name), d)
                else:
                    self.assertEqual(os.fspath(name), '123.json')
                self.assertTrue(flags & os.O_NOFOLLOW)
                return real_open(name, flags, *args, **kwargs)
            with mock.patch.object(builtins, 'open', side_effect=AssertionError('unexpected file')), \
                 mock.patch.object(notify.os, 'open', side_effect=only_pid_file) as opened:
                notify.tick(1000)
                self.assertEqual(opened.call_count, 2)
                running.assert_not_called()
            row['status'] = 'idle'; save()
            with mock.patch.object(builtins, 'open', side_effect=AssertionError('unexpected file')), \
                 mock.patch.object(notify.os, 'open', side_effect=only_pid_file):
                self.assertEqual(notify.tick(1180), 1)
            running.assert_called_once_with()
            self.assertEqual(run.call_args.args[0], ['/bin/echo', 'Claude session', 'proj'])

    def test_real_provider_supplies_title_to_pid_file_edge(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, 'LIVE_SESSIONS_DIR', d), \
             mock.patch.object(config, 'NOTIFY_CMD', ['/bin/echo', '{title}', '{project}']), \
             mock.patch.object(config, 'NOTIFY_MIN_TURN', 120), mock.patch.object(server, 'LAST_LIST_POLL', 0), \
             mock.patch.object(claude, '_pid_alive', return_value=True), \
             mock.patch.object(claude, '_ps_lstart', return_value='start'), \
             mock.patch.object(claude, 'find_session', return_value=None), \
             mock.patch.object(claude, 'session_state', return_value='idle'), \
             mock.patch.object(claude, 'session_label', return_value='From transcript'), \
             mock.patch.object(notify.update, '_run', return_value=(0, b'', b'')) as run:
            path = os.path.join(d, '123.json')
            row = {'pid': 123, 'procStart': 'start', 'sessionId': 'sid', 'status': 'busy', 'cwd': '/work/proj'}
            def save():
                with open(path, 'w') as f: json.dump(row, f)
            notify._BUSY_SINCE.clear(); notify._SENT.clear(); notify._RUNS.clear(); notify._TEST.clear()
            save(); notify.tick(1000)
            row['status'] = 'idle'; save()
            self.assertEqual(notify.tick(1180), 1)
            self.assertEqual(run.call_args.args[0], ['/bin/echo', 'From transcript', 'proj'])

    def test_symlinked_pid_file_is_not_read(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, 'LIVE_SESSIONS_DIR', d):
            target = os.path.join(d, 'outside')
            with open(target, 'w') as f:
                json.dump({'pid': 123, 'procStart': 'start', 'sessionId': 'sid', 'status': 'busy'}, f)
            os.symlink(target, os.path.join(d, '123.json'))
            self.assertEqual(notify._session_statuses(), [])

    def test_duplicate_pid_files_do_not_cross_join_turns(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, 'LIVE_SESSIONS_DIR', d):
            for pid in (1, 2):
                with open(os.path.join(d, str(pid) + '.json'), 'w') as f:
                    json.dump({'pid': pid, 'procStart': 'start', 'sessionId': 'same', 'status': 'busy', 'cwd': ''}, f)
            self.assertEqual(notify._session_statuses(), [])


class NotifyHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.old_config = config.CONFIG_FILE
        self.old_auth = config.AUTH
        self.old_poll = server.LAST_LIST_POLL
        self.old_values = {key: getattr(config, key) for key in config._PLAIN_ATTR_KEYS}
        self.old_env = {key: os.environ.get(key) for key in ('TRACKER_TERM_APP', 'TRACKER_TERM_ALLOW')}
        config.CONFIG_FILE = os.path.join(self.tmp.name, 'config.json')
        config.AUTH = ''
        config.apply_overrides({})
        notify._TEST.clear(); notify._RUNS.clear(); notify._BUSY_SINCE.clear(); notify._SENT.clear()
        self.srv = server.Server(('127.0.0.1', 0), server.Handler)
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True); self.thread.start()
        self.addCleanup(self.cleanup_server)

    def cleanup_server(self):
        self.srv.shutdown(); self.srv.server_close(); self.thread.join()
        config.CONFIG_FILE = self.old_config; config.AUTH = self.old_auth; server.LAST_LIST_POLL = self.old_poll
        for key, value in self.old_values.items():
            setattr(config, key, value)
        for key, value in self.old_env.items():
            if value is None: os.environ.pop(key, None)
            else: os.environ[key] = value
        notify._TEST.clear()

    def request(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection('127.0.0.1', self.srv.server_address[1], timeout=5)
        data = None if body is None else json.dumps(body)
        h = {'Content-Type': 'application/json'}; h.update(headers or {})
        c.request(method, path, body=data, headers=h)
        r = c.getresponse(); raw = r.read(); c.close()
        return r.status, json.loads(raw)

    def test_config_write_local_only(self):
        for key, value in [('NOTIFY_CMD', ['/bin/echo']), ('NOTIFY_MIN_TURN', 30)]:
            with self.subTest(key=key):
                self.assertEqual(self.request('POST', '/api/config', {'key': key, 'value': value}, {'X-Forwarded-For':'1.2.3.4'})[0], 403)
                self.assertEqual(self.request('POST', '/api/config', {'key': key, 'value': value})[0], 200)

    def test_test_route(self):
        self.request('POST', '/api/config', {'key':'NOTIFY_CMD', 'value':['/bin/echo', '{minutes}']})
        with mock.patch.object(notify.update, '_run', return_value=(0,b'',b'')) as run, \
             mock.patch.object(notify, '_session_statuses', return_value=[]):
            self.assertEqual(self.request('POST', '/api/notify/test', {}, {'X-Forwarded-For':'1.2.3.4'})[0], 403)
            self.assertEqual(self.request('GET', '/api/notify/status', headers={'X-Forwarded-For':'1.2.3.4'})[0], 403)
            self.assertEqual(self.request('POST', '/api/notify/test', {})[0], 202)
            run.assert_not_called()
            notify.tick(20000)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0], ['/bin/echo', '0'])
            self.assertEqual(self.request('GET', '/api/notify/status')[1]['last']['rc'], 0)

    def test_notify_config_redacted_for_tunnel_and_readonly(self):
        self.request('POST', '/api/config', {'key': 'NOTIFY_CMD', 'value': ['/bin/echo', 'private-value']})
        self.assertIn('private-value', str(self.request('GET', '/api/config')[1]))
        self.assertNotIn('private-value', str(self.request('GET', '/api/config', headers={'X-Forwarded-For':'1.2.3.4'})[1]))
        with mock.patch.object(server.Handler, '_readonly', return_value=True):
            self.assertNotIn('private-value', str(self.request('GET', '/api/config')[1]))

    def test_list_poll_stamps(self):
        server.LAST_LIST_POLL = 0
        with mock.patch.object(server, 'all_sessions', return_value=[]):
            self.assertEqual(self.request('GET', '/api/list')[0], 200)
        self.assertGreater(server.LAST_LIST_POLL, 0)

    def test_page_has_notify_rows(self):
        page = build_page()
        self.assertIn("'NOTIFY_CMD'", page)
        self.assertIn("'NOTIFY_MIN_TURN'", page)
        self.assertIn("'/api/notify/test'", page)
        self.assertIn('display notification (item 1 of argv)', page)
        self.assertIn('end run","{title}"', page)
        segment = page[page.index("serverRow('Notify command'"):page.index("cfgRow('Auth', 'TRACKER_AUTH'")]
        self.assertNotIn('location.hostname', segment)
