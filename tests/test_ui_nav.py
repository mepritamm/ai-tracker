"""S4 — the cross-view navigation/view seam (UI.nav + UI.view).

Static checks pin the seam: shared/classic files no longer reach into the
control room's globals, CR boot reads no classic DOM, and the entry buttons
carry their data-nav targets. The node smoke runs the real ui.js against the
DOM shim (shared with tests/test_ui_primitives.py) to prove UI.view toggles
[data-region], keeps the legacy 'classic'|'next' storage values, emits
'ui:view', and lazily binds data-nav clicks through UI.nav.
"""
import re
import unittest

from tests import _websrc
from tests.test_ui_primitives import _run_ui


def _strip_js_comments(src):
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    src = re.sub(r"(?m)^\s*//.*$", "", src)
    src = re.sub(r"(?m)\s//.*$", "", src)
    return src


def _app_seam_landed():
    """Slice D owns app.js; its seam is the barrier for the app.js ratchet."""
    src = _strip_js_comments(_websrc.read("app.js"))
    return re.search(r"UI\.nav\.open\(\s*['\"]streams:recover['\"]", src) is not None


class NavSeamStaticTests(unittest.TestCase):
    def test_no_cr_globals_in_shared_files(self):
        for name in ("ext_health.js", "ext_vt.js"):
            src = _strip_js_comments(_websrc.read(name))
            self.assertEqual(re.findall(r"(?:window\.)?CR\.", src), [],
                             "%s still reaches into the control room" % name)

    @unittest.skipUnless(_app_seam_landed(), "slice D's app.js seam has not landed yet")
    def test_app_js_has_no_cr_globals_once_slice_d_lands(self):
        src = _strip_js_comments(_websrc.read("app.js"))
        self.assertEqual(re.findall(r"(?:window\.)?CR\.", src), [],
                         "app.js still reaches into the control room")

    def test_boot_reads_no_classic_dom(self):
        src = _websrc.read("ext_cr_boot.js")
        for token in ("CLASSIC_SIBLINGS", "classicInsights", "tryNext",
                      "#toasts", "footer.foot"):
            self.assertNotIn(token, src, "ext_cr_boot.js still references %s" % token)
        self.assertNotRegex(src, r"""['"]\.app['"]""",
                            "ext_cr_boot.js still selects the classic .app root")

    def test_nav_targets_are_registered_and_called(self):
        boot = _websrc.read("ext_cr_boot.js")
        for target in ("insights", "first-run", "session", "config",
                       "detail:stale", "model-update-notice"):
            self.assertIn("UI.nav.on('%s'" % target, boot,
                          "ext_cr_boot.js does not register %s" % target)
        # CR4 made CR's toast() a UI.toast wrapper and W5/X2 made #toasts
        # host chrome, so the old CR-only toast nav handler is gone: the
        # shared host is the one toast surface for both views.
        self.assertNotIn("UI.nav.on('toast'", boot)
        vt = _websrc.read("ext_vt.js")
        self.assertIn("UI.nav.on('streams:recover'", vt)
        self.assertIn("UI.nav.open('model-update-notice'", vt)
        self.assertIn("UI.nav.open('toast'", vt)
        health = _websrc.read("ext_health.js")
        self.assertIn("UI.nav.open('config'", health)

    def test_session_target_reveals_a_named_panel(self):
        # The Plans index's Open session is cross-view navigation: it opens
        # UI.nav 'session' with a panel, and the target hands the panel to the
        # detail view before it opens the session (no DOM reach from Plans).
        boot = _strip_js_comments(_websrc.read("ext_cr_boot.js"))
        start = boot.index("UI.nav.on('session'")
        handler = boot[start:boot.index("});", start)]
        self.assertIn("CR.detail.revealPanel(args.id, args.panel)", handler)
        self.assertLess(handler.index("revealPanel"), handler.index("openSession"))
        plans = _strip_js_comments(_websrc.read("ext_plans.js"))
        self.assertIn("UI.nav.open('session', { id: sid, panel: 'agentplan' })", plans)
        detail = _websrc.read("ext_cr_detail.js")
        self.assertIn('run("reveal panel", function () { revealPending(sid, ui); });', detail)

    def test_entry_buttons_declare_nav_targets(self):
        html = _websrc.read("index.html")
        self.assertRegex(html, r"id=classicInsights[^>]*data-nav=insights")
        self.assertRegex(html, r"id=tryNext[^>]*data-nav=first-run")

    def test_first_run_scrim_is_not_a_view_region(self):
        # The scrim is an overlay with its own visibility (hideFirstRun), not a
        # view root. Marking it data-region="cr" made UI.view.set('cr') re-show
        # it after Skip; it keeps CR tokens through its tracker-next class.
        src = _websrc.read("ext_cr_boot.js")
        self.assertNotIn("frScrim.setAttribute('data-region'", src)
        self.assertIn("frScrim.className = 'cr-scrim tracker-next'", src)


class ViewNodeTests(unittest.TestCase):
    def test_view_set_toggles_regions_persists_and_emits(self):
        out = _run_ui(r"""
var classic = UI.h('div', {dataset:{region:'classic'}});
var cr = UI.h('div', {dataset:{region:'cr'}});
var host = UI.h('div', {dataset:{region:'host'}});
document.body.appendChild(classic);
document.body.appendChild(cr);
document.body.appendChild(host);
var seen = [];
document.addEventListener('ui:view', function(e){ seen.push(e.detail.mode); });
UI.view.set('cr');
var crState = {
  classicHidden: classic.hidden,
  crHidden: cr.hidden,
  hostHidden: host.hidden,
  view: document.documentElement.getAttribute('data-view'),
  stored: localStorage.getItem('tracker.ui'),
  current: UI.view.current()
};
UI.view.set('classic');
var classicState = {
  classicHidden: classic.hidden,
  crHidden: cr.hidden,
  hostHidden: host.hidden,
  view: document.documentElement.getAttribute('data-view'),
  stored: localStorage.getItem('tracker.ui'),
  current: UI.view.current()
};
__RESULT = {cr: crState, classic: classicState, seen: seen};
""")
        self.assertEqual(out["cr"], {
            "classicHidden": True, "crHidden": False, "hostHidden": False,
            "view": "cr", "stored": "next", "current": "cr",
        })
        self.assertEqual(out["classic"], {
            "classicHidden": False, "crHidden": True, "hostHidden": False,
            "view": "classic", "stored": "classic", "current": "classic",
        })
        self.assertEqual(out["seen"], ["cr", "classic"])

    def test_data_nav_click_calls_registered_handler_once(self):
        out = _run_ui(r"""
var btn = UI.h('button', {dataset:{nav:'insights'}});
document.body.appendChild(btn);
var calls = [];
UI.nav.on('insights', function(){ calls.push('insights'); return true; });
var before = calls.length;
UI.view.current();       // first call binds data-nav
btn.click();
var afterFirst = calls.length;
UI.view.current();       // second call must not double-bind
btn.click();
__RESULT = {before: before, afterFirst: afterFirst, afterSecond: calls.length};
""")
        self.assertEqual(out, {"before": 0, "afterFirst": 1, "afterSecond": 2})


if __name__ == "__main__":
    unittest.main()
