"""Resume resolves daemon handoffs without guessing a session from a title."""
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from aitracker import config
from aitracker.providers import claude


class ResumeTargetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.projects = os.path.join(self.tmp.name, 'projects')
        self.jobs = os.path.join(self.tmp.name, 'jobs')
        os.makedirs(os.path.join(self.projects, 'project'))
        os.makedirs(self.jobs)
        for name, value in [('PROJECTS', self.projects), ('JOBS_DIR', self.jobs)]:
            p = patch.object(config, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(claude, '_live_workers', return_value={})
        self.workers = p.start()
        self.addCleanup(p.stop)
        p = patch.object(claude, '_pid_alive', side_effect=lambda pid: type(pid) is int and pid > 0)
        p.start()
        self.addCleanup(p.stop)

    def transcript(self, sid, *rows):
        path = os.path.join(self.projects, 'project', sid + '.jsonl')
        with open(path, 'w') as f:
            for row in rows:
                f.write(json.dumps(row, separators=(',', ':')) + '\n')
        return path

    def job(self, short, **state):
        directory = os.path.join(self.jobs, short)
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, 'state.json'), 'w') as f:
            json.dump(state, f)
        return os.path.join(directory, 'state.json')

    def moved(self, sid='original', job='job-id'):
        self.transcript(sid, {'type': 'user'}, {'type': 'continued-in', 'continuedInSessionId': job})

    def test_live_repl_attaches_its_short(self):
        self.workers.return_value = {'beef1234': {'sessionId': 'session-id', 'replPid': 123}}
        self.assertEqual(claude.resume_target('session-id'), {'action': 'attach', 'sid': 'session-id', 'short': 'beef1234', 'why': 'live-job'})

    def test_continued_in_live_job_attaches_job_short_not_prefix(self):
        self.moved()
        self.workers.return_value = {'beef1234': {'sessionId': 'job-id', 'replPid': 123}}
        self.assertEqual(claude.resume_target('original'), {'action': 'attach', 'sid': 'job-id', 'short': 'beef1234', 'why': 'live-job'})

    def test_finished_job_with_transcript_resumes_job(self):
        self.moved()
        self.transcript('job-id', {'type': 'file-history-snapshot'}, {'type': 'assistant'})
        self.job('beef1234', sessionId='job-id')
        self.assertEqual(claude.resume_target('original'), {'action': 'resume', 'sid': 'job-id', 'short': '', 'why': 'job-conversation', 'from': 'original', 'job_short': 'beef1234'})

    def test_job_own_identity_beats_earlier_resume_session_match(self):
        from aitracker import models, term_gate
        self.moved()
        self.transcript('job-id', {'type': 'assistant'})
        self.job('aaaa1111', sessionId='other', resumeSessionId='job-id', respawnFlags=['--settings', '/wrong.json'])
        self.job('beef1234', sessionId='job-id', respawnFlags=['--settings', '/right.json'])
        with patch.object(models, 'wrapper_for_settings_path', side_effect=lambda p: {'path': '/right-wrapper' if p == '/right.json' else '/wrong-wrapper'}):
            rt = claude.resume_target('original')
            opts = term_gate.resume_options(rt, 'original', {})
        self.assertEqual(rt['job_short'], 'beef1234')
        self.assertEqual(opts, {'choice': '/right-wrapper'})

    def test_moved_from_uses_original_session_wrapper_when_job_has_no_record(self):
        from aitracker import models, term_gate
        original = '11111111-2222-4333-8444-555555555555'
        self.transcript(original, {'type': 'user'})
        self.job('1704ed85', sessionId='job-id', movedFromSessionId=original)
        rt = claude.resume_target('job-id')
        with patch.object(models, 'wrapper_for_settings_path', return_value=None), \
             patch.object(models, 'wrapper_for', side_effect=lambda sid: {'path': '/claude-mix'} if sid == original else None) as resolve:
            opts = term_gate.resume_options(rt, 'job-id', {})
        self.assertEqual(rt['sid'], original)
        self.assertEqual(rt['why'], 'moved-from')
        self.assertEqual(opts, {'choice': '/claude-mix'})
        resolve.assert_called_once_with(original)

    def test_failed_job_no_transcript_resumes_original(self):
        self.moved()
        self.assertEqual(claude.resume_target('original'), {'action': 'resume', 'sid': 'original', 'short': '', 'why': 'original'})
        self.transcript('job-id', {'type': 'file-history-snapshot'})
        self.assertEqual(claude.resume_target('original')['sid'], 'original')

    def test_job_id_without_transcript_resumes_moved_from(self):
        original = '11111111-2222-4333-8444-555555555555'
        self.transcript(original, {'type': 'user'})
        self.job('beef1234', sessionId='job-id', movedFromSessionId=original)
        self.assertEqual(claude.resume_target('job-id'), {'action': 'resume', 'sid': original, 'short': '', 'why': 'moved-from', 'from': 'job-id', 'job_short': 'beef1234'})
        self.job('beef1234', sessionId='another', resumeSessionId='job-id', movedFromSessionId=original)
        self.assertEqual(claude.resume_target('job-id')['why'], 'direct')
        self.job('ffffffff', sessionId='job-id', movedFromSessionId=original)
        self.assertEqual(claude.resume_target('job-id')['why'], 'moved-from')

    def test_plain_session_direct(self):
        self.transcript('original', {'type': 'user'})
        self.assertEqual(claude.resume_target('original'), {'action': 'resume', 'sid': 'original', 'short': '', 'why': 'direct'})

    def test_never_raises_on_garbage(self):
        for sid in (None, {}, [], 42, '../etc', ''):
            result = claude.resume_target(sid)
            self.assertEqual(result['action'], 'resume')
            self.assertEqual(result['why'], 'direct')
        self.workers.side_effect = RuntimeError('broken')
        self.assertEqual(claude.resume_target('original')['why'], 'direct')

    def test_job_fields_settings_path_only_never_inline(self):
        original = '11111111-2222-4333-8444-555555555555'
        path = self.job('deadbeef', respawnFlags=['--settings', '/some/gateway.json'], movedFromSessionId=original, sessionId='job-id')
        self.assertEqual(claude._job_fields(path)['settings'], '/some/gateway.json')
        self.assertEqual(claude._job_fields(path)['moved_from'], original)
        self.assertEqual(claude.job_settings_path('deadbeef'), '/some/gateway.json')
        for value in ('{"env":{"x":"secret"}}', 'relative.json', '/not-json', None):
            self.job('deadbeef', respawnFlags=['--settings', value], movedFromSessionId='../bad')
            fields = claude._job_fields(path)
            self.assertEqual(fields['settings'], '')
            self.assertEqual(fields['moved_from'], '')
        self.assertEqual(claude.job_settings_path('../bad'), '')

    def test_missing_or_unsafe_repl_does_not_attach(self):
        self.workers.return_value = {'../bad': {'sessionId': 'original', 'replPid': 123}, 'deadbeef': {'sessionId': 'original', 'replPid': 0}}
        self.assertEqual(claude.resume_target('original')['why'], 'direct')

    def test_turn_detection_is_bounded_and_ignores_invalid_json(self):
        path = self.transcript('x', {'type': 'file-history-snapshot'})
        with open(path, 'ab') as f:
            f.write(b'x' * (1 << 20) + b'\n{"type":"user"}\n')
        self.assertFalse(claude._has_turns(path))
        with open(path, 'wb') as f:
            f.write(b'not json type:user\n{"type":"user"}\n')
        self.assertTrue(claude._has_turns(path))


if __name__ == '__main__':
    unittest.main()
