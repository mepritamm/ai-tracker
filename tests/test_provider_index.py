import glob as _glob
import json
import os
import tempfile
import time
import unittest
from unittest import mock

from bob import config
from bob.providers.claude import ClaudeProvider
from bob.providers.auggie import AuggieProvider
from bob.providers.augment_ext import AugmentVscodeProvider, AugmentCursorProvider


class ProviderIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name

    def tearDown(self):
        self.tmp.cleanup()

    def test_claude_search_extractor_and_partial_record(self):
        directory = os.path.join(self.root, 'project')
        os.mkdir(directory)
        path = os.path.join(directory, 'session.jsonl')
        first = json.dumps({'type': 'user', 'message': {'role': 'user', 'content': 'requested quokka'}}).encode() + b'\n'
        second = json.dumps({'type': 'assistant', 'message': {'content': [{'type': 'text', 'text': 'answered lemur'}]}}).encode()
        with open(path, 'wb') as f:
            f.write(first + second)
        p = ClaudeProvider()
        with mock.patch.object(config, 'PROJECTS', self.root):
            self.assertEqual([('session', path)], p.index_docs())
            pos, texts, restart = p.index_text(path, 0, os.stat(path).st_ino, len(first + second), time.monotonic() + 10)
            self.assertEqual(len(first), pos)
            self.assertEqual([('requested quokka', 0, len(first))], texts)
            self.assertFalse(restart)
            with open(path, 'ab') as f:
                f.write(b'\n')
            end, texts, restart = p.index_text(path, pos, os.stat(path).st_ino, len(second) + 1, time.monotonic() + 10)
            self.assertEqual(len(first + second) + 1, end)
            self.assertEqual([('answered lemur', len(first), len(second) + 1)], texts)
            self.assertFalse(restart)

    def test_claude_listing_dedupes_symlinked_project_dirs(self):
        real = os.path.join(self.root, '-Users-x-bobthebuilder')
        alias = os.path.join(self.root, '-Users-x-ai-tracker')
        # The old slug sorts before the real name and is a symlink to it, as
        # the checkout-folder rename leaves it. A plain glob would list the
        # session twice; the kept path must be the real directory.
        os.symlink(os.path.basename(real), alias)
        os.makedirs(real)
        path = os.path.join(real, 'session.jsonl')
        with open(path, 'w') as fh:
            fh.write(json.dumps({'type': 'user', 'cwd': '/x/proj',
                                 'message': {'role': 'user', 'content': 'hi'}}) + '\n')
        p = ClaudeProvider()
        real_glob = _glob.glob
        with mock.patch.object(config, 'PROJECTS', self.root), \
             mock.patch('bob.providers.claude.glob.glob',
                        lambda pattern, **kw: sorted(real_glob(pattern, **kw))):
            docs = p.index_docs()
            self.assertEqual(len(docs), 1)
            self.assertFalse(os.path.islink(os.path.dirname(docs[0][1])))
            self.assertEqual([r['id'] for r in p.list(limit=10)], ['session'])
            self.assertEqual(len(p.list(limit=10)), 1)

    def test_claude_changed_inode_or_truncated_file_restarts(self):
        path = os.path.join(self.root, 'session.jsonl')
        with open(path, 'wb') as f:
            f.write(b'{}\n')
        ino = os.stat(path).st_ino
        p = ClaudeProvider()
        self.assertEqual((0, [], True), p.index_text(path, 0, ino + 1, 1024, time.monotonic() + 10))
        self.assertEqual((0, [], True), p.index_text(path, 9, ino, 1024, time.monotonic() + 10))

    def test_auggie_rewrite_and_search_text(self):
        path = os.path.join(self.root, 'session.json')
        doc = {'sessionId': 'session', 'customTitle': 'special title', 'chatHistory': [
            {'exchange': {'request_message': 'hello zebra', 'response_text': 'reply otter'}},
            {'exchange': {'request_message': '<internal>', 'response_text': ''}},
        ]}
        with open(path, 'w') as f:
            json.dump(doc, f)
        p = AuggieProvider()
        with mock.patch.object(config, 'AUGGIE_SESSIONS', self.root):
            self.assertEqual([('auggie:session', path)], p.index_docs())
            size = os.stat(path).st_size
            pos, texts, restart = p.index_text(path, 0, os.stat(path).st_ino, size, time.monotonic() + 10)
            self.assertEqual(size, pos)
            self.assertEqual(['special title', 'hello zebra', 'reply otter'], texts)
            self.assertFalse(restart)
            self.assertEqual((0, [], True), p.index_text(path, pos, os.stat(path).st_ino, size, time.monotonic() + 10))
            self.assertEqual((0, [], False), p.index_text(path, 0, os.stat(path).st_ino, size - 1, time.monotonic() + 10))

    def test_auggie_wrong_id_cannot_silently_misindex(self):
        path = os.path.join(self.root, 'session.json')
        with open(path, 'w') as f:
            json.dump({'sessionId': 'different', 'chatHistory': []}, f)
        with self.assertRaises(ValueError):
            AuggieProvider().index_text(path, 0, os.stat(path).st_ino, os.stat(path).st_size, time.monotonic() + 10)


class ExtensionIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.tasks = os.path.join(self.root, 'workspace', 'Augment.vscode-augment',
                                  'augment-user-assets', 'task-storage', 'tasks')
        os.makedirs(self.tasks)
        self.path = os.path.join(self.tasks, 'task-123')
        with open(self.path, 'w') as f:
            json.dump({'uuid': 'task-123', 'name': 'sparrow title', 'description': 'walrus body'}, f)

    def test_extension_extractors_have_correct_identity_and_text(self):
        for p, setting in ((AugmentVscodeProvider(), 'VSCODE_WS_ROOT'),
                           (AugmentCursorProvider(), 'CURSOR_WS_ROOT')):
            with self.subTest(provider=p.prefix), mock.patch.object(config, setting, self.root):
                self.assertEqual([(p.prefix + 'workspace:task-123', self.path)], p.index_docs())
                size = os.stat(self.path).st_size
                pos, texts, restart = p.index_text(self.path, 0, os.stat(self.path).st_ino,
                                                   size, time.monotonic() + 10)
                self.assertEqual(size, pos)
                self.assertEqual(['sparrow title', 'walrus body'], texts)
                self.assertFalse(restart)
                self.assertEqual((0, [], True), p.index_text(self.path, pos, os.stat(self.path).st_ino,
                                                             size, time.monotonic() + 10))
                self.assertEqual((0, [], False), p.index_text(self.path, 0, os.stat(self.path).st_ino,
                                                              size - 1, time.monotonic() + 10))

    def test_extension_task_filename_json_suffix_uses_uuid(self):
        os.rename(self.path, self.path + '.json')
        self.path += '.json'
        p = AugmentVscodeProvider()
        with mock.patch.object(config, 'VSCODE_WS_ROOT', self.root):
            self.assertEqual([(p.prefix + 'workspace:task-123', self.path)], p.index_docs())
            size = os.stat(self.path).st_size
            self.assertEqual(size, p.index_text(self.path, 0, os.stat(self.path).st_ino,
                                                size, time.monotonic() + 10)[0])

    def test_extension_does_not_index_internal_placeholder_title(self):
        with open(self.path, 'w') as f:
            json.dump({'uuid': 'task-123', 'name': 'Current Task List', 'description': 'walrus'}, f)
        size = os.stat(self.path).st_size
        _, texts, _ = AugmentVscodeProvider().index_text(self.path, 0, os.stat(self.path).st_ino,
                                                        size, time.monotonic() + 10)
        self.assertEqual(['', 'walrus'], texts)

    def test_identity_mismatch_never_silently_indexes_wrong_session(self):
        with open(self.path, 'w') as f:
            json.dump({'uuid': 'other-task', 'name': 'sparrow'}, f)
        with self.assertRaises(ValueError):
            AugmentVscodeProvider().index_text(self.path, 0, os.stat(self.path).st_ino,
                                               os.stat(self.path).st_size, time.monotonic() + 10)


if __name__ == '__main__':
    unittest.main()
