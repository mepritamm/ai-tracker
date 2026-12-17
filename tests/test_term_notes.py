"""Locked note claims shared by terminal delivery and the hook drain."""
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

from aitracker import config, store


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


if __name__ == "__main__":
    unittest.main()
