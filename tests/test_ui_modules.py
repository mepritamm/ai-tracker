"""S1 — module manifest, ratchets and contrast floors for the UI normalisation.

Everything in this module is measured from the current web sources. A baseline is
a ceiling, never a target: the barrier owner lowers it after each wave. A new
file, a new colour literal, a new cross-view read or a worse contrast fails the
named test.
"""
import collections
import importlib.util
import os
import re
import unittest
from functools import lru_cache
from html.parser import HTMLParser

from tests import _websrc

WEB = _websrc.WEB

# One module per web file. index.html is the host file; its regions are mapped
# below (Q17). vendor/ is third-party and deliberately outside the manifest.
MANIFEST = {
    "app.css": "classic",
    "app.js": "classic",
    "ext_cr.css": "cr",
    "ext_cr_board.css": "cr",
    "ext_cr_board.js": "cr",
    "ext_cr_boot.css": "cr",
    "ext_cr_boot.js": "cr",
    "ext_cr_detail.css": "cr",
    "ext_cr_detail.js": "cr",
    "ext_cr_dialogs.css": "cr",
    "ext_cr_dialogs.js": "cr",
    "ext_cr_term.css": "cr",
    "ext_cr_term.js": "cr",
    "ext_health.js": "shared",
    "ext_insights.js": "cr",
    "ext_launch.css": "classic",
    "ext_launch.js": "classic",
    "ext_models.css": "shared",
    "ext_models.js": "shared",
    "ext_plans.css": "cr",
    "ext_plans.js": "cr",
    "ext_run.css": "classic",
    "ext_run.js": "classic",
    "ext_search.css": "shared",
    "ext_search.js": "shared",
    "ext_vt.css": "shared",
    "ext_vt.js": "shared",
    "ext_z_lineage.css": "cr",
    "ext_zzz_help.css": "cr",
    "ext_zzz_help.js": "cr",
    "ext_zz_insights.css": "cr",
    "ext_zz_recovery.css": "shared",
    "ext_compose.css": "shared",
    "ext_compose.js": "shared",
    "index.html": "host",
    "session_search.css": "shared",
    "session_search.js": "shared",
    "tokens.css": "shared",
    "ui.css": "shared",
    "ui.js": "shared",
    "shared.css": "shared",
    "shared.js": "shared",
}

# Top-level body children of index.html. #sid and the bundle <script> are
# non-visual host nodes; they are listed so every body child matches exactly
# one entry (S2 adds data-region to the visual ones).
REGION_MAP = {
    "svg.brandsprite": "host",
    "div.app": "classic",
    "footer.foot": "classic",
    "#nextRoot": "cr",
    "#search-root": "host",
    "#toasts": "host",
    "#recovery-banner": "host",
    "#diffmodal": "host",
    "#msgmodal": "host",
    "#sid": "host",
    "script": "host",
}

# Cross-module runtime globals. S4 adds the app.js state/helpers the lifted
# widgets read (curNarr, _setNav, curFiles, ico, ...) and the lifted widget
# globals both views call (md, termSplit, openDiff, ...): they are the shared
# module's public surface, so references to them are not coupling regressions.
RUNTIME_BRIDGE = frozenset(
    ("cur EXT poll lastData cachedJSON sessions flags uiState trackerReadOnly LIVE $ "
     "curNarr _setNav curFiles ico loadSide tago sessJSON STALE contextSeriesSetOpen "
     "copyCode copyText fallbackCopy "
     "md mdSafe mdBlock mermaidSvg renderMermaid upgradeMermaidIn termSplit termSplitSet "
     "termSplitOn termSplitClose termSplitSnapshot termSplitRestore scheduleSeen "
     "markSessionUnread modelChipHtml renderImageGallery openDiff closeDiff openText "
     "contextSeriesHtml contextPeakHtml openCostModal openImageLightbox _openModal "
     "openMoved openTodo openPendingItem errorState esc "
     "_afterLines _anchorIdx _ctxWindow _hunkHeader _mermaidSvgFlow _mmdEncodeSrc "
     "diffExpBarHTML reconstructAfter renderMdView renderOpDiff "
     "revealMessage cmdFence decisionMd explainTargetRefresh fencedCmdHtml "
     "keepCmdView markedSnippet pendingCmdsHtml qAnswer").split()
)

# (metric, file) -> measured ceiling. Metrics: colour literals, var(--x,#hex)
# fallbacks, z-index literal lines, undefined var names, title= lines, Escape
# key-check sites. A missing entry means zero.
BASELINE = {
    ("colour", "app.css"): 0,
    ("colour", "ext_compose.css"): 0,
    ("colour", "ext_cr.css"): 0,
    ("colour", "ext_cr_board.css"): 0,
    ("colour", "ext_cr_boot.css"): 0,
    ("colour", "ext_cr_detail.css"): 0,
    ("colour", "ext_cr_dialogs.css"): 0,
    ("colour", "ext_cr_term.css"): 0,
    ("colour", "ext_models.css"): 0,
    ("colour", "ext_run.css"): 0,
    ("colour", "ext_vt.css"): 0,
    ("colour", "ext_z_lineage.css"): 0,
    ("colour", "ext_zz_insights.css"): 0,
    ("colour", "ext_zz_recovery.css"): 0,
    ("colour", "shared.css"): 0,
    ("fallback", "app.css"): 0,
    ("fallback", "ext_cr_boot.css"): 0,
    ("fallback", "ext_cr_detail.css"): 0,
    ("fallback", "ext_cr_dialogs.css"): 0,
    ("fallback", "ext_cr_term.css"): 0,
    ("fallback", "ext_models.css"): 0,
    ("fallback", "ext_z_lineage.css"): 0,
    ("fallback", "shared.css"): 0,
    ("zindex", "app.css"): 0,
    ("zindex", "ext_compose.css"): 0,
    ("zindex", "ext_cr_board.css"): 0,
    ("zindex", "ext_cr_boot.css"): 0,
    ("zindex", "ext_cr_detail.css"): 0,
    ("zindex", "ext_cr_dialogs.css"): 0,
    ("zindex", "ext_cr_term.css"): 0,
    ("zindex", "ext_models.css"): 0,
    ("zindex", "ext_vt.css"): 0,
    ("zindex", "ext_zz_recovery.css"): 0,
    ("zindex", "shared.css"): 0,
    ("undef", "app.css"): 0,
    ("undef", "ext_cr_board.css"): 0,
    ("undef", "ext_cr_boot.css"): 0,
    ("undef", "ext_cr_detail.css"): 0,
    ("undef", "ext_models.css"): 0,
    ("title", "app.js"): 45,
    ("title", "ext_compose.js"): 2,
    ("title", "ext_cr_detail.js"): 26,
    ("title", "ext_cr_term.js"): 2,
    ("title", "ext_launch.js"): 4,
    ("title", "ext_vt.js"): 3,
    ("title", "shared.js"): 15,
    ("escape", "app.js"): 4,
    ("escape", "ext_cr_board.js"): 2,
    ("escape", "ext_cr_dialogs.js"): 2,
    ("escape", "ext_cr_term.js"): 1,
    ("escape", "ext_launch.js"): 1,
    ("escape", "ext_models.js"): 1,
    ("escape", "ext_vt.js"): 4,
    ("escape", "shared.js"): 2,
    ("escape", "ui.js"): 1,
}

# CR.* tokens in Shared/Classic files (comments stripped). S4 routed the
# shared files through UI.nav; app.js's own three seam call sites are slice D's
# (the barrier lowers that entry to 0).
CR_CALL_BASELINE = {"app.js": 0, "ext_health.js": 0, "ext_vt.js": 0}

# Identifier references from one module's top-level definitions into another
# module's files (local re-definitions excluded, runtime bridge allowlisted).
IDENT_BASELINE = {
    ("classic", "cr"): 80,
    ("classic", "shared"): 10,
    ("cr", "classic"): 22,
    ("cr", "shared"): 14,
    ("shared", "classic"): 12,
    ("shared", "cr"): 35,
}

# DOM reads of another view's index.html region, keyed (file, target module).
DOM_BASELINE = {
    ("app.js", "cr"): 0,
    ("ext_cr_boot.js", "classic"): 0,
}

# Today's failing pairs. Key = (palette, mode, foreground token, background
# token or "page"); value = measured ratio. A waived pair may improve but may
# not get worse.
CONTRAST_WAIVERS = {
    ("tracker", "light", "--text-muted", "page"): 3.487,
    ("tracker", "light", "--state-awaiting", "page"): 2.056,
    ("tracker", "light", "--state-flagged", "page"): 2.786,
    ("tracker", "light", "--state-idle", "page"): 2.197,
    ("tracker", "light", "--state-thinking", "page"): 1.565,
    # New --series-* tokens mirror the existing insight ramp; the light
    # mid-hues sit below 3:1 on the flat page. Waived at S2, fixed when the
    # chart layer moves onto semantic series (S7).
    ("tracker", "light", "--series-2", "page"): 2.346,
    ("tracker", "light", "--series-3", "page"): 2.066,
    ("tracker", "light", "--series-4", "page"): 1.673,
    ("tracker", "light", "--series-5", "page"): 2.071,
}

PALETTES = ("tracker", "classic")


@lru_cache(maxsize=None)
def _text(name):
    return _websrc.read(name)


def _web_files():
    out = []
    for root, dirs, files in os.walk(WEB):
        dirs[:] = sorted(d for d in dirs if d != "vendor")
        for name in files:
            rel = os.path.relpath(os.path.join(root, name), WEB).replace(os.sep, "/")
            out.append(rel)
    return sorted(out)


def _js_files():
    return [n for n in _web_files() if n.endswith(".js")]


def _css_files():
    return [n for n in _web_files() if n.endswith(".css")]


def _strip_js_comments(src):
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    src = re.sub(r"(?m)^\s*//.*$", "", src)
    src = re.sub(r"(?m)\s//.*$", "", src)
    return src


def _strip_data_uris(css):
    return re.sub(r"url\(\s*(['\"]?)data:.*?\1\s*\)", "", css, flags=re.S | re.I)


def _colour_count(css):
    css = _strip_data_uris(css)
    return (len(re.findall(r"#[0-9a-fA-F]{3,8}\b", css))
            + len(re.findall(r"\b(?:rgb|rgba|hsl|hsla)\(", css)))


def _line_count(src, pattern):
    rx = re.compile(pattern)
    return sum(1 for line in src.splitlines() if rx.search(line))


def _measured_ratchet():
    measured = {}
    for name in _css_files():
        src = _text(name)
        values = {
            # tokens.css is the one file allowed to hold colour literals;
            # ui.css owns the layer scale, so its z-index literals are exempt.
            "colour": 0 if name == "tokens.css" else _colour_count(src),
            "fallback": _line_count(src, r"var\(--[a-z0-9-]+, *#[0-9a-fA-F]"),
            "zindex": (0 if name in ("tokens.css", "ui.css")
                       else _line_count(src, r"z-index\s*:\s*[0-9]+")),
        }
        for metric, value in values.items():
            if value:
                measured[(metric, name)] = value
    for name in _js_files():
        src = _text(name)
        values = {
            "zindex": _line_count(src, r"z-index\s*:\s*[0-9]+"),
            "title": _line_count(src, r"title="),
            # Count the literal and the split-string dodge ("Esc"+"ape"),
            # so the one legitimate router site cannot hide a second handler.
            "escape": (len(re.findall(r"['\"]Escape['\"]", _strip_js_comments(src)))
                       + len(re.findall(r"['\"]Esc['\"]\s*\+\s*['\"]ape['\"]",
                                        _strip_js_comments(src)))),
        }
        for metric, value in values.items():
            if value:
                measured[(metric, name)] = value
    defined = set()
    for name in _css_files():
        defined.update(re.findall(r"(--[A-Za-z0-9_-]+)\s*:", _text(name)))
    for name in _web_files():
        if name == "index.html":
            src = _text(name)
        elif name.endswith((".css", ".js")):
            src = _text(name)
        else:
            continue
        count = 0
        for match in re.finditer(r"var\(\s*(--[A-Za-z0-9_-]+)\s*(?:,[^)]*)?\)", src):
            if match.group(1) not in defined:
                count += 1
        if count:
            measured[("undef", name)] = count
    return measured


def _measured_cr_calls():
    out = {}
    for name in _js_files():
        if MANIFEST[name] not in ("classic", "shared"):
            continue
        src = _strip_js_comments(_text(name))
        count = len(re.findall(r"(?:window\.)?CR\.", src))
        if count:
            out[name] = count
    return out


def _js_declarations(src):
    found = []
    for match in re.finditer(r"(?m)^(\s*)(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\(", src):
        found.append((len(match.group(1)), match.group(2)))
    for match in re.finditer(r"(?m)^(\s*)(?:var|let|const)\s+([A-Za-z_$][\w$]*)", src):
        found.append((len(match.group(1)), match.group(2)))
    return found


def _measured_identifiers():
    top = collections.defaultdict(set)
    every = collections.defaultdict(set)
    tokens = collections.defaultdict(set)
    for name in _js_files():
        module = MANIFEST[name]
        src = _text(name)
        decls = _js_declarations(src)
        every[module].update(n for _, n in decls)
        if decls:
            floor = min(indent for indent, _ in decls)
            top[module].update(n for indent, n in decls if indent == floor)
        tokens[module].update(re.findall(r"[A-Za-z_$][\w$]*", src))
    out = {}
    for src_mod in ("classic", "cr", "shared"):
        for dst_mod in ("classic", "cr", "shared"):
            if src_mod == dst_mod:
                continue
            names = (top[src_mod] - every[dst_mod] - RUNTIME_BRIDGE) & tokens[dst_mod]
            out[(src_mod, dst_mod)] = len({n for n in names if len(n) >= 2})
    return out


class RegionParser(HTMLParser):
    """Top-level body children of index.html, tolerant of unclosed inline SVG."""

    VOID = set("area base br col embed hr img input link meta param source track wbr svg".split())

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_body = False
        self.depth = 0
        self.in_top_svg = False
        self.regions = []

    def handle_starttag(self, tag, attrs):
        self._start(tag, attrs, False)

    def handle_startendtag(self, tag, attrs):
        self._start(tag, attrs, True)

    def _start(self, tag, attrs, selfclose):
        attrs = dict(attrs)
        if tag == "body":
            self.in_body = True
            return
        if not self.in_body:
            return
        classes = (attrs.get("class") or "").split()
        if tag == "svg" and self.depth == 0 and not self.in_top_svg:
            self.in_top_svg = True
            self.regions.append(self._region(tag, attrs, classes))
            return
        if self.depth == 0 and not self.in_top_svg:
            self.regions.append(self._region(tag, attrs, classes))
        if self.regions:
            region = self.regions[-1]
            if attrs.get("id"):
                region["ids"].add(attrs["id"])
            region["classes_all"].update(classes)
        if not selfclose and tag not in self.VOID:
            self.depth += 1

    @staticmethod
    def _region(tag, attrs, classes):
        region = {
            "tag": tag,
            "id": attrs.get("id"),
            "classes": classes,
            "attrs": attrs,
            "ids": set(),
            "classes_all": set(),
        }
        if attrs.get("id"):
            region["ids"].add(attrs["id"])
        region["classes_all"].update(classes)
        return region

    def handle_endtag(self, tag):
        if tag == "body":
            self.in_body = False
            return
        if not self.in_body:
            return
        if tag == "svg" and self.in_top_svg:
            self.in_top_svg = False
            return
        if tag not in self.VOID:
            self.depth -= 1

    def keys_for(self, region):
        keys = []
        for key in REGION_MAP:
            if key.startswith("#"):
                if region["id"] == key[1:]:
                    keys.append(key)
            elif "." in key:
                tag, cls = key.split(".", 1)
                if region["tag"] == tag and cls in region["classes"]:
                    keys.append(key)
            elif region["tag"] == key:
                keys.append(key)
        return keys


def _region_index():
    parser = RegionParser()
    parser.feed(_text("index.html"))
    id_region = {}
    class_regions = collections.defaultdict(set)
    for region in parser.regions:
        keys = parser.keys_for(region)
        if len(keys) != 1:
            continue
        module = REGION_MAP[keys[0]]
        for ident in region["ids"]:
            id_region[ident] = module
        for cls in region["classes_all"]:
            class_regions[cls].add(module)
    return id_region, class_regions


def _selector_refs(selector):
    refs = [("id", m.group(1)) for m in re.finditer(r"#([A-Za-z_][\w-]*)", selector)]
    refs += [("class", m.group(1)) for m in re.finditer(r"\.([A-Za-z_][\w-]*)", selector)]
    return refs


def _dom_refs(src):
    refs = []
    patterns = [
        ("id", re.compile(r"getElementById\(\s*(['\"])([^'\"\n]+?)\1")),
        ("id", re.compile(r"(?<![\w$])\$\(\s*(['\"])([^'\"\n]+?)\1")),
        ("sel", re.compile(r"querySelector(?:All)?\(\s*(['\"])([^'\"\n]+?)\1")),
        ("sel", re.compile(r"\.closest\(\s*(['\"])([^'\"\n]+?)\1")),
        ("sel", re.compile(r"\.matches\(\s*(['\"])([^'\"\n]+?)\1")),
    ]
    for kind, pattern in patterns:
        for match in pattern.finditer(src):
            value = match.group(2)
            if kind == "id":
                refs.append(("id", value.lstrip("#")))
            else:
                refs.extend(_selector_refs(value))
    array_rx = re.compile(
        r"(?m)\b(?:var|let|const)\s+([A-Za-z_$][\w$]*(?:SIBLING|SELECTOR|REGION)[A-Za-z_$]*)"
        r"\s*=\s*\[([^\]]*)\]", re.I)
    for match in array_rx.finditer(src):
        for item in re.finditer(r"(['\"])([^'\"\n]+?)\1", match.group(2)):
            refs.extend(_selector_refs(item.group(2)))
    return refs


def _measured_dom_reads():
    id_region, class_regions = _region_index()
    out = {}
    for name in _js_files():
        source = MANIFEST[name]
        if source not in ("classic", "cr"):
            continue
        counts = collections.Counter()
        for kind, value in _dom_refs(_text(name)):
            regions = {id_region[value]} if kind == "id" and value in id_region else set()
            if kind == "class":
                regions = set(class_regions.get(value, set()))
            for target in regions:
                if target in ("classic", "cr") and target != source:
                    counts[(name, target)] += 1
        out.update(counts)
    return dict(out)


def _first_nonempty_line(text):
    for line in text.splitlines():
        if line.strip():
            return line
    return ""


def _load_bundle_module():
    path = os.path.join(_websrc.ROOT, "scripts", "bundle.py")
    spec = importlib.util.spec_from_file_location("bundle_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _css_balanced(css):
    depth = 0
    state = "code"
    i = 0
    while i < len(css):
        c = css[i]
        nxt = css[i + 1] if i + 1 < len(css) else ""
        if state == "code":
            if c == "/" and nxt == "*":
                state = "comment"
                i += 2
                continue
            if c in "'\"":
                state = c
                i += 1
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth < 0:
                    return False
            i += 1
            continue
        if state == "comment":
            if c == "*" and nxt == "/":
                state = "code"
                i += 2
            else:
                i += 1
            continue
        # string
        if c == "\\":
            i += 2
            continue
        if c == state:
            state = "code"
        i += 1
    return depth == 0 and state == "code"


# ---- contrast -------------------------------------------------------------

def normalize_hex(value):
    h = value.strip().lstrip("#").lower()
    if len(h) in (3, 4):
        h = "".join(ch * 2 for ch in h)
    if len(h) not in (6, 8):
        raise ValueError("not a hex colour: %r" % value)
    return "#" + h


def _parse_hex(value):
    h = normalize_hex(value).lstrip("#")
    if len(h) == 6:
        h += "ff"
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4, 6))


def parse_color(value, backdrop=(1, 1, 1, 1)):
    """Parse hex/rgb(a) into an opaque RGBA tuple, compositing alpha on backdrop."""
    value = value.strip()
    if value.startswith("#"):
        r, g, b, a = _parse_hex(value)
    else:
        match = re.fullmatch(r"rgba?\(\s*([^)]*)\)", value)
        if not match:
            raise ValueError("unsupported colour %r" % value)
        parts = [p.strip() for p in match.group(1).split(",")]
        if len(parts) not in (3, 4):
            raise ValueError("unsupported colour %r" % value)
        rgb = []
        for part in parts[:3]:
            rgb.append(float(part.rstrip("%")) / (100 if part.endswith("%") else 255))
        r, g, b = rgb
        if len(parts) == 4:
            alpha = parts[3]
            a = float(alpha.rstrip("%")) / (100 if alpha.endswith("%") else 1)
        else:
            a = 1.0
    return (r * a + backdrop[0] * (1 - a),
            g * a + backdrop[1] * (1 - a),
            b * a + backdrop[2] * (1 - a),
            1.0)


def relative_luminance(color):
    if isinstance(color, str):
        color = parse_color(color)
    def channel(v):
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in color[:3])
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(a, b):
    if isinstance(a, str):
        a = parse_color(a)
    if isinstance(b, str):
        b = parse_color(b)
    hi, lo = sorted((relative_luminance(a), relative_luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def pick_foreground(bg, light="#ffffff", dark="#000000"):
    return light if contrast_ratio(light, bg) >= contrast_ratio(dark, bg) else dark


def color_mix_srgb(a, pct, b):
    """Mix two opaque RGB tuples: pct% of a with (100-pct)% of b, in sRGB."""
    weight = pct / 100.0
    return tuple(a[i] * weight + b[i] * (1 - weight) for i in range(3))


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


def _css_declarations(css):
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return {m.group(1): m.group(2).strip()
            for m in re.finditer(r"(--[A-Za-z0-9_-]+)\s*:\s*([^;]+);", css)}


class _Tokens:
    def __init__(self, light, dark):
        self.maps = {"light": light, "dark": dark}

    def resolve(self, name, mode, seen=None):
        seen = set() if seen is None else seen
        if name in seen:
            raise ValueError("token cycle at %s" % name)
        seen.add(name)
        value = self.maps[mode][name]
        match = re.fullmatch(r"var\(\s*(--[A-Za-z0-9_-]+)\s*(?:,\s*(.+))?\)", value)
        if match:
            target, fallback = match.group(1), match.group(2)
            if target in self.maps[mode]:
                return self.resolve(target, mode, seen)
            if fallback:
                return fallback
            raise ValueError("undefined token %s" % target)
        return value

    def _colour_value(self, value, mode, backdrop):
        var = re.fullmatch(r"var\(\s*(--[A-Za-z0-9_-]+)\s*(?:,\s*(.+))?\)", value)
        if var:
            target, fallback = var.group(1), var.group(2)
            if target in self.maps[mode]:
                return self._colour_value(self.resolve(target, mode), mode, backdrop)
            if fallback:
                return self._colour_value(fallback, mode, backdrop)
            raise ValueError("undefined token %s" % target)
        mix = re.fullmatch(r"color-mix\(\s*in\s+srgb\s*,\s*(.+)\)", value)
        if mix:
            parts = []
            depth = 0
            current = ""
            for ch in mix.group(1):
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                if ch == "," and depth == 0:
                    parts.append(current)
                    current = ""
                else:
                    current += ch
            parts.append(current)
            colours = []
            for part in parts:
                pm = re.fullmatch(r"\s*(.+?)\s*(?:([0-9.]+)%)?\s*", part)
                colours.append((pm.group(1), None if pm.group(2) is None else float(pm.group(2))))
            if len(colours) != 2:
                raise ValueError("unsupported color-mix %r" % value)
            (ca, pa), (cb, pb) = colours
            if pa is None and pb is None:
                pa = pb = 50.0
            elif pa is None:
                pa = 100.0 - pb
            elif pb is None:
                pb = 100.0 - pa
            a = self._colour_value(ca, mode, backdrop)
            b = self._colour_value(cb, mode, backdrop)
            return color_mix_srgb(a, pa, b) + (1.0,)
        if "gradient" in value:
            stops = re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)", value)
            if not stops:
                raise ValueError("no colour stop in %r" % value)
            return parse_color(stops[0], backdrop)
        return parse_color(value, backdrop)

    def color(self, name, mode, backdrop=None):
        backdrop = (1, 1, 1, 1) if backdrop is None else backdrop
        return self._colour_value(self.resolve(name, mode), mode, backdrop)

    def page(self, mode):
        value = self.resolve("--surface-page", mode)
        if "gradient" not in value:
            return parse_color(value)
        stops = re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\([^)]*\)", value)
        colours = [parse_color(stop) for stop in stops]
        pick = min if mode == "light" else max
        return pick(colours, key=relative_luminance)


def _tokens(palette="tracker"):
    if os.path.exists(os.path.join(WEB, "tokens.css")):
        css = _text("tokens.css")
        base = _css_declarations(_rule_body(css, ":root"))
        if palette == "classic":
            # The classic blocks are a complete palette: resolve them on the
            # non-colour :root scales only, so inherited tracker semantic
            # values (e.g. the terminal ramp) are not mistaken for classic
            # ones. Every colour the classic palette owns is held to the same
            # floors as tracker.
            light = dict(base)
            light.update(_css_declarations(_rule_body(
                css, ':root[data-palette="classic"]:not([data-theme="dark"])')))
            dark = dict(base)
            dark.update(_css_declarations(_rule_body(
                css, ':root[data-palette="classic"][data-theme="dark"]')))
            return _Tokens(light, dark)
        light = dict(base)
        light.update(_css_declarations(_rule_body(css, ':root:not([data-theme="dark"])')))
        light.update(_css_declarations(_rule_body(css, ".tracker-next")))
        dark = _css_declarations(_rule_body(css, ':root[data-theme="dark"]'))
        dark.update(_css_declarations(_rule_body(css, ".tracker-next.is-dark")))
        return _Tokens(light, dark)
    css = _text("ext_cr.css")
    return _Tokens(
        _css_declarations(_rule_body(css, ".tracker-next")),
        _css_declarations(_rule_body(css, ".tracker-next.is-dark")),
    )


def _contrast_pairs(tokens, mode):
    present = tokens.maps[mode]
    pairs = [("--text-primary", "page", 7.0), ("--text-muted", "page", 4.5)]
    for name in sorted(present):
        if name.startswith("--text-"):
            surface = "--surface-" + name[len("--text-"):]
            if surface in present:
                pairs.append((name, surface, 4.5))
        if name.startswith("--state-"):
            pairs.append((name, "page", 3.0))
        if name.startswith("--series-"):
            pairs.append((name, "page", 3.0))
    if "--line-focus" in present:
        pairs.append(("--line-focus", "page", 3.0))
    if "--text-link" in present:
        pairs.append(("--text-link", "page", 4.5))
    if "--term-bg" in present:
        for name in sorted(present):
            if name.startswith("--term-ansi-"):
                pairs.append((name, "--term-bg", 4.5))
    seen = set()
    out = []
    for fg, bg, floor in pairs:
        if (fg, bg) not in seen:
            seen.add((fg, bg))
            out.append((fg, bg, floor))
    return out


def _ratio_for(tokens, mode, fg, bg):
    page = tokens.page(mode)
    if bg == "page":
        backdrop = page
    else:
        backdrop = tokens.color(bg, mode, page)
    ink = tokens.color(fg, mode, backdrop)
    return contrast_ratio(ink, backdrop)


class ManifestTests(unittest.TestCase):
    def test_every_web_file_has_exactly_one_module(self):
        files = set(_web_files())
        self.assertEqual(files, set(MANIFEST),
                         "manifest mismatch: missing=%s extra=%s" %
                         (sorted(files - set(MANIFEST)), sorted(set(MANIFEST) - files)))
        for name, module in MANIFEST.items():
            self.assertIn(module, {"classic", "cr", "shared", "host"}, name)

    def test_index_regions_map_exactly_once(self):
        parser = RegionParser()
        parser.feed(_text("index.html"))
        matched = set()
        for region in parser.regions:
            keys = parser.keys_for(region)
            self.assertEqual(len(keys), 1,
                             "top-level <%s id=%r class=%r> matches %r" %
                             (region["tag"], region["id"], region["classes"], keys))
            matched.add(keys[0])
            if "data-region" in region["attrs"]:
                self.assertEqual(region["attrs"]["data-region"], REGION_MAP[keys[0]])
        self.assertEqual(matched, set(REGION_MAP),
                         "stale region map entries: %s" % sorted(set(REGION_MAP) - matched))


class RatchetTests(unittest.TestCase):
    def _check(self, metric, measured):
        failures = []
        for key in sorted(set(measured) | set(BASELINE)):
            if key[0] != metric:
                continue
            now = measured.get(key, 0)
            allowed = BASELINE.get(key, 0)
            if now > allowed:
                failures.append("%s %s: %d > baseline %d" % (metric, key[1], now, allowed))
        self.assertEqual(failures, [], "\n".join(failures))

    def test_colour_literals_ratchet(self):
        self._check("colour", _measured_ratchet())

    def test_fallback_ratchet(self):
        self._check("fallback", _measured_ratchet())

    def test_zindex_ratchet(self):
        self._check("zindex", _measured_ratchet())

    def test_undefined_var_ratchet(self):
        self._check("undef", _measured_ratchet())

    def test_title_attr_ratchet(self):
        self._check("title", _measured_ratchet())

    def test_escape_sites_ratchet(self):
        self._check("escape", _measured_ratchet())

    def test_cr_call_sites_ratchet(self):
        measured = _measured_cr_calls()
        failures = []
        for name in sorted(set(measured) | set(CR_CALL_BASELINE)):
            now = measured.get(name, 0)
            allowed = CR_CALL_BASELINE.get(name, 0)
            if now > allowed:
                failures.append("CR. %s: %d > baseline %d" % (name, now, allowed))
        self.assertEqual(failures, [], "\n".join(failures))

    def test_cross_module_identifiers_ratchet(self):
        measured = _measured_identifiers()
        failures = []
        for key in sorted(set(measured) | set(IDENT_BASELINE)):
            now = measured.get(key, 0)
            allowed = IDENT_BASELINE.get(key, 0)
            if now > allowed:
                failures.append("identifiers %s->%s: %d > baseline %d" %
                                (key[0], key[1], now, allowed))
        self.assertEqual(failures, [], "\n".join(failures))

    def test_cross_module_dom_reads_ratchet(self):
        measured = _measured_dom_reads()
        failures = []
        for key in sorted(set(measured) | set(DOM_BASELINE)):
            now = measured.get(key, 0)
            allowed = DOM_BASELINE.get(key, 0)
            if now > allowed:
                failures.append("DOM %s -> %s: %d > baseline %d" %
                                (key[0], key[1], now, allowed))
        self.assertEqual(failures, [], "\n".join(failures))


class SharedLightboxTests(unittest.TestCase):
    def test_lightbox_fallback_is_gone(self):
        src = _text("shared.js")
        self.assertNotIn("image-lightbox", src)
        self.assertNotIn("function key(event){if(event.key==='Escape')dismiss();}", src)


class LayerTokenTests(unittest.TestCase):
    def test_toast_layer_is_above_modal_layer(self):
        decls = _css_declarations(_rule_body(_text("tokens.css"), ":root"))

        def z(name):
            value = decls[name].strip()
            calc = re.fullmatch(r"calc\(var\(--z-modal\)\s*\+\s*(\d+)\)", value)
            if calc:
                return z("--z-modal") + int(calc.group(1))
            return int(value)

        self.assertGreater(z("--z-toast"), z("--z-modal"))


class SharedModelChipTests(unittest.TestCase):
    def test_model_chip_has_one_definition(self):
        hits = [name for name in _js_files()
                if re.search(r"function\s+modelChip\s*\(", _text(name))]
        self.assertEqual(hits, ["ext_cr_board.js"])
        self.assertNotIn("window.modelChip", _text("shared.js"))


class EscapeRouterTests(unittest.TestCase):
    """S1-b: the one modal Escape router must be greppable, not obfuscated."""

    def test_router_uses_the_literal_escape_key(self):
        src = _strip_js_comments(_text("ui.js"))
        self.assertIn('var ESC_KEY = "Escape";', src)

    def test_no_web_file_splits_the_escape_literal(self):
        for name in _js_files():
            self.assertNotRegex(
                _strip_js_comments(_text(name)),
                r"['\"]Esc['\"]\s*\+\s*['\"]ape['\"]",
                "%s hides the Escape literal from the ratchet" % name)


class X1AliasConvergenceTests(unittest.TestCase):
    """S7 (X1): the classic alias names are being retired. The files this
    slice owns read semantic tokens only; the alias declarations whose last
    reader lived in these files are gone from tokens.css. Aliases still read
    by other W5 slices' files stay declared until those slices remove them."""

    X1_FILES = ("app.css", "ext_cr_board.css", "ext_cr_dialogs.css",
                "ext_vt.css", "ext_cr_detail.css", "ui.css")
    CLASSIC_ALIASES = (
        "--app", "--side", "--card", "--raised", "--line", "--line2", "--line3",
        "--text", "--head", "--muted", "--dim", "--green", "--green2", "--amber",
        "--gold", "--blue", "--red", "--violet", "--ring1", "--ring2", "--glow",
        "--selbg", "--sel-line", "--amber-bg", "--amber-deep", "--amber-line",
        "--green-bg", "--green-deep", "--green-line", "--blue-deep", "--blue-line",
        "--chipbg", "--red-line", "--red-bg", "--hl", "--pin-blue",
        "--pin-blue-bg", "--st-awaiting", "--st-working", "--st-landed",
        "--st-flagged", "--st-failed", "--st-awaiting-text", "--st-flagged-text",
        "--st-failed-text",
    )
    DELETED_DECLARATIONS = (
        "--card", "--raised", "--line2", "--head", "--gold", "--ring1", "--ring2",
        "--glow", "--selbg", "--sel-line", "--blue-line", "--red-line", "--hl",
        "--pin-blue", "--pin-blue-bg", "--st-awaiting", "--st-working",
        "--st-landed", "--st-flagged", "--st-failed", "--st-awaiting-text",
        "--st-flagged-text", "--st-failed-text",
        # W5 barrier: the last 21 classic aliases, readers repointed to the
        # semantic tokens they resolved to.
        "--app", "--side", "--line", "--line3", "--text", "--muted", "--dim",
        "--green", "--green2", "--amber", "--blue", "--red", "--violet",
        "--amber-bg", "--amber-deep", "--amber-line", "--green-bg",
        "--green-deep", "--green-line", "--blue-deep", "--chipbg", "--red-bg",
    )

    def test_x1_files_read_no_classic_aliases(self):
        for name in self.X1_FILES:
            css = re.sub(r"/\*.*?\*/", "", _text(name), flags=re.S)
            for alias in self.CLASSIC_ALIASES:
                self.assertNotRegex(
                    css, r"var\(\s*" + re.escape(alias) + r"(?![A-Za-z0-9_-])",
                    "%s still reads classic alias %s" % (name, alias))

    def test_deleted_classic_alias_declarations_stay_deleted(self):
        tokens = _text("tokens.css")
        for alias in self.DELETED_DECLARATIONS:
            self.assertNotRegex(tokens, r"(?m)^\s*" + re.escape(alias) + r"\s*:",
                                "tokens.css still declares %s" % alias)


class CssSyntaxTests(unittest.TestCase):
    def test_comment_delimiters_balance(self):
        for name in _css_files():
            css = _text(name)
            self.assertEqual(css.count("/*"), css.count("*/"), name)

    def test_braces_balance_outside_comments_and_strings(self):
        for name in _css_files():
            self.assertTrue(_css_balanced(_text(name)), name)


class LoadOrderTests(unittest.TestCase):
    def test_shared_prefix_parity_and_order(self):
        from bob import page
        css_tuple = getattr(page, "SHARED_CSS", None)
        js_tuple = getattr(page, "SHARED_JS", None)
        if css_tuple is None and js_tuple is None:
            return  # pre-S2: the shared prefix does not exist yet
        self.assertIsNotNone(css_tuple, "page.SHARED_CSS missing")
        self.assertIsNotNone(js_tuple, "page.SHARED_JS missing")
        bundle = _load_bundle_module()
        self.assertEqual(tuple(css_tuple), tuple(bundle.SHARED_CSS))
        self.assertEqual(tuple(js_tuple), tuple(bundle.SHARED_JS))
        self.assertIn("session_search.js", js_tuple)
        self.assertIn("session_search.css", css_tuple)
        css = _websrc.page_css()
        js = _websrc.page_js()
        self.assertTrue(css.startswith(_first_nonempty_line(_text("tokens.css"))))
        self.assertTrue(js.startswith(_first_nonempty_line(_text("ui.js"))))

    def test_standalone_has_the_shared_search_before_classic_mounts(self):
        html = _load_bundle_module().inlined_page()
        definition = html.index("window.SessionSearch = {")
        self.assertLess(definition, html.index("SessionSearch.mount(host,"))
        self.assertNotIn("function openHit", html)
        self.assertNotIn("runDetailSearch", html)

    def test_ui_js_is_one_side_effect_free_iife(self):
        if not os.path.exists(os.path.join(WEB, "ui.js")):
            return  # pre-S2
        src = _text("ui.js")
        stripped = _strip_js_comments(src).strip()
        self.assertIsNotNone(
            re.fullmatch(r"\(function\s*\([^)]*\)\s*\{.*\}\s*\)\s*\(\s*\)\s*;?",
                         stripped, re.S),
            "ui.js must be one (function(){ ... })(); IIFE")
        self.assertRegex(src, r"window\.UI\s*=")


class ContrastTests(unittest.TestCase):
    def test_helpers(self):
        self.assertEqual(normalize_hex("#abc"), "#aabbcc")
        self.assertEqual(normalize_hex("FFF"), "#ffffff")
        self.assertAlmostEqual(relative_luminance("#000000"), 0.0)
        self.assertAlmostEqual(relative_luminance("#ffffff"), 1.0)
        self.assertAlmostEqual(contrast_ratio("#000000", "#ffffff"), 21.0)
        self.assertEqual(pick_foreground("#ffffff"), "#000000")
        self.assertEqual(pick_foreground("#000000"), "#ffffff")
        mixed = color_mix_srgb((1, 0, 0), 50, (0, 0, 1))
        self.assertAlmostEqual(mixed[0], 0.5)
        self.assertAlmostEqual(mixed[2], 0.5)
        over = parse_color("rgba(0,0,0,.5)", (1, 1, 1, 1))
        self.assertAlmostEqual(over[0], 0.5)
        self.assertAlmostEqual(over[3], 1.0)
        tokens = _Tokens({
            "--a": "#ff0000",
            "--b": "#0000ff",
            "--mix": "color-mix(in srgb, var(--a) 50%, var(--b))",
        }, {})
        mixed = tokens.color("--mix", "light")
        self.assertAlmostEqual(mixed[0], 0.5)
        self.assertAlmostEqual(mixed[2], 0.5)

    def test_contrast_floors_and_waivers(self):
        for palette in PALETTES:
            tokens = _tokens(palette)
            for mode in ("light", "dark"):
                for fg, bg, floor in _contrast_pairs(tokens, mode):
                    ratio = _ratio_for(tokens, mode, fg, bg)
                    waiver = CONTRAST_WAIVERS.get((palette, mode, fg, bg))
                    if waiver is None:
                        self.assertGreaterEqual(
                            ratio, floor,
                            "%s %s %s on %s: %.3f < %.1f" % (palette, mode, fg, bg, ratio, floor))
                    else:
                        self.assertGreaterEqual(
                            ratio, waiver - 0.001,
                            "%s %s %s on %s got worse: %.3f < waived %.3f" %
                            (palette, mode, fg, bg, ratio, waiver))

    def test_models_notes_and_buttons_are_readable_on_their_surfaces(self):
        # Screens F4: 12px notes and the buttons beside them, on the grounds the Models panels and dialogs use.
        with open(os.path.join(WEB, "ext_models.css"), encoding="utf-8") as fh:
            note = re.search(r"^\.mixnote \{ color: var\((--[\w-]+)\)", fh.read(), re.M).group(1)
        for palette in PALETTES:
            tokens = _tokens(palette)
            for mode in ("light", "dark"):
                for fg, bg in [(note, "page")] + [(ink, s) for ink in (note, "--text-primary")
                                                  for s in ("--surface-raised", "--surface-sunken", "--surface-overlay")]:
                    self.assertGreaterEqual(_ratio_for(tokens, mode, fg, bg), 4.5, "%s %s %s on %s" % (palette, mode, fg, bg))
        with open(os.path.join(WEB, "ext_models.js"), encoding="utf-8") as fh:
            src = fh.read()
        for label in ("Dismiss all", "Use this from now on", "Dismiss"):
            self.assertIn('button("%s"' % label, src)
        self.assertIn("b = button(btnText)", src)                 # the card actions, Start proxy among them

    def test_models_labels_and_disabled_buttons_are_readable(self):                         # screens 2, N1 and N4
        def ink(name, pattern):
            with open(os.path.join(WEB, name), encoding="utf-8") as fh:
                return re.search(pattern, fh.read()).groups()
        role, = ink("ext_models.css", r"(?m)^\.mixrole \{[^}]*color: var\((--[\w-]+)\)")
        ground, off = ink("ui.css", r"\.ui-button\[data-kind\]:disabled \{\s*background: var\((--[\w-]+)\);[^}]*[^-]color: var\((--[\w-]+)\)")
        for palette in PALETTES:
            tokens = _tokens(palette)
            for mode in ("light", "dark"):
                for fg, bg in ((role, "--surface-raised"), (role, "page"), (off, ground)):
                    self.assertGreaterEqual(_ratio_for(tokens, mode, fg, bg), 4.5, "%s %s %s on %s" % (palette, mode, fg, bg))


class WebSrcTests(unittest.TestCase):
    def test_find_def_locates_a_moved_symbol(self):
        # S4 lifted md (and the other shared widgets) out of app.js.
        filename, source = _websrc.find_def("md")
        self.assertEqual(filename, "shared.js")
        self.assertIn("function md(", source)

    def test_page_js_and_css_are_the_inlined_assets(self):
        self.assertIn("<style>", _websrc.page_html())
        self.assertIn("function", _websrc.page_js())
        self.assertIn("{", _websrc.page_css())


if __name__ == "__main__":
    unittest.main()