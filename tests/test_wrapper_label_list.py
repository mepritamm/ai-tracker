"""Nonblocking, shared session-list wrapper labels."""
import os
import threading
from unittest import mock

from aitracker import config, models, registry
from aitracker.providers import claude
from tests.test_models import _Resume, SID, OR_TEXT


class _Rows:
    def __init__(self, prefix, rows):
        self.prefix, self.rows = prefix, rows

    def available(self):
        return True

    def list(self):
        return [dict(row) for row in self.rows]

    def parse(self, sid):
        return claude.ClaudeProvider().parse(sid)


class TestWrapperLabelList(_Resume):
    def setUp(self):
        super().setUp()
        self.session(SID, 'claude-opus-5-5')
        self.rows = [
            _Rows('', [{'id': SID, 'model': 'claude-opus-5-5', 'mtime': 100}]),
            _Rows('auggie:', [{'id': 'auggie:1', 'mtime': 99}]),
            _Rows('augment-vscode:', [{'id': 'augment-vscode:1', 'mtime': 98}]),
            _Rows('augment-cursor:', [{'id': 'augment-cursor:1', 'mtime': 97}]),
        ]
        self.provider_patch = mock.patch.object(registry, 'PROVIDERS', self.rows)
        self.provider_patch.start()
        self.addCleanup(self.provider_patch.stop)
        self.stop_worker = mock.patch.object(models, '_wl_start_locked')
        self.stop_worker.start()
        self.addCleanup(self.stop_worker.stop)
        self.clear_cache()
        self.addCleanup(self.clear_cache)

    @staticmethod
    def clear_cache():
        with models._WL_LOCK:
            models._WL.clear()
            models._WL_Q.clear()
            models._WL_ACTIVE.clear()
            models._WL_THREAD['t'] = None

    @staticmethod
    def row():
        return next(r for r in registry.all_sessions() if r['id'] == SID)

    def test_claude_row_has_wrapper_key_auggie_null(self):
        rows = registry.all_sessions()
        self.assertTrue(all('wrapper' in r and r['wrapper'] is None for r in rows))
        self.assertEqual(list(models._WL_Q), [SID])
        models._wl_drain()
        self.assertEqual(self.row()['wrapper'], models.public_wrapper(models.wrapper_for(SID, 'claude-opus-5-5')))

    def test_auggie_detail_includes_null_job_gateway(self):
        provider = self.rows[1]
        with mock.patch.object(provider, 'parse', return_value={'meta': {}}):
            meta = registry.parse_any('auggie:1')['meta']
        self.assertIn('job_gateway', meta)
        self.assertIsNone(meta['job_gateway'])

    def test_list_and_detail_converge(self):
        for case in ('plain', 'mix', 'or-lib', 'created', 'missing', 'conflict', 'guess'):
            with self.subTest(case=case):
                self.clear_cache()
                self.session(SID, 'claude-opus-5-5')
                claude._ROUTE_HEAD.clear()
                claude._TAIL_MEMO.clear()
                with mock.patch.object(models, 'mix_record', return_value=None):
                    if case == 'plain':
                        self.route(SID, 'anthropic', 'login')
                    elif case in ('mix', 'created', 'missing'):
                        self.route(SID)
                    elif case == 'or-lib':
                        self.route(SID, 'customEndpoint', 'token')
                    elif case == 'conflict':
                        self.route(SID, 'anthropic', 'login')
                if case == 'or-lib':
                    path = self.wrapper('claude-or', OR_TEXT)
                    config.OPENROUTER_LAUNCHER = path
                    models.discover(refresh=True, wait=True)
                record = {'wrapper': self.mix_path}
                if case == 'missing':
                    record = {'wrapper': os.path.join(self.bin, 'claude-missing')}
                elif case in ('plain', 'or-lib', 'guess'):
                    record = None
                with mock.patch.object(models, 'mix_record', return_value=record):
                    self.row()
                    models._wl_drain()
                    label = self.row()['wrapper']
                    detail = registry.parse_any(SID)['meta']['wrapper']
                    self.assertEqual(label, detail)
                    self.assertEqual(set(label), {'name', 'path', 'kind', 'source', 'confidence', 'note', 'error'})

    def test_request_thread_never_resolves(self):
        self.stop_worker.stop()
        entered, release = threading.Event(), threading.Event()
        caller = threading.current_thread()
        threads = []
        def resolve(*args):
            threads.append(threading.current_thread())
            entered.set()
            release.wait(3)
            return {'name': 'x', 'confidence': 'exact'}
        with mock.patch.object(models, 'wrapper_for', side_effect=resolve):
            try:
                self.assertIsNone(self.row()['wrapper'])
                self.assertTrue(entered.wait(2))
                self.assertNotIn(caller, threads)
            finally:
                release.set()
                models._wl_drain()

    def test_invalidation(self):
        self.row()
        models._wl_drain()
        self.row()
        self.assertFalse(models._WL_Q)
        r = self.rows[0].rows[0]
        r['mtime'] += 1
        self.row()
        self.assertIn(SID, models._WL_Q)
        models._wl_drain()
        models.record_session(SID, self.mix_path, {}, '')
        self.row()
        self.assertIn(SID, models._WL_Q)
        models._wl_drain()
        models._SCAN['sig'] = 'changed'
        self.row()
        self.assertIn(SID, models._WL_Q)
        models._wl_drain()
        config.MIX_WRAPPER = 'changed'
        self.row()
        self.assertIn(SID, models._WL_Q)
        models._wl_drain()
        config.OPENROUTER_LAUNCHER = 'changed'
        self.row()
        self.assertIn(SID, models._WL_Q)

    def test_no_op_rescan_keeps_entries(self):
        self.row()
        models._wl_drain()
        sig = models._SCAN['sig']
        models.discover(refresh=True, wait=True)
        self.assertEqual(models._SCAN['sig'], sig)
        self.row()
        self.assertFalse(models._WL_Q)

    def test_non_exact_retries_after_window_and_exact_kept(self):
        with mock.patch.object(models.time, 'time', return_value=1000) as clock:
            with mock.patch.object(models, 'wrapper_for', return_value={'name': 'guess', 'confidence': 'guess'}):
                self.row()
                models._wl_drain()
                clock.return_value += models.WL_RETRY_S - 1
                self.row()
                self.assertFalse(models._WL_Q)
                clock.return_value += 1
                self.row()
                self.assertIn(SID, models._WL_Q)
            with mock.patch.object(models, 'wrapper_for', return_value={'name': 'exact', 'confidence': 'exact'}):
                models._wl_drain()
                clock.return_value += models.WL_RETRY_S * 2
                self.row()
                self.assertFalse(models._WL_Q)

    def test_detail_seed_adopted(self):
        self.route(SID, 'anthropic', 'login')
        label = registry.parse_any(SID)['meta']['wrapper']
        with mock.patch.object(models, 'wrapper_for', side_effect=AssertionError('list resolved')):
            self.assertEqual(self.row()['wrapper'], label)
            self.assertFalse(models._WL_Q)

    def test_bounded(self):
        for i in range(models.WL_MAX + 10):
            models.wrapper_label(str(i), '', 1, None)
        self.assertEqual(len(models._WL_Q), models.WL_MAX)
        models._wl_drain()
        self.assertEqual(len(models._WL), models.WL_MAX)
        for i in range(models.WL_MAX + 10):
            models.remember_wrapper('detail'+str(i), {'confidence': 'exact'})
        self.assertEqual(len(models._WL), models.WL_MAX)

    def test_cold_scan_signature_changes_only_with_content(self):
        with mock.patch.object(models, '_scan', return_value=[]):
            models._scan_job()
        empty_sig = models._SCAN['sig']
        self.row()
        models._wl_drain()
        with mock.patch.object(models, '_scan', return_value=[{'path': '/x', 'kind': 'mix', 'port': 4010,
                                                               'aliases': [{'name': 'a'}]}]):
            models._scan_job()
        self.assertNotEqual(models._SCAN['sig'], empty_sig)
        self.row()
        self.assertIn(SID, models._WL_Q)

    def test_returning_to_cached_key_cancels_older_pending_key(self):
        with mock.patch.object(models, 'wrapper_for', return_value={'name': 'first', 'confidence': 'exact'}):
            self.row()
            models._wl_drain()
            self.rows[0].rows[0]['mtime'] += 1
            self.row()
            self.assertIn(SID, models._WL_Q)
            self.rows[0].rows[0]['mtime'] -= 1
            self.assertEqual(self.row()['wrapper']['name'], 'first')
            self.assertNotIn(SID, models._WL_Q)

    def test_detail_wins_over_older_inflight_result(self):
        self.stop_worker.stop()
        entered, release = threading.Event(), threading.Event()
        def resolve(*args):
            entered.set()
            release.wait(3)
            return {'name': 'old', 'confidence': 'exact'}
        with mock.patch.object(models, 'wrapper_for', side_effect=resolve):
            try:
                self.row()
                self.assertTrue(entered.wait(2))
                models.remember_wrapper(SID, {'name': 'fresh', 'confidence': 'exact'})
            finally:
                release.set()
                models._wl_drain()
        self.assertEqual(self.row()['wrapper']['name'], 'fresh')
