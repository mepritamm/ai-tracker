"""Transcript fold line semantics and cross-line state."""
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from aitracker import util
from aitracker.providers import claude
from tests.test_agent_cache import _asst, _tu


class TranscriptFoldFull(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'session.jsonl')

    def write(self, data):
        with open(self.path, 'wb') as f:
            f.write(data)

    def test_complete_lines_returns_offsets_and_fragment(self):
        lines = util.complete_lines(io.BytesIO(b'ab\ncdef\nxyz'), 0, 11, chunk=3)
        got = []
        while True:
            try:
                got.append(next(lines))
            except StopIteration as end:
                fragment = end.value
                break
        self.assertEqual([(b'ab', 3), (b'cdef', 8)], got)
        self.assertEqual(b'xyz', fragment)

    def test_cross_line_bash_error_applies_during_finish(self):
        use = _asst('2026-07-13T12:00:00Z', [_tu('a', 'Bash', {'command': 'false'})])
        result = {'type': 'user', 'timestamp': '2026-07-13T12:00:01Z',
                  'message': {'role': 'user', 'content': [
                      {'type': 'tool_result', 'tool_use_id': 'a', 'content': 'exit code 1', 'is_error': True}]}}
        self.write((json.dumps(use) + '\n' + json.dumps(result) + '\n').encode())
        data = claude._transcript_pass(self.path)
        self.assertEqual(False, data['cmds'][0]['ok'])

    def test_task_update_does_not_shadow_fold_state(self):
        row = _asst('2026-07-13T12:00:00Z', [_tu('a', 'TaskUpdate',
                    {'taskId': '42', 'status': 'completed'})])
        self.write((json.dumps(row) + '\n').encode())
        data = claude._transcript_pass(self.path)
        self.assertEqual('completed', data['task_status']['42'])
        self.assertEqual('2026-07-13T12:00:00Z', data['task_times']['42']['ended'])

    def test_complete_final_fragment_is_read_and_partial_fragment_is_reported(self):
        prompt = {'type': 'user', 'message': {'role': 'user', 'content': 'fragment prompt'}}
        raw = json.dumps(prompt).encode()
        self.write(raw)
        data = claude._transcript_pass(self.path)
        self.assertIsNone(data['parse_error'])
        self.assertEqual('fragment prompt', data['requests'][0]['text'])
        self.write(raw[:-2])
        self.assertEqual({'line': 1, 'parsed_before': 0}, claude._transcript_pass(self.path)['parse_error'])

    def test_invalid_utf8_is_a_bad_line_and_later_prompt_survives(self):
        prompt = {'type': 'user', 'message': {'role': 'user', 'content': 'later prompt'}}
        self.write(b'\xff\n' + json.dumps(prompt).encode() + b'\n')
        data = claude._transcript_pass(self.path)
        self.assertEqual({'line': 1, 'parsed_before': 0}, data['parse_error'])
        self.assertEqual('later prompt', data['requests'][0]['text'])

    def test_invalid_utf8_detail_survives_auxiliary_readers(self):
        prompt = {'type': 'user', 'message': {'role': 'user', 'content': 'later prompt'}}
        self.write(b'\xff\n' + json.dumps(prompt).encode() + b'\n')
        with mock.patch.object(claude, 'load_tasks', return_value=[]), \
             mock.patch.object(claude, 'load_titles', return_value={}), \
             mock.patch.object(claude, 'load_notes', return_value={}), \
             mock.patch.object(claude, '_host_start', return_value=1), \
             mock.patch.object(claude, '_blocked_jobs', return_value={}), \
             mock.patch.object(claude, '_live_daemon_shorts', return_value=set()), \
             mock.patch.object(claude, 'job_for', return_value=None), \
             mock.patch.object(claude, 'mcp_state', return_value={}), \
             mock.patch.object(claude, 'child_agent_sessions', return_value=[]):
            data = claude.parse_session(self.path)
        self.assertEqual({'line': 1, 'parsed_before': 0}, data['parse_error'])
        self.assertEqual('later prompt', data['requests'][0]['text'])

    def test_lone_carriage_return_does_not_split_a_line(self):
        self.write(b'{}\r{}\n')
        data = claude._transcript_pass(self.path)
        self.assertEqual({'line': 1, 'parsed_before': 0}, data['parse_error'])


if __name__ == '__main__':
    unittest.main()
