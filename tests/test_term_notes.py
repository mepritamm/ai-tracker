"""Locked note claims shared by terminal delivery and the hook drain."""
import ast
import json
import os
import select
import subprocess
import sys
import tty
import tempfile
import threading
import time
import unittest
from unittest import mock

from aitracker import config, store, term_vt


class TestNoteClaims(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = mock.patch.object(config, "NOTES_FILE", os.path.join(self.tmp.name, "notes.json"))
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_claim_then_drain_skips_claimed(self):
        store.add_note("s", "one", pushed=True)
        self.assertEqual(store.claim_next_note("s", "token", 1000), "one")
        self.assertIsNone(store.pop_next_note("s", 1001))
        store.release_claim("s", "token")
        self.assertEqual(store.pop_next_note("s", 1002), "one")

    def test_stale_claim_is_reclaimable(self):
        store.add_note("s", "one", pushed=True)
        store.claim_next_note("s", "old", 1000)
        self.assertEqual(store.claim_next_note("s", "new", 1001 + store.CLAIM_TTL), "one")
        self.assertFalse(store.finish_claim("s", "old", True, 1002 + store.CLAIM_TTL))

    def test_finish_claim_delivered_pops_by_token(self):
        for text in ("one", "two"):
            store.add_note("s", text, pushed=True)
        store.claim_next_note("s", "token", 1000)
        store.add_note("s", "three", pushed=True)
        self.assertTrue(store.finish_claim("s", "token", True, 1001))
        self.assertEqual([n["text"] for n in store.load_notes()["s"]], ["two", "three"])

    def test_finish_claim_unconfirmed_unpushes(self):
        store.add_note("s", "one", pushed=True)
        store.claim_next_note("s", "token", 1000)
        self.assertTrue(store.finish_claim("s", "token", False, 1001))
        n = store.load_notes()["s"][0]
        self.assertFalse(n["pushed"])
        self.assertEqual(n["unconfirmed"], 1001)
        self.assertIsNone(store.claim_next_note("s", "other", 1002))

    def test_concurrent_claim_and_drain_never_return_same_note(self):
        for i in range(20):
            sid = "s%d" % i
            store.add_note(sid, "one", pushed=True)
            barrier = threading.Barrier(2)
            result = []
            def run(fn):
                barrier.wait()
                result.append(fn())
            a = threading.Thread(target=run, args=(lambda: store.claim_next_note(sid, "token", 1000),))
            b = threading.Thread(target=run, args=(lambda: store.pop_next_note(sid, 1000),))
            a.start(); b.start(); a.join(); b.join()
            self.assertEqual(sorted(result, key=lambda x: x is None), ["one", None])

    def test_toggle_clears_unconfirmed_and_claim(self):
        store.add_note("s", "one", pushed=True)
        store.claim_next_note("s", "token", 1000)
        store.finish_claim("s", "token", False, 1001)
        stack, err = store.toggle_note_pushed("s", 0, "one", False)
        self.assertIsNone(err)
        self.assertEqual([(n['text'], n['pushed']) for n in stack], [('one', True)])

    def test_note_ids_minted_and_migrated(self):
        store.save_notes({'s': ['a', {'text': 'b', 'pushed': False},
                               {'id': 'abcdef012345', 'text': 'c'},
                               {'id': 'abcdef012345', 'text': 'd'}]})
        before = store.load_notes()['s']
        self.assertEqual([n['id'] for n in before], ['i0', 'i1', 'abcdef012345', 'i3'])
        self.assertIsNone(store.claim_next_note('s', 'token', 1))
        after = store.load_notes()['s']
        ids = [n['id'] for n in after]
        self.assertEqual(len(set(ids)), 4)
        self.assertTrue(all(store.NOTE_ID_RE.fullmatch(i) and len(i) == 12 for i in ids))
        self.assertEqual(ids, [n['id'] for n in store.load_notes()['s']])

    def test_edit_by_id_with_duplicate_texts(self):
        a = store.add_note('s', 'x', True)[0]['id']
        b = store.add_note('s', 'x', True)[1]['id']
        self.assertEqual(store.pop_next_note('s', 1), 'x')
        stack, err = store.delete_note('s', note_id=a)
        self.assertEqual(err, 'changed')
        self.assertEqual(stack[0]['id'], b)
        stack, err = store.delete_note('s', note_id=b)
        self.assertEqual((stack, err), ([], None))

    def test_requeue_defeats_stale_late_confirm(self):
        note_id = store.add_note('s', 'x', True)[0]['id']
        store.claim_next_note('s', 't', 1)
        store.mark_sending('s', 't', 2, 10, 'turn')
        store.finish_claim('s', 't', False, 3)
        stack, err = store.toggle_note_pushed('s', note_id=note_id)
        self.assertIsNone(err)
        self.assertTrue(stack[0]['pushed'])
        self.assertFalse(any(k in stack[0] for k in ('unconfirmed', 'sent_size', 'turn')))
        self.assertFalse(store.confirm_unconfirmed('s', note_id, 3))
        self.assertEqual(len(store.load_notes()['s']), 1)

    def test_confirm_unconfirmed_cas(self):
        a = store.add_note('s', 'x', True)[0]['id']
        b = store.add_note('s', 'x', True)[1]['id']
        store.claim_next_note('s', 't', 1)
        store.finish_claim('s', 't', False, 2)
        self.assertFalse(store.confirm_unconfirmed('s', 'aaaaaaaaaaaa', 2))
        self.assertFalse(store.confirm_unconfirmed('s', a, 1))
        self.assertTrue(store.confirm_unconfirmed('s', a, 2))
        self.assertFalse(store.confirm_unconfirmed('s', a, 2))
        self.assertEqual(store.load_notes()['s'][0]['id'], b)

    def test_sending_never_reclaimable_or_cancellable(self):
        note_id = store.add_note('s', 'x', True)[0]['id']
        store.claim_next_note('s', 't', 1)
        self.assertTrue(store.mark_sending('s', 't', 2, 10, 'turn'))
        self.assertIsNone(store.claim_next_note('s', 'u', 2 + 10 * store.CLAIM_TTL))
        self.assertIsNone(store.pop_next_note('s', 2 + 10 * store.CLAIM_TTL))
        for edit in (store.toggle_note_pushed, store.delete_note):
            self.assertEqual(edit('s', 0)[1], 'typing')
            self.assertEqual(edit('s', note_id=note_id)[1], 'typing')

    def test_release_refused_while_sending(self):
        store.add_note('s', 'x', True)
        store.claim_next_note('s', 't', 1)
        store.mark_sending('s', 't', 2, 10, 'turn')
        self.assertFalse(store.release_claim('s', 't'))
        self.assertIn('sending', store.load_notes()['s'][0])

    def test_sweep_skips_live_tokens_then_restart(self):
        for sid in ('a', 'b'):
            store.add_note(sid, 'x', True)
            store.claim_next_note(sid, sid, 1)
            store.mark_sending(sid, sid, 2, 10, 'turn')
        self.assertEqual([sid for sid, _ in store.sweep_sending(3, {'a'})], ['b'])
        self.assertEqual([sid for sid, _ in store.sweep_sending(4)], ['a'])
        self.assertFalse(store.finish_claim('a', 'a', True, 5))
        self.assertEqual(store.load_notes()['a'][0]['unconfirmed'], 4)

    def test_orphaned_sending_is_unconfirmed_not_requeued(self):
        note_id = store.add_note('s', 'x', True)[0]['id']
        store.claim_next_note('s', 't', 1)
        store.mark_sending('s', 't', 2, 10, 'turn')
        self.assertEqual([sid for sid, _ in store.sweep_sending(3)], ['s'])
        note = store.load_notes()['s'][0]
        self.assertEqual((note['id'], note['pushed'], note['unconfirmed'], note['sent_size'], note['turn']),
                         (note_id, False, 3, 10, 'turn'))
        self.assertIsNone(store.claim_next_note('s', 'new', 1000))
        self.assertIsNone(store.pop_next_note('s', 1000))

    def test_stalled_worker_cas_fails_after_reclaim(self):
        store.add_note('s', 'x', True)
        store.claim_next_note('s', 'old', 1)
        store.claim_next_note('s', 'new', 2 + store.CLAIM_TTL)
        self.assertFalse(store.mark_sending('s', 'old', 3 + store.CLAIM_TTL, 0, ''))

    def test_unmark_unsent_requeues_and_stale_token_cannot_unmark(self):
        note_id = store.add_note('s', 'x', True)[0]['id']
        self.assertEqual(store.claim_next_note('s', 'old', 1), 'x')
        self.assertTrue(store.mark_sending('s', 'old', 2, 10, 'u'))
        self.assertFalse(store.unmark_sending('s', 'stale'))
        marked = store.load_notes()['s'][0]
        self.assertEqual((marked['id'], marked['claim'], marked['sending']), (note_id, 'old', 2))
        self.assertTrue(store.unmark_sending('s', 'old'))
        unmarked = store.load_notes()['s'][0]
        self.assertEqual((unmarked['id'], unmarked['text'], unmarked['pushed']), (note_id, 'x', True))
        for key in ('claim', 'claimed_at', 'sending', 'sent_size', 'turn', 'unconfirmed'):
            self.assertNotIn(key, unmarked)
        self.assertEqual(store.claim_next_note('s', 'new', 3), 'x')
        self.assertTrue(store.mark_sending('s', 'new', 4, 20, 'v'))
        self.assertFalse(store.unmark_sending('s', 'old'))
        self.assertEqual(store.load_notes()['s'][0]['claim'], 'new')

    def test_claim_refuses_second_note_same_session_turn(self):
        store.add_note('s', 'one', True)
        store.add_note('s', 'two', True)
        self.assertEqual(store.claim_next_note('s', 't1', 1, turn='u'), 'one')
        self.assertIsNone(store.claim_next_note('s', 't2', 2, turn='u'))
        self.assertTrue(store.mark_sending('s', 't1', 3, 10, 'u'))
        self.assertIsNone(store.claim_next_note('s', 't2', 4, turn='u'))
        self.assertTrue(store.finish_claim('s', 't1', False, 5))
        self.assertIsNone(store.claim_next_note('s', 't2', 6, turn='u'))
        self.assertEqual(store.claim_next_note('s', 't2', 6, turn='v'), 'two')
        store.add_note('legacy', 'one', True)
        store.add_note('legacy', 'two', True)
        self.assertEqual(store.claim_next_note('legacy', 'a', 1), 'one')
        self.assertEqual(store.claim_next_note('legacy', 'b', 2), 'two')

    def test_claim_rejects_stale_sending_for_any_turn(self):
        store.add_note('s', 'one', True)
        store.add_note('s', 'two', True)
        store.claim_next_note('s', 't1', 1, turn='u')
        store.mark_sending('s', 't1', 2, 10, 'u')
        self.assertIsNone(store.claim_next_note('s', 't2', 2 + 10 * store.CLAIM_TTL, turn='v'))

    def test_claim_rejects_unconfirmed_same_turn(self):
        store.add_note('s', 'one', True)
        store.add_note('s', 'two', True)
        store.claim_next_note('s', 't1', 1, turn='u')
        store.mark_sending('s', 't1', 2, 10, 'u')
        store.finish_claim('s', 't1', False, 3)
        self.assertIsNone(store.claim_next_note('s', 't2', 4, turn='u'))
        self.assertEqual(store.claim_next_note('s', 't2', 4, turn='v'), 'two')

    def test_claim_only_now_skips_regular_notes(self):
        store.save_notes({'s': [{'id': 'aaaaaaaaaaaa', 'text': 'one', 'pushed': True},
                                {'id': 'bbbbbbbbbbbb', 'text': 'two', 'pushed': True, 'now': True}]})
        self.assertEqual(store.claim_next_note('s', 't', 1, turn='u', only_now=True), 'two')
        self.assertEqual(store.load_notes()['s'][0]['text'], 'one')

    def test_cancel_of_claimed_unsent_note_wins(self):
        note_id = store.add_note('s', 'x', True)[0]['id']
        store.claim_next_note('s', 't', 1)
        self.assertIsNone(store.toggle_note_pushed('s', note_id=note_id)[1])
        self.assertFalse(store.mark_sending('s', 't', 2, 0, ''))


class TestNoteWriter(unittest.TestCase):
    """Note delivery's write-ahead and PTY identity contract, on a real raw PTY."""

    def setUp(self):
        self.master, self.slave = os.openpty()
        tty.setraw(self.slave)
        self.pt = term_vt.Pty(pid=42, fd=self.master, screen=term_vt.Screen(80, 24))
        self.pt.session = 's'
        self.frame('')
        self.mark = mock.Mock(return_value=True)
        self.unmark = mock.Mock()
        self.snap = term_vt.input_snapshot(self.pt)

    def tearDown(self):
        if self.pt.fd >= 0:
            self.pt.finish()
        os.close(self.slave)

    def frame(self, text=None):
        with self.pt.lock:
            if text is None:
                self.pt.screen.feed(b'\x1b[2J\x1b[Hdialog')
            else:
                cursor = 3 if text.startswith('\x1b') else 3 + len(text)
                rule = '─' * self.pt.screen.cols
                self.pt.screen.feed(('\x1b[2J\x1b[15;1H' + rule + '\x1b[16;1H❯ ' + text
                                     + '\x1b[19;1H' + rule + '\x1b[16;%dH' % cursor).encode())

    def received(self):
        out = b''
        while select.select([self.slave], [], [], .02)[0]:
            chunk = os.read(self.slave, 8192)
            if not chunk:
                break
            out += chunk
        return out

    def run_note(self, sleep=None, gate=None):
        def default_sleep(delay):
            self.frame('[ai-tracker note] hello' if delay == term_vt.INJECT_KEY_GAP else '')
        with mock.patch.object(term_vt, '_fg_claude_ident', return_value=(42, 42)), \
             mock.patch.object(term_vt, '_note_target_ok', side_effect=gate or (lambda *a: True)), \
             mock.patch.object(term_vt.time, 'sleep', side_effect=sleep or default_sleep):
            return term_vt.type_note(self.pt, 's', '[ai-tracker note] hello', self.snap, self.mark, self.unmark)

    def test_captured_empty_box_is_empty(self):
        path = os.path.join(os.path.dirname(__file__), 'fixtures', 'claude-empty-input-box.json')
        with open(path, encoding='utf-8') as f:
            capture = json.load(f)
        screen = term_vt.Screen(100, 30)
        for r, data in enumerate(capture['rows'], start=25):
            screen.grid[r] = [(c, '') for c in data['text']]
            for col, ch, code in data['styles']:
                screen.grid[r][col] = (ch, code)
        screen.cur_r, screen.cur_c = 26, capture['cursor'][1]
        self.assertEqual(term_vt._input_box_text(screen), '')

    def test_unsafe_input_boxes_never_receive_note(self):
        rule = '─' * 80
        cases = {
            'dash continuation': (rule, '❯ ', '────', rule, (16, 2)),
            'embedded dashes': (rule, '❯ ', 'a ──── b', rule, (16, 2)),
            'full rule continuation': (rule, '❯ ', rule, rule, (16, 2)),
            'dim draft': (rule, '❯ \x1b[2mdraft\x1b[0m', '', rule, (16, 2)),
            'missing lower': (rule, '❯ ', '', '', (16, 2)),
            'noncontiguous upper': ('a─b─c─d─', '❯ ', '', rule, (16, 2)),
            'mismatched lower': (rule, '❯ ', '', '─' * 79, (16, 2)),
            'noncontiguous lower': (rule, '❯ ', '', '─' * 38 + ' ' + '─' * 41, (16, 2)),
            'plain placeholder': (rule, '❯ Try "x"', '', rule, (16, 9)),
            'truecolor placeholder': (rule, '❯ \x1b[38;2;20;20;20mTry "x"\x1b[0m', '', rule, (16, 2)),
            'dim placeholder with moved cursor': (rule, '❯ \x1b[2mTry "x"\x1b[0m', '', rule, (16, 9)),
            'grey placeholder': (rule, '❯ \x1b[90mTry "x"\x1b[0m', '', rule, (16, 2)),
            'cursor moved': (rule, '❯ ', '', rule, (16, 3)),
        }
        for name, (upper, prompt, continuation, lower, cursor) in cases.items():
            with self.subTest(name=name):
                with self.pt.lock:
                    self.pt.screen.feed(('\x1b[2J\x1b[15;1H' + upper + '\x1b[16;1H' + prompt
                                         + '\x1b[17;1H' + continuation + '\x1b[19;1H' + lower
                                         + '\x1b[%d;%dH' % (cursor[0], cursor[1] + 1)).encode())
                self.snap = term_vt.input_snapshot(self.pt)
                self.assertNotEqual(term_vt._input_box_text(self.pt.screen), '')
                result = self.run_note()
                self.assertFalse(result['sent'])
                self.assertEqual(self.received(), b'')

    def test_nested_prompt_frame_is_ambiguous(self):
        rule = '─' * 80
        for upper in (4, 14):
            with self.subTest(upper=upper):
                with self.pt.lock:
                    self.pt.screen.feed(('\x1b[2J\x1b[%d;1H' % upper + rule
                                         + '\x1b[%d;1H❯ draft' % (upper + 1)
                                         + '\x1b[16;1H' + rule + '\x1b[17;1H❯ '
                                         + '\x1b[19;1H' + rule + '\x1b[17;3H').encode())
                self.snap = term_vt.input_snapshot(self.pt)
                self.assertNotEqual(term_vt._input_box_text(self.pt.screen), '')
                self.assertFalse(self.run_note()['sent'])
                self.assertEqual(self.received(), b'')

    def test_nested_different_width_prompt_frame_is_ambiguous(self):
        wide, narrow = '─' * 80, '─' * 40
        with self.pt.lock:
            self.pt.screen.feed(('\x1b[2J\x1b[4;1H' + narrow + '\x1b[5;1H❯ draft'
                                 + '\x1b[16;1H' + wide + '\x1b[17;1H❯ '
                                 + '\x1b[19;1H' + wide + '\x1b[20;1H' + narrow
                                 + '\x1b[17;3H').encode())
        self.snap = term_vt.input_snapshot(self.pt)
        self.assertNotEqual(term_vt._input_box_text(self.pt.screen), '')
        self.assertFalse(self.run_note()['sent'])
        self.assertEqual(self.received(), b'')

    def test_pre_enter_mismatch_sends_no_carriage_return(self):
        rule = '─' * 80
        def frame(text):
            with self.pt.lock:
                self.pt.screen.feed(('\x1b[2J\x1b[15;1H' + rule + '\x1b[16;1H❯ ' + text
                                     + '\x1b[19;1H' + rule + '\x1b[16;%dH' % (3 + len(text))).encode())
        frame('')
        self.snap = term_vt.input_snapshot(self.pt)
        result = self.run_note(sleep=lambda delay: frame('different'))
        self.assertTrue(result['sent'])
        self.assertFalse(result['submitted'])
        self.assertEqual(self.received(), b'[ai-tracker note] hello')

    def test_unverifiable_line_never_typed(self):
        for line in ('note café', 'note 🚀', 'note\nsecond line', 'x' * 90):
            with self.subTest(line=line):
                self.frame('')
                self.snap = term_vt.input_snapshot(self.pt)
                with mock.patch.object(term_vt, '_fg_claude_ident', return_value=(42, 42)), \
                     mock.patch.object(term_vt, '_note_target_ok', return_value=True):
                    result = term_vt.type_note(self.pt, 's', line, self.snap, self.mark, self.unmark)
                self.assertFalse(result['sent'])
                self.assertIn("can't verify on screen", result['reason'])
                self.assertEqual(self.received(), b'')
        self.frame('')
        with self.pt.lock:
            self.pt.screen.feed(('\x1b[15;1H\x1b[2K──────\x1b[19;1H\x1b[2K──────'
                                 '\x1b[16;3H').encode())
        self.snap = term_vt.input_snapshot(self.pt)
        result = self.run_note()
        self.assertFalse(result['sent'])
        self.assertIn("can't verify on screen", result['reason'])
        self.assertEqual(self.received(), b'')

    def test_input_box_text(self):  # plan 9
        self.assertEqual(term_vt._input_box_text(self.pt.screen), '')
        self.frame('hello')
        self.assertEqual(term_vt._input_box_text(self.pt.screen), 'hello')
        self.frame('\x1b[2mTry "x"\x1b[0m')
        self.assertEqual(term_vt._input_box_text(self.pt.screen), '')
        self.frame(None)
        self.assertIsNone(term_vt._input_box_text(self.pt.screen))

    def test_multiline_draft_below_empty_first_prompt_row_is_not_submitted(self):
        with self.pt.lock:
            self.pt.screen.feed('\x1b[17;1Hsecond line'.encode())
        self.snap = term_vt.input_snapshot(self.pt)
        r = self.run_note()
        self.assertEqual((r['sent'], r['reason']), (False, 'draft in the input box'))
        self.assertEqual(self.received(), b'')
        self.unmark.assert_called_once()

    def test_status_below_bottom_rule_is_not_draft(self):
        with self.pt.lock:
            self.pt.screen.feed('\x1b[20;1Hstatus\x1b[16;3H'.encode())
        self.assertEqual(term_vt._input_box_text(self.pt.screen), '')

    def test_type_note_aborts_on_keystroke_after_snapshot(self):  # 22
        self.assertTrue(term_vt._user_write(self.pt, b'x'))
        r = self.run_note()
        self.assertEqual((r['sent'], r['reason']), (False, 'you typed in it'))
        self.assertEqual(self.received(), b'x')
        self.unmark.assert_called_once()

    def test_type_note_aborts_on_body_output_change(self):
        with self.pt.lock:
            self.pt.screen.feed(b'\x1b[1;1Hnew output')
        r = self.run_note()
        self.assertEqual((r['sent'], r['reason']), (False, 'terminal output changed'))
        self.assertEqual(self.received(), b'')
        self.unmark.assert_called_once()

    def test_type_note_aborts_on_dialog_after_snapshot(self):  # 23
        self.frame(None)
        # Isolate the box test, rather than the earlier output-version guard.
        self.snap = term_vt.input_snapshot(self.pt)
        r = self.run_note()
        self.assertEqual((r['sent'], r['reason']), (False, 'no input box on screen'))
        self.assertEqual(self.received(), b'')
        self.unmark.assert_called_once()

    def test_keystroke_during_note_lands_after_submit(self):  # 24
        worker = []
        started, written = threading.Event(), threading.Event()
        def write_key():
            started.set()
            term_vt._user_write(self.pt, b'y')
            written.set()
        def sleep(delay):
            if delay == term_vt.INJECT_KEY_GAP:
                self.frame('[ai-tracker note] hello')
                t = threading.Thread(target=write_key)
                worker.append(t); t.start()
                self.assertTrue(started.wait(3))
                self.assertFalse(written.wait(.05), 'key bypassed note lock')
            else:
                self.frame('')
        r = self.run_note(sleep=sleep)
        worker[0].join(3)
        self.assertFalse(worker[0].is_alive())
        self.assertTrue(r['submitted'])
        self.assertEqual(self.received(), b'[ai-tracker note] hello\ry')
        self.unmark.assert_not_called()

    def test_no_cr_when_box_gone_before_submit(self):  # 25
        r = self.run_note(sleep=lambda delay: self.frame(None))
        self.assertTrue(r['sent']); self.assertFalse(r['submitted'])
        self.assertEqual(self.received(), b'[ai-tracker note] hello')
        self.unmark.assert_not_called()

    def test_type_note_swap_waits_for_input_lock(self):  # 46
        new, peer = os.openpty()
        tty.setraw(peer)
        entered, finished = threading.Event(), threading.Event()
        results, writes = [], []
        real_write = os.write
        def write(fd, data):
            writes.append((fd, bytes(data)))
            return real_write(fd, data)
        def swap():
            entered.set()
            results.append(term_vt._install_child(self.pt, 77, new, term_vt.Screen(), 'new'))
            finished.set()
        def sleep(delay):
            if delay == term_vt.INJECT_KEY_GAP:
                self.frame('[ai-tracker note] hello')
                t = threading.Thread(target=swap)
                threads.append(t); t.start()
                self.assertTrue(entered.wait(3))
                self.assertFalse(finished.wait(.05))
            else:
                self.frame('')
        threads = []
        try:
            with mock.patch.object(term_vt.os, 'write', side_effect=write):
                r = self.run_note(sleep=sleep)
            threads[0].join(3)
            self.assertEqual(results, [True])
            self.assertTrue(r['submitted'])
            self.assertEqual(writes, [(self.master, b'[ai-tracker note] hello'), (self.master, b'\r')])
            self.assertEqual(self.pt.fd, new)
            self.assertEqual(self.pt.write_gen, 1)
            self.assertFalse(select.select([peer], [], [], .02)[0])
        finally:
            if threads: threads[0].join(3)
            os.close(peer)

    def test_finish_waits_for_note_input_lock(self):  # 49
        started, finished = threading.Event(), threading.Event()
        threads = []
        def finish():
            started.set(); self.pt.finish(); finished.set()
        def sleep(delay):
            if delay == term_vt.INJECT_KEY_GAP:
                self.frame('[ai-tracker note] hello')
                t = threading.Thread(target=finish); threads.append(t); t.start()
                self.assertTrue(started.wait(3))
                self.assertFalse(finished.wait(.05))
                os.fstat(self.master)
            else:
                self.frame('')
        self.pt.pid = 0
        r = self.run_note(sleep=sleep)
        threads[0].join(3)
        self.assertTrue(r['submitted'])
        self.assertTrue(finished.is_set())
        self.assertEqual(self.pt.fd, -1)
        self.assertEqual(self.pt.write_gen, 1)
        self.assertFalse(term_vt._user_write(self.pt, b'x'))

    def test_note_refuses_retarget_after_text(self):  # 47
        def sleep(delay):
            self.frame('[ai-tracker note] hello')
            with term_vt._LOCK:
                term_vt._retarget(self.pt)
        with mock.patch.object(term_vt, '_fg_claude_ident', return_value=(42, 42)), \
             mock.patch.object(term_vt, '_claude_alive_in', return_value=True), \
             mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=42), \
             mock.patch.object(term_vt.time, 'sleep', side_effect=sleep):
            r = term_vt.type_note(self.pt, 's', '[ai-tracker note] hello', self.snap, self.mark, self.unmark)
        self.assertEqual((r['sent'], r['submitted']), (True, False))
        self.assertNotIn(b'\r', self.received())

    def test_claude_exit_between_checks_sends_no_enter(self):  # 48
        with mock.patch.object(term_vt, '_fg_claude_ident', return_value=(42, 42)), \
             mock.patch.object(term_vt, '_claude_alive_in', side_effect=[True, False, False]), \
             mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=42), \
             mock.patch.object(term_vt, '_foreground_is_claude', return_value=True), \
             mock.patch.object(term_vt.time, 'sleep', side_effect=lambda delay: self.frame('[ai-tracker note] hello')):
            r = term_vt.type_note(self.pt, 's', '[ai-tracker note] hello', self.snap, self.mark, self.unmark)
        self.assertEqual((r['sent'], r['submitted']), (True, False))
        self.assertNotIn(b'\r', self.received())
        self.assertIn('Claude exited', self.pt.notices[-1]['text'])

    def test_wrapper_keeps_pgid_after_claude_exit_no_write(self):  # 52
        for phase in ('before text', 'before enter'):
            with self.subTest(phase=phase):
                self.frame(''); self.snap = term_vt.input_snapshot(self.pt)
                child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
                                         start_new_session=True)
                try:
                    real_gate = term_vt._note_target_ok
                    count = [0]
                    def gate(*args):
                        count[0] += 1
                        if (phase == 'before text' and count[0] == 1) or (phase == 'before enter' and count[0] == 2):
                            child.kill(); child.wait(timeout=3)
                        return real_gate(*args)
                    def sleep(delay): self.frame('[ai-tracker note] hello')
                    with mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=child.pid), \
                         mock.patch.object(term_vt, '_claude_in_pgid', return_value=child.pid), \
                         mock.patch.object(term_vt, '_note_target_ok', side_effect=gate), \
                         mock.patch.object(term_vt.time, 'sleep', side_effect=sleep):
                        r = term_vt.type_note(self.pt, 's', '[ai-tracker note] hello', self.snap, self.mark, self.unmark)
                    self.assertEqual(r['sent'], phase == 'before enter')
                    self.assertFalse(r['submitted'])
                    output = self.received()
                    self.assertEqual(output, b'[ai-tracker note] hello' if r['sent'] else b'')
                    if r['sent']: self.assertIn('Claude exited', self.pt.notices[-1]['text'])
                finally:
                    if child.poll() is None:
                        child.kill(); child.wait(timeout=3)

    def test_foreground_switch_between_reads_blesses_no_note(self):  # 53
        with mock.patch.object(term_vt.os, 'tcgetpgrp', side_effect=[42, 99]), \
             mock.patch.object(term_vt, '_claude_in_pgid', return_value=42), \
             mock.patch.object(term_vt, '_claude_alive_in', return_value=True):
            r = term_vt.type_note(self.pt, 's', '[ai-tracker note] hello', self.snap, self.mark, self.unmark)
        self.assertEqual((r['sent'], r['reason']), (False, 'claude not in foreground'))
        self.assertEqual(self.received(), b'')
        self.unmark.assert_called_once()

    def test_note_path_never_reads_fg_cache(self):  # 54, 55
        class ForbiddenCache(dict):
            def get(self, *args): raise AssertionError('foreground cache read')
        def sleep(delay):
            self.frame('[ai-tracker note] hello' if delay == term_vt.INJECT_KEY_GAP else '')
        with mock.patch.object(term_vt, '_FG_CACHE', ForbiddenCache()), \
             mock.patch.object(term_vt, '_fg_claude_pid', side_effect=AssertionError('cached')), \
             mock.patch.object(term_vt, '_foreground_is_claude', side_effect=AssertionError('cached')), \
             mock.patch.object(term_vt, '_claude_in_pgid', return_value=42), \
             mock.patch.object(term_vt, '_claude_alive_in', return_value=True), \
             mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=42), \
             mock.patch.object(term_vt.time, 'sleep', side_effect=sleep):
            r = term_vt.type_note(self.pt, 's', '[ai-tracker note] hello', self.snap, self.mark, self.unmark)
        self.assertTrue(r['submitted'])
        self.assertEqual(self.received(), b'[ai-tracker note] hello\r')

    def test_failed_first_write_keeps_claim_marked(self):
        with mock.patch.object(term_vt.os, 'write', side_effect=OSError('failed')):
            r = self.run_note()
        self.assertTrue(r['sent']); self.assertFalse(r['submitted'])
        self.unmark.assert_not_called()

    def test_note_short_write_rechecks_target(self):
        real = os.write
        calls = []
        def short(fd, data):
            calls.append(bytes(data))
            return real(fd, data[:1])
        with mock.patch.object(term_vt.os, 'write', side_effect=short):
            r = self.run_note(gate=mock.Mock(side_effect=[True, False]))
        self.assertTrue(r['sent']); self.assertFalse(r['submitted'])
        self.assertEqual(self.received(), b'[')
        self.unmark.assert_not_called()

    def test_finish_parks_pinned_fd_until_writer_unpins(self):  # 56
        checked, resume = threading.Event(), threading.Event()
        written, unpin = threading.Event(), threading.Event()
        real_write = os.write
        def delayed_write(fd, data):
            n = real_write(fd, data)
            if fd == self.master:
                written.set()
                if not unpin.wait(3):
                    raise OSError("test timeout")
            return n
        def gate(*args):
            if not checked.is_set():
                checked.set(); self.assertTrue(resume.wait(3)); return True
            return False
        result, pipes = [], []
        try:
            with mock.patch.object(term_vt, 'INPUT_LOCK_WAIT', .05), \
                 mock.patch.object(term_vt.os, 'write', side_effect=delayed_write):
                t = threading.Thread(target=lambda: result.append(self.run_note(gate=gate)))
                t.start(); self.assertTrue(checked.wait(3))
                self.pt.pid = 0
                self.pt.finish()
                self.assertIn(self.master, self.pt.fd_parked)
                os.fstat(self.master)
                for _ in range(8): pipes.extend(os.pipe())
                self.assertNotIn(self.master, pipes)
                resume.set(); self.assertTrue(written.wait(3))
                self.assertEqual(self.received(), b'[ai-tracker note] hello')
                unpin.set(); t.join(3)
                self.assertFalse(t.is_alive())
                self.assertFalse(result[0]['submitted'])
                self.assertFalse(self.pt.fd_parked)
                with self.assertRaises(OSError): os.fstat(self.master)
        finally:
            resume.set(); unpin.set()
            if 't' in locals(): t.join(3)
            for fd in pipes: os.close(fd)

    def test_notes_flock_never_held_under_input_lock(self):  # 60
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(config, 'NOTES_FILE', os.path.join(tmp, 'notes.json')):
            seen, orig = [], store._lock_fh
            def flock(fh, acquire):
                if acquire: seen.append(self.pt.input_lock.locked())
                return orig(fh, acquire)
            def prepare():
                store.save_notes({'s': [{'text': 'x', 'pushed': True}]})
                store.claim_next_note('s', 't', 1)
            def mark(): return store.mark_sending('s', 't', 2, 0, 'turn')
            def unmark(): return store.unmark_sending('s', 't')
            self.mark, self.unmark = mark, unmark
            for mode in ('send', 'draft', 'timeout'):
                prepare(); self.frame('x' if mode == 'draft' else '')
                self.snap = term_vt.input_snapshot(self.pt)
                seen.clear()
                old_lock = self.pt.input_lock
                if mode == 'timeout':
                    self.pt.input_lock = mock.Mock()
                    self.pt.input_lock.acquire.return_value = False
                    self.pt.input_lock.locked.return_value = False
                try:
                    with mock.patch.object(store, '_lock_fh', side_effect=flock), \
                         mock.patch.object(term_vt, 'INPUT_LOCK_WAIT', .01):
                        r = self.run_note()
                    self.assertTrue(seen)
                    self.assertEqual(seen, [False] * len(seen), mode)
                    self.assertEqual(r['sent'], mode == 'send')
                finally:
                    self.pt.input_lock = old_lock

    def test_park_decided_by_pins_not_lock(self):  # 57
        for release_after_timeout in (False, True):
            with self.subTest(release_after_timeout=release_after_timeout):
                master, peer = os.openpty()
                pane = term_vt.Pty(pid=0, fd=master)
                original_retarget = term_vt._retarget
                try:
                    if release_after_timeout:
                        pane.input_lock.acquire()
                        with term_vt._LOCK: term_vt._pin_fd(pane)
                    def retarget(pt):
                        if release_after_timeout:
                            term_vt._unpin_fd(pt, master)
                            pt.input_lock.release()
                        original_retarget(pt)
                    with mock.patch.object(term_vt, 'INPUT_LOCK_WAIT', .01), \
                         mock.patch.object(term_vt, '_retarget', side_effect=retarget):
                        pane.finish()
                    self.assertFalse(pane.fd_parked)
                    with self.assertRaises(OSError): os.fstat(master)
                finally:
                    if pane.input_lock.locked(): pane.input_lock.release()
                    try: os.close(master)
                    except OSError: pass
                    os.close(peer)

    def test_fd_close_and_write_sites(self):  # 58
        with open(term_vt.__file__, encoding='utf-8') as f:
            tree = ast.parse(f.read())
        methods = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                methods[node.name] = node
        close_sites, attr_writes, park_sites = set(), set(), set()
        for name, method in methods.items():
            for node in ast.walk(method):
                if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                    continue
                if isinstance(node.func.value, ast.Name) and node.func.value.id == 'os':
                    if node.func.attr == 'close': close_sites.add(name)
                    if node.func.attr == 'write' and node.args and isinstance(node.args[0], ast.Attribute) and node.args[0].attr == 'fd':
                        attr_writes.add(name)
                if isinstance(node.func.value, ast.Attribute) and node.func.value.attr == 'fd_parked':
                    park_sites.add(name)
        self.assertEqual(close_sites, {'finish', '_install_child', '_retry_with_fork', '_retry_with_attach', '_unpin_fd'})
        self.assertEqual(attr_writes, {'_reader'})
        self.assertEqual(park_sites, {'finish', '_install_child', '_unpin_fd'})
        for name in ('type_note', '_user_write', '_inject_guard'):
            calls = {n.func.id for n in ast.walk(methods[name]) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
            self.assertTrue({'_pin_fd', '_pinned_fd'} & calls, name)

    def test_inject_argv_kills_line_first(self):  # 51
        with mock.patch.object(term_vt, '_wait_for_quiescence', return_value=True), \
             mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=42), \
             mock.patch.object(term_vt.time, 'sleep'):
            self.assertTrue(term_vt._inject_argv(self.pt, ['echo', 'hi'])[0])
        self.assertEqual(self.received(), b'\x15echo hi\r')

    def test_inject_argv_rechecks_shell_foreground_under_lock(self):  # 63
        with mock.patch.object(term_vt, '_wait_for_quiescence', return_value=True), \
             mock.patch.object(term_vt.os, 'tcgetpgrp', side_effect=[42, 99]):
            r = term_vt._inject_argv(self.pt, ['echo', 'hi'])
        self.assertFalse(r[0]); self.assertEqual(self.received(), b'')
        def prompt(pt):
            term_vt._user_write(pt, b'vim\r')
            return 42
        with mock.patch.object(term_vt, '_wait_for_quiescence', return_value=True), \
             mock.patch.object(term_vt, '_fg_pgid', side_effect=prompt), \
             mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=42):
            r = term_vt._inject_argv(self.pt, ['echo', 'hi'])
        self.assertFalse(r[0]); self.assertEqual(self.received(), b'vim\r')


if __name__ == "__main__":
    unittest.main()
