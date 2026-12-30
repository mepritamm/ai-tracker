"""The ai-tracker -> bob rename: env fallback, the state migration, and the CLI re-bake."""
import ast
import glob
import hashlib
import io
import json
import os
import re
import socket
import stat
import subprocess
import sys
import tempfile
import tokenize
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:                       # direct `python3 tests/test_bob_rename.py`
    sys.path.insert(0, ROOT)                   # must test this checkout, not an installed bob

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


class VisibleNameGuardTests(unittest.TestCase):
    """User-visible text says Bob: no bare old name (whole word, any case).

    The whole text of bob/web/** is scanned (comments included — they ship in the
    served page), plus the server-built pages, Python string literals (docstrings
    excluded), help_content.py, README outside its Upgrading section, and the
    tracked skills. Kept forms are exact literals in ALLOW, each with a reason.
    """
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    BARE = re.compile(r"(?<![\w-])tracker(?![\w-])", re.I)
    SKILLS = ("bob-gap", "bob-push", "bob-add-contributor", "fix-flags")
    ALLOW = [
        # Stored browser keys / DOM contracts — renaming loses user state.
        ("tracker.uiState", "localStorage key: the whole UI state"),
        ("tracker.theme", "localStorage key read by the pre-paint head script"),
        ("tracker.palette", "localStorage key: the palette id"),
        ("tracker.ui", "legacy localStorage key, read once for migration"),
        ("tracker.rail.mode", "localStorage key: the session rail mode"),
        ("tracker.rail", "legacy rail key read for migration"),
        ("tracker.next.seen", "localStorage first-run flag"),
        ("tracker:session-error", "DOM CustomEvent name (internal contract)"),
        # The palette id `tracker` (display name Bob) — exact contexts only.
        ('id = "tracker"', "palette id default (ui.js)"),
        ('id === "tracker"', "palette id comparison (ui.js)"),
        ('return id || "tracker"', "palette id fallback (ui.js)"),
        ('{ id: "tracker", name: "Bob"', "palette id/name pair (ui.js)"),
        ("paletteApi.current() : 'tracker'", "palette id fallback (ext_cr_dialogs.js)"),
        ("p!=='tracker'", "pre-paint palette id comparison (index.html)"),
        ("`tracker` is the default", "palette id comment (ext_cr_dialogs.js)"),
        ('bg_parity === "tracker"', "server enum value, never shown (ext_models.js)"),
        # Terminal sequence tracker — a different meaning, not the app.
        ("seq tracker", "terminal sequence tracker, not the app"),
        ("stops the tracker from suppressing", "seq-tracker comment (ext_vt.js)"),
        ("tracker alone", "seq-tracker comment (ext_vt.js)"),
        # Python internals and on-disk contracts.
        ('else "tracker") if kind == "mix"', "bg_parity enum (models.py)"),
        ('bg_parity") == "tracker"', "bg_parity enum comparison (models.py)"),
        ("edit in the tracker", "FENCE_BEGIN on-disk contract (models.py)"),
        ("AI Session Tracker", "old standalone bundle header detection (rename_sweep.py)"),
        ("tracker.py", "pre-rename standalone filename / item id (rename_sweep.py)"),
        (r"(?<![\w-])tracker", "rename_sweep.py bare-name regex literal"),
        ("tracker(?=['\"`])", "rename_sweep.py quoted-id regex literal"),
        # README / skills: stored palette id and the name-check wording.
        ("`tracker` | `classic`", "README palette id"),
        ("`tracker` (shown as", "README: palette id shown as Bob"),
        ("tracker/classic", "README layout: palette id path"),
        ("`tracker` and `classic`", "bob-gap palette ids"),
        ("bare 'tracker' included", "bob-gap name-check wording"),
        ("grep -niwE 'tracker|aitracker'", "bob-gap name-check command"),
        ("`tracker` palette key", "bob-gap compatibility literal"),
        # Generic English, not the product name.
        ("issue tracker", "generic noun, not the app"),
    ]
    # The hyphenated/underscored old name in user-visible text. The boundaries
    # skip dot- and hyphen-joined forms (.ai-tracker.bak, com.aitracker.*,
    # ai-tracker-server.log), which are on-disk names, not the product name.
    OLD_NAME = re.compile(r"(?<![\w.-])(ai-tracker|aitracker)(?![\w-])", re.I)
    OLD_NAME_ALLOW = [
        # Legacy on-disk locations the rename/migration code must keep naming.
        ('os.path.join(os.path.dirname(_HERE), "aitracker")',
         "legacy package dir (config.py)"),
        ('add(os.path.join(parent, "ai-tracker"))',
         "historical checkout dir (folder_rename.py)"),
        ('("bob", "port"), ("aitracker", "port"), ("dist", "port")',
         "legacy port-file dir (folder_rename.py)"),
        ('grand in ("aitracker", "bob")',
         "legacy gateway-settings dir (models.py)"),
        ('_HUSKS = ("aitracker/web/vendor", "aitracker/web",',
         "legacy husk dirs (rename_sweep.py)"),
        ('"aitracker/providers/__pycache__", "aitracker/providers")',
         "legacy husk dirs (rename_sweep.py)"),
        ('os.path.join(os.path.dirname(roots.repo), "ai-tracker",',
         "legacy checkout path (rename_sweep.py)"),
        ('"aitracker", "config.json")]',
         "legacy config path (rename_sweep.py)"),
        ('paths.append(os.path.join(old, "aitracker", "config.json"))',
         "legacy config path (rename_sweep.py)"),
        ('"old-index:aitracker/"', "old index item id (rename_sweep.py)"),
        ('for name in ("ai-tracker", "bob"):',
         "uv tool receipt dir names (rename_sweep.py)"),
        ('if name == "ai-tracker":', "the old uv tool is really named ai-tracker (rename_sweep.py)"),
        ('cmd = "uv tool uninstall ai-tracker && " + cmd',
         "copyable command that removes the old uv tool (rename_sweep.py)"),
        # The managed alias fence — renaming it orphans users' yaml blocks.
        ('FENCE_BEGIN = "# >>> ai-tracker aliases (managed; edit in the tracker) >>>"',
         "alias fence begin, on-disk contract (models.py)"),
        ('FENCE_END = "# <<< ai-tracker aliases <<<"',
         "alias fence end, on-disk contract (models.py)"),
        # The legacy queued-note prefix, recognised and never typed.
        ('LEGACY_LINE_PREFIXES = ("[ai-tracker" " note] ",)',
         "legacy note prefix, split literal (util.py)"),
        # The Windows scheduled-task path.
        ('r"ai-tracker\\pending"', "legacy scheduled-task path (schedule.py)"),
        # The sweep's own detection patterns: old-name text it exists to find.
        ('_MODULE_RE = re.compile(r"python[0-9.]*\\s+-m\\s+aitracker\\b")',
         "old module invocation pattern (rename_sweep.py)"),
        ('_CMD_RE = re.compile(r"(?:^|[\\s;&|])ai-tracker(?=\\s|$)")',
         "old command pattern (rename_sweep.py)"),
        (r'parts.append(r"s/\bpython[0-9.]*\s+-m\s+aitracker\b/python3 -m bob/g")',
         "old module rewrite command (rename_sweep.py)"),
        (r'parts.append(r"s/(^|[\s;&|])ai-tracker(?=\s|$)/$1bob/g")',
         "old command rewrite command (rename_sweep.py)"),
        ('return "grep -nE \'TRACKER_|aitracker\' %s" % shlex.quote(path)',
         "report-only grep command (rename_sweep.py)"),
        ('if re.search(r"(?:^|[/:])ai-tracker(?:\\.git)?/*$", url):',
         "old remote URL pattern (rename_sweep.py)"),
        ('return re.sub(r"ai-tracker(?=(?:\\.git)?/*$)", "bobthebuilder", url)',
         "old remote URL rewrite (rename_sweep.py)"),
        ('old_name = "ai-tracker" if "ai-tracker" in url else "bob"',
         "remote old-name label (rename_sweep.py)"),
        (r'r"ai-tracker|aitracker|\bBob\b|bob-gap|bob-push|bob-add-contributor|"',
         "name-classifier anchor pattern (rename_sweep.py)"),
        (r'r"make serve|python3? -m (?:bob|aitracker)|(?<!\d)8787(?!\d)|(?<!\d)8790(?!\d)")',
         "name-classifier anchor pattern (rename_sweep.py)"),
        # README / skills: the upgrade section and the name-check wording.
        ("grep -niwE 'tracker|aitracker'", "bob-gap name-check command"),
        ("`# >>> ai-tracker aliases`", "bob-gap compatibility literal"),
        ("`ai-tracker` command alias", "bob-gap compatibility literal"),
        # Dot/hyphen-joined legacy names the boundaries above already exclude;
        # listed so the intent survives a regex change.
        (".ai-tracker.bak", "wrapper backup suffix (on-disk contract)"),
        ("com.aitracker.", "legacy launchd labels"),
        (".ai-tracker-pending.lock", "legacy pending lock path"),
        ("ai-tracker-server.log", "legacy server log name"),
        ("ai-tracker-pending.log", "legacy pending log name"),
        ("aitracker-tunnel.log", "legacy tunnel log name"),
        ("aitracker-cf.log", "legacy tunnel log name"),
        ("aitracker-preflight-", "legacy preflight temp prefix"),
    ]
    def _allowed_spans(self, text, allow=None):
        spans = []
        for literal, _why in (self.ALLOW if allow is None else allow):
            start = 0
            while True:
                i = text.find(literal, start)
                if i < 0:
                    break
                spans.append((i, i + len(literal)))
                start = i + 1
        return spans

    @staticmethod
    def _covered(start, end, spans):
        return any(a <= start and end <= b for a, b in spans)

    def _bad(self, text):
        spans = self._allowed_spans(text)
        return any(not self._covered(m.start(), m.end(), spans)
                   for m in self.BARE.finditer(text))

    def _hits_text(self, text, label, skip_lines=(), pattern=None, allow=None):
        spans = self._allowed_spans(text, allow)
        lines = text.split("\n")
        out = []
        for m in (self.BARE if pattern is None else pattern).finditer(text):
            if self._covered(m.start(), m.end(), spans):
                continue
            line = text.count("\n", 0, m.start()) + 1
            if line in skip_lines:
                continue
            out.append("%s:%d %s" % (label, line, lines[line - 1].strip()[:100]))
        return out

    def _old_hits_text(self, text, label, skip_lines=()):
        return self._hits_text(text, label, skip_lines, self.OLD_NAME, self.OLD_NAME_ALLOW)

    def _file_hits(self, path, label=None, old=False):
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        hit = self._old_hits_text if old else self._hits_text
        return hit(text, label or os.path.relpath(path, self.ROOT))

    def _web_hits(self, old=False):
        out = []
        web = os.path.join(self.ROOT, "bob", "web")
        for dirpath, _dirs, names in os.walk(web):
            for name in sorted(names):
                if name.endswith((".js", ".css", ".html")):
                    out.extend(self._file_hits(os.path.join(dirpath, name), old=old))
        return out

    def _served_hits(self, old=False):
        from bob import deeplink, page
        from bob.server import login_page
        hit = self._old_hits_text if old else self._hits_text
        out = []
        for label, text in (("page.build_page()", page.build_page()),
                            ("server.login_page()", login_page()),
                            ("deeplink.error_page()", deeplink.error_page("DL-ROUTE"))):
            out.extend(hit(text, label))
        return out

    def _py_scan_tokens(self, path):
        """(rel, src, [(lineno, text, offset)]) for non-docstring string tokens.

        Python 3.12+ splits f-strings into FSTRING_START/MIDDLE/END, so the
        visible literal parts arrive as FSTRING_MIDDLE, not STRING.
        """
        with open(path, encoding="utf-8") as fh:
            src = fh.read()
        rel = os.path.relpath(path, self.ROOT)
        try:
            tree = ast.parse(src)
            tokens = list(tokenize.generate_tokens(io.StringIO(src).readline))
        except (SyntaxError, tokenize.TokenError):
            return rel, src, []
        doc_lines = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                body = getattr(node, "body", None)
                if (body and isinstance(body[0], ast.Expr)
                        and isinstance(getattr(body[0], "value", None), ast.Constant)
                        and isinstance(body[0].value.value, str)):
                    doc = body[0].value
                    doc_lines.update(range(doc.lineno, (doc.end_lineno or doc.lineno) + 1))
        offsets, pos = [], 0
        for line in src.splitlines(keepends=True):
            offsets.append(pos)
            pos += len(line)
        fstring_middle = getattr(tokenize, "FSTRING_MIDDLE", -1)
        out = []
        for tok in tokens:
            if tok.type == tokenize.STRING:
                if tok.start[0] in doc_lines:
                    continue
            elif tok.type != fstring_middle:
                continue
            base = offsets[tok.start[0] - 1] + tok.start[1]
            out.append((tok.start[0], tok.string, base))
        return rel, src, out

    def _py_file_hits(self, path, old=False):
        rel, src, tokens = self._py_scan_tokens(path)
        pattern, allow = (self.OLD_NAME, self.OLD_NAME_ALLOW) if old else (self.BARE, self.ALLOW)
        spans = self._allowed_spans(src, allow)
        out = []
        for lineno, text, base in tokens:
            for m in pattern.finditer(text):
                if self._covered(base + m.start(), base + m.end(), spans):
                    continue
                out.append("%s:%d %s" % (rel, lineno, text[:100]))
        return out

    def _doc_hits(self, old=False):
        hit_text = self._old_hits_text if old else self._hits_text
        out = [self._file_hits(os.path.join(self.ROOT, "bob", "help_content.py"), old=old)]
        readme = os.path.join(self.ROOT, "README.md")
        with open(readme, encoding="utf-8") as fh:
            lines = fh.read().split("\n")
        skip, inside = set(), False
        for n, line in enumerate(lines, 1):
            if line.startswith("#"):
                inside = line.strip() == "### Upgrading from ai-tracker"
            if inside:
                skip.add(n)
        out.append(hit_text("\n".join(lines), "README.md", skip))
        for skill in self.SKILLS:
            path = os.path.join(self.ROOT, ".claude", "skills", skill, "SKILL.md")
            if os.path.isfile(path):
                out.append(self._file_hits(path, old=old))
        return [hit for group in out for hit in group]

    def hits(self):
        out = self._web_hits()
        out.extend(self._served_hits())
        for path in sorted(glob.glob(os.path.join(self.ROOT, "bob", "**", "*.py"),
                                     recursive=True)):
            out.extend(self._py_file_hits(path))
        out.extend(self._doc_hits())
        return out

    def old_name_hits(self):
        out = self._web_hits(old=True)
        out.extend(self._served_hits(old=True))
        for path in sorted(glob.glob(os.path.join(self.ROOT, "bob", "**", "*.py"),
                                     recursive=True)):
            out.extend(self._py_file_hits(path, old=True))
        out.extend(self._doc_hits(old=True))
        return out

    def test_no_bare_old_name_in_user_visible_text(self):
        self.assertEqual(self.hits(), [])

    def test_app_js_sets_the_bob_tab_title(self):
        path = os.path.join(self.ROOT, "bob", "web", "app.js")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn('document.title=title+" · Bob"', text)
        self.assertIn('document.title="Bob - The Builder"', text)
        self.assertNotIn("· tracker", text)

    def test_guard_catches_a_bare_mention(self):
        self.assertTrue(self._bad('" · tracker"'))
        self.assertTrue(self._bad("open the Tracker"))
        self.assertTrue(self._bad('document.title = "Tracker"'))
        self.assertTrue(self._bad("x = `<h2>Tracker settings</h2>`;"))
        for kept in ("'tracker.theme'", "tracker.uiState", "ai-tracker", "TRACKER_AUTH",
                     "tracker-next", ".ai-tracker.bak", "tracker/classic",
                     "tracker:session-error", 'bg_parity === "tracker"',
                     'id = "tracker"', "issue tracker", "seq tracker"):
            self.assertFalse(self._bad(kept), kept)

    def test_no_old_name_in_user_visible_text(self):
        self.assertEqual(self.old_name_hits(), [])

    def test_guard_catches_fstring_and_hyphenated_old_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "planted.py")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write('x = f"open the tracker {1}"\n')
                fh.write('y = "Open ai-tracker"\n')
            bare = self._py_file_hits(path)
            old = self._py_file_hits(path, old=True)
        self.assertTrue(any("open the tracker" in h for h in bare), bare)
        self.assertTrue(any("Open ai-tracker" in h for h in old), old)
        for kept in ('x = ".ai-tracker.bak"', 'x = "com.aitracker.server"',
                     'FENCE_BEGIN = "# >>> ai-tracker aliases (managed; edit in the tracker) >>>"',
                     'LEGACY_LINE_PREFIXES = ("[ai-tracker" " note] ",)',
                     'x = "ai-tracker-server.log"', 'x = "aitracker-tunnel.log"'):
            self.assertFalse(self._old_hits_text(kept, "kept"), kept)

    def test_old_note_prefix_is_only_recognised_never_typed(self):
        old = "[ai-tracker" + " note]"
        me = os.path.abspath(__file__)
        paths = glob.glob(os.path.join(self.ROOT, "bob", "**", "*.py"), recursive=True)
        paths += [p for p in glob.glob(os.path.join(self.ROOT, "hooks", "*")) if os.path.isfile(p)]
        paths += [p for p in glob.glob(os.path.join(self.ROOT, "tests", "*.py"))
                  if os.path.abspath(p) != me]
        for dirpath, _dirs, names in os.walk(os.path.join(self.ROOT, "bob", "web")):
            paths += [os.path.join(dirpath, name) for name in names]
        hits = []
        for path in paths:
            with open(path, encoding="utf-8") as fh:
                if old in fh.read():
                    hits.append(os.path.relpath(path, self.ROOT))
        self.assertEqual(hits, [])
        with open(os.path.join(self.ROOT, "bob", "util.py"), encoding="utf-8") as fh:
            self.assertIn('TRACKER_LINE_PREFIX = "[bob note] "', fh.read())

    def test_guard_catches_a_planted_mention_deep_in_a_js_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "deep.js")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("// see web/*.js — a // comment must not open a block comment\n")
                fh.write("var kept = 'tracker.theme';\n")
                fh.write("var generic = 'issue tracker';\n")
                fh.write("/* ordinary comment */\n")
                for _ in range(750):
                    fh.write("// padding\n")
                fh.write('el.title = "Open in the tracker";\n')
            with open(path, encoding="utf-8") as fh:
                hits = self._hits_text(fh.read(), "deep.js")
        self.assertEqual(len(hits), 1, hits)
        self.assertIn("Open in the tracker", hits[0])
        self.assertGreater(int(hits[0].split(":")[1].split()[0]), 700)


class RepoLinkTests(unittest.TestCase):
    """README/docs/pyproject point at the renamed GitHub repository."""

    def test_readme_clone_url(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("git clone https://github.com/mepritamm/bobthebuilder.git",
                      text)
        self.assertIn("cd bobthebuilder", text)

    def test_pyproject_repository_url(self):
        with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn('Repository = "https://github.com/mepritamm/bobthebuilder"',
                      text)

    def test_no_old_repo_link_outside_reports(self):
        out = subprocess.run(["git", "-C", ROOT, "ls-files"],
                             stdout=subprocess.PIPE, check=True).stdout
        hits = []
        for rel in out.decode("utf-8", "replace").splitlines():
            if rel.startswith("reports/"):
                continue
            path = os.path.join(ROOT, rel)
            try:
                with open(path, encoding="utf-8", errors="ignore") as fh:
                    text = fh.read()
            except (OSError, IsADirectoryError):
                continue
            if re.search(r"github\.com[/:]mepritamm/bob(?!thebuilder)\b", text):
                hits.append(rel)
        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()
