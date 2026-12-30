import json
import os
import subprocess
import tempfile
import time
import types
import unittest
from unittest import mock

from bob import health, retention, server
from tests.test_tunnel import _ServerCase, _get


class HealthChecks(unittest.TestCase):
    def setUp(self):
        health._CACHE = {'at': 0, 'value': None}
        health._SERVICE = None
        health._RETENTION = None
        if hasattr(health, '_AGENT_AVAILABLE'):
            health._AGENT_AVAILABLE = {}

    def test_hook_only_reads_approved_events(self):
        with tempfile.TemporaryDirectory() as home:
            os.makedirs(os.path.join(home, '.claude'))
            path = os.path.join(home, '.claude', 'settings.json')
            with mock.patch('bob.health.os.path.expanduser', return_value=path), \
                 mock.patch.object(health, 'MANAGED_SETTINGS', os.path.join(home, 'missing-managed'), create=True):
                self.assertFalse(health._hook())
                with open(path, 'w') as f:
                    json.dump({'hooks': {'Other': [{'hooks': [{'command': 'hooks/drain-notes.py'}]}]},
                               'secret': 'do-not-return'}, f)
                self.assertFalse(health._hook())
                with open(path, 'w') as f:
                    json.dump({'hooks': {'Stop': [{'hooks': [{'command': 'python hooks/drain-notes.py'}]}]}}, f)
                self.assertTrue(health._hook())
                with open(path, 'w') as f:
                    f.write(' ' * (1024 * 1024 + 1))
                self.assertIsNone(health._hook())

    def test_hook_in_managed_settings_is_seen(self):
        with tempfile.TemporaryDirectory() as home:
            user = os.path.join(home, 'missing-user')
            managed = os.path.join(home, 'managed.json')
            with open(managed, 'w') as f:
                json.dump({'hooks': {'Stop': [{'hooks': [{'command': 'hooks/drain-notes.py'}]}]}}, f)
            with mock.patch.object(health, 'MANAGED_SETTINGS', managed, create=True), \
                 mock.patch('bob.health.os.path.expanduser', return_value=user):
                self.assertTrue(health._hook())

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'FIFO unavailable')
    def test_hook_fifo_is_not_opened(self):
        with tempfile.TemporaryDirectory() as home:
            fifo = os.path.join(home, 'settings.json')
            os.mkfifo(fifo)
            with mock.patch.object(health, 'MANAGED_SETTINGS', os.path.join(home, 'missing'), create=True), \
                 mock.patch('bob.health.os.path.expanduser', return_value=fifo), \
                 mock.patch('builtins.open', side_effect=AssertionError('non-regular file opened')):
                self.assertIsNone(health._hook())

    def test_check_branches_and_cache(self):
        health.note_service({'supported': True, 'installed': False, 'error': ''})
        health.note_retention({'at_risk': 3, 'summary': 'three at risk', 'unknown': 0})
        agent = types.SimpleNamespace(_AGENT_VERSIONS={'claude': {'version': '1'}, 'auggie': {'error': 'bad'}})
        model = types.SimpleNamespace(_SCAN={'at': 1}, _cached=lambda: [])
        usage = types.SimpleNamespace(status=lambda: {'state': 'idle'})
        with mock.patch.dict('sys.modules', {'bob.agent_cli': agent, 'bob.models': model,
                                             'bob.usage_acc': usage}), \
             mock.patch.object(health, '_hook', return_value=False), \
             mock.patch.object(health.gateway, 'claude_auth_cached', return_value={'logged_in': False}), \
             mock.patch.object(health.accounts, 'openrouter_peek', return_value={'key_set': False}), \
             mock.patch.object(health.tindex, 'status', return_value={'state': 'unavailable'}):
            rows = {x['id']: x for x in health.checks(100)}
            self.assertEqual({k for k, v in rows.items() if v['ok'] is False},
                             {'hook', 'service', 'claude-login', 'auggie-version', 'retention', 'index'})
            self.assertTrue(rows['claude-version']['ok'])
            self.assertIsNone(rows['hook']['fix'])
            self.assertIn('hooks/drain-notes.py', rows['hook']['detail'])
            self.assertIn('Stop', rows['hook']['detail'])
            self.assertIn('~/.claude/settings.json', rows['hook']['detail'])
            self.assertEqual(rows['retention']['detail'], '3 sessions at risk of cleanup.')
            self.assertNotEqual(rows['retention']['detail'], 'three at risk')
            with mock.patch.object(health, '_hook', side_effect=AssertionError('cache missed')):
                self.assertEqual(health.checks(101)[0]['ok'], False)

    def test_folder_rename_row_states(self):
        fake = types.SimpleNamespace(status=lambda: {
            'state': 'refused', 'reason': 'target exists',
            'command': 'mv old new'})
        with mock.patch.dict('sys.modules', {'bob.folder_rename': fake,
                                             'bob.agent_cli': None,
                                             'bob.models': None,
                                             'bob.usage_acc': None}), \
             mock.patch.object(health, '_hook', return_value=True), \
             mock.patch.object(health.gateway, 'claude_auth_cached', return_value=None), \
             mock.patch.object(health.accounts, 'openrouter_peek', return_value={'key_set': True}), \
             mock.patch.object(health.tindex, 'status', return_value={'state': 'idle'}):
            rows = {x['id']: x for x in health.checks(100)}
            row = rows['folder-rename']
            self.assertFalse(row['ok'])
            self.assertIn('target exists', row['detail'])
            self.assertEqual(row['fix']['items'][0]['command'], 'mv old new')
        health._CACHE = {'at': 0, 'value': None}
        fake = types.SimpleNamespace(status=lambda: {'state': 'done'})
        with mock.patch.dict('sys.modules', {'bob.folder_rename': fake,
                                             'bob.agent_cli': None,
                                             'bob.models': None,
                                             'bob.usage_acc': None}), \
             mock.patch.object(health, '_hook', return_value=True), \
             mock.patch.object(health.gateway, 'claude_auth_cached', return_value=None), \
             mock.patch.object(health.accounts, 'openrouter_peek', return_value={'key_set': True}), \
             mock.patch.object(health.tindex, 'status', return_value={'state': 'idle'}):
            rows = {x['id']: x for x in health.checks(100)}
            self.assertTrue(rows['folder-rename']['ok'])

    def test_folder_rename_row_uses_the_real_basename_and_skips_silently(self):
        def row_for(status):
            health._CACHE = {'at': 0, 'value': None}
            fake = types.SimpleNamespace(status=lambda: status)
            with mock.patch.dict('sys.modules', {'bob.folder_rename': fake,
                                                 'bob.agent_cli': None,
                                                 'bob.models': None,
                                                 'bob.usage_acc': None}), \
                 mock.patch.object(health, '_hook', return_value=True), \
                 mock.patch.object(health.gateway, 'claude_auth_cached',
                                   return_value=None), \
                 mock.patch.object(health.accounts, 'openrouter_peek',
                                   return_value={'key_set': True}), \
                 mock.patch.object(health.tindex, 'status',
                                   return_value={'state': 'idle'}):
                return {x['id']: x for x in health.checks(100)}.get('folder-rename')

        row = row_for({'state': 'skip', 'name': 'bob'})
        self.assertTrue(row['ok'])
        self.assertEqual(row['detail'], 'The checkout folder is bob.')
        self.assertIsNone(row_for({'state': 'skip', 'name': 'ai-tracker'}))
        self.assertIsNone(row_for({'state': 'skipped', 'name': 'ai-tracker'}))
        row = row_for({'state': 'done', 'name': 'bobthebuilder'})
        self.assertTrue(row['ok'])
        self.assertEqual(row['detail'],
                         'The checkout folder is bobthebuilder.')

    def test_empty_caches_are_not_checked(self):
        with mock.patch.dict('sys.modules', {'bob.agent_cli': None, 'bob.models': None}), \
             mock.patch.object(health, '_hook', return_value=True), \
             mock.patch.object(health.gateway, 'claude_auth_cached', return_value=None), \
             mock.patch.object(health.accounts, 'openrouter_peek', return_value={'key_set': True}), \
             mock.patch.object(health.tindex, 'status', return_value={'state': 'idle'}):
            rows = {row['id']: row for row in health.checks(100)}
            for key in ('service', 'claude-login', 'claude-version', 'auggie-version', 'wrappers', 'retention'):
                self.assertIsNone(rows[key]['ok'], key)
                self.assertIn('Not checked yet. Open Config', rows[key]['detail'])
            self.assertIsNone(rows['index']['ok'])
            self.assertIsNone(rows['index']['fix'])
            self.assertIn('Not checked yet.', rows['index']['detail'])
            self.assertIn('direct scan', rows['index']['detail'])

    def test_healthy_service_watch_row_has_no_banner_item(self):
        from bob import schedule
        health.note_service_watch({
            schedule.LABEL: {'ok': True, 'state': 'ok'},
            schedule.SVC_LABEL: {'ok': True, 'state': 'ok'}})
        with mock.patch.object(health, '_hook', return_value=False), \
             mock.patch.object(health.gateway, 'claude_auth_cached',
                               return_value={'logged_in': True}), \
             mock.patch.object(health.accounts, 'openrouter_peek',
                               return_value={'key_set': False}), \
             mock.patch.object(health.tindex, 'status',
                               return_value={'state': 'unavailable'}):
            rows = {x['id']: x for x in health.checks(100)}
        row = rows['service-watch']
        self.assertTrue(row['ok'])
        self.assertFalse(row['optional'])
        banner = [r['id'] for r in rows.values()
                  if r['ok'] is False or r['ok'] is None or r['optional']]
        self.assertNotIn('service-watch', banner)

    def test_service_watch_off_row_is_ok_and_not_optional(self):
        from bob import schedule
        with mock.patch.dict(os.environ, {'BOB_SERVICE_WATCH': '0'}), \
             mock.patch.object(schedule, 'watch_once') as watch, \
             mock.patch.object(server.time, 'sleep') as sleep:
            server._service_watch_thread()
        watch.assert_not_called()
        sleep.assert_not_called()
        with mock.patch.object(health, '_hook', return_value=False), \
             mock.patch.object(health.gateway, 'claude_auth_cached',
                               return_value={'logged_in': True}), \
             mock.patch.object(health.accounts, 'openrouter_peek',
                               return_value={'key_set': False}), \
             mock.patch.object(health.tindex, 'status',
                               return_value={'state': 'unavailable'}):
            rows = {x['id']: x for x in health.checks(100)}
        row = rows['service-watch']
        self.assertTrue(row['ok'])
        self.assertFalse(row['optional'])
        self.assertIn('off', row['detail'])

    def test_malformed_rename_report_does_not_break_health(self):
        from bob import rename_sweep
        with tempfile.TemporaryDirectory() as tmp:
            roots = rename_sweep.Roots(
                tmp, os.path.join(tmp, 'bob'), os.path.join(tmp, 'aitracker'),
                os.path.join(tmp, 'home'), os.path.join(tmp, 'agents'),
                os.path.join(tmp, 'logs'), os.path.join(tmp, 'tmp'), os.getuid(),
                report_file=os.path.join(tmp, 'rename_sweep.json'))
            with open(roots.report_file, 'w') as fh:
                json.dump({'swept': {'user_extra': [
                    {'id': 'x', 'fix': []}]}}, fh)
            old = dict(rename_sweep._LAST)
            try:
                rename_sweep._cache({'at': time.time(), 'items': [],
                                     'counts': {}, 'required': 0}, roots)
                with mock.patch.object(health, '_hook', return_value=False), \
                     mock.patch.object(health.gateway, 'claude_auth_cached',
                                       return_value={'logged_in': True}), \
                     mock.patch.object(health.accounts, 'openrouter_peek',
                                       return_value={'key_set': False}), \
                     mock.patch.object(health.tindex, 'status',
                                       return_value={'state': 'unavailable'}):
                    rows = health.checks(100)
            finally:
                rename_sweep._LAST.clear()
                rename_sweep._LAST.update(old)
        self.assertTrue(any(r['id'] == 'service' for r in rows))

    def test_optional_key_and_wrapper_are_neutral(self):
        model = types.SimpleNamespace(_SCAN={'at': 1}, _cached=lambda: [])
        with mock.patch.dict('sys.modules', {'bob.models': model}), \
             mock.patch.object(health, '_hook', return_value=True), \
             mock.patch.object(health.accounts, 'openrouter_peek', return_value={'key_set': False}), \
             mock.patch.object(health.tindex, 'status', return_value={'state': 'ready'}):
            rows = {x['id']: x for x in health.checks(100)}
            for name in ('openrouter', 'wrappers'):
                self.assertTrue(rows[name]['ok'])
                self.assertTrue(rows[name]['optional'])
                self.assertIn('not set up (optional)', rows[name]['detail'].lower())

    def test_missing_auggie_is_neutral(self):
        health.note_agent_status({'agents': [{'id': 'auggie', 'path': ''}]})
        with mock.patch.object(health, '_hook', return_value=True), \
             mock.patch.object(health.tindex, 'status', return_value={'state': 'ready'}):
            row = next(x for x in health.checks(100) if x['id'] == 'auggie-version')
            self.assertTrue(row['ok'])
            self.assertTrue(row['optional'])
            self.assertIn('not set up (optional)', row['detail'].lower())

    def test_index_lock_contention_is_updating_not_failure(self):
        with mock.patch.object(health, '_hook', return_value=True):
            for status in ({'state': 'unavailable', 'reason': 'BlockingIOError'}, {'state': 'busy', 'reason': ''}):
                health._CACHE = {'at': 0, 'value': None}
                with mock.patch.object(health.tindex, 'status', return_value=status):
                    row = next(x for x in health.checks(100) if x['id'] == 'index')
                self.assertIsNone(row['ok'])
                self.assertEqual(row['state'], 'updating')
                self.assertIs(row['neutral'], True)
                self.assertIn('updating', row['detail'].lower())
                self.assertIsNone(row['fix'])

    def test_index_row_states_and_counts(self):
        base = {'docs': 1250, 'total': 1250, 'pending': 0, 'built_pct': 100, 'swept_at': 1000.5, 'reason': ''}
        cases = {
            'ready': (dict(base, state='ready'), True, False),
            'stale': (dict(base, state='stale', docs=1247, pending=3, built_pct=99), True, True),
            'building': (dict(base, state='building', docs=600, pending=650, built_pct=48), None, True),
        }
        with mock.patch.object(health, '_hook', return_value=True):
            for state, (status, ok, neutral) in cases.items():
                health._CACHE = {'at': 0, 'value': None}
                with mock.patch.object(health.tindex, 'status', return_value=status):
                    row = next(x for x in health.checks(100) if x['id'] == 'index')
                self.assertIs(row['ok'], ok, state)
                self.assertEqual(row['state'], state)
                self.assertIs(row['neutral'], neutral, state)
                self.assertIsNone(row['fix'])
                self.assertEqual(row['progress'], {k: status[k] for k in ('docs', 'total', 'pending', 'built_pct', 'swept_at')})
                if state == 'ready':
                    self.assertNotIn('direct scan', row['detail'])
                    self.assertIn('1,250 of 1,250 documents covered (indexed or scanned directly)', row['detail'])
                elif state == 'stale':
                    self.assertIn('3 new or changed documents', row['detail'])
                else:
                    self.assertIn('600 of 1,250 documents covered (indexed or scanned directly)', row['detail'])
                    self.assertIn('48%', row['detail'])

    def test_index_taken_by_another_version_is_explained(self):
        status = {'state': 'unavailable', 'reason': 'IndexTaken'}
        with mock.patch.object(health, '_hook', return_value=True), \
             mock.patch.object(health.tindex, 'status', return_value=status):
            row = next(x for x in health.checks(100) if x['id'] == 'index')
        self.assertEqual((False, 'unavailable', None), (row['ok'], row['state'], row['progress']))
        self.assertIn('another version', row['detail'])
        self.assertIn('retried within a minute', row['detail'])
        self.assertNotIn('running', row['detail'])       # that copy may be gone already

    def test_usage_row_progress_and_absent_module(self):
        def usage(status):
            return types.SimpleNamespace(status=lambda: dict(status))
        cases = [
            (usage({'state': 'building', 'docs': 175, 'built_pct': 14, 'swept_at': 50.0, 'reason': ''}),
             None, 'building', True, '14%'),
            (usage({'state': 'ready', 'docs': 1250, 'built_pct': 100, 'swept_at': 60.0, 'reason': ''}),
             True, 'ready', False, '1,250 documents'),
            # After a first complete build an incomplete sweep is catching up: ok, so the banner stays hidden.
            (usage({'state': 'stale', 'docs': 1250, 'built_pct': 99, 'swept_at': 70.0, 'reason': ''}),
             True, 'stale', True, 'Catching up'),
            (usage({'state': 'ready', 'docs': 1, 'built_pct': 100, 'swept_at': 80.0, 'reason': ''}),
             True, 'ready', False, '(1 document)'),
            (usage({'state': 'busy', 'reason': 'busy'}), None, 'updating', True, 'Updating'),
            (usage({'state': 'unavailable', 'reason': health.tindex.NO_FILE_LOCK}), False, 'unavailable', False, 'no file locking'),
            (usage({'state': 'unavailable', 'reason': 'OperationalError'}), False, 'unavailable', False, 'OperationalError'),
            (None, None, 'idle', False, 'Not checked yet'),
        ]
        with mock.patch.object(health, '_hook', return_value=True), \
             mock.patch.object(health.tindex, 'status', return_value={'state': 'ready'}):
            for module, ok, state, neutral, text in cases:
                health._CACHE = {'at': 0, 'value': None}
                with mock.patch.dict('sys.modules', {'bob.usage_acc': module}):
                    row = next(x for x in health.checks(100) if x['id'] == 'usage')
                self.assertEqual(row['title'], 'Usage cache')
                self.assertIs(row['ok'], ok, state)
                self.assertEqual(row['state'], state)
                self.assertIs(row['neutral'], neutral, state)
                self.assertIn(text, row['detail'])
                self.assertIsNone(row['fix'])
                self.assertNotIn('1 documents', row['detail'])
                if state in ('building', 'ready', 'stale'):
                    self.assertEqual(row['progress']['swept_at'], module.status()['swept_at'])
                    self.assertIsNone(row['progress']['total'])
                else:
                    self.assertIsNone(row['progress'])

    def test_index_unavailable_has_no_fake_fix(self):
        with mock.patch.object(health, '_hook', return_value=True), \
             mock.patch.object(health.tindex, 'status', return_value={'state': 'unavailable', 'reason': health.tindex.NO_FILE_LOCK}):
            row = next(x for x in health.checks(100) if x['id'] == 'index')
            self.assertFalse(row['ok'])
            self.assertIsNone(row['fix'])
            self.assertIn('no file locking', row['detail'])
            self.assertIn('direct scan', row['detail'])

    def test_retention_unknown_and_risk_precedence(self):
        with mock.patch.object(health, '_hook', return_value=True), \
             mock.patch.object(health.tindex, 'status', return_value={'state': 'ready'}):
            health.note_retention({'at_risk': 0, 'unknown': 2})
            row = next(x for x in health.checks(100) if x['id'] == 'retention')
            self.assertIsNone(row['ok'])
            self.assertIn('2 sessions have unknown retention', row['detail'])
            health.note_retention({'at_risk': 3, 'unknown': 2})
            row = next(x for x in health.checks(101) if x['id'] == 'retention')
            self.assertIs(row['ok'], False)
            self.assertIn('3 sessions at risk', row['detail'])

    def test_retention_counts_a_symlinked_project_slug_once(self):
        with tempfile.TemporaryDirectory() as root:
            real = os.path.join(root, '-Users-x-bobthebuilder')
            os.makedirs(real)
            path = os.path.join(real, 'session.jsonl')
            with open(path, 'w') as fh:
                fh.write('{}\n')
            old = time.time() - 100 * 86400
            os.utime(path, (old, old))
            # The old slug sorts first but is only a symlink to the real dir.
            os.symlink(os.path.basename(real),
                       os.path.join(root, '-Users-x-ai-tracker'))
            settings = {'days': 30, 'desktop_days': 0,
                        'days_source': 'default'}
            with mock.patch.object(retention.config, 'PROJECTS', root), \
                 mock.patch.object(retention, 'resolve_settings',
                                   return_value=settings), \
                 mock.patch.object(retention, '_identity',
                                   return_value=('cli', '/x/proj')):
                out = retention.claude_retention()
            self.assertEqual(out['at_risk'], 1)

    def test_healthy_and_unknown_are_not_failures(self):
        health.note_service({'supported': True, 'installed': True, 'error': ''})
        health.note_retention({'at_risk': 0, 'summary': 'safe', 'unknown': 0})
        agent = types.SimpleNamespace(_AGENT_VERSIONS={'claude': {'version': '1'}, 'auggie': {'version': '1'}})
        model = types.SimpleNamespace(_SCAN={'at': 1}, _cached=lambda: [{'kind': 'mix'}])
        usage = types.SimpleNamespace(status=lambda: {'state': 'ready', 'docs': 5, 'built_pct': 100})
        with mock.patch.dict('sys.modules', {'bob.agent_cli': agent, 'bob.models': model,
                                             'bob.usage_acc': usage}), \
             mock.patch.object(health, '_hook', return_value=True), \
             mock.patch.object(health.gateway, 'claude_auth_cached', return_value={'logged_in': True}), \
             mock.patch.object(health.accounts, 'openrouter_peek', return_value={'key_set': True}), \
             mock.patch.object(health.tindex, 'status', return_value={'state': 'ready'}):
            self.assertTrue(all(x['ok'] for x in health.checks(100)))


class HealthRoute(_ServerCase):
    def test_local_only(self):
        with mock.patch.object(health, 'checks', return_value=[]):
            self.assertEqual(_get(self.port, '/api/health')[0], 200)
            self.assertEqual(_get(self.port, '/api/health', headers={'X-Forwarded-For': '1.2.3.4'})[0], 403)

    def test_agent_route_caches_missing_auggie(self):
        health._AGENT_AVAILABLE = {}
        health._CACHE = {'at': 0, 'value': None}
        status = {'agents': [{'id': 'auggie', 'path': ''}]}
        with mock.patch.object(server, 'agent_status', return_value=status), \
             mock.patch.object(health, '_hook', return_value=True), \
             mock.patch.object(health.tindex, 'status', return_value={'state': 'ready'}):
            self.assertEqual(_get(self.port, '/api/agents')[0], 200)
            code, body, _ = _get(self.port, '/api/health')
            self.assertEqual(code, 200)
            row = next(x for x in json.loads(body) if x['id'] == 'auggie-version')
            self.assertTrue(row['optional'])
            self.assertTrue(row['ok'])

    def test_optional_health_module_leaves_retention_available(self):
        with mock.patch.object(server, '_health_module', return_value=None), \
             mock.patch.object(server, 'claude_retention', return_value={'at_risk': 0}):
            self.assertEqual(_get(self.port, '/api/retention')[0], 200)
            self.assertEqual(_get(self.port, '/api/health')[0], 404)


class HealthBanner(unittest.TestCase):
    def test_both_views_hide_success_and_open_fix(self):
        path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'bob', 'web', 'ext_health.js')
        script = r"""
class E {
  constructor() { this.children=[]; this.className=''; this.events={}; this.hidden=false; this.nextElementSibling=null; this.parentNode=null; this.classList={contains:x=>this.className.split(' ').includes(x)}; }
  setAttribute() {}
  appendChild(e) { this.children.push(e); return e; }
  set innerHTML(value) { if (value === '') this.children=[]; }
  addEventListener(k,f) { this.events[k]=f; }
  insertBefore(e, n) { this.children.push(e); e.parentNode=this; this.header.nextElementSibling=e; }
}
const a=new E(),b=new E(),pa=new E(),pb=new E(); pa.header=a; pb.header=b; a.parentNode=pa; b.parentNode=pb;
global.window={UI:{nav:{open:(target,args)=>{global.opened=[target,args.section]}}}};
global.document={readyState:'complete',querySelector:s=>s==='main > .hd'?a:b,createElement:()=>new E()};
let ticker; global.setInterval=f=>{ticker=f}; global.fetch=()=>Promise.resolve({ok:true,json:()=>Promise.resolve([])});
require(process.argv[1]);
setImmediate(()=>{
  if(!a.nextElementSibling.hidden || !b.nextElementSibling.hidden) throw Error('healthy banner visible');
  global.fetch=()=>Promise.resolve({ok:true,json:()=>Promise.resolve([{id:'x',ok:false,title:'Trouble',detail:'Repair it',fix:{kind:'dialog',target:'Server'}}])});
  // Recreate by loading the module a second time with a failing response.
  delete require.cache[require.resolve(process.argv[1])]; require(process.argv[1]);
  setImmediate(()=>{
    for(const h of [a,b]) { const root=h.nextElementSibling; if(root.hidden) throw Error('failure hidden'); if(root.children[1].children[0].textContent !== 'Trouble: Repair it') throw Error('failure text missing'); root.children[1].children[1].events.click(); }
    if(JSON.stringify(global.opened)!=='["config","Server"]') throw Error('wrong fix');
    global.fetch=()=>Promise.resolve({ok:false,status:404}); ticker();
    setImmediate(()=>{
      if(!a.nextElementSibling.hidden || !b.nextElementSibling.hidden) throw Error('404 must hide banner');
      global.fetch=()=>Promise.resolve({ok:true,json:()=>Promise.resolve([{id:'x',ok:null,title:'Search index',detail:'Not checked yet. Search uses a direct scan.',fix:null}])}); ticker();
      setImmediate(()=>{
        if(a.nextElementSibling.hidden || b.nextElementSibling.hidden) throw Error('unknown must be shown');
        if(!a.nextElementSibling.children[1].children[0].textContent.includes('Not checked yet')) throw Error('unknown text missing');
        if(a.nextElementSibling.children[1].children.length !== 1) throw Error('index has a fake fix');
        global.fetch=()=>Promise.resolve({ok:true,json:()=>Promise.resolve([{id:'x',ok:true,optional:true,title:'Auggie',detail:'Not set up (optional).',fix:null}])}); ticker();
        setImmediate(()=>{
          for(const h of [a,b]) { const root=h.nextElementSibling; if(root.hidden || root.children[1].className !== 'setup-health-neutral') throw Error('optional state is not neutral'); if(!root.children[1].children[0].textContent.includes('Not set up (optional)')) throw Error('optional text missing'); }
          global.fetch=()=>Promise.resolve({ok:true,json:()=>Promise.resolve([{id:'index',ok:null,neutral:true,state:'building',title:'Search index',detail:'Building.',fix:null,progress:{docs:1,total:2,pending:1,built_pct:50,swept_at:Date.now()/1000-120}}])}); ticker();
          setImmediate(()=>{
            for(const h of [a,b]) { const root=h.nextElementSibling; if(root.hidden || root.children[1].className !== 'setup-health-neutral') throw Error('building state is not neutral'); if(!root.children[1].children[0].textContent.includes('last sweep 2 min ago')) throw Error('last sweep missing: '+root.children[1].children[0].textContent); }
            a.nextElementSibling.children[2].events.click();
            if(!a.nextElementSibling.hidden || !b.nextElementSibling.hidden) throw Error('dismiss failed');
          });
        });
      });
    });
  });
});
"""
        result = subprocess.run(['node', '-e', script, path], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_commands_toggle_shows_command_and_buttons(self):
        path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'bob', 'web', 'ext_health.js')
        script = r"""
class E {
  constructor() { this.children=[]; this.className=''; this.events={}; this.hidden=false; this.nextElementSibling=null; this.parentNode=null; this.textContent=''; this.classList={contains:x=>this.className.split(' ').includes(x)}; }
  setAttribute() {}
  appendChild(e) { this.children.push(e); return e; }
  set innerHTML(value) { if (value === '') this.children=[]; }
  addEventListener(k,f) { this.events[k]=f; }
  insertBefore(e, n) { this.children.push(e); e.parentNode=this; this.header.nextElementSibling=e; }
}
const a=new E(),b=new E(),pa=new E(); pa.header=a; a.parentNode=pa;
global.opened=null;
global.window={UI:{nav:{open:(target,args)=>{global.opened=[target,args.section]}}}};
global.document={readyState:'complete',querySelector:s=>s==='main > .hd'?a:b,createElement:()=>new E()};
global.setInterval=()=>{};
const row={id:'rename',ok:false,optional:false,title:'Rename leftovers',
  detail:'Cleaned 3 old-name items; 1 need your action.',
  fix:{kind:'commands',items:[{title:'Old skill link',command:'rm x && ln -s y z'},
                              {title:'Service',dialog:'Server'}]}};
global.fetch=()=>Promise.resolve({ok:true,json:()=>Promise.resolve([row])});
require(process.argv[1]);
setImmediate(()=>{
  const root=a.nextElementSibling;
  if(!root || root.hidden) throw Error('rename row hidden');
  const line=root.children[1];
  if(line.children[0].textContent !== 'Rename leftovers: Cleaned 3 old-name items; 1 need your action.') throw Error('row text missing: '+line.children[0].textContent);
  if(line.children[1].textContent !== 'Show') throw Error('Show button missing');
  const box=line.children[2];
  if(box.hidden !== true) throw Error('commands box starts visible');
  line.children[1].events.click();
  if(box.hidden !== false) throw Error('Show did not open the commands');
  const cmd=box.children[0];
  if(cmd.children[1].textContent !== 'rm x && ln -s y z') throw Error('command missing: '+cmd.children[1].textContent);
  if(cmd.children[2].textContent !== 'Copy') throw Error('Copy button missing');
  const svc=box.children[1];
  if(svc.children[1].textContent !== 'Fix') throw Error('dialog Fix button missing');
  svc.children[1].events.click();
  if(JSON.stringify(global.opened)!=='["config","Server"]') throw Error('wrong dialog target: '+JSON.stringify(global.opened));
});
"""
        result = subprocess.run(['node', '-e', script, path], capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
