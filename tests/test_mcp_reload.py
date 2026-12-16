"""MCP reload safety; all daemon and terminal operations are mocked."""
import http.client
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from aitracker import agent_cli, config, gateway, registry, server, term_gate, term_vt
from aitracker.page import build_page
from aitracker.providers import claude
from tests.test_cr_routes import _ServerCase
from tests.test_term_vt import _bare_pty, _wait_for

SID = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
SHORT = 'a123bcde'
WORKER = {'sessionId': SID, 'pid': 11111, 'replPid': 22222}


class TestMcpReload(unittest.TestCase):
    def setUp(self):
        self.worker = mock.patch.object(registry, '_live_workers', return_value={SHORT: WORKER})
        self.short = mock.patch.object(registry, 'job_short', return_value=SHORT)
        self.mix = mock.patch.object(registry._models(), 'mix_record', return_value=None)
        for p in (self.worker, self.short, self.mix):
            p.start()
            self.addCleanup(p.stop)
        self.meta = {'gateway': 'anthropic', 'entrypoint': 'cli', 'resume_cmd': 'claude --resume ' + SID,
                     'wrapper': {'kind': 'plain'}}
        agent_cli._MCP_RELOAD.clear()

    def detail(self):
        return {'mcp': {'stale': True, 'reload': registry.mcp_reload_hint(SID, self.meta)}}

    def test_interactive_show_only(self):
        with mock.patch.object(registry, '_live_workers', return_value={}):
            hint = registry.mcp_reload_hint(SID, self.meta)
            self.assertFalse(hint['allowed'])
            self.assertEqual(hint['commands'], ['/exit', 'claude --resume ' + SID])
            with mock.patch.object(registry, 'parse_any', return_value={'mcp': {'stale': True, 'reload': hint}}), \
                 mock.patch.object(agent_cli, '_run') as run:
                code, out = agent_cli.mcp_reload_start(SID, True)
            self.assertEqual(code, 409)
            self.assertEqual(out['reload']['commands'], hint['commands'])
            run.assert_not_called()

    def test_picker_openrouter_desktop_show_only(self):
        for patcher in (mock.patch.object(registry._models(), 'mix_record', return_value={'wrapper': 'x'}),
                        mock.patch.dict(self.meta, wrapper={'kind': 'or-lib'}),
                        mock.patch.dict(self.meta, wrapper={'kind': 'mix'}),
                        mock.patch.dict(self.meta, gateway='openrouter'),
                        mock.patch.dict(self.meta, gateway='unknown')):
            with patcher:
                hint = registry.mcp_reload_hint(SID, self.meta)
                self.assertFalse(hint['allowed'])
                self.assertEqual(hint['commands'], ['claude stop ' + SHORT, self.meta['resume_cmd']])
        with mock.patch.dict(self.meta, entrypoint='claude-desktop'):
            hint = registry.mcp_reload_hint(SID, self.meta)
            self.assertFalse(hint['allowed'])
            self.assertEqual(hint['commands'], [])
            self.assertIn('Claude app', hint['note'])

    def ready_tv(self):
        tv = mock.Mock()
        tv.term_gate.resume_argv.return_value = ['claude', '--resume', SID]
        tv.term_gate.session_cwd.return_value = '/'
        tv.term_gate.place.return_value = {'shell': '/'}
        tv.resume_all_plan.return_value = {'idle': [], 'free': 1}
        tv._ra_need.return_value = 1
        return tv

    def test_confirm_and_busy(self):
        tv = mock.Mock()
        tv.term_gate.allowed.return_value = True
        with mock.patch.object(registry, 'parse_any', side_effect=lambda s: self.detail()), \
             mock.patch.object(agent_cli, '_agent_tv', return_value=tv), mock.patch.object(agent_cli, '_run') as run:
            code, out = agent_cli.mcp_reload_start(SID, None)
            self.assertEqual(code, 409)
            self.assertTrue(out['needs_confirm'])
            self.assertIn('kills its running turn', out['message'])
            self.assertTrue(agent_cli._AGENT_JOB_LOCK.acquire(False))
            try:
                self.assertEqual(agent_cli.mcp_reload_start(SID, True)[0], 409)
            finally:
                agent_cli._AGENT_JOB_LOCK.release()
            run.assert_not_called()

    def test_background_stop_then_resume(self):
        calls = []
        tv = self.ready_tv()
        token = object()
        tv.term_gate.allowed.return_value = True
        tv.mcp_reload_reserve.return_value = token
        tv.call_route.side_effect = lambda fn, body: (calls.append(('open', body.copy())) or (200, {'tty': 't1'}))
        class Thread:
            def __init__(self, target, args, **kw): self.target, self.args = target, args
            def start(self): calls.append(('thread', self.target, self.args))
        def stop(argv, timeout, cwd):
            calls.append(('stop', argv))
            return 0, '', ''
        with mock.patch.object(registry, 'parse_any', side_effect=lambda s: self.detail()), \
             mock.patch.object(agent_cli, '_agent_tv', return_value=tv), \
             mock.patch.object(agent_cli, '_live_workers', return_value={SHORT: WORKER}), \
             mock.patch.object(agent_cli.shutil, 'which', return_value='/usr/bin/claude'), \
             mock.patch.object(agent_cli.threading, 'Thread', Thread), \
             mock.patch.object(agent_cli, '_run', side_effect=stop), \
             mock.patch.object(agent_cli.os, 'kill', side_effect=ProcessLookupError):
            code, out = agent_cli.mcp_reload_start(SID, True)
            self.assertEqual((code, out), (202, {'started': True}))
            _, target, args = calls.pop()
            target(*args)
        self.assertEqual(calls[0], ('stop', ['/usr/bin/claude', 'stop', SHORT]))
        self.assertEqual(calls[1][1]['session'], SID)
        self.assertEqual(calls[1][1]['mode'], 'resume')
        self.assertNotIn('attach', calls[1][1])
        self.assertIs(calls[1][1]['_mcp_reload_token'], token)
        with mock.patch('aitracker.models.resume_argv_for', return_value=None), \
             mock.patch.object(term_gate, '_launcher_for', return_value='claude'):
            argv = term_gate.resume_argv(SID)
        self.assertEqual(argv[-3:], ['--resume', SID, gateway.ALLOW_BYPASS])
        self.assertNotIn('attach', argv)
        self.assertEqual(agent_cli.mcp_reload_status(SID)['step'], 'done')
        tv.mcp_reload_release.assert_called_once_with(SID, token)

    def test_changed_job_and_unconfirmed_stop_never_resume(self):
        tv = self.ready_tv()
        token = object()
        for workers, stop_result in (({}, 'ok'), ({SHORT: WORKER}, 'unconfirmed')):
            with self.subTest(workers=bool(workers)), \
                 mock.patch.object(registry, 'parse_any', side_effect=lambda s: self.detail()), \
                 mock.patch.object(agent_cli, '_live_workers', return_value=workers), \
                 mock.patch.object(agent_cli, '_agent_stop_daemon_job', return_value=stop_result) as stop:
                self.assertTrue(agent_cli._AGENT_JOB_LOCK.acquire(False))
                agent_cli._agent_mcp_run(SID, token, '/usr/bin/claude', tv)
                self.assertEqual(agent_cli.mcp_reload_status(SID)['step'], 'failed')
                tv.call_route.assert_not_called()
                if not workers:
                    stop.assert_not_called()

    def test_resume_preflight_refuses_before_stop(self):
        for reason in ('launcher', 'placement', 'missing', 'capacity'):
            tv = self.ready_tv()
            if reason == 'launcher': tv.term_gate.resume_argv.side_effect = gateway.GatewayError('missing launcher')
            if reason == 'placement': tv.term_gate.place.return_value = {'error': 'removed worktree'}
            if reason == 'missing': tv.term_gate.place.return_value = {}
            if reason == 'capacity': tv.resume_all_plan.return_value = {'idle': [], 'free': 0}
            with self.subTest(reason=reason), mock.patch.object(registry, 'parse_any', side_effect=lambda _: self.detail()), \
                 mock.patch.object(agent_cli, '_live_workers', return_value={SHORT: WORKER}), \
                 mock.patch.object(agent_cli, '_agent_stop_daemon_job') as stop:
                self.assertTrue(agent_cli._AGENT_JOB_LOCK.acquire(False))
                agent_cli._agent_mcp_run(SID, object(), '/usr/bin/claude', tv)
                stop.assert_not_called()
                self.assertIn('Nothing was stopped', agent_cli.mcp_reload_status(SID)['detail'])

    def test_unconfirmed_stop_message_distinct(self):
        messages = []
        for outcome in ('unconfirmed', 'failed'):
            tv = self.ready_tv()
            with mock.patch.object(registry, 'parse_any', side_effect=lambda _: self.detail()), \
                 mock.patch.object(agent_cli, '_live_workers', return_value={SHORT: WORKER}), \
                 mock.patch.object(agent_cli, '_agent_stop_daemon_job', return_value=outcome):
                self.assertTrue(agent_cli._AGENT_JOB_LOCK.acquire(False))
                agent_cli._agent_mcp_run(SID, object(), '/usr/bin/claude', tv)
                tv.call_route.assert_not_called()
                messages.append(agent_cli.mcp_reload_status(SID)['detail'])
        self.assertIn('may already be stopped', messages[0])
        self.assertNotEqual(messages[0], messages[1])

    def test_open_pty_reload_token_disables_recovery_only_for_reload(self):
        fp = _bare_pty(cwd='/'); fp.fg = {'session': 'other'}; fp.startup_done = True
        token = term_vt.mcp_reload_reserve(SID)
        self.assertIsNotNone(token)
        try:
            with mock.patch.object(term_gate, 'guard', return_value=True), \
                 mock.patch.object(term_gate, 'session_cwd', return_value='/'), \
                 mock.patch.object(term_gate, 'place', return_value={'shell': '/'}), \
                 mock.patch.object(term_gate, 'resume_argv', return_value=['claude', '--resume', SID]), \
                 mock.patch.object(term_vt, 'resolve_spawned'), \
                 mock.patch.object(term_vt, '_resume_target', return_value={
                     'action': 'resume', 'sid': SID, 'short': '', 'why': 'direct'}) as background, \
                 mock.patch.object(term_vt.models, 'pane_mix', return_value=None), \
                 mock.patch.object(term_vt, '_folder_pty', return_value=fp), \
                 mock.patch.object(term_vt, '_session_pty', return_value=None), \
                 mock.patch.object(term_vt, '_refresh_fg'), mock.patch.object(term_vt, '_reap'), \
                 mock.patch.object(term_vt, '_slots_add'), \
                 mock.patch.object(term_vt, '_spawn_dedicated', return_value=({'tty':'x'}, 200)) as spawn:
                h = term_vt._Internal()
                term_vt.open_pty(h, None, {'session': SID, 'mode': 'resume', '_mcp_reload_token': token})
                self.assertEqual(h.reply[0], 200)
                background.assert_not_called()
                self.assertIs(spawn.call_args.kwargs.get('no_recovery'), True)
                term_vt.mcp_reload_release(SID, token)
                background.reset_mock(); spawn.reset_mock()
                h = term_vt._Internal()
                term_vt.open_pty(h, None, {'session': SID, 'mode': 'resume'})
                self.assertEqual(h.reply[0], 200)
                background.assert_called_once_with(SID)
                self.assertFalse(spawn.call_args.kwargs.get('no_recovery', False))
        finally:
            term_vt.mcp_reload_release(SID, token)

    def test_real_terminal_reservation(self):
        token = term_vt.mcp_reload_reserve(SID)
        self.assertIsNotNone(token)
        try:
            self.assertIsNone(term_vt.mcp_reload_reserve(SID))
            handler = term_vt._Internal()
            with mock.patch.object(term_gate, 'guard', return_value=True), \
                 mock.patch.object(term_gate, 'session_cwd', return_value='/'), \
                 mock.patch.object(term_gate, 'place', return_value={'shell': '/'}), \
                 mock.patch.object(term_gate, 'resume_argv', return_value=['claude', '--resume', SID]), \
                 mock.patch.object(term_vt, 'resolve_spawned'), \
                 mock.patch.object(term_vt, '_background_target', return_value=''):
                term_vt.open_pty(handler, None, {'session': SID, 'mode': 'resume'})
            self.assertEqual(handler.reply[0], 409)
        finally:
            term_vt.mcp_reload_release(SID, token)

    def test_backstop_does_not_attach_or_fork_reload(self):
        pt = _bare_pty()
        with mock.patch.object(term_vt, '_retry_with_attach') as attach, \
             mock.patch.object(term_vt, '_retry_with_fork') as fork:
            t = threading.Thread(target=term_vt._resume_backstop, args=(pt, SID, False, 80, 24, True))
            t.start()
            self.assertTrue(_wait_for(lambda: bool(pt.raw_queues)))
            with pt.lock:
                queues = list(pt.raw_queues)
            for q in queues:
                q.put(('Session ' + SID + ' is running as a background session (' + SHORT + '). Run `claude attach ' + SHORT + '` to open it, or `claude stop ' + SHORT + '` first to resume it here.').encode())
            pt.done, pt.rc = True, 1
            t.join(timeout=term_vt.BACKSTOP_WINDOW + 2)
        self.assertFalse(t.is_alive())
        attach.assert_not_called()
        fork.assert_not_called()
        self.assertIn('could not resume', pt.notice)

    def test_job_short_derived_from_matching_state(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(config, 'JOBS_DIR', root):
            os.mkdir(os.path.join(root, SHORT))
            with open(os.path.join(root, SHORT, 'state.json'), 'w') as f:
                json.dump({'sessionId': SID}, f)
            self.assertEqual(claude.job_short(SID), SHORT)
            self.assertEqual(claude.job_short('unrelated'), '')


class TestMcpReloadRoute(_ServerCase):
    def req(self, body, headers=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        data = json.dumps(body).encode()
        h = {'Content-Type': 'application/json', 'Content-Length': str(len(data))}
        h.update(headers or {})
        conn.request('POST', '/api/session/mcp-reload', data, h)
        res = conn.getresponse()
        out = res.status, json.loads(res.read())
        conn.close()
        return out

    def test_route_short_ignored_and_guards(self):
        start = mock.Mock(return_value=(202, {'started': True}))
        with mock.patch.object(server, 'mcp_reload_start', start), mock.patch.object(config, 'AUTH', ''):
            status, _ = self.req({'session': SID, 'confirm': True, 'short': 'badbeef'})
            self.assertEqual(status, 202)
            start.assert_called_once_with(SID, True)
            start.reset_mock()
            self.assertEqual(self.req({'session': SID}, {'X-Forwarded-For': '1.2.3.4'})[0], 403)
            self.assertEqual(self.req({'session': SID}, {'Origin': 'http://evil.invalid'})[0], 403)
            with mock.patch.object(server.Handler, '_readonly', return_value=True):
                self.assertEqual(self.req({'session': SID})[0], 403)
            start.assert_not_called()

    def test_page_wires_both_views(self):
        page = build_page()
        self.assertIn('window.renderMcpReload=renderMcpReload', page)
        self.assertIn('window.renderMcpChip(qs(node, ".crd-mcp-slot"), session)', page)
        self.assertIn('/api/session/mcp-reload', page)

if __name__ == '__main__':
    unittest.main()
