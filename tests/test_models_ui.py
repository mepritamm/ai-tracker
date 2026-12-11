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
        # F1: unknown config is null, and Add is disabled (never POSTs a MIX_MODELS built from nothing)
        self.assertRegex(self.sec, r"srv\.cfg\.MIX_MODELS; return m \? \(m\.value \|\| ''\) : null")
        self.assertIn("settings not loaded", self.mdl)
        self.assertIn("=== null", self.mdl)
        # F2: one save in flight, other buttons inert while it runs
        self.assertIn("if (orBusy) return;", self.mdl)
        self.assertIn("is-busy", self.mdl)
        css = open(os.path.join(_WEB, "ext_models.css"), encoding="utf-8").read()
        self.assertRegex(css, r"\.mixorlist\.is-busy button")
        # F3: role select keeps an unserved current value; listing says to press Sync models
        self.assertIn("not served yet", self.sec)
        self.assertIn("cur[k] && !all[cur[k]]", self.sec)
        self.assertIn("not served yet", self.mdl)
        # F5: stale note carries the error
        self.assertRegex(self.mdl, r'showing the last listing" \+ \(j\.error')
        # F6: one poll timer across repaints, stops when detached, Refresh re-enabled at the cap
        self.assertIn("clearTimeout(orTimer)", self.mdl)
        self.assertIn("wrap.isConnected && ctx.isOpen()", self.mdl)
        self.assertIn("still loading", self.mdl)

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
