"""Wrapper health (reports/wrapper-health-plan.md): Bob's saved key reaches every wrapper it launches or
restarts, aliases cover every listed model, blocked models are unselectable, proxies restart on a key change, and
Config -> Models can Test a wrapper. Everything runs in temp dirs with fake wrappers/proxies; the real Keychain,
~/.local/bin, ~/.config and any running LiteLLM are never touched."""
import hashlib, http.client, http.server, json, os, shlex, shutil, sqlite3, stat, subprocess, sys, tempfile, threading, time, unittest
from unittest import mock

from bob import accounts, agent_cli as ac, config, gateway, models, registry, store, usage_acc
from bob.providers.claude import ClaudeProvider
from tests.test_models import OR_TEXT, MIX_TEXT, FIXED_TEXT, _Wrappers, record_argv
from tests.test_models_ui import _DOM, _HAS_NODE, _WEB
from tests.test_agent_cli_jobs import FakeTV, JobBase, cand
from tests.test_models_write import SENTINEL, _Create, _Sync, _body, _outside_fence


def seed_listing(ids, state="ok", prices=None):
    """Pretend the OpenRouter key-listing thread finished: the cached body that accounts.openrouter_listed reads."""
    prices = prices or {}
    accounts._ORM.body = accounts._acct_orm_body(state, rows=[{"id": i, "in_per_m": prices.get(i, (None, None))[0],
                                                               "out_per_m": prices.get(i, (None, None))[1]} for i in ids])
    accounts._ORM.good = True


def clear_listing():
    accounts._ORM.invalidate()


def assert_env_options_first(tc, argv, roles=False):
    """env(1) stops reading options at the first NAME=VALUE: no `-u` may follow an assignment.
    An empty argv or one not led by /usr/bin/env fails; roles=True also needs a `<ROLE>=` assignment."""
    tc.assertTrue(argv, "empty argv")
    tc.assertEqual(argv[0], "/usr/bin/env", argv)
    if roles:
        tc.assertTrue([a for a in argv if "=" in a and not a.startswith("-") and not a.startswith("OR_KEY_CMD=")],
                      "no role assignment: %r" % argv)
    i, assigned = 1, False
    while i < len(argv):
        a = argv[i]
        if a == "-u":
            tc.assertFalse(assigned, "`-u` after an assignment: %r" % argv)
            i += 2
        elif "=" in a and not a.startswith("-"):
            assigned = True
            i += 1
        else:
            break


class TestSuiteHermetic(unittest.TestCase):
    def test_suite_never_reads_the_real_config_json(self):       # review A3
        self.assertNotEqual(os.path.dirname(config.CONFIG_FILE), os.path.dirname(config.__file__))
        self.assertEqual(gateway.or_key_cmd(), "")


class TestKeyCmd(_Create):
    def test_key_cmd_is_one_line_and_folder_shell_inject_accepts_it(self):   # review A1
        from bob import term_vt
        cmd = gateway.or_key_cmd()
        self.assertNotIn("\n", cmd)
        orw = self.wrapper("claude-or", OR_TEXT)
        models.discover(refresh=True, wait=True)
        argv = models.env_prefix({}, "or-lib") + [orw, "--resume", "s"]
        pt = term_vt.Pty(tid="i1", pid=4242, fd=99, cwd=self.tmp)
        with mock.patch.object(term_vt.os, "tcgetpgrp", return_value=4242), \
             mock.patch.object(term_vt, "_wait_for_quiescence", return_value=True), \
             mock.patch.object(term_vt, "_inject_write", return_value=True):
            ok, why = term_vt._inject_argv(pt, argv, sid="s")
        self.assertNotEqual(why, "unsafe path")
        self.assertTrue(ok, why)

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

    def test_pane_cmd_round_trips_the_key_cmd_for_title_and_live_count(self):   # review A2
        from bob import term_vt
        mix = self.wrapper("claude-mix", MIX_TEXT)
        models.discover(refresh=True, wait=True)
        argv = models.env_prefix({}, "mix") + [mix, "--resume", "s"]
        pt = term_vt.Pty(tid="a2", pid=4243, fd=99, cwd="/work/proj")
        with mock.patch.object(term_vt.os, "tcgetpgrp", return_value=4243), \
             mock.patch.object(term_vt, "_wait_for_quiescence", return_value=True), \
             mock.patch.object(term_vt, "_inject_write", return_value=True):
            self.assertTrue(term_vt._inject_argv(pt, argv, sid="s")[0])
        self.assertEqual(term_vt._cmd_argv0(pt.cmd)[:1], [mix])
        self.assertEqual(term_vt._term_title(pt, ""), "proj - claude-mix - Claude Code")
        term_vt.PTYS["a2"] = pt
        self.addCleanup(term_vt.PTYS.pop, "a2", None)
        self.assertEqual(models.live_count(mix), 1)

    def test_fixed_wrapper_gets_no_key_pair(self):                 # review A-m2
        fx = self.wrapper("claude-fixed", FIXED_TEXT)
        models.discover(refresh=True, wait=True)
        argv = models.launch_argv({"wrapper": fx, "roles": {}})[0]
        self.assertFalse([a for a in argv if a.startswith("OR_KEY_CMD") or a == "OPENROUTER_API_KEY"])

    def test_env_prefix_options_before_assignments_with_roles(self):
        from bob import registry, term_gate
        orw = self.wrapper("claude-or", OR_TEXT)
        mix = self.wrapper("claude-mix", MIX_TEXT)
        config.MIX_MODELS = "vendor/new-model"
        models.discover(refresh=True, wait=True)
        os.makedirs(os.path.join(config.PROJECTS, "proj"))
        for path, roles in ((orw, {"main": "vendor/new-model", "implementer": "vendor/new-model"}),
                            (mix, {"main": "claude-opus-5-5", "implementer": "claude-sonnet-5-5"})):
            argv, sid, _m = models.launch_argv({"wrapper": path, "roles": roles})
            self.assertIn("OR_KEY_CMD=" + gateway.or_key_cmd(), argv, path)
            assert_env_options_first(self, argv, True)
            with open(os.path.join(config.PROJECTS, "proj", sid + ".jsonl"), "w") as f:
                f.write(json.dumps({"type": "api-request-route", "provider": "customEndpoint", "credential": "token" if path == orw else "login"}) + "\n")
            models.record_session(sid, path, roles)
            assert_env_options_first(self, record_argv(sid), True)
            assert_env_options_first(self, term_gate.resume_argv(sid), True)
            assert_env_options_first(self, shlex.split(registry.resume_cmd(sid, None)), True)
        assert_env_options_first(self, models.env_prefix({"main": "claude-opus-5-5"}, "plain", plain=True), True)
        lau = self.wrapper("claude-or-gw", OR_TEXT)
        with mock.patch.object(config, "OPENROUTER_LAUNCHER", lau):
            assert_env_options_first(self, gateway.launcher_argv(gateway.OPENROUTER))

    def test_env_prefix_executes_under_real_env(self):
        mix = self.wrapper("claude-mix", MIX_TEXT)
        models.discover(refresh=True, wait=True)
        argv = models.launch_argv({"wrapper": mix, "roles": {"main": "claude-opus-5-5"}})[0]
        probe = [sys.executable, "-I", "-c", "import os,json;print(json.dumps({k: os.environ.get(k) for k in "
                 "('ANTHROPIC_MODEL','OR_KEY_CMD','OPENROUTER_API_KEY')}))"]
        cmd = argv[:argv.index(mix)] + probe
        env = {"PATH": "/usr/bin:/bin", "OPENROUTER_API_KEY": "inherited"}
        for run in (cmd, ["/bin/sh", "-c", shlex.join(cmd)]):     # direct exec, and the typed-into-a-shell path
            out = subprocess.run(run, capture_output=True, text=True, env=env)
            self.assertEqual(out.returncode, 0, out.stderr)
            got = json.loads(out.stdout)
            self.assertEqual(got, {"ANTHROPIC_MODEL": "claude-opus-5-5", "OR_KEY_CMD": gateway.or_key_cmd(),
                                   "OPENROUTER_API_KEY": None})
            self.assertNotIn(SENTINEL, out.stdout)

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
            self.assertEqual(argv[argv.index(path):argv.index(path) + 3], [path, "--session-id", sid])
            models.record_session(sid, path, {})
            r = record_argv(sid)
            self.assertIn("OR_KEY_CMD=" + cmd, r)
            self.assertNotIn(SENTINEL, " ".join(r))
            self.assertNotIn(SENTINEL, open(config.MIX_FILE).read())
        pargv = models.launch_argv({"wrapper": models.PLAIN, "roles": {"main": "claude-opus-5-5"}})[0]
        self.assertFalse([a for a in pargv if a.startswith("OR_KEY_CMD")])
        with open(self.ccfg, "w") as f:                       # no key saved: no prefix at all
            json.dump({}, f)
        argv = models.launch_argv({"wrapper": orw, "roles": {}})[0]
        self.assertFalse([a for a in argv if a.startswith("OR_KEY_CMD") or a == "OPENROUTER_API_KEY"])

    def test_lib_sh_or_key_prefers_bob_cmd_over_keychain(self):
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
        from bob import registry
        lau = self.wrapper("claude-or-gw", OR_TEXT)
        os.makedirs(os.path.join(config.PROJECTS, "proj"))
        with open(os.path.join(config.PROJECTS, "proj", "sid-x.jsonl"), "w") as f:
            f.write(json.dumps({"type": "assistant", "message": {"model": "vendor/some-model", "content": []}}) + "\n")
        with mock.patch.object(config, "OPENROUTER_LAUNCHER", lau):
            argv = gateway.launcher_argv(gateway.OPENROUTER)
            self.assertEqual(argv[0], models.ENV_BIN)
            self.assertEqual(argv[-1], lau)
            self.assertIn("OR_KEY_CMD=" + gateway.or_key_cmd(), argv)
            self.assertNotIn(SENTINEL, " ".join(argv))
            self.assertEqual(gateway.launcher_argv(gateway.ANTHROPIC), ["claude"])
            cmd = registry.resume_cmd("sid-x", "vendor/some-model")
            self.assertIn("OR_KEY_CMD=", cmd)
            self.assertTrue(cmd.endswith(shlex.join([lau, "--resume", "sid-x", gateway.ALLOW_BYPASS, "--settings", gateway.auto_mode_settings()])))
            self.assertNotIn(SENTINEL, cmd)
            from bob import term_gate
            a = term_gate.resume_argv("sid-x")
            self.assertEqual(a[-6:], [lau, "--resume", "sid-x", gateway.ALLOW_BYPASS, "--settings", gateway.auto_mode_settings()])
            self.assertIn("OR_KEY_CMD=" + gateway.or_key_cmd(), a)


class _Listed(_Sync):
    LISTED = ["vendor/new-model", "anthropic/claude-sonnet-5.5", "listed/extra"]

    def setUp(self):
        super().setUp()
        self.addCleanup(clear_listing)
        models._BLOCKED_SEEN.clear()
        self.addCleanup(models._BLOCKED_SEEN.clear)
        models._LAST_IDS_HASH[0] = None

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
        self.assertIn("removed from your key; no healthy", str(cm.exception))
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
        self.assertNotIn("vendor/new-model", rc["reviewer"]["choices"])  # unclassified is Supervisor-only
        self.assertIn("claude-fable-5-2", rc["reviewer"]["choices"])
        # D10: none of these ids has a tier, so an unscored listed model stands in for this run, and the notice says so
        config.MIX_WRAPPER = self.mix
        mix = models.launch_argv({})[2]
        self.assertEqual(mix["roles"]["reviewer"], "moonshotai/kimi-k3")
        self.assertEqual({n["role"]: n["picked"] for n in mix["notices"]},
                         {"reviewer": "moonshotai/kimi-k3", "cheap": "other/model:free"})
        for n in mix["notices"]:
            self.assertIn(n["used"], self.LISTED)
            self.assertIn("tier of both models is unknown", n["reason"])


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

    def test_sync_reports_a_failed_listing_not_loading_forever(self):             # review C-m2
        accounts._ORM.body = accounts._acct_orm_body("rejected", "User not found.")
        accounts._ORM.good, accounts._ORM.running = False, False
        with mock.patch.object(gateway, "_saved_or_key", return_value=SENTINEL):
            with self.assertRaises(models.ModelError) as cm:
                models.sync_aliases(self.mix)
        self.assertIn("User not found", str(cm.exception))
        self.assertNotIn("still loading", str(cm.exception))


class TestUpgrade(_Create):
    def _v1(self, name="claude-old"):
        """A Bob-created v1 wrapper: its bin, yaml/hooks/master.key with recognisable content, a record w/o sha256."""
        self.litellm()
        r = models.create_wrapper(name)
        binp, yp, hp = self.files(name)
        with open(binp, "w") as f:
            f.write("#!/bin/bash\n# %s -- managed by bob (wrapper template 1)\nPORT=%d\nkey=$(or_key)\n"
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
        pid = os.path.join(os.path.dirname(yp), "litellm.pid")
        with open(pid, "w") as f:
            f.write("1")
        os.utime(pid, (time.time() - 100, time.time() - 100))              # the v1 proxy started before the upgrade
        code, out = models.api_wrapper_action({"action": "upgrade", "path": binp})
        self.assertEqual(code, 200, out)
        with mock.patch.object(models, "_port_ready", return_value=True):   # review A4: it holds the dead key
            w = [x for x in models.api_models(refresh=True)["wrappers"] if x["path"] == binp][0]
        self.assertTrue(w["proxy"]["stale_key"])
        text = _body(binp)
        self.assertIn("wrapper template 3", text)
        self.assertIn(models.GATEWAY_SENTINEL, text)
        self.assertNotIn(SENTINEL, text)
        self.assertIn('export OPENROUTER_API_KEY="$key"', text)               # review A8: never an argv element
        self.assertNotIn('nohup env LITELLM_LOG=INFO ${CA[@]+"${CA[@]}"} OPENROUTER_API_KEY=', text)
        self.assertIn('CLAUDE_WRAPPER_PORT:-%d}' % r["port"], text)
        self.assertEqual(stat.S_IMODE(os.stat(binp).st_mode), 0o755)
        self.assertEqual(_body(binp + ".ai-tracker.bak"), old[0])             # the one-time backup of the v1 file
        self.assertEqual([_body(p) for p in (yp, hp, mk)], old[1:])          # yaml, hooks, master.key byte-identical
        rec = models._created()[binp]
        import hashlib
        self.assertEqual((rec["template"], rec["sha256"]), (3, hashlib.sha256(text.encode()).hexdigest()))
        self.assertTrue(rec["upgraded_at"])
        w = [x for x in models.api_models(refresh=True)["wrappers"] if x["path"] == binp][0]
        self.assertFalse(w["upgradable"])
        self.assertEqual(models.api_wrapper_action({"action": "upgrade", "path": binp})[0], 400)   # already current

    def test_scan_skips_upgrade_backup(self):
        r, binp, yp, hp, mk = self._v1()
        code, out = models.api_wrapper_action({"action": "upgrade", "path": binp})
        self.assertEqual(code, 200, out)
        self.assertTrue(os.path.exists(binp + ".ai-tracker.bak"))
        models.discover(refresh=True, wait=True)
        paths = [w["path"] for w in models.api_models(refresh=True)["wrappers"]]
        self.assertIn(binp, paths)
        self.assertFalse([p for p in paths if p.endswith(".ai-tracker.bak")], paths)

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

    def run_with(self, lsof=b"4242\n", ps=None, ports=(False, True, True, True)):
        ps = ps if ps is not None else ("%d /x/bin/python /x/litellm --port 4010" % os.getuid()).encode()

        def fake(argv, timeout, env=None, cwd=None):
            if argv[0] == "lsof":
                return 0, lsof, b""
            if argv[0] == "ps":
                return 0, (b"" if self.kill.called else ps), b""     # the old proxy is gone once it was signalled
            return 0, b"claude 1\n", b""
        self.calls = []
        with mock.patch("bob.update._run", side_effect=lambda *a, **k: (self.calls.append((a, k)), fake(*a, **k))[1]), \
                mock.patch.object(models, "_port_ready", side_effect=list(ports) if len(ports) < 5 else (lambda port: True)), \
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

    def test_restart_waits_for_the_gate_and_never_kills_a_rebound_port(self):      # review B-M2
        import signal
        lock = models._GATES.setdefault(models._gate_key(self.mix), threading.Lock())
        with lock, mock.patch.object(models, "GATE_CAP", -4.9):
            with self.assertRaises(models.ModelError) as cm:
                self.run_with()
        self.assertIn("still running", str(cm.exception))
        self.kill.assert_not_called()
        out = self.run_with(ports=(True,) * 5)                  # pid gone after SIGTERM, but the port is bound again
        self.assertEqual(out["state"], "error")
        self.kill.assert_called_once_with(4242, signal.SIGTERM)  # no SIGKILL to an unverified pid
        self.assertFalse([a for a, _k in self.calls if a[0][-1:] == ["--version"]])

    def test_restart_refuses_before_any_signal_when_no_key_is_saved(self):         # review B-m1
        with mock.patch.object(gateway, "or_key_env", return_value=[]):
            with self.assertRaises(models.ModelError) as cm:
                self.run_with()
        self.assertIn("save your OpenRouter key", str(cm.exception))
        self.kill.assert_not_called()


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
                              side_effect=lambda path, **k: self.restarted.append(path) or {"state": "ok", "detail": ""})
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

    def test_mix_roles_save_refuses_a_newly_blocked_id_but_keeps_a_saved_one(self):   # review C-M3
        seed_listing(["vendor/new-model"])
        self.addCleanup(setattr, config, "MIX_ROLES", config.MIX_ROLES)
        config.MIX_ROLES = ""
        st, j = self.post({"key": "MIX_ROLES", "value": "cheap=moonshotai/kimi-k3", "expect": ""})
        self.assertEqual(st, 400, j)
        self.assertIn("removed from your OpenRouter key", j["error"])
        self.assertIn("Haiku-tier", j["error"])
        self.assertEqual(config.MIX_ROLES, "")
        config.MIX_ROLES = "reviewer=moonshotai/kimi-k3"                      # saved earlier, blocked since
        with open(config.CONFIG_FILE, "w") as f:
            json.dump({"MIX_ROLES": config.MIX_ROLES}, f)
        st, j = self.post({"key": "MIX_ROLES", "value": "reviewer=moonshotai/kimi-k3\ncheap=vendor/new-model",
                           "expect": config.MIX_ROLES})
        self.assertEqual(st, 200, j)

    def test_api_models_says_whether_the_listing_is_known(self):                  # review C-M2
        clear_listing()
        with mock.patch.object(gateway, "_saved_or_key", return_value=SENTINEL):
            d = models.api_models(refresh=True)
            self.assertEqual((d["key_set"], d["listing_known"]), (True, False))
            seed_listing(["vendor/new-model"])
            self.assertTrue(models.api_models(refresh=True)["listing_known"])
        self.assertNotIn(SENTINEL, json.dumps(models.api_models(refresh=True)))

    def test_key_save_reports_a_restart_that_could_not_start(self):               # review B-m4
        live = threading.Thread(target=time.sleep, args=(5,), daemon=True)
        live.start()
        with mock.patch.object(models, "_RESTART_THREAD", live):
            st, j = self.post({"key": "OPENROUTER_API_KEY", "value": "sk-or-v1-NEWKEY0123456789abcdef", "restart_proxies": True})
        self.assertEqual((st, j["restarting"]), (200, []))
        self.assertIn("already running", j["restart_error"])
        self.assertNotIn("NEWKEY", json.dumps(j))


def _mixjson():
    return models.store._load_json(config.MIX_FILE, {})


class TestAutoSync(_Listed):
    def setUp(self):
        super().setUp()
        p = mock.patch.object(models, "request_proxy_cycle")
        self.cycle = p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(models, "_port_ready", return_value=True)       # pretend every proxy is running
        p.start()
        self.addCleanup(p.stop)

    def listing(self, ids):
        """Drive the live order: the producer returns, _Bg stores the body, THEN the on_ok hook fires on_listing."""
        body = accounts._acct_orm_body("ok", rows=[{"id": i, "in_per_m": None, "out_per_m": None} for i in ids])
        with mock.patch.object(accounts._ORM, "producer", return_value=(body, True, 0.0)):
            accounts._ORM._work(accounts._ORM._gen)
        t = models._AUTO_THREAD
        if t is not None:
            t.join(10)

    def test_on_listing_fires_after_the_store_and_not_when_invalidated(self):    # review B-M1
        clear_listing()                                                       # cold start: no earlier body at all
        self.listing(self.LISTED + ["new/model"])
        self.assertIn('model_name: "new/model"', _body(self.ypath))
        self.assertEqual(_mixjson()["auto_sync"][self.mix]["state"], "ok")
        self.assertEqual(_mixjson()["synced"][self.mix]["listing"], models._listing_hash(self.LISTED + ["new/model"]))
        body = accounts._acct_orm_body("ok", rows=[{"id": "x/y", "in_per_m": None, "out_per_m": None}])
        with mock.patch.object(accounts._ORM, "producer",
                               side_effect=lambda: (accounts._ORM.invalidate(), (body, True, 0.0))[1]), \
             mock.patch.object(models, "on_listing") as ol:
            accounts._ORM._work(accounts._ORM._gen)
        ol.assert_not_called()

    def test_auto_sync_on_listing_change(self):
        before = _body(self.ypath)
        seen = []
        real = models.sync_aliases
        with mock.patch.object(models, "sync_aliases", side_effect=lambda p: (seen.append(threading.current_thread().name), real(p))[1]):
            self.listing(self.LISTED)
        self.assertEqual(len(seen), 1)
        self.assertNotEqual(seen[0], threading.main_thread().name)           # on the auto-sync thread, not the caller's
        self.assertEqual(_outside_fence(_body(self.ypath)), before)
        self.assertIn('model_name: "listed/extra"', _body(self.ypath))
        self.assertEqual(_mixjson()["auto_sync"][self.mix]["state"], "ok")
        mt = os.stat(self.ypath).st_mtime_ns
        with mock.patch.object(models, "sync_aliases", side_effect=AssertionError("same listing must not sync again")):
            self.listing(self.LISTED)                                         # same ids: nothing to do
        self.assertEqual(os.stat(self.ypath).st_mtime_ns, mt)
        self.listing(self.LISTED + ["new/model"])                             # changed ids: syncs again
        self.assertIn('model_name: "new/model"', _body(self.ypath))
        models._BLOCKED_SEEN["new/model"] = time.time()                       # a listing change clears guardrail sightings
        self.listing(self.LISTED)
        self.assertEqual(models._BLOCKED_SEEN, {})

    def test_off_switch_and_unknown_listing_write_nothing(self):
        before = _body(self.ypath)
        with mock.patch.dict(os.environ, {"BOB_MIX_AUTO_SYNC": "0"}):
            self.listing(self.LISTED)
        self.assertEqual(_body(self.ypath), before)
        clear_listing()
        with mock.patch.object(gateway, "_saved_or_key", return_value=SENTINEL):
            r = models.auto_sync_one(self.mix, "test")                         # key saved, listing cold
        self.assertIn("error", r)
        self.assertEqual(_body(self.ypath), before)
        self.assertEqual(_mixjson()["auto_sync"][self.mix]["state"], "error")

    def test_auto_sync_inserts_fence_into_unfenced_user_yaml(self):
        seed_listing(self.LISTED)
        before = _body(self.ypath)
        bak = self.ypath + ".ai-tracker.bak"
        self.assertFalse(os.path.exists(bak))
        r = models.auto_sync_one(self.mix, "test")
        self.assertTrue(r["written"])
        self.assertEqual(_body(bak), before)                                   # one-time backup of the user's yaml
        self.assertEqual(_outside_fence(_body(self.ypath)), before)
        with open(bak, "a") as f:
            f.write("# marker\n")
        seed_listing(self.LISTED + ["more/stuff"])
        self.assertTrue(models.auto_sync_one(self.mix, "test")["written"])
        self.assertIn("# marker", _body(bak))                                  # never re-taken

    def test_auto_sync_refusals_leave_the_yaml_alone_and_record_the_error(self):
        seed_listing(self.LISTED)
        good = _body(self.ypath)
        cases = {
            "flow": "model_list: [ { model_name: a } ]\n",
            "dup": "model_list:\n  - model_name: a\nmodel_list:\n  - model_name: b\n",
            "damaged fence": "model_list:\n  # >>> ai-tracker aliases (managed; edit in the tracker) >>>\n  - model_name: a\n",
            "too big": "model_list:\n" + "# x\n" * (models.YAML_MAX // 4 + 10),
        }
        for what, text in cases.items():
            with self.subTest(what):
                with open(self.ypath, "w") as f:
                    f.write(text)
                r = models.auto_sync_one(self.mix, "t")
                self.assertIn("error", r)
                self.assertEqual(_body(self.ypath), text)
                self.assertEqual(_mixjson()["auto_sync"][self.mix]["state"], "error")
        with open(self.ypath, "w") as f:
            f.write(good)
        real = os.path.realpath(self.ypath) + ".real"
        os.rename(self.ypath, real)
        os.symlink(real, self.ypath)
        self.assertIn("error", models.auto_sync_one(self.mix, "t"))
        self.assertTrue(os.path.islink(self.ypath))
        os.unlink(self.ypath)
        os.rename(real, self.ypath)
        touched = []

        def race(wr):                                                          # the yaml changes between the read and the write
            if not touched:
                touched.append(1)
                with open(self.ypath, "a") as f:
                    f.write("# edited by the user meanwhile\n")
            return real_catalog(wr)
        real_catalog = models.catalog
        with mock.patch.object(models, "catalog", side_effect=race):
            r = models.auto_sync_one(self.mix, "t")
        self.assertIn("error", r)
        self.assertNotIn(models.FENCE_BEGIN, _body(self.ypath))
        self.assertTrue(_body(self.ypath).endswith("# edited by the user meanwhile\n"))

    def test_cycle_only_on_alias_set_change(self):
        seed_listing(self.LISTED)
        order = []
        self.cycle.side_effect = lambda path, reason: order.append((_mixjson()["synced"][path]["aliases"], reason))
        models.auto_sync_one(self.mix, "t", cycle=True)
        self.assertEqual(len(order), 1)
        h = hashlib.sha256("\n".join(sorted(self.LISTED)).encode()).hexdigest()
        self.assertEqual(order[0], (h, "aliases"))                             # synced[...] was written BEFORE the cycle
        models.auto_sync_one(self.mix, "t", cycle=True)                                    # same alias set: no write, no cycle
        self.assertEqual(len(order), 1)
        seed_listing(["vendor/new-model"])
        models.auto_sync_one(self.mix, "t", cycle=True)                                    # smaller set: written, so another cycle
        self.assertEqual(len(order), 2)
        self.cycle.reset_mock()
        with mock.patch.object(models, "_port_ready", return_value=False):     # proxy not running: next launch picks it up
            seed_listing(self.LISTED)
            models.auto_sync_one(self.mix, "t", cycle=True)
        self.cycle.assert_not_called()

    def test_only_the_listing_thread_may_cycle(self):                          # review B-M3
        seed_listing(self.LISTED)
        models.auto_sync_one(self.mix, "upgrade")                              # create/upgrade run in a request handler
        self.cycle.assert_not_called()
        seed_listing(["vendor/new-model"])
        with mock.patch.dict(os.environ, {"BOB_MIX_AUTO_SYNC": "0"}):
            models.auto_sync_one(self.mix, "listing", cycle=True)
        self.cycle.assert_not_called()


class TestCycleRequest(unittest.TestCase):
    """request_proxy_cycle: the agent job slot, the 600 s debounce, deferral while the slot is busy."""

    def setUp(self):
        self.now = [10000.0]
        self.launched, self.code = [], [202]
        for p in (mock.patch.object(models, "_cycle_now", lambda: self.now[0]),
                  mock.patch.object(ac, "_agent_launch",
                                    lambda *a, **k: (self.launched.append(a[3]), (self.code[0], {}))[1]),
                  mock.patch.object(models, "_cycle_ensure_thread", lambda: None),
                  mock.patch.object(models, "_cycle_record", lambda path, err: self.rec.append((path, err)))):
            p.start()
            self.addCleanup(p.stop)
        self.rec = []
        models._CYCLE_LAST.clear()
        models._CYCLE_PENDING.clear()
        self.addCleanup(models._CYCLE_PENDING.clear)
        self.addCleanup(models._CYCLE_LAST.clear)

    def test_debounce_coalesces_into_one_deferred_cycle(self):
        models.request_proxy_cycle("/w/a", "aliases")
        self.assertEqual(len(self.launched), 1)
        self.now[0] += 100
        models.request_proxy_cycle("/w/a", "aliases")                          # inside the 600 s window: parked, not run
        models.request_proxy_cycle("/w/a", "aliases")                          # coalesced with the first parked one
        self.assertEqual(len(self.launched), 1)
        self.assertEqual(list(models._CYCLE_PENDING), ["/w/a"])
        models._cycle_drain()
        self.assertEqual(len(self.launched), 1)                                # still inside the window
        self.now[0] += models.CYCLE_MIN_INTERVAL
        models._cycle_drain()
        self.assertEqual(len(self.launched), 2)                                # exactly one deferred cycle at the window's end
        self.assertEqual(models._CYCLE_PENDING, {})
        models.request_proxy_cycle("/w/b", "aliases")                          # another wrapper is independent
        self.assertEqual(len(self.launched), 3)

    def test_a_pending_request_coalesces_and_the_drain_honours_the_window(self):    # review B-m2
        self.code[0] = 409                                                    # slot busy: parked
        models.request_proxy_cycle("/w/a", "aliases")
        self.assertEqual(list(models._CYCLE_PENDING), ["/w/a"])
        self.code[0] = 202
        self.assertEqual(models.request_proxy_cycle("/w/a", "aliases"), "deferred")   # already pending: coalesced, not run
        self.assertEqual(len(self.launched), 1)
        models._CYCLE_LAST["/w/a"] = self.now[0]                              # a cycle just ran
        self.now[0] += 30
        models._cycle_drain()
        self.assertEqual(len(self.launched), 1)                               # drain waits for the 600 s window
        self.now[0] += models.CYCLE_MIN_INTERVAL
        models._cycle_drain()
        self.assertEqual(len(self.launched), 2)

    def test_defers_while_agent_job_busy_then_runs_once_and_gives_up(self):
        self.code[0] = 409
        models.request_proxy_cycle("/w/a", "aliases")
        self.assertEqual(list(models._CYCLE_PENDING), ["/w/a"])
        models._cycle_drain()
        self.code[0] = 202                                                     # the slot frees
        models._cycle_drain()
        models._cycle_drain()
        self.assertEqual(models._CYCLE_PENDING, {})
        self.assertEqual(len(self.launched), 3)                                # 409, 409, then ONE run (the drain after is empty)
        self.assertEqual(self.rec, [])
        self.code[0] = 409
        models.request_proxy_cycle("/w/c", "aliases")
        for _ in range(models.CYCLE_MAX_TRIES + 1):
            models._cycle_drain()
        self.assertEqual(models._CYCLE_PENDING, {})
        self.assertEqual(self.rec, [("/w/c", "proxy restart deferred — agent job busy")])


class TestProxyCycleJob(JobBase):
    A, B = "/bin/claude-a", "/bin/claude-b"

    def setUp(self):
        super().setUp()
        self.panes = ["t1", "t2", "t3", "t4", "t6"]
        self.tv._wrapper_live = lambda path: [{"id": t, "title": t} for t in self.panes] if path == self.A else [{"id": "t5", "title": "t5"}]
        self.tv.cands = [cand("t1", "S1"), cand("t2", "S2"),
                         cand("t3", "S3", dup_group=["t3", "t4"], primary=True), cand("t4", "S3", dup_group=["t3", "t4"], primary=False),
                         cand("t5", "S5"), cand("t6", "S6", stoppable=False, reason="not a plain TUI")]
        self.states = {"S1": "busy", "S2": "idle", "S3": "idle"}
        self.restarts = []
        for p in (mock.patch.object(ac, "AGENT_CYCLE_NOTICE_S", 0),
                  mock.patch.object(models, "_restart_target", lambda path: (None, 1)),
                  mock.patch.object(models, "restart_proxy",
                                    lambda path, **k: (self.tv.calls.append(("restart", path)), {"state": "ok", "detail": ""})[1])):
            p.start()
            self.addCleanup(p.stop)

    def cycle(self):
        code, body = ac._agent_launch("litellm", "proxy_cycle", ac._agent_job_proxy_cycle, (self.A, "aliases"))
        self.assertEqual(code, 202, body)
        self.wait()
        return ac._agent_snapshot()

    def test_proxy_cycle_order_and_scope(self):
        job = self.cycle()
        kinds = [c[0] if c[0] != "restart" else "restart" for c in self.tv.calls if c[0] in ("stop", "restart", "open")]
        self.assertEqual(kinds, ["stop"] * 4 + ["restart"] + ["open"] * 3)   # every stop, then the proxy, then the resumes
        self.assertEqual(sorted(self.tv.stops()), ["t1", "t2", "t3", "t4"])    # wrapper A's stoppable panes only: not t5 (B), not t6
        self.assertEqual([c for c in self.tv.calls if c[0] == "restart"], [("restart", self.A)])
        opens = {o["session"]: o for o in self.tv.opens()}
        self.assertEqual(sorted(opens), ["S1", "S2", "S3"])
        self.assertEqual(opens["S1"].get("prompt"), ac.AGENT_RESUME_PROMPT)    # busy: with the prompt
        self.assertNotIn("prompt", opens["S2"])                                # idle: without
        self.assertNotIn("prompt", opens["S3"])
        its = {i["tty"]: i for i in job["items"]}
        self.assertEqual(its["t4"]["outcome"], "closed")                       # the dup copy is closed, resumed once
        self.assertEqual(its["t6"]["outcome"], "not_restarted")
        self.assertNotIn("t5", its)
        self.assertEqual(job["state"], "done")
        self.assertIn("proxy restarted", job["summary"])
        self.assertIn("resumed 3 of 3", job["summary"])

    def test_a_restart_that_cannot_succeed_stops_nothing(self):                  # review B-m1
        with mock.patch.object(models, "_restart_target", side_effect=models.ModelError("no usable litellm.pid")):
            job = self.cycle()
        self.assertEqual(self.tv.stops(), [])
        self.assertEqual(job["state"], "failed")
        self.assertIn("no usable litellm.pid", job["summary"])

    def test_a_copy_of_the_session_outside_the_wrapper_blocks_its_group(self):    # review B-m5
        self.panes.append("t8")
        self.tv.cands += [cand("t8", "S8", dup_group=["t8", "t9"]), cand("t9", "S8", dup_group=["t8", "t9"])]
        job = self.cycle()                                                   # t9 is a plain pane of another wrapper
        self.assertNotIn("t8", self.tv.stops())
        self.assertEqual({i["tty"]: i["outcome"] for i in job["items"]}["t8"], "not_restarted")

    def test_notice_names_wrapper_and_terminals_before_any_stop(self):
        seen = []
        orig = ac.time.sleep
        with mock.patch.object(ac.time, "sleep", lambda s: seen.append(((ac._agent_snapshot() or {}).get("step"), list(self.tv.stops()))) if s == 0 else orig(s)):
            self.cycle()
        self.assertTrue(seen)
        step, stops_then = seen[0]
        self.assertEqual(stops_then, [])                                       # the notice is up before the first stop
        self.assertIn("claude-a", step)
        for t in ("TS1", "TS2", "TS3"):                                        # the titles of the terminals about to close
            self.assertIn(t, step)
        self.assertNotIn("TS5", step)

    def test_refused_stop_skips_restart_and_resumes_stopped(self):
        self.tv.stop_res = {"t2": {"confirmed": False}}
        job = self.cycle()
        self.assertEqual([o["session"] for o in self.tv.opens()], ["S1"])          # the one already stopped
        self.assertEqual(self.tv.stops(), ["t1", "t2"])                           # nothing after the failure
        its = {i["tty"]: i for i in job["items"]}
        self.assertEqual(its["t2"]["outcome"], "unconfirmed")
        self.assertEqual((its["t3"]["outcome"], its["t3"]["detail"]), ("not_restarted", ac.AGENT_CYCLE_KEPT))
        self.assertEqual([c for c in self.tv.calls if c[0] == "restart"], [])


class TestAgentJobHeader(unittest.TestCase):
    def setUp(self):
        from tests.test_cr_routes import _ServerCase
        self.case = type("C", (_ServerCase,), {"runTest": lambda s: None})()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.addCleanup(setattr, ac, "_AGENT_JOB", ac._AGENT_JOB)

    def header(self):
        c = http.client.HTTPConnection("127.0.0.1", self.case.port, timeout=10)
        c.request("GET", "/api/list")
        r = c.getresponse()
        r.read()
        h = r.getheader("X-Agent-Job")
        c.close()
        return h

    def test_list_header_announces_proxy_cycle_job(self):
        ac._AGENT_JOB = None
        self.assertIsNone(self.header())
        ac._AGENT_JOB = {"id": 7, "action": "proxy_cycle", "state": "running", "finished": None}
        self.assertEqual(self.header(), "7:proxy_cycle")                       # while it runs
        ac._AGENT_JOB = {"id": 7, "action": "proxy_cycle", "state": "done", "finished": time.time() - 5}
        self.assertEqual(self.header(), "7:proxy_cycle")                       # and for 60 s after
        ac._AGENT_JOB = {"id": 7, "action": "proxy_cycle", "state": "done", "finished": time.time() - 120}
        self.assertIsNone(self.header())


MASTER = "sk-master-SENTINEL-never-in-a-result"


class _FakeProxy:
    """A loopback LiteLLM: GET /v1/models and POST /v1/messages, authenticated by x-litellm-api-key. Records every request."""

    def __init__(self, port, served, statuses):
        self.hits, self.served, self.statuses = [], served, statuses
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def _auth(self):
                return self.headers.get("x-litellm-api-key") == "Bearer " + MASTER

            def do_GET(self):
                outer.hits.append(("GET", self.path))
                if not self._auth():
                    return self._send(401, {"error": {"message": "bad master"}})
                self._send(200, {"data": [{"id": m} for m in outer.served]})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                outer.hits.append(("POST", self.path, body))
                if not self._auth():
                    return self._send(401, {"error": {"message": "bad master"}})
                st, msg = outer.statuses.get(body.get("model"), (200, ""))
                self._send(st, {"error": {"message": msg + " " + MASTER}} if st != 200 else {"content": [{"text": "pong"}]})

            def _send(self, code, obj):
                b = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()

    def posts(self):
        return [h for h in self.hits if h[0] == "POST"]


class _TestBase(_Create):
    PRICES = {"vendor/a": (1.0, 5.0), "vendor/b": (0.5, 2.5)}

    def setUp(self):
        super().setUp()
        self.litellm()
        self.r = models.create_wrapper("claude-new")
        self.path, self.port = self.r["path"], self.r["port"]
        with open(os.path.join(self.cfg, "claude-new", "master.key"), "w") as f:
            f.write(MASTER)
        self.addCleanup(clear_listing)
        for m in ("_BLOCKED_SEEN",):
            getattr(models, m).clear()
            self.addCleanup(getattr(models, m).clear)
        models._TEST_LAST_REAL.clear()
        self.addCleanup(models._TEST_LAST_REAL.clear)
        p = mock.patch.object(accounts, "openrouter_usage", return_value={"state": "ok", "refreshing": False})
        p.start()
        self.addCleanup(p.stop)
        self.listed = ["vendor/a", "vendor/b", "vendor/c", "vendor/d"]
        seed_listing(self.listed, prices=self.PRICES)
        models.discover(refresh=True, wait=True)
        models.sync_aliases(self.path)                         # aliases for everything listed
        models.discover(refresh=True, wait=True)
        self.proxy = _FakeProxy(self.port, self.listed + ["claude-opus-5-5"], {})
        self.addCleanup(self.proxy.close)
        p = mock.patch.object(models, "_port_ready", side_effect=lambda port: port == self.port)
        p.start()
        self.addCleanup(p.stop)

    def run_test(self, **body):
        code, out = models.api_wrapper_action(dict({"action": "test", "path": self.path}, **body))
        if code == 202:
            models._TEST_THREAD.join(30)
        return code, out

    def state(self):
        w = [x for x in models.api_models(refresh=True)["wrappers"] if x["path"] == self.path][0]
        return w["test"]


class TestWrapperTest(_TestBase):
    def test_free_checks_make_no_billable_call(self):
        code, out = self.run_test()
        self.assertEqual(code, 202, out)
        self.assertEqual(self.proxy.posts(), [])                              # no POST /messages anywhere
        self.assertEqual([h[1] for h in self.proxy.hits], ["/v1/models"])      # the free alias listing, nothing else
        t = self.state()
        self.assertEqual((t["phase"], t["state"]), ("checks", "done"))
        chk = {c["id"]: c for c in t["checks"]}
        for k in ("key_valid", "listing", "proxy_running", "key_fresh", "aliases_synced", "aliases_loaded"):
            self.assertEqual(chk[k]["state"], "ok", chk[k])
        rows = {r["id"]: r for r in t["rows"]}
        self.assertEqual((rows["vendor/a"]["alias"], rows["vendor/a"]["listed"], rows["vendor/a"]["blocked"]), (True, True, ""))
        self.assertTrue(rows["vendor/a"]["ok"])
        est = t["estimate"]
        by = {r["id"]: r for r in est["rows"]}
        self.assertAlmostEqual(by["vendor/a"]["usd"], (20 * 1.0 + 8 * 5.0) / 1e6)
        self.assertAlmostEqual(by["vendor/b"]["usd"], (20 * 0.5 + 8 * 2.5) / 1e6)
        self.assertEqual(by["vendor/c"]["usd"], None)                          # unpriced: "price unknown"
        self.assertAlmostEqual(est["total_usd"], by["vendor/a"]["usd"] + by["vendor/b"]["usd"])
        self.assertEqual(est["tokens"], {"in": 20, "out": 8})
        self.assertIn("claude-opus-5-5", [r["id"] for r in est.get("skipped", [])])   # subscription alias: not tested
        self.assertNotIn(MASTER, json.dumps(t))
        # a dead key and a stale proxy show up as failed free checks (and the shell-launch hint)
        with mock.patch.object(accounts, "openrouter_usage", return_value={"state": "rejected", "refreshing": False, "error": "no"}):
            self.run_test()
        t = self.state()
        self.assertEqual({c["id"]: c["state"] for c in t["checks"]}["key_valid"], "fail")

    def test_real_test_needs_cost_confirm_then_classifies(self):
        self.proxy.statuses.update({"vendor/b": (401, "key"), "vendor/c": (400, "no healthy deployments for this model"),
                                    "vendor/d": (404, "blocked by guardrail")})
        code, out = self.run_test(real=True)
        self.assertEqual(code, 409, out)
        self.assertEqual(out["needs"], "confirm")
        self.assertGreater(out["estimate"]["total_usd"], 0)
        self.assertEqual(self.proxy.posts(), [])                              # nothing sent before the confirm
        code, out = self.run_test(real=True, confirm=True)
        self.assertEqual(code, 202, out)
        t = self.state()
        self.assertEqual(t["phase"], "real")
        res = {r["id"]: r["real"]["state"] for r in t["rows"] if r.get("real")}
        self.assertEqual(res, {"vendor/a": "ok", "vendor/b": "key_rejected", "vendor/c": "not_aliased", "vendor/d": "blocked"})
        posts = self.proxy.posts()
        self.assertEqual(sorted(h[2]["model"] for h in posts), ["vendor/a", "vendor/b", "vendor/c", "vendor/d"])
        self.assertTrue(all(h[1] == "/v1/messages" and h[2]["max_tokens"] == 8 for h in posts))
        self.assertIn("vendor/d", models._BLOCKED_SEEN)                         # a guardrail 404 makes the id unselectable
        self.assertTrue([c for c in models.catalog(models.discover()) if c["id"] == "vendor/d"][0]["blocked"])
        blob = json.dumps(t)
        self.assertNotIn(MASTER, blob)                                         # the master key (even echoed by the proxy) never leaks
        self.assertNotIn(SENTINEL, blob)
        code, out = self.run_test(real=True, confirm=True)                      # the same wrapper again inside 30 s
        self.assertEqual(code, 400)
        self.assertIn("wait", out["error"])

    def test_real_test_caps_and_no_key_no_network(self):
        many = ["vendor/m%02d" % i for i in range(60)]
        self.proxy.served.extend(many)
        seed_listing(self.listed + many, prices=self.PRICES)
        models.sync_aliases(self.path)
        models.discover(refresh=True, wait=True)
        self.run_test()
        code, out = self.run_test(real=True, confirm=True)
        self.assertEqual(code, 202, out)
        self.assertEqual(len(self.proxy.posts()), models.TEST_MAX_IDS)          # at most 40 per confirm
        n = len(self.proxy.hits)
        models._TEST_LAST_REAL.clear()
        with open(self.ccfg, "w") as f:
            json.dump({}, f)                                                    # no key saved: nothing at all goes out
        code, out = self.run_test(real=True, confirm=True)
        self.assertEqual(code, 400)
        self.assertEqual(len(self.proxy.hits), n)

    def test_or_lib_real_test_goes_through_openrouter_probe(self):
        orw = self.wrapper("claude-or", OR_TEXT)
        models.discover(refresh=True, wait=True)
        seen = []

        class Opener:
            def open(s, req, timeout=None):
                seen.append((req.full_url, req.get_header("Authorization"), json.loads(req.data), timeout))

                class R:
                    def read(self, n=-1):
                        return b'{"content": []}'

                    def close(self):
                        pass
                return R()
        with mock.patch.object(accounts, "_acct_open", return_value=Opener()):
            code, out = models.api_wrapper_action({"action": "test", "path": orw})
            models._TEST_THREAD.join(30)
            self.assertEqual(code, 202, out)
            self.assertEqual(seen, [])                                          # free checks: no probe
            code, out = models.api_wrapper_action({"action": "test", "path": orw, "real": True})
            self.assertEqual(code, 409)
            code, out = models.api_wrapper_action({"action": "test", "path": orw, "real": True, "confirm": True})
            models._TEST_THREAD.join(30)
        self.assertEqual(code, 202, out)
        self.assertTrue(seen)
        for url, auth, body, to in seen:
            self.assertEqual(url, "https://us.openrouter.ai/api/v1/messages")   # the constant URL
            self.assertEqual(auth, "Bearer " + SENTINEL)
            self.assertEqual((body["max_tokens"], len(body["messages"])), (8, 1))
            self.assertLessEqual(to, 20)
        self.assertEqual(sorted(b["model"] for _u, _a, b, _t in seen), sorted(self.listed))
        w = [x for x in models.api_models(refresh=True)["wrappers"] if x["path"] == orw][0]
        self.assertNotIn(SENTINEL, json.dumps(w["test"]))

    def test_openrouter_probe_refuses_bad_ids_and_no_key(self):
        with mock.patch.object(accounts, "_acct_open", side_effect=AssertionError("no network")):
            for bad in ("", "x y", "a;b", None, "../x"):
                with self.assertRaises(ValueError):
                    accounts.openrouter_probe(bad)
            with open(self.ccfg, "w") as f:
                json.dump({}, f)
            self.assertEqual(accounts.openrouter_probe("vendor/a")[0], None)    # no key: no request


class TestWrapperActionsRefuseNonLocal(_TestBase):
    def setUp(self):
        super().setUp()
        from tests.test_cr_routes import _ServerCase
        self.case = type("C", (_ServerCase,), {"runTest": lambda s: None})()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def raw(self, payload, headers=None):
        body = json.dumps(payload).encode()
        c = http.client.HTTPConnection("127.0.0.1", self.case.port, timeout=10)
        c.request("POST", "/api/models/wrapper", body=body,
                  headers=dict({"Content-Type": "application/json", "Content-Length": str(len(body))}, **(headers or {})))
        r = c.getresponse()
        out = json.loads(r.read() or "{}")
        c.close()
        return r.status, out

    def test_wrapper_actions_new_refuse_non_local(self):
        n = len(self.proxy.hits)
        for act in ("test", "upgrade", "restart_proxy"):
            for h in ({"X-Forwarded-For": "1.2.3.4"}, {"Origin": "http://evil.example"}):
                with self.subTest(act=act, h=h):
                    self.assertEqual(self.raw({"action": act, "path": self.path, "real": True, "confirm": True}, h)[0], 403)
        self.assertEqual(len(self.proxy.hits), n)
        st, j = self.raw({"action": "test", "path": self.path})                # local: accepted, runs on a thread
        self.assertEqual(st, 202, j)
        models._TEST_THREAD.join(30)



# ---- health belongs to one wrapper, and proxy errors are not model errors (CP4) ------------------------------------
_NODE = shutil.which("node")                              # looked up before _Wrappers narrows PATH


def _stale(node):
    """Every dict anywhere in `node` whose state is proxy_stale."""
    if isinstance(node, dict):
        return ([node] if node.get("state") == "proxy_stale" else []) + [x for v in node.values() for x in _stale(v)]
    return [x for v in node for x in _stale(v)] if isinstance(node, list) else []


class _Health(_Wrappers):
    """The page's own path: real transcript lines -> usage_acc.sweep -> index.db -> api_models() -> ext_models.js."""

    def setUp(self):
        super().setUp()
        self.up, self.sids = set(), 0
        cfgfile = os.path.join(self.tmp, "config.json")
        with open(cfgfile, "w") as f:
            json.dump({}, f)
        for p in (mock.patch.object(config, "CONFIG_FILE", cfgfile),
                  mock.patch.object(config, "INDEX_DB", os.path.join(self.tmp, "index.db")),
                  mock.patch.object(registry, "PROVIDERS", [ClaudeProvider()]),
                  mock.patch.object(models, "_port_ready", side_effect=lambda port: port in self.up),
                  mock.patch.object(models, "_MODEL_HEALTH_MEMO", [None, None]),
                  mock.patch.object(models, "_PROXY_CHECK", {})):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(clear_listing)
        seed_listing(["moonshotai/kimi-k3"])
        self.a, self.b = self._mix("claude-a", 4011), self._mix("claude-b", 4012)
        self.orw = self.wrapper("claude-or", OR_TEXT)
        models.discover(refresh=True, wait=True)

    def _mix(self, name, port):
        self.yaml(name)
        pid = os.path.join(self.cfg, name, "litellm.pid")
        with open(pid, "w") as f:
            f.write("1")
        t = time.time() + 5                                  # newer than the yaml: no aliases pending
        os.utime(pid, (t, t))
        return self.wrapper(name, MIX_TEXT.replace("claude-mix", name).replace("4010", str(port)))

    @staticmethod
    def ts(ago=5.0):
        t = time.time() - ago
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".%03dZ" % int(t % 1 * 1000)

    def errors(self, model, wrapper, *errs):
        """A transcript of failed requests for `model` -- errs are (status, message, timestamp) -- in a session
        launched on `wrapper` (None: no launch record)."""
        self.sids += 1
        sid = "00000000-0000-4000-8000-%012d" % self.sids
        d = os.path.join(config.PROJECTS, "proj")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, sid + ".jsonl"), "w") as f:
            for status, msg, ts in errs:
                f.write(json.dumps({"type": "api-request", "timestamp": ts, "params": {"model": model}}) + "\n")
                f.write(json.dumps({"type": "assistant", "isApiErrorMessage": True, "timestamp": ts,
                                    "apiErrorStatus": status, "apiErrorParams": {"server_message": msg},
                                    "message": {"role": "assistant", "model": "<synthetic>", "id": "m", "content": []}})
                        + "\n")
        for _ in range(6):
            if usage_acc.sweep()["state"] == "ready":
                break
        if wrapper:
            def mut(doc):
                doc.setdefault("sessions", {})[sid] = {"wrapper": wrapper, "roles": {}, "at": self.sids}
            store._update_json(config.MIX_FILE, mut)
        return sid

    def refused(self, ago=5.0):                              # no HTTP status at all: conn_refused
        return (None, "Connection refused", self.ts(ago))

    def no_healthy(self, ago=5.0):
        return (400, "no healthy deployments", self.ts(ago))

    def forbidden(self, ago=5.0):
        return (403, "forbidden", self.ts(ago))

    def state(self, wrapper, mid):
        return (models.model_health().get((wrapper, mid)) or {}).get("state", "ok")

    def rows(self):
        return {w["path"]: w for w in models.api_models()["wrappers"]}

    def picker(self, data, path):
        """The role <select> options the page builds for `path` out of that very api_models() body."""
        script = _DOM + ("\nvar d = %s;\nconsole.log(JSON.stringify(EM.roleDefaultOptions(d, {id: 'implementer'}, %s)));"
                         % (json.dumps(data), json.dumps(path)))
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(script)
        self.addCleanup(os.unlink, fh.name)
        r = subprocess.run([_NODE, fh.name, os.path.join(_WEB, "ext_models.js")], capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-900:])
        return {o[0]: o[1] for o in json.loads(r.stdout)}


class TestWrapperErrorHealth(_Health):
    def test_alias_with_unlisted_upstream_is_removed(self):
        seed_listing(["vendor/other"])                       # or-high's upstream left the key
        self.assertEqual(self.state(self.a, "or-high"), "removed")
        self.assertEqual(self.state(self.a, "claude-opus-5-5"), "ok")

    def test_same_error_in_two_transcripts_counts_once(self):
        one = self.forbidden()
        self.errors("or-high", self.a, one)
        self.errors("or-high", self.a, one)                  # the same line, copied into another transcript
        h = models.model_health()[(self.a, "or-high")]
        self.assertEqual((h["bad"], h["state"]), (1, "ok"))

    def test_independent_errors_in_one_second_both_count(self):
        t = int(time.time()) - 5
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t))
        self.errors("or-high", self.a, (403, "forbidden", stamp + ".100Z"))
        self.errors("or-high", self.a, (403, "forbidden", stamp + ".900Z"))
        self.assertEqual(self.state(self.a, "or-high"), "unroutable")

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_stale_label_gone_as_soon_as_proxy_works(self):
        config.MIX_ROLES, config.MIX_WRAPPER = "main=claude-opus-5-5\\nimplementer=or-high", self.a
        self.errors("claude-opus-5-5", self.a, self.refused(6), self.refused(3))
        seen = []
        for up in (set(), {4011, 4012}):                     # the proxy is down, then works again
            self.up = up
            data = models.api_models()
            entry = models.wrapper_entry(self.a)
            run = models.resolve_roles(entry, {"main": "claude-opus-5-5"})
            seen.append((_stale(data), [r["state"] for r in run.rows], [r["heal"] for r in run.rows if r["heal"]],
                         self.picker(data, self.a).get("claude-opus-5-5", "").count("stale")))
        self.assertEqual(seen[1], ([], ["ok"], [], 0))       # works again: gone at the next read
        self.assertEqual(seen[0], ([], ["ok"], [], 0))       # and a stopped proxy was never a model failure

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_state_on_one_wrapper_not_shown_on_another_or_in_catalog(self):
        config.MIX_ROLES = "implementer=or-high"
        self.errors("or-high", self.a, self.forbidden(6), self.forbidden(3))
        data = models.api_models()
        rows = {w["path"]: w for w in data["wrappers"]}
        self.assertEqual(rows[self.a]["health"]["or-high"]["state"], "unroutable")
        self.assertEqual(rows[self.a]["role_health"]["implementer"]["state"], "unroutable")
        for other in (self.b, models.PLAIN, self.orw):
            self.assertNotEqual((rows[other]["health"].get("or-high") or {}).get("state"), "unroutable", other)
            self.assertNotIn("unroutable", " ".join(self.picker(data, other).values()), other)
        self.assertNotIn("health", data)                     # no fold across wrappers
        self.assertNotIn("unroutable", json.dumps(data["catalog"]))
        self.assertNotIn(self.b, data["role_conflicts"])
        self.assertIn("unroutable", self.picker(data, self.a)["or-high"])
        config.MIX_WRAPPER = self.b                          # a save is judged on the default wrapper only
        self.assertEqual(models.role_save_refusals("implementer=or-high"), [])
        config.MIX_WRAPPER = self.a
        self.assertEqual([r[:2] for r in models.role_save_refusals("implementer=or-high")],
                         [("implementer", "or-high")])

    def test_error_counts_only_for_the_recorded_wrapper(self):
        self.errors("or-high", None, self.forbidden(6), self.forbidden(3))
        self.assertEqual([self.state(p, "or-high") for p in (self.a, self.b, models.PLAIN)], ["ok"] * 3)
        self.errors("or-high", self.b, self.forbidden(9), self.forbidden(8))
        self.assertEqual([self.state(p, "or-high") for p in (self.a, self.b, models.PLAIN)], ["ok", "unroutable", "ok"])

    def test_neutral_conn_refused_with_proxy_down_is_not_model_stale(self):
        self.errors("or-high", self.a, self.refused())
        self.assertEqual(self.state(self.a, "or-high"), "ok")

    def test_conn_refused_row_does_not_disqualify_fallback_candidate(self):
        self.up = {4011}
        self.errors("claude-opus-5-5", self.a, self.refused())
        entry = models.wrapper_entry(self.a)
        cmap = {c["id"]: c for c in models.catalog(models._cached())}
        config.MIX_ROLES = "main=claude-opus-5-5"
        self.assertEqual(models.fallback_for(entry, "main", "claude-opus-4-1", cmap), "claude-opus-5-5")

    def test_suspect_still_detected(self):
        self.up = {4011}
        self.errors("or-high", self.a, self.no_healthy(6), self.no_healthy(3))
        self.assertEqual(self.state(self.a, "or-high"), "suspect")

    def test_proxy_state_change_invalidates_health_memo(self):
        self.errors("or-high", self.a, self.no_healthy(6), self.no_healthy(3))
        self.assertEqual(self.state(self.a, "or-high"), "ok")            # down: nothing to suspect
        self.up = {4011}
        self.assertEqual(self.state(self.a, "or-high"), "suspect")

    def test_fresh_live_listing_clears_stale_proxy_verdict(self):
        self.up = {4011}
        started = models.proxy_status(models.wrapper_entry(self.a))["started_at"]

        def check(ids):
            models._PROXY_CHECK[self.a] = {"state": "ok", "at": time.time(), "ids": ids, "started_at": started}
        check({"claude-opus-5-5"})
        self.assertEqual(self.state(self.a, "or-high"), "proxy_stale")
        check({"claude-opus-5-5", "or-high"})
        self.assertEqual(self.state(self.a, "or-high"), "ok")

    def test_listing_completeness_invalidates_health_memo(self):
        listing = [set(), True, True]
        gone = "vendor/gone"
        entry = dict(models.wrapper_entry(self.orw), role_defaults={"implementer": gone})
        cmap = {}
        with mock.patch.object(models, "_cached", return_value=[entry]), \
             mock.patch.object(models, "_listing", side_effect=lambda: tuple(listing)):
            self.assertEqual(models.model_health(cmap)[(self.orw, gone)]["state"], "removed")
            listing[2] = False                               # the same rows, now stale: nothing can be judged removed
            self.assertEqual(models.model_health(cmap)[(self.orw, gone)]["state"], "ok")

    def test_suspect_expires_without_new_rows(self):
        self.up = {4011}
        self.errors("or-high", self.a, self.no_healthy(6), self.no_healthy(3))
        self.assertEqual(self.state(self.a, "or-high"), "suspect")
        with mock.patch.object(models.time, "time", return_value=time.time() + 700):
            self.assertEqual(self.state(self.a, "or-high"), "ok")

    def test_health_memo_sees_deleted_row(self):
        self.errors("or-high", self.a, self.forbidden(9), self.forbidden(6), self.refused(3))
        self.assertEqual(self.state(self.a, "or-high"), "unroutable")
        db = sqlite3.connect(config.INDEX_DB)
        db.execute("DELETE FROM apierr WHERE t=(SELECT MIN(t) FROM apierr)")     # not the newest row
        db.commit()
        db.close()
        self.assertEqual(self.state(self.a, "or-high"), "ok")


if __name__ == "__main__":
    unittest.main()
