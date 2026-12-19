"""End-to-end indexed search parity, coverage and response metadata."""
import http.client
import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from aitracker import config, registry, server, tindex, usage_acc
from aitracker.providers.claude import ClaudeProvider, search_sessions, _session_meta
from aitracker.providers.auggie import AuggieProvider, search_auggie
from aitracker.providers.augment_ext import AugmentVscodeProvider


class SearchIndexIntegration(unittest.TestCase):
    def setUp(self):
        if not tindex.available()[0]:
            self.skipTest('trigram index unavailable')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = self.tmp.name
        self.projects = os.path.join(root, 'projects')
        self.auggie = os.path.join(root, 'auggie')
        self.workspace = os.path.join(root, 'workspace')
        os.makedirs(os.path.join(self.projects, 'project'))
        os.makedirs(self.auggie)
        os.makedirs(self.workspace)
        self.providers = [ClaudeProvider(), AuggieProvider(), AugmentVscodeProvider()]
        for name, value in {'PROJECTS': self.projects, 'AUGMENT_DIR': os.path.join(root, 'augment'),
                            'AUGGIE_SESSIONS': self.auggie, 'VSCODE_WS_ROOT': self.workspace,
                            'INDEX_DB': os.path.join(root, 'index.db'),
                            'HIDDEN_FILE': os.path.join(root, 'hidden.json'),
                            'TITLES_FILE': os.path.join(root, 'titles.json')}.items():
            p = mock.patch.object(config, name, value)
            p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(registry, 'PROVIDERS', self.providers)
        p.start(); self.addCleanup(p.stop)

    def claude_file(self, name, text, age=0):
        path = os.path.join(self.projects, 'project', name + '.jsonl')
        with open(path, 'w') as f:
            f.write(json.dumps({'type': 'user', 'message': {'role': 'user', 'content': text}}) + '\n')
        now = time.time() - age
        os.utime(path, (now, now))
        return path

    def build(self, budget=50 << 20):
        for _ in range(20):
            state = tindex.sweep(budget_bytes=budget)
            if state['state'] == 'ready':
                return
        self.fail('index did not finish building')

    def test_index_and_scan_return_same_results_including_dynamic_titles(self):
        self.claude_file('claude-id', 'alpha omega')
        with open(os.path.join(self.auggie, 'auggie-id.json'), 'w') as f:
            json.dump({'sessionId': 'auggie-id', 'customTitle': 'Auggie title',
                       'chatHistory': [{'exchange': {'request_message': 'alpha', 'response_text': 'omega'}}]}, f)
        ws = os.path.join(self.workspace, 'ws')
        tasks = os.path.join(ws, 'Augment.vscode-augment', 'augment-user-assets', 'task-storage', 'tasks')
        os.makedirs(tasks)
        with open(os.path.join(ws, 'workspace.json'), 'w') as f:
            json.dump({'folder': 'file:///fixture/folderfox'}, f)
        with open(os.path.join(tasks, 'task.json'), 'w') as f:
            json.dump({'uuid': 'task', 'name': 'Current Task List', 'description': 'alpha omega'}, f)
        with open(config.TITLES_FILE, 'w') as f:
            json.dump({'claude-id': 'renamedfox', 'auggie:auggie-id': 'renamedfox'}, f)
        self.build()
        for query in ('alpha', 'omega', 'alpha omega', 'omega alpha', 'folderfox alpha',
                      'renamedfox', 'renamedfox alpha', 'ab', 'a', 'café', 'nomatch'):
            with self.subTest(query=query):
                with tindex.search_report() as report:
                    indexed = registry.search_all(query)
                indexable = all(len(term) >= 3 and term.isascii() for term in query.split())
                self.assertEqual(indexable, report['used'])
                self.assertEqual(not indexable, report['scan'])
                with mock.patch.object(tindex, 'shortlist', return_value=None):
                    scanned = registry.search_all(query)
                self.assertEqual(indexed, scanned)
        self.assertIn('augment-vscode:ws:task', [x['id'] for x in registry.search_all('folderfox alpha')])

    def test_http_stale_transcript_scans_only_candidates(self):
        self.claude_file('old-match', 'alpha')
        changed = self.claude_file('growing', 'before')
        untouched = [self.claude_file('untouched-%d' % i, 'other') for i in range(3)]
        self.build()
        # Session metadata is normally cached by the list; cold-cache title checks
        # still read metadata from unmatched files even with an indexed shortlist.
        for path in untouched:
            _session_meta(path)
        with open(changed, 'a') as f:
            f.write(json.dumps({'type': 'user', 'message': {'role': 'user', 'content': 'alpha'}}) + '\n')
        srv = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        real_open = open
        reads = []
        def tracked_open(path, *args, **kwargs):
            if str(path) in untouched:
                reads.append(str(path))
            return real_open(path, *args, **kwargs)
        with mock.patch.object(registry, 'PROVIDERS', [self.providers[0]]), \
             mock.patch('builtins.open', side_effect=tracked_open):
            c = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=30)
            c.request('GET', '/api/search?q=alpha')
            response = c.getresponse()
            rows, header = json.loads(response.read()), response.getheader('X-Search-Index')
            c.close()
        self.assertEqual({'old-match', 'growing'}, {row['id'] for row in rows})
        self.assertEqual([], reads)
        self.assertEqual('used:hybrid', header)

    def test_changed_and_new_auggie_sessions_are_direct_candidates(self):
        path = os.path.join(self.auggie, 'old.json')
        with open(path, 'w') as f:
            json.dump({'sessionId': 'old', 'chatHistory': []}, f)
        self.build()
        for name in ('old', 'new'):
            with open(os.path.join(self.auggie, name + '.json'), 'w') as f:
                json.dump({'sessionId': name, 'chatHistory': [
                    {'exchange': {'request_message': 'alpha'}}]}, f)
        with tindex.search_report() as report:
            rows = search_auggie('alpha')
        self.assertEqual({'auggie:old', 'auggie:new'}, {row['id'] for row in rows})
        self.assertTrue(report.get('hybrid'))
        self.assertTrue(report['used'])
        self.assertFalse(report['scan'])

    def test_changed_extension_task_matches_multiword_query(self):
        ws = os.path.join(self.workspace, 'ws')
        tasks = os.path.join(ws, 'Augment.vscode-augment', 'augment-user-assets', 'task-storage', 'tasks')
        os.makedirs(tasks)
        path = os.path.join(tasks, 'task.json')
        with open(path, 'w') as f:
            json.dump({'uuid': 'task', 'name': 'ordinary', 'description': 'before'}, f)
        self.build()
        with open(path, 'w') as f:
            json.dump({'uuid': 'task', 'name': 'ordinary', 'description': 'alpha omega'}, f)
        with tindex.search_report() as report:
            rows = self.providers[2].search('alpha omega')
        self.assertEqual(['augment-vscode:ws:task'], [row['id'] for row in rows])
        self.assertTrue(report.get('hybrid'))
        self.assertFalse(report['scan'])

    def test_duplicate_claude_ids_do_not_block_index_or_usage(self):
        first = self.claude_file('duplicate', 'firstuniqueneedle')
        unique = self.claude_file('unique', 'uniqueneedle')
        project2 = os.path.join(self.projects, 'other')
        os.mkdir(project2)
        second = os.path.join(project2, 'duplicate.jsonl')
        for path, text, count in ((first, 'firstuniqueneedle', 10),
                                  (second, 'seconduniqueneedle', 20),
                                  (unique, 'uniqueneedle', 30)):
            with open(path, 'w') as f:
                f.write(json.dumps({'type': 'user', 'message': {'role': 'user', 'content': text}}) + '\n')
                f.write(json.dumps({'type': 'assistant', 'timestamp': '2026-07-13T12:00:00Z',
                                    'message': {'id': 'same-message', 'model': 'claude-opus-4-5',
                                                'usage': {'input_tokens': count, 'output_tokens': 1}}}) + '\n')
        with open(os.path.join(self.auggie, 'auggie-id.json'), 'w') as f:
            json.dump({'sessionId': 'auggie-id', 'chatHistory': [
                {'exchange': {'request_message': 'auggieunique'}}]}, f)
        self.build()
        self.assertEqual({'duplicate'}, tindex.shortlist('', ['doesnotoccur']))
        self.assertEqual({'duplicate', 'unique'}, tindex.shortlist('', ['uniqueneedle']))
        with tindex.sqlite3.connect(config.INDEX_DB) as db:
            self.assertEqual((1,), db.execute('SELECT complete FROM docs WHERE sid=?', ('unique',)).fetchone())
        for query in ('firstuniqueneedle', 'seconduniqueneedle'):
            self.assertEqual(['duplicate'], [row['id'] for row in registry.search_all(query)])
        os.utime(first, (1, 1)); os.utime(second, (2, 2))
        with mock.patch.object(tindex, 'shortlist', return_value=None):
            for query in ('firstuniqueneedle', 'seconduniqueneedle'):
                self.assertEqual(['duplicate'], [r['id'] for r in search_sessions(query, limit=1)])
        for _ in range(10):
            state = usage_acc.sweep()
            if state['state'] == 'ready':
                break
        self.assertEqual('ready', state['state'])
        with usage_acc._transaction() as db:
            self.assertEqual([('duplicate', 10), ('duplicate', 20), ('unique', 30)],
                             db.execute('SELECT u.sid, m.uncached FROM ucur u JOIN minute m ON u.doc=m.doc '
                                        'WHERE u.provider=? ORDER BY u.sid, m.uncached', ('',)).fetchall())
            self.assertEqual(3, db.execute('SELECT COUNT(DISTINCT doc) FROM ucur WHERE provider=?', ('',)).fetchone()[0])
            self.assertEqual(1, db.execute('SELECT COUNT(*) FROM ucur WHERE provider=?', ('auggie:',)).fetchone()[0])
        self.assertEqual('', usage_acc.rollups(0, time.time())['note'])

    def test_server_starts_index_independently_of_terminal_loader(self):
        srv = mock.Mock()
        srv.server_address = ('127.0.0.1', 12345)
        with mock.patch.object(server, 'bind', return_value=srv), \
             mock.patch.object(server, 'secure_config_file'), \
             mock.patch.object(server, '_load_json', return_value={}), \
             mock.patch.object(config, 'apply_overrides'), \
             mock.patch.object(config, 'BIND_HOST', config.BIND_HOST), \
             mock.patch.object(config, 'BIND_PORT', config.BIND_PORT), \
             mock.patch.object(config, 'SERVICE', config.SERVICE), \
             mock.patch.object(server.signal, 'signal'), \
             mock.patch.object(server, 'publish_endpoint'), \
             mock.patch.object(server, 'start_worker'), \
             mock.patch.object(server.tunnel, 'autostart'), \
             mock.patch.object(server.tunnel, 'status', return_value={'on': False}), \
             mock.patch.object(tindex, 'start') as start, \
             mock.patch('builtins.print'), \
             mock.patch.dict(os.environ, {'TRACKER_SCHEDULER_AUTOINSTALL': '0'}):
            server.run(host='127.0.0.1', port=12345, open_browser=False)
        start.assert_called_once_with()
        srv.serve_forever.assert_called_once_with()

    def test_http_index_search_serves_claude_and_auggie(self):
        self.claude_file('claude-id', 'alpha')
        with open(os.path.join(self.auggie, 'auggie-id.json'), 'w') as f:
            json.dump({'sessionId': 'auggie-id', 'chatHistory': [
                {'exchange': {'request_message': 'alpha'}}]}, f)
        self.build()
        srv = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        c = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=30)
        c.request('GET', '/api/search?q=alpha')
        response = c.getresponse()
        rows = json.loads(response.read())
        index_header = response.getheader('X-Search-Index')
        c.close()
        self.assertEqual('used', index_header)
        self.assertEqual({'claude-id', 'auggie:auggie-id'}, {row['id'] for row in rows})

    def test_older_than_500_found_and_oversized_record_scanned(self):
        large = self.claude_file('old', 'oversizedneedle ' + 'x' * 500, age=1000)
        for i in range(520):
            self.claude_file('new-%03d' % i, 'alpha', age=100-i/1000)
        with mock.patch.object(registry, 'PROVIDERS', [self.providers[0]]):
            with mock.patch.object(tindex, 'shortlist', return_value=None):
                self.assertNotIn('old', [x['id'] for x in registry.search_all('oversizedneedle')])
            for _ in range(600):
                tindex.sweep(budget_bytes=120)
                candidates = tindex.shortlist('', ['oversizedneedle'])
                if candidates is not None:
                    break
            self.assertIsNotNone(candidates)
            self.assertIn('old', candidates)
            self.assertIn('old', [x['id'] for x in registry.search_all('oversizedneedle')])
            self.assertTrue(os.path.exists(large))

    def test_oversized_extension_task_scans_by_file_not_changed_uuid(self):
        ws = os.path.join(self.workspace, 'ws')
        tasks = os.path.join(ws, 'Augment.vscode-augment', 'augment-user-assets', 'task-storage', 'tasks')
        os.makedirs(tasks)
        with open(os.path.join(tasks, 'filename.json'), 'w') as f:
            json.dump({'uuid': 'actual-id', 'name': 'ordinary',
                       'description': 'oversizedneedle ' + 'x' * 500}, f)
        with mock.patch.object(registry, 'PROVIDERS', [self.providers[2]]):
            for _ in range(5):
                tindex.sweep(budget_bytes=120)
                candidates = tindex.shortlist('augment-vscode:', ['oversizedneedle'])
                if candidates is not None:
                    break
            self.assertEqual({'augment-vscode:ws:filename'}, candidates)
            self.assertEqual(['augment-vscode:ws:actual-id'],
                             [r['id'] for r in registry.search_all('oversizedneedle')])

    def test_small_mismatched_ids_are_scanned_without_blocking_other_documents(self):
        ws = os.path.join(self.workspace, 'ws')
        tasks = os.path.join(ws, 'Augment.vscode-augment', 'augment-user-assets', 'task-storage', 'tasks')
        os.makedirs(tasks)
        with open(os.path.join(tasks, 'filename.json'), 'w') as f:
            json.dump({'uuid': 'actual-id', 'name': 'ordinary', 'description': 'alpha'}, f)
        with open(os.path.join(self.auggie, 'filename.json'), 'w') as f:
            json.dump({'sessionId': 'actual-id', 'chatHistory': [
                {'exchange': {'request_message': 'alpha'}}]}, f)
        self.build()
        self.assertEqual({'auggie:actual-id', 'augment-vscode:ws:actual-id'},
                         {r['id'] for r in registry.search_all('alpha')})

    def test_failed_provider_is_not_reported_as_fully_indexed(self):
        class Good:
            def available(self): return True
            def search(self, q):
                tindex.note_search(True)
                return []
        class Broken:
            def available(self): return True
            def search(self, q): raise ValueError('broken provider')
        with mock.patch.object(registry, 'PROVIDERS', [Good(), Broken()]):
            with tindex.search_report() as report:
                self.assertEqual([], registry.search_all('alpha'))
            self.assertTrue(report['used'])
            self.assertTrue(report['scan'])

    def test_auggie_scan_fallback_prefers_newest_file(self):
        paths = []
        for name in ('old', 'new'):
            path = os.path.join(self.auggie, name + '.json')
            with open(path, 'w') as f:
                json.dump({'sessionId': name, 'chatHistory': [{'exchange': {'request_message': 'alpha'}}]}, f)
            paths.append(path)
        os.utime(paths[0], (1000, 1000))
        os.utime(paths[1], (2000, 2000))
        with mock.patch('aitracker.providers.auggie.glob.glob', return_value=paths), \
             mock.patch.object(tindex, 'shortlist', return_value=None):
            self.assertEqual(['auggie:new'], [r['id'] for r in search_auggie('alpha', limit=1)])

    def test_http_truncation_header_preserves_array_body(self):
        for i in range(2001):
            self.claude_file('c-%04d' % i, 'alpha')
        ids = {'c-%04d' % i for i in range(2001)}
        srv = server.Server(('127.0.0.1', 0), server.Handler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        with mock.patch.object(registry, 'PROVIDERS', [self.providers[0]]), \
             mock.patch.object(tindex, 'shortlist', return_value=ids):
            c = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=60)
            c.request('GET', '/api/search?q=alpha')
            r = c.getresponse(); data = json.loads(r.read()); header = r.getheader('X-Search-Truncated')
            index_header = r.getheader('X-Search-Index')
            c.close()
            self.assertEqual('used', index_header)
            self.assertEqual('1', header)
            self.assertIsInstance(data, list)
            self.assertEqual(2000, len(data))
            ids.remove('c-0000')
            with open(config.TITLES_FILE, 'w') as f:
                json.dump({'c-0000': 'not matching'}, f)
            c = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=60)
            c.request('GET', '/api/search?q=alpha')
            r = c.getresponse(); data = json.loads(r.read()); header = r.getheader('X-Search-Truncated')
            c.close()
            self.assertIsNone(header)
            self.assertIsInstance(data, list)
            with mock.patch.object(tindex, 'shortlist', return_value=None):
                c = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=60)
                c.request('GET', '/api/search?q=alpha')
                r = c.getresponse(); data = json.loads(r.read()); index_header = r.getheader('X-Search-Index')
                c.close()
                self.assertEqual('scan:incomplete', index_header)
                self.assertIsInstance(data, list)


if __name__ == '__main__':
    unittest.main()
