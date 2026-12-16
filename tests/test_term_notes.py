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
        self.assertEqual(stack, [{"text": "one", "pushed": True}])


if __name__ == "__main__":
    unittest.main()
