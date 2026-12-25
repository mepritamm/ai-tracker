"""Control-room leg of the Plan view (branch plan-view).

The panel is a second CONSUMER of the server's `plan` shape, never a second
implementation: the registry entry, the per-poll render call, the server-owned
status label, the full markdown body, the revision strip and the Resume split
are all pinned here.

Source tests read the real assembled page. The Node test extracts the shipped
`renderAgentPlan` (and its two small helpers) from that same page and drives it
with a minimal DOM, so the behaviour -- awaiting tint, flag, scroll memory,
revision/wide handlers, shared Resume -- is exercised, not just grepped.
"""
import os
import re
import shutil
import sys
import unittest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_TESTS_DIR)
_HAS_NODE = shutil.which("node") is not None



def _read(name):
    from tests import _websrc
    return _websrc.read(name)


def _bundle():
    from tests import _websrc
    html = _websrc.page_html()
    scripts = re.findall(r"<script[^>]*>(.*?)</script>", html, re.S)
    return scripts[-1]


def _extract_function(source, name):
    m = re.search(r"function\s+" + re.escape(name) + r"\s*\([^)]*\)\s*\{", source)
    if not m:
        raise AssertionError("function %s() not found in the real bundle" % name)
    brace_start = source.index("{", m.start())
    depth = 0
    for i in range(brace_start, len(source)):
        c = source[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return source[m.start():i + 1]
    raise AssertionError("unterminated function %s()" % name)


class ControlRoomPlanSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.detail = _read("ext_cr_detail.js")
        cls.css = _read("ext_cr_detail.css")
        cls.app = _read("app.js")
        cls.board = _read("ext_cr_board.js")
        cls.board_css = _read("ext_cr_board.css")
        cls.render = _extract_function(cls.detail, "renderAgentPlan")
        cls.chip = _extract_function(cls.detail, "agentPlanStatusChip")
        cls.body = _extract_function(cls.detail, "agentPlanBodyHtml")

    def test_registry_has_agentplan_after_decisions_and_notes_keeps_its_id(self):
        m = re.search(r"var STATE_PANELS = \[(.*?)\n  \];", self.detail, re.S)
        self.assertIsNotNone(m, "STATE_PANELS not found")
        block = m.group(1)
        self.assertIn('["agentplan", "Plan for review"]', block)
        self.assertIn('["plan", "Notes"]', block)
        self.assertLess(block.index('["decisions"'), block.index('["agentplan"'))
        self.assertLess(block.index('["agentplan"'), block.index('["prs"'))
        # The notes panel id is the saved-layout key: only its label changes.
        self.assertIn('["plan", "Notes"]', block)
        self.assertNotIn("plan on the go", self.detail.lower())

    def test_main_render_pass_paints_the_panel_with_the_live_session(self):
        self.assertRegex(
            self.detail,
            r'run\("agent plan", function \(\) \{ renderAgentPlan\(ui\.panels\.agentplan, ctx, session, ui, nowSec\); \}, ui\.panels\.agentplan\)',
        )

    def test_panel_uses_server_fields_and_shared_renderers(self):
        src = self.render
        for needle in (
            "session.plan", "plan.status_label", "plan.edited_outside",
            "plan.edited_outside_at", "plan.revisions", "agentPlanBodyHtml",
            "crd-plan-body", "pv.renderRevisions", "ExtLaunch.resumeHandlers",
            "pv.openWide", 'owner: "agentplan"', "termSplitSnapshot",
            "termSplitRestore", "PlanView.resumeFallback", "fmtClock",
        ):
            self.assertIn(needle, src, needle)
        # The body is the classic card's block renderer, not a second markdown
        # implementation in the control room.
        self.assertIn("mdBlock", self.body)
        self.assertIn("mdHtml(ctx, text)", self.body)  # fallback only
        # The status chip text is the server's; the panel never owns a label.
        for label in ("Awaiting your review", "You replied", "Being built"):
            self.assertNotIn(label, src)

    def test_status_chip_is_server_owned(self):
        self.assertIn("plan.status_label", self.chip)
        self.assertIn("data-status", self.chip)
        self.assertNotIn("Awaiting your review", self.chip)

    def test_plan_view_namespace_exports_the_shared_helpers(self):
        self.assertIn("var PlanView = {", self.app)
        self.assertIn("window.PlanView = PlanView", self.app)
        for name in ("renderRevisions", "openWide", "closeWideFor", "resumeFallback"):
            self.assertIn(name + ":", self.app)

    def test_wide_dialog_reuses_the_classic_one_with_an_explicit_source(self):
        wide = _extract_function(self.app, "openPlanWide")
        self.assertIn("src.plan", wide)
        self.assertIn("src.sid", wide)
        self.assertIn("src.owner", wide)
        self.assertIn("rev==null?0:parseInt(rev,10)", wide)
        self.assertIn("planFetchRevision(sid,n,plan.updated_at,planWide.raw)", wide)
        fetch_src = _extract_function(self.app, "planFetchRevision")
        self.assertIn("raw", fetch_src)
        self.assertIn("fetch(url)", fetch_src)
        self.assertIn("sessJSON(url)", fetch_src)
        close_for = _extract_function(self.app, "closePlanWideFor")
        self.assertIn("planWide.owner===owner", close_for)
        revs = _extract_function(self.app, "planRenderRevisions")
        self.assertIn("opts.el", revs)
        self.assertIn("opts.onPick", revs)
        self.assertIn("openPlanWide(r.n)", revs)  # classic caller unchanged

    def test_notes_rename_is_complete_in_web(self):
        from tests import _websrc
        for name in os.listdir(_websrc.WEB):
            if name.endswith((".js", ".css", ".html")):
                self.assertNotIn("plan on the go", _websrc.read(name).lower(), name)

    def test_board_tint_and_css_are_present(self):
        # Done by the classic leg; this leg must not regress it.
        self.assertIn("cr-tile--plan-awaiting", self.board)
        self.assertRegex(self.board_css, r"\.tracker-next \.cr-tile--plan-awaiting\s*\{[^}]*--state-awaiting")

    def test_panel_css_has_the_reading_measure(self):
        self.assertRegex(self.css, r"\.cr \.crd-plan-bar\s*\{")
        self.assertRegex(self.css,
                         r'\.cr \.crd-panel\[data-panel="agentplan"\] \.plan-body\s*\{[^}]*max-height')
        self.assertRegex(self.css, r"\.cr \.crd-plan-revs\s*\{")


@unittest.skipUnless(_HAS_NODE, "node not available")
class ControlRoomPlanRenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = _bundle()

    def _driver(self, plan, plan2=None, sid="s1"):
        render_src = _extract_function(self.bundle, "renderAgentPlan")
        chip_src = _extract_function(self.bundle, "agentPlanStatusChip")
        body_src = _extract_function(self.bundle, "agentPlanBodyHtml")
        return r"""
var calls = { revisions: [], wide: [], closed: [], splits: [] };
function esc(s){ return String(s == null ? "" : s).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;"); }
function qs(root, sel){ return (root && root._q && root._q[sel]) || null; }
function setPanelBody(wrap, html){ wrap._html = html; }
function setPanelCount(wrap, t){ wrap._count = t; }
function emptyHtml(title, body){ return "<EMPTY>" + esc(title) + "|" + esc(body) + "</EMPTY>"; }
function mdHtml(ctx, text){ return "<MDH>" + esc(text) + "</MDH>"; }
function mdBlock(text){ return "<MD len=" + String(text).length + "></MD>"; }
function uiButtonHtml(label, opts){ return '<button type="button" class="' + ((opts && opts.class) || "") + '">' + esc(label) + '</button>'; }
function ico(){ return "<i>"; }
function ago(){ return "4m ago"; }
function fmtClock(){ return "11:02"; }
function termResumable(){ return true; }
function termExtAllowed(){ return true; }
function termExtProbe(){ return { then: function (f) { f(true); } }; }
function trackerIsLocal(){ return true; }
function termSplitSnapshot(){ return null; }
function termSplitRestore(){}
function termSplit(o){ var s = { key: o.key, cls: o.primaryCls }; calls.splits.push(s); return s; }
function termSplitSet(s, state){ s.state = state; }
function termSplitOn(s, h){ s.handlers = h; }
function planResumeFallback(sid){ return { fallback: sid }; }
var window = {
  ExtLaunch: { resumeHandlers: function (sid) { return { resume: "resume:" + sid }; } },
  PlanView: {
    renderRevisions: function (plan, sid, now, opts) { calls.revisions.push({ plan: plan, sid: sid, now: now, opts: opts }); },
    openWide: function (rev, src) { calls.wide.push({ rev: rev, src: src }); },
    closeWideFor: function (owner) { calls.closed.push(owner); },
    resumeFallback: planResumeFallback
  }
};
function makeWrap(){
  return {
    _q: {
      ".crd-plan-body": { scrollTop: 0, onscroll: null },
      ".crd-plan-revs": {},
      ".crd-plan-resume": { textContent: "", appendChild: function (c) { this.child = c; } },
      ".crd-plan-wide": { onclick: null }
    },
    _classes: {},
    classList: {
      toggle: function (c, on) { this._o[c] = !!on; },
      remove: function (c) { delete this._o[c]; },
      _o: {}
    }
  };
}
%(chip)s
%(body)s
%(render)s
var plan = %(plan)s;
var plan2 = %(plan2)s;
var wrap = makeWrap();
var ui = { sid: %(sid)s };
var session = { id: %(sid)s, plan: plan };
renderAgentPlan(wrap, {}, session, ui, 2000);
var wideBtn = wrap._q[".crd-plan-wide"];
var revHost = wrap._q[".crd-plan-revs"];
var revCall = calls.revisions[0];
var split = calls.splits[0];
// Second poll: same plan must not rebuild, and the reader's scroll is kept.
wrap._q[".crd-plan-body"].scrollTop = 41;
renderAgentPlan(wrap, {}, session, ui, 2000);
var sameSigRebuilds = calls.revisions.length;
// A changed body rebuilds and starts at the top again.
wrap._q[".crd-plan-body"].scrollTop = 41;
var session2 = { id: %(sid)s, plan: plan2 };
renderAgentPlan(wrap, {}, session2, ui, 2000);
var out = {
  html: wrap._html,
  count: wrap._count,
  tint: !!wrap.classList._o["crd-tint-awaiting"],
  splitKey: split ? split.key : null,
  splitHandlers: split ? split.handlers : null,
  revSid: revCall ? revCall.sid : null,
  revHostSame: !!(revCall && revCall.opts && revCall.opts.el === revHost),
  sameSigRebuilds: sameSigRebuilds,
  afterChangeTop: wrap._q[".crd-plan-body"].scrollTop,
  wideRev: null,
  wideSrc: null
};
if (revCall && revCall.opts && typeof revCall.opts.onPick === "function") {
  revCall.opts.onPick(2);
  out.wideRev = calls.wide[0] && calls.wide[0].rev;
  out.wideSrc = calls.wide[0] && calls.wide[0].src;
}
if (wideBtn && typeof wideBtn.onclick === "function") {
  wideBtn.onclick({ stopPropagation: function () {} });
}
out.readWideRev = calls.wide[1] && calls.wide[1].rev;
out.readWideOwner = calls.wide[1] && calls.wide[1].src && calls.wide[1].src.owner;
console.log("===CR_PLAN===" + JSON.stringify(out));
""" % {
            "chip": chip_src,
            "body": body_src,
            "render": render_src,
            "plan": __import__("json").dumps(plan),
            "plan2": __import__("json").dumps(plan2 if plan2 is not None else plan),
            "sid": __import__("json").dumps(sid),
        }

    def _run(self, plan, plan2=None, sid="s1"):
        js = self._driver(plan, plan2, sid)
        with self._tmp() as path:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(js)
            import subprocess
            proc = subprocess.run(["node", path], capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            raise AssertionError("node failed\n%s\n%s" % (proc.stdout[-3000:], proc.stderr[-3000:]))
        marker = "===CR_PLAN==="
        i = proc.stdout.find(marker)
        if i < 0:
            raise AssertionError("marker missing\n" + proc.stdout[-3000:])
        import json
        return json.loads(proc.stdout[i + len(marker):].strip().splitlines()[0])

    class _tmp:
        def __enter__(self):
            import tempfile
            self.d = tempfile.mkdtemp(prefix="cr-plan-")
            return os.path.join(self.d, "driver.js")

        def __exit__(self, *a):
            import shutil as _sh
            _sh.rmtree(self.d, ignore_errors=True)

    def _plan(self, **kw):
        p = {
            "path": "/p/s1-drafts/plan-for-review.md",
            "kind": "draft",
            "title": "Demo plan",
            "body": "# Demo plan\n\n- read the plan\n",
            "truncated": False,
            "updated_at": 1000,
            "status": "awaiting",
            "status_label": "Awaiting your review",
            "revisions": [
                {"n": 1, "t": "2026-06-22T09:00:00Z", "tool": "Write", "by": "session",
                 "agent": None, "added": 6, "removed": 0, "has_body": True},
                {"n": 2, "t": "2026-06-22T10:00:00Z", "tool": "Edit", "by": "session",
                 "agent": None, "added": 1, "removed": 1, "has_body": True},
            ],
            "edited_outside": True,
            "edited_outside_at": 1000,
        }
        p.update(kw)
        return p

    def test_awaiting_panel_renders_body_flag_revisions_and_shared_resume(self):
        out = self._run(self._plan())
        self.assertTrue(out["tint"])
        self.assertEqual(out["count"], "v2")
        self.assertIn("planchip awaiting", out["html"])
        self.assertIn('data-status="awaiting"', out["html"])
        self.assertIn("Awaiting your review", out["html"])
        self.assertIn("edited outside the session (11:02) — the file on disk wins", out["html"])
        self.assertIn("<MD len=", out["html"])
        self.assertNotIn("# Demo plan", out["html"])  # the body went through mdBlock, not raw text
        self.assertNotIn("- read the plan", out["html"])
        self.assertEqual(out["splitKey"], "agentplan:s1")
        self.assertEqual(out["splitHandlers"], {"resume": "resume:s1"})
        self.assertEqual(out["revSid"], "s1")
        self.assertTrue(out["revHostSame"])
        self.assertEqual(out["sameSigRebuilds"], 1)  # no rebuild on an identical poll
        self.assertEqual(out["wideRev"], 2)
        self.assertEqual(out["wideSrc"], {"sid": "s1", "plan": self._plan(), "owner": "agentplan"})
        self.assertIsNone(out["readWideRev"])
        self.assertEqual(out["readWideOwner"], "agentplan")

    def test_changed_body_rebuilds_and_starts_at_the_top(self):
        p1 = self._plan()
        p2 = self._plan(body="# Demo plan\n\n- read the plan\n- new line\n", updated_at=1001)
        out = self._run(p1, p2)
        self.assertEqual(out["afterChangeTop"], 0)

    def test_no_plan_is_an_honest_empty_panel_without_resume(self):
        out = self._run(None)
        self.assertFalse(out["tint"])
        self.assertIn("No plan for this session", out["html"])
        self.assertEqual(out["count"], "")
        self.assertIsNone(out["splitKey"])

    def test_replied_and_building_chips_use_the_server_label(self):
        for status, label in (("replied", "You replied"), ("building", "Being built")):
            out = self._run(self._plan(status=status, status_label=label))
            self.assertIn("planchip " + status, out["html"])
            self.assertIn(label, out["html"])
            self.assertFalse(out["tint"])


if __name__ == "__main__":
    unittest.main()