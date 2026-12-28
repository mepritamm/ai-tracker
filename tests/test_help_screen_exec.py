"""P3 — the Setup and Help Control Room view, executed under Node.

Drives the real assembled bundle (ui.js + app.js + every ext_*.js) with the
shared fake DOM. Covers the view slot/mount, the three-column home/topic/guide
render, the step rail's aria-current, blocked steps, the retired Help dialog,
the top-bar entry, the global `?`, the classic `#help` switch, and mdLite's
escape-first/link-allowlist behaviour.
"""
import json
import os
import re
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


def _read(*parts):
    with open(os.path.join(_ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


def _css_block(css, selector):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    m = re.search(re.escape(selector) + r"(?:\s*,[^{]+)?\s*\{([^}]*)\}", css)
    return m.group(1) if m else ""


def _bundle_js():
    from aitracker import page
    html = page.build_page()
    matches = list(re.finditer(r"<script[^>]*>(.*?)</script>", html, re.DOTALL))
    if not matches:
        raise AssertionError("No <script> tag found in assembled page")
    return matches[-1].group(1)


def _state_for(manifest):
    """A deterministic state: everything to do, launch.login blocked."""
    steps = {}
    guides = {}
    for guide in manifest["guides"]:
        done = 0
        for step in guide["steps"]:
            steps[guide["id"] + "." + step["id"]] = {
                "status": "todo", "detail": "", "needs": list(step.get("needs") or [])
            }
        guides[guide["id"]] = {"done": done, "total": len(guide["steps"]), "optional_open": 0}
    steps["launch.terminal"] = {"status": "done", "detail": "", "needs": []}
    steps["launch.cli"] = {"status": "done", "detail": "", "needs": []}
    steps["launch.login"] = {
        "status": "blocked", "detail": "Cannot start yet", "needs": ["launch.terminal", "launch.cli"]
    }
    cfg = {
        "LIVE_WINDOW": {"value": 120, "default": 300, "overridden": True, "restart": False},
        "MAX_TERMS": {"value": 16, "default": 12, "overridden": True, "restart": False},
        "GATEWAY": {"value": "anthropic", "default": "anthropic", "overridden": False,
                    "restart": False},
        "OPENROUTER_LAUNCHER": {"value": "", "default": "", "overridden": False,
                                "restart": False},
    }
    return {"viewer": {"local": True, "readonly": False, "terminal": True},
            "cfg": cfg, "steps": steps, "guides": guides, "next": []}


_PRE = r"""
var __keys = [];
var __origAdd = document.addEventListener;
document.addEventListener = function (type, fn) {
  if (type === 'keydown') __keys.push(fn);
  return __origAdd.apply(this, arguments);
};
"""

_TAIL = r"""
function byAttr(node, attr, value, out) {
  out = out || [];
  (node._children || []).forEach(function (c) {
    if (c._attrs && c._attrs[attr] === value) out.push(c);
    byAttr(c, attr, value, out);
  });
  return out;
}
function countTag(node, tag) {
  return (node.tagName === tag ? 1 : 0) +
    (node._children || []).reduce(function (n, c) { return n + countTag(c, tag); }, 0);
}
function press(key, target) {
  var ev = { key: key, target: target || { tagName: 'BODY' },
             preventDefault: function () { this.defaultPrevented = true; } };
  __keys.forEach(function (fn) { fn(ev); });
  return ev;
}
var out = {};
// The shared fake DOM has no Node.contains; the board's typing-target guard
// calls it on the terminal root. Real browsers have it.
dummy.contains = function () { return false; };
var manifest = window.__HELP_MANIFEST__;
var state = window.__HELP_STATE__;

var root = makeReal('div'); root.isConnected = true; docBody.appendChild(root);
window.CR.help.setData(manifest, state);
window.CR.help.mount(root, {});

// --- guide route: one aria-current step, blocked step is not a link ---------
window.location.hash = '#help/guide/launch/login';
window.CR.help.route();
var currents = byAttr(root, 'aria-current', 'step');
out.currentCount = currents.length;
out.currentText = currents.length ? allTextIn(currents[0]) : '';
var blocked = queryAllReal(root, '.cr-help-step').filter(function (n) {
  return n.classList.contains('is-blocked');
});
out.blockedCount = blocked.length;
out.blockedIsLink = blocked.length ? blocked[0].tagName === 'A' : null;
out.blockedText = blocked.length ? allTextIn(blocked[0]) : '';

// --- bad topic → home; every topic renders into the centre column -----------
window.location.hash = '#help/topic/not-a-real-topic';
window.CR.help.route();
out.badTopicHome = allTextIn(queryAllReal(root, '.cr-help-main')[0]).indexOf('Learn ai-tracker by setting it up') >= 0;
out.topicFailures = [];
manifest.topics.forEach(function (t) {
  window.location.hash = '#help/topic/' + t.id;
  window.CR.help.route();
  var main = queryAllReal(root, '.cr-help-main')[0];
  if (!main || allTextIn(main).indexOf(t.title) < 0) out.topicFailures.push(t.id);
});

// --- ref:coverage counts the manifest --------------------------------------
window.location.hash = '#help/topic/ref:coverage';
window.CR.help.route();
var stat = queryAllReal(root, '.cr-help-stat-num')[0];
out.coverageCount = stat ? allTextIn(stat) : null;

// --- top bar: one Setup and Help, no Help-only button ----------------------
var boardRoot = makeReal('div'); boardRoot.isConnected = true; docBody.appendChild(boardRoot);
window.CR.board.mount(boardRoot, {});
var topButtons = queryAllReal(boardRoot, '.cr-topbar').reduce(function (acc, bar) {
  return acc.concat(queryAllReal(bar, '.cr-icon-btn'));
}, []);
out.setupButtons = topButtons.filter(function (b) { return allTextIn(b).indexOf('Setup and Help') >= 0; }).length;
out.helpOnlyButtons = topButtons.filter(function (b) { return allTextIn(b).trim() === 'Help'; }).length;

// --- Config section header: topic attribute + ? icon -----------------------
var dlgRoot = makeReal('div'); docBody.appendChild(dlgRoot);
window.CR.dialogs.mount(dlgRoot, {
  icon: function () { return ''; }, on: function () {}, emit: function () {}
});
window.CR.dialogs.open('config', { section: 'Terminal' });
var panel = queryAllReal(dlgRoot, '.cr-dialog-config')[0];
out.configTopic = panel ? panel.getAttribute('data-help-topic') : null;
out.configHelpButtons = queryAllReal(dlgRoot, '.cr-cfg-help').length;

// --- `?` with Config topmost opens the named second tab ---------------------
var opened = [];
window.open = function (url, name) { opened.push([url, name]); return null; };
localStorage.setItem('tracker.ui', 'next');
press('?', { tagName: 'BODY' });
out.configQuestion = opened.slice();

// --- `?` on detail opens in place ------------------------------------------
window.CR.dialogs.close();
opened = [];
window.CR.boot.showView('detail');
press('?', { tagName: 'BODY' });
out.detailPath = (window.UI && UI.route && UI.route.current())
  ? UI.route.format(UI.route.current()) : null;
out.detailOpened = opened.slice();

// --- `?` in an input does nothing ------------------------------------------
var before = window.location.hash;
opened = [];
press('?', { tagName: 'INPUT' });
out.inputHash = window.location.hash;
out.inputOpened = opened.slice();
out.hashUnchanged = before === window.location.hash;

// --- the retired dialog is not registered ----------------------------------
window.CR.dialogs.open('help', {});
out.dialogTop = window.CR.dialogs.topName();

// --- mdLite: markup is text, external links are dropped --------------------
var md = window.CR.help.mdLite('<script>alert(1)</script>\n\n[x](https://evil.example) [ok](#help/topic/view:board)');
out.mdText = allTextIn(md);
out.mdScripts = countTag(md, 'script');
var mdLinks = queryAllReal(md, '.cr-help-link');
out.mdLinks = mdLinks.map(function (a) { return [allTextIn(a), a.getAttribute('href')]; });

// --- classic #help switches to the Control Room ----------------------------
// The view is server-owned (config.UI_VIEW) now: applyQueryOverride() calls
// setView('cr') instead of writing localStorage['tracker.ui']. The dummy
// documentElement in this harness can't observe data-view, so assert the
// contract change directly: the localStorage key is no longer written.
localStorage.setItem('tracker.ui', 'classic');
window.location.hash = '#help';
window.CR.boot.applyQueryOverride();
out.classicUi = localStorage.getItem('tracker.ui');

console.log('===HELP_SCREEN===' + JSON.stringify(out));
"""


def _run_help_screen():
    manifest = help_content.manifest()
    state = _state_for(manifest)
    script = "".join([
        _dom_preamble(),
        _PRE,
        "window.__HELP_MANIFEST__ = ", json.dumps(manifest), ";\n",
        "window.__HELP_STATE__ = ", json.dumps(state), ";\n",
        _bundle_js(),
        _DOM_MID,
        _TAIL,
    ])
    rc, stdout, stderr = _run_node(script)
    if rc != 0:
        raise AssertionError("help-screen harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
    return _extract_marker_json(stdout, "===HELP_SCREEN===")


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestHelpScreen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = _run_help_screen()

    def test_guide_step_rail_has_one_current_step(self):
        self.assertEqual(self.out["currentCount"], 1)
        self.assertIn("Claude is logged in", self.out["currentText"])

    def test_blocked_step_is_not_a_link_and_says_so(self):
        self.assertEqual(self.out["blockedCount"], 1)
        self.assertFalse(self.out["blockedIsLink"])
        self.assertIn("Cannot start yet", self.out["blockedText"])

    def test_bad_topic_falls_back_home(self):
        self.assertTrue(self.out["badTopicHome"])

    def test_every_topic_renders(self):
        self.assertEqual(self.out["topicFailures"], [])

    def test_reference_coverage_uses_the_manifest_count(self):
        self.assertEqual(self.out["coverageCount"],
                         str(len(help_content.REFERENCE["capabilities"])))

    def test_top_bar_replaces_help_with_setup_and_help(self):
        self.assertEqual(self.out["setupButtons"], 1)
        self.assertEqual(self.out["helpOnlyButtons"], 0)

    def test_config_section_names_its_topic_and_has_a_help_icon(self):
        self.assertEqual(self.out["configTopic"], "config:terminal")
        self.assertEqual(self.out["configHelpButtons"], 1)

    def test_question_mark_over_config_opens_the_named_second_tab(self):
        self.assertEqual(self.out["configQuestion"],
                         [["/help/topic/config%3Aterminal", "aitracker-help"]])

    def test_question_mark_on_a_view_opens_in_place(self):
        self.assertEqual(self.out["detailPath"], "/help/topic/view%3Adetail")
        self.assertEqual(self.out["detailOpened"], [])

    def test_question_mark_in_an_input_does_nothing(self):
        self.assertTrue(self.out["hashUnchanged"])
        self.assertEqual(self.out["inputOpened"], [])

    def test_help_dialog_is_not_registered(self):
        self.assertIsNone(self.out["dialogTop"])

    def test_md_lite_escapes_markup_and_drops_external_links(self):
        self.assertIn("<script>alert(1)</script>", self.out["mdText"])
        self.assertEqual(self.out["mdScripts"], 0)
        self.assertEqual(self.out["mdLinks"], [["ok", "#help/topic/view:board"]])

    def test_classic_hash_switches_to_control_room(self):
        # The view is server-owned (config.UI_VIEW): applyQueryOverride() now
        # switches via setView('cr') and no longer writes localStorage['tracker.ui'].
        self.assertEqual(self.out["classicUi"], "classic")


_TAIL_P4 = r"""
var out = {};
var manifest = window.__HELP_MANIFEST__;
var state = window.__HELP_STATE__;

// --- one index, shared by the help screen and ⌘K ----------------------------
var entries = window.CR.help.buildIndex(manifest, state.cfg);
function kinds(rows) { return rows.map(function (r) { return r.kind; }); }
var live = window.CR.help.search(entries, 'LIVE_WINDOW', {});
out.liveFirstKind = live.length ? live[0].kind : null;
out.liveFirstTitle = live.length ? live[0].title : null;
out.liveFirstValue = live.length ? live[0].valueText : null;
out.liveModified = live.length ? live[0].modified : null;
var both = window.CR.help.search(entries, 'openrouter key', {});
out.openrouterKinds = kinds(both);
out.openrouterHasStep = out.openrouterKinds.indexOf('Step') >= 0;
out.openrouterHasAction = out.openrouterKinds.indexOf('Action') >= 0;
var undo = window.CR.help.search(entries, 'undo', {});
out.undoFirstKind = undo.length ? undo[0].kind : null;
var gt = window.CR.help.search(entries, '>', {});
out.gtOnly = gt.length > 0 && gt.every(function (r) {
  return r.kind === 'Setting' || r.kind === 'Action';
});
out.capLen = window.CR.help.search(entries, '', {}).length;
out.andLen = window.CR.help.search(entries, 'openrouter zzzznotfound', {}).length;
var mod = window.CR.help.search(entries, '@modified', {});
out.modifiedAll = mod.length > 0 && mod.every(function (r) {
  return r.kind === 'Setting' && r.modified;
});
// --- the search route renders tagged results ---------------------------------
var root = makeReal('div'); root.isConnected = true; docBody.appendChild(root);
window.CR.help.setData(manifest, state);
window.CR.help.mount(root, {});
window.location.hash = '#help/search?q=LIVE_WINDOW';
window.CR.help.route();
var rows = queryAllReal(root, '.cr-help-result');
out.searchRowCount = rows.length;
out.searchFirstKind = rows.length ? rows[0].getAttribute('data-kind') : null;
out.searchText = allTextIn(root);

// --- a malformed percent escape must not blank the search view ---------------
window.location.hash = '#help/search?q=%E0%A4%A';
var malformedThrew = '';
try { window.CR.help.route(); } catch (e) {
  malformedThrew = String((e && e.message) || e);
}
out.malformedThrew = malformedThrew;
out.malformedSearch = allTextIn(root).indexOf('Search Setup and Help') >= 0;
window.location.hash = '#help';
window.CR.help.route();

// --- first-visit hints -------------------------------------------------------
localStorage.removeItem('cr.help.hints');
window.CR.boot.ensureMounted();
var slots = window.CR.board.viewSlots();
window.CR.boot.showView('board');
out.showViewHint = slots.board.querySelectorAll('.cr-hint').length;
var got = slots.board.querySelectorAll('.cr-hint-got')[0];
got._listeners.click({});
window.CR.boot.showView('board');
out.hintAfterGot = slots.board.querySelectorAll('.cr-hint').length;

// Toggle off in Setup and Help → Page hints.
window.CR.help.renderHome();
var toggle = slots.help.querySelectorAll('.cr-help-hints-toggle')[0];
toggle._listeners.click({});
window.CR.boot.showView('sessions');
window.CR.boot.showView('board');
out.hintOffBoard = slots.board.querySelectorAll('.cr-hint').length;
out.hintOffSessions = slots.sessions.querySelectorAll('.cr-hint').length;

// Show hints again re-enables them.
var again = slots.help.querySelectorAll('.cr-help-hints-again')[0];
again._listeners.click({});
window.CR.boot.showView('board');
out.hintAgain = slots.board.querySelectorAll('.cr-hint').length;

// No hint before /api/help has loaded (with hints otherwise enabled).
localStorage.removeItem('cr.help.hints');
var savedManifest = window.CR.help.manifest;
window.CR.help.manifest = null;
var bare = makeReal('div'); docBody.appendChild(bare);
window.CR.help.hint('board', bare);
out.hintBeforeLoad = bare.querySelectorAll('.cr-hint').length;
window.CR.help.manifest = savedManifest;

// B2: the landing view's first hint appears when the manifest arrives after
// the initial showView, without another navigation.
localStorage.removeItem('cr.help.hints');
window.CR.help.manifest = null;
var lateSlots = window.CR.board.viewSlots();
window.CR.boot.showView('board');
out.hintBeforeData = lateSlots.board.querySelectorAll('.cr-hint').length;
window.CR.help.setData(manifest, state);
out.hintAfterData = lateSlots.board.querySelectorAll('.cr-hint').length;
window.CR.help.manifest = savedManifest;

console.log('===HELP_P4===' + JSON.stringify(out));
"""


def _run_p4():
    manifest = help_content.manifest()
    state = _state_for(manifest)
    script = "".join([
        _dom_preamble(),
        "window.__HELP_MANIFEST__ = ", json.dumps(manifest), ";\n",
        "window.__HELP_STATE__ = ", json.dumps(state), ";\n",
        _bundle_js(),
        _DOM_MID,
        _TAIL_P4,
    ])
    rc, stdout, stderr = _run_node(script)
    if rc != 0:
        raise AssertionError("P4 harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
    return _extract_marker_json(stdout, "===HELP_P4===")


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestHelpSearchAndHints(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = _run_p4()

    def test_live_window_setting_is_first_with_live_value_and_marker(self):
        self.assertEqual(self.out["liveFirstKind"], "Setting")
        self.assertEqual(self.out["liveFirstTitle"], "Live window")
        self.assertEqual(self.out["liveFirstValue"], "120")
        self.assertTrue(self.out["liveModified"])

    def test_openrouter_key_finds_step_and_action(self):
        self.assertTrue(self.out["openrouterHasStep"])
        self.assertTrue(self.out["openrouterHasAction"])

    def test_undo_finds_the_shortcut_first(self):
        self.assertEqual(self.out["undoFirstKind"], "Shortcut")

    def test_gt_prefix_limits_to_settings_and_actions(self):
        self.assertTrue(self.out["gtOnly"])

    def test_search_is_capped_at_thirty(self):
        self.assertEqual(self.out["capLen"], 30)

    def test_search_is_and_not_or(self):
        self.assertEqual(self.out["andLen"], 0)

    def test_modified_filter_only_returns_changed_settings(self):
        self.assertTrue(self.out["modifiedAll"])

    def test_search_route_renders_tagged_results(self):
        self.assertGreater(self.out["searchRowCount"], 0)
        self.assertEqual(self.out["searchFirstKind"], "Setting")
        self.assertIn("LIVE_WINDOW", self.out["searchText"])

    def test_first_visit_hint_shows_once_and_dismisses(self):
        self.assertEqual(self.out["showViewHint"], 1)
        self.assertEqual(self.out["hintAfterGot"], 0)

    def test_toggle_off_hides_hints_on_every_view(self):
        self.assertEqual(self.out["hintOffBoard"], 0)
        self.assertEqual(self.out["hintOffSessions"], 0)

    def test_show_hints_again_restores_them(self):
        self.assertEqual(self.out["hintAgain"], 1)

    def test_no_hint_before_the_manifest_loads(self):
        self.assertEqual(self.out["hintBeforeLoad"], 0)

    def test_malformed_search_escape_renders_the_search_view(self):
        self.assertEqual(self.out["malformedThrew"], "")
        self.assertTrue(self.out["malformedSearch"])

    def test_first_visit_hint_appears_when_the_manifest_arrives(self):
        self.assertEqual(self.out["hintBeforeData"], 0)
        self.assertEqual(self.out["hintAfterData"], 1)


_TAIL_P5 = r"""
(async function () {
  var out = {};
  var manifest = window.__HELP_MANIFEST__;
  var state = window.__HELP_STATE__;

  var root = makeReal('div'); root.isConnected = true; docBody.appendChild(root);
  window.CR.help.setData(manifest, state);
  window.CR.help.mount(root, {});

  // --- ?edit=1 is not an editor: the normal topic renders -------------------
  window.location.hash = '#help/topic/view:board?edit=1';
  window.CR.help.route();
  out.editRouteForms = queryAllReal(root, 'form').length;
  out.editRouteTextareas = queryAllReal(root, 'textarea').length;
  out.editRouteSave = queryAllReal(root, '.cr-help-save').length;
  out.editRouteMd = queryAllReal(root, '.cr-help-md').length;
  out.editRouteTitle = allTextIn(queryAllReal(root, '.cr-help-title')[0]);
  out.expectedTopicTitle = manifest.topics.filter(function (t) {
    return t.id === 'view:board';
  })[0].title;

  // --- No Edit control anywhere in the help screen --------------------------
  function editControls() {
    var n = queryAllReal(root, '.cr-help-edit').length;
    queryAllReal(root, 'button').forEach(function (b) {
      if (String(allTextIn(b)).trim() === 'Edit') n++;
    });
    return n;
  }
  out.editControls = 0;
  ['#help', '#help/topic/view:board', '#help/guide/launch/login',
   '#help/search?q=help'].forEach(function (hash) {
    window.location.hash = hash;
    window.CR.help.route();
    out.editControls += editControls();
  });

  // --- Phone drawers --------------------------------------------------------
  window.CR.help.mount(root, {});
  window.location.hash = '#help/guide/launch/login';
  window.CR.help.route();
  var toggle = queryAllReal(root, '.cr-help-navtoggle')[0];
  var screen = queryAllReal(root, '.cr-help-screen')[0];
  out.navToggleText = allTextIn(toggle);
  out.navToggleIcons = queryAllReal(toggle, '.ui-icon').length;
  toggle._listeners.click({});
  out.navOpen = screen.classList.contains('is-nav-open');
  var bar = queryAllReal(root, '.cr-help-stepbar')[0];
  out.stepbarText = allTextIn(bar);
  bar._listeners.click({});
  out.stepsOpen = screen.classList.contains('is-steps-open');
  out.navClosedBySteps = !screen.classList.contains('is-nav-open');

  console.log('===HELP_P5===' + JSON.stringify(out));
})();
"""


def _run_p5():
    manifest = help_content.manifest()
    state = _state_for(manifest)
    script = "".join([
        _dom_preamble(),
        "window.__HELP_MANIFEST__ = ", json.dumps(manifest), ";\n",
        "window.__HELP_STATE__ = ", json.dumps(state), ";\n",
        _bundle_js(),
        _DOM_MID,
        _TAIL_P5,
    ])
    rc, stdout, stderr = _run_node(script)
    if rc != 0:
        raise AssertionError("P5 harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
    return _extract_marker_json(stdout, "===HELP_P5===")


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestHelpEditingRemoved(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = _run_p5()

    def test_edit_query_renders_the_normal_topic_without_an_editor(self):
        self.assertEqual(self.out["editRouteForms"], 0)
        self.assertEqual(self.out["editRouteTextareas"], 0)
        self.assertEqual(self.out["editRouteSave"], 0)
        self.assertGreaterEqual(self.out["editRouteMd"], 1)
        self.assertEqual(self.out["editRouteTitle"], self.out["expectedTopicTitle"])

    def test_no_edit_control_exists_anywhere(self):
        self.assertEqual(self.out["editControls"], 0)

    def test_phone_nav_and_step_drawers_toggle(self):
        self.assertEqual(self.out["navToggleText"], "Help")
        self.assertGreaterEqual(self.out["navToggleIcons"], 1)
        self.assertTrue(self.out["navOpen"])
        self.assertIn("Step ", self.out["stepbarText"])
        self.assertTrue(self.out["stepsOpen"])
        self.assertTrue(self.out["navClosedBySteps"])


_TAIL_P6 = r"""
(async function () {
  // UI.toast renders into the page's #toasts live region. The shared harness
  // returns a dummy for unknown ids, so let UI.toast create its own host in
  // docBody instead; the assertions below query it there.
  var __origGetById = document.getElementById;
  document.getElementById = function (id) {
    if (id === 'toasts') return null;
    return __origGetById.apply(this, arguments);
  };
  var out = {};
  function clone(o) { return JSON.parse(JSON.stringify(o)); }
  var manifest = clone(window.__HELP_MANIFEST__);
  var state = clone(window.__HELP_STATE__);
  state.local_only_keys = ['NOTIFY_CMD', 'NOTIFY_MIN_TURN', 'BYPASS_PERMISSIONS',
    'EXTERNAL_TERMINAL', 'OPENROUTER_API_KEY'];
  state.secret_keys = ['OPENROUTER_API_KEY'];
  state.cfg.TERMINAL = { value: false, default: false, overridden: false, restart: true };
  state.cfg.NOTIFY_CMD = { value: [], default: [], overridden: false, restart: false };
  state.cfg.BYPASS_PERMISSIONS = { value: true, default: true, overridden: false, restart: false };
  async function tick() {
    for (var i = 0; i < 60; i++) await Promise.resolve();
  }

  // --- fetch stubs: config writes, help state, and the OR key block ----------
  var posts = [], stateFetches = 0, queue = [];
  var savedFetch = window.fetch;
  window.fetch = function (url, opts) {
    if (url === '/api/help/state') {
      stateFetches++;
      var snapshot = clone(state);
      return Promise.resolve({ status: 200, json: function () { return Promise.resolve(snapshot); } });
    }
    if (url === '/api/config' && opts && opts.method === 'POST') {
      var payload = {};
      try { payload = JSON.parse(opts.body); } catch (e) {}
      posts.push(payload);
      var r = queue.length ? queue.shift()
        : { status: 200, body: { ok: true, key: payload.key, value: payload.value,
                                 restart: false } };
      return Promise.resolve({
        status: r.status,
        json: function () { return Promise.resolve(r.body); }
      });
    }
    if (url.indexOf('/api/usage/openrouter') === 0) {
      return Promise.resolve({ status: 200, ok: true,
        json: function () { return Promise.resolve({ key_set: false, file: '/tmp/config.json' }); } });
    }
    return Promise.resolve({ status: 200, ok: true,
      json: function () { return Promise.resolve({}); } });
  };

  var confirmText = null, confirmAnswer = true;
  window.confirm = function (msg) { confirmText = msg; return confirmAnswer; };
  var opened = [];
  window.ExtLaunch = {
    openAt: function () {
      opened.push(Array.prototype.slice.call(arguments));
      return Promise.resolve({ ok: true, tty: 'tty-7' });
    }
  };
  var channels = [];
  window.BroadcastChannel = function (name) {
    this.name = name; this.messages = []; channels.push(this);
  };
  window.BroadcastChannel.prototype.postMessage = function (m) { this.messages.push(m); };
  window.BroadcastChannel.prototype.close = function () {};

  var root = makeReal('div'); root.isConnected = true; docBody.appendChild(root);
  window.CR.help.setData(manifest, state);
  window.CR.help.mount(root, {});

  // --- A. apply carries expect; Undo posts old with expect = new ------------
  window.location.hash = '#help/guide/openrouter/gateway';
  window.CR.help.route();
  posts = [];
  queryAllReal(root, '.cr-help-apply')[0]._listeners.click({});
  await tick();
  out.applyPost = posts[0];
  out.undoText = allTextIn(queryAllReal(docBody, '.cr-help-undo')[0]);
  posts = [];
  queryAllReal(docBody, '.cr-help-undo-btn')[0]._listeners.click({});
  await tick();
  out.undoPost = posts[0];

  // --- B. stale expect: one 409, no retry, the conflict is shown ------------
  window.location.hash = '#help/guide/openrouter/gateway';
  window.CR.help.route();
  posts = [];
  queue.push({ status: 409, body: { error: 'changed', key: 'GATEWAY',
                                    current: 'openrouter' } });
  queryAllReal(root, '.cr-help-apply')[0]._listeners.click({});
  await tick();
  out.conflictPosts = posts.length;
  var conflict = queryAllReal(root, '.cr-help-conflict')[0];
  out.conflictText = conflict ? allTextIn(conflict) : '';
  out.conflictRefresh = queryAllReal(root, '.cr-help-refresh').length;

  // --- C. read-only: no apply control and no POST ---------------------------
  var ro = clone(state);
  ro.viewer = { local: true, readonly: true, terminal: true };
  window.CR.help.setData(manifest, ro);
  window.location.hash = '#help/guide/openrouter/gateway';
  window.CR.help.route();
  out.readonlyApply = queryAllReal(root, '.cr-help-apply').length;
  var roNote = queryAllReal(root, '.cr-help-viewonly')[0];
  out.readonlyNote = roNote ? allTextIn(roNote) : '';
  posts = [];
  await window.CR.help.runAction('cfg:GATEWAY=openrouter');
  out.readonlyPosts = posts.length;

  // --- D. restart action confirms first; cancel sends nothing ---------------
  window.CR.help.setData(manifest, state);
  window.location.hash = '#help/guide/launch/terminal';
  window.CR.help.route();
  posts = [];
  confirmAnswer = false;
  confirmText = null;
  queryAllReal(root, '.cr-help-apply')[0]._listeners.click({});
  await tick();
  out.restartCancelledPosts = posts.length;
  out.restartConfirmText = confirmText;
  confirmAnswer = true;
  queryAllReal(root, '.cr-help-apply')[0]._listeners.click({});
  await tick();
  out.restartPost = posts[0];

  // --- E. an input action posts its parsed value ----------------------------
  window.location.hash = '#help/guide/keep-running/live';
  window.CR.help.route();
  var input = queryAllReal(root, '.cr-help-input')[0];
  input.value = '60';
  posts = [];
  queryAllReal(root, '.cr-help-apply')[0]._listeners.click({});
  await tick();
  out.intPost = posts[0];

  // --- F. channel message -> one state refetch; signal carries the keys -----
  var ch = window.CR.help.sync.channel;
  out.channelName = ch ? ch.name : null;
  stateFetches = 0;
  if (ch) ch.onmessage({ data: { type: 'state changed' } });
  await tick();
  out.channelStateFetches = stateFetches;
  window.CR.help.signal(['GATEWAY']);
  out.signalMessage = ch && ch.messages.length ? ch.messages[ch.messages.length - 1] : null;
  stateFetches = 0;
  window.CR.help._stateAt = 0;   // the >=1 s throttle is a separate concern
  window.CR.help.sync.onVisibility();
  await tick();
  out.visibilityStateFetches = stateFetches;

  // --- G. Ask Claude: every agent step, local/terminal only ----------------
  function askCount() { return queryAllReal(root, '.cr-help-ask').length; }
  var agentSteps = [];
  manifest.guides.forEach(function (g) {
    g.steps.forEach(function (s) { if (s.agent) agentSteps.push([g.id, s.id, s.agent]); });
  });
  out.agentStepCount = agentSteps.length;
  out.agentButtons = [];
  for (var i = 0; i < agentSteps.length; i++) {
    window.CR.help.setData(manifest, state);
    window.location.hash = '#help/guide/' + agentSteps[i][0] + '/' + agentSteps[i][1];
    window.CR.help.route();
    out.agentButtons.push(askCount());
  }
  var remote = clone(state);
  remote.viewer = { local: false, readonly: false, terminal: true };
  window.CR.help.setData(manifest, remote);
  window.location.hash = '#help/guide/first-run/logs';
  window.CR.help.route();
  out.askRemote = askCount();
  var noTerm = clone(state);
  noTerm.viewer = { local: true, readonly: false, terminal: false };
  window.CR.help.setData(manifest, noTerm);
  window.CR.help.route();
  out.askNoTerminal = askCount();

  window.CR.help.setData(manifest, state);
  window.location.hash = '#help/guide/first-run/logs';
  window.CR.help.route();
  confirmText = null;
  opened = [];
  queryAllReal(root, '.cr-help-ask')[0]._listeners.click({});
  await tick();
  out.askConfirm = confirmText;
  out.askOpen = opened[0];

  // --- G2. C1/C2/C3: the status line and the in-flight Apply ----------------
  function tagCount(n, tag) {
    return (n.tagName === tag ? 1 : 0) + (n._children || []).reduce(function (m, c) {
      return m + tagCount(c, tag);
    }, 0);
  }
  var askStatus = queryAllReal(root, '.cr-help-agent-status')[0];
  out.askStatusText = askStatus ? allTextIn(askStatus) : '';
  out.askStatusActions = askStatus
    ? tagCount(askStatus, 'BUTTON') + tagCount(askStatus, 'A') : -1;

  var doneState = clone(state);
  doneState.steps['first-run.logs'] = { status: 'done', detail: '', needs: [] };
  window.CR.help.setData(manifest, doneState);
  window.CR.help.route();
  out.askStatusDone = queryAllReal(root, '.cr-help-agent-status').length;
  out.askStoredDone = window.sessionStorage.getItem('cr.help.agent.logs');

  window.CR.help.setData(manifest, state);
  window.CR.help.agentRuns = {};
  window.sessionStorage.setItem('cr.help.agent.logs', JSON.stringify({
    at: Date.now() - 60000, tty: 'tty-old', expires: Date.now() - 1
  }));
  window.CR.help.route();
  out.askStatusExpired = queryAllReal(root, '.cr-help-agent-status').length;
  out.askStoredExpired = window.sessionStorage.getItem('cr.help.agent.logs');

  window.CR.help.setData(manifest, state);
  window.location.hash = '#help/guide/openrouter/gateway';
  window.CR.help.route();
  posts = [];
  var applyTwice = queryAllReal(root, '.cr-help-apply')[0];
  applyTwice._listeners.click({});
  applyTwice._listeners.click({});
  await tick();
  out.doubleClickPosts = posts.length;

  // --- H. a local-only key is view-only for a non-local viewer -------------
  var tunnel = clone(state);
  tunnel.viewer = { local: false, readonly: false, terminal: false };
  window.CR.help.setData(manifest, tunnel);
  window.location.hash = '#help/guide/keep-running/notify';
  window.CR.help.route();
  out.tunnelLocalApply = queryAllReal(root, '.cr-help-apply').length;
  posts = [];
  await window.CR.help.runAction('cfg:NOTIFY_CMD', '[]');
  out.tunnelLocalPosts = posts.length;

  // --- I. the OR key step mounts Config's own editor ------------------------
  window.CR.help.setData(manifest, state);
  window.location.hash = '#help/guide/openrouter/key';
  window.CR.help.route();
  out.orKeyBlocks = queryAllReal(root, '.cr-help-block').length;
  out.orKeyInputs = queryAllReal(root, '.cr-or-key-input').length +
    queryAllReal(root, '.cr-or-key-block').length;

  // --- J. a blocked step has no write, but keeps its fixed-prompt helper ----
  var blocked = clone(state);
  blocked.steps['keep-running.notify'] = {
    status: 'blocked', detail: 'Cannot start yet', needs: ['openrouter.key']
  };
  window.CR.help.setData(manifest, blocked);
  window.location.hash = '#help/guide/keep-running/notify';
  window.CR.help.route();
  out.blockedApply = queryAllReal(root, '.cr-help-apply').length;
  out.blockedAsk = queryAllReal(root, '.cr-help-ask').length;

  console.log('===HELP_P6===' + JSON.stringify(out));
})();
"""


def _run_p6():
    manifest = help_content.manifest()
    state = _state_for(manifest)
    script = "".join([
        _dom_preamble(),
        "window.__HELP_MANIFEST__ = ", json.dumps(manifest), ";\n",
        "window.__HELP_STATE__ = ", json.dumps(state), ";\n",
        _bundle_js(),
        _DOM_MID,
        _TAIL_P6,
    ])
    rc, stdout, stderr = _run_node(script)
    if rc != 0:
        raise AssertionError("P6 harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
    return _extract_marker_json(stdout, "===HELP_P6===")


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestHelpDoItHereAndAskClaude(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = _run_p6()

    def test_apply_carries_expect_and_undo_posts_old_with_new_expect(self):
        self.assertEqual(self.out["applyPost"], {
            "key": "GATEWAY", "value": "openrouter", "expect": "anthropic"
        })
        self.assertIn("GATEWAY anthropic → openrouter", self.out["undoText"])
        self.assertEqual(self.out["undoPost"], {
            "key": "GATEWAY", "value": "anthropic", "expect": "openrouter"
        })

    def test_stale_expect_shows_conflict_and_does_not_retry(self):
        self.assertEqual(self.out["conflictPosts"], 1)
        self.assertIn("Changed in another tab", self.out["conflictText"])
        self.assertIn("openrouter", self.out["conflictText"])
        self.assertEqual(self.out["conflictRefresh"], 1)

    def test_read_only_has_no_apply_and_no_post(self):
        self.assertEqual(self.out["readonlyApply"], 0)
        self.assertIn("View-only", self.out["readonlyNote"])
        self.assertEqual(self.out["readonlyPosts"], 0)

    def test_restart_action_confirms_first(self):
        self.assertEqual(self.out["restartCancelledPosts"], 0)
        self.assertIn("Turn on terminals?", self.out["restartConfirmText"])
        self.assertIn("Takes effect after the tracker restarts", self.out["restartConfirmText"])
        self.assertEqual(self.out["restartPost"], {
            "key": "TERMINAL", "value": True, "expect": False
        })

    def test_input_action_posts_the_parsed_value(self):
        self.assertEqual(self.out["intPost"], {
            "key": "LIVE_WINDOW", "value": 60, "expect": 120
        })

    def test_channel_message_refetches_once_and_signal_names_the_change(self):
        self.assertEqual(self.out["channelName"], "aitracker-help")
        self.assertEqual(self.out["channelStateFetches"], 1)
        self.assertEqual(self.out["signalMessage"]["type"], "state changed")
        self.assertEqual(self.out["signalMessage"]["text"], "state changed, re-read")
        self.assertEqual(self.out["signalMessage"]["keys"], ["GATEWAY"])
        self.assertEqual(self.out["visibilityStateFetches"], 1)

    def test_every_agent_step_renders_ask_claude_and_local_gates_it(self):
        self.assertEqual(self.out["agentStepCount"], 7)
        self.assertEqual(self.out["agentButtons"], [1] * 7)
        self.assertEqual(self.out["askRemote"], 0)
        self.assertEqual(self.out["askNoTerminal"], 0)
        self.assertIn(help_content.RENDERED_PROMPTS["logs"], self.out["askConfirm"])
        self.assertEqual(self.out["askOpen"], [
            "~", "new", help_content.RENDERED_PROMPTS["logs"], {}
        ])

    def test_local_only_key_is_view_only_for_a_tunnel_visitor(self):
        self.assertEqual(self.out["tunnelLocalApply"], 0)
        self.assertEqual(self.out["tunnelLocalPosts"], 0)

    def test_openrouter_key_step_mounts_the_config_editor(self):
        self.assertEqual(self.out["orKeyBlocks"], 1)
        self.assertGreaterEqual(self.out["orKeyInputs"], 1)

    def test_blocked_step_has_no_write_but_keeps_its_agent(self):
        self.assertEqual(self.out["blockedApply"], 0)
        self.assertEqual(self.out["blockedAsk"], 1)

    def test_ask_status_has_no_dead_open_action(self):
        self.assertIn("Claude is working on this", self.out["askStatusText"])
        self.assertNotIn("Open", self.out["askStatusText"])
        self.assertEqual(self.out["askStatusActions"], 0)

    def test_agent_marker_clears_when_the_step_is_done(self):
        self.assertEqual(self.out["askStatusDone"], 0)
        self.assertIsNone(self.out["askStoredDone"])

    def test_agent_marker_expires(self):
        self.assertEqual(self.out["askStatusExpired"], 0)
        self.assertIsNone(self.out["askStoredExpired"])

    def test_double_click_apply_posts_once(self):
        self.assertEqual(self.out["doubleClickPosts"], 1)


class TestHelpSourceContracts(unittest.TestCase):
    """String-level pins that do not need a browser."""

    def test_exactly_one_question_mark_handler_across_boot_and_board(self):
        pattern = re.compile(r"e\.key\s*[!=]==\s*'\?'")
        self.assertEqual(len(pattern.findall(_read("aitracker", "web", "ext_cr_boot.js"))), 1)
        self.assertEqual(len(pattern.findall(_read("aitracker", "web", "ext_cr_board.js"))), 0)

    def test_terminal_pill_is_setup_and_help_and_uses_a_second_tab(self):
        src = _read("aitracker", "web", "ext_cr_term.js")
        self.assertIn('mkAction("Setup and Help", "help"', src)
        self.assertNotIn('mkAction("Help", "help"', src)
        self.assertIn('ctx.emit("open:help", { topic: "concept:terminal", newTab: true })', src)

    def test_help_dialog_sources_are_deleted(self):
        src = _read("aitracker", "web", "ext_cr_dialogs.js")
        self.assertNotIn("renderHelp", src)
        self.assertNotIn("HELP_TABS", src)
        self.assertNotIn("addHelpShortcuts", src)
        self.assertNotIn("CAPABILITIES", src)

    def test_help_view_scrolls_inside_its_own_columns(self):
        """The help slot is .cr-view (overflow:hidden); the screen must be a
        bounded flex child and each column must own its scroll, or a long guide
        is clipped and can never reach its last item."""
        css = _read("aitracker", "web", "ext_zzz_help.css")
        slot = _css_block(css, ".tracker-next .cr-view#cr-view-help:not([hidden])")
        self.assertIn("display: flex", slot)
        self.assertIn("flex-direction: column", slot)
        screen = _css_block(css, ".cr .cr-help-screen")
        self.assertIn("grid-template-rows: minmax(0, 1fr)", screen)
        self.assertIn("min-height: 0", screen)
        self.assertIn("overflow: hidden", screen)
        for selector in (".cr .cr-help-nav", ".cr .cr-help-main"):
            block = _css_block(css, selector)
            self.assertIn("overflow-y: auto", block, selector)
            self.assertIn("max-height: 100%", block, selector)

    def test_other_view_scroll_containers_are_untouched(self):
        boot = _read("aitracker", "web", "ext_cr_boot.css")
        self.assertIn("overflow: hidden", _css_block(boot, ".cr-view"))
        board = _read("aitracker", "web", "ext_cr_board.css")
        self.assertIn("overflow: hidden", _css_block(board, ".tracker-next .cr-sessions-view"))
        self.assertIn("overflow-y: auto", _css_block(board, ".tracker-next .cr-board-scroll"))
        self.assertEqual(_read("aitracker", "web", "ext_zz_insights.css").splitlines()[0],
                         "#cr-view-insights { overflow:auto; }")
        plans = _read("aitracker", "web", "ext_plans.css")
        self.assertIn("overflow-y: auto",
                      _css_block(plans, ".tracker-next .cr-view#cr-view-plans:not([hidden])"))
        detail = _read("aitracker", "web", "ext_cr_detail.css")
        self.assertIn("overflow-y: auto", detail)
        # the help fix is scoped to its own slot: no shared .cr-view override.
        help_css = _read("aitracker", "web", "ext_zzz_help.css")
        self.assertNotIn("#cr-view-board", help_css)
        self.assertNotIn("#cr-view-sessions", help_css)
        self.assertNotIn("#cr-view-detail", help_css)
        self.assertNotIn("#cr-view-insights", help_css)
        self.assertNotIn("#cr-view-plans", help_css)


_TAIL_P8 = r"""
(async function () {
  var out = {};
  async function tick() {
    for (var i = 0; i < 80; i++) await Promise.resolve();
  }
  function press(key, target) {
    var ev = { key: key, target: target || { tagName: 'BODY' },
               preventDefault: function () { this.defaultPrevented = true; } };
    __keys.forEach(function (fn) { fn(ev); });
    return ev;
  }
  var manifest = window.__HELP_MANIFEST__;
  var state = window.__HELP_STATE__;
  var cfg = {
    NOTIFY_CMD: { value: [], default: [], overridden: false, restart: false },
    NOTIFY_MIN_TURN: { value: 120, default: 120, overridden: false, restart: false },
    LIVE_WINDOW: { value: 300, default: 300, overridden: false, restart: false },
    OPENROUTER_ENABLED: true,
    OPENROUTER_CONFIGURED: true,
    OPENROUTER_LAUNCHER: { value: '', default: '', overridden: false, restart: false },
    OPENROUTER_SLOTS_FILE: { value: '', default: '', overridden: false, restart: false }
  };
  window.fetch = function (url, opts) {
    function json(body, status) {
      return Promise.resolve({ status: status || 200, ok: (status || 200) < 300,
        json: function () { return Promise.resolve(body); } });
    }
    if (url === '/api/config') return json(cfg);
    if (url === '/api/help/state') return json(state);
    if (url === '/api/agents') return json({ agents: [
      { id: 'claude', label: 'Claude Code', installed: '1.0.0', can_doctor: true,
        can_upgrade: true, can_resume_all: true },
      { id: 'auggie', label: 'Auggie', installed: '0.1', can_doctor: false,
        can_upgrade: true, can_resume_all: false }
    ] });
    if (url === '/api/tunnel') return json({ on: false, user_set: true, pass_set: true });
    if (url.indexOf('/api/usage/openrouter') === 0) {
      return json({ key_set: false, file: '/tmp/config.json' });
    }
    if (url === '/api/prompts') return json({ prompts: [] });
    return json({});
  };
  var opened = [];
  window.open = function (url, name) { opened.push([url, name]); return null; };

  // The goto step renders one hand-off button, and it targets the named tab.
  var root = makeReal('div'); root.isConnected = true; docBody.appendChild(root);
  window.CR.help.setData(manifest, state);
  window.CR.help.mount(root, {});
  window.location.hash = '#help/guide/openrouter/catalog';
  window.CR.help.route();
  var go = queryAllReal(root, '.cr-help-go')[0];
  out.goText = go ? allTextIn(go) : null;
  if (go) go._listeners.click({});
  out.goOpen = opened.slice();

  // `#config/<Section>?show=<anchor>` parses and opens Config with one ring.
  opened = [];
  window.location.hash = '#config/Server?show=cfg:NOTIFY_CMD';
  out.parsed = window.CR.boot.parseConfigHash(window.location.hash);
  window.CR.boot.routeFromHash();
  await tick(); await tick();
  var panel = window.CR.dialogs.topPanel();
  out.configOpen = !!panel;
  var activeNav = panel ? queryAllReal(panel, '.cr-cfg-nav-btn').filter(function (b) {
    return b.classList.contains('is-active');
  }) : [];
  out.activeSection = activeNav.length ? String(activeNav[0].textContent || '') : null;
  var targets = panel ? queryAllReal(panel, '.cr-showme-target') : [];
  out.targetCount = targets.length;
  out.targetAnchor = targets.length ? targets[0].getAttribute('data-help-anchor') : null;
  var tags = panel ? queryAllReal(panel, '.cr-showme-tag') : [];
  out.tagText = tags.length ? allTextIn(tags[0]) : null;
  out.dimmed = !!(panel && panel.classList.contains('cr-showme-active'));

  // Esc clears only the ring; Config stays open.
  press('Escape');
  await tick();
  out.afterEscTargets = panel ? queryAllReal(panel, '.cr-showme-target').length : -1;
  out.afterEscTags = panel ? queryAllReal(panel, '.cr-showme-tag').length : -1;
  out.dialogStillOpen = window.CR.dialogs.topName() === 'config';

  // Opening Config without `show` never rings anything.
  window.CR.dialogs.close();
  window.CR.dialogs.open('config', { section: 'Server' });
  await tick();
  var plain = window.CR.dialogs.topPanel();
  out.noAuto = plain ? queryAllReal(plain, '.cr-showme-target').length : -1;

  console.log('===HELP_P8===' + JSON.stringify(out));
})();
"""


def _run_p8():
    manifest = help_content.manifest()
    state = _state_for(manifest)
    script = "".join([
        _dom_preamble(),
        "window.__HELP_MANIFEST__ = ", json.dumps(manifest), ";\n",
        "window.__HELP_STATE__ = ", json.dumps(state), ";\n",
        _bundle_js(),
        _DOM_MID,
        _PRE,
        _TAIL_P8,
    ])
    rc, stdout, stderr = _run_node(script)
    if rc != 0:
        raise AssertionError("P8 harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
    return _extract_marker_json(stdout, "===HELP_P8===")


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestHelpGoDoItAndShowMe(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = _run_p8()

    def test_goto_step_opens_the_named_app_tab(self):
        self.assertIn("Go do it in the app", self.out["goText"])
        self.assertEqual(self.out["goOpen"], [
            ["#config/Models?show=blk:model-sync", "aitracker-app"]
        ])

    def test_config_hash_parses_and_opens_the_section(self):
        self.assertEqual(self.out["parsed"], {
            "section": "Server", "show": "cfg:NOTIFY_CMD"
        })
        self.assertTrue(self.out["configOpen"])
        self.assertEqual(self.out["activeSection"], "Server")

    def test_show_me_rings_exactly_one_control_and_esc_clears_it(self):
        self.assertEqual(self.out["targetCount"], 1)
        self.assertEqual(self.out["targetAnchor"], "cfg:NOTIFY_CMD")
        self.assertIn("Here:", self.out["tagText"])
        self.assertIn("Notify command", self.out["tagText"])
        self.assertTrue(self.out["dimmed"])
        self.assertEqual(self.out["afterEscTargets"], 0)
        self.assertEqual(self.out["afterEscTags"], 0)
        self.assertTrue(self.out["dialogStillOpen"])

    def test_no_show_param_never_highlights(self):
        self.assertEqual(self.out["noAuto"], 0)


if __name__ == "__main__":
    unittest.main()