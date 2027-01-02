"""Model picker SPA (S8): the baked page carries the picker hooks and every changed JS file still parses
(a throw or syntax error in one ext_* file silently kills every later file; make check otherwise misses it)."""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from bob import page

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

    def test_picker_and_resume_fire_proxy_check_but_load_does_not(self):
        src = open(os.path.join(_WEB, "ext_models.js"), encoding="utf-8").read()
        # the only proxy-check fetch is inside the fire-and-forget helper, so load() never starts one inline
        self.assertEqual(src.count("/api/models/proxy-check?wrapper="), 1)
        # the New-session picker fires it when the wrapper (initial or a changed selection) is a mix wrapper
        self.assertIn("if (w.kind === 'mix') fireProxyCheck(w.path)", src)          # resume dialog
        self.assertIn("kind === 'mix') fireProxyCheck(mw.path)", src)                # picker select change
        self.assertIn("kind === 'mix') fireProxyCheck(mw0.path)", src)               # picker open

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_gateway_guess_skips_picker_even_when_forced(self):
        script = r'''
        global.window = {};
        global.document = {createElement: function () { throw new Error('picker opened'); }};
        global.fetch = function () { return Promise.resolve({ok: true, json: function () {
          return Promise.resolve({silent_gateway: true, wrapper: {path: '/gateway', confidence: 'guess', error: ''}});
        }}); };
        eval(require('fs').readFileSync(process.argv[1], 'utf8'));
        window.ExtModels.resumeChoice('session', true).then(function (v) {
          if (!v || v.resume_gateway_path !== '/gateway') process.exit(2);
        }).catch(function (e) { console.error(e); process.exit(1); });
        '''
        r = subprocess.run(["node", "-e", script, os.path.join(_WEB, "ext_models.js")], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_gateway_resume_sends_the_visible_chip_path(self):
        script = r'''
        global.window = {};
        global.document = {querySelectorAll: function (selector) {
          if (selector !== '.wrapchip[data-wrap-head="1"]') throw new Error('wrong selector: ' + selector);
          return [{hidden: false, offsetParent: {}, dataset: {sessionId: 'session', wrapperPath: '/shown', silentGateway: '1'}}];
        }};
        global.fetch = function () { return Promise.resolve({ok: true, json: function () {
          return Promise.resolve({silent_gateway: false, wrapper: {path: 'claude', confidence: 'exact', error: ''}});
        }}); };
        eval(require('fs').readFileSync(process.argv[1], 'utf8'));
        window.ExtModels.resumeChoice('session', false).then(function (v) {
          if (!v || v.resume_gateway_path !== '/shown') process.exit(2);
        }).catch(function (e) { console.error(e); process.exit(1); });
        '''
        r = subprocess.run(["node", "-e", script, os.path.join(_WEB, "ext_models.js")], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_cr_references_only_defined_extmodels_exports(self):
        # every EM.<name> / window.ExtModels.<name> reference in the CR files must be a defined export of
        # ext_models.js — a dangling one (e.g. onModelsMount before it was wired through the event bus) throws
        # at runtime and breaks Config -> Models.
        script = r'''
        global.window = {};
        global.document = {createElement: function () { throw new Error('no DOM at load'); }};
        eval(require('fs').readFileSync(process.argv[1], 'utf8'));
        var exports = Object.keys(window.ExtModels);
        var missing = [];
        [process.argv[2], process.argv[3]].forEach(function (f) {
          var src = require('fs').readFileSync(f, 'utf8');
          var re = /(?:EM|window\.ExtModels)\.([A-Za-z_$][\w$]*)/g, m;
          while ((m = re.exec(src)) !== null) {
            if (exports.indexOf(m[1]) === -1 && missing.indexOf(m[1]) === -1) missing.push(m[1]);
          }
        });
        if (missing.length) { console.error('undefined ExtModels refs: ' + missing.join(',')); process.exit(1); }
        '''
        r = subprocess.run(["node", "-e", script, os.path.join(_WEB, "ext_models.js"),
                            os.path.join(_WEB, "ext_cr_dialogs.js"), os.path.join(_WEB, "ext_cr_boot.js")],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_models_changed_listener_bound_once_not_per_render(self):
        # B2 HIGH: the bob:models:changed listener must be bound ONCE at module scope, never re-registered inside
        # modelsSection() (which re-runs on every render -> exponential leak). Load the module with a counting
        # document.addEventListener and assert exactly one registration; then assert the render path (modelsSection)
        # no longer registers it, so re-rendering the section can never grow the count.
        script = r'''
        global.window = {};
        global._regs = [];
        global.document = {
          createElement: function () { throw new Error('no DOM at load'); },
          addEventListener: function (n, f) { global._regs.push(n); }
        };
        eval(require('fs').readFileSync(process.argv[1], 'utf8'));
        var count = global._regs.filter(function (n) { return n === 'bob:models:changed'; }).length;
        var src = require('fs').readFileSync(process.argv[1], 'utf8');
        var a = src.indexOf('function modelsSection() {');
        var b = src.indexOf('function renderSection() {', a);
        var body = src.slice(a, b);
        var inSection = body.indexOf("addEventListener('bob:models:changed'") >= 0
                     || body.indexOf('addEventListener("bob:models:changed"') >= 0;
        console.log(JSON.stringify({count: count, inSection: inSection}));
        '''
        r = subprocess.run(["node", "-e", script, os.path.join(_WEB, "ext_cr_dialogs.js")],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[:600])
        out = json.loads(r.stdout)
        self.assertEqual(out["count"], 1)          # bound once, at module scope
        self.assertFalse(out["inSection"])         # the render path never re-registers it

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

_STUB = r"""
function mk(tag) {
  var e = {tag: tag, children: [], listeners: {}, value: "", open: false, textContent: "", className: "", disabled: false};
  e.appendChild = function (c) { e.children.push(c); if (tag === "select" && c.tag === "option" && e.children.length === 1) e.value = c.value; return c; };
  e.setAttribute = function (n, v) { e[n] = v; };
  e.addEventListener = function (n, f) { (e.listeners[n] = e.listeners[n] || []).push(f); };
  e.fire = function (n) { (e.listeners[n] || []).forEach(function (f) { f(); }); };
  e.querySelector = function (sel) { var f = null; (function w(x) { x.children.forEach(function (c) { if (!f && c.className === sel.slice(1)) f = c; w(c); }); })(e); return f; };
  return e;
}
global.window = {}; global.document = {createElement: mk};
global.fetch = function () { return Promise.resolve({ok: true, json: function () { return Promise.resolve(DATA); }}); };
var DATA = %s;
eval(require("fs").readFileSync(process.argv[2], "utf8"));
var host = mk("div"), m = window.ExtModels.mount(host), det = host.children[0];
var out = {};
out.closed = m.get();
det.open = true; det.fire("toggle");
setTimeout(function () {
  out.untouched = m.get();
  det.open = false; out.collapsed = m.get();
  console.log(JSON.stringify(out));
}, 20);
"""


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestPickerGet(unittest.TestCase):
    def run_stub(self, data):
        import json
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(_STUB % json.dumps(data))
        self.addCleanup(os.unlink, fh.name)
        r = subprocess.run(["node", fh.name, os.path.join(_WEB, "ext_models.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[:400])
        return json.loads(r.stdout)

    def test_open_untouched_picker_sends_displayed_default(self):
        out = self.run_stub({"wrappers": [{"path": "/b/w1", "name": "w1", "pickable": ["implementer"], "servable_by_role": {"implementer": ["m-1"]}}],
                             "roles": [{"id": "implementer", "label": "Sonnet-tier", "tier": "sonnet"}],
                             "defaults": {"wrapper": "/b/w1", "picker_wrapper": "/b/w1", "roles": {"implementer": "m-1"}}})
        self.assertIsNone(out["closed"])
        self.assertIsNone(out["collapsed"])
        self.assertEqual(out["untouched"], {"wrapper": "/b/w1", "roles": {"implementer": "m-1"}})

    def test_open_picker_on_plain_option_sends_explicit_opt_out(self):
        out = self.run_stub({"wrappers": [{"path": "/b/w1", "name": "w1", "pickable": [], "servable": []}], "roles": [],
                             "defaults": {"wrapper": "", "picker_wrapper": "", "roles": {}}})
        self.assertEqual(out["untouched"], {"wrapper": "", "roles": {}})

    def test_scanning_true_then_false_ends_rendered_with_wrappers(self):
        import json
        js = r"""
global.window = {}; global.document = {createElement: function (t) { return {tag: t, children: [], appendChild: function () {}, addEventListener: function () {}}; }};
var seq = [{scanning: true, wrappers: []}, {scanning: false, wrappers: [{path: "/b/w1", name: "w1"}]}], calls = 0;
global.fetch = function () { var d = seq[Math.min(calls++, seq.length - 1)]; return Promise.resolve({ok: true, json: function () { return Promise.resolve(d); }}); };
var realST = setTimeout; global.setTimeout = function (f) { return realST(f, 1); };
eval(require("fs").readFileSync(process.argv[2], "utf8"));
var EM = window.ExtModels, last = null, paints = 0;
function repaint() { EM.load(function (j) { last = j; paints++; EM.watchScan(j, function () { return true; }, repaint); }, true); }
repaint();
realST(function () { console.log(JSON.stringify({scanning: last.scanning, n: last.wrappers.length, paints: paints, fetches: calls})); }, 200);
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(js)
        self.addCleanup(os.unlink, fh.name)
        r = subprocess.run(["node", fh.name, os.path.join(_WEB, "ext_models.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[:400])
        out = json.loads(r.stdout)
        self.assertEqual((out["scanning"], out["n"], out["fetches"]), (False, 1, 2))

    def test_scanning_response_is_not_cached(self):
        src = open(os.path.join(_WEB, "ext_models.js"), encoding="utf-8").read()
        self.assertIn("!j.error && !j.scanning", src)

    def test_control_room_new_session_mounts_the_same_picker(self):
        dlg = open(os.path.join(_WEB, "ext_cr_dialogs.js"), encoding="utf-8").read()
        term = open(os.path.join(_WEB, "ext_cr_term.js"), encoding="utf-8").read()
        self.assertIn("window.ExtModels.mount(", dlg)
        self.assertIn("payload.onPick(path, mixGet)", dlg)
        self.assertIn("body.wrapper = mx.wrapper", term)
        self.assertEqual(term.count("window.ExtModels.confirmRecreate("), 2)    # new-session spawn + external resume

    def test_plain_wrapper_label_is_server_owned_and_distinct(self):
        from bob import models
        lab = models.plain_entry().get("label")
        self.assertTrue(lab and lab != "plain claude (no wrapper)" and lab != models.PLAIN)
        src = open(os.path.join(_WEB, "ext_models.js"), encoding="utf-8").read()
        self.assertIn("w.label || w.name", src)

    def test_install_and_sync_copy_come_from_the_server_notice(self):
        src = open(os.path.join(_WEB, "ext_models.js"), encoding="utf-8").read()
        self.assertNotIn('install_litellm", confirm_litellm: true', src)
        self.assertIn("restarts on the next launch", src)
        self.assertNotIn("sessions already running are not restarted", src)


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestRoleSavesCompareFirst(unittest.TestCase):
    """CP5: every MIX_ROLES poster edits only the role it changed and sends `expect`."""

    PRELUDE = r"""
eval(require("fs").readFileSync(process.argv[2], "utf8"));
var EM = window.ExtModels;
document.body = mk("body");
var src = require("fs").readFileSync(process.argv[3], "utf8");
function cut(a, b) { var i = src.indexOf(a); return src.slice(i, src.indexOf(b, i) + b.length); }
var h = function (tag, attrs, kids) { var e = mk(tag); attrs = attrs || {}; if (attrs.value != null) e.value = attrs.value; if (attrs.text != null) e.textContent = attrs.text;
  (kids || []).forEach(function (c) { e.appendChild(c); }); return e; };
var RAW = "main=vendor/hidden\ncheap=\nimplementer=claude-sonnet-5-5\nreviewer=claude-fable-5-2";
var posted = [], REPLY = null, repaints = 0;
function post(k, v, cb, expect) { if (k === "MIX_ROLES") posted.push({value: v, expect: expect}); else posted.push({key: k}); var r = REPLY || [true, {value: v}]; cb(r[0], r[1]); }
function fresh() { return {roles: [{id: "implementer", label: "I", tier: "sonnet"}, {id: "reviewer", label: "F", tier: "fable"}],
  defaults: {wrapper: "/b/w", picker_wrapper: "claude", roles: {implementer: "claude-sonnet-5-5"}, roles_raw: RAW},
  wrappers: [{path: "/b/w", name: "w", servable_by_role: {implementer: ["claude-sonnet-5-5", "claude-sonnet-5-6"], reviewer: ["claude-fable-5-2"]}}],
  role_conflicts: {"/b/w": [{role: "implementer", id: "claude-sonnet-5-5", reason: "r", choices: ["claude-sonnet-5-6"]}]}}; }
function roleRow(d) {
  var opts = null; eval(cut("var opts = function", "};"));
  var a = src.indexOf("function (value, onCommit) {", src.indexOf("serverRow('Role defaults'")), e = src.indexOf("return wrap;", a);
  var ctl = new Function("h", "d", "EM", "opts", "postConfigValue", "repaint", "return (" + src.slice(a, e) + " return wrap; });")(h, d, EM, opts, post, function () { repaints++; });
  return ctl(null, function (v, done, write) { write(done); });
}
function change(row, i, v) { var s = all(row, function (n) { return n.tag === "select"; })[i]; s.value = v; s.fire("change"); }
"""

    def run_js(self, body):
        import json
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(_DOM + self.PRELUDE + body)
        self.addCleanup(os.unlink, fh.name)
        r = subprocess.run(["node", fh.name, os.path.join(_WEB, "ext_models.js"), os.path.join(_WEB, "ext_cr_dialogs.js")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[:800])
        return json.loads(r.stdout)

    def test_every_mix_roles_post_sends_expect_and_one_change(self):
        out = self.run_js(r"""
var res = {};
function take(name) { res[name] = posted.filter(function (p) { return !p.key; }); posted.length = 0; }
EM.saveWrapperAndRoles(fresh(), "/b/w", {implementer: "claude-sonnet-5-6"}, post, function () {}); take("wrapper");
var d = fresh(); btn(EM.fixNotice(d, post, function () {}), "Fix")[0].fire("click");
var dlg = document.body.children[document.body.children.length - 1];
all(dlg, function (n) { return n.tag === "select"; })[0].value = "claude-sonnet-5-6"; btn(dlg, "Save")[0].fire("click"); take("fix");
var srv = {cfg: {}}, postConfigValue = post; eval(cut("function setCatalogRole", "\n  }"));
var ctx = {roleDefaults: {}}; setCatalogRole(fresh(), ctx, "implementer", "claude-sonnet-5-6", function () {}); take("catalog");
var row = roleRow(fresh()); change(row, 0, "claude-sonnet-5-6"); take("row");
console.log(JSON.stringify(res));
""")
        want = "main=vendor/hidden\ncheap=\nimplementer=claude-sonnet-5-6\nreviewer=claude-fable-5-2"
        raw = want.replace("sonnet-5-6", "sonnet-5-5")
        for name in ("wrapper", "fix", "catalog", "row"):
            self.assertEqual(out[name], [{"value": want, "expect": raw}], name)
        for name in os.listdir(_WEB):                       # no poster writes the key except through saveRoles
            if name.endswith(".js"):
                with open(os.path.join(_WEB, name), encoding="utf-8") as fh:
                    src = fh.read()
                self.assertNotRegex(src, r"(postConfigValue|saveMix)\('MIX_ROLES'", name)
                self.assertEqual(src.count('post("MIX_ROLES"'), 1 if name == "ext_models.js" else 0, name)

    def test_role_save_keeps_hidden_openrouter_and_blank_roles(self):
        out = self.run_js(r"""
var d = fresh(), res = {};
change(roleRow(d), 1, "");                                       // reviewer back to the wrapper's own
res.blanked = posted[0].value; posted.length = 0;
d = fresh(); REPLY = [false, {error: "changed", current: RAW.replace("vendor/hidden", "vendor/other-tab")}];
change(roleRow(d), 0, "claude-sonnet-5-6");                      // conflict
res.repaints = repaints;
var row = roleRow(d);                                            // the repaint: reloaded roles, the one change kept
res.held = all(row, function (n) { return n.tag === "select"; })[0].value; res.note = text(row);
posted.length = 0; REPLY = null; btn(row, "Save")[0].fire("click");
res.again = posted[0]; res.after = EM.roleSaves.held();
console.log(JSON.stringify(res));
""")
        self.assertEqual(out["blanked"], "main=vendor/hidden\ncheap=\nimplementer=claude-sonnet-5-5")
        self.assertEqual((out["repaints"], out["held"]), (1, "claude-sonnet-5-6"))
        self.assertIn("These roles changed in another tab. Check and save again.", out["note"])
        self.assertEqual(out["again"]["expect"].split("\n")[0], "main=vendor/other-tab")
        self.assertEqual(out["again"]["value"].split("\n")[:3], ["main=vendor/other-tab", "cheap=", "implementer=claude-sonnet-5-6"])
        self.assertIsNone(out["after"])

    def test_the_dialog_post_carries_expect(self):
        out = self.run_js(r"""
var sent = []; global.fetch = function (u, o) { sent.push(JSON.parse(o.body)); return Promise.resolve({ok: true, json: function () { return Promise.resolve({}); }}); };
eval(cut("function postConfigValue", "\n  }"));
postConfigValue("MIX_ROLES", "cheap=a", function () {}, ""); postConfigValue("LIVE_WINDOW", 5, function () {});
console.log(JSON.stringify(sent));
""")
        self.assertEqual(out, [{"key": "MIX_ROLES", "value": "cheap=a", "expect": ""}, {"key": "LIVE_WINDOW", "value": 5}])


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestFallbackNoticeUi(unittest.TestCase):
    """CP6: one grouped notice per launch or job, and "Use this from now on" saves where the pick lives."""

    PRELUDE = r"""
document.body = mk("body"); document.getElementById = function () { return null; };
var sent = [], RAW = "main=vendor/hidden\nopus=claude-opus-5-6\ncheap=";
var REPLIES = {"/api/models": {defaults: {roles_raw: RAW, roles: {}}, roles: [], wrappers: []},
  "/api/session/wrapper?id=s1": {record: {wrapper: "/b/w", roles: {opus: "claude-opus-5-6", cheap: "claude-haiku-5-5"}}}};
global.fetch = function (u, o) { if (o && o.body) sent.push([u, JSON.parse(o.body)]);
  var body = REPLIES[u.split("&")[0].replace("?refresh=1", "")] || {ok: true};
  return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve(body); }}); };
eval(require("fs").readFileSync(process.argv[2], "utf8"));
var EM = window.ExtModels;
function note(over) { return Object.assign({wrapper: "/b/w", role: "opus", label: "Opus-tier", picked: "claude-opus-5-6",
  used: "claude-opus-5-5", reason: "unroutable", saved_in: "bob"}, over || {}); }
function wait() { return new Promise(function (r) { realST(r, 0); }); }
"""

    def run_js(self, body):
        import json
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(_DOM + self.PRELUDE + body)
        self.addCleanup(os.unlink, fh.name)
        r = subprocess.run(["node", fh.name, os.path.join(_WEB, "ext_models.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[:800])
        return json.loads(r.stdout)

    def test_launch_notice_rendered_once(self):
        out = self.run_js(r"""
var res = {tty: "t1", session: "s1", notices: [note(), note({role: "cheap", label: "Haiku-tier", saved_in: "wrapper"})]};
EM.fallbacks.show(res); EM.fallbacks.show(res); EM.fallbacks.show({tty: "t2"});
var shown = document.body.children, t = text(shown[0]);
var job = EM.fallbacks.block([note({sid: "s1"}), note({sid: "s2"})]);
console.log(JSON.stringify({blocks: shown.length, text: t, buttons: btn(shown[0], "Use this from now on").length,
  jobLines: btn(job, "Use this from now on").length, posts: sent.length}));
""")
        self.assertEqual((out["blocks"], out["buttons"], out["jobLines"], out["posts"]), (1, 1, 1, 0))
        for part in ("Opus-tier: claude-opus-5-6", "Using claude-opus-5-5 for this run only.", "Haiku-tier",
                     "Saved in the wrapper"):
            self.assertIn(part, out["text"])

    def test_use_from_now_on_saves_one_role_with_expect(self):
        out = self.run_js(r"""
(async function () {
  var res = {};
  btn(EM.fallbacks.block([note()]), "Use this from now on")[0].fire("click"); await wait(); await wait(); await wait();
  res.bob = sent.slice(); sent.length = 0;
  btn(EM.fallbacks.block([note({saved_in: "session"})], "s1"), "Use this from now on")[0].fire("click"); await wait(); await wait(); await wait();
  res.session = sent.slice(); sent.length = 0;
  var stale = EM.fallbacks.block([note({picked: "claude-opus-4-9"})]);
  btn(stale, "Use this from now on")[0].fire("click"); await wait(); await wait(); await wait();
  res.stale = sent.slice(); res.said = text(stale);
  console.log(JSON.stringify(res));
})();
""")
        self.assertEqual(out["bob"], [["/api/config", {"key": "MIX_ROLES", "expect": "main=vendor/hidden\nopus=claude-opus-5-6\ncheap=",
                                                       "value": "main=vendor/hidden\nopus=claude-opus-5-5\ncheap="}]])
        self.assertEqual(out["session"], [["/api/session/models", {"id": "s1", "wrapper": "/b/w",
                                           "roles": {"opus": "claude-opus-5-5", "cheap": "claude-haiku-5-5"}}]])
        self.assertEqual(out["stale"], [])
        self.assertIn("has changed since", out["said"])


if __name__ == "__main__":
    unittest.main()


_DOM = r"""
function mk(tag) {
  var kids = [], txt = "", L = {}, e = {tag: tag, children: kids, className: "", value: "", disabled: false, open: false, isConnected: true, listeners: {}};
  e.classList = {add: function (c) { L[c] = 1; }, remove: function (c) { delete L[c]; }, contains: function (c) { return !!L[c]; }};
  e.appendChild = function (c) { kids.push(c); return c; };
  e.setAttribute = function (n, v) { e[n] = v; };
  e.querySelector = function (sel) { return all(e, function (x) { return x.className === sel.slice(1); })[0] || null; };
  e.addEventListener = function (t, f) { (e.listeners[t] = e.listeners[t] || []).push(f); };
  e.fire = function (t) { (e.listeners[t] || []).forEach(function (f) { f({}); }); };
  Object.defineProperty(e, "textContent", {get: function () { return txt; }, set: function (v) { txt = v; if (v === "") kids.length = 0; }});
  return e;
}
global.window = {}; global.document = {createElement: mk, addEventListener: function (n, f) { (globalThis._doc = globalThis._doc || {})[n] = f; }, dispatchEvent: function (ev) { var f = (globalThis._doc || {})[ev.type]; if (f) f(ev); }};
global.CustomEvent = function (type, opts) { return { type: type, detail: (opts && opts.detail) || {} }; };
function all(n, f, out) { out = out || []; if (f(n)) out.push(n); n.children.forEach(function (c) { all(c, f, out); }); return out; }
function text(n) { return n.textContent + n.children.map(text).join("|"); }
function btn(root, label) { return all(root, function (n) { return n.tag === "button" && n.textContent === label; }); }
var realST = setTimeout, timers = {}, tid = 0, cleared = [];
global.setTimeout = function (f) { var i = ++tid; timers[i] = f; return i; };
global.clearTimeout = function (i) { cleared.push(i); delete timers[i]; };
function runTimers() { var t = timers; timers = {}; Object.keys(t).forEach(function (i) { t[i](); }); }
function flush() { return new Promise(function (r) { realST(r, 0); }); }
var fetches = [], resp = {};
global.fetch = function (u) { fetches.push(u); return Promise.resolve({ok: true, json: function () { return Promise.resolve(resp); }}); };
resp = {state: "ok", host: "h", total: 1, tiers: [{id: "t", label: "T", rule: "r", role: "implementer"}],
        models: [{id: "v/m", name: "M", tier: "t", id_ok: true, context: 1, max_output: 1, in_per_m: 1, out_per_m: 1}]};
eval(require("fs").readFileSync(process.argv[2], "utf8"));
var EM = window.ExtModels;
function mkctx(o) { var c = {catalog: [], roles: [{id: "implementer", label: "I"}], roleDefaults: {}, calls: [], isOpen: function () { return true; },
  setModels: function (t, cb) { c.calls.push(["models", t]); c.cb = cb; }, d: {defaults: {roles_raw: ""}},
  setRole: function (role, id, cb) { var ch = {}; ch[role] = id; EM.roleSaves.save(c.d, ch, function (k, v, done) { c.calls.push(["roles", v]); c.cb = done; }, cb); }};
  for (var k in o) c[k] = o[k]; return c; }
"""


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestOrListingBehaviour(unittest.TestCase):
    """Behaviour of ext_models.js orListing / the Role-defaults select under node (review fixes F1/F2/F3/F6)."""

    def run_js(self, body, src="ext_models.js"):
        import json
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(_DOM + body)
        self.addCleanup(os.unlink, fh.name)
        r = subprocess.run(["node", fh.name, os.path.join(_WEB, src)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[:600])
        return json.loads(r.stdout)

    def test_tier_picker_options_and_hint_closed(self):
        out = self.run_js(r"""
resp = {key_set: false, roles: [{id: 'opus', label: 'Opus-tier', tier: 'opus', hint: 'mapping'}],
 defaults: {wrapper: '/b/w', picker_wrapper: '/b/w', roles: {}}, tier_labels: {opus: 'Opus-tier'},
 wrappers: [{path: '/b/w', name: 'w', pickable: ['opus'], servable_by_role: {opus: ['claude-opus-5-5']}, servable_tier: {'claude-opus-5-5': 'opus'}, blocked: []}]};
var host = mk('div'); EM.mount(host); var det = host.children[0]; det.open = true; det.fire('toggle');
(async function () { await flush(); await flush(); var rows = all(host, function (n) { return n.className === 'mixroles'; })[0];
 var opts = all(rows, function (n) { return n.tag === 'option'; });
 var hints = all(rows, function (n) { return n.className === 'mixhint'; });
 console.log(JSON.stringify({options: opts.map(function (n) { return n.value; }), closed: hints.length === 1 && !hints[0].open})); })();
""")
        self.assertEqual(out, {"options": ["", "claude-opus-5-5"], "closed": True})
        self.assertIn("mixhint", page.build_page())

    def test_mapped_ids_are_marked_with_the_server_label(self):
        out = self.run_js(r"""
resp = {key_set: false, labels: {mapped: 'MAPPED-BY-SERVER'}, tier_labels: {haiku: 'H', unclassified: 'U'},
 roles: [{id: 'reviewer', label: 'F', tier: 'fable', hint: 'h'}], defaults: {wrapper: '/b/w', picker_wrapper: '/b/w', roles: {}},
 wrappers: [{path: '/b/w', name: 'w', pickable: ['reviewer'], servable_by_role: {reviewer: ['d/pro', 'claude-fable-5-2']},
             pinned: {reviewer: ['d/pro']}, servable_tier: {'d/pro': 'haiku'}, blocked: []}]};
var host = mk('div'); EM.mount(host); var det = host.children[0]; det.open = true; det.fire('toggle');
(async function () { await flush(); await flush();
 var rows = all(host, function (n) { return n.className === 'mixroles'; })[0];
 var opts = all(rows, function (n) { return n.tag === 'option'; });
 var o = EM.roleDefaultOptions(resp, resp.roles[0]);
 console.log(JSON.stringify({labels: opts.map(function (n) { return n.textContent; }), defaults: o})); })();
""")
        self.assertEqual(out["labels"], ["wrapper default", "d/pro — MAPPED-BY-SERVER", "claude-fable-5-2"])
        self.assertEqual(out["defaults"], [["d/pro", "d/pro — MAPPED-BY-SERVER"], ["claude-fable-5-2", "claude-fable-5-2"]])

    def test_picker_renders_the_server_display_label(self):
        out = self.run_js(r"""
resp = {key_set: false, labels: {mapped: 'MAPPED-BY-SERVER'}, tier_labels: {haiku: 'H', unclassified: 'U'},
 roles: [{id: 'reviewer', label: 'F', tier: 'fable', hint: 'h'}], defaults: {wrapper: '/b/w', picker_wrapper: '/b/w', roles: {}},
 catalog: [{id: 'd/pro', label: 'd/pro - openrouter'}, {id: 'claude-fable-5-2', label: 'claude fable 5.2 - claude subscription'}],
 wrappers: [{path: '/b/w', name: 'w', pickable: ['reviewer'], servable_by_role: {reviewer: ['d/pro', 'claude-fable-5-2']},
             pinned: {reviewer: ['d/pro']}, servable_tier: {'d/pro': 'haiku'}, blocked: []}]};
var host = mk('div'); EM.mount(host); var det = host.children[0]; det.open = true; det.fire('toggle');
(async function () { await flush(); await flush();
 var rows = all(host, function (n) { return n.className === 'mixroles'; })[0];
 var opts = all(rows, function (n) { return n.tag === 'option'; });
 console.log(JSON.stringify({labels: opts.map(function (n) { return n.textContent; })})); })();
""")
        self.assertEqual(out["labels"], ["wrapper default", "d/pro - openrouter — MAPPED-BY-SERVER",
                                         "claude fable 5.2 - claude subscription"])

    def test_unscored_listing_rows_render_in_the_server_group(self):
        out = self.run_js(r"""
resp = {state: "ok", host: "h", total: 1, tiers: [{id: "haiku", label: "Haiku-tier", rule: "r", role: "cheap"},
  {id: "unclassified", label: "Not scored", rule: "u", role: ""}],
  models: [{id: "v/m", name: "M", tier: null, basis: "unscored", id_ok: true, context: 1, max_output: 1, in_per_m: 1, out_per_m: 40}]};
(async function () {
  var ctx = mkctx({roles: [{id: "main", label: "S", tier: null}, {id: "cheap", label: "H", tier: "haiku"}], modelsText: function () { return ""; }});
  var w = EM.orListing({wrappers: []}, ctx); await flush();
  var g = all(w, function (n) { return n.className === "mixorgroup"; });
  var roles = all(w, function (n) { return n.tag === "option"; }).map(function (n) { return n.value; });
  console.log(JSON.stringify({groups: g.map(function (n) { return n.children[0].textContent; }), roles: roles, chip: text(w).indexOf("unscored") >= 0}));
})();
""")
        self.assertEqual(out, {"groups": ["Not scored (1)"], "roles": ["main", "cheap"], "chip": True})   # every server role, not a tier filter

    def test_role_select_offers_every_server_role(self):
        out = self.run_js(r"""
resp = {state: "ok", host: "h", total: 1, tiers: [{id: "opus", label: "O", rule: "r", role: "opus"}],
  models: [{id: "v/m", name: "M", tier: "opus", id_ok: true, context: 1, max_output: 1, in_per_m: 1, out_per_m: 1}]};
(async function () {
  var roles = [{id: "main", label: "S", tier: null}, {id: "opus", label: "O", tier: "opus"}, {id: "implementer", label: "I", tier: "sonnet"},
               {id: "cheap", label: "H", tier: "haiku"}, {id: "reviewer", label: "F", tier: "fable"}];
  var ctx = mkctx({roles: roles, modelsText: function () { return ""; }});
  var w = EM.orListing({wrappers: []}, ctx); await flush();
  var sel = all(w, function (n) { return n.tag === "select"; })[0];
  var opts = all(sel, function (n) { return n.tag === "option"; }).map(function (n) { return n.value; });
  var pre = sel.value; sel.value = "reviewer"; btn(w, "Set role")[0].fire("click");
  console.log(JSON.stringify({opts: opts, pre: pre, call: ctx.calls[ctx.calls.length - 1]}));
})();
""")
        self.assertEqual(out["opts"], ["main", "opus", "implementer", "cheap", "reviewer"])
        self.assertEqual(out["pre"], "opus")
        self.assertEqual(out["call"], ["roles", "reviewer=v/m"])

    def test_back_to_back_set_role_keeps_the_first(self):                              # review F1
        out = self.run_js(r"""
resp = {state: "ok", host: "h", total: 2, tiers: [{id: "opus", label: "O", rule: "r", role: "opus"}],
  models: [{id: "v/a", name: "A", tier: "opus", id_ok: true, context: 1, max_output: 1, in_per_m: 1, out_per_m: 1},
           {id: "v/b", name: "B", tier: "opus", id_ok: true, context: 1, max_output: 1, in_per_m: 1, out_per_m: 1}]};
(async function () {
  var roles = [{id: "opus", label: "O", tier: "opus"}, {id: "reviewer", label: "F", tier: "fable"}];
  var ctx = mkctx({roles: roles, modelsText: function () { return ""; }});
  var w = EM.orListing({wrappers: []}, ctx); await flush();
  var sels = all(w, function (n) { return n.tag === "select"; });
  sels[0].value = "reviewer"; btn(w, "Set role")[0].fire("click"); ctx.cb(true, {});
  sels[1].value = "opus"; btn(w, "Set role")[1].fire("click");
  console.log(JSON.stringify(ctx.calls));
})();
""")
        self.assertEqual(out[1], ["roles", "reviewer=v/a\nopus=v/b"])

    def test_role_select_preselects_the_role_the_model_holds(self):                    # review F2
        out = self.run_js(r"""
resp = {state: "ok", host: "h", total: 1, tiers: [{id: "opus", label: "O", rule: "r", role: "opus"}],
  models: [{id: "v/m", name: "M", tier: "opus", id_ok: true, context: 1, max_output: 1, in_per_m: 1, out_per_m: 1}]};
(async function () {
  var roles = [{id: "opus", label: "O", tier: "opus"}, {id: "reviewer", label: "F", tier: "fable"}];
  var ctx = mkctx({roles: roles, roleDefaults: {reviewer: "v/m"}, modelsText: function () { return ""; }});
  var w = EM.orListing({wrappers: []}, ctx); await flush();
  console.log(JSON.stringify(all(w, function (n) { return n.tag === "select"; })[0].value));
})();
""")
        self.assertEqual(out, "reviewer")

    def test_tiering_note_is_rendered_from_the_server(self):                          # review F2
        out = self.run_js(r"""
resp = {state: "ok", host: "h", total: 1, tiering: "TIERING-SERVER", tiers: [{id: "unclassified", label: "Not scored", rule: "u", role: ""}],
  models: [{id: "v/m", name: "M", tier: null, basis: "no-anchors", id_ok: true, context: 1, max_output: 1, in_per_m: 1, out_per_m: 1}]};
(async function () {
  var ctx = mkctx({roles: [{id: "main", label: "S", tier: null}], modelsText: function () { return ""; }});
  var w = EM.orListing({wrappers: []}, ctx); await flush();
  console.log(JSON.stringify({note: text(w).indexOf("TIERING-SERVER") >= 0}));
})();
""")
        self.assertEqual(out, {"note": True})

    def test_detail_line_from_server_metrics_and_scores_label(self):                    # Revision 3
        out = self.run_js(r"""
resp = {state: "ok", host: "h", total: 1, tiers: [{id: "haiku", label: "Haiku-tier", rule: "u", role: "cheap"}],
  metrics: [{key: "eng", basis: "engineering", label: "ENG-LABEL"}, {key: "da_code", basis: "design-arena", label: "Design Arena code ELO"}],
  scores: {state: "ok", label: "SCORES-SERVER"},
  models: [{id: "v/m", name: "M", tier: "haiku", basis: "design-arena", eng: null, da_code: 1352, intel: 40, id_ok: true,
            context: 1, max_output: 1, in_per_m: 1, out_per_m: 1}]};
(async function () {
  var ctx = mkctx({roles: [{id: "main", label: "S", tier: null}], modelsText: function () { return ""; }});
  var w = EM.orListing({wrappers: []}, ctx); await flush();
  var t = text(w);
  console.log(JSON.stringify({da: t.indexOf("Design Arena code ELO 1352") >= 0, eng: t.indexOf("ENG-LABEL") >= 0,
                              aa: t.indexOf("AA index") >= 0, scores: t.indexOf("SCORES-SERVER") >= 0}));
})();
""")
        self.assertEqual(out, {"da": True, "eng": False, "aa": False, "scores": True})

    def test_f1_add_disabled_and_no_post_when_config_unknown(self):
        out = self.run_js(r"""
(async function () {
  var unk = mkctx({modelsText: function () { return null; }}), w = EM.orListing({wrappers: []}, unk);
  await flush();
  var b = btn(w, "Add to catalog"), d1 = b[0].disabled; b.forEach(function (x) { x.fire("click"); });
  var known = mkctx({modelsText: function () { return ""; }}), w2 = EM.orListing({wrappers: []}, known);
  await flush();
  var b2 = btn(w2, "Add to catalog"), d2 = b2[0].disabled; b2.forEach(function (x) { x.fire("click"); });
  console.log(JSON.stringify({n: b.length, disabled: d1, calls: unk.calls.length, note: text(w).indexOf("settings not loaded") >= 0,
                              n2: b2.length, disabled2: d2, calls2: known.calls}));
})();
""")
        self.assertEqual((out["n"], out["disabled"], out["calls"], out["note"]), (1, True, 0, True))
        self.assertEqual((out["n2"], out["disabled2"], out["calls2"]), (1, False, [["models", "v/m"]]))   # control: known cfg does save

    def test_f2_only_one_save_in_flight(self):
        out = self.run_js(r"""
(async function () {
  var ctx = mkctx({modelsText: function () { return ""; }}), w = EM.orListing({wrappers: []}, ctx);
  await flush();
  btn(w, "Add to catalog")[0].fire("click");
  btn(w, "Set role")[0].fire("click");
  btn(w, "Add to catalog")[0].fire("click");
  var during = {calls: ctx.calls.length, busy: w.classList.contains("is-busy")};
  ctx.cb(true, {});
  var busyAfter = w.classList.contains("is-busy");
  btn(w, "Set role")[0].fire("click");
  console.log(JSON.stringify({during: during, after: ctx.calls.length, busyAfter: busyAfter}));
})();
""")
        self.assertEqual(out["during"], {"calls": 1, "busy": True})
        self.assertEqual((out["after"], out["busyAfter"]), (2, False))

    def test_f3_unserved_current_role_value_is_kept_and_flagged(self):
        import json      # the select lives in ext_cr_dialogs.js, passed as argv[3]
        body = r"""
var d = {wrappers: [{servable_by_role: {implementer: ["a/b"]}}], roles: [{id: "implementer", label: "I", tier: "sonnet"}], defaults: {roles: {implementer: "x/unserved"}}};
var h = function (tag, attrs, kids) { var e = mk(tag); attrs = attrs || {}; if (attrs.value != null) e.value = attrs.value; if (attrs.text != null) e.textContent = attrs.text;
  (kids || []).forEach(function (c) { e.appendChild(c); }); return e; };
var src = require("fs").readFileSync(process.argv[3], "utf8");
var a = src.indexOf("var opts = function"), b = src.indexOf("};", a) + 2;
var c = src.indexOf("function (value, onCommit) {", src.indexOf("serverRow('Role defaults'")), e = src.indexOf("return wrap;", c);
var ctl = new Function("h", "d", "EM", "var opts; " + src.slice(a, b) + " return (" + src.slice(c, e) + " return wrap; });")(h, d, EM);
var sel = all(ctl(null, function () {}), function (n) { return n.tag === "select"; })[0];
var ctx = mkctx({roleDefaults: {implementer: "x/unserved"}, modelsText: function () { return ""; }}), w = EM.orListing({wrappers: [{servable: ["a/b"]}]}, ctx);
resp.models[0].id = "x/unserved";
(async function () {
  await flush();
  var w2 = EM.orListing({wrappers: [{servable: ["a/b"]}]}, ctx); await flush();
  console.log(JSON.stringify({value: sel.value, opts: sel.children.map(function (o) { return [o.value, o.textContent]; }), note: text(w2).indexOf("not served yet") >= 0}));
})();
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(_DOM + body)
        self.addCleanup(os.unlink, fh.name)
        r = subprocess.run(["node", fh.name, os.path.join(_WEB, "ext_models.js"), os.path.join(_WEB, "ext_cr_dialogs.js")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[:600])
        out = json.loads(r.stdout)
        self.assertEqual(out["value"], "x/unserved")
        vals = [o[0] for o in out["opts"]]
        self.assertEqual(vals, ["", "a/b", "x/unserved"])
        self.assertIn("not served yet", dict(out["opts"])["x/unserved"])
        self.assertTrue(out["note"])        # listing row also says to press Sync models

    def test_f6_repaint_clears_timer_and_detached_listing_stops_polling(self):
        out = self.run_js(r"""
(async function () {
  resp.refreshing = true;
  var c1 = mkctx({modelsText: function () { return ""; }}), w1 = EM.orListing({wrappers: []}, c1);
  await flush();
  var n1 = fetches.length, pending1 = Object.keys(timers).length;
  var w2 = EM.orListing({wrappers: []}, mkctx({modelsText: function () { return ""; }}));   // repaint: old timer must die
  var pendingAfterRepaint = Object.keys(timers).length;
  await flush();
  var pending2 = Object.keys(timers).length;
  w2.isConnected = false; var before = fetches.length; runTimers(); await flush();
  console.log(JSON.stringify({pending1: pending1, pendingAfterRepaint: pendingAfterRepaint, pending2: pending2, detachedFetches: fetches.length - before}));
})();
""")
        self.assertEqual((out["pending1"], out["pendingAfterRepaint"], out["pending2"]), (1, 0, 1))
        self.assertEqual(out["detachedFetches"], 0)

    def test_f6_poll_cap_reenables_refresh(self):
        out = self.run_js(r"""
(async function () {
  resp.refreshing = true;
  var w = EM.orListing({wrappers: []}, mkctx({modelsText: function () { return ""; }}));
  for (var i = 0; i < 40; i++) { await flush(); runTimers(); }
  await flush();
  var still = all(w, function (n) { return n.className === "mixnote" && n.textContent.indexOf("press Sync models") >= 0; });
  console.log(JSON.stringify({fetches: fetches.length, still: still.length}));
})();
""")
        self.assertEqual(out["fetches"], 31)      # 1 first read + 30 capped retries (closed stream)
        self.assertGreaterEqual(out["still"], 1)  # the stale "press Sync models" note still shows


_WH = r"""
var _mk0 = mk;
mk = function (tag) {
  var e = _mk0(tag);
  e.querySelector = function (sel) { var f = null; (function w(x) { x.children.forEach(function (c) { if (!f && c.className === sel.slice(1)) f = c; w(c); }); })(e); return f; };
  return e;
};
document.createElement = mk;
document.body = mk("div");
var calls = [], confirms = [], CONFIRM = true, REPLY = {}, DATA = {};
window.confirm = function (t) { confirms.push(t); return CONFIRM; };
global.fetch = function (u, o) {
  var b = o && o.body ? JSON.parse(o.body) : null;
  if (b) calls.push(b);
  var key = b ? (b.real && !b.confirm ? "real" : b.action) : u, r = REPLY[key] || [200, {ok: true}];
  if (Array.isArray(r[0])) r = r.shift() || [200, {}];
  return Promise.resolve({ok: r[0] < 400, status: r[0], json: function () { return Promise.resolve(r[1]); }});
};
eval(require("fs").readFileSync(process.argv[2], "utf8"));
var EM = window.ExtModels, repaints = 0;
function repaint() { repaints++; }
function W(over) { return Object.assign({path: "/b/w1", name: "w1", kind: "mix", servable: [], live_sessions: 0, proxy: null, test: null, upgradable: false}, over || {}); }
function render(ws, extra) { return EM.wrappers(Object.assign({wrappers: ws, create_ready: true}, extra || {}), repaint, function () {}); }
"""


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestWrapperHealthBehaviour(unittest.TestCase):
    """node-driven behaviour of the wrapper-health UI (Test, Upgrade, Restart proxy, notices, blocked options, the
    replacement dialog). Everything shown is a server field; each click's POST body is asserted."""

    def run_js(self, body):
        import json
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(_DOM + _WH + body)
        self.addCleanup(os.unlink, fh.name)
        r = subprocess.run(["node", fh.name, os.path.join(_WEB, "ext_models.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[:800])
        return json.loads(r.stdout)

    def test_a_test_renders_checks_and_estimate_and_real_goes_through_the_409_confirm(self):
        out = self.run_js(r"""
(async function () {
  var test = {phase: "checks", state: "done", checks: [{id: "key_valid", label: "Saved key is accepted", state: "ok", detail: ""},
      {id: "proxy_running", label: "Proxy is running", state: "fail", detail: "restart it"}],
    rows: [{id: "v/a", ok: true}], estimate: {rows: [{id: "v/a", usd: 0.0003}, {id: "v/b", usd: 0.0003}], total_usd: 0.0006, tokens: {in: 20, out: 8}}};
  var w = render([W({test: test})]);
  var t = text(w);
  var tb = btn(w, "Test")[0]; tb.fire("click"); await flush();
  var free = calls.slice();
  var rb = all(w, function (n) { return n.tag === "button" && n.textContent.indexOf("Run real test") === 0; })[0];
  REPLY.real = [409, {needs: "confirm", notice: "Sends 2 requests, about $0.0006."}];
  rb.fire("click"); await flush(); await flush();
  console.log(JSON.stringify({text: t, free: free, real: rb.textContent, calls: calls, confirms: confirms}));
})();
""")
        self.assertIn("Saved key is accepted", out["text"])
        self.assertIn("restart it", out["text"])
        self.assertEqual(out["free"], [{"action": "test", "path": "/b/w1"}])       # the free checks never carry real
        self.assertEqual(out["real"], "Run real test on 2 models — est. $0.0006")
        self.assertEqual(out["calls"][1], {"action": "test", "path": "/b/w1", "real": True})   # no confirm yet: the server answers 409
        self.assertEqual(out["confirms"], ["Sends 2 requests, about $0.0006."])
        self.assertEqual(out["calls"][2], {"action": "test", "path": "/b/w1", "real": True, "confirm": True})

    def test_past_changes_are_listed_with_dismiss_all_and_no_write_button(self):
        out = self.run_js(r"""
(async function () {
  var changed = 0;
  var box = EM.catalog({legacy_changes: [{text: "Supervisor: X -> Y, 30 Dec"}], wrappers: []}, function () { changed++; });
  var buttons = all(box, function (n) { return n.tag === "button"; }).map(function (n) { return n.textContent; });
  btn(box, "Dismiss all")[0].fire("click"); await flush(); await flush();
  var none = EM.catalog({legacy_changes: [], wrappers: []}, function () {});
  console.log(JSON.stringify({text: text(box), buttons: buttons, calls: calls, changed: changed,
    none: all(none, function (n) { return n.tag === "button"; }).length}));
})();
""")
        self.assertIn("Supervisor: X -> Y, 30 Dec", out["text"])
        self.assertEqual(out["buttons"], ["Dismiss all"])
        self.assertEqual(out["calls"], [{"action": "dismiss"}])
        self.assertEqual((out["changed"], out["none"]), (1, 0))

    def test_b_upgrade_only_when_upgradable(self):
        out = self.run_js(r"""
(async function () {
  var no = btn(render([W()]), "Upgrade").length;
  var w = render([W({upgradable: true})]), ub = btn(w, "Upgrade");
  ub[0].fire("click"); await flush();
  console.log(JSON.stringify({no: no, n: ub.length, calls: calls}));
})();
""")
        self.assertEqual((out["no"], out["n"]), (0, 1))
        self.assertEqual(out["calls"], [{"action": "upgrade", "path": "/b/w1"}])

    def test_c_restart_proxy_confirms_with_live_panes_and_cancel_posts_nothing(self):
        out = self.run_js(r"""
(async function () {
  var px = {running: true, stale_key: false, aliases_pending: false, live: [{id: "t1", title: "repo-a"}]};
  var w = render([W({proxy: px, live_sessions: 1})]);
  CONFIRM = false;
  btn(w, "Restart proxy")[0].fire("click"); await flush();
  var cancelled = calls.length, said = confirms.slice();
  CONFIRM = true;
  btn(w, "Restart proxy")[0].fire("click"); await flush();
  var idle = render([W({proxy: {running: false, live: []}})]);
  console.log(JSON.stringify({cancelled: cancelled, said: said, calls: calls, notRunning: btn(idle, "Restart proxy").length}));
})();
""")
        self.assertEqual(out["cancelled"], 0)                                       # Cancel: no POST
        self.assertIn("repo-a", out["said"][0])                                     # names the live pane
        self.assertEqual(out["calls"], [{"action": "restart_proxy", "path": "/b/w1", "confirm": True}])
        self.assertEqual(out["notRunning"], 0)

    def test_c2_start_proxy_only_when_the_proxy_is_down(self):
        out = self.run_js(r"""
(async function () {
  var up = btn(render([W({proxy: {running: true, live: []}})]), "Start proxy").length;
  var down = btn(render([W({proxy: {running: false, live: []}})]), "Start proxy");
  down[0].fire("click"); await flush();
  console.log(JSON.stringify({up: up, n: down.length, calls: calls}));
})();
""")
        self.assertEqual((out["up"], out["n"]), (0, 1))
        self.assertEqual(out["calls"], [{"action": "start_proxy", "path": "/b/w1"}])

    def test_c3_a_starting_proxy_says_so_and_offers_no_enabled_start(self):                 # screens F3
        out = self.run_js(r"""
function card(restart) { var w = render([W({proxy: {running: false, live: [], restart: restart}})]);
  return {text: text(w), start: btn(w, "Start proxy").map(function (b) { return b.disabled; })}; }
console.log(JSON.stringify({start: card({state: "restarting", start: true}), again: card({state: "restarting", start: false}),
  failed: card({state: "error", start: true, detail: "port busy"})}));
""")
        self.assertIn("starting proxy\u2026", out["start"]["text"])
        self.assertNotIn("restart", out["start"]["text"])
        self.assertIn("proxy restart: restarting", out["again"]["text"])
        self.assertEqual((out["start"]["start"], out["again"]["start"]), ([True], [True]))      # shown, never enabled
        self.assertIn("proxy start: error \u2014 port busy", out["failed"]["text"])
        self.assertEqual(out["failed"]["start"], [False])                                       # a failed start can be retried

    def test_f2_a_default_with_a_fallback_is_not_called_unable_to_run(self):                 # screens F2
        out = self.run_js(r"""
function d(over) { return {defaults: {wrapper: "/b/w"}, role_conflicts: {"/b/w": [Object.assign({role: "implementer", label: "Sonnet-tier",
  id: "v/mid", reason: "not available on w", state: "removed", fallback: "v/mid2", choices: []}, over || {})]}}; }
function said(x) { return text(EM.fixNotice(x, function () {}, function () {})); }
function dlg(x) { return text(EM.askReplacements(x.role_conflicts["/b/w"], "w", function () {})); }
console.log(JSON.stringify({fb: said(d()), why: said(d({state: "unroutable", reason: "failing (404)"})), none: said(d({fallback: null})),
  dlg: dlg(d()), dlgNone: dlg(d({fallback: null}))}));
""")
        self.assertIn("v/mid is removed from your key; launches use v/mid2 for that run.", out["fb"])
        self.assertIn("v/mid is failing (404); launches use v/mid2 for that run.", out["why"])
        self.assertIn("v/mid is removed from your key; launches use v/mid2 for that run", out["dlg"])
        for key in ("fb", "why", "dlg"):
            self.assertNotIn("can't run", out[key])
            self.assertNotRegex(out[key], "(?i)pick a ")
        self.assertIn("can't run v/mid (not available on w)", out["none"])
        self.assertIn("can't run these defaults", out["dlgNone"])

    def test_e2_a_dropped_saved_pick_is_named_under_its_role(self):                           # screens F6
        out = self.run_js(r"""
DATA = {roles: [{id: "implementer", label: "Sonnet-tier", tier: "sonnet"}, {id: "cheap", label: "Haiku-tier", tier: "haiku"}],
  defaults: {picker_wrapper: "/b/w1", roles: {implementer: "v/mid", cheap: "v/ok"}},
  wrappers: [{path: "/b/w1", name: "w1", pickable: ["implementer", "cheap"], servable_by_role: {implementer: ["v/mid2"], cheap: ["v/ok"]},
  blocked_by_role: {implementer: [{id: "v/mid", reason: "not in your key's model list"}]}}]};
global.fetch = function () { return Promise.resolve({ok: true, json: function () { return Promise.resolve(DATA); }}); };
var host = mk("div"), m = EM.mount(host), det = host.children[0];
det.open = true; det.fire("toggle");
(async function () {
  await flush(); await flush();
  var notes = all(host, function (n) { return n.textContent.indexOf("Saved pick") === 0; });
  var sel = all(host, function (n) { return n.tag === "select"; })[1], before = notes.map(function (n) { return n.hidden; });
  sel.value = "v/mid2"; sel.fire("change");
  console.log(JSON.stringify({notes: notes.map(text), before: before, after: notes.map(function (n) { return n.hidden; })}));
})();
""")
        self.assertEqual(out["notes"], ["Saved pick v/mid is not used here: not in your key's model list. "
                                        "This launch uses the wrapper default."])
        self.assertEqual((out["before"], out["after"]), ([False], [True]))

    def test_e3_a_dropped_pick_says_what_runs_when_the_default_is_off_the_key_too(self):     # screens 2, N6
        out = self.run_js(r"""
DATA = {roles: [{id: "implementer", label: "Sonnet-tier", tier: "sonnet"}], defaults: {picker_wrapper: "/b/w1", roles: {implementer: "v/mid"}},
  wrappers: [{path: "/b/w1", name: "w1", pickable: ["implementer"], servable_by_role: {implementer: []},
  default_blocked: {implementer: "v/mid2 is used for this run \u2014 off key"}}]};
global.fetch = function () { return Promise.resolve({ok: true, json: function () { return Promise.resolve(DATA); }}); };
var host = mk("div"), m = EM.mount(host), det = host.children[0];
det.open = true; det.fire("toggle");
(async function () {
  await flush(); await flush();
  console.log(JSON.stringify(all(host, function (n) { return n.textContent.indexOf("Saved pick") === 0; }).map(text)));
})();
""")
        self.assertEqual(out, ["Saved pick v/mid is not used here: not offered on this wrapper. "
                               "Instead, v/mid2 is used for this run \u2014 off key."])

    def test_e4_a_wrapper_notice_names_the_model_the_wrapper_holds(self):                    # screens 2, N7
        out = self.run_js(r"""
console.log(JSON.stringify(text(EM.fallbacks.block([{wrapper: "/b/w1", role: "implementer", label: "Sonnet-tier", picked: "or-mid",
  used: "or-mid2", reason: "removed", saved_in: "wrapper"}]))));
""")
        self.assertIn("Saved in the wrapper\u2019s own file: or-mid.", out)

    def test_long_notes_wrap_inside_their_card(self):                                       # screens 2, N9
        with open(os.path.join(_WEB, "ext_models.css"), encoding="utf-8") as fh:
            self.assertRegex(fh.read(), r"(?m)^\.mixnote \{[^}]*overflow-wrap: anywhere")

    def test_d_stale_key_and_aliases_pending_and_auto_sync_notices(self):
        out = self.run_js(r"""
var w = render([W({proxy: {running: true, stale_key: true, aliases_pending: true, live: [], restart: {state: "error", detail: "port busy"}},
                   auto_sync: {state: "error", error: "damaged fence"}})]);
console.log(JSON.stringify({text: text(w)}));
""")
        for needle in ("old key", "aliases changed", "port busy", "damaged fence"):
            self.assertIn(needle, out["text"])
        out = self.run_js(r"""
var w = render([W({proxy: {running: true, stale_key: false, aliases_pending: false, live: []}})]);
console.log(JSON.stringify({text: text(w)}));
""")
        self.assertNotIn("old key", out["text"])

    def test_e_blocked_ids_are_disabled_options_with_the_server_reason(self):
        out = self.run_js(r"""
DATA = {roles: [{id: "reviewer", label: "Reviewer", tier: "fable"}], defaults: {wrapper: "/b/w1", picker_wrapper: "/b/w1", roles: {reviewer: "v/blocked"}},
  wrappers: [{path: "/b/w1", name: "w1", pickable: ["reviewer"], servable_by_role: {reviewer: ["v/ok"]}, blocked: [{id: "v/blocked", tier: "fable", reason: "not in your key's model list"}],
  blocked_by_role: {reviewer: [{id: "v/blocked", tier: "fable", reason: "not in your key's model list"}]}}]};
global.fetch = function () { return Promise.resolve({ok: true, json: function () { return Promise.resolve(DATA); }}); };
var host = mk("div"), m = EM.mount(host), det = host.children[0];
det.open = true; det.fire("toggle");
(async function () {
  await flush(); await flush();
  var opts = all(host, function (n) { return n.tag === "option"; });
  var bl = opts.filter(function (o) { return o.value === "v/blocked"; })[0];
  console.log(JSON.stringify({blocked: bl ? [bl.disabled, bl.textContent] : null, ok: opts.filter(function (o) { return o.value === "v/ok"; })[0].disabled, got: m.get()}));
})();
""")
        self.assertTrue(out["blocked"][0])
        self.assertIn("not in your key's model list", out["blocked"][1])             # the server's own disclaimer
        self.assertFalse(out["ok"])
        self.assertEqual(out["got"]["roles"], {})                                    # a blocked default is never launched

    def test_f_replacement_dialog_save_posts_wrapper_then_roles_cancel_posts_nothing(self):
        out = self.run_js(r"""
var d = {defaults: {wrapper: "/b/old", picker_wrapper: "/b/old", roles: {reviewer: "v/blocked", cheap: "v/keep"}, roles_raw: "reviewer=v/blocked\ncheap=v/keep"}, role_conflicts: {
  "/b/new": [{role: "reviewer", id: "v/blocked", reason: "not in your key's model list", choices: ["v/ok", "v/two"]}],
  "/b/old": [{role: "reviewer", id: "v/blocked", reason: "blocked", choices: ["v/ok"]}]}};
var posted = [];
function post(k, v, cb) { posted.push([k, v]); cb(true, {}); }
var res = {};
var dlg = EM.askReplacements(d.role_conflicts["/b/new"], "new", function (picks) { res.picks = picks; });
res.text = text(dlg); var sel = all(dlg, function (n) { return n.tag === "select"; })[0];
res.opts = sel.children.map(function (o) { return o.value; });
sel.value = "v/two"; btn(dlg, "Save")[0].fire("click");
EM.saveWrapperAndRoles(d, "/b/new", res.picks, post, function () {});
res.posted = posted.slice(); posted.length = 0;
var d2 = EM.askReplacements(d.role_conflicts["/b/new"], "new", function (p) { res.cancel = p; });
btn(d2, "Cancel")[0].fire("click");
res.afterCancel = posted.length;
var fx = EM.fixNotice(d, post, function () {});                      // the CURRENT default holds a blocked id
res.fix = fx ? text(fx) : null;
var none = EM.fixNotice({defaults: {wrapper: "/b/x", picker_wrapper: "/b/x"}, role_conflicts: {}}, post, function () {});
res.none = none;
console.log(JSON.stringify(res));
""")
        self.assertIn("v/blocked", out["text"])
        self.assertIn("not in your key's model list", out["text"])
        self.assertEqual(out["opts"], ["", "v/ok", "v/two"])                         # server choices, plus 'leave on its own default'
        self.assertEqual(out["picks"], {"reviewer": "v/two"})
        self.assertEqual(out["posted"], [["MIX_WRAPPER", "/b/new"], ["MIX_ROLES", "reviewer=v/two\ncheap=v/keep"]])
        self.assertIsNone(out["cancel"])
        self.assertEqual(out["afterCancel"], 0)                                      # Cancel: nothing posted, old wrapper stays
        self.assertIn("v/blocked", out["fix"])
        self.assertIsNone(out["none"])

    def test_g_role_default_options_never_offer_a_blocked_id(self):                   # review C-M3 (replaces the grep-only test)
        out = self.run_js(r"""
var role = {id: "reviewer", tier: "fable"};
var d = {roles: [role], defaults: {roles: {reviewer: "v/blocked"}},
  wrappers: [{servable_by_role: {reviewer: ["v/ok"]}}], catalog: [{id: "v/blocked", tier: "fable", blocked: true, blocked_reason: "not in your key's model list"}],
  blocked_by_role: {reviewer: [{id: "v/blocked", tier: "fable", reason: "not in your key's model list"}]}};
var o = EM.roleDefaultOptions(d, role);
console.log(JSON.stringify(o));
""")
        enabled = [x[0] for x in out if len(x) < 3 or not x[2]]
        self.assertEqual(enabled, ["v/ok"])                         # a blocked current default is NOT re-offered as enabled
        self.assertEqual([x for x in out if x[0] == "v/blocked" and (len(x) < 3 or not x[2])], [])
        self.assertTrue([x for x in out if x[0] == "v/blocked" and x[2]])          # it stays visible, disabled
        src = open(os.path.join(_WEB, "ext_cr_dialogs.js"), encoding="utf-8").read()
        self.assertIn("EM.roleDefaultOptions(d, r, (d.defaults && d.defaults.wrapper) || '')", src)   # the dialog uses the tested builder, scoped to its wrapper

    def test_j_blocked_cross_tier_saved_default_is_disabled_from_the_server_list(self):   # review F3
        out = self.run_js(r"""
var role = {id: "reviewer", label: "Fable-tier", tier: "fable"};
DATA = {roles: [role], defaults: {wrapper: "/b/w1", picker_wrapper: "/b/w1", roles: {reviewer: "d/pro"}},
  catalog: [{id: "d/pro", tier: "haiku", blocked: true, blocked_reason: "R-SERVER"}],
  blocked_by_role: {reviewer: [{id: "d/pro", tier: "haiku", reason: "R-SERVER"}]},
  wrappers: [{path: "/b/w1", name: "w1", pickable: ["reviewer"], servable_by_role: {reviewer: ["v/ok"]},
              blocked: [{id: "d/pro", tier: "haiku", reason: "R-SERVER"}], blocked_by_role: {reviewer: [{id: "d/pro", tier: "haiku", reason: "R-SERVER"}]}}]};
global.fetch = function () { return Promise.resolve({ok: true, json: function () { return Promise.resolve(DATA); }}); };
var res = {defaults: EM.roleDefaultOptions(DATA, role)};
var host = mk("div"), m = EM.mount(host), det = host.children[0];
det.open = true; det.fire("toggle");
(async function () {
  await flush(); await flush();
  var bl = all(host, function (n) { return n.tag === "option" && n.value === "d/pro"; });
  res.mount = bl.map(function (o) { return [o.disabled, o.textContent]; });
  console.log(JSON.stringify(res));
})();
""")
        self.assertEqual(out["defaults"], [["v/ok", "v/ok"], ["d/pro", "d/pro \u2014 blocked: R-SERVER", True]])
        self.assertEqual(out["mount"], [[True, "d/pro \u2014 blocked: R-SERVER"]])

    def test_k_an_empty_pickable_tier_shows_the_server_label(self):                    # review F7
        out = self.run_js(r"""
DATA = {labels: {none_in_tier: "NONE-SERVER"}, roles: [{id: "reviewer", label: "Fable-tier", tier: "fable"}, {id: "cheap", label: "H", tier: "haiku"}],
  defaults: {wrapper: "/b/w1", picker_wrapper: "/b/w1", roles: {}},
  wrappers: [{path: "/b/w1", name: "w1", pickable: ["reviewer"], servable_by_role: {reviewer: [], cheap: []}}]};
global.fetch = function () { return Promise.resolve({ok: true, json: function () { return Promise.resolve(DATA); }}); };
var host = mk("div"), m = EM.mount(host), det = host.children[0];
det.open = true; det.fire("toggle");
(async function () {
  await flush(); await flush();
  var sels = all(host, function (n) { return n.tag === "select"; }).slice(1);
  console.log(JSON.stringify(sels.map(function (s) { return s.children.map(function (o) { return [o.textContent, !!o.disabled]; }); })));
})();
""")
        self.assertEqual(out[0], [["wrapper default", False], ["NONE-SERVER", True]])   # pickable, empty: says so
        self.assertEqual(out[1], [["wrapper default", False]])                         # not pickable here: no label

    def test_h_picker_warms_the_listing_once_then_blocks_the_unlisted_id(self):       # review C-M2
        out = self.run_js(r"""
var urls = [], step = 0;
var COLD = {openrouter: {enabled: true, known: false, label: "LOADING-FROM-SERVER"}, roles: [{id: "reviewer", label: "Reviewer", tier: "fable"}], defaults: {wrapper: "/b/w1", picker_wrapper: "/b/w1", roles: {}},
  wrappers: [{path: "/b/w1", name: "w1", pickable: ["reviewer"], servable_by_role: {reviewer: ["v/ok", "v/bad"]}, blocked: []}]};
var WARM = JSON.parse(JSON.stringify(COLD)); WARM.openrouter = {enabled: true, known: true, label: ""};
WARM.wrappers[0].servable_by_role.reviewer = ["v/ok"]; WARM.wrappers[0].blocked = [{id: "v/bad", tier: "fable", reason: "not in your key's model list"}];
WARM.wrappers[0].blocked_by_role = {reviewer: WARM.wrappers[0].blocked};
global.fetch = function (u) {
  urls.push(u);
  var body = u.indexOf("/api/models/openrouter") === 0 ? {state: "ok"} : (urls.filter(function (x) { return x === "/api/models"; }).length > 1 ? WARM : COLD);
  return Promise.resolve({ok: true, json: function () { return Promise.resolve(body); }});
};
var host = mk("div"), m = EM.mount(host), det = host.children[0];
det.open = true; det.fire("toggle");
(async function () {
  for (var i = 0; i < 6; i++) await flush();
  var opts = all(host, function (n) { return n.tag === "option"; });
  var bad = opts.filter(function (o) { return o.value === "v/bad"; })[0];
  console.log(JSON.stringify({urls: urls, bad: bad ? [bad.disabled] : null, ok: opts.some(function (o) { return o.value === "v/ok" && !o.disabled; }),
    text: host.textContent}));
})();
""")
        self.assertEqual(out["urls"].count("/api/models/openrouter"), 1)              # one warm-up fetch, never a loop
        self.assertNotIn("Checking which models", out["text"])                       # no client-side literal: the server's label
        self.assertNotIn("LOADING-FROM-SERVER", out["text"])                          # gone once the WARM body says known
        self.assertEqual(out["urls"].count("/api/models"), 2)                          # and exactly one reload after it
        self.assertEqual(out["bad"], [True])
        self.assertTrue(out["ok"])

    def test_m_warmup_polls_until_listing_ok(self):                                  # R3 review B2
        js = r"""
var urls = [], warm = 0;
var COLD = {openrouter: {enabled: true, known: false, label: "L"}, roles: [{id: "reviewer", label: "Reviewer", tier: "fable"}],
  defaults: {wrapper: "", picker_wrapper: "claude", roles: {}}, wrappers: [{path: "claude", name: "claude", pickable: ["reviewer"], servable_by_role: {reviewer: []}}]};
global.fetch = function (u) {
  urls.push(u);
  var body = u.indexOf("/api/models/openrouter") === 0 ? {state: SEQ[Math.min(warm++, SEQ.length - 1)]} : COLD;
  return Promise.resolve({ok: true, json: function () { return Promise.resolve(body); }});
};
var host = mk("div"), m = EM.mount(host), det = host.children[0];
det.open = true; det.fire("toggle");
(async function () {
  for (var r = 0; r < 6; r++) { for (var i = 0; i < 4; i++) await flush(); runTimers(); }
  for (var i = 0; i < 4; i++) await flush();
  console.log(JSON.stringify({warm: urls.filter(function (u) { return u === "/api/models/openrouter"; }).length,
    reload: urls.filter(function (u) { return u === "/api/models"; }).length}));
})();
"""
        self.assertEqual(self.run_js("var SEQ = ['loading', 'loading', 'ok'];" + js), {"warm": 3, "reload": 2})
        self.assertEqual(self.run_js("var SEQ = ['error'];" + js), {"warm": 1, "reload": 1})       # the label explains

    def test_n_picker_starts_on_plain_and_marks_an_off_key_wrapper_default(self):    # R3 review B1
        out = self.run_js(r"""
var D = {roles: [{id: "implementer", label: "Sonnet-tier", tier: "sonnet"}],
  defaults: {wrapper: "/b/mix", picker_wrapper: "claude", roles: {}},
  wrappers: [{path: "claude", name: "claude", pickable: ["implementer"], servable_by_role: {implementer: ["claude-sonnet-5-5"]}},
             {path: "/b/mix", name: "mix", pickable: ["implementer"], servable_by_role: {implementer: []},
              default_blocked: {implementer: "OFF-KEY-FROM-SERVER"}}]};
global.fetch = function () { return Promise.resolve({ok: true, json: function () { return Promise.resolve(D); }}); };
var host = mk("div"), m = EM.mount(host), det = host.children[0];
det.open = true; det.fire("toggle");
(async function () {
  await flush(); await flush();
  var sels = all(host, function (n) { return n.tag === "select"; });
  var first = sels[0].value;
  sels[0].value = "/b/mix"; sels[0].fire("change");
  var role = all(host, function (n) { return n.tag === "select"; })[1];
  console.log(JSON.stringify({first: first, label: role.children[0].textContent}));
})();
""")
        self.assertEqual(out["first"], "claude")                                       # server's picker_wrapper
        self.assertEqual(out["label"], "wrapper default \u2014 OFF-KEY-FROM-SERVER")

    def test_l_openrouter_label_is_rendered_from_the_server(self):                    # Revision 3
        js = r"""
var body = {openrouter: OR, roles: [{id: "reviewer", label: "Reviewer", tier: "fable"}],
  defaults: {wrapper: "", picker_wrapper: "", roles: {}}, wrappers: [{path: "claude", name: "claude", pickable: ["reviewer"], servable_by_role: {reviewer: []}}]};
var urls = [];
global.fetch = function (u) { urls.push(u); return Promise.resolve({ok: true, json: function () { return Promise.resolve(u.indexOf("/api/models/openrouter") === 0 ? {state: "loading"} : body); }}); };
var host = mk("div"), m = EM.mount(host), det = host.children[0];
det.open = true; det.fire("toggle");
(async function () {
  for (var i = 0; i < 4; i++) await flush();
  console.log(JSON.stringify({label: text(host).indexOf("LABEL-FROM-SERVER") >= 0, warm: urls.indexOf("/api/models/openrouter") >= 0}));
})();
"""
        on = self.run_js(js.replace("var body = {openrouter: OR", 'var body = {openrouter: {enabled: true, known: false, label: "LABEL-FROM-SERVER"}'))
        self.assertEqual(on, {"label": True, "warm": True})
        off = self.run_js(js.replace("var body = {openrouter: OR", 'var body = {openrouter: {enabled: false, known: false, label: ""}'))
        self.assertEqual(off, {"label": False, "warm": False})                        # disabled: no warm-up fetch

    def test_i_poll_is_bounded_by_elapsed_time_not_forty_tries(self):                 # review C-m3
        out = self.run_js(r"""
var now = 0; Date.now = function () { return now; };
var ws = [W({test: {state: "running", phase: "real"}})];
function again() { repaints++; EM.wrappers({wrappers: ws, create_ready: true}, again, function () {}); }
again();
for (var i = 0; i < 200; i++) { now += 3000; runTimers(); }
console.log(JSON.stringify({repaints: repaints}));
""")
        self.assertGreater(out["repaints"], 41)                                       # the old cap stopped at 40 (120 s)
        self.assertLessEqual(out["repaints"], 105)                                    # ...and it still stops, at ~300 s


class TestConfigModelsSection(unittest.TestCase):
    """The ONE Config -> Models section: grouped sub-headings in order, and no MIX_* row anywhere else."""

    @classmethod
    def setUpClass(cls):
        cls.dlg = open(os.path.join(_WEB, "ext_cr_dialogs.js"), encoding="utf-8").read()
        cls.mdl = open(os.path.join(_WEB, "ext_models.js"), encoding="utf-8").read()
        cls.page = page.build_page()
        a = cls.dlg.index("function modelsSection()")
        cls.sec = cls.dlg[a:cls.dlg.index("function renderSection()", a)]

    def test_catalog_refresh_flag_cleared_every_repaint_and_error_and_hint_copy(self):   # review F3/F4
        self.assertIn("if (d.error) { mdlCatRefresh = false;", self.dlg)
        self.assertIn("if (mdlCatRefresh) { mdlCatRefresh = false; if (topEntry()", self.dlg)
        self.assertNotIn("Wrappers, above", self.mdl)
        self.assertIn("Config \u2192 Models \u2192 Wrappers", self.mdl.replace("\u2192", "\u2192"))

    def test_subsections_present_in_order(self):
        heads = [self.sec.index("sec('%s'" % h) for h in ("Wrappers", "Defaults", "Models", "LiteLLM")]
        self.assertEqual(heads, sorted(heads))

    def test_panels_and_actions_hooks_in_baked_page(self):
        for needle in ("mixwrappers", "mixcatalog", "mixlitellm", "Rescan", "/api/models?refresh=1", "Create wrapper",
                       "Sync models", "Create managed copy", "Recreate", "Install LiteLLM", "plain claude (no wrapper)",
                       "mixorlist", "/api/models/openrouter", "Add to catalog", "Set role"):
            self.assertIn(needle, self.page, needle)

    def test_listing_is_live_and_renders_server_tiers(self):
        a = self.dlg.index("function renderModelCatalog(")
        tail = self.dlg[a:self.dlg.index("\n  }\n", a)] + self.sec[self.sec.index("function saveMix("):]
        self.assertIn("EM.sourceListing(p.d,", tail)
        self.assertNotIn("disabled: 'disabled'", tail)
        self.assertNotIn("mixsoon", self.page)
        self.assertIn("/api/models/openrouter", self.mdl)
        self.assertIn("Add to catalog", self.mdl)
        self.assertIn("Set role", self.mdl)
        self.assertIn("textContent", self.mdl)
        self.assertNotIn("openrouter.ai", self.mdl + tail)          # host is the server's (j.host)
        # The wrapper guidance names its header export; that is not tier policy.
        self.assertEqual(self.mdl.count("ANTHROPIC_CUSTOM_HEADERS"), 1)
        model_ui = self.mdl.replace("ANTHROPIC_CUSTOM_HEADERS", "")
        for lit in ("Opus-tier", "Sonnet-tier", "Haiku-tier", "Fable-tier", "Supervisor", "ANTHROPIC_", "OR_MODEL", "planner", "Implementer", "Reviewer", "Cheap"):  # policy comes from server
            self.assertNotIn(lit, model_ui)
        self.assertNotRegex(self.mdl, r"per_m\s*[<>]=?\s*\d")         # no tier thresholds re-derived
        self.assertIn("/api/config", self.dlg)                        # saves ride postConfigValue
        self.assertIn("saveMix('MIX_MODELS'", tail)
        self.assertIn("setCatalogRole(", tail)

    def test_listing_sits_behind_the_model_catalog_button(self):
        self.assertNotIn("OpenRouter model listing", self.sec)
        self.assertNotIn("EM.orListing(", self.sec)
        self.assertIn("Model catalog", self.sec)
        self.assertIn("open('model-catalog'", self.sec)
        self.assertEqual(self.sec.count("fetch('/api/models/openrouter')"), 1)       # silent cached warm-up kept
        self.assertIn("'model-catalog': renderModelCatalog", self.dlg)
        a = self.dlg.index("function renderModelCatalog(")
        fn = self.dlg[a:self.dlg.index("\n  }\n", a)]
        for needle in ("EM.sourceListing(", "isConnected"):
            self.assertIn(needle, fn)
        self.assertIn("Model catalog", self.page)

    def test_fix_round_structural_guards(self):
        # F1/F2/F3/F6 are behaviour-tested under node (TestOrListingBehaviour); these cover what a stub DOM cannot.
        with open(os.path.join(_WEB, "ext_models.css"), encoding="utf-8") as fh:
            css = fh.read()
        self.assertRegex(css, r"\.mixorlist\.is-busy button")                    # F2: other buttons inert while saving
        self.assertRegex(self.sec, r"srv\.cfg\.MIX_MODELS; return m \? \(m\.value \|\| ''\) : null")   # F1 wiring in the dialog
        self.assertRegex(self.mdl, r'showing the last listing" \+ \(j\.error')    # F5: stale note carries the error

    def test_mix_keys_only_rendered_in_the_models_section(self):
        for key in ("MIX_WRAPPER", "MIX_ROLES", "MIX_MODELS"):
            rows = [m.start() for m in re.finditer(r"serverRow\([^,]+,\s*'%s'" % key, self.dlg)]
            self.assertEqual(len(rows), 1, key)
            self.assertTrue(self.dlg.index("function modelsSection()") < rows[0] < self.dlg.index("function renderSection()"), key)
        for n in sorted(os.listdir(_WEB)):
            if n.endswith(".js") and n != "ext_cr_dialogs.js":
                self.assertNotRegex(open(os.path.join(_WEB, n), encoding="utf-8").read(), r"serverRow\([^)]*MIX_", n)

    def test_old_actions_blob_is_gone(self):
        self.assertNotIn("ExtModels.actions", self.page)
        self.assertNotIn("actions: actions", self.mdl)

    def test_wrapper_background_snippet_is_a_bounded_disclosure(self):
        with open(os.path.join(_WEB, "ext_models.css"), encoding="utf-8") as fh:
            css = fh.read()
        for selector in (".mixbg-title", ".mixbg-summary", ".mixbg-head", ".mixbg-copy",
                         ".mixbg-code", ".mixbg-pre", ".mixbg-step", ".mixbg-inline"):
            self.assertIn(selector, css)
        self.assertIn("overflow-x: auto", css)
        self.assertIn("white-space: pre", css)
        self.assertIn("border: 1px solid var(--line-default)", css)
        self.assertIn("overflow-wrap: anywhere", css)
        page_html = page.build_page()
        self.assertIn("Show the lines to add", page_html)
        self.assertIn("work in the background", page_html)


_RESUME_DOM = _DOM + r"""
(function () {
  var orig = mk;
  mk = function (tag) {
    var e = orig(tag);
    e.parentNode = null;
    e.appendChild = function (c) { e.children.push(c); c.parentNode = e; return c; };
    e.removeChild = function (c) { var i = e.children.indexOf(c); if (i >= 0) e.children.splice(i, 1); c.parentNode = null; return c; };
    e.remove = function () { if (e.parentNode) e.parentNode.removeChild(e); e.isConnected = false; };
    e.focus = function () { document.activeElement = e; };
    e.removeEventListener = function (t, f) { e.listeners[t] = (e.listeners[t] || []).filter(function (x) { return x !== f; }); };
    e.querySelectorAll = function () { return []; };
    return e;
  };
  document.createElement = mk;
  document.body = mk('body');
  document.activeElement = null;
  document.addEventListener = function () {};
  document.removeEventListener = function () {};
})();
"""

_RESUME_DATA = r"""
var WRAPPER = {
  wrapper: {path: '/b/w1', name: 'w1', kind: 'mix', confidence: 'exact', note: '', error: ''},
  choices: [{path: 'claude', name: 'claude', kind: 'plain', label: 'claude'},
            {path: '/b/w1', name: 'w1', kind: 'mix', label: 'w1'}],
  models_kind: 'mix', models_note: 'server note',
  record: {wrapper: '/b/w1', name: 'w1', roles: {main: 'm-old'}, labels: {}},
  recreate: '', silent_gateway: false
};
var MODELS = {
  roles: [{id: 'main', label: 'Supervisor', tier: null, hint: ''},
          {id: 'implementer', label: 'Sonnet-tier', tier: 'sonnet', hint: ''}],
  tier_labels: {sonnet: 'Sonnet'},
  labels: {mapped: 'your mapping', none_in_tier: 'none'},
  wrappers: [{path: '/b/w1', name: 'w1', kind: 'mix', pickable: ['main', 'implementer'],
              servable_by_role: {main: ['m-1', 'm-old'], implementer: ['m-2']},
              servable_tier: {'m-1': 'sonnet', 'm-old': 'sonnet'}, pinned: {}, blocked_by_role: {}, roles: {}}],
  defaults: {roles: {}}, openrouter: {}
};
function stubFetch(postStatus, postBody) {
  var state = {posts: [], order: []};
  global.fetch = function (u, o) {
    if (o && o.method === 'POST') {
      state.posts.push({url: u, body: JSON.parse(o.body)});
      state.order.push('post');
      return Promise.resolve({ok: postStatus < 400, status: postStatus,
                              json: function () { return Promise.resolve(postBody); }});
    }
    if (u === '/api/models') return Promise.resolve({ok: true, status: 200,
      json: function () { return Promise.resolve(MODELS); }});
    if (u.indexOf('/api/session/wrapper') === 0) return Promise.resolve({ok: true, status: 200,
      json: function () { return Promise.resolve(WRAPPER); }});
    return Promise.resolve({ok: false, status: 404, json: function () { return Promise.resolve({}); }});
  };
  return state;
}
"""


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestResumeDialogModels(unittest.TestCase):
    """The resume dialog's collapsed Models section saves picks to /api/session/models before resolving."""

    def run_js(self, body):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(_RESUME_DOM + _RESUME_DATA + body)
        self.addCleanup(os.unlink, fh.name)
        r = subprocess.run(["node", fh.name, os.path.join(_WEB, "ext_models.js")],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[:1200])
        return json.loads(r.stdout.split("OUT:", 1)[1])

    def test_resume_dialog_saves_picks_before_resolving(self):
        out = self.run_js(r"""
(async function () {
  var st = stubFetch(200, {ok: true, sid: 'session', wrapper: '/b/w1', roles: {main: 'm-1'}, live_pane: false});
  var resolved = 'pending';
  EM.resumeChoice('session', true).then(function (v) { resolved = v; st.order.push('resolve'); });
  await flush(); await flush();
  var sec = all(document.body, function (n) { return n.className === 'mixsec mixresume-models'; })[0];
  sec.open = true; sec.fire('toggle');
  await flush(); await flush();
  var sels = all(sec, function (n) { return n.tag === 'select'; });
  sels[0].value = 'm-1';
  btn(document.body, 'Resume')[0].onclick();
  await flush(); await flush(); await flush();
  console.log('OUT:' + JSON.stringify({posts: st.posts, order: st.order, resolved: resolved, n: sels.length}));
})();
""")
        self.assertEqual(out["n"], 2)
        self.assertEqual(out["posts"], [{"url": "/api/session/models",
                                         "body": {"id": "session", "wrapper": "/b/w1", "roles": {"main": "m-1"}}}])
        self.assertEqual(out["order"], ["post", "resolve"])
        self.assertEqual(out["resolved"], "/b/w1")

    def test_resume_dialog_400_keeps_it_open_with_the_error(self):
        out = self.run_js(r"""
(async function () {
  var st = stubFetch(400, {error: 'nope'});
  var resolved = 'pending';
  EM.resumeChoice('session', true).then(function (v) { resolved = v; });
  await flush(); await flush();
  var sec = all(document.body, function (n) { return n.className === 'mixsec mixresume-models'; })[0];
  sec.open = true; sec.fire('toggle');
  await flush(); await flush();
  var sels = all(sec, function (n) { return n.tag === 'select'; });
  sels[0].value = 'm-1';
  btn(document.body, 'Resume')[0].onclick();
  await flush(); await flush();
  var errs = all(document.body, function (n) { return n.className === 'mixresume-error'; })
    .map(function (n) { return n.textContent; });
  console.log('OUT:' + JSON.stringify({resolved: resolved, errs: errs}));
})();
""")
        self.assertEqual(out["resolved"], "pending")
        self.assertIn("nope", out["errs"])

    def test_resume_dialog_collapsed_models_posts_nothing(self):
        out = self.run_js(r"""
(async function () {
  var st = stubFetch(200, {ok: true, live_pane: false});
  var resolved = 'pending';
  EM.resumeChoice('session', true).then(function (v) { resolved = v; });
  await flush(); await flush();
  btn(document.body, 'Resume')[0].onclick();
  await flush(); await flush();
  console.log('OUT:' + JSON.stringify({posts: st.posts, resolved: resolved}));
})();
""")
        self.assertEqual(out["posts"], [])
        self.assertEqual(out["resolved"], "/b/w1")

    def test_resume_dialog_save_is_atomic_on_the_wrapper_it_started_for(self):
        out = self.run_js(r"""
(async function () {
  WRAPPER.choices.push({path: '/b/w2', name: 'w2', kind: 'mix', label: 'w2'});
  MODELS.wrappers.push({path: '/b/w2', name: 'w2', kind: 'mix', pickable: ['main', 'implementer'],
                        servable_by_role: {main: ['m-1', 'm-old'], implementer: ['m-2']},
                        servable_tier: {'m-1': 'sonnet', 'm-old': 'sonnet'}, pinned: {}, blocked_by_role: {}, roles: {}});
  var posts = [], resolvers = [];
  global.fetch = function (u, o) {
    if (o && o.method === 'POST') {
      posts.push({url: u, body: JSON.parse(o.body)});
      return new Promise(function (res) {
        resolvers.push(function () { res({ok: true, status: 200,
          json: function () { return Promise.resolve({ok: true, live_pane: false}); }}); });
      });
    }
    if (u === '/api/models') return Promise.resolve({ok: true, status: 200,
      json: function () { return Promise.resolve(MODELS); }});
    if (u.indexOf('/api/session/wrapper') === 0) return Promise.resolve({ok: true, status: 200,
      json: function () { return Promise.resolve(WRAPPER); }});
    return Promise.resolve({ok: false, status: 404, json: function () { return Promise.resolve({}); }});
  };
  var resolved = 'pending';
  EM.resumeChoice('session', true).then(function (v) { resolved = v; });
  await flush(); await flush();
  var sec = all(document.body, function (n) { return n.className === 'mixsec mixresume-models'; })[0];
  sec.open = true; sec.fire('toggle');
  await flush(); await flush();
  var sels = all(sec, function (n) { return n.tag === 'select'; });
  sels[0].value = 'm-1';
  var resume = btn(document.body, 'Resume')[0];
  resume.onclick();
  await flush();
  var wsel = all(document.body, function (n) { return n.tag === 'select'; })[0];
  wsel.value = '/b/w2'; if (wsel.onchange) wsel.onchange(); wsel.fire('change');
  var disabledDuring = resume.disabled;
  if (!resume.disabled) resume.onclick();          // a real click on a disabled button does nothing
  await flush();
  resolvers.forEach(function (f) { f(); });
  await flush(); await flush(); await flush();
  console.log('OUT:' + JSON.stringify({posts: posts, resolved: resolved, disabledDuring: disabledDuring}));
})();
""")
        self.assertEqual(out["posts"], [{"url": "/api/session/models",
                                         "body": {"id": "session", "wrapper": "/b/w1", "roles": {"main": "m-1"}}}])
        self.assertEqual(out["resolved"], "/b/w1")
        self.assertIs(out["disabledDuring"], True)

    def test_resume_dialog_warms_openrouter_listing(self):
        out = self.run_js(r"""
(async function () {
  var warmCalls = 0, modelCalls = 0, release;
  var gate = new Promise(function (r) { release = r; });
  var cold = {roles: MODELS.roles, tier_labels: MODELS.tier_labels, labels: MODELS.labels,
              defaults: MODELS.defaults, openrouter: {enabled: true, known: false, label: 'LOADING-SRV'},
              wrappers: [{path: '/b/w1', name: 'w1', kind: 'mix', pickable: ['main', 'implementer'],
                          servable_by_role: {main: ['m-1'], implementer: ['m-2']},
                          servable_tier: {'m-1': 'sonnet'}, pinned: {}, blocked_by_role: {}, roles: {}}]};
  var warm = {roles: MODELS.roles, tier_labels: MODELS.tier_labels, labels: MODELS.labels,
              defaults: MODELS.defaults, openrouter: {enabled: true, known: true, label: ''},
              wrappers: [{path: '/b/w1', name: 'w1', kind: 'mix', pickable: ['main', 'implementer'],
                          servable_by_role: {main: ['m-1', 'amazon/ergo-1.0'], implementer: ['m-2']},
                          servable_tier: {'m-1': 'sonnet', 'amazon/ergo-1.0': 'sonnet'}, pinned: {},
                          blocked_by_role: {}, roles: {}}]};
  global.fetch = function (u, o) {
    if (u === '/api/models') {
      modelCalls++;
      var body = modelCalls === 1 ? cold : warm;
      return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve(body); }});
    }
    if (u === '/api/models/openrouter') {
      warmCalls++;
      return gate.then(function () { return {ok: true, status: 200,
        json: function () { return Promise.resolve({state: 'ok'}); }}; });
    }
    if (u.indexOf('/api/session/wrapper') === 0) return Promise.resolve({ok: true, status: 200,
      json: function () { return Promise.resolve(WRAPPER); }});
    return Promise.resolve({ok: false, status: 404, json: function () { return Promise.resolve({}); }});
  };
  EM.resumeChoice('session', true);
  await flush(); await flush();
  var sec = all(document.body, function (n) { return n.className === 'mixsec mixresume-models'; })[0];
  sec.open = true; sec.fire('toggle');
  await flush(); await flush();
  var coldLabel = text(sec).indexOf('LOADING-SRV') >= 0;
  release();
  await flush(); await flush(); await flush();
  var sels = all(sec, function (n) { return n.tag === 'select'; });
  var opts = all(sels[0], function (n) { return n.tag === 'option'; }).map(function (n) { return n.value; });
  console.log('OUT:' + JSON.stringify({warmCalls: warmCalls, coldLabel: coldLabel,
    has: opts.indexOf('amazon/ergo-1.0') >= 0, enabled: !sels[0].disabled}));
})();
""")
        self.assertEqual(out["warmCalls"], 1)
        self.assertIs(out["coldLabel"], True)
        self.assertIs(out["has"], True)
        self.assertIs(out["enabled"], True)

    def test_resume_dialog_warm_retries_loading_then_reloads(self):
        out = self.run_js(r"""
(async function () {
  var warmCalls = 0, modelCalls = 0;
  var cold = {roles: MODELS.roles, tier_labels: MODELS.tier_labels, labels: MODELS.labels,
              defaults: MODELS.defaults, openrouter: {enabled: true, known: false, label: 'LOADING-SRV'},
              wrappers: [{path: '/b/w1', name: 'w1', kind: 'mix', pickable: ['main', 'implementer'],
                          servable_by_role: {main: ['m-1', 'm-old'], implementer: ['m-2']},
                          servable_tier: {'m-1': 'sonnet', 'm-old': 'sonnet'}, pinned: {}, blocked_by_role: {}, roles: {}}]};
  var warm = {roles: MODELS.roles, tier_labels: MODELS.tier_labels, labels: MODELS.labels,
              defaults: MODELS.defaults, openrouter: {enabled: true, known: true, label: ''},
              wrappers: [{path: '/b/w1', name: 'w1', kind: 'mix', pickable: ['main', 'implementer'],
                          servable_by_role: {main: ['m-1', 'm-old', 'amazon/ergo-1.0'], implementer: ['m-2']},
                          servable_tier: {'m-1': 'sonnet', 'm-old': 'sonnet', 'amazon/ergo-1.0': 'sonnet'},
                          pinned: {}, blocked_by_role: {}, roles: {}}]};
  global.fetch = function (u, o) {
    if (u === '/api/models') {
      modelCalls++;
      var body = modelCalls === 1 ? cold : warm;
      return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve(body); }});
    }
    if (u === '/api/models/openrouter') {
      warmCalls++;
      return Promise.resolve({ok: true, status: 200,
        json: function () { return Promise.resolve({state: warmCalls === 1 ? 'loading' : 'ok'}); }});
    }
    if (u.indexOf('/api/session/wrapper') === 0) return Promise.resolve({ok: true, status: 200,
      json: function () { return Promise.resolve(WRAPPER); }});
    return Promise.resolve({ok: false, status: 404, json: function () { return Promise.resolve({}); }});
  };
  EM.resumeChoice('session', true);
  await flush(); await flush();
  var sec = all(document.body, function (n) { return n.className === 'mixsec mixresume-models'; })[0];
  sec.open = true; sec.fire('toggle');
  await flush(); await flush();
  var sels = all(sec, function (n) { return n.tag === 'select'; });
  var before = all(sels[0], function (n) { return n.tag === 'option'; }).map(function (n) { return n.value; });
  var callsBefore = warmCalls;
  runTimers();
  await flush(); await flush(); await flush(); await flush();
  var sels2 = all(sec, function (n) { return n.tag === 'select'; });
  var opts = all(sels2[0], function (n) { return n.tag === 'option'; }).map(function (n) { return n.value; });
  console.log('OUT:' + JSON.stringify({warmCalls: warmCalls, callsBefore: callsBefore, before: before,
    has: opts.indexOf('amazon/ergo-1.0') >= 0, modelCalls: modelCalls}));
})();
""")
        self.assertEqual(out["callsBefore"], 1)          # the first read was the loading one
        self.assertEqual(out["warmCalls"], 2)            # the timer ran the shared retry loop
        self.assertNotIn("amazon/ergo-1.0", out["before"])
        self.assertIs(out["has"], True)                  # ok -> reload -> the new id is offered
        self.assertEqual(out["modelCalls"], 2)

    def test_warm_listing_retry_caps_at_twenty_reads(self):
        out = self.run_js(r"""
(async function () {
  var warmCalls = 0;
  var cold = {roles: MODELS.roles, tier_labels: MODELS.tier_labels, labels: MODELS.labels,
              defaults: MODELS.defaults, openrouter: {enabled: true, known: false, label: 'LOADING-SRV'},
              wrappers: MODELS.wrappers};
  global.fetch = function (u, o) {
    if (u === '/api/models') return Promise.resolve({ok: true, status: 200,
      json: function () { return Promise.resolve(cold); }});
    if (u === '/api/models/openrouter') {
      warmCalls++;
      return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve({state: 'loading'}); }});
    }
    if (u.indexOf('/api/session/wrapper') === 0) return Promise.resolve({ok: true, status: 200,
      json: function () { return Promise.resolve(WRAPPER); }});
    return Promise.resolve({ok: false, status: 404, json: function () { return Promise.resolve({}); }});
  };
  EM.resumeChoice('session', true);
  await flush(); await flush();
  var sec = all(document.body, function (n) { return n.className === 'mixsec mixresume-models'; })[0];
  sec.open = true; sec.fire('toggle');
  await flush(); await flush();
  for (var i = 0; i < 25; i++) { runTimers(); await flush(); await flush(); }
  console.log('OUT:' + JSON.stringify({warmCalls: warmCalls, timers: Object.keys(timers).length}));
})();
""")
        self.assertEqual(out["warmCalls"], 20)          # n < 20: the cap is the loop's own bound
        self.assertEqual(out["timers"], 0)              # and it stopped scheduling

    def test_warm_stops_when_the_dialog_closes(self):
        out = self.run_js(r"""
(async function () {
  var warmCalls = 0;
  var cold = {roles: MODELS.roles, tier_labels: MODELS.tier_labels, labels: MODELS.labels,
              defaults: MODELS.defaults, openrouter: {enabled: true, known: false, label: 'LOADING-SRV'},
              wrappers: MODELS.wrappers};
  global.fetch = function (u, o) {
    if (u === '/api/models') return Promise.resolve({ok: true, status: 200,
      json: function () { return Promise.resolve(cold); }});
    if (u === '/api/models/openrouter') {
      warmCalls++;
      return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve({state: 'loading'}); }});
    }
    if (u.indexOf('/api/session/wrapper') === 0) return Promise.resolve({ok: true, status: 200,
      json: function () { return Promise.resolve(WRAPPER); }});
    return Promise.resolve({ok: false, status: 404, json: function () { return Promise.resolve({}); }});
  };
  EM.resumeChoice('session', true);
  await flush(); await flush();
  var sec = all(document.body, function (n) { return n.className === 'mixsec mixresume-models'; })[0];
  sec.open = true; sec.fire('toggle');
  await flush(); await flush();
  var before = warmCalls;
  btn(document.body, 'Cancel')[0].onclick();          // close() removes the backdrop -> isConnected false
  await flush();
  for (var i = 0; i < 5; i++) { runTimers(); await flush(); await flush(); }
  console.log('OUT:' + JSON.stringify({before: before, warmCalls: warmCalls}));
})();
""")
        self.assertEqual(out["before"], 1)
        self.assertEqual(out["warmCalls"], 1)           # no read after the dialog closed

    def test_exact_resume_precheck_shows_busy_on_the_control_and_restores(self):
        out = self.run_js(r"""
(async function () {
  var ctl = mk('button'); ctl.textContent = 'Resume';
  document.body.appendChild(ctl); ctl.focus();
  var wrapperCalls = 0, warmCalls = 0;
  global.fetch = function (u, o) {
    if (u === '/api/models/openrouter') {
      warmCalls++;
      return Promise.resolve({ok: true, status: 200,
        json: function () { return Promise.resolve({state: warmCalls === 1 ? 'loading' : 'ok'}); }});
    }
    if (u.indexOf('/api/session/wrapper') === 0) {
      wrapperCalls++;
      return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve({
        wrapper: WRAPPER.wrapper, choices: WRAPPER.choices, models_kind: 'mix', models_note: '',
        record: WRAPPER.record, recreate: '', silent_gateway: false,
        defaults_pending: wrapperCalls === 1, default_blocked: {}}); }});
    }
    return Promise.resolve({ok: false, status: 404, json: function () { return Promise.resolve({}); }});
  };
  var resolved = 'pending';
  EM.resumeChoice('session', false).then(function (v) { resolved = v; });
  await flush(); await flush();
  var busy = {disabled: ctl.disabled, text: ctl.textContent};
  runTimers();
  await flush(); await flush(); await flush(); await flush();
  console.log('OUT:' + JSON.stringify({busy: busy, after: {disabled: ctl.disabled, text: ctl.textContent},
    resolved: resolved, wrapperCalls: wrapperCalls}));
})();
""")
        self.assertEqual(out["busy"], {"disabled": True, "text": "Checking models…"})
        self.assertEqual(out["after"], {"disabled": False, "text": "Resume"})
        self.assertEqual(out["resolved"], "/b/w1")
        self.assertEqual(out["wrapperCalls"], 2)

    def test_exact_resume_precheck_restores_the_control_when_the_dialog_opens(self):
        out = self.run_js(r"""
(async function () {
  var ctl = mk('button'); ctl.textContent = 'Resume';
  document.body.appendChild(ctl); ctl.focus();
  var wrapperCalls = 0, warmCalls = 0;
  global.fetch = function (u, o) {
    if (u === '/api/models/openrouter') {
      warmCalls++;
      return Promise.resolve({ok: true, status: 200,
        json: function () { return Promise.resolve({state: warmCalls === 1 ? 'loading' : 'ok'}); }});
    }
    if (u.indexOf('/api/session/wrapper') === 0) {
      wrapperCalls++;
      return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve({
        wrapper: WRAPPER.wrapper, choices: WRAPPER.choices, models_kind: 'mix', models_note: '',
        record: WRAPPER.record, recreate: '', silent_gateway: false,
        defaults_pending: wrapperCalls === 1,
        default_blocked: wrapperCalls === 1 ? {} : {implementer: 'OFF-KEY'}}); }});
    }
    return Promise.resolve({ok: false, status: 404, json: function () { return Promise.resolve({}); }});
  };
  EM.resumeChoice('session', false);
  await flush(); await flush();
  var busy = {disabled: ctl.disabled, text: ctl.textContent};
  runTimers();
  await flush(); await flush(); await flush(); await flush();
  var dlg = all(document.body, function (n) { return n.className === 'mixresume'; })[0];
  console.log('OUT:' + JSON.stringify({busy: busy, after: {disabled: ctl.disabled, text: ctl.textContent},
    dialog: !!dlg}));
})();
""")
        self.assertEqual(out["busy"], {"disabled": True, "text": "Checking models…"})
        self.assertEqual(out["after"], {"disabled": False, "text": "Resume"})
        self.assertIs(out["dialog"], True)

    def test_warm_reload_keeps_in_progress_role_picks(self):
        out = self.run_js(r"""
(async function () {
  var warmCalls = 0, modelCalls = 0;
  var cold = {roles: MODELS.roles, tier_labels: MODELS.tier_labels, labels: MODELS.labels,
              defaults: MODELS.defaults, openrouter: {enabled: true, known: false, label: 'LOADING-SRV'},
              wrappers: [{path: '/b/w1', name: 'w1', kind: 'mix', pickable: ['main', 'implementer'],
                          servable_by_role: {main: ['m-1', 'm-old'], implementer: ['m-2']},
                          servable_tier: {'m-1': 'sonnet', 'm-old': 'sonnet'}, pinned: {}, blocked_by_role: {}, roles: {}}]};
  var warm = {roles: MODELS.roles, tier_labels: MODELS.tier_labels, labels: MODELS.labels,
              defaults: MODELS.defaults, openrouter: {enabled: true, known: true, label: ''},
              wrappers: [{path: '/b/w1', name: 'w1', kind: 'mix', pickable: ['main', 'implementer'],
                          servable_by_role: {main: ['m-1', 'm-old'], implementer: ['m-3']},
                          servable_tier: {'m-1': 'sonnet', 'm-old': 'sonnet'}, pinned: {}, blocked_by_role: {}, roles: {}}]};
  global.fetch = function (u, o) {
    if (u === '/api/models') {
      modelCalls++;
      var body = modelCalls === 1 ? cold : warm;
      return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve(body); }});
    }
    if (u === '/api/models/openrouter') {
      warmCalls++;
      return Promise.resolve({ok: true, status: 200,
        json: function () { return Promise.resolve({state: warmCalls === 1 ? 'loading' : 'ok'}); }});
    }
    if (u.indexOf('/api/session/wrapper') === 0) return Promise.resolve({ok: true, status: 200,
      json: function () { return Promise.resolve(WRAPPER); }});
    return Promise.resolve({ok: false, status: 404, json: function () { return Promise.resolve({}); }});
  };
  EM.resumeChoice('session', true);
  await flush(); await flush();
  var sec = all(document.body, function (n) { return n.className === 'mixsec mixresume-models'; })[0];
  sec.open = true; sec.fire('toggle');
  await flush(); await flush();
  var sels = all(sec, function (n) { return n.tag === 'select'; });
  sels[0].value = 'm-1';                              // the user's in-progress picks
  sels[1].value = 'm-2';
  runTimers();
  await flush(); await flush(); await flush(); await flush();
  var sels2 = all(sec, function (n) { return n.tag === 'select'; });
  console.log('OUT:' + JSON.stringify({main: sels2[0].value, impl: sels2[1].value,
    implOpts: all(sels2[1], function (n) { return n.tag === 'option'; }).map(function (n) { return n.value; })}));
})();
""")
        self.assertEqual(out["main"], "m-1")            # still served -> the pick survives the warm repaint
        self.assertEqual(out["impl"], "")               # m-2 gone -> falls back to the saved-record preset (not served)
        self.assertNotIn("m-2", out["implOpts"])

    def test_new_session_warm_reload_keeps_in_progress_role_picks(self):
        out = self.run_js(r"""
(async function () {
  var warmCalls = 0, modelCalls = 0;
  function body(servable, known) {
    return {roles: MODELS.roles, tier_labels: MODELS.tier_labels, labels: MODELS.labels,
            defaults: {roles: {}, picker_wrapper: '/b/w1'},
            openrouter: {enabled: true, known: known, label: known ? '' : 'LOADING-SRV'},
            wrappers: [{path: '/b/w1', name: 'w1', kind: 'mix', pickable: ['main', 'implementer'],
                        servable_by_role: servable,
                        servable_tier: {'m-1': 'sonnet', 'm-old': 'sonnet'}, pinned: {}, blocked_by_role: {}, roles: {}}]};
  }
  var cold = body({main: ['m-1', 'm-old'], implementer: ['m-2']}, false);
  var warm = body({main: ['m-1', 'm-old'], implementer: ['m-2']}, true);
  global.fetch = function (u, o) {
    if (u === '/api/models') {
      modelCalls++;
      var b = modelCalls === 1 ? cold : warm;
      return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve(b); }});
    }
    if (u === '/api/models/openrouter') {
      warmCalls++;
      return Promise.resolve({ok: true, status: 200,
        json: function () { return Promise.resolve({state: warmCalls === 1 ? 'loading' : 'ok'}); }});
    }
    return Promise.resolve({ok: false, status: 404, json: function () { return Promise.resolve({}); }});
  };
  var host = mk('div'); document.body.appendChild(host);
  var m = EM.mount(host), det = host.children[0];
  det.open = true; det.fire('toggle');
  await flush(); await flush();
  var sels = all(det, function (n) { return n.tag === 'select'; });
  sels[1].value = 'm-1';                              // sels[0] is the wrapper select
  runTimers();
  await flush(); await flush(); await flush(); await flush();
  var sels2 = all(det, function (n) { return n.tag === 'select'; });
  console.log('OUT:' + JSON.stringify({main: sels2[1].value, modelCalls: modelCalls}));
})();
""")
        self.assertEqual(out["main"], "m-1")            # the new-session picker shares the same keep-picks path
        self.assertEqual(out["modelCalls"], 2)

    def _recorded(self, change):
        return self.run_js(r"""
(async function () {
  WRAPPER.record = {wrapper: '/b/w1', name: 'w1', roles: {main: 'm-gone', implementer: 'm-2'}, labels: {}};
  MODELS.wrappers[0].servable_by_role.implementer = ['m-2', 'm-3'];
  MODELS.wrappers[0].blocked_by_role = {main: [{id: 'm-gone', reason: 'removed from your key'}]};
  var st = stubFetch(200, {ok: true, live_pane: false}), resolved = 'pending';
  EM.resumeChoice('session', true).then(function (v) { resolved = v; });
  await flush(); await flush();
  var sec = all(document.body, function (n) { return n.className === 'mixsec mixresume-models'; })[0];
  sec.open = true; sec.fire('toggle');
  await flush(); await flush();
  var sels = all(sec, function (n) { return n.tag === 'select'; }), said = text(sec);
  """ + change + r"""
  btn(document.body, 'Resume')[0].onclick();
  await flush(); await flush(); await flush();
  console.log('OUT:' + JSON.stringify({posts: st.posts.map(function (p) { return p.body.roles; }), resolved: resolved, said: said}));
})();
""")

    def test_untouched_resume_keeps_a_recorded_pick_it_cannot_offer(self):                   # review B M3
        out = self._recorded("")
        self.assertEqual((out["posts"], out["resolved"]), ([], "/b/w1"))
        self.assertIn("Saved pick m-gone can't run now: removed from your key. It stays saved", out["said"])

    def test_changing_one_role_carries_the_recorded_pick_it_cannot_offer(self):
        out = self._recorded("sels[1].value = 'm-3';")
        self.assertEqual(out["posts"], [{"main": "m-gone", "implementer": "m-3"}])

    def test_an_offered_recorded_pick_can_still_be_cleared(self):
        out = self._recorded("sels[1].value = '';")
        self.assertEqual(out["posts"], [{"main": "m-gone"}])

    def test_blocked_default_without_the_shared_ui_opens_the_full_dialog(self):
        # The page always has UI.modals, where the small confirmation comes first (test_render_smoke).
        out = self.run_js(r"""
(async function () {
  WRAPPER.default_blocked = {implementer: 'X'};
  MODELS.wrappers[0].default_blocked = {implementer: 'OFF-KEY-FROM-SERVER'};
  stubFetch(200, {ok: true, live_pane: false});
  var resolved = 'pending';
  EM.resumeChoice('session', false).then(function (v) { resolved = v; });
  await flush(); await flush(); await flush();
  var dlg = all(document.body, function (n) { return n.className === 'mixresume'; })[0];
  var sec = all(dlg, function (n) { return n.className === 'mixsec mixresume-models'; })[0];
  var sels = all(sec, function (n) { return n.tag === 'select'; });
  console.log('OUT:' + JSON.stringify({resolved: resolved, dialog: !!dlg, open: sec.open,
    first: sels[1] && sels[1].children[0] ? sels[1].children[0].textContent : ''}));
})();
""")
        self.assertEqual(out["resolved"], "pending")
        self.assertIs(out["dialog"], True)
        self.assertIs(out["open"], True)
        self.assertIn("OFF-KEY-FROM-SERVER", out["first"])

    def test_exact_resume_with_pending_defaults_warms_then_rechecks(self):
        out = self.run_js(r"""
(async function () {
  var wrapperCalls = 0, warmCalls = 0;
  global.fetch = function (u, o) {
    if (u === '/api/models/openrouter') {
      warmCalls++;
      return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve({state: 'ok'}); }});
    }
    if (u.indexOf('/api/session/wrapper') === 0) {
      wrapperCalls++;
      var body = {wrapper: WRAPPER.wrapper, choices: WRAPPER.choices, models_kind: 'mix', models_note: '',
                  record: WRAPPER.record, recreate: '', silent_gateway: false,
                  defaults_pending: wrapperCalls === 1, default_blocked: {}};
      return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve(body); }});
    }
    return Promise.resolve({ok: false, status: 404, json: function () { return Promise.resolve({}); }});
  };
  var resolved = 'pending';
  EM.resumeChoice('session', false).then(function (v) { resolved = v; });
  await flush(); await flush(); await flush(); await flush();
  console.log('OUT:' + JSON.stringify({resolved: resolved, warmCalls: warmCalls, wrapperCalls: wrapperCalls}));
})();
""")
        self.assertEqual(out["resolved"], "/b/w1")
        self.assertEqual(out["warmCalls"], 1)
        self.assertEqual(out["wrapperCalls"], 2)
        out = self.run_js(r"""
(async function () {
  var warmCalls = 0;
  global.fetch = function (u, o) {
    if (u === '/api/models/openrouter') {
      warmCalls++;
      return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve({state: 'error'}); }});
    }
    if (u.indexOf('/api/session/wrapper') === 0) {
      return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve({
        wrapper: WRAPPER.wrapper, choices: WRAPPER.choices, models_kind: 'mix', models_note: '',
        record: WRAPPER.record, recreate: '', silent_gateway: false,
        defaults_pending: true, default_blocked: {}}); }});
    }
    return Promise.resolve({ok: false, status: 404, json: function () { return Promise.resolve({}); }});
  };
  var resolved = 'pending';
  EM.resumeChoice('session', false).then(function (v) { resolved = v; });
  await flush(); await flush(); await flush(); await flush();
  console.log('OUT:' + JSON.stringify({resolved: resolved, warmCalls: warmCalls}));
})();
""")
        self.assertEqual(out["resolved"], "/b/w1")       # fail-open, exactly like a launch
        self.assertEqual(out["warmCalls"], 1)

    def test_resume_dialog_scanning_listing_refetches_on_reopen(self):
        out = self.run_js(r"""
(async function () {
  var calls = 0;
  var scanBody = {scanning: true, wrappers: [], roles: MODELS.roles, tier_labels: MODELS.tier_labels,
                  labels: MODELS.labels, defaults: MODELS.defaults};
  global.fetch = function (u, o) {
    if (u === '/api/models') {
      calls++;
      var body = calls === 1 ? scanBody : MODELS;
      return Promise.resolve({ok: true, status: 200, json: function () { return Promise.resolve(body); }});
    }
    if (u.indexOf('/api/session/wrapper') === 0) return Promise.resolve({ok: true, status: 200,
      json: function () { return Promise.resolve(WRAPPER); }});
    return Promise.resolve({ok: false, status: 404, json: function () { return Promise.resolve({}); }});
  };
  EM.resumeChoice('session', true);
  await flush(); await flush();
  var sec = all(document.body, function (n) { return n.className === 'mixsec mixresume-models'; })[0];
  sec.open = true; sec.fire('toggle');
  await flush(); await flush();
  var sels = all(sec, function (n) { return n.tag === 'select'; });
  var first = {disabled: sels[0].disabled, n: sels.length};
  sec.open = false; sec.fire('toggle');
  sec.open = true; sec.fire('toggle');
  await flush(); await flush();
  var sels2 = all(sec, function (n) { return n.tag === 'select'; });
  console.log('OUT:' + JSON.stringify({first: first, after: {disabled: sels2[0].disabled, n: sels2.length}, calls: calls}));
})();
""")
        self.assertEqual(out["first"]["disabled"], True)
        self.assertEqual(out["after"], {"disabled": False, "n": 2})
        self.assertEqual(out["calls"], 2)


_BOOT = r"""
var cur='one', timer=1, sideTimer=2, eventStreamOpen=false, lastListTick=0, LIST_POLL_MS=5000, LIST_STREAM_POLL_MS=15000;
var document={visibilityState:'visible',addEventListener:(n,f)=>{globalThis.visibility=f},dispatchEvent:(ev)=>{calls.push(ev.type==='bob:models:stream'?'stream:'+ev.detail.open:'models:'+ev.detail.n);}};
var CustomEvent=function(type,opts){return {type:type,detail:(opts&&opts.detail)||{}};};
var localStorage={getItem:()=>JSON.stringify(1000)};
var calls=[], intervals=[];
var window={};
function clearInterval(x){};
function setInterval(f,ms){if(f!==poll && f!==sideTick) throw Error('incorrect timer callback');intervals.push(ms);return intervals.length+2;}
function poll(){calls.push('detail');}
function loadSide(){calls.push('list');}
function sideTick(){loadSide();}
function emit(name){calls.push('emit:'+name);}
function EventSource(url){this.url=url;this.handlers={};globalThis.source=this;}
EventSource.prototype.addEventListener=function(n,f){this.handlers[n]=f;};
EventSource.prototype.close=function(){this.closed=true};
"""


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestModelPush(unittest.TestCase):
    """The backend-push seam (P0): the one /api/events listener gates the sidebar/detail on `list` and the model
    picker on `models`, and the Shared picker refetches only still-connected mounts, with no client poll while the
    stream is open."""

    def test_boot_v_handler_gates_list_and_models_and_sets_stream(self):
        with open(os.path.join(_WEB, "ext_cr_boot.js"), encoding="utf-8") as fh:
            boot = fh.read()
        section = boot[boot.index("  function readPollMs()"):boot.index("  // track() (app.js)")]
        script = _BOOT + section + r"""
if(source.url!=='/api/events') throw Error('wrong URL');
source.onopen();
if(calls.join(',')!=='list,detail,stream:true') throw Error('open refetches then sets stream open: '+calls);
calls=[];
source.handlers.v({data:'{"list":3,"models":1}'});
if(calls.join(',')!=='emit:events:v') throw Error('first event only sets baselines: '+calls);
calls=[];
source.handlers.v({data:'{"list":4}'});
if(calls.join(',')!=='emit:events:v,list,detail') throw Error('a list change refetches: '+calls);
calls=[];
source.handlers.v({data:'{"list":4,"models":2}'});
if(calls.join(',')!=='emit:events:v,models:2') throw Error('a models change only pings the picker: '+calls);
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(script)
        self.addCleanup(os.unlink, fh.name)
        r = subprocess.run(["node", "-e", "eval(require('fs').readFileSync(process.argv[1], 'utf8'))", fh.name],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[:600])

    def _run_models(self, script):
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as fh:
            fh.write(_DOM + script)
        self.addCleanup(os.unlink, fh.name)
        r = subprocess.run(["node", fh.name, os.path.join(_WEB, "ext_models.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[:600])
        import json as _json
        return _json.loads(r.stdout)

    def test_models_changed_refetches_connected_mount_skips_disconnected(self):
        out = self._run_models(r"""
(async function () {
  resp = {state: "ok", host: "h", total: 1, tiers: [{id: "t", label: "T", rule: "r", role: "implementer"}],
          models: [{id: "v/m", name: "M", tier: "t", id_ok: true, context: 1, max_output: 1, in_per_m: 1, out_per_m: 1}]};
  var c1 = mkctx({modelsText: function () { return ""; }}), w1 = EM.orListing({wrappers: []}, c1);
  var c2 = mkctx({modelsText: function () { return ""; }}), w2 = EM.orListing({wrappers: []}, c2);
  await flush(); await flush();
  var before = fetches.length;
  w2.isConnected = false;                       // a repaint that detached since it was created
  document.dispatchEvent(new CustomEvent('bob:models:changed', { detail: { n: 7 } }));
  await flush();
  console.log(JSON.stringify({refetches: fetches.length - before}));
})();
""")
        self.assertEqual(out["refetches"], 1)     # connected mount refetched; the detached one did not

    def test_orlisting_stream_open_skips_retry_poll(self):
        out = self._run_models(r"""
(async function () {
  resp = {state: "ok", host: "h", total: 1, refreshing: true, tiers: [{id: "t", label: "T", rule: "r", role: "implementer"}],
          models: [{id: "v/m", name: "M", tier: "t", id_ok: true, context: 1, max_output: 1, in_per_m: 1, out_per_m: 1}]};
  document.dispatchEvent(new CustomEvent('bob:models:stream', { detail: { open: true } }));
  var w1 = EM.orListing({wrappers: []}, mkctx({modelsText: function () { return ""; }}));
  await flush(); await flush();
  var openPending = Object.keys(timers).length;
  document.dispatchEvent(new CustomEvent('bob:models:stream', { detail: { open: false } }));
  var w2 = EM.orListing({wrappers: []}, mkctx({modelsText: function () { return ""; }}));
  await flush(); await flush();
  var closedPending = Object.keys(timers).length;
  console.log(JSON.stringify({open: openPending, closed: closedPending}));
})();
""")
        self.assertEqual(out["open"], 0)          # stream open: one fetch, no setTimeout retry
        self.assertGreaterEqual(out["closed"], 1) # stream closed: the bounded 2 s retry stays
