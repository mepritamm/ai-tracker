"""Setup and Help links are real paths (deep-link reconciliation item 18).

Runs the assembled bundle with the shared fake DOM and the real help
manifest, then checks the hrefs the Help view renders and the Config hand-off
helper. Legacy hash migration stays in the router; new links must not copy
hash URLs.
"""
import unittest

from tests.test_cr_rail_cap_and_selection import (
    _DOM_MID,
    _HAS_NODE,
    _dom_preamble,
    _extract_marker_json,
    _run_node,
)
from tests.test_help_screen_exec import _PRE, _bundle_js, _state_for


_TAIL = r"""
var out = {};
var manifest = window.__HELP_MANIFEST__;
var state = window.__HELP_STATE__;
var root = makeReal('div'); root.isConnected = true; docBody.appendChild(root);
window.CR.help.setData(manifest, state);
window.CR.help.mount(root, {});
out.goto = window.CR.help.gotoHref(['Server', 'blk:x']);
out.topicHref = window.CR.help.helpHref({ topic: 'view:board' });
out.guideHref = window.CR.help.helpHref({ guide: 'first-run', step: 'install' });
window.location.hash = '#help';
window.CR.help.route();
var nav = queryAllReal(root, '.cr-help-nav-link');
out.navHrefs = nav.map(function (a) { return a.getAttribute('href'); });
console.log('===HELP_PATHS===' + JSON.stringify(out));
"""


def _run_help_paths():
    from aitracker import help_content
    manifest = help_content.manifest()
    state = _state_for(manifest)
    script = "".join([
        _dom_preamble(),
        "window.__HELP_MANIFEST__ = " + __import__("json").dumps(manifest) + ";\n",
        "window.__HELP_STATE__ = " + __import__("json").dumps(state) + ";\n",
        _PRE,
        _bundle_js(),
        _DOM_MID,
        _TAIL,
    ])
    rc, stdout, stderr = _run_node(script, timeout=120)
    if rc != 0:
        raise AssertionError("help-paths harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
    return _extract_marker_json(stdout, "===HELP_PATHS===")


@unittest.skipUnless(_HAS_NODE, "node not installed")
class HelpPathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = _run_help_paths()

    def test_config_handoff_is_a_real_path(self):
        self.assertEqual(self.out["goto"], "/config/Server?show=blk%3Ax")

    def test_help_hrefs_are_real_paths(self):
        self.assertEqual(self.out["topicHref"], "/help/topic/view%3Aboard")
        self.assertEqual(self.out["guideHref"], "/help/guide/first-run/install")

    def test_rendered_nav_links_are_real_paths(self):
        self.assertTrue(self.out["navHrefs"])
        for href in self.out["navHrefs"]:
            self.assertTrue(href.startswith("/help"), href)


if __name__ == "__main__":
    unittest.main()
