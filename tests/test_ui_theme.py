"""S2 — tokens, mode/palette, regions, load order and the classic hold.

The classic view must be pixel-identical after S2 (Q18): classic aliases are
literal classic values, and the semantic names carry classic values inside the
classic/host regions until S7. The CR changes only where a classic name leaked
into it and on the flat page colour (the gradient moves to --surface-page-tex).
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests import _websrc
from tests.test_ui_modules import _strip_js_comments, _Tokens, color_mix_srgb, parse_color

WEB = _websrc.WEB
_HAS_NODE = shutil.which("node") is not None


def _read(name):
    return _websrc.read(name)


def _rule_body(css, selector):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    match = re.search(re.escape(selector) + r"\s*(?:,[^{}]*)?\{", css)
    if not match:
        return ""
    i = css.find("{", match.start())
    depth = 0
    while i < len(css):
        if css[i] == "{":
            depth += 1
        elif css[i] == "}":
            depth -= 1
            if depth == 0:
                return css[match.end():i]
        i += 1
    return ""


def _decls(css):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return {m.group(1): m.group(2).strip()
            for m in re.finditer(r"(--[A-Za-z0-9_-]+)\s*:\s*([^;{}]+?)\s*(?:;|$)", css)}


def _extract_declarations(css, selector):
    """Merge every top-level <selector>{...} block (later wins)."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out = {}
    pattern = re.compile(re.escape(selector) + r"\s*(?:,[^{}]*)?\{")
    pos = 0
    while True:
        match = pattern.search(css, pos)
        if not match:
            break
        start = match.end()
        depth = 1
        i = start
        while depth > 0:
            if css[i] == "{":
                depth += 1
            elif css[i] == "}":
                depth -= 1
            i += 1
        out.update(_decls(css[start:i - 1]))
        pos = i
    return out


def _first_nonempty_line(text):
    for line in text.splitlines():
        if line.strip():
            return line
    return ""


# The classic alias names S7 deleted from tokens.css (the last readers lived
# in app.js, ext_launch.css, ext_run.css, ext_vt.js, shared.js and
# index.html). --accent is NOT here: it is a semantic token in its own right,
# not a classic alias. Aliases deleted in earlier waves (--card, --raised,
# --line2, --head, --gold, --ring1, --ring2, --glow, --selbg, --sel-line,
# --blue-line, --red-line, --hl, --pin-blue, --pin-blue-bg and the --st-*
# state aliases) are covered by tests/test_ui_modules.py.
CLASSIC_ALIAS_NAMES = (
    "--app", "--side", "--line", "--line3", "--text", "--muted", "--dim",
    "--green", "--green2", "--amber", "--blue", "--red", "--violet",
    "--amber-bg", "--amber-deep", "--amber-line", "--green-bg", "--green-deep",
    "--green-line", "--blue-deep", "--chipbg", "--red-bg",
)


def _run_node(source):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "harness.js")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(source)
        proc = subprocess.run(["node", path], capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        raise AssertionError("node exited %d\nstdout:\n%s\nstderr:\n%s" %
                             (proc.returncode, proc.stdout, proc.stderr))
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _head_script():
    html = _read("index.html")
    return re.search(r"<script>(.*?)</script>", html, re.S).group(1)


class LoadOrderTests(unittest.TestCase):
    def test_page_css_starts_with_tokens(self):
        css = _websrc.page_css()
        self.assertTrue(css.startswith(_first_nonempty_line(_read("tokens.css"))))

    def test_page_js_starts_with_ui(self):
        js = _websrc.page_js()
        self.assertTrue(js.startswith(_first_nonempty_line(_read("ui.js"))))

    def test_bundle_inlines_shared_before_app(self):
        import importlib.util
        path = os.path.join(_websrc.ROOT, "scripts", "bundle.py")
        spec = importlib.util.spec_from_file_location("bundle_under_test", path)
        bundle = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bundle)
        self.assertEqual(tuple(bundle.SHARED_CSS), ("tokens.css", "ui.css", "shared.css", "session_search.css"))
        self.assertEqual(tuple(bundle.SHARED_JS), ("ui.js", "shared.js", "session_search.js"))
        page = bundle.inlined_page()
        self.assertLess(page.index(_first_nonempty_line(_read("tokens.css"))),
                        page.index(_first_nonempty_line(_read("app.css"))))
        self.assertLess(page.index(_first_nonempty_line(_read("ui.js"))),
                        page.index(_first_nonempty_line(_read("app.js"))))


class TokenBlockTests(unittest.TestCase):
    def setUp(self):
        self.css = _read("tokens.css")
        self.light = _decls(_rule_body(self.css, ':root:not([data-theme="dark"])'))
        self.dark = _decls(_rule_body(self.css, ':root[data-theme="dark"]'))

    def test_surface_page_is_flat(self):
        self.assertNotIn("gradient", self.light["--surface-page"])
        self.assertNotIn("gradient", self.dark["--surface-page"])
        self.assertIn("linear-gradient", self.light["--surface-page-tex"])
        self.assertIn("linear-gradient", self.dark["--surface-page-tex"])
        for name in _websrc_css_names():
            self.assertNotRegex(_read(name), r"background:\s*var\(--surface-page\)\s*;", name)


    def test_widgets_read_semantic_tokens_directly(self):
        """W5: the widgets that used to render classic colours inside CR read
        the semantic tokens directly — the classic alias names are gone, so
        there is no re-point block left to resolve through."""
        self.assertIn(':root:not([data-theme="dark"])', self.css)
        self.assertIn(':root[data-theme="dark"]', self.css)
        widget_tokens = {
            "ext_compose.css": ("--surface-raised", "--text-primary", "--line-default"),
            "ext_vt.css": ("--surface-page", "--text-primary", "--surface-sunken",
                           "--line-strong"),
            "shared.css": ("--line-default", "--text-primary", "--text-muted",
                           "--surface-raised", "--surface-sunken", "--line-strong"),
            "ext_zz_recovery.css": ("--text-primary", "--surface-done", "--line-done"),
        }
        for name, tokens in widget_tokens.items():
            css = re.sub(r"/\*.*?\*/", "", _read(name), flags=re.S)
            for token in tokens:
                self.assertRegex(css, r"var\(\s*" + re.escape(token) + r"(?![A-Za-z0-9_-])",
                                 "%s no longer reads %s" % (name, token))
            for alias in CLASSIC_ALIAS_NAMES:
                self.assertNotRegex(css, r"var\(\s*" + re.escape(alias) + r"(?![A-Za-z0-9_-])",
                                    "%s still reads classic alias %s" % (name, alias))

    def test_no_classic_alias_block_in_tokens(self):
        for alias in CLASSIC_ALIAS_NAMES:
            self.assertNotRegex(self.css, r"(?m)^\s*" + re.escape(alias) + r"\s*:",
                                "tokens.css still declares classic alias %s" % alias)

    def test_no_semantic_token_on_cr_scope_selectors(self):
        prefixes = ("--surface-", "--text-", "--line-", "--state-")
        for name in _websrc_css_names():
            if not name.startswith("ext_cr"):
                continue
            css = re.sub(r"/\*.*?\*/", "", _read(name), flags=re.S)
            for match in re.finditer(r"([^{}]*)\{([^{}]*)\}", css):
                selector, body = match.group(1), match.group(2)
                if ".tracker-next" not in selector:
                    continue
                for decl in re.finditer(r"(--[A-Za-z0-9_-]+)\s*:\s*([^;]+)", body):
                    token, value = decl.group(1), decl.group(2).strip()
                    if token.startswith(prefixes) and not value.startswith("var("):
                        self.fail("%s: %s { %s: %s } shadows the html-level token" %
                                  (name, selector.strip(), token, value))

    def test_sync_classic_theme_removed(self):
        boot = _read("ext_cr_boot.js")
        self.assertNotIn("syncClassicTheme", boot)
        self.assertNotIn("_syncingClassicTheme", boot)
        app = _read("app.js")
        start = app.index("function setTheme(t){")
        end = app.index("function toggleTheme(")
        self.assertIn("UI.theme.apply(t)", app[start:end])



def _resolve(token, table, semantic, seen=None):
    seen = set() if seen is None else seen
    if token in seen:
        raise AssertionError("token cycle at " + token)
    seen.add(token)
    value = table[token]
    match = re.fullmatch(r"var\(\s*(--[A-Za-z0-9_-]+)\s*\)", value)
    if match:
        target = match.group(1)
        if target in table:
            return _resolve(target, table, semantic, seen)
        return _resolve(target, semantic, semantic, seen)
    return value


def _websrc_css_names():
    return [n for n in os.listdir(WEB) if n.endswith(".css")]


@unittest.skipUnless(_HAS_NODE, "node not installed")
class FirstPaintTests(unittest.TestCase):
    def _run(self, initial, os_dark=False, search=""):
        script = _head_script()
        harness = r"""
var attrs = {}, classes = {}, styles = {};
function makeStorage(initial) {
  var api = {
    getItem: function (k) { return Object.prototype.hasOwnProperty.call(api, k) ? api[k] : null; },
    setItem: function (k, v) { api[k] = String(v); },
    removeItem: function (k) { delete api[k]; }
  };
  for (var k in initial) api[k] = initial[k];
  return api;
}
var localStorage = makeStorage(__INITIAL__);
var document = { documentElement: {
  setAttribute: function (k, v) { attrs[k] = v; },
  classList: { toggle: function (c, on) { classes[c] = !!on; } },
  style: { setProperty: function (k, v) { styles[k] = v; } }
} };
globalThis.window = globalThis;
window.document = document;
window.localStorage = localStorage;
window.matchMedia = function () { return { matches: __OS_DARK__ }; };
var location = { search: __SEARCH__ };
__SCRIPT__
console.log(JSON.stringify({ attrs: attrs, classes: classes, styles: styles }));
"""
        harness = (harness.replace("__INITIAL__", json.dumps(initial))
                         .replace("__OS_DARK__", "true" if os_dark else "false")
                         .replace("__SEARCH__", json.dumps(search))
                         .replace("__SCRIPT__", script))
        return _run_node(harness)

    def test_first_paint_script(self):
        out = self._run({"theme": "light"}, os_dark=True)
        self.assertEqual(out["attrs"]["data-theme"], "light")
        # W5: the legacy html.light class is no longer set; data-theme is the
        # only theme marker (UI.theme.apply never updated the class, so it
        # went stale after the first toggle).
        self.assertNotIn("light", out["classes"])
        # The view is server-owned (config.UI_VIEW), baked into the page as
        # data-view; the default is "cr" (the Control Room).
        self.assertEqual(out["attrs"]["data-view"], "cr")

        out = self._run({"tracker.theme": "auto"}, os_dark=True)
        self.assertEqual(out["attrs"]["data-theme"], "dark")
        self.assertNotIn("light", out["classes"])

        out = self._run({}, os_dark=False)
        self.assertEqual(out["attrs"]["data-theme"], "light")
        out = self._run({}, os_dark=True)
        self.assertEqual(out["attrs"]["data-theme"], "dark")

        # The palette is restored pre-paint from the same key UI.palette writes;
        # the default (Control Room) palette sets no attribute.
        out = self._run({"tracker.palette": "classic"})
        self.assertEqual(out["attrs"].get("data-palette"), "classic")
        out = self._run({"tracker.palette": "tracker"})
        self.assertNotIn("data-palette", out["attrs"])
        out = self._run({})
        self.assertNotIn("data-palette", out["attrs"])

        # The view is server-owned: localStorage['tracker.ui'] and ?ui= are no
        # longer read pre-paint (the migration moved the choice to UI_VIEW).
        out = self._run({"tracker.ui": "next"})
        self.assertEqual(out["attrs"]["data-view"], "cr")
        out = self._run({"tracker.ui": "classic"}, search="?ui=next")
        self.assertEqual(out["attrs"]["data-view"], "cr")


class ClassicAliasTests(unittest.TestCase):
    """W5: the classic alias names are deleted; every reader uses the
    semantic token the alias resolved to (app.js, ext_launch.css,
    ext_run.css, ext_vt.js, shared.js, index.html)."""

    def _source(self, name):
        text = _read(name)
        if name.endswith(".css"):
            return re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        if name.endswith(".js"):
            return _strip_js_comments(text)
        return re.sub(r"<!--.*?-->", "", text, flags=re.S)

    def test_no_web_file_reads_a_deleted_classic_alias(self):
        names = sorted(n for n in os.listdir(WEB)
                       if n.endswith((".css", ".js", ".html")))
        offenders = []
        for name in names:
            src = self._source(name)
            for alias in CLASSIC_ALIAS_NAMES:
                patterns = (
                    r"var\(\s*" + re.escape(alias) + r"(?![A-Za-z0-9_-])",
                    r"setProperty\(\s*['\"]" + re.escape(alias) + r"(?![A-Za-z0-9_-])",
                    r"getPropertyValue\(\s*['\"]" + re.escape(alias) + r"(?![A-Za-z0-9_-])",
                )
                for pattern in patterns:
                    if re.search(pattern, src):
                        offenders.append("%s reads %s" % (name, alias))
                        break
        self.assertEqual(offenders, [], "; ".join(offenders))

    def test_tokens_css_declares_no_classic_alias(self):
        css = self._source("tokens.css")
        for alias in CLASSIC_ALIAS_NAMES:
            self.assertNotRegex(css, r"(?m)^\s*" + re.escape(alias) + r"\s*:",
                                "tokens.css still declares %s" % alias)


class DeadThemeSelectorTests(unittest.TestCase):
    """W5 regression: UI.theme.apply (S7) no longer toggles `.is-dark` on
    .tracker-next roots nor the `light` class on <html>. Any CSS still keyed
    on those classes is dead styling — it must use the data-theme form the
    token layer uses (:root[data-theme="dark"] / [data-force-theme])."""

    def _css(self, name):
        return re.sub(r"/\*.*?\*/", "", _read(name), flags=re.S)

    def test_no_css_selector_keys_off_legacy_theme_classes(self):
        patterns = (
            (r"\.is-dark(?![A-Za-z0-9_-])", ".is-dark"),
            (r"html\.light(?![A-Za-z0-9_-])", "html.light"),
            (r"(?<![A-Za-z0-9_-])\.light(?![A-Za-z0-9_-])", ".light"),
        )
        offenders = []
        for name in _websrc_css_names():
            css = self._css(name)
            for pattern, label in patterns:
                for match in re.finditer(pattern, css):
                    line = css.count("\n", 0, match.start()) + 1
                    offenders.append("%s:%d (%s)" % (name, line, label))
        self.assertEqual(offenders, [],
                         "dead legacy theme selectors: %s" % ", ".join(offenders))

    def test_no_web_source_toggles_or_queries_html_light_class(self):
        # UI.theme.apply never updates <html class=light>, so any reader of it
        # goes stale after the first toggle (popOut opened a light tab in dark
        # mode; the terminal theme button showed the wrong icon).
        pat = re.compile(r"""classList\.(?:contains|toggle|add|remove)\(\s*["']light["']|class=light""")
        offenders = []
        for name in sorted(n for n in os.listdir(WEB) if n.endswith((".js", ".html"))):
            text = _read(name)
            if name.endswith(".js"):
                text = _strip_js_comments(text)
            for match in pat.finditer(text):
                offenders.append("%s:%d" % (name, text.count("\n", 0, match.start()) + 1))
        self.assertEqual(offenders, [],
                         "web source still reads/sets the dead html.light class: %s" % offenders)

    def test_no_js_toggles_or_queries_is_dark(self):
        offenders = []
        for name in sorted(n for n in os.listdir(WEB) if n.endswith(".js")):
            js = _strip_js_comments(_read(name))
            if re.search(r"is-dark", js):
                offenders.append(name)
        self.assertEqual(offenders, [],
                         "JS still references the dead .is-dark class: %s" % offenders)


@unittest.skipUnless(_HAS_NODE, "node not installed")
class UiThemeApplyTests(unittest.TestCase):
    def test_ui_theme_apply(self):
        ui = _read("ui.js")
        harness = r"""
var attrs = {}, classes = {}, rootClasses = {}, events = [], meta = { content: "" };
function makeStorage(initial) {
  var api = {
    getItem: function (k) { return Object.prototype.hasOwnProperty.call(api, k) ? api[k] : null; },
    setItem: function (k, v) { api[k] = String(v); },
    removeItem: function (k) { delete api[k]; }
  };
  for (var k in initial) api[k] = initial[k];
  return api;
}
function makeRoot() {
  var set = {};
  return { classList: { toggle: function (c, on) { set[c] = !!on; }, contains: function (c) { return !!set[c]; } },
           _set: set };
}
var roots = [makeRoot(), makeRoot()];
var localStorage = makeStorage({});
var document = {
  documentElement: { setAttribute: function (k, v) { attrs[k] = v; },
                     classList: { toggle: function (c, on) { classes[c] = !!on; } } },
  querySelectorAll: function (sel) { return sel === ".tracker-next" ? roots : []; },
  getElementById: function (id) { return id === "themecolor" ? meta : null; },
  dispatchEvent: function (e) { events.push({ type: e.type, detail: e.detail }); }
};
function CustomEvent(type, opts) { this.type = type; this.detail = opts && opts.detail; }
globalThis.window = globalThis;
window.document = document;
window.localStorage = localStorage;
window.CustomEvent = CustomEvent;
window.getComputedStyle = function () {
  return { getPropertyValue: function (name) {
    if (name !== "--surface-page") return "";
    return attrs["data-theme"] === "dark" ? " #24211C " : " #DFEAEC ";
  } };
};
window.matchMedia = function () { return { matches: false, addEventListener: function () {} }; };
__UI__
UI.theme.apply("dark");
console.log(JSON.stringify({
  attrs: attrs, classes: classes, meta: meta.content,
  roots: roots.map(function (r) { return !!r._set["is-dark"]; }),
  stored: localStorage["tracker.theme"], current: UI.theme.current(),
  resolved: UI.theme.resolved(), events: events
}));
""".replace("__UI__", ui)
        out = _run_node(harness)
        self.assertEqual(out["attrs"]["data-theme"], "dark")
        # S7: UI.theme.apply no longer toggles the legacy html.light class.
        self.assertNotIn("light", out["classes"])
        # S7: UI.theme.apply no longer toggles .is-dark on .tracker-next roots.
        self.assertEqual(out["roots"], [False, False])
        self.assertEqual(out["meta"], "#24211C")
        self.assertEqual(out["stored"], "dark")
        self.assertEqual(out["current"], "dark")
        self.assertEqual(out["resolved"], "dark")
        self.assertEqual(out["events"][-1]["type"], "themechange")
        self.assertEqual(out["events"][-1]["detail"]["theme"], "dark")

    def test_ui_palette_stock_removes_attribute(self):
        ui = _read("ui.js")
        harness = r"""
var attrs = { "data-palette": "other" };
var localStorage = { getItem: function () { return null; }, setItem: function () {} };
var document = { documentElement: {
  setAttribute: function (k, v) { attrs[k] = v; },
  removeAttribute: function (k) { delete attrs[k]; }
} };
globalThis.window = globalThis;
window.document = document;
window.localStorage = localStorage;
window.matchMedia = function () { return { matches: false, addEventListener: function () {} }; };
__UI__
UI.palette.apply("tracker");
console.log(JSON.stringify({ attrs: attrs, palettes: UI.palettes }));
""".replace("__UI__", ui)
        out = _run_node(harness)
        self.assertNotIn("data-palette", out["attrs"])
        self.assertEqual(out["palettes"][0]["id"], "tracker")

    def test_ui_palettes_register_classic_globally(self):
        ui = _read("ui.js")
        harness = r"""
var attrs = {};
var localStorage = { getItem: function () { return null; }, setItem: function () {} };
var document = { documentElement: {
  setAttribute: function (k, v) { attrs[k] = v; },
  removeAttribute: function (k) { delete attrs[k]; }
} };
globalThis.window = globalThis;
window.document = document;
window.localStorage = localStorage;
window.matchMedia = function () { return { matches: false, addEventListener: function () {} }; };
__UI__
UI.palette.apply("classic");
var classic = attrs["data-palette"];
UI.palette.apply("tracker");
console.log(JSON.stringify({ classic: classic, attrs: attrs, palettes: UI.palettes }));
""".replace("__UI__", ui)
        out = _run_node(harness)
        self.assertEqual(out["classic"], "classic")
        self.assertNotIn("data-palette", out["attrs"])
        self.assertEqual([p["id"] for p in out["palettes"]], ["tracker", "classic"])
        self.assertEqual(out["palettes"][1]["modes"], ["light", "dark"])

    def test_config_palette_picker_lists_the_shared_registry(self):
        # Config -> Interface offers exactly UI.palettes and applies the pick
        # through UI.palette, so the picker and the token blocks never drift.
        js = _strip_js_comments(_read("ext_cr_dialogs.js"))
        self.assertRegex(js, r"window\.UI\.palettes")
        self.assertRegex(js, r"cfgRow\(\s*'Palette'")
        self.assertRegex(js, r"paletteApi\.apply\(\s*v\s*\)")
        css = _read("tokens.css")
        for pid in ("classic",):
            self.assertIn(':root[data-palette="%s"]:not([data-theme="dark"])' % pid, css)
            self.assertIn(':root[data-palette="%s"][data-theme="dark"]' % pid, css)



# ---------------------------------------------------------------------------
# Palette parity (PP0). One waiver dict, ratchet-down only: T's own files are
# zero; the other W4 slices' remaining offenders are measured here so the test
# is meaningful while they land, and the W4 barrier lowers every entry to 0.
# Ratchet-down only. All W4 slices landed their colour replacements, so every
# entry is 0: any new private palette, undefined colour fallback or JS/HTML
# colour literal fails. (The one allowed literal is index.html's theme-color
# default, asserted equal to dark --surface-page below.)
PALETTE_WAIVERS = {}

_COLOUR_LITERAL_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|rgba)\(\s*[\d.]+")
_ANY_COLOUR_RE = re.compile(r"#[0-9a-fA-F]{3,8}\b|\b(?:rgb|rgba)\(\s*[\d.]|color-mix\(|gradient")
_COLOUR_PROPS = {
    "color", "background", "background-color", "background-image", "border",
    "border-color", "border-top", "border-right", "border-bottom", "border-left",
    "border-top-color", "border-right-color", "border-bottom-color",
    "border-left-color", "outline", "outline-color", "box-shadow", "text-shadow",
    "fill", "stroke", "stop-color", "flood-color", "lighting-color",
    "text-decoration-color", "caret-color", "column-rule", "column-rule-color",
    "scrollbar-color",
}
_NON_COLOUR_PREFIXES = (
    "--font", "--fs-", "--fw-", "--lh-", "--ls-", "--space-", "--gap-",
    "--radius-", "--motion-", "--z-", "--ease-",
)


def _split_top(text, sep=","):
    """Split on sep at bracket/paren depth 0 (selector lists, :is() args)."""
    out, buf, depth = [], "", 0
    for ch in text:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch == sep and depth == 0:
            out.append(buf)
            buf = ""
        else:
            buf += ch
    out.append(buf)
    return out


def _split_ws(text):
    """Split a selector into compound parts on top-level whitespace."""
    out, buf, depth = [], "", 0
    for ch in text:
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
        if ch.isspace() and depth == 0:
            if buf:
                out.append(buf)
                buf = ""
        else:
            buf += ch
    if buf:
        out.append(buf)
    return out


def _css_rules(css):
    """Yield (selector-list, body) for every top-level rule, comments stripped."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for match in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
        selectors = [s.strip() for s in _split_top(match.group(1)) if s.strip()]
        if selectors:
            yield selectors, match.group(2)


def _all_decls(body):
    return [(m.group(1), m.group(2).strip()) for m in
            re.finditer(r"([A-Za-z-]+)\s*:\s*([^;{}]+?)\s*(?:;|$)", body)]


def _match_compound(part, node, is_html):
    """Match one compound selector against a {attrs, classes, id} node."""
    i, n = 0, len(part)
    if part.startswith(":root"):
        if not is_html:
            return False
        i = 5
    elif part.startswith("html"):
        if not is_html:
            return False
        i = 4
    while i < n:
        ch = part[i]
        if ch == ".":
            m = re.match(r"\.([A-Za-z0-9_-]+)", part[i:])
            if not m or m.group(1) not in node["classes"]:
                return False
            i += m.end()
        elif ch == "#":
            m = re.match(r"#([A-Za-z0-9_-]+)", part[i:])
            if not m or node.get("id") != m.group(1):
                return False
            i += m.end()
        elif ch == "[":
            m = re.match(r"\[([A-Za-z0-9_-]+)(?:\s*=\s*[\"']?([^\"'\]]+)[\"']?)?\]", part[i:])
            if not m:
                return False
            attr, value = m.group(1), m.group(2)
            if attr not in node["attrs"]:
                return False
            if value is not None and node["attrs"][attr] != value:
                return False
            i += m.end()
        elif part.startswith(":not(", i):
            j = part.index(")", i)
            if _match_compound(part[i + 5:j], node, is_html):
                return False
            i = j + 1
        elif part.startswith(":is(", i) or part.startswith(":where(", i):
            open_len = 4 if part.startswith(":is(", i) else 7
            depth, j = 1, i + open_len
            while depth:
                if part[j] == "(":
                    depth += 1
                elif part[j] == ")":
                    depth -= 1
                j += 1
            inner = part[i + open_len:j - 1]
            if not any(_match_compound(x.strip(), node, is_html) for x in _split_top(inner)):
                return False
            i = j
        else:
            return False
    return True


def _context_decls(rules, html, el):
    """Effective custom-property map for an element in a context.

    html rules apply to the root; element rules then override inherited values
    (a child's own declarations beat inherited ones regardless of specificity).
    """
    html_hits, el_hits = [], []
    for order, (selectors, body) in enumerate(rules):
        decls = _decls(body)
        if not decls:
            continue
        on_html = on_el = False
        for selector in selectors:
            parts = _split_ws(selector)
            if len(parts) == 1:
                if _match_compound(parts[0], html, True):
                    on_html = True
                elif _match_compound(parts[0], el, False):
                    on_el = True
            elif len(parts) == 2:
                if (_match_compound(parts[0], html, True)
                        and _match_compound(parts[1], el, False)):
                    on_el = True
        if on_html:
            html_hits.append((order, decls))
        if on_el:
            el_hits.append((order, decls))
    out = {}
    for _, decls in sorted(html_hits, key=lambda item: item[0]):
        out.update(decls)
    for _, decls in sorted(el_hits, key=lambda item: item[0]):
        out.update(decls)
    return out


def _semantic_colour_names(decls):
    return {name for name in decls if not name.startswith(_NON_COLOUR_PREFIXES)}


def _has_colour_literal(value):
    return bool(_ANY_COLOUR_RE.search(value))


def _declares_colour(prop, value):
    if prop.startswith("--"):
        return _has_colour_literal(value) or "var(" in value
    if prop in _COLOUR_PROPS:
        return not re.fullmatch(r"(?:none|transparent|inherit|initial|unset|currentColor)",
                                value.strip(), re.I)
    return False


class PaletteParityTest(unittest.TestCase):
    """PP0: classic and Control Room resolve one palette, per mode."""

    @classmethod
    def setUpClass(cls):
        cls.css = _read("tokens.css")
        cls.rules = list(_css_rules(cls.css))
        cls.light = _decls(_rule_body(cls.css, ':root:not([data-theme="dark"])'))
        cls.dark = _decls(_rule_body(cls.css, ':root[data-theme="dark"]'))
        cls.alias_names = set(CLASSIC_ALIAS_NAMES)

    def _context(self, view, mode, region=None, force=None, term=None, classes=(),
                 el_id=None, palette=None):
        html = {"attrs": {"data-view": view, "data-theme": mode},
                "classes": set(), "id": None}
        if term:
            html["attrs"]["data-term-theme"] = term
        if palette:
            html["attrs"]["data-palette"] = palette
        el = {"attrs": {}, "classes": set(classes), "id": el_id}
        if region:
            el["attrs"]["data-region"] = region
        if force:
            el["attrs"]["data-force-theme"] = force
        return html, el

    def _assert_same_palette(self, left, right, label):
        # Colour tokens only: the non-colour scales (type, space, radius, z)
        # are declared once in the light block and are intentionally not
        # repeated in the dark block.
        colour_names = (self.alias_names | _semantic_colour_names(left)
                        | _semantic_colour_names(right))
        names = sorted((set(left) | set(right)) & colour_names)
        for name in names:
            self.assertEqual(left.get(name), right.get(name),
                             "%s: %s resolves differently" % (label, name))
        lt = _Tokens(left, left)
        rt = _Tokens(right, right)
        for name in names:
            try:
                lc = lt.color(name, "light")
                rc = rt.color(name, "light")
            except (ValueError, KeyError):
                continue
            self.assertEqual(lc, rc, "%s: %s colour differs" % (label, name))

    def test_classic_and_cr_resolve_same_palette(self):
        for mode in ("light", "dark"):
            classic = _context_decls(
                self.rules, *self._context("classic", mode, region="classic"))
            cr_classes = ["tracker-next"]
            cr = _context_decls(
                self.rules, *self._context("cr", mode, classes=cr_classes))
            self._assert_same_palette(classic, cr, mode)
            for name in self.alias_names:
                self.assertNotIn(name, classic,
                                 "%s: classic alias %s should be deleted" % (mode, name))
                self.assertNotIn(name, cr,
                                 "%s: CR alias %s should be deleted" % (mode, name))

    def test_classic_palette_is_global_and_uses_pre_flip_values(self):
        # PP4: the classic palette survives only as a global opt-in, so both
        # views must resolve the same classic values in each mode.
        expected = {
            "light": ("#f4efe3", "#fbf8f0", "#2b2820", "#2f6bd8"),
            "dark": ("#0c0f15", "#0e121a", "#e6edf3", "#4c8dff"),
        }
        for mode, (page, raised, text, accent) in expected.items():
            classic = _context_decls(
                self.rules, *self._context("classic", mode, region="classic",
                                           palette="classic"))
            cr = _context_decls(
                self.rules, *self._context("cr", mode, classes=["tracker-next"],
                                           palette="classic"))
            self._assert_same_palette(classic, cr, "classic palette " + mode)
            self.assertEqual(classic["--surface-page"], page)
            self.assertEqual(classic["--surface-raised"], raised)
            self.assertEqual(classic["--text-primary"], text)
            self.assertEqual(classic["--accent"], accent)

    def test_default_palette_is_control_room(self):
        for mode, page, raised in (("light", "#DFEAEC", "#FFFFFF"),
                                   ("dark", "#24211C", "#2A251F")):
            for view, region, classes in (("classic", "classic", ()),
                                          ("cr", None, ["tracker-next"])):
                decls = _context_decls(
                    self.rules, *self._context(view, mode, region=region,
                                               classes=classes))
                self.assertEqual(decls["--surface-page"], page)
                self.assertEqual(decls["--surface-raised"], raised)

    def test_force_dark_scope_resolves_dark(self):
        dark_ref = _context_decls(
            self.rules, *self._context("cr", "dark", classes=["tracker-next"]))
        force = _context_decls(
            self.rules, *self._context("classic", "light", force="dark"))
        self._assert_same_palette(force, dark_ref, "[data-force-theme=dark]")
        term = _context_decls(
            self.rules, *self._context("classic", "light", term="black",
                                       classes=["vttermwrap"]))
        self._assert_same_palette(term, dark_ref, "term-black pin")
        # R17 runs both ways: a light scope under the dark root resolves light.
        light_ref = _context_decls(
            self.rules, *self._context("cr", "light", classes=["tracker-next"]))
        force_light = _context_decls(
            self.rules, *self._context("cr", "dark", force="light"))
        self._assert_same_palette(force_light, light_ref, "[data-force-theme=light]")
        term_light = _context_decls(
            self.rules, *self._context("cr", "dark", term="light",
                                       classes=["vtfull"], el_id="ext_vt"))
        self._assert_same_palette(term_light, light_ref, "term-light pin")

    def test_no_view_scoped_colour(self):
        offenders = []
        for name in _websrc_css_names():
            for selectors, body in _css_rules(_read(name)):
                view_gated = any("data-view" in s or "data-region" in s for s in selectors)
                # #nextRoot is the CR shell. A selector that reaches past it to
                # another id (the old light #msgmodal bridge) is view-gated
                # colour even though it names no data-view/data-region.
                next_root_gated = any(
                    "#nextRoot" in s
                    and re.search(r"#[A-Za-z][\w-]*", s.replace("#nextRoot", ""))
                    for s in selectors)
                if not (view_gated or next_root_gated):
                    continue
                for prop, value in _all_decls(body):
                    if _declares_colour(prop, value):
                        offenders.append((name, selectors[0], prop, value))
        self.assertEqual(offenders, [], "view-scoped colour rules: %r" % (offenders[:6],))

    def test_semantic_keysets_equal(self):
        light = _semantic_colour_names(self.light)
        dark = _semantic_colour_names(self.dark)
        self.assertEqual(sorted(light - dark), [], "light-only semantic colour tokens")
        self.assertEqual(sorted(dark - light), [], "dark-only semantic colour tokens")

    def test_no_private_palette_outside_tokens(self):
        for name in _websrc_css_names():
            if name == "tokens.css":
                continue
            count = 0
            for _, body in _css_rules(_read(name)):
                for prop, value in _decls(body).items():
                    if _has_colour_literal(value):
                        count += 1
            allowed = PALETTE_WAIVERS.get(("private_palette", name), 0)
            self.assertLessEqual(count, allowed,
                                 "%s: %d private colour custom properties (waiver %d)"
                                 % (name, count, allowed))

    def test_no_undefined_colour_fallback(self):
        defined = set()
        for name in ("tokens.css", "ui.css"):
            for _, body in _css_rules(_read(name)):
                defined.update(_decls(body))
        for name in _websrc_css_names():
            css = re.sub(r"/\*.*?\*/", "", _read(name), flags=re.S)
            count = 0
            for match in re.finditer(r"var\(\s*(--[A-Za-z0-9_-]+)\s*,\s*([^)]+)\)", css):
                if match.group(1) not in defined and _has_colour_literal(match.group(2)):
                    count += 1
            allowed = PALETTE_WAIVERS.get(("undefined_fallback", name), 0)
            self.assertLessEqual(count, allowed,
                                 "%s: %d undefined colour fallbacks (waiver %d)"
                                 % (name, count, allowed))

    def test_js_and_html_colour_literals_ratchet(self):
        for name in sorted(n for n in _websrc_js_names()):
            count = len(_COLOUR_LITERAL_RE.findall(_strip_js_comments(_read(name))))
            allowed = PALETTE_WAIVERS.get(("js_html_literal", name), 0)
            self.assertLessEqual(count, allowed,
                                 "%s: %d colour literals (waiver %d)" % (name, count, allowed))
        html = _read("index.html")
        count = len(_COLOUR_LITERAL_RE.findall(html))
        dark_page = self.dark["--surface-page"]
        meta = re.search(r'<meta name=theme-color id=themecolor content="([^"]+)"', html)
        self.assertIsNotNone(meta, "index.html theme-color meta missing")
        if meta.group(1).lower() == dark_page.lower():
            count -= 1  # the one named waiver: the browser-chrome default
        allowed = PALETTE_WAIVERS.get(("js_html_literal", "index.html"), 0)
        self.assertLessEqual(count, allowed,
                             "index.html: %d colour literals (waiver %d)" % (count, allowed))
        self.assertEqual(meta.group(1).upper(), dark_page.upper(),
                         "index.html theme-color default must equal dark --surface-page")


def _websrc_js_names():
    return [n for n in os.listdir(WEB) if n.endswith(".js")]


if __name__ == "__main__":
    unittest.main()
