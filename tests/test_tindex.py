import contextlib
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from aitracker import config, tindex
from aitracker.providers.base import Provider

INDEX_DB = config.INDEX_DB   # before any test repoints it


class FixtureProvider(Provider):
    prefix = "fixture:"

    def __init__(self, root):
        self.root = root

    def index_docs(self):
        return [(self.prefix + name, os.path.join(self.root, name))
                for name in sorted(os.listdir(self.root)) if name.endswith('.txt')]

    def index_text(self, path, offset, ino, max_bytes, deadline):
        st = os.stat(path)
        if ino and (st.st_ino != ino or st.st_size < offset):
            return 0, [], True
        with open(path, 'rb') as fh:
            fh.seek(offset)
            data = fh.read(max_bytes)
        end = data.rfind(b'\n') + 1
        return offset + end, data[:end].decode().splitlines(), False


class LineProvider(FixtureProvider):
    """Emits (text, pos, length) like an append-only line log."""

    def index_text(self, path, offset, ino, max_bytes, deadline):
        end, texts, restart = super().index_text(path, offset, ino, max_bytes, deadline)
        items, pos = [], offset
        for text in texts:
            length = len(text.encode()) + 1
            items.append((text, pos, length))
            items.append((text + ' twin', pos, length))   # one line, several chunks
            pos += length
        return end, items, restart


class IndexAvailabilityTest(unittest.TestCase):
    def test_index_lives_beside_the_package_and_out_of_git(self):
        # Beside the package an update finds it again; ignored, it never enters a commit or a wheel.
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.assertEqual(os.path.join(here, 'aitracker', 'index.db'), INDEX_DB)
        with open(os.path.join(here, '.gitignore')) as f:
            self.assertIn('index.db*', f.read().split())

    def test_legacy_corruption_classification(self):
        import sqlite3
        self.assertTrue(tindex.is_corrupt(sqlite3.DatabaseError('file is not a database')))
        self.assertTrue(tindex.is_corrupt(sqlite3.DatabaseError('database disk image is malformed')))
        self.assertFalse(tindex.is_corrupt(sqlite3.OperationalError('database is locked')))

    @unittest.skipUnless(tindex.fcntl, 'directory flock unavailable')
    def test_legacy_error_quarantines_bad_database(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as root, \
             mock.patch.object(config, 'INDEX_DB', os.path.join(root, 'index.db')), \
             mock.patch.object(tindex, '_STATE', dict(tindex._STATE)), \
             mock.patch.object(tindex, 'available', return_value=(True, '')), \
             mock.patch.object(tindex, '_writer', side_effect=sqlite3.DatabaseError('file is not a database')):
            self.assertEqual('building', tindex.sweep()['state'])
            self.assertTrue(os.path.isfile(config.INDEX_DB + '.bad'))

    def test_worker_survives_unexpected_sweep_failure(self):
        class FakeThread:
            def __init__(self, target, **kwargs): self.target = target
            def start(self):
                with self_test.assertRaises(StopIteration): self.target()
        self_test = self
        with mock.patch.object(tindex, '_STARTED', False), \
             mock.patch.object(tindex, '_STATE', dict(tindex._STATE)), \
             mock.patch.object(tindex, 'available', return_value=(True, '')), \
             mock.patch.object(tindex, 'sweep', side_effect=[RuntimeError('private'), lambda: None]) as sweep, \
             mock.patch.object(tindex.time, 'sleep', side_effect=[None, StopIteration]), \
             mock.patch.object(tindex.threading, 'Thread', FakeThread):
            self.assertTrue(tindex._real_start())
            self.assertEqual(2, sweep.call_count)
            self.assertEqual('RuntimeError', tindex._STATE['reason'])

    @unittest.skipUnless(tindex.fcntl, 'directory flock unavailable')
    def test_busy_directory_lock_is_not_unavailable(self):
        with tempfile.TemporaryDirectory() as root, \
             mock.patch.object(config, 'INDEX_DB', os.path.join(root, 'index.db')), \
             mock.patch.object(tindex, '_STATE', dict(tindex._STATE, state='idle', reason='')), \
             mock.patch.object(tindex, 'available', return_value=(True, '')):
            lock = tindex._lock_dbfile()
            try:
                status = tindex.sweep()
                self.assertNotEqual('unavailable', status['state'])
                self.assertNotEqual('BlockingIOError', status['reason'])
            finally:
                os.close(lock[0])

    def test_status_without_flock_is_unavailable_before_worker_start(self):
        with mock.patch.object(tindex, '_STATE', dict(tindex._STATE, state='idle', reason='not built')), \
             mock.patch.object(tindex, '_PROBE', (False, 'fts unavailable')), \
             mock.patch.object(tindex, 'fcntl', None):
            state = tindex.status()
            self.assertEqual(('unavailable', 'no file locking on this platform'), (state['state'], state['reason']))
            self.assertFalse(tindex.start())
            self.assertIsNone(tindex.shortlist('fixture:', ['alpha']))

    def test_missing_fts_is_reported_although_no_worker_starts(self):
        with mock.patch.object(tindex, '_STARTED', False), \
             mock.patch.object(tindex, '_STATE', dict(tindex._STATE, state='idle', reason='not built')), \
             mock.patch.object(tindex, '_PROBE', (False, 'fts unavailable')):
            self.assertFalse(tindex._real_start())
            if tindex.fcntl:
                self.assertEqual(('unavailable', 'fts unavailable'), (tindex.status()['state'], tindex.status()['reason']))

    def test_no_flock_does_not_start_index_worker(self):
        with mock.patch.object(tindex, '_STARTED', False), \
             mock.patch.object(tindex, '_PROBE', (True, '')), \
             mock.patch.object(tindex, 'fcntl', None), \
             mock.patch.object(tindex.threading, 'Thread') as thread:
            self.assertFalse(tindex._real_start())
            thread.assert_not_called()


class IndexTest(unittest.TestCase):
    def setUp(self):
        if not tindex.available()[0]:
            self.skipTest("contentless trigram index unavailable")
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.db = os.path.join(self.root, 'index.db')
        self.patch_db = mock.patch.object(config, 'INDEX_DB', self.db)
        self.patch_db.start()
        self.provider = FixtureProvider(self.root)
        self.patch_providers = mock.patch('aitracker.registry.PROVIDERS', [self.provider])
        self.patch_providers.start()

    def tearDown(self):
        self.patch_providers.stop()
        self.patch_db.stop()
        self.tmp.cleanup()

    def file(self, name, data):
        path = os.path.join(self.root, name)
        with open(path, 'wb') as fh:
            fh.write(data)
        return path

    def test_no_directory_lock_disables_writer_and_falls_back_to_scan(self):
        self.file('one.txt', b'alpha\n')
        with mock.patch.object(tindex, '_STATE', dict(tindex._STATE)), \
             mock.patch.object(tindex, '_lock_dbfile', return_value=None):
            state = tindex.sweep()
            self.assertEqual(('unavailable', 'no file locking on this platform'), (state['state'], state['reason']))
            self.assertFalse(os.path.exists(self.db))
            self.assertIsNone(tindex.shortlist('fixture:', ['alpha']))

    def test_different_chunks_are_intersected_and_content_not_stored(self):
        self.file('one.txt', b'first alpha entry\nsecond omega entry\n')
        self.file('two.txt', b'only alpha entry\n')
        tindex.sweep()
        self.assertEqual({'fixture:one.txt'}, tindex.shortlist('fixture:', ['alpha', 'omega']))
        self.assertEqual(0o600, os.stat(self.db).st_mode & 0o777)
        with open(self.db, 'rb') as fh:
            self.assertNotIn(b'first alpha entry', fh.read())

    def test_freshness_and_incremental_partial_line(self):
        path = self.file('one.txt', b'alpha\n')
        tindex.sweep()
        self.assertEqual({'fixture:one.txt'}, tindex.shortlist('fixture:', ['alpha']))
        with open(path, 'ab') as fh:
            fh.write(b'omega')
        self.assertEqual({'fixture:one.txt'}, tindex.shortlist('fixture:', ['omega']))
        tindex.sweep()
        self.assertEqual({'fixture:one.txt'}, tindex.shortlist('fixture:', ['omega']))
        with open(path, 'ab') as fh:
            fh.write(b'\n')
        tindex.sweep()
        self.assertEqual({'fixture:one.txt'}, tindex.shortlist('fixture:', ['omega']))
        self.file('new.txt', b'omega\n')
        self.assertEqual({'fixture:one.txt', 'fixture:new.txt'}, tindex.shortlist('fixture:', ['omega']))

    def test_changed_new_and_partial_candidates_and_cap(self):
        original = self.file('a.txt', b'alpha\n')
        self.file('b.txt', b'beta\n')
        tindex.sweep()
        self.file('a.txt', b'newer words\n')
        self.file('c.txt', b'other words\n')
        with mock.patch.object(tindex, '_DIRECT_SCAN_CAP', 2):
            self.assertEqual({'fixture:a.txt', 'fixture:c.txt'}, tindex.shortlist('fixture:', ['missing']))
            self.file('d.txt', b'still newer\n')
            self.assertIsNone(tindex.shortlist('fixture:', ['missing']))
        self.assertTrue(os.path.exists(original))

    def test_truncation_and_deletion_remove_postings(self):
        path = self.file('one.txt', b'alpha alpha\n')
        tindex.sweep()
        self.file('one.txt', b'omega\n')
        tindex.sweep()
        self.assertEqual(set(), tindex.shortlist('fixture:', ['alpha']))
        self.assertEqual({'fixture:one.txt'}, tindex.shortlist('fixture:', ['omega']))
        os.unlink(path)
        self.assertEqual(set(), tindex.shortlist('fixture:', ['omega']))
        tindex.sweep()
        self.assertEqual(set(), tindex.shortlist('fixture:', ['omega']))

    def test_oversized_record_is_a_direct_scan_candidate_without_blocking_index(self):
        large = self.file('00-big.txt', b'first\noversizedneedle and other text\n')
        self.file('01-small.txt', b'alpha\n')
        for _ in range(5):
            state = tindex.sweep(budget_bytes=10)
            if state['state'] == 'ready':
                break
        candidates = tindex.shortlist('fixture:', ['alpha'])
        self.assertEqual({'fixture:00-big.txt', 'fixture:01-small.txt'}, candidates)
        with open(large, encoding='utf-8') as f:
            self.assertNotIn('alpha', f.read())
        self.assertEqual({'fixture:00-big.txt'}, tindex.shortlist('fixture:', ['oversizedneedle']))
        with open(large, 'ab') as f:
            f.write(b'newly appended data\n')
        # A changing skipped file is scanned directly, not a reason to abandon
        # the indexed candidates for the rest of the provider.
        self.assertEqual({'fixture:00-big.txt', 'fixture:01-small.txt'},
                         tindex.shortlist('fixture:', ['alpha']))
        self.file('00-big.txt', b'epsilon\n')
        tindex.sweep(budget_bytes=10)
        self.assertEqual({'fixture:01-small.txt'}, tindex.shortlist('fixture:', ['alpha']))
        self.assertEqual({'fixture:00-big.txt'}, tindex.shortlist('fixture:', ['epsilon']))

    def test_oversized_record_after_smaller_file_cannot_starve_later_files(self):
        self.file('00-small.txt', b'alpha\n')
        self.file('01-big.txt', b'oversizedneedle and other text\n')
        self.file('02-last.txt', b'omega\n')
        tindex.sweep(budget_bytes=10)
        tindex.sweep(budget_bytes=10)
        self.assertEqual({'fixture:01-big.txt', 'fixture:02-last.txt'},
                         tindex.shortlist('fixture:', ['omega']))

    def test_failed_index_extractors_still_consume_read_budget(self):
        self.file('a.txt', b'x' * 200)
        self.file('b.txt', b'x' * 200)
        calls = []
        class Broken(FixtureProvider):
            def index_text(self, path, offset, ino, max_bytes, deadline):
                with open(path, 'rb') as f:
                    calls.append(len(f.read(max_bytes)))
                raise ValueError('malformed')
        with mock.patch('aitracker.registry.PROVIDERS', [Broken(self.root)]):
            tindex.sweep(budget_bytes=100)
        self.assertEqual([100], calls)

    def _complete_of(self, sid):
        with tindex.sqlite3.connect(self.db) as db:
            row = db.execute('SELECT complete FROM docs WHERE sid=?', (sid,)).fetchone()
        return row and row[0]

    def test_stable_malformed_document_scans_directly_and_does_not_stall_ready(self):
        self.file('00-good.txt', b'alpha\n')
        self.file('01-bad.txt', b'malformed\n')
        class OneBad(FixtureProvider):
            def index_text(self, path, offset, ino, max_bytes, deadline):
                if path.endswith('01-bad.txt'):
                    raise ValueError('malformed exchange')
                return FixtureProvider.index_text(self, path, offset, ino, max_bytes, deadline)
        with mock.patch('aitracker.registry.PROVIDERS', [OneBad(self.root)]):
            result = tindex.sweep()
            self.assertEqual(('ready', 0), (result['state'], result['pending']))
            self.assertEqual(2, self._complete_of('fixture:01-bad.txt'))  # always scanned directly
            self.assertIn('fixture:01-bad.txt', tindex.shortlist('fixture:', ['malformed']))

    def test_malformed_document_that_changed_during_read_is_retried(self):
        path = self.file('01-bad.txt', b'malformed\n')
        class Growing(FixtureProvider):
            def index_text(self, p, offset, ino, max_bytes, deadline):
                with open(p, 'ab') as fh:
                    fh.write(b'more\n')  # a rewrite in progress
                raise ValueError('malformed exchange')
        with mock.patch('aitracker.registry.PROVIDERS', [Growing(self.root)]):
            result = tindex.sweep()
        self.assertEqual('building', result['state'])
        self.assertIsNone(self._complete_of('fixture:01-bad.txt'))
        self.assertTrue(os.path.exists(path))

    def test_duplicate_ids_always_scan_and_resume_indexing_after_removal(self):
        a = self.file('a.txt', b'alpha\n')
        b = self.file('b.txt', b'beta\n')
        unique = self.file('c.txt', b'gamma\n')
        with mock.patch.object(self.provider, 'index_docs', return_value=[('same', a), ('unique', unique)]) as docs:
            tindex.sweep()
            self.assertEqual({'same'}, tindex.shortlist('fixture:', ['alpha']))
            docs.return_value = [('same', a), ('same', b), ('unique', unique)]
            self.assertEqual({'same'}, tindex.shortlist('fixture:', ['beta']))
            result = tindex.sweep()
            self.assertEqual('ready', result['state'])
            self.assertEqual({'same'}, tindex.shortlist('fixture:', ['beta']))
            self.assertEqual({'same', 'unique'}, tindex.shortlist('fixture:', ['gamma']))
            docs.return_value = [('same', b), ('unique', unique)]
            self.assertEqual({'same'}, tindex.shortlist('fixture:', ['beta']))
            tindex.sweep()
            self.assertEqual({'same'}, tindex.shortlist('fixture:', ['beta']))
            self.assertEqual(set(), tindex.shortlist('fixture:', ['alpha']))

    def test_malformed_provider_enumeration_falls_back_without_worker_crash(self):
        with mock.patch.object(self.provider, 'index_docs', side_effect=ValueError('bad enumeration')):
            self.assertEqual('unavailable', tindex.sweep()['state'])
            self.assertIsNone(tindex.shortlist('fixture:', ['alpha']))

    def test_concurrent_search_reports_are_isolated(self):
        ready = threading.Barrier(2)
        done = threading.Barrier(2)
        reports = {}
        def run(name, used):
            with tindex.search_report() as report:
                ready.wait(timeout=5)
                tindex.note_search(used, truncated=used)
                done.wait(timeout=5)
                reports[name] = dict(report)
        a = threading.Thread(target=run, args=('indexed', True))
        b = threading.Thread(target=run, args=('scan', False))
        a.start(); b.start(); a.join(timeout=10); b.join(timeout=10)
        self.assertEqual({'used': True, 'scan': False, 'truncated': True}, reports['indexed'])
        self.assertEqual({'used': False, 'scan': True, 'truncated': False}, reports['scan'])

    def test_schema_bump_rebuild_keeps_independent_tables(self):
        path = self.file('one.txt', b'alpha\n')
        tindex.sweep()
        before = os.stat(path)
        with tindex.sqlite3.connect(self.db) as db:
            db.execute('CREATE TABLE independent_usage (n INTEGER)')
            db.execute('INSERT INTO independent_usage VALUES (7)')
            db.execute('PRAGMA user_version=999')
        tindex._OURS = None                              # a new process opens it
        self.file('one.txt', b'omega\n')
        os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
        self.assertIsNone(tindex.shortlist('fixture:', ['alpha']))
        tindex.sweep()
        self.assertEqual(set(), tindex.shortlist('fixture:', ['alpha']))
        self.assertEqual({'fixture:one.txt'}, tindex.shortlist('fixture:', ['omega']))
        with tindex.sqlite3.connect(self.db) as db:
            self.assertEqual([(7,)], db.execute('SELECT n FROM independent_usage').fetchall())

    def test_bytes_indexed_is_cumulative_across_sweeps(self):
        self.file('one.txt', b'alpha\n')
        first = tindex.sweep()
        second = tindex.sweep()
        self.assertEqual(6, first['bytes_indexed'])
        self.assertEqual(6, second['bytes_indexed'])

    def test_deadline_does_not_report_unvisited_documents_as_ready(self):
        self.file('one.txt', b'alpha\n')
        with mock.patch.object(tindex.time, 'monotonic', side_effect=[0.0, 3.0]):
            result = tindex.sweep(budget_s=2)
        self.assertEqual('building', result['state'])
        self.assertLess(result['built_pct'], 100)

    def _append(self, name, data):
        with open(os.path.join(self.root, name), 'ab') as fh:
            fh.write(data)

    def _ready_marker(self):
        with tindex.sqlite3.connect(self.db) as db:
            return db.execute("SELECT value FROM cache_meta WHERE key='index_ready_at'").fetchone()

    def test_complete_docs_behind_exhausted_budget_still_ready(self):
        self.file('00-a.txt', b'alpha\n')
        self.file('01-b.txt', b'bravo\n')
        self.assertEqual('ready', tindex.sweep()['state'])
        self._append('00-a.txt', b'grown\n')
        # a is re-read and spends the whole budget; b, still complete, is never reached.
        result = tindex.sweep(budget_bytes=6)
        self.assertEqual('ready', result['state'])
        self.assertEqual((2, 2, 0, 100), (result['docs'], result['total'], result['pending'], result['built_pct']))

    def test_complete_docs_behind_deadline_still_ready(self):
        self.file('00-a.txt', b'alpha\n')
        self.file('01-b.txt', b'bravo\n')
        self.assertEqual('ready', tindex.sweep()['state'])
        self._append('00-a.txt', b'grown\n')
        clock = {'now': 0.0}

        class ClockProvider(FixtureProvider):
            def index_text(self, path, offset, ino, max_bytes, deadline):
                clock['now'] = 10.0  # the deadline passes while a is read
                return FixtureProvider.index_text(self, path, offset, ino, max_bytes, deadline)

        with mock.patch('aitracker.registry.PROVIDERS', [ClockProvider(self.root)]), \
             mock.patch.object(tindex.time, 'monotonic', side_effect=lambda: clock['now']):
            result = tindex.sweep(budget_s=2)
        self.assertEqual('ready', result['state'])
        self.assertEqual((2, 2, 0), (result['docs'], result['total'], result['pending']))

    def test_new_file_after_ready_is_stale_not_building(self):
        self.file('00-a.txt', b'alpha\n')
        self.file('01-b.txt', b'bravo\n')
        self.assertEqual('ready', tindex.sweep()['state'])
        self.file('02-new.txt', b'novel\n')
        self._append('00-a.txt', b'grown\n')
        result = tindex.sweep(budget_bytes=6)
        self.assertEqual('stale', result['state'])
        self.assertEqual((2, 3, 1), (result['docs'], result['total'], result['pending']))
        self.assertLess(result['built_pct'], 100)
        result = tindex.sweep()
        self.assertEqual('ready', result['state'])
        self.assertEqual((3, 3, 0, 100), (result['docs'], result['total'], result['pending'], result['built_pct']))

    def test_first_build_cut_short_is_building_not_stale(self):
        self.file('00-a.txt', b'alpha\n')
        self.file('01-b.txt', b'bravo\n')
        result = tindex.sweep(budget_bytes=6)
        self.assertEqual('building', result['state'])
        self.assertEqual((1, 2, 1), (result['docs'], result['total'], result['pending']))
        self.assertLess(result['built_pct'], 100)
        self.assertIsNone(self._ready_marker())

    def test_schema_bump_clears_ready_marker(self):
        self.file('00-a.txt', b'alpha\n')
        self.file('01-b.txt', b'bravo\n')
        self.assertEqual('ready', tindex.sweep()['state'])
        self.assertIsNotNone(self._ready_marker())
        with tindex.sqlite3.connect(self.db) as db:
            db.execute('PRAGMA user_version=0')
        result = tindex.sweep(budget_bytes=6)
        self.assertEqual('building', result['state'])
        self.assertIsNone(self._ready_marker())

    def test_swept_at_set_on_completed_sweep(self):
        self.file('00-a.txt', b'alpha\n')
        before = time.time()
        result = tindex.sweep()
        self.assertIsInstance(result['swept_at'], float)
        self.assertGreaterEqual(result['swept_at'], before)
        busy_lock = mock.Mock()
        busy_lock.acquire.return_value = False
        with mock.patch.object(tindex, 'DB_LOCK', busy_lock):
            busy = tindex.sweep()
        self.assertEqual('busy', busy['state'])
        self.assertEqual(result['swept_at'], busy['swept_at'])

    def test_readiness_unenumerated_provider_counts_existing_rows_only_after_ready(self):
        rows = {'a:': {'a:1': 1}, 'b:': {'b:1': 1, 'b:2': 0}}
        enumerated = {'a:': {'a:1'}}
        self.assertEqual(('building', 1, 1, 0), tindex._readiness(rows, enumerated, 0, False)[:4])
        self.assertEqual(('stale', 2, 3, 1), tindex._readiness(rows, enumerated, 0, True)[:4])
        rows['b:']['b:2'] = 2
        self.assertEqual(('ready', 3, 3, 0), tindex._readiness(rows, enumerated, 0, True)[:4])
        # Ambiguous ids count done, and an enumerated id with no row is pending.
        self.assertEqual(('building', 2, 3, 1), tindex._readiness({'a:': {}}, {'a:': {'a:9'}}, 2, False)[:4])

    @unittest.skipUnless(tindex.fcntl, 'directory flock unavailable')
    def test_corrupt_database_is_quarantined_and_rebuilt(self):
        self.file('one.txt', b'alpha\n')
        ready = tindex.sweep()
        self.assertEqual(('ready', 1), (ready['state'], ready['total']))
        for suffix in ('-wal', '-shm'):
            if os.path.exists(self.db + suffix):
                os.remove(self.db + suffix)
        with open(self.db, 'wb') as f:
            f.write(b'not a sqlite database')
        quarantined = tindex.sweep()
        # The old index's totals and sweep time describe a deleted index; don't show them.
        self.assertEqual(('building', 0, 0, 0, None),
                         (quarantined['state'], quarantined['docs'], quarantined['total'],
                          quarantined['pending'], quarantined['swept_at']))
        self.assertTrue(os.path.isfile(self.db + '.bad'))
        with open(self.db + '.bad', 'rb') as f:
            self.assertEqual(b'not a sqlite database', f.read())
        tindex.sweep()
        self.assertEqual({'fixture:one.txt'}, tindex.shortlist('fixture:', ['alpha']))
        self.assertEqual(0o600, os.stat(self.db + '.bad').st_mode & 0o777)

    def test_locked_database_is_not_quarantined(self):
        self.file('one.txt', b'alpha\n')
        tindex.sweep()
        with mock.patch.object(tindex, '_writer', side_effect=tindex.sqlite3.OperationalError('database is locked')):
            tindex.sweep()
        self.assertFalse(os.path.exists(self.db + '.bad'))

    @unittest.skipUnless(tindex.fcntl, 'directory flock unavailable')
    def test_another_writer_holding_directory_lock_defers_sweep(self):
        self.file('one.txt', b'alpha\n')
        fd = os.open(self.root, os.O_RDONLY)
        try:
            tindex.fcntl.flock(fd, tindex.fcntl.LOCK_EX | tindex.fcntl.LOCK_NB)
            tindex.sweep()
            self.assertFalse(os.path.exists(self.db))
        finally:
            os.close(fd)
        tindex.sweep()
        self.assertEqual({'fixture:one.txt'}, tindex.shortlist('fixture:', ['alpha']))

    @unittest.skipUnless(tindex.fcntl, 'directory flock unavailable')
    def test_corruption_does_not_replace_a_bad_file_symlink(self):
        target = os.path.join(self.root, 'target.txt')
        with open(target, 'wb') as f:
            f.write(b'sentinel')
        with open(self.db, 'wb') as f:
            f.write(b'not sqlite')
        for suffix in ('.bad', '-wal', '-shm'):
            with self.subTest(suffix=suffix):
                os.symlink(target, self.db + suffix)
                tindex.sweep()
                self.assertTrue(os.path.islink(self.db + suffix))
                with open(target, 'rb') as f:
                    self.assertEqual(b'sentinel', f.read())
                self.assertTrue(os.path.isfile(self.db))
                os.unlink(self.db + suffix)

    def line_provider(self):
        self.patch_providers.stop()              # tearDown stops the replacement
        self.provider = LineProvider(self.root)
        self.patch_providers = mock.patch('aitracker.registry.PROVIDERS', [self.provider])
        self.patch_providers.start()

    def test_chunk_positions_point_at_source_lines(self):
        self.line_provider()
        path = self.file('one.txt', 'café first\nalpha one\nother\nomega two\nalpha three\n'.encode())
        tindex.sweep()
        plan = tindex.plan('fixture:', ['alpha', 'omega'])
        self.assertEqual({'fixture:one.txt'}, plan.candidates)
        read = plan.reads['fixture:one.txt']
        with open(path, 'rb') as fh:
            data = fh.read()
        self.assertEqual([b'alpha one\n', b'omega two\n', b'alpha three\n'],
                         [data[pos:pos + length] for pos, length in read.lines])
        self.assertEqual((len(data), os.stat(path).st_ino), (read.tail_from, read.ino))

    def test_plan_reads_whole_file_without_positions(self):
        self.file('one.txt', b'alpha\n')
        tindex.sweep()
        self.assertEqual(({'fixture:one.txt'}, {}), tuple(tindex.plan('fixture:', ['alpha'])))

    def test_plan_appended_file_reads_tail_unless_a_position_is_past_offset(self):
        self.line_provider()
        path = self.file('one.txt', b'alpha one\n')
        tindex.sweep()
        with open(path, 'ab') as fh:
            fh.write(b'alpha two\n')
        read = tindex.plan('fixture:', ['alpha']).reads['fixture:one.txt']
        self.assertEqual((((0, 10),), 10), (read.lines, read.tail_from))
        with tindex.sqlite3.connect(self.db) as db:     # one snapshot can't hold this: a damaged row
            doc = db.execute('SELECT id FROM docs').fetchone()[0]
            row = db.execute('INSERT INTO chunk(doc,pos,len) VALUES(?,10,10)', (doc,)).lastrowid
            db.execute('INSERT INTO fts(rowid,body) VALUES(?,?)', (row, 'alpha two'))
        self.assertEqual(({'fixture:one.txt'}, {}), tuple(tindex.plan('fixture:', ['alpha'])))

    def test_append_to_partly_indexed_file_keeps_its_prefix(self):
        self.line_provider()
        path = self.file('one.txt', b'alpha one\nalpha two\n')
        tindex.sweep(budget_bytes=12)
        with open(path, 'ab') as fh:
            fh.write(b'alpha three\n')
        read = tindex.plan('fixture:', ['alpha']).reads['fixture:one.txt']
        self.assertEqual((((0, 10),), 10), (read.lines, read.tail_from))
        with mock.patch.object(self.provider, 'index_text', wraps=self.provider.index_text) as extract:
            self.assertEqual('ready', tindex.sweep()['state'])
        self.assertEqual([10], [c.args[1] for c in extract.call_args_list])

    def test_plan_partly_indexed_document_reads_positions_and_tail(self):
        self.line_provider()
        self.file('one.txt', b'alpha one\nalpha two\n')
        tindex.sweep(budget_bytes=12)
        with tindex.sqlite3.connect(self.db) as db:
            self.assertEqual((10, 0), db.execute('SELECT offset, complete FROM docs').fetchone())
        read = tindex.plan('fixture:', ['alpha']).reads['fixture:one.txt']
        self.assertEqual((((0, 10),), 10), (read.lines, read.tail_from))

    def test_plan_detects_untrusted_prefix_and_falls_back_to_full_read(self):
        self.line_provider()
        path = self.file('one.txt', b'alpha\nomega\n')
        tindex.sweep()
        self.assertIn('fixture:one.txt', tindex.plan('fixture:', ['alpha']).reads)
        os.utime(path, (1, 1))                           # same size, new mtime
        self.assertEqual(({'fixture:one.txt'}, {}), tuple(tindex.plan('fixture:', ['alpha'])))
        os.truncate(path, 2)                             # shorter than the indexed prefix
        self.assertEqual(({'fixture:one.txt'}, {}), tuple(tindex.plan('fixture:', ['alpha'])))

    def test_line_reads_kill_switch_keeps_candidates(self):
        self.line_provider()
        self.file('one.txt', b'alpha\n')
        tindex.sweep()
        with mock.patch.dict(os.environ, {'TRACKER_SEARCH_LINE_READS': '0'}):
            self.assertEqual(({'fixture:one.txt'}, {}), tuple(tindex.plan('fixture:', ['alpha'])))

    def test_shortlist_does_not_run_the_position_query(self):
        self.line_provider()
        self.file('one.txt', b'alpha\n')
        tindex.sweep()
        statements = []
        real = tindex.sqlite3.connect
        def connect(*args, **kwargs):
            db = real(*args, **kwargs)
            db.set_trace_callback(statements.append)
            return db
        def ran():
            seen = any('chunk.pos' in x for x in statements)
            statements.clear()
            return seen
        with mock.patch.object(tindex.sqlite3, 'connect', connect):
            tindex.shortlist('fixture:', ['alpha'])
            self.assertTrue(statements)
            self.assertFalse(ran())
            tindex.plan('fixture:', ['alpha'])
            self.assertTrue(ran())

    def test_rebuild_during_a_lookup_never_hides_a_document(self):
        self.line_provider()
        path = self.file('one.txt', b'alpha omega\n')
        real = os.stat
        for lookup in (tindex.shortlist, tindex.plan):   # shortlist() serves the other providers
            with self.subTest(lookup=lookup.__name__):
                self.assertEqual('ready', tindex.sweep()['state'])
                flips = []
                def flip(target, *args, **kwargs):       # after the docs read, before the MATCH
                    if target == path and not flips:
                        flips.append(1)
                        with contextlib.closing(tindex.sqlite3.connect(self.db)) as db, db:
                            for table in ('fts', 'chunk', 'docs'):
                                db.execute('DELETE FROM ' + table)
                    return real(target, *args, **kwargs)
                with mock.patch.object(tindex.os, 'stat', flip):
                    found = lookup('fixture:', ['alpha', 'omega'])
                self.assertEqual([1], flips)
                if found is not None:                    # None means scan everything
                    self.assertEqual({'fixture:one.txt'}, getattr(found, 'candidates', found))

    def test_v1_index_rebuilds_with_honest_readiness_and_plans(self):
        self.line_provider()
        self.file('00-a.txt', b'alpha\n')
        self.file('01-b.txt', b'alpha\n')
        self.assertEqual('ready', tindex.sweep()['state'])
        with tindex.sqlite3.connect(self.db) as db:      # back to the version 1 layout
            db.execute('DROP TABLE chunk')
            db.execute('CREATE TABLE chunk (rowid INTEGER PRIMARY KEY, doc INTEGER NOT NULL)')
            db.execute('PRAGMA user_version=1')
        tindex._OURS = None                              # a new process opens it
        self.assertIsNone(tindex.plan('fixture:', ['alpha']))
        tindex._writer().close()                         # upgraded, nothing indexed yet
        both = {'fixture:00-a.txt', 'fixture:01-b.txt'}
        self.assertEqual((both, {}), tuple(tindex.plan('fixture:', ['missing'])))
        self.assertEqual(both, tindex.shortlist('fixture:', ['missing']))
        part = tindex.sweep(budget_bytes=6)
        self.assertEqual(('building', 1, 2, 1, 50),
                         tuple(part[k] for k in ('state', 'docs', 'total', 'pending', 'built_pct')))
        self.assertIsNone(self._ready_marker())
        done = tindex.sweep()
        self.assertEqual(('ready', 2, 2, 0, 100),
                         tuple(done[k] for k in ('state', 'docs', 'total', 'pending', 'built_pct')))
        self.assertIsNotNone(self._ready_marker())
        self.assertEqual(both, set(tindex.plan('fixture:', ['alpha']).reads))

    V1_CHUNK = 'CREATE TABLE chunk (rowid INTEGER PRIMARY KEY, doc INTEGER NOT NULL)'

    def v1_sweep(self):
        """What a running copy of the previous version does to the file on each sweep (its frozen SQL)."""
        with contextlib.closing(tindex.sqlite3.connect(self.db)) as db, db:
            if db.execute('PRAGMA user_version').fetchone()[0] != 1:
                for table in ('fts', 'chunk', 'docs'):
                    db.execute('DROP TABLE IF EXISTS ' + table)
                db.execute("DELETE FROM cache_meta WHERE key='index_ready_at'")
                db.execute('CREATE TABLE docs (id INTEGER PRIMARY KEY, provider TEXT NOT NULL, sid TEXT NOT NULL UNIQUE, path TEXT NOT NULL, ino INTEGER NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, offset INTEGER NOT NULL, complete INTEGER NOT NULL)')
                db.execute(self.V1_CHUNK)
                db.execute("CREATE VIRTUAL TABLE fts USING fts5(body, content='', contentless_delete=1, tokenize='trigram remove_diacritics 1')")
                db.execute('PRAGMA user_version=1')
            row = db.execute('INSERT INTO chunk(doc) VALUES(1)').lastrowid
            db.execute("INSERT INTO fts(rowid,body) VALUES(?,'alpha')", (row,))

    def test_rollback_v1_code_can_rebuild_a_v2_file(self):
        self.file('one.txt', b'alpha\n')
        self.assertEqual('ready', tindex.sweep()['state'])
        self.v1_sweep()
        with contextlib.closing(tindex.sqlite3.connect(self.db)) as db:
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
            chunk = db.execute("SELECT sql FROM sqlite_master WHERE name='chunk'").fetchone()[0]
        # Anything else would outlive the rollback, since v1 only drops the tables it knows.
        self.assertEqual({'docs', 'chunk', 'cache_meta'}, {t for t in tables if not t.startswith('fts')})
        self.assertEqual(self.V1_CHUNK, chunk)

    def test_two_versions_sharing_a_file_do_not_rebuild_in_a_loop(self):
        self.file('one.txt', b'alpha\n')
        self.assertEqual('ready', tindex.sweep()['state'])
        self.v1_sweep()                                  # the older copy takes the file
        for _ in range(3):
            taken = tindex.sweep()
            self.assertEqual(('unavailable', 'IndexTaken'), (taken['state'], taken['reason']))
            self.assertIsNone(tindex.shortlist('fixture:', ['alpha']))   # search scans
        with contextlib.closing(tindex.sqlite3.connect(self.db)) as db:
            self.assertEqual((1,), db.execute('PRAGMA user_version').fetchone())
            self.assertEqual((1,), db.execute('SELECT count(*) FROM chunk').fetchone())
        tindex._OURS = (tindex._OURS[0], tindex._OURS[1] - tindex._RECLAIM_S)
        self.assertEqual('ready', tindex.sweep()['state'])   # no restart needed once the other copy is gone

    def test_index_recovers_a_minute_after_the_other_version_exits(self):
        self.file('one.txt', b'alpha\n')
        now = time.time()
        with mock.patch.object(tindex.time, 'time', side_effect=lambda: now):
            self.assertEqual('ready', tindex.sweep()['state'])
            self.v1_sweep()                              # its last sweep before it exits
            now += 30
            self.assertEqual('IndexTaken', tindex.sweep()['reason'])
            now += 31
            self.assertEqual('ready', tindex.sweep()['state'])
        self.assertEqual({'fixture:one.txt'}, tindex.shortlist('fixture:', ['alpha']))

    def test_two_live_versions_rebuild_at_most_once_a_minute(self):
        self.file('one.txt', b'alpha\n')
        now, rebuilds = time.time(), []
        with mock.patch.object(tindex.time, 'time', side_effect=lambda: now):
            tindex.sweep()
            for _ in range(60):                          # ten minutes, both sweeping every 10 s
                self.v1_sweep()
                now += 10
                if tindex.sweep()['state'] == 'ready':
                    rebuilds.append(now)
        self.assertGreater(len(rebuilds), 1)
        self.assertGreaterEqual(min(b - a for a, b in zip(rebuilds, rebuilds[1:])), 60)

    def test_deleted_index_is_rebuilt_at_once(self):
        self.file('one.txt', b'alpha\n')
        tindex.sweep()
        for suffix in ('', '-wal', '-shm'):
            if os.path.exists(self.db + suffix):
                os.remove(self.db + suffix)
        self.assertEqual('ready', tindex.sweep()['state'])

    def test_rebuild_killed_partway_finishes_on_next_start(self):
        for name in ('00-a.txt', '01-b.txt'):
            self.file(name, b'alpha first\nomega second\n')
        self.assertEqual('ready', tindex.sweep()['state'])
        with contextlib.closing(tindex.sqlite3.connect(self.db)) as db, db:
            db.execute('CREATE TABLE usage_probe (n INTEGER)')
            db.execute('INSERT INTO usage_probe VALUES (7)')
            db.execute('PRAGMA user_version=1')
        tindex._OURS = None
        child = '''
import os, signal, sys
from unittest import mock
from aitracker import config, tindex
from tests.test_tindex import FixtureProvider
class Killer(FixtureProvider):
    def index_text(self, *a):
        end, texts, restart = super().index_text(*a)
        def die():
            yield texts[0]
            os.kill(os.getpid(), signal.SIGKILL)     # the row is written, its text only half
        return end, die(), restart
config.INDEX_DB = sys.argv[2]
with mock.patch('aitracker.registry.PROVIDERS', [Killer(sys.argv[1])]):
    tindex.sweep()
'''
        done = subprocess.run([sys.executable, '-c', child, self.root, self.db], capture_output=True, timeout=120,
                              cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.assertEqual(-signal.SIGKILL, done.returncode, done.stderr)
        self.assertEqual('ready', tindex.sweep()['state'])
        self.assertEqual({'fixture:00-a.txt', 'fixture:01-b.txt'}, tindex.shortlist('fixture:', ['omega']))
        with contextlib.closing(tindex.sqlite3.connect(self.db)) as db:
            self.assertEqual([(7,)], db.execute('SELECT n FROM usage_probe').fetchall())
            self.assertEqual((4,), db.execute('SELECT count(*) FROM chunk').fetchone())

    def test_lone_surrogate_does_not_drop_later_chunks(self):
        class Provider(LineProvider):
            def index_text(self, *args):
                end, items, restart = super().index_text(*args)
                return end, [('cut \ud83d' + t, p, n) for t, p, n in items], restart
        self.file('one.txt', b'first\nalpha\n')
        with mock.patch('aitracker.registry.PROVIDERS', [Provider(self.root)]):
            tindex.sweep()
            self.assertEqual(((6, 6),), tindex.plan('fixture:', ['alpha']).reads['fixture:one.txt'].lines)

    def test_shortlist_uses_eligible_subset_of_terms(self):
        self.line_provider()
        self.file('one.txt', b'ab alpha\n')
        self.file('two.txt', b'ab omega\n')
        tindex.sweep()
        for terms in (['ab', 'alpha'], ['alpha', 'caf\u00e9']):
            self.assertEqual({'fixture:one.txt'}, tindex.shortlist('fixture:', terms))
            self.assertEqual(({'fixture:one.txt'}, {}), tuple(tindex.plan('fixture:', terms)))
        self.assertIsNone(tindex.shortlist('fixture:', ['ab', 'caf\u00e9']))
        self.assertIsNone(tindex.plan('fixture:', ['ab', 'caf\u00e9']))

    def test_short_or_non_ascii_terms_and_default_provider_fall_back(self):
        self.file('one.txt', b'alpha\n')
        tindex.sweep()
        self.assertIsNone(tindex.shortlist('fixture:', ['ab']))
        self.assertIsNone(tindex.shortlist('fixture:', ['café']))
        self.assertIsNone(tindex.shortlist('unknown:', ['alpha']))
        self.assertIsNone(Provider().index_docs())


if __name__ == '__main__':
    unittest.main()
