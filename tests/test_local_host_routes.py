"""_local_caller refuses a non-loopback Host (DNS rebinding) on every local-only route family;
loopback Hosts still work. Same policy as term_gate.guard: not applied when BOB_AUTH is set."""
import http.client
import json
import os
import tempfile
import unittest
from unittest import mock

from bob import config, models, term_gate, term_launch
from bob import server as _server
from tests import gate_fixture
from tests.test_cr_routes import _ServerCase

ROUTES = (("GET", "/api/pending"), ("GET", "/api/pending/item?id=x"), ("POST", "/api/pending/run"),
          ("GET", "/api/scheduler"), ("POST", "/api/scheduler"), ("GET", "/api/update"),
          ("POST", "/api/update/fetch"), ("POST", "/api/update/apply"),
          ("GET", "/api/service"), ("POST", "/api/service"))


class HostTests(_ServerCase):
    def setUp(self):
        super().setUp()
        d = tempfile.mkdtemp()
        for k, v in (("PENDING_FILE", os.path.join(d, "pending.json")), ("PENDING_LOCK", os.path.join(d, "p.lock")),
                     ("PENDING_LOG", os.path.join(d, "p.log")), ("AUTH", ""),
                     ("CONFIG_FILE", os.path.join(d, "config.json"))):
            p = mock.patch.object(config, k, v)
            p.start()
            self.addCleanup(p.stop)
        for n, rv in (("run_async", False), ("update_fetch", {}), ("update_apply", (200, {})),
                      ("sched_install", 0), ("sched_uninstall", 0), ("start_restart", None),
                      ("svc_install", 0), ("svc_uninstall", 0), ("svc_spawn_deferred", None)):
            p = mock.patch.object(_server, n, return_value=rv)
            p.start()
            self.addCleanup(p.stop)
        for n in ("update_status", "_sched_body", "_svc_body"):
            p = mock.patch.object(_server, n, return_value={})
            p.start()
            self.addCleanup(p.stop)

    def req(self, method, path, host, payload=None, origin=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        body = json.dumps(payload or {}).encode() if method == "POST" else None
        h = {"Host": host}
        if origin is not None:
            h["Origin"] = origin
        if config.AUTH:
            import base64
            h["Authorization"] = "Basic " + base64.b64encode(config.AUTH.encode()).decode()
        if body is not None:
            h.update({"Content-Type": "application/json", "Content-Length": str(len(body))})
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        r.read()
        c.close()
        return r.status

    def test_foreign_host_refused_everywhere(self):
        for m, p in ROUTES:
            self.assertEqual(self.req(m, p, "evil.example", {"action": "install"}), 403, p)
            self.assertEqual(self.req(m, p, "evil.example:%d" % self.port, {"action": "install"}), 403, p)

    def test_config_safe_refused_for_foreign_host(self):
        self.assertEqual(self.req("POST", "/api/config", "evil.example", {"key": "PENDING_CLEAN", "value": "safe"}), 403)

    def test_loopback_hosts_still_work(self):
        for host in ("localhost:%d" % self.port, "127.0.0.1:%d" % self.port):
            for m, p in ROUTES:
                self.assertNotEqual(self.req(m, p, host, {"action": "install"}), 403, (host, p))

    def _origins(self):
        hp = "127.0.0.1:%d" % self.port
        return hp, ("http://evil.example", "null", "http://localhost:9999", "http://127.0.0.1:%d" % (self.port + 1),
                    "http://evil.example:%d" % self.port)

    def test_cross_origin_refused_everywhere(self):
        hp, bad = self._origins()
        for auth in ("", "u:p"):
            with mock.patch.object(config, "AUTH", auth):
                for o in bad:
                    for m, p in ROUTES:
                        self.assertEqual(self.req(m, p, hp, {"action": "install"}, origin=o), 403, (auth, o, p))
                    self.assertEqual(self.req("POST", "/api/config", hp,
                                              {"key": "PENDING_CLEAN", "value": "safe"}, origin=o), 403, (auth, o))
        self.assertFalse(os.path.exists(config.CONFIG_FILE))

    def test_same_origin_and_absent_origin_allowed(self):
        hp, _bad = self._origins()
        for o in (None, "http://" + hp):
            for m, p in ROUTES:
                self.assertNotEqual(self.req(m, p, hp, {"action": "install"}, origin=o), 403, (o, p))
            self.assertEqual(self.req("POST", "/api/config", hp, {"key": "PENDING_CLEAN", "value": "safe"},
                                      origin=o), 200, o)

    def test_tunnel_routes_cross_origin_and_foreign_host(self):
        hp, bad = self._origins()
        routes = (("GET", "/api/tunnel/reveal"), ("POST", "/api/tunnel/ctl"))
        with mock.patch.object(_server.tunnel, "stop"):
            for m, p in routes:
                for o in bad:
                    self.assertEqual(self.req(m, p, hp, {"action": "stop"}, origin=o), 403, (p, o))
                self.assertEqual(self.req(m, p, "evil.example", {"action": "stop"}), 403, p)
                for o in (None, "http://" + hp):
                    self.assertNotEqual(self.req(m, p, hp, {"action": "stop"}, origin=o), 403, (p, o))

    def test_tunnel_routes_unchanged_with_login(self):
        with mock.patch.object(config, "AUTH", "u:p"), mock.patch.object(_server.tunnel, "stop"):
            h = {"Host": "x.trycloudflare.com", "Authorization": "Basic dTpw"}
            for m, p in (("GET", "/api/tunnel/reveal"), ("POST", "/api/tunnel/ctl")):
                c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
                body = b'{"action":"stop"}' if m == "POST" else None
                c.request(m, p, body=body, headers=h)
                r = c.getresponse()
                r.read()
                c.close()
                self.assertNotEqual(r.status, 403, p)

    def test_with_login_foreign_host_not_refused_by_the_host_check(self):
        with mock.patch.object(config, "AUTH", "u:p"):
            ok, _e = _server._local_caller(type("H", (), {"headers": {"Host": "x.trycloudflare.com"},
                                                         "client_address": ("127.0.0.1", 1)})())
        self.assertTrue(ok)



class GateRouteTests(_ServerCase):
    """CP2: a claimed wrapper refuses the external terminal, and never costs a saved key."""

    def setUp(self):
        super().setUp()
        self.fx = gate_fixture.launch(self)
        d = tempfile.mkdtemp()
        for k, v in (("CONFIG_FILE", os.path.join(d, "config.json")), ("AUTH", ""), ("EXTERNAL_TERMINAL", True)):
            p = mock.patch.object(config, k, v)
            p.start()
            self.addCleanup(p.stop)

    def test_external_resume_osascript_failure_releases_gate(self):
        from tests.test_folder_terminal import _FakeHandler
        sid = "aaaaaaaa-1111-2222-3333-444444444444"
        h = _FakeHandler()
        with mock.patch.object(term_gate, "guard", return_value=True), \
             mock.patch.object(term_launch, "_local_caller", return_value=(True, "")), \
             mock.patch.object(term_launch, "_is_claude", return_value=True), \
             mock.patch.object(term_launch, "_background_target", return_value=""), \
             mock.patch.object(term_gate, "session_cwd", return_value=self.fx._tmpdir), \
             mock.patch.object(term_gate, "place", return_value={"shell": self.fx._tmpdir}), \
             mock.patch.object(term_gate, "resume_argv", return_value=[self.fx.mix_path, "--resume", sid]), \
             mock.patch.object(models, "_port_ready", return_value=False), \
             mock.patch.object(term_launch.subprocess, "run", side_effect=OSError("no osascript")):
            term_launch.open_terminal(h, None, {"session": sid, "mode": "resume"})
            self.assertEqual(h.calls[-1][1], 500, h.calls[-1][0])
            lock = models._GATES[models._gate_key(self.fx.mix_path)]
            self.assertTrue(lock.acquire(blocking=False), "a launch that never started kept the gate")
            lock.release()

    def test_external_resume_during_cycle_409_no_osascript(self):
        from tests.test_folder_terminal import _FakeHandler
        sid = "aaaaaaaa-1111-2222-3333-444444444444"
        models.reserve(self.fx.mix_path)
        h = _FakeHandler()
        with mock.patch.object(term_gate, "guard", return_value=True), \
             mock.patch.object(term_launch, "_local_caller", return_value=(True, "")), \
             mock.patch.object(term_launch, "_is_claude", return_value=True), \
             mock.patch.object(term_launch, "_background_target", return_value=""), \
             mock.patch.object(term_gate, "session_cwd", return_value=self.fx._tmpdir), \
             mock.patch.object(term_gate, "place", return_value={"shell": self.fx._tmpdir}), \
             mock.patch.object(term_gate, "resume_argv", return_value=[self.fx.mix_path, "--resume", sid]), \
             mock.patch.object(term_launch.subprocess, "run") as run:
            term_launch.open_terminal(h, None, {"session": sid, "mode": "resume"})
        self.assertEqual(h.calls[-1][1], 409, h.calls[-1][0])
        self.assertEqual(h.calls[-1][0]["error"], models.BUSY_RESTARTING)
        run.assert_not_called()

    def test_key_save_kept_when_restart_busy(self):
        models.reserve(self.fx.mix_path)
        body = json.dumps({"key": "OPENROUTER_API_KEY", "value": "sk-or-fake-test-0000000000", "restart_proxies": True}).encode()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/api/config", body=body, headers={"Content-Type": "application/json"})
        r = c.getresponse()
        out = json.loads(r.read())
        c.close()
        self.assertEqual((r.status, out["restarting"], out["restart_error"]), (200, [], models.BUSY_RESTARTING), out)
        with open(config.CONFIG_FILE) as f:
            self.assertEqual(json.load(f)["OPENROUTER_API_KEY"], "sk-or-fake-test-0000000000")


class ConfigSaveRouteTests(_ServerCase):
    """CP5: saves to config.json can't overwrite each other."""

    LOADED = "main=claude-opus-5-5\nimplementer=vendor/hidden\ncheap=\nreviewer=claude-fable-5-2"

    def setUp(self):
        super().setUp()
        self.cfg = os.path.join(tempfile.mkdtemp(), "config.json")
        for obj, k, v in ((config, "CONFIG_FILE", self.cfg), (config, "AUTH", ""), (config, "MIX_ROLES", "")):
            p = mock.patch.object(obj, k, v)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(models, "role_save_refusals", return_value=[])     # no scan of this machine's wrappers
        p.start()
        self.addCleanup(p.stop)

    def post(self, payload, path="/api/config"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", path, body=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
        r = c.getresponse()
        out = json.loads(r.read())
        c.close()
        return r.status, out

    def disk(self):
        with open(self.cfg) as f:
            return json.load(f)

    def test_mix_roles_stale_tab_gets_409_and_other_role_survives(self):
        from bob import tunnel
        with open(self.cfg, "w") as f:
            json.dump({"MIX_ROLES": self.LOADED}, f)
        a = self.LOADED.replace("vendor/hidden", "vendor/newer")            # tab A: Sonnet-tier
        b = self.LOADED.replace("claude-opus-5-5", "claude-opus-5-6")        # tab B: Supervisor, from the same load
        self.assertEqual(self.post({"key": "MIX_ROLES", "value": a, "expect": self.LOADED})[0], 200)
        tunnel.update_config(lambda o: o.update(TUNNEL_URL="https://x.invalid"), private=True)   # background writer
        st, j = self.post({"key": "MIX_ROLES", "value": b, "expect": self.LOADED})
        self.assertEqual((st, j.get("current")), (409, a), j)
        st, j = self.post({"key": "MIX_ROLES", "value": b})
        self.assertEqual((st, j["error"]), (400, "Reload the page"))
        merged = a.replace("claude-opus-5-5", "claude-opus-5-6")            # tab B again, on what it was told
        self.assertEqual(self.post({"key": "MIX_ROLES", "value": merged, "expect": a})[0], 200)
        self.assertEqual((self.disk()["MIX_ROLES"], self.disk()["TUNNEL_URL"]), (merged, "https://x.invalid"))

    def test_invalid_saved_roles_can_still_be_replaced(self):
        for bad in ("bogus", "main=claude-opus-5-5\n" + "x" * 1100):
            with self.subTest(bad=bad[:8]):
                with open(self.cfg, "w") as f:
                    json.dump({"MIX_ROLES": bad}, f)
                good = "main=claude-opus-5-5"
                self.assertEqual(self.post({"key": "MIX_ROLES", "value": good, "expect": "other"})[0], 409)
                self.assertEqual(self.post({"key": "MIX_ROLES", "value": good, "expect": 5})[0], 400)
                self.assertEqual(self.post({"key": "MIX_ROLES", "value": bad, "expect": bad})[0], 400)      # value still checked
                self.assertEqual(self.post({"key": "MIX_ROLES", "value": good, "expect": bad})[0], 200)
                self.assertEqual(self.disk()["MIX_ROLES"], good)

    def test_secret_write_is_0600_from_first_byte(self):
        from bob import store
        real, modes = store.json.dump, []

        def dump(obj, fh, **kw):
            if "OPENROUTER_API_KEY" in obj:
                modes.append(os.fstat(fh.fileno()).st_mode & 0o777)
            return real(obj, fh, **kw)

        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        for existing in (True, False):
            if existing:
                with open(self.cfg, "w") as f:
                    f.write("{}")
                os.chmod(self.cfg, 0o644)
            elif os.path.exists(self.cfg):
                os.remove(self.cfg)
            with mock.patch.object(store.json, "dump", dump):
                st, j = self.post({"key": "OPENROUTER_API_KEY", "value": "sk-or-fake-test-0000000000"})
            self.assertEqual(st, 200, j)
        self.assertEqual(modes, [0o600, 0o600])


class ExternalNoticeTests(_ServerCase):
    def test_external_resume_reply_carries_notices(self):
        from tests.test_folder_terminal import _FakeHandler
        fx = gate_fixture.launch(self)
        sid = "aaaaaaaa-1111-2222-3333-555555555555"
        gate_fixture.resumable(fx, sid)
        models.record_session(sid, fx.mix_path, {"opus": gate_fixture.OPUS_NEW}, "")
        gate_fixture.dead_opus(self, fx.mix_path)
        h = _FakeHandler()
        with mock.patch.object(config, "EXTERNAL_TERMINAL", True), \
             mock.patch.object(term_gate, "guard", return_value=True), \
             mock.patch.object(term_launch, "_local_caller", return_value=(True, "")), \
             mock.patch.object(term_launch, "_is_claude", return_value=True), \
             mock.patch.object(term_launch, "_background_target", return_value=""), \
             mock.patch.object(term_gate, "session_cwd", return_value=fx._tmpdir), \
             mock.patch.object(term_gate, "place", return_value={"shell": fx._tmpdir}), \
             mock.patch.object(term_launch.subprocess, "run"):
            term_launch.open_terminal(h, None, {"session": sid, "mode": "resume", "resume_wrapper": fx.mix_path})
        body = h.calls[-1][0]
        self.assertTrue(body.get("ok"), h.calls)
        self.assertEqual([n["used"] for n in body.get("notices", [])], [gate_fixture.OPUS_OLD])


if __name__ == "__main__":
    unittest.main()
