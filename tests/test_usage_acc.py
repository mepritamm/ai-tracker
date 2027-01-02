"""Usage rollups: plain SQLite availability, incremental dedup and pricing."""
import os
import tempfile
import time
import json
import unittest
from unittest import mock

from bob import config, models, registry, store, tindex, usage_acc, util
from bob.providers.claude import ClaudeProvider
from bob.providers.auggie import AuggieProvider
from tests.test_agent_cache import _asst, _tu, _res


def _use(tid, name, ts, inp=None):
    return {"type": "assistant", "timestamp": ts,
            "message": {"role": "assistant", "content": [
                {"type": "tool_use", "id": tid, "name": name, "input": inp or {}}]}}


@unittest.skipUnless(usage_acc.sqlite3 is not None, 'SQLite unavailable')
class UsageAccumulatorTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, 'index.db')
        p = mock.patch.object(config, 'INDEX_DB', self.db)
        p.start(); self.addCleanup(p.stop)

    def test_duplicate_session_ids_both_accumulate(self):
        projects = os.path.join(self.tmp.name, 'projects')
        for folder, sid, tokens in (('one', 'duplicate', 10), ('two', 'duplicate', 20),
                                    ('one', 'unique', 30)):
            directory = os.path.join(projects, folder)
            os.makedirs(directory, exist_ok=True)
            with open(os.path.join(directory, sid + '.jsonl'), 'w') as f:
                f.write(json.dumps(_asst('2026-07-13T12:00:00Z', [], 'same-message',
                                         {'input_tokens': tokens, 'output_tokens': 1})) + '\n')
        sessions = os.path.join(self.tmp.name, 'auggie')
        os.mkdir(sessions)
        with open(os.path.join(sessions, 'other.json'), 'w') as f:
            json.dump({'sessionId': 'other', 'chatHistory': []}, f)
        with mock.patch.object(config, 'PROJECTS', projects), \
             mock.patch.object(config, 'AUGGIE_SESSIONS', sessions), \
             mock.patch.object(registry, 'PROVIDERS', [ClaudeProvider(), AuggieProvider()]):
            for _ in range(10):
                state = usage_acc.sweep()
                if state['state'] == 'ready':
                    break
            self.assertEqual('ready', state['state'])
            result = usage_acc.rollups(0, time.time())
            self.assertEqual('', result['note'])
            self.assertEqual([('duplicate', 10), ('duplicate', 20), ('unique', 30)],
                             sorted((row['sid'], row['uncached']) for row in result['minutes']))

    def test_status_reports_swept_at_and_no_lock(self):
        projects = os.path.join(self.tmp.name, 'projects')
        os.makedirs(projects)
        before = time.time()
        with mock.patch.object(usage_acc, '_STATE', dict(usage_acc._STATE)), \
             mock.patch.object(config, 'PROJECTS', projects), \
             mock.patch.object(registry, 'PROVIDERS', [ClaudeProvider()]):
            usage_acc.sweep()
            status = usage_acc.status()
            self.assertEqual('ready', status['state'])  # an empty corpus is deterministically ready
            self.assertIsInstance(status['swept_at'], float)
            self.assertGreaterEqual(status['swept_at'], before)
            with mock.patch.object(tindex, 'fcntl', None):
                status = usage_acc.status()
            self.assertEqual(('unavailable', tindex.NO_FILE_LOCK), (status['state'], status['reason']))

    def _usage_project(self):
        project = os.path.join(self.tmp.name, 'projects', 'one')
        os.makedirs(project)
        return os.path.join(self.tmp.name, 'projects'), os.path.join(project, 'live.jsonl')

    def _usage_sweeps(self, projects, n=3):
        with mock.patch.object(config, 'PROJECTS', projects), \
             mock.patch.object(registry, 'PROVIDERS', [ClaudeProvider()]):
            for _ in range(n):
                state = usage_acc.sweep()
        return state

    def _usage_ready_marker(self):
        with usage_acc.sqlite3.connect(self.db) as db:
            return db.execute("SELECT value FROM cache_meta WHERE key='usage_ready_at'").fetchone()

    _COMPLETE = json.dumps(_asst('2026-07-13T12:00:00Z', [], 'm1', {'input_tokens': 10, 'output_tokens': 1})) + '\n'
    _PARTIAL = '{"type":"assistant","partial'

    def test_live_append_after_first_build_is_stale_not_building(self):
        projects, path = self._usage_project()
        with open(path, 'w') as f:
            f.write(self._COMPLETE)
        with mock.patch.object(usage_acc, '_STATE', dict(usage_acc._STATE)):
            self.assertEqual('ready', self._usage_sweeps(projects)['state'])
            self.assertIsNotNone(self._usage_ready_marker())
            with open(path, 'a') as f:
                f.write(self._PARTIAL)  # a live transcript mid-write
            state = self._usage_sweeps(projects)
        self.assertEqual('stale', state['state'])
        self.assertLess(state['built_pct'], 100)

    def test_first_build_with_partial_line_is_building(self):
        projects, path = self._usage_project()
        with open(path, 'w') as f:
            f.write(self._COMPLETE + self._PARTIAL)
        with mock.patch.object(usage_acc, '_STATE', dict(usage_acc._STATE)):
            state = self._usage_sweeps(projects)
        self.assertEqual('building', state['state'])
        self.assertIsNone(self._usage_ready_marker())

    def test_usage_schema_rebuild_clears_ready_marker(self):
        projects, path = self._usage_project()
        with open(path, 'w') as f:
            f.write(self._COMPLETE)
        with mock.patch.object(usage_acc, '_STATE', dict(usage_acc._STATE)):
            self.assertEqual('ready', self._usage_sweeps(projects)['state'])
            self.assertIsNotNone(self._usage_ready_marker())
            with usage_acc.sqlite3.connect(self.db) as db:
                db.execute("UPDATE cache_meta SET value='0' WHERE key='usage_schema_version'")
            with open(path, 'a') as f:
                f.write(self._PARTIAL)
            state = self._usage_sweeps(projects)
        # The rebuilt cache has never been complete: a first build again, not catching up.
        self.assertEqual('building', state['state'])
        self.assertIsNone(self._usage_ready_marker())

    def test_legacy_cursor_migrates_without_losing_frozen_prices(self):
        project = os.path.join(self.tmp.name, 'projects', 'one')
        os.makedirs(project)
        path = os.path.join(project, 'session.jsonl')
        with open(path, 'w') as f:
            f.write(json.dumps(_asst('2026-07-13T12:00:00Z', [], 'm1',
                                     {'input_tokens': 10, 'output_tokens': 1})) + '\n')
        provider = ClaudeProvider()
        with mock.patch.object(config, 'PROJECTS', os.path.dirname(project)), \
             mock.patch.object(registry, 'PROVIDERS', [provider]):
            with mock.patch.object(provider, 'usage_docs', return_value=[('session', 'session', path, '')]):
                usage_acc.sweep()
            with usage_acc._transaction() as db:
                before = db.execute('SELECT rates_json FROM usage_prices WHERE doc=?', ('session',)).fetchall()
                self.assertTrue(before)
            with mock.patch.object(provider, 'usage_events', side_effect=AssertionError('reparsed')):
                self.assertEqual('ready', usage_acc.sweep()['state'])
            with usage_acc._transaction() as db:
                self.assertEqual(before, db.execute('SELECT rates_json FROM usage_prices WHERE doc=?', (path,)).fetchall())
                self.assertEqual([(path, 'session')], db.execute('SELECT doc,sid FROM ucur').fetchall())

    def test_sweep_main_and_agent_cost_match_detail_full_pass(self):
        project = os.path.join(self.tmp.name, 'projects', 'project')
        main = os.path.join(project, 'session.jsonl')
        agent = os.path.join(project, 'session', 'subagents', 'agent-a1.jsonl')
        os.makedirs(os.path.dirname(agent))
        main_row = _asst('2026-07-13T12:00:00Z', [], 'm1', {'input_tokens': 1000, 'output_tokens': 100})
        agent_row = _asst('2026-07-13T12:00:01Z', [], 'm2', {'input_tokens': 500, 'output_tokens': 50})
        with open(main, 'wb') as f: f.write(json.dumps(main_row).encode() + b'\n')
        with open(agent, 'wb') as f: f.write(json.dumps(agent_row).encode() + b'\n')
        from bob.providers import claude
        with mock.patch.object(config, 'PROJECTS', os.path.dirname(project)), \
             mock.patch.object(registry, 'PROVIDERS', [ClaudeProvider()]), \
             mock.patch.object(tindex, 'available', return_value=(False, 'no fts')), \
             mock.patch.object(claude, 'load_tasks', return_value=[]), \
             mock.patch.object(claude, 'load_titles', return_value={}), \
             mock.patch.object(claude, 'load_notes', return_value={}), \
             mock.patch.object(claude, '_host_start', return_value=0), \
             mock.patch.object(claude, '_blocked_jobs', return_value={}), \
             mock.patch.object(claude, '_live_daemon_shorts', return_value=set()), \
             mock.patch.object(claude, 'job_for', return_value=None), \
             mock.patch.object(claude, 'mcp_state', return_value={}), \
             mock.patch.object(claude, 'child_agent_sessions', return_value=[]):
            detail = claude.parse_session(main)
            usage_acc.sweep()
            with usage_acc._transaction() as db:
                total = db.execute('SELECT SUM(usd) FROM minute').fetchone()[0]
                whos = {r[0] for r in db.execute('SELECT who FROM minute')}
        self.assertEqual({'', 'a1'}, whos)
        self.assertEqual(detail['cost']['total_usd'], round(total, 4))

    def test_sweep_records_oversized_offset_and_counts_normal_usage(self):
        project = os.path.join(self.tmp.name, 'projects', 'project')
        os.makedirs(project)
        path = os.path.join(project, 'session.jsonl')
        def usage(mid):
            return {'type': 'assistant', 'timestamp': '2026-07-13T12:00:00Z',
                    'message': {'id': mid, 'model': 'claude-opus-4-5',
                                'usage': {'input_tokens': 10, 'output_tokens': 2}}}
        first = json.dumps(usage('one')).encode() + b'\n'
        huge = json.dumps({'type': 'user', 'message': {'role': 'user',
                          'content': 'private-large-content-' * 40}}).encode() + b'\n'
        last = json.dumps(usage('two')).encode() + b'\n'
        with open(path, 'wb') as f: f.write(first + huge + last)
        with mock.patch.object(config, 'PROJECTS', os.path.dirname(project)), \
             mock.patch.object(registry, 'PROVIDERS', [ClaudeProvider()]), \
             mock.patch.object(tindex, 'available', return_value=(False, 'no fts')):
            for _ in range(20):
                usage_acc.sweep(budget_bytes=256)
                with usage_acc._transaction() as db:
                    row = db.execute('SELECT offset FROM ucur WHERE doc=?', (path,)).fetchone()
                if row and row[0] == os.path.getsize(path): break
            self.assertEqual(os.path.getsize(path), row[0])
            with usage_acc._transaction() as db:
                self.assertEqual((20, 4), db.execute('SELECT SUM(uncached), SUM(out) FROM minute').fetchone())
                self.assertEqual([('session', len(first), len(huge))],
                                 db.execute('SELECT sid, offset, size FROM oversized').fetchall())
        with open(self.db, 'rb') as f:
            self.assertNotIn(b'private-large-content', f.read())

    def test_usage_documents_include_main_and_subagent_files(self):
        project = os.path.join(self.tmp.name, 'projects', 'project')
        main = os.path.join(project, 'session.jsonl')
        agent = os.path.join(project, 'session', 'subagents', 'agent-a1.jsonl')
        os.makedirs(os.path.dirname(agent))
        with open(main, 'wb') as f: f.write(b'{}\n')
        with open(agent, 'wb') as f: f.write(b'{}\n')
        with mock.patch.object(config, 'PROJECTS', os.path.dirname(project)):
            rows = ClaudeProvider().usage_docs()
        self.assertEqual(2, len(rows))
        self.assertIn((main, 'session', main, ''), rows)
        self.assertTrue(any(sid == 'session' and path == agent and who == 'a1' for _, sid, path, who in rows))

    def test_oversized_record_is_skipped_by_offsets_and_later_usage_survives(self):
        def usage(mid):
            return {'type': 'assistant', 'timestamp': '2026-07-13T12:00:00Z',
                    'message': {'id': mid, 'model': 'claude-opus-4-5',
                                'usage': {'input_tokens': 10, 'output_tokens': 2}}}
        normal1 = json.dumps(usage('one')).encode() + b'\n'
        huge = json.dumps({'type': 'user', 'message': {'role': 'user',
                          'content': 'private-large-content-' * 40}}).encode() + b'\n'
        normal2 = json.dumps(usage('two')).encode() + b'\n'
        path = os.path.join(self.tmp.name, 'session.jsonl')
        with open(path, 'wb') as f:
            f.write(normal1 + huge + normal2)
        offset, pending, events = 0, {}, []
        for _ in range(20):
            new_offset, pending, batch, restart = ClaudeProvider().usage_events(
                path, offset, pending, max_bytes=256, deadline=time.monotonic() + 10, record_budget=256)
            self.assertFalse(restart)
            events.extend(batch)
            self.assertGreater(new_offset, offset)
            offset = new_offset
            pending = json.loads(json.dumps(pending))  # persisted across process/sweep boundaries
            if offset == os.path.getsize(path):
                break
        self.assertEqual(os.path.getsize(path), offset)
        self.assertEqual(['one', 'two'], [e['mid'] for e in events if e['kind'] == 'usage'])
        skipped = [e for e in events if e['kind'] == 'oversized']
        self.assertEqual([{'kind': 'oversized', 'offset': len(normal1), 'size': len(huge)}], skipped)
        self.assertNotIn('private-large-content', json.dumps(pending))
        self.assertNotIn('private-large-content', json.dumps(events))

    def test_auggie_usage_billing_and_command_metadata_on_rewrite(self):
        path = os.path.join(self.tmp.name, 'a.json')
        doc = {'sessionId': 'a', 'chatHistory': [
            {'finishedAt': '2026-07-13T12:00:01Z', 'exchange': {'model_id': 'claude-opus-4-5',
             'response_nodes': [{'timestamp_ms': 1783944000000, 'tool_use': {'tool_use_id': 'cmd',
                 'tool_name': 'launch-process', 'input_json': json.dumps({'command': 'private arg'}),
                 'started_at_ms': 1783944000000, 'completed_at_ms': 1783944001000}}]}},
            {'finishedAt': '2026-07-13T12:00:02Z', 'exchange': {
             'request_nodes': [{'tool_result_node': {'tool_use_id': 'cmd', 'duration_ms': 1000,
                                                     'is_error': True, 'content': 'exit 1'}}],
             'response_nodes': [{'token_usage': {'input_tokens': 10, 'output_tokens': 2}},
                                {'billing_metadata': {'cost_usd': 0.25}}]}}]}
        with open(path, 'w') as f: json.dump(doc, f)
        size = os.stat(path).st_size
        offset, pending, events, restart = AuggieProvider().usage_events(path, 0, {}, max_bytes=size,
                                                                         record_budget=size, deadline=time.monotonic()+10)
        self.assertFalse(restart)
        self.assertEqual(size, offset)
        self.assertEqual(1, sum(e['kind'] == 'usage' for e in events))
        self.assertEqual([0.25], [e['usd'] for e in events if e['kind'] == 'billing'])
        commands = [e for e in events if e['kind'] == 'command']
        self.assertEqual(1, len(commands))
        self.assertTrue(commands[0]['err'])
        self.assertNotIn('private arg', json.dumps(events))
        self.assertEqual((0, {}, [], True), AuggieProvider().usage_events(path, offset, pending))

    def test_oversized_auggie_document_is_counted_without_reading_content(self):
        path = os.path.join(self.tmp.name, 'large.json')
        with open(path, 'w') as f:
            json.dump({'sessionId': 'a', 'chatHistory': [], 'secret': 'private text' * 100}, f)
        size = os.stat(path).st_size
        offset, pending, events, restart = AuggieProvider().usage_events(
            path, 0, {}, max_bytes=100, record_budget=100, deadline=time.monotonic()+10)
        self.assertEqual(size, offset)
        self.assertFalse(restart)
        self.assertEqual([{'kind': 'oversized', 'offset': 0, 'size': size}], events)
        self.assertNotIn('private text', json.dumps(pending) + json.dumps(events))

    def test_sweep_records_oversized_auggie_without_reading(self):
        sessions = os.path.join(self.tmp.name, 'auggie')
        os.mkdir(sessions)
        path = os.path.join(sessions, 'a.json')
        with open(path, 'w') as f:
            json.dump({'sessionId': 'a', 'secret': 'private text' * 100}, f)
        with mock.patch.object(config, 'AUGGIE_SESSIONS', sessions), \
             mock.patch.object(registry, 'PROVIDERS', [AuggieProvider()]):
            usage_acc.sweep(budget_bytes=256)
            with usage_acc._transaction() as db:
                self.assertEqual([(0, os.path.getsize(path))], db.execute('SELECT offset,size FROM oversized').fetchall())
        with open(self.db, 'rb') as f:
            self.assertNotIn(b'private text', f.read())

    def test_auggie_sweep_recomputes_rewritten_document_and_uses_billed_cost(self):
        sessions = os.path.join(self.tmp.name, 'auggie')
        os.mkdir(sessions)
        path = os.path.join(sessions, 'a.json')
        def write(tokens, billed):
            with open(path, 'w') as f:
                json.dump({'sessionId': 'a', 'chatHistory': [{'finishedAt': '2026-07-13T12:00:01Z',
                    'exchange': {'model_id': 'claude-opus-4-5', 'response_nodes': [
                        {'token_usage': {'input_tokens': tokens, 'output_tokens': 2}},
                        {'billing_metadata': {'cost_usd': billed}}]}}]}, f)
        with mock.patch.object(config, 'AUGGIE_SESSIONS', sessions), \
             mock.patch.object(registry, 'PROVIDERS', [AuggieProvider()]), \
             mock.patch.object(tindex, 'available', return_value=(False, 'no fts')):
            write(10, 0.25); usage_acc.sweep()
            write(100, 0.75); usage_acc.sweep()
            with usage_acc._transaction() as db:
                tokens, output, usd = db.execute('SELECT SUM(uncached),SUM(out),SUM(usd) FROM minute').fetchone()
        self.assertEqual((100, 2), (tokens, output))
        self.assertAlmostEqual(0.75, usd)

    def test_auggie_malformed_metadata_does_not_retain_transcript_text(self):
        path = os.path.join(self.tmp.name, 'a.json')
        doc = {'sessionId': 'private id', 'chatHistory': [{'exchange': {
            'model_id': 'private model name', 'response_nodes': [
                {'token_usage': {'input_tokens': 'private count'}},
                {'tool_use': {'tool_name': 'private tool name', 'tool_use_id': 'private id'}}]}}]}
        with open(path, 'w') as f: json.dump(doc, f)
        size = os.stat(path).st_size
        _, pending, events, _ = AuggieProvider().usage_events(path, 0, {}, max_bytes=size,
                                                               record_budget=size, deadline=time.monotonic()+10)
        self.assertNotIn('private', json.dumps(pending) + json.dumps(events))

    def test_truncation_while_skipping_requires_restart(self):
        path = os.path.join(self.tmp.name, 'session.jsonl')
        with open(path, 'wb') as f:
            f.write(b'{' + b'x' * 500 + b'}\n')
        provider = ClaudeProvider()
        offset, pending, _, restart = provider.usage_events(path, 0, {}, max_bytes=100,
                                                            record_budget=100, deadline=time.monotonic()+10)
        self.assertFalse(restart)
        self.assertGreater(offset, 0)
        self.assertIn('skip_start', pending)
        with open(path, 'wb') as f:
            f.write(b'{}\n')
        self.assertEqual((0, {}, [], True), provider.usage_events(path, offset, pending, max_bytes=100,
                                                                  record_budget=100, deadline=time.monotonic()+10))

    def test_malformed_metadata_does_not_persist_transcript_text(self):
        path = os.path.join(self.tmp.name, 'session.jsonl')
        row = {'type': 'assistant', 'timestamp': '2026-07-13T12:00:00Z',
               'message': {'id': 'private message id', 'model': 'private model name',
                           'usage': {'input_tokens': 10}, 'content': [
                               {'type': 'tool_use', 'id': 'private tool id',
                                'name': 'private tool name', 'input': {'command': 'private command'}}]}}
        with open(path, 'wb') as f: f.write(json.dumps(row).encode() + b'\n')
        _, pending, events, restart = ClaudeProvider().usage_events(path, 0, {}, max_bytes=4096, deadline=time.monotonic()+10)
        self.assertFalse(restart)
        self.assertNotIn('private', json.dumps(pending) + json.dumps(events))

    def test_claude_command_result_pairs_across_appends_without_raw_command(self):
        path = os.path.join(self.tmp.name, 'session.jsonl')
        call = _asst('2026-07-13T12:00:00Z', [_tu('cmd-id', 'Bash', {'command': 'private command argument'})])
        result = {'type': 'user', 'timestamp': '2026-07-13T12:00:01Z',
                  'message': {'role': 'user', 'content': [
                      {'type': 'tool_result', 'tool_use_id': 'cmd-id', 'content': 'exit 1', 'is_error': True}]}}
        with open(path, 'wb') as f:
            f.write(json.dumps(call).encode() + b'\n')
        provider = ClaudeProvider()
        offset, pending, first, restart = provider.usage_events(path, 0, {}, max_bytes=4096, deadline=time.monotonic()+10)
        self.assertFalse(restart)
        self.assertNotIn('private command argument', json.dumps(pending))
        self.assertEqual(['tool'], [event['kind'] for event in first])
        with open(path, 'ab') as f:
            f.write(json.dumps(result).encode() + b'\n')
        _, pending, second, restart = provider.usage_events(path, offset, json.loads(json.dumps(pending)),
                                                          max_bytes=4096, deadline=time.monotonic()+10)
        self.assertFalse(restart)
        self.assertEqual(1, len(second))
        self.assertEqual(('command', 1000, 'cmd', True),
                         (second[0]['kind'], second[0]['dur_ms'], second[0]['head'], second[0]['err']))
        self.assertNotIn('private command argument', json.dumps(second))
        self.assertFalse(pending['uses'])

    def test_failed_extractors_still_consume_sweep_read_budget(self):
        paths = []
        for name in ('a', 'b'):
            path = os.path.join(self.tmp.name, name)
            with open(path, 'wb') as f: f.write(b'x' * 200)
            paths.append(path)
        calls = []
        class Broken(ClaudeProvider):
            prefix = 'fixture:'
            def usage_docs(self):
                return [('fixture:' + str(i), 'fixture:' + str(i), path, '') for i, path in enumerate(paths)]
            def usage_events(self, path, offset, pending, max_bytes, **kwargs):
                with open(path, 'rb') as f: calls.append(len(f.read(max_bytes)))
                raise ValueError('malformed')
        with mock.patch.object(registry, 'PROVIDERS', [Broken()]):
            usage_acc.sweep(budget_bytes=100)
        self.assertTrue(calls)
        self.assertLessEqual(sum(calls), 100)

    def test_failed_document_batch_rolls_back_partial_events(self):
        path = os.path.join(self.tmp.name, 'doc.jsonl')
        with open(path, 'wb') as f: f.write(b'{}\n')
        class Broken(ClaudeProvider):
            prefix = 'fixture:'
            def usage_docs(self): return [('fixture:doc', 'fixture:doc', path, '')]
            def usage_events(self, path, offset, pending, **kwargs):
                return 3, {}, [
                    {'kind': 'usage', 'mid': 'm1', 'time': 60, 'model': 'claude-opus-4-5',
                     'usage': {'input_tokens': 10, 'output_tokens': 2}},
                    {'kind': 'oversized', 'offset': 'invalid', 'size': 9}], False
        with mock.patch.object(registry, 'PROVIDERS', [Broken()]):
            usage_acc.sweep()
        with usage_acc._transaction() as db:
            self.assertEqual(0, db.execute('SELECT COUNT(*) FROM minute').fetchone()[0])
            self.assertEqual(0, db.execute('SELECT COUNT(*) FROM ucur').fetchone()[0])

    def test_usage_writer_takes_index_recovery_lock(self):
        with mock.patch.object(tindex, '_lock_dbfile', wraps=tindex._lock_dbfile) as lock:
            with usage_acc._transaction():
                pass
        lock.assert_called_once_with()

    def test_no_directory_lock_disables_usage_writer(self):
        with mock.patch.object(usage_acc, '_STATE', dict(usage_acc._STATE)), \
             mock.patch.object(tindex, '_lock_dbfile', return_value=None), \
             mock.patch.object(registry, 'PROVIDERS', []):
            state = usage_acc.sweep()
            self.assertEqual(('unavailable', 'no file locking on this platform'), (state['state'], state['reason']))
            self.assertFalse(os.path.exists(self.db))

    def test_rollups_do_not_serve_old_cache_without_file_locking(self):
        with usage_acc._transaction() as db:
            db.execute("INSERT INTO ucur(doc,sid,provider,who,path,dev,ino,size,mtime_ns,offset,pending_json) "
                       "VALUES('doc','session','','','/fixture',0,0,0,0,0,'{}')")
            usage_acc._apply_usage(db, 'doc', 'msg', 60, 'claude-opus-4-5', '', {'input_tokens': 10})
        with mock.patch.object(tindex, 'fcntl', None):
            result = usage_acc.rollups(0, 100)
        self.assertEqual([], result['minutes'])
        self.assertIn('no file locking on this platform', result['note'])

    @unittest.skipUnless(tindex.fcntl, 'directory locks unavailable')
    def test_busy_directory_lock_is_not_unavailable(self):
        with mock.patch.object(usage_acc, '_STATE', dict(usage_acc._STATE, state='idle', reason='')), \
             mock.patch.object(registry, 'PROVIDERS', []):
            lock = tindex._lock_dbfile()
            try:
                state = usage_acc.sweep()
                self.assertNotEqual('unavailable', state['state'])
                self.assertNotEqual('BlockingIOError', state['reason'])
            finally:
                os.close(lock[0])

    @unittest.skipUnless(tindex.fcntl, 'directory locks unavailable')
    def test_search_and_usage_sweeps_serialize_in_process(self):
        import threading
        started = threading.Event()
        results = []
        fake_db = mock.MagicMock()
        fake_db.execute.return_value.fetchone.return_value = (0,)
        def index_sweep():
            started.set()
            results.append(tindex.sweep())
        with mock.patch.object(tindex, 'available', return_value=(True, '')), \
             mock.patch.object(tindex, '_STATE', dict(tindex._STATE)), \
             mock.patch.object(tindex, '_writer', return_value=fake_db), \
             mock.patch.object(tindex, '_providers', return_value=[]):
            with usage_acc._transaction():
                worker = threading.Thread(target=index_sweep)
                worker.start()
                self.assertTrue(started.wait(1))
                worker.join(0.1)
                self.assertTrue(worker.is_alive())
            worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual('ready', results[0]['state'])

    def test_usage_worker_survives_unexpected_sweep_failure(self):
        self_test = self
        class FakeThread:
            def __init__(self, target, **kwargs): self.target = target
            def start(self):
                with self_test.assertRaises(StopIteration): self.target()
        with mock.patch.object(usage_acc, '_STARTED', False), \
             mock.patch.object(usage_acc, '_STATE', dict(usage_acc._STATE)), \
             mock.patch.object(usage_acc, 'sweep', side_effect=[RuntimeError('private'), None]) as sweep, \
             mock.patch.object(usage_acc.time, 'sleep', side_effect=[None, StopIteration]), \
             mock.patch.object(usage_acc.threading, 'Thread', FakeThread):
            self.assertTrue(usage_acc._real_start())
            self.assertEqual(2, sweep.call_count)
            self.assertEqual('RuntimeError', usage_acc._STATE['reason'])

    def test_usage_worker_start_is_idempotent(self):
        created = []
        class FakeThread:
            def __init__(self, target, name, daemon):
                created.append((name, daemon))
            def start(self): pass
        with mock.patch.object(usage_acc, '_STARTED', False), \
             mock.patch.object(usage_acc.threading, 'Thread', FakeThread):
            self.assertTrue(usage_acc._real_start())
            self.assertFalse(usage_acc._real_start())
        self.assertEqual([('usage-acc', True)], created)

    def test_empty_rollups_do_not_create_a_database(self):
        self.assertFalse(os.path.exists(self.db))
        result = usage_acc.rollups(0, 100)
        self.assertEqual([], result['minutes'])
        self.assertEqual(0, result['oversized'])
        self.assertFalse(os.path.exists(self.db))

    def test_incomplete_schema_never_returns_partially_read_rollups(self):
        with usage_acc._transaction() as db:
            db.execute("INSERT INTO ucur(doc,sid,provider,who,path,dev,ino,size,mtime_ns,offset,pending_json) "
                       "VALUES('doc','session','','','/fixture',0,0,0,0,0,'{}')")
            usage_acc._apply_usage(db, 'doc', 'msg', 60, 'claude-opus-4-5', '', {'input_tokens': 10})
            db.execute('DROP TABLE tools')
        result = usage_acc.rollups(0, 100)
        self.assertEqual([], result['minutes'])
        self.assertEqual('Usage cache is not ready.', result['note'])

    def test_rollups_reject_stale_usage_schema_without_writing(self):
        with usage_acc._transaction() as db:
            db.execute("INSERT INTO ucur(doc,sid,provider,who,path,dev,ino,size,mtime_ns,offset,pending_json) "
                       "VALUES('doc','session','','','/fixture',0,0,0,0,0,'{}')")
            usage_acc._apply_usage(db, 'doc', 'msg', 60, 'claude-opus-4-5', '', {'input_tokens': 10})
            db.execute("UPDATE cache_meta SET value='999' WHERE key='usage_schema_version'")
        result = usage_acc.rollups(0, 100)
        self.assertEqual([], result['minutes'])
        self.assertEqual('Usage cache is not ready.', result['note'])
        with usage_acc.sqlite3.connect(self.db) as db:
            self.assertEqual('999', db.execute("SELECT value FROM cache_meta WHERE key='usage_schema_version'").fetchone()[0])

    def test_tool_rollups_respect_requested_time_window(self):
        with usage_acc._transaction() as db:
            db.execute("INSERT INTO ucur(doc,sid,provider,who,path,dev,ino,size,mtime_ns,offset,pending_json) "
                       "VALUES('doc','session','','','/fixture',0,0,0,0,0,'{}')")
            usage_acc._apply_events(db, 'doc', 'session', '', [
                {'kind': 'tool', 'name': 'read', 'server': 'example', 'time': 60},
                {'kind': 'tool', 'name': 'read', 'server': 'example', 'time': 120}])
        result = usage_acc.rollups(110, 130)
        self.assertEqual(1, sum(row['n'] for row in result['tools']))
        self.assertEqual('example', result['tools'][0]['server'])

    @unittest.skipUnless(tindex.fcntl, 'directory locks unavailable')
    def test_corrupt_usage_cache_recovers_without_fts(self):
        with open(self.db, 'wb') as f:
            f.write(b'not a sqlite database')
        with mock.patch.object(tindex, 'available', return_value=(False, 'fts unavailable')), \
             mock.patch.object(registry, 'PROVIDERS', []):
            usage_acc.sweep()
            self.assertTrue(os.path.exists(self.db + '.bad'))
            usage_acc.sweep()
            with usage_acc._transaction() as db:
                self.assertIsNotNone(db.execute("SELECT value FROM cache_meta WHERE key='rebuilt_at'").fetchone())

    def test_noncorrupt_sqlite_errors_do_not_quarantine(self):
        with self.assertRaises(usage_acc.sqlite3.Error):
            with usage_acc._transaction() as db:
                db.execute('SELECT * FROM no_such_usage_table')
        self.assertTrue(os.path.exists(self.db))
        self.assertFalse(os.path.exists(self.db + '.bad'))

    def test_plain_usage_tables_work_without_fts(self):
        with mock.patch.object(tindex, 'available', return_value=(False, 'fts unavailable')):
            with usage_acc._transaction() as db:
                names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue({'ucur', 'minute', 'tools', 'cmds', 'spans', 'imgs', 'usage_latest', 'cache_meta'} <= names)
        self.assertNotIn('fts', names)

    def check_history(self, batches):
        model = 'claude-opus-4-5'
        first, last = {}, {}
        for batch in batches:
            with usage_acc._transaction() as db:
                for mid, usage in batch:
                    first.setdefault(mid, usage)
                    last[mid] = usage
                    usage_acc._apply_usage(db, 'doc', mid, 60, model, '', usage)
        expected = {}
        for usage in last.values():
            util.cost_add(expected, model, usage)
        with usage_acc._transaction() as db:
            row = db.execute('SELECT SUM(uncached), SUM(out), SUM(usd) FROM minute').fetchone()
        self.assertEqual(sum(u['input_tokens'] for u in first.values()), row[0])
        self.assertEqual(sum(u['output_tokens'] for u in first.values()), row[1])
        self.assertAlmostEqual(expected[model][5], row[2], places=12)

    def check_sweep_history(self, batches):
        project = os.path.join(self.tmp.name, 'projects', 'project')
        os.makedirs(project)
        path = os.path.join(project, 'session.jsonl')
        open(path, 'wb').close()
        model = 'claude-opus-4-5'
        first, last = {}, {}
        with mock.patch.object(config, 'PROJECTS', os.path.dirname(project)), \
             mock.patch.object(registry, 'PROVIDERS', [ClaudeProvider()]):
            for batch in batches:
                with open(path, 'ab') as f:
                    for mid, usage in batch:
                        first.setdefault(mid, usage); last[mid] = usage
                        row = _asst('2026-07-13T12:00:00Z', [], mid, usage)
                        f.write(json.dumps(row).encode() + b'\n')
                usage_acc.sweep()
            expected = {}
            for usage in last.values(): util.cost_add(expected, model, usage)
            with usage_acc._transaction() as db:
                row = db.execute('SELECT SUM(uncached), SUM(out), SUM(usd) FROM minute').fetchone()
        self.assertEqual(sum(u['input_tokens'] for u in first.values()), row[0])
        self.assertEqual(sum(u['output_tokens'] for u in first.values()), row[1])
        self.assertAlmostEqual(expected[model][5], row[2], places=12)

    def test_sweep_equal_contiguous_duplicates_match_full_pass(self):
        a = {'input_tokens': 100, 'output_tokens': 20}
        self.check_sweep_history([[('one', a), ('one', a)]])

    def test_sweep_changed_duplicate_across_appends_matches_full_pass(self):
        a = {'input_tokens': 100, 'output_tokens': 20}
        b = {'input_tokens': 150, 'output_tokens': 40}
        self.check_sweep_history([[('one', a)], [('one', b)]])

    def test_sweep_noncontiguous_duplicate_matches_full_pass(self):
        a = {'input_tokens': 100, 'output_tokens': 20}
        b = {'input_tokens': 150, 'output_tokens': 40}
        other = {'input_tokens': 50, 'output_tokens': 5}
        self.check_sweep_history([[('one', a)], [('two', other)], [('one', b)]])

    def test_equal_contiguous_duplicate_matches_full_pass(self):
        a = {'input_tokens': 100, 'output_tokens': 20}
        self.check_history([[('one', a), ('one', a)]])

    def test_changed_duplicate_across_appends_matches_full_pass(self):
        a = {'input_tokens': 100, 'output_tokens': 20}
        b = {'input_tokens': 150, 'output_tokens': 40}
        self.check_history([[('one', a)], [('one', b)]])

    def test_noncontiguous_duplicate_matches_full_pass(self):
        a = {'input_tokens': 100, 'output_tokens': 20}
        b = {'input_tokens': 150, 'output_tokens': 40}
        other = {'input_tokens': 50, 'output_tokens': 5}
        self.check_history([[('one', a)], [('two', other)], [('one', b)]])

    def test_equal_and_changed_duplicates_match_existing_cost_semantics(self):
        model = 'claude-opus-4-5'
        initial = {'input_tokens': 100, 'output_tokens': 20, 'cache_read_input_tokens': 4}
        updated = {'input_tokens': 120, 'output_tokens': 35, 'cache_read_input_tokens': 8}
        other = {'input_tokens': 30, 'output_tokens': 5}
        with usage_acc._transaction() as db:
            usage_acc._apply_usage(db, 'doc', 'msg1', 60, model, '', initial)
            usage_acc._apply_usage(db, 'doc', 'msg1', 60, model, '', initial)
        with usage_acc._transaction() as db:
            usage_acc._apply_usage(db, 'doc', 'msg2', 60, model, '', other)
            usage_acc._apply_usage(db, 'doc', 'msg1', 60, model, '', updated)
        expected = {}
        util.cost_add(expected, model, updated)
        util.cost_add(expected, model, other)
        with usage_acc._transaction() as db:
            row = db.execute('SELECT SUM(uncached), SUM(cread), SUM(out), SUM(usd), SUM(unpriced) FROM minute').fetchone()
        self.assertEqual((130, 4, 25), row[:3])
        self.assertAlmostEqual(expected[model][5], row[3], places=12)
        self.assertEqual(0, row[4])

    def test_heartbeat_cache_creation_uses_first_top_level_total(self):
        usage = {'input_tokens': 10, 'output_tokens': 2, 'cache_creation_input_tokens': 10,
                 'cache_creation': {'ephemeral_5m_input_tokens': 3, 'ephemeral_1h_input_tokens': 2}}
        with usage_acc._transaction() as db:
            usage_acc._apply_usage(db, 'doc', 'msg', 60, 'claude-opus-4-5', '', usage)
            row = db.execute('SELECT cw5m,cw1h,cache_created_total FROM minute').fetchone()
        self.assertEqual((3, 2, 10), row)

    def test_unknown_model_is_unpriced_not_zero_dollars(self):
        with usage_acc._transaction() as db:
            usage_acc._apply_usage(db, 'doc', 'msg', 60, 'unknown-vendor-model', '',
                                   {'input_tokens': 100, 'output_tokens': 20})
            priced, unpriced = db.execute('SELECT priced,unpriced FROM minute').fetchone()
        self.assertEqual((0, 1), (priced, unpriced))

    def test_nonstandard_speed_remains_unpriced_like_full_pass(self):
        model = 'claude-opus-4-5'
        usage = {'input_tokens': 100, 'output_tokens': 20}
        with usage_acc._transaction() as db:
            usage_acc._apply_usage(db, 'doc', 'msg', 60, model, '', usage, speed='')
            row = db.execute('SELECT model, usd, unpriced FROM minute').fetchone()
        expected = {}
        util.cost_add(expected, model, usage, speed='')
        self.assertIsNone(expected[model + ' (fast)'][5])
        self.assertEqual((model + ' (fast)', 0.0, 1), row)

    def test_duplicate_crossing_long_context_threshold_uses_snapshotted_long_rate(self):
        model = 'claude-haiku-5-5'
        first = {'input_tokens': 50000, 'output_tokens': 10}
        latest = {'input_tokens': 100001, 'output_tokens': 10}
        with usage_acc._transaction() as db:
            usage_acc._apply_usage(db, 'doc', 'msg', 60, model, '', first)
        expected = {}
        util.cost_add(expected, model, latest)
        with usage_acc._transaction() as db:
            usage_acc._apply_usage(db, 'doc', 'msg', 60, model, '', latest)
            cost = db.execute('SELECT SUM(usd) FROM minute').fetchone()[0]
        self.assertAlmostEqual(expected[model][5], cost, places=12)

    def test_duplicate_moves_latest_cost_bucket_without_recounting_tokens(self):
        model = 'claude-opus-4-5'
        usage = {'input_tokens': 100, 'output_tokens': 20}
        with usage_acc._transaction() as db:
            usage_acc._apply_usage(db, 'doc', 'msg', 60, model, '', usage)
        with usage_acc._transaction() as db:
            usage_acc._apply_usage(db, 'doc', 'msg', 120, model, '', usage)
            rows = db.execute('SELECT minute, uncached, out, usd FROM minute ORDER BY minute').fetchall()
        expected = {}
        util.cost_add(expected, model, usage)
        self.assertEqual((60, 100, 20, 0.0), rows[0])
        self.assertEqual((120, 0, 0), rows[1][:3])
        self.assertAlmostEqual(expected[model][5], rows[1][3], places=12)

    def test_larger_in_place_rewrite_rebuilds_usage_without_double_counting(self):
        project = os.path.join(self.tmp.name, 'projects', 'project')
        os.makedirs(project)
        path = os.path.join(project, 'session.jsonl')
        first = _asst('2026-07-13T12:00:00Z', [], 'msg', {'input_tokens': 100, 'output_tokens': 2})
        revised = _asst('2026-07-13T12:00:00Z', [], 'msg', {'input_tokens': 200, 'output_tokens': 2})
        with open(path, 'wb') as f: f.write(json.dumps(first).encode() + b'\n')
        with mock.patch.object(config, 'PROJECTS', os.path.dirname(project)), \
             mock.patch.object(registry, 'PROVIDERS', [ClaudeProvider()]):
            usage_acc.sweep()
            with open(path, 'wb') as f:
                f.write(json.dumps(revised).encode() + b'\n' + b'{}\n')
            usage_acc.sweep()
            with usage_acc._transaction() as db:
                tokens = db.execute('SELECT SUM(uncached) FROM minute').fetchone()[0]
        self.assertEqual(200, tokens)

    def test_ordinary_transcript_rewrite_preserves_recorded_price(self):
        project = os.path.join(self.tmp.name, 'projects', 'project')
        os.makedirs(project)
        path = os.path.join(project, 'session.jsonl')
        row = _asst('2026-07-13T12:00:00Z', [], 'msg', {'input_tokens': 100, 'output_tokens': 20})
        data = json.dumps(row).encode() + b'\n'
        with open(path, 'wb') as f: f.write(data)
        with mock.patch.object(config, 'PROJECTS', os.path.dirname(project)), \
             mock.patch.object(registry, 'PROVIDERS', [ClaudeProvider()]):
            with mock.patch.object(util, '_price_for', return_value=(1, 2, 3, 4, 5)):
                usage_acc.sweep()
            old_mtime = os.stat(path).st_mtime_ns
            with open(path, 'wb') as f: f.write(data)
            os.utime(path, ns=(old_mtime + 1000000000, old_mtime + 1000000000))
            with mock.patch.object(util, '_price_for', return_value=(10, 20, 30, 40, 50)):
                usage_acc.sweep()
            with usage_acc._transaction() as db:
                total = db.execute('SELECT SUM(usd) FROM minute').fetchone()[0]
        self.assertAlmostEqual((100 * 1 + 20 * 5) / 1e6, total, places=12)

    def test_usage_schema_mismatch_rebuilds_only_usage_and_marks_pricing(self):
        with mock.patch.object(tindex.time, 'time', return_value=100):
            with usage_acc._transaction() as db:
                usage_acc._apply_usage(db, 'doc', 'msg', 60, 'claude-opus-4-5', '', {'input_tokens': 100})
                db.execute('CREATE TABLE independent_search (n INTEGER)')
                db.execute('INSERT INTO independent_search VALUES (7)')
                db.execute("INSERT OR REPLACE INTO cache_meta VALUES ('usage_schema_version', '999')")
        with mock.patch.object(tindex.time, 'time', return_value=200):
            with usage_acc._transaction() as db:
                self.assertEqual(0, db.execute('SELECT COUNT(*) FROM usage_latest').fetchone()[0])
                self.assertEqual([(7,)], db.execute('SELECT n FROM independent_search').fetchall())
                self.assertEqual('200', db.execute("SELECT value FROM cache_meta WHERE key='rebuilt_at'").fetchone()[0])
                self.assertEqual(usage_acc._SCHEMA_VERSION, db.execute("SELECT value FROM cache_meta WHERE key='usage_schema_version'").fetchone()[0])

    def test_failed_usage_schema_rebuild_rolls_back_old_data(self):
        with usage_acc._transaction() as db:
            usage_acc._apply_usage(db, 'doc', 'msg', 60, 'claude-opus-4-5', '', {'input_tokens': 100})
            db.execute("UPDATE cache_meta SET value='999' WHERE key='usage_schema_version'")
        with mock.patch.object(tindex, 'ensure_cache_meta', return_value=None), \
             self.assertRaisesRegex(ValueError, 'interrupted'):
            with usage_acc._transaction():
                raise ValueError('interrupted')
        with usage_acc.sqlite3.connect(self.db) as db:
            self.assertEqual(1, db.execute('SELECT COUNT(*) FROM usage_latest').fetchone()[0])
            self.assertEqual('999', db.execute("SELECT value FROM cache_meta WHERE key='usage_schema_version'").fetchone()[0])

    def test_cache_initialization_and_deleted_cache_rebuild_are_marked(self):
        with mock.patch.object(tindex.time, 'time', return_value=100):
            with usage_acc._transaction() as db:
                self.assertEqual('100', db.execute("SELECT value FROM cache_meta WHERE key='rebuilt_at'").fetchone()[0])
        with mock.patch.object(tindex.time, 'time', return_value=200):
            with usage_acc._transaction() as db:
                self.assertEqual('100', db.execute("SELECT value FROM cache_meta WHERE key='rebuilt_at'").fetchone()[0])
            os.unlink(self.db)
            with usage_acc._transaction() as db:
                self.assertEqual('200', db.execute("SELECT value FROM cache_meta WHERE key='rebuilt_at'").fetchone()[0])

    @unittest.skipUnless(tindex.fcntl and tindex.available()[0], 'index recovery unavailable')
    def test_rebuild_marks_repricing_but_normal_resweep_preserves_prices(self):
        project = os.path.join(self.tmp.name, 'projects', 'project')
        os.makedirs(project)
        path = os.path.join(project, 'session.jsonl')
        row = _asst('2026-07-13T12:00:00Z', [], 'msg', {'input_tokens': 100, 'output_tokens': 20})
        with open(path, 'wb') as f: f.write(json.dumps(row).encode() + b'\n')
        with mock.patch.object(config, 'PROJECTS', os.path.dirname(project)), \
             mock.patch.object(registry, 'PROVIDERS', [ClaudeProvider()]):
            with mock.patch.object(util, '_price_for', return_value=(1, 2, 3, 4, 5)):
                usage_acc.sweep()
            with mock.patch.object(util, '_price_for', return_value=(10, 20, 30, 40, 50)):
                usage_acc.sweep()
                with usage_acc._transaction() as db:
                    before = db.execute('SELECT SUM(usd) FROM minute').fetchone()[0]
                self.assertAlmostEqual((100 * 1 + 20 * 5) / 1e6, before, places=12)
                with open(self.db, 'wb') as f: f.write(b'corrupted cache')
                tindex.sweep(); tindex.sweep()
                usage_acc.sweep()
                with usage_acc._transaction() as db:
                    rebuilt = db.execute('SELECT SUM(usd) FROM minute').fetchone()[0]
                    marker = db.execute("SELECT value FROM cache_meta WHERE key='rebuilt_at'").fetchone()
                self.assertAlmostEqual((100 * 10 + 20 * 50) / 1e6, rebuilt, places=12)
                self.assertIsNotNone(marker)

    def test_duplicate_update_uses_original_price_after_price_change(self):
        model = 'claude-opus-4-5'
        initial = {'input_tokens': 100, 'output_tokens': 20}
        updated = {'input_tokens': 200, 'output_tokens': 40}
        with mock.patch.object(util, '_price_for', return_value=(1, 2, 3, 4, 5)):
            with usage_acc._transaction() as db:
                usage_acc._apply_usage(db, 'doc', 'msg', 60, model, '', initial)
        with mock.patch.object(util, '_price_for', return_value=(10, 20, 30, 40, 50)):
            with usage_acc._transaction() as db:
                usage_acc._apply_usage(db, 'doc', 'msg', 60, model, '', initial)
                usage_acc._apply_usage(db, 'doc', 'msg', 60, model, '', updated)
        with usage_acc._transaction() as db:
            cost = db.execute('SELECT SUM(usd) FROM minute').fetchone()[0]
        self.assertAlmostEqual((200 * 1 + 40 * 5) / 1e6, cost, places=12)


@unittest.skipUnless(usage_acc.sqlite3 is not None, 'SQLite unavailable')
class ArtifactRollupTests(unittest.TestCase):
    """The `arts` rollup fed from artifacts-MCP tool_use/tool_result pairs."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(config, 'INDEX_DB', os.path.join(self.tmp.name, 'index.db'))
        p.start(); self.addCleanup(p.stop)
        self._seq = usage_acc.ARTS_SEQ

    def _project(self):
        root = os.path.join(self.tmp.name, 'projects')
        proj = os.path.join(root, 'one')
        os.makedirs(proj, exist_ok=True)
        return root, os.path.join(proj, 's.jsonl'), proj

    def _sweep(self, root, n=3):
        with mock.patch.object(config, 'PROJECTS', root), \
             mock.patch.object(registry, 'PROVIDERS', [ClaudeProvider()]):
            state = None
            for _ in range(n):
                state = usage_acc.sweep()
            return state

    def _pub(self, tid, ts, payload):
        return (_use(tid, 'mcp__claude-artifacts__publish_files', ts),
                _res(ts, tid, json.dumps(payload)))

    def _rows(self):
        return sorted(usage_acc._read_snapshot(
            'SELECT a.slug,a.title,a.url,a.at FROM arts a'))

    def test_publish_result_becomes_one_row(self):
        root, path, _ = self._project()
        with open(path, 'w') as f:
            for r in self._pub('t1', '2026-07-13T12:00:01Z',
                               {'slug': 's1', 'title': '  My  page ', 'url': 'https://claude.ai/artifact/x'}):
                f.write(json.dumps(r) + '\n')
        self._sweep(root)
        rows = self._rows()
        self.assertEqual(1, len(rows))
        slug, title, url, at = rows[0]
        self.assertEqual(('s1', 'My page', 'https://claude.ai/artifact/x'), (slug, title, url))
        self.assertGreater(at, 0)

    def test_artifact_count_counts_distinct_slugs_across_sessions(self):
        # One artifact edited in two sessions is one artifact for the pill
        # total, while each session still keeps its own row.
        root, path, proj = self._project()
        path2 = os.path.join(proj, 's2.jsonl')
        with open(path, 'w') as f:
            for r in self._pub('t1', '2026-07-13T12:00:01Z',
                               {'slug': 'shared', 'title': 'A', 'url': 'https://claude.ai/artifact/x'}):
                f.write(json.dumps(r) + '\n')
        with open(path2, 'w') as f:
            for r in (_use('t2', 'mcp__claude-artifacts__edit_version', '2026-07-13T12:05:00Z'),
                      _res('2026-07-13T12:05:01Z', 't2', json.dumps(
                          {'slug': 'shared', 'title': 'A2', 'url': 'https://claude.ai/artifact/x'}))):
                f.write(json.dumps(r) + '\n')
        self._sweep(root)
        by_session, _ = usage_acc.artifacts_by_session()
        self.assertEqual({'s', 's2'}, set(by_session))
        self.assertEqual(1, usage_acc.artifact_count())

    def test_error_result_and_read_tool_add_nothing(self):
        root, path, _ = self._project()
        err = {'type': 'user', 'timestamp': '2026-07-13T12:00:01Z', 'message': {'content': [
            {'type': 'tool_result', 'tool_use_id': 't1', 'is_error': True,
             'content': json.dumps({'slug': 'e1', 'title': 'E', 'url': 'https://claude.ai/artifact/e'})}]}}
        rd = (_use('t2', 'mcp__claude-artifacts__read_artifact', '2026-07-13T12:00:02Z'),
              _res('2026-07-13T12:00:02Z', 't2', json.dumps(
                  {'slug': 'r1', 'title': 'R', 'url': 'https://claude.ai/artifact/r'})))
        with open(path, 'w') as f:
            f.write(json.dumps(_use('t1', 'mcp__claude-artifacts__publish_files', '2026-07-13T12:00:00Z')) + '\n')
            f.write(json.dumps(err) + '\n')
            for r in rd:
                f.write(json.dumps(r) + '\n')
        self._sweep(root)
        self.assertEqual([], self._rows())

    def test_pending_round_trip_across_sweeps(self):
        root, path, _ = self._project()
        with open(path, 'w') as f:
            f.write(json.dumps(_use('t1', 'mcp__claude-artifacts__publish_files', '2026-07-13T12:00:00Z')) + '\n')
        self._sweep(root, n=1)                       # tool_use seen, result not yet written
        with open(path, 'a') as f:
            f.write(json.dumps(_res('2026-07-13T12:00:01Z', 't1', json.dumps(
                {'slug': 's1', 'title': 'T', 'url': 'https://claude.ai/artifact/x'}))) + '\n')
        self._sweep(root, n=2)
        self.assertEqual(['s1'], [r[0] for r in self._rows()])

    def test_subagent_doc_rolls_up_under_the_parent_sid(self):
        root, path, proj = self._project()
        with open(path, 'w') as f:
            f.write(json.dumps({'type': 'user', 'message': {'content': 'go'}}) + '\n')
        adir = os.path.join(proj, 's', 'subagents')
        os.makedirs(adir)
        with open(os.path.join(adir, 'agent-x.jsonl'), 'w') as f:
            for r in self._pub('a1', '2026-07-13T12:00:01Z',
                               {'slug': 'sa', 'title': 'Sub', 'url': 'https://claude.ai/artifact/s'}):
                f.write(json.dumps(r) + '\n')
        self._sweep(root)
        with usage_acc.sqlite3.connect(config.INDEX_DB) as db:
            rows = db.execute('SELECT u.sid, a.slug FROM arts a JOIN ucur u ON u.doc=a.doc').fetchall()
        self.assertEqual([('s', 'sa')], rows)

    def test_edit_version_updates_title_newest_wins(self):
        root, path, _ = self._project()
        with open(path, 'w') as f:
            for r in self._pub('t1', '2026-07-13T12:00:01Z',
                               {'slug': 's1', 'title': 'Old', 'url': 'https://claude.ai/artifact/x'}):
                f.write(json.dumps(r) + '\n')
            for r in (_use('t2', 'mcp__claude-artifacts__edit_version', '2026-07-13T12:05:00Z'),
                      _res('2026-07-13T12:05:01Z', 't2', json.dumps(
                          {'slug': 's1', 'title': 'New', 'url': 'https://claude.ai/artifact/x'}))):
                f.write(json.dumps(r) + '\n')
        self._sweep(root)
        rows = self._rows()
        self.assertEqual(1, len(rows))
        self.assertEqual('New', rows[0][1])

    def test_schema_bump_rebuilds_and_refills(self):
        root, path, _ = self._project()
        with open(path, 'w') as f:
            for r in self._pub('t1', '2026-07-13T12:00:01Z',
                               {'slug': 's1', 'title': 'T', 'url': 'https://claude.ai/artifact/x'}):
                f.write(json.dumps(r) + '\n')
        self._sweep(root)
        self.assertEqual(1, len(self._rows()))
        with usage_acc.sqlite3.connect(config.INDEX_DB) as db:
            db.execute("UPDATE cache_meta SET value='2' WHERE key='usage_schema_version'")
            db.execute('DELETE FROM arts')
        self._sweep(root)
        self.assertEqual(1, len(self._rows()))

    def test_artifacts_by_session_missing_db_is_empty(self):
        self.assertEqual(({}, {}), usage_acc.artifacts_by_session())
        self.assertEqual(0, usage_acc.artifact_count())

    def test_arts_seq_moves_on_an_upsert(self):
        root, path, _ = self._project()
        with open(path, 'w') as f:
            for r in self._pub('t1', '2026-07-13T12:00:01Z',
                               {'slug': 's1', 'title': 'T', 'url': 'https://claude.ai/artifact/x'}):
                f.write(json.dumps(r) + '\n')
        self._sweep(root)
        self.assertGreater(usage_acc.ARTS_SEQ, self._seq)


@unittest.skipUnless(usage_acc.sqlite3 is not None, 'SQLite unavailable')
class PlanBackfillTests(unittest.TestCase):
    """The one-time `_backfill_plans` pass that fills the `plans` rollup."""
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch.object(config, 'INDEX_DB', os.path.join(self.tmp.name, 'index.db'))
        p.start(); self.addCleanup(p.stop)
        self.plan = os.path.join(self.tmp.name, 'repo', 'PLAN-b.md')

    def _transcript(self, rows):
        path = os.path.join(self.tmp.name, 't.jsonl')
        with open(path, 'w') as f:
            for r in rows:
                f.write(json.dumps(r) + '\n')
            f.write('x' * 4000 + '\n')          # padding so the cursor lands mid-file
        return path

    def _seed(self, db, path):
        size = os.path.getsize(path)
        db.execute('INSERT OR REPLACE INTO ucur(doc,sid,provider,who,path,dev,ino,size,'
                   'mtime_ns,offset,pending_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                   ('d1', 's1', '', '', path, 0, 0, size, 0, size, '{}'))

    def _bash_plan_rows(self):
        cmd = "cat > %s <<'EOF'\n# x\nEOF" % self.plan
        return [_use('b1', 'Bash', '2026-07-13T12:00:00Z', {'command': cmd}),
                _res('2026-07-13T12:00:01Z', 'b1', '')]

    def test_backfill_runs_once_then_stops(self):
        path = self._transcript(self._bash_plan_rows())
        with usage_acc._transaction() as db:
            self._seed(db, path)
            used = usage_acc._backfill_plans(db, 50 << 20, time.monotonic() + 2)
            meta = dict(db.execute("SELECT key,value FROM cache_meta "
                                   "WHERE key LIKE 'plans_backfill%'"))
        self.assertGreater(used, 0)
        self.assertEqual('1', meta.get('plans_backfill_done'))
        with usage_acc._transaction() as db:
            with mock.patch('builtins.open',
                            side_effect=AssertionError('backfill re-read after done')):
                self.assertEqual(0, usage_acc._backfill_plans(
                    db, 50 << 20, time.monotonic() + 2))

    def test_backfill_cursor_does_not_move_backwards(self):
        path = self._transcript([])
        size = os.path.getsize(path)
        saved = size - 10
        with usage_acc._transaction() as db:
            self._seed(db, path)
            db.execute("INSERT OR REPLACE INTO cache_meta(key,value) "
                       "VALUES('plans_backfill_doc','d1')")
            db.execute("INSERT OR REPLACE INTO cache_meta(key,value) "
                       "VALUES('plans_backfill_off',?)", (str(saved),))
            usage_acc._backfill_plans(db, 100, time.monotonic() + 2)
            off = int(dict(db.execute("SELECT key,value FROM cache_meta "
                                      "WHERE key='plans_backfill_off'"))['plans_backfill_off'])
        self.assertGreaterEqual(off, saved)

    def test_backfill_counts_a_bash_heredoc_plan_write(self):
        # `cat > PLAN.md <<'EOF'` serialises as `.md <<`, which the old `.md"` prefilter missed.
        path = self._transcript(self._bash_plan_rows())
        with usage_acc._transaction() as db:
            self._seed(db, path)
            usage_acc._backfill_plans(db, 50 << 20, time.monotonic() + 2)
        self.assertEqual({self.plan}, {p for p, _ in usage_acc.plan_paths_by_session()['s1']})


@unittest.skipUnless(usage_acc.sqlite3 is not None, 'SQLite unavailable')
class ApiErrorRollupTests(unittest.TestCase):
    """P1: the api-error rollup (`apierr`/`lastreq`, `api_errors`, retention, later-success
    clears, the model-sources wake). Temp dirs only; no synthetic message is ever stored."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = os.path.join(self.tmp.name, 'index.db')
        p = mock.patch.object(config, 'INDEX_DB', self.db)
        p.start()
        self.addCleanup(p.stop)

    def _req(self, model, ts=None):
        ts = ts or time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - 60))
        return {'type': 'api-request', 'timestamp': ts, 'params': {'model': model}}

    def _err(self, status, msg, ts=None, model='<synthetic>'):
        ts = ts or time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - 59))
        return {'type': 'assistant', 'isApiErrorMessage': True, 'timestamp': ts,
                'apiErrorStatus': status,
                'apiErrorParams': {'server_message': msg},
                'message': {'role': 'assistant', 'model': model, 'id': 'm1', 'content': []}}

    def _ok(self, ts=None):
        ts = ts or time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(time.time() - 58))
        return {'type': 'assistant', 'timestamp': ts,
                'message': {'role': 'assistant', 'model': 'claude-sonnet-5-5', 'id': 'mok',
                            'content': [], 'usage': {'input_tokens': 1, 'output_tokens': 1}}}

    def _sweep_ready(self):
        projects = os.path.join(self.tmp.name, 'projects')
        os.makedirs(os.path.join(projects, 'one'), exist_ok=True)
        path = os.path.join(projects, 'one', 'live.jsonl')
        return projects, path

    def _run(self, projects, rows):
        with open(os.path.join(projects, 'one', 'live.jsonl'), 'w') as f:
            for r in rows:
                f.write(json.dumps(r) + '\n')
        with mock.patch.object(config, 'PROJECTS', projects), \
             mock.patch.object(registry, 'PROVIDERS', [ClaudeProvider()]):
            for _ in range(6):
                state = usage_acc.sweep()
                if state['state'] == 'ready':
                    break
        return state

    def test_error_rollup_real_shapes_and_429_ignored(self):
        projects, _ = self._sweep_ready()
        rows = [
            self._req('amazon/ergo-1.0'),
            self._err(400, 'no healthy deployments'),
            self._req('vendor/two'),
            self._err(429, 'rate limit exceeded'),
            self._req('vendor/three'),
            self._err(403, 'forbidden'),
            self._req('vendor/four'),
            self._err(400, 'invalid model'),
        ]
        self.assertEqual('ready', self._run(projects, rows)['state'])
        out, max_t = usage_acc.api_errors(0)
        self.assertGreater(max_t, 0)
        self.assertEqual(
            {('amazon/ergo-1.0', 400, 'no_healthy'), ('vendor/three', 403, 'permission'),
             ('vendor/four', 400, 'not_aliased')},
            {(r['model'], r['status'], r['cls']) for r in out})
        # a 429 is never counted, and no message text outlives the classification
        self.assertFalse(any(r['status'] == 429 for r in out))
        for r in out:
            self.assertEqual({'t', 'model', 'status', 'cls', 'sid'}, set(r))

    def test_later_success_clears_prior_error(self):
        projects, _ = self._sweep_ready()
        rows = [
            self._req('amazon/ergo-1.0'),
            self._err(400, 'no healthy deployments'),
            self._req('amazon/ergo-1.0'),
            self._ok(),
        ]
        self.assertEqual('ready', self._run(projects, rows)['state'])
        out, _ = usage_acc.api_errors(0)
        self.assertEqual([], out)

    def test_retention_deletes_rows_older_than_seven_days(self):
        projects, _ = self._sweep_ready()
        # >7 days before now: the retention pass removes it in the same sweep that inserts it.
        rows = [self._req('amazon/ergo-1.0', ts='2026-12-20T08:00:00Z'),
                self._err(400, 'no healthy deployments', ts='2026-12-20T08:00:01Z')]
        self.assertEqual('ready', self._run(projects, rows)['state'])
        out, _ = usage_acc.api_errors(0)
        self.assertEqual([], out)

    def test_insert_wakes_model_sources(self):
        projects, _ = self._sweep_ready()
        rows = [self._req('amazon/ergo-1.0'), self._err(400, 'no healthy deployments')]
        with mock.patch('bob.models.sources_wake') as wake:
            self._run(projects, rows)
            wake.assert_called_once_with('apierr')

    def test_model_health_off_records_nothing_and_never_wakes(self):
        projects, _ = self._sweep_ready()
        rows = [self._req('amazon/ergo-1.0'), self._err(400, 'no healthy deployments')]
        with mock.patch.object(config, 'model_health', lambda: False), \
             mock.patch('bob.models.sources_wake') as wake:
            self.assertEqual('ready', self._run(projects, rows)['state'])
            self.assertEqual([], usage_acc.api_errors(0)[0])
            wake.assert_not_called()


@unittest.skipUnless(usage_acc.sqlite3 is not None, 'SQLite unavailable')
class ProxyAutocycleTests(unittest.TestCase):
    """P4: the automatic proxy restart — ≥2 no_healthy in 10 min for an explicit model_name while the
    proxy is stale or down asks for a cycle; a current proxy is never restarted; 1/600 s and 3/24 h
    per wrapper in mix.json `cycles`; BOB_PROXY_AUTOCYCLE=0 switches it off. Pure stubs, no real proxy."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.mix = os.path.join(self.tmp.name, 'mix.json')
        p = mock.patch.object(config, 'MIX_FILE', self.mix)
        p.start()
        self.addCleanup(p.stop)
        self.entry = {"path": "/b/claude-mix", "kind": "mix",
                      "config_dir": os.path.join(self.tmp.name, "claude-mix"),
                      "port": 4010, "aliases": [{"name": "amazon/ergo-1.0"}]}
        self.now = time.time()
        self.rollup = {"amazon/ergo-1.0": [
            {"cls": "no_healthy", "t": self.now - 60},
            {"cls": "no_healthy", "t": self.now - 30},
        ]}

    def _pass(self, running, aliases_pending=False):
        with mock.patch.object(models, "_apierr_rollup", lambda: (self.rollup, self.now)), \
             mock.patch.object(models, "_cached", lambda: [self.entry]), \
             mock.patch.object(models, "wrapper_entry", lambda p: self.entry), \
             mock.patch.object(models, "proxy_status",
                               lambda e: {"running": running, "aliases_pending": aliases_pending}), \
             mock.patch.object(models, "request_proxy_cycle") as cycle:
            models._autocycle_pass()
            return cycle

    def test_current_proxy_never_restarted_for_no_healthy(self):
        cycle = self._pass(running=True)
        cycle.assert_not_called()

    def test_stale_proxy_requests_a_cycle(self):
        cycle = self._pass(running=False)
        cycle.assert_called_once_with("/b/claude-mix", "no_healthy")

    def test_aliases_pending_proxy_requests_a_cycle(self):
        cycle = self._pass(running=True, aliases_pending=True)
        cycle.assert_called_once_with("/b/claude-mix", "no_healthy")

    def test_one_no_healthy_does_not_cycle(self):
        self.rollup = {"amazon/ergo-1.0": [{"cls": "no_healthy", "t": self.now - 60}]}
        cycle = self._pass(running=False)
        cycle.assert_not_called()

    def test_two_no_healthy_older_than_10_min_do_not_cycle(self):
        self.rollup = {"amazon/ergo-1.0": [
            {"cls": "no_healthy", "t": self.now - 700},
            {"cls": "no_healthy", "t": self.now - 800}]}
        cycle = self._pass(running=False)
        cycle.assert_not_called()

    def test_non_explicit_model_name_does_not_cycle(self):
        self.rollup = {"some/other-model": [
            {"cls": "no_healthy", "t": self.now - 60},
            {"cls": "no_healthy", "t": self.now - 30}]}
        cycle = self._pass(running=False)
        cycle.assert_not_called()

    def test_autocycle_off_requests_nothing(self):
        with mock.patch.object(config, "model_proxy_autocycle", lambda: False), \
             mock.patch.object(models, "_apierr_rollup", lambda: (self.rollup, self.now)), \
             mock.patch.object(models, "_cached", lambda: [self.entry]), \
             mock.patch.object(models, "wrapper_entry", lambda p: self.entry), \
             mock.patch.object(models, "proxy_status", lambda e: {"running": False, "aliases_pending": False}), \
             mock.patch.object(models, "request_proxy_cycle") as cycle:
            models._autocycle_pass()
            cycle.assert_not_called()

    def test_one_cycle_is_recorded(self):
        cycle = self._pass(running=False)
        cycle.assert_called_once()
        self.assertEqual(len(models._cycles().get("/b/claude-mix", [])), 1)

    def test_rate_limit_one_per_600s(self):
        store._update_json(config.MIX_FILE, lambda d: d.update({"cycles": {"/b/claude-mix": [self.now - 100]}}))
        cycle = self._pass(running=False)
        cycle.assert_not_called()

    def test_rate_limit_three_per_24h(self):
        store._update_json(config.MIX_FILE, lambda d: d.update(
            {"cycles": {"/b/claude-mix": [self.now - 3600, self.now - 1800, self.now - 700]}}))
        cycle = self._pass(running=False)
        cycle.assert_not_called()

    def test_old_cycles_outside_24h_do_not_count(self):
        store._update_json(config.MIX_FILE, lambda d: d.update(
            {"cycles": {"/b/claude-mix": [self.now - 25 * 3600, self.now - 26 * 3600, self.now - 27 * 3600]}}))
        cycle = self._pass(running=False)
        cycle.assert_called_once_with("/b/claude-mix", "no_healthy")


if __name__ == '__main__':
    unittest.main()
