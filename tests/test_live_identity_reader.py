"""One process snapshot verifies live identity before a terminal can be reused."""
import json
import os
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from bob import config
from bob.providers import claude


class LiveIdentityReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = patch.object(config, 'LIVE_SESSIONS_DIR', self.tmp.name)
        p.start()
        self.addCleanup(p.stop)
        p = patch.object(claude, '_pid_alive', side_effect=lambda pid: pid in (101, 102))
        p.start()
        self.addCleanup(p.stop)

    def pidfile(self, pid, **values):
        row = {'pid': pid, 'procStart': 'Wed Dec 16 12:34:56 2026', 'sessionId': 'session-one', 'kind': 'interactive'}
        row.update(values)
        path = os.path.join(self.tmp.name, str(pid) + '.json')
        with open(path, 'w') as f:
            json.dump(row, f)
        return path

    @staticmethod
    def ps(stdout, rc=0):
        return subprocess.CompletedProcess([], rc, stdout=stdout, stderr='')

    def test_pid_tty_pgid_parsed_and_procstart_validated(self):
        self.pidfile(101, parkedJobId='deadbeef')
        out = ' 101 100 ttys001 Wed Dec 16 12:34:56 2026\n 200 100 ttys001 Wed Dec 16 12:34:50 2026\n'
        with patch.object(claude.subprocess, 'run', return_value=self.ps(out)) as run:
            entries, ttys = claude.live_identities([200])
        self.assertEqual(entries, [{'pid': 101, 'pgid': 100, 'tty': 'ttys001', 'sid': 'session-one', 'kind': 'interactive', 'parked': True, 'proc_start': 'Wed Dec 16 12:34:56 2026'}])
        self.assertEqual(ttys, {200: 'ttys001'})
        self.assertEqual(run.call_count, 1)
        args, kw = run.call_args
        self.assertEqual(args[0][:4], ['ps', '-o', 'pid=,pgid=,tty=,lstart=', '-p'])
        self.assertEqual(set(args[0][4].split(',')), {'101', '200'})
        self.assertEqual((kw['env']['LC_ALL'], kw['env']['TZ'], kw['timeout']), ('C', 'UTC', 2))

    def test_entries_carry_proc_start(self):
        self.pidfile(101, procStart='Wed Dec  6 12:34:56 2026')
        with patch.object(claude.subprocess, 'run', return_value=self.ps('101 100 ttys001 Wed Dec  6 12:34:56 2026\n')):
            entries, _ = claude.live_identities()
        self.assertEqual(entries[0].get('proc_start'), 'Wed Dec 6 12:34:56 2026')

    def test_bad_procstart_dropped(self):
        self.pidfile(101, procStart='different')
        self.pidfile(102, procStart='')
        with patch.object(claude.subprocess, 'run', return_value=self.ps('101 100 ttys001 Wed Dec 16 12:34:56 2026\n102 100 ttys001 Wed Dec 16 12:34:56 2026\n')):
            self.assertEqual(claude.live_identities()[0], [])

    def test_ps_failure_returns_empty(self):
        self.pidfile(101)
        for result in (self.ps('', 1), subprocess.TimeoutExpired('ps', 2), OSError('no ps')):
            with patch.object(claude.subprocess, 'run', side_effect=result if isinstance(result, Exception) else None, return_value=result):
                self.assertEqual(claude.live_identities([200]), ([], {}))

    def test_only_whitelisted_pidfile_keys_read(self):
        path = self.pidfile(101)
        accessed = []
        class Tracking(dict):
            def get(self, key, default=None):
                accessed.append(key)
                return super().get(key, default)
        with patch.object(claude.json, 'load', return_value=Tracking(pid=101, procStart='start', sessionId='s', sensitive='hidden')):
            parsed = claude._pidfile(path, claude._IDENTITY_FIELDS)
        self.assertEqual(set(accessed), {'pid', 'procStart', 'sessionId', 'kind', 'jobId', 'parkedJobId'})
        self.assertNotIn('sensitive', parsed)

    def test_running_sessions_unchanged_after_factor(self):
        self.pidfile(101, entrypoint='cli', version='1.0', status='idle', cwd='/tmp')
        with patch.object(claude, '_ps_lstart', return_value='Wed Dec 16 12:34:56 2026'), patch.object(claude, 'find_session', return_value=None), patch.object(claude, 'session_label', return_value='Example'):
            rows = claude.running_sessions()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]['id'], rows[0]['pid'], rows[0]['host'], rows[0]['state'], rows[0]['title']), ('session-one', 101, 'tui', 'idle', 'Example'))

    def test_filename_mismatch_and_missing_tty_are_not_live_identities(self):
        path = self.pidfile(101)
        with open(path, 'w') as f:
            json.dump({'pid': 102, 'procStart': 'Wed Dec 16 12:34:56 2026', 'sessionId': 's'}, f)
        with patch.object(claude.subprocess, 'run', return_value=self.ps('102 100 ttys001 Wed Dec 16 12:34:56 2026\n')):
            self.assertEqual(claude.live_identities(), ([], {}))
        self.pidfile(101)
        with patch.object(claude.subprocess, 'run', return_value=self.ps('101 100 ?? Wed Dec 16 12:34:56 2026\n')):
            self.assertEqual(claude.live_identities(), ([], {}))


if __name__ == '__main__':
    unittest.main()
