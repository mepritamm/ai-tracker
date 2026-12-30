"""Model picker gaps: missing recorded wrappers reach GET /api/models (so Recreate can show) and LiteLLM's version is
read from uv's install metadata. Temp dirs only; nothing is executed."""
import os
import unittest
from unittest import mock

from bob import config, models, store
from tests.test_models import MIX_TEXT
from tests.test_models_write import _Create


class TestMissingWrappers(_Create):
    def _rows(self):
        models.discover(refresh=True, wait=True)
        return {w["path"]: w for w in models.api_models()["wrappers"]}

    def test_missing_recorded_and_created_paths_are_emitted_with_recreatable(self):
        self.litellm()
        models.create_wrapper("claude-made")
        made = os.path.join(self.bin, "claude-made")
        os.unlink(made)
        own = os.path.join(self.bin, "claude-own")
        models.record_session("s1", own, {"implementer": "or-high"}, "/repo")
        models.record_session("s2", own, {}, "/repo")                       # de-duplicated
        rows = self._rows()
        self.assertEqual((rows[made]["missing"], rows[made]["recreatable"]), (True, "auto"))
        self.assertEqual((rows[own]["missing"], rows[own]["recreatable"]), (True, "confirm"))
        self.assertEqual(len([w for w in models.api_models()["wrappers"] if w["path"] == own]), 1)
        self.assertEqual(rows[own]["name"], "claude-own")

    def test_existing_path_is_never_emitted_as_missing(self):
        w = self.wrapper("claude-mix", MIX_TEXT)
        models.record_session("s1", w, {}, "/repo")
        models.discover(refresh=True, wait=True)
        rows = [x for x in models.api_models()["wrappers"] if x["path"] == w]
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0].get("missing"))

    def test_unrecreatable_recorded_paths_are_not_offered(self):
        models.record_session("s1", "/elsewhere/claude-x", {}, "/repo")
        self.assertNotIn("/elsewhere/claude-x", self._rows())

    def test_spa_never_offers_missing_as_a_choice(self):
        from tests.test_models_ui import _WEB
        src = open(os.path.join(_WEB, "ext_models.js"), encoding="utf-8").read()
        self.assertEqual(src.count("!w.missing"), 2)          # wrapper select + catalog
        self.assertIn("recreatable", src)
        self.assertIn("confirmRecreate({ recreate: w.path", src)       # the same recreate path as a failed resume
        dlg = open(os.path.join(_WEB, "ext_cr_dialogs.js"), encoding="utf-8").read()
        self.assertIn("w.kind !== 'plain' && !w.missing", dlg)          # Config's default-wrapper select


class TestLitellmVersion(_Create):
    def tool(self, ver="1.110.2", receipt=True):
        t = os.path.join(self.tmp, "uvtools", "litellm")
        os.makedirs(os.path.join(t, "bin"))
        os.makedirs(os.path.join(t, "lib", "python3.12", "site-packages", "litellm-%s.dist-info" % ver))
        if receipt:
            with open(os.path.join(t, "uv-receipt.toml"), "w") as f:
                f.write("[tool]\n")
        real = os.path.join(t, "bin", "litellm")
        with open(real, "w") as f:
            f.write("#!/bin/sh\nexit 0\n")
        os.chmod(real, 0o755)
        os.symlink(real, os.path.join(self.home, ".local", "bin", "litellm"))

    def test_version_read_from_uv_tool_dir(self):
        self.tool()
        self.assertEqual(models.api_models()["litellm"]["version"], "1.110.2")

    def test_unknown_is_null(self):
        self.assertIsNone(models.litellm_status()["version"])          # not installed
        self.litellm()
        self.assertIsNone(models.litellm_status()["version"])          # plain file, no uv receipt
        os.unlink(os.path.join(self.home, ".local", "bin", "litellm"))
        self.tool(receipt=False)
        self.assertIsNone(models.litellm_status()["version"])          # not a uv tool dir


class TestApiErrorTestPath(_Create):
    """P1: the Test job classifies via util.api_error_class and records not_found/guardrail/
    permission outcomes as mix.json probes, keeping the existing UI states and _BLOCKED_SEEN."""

    def _entry(self, path="/w/claude-mix"):
        return {"path": path, "kind": "mix", "config_dir": self.cfg, "port": 4010,
                "aliases": [{"name": "vendor/1"}], "created": True}

    def test_classify_keeps_ui_states_through_the_map(self):
        self.assertEqual(models._classify(200, ""), "ok")
        self.assertEqual(models._classify(400, "no healthy deployments"), "not_aliased")
        self.assertEqual(models._classify(400, "invalid model"), "not_aliased")
        self.assertEqual(models._classify(401, "bad key"), "key_rejected")
        self.assertEqual(models._classify(404, "guardrail not allowed"), "blocked")
        self.assertEqual(models._classify(404, "no such route"), "error")

    def test_real_test_plain_404_writes_not_found_probe(self):
        models._BLOCKED_SEEN.clear()
        entry = self._entry()
        with mock.patch.object(models, "_read_master", return_value="k"), \
             mock.patch.object(models, "_proxy_call", return_value=(404, {"error": {"message": "no such route"}})), \
             mock.patch.object(models, "_test_rows", return_value=[]):
            models._test_real_job(entry, ["vendor/1"])
        probe = (store._load_json(config.MIX_FILE, {}) or {}).get("probes", {}).get(entry["path"], {})
        self.assertEqual(probe.get("vendor/1", {}).get("cls"), "not_found")
        self.assertNotIn("vendor/1", models._BLOCKED_SEEN)   # a plain 404 stays an "error", not a block

    def test_real_test_guardrail_404_still_sets_blocked_and_probes(self):
        models._BLOCKED_SEEN.clear()
        entry = self._entry()
        with mock.patch.object(models, "_read_master", return_value="k"), \
             mock.patch.object(models, "_proxy_call", return_value=(404, {"error": {"message": "guardrail not allowed"}})), \
             mock.patch.object(models, "_test_rows", return_value=[]):
            models._test_real_job(entry, ["vendor/1"])
        self.assertIn("vendor/1", models._BLOCKED_SEEN)
        probe = (store._load_json(config.MIX_FILE, {}) or {}).get("probes", {}).get(entry["path"], {})
        self.assertEqual(probe.get("vendor/1", {}).get("cls"), "guardrail")

    def test_probe_later_success_clears_and_health_off_records_nothing(self):
        entry = self._entry()
        models._record_probe(entry, {"vendor/1": {"state": "error", "cls": "not_found"}})
        d = store._load_json(config.MIX_FILE, {})
        self.assertEqual(d["probes"][entry["path"]]["vendor/1"]["cls"], "not_found")
        models._record_probe(entry, {"vendor/1": {"state": "ok", "cls": "other"}})   # a later success clears
        d = store._load_json(config.MIX_FILE, {})
        self.assertNotIn("vendor/1", d["probes"][entry["path"]])
        with mock.patch.object(config, "model_health", lambda: False):
            models._record_probe(entry, {"vendor/2": {"state": "error", "cls": "permission"}})
        d = store._load_json(config.MIX_FILE, {})
        self.assertNotIn("vendor/2", d["probes"][entry["path"]])


if __name__ == "__main__":
    unittest.main()
