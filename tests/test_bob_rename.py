"""The ai-tracker -> bob rename: env fallback, the state migration, and the CLI re-bake."""
import glob
import hashlib
import json
import os
import re
import socket
import stat
import tempfile
import unittest
from unittest import mock

from bob import config, gateway, models


class EnvFallbackTests(unittest.TestCase):
    def test_bob_wins_then_legacy_then_default(self):
        with mock.patch.dict(os.environ, {"BOB_FOO": "new", "TRACKER_FOO": "old"}, clear=True):
            self.assertEqual(config.env("FOO"), "new")
        with mock.patch.dict(os.environ, {"TRACKER_FOO": "old"}, clear=True):
            self.assertEqual(config.env("FOO"), "old")
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(config.env("FOO"))
            self.assertEqual(config.env("FOO", "default"), "default")

    def test_empty_bob_value_is_still_a_value(self):
        with mock.patch.dict(os.environ, {"BOB_FOO": "", "TRACKER_FOO": "old"}, clear=True):
            self.assertEqual(config.env("FOO"), "")


class MigrateStateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.path.join(self.tmp.name, "aitracker")
        self.new = os.path.join(self.tmp.name, "bob")
        os.makedirs(self.old)
        os.makedirs(self.new)
        with open(os.path.join(self.new, "__init__.py"), "w") as fh:
            fh.write("")               # a package checkout, not the standalone bundle
        self.patches = [
            mock.patch.object(config, "_HERE", self.new),
            mock.patch.object(config, "GATEWAY_SETTINGS_DIR", os.path.join(self.new, "gateway-settings")),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def _write(self, rel, text="x", mode=0o600):
        path = os.path.join(self.old, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)
        os.chmod(path, mode)
        return path

    def test_moves_state_and_preserves_mode(self):
        self._write("config.json", "{}", 0o600)
        self._write("notes.json", "[]", 0o640)
        rows = dict(config.migrate_state())
        self.assertEqual(rows["config.json"], "moved")
        self.assertEqual(rows["notes.json"], "moved")
        dst = os.path.join(self.new, "config.json")
        self.assertTrue(os.path.isfile(dst))
        self.assertEqual(stat.S_IMODE(os.stat(dst).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.new, "notes.json")).st_mode), 0o640)

    def test_never_overwrites_an_existing_destination(self):
        self._write("flags.json", "old")
        with open(os.path.join(self.new, "flags.json"), "w") as fh:
            fh.write("new")
        rows = dict(config.migrate_state())
        self.assertEqual(rows["flags.json"], "kept (destination exists)")
        with open(os.path.join(self.new, "flags.json")) as fh:
            self.assertEqual(fh.read(), "new")
        self.assertTrue(os.path.isfile(os.path.join(self.old, "flags.json")))

    def test_skips_a_symlink_source(self):
        real = self._write("titles.json", "real")
        link = os.path.join(self.old, "seen.json")
        os.symlink(real, link)
        rows = dict(config.migrate_state())
        self.assertEqual(rows["seen.json"], "skipped (not a regular file)")
        self.assertTrue(os.path.islink(link))
        self.assertFalse(os.path.lexists(os.path.join(self.new, "seen.json")))

    def test_gateway_settings_moves_as_a_directory_and_leaves_a_symlink(self):
        self._write(os.path.join("gateway-settings", "claude-mix-abc.json"), "{}", 0o600)
        rows = dict(config.migrate_state())
        self.assertEqual(rows["gateway-settings"], "moved; old path symlinked")
        new_dir = os.path.join(self.new, "gateway-settings")
        old_dir = os.path.join(self.old, "gateway-settings")
        self.assertTrue(os.path.isdir(new_dir))
        self.assertTrue(os.path.islink(old_dir))
        self.assertEqual(os.path.realpath(old_dir), os.path.realpath(new_dir))
        self.assertEqual(
            stat.S_IMODE(os.stat(os.path.join(new_dir, "claude-mix-abc.json")).st_mode), 0o600)

    def test_missing_old_dir_is_a_noop(self):
        import shutil
        shutil.rmtree(self.old)
        self.assertEqual(config.migrate_state(), [])

    def test_gateway_symlink_is_relative_and_repaired(self):
        self._write(os.path.join("gateway-settings", "x.json"), "{}")
        config.migrate_state()
        old_dir = os.path.join(self.old, "gateway-settings")
        self.assertFalse(os.path.isabs(os.readlink(old_dir)))
        os.unlink(old_dir)
        rows = dict(config.migrate_state())
        self.assertEqual(rows["gateway-settings"], "old path symlinked")
        self.assertTrue(os.path.islink(old_dir))
        self.assertEqual(os.path.realpath(old_dir),
                         os.path.realpath(os.path.join(self.new, "gateway-settings")))

    def test_refuses_while_either_port_file_names_a_live_listener(self):
        self._write("flags.json", "{}")
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        self.addCleanup(srv.close)
        port = srv.getsockname()[1]
        self._write("port", str(port))
        self.assertEqual(
            config.migrate_state(),
            [("all", "refused: a Bob server is still running on :%d; stop it first" % port)])
        self.assertTrue(os.path.isfile(os.path.join(self.old, "flags.json")))
        self.assertFalse(os.path.exists(os.path.join(self.new, "flags.json")))

    def test_leaves_the_rebuildable_index_cache(self):
        self._write("index.db", "cache")
        rows = dict(config.migrate_state())
        self.assertNotIn("index.db", rows)
        self.assertTrue(os.path.isfile(os.path.join(self.old, "index.db")))
        self.assertFalse(os.path.exists(os.path.join(self.new, "index.db")))

    def test_bundle_layout_is_a_noop(self):
        dist = os.path.join(self.tmp.name, "dist")
        os.makedirs(dist)
        self._write("config.json", "{}")
        with mock.patch.object(config, "_HERE", dist):
            self.assertEqual(config.migrate_state(), [])
        self.assertTrue(os.path.isfile(os.path.join(self.old, "config.json")))


class UpgradeCreatedTests(unittest.TestCase):
    """F1: the CLI re-bake refuses a hand-edited wrapper and is a no-op when the bytes match."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bin = os.path.join(self.tmp.name, "bin")
        os.makedirs(self.bin)
        self.cfg = os.path.join(self.tmp.name, "config.json")
        with open(self.cfg, "w") as fh:
            json.dump({"OPENROUTER_API_KEY": "sk-or-test-0123456789abcdef"}, fh)
        self.mix = os.path.join(self.tmp.name, "mix.json")
        for name, value in (("MIX_FILE", self.mix), ("CONFIG_FILE", self.cfg),
                            ("WRAPPER_BIN_DIR", self.bin)):
            p = mock.patch.object(config, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.path = os.path.join(self.bin, "claude-test")
        data = models._render_wrapper("claude-test", 4010, gateway.or_key_cmd())
        with open(self.path, "w") as fh:
            fh.write(data)
        os.chmod(self.path, 0o755)
        with open(self.mix, "w") as fh:
            json.dump({"created": {self.path: {
                "port": 4010, "template": models.TEMPLATE_VERSION,
                "sha256": hashlib.sha256(data.encode()).hexdigest()}}}, fh)

    def test_edited_wrapper_is_refused(self):
        with open(self.path, "a") as fh:
            fh.write("\n# hand edit\n")
        row = [r for r in models._upgrade_created() if r["path"] == self.path][0]
        self.assertFalse(row["ok"])
        self.assertIn("edited", row["error"])
        with open(self.path) as fh:
            self.assertIn("# hand edit", fh.read())

    def test_rebake_uses_current_config_and_skips_unchanged(self):
        new_cfg = os.path.join(self.tmp.name, "bob", "config.json")
        os.makedirs(os.path.dirname(new_cfg))
        with open(new_cfg, "w") as fh:
            json.dump({"OPENROUTER_API_KEY": "sk-or-test-0123456789abcdef"}, fh)
        with mock.patch.object(config, "CONFIG_FILE", new_cfg):
            rows = models._upgrade_created()
        self.assertTrue(rows[0]["ok"], rows)
        with open(self.path) as fh:
            self.assertIn(new_cfg, fh.read())
        os.utime(self.path, (1000, 1000))
        with mock.patch.object(config, "CONFIG_FILE", new_cfg):
            rows = models._upgrade_created()
        self.assertTrue(rows[0]["ok"], rows)
        self.assertEqual(int(os.stat(self.path).st_mtime), 1000)


if __name__ == "__main__":
    unittest.main()


class VisibleNameGuardTests(unittest.TestCase):
    """User-visible text says Bob: no bare old name (whole word, any case)."""
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    BARE = re.compile(r"(?<![\w-])tracker(?![\w-])", re.I)
    # Kept on purpose (reports/bob-visible-name-sweep.md "Kept"): stored
    # localStorage keys, the quoted palette id `tracker`, a DOM event name. Hyphen- or
    # underscore-joined names (ai-tracker, tracker-next, TRACKER_*,
    # .ai-tracker.bak) never match BARE.
    KEPT = re.compile(
        r"(?<![\w-])tracker(?:\.(?:uiState|theme|palette|ui|rail|next)\b"
        r"|/classic\b|:session-error\b)|(?<=['\"`])tracker(?=['\"`])", re.I)
    STR = re.compile(r'"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|`(?:\\.|[^`\\])*`')

    def _bad(self, text):
        return bool(self.BARE.search(self.KEPT.sub("", text)))

    def _js_hits(self, path):
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"),
                      text, flags=re.S)
        for n, line in enumerate(text.split("\n"), 1):
            if line.lstrip().startswith("//"):
                continue
            for m in self.STR.finditer(line):
                if self._bad(m.group(0)):
                    yield "%s:%d %s" % (os.path.relpath(path, self.ROOT), n,
                                        m.group(0)[:80])

    def _line_hits(self, path, skip_section=None):
        with open(path, encoding="utf-8") as fh:
            lines = fh.read().split("\n")
        inside = False
        for n, line in enumerate(lines, 1):
            if skip_section and line.startswith("#"):
                inside = line.strip() == skip_section
            if inside:
                continue
            if self._bad(line):
                yield "%s:%d %s" % (os.path.relpath(path, self.ROOT), n,
                                    line.strip()[:80])

    def hits(self):
        out = []
        for path in sorted(glob.glob(os.path.join(self.ROOT, "bob", "web", "*.js"))):
            out.extend(self._js_hits(path))
        for rel in ("bob/web/index.html", "bob/help_content.py"):
            out.extend(self._line_hits(os.path.join(self.ROOT, rel)))
        out.extend(self._line_hits(os.path.join(self.ROOT, "README.md"),
                                   skip_section="### Upgrading from ai-tracker"))
        return out

    def test_no_bare_old_name_in_user_visible_text(self):
        self.assertEqual(self.hits(), [])

    def test_guard_catches_a_bare_mention(self):
        self.assertTrue(self._bad('" · tracker"'))
        self.assertTrue(self._bad("open the Tracker"))
        for kept in ("'tracker'", "tracker.theme", "ai-tracker", "TRACKER_AUTH",
                     "tracker-next", ".ai-tracker.bak", "tracker/classic"):
            self.assertFalse(self._bad(kept), kept)
