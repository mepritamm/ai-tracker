"""Turn-end hook ownership and remaining-queue checks."""
import json, os, subprocess, sys, tempfile, threading, unittest
from unittest import mock
from aitracker import config, server, store, util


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
        with mock.patch.object(server,'_attached_pty',return_value=object()):
            run=self.hook()
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(run.stdout.strip(),'')
        self.assertEqual([n['text'] for n in store.load_notes()['s']],['one'])
    def test_remaining_count_is_taken_with_the_atomic_pop(self):
        store.add_note('s','one',True); store.add_note('s','two',True)
        with mock.patch.object(server,'_attached_pty',return_value=None), \
             mock.patch.object(store,'load_notes',side_effect=AssertionError('unexpected second notes read')):
            run=self.hook()
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(json.loads(run.stdout)['reason'],util.TRACKER_LINE_PREFIX+'one (1 more queued)')
