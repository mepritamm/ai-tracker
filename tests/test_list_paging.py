#!/usr/bin/env python3
"""Server leg of the board paging plan: the provider `limit` seam and
registry.list_page(), plus the /api/list/page route.

Covers the plan's named cases:
  * 205 Claude fixtures -> list_page(0, 24) returns the 5 older rows
    newest-first with next=None, and list_page(0, 2) -> next=2;
  * Auggie rows are in the poll, never in the older page;
  * poll ids and older pages are disjoint and cover every row;
  * plain all_sessions() still caps Claude at 200;
  * the route clamps limit to config.BOARD_PAGE and survives an offset past
    the end.

Stdlib only; every path is a temp dir/file, restored in tearDown.
"""
import http.client
import json
import os
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from unittest import mock

import aitracker.config as config
from aitracker import registry
from aitracker import server as _server
from aitracker.providers import auggie as _auggie
from aitracker.providers import claude as _claude


_PATHS = ("PROJECTS", "AUGMENT_DIR", "AUGGIE_SESSIONS", "VSCODE_WS_ROOT", "CURSOR_WS_ROOT",
          "FLAGS_FILE", "TITLES_FILE", "PINS_FILE", "HIDDEN_FILE", "NOTES_FILE",
          "TASKS_DIR", "PORT_FILE", "TOKEN_FILE", "CONFIG_FILE", "FORKS_FILE",
          "SEEN_FILE", "PLANS", "FILE_HISTORY", "INDEX_DB")
_ENV_KEYS = ("TRACKER_BOARD_INITIAL", "TRACKER_BOARD_PAGE")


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
    _claude._TAIL_MEMO.clear()
    _claude._AGENT_CACHE.clear()


def _empty_env():
    tmp = tempfile.mkdtemp(prefix="tracker-list-page-")
    config.PROJECTS = os.path.join(tmp, "projects")
    os.makedirs(config.PROJECTS)
    config.AUGMENT_DIR = os.path.join(tmp, "augment")
    config.AUGGIE_SESSIONS = os.path.join(config.AUGMENT_DIR, "sessions")
    os.makedirs(config.AUGGIE_SESSIONS)
    config.VSCODE_WS_ROOT = os.path.join(tmp, "vscode")
    os.makedirs(config.VSCODE_WS_ROOT)
    config.CURSOR_WS_ROOT = os.path.join(tmp, "cursor")
    os.makedirs(config.CURSOR_WS_ROOT)
    config.PLANS = os.path.join(tmp, "plans")
    os.makedirs(config.PLANS)
    config.FILE_HISTORY = os.path.join(tmp, "file-history")
    os.makedirs(config.FILE_HISTORY)
    config.INDEX_DB = os.path.join(tmp, "index.db")
    for name in ("FLAGS_FILE", "TITLES_FILE", "PINS_FILE", "HIDDEN_FILE", "NOTES_FILE",
                 "FORKS_FILE", "SEEN_FILE"):
        setattr(config, name, os.path.join(tmp, name + ".json"))
    config.TASKS_DIR = os.path.join(tmp, "tasks")
    os.makedirs(config.TASKS_DIR)
    config.PORT_FILE = os.path.join(tmp, "port")
    config.TOKEN_FILE = os.path.join(tmp, "token")
    config.CONFIG_FILE = os.path.join(tmp, "config.json")
    config.AUTH = ""
    for key in _ENV_KEYS:
        os.environ.pop(key, None)
    config.BOARD_INITIAL = config.resolve_board_initial({})
    config.BOARD_PAGE = config.resolve_board_page({})
    _auggie._AUGGIE_LIST_CACHE.clear()
    _claude._META_CACHE.clear()
    _claude._TAIL_MEMO.clear()
    _claude._AGENT_CACHE.clear()
    return tmp


def _write_claude(sid, mtime, prompt="go"):
    d = os.path.join(config.PROJECTS, "proj")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, sid + ".jsonl")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "user", "cwd": "/x",
                             "message": {"role": "user", "content": prompt}}) + "\n")
    os.utime(path, (mtime, mtime))
    return path


def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace("+00:00", "Z")


def _write_auggie(sid, mtime, title="Auggie", req="the request"):
    with open(os.path.join(config.AUGGIE_SESSIONS, sid + ".json"), "w", encoding="utf-8") as fh:
        json.dump({"sessionId": sid, "modified": _iso(mtime), "customTitle": title,
                   "chatHistory": [{"finishedAt": _iso(mtime - 1),
                                    "exchange": {"request_message": req, "response_text": "ok"}}]}, fh)


class _EnvCase(unittest.TestCase):
    def setUp(self):
        self.snap = _snap()
        self.addCleanup(_restore, self.snap)
        _empty_env()


class TestProviderListLimit(_EnvCase):
    def test_claude_list_takes_limit(self):
        for i in range(5):
            _write_claude("s%d" % i, 1000 + i)
        self.assertEqual(3, len(_claude.ClaudeProvider().list(limit=3)))
        self.assertEqual(5, len(_claude.ClaudeProvider().list()))

    def test_auggie_list_accepts_and_ignores_limit(self):
        for i in range(3):
            _write_auggie("a%d" % i, 1000 + i)
        self.assertEqual(3, len(_auggie.AuggieProvider().list(limit=1)))
        self.assertEqual(3, len(_auggie.AuggieProvider().list()))


class TestListPage(_EnvCase):
    def test_205_claude_rows_page_the_five_older_rows(self):
        for i in range(205):
            _write_claude("s%03d" % i, 1000 + i)
        page = registry.list_page(0, 24)
        self.assertEqual(5, page["total"])
        self.assertEqual(["s004", "s003", "s002", "s001", "s000"],
                         [r["id"] for r in page["rows"]])
        self.assertIsNone(page["next"])
        page2 = registry.list_page(0, 2)
        self.assertEqual(["s004", "s003"], [r["id"] for r in page2["rows"]])
        self.assertEqual(2, page2["next"])

    def test_auggie_rows_are_in_the_poll_not_the_older_page(self):
        _write_claude("old", 1000)
        _write_claude("new", 1002)
        _write_auggie("mid", 1001.5, title="middle")
        polled = {r["id"] for r in registry.all_sessions(include_hidden=False)}
        self.assertEqual({"old", "new", "auggie:mid"}, polled)
        page = registry.list_page(0, 10)
        self.assertEqual([], page["rows"])
        self.assertEqual(0, page["total"])
        self.assertIsNone(page["next"])

    def test_offset_past_the_end_is_empty_with_no_next(self):
        for i in range(3):
            _write_claude("s%d" % i, 1000 + i)
        page = registry.list_page(99, 24)
        self.assertEqual([], page["rows"])
        self.assertEqual(0, page["total"])
        self.assertIsNone(page["next"])

    def test_limit_zero_has_no_self_offset_loop(self):
        for i in range(205):
            _write_claude("s%03d" % i, 1000 + i)
        page = registry.list_page(0, 0)
        self.assertEqual([], page["rows"])
        self.assertIsNone(page["next"])
        self.assertEqual([], _claude.ClaudeProvider().list(limit=0))

    def test_poll_and_older_pages_cover_every_row_once(self):
        for i in range(230):
            _write_claude("s%03d" % i, 1000 + i)
        for i in range(30):
            _write_auggie("a%02d" % i, 1 + i, title="old auggie %d" % i)
        polled = registry.all_sessions(include_hidden=False)
        polled_ids = {r["id"] for r in polled}
        self.assertEqual(230, len(polled_ids))
        seen = set(polled_ids)
        offset = 0
        pages = 0
        while True:
            page = registry.list_page(offset, 24)
            pages += 1
            self.assertTrue(set(r["id"] for r in page["rows"]).isdisjoint(polled_ids))
            seen.update(r["id"] for r in page["rows"])
            if page["next"] is None:
                break
            offset = page["next"]
        self.assertEqual(260, len(seen))
        self.assertEqual(2, pages)   # 30 older Claude rows, 24 + 6

    def test_hidden_tail_poll_and_pages(self):
        for i in range(205):
            _write_claude("s%03d" % i, 1000 + i)
        for i in range(5):
            _write_auggie("a%d" % i, 1 + i, title="auggie %d" % i)
        # 10 of Claude's top 200 are hidden: poll = 190 Claude + 5 Auggie = 195.
        hidden = ["s%03d" % i for i in range(195, 205)]
        with open(config.HIDDEN_FILE, "w", encoding="utf-8") as fh:
            json.dump({sid: 1 for sid in hidden}, fh)
        polled = registry.all_sessions(include_hidden=False)
        self.assertEqual(195, len(polled))
        page = registry.list_page(0, 24)
        self.assertEqual(["s004", "s003", "s002", "s001", "s000"],
                         [r["id"] for r in page["rows"]])
        self.assertEqual(5, page["total"])

    def test_page_enriches_only_its_rows(self):
        for i in range(230):
            _write_claude("s%03d" % i, 1000 + i)
        calls = []

        class _Models:
            def _sessions(self):
                return {}

            def wrapper_label(self, *args):
                calls.append(args[0])
                return None

        with mock.patch.object(registry, "_models", return_value=_Models()):
            page = registry.list_page(0, 5)
        self.assertEqual(5, len(page["rows"]))
        self.assertEqual(5, len(calls))

    def test_plain_all_sessions_still_caps_claude_at_200(self):
        for i in range(205):
            _write_claude("s%03d" % i, 1000 + i)
        self.assertEqual(200, len(registry.all_sessions()))
        self.assertEqual(200, len(registry.all_sessions(limit=200)))
        self.assertEqual(205, len(registry.all_sessions(limit=500)))


class TestListPageRoutes(_EnvCase):
    def setUp(self):
        super().setUp()
        self.srv = _server.Server(("127.0.0.1", 0), _server.Handler)
        self.addCleanup(self.srv.server_close)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()
        self.addCleanup(self.srv.shutdown)

    def _get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", path)
        r = c.getresponse()
        raw = r.read()
        headers = {k.lower(): v for k, v in r.getheaders()}
        c.close()
        return r.status, headers, json.loads(raw)

    def test_route_pages_and_clamps_limit(self):
        for i in range(205):
            _write_claude("s%03d" % i, 1000 + i)
        st, headers, body = self._get("/api/list")
        self.assertEqual(200, st)
        self.assertEqual("1", headers.get("x-list-more"))
        st, _h, body = self._get("/api/list/page?offset=200&limit=24")
        self.assertEqual(200, st)
        self.assertEqual(5, body["total"])
        self.assertEqual([], body["rows"])
        self.assertIsNone(body["next"])
        # limit above the configured page size clamps to BOARD_PAGE (24); the
        # older set has only 5 rows, so this page ends it.
        st, _h, body = self._get("/api/list/page?offset=0&limit=999")
        self.assertEqual(200, st)
        self.assertEqual(5, len(body["rows"]))
        self.assertIsNone(body["next"])
        # a bad offset falls back to 0 rather than 500
        st, _h, body = self._get("/api/list/page?offset=nope&limit=2")
        self.assertEqual(200, st)
        self.assertEqual(["s004", "s003"], [r["id"] for r in body["rows"]])

    def test_list_header_absent_without_an_older_set(self):
        for i in range(3):
            _write_claude("s%d" % i, 1000 + i)
        st, headers, _body = self._get("/api/list")
        self.assertEqual(200, st)
        self.assertIsNone(headers.get("x-list-more"))