"""End-to-end indexed search parity, coverage and response metadata."""
import contextlib
import http.client
import io
import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from aitracker import config, health, registry, server, tindex, usage_acc
from aitracker.providers.claude import ClaudeProvider, search_sessions, _planned_bytes, _session_meta
from aitracker.providers.auggie import AuggieProvider, search_auggie
from aitracker.providers.augment_ext import AugmentVscodeProvider


def no_index():
    """Force every provider onto the scan: Claude asks plan(), the others shortlist()."""
    return mock.patch.multiple(tindex, shortlist=mock.Mock(return_value=None), plan=mock.Mock(return_value=None))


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
                with no_index():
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
        with no_index():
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
        for service in (False, True):        # a shell or in-app restart, and the background service
            with self.subTest(service=service):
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
                    server.run(host='127.0.0.1', port=12345, open_browser=False, service=service)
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
            with no_index():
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
             mock.patch.object(tindex, 'plan', return_value=tindex.SearchPlan(ids, {})):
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
            with no_index():
                c = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=60)
                c.request('GET', '/api/search?q=alpha')
                r = c.getresponse(); data = json.loads(r.read()); index_header = r.getheader('X-Search-Index')
                c.close()
                self.assertEqual('scan:incomplete', index_header)
                self.assertIsInstance(data, list)

    @staticmethod
    def record(text, role='user'):
        content = text if role == 'user' else [{'type': 'text', 'text': text}]
        return json.dumps({'type': role, 'message': {'role': role, 'content': content}}, ensure_ascii=False) + '\n'

    def append(self, path, *records):
        with open(path, 'a', encoding='utf-8') as f:
            f.writelines(records)

    def whole_file(self, query):
        with mock.patch.dict(os.environ, {'TRACKER_SEARCH_LINE_READS': '0'}):
            return search_sessions(query)

    def line_reads(self, query):
        """(rows, stderr) of a search that may use line reads."""
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rows = search_sessions(query)
        return rows, err.getvalue()

    def between_plan_and_read(self, change):
        """Run change() right after the search has its read plan."""
        real = tindex.plan
        def plan(*args):
            result = real(*args)
            change()
            return result
        return mock.patch.object(tindex, 'plan', plan)

    def test_search_reads_only_matched_lines_and_tail(self):
        big = self.claude_file('big', 'filler')
        self.append(big, *[self.record('filler ' + 'x' * 1000)] * 2000, self.record('one alpha'),
                    *[self.record('filler ' + 'x' * 1000)] * 5)
        grown = self.claude_file('grown', 'before')
        self.append(grown, *[self.record('filler ' + 'x' * 1000)] * 300)
        self.build()
        self.append(grown, self.record('alpha tail'))
        expected = self.whole_file('alpha')
        for path in (big, grown):
            _session_meta(path)                          # its own bounded reads are not the search's
        opened, read = [], []
        real_open, real_pread = open, os.pread
        def tracked_open(path, *args, **kwargs):
            opened.append(str(path))
            return real_open(path, *args, **kwargs)
        def tracked_pread(*args):
            data = real_pread(*args)
            read.append(len(data))
            return data
        with mock.patch('builtins.open', side_effect=tracked_open), mock.patch.object(os, 'pread', tracked_pread):
            rows, err = self.line_reads('alpha')
        self.assertEqual({'big', 'grown'}, {r['id'] for r in rows})
        self.assertEqual((expected, ''), (rows, err))
        self.assertEqual([], [p for p in opened if p in (big, grown)])
        self.assertLess(sum(read), 1024)

    def test_indexed_line_reads_equal_full_scan(self):
        path = self.claude_file('mixed', 'nothing here')
        self.append(path,
                    self.record('assistant alpha before the user, alpha', 'assistant'),
                    self.record('user says alpha omega'),
                    json.dumps({'type': 'assistant', 'message': {'role': 'assistant', 'content': [
                        {'type': 'text', 'text': 'omega café'},
                        {'type': 'tool_use', 'input': {'command': 'grep alpha', 'description': 'omega search'}}]}}) + '\n',
                    self.record('split\u2028alpha omega'),
                    json.dumps({'type': 'user', 'message': {'role': 'user', 'content': 'cut \ud83d alpha'}}) + '\n',
                    json.dumps({'type': 'user', 'message': {'role': 'user', 'content': [
                        {'type': 'tool_result', 'content': 'outputonly alpha'}]}}) + '\n',
                    '{"alpha": broken\n')
        self.append(self.claude_file('titled', 'alpha body only'), self.record('more alpha'))
        self.claude_file('titled-stale', 'before')
        self.claude_file('reply', 'question')
        with open(config.TITLES_FILE, 'w') as f:
            json.dump({'titled': 'alpha omega title', 'titled-stale': 'alpha omega title'}, f)
        self.build()
        self.append(path, self.record('tail alpha omega'))
        self.append(os.path.join(self.projects, 'project', 'titled-stale.jsonl'), self.record('late omega'))
        for query in ('alpha', 'omega', 'alpha omega', 'omega alpha', 'user says', 'grep alpha', 'outputonly',
                      'alpha outputonly', 'search', 'cut', 'title', 'nomatch', 'ai', 'café', 'alpha  omega',
                      'he alpha', 'omega café', 'zz alpha'):
            with self.subTest(query=query):
                rows, err = self.line_reads(query)
                self.assertEqual((self.whole_file(query), ''), (rows, err))
                with no_index():
                    self.assertEqual(search_sessions(query), rows)
        plan = tindex.plan('', ['alpha'])
        self.assertIn('mixed', plan.reads)               # the comparison above did use line reads
        self.assertTrue(plan.reads['mixed'].lines)

    def test_rewritten_prefix_falls_back_to_full_read(self):
        path = self.claude_file('rewritten', 'padding padding')
        self.append(path, self.record('alpha old'))
        self.build()
        with open(path, 'r+b') as f:                     # same inode, longer, lines shifted
            f.write((self.record('alpha') + self.record('alpha new, rewritten in place')
                     + self.record('padding ' * 10)).encode())
        rows, err = self.line_reads('alpha')
        self.assertEqual(self.whole_file('alpha'), rows)
        self.assertEqual(2, rows[0]['matches'])
        self.assertEqual(1, err.count('search: position guard failed sid=rewritte '))

    def test_planned_bytes_rejects_every_position_off_a_line_boundary(self):
        path = os.path.join(self.tmp.name, 'lines')
        with open(path, 'wb') as f:
            f.write(b'one\ntwo\nthree\ntail')
        st = os.stat(path)
        ino = st.st_ino
        def read(lines, tail=14, ino=ino):
            return _planned_bytes(path, tindex.ReadPlan(tuple(lines), tail, ino, st.st_size, st.st_mtime_ns))
        self.assertEqual(b'one\ntwo\ntail', read([(0, 4), (4, 4)]))
        self.assertEqual(b'two\ntail', read([(4, 4)]))
        self.assertEqual(b'tail', read([]))
        for what, args in {'starts mid-line': ([(5, 3)],), 'ends mid-line': ([(4, 3)],),
                           'spans two lines': ([(4, 10)],), 'second of a run': ([(0, 4), (4, 3)],),
                           'tail mid-line': ([], 9), 'past EOF': ([], 99), 'other file': ([], 14, ino + 1)}.items():
            with self.subTest(what=what), self.assertRaises((ValueError, OSError)):
                read(*args)

    def test_replaced_file_between_plan_and_read_falls_back(self):
        path = self.claude_file('swapped', 'alpha first')
        self.append(path, self.record('other text'))
        self.build()
        def replace():
            with open(path + '.new', 'w') as f:          # same line lengths, new inode
                f.write(self.record('alpha again') + self.record('alpha text'))
            os.replace(path + '.new', path)
        with self.between_plan_and_read(replace):
            rows, err = self.line_reads('alpha')
        self.assertEqual(2, rows[0]['matches'])
        self.assertEqual(self.whole_file('alpha'), rows)
        self.assertIn('position guard failed', err)

    def test_corrupt_position_reads_only_that_file_whole(self):
        for name in ('damaged', 'intact'):
            self.append(self.claude_file(name, 'title'), self.record('alpha beta'))
        self.build()
        with no_index():
            expected = search_sessions('alpha')
        for pos, length in ((-(1 << 63), 5), (0, 0), (5, -5), (0, 1 << 40), (0.5, 5), ('x', 5)):
            with self.subTest(pos=pos, length=length):
                with contextlib.closing(tindex.sqlite3.connect(config.INDEX_DB)) as db, db:
                    doc = db.execute("SELECT id FROM docs WHERE sid='damaged'").fetchone()[0]
                    row = db.execute('INSERT INTO chunk(doc,pos,len) VALUES(?,?,?)', (doc, pos, length)).lastrowid
                    db.execute("INSERT INTO fts(rowid,body) VALUES(?,'alpha')", (row,))
                self.assertEqual((expected, ''), self.line_reads('alpha'))
                self.assertEqual({'intact'}, set(tindex.plan('', ['alpha']).reads))
                with contextlib.closing(tindex.sqlite3.connect(config.INDEX_DB)) as db, db:
                    db.execute('DELETE FROM fts WHERE rowid=?', (row,))
                    db.execute('DELETE FROM chunk WHERE rowid=?', (row,))

    def test_shrunk_partly_indexed_file_is_not_trusted(self):
        path = self.claude_file('shrunk', 'title')
        self.append(path, self.record('bravo'))
        prefix = os.path.getsize(path)
        self.append(path, *[self.record('filler')] * 3)
        self.assertEqual('building', tindex.sweep(budget_bytes=prefix)['state'])
        with open(path, 'r+b') as f:                     # still longer than the indexed prefix
            f.write((self.record('title') + self.record('alpha') + self.record('filler')).encode())
            f.truncate()
        self.assertGreater(os.path.getsize(path), prefix)
        for when in ('before the sweep', 'after it'):
            for query in ('alpha', 'bravo'):
                with self.subTest(when=when, query=query):
                    with no_index():
                        expected = search_sessions(query)
                    self.assertEqual((expected, ''), self.line_reads(query))
            self.build()

    def test_same_size_rewrite_between_plan_and_read_falls_back(self):
        path = self.claude_file('rewritten', 'title')
        self.append(path, self.record('alpha first'), self.record('bravo more'))
        self.build()
        before = os.stat(path)
        def rewrite():
            with open(path, 'r+b') as f:                 # same inode, same length
                f.write((self.record('title') + self.record('alpha first') + self.record('alpha more')).encode())
        with self.between_plan_and_read(rewrite):
            rows, err = self.line_reads('alpha')
        after = os.stat(path)
        self.assertEqual((before.st_ino, before.st_size), (after.st_ino, after.st_size))
        self.assertEqual(2, rows[0]['matches'])
        self.assertEqual(self.whole_file('alpha'), rows)
        self.assertEqual(1, err.count('position guard failed'))

    def test_append_between_plan_and_read_is_included(self):
        path = self.claude_file('growing', 'alpha first')
        self.build()
        with self.between_plan_and_read(lambda: self.append(path, self.record('alpha second'))):
            rows, err = self.line_reads('alpha')
        self.assertEqual((2, ''), (rows[0]['matches'], err))
        self.assertEqual(self.whole_file('alpha'), rows)

    def test_truncated_file_between_plan_and_read_falls_back(self):
        path = self.claude_file('cut-short', 'alpha first')
        size = os.path.getsize(path)
        self.append(path, self.record('alpha second'))
        self.build()
        with self.between_plan_and_read(lambda: os.truncate(path, size)):
            rows, _ = self.line_reads('alpha')
        self.assertEqual(1, rows[0]['matches'])

    def test_rewrite_plus_append_before_sweep(self):
        # The index trusts transcripts to be append-only, as the sweep always has. A same-length
        # rewrite hidden behind an append is the accepted limit; the kill switch reads it all.
        path = self.claude_file('trusted', 'title')
        self.append(path, self.record('bravo'))
        self.build()
        with open(path, 'r+b') as f:
            f.write((self.record('title') + self.record('alpha')).encode())
        self.append(path, self.record('other'))
        self.assertEqual(['trusted'], [r['id'] for r in self.whole_file('alpha')])
        self.assertEqual(([], ''), self.line_reads('alpha'))

    def serve(self):
        srv = server.Server(('127.0.0.1', 0), server.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

        def search(q='alpha'):
            with contextlib.closing(http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=30)) as c:
                c.request('GET', '/api/search?q=' + q)
                r = c.getresponse()
                body = json.loads(r.read())
                self.assertEqual(200, r.status)
                return r.getheader('X-Search-Index'), sorted(row['id'] for row in body)
        return search

    def index_row(self):
        with mock.patch.object(health, '_CACHE', {'at': 0.0, 'value': None}):
            return next(r for r in health.checks() if r['id'] == 'index')

    def test_fresh_install_answers_by_scan_then_warms_without_restart(self):
        self.claude_file('one', 'alpha')
        self.assertFalse(os.path.exists(config.INDEX_DB))
        search = self.serve()
        self.assertEqual(('scan:incomplete', ['one']), search())
        self.build()
        self.assertEqual(('used', ['one']), search())

    def test_upgrade_from_v1_keeps_usage_rows_searches_correctly_and_shows_progress(self):
        for i in range(2):
            path = self.claude_file('s%d' % i, 'alpha')
            self.append(path, json.dumps({
                'type': 'assistant', 'timestamp': '2026-12-20T10:00:00Z',
                'message': {'id': 'm%d' % i, 'role': 'assistant', 'model': 'claude-opus-4-5',
                            'content': [{'type': 'text', 'text': 'omega'}],
                            'usage': {'input_tokens': 10 + i, 'output_tokens': 5}}}) + '\n')
        self.build()
        usage_acc.sweep()
        with contextlib.closing(tindex.sqlite3.connect(config.INDEX_DB)) as db, db:   # the version 1 layout
            db.execute('DROP TABLE chunk')
            db.execute('CREATE TABLE chunk (rowid INTEGER PRIMARY KEY, doc INTEGER NOT NULL)')
            db.execute('PRAGMA user_version=1')
        tindex._OURS = None                              # a new process opens it

        def usage():
            with contextlib.closing(tindex.sqlite3.connect(config.INDEX_DB)) as db:
                rows = {t: db.execute('SELECT rowid,* FROM ' + t).fetchall() for t in usage_acc._TABLES}
                rows['meta'] = db.execute("SELECT * FROM cache_meta WHERE key LIKE 'usage%' ORDER BY key").fetchall()
                return rows
        before = usage()
        self.assertEqual((2, 2), (len(before['minute']), len(before['usage_prices'])))
        search, both = self.serve(), ['s0', 's1']
        self.assertEqual(('scan:incomplete', both), search())
        size = os.path.getsize(os.path.join(self.projects, 'project', 's0.jsonl'))
        self.assertEqual('building', tindex.sweep(budget_bytes=size)['state'])   # one of the two
        self.assertEqual(('used:hybrid', both), search())
        row = self.index_row()
        self.assertEqual(('building', 50), (row['state'], row['progress']['built_pct']))
        self.assertIn('Building: 1 of 2 documents', row['detail'])
        self.build()
        self.assertEqual(('used', both), search())
        self.assertEqual(before, usage())

    def test_unusable_index_still_serves_correct_results(self):
        self.claude_file('one', 'alpha')
        search = self.serve()

        def rebuild():
            for suffix in ('', '-wal', '-shm', '.bad'):
                if os.path.exists(config.INDEX_DB + suffix):
                    os.chmod(config.INDEX_DB + suffix, 0o600)
                    os.remove(config.INDEX_DB + suffix)
            self.build()

        def corrupt():
            with open(config.INDEX_DB, 'wb') as f:
                f.write(b'not a database' * 999)

        def damaged_pages():
            with open(config.INDEX_DB, 'r+b') as f:
                f.seek(4096)
                f.write(b'\xff' * (os.path.getsize(config.INDEX_DB) - 4096))

        def lock():
            db = tindex.sqlite3.connect(config.INDEX_DB, isolation_level=None)
            self.addCleanup(db.close)
            db.execute('PRAGMA locking_mode=EXCLUSIVE')
            db.execute('BEGIN EXCLUSIVE')
            return db.close

        def read_only():
            with contextlib.closing(tindex.sqlite3.connect(config.INDEX_DB)) as db:
                db.execute('PRAGMA user_version=1')      # needs the rebuild it can't have
            os.chmod(config.INDEX_DB, 0o400)

        def no_fts():
            p = mock.patch.object(tindex, '_PROBE', (False, 'fts5 trigram unavailable'))
            p.start()
            return p.stop

        for prepare in (corrupt, damaged_pages, lock, read_only, no_fts):
            with self.subTest(prepare.__name__):
                rebuild()
                self.assertEqual(('used', ['one']), search())
                undo = prepare()
                try:
                    self.assertEqual(('scan:incomplete', ['one']), search())
                    state = tindex.sweep()['state']
                    self.assertEqual(('scan:incomplete', ['one']), search())
                    self.assertEqual('building' if prepare in (corrupt, damaged_pages) else 'unavailable', state)
                finally:
                    if undo:
                        undo()


if __name__ == '__main__':
    unittest.main()
