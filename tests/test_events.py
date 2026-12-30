"""Real HTTP update streams plus polling fallback and watcher regression checks."""
import http.client
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from bob import config, events, server


class EventStreamTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.projects = os.path.join(self.tmp.name, 'projects')
        self.auggie = os.path.join(self.tmp.name, 'auggie')
        os.makedirs(os.path.join(self.projects, 'project'))
        os.makedirs(self.auggie)
        self.plans = os.path.join(self.tmp.name, 'plans')
        os.makedirs(self.plans)
        self.catalog = os.path.join(self.tmp.name, 'catalog')
        os.makedirs(self.catalog)
        for name, value in {'PROJECTS': self.projects, 'AUGGIE_SESSIONS': self.auggie,
                            'PLANS': self.plans, 'MODEL_CATALOG_DIR': self.catalog,
                            'AUTH': '', 'FLAGS_FILE': os.path.join(self.tmp.name, 'flags.json'),
                            'NOTES_FILE': os.path.join(self.tmp.name, 'notes.json'),
                            'TITLES_FILE': os.path.join(self.tmp.name, 'titles.json'),
                            'PINS_FILE': os.path.join(self.tmp.name, 'pins.json'),
                            'HIDDEN_FILE': os.path.join(self.tmp.name, 'hidden.json'),
                            'CONFIG_FILE': os.path.join(self.tmp.name, 'config.json')}.items():
            patch = mock.patch.object(config, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(events.claude, 'running_sessions', return_value=[])
        patch.start()
        self.addCleanup(patch.stop)
        with events._lock:
            events._previous = None
            events._version = 0
            events._cfg_version = 0
            events._cfg_stamp = None
            events._models_version = 0
            events._catalog_stamp = None
            events._plans_version = 0
            events._tracked.clear()
            events._session_versions.clear()
        self.srv = server.Server(('127.0.0.1', 0), server.Handler)
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.connections = []
        self.addCleanup(self.close_connections)

    def close_connections(self):
        for c, response in self.connections:
            try:
                response.fp.raw._sock.shutdown(socket.SHUT_RDWR)
            except (OSError, AttributeError):
                pass
            response.close()
            c.close()
        self.connections.clear()
        deadline = time.monotonic() + 3
        while events._streams and time.monotonic() < deadline:
            time.sleep(.02)

    def connect(self, headers=None):
        c = http.client.HTTPConnection('127.0.0.1', self.srv.server_address[1], timeout=4)
        c.request('GET', '/api/events', headers=headers or {})
        response = c.getresponse()
        self.connections.append((c, response))
        return c, response

    def test_watcher_emits_both_provider_transcript_changes(self):
        for name in ('one.jsonl',):
            Path(self.projects, 'project', name).write_text('a')
        Path(self.auggie, 'two.json').write_text('{}')
        events.remember([{'id': 'one', 'mtime': 2}, {'id': 'auggie:two', 'mtime': 1}])
        events.sweep()
        c, response = self.connect()
        self.assertEqual(response.status, 200)
        self.assertEqual(response.readline(), b': ping\n')
        self.assertEqual(response.readline(), b'\n')
        stop = threading.Event()
        watcher = threading.Thread(target=events._watch, args=(stop,), daemon=True)
        watcher.start()
        try:
            for sid, path in (('one', Path(self.projects, 'project', 'one.jsonl')),
                              ('auggie:two', Path(self.auggie, 'two.json')),
                              (None, Path(self.projects, 'project', 'new.jsonl')),
                              (None, Path(self.auggie, 'new.json'))):
                started = time.monotonic()
                path.write_text('changed')
                self.assertEqual(response.readline(), b'event: v\n')
                data = json.loads(response.readline().decode()[6:])
                self.assertEqual(response.readline(), b'\n')
                self.assertLess(time.monotonic() - started, 3, 'stream notification exceeded 3 s')
                self.assertEqual(set(data), {'list', 'models', 'plans', 'artifacts', 'sessions', 'cfg'})
                if sid is not None:
                    self.assertIn(sid, data['sessions'])
        finally:
            stop.set()
            watcher.join(2)

    def test_artifacts_counter_moves_when_the_rollup_seq_changes(self):
        with mock.patch.object(events.usage_acc, 'ARTS_SEQ', 5), \
             mock.patch.object(events, '_arts_seq', None), \
             mock.patch.object(events, '_arts_version', 0), \
             mock.patch.object(events, '_version', 0):
            events.sweep()                       # first sample seeds the sequence
            self.assertEqual(0, events._arts_version)
            with mock.patch.object(events.usage_acc, 'ARTS_SEQ', 6):
                events.sweep()
            self.assertGreater(events._arts_version, 0)

    def test_periodic_ping(self):
        with mock.patch.object(events, 'PING_SECONDS', .1), mock.patch.object(events, 'WATCH_SECONDS', .05):
            _, response = self.connect()
            self.assertEqual(response.readline(), b': ping\n')
            self.assertEqual(response.readline(), b'\n')
            self.assertEqual(response.readline(), b': ping\n')
            self.assertEqual(response.readline(), b'\n')

    def test_capacity_ping_and_disconnect_release(self):
        for _ in range(events.MAX_EVENT_STREAMS):
            c, r = self.connect()
            self.assertEqual(r.status, 200)
            self.assertEqual(r.readline(), b': ping\n')
            self.assertEqual(r.readline(), b'\n')
        _, over = self.connect()
        self.assertEqual(over.status, 503)
        over.read()
        self.close_connections()
        self.assertEqual(events._streams, 0, 'closed clients must not retain stream threads')
        c, again = self.connect()
        self.assertEqual(again.status, 200)
        self.assertEqual(again.readline(), b': ping\n')

    def test_proxy_readonly_can_subscribe_and_auth_is_still_enforced(self):
        with mock.patch.object(server.Handler, '_readonly', return_value=True), \
             mock.patch.object(server.Handler, '_authok', return_value=True):
            c, response = self.connect({'CF-Connecting-IP': '198.51.100.1'})
            self.assertEqual(response.status, 200)
            self.assertEqual(response.readline(), b': ping\n')
            self.close_connections()
        with mock.patch.object(server.Handler, '_authok', return_value=False):
            _, response = self.connect()
            self.assertEqual(response.status, 401)
            response.read()

    def test_pidfiles_are_stat_only_and_watcher_stops(self):
        with tempfile.TemporaryDirectory() as live, mock.patch.object(config, 'LIVE_SESSIONS_DIR', live), \
             mock.patch.object(events.claude, 'running_sessions', side_effect=AssertionError('process read')):
            path = Path(live, '123.json'); path.write_text('busy')
            events.sweep(); path.write_text('idle')
            os.utime(path, ns=(time.time_ns(), time.time_ns() + 10000000))
            events.sweep()
            self.assertEqual(events._version, 1)
        with mock.patch.object(events, '_streams', 0), mock.patch.object(events, '_started', True):
            events._watch()
            self.assertFalse(events._started)

    def test_remember_memoizes_transcript_glob(self):
        with mock.patch.object(events.glob, 'glob', wraps=events.glob.glob) as globber:
            events._path_cache = (None, {})
            events.remember([{'id':'one', 'mtime':1}]); events.remember([{'id':'one', 'mtime':1}])
            calls = [c for c in globber.call_args_list if c.args[0].endswith('*.jsonl')]
            self.assertEqual(len(calls), 1)

    def test_watcher_stops_at_zero_streams(self):
        with mock.patch.object(events, '_streams', 0), mock.patch.object(events, '_started', True), \
             mock.patch.object(events, 'sweep', side_effect=RuntimeError('must not sweep')):
            t = threading.Thread(target=events._watch, daemon=True); t.start(); t.join(.2)
            self.assertFalse(t.is_alive())
            self.assertFalse(events._started)

    def test_plan_file_bumps_plans_counter_and_transcript_does_not(self):
        sid = '11111111-2222-3333-4444-555555555555'
        transcript = Path(self.projects, 'project', 'one.jsonl')
        transcript.write_text('a')
        events.remember([{'id': 'one', 'mtime': 1}])
        events.sweep()
        os.makedirs(os.path.join(self.plans, sid + '-drafts'))
        Path(self.plans, sid + '-drafts', 'plan-for-review.md').write_text('# Plan\n')
        events.sweep()
        self.assertEqual(events._version, 1)
        self.assertEqual(events._plans_version, 1)
        transcript.write_text('changed')
        events.sweep()
        self.assertEqual(events._version, 2)
        self.assertEqual(events._plans_version, 1)

    def test_running_state_and_app_state_bump(self):
        with tempfile.TemporaryDirectory() as live, mock.patch.object(config, 'LIVE_SESSIONS_DIR', live):
            events.sweep()
            Path(live, '123.json').write_text('{}')
            events.sweep()
            self.assertEqual(events._version, 1)
            Path(config.FLAGS_FILE).write_text('[]')
            events.sweep()
            self.assertEqual(events._version, 2)

    def test_config_touch_bumps_cfg_and_list_but_not_sessions(self):
        with tempfile.TemporaryDirectory() as live, mock.patch.object(config, 'LIVE_SESSIONS_DIR', live):
            Path(config.CONFIG_FILE).write_text('{}')
            events.remember([])
            events.sweep()
            self.assertEqual(events.cfg_version(), 0)
            self.assertEqual(events._version, 0)
            Path(config.CONFIG_FILE).write_text('{"MAX_TERMS": 7}')
            os.utime(config.CONFIG_FILE, ns=(time.time_ns(), time.time_ns() + 10000000))
            events.sweep()
            self.assertEqual(events.cfg_version(), 1)
            self.assertEqual(events._version, 1, 'config.json is part of the list fingerprint')
            self.assertEqual(events._session_versions, {}, 'a config change must not bump any session')

    def test_bump_models_moves_models_counter_not_list(self):
        before = events._version, events._models_version
        events.bump_models()
        self.assertEqual(events._version, before[0])
        self.assertEqual(events._models_version, before[1] + 1)

    def test_stream_emits_models_only_change_keeping_list(self):
        events.sweep()                                # seed the list and catalog stamps
        events._version = 0
        events._models_version = 0
        c, response = self.connect()
        self.assertEqual(response.readline(), b': ping\n')
        self.assertEqual(response.readline(), b'\n')
        events.bump_models()                          # a models-only change must not move `list`
        self.assertEqual(response.readline(), b'event: v\n')
        data = json.loads(response.readline().decode()[6:])
        self.assertEqual(response.readline(), b'\n')
        self.assertEqual(data['models'], 1)
        self.assertEqual(data['list'], 0)

    def test_sweep_catalog_change_wakes_models_source_once(self):
        import bob.models
        events._catalog_stamp = None
        events.sweep()                                # seed the catalog stamp (empty dir)
        cc = os.path.join(self.catalog, 'a-cc.json')
        with open(cc, 'w') as f:
            f.write('{}')
        with mock.patch.object(bob.models, 'sources_wake') as wake:
            events.sweep()
            wake.assert_called_once_with('catalog')
            events.sweep()                            # unchanged catalog: no second wake
            wake.assert_called_once()
            self.assertEqual(events._version, 0, 'a catalog change must never move the list counter')

    def test_sweep_unchanged_catalog_wakes_nothing(self):
        import bob.models
        events._catalog_stamp = None
        events.sweep()
        with mock.patch.object(bob.models, 'sources_wake') as wake:
            events.sweep()
            events.sweep()
            wake.assert_not_called()


@unittest.skipUnless(shutil.which('node'), 'node is required for the client test')
class EventClientTests(unittest.TestCase):
    def test_event_refresh_and_interval_fallback(self):
        boot = (Path(__file__).parents[1] / 'bob/web/ext_cr_boot.js').read_text()
        section = boot[boot.index('  function readPollMs()'):boot.index('  // track() (app.js)')]
        script = '''
var cur='one', timer=1, sideTimer=2, eventStreamOpen=false, lastListTick=0, LIST_POLL_MS=5000, LIST_STREAM_POLL_MS=15000;
var document={visibilityState:'visible',addEventListener:(name,fn)=>{globalThis.visibility=fn}};
var localStorage={getItem:()=>JSON.stringify(1000)};
var calls=[], intervals=[];
function clearInterval(x){};
function setInterval(f,ms){if(f!==poll && f!==sideTick)throw Error('incorrect timer callback');intervals.push(ms);return intervals.length+2;}
function poll(){calls.push('detail');}
function loadSide(){calls.push('list');}
function sideTick(){loadSide();}
function emit(name){calls.push('emit:' + name);}
function EventSource(url){this.url=url;this.handlers={};globalThis.source=this;}
EventSource.prototype.addEventListener=function(n,f){this.handlers[n]=f;};
EventSource.prototype.close=function(){this.closed=true};
''' + section + '''
if(source.url!=='/api/events') throw Error('wrong URL');
source.onerror();
if(intervals.length) throw Error('initial error reset fallback');
source.onopen();
if(intervals.slice(-2).join(',')!=='15000,15000') throw Error('open interval');
calls=[];source.handlers.v({data:'{"list":1,"sessions":["one"]}'});
if(calls.join(',')!=='emit:events:v') throw Error('first event only establishes the list baseline');
calls=[];source.handlers.v({data:'{"list":2,"sessions":["two"]}'});
if(calls.join(',')!=='emit:events:v,list,detail') throw Error('a moved list refetches');
calls=[];source.handlers.v({data:'{"list":2,"models":1}'});
if(calls.join(',')!=='emit:events:v') throw Error('a models-only change must not refetch the list');
source.onerror();
if(intervals.slice(-2).join(',')!=='1000,5000') throw Error('fallback interval');
var count=intervals.length;
source.onerror();
if(intervals.length!==count) throw Error('repeated errors postponed polling');
source.onopen();
if(intervals.slice(-2).join(',')!=='15000,15000') throw Error('reopen interval');
localStorage.getItem=()=>JSON.stringify(5000);
source.onerror();
if(intervals.slice(-2).join(',')!=='5000,5000') throw Error('second fallback interval');
source.onopen(); var previous=source;
document.visibilityState='hidden'; visibility();
if(!previous.closed || eventStreamOpen || intervals.slice(-2).join(',')!=='5000,5000') throw Error('hidden must close and restore polling');
document.visibilityState='visible'; visibility();
if(source===previous || source.url!=='/api/events') throw Error('visible must reopen');
'''
        result = subprocess.run(['node', '-e', script], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == '__main__':
    unittest.main()
