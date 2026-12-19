"""Turn-end hook ownership and remaining-queue checks."""
import http.client, json, os, subprocess, sys, tempfile, threading, unittest
from unittest import mock
from aitracker import config, server, store, term_notes, term_vt, util


class TestTurnEndGuard(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.patches=[mock.patch.object(config,'NOTES_FILE',os.path.join(self.tmp.name,'notes.json')),
                      mock.patch.object(config,'NOTE_QUEUE_FILE',os.path.join(self.tmp.name,'queue.json')),
                      mock.patch.object(config,'AUTH','')]
        for p in self.patches: p.start()
        self.srv=server.Server(('127.0.0.1',0),server.Handler)
        self.thread=threading.Thread(target=self.srv.serve_forever,daemon=True); self.thread.start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); self.thread.join(3)
        for p in reversed(self.patches): p.stop()
        self.tmp.cleanup()

    def hook(self):
        hook=os.path.join(os.path.dirname(os.path.dirname(__file__)),'hooks','drain-notes.py')
        env=dict(os.environ,PORT=str(self.srv.server_address[1])); env.pop('TRACKER_AUTH',None)
        return subprocess.run([sys.executable,hook],input=json.dumps({'session_id':'s','hook_event_name':'Stop'}),
                              text=True,capture_output=True,timeout=10,env=env)

    def test_stop_reason_names_the_remaining_queued_count(self):
        store.add_note('s','one',True); store.add_note('s','two',True)
        with mock.patch.object(server,'_attached_pty',return_value=None):
            run=self.hook()
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(json.loads(run.stdout)['reason'],util.TRACKER_LINE_PREFIX+'one (1 more queued)')
        self.assertEqual([n['text'] for n in store.load_notes()['s']],['two'])

    def test_stop_defers_to_attached_terminal_without_popping(self):
        store.add_note('s','one',True)
        pt = term_vt.Pty(pid=0, fd=-1, screen=term_vt.Screen(80, 24))
        rule = '─' * 80
        pt.screen.feed(('\x1b[15;1H' + rule + '\x1b[16;1H❯ \x1b[19;1H' + rule + '\x1b[16;3H').encode())
        with mock.patch.object(server,'_attached_pty',return_value=pt):
            run=self.hook()
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(run.stdout.strip(),'')
        self.assertEqual([n['text'] for n in store.load_notes()['s']],['one'])

    def test_stop_drains_notes_terminal_cannot_type(self):
        pt = term_vt.Pty(pid=0, fd=-1, screen=term_vt.Screen(80, 24))
        rule = '─' * 80
        pt.screen.feed(('\x1b[15;1H' + rule + '\x1b[16;1H❯ \x1b[19;1H' + rule + '\x1b[16;3H').encode())
        for text in ('x' * 120, 'café'):
            store.add_note('s',text,True)
            with mock.patch.object(server,'_attached_pty',return_value=pt):
                run=self.hook()
            self.assertEqual(run.returncode,0,run.stderr)
            self.assertEqual(json.loads(run.stdout)['reason'],util.TRACKER_LINE_PREFIX+text)

    def test_stop_drains_note_for_attach_pane(self):
        pt = term_vt.Pty(pid=0, fd=-1, screen=term_vt.Screen(80, 24))
        rule = '─' * 80
        pt.screen.feed(('\x1b[15;1H' + rule + '\x1b[16;1H❯ \x1b[19;1H' + rule + '\x1b[16;3H').encode())
        pt.attach_short = 'abc123'
        store.add_note('s', 'short', True)
        with mock.patch.object(server, '_attached_pty', return_value=pt):
            run = self.hook()
        self.assertEqual(json.loads(run.stdout)['reason'], util.TRACKER_LINE_PREFIX + 'short')

    def test_worker_enter_does_not_drain_another_note(self):
        store.add_note('s', 'one', True); store.add_note('s', 'two', True)
        store.claim_next_note('s', 'token', 1)
        store.mark_sending('s', 'token', 2, 0, 'turn')
        conn = http.client.HTTPConnection('127.0.0.1', self.srv.server_address[1])
        try:
            conn.request('POST', '/api/notes/next', json.dumps({'session':'s', 'event':'UserPromptSubmit'}),
                         {'Content-Type':'application/json'})
            result = json.loads(conn.getresponse().read())
        finally:
            conn.close()
        self.assertIsNone(result['note'])
        self.assertEqual([n['text'] for n in store.load_notes()['s']], ['one', 'two'])

    def test_remaining_count_is_taken_with_the_atomic_pop(self):
        store.add_note('s','one',True); store.add_note('s','two',True)
        with mock.patch.object(server,'_attached_pty',return_value=None), \
             mock.patch.object(store,'load_notes',side_effect=AssertionError('unexpected second notes read')):
            run=self.hook()
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(json.loads(run.stdout)['reason'],util.TRACKER_LINE_PREFIX+'one (1 more queued)')
