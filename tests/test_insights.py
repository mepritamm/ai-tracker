import unittest
from unittest import mock

from aitracker import insights, tindex, usage_acc


NOW = 1735819200  # 2025-01-02 12:00 UTC


def data():
    return {'minutes': [
        {'sid': 'c', 'minute': NOW-3600, 'model': 'opus', 'who': '', 'usd': 2., 'priced': 1, 'unpriced': 0},
        {'sid': 'c', 'minute': NOW-3500, 'model': 'opus', 'who': 'agent', 'usd': 1., 'priced': 1, 'unpriced': 0},
        {'sid': 'auggie:a', 'minute': NOW-3400, 'model': 'aug', 'who': '', 'usd': .5, 'priced': 1, 'unpriced': 0},
    ], 'tools': [{'sid': 'c', 'server': 'work', 'name': 'read', 'n': 4},
                 {'sid': 'auggie:a', 'server': '', 'name': 'edit', 'n': 1}],
        'commands': [{'sid': 'c', 'head': 'git', 'dur_ms': 100, 'err': 1},
                     {'sid': 'c', 'head': 'git', 'dur_ms': 200, 'err': 0},
                     {'sid': 'auggie:a', 'head': 'test', 'dur_ms': 50, 'err': 1}],
        'spans': [{'sid': 'c', 't0': NOW-30, 't1': NOW+10, 'who': ''},
                  {'sid': 'c', 't0': NOW-10, 't1': NOW, 'who': 'agent'},
                  {'sid': 'auggie:a', 't0': NOW-20, 't1': NOW, 'who': ''}],
        'images': [], 'sources': {'c': {'provider': '', 'path': '/irrelevant'},
                                  'auggie:a': {'provider': 'auggie:', 'path': '/irrelevant'}},
        'built_pct': 80, 'oversized': 3, 'rebuilt_at': NOW-86400, 'note': '', 'series': []}


class InsightsTest(unittest.TestCase):
    def build(self, raw=None, days=2, tz=0):
        with mock.patch.object(usage_acc, 'rollups', return_value=data() if raw is None else raw), \
             mock.patch.object(insights, '_configured', return_value={'work', 'unused'}):
            return insights.build(days, tz, now=NOW)

    def test_spend_includes_both_providers_and_agent(self):
        result = self.build()
        self.assertEqual(result['spend']['total'], 3.5)
        self.assertEqual([(x['model'], x['who'], x['usd']) for x in result['spend']['buckets'][0]['series']],
                         [('aug', '', .5), ('opus', '', 2.), ('opus', 'agent', 1.)])

    def test_tools_grouping_and_dead_weight(self):
        result = self.build()['tools']
        self.assertEqual([(r['server'], r['name'], r['count']) for r in result['items']],
                         [('work', 'read', 4), ('auggie', 'edit', 1)])
        self.assertEqual(result['dead_weight'], ['unused'])

    def test_failures_and_percentiles(self):
        result = self.build()['commands']
        self.assertEqual(result[0], {'head': 'git', 'count': 2, 'failures': 1, 'p50_ms': 100, 'p95_ms': 200})
        self.assertEqual(result[1]['head'], 'test')

    def test_timeline_keeps_sessions_and_agents(self):
        rows = self.build()['timeline']
        self.assertEqual({r['sid'] for r in rows}, {'c', 'auggie:a'})
        self.assertEqual([s['who'] for r in rows if r['sid'] == 'c' for s in r['spans']], ['', 'agent'])

    def test_rebuilt_note_and_oversized(self):
        result = self.build()
        self.assertEqual(result['note'], 'costs before 2025-01-01 12:00 were computed when the cache was initialized or rebuilt')
        self.assertEqual(result['oversized'], 3)
        self.assertEqual(result['built_pct'], 80)
        self.assertIs(result['ready'], True)

    def test_spend_warns_about_copied_history(self):
        result = self.build()
        self.assertIn('Resumed or forked sessions that copy history can count it again (typically a few percent)', result['spend']['caveat'])

    def test_rebuild_before_window_has_no_note(self):
        raw = data(); raw['rebuilt_at'] = NOW - 3 * 86400
        self.assertEqual('', self.build(raw, days=2)['note'])

    def test_no_lock_never_synthesizes_a_series(self):
        raw = data(); raw['note'] = 'Usage cache unavailable: ' + tindex.NO_FILE_LOCK + '.'
        result = self.build(raw)
        self.assertEqual(result['note'], 'Usage history unavailable on this platform (no file locking)')
        self.assertIs(result['ready'], False)
        self.assertEqual(result['spend']['buckets'], [])
        self.assertEqual(result['tools']['items'], [])
        self.assertEqual(result['commands'], [])
        self.assertEqual(result['timeline'], [])

    def test_other_unavailable_note_is_not_ready(self):
        raw = data(); raw['note'] = 'An unavailable cache'
        result = self.build(raw)
        self.assertIs(result['ready'], False)
        self.assertEqual(result['note'], 'An unavailable cache')

    def test_bounded_days(self):
        for n in (0, 91):
            with self.assertRaises(ValueError): self.build(days=n)

    def test_day_bucketing_respects_timezone(self):
        result = self.build(days=3, tz=-120)
        self.assertEqual(result['spend']['bucket_size'], 'day')
        self.assertEqual(result['spend']['buckets'][0]['label'], '2025-01-02')

    def test_empty_rollup_has_no_fabricated_buckets(self):
        raw = data(); raw.update(minutes=[], tools=[], commands=[], spans=[], rebuilt_at=None, oversized=0)
        result = self.build(raw)
        self.assertEqual(result['spend']['buckets'], [])
        self.assertEqual(result['spend']['total'], 0)

class InsightsIntegrationTests(unittest.TestCase):
    def test_both_providers_through_real_rollups(self):
        import os, tempfile
        from aitracker import config
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, 'INDEX_DB', os.path.join(d, 'i.db')):
            with usage_acc._transaction() as db:
                for doc, sid, provider in [('a', 'c', ''), ('b', 'auggie:a', 'auggie:')]:
                    db.execute('INSERT INTO ucur(doc,sid,provider,who,path,dev,ino,size,mtime_ns,offset,pending_json) VALUES(?,?,?,?,?,0,0,0,0,0,?)',
                               (doc, sid, provider, '', '/fixture', '{}'))
                usage_acc._apply_events(db, 'a', 'c', '', [{'kind': 'billing', 'time': NOW-100, 'usd': 2, 'model': 'a'}, {'kind': 'tool', 'time': NOW-100, 'name': 'read', 'server': 'work'}])
                usage_acc._apply_events(db, 'b', 'auggie:a', '', [{'kind': 'billing', 'time': NOW-100, 'usd': .5, 'model': 'b'}, {'kind': 'tool', 'time': NOW-100, 'name': 'edit', 'server': ''}])
            with mock.patch.object(insights, '_configured', return_value=set()):
                result = insights.build(1, 0, now=NOW)
            self.assertEqual(result['spend']['total'], 2.5)
            self.assertEqual({x['server'] for x in result['tools']['items']}, {'work', 'auggie'})

    def test_synthetic_usage_does_not_enter_legend(self):
        import os, tempfile
        from aitracker import config
        from aitracker.providers.claude import _usage_line_events
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config, 'INDEX_DB', os.path.join(d, 'i.db')):
            with usage_acc._transaction() as db:
                db.execute("INSERT INTO ucur(doc,sid,provider,who,path,dev,ino,size,mtime_ns,offset,pending_json) VALUES('a','c','','','/fixture',0,0,0,0,0,'{}')")
                events = _usage_line_events({'timestamp': '2025-01-02T11:00:00Z', 'message': {'id': 'e', 'model': '<synthetic>', 'usage': {'input_tokens': 0}}}, 1, 0, {})
                self.assertFalse(any(event['kind'] == 'usage' for event in events))
                usage_acc._apply_events(db, 'a', 'c', '', events)
            with mock.patch.object(insights, '_configured', return_value=set()):
                result = insights.build(1, 0, now=NOW)
            self.assertEqual([], result['spend']['legend'])

    def test_actual_missing_lock_produces_empty_results(self):
        with mock.patch.object(tindex, 'fcntl', None):
            result = insights.build(1, 0, now=NOW)
        self.assertEqual(result['note'], 'Usage history unavailable on this platform (no file locking)')
        self.assertIs(result['ready'], False)
        self.assertEqual(result['spend']['buckets'], [])
        self.assertEqual(result['timeline'], [])

    def test_historical_configured_servers_uses_cache_sources(self):
        sources = {'c': {'provider': '', 'path': '/session'}, 'auggie:a': {'provider': 'auggie:', 'path': '/aug'}}
        with mock.patch.object(insights.claude, '_session_meta', return_value={'cwd': '/project'}) as meta, \
             mock.patch.object(insights.claude, 'mcp_configured', return_value=[{'name': 'example'}]):
            self.assertEqual(insights._configured(sources, {'c', 'auggie:a'}), {'example'})
            meta.assert_called_once_with('/session')

    def test_page_contains_navigation_and_usage_renderer(self):
        from aitracker import page, server
        html = page.build_page()
        self.assertIn('/api/insights', server._RO_GET_ALLOW)
        for item in ('cr-view-insights', "label: 'Insights'", 'classicInsights', 'oversized records skipped', '#cr-view-insights { overflow:auto; }'):
            self.assertIn(item, html)

class InsightsRouteTests(unittest.TestCase):
    def test_route_bounds_and_readonly_access(self):
        import http.client, json, threading
        from aitracker import config, server
        from tests.test_pending_routes_matrix import _RemotePeer
        with mock.patch.object(config, 'AUTH', ''), mock.patch.object(server, 'PAGE', 'test', create=True):
            srv = server.Server(('127.0.0.1', 0), _RemotePeer)
            thread = threading.Thread(target=srv.serve_forever, daemon=True); thread.start()
            try:
                for query, expected in [('days=0', 400), ('days=91', 400), ('days=7&tz=0', 200)]:
                    c = http.client.HTTPConnection('127.0.0.1', srv.server_address[1]); c.request('GET', '/api/insights?' + query)
                    r = c.getresponse(); payload = json.loads(r.read()); c.close()
                    self.assertEqual(r.status, expected)
                    if expected == 200: self.assertIn('spend', payload)
            finally:
                srv.shutdown(); srv.server_close(); thread.join()

class InsightsEdgeTests(unittest.TestCase):
    build = InsightsTest.build
    def test_agents_share_one_model_series(self):
        raw = data()
        raw['minutes'].append({'sid':'c', 'minute':NOW-3500, 'model':'opus', 'who':'different-agent', 'usd':2, 'unpriced':0})
        result = self.build(raw)['spend']
        self.assertEqual([r['usd'] for r in result['buckets'][0]['series'] if r['model']=='opus' and r['who']=='agent'], [3.])

    def test_requested_day_clips_spans_and_dates_outside_window_fail(self):
        raw = data(); start = 1735776000
        raw['spans'] = [{'sid':'c', 't0': start-20, 't1': start+20, 'who':''}]
        with mock.patch.object(usage_acc, 'rollups', return_value=raw), mock.patch.object(insights, '_configured', return_value=set()):
            result = insights.build(1, 0, now=NOW, day='2025-01-02')
            self.assertEqual(result['timeline'][0]['spans'][0]['t0'], start)
            with self.assertRaises(ValueError): insights.build(1, 0, now=NOW, day='2024-12-20')
