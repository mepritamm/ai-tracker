"""The capability table lives in Python and Setup and Help renders that data.

Before checkpoint B the table was a JS-only literal in ext_cr_dialogs.js, and
the Help dialog's Coverage tab rendered a second, hand-typed count next to it.
The data moved to ``help_content.REFERENCE["capabilities"]``; the Control Room
view renders it at ``#help/topic/ref:coverage``.

This test pins both sides:

  1. Python: the built-in reference keeps all 61 rows and their shape.
  2. Exec: the real assembled bundle renders the count from the manifest it is
     given — the full manifest shows 61, and a deliberately truncated one shows
     60, so a hardcoded literal cannot come back.
  3. The retired dialog export (``CR.dialogs.CAPABILITIES``) is gone.
"""
import json
import os
import sys
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TESTS_DIR)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from aitracker import help_content
from tests.test_cr_rail_cap_and_selection import (  # noqa: E402
    _DOM_MID,
    _HAS_NODE,
    _dom_preamble,
    _extract_marker_json,
    _run_node,
)


def _bundle_js():
    from aitracker import page
    html = page.build_page()
    import re
    matches = list(re.finditer(r"<script[^>]*>(.*?)</script>", html, re.DOTALL))
    if not matches:
        raise AssertionError("No <script> tag found in assembled page")
    return matches[-1].group(1)


_TAIL = r"""
var root = makeReal('div'); root.isConnected = true; docBody.appendChild(root);
window.CR.help.setData(window.__HELP_MANIFEST__, {steps:{}, guides:{}, next:[], cfg:{}});
window.CR.help.mount(root, {});
window.location.hash = '#help/topic/ref:coverage';
window.CR.help.route();
var stat = queryAllReal(root, '.cr-help-stat-num')[0];
console.log('===CAPS===' + JSON.stringify({
  count: stat ? allTextIn(stat) : null,
  text: allTextIn(root),
  dialogExport: window.CR.dialogs && window.CR.dialogs.CAPABILITIES ? 'present' : 'absent'
}));
"""


def _render_count(manifest):
    script = "".join([
        _dom_preamble(),
        "window.__HELP_MANIFEST__ = ", json.dumps(manifest), ";\n",
        _bundle_js(),
        _DOM_MID,
        _TAIL,
    ])
    rc, stdout, stderr = _run_node(script)
    if rc != 0:
        raise AssertionError("capability harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
    return _extract_marker_json(stdout, "===CAPS===")


class CapabilityTableTests(unittest.TestCase):
    def test_builtin_reference_has_61_rows(self):
        caps = help_content.REFERENCE["capabilities"]
        self.assertEqual(len(caps), 61)
        for row in caps:
            self.assertIsInstance(row, list)
            self.assertEqual(len(row), 3)
            self.assertIs(type(row[0]), int)
            self.assertTrue(row[1] and row[2])
        self.assertEqual(sorted(row[0] for row in caps), list(range(1, 62)))

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_coverage_render_counts_the_manifest(self):
        full = _render_count(help_content.manifest())
        self.assertEqual(full["count"], "61")
        self.assertIn("capabilities", full["text"])
        self.assertEqual(full["dialogExport"], "absent")

        # A renderer that hardcoded 61 would still pass the assertion above;
        # give it a different manifest and require the number to follow it.
        trimmed = help_content.manifest()
        trimmed["reference"]["capabilities"] = trimmed["reference"]["capabilities"][:-1]
        self.assertEqual(_render_count(trimmed)["count"], "60")


if __name__ == "__main__":
    unittest.main()