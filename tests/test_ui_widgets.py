"""S5 — the shared widgets restyled onto UI primitives and semantic tokens.

F owns the shared widget layer: shared.js/shared.css, ext_compose.*,
ext_health.js, ext_zz_recovery.css and ext_models.*. The checks are the
plan's S5 contract plus the palette-parity amendment:

* no classic alias name and no colour literal survives in an F-owned file;
* the rendered context series, usage mix and note item carry ui- classes and
  no inline colour;
* noteItem is defined once, and the pie/quadrant/mermaid colours come from
  the token layer through UI.palette.series / computed semantic tokens.
"""
import re
import unittest

from tests import _websrc
from tests.test_ui_primitives import _SHIM, _HAS_NODE, _run_node, _run_ui

OWNED_CSS = ("shared.css", "ext_compose.css", "ext_zz_recovery.css", "ext_models.css")
OWNED_JS = ("shared.js", "ext_compose.js", "ext_health.js", "ext_models.js")

# Classic alias names that S5 removes from the shared widgets. The trailing
# guard keeps semantic names such as --text-primary from matching.
CLASSIC_ALIASES = (
    "app", "side", "card", "raised", "line", "line2", "line3", "text", "head",
    "muted", "dim", "green", "green2", "amber", "gold", "blue", "red", "violet",
    "ring1", "ring2", "glow", "selbg", "sel-line", "amber-bg", "amber-deep",
    "amber-line", "green-bg", "green-deep", "green-line", "blue-deep",
    "blue-line", "chipbg", "red-line", "red-bg", "hl", "pin-blue", "pin-blue-bg",
    "st-awaiting", "st-working", "st-landed", "st-flagged", "st-failed",
    "st-awaiting-text", "st-flagged-text", "st-failed-text", "um0", "um1", "um2", "um3",
)
_ALIAS_RE = re.compile(r"--(?:" + "|".join(re.escape(a) for a in CLASSIC_ALIASES) + r")(?![A-Za-z0-9_-])")
_COLOUR_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|rgba)\(\s*[\d.]+")
_FALLBACK_RE = re.compile(r"var\(--[a-z0-9-]+,\s*#[0-9a-fA-F]")
_ZINDEX_RE = re.compile(r"z-index\s*:\s*[0-9]+")


def _strip_comments(text):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"(?m)^\s*//.*$", "", text)
    return text


class SharedWidgetSourceTests(unittest.TestCase):
    def test_no_classic_alias_names(self):
        for name in OWNED_CSS + OWNED_JS:
            src = _strip_comments(_websrc.read(name))
            hits = _ALIAS_RE.findall(src)
            self.assertEqual(hits, [], "%s still reads classic aliases: %r" % (name, hits[:6]))

    def test_no_colour_literals_or_fallbacks(self):
        for name in OWNED_CSS:
            src = _strip_comments(_websrc.read(name))
            self.assertEqual(_COLOUR_RE.findall(src), [], name)
            self.assertEqual(_FALLBACK_RE.findall(src), [], name)
            self.assertEqual(_ZINDEX_RE.findall(src), [], name)
        for name in OWNED_JS:
            src = _strip_comments(_websrc.read(name))
            self.assertEqual(_COLOUR_RE.findall(src), [], name)

    def test_series_palette_replaces_the_private_um_palette(self):
        css = _websrc.read("shared.css")
        self.assertNotIn("--um0", css)
        for i in range(4):
            self.assertIn("var(--series-%d)" % (i + 1), css)
        js = _websrc.read("shared.js")
        self.assertNotIn("MPIE_C", js)
        self.assertIn("UI.palette.series", js)

    def test_mermaid_colours_come_from_tokens(self):
        js = _websrc.read("shared.js")
        self.assertIn('_uiToken("--surface-inverse")', js)
        self.assertIn('_uiToken("--line-strong")', js)
        self.assertIn('_uiToken("--text-inverse")', js)
        self.assertNotIn("#5b6474", js)
        self.assertNotIn("#5b8def", js)

    def test_ui_theme_meta_reads_the_computed_page_token(self):
        ui = _websrc.read("ui.js")
        self.assertIn('getPropertyValue("--surface-page")', ui)
        self.assertNotIn('"#f4efe3"', ui)
        self.assertNotIn('"#0c0f15"', ui)

    def test_note_item_defined_once(self):
        js = _websrc.read("shared.js")
        self.assertEqual(len(re.findall(r"function noteItem\(", js)), 1)
        # W5/X2 moved the shared toggle and series palette into ui.js proper;
        # shared.js only consumes them.
        self.assertNotIn("function uiToggle(", js)
        self.assertNotIn("_paletteSeries", js)
        ui = _websrc.read("ui.js")
        self.assertIn("function uiToggle(", ui)
        self.assertIn("toggle: uiToggle", ui)
        self.assertIn("function _paletteSeries(", ui)
        self.assertIn("series: _paletteSeries", ui)


@unittest.skipUnless(_HAS_NODE, "node not installed")
class SharedWidgetRenderTests(unittest.TestCase):
    def _render(self, body):
        source = (_SHIM + "\n" + _websrc.read("ui.js") + "\n" +
                  _websrc.read("shared.js") + "\n" + body)
        rc, out, err = _run_node(source)
        self.assertEqual(rc, 0, out + err)
        return out

    def test_context_series_uses_ui_spark_and_no_inline_colour(self):
        out = self._render(r"""
var html = contextSeriesHtml([[1700000000,5],[1700000060,20]]);
if (html.indexOf("ui-spark") < 0 || html.indexOf("ui-spark__line") < 0) throw new Error("no ui-spark");
if (html.indexOf("<polyline") < 0 || html.indexOf("<table>") < 0 || html.indexOf("ctx-point") < 0) throw new Error("legacy contract lost");
if (/#[0-9a-fA-F]{3,8}\b/.test(html) || /style="[^"]*color/i.test(html)) throw new Error("inline colour");
console.log("ok");
""")
        self.assertIn("ok", out)

    def test_usage_mix_uses_ui_primitives_and_no_inline_colour(self):
        out = self._render(r"""
var m = {cache_hit_pct:50, input_total:50, out_total:4,
  input_segments:[{label:"Cache read",value:25,pct:50}],
  output_segments:[{label:"Thinking output",value:null,pct:null}], note:"n"};
var html = usageMixHtml(m);
if (html.indexOf("ui-card") < 0 || html.indexOf("ui-meter") < 0) throw new Error("no ui primitive");
if (html.indexOf("<svg") < 0 || html.indexOf("Not reported") < 0) throw new Error("legacy contract lost");
if (/#[0-9a-fA-F]{3,8}\b/.test(html) || /style="[^"]*color/i.test(html)) throw new Error("inline colour");
console.log("ok");
""")
        self.assertIn("ok", out)

    def test_note_item_renders_primitives_and_no_inline_colour(self):
        out = self._render(r"""
function ser(el){
  var kids = (el.children || []).map(ser).join("");
  return "<" + el.tagName + " class='" + (el.className || "") + "' " +
    Object.keys(el._attrs || {}).map(function(k){ return k + "='" + el._attrs[k] + "'"; }).join(" ") +
    ">" + (el._html || "") + kids + "</" + el.tagName + ">";
}
var n = noteItem({id:"n1", text:"hello **world**", scope:"session", pushed:true},
                 {onSend:function(){}, onDelete:function(){}, onPause:function(){}, onSendNow:function(){}});
var html = ser(n);
if (html.indexOf("ui-chip") < 0 || html.indexOf("ui-btn") < 0 || html.indexOf("note-toggle") < 0) {
  throw new Error("note item is not built from primitives: " + html);
}
if (/#[0-9a-fA-F]{3,8}\b/.test(html) || /style="[^"]*color/i.test(html)) throw new Error("inline colour");
console.log("ok");
""")
        self.assertIn("ok", out)

    def test_series_palette_reads_tokens(self):
        out = self._render(r"""
var colours = UI.palette.series();
if (colours.length !== 9) throw new Error("series length " + colours.length);
if (colours[0] !== "var(--series-1)" || colours[8] !== "var(--series-other)") {
  throw new Error("series not token-backed: " + colours.join(","));
}
console.log("ok");
""")
        self.assertIn("ok", out)


@unittest.skipUnless(_HAS_NODE, "node not installed")
class SharedToastBehaviorTests(unittest.TestCase):
    def test_toast_is_announced_and_pauses_auto_dismiss_on_hover_and_focus(self):
        out = _run_ui(r"""
var timers = [], seq = 0;
window.setTimeout = function(fn){ timers.push({id: ++seq, fn: fn}); return seq; };
window.clearTimeout = function(id){
  timers = timers.filter(function(t){ return t.id !== id; });
};
function flush(){ var q = timers; timers = []; q.forEach(function(t){ t.fn(); }); }
UI.toast('hello', {ms: 1000});
var host = document.querySelector('.ui-toasts');
var el = host.querySelector('.ui-toast');
var role = el.getAttribute('role');
var live = host.getAttribute('aria-live');
el.dispatchEvent({type:'mouseenter'});
flush();
var afterHover = host.querySelectorAll('.ui-toast').length;
el.dispatchEvent({type:'mouseleave'});
flush();
var afterLeave = host.querySelectorAll('.ui-toast').length;
UI.toast('focus', {ms: 1000});
var el2 = host.querySelectorAll('.ui-toast')[0];
el2.dispatchEvent({type:'focusin'});
flush();
var afterFocus = host.querySelectorAll('.ui-toast').length;
el2.dispatchEvent({type:'focusout'});
flush();
var afterBlur = host.querySelectorAll('.ui-toast').length;
__RESULT = {role:role, live:live, afterHover:afterHover, afterLeave:afterLeave,
            afterFocus:afterFocus, afterBlur:afterBlur};
""")
        self.assertEqual(out["role"], "status")
        self.assertEqual(out["live"], "polite")
        self.assertEqual(out["afterHover"], 1)
        self.assertEqual(out["afterLeave"], 0)
        self.assertEqual(out["afterFocus"], 1)
        self.assertEqual(out["afterBlur"], 0)


if __name__ == "__main__":
    unittest.main()