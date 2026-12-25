import base64
import http.client
import json
import os
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import urlencode

from aitracker import config, registry, server, util
from aitracker.providers import claude, auggie

PNG = b'\x89PNG\r\n\x1a\nimage'
ENC = base64.b64encode(PNG).decode()

def block(media='image/png'):
    return {'type': 'image', 'source': {'type': 'base64', 'media_type': media, 'data': ENC}}

class ImageGalleryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.projects = os.path.join(self.tmp.name, 'projects'); os.makedirs(os.path.join(self.projects, 'p'))
        self.aug = os.path.join(self.tmp.name, 'sessions'); os.makedirs(self.aug)
        for name, value in [('PROJECTS', self.projects), ('AUGGIE_SESSIONS', self.aug), ('AUGMENT_DIR', self.tmp.name), ('AUTH', '')]:
            obj = patch.object(config, name, value); obj.start(); self.addCleanup(obj.stop)
        self.path = os.path.join(self.projects, 'p', 'abc.jsonl')
        row = {'type': 'user', 'sessionId': 'abc', 'timestamp': '2026-01-01T00:00:00Z',
               'message': {'role': 'user', 'content': [block(), {'type': 'tool_result', 'content': [block()]}, {'type':'text','text':'hi'}]}}
        with open(self.path, 'w') as fh: fh.write(json.dumps(row) + '\n')
        self.auggie_path = os.path.join(self.aug, 'xyz.json')
        with open(self.auggie_path, 'w') as fh:
            json.dump({'sessionId':'xyz', 'chatHistory':[{'finishedAt':'2026-01-01T00:00:00Z', 'exchange':{'request_nodes':[{'image_node':{'format':1, 'image_data':ENC}}]}}]}, fh)
        self.srv = server.Server(('127.0.0.1', 0), server.Handler)
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True); self.thread.start()
        self.addCleanup(self.srv.server_close); self.addCleanup(self.srv.shutdown)

    def get(self, sid, ref):
        c = http.client.HTTPConnection('127.0.0.1', self.srv.server_port, timeout=5)
        c.request('GET', '/api/image?' + urlencode({'id':sid, 'ref':ref}))
        r=c.getresponse(); body=r.read(); headers=dict(r.getheaders()); c.close()
        return r.status, headers, body

    def test_claude_detail_refs_and_route(self):
        detail=claude.parse_session(self.path)
        images=detail['images']; self.assertEqual([x['from'] for x in images], ['user','tool'])
        self.assertNotIn(ENC,json.dumps(images)); self.assertEqual(images[0]['bytes'],len(PNG))
        for image in images:
            status, headers, body=self.get('abc', image['ref'])
            self.assertEqual((status,body),(200,PNG)); self.assertEqual(headers['Content-Type'],'image/png')
            self.assertEqual(headers['X-Content-Type-Options'],'nosniff'); self.assertEqual(headers['Cache-Control'],'no-store')
            self.assertEqual(headers['Content-Disposition'],'inline')

    def test_auggie_detail_and_route(self):
        result=auggie.parse_auggie('xyz'); self.assertEqual(result['images'][0]['ref'],'0:0')
        self.assertEqual(result['images'][0]['media'],'image/png')
        self.assertEqual(self.get('auggie:xyz','0:0')[::2],(200,PNG))

    def test_auggie_numeric_media_formats(self):
        for code, media in [(1, 'image/png'), (2, 'image/jpeg'), (3, 'image/gif'), (4, 'image/webp')]:
            with self.subTest(code=code):
                with open(self.auggie_path, 'w') as fh:
                    json.dump({'chatHistory': [{'exchange': {'request_nodes': [{'image_node':
                        {'format': code, 'image_data': ENC}}]}}]}, fh)
                self.assertEqual(auggie.parse_auggie('xyz')['images'][0]['media'], media)
                status, headers, data = self.get('auggie:xyz', '0:0')
                self.assertEqual((status, headers['Content-Type'], data), (200, media, PNG))

    def test_ref_traversal_and_bad_offsets_refused(self):
        with open(self.path, 'r') as f: line = f.read()
        with open(self.path, 'w') as f: f.write(' ' + line)
        for sid,ref in [('abc','../secret'), ('abc','1:0'), ('abc','999999:0'), ('abc','0:2'), ('../abc','0:0'), ('auggie:../xyz','0:0'), ('auggie:xyz','0:9999')]:
            with self.subTest(sid=sid,ref=ref): self.assertEqual(self.get(sid,ref)[0],404)

    def test_unsupported_type_returns_415(self):
        row={'type':'user','message':{'content':[block('image/svg+xml')]}}
        with open(self.path,'w') as f: f.write(json.dumps(row)+'\n')
        self.assertEqual(self.get('abc','0:0')[0],415)

    def test_large_records_and_external_symlink_refused(self):
        with patch.object(claude,'IMAGE_RECORD_LIMIT',8), patch.object(auggie,'IMAGE_RECORD_LIMIT',8):
            self.assertEqual(self.get('abc','0:0')[0],404)
            self.assertEqual(self.get('auggie:xyz','0:0')[0],404)
        outside=os.path.join(self.tmp.name,'outside.jsonl')
        with open(outside,'w') as f: f.write(json.dumps({'type':'user','message':{'content':[block()]}})+'\n')
        os.symlink(outside,os.path.join(self.projects,'p','evil.jsonl'))
        self.assertEqual(self.get('evil','0:0')[0],404)

    def test_detail_cache_tracks_new_line_offsets(self):
        first=claude.parse_session(self.path)['images']
        with open(self.path,'a') as f: f.write(json.dumps({'type':'user','message':{'content':[block()]}})+'\n')
        second=claude.parse_session(self.path)['images']
        self.assertEqual(len(second),len(first)+1)
        self.assertEqual(self.get('abc',second[-1]['ref'])[::2],(200,PNG))

    def test_shared_ui_and_readonly_policy(self):
        from aitracker import page
        html=page.build_page()
        self.assertIn('function renderImageGallery(container, sid, images, opts)',html)
        self.assertIn('renderImageGallery(imagePanel,d.id||cur,d.images)',html)
        self.assertIn('renderImageGallery(node.querySelector(".crd-images"), sid, session.images, { open: true })',html)
        self.assertIn("thumb.loading='lazy'",html)
        self.assertIn('/api/image',server._RO_GET_ALLOW)
        self.assertIn('image',registry.DRILLS)

    def test_list_rejects_at_limit_and_oversized_auggie(self):
        with patch.object(claude, 'IMAGE_RECORD_LIMIT', os.path.getsize(self.path) - 1):
            self.assertEqual(claude.parse_session(self.path)['images'], [])
        with patch.object(auggie, 'IMAGE_RECORD_LIMIT', 8):
            self.assertEqual(auggie.parse_auggie('xyz')['images'], [])

    def test_list_and_fetch_match_at_newline_and_fragment_boundary(self):
        size = os.path.getsize(self.path)
        with patch.object(claude, 'IMAGE_RECORD_LIMIT', size):
            self.assertTrue(claude.parse_session(self.path)['images'])
            self.assertEqual(self.get('abc', '0:0')[0], 200)
        with open(self.path, 'rb') as f: line = f.read().removesuffix(b'\n')
        with open(self.path, 'wb') as f: f.write(line)
        with patch.object(claude, 'IMAGE_RECORD_LIMIT', len(line)):
            self.assertEqual(claude.parse_session(self.path)['images'], [])
            self.assertEqual(self.get('abc', '0:0')[0], 404)

    def test_image_busy_returns_503(self):
        with patch.object(server, '_IMAGE_READS') as gate:
            gate.acquire.return_value = False
            self.assertEqual(self.get('abc', '0:0')[0], 503)
            gate.release.assert_not_called()

    def test_head_exposes_headers_without_image_body(self):
        c=http.client.HTTPConnection('127.0.0.1',self.srv.server_port,timeout=5)
        c.request('HEAD','/api/image?'+urlencode({'id':'abc','ref':'0:0'}))
        r=c.getresponse(); self.assertEqual(r.status,200); self.assertEqual(r.getheader('Content-Length'),str(len(PNG)))
        self.assertEqual(r.read(),b''); c.close()

    def test_gallery_interactions(self):
        import shutil, subprocess
        if not shutil.which('node'): self.skipTest('node unavailable')
        from tests import _websrc
        # S4 lifted the gallery + lightbox to shared.js.
        helper='\n'.join(_websrc.find_def(n)[1] for n in ('renderImageGallery','openImageLightbox'))
        js=r'''
class El {
 constructor(tag){this.tag=tag;this.children=[];this.attrs={};this.hidden=false;}
 append(...x){this.children.push(...x);} appendChild(x){this.append(x);} replaceChildren(){this.children=[];}
 setAttribute(k,v){this.attrs[k]=v;} remove(){this.removed=true;} focus(){this.focused=true;}
}
global.document={body:new El('body'),createElement:t=>new El(t),addEventListener(){},removeEventListener(){}};
global.window={UI:{modals:{open:function(opts){ global.__modal=opts; }}}};
''' + helper + r'''
const host=new El('section');
renderImageGallery(host,'auggie:xyz',[{ref:'0:0'}]);
if(host.hidden || host.children[0].textContent!=='Images (1)') throw Error('missing gallery');
const toggle=host.children[0], grid=host.children[1];
if(!grid.hidden || grid.children[0].children[0].loading!=='lazy') throw Error('not lazy or closed');
toggle.onclick(); if(grid.hidden||toggle.attrs['aria-expanded']!=='true') throw Error('toggle');
renderImageGallery(host,'auggie:xyz',[{ref:'0:0'}, {ref:'1:0'}]);
if(host.children[1].hidden || host.children[0].attrs['aria-expanded'] !== 'true') throw Error('gallery collapsed');
grid.children[0].onclick();const modal=global.__modal;
if(!modal || modal.size!=='media' || !modal.body.src.includes('auggie%3Axyz')) throw Error('lightbox');
if(modal.title!=='Image 1') throw Error('title');
renderImageGallery(host,'auggie:xyz',[]); if(!host.hidden)throw Error('empty');
renderImageGallery(host,'auggie:xyz',[{ref:'0:0'}]);if(host.children.length!==2)throw Error('restore');
'''
        r=subprocess.run(['node','-e',js],capture_output=True,text=True,timeout=15)
        self.assertEqual(r.returncode,0,r.stderr)

    def test_gallery_opts_open_renders_grid_open_without_toggle(self):
        """P2: opts.open renders the grid open with no inner "Images (N)" toggle
        (the rail's Images tab is the toggle); with no opts the toggle is there and
        the grid starts hidden (classic unchanged)."""
        import shutil, subprocess
        if not shutil.which('node'): self.skipTest('node unavailable')
        from tests import _websrc
        helper='\n'.join(_websrc.find_def(n)[1] for n in ('renderImageGallery','openImageLightbox'))
        js=r'''
class El {
 constructor(tag){this.tag=tag;this.children=[];this.attrs={};this.hidden=false;}
 append(...x){this.children.push(...x);} appendChild(x){this.append(x);} replaceChildren(){this.children=[];}
 setAttribute(k,v){this.attrs[k]=v;} remove(){this.removed=true;} focus(){this.focused=true;}
}
global.document={body:new El('body'),createElement:t=>new El(t),addEventListener(){},removeEventListener(){}};
global.window={UI:{modals:{open:function(opts){ global.__modal=opts; }}}};
''' + helper + r'''
// opts.open: grid open, no toggle.
const host=new El('section');
renderImageGallery(host,'auggie:xyz',[{ref:'0:0'}],{open:true});
if(host.hidden) throw Error('open gallery hidden');
if(host.children.length!==1) throw Error('open gallery should have no toggle, got '+host.children.length);
const grid=host.children[0];
if(grid.hidden) throw Error('open gallery grid should be open');
if(grid.children[0].children[0].loading!=='lazy') throw Error('not lazy');
// no opts: toggle present, grid starts hidden (classic unchanged).
const host2=new El('section');
renderImageGallery(host2,'auggie:xyz',[{ref:'0:0'}]);
if(host2.children.length!==2) throw Error('classic gallery should have toggle+grid');
if(host2.children[0].textContent!=='Images (1)') throw Error('missing toggle');
if(!host2.children[1].hidden) throw Error('classic grid should start hidden');
'''
        r=subprocess.run(['node','-e',js],capture_output=True,text=True,timeout=15)
        self.assertEqual(r.returncode,0,r.stderr)
