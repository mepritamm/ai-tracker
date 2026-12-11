"""Wrapper health (reports/wrapper-health-plan.md): the tracker's saved key reaches every wrapper it launches or
restarts, aliases cover every listed model, blocked models are unselectable, proxies restart on a key change, and
Config -> Models can Test a wrapper. Everything runs in temp dirs with fake wrappers/proxies; the real Keychain,
~/.local/bin, ~/.config and any running LiteLLM are never touched."""
import http.client, json, os, shlex, stat, subprocess, sys, time, unittest
from unittest import mock

from aitracker import accounts, config, gateway, models
from tests.test_models import OR_TEXT, MIX_TEXT
from tests.test_models_write import SENTINEL, _Create, _Sync, _body, _outside_fence


def seed_listing(ids, state="ok"):
    """Pretend the OpenRouter key-listing thread finished: the cached body that accounts.openrouter_listed reads."""
    accounts._ORM.body = accounts._acct_orm_body(state, rows=[{"id": i} for i in ids])
    accounts._ORM.good = True


def clear_listing():
    accounts._ORM.invalidate()


class TestKeyCmd(_Create):
    def test_key_cmd_prints_saved_key_and_fails_without(self):
        cmd = gateway.or_key_cmd()
        self.assertTrue(cmd)
        out = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True)
        self.assertEqual((out.returncode, out.stdout), (0, SENTINEL))
        with open(self.ccfg, "w") as f:
            json.dump({}, f)
        self.assertEqual(gateway.or_key_cmd(), "")
        self.assertEqual(gateway.or_key_env(), [])
        with open(self.ccfg, "w") as f:
            json.dump({"OPENROUTER_API_KEY": SENTINEL}, f)
        cmd = gateway.or_key_cmd()
        with open(self.ccfg, "w") as f:                       # key removed AFTER the command was built
            json.dump({}, f)
        out = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True)
        self.assertNotEqual(out.returncode, 0)
        self.assertEqual(out.stdout, "")

    def test_launch_and_resume_argv_carry_key_cmd_not_key(self):
        orw = self.wrapper("claude-or", OR_TEXT)
        mix = self.wrapper("claude-mix", MIX_TEXT)
        models.discover(refresh=True, wait=True)
        cmd = gateway.or_key_cmd()
        for path in (orw, mix):
            argv, sid, _m = models.launch_argv({"wrapper": path, "roles": {}})
            self.assertIn("OR_KEY_CMD=" + cmd, argv, path)
            self.assertEqual(argv[argv.index("OR_KEY_CMD=" + cmd) - 2:argv.index("OR_KEY_CMD=" + cmd)],
                             ["-u", "OPENROUTER_API_KEY"])
            self.assertNotIn(SENTINEL, " ".join(argv))
            self.assertEqual(argv[-3:-2], [path])
            models.record_session(sid, path, {})
            r = models.resume_argv_for(sid)
            self.assertIn("OR_KEY_CMD=" + cmd, r)
            self.assertNotIn(SENTINEL, " ".join(r))
            self.assertNotIn(SENTINEL, open(config.MIX_FILE).read())
        pargv = models.launch_argv({"wrapper": models.PLAIN, "roles": {"main": "claude-opus-5-5"}})[0]
        self.assertFalse([a for a in pargv if a.startswith("OR_KEY_CMD")])
        with open(self.ccfg, "w") as f:                       # no key saved: no prefix at all
            json.dump({}, f)
        argv = models.launch_argv({"wrapper": orw, "roles": {}})[0]
        self.assertFalse([a for a in argv if a.startswith("OR_KEY_CMD") or a == "OPENROUTER_API_KEY"])

    def test_lib_sh_or_key_prefers_tracker_cmd_over_keychain(self):
        # a verbatim copy of openrouter-poc lib.sh's or_key(); `security` is a stub printing a dead key
        lib = '''or_key() {
  if [ -n "${OPENROUTER_API_KEY:-}" ]; then printf '%s' "$OPENROUTER_API_KEY"; return 0; fi
  if [ -n "${OR_KEY_CMD:-}" ]; then
    local k; k=$(sh -c "$OR_KEY_CMD" 2>/dev/null) && [ -n "$k" ] && { printf '%s' "$k"; return 0; }
  fi
  if command -v security >/dev/null 2>&1; then
    local k; k=$(security find-generic-password -s openrouter-poc -a "$USER" -w 2>/dev/null) && [ -n "$k" ] && { printf '%s' "$k"; return 0; }
  fi
  return 1
}
'''
        sec = os.path.join(self.tools, "security")
        with open(sec, "w") as f:
            f.write("#!/bin/sh\nprintf dead-keychain-key\n")
        os.chmod(sec, 0o755)
        env = {"PATH": self.tools + ":/usr/bin:/bin", "USER": "x", "HOME": self.home}
        script = lib + "or_key"
        dead = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True).stdout
        self.assertEqual(dead, "dead-keychain-key")
        argv = ["env", *gateway.or_key_env()[:0]] + ["OR_KEY_CMD=" + gateway.or_key_cmd(), "bash", "-c", script]
        got = subprocess.run(argv, env=env, capture_output=True, text=True).stdout
        self.assertEqual(got, SENTINEL)

    def test_gateway_launcher_argv_sites(self):
        from aitracker import registry
        lau = self.wrapper("claude-or-gw", OR_TEXT)
        with mock.patch.object(config, "OPENROUTER_LAUNCHER", lau):
            argv = gateway.launcher_argv(gateway.OPENROUTER)
            self.assertEqual(argv[0], models.ENV_BIN)
            self.assertEqual(argv[-1], lau)
            self.assertIn("OR_KEY_CMD=" + gateway.or_key_cmd(), argv)
            self.assertNotIn(SENTINEL, " ".join(argv))
            self.assertEqual(gateway.launcher_argv(gateway.ANTHROPIC), ["claude"])
            cmd = registry.resume_cmd("sid-x", "vendor/some-model")
            self.assertIn("OR_KEY_CMD=", cmd)
            self.assertTrue(cmd.endswith(shlex.quote(lau) + " --resume sid-x"))
            self.assertNotIn(SENTINEL, cmd)
            from aitracker import term_gate
            with mock.patch.object(term_gate, "_launcher_for", return_value=lau), \
                 mock.patch("aitracker.models.resume_argv_for", return_value=None):
                a = term_gate.resume_argv("sid-x")
            self.assertEqual(a[-3:], [lau, "--resume", "sid-x"])
            self.assertIn("OR_KEY_CMD=" + gateway.or_key_cmd(), a)


class _Listed(_Sync):
    LISTED = ["vendor/new-model", "anthropic/claude-sonnet-5.5", "listed/extra"]

    def setUp(self):
        super().setUp()
        self.addCleanup(clear_listing)
        models._BLOCKED_SEEN.clear()
        self.addCleanup(models._BLOCKED_SEEN.clear)

    def cat(self):
        return {c["id"]: c for c in models.catalog(models.discover(refresh=True, wait=True))}


class TestBlocked(_Listed):
    def test_catalog_blocked_dynamic(self):
        clear_listing()
        c = self.cat()
        self.assertFalse([i for i, e in c.items() if e["blocked"]])           # unknown listing: nothing is blocked
        seed_listing(self.LISTED)
        c = self.cat()
        self.assertTrue(c["moonshotai/kimi-k3"]["blocked"])                    # (a) absent from the key's listing
        self.assertIn("model list", c["moonshotai/kimi-k3"]["blocked_reason"])
        self.assertFalse(c["vendor/new-model"]["blocked"])
        self.assertIn("key", c["listed/extra"]["sources"])                     # every listed id is a catalog id
        self.assertFalse(c["claude-opus-5-5"]["blocked"])                      # Anthropic ids are never blocked
        models._BLOCKED_SEEN["vendor/new-model"] = time.time()                 # (b) a guardrail 404 was seen
        c = self.cat()
        self.assertTrue(c["vendor/new-model"]["blocked"])
        self.assertIn("guardrail", c["vendor/new-model"]["blocked_reason"])

    def test_blocked_not_servable_validate_conflicts(self):
        seed_listing(self.LISTED)
        config.MIX_ROLES = "reviewer=moonshotai/kimi-k3\ncheap=other/model:free\nimplementer=vendor/new-model"
        with self.assertRaises(models.ModelError) as cm:
            models.validate(self.mix, {"reviewer": "moonshotai/kimi-k3"})
        self.assertIn("model list", str(cm.exception))
        models.sync_aliases(self.mix)                                          # the listed ids become proxy aliases
        models.discover(refresh=True, wait=True)
        api = models.api_models(refresh=True)
        w = [x for x in api["wrappers"] if x["path"] == self.mix][0]
        self.assertNotIn("moonshotai/kimi-k3", w["servable"])
        self.assertIn("vendor/new-model", w["servable"])
        self.assertEqual(sorted(b["id"] for b in w["blocked"]), ["moonshotai/kimi-k3", "other/model:free"])
        rc = {c["role"]: c for c in api["role_conflicts"][self.mix]}
        self.assertEqual(sorted(rc), ["cheap", "reviewer"])                    # implementer is fine: no conflict
        self.assertIn("model list", rc["reviewer"]["reason"])
        self.assertNotIn("moonshotai/kimi-k3", rc["reviewer"]["choices"])
        self.assertIn("vendor/new-model", rc["reviewer"]["choices"])
        # nothing is replaced silently: a launch drops the unservable role and still works
        config.MIX_WRAPPER = self.mix
        argv, _s, mix = models.launch_argv({})
        self.assertNotIn("reviewer", mix["roles"])


class TestSyncEveryListed(_Listed):
    def test_sync_every_listed_id_incl_anthropic(self):
        before = _body(self.ypath)
        seed_listing(self.LISTED)
        r = models.sync_aliases(self.mix)
        self.assertEqual(sorted(r["aliases"]), sorted(self.LISTED))            # kimi/other are blocked: not aliased
        after = _body(self.ypath)
        self.assertIn('model_name: "anthropic/claude-sonnet-5.5"', after)
        self.assertIn('model: "anthropic/anthropic/claude-sonnet-5.5"', after)
        self.assertEqual(_outside_fence(after), before)
        seed_listing(["vendor/new-model"])                                     # a stale fenced id is dropped
        models.sync_aliases(self.mix)
        self.assertNotIn("listed/extra", _body(self.ypath))
        self.assertEqual(_outside_fence(_body(self.ypath)), before)

    def test_sync_refuses_while_listing_is_cold_with_a_key(self):
        clear_listing()
        with mock.patch.object(gateway, "_saved_or_key", return_value=SENTINEL):
            with self.assertRaises(models.ModelError) as cm:
                models.sync_aliases(self.mix)
        self.assertIn("retry", str(cm.exception))
        self.assertNotIn(models.FENCE_BEGIN, _body(self.ypath))


class TestUpgrade(_Create):
    def _v1(self, name="claude-old"):
        """A tracker-created v1 wrapper: its bin, yaml/hooks/master.key with recognisable content, a record w/o sha256."""
        self.litellm()
        r = models.create_wrapper(name)
        binp, yp, hp = self.files(name)
        with open(binp, "w") as f:
            f.write("#!/bin/bash\n# %s -- managed by ai-tracker (wrapper template 1)\nPORT=%d\nkey=$(or_key)\n"
                    'nohup litellm --config "$HOME/.config/%s/litellm.yaml" --port $PORT &\n'
                    'exec env ANTHROPIC_BASE_URL="http://127.0.0.1:$PORT" claude "$@"\n' % (name, r["port"], name))
        os.chmod(binp, 0o755)
        with open(yp, "a") as f:
            f.write("# my yaml edit\n")
        with open(hp, "a") as f:
            f.write("# my hooks edit\n")
        mk = os.path.join(self.cfg, name, "master.key")
        with open(mk, "w") as f:
            f.write("sk-master")

        def mut(d):
            d["created"][binp] = {"config_dir": os.path.dirname(yp), "port": r["port"], "template": 1, "at": 1}
        models.store._update_json(config.MIX_FILE, mut)
        models.discover(refresh=True, wait=True)
        return r, binp, yp, hp, mk

    def test_create_needs_saved_key_not_lib_sh(self):
        self.litellm()
        os.unlink(self.lib)                                    # no lib.sh anywhere: the saved key is enough
        self.assertTrue(models.api_models()["create_ready"])
        self.assertTrue(models.create_wrapper("claude-nolib")["ok"])
        with open(self.ccfg, "w") as f:
            json.dump({}, f)
        self.assertFalse(models.api_models()["create_ready"])
        with self.assertRaises(models.ModelError):
            models.create_wrapper("claude-nokey")
        self.assertFalse(os.path.lexists(self.files("claude-nokey")[0]))

    def test_upgrade_v1_in_place_keeps_yaml_hooks_master(self):
        r, binp, yp, hp, mk = self._v1()
        old = [_body(p) for p in (binp, yp, hp, mk)]
        w = [x for x in models.api_models(refresh=True)["wrappers"] if x["path"] == binp][0]
        self.assertTrue(w["upgradable"])
        code, out = models.api_wrapper_action({"action": "upgrade", "path": binp})
        self.assertEqual(code, 200, out)
        text = _body(binp)
        self.assertIn("wrapper template 2", text)
        self.assertNotIn(SENTINEL, text)
        self.assertIn('CLAUDE_WRAPPER_PORT:-%d}' % r["port"], text)
        self.assertEqual(stat.S_IMODE(os.stat(binp).st_mode), 0o755)
        self.assertEqual(_body(binp + ".ai-tracker.bak"), old[0])             # the one-time backup of the v1 file
        self.assertEqual([_body(p) for p in (yp, hp, mk)], old[1:])          # yaml, hooks, master.key byte-identical
        rec = models._created()[binp]
        import hashlib
        self.assertEqual((rec["template"], rec["sha256"]), (2, hashlib.sha256(text.encode()).hexdigest()))
        self.assertTrue(rec["upgraded_at"])
        w = [x for x in models.api_models(refresh=True)["wrappers"] if x["path"] == binp][0]
        self.assertFalse(w["upgradable"])
        self.assertEqual(models.api_wrapper_action({"action": "upgrade", "path": binp})[0], 400)   # already current

    def test_upgrade_refuses_uncreated_symlink_or_edited(self):
        r, binp, yp, hp, mk = self._v1()
        user = self.wrapper("claude-mine-own", MIX_TEXT)                      # a user's own wrapper: never rewritten
        models.discover(refresh=True, wait=True)
        before = _body(user)
        with self.assertRaises(models.ModelError):
            models.upgrade_wrapper(user)
        self.assertEqual(_body(user), before)
        for bad in ("/etc/passwd", "claude-old", None):
            with self.assertRaises(models.ModelError):
                models.upgrade_wrapper(bad)
        # a v2+ record whose bin no longer matches its recorded sha256: hand-edited, refused
        def mut(d):
            d["created"][binp]["sha256"] = "0" * 64
        models.store._update_json(config.MIX_FILE, mut)
        with self.assertRaises(models.ModelError) as cm:
            models.upgrade_wrapper(binp)
        self.assertIn("edited", str(cm.exception))
        self.assertIn("template 1", _body(binp))
        # a symlinked bin is refused
        def mut2(d):
            d["created"][binp].pop("sha256")
        models.store._update_json(config.MIX_FILE, mut2)
        real = binp + ".real"
        os.rename(binp, real)
        os.symlink(real, binp)
        with self.assertRaises(models.ModelError):
            models.upgrade_wrapper(binp)
        self.assertTrue(os.path.islink(binp))
        self.assertFalse(os.path.lexists(binp + ".ai-tracker.bak"))


class TestRestartProxyGuards(_Sync):
    """restart_proxy signals ONLY the pid in the wrapper's pidfile, and only when lsof+ps say it is this user's litellm
    listening on the wrapper's port. Every external call is mocked: no real process is signalled."""

    def setUp(self):
        super().setUp()
        self.pidf = os.path.join(self.cfg, "claude-mix", "litellm.pid")
        with open(self.pidf, "w") as f:
            f.write("4242\n")
        models.discover(refresh=True, wait=True)
        for k, v in (("kill", mock.patch("os.kill")), ):
            self.kill = v.start()
            self.addCleanup(v.stop)

    def run_with(self, lsof=b"4242\n", ps=None):
        ps = ps if ps is not None else ("%d /x/bin/python /x/litellm --port 4010" % os.getuid()).encode()

        def fake(argv, timeout, env=None, cwd=None):
            if argv[0] == "lsof":
                return 0, lsof, b""
            if argv[0] == "ps":
                return 0, ps, b""
            return 0, b"claude 1\n", b""
        self.calls = []
        with mock.patch("aitracker.update._run", side_effect=lambda *a, **k: (self.calls.append((a, k)), fake(*a, **k))[1]), \
                mock.patch.object(models, "_port_ready", side_effect=[False, True, True, True]), \
                mock.patch.object(gateway, "_saved_or_key", return_value=SENTINEL), \
                mock.patch.object(gateway, "or_key_cmd", return_value="keycmd"):
            return models.restart_proxy(self.mix)

    def test_restart_proxy_guards_and_argv(self):
        for what, kw in (("not the listener", {"lsof": b"999\n"}), ("two listeners", {"lsof": b"4242\n7\n"}),
                         ("nobody listening", {"lsof": b""}),
                         ("wrong uid", {"ps": b"0 /x/litellm --port 4010"}),
                         ("not litellm", {"ps": ("%d /usr/bin/python -m http.server" % os.getuid()).encode()})):
            with self.subTest(what):
                with self.assertRaises(models.ModelError) as cm:
                    self.run_with(**kw)
                self.assertIn("--stop", str(cm.exception))
                self.kill.assert_not_called()
        with open(self.pidf, "w") as f:                          # a pidfile that is not one small int
            f.write("4242 ; rm -rf /\n")
        with self.assertRaises(models.ModelError):
            self.run_with()
        self.kill.assert_not_called()
        with open(self.pidf, "w") as f:
            f.write("4242\n")
        with self.assertRaises(models.ModelError):               # a non-mix / unscanned path is refused outright
            models.restart_proxy("/etc/passwd")
        out = self.run_with()
        self.assertEqual(out["state"], "ok")
        import signal
        self.kill.assert_called_once_with(4242, signal.SIGTERM)  # exactly the pidfile's pid, exactly SIGTERM
        (argv, kw) = self.calls[-1]
        self.assertEqual(argv[0], [models.ENV_BIN, "-u", "OPENROUTER_API_KEY", "OR_KEY_CMD=keycmd", self.mix, "--version"])
        self.assertEqual(argv[1], 150)
        self.assertNotIn("OPENROUTER_API_KEY", kw["env"])
        self.assertEqual(kw["cwd"], os.path.expanduser("~"))


class TestKeyChangeRoute(_Create):
    def setUp(self):
        super().setUp()
        self.mix = self.wrapper("claude-mix", MIX_TEXT)
        self.yaml("claude-mix")
        self.litellm()
        self.new = models.create_wrapper("claude-new")                 # a created one: port from the scan, NOT running
        models.discover(refresh=True, wait=True)
        self.pidf = os.path.join(self.cfg, "claude-mix", "litellm.pid")
        with open(self.pidf, "w") as f:
            f.write("4242\n")
        os.utime(self.pidf, (time.time() - 500, time.time() - 500))
        p = mock.patch.object(models, "_port_ready", side_effect=lambda port: port == 4010)   # only claude-mix is running
        p.start()
        self.addCleanup(p.stop)
        self.restarted = []
        p = mock.patch.object(models, "restart_proxy",
                              side_effect=lambda path: self.restarted.append(path) or {"state": "ok", "detail": ""})
        p.start()
        self.addCleanup(p.stop)
        from tests.test_cr_routes import _ServerCase
        self.case = type("C", (_ServerCase,), {"runTest": lambda s: None})()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        p = mock.patch.object(config, "AUTH", "")
        p.start()
        self.addCleanup(p.stop)

    def post(self, payload, headers=None):
        body = json.dumps(payload).encode()
        c = http.client.HTTPConnection("127.0.0.1", self.case.port, timeout=10)
        c.request("POST", "/api/config", body=body, headers=dict({"Content-Type": "application/json"}, **(headers or {})))
        r = c.getresponse()
        out = json.loads(r.read() or "{}")
        c.close()
        return r.status, out

    def mixproxy(self):
        w = [x for x in models.api_models(refresh=True)["wrappers"] if x["path"] == self.mix][0]
        return w["proxy"]

    def test_key_save_with_restart_restarts_all_running_proxies(self):
        self.assertFalse(self.mixproxy()["stale_key"])
        st, j = self.post({"key": "OPENROUTER_API_KEY", "value": "sk-or-v1-NEWKEY0123456789abcdef"})
        self.assertEqual(st, 200, j)
        self.assertEqual(self.restarted, [])                           # no flag: nothing restarts...
        self.assertTrue(self.mixproxy()["stale_key"])                  # ...and the stale marker says the proxy has the old key
        st, j = self.post({"key": "OPENROUTER_API_KEY", "value": "sk-or-v1-NEWKEY0123456789abcdef", "restart_proxies": True},
                          {"X-Forwarded-For": "1.2.3.4"})
        self.assertEqual(st, 403)                                      # a remote caller restarts nothing either
        self.assertEqual(self.restarted, [])
        st, j = self.post({"key": "OPENROUTER_API_KEY", "value": "sk-or-v1-NEWKEY0123456789abcdef", "restart_proxies": True})
        self.assertEqual((st, j["restarting"]), (200, ["claude-mix"]))   # the not-running claude-new is skipped
        models._RESTART_THREAD.join(10)
        self.assertEqual(self.restarted, [self.mix])
        self.assertNotIn("NEWKEY", json.dumps(j))
        self.assertEqual(self.mixproxy()["restart"]["state"], "ok")


if __name__ == "__main__":
    unittest.main()
