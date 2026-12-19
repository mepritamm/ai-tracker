"""MCP evidence and secret boundaries across the shared detail seam."""
import http.client
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from aitracker import config, registry, server, util
from aitracker.providers import claude
from aitracker.page import build_page


class TestMcpDrift(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cwd = os.path.join(self.tmp.name, 'project')
        os.mkdir(self.cwd)
        self.projects = os.path.join(self.tmp.name, 'transcripts')
        os.makedirs(os.path.join(self.projects, 'project'))
        self.auggie = os.path.join(self.tmp.name, 'auggie')
        os.mkdir(self.auggie)
        self.cfg = os.path.join(self.tmp.name, 'claude.json')
        for key, value in [('CLAUDE_JSON', self.cfg), ('PROJECTS', self.projects), ('AUGGIE_SESSIONS', self.auggie)]:
            patcher = mock.patch.object(config, key, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.start_patch = mock.patch.object(claude, '_host_start', return_value=123.0)
        self.start_patch.start()
        self.addCleanup(self.start_patch.stop)
        self.secret = 'Bearer SECRET-FIXTURE-TOKEN-123'
        spec = {'type': 'http', 'url': 'https://u:p@example.com:8080/SECRET-FIXTURE-TOKEN-123?token=SECRET-FIXTURE-TOKEN-123#fragment',
                'headers': {'Authorization': self.secret}, 'env': {'KEY': self.secret},
                'headersHelper': self.secret, 'args': [self.secret]}
        with open(self.cfg, 'w') as f:
            json.dump({'mcpServers': {'seen': spec, 'missing': spec, 'disabled': spec},
                       'projects': {self.cwd: {'mcpServers': {'local': spec},
                           'disabledMcpServers': ['disabled'], 'enabledMcpjsonServers': ['approved']}}}, f)
        with open(os.path.join(self.cwd, '.mcp.json'), 'w') as f:
            json.dump({'mcpServers': {'approved': spec, 'unapproved': spec}}, f)
        self.path = os.path.join(self.projects, 'project', 'sid.jsonl')
        rows = [{'type': 'user', 'cwd': self.cwd, 'sessionId': 'sid', 'entrypoint': 'cli', 'message': {'role': 'user', 'content': 'hello'}},
                {'type': 'attachment', 'cwd': '/changed', 'attachment': {'type': 'deferred_tools_delta',
                    'addedNames': ['mcp__seen__read'], 'pendingMcpServers': ['local']}},
                {'type': 'api-request-shape', 'shape': {'tools': [{'name': 'mcp__approved__go'},
                    {'name': 'mcp__claude_ai_connector__go'}]}}]
        with open(self.path, 'w') as f:
            for row in rows:
                f.write(json.dumps(row) + '\n')
        with open(os.path.join(self.auggie, 'a.json'), 'w') as f:
            json.dump({'sessionId': 'a', 'customTitle': 'A', 'chatHistory': []}, f)

    def test_evidence_and_shared_shape(self):
        detail = registry.parse_any('sid')
        m = detail['mcp']
        self.assertTrue(m['stale'])
        self.assertEqual(m['missing'], ['missing'])
        self.assertEqual(m['started'], 123.0)
        self.assertEqual({e['name'] for e in m['configured']}, {'seen', 'missing', 'local', 'approved'})
        self.assertIn('claude_ai_connector', m['loaded'])
        self.assertNotIn('claude_ai_connector', m['missing'])
        self.assertIsNone(registry.parse_any('auggie:a')['mcp'])
        with mock.patch.object(claude, '_host_start', return_value=None):
            self.assertFalse(registry.parse_any('sid')['mcp']['stale'])
        no_evidence = claude.mcp_state({'names': set(), 'cwd0': self.cwd}, 123.0, 'cli')
        self.assertIsNone(no_evidence['loaded'])
        self.assertIsNone(no_evidence['stale'])
        seen = {'names': set(), 'cwd0': ''}
        claude._mcp_evidence({'attachment': {'type': 'deferred_tools_delta',
            'needsAuthMcpServers': ['needs-auth'], 'failedMcpServers': [{'name': 'broken'}]}}, seen)
        claude._mcp_evidence({'attachment': {'type': 'mcp_instructions_delta', 'addedNames': ['with space']}}, seen)
        claude._mcp_evidence({'message': {'content': [{'type': 'tool_use', 'name': 'mcp__called__run'}]}}, seen)
        self.assertEqual(seen['names'], {'needs-auth', 'broken', 'with_space'})
        self.assertIn('mcp__called__run', seen['tools'])
        claude._mcp_evidence({'attachment': {'type': 'deferred_tools_delta', 'addedNames': 5}}, seen)
        page = build_page()
        self.assertIn('function renderMcpChip(host,d)', page)
        self.assertIn('window.renderMcpChip(qs(node, ".crd-mcp-slot"), session)', page)

    def test_labels_evidence_sources_and_renderers(self):
        seen = {'names': {'seen'}, 'cwd0': self.cwd, 'delta': False}
        m = claude.mcp_state(seen, 123, 'cli')
        self.assertIsNone(m['stale'])
        self.assertIn('MCP servers configured but not loaded in this session:', m['label'])
        seen['delta'] = True
        for source in ('claude-desktop', 'sdk-cli', ''):
            m = claude.mcp_state(seen, 123, source)
            self.assertFalse(m['stale'])
            self.assertEqual(m['label'], '')
        for source in ('cli', 'claude-vscode'):
            self.assertTrue(claude.mcp_state(seen, 123, source)['stale'])
        for path in ('aitracker/web/app.js', 'aitracker/web/ext_cr_detail.js'):
            with open(path) as f: source = f.read()
            self.assertIn('renderMcpChip', source)
            self.assertNotIn('MCP config changed since this session started', source)

    def test_transcript_without_delta_is_not_stale(self):
        for entrypoint in ('cli', 'claude-vscode', 'claude-desktop', 'sdk-cli'):
            rows = [{'type': 'user', 'cwd': self.cwd, 'sessionId': 'sid', 'entrypoint': entrypoint,
                     'message': {'role': 'user', 'content': 'hi'}},
                    {'type': 'attachment', 'attachment': {'type': 'mcp_instructions_delta', 'addedNames': ['seen']}}]
            with open(self.path, 'w') as f:
                for row in rows: f.write(json.dumps(row) + '\n')
            with self.subTest(entrypoint=entrypoint):
                state = registry.parse_any('sid')['mcp']
                self.assertFalse(state['stale'])
                if entrypoint in ('cli', 'claude-vscode'):
                    self.assertIn('missing', state['label'])
                else:
                    self.assertEqual(state['label'], '')

    def test_tool_name_longest_configured_prefix(self):
        seen = {'names': set(), 'cwd0': self.cwd}
        claude._mcp_evidence({'attachment': {'type': 'deferred_tools_delta',
            'addedNames': ['mcp__my__srv__x']}}, seen)
        with mock.patch.object(claude, 'mcp_configured', return_value=[{'name': 'my'}, {'name': 'my__srv'}]):
            state = claude.mcp_state(seen, 123, 'cli')
        self.assertEqual(state['missing'], ['my'])
        self.assertIn('my__srv', state['loaded'])

    def test_servers_rows_status_scope(self):
        m = registry.parse_any('sid')['mcp']
        rows = {r['name']: r for r in m['servers']}
        self.assertEqual(set(rows), {'seen', 'approved', 'claude_ai_connector', 'local', 'missing'})
        self.assertEqual((rows['seen']['scope'], rows['seen']['type'], rows['seen']['status']), ('user', 'http', 'active'))
        self.assertEqual((rows['approved']['scope'], rows['approved']['status']), ('project', 'active'))
        self.assertEqual((rows['claude_ai_connector']['scope'], rows['claude_ai_connector']['status']), ('claude.ai', 'active'))
        self.assertEqual((rows['local']['scope'], rows['local']['status']), ('local', 'pending'))
        self.assertEqual(rows['missing']['status'], 'not-loaded')
        self.assertIn('Reload', rows['missing']['note'])
        self.assertEqual((m['count'], m['chip']), (3, 'MCP 3 +1'))
        self.assertIn('3 active', m['summary'])
        self.assertIn('1 configured but not loaded', m['summary'])
        self.assertIn('1 connecting', m['summary'])
        self.assertTrue(all(set(row) == {'name', 'scope', 'type', 'status', 'note'} for row in rows.values()))

    def test_servers_raw_names_disconnect_and_readd(self):
        seen = {'names': set(), 'cwd0': self.cwd}
        claude._mcp_evidence({'attachment': {'type': 'mcp_instructions_delta', 'addedNames': ['claude.ai Gamma', 'plugin:x:y']}}, seen)
        claude._mcp_evidence({'attachment': {'type': 'deferred_tools_delta',
            'addedNames': ['mcp__claude_ai_Gamma__x', 'mcp__gone__t', 'mcp__my__srv__x']}}, seen)
        claude._mcp_evidence({'attachment': {'type': 'deferred_tools_delta',
            'removedNames': ['mcp__gone__t']}}, seen)
        with mock.patch.object(claude, 'mcp_configured', return_value=[{'name': 'my'}, {'name': 'my__srv'}]):
            rows = {r['name']: r for r in claude.mcp_state(seen, 123, 'cli')['servers']}
            self.assertEqual(rows['claude.ai Gamma']['scope'], 'claude.ai')
            self.assertEqual(rows['plugin:x:y']['scope'], 'plugin')
            self.assertEqual(rows['gone']['status'], 'disconnected')
            self.assertEqual(rows['my__srv']['status'], 'active')
            claude._mcp_evidence({'attachment': {'type': 'deferred_tools_delta', 'readdedNames': ['mcp__gone__t']}}, seen)
            rows = {r['name']: r for r in claude.mcp_state(seen, 123, 'cli')['servers']}
            self.assertEqual(rows['gone']['status'], 'active')

    def test_servers_auth_stub_is_needs_auth(self):
        seen = {'names': set(), 'cwd0': self.cwd}
        stubs = ['mcp__plugin_design_figma__authenticate', 'mcp__plugin_design_figma__complete_authentication']
        with mock.patch.object(claude, 'mcp_configured', return_value=[]):
            claude._mcp_evidence({'attachment': {'type': 'deferred_tools_delta',
                'addedNames': stubs + ['mcp__real__run']}}, seen)
            state = claude.mcp_state(seen, 123, 'cli')
            row = next(r for r in state['servers'] if r['name'] == 'plugin_design_figma')
            self.assertEqual(row['status'], 'needs-auth')
            self.assertEqual((state['count'], state['chip']), (1, 'MCP 1'))
            self.assertIn('1 needs sign-in', state['summary'])
            claude._mcp_evidence({'attachment': {'type': 'deferred_tools_delta',
                'removedNames': stubs, 'addedNames': ['mcp__plugin_design_figma__get_file']}}, seen)
            state = claude.mcp_state(seen, 123, 'cli')
            self.assertEqual(next(r for r in state['servers'] if r['name'] == 'plugin_design_figma')['status'], 'active')
            self.assertEqual(state['count'], 2)

    def test_servers_snapshot_disconnect_reconnect(self):
        seen = {'names': set(), 'cwd0': self.cwd}
        configured = [{'name': 'work-knowledge-mcp', 'scope': 'user', 'type': 'stdio'}]
        def delta(**kw):
            claude._mcp_evidence({'attachment': {'type': 'deferred_tools_delta', **kw}}, seen)
        def instruction(**kw):
            claude._mcp_evidence({'attachment': {'type': 'mcp_instructions_delta', **kw}}, seen)
        def state():
            return claude.mcp_state(seen, 123, 'cli')
        def status(name):
            return next(r['status'] for r in state()['servers'] if r['name'] == name)
        with mock.patch.object(claude, 'mcp_configured', return_value=configured):
            delta(pendingMcpServers=['work-knowledge-mcp'])
            delta(addedNames=['mcp__work-knowledge-mcp__run'], pendingMcpServers=[])
            instruction(addedNames=['work-knowledge-mcp'])
            self.assertEqual(status('work-knowledge-mcp'), 'active')
            before = state()
            delta(pendingMcpServers=['work-knowledge-mcp'], removedNames=['mcp__work-knowledge-mcp__run'])
            instruction(removedNames=['work-knowledge-mcp'])
            self.assertEqual(status('work-knowledge-mcp'), 'pending')
            self.assertEqual([state()[k] for k in ('loaded', 'missing', 'stale')],
                             [before[k] for k in ('loaded', 'missing', 'stale')])
            delta(pendingMcpServers=[], readdedNames=['mcp__work-knowledge-mcp__run'])
            instruction(addedNames=['work-knowledge-mcp'])
            self.assertEqual(status('work-knowledge-mcp'), 'active')
            delta(failedMcpServers=[{'name': 'plugin:x:y', 'error': 'ignored'}])
            self.assertEqual(status('plugin:x:y'), 'failed')
            delta(failedMcpServers=[])
            self.assertEqual(status('plugin:x:y'), 'disconnected')
            self.assertNotIn('Reload', next(r['note'] for r in state()['servers'] if r['name'] == 'plugin:x:y'))

    def test_servers_none_without_evidence_or_judgment(self):
        for entry in ('claude-desktop', 'sdk-cli'):
            state = claude.mcp_state({'names': {'seen'}, 'cwd0': self.cwd}, 123, entry)
            self.assertIsNone(state['servers'])
            self.assertEqual(state['chip'], '')
        state = claude.mcp_state({'names': set(), 'cwd0': self.cwd}, 123, 'cli')
        self.assertIsNone(state['servers'])
        self.assertEqual(state['count'], 0)
        self.assertIsNone(registry.parse_any('auggie:a')['mcp'])

    def test_nonregular_symlink_and_nul_paths(self):
        path = os.path.join(self.cwd, '.mcp.json')
        os.unlink(path)
        os.mkfifo(path)
        result = []
        thread = threading.Thread(target=lambda: result.append(claude._mcp_json(path, 1024)), daemon=True)
        with mock.patch.object(claude.json, 'loads', wraps=json.loads) as loads:
            thread.start(); thread.join(1)
            self.assertFalse(thread.is_alive(), 'FIFO blocked the reader')
            self.assertEqual(result, [{}])
            loads.assert_not_called()
        self.assertIn('seen', {e['name'] for e in claude.mcp_configured(self.cwd)})
        target = os.path.join(self.tmp.name, 'target.json')
        with open(target, 'w') as f: json.dump({'visible': True}, f)
        os.unlink(path); os.symlink(target, path)
        self.assertEqual(claude._mcp_json(path, 1024), {})
        self.assertTrue(claude.mcp_configured('bad\0cwd'))

    def test_secret_absent_from_detail_cache_and_http(self):
        detail = registry.parse_any('sid')
        self.assertNotIn(self.secret, repr(detail))
        self.assertNotIn('SECRET-FIXTURE-TOKEN-123', repr(claude._mcp_cfg_pass(self.cfg)))
        self.assertTrue(all('url' not in item for item in detail['mcp']['configured']))
        self.assertNotIn('SECRET-FIXTURE-TOKEN-123', repr(detail))
        cache = util._PASS_CACHE.get(('claude.mcp-config', self.cfg))
        self.assertIsNotNone(cache)
        self.assertNotIn(b'SECRET-FIXTURE-TOKEN-123', cache[1])
        srv = server.Server(('127.0.0.1', 0), server.Handler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            conn = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=5)
            conn.request('GET', '/api/session?id=sid')
            response = conn.getresponse()
            body = response.read()
            conn.close()
            self.assertEqual(response.status, 200)
            payload = json.loads(body)['mcp']
            self.assertEqual(payload['missing'], ['missing'])
            self.assertTrue(all('url' not in entry for entry in payload['configured']))
            self.assertTrue(payload['servers'])
            self.assertTrue(all(set(row) <= {'name', 'scope', 'type', 'status', 'note'} for row in payload['servers']))
            self.assertNotIn(b'SECRET-FIXTURE-TOKEN-123', body)
        finally:
            srv.shutdown()
            srv.server_close()
            thread.join()
