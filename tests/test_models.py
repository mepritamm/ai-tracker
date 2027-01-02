"""Model picker (bob/models.py): the env prefix, catalog, launch record, wrapper scan, resume seam and launch.
Everything runs against temp dirs repointed through the late-bound config.NAME paths; wrappers are stub scripts.
No real claude / wrapper / LiteLLM is ever started, and no key value appears anywhere."""
import inspect, json, os, shlex, shutil, subprocess, sys, tempfile, time, unittest
from unittest import mock

from bob import config, models, server, store


def record_argv(sid):
    """The resume argv built from `sid`'s launch record alone (no transcript route), through the one resume builder."""
    rec = models.mix_record(sid)
    if rec is None:
        return None
    info = {"path": rec["wrapper"], "source": "route"}
    if rec["wrapper"] != models.PLAIN and not os.path.exists(rec["wrapper"]):
        info = models.wrapper_for(sid)                  # the missing-wrapper refusal and its recreate hint
    return models._resume_from_info(sid, info, rec)


class _Base(unittest.TestCase):
    _KEYS = ("MIX_FILE", "WRAPPER_BIN_DIR", "WRAPPER_CONFIG_ROOT", "MIX_WRAPPER", "MIX_MODELS", "MIX_ROLES",
             "OPENROUTER_SLOTS_FILE", "OPENROUTER_LAUNCHER", "PROJECTS", "BYPASS_PERMISSIONS",
             "GATEWAY_SETTINGS_DIR", "AUTO_MODE_TRUST_FILE", "MODEL_CATALOG_DIR")

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="models-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        saved = {k: getattr(config, k) for k in self._KEYS}
        self.addCleanup(lambda: [setattr(config, k, v) for k, v in saved.items()])
        self.bin = os.path.join(self.tmp, "bin")
        self.cfg = os.path.join(self.tmp, "cfg")
        os.makedirs(self.bin)
        os.makedirs(self.cfg)
        config.MIX_FILE = os.path.join(self.tmp, "mix.json")
        config.WRAPPER_BIN_DIR, config.WRAPPER_CONFIG_ROOT = self.bin, self.cfg
        config.MIX_WRAPPER = config.MIX_MODELS = config.MIX_ROLES = ""
        config.OPENROUTER_SLOTS_FILE = config.OPENROUTER_LAUNCHER = ""
        config.PROJECTS = os.path.join(self.tmp, "projects")
        config.GATEWAY_SETTINGS_DIR = os.path.join(self.tmp, "gateway-settings")
        config.AUTO_MODE_TRUST_FILE = os.path.join(self.tmp, "auto-mode-trust.json")
        config.MODEL_CATALOG_DIR = self.tmp          # empty: cli_catalog() is a real miss unless a test writes a fixture
        # Legacy fixtures keep the fail-open picker with OpenRouter on; the D2‴ tests (key-only offers, no-key hide)
        # set both explicitly. test_key_listing_required_by_default pins the production default.
        for p in (mock.patch.object(models, "_or_enabled", return_value=True),
                  mock.patch.object(models, "KEY_LISTING_REQUIRED", False)):
            p.start()
            self.addCleanup(p.stop)


class TestNoBackgroundRewrite(_Base):
    def test_import_starts_no_model_sources_thread(self):
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        code = (
            "import os, sys, threading\n"
            "sys.path.insert(0, sys.argv[1]); tmp = sys.argv[2]\n"
            "from bob import config\n"
            "for name in ('MIX_FILE', 'CONFIG_FILE', 'INDEX_DB', 'PROJECTS', 'MODEL_CATALOG_DIR',\n"
            "             'WRAPPER_BIN_DIR', 'WRAPPER_CONFIG_ROOT', 'GATEWAY_SETTINGS_DIR'):\n"
            "    setattr(config, name, os.path.join(tmp, name.lower()))\n"
            "from bob import models\n"
            "print('IMPORTED', [t.name for t in threading.enumerate() if t.name == 'model-sources'],\n"
            "      models._SOURCES_WAKE.is_set())\n"
            "models.start_background()\n"
            "print('STARTED', [t.name for t in threading.enumerate() if t.name == 'model-sources'])\n")
        env = {"HOME": self.tmp, "PATH": "/usr/bin:/bin"}
        r = subprocess.run([sys.executable, "-I", "-c", code, repo, self.tmp], env=env, cwd=self.tmp,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("IMPORTED [] False", r.stdout)
        self.assertIn("STARTED ['model-sources']", r.stdout)

    def test_server_starts_model_sources_after_the_bind(self):
        src = inspect.getsource(server.run)
        self.assertIn(".start_background()", src)
        self.assertLess(src.index("srv = bind("), src.index(".start_background()"))

    def test_legacy_changes_listed_then_dismissed(self):
        at = time.mktime((2026, 12, 30, 12, 0, 0, 0, 0, -1))

        def seed(d):
            d["sessions"] = {"s1": {"wrapper": "/x", "roles": {}}}
            d["auto_roles"] = {"/x": {"main": "claude-opus-5-6"}}
            d["upgrades"] = {"seq": 2, "seen": 0, "items": [
                {"id": "1-0", "kind": "upgrade", "scope": "/x", "role": "main", "source": "claude",
                 "from": "claude-opus-5-5", "to": "claude-opus-5-6", "at": at, "state": "applied"},
                {"id": "1-1", "kind": "heal", "scope": "/x", "role": "cheap", "source": "openrouter",
                 "from": "v/a", "to": "v/b", "at": at, "state": "reverted"}]}
            return True
        store._update_json(config.MIX_FILE, seed)
        with open(config.MIX_FILE, "rb") as f:
            before = f.read()
        rows = models.legacy_changes()
        label = models.role_label
        show = lambda mid, src: models.display_label(mid, src)
        self.assertEqual([r["text"] for r in rows], [
            "%s: %s \u2192 %s, 30 Dec" % (label("main"), show("claude-opus-5-5", "claude"),
                                          show("claude-opus-5-6", "claude")),
            "%s: %s \u2192 %s, 30 Dec (later undone)" % (label("cheap"), show("v/a", "openrouter"),
                                                         show("v/b", "openrouter"))])
        self.assertEqual(models.api_upgrade_action({"action": "revert", "id": "1-0"})[0], 400)
        with open(config.MIX_FILE, "rb") as f:
            self.assertEqual(f.read(), before)                  # listing (and a refused revert) write nothing
        self.assertEqual(models.api_upgrade_action({"action": "dismiss"}), (200, {"ok": True}))
        d = store._load_json(config.MIX_FILE, {})
        self.assertEqual(sorted(d), ["sessions"])
        self.assertEqual(models.legacy_changes(), [])
        self.assertEqual(config.MIX_ROLES, "")


class TestCore(_Base):
    def test_gateway_settings_paths_are_isolated(self):
        self.assertEqual(config.GATEWAY_SETTINGS_DIR, os.path.join(self.tmp, "gateway-settings"))
        self.assertEqual(config.AUTO_MODE_TRUST_FILE, os.path.join(self.tmp, "auto-mode-trust.json"))

    def test_env_prefix_fixed_table_order(self):
        # picked roles come out in ROLES order whatever order the dict was built in; vars come from the fixed table
        got = models.env_prefix({"reviewer": "or-mid", "main": "claude-opus-5-5", "implementer": "or-high"})
        sets = [a for a in got if "=" in a]
        self.assertEqual(sets, ["ANTHROPIC_MODEL=claude-opus-5-5", "ANTHROPIC_DEFAULT_SONNET_MODEL=or-high",
                                "ANTHROPIC_DEFAULT_FABLE_MODEL=or-mid"])
        self.assertEqual(got[0], "/usr/bin/env")
        for a in got[1:]:                       # nothing but `-u`, a fixed var name, or VAR=id
            self.assertTrue(a == "-u" or a.split("=")[0] in {v for _r, _l, v in models.ROLES} | {models.AUTO_MODE_ENV}, a)
        # the or-lib table writes the plugin's own knobs, never ANTHROPIC_DEFAULT_{OPUS,SONNET,HAIKU}
        orl = models.env_prefix({"main": "a/b", "opus": "c/d", "implementer": "e/f", "cheap": "g/h"}, kind="or-lib")
        self.assertEqual([a for a in orl if "=" in a],
                         ["OR_START_MODEL=a/b", "OR_MODEL_HIGH=c/d", "OR_MODEL_MID=e/f", "OR_MODEL_SUBAGENT=e/f",
                          "OR_MODEL_LOW=g/h"])
        self.assertNotIn("ANTHROPIC_DEFAULT_SONNET_MODEL", orl)

    def test_env_prefix_unsets_unpicked_role_vars(self):
        # M1: a blank role must mean "the wrapper's default", not whatever Bob's own env carries
        got = models.env_prefix({"implementer": "or-high"})
        self.assertEqual(got, [models.ENV_BIN, "-u", "ANTHROPIC_MODEL", "-u", "ANTHROPIC_DEFAULT_OPUS_MODEL",
                               "-u", "ANTHROPIC_DEFAULT_FABLE_MODEL", "-u", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
                               "-u", models.AUTO_MODE_ENV, "ANTHROPIC_DEFAULT_SONNET_MODEL=or-high"])
        self.assertNotIn("ANTHROPIC_BASE_URL", got)          # a wrapper keeps its own routing
        plain = models.env_prefix({"main": "claude-opus-5-5"}, kind="plain", plain=True)
        for v in models.PLAIN_UNSET:                         # PLAIN = Anthropic direct, whatever Bob inherited
            self.assertIn(v, plain)
            self.assertEqual(plain[plain.index(v) - 1], "-u")

    def test_id_re_rejects_injection(self):
        for bad in ('a"b', "x\ny", "a b", "{}", "../x", "a/b/c", "a/b/c/d", "", "-x", "a;b", "$(x)", "A", "a" * 70):
            with self.subTest(bad=bad):
                self.assertIsNone(models.ID_RE.match(bad))
        for ok in ("claude-opus-5-5", "or-high", "moonshotai/kimi-k3", "z-ai/glm-5.3-flash", "vendor/m:free"):
            with self.subTest(ok=ok):
                self.assertTrue(models.ID_RE.match(ok))

    def test_catalog_union_and_provider(self):
        slots = os.path.join(self.tmp, "slots")
        with open(slots, "w") as f:
            f.write("OR_MODEL_HIGH=slot/high\nOR_MODEL_MID=slot/mid\n")
        config.OPENROUTER_SLOTS_FILE = slots
        config.MIX_MODELS = "user/model\nbad id\nclaude-sonnet-5-5\n"
        wr = [{"name": "claude-mix", "aliases": [{"name": "or-high", "upstream": "moonshotai/kimi-k3"},
                                                 {"name": "claude-opus-5-5", "upstream": "claude-opus-5-5"}]}]
        cat = {c["id"]: c for c in models.catalog(wr)}
        for want in ("claude-opus-5-5", "slot/high", "slot/mid", "moonshotai/kimi-k3", "user/model"):
            self.assertIn(want, cat)
        self.assertNotIn("bad id", cat)
        self.assertNotIn("or-high", cat)                      # a wrapper-local alias is not a catalog id
        self.assertEqual(cat["claude-opus-5-5"]["provider"], "anthropic")
        self.assertEqual(cat["moonshotai/kimi-k3"]["provider"], "openrouter")
        self.assertEqual(cat["slot/high"]["sources"], ["slots"])
        self.assertEqual(cat["moonshotai/kimi-k3"]["sources"], ["wrapper:claude-mix"])
        self.assertEqual(cat["claude-sonnet-5-5"]["sources"], ["claude", "user"])    # one row, both sources

    def test_mix_roles_validator_and_defaults(self):
        ok, _v = config.VALIDATORS["MIX_ROLES"]("implementer=or-high\nreviewer=\n\n")
        self.assertTrue(ok)
        for bad in ("boss=or-high", "implementer=a b", "implementer", "implementer=a/b/c", 5):
            with self.subTest(bad=bad):
                self.assertFalse(config.VALIDATORS["MIX_ROLES"](bad)[0])
        for k in ("MIX_WRAPPER", "MIX_MODELS", "MIX_ROLES"):
            self.assertIn(k, config.EDITABLE)
        config.MIX_ROLES = "implementer=or-high\nreviewer=\nboss=x\ncheap=a b\nmain=claude-opus-5-5"
        self.assertEqual(models.role_defaults(), {"implementer": "or-high", "reviewer": "", "main": "claude-opus-5-5"})

    def test_launch_record_roundtrip_keeps_everything_and_first_write_wins(self):
        models.record_session("s1", "/w/claude-mix", {"implementer": "or-high", "boss": "x", "cheap": ""}, "/repo")
        models.record_session("s1", "/other", {"main": "claude-opus-5-5"}, "/elsewhere")      # same id: unchanged
        models.record_session("s2", "/w/claude-mix", {"implementer": "or-high"}, "/repo", parent="s1")
        for i in range(60):                                # no count-pruning: an old session must not lose its mix
            models.record_session("bulk%d" % i, "/w/x", {}, "")
        self.assertEqual(models.session_mix("s1"), {"wrapper": "/w/claude-mix", "name": "claude-mix",
                                                    "roles": {"implementer": "or-high"},
                                                    "labels": {"implementer": "Sonnet-tier"}})
        self.assertEqual(models.mix_record("s2")["parent"], "s1")
        self.assertIsNone(models.session_mix("nope"))
        with open(config.MIX_FILE) as fh:
            self.assertEqual(len(json.load(fh)["sessions"]), 62)


# ---- stub wrappers (shapes copied from the two real ones; no secret, no real path) ----------------------------
MIX_TEXT = """#!/usr/bin/env bash
# claude-mix: one Claude Code session, subscription Claude models + org OpenRouter models via a local LiteLLM proxy.
set -euo pipefail
D="$HOME/.config/claude-mix"; PID="$D/litellm.pid"; LOG="$D/litellm.log"; PORT="${CLAUDE_MIX_PORT:-4010}"
nohup env LITELLM_LOG=INFO "$HOME/.local/bin/litellm" --config "$D/litellm.yaml" --host 127.0.0.1 --port $PORT >"$LOG" 2>&1 &
exec env -u ANTHROPIC_API_KEY -u ANTHROPIC_AUTH_TOKEN \\
  ANTHROPIC_BASE_URL="http://127.0.0.1:$PORT" \\
  ANTHROPIC_MODEL="${ANTHROPIC_MODEL:-claude-opus-5-5}" \\
  ANTHROPIC_DEFAULT_SONNET_MODEL="${ANTHROPIC_DEFAULT_SONNET_MODEL:-or-high}" \\
  ANTHROPIC_DEFAULT_FABLE_MODEL="${ANTHROPIC_DEFAULT_FABLE_MODEL:-or-mid}" \\
  ANTHROPIC_DEFAULT_HAIKU_MODEL="${ANTHROPIC_DEFAULT_HAIKU_MODEL:-or-low}" \\
  claude "$@"
"""
OR_TEXT = """#!/usr/bin/env bash
# claude-or: run Claude Code against the OpenRouter US endpoint for this process only.
set -euo pipefail
LIB="${OPENROUTER_POC_DIR:-$HOME/.config/openrouter-poc}/lib.sh"
. "$LIB"
key=$(or_key) || exit 1
claude_bin=$(or_claude_bin) || exit 1
or_models
export ANTHROPIC_BASE_URL="$OR_BASE_URL"
export ANTHROPIC_DEFAULT_OPUS_MODEL="$OR_M_HIGH"
export ANTHROPIC_DEFAULT_SONNET_MODEL="$OR_M_MID"
export ANTHROPIC_DEFAULT_HAIKU_MODEL="$OR_M_LOW"
export CLAUDE_CODE_SUBAGENT_MODEL="$OR_M_SUBAGENT"
args=(--model "$OR_M_START")
exec "$claude_bin" "${args[@]}" "$@"
"""
FIXED_TEXT = """#!/bin/sh
export ANTHROPIC_BASE_URL=http://127.0.0.1:9
export ANTHROPIC_MODEL="pinned"
export ANTHROPIC_DEFAULT_OPUS_MODEL="pinned-opus"
exec claude "$@"
"""
YAML_TEXT = """model_list:
  - model_name: claude-opus-5-5
    litellm_params: { model: anthropic/claude-opus-5-5 }
  - model_name: "anthropic/*"
    litellm_params: { model: "anthropic/*" }
  - model_name: or-high
    litellm_params:
      model: anthropic/moonshotai/kimi-k3
      api_base: https://us.openrouter.ai/api
      api_key: os.environ/OPENROUTER_API_KEY
  - model_name: or-local
    litellm_params:
      model: anthropic/some/thing
      api_base: http://127.0.0.1:9999
litellm_settings:
  drop_params: true
"""


class _Wrappers(_Base):
    def setUp(self):
        super().setUp()
        self._path0 = os.environ.get("PATH", "")
        self.addCleanup(lambda: os.environ.__setitem__("PATH", self._path0))
        os.environ["PATH"] = self.bin + os.pathsep + "/usr/bin" + os.pathsep + "/bin"
        self.addCleanup(models._reset_scan)
        models._reset_scan()

    def wrapper(self, name, text, mode=0o755, where=None):
        p = os.path.join(where or self.bin, name)
        with open(p, "w") as f:
            f.write(text)
        os.chmod(p, mode)
        return p

    def yaml(self, name, text=YAML_TEXT):
        d = os.path.join(self.cfg, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "litellm.yaml"), "w") as f:
            f.write(text)


class TestDiscover(_Wrappers):
    def test_signature_matches_mix_and_or_not_real_claude(self):
        self.wrapper("claude-mix", MIX_TEXT)
        self.wrapper("claude-or", OR_TEXT)
        self.wrapper("claude", "\xcf\xfa\xed\xfe not a script")                    # a Mach-O-like binary named claude
        self.wrapper("deploy", "#!/bin/sh\necho hi\n")                               # an unrelated script
        self.wrapper("noexec", MIX_TEXT, mode=0o644)                                   # not executable
        self.wrapper("big", "#!/bin/sh\n# ANTHROPIC_BASE_URL exec claude\n" + "x" * 70000)   # over the size cap
        names = sorted(w["name"] for w in models.discover(wait=True))
        self.assertEqual(names, ["claude-mix", "claude-or"])

    def test_classify_roles_overridable_hard_unset_absent(self):
        mix = models.classify("/b/claude-mix", MIX_TEXT)
        self.assertEqual((mix["kind"], mix["uses_litellm"], mix["providers"]), ("mix", True, ["anthropic", "openrouter"]))
        self.assertEqual(mix["roles"], {"main": "overridable", "opus": "absent", "implementer": "overridable",
                                        "reviewer": "overridable", "cheap": "overridable"})
        self.assertEqual(mix["pickable"], list(models.ROLE_IDS))
        self.assertTrue(mix["proxy_in_pane"])                  # nohup'd inside the pane's group: Config warns (F3)
        orw = models.classify("/b/claude-or", OR_TEXT)         # A1: pickable through its own OR_* knobs, nothing rewritten
        self.assertEqual((orw["kind"], orw["providers"], orw["pickable"]), ("or-lib", ["openrouter"], list(models.ROLE_IDS)))
        fx = models.classify("/b/fixed", FIXED_TEXT)           # hard-set roles of an unknown wrapper: launch-only
        self.assertEqual((fx["kind"], fx["pickable"], fx["roles"]["main"], fx["roles"]["opus"], fx["roles"]["cheap"]),
                         ("fixed", [], "hard", "hard", "absent"))
        self.assertIsNone(models.classify("/b/deploy", "#!/bin/sh\necho hi\n"))
        self.assertIsNone(models.classify("/b/claude", MIX_TEXT))   # never the real `claude`

    def test_alias_provider_from_api_base(self):
        self.wrapper("claude-mix", MIX_TEXT)
        self.yaml("claude-mix")
        (w,) = models.discover(wait=True)
        al = {a["name"]: a for a in w["aliases"]}
        self.assertEqual(sorted(al), ["claude-opus-5-5", "or-high", "or-local"])        # the wildcard is not an alias
        self.assertEqual((al["or-high"]["provider"], al["or-high"]["upstream"]), ("openrouter", "moonshotai/kimi-k3"))
        self.assertEqual(al["claude-opus-5-5"]["provider"], "anthropic")
        self.assertEqual(al["or-local"]["provider"], "anthropic")                          # route, not spelling, decides
        self.assertEqual(w["config_dir"], os.path.join(self.cfg, "claude-mix"))
        self.assertEqual(w["port"], 4010)

    def test_path_with_equals_or_space_skipped(self):
        self.wrapper("claude-a=b", MIX_TEXT)           # env would read it as an assignment
        self.wrapper("claude my", MIX_TEXT)
        self.assertEqual(models.discover(wait=True), [])
        self.assertIsNone(models.wrapper_entry(os.path.join(self.bin, "claude-a=b")))

    def test_mix_wrapper_config_does_not_add_unsigned_path(self):
        config.MIX_WRAPPER = "/bin/sh"                 # M8: MIX_WRAPPER only SELECTS among scanned entries
        self.wrapper("claude-mix", MIX_TEXT)
        self.assertEqual([w["name"] for w in models.discover(wait=True)], ["claude-mix"])
        self.assertEqual(models.api_models()["defaults"]["wrapper"], "")                 # not in the scan -> blank
        config.MIX_WRAPPER = "claude-mix"
        self.assertEqual(models.api_models()["defaults"]["wrapper"], os.path.join(self.bin, "claude-mix"))
        config.MIX_WRAPPER = "claude"
        self.assertEqual(models.api_models()["defaults"]["wrapper"], "claude")

    def test_scan_cached_and_bounded(self):
        for i in range(6):
            self.wrapper("claude-m%d" % i, MIX_TEXT)
        real = os.scandir
        with mock.patch.object(models.os, "scandir", side_effect=real) as sd:
            models.discover(wait=True)
            first = sd.call_count
            models.discover(wait=True)                 # inside SCAN_TTL: served from the cache, no walk
            self.assertEqual(sd.call_count, first)
            models.discover(refresh=True, wait=True)
            self.assertGreater(sd.call_count, first)
        with mock.patch.object(models, "SCAN_MAX_FILES", 3):
            self.assertLessEqual(len(models.discover(refresh=True, wait=True)), 3)

    def test_api_models_shape_no_secrets(self):
        self.wrapper("claude-mix", MIX_TEXT)
        self.yaml("claude-mix")
        models.discover(refresh=True, wait=True)               # the route never waits for the walk; the test does
        body = models.api_models()
        self.assertEqual([r["id"] for r in body["roles"]], list(models.ROLE_DISPLAY))
        self.assertEqual(body["wrappers"][0]["name"], "claude")                         # PLAIN first, then the scan
        self.assertEqual([w["name"] for w in body["wrappers"]], ["claude", "claude-mix"])
        self.assertIn("claude-opus-5-5", [c["id"] for c in body["catalog"]])
        self.assertFalse(body["scanning"])
        flat = json.dumps(body)
        self.assertNotIn("sk-", flat)
        self.assertNotIn("OPENROUTER_API_KEY=", flat)
        self.assertNotIn("text", body["wrappers"][1])                                    # never the wrapper's source
        # the SPA renders `servable` as-is (server owns policy): the same predicate validate() applies
        for w in body["wrappers"]:
            for mid in w["servable"]:
                models.validate(w["path"], {"main": mid} if "main" in w["pickable"] else {})
        self.assertIn("claude-opus-5-5", body["wrappers"][0]["servable"])
        self.assertTrue(all(i.startswith("claude-") for i in body["wrappers"][0]["servable"]))


class TestModelsRoute(_Wrappers):
    def setUp(self):
        super().setUp()
        from tests.test_cr_routes import _ServerCase
        self.case = type("C", (_ServerCase,), {"runTest": lambda s: None})()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def test_route_shape_ro_and_cross_site(self):
        import http.client
        from bob import server
        self.wrapper("claude-mix", MIX_TEXT)
        models.discover(refresh=True, wait=True)
        st, j = self.case._get_json("/api/models")
        self.assertEqual(st, 200)
        self.assertEqual([w["name"] for w in j["wrappers"]], ["claude", "claude-mix"])
        self.assertNotIn("sk-", json.dumps(j))
        c = http.client.HTTPConnection("127.0.0.1", self.case.port, timeout=5)
        c.request("GET", "/api/models", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(c.getresponse().status, 403)               # a cross-site <img> cannot read the catalog
        c.close()
        self.assertNotIn("/api/models", server._RO_GET_ALLOW)       # a read-only viewer never sees wrapper paths


# ---- S3: the resume seam ------------------------------------------------------------------------------------
from bob import registry, term_gate, term_launch, term_vt     # noqa: E402
from bob.providers import claude as _claude                    # noqa: E402

SID, SID2 = "aaaaaaaa-1111-2222-3333-444444444444", "bbbbbbbb-1111-2222-3333-444444444444"


class _Resume(_Wrappers):
    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join(config.PROJECTS, "proj"))
        _claude._META_CACHE.clear()
        self.addCleanup(_claude._META_CACHE.clear)
        self.mix_path = self.wrapper("claude-mix", MIX_TEXT)
        self.yaml("claude-mix")
        models.discover(refresh=True, wait=True)

    def route(self, sid, provider="customEndpoint", credential="login"):
        with open(os.path.join(config.PROJECTS, "proj", sid + ".jsonl"), "a") as f:
            f.write(json.dumps({"type": "api-request-route", "provider": provider, "credential": credential}) + "\n")

    def session(self, sid, *mods):
        with open(os.path.join(config.PROJECTS, "proj", sid + ".jsonl"), "w") as f:
            for m in mods:
                f.write(json.dumps({"type": "assistant", "cwd": "/tmp", "message": {
                    "model": m, "role": "assistant", "content": [{"type": "text", "text": "hi"}]}}) + "\n")


class TestResume(_Resume):
    def test_sidecar_session_resumes_through_wrapper_with_roles(self):
        self.session(SID, "claude-opus-5-5")                       # today's rule: anthropic model -> plain claude
        models.record_session(SID, self.mix_path, {"implementer": "or-high", "reviewer": "or-mid"}, "/tmp")
        self.assertEqual(term_gate.resume_argv(SID), ["claude", "--resume", SID, gateway.ALLOW_BYPASS])
        self.assertEqual(models.wrapper_for(SID)["confidence"], "guess")
        self.route(SID)
        argv = term_gate.resume_argv(SID)
        self.assertEqual(argv, [models.ENV_BIN, "-u", "ANTHROPIC_MODEL", "-u", "ANTHROPIC_DEFAULT_OPUS_MODEL",
                                "-u", "ANTHROPIC_DEFAULT_HAIKU_MODEL", "-u", models.AUTO_MODE_ENV,
                                "ANTHROPIC_DEFAULT_SONNET_MODEL=or-high",
                                "ANTHROPIC_DEFAULT_FABLE_MODEL=or-mid", self.mix_path, "--resume", SID,
                                gateway.ALLOW_BYPASS, "--settings", gateway.auto_mode_settings()])
        self.assertEqual(models.resume_plan(SID, choice="claude")[0], ["claude", "--resume", SID, gateway.ALLOW_BYPASS])

    def test_no_sidecar_unchanged(self):
        self.session(SID, "claude-opus-5-5")
        self.assertEqual(term_gate.resume_argv(SID), ["claude", "--resume", SID, gateway.ALLOW_BYPASS])
        self.assertIsNone(record_argv(SID))

    def test_plain_record_resumes_on_claude_and_unsets_routing(self):
        models.record_session(SID, "claude", {"main": "claude-sonnet-5-5"}, "/tmp")
        argv = record_argv(SID)
        self.assertEqual(argv[-4:], ["claude", "--resume", SID, gateway.ALLOW_BYPASS])
        self.assertIn("ANTHROPIC_MODEL=claude-sonnet-5-5", argv)
        self.assertIn("ANTHROPIC_BASE_URL", argv)                  # PLAIN never inherits a proxy's routing

    def test_missing_wrapper_raises_with_recreate_hint_never_plain_claude(self):
        models.record_session(SID, self.mix_path, {"implementer": "or-high"}, "/tmp")
        os.unlink(self.mix_path)
        with self.assertRaises(models.ModelError) as cm:
            term_gate.resume_argv(SID)
        self.assertEqual(cm.exception.recreate, self.mix_path)
        self.assertIn("missing", str(cm.exception))
        self.assertIsInstance(cm.exception, term_vt.gateway.GatewayError)      # existing catches map it to a 400

    def test_recorded_path_must_still_be_a_wrapper(self):
        models.record_session(SID, self.mix_path, {}, "/tmp")
        with open(self.mix_path, "w") as f:
            f.write("#!/bin/sh\necho swapped\n")                  # same path, no longer a claude wrapper (L13)
        with self.assertRaises(models.ModelError) as cm:
            record_argv(SID)
        self.assertIn("no longer", str(cm.exception))

    def test_corrupt_record_is_refused(self):
        models.record_session(SID, self.mix_path, {}, "/tmp")
        with open(config.MIX_FILE) as fh:
            d = json.load(fh)
        d["sessions"][SID]["roles"] = {"implementer": 'or-high"; rm -rf /'}
        with open(config.MIX_FILE, "w") as fh:
            json.dump(d, fh)
        with self.assertRaises(models.ModelError):
            record_argv(SID)

    def test_resume_reapplies_recorded_ids_even_if_catalog_dropped_them(self):
        models.record_session(SID, self.mix_path, {"implementer": "gone/model"}, "/tmp")    # in no catalog, no alias
        self.assertIn("ANTHROPIC_DEFAULT_SONNET_MODEL=gone/model", record_argv(SID))     # decision 7

    def test_resume_cmd_text_and_tier3_script_use_the_seam(self):
        self.session(SID, "claude-opus-5-5")
        self.route(SID)
        models.record_session(SID, self.mix_path, {"implementer": "or-high"}, "/tmp")
        cmd = registry.resume_cmd(SID, "claude-opus-5-5")
        self.assertTrue(cmd.startswith(models.ENV_BIN + " -u ANTHROPIC_MODEL"))
        self.assertTrue(cmd.endswith(shlex.join([self.mix_path, "--resume", SID, gateway.ALLOW_BYPASS, "--settings", gateway.auto_mode_settings()])))
        script = term_launch.build_script("/tmp", SID, "resume", "Terminal", term_gate.resume_argv(SID))
        self.assertIn("ANTHROPIC_DEFAULT_SONNET_MODEL=or-high", script)
        self.assertEqual(registry.resume_cmd("nosidecar", "claude-opus-5-5"), "claude --resume nosidecar " + gateway.ALLOW_BYPASS)
        os.unlink(self.mix_path)
        self.assertIsNone(registry.resume_cmd(SID, "claude-opus-5-5"))       # unusable wrapper = "not available", as today

    def test_daemon_row_command_uses_sidecar(self):
        from bob import agent_cli as ac
        self.route("dmn")
        models.record_session("dmn", self.mix_path, {"implementer": "or-high"}, "/tmp")
        run = {"id": "dmn", "pid": 5, "version": "2.1.300", "kind": "bg", "entrypoint": "cli", "job": "ab12",
               "host": "daemon", "state": "idle", "status_raw": "idle", "cwd": "/w", "title": "T", "model": "claude-opus-5-5"}
        spec = next(s for s in ac.agent_specs() if s["id"] == "claude")
        with mock.patch.object(_claude.ClaudeProvider, "running", lambda self: [run]):
            row = ac._agent_outside(spec, "2.1.325", set(), set())[0]
        self.assertEqual(row["command"][0], "claude stop ab12")
        self.assertIn("ANTHROPIC_DEFAULT_SONNET_MODEL=or-high", row["command"][1])
        self.assertEqual(term_vt._daemon_commands("ab12", "other"), ["claude stop ab12", "claude --resume other " + gateway.ALLOW_BYPASS])
        self.assertIn(self.mix_path, term_vt._daemon_commands("ab12", "dmn")[1])

    def test_daemon_and_agent_commands_never_plain_for_missing_wrapper(self):
        from bob import agent_cli as ac
        gone = os.path.join(self.bin, "claude-gone")
        models.record_session("dmn2", gone, {"implementer": "or-high"}, "/tmp")
        self.assertFalse(any("claude --resume" in c for c in term_vt._daemon_commands("abcd", "dmn2")))
        self.assertEqual(term_vt._daemon_commands("abcd", "plain9"), ["claude stop abcd", "claude --resume plain9 " + gateway.ALLOW_BYPASS])
        run = {"id": "dmn2", "pid": 5, "version": "2.1.300", "kind": "bg", "entrypoint": "cli", "job": "ab12",
               "host": "daemon", "state": "idle", "status_raw": "idle", "cwd": "/w", "title": "T", "model": "claude-opus-5-5"}
        spec = next(s for s in ac.agent_specs() if s["id"] == "claude")
        with mock.patch.object(_claude.ClaudeProvider, "running", lambda self: [run]):
            row = ac._agent_outside(spec, "2.1.325", set(), set())[0]
        self.assertFalse(any("claude --resume" in c for c in row["command"]), row["command"])

    def test_meta_mix_present_for_sidecar_absent_otherwise(self):
        self.session(SID, "claude-opus-5-5")
        self.session(SID2, "claude-opus-5-5")
        models.record_session(SID, self.mix_path, {"implementer": "or-high"}, "/tmp")
        meta = registry.parse_any(SID)["meta"]
        self.assertEqual(meta["mix"], {"wrapper": self.mix_path, "name": "claude-mix", "roles": {"implementer": "or-high"},
                                      "labels": {"implementer": "Sonnet-tier"}})
        self.assertIsNone(registry.parse_any(SID2)["meta"]["mix"])


class TestPaneMix(_Resume):
    """H2: the mix follows the PANE, so a /clear (a new session id in the same process) still resumes on the wrapper."""

    def test_clear_successor_inherits_mix(self):
        pt = term_vt.Pty(tid="px1", pid=77001, fd=9, cwd="/tmp")
        pt.mix = {"wrapper": self.mix_path, "roles": {"implementer": "or-high"}, "sid": SID}
        models.record_session(SID, self.mix_path, {"implementer": "or-high"}, "/tmp")
        provider = mock.Mock()
        provider.running_sessions.return_value = [{"pid": 77001, "id": SID2, "host": "tui"}]     # the pid file now names SID2
        saved = dict(term_vt.PTYS)
        self.addCleanup(lambda: (term_vt.PTYS.clear(), term_vt.PTYS.update(saved)))
        term_vt.PTYS.clear()
        term_vt.PTYS["px1"] = pt
        config_terms = os.path.join(self.tmp, "last_terms.json")
        with mock.patch.object(term_vt, "_foreground_is_claude", return_value=True), \
             mock.patch.object(term_vt, "_provider", return_value=provider), \
             mock.patch.object(term_vt, "_background_target", return_value=""), \
             mock.patch.object(term_vt, "_REMEMBER_ON", True), \
             mock.patch.object(term_vt, "_LAST_FP", None), \
             mock.patch.object(config, "LAST_TERMS_FILE", config_terms):
            self.assertIsNone(models.mix_record(SID2))
            term_vt.remember_terminals(final=True)
        rec = models.mix_record(SID2)
        self.assertEqual((rec["wrapper"], rec["roles"], rec["parent"]), (self.mix_path, {"implementer": "or-high"}, SID))
        self.route(SID2)
        self.assertEqual(term_gate.resume_argv(SID2)[-6:], [self.mix_path, "--resume", SID2, gateway.ALLOW_BYPASS, "--settings", gateway.auto_mode_settings()])

    def test_daemon_target_not_inherited(self):
        mix = {"wrapper": self.mix_path, "roles": {"implementer": "or-high"}, "sid": SID}
        term_vt._propagate_mix([{"tty": "px3", "target": SID2, "mix": mix, "cwd": "/tmp", "daemon": True}])
        self.assertIsNone(models.mix_record(SID2))
        term_vt._propagate_mix([{"tty": "px3", "target": SID2, "mix": mix, "cwd": "/tmp", "daemon": False}])
        self.assertIsNotNone(models.mix_record(SID2))

    def test_close_propagates_successor_before_kill(self):
        from tests.test_folder_terminal import _FakeHandler
        mix = {"wrapper": self.mix_path, "roles": {"implementer": "or-high"}, "sid": SID}
        pt = term_vt.Pty(tid="px4", pid=0, fd=9, cwd="/tmp")
        pt.mix = mix
        pt.overflow = True
        saved = dict(term_vt.PTYS)
        self.addCleanup(lambda: (term_vt.PTYS.clear(), term_vt.PTYS.update(saved)))
        term_vt.PTYS["px4"] = pt
        row = {"tty": "px4", "target": SID2, "mix": mix, "cwd": "/tmp", "daemon": False}
        self.assertIsNone(models.mix_record(SID2))
        h = _FakeHandler()
        with mock.patch.object(term_vt, "upgrade_candidates", return_value=[row]), \
             mock.patch.object(term_vt.Pty, "kill"), mock.patch.object(term_gate, "guard", return_value=True):
            term_vt.close_pty(h, None, {"session": "", "tty": "px4"})      # no remember tick in between
        self.assertEqual(h.calls[-1][1], 200, h.calls)
        self.assertEqual(models.mix_record(SID2)["wrapper"], self.mix_path)

    def test_pane_without_mix_records_nothing(self):
        pt = term_vt.Pty(tid="px2", pid=77002, fd=9, cwd="/tmp")
        row = {"tty": "px2", "target": SID2, "mix": None, "cwd": "/tmp"}
        term_vt._propagate_mix([row])
        self.assertIsNone(models.mix_record(SID2))
        self.assertIsNone(term_vt._pane_mix(pt))

    def test_folder_pane_reads_mix_from_its_claim_not_the_shell(self):
        fp = term_vt.Pty(tid="fp1", pid=77003, fd=9, cwd="/tmp")
        fp.folder, fp.fg = True, {"session": SID, "mode": "resume", "mix": {"wrapper": "/w", "roles": {}, "sid": SID}}
        self.assertEqual(term_vt._pane_mix(fp)["wrapper"], "/w")
        fp.fg = None                                   # the job ended: a later hand-typed claude must not inherit it
        self.assertIsNone(term_vt._pane_mix(fp))
        fp.fg = {"session": "x", "mix": {"wrapper": "/w"}}
        self.assertNotIn("mix", term_vt._fg_public(fp.fg))


# ---- S4: launch ---------------------------------------------------------------------------------------------
import re, threading, time                                           # noqa: E402
from tests.test_pending_pty_prompt import OpenPtyRoutePrompt          # noqa: E402


class _Launch(_Wrappers, OpenPtyRoutePrompt):
    """The real open_pty route (mode new), typing/spawning stubbed; wrappers are stub scripts."""

    def setUp(self):
        _Wrappers.setUp(self)
        OpenPtyRoutePrompt.setUp(self)
        self.mix_path = self.wrapper("claude-mix", MIX_TEXT)
        self.or_path = self.wrapper("claude-or", OR_TEXT)
        self.fixed_path = self.wrapper("claude-fixed", FIXED_TEXT)
        self.yaml("claude-mix")
        models.discover(refresh=True, wait=True)
        p = mock.patch.object(models, "_port_ready", return_value=True)     # no real proxy: the gate opens at once
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(lambda: term_vt.PTYS.pop("l1", None))

    def new(self, wrapper=None, roles=None, **kw):
        body = {"session": "", "mode": "new", "cwd": self._tmpdir}
        if wrapper is not None:
            body["wrapper"] = wrapper
        if roles is not None:
            body["roles"] = roles
        return self._open(dict(body, **kw))

    def sessions(self):
        try:
            with open(config.MIX_FILE) as fh:
                return json.load(fh).get("sessions", {})
        except OSError:
            return {}


class TestLaunch(_Launch):
    def test_new_with_roles_argv_and_sidecar_written_after_spawn(self):
        (obj, code), inj = self.new(self.mix_path, {"implementer": "or-high", "main": "claude-opus-5-5"})
        self.assertEqual(code, 200, obj)
        argv = inj.call_args[0][1]
        sid = argv[argv.index("--session-id") + 1]
        self.assertTrue(re.fullmatch(r"[0-9a-f-]{36}", sid))
        self.assertEqual(argv[:1], [models.ENV_BIN])
        self.assertEqual(argv[-6:], [self.mix_path, "--session-id", sid, gateway.ALLOW_BYPASS, "--settings", gateway.auto_mode_settings()])
        self.assertIn("ANTHROPIC_DEFAULT_SONNET_MODEL=or-high", argv)
        self.assertIn("ANTHROPIC_MODEL=claude-opus-5-5", argv)
        rec = self.sessions()[sid]
        self.assertEqual((rec["wrapper"], rec["roles"]), (self.mix_path, {"implementer": "or-high", "main": "claude-opus-5-5"}))
        self.assertEqual(term_vt.PTYS["fo1"].fg["mix"]["sid"], sid)          # the pane remembers it (H2)
        self.assertNotIn("mix", term_vt._fg_public(term_vt.PTYS["fo1"].fg))

    def test_record_follows_the_spawn_that_succeeded(self):
        mix = {"wrapper": self.mix_path, "roles": {"implementer": "or-high"}, "sid": "s-ded"}
        with mock.patch.object(term_vt, "spawn", side_effect=OSError("boom")):          # a failed spawn: no orphan record
            body, code = term_vt._spawn_dedicated(self._tmpdir, ["x"], "new", "", False, 80, 24, mix=mix)
        self.assertEqual((code, self.sessions()), (500, {}))
        with mock.patch.object(term_vt, "spawn", side_effect=self._fake_spawn):         # the dedicated (overflow) path
            body, code = term_vt._spawn_dedicated(self._tmpdir, ["x"], "new", "", False, 80, 24, mix=mix)
        self.assertEqual(code, 200)
        self.assertEqual(self.sessions()["s-ded"]["wrapper"], self.mix_path)
        self.assertEqual(term_vt.PTYS["dd1"].mix["sid"], "s-ded")
        with mock.patch.object(term_vt, "spawn", side_effect=self._fake_spawn):         # a resume never writes a record
            term_vt._spawn_dedicated(self._tmpdir, ["x"], "resume", "s-ded", False, 80, 24, mix=mix)
        self.assertEqual(len(self.sessions()), 1)

    def test_rejects_unknown_wrapper_unpickable_role_offcatalog_unaliased_and_bad_ids(self):
        config.MIX_MODELS = "x/y\n"
        cases = [("unknown wrapper", "/bin/sh", {}),
                 ("unscanned file", self.mix_path + "-nope", {}),
                 ("fixed wrapper has no pickable roles", self.fixed_path, {"implementer": "or-high"}),
                 ("unknown role", self.mix_path, {"boss": "or-high"}),
                 ("not in any catalog or alias", self.mix_path, {"implementer": "nobody/model"}),
                 ("in the catalog but not aliased: Sync", self.mix_path, {"implementer": "x/y"}),
                 ("injection", self.mix_path, {"implementer": 'or-high"; id'}),
                 ("roles not a dict", self.mix_path, ["or-high"])]
        for label, w, roles in cases:
            with self.subTest(label):
                self.spawned.clear()
                (obj, code), inj = self.new(w, roles)
                self.assertEqual(code, 400, obj)
                inj.assert_not_called()
                self.assertEqual(self.spawned, [])
                self.assertEqual(self.sessions(), {})
        (obj, code), _ = self.new(self.mix_path, {"implementer": "x/y"})
        self.assertIn("Sync", obj["error"])

    def test_body_without_wrapper_gets_plain_launcher_with_exact_identity(self):
        (obj, code), inj = self.new()
        self.assertEqual(code, 200, obj)
        self._assert_new_argv(inj, "claude", [gateway.ALLOW_BYPASS])
        self.assertEqual(self.sessions(), {})
        self.spawned.clear()
        (obj, code), inj = self.new(self.mix_path, {"implementer": "or-high"}, prompt=term_vt.LOGIN_PROMPT)
        self.assertEqual(self.spawned, [["claude", "auth", "login"]])  # a login row never takes a wrapper
        self.assertEqual(self.sessions(), {})

    def test_configured_default_applies_when_body_has_no_wrapper(self):
        config.MIX_WRAPPER, config.MIX_ROLES = "claude-mix", "implementer=or-high\nmain=not-servable-here"
        (obj, code), inj = self.new()
        self.assertEqual(code, 200, obj)
        argv = inj.call_args[0][1]
        self.assertEqual(argv[-6:-5], [self.mix_path])
        self.assertIn("ANTHROPIC_DEFAULT_SONNET_MODEL=or-high", argv)          # the configured role default
        self.assertFalse(any(a.startswith("ANTHROPIC_MODEL=not-servable") for a in argv))   # an unservable default is dropped, not fatal
        self.assertEqual(list(self.sessions().values())[0]["wrapper"], self.mix_path)

    def test_empty_wrapper_opts_out_of_the_configured_default(self):
        config.MIX_WRAPPER, config.MIX_ROLES = "claude-mix", "implementer=or-high"
        (obj, code), inj = self.new("", {})
        self.assertEqual(code, 200, obj)
        self._assert_new_argv(inj, "claude", [gateway.ALLOW_BYPASS])
        self.assertEqual(self.sessions(), {})
        (obj, code), inj = self.new("", {"implementer": "or-high"})              # roles without a wrapper stay refused
        self.assertEqual(code, 400)

    def test_gate_released_at_once_when_launch_refused(self):
        lock = models._GATES.setdefault(models._gate_key(self.mix_path), threading.Lock())
        with mock.patch.object(models, "_port_ready", return_value=False), mock.patch.object(models, "GATE_CAP", 3.0), \
             mock.patch.object(term_vt, "_folder_pty", return_value=None), mock.patch.object(config, "MAX_TERMS", 0):
            (obj, code), _ = self.new(self.mix_path, {"implementer": "or-high"})
            self.assertEqual(code, 429, obj)
            got = lock.acquire(blocking=False)
            if got:
                lock.release()
        self.assertTrue(got, "a refused launch must not hold the proxy-start gate for GATE_CAP")

    def test_plain_with_roles_unsets_base_url_and_rejects_openrouter_and_aliases(self):
        (obj, code), inj = self.new("claude", {"main": "claude-sonnet-5-5"})
        self.assertEqual(code, 200, obj)
        argv = inj.call_args[0][1]
        self.assertEqual(argv[-4], "claude")
        self.assertIn("ANTHROPIC_MODEL=claude-sonnet-5-5", argv)
        self.assertEqual(argv[argv.index("ANTHROPIC_BASE_URL") - 1], "-u")
        for bad in ("moonshotai/kimi-k3", "or-high"):                  # an OR id / a yaml alias must never go to Anthropic
            with self.subTest(bad=bad):
                (obj, code), _ = self.new("claude", {"implementer": bad})
                self.assertEqual(code, 400)

    def test_existing_alias_launchable_before_sync(self):
        (obj, code), inj = self.new(self.mix_path, {"implementer": "or-high", "reviewer": "or-local"})
        self.assertEqual(code, 200, obj)

    def test_claude_or_argv_uses_or_model_vars_no_file_written(self):
        before = os.stat(self.or_path).st_mtime_ns
        (obj, code), inj = self.new(self.or_path, {"implementer": "x/y", "main": "a/b"})
        self.assertEqual(code, 400)                                    # not in the catalog yet
        config.MIX_MODELS = "x/y\na/b"
        (obj, code), inj = self.new(self.or_path, {"implementer": "x/y", "main": "a/b"})
        self.assertEqual(code, 200, obj)
        argv = inj.call_args[0][1]
        for want in ("OR_MODEL_MID=x/y", "OR_MODEL_SUBAGENT=x/y", "OR_START_MODEL=a/b"):
            self.assertIn(want, argv)
        self.assertNotIn("ANTHROPIC_DEFAULT_SONNET_MODEL=x/y", argv)
        self.assertEqual(os.stat(self.or_path).st_mtime_ns, before)    # the plugin's file is never rewritten
        self.assertFalse(any("sk-" in a or "KEY" in a for a in argv))   # A5: no key, no Bob config in argv

    def test_validate_rechecks_only_chosen_path(self):
        with models._SCAN_LOCK:
            models._SCAN["at"] = 0.0                                   # the cache is stale
        with mock.patch.object(models.os, "scandir", side_effect=AssertionError("directory walk on the launch path")), \
             mock.patch.object(models, "cli_catalog", return_value=None):   # catalog() consults the catalog, never a scan
            entry, roles = models.validate(self.mix_path, {"implementer": "or-high"})
        self.assertEqual((entry["name"], roles), ("claude-mix", {"implementer": "or-high"}))

    def test_same_wrapper_launches_serialized(self):
        ready = {"n": 0}

        def port_ready(port):
            ready["n"] += 1
            return ready["n"] >= 4
        with mock.patch.object(models, "_port_ready", side_effect=port_ready), mock.patch.object(models, "GATE_POLL", 0.01):
            g1 = models.spawn_gate(self.mix_path)
            self.assertIsNotNone(g1)
            g1.handoff()                                               # proxy not listening yet: the gate stays shut
            t0 = time.time()
            g2 = models.spawn_gate(self.mix_path)                      # blocks until g1's watcher sees the port
            self.assertIsNotNone(g2)
            self.assertGreaterEqual(ready["n"], 4)
            g2.handoff()
        self.assertIsNone(models.spawn_gate("claude"))                 # plain claude / non-litellm: never gated
        self.assertIsNone(models.spawn_gate(self.or_path))

    def test_gate_released_on_every_open_pty_exit(self):
        gate = mock.Mock()
        with mock.patch.object(models, "spawn_gate", return_value=gate):
            (obj, code), _ = self.new(self.mix_path, {"implementer": "or-high"})
            self.assertEqual(code, 200)
            gate.handoff.assert_called_once()
            gate.reset_mock()
            (obj, code), _ = self.new(self.mix_path, {"implementer": "nobody/x"})   # 400 before any spawn: no gate taken
            self.assertEqual(code, 400)
            gate.handoff.assert_not_called()

    def test_title_gateway_and_startup_note_skip_env_prefix(self):
        argv = models.env_prefix({"implementer": "or-high"}) + [self.mix_path, "--session-id", "s"]
        cmd = shlex.join(argv)
        self.assertEqual(term_vt._cmd_argv0(cmd)[:1], [self.mix_path])
        self.assertEqual(term_vt._cmd_gateway(cmd, ""), "")
        self.assertFalse(term_vt._login_ok(cmd, ""))                   # a wrapper pane is never an Anthropic login pane
        pt = term_vt.Pty(tid="t1", pid=1, fd=9, cwd="/work/proj")
        pt.cmd = cmd
        self.assertEqual(term_vt._term_title(pt, ""), "proj - claude-mix - Claude Code")
        pt.cmd = shlex.join(models.env_prefix({}, "plain", plain=True) + ["claude", "--session-id", "s"])
        self.assertEqual(term_vt._term_title(pt, ""), "proj - Anthropic models - Claude Code")
        self.assertEqual(term_vt._argv_name(argv), "claude-mix")       # the "waiting for your shell" note names the wrapper

    def test_live_count_exact(self):
        a = term_vt.Pty(tid="l1", pid=1, fd=9, cwd="/x")
        a.cmd = shlex.join(models.env_prefix({}) + [self.mix_path, "--session-id", "s"])
        b = term_vt.Pty(tid="l2", pid=2, fd=9, cwd="/x")
        b.cmd = shlex.join(models.env_prefix({}) + [self.mix_path + "2", "--session-id", "s"])   # claude-mix2 is another wrapper
        term_vt.PTYS["l1"], term_vt.PTYS["l2"] = a, b
        self.assertEqual(models.live_count(self.mix_path), 1)
        self.assertEqual(models.live_count(self.mix_path + "2"), 1)
        fp = term_vt.Pty(tid="l3", pid=3, fd=9, cwd="/x")
        fp.folder, fp.fg = True, {"mix": {"wrapper": self.mix_path}}
        term_vt.PTYS["l3"] = fp
        self.assertEqual(models.live_count(self.mix_path), 2)


HAIKU_YAML = YAML_TEXT.replace("  - model_name: or-high", """  - model_name: claude-haiku-5-5
    litellm_params: { model: anthropic/claude-haiku-5-5 }
  - model_name: or-high""", 1)
OWN_SETTINGS_MIX = MIX_TEXT.replace('claude "$@"', 'claude "$@" --settings "$D/settings.json"')
from bob import gateway                                         # noqa: E402


class TestSessionFlags(_Resume):
    def _mix_argv(self):
        models.discover(refresh=True, wait=True)
        argv, sid, _m = models.launch_argv({"wrapper": self.mix_path, "roles": {"implementer": "or-high"}})
        return argv, sid

    def test_launch_and_resume_bypass_off(self):
        self.addCleanup(setattr, config, "BYPASS_PERMISSIONS", config.BYPASS_PERMISSIONS)
        config.BYPASS_PERMISSIONS = False
        argv, sid, _ = models.launch_argv({"wrapper": "claude", "roles": {"main": "claude-sonnet-5-5"}})
        self.assertEqual(argv[-2:], ["--session-id", sid])
        argv, sid = self._mix_argv()
        self.assertEqual(argv[argv.index(self.mix_path) + 1:], ["--session-id", sid, "--settings", gateway.auto_mode_settings()])
        models.record_session(SID, "claude", {"main": "claude-sonnet-5-5"}, "/tmp")
        self.assertEqual(record_argv(SID)[-3:], ["claude", "--resume", SID])

    def test_launch_argv_plain_appends_allow_after_sid(self):
        argv, sid, _m = models.launch_argv({"wrapper": "claude", "roles": {"main": "claude-sonnet-5-5"}})
        self.assertEqual(argv[-3:], ["--session-id", sid, gateway.ALLOW_BYPASS])
        self.assertNotIn("--settings", argv)
        self.assertFalse([a for a in argv if a.startswith("CLAUDE_CODE_AUTO_MODE_MODEL=")])

    def test_launch_argv_mix_trust_and_classifier(self):
        self.yaml("claude-mix", HAIKU_YAML)
        argv, sid = self._mix_argv()
        i = argv.index(self.mix_path)
        self.assertEqual(argv[i - 1], "CLAUDE_CODE_AUTO_MODE_MODEL=claude-haiku-5-5")
        self.assertGreater(i - 1, max(j for j, a in enumerate(argv) if a == "-u"))
        self.assertEqual(argv[i + 1:], ["--session-id", sid, gateway.ALLOW_BYPASS, "--settings", gateway.auto_mode_settings()])

    def test_auto_model_skips_ignored_and_wildcard(self):
        argv, _sid = self._mix_argv()                       # YAML_TEXT: opus + "anthropic/*" only
        self.assertFalse([a for a in argv if a.startswith("CLAUDE_CODE_AUTO_MODE_MODEL=")])
        self.assertEqual(models._auto_model({"kind": "or-lib", "aliases": [{"name": "claude-haiku-5-5"}]}), "")
        self.assertEqual(models._auto_model({"kind": "plain", "aliases": [{"name": "claude-haiku-5-5"}]}), "")
        self.assertEqual(models._auto_model({"kind": "mix", "aliases": [{"name": "claude-sonnet-5-5"}, {"name": "claude-opus-5-5"}]}), "")

    def test_resume_argv_for_carries_session_flags(self):
        models.record_session(SID, "claude", {"main": "claude-sonnet-5-5"}, "/tmp")
        self.assertEqual(record_argv(SID)[-3:], ["--resume", SID, gateway.ALLOW_BYPASS])
        self.yaml("claude-mix", HAIKU_YAML)
        models.record_session(SID2, self.mix_path, {"implementer": "or-high"}, "/tmp")
        a = record_argv(SID2)
        self.assertEqual(a[a.index(self.mix_path) + 1:], ["--resume", SID2, gateway.ALLOW_BYPASS, "--settings", gateway.auto_mode_settings()])
        self.assertIn("CLAUDE_CODE_AUTO_MODE_MODEL=claude-haiku-5-5", a)

    def test_own_settings_wrapper_gets_no_trust_settings(self):
        p = self.wrapper("claude-own", OWN_SETTINGS_MIX)
        self.assertTrue(models.classify(p, OWN_SETTINGS_MIX)["own_settings"])
        self.assertFalse(models.classify(self.mix_path, MIX_TEXT)["own_settings"])
        self.assertTrue(models.passes_own_settings(p))
        self.assertFalse(models.passes_own_settings(self.mix_path))
        self.assertTrue(models.passes_own_settings(os.path.join(self.bin, "missing")))     # unreadable: safe side
        models.discover(refresh=True, wait=True)
        argv, sid, _m = models.launch_argv({"wrapper": p, "roles": {"implementer": "or-high"}})
        self.assertEqual(argv[-3:], ["--session-id", sid, gateway.ALLOW_BYPASS])
        self.assertNotIn("--settings", argv)
        for q in ('"--settings"', "'--settings'"):               # quoted forms are still the wrapper's own --settings
            txt = OWN_SETTINGS_MIX.replace("--settings", q)
            self.assertIn(q, txt)
            self.assertTrue(models.classify(p, txt)["own_settings"], q)

    def test_env_prefix_unsets_inherited_classifier_model(self):
        a = models.env_prefix({}, "plain", plain=True)
        self.assertIn(["-u", models.AUTO_MODE_ENV], [a[i:i + 2] for i in range(len(a) - 1)])
        self.assertLess(a.index(models.AUTO_MODE_ENV), min([i for i, x in enumerate(a) if "=" in x] or [len(a)]))
        b = models.env_prefix({}, "mix", auto_model="claude-haiku-5-5")
        self.assertNotIn(models.AUTO_MODE_ENV, b)
        self.assertIn(models.AUTO_MODE_ENV + "=claude-haiku-5-5", b)

class TestModelSources(_Base):
    def _p(self, name, value):
        p = mock.patch.object(config, name, value)
        p.start()
        self.addCleanup(p.stop)

    def _cat(self, fetched, models_rows, pat=None, successors=None):
        return {"version": 1, "fetchedAt": fetched, "staleAt": fetched + 3600000,
                "catalog": {"surface": None, "state": {},
                            "config": {"id": "cat", "models": models_rows,
                                       "provider_alias_targets": pat or {},
                                       "settings_vocabulary": [], "model_successors": successors or {}}}}

    def _ccd(self, fetched, successors):
        return {"version": 1, "fetchedAt": fetched, "staleAt": fetched + 3600000,
                "catalog": {"surface": None, "state": {},
                            "config": {"id": "cat", "models": [], "provider_alias_targets": {},
                                       "settings_vocabulary": [], "model_successors": successors}}}

    def _write(self, dir_, name, obj):
        path = os.path.join(dir_, name)
        with open(path, "w") as f:
            json.dump(obj, f)
        return path

    def test_cli_catalog_real_shape_latest_and_gateway(self):
        d = self._cat(1798628204110,
                      [{"id": "claude-opus-5-6", "name": "Opus 5.6", "section": "main"},
                       {"id": "claude-opus-5-5", "name": "Opus 5.5", "section": "overflow"}],
                      pat={"opus": {"default": "claude-opus-5-6", "per_provider": {"gateway": "claude-opus-5-5"}},
                           "haiku": {"default": "claude-haiku-5-5"}},
                      successors={"claude-haiku-4-5": {"model": "claude-haiku-5-5", "moves_sessions": True}})
        self._p("MODEL_CATALOG_DIR", self.tmp)
        self._write(self.tmp, "aa-bb-cc.json", d)
        self._write(self.tmp, "aa-bb-ccd.json", self._ccd(1798628204110, {"claude-haiku-4-5": {"model": "claude-haiku-5-5", "api_retired": True}}))
        cat = models.cli_catalog()
        self.assertEqual(cat["latest"]["opus"], "claude-opus-5-6")
        self.assertEqual(cat["gateway"]["opus"], "claude-opus-5-5")
        self.assertEqual([r["id"] for r in cat["rows"]], ["claude-opus-5-6", "claude-opus-5-5"])
        self.assertTrue(cat["successors"]["claude-haiku-4-5"]["api_retired"])

    def test_cli_catalog_newest_wins_over_an_older_account_file(self):
        fresh = self._cat(1798628204110, [{"id": "claude-opus-5-6", "section": "main"}])
        stale = self._cat(1798628204110 - 48 * 3600000, [{"id": "claude-opus-5-5", "section": "main"}])
        self._p("MODEL_CATALOG_DIR", self.tmp)
        self._write(self.tmp, "account-a-inst-cc.json", fresh)
        self._write(self.tmp, "account-b-inst-cc.json", stale)
        self.assertEqual([r["id"] for r in models.cli_catalog()["rows"]], ["claude-opus-5-6"])

    def test_cli_catalog_refuses_symlink_oversize_and_badges(self):
        self._p("MODEL_CATALOG_DIR", self.tmp)
        good = self._cat(1798628204110, [{"id": "claude-opus-5-6", "section": "main"}])
        self._write(self.tmp, "aa-bb-cc.json", good)
        os.symlink(os.path.join(self.tmp, "aa-bb-cc.json"), os.path.join(self.tmp, "ln-bb-cc.json"))
        # a VALID catalog >256 KiB and newer: picked only if the size cap is missing (its account would be 'big')
        big = self._cat(1798628204110 + 1000, [{"id": "claude-opus-5-6", "name": "N" * 300000, "section": "main"}])
        self._write(self.tmp, "big-bb-cc.json", big)
        self._write(self.tmp, "aa-bb-cc.badges.json", {"badge": "x"})
        self._write(self.tmp, "published-floor.json", {"floor": "x"})
        # The newest regular file still wins, and its name's account prefix is the first segment.
        self.assertEqual(models.cli_catalog()["account"], "aa")

    def test_model_sources_tags_every_row(self):
        self._p("MODEL_CATALOG_DIR", self.tmp)
        self._write(self.tmp, "aa-bb-cc.json", self._cat(1798628204110, [{"id": "claude-opus-5-6", "section": "main"}]))
        aug = os.path.join(self.tmp, "augment")
        os.makedirs(aug)
        with open(os.path.join(aug, "settings.json"), "w") as f:
            json.dump({"model": "claude-sonnet-5-6"}, f)
        self._p("AUGMENT_DIR", aug)
        orm = {"state": "ok", "at": 1, "stale": False, "error": "",
               "models": [{"id": "v/m", "name": "M", "tier": "opus", "id_ok": True, "context": 1,
                           "max_output": 1, "in_per_m": 1, "out_per_m": 1}]}
        with mock.patch.object(models.accounts, "openrouter_models", return_value=orm):
            body = models.model_sources()
        rows = [r for s in body["sources"] for r in s["listing"].get("rows", [])]
        self.assertTrue(rows)
        self.assertTrue(all("source" in r for r in rows))
        self.assertEqual(sorted({r["source"] for r in rows}), ["auggie", "claude", "openrouter"])

    def test_model_sources_fresh_refreshes_all(self):
        made = []
        def mk(name):
            def listing(fresh):
                made.append((name, bool(fresh)))
                return {"state": "ok", "at": 0, "stale": False, "error": "", "rows": []}
            return models.Source(name, name, lambda: True, listing)
        with mock.patch.object(models, "SOURCES", (mk("claude"), mk("openrouter"), mk("auggie"))):
            models.model_sources()
            self.assertEqual(made, [("claude", False), ("openrouter", False), ("auggie", False)])
            models.model_sources(True)
            self.assertEqual(made[-3:], [("claude", True), ("openrouter", True), ("auggie", True)])

    def test_on_listing_done_same_state_bumps_once(self):
        models._LAST_LISTING_STAMP[0] = None
        with mock.patch.object(models, "_models_bump") as bump:
            body = {"state": "ok", "models": [{"id": "v/m"}]}
            models.on_listing_done(body)
            models.on_listing_done(body)
            self.assertEqual(bump.call_count, 1)

    def test_on_listing_done_error_body_never_raises_or_repeats(self):
        models._LAST_LISTING_STAMP[0] = None
        with mock.patch.object(models, "_models_bump") as bump:
            models.on_listing_done({"state": "error", "error": "x"})       # no `models` key
            models.on_listing_done({"state": "error", "error": "x"})
            self.assertEqual(bump.call_count, 1)

    def test_cli_catalog_changed_stamp_reparses_and_wakes(self):
        self._p("MODEL_CATALOG_DIR", self.tmp)
        models._CATALOG_MEMO[0], models._CATALOG_MEMO[1] = None, None
        d = self._cat(1798628204110, [{"id": "claude-opus-5-6", "section": "main"}])
        self._write(self.tmp, "aa-bb-cc.json", d)
        with mock.patch.object(models, "sources_wake") as wake:
            self.assertEqual(models.cli_catalog()["rows"][0]["id"], "claude-opus-5-6")
            wake.assert_called_once_with("catalog")
            self.assertEqual(models.cli_catalog()["rows"][0]["id"], "claude-opus-5-6")   # memo: no re-wake
            wake.assert_called_once()

    def test_model_sources_thread_no_timeout_and_midpass_wake(self):
        class RecordingEvent(threading.Event):
            def __init__(self):
                super().__init__(); self.waits = []
            def wait(self, timeout=None):
                self.waits.append(timeout)
                return super().wait(timeout)

        ev = RecordingEvent()
        passes, done = [], threading.Event()
        orig_event, orig_pass = models._SOURCES_WAKE, models._sources_pass

        def pass_fn():
            passes.append(1)
            if len(passes) == 1:
                ev.set()                          # a wake during the pass must re-arm for a second
            else:
                done.set()

        models._SOURCES_WAKE, models._sources_pass = ev, pass_fn
        try:
            th = threading.Thread(target=models._sources_loop, daemon=True)
            th.start()
            ev.set()
            self.assertTrue(done.wait(2), "a wake during a pass must trigger a second pass")
            self.assertTrue(ev.waits and all(t is None for t in ev.waits), "the thread waits with no timeout")
        finally:
            models._SOURCES_WAKE, models._sources_pass = orig_event, orig_pass

    def test_catalog_sources_claude_ids_from_cli_catalog(self):
        # The shared seam: catalog() lists the per-subscription Claude ids (rows + latest + gateway), not just the
        # hard-coded ANTHROPIC_MODELS, so a newer id like claude-opus-5-6 is servable and labelled everywhere.
        self._p("MODEL_CATALOG_DIR", self.tmp)
        self._write(self.tmp, "aa-bb-cc.json", self._cat(
            1798628204110,
            [{"id": "claude-opus-5-6", "name": "Opus 5.6", "section": "main"},
             {"id": "claude-sonnet-5-6", "name": "Sonnet 5.6", "section": "main"}],
            pat={"opus": {"default": "claude-opus-5-6", "per_provider": {"gateway": "claude-opus-5-5"}}}))
        models._CATALOG_MEMO[0], models._CATALOG_MEMO[1] = None, None
        cat = {c["id"]: c for c in models.catalog([])}
        self.assertIn("claude-opus-5-6", cat)
        self.assertIn("claude-sonnet-5-6", cat)
        self.assertEqual(cat["claude-opus-5-6"]["provider"], "anthropic")
        self.assertEqual(cat["claude-opus-5-6"]["sources"], ["claude"])

    def test_api_models_lists_and_labels_cli_catalog_ids(self):
        self._p("MODEL_CATALOG_DIR", self.tmp)
        self._write(self.tmp, "aa-bb-cc.json", self._cat(
            1798628204110, [{"id": "claude-opus-5-6", "name": "Opus 5.6", "section": "main"}]))
        models._CATALOG_MEMO[0], models._CATALOG_MEMO[1] = None, None
        with mock.patch.object(models, "discover", return_value=[]):
            body = models.api_models()
        cmap = {c["id"]: c for c in body["catalog"]}
        self.assertIn("claude-opus-5-6", cmap)
        self.assertEqual(cmap["claude-opus-5-6"]["label"], "claude opus 5.6 - claude subscription")

    def test_catalog_falls_back_to_anthropic_models_on_miss(self):
        # A garbled catalog (no fetchedAt) is a real miss: catalog() falls back to the hard-coded ANTHROPIC_MODELS.
        self._p("MODEL_CATALOG_DIR", self.tmp)
        self._write(self.tmp, "aa-bb-cc.json", {"not": "a catalog"})
        models._CATALOG_MEMO[0], models._CATALOG_MEMO[1] = None, None
        cat = {c["id"]: c for c in models.catalog([])}
        for m in models.ANTHROPIC_MODELS:
            self.assertIn(m, cat)
        self.assertNotIn("claude-opus-5-6", cat)


class TestResolutionSeam(_Base):
    """P2: _parse_aliases has_key + catch-all, route_source, claude_version."""
    from bob import gateway, util  # noqa: E402

    def _yaml(self, body):
        fd, p = tempfile.mkstemp(suffix=".yaml")
        os.write(fd, body.encode())
        os.close(fd)
        self.addCleanup(os.unlink, p)
        return p

    def test_parse_aliases_marks_has_key_and_surfaces_the_catch_all(self):
        p = self._yaml("""model_list:
  - model_name: claude-opus-5-5
    litellm_params: { model: anthropic/claude-opus-5-5 }
  - model_name: "anthropic/*"
    litellm_params: { model: "anthropic/*" }
  - model_name: or-keyed
    litellm_params:
      model: anthropic/vendor/x
      api_base: https://us.openrouter.ai/api
      api_key: os.environ/OPENROUTER_API_KEY
  - model_name: anthropic/claude-opus-5.5
    litellm_params:
      model: anthropic/anthropic/claude-opus-5.5
      api_base: https://us.openrouter.ai/api
      api_key: os.environ/OPENROUTER_API_KEY
litellm_settings:
  drop_params: true
""")
        aliases, catch_all = models._parse_aliases(p)
        by = {a["name"]: a for a in aliases}
        self.assertFalse(by["claude-opus-5-5"]["has_key"])
        self.assertEqual(by["claude-opus-5-5"]["route"], "claude")
        self.assertTrue(by["or-keyed"]["has_key"])
        self.assertEqual(by["or-keyed"]["route"], "openrouter")
        self.assertTrue(by["anthropic/claude-opus-5.5"]["has_key"])          # a keyed anthropic-prefixed id -> openrouter
        self.assertEqual(by["anthropic/claude-opus-5.5"]["route"], "openrouter")
        self.assertEqual(catch_all["name"], "anthropic/*")
        self.assertFalse(catch_all["has_key"])

    def test_catch_all_only_unmatched_claude_id_is_claude(self):
        p = self._yaml("""model_list:
  - model_name: "anthropic/*"
    litellm_params: { model: "anthropic/*" }
""")
        aliases, catch_all = models._parse_aliases(p)
        entry = {"kind": "mix", "path": "/w/mix", "aliases": aliases, "catch_all": catch_all}
        self.assertEqual(models.route_source(entry, "claude-opus-5-6"), "claude")

    def test_route_source_by_kind_and_entry(self):
        p = self._yaml("""model_list:
  - model_name: claude-opus-5-5
    litellm_params: { model: anthropic/claude-opus-5-5 }
  - model_name: claude-sonnet-5-5
    litellm_params: { model: anthropic/claude-sonnet-5-5 }
  - model_name: "anthropic/*"
    litellm_params: { model: "anthropic/*" }
  - model_name: anthropic/claude-opus-5.5
    litellm_params: { model: anthropic/anthropic/claude-opus-5.5, api_base: https://us.openrouter.ai/api, api_key: os.environ/OPENROUTER_API_KEY }
  - model_name: amazon/ergo-1.0
    litellm_params: { model: anthropic/amazon/ergo-1.0, api_base: https://us.openrouter.ai/api, api_key: os.environ/OPENROUTER_API_KEY }
litellm_settings:
  drop_params: true
""")
        aliases, catch_all = models._parse_aliases(p)
        mix = {"kind": "mix", "path": "/w/mix", "aliases": aliases, "catch_all": catch_all}
        self.assertEqual(models.route_source(mix, "claude-opus-5-5"), "claude")        # main
        self.assertEqual(models.route_source(mix, ""), "claude")                        # blank opus -> catch-all
        self.assertEqual(models.route_source(mix, "anthropic/claude-opus-5.5"), "openrouter")
        self.assertEqual(models.route_source(mix, "amazon/ergo-1.0"), "openrouter")
        self.assertEqual(models.route_source({"kind": "or-lib"}, "anything"), "openrouter")
        self.assertEqual(models.route_source(models.plain_entry(), "anything"), "claude")

    def test_claude_version_normalises_and_compares(self):
        u = models.util
        self.assertGreater(u.claude_version("anthropic/claude-opus-5.6"), u.claude_version("claude-opus-5-5"))
        self.assertGreater(u.claude_version("anthropic/claude-opus-5.5"), u.claude_version("claude-opus-5-4"))
        self.assertEqual(u.claude_version("anthropic/claude-opus-5"), ("opus", (5,)))
        self.assertEqual(u.claude_version("anthropic/claude-opus-5.6"), ("opus", (5, 6)))
        self.assertIsNone(u.claude_version("~anthropic/claude-opus-latest"))
        self.assertIsNone(u.claude_version("amazon/ergo-1.0"))

    def test_display_label_salts_each_subscription(self):
        self.assertEqual(models.display_label("claude-opus-5-6", "claude"), "claude opus 5.6 - claude subscription")
        self.assertEqual(models.display_label("anthropic/claude-opus-5-6", "openrouter"),
                         "anthropic/claude-opus-5-6 - openrouter")
        self.assertEqual(models.display_label("claude-opus-5-6", "auggie"), "claude opus 5.6 - augment subscription")
        self.assertEqual(models.display_label("amazon/ergo-1.0", "openrouter"), "amazon/ergo-1.0 - openrouter")
        self.assertEqual(models.friendly_name("claude-sonnet-5-6"), "claude sonnet 5.6")
        self.assertEqual(models.friendly_name("amazon/ergo-1.0"), "amazon/ergo-1.0")

    def test_display_label_no_source_has_no_trailing_dash(self):
        # A model with no source (an unreadable-yaml route_source) must not render a dangling " - ".
        self.assertEqual(models.display_label("claude-opus-5-6", None), "claude opus 5.6")
        self.assertEqual(models.display_label("amazon/ergo-1.0", None), "amazon/ergo-1.0")


class TestIncompleteListing(_Base):
    def test_stale_or_truncated_listing_never_marks_removed(self):
        from bob import accounts
        config.MIX_MODELS = "vendor/b"
        body = {"state": "ok", "models": [{"id": "vendor/a"}]}
        seen = {}
        for name, extra in (("stale", {"stale": True}), ("truncated", {"truncated": True}), ("complete", {})):
            with mock.patch.object(accounts._ORM, "body", dict(body, **extra)), \
                 mock.patch.object(accounts._ORM, "good", True):
                row = next(c for c in models.catalog([]) if c["id"] == "vendor/b")
                alias = models._alias_state({"name": "x", "upstream": "vendor/gone", "provider": "openrouter"}, {})
            seen[name] = (row["blocked"], alias)
        self.assertEqual(seen, {"stale": (False, "ok"), "truncated": (False, "ok"), "complete": (True, "blocked")})


if __name__ == "__main__":
    unittest.main()
