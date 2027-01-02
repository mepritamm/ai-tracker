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


class TestResolutionSeamGaps(_Create):
    """P2: the resolution seam heals a broken pick to a same-source fallback, blocks a saved unroutable pick, and
    keeps _default_launch/launch_argv/respawn_cmd working through it."""

    MIX_YAML = """model_list:
  - model_name: claude-opus-5-5
    litellm_params: { model: anthropic/claude-opus-5-5 }
  - model_name: "anthropic/*"
    litellm_params: { model: "anthropic/*" }
  - model_name: vendor/1
    litellm_params: { model: anthropic/vendor/1, api_base: https://us.openrouter.ai/api, api_key: os.environ/OPENROUTER_API_KEY }
  - model_name: vendor/2
    litellm_params: { model: anthropic/vendor/2, api_base: https://us.openrouter.ai/api, api_key: os.environ/OPENROUTER_API_KEY }
  - model_name: vendor/3
    litellm_params: { model: anthropic/vendor/3, api_base: https://us.openrouter.ai/api, api_key: os.environ/OPENROUTER_API_KEY }
  - model_name: vendor/4
    litellm_params: { model: anthropic/vendor/4, api_base: https://us.openrouter.ai/api, api_key: os.environ/OPENROUTER_API_KEY }
litellm_settings:
  drop_params: true
"""

    def setUp(self):
        super().setUp()
        models._MODEL_HEALTH_MEMO[0] = None
        self.addCleanup(lambda: models._MODEL_HEALTH_MEMO.__setitem__(0, None))
        self._w = self.wrapper("claude-mix", MIX_TEXT)
        d = os.path.join(self.cfg, "claude-mix")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "litellm.yaml"), "w") as f:
            f.write(self.MIX_YAML)
        models.discover(refresh=True, wait=True)
        tiers = mock.patch("bob.accounts.openrouter_tiers",            # a fallback must be of the role's tier
                           return_value={"vendor/%d" % n: "sonnet" for n in range(1, 10)})
        tiers.start()
        self.addCleanup(tiers.stop)

    def _entry(self):
        return models.wrapper_entry(self._w)

    def _rollup(self, rows_by_model, wrapper=None):
        now = models.time.time()

        def row(mid, cls):
            return {"t": now, "model": mid, "status": 404 if cls == "not_found" else 400, "cls": cls, "sids": ["errs"]}
        # an error counts only for the wrapper its session was launched on
        models.store._update_json(config.MIX_FILE, lambda d: d.setdefault("sessions", {}).update(
            errs={"wrapper": wrapper or self._w, "roles": {}}))
        body = {mid: [row(mid, cls) for cls in clss] for mid, clss in rows_by_model.items()}
        return body, now

    def _health_stubs(self, rows_by_model, prices=None, wrapper=None):
        import contextlib
        patchers = [
            mock.patch.object(models, "_apierr_rollup", return_value=self._rollup(rows_by_model, wrapper)),
            mock.patch.object(models, "proxy_check_result", return_value=None),
        ]
        if prices is not None:
            from bob import accounts
            patchers.append(mock.patch.object(accounts, "openrouter_prices", return_value=prices))
        stack = contextlib.ExitStack()
        for p in patchers:
            p.start()
            stack.callback(p.stop)
        return stack

    def test_two_not_found_rows_make_a_pick_unroutable_via_resolve_roles(self):
        entry = self._entry()
        with self._health_stubs({"vendor/1": ["not_found", "not_found"], "vendor/2": ["not_found"]},
                                 prices={"vendor/3": (30, 10), "vendor/4": (10, 10)}):
            res = models.resolve_roles(entry, {"implementer": "vendor/1"})
        row = res.rows[0]
        self.assertEqual(row["state"], "unroutable")
        self.assertEqual(res.roles, {"implementer": "vendor/4"})
        self.assertEqual(row["fallback"], "vendor/4")            # the cheaper of the two remaining healthy ids

    def test_resume_runs_an_unroutable_pick_on_a_same_source_fallback(self):
        entry = self._entry()
        rec = {"wrapper": entry["path"], "roles": {"implementer": "vendor/1"}}
        with self._health_stubs({"vendor/1": ["not_found", "not_found"], "vendor/2": ["not_found"]},
                                prices={"vendor/3": (30, 10), "vendor/4": (10, 10)}):
            argv = models._resume_argv("s1", entry, rec)
        self.assertIn("ANTHROPIC_DEFAULT_SONNET_MODEL=vendor/4", argv)        # same-source (openrouter) fallback
        (n,) = argv.notices
        self.assertEqual((n["picked"], n["used"], n["saved_in"]), ("vendor/1", "vendor/4", "session"))
        self.assertIn("unroutable", n["reason"])

    def test_default_launch_returns_three_values_and_never_drops_to_plain(self):
        entry = self._entry()
        config.MIX_WRAPPER, config.MIX_ROLES = entry["path"], "implementer=vendor/3"
        with self._health_stubs({}):
            wrapper, roles, notices = models._default_launch()
        self.assertEqual(wrapper, entry["path"])
        self.assertEqual(roles, {"implementer": "vendor/3"})
        self.assertEqual(notices, [])

    def test_default_launch_heals_a_removed_default_with_notice(self):
        entry = self._entry()
        config.MIX_WRAPPER, config.MIX_ROLES = entry["path"], "implementer=vendor/1"
        # vendor/1 is removed from the key: the catalog marks it blocked, so resolve_roles heals it with a notice.
        cat = [{"id": "vendor/1", "provider": "openrouter", "blocked": True, "blocked_reason": "removed"},
               {"id": "vendor/2", "provider": "openrouter", "blocked": False},
               {"id": "vendor/3", "provider": "openrouter", "blocked": False},
               {"id": "vendor/4", "provider": "openrouter", "blocked": False}]
        with mock.patch.object(models, "catalog", return_value=cat), \
             mock.patch.object(models, "fallback_for", return_value="vendor/4"), \
             self._health_stubs({}):
            argv, _sid, mix = models.launch_argv({})
        self.assertIn("ANTHROPIC_DEFAULT_SONNET_MODEL=vendor/4", argv)    # healed to a same-source fallback
        self.assertEqual(mix["roles"], {"implementer": "vendor/1"})        # the record keeps the pick
        self.assertTrue(mix["notices"])                                    # and a notice says why

    def test_default_launch_notices_an_unservable_default(self):
        entry = self._entry()
        config.MIX_WRAPPER, config.MIX_ROLES = entry["path"], "implementer=vendor/9"
        with self._health_stubs({}):
            wrapper, roles, notices = models._default_launch()
        self.assertEqual(wrapper, entry["path"])
        self.assertEqual(roles, {})                                    # the unservable default is dropped
        self.assertTrue(notices)                                       # but a notice names the role and id

    def test_launch_argv_with_a_broken_default_returns_notices_not_an_error(self):
        entry = self._entry()
        config.MIX_WRAPPER, config.MIX_ROLES = entry["path"], "implementer=vendor/1"
        with self._health_stubs({"vendor/1": ["not_found", "not_found"], "vendor/2": ["not_found"]},
                                prices={"vendor/3": (30, 10), "vendor/4": (10, 10)}):
            out = models.launch_argv({})
        argv, sid, mix = out
        self.assertIn("ANTHROPIC_DEFAULT_SONNET_MODEL=vendor/4", argv)
        self.assertTrue(mix.get("notices"))                      # healed, so the pane can say why

    def test_fallback_skips_a_once_bad_candidate_and_picks_the_cheaper(self):
        entry = self._entry()
        prices = {"vendor/3": (30, 10), "vendor/4": (10, 10)}
        # vendor/2 has ONE recent not_found -> ineligible; vendor/3/vendor/4 healthy; vendor/4 is cheaper.
        with self._health_stubs({"vendor/1": ["not_found", "not_found"],
                                 "vendor/2": ["not_found"]}, prices=prices):
            fb = models.fallback_for(entry, "implementer", "vendor/1", {c["id"]: c for c in models.catalog(models._cached())})
        self.assertEqual(fb, "vendor/4")

    def test_respawn_cmd_uses_the_fallback_and_empties_with_none(self):
        e = {"path": "/w/claude-mix", "kind": "mix", "name": "claude-mix", "port": 4010, "config_dir": self.cfg,
             "pickable": list(models.ROLE_IDS), "role_defaults": {"implementer": "vendor/1"},
             "aliases": [{"name": "vendor/1", "upstream": "vendor/1", "provider": "openrouter", "has_key": True, "route": "openrouter"},
                         {"name": "vendor/4", "upstream": "vendor/4", "provider": "openrouter", "has_key": True, "route": "openrouter"}],
             "catch_all": {"name": "anthropic/*", "provider": "anthropic", "has_key": False, "route": "claude"}}
        with mock.patch.object(models, "_cached", return_value=[e]):
            with self._health_stubs({"vendor/1": ["not_found", "not_found"]}, wrapper=e["path"]):
                cmd = models.respawn_cmd(e, "deadbeef", "/cwd")
        self.assertIn("ANTHROPIC_DEFAULT_SONNET_MODEL=vendor/4", cmd)
        # no healthy fallback -> no command
        e2 = dict(e, aliases=[a for a in e["aliases"] if a["name"] == "vendor/1"])
        with mock.patch.object(models, "_cached", return_value=[e2]):
            with self._health_stubs({"vendor/1": ["not_found", "not_found"]}, wrapper=e["path"]):
                self.assertEqual(models.respawn_cmd(e2, "deadbeef", "/cwd"), "")


class TestLiveProxyCheck(_Create):
    """P2 decision 9 / E5: the asynchronous proxy check and the live verdict in resolve_roles."""

    YAML = """model_list:
  - model_name: claude-opus-5-5
    litellm_params: { model: anthropic/claude-opus-5-5 }
  - model_name: "anthropic/*"
    litellm_params: { model: "anthropic/*" }
  - model_name: anthropic/claude-opus-5.5
    litellm_params: { model: anthropic/anthropic/claude-opus-5.5, api_base: https://us.openrouter.ai/api, api_key: os.environ/OPENROUTER_API_KEY }
  - model_name: vendor/1
    litellm_params: { model: anthropic/vendor/1, api_base: https://us.openrouter.ai/api, api_key: os.environ/OPENROUTER_API_KEY }
litellm_settings:
  drop_params: true
"""

    def setUp(self):
        super().setUp()
        models._MODEL_HEALTH_MEMO[0] = None
        models._PROXY_CHECK.clear()
        models._PROXY_LAST.clear()
        self.addCleanup(models._PROXY_CHECK.clear)
        self.addCleanup(models._PROXY_LAST.clear)
        w = self.wrapper("claude-mix", MIX_TEXT)
        d = os.path.join(self.cfg, "claude-mix")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "litellm.yaml"), "w") as f:
            f.write(self.YAML)
        models.discover(refresh=True, wait=True)
        self._w = w
        tiers = mock.patch("bob.accounts.openrouter_tiers", return_value={"vendor/1": "opus"})
        tiers.start()
        self.addCleanup(tiers.stop)

    def _entry(self):
        return models.wrapper_entry(self._w)

    def test_start_then_result_returns_the_completed_50ms_check(self):
        import time
        entry = self._entry()

        def slow_call(port, method, path, master, body=None, timeout=0):
            time.sleep(0.05)
            return 200, {"data": [{"id": "vendor/1"}]}
        with mock.patch.object(models, "proxy_status", return_value={"running": True, "started_at": 1.0, "aliases_pending": False}), \
             mock.patch.object(models, "_proxy_call", side_effect=slow_call):
            self.assertTrue(models.proxy_check_start(entry))
            out = models.proxy_check_result(entry, wait=2.0)
        self.assertEqual(out["state"], "ok")
        self.assertEqual(out["ids"], {"vendor/1"})

    def test_two_concurrent_readers_run_one_proxy_call(self):
        import threading, time
        entry = self._entry()
        calls = []

        def slow_call(port, method, path, master, body=None, timeout=0):
            calls.append(1)
            time.sleep(0.1)
            return 200, {"data": [{"id": "vendor/1"}]}
        results = []
        with mock.patch.object(models, "proxy_status", return_value={"running": True, "started_at": 1.0, "aliases_pending": False}), \
             mock.patch.object(models, "_proxy_call", side_effect=slow_call):
            ths = [threading.Thread(target=lambda: results.append(models.proxy_check_result(entry, wait=2.0)))
                   for _ in range(2)]
            for t in ths:
                t.start()
            for t in ths:
                t.join()
        self.assertEqual(len(calls), 1)
        self.assertTrue(all(r and r["state"] == "ok" for r in results))

    def _live(self, ids):
        return {"state": "ok", "at": 1.0, "ids": set(ids), "started_at": 1.0}

    def test_missing_fenced_name_is_proxy_stale_and_falls_back(self):
        entry = self._entry()
        with mock.patch.object(models, "proxy_status", return_value={"running": True, "started_at": 1.0, "aliases_pending": False}):
            res = models.resolve_roles(entry, {"opus": "anthropic/claude-opus-5.5"}, live=self._live({"vendor/1"}))
        row = res.rows[0]
        self.assertEqual(row["state"], "proxy_stale")
        self.assertEqual(row["effective"], "vendor/1")           # same-tier, same-source fallback
        self.assertEqual(row["heal"], "vendor/1")

    def test_fenced_name_present_is_not_proxy_stale(self):
        entry = self._entry()
        with mock.patch.object(models, "proxy_status", return_value={"running": True, "started_at": 1.0, "aliases_pending": False}):
            res = models.resolve_roles(entry, {"opus": "anthropic/claude-opus-5.5"},
                                       live=self._live({"anthropic/claude-opus-5.5"}))
        self.assertEqual(res.rows[0]["state"], "ok")

    def test_catch_all_only_id_gets_no_live_verdict(self):
        entry = self._entry()
        with mock.patch.object(models, "proxy_status", return_value={"running": True, "started_at": 1.0, "aliases_pending": False}):
            res = models.resolve_roles(entry, {"main": "claude-opus-5-6"}, live=self._live({"vendor/1"}))
        self.assertEqual(res.rows[0]["state"], "ok")             # routed by the catch-all, so never judged against live ids

    def test_aliases_pending_or_failed_change_nothing(self):
        entry = self._entry()
        with mock.patch.object(models, "proxy_status", return_value={"running": True, "started_at": 1.0, "aliases_pending": True}):
            res = models.resolve_roles(entry, {"opus": "anthropic/claude-opus-5.5"}, live=self._live({"vendor/1"}))
        self.assertEqual(res.rows[0]["state"], "ok")
        with mock.patch.object(models, "proxy_status", return_value={"running": True, "started_at": 1.0, "aliases_pending": False}):
            res = models.resolve_roles(entry, {"opus": "anthropic/claude-opus-5.5"},
                                       live={"state": "down", "at": 1.0, "ids": None, "started_at": 1.0})
        self.assertEqual(res.rows[0]["state"], "ok")             # a down/failed check changes nothing

    def test_api_models_never_calls_proxy_call(self):
        with mock.patch.object(models, "_proxy_call") as pc:
            models.api_models()
        pc.assert_not_called()

    def test_proxy_check_status_refuses_bad_wrapper_and_returns_no_ids(self):
        with self.assertRaises(models.ModelError):
            models.proxy_check_status("not/a/scanned/path")
        with mock.patch.object(models, "proxy_check_start", return_value=True):
            body = models.proxy_check_status(self._w)
        self.assertIn("state", body)
        self.assertNotIn("ids", body)                            # the route never returns the id set


if __name__ == "__main__":
    unittest.main()
