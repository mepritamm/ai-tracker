#!/usr/bin/env python3
"""Leg 1 of the real-path deep-link plan: the server half.

Shell paths (200/no-store, HEAD parity, read-only allow), the DL-ROUTE 404 page,
opaque path refs on the shared detail/plan shapes and their resolver, the
local-only error record (validation, dedupe, cap, no path/token), the
/api/diff + /api/file ref swap (old path params still work until leg 2), and
the page markers that serve the registry and shell roots to the client.
"""
import base64
import http.client
import json
import os
import re
import tempfile
import unittest
import urllib.parse
from unittest import mock

from aitracker import config, deeplink, plans, registry
from aitracker.page import build_page
from aitracker.providers.claude import parse_session
from aitracker.providers.auggie import parse_auggie
from aitracker.util import path_ref
from tests.test_cr_routes import _ServerCase


def _req(port, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    h = dict(headers or {})
    data = None
    if body is not None:
        data = json.dumps(body)
        h.setdefault("Content-Type", "application/json")
        h["Content-Length"] = str(len(data))
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    out = (r.status, raw, dict(r.getheaders()))
    c.close()
    return out


def _get(port, path, headers=None):
    return _req(port, "GET", path, headers=headers)


def _post(port, path, body, headers=None):
    return _req(port, "POST", path, body=body, headers=headers)


class PathRefTests(unittest.TestCase):
    def test_format_and_session_salt(self):
        ref = path_ref("sid-a", "file", "/x/y.py")
        self.assertRegex(ref, r"^[0-9a-f]{16}$")
        self.assertEqual(ref, path_ref("sid-a", "file", "/x/y.py"))
        self.assertNotEqual(ref, path_ref("sid-b", "file", "/x/y.py"))
        self.assertNotEqual(ref, path_ref("sid-a", "plan", "/x/y.py"))

    def test_resolve_round_trip_and_failures(self):
        files = [{"path": "/a"}, {"path": "/b"}]
        with mock.patch.object(registry, "parse_any", return_value={"files": files}):
            ref = path_ref("sid", "file", "/a")
            self.assertEqual(registry.resolve_ref("sid", "file", ref), ("/a", None))
            self.assertEqual(registry.resolve_ref("sid", "file", "0" * 16), (None, "DL-FILE"))
            self.assertEqual(registry.resolve_ref("sid", "file", "NOT-A-REF"), (None, "DL-TOKEN"))
        with mock.patch.object(registry, "parse_any", return_value=None):
            self.assertEqual(registry.resolve_ref("sid", "file", path_ref("sid", "file", "/a")),
                             (None, "DL-SESSION"))
        with mock.patch.object(registry, "parse_any", return_value={"files": files}), \
             mock.patch.object(registry, "path_ref", return_value="0" * 16):
            self.assertEqual(registry.resolve_ref("sid", "file", "0" * 16),
                             (None, "DL-AMBIGUOUS"))
        with mock.patch.object(registry.plans, "index",
                               return_value={"sid": {"path": "/p/plan.md"}}):
            ref = path_ref("sid", "plan", "/p/plan.md")
            self.assertEqual(registry.resolve_ref("sid", "plan", ref), ("/p/plan.md", None))
            self.assertEqual(registry.resolve_ref("sid", "plan", "1" * 16), (None, "DL-PLAN"))

    def test_provider_shapes_carry_ref(self):
        sid = "11111111-2222-3333-4444-555555555555"
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, sid + ".jsonl")
            with open(p, "w") as fh:
                fh.write(json.dumps({"type": "assistant", "timestamp": "2026-06-22T10:00:00Z",
                                     "message": {"content": [
                                         {"type": "tool_use", "name": "Write",
                                          "input": {"file_path": "/x/proj/foo.py", "content": "x"}}]}})
                         + "\n")
            detail = parse_session(p)
            self.assertEqual(detail["files"][0]["ref"],
                             path_ref(sid, "file", "/x/proj/foo.py"))

        from tests.test_auggie_drilldown import _session
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(config, "AUGGIE_SESSIONS", d):
            with open(os.path.join(d, "s1.json"), "w") as fh:
                json.dump(_session("s1"), fh)
            detail = parse_auggie("s1")
            by = {f["path"]: f for f in detail["files"]}
            self.assertEqual(by["/work/repo/rel/app.py"]["ref"],
                             path_ref("auggie:s1", "file", "/work/repo/rel/app.py"))

    def test_plan_rows_carry_ref(self):
        ent = {"path": "/p/plan.md", "kind": "native", "mtime": 1, "size": 1}
        self.assertEqual(plans.row("sid", {"sid": ent}, 0, 0, 0, 0)["ref"],
                         path_ref("sid", "plan", "/p/plan.md"))
        with mock.patch.object(plans, "index", return_value={"sid": ent}), \
             mock.patch.object(plans, "_all_sessions", return_value=[]):
            row = plans.list_plans()["plans"][0]
            self.assertEqual(row["ref"], path_ref("sid", "plan", "/p/plan.md"))


class ErrorRecordTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "deeplink_errors.json")
        p = mock.patch.object(config, "DEEPLINK_ERRORS_FILE", self.path)
        p.start()
        self.addCleanup(p.stop)

    def test_dedupe_count_and_cap(self):
        deeplink.record_error("DL-FILE", "file", "s1", "session.detail", "files", now=1)
        deeplink.record_error("DL-FILE", "file", "s2", "session.detail", "files", now=2)
        rows = deeplink.list_errors()
        self.assertEqual(rows["total"], 1)
        self.assertEqual(rows["errors"][0]["count"], 2)
        self.assertEqual(rows["errors"][0]["sids"], ["s1", "s2"])
        for i in range(250):
            deeplink.record_error("DL-ITEM", "item", "s1", "session.detail",
                                  "item%d" % i, now=10 + i)
        rows = deeplink.list_errors()
        self.assertEqual(rows["total"], deeplink.MAX_ERRORS)
        resolvers = {r["resolver"] for r in rows["errors"]}
        self.assertNotIn("item0", resolvers)      # oldest `last` evicted
        self.assertIn("item249", resolvers)

    def test_rejects_paths_and_tokens(self):
        for args in (("NOPE", "file", "s1", "session", "files"),
                     ("DL-FILE", "nope", "s1", "session", "files"),
                     ("DL-FILE", "file", "s1", "../escape", "files"),
                     ("DL-FILE", "file", "s1", "session", "a/b"),
                     ("DL-FILE", "file", "/etc/passwd", "session", "files"),
                     ("DL-FILE", "file", "s1", "abcdef0123456789", "files"),
                     ("DL-FILE", "file", "abcdef0123456789", "session", "files")):
            with self.subTest(args=args), self.assertRaises(ValueError):
                deeplink.record_error(*args)

    def test_file_never_holds_a_path_or_token(self):
        deeplink.record_error("DL-FILE", "file", "s1", "session.detail", "files")
        with open(self.path) as fh:
            raw = fh.read()
        self.assertNotIn("/", raw)
        self.assertNotIn(path_ref("s1", "file", "/secret/path.py"), raw)


class DeeplinkServerTests(_ServerCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp()
        self.errfile = os.path.join(self.tmp, "deeplink_errors.json")
        for name, value in (("DEEPLINK_ERRORS_FILE", self.errfile), ("AUTH", "")):
            p = mock.patch.object(config, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_shell_paths_200_no_store(self):
        for path in ("/", "/board", "/sessions", "/session/abc", "/insights",
                     "/plans", "/plans/artifacts", "/config/Models", "/help/topic",
                     "/flags", "/terminals", "/term/ttys000", "/new", "/new/folder",
                     "/pending", "/pending/x", "/board/", "/board?x=1"):
            st, body, headers = _get(self.port, path)
            self.assertEqual(st, 200, path)
            self.assertEqual(headers.get("Cache-Control"), "no-store", path)
            self.assertIn(b"<!doctype", body[:40].lower(), path)

    def test_head_matches_get_and_other_head_405(self):
        st, body, headers = _get(self.port, "/board")
        hst, hbody, hheaders = _req(self.port, "HEAD", "/board")
        self.assertEqual((hst, hbody), (200, b""))
        self.assertEqual(hheaders.get("Content-Length"), headers.get("Content-Length"))
        self.assertEqual(hheaders.get("Cache-Control"), "no-store")
        self.assertEqual(_req(self.port, "HEAD", "/")[0], 200)
        self.assertEqual(_req(self.port, "HEAD", "/api/list")[0], 405)

    def test_404s_and_dl_route_page(self):
        for path in ("/api/nope", "/vendor/../server.py"):
            st, body, _h = _get(self.port, path)
            self.assertEqual(st, 404, path)
            self.assertNotIn(b"DL-ROUTE", body, path)
        # A leading // is not a shell path (urlsplit would call it a netloc); it
        # still gets a real 404, never the SPA and never a redirect.
        st, body, _h = _get(self.port, "//evil.com/x")
        self.assertEqual(st, 404)
        self.assertNotIn(b"DEEPLINK_VIEWS", body)
        st, body, _h = _get(self.port, "/nope")
        self.assertEqual(st, 404)
        self.assertIn(b"DL-ROUTE", body)
        self.assertIn(b'href="/"', body)

    def test_no_path_reflection_xss_or_traversal(self):
        for path in (urllib.parse.quote("/<img src=x onerror=alert(1)>", safe="/"),
                     "/..%2f..%2fetc/passwd"):
            st, body, _h = _get(self.port, path)
            self.assertEqual(st, 404, path)
            self.assertNotIn(b"<img src=x", body)
            self.assertNotIn(b"..%2f", body)
        # A shell path serves the SPA for any subpath; the server must not
        # reflect the segment into the document (the client router renders it
        # with textContent in leg 2).
        st, body, _h = _get(self.port, urllib.parse.quote("/sessions/<svg onload=alert(1)>", safe="/"))
        self.assertEqual(st, 200)
        self.assertNotIn(b"<svg onload", body)

    def test_error_post_get_clear(self):
        payload = {"code": "DL-FILE", "kind": "file", "sid": "s1",
                   "view": "session.detail", "resolver": "files"}
        st, body, _h = _post(self.port, "/api/deeplink-error", payload)
        self.assertEqual(st, 200, body)
        st, body, _h = _post(self.port, "/api/deeplink-error", payload)
        self.assertEqual(st, 200)
        st, raw, _h = _get(self.port, "/api/deeplink-errors")
        data = json.loads(raw)
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["errors"][0]["count"], 2)
        st, raw, _h = _post(self.port, "/api/deeplink-errors/clear", {})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(_get(self.port, "/api/deeplink-errors")[1])["total"], 0)

    def test_error_post_refuses_bad_fields(self):
        base = {"code": "DL-FILE", "kind": "file", "sid": "s1",
                "view": "session.detail", "resolver": "files"}
        for patch in ({"code": "NOPE"}, {"kind": "nope"}, {"view": "../x"},
                      {"resolver": "a/b"}, {"sid": "/etc/passwd"},
                      {"view": "abcdef0123456789"}, {"sid": "abcdef0123456789"}):
            body = dict(base)
            body.update(patch)
            st, _b, _h = _post(self.port, "/api/deeplink-error", body)
            self.assertEqual(st, 400, patch)

    def test_proxied_cross_origin_and_readonly_refused(self):
        payload = {"code": "DL-FILE", "kind": "file", "sid": "s1",
                   "view": "session.detail", "resolver": "files"}
        auth = {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()}
        with mock.patch.object(config, "AUTH", "u:p"):
            proxied = {"Cf-Connecting-Ip": "1.2.3.4", **auth}
            self.assertEqual(_post(self.port, "/api/deeplink-error", payload, proxied)[0], 403)
            self.assertEqual(_get(self.port, "/api/deeplink-errors", proxied)[0], 403)
            cross = {"Origin": "http://evil.example", **auth}
            self.assertEqual(_post(self.port, "/api/deeplink-error", payload, cross)[0], 403)
            with mock.patch.dict(os.environ, {"TRACKER_TUNNEL_READONLY": "1"}):
                self.assertEqual(_get(self.port, "/board", proxied)[0], 200)
                self.assertEqual(_get(self.port, "/api/deeplink-errors", proxied)[0], 403)
                self.assertEqual(_post(self.port, "/api/deeplink-error", payload, proxied)[0], 403)
                self.assertEqual(_post(self.port, "/api/deeplink-errors/clear", {}, proxied)[0], 403)

    def test_api_file_and_diff_ref_only(self):
        with tempfile.TemporaryDirectory() as d:
            fp = os.path.join(d, "note.txt")
            with open(fp, "w") as fh:
                fh.write("hello")
            with mock.patch.object(_server, "resolve_ref", return_value=(fp, None)):
                st, raw, _h = _get(self.port, "/api/file?id=s1&ref=" + "a" * 16)
                self.assertEqual(st, 200)
                self.assertEqual(json.loads(raw)["content"], "hello")
            with mock.patch.object(_server, "resolve_ref", return_value=(None, "DL-FILE")):
                st, raw, _h = _get(self.port, "/api/file?id=s1&ref=" + "a" * 16)
                self.assertEqual(st, 404)
                self.assertEqual(json.loads(raw)["code"], "DL-FILE")
            # The pre-deep-link raw-path params are gone: neither is read, and a
            # request with no ref is refused before any filesystem access.
            st, raw, _h = _get(self.port, "/api/file?path=" + fp)
            self.assertEqual(st, 400)
            self.assertEqual(json.loads(raw)["code"], "DL-TOKEN")
            self.assertNotIn(b"hello", raw)
        with mock.patch.object(_server, "resolve_ref", return_value=("/x/f.py", None)), \
             mock.patch.object(_server, "drill", return_value=[{"kind": "edited"}]) as dr:
            st, raw, _h = _get(self.port, "/api/diff?id=s1&ref=" + "b" * 16)
            self.assertEqual(st, 200)
            self.assertEqual(json.loads(raw)["file"], "/x/f.py")
            dr.assert_called_once_with("s1", "diff", "/x/f.py")
        with mock.patch.object(_server, "drill", return_value=[]) as dr:
            st, raw, _h = _get(self.port, "/api/diff?id=s1&file=/x/old.py")
            self.assertEqual(st, 400)
            self.assertEqual(json.loads(raw)["code"], "DL-TOKEN")
            dr.assert_not_called()

    def test_page_carries_server_owned_policy(self):
        page = build_page()
        codes = json.loads(re.search(r"const DEEPLINK_CODES = (\{.*?\});", page).group(1))
        views = json.loads(re.search(r"const DEEPLINK_VIEWS = (\[.*?\]);", page).group(1))
        self.assertEqual(codes, deeplink.CODES)
        self.assertEqual(tuple(views), deeplink.SHELL_ROOTS)
        self.assertNotIn("__DEEPLINK_CODES__", page)
        self.assertNotIn("__SHELL_ROOTS__", page)


from aitracker import server as _server  # noqa: E402  (after the test classes' imports)


if __name__ == "__main__":
    unittest.main()