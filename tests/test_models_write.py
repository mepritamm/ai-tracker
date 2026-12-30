"""Model picker writes (bob/models.py): S5 alias sync into a fenced yaml block, S6 create/recreate of a managed
wrapper and the background LiteLLM install. Everything runs in temp dirs through the late-bound config paths with
fake wrappers, a fake `uv` and a fake `litellm`; the real ~/.local/bin, ~/.config, uv and litellm are never touched."""
import http.client, json, os, shutil, stat, subprocess, sys, tempfile, textwrap, threading, time, unittest
from unittest import mock

from bob import config, models, store
from bob import gateway
from tests.test_models import MIX_TEXT, YAML_TEXT, OR_TEXT, _Wrappers, _Base


def _body(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _outside_fence(text):
    out, skip = [], False
    for l in text.splitlines(keepends=True):
        if l.strip().startswith("# >>> ai-tracker aliases"):
            skip = True
        if not skip:
            out.append(l)
        if l.strip().startswith("# <<< ai-tracker aliases"):
            skip = False
    return "".join(out)


class _Sync(_Wrappers):
    def setUp(self):
        super().setUp()
        self.mix = self.wrapper("claude-mix", MIX_TEXT)
        self.yaml("claude-mix")
        self.ypath = os.path.join(self.cfg, "claude-mix", "litellm.yaml")
        config.MIX_MODELS = "vendor/new-model\nother/model:free"
        models.discover(refresh=True, wait=True)


class TestAliases(_Sync):
    def test_sync_writes_only_fenced_block_idempotent(self):
        before = _body(self.ypath)
        r = models.sync_aliases(self.mix)
        after = _body(self.ypath)
        self.assertTrue(r["written"])
        self.assertEqual(sorted(r["aliases"]), ["moonshotai/kimi-k3", "other/model:free", "vendor/new-model"])
        self.assertEqual(_outside_fence(after), before)                 # bytes outside the fence are untouched
        self.assertIn(models.FENCE_BEGIN, after)
        r2 = models.sync_aliases(self.mix)                              # second run: nothing to do
        self.assertFalse(r2["written"])
        self.assertEqual(_body(self.ypath), after)
        # the new aliases are now launchable (validate reads the yaml aliases of the chosen wrapper)
        models.discover(refresh=True, wait=True)
        entry, clean = models.validate(self.mix, {"implementer": "vendor/new-model"})
        self.assertEqual(clean, {"implementer": "vendor/new-model"})

    def test_adding_an_id_never_writes_yaml(self):
        before, mt = _body(self.ypath), os.stat(self.ypath).st_mtime_ns
        config.MIX_MODELS += "\nanother/one"
        models.api_models(refresh=True)
        models.discover(refresh=True, wait=True)
        self.assertEqual(_body(self.ypath), before)
        self.assertEqual(os.stat(self.ypath).st_mtime_ns, mt)

    def test_sync_refuses_flow_or_duplicate_or_missing_model_list(self):
        for bad in ("litellm_settings:\n  drop_params: true\n",                         # no model_list
                    "model_list:\n  - model_name: a\nmodel_list:\n  - model_name: b\n",  # duplicated
                    "model_list: [ { model_name: a } ]\n"):                              # flow style
            with self.subTest(bad=bad[:30]):
                with open(self.ypath, "w") as f:
                    f.write(bad)
                with self.assertRaises(models.ModelError):
                    models.sync_aliases(self.mix)
                self.assertEqual(_body(self.ypath), bad)
        with open(self.ypath, "w") as f:                                 # an unterminated fence
            f.write("model_list:\n  # >>> ai-tracker aliases (managed; edit in the tracker) >>>\n  - model_name: a\n")
        with self.assertRaises(models.ModelError):
            models.sync_aliases(self.mix)

    def test_block_entries_have_or_api_base_and_env_key(self):
        models.sync_aliases(self.mix)
        block = _body(self.ypath).split(models.FENCE_BEGIN)[1].split(models.FENCE_END)[0]
        entries = [l for l in block.splitlines() if "litellm_params" in l]
        self.assertEqual(len(entries), 3)
        for l in entries:
            self.assertIn('api_base: "https://us.openrouter.ai/api"', l)
            self.assertIn('api_key: "os.environ/OPENROUTER_API_KEY"', l)
            self.assertNotIn("sk-", l)

    def test_skips_ids_defined_outside_fence(self):
        # L3: a duplicate model_name would make LiteLLM load-balance two deployments
        with open(self.ypath, "a") as f:
            pass
        text = _body(self.ypath).replace("  - model_name: or-high", "  - model_name: vendor/new-model\n"
                                         "    litellm_params: { model: anthropic/vendor/new-model }\n"
                                         "  - model_name: or-high")
        with open(self.ypath, "w") as f:
            f.write(text)
        r = models.sync_aliases(self.mix)
        self.assertNotIn("vendor/new-model", r["aliases"])
        self.assertEqual(_body(self.ypath).count('model_name: "vendor/new-model"'), 0)
        self.assertEqual(_body(self.ypath).count("model_name: vendor/new-model"), 1)

    def test_refuses_unscanned_or_non_mix_path_and_symlinked_yaml(self):
        for p in ("/etc/passwd", os.path.join(self.bin, "nope"), "claude", ""):
            with self.subTest(p=p):
                with self.assertRaises(models.ModelError):
                    models.sync_aliases(p)
        orp = self.wrapper("claude-or", OR_TEXT)
        models.discover(refresh=True, wait=True)
        with self.assertRaises(models.ModelError) as cm:
            models.sync_aliases(orp)
        self.assertIn("Bob can sync", str(cm.exception))
        real = os.path.join(self.tmp, "real.yaml")
        shutil.move(self.ypath, real)
        os.symlink(real, self.ypath)
        with self.assertRaises(models.ModelError):
            models.sync_aliases(self.mix)

    def test_backup_kept_once_for_discovered_yaml_only(self):
        before = _body(self.ypath)
        models.sync_aliases(self.mix)
        bak = self.ypath + ".ai-tracker.bak"
        self.assertEqual(_body(bak), before)
        config.MIX_MODELS += "\nthird/model"
        models.sync_aliases(self.mix)
        self.assertEqual(_body(bak), before)                              # the ORIGINAL, not the second state

    def test_result_names_live_mix_sessions(self):
        with mock.patch.object(models, "live_panes", return_value=[{"id": "t1", "title": "repo"}]):
            r = models.sync_aliases(self.mix)
        self.assertEqual(r["live"], [{"id": "t1", "title": "repo"}])
        self.assertEqual(r["live_sessions"], 1)

    def test_file_changed_underneath_is_not_overwritten(self):
        real_catalog = models.catalog

        def racing(wr=None):                          # runs between the yaml read and the replace
            with open(self.ypath, "a") as f:
                f.write("# someone else\n")
            return real_catalog(wr)
        with mock.patch.object(models, "catalog", racing):
            with self.assertRaises(models.ModelError):
                models.sync_aliases(self.mix)
        self.assertTrue(_body(self.ypath).rstrip().endswith("# someone else"))


class TestWrapperRoute(_Sync):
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

    def test_wrapper_actions_refuse_non_local_and_bad_actions(self):
        before = _body(self.ypath)
        for h in ({"X-Forwarded-For": "1.2.3.4"}, {"Origin": "http://evil.example"}):
            with self.subTest(h=h):
                st, j = self.raw({"action": "sync", "path": self.mix}, h)
                self.assertEqual(st, 403)
        self.assertEqual(_body(self.ypath), before)
        st, j = self.raw({"action": "rm -rf", "path": self.mix})
        self.assertEqual(st, 400)
        st, j = self.raw({"action": "sync", "path": "/etc/passwd"})
        self.assertEqual(st, 400)
        self.assertEqual(_body(self.ypath), before)

    def test_sync_over_http_writes_block_and_names_live(self):
        with mock.patch.object(models, "live_panes", return_value=[{"id": "t9", "title": "x"}]):
            st, j = self.raw({"action": "sync", "path": self.mix})
        self.assertEqual(st, 200, j)
        self.assertTrue(j["written"])
        self.assertEqual(j["live_sessions"], 1)
        self.assertIn(models.FENCE_BEGIN, _body(self.ypath))


# ---- S6: create / recreate / install -----------------------------------------------------------------------
SENTINEL = "sk-or-SENTINEL-must-never-reach-a-file-or-argv"
STUB_LITELLM = """#!%s
import http.server, os, sys, time
a = sys.argv
port = int(a[a.index("--port") + 1])
with open(os.environ["STUB_STARTED"], "a") as f:
    f.write("started\\n")
import hashlib
with open(os.environ["STUB_STARTED"] + ".key", "w") as f:
    f.write(hashlib.sha256(os.environ.get("OPENROUTER_API_KEY", "").encode()).hexdigest())
time.sleep(float(os.environ.get("STUB_DELAY", "0")))
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *a):
        pass
http.server.HTTPServer(("127.0.0.1", port), H).serve_forever()
""" % sys.executable
SEED_TEXT = """#!/usr/bin/env bash
set -euo pipefail
. "${OPENROUTER_POC_DIR:-$HOME/.config/openrouter-poc}/lib.sh"   # the key script (defines or_key)
key=$(or_key)
export ANTHROPIC_BASE_URL="http://127.0.0.1:9"
exec litellm_stub claude "$@"
"""
STUB_CLAUDE = """#!/bin/sh
echo $$ >"$STUB_CLAUDE_PID"
exec sleep 60
"""


class _Create(_Wrappers):
    def setUp(self):
        super().setUp()
        self.home = os.path.join(self.tmp, "home")
        self.tools = os.path.join(self.tmp, "tools")
        os.makedirs(os.path.join(self.home, ".local", "bin"))
        os.makedirs(self.tools)
        self.cfg = config.WRAPPER_CONFIG_ROOT = os.path.join(self.home, ".config")   # where a wrapper's $HOME/.config/<name> is
        os.makedirs(self.cfg)
        # the user's own wrapper that shows where the key script lives (a created wrapper copies that one line)
        self.seed = self.wrapper("claude-seed", SEED_TEXT)
        models.discover(refresh=True, wait=True)
        self._env0 = dict(os.environ)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self._env0)))
        os.environ["HOME"] = self.home
        os.environ.pop("OPENROUTER_POC_DIR", None)
        self.lib = os.path.join(self.home, ".config", "openrouter-poc", "lib.sh")       # what the seed wrapper sources
        os.makedirs(os.path.dirname(self.lib))
        with open(self.lib, "w") as f:
            f.write("or_key() { printf 'sk-or-stubkey'; }\n")
        os.environ["PATH"] = os.pathsep.join([self.bin, self.tools, "/usr/bin", "/bin", "/usr/sbin"])
        self.ccfg = os.path.join(self.tmp, "config.json")
        with open(self.ccfg, "w") as f:
            json.dump({"OPENROUTER_API_KEY": SENTINEL}, f)
        for k, v in (("CONFIG_FILE", self.ccfg),):
            p = mock.patch.object(config, k, v)
            p.start()
            self.addCleanup(p.stop)

    def litellm(self, text=STUB_LITELLM):
        p = os.path.join(self.home, ".local", "bin", "litellm")
        with open(p, "w") as f:
            f.write(text)
        os.chmod(p, 0o755)
        return p

    def uv(self):
        p = os.path.join(self.tools, "uv")
        with open(p, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(p, 0o755)
        return p

    def files(self, name):
        return (os.path.join(self.bin, name), os.path.join(self.cfg, name, "litellm.yaml"),
                os.path.join(self.cfg, name, "hooks.py"))


class TestCreate(_Create):
    def test_create_writes_three_files_modes_and_records(self):
        self.litellm()
        self.wrapper("claude-mix", MIX_TEXT)                     # claims port 4010
        models.discover(refresh=True, wait=True)
        r = models.create_wrapper("claude-new")
        binp, yp, hp = self.files("claude-new")
        self.assertEqual(r["path"], binp)
        self.assertEqual([stat.S_IMODE(os.stat(p).st_mode) for p in (binp, yp, hp)], [0o755, 0o600, 0o600])
        self.assertNotEqual(r["port"], 4010)
        self.assertTrue(models.PORT_LO <= r["port"] <= models.PORT_HI)
        text = _body(binp)
        self.assertIn('PORT="${CLAUDE_WRAPPER_PORT:-%d}"' % r["port"], text)
        self.assertIn("set -m", text)
        with open(hp, "rb") as f:
            self.assertEqual(f.read(), models.HOOKS_PY.encode())
        d = json.load(open(config.MIX_FILE))
        self.assertEqual(d["created"][binp]["port"], r["port"])
        e = [w for w in models.discover(refresh=True, wait=True) if w["path"] == binp][0]
        self.assertEqual((e["kind"], e["created"], e["proxy_in_pane"], e["port"]), ("mix", True, False, r["port"]))
        self.assertEqual(set(e["pickable"]), set(models.ROLE_IDS))
        self.assertIn("claude-fable-5-2", [a["name"] for a in e["aliases"]])        # L5: explicit claude-* routes

    def test_no_bob_key_in_template_files_or_launch_argv(self):
        # A5: the OpenRouter key comes from openrouter-poc's own config at run time, never from Bob
        self.litellm()
        config.MIX_MODELS = "vendor/new-model"
        models.discover(refresh=True, wait=True)
        r = models.create_wrapper("claude-new")
        blob = "".join(_body(p) for p in self.files("claude-new"))
        self.assertNotIn(SENTINEL, blob)                       # template 2 holds the key COMMAND (the config path), never the key
        self.assertIn(self.ccfg, blob)
        models.discover(refresh=True, wait=True)
        argv, _sid, _mix = models.launch_argv({"wrapper": r["path"], "roles": {"implementer": "vendor/new-model"}})
        self.assertNotIn(SENTINEL, " ".join(argv))
        self.assertIn("vendor/new-model", _body(self.files("claude-new")[1]))        # created with the current OR catalog

    def test_create_refuses_existing_name_onpath_bad_name_and_symlinks(self):
        self.litellm()
        for bad in ("claude", "mix", "Claude-x", "claude-", "claude-x y", "claude-" + "a" * 33, "claude-a/../b", "claude-é"):
            with self.subTest(bad=bad):
                with self.assertRaises(models.ModelError):
                    models.create_wrapper(bad)
        self.wrapper("claude-taken", "#!/bin/sh\n")
        with self.assertRaises(models.ModelError):
            models.create_wrapper("claude-taken")
        with open(os.path.join(self.tools, "claude-ontools"), "w") as f:       # on PATH, not in the bin dir
            f.write("#!/bin/sh\n")
        os.chmod(os.path.join(self.tools, "claude-ontools"), 0o755)
        with self.assertRaises(models.ModelError):
            models.create_wrapper("claude-ontools")
        os.makedirs(os.path.join(self.cfg, "claude-cfgexists"))
        with self.assertRaises(models.ModelError):
            models.create_wrapper("claude-cfgexists")
        target = os.path.join(self.tmp, "victim")                                # L2: a planted dangling symlink
        os.symlink(target, os.path.join(self.bin, "claude-link"))
        with self.assertRaises(models.ModelError):
            models.create_wrapper("claude-link")
        self.assertFalse(os.path.exists(target))
        os.symlink(self.tmp, os.path.join(self.cfg, "claude-cfglink"))
        with self.assertRaises(models.ModelError):
            models.create_wrapper("claude-cfglink")
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "litellm.yaml")))

    def test_bin_is_written_last_so_a_failed_create_leaves_nothing_classifiable(self):
        self.litellm()
        with mock.patch.object(models, "_excl_write", side_effect=[None, None, OSError("disk full")]):
            with self.assertRaises(models.ModelError):
                models.create_wrapper("claude-new")
        self.assertFalse(os.path.lexists(self.files("claude-new")[0]))
        self.assertFalse(os.path.lexists(os.path.join(self.cfg, "claude-new")) and
                         os.listdir(os.path.join(self.cfg, "claude-new")))

    def test_ports_are_distinct_and_skip_claimed(self):
        self.litellm()
        a = models.create_wrapper("claude-aa")["port"]
        b = models.create_wrapper("claude-bb")["port"]
        self.assertNotEqual(a, b)
        self.assertTrue(models.PORT_LO <= min(a, b) and max(a, b) <= models.PORT_HI)

    def test_litellm_missing_returns_409_then_installs_with_fixed_argv(self):
        uv, calls = self.uv(), []

        def fake_run(argv, timeout, env=None, cwd=None):
            calls.append((argv, timeout, env, cwd, threading.current_thread()))
            return 0, b"", b""
        os.environ.update(OPENROUTER_API_KEY=SENTINEL, ANTHROPIC_API_KEY="x", GITHUB_TOKEN="y", FOO_API_KEY="z",
                          UV_KEYRING_PROVIDER="subprocess", BOB_AUTH="u:p", SSL_CERT_FILE="/c.pem")
        code, out = models.api_wrapper_action({"action": "create", "name": "claude-new"})
        self.assertEqual((code, out["needs"]), (409, "confirm_litellm"))
        self.assertIn("uv tool install litellm[proxy]==1.110.2", out["notice"])
        self.assertFalse(os.path.lexists(self.files("claude-new")[0]))             # nothing written before the confirm
        self.assertEqual(calls, [])
        with mock.patch.object(models.update, "_run", fake_run):
            code, out = models.api_wrapper_action({"action": "create", "name": "claude-new", "confirm_litellm": True})
            self.assertEqual(code, 200, out)
            self.assertTrue(os.path.isfile(self.files("claude-new")[0]))
            models._JOB_THREAD.join(10)
        argv, timeout, env, cwd, th = calls[0]
        self.assertEqual(argv, [uv, "tool", "install", "litellm[proxy]==1.110.2"])
        self.assertEqual((timeout, cwd), (900, self.home))
        self.assertNotEqual(th, threading.main_thread())                           # never the request thread
        for k in ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "GITHUB_TOKEN", "FOO_API_KEY", "BOB_AUTH"):
            self.assertNotIn(k, env)
        self.assertEqual((env["UV_KEYRING_PROVIDER"], env["SSL_CERT_FILE"]), ("subprocess", "/c.pem"))   # L4
        self.assertEqual(models.litellm_status()["job"]["state"], "done")

    def test_install_needs_uv_and_a_confirm_and_runs_once(self):
        with self.assertRaises(models.ModelError):                                  # no uv on PATH
            models.start_litellm_install(confirm=True)
        self.uv()
        code, out = models.api_wrapper_action({"action": "install_litellm"})
        self.assertEqual((code, out["needs"]), (409, "confirm_litellm"))
        gate, n = threading.Event(), []

        def slow(argv, timeout, env=None, cwd=None):
            n.append(1)
            gate.wait(10)
            return 1, b"", b"resolution failed: no index"
        with mock.patch.object(models.update, "_run", slow):
            self.assertEqual(models.api_wrapper_action({"action": "install_litellm", "confirm_litellm": True})[0], 200)
            self.assertEqual(models.api_wrapper_action({"action": "install_litellm", "confirm_litellm": True})[0], 200)
            gate.set()
            models._JOB_THREAD.join(10)
        self.assertEqual(len(n), 1)
        job = models.litellm_status()["job"]
        self.assertEqual(job["state"], "failed")
        self.assertIn("resolution failed", job["detail"])

    def test_recreate_bob_created_wrapper_from_template_keeps_its_yaml(self):
        self.litellm()
        r = models.create_wrapper("claude-new")
        binp, yp, hp = self.files("claude-new")
        with open(yp, "a") as f:
            f.write("# my edit\n")
        os.unlink(binp)
        code, out = models.api_wrapper_action({"action": "recreate", "path": binp})      # Bob-made: no confirm needed
        self.assertEqual(code, 200, out)
        self.assertTrue(os.access(binp, os.X_OK))
        self.assertIn("# my edit", _body(yp))
        self.assertIn('CLAUDE_WRAPPER_PORT:-%d}' % r["port"], _body(binp))              # the same port

    def test_recreate_users_own_missing_wrapper_needs_a_token_and_a_recorded_path(self):
        self.litellm()
        gone = os.path.join(self.bin, "claude-mix")
        models.record_session("s1", gone, {"implementer": "or-high"}, "/repo")
        with self.assertRaises(models.ModelError) as cm:
            models.resume_argv_for("s1")
        self.assertEqual(cm.exception.recreate, gone)
        os.makedirs(os.path.join(self.cfg, "claude-mix"))
        with open(os.path.join(self.cfg, "claude-mix", "litellm.yaml"), "w") as f:         # the user's own config stays
            f.write(YAML_TEXT)
        code, out = models.api_wrapper_action({"action": "recreate", "path": gone})
        self.assertEqual((code, out["needs"]), (409, "confirm"))
        self.assertIn("saved in Bob", out["notice"])                # review A6
        self.assertFalse(os.path.lexists(gone))
        tok = out["token"]
        for bad in ({"confirm": True}, {"confirm": True, "token": "1.deadbeef"}, {"token": tok}):
            with self.subTest(bad=bad):
                self.assertEqual(models.api_wrapper_action(dict({"action": "recreate", "path": gone}, **bad))[0], 400)
        self.assertFalse(os.path.lexists(gone))
        code, out = models.api_wrapper_action({"action": "recreate", "path": gone, "confirm": True, "token": tok})
        self.assertEqual(code, 200, out)
        self.assertEqual(_body(os.path.join(self.cfg, "claude-mix", "litellm.yaml")), YAML_TEXT)
        models.discover(refresh=True, wait=True)
        argv = models.resume_argv_for("s1")
        self.assertEqual(argv[argv.index(gone):], [gone, "--resume", "s1", gateway.ALLOW_BYPASS])
        self.assertNotIn("--settings", argv)  # template 3 supplies gateway settings after creating its key
        self.assertIn(models.GATEWAY_SENTINEL, _body(gone))
        self.assertNotIn(SENTINEL, " ".join(argv))
        # a path nobody recorded, outside the bin dir, or already present is refused
        for p in (os.path.join(self.bin, "claude-other"), "/etc/claude-x", gone):
            with self.subTest(p=p):
                self.assertEqual(models.api_wrapper_action({"action": "recreate", "path": p, "confirm": True,
                                                            "token": tok})[0], 400)

    def test_hazard_flag_and_managed_name_for_a_discovered_proxy_in_pane_wrapper(self):
        self.wrapper("claude-mix", MIX_TEXT)
        e = [w for w in models.discover(refresh=True, wait=True) if w["name"] == "claude-mix"][0]
        self.assertTrue(e["proxy_in_pane"])                       # nohup in the pane group: A6 warns
        body = models.api_models()
        w = [x for x in body["wrappers"] if x["name"] == "claude-mix"][0]
        self.assertEqual(w["managed_name"], "claude-mix1")
        self.litellm()
        models.create_wrapper(w["managed_name"])                   # the one-click managed copy
        self.assertFalse([x for x in models.discover(refresh=True, wait=True) if x["name"] == "claude-mix1"][0]["proxy_in_pane"])

    def test_api_models_reports_uv_litellm_and_key_source_without_secrets(self):
        b = models.api_models()
        self.assertEqual((b["uv"], b["litellm"]["installed"], b["or_key_source"]), (False, False, True))
        self.uv()
        self.litellm()
        b = models.api_models()
        self.assertEqual((b["uv"], b["litellm"]["installed"]), (True, True))
        self.assertNotIn(SENTINEL, json.dumps(b))
        os.unlink(self.seed)                                        # no wrapper shows a key script: Create no longer needs one
        models.discover(refresh=True, wait=True)
        self.assertFalse(models.api_models()["or_key_source"])
        self.assertTrue(models.api_models()["create_ready"])
        with open(self.ccfg, "w") as f:                             # ...it needs a key SAVED in Bob
            json.dump({}, f)
        self.assertFalse(models.api_models()["create_ready"])
        with self.assertRaises(models.ModelError):
            models.create_wrapper("claude-new")
        self.assertFalse(os.path.lexists(self.files("claude-new")[0]))

    def test_recreate_token_is_one_shot(self):
        self.litellm()
        gone = os.path.join(self.bin, "claude-mix")
        models.record_session("s1", gone, {"implementer": "or-high"}, "/repo")
        code, out = models.api_wrapper_action({"action": "recreate", "path": gone})
        tok = out["token"]
        code, out = models.api_wrapper_action({"action": "recreate", "path": gone, "confirm": True, "token": tok})
        self.assertEqual(code, 200, out)
        os.unlink(gone)                                                          # gone again, same token within its TTL
        d = json.load(open(config.MIX_FILE))
        d.pop("created", None)                                                   # (as if Bob had no record of building it)
        json.dump(d, open(config.MIX_FILE, "w"))
        code, out = models.api_wrapper_action({"action": "recreate", "path": gone, "confirm": True, "token": tok})
        self.assertEqual(code, 400)
        self.assertIn("already used", out["error"])
        self.assertFalse(os.path.lexists(gone))

    def test_key_source_refuses_unsafe_lib(self):
        self.assertTrue(models.key_source_line().startswith(". "))               # 0644, owned by us: accepted
        os.chmod(self.lib, 0o666)
        self.assertEqual(models.key_source_line(), "")                           # group/world-writable: refused
        os.chmod(self.lib, 0o644)
        os.unlink(self.lib)
        self.assertEqual(models.key_source_line(), "")                           # missing: refused
        self.litellm()
        self.assertTrue(models.create_wrapper("claude-new")["ok"])               # create no longer sources lib.sh (template 2)

    def test_key_source_line_rejects_shell_metacharacters(self):
        for line in ('. "$(curl evil)/lib.sh"', '. "`x`/lib.sh"', '. "/a b/lib.sh"', ". /x/lib.sh"):
            with self.subTest(line=line):
                self.wrapper("claude-seed", SEED_TEXT.replace(SEED_TEXT.splitlines()[2].split("   #")[0], line))
                models.discover(refresh=True, wait=True)
                self.assertEqual(models.key_source_line(), "")


@unittest.skipUnless(all(shutil.which(c) for c in ("bash", "curl", "lsof", "openssl")), "needs bash curl lsof openssl")
class TestTemplateRuntime(_Create):
    """The created wrapper, run for real with a stub litellm and a stub claude (never the real ones)."""

    def setUp(self):
        super().setUp()
        self.litellm()
        for name, text in (("claude", STUB_CLAUDE),):
            p = os.path.join(self.tools, name)
            with open(p, "w") as f:
                f.write(text)
            os.chmod(p, 0o755)
        import socket
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.r = models.create_wrapper("claude-new")
        self.d = os.path.join(self.cfg, "claude-new")
        with open(os.path.join(self.d, "ca-bundle.pem"), "w") as f:           # so the wrapper never calls `security`
            f.write("x\n")
        self.procs = []
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        import signal
        for p in self.procs:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass
            p.wait()
        try:
            os.kill(int(_body(os.path.join(self.d, "litellm.pid")).strip()), signal.SIGKILL)
        except (OSError, ValueError):
            pass

    def run_wrapper(self, tag, delay="0"):
        env = dict(os.environ, CLAUDE_WRAPPER_PORT=str(self.port), STUB_DELAY=delay,
                   STUB_STARTED=os.path.join(self.tmp, "started"), STUB_CLAUDE_PID=os.path.join(self.tmp, "claude-" + tag))
        env.pop("OR_KEY_CMD", None)          # hermetic: never let Bob's real key source leak into the wrapper
        env.pop("OPENROUTER_API_KEY", None)
        p = subprocess.Popen([self.r["path"]], env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.procs.append(p)
        return p

    def wait_for(self, path, secs=40):
        end = time.time() + secs
        while time.time() < end:
            if os.path.exists(path) and os.path.getsize(path):
                return True
            time.sleep(0.2)
        return False

    def ps(self, pid):
        out = subprocess.run(["ps", "-o", "ppid=,pgid=", "-p", str(pid)], capture_output=True, text=True).stdout.split()
        return int(out[0]), int(out[1])

    def test_template_proxy_is_detached(self):
        # H1: the proxy is NOT a child of Claude (ppid != claude pid) and not in the pane's process group
        from bob import term_vt
        p = self.run_wrapper("a")
        self.assertTrue(self.wait_for(os.path.join(self.tmp, "claude-a")), p.stderr.read1() if p.poll() is not None else "")
        pid = int(_body(os.path.join(self.d, "litellm.pid")).strip())
        ppid, pgid = self.ps(pid)
        self.assertNotEqual(ppid, p.pid)
        self.assertNotEqual(pgid, p.pid)
        self.assertEqual(term_vt._claude_work_children(p.pid), [])            # not mistaken for Claude's tool work
        import signal
        os.killpg(p.pid, signal.SIGKILL)                                       # the pane is closed / reaped
        p.wait()
        time.sleep(0.5)
        os.kill(pid, 0)                                                        # ...and the shared proxy survives

    def test_first_run_keeps_caller_umask(self):
        # L-4: the first-run `umask 077` for master.key must not leak into the exec'd Claude session
        stub = os.path.join(self.tools, "claude")
        with open(stub, "w") as f:
            f.write('#!/bin/sh\numask >"$STUB_UMASK"\nexit 0\n')
        os.chmod(stub, 0o755)
        key = os.path.join(self.d, "master.key")
        if os.path.exists(key):
            os.unlink(key)
        out = os.path.join(self.tmp, "umask")
        old = os.umask(0o022)
        try:
            env = dict(os.environ, CLAUDE_WRAPPER_PORT=str(self.port), STUB_UMASK=out, STUB_DELAY="0",
                       STUB_STARTED=os.path.join(self.tmp, "started"), STUB_CLAUDE_PID=os.path.join(self.tmp, "claude-u"))
            env.pop("OR_KEY_CMD", None)      # hermetic: never let Bob's real key source leak into the wrapper
            env.pop("OPENROUTER_API_KEY", None)
            p = subprocess.Popen([self.r["path"]], env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.procs.append(p)
            self.assertTrue(self.wait_for(out), "the wrapper never reached claude")
        finally:
            os.umask(old)
        self.assertEqual(int(_body(out).strip(), 8), 0o022)
        self.assertEqual(stat.S_IMODE(os.stat(key).st_mode), 0o600)

    def test_template_v2_proxy_gets_bob_key(self):
        # the proxy's OPENROUTER_API_KEY is Bob's saved key even when the Keychain holds a dead one
        sec = os.path.join(self.tools, "security")
        with open(sec, "w") as f:
            f.write("#!/bin/sh\nprintf dead-keychain-key\n")
        os.chmod(sec, 0o755)
        self.assertNotIn(SENTINEL, _body(self.r["path"]))
        self.assertNotIn("OPENROUTER_API_KEY=\"dead", _body(self.r["path"]))
        self.run_wrapper("k")
        self.assertTrue(self.wait_for(os.path.join(self.tmp, "claude-k")))
        import hashlib
        self.assertEqual(_body(os.path.join(self.tmp, "started.key")), hashlib.sha256(SENTINEL.encode()).hexdigest())

    def test_restart_proxy_restarts_the_real_stub_with_bob_key(self):
        # SIGTERM the guarded pid, then run the wrapper with Bob's key env: a NEW proxy, started with the saved key
        stub = os.path.join(self.tools, "claude")
        with open(stub, "w") as f:
            f.write('#!/bin/sh\n[ "$1" = "--version" ] && exit 0\necho $$ >"$STUB_CLAUDE_PID"\nexec sleep 60\n')
        os.chmod(stub, 0o755)
        self.port = self.r["port"]
        os.environ.update(CLAUDE_WRAPPER_PORT=str(self.port), STUB_DELAY="0", STUB_STARTED=os.path.join(self.tmp, "started"),
                          STUB_CLAUDE_PID=os.path.join(self.tmp, "claude-r"))
        models.discover(refresh=True, wait=True)
        self.run_wrapper("r")
        self.assertTrue(self.wait_for(os.path.join(self.tmp, "claude-r")))
        pidf = os.path.join(self.d, "litellm.pid")
        old = int(_body(pidf).strip())
        keyf = os.path.join(self.tmp, "started.key")
        os.unlink(keyf)
        out = models.restart_proxy(self.r["path"])
        self.assertEqual(out["state"], "ok", out)
        new = int(_body(pidf).strip())
        self.assertNotEqual(new, old)
        with self.assertRaises(OSError):
            os.kill(old, 0)
        self.assertTrue(models._port_ready(self.port))
        import hashlib
        self.assertEqual(_body(keyf), hashlib.sha256(SENTINEL.encode()).hexdigest())
        self.assertNotIn(SENTINEL, json.dumps(out))

    def test_template_single_proxy_under_concurrent_start(self):
        # H3a: two panes starting at once start exactly one proxy
        a, b = self.run_wrapper("a", delay="2"), self.run_wrapper("b", delay="2")
        self.assertTrue(self.wait_for(os.path.join(self.tmp, "claude-a")) and self.wait_for(os.path.join(self.tmp, "claude-b")),
                        "a launcher did not reach claude")
        self.assertEqual(_body(os.path.join(self.tmp, "started")).count("started"), 1)
        self.assertFalse(os.path.exists(os.path.join(self.d, "start.lock")))   # released before exec


# ---- P3: auto-apply (newest_for / heal / apply / revert-on-failure / one-Sync E4) -------------------------------
class TestNewestFor(_Base):
    def test_newest_for_or_alias_target_never_the_tilde_id(self):
        rows = [{"id": "~anthropic/claude-opus-latest", "alias_of": "anthropic/claude-opus-5.6"},
                {"id": "anthropic/claude-opus-5.6"}]
        with mock.patch.object(models.accounts, "openrouter_models", return_value={"models": rows}):
            self.assertEqual(models.newest_for({"kind": "or-lib"}, "opus", "anthropic/claude-opus-5.5"),
                             "anthropic/claude-opus-5.6")
        # alias_of still at the current version -> no upgrade
        rows2 = [{"id": "~anthropic/claude-opus-latest", "alias_of": "anthropic/claude-opus-5.5"},
                 {"id": "anthropic/claude-opus-5.5"}]
        with mock.patch.object(models.accounts, "openrouter_models", return_value={"models": rows2}):
            self.assertIsNone(models.newest_for({"kind": "or-lib"}, "opus", "anthropic/claude-opus-5.5"))
        # the alias names a target the key does not list -> no upgrade
        rows3 = [{"id": "~anthropic/claude-opus-latest", "alias_of": "anthropic/claude-opus-5.6"}]
        with mock.patch.object(models.accounts, "openrouter_models", return_value={"models": rows3}):
            self.assertIsNone(models.newest_for({"kind": "or-lib"}, "opus", "anthropic/claude-opus-5.5"))

    def test_newest_for_claude_strictly_newer_same_family_only(self):
        with mock.patch.object(models, "cli_catalog", return_value={"latest": {"opus": "claude-opus-5-6"}}):
            self.assertEqual(models.newest_for({"kind": "plain"}, "main", "claude-opus-5-5"), "claude-opus-5-6")
            self.assertIsNone(models.newest_for({"kind": "plain"}, "main", "claude-opus-5-6"))    # not strictly newer
        # same tier key, different family (one that sorts above "opus", so "v > cur" alone would be true): never cross-family
        with mock.patch.object(models, "cli_catalog", return_value={"latest": {"opus": "claude-sonnet-5-6"}}):
            self.assertIsNone(models.newest_for({"kind": "plain"}, "main", "claude-opus-5-5"))
        # a non-Anthropic vendor id is never version-upgraded, whatever the source
        with mock.patch.object(models, "cli_catalog", return_value={"latest": {"sonnet": "claude-sonnet-5-6"}}):
            self.assertIsNone(models.newest_for({"kind": "plain"}, "implementer", "amazon/ergo-1.0"))


class TestAutoApply(_Base):
    def setUp(self):
        super().setUp()
        self.addCleanup(lambda: setattr(config, "MODEL_AUTO_APPLY", True))
        config.MODEL_AUTO_APPLY = True
        self.addCleanup(lambda: setattr(models, "_CATALOG_MEMO", [None, None]))
        models._CATALOG_MEMO = [None, None]
        self.cfgfile = os.path.join(self.tmp, "config.json")
        with open(self.cfgfile, "w") as f:
            json.dump({}, f)
        p = mock.patch.object(config, "CONFIG_FILE", self.cfgfile)
        p.start(); self.addCleanup(p.stop)

    def _mix_entry(self):
        return {"path": "/x/claude-mix", "name": "claude-mix", "kind": "mix", "pickable": ["implementer"],
                "role_defaults": {}, "aliases": [], "catch_all": {"route": "openrouter"},
                "config_dir": "/x/cfg", "port": 4010}

    def test_apply_upgrades_heals_a_wrong_tier_pick_records_and_bumps_once(self):
        # a session record must survive untouched (E1: never changes a session record)
        def seed(d):
            d["sessions"] = {"s1": {"wrapper": "/x/claude-mix", "roles": {"implementer": "or-high"}}}
            return True
        store._update_json(config.MIX_FILE, seed)
        entry = self._mix_entry()
        bumps = []
        pats = (mock.patch.object(models, "_cached", return_value=[entry]),
                mock.patch.object(models, "wrapper_entry", return_value=None),
                mock.patch.object(models, "default_wrapper", return_value="/x/claude-mix"),
                mock.patch.object(models, "plain_entry", return_value={"path": models.PLAIN, "kind": "plain",
                                                                       "pickable": [], "role_defaults": {},
                                                                       "aliases": [], "catch_all": None, "config_dir": None}),
                mock.patch.object(models, "model_health", return_value={}),
                mock.patch.object(models, "role_defaults", return_value={"implementer": "amazon/ergo-1.0"}),
                mock.patch.object(models, "fallback_for", return_value="vendor/sonnet-model"),
                mock.patch.object(models, "tier_of",
                                  side_effect=lambda mid, or_tiers=None: {"amazon/ergo-1.0": "haiku",
                                                                          "vendor/sonnet-model": "sonnet"}.get(mid)),
                mock.patch.object(models, "_explicit_name", return_value=True),
                mock.patch.object(models, "proxy_status", return_value={"running": True, "aliases_pending": False}),
                mock.patch.object(models, "_models_bump", side_effect=lambda r: bumps.append(r)))
        for pt in pats:
            pt.start(); self.addCleanup(pt.stop)
        models.apply_upgrades()
        self.assertEqual(bumps, ["apply"])
        self.assertEqual(config.MIX_ROLES, "implementer=vendor/sonnet-model\n")
        st = models.upgrade_state()
        self.assertEqual(st["seq"], 1)
        self.assertEqual([(i["kind"], i["role"], i["from"], i["to"], i["state"]) for i in st["items"]],
                         [("heal", "implementer", "amazon/ergo-1.0", "vendor/sonnet-model", "applied")])
        self.assertEqual(models._auto_roles()[entry["path"]]["implementer"], "vendor/sonnet-model")
        d = store._load_json(config.MIX_FILE, {})
        self.assertEqual(d["sessions"]["s1"]["roles"], {"implementer": "or-high"})      # the pin is untouched

    def test_apply_upgrades_skips_a_pinned_pair(self):
        def seed(d):
            d["upgrades"] = {"seq": 1, "seen": 0, "items": [{"id": "1-0", "kind": "heal", "scope": "/x/claude-mix",
                "role": "implementer", "source": "openrouter", "from": "amazon/ergo-1.0", "to": "vendor/sonnet-model",
                "reason": "", "at": 1, "state": "reverted"}]}
            return True
        store._update_json(config.MIX_FILE, seed)
        entry = self._mix_entry()
        bump = mock.patch.object(models, "_models_bump")
        bump_mock = bump.start(); self.addCleanup(bump.stop)
        for pt in (mock.patch.object(models, "_cached", return_value=[entry]),
                   mock.patch.object(models, "wrapper_entry", return_value=None),
                   mock.patch.object(models, "default_wrapper", return_value="/x/claude-mix"),
                   mock.patch.object(models, "plain_entry", return_value={"path": models.PLAIN, "kind": "plain",
                                                                          "pickable": [], "role_defaults": {},
                                                                          "aliases": [], "catch_all": None, "config_dir": None}),
                   mock.patch.object(models, "model_health", return_value={}),
                   mock.patch.object(models, "role_defaults", return_value={"implementer": "amazon/ergo-1.0"}),
                   mock.patch.object(models, "fallback_for", return_value="vendor/other"),
                   mock.patch.object(models, "tier_of",
                                     side_effect=lambda mid, or_tiers=None: {"amazon/ergo-1.0": "haiku",
                                                                             "vendor/other": "sonnet"}.get(mid)),
                   mock.patch.object(models, "_explicit_name", return_value=True),
                   mock.patch.object(models, "proxy_status", return_value={"running": True, "aliases_pending": False})):
            pt.start(); self.addCleanup(pt.stop)
            models.apply_upgrades()
        bump_mock.assert_not_called()                                # a reverted pair is never re-applied
        self.assertEqual(models.upgrade_state()["seq"], 1)           # and nothing new was recorded

    def test_apply_upgrades_never_heals_via_plain(self):
        # a global MIX_ROLES role is healed only on the wrapper that serves the id, never the plain pseudo-wrapper
        # (which would substitute a Claude id for an OpenRouter id). The REAL plain_entry has all five roles pickable.
        entry = self._mix_entry()

        def fb(entry, role, bad_id, cmap, health=None):
            return "claude-sonnet-5-6" if entry.get("kind") == "plain" else "vendor/sonnet-model"
        bumps = []
        pats = (mock.patch.object(models, "_cached", return_value=[entry]),
                mock.patch.object(models, "wrapper_entry", return_value=None),
                mock.patch.object(models, "default_wrapper", return_value="/x/claude-mix"),
                mock.patch.object(models, "model_health", return_value={}),
                mock.patch.object(models, "role_defaults", return_value={"implementer": "amazon/ergo-1.0"}),
                mock.patch.object(models, "fallback_for", side_effect=fb),
                mock.patch.object(models, "tier_of",
                                  side_effect=lambda mid, or_tiers=None: {"amazon/ergo-1.0": "haiku",
                                                                          "vendor/sonnet-model": "sonnet",
                                                                          "claude-sonnet-5-6": "sonnet"}.get(mid)),
                mock.patch.object(models, "_explicit_name", return_value=True),
                mock.patch.object(models, "proxy_status", return_value={"running": True, "aliases_pending": False}),
                mock.patch.object(models, "_models_bump", side_effect=lambda r: bumps.append(r)))
        for pt in pats:
            pt.start(); self.addCleanup(pt.stop)
        models.apply_upgrades()
        st = models.upgrade_state()
        self.assertFalse([i for i in st["items"] if i.get("scope") == models.PLAIN])   # never a plain heal
        self.assertEqual(config.MIX_ROLES, "implementer=vendor/sonnet-model\n")        # the OpenRouter id, not claude-sonnet-5-6

    def test_apply_upgrades_still_upgrades_plain_claude_roles(self):
        # plain claude (MIX_WRAPPER=claude) must still upgrade a saved Claude id within its own source; the C-MED
        # fix dropped plain entirely, which also dropped plain's legitimate claude->claude upgrades.
        def seed(d):
            d["upgrades"] = {"seq": 0, "seen": 0, "items": []}
            return True
        store._update_json(config.MIX_FILE, seed)
        bumps = []
        pats = (mock.patch.object(models, "_cached", return_value=[]),
                mock.patch.object(models, "wrapper_entry", return_value=None),
                mock.patch.object(models, "default_wrapper", return_value=models.PLAIN),
                mock.patch.object(models, "model_health", return_value={}),
                mock.patch.object(models, "role_defaults", return_value={"main": "claude-opus-5-5"}),
                mock.patch.object(models, "newest_for", return_value="claude-opus-5-6"),
                mock.patch.object(models, "_models_bump", side_effect=lambda r: bumps.append(r)))
        for pt in pats:
            pt.start(); self.addCleanup(pt.stop)
        models.apply_upgrades()
        self.assertEqual(bumps, ["apply"])
        self.assertEqual(config.MIX_ROLES, "main=claude-opus-5-6\n")

    def test_apply_upgrades_plain_upgrades_anthropic_spelling(self):
        # plain claude must recognise the OpenRouter `anthropic/claude-*` spelling as a Claude id and upgrade it
        # within its own source (the plain guard used to match only the `claude-*` spelling).
        def seed(d):
            d["upgrades"] = {"seq": 0, "seen": 0, "items": []}
            return True
        store._update_json(config.MIX_FILE, seed)
        bumps = []
        pats = (mock.patch.object(models, "_cached", return_value=[]),
                mock.patch.object(models, "wrapper_entry", return_value=None),
                mock.patch.object(models, "default_wrapper", return_value=models.PLAIN),
                mock.patch.object(models, "model_health", return_value={}),
                mock.patch.object(models, "role_defaults", return_value={"main": "anthropic/claude-opus-5.5"}),
                mock.patch.object(models, "newest_for", return_value="anthropic/claude-opus-5.6"),
                mock.patch.object(models, "_models_bump", side_effect=lambda r: bumps.append(r)))
        for pt in pats:
            pt.start(); self.addCleanup(pt.stop)
        models.apply_upgrades()
        self.assertEqual(bumps, ["apply"])
        self.assertEqual(config.MIX_ROLES, "main=anthropic/claude-opus-5.6\n")

    def test_apply_upgrades_plain_never_rewrites_non_claude_id(self):
        # plain claude must never touch a non-claude id: an OpenRouter id is healed on its own wrapper, never
        # substituted for a Claude id through the plain pseudo-wrapper (the C-MED cross-source heal).
        def seed(d):
            d["upgrades"] = {"seq": 0, "seen": 0, "items": []}
            return True
        store._update_json(config.MIX_FILE, seed)
        bumps = []
        pats = (mock.patch.object(models, "_cached", return_value=[]),
                mock.patch.object(models, "wrapper_entry", return_value=None),
                mock.patch.object(models, "default_wrapper", return_value=models.PLAIN),
                mock.patch.object(models, "model_health", return_value={}),
                mock.patch.object(models, "role_defaults", return_value={"implementer": "amazon/ergo-1.0"}),
                mock.patch.object(models, "fallback_for", return_value="claude-sonnet-5-6"),
                mock.patch.object(models, "tier_of",
                                  side_effect=lambda mid, or_tiers=None: {"amazon/ergo-1.0": "haiku",
                                                                          "claude-sonnet-5-6": "sonnet"}.get(mid)),
                mock.patch.object(models, "_models_bump", side_effect=lambda r: bumps.append(r)))
        for pt in pats:
            pt.start(); self.addCleanup(pt.stop)
        models.apply_upgrades()
        self.assertEqual(bumps, [])                 # nothing applied
        self.assertEqual(config.MIX_ROLES, "")      # MIX_ROLES untouched (never rewritten to a Claude id)

    def test_apply_upgrades_non_configured_wrapper_never_rewrites_mix_roles(self):
        # MIX_ROLES is healed/upgraded only against the configured MIX_WRAPPER entry; a second, non-configured
        # Claude-only mix wrapper must never rewrite MIX_ROLES (its catch-all would misclassify an OpenRouter id
        # as claude and substitute a Claude id).
        def seed(d):
            d["upgrades"] = {"seq": 0, "seen": 0, "items": []}
            return True
        store._update_json(config.MIX_FILE, seed)
        configured = self._mix_entry()   # /x/claude-mix, catch_all openrouter
        other = {"path": "/x/claude-only", "name": "claude-only", "kind": "mix", "pickable": ["implementer"],
                 "role_defaults": {}, "aliases": [], "catch_all": {"route": "claude"},
                 "config_dir": "/x/cfg2", "port": 4011}

        def fb(entry, role, bad_id, cmap, health=None):
            return "claude-sonnet-5-6" if entry.get("path") == "/x/claude-only" else "vendor/sonnet-model"
        bumps = []
        pats = (mock.patch.object(models, "_cached", return_value=[configured, other]),
                mock.patch.object(models, "wrapper_entry", return_value=None),
                mock.patch.object(models, "default_wrapper", return_value="/x/claude-mix"),
                mock.patch.object(models, "model_health", return_value={}),
                mock.patch.object(models, "role_defaults", return_value={"implementer": "amazon/ergo-1.0"}),
                mock.patch.object(models, "fallback_for", side_effect=fb),
                mock.patch.object(models, "tier_of",
                                  side_effect=lambda mid, or_tiers=None: {"amazon/ergo-1.0": "haiku",
                                                                          "vendor/sonnet-model": "sonnet",
                                                                          "claude-sonnet-5-6": "sonnet"}.get(mid)),
                mock.patch.object(models, "_explicit_name", return_value=True),
                mock.patch.object(models, "proxy_status", return_value={"running": True, "aliases_pending": False}),
                mock.patch.object(models, "_models_bump", side_effect=lambda r: bumps.append(r)))
        for pt in pats:
            pt.start(); self.addCleanup(pt.stop)
        models.apply_upgrades()
        self.assertEqual(config.MIX_ROLES, "implementer=vendor/sonnet-model\n")
        st = models.upgrade_state()
        self.assertFalse([i for i in st["items"] if i.get("scope") == "/x/claude-only"])

    def test_first_bad_error_reverts_marks_failed_and_pins(self):
        def seed(d):
            d["upgrades"] = {"seq": 1, "seen": 0, "items": [{"id": "1-0", "kind": "upgrade", "scope": "/x/claude-mix",
                "role": "main", "source": "claude", "from": "claude-opus-5-5", "to": "claude-opus-5-6",
                "reason": "newer", "at": 1, "state": "applied"}]}
            d["auto_roles"] = {"/x/claude-mix": {"main": "claude-opus-5-6"}}
            return True
        store._update_json(config.MIX_FILE, seed)
        rollup = ({"claude-opus-5-6": [{"model": "claude-opus-5-6", "cls": "not_found", "t": int(time.time())}]},
                  time.time())
        with mock.patch.object(models, "role_defaults", return_value={"main": "claude-opus-5-6"}), \
             mock.patch.object(models, "_apierr_rollup", return_value=rollup):
            models._revert_on_failure()
        self.assertEqual(models.upgrade_state()["items"][0]["state"], "failed")
        self.assertIn(("main", "claude-opus-5-5"), models._up_pinned_pairs())
        self.assertEqual(config.MIX_ROLES, "main=claude-opus-5-5\n")    # restored to `from`
        self.assertNotIn("main", models._auto_roles().get("/x/claude-mix", {}))

    def test_upgrade_action_dismiss_sets_seen(self):
        def seed(d):
            d["upgrades"] = {"seq": 3, "seen": 1, "items": [{"id": "1-0", "kind": "upgrade", "scope": "/x",
                "role": "main", "source": "claude", "from": "claude-opus-5-5", "to": "claude-opus-5-6",
                "reason": "newer", "at": 1, "state": "applied"}]}
            return True
        store._update_json(config.MIX_FILE, seed)
        code, body = models.api_upgrade_action({"action": "dismiss"})
        self.assertEqual((code, body["ok"]), (200, True))
        self.assertEqual(models.upgrade_state()["seen"], 3)
        code, body = models.api_upgrade_action({"action": "nope"})
        self.assertEqual(code, 400)


class TestClaudeAliasSync(_Sync):
    """P3 E4: the one Sync also writes the key-less Claude-subscription entries inside the same fence."""
    def _catalog(self):
        catdir = os.path.join(self.tmp, "catdir"); os.makedirs(catdir)
        ccat = {"version": 1, "fetchedAt": 1798628204110, "staleAt": 1798631804110,
                "catalog": {"config": {"id": "cat",
                                       "models": [{"id": "claude-opus-5-6", "section": "main"},
                                                  {"id": "claude-opus-5-5", "section": "overflow"}],
                                       "provider_alias_targets": {"opus": {"default": "claude-opus-5-6",
                                                                           "per_provider": {"gateway": "claude-opus-5-5"}}},
                                       "model_successors": {}}}}
        with open(os.path.join(catdir, "aa-bb-cc.json"), "w") as f:
            json.dump(ccat, f)
        return catdir

    def _hooks(self):
        hp = os.path.join(self.cfg, "claude-mix", "hooks.py")
        with open(hp, "w") as f:
            f.write("def _is_or_base(api_base):\n    return True\n")
        return hp

    def test_sync_writes_claude_entries_keyless_and_skips_without_hooks(self):
        with mock.patch.object(config, "MODEL_CATALOG_DIR", self._catalog()):
            models._CATALOG_MEMO[:] = [None, None]
            self._hooks()
            r = models.sync_aliases(self.mix)
        self.assertTrue(r["written"])
        self.assertIn("claude-opus-5-6", r["aliases"])
        block = _body(self.ypath).split(models.FENCE_BEGIN)[1].split(models.FENCE_END)[0]
        self.assertIn('model_name: "claude-opus-5-6"', block)
        self.assertIn('model: "anthropic/claude-opus-5-6"', block)
        # no key / api_base on the Claude entries (E4: they forward Claude Code's OAuth token)
        for line in block.splitlines():
            if "claude-opus-5-6" in line or "anthropic/claude-opus-5-6" in line:
                self.assertNotIn("api_key", line)
                self.assertNotIn("api_base", line)
        self.assertNotIn("claude-opus-5-5", r["aliases"])              # already a model_name outside the fence

    def test_sync_skips_claude_entries_without_a_keyless_claude_route(self):
        # no hooks.py -> hooks_or_only is False, so no Claude entries are added (the canonical sync shape)
        with mock.patch.object(config, "MODEL_CATALOG_DIR", self._catalog()):
            models._CATALOG_MEMO[:] = [None, None]
            r = models.sync_aliases(self.mix)
        self.assertNotIn("claude-opus-5-6", r["aliases"])


if __name__ == "__main__":
    unittest.main()
