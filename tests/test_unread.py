"""Unread state is shared between providers and dashboard clients."""
import json
import os
import tempfile
import http.client
import threading
import subprocess
from pathlib import Path
import unittest
from unittest import mock

from aitracker import config, registry, store
from aitracker.providers import claude, auggie


class UnreadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, 'seen.json')
        self.p = mock.patch.object(config, 'SEEN_FILE', self.path)
        self.p.start()
        self.addCleanup(self.p.stop)

    def test_read_and_manual_state(self):
        store.mark_seen('a', 100)
        self.assertEqual(store.load_seen()['a'], {'at': 100, 'manual': False})
        store.mark_unread('a')
        self.assertTrue(store.load_seen()['a']['manual'])
        store.mark_seen('a', 120)
        self.assertEqual(store.load_seen()['a'], {'at': 120, 'manual': False})

    def test_bounded_and_concurrent_updates(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda i: store.mark_seen(str(i), i + 1), range(40)))
        self.assertEqual(len(store.load_seen()), 41)  # 40 session marks plus the first-use baseline
        store._save_json(self.path, {str(i): {'at': i, 'manual': False} for i in range(2000)})
        store.mark_seen('new', 3000)
        self.assertEqual(len(store.load_seen()), 2001)  # baseline is not evicted
        self.assertNotIn('0', store.load_seen())

    def test_first_list_seeds_existing_sessions(self):
        class P:
            prefix = ''
            def available(self): return True
            def list(self): return [{'id': 'a', 'turn_end': 100}, {'id': 'auggie:b', 'turn_end': 100}]
        with mock.patch.object(registry, 'PROVIDERS', [P()]), mock.patch.object(registry, '_models', return_value=None), mock.patch('time.time', return_value=200):
            rows = registry.all_sessions()
            self.assertEqual([r['unread'] for r in rows], [False, False])
            self.assertIn('since', store.load_seen())

    def test_seed_preserved_on_eviction_and_new_turn_unread(self):
        store._save_json(self.path, {'since': 100, **{str(i): {'at': i + 1, 'manual':False} for i in range(2000)}})
        store.mark_seen('new', 3000)
        self.assertEqual(store.load_seen()['since'], 100)
        class P:
            prefix = ''
            def available(self): return True
            def list(self): return [{'id':'old', 'turn_end':99}, {'id':'later', 'turn_end':101}]
        with mock.patch.object(registry, 'PROVIDERS', [P()]), mock.patch.object(registry, '_models', return_value=None):
            rows = {r['id']:r for r in registry.all_sessions()}
        self.assertFalse(rows['old']['unread']); self.assertTrue(rows['later']['unread'])

    def test_seen_mark_ignores_mtime_fallback(self):
        store.mark_seen('a', 100)
        class P:
            prefix = ''
            def available(self): return True
            def list(self): return [{'id':'a', 'turn_end':200, 'turn_end_is_mtime':True}]
        with mock.patch.object(registry, 'PROVIDERS', [P()]), mock.patch.object(registry, '_models', return_value=None):
            self.assertFalse(registry.all_sessions()[0]['unread'])

    def test_claude_turn_end_uses_last_completion(self):
        path = os.path.join(self.tmp.name, 'session.jsonl')
        rows = [{'type': 'system', 'subtype': 'turn_duration', 'timestamp': t} for t in
                ('2026-01-01T00:00:01Z', '2026-01-01T00:00:05Z')]
        with open(path, 'w') as f:
            for r in rows:
                f.write(json.dumps(r) + '\n')
        self.assertEqual(claude._tail_scan_raw(path)['turn_end'], 1767225605)

    def test_auggie_last_exchange_must_be_complete(self):
        self.assertEqual(auggie._auggie_turn_end([{'completed': True, 'finishedAt': '2026-01-01T00:00:05Z'}]), 1767225605)
        self.assertIsNone(auggie._auggie_turn_end([{'completed': False, 'finishedAt': '2026-01-01T00:00:05Z'}]))

    def test_registry_decorates_each_provider(self):
        class P:
            prefix = ''
            def available(self): return True
            def list(self): return [{'id': 'a', 'turn_end': 150}, {'id': 'auggie:b', 'turn_end': 150}, {'id': 'ext:c', 'turn_end': None}]
        store.mark_seen('a', 149)
        store.mark_seen('auggie:b', 150)
        store.mark_unread('ext:c')
        with mock.patch.object(registry, 'PROVIDERS', [P()]), mock.patch.object(registry, '_models', return_value=None):
            rows = {r['id']: r for r in registry.all_sessions()}
        self.assertTrue(rows['a']['unread'])
        self.assertFalse(rows['auggie:b']['unread'])
        self.assertTrue(rows['ext:c']['unread'])


class UnreadHttpTests(UnreadTests):
    def setUp(self):
        super().setUp()
        from aitracker import server
        self.auth = mock.patch.object(config, 'AUTH', '')
        self.auth.start(); self.addCleanup(self.auth.stop)
        self.srv = server.Server(('127.0.0.1', 0), server.Handler)
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.close_server)

    def close_server(self):
        self.srv.shutdown(); self.srv.server_close(); self.thread.join()

    def request(self, method, body, headers=None):
        c = http.client.HTTPConnection('127.0.0.1', self.srv.server_address[1], timeout=5)
        h = {'Content-Type': 'application/json'}; h.update(headers or {})
        c.request(method, '/api/seen', json.dumps(body), h)
        result = c.getresponse(); status = result.status; result.read(); c.close()
        return status

    def test_route_validation_and_cross_origin(self):
        self.assertEqual(self.request('POST', {'session': 'a', 'read': True}), 200)
        self.assertFalse(store.load_seen()['a']['manual'])
        self.assertEqual(self.request('POST', {'session': 'a', 'read': False}), 200)
        self.assertTrue(store.load_seen()['a']['manual'])
        self.assertEqual(self.request('POST', {'session': 'a', 'read': 'yes'}), 400)
        self.assertEqual(self.request('POST', {'session': 'a', 'read': True}, {'Origin': 'https://evil.invalid'}), 403)
        self.assertTrue(store.load_seen()['a']['manual'])
        from aitracker import server
        with mock.patch.object(server.Handler, '_readonly', return_value=True):
            self.assertEqual(self.request('POST', {'session': 'a', 'read': True}), 403)
        self.assertTrue(store.load_seen()['a']['manual'])

    def test_get_does_not_write(self):
        self.assertEqual(self.request('GET', {}), 404)
        self.assertFalse(os.path.exists(self.path))


class UnreadPageTests(unittest.TestCase):
    def test_visibility_delay_and_switch(self):
        source = (Path(__file__).parents[1] / 'aitracker/web/shared.js').read_text()
        start = source.index('let seenTimer=null, seenTarget=null;')
        end = source.index('function renderImageGallery', start)
        js = """
const assert = require('assert');
let queue=[], posts=[];
let document={visibilityState:'visible', addEventListener:(name,fn)=>{globalThis.visibility=fn}};
let window={},trackerReadOnly=false,loadSide=()=>{}, setTimeout=(fn,ms)=>{assert.strictEqual(ms,2000);queue.push(fn);return queue.length-1},clearTimeout=(id)=>{queue[id]=null};
let fetch=(url,options)=>{posts.push(JSON.parse(options.body));return Promise.resolve({ok:true})};
""" + source[start:end] + """
let selected='a'; scheduleSeen('a',()=>selected==='a');
assert.strictEqual(posts.length,0); selected='b'; queue[0](); assert.strictEqual(posts.length,0);
scheduleSeen('b',()=>selected==='b'); document.visibilityState='hidden'; queue[1](); assert.strictEqual(posts.length,0);
document.visibilityState='visible'; visibility(); queue[2](); assert.deepStrictEqual(posts[0],{session:'b',read:true});
"""
        result = subprocess.run(['node', '-e', js], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_terminal_attachment_starts_visible_timer(self):
        source = (Path(__file__).parents[1] / 'aitracker/web/ext_vt.js').read_text()
        start = source.index('  ContextBar.prototype._setAttached = function (attached) {')
        end = source.index('\n  };', start) + len('\n  };')
        js = """let window={scheduleSeen:(sid,fn)=>{globalThis.target=sid;globalThis.eligible=fn}};let owner='abc';function ttySession(){return owner};function ContextBar(){};""" + source[start:end] + """
let bar={sid:'abc',ttyId:'tty',attached:false,_destroyed:false,el:{isConnected:true,getClientRects:()=>[1]},_syncBarVisibility:()=>{}};
ContextBar.prototype._setAttached.call(bar,true);if(target!=='abc'||!eligible())process.exit(1);owner='other';if(eligible())process.exit(2);bar.attached=false;owner='abc';if(eligible())process.exit(3);
"""
        result = subprocess.run(['node', '-e', js], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_both_renderers_use_shared_unread(self):
        root = Path(__file__).parents[1] / 'aitracker/web'
        self.assertIn('s.unread', (root / 'app.js').read_text())
        self.assertIn('s.unread', (root / 'ext_cr_board.js').read_text())
        self.assertIn('Mark unread', (root / 'ext_cr_board.js').read_text())


if __name__ == '__main__':
    unittest.main()
