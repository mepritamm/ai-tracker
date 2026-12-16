"""Conditional polling preserves the no-store contract and live response headers."""
import http.client
import json
import os
import shutil
import subprocess
import threading
import unittest
from unittest import mock

from aitracker import server


class TestConditionalJSON(unittest.TestCase):
    def setUp(self):
        self.server = server.Server(('127.0.0.1', 0), server.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, path, tag=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.server.server_address[1], timeout=5)
        conn.request('GET', path, headers={'If-None-Match': tag} if tag else {})
        response = conn.getresponse()
        body = response.read()
        headers = dict(response.getheaders())
        conn.close()
        return response.status, headers, body

    def test_list_reuses_tag_and_keeps_fresh_response_headers(self):
        with mock.patch.object(server, 'all_sessions', return_value=[{'id': 'one'}]):
            status, headers, body = self.request('/api/list')
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), [{'id': 'one'}])
            self.assertTrue(headers['ETag'].startswith('W/"'))
            status, next_headers, body = self.request('/api/list', headers['ETag'])
            self.assertEqual(status, 304)
            self.assertEqual(body, b'')
            self.assertEqual(next_headers['ETag'], headers['ETag'])
            self.assertEqual(next_headers['Cache-Control'], 'no-store')
            self.assertIn('X-Server-Now', next_headers)
            self.assertIn('X-Server-Started', next_headers)

    def test_detail_clock_does_not_change_tag_but_content_does(self):
        data = {'id': 'one', 'now': 1, 'notes': []}
        with mock.patch.object(server, 'parse_any', side_effect=lambda _: dict(data)):
            _, headers, _ = self.request('/api/session?id=one')
            data['now'] = 2
            status, next_headers, body = self.request('/api/session?id=one', headers['ETag'])
            self.assertEqual(status, 304)
            self.assertEqual(body, b'')
            self.assertIn('X-Server-Now', next_headers)
            data['notes'] = [{'text': 'changed'}]
            status, next_headers, body = self.request('/api/session?id=one', headers['ETag'])
            self.assertEqual(status, 200)
            self.assertNotEqual(next_headers['ETag'], headers['ETag'])
            self.assertEqual(json.loads(body)['notes'][0]['text'], 'changed')

        with mock.patch.object(server, 'parse_any', return_value=None):
            status, headers, _ = self.request('/api/session?id=missing')
            self.assertEqual(status, 404)
            self.assertNotIn('ETag', headers)


@unittest.skipUnless(shutil.which('node'), 'node not available')
class TestCachedJSON(unittest.TestCase):
    def test_304_reuses_body_and_updates_clock(self):
        path = os.path.join(os.path.dirname(__file__), '..', 'aitracker', 'web', 'app.js')
        with open(path) as f:
            source = f.read()
        helper = source[source.index('const _jsonCache='):source.index('window.cachedJSON=cachedJSON;')]
        script = helper + r'''
let requests=[];
global.fetch=async (url, options)=>{
 requests.push(options.headers.get('If-None-Match'));
 if(requests.length===1)return {status:200,ok:true,headers:new Headers({'ETag':'W/"x"'}),json:async()=>({now:1, title:'original'})};
 if(requests.length===2)return {status:304,ok:false,headers:new Headers({'X-Server-Now':'3'})};
 return {status:500,ok:false,headers:new Headers(),json:async()=>{throw Error('bad JSON')}};
};
(async()=>{
 const a=await (await cachedJSON('/api/session?id=1')).json();a.title='mutated';
 const r=await cachedJSON('/api/session?id=1'), b=await r.json();
 if(requests[1]!=='W/"x"'||r.status!==200||!r.ok||b.now!==3||b.title!=='original')process.exit(1);
 const err=await cachedJSON('/api/session?id=1');
 if(err.status!==500||err.ok||await err.json().then(()=>true,()=>false))process.exit(1);
})().catch(()=>process.exit(1));
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
