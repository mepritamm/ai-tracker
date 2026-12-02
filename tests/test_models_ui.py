"""Model picker SPA (S8): the baked page carries the picker hooks and every changed JS file still parses
(a throw or syntax error in one ext_* file silently kills every later file; make check otherwise misses it)."""
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from aitracker import page

_WEB = os.path.join(os.path.dirname(page.__file__), "web")
_HAS_NODE = shutil.which("node") is not None


class TestModelPickerPage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = page.build_page()

    def test_page_has_picker_hooks(self):
        for needle in ("mixsec", "ExtModels", "/api/models", "/api/models/wrapper", "Sync models", "Install LiteLLM",
                       "ExtModels.confirmRecreate", "m.mix"):
            self.assertTrue(needle in self.page, needle)

    def test_no_hardcoded_model_ids_or_wrappers_in_new_ui(self):
        src = open(os.path.join(_WEB, "ext_models.js"), encoding="utf-8").read()
        self.assertNotRegex(src, r"claude-(opus|sonnet|haiku)|claude-mix|claude-or|or-high")

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_every_web_js_and_the_baked_script_parse(self):
        for n in sorted(os.listdir(_WEB)):
            if n.endswith(".js"):
                r = subprocess.run(["node", "--check", os.path.join(_WEB, n)], capture_output=True, text=True, timeout=60)
                self.assertEqual(r.returncode, 0, n + ": " + r.stderr[:400])
        scripts = re.findall(r"<script>(.*?)</script>", self.page, re.S)
        self.assertTrue(scripts)
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(max(scripts, key=len))
        try:
            r = subprocess.run(["node", "--check", fh.name], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stderr[:400])
        finally:
            os.unlink(fh.name)


if __name__ == "__main__":
    unittest.main()
