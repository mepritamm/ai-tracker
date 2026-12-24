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
out.detailHash = window.location.hash;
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
                         [["#help/topic/config:terminal", "aitracker-help"]])

    def test_question_mark_on_a_view_opens_in_place(self):
        self.assertEqual(self.out["detailHash"], "#help/topic/view:detail")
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
        self.assertEqual(self.out["classicUi"], "next")


_TAIL_P4 = r"""
var out = {};
var manifest = window.__HELP_MANIFEST__;
var state = window.__HELP_STATE__;

// --- one index, shared by the help screen and ⌘K ----------------------------
var entries = window.CR.help.buildIndex(manifest, state.cfg, {edits: manifest.edits});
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
var editedEntries = window.CR.help.buildIndex(manifest, state.cfg, {
  edits: {'topic:view:board': {fields: ['title']}}
});
var edited = window.CR.help.search(editedEntries, '@edited', {});
out.editedIds = edited.map(function (r) { return r.id; });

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

    def test_edited_filter_uses_override_targets(self):
        self.assertEqual(self.out["editedIds"], ["view:board"])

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


_TAIL_P5 = r"""
(async function () {
  var out = {};
  var manifest = window.__HELP_MANIFEST__;
  var state = window.__HELP_STATE__;
  async function tick() {
    for (var i = 0; i < 40; i++) await Promise.resolve();
  }
  function clone(o) { return JSON.parse(JSON.stringify(o)); }
  function itemFor(target) {
    var kind = target.split(':')[0];
    var ident = target.slice(kind.length + 1);
    if (kind === 'topic') {
      return clone(manifest.topics.filter(function (t) { return t.id === ident; })[0]);
    }
    if (kind === 'guide') {
      return clone(manifest.guides.filter(function (g) { return g.id === ident; })[0]);
    }
    if (kind === 'step') {
      var dot = ident.indexOf('.');
      var gid = ident.slice(0, dot), sid = ident.slice(dot + 1);
      var g = manifest.guides.filter(function (x) { return x.id === gid; })[0];
      return clone(g.steps.filter(function (s) { return s.id === sid; })[0]);
    }
    return { id: ident, text: manifest.hints[ident] };
  }
  function responseFor(target, field, value) {
    var item = itemFor(target);
    if (target.indexOf('hint:') === 0) item.text = value;
    else item[field] = value;
    return {
      status: 200,
      body: {
        ok: true, version: 'v2', item: item,
        edits: { fields: [field], at: 2, builtin_changed: false }
      }
    };
  }
  var posts = [];
  var queue = [];
  var savedFetch = window.fetch;
  window.fetch = function (url, opts) {
    var payload = {};
    try { payload = JSON.parse(opts.body); } catch (e) {}
    posts.push({ url: url, payload: payload });
    var r = queue.length ? queue.shift() : (function () {
      var item = itemFor(payload.target);
      if (payload.field) {
        if (payload.target.indexOf('hint:') === 0) item.text = payload.value;
        else item[payload.field] = payload.value;
      }
      return {
        status: 200,
        body: {
          ok: true, version: 'v2', item: item,
          edits: payload.reset ? null : { fields: [payload.field], at: 2, builtin_changed: false }
        }
      };
    })();
    return Promise.resolve({
      status: r.status,
      json: function () { return Promise.resolve(r.body); }
    });
  };
  window.confirm = function () { return false; };

  var root = makeReal('div'); root.isConnected = true; docBody.appendChild(root);
  window.CR.help.setData(manifest, state);
  window.CR.help.mount(root, {});

  // --- Save posts only changed fields ---------------------------------------
  window.location.hash = '#help/topic/view:board?edit=1';
  window.CR.help.route();
  out.editFormCount = queryAllReal(root, '.cr-help-editform').length;
  var inputs = queryAllReal(root, '.cr-help-edit-input');
  out.editFields = inputs.map(function (n) {
    return n.getAttribute('data-field');
  }).sort();
  var titleInput = inputs.filter(function (n) {
    return n.getAttribute('data-field') === 'title';
  })[0];
  titleInput.value = 'My board title';
  queue.push(responseFor('topic:view:board', 'title', 'My board title'));
  posts = [];
  queryAllReal(root, '.cr-help-save')[0]._listeners.click({});
  await tick();
  out.savePosts = posts.map(function (p) { return p.payload; });
  out.afterSaveHash = window.location.hash;
  out.afterSaveChip = queryAllReal(root, '.cr-help-chip--edited').map(function (n) {
    return allTextIn(n);
  });
  out.afterSaveTitle = allTextIn(queryAllReal(root, '.cr-help-title')[0]);

  // --- Guide and step edit forms expose only their editable fields ----------
  window.location.hash = '#help/guide/launch/login?edit=1';
  window.CR.help.route();
  out.guideEditFields = queryAllReal(root, '.cr-help-edit-input').map(function (n) {
    return n.getAttribute('data-field');
  }).sort();
  window.location.hash = '#help/guide/launch/login?edit=step';
  window.CR.help.route();
  out.stepEditFields = queryAllReal(root, '.cr-help-edit-input').map(function (n) {
    return n.getAttribute('data-field');
  }).sort();

  // --- Reset asks first, then posts one reset -------------------------------
  manifest.edits['topic:view:board'] = {
    fields: ['title'], at: 1, builtin_changed: false
  };
  window.location.hash = '#help/topic/view:board?edit=1';
  window.CR.help.route();
  posts = [];
  window.confirm = function () { return false; };
  queryAllReal(root, '.cr-help-reset')[0]._listeners.click({});
  await tick();
  out.resetCancelledPosts = posts.length;
  manifest.edits['topic:view:board'] = {
    fields: ['title'], at: 1, builtin_changed: false
  };
  window.location.hash = '#help/topic/view:board?edit=1';
  window.CR.help.route();
  window.confirm = function () { return true; };
  queue.push({
    status: 200,
    body: { ok: true, version: 'v3', item: itemFor('topic:view:board'), edits: null }
  });
  queryAllReal(root, '.cr-help-reset')[0]._listeners.click({});
  await tick();
  out.resetPosts = posts.map(function (p) { return p.payload; });
  out.afterResetChip = queryAllReal(root, '.cr-help-chip--edited').length;

  // --- Non-local viewers get no Edit button ---------------------------------
  var remote = clone(state);
  remote.viewer = { local: false, readonly: false, terminal: true };
  window.CR.help.setData(manifest, remote);
  window.location.hash = '#help/topic/view:board';
  window.CR.help.route();
  out.remoteEditButtons = queryAllReal(root, '.cr-help-edit').length;

  // --- A refused save shows the server's message ----------------------------
  window.CR.help.setData(manifest, state);
  window.location.hash = '#help/topic/view:board?edit=1';
  window.CR.help.route();
  function titleField() {
    return queryAllReal(root, '.cr-help-edit-input').filter(function (n) {
      return n.getAttribute('data-field') === 'title';
    })[0];
  }
  titleField().value = 'Another title';
  queue.push({ status: 403, body: { error: 'Only from the machine running the tracker' } });
  queryAllReal(root, '.cr-help-save')[0]._listeners.click({});
  await tick();
  var err = queryAllReal(root, '.cr-help-edit-error')[0];
  out.errorText = err ? allTextIn(err) : null;
  out.errorVisible = err ? !err.hidden : null;
  titleField().value = 'A third title';
  queue.push({ status: 413, body: { error: 'help edits are full (256 KiB)' } });
  queryAllReal(root, '.cr-help-save')[0]._listeners.click({});
  await tick();
  out.errorText413 = allTextIn(queryAllReal(root, '.cr-help-edit-error')[0]);

  // --- Built-in drift shows the chip and Compare ----------------------------
  manifest.edits['topic:view:board'] = {
    fields: ['body'], at: 1, builtin_changed: true,
    builtin: { body: 'CURRENT BUILT-IN BODY' }
  };
  window.CR.help.setData(manifest, state);
  window.location.hash = '#help/topic/view:board';
  window.CR.help.route();
  out.compareChip = queryAllReal(root, '.cr-help-chip--edited').map(function (n) {
    return allTextIn(n);
  });
  out.compareText = queryAllReal(root, '.cr-help-compare-text').map(function (n) {
    return allTextIn(n);
  });
  delete manifest.edits['topic:view:board'];

  // --- An edited hint appears on the next showView --------------------------
  window.CR.help.setData(manifest, state);
  window.location.hash = '#help';
  window.CR.help.route();
  function hintRow() {
    return queryAllReal(root, '.cr-help-hint-row').filter(function (n) {
      return n.getAttribute('data-hint') === 'board';
    })[0];
  }
  hintRow().querySelectorAll('.cr-help-edit')[0]._listeners.click({});
  var row = hintRow();
  out.hintEditFields = row.querySelectorAll('.cr-help-edit-input').map(function (n) {
    return n.getAttribute('data-field');
  });
  var hintInput = row.querySelectorAll('.cr-help-edit-input')[0];
  hintInput.value = 'Edited first-visit hint';
  queue.push(responseFor('hint:board', 'text', 'Edited first-visit hint'));
  posts = [];
  row.querySelectorAll('.cr-help-save')[0]._listeners.click({});
  await tick();
  out.hintSavePosts = posts.map(function (p) { return p.payload; });
  window.fetch = savedFetch;
  window.CR.boot.ensureMounted();
  var slots = window.CR.board.viewSlots();
  window.CR.boot.showView('board');
  var hintText = slots.board.querySelectorAll('.cr-hint-text')[0];
  out.editedHint = hintText ? allTextIn(hintText) : null;

  // --- Phone drawers --------------------------------------------------------
  window.CR.help.mount(root, {});
  window.location.hash = '#help/guide/launch/login';
  window.CR.help.route();
  var toggle = queryAllReal(root, '.cr-help-navtoggle')[0];
  var screen = queryAllReal(root, '.cr-help-screen')[0];
  out.navToggleText = allTextIn(toggle);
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
class TestHelpEditing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.out = _run_p5()

    def test_save_posts_only_changed_fields(self):
        self.assertEqual(self.out["editFormCount"], 1)
        self.assertEqual(self.out["editFields"], ["body", "summary", "title"])
        self.assertEqual(self.out["savePosts"], [{
            "target": "topic:view:board", "field": "title", "value": "My board title"
        }])
        self.assertEqual(self.out["afterSaveHash"], "#help/topic/view:board")
        self.assertEqual(self.out["afterSaveChip"], ["Edited"])
        self.assertEqual(self.out["afterSaveTitle"], "My board title")

    def test_guide_and_step_edit_fields_follow_the_server_allowlist(self):
        self.assertEqual(self.out["guideEditFields"], ["summary", "title"])
        self.assertEqual(self.out["stepEditFields"], ["body", "title"])

    def test_reset_requires_confirm_and_posts_target_reset(self):
        self.assertEqual(self.out["resetCancelledPosts"], 0)
        self.assertEqual(self.out["resetPosts"], [{"target": "topic:view:board", "reset": True}])
        self.assertEqual(self.out["afterResetChip"], 0)

    def test_non_local_viewer_has_no_edit_button(self):
        self.assertEqual(self.out["remoteEditButtons"], 0)

    def test_refused_save_shows_the_server_message(self):
        self.assertIn("Only from the machine running the tracker", self.out["errorText"])
        self.assertTrue(self.out["errorVisible"])
        self.assertIn("help edits are full", self.out["errorText413"])

    def test_builtin_drift_shows_chip_and_compare(self):
        self.assertEqual(self.out["compareChip"],
                         ["Edited · built-in text changed since"])
        self.assertEqual(self.out["compareText"], ["CURRENT BUILT-IN BODY"])

    def test_edited_hint_shows_on_the_next_view(self):
        self.assertEqual(self.out["hintEditFields"], ["text"])
        self.assertEqual(self.out["hintSavePosts"], [{
            "target": "hint:board", "field": "text", "value": "Edited first-visit hint"
        }])
        self.assertIn("Edited first-visit hint", self.out["editedHint"])

    def test_phone_nav_and_step_drawers_toggle(self):
        self.assertEqual(self.out["navToggleText"], "☰ Help")
        self.assertTrue(self.out["navOpen"])
        self.assertIn("Step ", self.out["stepbarText"])
        self.assertTrue(self.out["stepsOpen"])
        self.assertTrue(self.out["navClosedBySteps"])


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


if __name__ == "__main__":
    unittest.main()