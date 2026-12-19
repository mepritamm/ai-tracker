"""Transcript fold line semantics and cross-line state."""
import contextlib
import io
import json
import os
import pickle
import random
import tempfile
import threading
import unittest
from unittest import mock

from aitracker import util
from aitracker.providers import claude
from tests.test_agent_cache import _asst, _tu
from tests.test_narration import agent_report_rows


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


class TranscriptFoldIncremental(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'session.jsonl')
        self.env = mock.patch.dict(os.environ)
        self.env.start(); self.addCleanup(self.env.stop)
        os.environ.pop('AITRACKER_NO_PASS_CACHE', None)
        os.environ.pop('TRACKER_FOLD', None)
        os.environ['TRACKER_FOLD_VERIFY'] = '1'
        with util._FOLD_LOCK:
            util._FOLD_CACHE.clear()
            util._FOLD_CACHE_BYTES = 0
            util._FOLD_WARNED.clear()
            util._FOLD_DISABLED.clear()
            util._FOLD_LOGGED.clear()
            util._FOLD_SAMPLED.clear()
            util._FOLD_VERIFY_COUNT = 0
            util._FOLD_VERIFY_INFLIGHT = False
            for key in util.FOLD_STATS:
                util.FOLD_STATS[key] = 0

    def write(self, data, mode='wb'):
        with open(self.path, mode) as f:
            f.write(data)

    def value(self):
        return util.file_fold('test', self.path, claude._TP_FOLD)

    def test_transient_final_crc_failure_does_not_disable_kind(self):
        first = _asst('2026-07-13T12:00:00Z', [], 'm1', {'input_tokens': 10})
        second = _asst('2026-07-13T12:00:01Z', [], 'm2', {'input_tokens': 20})
        self.write((json.dumps(first) + '\n').encode())
        self.value()
        self.write((json.dumps(second) + '\n').encode(), 'ab')
        real_crc = util._fold_crc
        calls = []
        def fail_last(fh, committed):
            calls.append(committed)
            if len(calls) == 2: raise OSError('boundary changed')
            return real_crc(fh, committed)
        with mock.patch.object(util, '_fold_crc', side_effect=fail_last):
            result = self.value()
        self.assertEqual(util.fold_full(self.path, claude._TP_FOLD), result)
        self.assertNotIn('test', util._FOLD_DISABLED)

    def test_random_appended_prefixes_equal_full_fold(self):
        usage = {'input_tokens': 12, 'output_tokens': 5}
        corpus = [
            {'type': 'user', 'message': {'role': 'user', 'content': 'café prompt'}},
            _asst('2026-07-13T12:00:00Z', [_tu('cmd', 'Bash', {'command': 'false'})], 'm1', usage),
            {'type': 'user', 'message': {'role': 'user', 'content': [
                {'type': 'tool_result', 'tool_use_id': 'cmd', 'is_error': True, 'content': 'exit 1'}]}},
            _asst('2026-07-13T12:00:01Z', [_tu('task', 'TaskUpdate', {'taskId': '42', 'status': 'completed'})]),
            {'type': 'cost-state', 'totalCostUSD': 0.25},
            _asst('2026-07-13T12:00:02Z', [{'type': 'text', 'text': 'response'}], 'm1', usage),
            None,
        ]
        def result(tid, text):
            return {'type': 'user', 'message': {'role': 'user', 'content': [
                {'type': 'tool_result', 'tool_use_id': tid, 'content': text}]}}
        fixed = [
            _asst(None, [_tu('create', 'TaskCreate', {'subject': 'task'})]),
            result('create', 'Task #7 created successfully'),
            _asst(None, [_tu('update', 'TaskUpdate', {'taskId': '7', 'status': 'completed'})]),
            _asst(None, [_tu('ask', 'AskUserQuestion', {'questions': [{'question': 'pick?'}]})]),
            result('ask', 'The user answered: yes'),
            _asst(None, [_tu('artifact', 'mcp__claude-artifacts__publish_version', {'title': 'example'})]),
            result('artifact', 'https://claude.ai/artifact/123'),
            _asst(None, [_tu('pr', 'Bash', {'command': 'gh pr create'})]),
            result('pr', 'https://github.com/example/repo/pull/7'),
            _asst(None, [_tu('todo', 'TodoWrite', {'todos': [{'content': 'x', 'status': 'pending'}]})]),
            {'type': 'queue-operation', 'operation': 'enqueue', 'content': 'queued'},
            b'\xff',
        ] + agent_report_rows()
        for seed in range(50):
            rng = random.Random(seed)
            count = rng.randint(max(20, len(fixed)), 200)
            rows = fixed + [rng.choice(corpus) for _ in range(count - len(fixed))]
            raw = b''.join((row if isinstance(row, bytes) else
                            json.dumps(row, ensure_ascii=False).encode() if row is not None else b'bad-json') + b'\n'
                           for row in rows)
            cuts = sorted(set([0, len(raw)] + [rng.randrange(len(raw) + 1) for _ in range(6)]))
            self.write(b'')
            with util._FOLD_LOCK:
                util._FOLD_CACHE.clear(); util._FOLD_CACHE_BYTES = 0
            for lo, hi in zip(cuts, cuts[1:]):
                self.write(raw[lo:hi], 'ab')
                self.assertEqual(util.fold_full(self.path, claude._TP_FOLD), self.value(), (seed, hi))
            with mock.patch.object(claude, 'load_tasks', return_value=[]), \
                 mock.patch.object(claude, 'load_titles', return_value={}), \
                 mock.patch.object(claude, 'load_notes', return_value={}), \
                 mock.patch.object(claude, '_host_start', return_value=0), \
                 mock.patch.object(claude, '_blocked_jobs', return_value={}), \
                 mock.patch.object(claude, '_live_daemon_shorts', return_value=set()), \
                 mock.patch.object(claude, 'job_for', return_value=None), \
                 mock.patch.object(claude, 'mcp_state', return_value={}), \
                 mock.patch.object(claude, 'child_agent_sessions', return_value=[]), \
                 mock.patch('time.time', return_value=1800000000):
                indexed = claude.parse_session(self.path)
                with mock.patch.dict(os.environ, {'AITRACKER_NO_PASS_CACHE': '1'}):
                    full = claude.parse_session(self.path)
                self.assertEqual(full, indexed, seed)
        self.assertGreater(util.FOLD_STATS['inc'], 0)

    def test_partial_fragment_is_not_committed_and_counts_once(self):
        row = {'type': 'user', 'message': {'role': 'user', 'content': 'fragment'}}
        raw = json.dumps(row).encode()
        self.write(raw[:10])
        self.value()
        self.assertEqual(0, util._FOLD_CACHE[('test', self.path)]['committed'])
        self.write(raw[10:] + b'\n', 'ab')
        result = self.value()
        self.assertEqual(['fragment'], [r['text'] for r in result['requests']])
        committed = util._FOLD_CACHE[('test', self.path)]['committed']
        usage = _asst('2026-07-13T12:00:00Z', [], 'm1', {'input_tokens': 10, 'output_tokens': 2})
        usage_raw = json.dumps(usage).encode()
        self.write(usage_raw[:12], 'ab')
        self.value()
        self.assertEqual(committed, util._FOLD_CACHE[('test', self.path)]['committed'])
        self.write(usage_raw[12:] + b'\n', 'ab')
        result = self.value()
        self.assertEqual(['fragment'], [r['text'] for r in result['requests']])
        self.assertEqual(10, result['tok_in'])

    def test_rewrite_with_larger_size_refolds_from_zero(self):
        old = json.dumps({'type': 'user', 'message': {'role': 'user', 'content': 'old' * 100}}).encode() + b'\n'
        new = json.dumps({'type': 'user', 'message': {'role': 'user', 'content': 'new' * 110}}).encode() + b'\n'
        self.write(old); self.value()
        before = util.FOLD_STATS['full']
        self.write(new)
        self.assertEqual(util.fold_full(self.path, claude._TP_FOLD), self.value())
        self.assertEqual(before + 1, util.FOLD_STATS['full'])

    def test_rotation_and_shorter_truncation_refold(self):
        old = json.dumps({'type': 'user', 'message': {'role': 'user', 'content': 'old' * 100}}).encode() + b'\n'
        self.write(old); self.value()
        before = util.FOLD_STATS['full']
        self.write(b'{}\n')
        self.value()
        self.assertEqual(before + 1, util.FOLD_STATS['full'])
        replacement = os.path.join(self.tmp.name, 'replacement')
        with open(replacement, 'wb') as f:
            f.write(old + b'{}\n')
        os.replace(replacement, self.path)
        self.value()
        self.assertEqual(before + 2, util.FOLD_STATS['full'])

    def test_older_mtime_refolds(self):
        self.write(b'{}\n'); self.value()
        before = util.FOLD_STATS['full']
        st = os.stat(self.path)
        os.utime(self.path, ns=(st.st_atime_ns, st.st_mtime_ns - 1000000000))
        self.value()
        self.assertEqual(before + 1, util.FOLD_STATS['full'])

    def test_bash_result_in_later_batch_updates_command(self):
        call = _asst('2026-07-13T12:00:00Z', [_tu('cmd', 'Bash', {'command': 'false'})])
        result = {'type': 'user', 'message': {'role': 'user', 'content': [
            {'type': 'tool_result', 'tool_use_id': 'cmd', 'is_error': True, 'content': 'exit 1'}]}}
        self.write((json.dumps(call) + '\n').encode())
        self.assertTrue(self.value()['cmds'][0]['ok'])
        self.write((json.dumps(result) + '\n').encode(), 'ab')
        self.assertFalse(self.value()['cmds'][0]['ok'])

    def test_idless_usage_in_later_batch_keeps_both_cost_rows(self):
        first = _asst('2026-07-13T12:00:00Z', [], usage={'input_tokens': 10, 'output_tokens': 1})
        first['message']['model'] = 'claude-opus-4-5'
        second = _asst('2026-07-13T12:00:01Z', [], usage={'input_tokens': 20, 'output_tokens': 2})
        second['message']['model'] = 'claude-opus-4-5'
        self.write((json.dumps(first) + '\n').encode()); self.value()
        self.write((json.dumps(second) + '\n').encode(), 'ab')
        self.assertEqual(30, self.value()['cost_tok']['claude-opus-4-5'][0])

    def test_entry_cap_and_lru_eviction(self):
        self.write(b'{}\n')
        with mock.patch.object(util, 'FOLD_ENTRY_MAX_BYTES', 1), mock.patch('builtins.print') as warning:
            self.value(); self.write(b'{}\n', 'ab'); self.value()
            self.assertFalse(util._FOLD_CACHE)
            warning.assert_called_once()
        util._FOLD_WARNED.clear()
        self.value()
        size = util._FOLD_CACHE[('test', self.path)]['bytes']
        second = os.path.join(self.tmp.name, 'second')
        third = os.path.join(self.tmp.name, 'third')
        for path in (second, third):
            with open(path, 'wb') as f:
                f.write(b'{}\n{}\n')
        with mock.patch.object(util, 'FOLD_CACHE_MAX_BYTES', size * 2):
            util.file_fold('test', second, claude._TP_FOLD)
            self.value()  # touch first so the second is least-recently-used
            util.file_fold('test', third, claude._TP_FOLD)
        self.assertIn(('test', self.path), util._FOLD_CACHE)
        self.assertNotIn(('test', second), util._FOLD_CACHE)
        self.assertIn(('test', third), util._FOLD_CACHE)

    def test_kill_switch_keeps_hits_but_refolds_after_growth(self):
        self.write(b'{}\n')
        self.value()
        with mock.patch.dict(os.environ, {'TRACKER_FOLD': '0'}):
            self.value()
            self.write(b'{}\n', 'ab')
            self.value()
        self.assertEqual(1, util.FOLD_STATS['hit'])
        self.assertEqual(2, util.FOLD_STATS['full'])
        self.assertEqual(0, util.FOLD_STATS['inc'])

    def test_mismatch_returns_full_disables_kind_and_logs_once(self):
        first = {'type': 'user', 'message': {'role': 'user', 'content': 'original'}}
        second = {'type': 'user', 'message': {'role': 'user', 'content': 'later'}}
        self.write((json.dumps(first) + '\n').encode()); self.value()
        key = ('test', self.path)
        with util._FOLD_LOCK:
            entry = util._FOLD_CACHE[key]
            state = pickle.loads(entry['state'])
            state['requests'][0]['text'] = 'private content not for logs'
            oldsize = entry['bytes']
            entry['state'] = pickle.dumps(state, -1)
            entry['bytes'] = len(entry['state']) + len(entry['result'])
            util._FOLD_CACHE_BYTES += entry['bytes'] - oldsize
        self.write((json.dumps(second) + '\n').encode(), 'ab')
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            self.assertEqual(util.fold_full(self.path, claude._TP_FOLD), self.value())
            self.assertIn('test', util._FOLD_DISABLED)
            self.assertEqual(util.fold_full(self.path, claude._TP_FOLD), self.value())
        self.assertEqual(1, util.FOLD_STATS['mismatch'])
        self.assertEqual(1, len(output.getvalue().splitlines()))
        self.assertIn('keys=requests', output.getvalue())
        self.assertNotIn(self.path, output.getvalue())
        self.assertNotIn('private content', output.getvalue())

    def test_advance_exception_disables_without_leaking_message(self):
        self.write(b'{}\n'); self.value()
        self.write(b'{}\n', 'ab')
        output = io.StringIO()
        original_step = claude._TP_FOLD.step
        calls = []
        def fail_once(state, raw, number):
            calls.append(number)
            if len(calls) == 1: raise RuntimeError('private text')
            return original_step(state, raw, number)
        fold = claude._TP_FOLD._replace(step=fail_once)
        with contextlib.redirect_stderr(output):
            self.assertEqual(util.fold_full(self.path, claude._TP_FOLD), util.file_fold('test', self.path, fold))
        self.assertIn('test', util._FOLD_DISABLED)
        self.assertIn('reason=RuntimeError', output.getvalue())
        self.assertNotIn('private text', output.getvalue())
        self.assertNotIn(self.path, output.getvalue())

    def test_background_verifier_samples_each_path_once(self):
        done = threading.Event()
        original = util._fold_verify
        def verified(*args):
            try:
                return original(*args)
            finally:
                done.set()
        with mock.patch.dict(os.environ, {'TRACKER_FOLD_VERIFY': '0'}), mock.patch.object(util, '_fold_verify', side_effect=verified):
            self.write(b'{}\n'); self.value()
            self.write(b'{}\n', 'ab'); self.value()
            self.assertTrue(done.wait(10))
            self.write(b'{}\n', 'ab'); self.value()
        self.assertEqual(1, util.FOLD_STATS['verify'])
        self.assertEqual(1, util._FOLD_VERIFY_COUNT)

    def test_background_verifier_stops_after_eight_paths(self):
        class ImmediateThread:
            def __init__(self, target, **kwargs):
                self.target = target
            def start(self):
                self.target()
        with mock.patch.dict(os.environ, {'TRACKER_FOLD_VERIFY': '0'}), \
             mock.patch.object(util.threading, 'Thread', ImmediateThread):
            for i in range(9):
                path = os.path.join(self.tmp.name, 'sample-%d' % i)
                with open(path, 'wb') as f:
                    f.write(b'{}\n')
                util.file_fold('test', path, claude._TP_FOLD)
                with open(path, 'ab') as f:
                    f.write(b'{}\n')
                util.file_fold('test', path, claude._TP_FOLD)
        self.assertEqual(8, util._FOLD_VERIFY_COUNT)
        self.assertEqual(8, util.FOLD_STATS['verify'])

    def test_exact_hit_returns_fresh_object(self):
        self.write(b'{}\n')
        first = self.value()
        first['requests'].append({'text': 'injected'})
        self.assertEqual([], self.value()['requests'])
        self.assertEqual(1, util.FOLD_STATS['hit'])

    def test_existing_disable_switch_refolds_every_call(self):
        self.write(b'{}\n')
        with mock.patch.dict(os.environ, {'AITRACKER_NO_PASS_CACHE': '1'}):
            self.value(); self.value()
        self.assertEqual(2, util.FOLD_STATS['full'])
        self.assertFalse(util._FOLD_CACHE)


if __name__ == '__main__':
    unittest.main()
