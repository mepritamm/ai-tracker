#!/usr/bin/env python3
"""Runtime coverage for the standalone `make bundle` build.

The existing TestBundle proves the bundle runs (--version/--help/--selfcheck), but
not that a ROUTE works. That gap let a real defect ship: server.py imported
`CODES as DL_CODES`, bundle.py drops import lines, so /api/diff and /api/file
raised NameError in dist/tracker.py while every bundle test stayed green.

This module builds the bundle, loads it in-process, serves its Handler on an
ephemeral port and exercises the deep-link routes end to end.
"""
import http.client
import json
import os
import runpy
import sys
import tempfile
import threading
import types
import unittest
from http.server import ThreadingHTTPServer


def _req(port, method, path):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request(method, path)
    r = c.getresponse()
    raw = r.read()
    out = (r.status, raw, dict(r.getheaders()))
    c.close()
    return out


class BundleRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        bundler = os.path.join(root, "scripts", "bundle.py")
        if not os.path.exists(bundler):
            raise unittest.SkipTest("no bundler")
        runpy.run_path(bundler, run_name="__main__")
        cls.dist = os.path.join(root, "dist", "tracker.py")
        # exec into a real module dict: runpy.run_path returns a COPY, so the
        # flattened functions would not see the config globals we repoint below.
        mod = types.ModuleType("bundle_under_test")
        mod.__file__ = cls.dist
        sys.modules["bundle_under_test"] = mod
        with open(cls.dist, encoding="utf-8") as fh:
            exec(compile(fh.read(), cls.dist, "exec"), mod.__dict__)
        cls.ns = mod.__dict__

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        # Flattened config globals: point the app-owned error log at a temp file
        # and force auth off (the developer's TRACKER_AUTH must not leak in).
        self.ns["DEEPLINK_ERRORS_FILE"] = os.path.join(self.tmp, "deeplink_errors.json")
        self.ns["AUTH"] = ""
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0),
                                       self.ns["Handler"])
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def test_shell_route_serves_the_inlined_page(self):
        st, body, headers = _req(self.port, "GET", "/board")
        self.assertEqual(st, 200)
        self.assertIn(b"<!doctype", body[:40].lower())

    def test_bad_ref_routes_return_the_registered_code(self):
        # Red before the CODES fix: this raised NameError: DL_CODES and dropped
        # the connection in the standalone build.
        for route in ("diff", "file"):
            st, raw, _h = _req(self.port, "GET", "/api/%s?id=x&ref=bad" % route)
            self.assertEqual(st, 400, route)
            self.assertEqual(json.loads(raw)["code"], "DL-TOKEN", route)

    def test_bad_ref_is_recorded_without_the_token(self):
        token = "deadbeefdeadbeef"
        st, _raw, _h = _req(self.port, "GET", "/api/diff?id=x&ref=" + token)
        self.assertEqual(st, 404)       # well-formed ref, unknown session
        with open(self.ns["DEEPLINK_ERRORS_FILE"]) as fh:
            raw = fh.read()
        self.assertNotIn(token, raw)
        rows = json.loads(raw)["errors"]
        self.assertEqual(len(rows), 1)
        rec = next(iter(rows.values()))
        self.assertEqual((rec["code"], rec["kind"], rec["view"], rec["resolver"]),
                         ("DL-SESSION", "file", "session.detail", "diff"))


if __name__ == "__main__":
    unittest.main()