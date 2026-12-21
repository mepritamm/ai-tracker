"""Restart/sleep recovery: exact HTTP page digest and shared browser behaviour."""
import hashlib
import http.client
import os
from pathlib import Path
import shutil
import subprocess
import threading
import unittest
from unittest import mock

from aitracker import config, server
from aitracker.page import build_page

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / 'aitracker' / 'web'


class PageResponseTests(unittest.TestCase):
    def setUp(self):
        self.http = server.Server(('127.0.0.1', 0), server.Handler)
        self.thread = threading.Thread(target=self.http.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.http.shutdown(); self.http.server_close(); self.thread.join()

    def get(self, path, tag=None):
        c = http.client.HTTPConnection('127.0.0.1', self.http.server_address[1], timeout=10)
        c.request('GET', path, headers={'If-None-Match': tag} if tag else {})
        r = c.getresponse(); body = r.read(); status = r.status; headers = dict(r.getheaders()); c.close()
        return status, headers, body

    def test_page_and_list_share_exact_digest_including_304(self):
        with mock.patch.object(server, 'all_sessions', return_value=[]):
            status, h, body = self.get('/')
            self.assertEqual(status, 200)
            self.assertEqual(h['X-Page-Hash'], hashlib.blake2b(body).hexdigest())
            self.assertEqual(h['Server-Timing'], 'pagehash;desc="%s"' % h['X-Page-Hash'])
            _, lh, _ = self.get('/api/list')
            self.assertEqual(h['X-Page-Hash'], lh['X-Page-Hash'])
            status, lh2, _ = self.get('/api/list', lh['ETag'])
            self.assertEqual((status, lh2['X-Page-Hash']), (304, h['X-Page-Hash']))
            self.assertGreater(server.LAST_LIST_POLL, 0)

    def test_stream_interval_is_baked_and_changes_page_hash(self):
        with mock.patch.object(config, 'LIST_STREAM_POLL_MS', 19000, create=True):
            _, h, body = self.get('/')
            self.assertIn(b'LIST_STREAM_POLL_MS=19000', body)
        with mock.patch.object(config, 'LIST_STREAM_POLL_MS', 20000, create=True):
            _, h2, body2 = self.get('/')
            self.assertIn(b'LIST_STREAM_POLL_MS=20000', body2)
            self.assertNotEqual(h['X-Page-Hash'], h2['X-Page-Hash'])

    def test_page_thresholds_are_server_owned(self):
        with mock.patch.object(config, 'LIST_GAP_MS', 98765):
            _, h, body = self.get('/')
            self.assertEqual(h['X-Page-Hash'], hashlib.blake2b(body).hexdigest())
            self.assertIn(b'LIST_GAP_MS=98765', body)
            self.assertIn(b'id=recovery-banner', body)
            self.assertIn(b"UI.nav.on('streams:recover'", body)


@unittest.skipUnless(shutil.which('node'), 'node unavailable')
class RecoveryClientTests(unittest.TestCase):
    def run_js(self, tail, extra_pre=""):
        src = (WEB / 'app.js').read_text()
        chunk = src[src.index('const LIST_POLL_MS='):src.index('let agentJobSeen=null;')]
        pre = r'''
global.window=global; let now=1000, eventStreamOpen=false; Date.now=()=>now;
let elements={}; function $(s){return elements[s]||(elements[s]={id:s,hidden:true,textContent:''});}
let handlers={}; global.document={visibilityState:'visible',addEventListener:(n,f)=>handlers[n]=f};
let serverStarted=null, polls=0, sides=0, recoveries=0, toasts=[];
window.CR={recoverStreams:()=>recoveries++}; function poll(){polls++} function loadSide(){sides++}
// S4: recoverAfterPause routes through UI.nav; CR registers this handler in
// production, so stand the seam (and its handler) up in the harness.
window.UI={nav:{_h:{}, on:function(n,f){ this.handler=f; this._h[n]=f; }, open:function(n,args){ var f=this._h[n]; return f?f(args):undefined; }}};
window.UI.nav.on('streams:recover', function(){ if(window.CR&&typeof window.CR.recoverStreams==='function') window.CR.recoverStreams(); });
function toast(s){toasts.push(s)}
function res(hash, started){return {headers:{get:k=>k==='X-Page-Hash'?hash:k==='X-Server-Started'?started:null}}}
function expect(x,m){if(!x)throw Error(m)}
'''
        p = subprocess.run(['node', '-e', pre+extra_pre+chunk+tail], text=True, capture_output=True, timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_two_failures_and_slow_start(self):
        self.run_js('''listFailed(Error('first')); expect($('recovery-banner').hidden,'first failure');
listFailed(Error('second')); expect(!$('recovery-banner').hidden && $('recovery-message').textContent.includes('Server not answering'),'second failure');
now+=LIST_SLOW_START_MS; listFailed(Error('unavailable')); expect($('recovery-message').textContent.includes('unavailable') && $('recovery-message').textContent.includes('Slow start'),'slow');
listRecovered(res('a','1')); expect($('recovery-banner').hidden,'recovery');''')

    def test_real_list_fetch_failures_show_and_clear_banner(self):
        from tests.test_pending_ui_classic import _PRE
        script = _PRE + (WEB / 'app.js').read_text() + r'''
(async()=>{
 await flush(); await flush(); listFailures=0; serverStarted=null; pageHash=null; $('recovery-banner').hidden=true;
 renderSide=()=>{}; loadFlags=()=>{}; loadPending=()=>{};
 let count=0; window.fetch=async()=>{count++; return {status: count<3?503:200,ok:count>=3,headers:new Headers(count<3?{}:{'X-Page-Hash':'a','X-Server-Started':'1'}),json:async()=>[]}};
 await loadSide(); if(!$('recovery-banner').hidden)throw Error('banner shown early');
 await loadSide(); if($('recovery-banner').hidden || !$('recovery-message').textContent.includes('Server not answering'))throw Error('banner missing');
 await loadSide(); if(!$('recovery-banner').hidden)throw Error('banner not cleared');
})().catch(e=>{console.error(e);process.exitCode=1});
'''
        p = subprocess.run(['node', '-'], input=script, text=True, capture_output=True, timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_changed_hash_offers_reload_without_losing_unsent_work(self):
        self.run_js('''listRecovered(res('old','1')); listRecovered(res('new','2')); expect(!$('recovery-banner').hidden && !$('recovery-reload').hidden,'hash change must offer reload');''')

    def test_navigation_hash_detects_restart_before_first_list_poll(self):
        self.run_js("listRecovered(res('new','2')); expect(pageChanged && !$('recovery-banner').hidden,'initial navigation hash');", "global.performance={getEntriesByType:()=>[{serverTiming:[{name:'pagehash',description:'old'}]}]};")

    def test_restart_without_hash_change_toasts(self):
        self.run_js('''listRecovered(res('same','1')); listRecovered(res('same','2')); expect(toasts.join() === 'Server restarted' && $('recovery-banner').hidden,'restart');''')

    def test_hidden_tick_does_not_recover_and_good_poll_clears(self):
        self.run_js("document.visibilityState='hidden'; handlers.visibilitychange(); now+=300000; sideTick(); expect(recoveries===0,'hidden tick'); document.visibilityState='visible'; handlers.visibilitychange(); expect(recoveries===1,'visible recovery'); listRecovered(res('same','1')); expect($('recovery-banner').hidden,'good poll clears');")

    def test_good_poll_clears_recovery_notice(self):
        self.run_js("recoverAfterPause(); listRecovered(res('same','1')); expect($('recovery-banner').hidden,'good poll clears');")

    def test_sleep_gap_immediately_repolls_and_reconnects_once(self):
        self.run_js('''now+=300000; sideTick(); expect(polls===1 && sides===1 && recoveries===1,'sleep'); expect(!$('recovery-reload').hidden,'reload offered'); now+=LIST_POLL_MS; sideTick(); expect(recoveries===1 && sides===2,'no double reconnect');''')

    def test_stream_interval_tolerates_jitter_but_detects_long_pause(self):
        self.run_js('''eventStreamOpen=true; now+=15001; sideTick(); expect(recoveries===0 && sides===1,'normal stream tick'); now+=26000; sideTick(); expect(recoveries===1 && sides===2,'stream pause');''')

    def test_visibility_restores_without_double_reconnect(self):
        self.run_js('''document.visibilityState='hidden'; handlers.visibilitychange(); now+=HIDDEN_RECOVERY_MS+1; document.visibilityState='visible'; handlers.visibilitychange(); sideTick(); expect(recoveries===1 && polls===1 && sides===2,'visibility');''')

    def test_tick_then_visibility_does_not_reconnect_twice(self):
        self.run_js("document.visibilityState='hidden'; handlers.visibilitychange(); now+=300000; sideTick(); document.visibilityState='visible'; handlers.visibilitychange(); expect(recoveries===1,'duplicate wake');")

    def test_terminal_recovery_reopens_live_instances_only(self):
        src = (WEB / 'ext_vt.js').read_text()
        a = src.index('  Terminal.prototype._openStream = function () {')
        b = src.index('  Terminal.prototype._applyPatch', a)
        grid = src[a:b]
        a = src.index('  XtermTerminal.prototype._openStream = function () {')
        b = src.index('  // Closes `this.es`', a)
        xterm = src[a:b]
        a = src.index("    window.UI.nav.on('streams:recover', function () {")
        b = src.index('\n  }\n  // mountInto is assigned separately', a)
        recovery = src[a:b]
        script = r'''let _openTermStreams=new Set(), opens=0, closes=0;
function Terminal(){} function XtermTerminal(){} function ttyQuery(){return 'tty=1'}
function _streamErrorStatus(){return 'reconnecting'}
function EventSource(){opens++; this.close=()=>closes++; this.addEventListener=()=>{}; this.removeEventListener=()=>{}}
XtermTerminal.prototype._closeStream=function(){if(this.es){this.es.close();this.es=null}};
let window={UI:{nav:{on:function(name, fn){ this.handler=fn; }}}}; function expect(x,m){if(!x)throw Error(m)}
''' + grid + xterm + recovery + r'''
let a=new Terminal(),b=new XtermTerminal(); a._openStream(); b._openStream();
window.UI.nav.handler(); expect(opens===4&&closes===2,'both reopened');
a._destroyed=true; window.UI.nav.handler(); expect(opens===5&&closes===3,'destroyed skipped');
b.es.readyState=2; window.UI.nav.handler(); expect(opens===5&&closes===3,'closed pane must not rebind');
'''
        p = subprocess.run(['node', '-e', script], text=True, capture_output=True, timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr)


    def test_recovery_does_not_rebind_a_closed_stream(self):
        src = (WEB / 'ext_vt.js').read_text()
        a = src.index("    window.UI.nav.on('streams:recover', function () {")
        b = src.index('\n  }\n  // mountInto is assigned separately', a)
        script = r'''let window={UI:{nav:{on:function(name, fn){ this.handler=fn; }}}}, opened=0, closed=0;
let _openTermStreams=new Set([{es:{readyState:2},_openStream(){closed++}}, {es:{readyState:0},_openStream(){opened++}}]);
''' + src[a:b] + r'''window.UI.nav.handler(); if(closed!==0 || opened!==1) throw Error('closed stream rebound');'''
        p = subprocess.run(['node', '-e', script], text=True, capture_output=True, timeout=15)
        self.assertEqual(p.returncode, 0, p.stderr)


if __name__ == '__main__':
    unittest.main()
