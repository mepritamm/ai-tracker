"""Control Room detail regression (UI normalisation, 4578988..dc0ac09).

Runs the REAL assembled page through test_render_smoke's node harness and
probes what the user saw broken:

A/E  the header's Search/Flag/Rename buttons pass their markup as
     ``opts.html = "<span class=crd-ico>..."``; uiButtonHtml dropped it, so
     renderHeader threw on the missing .crd-ico and every icon slot, the state
     pill and every later panel stayed empty -- in every Config icon style.
B    one renderer's throw must not blank the panels after it (per-panel guard).
C    `hidden` must beat a UI primitive's own display (ui-card is flex).
D    the context-history toggle is icon-only; its words are the accessible name.
F    the setup-health banner still renders the server's /api/health rows.
H    index.html's head script has no dead bracket fallbacks for palette/ui.
"""
import json
import os
import re
import unittest

from aitracker import page
from tests import test_render_smoke as rs

_WEB = os.environ.get("AITRACKER_RENDER_SMOKE_WEB_DIR") or page._WEB

# Appended after the bundle: wrap CR.detail.mount/update so the probe runs on
# the real render path and reports through the harness's error channel
# (phase "probe"), which _run_smoke serialises.
_PROBE = r"""
;(function () {
  var STYLE = %(style)s;
  try { if (STYLE && typeof applyIconStyle === "function") applyIconStyle(STYLE, 100); } catch (e) {}
  // F: the banner reads /api/health through fetch; serve a fixed row set.
  var d = window.CR && window.CR.detail;
  if (!d) return;
  var mount = d.mount, update = d.update;
  d.mount = function (root, ctx) {
    // The page ctx gets its icon renderer from ext_cr_boot; give the harness
    // the shared primitive so every icon style is exercised.
    if (ctx && !ctx.icon && window.UI && UI.icon) ctx.icon = function (n) { return UI.icon.html(n); };
    return mount.apply(this, arguments);
  };
  d.update = function (state) {
    var r = update.apply(this, arguments);
    try {
      var node = this._root && this._root._crDetail && this._root._crDetail.node;
      var q = function (s) { return node.querySelector(s); };
      var all = function (s) { return Array.prototype.slice.call(node.querySelectorAll(s)); };
      var tog = q(".ctx-toggle");
      var banner = document.querySelector(".setup-health");
      __rsPush("probe", JSON.stringify({
        icos: all(".crd-header .crd-ico").map(function (e) { return e.innerHTML; }),
        searchBtn: (q('[data-act="toggle-search"]') || {}).innerHTML || "",
        flagBtn: (q('[data-act="toggle-flag"]') || {}).innerHTML || "",
        statePill: (q(".crd-pill-state") || {}).textContent || "",
        ctx: tog ? {aria: tog.getAttribute("aria-label"), title: tog.getAttribute("title"), text: tog.textContent, html: tog.innerHTML} : null,
        banner: banner ? {hidden: !!banner.hidden, text: banner.textContent} : null
      }));
    } catch (e) { __rsPush("probe", "PROBE-FAIL " + e); }
    return r;
  };
})();
"""

_HEALTH = [
    {"id": "service", "ok": None, "title": "Background service",
     "detail": "Not checked yet. Open Config \u2192 Server.", "optional": False,
     "fix": {"kind": "dialog", "target": "Server"}},
    {"id": "hook", "ok": True, "title": "Queued-note hook", "detail": "ok", "optional": False, "fix": None},
]

_FETCH_STUB = (
    "globalThis.fetch = function (u) { return Promise.resolve({ok: true, status: 200, "
    "json: function () { return Promise.resolve(String(u).indexOf('/api/health') === 0 ? %s : {}); }}); };\n"
) % json.dumps(_HEALTH)


def _probe_run(web_dir=_WEB, style=None, extra=None):
    def mutate(bundle):
        if extra:
            bundle = extra(bundle)
        return _FETCH_STUB + bundle + _PROBE % {"style": json.dumps(style)}
    obs = rs._run_smoke(web_dir, _DETAILS[0], True, mutate=mutate)
    probes = [json.loads(p) for p in obs["errors"].get("probe", []) if p.startswith("{")]
    return obs, probes


# M3: the two renderTimelineEntries calls that run from event handlers (filter
# swap, scroll-appended paging) must be guarded by safeRender like the panel
# renders. The probe makes renderTimelineEntries throw and drives each handler.
_TIMELINE_FETCH = (
    "globalThis.fetch = function (u) {"
    "  var s = String(u);"
    "  if (s.indexOf('/api/narration') === 0) {"
    "    var resp = {ok: true, json: function () { return {total: 5, items: []}; }};"
    "    return { then: function (cb) {"
    "      var v = cb(resp);"
    "      return { then: function (cb2) { cb2(v); return { catch: function () {} }; } };"
    "    } };"
    "  }"
    "  return Promise.resolve({ok: true, status: 200, json: function () {"
    "    return Promise.resolve(s.indexOf('/api/health') === 0 ? %s : {});"
    "  }});"
    "};\n"
) % json.dumps(_HEALTH)

_TIMELINE_PROBE = r"""
;(function () {
  var d = window.CR && window.CR.detail;
  if (!d) return;
  var update = d.update;
  d.update = function (state) {
    var r = update.apply(this, arguments);
    try {
      var root = this._root;
      var node = root && root._crDetail && root._crDetail.node;
      var ui = root && root._crDetail && root._crDetail.ui;
      if (!node || !ui) { __rsPush("probe", "no detail"); return r; }
      window.__TL_THROW__ = true;
      var out = {mode: %(mode)s, target: false, threw: null, body: null};
      try {
        if (%(mode)s === "filter") {
          var btn = node.querySelector('[data-act="timeline-filter"]');
          out.target = !!btn;
          if (btn) btn.click();
        } else {
          ui.narrAcc = { sid: ui.sid, items: [], total: 5, loading: false,
                         exhausted: false, error: null };
          var sc = node.querySelector(".crd-timeline-scroll");
          out.target = !!sc;
          if (sc) sc.dispatchEvent({type: "scroll", bubbles: false});
        }
      } catch (e) { out.threw = String((e && e.message) || e); }
      var panel = node.querySelector(".crd-timeline-panel");
      var body = panel && panel.querySelector(".crd-panel-body");
      out.body = body ? body.textContent : null;
      __rsPush("probe", JSON.stringify(out));
    } catch (e) { __rsPush("probe", "PROBE-FAIL " + e); }
    return r;
  };
})();
"""


def _probe_timeline_guard(mode):
    target = "function renderTimelineEntries(scrollEl, ui, session, force, ctx, opts) {"

    def mutate(bundle):
        if target not in bundle:
            raise AssertionError("mutation target not found: " + target)
        bundle = bundle.replace(
            target,
            target + " if (window.__TL_THROW__) throw new Error('injected timeline failure');",
            1)
        return _TIMELINE_FETCH + bundle + _TIMELINE_PROBE % {"mode": json.dumps(mode)}

    obs = rs._run_smoke(_WEB, _DETAILS[0], True, mutate=mutate)
    probes = [json.loads(p) for p in obs["errors"].get("probe", []) if p.startswith("{")]
    return obs, probes


_DETAILS = []


def setUpModule():
    if rs._HAS_NODE:
        _DETAILS.append(rs._fixture_details())


def _read(name):
    with open(os.path.join(_WEB, name), encoding="utf-8") as fh:
        return fh.read()


@unittest.skipUnless(rs._HAS_NODE, "node not on PATH")
class TestHeaderIconsAndChips(unittest.TestCase):
    """A + E: every header icon slot and the state pill fill, in all 3 styles."""

    def test_header_icons_render_in_every_icon_style(self):
        for style in ("icons", "emoji", "text"):
            obs, probes = _probe_run(style=style)
            errs = obs["errors"].get("heartbeat:claude", [])
            self.assertEqual(errs, [], "%s: render threw:\n%s" % (style, "\n".join(errs)))
            self.assertTrue(probes, "%s: probe never ran" % style)
            p = probes[0]
            self.assertGreaterEqual(len(p["icos"]), 4, "%s: header .crd-ico slots missing: %r" % (style, p["icos"]))
            self.assertTrue(all(h.strip() for h in p["icos"]), "%s: empty header icon slot: %r" % (style, p["icos"]))
            for btn in ("searchBtn", "flagBtn"):
                self.assertIn("crd-ico", p[btn], "%s: %s lost its icon markup" % (style, btn))
            self.assertTrue(p["statePill"].strip(), "%s: state pill empty" % style)
            if style != "icons":
                self.assertTrue(any("ico-glyph" in h for h in p["icos"]),
                                "%s: icon style not applied to header icons" % style)


@unittest.skipUnless(rs._HAS_NODE, "node not on PATH")
class TestPanelIsolation(unittest.TestCase):
    """B: a renderHeader throw must not blank the panels after it."""

    def test_header_throw_leaves_later_panels_and_one_progress_panel(self):
        target = "function renderHeader(node, ctx, session, nowSec) {"

        def boom(bundle):
            self.assertIn(target, bundle)
            return bundle.replace(target, target + " throw new Error('injected header failure');", 1)

        obs, _ = _probe_run(extra=boom)
        errs = obs["errors"].get("heartbeat:claude", [])
        self.assertTrue(any("injected header failure" in e for e in errs), "the header throw was not logged")
        self.assertFalse(any(e.startswith("UNCAUGHT") for e in errs),
                         "the header throw escaped renderUpdate:\n" + "\n".join(errs))
        cr = obs["providers"]["claude"]["cr"]["heartbeat"]
        self.assertIn("feature.py", cr["files"], "files panel blanked by a header throw")
        self.assertIn("pytest", cr["commands"], "commands panel blanked by a header throw")
        self.assertGreater(cr["timelineRows"], 0, "timeline blanked by a header throw")
        self.assertIn("Goal", cr["summary"])
        self.assertNotEqual(cr["hbHidden"], cr["spineHidden"], "both/neither progress panel visible")


@unittest.skipUnless(rs._HAS_NODE, "node not on PATH")
class TestTimelineHandlerGuard(unittest.TestCase):
    """M3: filter-swap and scroll-paging timeline renders are safeRender-guarded."""

    def _assert_guarded(self, mode):
        obs, probes = _probe_timeline_guard(mode)
        self.assertTrue(probes, "%s: probe never ran" % mode)
        p = probes[0]
        self.assertTrue(p["target"], "%s: handler trigger target missing" % mode)
        self.assertIsNone(p["threw"], "%s: timeline render escaped: %s" % (mode, p["threw"]))
        self.assertIn("Couldn't render timeline", p["body"] or "",
                      "%s: inline notice not painted" % mode)
        self.assertIn("injected timeline failure", p["body"] or "")
        errs = obs["errors"].get("heartbeat:claude", [])
        self.assertFalse(any(e.startswith("UNCAUGHT") for e in errs),
                         "%s: uncaught handler error:\n%s" % (mode, "\n".join(errs)))
        self.assertTrue(any("injected timeline failure" in e for e in errs),
                        "%s: safeRender did not log the throw" % mode)

    def test_filter_swap_timeline_render_is_guarded(self):
        self._assert_guarded("filter")

    def test_scroll_paging_timeline_render_is_guarded(self):
        self._assert_guarded("scroll")


class TestHiddenBeatsPrimitives(unittest.TestCase):
    """C: one base rule makes `hidden` win over every ui-* primitive's display."""

    def test_ui_css_hidden_rule_covers_primitives(self):
        css = _read("ui.css")
        m = re.search(r'([^{}]*\[hidden\][^{}]*)\{\s*display\s*:\s*none\s*!important\s*;?\s*\}', css)
        self.assertIsNotNone(m, "ui.css has no `[hidden]{display:none!important}` base rule")
        sel = m.group(1)
        self.assertTrue('[class^="ui-"]' in sel and '[class*=" ui-"]' in sel,
                        "the [hidden] rule does not cover ui-* primitives: %r" % sel)
        # It must come after .ui-card's display:flex or be !important (it is).
        self.assertIn(".ui-card", css)


class TestImagesPanelLayout(unittest.TestCase):
    """M2: .crd-images is a bare .ui-card, so its label must not be flex-centred."""

    def test_images_card_is_block_not_flex(self):
        css = _read("ext_cr_detail.css")
        m = re.search(r"\.cr \.crd-images[^{]*\{[^}]*display\s*:\s*block", css)
        self.assertIsNotNone(
            m, ".cr .crd-images{display:block} missing — the Images (N) "
               "toggle would centre under .ui-card's display:flex")


@unittest.skipUnless(rs._HAS_NODE, "node not on PATH")
class TestContextToggleAndBanner(unittest.TestCase):
    """D: icon-only context toggle; F: the health banner renders server rows."""

    @classmethod
    def setUpClass(cls):
        cls.obs, cls.probes = _probe_run()

    def test_context_toggle_is_icon_only(self):
        p = self.probes[0]
        self.assertIsNotNone(p["ctx"], "fixture produced no context-history toggle")
        self.assertEqual(p["ctx"]["aria"], "Context history data")
        # M1: tests.test_ui_modules' title= ratchet (shared.js baseline 15)
        # refuses a native title here, so the accessible name stays on
        # aria-label alone — no hover-hint regression for the ratchet to catch.
        self.assertIsNone(p["ctx"]["title"])
        self.assertNotIn("Context history data", p["ctx"]["text"])
        self.assertRegex(p["ctx"]["html"], r"<svg|ico-glyph", "toggle has no icon")

    def test_health_banner_shows_server_rows(self):
        p = self.probes[0]
        self.assertIsNotNone(p["banner"], "setup-health banner never mounted")
        self.assertFalse(p["banner"]["hidden"])
        self.assertIn("Background service: Not checked yet", p["banner"]["text"])
        self.assertNotIn("Queued-note hook", p["banner"]["text"], "an ok row leaked into the banner")


class TestHeadScript(unittest.TestCase):
    """H: no dead bracket fallbacks that re-read the same key as getItem()."""

    def test_no_bracket_reads_of_palette_or_ui(self):
        html = _read("index.html")
        # tracker.palette keeps the getItem() read; tracker.ui is no longer read
        # pre-paint (the view is server-owned config.UI_VIEW, baked into data-view).
        self.assertNotIn("localStorage['tracker.palette']", html)
        self.assertNotIn('localStorage["tracker.palette"]', html)
        self.assertIn("localStorage.getItem('tracker.palette')", html)
        self.assertNotIn("tracker.ui", html)
        self.assertIn("localStorage.theme", html, "the real legacy theme fallback must stay")


if __name__ == "__main__":
    unittest.main()
