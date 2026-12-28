#!/usr/bin/env python3
"""Compare-and-set coverage for POST /api/config's optional `expect` field.

Setup and Help previews a value, then sends it back as `expect` so an Undo in one tab
cannot clobber a change another tab saved in between. The route contract:

  * expect absent              -> ordinary save (no comparison)
  * expect valid + matches     -> ordinary save
  * expect valid + stale       -> 409 {"error":"changed","key","current"}, no write
  * expect invalid             -> 400, no write

NOTIFY_CMD is the one value that must never be echoed back to a non-local viewer, so its
stale-409 `current` is blanked to []. A proxied NOTIFY_CMD write is already refused 403 by
the LOCAL_ONLY_KEYS gate before CAS runs; the blanking is reached by the read-only viewer
condition (`_readonly()`), which is the non-local path this file exercises.

Boots the REAL server on an ephemeral port, same harness idiom as tests/test_cr_routes.py.
Stdlib only; every server/temp path is torn down via addCleanup.
"""
import http.client
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

import aitracker.config as config
from aitracker import server as _server
from aitracker.providers import auggie as _auggie
from aitracker.providers import claude as _claude


_PATHS = ("PROJECTS", "AUGMENT_DIR", "AUGGIE_SESSIONS", "VSCODE_WS_ROOT", "CURSOR_WS_ROOT",
          "FLAGS_FILE", "TITLES_FILE", "PINS_FILE", "NOTES_FILE", "TASKS_DIR", "PORT_FILE",
          "TOKEN_FILE", "CONFIG_FILE", "FORKS_FILE", "HIDDEN_FILE")
_ENV_KEYS = ("TRACKER_MAX_TERMS", "TRACKER_TERM_APP", "TRACKER_TERM_ALLOW",
             "TRACKER_BOARD_INITIAL", "TRACKER_BOARD_PAGE")


def _snap():
    s = {k: getattr(config, k) for k in _PATHS}
    s["AUTH"] = config.AUTH
    s["_cfg"] = {k: getattr(config, k) for k in config._PLAIN_ATTR_KEYS}
    s["_env"] = {k: os.environ.get(k) for k in _ENV_KEYS}
    return s


def _restore(s):
    for k in _PATHS:
        setattr(config, k, s[k])
    config.AUTH = s["AUTH"]
    for k, v in s["_cfg"].items():
        setattr(config, k, v)
    for k, v in s["_env"].items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    _auggie._AUGGIE_LIST_CACHE.clear()
    _claude._META_CACHE.clear()


def _empty_env():
    """Repoint every data path at fresh temp locations; CONFIG_FILE is a mktemp path that
    is deliberately never created, so each test starts from built-in defaults."""
    config.PROJECTS = tempfile.mkdtemp()
    config.AUGMENT_DIR = tempfile.mkdtemp()
    config.AUGGIE_SESSIONS = os.path.join(config.AUGMENT_DIR, "sessions")
    os.makedirs(config.AUGGIE_SESSIONS)
    config.VSCODE_WS_ROOT = tempfile.mkdtemp()
    config.CURSOR_WS_ROOT = tempfile.mkdtemp()
    config.FLAGS_FILE = tempfile.mktemp(suffix=".json")
    config.TITLES_FILE = tempfile.mktemp(suffix=".json")
    config.PINS_FILE = tempfile.mktemp(suffix=".json")
    config.HIDDEN_FILE = tempfile.mktemp(suffix=".json")
    config.NOTES_FILE = tempfile.mktemp(suffix=".json")
    config.TASKS_DIR = tempfile.mkdtemp()
    config.PORT_FILE = tempfile.mktemp()
    config.TOKEN_FILE = tempfile.mktemp()
    config.CONFIG_FILE = tempfile.mktemp(suffix=".json")
    config.FORKS_FILE = tempfile.mktemp(suffix=".json")
    config.AUTH = ""
    for _k in ("TRACKER_BOARD_INITIAL", "TRACKER_BOARD_PAGE"):
        os.environ.pop(_k, None)
    config.BOARD_INITIAL = config.resolve_board_initial({})
    config.BOARD_PAGE = config.resolve_board_page({})
    _auggie._AUGGIE_LIST_CACHE.clear()
    _claude._META_CACHE.clear()


class _ConfigCase(unittest.TestCase):
    def setUp(self):
        self.snap = _snap()
        self.addCleanup(_restore, self.snap)
        _empty_env()
        self.srv = _server.Server(("127.0.0.1", 0), _server.Handler)
        self.addCleanup(self.srv.server_close)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()
        self.addCleanup(self.srv.shutdown)

    def _post(self, payload, headers=None):
        body = json.dumps(payload).encode()
        h = {"Content-Type": "application/json", "Content-Length": str(len(body))}
        h.update(headers or {})
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", "/api/config", body=body, headers=h)
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, json.loads(raw)

    def _saved(self):
        with open(config.CONFIG_FILE, encoding="utf-8") as fh:
            return json.load(fh)

    def _get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", path)
        r = c.getresponse()
        raw = r.read()
        headers = {k.lower(): v for k, v in r.getheaders()}
        c.close()
        return r.status, headers, json.loads(raw)


class TestConfigCompareAndSet(_ConfigCase):
    def test_matching_expect_saves(self):
        st, _ = self._post({"key": "MAX_TERMS", "value": 5})
        self.assertEqual(st, 200)
        st, j = self._post({"key": "MAX_TERMS", "value": 7, "expect": 5})
        self.assertEqual(st, 200)
        self.assertEqual(j, {"ok": True, "key": "MAX_TERMS", "value": 7, "restart": False})
        self.assertEqual(self._saved()["MAX_TERMS"], 7)

    def test_stale_expect_returns_409_with_key_and_current(self):
        self._post({"key": "MAX_TERMS", "value": 5})
        st, j = self._post({"key": "MAX_TERMS", "value": 9, "expect": 4})
        self.assertEqual(st, 409)
        self.assertEqual(j, {"error": "changed", "key": "MAX_TERMS", "current": 5})
        self.assertEqual(self._saved()["MAX_TERMS"], 5, "a stale CAS must not write")

    def test_invalid_expect_is_400_and_writes_nothing(self):
        st, j = self._post({"key": "MAX_TERMS", "value": 5, "expect": "not-an-int"})
        self.assertEqual(st, 400)
        self.assertEqual(j["error"], "invalid expected value for MAX_TERMS")
        self.assertFalse(os.path.exists(config.CONFIG_FILE))

    def test_absent_expect_overwrites_normally(self):
        self._post({"key": "MAX_TERMS", "value": 5})
        st, j = self._post({"key": "MAX_TERMS", "value": 6})
        self.assertEqual(st, 200)
        self.assertEqual(j["value"], 6)
        self.assertEqual(self._saved()["MAX_TERMS"], 6)

    def test_stale_notify_cmd_is_blanked_for_non_local_viewers(self):
        st, _ = self._post({"key": "NOTIFY_CMD", "value": ["/bin/echo", "private-value"]})
        self.assertEqual(st, 200)
        # A real proxied NOTIFY_CMD write is refused 403 by the LOCAL_ONLY_KEYS gate before
        # CAS runs. Relax that one gate for this request so the CAS defense-in-depth is
        # exercised with a genuinely non-local caller (proxy header present); the blanking
        # condition itself is `not _local_caller(self)[0]`.
        with mock.patch.object(config, "LOCAL_ONLY_KEYS",
                               config.LOCAL_ONLY_KEYS - {"NOTIFY_CMD"}):
            st, j = self._post({"key": "NOTIFY_CMD",
                                "value": ["/bin/echo", "new-value"],
                                "expect": ["/bin/echo", "stale-value"]},
                               headers={"X-Forwarded-For": "1.2.3.4"})
        self.assertEqual(st, 409)
        self.assertEqual(j, {"error": "changed", "key": "NOTIFY_CMD", "current": []})
        self.assertEqual(self._saved()["NOTIFY_CMD"], ["/bin/echo", "private-value"],
                         "a stale CAS must not write")

    def test_concurrent_same_expect_has_exactly_one_winner(self):
        """Two tabs preview the same value and save together: one 200, one 409.

        The old route did an unlocked read -> compare -> write, so a barrier that
        makes both requests read the same stored value before either writes is a
        deterministic repro: both used to pass the compare and return 200.
        """
        self._post({"key": "MAX_TERMS", "value": 5})
        real_load = _server._load_json
        gate = threading.Barrier(2)

        def both_read_first(path, default):
            data = real_load(path, default)
            if path == config.CONFIG_FILE:
                try:
                    gate.wait(timeout=5)
                except threading.BrokenBarrierError:
                    pass
            return data

        results = []

        def writer(value):
            results.append((value,) + self._post(
                {"key": "MAX_TERMS", "value": value, "expect": 5}))

        with mock.patch.object(_server, "_load_json", side_effect=both_read_first):
            threads = [threading.Thread(target=writer, args=(v,)) for v in (7, 9)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
        self.assertTrue(all(not t.is_alive() for t in threads))
        self.assertEqual(sorted(st for _, st, _ in results), [200, 409], results)
        winners = [v for v, st, _ in results if st == 200]
        self.assertEqual(len(winners), 1)
        self.assertEqual(self._saved()["MAX_TERMS"], winners[0])
        for _, st, body in results:
            if st == 409:
                self.assertEqual(body, {"error": "changed", "key": "MAX_TERMS",
                                        "current": winners[0]})


class TestBoardPagingConfig(_ConfigCase):
    def test_board_initial_rejects_out_of_range_and_round_trips(self):
        st, _ = self._post({"key": "BOARD_INITIAL", "value": 2})
        self.assertEqual(st, 400)
        st, _ = self._post({"key": "BOARD_INITIAL", "value": 61})
        self.assertEqual(st, 400)
        st, j = self._post({"key": "BOARD_INITIAL", "value": 12})
        self.assertEqual(st, 200)
        self.assertEqual(j["value"], 12)
        self.assertEqual(self._saved()["BOARD_INITIAL"], 12)
        self.assertEqual(config.BOARD_INITIAL, 12)   # live, no restart

    def test_board_page_rejects_out_of_range_and_round_trips(self):
        st, _ = self._post({"key": "BOARD_PAGE", "value": 7})
        self.assertEqual(st, 400)
        st, _ = self._post({"key": "BOARD_PAGE", "value": 101})
        self.assertEqual(st, 400)
        st, j = self._post({"key": "BOARD_PAGE", "value": 40})
        self.assertEqual(st, 200)
        self.assertEqual(j["value"], 40)
        self.assertEqual(self._saved()["BOARD_PAGE"], 40)
        self.assertEqual(config.BOARD_PAGE, 40)

    def test_list_headers_carry_the_board_defaults(self):
        st, headers, _body = self._get("/api/list")
        self.assertEqual(st, 200)
        self.assertEqual(headers.get("x-board-initial"), "8")
        self.assertEqual(headers.get("x-board-page"), "24")
        # No Claude transcripts in this env, so there is no older feed.
        self.assertIsNone(headers.get("x-list-more"))


if __name__ == "__main__":
    unittest.main()
