#!/usr/bin/env python3
"""Setup and Help text overrides: POST /api/help/override and the merge in GET /api/help.

Only prose (EDITABLE_FIELDS) is ever written or merged; only a local caller may write,
and a read-only or tunnel/proxied caller is refused before the body is read; the file is
capped; a malformed file reads as built-in text; the built-in literals the drift tests
import never change. Boots the real server on an ephemeral port. Stdlib only.
"""
import copy
import http.client
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

import aitracker.config as config
from aitracker import help_content
from aitracker import server as _server
from aitracker import store
from tests.test_config_cas import _empty_env, _restore, _snap

STEP = "step:launch.login"
TOPIC = "topic:view:board"


class _OverrideCase(unittest.TestCase):
    def setUp(self):
        self.snap = _snap()
        self.addCleanup(_restore, self.snap)
        _empty_env()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = mock.patch.object(config, "HELP_OVERRIDES_FILE", os.path.join(tmp.name, "help_overrides.json"))
        p.start()
        self.addCleanup(p.stop)
        self.srv = _server.Server(("127.0.0.1", 0), _server.Handler)
        self.addCleanup(self.srv.server_close)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.shutdown)

    def _req(self, method, path, raw=b"", headers=None):
        h = {"Content-Type": "application/json", "Content-Length": str(len(raw))}
        h.update(headers or {})
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=raw or None, headers=h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, dict(r.getheaders()), (json.loads(data) if data else None)

    def _post(self, payload, headers=None):
        st, _, body = self._req("POST", "/api/help/override", json.dumps(payload).encode(), headers)
        return st, body

    def _manifest(self):
        st, hdr, body = self._req("GET", "/api/help")
        self.assertEqual(st, 200)
        return hdr.get("ETag"), body

    def _step(self, manifest, target=STEP):
        return help_content.merged_item(manifest, target)

    def _write_file(self, data):
        with open(config.HELP_OVERRIDES_FILE, "w", encoding="utf-8") as fh:
            fh.write(data if isinstance(data, str) else json.dumps(data))


class TestOverrideWrites(_OverrideCase):
    def test_set_then_get_shows_merged_text_and_edit_record(self):
        tag0, _ = self._manifest()
        st, body = self._post({"target": STEP, "field": "body", "value": "My own words.\nLine two."})
        self.assertEqual(st, 200)
        self.assertEqual(body["item"]["body"], "My own words.\nLine two.")
        self.assertEqual(body["edits"]["fields"], ["body"])
        self.assertFalse(body["edits"]["builtin_changed"])
        tag1, m = self._manifest()
        self.assertEqual(self._step(m)["body"], "My own words.\nLine two.")
        self.assertIn(STEP, m["edits"])
        self.assertNotEqual(tag0, tag1, "the ETag must change after a write")

    def test_reset_field_and_reset_item_restore_built_in(self):
        builtin = help_content.builtin_item(TOPIC)
        self._post({"target": TOPIC, "field": "title", "value": "Mine"})
        self._post({"target": TOPIC, "field": "summary", "value": "Also mine"})
        st, body = self._post({"target": TOPIC, "field": "title", "reset": True})
        self.assertEqual(st, 200)
        self.assertEqual(body["item"]["title"], builtin["title"])
        self.assertEqual(body["item"]["summary"], "Also mine")
        st, body = self._post({"target": TOPIC, "reset": True})
        self.assertEqual(st, 200)
        self.assertEqual(body["item"]["summary"], builtin["summary"])
        self.assertIsNone(body["edits"])
        self.assertEqual(store.load_help_overrides().get("entries"), {})

    def test_empty_value_is_a_reset(self):
        self._post({"target": "hint:board", "field": "text", "value": "My hint"})
        st, body = self._post({"target": "hint:board", "field": "text", "value": "   "})
        self.assertEqual(st, 200)
        self.assertEqual(body["item"]["text"], help_content.HINTS["board"])

    def test_unknown_target_is_404(self):
        st, body = self._post({"target": "step:launch.nope", "field": "body", "value": "x"})
        self.assertEqual((st, body["error"]), (404, "unknown help item"))

    def test_non_editable_fields_are_refused(self):
        for field in ("check", "action", "agent", "needs", "id"):
            st, _ = self._post({"target": STEP, "field": field, "value": "x"})
            self.assertEqual(st, 400, field)
        self.assertFalse(os.path.exists(config.HELP_OVERRIDES_FILE))

    def test_bad_values_are_400(self):
        too_long = "x" * (help_content.FIELD_MAX["title"] + 1)
        for payload in ({"target": STEP, "field": "title", "value": too_long},
                        {"target": STEP, "field": "title", "value": "two\nlines"},
                        {"target": STEP, "field": "body", "value": "bell\x07"},
                        {"target": STEP, "field": "body", "value": 7},
                        {"target": STEP, "field": "body"}):
            st, _ = self._post(payload)
            self.assertEqual(st, 400, payload)
        self.assertFalse(os.path.exists(config.HELP_OVERRIDES_FILE))

    def test_full_file_is_413(self):
        filler = {"step:gone.%d" % i: {"body": {"text": "y" * 1000, "at": 1, "base": ""}}
                  for i in range(300)}
        self._write_file({"version": 1, "entries": filler})
        st, body = self._post({"target": STEP, "field": "body", "value": "z"})
        self.assertEqual(st, 413)
        self.assertIn("full", body["error"])
        self.assertNotIn(STEP, store.load_help_overrides()["entries"])

    def test_oversized_request_is_413_before_reading(self):
        st, _, _ = self._req("POST", "/api/help/override", b"{}",
                             {"Content-Length": str(_server.HELP_OVERRIDE_BODY_MAX + 1)})
        self.assertEqual(st, 413)


class TestOverrideGuards(_OverrideCase):
    def test_read_only_is_refused_before_the_body(self):
        with mock.patch.object(_server.Handler, "_readonly", return_value=True):
            st, _, body = self._req("POST", "/api/help/override", b"not json")
        self.assertEqual(st, 403)
        self.assertTrue(body.get("readonly"))

    def test_tunnel_or_proxied_caller_is_refused_before_the_body(self):
        with mock.patch.object(_server.Handler, "_readonly", return_value=False), \
                mock.patch.object(_server.Handler, "_authok", return_value=True):
            for hdr in ({"CF-Connecting-IP": "198.51.100.7"}, {"X-Forwarded-For": "1.2.3.4"}):
                st, _, body = self._req("POST", "/api/help/override", b"not json", hdr)
                self.assertEqual(st, 403, hdr)
                self.assertIn("refused", body["error"])
        self.assertFalse(os.path.exists(config.HELP_OVERRIDES_FILE))

    def test_cross_origin_is_refused(self):
        st, body = self._post({"target": STEP, "field": "body", "value": "x"},
                              {"Origin": "https://evil.example"})
        self.assertEqual(st, 403)
        self.assertFalse(os.path.exists(config.HELP_OVERRIDES_FILE))


class TestOverrideMerge(_OverrideCase):
    def test_hand_written_non_prose_keys_are_never_merged(self):
        self._write_file({"version": 1, "entries": {STEP: {
            "check": {"text": "always"}, "needs": {"text": "x"}, "agent": {"text": "cli"},
            "body": {"text": "Hand edit", "at": 5, "base": help_content.base_hash(STEP, "body")}}}})
        _, m = self._manifest()
        step = self._step(m)
        builtin = help_content.builtin_item(STEP)
        self.assertEqual(step["body"], "Hand edit")
        self.assertEqual(list(step["check"]), list(builtin["check"]))
        self.assertEqual(step["needs"], builtin["needs"])
        self.assertEqual(m["edits"][STEP]["fields"], ["body"])

    def test_malformed_file_reads_as_built_in(self):
        self._write_file("{not json")
        _, m = self._manifest()
        self.assertEqual(m["edits"], {})
        self.assertEqual(self._step(m)["body"], help_content.builtin_item(STEP)["body"])
        st, _ = self._post({"target": STEP, "field": "body", "value": "x"})
        self.assertEqual(st, 503, "a write never replaces an unreadable file")

    def test_stale_target_is_counted_not_shown(self):
        self._write_file({"version": 1, "entries": {"step:launch.gone": {"body": {"text": "old"}}}})
        _, m = self._manifest()
        self.assertEqual(m["stale_overrides"], 1)
        self.assertNotIn("step:launch.gone", m["edits"])

    def test_builtin_changed_when_base_hash_differs(self):
        self._write_file({"version": 1, "entries": {STEP: {
            "body": {"text": "Mine", "at": 5, "base": "0" * 40}}}})
        _, m = self._manifest()
        self.assertTrue(m["edits"][STEP]["builtin_changed"])

    def test_builtin_changed_carries_the_current_builtin_text(self):
        self._write_file({"version": 1, "entries": {STEP: {
            "body": {"text": "Mine", "at": 5, "base": "0" * 40}}}})
        _, m = self._manifest()
        self.assertEqual(m["edits"][STEP]["builtin"]["body"],
                         help_content.builtin_item(STEP)["body"])

    def test_manifest_exposes_the_edit_allowlist_and_limits(self):
        _, m = self._manifest()
        self.assertEqual(m["editable"]["step"], ["title", "body"])
        self.assertEqual(m["editable"]["hint"], ["text"])
        self.assertEqual(m["field_max"]["body"], help_content.FIELD_MAX["body"])
        self.assertEqual(m["field_max"]["title"], help_content.FIELD_MAX["title"])

    def test_built_in_literals_are_unaffected_by_the_file(self):
        before = copy.deepcopy(help_content.GUIDES)
        st, _ = self._post({"target": STEP, "field": "body", "value": "Edited through the route"})
        self.assertEqual(st, 200)
        self._manifest()
        self.assertEqual(help_content.GUIDES, before)
        self.assertEqual(help_content.builtin_item(STEP)["body"], before[1]["steps"][2]["body"])


if __name__ == "__main__":
    unittest.main()
