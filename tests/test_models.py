"""Model picker (aitracker/models.py): the env prefix, catalog, launch record, wrapper scan, resume seam and launch.
Everything runs against temp dirs repointed through the late-bound config.NAME paths; wrappers are stub scripts.
No real claude / wrapper / LiteLLM is ever started, and no key value appears anywhere."""
import json, os, shutil, tempfile, unittest
from unittest import mock

from aitracker import config, models


class _Base(unittest.TestCase):
    _KEYS = ("MIX_FILE", "WRAPPER_BIN_DIR", "WRAPPER_CONFIG_ROOT", "MIX_WRAPPER", "MIX_MODELS", "MIX_ROLES",
             "OPENROUTER_SLOTS_FILE", "OPENROUTER_LAUNCHER", "PROJECTS")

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


class TestCore(_Base):
    def test_env_prefix_fixed_table_order(self):
        # picked roles come out in ROLES order whatever order the dict was built in; vars come from the fixed table
        got = models.env_prefix({"reviewer": "or-mid", "main": "claude-opus-5-5", "implementer": "or-high"})
        sets = [a for a in got if "=" in a]
        self.assertEqual(sets, ["ANTHROPIC_MODEL=claude-opus-5-5", "ANTHROPIC_DEFAULT_SONNET_MODEL=or-high",
                                "ANTHROPIC_DEFAULT_FABLE_MODEL=or-mid"])
        self.assertEqual(got[0], "/usr/bin/env")
        for a in got[1:]:                       # nothing but `-u`, a fixed var name, or VAR=id
            self.assertTrue(a == "-u" or a.split("=")[0] in {v for _r, _l, v in models.ROLES}, a)
        # the or-lib table writes the plugin's own knobs, never ANTHROPIC_DEFAULT_{OPUS,SONNET,HAIKU}
        orl = models.env_prefix({"main": "a/b", "opus": "c/d", "implementer": "e/f", "cheap": "g/h"}, kind="or-lib")
        self.assertEqual([a for a in orl if "=" in a],
                         ["OR_START_MODEL=a/b", "OR_MODEL_HIGH=c/d", "OR_MODEL_MID=e/f", "OR_MODEL_SUBAGENT=e/f",
                          "OR_MODEL_LOW=g/h"])
        self.assertNotIn("ANTHROPIC_DEFAULT_SONNET_MODEL", orl)

    def test_env_prefix_unsets_unpicked_role_vars(self):
        # M1: a blank role must mean "the wrapper's default", not whatever the tracker's own env carries
        got = models.env_prefix({"implementer": "or-high"})
        self.assertEqual(got, [models.ENV_BIN, "-u", "ANTHROPIC_MODEL", "-u", "ANTHROPIC_DEFAULT_OPUS_MODEL",
                               "-u", "ANTHROPIC_DEFAULT_FABLE_MODEL", "-u", "ANTHROPIC_DEFAULT_HAIKU_MODEL",
                               "ANTHROPIC_DEFAULT_SONNET_MODEL=or-high"])
        self.assertNotIn("ANTHROPIC_BASE_URL", got)          # a wrapper keeps its own routing
        plain = models.env_prefix({"main": "claude-opus-5-5"}, kind="plain", plain=True)
        for v in models.PLAIN_UNSET:                         # PLAIN = Anthropic direct, whatever the tracker inherited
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
        self.assertEqual(cat["claude-sonnet-5-5"]["sources"], ["builtin", "user"])    # one row, both sources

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
                                                    "roles": {"implementer": "or-high"}})
        self.assertEqual(models.mix_record("s2")["parent"], "s1")
        self.assertIsNone(models.session_mix("nope"))
        with open(config.MIX_FILE) as fh:
            self.assertEqual(len(json.load(fh)["sessions"]), 62)


if __name__ == "__main__":
    unittest.main()
