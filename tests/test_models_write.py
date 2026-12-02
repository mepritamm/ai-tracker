"""Model picker writes (aitracker/models.py): S5 alias sync into a fenced yaml block, S6 create/recreate of a managed
wrapper and the background LiteLLM install. Everything runs in temp dirs through the late-bound config paths with
fake wrappers, a fake `uv` and a fake `litellm`; the real ~/.local/bin, ~/.config, uv and litellm are never touched."""
import http.client, json, os, shutil, stat, subprocess, sys, tempfile, textwrap, threading, time, unittest
from unittest import mock

from aitracker import config, models
from tests.test_models import MIX_TEXT, YAML_TEXT, OR_TEXT, _Wrappers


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
        with self.assertRaises(models.ModelError):
            models.sync_aliases(orp)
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


if __name__ == "__main__":
    unittest.main()
