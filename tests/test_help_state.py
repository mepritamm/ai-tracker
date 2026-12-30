#!/usr/bin/env python3
"""Setup and Help live state: GET /api/help/state and help_state.state().

A step's status comes only from what this machine has: an untouched setting reads
"default" (not an achievement), a set one "done", a missing one "todo"; a step whose
prerequisite is not done is "blocked"; a non-local viewer gets "unknown" for every local
fact and never sees health, login, key, tunnel, update or local-only settings.
Also boots the real server for GET /api/help (ETag) and /api/help/state for a read-only
tunnel visitor. Stdlib only; config globals are restored after every test.
"""
import http.client
import json
import os
import threading
import unittest
from unittest import mock

import bob.config as config
from bob import help_content
from bob import help_state
from bob import server as _server
from tests.test_config_cas import _empty_env, _restore, _snap


def _write_config(data):
    with open(config.CONFIG_FILE, "w", encoding="utf-8") as fh:
        json.dump(data, fh)


class _StateCase(unittest.TestCase):
    """Local facts are stubbed so the statuses depend only on what each test sets."""

    health = {}

    def setUp(self):
        self.snap = _snap()
        self.addCleanup(_restore, self.snap)
        _empty_env()
        stubs = {
            "_health_rows": mock.Mock(side_effect=lambda: dict(self.health)),
            "_providers_any": mock.Mock(return_value=True),
            "_tunnel": mock.Mock(return_value={"on": False}),
            "_tunnel_cred": mock.Mock(return_value=False),
            "_update": mock.Mock(return_value={"kind": "git", "behind": 0, "dirty": []}),
        }
        for name, stub in stubs.items():
            p = mock.patch.object(help_state, name, stub)
            p.start()
            self.addCleanup(p.stop)
        self.stubs = stubs
        p = mock.patch("bob.accounts.openrouter_peek", return_value={"key_set": False})
        p.start()
        self.addCleanup(p.stop)


class TestStepStatus(_StateCase):
    def test_write_policy_sets_come_from_the_server(self):
        out = help_state.state(True, False)
        self.assertIn("NOTIFY_CMD", out["local_only_keys"])
        self.assertIn("OPENROUTER_API_KEY", out["local_only_keys"])
        self.assertEqual(out["secret_keys"], ["OPENROUTER_API_KEY"])

    def test_default_done_and_todo_are_distinct(self):
        st = help_state.state(True, False)["steps"]
        self.assertEqual(st["launch.terminal"]["status"], "default",
                         "an untouched TERMINAL=on is the default, not an achievement")
        self.assertEqual(st["housekeeping.clean"]["status"], "optional")   # dry-run != safe
        _write_config({"TERMINAL": False, "PENDING_CLEAN": "safe", "LIVE_WINDOW": 120})
        st = help_state.state(True, False)["steps"]
        self.assertEqual(st["launch.terminal"]["status"], "todo")
        self.assertEqual(st["housekeeping.clean"]["status"], "done")
        self.assertEqual(st["keep-running.live"]["status"], "done")
        self.assertEqual(st["keep-running.live"]["value"], 120)
        self.assertEqual(st["keep-running.live"]["default"], config.default_of("LIVE_WINDOW"))

    def test_unmet_need_blocks_the_step(self):
        self.health = {"claude-version": {"id": "claude-version", "ok": False, "detail": "missing"},
                       "claude-login": {"id": "claude-login", "ok": False, "detail": "logged out"}}
        st = help_state.state(True, False)["steps"]
        self.assertEqual(st["launch.cli"]["status"], "todo")
        self.assertEqual(st["launch.login"]["status"], "blocked")
        self.assertIn("launch.cli", st["launch.login"]["detail"])
        self.assertEqual(st["launch.login"]["needs"], ["launch.terminal", "launch.cli"])
        self.health = {"claude-version": {"id": "claude-version", "ok": True},
                       "claude-login": {"id": "claude-login", "ok": True}}
        st = help_state.state(True, False)["steps"]
        self.assertEqual(st["launch.login"]["status"], "done")

    def test_non_local_viewer_gets_unknown_and_no_local_facts(self):
        _write_config({"NOTIFY_CMD": ["/bin/echo", "private-notify-arg"]})
        self.health = {"claude-version": {"id": "claude-version", "ok": True, "detail": "secret-ish"}}
        out = help_state.state(False, True)
        self.stubs["_health_rows"].assert_not_called()
        self.stubs["_tunnel"].assert_not_called()
        self.stubs["_update"].assert_not_called()
        steps = out["steps"]
        for sid in ("launch.cli", "launch.login", "openrouter.key", "remote.start",
                    "stay-current.update", "keep-running.notify", "keep-running.notify-min"):
            self.assertEqual(steps[sid]["status"], "unknown", sid)
            self.assertNotIn("value", steps[sid], sid)
        self.assertEqual(out["cfg"]["NOTIFY_CMD"]["value"], [])
        self.assertNotIn("private-notify-arg", json.dumps(out))
        self.assertNotIn("secret-ish", json.dumps(out))
        self.assertEqual(out["viewer"], {"local": False, "readonly": True,
                                         "terminal": bool(config.TERMINAL)})

    def test_next_orders_failing_health_then_todo_then_optional(self):
        self.health = {"hook": {"id": "hook", "ok": False},
                       "claude-version": {"id": "claude-version", "ok": True},
                       "claude-login": {"id": "claude-login", "ok": True},
                       "service": {"id": "service", "ok": True},
                       "retention": {"id": "retention", "ok": True}}
        out = help_state.state(True, False)
        nxt = [n["step"] for n in out["next"]]
        self.assertLessEqual(len(nxt), 5)
        self.assertEqual(nxt[0], "launch.hook", "a failing health check comes first")
        self.assertEqual(nxt[1], "openrouter.key", "then the first required to-do")
        self.assertTrue(all(n["why"] for n in out["next"]))
        statuses = [out["steps"][s]["status"] for s in nxt[2:]]
        self.assertTrue(all(s in ("todo", "optional") for s in statuses), statuses)
        counts = out["guides"]["launch"]
        self.assertEqual(counts["total"], 5)


class TestHelpRoutes(unittest.TestCase):
    def setUp(self):
        self.snap = _snap()
        self.addCleanup(_restore, self.snap)
        _empty_env()
        self.srv = _server.Server(("127.0.0.1", 0), _server.Handler)
        self.addCleanup(self.srv.server_close)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.shutdown)

    def _get(self, path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", path, headers=headers or {})
        r = c.getresponse()
        raw = r.read()
        c.close()
        return r.status, dict(r.getheaders()), raw

    def _post(self, path, payload):
        raw = json.dumps(payload).encode()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", path, body=raw, headers={
            "Content-Type": "application/json", "Content-Length": str(len(raw))})
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def test_help_override_route_is_gone(self):
        st = self._post("/api/help/override", {
            "target": "topic:view:board", "field": "title", "value": "x"})
        self.assertIn(st, (404, 405))

    def test_help_manifest_has_etag_and_304(self):
        st, hdr, raw = self._get("/api/help")
        self.assertEqual(st, 200)
        body = json.loads(raw)
        for key in ("topics", "guides", "actions", "hints", "reference", "agents", "version"):
            self.assertIn(key, body)
        tag = hdr.get("ETag")
        self.assertTrue(tag)
        st, _, raw = self._get("/api/help", {"If-None-Match": tag})
        self.assertEqual(st, 304)

    def test_state_for_read_only_tunnel_visitor_has_no_local_fields(self):
        _write_config({"NOTIFY_CMD": ["/bin/echo", "private-notify-arg"]})
        with mock.patch.object(_server.Handler, "_readonly", return_value=True), \
                mock.patch.object(_server.Handler, "_authok", return_value=True), \
                mock.patch.object(help_state, "_health_rows") as rows:
            st, _, raw = self._get("/api/help/state", {"CF-Connecting-IP": "198.51.100.7"})
        self.assertEqual(st, 200)
        rows.assert_not_called()
        body = json.loads(raw)
        self.assertEqual(body["viewer"]["local"], False)
        self.assertEqual(body["viewer"]["readonly"], True)
        self.assertEqual(body["steps"]["launch.cli"]["status"], "unknown")
        self.assertNotIn("private-notify-arg", raw.decode())

    def test_non_local_help_manifest_drops_local_paths(self):
        with mock.patch.object(_server.Handler, "_authok", return_value=True):
            st, _, raw = self._get("/api/help", {"CF-Connecting-IP": "198.51.100.7"})
        self.assertEqual(st, 200)
        text = raw.decode()
        self.assertNotIn(os.path.expanduser("~"), text)
        self.assertNotIn(help_content.HOOK_PATH, text)
        self.assertNotIn(help_content.SETTINGS_PATH, text)
        st, _, local_raw = self._get("/api/help")
        self.assertEqual(st, 200)
        self.assertIn(help_content.HOOK_PATH, local_raw.decode())
        self.assertIn(help_content.SETTINGS_PATH, local_raw.decode())


class TestMixRolesRow(_StateCase):
    def _state(self, refusal_rows):
        _write_config({"MIX_ROLES": "implementer=vendor/1"})
        with mock.patch("bob.accounts.openrouter_peek", return_value={"key_set": True}), \
             mock.patch("bob.models.role_save_refusals", return_value=refusal_rows):
            return help_state.state(True, False)["steps"]["mix-models.mix-roles"]

    def test_mix_roles_row_goes_red_on_an_unroutable_mapping(self):
        row = self._state([("implementer", "vendor/1", "unroutable: vendor/1")])
        self.assertEqual(row["status"], "todo")
        self.assertIn("vendor/1", row["detail"])

    def test_mix_roles_row_is_green_when_healthy(self):
        row = self._state([])
        self.assertEqual(row["status"], "done")


if __name__ == "__main__":
    unittest.main()
