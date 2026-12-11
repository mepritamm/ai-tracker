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

_STUB = r"""
function mk(tag) {
  var e = {tag: tag, children: [], listeners: {}, value: "", open: false, textContent: "", className: "", disabled: false};
  e.appendChild = function (c) { e.children.push(c); if (tag === "select" && c.tag === "option" && e.children.length === 1) e.value = c.value; return c; };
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
        out = self.run_stub({"wrappers": [{"path": "/b/w1", "name": "w1", "pickable": ["implementer"], "servable": ["m-1"]}],
                             "roles": [{"id": "implementer", "label": "Implementer"}],
                             "defaults": {"wrapper": "/b/w1", "roles": {"implementer": "m-1"}}})
        self.assertIsNone(out["closed"])
        self.assertIsNone(out["collapsed"])
        self.assertEqual(out["untouched"], {"wrapper": "/b/w1", "roles": {"implementer": "m-1"}})

    def test_open_picker_on_plain_option_sends_explicit_opt_out(self):
        out = self.run_stub({"wrappers": [{"path": "/b/w1", "name": "w1", "pickable": [], "servable": []}], "roles": [],
                             "defaults": {"wrapper": "", "roles": {}}})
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
        from aitracker import models
        lab = models.plain_entry().get("label")
        self.assertTrue(lab and lab != "plain claude (no wrapper)" and lab != models.PLAIN)
        src = open(os.path.join(_WEB, "ext_models.js"), encoding="utf-8").read()
        self.assertIn("w.label || w.name", src)

    def test_install_and_sync_copy_come_from_the_server_notice(self):
        src = open(os.path.join(_WEB, "ext_models.js"), encoding="utf-8").read()
        self.assertNotIn('install_litellm", confirm_litellm: true', src)
        self.assertIn("restarts on the next launch", src)
        self.assertNotIn("sessions already running are not restarted", src)


if __name__ == "__main__":
    unittest.main()


_DOM = r"""
function mk(tag) {
  var kids = [], txt = "", L = {}, e = {tag: tag, children: kids, className: "", value: "", disabled: false, open: false, isConnected: true, listeners: {}};
  e.classList = {add: function (c) { L[c] = 1; }, remove: function (c) { delete L[c]; }, contains: function (c) { return !!L[c]; }};
  e.appendChild = function (c) { kids.push(c); return c; };
  e.addEventListener = function (t, f) { (e.listeners[t] = e.listeners[t] || []).push(f); };
  e.fire = function (t) { (e.listeners[t] || []).forEach(function (f) { f({}); }); };
  Object.defineProperty(e, "textContent", {get: function () { return txt; }, set: function (v) { txt = v; if (v === "") kids.length = 0; }});
  return e;
}
global.window = {}; global.document = {createElement: mk};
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
  setModels: function (t, cb) { c.calls.push(["models", t]); c.cb = cb; }, setRoles: function (t, cb) { c.calls.push(["roles", t]); c.cb = cb; }};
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
var d = {wrappers: [{servable: ["a/b"]}], roles: [{id: "implementer", label: "I"}], defaults: {roles: {implementer: "x/unserved"}}};
var h = function (tag, attrs, kids) { var e = mk(tag); attrs = attrs || {}; if (attrs.value != null) e.value = attrs.value; if (attrs.text != null) e.textContent = attrs.text;
  (kids || []).forEach(function (c) { e.appendChild(c); }); return e; };
var src = require("fs").readFileSync(process.argv[3], "utf8");
var a = src.indexOf("var opts = function"), b = src.indexOf("};", a) + 2;
var c = src.indexOf("function (value, onCommit) {", src.indexOf("serverRow('Role defaults'")), e = src.indexOf("return wrap;", c);
var ctl = new Function("h", "d", "var opts; " + src.slice(a, b) + " return (" + src.slice(c, e) + " return wrap; });")(h, d);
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
  var rb = btn(w, "Refresh")[0], st = all(w, function (n) { return n.className === "mixnote" && n.textContent.indexOf("press Refresh") >= 0; });
  console.log(JSON.stringify({fetches: fetches.length, disabled: rb.disabled, still: st.length}));
})();
""")
        self.assertEqual(out["fetches"], 31)
        self.assertFalse(out["disabled"])
        self.assertGreaterEqual(out["still"], 1)


class TestConfigModelsSection(unittest.TestCase):
    """The ONE Config -> Models section: grouped sub-headings in order, and no MIX_* row anywhere else."""

    @classmethod
    def setUpClass(cls):
        cls.dlg = open(os.path.join(_WEB, "ext_cr_dialogs.js"), encoding="utf-8").read()
        cls.mdl = open(os.path.join(_WEB, "ext_models.js"), encoding="utf-8").read()
        cls.page = page.build_page()
        a = cls.dlg.index("function modelsSection()")
        cls.sec = cls.dlg[a:cls.dlg.index("function renderSection()", a)]

    def test_subsections_present_in_order(self):
        heads = [self.sec.index("sec('%s'" % h) for h in ("Wrappers", "Defaults", "Models", "LiteLLM", "OpenRouter model listing")]
        self.assertEqual(heads, sorted(heads))

    def test_panels_and_actions_hooks_in_baked_page(self):
        for needle in ("mixwrappers", "mixcatalog", "mixlitellm", "Rescan", "/api/models?refresh=1", "Create wrapper",
                       "Sync models", "Create managed copy", "Recreate", "Install LiteLLM", "plain claude (no wrapper)",
                       "mixorlist", "/api/models/openrouter", "Add to catalog", "Set role"):
            self.assertIn(needle, self.page, needle)

    def test_listing_is_live_and_renders_server_tiers(self):
        i = self.sec.index("sec('OpenRouter model listing')")
        tail = self.sec[i:]
        self.assertIn("EM.orListing(d,", tail)
        self.assertNotIn("disabled: 'disabled'", tail)
        self.assertNotIn("mixsoon", self.page)
        self.assertIn("/api/models/openrouter", self.mdl)
        self.assertIn("Add to catalog", self.mdl)
        self.assertIn("Set role", self.mdl)
        self.assertIn("textContent", self.mdl)
        self.assertNotIn("openrouter.ai", self.mdl + tail)          # host is the server's (j.host)
        for lit in ("Opus-like", "Sonnet-like", "Haiku"):             # labels come from tiers[], never JS
            self.assertNotIn(lit, self.mdl)
        self.assertNotRegex(self.mdl, r"per_m\s*[<>]=?\s*\d")         # no tier thresholds re-derived
        self.assertIn("/api/config", self.dlg)                        # saves ride postConfigValue
        self.assertIn("saveMix('MIX_MODELS'", tail)
        self.assertIn("saveMix('MIX_ROLES'", tail)

    def test_fix_round_structural_guards(self):
        # F1/F2/F3/F6 are behaviour-tested under node (TestOrListingBehaviour); these cover what a stub DOM cannot.
        css = open(os.path.join(_WEB, "ext_models.css"), encoding="utf-8").read()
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
