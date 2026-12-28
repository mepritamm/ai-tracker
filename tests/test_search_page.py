#!/usr/bin/env python3
"""Server leg of the unified typed search page (plan Part B).

Covers registry.search_everything() and GET /api/search/all:
  * Claude + Auggie session hits, plan, artifact and prompt fixtures come back
    typed, with per-type counts;
  * type= filters hits but never counts; an unknown type is an empty page;
  * marks index the query term inside the snippet;
  * offset/limit pages are disjoint and cover the result;
  * the route carries the same search-index headers as /api/search.

Plan/artifact/prompt sources are stubbed at the registry seam for the merge
tests; a separate unstubbed class covers the shared keyword-AND semantics
against a real plan file and the real artifact index. Stdlib only; temp paths
restored in tearDown.
"""
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

import aitracker.config as config
from aitracker import registry
from aitracker import server as _server
from aitracker.providers import auggie as _auggie
from aitracker.providers import claude as _claude


_PATHS = ("PROJECTS", "AUGMENT_DIR", "AUGGIE_SESSIONS", "VSCODE_WS_ROOT", "CURSOR_WS_ROOT",
          "FLAGS_FILE", "TITLES_FILE", "PINS_FILE", "HIDDEN_FILE", "NOTES_FILE",
          "TASKS_DIR", "PORT_FILE", "TOKEN_FILE", "CONFIG_FILE", "FORKS_FILE",
          "SEEN_FILE", "PLANS", "FILE_HISTORY", "INDEX_DB", "PROMPTS_FILE")


def _snap():
    s = {k: getattr(config, k) for k in _PATHS}
    s["AUTH"] = config.AUTH
    s["_cfg"] = {k: getattr(config, k) for k in config._PLAIN_ATTR_KEYS}
    return s


def _restore(s):
    for k in _PATHS:
        setattr(config, k, s[k])
    config.AUTH = s["AUTH"]
    for k, v in s["_cfg"].items():
        setattr(config, k, v)
    _auggie._AUGGIE_LIST_CACHE.clear()
    _claude._META_CACHE.clear()
    _claude._TAIL_MEMO.clear()
    _claude._AGENT_CACHE.clear()


def _empty_env():
    tmp = tempfile.mkdtemp(prefix="tracker-search-page-")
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
                 "FORKS_FILE", "SEEN_FILE", "PROMPTS_FILE"):
        setattr(config, name, os.path.join(tmp, name + ".json"))
    config.TASKS_DIR = os.path.join(tmp, "tasks")
    os.makedirs(config.TASKS_DIR)
    config.PORT_FILE = os.path.join(tmp, "port")
    config.TOKEN_FILE = os.path.join(tmp, "token")
    config.CONFIG_FILE = os.path.join(tmp, "config.json")
    config.AUTH = ""
    _auggie._AUGGIE_LIST_CACHE.clear()
    _claude._META_CACHE.clear()
    _claude._TAIL_MEMO.clear()
    _claude._AGENT_CACHE.clear()
    return tmp


def _write_claude(sid, text):
    d = os.path.join(config.PROJECTS, "proj")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, sid + ".jsonl"), "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "user", "cwd": "/x",
                             "message": {"role": "user", "content": text}}) + "\n")


def _write_auggie(sid, title, req):
    with open(os.path.join(config.AUGGIE_SESSIONS, sid + ".json"), "w", encoding="utf-8") as fh:
        json.dump({"sessionId": sid, "modified": "2026-06-27T05:48:03Z",
                   "customTitle": title,
                   "chatHistory": [{"finishedAt": "2026-06-27T05:47:50Z",
                                    "exchange": {"request_message": req, "response_text": "ok"}}]}, fh)


class _SearchCase(unittest.TestCase):
    stub_sources = True

    def setUp(self):
        self.snap = _snap()
        self.addCleanup(_restore, self.snap)
        self.tmp = _empty_env()
        registry._RANKED_MEMO.clear()
        self.addCleanup(registry._RANKED_MEMO.clear)
        # search_shared() uses the trigram index when it is imported; an empty
        # temp index would hide the fixture sessions, so make it scan instead.
        tindex_off = mock.patch.dict(sys.modules, {"aitracker.tindex": None})
        tindex_off.start()
        self.addCleanup(tindex_off.stop)
        _write_claude("cs", "needle in claude")
        _write_auggie("a", "Auggie needle", "needle in auggie")
        self.plan_path = os.path.join(self.tmp, "plan.md")
        with open(self.plan_path, "w", encoding="utf-8") as fh:
            fh.write("a needle in the plan body")
        if not self.stub_sources:
            return
        self.patches = [
            mock.patch.object(registry.plans, "list_plans", return_value={
                "plans": [{"sid": "psid", "title": "Plan title", "project": "proj",
                           "updated_at": 50, "path": self.plan_path}],
                "total": 1}),
            mock.patch.object(registry.plans, "list_artifacts", return_value={
                "artifacts": [{"sid": "asid", "title": "Artifact session", "project": "proj",
                               "updated_at": 60,
                               "artifacts": [{"title": "needle artifact", "url": "u", "at": "x"}]}],
                "total": 1}),
            mock.patch.object(registry, "load_prompts", return_value=[
                {"name": "np", "body": "needle prompt body", "uses": 1, "last": 70}]),
        ]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)


class TestSearchEverything(_SearchCase):
    def test_typed_hits_and_counts(self):
        res = registry.search_everything("needle")
        self.assertEqual({"session": 2, "plan": 1, "artifact": 1, "prompt": 1}, res["counts"])
        self.assertEqual(5, res["total"])
        self.assertEqual({"session", "plan", "artifact", "prompt"},
                         {h["type"] for h in res["hits"]})
        ids = {h["id"] for h in res["hits"] if h["type"] == "session"}
        self.assertEqual({"cs", "auggie:a"}, ids)
        for hit in res["hits"]:
            self.assertEqual({"type", "id", "title", "snippet", "marks", "mtime",
                              "project", "hidden", "open"}, set(hit))
        plan = next(h for h in res["hits"] if h["type"] == "plan")
        self.assertEqual("Plan title", plan["open"]["args"]["q"])
        artifact = next(h for h in res["hits"] if h["type"] == "artifact")
        self.assertEqual("Artifact session", artifact["open"]["args"]["q"])

    def test_type_filters_hits_but_not_counts(self):
        res = registry.search_everything("needle", type="plan")
        self.assertEqual(["plan"], [h["type"] for h in res["hits"]])
        self.assertEqual(1, res["total"])
        self.assertEqual({"session": 2, "plan": 1, "artifact": 1, "prompt": 1}, res["counts"])

    def test_unknown_type_is_an_empty_page(self):
        res = registry.search_everything("needle", type="bogus")
        self.assertEqual([], res["hits"])
        self.assertEqual(0, res["total"])
        self.assertEqual({"session": 2, "plan": 1, "artifact": 1, "prompt": 1}, res["counts"])

    def test_empty_query_is_empty(self):
        res = registry.search_everything("   ")
        self.assertEqual(0, res["total"])
        self.assertEqual([], res["hits"])
        self.assertEqual({"session": 0, "plan": 0, "artifact": 0, "prompt": 0}, res["counts"])
        self.assertFalse(res["truncated"])

    def test_marks_index_the_term_inside_the_snippet(self):
        res = registry.search_everything("needle")
        for hit in res["hits"]:
            self.assertTrue(hit["marks"], hit)
            for start, end in hit["marks"]:
                self.assertEqual("needle", hit["snippet"][start:end].lower())

    def test_offset_pages_are_disjoint_and_cover_the_result(self):
        first = registry.search_everything("needle", offset=0, limit=2)
        second = registry.search_everything("needle", offset=2, limit=2)
        third = registry.search_everything("needle", offset=4, limit=2)
        ids = [h["id"] for h in first["hits"] + second["hits"] + third["hits"]]
        self.assertEqual(5, len(ids))
        self.assertEqual(5, len(set(ids)))
        self.assertEqual(5, first["total"])
        self.assertTrue(first["truncated"])
        self.assertTrue(second["truncated"])
        self.assertFalse(third["truncated"])

    def test_marks_are_code_point_offsets(self):
        for text, term, expected in (("🚩 İstanbul plan", "plan", [[11, 15]]),
                                     ("İİ needle", "needle", [[3, 9]])):
            spans = registry._marks(text, [term])
            self.assertEqual(expected, spans)
            for start, end in spans:
                self.assertEqual(term, text[start:end])

    def test_hidden_session_is_marked_not_filtered(self):
        with open(config.HIDDEN_FILE, "w", encoding="utf-8") as fh:
            json.dump({"cs": 1}, fh)
        res = registry.search_everything("needle")
        by_id = {h["id"]: h for h in res["hits"]}
        self.assertIs(by_id["cs"]["hidden"], True)
        self.assertIs(by_id["auggie:a"]["hidden"], False)
        for hit in res["hits"]:
            if hit["type"] != "session":
                self.assertIs(hit["hidden"], False)

    def test_paged_calls_compute_the_query_once(self):
        calls = []

        def fake_search(q):
            calls.append(q)
            return []

        with mock.patch.object(registry, "search_all", side_effect=fake_search):
            registry.search_everything("needle", offset=0, limit=2)
            registry.search_everything("needle", offset=2, limit=2)
            registry.search_everything("needle", offset=4, limit=2)
        self.assertEqual(["needle"], calls)


class _UnstubbedSearchCase(_SearchCase):
    """Real plans/artifacts sources: only the session fixture and env are stubbed."""
    stub_sources = False


class TestSearchMatchSemantics(_UnstubbedSearchCase):
    def test_plan_words_split_across_the_body_are_one_hit(self):
        path = os.path.join(
            config.PLANS, "notes-of-11111111-1111-1111-1111-111111111111.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("alpha at the start\n\nbeta at the end\n")
        res = registry.search_everything("alpha beta")
        plans = [h for h in res["hits"] if h["type"] == "plan"]
        self.assertEqual(1, len(plans))
        self.assertEqual(1, res["counts"]["plan"])
        self.assertIn("alpha", plans[0]["snippet"])
        self.assertIn("beta", plans[0]["snippet"])

    def test_artifact_words_split_across_session_and_artifact_titles(self):
        class _Acc:
            def artifacts_by_session(self, limit):
                return ({"asid": [{"title": "beta artifact", "url": "u",
                                   "at": "2026-01-01T00:00:00Z"}]}, {"asid": 1})

            def status(self):
                return {"state": "ready", "built_pct": 100}

            def artifact_count(self):
                return 1

        with mock.patch.object(registry.plans, "_usage_acc", return_value=_Acc()), \
                mock.patch.object(registry.plans, "_all_sessions", return_value=[
                    {"id": "asid", "title": "alpha session", "project": "p",
                     "cwd": "/x", "mtime": 0}]):
            res = registry.search_everything("alpha beta")
        arts = [h for h in res["hits"] if h["type"] == "artifact"]
        self.assertEqual(1, len(arts))
        self.assertEqual(1, res["counts"]["artifact"])
        self.assertIn("alpha", arts[0]["snippet"])
        self.assertIn("beta", arts[0]["snippet"])


class TestSearchAllRoute(_SearchCase):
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

    def test_route_types_counts_and_headers(self):
        st, headers, body = self._get("/api/search/all?q=needle&type=session")
        self.assertEqual(200, st)
        self.assertIn("x-search-index", headers)
        self.assertEqual({"session", "plan", "artifact", "prompt"}, set(body["counts"]))
        self.assertTrue(body["hits"])
        self.assertTrue(all(h["type"] == "session" for h in body["hits"]))
        self.assertEqual(2, body["total"])

    def test_route_pages_and_marks_empty_query(self):
        st, _h, body = self._get("/api/search/all?q=needle&offset=1&limit=1")
        self.assertEqual(200, st)
        self.assertEqual(1, len(body["hits"]))
        self.assertEqual(5, body["total"])
        st, _h, body = self._get("/api/search/all?q=")
        self.assertEqual(200, st)
        self.assertEqual(0, body["total"])
        self.assertEqual([], body["hits"])

    def test_read_only_callers_get_no_prompts(self):
        with mock.patch.object(_server.Handler, "_readonly", return_value=True):
            st, _h, body = self._get("/api/search/all?q=needle")
            self.assertEqual(200, st)
            self.assertFalse(any(h["type"] == "prompt" for h in body["hits"]))
            self.assertEqual(0, body["counts"]["prompt"])
            st_prompts, _, _ = self._get("/api/prompts")
            self.assertEqual(403, st_prompts)
        st, _h, body = self._get("/api/search/all?q=needle")
        self.assertEqual(200, st)
        self.assertTrue(any(h["type"] == "prompt" for h in body["hits"]))
        self.assertEqual(1, body["counts"]["prompt"])

    def test_route_limit_is_clamped_to_200(self):
        prompts = [{"name": "p%d" % i, "body": "many", "uses": 0, "last": i}
                   for i in range(250)]
        with mock.patch.object(registry, "load_prompts", return_value=prompts):
            st, _h, body = self._get("/api/search/all?q=many&limit=999")
        self.assertEqual(200, st)
        self.assertEqual(200, len(body["hits"]))
        self.assertEqual(250, body["total"])

    def test_truncation_header_comes_from_the_index_report_only(self):
        st, headers, body = self._get("/api/search/all?q=needle&limit=2")
        self.assertEqual(200, st)
        self.assertNotIn("x-search-truncated", headers)
        self.assertIs(body["truncated"], True)