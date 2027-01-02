"""Gateway settings survive Claude's daemon re-exec without putting keys in argv."""
import json
import os
import re
import shlex
import stat
import subprocess
import unittest
from unittest import mock

from bob import config, gateway, models, term_gate, registry, term_launch
from tests.test_models import _Base, MIX_TEXT, record_argv


class BackgroundGateway(_Base):
    def setUp(self):
        super().setUp()
        for name in ("GATEWAY_SETTINGS_DIR", "AUTO_MODE_TRUST_FILE"):
            old = getattr(config, name)
            self.addCleanup(setattr, config, name, old)
        config.GATEWAY_SETTINGS_DIR = os.path.join(self.tmp, "gateway-settings")
        config.AUTO_MODE_TRUST_FILE = os.path.join(self.tmp, "trust.json")
        self.path = os.path.join(self.bin, "claude-mix")
        self.cdir = os.path.join(self.cfg, "claude-mix")
        os.mkdir(self.cdir)
        self.master = os.path.join(self.cdir, "master.key")
        with open(self.master, "w") as f:
            f.write("sk-FIXTURE-MASTER")
        self.text = MIX_TEXT.replace('ANTHROPIC_MODEL="${ANTHROPIC_MODEL:-claude-opus-5-5}"',
                                     'CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS="${CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS:-1}" \\\n  ANTHROPIC_MODEL="${ANTHROPIC_MODEL:-claude-opus-5-5}"')
        self.write_wrapper(self.text)
        self.entry = models.wrapper_entry(self.path)
        self.assertEqual(self.entry["kind"], "mix")

    def write_wrapper(self, text):
        with open(self.path, "w") as f:
            f.write(text)
        os.chmod(self.path, 0o755)

    def launch(self):
        with mock.patch.object(models, "resolve_pick", return_value=models.Pick(self.entry, {}, {}, [])):
            return models.launch_argv({"wrapper": self.path, "roles": {}})[0]

    def settings(self, argv):
        self.assertEqual(argv.count("--settings"), 1)
        value = argv[argv.index("--settings") + 1]
        self.assertTrue(value.startswith(config.GATEWAY_SETTINGS_DIR + os.sep))
        self.assertNotIn("sk-FIXTURE-MASTER", repr(argv))
        return value

    def test_mix_launch_passes_settings_file_path(self):
        path = self.settings(self.launch())
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(config.GATEWAY_SETTINGS_DIR).st_mode), 0o700)
        with open(path) as f:
            data = json.load(f)
        self.assertEqual(data["env"]["ANTHROPIC_BASE_URL"], "http://127.0.0.1:4010")
        self.assertEqual(data["env"]["ANTHROPIC_CUSTOM_HEADERS"], "x-litellm-api-key: Bearer sk-FIXTURE-MASTER")
        self.assertEqual(data["autoMode"]["environment"][0], "$defaults")
        self.assertEqual(data["env"]["CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS"], "1")

    def test_template3_wrapper_not_own_settings_and_gets_bob_file(self):
        self.write_wrapper(models._render_wrapper("claude-mix", 4010, "true"))
        self.entry = models.wrapper_entry(self.path)
        self.assertEqual(self.entry["kind"], "mix")
        self.assertFalse(self.entry["own_settings"])
        self.assertFalse(models.passes_own_settings(self.path))
        self.assertEqual(self.entry["bg_parity"], "wrapper")
        self.settings(self.launch())

    def test_template2_created_wrapper_gets_file(self):
        self.write_wrapper(models._render_wrapper("claude-mix", 4010, "true").replace(models.GATEWAY_SNIPPET, "").replace('${GWARGS[@]+"${GWARGS[@]}"} ', ""))
        self.entry = models.wrapper_entry(self.path)
        self.settings(self.launch())

    def test_resume_argv_and_resume_argv_for_use_path(self):
        models.record_session("abc", self.path, {}, self.tmp)
        self.settings(models._resume_argv("abc", self.entry, models.mix_record("abc")))
        self.settings(record_argv("abc"))
        with open(config.MIX_FILE) as f:
            self.assertNotIn("sk-FIXTURE-MASTER", f.read())

    def test_route_resolved_mix_resume_uses_path(self):
        info = {"path": self.path, "source": "route"}
        with mock.patch.object(models, "wrapper_for", return_value=info):
            self.settings(models.resume_plan("abc")[0])

    def test_own_settings_without_sentinel_gets_none(self):
        self.write_wrapper(self.text.replace('claude "$@"', 'claude --settings other.json "$@"'))
        self.entry = models.wrapper_entry(self.path)
        self.assertTrue(self.entry["own_settings"])
        self.assertNotIn("--settings", self.launch())
        self.assertFalse(os.path.exists(models.gateway_settings_file(self.entry)))

    def test_first_launch_template3_without_master_passes_no_settings(self):
        self.write_wrapper(models._render_wrapper("claude-mix", 4010, "true"))
        self.entry = models.wrapper_entry(self.path)
        os.unlink(self.master)
        self.assertNotIn("--settings", self.launch())
        self.assertNotIn("--settings", models._resume_argv("abc", self.entry, None))
        models.record_session("abc", self.path, {}, self.tmp)
        self.assertNotIn("--settings", record_argv("abc"))

    def test_missing_master_key_creates_no_dir(self):
        os.unlink(self.master)
        self.assertIsNone(models.gateway_settings_path(self.entry))
        self.assertFalse(os.path.exists(config.GATEWAY_SETTINGS_DIR))

    def test_missing_master_key_falls_back_inline(self):
        os.unlink(self.master)
        argv = self.launch()
        self.assertEqual(json.loads(argv[argv.index("--settings") + 1]), gateway.auto_mode_dict())

    def test_write_only_on_change_and_memo(self):
        path = self.settings(self.launch())
        st = os.stat(path)
        with mock.patch.object(models, "_read_master", side_effect=AssertionError("memo missed")):
            self.assertEqual(models.gateway_settings_path(self.entry), path)
        self.assertEqual((st.st_ino, st.st_mtime_ns), (os.stat(path).st_ino, os.stat(path).st_mtime_ns))
        with open(self.master, "w") as f:
            f.write("sk-ROTATED-KEY")
        self.assertEqual(models.gateway_settings_path(self.entry), path)
        with open(path) as f:
            self.assertTrue(json.load(f)["env"]["ANTHROPIC_CUSTOM_HEADERS"].endswith("sk-ROTATED-KEY"))
        self.assertNotEqual(st.st_ino, os.stat(path).st_ino)
        with open(config.AUTO_MODE_TRUST_FILE, "w") as f:
            json.dump(["trusted fixture"], f)
        self.assertEqual(models.gateway_settings_path(self.entry), path)
        with open(path) as f:
            self.assertIn("trusted fixture", json.load(f)["autoMode"]["environment"])

    def test_refuses_symlinked_file_and_dir(self):
        os.mkdir(config.GATEWAY_SETTINGS_DIR)
        path = models.gateway_settings_file(self.entry)
        os.symlink(self.master, path)
        self.assertIsNone(models.gateway_settings_path(self.entry))
        os.unlink(path)
        os.rmdir(config.GATEWAY_SETTINGS_DIR)
        os.symlink(self.cdir, config.GATEWAY_SETTINGS_DIR)
        self.assertIsNone(models.gateway_settings_path(self.entry))

    def test_betas_follow_wrapper_default(self):
        self.entry["betas_default"] = "0"
        with open(models.gateway_settings_path(self.entry)) as f:
            self.assertEqual(json.load(f)["env"]["CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS"], "0")
        self.entry["betas_default"] = None
        with open(models.gateway_settings_path(self.entry)) as f:
            self.assertNotIn("CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS", json.load(f)["env"])

    def test_plain_launch_and_resume_have_no_settings(self):
        entry = models.plain_entry()
        with mock.patch.object(models, "validate", return_value=(entry, {})):
            self.assertNotIn("--settings", models.launch_argv({"wrapper": "claude", "roles": {}})[0])
        self.assertNotIn("--settings", models._resume_argv("abc", entry, None))

    def test_or_lib_trust_json_byte_identical(self):
        expected = '{"autoMode":{"environment":["$defaults","Trusted internal domains: us.openrouter.ai, openrouter.ai (the LLM gateway this session runs through)"]}}'
        self.assertEqual(gateway.auto_mode_settings(), expected)
        self.assertEqual(gateway.add_session_flags(["wrapper"], True, False)[-1], expected)

    def test_gateway_snippet_bash32(self):
        env = dict(os.environ, D=self.cdir, PORT="4010")
        script = 'set -euo pipefail\n' + models.GATEWAY_SNIPPET + '\nprintf "%s\\n" ${GWARGS[@]+"${GWARGS[@]}"}\n'
        p = subprocess.run(["/bin/bash", "-c", script], env=env, capture_output=True, text=True, check=True)
        path = os.path.join(self.cdir, "gateway-settings.json")
        self.assertEqual(p.stdout.splitlines(), ["--settings", path])
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with open(path) as f:
            self.assertEqual(json.load(f)["env"]["ANTHROPIC_BASE_URL"], "http://127.0.0.1:4010")
        os.unlink(path)
        p = subprocess.run(["/bin/bash", "-c", script, "dummy", "--settings", "x"], env=env, capture_output=True, text=True, check=True)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(p.stdout.strip(), "")
        # Simulate a failed settings write without depending on privileges or disk state.
        failed = 'printf() { return 1; }\n' + models.GATEWAY_SNIPPET + '\nbuiltin printf "reached:%s\\n" "${#GWARGS[@]}"\n'
        p = subprocess.run(["/bin/bash", "-c", 'set -euo pipefail\n' + failed], env=env, capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stdout), (0, "reached:0\n"))
        self.assertFalse(os.path.exists(path))
        # Even cleanup failure cannot terminate the launcher under set -e.
        failed_cleanup = failed.replace('printf() { return 1; }', 'printf() { return 1; }\nrm() { return 1; }')
        p = subprocess.run(["/bin/bash", "-c", 'set -euo pipefail\n' + failed_cleanup], env=env, capture_output=True, text=True)
        self.assertEqual((p.returncode, p.stdout), (0, "reached:0\n"))
        subprocess.run(["/bin/bash", "-n"], input=models._render_wrapper("claude-mix", 4010, "true"), text=True, check=True)

    def test_wrapper_for_settings_path_matches_both_files(self):
        with mock.patch.object(models, "discover", return_value=[self.entry]):
            self.assertEqual(models.wrapper_for_settings_path(models.gateway_settings_file(self.entry)), self.entry)
            self.assertEqual(models.wrapper_for_settings_path(os.path.join(self.cdir, "gateway-settings.json")), self.entry)
            self.assertIsNone(models.wrapper_for_settings_path("/other/path.json"))

    def test_respawn_cmd_shape_and_short_validation(self):
        cmd = models.respawn_cmd(self.entry, "abcd", self.tmp)
        self.assertEqual(shlex.split(cmd)[-3:], [self.path, "respawn", "abcd"])
        self.assertEqual(models.respawn_cmd(self.entry, "abcd; rm", self.tmp), "")

    def test_registry_external_and_automated_resume_use_path_not_key(self):
        info = {"path": self.path, "source": "route"}
        with mock.patch.object(models, "wrapper_for", return_value=info):
            argv = term_gate.resume_argv("abc")
            path = self.settings(argv)
            self.assertIn(path, registry.resume_cmd("abc", None))
            script = term_launch.build_script(self.tmp, "abc", "resume", "Terminal", resume_argv=argv)
            self.assertIn(path, script)
            self.assertNotIn("sk-FIXTURE-MASTER", script)

    def test_template_version_3_and_upgrade_adds_snippet(self):
        old = models._render_wrapper("claude-mix", 4010, "true").replace(models.GATEWAY_SNIPPET, "").replace('${GWARGS[@]+"${GWARGS[@]}"} ', "")
        self.write_wrapper(old)
        with open(config.MIX_FILE, "w") as f:
            json.dump({"created": {self.path: {"port": 4010, "template": 2}}}, f)
        for name in ("litellm.yaml", "hooks.py"):
            with open(os.path.join(self.cdir, name), "w") as f:
                f.write("unchanged")
        with mock.patch.object(gateway, "or_key_cmd", return_value="true"), \
             mock.patch.object(models, "discover", return_value=[]), \
             mock.patch.object(models, "auto_sync_one", return_value={}):
            models.upgrade_wrapper(self.path)
        with open(self.path) as f:
            self.assertIn(models.GATEWAY_SNIPPET, f.read())
        with open(self.path + ".ai-tracker.bak") as f:
            self.assertEqual(f.read(), old)
        for name in ("litellm.yaml", "hooks.py"):
            with open(os.path.join(self.cdir, name)) as f:
                self.assertEqual(f.read(), "unchanged")
        with open(self.master) as f:
            self.assertEqual(f.read(), "sk-FIXTURE-MASTER")
        self.assertEqual(models.TEMPLATE_VERSION, 3)

    def test_models_listing_bg_parity_and_snippet(self):
        with mock.patch.object(models, "discover", return_value=[self.entry]), \
             mock.patch.object(models, "proxy_status", return_value={}), \
             mock.patch.object(models, "live_count", return_value=0):
            rows = models.api_models()["wrappers"]
        row = next(w for w in rows if w["path"] == self.path)
        self.assertEqual(row["bg_parity"], "tracker")
        self.assertEqual(row["bg_parity_snippet"], models.GATEWAY_SNIPPET_FOR_USER)

    def test_created_wrapper_listing_has_no_manual_snippet(self):
        self.entry["created"] = True
        with mock.patch.object(models, "discover", return_value=[self.entry]), \
             mock.patch.object(models, "proxy_status", return_value={}), \
             mock.patch.object(models, "live_count", return_value=0):
            row = next(w for w in models.api_models()["wrappers"] if w["path"] == self.path)
        self.assertEqual(row["bg_parity"], "tracker")
        self.assertNotIn("bg_parity_snippet", row)

    def test_readme_snippet_matches_constant(self):
        root = os.path.dirname(os.path.dirname(__file__))
        with open(os.path.join(root, "README.md")) as f:
            section = f.read().split("## Background sessions on LiteLLM wrappers", 1)[1]
        snippet = re.search(r"```bash\n(.*?)\n```", section, re.S).group(1)
        self.assertEqual(snippet, models.GATEWAY_SNIPPET)


if __name__ == "__main__":
    unittest.main()
