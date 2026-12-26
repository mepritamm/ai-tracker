"""Model marker: board tiles, rail rows and the session-detail header show the server's
`model_label` as one small `.cr-model-chip` (OpenRouter sessions included -- the server label
already reads "gpt-5 (OpenRouter)", never the raw `vendor/model` id). Server owns the label:
the board no longer re-derives it with modelShort(). Source-shape checks + the server label."""
import json
import os
import re
import unittest

from aitracker.util import model_label

_WEB = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "aitracker", "web")


def _read(name):
    with open(os.path.join(_WEB, name), encoding="utf-8") as fh:
        return fh.read()


class TestModelMarker(unittest.TestCase):
    def setUp(self):
        self.board = _read("ext_cr_board.js")
        self.detail = _read("ext_cr_detail.js")
        self.css = _read("ext_cr.css")

    def test_board_chip_reads_server_label_only(self):
        m = re.search(r"function modelChip\(s\) \{(.*?)\n    \}", self.board, re.S)
        self.assertIsNotNone(m, "modelChip helper missing")
        body = m.group(1)
        self.assertIn("s.model_label", body)
        self.assertIn("'cr-model-chip'", body)
        self.assertNotIn("modelShort", body, "server owns the label -- no JS re-derivation")

    def test_tile_and_rail_both_render_the_chip(self):
        self.assertIn("if (chip) head.appendChild(chip);", self.board)           # tile, null-safe
        self.assertNotRegex(self.board, r"appendChild\(modelChip\(",
                            "modelChip returns null for an unknown model; appendChild(null) throws")
        self.assertIn("[dirLine, modelChip(s), wrapChip(s)]", self.board)         # rail row
        self.assertNotIn("trailing += ' · ' + mdl", self.board, "model no longer text-joined")
        self.assertNotIn("var mdl = ", self.board)

    def test_detail_header_has_chip_hidden_when_unknown(self):
        self.assertIn('<span class="cr-model-chip" hidden></span>', self.detail)
        self.assertIn("chipEl.hidden = !modelBit;", self.detail)
        self.assertIn("meta.model_label", self.detail)
        line = re.search(r"var metaBits = \[(.*?)\]", self.detail).group(1)
        self.assertNotIn("modelBit", line, "model moved out of the metaline into the chip")

    def test_classic_sidebar_and_header_render_the_chip(self):
        app = _read("app.js")
        self.assertIn("if(s.model_label)bits.push(modelChipHtml(s.model_label,s.model));", app)
        self.assertIn("if(m.model_label)meta.push(modelChipHtml(m.model_label,m.model));", app)
        self.assertIn('replace(/"/g,"&quot;")', app, "tooltip attr must escape quotes")

    def test_chip_style_is_shared_and_scoped(self):
        self.assertIn(".cr-model-chip {", self.css)
        self.assertIn(".cr-model-chip[hidden] { display: none; }", self.css)
        # the detail chip's `hidden` (unknown model) relies on this !important blanket rule
        # beating the chip's own display:inline-block
        self.assertIn(".tracker-next [hidden] { display: none !important; }", self.css)

    def test_server_labels_the_chip_reads(self):
        self.assertEqual(model_label("claude-fable-5-2"), "Fable 5.2")   # modelShort missed fable
        self.assertEqual(model_label("claude-opus-5-5"), "Opus 5.5")
        self.assertEqual(model_label("openai/gpt-5:free"), "gpt-5 (OpenRouter)")
        self.assertEqual(model_label("claude-opus-4-7-500k"), "Opus 4.7 (500k)")   # Auggie id
        self.assertEqual(model_label("claude-sonnet-4-5-20250929"), "Sonnet 4.5")  # date not a ctx tag
        self.assertEqual(model_label(""), "")                           # unknown -> no chip
        self.assertEqual(model_label("<synthetic>"), "")


class TestViewPickerRemovals(unittest.TestCase):
    """P2: the "Classic dashboard" back button and its ui:backToClassic handler are
    gone (the view is picked in Config → Interface → View, server-owned UI_VIEW)."""

    def setUp(self):
        self.board = _read("ext_cr_board.js")
        self.board_css = _read("ext_cr_board.css")
        self.boot = _read("ext_cr_boot.js")
        self.dialogs = _read("ext_cr_dialogs.js")

    def test_no_cr_back_button_or_handler(self):
        self.assertNotIn("class: 'cr-back'", self.board)
        self.assertNotIn("ui:backToClassic", self.board)
        self.assertNotIn("ui:backToClassic", self.boot)
        # No `.cr-back` selector (the `.cr-backdrop` dialog class is unrelated).
        self.assertNotRegex(self.board_css, r"\.cr-back\s*\{")
        self.assertNotRegex(self.board_css, r"\.cr-back\s+\.cr-topbar-label")

    def test_interface_renders_a_ui_view_server_row(self):
        self.assertIn("serverRow('View', 'UI_VIEW'", self.dialogs)
        self.assertIn("segmented([['cr', 'Control Room'], ['classic', 'Classic']]", self.dialogs)
        self.assertIn("UI_VIEW: null", self.dialogs)

    def test_config_help_copy_matches_the_band_layout(self):
        """m3: the Config copy drifted from the layout. The progress view LEADS
        the detail view's left column (above State), not the full-width band, and
        only Conversation is exempt from cards-folding -- heartbeat and spine
        follow the pref."""
        self.assertNotIn("top of the side rail", self.dialogs)
        self.assertNotIn("and the progress panel", self.dialogs)
        self.assertNotIn("full-width band", self.dialogs)

    # --- M5: the migration is tested BEHAVIOURALLY, not by grepping source ---
    # The old source-grep test stayed green whatever the code did; the cases
    # below boot the real bundle and assert what the migration actually does.

    def test_boot_migrates_tracker_ui_to_server_key(self):
        """The old per-browser localStorage['tracker.ui'] choice migrates to the
        server UI_VIEW key once: it is applied to THIS load on success, removed on
        any HTTP answer (success or a read-only refusal), and kept only on a
        network error."""
        # Success: server default cr, stored classic; POST 200 -> applied + gone.
        out = _run_boot_case(_M5_SUCCESS, data_view="cr")
        self.assertEqual(out["posts"], 1, "exactly one migration POST")
        self.assertEqual(out["view"], "classic", "the saved choice shows on this load")
        self.assertTrue(out["keyGone"], "the key is removed on success")
        # Refusal: POST 403 -> key removed, so a second boot does not re-POST.
        out = _run_boot_case(_M5_403, data_view="cr")
        self.assertEqual(out["first"], 1, "one POST on the first boot")
        self.assertEqual(out["second"], 0, "a refused migration is not retried")
        self.assertTrue(out["keyGone"], "the key is removed on an HTTP refusal")
        # Server value already overridden by an admin -> no POST, key removed.
        out = _run_boot_case(_M5_OVERRIDDEN, data_view="cr")
        self.assertEqual(out["posts"], 0, "an overridden server value is never POSTed over")
        self.assertTrue(out["keyGone"], "the key is removed when overridden")

    # --- M4: a config write that is not a UI_VIEW change must not move the tab ---

    def test_config_change_does_not_undo_a_page_load_control_room_visit(self):
        """Opening #config/#help/Insights puts the Control Room on screen for this
        page load only. config:changed fires for EVERY config key, so
        applyServerUiView must act only when UI_VIEW itself changed -- otherwise
        saving any unrelated setting ejects the user mid-edit."""
        out = _run_boot_case(_M4, data_view="classic")
        self.assertEqual(out["afterRoute"], "cr", "the #config visit opens the Control Room")
        self.assertEqual(out["afterSameClassic"], "cr",
                         "an unchanged server UI_VIEW must not undo the #config visit")
        self.assertEqual(out["afterCr"], "cr", "a real change to cr is followed")
        self.assertEqual(out["afterClassic2"], "classic",
                         "a later real change back to classic is followed")

    # --- m1: the View row commits once, not twice ---

    def test_interface_view_row_posts_once(self):
        """One click on the View segmented control must POST /api/config once.
        The old callback called chooseView() AND onCommit(), so the key was
        posted twice (and a read-only tab switched then snapped back)."""
        out = _run_boot_case(_M1, data_view="cr")
        self.assertTrue(out["found"], "the View segmented control renders")
        self.assertEqual(out["posts"], 1, "one POST per View click")
        self.assertEqual(out["view"], "classic", "the picked view is applied")


# The Node tails below drive the real bundle. They are shared by the three
# classes of case above; each prints one marker line of JSON.
_BOOT_TICK = ('function __tick() { return new Promise(function (r) { setImmediate(r); }); }\n')
_M5_SUCCESS = ('(async function () {\n' + _BOOT_TICK +
    "var posts = 0;\n"
    "localStorage.setItem('tracker.ui', 'classic');\n"
    "window.fetch = function (url, opts) {\n"
    "  if (opts && opts.method === 'POST') { posts++; return Promise.resolve({ ok: true, json: function () { return Promise.resolve({ value: 'classic' }); } }); }\n"
    "  return Promise.resolve({ ok: true, json: function () { return Promise.resolve({ UI_VIEW: { value: 'cr', overridden: false } }); } });\n"
    "};\n"
    "window.CR.boot.migrateUiView();\n"
    "await __tick(); await __tick(); await __tick();\n"
    "console.log('===BOOT===' + JSON.stringify({ posts: posts, view: UI.view.current(), keyGone: localStorage.getItem('tracker.ui') === null }));\n"
    "})();\n")
_M5_403 = ('(async function () {\n' + _BOOT_TICK +
    "var posts = 0;\n"
    "localStorage.setItem('tracker.ui', 'classic');\n"
    "window.fetch = function (url, opts) {\n"
    "  if (opts && opts.method === 'POST') { posts++; return Promise.resolve({ ok: false, json: function () { return Promise.resolve({ error: 'read-only' }); } }); }\n"
    "  return Promise.resolve({ ok: true, json: function () { return Promise.resolve({ UI_VIEW: { value: 'cr', overridden: false } }); } });\n"
    "};\n"
    "window.CR.boot.migrateUiView();\n"
    "await __tick(); await __tick(); await __tick();\n"
    "var first = posts;\n"
    "window.CR.boot.migrateUiView();\n"
    "await __tick(); await __tick(); await __tick();\n"
    "console.log('===BOOT===' + JSON.stringify({ first: first, second: posts - first, keyGone: localStorage.getItem('tracker.ui') === null }));\n"
    "})();\n")
_M5_OVERRIDDEN = ('(async function () {\n' + _BOOT_TICK +
    "var posts = 0;\n"
    "localStorage.setItem('tracker.ui', 'classic');\n"
    "window.fetch = function (url, opts) {\n"
    "  if (opts && opts.method === 'POST') posts++;\n"
    "  return Promise.resolve({ ok: true, json: function () { return Promise.resolve({ UI_VIEW: { value: 'cr', overridden: true } }); } });\n"
    "};\n"
    "window.CR.boot.migrateUiView();\n"
    "await __tick(); await __tick(); await __tick();\n"
    "console.log('===BOOT===' + JSON.stringify({ posts: posts, keyGone: localStorage.getItem('tracker.ui') === null }));\n"
    "})();\n")
_M4 = ('(async function () {\n' + _BOOT_TICK +
    "var out = {};\n"
    "window.UI.view.set('classic');\n"
    "window.location.hash = '#config/server';\n"
    "try { window.CR.boot.routeFromHash(); } catch (e) { out.routeThrew = String(e); }\n"
    "out.afterRoute = window.UI.view.current();\n"
    "function serve(v) {\n"
    "  window.fetch = function () { return Promise.resolve({ ok: true, json: function () { return Promise.resolve({ UI_VIEW: { value: v, overridden: false } }); } }); };\n"
    "}\n"
    "serve('classic');\n"
    "window.CR.boot.applyServerUiView(); await __tick(); await __tick();\n"
    "out.afterSameClassic = window.UI.view.current();\n"
    "serve('cr');\n"
    "window.CR.boot.applyServerUiView(); await __tick(); await __tick();\n"
    "out.afterCr = window.UI.view.current();\n"
    "serve('classic');\n"
    "window.CR.boot.applyServerUiView(); await __tick(); await __tick();\n"
    "out.afterClassic2 = window.UI.view.current();\n"
    "console.log('===BOOT===' + JSON.stringify(out));\n"
    "})();\n")
_M1 = ('(async function () {\n' + _BOOT_TICK +
    "var out = {};\n"
    "var root = makeReal('div'); docBody.appendChild(root);\n"
    "window.CR.dialogs.mount(root, { icon: function () { return ''; }, on: function () { return function () {}; }, emit: function () {} });\n"
    "var posts = 0;\n"
    "window.fetch = function (url, opts) {\n"
    "  if (opts && opts.method === 'POST') { posts++; return Promise.resolve({ ok: true, json: function () { return Promise.resolve({ value: 'classic' }); } }); }\n"
    "  if (String(url).indexOf('/api/tunnel') >= 0) return Promise.resolve({ ok: true, json: function () { return Promise.resolve({}); } });\n"
    "  return Promise.resolve({ ok: true, json: function () { return Promise.resolve({ UI_VIEW: { value: 'cr', overridden: false, restart: false } }); } });\n"
    "};\n"
    "window.CR.dialogs.open('config', { section: 'Interface' });\n"
    "await __tick(); await __tick(); await __tick();\n"
    "var row = findByAttr(root, 'data-help-anchor', 'cfg:UI_VIEW');\n"
    "var btns = row ? queryAllReal(row, '.cr-seg-btn') : [];\n"
    "var target = null;\n"
    "btns.forEach(function (b) { if (String(b.textContent).trim() === 'Classic') target = b; });\n"
    "out.found = !!target;\n"
    "if (target && target._listeners && target._listeners.click) target._listeners.click();\n"
    "await __tick(); await __tick(); await __tick();\n"
    "out.posts = posts; out.view = window.UI.view.current();\n"
    "console.log('===BOOT===' + JSON.stringify(out));\n"
    "})();\n")


def _run_boot_case(tail, data_view):
    """Run the real assembled bundle under the shared fake DOM and return the
    JSON the tail printed. `data_view` seeds documentElement's data-view before
    the bundle boots (the server's baked view)."""
    from tests.test_cr_rail_cap_and_selection import _dom_preamble, _DOM_MID, _run_node
    from tests.test_help_screen_exec import _bundle_js
    script = "".join([
        _dom_preamble(),
        "document.documentElement = makeReal('html');\n"
        "document.documentElement.setAttribute('data-view', " + json.dumps(data_view) + ");\n"
        # Node ships a real (async) BroadcastChannel whose message dispatch
        # throws under this fake DOM; the dialogs only need a synchronous stub.
        "window.BroadcastChannel = function (name) { this.name = name; this.messages = []; };\n"
        "window.BroadcastChannel.prototype.postMessage = function (m) { this.messages.push(m); };\n"
        "window.BroadcastChannel.prototype.close = function () {};\n",
        _bundle_js(),
        _DOM_MID,
        tail,
    ])
    rc, stdout, stderr = _run_node(script)
    if rc != 0:
        raise AssertionError("boot harness failed (exit %d)\n%s\n%s" % (rc, stdout, stderr))
    from tests.test_cr_rail_cap_and_selection import _extract_marker_json
    return _extract_marker_json(stdout, "===BOOT===")


if __name__ == "__main__":
    unittest.main()
