"""Locked note claims shared by terminal delivery and the hook drain."""
import ast
import json
import os
import select
import shutil
import subprocess
import sys
import tty
import tempfile
import threading
import time
import unittest
from unittest import mock

from bob import config, store, term_vt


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

    def test_drain_waits_for_in_flight_note(self):
        store.add_note('s', 'one', True)
        store.add_note('s', 'two', True)
        store.claim_next_note('s', 't', 1)
        store.mark_sending('s', 't', 2, 0, 'turn')
        self.assertEqual(store.pop_next_note_record('s', 3, include_remaining=True), (None, 0))
        self.assertEqual([n['text'] for n in store.load_notes()['s']], ['one', 'two'])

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
            self.frame('[bob note] hello' if delay == term_vt.INJECT_KEY_GAP else '')
        with mock.patch.object(term_vt, '_fg_claude_ident', return_value=(42, 42)), \
             mock.patch.object(term_vt, '_note_target_ok', side_effect=gate or (lambda *a: True)), \
             mock.patch.object(term_vt.time, 'sleep', side_effect=sleep or default_sleep):
            return term_vt.type_note(self.pt, 's', '[bob note] hello', self.snap, self.mark, self.unmark)

    def test_refused_unsent_note_does_not_touch_pane(self):
        self.pt.last_active = 0
        self.frame('draft')
        self.snap = term_vt.input_snapshot(self.pt)
        result = self.run_note()
        self.assertFalse(result['sent'])
        self.assertEqual(self.pt.last_active, 0)
        self.unmark.assert_called_once()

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
        self.assertEqual(self.received(), b'[bob note] hello')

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
                self.frame('[bob note] hello')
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
        self.assertEqual(self.received(), b'[bob note] hello\ry')
        self.unmark.assert_not_called()

    def test_no_cr_when_box_gone_before_submit(self):  # 25
        r = self.run_note(sleep=lambda delay: self.frame(None))
        self.assertTrue(r['sent']); self.assertFalse(r['submitted'])
        self.assertEqual(self.received(), b'[bob note] hello')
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
                self.frame('[bob note] hello')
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
            self.assertEqual(writes, [(self.master, b'[bob note] hello'), (self.master, b'\r')])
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
                self.frame('[bob note] hello')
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
            self.frame('[bob note] hello')
            with term_vt._LOCK:
                term_vt._retarget(self.pt)
        with mock.patch.object(term_vt, '_fg_claude_ident', return_value=(42, 42)), \
             mock.patch.object(term_vt, '_claude_alive_in', return_value=True), \
             mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=42), \
             mock.patch.object(term_vt.time, 'sleep', side_effect=sleep):
            r = term_vt.type_note(self.pt, 's', '[bob note] hello', self.snap, self.mark, self.unmark)
        self.assertEqual((r['sent'], r['submitted']), (True, False))
        self.assertNotIn(b'\r', self.received())

    def test_claude_exit_between_checks_sends_no_enter(self):  # 48
        with mock.patch.object(term_vt, '_fg_claude_ident', return_value=(42, 42)), \
             mock.patch.object(term_vt, '_claude_alive_in', side_effect=[True, False, False]), \
             mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=42), \
             mock.patch.object(term_vt, '_foreground_is_claude', return_value=True), \
             mock.patch.object(term_vt.time, 'sleep', side_effect=lambda delay: self.frame('[bob note] hello')):
            r = term_vt.type_note(self.pt, 's', '[bob note] hello', self.snap, self.mark, self.unmark)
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
                    def sleep(delay): self.frame('[bob note] hello')
                    with mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=child.pid), \
                         mock.patch.object(term_vt, '_claude_in_pgid', return_value=child.pid), \
                         mock.patch.object(term_vt, '_note_target_ok', side_effect=gate), \
                         mock.patch.object(term_vt.time, 'sleep', side_effect=sleep):
                        r = term_vt.type_note(self.pt, 's', '[bob note] hello', self.snap, self.mark, self.unmark)
                    self.assertEqual(r['sent'], phase == 'before enter')
                    self.assertFalse(r['submitted'])
                    output = self.received()
                    self.assertEqual(output, b'[bob note] hello' if r['sent'] else b'')
                    if r['sent']: self.assertIn('Claude exited', self.pt.notices[-1]['text'])
                finally:
                    if child.poll() is None:
                        child.kill(); child.wait(timeout=3)

    def test_foreground_switch_between_reads_blesses_no_note(self):  # 53
        with mock.patch.object(term_vt.os, 'tcgetpgrp', side_effect=[42, 99]), \
             mock.patch.object(term_vt, '_claude_in_pgid', return_value=42), \
             mock.patch.object(term_vt, '_claude_alive_in', return_value=True):
            r = term_vt.type_note(self.pt, 's', '[bob note] hello', self.snap, self.mark, self.unmark)
        self.assertEqual((r['sent'], r['reason']), (False, 'claude not in foreground'))
        self.assertEqual(self.received(), b'')
        self.unmark.assert_called_once()

    def test_note_path_never_reads_fg_cache(self):  # 54, 55
        class ForbiddenCache(dict):
            def get(self, *args): raise AssertionError('foreground cache read')
        def sleep(delay):
            self.frame('[bob note] hello' if delay == term_vt.INJECT_KEY_GAP else '')
        with mock.patch.object(term_vt, '_FG_CACHE', ForbiddenCache()), \
             mock.patch.object(term_vt, '_fg_claude_pid', side_effect=AssertionError('cached')), \
             mock.patch.object(term_vt, '_foreground_is_claude', side_effect=AssertionError('cached')), \
             mock.patch.object(term_vt, '_claude_in_pgid', return_value=42), \
             mock.patch.object(term_vt, '_claude_alive_in', return_value=True), \
             mock.patch.object(term_vt.os, 'tcgetpgrp', return_value=42), \
             mock.patch.object(term_vt.time, 'sleep', side_effect=sleep):
            r = term_vt.type_note(self.pt, 's', '[bob note] hello', self.snap, self.mark, self.unmark)
        self.assertTrue(r['submitted'])
        self.assertEqual(self.received(), b'[bob note] hello\r')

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
                self.assertEqual(self.received(), b'[bob note] hello')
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

class TestNoteWorker(unittest.TestCase):
    def setUp(self):
        from bob import term_notes
        self.worker = term_notes
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = mock.patch.object(config, 'NOTES_FILE', os.path.join(self.tmp.name, 'notes.json'))
        self.patch.start()
        self.pid_patch = mock.patch.object(config, 'LIVE_SESSIONS_DIR', self.tmp.name)
        self.pid_patch.start()
        self.worker._ARMED.clear()
        self.worker._HOLD.clear()
        self.master, self.slave = os.openpty()
        tty.setraw(self.slave)
        self.pt = term_vt.Pty(pid=42, fd=self.master, screen=term_vt.Screen(100, 30))
        self.pt.session = 's'
        self.pt.last_active = 0
        self.frame('')
        self.state = {'id': 's', 'pid': 42, 'procStart': 'start', 'state': 'idle', 'status_raw': 'idle'}
        self.pidfile = {'pid': 42, 'sessionId': 's', 'status': 'idle', 'procStart': 'start'}
        self.write_pidfile()
        self.turn = 'turn-1'

    def tearDown(self):
        self.pt.finish()
        os.close(self.slave)
        self.patch.stop()
        self.pid_patch.stop()
        self.tmp.cleanup()

    def write_pidfile(self):
        with open(os.path.join(self.tmp.name, '42.json'), 'w', encoding='utf-8') as f:
            json.dump(self.pidfile, f)

    def frame(self, text):
        rule = '─' * 100
        with self.pt.lock:
            self.pt.screen.feed(('\x1b[2J\x1b[20;1H' + rule + '\x1b[21;1H❯ ' + text
                                 + '\x1b[23;1H' + rule + '\x1b[21;%dH' % (3 + len(text))).encode())

    def received(self):
        out = b''
        while select.select([self.slave], [], [], .02)[0]:
            out += os.read(self.slave, 8192)
        return out

    def tick_patches(self):
        from contextlib import ExitStack
        stack = ExitStack()
        stack.enter_context(mock.patch.object(self.worker, '_targets', return_value=[('s', self.pt)]))
        stack.enter_context(mock.patch.object(self.worker.claude, 'running_sessions', return_value=[self.state]))
        stack.enter_context(mock.patch.object(self.worker.claude, 'turn_id', side_effect=lambda sid: self.turn))
        stack.enter_context(mock.patch.object(self.worker.claude, 'transcript_size', return_value=0))
        stack.enter_context(mock.patch.object(term_vt, '_claude_busy', return_value=False))
        stack.enter_context(mock.patch.object(term_vt, '_fg_claude_ident', return_value=(42, 42)))
        stack.enter_context(mock.patch.object(term_vt, '_note_target_ok', return_value=True))
        stack.enter_context(mock.patch.object(self.worker, 'CONFIRM_WAIT', 0))
        return stack

    def test_two_tick_arming_and_confirmed_delivery(self):
        from bob import util
        store.add_note('s', 'hello', True)
        line = util.TRACKER_LINE_PREFIX + 'hello'
        def sleep(delay):
            self.frame(line if delay == term_vt.INJECT_KEY_GAP else '')
        with self.tick_patches(), mock.patch.object(self.worker.claude, 'first_prompt_after', return_value=line), \
             mock.patch.object(term_vt.time, 'sleep', side_effect=sleep):
            self.assertEqual(self.worker.tick(), 0)
            self.assertEqual(self.received(), b'')
            self.assertEqual(self.worker.tick(), 1)
        self.assertEqual(self.received(), line.encode() + b'\r')
        self.assertEqual(store.load_notes().get('s', []), [])

    def test_status_flips_after_arming_before_locked_write(self):
        store.add_note('s', 'hello', True)
        with self.tick_patches():
            self.worker.tick()
            self.pidfile['status'] = 'waiting'
            self.write_pidfile()
            self.worker.tick()
        self.assertEqual(self.received(), b'')
        self.assertTrue(store.load_notes()['s'][0]['pushed'])
        self.assertNotIn('claim', store.load_notes()['s'][0])

    def test_new_turn_after_arming_before_locked_write(self):
        store.add_note('s', 'hello', True)
        with self.tick_patches():
            self.worker.tick()
            with mock.patch.object(self.worker.claude, 'turn_id', side_effect=['turn-1', None]):
                self.worker.tick()
        self.assertEqual(self.received(), b'')
        self.assertTrue(store.load_notes()['s'][0]['pushed'])
        self.assertNotIn('claim', store.load_notes()['s'][0])

    def test_unverifiable_text_held_with_reason(self):
        for text in ('emoji 🚀', 'x' * 110):
            with self.subTest(text=text):
                store.save_notes({})
                self.worker._ARMED.clear()
                self.pt.last_active = 0
                store.add_note('s', text, True)
                with self.tick_patches(), mock.patch.object(store, 'mark_sending', wraps=store.mark_sending) as mark:
                    self.worker.tick()
                    self.worker.tick()
                    self.worker.tick(time.time() + 31)
                    mark.assert_not_called()
                self.assertEqual(self.pt.last_active, 0)
                self.assertEqual(self.received(), b'')
                self.assertIn("can't verify on screen", self.worker.hold_reason('s'))
                self.assertTrue(store.load_notes()['s'][0]['pushed'])

    def test_idle_clock_tracks_keys_not_output_and_is_fixed(self):
        store.add_note('s', 'hello', True)
        now = time.time()
        self.pt.last_active = now
        self.pt.last_key = 0
        with mock.patch.object(term_vt, '_claude_busy', return_value=False), mock.patch.object(config, 'LIVE_WINDOW', 60):
            self.assertIsNone(self.worker._idle('s', self.pt, {'s': self.state}, now, self.turn))
            self.pt.last_key = now - 5
            self.assertEqual(self.worker._idle('s', self.pt, {'s': self.state}, now, self.turn), "you're typing in it")

    def test_hold_cleared_when_target_disappears(self):
        self.worker._hold('s', 'working')
        with mock.patch.object(self.worker, '_targets', return_value=[]):
            self.worker.tick()
        self.assertIsNone(self.worker.hold_reason('s'))

    def test_sending_exception_swept_to_unconfirmed_on_next_tick(self):
        store.add_note('s', 'hello', True)
        def raises(pt, sid, line, snap, mark, unmark, guard=None):
            self.assertTrue(mark())
            raise RuntimeError('simulated')
        with self.tick_patches(), mock.patch.object(term_vt, 'type_note', side_effect=raises):
            self.worker.tick()
            self.worker.tick()
            self.assertIn('sending', store.load_notes()['s'][0])
            self.worker.tick()
        note = store.load_notes()['s'][0]
        self.assertIn('unconfirmed', note)
        self.assertFalse(note['pushed'])

    def test_cr_failure_after_text_marks_unconfirmed(self):
        from bob import util
        text = 'hello'
        store.add_note('s', text, True)
        line = util.TRACKER_LINE_PREFIX + text
        real_write = os.write
        def write(fd, data):
            if bytes(data) == b'\r':
                raise OSError('simulated')
            return real_write(fd, data)
        def sleep(delay):
            self.frame(line)
        with self.tick_patches(), mock.patch.object(self.worker.claude, 'first_prompt_after', return_value=None), \
             mock.patch.object(term_vt.time, 'sleep', side_effect=sleep), \
             mock.patch.object(term_vt.os, 'write', side_effect=write):
            self.worker.tick()
            self.worker.tick()
        self.assertEqual(self.received(), line.encode())
        note = store.load_notes()['s'][0]
        self.assertIn('unconfirmed', note)
        self.assertFalse(note['pushed'])
        self.assertIsNone(store.claim_next_note('s', 'other', time.time()))
        self.assertIsNone(store.pop_next_note('s', time.time()))

    def test_late_confirm_only_first_user_prompt_after_send(self):
        from bob import util
        path = os.path.join(self.tmp.name, 's.jsonl')
        line = util.TRACKER_LINE_PREFIX + 'hello'
        def append(role, text, uid):
            record = {'type': role, 'uuid': uid, 'message': {'role': role, 'content': text}}
            with open(path, 'ab') as f:
                f.write((json.dumps(record) + '\n').encode())
        open(path, 'wb').close()
        off_a = os.path.getsize(path)
        append('user', 'unrelated', 'u1')
        append('assistant', 'ok', 'a1')
        off_b = os.path.getsize(path)
        append('user', line, 'u2')
        with mock.patch.object(self.worker.claude, 'find_session', return_value=path):
            self.assertEqual(self.worker.claude.first_prompt_after('s', off_a), 'unrelated')
            self.assertEqual(self.worker.claude.first_prompt_after('s', off_b), line)
            self.assertFalse(self.worker._seen('s', 'hello', off_a))
            self.assertTrue(self.worker._seen('s', 'hello', off_b))
            stamp = time.time()
            store.save_notes({'s': [{'id': 'aaaaaaaaaaaa', 'text': 'hello', 'pushed': False, 'unconfirmed': stamp, 'sent_size': off_a},
                                    {'id': 'bbbbbbbbbbbb', 'text': 'hello', 'pushed': False, 'unconfirmed': stamp, 'sent_size': off_b}]})
            self.worker._late_confirm(stamp)
            self.assertEqual([n['id'] for n in store.load_notes()['s']], ['aaaaaaaaaaaa'])
            with open(path, 'wb') as f:
                f.write(b'')
            append('user', '<command-name>/status</command-name><command-args></command-args>', 'u3')
            append('user', line, 'u4')
            self.assertEqual(self.worker.claude.first_prompt_after('s', 0), '/status')
            self.assertFalse(self.worker._seen('s', 'hello', 0))

    def test_body_or_box_change_rearms(self):
        for variant in ('body', 'box'):
            with self.subTest(variant=variant):
                store.save_notes({})
                store.add_note('s', 'hello', True)
                self.worker._ARMED.clear()
                self.pt.last_active = 0
                self.frame('')
                with self.tick_patches(), mock.patch.object(term_vt, 'type_note') as writer:
                    self.worker.tick()
                    with self.pt.lock:
                        if variant == 'body':
                            self.pt.screen.feed(b'\x1b[1;1Houtput\x1b[21;3H')
                        else:
                            self.pt.screen.feed(b'\x1b[21;3H\x1b[2mTry "x"\x1b[0m\x1b[21;3H')
                    self.worker.tick()
                    writer.assert_not_called()

    def test_unanswered_and_unconfirmed_turns_hold_next_note(self):
        store.add_note('s', 'one', True)
        self.turn = None
        with self.tick_patches(), mock.patch.object(term_vt, 'type_note') as writer:
            self.worker.tick()
            self.worker.tick()
            writer.assert_not_called()
            self.assertEqual(self.worker.hold_reason('s'), 'last prompt has no reply yet')
        self.turn = 'turn-1'
        store.claim_next_note('s', 'old', time.time(), turn=self.turn)
        store.mark_sending('s', 'old', time.time(), 0, self.turn)
        store.finish_claim('s', 'old', False, time.time())
        store.add_note('s', 'two', True)
        with self.tick_patches(), mock.patch.object(self.worker.claude, 'first_prompt_after', return_value=None), \
             mock.patch.object(term_vt, 'type_note') as writer:
            self.worker.tick()
            writer.assert_not_called()
            self.assertEqual(self.worker.hold_reason('s'), 'previous note not confirmed')

    def test_tail_turn_compaction_and_out_of_window(self):
        from bob.providers import claude
        path = os.path.join(self.tmp.name, 's.jsonl')
        def line(role, text, uid):
            return json.dumps({'type': role, 'uuid': uid, 'message': {'role': role, 'content': text}}) + '\n'
        with open(path, 'w', encoding='utf-8') as f:
            f.write(line('user', 'question', 'u1'))
        self.assertIsNone(claude._tail_scan_raw(path)['turn'])
        with open(path, 'a', encoding='utf-8') as f:
            f.write(line('assistant', [{'type': 'text', 'text': 'answer'}], 'a1'))
        self.assertEqual(claude._tail_scan_raw(path)['turn'], 'a1')
        with open(path, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'type': 'system', 'subtype': 'compact_boundary'}) + '\n')
        self.assertEqual(claude._tail_scan_raw(path)['turn'], '')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(line('user', 'question', 'u1'))
            f.write(line('assistant', [{'type': 'text', 'text': 'a' * 100000}], 'a1'))
            f.write(line('assistant', [{'type': 'text', 'text': 'answer'}], 'a2'))
        self.assertEqual(claude._tail_scan_raw(path)['turn'], '')

    def test_idle_hold_reasons_prevent_writes(self):
        for variant, expected in (('working', 'working'), ('waiting', 'waiting on a question'),
                                  ('absent', 'not running'), ('draft', 'draft in the input box'),
                                  ('dialog', 'no input box on screen'), ('recent', "you're typing in it")):
            with self.subTest(variant=variant):
                store.save_notes({})
                store.add_note('s', 'hello', True)
                self.worker._ARMED.clear()
                self.frame('draft' if variant == 'draft' else '')
                if variant == 'dialog':
                    with self.pt.lock:
                        self.pt.screen.feed(b'\x1b[2J\x1b[Hdialog')
                self.pt.last_key = time.time() if variant == 'recent' else 0
                self.state['status_raw'] = 'waiting' if variant == 'waiting' else 'busy' if variant == 'working' else 'idle'
                with self.tick_patches(), mock.patch.object(term_vt, 'type_note') as writer:
                    if variant == 'absent':
                        with mock.patch.object(self.worker.claude, 'running_sessions', return_value=[]):
                            self.worker.tick()
                    else:
                        self.worker.tick()
                    writer.assert_not_called()
                self.assertEqual(self.worker.hold_reason('s'), expected)
                self.assertEqual(self.received(), b'')
    def test_changed_box_after_snapshot_never_writes(self):
        from bob import util
        snap = term_vt.input_snapshot(self.pt)
        with self.pt.lock:
            self.pt.screen.feed(b'\x1b[21;3H\x1b[2mTry "x"\x1b[0m\x1b[21;3H')
        mark = mock.Mock(return_value=True)
        unmark = mock.Mock()
        with mock.patch.object(term_vt, '_fg_claude_ident', return_value=(42, 42)), \
             mock.patch.object(term_vt, '_note_target_ok', return_value=True):
            result = term_vt.type_note(self.pt, 's', util.TRACKER_LINE_PREFIX + 'hello', snap, mark, unmark)
        self.assertFalse(result['sent'])
        self.assertEqual(self.received(), b'')
        unmark.assert_called_once()

    def test_startup_sweeps_orphan_before_worker_start(self):
        from bob import server
        store.add_note('s', 'hello', True)
        store.claim_next_note('s', 'token', 1)
        store.mark_sending('s', 'token', 2, 0, 'turn-1')
        srv = mock.Mock()
        srv.server_address = ('127.0.0.1', 9876)
        with mock.patch.dict(os.environ, {'BOB_SCHEDULER_AUTOINSTALL': '0'}), \
             mock.patch.object(server, 'bind', return_value=srv), \
             mock.patch.object(server, 'publish_endpoint'), \
             mock.patch.object(server, 'start_worker'), \
             mock.patch.object(server.signal, 'signal'), \
             mock.patch.object(server.tunnel, 'autostart'), \
             mock.patch.object(server.tunnel, 'status', return_value={'on': False}), \
             mock.patch.object(self.worker, 'start') as start:
            server.run(open_browser=False)
            start.assert_called_once()
        note = store.load_notes()['s'][0]
        self.assertIn('unconfirmed', note)
        self.assertFalse(note['pushed'])
    def test_shared_detail_delivery_policy(self):
        from bob import registry
        for provider_id, original, expected in [('s', 'turn', 'term'), ('s', 'wake', 'term'),
                                                ('auggie:s', 'none', 'none')]:
            provider = mock.Mock()
            provider.parse.return_value = {'meta': None, 'push_when': original}
            with self.subTest(source=provider_id, original=original), \
                 mock.patch.object(registry, 'provider_for', return_value=provider), \
                 mock.patch.object(registry, '_attached_pty', return_value=self.pt), \
                 mock.patch.object(registry, 'resolve_fork_child', return_value=''), \
                 mock.patch.object(registry, 'fork_parent_of', return_value=''), \
                 mock.patch.object(self.worker, 'hold_reason', return_value='held for test'):
                detail = registry.parse_any(provider_id)
                self.assertEqual(detail['push_when'], expected)
                self.assertEqual(detail['note_hold'], 'held for test')

    @unittest.skipUnless(shutil.which('node'), 'node is needed for browser renderer tests')
    def test_note_renderers_show_escaped_hold_reasons(self):
        web = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'bob', 'web')
        script = r'''const fs = require('fs');
const vm = require('vm');
const root = process.argv[1] + '/';
const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
const app = fs.readFileSync(root + 'app.js', 'utf8');
const from = app.indexOf('const PUSH_SAYS={');
const until = app.indexOf('async function addNote()', from);
if (from < 0 || until < 0) throw Error('classic renderer not found');
const nodes = { notes_list: {}, notec: {} };
const context = { $: k => nodes[k], esc, md: esc, ico: () => '', lastData: { push_when: 'term', note_hold: 'cannot <verify>' } };
vm.runInNewContext(app.slice(from, until) + '\nrenderNotes([{text:"hello",pushed:true}]); var firstHtml = $("notes_list").innerHTML; renderNotes([{text:"hello",unconfirmed:1}]);', context);
if (!context.firstHtml.includes('queued · on idle') || !context.firstHtml.includes('cannot &lt;verify&gt;'))
  throw Error('classic hold reason missing or unescaped');
if (!nodes.notes_list.innerHTML.includes('sent · not confirmed')) throw Error('classic unconfirmed missing');
const cr = fs.readFileSync(root + 'ext_cr_detail.js', 'utf8');
const a = cr.indexOf('  function renderPlan('), b = cr.indexOf('  // ---- Evidence column panels ----', a);
if (a < 0 || b < 0) throw Error('control-room renderer not found');
const state = { output: '' };
const ctx = { esc, setPanelCount: () => {}, setPanelBody: (_, html) => state.output = html,
  mdHtml: (_, s) => esc(s), svgIcon: () => '', emptyHtml: () => '' };
vm.runInNewContext(cr.slice(a, b) + '\nrenderPlan({}, {}, {push_when:"term",note_hold:"cannot <verify>",notes:[{text:"hello",pushed:true},{text:"draft"}]});', ctx);
if (!state.output.includes('queued · on idle') || !state.output.includes('cannot &lt;verify&gt;')) throw Error('control-room hold reason missing or unescaped');
if ((state.output.match(/queued · on idle/g) || []).length !== 1) throw Error('unqueued note marked queued');
console.log('both note renderers show escaped hold reasons');
'''
        run = subprocess.run(['node', '-e', script, web], text=True, capture_output=True, timeout=10)
        self.assertEqual(run.returncode, 0, run.stderr)
    def test_baked_page_wires_queued_notes_and_hold_states(self):
        from bob.page import build_page
        page = build_page()
        self.assertIn('queued · on idle', page)
        self.assertIn('note_hold', page)
        self.assertIn("pushed: !payload.scope || payload.scope === 'session'", page)
        self.assertIn("'Note queued.'", page)
    def test_unreadable_transcript_never_claims_finished_turn(self):
        missing = os.path.join(self.tmp.name, 'missing.jsonl')
        with mock.patch.object(self.worker.claude, 'find_session', return_value=missing):
            self.assertIsNone(self.worker.claude.turn_id('s'))
        with mock.patch.object(self.worker.claude, 'find_session', return_value=None):
            self.assertEqual(self.worker.claude.turn_id('s'), '')
    def test_incomplete_tail_cannot_prove_a_completed_turn(self):
        path = os.path.join(self.tmp.name, 'incomplete.jsonl')
        rows = [{'type': 'user', 'message': {'role': 'user', 'content': 'hello'}, 'uuid': 'u1'},
                {'type': 'assistant', 'message': {'role': 'assistant', 'content': []}, 'uuid': 'a1'}]
        with open(path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(json.dumps(row) for row in rows))
        with mock.patch.object(self.worker.claude, 'find_session', return_value=path):
            self.assertIsNone(self.worker.claude.turn_id('s'))
            with open(path, 'a', encoding='utf-8') as f:
                f.write('\n')
            self.assertEqual(self.worker.claude.turn_id('s'), 'a1')
    def test_unparseable_tail_cannot_prove_a_completed_turn(self):
        path = os.path.join(self.tmp.name, 'corrupt.jsonl')
        rows = [{'type': 'user', 'message': {'role': 'user', 'content': 'hello'}, 'uuid': 'u1'},
                {'type': 'assistant', 'message': {'role': 'assistant', 'content': []}, 'uuid': 'a1'}]
        with open(path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(json.dumps(row) for row in rows) + '\n{bad json\n')
        with mock.patch.object(self.worker.claude, 'find_session', return_value=path):
            self.assertIsNone(self.worker.claude.turn_id('s'))
    def test_malformed_unconfirmed_note_does_not_block_other_confirmations(self):
        from bob import util
        stamp = time.time()
        store.save_notes({'s': [{'id': 'aaaaaaaaaaaa', 'text': 42, 'pushed': False, 'unconfirmed': stamp, 'sent_size': 0},
                                {'id': 'bbbbbbbbbbbb', 'text': 'hello', 'pushed': False, 'unconfirmed': stamp, 'sent_size': 0}]})
        with mock.patch.object(self.worker.claude, 'first_prompt_after', return_value=util.TRACKER_LINE_PREFIX + 'hello'):
            self.worker._late_confirm(stamp)
        self.assertEqual([n['id'] for n in store.load_notes()['s']], ['aaaaaaaaaaaa'])
    def test_late_confirm_accepts_the_legacy_prefix(self):
        from bob import util
        stamp = time.time()
        with mock.patch.object(config, 'NOTE_QUEUE_FILE', os.path.join(self.tmp.name, 'queue.json')):
            store.save_notes({'s': [{'id': 'aaaaaaaaaaaa', 'text': 'hello', 'pushed': False,
                                     'unconfirmed': stamp, 'sent_size': 0}]})
            with mock.patch.object(self.worker.claude, 'first_prompt_after',
                                   return_value=util.LEGACY_LINE_PREFIXES[0] + 'hello'):
                self.worker._late_confirm(stamp)
            self.assertEqual(store.load_notes().get('s', []), [])
            ledger = store.load_ledger()
            self.assertEqual((len(ledger), ledger[0]['via'], ledger[0]['id']),
                             (1, 'term', 'aaaaaaaaaaaa'))

    def test_lost_finish_claim_does_not_report_delivery(self):
        from bob import util
        store.add_note('s', 'hello', True)
        line = util.TRACKER_LINE_PREFIX + 'hello'
        def sleep(delay):
            self.frame(line if delay == term_vt.INJECT_KEY_GAP else '')
        with self.tick_patches(), mock.patch.object(self.worker.claude, 'first_prompt_after', return_value=line), \
             mock.patch.object(self.worker.store, 'finish_claim', return_value=False), \
             mock.patch.object(term_vt.time, 'sleep', side_effect=sleep):
            self.worker.tick()
            self.assertEqual(self.worker.tick(), 0)
        self.assertIn('sending', store.load_notes()['s'][0])
    def test_unanswered_slash_prompt_holds_the_next_note(self):
        path = os.path.join(self.tmp.name, 'slash.jsonl')
        rows = [{'type': 'user', 'message': {'role': 'user', 'content': 'hello'}, 'uuid': 'u1'},
                {'type': 'assistant', 'message': {'role': 'assistant', 'content': []}, 'uuid': 'a1'},
                {'type': 'user', 'message': {'role': 'user', 'content': '<command-name>/status</command-name>'}, 'uuid': 'u2'}]
        with open(path, 'w', encoding='utf-8') as f:
            for row in rows:
                f.write(json.dumps(row) + '\n')
        with mock.patch.object(self.worker.claude, 'find_session', return_value=path):
            self.assertIsNone(self.worker.claude.turn_id('s'))

    def test_worker_loader_and_test_stub(self):
        from bob import server
        self.assertIn('term_notes', server._term_modules())
        self.assertFalse(self.worker._ON)
        self.assertFalse(self.worker.start())


class TestQueueControls(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.notes = mock.patch.object(config, 'NOTES_FILE', os.path.join(self.tmp.name, 'notes.json'))
        self.queue = mock.patch.object(config, 'NOTE_QUEUE_FILE', os.path.join(self.tmp.name, 'note_queue.json'), create=True)
        self.notes.start()
        self.queue.start()

    def tearDown(self):
        self.queue.stop()
        self.notes.stop()
        self.tmp.cleanup()

    def test_pause_between_sweep_and_mark_refuses_write(self):
        from bob import term_vt
        store.add_note('s', 'hello', True)
        self.assertFalse(store.paused_sids())
        self.assertEqual(store.claim_next_note('s', 'token', 1, turn='u'), 'hello')
        self.assertTrue(store.set_paused('s', True, 2))
        mark = lambda: store.mark_sending('s', 'token', 3, 0, 'u')
        master, slave = os.openpty()
        tty.setraw(slave)
        pt = term_vt.Pty(pid=0, fd=master, screen=term_vt.Screen(80, 24))
        try:
            result = term_vt.type_note(pt, 's', 'hello', (), mark, lambda: None)
            self.assertFalse(result['sent'])
            self.assertFalse(select.select([slave], [], [], .02)[0])
            self.assertNotIn('sending', store.load_notes()['s'][0])
            self.assertTrue(store.release_claim('s', 'token'))
        finally:
            pt.finish()
            os.close(slave)

    def test_move_reorders_by_durable_id_and_rejects_sending(self):
        a = store.add_note('s', 'one', True)[0]['id']
        b = store.add_note('s', 'two', True)[1]['id']
        self.assertEqual([n['id'] for n in store.move_note('s', b, 0)[0]], [b, a])
        self.assertEqual(store.claim_next_note('s', 'token', 1), 'two')
        self.assertTrue(store.mark_sending('s', 'token', 2, 0, 'u'))
        self.assertEqual(store.move_note('s', b, 1)[1], 'typing')
        self.assertEqual(store.move_note('s', 'aaaaaaaaaaaa', 0)[1], 'changed')

    def test_send_now_is_atomic_and_overrides_pause(self):
        a = store.add_note('s', 'one', True)[0]['id']
        b = store.add_note('s', 'two', True)[1]['id']
        store.set_paused('s', True, 1)
        stack, error = store.send_now_note('s', b)
        self.assertIsNone(error)
        self.assertEqual([n['id'] for n in stack], [b, a])
        self.assertTrue(stack[0]['now'])
        self.assertEqual(store.claim_next_note('s', 'token', 2, turn='u', only_now=True), 'two')
        self.assertTrue(store.mark_sending('s', 'token', 3, 0, 'u'))

    def test_pause_round_trip_preserves_other_queue_state(self):
        store._save_json(config.NOTE_QUEUE_FILE, {'delivered': [{'id': 'a'}]})
        self.assertTrue(store.set_paused('s', True, 12))
        self.assertEqual(store.paused_sids(), {'s': 12})
        self.assertTrue(store.set_paused('s', False, 13))
        self.assertEqual(store.paused_sids(), {})
        self.assertEqual(store._load_json(config.NOTE_QUEUE_FILE, {})['delivered'], [{'id': 'a'}])

    def test_pause_writer_and_mark_are_serialized_across_files(self):
        store.add_note('s', 'hello', True)
        store.claim_next_note('s', 'token', 1, turn='u')
        entered, release, marked = threading.Event(), threading.Event(), threading.Event()
        result = []
        save = store._save_json
        def slow_save(path, data, *args, **kwargs):
            if path == config.NOTE_QUEUE_FILE:
                entered.set()
                self.assertTrue(release.wait(3))
            return save(path, data, *args, **kwargs)
        def mark():
            result.append(store.mark_sending('s', 'token', 3, 0, 'u'))
            marked.set()
        with mock.patch.object(store, '_save_json', side_effect=slow_save):
            pause = threading.Thread(target=lambda: store.set_paused('s', True, 2))
            worker = threading.Thread(target=mark)
            pause.start()
            try:
                self.assertTrue(entered.wait(3))
                worker.start()
                self.assertFalse(marked.wait(.05))
            finally:
                release.set()
                pause.join(3)
                if worker.ident is not None:
                    worker.join(3)
        self.assertFalse(pause.is_alive() or worker.is_alive())
        self.assertEqual(result, [False])

    def test_paused_hook_drains_only_send_now_note(self):
        a = store.add_note('s', 'normal', True)[0]['id']
        b = store.add_note('s', 'urgent', True)[1]['id']
        store.set_paused('s', True, 1)
        self.assertIsNone(store.pop_next_note('s', 2))
        store.send_now_note('s', b)
        record, remaining = store.pop_next_note_record('s', 3, include_remaining=True)
        self.assertEqual((record['text'], remaining), ('urgent', 0))
        self.assertEqual([n['id'] for n in store.load_notes()['s']], [a])
        self.assertIsNone(store.pop_next_note('s', 4))

    def test_unreadable_pause_state_fails_closed_for_both_paths(self):
        store.add_note('s', 'normal', True)
        with open(config.NOTE_QUEUE_FILE, 'w') as f:
            f.write('{invalid')
        self.assertIsNone(store.pop_next_note('s', 1))
        self.assertEqual(store.claim_next_note('s', 'token', 2), 'normal')
        self.assertFalse(store.mark_sending('s', 'token', 3, 0, 'u'))

    def test_reordering_invalidates_unsent_claims(self):
        for action in ('move', 'send_now'):
            with self.subTest(action=action):
                store.save_notes({})
                a = store.add_note('s', 'one', True)[0]['id']
                b = store.add_note('s', 'two', True)[1]['id']
                self.assertEqual(store.claim_next_note('s', 'old', 1, turn='u'), 'one')
                stack, error = store.move_note('s', b, 0) if action == 'move' else store.send_now_note('s', b)
                self.assertIsNone(error)
                self.assertEqual([n['id'] for n in stack], [b, a])
                self.assertFalse(store.mark_sending('s', 'old', 2, 0, 'u'))
                self.assertEqual(store.claim_next_note('s', 'new', 3, turn='u'), 'two')

    def test_reordering_does_not_touch_sending_or_unconfirmed(self):
        a = store.add_note('s', 'one', True)[0]['id']
        b = store.add_note('s', 'two', True)[1]['id']
        store.claim_next_note('s', 'old', 1, turn='u')
        store.mark_sending('s', 'old', 2, 0, 'u')
        self.assertIsNone(store.move_note('s', b, 0)[1])
        first = next(n for n in store.load_notes()['s'] if n['id'] == a)
        self.assertEqual((first['claim'], first['sending']), ('old', 2))
        store.finish_claim('s', 'old', False, 3)
        before = next(n for n in store.load_notes()['s'] if n['id'] == a)
        self.assertIsNone(store.move_note('s', b, 1)[1])
        after = next(n for n in store.load_notes()['s'] if n['id'] == a)
        self.assertEqual(after, before)

    def test_pause_write_never_overwrites_corrupt_queue_state(self):
        with open(config.NOTE_QUEUE_FILE, 'w') as f:
            f.write('{invalid')
        with self.assertRaises(ValueError):
            store.set_paused('s', True, 1)
        with open(config.NOTE_QUEUE_FILE) as f:
            self.assertEqual(f.read(), '{invalid')

    def test_pause_write_preserves_malformed_paused_field(self):
        original = {'paused': 'unknown', 'delivered': [{'id': 'a'}]}
        store._save_json(config.NOTE_QUEUE_FILE, original)
        with self.assertRaises(ValueError):
            store.set_paused('s', True, 1)
        self.assertEqual(store._load_json(config.NOTE_QUEUE_FILE, {}), original)


class TestQueueWorker(unittest.TestCase):
    write_pidfile = TestNoteWorker.write_pidfile
    frame = TestNoteWorker.frame
    received = TestNoteWorker.received
    tick_patches = TestNoteWorker.tick_patches

    def setUp(self):
        TestNoteWorker.setUp(self)
        self.queue_patch = mock.patch.object(config, 'NOTE_QUEUE_FILE', os.path.join(self.tmp.name, 'queue.json'))
        self.queue_patch.start()

    def tearDown(self):
        self.queue_patch.stop()
        TestNoteWorker.tearDown(self)

    def test_pause_holds_and_send_now_obeys_hard_guards(self):
        from bob import util
        note_id = store.add_note('s', 'hello', True)[0]['id']
        store.set_paused('s', True, 1)
        self.assertEqual(self.worker.hold_reason('s'), 'paused')
        self.pt.last_key = time.time()
        store.send_now_note('s', note_id)
        self.state['status_raw'] = 'waiting'
        with self.tick_patches(), mock.patch.object(term_vt, 'type_note') as writer:
            self.worker.tick()
            writer.assert_not_called()
        self.state['status_raw'] = 'idle'
        line = util.TRACKER_LINE_PREFIX + 'hello'
        def sleep(delay):
            self.frame(line if delay == term_vt.INJECT_KEY_GAP else '')
        with self.tick_patches(), mock.patch.object(self.worker.claude, 'first_prompt_after', return_value=line), \
             mock.patch.object(term_vt.time, 'sleep', side_effect=sleep):
            self.worker.tick()
            self.assertEqual(self.worker.tick(), 1)
        self.assertEqual(self.received(), line.encode() + b'\r')

    def test_cancelled_send_now_cannot_bypass_another_notes_window(self):
        store.add_note('s', 'ordinary', True)
        urgent = store.add_note('s', 'urgent', True)[1]['id']
        store.send_now_note('s', urgent)
        self.pt.last_key = time.time()
        claim = store.claim_next_note
        def race(sid, token, now, **kwargs):
            store.toggle_note_pushed(sid, note_id=urgent)
            return claim(sid, token, now, **kwargs)
        with self.tick_patches(), mock.patch.object(store, 'claim_next_note', side_effect=race):
            self.worker.tick()
            self.worker.tick()
        self.assertEqual(self.received(), b'')
        self.assertEqual(self.worker.hold_reason('s'), "you're typing in it")
        notes = store.load_notes()['s']
        self.assertTrue(next(n for n in notes if n['text'] == 'ordinary')['pushed'])

    def test_paused_queue_without_send_now_skips_live_probe(self):
        store.add_note('s', 'hello', True)
        store.set_paused('s', True, 1)
        with mock.patch.object(term_vt, '_session_ptys', return_value=[self.pt]), \
             mock.patch.object(term_vt, '_foreground_is_claude', return_value=True), \
             mock.patch.object(self.worker.claude, 'running_sessions') as running:
            self.assertEqual(self.worker.tick(), 0)
            running.assert_not_called()
        self.assertEqual(self.worker.hold_reason('s'), 'paused')


class TestQueueRoutes(unittest.TestCase):
    def setUp(self):
        from bob import server
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(config, 'NOTES_FILE', os.path.join(self.tmp.name, 'notes.json')),
                        mock.patch.object(config, 'NOTE_QUEUE_FILE', os.path.join(self.tmp.name, 'queue.json')),
                        mock.patch.object(config, 'AUTH', '')]
        for p in self.patches: p.start()
        self.srv = server.Server(('127.0.0.1', 0), server.Handler)
        self.thread = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.srv.shutdown(); self.srv.server_close(); self.thread.join(3)
        for p in reversed(self.patches): p.stop()
        self.tmp.cleanup()

    def post(self, path, payload):
        import http.client
        conn = http.client.HTTPConnection('127.0.0.1', self.srv.server_address[1], timeout=5)
        try:
            conn.request('POST', path, body=json.dumps(payload), headers={'Content-Type': 'application/json'})
            response = conn.getresponse()
            data = response.read()
            try: parsed = json.loads(data)
            except ValueError: parsed = {}
            return response.status, parsed
        finally:
            conn.close()

    def test_queue_routes_pause_move_and_send_now(self):
        a = store.add_note('s', 'one', True)[0]['id']
        b = store.add_note('s', 'two', True)[1]['id']
        status, reply = self.post('/api/notes/pause', {'session': 's', 'paused': True})
        self.assertEqual((status, reply['paused']), (200, True))
        status, reply = self.post('/api/notes/move', {'session': 's', 'id': b, 'to': 0})
        self.assertEqual((status, [n['id'] for n in reply['notes']]), (200, [b, a]))
        status, reply = self.post('/api/notes/send-now', {'session': 's', 'id': b})
        self.assertEqual((status, reply['notes'][0]['now']), (200, True))
        self.assertEqual(self.post('/api/notes/move', {'session': 's', 'id': '../x', 'to': 0})[0], 400)
        self.assertEqual(self.post('/api/notes/move', {'session': 's', 'id': b, 'to': 99})[0], 400)
        self.assertEqual(self.post('/api/notes/move', {'session': 's', 'id': b, 'to': True})[0], 400)
        self.assertEqual(self.post('/api/notes/pause', {'session': 's', 'paused': 'yes'})[0], 400)

    def test_queue_routes_refuse_sending_note(self):
        note_id = store.add_note('s', 'hello', True)[0]['id']
        store.claim_next_note('s', 'token', 1)
        store.mark_sending('s', 'token', 2, 0, 'u')
        self.assertEqual(self.post('/api/notes/move', {'session': 's', 'id': note_id, 'to': 0})[0], 409)
        self.assertEqual(self.post('/api/notes/send-now', {'session': 's', 'id': note_id})[0], 409)

    def test_shared_detail_reports_pause_and_typing(self):
        from bob import registry
        provider = mock.Mock()
        provider.parse.return_value = {'meta': None, 'push_when': 'none',
                                       'notes': [{'id': 'aaaaaaaaaaaa', 'sending': 1}]}
        store.set_paused('s', True, 1)
        store.save_notes({'s': [{'id': 'aaaaaaaaaaaa', 'text': 'one', 'pushed': True, 'sending': 1}]})
        with mock.patch.object(registry, 'provider_for', return_value=provider), \
             mock.patch.object(registry, '_attached_pty', return_value=None), \
             mock.patch.object(registry, 'resolve_fork_child', return_value=''), \
             mock.patch.object(registry, 'fork_parent_of', return_value=''):
            detail = registry.parse_any('s')
        self.assertEqual(detail['note_queue'], {'paused': True, 'typing': 'aaaaaaaaaaaa'})

    def test_hook_route_obeys_pause_and_send_now(self):
        store.add_note('s', 'normal', True)
        urgent = store.add_note('s', 'urgent', True)[1]['id']
        self.assertEqual(self.post('/api/notes/pause', {'session': 's', 'paused': True})[0], 200)
        self.assertIsNone(self.post('/api/notes/next', {'session': 's'})[1]['note'])
        self.assertEqual(self.post('/api/notes/send-now', {'session': 's', 'id': urgent})[0], 200)
        self.assertEqual(self.post('/api/notes/next', {'session': 's'})[1]['note'], 'urgent')
        self.assertIsNone(self.post('/api/notes/next', {'session': 's'})[1]['note'])

    @unittest.skipUnless(shutil.which('node'), 'node is needed for browser renderer tests')
    def test_queue_controls_render_and_route_actions(self):
        web = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'bob', 'web')
        scripts = [r'''const fs = require('fs'), vm = require('vm');
const root = process.argv[1];
const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
const app = fs.readFileSync(root + '/app.js', 'utf8');
const a = app.indexOf('const PUSH_SAYS={'), b = app.indexOf('async function addNote()', a);
if (a < 0 || b < 0) throw Error('classic renderer missing');
const nodes = {notes_list: {}, notec: {}};
const ctx = {$: k => nodes[k], esc, md: esc, ico: name => 'ICON:' + name, lastData: {push_when:'term', note_hold:'paused', note_queue:{paused:true,typing:'aaaaaaaaaaaa'}}};
vm.runInNewContext(app.slice(a,b) + '\nrenderNotes([{id:"aaaaaaaaaaaa",text:"one",pushed:true},{id:"bbbbbbbbbbbb",text:"two",pushed:true}]);', ctx);
const html = nodes.notes_list.innerHTML;
for (const expected of ['Resume queue','Move note earlier','Move note later','Send now','being typed','terminal and hook delivery held','ICON:arrow-up','ICON:arrow-down'])
  if (!html.includes(expected)) throw Error('classic missing ' + expected);
if (!/toggleQueuedNote\(&quot;aaaaaaaaaaaa&quot;\)" disabled/.test(html)) throw Error('classic typing note cancel is not disabled');
if (/toggleQueuedNote\(&quot;bbbbbbbbbbbb&quot;\)" disabled/.test(html)) throw Error('classic other note cancel is disabled');
const cr = fs.readFileSync(root + '/ext_cr_detail.js', 'utf8');
const c = cr.indexOf('  function renderPlan('), d = cr.indexOf('  // ---- Evidence column panels ----', c);
if (c < 0 || d < 0) throw Error('control-room renderer missing');
const state = {output:''};
const crctx={esc,setPanelCount:()=>{},setPanelBody:(_,v)=>state.output=v,mdHtml:(_,s)=>esc(s),svgIcon:(_ctx,name)=>'ICON:'+name,emptyHtml:()=>''};
vm.runInNewContext(cr.slice(c,d) + '\nrenderPlan({}, {}, {push_when:"term",note_hold:"paused",note_queue:{paused:true,typing:"aaaaaaaaaaaa"},notes:[{id:"aaaaaaaaaaaa",text:"one",pushed:true},{id:"bbbbbbbbbbbb",text:"two",pushed:true}]});',crctx);
for (const expected of ['Resume queue','Move note earlier','Move note later','Send now','being typed','terminal and hook delivery held','ICON:arrow-up','ICON:arrow-down'])
  if (!state.output.includes(expected)) throw Error('control room missing ' + expected);
if (!/data-act="note-cancel" data-id="aaaaaaaaaaaa" disabled/.test(state.output)) throw Error('control room typing note cancel is not disabled');
if (/data-act="note-cancel" data-id="bbbbbbbbbbbb" disabled/.test(state.output)) throw Error('control room other note cancel is disabled');
const classicCss=fs.readFileSync(root+'/app.css','utf8'), crCss=fs.readFileSync(root+'/ext_cr_detail.css','utf8');
if (!classicCss.includes('flex-wrap:wrap') || !classicCss.includes('.note-queue-toggle{min-height:44px}')) throw Error('classic queue controls do not wrap or meet phone touch sizing');
if (!crCss.includes('.crd-plan-head button { min-height: 44px; }')) throw Error('control-room queue toggle lacks phone touch sizing');
if (!crCss.includes('.cr .crd-note-actions button svg { width: calc(1em * var(--ico-scale)); height: calc(1em * var(--ico-scale)); }')) throw Error('control-room queue icons do not scale');
console.log('both interfaces expose accessible queue controls');
''', r'''const fs = require('fs'), vm = require('vm');
const root = process.argv[1];
(async () => {
  const app = fs.readFileSync(root + '/app.js', 'utf8');
  const a=app.indexOf('async function queueNoteAction('), b=app.indexOf('function copyNote(',a);
  if(a<0||b<0)throw Error('classic queue action handlers missing');
  const calls=[], stale={};
  const ctx={cur:'s',lastData:{note_queue:{paused:false},notes:[{id:'a',pushed:true},{id:'b',pushed:true}]},
    STALE:stale, sessJSON:async (path,options)=>{calls.push([path,JSON.parse(options.body)]);return {ok:true};},
    renderNotes:()=>{},renderSide:()=>{},poll:()=>{},toast:()=>{}};
  vm.runInNewContext(app.slice(a,b),ctx);
  await ctx.pauseNoteQueue(); await ctx.toggleQueuedNote('a'); await ctx.sendQueuedNoteNow('a'); await ctx.moveQueuedNote('b',-1);
  const expected=[['/api/notes/pause',{session:'s',paused:true}],['/api/notes/push',{session:'s',id:'a',pushed:true}],
    ['/api/notes/send-now',{session:'s',id:'a'}],['/api/notes/move',{session:'s',id:'b',to:0}]];
  if(JSON.stringify(calls)!==JSON.stringify(expected))throw Error('classic queue actions send wrong payloads: '+JSON.stringify(calls));
  const boot=fs.readFileSync(root+'/ext_cr_boot.js','utf8');
  const c=boot.indexOf("  [['cr:note-pause'"),d=boot.indexOf('  // Run a command —',c);
  if(c<0||d<0)throw Error('control-room queue listeners missing');
  const listeners={}, out=[];
  const bc={on:(name,fn)=>listeners[name]=fn,fetch:(url,opt)=>{out.push([url,JSON.parse(opt.body)]);return Promise.resolve({ok:true,json:async()=>({})});},
    emit:()=>{},cur:'s',poll:()=>{}};
  vm.runInNewContext(boot.slice(c,d),bc);
  listeners['cr:note-pause']({sessionId:'s',paused:true});listeners['cr:note-cancel']({sessionId:'s',id:'a'});
  listeners['cr:note-now']({sessionId:'s',id:'a'});listeners['cr:note-move']({sessionId:'s',id:'b',to:0});
  if(JSON.stringify(out)!==JSON.stringify(expected))throw Error('control-room queue actions send wrong payloads: '+JSON.stringify(out));
  console.log('both interfaces send correct queue actions');
})().catch(err=>{console.error(err);process.exit(1)});
''']
        for script in scripts:
            run = subprocess.run(['node', '-e', script, web], text=True, capture_output=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)

    def test_pause_route_reports_corrupt_queue_without_overwrite(self):
        with open(config.NOTE_QUEUE_FILE, 'w') as f:
            f.write('{invalid')
        status, reply = self.post('/api/notes/pause', {'session':'s','paused':True})
        self.assertEqual(status, 503)
        self.assertEqual(reply['error'], 'queue state unavailable')
        with open(config.NOTE_QUEUE_FILE) as f:
            self.assertEqual(f.read(), '{invalid')


if __name__ == "__main__":
    unittest.main()
