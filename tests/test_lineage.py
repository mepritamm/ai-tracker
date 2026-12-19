import json
import os
import tempfile
import unittest
from unittest.mock import patch

from aitracker import config, registry


class LineageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = self.tmp.name
        self.projects = os.path.join(root, 'projects')
        self.jobs = os.path.join(root, 'jobs')
        self.forks = os.path.join(root, 'forks.json')
        self.titles = os.path.join(root, 'titles.json')
        os.makedirs(os.path.join(self.projects, 'project'))
        os.makedirs(self.jobs)
        for name, value in [('PROJECTS', self.projects), ('JOBS_DIR', self.jobs), ('FORKS_FILE', self.forks), ('TITLES_FILE', self.titles)]:
            p = patch.object(config, name, value)
            p.start(); self.addCleanup(p.stop)

    def transcript(self, sid, target=None):
        with open(os.path.join(self.projects, 'project', sid + '.jsonl'), 'w') as f:
            f.write(json.dumps({'type': 'user', 'message': {'role': 'user', 'content': 'title ' + sid}}, separators=(',', ':')) + '\n')
            if target:
                f.write(json.dumps({'type': 'continued-in', 'continuedInSessionId': target}, separators=(',', ':')) + '\n')

    def forkmap(self, mapping):
        with open(self.forks, 'w') as f: json.dump({a: {'child': b} for a, b in mapping.items()}, f)

    def test_three_generations_and_continuation_from_middle(self):
        for sid in ('a', 'b', 'c', 'd'): self.transcript(sid, 'd' if sid == 'c' else None)
        self.forkmap({'a': 'b', 'b': 'c'})
        result = registry.lineage('b')
        self.assertEqual({x['id'] for x in result['nodes']}, {'a', 'b', 'c', 'd'})
        self.assertEqual({(x['from'], x['to'], x['kind']) for x in result['edges']}, {('a', 'b', 'fork'), ('b', 'c', 'fork'), ('c', 'd', 'continued')})
        self.assertEqual(next(n['rel'] for n in result['nodes'] if n['id'] == 'b'), 'current')

    def test_cycle_terminates(self):
        for sid in ('a', 'b', 'c'): self.transcript(sid)
        self.forkmap({'a': 'b', 'b': 'c', 'c': 'a'})
        r = registry.lineage('a')
        self.assertEqual(len(r['nodes']), 3)
        self.assertEqual(len(r['edges']), 3)

    def test_moved_from_job_bidirectional(self):
        old = '11111111-1111-1111-1111-111111111111'
        new = '22222222-2222-2222-2222-222222222222'
        self.transcript(old); self.transcript(new)
        os.makedirs(os.path.join(self.jobs, 'abcdef12'))
        with open(os.path.join(self.jobs, 'abcdef12', 'state.json'), 'w') as f:
            json.dump({'sessionId': new, 'movedFromSessionId': old}, f)
        self.assertIn({'from': old, 'to': new, 'kind': 'continued'}, registry.lineage(new)['edges'])
        self.assertIn(new, {n['id'] for n in registry.lineage(old)['nodes']})

    def test_non_claude_single_node(self):
        path = os.path.join(self.tmp.name, 'auggie')
        os.makedirs(path)
        with open(os.path.join(path, 'abc.json'), 'w') as f:
            json.dump({'sessionId': 'abc', 'customTitle': 'Auggie', 'chatHistory': []}, f)
        with patch.object(config, 'AUGGIE_SESSIONS', path):
            r = registry.lineage('auggie:abc')
        self.assertEqual(len(r['nodes']), 1)
        self.assertEqual(r['nodes'][0]['title'], 'Auggie')
        self.assertEqual(r['edges'], [])

    def test_unknown_and_invalid_rejected(self):
        self.assertIsNone(registry.lineage('../secret'))
        self.assertIsNone(registry.lineage('missing'))

    def test_malformed_neighbor_metadata_does_not_break_graph(self):
        self.transcript('a')
        with open(os.path.join(self.projects, 'project', 'b.jsonl'), 'w') as f:
            f.write('[]\n')
        self.forkmap({'a': 'b'})
        graph = registry.lineage('a')
        self.assertEqual({n['id'] for n in graph['nodes']}, {'a', 'b'})
        self.assertEqual(next(n['title'] for n in graph['nodes'] if n['id'] == 'b'), 'b')

    def test_continuation_memo_and_invalidation(self):
        self.transcript('a', 'b'); self.transcript('b')
        with patch.object(registry, '_continued_in', wraps=registry._continued_in) as read:
            registry.lineage('a'); first = read.call_count
            registry.lineage('a'); self.assertEqual(read.call_count, first)
            self.transcript('a', 'c'); registry.lineage('a')
            self.assertEqual(read.call_count, first + 1)

    def test_scan_cap_reports_truncation(self):
        for sid in ('a', 'b', 'c'): self.transcript(sid)
        with patch.object(registry, '_LINEAGE_SCAN_LIMIT', 1):
            self.assertTrue(registry.lineage('a')['truncated'])

    def test_hidden_neighbor_never_leaks(self):
        self.transcript('a'); self.transcript('b'); self.forkmap({'a': 'b'})
        with patch.object(registry, 'load_hidden', return_value=['b']):
            result = registry.lineage('a')
            self.assertEqual([n['id'] for n in result['nodes']], ['a'])
            self.assertEqual(result['edges'], [])
            self.assertIsNone(registry.lineage('b'))

    def test_depth_limit(self):
        for i in range(23): self.transcript('s' + str(i))
        self.forkmap({'s' + str(i): 's' + str(i + 1) for i in range(22)})
        r = registry.lineage('s0')
        self.assertEqual(len(r['nodes']), 21)
        self.assertTrue(r['truncated'])

    def test_read_does_not_resolve_pending_fork(self):
        self.transcript('a')
        with open(self.forks, 'w') as f: json.dump({'a': {'child': ''}}, f)
        with open(self.forks, 'rb') as f: before = f.read()
        registry.lineage('a')
        with open(self.forks, 'rb') as f: self.assertEqual(f.read(), before)


class LineageRouteTests(unittest.TestCase):
    def test_route_returns_real_fork_graph(self):
        from tests.test_tunnel_readonly import _RO
        fixture = _RO('runTest')
        fixture.setUp()
        try:
            fixture.ro()
            with tempfile.TemporaryDirectory() as root:
                projects = os.path.join(root, 'projects')
                os.makedirs(os.path.join(projects, 'p'))
                for sid in ('a', 'b'):
                    with open(os.path.join(projects, 'p', sid + '.jsonl'), 'w') as f:
                        f.write('{"type":"user","message":{"role":"user","content":"hi"}}\n')
                forks = os.path.join(root, 'forks.json')
                with open(forks, 'w') as f: json.dump({'a': {'child':'b'}}, f)
                with patch.object(config, 'PROJECTS', projects), patch.object(config, 'FORKS_FILE', forks), patch.object(config, 'JOBS_DIR', os.path.join(root, 'none')):
                    status, body, _ = fixture.get('/api/lineage?id=b')
                self.assertEqual(status, 200)
                graph = json.loads(body)
                self.assertEqual({n['id'] for n in graph['nodes']}, {'a','b'})
                self.assertEqual(graph['edges'], [{'from':'a','to':'b','kind':'fork'}])
                with patch.object(config, 'PROJECTS', projects), patch.object(config, 'FORKS_FILE', forks), patch.object(config, 'JOBS_DIR', os.path.join(root, 'none')), patch.object(registry, 'load_hidden', return_value={'a': 1}):
                    status, body, _ = fixture.get('/api/lineage?id=b')
                self.assertEqual(status, 200)
                self.assertEqual([n['id'] for n in json.loads(body)['nodes']], ['b'])
        finally:
            fixture.doCleanups()

    def test_authenticated_readonly_and_missing(self):
        import json
        from tests.test_tunnel_readonly import _RO
        from aitracker import server
        fixture = _RO('runTest')
        fixture.setUp()
        try:
            fixture.ro()
            with patch.object(server, 'lineage', side_effect=lambda sid: {'nodes': [{'id': sid}], 'edges': []} if sid == 'abc' else None):
                status, body, _ = fixture.get('/api/lineage?id=abc')
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)['nodes'][0]['id'], 'abc')
                self.assertEqual(fixture.get('/api/lineage?id=missing')[0], 404)
                from tests.test_tunnel import _get
                self.assertEqual(_get(fixture.port, '/api/lineage?id=abc')[0], 401)
        finally:
            fixture.doCleanups()


class LineageUITests(unittest.TestCase):
    def test_terminal_opens_full_graph(self):
        import shutil
        import subprocess
        if not shutil.which('node'): self.skipTest('node unavailable')
        path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'aitracker', 'web', 'ext_cr_term.js')
        script = r'''
const source = require('fs').readFileSync(process.argv[1], 'utf8');
const fn = source.match(/  function _openLineageDialog\(\) \{[\s\S]*?\n  \}/)[0];
if (!source.includes('data-action="lineage">Lineage</button>')) throw Error('missing toolbar entry');
let url = '', payload, opened = '';
const st = {sessionId:'id one'};
const ctx = {dialog:(name,p) => {payload = p;}, go:(page,id)=>opened=page+':'+id};
function showToast(t){throw Error(t)}
const fetch = u => {url=u; return Promise.resolve({ok:true,json:()=>Promise.resolve({nodes:[{id:'id one'},{id:'next'}],edges:[]})});};
eval(fn); _openLineageDialog();
setTimeout(()=>{payload.onOpen('next'); console.log(JSON.stringify({url,count:payload.lineage.nodes.length,opened}));},0);
'''
        result = subprocess.run(['node', '-e', script, path], text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {'url':'/api/lineage?id=id%20one', 'count':2, 'opened':'detail:next'})

    def test_dialog_tree_current_and_navigation(self):
        import shutil
        import subprocess
        from tests.test_cr_dialogs_config_exec import _HARNESS
        if not shutil.which('node'): self.skipTest('node unavailable')
        path = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'aitracker', 'web', 'ext_cr_dialogs.js')
        head = _HARNESS.split('// server state')[0]
        script = head + r'''
El.prototype.remove = function(){ if(this.parentNode) this.parentNode.removeChild(this); };
const SRC = require('fs').readFileSync(process.argv[1], 'utf8');
(0,eval)(SRC);
const root = new El('div');
window.CR.dialogs.mount(root, {icon: () => ''});
let opened = '';
window.CR.dialogs.open('fork-lineage', {sid:'b', lineage:{nodes:[{id:'a',title:'First'},{id:'b',title:'Second'},{id:'c',title:'Third'}], edges:[{from:'a',to:'b',kind:'fork'},{from:'b',to:'c',kind:'continued'},{from:'c',to:'a',kind:'fork'}]}, onOpen:id=>opened=id});
const rows = root.querySelectorAll('.cr-lineage-row');
const target = rows.flatMap(r=>r.querySelectorAll('button')).find(x=>x.textContent==='Third');
if (!target) throw Error('missing third');
target.fire('click');
console.log(JSON.stringify({rows:rows.length, current:rows.some(r=>r.className.includes('is-current') && r.textContent.includes('Second (current)')), opened}));
'''
        out = subprocess.run(['node', '-e', script, path], text=True, capture_output=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), {'rows': 4, 'current': True, 'opened': 'c'})


if __name__ == '__main__': unittest.main()
