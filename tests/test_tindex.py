import os
import tempfile
import unittest
from unittest import mock

from aitracker import config, tindex
from aitracker.providers.base import Provider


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
        self.assertIsNone(tindex.shortlist('fixture:', ['omega']))
        tindex.sweep()
        self.assertIsNone(tindex.shortlist('fixture:', ['omega']))
        with open(path, 'ab') as fh:
            fh.write(b'\n')
        tindex.sweep()
        self.assertEqual({'fixture:one.txt'}, tindex.shortlist('fixture:', ['omega']))
        self.file('new.txt', b'omega\n')
        self.assertIsNone(tindex.shortlist('fixture:', ['omega']))

    def test_truncation_and_deletion_remove_postings(self):
        path = self.file('one.txt', b'alpha alpha\n')
        tindex.sweep()
        self.file('one.txt', b'omega\n')
        tindex.sweep()
        self.assertEqual(set(), tindex.shortlist('fixture:', ['alpha']))
        self.assertEqual({'fixture:one.txt'}, tindex.shortlist('fixture:', ['omega']))
        os.unlink(path)
        self.assertIsNone(tindex.shortlist('fixture:', ['omega']))
        tindex.sweep()
        self.assertEqual(set(), tindex.shortlist('fixture:', ['omega']))

    def test_short_or_non_ascii_terms_and_default_provider_fall_back(self):
        self.file('one.txt', b'alpha\n')
        tindex.sweep()
        self.assertIsNone(tindex.shortlist('fixture:', ['ab']))
        self.assertIsNone(tindex.shortlist('fixture:', ['café']))
        self.assertIsNone(tindex.shortlist('unknown:', ['alpha']))
        self.assertIsNone(Provider().index_docs())


if __name__ == '__main__':
    unittest.main()
