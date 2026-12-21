"""G3 — Control Room dialogs and toasts on the shared UI host (W4 / CR4).

The CR dialog registry, builders, update seam and session-scoped teardown stay
in ext_cr_dialogs.js, but the *host* is now UI.modals: the wrap is UI's
`.ui-scrim`, the builder's own `.cr-dialog` panel is UI's `.modal` layer
element, and UI owns stacking, Escape, the focus trap and scroll lock. CR's
toast wrapper delegates to UI.toast (with a legacy path for the standalone
harnesses that load ext_cr_dialogs.js without ui.js).

Two halves:

* source assertions — the palette-parity cleanup in the files G3 owns: no
  `var(--x, #hex)` fallbacks left in ext_cr_dialogs.css or ext_cr_boot.css,
  no z-index literals, no undefined custom properties, #tryNext on semantic
  tokens;
* an executed Node harness (real ui.js + ext_cr_dialogs.js over the shared fake
  DOM) proving each dialog host opens inside UI.modals and that Escape closes
  the right layer in the right order — including the agent map's pre-close
  Escape hook (first Escape closes its slide-over pane, second the dialog).
"""
import os
import re
import sys
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TESTS_DIR)
_WEB = os.path.join(_ROOT, "aitracker", "web")
sys.path.insert(0, _ROOT)

from tests.test_cr_rail_cap_and_selection import (  # noqa: E402
    _DOM_MID,
    _HAS_NODE,
    _dom_preamble,
    _run_node,
)

def _read(name):
    with open(os.path.join(_WEB, name), encoding="utf-8") as fh:
        return fh.read()


def _hex_fallbacks(text):
    return re.findall(r"var\(--[a-z0-9-]+,\s*#[0-9a-fA-F]", text)


def _z_literals(text):
    return re.findall(r"z-index\s*:\s*[0-9]+", text)


def _undefined_vars(names, css_text):
    defined = set()
    for name in names:
        defined.update(re.findall(r"(--[A-Za-z0-9_-]+)\s*:", _read(name)))
    out = []
    for match in re.finditer(r"var\(\s*(--[A-Za-z0-9_-]+)\s*(?:,[^)]*)?", css_text):
        if match.group(1) not in defined:
            out.append(match.group(1))
    return out


class TestG3SourceContract(unittest.TestCase):
    def test_dialogs_css_has_no_hex_fallbacks(self):
        self.assertEqual(_hex_fallbacks(_read("ext_cr_dialogs.css")), [])

    def test_boot_has_no_hex_fallbacks(self):
        # W5/X2 removed the last 37 light-#msgmodal fallbacks: the bridge is
        # token-only now, so no literal colour may survive anywhere in the file.
        self.assertEqual(_hex_fallbacks(_read("ext_cr_boot.css")), [])

    def test_no_z_index_literals_in_owned_css(self):
        self.assertEqual(_z_literals(_read("ext_cr_dialogs.css")), [])
        self.assertEqual(_z_literals(_read("ext_cr_boot.css")), [])

    def test_no_undefined_custom_properties_in_owned_files(self):
        css_names = [n for n in os.listdir(_WEB) if n.endswith(".css")]
        for name in ("ext_cr_dialogs.css", "ext_cr_boot.css"):
            self.assertEqual(_undefined_vars(css_names, _read(name)), [], name)

    def test_try_next_uses_semantic_tokens(self):
        css = _read("ext_cr_boot.css")
        start = css.index("#tryNext.tn-entry {")
        block = css[start:css.index("}", start)]
        self.assertNotRegex(block, r"#[0-9a-fA-F]{3,8}")
        for token in ("--surface-agent-quiet", "--line-agent", "--text-thinking"):
            self.assertIn("var(%s)" % token, block)
        focus = css[css.index("#tryNext.tn-entry:focus-visible"):]
        self.assertIn("var(--line-focus)", focus)

    def test_dialog_host_and_toast_delegate_to_shared_ui(self):
        src = _read("ext_cr_dialogs.js")
        self.assertIn("window.UI.modals", src)
        self.assertIn("adopt: wrap", src)
        self.assertIn("window.UI.toast", src)


_TAIL = r'''
var __keys = [];
document.addEventListener = function (type, fn) { if (type === 'keydown') __keys.push(fn); };
window.ExtVT = {
  mountInto: function () {
    return { onStatus: function(){}, onNotice: function(){}, onForked: function(){},
             focus: function(){}, destroy: function(){} };
  },
  ttyQuery: function () { return ''; },
  ttyBody: function () { return {}; }
};
var root = makeReal('div'); root.isConnected = true; docBody.appendChild(root);
window.CR.dialogs.mount(root, { icon: function () { return ''; }, on: function(){}, emit: function(){} });

function esc() {
  __keys.forEach(function (fn) { fn({ key: 'Escape', keyCode: 27, preventDefault: function(){} }); });
}
function openHost(name, payload) {
  window.CR.dialogs.open(name, payload || {});
  var front = window.UI.modals.front();
  var rec = {
    top: window.CR.dialogs.topName(),
    front: !!front,
    panel: front && front.el ? front.el.className : null,
    wraps: root.querySelectorAll('.cr-dialog-wrap').length,
    scrim: root.querySelectorAll('.ui-scrim').length,
    crDialog: root.querySelectorAll('.cr-dialog').length
  };
  esc();
  rec.afterEsc = window.CR.dialogs.topName();
  rec.wrapsAfter = root.querySelectorAll('.cr-dialog-wrap').length;
  rec.frontAfter = !!window.UI.modals.front();
  return rec;
}

var out = {};
out.config = openHost('config', { section: 'Board' });
out.help = openHost('help', {});
out.agentMap = openHost('agent-map', { sessionId: 's', session: { meta: { title: 'T' }, agents_bg: [] } });
out.login = openHost('claude-login', { tty: 'T1', title: 'Login' });
out.lineage = openHost('fork-lineage', { sid: 's' });

// Lineage: one --flow-* identity hue per lane (depth), not one hue for all.
window.CR.dialogs.open('fork-lineage', { sid: 'c', lineage: {
  nodes: [{id:'a', title:'A'}, {id:'b', title:'B'}, {id:'c', title:'C'}],
  edges: [{from:'a', to:'b', kind:'fork'}, {from:'b', to:'c', kind:'fork'}]
} });
var lineageRows = docBody.querySelectorAll('.cr-lineage-row');
out.lineageLanes = lineageRows.map(function (r) {
  var c = r.querySelectorAll('.cr-lineage-connector')[0];
  return c ? c.style.color : '';
});
window.CR.dialogs.close();

// Capability table: Help's default tab is Coverage, generated from the same
// CAPABILITIES list the registry exposes.
window.CR.dialogs.open('help', {});
out.capabilityCount = window.CR.dialogs.CAPABILITIES.length;
out.capabilityText = allTextIn(root);
window.CR.dialogs.close();
out.capabilityClosed = window.CR.dialogs.topName();

// Escape order: the shared router closes only the front CR layer per press.
window.CR.dialogs.open('help', {});
window.CR.dialogs.open('flags', { flags: [] });
out.orderTop = window.CR.dialogs.topName();
window.CR.dialogs.open('flags', { flags: [] });   // same-name update, no second copy
out.orderWraps = root.querySelectorAll('.cr-dialog-wrap').length;
esc();
out.orderAfterFirst = window.CR.dialogs.topName();
out.orderWrapsAfterFirst = root.querySelectorAll('.cr-dialog-wrap').length;
esc();
out.orderAfterSecond = window.CR.dialogs.topName();
out.orderFrontAfterSecond = !!window.UI.modals.front();

// Agent map: the first Escape closes its slide-over pane (onEscape returns
// true), the second closes the dialog.
var session = { meta: { title: 'T' }, agents_bg: [ { aid: 'a1', task: 'x', state: 'running' } ] };
window.CR.dialogs.open('agent-map', { sessionId: 's', session: session });
var nodes = root.querySelectorAll('.cr-amap-btn');
out.agentNodes = nodes.length;
if (nodes.length && nodes[0]._listeners.click) nodes[0]._listeners.click();
esc();
out.agentTopAfterFirst = window.CR.dialogs.topName();
out.agentWrapsAfterFirst = root.querySelectorAll('.cr-dialog-wrap').length;
esc();
out.agentTopAfterSecond = window.CR.dialogs.topName();
out.agentWrapsAfterSecond = root.querySelectorAll('.cr-dialog-wrap').length;

// Toast: the shared host is used, not the CR-private stack.
document.getElementById = function () { return null; };
window.CR.dialogs.toast({ text: 'shared toast' });
out.uiToasts = docBody.querySelectorAll('.ui-toast').length;
out.crToasts = docBody.querySelectorAll('.cr-toast').length;
var toastEl = docBody.querySelectorAll('.ui-toast')[0];
var toastHost = docBody.querySelectorAll('.ui-toasts')[0];
out.toastRole = toastEl ? toastEl.getAttribute('role') : null;
out.hostLive = toastHost ? toastHost.getAttribute('aria-live') : null;

console.log('===MODAL_STACK===' + JSON.stringify(out));
'''

_LEGACY_TAIL = r'''
var root = makeReal('div'); root.isConnected = true; docBody.appendChild(root);
window.CR.dialogs.mount(root, { icon: function () { return ''; }, on: function(){}, emit: function(){} });
var out = {};
window.CR.dialogs.open('help', {});
out.top = window.CR.dialogs.topName();
out.wraps = root.querySelectorAll('.cr-dialog-wrap').length;
window.CR.dialogs.toast({ text: 'standalone' });
out.toasts = root.querySelectorAll('.cr-toast-title').length;
window.CR.dialogs.close();
out.afterClose = root.querySelectorAll('.cr-dialog-wrap').length;
console.log('===LEGACY_STACK===' + JSON.stringify(out));
'''


def _run_harness(include_ui, tail):
    parts = [_dom_preamble()]
    if include_ui:
        parts.append(_read("ui.js"))
    parts.append(_read("ext_cr_dialogs.js"))
    parts.append(tail)
    parts.append(_DOM_MID)
    return _run_node("".join(parts))


def _extract_app_escape(src):
    match = re.search(
        r'document\.addEventListener\("keydown",e=>\{if\(e\.key==="Escape"\)\{[^}]*\}\}\);', src)
    if not match:
        raise AssertionError("app.js global Escape handler not found")
    return match.group(0)


def _extract_keydown_listener(src, needle):
    for match in re.finditer(
            r'document\.addEventListener\("keydown",\s*function \(ev\) \{.*?\n\s*\}\);',
            src, re.S):
        if needle in match.group(0):
            return match.group(0)
    raise AssertionError("keydown listener containing %r not found" % needle)


_TWO_LAYER_TAIL = r'''
var __keys = [];
document.addEventListener = function (type, fn) { if (type === 'keydown') __keys.push(fn); };
function esc() {
  __keys.forEach(function (fn) { fn({ key: 'Escape', keyCode: 27, preventDefault: function(){} }); });
}
function closeDiff() {}
function closeBgDrawer() {}
function closeMsg() {
  var r = document.getElementById('msgmodal');
  if (r && r._uiModalLayer) { var l = r._uiModalLayer; r._uiModalLayer = null; l.close(); }
  if (r) r.style.display = 'none';
}
var pkOverlay = null, pkLayer = null;
function closePicker() {
  if (pkLayer) { var l = pkLayer; pkLayer = null; l.close(); }
  if (pkOverlay) pkOverlay.style.display = 'none';
}
var overlay = null;
function closeVT() { if (overlay) overlay.style.display = 'none'; }

__LEGACY_LISTENERS__

var out = {};
// #2: the classic msg/diff overlay under a second UI.modals layer.
var msgRoot = makeReal('div'); msgRoot.id = 'msgmodal'; msgRoot.className = 'overlay';
docBody.appendChild(msgRoot);
var msgLower = UI.modals.open({ adopt: msgRoot });
msgRoot._uiModalLayer = msgLower;
var msgUpper = UI.modals.open({ title: 'upper' });
esc();
out.msgLowerOpen = !!msgRoot._uiModalLayer;
out.msgTopIsLower = UI.modals.front() === msgLower;
out.msgUpperClosed = UI.modals.front() !== msgUpper;

// #3a: the directory picker (adopted by UI.modals) under a second layer.
pkOverlay = makeReal('div'); pkOverlay.id = 'cwdmodal'; pkOverlay.className = 'overlay';
docBody.appendChild(pkOverlay);
pkLayer = UI.modals.open({ adopt: pkOverlay });
pkOverlay.style.display = 'flex';
var pkUpper = UI.modals.open({ title: 'upper' });
esc();
out.pkLowerOpen = !!pkLayer && pkOverlay.style.display === 'flex';
out.pkTopIsLower = UI.modals.front() === pkLayer;
out.pkUpperClosed = UI.modals.front() !== pkUpper;

// #3b: the terminal overlay (not a UI.modals layer) under a second layer.
overlay = makeReal('div'); overlay.id = 'vtmodal'; overlay.className = 'overlay';
overlay.style.display = 'flex';
docBody.appendChild(overlay);
var vtUpper = UI.modals.open({ title: 'upper' });
esc();
out.vtOpen = overlay.style.display === 'flex';
out.vtUpperClosed = UI.modals.front() !== vtUpper;

console.log('===TWO_LAYER===' + JSON.stringify(out));
'''


def _run_two_layer_harness():
    listeners = "\n".join([
        _extract_app_escape(_read("app.js")),
        _extract_keydown_listener(_read("ext_launch.js"), "closePicker"),
        _extract_keydown_listener(_read("ext_vt.js"), "closeVT"),
    ])
    tail = _TWO_LAYER_TAIL.replace("__LEGACY_LISTENERS__", listeners)
    return _run_node("".join([_dom_preamble(), _read("ui.js"),
                              _read("ext_cr_dialogs.js"), tail, _DOM_MID]))


def _marker_json(stdout, marker):
    idx = stdout.find(marker)
    if idx < 0:
        raise AssertionError("marker %r not found in node output:\n%s" % (marker, stdout))
    import json
    return json.loads(stdout[idx + len(marker):].strip())


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestCrModalStack(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rc, stdout, stderr = _run_harness(True, _TAIL)
        if rc != 0:
            raise AssertionError("modal-stack harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
        cls.out = _marker_json(stdout, "===MODAL_STACK===")

    def test_every_host_opens_in_ui_modals_and_escape_closes_it(self):
        for name in ("config", "help", "agentMap", "login", "lineage"):
            rec = self.out[name]
            self.assertTrue(rec["front"], name)
            self.assertEqual(rec["wraps"], 1, name)
            self.assertEqual(rec["scrim"], 1, name)
            self.assertEqual(rec["crDialog"], 1, name)
            self.assertIn("cr-dialog", rec["panel"] or "", name)
            self.assertIsNone(rec["afterEsc"], name)
            self.assertEqual(rec["wrapsAfter"], 0, name)
            self.assertFalse(rec["frontAfter"], name)

    def test_capability_table_renders_from_the_shared_registry(self):
        self.assertEqual(self.out["capabilityCount"], 61)
        self.assertIn("61", self.out["capabilityText"])
        self.assertIn("capabilities", self.out["capabilityText"])
        self.assertIsNone(self.out["capabilityClosed"])

    def test_escape_closes_only_the_front_layer_in_order(self):
        self.assertEqual(self.out["orderTop"], "flags")
        self.assertEqual(self.out["orderWraps"], 2)
        self.assertEqual(self.out["orderAfterFirst"], "help")
        self.assertEqual(self.out["orderWrapsAfterFirst"], 1)
        self.assertIsNone(self.out["orderAfterSecond"])
        self.assertFalse(self.out["orderFrontAfterSecond"])

    def test_agent_map_escape_hook_gets_first_refusal(self):
        self.assertEqual(self.out["agentNodes"], 1)
        self.assertEqual(self.out["agentTopAfterFirst"], "agent-map")
        self.assertEqual(self.out["agentWrapsAfterFirst"], 1)
        self.assertIsNone(self.out["agentTopAfterSecond"])
        self.assertEqual(self.out["agentWrapsAfterSecond"], 0)

    def test_lineage_connectors_use_one_flow_hue_per_lane(self):
        self.assertEqual(self.out["lineageLanes"][1], "var(--flow-1)")
        self.assertEqual(self.out["lineageLanes"][2], "var(--flow-2)")
        self.assertNotEqual(self.out["lineageLanes"][1], self.out["lineageLanes"][2])

    def test_toast_goes_to_the_shared_host(self):
        self.assertEqual(self.out["uiToasts"], 1)
        self.assertEqual(self.out["crToasts"], 0)
        self.assertEqual(self.out["toastRole"], "status")
        self.assertEqual(self.out["hostLive"], "polite")


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestOneEscapeClosesOnlyTheTopLayer(unittest.TestCase):
    """The router plus the three legacy document-level Escape listeners.

    #2 (app.js) and #3 (ext_launch.js / ext_vt.js) are the same defect class:
    a listener that closes its own overlay without asking whether a UI.modals
    layer is stacked above it. One Escape must close only the front layer.
    """

    @classmethod
    def setUpClass(cls):
        rc, stdout, stderr = _run_two_layer_harness()
        if rc != 0:
            raise AssertionError("two-layer harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
        cls.out = _marker_json(stdout, "===TWO_LAYER===")

    def test_classic_msg_layer_survives_one_escape(self):
        self.assertTrue(self.out["msgLowerOpen"])
        self.assertTrue(self.out["msgTopIsLower"])
        self.assertTrue(self.out["msgUpperClosed"])

    def test_adopted_picker_survives_one_escape(self):
        self.assertTrue(self.out["pkLowerOpen"])
        self.assertTrue(self.out["pkTopIsLower"])
        self.assertTrue(self.out["pkUpperClosed"])

    def test_terminal_overlay_survives_one_escape(self):
        self.assertTrue(self.out["vtOpen"])
        self.assertTrue(self.out["vtUpperClosed"])


@unittest.skipUnless(_HAS_NODE, "node not available")
class TestCrLegacyHostStillWorksWithoutUi(unittest.TestCase):
    """The standalone harnesses load ext_cr_dialogs.js alone (no ui.js).

    The legacy host and toast must keep working there, otherwise the existing
    extracted-function and fake-DOM suites would be testing a different file
    from the one that ships.
    """

    @classmethod
    def setUpClass(cls):
        rc, stdout, stderr = _run_harness(False, _LEGACY_TAIL)
        if rc != 0:
            raise AssertionError("legacy-stack harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
        cls.out = _marker_json(stdout, "===LEGACY_STACK===")

    def test_legacy_host_opens_and_closes(self):
        self.assertEqual(self.out["top"], "help")
        self.assertEqual(self.out["wraps"], 1)
        self.assertEqual(self.out["afterClose"], 0)

    def test_legacy_toast_still_renders_cr_markup(self):
        self.assertEqual(self.out["toasts"], 1)


if __name__ == "__main__":
    unittest.main()