"""Regression tests for the Control Room diff pop-out's two classic-parity gaps.

Bug 1 -- the Control Room `diff: <path>` pop-out had the `.cr-context-bar`
markup but no caller ever fed it the file or wired its hooks, so the up/down
arrow context bars and Expand all were dead. The fix fetches /api/file in the
cr:drill-request handler (ext_cr_boot.js), anchors the newest edit's
after-text in the real file with app.js's own _afterLines/_anchorIdx (the
same functions classic openDiff uses), and windows it with the shared
_ctxWindow helper -- so both dialogs now expand identically.

Bug 2 -- the pop-out's "New tab" always wrote the raw diff text in monospace,
ignoring the Diff | Rendered toggle. It now copies the on-screen body through
app.js's popOutEl(), which carries the page styles and, for Control Room,
re-creates the `.tracker-next`/`.cr` scope wrapper so the rendered markdown is
styled in the new tab. Rendered mode also renders the whole current file
(falling back to the edit's after-text, then the snippet), matching classic.

Idiom: brace-match the real functions out of the assembled page bundle and
run them under Node (the ext_cr_dialogs_markdownfork_and_scrim.py technique),
plus static assertions on the shipped source. Each test was proved RED by
reverting the one hunk it covers before the fix was restored.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TESTS_DIR)
_HAS_NODE = shutil.which("node") is not None
_WEB = os.path.join(_ROOT, "bob", "web")

sys.path.insert(0, _ROOT)


def _read_page():
    from bob import page
    return page.build_page()


def _read_web_file(name):
    with open(os.path.join(_WEB, name), encoding="utf-8") as f:
        return f.read()


def _extract_script_content(html):
    matches = list(re.finditer(r'<script[^>]*>(.*?)</script>', html, re.DOTALL))
    if not matches:
        raise AssertionError("No <script> tag found in assembled page")
    return matches[-1].group(1)


def _extract_function(source, name):
    """Brace-matches the exact `function NAME(...) { ... }` text out of the
    real bundle. Raises loudly (never returns a guess) if the shape moved."""
    m = re.search(r'function\s+' + re.escape(name) + r'\s*\([^)]*\)\s*\{', source)
    if not m:
        raise AssertionError("function %s() not found in the real bundle" % name)
    brace_start = source.index('{', m.start())
    depth = 0
    for i in range(brace_start, len(source)):
        c = source[i]
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return source[m.start():i + 1]
    raise AssertionError("unterminated function %s() (brace mismatch)" % name)


def _extract_const(source, name):
    """The app.js esc() is `const esc=...` on ONE line, not a function
    declaration; a line match avoids the semicolons inside `&amp;`/`&lt;`."""
    m = re.search(r'const\s+' + re.escape(name) + r'\s*=[^\n]*', source)
    if not m:
        raise AssertionError("const %s not found in the real bundle" % name)
    return m.group(0)


def _run_node(js_source, timeout=30):
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "harness.js")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(js_source)
        proc = subprocess.run(["node", path], capture_output=True, text=True, timeout=timeout)
    return proc.returncode, proc.stdout, proc.stderr


def _extract_json(stdout, marker):
    idx = stdout.find(marker)
    if idx < 0:
        raise ValueError("marker not found in node output:\n" + stdout)
    return json.loads(stdout[idx + len(marker):].strip())


def _node_diff_rows(payload, st):
    """Run the real _afterLines/_anchorIdx/_ctxWindow/diffPopoutRows from the
    assembled bundle against one payload + expansion state."""
    bundle = _extract_script_content(_read_page())
    parts = [_extract_function(bundle, n)
             for n in ("_afterLines", "_anchorIdx", "_ctxWindow", "_hunkHeader", "diffPopoutRows")]
    js = "\n".join(parts) + "\n" + \
        "var payload = " + json.dumps(payload) + ";\n" + \
        "var st = " + json.dumps(st) + ";\n" + \
        "console.log('RESULT ' + JSON.stringify(diffPopoutRows(payload, st)));\n"
    rc, out, err = _run_node(js)
    if rc != 0:
        raise AssertionError("node failed:\n" + err + "\n" + out)
    return _extract_json(out, "RESULT ")


def _node_render_op_diff(op, file_lines, st=None):
    """Run the real classic renderOpDiff (with its bar/diff helpers) from the
    assembled bundle against one op + file text + expansion state."""
    bundle = _extract_script_content(_read_page())
    parts = [_extract_function(bundle, "esc")]
    parts += [_extract_const(bundle, name)
              for name in ("_icoEsc", "ICO_EMOJI", "ICO_TEXT")]
    parts += [_extract_function(bundle, name) for name in (
        "_icoHTML", "ico", "_afterLines", "_anchorIdx", "_ctxWindow",
        "_hunkHeader", "diffExpBarHTML", "_expBar", "renderDiff", "renderOpDiff")]
    st = st or {"up": 0, "down": 0}
    js = "\n".join(parts) + "\n" + \
        "var _icoStyle='icons';\n" + \
        "var diffExpand=[" + json.dumps(st) + "];\n" + \
        "var op=" + json.dumps(op) + ";\n" + \
        "var fileLines=" + json.dumps(file_lines) + ";\n" + \
        "console.log('RESULT '+renderOpDiff(op,0,fileLines));\n"
    rc, out, err = _run_node(js)
    if rc != 0:
        raise AssertionError("node failed:\n" + err + "\n" + out)
    return out[out.index("RESULT ") + len("RESULT "):].strip()


class TestDiffPopoutRows(unittest.TestCase):
    """Bug 1: the up/down bars must come back, numbered by real file line."""

    def _payload(self):
        return {
            "fileText": "a\nb\nc\nX\nd\ne",
            "diff": "-old\n+X",
            "lines": [
                {"type": "del", "no": 1, "text": "old"},
                {"type": "add", "no": 2, "text": "X"},
            ],
        }

    @unittest.skipUnless(_HAS_NODE, "node not installed")
    def test_rows_anchored_show_up_and_down_bars(self):
        res = _node_diff_rows(self._payload(), {"up": 0, "down": 0})
        self.assertTrue(res["anchored"])
        self.assertEqual(res["total"], 6)
        self.assertEqual(res["rows"], [
            {"bar": "up", "n": 3, "hd": "@@ -4,1 +4,1 @@"},
            {"type": "del", "no": None, "text": "old"},
            {"type": "add", "no": 4, "text": "X"},
            {"bar": "down", "n": 2},
        ])

    @unittest.skipUnless(_HAS_NODE, "node not installed")
    def test_rows_expanded_number_by_file_line(self):
        res = _node_diff_rows(self._payload(), {"up": 20, "down": 20})
        self.assertTrue(res["anchored"])
        self.assertEqual(res["rows"], [
            {"type": None, "no": 1, "text": "a"},
            {"type": None, "no": 2, "text": "b"},
            {"type": None, "no": 3, "text": "c"},
            {"type": "del", "no": None, "text": "old"},
            {"type": "add", "no": 4, "text": "X"},
            {"type": None, "no": 5, "text": "d"},
            {"type": None, "no": 6, "text": "e"},
        ])
        self.assertFalse(any("bar" in r for r in res["rows"]))

    @unittest.skipUnless(_HAS_NODE, "node not installed")
    def test_rows_trailing_newline_no_phantom_row(self):
        # Real /api/diff ops end in "\n": parseDiffOpLines keeps the trailing
        # "" entry while _afterLines strips it, so numbering from a raw counter
        # used to render a phantom blank row and duplicate the next line's no.
        payload = {
            "fileText": "a\nb\nX\nc\nd",
            "diff": "-old\n+X\n",
            "lines": [
                {"type": "del", "no": 1, "text": "old"},
                {"type": "add", "no": 2, "text": "X"},
                {"type": None, "no": 3, "text": ""},
            ],
        }
        res = _node_diff_rows(payload, {"up": 20, "down": 20})
        self.assertTrue(res["anchored"])
        self.assertEqual(res["rows"], [
            {"type": None, "no": 1, "text": "a"},
            {"type": None, "no": 2, "text": "b"},
            {"type": "del", "no": None, "text": "old"},
            {"type": "add", "no": 3, "text": "X"},
            {"type": None, "no": 4, "text": "c"},
            {"type": None, "no": 5, "text": "d"},
        ])
        self.assertFalse(any(r.get("text") == "" for r in res["rows"]))
        nos = [r["no"] for r in res["rows"] if r.get("no") is not None]
        self.assertEqual(len(nos), len(set(nos)))
        # Also holds at rest: the phantom row must not sit above the "below" bar.
        rest = _node_diff_rows(payload, {"up": 0, "down": 0})
        self.assertEqual(rest["rows"], [
            {"bar": "up", "n": 2, "hd": "@@ -3,1 +3,1 @@"},
            {"type": "del", "no": None, "text": "old"},
            {"type": "add", "no": 3, "text": "X"},
            {"bar": "down", "n": 2},
        ])

    @unittest.skipUnless(_HAS_NODE, "node not installed")
    def test_rows_unanchored_fall_back_to_snippet(self):
        # Ambiguous after-text (X appears twice) -> no reliable anchor.
        payload = self._payload()
        payload["fileText"] = "a\nX\nb\nX\n"
        res = _node_diff_rows(payload, {"up": 0, "down": 0})
        self.assertFalse(res["anchored"])
        self.assertEqual(res["rows"], payload["lines"])
        self.assertFalse(any("bar" in r for r in res["rows"]))
        # No file at all (tunnel 403 / read failure) -> same fallback.
        payload2 = self._payload()
        payload2["fileText"] = None
        res2 = _node_diff_rows(payload2, {"up": 0, "down": 0})
        self.assertFalse(res2["anchored"])
        self.assertEqual(res2["rows"], payload2["lines"])

    @unittest.skipUnless(_HAS_NODE, "node not installed")
    def test_ctx_window_matches_classic(self):
        bundle = _extract_script_content(_read_page())
        js = _extract_function(bundle, "_ctxWindow") + "\n" + \
            "console.log('RESULT ' + JSON.stringify(_ctxWindow(5, 2, 10, {up: 3, down: 1})));\n"
        rc, out, err = _run_node(js)
        self.assertEqual(rc, 0, err)
        self.assertEqual(_extract_json(out, "RESULT "), {"upStart": 2, "end": 7, "downEnd": 8})
        # The classic renderer must go through the same helper, not a second copy.
        self.assertIn("_ctxWindow(", _extract_function(bundle, "renderOpDiff"))


class TestClassicRenderOpDiff(unittest.TestCase):
    """The classic modal must not repeat the header the up bar already shows.

    Narrowed fix: only the leading ---/+++ file-header pair and the FIRST @@
    hunk line are dropped, at the renderOpDiff call site. Later @@ lines are
    multi-hunk separators and must survive; renderDiff itself is shared and
    unchanged.
    """

    def _two_hunk_op(self):
        return {
            "diff": "--- before\n+++ after\n"
                    "@@ -1,3 +1,3 @@\n ctx1\n-old1\n+new1\n"
                    "@@ -10,3 +10,3 @@\n ctx2\n-old2\n+new2",
        }

    def _file_lines(self):
        # The after-text (ctx1/new1/ctx2/new2) is anchored at index 5, so the
        # up bar is drawn (upStart=5) and the down bar too (downEnd=9 < 12).
        return ["f0", "f1", "f2", "f3", "f4",
                "ctx1", "new1", "ctx2", "new2", "f9", "f10", "f11"]

    @unittest.skipUnless(_HAS_NODE, "node not installed")
    def test_first_hunk_header_only_in_bar_second_hunk_kept(self):
        out = _node_render_op_diff(self._two_hunk_op(), self._file_lines())
        # The up bar's recomputed header is the ONLY rendering of hunk 1.
        self.assertEqual(out.count("@@ -6,4 +6,4 @@"), 1)
        self.assertNotIn("@@ -1,3 +1,3 @@", out)
        # Hunk 2's own @@ line is a separator, not a duplicate: it stays.
        self.assertEqual(out.count("@@ -10,3 +10,3 @@"), 1)
        self.assertEqual(out.count('<span class="dl dat">'), 1)
        # The file header is noise in a modal that already names the file.
        self.assertNotIn("--- before", out)
        self.assertNotIn("+++ after", out)
        self.assertNotIn('<span class="dl dh">', out)
        # The hunk bodies themselves are untouched.
        self.assertIn("old1", out)
        self.assertIn("new1", out)
        self.assertIn("old2", out)
        self.assertIn("new2", out)

    @unittest.skipUnless(_HAS_NODE, "node not installed")
    def test_no_up_bar_leaves_body_untouched(self):
        # At the top of the file there is no up bar, so renderDiff keeps the
        # raw header lines exactly as before (no filtering without the bar).
        op = {"diff": "--- before\n+++ after\n@@ -1,1 +1,1 @@\n-old\n+new"}
        out = _node_render_op_diff(op, ["new", "tail"])
        self.assertIn("@@ -1,1 +1,1 @@", out)
        self.assertIn("--- before", out)
        self.assertIn("+++ after", out)


class TestDrillHandlerFeedsFile(unittest.TestCase):
    """Bug 1's wiring: the drill handler must fetch the file and pass the raw
    op diff through, instead of hard-coding the bars off."""

    def _handler(self):
        src = _read_web_file("ext_cr_boot.js")
        start = src.index("on('cr:drill-request'")
        end = src.index("on('cr:rename'", start)
        return src[start:end]

    def test_drill_handler_feeds_file_and_diff(self):
        handler = self._handler()
        self.assertIn("/api/file?id=", handler)
        self.assertIn("&ref=", handler)
        self.assertNotIn("/api/file?path=", handler)
        self.assertIn("fileText", handler)
        self.assertIn("ops.find(function (row) { return row.id === payload.operation; }) : ops[ops.length - 1]", handler)
        self.assertIn("diff: op ? op.diff : ''", handler)
        self.assertNotIn("expandAboveLabel: false", handler)


class TestPopOutEl(unittest.TestCase):
    """Bug 2: the new tab must carry the rendered HTML, not raw text, and must
    re-create Control Room's scope so its CSS applies outside the app."""

    def _run_popout(self, closest_expr, root_attrs=None):
        bundle = _extract_script_content(_read_page())
        parts = [_extract_function(bundle, "esc"), _extract_function(bundle, "popOutEl")]
        js = "\n".join(parts) + "\n" + r"""
var captured = [];
var ROOT_ATTRS = %s;
global.window = { open: function () { return {
  document: { write: function (s) { captured.push(s); }, close: function () {} },
  focus: function () {},
}; } };
global.document = {
  querySelectorAll: function () { return [{ outerHTML: '<style>x</style>' }]; },
  querySelector: function (sel) {
    return sel === 'svg.brandsprite'
      ? { outerHTML: '<svg class=brandsprite><symbol id=i-unfold-up></symbol></svg>' }
      : null;
  },
  documentElement: { getAttribute: function (k) {
    return Object.prototype.hasOwnProperty.call(ROOT_ATTRS, k) ? ROOT_ATTRS[k] : null; } },
};
global.alert = function () {};
var el = {
  className: 'cr-popout-body',
  innerHTML: '<h1 class="mdh">T</h1><strong>b</strong>',
  closest: function () { return %s; },
};
popOutEl('diff: x.md', el);
console.log('RESULT ' + JSON.stringify(captured));
""" % (json.dumps(root_attrs or {"data-theme": "dark"}), closest_expr)
        rc, out, err = _run_node(js)
        if rc != 0:
            raise AssertionError("node failed:\n" + err + "\n" + out)
        return _extract_json(out, "RESULT ")[0]

    @unittest.skipUnless(_HAS_NODE, "node not installed")
    def test_popout_el_copies_rendered_html_with_cr_scope(self):
        html = self._run_popout("{ className: 'tracker-next cr is-dark' }")
        self.assertIn('<h1 class="mdh">T</h1><strong>b</strong>', html)
        self.assertIn('class="tracker-next cr is-dark"', html)
        self.assertIn('<style>x</style>', html)

    @unittest.skipUnless(_HAS_NODE, "node not installed")
    def test_popout_el_classic_has_no_scope_wrapper(self):
        html = self._run_popout("null")
        self.assertIn('<h1 class="mdh">T</h1><strong>b</strong>', html)
        self.assertNotIn("tracker-next", html)
        self.assertIn('class="cr-popout-body"', html)

    @unittest.skipUnless(_HAS_NODE, "node not installed")
    def test_popout_el_carries_theme_and_palette_attributes(self):
        # The token layer keys off :root[data-theme]/[data-palette]; the legacy
        # html.light class is never updated by UI.theme.apply, so the new tab
        # must copy the attributes, not the class.
        html = self._run_popout("null", {"data-theme": "light", "data-palette": "classic"})
        self.assertIn('<html data-theme="light" data-palette="classic">', html)
        self.assertNotIn("class=light", html)
        html = self._run_popout("null", {"data-theme": "dark"})
        self.assertIn('<html data-theme="dark">', html)

    @unittest.skipUnless(_HAS_NODE, "node not installed")
    def test_popout_el_copies_the_icon_sprite_into_the_new_document(self):
        # The bar is drawn with <use href="#i-unfold-up">; without the sprite in
        # the new document that icon is blank (true of every sprite icon today).
        html = self._run_popout("null")
        self.assertIn('<svg class=brandsprite>', html)
        self.assertIn('id=i-unfold-up', html)


class TestSharedExpandBar(unittest.TestCase):
    """The GitHub-shaped row must be ONE shared helper, not two forked markups."""

    def _render_bar(self, direction, n, hd):
        bundle = _extract_script_content(_read_page())
        parts = [_extract_function(bundle, "esc")]
        parts += [_extract_const(bundle, name)
                  for name in ("_icoEsc", "ICO_EMOJI", "ICO_TEXT")]
        parts += [_extract_function(bundle, name)
                  for name in ("_icoHTML", "ico", "diffExpBarHTML")]
        args = json.dumps([direction, n, hd])
        js = "\n".join(parts) + "\n" + \
            "var _icoStyle = 'icons';\n" + \
            "var args = " + args + ";\n" + \
            "console.log('RESULT ' + diffExpBarHTML(args[0], args[1], args[2]));\n"
        rc, out, err = _run_node(js)
        if rc != 0:
            raise AssertionError("node failed:\n" + err + "\n" + out)
        return out[out.index("RESULT ") + len("RESULT "):].strip()

    @unittest.skipUnless(_HAS_NODE, "node not installed")
    def test_exp_bar_markup_github_shape(self):
        up = self._render_bar("up", 3, "@@ -4,6 +4,8 @@")
        self.assertIn('class="dexp"', up)
        self.assertIn('class=dexp-gut', up)
        self.assertIn('#i-unfold-up', up)
        self.assertIn('<span class=dexp-hd>@@ -4,6 +4,8 @@</span>', up)
        self.assertIn('title="3 more lines above — click for 20"', up)
        self.assertIn('aria-label="3 more lines above — click for 20"', up)

        down = self._render_bar("down", 2, "")
        self.assertIn('#i-unfold-down', down)
        self.assertIn('<span class=dexp-hd></span>', down)
        self.assertIn('title="2 more lines below — click for 20"', down)

    @unittest.skipUnless(_HAS_NODE, "node not installed")
    def test_exp_bar_keydown_activates_same_action_as_click(self):
        # Classic bars are inline-handler markup: run the real _expBar output's
        # onkeydown with a fake event and prove Enter/Space call the same
        # diffExpandMore(idx,dir) the onclick calls, while other keys do nothing.
        bundle = _extract_script_content(_read_page())
        parts = [_extract_function(bundle, "esc")]
        parts += [_extract_const(bundle, name)
                  for name in ("_icoEsc", "ICO_EMOJI", "ICO_TEXT")]
        parts += [_extract_function(bundle, name)
                  for name in ("_icoHTML", "ico", "diffExpBarHTML", "_expBar")]
        js = "\n".join(parts) + "\n" + r"""
var _icoStyle='icons';
var html=_expBar(2,'up',3,'@@ -4,6 +4,8 @@');
var m=html.match(/onkeydown="([^"]*)"/);
var out={click:/onclick="diffExpandMore\(2,'up'\)"/.test(html), wired:!!m};
if(m){
  var calls=[];
  function diffExpandMore(i,d){ calls.push([i,d]); }
  function fire(key){
    var prevented=false;
    var event={key:key,preventDefault:function(){prevented=true;}};
    new Function('event','diffExpandMore',m[1])(event,diffExpandMore);
    return prevented;
  }
  out.spacePrevented=fire(' ');
  out.enterPrevented=fire('Enter');
  out.otherPrevented=fire('Escape');
  out.calls=calls;
}
console.log('RESULT '+JSON.stringify(out));
"""
        rc, out, err = _run_node(js)
        self.assertEqual(rc, 0, err)
        res = _extract_json(out, "RESULT ")
        self.assertTrue(res["click"], "onclick must stay on the bar")
        self.assertTrue(res["wired"], "_expBar must emit an onkeydown handler")
        # Enter and Space each run the same action as a click; Space also
        # prevents the page-scroll default. Other keys are ignored.
        self.assertEqual(res["calls"], [[2, "up"], [2, "up"]])
        self.assertTrue(res["spacePrevented"])
        self.assertFalse(res["otherPrevented"])


class TestDiffPopoutStaticWiring(unittest.TestCase):
    """Static pins on the shipped source for the two render paths."""

    def _render_diff_popout(self):
        return _extract_function(_extract_script_content(_read_page()), "renderDiffPopout")

    def test_cr_new_tab_uses_popout_el_not_textcontent(self):
        src = self._render_diff_popout()
        self.assertIn("popOutEl(", src)
        self.assertNotIn("document.body.textContent", src)

    def test_cr_rendered_prefers_file_text(self):
        src = self._render_diff_popout()
        self.assertIn("payload.fileText", src)
        self.assertIn("reconstructAfter(", src)

    def test_both_renderers_use_shared_bar_helper(self):
        bundle = _extract_script_content(_read_page())
        cr = self._render_diff_popout()
        self.assertIn("diffExpBarHTML(", cr)
        self.assertNotIn("cr-context-bar", cr)
        self.assertNotIn("icon(r.bar", cr)
        self.assertIn("diffExpBarHTML(", _extract_function(bundle, "_expBar"))

    def test_bar_icon_is_size_constrained_in_every_scope(self):
        css = _read_web_file("shared.css")
        m = re.search(r'\.dexp-gut\s*>\s*svg[^{]*\{([^}]*)\}', css)
        self.assertIsNotNone(m, "no .dexp-gut > svg rule in shared.css")
        self.assertIn("width:calc(16px * var(--ico-scale))", m.group(1))
        self.assertIn("height:calc(16px * var(--ico-scale))", m.group(1))
        # CR's old unsized bar is gone; its theme is now only token overrides.
        self.assertNotIn("cr-context-bar", _read_web_file("ext_cr_dialogs.css"))

    def test_cr_bars_wire_keydown_to_the_click_action(self):
        # CR builds the bar from the same shared helper, then wires mouse and
        # keyboard in paintBody. Static pin: Enter/Space must reach bar.onclick
        # (the same st[r.bar] += 20 path), not a second implementation.
        paint = _extract_function(_extract_script_content(_read_page()), "paintBody")
        self.assertIn("bar.onclick = function", paint)
        self.assertIn("bar.onkeydown = function", paint)
        self.assertIn("e.key === 'Enter'", paint)
        self.assertIn("e.key === ' '", paint)
        self.assertIn("e.preventDefault()", paint)
        self.assertIn("bar.onclick()", paint)


if __name__ == "__main__":
    unittest.main()
