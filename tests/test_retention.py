import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch

from aitracker import retention, config


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        self.home = os.path.join(self.root, 'home')
        self.cwd = os.path.join(self.root, 'project')
        self.projects = os.path.join(self.root, 'transcripts')
        self.managed = os.path.join(self.root, 'managed.json')
        os.makedirs(self.home)
        os.makedirs(self.cwd)
        os.makedirs(os.path.join(self.projects, 'p'))
        self.now = 2000000000
        for target, value in ((retention, 'MANAGED_SETTINGS'), (config, 'PROJECTS')):
            p = patch.object(target, value, self.managed if target is retention else self.projects)
            p.start(); self.addCleanup(p.stop)
        p = patch('os.path.expanduser', side_effect=lambda s: s.replace('~', self.home, 1) if s.startswith('~') else s)
        p.start(); self.addCleanup(p.stop)
        p = patch('time.time', return_value=self.now)
        p.start(); self.addCleanup(p.stop)

    def setting(self, path, value):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w') as f:
            json.dump(value, f)

    def transcript(self, entries, age=40, timestamp=None):
        path = os.path.join(self.projects, 'p', str(time.time_ns()) + '.jsonl')
        with open(path, 'w') as f:
            for entry in entries:
                f.write(json.dumps({'cwd': self.cwd, 'entrypoint': entry, 'timestamp': timestamp}) + '\n')
        t = self.now - age * 86400
        os.utime(path, (t, t))
        return path

    def test_desktop_unlimited(self):
        self.transcript(['claude-desktop'])
        r = retention.claude_retention()
        self.assertEqual((r['at_risk'], r['exempt']), (0, 1))

    def test_latest_entrypoint_wins(self):
        self.transcript(['cli', 'claude-desktop'])
        r = retention.claude_retention()
        self.assertEqual((r['at_risk'], r['exempt']), (0, 1))

    def test_cli_early_warning(self):
        self.transcript(['cli'], age=28)
        self.assertEqual(retention.claude_retention()['at_risk'], 1)

    def test_precedence(self):
        user = os.path.join(self.home, '.claude', 'settings.json')
        project = os.path.join(self.cwd, '.claude', 'settings.json')
        local = os.path.join(self.cwd, '.claude', 'settings.local.json')
        self.transcript(['cli'])
        self.setting(user, {'cleanupPeriodDays': 60}); self.setting(project, {'cleanupPeriodDays': 10})
        self.assertEqual(retention.resolve_settings(self.cwd)['days'], 10)
        self.setting(local, {'cleanupPeriodDays': 20})
        self.assertEqual(retention.resolve_settings(self.cwd)['days_source'], 'project-local')
        self.assertEqual(retention.resolve_settings(self.cwd)['days'], 20)
        self.setting(self.managed, {'cleanupPeriodDays': 90})
        self.assertEqual(retention.resolve_settings(self.cwd)['days_source'], 'managed')
        self.assertEqual(retention.resolve_settings(self.cwd)['days'], 90)
        for p in (user, project, local, self.managed): os.unlink(p)
        self.assertEqual((retention.resolve_settings(self.cwd)['days'], retention.resolve_settings(self.cwd)['days_source']), (30, 'default'))

    def test_desktop_limit(self):
        self.transcript(['claude-desktop'], age=15)
        self.assertEqual(retention.claude_retention()['desktop_days'], 0)
        self.setting(os.path.join(self.home, '.claude', 'settings.json'), {'desktopSessionCleanupPeriodDays': 14})
        self.assertEqual(retention.claude_retention()['at_risk'], 1)

    def test_mtime_not_creation(self):
        self.transcript(['cli'], age=1, timestamp='2020-01-01T00:00:00Z')
        self.assertEqual(retention.claude_retention()['at_risk'], 0)

    def test_invalid_or_oversize_is_unknown(self):
        p = os.path.join(self.cwd, '.claude', 'settings.local.json')
        os.makedirs(os.path.dirname(p))
        with open(p, 'w') as f: f.write('{')
        self.transcript(['cli'])
        self.assertEqual(retention.claude_retention()['at_risk'], 0)
        self.assertEqual(retention.resolve_settings(self.cwd)['days_source'], 'unknown')
        with open(p, 'w') as f: f.write(' ' * (1024 * 1024 + 1))
        self.assertEqual(retention.resolve_settings(self.cwd)['days_source'], 'unknown')

    def test_basis_and_unknown_entrypoint(self):
        self.transcript(['other'])
        r = retention.claude_retention()
        self.assertEqual(r['basis'], 'last-write-approx')
        self.assertEqual((r['at_risk'], r['exempt'], r['unknown']), (0, 0, 1))
        self.assertIn('last activity', retention.summary(r))

    def test_desktop_does_not_need_cwd_from_oversized_older_line(self):
        path = os.path.join(self.projects, 'p', 'oversized.jsonl')
        with open(path, 'wb') as f:
            f.write(b'x' * (32 * 1024 * 1024 + 1) + b'\n')
            f.write(b'{"entrypoint":"claude-desktop"}\n')
        os.utime(path, (self.now - 40 * 86400,) * 2)
        self.assertEqual(retention.claude_retention()['exempt'], 1)

    def test_large_valid_period_does_not_overflow(self):
        self.setting(os.path.join(self.home, '.claude', 'settings.json'), {'cleanupPeriodDays': 10 ** 400})
        self.transcript(['cli'])
        with patch('time.time', return_value=float(self.now)):
            self.assertEqual(retention.claude_retention()['at_risk'], 0)

    def test_identity_reads_recent_metadata_without_scanning_whole_log(self):
        import builtins
        path = self.transcript(['cli'])
        with open(path, 'a') as f:
            f.write(json.dumps({'content': 'x' * 2000000}) + '\n')
            f.write(json.dumps({'entrypoint':'claude-desktop', 'cwd':self.cwd}) + '\n')
        original = builtins.open
        read_bytes = [0]
        class Counted:
            def __init__(self, inner): self.inner = inner
            def __enter__(self): self.inner.__enter__(); return self
            def __exit__(self, *args): return self.inner.__exit__(*args)
            def __getattr__(self, name): return getattr(self.inner, name)
            def read(self, *args):
                data = self.inner.read(*args); read_bytes[0] += len(data); return data
            def __iter__(self):
                for line in self.inner:
                    read_bytes[0] += len(line)
                    yield line
        def counted(name, *args, **kwargs):
            f = original(name, *args, **kwargs)
            return Counted(f) if name == path else f
        with patch('builtins.open', side_effect=counted):
            self.assertEqual(retention._identity(path), ('claude-desktop', self.cwd))
        self.assertLess(read_bytes[0], 200000)

    def test_identity_bounded_and_memoized(self):
        import builtins
        path = os.path.join(self.projects, 'p', 'no-entry.jsonl')
        with open(path, 'wb') as f:
            f.write(b'{"type":"user"}\n' * 140000)
        original = builtins.open
        opened, read_bytes = [], [0]
        class Counted:
            def __init__(self, inner): self.inner = inner
            def __enter__(self): self.inner.__enter__(); return self
            def __exit__(self, *args): return self.inner.__exit__(*args)
            def __getattr__(self, name): return getattr(self.inner, name)
            def read(self, *args):
                data = self.inner.read(*args); read_bytes[0] += len(data); return data
        def counted(name, *args, **kwargs):
            f = original(name, *args, **kwargs)
            if name == path:
                opened.append(name)
                return Counted(f)
            return f
        with patch('builtins.open', side_effect=counted):
            self.assertEqual(retention._identity(path), ('', ''))
            self.assertLessEqual(read_bytes[0], 1024 * 1024)
            self.assertEqual(retention._identity(path), ('', ''))
            self.assertEqual(len(opened), 1)
            with original(path, 'ab') as f:
                f.write(b'{"entrypoint":"cli","cwd":"/test"}\n')
            self.assertEqual(retention._identity(path), ('cli', '/test'))
            self.assertEqual(len(opened), 2)

    def test_identity_cache_does_not_reopen(self):
        import builtins
        path = self.transcript(['cli'])
        original = builtins.open
        opened = []
        def counted(name, *args, **kwargs):
            if name == path: opened.append(name)
            return original(name, *args, **kwargs)
        with patch('builtins.open', side_effect=counted):
            self.assertEqual(retention._identity(path), ('cli', self.cwd))
            self.assertEqual(retention._identity(path), ('cli', self.cwd))
        self.assertEqual(len(opened), 1)

    def test_identity_concurrent_readers_share_cache(self):
        import builtins
        import threading
        path = self.transcript(['cli'])
        original = builtins.open
        opened = []
        def counted(name, *args, **kwargs):
            if name == path:
                opened.append(name)
                time.sleep(0.02)
            return original(name, *args, **kwargs)
        results = []
        with patch('builtins.open', side_effect=counted):
            threads = [threading.Thread(target=lambda: results.append(retention._identity(path))) for _ in range(8)]
            for worker in threads: worker.start()
            for worker in threads: worker.join(2)
        self.assertEqual(results, [('cli', self.cwd)] * 8)
        self.assertEqual(len(opened), 1)

    def test_identity_ignores_partial_record_at_tail_limit(self):
        path = os.path.join(self.projects, 'p', 'partial.jsonl')
        with open(path, 'wb') as f:
            f.write(b'x' * (1024 * 1024) + b'{"entrypoint":"cli","cwd":"/test"}\n')
        self.assertEqual(retention._identity(path), ('', ''))

    def test_settings_follows_symlink(self):
        target = os.path.join(self.root, 'target.json')
        self.setting(target, {'cleanupPeriodDays': 60, 'secret': 'not retained'})
        os.makedirs(os.path.join(self.cwd, '.claude'))
        os.symlink(target, os.path.join(self.cwd, '.claude', 'settings.local.json'))
        self.assertEqual(retention.resolve_settings(self.cwd)['days'], 60)
        self.assertEqual(retention._settings(target), {'cleanupPeriodDays': 60})

    def test_fifo_settings_do_not_block(self):
        import threading
        path = os.path.join(self.cwd, '.claude', 'settings.local.json')
        os.makedirs(os.path.dirname(path))
        os.mkfifo(path)
        result = []
        worker = threading.Thread(target=lambda: result.append(retention.resolve_settings(self.cwd)), daemon=True)
        worker.start()
        worker.join(0.5)
        blocked = worker.is_alive()
        if blocked:
            fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
            os.close(fd)
            worker.join(1)
        self.assertFalse(blocked, 'settings FIFO blocked the reader')
        self.assertEqual(result[0]['days_source'], 'unknown')

    def test_managed_retention_does_not_recommend_user_settings(self):
        self.setting(self.managed, {'cleanupPeriodDays': 60})
        status = retention.claude_retention()
        self.assertEqual(status['days_source'], 'managed')
        self.assertNotIn('~/.claude/settings.json', status['summary'])
        self.assertIn('managed', status['summary'])

    def test_route_is_readonly_and_serves_status(self):
        from aitracker import server
        self.transcript(['cli'], age=28)
        self.assertIn('/api/retention', server._RO_GET_ALLOW)
        handler = server.Handler.__new__(server.Handler)
        handler.path = '/api/retention'
        handler._authok = lambda: True
        handler._readonly = lambda: True
        result = []
        handler._json = lambda obj, *args, **kwargs: result.append(obj)
        handler.do_GET()
        self.assertEqual(result[0]['at_risk'], 1)
        self.assertIn('last activity', result[0]['summary'])

    def test_standalone_includes_retention_before_server(self):
        from scripts.bundle import ORDER
        self.assertLess(ORDER.index('retention.py'), ORDER.index('server.py'))

    def test_config_server_line_and_copy(self):
        from tests.test_cr_dialogs_config_exec import _HARNESS, _run, _HAS_NODE
        if not _HAS_NODE:
            self.skipTest('node not on PATH')
        prefix = _HARNESS.split('// server state the stubbed fetch serves')[0]
        prefix = prefix.replace("this.attrs={};this.handlers={};", "this.attrs={};this.handlers={};this.dataset={};")
        tail = r'''
let copied = '';
Object.defineProperty(global, 'navigator', {value:{clipboard:{writeText(text){copied=text; return Promise.resolve();}}}, configurable:true});
global.fetch = (url) => Promise.resolve({ok:true, json:() => Promise.resolve(
  url === '/api/retention' ? {days:60, summary:'Last activity retention readout'} : {})});
const tick = () => new Promise(r => setTimeout(r, 20));
const SRC = require('fs').readFileSync(process.argv[2], 'utf8');
(async () => {
  (0, eval)(SRC);
  const root = new El('div');
  window.CR.dialogs.mount(root, {icon: () => ''});
  window.CR.dialogs.open('config', {section:'Server'});
  await tick(); await tick();
  const row = root.querySelectorAll('.cr-cfg-row').find(r => r.textContent.includes('Transcript retention'));
  const shown = row && row.textContent.includes('Last activity retention readout');
  const btn = row && row.querySelector('.cr-copybtn');
  if (btn) btn.fire('click');
  await tick();
  console.log(JSON.stringify({shown:!!shown, copied}));
})().catch(e => {console.error(e); process.exit(1);});
'''
        result = _run(prefix + tail)
        self.assertEqual(result, {'shown': True, 'copied': '"cleanupPeriodDays": 60'})


if __name__ == '__main__': unittest.main()
