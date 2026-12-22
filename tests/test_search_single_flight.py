"""Identical /api/search requests in flight together run one search and share its result."""
import http.client
import json
import socket
import threading
import time
import unittest
from unittest import mock
from urllib.parse import quote

from aitracker import config, registry, server, tindex

WAIT = 10


class SearchSingleFlight(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.started = threading.Semaphore(0)
        self.release = threading.Event()
        self.fail = False
        self.addCleanup(self.release.set)
        for p in (mock.patch.object(registry, 'search_all', self.fake_search),
                  mock.patch.object(registry, '_SEARCH_RUNS', {}),   # a stuck run fails one test, not the module
                  mock.patch.object(config, 'AUTH', '')):
            p.start()
            self.addCleanup(p.stop)

    def fake_search(self, q):
        self.calls.append(q)
        n, fail = len(self.calls), self.fail
        tindex.note_search(True, truncated=True)
        self.started.release()
        if not self.release.wait(WAIT):
            raise AssertionError('never released')
        if fail:
            raise ValueError('boom')
        return [{'id': q, 'run': n}]

    def spawn(self, fn, *args):
        """Run fn on a thread; its outcome lands in the returned dict."""
        out = {}
        def go():
            try:
                out['value'] = fn(*args)
            except Exception as e:
                out['error'] = e
        t = threading.Thread(target=go, daemon=True)
        t.start()
        out['thread'] = t
        return out

    def join(self, outs):
        for o in outs:
            o['thread'].join(WAIT)
            self.assertFalse(o['thread'].is_alive(), 'a caller hung')

    def waiters(self, q, n):
        """Return once n callers are blocked on q's run."""
        done = registry._SEARCH_RUNS[q]['done']
        end = time.monotonic() + WAIT
        while len(done._cond._waiters) < n:
            self.assertLess(time.monotonic(), end, 'callers did not join the run in flight')
            time.sleep(0.005)

    def lead_and_follow(self, fn, q, n):
        first = self.spawn(fn, q)
        self.assertTrue(self.started.acquire(timeout=WAIT))
        rest = [self.spawn(fn, q) for _ in range(n)]
        self.waiters(q, n)
        return [first] + rest

    def serve(self):
        srv = server.Server(('127.0.0.1', 0), server.Handler)
        srv.handle_error = lambda *a: None     # a failing search is expected here
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.port = srv.server_address[1]

    def get(self, q):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=WAIT)
        try:
            c.request('GET', '/api/search?q=' + quote(q))
            r = c.getresponse()
            return (r.status, json.loads(r.read()), r.getheader('X-Search-Index'),
                    r.getheader('X-Search-Truncated'))
        finally:
            c.close()

    def test_identical_requests_run_once_with_the_same_body_and_headers(self):
        self.serve()
        outs = self.lead_and_follow(self.get, 'alpha', 4)
        self.release.set()
        self.join(outs)
        self.assertEqual(['alpha'], self.calls)
        for o in outs:
            self.assertEqual((200, [{'id': 'alpha', 'run': 1}], 'used', '1'), o.get('value'), o)

    def test_different_queries_do_not_share(self):
        queries = ['alpha', 'beta', 'Alpha', 'alpha ']
        outs = [self.spawn(registry.search_shared, q) for q in queries]
        for _ in queries:
            self.assertTrue(self.started.acquire(timeout=WAIT))
        self.release.set()
        self.join(outs)
        self.assertEqual(sorted(queries), sorted(self.calls))
        self.assertEqual(queries, [o['value'][0][0]['id'] for o in outs])

    def test_failing_leader_fails_its_waiters_and_the_next_call_works(self):
        self.fail = True
        outs = self.lead_and_follow(registry.search_shared, 'alpha', 3)
        self.release.set()
        self.join(outs)
        self.assertEqual(['alpha'], self.calls)
        self.assertIsInstance(outs[0].get('error'), ValueError)
        for o in outs[1:]:
            self.assertNotIn('value', o)
            self.assertIsInstance(o['error'].__cause__, ValueError)
        self.assertEqual({}, registry._SEARCH_RUNS)
        self.fail = False
        self.assertEqual([{'id': 'alpha', 'run': 2}], registry.search_shared('alpha')[0])

    def test_failing_leader_never_answers_a_waiter_with_hits(self):
        self.serve()
        self.fail = True
        outs = self.lead_and_follow(self.get, 'alpha', 2)
        self.release.set()
        self.join(outs)
        for o in outs:
            self.assertNotIn('value', o)
        self.fail = False
        self.assertEqual([{'id': 'alpha', 'run': 2}], self.get('alpha')[1])

    def test_request_after_completion_runs_again(self):
        self.release.set()
        self.assertEqual(1, registry.search_shared('alpha')[0][0]['run'])
        self.assertEqual({}, registry._SEARCH_RUNS)
        self.assertEqual(2, registry.search_shared('alpha')[0][0]['run'])

    def test_leader_client_disconnect_does_not_break_the_waiters(self):
        self.serve()
        gone = socket.create_connection(('127.0.0.1', self.port), timeout=WAIT)
        gone.sendall(b'GET /api/search?q=alpha HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n')
        self.assertTrue(self.started.acquire(timeout=WAIT))
        out = self.spawn(self.get, 'alpha')
        self.waiters('alpha', 1)
        gone.close()
        self.release.set()
        self.join([out])
        self.assertEqual(['alpha'], self.calls)
        self.assertEqual([{'id': 'alpha', 'run': 1}], out['value'][1])


if __name__ == '__main__':
    unittest.main()
