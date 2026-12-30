"""Delivered-note provenance, ledger and prompt-selection checks."""
import json
import os
import tempfile
import unittest
from unittest import mock

from bob import config, store, util
from bob.providers import claude, auggie


class TestDeliveredNoteLines(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(config, 'NOTES_FILE', os.path.join(self.tmp.name, 'notes.json')),
                        mock.patch.object(config, 'NOTE_QUEUE_FILE', os.path.join(self.tmp.name, 'queue.json')),
                        mock.patch.object(config, 'TASKS_DIR', os.path.join(self.tmp.name, 'tasks')),
                        mock.patch.object(config, 'TITLES_FILE', os.path.join(self.tmp.name, 'titles.json'))]
        for p in self.patches: p.start()
        self.path = os.path.join(self.tmp.name, 'sample.jsonl')

    def tearDown(self):
        for p in reversed(self.patches): p.stop()
        self.tmp.cleanup()

    def write_rows(self, texts):
        with open(self.path, 'w', encoding='utf-8') as f:
            for i,text in enumerate(texts):
                f.write(json.dumps({'type':'user','uuid':'u%d'%i,'timestamp':'2026-01-01T00:00:00Z',
                                    'sessionId':'sample','message':{'role':'user','content':text}})+'\n')

    def test_prefixed_line_never_becomes_prompt_or_title(self):
        self.write_rows([util.TRACKER_LINE_PREFIX + 'injected task'])
        meta = claude._session_meta(self.path)
        self.assertEqual(meta['prompt'], '')
        self.assertEqual(meta['title'], '')
        parsed = claude.parse_session(self.path)
        self.assertEqual(parsed['meta'].get('title') or '', '')
        self.assertEqual(parsed['overview'].get('goal') or '', '')

    def test_delivered_line_is_labeled_and_not_the_latest_goal(self):
        self.write_rows(['human task', util.TRACKER_LINE_PREFIX + 'queued task'])
        parsed = claude.parse_session(self.path)
        self.assertTrue(parsed['requests'][-1]['from_tracker'])
        self.assertEqual(parsed['overview']['goal'], 'human task')
        self.assertEqual(parsed['meta']['title'], 'Human task')

    def test_auggie_first_request_skips_bob_lines(self):
        chat = [{'exchange': {'request_message': util.TRACKER_LINE_PREFIX + 'injected'}},
                {'exchange': {'request_message': 'human task'}}]
        self.assertEqual(auggie._auggie_first_request(chat), 'human task')

    def test_legacy_prefix_is_still_a_bob_line(self):
        legacy = util.LEGACY_LINE_PREFIXES[0]
        self.assertTrue(util.is_bob_line(legacy + 'x'))
        self.assertTrue(util.is_bob_line(util.TRACKER_LINE_PREFIX + 'x'))
        self.assertEqual(util.strip_line_prefix(legacy + 'x'), 'x')
        self.assertEqual(util.strip_line_prefix(util.TRACKER_LINE_PREFIX + 'x'), 'x')
        self.assertIsNone(util.strip_line_prefix('plain text'))

    def test_ledger_caps_and_retains_latest_500(self):
        for i in range(505): store.append_ledger({'sid':'s', 'id':str(i), 'sha':'x', 'head':'x', 'at':i, 'via':'term'})
        data = store._load_json(config.NOTE_QUEUE_FILE, {})
        self.assertEqual(len(data['delivered']), 500)
        self.assertEqual((data['delivered'][0]['id'], data['delivered'][-1]['id']), ('5','504'))

    def test_ledger_failure_after_hook_pop_keeps_pop(self):
        store.add_note('s', 'hello', True)
        with mock.patch.object(store, 'append_ledger', side_effect=OSError('failed')):
            self.assertEqual(store.pop_next_note('s', 1), 'hello')
        self.assertEqual(store.load_notes().get('s', []), [])

    def test_ledger_annotation_is_live_and_ambiguous_duplicates_are_unlabeled(self):
        self.write_rows([util.TRACKER_LINE_PREFIX + 'queued task'])
        first = claude.parse_session(self.path)
        self.assertTrue(first['requests'][-1]['from_tracker'])
        self.assertNotIn('via', first['requests'][-1])
        row = store.ledger_row('sample', 'aaaaaaaaaaaa', 'queued task', 'term', 1)
        store.append_ledger(row)
        second = claude.parse_session(self.path)
        self.assertEqual(second['requests'][-1]['via'], 'term')
        store.append_ledger(store.ledger_row('sample', 'bbbbbbbbbbbb', 'queued task', 'hook', 2))
        third = claude.parse_session(self.path)
        self.assertNotIn('via', third['requests'][-1])
    def test_stop_hook_reason_uses_prefix_and_records_provenance(self):
        import subprocess, sys, threading
        from bob import server
        store.add_note('s', 'hello', True)
        srv = server.Server(('127.0.0.1', 0), server.Handler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        hook = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'hooks', 'drain-notes.py')
        env = dict(os.environ, PORT=str(srv.server_address[1]))
        env.pop('BOB_AUTH', None)
        try:
            with mock.patch.object(config, 'AUTH', ''):
                run = subprocess.run([sys.executable, hook], input=json.dumps({'session_id':'s','hook_event_name':'Stop'}),
                                     text=True, capture_output=True, timeout=10, env=env)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(json.loads(run.stdout)['reason'], util.TRACKER_LINE_PREFIX + 'hello')
            ledger = store.load_ledger()
            self.assertEqual((len(ledger), ledger[0]['via'], ledger[0]['head']), (1, 'hook', 'hello'))
        finally:
            srv.shutdown(); srv.server_close(); thread.join(3)

    @unittest.skipUnless(__import__('shutil').which('node'), 'node is needed for browser renderer tests')
    def test_both_request_views_label_delivered_notes(self):
        import subprocess
        web = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'bob', 'web')
        script = r'''const fs=require('fs'),vm=require('vm');
const root=process.argv[1];
const esc=s=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
const app=fs.readFileSync(root+'/app.js','utf8');
const a=app.indexOf('  winList("reqs", curReqs, '),b=app.indexOf(', "—");',a);
if(a<0||b<0)throw Error('classic request renderer not found');
const expr=app.slice(a+'  winList("reqs", curReqs, '.length,b);
const r={text:'queued task',from_tracker:true,at:1};
const classic=vm.runInNewContext('('+expr+')(r,0)',{r,md:esc,esc,ago:()=>'',d:{now:1}});
if(!classic.includes('note delivered by Bob'))throw Error('classic delivered-note label missing');
const cr=fs.readFileSync(root+'/ext_cr_detail.js','utf8');
const c=cr.indexOf('  function entryHtml('),d=cr.indexOf('  function renderTimelineEntries(',c);
if(c<0||d<0)throw Error('control-room timeline renderer not found');
const m=cr.indexOf('  function mergeTimeline('),n=cr.indexOf('  // Derives the Links panel',m);
if(m<0||n<0)throw Error('control-room timeline merge not found');
const ctx={esc,parseT:()=>1,fmtClock:()=>'',entryOpenAttrs:()=>'',mdHtml:(_,s)=>esc(s),r};
const rendered=vm.runInNewContext(cr.slice(m,n)+'\n'+cr.slice(c,d)+'\nentryHtml(mergeTimeline({requests:[r]})[0],{},null,{});',ctx);
if(!rendered.includes('note delivered by Bob'))throw Error('control-room delivered-note label missing');
console.log('both request views label delivered notes');
'''
        run = subprocess.run(['node', '-e', script, web], text=True, capture_output=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_ledger_write_never_overwrites_corrupt_queue_state(self):
        with open(config.NOTE_QUEUE_FILE, 'w') as f:
            f.write('{invalid')
        store.record_delivery('s', 'aaaaaaaaaaaa', 'hello', 'term', 1)
        with open(config.NOTE_QUEUE_FILE) as f:
            self.assertEqual(f.read(), '{invalid')
    def test_malformed_note_is_never_popped_or_claimed(self):
        store.save_notes({'s': [{'id':'aaaaaaaaaaaa','text':42,'pushed':True},
                                {'id':'bbbbbbbbbbbb','text':'valid','pushed':True}]})
        self.assertEqual(store.pop_next_note('s', 1), 'valid')
        remaining = store.load_notes()['s']
        self.assertEqual((remaining[0]['id'], remaining[0]['text']), ('aaaaaaaaaaaa', 42))
        self.assertIsNone(store.claim_next_note('s', 'token', 2))
    def test_legacy_prefix_note_keeps_ledger_provenance(self):
        self.write_rows([util.LEGACY_LINE_PREFIXES[0] + 'queued task'])
        store.append_ledger(store.ledger_row('sample', 'aaaaaaaaaaaa', 'queued task', 'term', 1))
        parsed = claude.parse_session(self.path)
        self.assertTrue(parsed['requests'][-1]['from_tracker'])
        self.assertEqual(parsed['requests'][-1]['via'], 'term')

    def test_mismatched_ledger_head_does_not_claim_provenance(self):
        self.write_rows([util.TRACKER_LINE_PREFIX + 'queued task'])
        row = store.ledger_row('sample', 'aaaaaaaaaaaa', 'queued task', 'term', 1)
        row['head'] = 'different'
        store.append_ledger(row)
        parsed = claude.parse_session(self.path)
        self.assertTrue(parsed['requests'][-1]['from_tracker'])
        self.assertNotIn('via', parsed['requests'][-1])
    def test_ledger_write_preserves_malformed_ledger_field(self):
        original = {'paused': {'s': 1}, 'delivered': 'unknown'}
        store._save_json(config.NOTE_QUEUE_FILE, original)
        store.record_delivery('s', 'aaaaaaaaaaaa', 'hello', 'term', 2)
        self.assertEqual(store._load_json(config.NOTE_QUEUE_FILE, {}), original)
    def test_late_confirm_records_term_provenance_after_pop(self):
        from bob import term_notes
        stamp = 100.0
        store.save_notes({'s': [{'id':'aaaaaaaaaaaa','text':'hello','pushed':False,
                                 'unconfirmed':stamp,'sent_size':0}]})
        with mock.patch.object(claude, 'first_prompt_after', return_value=util.TRACKER_LINE_PREFIX+'hello'):
            term_notes._late_confirm(stamp)
        self.assertEqual(store.load_notes().get('s', []), [])
        ledger=store.load_ledger()
        self.assertEqual((len(ledger),ledger[0]['via'],ledger[0]['id']), (1,'term','aaaaaaaaaaaa'))
    def test_late_ledger_failure_does_not_restore_delivered_note(self):
        from bob import term_notes
        stamp = 100.0
        store.save_notes({'s': [{'id':'aaaaaaaaaaaa','text':'hello','pushed':False,
                                 'unconfirmed':stamp,'sent_size':0}]})
        with mock.patch.object(claude, 'first_prompt_after', return_value=util.TRACKER_LINE_PREFIX+'hello'), \
             mock.patch.object(store, 'append_ledger', side_effect=OSError('simulated')):
            term_notes._late_confirm(stamp)
        self.assertEqual(store.load_notes().get('s', []), [])

    def test_hook_response_precedes_contended_advisory_ledger(self):
        import http.client, threading
        from bob import server
        store.add_note('s', 'hello', True)
        srv = server.Server(('127.0.0.1', 0), server.Handler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        lock = open(config.NOTE_QUEUE_FILE + '.lock', 'a')
        done, result = threading.Event(), []
        def request():
            conn = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=5)
            try:
                conn.request('POST', '/api/notes/next', json.dumps({'session':'s'}), {'Content-Type':'application/json'})
                response = conn.getresponse()
                result.append((response.status, json.loads(response.read())))
            finally:
                conn.close()
                done.set()
        try:
            store._lock_fh(lock, True)
            with mock.patch.object(config, 'AUTH', ''):
                client = threading.Thread(target=request)
                client.start()
                self.assertTrue(done.wait(.2), 'hook response waited on the advisory ledger lock')
                self.assertEqual((result[0][0], result[0][1]['note']), (200,'hello'))
                self.assertEqual(result[0][1]['prefixed'], util.TRACKER_LINE_PREFIX + 'hello')
        finally:
            store._lock_fh(lock, False)
            lock.close()
            if 'client' in locals(): client.join(6)
            srv.shutdown(); srv.server_close(); thread.join(3)

    def test_contended_advisory_ledger_fails_once_without_waiting(self):
        import io, time
        lock = open(config.NOTE_QUEUE_FILE + '.lock', 'a')
        try:
            store._lock_fh(lock, True)
            output = io.StringIO()
            with mock.patch('sys.stderr', output):
                started = time.monotonic()
                store.record_delivery('s', 'aaaaaaaaaaaa', 'hello', 'hook', 1, blocking=False)
                elapsed = time.monotonic() - started
            self.assertLess(elapsed, .2)
            self.assertEqual(output.getvalue().count('note ledger write failed'), 1)
            self.assertEqual(store.load_ledger(), [])
        finally:
            store._lock_fh(lock, False)
            lock.close()

    def test_hook_response_is_flushed_before_advisory_write(self):
        import http.client, threading
        from bob import server
        store.add_note('s', 'hello', True)
        srv = server.Server(('127.0.0.1', 0), server.Handler)
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        entered, release, done = threading.Event(), threading.Event(), threading.Event()
        result = []
        def blocked(*args, **kwargs):
            entered.set()
            release.wait(3)
        def request():
            conn = http.client.HTTPConnection('127.0.0.1', srv.server_address[1], timeout=5)
            try:
                conn.request('POST', '/api/notes/next', json.dumps({'session':'s'}), {'Content-Type':'application/json'})
                response = conn.getresponse()
                result.append((response.status, json.loads(response.read())))
            finally:
                conn.close()
                done.set()
        try:
            with mock.patch.object(config, 'AUTH', ''), mock.patch.object(store, 'record_delivery', side_effect=blocked):
                client = threading.Thread(target=request)
                client.start()
                self.assertTrue(entered.wait(2))
                self.assertTrue(done.wait(.2), 'response was not flushed before the ledger write')
                self.assertEqual((result[0][0], result[0][1]['note']), (200,'hello'))
        finally:
            release.set()
            if 'client' in locals(): client.join(6)
            srv.shutdown(); srv.server_close(); thread.join(3)

    def test_nonblocking_ledger_lock_uses_windows_nonblocking_mode(self):
        fake = mock.Mock(LK_NBLCK=5, LK_LOCK=1, LK_UNLCK=0)
        with tempfile.TemporaryFile() as fh, mock.patch.object(store, 'fcntl', None), \
             mock.patch.object(store, 'msvcrt', fake, create=True):
            store._lock_fh(fh, True, blocking=False)
            fake.locking.assert_called_once_with(fh.fileno(), 5, 1)

    def test_hook_count_suffix_preserves_ledger_provenance(self):
        self.write_rows([util.TRACKER_LINE_PREFIX + 'queued task (1 more queued)'])
        store.append_ledger(store.ledger_row('sample', 'aaaaaaaaaaaa', 'queued task', 'hook', 1))
        parsed = claude.parse_session(self.path)
        self.assertTrue(parsed['requests'][-1]['from_tracker'])
        self.assertEqual(parsed['requests'][-1]['via'], 'hook')


from tests import test_term_notes as _note_tests


class TestImmediateTerminalLedger(unittest.TestCase):
    write_pidfile = _note_tests.TestNoteWorker.write_pidfile
    frame = _note_tests.TestNoteWorker.frame
    received = _note_tests.TestNoteWorker.received
    tick_patches = _note_tests.TestNoteWorker.tick_patches

    def setUp(self):
        _note_tests.TestNoteWorker.setUp(self)
        self.queue_patch = mock.patch.object(config, 'NOTE_QUEUE_FILE', os.path.join(self.tmp.name, 'queue.json'))
        self.queue_patch.start()

    def tearDown(self):
        self.queue_patch.stop()
        _note_tests.TestNoteWorker.tearDown(self)

    def test_immediate_terminal_delivery_records_provenance(self):
        from bob import term_vt
        store.add_note('s', 'hello', True)
        line = util.TRACKER_LINE_PREFIX + 'hello'
        def sleep(delay):
            self.frame(line if delay == term_vt.INJECT_KEY_GAP else '')
        with self.tick_patches(), mock.patch.object(claude, 'first_prompt_after', return_value=line), \
             mock.patch.object(term_vt.time, 'sleep', side_effect=sleep):
            self.worker.tick()
            self.assertEqual(self.worker.tick(), 1)
        ledger = store.load_ledger()
        self.assertEqual((len(ledger), ledger[0]['via'], ledger[0]['head']), (1, 'term', 'hello'))
