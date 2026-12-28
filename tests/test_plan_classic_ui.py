"""Focused tests for the classic Plan card and the shared Resume handlers.

The Plan UI is deliberately a thin renderer over server-owned fields: the
server owns status/status_label/title/revisions, and the SPA must not invent a
status label or a second Resume route. These tests pin that contract at the
source seam (tests/_websrc.py), plus one node-level check that the shared
handler map still exposes the four actions the split button expects.

AITRACKER_WEB_DIR can point the source assertions at a baseline web tree; the
smoke test has its own AITRACKER_RENDER_SMOKE_WEB_DIR. Both are used to prove
these tests go red on the pre-UI files.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from tests import _websrc

_HAS_NODE = shutil.which("node") is not None


def _run_node(source, timeout=30):
    with tempfile.TemporaryDirectory(prefix="plan-ui-node-") as d:
        path = os.path.join(d, "harness.js")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(source)
        proc = subprocess.run(["node", path], capture_output=True, text=True, timeout=timeout)
    return proc.returncode, proc.stdout, proc.stderr


def _marker(stdout, marker):
    i = stdout.find(marker)
    if i < 0:
        raise AssertionError("marker %r missing from node output:\n%s" % (marker, stdout[-4000:]))
    return json.loads(stdout[i + len(marker):].strip().splitlines()[0])


class ExtLaunchSharedHandlerTests(unittest.TestCase):
    """ext_launch.js owns the one handler set; both classic split buttons use it."""

    def test_handlers_are_defined_once_in_ext_launch_and_exported(self):
        filename, source = _websrc.find_def("resumeHandlers")
        self.assertEqual(filename, "ext_launch.js")
        self.assertRegex(source, r"^function\s+resumeHandlers\(sid\)")
        ext = _websrc.read("ext_launch.js")
        self.assertEqual(len(re.findall(r"function\s+resumeHandlers\s*\(", ext)), 1)
        self.assertIn("window.ExtLaunch = {", ext)
        self.assertIn("resumeHandlers: resumeHandlers", ext)

    def test_classic_pane_and_plan_card_use_the_same_handlers(self):
        ext = _websrc.read("ext_launch.js")
        self.assertIn("termSplitOn(split, resumeHandlers(cur))", ext)
        plan_resume = _websrc.find_def("renderPlanResume")[1]
        self.assertIn('key:"plan:"+sid', plan_resume)
        self.assertIn('termSplitSnapshot("plan:")', plan_resume)
        self.assertIn("termSplitRestore(snap)", plan_resume)
        self.assertIn("window.ExtLaunch.resumeHandlers(sid)", plan_resume)
        self.assertIn("termSplitOn(split, window.ExtLaunch.resumeHandlers(sid))", plan_resume)

    @unittest.skipUnless(_HAS_NODE, "node not available")
    def test_handler_map_has_all_four_actions_and_reuses_existing_routes(self):
        handlers = _websrc.find_def("resumeHandlers")[1]
        open_term = _websrc.find_def("openTerm")[1]
        harness = r"""
var window = globalThis;
var calls = [];
var cur = "sid-1";
var lastD;
window.ExtVT = { open: function () { calls.push(["open"].concat([].slice.call(arguments))); } };
function termResumable(id) { return id === "sid-1"; }
function isClaudeId(sid) { return termResumable(sid); }
function alert(m) { throw new Error("alert: " + m); }
function toast() {}
function termExtDeny() {}
function render() {}
function post(payload) {
  calls.push(["post", payload]);
  return Promise.resolve({status: 200, ok: true, json: function () { return Promise.resolve({}); }});
}
""" + open_term + "\n" + handlers + r"""
var h = resumeHandlers("sid-1");
var out = {keys: Object.keys(h).sort()};
h.resume();
h.resumeOn();
h.open();
Promise.resolve(h.external()).then(function () {
  out.calls = calls;
  console.log("===PLAN_HANDLERS===" + JSON.stringify(out));
});
"""
        rc, stdout, stderr = _run_node(harness)
        self.assertEqual(rc, 0, stderr[-4000:] + stdout[-4000:])
        out = _marker(stdout, "===PLAN_HANDLERS===")
        self.assertEqual(out["keys"], ["external", "open", "resume", "resumeOn"])
        self.assertIn(["open", "sid-1", "resume"], out["calls"])
        self.assertIn(["open", "sid-1", "resume", True], out["calls"])
        self.assertIn(["open", "sid-1", "cwd"], out["calls"])
        posts = [c[1] for c in out["calls"] if c[0] == "post"]
        self.assertEqual(posts, [{"session": "sid-1", "mode": "resume"}])

    def test_no_new_resume_api_route_string(self):
        for name in ("app.js", "ext_launch.js"):
            src = _websrc.read(name)
            for match in re.finditer(r"[\"'`](\/api\/[^\"'`\s]*)", src):
                self.assertNotIn("resume", match.group(1).lower(),
                                 "%s grew a resume API route: %s" % (name, match.group(1)))
        # The external action still goes through the existing term-open route.
        self.assertIn('fetch("/api/term/open"', _websrc.read("ext_launch.js"))


class ClassicPlanCardTests(unittest.TestCase):
    def test_status_label_is_server_owned_and_not_hard_coded(self):
        status = _websrc.find_def("planSetStatus")[1]
        self.assertIn("PlanReader.statusChip(plan)", status)
        # The chip is the shared reader's UI.chip, labelled with status_label only.
        shared = _websrc.read("shared.js")
        chip = shared[shared.index("  function statusChip(plan){"):shared.index("  function revWho(r){")]
        self.assertIn("plan.status_label", chip)
        self.assertIn("UI.chip(label,", chip)
        self.assertNotIn("style", chip)
        card = _websrc.find_def("renderPlanCard")[1]
        self.assertIn("planSetStatus(plan)", card)
        for label in ("Awaiting your review", "You replied", "Being built"):
            self.assertNotIn(label, status)
            self.assertNotIn(label, card)

    def test_full_markdown_body_without_a_clamp(self):
        card = _websrc.find_def("renderPlanCard")[1]
        self.assertIn('const text=plan.body==null?"":String(plan.body);', card)
        self.assertIn("bodyEl.innerHTML=mdBlock(text)", card)
        for clamp in ("line-clamp", "max-height", ".slice(", ".substring(", "split(\"\\n\").slice"):
            self.assertNotIn(clamp, card)

    def test_plan_badge_uses_the_server_row_with_inline_svg_and_unread_dot(self):
        badge = _websrc.find_def("planBadge")[1]
        self.assertIn('p.status==="awaiting"', badge)
        # The sprite clipboard (ico, never an emoji) with an accessible name.
        self.assertIn('ico("clipboard")', badge)
        self.assertIn('role="img" aria-label="Plan for review', badge)
        self.assertNotIn("title=", badge)
        self.assertIn("p.unread", badge)
        self.assertIn('class="dot ui-dot"', badge)
        self.assertIn("<symbol id=i-clipboard ", _websrc.read("index.html"))
        row = _websrc.find_def("sessionRow")[1]
        self.assertIn("planBadge(s.plan)", row)

    def test_now_jump_map_targets_the_plan_card(self):
        now = _websrc.find_def("openNow")[1]
        self.assertIn('plan:"card_plan"', now)

    def test_edited_outside_flag_uses_server_fields(self):
        flag = _websrc.find_def("planSetFlag")[1]
        self.assertIn("!!(plan.edited_outside||plan.file_missing)", flag)
        self.assertIn("plan.edited_outside_at", flag)
        card = _websrc.find_def("renderPlanCard")[1]
        self.assertIn("planSetFlag(plan)", card)

    def test_revision_timeline_and_diff_fetch(self):
        card = _websrc.find_def("renderPlanCard")[1]
        self.assertIn('PlanReader.renderRevisions(plan,sid,now,{el:$("planrevs"),onPick:n=>openPlanWide(n)})', card)
        revs = _websrc.find_def("revList")[1]
        self.assertIn("plan.revisions", revs)
        fetch = _websrc.find_def("fetchRevision")
        self.assertEqual(fetch[0], "shared.js")
        self.assertIn('"/api/plan?id="', fetch[1])
        self.assertIn('"&rev="', fetch[1])

    def test_read_wide_defaults_to_the_current_file(self):
        wide = _websrc.find_def("openWide")[1]
        self.assertIn("rev==null?0:parseInt(rev,10)", wide)
        self.assertNotIn("revs.length?revs[revs.length-1].n:0", wide)
        classic = _websrc.find_def("openPlanWide")[1]
        self.assertIn("PlanReader.openWide(rev,", classic)

    def test_placement_toggles_between_full_width_and_after_todos(self):
        card = _websrc.find_def("renderPlanCard")[1]
        self.assertIn("statecol.parentNode.insertBefore(card,statecol)", card)
        self.assertIn('card.classList.add("span2")', card)
        self.assertIn("statecol.insertBefore(card,todos.nextSibling)", card)
        self.assertIn('card.classList.remove("span2")', card)
        self.assertIn('plan.status==="awaiting"', card)

    def test_artifacts_section_sits_under_the_plan(self):
        card = _websrc.find_def("renderPlanCard")[1]
        self.assertIn("planArtifactsPaint(sid,now)", card)
        paint = _websrc.find_def("planArtifactsPaint")[1]
        self.assertIn("lastData.artifacts", paint)
        self.assertIn('$("planarts")', paint)
        self.assertIn("PlanReader.artifactList(arts,", paint)
        self.assertIn("host.hidden=!node", paint)
        # No plan card is shown when there is no plan, and the section is
        # cleared with it.
        self.assertIn("arts.hidden=true;arts.innerHTML=\"\";arts._artsSig=\"\"", card)
        html = _websrc.read("index.html")
        self.assertIn("id=planarts", html)
        self.assertLess(html.index("id=plandiff"), html.index("id=planarts"))
        self.assertLess(html.index("id=planarts"), html.index("class=planfile"))

    def test_artifact_list_is_shared_token_only_and_accessible(self):
        shared = _websrc.read("shared.js")
        start = shared.index("function artifactList(list,opts){")
        art = shared[start:shared.index("return host;", start)]
        self.assertIn('"Artifacts ("+list.length+")"', art)
        self.assertIn('target:"_blank"', art)
        self.assertIn('rel:"noopener"', art)
        self.assertIn('aria-label","Copy link"', art)
        self.assertNotIn("title:", art)
        # A blank artifact title falls back to its slug (the server can send "").
        self.assertIn('String(title).trim() === ""', art)
        self.assertIn("title = a.slug || a.url", art)
        # Both views render it, so its styles are the Shared module's.
        css = _websrc.read("shared.css")
        self.assertIn(".plan-arts{", css)
        self.assertIn(".plan-art-title{", css)
        self.assertIn("var(--surface-artifact)", css)
        self.assertIn("var(--text-artifact)", css)
        self.assertNotRegex(_websrc.read("app.css"), r"\.plan-arts\s*\{")


class PlanHostTests(unittest.TestCase):
    def test_index_has_the_card_and_required_ids(self):
        html = _websrc.read("index.html")
        ids = ("card_plan", "planst", "planres", "planwide", "planflag", "plantitle",
               "planbody", "planrevs", "plandiff", "planpath")
        for ident in ids:
            self.assertRegex(html, r"\bid=" + re.escape(ident) + r"\b", ident)
        self.assertIn("<symbol id=i-copy ", html)
        self.assertNotIn("plan on the go", html.lower())
        self.assertLess(html.index("id=ext_vt"), html.index("id=card_plan"))
        self.assertLess(html.index("id=card_plan"), html.index("class=statecol"))

    def test_css_has_plan_body_and_wide_dialog_rules(self):
        # Both views render the reader, so its styles are the Shared module's.
        css = _websrc.read("shared.css")
        self.assertRegex(css, r"\.plan-body\s*\{")
        self.assertRegex(css, r"\.plan-wide\s*\{")
        self.assertRegex(css, r"\.planrevs\[hidden\]")
        self.assertNotRegex(_websrc.read("app.css"), r"\.plan-body\s*\{")

    def test_revision_chip_hover_help_is_ui_tooltip(self):
        revs = _websrc.find_def("renderRevisions")[1]
        self.assertIn("UI.tooltip(chip,", revs)
        self.assertNotIn("title:", revs)

    def test_controls_are_primitives_with_accessible_names(self):
        html = _websrc.read("index.html")
        # The visible "Read wide" label is the accessible name (no aria-label that
        # would hide it from speech input, no title=).
        self.assertRegex(html, r'class="ui-btn ui-button planwide-btn" data-kind=outline data-size=sm '
                               r'id=planwide><span class=ui-btn__label>Read wide</span></button>')
        self.assertRegex(html, r"id=planrevs role=group aria-label=\"Plan revisions\" hidden")
        wide = _websrc.find_def("ensureWide")[1]
        self.assertIn('UI.button("",{kind:"icon",size:"sm",icon:"close"', wide)
        self.assertIn('close.setAttribute("aria-label","Close")', wide)
        tabs = _websrc.find_def("wideTabs")[1]
        self.assertIn("UI.seg([{value:\"body\",label:\"Body\"},{value:\"diff\",label:\"Diff\"}]", tabs)
        self.assertIn('role:"tabs"', tabs)

    def test_notes_rename_is_complete_in_web(self):
        for name in os.listdir(_websrc.WEB):
            if name.endswith((".js", ".css", ".html")):
                self.assertNotIn("plan on the go", _websrc.read(name).lower(), name)


if __name__ == "__main__":
    unittest.main()