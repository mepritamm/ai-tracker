import time
import unittest
from unittest import mock

from bob import tindex


class WakeTest(unittest.TestCase):
    def tearDown(self):
        tindex._WAKE.clear()

    def test_wake_before_start_is_noop(self):
        with mock.patch.object(tindex, '_STARTED', False):
            tindex._WAKE.clear()
            tindex.wake()
            self.assertFalse(tindex._WAKE.is_set())

    def test_wake_shortens_wait(self):
        calls = []
        real_wake = tindex.wake

        def wait(interval):
            calls.append(time.monotonic())
            if len(calls) == 1:
                real_wake()  # the worker is woken during its first wait
                self.assertTrue(tindex._WAKE.is_set())
                return True
            raise StopIteration

        case = self

        class FakeThread:
            def __init__(self, target, **kwargs):
                self.target = target

            def start(self):
                with case.assertRaises(StopIteration):
                    self.target()

        with mock.patch.object(tindex, '_STARTED', False), \
             mock.patch.object(tindex, '_STATE', dict(tindex._STATE)), \
             mock.patch.object(tindex, '_SWEEP_LOG'), \
             mock.patch.object(tindex, 'available', return_value=(True, '')), \
             mock.patch.object(tindex, 'sweep') as sweep, \
             mock.patch.object(tindex, '_INTERVAL', 10), \
             mock.patch.object(tindex.threading, 'Thread', FakeThread), \
             mock.patch.object(tindex._WAKE, 'wait', side_effect=wait) as waiter:
            tindex._WAKE.clear()
            started = time.monotonic()
            self.assertTrue(tindex._real_start())
            elapsed = time.monotonic() - started
        self.assertEqual(2, sweep.call_count)
        self.assertEqual([mock.call(10), mock.call(10)], waiter.call_args_list)
        self.assertEqual(2, len(calls))
        self.assertLess(calls[1] - calls[0], 1.0)  # no 10 s wait between sweeps
        self.assertLess(elapsed, 1.0)
        self.assertFalse(tindex._WAKE.is_set())  # cleared after the first wait

    def test_wake_after_start_sets_event(self):
        with mock.patch.object(tindex, '_STARTED', True):
            tindex._WAKE.clear()
            tindex.wake()
            self.assertTrue(tindex._WAKE.is_set())
        tindex._WAKE.clear()


if __name__ == '__main__':
    unittest.main()
