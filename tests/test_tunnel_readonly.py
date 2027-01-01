#!/usr/bin/env python3
"""Tunnel read-only mode (TUNNEL_READONLY / BOB_TUNNEL_READONLY): server.Handler's single
choke point. Remote = any non-local caller (a proxy header OR a non-loopback peer); a local
caller is never read-only. When on: every POST is denied (right after auth, before the body is
parsed) and only an exact GET allow-list is served.

Proxied calls are simulated with `Cf-Connecting-Ip` (what cloudflared adds). The non-loopback
peer case uses a stub handler, since a real socket here is always 127.0.0.1. Config / state
files are redirected to a tempdir so no test touches the real pins/flags/notes."""
import copy
import json
import os
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from urllib.parse import urlencode

import bob.config as config
from bob import server as _server
from bob.store import _save_json
from tests.test_tunnel import _ServerCase, _get, _post

PROXIED = {"Cf-Connecting-Ip": "1.2.3.4"}
CRED = "u:p"
RO_ERR = "read-only: this Bob dashboard is shared view-only"


class ReadonlyAllowlistTests(unittest.TestCase):
    def test_exact_get_allowlist(self):
        self.assertEqual(_server._RO_GET_ALLOW, frozenset((
            '/', '/api/list', '/api/session', '/api/lineage', '/api/narration',
            '/api/search', '/api/session_search', '/api/insights', '/api/diff',
            '/api/output', '/api/shell', '/api/agent', '/api/image', '/api/flags',
            '/api/tunnel', '/api/config', '/api/retention', '/api/events', '/api/help',
            '/api/help/state', '/api/plans', '/api/plan', '/api/artifacts', '/api/plans/counts',
            '/api/list/page', '/api/search/all',
            '/vendor/xterm.js', '/vendor/xterm.css',
            '/vendor/addon-fit.js', '/vendor/mermaid.min.js',
        )))

_STATE = ("TITLES_FILE", "PINS_FILE", "FLAGS_FILE", "NOTES_FILE", "TITLE_SYNC_FILE", "MODEL_KEEP_FILE", "HIDDEN_FILE")

# Every mutating route (server.py POST chain + EXTRA_POST). Bodies are inert: if the choke point
# were missing these must still not do anything dangerous (term routes get `{}` -> 400).
POST_ROUTES = [
    ("/api/title", {"session": "s1", "title": "x"}),
    ("/api/config", {"key": "LIVE_WINDOW", "value": 120}),
    ("/api/tunnel", {"key": "TUNNEL_READONLY", "value": False}),
    ("/api/tunnel/ctl", {"action": "stop"}),
    ("/api/pin", {"session": "s1", "pinned": True}),
    ("/api/hide", {"session": "s1", "hidden": True}),
    ("/api/model-keep", {"session": "s1", "model": "m"}),
    ("/api/flags", {"session": "s1", "text": "t"}),
    ("/api/flags/resolve", {"session": "s1", "id": "1"}),
    ("/api/flags/delete", {"session": "s1", "id": "1"}),
    ("/api/notes", {"session": "s1", "text": "n"}),
    ("/api/notes/push", {"session": "s1", "id": "1"}),
    ("/api/notes/next", {"session": "s1"}),
    ("/api/notes/delete", {"session": "s1", "id": "1"}),
    ("/api/session/explain", {}),
    ("/api/term/open", {}), ("/api/term/run", {}), ("/api/term/kill", {}), ("/api/term/pty", {}),
    ("/api/term/keys", {}), ("/api/term/resize", {}), ("/api/term/inject", {}), ("/api/term/close", {}),
]


class _RO(_ServerCase):
    def setUp(self):
        super().setUp()
        self._env = mock.patch.dict(os.environ)
        self._env.start()
        self.addCleanup(self._env.stop)
        os.environ.pop("BOB_TUNNEL_READONLY", None)
        self._saved = {k: getattr(config, k) for k in _STATE if hasattr(config, k)}
        self.state = tempfile.mkdtemp()
        for k in self._saved:
            setattr(config, k, os.path.join(self.state, k + ".json"))
        self.addCleanup(self._restore_state)
        config.AUTH = CRED                    # tunnel.cred() falls back to AUTH's halves
        self.secret_file = os.path.join(self.state, "secret.txt")
        with open(self.secret_file, "w") as f:
            f.write("TOP-SECRET-CONTENT")

    def _restore_state(self):
        for k, v in self._saved.items():
            setattr(config, k, v)

    def _cfg(self):
        with open(config.CONFIG_FILE) as f:
            return json.load(f)

    def ro(self, value=True):
        _save_json(config.CONFIG_FILE, {"TUNNEL_READONLY": value})

    def get(self, path, proxied=True):
        return _get(self.port, path, cred=CRED, headers=PROXIED if proxied else None)

    def post(self, path, body, proxied=True):
        return _post(self.port, path, body, cred=CRED, headers=PROXIED if proxied else None)


class TestPostDenied(_RO):
    def test_every_post_is_403_and_nothing_written(self):
        self.ro()
        cfg_before = self._cfg()
        for path, body in POST_ROUTES:
            with self.subTest(path=path):
                st, data, _h = self.post(path, body)
                self.assertEqual(st, 403, path)
                d = json.loads(data)
                self.assertEqual(d["error"], RO_ERR)
                self.assertIs(d["readonly"], True)
        self.assertEqual(self._cfg(), cfg_before)
        for k in self._saved:
            self.assertFalse(os.path.exists(getattr(config, k)), k + " must not be written")

    def test_malformed_body_still_403_not_400(self):
        """Deny-all happens before the body is parsed."""
        self.ro()
        import http.client
        import base64
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("POST", "/api/pin", body="{not json", headers={
            **PROXIED, "Authorization": "Basic " + base64.b64encode(CRED.encode()).decode()})
        r = c.getresponse()
        r.read()
        c.close()
        self.assertEqual(r.status, 403)

    def test_cannot_disable_readonly_via_tunnel(self):
        self.ro()
        st, _d, _h = self.post("/api/tunnel", {"key": "TUNNEL_READONLY", "value": False})
        self.assertEqual(st, 403)
        self.assertIs(self._cfg()["TUNNEL_READONLY"], True)

    def test_unauthenticated_is_401_not_403(self):
        self.ro()
        st, _d, _h = _post(self.port, "/api/pin", {"session": "s"}, headers=PROXIED)
        self.assertEqual(st, 401)

    def test_login_still_works(self):
        self.ro()
        st, _d, _h = _post(self.port, "/login", {"user": "u", "pass": "p"}, headers=PROXIED)
        self.assertEqual(st, 200)


class TestGetAllowList(_RO):
    def test_file_route_blocked_and_secret_absent(self):
        self.ro()
        st, data, _h = self.get("/api/file?id=s1&ref=" + "a" * 16)
        self.assertEqual(st, 403)
        self.assertNotIn(b"TOP-SECRET-CONTENT", data)

    def test_reveal_and_term_gets_blocked(self):
        self.ro()
        for path in ("/api/tunnel/reveal", "/api/term/list", "/api/term/status", "/api/term/stream",
                     "/api/term/screen", "/api/term/raw", "/api/term/cwds"):
            with self.subTest(path=path):
                st, data, _h = self.get(path)
                self.assertEqual(st, 403)
                self.assertIs(json.loads(data)["readonly"], True)

    def test_unknown_get_is_403_not_404(self):
        self.ro()
        st, _d, _h = self.get("/api/not-a-route")
        self.assertEqual(st, 403)

    def test_allow_listed_gets_served(self):
        self.ro()
        for path in ("/", "/api/list", "/api/flags", "/api/tunnel", "/api/config"):
            with self.subTest(path=path):
                st, _d, _h = self.get(path)
                self.assertEqual(st, 200, path)

    def test_session_route_reaches_its_handler(self):
        """Allow-listed -> the route's own 404 for an unknown id, not the read-only 403."""
        self.ro()
        st, _d, _h = self.get("/api/session?id=no-such-session")
        self.assertEqual(st, 404)

    def test_wrapper_choices_refused_to_readonly_tunnel(self):
        self.ro()
        st, data, _h = self.get("/api/session/wrapper?id=unknown")
        self.assertEqual(st, 403)
        self.assertTrue(json.loads(data)["readonly"])

    def test_vendor_exact_paths_served_via_tunnel(self):
        self.ro()
        for name in ("xterm.js", "xterm.css", "addon-fit.js", "mermaid.min.js"):
            with self.subTest(name=name):
                st, _d, _h = self.get("/vendor/" + name)
                self.assertEqual(st, 200, name)

    def test_other_vendor_path_blocked(self):
        self.ro()
        st, _d, _h = self.get("/vendor/anything-else.js")
        self.assertEqual(st, 403)

    def test_login_page_for_unauthenticated(self):
        self.ro()
        st, _d, _h = _get(self.port, "/", headers=PROXIED)     # no cred -> styled login page
        self.assertEqual(st, 200)

    def test_unauthenticated_api_is_401(self):
        self.ro()
        st, _d, _h = _get(self.port, "/api/list", headers=PROXIED)
        self.assertEqual(st, 401)


class TestListHeader(_RO):
    def test_list_sets_header_and_skips_term_count(self):
        self.ro()
        with mock.patch.object(_server, "_term_count", side_effect=AssertionError("must not be called")):
            st, _d, h = self.get("/api/list")
        self.assertEqual(st, 200)
        self.assertEqual(h.get("X-Read-Only"), "1")
        self.assertNotIn("X-Term-Count", h)

    def test_header_absent_locally_even_when_on(self):
        self.ro()
        st, _d, h = self.get("/api/list", proxied=False)
        self.assertEqual(st, 200)
        self.assertNotIn("X-Read-Only", h)

    def test_header_absent_when_off(self):
        st, _d, h = self.get("/api/list")
        self.assertEqual(st, 200)
        self.assertNotIn("X-Read-Only", h)


class TestFailClosed(_RO):
    def test_corrupt_config_is_readonly(self):
        with open(config.CONFIG_FILE, "w") as f:
            f.write("{not json")
        st, data, _h = self.post("/api/pin", {"session": "s"})
        self.assertEqual(st, 403)
        self.assertIs(json.loads(data)["readonly"], True)

    def test_corrupt_config_tunnel_status_reports_readonly(self):
        with open(config.CONFIG_FILE, "w") as f:
            f.write("{not json")
        st, data, _h = self.get("/api/tunnel", proxied=False)
        self.assertEqual(st, 200)
        self.assertIs(json.loads(data)["readonly"], True)

    def test_non_dict_config_is_readonly_but_list_served(self):
        with open(config.CONFIG_FILE, "w") as f:
            f.write("[]")
        # Hermetic: don't scan the real ~/.claude (slow cold -> 5s client timeout under load).
        for k in ("PROJECTS", "AUGMENT_DIR"):
            p = mock.patch.object(config, k, self.state)
            p.start()
            self.addCleanup(p.stop)
        st, _d, h = self.get("/api/list")
        self.assertEqual(st, 200)
        self.assertEqual(h.get("X-Read-Only"), "1")
        self.assertEqual(self.post("/api/pin", {"session": "s"})[0], 403)

    def test_string_true_is_readonly(self):
        self.ro("true")
        self.assertEqual(self.post("/api/pin", {"session": "s"})[0], 403)

    def test_env_floor_beats_config_false(self):
        self.ro(False)
        os.environ["BOB_TUNNEL_READONLY"] = "1"
        self.assertEqual(self.post("/api/pin", {"session": "s"})[0], 403)

    def test_missing_config_file_is_not_readonly(self):
        self.assertFalse(os.path.exists(config.CONFIG_FILE))
        self.assertEqual(_server._load_config_strict(), {})
        self.assertEqual(self.post("/api/pin", {"session": "s"})[0], 200)

    def test_strict_loader_raises_on_bad_files(self):
        for text in ("{not json", "[]", '"x"'):
            with open(config.CONFIG_FILE, "w") as f:
                f.write(text)
            with self.subTest(text=text), self.assertRaises((ValueError, OSError)):
                _server._load_config_strict()

    def test_readonly_exception_fails_closed(self):
        class H:
            client_address = ("1.2.3.4", 1)
            headers = {}
        with mock.patch.object(_server, "_load_config_strict", side_effect=RuntimeError("boom")):
            self.assertTrue(_server.Handler._readonly(H()))


class TestCallerIdentity(_RO):
    """Remote = proxy header OR non-loopback peer. Local is never read-only."""

    class _Stub:
        def __init__(self, ip, headers=None):
            self.client_address = (ip, 5555)
            self.headers = headers or {}

    def test_non_loopback_peer_without_headers_is_readonly(self):
        self.ro()
        self.assertTrue(_server.Handler._readonly(self._Stub("192.168.1.5")))

    def test_non_loopback_peer_when_off_is_not(self):
        self.assertFalse(_server.Handler._readonly(self._Stub("192.168.1.5")))

    def test_loopback_without_headers_never_readonly(self):
        self.ro()
        os.environ["BOB_TUNNEL_READONLY"] = "1"
        self.assertFalse(_server.Handler._readonly(self._Stub("127.0.0.1")))

    def test_loopback_with_proxy_header_is_readonly(self):
        self.ro()
        self.assertTrue(_server.Handler._readonly(self._Stub("127.0.0.1", {"X-Forwarded-For": "9.9.9.9"})))

    def test_local_caller_lives_in_server_and_is_aliased_in_term_launch(self):
        from bob import term_launch
        self.assertIs(term_launch._local_caller, _server._local_caller)
        self.assertIs(term_launch._PROXY_HEADERS, _server._PROXY_HEADERS)


class TestGuards(_RO):
    def test_default_off_allows_proxied_post(self):
        self.assertEqual(self.post("/api/pin", {"session": "s1", "pinned": True})[0], 200)

    def test_localhost_post_ok_when_on(self):
        self.ro()
        self.assertEqual(self.post("/api/pin", {"session": "s1", "pinned": True}, proxied=False)[0], 200)

    def test_localhost_file_ok_when_on(self):
        self.ro()
        # The only file selector is the session-salted ref; the server resolves
        # it before the route's own local/read-only checks.
        with mock.patch.object(_server, "resolve_ref", return_value=(self.secret_file, None)):
            st, data, _h = self.get("/api/file?id=s1&ref=" + "a" * 16, proxied=False)
        self.assertEqual(st, 200)
        self.assertIn(b"TOP-SECRET-CONTENT", data)

    def test_validator_rejects_non_bool(self):
        st, _d, _h = self.post("/api/tunnel", {"key": "TUNNEL_READONLY", "value": "yes"}, proxied=False)
        self.assertEqual(st, 400)

    def test_config_route_rejects_the_key(self):
        st, _d, _h = self.post("/api/config", {"key": "TUNNEL_READONLY", "value": True}, proxied=False)
        self.assertEqual(st, 400)

    def test_tunnel_post_echoes_value_and_locked(self):
        st, d, _h = self.post("/api/tunnel", {"key": "TUNNEL_READONLY", "value": True}, proxied=False)
        self.assertEqual(st, 200)
        j = json.loads(d)
        self.assertIs(j["value"], True)
        self.assertIs(j["locked"], False)
        self.assertIs(j["restart"], False)

    def test_env_lock_reported_and_value_cannot_be_lowered(self):
        os.environ["BOB_TUNNEL_READONLY"] = "1"
        st, d, _h = self.post("/api/tunnel", {"key": "TUNNEL_READONLY", "value": False}, proxied=False)
        self.assertEqual(st, 200)
        j = json.loads(d)
        self.assertIs(j["value"], True)
        self.assertIs(j["locked"], True)

    def test_tunnel_public_reports_readonly_and_env_lock(self):
        d = json.loads(self.get("/api/tunnel", proxied=False)[1])
        self.assertIs(d["readonly"], False)
        self.assertIs(d["readonly_env"], False)
        os.environ["BOB_TUNNEL_READONLY"] = "1"
        d = json.loads(self.get("/api/tunnel", proxied=False)[1])
        self.assertIs(d["readonly"], True)
        self.assertIs(d["readonly_env"], True)


class RemoteStaysAsItWas(unittest.TestCase):
    def setUp(self):
        from tests import _remote_fixture as fixture
        self.fixture = fixture
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.built = fixture.build(root)
        rows = fixture._session_rows(self.built["file_path"])
        for n, row in enumerate(rows):
            row["uuid"] = "fixture-row-%d" % n
        fixture._write(self.built["path"], rows)
        self.enterContext(fixture.env(root))
        self.enterContext(mock.patch.object(config, "AUTH", CRED))
        self.enterContext(mock.patch.object(config, "CONFIG_FILE", os.path.join(root, "config.json")))
        self.enterContext(mock.patch.dict(os.environ, {"BOB_TUNNEL_READONLY": "0"}))
        golden = Path(__file__).with_name("fixtures") / "remote_shapes_956453c.json"
        self.golden = json.loads(golden.read_text())["routes"]
        self.port = self.enterContext(fixture.serving())

    def callers(self):
        return [("0", self.fixture.PROXIED), ("1", self.fixture.PROXIED),
                ("0", {"Host": "foreign.invalid"})]

    def fetch(self, route, headers=None, *, raw=False, **params):
        path = route + "?" + urlencode({"id": self.built["sid"], **params})
        status, body, response_headers = _get(self.port, path, cred=CRED, headers=headers)
        if raw:
            return status, body, response_headers
        return status, json.loads(body)

    def legacy(self, route, headers, **params):
        status, body = self.fetch(route, headers, **params)
        self.assertEqual({"status": status, "shape": self.fixture.shape(body)}, self.golden[route])
        return body

    def test_rr0_authenticated_foreign_host_is_not_owner(self):
        handler = TestCallerIdentity._Stub("127.0.0.1", {"Host": "foreign.invalid"})
        self.assertTrue(_server._local_caller(handler)[0])
        self.assertFalse(_server._owner_caller(handler)[0])
        self.assertTrue(self.fetch("/api/session_search", q="alpha")[1]["deep"])
        self.assertNotIn("deep", self.fetch("/api/session_search", handler.headers, q="alpha")[1])

    def test_rr1_session_and_narration_keep_keys_and_cached_detail(self):
        data = _server.parse_any(self.built["sid"])
        saved = copy.deepcopy(data)
        with mock.patch.object(_server, "parse_any", return_value=data):
            for flag, headers in self.callers():
                os.environ["BOB_TUNNEL_READONLY"] = flag
                d = self.legacy("/api/session", headers)
                self.assertIn("```\nrm -rf /tmp/demo\n```", d["decisions"][-1]["questions"][0]["q"])
                for key in ("commands", "agents_bg", "shells"):
                    self.assertTrue(d[key][0]["id"], key)
                self.legacy("/api/narration", headers, offset=0, limit=50)
                self.assertEqual({k: v for k, v in data.items() if k != "narrative_total"}, saved)
                local = self.fetch("/api/session")[1]
                dec = local["decisions"][-1]
                self.assertEqual(dec["id"], self.built["pending_id"])
                self.assertIn("pending_more", dec)
                self.assertTrue(dec["pending_commands"])
                self.assertIn("id", local["narrative"][0])
                self.assertIn("id", local["requests"][0])
        with open(self.built["path"], "a") as log:
            log.write(json.dumps(self.fixture._tool_use(21, "toolu-second", "Bash",
                                                       {"command": "echo second"})) + "\n")
        for flag, headers in self.callers():
            os.environ["BOB_TUNNEL_READONLY"] = flag
            status, detail = self.fetch("/api/session", headers)
            self.assertEqual(status, 200)
            dec = detail["decisions"][-1]
            self.assertEqual(self.fixture.shape(dec), self.golden["/api/session"]["shape"]["decisions"][-1])
            q = dec["questions"][0]["q"]
            self.assertIn("2 calls are pending", q)
            self.assertNotIn("```", q)
            self.assertNotIn("echo second", q)
            self.assertEqual(len(self.fetch("/api/session")[1]["decisions"][-1]["pending_commands"]), 2)

    def test_a1_auggie_dispatch_extras_stay_owner_only(self):
        from tests.test_auggie_drilldown import _p26_session
        with tempfile.TemporaryDirectory() as root, mock.patch.object(config, "AUGMENT_DIR", root):
            os.mkdir(os.path.join(root, "sessions"))
            path = os.path.join(root, "sessions", "p26.json")
            Path(path).write_text(json.dumps(_p26_session()))
            sid = "auggie:p26"
            with mock.patch.object(config, "AUGGIE_SESSIONS", os.path.dirname(path)):
                data = _server.parse_any(sid)
            self.assertTrue(data)
            saved = copy.deepcopy(data)
            with mock.patch.object(_server, "parse_any", return_value=data):
                for flag, headers in [*self.callers(), ("1", {"Cf-Ray": "fixture-ray"})]:
                    os.environ["BOB_TUNNEL_READONLY"] = flag
                    status, remote = self.fetch("/api/session", headers)
                    self.assertEqual(status, 200)
                    self.assertEqual(remote["agents"], [dict(t="2026-07-01T00:00:01Z",
                        type="explore", desc="read the seam", model="")])
                    self.assertNotIn("subagent result text here", json.dumps(remote))
                status, owner = self.fetch("/api/session")
                self.assertEqual(status, 200)
                self.assertEqual((owner["agents"][0]["id"], owner["agents"][0]["result"]),
                                 ("sa1", "subagent result text here"))
                self.assertEqual(data, saved)

    def test_a2_remote_permission_uses_legacy_attribution(self):
        from bob.util import md_fence
        f = self.fixture
        generic = ("Claude Code is waiting on a permission prompt. "
                   "The tool and reason are shown only in the session's own terminal.")
        nested = Path(self.built["path"]).with_suffix("") / "subagents" / "workflow" / "agent-nested.jsonl"
        preview = "Allow **Bash**: `echo main`\n\nMain description"
        bash = f._tool_use(19, "nested", "Bash", {"command": "echo nested", "description": "Nested description"})
        read = f._tool_use(19, "read", "Read", {"file_path": "/synthetic/nested"})
        main = f._tool_use(20, "main", "Bash", {"command": "echo main", "description": "Main description"})
        for nested_row, main_rows, expected in [(read, [], ("", "", generic)),
                (bash, [], ("", "", generic + "\n\n" + md_fence("echo nested"))),
                (read, [main], ("Bash", "", preview))]:
            with self.subTest(row=nested_row["message"]["content"][0]["name"], main=bool(main_rows)):
                f._write(self.built["path"], [f._row("user", 0, "go"), *main_rows])
                f._write(nested, [nested_row])
                for flag, headers in self.callers():
                    os.environ["BOB_TUNNEL_READONLY"] = flag
                    status, remote = self.fetch("/api/session", headers)
                    self.assertEqual(status, 200)
                    dec = remote["decisions"][-1]
                    self.assertEqual((dec["tool"], dec["agent"], dec["questions"][0]["q"]), expected)

    def test_a6_remote_search_failure_matches_legacy_plain_and_deep(self):
        for exc in (ValueError("synthetic value"), RuntimeError("synthetic runtime")):
            with mock.patch.object(_server, "search_session", side_effect=exc):
                for deep in ("0", "1"):
                    status, body = self.fetch("/api/session_search", self.fixture.PROXIED,
                                              q="alpha", deep=deep)
                    self.assertEqual((status, body), (500, {"error": str(exc)}))
        status, _ = self.fetch("/api/session_search", q="alpha", deep="1", cursor="bad")
        self.assertEqual(status, 400)
        with mock.patch.object(_server, "search_session", side_effect=ValueError("synthetic parser failure")):
            status, body = self.fetch("/api/session_search", q="alpha")
            self.assertEqual((status, body), (500, {"error": "Couldn't search this session"}))

    def test_rr3_only_legacy_search_kinds_and_no_new_text(self):
        from bob import registry
        for flag, headers in self.callers():
            os.environ["BOB_TUNNEL_READONLY"] = flag
            d = self.legacy("/api/session_search", headers, q="alpha")
            self.assertTrue(d["hits"])
            self.assertTrue({h["kind"] for h in d["hits"]} <= {"narration", "prompt", "file", "command", "todo"})
            for secret in self.fixture.SECRETS.values():
                status, answer = self.fetch("/api/session_search", headers, q=secret)
                self.assertEqual((status, answer), (200, {"q": secret, "total": 0, "hits": []}))
            d = self.fetch("/api/session_search", headers, q="needle")[1]
            self.assertEqual(d, registry.search_detail_legacy(_server.parse_any(self.built["sid"]), "needle"))
            self.assertFalse(any("decision" in hit for hit in self.fetch(
                "/api/session_search", headers, q="remove the demo")[1]["hits"]))
        local = self.fetch("/api/session_search", q="remove the demo")[1]
        self.assertTrue(any("decision" in hit for hit in local["hits"]))
        for secret in self.fixture.SECRETS.values():
            self.assertTrue(self.fetch("/api/session_search", q=secret, deep=1)[1]["items"], secret)

    def test_rr4_deep_ignored_without_entering_scanner(self):
        from bob.providers.claude import ClaudeProvider
        with mock.patch.object(_server, "scan_session", side_effect=AssertionError("remote scan"),
                               create=True) as scan, mock.patch.object(
                ClaudeProvider, "scan_items", side_effect=AssertionError("remote scanner")) as items:
            for flag, headers in self.callers():
                os.environ["BOB_TUNNEL_READONLY"] = flag
                plain = self.fetch("/api/session_search", headers, q="alpha", raw=True)[:2]
                deep = self.fetch("/api/session_search", headers, q="alpha", raw=True, deep=1, cursor=":0:0")[:2]
                self.assertEqual(deep, plain)
            scan.assert_not_called()
            items.assert_not_called()
        self.assertTrue(self.fetch("/api/session_search", q="alpha", deep=1)[1]["items"])

    def test_rr5_output_keeps_existing_drills_and_caps(self):
        f = self.fixture
        rows = f._session_rows(self.built["file_path"])
        rows[10]["message"]["content"][0]["input"]["command"] = "x" * 4100
        f._write(self.built["path"], rows)
        for flag, headers in self.callers():
            os.environ["BOB_TUNNEL_READONLY"] = flag
            cmds = self.fetch("/api/session", headers)[1]["commands"]
            cid = next(c["id"] for c in cmds if c["cmd"] == "echo alpha-one")
            self.assertEqual(self.legacy("/api/output", headers, cmd=cid, full=1),
                             {"cmd": "echo alpha-one", "out": "alpha-one", "ok": True})
            self.assertEqual(self.legacy("/api/output", headers, cmd="toolu-agent-read"),
                             {"cmd": "", "out": "", "ok": True})
            self.assertEqual(self.legacy("/api/output", headers, cmd=f._MCP_ID)["cmd"], "")
            capped = self.legacy("/api/output", headers, cmd=f._LONG_ID)
            self.assertEqual((len(capped["cmd"]), len(capped["out"])), (4000, 20000))
            self.assertNotIn(f.SECRETS["long_output"], capped["out"])
            local = self.fetch("/api/output", cmd=f._LONG_ID)[1]
            self.assertEqual(len(local["cmd"]), 4100)
            self.assertIn(f.SECRETS["long_output"], local["out"])
            self.assertEqual(self.fetch("/api/output", cmd=f._MCP_ID)[1]["input"]["token"], f.SECRETS["mcp_input"])

    def test_rr6_agent_full_is_ignored(self):
        for flag, headers in self.callers():
            os.environ["BOB_TUNNEL_READONLY"] = flag
            agent = self.built["agent"]
            d = self.legacy("/api/agent", headers, agent=agent)
            self.assertEqual(len(d["messages"]), 50)
            self.assertNotIn("agent message 09", [m["text"] for m in d["messages"]])
            self.assertEqual(self.fetch("/api/agent", headers, agent=agent, raw=True)[:2],
                             self.fetch("/api/agent", headers, agent=agent, raw=True, full=1, at="x", **{"from": 0})[:2])
            self.assertTrue(self.fetch("/api/agent", agent=agent, full=1)[1]["steps"])

    def test_rr7_diff_keeps_legacy_operation_shape(self):
        for flag, headers in self.callers():
            os.environ["BOB_TUNNEL_READONLY"] = flag
            ref = self.fetch("/api/session", headers)[1]["files"][0]["ref"]
            self.assertTrue(self.legacy("/api/diff", headers, ref=ref, full=1)["ops"])
            self.assertEqual(self.fetch("/api/diff", ref=ref)[1]["ops"][0]["id"], self.fixture._WRITE_ID)

    def test_rr9_thinking_is_refused_before_touching_transcript(self):
        for flag, headers in self.callers():
            os.environ["BOB_TUNNEL_READONLY"] = flag
            with mock.patch("bob.providers.claude.open", create=True, wraps=open) as file_open:
                status, result = self.fetch("/api/thinking", headers, ref=":0:0", key="ignored")
            self.assertEqual(status, 403)
            self.assertEqual(set(result), {"error"})
            file_open.assert_not_called()
        marker = self.fixture.SECRETS["thinking"]
        hit = self.fetch("/api/session_search", q=marker, deep=1)[1]["items"][0]
        self.assertEqual(hit["kind"], "thinking")
        status, d, h = self.fetch("/api/thinking", ref=hit["ref"], key=hit["key"], raw=True)
        self.assertEqual((status, h.get("Cache-Control"), json.loads(d)["text"]), (200, "no-store", marker))


if __name__ == "__main__":
    unittest.main()
